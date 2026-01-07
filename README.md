# DOCX Benchmark

A collection of 15,000+ real-world DOCX files for benchmarking LLM document processing agents.

## Quick Start

```bash
# Install dependencies
pip install aiohttp aiofiles python-docx tqdm

# Run harvester (continuously)
python harvest.py

# Run one cycle only
python harvest.py --once

# Show statistics
python harvest.py --stats

# Analyze downloaded files
python analyze.py
```

## Scripts

| Script       | Purpose                                                              |
|--------------|----------------------------------------------------------------------|
| `harvest.py` | Downloads DOCX files from open data portals and research repositories |
| `analyze.py` | Analyzes downloaded files and generates statistics report            |

## Data Sources

The harvester collects DOCX files from:

**Research Repositories:**

- Dataverse installations (Harvard, Borealis, NTU, etc.)
- OSF (Open Science Framework)
- Figshare
- Zenodo

**Government Portals:**

- UK, AU, CA, EU and more via CKAN APIs

## Directory Structure

```
data/docx/
├── research/           # Academic & research documents
│   ├── Harvard_Dataverse/
│   ├── OSF/
│   ├── Borealis_Dataverse/
│   ├── Figshare/
│   ├── Zenodo/
│   └── ...
│
├── government/         # Government open data
│   ├── AU/
│   ├── CA/
│   ├── UK/
│   ├── EU/
│   └── ...
│
└── other/              # Miscellaneous

cache/                  # Download tracking
├── downloaded_urls.txt
├── failed_urls.txt
└── progress.json

reports/                # Analysis output
└── docx_analysis_*.json
```

## Current Statistics

- **~15,700 files** organized by source
- **~24 GB** total size
- Sources: Academic research, government documents, open data

## License

Data files are sourced from public repositories. Check individual file sources for licensing.
