#!/usr/bin/env python3
"""
DOCX Analysis Script
Analyzes all downloaded DOCX files and generates a comprehensive report.
"""

import json
import os
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import traceback

from docx import Document
from docx.opc.exceptions import PackageNotFoundError
from tqdm import tqdm

BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data" / "docx"
REPORT_DIR = BASE_DIR / "reports"
REPORT_DIR.mkdir(exist_ok=True)


def analyze_single_docx(file_path: str) -> Optional[Dict[str, Any]]:
    """Analyze a single DOCX file and return its metadata."""
    try:
        doc = Document(file_path)

        # Basic document info
        file_size = os.path.getsize(file_path)

        # Count paragraphs and words
        paragraphs = doc.paragraphs
        total_paragraphs = len(paragraphs)
        total_words = sum(len(p.text.split()) for p in paragraphs)
        total_chars = sum(len(p.text) for p in paragraphs)

        # Count tables
        tables = doc.tables
        num_tables = len(tables)
        table_cells = 0
        table_rows = 0
        for table in tables:
            table_rows += len(table.rows)
            for row in table.rows:
                table_cells += len(row.cells)

        # Count images (inline shapes and shapes)
        num_images = 0
        for rel in doc.part.rels.values():
            if "image" in rel.reltype:
                num_images += 1

        # Count sections (approximate page count)
        sections = doc.sections
        num_sections = len(sections)

        # Estimate page count (rough approximation: ~500 words per page)
        estimated_pages = max(1, total_words // 500) if total_words > 0 else 1

        # Check for headers/footers
        has_header = False
        has_footer = False
        for section in sections:
            if section.header and section.header.paragraphs:
                if any(p.text.strip() for p in section.header.paragraphs):
                    has_header = True
            if section.footer and section.footer.paragraphs:
                if any(p.text.strip() for p in section.footer.paragraphs):
                    has_footer = True

        # Check for lists (bulleted or numbered)
        has_lists = False
        for p in paragraphs:
            if p._element.pPr is not None:
                numPr = p._element.pPr.find(
                    ".//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}numPr"
                )
                if numPr is not None:
                    has_lists = True
                    break

        # Check for hyperlinks
        num_hyperlinks = len(doc.part.rels)

        # Core properties
        core_props = doc.core_properties
        author = core_props.author or ""
        title = core_props.title or ""
        subject = core_props.subject or ""
        created = core_props.created
        modified = core_props.modified

        # Language detection (simple heuristic based on common words)
        text_sample = " ".join(p.text for p in paragraphs[:50])[:5000].lower()

        # Detect document language (simple heuristic)
        language = "unknown"
        if any(
            w in text_sample
            for w in ["the", "and", "is", "are", "this", "that", "with"]
        ):
            language = "english"
        elif any(
            w in text_sample for w in ["der", "die", "das", "und", "ist", "ein", "eine"]
        ):
            language = "german"
        elif any(
            w in text_sample
            for w in ["le", "la", "les", "de", "et", "est", "un", "une"]
        ):
            language = "french"
        elif any(
            w in text_sample
            for w in ["el", "la", "los", "las", "de", "y", "es", "un", "una"]
        ):
            language = "spanish"
        elif any(w in text_sample for w in ["il", "la", "di", "e", "che", "un", "una"]):
            language = "italian"
        elif any(
            w in text_sample for w in ["o", "a", "de", "e", "que", "do", "da", "em"]
        ):
            language = "portuguese"
        elif any(w in text_sample for w in ["и", "в", "на", "с", "по", "из", "не"]):
            language = "russian"
        elif any(ord(c) > 0x4E00 and ord(c) < 0x9FFF for c in text_sample[:500]):
            language = "chinese"
        elif any(ord(c) > 0x3040 and ord(c) < 0x30FF for c in text_sample[:500]):
            language = "japanese"
        elif any(ord(c) > 0xAC00 and ord(c) < 0xD7A3 for c in text_sample[:500]):
            language = "korean"
        elif any(ord(c) > 0x0600 and ord(c) < 0x06FF for c in text_sample[:500]):
            language = "arabic"

        # Check for styles
        styles_used = set()
        for p in paragraphs:
            if p.style and p.style.name:
                styles_used.add(p.style.name)

        # Check for bold/italic text
        has_bold = False
        has_italic = False
        for p in paragraphs:
            for run in p.runs:
                if run.bold:
                    has_bold = True
                if run.italic:
                    has_italic = True
                if has_bold and has_italic:
                    break
            if has_bold and has_italic:
                break

        return {
            "file_path": str(file_path),
            "file_name": os.path.basename(file_path),
            "file_size_bytes": file_size,
            "file_size_kb": round(file_size / 1024, 2),
            "file_size_mb": round(file_size / (1024 * 1024), 3),
            "total_paragraphs": total_paragraphs,
            "total_words": total_words,
            "total_chars": total_chars,
            "estimated_pages": estimated_pages,
            "num_tables": num_tables,
            "table_rows": table_rows,
            "table_cells": table_cells,
            "num_images": num_images,
            "num_sections": num_sections,
            "has_header": has_header,
            "has_footer": has_footer,
            "has_lists": has_lists,
            "has_bold": has_bold,
            "has_italic": has_italic,
            "num_hyperlinks": num_hyperlinks,
            "num_styles": len(styles_used),
            "styles": list(styles_used)[:10],  # Top 10 styles
            "language": language,
            "author": author[:100] if author else "",
            "title": title[:200] if title else "",
            "subject": subject[:200] if subject else "",
            "created": created.isoformat() if created else None,
            "modified": modified.isoformat() if modified else None,
            "status": "success",
        }

    except PackageNotFoundError:
        return {
            "file_path": str(file_path),
            "file_name": os.path.basename(file_path),
            "file_size_bytes": os.path.getsize(file_path)
            if os.path.exists(file_path)
            else 0,
            "status": "error",
            "error": "Invalid DOCX package",
        }
    except Exception as e:
        return {
            "file_path": str(file_path),
            "file_name": os.path.basename(file_path),
            "file_size_bytes": os.path.getsize(file_path)
            if os.path.exists(file_path)
            else 0,
            "status": "error",
            "error": str(e)[:200],
        }


def collect_docx_files(data_dir: Path) -> List[Path]:
    """Collect all DOCX files from the data directory."""
    files = []
    for f in data_dir.rglob("*.docx"):
        if f.is_file():
            files.append(f)
    return files


def generate_report(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Generate a comprehensive analysis report."""

    successful = [r for r in results if r.get("status") == "success"]
    failed = [r for r in results if r.get("status") == "error"]

    # Basic stats
    total_files = len(results)
    success_count = len(successful)
    error_count = len(failed)

    if not successful:
        return {
            "total_files": total_files,
            "successful_analyses": 0,
            "failed_analyses": error_count,
            "error": "No files successfully analyzed",
        }

    # Size statistics
    sizes_bytes = [r["file_size_bytes"] for r in successful]
    sizes_mb = [r["file_size_mb"] for r in successful]
    total_size_gb = sum(sizes_bytes) / (1024**3)

    # Word/page statistics
    words = [r["total_words"] for r in successful]
    pages = [r["estimated_pages"] for r in successful]
    paragraphs = [r["total_paragraphs"] for r in successful]

    # Table statistics
    with_tables = [r for r in successful if r["num_tables"] > 0]
    table_counts = [r["num_tables"] for r in with_tables]

    # Image statistics
    with_images = [r for r in successful if r["num_images"] > 0]
    image_counts = [r["num_images"] for r in with_images]

    # Feature statistics
    with_headers = sum(1 for r in successful if r["has_header"])
    with_footers = sum(1 for r in successful if r["has_footer"])
    with_lists = sum(1 for r in successful if r["has_lists"])
    with_bold = sum(1 for r in successful if r["has_bold"])
    with_italic = sum(1 for r in successful if r["has_italic"])

    # Language distribution
    language_dist = Counter(r["language"] for r in successful)

    # Size distribution buckets
    size_buckets = {
        "tiny (<10KB)": 0,
        "small (10-100KB)": 0,
        "medium (100KB-1MB)": 0,
        "large (1-10MB)": 0,
        "very_large (>10MB)": 0,
    }
    for s in sizes_bytes:
        if s < 10 * 1024:
            size_buckets["tiny (<10KB)"] += 1
        elif s < 100 * 1024:
            size_buckets["small (10-100KB)"] += 1
        elif s < 1024 * 1024:
            size_buckets["medium (100KB-1MB)"] += 1
        elif s < 10 * 1024 * 1024:
            size_buckets["large (1-10MB)"] += 1
        else:
            size_buckets["very_large (>10MB)"] += 1

    # Page count distribution
    page_buckets = {
        "1 page": 0,
        "2-5 pages": 0,
        "6-20 pages": 0,
        "21-50 pages": 0,
        "51-100 pages": 0,
        ">100 pages": 0,
    }
    for p in pages:
        if p == 1:
            page_buckets["1 page"] += 1
        elif p <= 5:
            page_buckets["2-5 pages"] += 1
        elif p <= 20:
            page_buckets["6-20 pages"] += 1
        elif p <= 50:
            page_buckets["21-50 pages"] += 1
        elif p <= 100:
            page_buckets["51-100 pages"] += 1
        else:
            page_buckets[">100 pages"] += 1

    # Document complexity score (0-100)
    def calc_complexity(r):
        score = 0
        if r["num_tables"] > 0:
            score += 20
        if r["num_tables"] > 5:
            score += 10
        if r["num_images"] > 0:
            score += 15
        if r["num_images"] > 5:
            score += 10
        if r["has_header"]:
            score += 5
        if r["has_footer"]:
            score += 5
        if r["has_lists"]:
            score += 10
        if r["has_bold"] or r["has_italic"]:
            score += 5
        if r["total_words"] > 1000:
            score += 10
        if r["total_words"] > 5000:
            score += 10
        return min(100, score)

    complexity_scores = [calc_complexity(r) for r in successful]

    complexity_buckets = {
        "simple (0-20)": sum(1 for s in complexity_scores if s <= 20),
        "basic (21-40)": sum(1 for s in complexity_scores if 21 <= s <= 40),
        "moderate (41-60)": sum(1 for s in complexity_scores if 41 <= s <= 60),
        "complex (61-80)": sum(1 for s in complexity_scores if 61 <= s <= 80),
        "very_complex (81-100)": sum(1 for s in complexity_scores if s > 80),
    }

    # Top largest files
    sorted_by_size = sorted(
        successful, key=lambda x: x["file_size_bytes"], reverse=True
    )[:20]

    # Top files with most tables
    sorted_by_tables = sorted(successful, key=lambda x: x["num_tables"], reverse=True)[
        :20
    ]

    # Top files with most images
    sorted_by_images = sorted(successful, key=lambda x: x["num_images"], reverse=True)[
        :20
    ]

    # Top longest documents
    sorted_by_words = sorted(successful, key=lambda x: x["total_words"], reverse=True)[
        :20
    ]

    # Error analysis
    error_types = Counter(r.get("error", "Unknown") for r in failed)

    report = {
        "generated_at": datetime.now().isoformat(),
        "summary": {
            "total_files": total_files,
            "successful_analyses": success_count,
            "failed_analyses": error_count,
            "success_rate": round(success_count / total_files * 100, 2)
            if total_files > 0
            else 0,
            "total_size_gb": round(total_size_gb, 2),
        },
        "size_statistics": {
            "min_size_kb": round(min(sizes_bytes) / 1024, 2),
            "max_size_kb": round(max(sizes_bytes) / 1024, 2),
            "max_size_mb": round(max(sizes_bytes) / (1024 * 1024), 2),
            "avg_size_kb": round(sum(sizes_bytes) / len(sizes_bytes) / 1024, 2),
            "median_size_kb": round(
                sorted(sizes_bytes)[len(sizes_bytes) // 2] / 1024, 2
            ),
            "size_distribution": size_buckets,
        },
        "content_statistics": {
            "total_words": sum(words),
            "total_paragraphs": sum(paragraphs),
            "total_estimated_pages": sum(pages),
            "avg_words_per_doc": round(sum(words) / len(words), 1),
            "avg_pages_per_doc": round(sum(pages) / len(pages), 1),
            "min_words": min(words),
            "max_words": max(words),
            "page_distribution": page_buckets,
        },
        "table_statistics": {
            "docs_with_tables": len(with_tables),
            "docs_with_tables_pct": round(len(with_tables) / success_count * 100, 2),
            "total_tables": sum(r["num_tables"] for r in successful),
            "avg_tables_per_doc": round(
                sum(r["num_tables"] for r in successful) / success_count, 2
            ),
            "max_tables_in_doc": max(table_counts) if table_counts else 0,
        },
        "image_statistics": {
            "docs_with_images": len(with_images),
            "docs_with_images_pct": round(len(with_images) / success_count * 100, 2),
            "total_images": sum(r["num_images"] for r in successful),
            "avg_images_per_doc": round(
                sum(r["num_images"] for r in successful) / success_count, 2
            ),
            "max_images_in_doc": max(image_counts) if image_counts else 0,
        },
        "formatting_features": {
            "with_headers": with_headers,
            "with_headers_pct": round(with_headers / success_count * 100, 2),
            "with_footers": with_footers,
            "with_footers_pct": round(with_footers / success_count * 100, 2),
            "with_lists": with_lists,
            "with_lists_pct": round(with_lists / success_count * 100, 2),
            "with_bold": with_bold,
            "with_bold_pct": round(with_bold / success_count * 100, 2),
            "with_italic": with_italic,
            "with_italic_pct": round(with_italic / success_count * 100, 2),
        },
        "language_distribution": dict(language_dist.most_common(15)),
        "complexity_distribution": complexity_buckets,
        "complexity_stats": {
            "avg_complexity": round(sum(complexity_scores) / len(complexity_scores), 1),
            "min_complexity": min(complexity_scores),
            "max_complexity": max(complexity_scores),
        },
        "top_largest_files": [
            {"file": r["file_name"], "size_mb": r["file_size_mb"]}
            for r in sorted_by_size[:10]
        ],
        "top_most_tables": [
            {"file": r["file_name"], "tables": r["num_tables"]}
            for r in sorted_by_tables[:10]
            if r["num_tables"] > 0
        ],
        "top_most_images": [
            {"file": r["file_name"], "images": r["num_images"]}
            for r in sorted_by_images[:10]
            if r["num_images"] > 0
        ],
        "top_longest_docs": [
            {
                "file": r["file_name"],
                "words": r["total_words"],
                "est_pages": r["estimated_pages"],
            }
            for r in sorted_by_words[:10]
        ],
        "error_analysis": dict(error_types.most_common(10)) if failed else {},
    }

    return report


def print_report(report: Dict[str, Any]):
    """Print a formatted report to console."""
    print("\n" + "=" * 80)
    print("📊 DOCX ANALYSIS REPORT")
    print("=" * 80)
    print(f"Generated: {report['generated_at']}")

    s = report["summary"]
    print(f"\n📁 SUMMARY")
    print(f"   Total files analyzed: {s['total_files']:,}")
    print(f"   Successful: {s['successful_analyses']:,} ({s['success_rate']}%)")
    print(f"   Failed: {s['failed_analyses']:,}")
    print(f"   Total size: {s['total_size_gb']:.2f} GB")

    if "size_statistics" in report:
        sz = report["size_statistics"]
        print(f"\n📏 SIZE STATISTICS")
        print(f"   Min: {sz['min_size_kb']:.2f} KB")
        print(f"   Max: {sz['max_size_mb']:.2f} MB")
        print(f"   Average: {sz['avg_size_kb']:.2f} KB")
        print(f"   Median: {sz['median_size_kb']:.2f} KB")
        print(f"\n   Size Distribution:")
        for bucket, count in sz["size_distribution"].items():
            pct = (
                count / s["successful_analyses"] * 100
                if s["successful_analyses"] > 0
                else 0
            )
            bar = "█" * int(pct / 2)
            print(f"      {bucket:20s}: {count:6,} ({pct:5.1f}%) {bar}")

    if "content_statistics" in report:
        cs = report["content_statistics"]
        print(f"\n📝 CONTENT STATISTICS")
        print(f"   Total words: {cs['total_words']:,}")
        print(f"   Total paragraphs: {cs['total_paragraphs']:,}")
        print(f"   Total estimated pages: {cs['total_estimated_pages']:,}")
        print(f"   Avg words/doc: {cs['avg_words_per_doc']:,.1f}")
        print(f"   Avg pages/doc: {cs['avg_pages_per_doc']:.1f}")
        print(f"   Word range: {cs['min_words']:,} - {cs['max_words']:,}")
        print(f"\n   Page Distribution:")
        for bucket, count in cs["page_distribution"].items():
            pct = (
                count / s["successful_analyses"] * 100
                if s["successful_analyses"] > 0
                else 0
            )
            bar = "█" * int(pct / 2)
            print(f"      {bucket:15s}: {count:6,} ({pct:5.1f}%) {bar}")

    if "table_statistics" in report:
        ts = report["table_statistics"]
        print(f"\n📊 TABLE STATISTICS")
        print(
            f"   Docs with tables: {ts['docs_with_tables']:,} ({ts['docs_with_tables_pct']}%)"
        )
        print(f"   Total tables: {ts['total_tables']:,}")
        print(f"   Avg tables/doc: {ts['avg_tables_per_doc']:.2f}")
        print(f"   Max tables in one doc: {ts['max_tables_in_doc']}")

    if "image_statistics" in report:
        ims = report["image_statistics"]
        print(f"\n🖼️ IMAGE STATISTICS")
        print(
            f"   Docs with images: {ims['docs_with_images']:,} ({ims['docs_with_images_pct']}%)"
        )
        print(f"   Total images: {ims['total_images']:,}")
        print(f"   Avg images/doc: {ims['avg_images_per_doc']:.2f}")
        print(f"   Max images in one doc: {ims['max_images_in_doc']}")

    if "formatting_features" in report:
        ff = report["formatting_features"]
        print(f"\n✨ FORMATTING FEATURES")
        print(f"   With headers: {ff['with_headers']:,} ({ff['with_headers_pct']}%)")
        print(f"   With footers: {ff['with_footers']:,} ({ff['with_footers_pct']}%)")
        print(f"   With lists: {ff['with_lists']:,} ({ff['with_lists_pct']}%)")
        print(f"   With bold text: {ff['with_bold']:,} ({ff['with_bold_pct']}%)")
        print(f"   With italic text: {ff['with_italic']:,} ({ff['with_italic_pct']}%)")

    if "language_distribution" in report:
        print(f"\n🌍 LANGUAGE DISTRIBUTION")
        for lang, count in report["language_distribution"].items():
            pct = (
                count / s["successful_analyses"] * 100
                if s["successful_analyses"] > 0
                else 0
            )
            bar = "█" * int(pct / 2)
            print(f"      {lang:15s}: {count:6,} ({pct:5.1f}%) {bar}")

    if "complexity_distribution" in report:
        print(f"\n🔧 COMPLEXITY DISTRIBUTION")
        cxs = report["complexity_stats"]
        print(f"   Avg complexity score: {cxs['avg_complexity']:.1f}/100")
        for bucket, count in report["complexity_distribution"].items():
            pct = (
                count / s["successful_analyses"] * 100
                if s["successful_analyses"] > 0
                else 0
            )
            bar = "█" * int(pct / 2)
            print(f"      {bucket:20s}: {count:6,} ({pct:5.1f}%) {bar}")

    if report.get("top_largest_files"):
        print(f"\n📦 TOP 10 LARGEST FILES")
        for i, f in enumerate(report["top_largest_files"], 1):
            print(f"   {i:2d}. {f['file'][:60]:60s} {f['size_mb']:8.2f} MB")

    if report.get("top_most_tables"):
        print(f"\n📊 TOP 10 DOCS WITH MOST TABLES")
        for i, f in enumerate(report["top_most_tables"][:10], 1):
            print(f"   {i:2d}. {f['file'][:60]:60s} {f['tables']:5d} tables")

    if report.get("top_longest_docs"):
        print(f"\n📖 TOP 10 LONGEST DOCUMENTS")
        for i, f in enumerate(report["top_longest_docs"], 1):
            print(
                f"   {i:2d}. {f['file'][:50]:50s} {f['words']:8,} words (~{f['est_pages']} pages)"
            )

    if report.get("error_analysis"):
        print(f"\n❌ ERROR ANALYSIS")
        for err, count in report["error_analysis"].items():
            print(f"   {err[:70]:70s}: {count}")

    print("\n" + "=" * 80)


def main():
    print("🔍 Collecting DOCX files...")
    files = collect_docx_files(DATA_DIR)
    print(f"   Found {len(files):,} DOCX files")

    if not files:
        print("No DOCX files found!")
        return

    print(f"\n📊 Analyzing files (this may take a while)...")

    results = []

    # Use multiprocessing for faster analysis
    with ProcessPoolExecutor(max_workers=8) as executor:
        futures = {executor.submit(analyze_single_docx, str(f)): f for f in files}

        with tqdm(total=len(files), desc="Analyzing", unit="file") as pbar:
            for future in as_completed(futures):
                result = future.result()
                if result:
                    results.append(result)
                pbar.update(1)

    print(f"\n✅ Analyzed {len(results):,} files")

    # Generate report
    print("📝 Generating report...")
    report = generate_report(results)

    # Print report
    print_report(report)

    # Save report to JSON
    report_file = (
        REPORT_DIR / f"docx_analysis_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    )
    with open(report_file, "w") as f:
        json.dump(report, f, indent=2)
    print(f"\n💾 Report saved to: {report_file}")

    # Save detailed results
    results_file = (
        REPORT_DIR / f"docx_details_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    )
    with open(results_file, "w") as f:
        json.dump(results, f, indent=2)
    print(f"💾 Detailed results saved to: {results_file}")


if __name__ == "__main__":
    main()
