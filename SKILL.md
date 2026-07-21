---
name: geo-download
description: "Universal GEO dataset downloader with 3-tier strategy (GSM-level → Archive → FTP). Auto-downloads IDAT, CEL, BAM, FASTQ, H5, MTX, SF, BigBed, etc. from NCBI GEO. Optimized for China domestic networks. Pure Python, zero external dependencies."
---

# GEO Download Skill

> Universal GEO dataset downloader — works standalone OR as an OpenCode skill.
> `python geo_download.py GSE72872 --dir ./data` is all you need.

## Standalone Usage (any platform, any IDE)

This script has **zero dependencies** beyond Python 3.7+ stdlib:

```bash
# Just run it directly:
python geo_download.py GSE72872 --dir ./data

# Full help:
python geo_download.py --help
```

No pip install, no npm install, no environment setup.

## OpenCode Integration (optional)

When loaded via `skill("geo-download")`, the skill provides the same CLI but with
OpenCode's automatic context-aware help and session integration.

```python
# In OpenCode agent:
# Use the skill tool to load this skill
```

## How It Works

### 3-Tier Strategy (v2.0)

```
Phase 1: Fingerprint
  ├── Probe FTP accessibility
  ├── Get filelist.txt (exact sizes from GEO)
  ├── Probe GSM-level download (real file test)
  │   └── https://.../geo/download/?acc=GSM{id}&format=file&file={name}
  ├── Classify files (40+ types via classify_file())
  ├── Detect data type (methylation/affymetrix/single-cell/rnaseq)
  └── Parse GSM list

Phase 2: Dispatch (tried in order)
  ├── Strategy A (PREFERRED): GSM-level individual download
  │   └── Each file 4-50MB, aria2 infinite retry, no extraction needed
  ├── Strategy B (FALLBACK): Archive (RAW.tar) download
  │   └── Download → extract → verify each internal file
  └── Strategy C (LAST RESORT): Individual FTP download
      └── For datasets with no archive (processed data)

Phase 3: Integrity Pipeline
  ├── 5 checks: non-empty, not abuse page, size match, gzip CRC32, magic bytes
  ├── Post-extraction deep verify (for tar/zip)
  └── Auto-retry loop: delete corrupted → re-download → re-verify (max 3x)

Phase 4: Report
  ├── download_report.json
  └── failures.json (for --resume-failed)
```

### Key Parameters (China Network Optimized)

```bash
# Optimal parameters for China domestic networks
aria2c -j 2 \
  --always-resume=false \
  --max-resume-failure-tries=0 \
  --max-tries=0 \
  --retry-wait=10 \
  --connect-timeout=30 \
  --timeout=60 \
  --user-agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
```

### Critical Discovery: GSM-level URL Pattern

```
GSE-level:  /geo/download/?acc=GSE72872&file=xxx  → HTTP 404
GSM-level:  /geo/download/?acc=GSM1873683&file=xxx → HTTP 200 + real file
```

Files inside RAW.tar ARE individually accessible via GSM-level URLs.
This enables downloading 500 × 4MB files independently instead of one 2GB tar.

Tested on: GSE72872 (IDAT), GSE118274 (CEL), GSE192742 (H5/CSV),
           GSE105737 (BAM/BigBed), GSE205313 (SF)

## Supported Data Types

| Data Type | Format | Size | Strategy | Verification |
|-----------|--------|------|----------|--------------|
| Methylation | IDAT | ~4MB × 500 | GSM-level | gzip CRC32 + IDAT magic |
| Affymetrix | CEL | ~30MB × 50 | GSM-level | gzip CRC32 + CEL header |
| Single-cell | H5 / MTX / SF | ~1-100MB | GSM-level | gzip CRC32 |
| ChIP-seq | BAM / BigBed | 100MB-10GB | GSM-level / Archive | magic bytes |
| RNA-seq processed | TXT / CSV | < 100MB | FTP individual | gzip CRC32 |
| RNA-seq raw | BAM / FASTQ | 1-20GB | Archive / FTP | samtools / line count |

## File Structure

```
geo-download/
├── geo_download.py          # Main script (self-contained, 72 KB)
├── geo_verify.py            # Standalone verification
├── SKILL.md                 # This file (OpenCode skill definition)
├── README.md                # User documentation
└── .gitignore
```

## References

- GEO FTP: https://ftp.ncbi.nlm.nih.gov/geo/
- GEO Downloads: https://www.ncbi.nlm.nih.gov/geo/download/
- aria2 Manual: https://aria2.github.io/manual/en/aria2c.1.html
- GSE72872 Dataset: https://www.ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE72872

## Version

- v2.0 (2026-07-20): GSM-level individual download strategy
  - 3-tier strategy: GSM-level → Archive → FTP
  - 40+ file format classifier
  - Data type auto-detection
  - 5 dataset validation (methylation, CEL, single-cell, ChIP-seq)
- v1.1 (2026-06-30): Portable release, auto-download tools
- v1.0 (2026-06-25): Initial release, 500 IDAT files with 100% integrity
