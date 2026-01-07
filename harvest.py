#!/usr/bin/env python3
"""
DOCX Harvester - Unified multi-source harvester
Downloads DOCX files from various open data portals and repositories.

Usage:
    python harvest.py              # Run continuously
    python harvest.py --once       # Run one cycle only
    python harvest.py --stats      # Show statistics only
"""

import argparse
import asyncio
import hashlib
import json
import logging
import signal
import sqlite3
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import aiofiles
import aiohttp
import yaml

# ============================================================================
# Configuration
# ============================================================================
BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data" / "docx"
CACHE_DIR = BASE_DIR / "cache"
LOG_FILE = BASE_DIR / "harvest.log"

# Organized subdirectories
RESEARCH_DIR = DATA_DIR / "research"
GOVERNMENT_DIR = DATA_DIR / "government"
OTHER_DIR = DATA_DIR / "other"

DATA_DIR.mkdir(parents=True, exist_ok=True)
CACHE_DIR.mkdir(parents=True, exist_ok=True)
RESEARCH_DIR.mkdir(parents=True, exist_ok=True)
GOVERNMENT_DIR.mkdir(parents=True, exist_ok=True)
OTHER_DIR.mkdir(parents=True, exist_ok=True)

CACHE_DB = CACHE_DIR / "cache.db"
PROGRESS_FILE = CACHE_DIR / "progress.json"
SOURCES_FILE = BASE_DIR / "sources.yaml"


# Load sources from YAML
def load_sources():
    """Load data sources from YAML configuration."""
    with open(SOURCES_FILE) as f:
        return yaml.safe_load(f)


SOURCES = load_sources()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger(__name__)

# ============================================================================
# Global State
# ============================================================================
db_conn: sqlite3.Connection = None  # type: ignore  # Initialized in load_cache()
stats = {"downloaded": 0, "failed": 0, "skipped": 0}
running = True


def signal_handler(sig, frame):
    global running
    log.info("🛑 Shutdown signal received, finishing current batch...")
    running = False


signal.signal(signal.SIGINT, signal_handler)
signal.signal(signal.SIGTERM, signal_handler)


# ============================================================================
# Cache Management (SQLite)
# ============================================================================
def init_db():
    """Initialize SQLite database for URL caching."""
    global db_conn
    db_conn = sqlite3.connect(CACHE_DB, check_same_thread=False)
    db_conn.execute("PRAGMA journal_mode=WAL")  # Better concurrent access
    db_conn.execute("""
        CREATE TABLE IF NOT EXISTS urls (
            url TEXT PRIMARY KEY,
            url_hash TEXT NOT NULL,
            status TEXT NOT NULL,
            timestamp TEXT NOT NULL
        )
    """)
    db_conn.execute("CREATE INDEX IF NOT EXISTS idx_url_hash ON urls(url_hash)")
    db_conn.execute("CREATE INDEX IF NOT EXISTS idx_status ON urls(status)")
    db_conn.commit()


def migrate_old_cache():
    """Migrate old text file cache to SQLite (one-time)."""
    old_downloaded = CACHE_DIR / "downloaded_urls.txt"
    old_failed = CACHE_DIR / "failed_urls.txt"
    migrated = 0

    if old_downloaded.exists():
        with open(old_downloaded) as f:
            for line in f:
                url = line.strip()
                if url:
                    h = hashlib.md5(url.encode()).hexdigest()[:16]
                    try:
                        db_conn.execute(
                            "INSERT OR IGNORE INTO urls VALUES (?, ?, ?, ?)",
                            (url, h, "downloaded", datetime.now().isoformat()),
                        )
                        migrated += 1
                    except Exception:
                        pass
        db_conn.commit()
        old_downloaded.rename(old_downloaded.with_suffix(".txt.bak"))
        log.info(f"📦 Migrated {migrated} downloaded URLs from old cache")

    if old_failed.exists():
        failed_count = 0
        with open(old_failed) as f:
            for line in f:
                url = line.strip()
                if url:
                    h = hashlib.md5(url.encode()).hexdigest()[:16]
                    try:
                        db_conn.execute(
                            "INSERT OR IGNORE INTO urls VALUES (?, ?, ?, ?)",
                            (url, h, "failed", datetime.now().isoformat()),
                        )
                        failed_count += 1
                    except Exception:
                        pass
        db_conn.commit()
        old_failed.rename(old_failed.with_suffix(".txt.bak"))
        log.info(f"📦 Migrated {failed_count} failed URLs from old cache")


def load_cache():
    """Initialize DB and load cache statistics."""
    init_db()
    migrate_old_cache()

    # Get counts from DB
    downloaded = db_conn.execute(
        "SELECT COUNT(*) FROM urls WHERE status='downloaded'"
    ).fetchone()[0]
    failed = db_conn.execute(
        "SELECT COUNT(*) FROM urls WHERE status='failed'"
    ).fetchone()[0]

    # Also scan files for hashes not in DB (existing files from before)
    file_hashes_found = 0
    for fp in DATA_DIR.rglob("*.docx"):
        if fp.is_file():
            parts = fp.stem.split("_")
            for part in parts:
                if len(part) == 16 and all(c in "0123456789abcdef" for c in part):
                    # Check if this hash is in DB
                    exists = db_conn.execute(
                        "SELECT 1 FROM urls WHERE url_hash=? LIMIT 1", (part,)
                    ).fetchone()
                    if not exists:
                        # Add placeholder entry for existing file
                        db_conn.execute(
                            "INSERT OR IGNORE INTO urls VALUES (?, ?, ?, ?)",
                            (
                                f"file://{part}",
                                part,
                                "downloaded",
                                datetime.now().isoformat(),
                            ),
                        )
                        file_hashes_found += 1

    if file_hashes_found:
        db_conn.commit()

    total = downloaded + failed + file_hashes_found
    log.info(
        f"📦 Cache: {downloaded:,} downloaded, {failed:,} failed, {file_hashes_found:,} files indexed ({total:,} total)"
    )


def save_progress(source: str, offset: int):
    """Save progress for a source."""
    progress = {}
    if PROGRESS_FILE.exists():
        with open(PROGRESS_FILE) as f:
            progress = json.load(f)
    progress[source] = {"offset": offset, "timestamp": datetime.now().isoformat()}
    with open(PROGRESS_FILE, "w") as f:
        json.dump(progress, f, indent=2)


def get_progress(source: str) -> int:
    """Get last offset for a source."""
    if PROGRESS_FILE.exists():
        with open(PROGRESS_FILE) as f:
            progress = json.load(f)
            return progress.get(source, {}).get("offset", 0)
    return 0


def cache_url(url: str, status: str):
    """Add URL to SQLite cache."""
    h = hashlib.md5(url.encode()).hexdigest()[:16]
    try:
        db_conn.execute(
            "INSERT OR REPLACE INTO urls VALUES (?, ?, ?, ?)",
            (url, h, status, datetime.now().isoformat()),
        )
        db_conn.commit()
    except Exception:
        pass


def should_download(url: str) -> bool:
    """Check if URL should be downloaded (fast indexed lookup)."""
    h = hashlib.md5(url.encode()).hexdigest()[:16]
    # Check by URL or hash
    exists = db_conn.execute(
        "SELECT 1 FROM urls WHERE url=? OR url_hash=? LIMIT 1", (url, h)
    ).fetchone()
    return exists is None


def format_size(size_bytes: int) -> str:
    """Format bytes into human-readable size."""
    if size_bytes >= 1_000_000_000:
        return f"{size_bytes / 1_000_000_000:.2f} GB"
    elif size_bytes >= 1_000_000:
        return f"{size_bytes / 1_000_000:.1f} MB"
    elif size_bytes >= 1_000:
        return f"{size_bytes / 1_000:.1f} KB"
    else:
        return f"{size_bytes} B"


# ============================================================================
# Download Function
# ============================================================================
async def download_file(
    session: aiohttp.ClientSession,
    url: str,
    prefix: str,
    sem: asyncio.Semaphore,
    category: str = "other",
    subdir: str | None = None,
) -> bool:
    """Download a DOCX file with caching.

    Args:
        category: 'research', 'government', or 'other'
        subdir: Optional subdirectory within category (e.g., 'OSF', 'AU')
    """
    if not should_download(url):
        stats["skipped"] += 1
        return False

    async with sem:
        try:
            h = hashlib.md5(url.encode()).hexdigest()[:16]
            name = url.split("/")[-1].split("?")[0]
            safe = "".join(c for c in name if c.isalnum() or c in "._-")[:60]
            if not safe.lower().endswith(".docx"):
                safe = f"{h}.docx"

            # Determine target directory based on category
            if category == "research":
                target_dir = RESEARCH_DIR / (subdir or "misc")
            elif category == "government":
                target_dir = GOVERNMENT_DIR / (subdir or "misc")
            else:
                target_dir = OTHER_DIR

            target_dir.mkdir(parents=True, exist_ok=True)
            fp = target_dir / f"{prefix}_{h}_{safe}"

            if fp.exists():
                cache_url(url, "downloaded")
                stats["skipped"] += 1
                log.debug(f"  ⏭️  CACHED [{subdir or prefix}] {safe[:40]}")
                return False

            async with session.get(
                url, timeout=aiohttp.ClientTimeout(total=120), allow_redirects=True
            ) as resp:
                if resp.status == 200:
                    content = await resp.read()
                    # Verify DOCX (ZIP format with PK header)
                    if len(content) > 100 and content[:4] == b"PK\x03\x04":
                        async with aiofiles.open(fp, "wb") as f:
                            await f.write(content)
                        cache_url(url, "downloaded")
                        stats["downloaded"] += 1
                        log.info(
                            f"  ✅ DOWNLOADED [{subdir or prefix}] {safe[:40]} ({format_size(len(content))})"
                        )
                        return True
                    else:
                        log.debug(
                            f"  ⚠️  INVALID [{subdir or prefix}] Not a valid DOCX file"
                        )

            cache_url(url, "failed")
            stats["failed"] += 1
            log.debug(f"  ❌ FAILED [{subdir or prefix}] HTTP {resp.status}")
            return False

        except asyncio.TimeoutError:
            cache_url(url, "failed")
            stats["failed"] += 1
            log.debug(f"  ⏱️  TIMEOUT [{subdir or prefix}] {safe[:30]}...")
            return False
        except Exception as e:
            cache_url(url, "failed")
            stats["failed"] += 1
            log.debug(f"  ❌ ERROR [{subdir or prefix}] {type(e).__name__}")
            return False


# ============================================================================
# Dataverse Sources (loaded from sources.yaml)
# ============================================================================
DATAVERSE_SOURCES = [(s["name"], s["url"]) for s in SOURCES.get("dataverse", [])]

# ============================================================================
# CKAN Portals - combine main list + extended list + international orgs
# ============================================================================
_ckan_main = [(s["name"], s["url"], "government") for s in SOURCES.get("ckan", [])]
_ckan_ext = [
    (s["name"], s["url"], s.get("category", "government"))
    for s in SOURCES.get("ckan_extended", [])
]
_intl_orgs = [
    (s["name"], s["url"], s.get("category", "research"))
    for s in SOURCES.get("international_orgs", [])
    if "ckan" in s.get("url", "").lower() or "api/3/action" in s.get("url", "")
]
CKAN_PORTALS = _ckan_main + _ckan_ext + _intl_orgs

# ============================================================================
# OAI-PMH Repositories (university institutional repos)
# ============================================================================
OAI_REPOS = [
    (s["name"], s["url"], s.get("category", "research"))
    for s in SOURCES.get("institutional_repos", [])
    if s.get("type") == "oai_pmh"
]

# ============================================================================
# REST API Sources
# ============================================================================
REST_SOURCES = {
    "medical": [s for s in SOURCES.get("medical", []) if s.get("type") == "rest"],
    "us_federal": [s for s in SOURCES.get("us_federal", []) if s.get("type") == "rest"],
    "archives": [s for s in SOURCES.get("archives", []) if s.get("type") == "rest"],
    "legal": [s for s in SOURCES.get("legal", []) if s.get("type") == "rest"],
}


async def harvest_dataverse(
    session: aiohttp.ClientSession, sem: asyncio.Semaphore, name: str, base_url: str
) -> int:
    """Harvest from a Dataverse installation."""
    offset = get_progress(f"dataverse_{name}")
    found_urls = []
    batch_size = 100
    max_offset = offset + 10000  # Increased from 3000 to 10000
    errors = 0

    while offset < max_offset and running and errors < 3:
        params = {
            "q": "*.docx OR filetype:docx",
            "type": "file",
            "start": offset,
            "per_page": batch_size,
        }

        try:
            async with session.get(
                base_url, params=params, timeout=aiohttp.ClientTimeout(total=15)
            ) as resp:
                if resp.status != 200:
                    errors += 1
                    offset += batch_size
                    continue

                data = await resp.json()
                items = data.get("data", {}).get("items", [])
                errors = 0

                if not items:
                    break

                for item in items:
                    file_url = item.get("file_url") or item.get("url")
                    fname = item.get("name", "")
                    if (
                        file_url
                        and fname.lower().endswith(".docx")
                        and should_download(file_url)
                    ):
                        found_urls.append(file_url)

                offset += batch_size
                save_progress(f"dataverse_{name}", offset)

                if len(items) < batch_size:
                    break

        except Exception:
            errors += 1
            offset += batch_size

        await asyncio.sleep(0.2)

    if found_urls:
        log.info(f"    {name}: {len(found_urls)} new URLs")
        for i in range(0, len(found_urls), 20):
            if not running:
                break
            batch = found_urls[i : i + 20]
            tasks = [
                download_file(
                    session, url, name[:8], sem, category="research", subdir=name
                )
                for url in batch
            ]
            await asyncio.gather(*tasks)

    return len(found_urls)


# ============================================================================
# CKAN Government Portals (loaded from sources.yaml)
# ============================================================================
# Note: CKAN_PORTALS is now defined above with 3-tuple (name, url, category)


async def harvest_ckan(
    session: aiohttp.ClientSession,
    sem: asyncio.Semaphore,
    name: str,
    base_url: str,
    category: str = "government",
) -> int:
    """Harvest from a CKAN portal."""
    offset = get_progress(f"ckan_{name}")
    found_urls = []
    batch_size = 100
    max_offset = offset + 5000  # Increased from 2000 to 5000
    errors = 0

    while offset < max_offset and running and errors < 3:
        params = {"q": "docx OR .docx", "rows": batch_size, "start": offset}

        try:
            async with session.get(
                base_url, params=params, timeout=aiohttp.ClientTimeout(total=15)
            ) as resp:
                if resp.status != 200:
                    errors += 1
                    offset += batch_size
                    continue

                data = await resp.json()
                results = data.get("result", {}).get("results", [])
                errors = 0

                if not results:
                    break

                for pkg in results:
                    for res in pkg.get("resources", []):
                        res_url = res.get("url", "")
                        res_format = res.get("format", "").lower()
                        if (
                            res_format == "docx" or res_url.lower().endswith(".docx")
                        ) and should_download(res_url):
                            found_urls.append(res_url)

                offset += batch_size
                save_progress(f"ckan_{name}", offset)

                if len(results) < batch_size:
                    break

        except Exception:
            errors += 1
            offset += batch_size

        await asyncio.sleep(0.3)

    if found_urls:
        log.info(f"    {name}: {len(found_urls)} new URLs")
        prefix = "GOV" if category == "government" else name[:8]
        for i in range(0, len(found_urls), 20):
            if not running:
                break
            batch = found_urls[i : i + 20]
            tasks = [
                download_file(
                    session,
                    url,
                    f"{prefix}_{name}",
                    sem,
                    category=category,
                    subdir=name,
                )
                for url in batch
            ]
            await asyncio.gather(*tasks)

    return len(found_urls)


# ============================================================================
# OSF (Open Science Framework)
# ============================================================================
async def harvest_osf(session: aiohttp.ClientSession, sem: asyncio.Semaphore) -> int:
    """Harvest from OSF with various search terms."""
    log.info("  🔬 OSF...")

    osf_config = SOURCES.get("osf", {})
    search_terms = osf_config.get("search_terms", [])

    found_urls = []

    for term in search_terms:
        if not running:
            break

        url = f"https://api.osf.io/v2/files/?filter[name]={quote(term)}&page[size]=100"

        try:
            async with session.get(
                url, timeout=aiohttp.ClientTimeout(total=30)
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    for item in data.get("data", []):
                        dl = item.get("links", {}).get("download")
                        if dl and should_download(dl):
                            found_urls.append(dl)
        except Exception:
            pass

        await asyncio.sleep(0.5)

    if found_urls:
        log.info(f"    OSF: {len(found_urls)} new URLs")
        for i in range(0, len(found_urls), 20):
            if not running:
                break
            batch = found_urls[i : i + 20]
            tasks = [
                download_file(
                    session, url, "OSF", sem, category="research", subdir="OSF"
                )
                for url in batch
            ]
            await asyncio.gather(*tasks)

    return len(found_urls)


# ============================================================================
# Figshare
# ============================================================================
async def harvest_figshare(
    session: aiohttp.ClientSession, sem: asyncio.Semaphore
) -> int:
    """Harvest from Figshare."""
    log.info("  📊 Figshare...")

    figshare_url = SOURCES.get("figshare", {}).get(
        "url", "https://api.figshare.com/v2/articles"
    )
    found_urls = []
    offset = get_progress("figshare")

    for page in range(offset // 100, (offset // 100) + 30):
        if not running:
            break

        url = f"{figshare_url}?page={page}&page_size=100&search_for=.docx"

        try:
            async with session.get(
                url, timeout=aiohttp.ClientTimeout(total=30)
            ) as resp:
                if resp.status == 200:
                    articles = await resp.json()
                    if not articles:
                        break

                    for article in articles:
                        article_id = article.get("id")
                        detail_url = (
                            f"https://api.figshare.com/v2/articles/{article_id}"
                        )
                        try:
                            async with session.get(
                                detail_url, timeout=aiohttp.ClientTimeout(total=15)
                            ) as d_resp:
                                if d_resp.status == 200:
                                    details = await d_resp.json()
                                    for f in details.get("files", []):
                                        if f.get("name", "").lower().endswith(".docx"):
                                            dl_url = f.get("download_url")
                                            if dl_url and should_download(dl_url):
                                                found_urls.append(dl_url)
                        except Exception:
                            pass
        except Exception:
            pass

        save_progress("figshare", (page + 1) * 100)
        await asyncio.sleep(1)

    if found_urls:
        log.info(f"    Figshare: {len(found_urls)} new URLs")
        for i in range(0, len(found_urls), 20):
            if not running:
                break
            batch = found_urls[i : i + 20]
            tasks = [
                download_file(
                    session,
                    url,
                    "Figshare",
                    sem,
                    category="research",
                    subdir="Figshare",
                )
                for url in batch
            ]
            await asyncio.gather(*tasks)

    return len(found_urls)


# ============================================================================
# Zenodo
# ============================================================================
async def harvest_zenodo(session: aiohttp.ClientSession, sem: asyncio.Semaphore) -> int:
    """Harvest from Zenodo."""
    log.info("  🔬 Zenodo...")

    zenodo_url = SOURCES.get("zenodo", {}).get("url", "https://zenodo.org/api/records")
    found_urls = []
    offset = get_progress("zenodo")

    for page in range(offset // 100 + 1, (offset // 100) + 31):
        if not running:
            break

        url = f"{zenodo_url}?q=docx&page={page}&size=100"

        try:
            async with session.get(
                url, timeout=aiohttp.ClientTimeout(total=30)
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    records = data.get("hits", {}).get("hits", [])

                    if not records:
                        break

                    for rec in records:
                        for f in rec.get("files", []):
                            if f.get("key", "").lower().endswith(".docx"):
                                dl_url = f.get("links", {}).get("self")
                                if dl_url and should_download(dl_url):
                                    found_urls.append(dl_url)
        except Exception:
            pass

        save_progress("zenodo", page * 100)
        await asyncio.sleep(1)

    if found_urls:
        log.info(f"    Zenodo: {len(found_urls)} new URLs")
        for i in range(0, len(found_urls), 20):
            if not running:
                break
            batch = found_urls[i : i + 20]
            tasks = [
                download_file(
                    session, url, "Zenodo", sem, category="research", subdir="Zenodo"
                )
                for url in batch
            ]
            await asyncio.gather(*tasks)

    return len(found_urls)


# ============================================================================
# EU Open Data Portal
# ============================================================================
async def harvest_eu_data(
    session: aiohttp.ClientSession, sem: asyncio.Semaphore
) -> int:
    """Harvest from EU Open Data Portal."""
    log.info("  🇪🇺 EU Data...")

    eu_url = SOURCES.get("eu_data", {}).get(
        "url", "https://data.europa.eu/api/hub/search/datasets"
    )
    found_urls = []

    for start in range(0, 1000, 20):
        if not running:
            break

        url = f"{eu_url}?q=docx&start={start}&limit=20"

        try:
            async with session.get(
                url, timeout=aiohttp.ClientTimeout(total=30)
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    datasets = data.get("result", {}).get("results", [])

                    if not datasets:
                        break

                    for ds in datasets:
                        for dist in ds.get("distributions", []):
                            for key in ["accessUrl", "downloadUrl"]:
                                dl_url = dist.get(key)
                                if (
                                    dl_url
                                    and dl_url.lower().endswith(".docx")
                                    and should_download(dl_url)
                                ):
                                    found_urls.append(dl_url)
        except Exception:
            pass

        await asyncio.sleep(0.5)

    if found_urls:
        log.info(f"    EU: {len(found_urls)} new URLs")
        for i in range(0, len(found_urls), 20):
            if not running:
                break
            batch = found_urls[i : i + 20]
            tasks = [
                download_file(
                    session, url, "EU", sem, category="government", subdir="EU"
                )
                for url in batch
            ]
            await asyncio.gather(*tasks)

    return len(found_urls)


# ============================================================================
# OAI-PMH Harvester (for university institutional repositories)
# ============================================================================
async def harvest_oai_pmh(
    session: aiohttp.ClientSession,
    sem: asyncio.Semaphore,
    name: str,
    base_url: str,
    category: str = "research",
) -> int:
    """Harvest from OAI-PMH repository."""
    found_urls = []
    resumption_token = None
    errors = 0
    max_records = 2000
    records_seen = 0

    while running and errors < 3 and records_seen < max_records:
        if resumption_token:
            url = (
                f"{base_url}?verb=ListRecords&resumptionToken={quote(resumption_token)}"
            )
        else:
            url = f"{base_url}?verb=ListRecords&metadataPrefix=oai_dc"

        try:
            async with session.get(
                url, timeout=aiohttp.ClientTimeout(total=60)
            ) as resp:
                if resp.status != 200:
                    errors += 1
                    continue

                text = await resp.text()
                # Parse XML response
                root = ET.fromstring(text)
                ns = {
                    "oai": "http://www.openarchives.org/OAI/2.0/",
                    "dc": "http://purl.org/dc/elements/1.1/",
                }

                records = root.findall(".//oai:record", ns)
                if not records:
                    break

                records_seen += len(records)

                for record in records:
                    # Look for identifier/URL in metadata
                    identifiers = record.findall(".//dc:identifier", ns)
                    for ident in identifiers:
                        if ident.text and ident.text.lower().endswith(".docx"):
                            if should_download(ident.text):
                                found_urls.append(ident.text)

                # Check for resumption token
                token_elem = root.find(".//oai:resumptionToken", ns)
                if token_elem is not None and token_elem.text:
                    resumption_token = token_elem.text
                else:
                    break

                errors = 0

        except ET.ParseError:
            errors += 1
        except Exception:
            errors += 1

        await asyncio.sleep(1)

    if found_urls:
        log.info(f"    {name}: {len(found_urls)} new URLs")
        for i in range(0, len(found_urls), 20):
            if not running:
                break
            batch = found_urls[i : i + 20]
            tasks = [
                download_file(
                    session, url, name[:8], sem, category=category, subdir=name
                )
                for url in batch
            ]
            await asyncio.gather(*tasks)

    return len(found_urls)


# ============================================================================
# ClinicalTrials.gov Harvester
# ============================================================================
async def harvest_clinical_trials(
    session: aiohttp.ClientSession, sem: asyncio.Semaphore
) -> int:
    """Harvest from ClinicalTrials.gov API."""
    log.info("  🏥 ClinicalTrials.gov...")
    found_urls = []
    offset = get_progress("clinical_trials")

    for page_token in range(offset, offset + 1000, 100):
        if not running:
            break

        url = f"https://clinicaltrials.gov/api/v2/studies?format=json&pageSize=100&pageToken={page_token}"

        try:
            async with session.get(
                url, timeout=aiohttp.ClientTimeout(total=30)
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    studies = data.get("studies", [])

                    if not studies:
                        break

                    for study in studies:
                        # Check for document attachments
                        docs = (
                            study.get("protocolSection", {})
                            .get("documentSection", {})
                            .get("largeDocumentModule", {})
                            .get("largeDocs", [])
                        )
                        for doc in docs:
                            filename = doc.get("filename", "")
                            if filename.lower().endswith(".docx"):
                                doc_url = doc.get("url")
                                if doc_url and should_download(doc_url):
                                    found_urls.append(doc_url)

                    save_progress("clinical_trials", page_token + 100)
        except Exception:
            pass

        await asyncio.sleep(0.5)

    if found_urls:
        log.info(f"    ClinicalTrials: {len(found_urls)} new URLs")
        for i in range(0, len(found_urls), 20):
            if not running:
                break
            batch = found_urls[i : i + 20]
            tasks = [
                download_file(
                    session,
                    url,
                    "CT",
                    sem,
                    category="research",
                    subdir="ClinicalTrials",
                )
                for url in batch
            ]
            await asyncio.gather(*tasks)

    return len(found_urls)


# ============================================================================
# NASA Technical Reports Server
# ============================================================================
async def harvest_nasa_ntrs(
    session: aiohttp.ClientSession, sem: asyncio.Semaphore
) -> int:
    """Harvest from NASA Technical Reports Server."""
    log.info("  🚀 NASA NTRS...")
    found_urls = []
    offset = get_progress("nasa_ntrs")

    for page in range(offset // 100, (offset // 100) + 20):
        if not running:
            break

        url = f"https://ntrs.nasa.gov/api/citations/search?q=docx&page={page}&pageSize=100"

        try:
            async with session.get(
                url,
                timeout=aiohttp.ClientTimeout(total=30),
                headers={"Accept": "application/json"},
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    results = data.get("results", [])

                    if not results:
                        break

                    for item in results:
                        downloads = item.get("downloads", [])
                        for dl in downloads:
                            dl_url = dl.get("url", "")
                            if dl_url.lower().endswith(".docx") and should_download(
                                dl_url
                            ):
                                found_urls.append(dl_url)

                    save_progress("nasa_ntrs", (page + 1) * 100)
        except Exception:
            pass

        await asyncio.sleep(0.5)

    if found_urls:
        log.info(f"    NASA: {len(found_urls)} new URLs")
        for i in range(0, len(found_urls), 20):
            if not running:
                break
            batch = found_urls[i : i + 20]
            tasks = [
                download_file(
                    session, url, "NASA", sem, category="government", subdir="NASA"
                )
                for url in batch
            ]
            await asyncio.gather(*tasks)

    return len(found_urls)


# ============================================================================
# Dryad Data Repository
# ============================================================================
async def harvest_dryad(session: aiohttp.ClientSession, sem: asyncio.Semaphore) -> int:
    """Harvest from Dryad Data Repository."""
    log.info("  🌿 Dryad...")
    found_urls = []
    offset = get_progress("dryad")

    for page in range(offset // 100 + 1, (offset // 100) + 21):
        if not running:
            break

        url = f"https://datadryad.org/api/v2/datasets?page={page}&per_page=100"

        try:
            async with session.get(
                url, timeout=aiohttp.ClientTimeout(total=30)
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    datasets = data.get("_embedded", {}).get("stash:datasets", [])

                    if not datasets:
                        break

                    for ds in datasets:
                        # Get dataset files
                        ds_id = ds.get("identifier")
                        if ds_id:
                            files_url = f"https://datadryad.org/api/v2/datasets/{quote(ds_id, safe='')}/files"
                            try:
                                async with session.get(
                                    files_url, timeout=aiohttp.ClientTimeout(total=15)
                                ) as f_resp:
                                    if f_resp.status == 200:
                                        files_data = await f_resp.json()
                                        files = files_data.get("_embedded", {}).get(
                                            "stash:files", []
                                        )
                                        for f in files:
                                            fname = f.get("path", "")
                                            if fname.lower().endswith(".docx"):
                                                dl_url = (
                                                    f.get("_links", {})
                                                    .get("stash:download", {})
                                                    .get("href")
                                                )
                                                if dl_url and should_download(dl_url):
                                                    found_urls.append(dl_url)
                            except Exception:
                                pass

                    save_progress("dryad", page * 100)
        except Exception:
            pass

        await asyncio.sleep(1)

    if found_urls:
        log.info(f"    Dryad: {len(found_urls)} new URLs")
        for i in range(0, len(found_urls), 20):
            if not running:
                break
            batch = found_urls[i : i + 20]
            tasks = [
                download_file(
                    session, url, "Dryad", sem, category="research", subdir="Dryad"
                )
                for url in batch
            ]
            await asyncio.gather(*tasks)

    return len(found_urls)


# ============================================================================
# National Archives (NARA)
# ============================================================================
async def harvest_nara(session: aiohttp.ClientSession, sem: asyncio.Semaphore) -> int:
    """Harvest from US National Archives."""
    log.info("  🏛️ NARA...")
    found_urls = []
    offset = get_progress("nara")

    for start in range(offset, offset + 2000, 100):
        if not running:
            break

        url = f"https://catalog.archives.gov/api/v1/?q=docx&resultTypes=item&rows=100&offset={start}"

        try:
            async with session.get(
                url, timeout=aiohttp.ClientTimeout(total=30)
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    results = (
                        data.get("opaResponse", {}).get("results", {}).get("result", [])
                    )

                    if not results:
                        break

                    for item in results:
                        objects = item.get("objects", {}).get("object", [])
                        if isinstance(objects, dict):
                            objects = [objects]
                        for obj in objects:
                            file_url = obj.get("file", {}).get("@url", "")
                            if file_url.lower().endswith(".docx") and should_download(
                                file_url
                            ):
                                found_urls.append(file_url)

                    save_progress("nara", start + 100)
        except Exception:
            pass

        await asyncio.sleep(0.5)

    if found_urls:
        log.info(f"    NARA: {len(found_urls)} new URLs")
        for i in range(0, len(found_urls), 20):
            if not running:
                break
            batch = found_urls[i : i + 20]
            tasks = [
                download_file(
                    session, url, "NARA", sem, category="government", subdir="NARA"
                )
                for url in batch
            ]
            await asyncio.gather(*tasks)

    return len(found_urls)


# ============================================================================
# SEC EDGAR (Company Filings)
# ============================================================================
async def harvest_sec_edgar(
    session: aiohttp.ClientSession, sem: asyncio.Semaphore
) -> int:
    """Harvest DOCX files from SEC EDGAR filings."""
    log.info("  📊 SEC EDGAR...")
    found_urls = []
    offset = get_progress("sec_edgar")

    # Search for DOCX exhibits in recent filings
    filing_types = SOURCES.get("sec_edgar", {}).get("filing_types", ["10-K", "10-Q"])

    for filing_type in filing_types:
        if not running:
            break

        # Use EDGAR full-text search
        search_url = "https://efts.sec.gov/LATEST/search-index"
        params = {
            "q": "docx",
            "dateRange": "custom",
            "startdt": "2020-01-01",
            "enddt": "2025-12-31",
            "forms": filing_type,
            "from": offset,
            "size": 100,
        }

        try:
            async with session.get(
                search_url, params=params, timeout=aiohttp.ClientTimeout(total=30)
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    hits = data.get("hits", {}).get("hits", [])

                    for hit in hits:
                        source = hit.get("_source", {})
                        file_name = source.get("file_name", "")
                        if file_name.lower().endswith(".docx"):
                            cik = source.get("ciks", [""])[0]
                            accession = source.get("adsh", "").replace("-", "")
                            if cik and accession:
                                file_url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession}/{file_name}"
                                if should_download(file_url):
                                    found_urls.append(file_url)
        except Exception:
            pass

        await asyncio.sleep(0.5)

    save_progress("sec_edgar", offset + 100)

    if found_urls:
        log.info(f"    SEC EDGAR: {len(found_urls)} new URLs")
        for i in range(0, len(found_urls), 10):
            if not running:
                break
            batch = found_urls[i : i + 10]
            tasks = [
                download_file(
                    session, url, "SEC", sem, category="other", subdir="SEC_EDGAR"
                )
                for url in batch
            ]
            await asyncio.gather(*tasks)

    return len(found_urls)


# ============================================================================
# Legal Sources (CourtListener, CaseLaw)
# ============================================================================
async def harvest_courtlistener(
    session: aiohttp.ClientSession, sem: asyncio.Semaphore
) -> int:
    """Harvest from CourtListener API."""
    log.info("  ⚖️ CourtListener...")
    found_urls = []
    offset = get_progress("courtlistener")

    # CourtListener has opinions with attachments
    for page in range(offset // 20, (offset // 20) + 50):
        if not running:
            break

        url = f"https://www.courtlistener.com/api/rest/v3/opinions/?page={page}&order_by=-date_filed"

        try:
            async with session.get(
                url,
                timeout=aiohttp.ClientTimeout(total=30),
                headers={"Accept": "application/json"},
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    results = data.get("results", [])

                    if not results:
                        break

                    for opinion in results:
                        # Check for DOCX in local_path or other fields
                        local_path = opinion.get("local_path", "")
                        if local_path and local_path.lower().endswith(".docx"):
                            file_url = f"https://storage.courtlistener.com/{local_path}"
                            if should_download(file_url):
                                found_urls.append(file_url)
        except Exception:
            pass

        await asyncio.sleep(1.0)  # Rate limit

    save_progress("courtlistener", (offset // 20 + 50) * 20)

    if found_urls:
        log.info(f"    CourtListener: {len(found_urls)} new URLs")
        for i in range(0, len(found_urls), 10):
            if not running:
                break
            batch = found_urls[i : i + 10]
            tasks = [
                download_file(
                    session, url, "Legal", sem, category="other", subdir="CourtListener"
                )
                for url in batch
            ]
            await asyncio.gather(*tasks)

    return len(found_urls)


async def harvest_caselaw(
    session: aiohttp.ClientSession, sem: asyncio.Semaphore
) -> int:
    """Harvest from CaseLaw Access Project."""
    log.info("  ⚖️ CaseLaw Access...")
    found_urls = []

    # CaseLaw API provides case data, look for downloadable documents
    url = "https://api.case.law/v1/cases/?page_size=100&full_case=true"

    try:
        async with session.get(
            url,
            timeout=aiohttp.ClientTimeout(total=30),
            headers={"Accept": "application/json"},
        ) as resp:
            if resp.status == 200:
                data = await resp.json()
                results = data.get("results", [])

                for case in results:
                    # Look for DOCX links in casebody or other fields
                    frontend_url = case.get("frontend_url", "")
                    if frontend_url:
                        docx_url = (
                            frontend_url.replace("/cases/", "/cases/export/") + ".docx"
                        )
                        if should_download(docx_url):
                            found_urls.append(docx_url)
    except Exception:
        pass

    if found_urls:
        log.info(f"    CaseLaw: {len(found_urls)} new URLs")
        for url in found_urls[:20]:
            await download_file(
                session, url, "Legal", sem, category="other", subdir="CaseLaw"
            )

    return len(found_urls)


# ============================================================================
# FDA APIs (Drugs & Devices)
# ============================================================================
async def harvest_fda(session: aiohttp.ClientSession, sem: asyncio.Semaphore) -> int:
    """Harvest from FDA openFDA API."""
    log.info("  💊 FDA...")
    found_urls = []

    # Search drug labels and device recalls for DOCX documents
    endpoints = [
        "https://api.fda.gov/drug/label.json?search=_exists_:effective_time&limit=100",
        "https://api.fda.gov/device/recall.json?limit=100",
        "https://api.fda.gov/drug/ndc.json?limit=100",
    ]

    for endpoint in endpoints:
        if not running:
            break

        try:
            async with session.get(
                endpoint, timeout=aiohttp.ClientTimeout(total=30)
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    results = data.get("results", [])

                    for item in results:
                        # FDA doesn't directly serve DOCX but we can check openfda links
                        openfda = item.get("openfda", {})
                        spl_set_id = openfda.get("spl_set_id", [""])[0]
                        if spl_set_id:
                            # Try DailyMed for DOCX versions
                            docx_url = f"https://dailymed.nlm.nih.gov/dailymed/getFile.cfm?setid={spl_set_id}&type=word"
                            if should_download(docx_url):
                                found_urls.append(docx_url)
        except Exception:
            pass

        await asyncio.sleep(0.5)

    if found_urls:
        log.info(f"    FDA: {len(found_urls)} new URLs")
        for i in range(0, min(len(found_urls), 50), 10):
            batch = found_urls[i : i + 10]
            tasks = [
                download_file(
                    session, url, "FDA", sem, category="research", subdir="FDA"
                )
                for url in batch
            ]
            await asyncio.gather(*tasks)

    return len(found_urls)


# ============================================================================
# NIH Reporter (Research Grants)
# ============================================================================
async def harvest_nih_reporter(
    session: aiohttp.ClientSession, sem: asyncio.Semaphore
) -> int:
    """Harvest from NIH Reporter API."""
    log.info("  🔬 NIH Reporter...")
    found_urls = []

    # Search for projects with documents
    search_url = "https://api.reporter.nih.gov/v2/projects/search"
    payload = {
        "criteria": {"fiscal_years": [2023, 2024, 2025]},
        "offset": 0,
        "limit": 100,
    }

    try:
        async with session.post(
            search_url,
            json=payload,
            timeout=aiohttp.ClientTimeout(total=30),
            headers={"Content-Type": "application/json"},
        ) as resp:
            if resp.status == 200:
                data = await resp.json()
                results = data.get("results", [])

                for project in results:
                    # Check for associated publications with DOCX
                    project_num = project.get("project_num", "")
                    if project_num:
                        # Try to get project details with documents
                        pub_url = f"https://api.reporter.nih.gov/v2/publications/search"
                        pub_payload = {
                            "criteria": {"project_nums": [project_num]},
                            "offset": 0,
                            "limit": 10,
                        }
                        try:
                            async with session.post(
                                pub_url,
                                json=pub_payload,
                                timeout=aiohttp.ClientTimeout(total=10),
                            ) as pub_resp:
                                if pub_resp.status == 200:
                                    pub_data = await pub_resp.json()
                                    # Look for DOCX links
                                    for pub in pub_data.get("results", []):
                                        link = pub.get("full_text_link", "")
                                        if link and ".docx" in link.lower():
                                            if should_download(link):
                                                found_urls.append(link)
                        except Exception:
                            pass
    except Exception:
        pass

    if found_urls:
        log.info(f"    NIH Reporter: {len(found_urls)} new URLs")
        for url in found_urls[:20]:
            await download_file(
                session, url, "NIH", sem, category="research", subdir="NIH"
            )

    return len(found_urls)


# ============================================================================
# GAO (Government Accountability Office)
# ============================================================================
async def harvest_gao(session: aiohttp.ClientSession, sem: asyncio.Semaphore) -> int:
    """Harvest from GAO reports."""
    log.info("  🏛️ GAO Reports...")
    found_urls = []
    offset = get_progress("gao")

    # GAO API for reports
    for page in range(offset // 50, (offset // 50) + 20):
        if not running:
            break

        url = f"https://www.gao.gov/api/reports?page={page}&per_page=50"

        try:
            async with session.get(
                url, timeout=aiohttp.ClientTimeout(total=30)
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    reports = data if isinstance(data, list) else data.get("data", [])

                    if not reports:
                        break

                    for report in reports:
                        # Look for DOCX downloads
                        files = report.get("files", [])
                        for f in files:
                            file_url = f.get("url", "")
                            if file_url.lower().endswith(".docx") and should_download(
                                file_url
                            ):
                                found_urls.append(file_url)
        except Exception:
            pass

        await asyncio.sleep(0.5)

    save_progress("gao", (offset // 50 + 20) * 50)

    if found_urls:
        log.info(f"    GAO: {len(found_urls)} new URLs")
        for i in range(0, len(found_urls), 10):
            if not running:
                break
            batch = found_urls[i : i + 10]
            tasks = [
                download_file(
                    session, url, "GAO", sem, category="government", subdir="GAO"
                )
                for url in batch
            ]
            await asyncio.gather(*tasks)

    return len(found_urls)


# ============================================================================
# Library of Congress
# ============================================================================
async def harvest_loc(session: aiohttp.ClientSession, sem: asyncio.Semaphore) -> int:
    """Harvest from Library of Congress API."""
    log.info("  📚 Library of Congress...")
    found_urls = []

    # Search LOC API for items with DOCX
    search_url = "https://www.loc.gov/search/?fo=json&q=docx&sp=1&c=100"

    try:
        async with session.get(
            search_url, timeout=aiohttp.ClientTimeout(total=30)
        ) as resp:
            if resp.status == 200:
                data = await resp.json()
                results = data.get("results", [])

                for item in results:
                    resources = item.get("resources", [])
                    for res in resources:
                        if isinstance(res, dict):
                            url = res.get("url", "")
                        else:
                            url = str(res)
                        if url.lower().endswith(".docx") and should_download(url):
                            found_urls.append(url)
    except Exception:
        pass

    if found_urls:
        log.info(f"    LOC: {len(found_urls)} new URLs")
        for url in found_urls[:30]:
            await download_file(
                session, url, "LOC", sem, category="government", subdir="LOC"
            )

    return len(found_urls)


# ============================================================================
# UK National Archives
# ============================================================================
async def harvest_uk_archives(
    session: aiohttp.ClientSession, sem: asyncio.Semaphore
) -> int:
    """Harvest from UK National Archives Discovery API."""
    log.info("  🇬🇧 UK National Archives...")
    found_urls = []

    # Discovery API search
    search_url = "https://discovery.nationalarchives.gov.uk/API/search/v1/records"
    params = {
        "sps.heldBy": "TNA",
        "sps.resultsPageSize": 100,
        "sps.searchQuery": "docx",
    }

    try:
        async with session.get(
            search_url, params=params, timeout=aiohttp.ClientTimeout(total=30)
        ) as resp:
            if resp.status == 200:
                data = await resp.json()
                records = data.get("records", [])

                for record in records:
                    # Check for digitised content
                    links = record.get("digitisedContent", [])
                    for link in links:
                        url = link.get("url", "")
                        if url.lower().endswith(".docx") and should_download(url):
                            found_urls.append(url)
    except Exception:
        pass

    if found_urls:
        log.info(f"    UK Archives: {len(found_urls)} new URLs")
        for url in found_urls[:30]:
            await download_file(
                session,
                url,
                "UK_Archives",
                sem,
                category="government",
                subdir="UK_Archives",
            )

    return len(found_urls)


# ============================================================================
# Mendeley Data
# ============================================================================
async def harvest_mendeley(
    session: aiohttp.ClientSession, sem: asyncio.Semaphore
) -> int:
    """Harvest from Mendeley Data."""
    log.info("  📖 Mendeley Data...")
    found_urls = []
    offset = get_progress("mendeley")

    # Mendeley Data API
    for page in range(offset // 20, (offset // 20) + 25):
        if not running:
            break

        url = f"https://data.mendeley.com/api/research/articles?page={page}&pageSize=20"

        try:
            async with session.get(
                url, timeout=aiohttp.ClientTimeout(total=30)
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    articles = data if isinstance(data, list) else data.get("data", [])

                    if not articles:
                        break

                    for article in articles:
                        files = article.get("files", [])
                        for f in files:
                            file_url = f.get("url", "") or f.get("download_url", "")
                            if file_url.lower().endswith(".docx") and should_download(
                                file_url
                            ):
                                found_urls.append(file_url)
        except Exception:
            pass

        await asyncio.sleep(0.3)

    save_progress("mendeley", (offset // 20 + 25) * 20)

    if found_urls:
        log.info(f"    Mendeley: {len(found_urls)} new URLs")
        for i in range(0, len(found_urls), 10):
            if not running:
                break
            batch = found_urls[i : i + 10]
            tasks = [
                download_file(
                    session,
                    url,
                    "Mendeley",
                    sem,
                    category="research",
                    subdir="Mendeley",
                )
                for url in batch
            ]
            await asyncio.gather(*tasks)

    return len(found_urls)


# ============================================================================
# Patent Offices (USPTO, EPO)
# ============================================================================
async def harvest_uspto(session: aiohttp.ClientSession, sem: asyncio.Semaphore) -> int:
    """Harvest from USPTO PatentsView API."""
    log.info("  📜 USPTO Patents...")
    found_urls = []

    # PatentsView API - search for patents with document attachments
    url = "https://api.patentsview.org/patents/query"
    payload = {
        "q": {"_gte": {"patent_date": "2020-01-01"}},
        "f": ["patent_number", "patent_title", "patent_date"],
        "o": {"per_page": 100},
    }

    try:
        async with session.post(
            url,
            json=payload,
            timeout=aiohttp.ClientTimeout(total=30),
            headers={"Content-Type": "application/json"},
        ) as resp:
            if resp.status == 200:
                data = await resp.json()
                patents = data.get("patents", [])

                for patent in patents:
                    patent_num = patent.get("patent_number", "")
                    if patent_num:
                        # Try to find DOCX from patent full documents
                        docx_url = f"https://pdfpiw.uspto.gov/.piw?docid={patent_num}&PageNum=0&IDKey=NONE&HomeUrl=http%3A%2F%2Fpatft.uspto.gov%2Fnetacgi%2Fnph-Parser%3FSect1%3DPTO2%2526Sect2%3DHITOFF%2526u%3D%25252Fnetahtml%25252FPTO%25252Fsearch-adv.htm%2526r%3D1%2526p%3D1%2526f%3DG%2526l%3D50%2526d%3DPTXT%2526S1%3D{patent_num}.PN.%2526OS%3DPN%2F{patent_num}%2526RS%3DPN%2F{patent_num}"
                        # USPTO doesn't serve DOCX directly, but some supplementary materials are DOCX
                        pass
    except Exception:
        pass

    # Try USPTO bulk data for DOCX files
    bulk_url = "https://bulkdata.uspto.gov/"
    try:
        async with session.get(
            bulk_url, timeout=aiohttp.ClientTimeout(total=30)
        ) as resp:
            if resp.status == 200:
                text = await resp.text()
                # Find DOCX links in the page
                import re

                docx_links = re.findall(r'href="([^"]+\.docx)"', text, re.IGNORECASE)
                for link in docx_links:
                    if not link.startswith("http"):
                        link = f"https://bulkdata.uspto.gov{link}"
                    if should_download(link):
                        found_urls.append(link)
    except Exception:
        pass

    if found_urls:
        log.info(f"    USPTO: {len(found_urls)} new URLs")
        for url in found_urls[:30]:
            await download_file(
                session, url, "USPTO", sem, category="other", subdir="USPTO"
            )

    return len(found_urls)


async def harvest_epo(session: aiohttp.ClientSession, sem: asyncio.Semaphore) -> int:
    """Harvest from European Patent Office."""
    log.info("  🇪🇺 EPO Patents...")
    found_urls = []

    # EPO Open Patent Services - requires authentication but has public data
    # Try Espacenet for public documents
    url = "https://worldwide.espacenet.com/searchResults?query=docx"

    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=30)) as resp:
            if resp.status == 200:
                text = await resp.text()
                import re

                docx_links = re.findall(r'href="([^"]+\.docx)"', text, re.IGNORECASE)
                for link in docx_links:
                    if should_download(link):
                        found_urls.append(link)
    except Exception:
        pass

    if found_urls:
        log.info(f"    EPO: {len(found_urls)} new URLs")
        for url in found_urls[:30]:
            await download_file(
                session, url, "EPO", sem, category="other", subdir="EPO"
            )

    return len(found_urls)


# ============================================================================
# Preprints (arXiv, SSRN)
# ============================================================================
async def harvest_arxiv(session: aiohttp.ClientSession, sem: asyncio.Semaphore) -> int:
    """Harvest from arXiv (supplementary DOCX files)."""
    log.info("  📄 arXiv...")
    found_urls = []

    # arXiv OAI-PMH for supplementary materials
    url = "http://export.arxiv.org/oai2?verb=ListRecords&metadataPrefix=arXiv&from=2024-01-01"

    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=60)) as resp:
            if resp.status == 200:
                text = await resp.text()
                root = ET.fromstring(text)
                ns = {"oai": "http://www.openarchives.org/OAI/2.0/"}

                for record in root.findall(".//oai:record", ns):
                    arxiv_id = record.findtext(".//id", default="", namespaces=ns)
                    if arxiv_id:
                        # Check for ancillary files
                        anc_url = f"https://arxiv.org/src/{arxiv_id}/anc"
                        try:
                            async with session.head(
                                anc_url, timeout=aiohttp.ClientTimeout(total=5)
                            ) as head_resp:
                                if head_resp.status == 200:
                                    ct = head_resp.headers.get("Content-Type", "")
                                    if "docx" in ct.lower() and should_download(
                                        anc_url
                                    ):
                                        found_urls.append(anc_url)
                        except Exception:
                            pass
    except Exception:
        pass

    if found_urls:
        log.info(f"    arXiv: {len(found_urls)} new URLs")
        for url in found_urls[:30]:
            await download_file(
                session, url, "arXiv", sem, category="research", subdir="arXiv"
            )

    return len(found_urls)


# ============================================================================
# Think Tanks & Policy Research
# ============================================================================
async def harvest_think_tanks(
    session: aiohttp.ClientSession, sem: asyncio.Semaphore
) -> int:
    """Harvest from various think tank websites."""
    log.info("  🏛️ Think Tanks...")
    found_urls = []

    # Brookings publications with DOCX
    brookings_url = "https://www.brookings.edu/wp-json/wp/v2/posts?per_page=100"
    try:
        async with session.get(
            brookings_url, timeout=aiohttp.ClientTimeout(total=30)
        ) as resp:
            if resp.status == 200:
                posts = await resp.json()
                for post in posts:
                    content = post.get("content", {}).get("rendered", "")
                    import re

                    docx_links = re.findall(
                        r'href="([^"]+\.docx)"', content, re.IGNORECASE
                    )
                    for link in docx_links:
                        if should_download(link):
                            found_urls.append(link)
    except Exception:
        pass

    # RAND publications
    rand_url = "https://www.rand.org/pubs.html"
    try:
        async with session.get(
            rand_url, timeout=aiohttp.ClientTimeout(total=30)
        ) as resp:
            if resp.status == 200:
                text = await resp.text()
                import re

                docx_links = re.findall(r'href="([^"]+\.docx)"', text, re.IGNORECASE)
                for link in docx_links:
                    if not link.startswith("http"):
                        link = f"https://www.rand.org{link}"
                    if should_download(link):
                        found_urls.append(link)
    except Exception:
        pass

    # Urban Institute
    urban_url = "https://www.urban.org/research"
    try:
        async with session.get(
            urban_url, timeout=aiohttp.ClientTimeout(total=30)
        ) as resp:
            if resp.status == 200:
                text = await resp.text()
                import re

                docx_links = re.findall(r'href="([^"]+\.docx)"', text, re.IGNORECASE)
                for link in docx_links:
                    if not link.startswith("http"):
                        link = f"https://www.urban.org{link}"
                    if should_download(link):
                        found_urls.append(link)
    except Exception:
        pass

    if found_urls:
        log.info(f"    Think Tanks: {len(found_urls)} new URLs")
        for i in range(0, len(found_urls), 10):
            if not running:
                break
            batch = found_urls[i : i + 10]
            tasks = [
                download_file(
                    session,
                    url,
                    "ThinkTank",
                    sem,
                    category="research",
                    subdir="ThinkTanks",
                )
                for url in batch
            ]
            await asyncio.gather(*tasks)

    return len(found_urls)


# ============================================================================
# International Organizations (UN, World Bank docs)
# ============================================================================
async def harvest_un_docs(
    session: aiohttp.ClientSession, sem: asyncio.Semaphore
) -> int:
    """Harvest from UN Digital Library."""
    log.info("  🇺🇳 UN Documents...")
    found_urls = []

    # UN Digital Library OAI-PMH
    url = "https://digitallibrary.un.org/oai2d?verb=ListRecords&metadataPrefix=oai_dc&set=documents"

    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=60)) as resp:
            if resp.status == 200:
                text = await resp.text()
                root = ET.fromstring(text)
                ns = {
                    "oai": "http://www.openarchives.org/OAI/2.0/",
                    "dc": "http://purl.org/dc/elements/1.1/",
                }

                for record in root.findall(".//oai:record", ns):
                    identifiers = record.findall(".//dc:identifier", ns)
                    for ident in identifiers:
                        url_text = ident.text or ""
                        if url_text.lower().endswith(".docx") and should_download(
                            url_text
                        ):
                            found_urls.append(url_text)
    except Exception:
        pass

    if found_urls:
        log.info(f"    UN Docs: {len(found_urls)} new URLs")
        for url in found_urls[:30]:
            await download_file(
                session, url, "UN", sem, category="research", subdir="UN"
            )

    return len(found_urls)


async def harvest_worldbank_docs(
    session: aiohttp.ClientSession, sem: asyncio.Semaphore
) -> int:
    """Harvest from World Bank Documents & Reports."""
    log.info("  🏦 World Bank Documents...")
    found_urls = []

    # World Bank Documents API
    url = "https://search.worldbank.org/api/v2/wds?format=json&doctype=all&qterm=docx&rows=100"

    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=30)) as resp:
            if resp.status == 200:
                data = await resp.json()
                docs = data.get("documents", {})

                for doc_id, doc in docs.items():
                    if isinstance(doc, dict):
                        pdf_url = doc.get("pdfurl", "")
                        # Try to find DOCX version
                        if pdf_url:
                            docx_url = pdf_url.replace(".pdf", ".docx")
                            if should_download(docx_url):
                                found_urls.append(docx_url)
    except Exception:
        pass

    if found_urls:
        log.info(f"    World Bank: {len(found_urls)} new URLs")
        for url in found_urls[:30]:
            await download_file(
                session, url, "WorldBank", sem, category="research", subdir="WorldBank"
            )

    return len(found_urls)


# ============================================================================
# PubMed Central
# ============================================================================
async def harvest_pmc(session: aiohttp.ClientSession, sem: asyncio.Semaphore) -> int:
    """Harvest supplementary DOCX from PubMed Central."""
    log.info("  🔬 PubMed Central...")
    found_urls = []

    # PMC OAI-PMH for supplementary materials
    url = "https://www.ncbi.nlm.nih.gov/pmc/oai/oai.cgi?verb=ListRecords&metadataPrefix=pmc&from=2024-01-01"

    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=60)) as resp:
            if resp.status == 200:
                text = await resp.text()
                # Look for supplementary material URLs
                import re

                # Find PMC IDs and check for supplementary DOCX
                pmc_ids = re.findall(r"PMC\d+", text)
                for pmc_id in pmc_ids[:50]:  # Limit to 50
                    supp_url = (
                        f"https://www.ncbi.nlm.nih.gov/pmc/articles/{pmc_id}/bin/"
                    )
                    try:
                        async with session.get(
                            supp_url, timeout=aiohttp.ClientTimeout(total=10)
                        ) as supp_resp:
                            if supp_resp.status == 200:
                                supp_text = await supp_resp.text()
                                docx_files = re.findall(
                                    r'href="([^"]+\.docx)"', supp_text, re.IGNORECASE
                                )
                                for f in docx_files:
                                    full_url = f"https://www.ncbi.nlm.nih.gov{f}"
                                    if should_download(full_url):
                                        found_urls.append(full_url)
                    except Exception:
                        pass
                    await asyncio.sleep(0.3)  # Rate limit
    except Exception:
        pass

    if found_urls:
        log.info(f"    PMC: {len(found_urls)} new URLs")
        for i in range(0, len(found_urls), 10):
            if not running:
                break
            batch = found_urls[i : i + 10]
            tasks = [
                download_file(
                    session, url, "PMC", sem, category="research", subdir="PMC"
                )
                for url in batch
            ]
            await asyncio.gather(*tasks)

    return len(found_urls)


# ============================================================================
# EUR-Lex (EU Law)
# ============================================================================
async def harvest_eurlex(session: aiohttp.ClientSession, sem: asyncio.Semaphore) -> int:
    """Harvest from EUR-Lex (EU legislation)."""
    log.info("  🇪🇺 EUR-Lex...")
    found_urls = []

    # EUR-Lex REST API search for DOCX documents
    url = "https://eur-lex.europa.eu/search.html?qid=1&text=docx&scope=EURLEX&type=quick&lang=en&format=DOCX"

    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=30)) as resp:
            if resp.status == 200:
                text = await resp.text()
                import re

                # Find DOCX download links
                docx_links = re.findall(
                    r'href="([^"]+format=DOCX[^"]*)"', text, re.IGNORECASE
                )
                for link in docx_links:
                    if not link.startswith("http"):
                        link = f"https://eur-lex.europa.eu{link}"
                    if should_download(link):
                        found_urls.append(link)
    except Exception:
        pass

    if found_urls:
        log.info(f"    EUR-Lex: {len(found_urls)} new URLs")
        for url in found_urls[:30]:
            await download_file(
                session, url, "EUR-Lex", sem, category="other", subdir="EUR_Lex"
            )

    return len(found_urls)


# ============================================================================
# Main Harvesting Logic
# ============================================================================
def count_files() -> int:
    """Count total DOCX files."""
    return sum(1 for _ in DATA_DIR.rglob("*.docx"))


def get_total_size() -> str:
    """Get total size of downloaded files."""
    total = sum(f.stat().st_size for f in DATA_DIR.rglob("*.docx") if f.is_file())
    return format_size(total)


async def run_harvest_cycle(
    session: aiohttp.ClientSession, sem: asyncio.Semaphore
) -> int:
    """Run one complete harvest cycle with parallel source harvesting."""
    total_found = 0

    # Dataverse sources (research repositories) - run in parallel batches
    log.info("📚 Dataverse Sources...")
    dataverse_tasks = [
        harvest_dataverse(session, sem, name, url) for name, url in DATAVERSE_SOURCES
    ]
    # Run 5 at a time to avoid overwhelming
    for i in range(0, len(dataverse_tasks), 5):
        if not running:
            break
        batch = dataverse_tasks[i : i + 5]
        results = await asyncio.gather(*batch, return_exceptions=True)
        for r in results:
            if isinstance(r, int):
                total_found += r

    # CKAN Portals - run in parallel batches
    log.info("🏛️ CKAN Portals (Government & International)...")
    ckan_tasks = [
        harvest_ckan(session, sem, name, url, category)
        for name, url, category in CKAN_PORTALS
    ]
    for i in range(0, len(ckan_tasks), 10):
        if not running:
            break
        batch = ckan_tasks[i : i + 10]
        results = await asyncio.gather(*batch, return_exceptions=True)
        for r in results:
            if isinstance(r, int):
                total_found += r

    # OAI-PMH Repositories - run in parallel
    if OAI_REPOS:
        log.info("🎓 University Repositories (OAI-PMH)...")
        oai_tasks = [
            harvest_oai_pmh(session, sem, name, url, category)
            for name, url, category in OAI_REPOS
        ]
        results = await asyncio.gather(*oai_tasks, return_exceptions=True)
        for r in results:
            if isinstance(r, int):
                total_found += r

    # Research repositories - run in parallel
    log.info("🔬 Research Repositories...")
    research_tasks = [
        harvest_osf(session, sem),
        harvest_figshare(session, sem),
        harvest_zenodo(session, sem),
        harvest_dryad(session, sem),
        harvest_eu_data(session, sem),
        harvest_mendeley(session, sem),
        harvest_arxiv(session, sem),
        harvest_pmc(session, sem),
    ]
    results = await asyncio.gather(*research_tasks, return_exceptions=True)
    for r in results:
        if isinstance(r, int):
            total_found += r

    # Government/Medical APIs - run in parallel
    log.info("🏥 Medical & Government APIs...")
    gov_tasks = [
        harvest_clinical_trials(session, sem),
        harvest_nasa_ntrs(session, sem),
        harvest_nara(session, sem),
        harvest_fda(session, sem),
        harvest_nih_reporter(session, sem),
        harvest_gao(session, sem),
        harvest_loc(session, sem),
        harvest_uk_archives(session, sem),
    ]
    results = await asyncio.gather(*gov_tasks, return_exceptions=True)
    for r in results:
        if isinstance(r, int):
            total_found += r

    # Legal & Regulatory Sources
    log.info("⚖️ Legal & Regulatory...")
    legal_tasks = [
        harvest_courtlistener(session, sem),
        harvest_caselaw(session, sem),
        harvest_sec_edgar(session, sem),
        harvest_eurlex(session, sem),
    ]
    results = await asyncio.gather(*legal_tasks, return_exceptions=True)
    for r in results:
        if isinstance(r, int):
            total_found += r

    # Patent Offices
    log.info("📜 Patent Offices...")
    patent_tasks = [
        harvest_uspto(session, sem),
        harvest_epo(session, sem),
    ]
    results = await asyncio.gather(*patent_tasks, return_exceptions=True)
    for r in results:
        if isinstance(r, int):
            total_found += r

    # Think Tanks & International Organizations
    log.info("🏛️ Think Tanks & International Orgs...")
    org_tasks = [
        harvest_think_tanks(session, sem),
        harvest_un_docs(session, sem),
        harvest_worldbank_docs(session, sem),
    ]
    results = await asyncio.gather(*org_tasks, return_exceptions=True)
    for r in results:
        if isinstance(r, int):
            total_found += r

    return total_found


async def main(once: bool = False, stats_only: bool = False):
    """Main entry point."""
    load_cache()

    file_count = count_files()
    total_size = get_total_size()

    if stats_only:
        # Query SQLite for cache stats
        downloaded_count = db_conn.execute(
            "SELECT COUNT(*) FROM urls WHERE status='downloaded'"
        ).fetchone()[0]
        failed_count = db_conn.execute(
            "SELECT COUNT(*) FROM urls WHERE status='failed'"
        ).fetchone()[0]
        total_cached = db_conn.execute("SELECT COUNT(*) FROM urls").fetchone()[0]

        print("\n📊 DOCX Harvester Statistics")
        print("=" * 50)
        print(f"📁 Total files:      {file_count:,}")
        print(f"💾 Total size:       {total_size}")
        print(f"✅ Downloaded URLs:  {downloaded_count:,}")
        print(f"❌ Failed URLs:      {failed_count:,}")
        print(f"📦 Total cached:     {total_cached:,}")
        print()
        print("📋 Configured Sources:")
        print(f"   Dataverse:        {len(DATAVERSE_SOURCES)}")
        print(f"   CKAN portals:     {len(CKAN_PORTALS)}")
        print(f"   OAI-PMH repos:    {len(OAI_REPOS)}")
        print(
            f"   OSF terms:        {len(SOURCES.get('osf', {}).get('search_terms', []))}"
        )
        return

    log.info("=" * 70)
    log.info("🚀 DOCX Harvester Starting")
    log.info(f"📁 Files: {file_count:,} | Size: {total_size}")
    log.info("=" * 70)

    # Increased limits for parallel harvesting
    # - 100 total connections (was 30)
    # - 10 per host (was 5) to respect rate limits
    # - 50 concurrent downloads (was 20)
    connector = aiohttp.TCPConnector(limit=100, limit_per_host=10)
    sem = asyncio.Semaphore(50)
    headers = {"User-Agent": "Mozilla/5.0 (compatible; DOCX Research Bot/1.0)"}

    cycle = 0

    async with aiohttp.ClientSession(connector=connector, headers=headers) as session:
        while running:
            cycle += 1
            file_count = count_files()
            total_size = get_total_size()

            log.info("")
            log.info("=" * 70)
            log.info(f"🔄 CYCLE {cycle} | Files: {file_count:,} | Size: {total_size}")
            log.info("=" * 70)

            if file_count >= 100000:
                log.info("🎉 Target of 100K files reached!")
                break

            cycle_found = await run_harvest_cycle(session, sem)

            file_count = count_files()
            log.info("")
            log.info(f"📊 Cycle {cycle} complete: {cycle_found} URLs processed")
            log.info(
                f"📊 Downloaded: {stats['downloaded']:,} | Failed: {stats['failed']:,} | Skipped: {stats['skipped']:,}"
            )
            log.info(f"📁 Total files: {file_count:,}")

            if once:
                log.info("Single cycle mode, exiting.")
                break

            if cycle_found == 0:
                log.info("No new content found, waiting 10 minutes...")
                await asyncio.sleep(600)
            else:
                log.info("Waiting 30 seconds before next cycle...")
                await asyncio.sleep(30)

    log.info("🏁 Harvester stopped")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="DOCX Harvester")
    parser.add_argument("--once", action="store_true", help="Run one cycle only")
    parser.add_argument("--stats", action="store_true", help="Show statistics only")
    args = parser.parse_args()

    asyncio.run(main(once=args.once, stats_only=args.stats))
