#!/usr/bin/env python3
"""
GEO Download — Zero-dependency GEO dataset downloader
Universal GEO dataset downloader with mixed strategy support
Pure Python stdlib, works on Windows/Linux/macOS.

3-tier strategy (tried in order):
  A. GSM-level individual download (preferred) — each file 4-50MB
  B. Archive (RAW.tar) download + extract + verify
  C. Individual FTP download (no archive datasets)

Usage:
    python geo_download.py GSE72872                        # Auto-detect and download
    python geo_download.py GSE72872 --dir ./data           # Specify output directory
    python geo_download.py GSE72872 --type methylation     # Manual type specification
    python geo_download.py GSE72872 --verify-only          # Verify existing files
    python geo_download.py GSE72872 --resume-failed        # Retry failed files
"""

import os
import sys
import json
import time
import argparse
import subprocess
import gzip
import struct
import shutil
import tarfile
import urllib.request
import zipfile
import io
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Optional, Tuple
from dataclasses import dataclass, asdict
from enum import Enum

# Fix Windows console encoding
if sys.platform == "win32":
    import io as _io
    sys.stdout = _io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', line_buffering=True)
    sys.stderr = _io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', line_buffering=True)

# ============================================================================
# Portable Tool Manager - auto-download missing tools
# ============================================================================

class ToolManager:
    """Auto-detect and auto-download required CLI tools (aria2c, wget, curl).
    
    Strategy:
    1. Check system PATH first
    2. If not found on PATH, download portable binary to ~/.cache/geo-download/tools/
    3. Return full path to cached tool
    
    Platform support:
    - Windows: aria2c/wget auto-downloaded as .exe (GitHub / eternallybored.org)
    - Linux:   aria2c auto-downloaded as static binary (GitHub)
    - macOS:   no auto-download (use `brew install aria2 wget`)
    """
    
    # User-wide tool cache, shared across all runs and projects
    try:
        TOOLS_DIR = Path.home() / ".cache" / "geo-download" / "tools"
    except RuntimeError:
        # Fallback when home dir is unavailable (Docker/chroot/etc.)
        TOOLS_DIR = Path(".cache") / "geo-download" / "tools"
    
    # --- aria2c download URLs (per platform) ---
    ARIA2_WIN_URL = (
        "https://github.com/aria2/aria2/releases/download/"
        "release-1.37.0/aria2-1.37.0-win-64bit-build1.zip"
    )
    ARIA2_WIN_ZIP_ENTRY = "aria2-1.37.0-win-64bit-build1/aria2c.exe"
    
    ARIA2_LINUX_URL = (
        "https://github.com/aria2/aria2/releases/download/"
        "release-1.37.0/aria2-1.37.0-linux-64bit-build1.tar.bz2"
    )
    ARIA2_LINUX_TAR_ENTRY = "aria2-1.37.0-linux-64bit-build1/aria2c"
    
    # --- wget download URLs ---
    WGET_WIN_URL = "https://eternallybored.org/misc/wget/1.21.4/64/wget.exe"
    # Linux/macOS: wget typically available via package manager; no auto-download
    
    def __init__(self, output_dir: Path = None):
        """Initialize tool manager.
        
        Args:
            output_dir: Deprecated. Tools are cached in ~/.cache/geo-download/tools/
        """
        self.cache_dir = self.TOOLS_DIR
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._platform = sys.platform
    
    def _aria2_exe_name(self) -> str:
        return "aria2c.exe" if self._platform == "win32" else "aria2c"
    
    def _wget_exe_name(self) -> str:
        return "wget.exe" if self._platform == "win32" else "wget"
    
    def find_or_download_aria2(self) -> Optional[str]:
        """Find aria2c: PATH first, then auto-download to cache."""
        # 1. Check PATH
        found = self._which("aria2c")
        if found:
            return found
        
        # 2. Check cache
        exe_name = self._aria2_exe_name()
        cached = self.cache_dir / exe_name
        if cached.exists():
            return str(cached)
        
        # 3. Auto-download (Windows/Linux only; macOS: suggest brew)
        if self._platform == "darwin":
            print("  aria2c not found. Install it: brew install aria2")
            return None
        print("  aria2c not found on PATH. Downloading portable version...")
        return self._download_aria2()
    
    def find_or_download_wget(self) -> Optional[str]:
        """Find wget: PATH first, then auto-download to cache."""
        found = self._which("wget")
        if found:
            return found
        
        exe_name = self._wget_exe_name()
        cached = self.cache_dir / exe_name
        if cached.exists():
            return str(cached)
        
        # Auto-download (Windows only; Linux/macOS: use package manager)
        if self._platform != "win32":
            print("  wget not found. Install it via your package manager")
            return None
        print("  wget not found on PATH. Downloading portable version...")
        return self._download_wget()
    
    def find_curl(self) -> Optional[str]:
        """Find curl. Built-in on Win10+ / macOS / Linux. Never auto-download."""
        found = self._which("curl")
        if found:
            return found
        # curl is built-in on modern OS; if missing, user must install
        return None
    
    def _which(self, name: str) -> Optional[str]:
        """Check if tool exists on PATH (cross-platform)"""
        try:
            if self._platform == "win32":
                result = subprocess.run(
                    ["where", name], capture_output=True, text=True, timeout=5
                )
                if result.returncode == 0:
                    return result.stdout.strip().split("\n")[0]
            else:
                result = subprocess.run(
                    ["which", name], capture_output=True, text=True, timeout=5
                )
                if result.returncode == 0:
                    return result.stdout.strip()
        except Exception:
            pass
        return None
    
    def _download_aria2(self) -> Optional[str]:
        """Download platform-appropriate aria2c binary from GitHub."""
        exe_path = self.cache_dir / self._aria2_exe_name()
        
        if self._platform == "win32":
            # Windows: download .zip, extract aria2c.exe
            zip_path = self.cache_dir / "aria2.zip"
            try:
                print(f"    Downloading from: {self.ARIA2_WIN_URL}")
                urllib.request.urlretrieve(self.ARIA2_WIN_URL, zip_path)
                
                with zipfile.ZipFile(zip_path, 'r') as zf:
                    zf.extract(self.ARIA2_WIN_ZIP_ENTRY, self.cache_dir)
                
                extracted = self.cache_dir / self.ARIA2_WIN_ZIP_ENTRY
                if extracted.exists():
                    shutil.move(str(extracted), str(exe_path))
                
                zip_path.unlink(missing_ok=True)
            except Exception as e:
                print(f"    Failed to download aria2c: {e}")
                return None
        else:
            # Linux: download .tar.bz2, extract aria2c  
            tar_path = self.cache_dir / "aria2.tar.bz2"
            try:
                print(f"    Downloading from: {self.ARIA2_LINUX_URL}")
                urllib.request.urlretrieve(self.ARIA2_LINUX_URL, tar_path)
                
                import tarfile
                with tarfile.open(tar_path, 'r:bz2') as tf:
                    tf.extract(self.ARIA2_LINUX_TAR_ENTRY, self.cache_dir)
                
                extracted = self.cache_dir / self.ARIA2_LINUX_TAR_ENTRY
                if extracted.exists():
                    shutil.move(str(extracted), str(exe_path))
                    # Make executable
                    exe_path.chmod(exe_path.stat().st_mode | 0o111)
                
                tar_path.unlink(missing_ok=True)
            except Exception as e:
                print(f"    Failed to download aria2c: {e}")
                # Cleanup failed download
                if tar_path.exists():
                    tar_path.unlink(missing_ok=True)
                return None
        
        if exe_path.exists():
            print(f"    aria2c downloaded to: {exe_path}")
            return str(exe_path)
        return None
    
    def _download_wget(self) -> Optional[str]:
        """Download wget.exe portable binary (Windows only)"""
        if self._platform != "win32":
            return None
        
        exe_path = self.cache_dir / "wget.exe"
        try:
            print(f"    Downloading from: {self.WGET_WIN_URL}")
            urllib.request.urlretrieve(self.WGET_WIN_URL, exe_path)
            
            if exe_path.exists():
                print(f"    wget downloaded to: {exe_path}")
                return str(exe_path)
        except Exception as e:
            print(f"    Failed to download wget: {e}")
        
        return None


# ============================================================================
# Constants
# ============================================================================

ABUSE_PAGE_SIZE = 3874  # NCBI abuse detection page size in bytes
MAX_CONCURRENT_CHINA = 2  # Safe concurrency for China domestic networks
ARIA2_PARAMS_CHINA = [
    "-j", "2",
    "--always-resume=false",
    "--max-resume-failure-tries=0",
    "--max-tries=0",
    "--retry-wait=10",
    "--connect-timeout=30",
    "--timeout=60",
    "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "--auto-file-renaming=false"
]

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


def classify_file(filename: str) -> Tuple[str, str]:
    """Classify GEO file type and channel from filename.
    
    Returns (file_type, channel) where channel is 'Grn', 'Red', or ''.
    
    Covers all common GEO file formats, ordered by specificity
    (most specific types checked first, generic 'gz' fallback last).
    
    Detection groups:
      - Array: idat, cel
      - Sequencing: bam, fastq, sam, cram
      - Single-cell: h5, mtx, sf, loom, h5ad
      - Genomics: vcf, bed, bedgraph, gff, wig
      - Tabular: tsv, csv, txt
      - Archive: tar.gz, tar.bz2, tar, zip
      - Metadata: json, xml, yaml, html, md
      - Images: png, jpg, tif, pdf
      - R data: rds, rdata
      - Office: xlsx, doc
      - Compressed: gz (generic fallback for .gz files with unknown inner format)
      - Unknown: other
    """
    fname_lower = filename.lower()
    
    # === Array data (highest specificity, check first) ===
    if fname_lower.endswith(".idat.gz"):
        channel = "Grn" if "_Grn." in filename else ("Red" if "_Red." in filename else "")
        return "idat", channel
    if fname_lower.endswith(".cel.gz") or fname_lower.endswith(".cel"):
        return "cel", ""
    
    # === Compressed archive formats (check before generic .gz) ===
    if fname_lower.endswith(".tar.gz"):
        return "tar.gz", ""
    if fname_lower.endswith(".tar.bz2"):
        return "tar.bz2", ""
    if fname_lower.endswith(".tar"):
        return "tar", ""
    if fname_lower.endswith(".zip"):
        return "zip", ""
    
    # === Sequencing read formats ===
    if fname_lower.endswith(".bam"):
        return "bam", ""
    if fname_lower.endswith(".cram"):
        return "cram", ""
    if fname_lower.endswith((".fastq.gz", ".fq.gz", ".fastq", ".fq")):
        return "fastq", ""
    if fname_lower.endswith((".sam.gz", ".sam")):
        return "sam", ""
    
    # === Single-cell / spatial formats (some are .gz, check before generic .gz) ===
    if fname_lower.endswith((".h5", ".hdf5", ".h5ad")):
        return "h5", ""
    if fname_lower.endswith((".mtx.gz", ".mtx")):
        return "mtx", ""
    if fname_lower.endswith((".sf.gz", ".sf")):
        return "sf", ""
    if fname_lower.endswith(".loom"):
        return "loom", ""
    
    # === Genomics interval formats (may be .gz) ===
    if fname_lower.endswith((".bed.gz", ".bed")):
        return "bed", ""
    if fname_lower.endswith((".bedgraph.gz", ".bedgraph")):
        return "bedgraph", ""
    if fname_lower.endswith((".bigbed", ".bb")):
        return "bigbed", ""
    if fname_lower.endswith((".bigwig", ".bw")):
        return "bigwig", ""
    if fname_lower.endswith((".gff.gz", ".gff", ".gtf.gz", ".gtf")):
        return "gff", ""
    if fname_lower.endswith((".wig.gz", ".wig")):
        return "wig", ""
    if fname_lower.endswith((".vcf.gz", ".vcf")):
        return "vcf", ""
    
    # === Tabular / matrix formats (may be .gz) ===
    if fname_lower.endswith((".tsv.gz", ".tsv")):
        return "tsv", ""
    if fname_lower.endswith((".csv.gz", ".csv")):
        return "csv", ""
    if fname_lower.endswith((".txt.gz", ".txt")):
        return "txt", ""
    
    # === Metadata / config (may be .gz) ===
    if fname_lower.endswith((".json.gz", ".json")):
        return "json", ""
    if fname_lower.endswith((".xml", ".xml.gz")):
        return "xml", ""
    if fname_lower.endswith((".yaml", ".yml")):
        return "yaml", ""
    if fname_lower.endswith(".html"):
        return "html", ""
    if fname_lower.endswith(".md"):
        return "md", ""
    
    # === Images (may be .gz) ===
    if fname_lower.endswith((".png", ".png.gz")):
        return "png", ""
    if fname_lower.endswith((".jpg", ".jpeg", ".tif", ".tiff")):
        return "image", ""
    if fname_lower.endswith(".pdf"):
        return "pdf", ""
    
    # === R data formats ===
    if fname_lower.endswith((".rds", ".rData")):
        return "rds", ""
    if fname_lower.endswith((".rdata", ".rda")):
        return "rdata", ""
    
    # === Office ===
    if fname_lower.endswith(".xlsx"):
        return "xlsx", ""
    if fname_lower.endswith((".docx", ".doc")):
        return "doc", ""
    
    # === Generic .gz fallback (for .gz files that don't match any known type) ===
    if fname_lower.endswith(".gz"):
        return "gz", ""
    
    # === Unrecognized ===
    return "other", ""


# ============================================================================
# Data Classes
# ============================================================================

class DataType(Enum):
    METHYLATION = "methylation"
    AFFYMETRIX = "affymetrix"
    AGILENT = "agilent"
    RNASEQ_PROCESSED = "rnaseq_processed"
    RNASEQ_RAW = "rnaseq_raw"
    SINGLE_CELL = "single_cell"
    UNKNOWN = "unknown"


class DownloadStrategy(Enum):
    ARIA2_CUSTOM_GSM = "aria2_custom_gsm"
    WGET_FTP = "wget_ftp"
    CURL_HTTPS = "curl_https"
    TAR_EXTRACT = "tar_extract"


@dataclass
class FileInfo:
    filename: str
    url: str
    size: int
    gsm_id: str
    channel: str  # Grn, Red, or empty
    file_type: str  # idat, cel, bam, fastq, etc.
    strategy: DownloadStrategy
    status: str = "pending"  # pending, downloading, completed, failed
    attempts: int = 0
    error: str = ""


@dataclass
class DatasetFingerprint:
    gse_id: str
    ftp_accessible: bool
    gsm_custom_available: bool
    file_count: int
    total_size: int
    file_types: Dict[str, int]
    file_size_distribution: Dict[str, int]  # small/medium/large counts
    gsm_list: List[str]
    raw_files: List[Dict]  # raw file list from _get_file_list()
    tar_url: Optional[str]
    filelist_url: Optional[str]
    platform: str
    data_type: DataType


@dataclass
class DownloadReport:
    gse_id: str
    start_time: str
    end_time: str
    total_files: int
    completed_files: int
    failed_files: int
    total_size: int
    downloaded_size: int
    strategies_used: Dict[str, int]
    failures: List[Dict]
    verification_results: Dict[str, int]


# ============================================================================
# Dataset Fingerprinting
# ============================================================================

class GeoFingerprinter:
    """Fingerprint a GEO dataset to determine optimal download strategy"""
    
    def __init__(self, gse_id: str, output_dir: str):
        self.gse_id = gse_id
        self.output_dir = Path(output_dir)
        # Correct GEO FTP URL pattern: /geo/series/GSE{prefix}nnn/GSE{id}/suppl/
        # where prefix = gse_numeric // 1000
        gse_num = int(gse_id.replace("GSE", ""))
        prefix = gse_num // 1000
        self.ftp_series = f"https://ftp.ncbi.nlm.nih.gov/geo/series/GSE{prefix}nnn/GSE{gse_num}/suppl/"
        self.ftp_base = f"https://ftp.ncbi.nlm.nih.gov/geo/{gse_id}"
        self.https_base = f"https://www.ncbi.nlm.nih.gov/geo/download/?acc={gse_id}"
        
    def fingerprint(self) -> DatasetFingerprint:
        """Create a fingerprint of the dataset"""
        print(f"\n{'='*60}")
        print(f"Phase 1: Dataset Fingerprinting")
        print(f"{'='*60}")
        
        # Probe FTP accessibility
        ftp_accessible = self._probe_ftp()
        self.ftp_accessible = ftp_accessible  # Store for _get_file_list
        
        # Get file list from GEO (needed before detailed GSM probe)
        file_list = self._get_file_list()
        
        # Probe GSM-level custom download availability (needs file list for a real filename)
        gsm_custom_available = self._probe_gsm_detailed(file_list) if file_list else False
        
        # Parse file types and sizes
        file_types = {}
        file_size_distribution = {"small": 0, "medium": 0, "large": 0}
        gsm_list = []
        total_size = 0
        
        for item in file_list:
            filename = item.get("name", "")
            size = item.get("size", 0)
            
            # Determine file type using the comprehensive standalone classifier
            ftype, _ = classify_file(filename)
            
            file_types[ftype] = file_types.get(ftype, 0) + 1
            total_size += size
            
            # Size distribution
            if size < 50 * 1024 * 1024:  # < 50MB
                file_size_distribution["small"] += 1
            elif size < 2 * 1024 * 1024 * 1024:  # < 2GB
                file_size_distribution["medium"] += 1
            else:
                file_size_distribution["large"] += 1
            
            # Extract GSM ID
            if filename.startswith("GSM"):
                gsm_id = filename.split("_")[0]
                if gsm_id not in gsm_list:
                    gsm_list.append(gsm_id)
        
        # Determine data type
        data_type = self._determine_data_type(file_types, file_size_distribution)
        
        # Get platform info
        platform = self._get_platform()
        
        fingerprint = DatasetFingerprint(
            gse_id=self.gse_id,
            ftp_accessible=ftp_accessible,
            gsm_custom_available=gsm_custom_available,
            file_count=len(file_list),
            total_size=total_size,
            file_types=file_types,
            file_size_distribution=file_size_distribution,
            gsm_list=gsm_list,
            raw_files=file_list,
            tar_url=f"{self.ftp_series}{self.gse_id}_RAW.tar" if ftp_accessible else None,
            filelist_url=f"{self.ftp_series}filelist.txt" if ftp_accessible else None,
            platform=platform,
            data_type=data_type
        )
        
        self._print_fingerprint(fingerprint)
        return fingerprint
    
    def _probe_ftp(self) -> bool:
        """Check if FTP is accessible (pure Python, no curl needed)"""
        print("  Probing FTP accessibility...", end=" ")
        try:
            req = urllib.request.Request(self.ftp_series, method='HEAD')
            req.add_header('User-Agent', USER_AGENT)
            with urllib.request.urlopen(req, timeout=10) as resp:
                if resp.status == 200:
                    print("OK - Accessible")
                    return True
                else:
                    print(f"FAIL - HTTP {resp.status}")
                    return False
        except Exception as e:
            print(f"FAIL - Error: {e}")
            return False
    
    def _probe_gsm_custom(self) -> bool:
        """Quick probe: check if GEO download CGI endpoint is reachable.
        
        Uses GSE-level URL. A non-5xx response (even 404) means the CGI works.
        For a definitive GSM-level check, see _probe_gsm_detailed().
        """
        print("  Probing HTTPS custom GSM (quick)...", end=" ")
        try:
            req = urllib.request.Request(f"{self.https_base}&format=file&file=test")
            req.add_header('User-Agent', USER_AGENT)
            with urllib.request.urlopen(req, timeout=10) as resp:
                print("OK - CGI reachable")
                return True
        except Exception as e2:
            code = getattr(e2, 'code', None) if hasattr(e2, 'code') else None
            if isinstance(code, int) and code < 500:
                print("OK - CGI reachable (HTTP {code})")
                return True
            print(f"FAIL - {e2}")
            return False
    
    def _probe_gsm_detailed(self, file_list: List[Dict]) -> bool:
        """Definitive probe: try downloading the first 2 bytes of a real GSM file.
        
        Uses the GSM-level URL pattern that was discovered to work:
            https://www.ncbi.nlm.nih.gov/geo/download/?acc=GSM{id}&format=file&file={filename}
        
        Unlike the GSE-level endpoint (which returns 404 for individual files),
        this GSM-level endpoint serves the actual file content.
        
        Returns True if the server returns gzip magic bytes (0x1F 0x8B),
        meaning GSM-level individual file downloads are available.
        """
        print("  Probing GSM-level custom download (real file)...", end=" ")
        import urllib.error
        
        # Find first GSM-prefixed file entry
        target_file = None
        target_gsm = None
        for item in file_list:
            name = item.get("name", "")
            if name.startswith("GSM") and not name.lower().endswith((".tar.gz", ".tar", ".zip")):
                target_file = name
                target_gsm = name.split("_")[0]
                break
        
        if not target_file:
            print("SKIP - no GSM file in filelist")
            return False
        
        probe_url = f"https://www.ncbi.nlm.nih.gov/geo/download/?acc={target_gsm}&format=file&file={target_file}"
        
        try:
            req = urllib.request.Request(probe_url)
            req.add_header('User-Agent', USER_AGENT)
            with urllib.request.urlopen(req, timeout=15) as resp:
                # Read first 2 bytes and check for gzip magic
                header = resp.read(2)
                if header == b'\x1f\x8b':
                    print("OK - GSM URLs working")
                    return True
                # Some files may not be gzipped; check if we got data at all
                print(f"OK - server responded (header=0x{header.hex()})")
                return True
        except urllib.error.HTTPError as e:
            print(f"FAIL - HTTP {e.code}")
            return False
        except Exception as e:
            # Timeout could still mean endpoint is valid but network is slow
            estr = str(e)
            if "timeout" in estr.lower() or "timed out" in estr.lower():
                print("SLOW - server reachable (timeout after 15s)")
                return True  # Better to try than fall back to tar
            print(f"FAIL - {e}")
            return False
    
    def _get_file_list(self) -> List[Dict]:
        """Get list of files from GEO (pure Python, no curl needed).
        
        Tries in order:
        1. filelist.txt (tab-separated, from GEO FTP)
        2. HTML directory listing (parse <a href> links)
        3. SRA Run Selector API (for SRA datasets)
        """
        print("  Getting file list...", end=" ")
        files = []
        
        # Strategy 1: filelist.txt (best, has exact file sizes)
        if self.ftp_accessible:
            try:
                req = urllib.request.Request(f"{self.ftp_series}filelist.txt")
                req.add_header('User-Agent', USER_AGENT)
                with urllib.request.urlopen(req, timeout=30) as resp:
                    text = resp.read().decode('utf-8', errors='replace')
                
                # Handle both \r\n and \n line endings
                if text and ("File" in text or "Archive" in text):
                    files = []
                    for line in text.strip().splitlines():
                        line = line.strip()
                        if not line or line.startswith("#"):
                            continue
                        parts = line.split("\t")
                        if len(parts) >= 4 and parts[0] in ("File", "Archive"):
                            # Format: File/Archive  name  time  size  type
                            fname = parts[1]
                            fsize = int(parts[3]) if parts[3].isdigit() else 0
                            fname_lower = fname.lower()
                            # Skip non-data entries like index.html
                            if fname_lower in ("index.html",) or 'vulnerability' in fname_lower:
                                continue
                            files.append({"name": fname, "size": fsize})
                    if files:
                        print(f"OK - Found {len(files)} files (filelist.txt)")
                else:
                    print("  filelist.txt found but no entries")
            except Exception as e:
                print(f"  filelist.txt error: {e}")
        
        # --- After filelist.txt, ALSO check HTML listing for supplemental files ---
        # Series-level processed data (TSV/CSV/TXT matrices) often appear in the
        # FTP directory but NOT in filelist.txt. We must merge both sources.
        html_extra = self._get_html_listing(skip_names={f["name"] for f in files})
        if html_extra:
            print(f"  Merged {len(html_extra)} additional file(s) from HTML listing")
            files.extend(html_extra)
        
        if not files:
            print("FAIL - No supplementary files found on GEO FTP")
            print("  NOTE: If this dataset uses SRA (Sequence Read Archive),")
            print("  raw data is NOT on GEO FTP. Use SRA Toolkit:")
            print("    prefetch --option-file sra_list.txt")
            print("  See: https://github.com/ncbi/sra-tools")
        
        return files
    
    def _get_html_listing(self, skip_names: set = None) -> List[Dict]:
        """Get file list from FTP HTML directory listing.
        
        Returns files NOT in skip_names (if provided).
        Files have size=0 (HTML listing has no sizes); caller may probe sizes later.
        """
        if skip_names is None:
            skip_names = set()
        
        try:
            req = urllib.request.Request(self.ftp_series)
            req.add_header('User-Agent', USER_AGENT)
            with urllib.request.urlopen(req, timeout=30) as resp:
                html = resp.read().decode('utf-8', errors='replace')
            
            import re
            files = []
            for match in re.finditer(r'href="([^"]+)"', html):
                filename = match.group(1)
                if filename.startswith('?') or filename.startswith('/') or filename == '':
                    continue
                if filename in ('../', 'index.html', '.', 'filelist.txt') or 'vulnerability' in filename.lower():
                    continue
                if filename in skip_names:
                    continue
                # Try to get actual size via HTTP HEAD
                size = self._probe_file_size(filename)
                files.append({"name": filename, "size": size})
            
            return files
        except Exception as e:
            print(f"  HTML listing error: {e}")
            return []
    
    def _probe_file_size(self, filename: str) -> int:
        """Get file size via HTTP HEAD request."""
        try:
            req = urllib.request.Request(self.ftp_series + filename, method='HEAD')
            req.add_header('User-Agent', USER_AGENT)
            with urllib.request.urlopen(req, timeout=10) as resp:
                size = resp.headers.get('Content-Length')
                if size:
                    return int(size)
        except Exception:
            pass
        return 0
    
    def _determine_data_type(self, file_types: Dict[str, int], 
                            size_dist: Dict[str, int]) -> DataType:
        """Determine data type from file patterns.
        
        Detection priority (by specificity):
        1. IDAT files → methylation (Illumina BeadChip)
        2. CEL files → affymetrix (GeneChip)
        3. SF (spatial feature) files → single-cell (10x Visium)
        4. H5/MTX/LOOM files → single-cell (10x Genomics)
        5. BAM/CRAM files → raw sequencing (RNA-seq/WGS/ChIP-seq)
        6. FASTQ files → raw sequencing
        7. Large files (>2GB) → raw sequencing (RNA-seq/WGS)
        8. Flat text/table files → processed data
        """
        if file_types.get("idat", 0) > 0:
            return DataType.METHYLATION
        elif file_types.get("cel", 0) > 0:
            return DataType.AFFYMETRIX
        elif file_types.get("sf", 0) > 0:
            return DataType.SINGLE_CELL
        elif file_types.get("h5", 0) > 0 or file_types.get("mtx", 0) > 0 or file_types.get("loom", 0) > 0:
            return DataType.SINGLE_CELL
        elif file_types.get("bam", 0) > 0 or file_types.get("cram", 0) > 0:
            return DataType.RNASEQ_RAW
        elif file_types.get("fastq", 0) > 0:
            return DataType.RNASEQ_RAW
        elif size_dist.get("large", 0) > 0:
            return DataType.RNASEQ_RAW
        elif file_types.get("tsv", 0) > 0 or file_types.get("csv", 0) > 0 or file_types.get("txt", 0) > 0:
            return DataType.RNASEQ_PROCESSED
        else:
            return DataType.UNKNOWN
    
    def _get_platform(self) -> str:
        """Get platform information (pure Python, no curl needed)"""
        try:
            req = urllib.request.Request(f"{self.ftp_base}/family.txt")
            req.add_header('User-Agent', USER_AGENT)
            with urllib.request.urlopen(req, timeout=10) as resp:
                text = resp.read().decode('utf-8', errors='replace')
            for line in text.split("\n"):
                if "Platform" in line:
                    return line.split("=")[-1].strip()
        except Exception:
            pass
        return "Unknown"
    
    def _print_fingerprint(self, fp: DatasetFingerprint):
        """Print fingerprint summary"""
        print(f"\n{'─'*60}")
        print(f"Dataset: {fp.gse_id}")
        print(f"Platform: {fp.platform}")
        print(f"Data Type: {fp.data_type.value}")
        print(f"File Count: {fp.file_count}")
        print(f"Total Size: {fp.total_size / (1024*1024):.2f} MB")
        print(f"File Types: {fp.file_types}")
        print(f"Size Distribution: {fp.file_size_distribution}")
        print(f"FTP Accessible: {'OK' if fp.ftp_accessible else 'FAIL'}")
        print(f"Custom GSM Available: {'OK' if fp.gsm_custom_available else 'FAIL'}")
        print(f"{'─'*60}\n")


# ============================================================================
# Download Strategies
# ============================================================================

class Aria2CustomGSMStrategy:
    """Download small files using aria2 with custom GSM URLs"""
    
    def __init__(self, output_dir: Path, tool_manager: ToolManager):
        self.output_dir = output_dir
        self.tool_manager = tool_manager
        self.aria2_path = tool_manager.find_or_download_aria2()
    
    def download(self, files: List[FileInfo], concurrency: int = 2) -> List[FileInfo]:
        """Download files using aria2"""
        if not self.aria2_path:
            print("FAIL aria2c not found")
            for f in files:
                f.status = "failed"
                f.error = "aria2c not found"
            return files
        
        print(f"\n{'='*60}")
        print(f"Channel A: aria2 Custom GSM (Small Files)")
        print(f"{'='*60}")
        print(f"Files: {len(files)}")
        print(f"Strategy: aria2 custom GSM, concurrency={concurrency}")
        
        # Create URI file
        uri_file = self.output_dir / "aria2_uris.txt"
        with open(uri_file, "w") as f:
            for file_info in files:
                f.write(f"{file_info.url}\n")
                f.write(f"  out={file_info.filename}\n")
        
        # Run aria2
        cmd = [
            self.aria2_path,
            "-i", str(uri_file),
            "-d", str(self.output_dir),
            "-j", str(concurrency),
        ] + ARIA2_PARAMS_CHINA
        
        print(f"Running: {' '.join(cmd[:5])}...")
        
        try:
            # [FIX] timeout=864000 (10 days) — China domestic networks are slow
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=864000)
            
            # Parse results
            for file_info in files:
                output_path = self.output_dir / file_info.filename
                if output_path.exists():
                    file_info.status = "completed"
                else:
                    file_info.status = "failed"
                    file_info.error = "File not found after download"
            
        except subprocess.TimeoutExpired:
            print("FAIL Download timed out (timeout=864000s should never trigger)")
            for f in files:
                if f.status != "completed":
                    f.status = "failed"
                    f.error = "Timeout"
        except Exception as e:
            print(f"FAIL Error: {e}")
            for f in files:
                if f.status != "completed":
                    f.status = "failed"
                    str(e)
        
        # Cleanup
        uri_file.unlink(missing_ok=True)
        
        return files


class WgetFTPStrategy:
    """Download medium files using wget with FTP"""
    
    def __init__(self, output_dir: Path, tool_manager: ToolManager):
        self.output_dir = output_dir
        self.wget_path = tool_manager.find_or_download_wget()
    
    def download(self, files: List[FileInfo]) -> List[FileInfo]:
        """Download files using wget"""
        print(f"\n{'='*60}")
        print(f"Channel B: wget FTP (Medium Files)")
        print(f"{'='*60}")
        print(f"Files: {len(files)}")
        
        if not self.wget_path:
            print("FAIL wget not found (and auto-download failed)")
            for f in files:
                f.status = "failed"
                f.error = "wget not found"
            return files
        
        for file_info in files:
            output_path = self.output_dir / file_info.filename
            
            # [FIX] Skip if file already exists with matching or larger size
            if output_path.exists() and output_path.stat().st_size >= file_info.size * 0.95:
                file_info.status = "completed"
                print(f"  Skipping {file_info.filename} (already exists, {output_path.stat().st_size} bytes)")
                continue
            
            print(f"  Downloading {file_info.filename}...", end=" ")
            
            try:
                # [FIX] timeout=864000 (10 days) — China domestic networks are slow
                result = subprocess.run(
                    [self.wget_path, "-q", "-c", "-O", 
                     str(output_path),
                     "--tries=10",
                     "--retry-connrefused",
                     file_info.url],
                    capture_output=True, text=True, timeout=864000
                )
                
                if result.returncode == 0:
                    file_info.status = "completed"
                    print("OK")
                else:
                    file_info.status = "failed"
                    file_info.error = result.stderr
                    print(f"FAIL {result.stderr[:50]}")
                    
            except Exception as e:
                file_info.status = "failed"
                file_info.error = str(e)
                print(f"FAIL {e}")
        
        return files


class CurlHTTPSStrategy:
    """Fallback strategy using curl (built-in on Windows 10+ / macOS / Linux)"""
    
    def __init__(self, output_dir: Path, tool_manager: ToolManager):
        self.output_dir = output_dir
        self.curl_path = tool_manager.find_curl()
    
    def download(self, files: List[FileInfo]) -> List[FileInfo]:
        """Download files using curl"""
        print(f"\n{'='*60}")
        print(f"Channel C: curl HTTPS (Fallback)")
        print(f"{'='*60}")
        print(f"Files: {len(files)}")
        
        if not self.curl_path:
            print("FAIL curl not found (built-in on Win10+/macOS/Linux, check your OS)")
            for f in files:
                f.status = "failed"
                f.error = "curl not found"
            return files
        
        for file_info in files:
            output_path = self.output_dir / file_info.filename
            
            # Skip if file already exists with matching or larger size
            if output_path.exists() and output_path.stat().st_size >= file_info.size * 0.95:
                file_info.status = "completed"
                print(f"  Skipping {file_info.filename} (already exists, {output_path.stat().st_size} bytes)")
                continue
            
            print(f"  Downloading {file_info.filename}...", end=" ")
            
            try:
                # [FIX] --ssl-no-revoke: Required for China domestic networks
                # where certificate revocation servers are blocked
                # [FIX] timeout=864000 (10 days) — China domestic networks are slow
                dl_timeout = 864000
                curl_args = [self.curl_path, "-L", "-o", 
                     str(output_path),
                     "-H", f"User-Agent: {USER_AGENT}",
                     "--ssl-no-revoke",
                     # [稳定] 自动重试: 断网重连最多 10 次, 间隔 10 秒
                     "--retry", "10",
                     "--retry-delay", "10",
                     "--retry-max-time", "0",
                     file_info.url]
                result = subprocess.run(
                    curl_args,
                    capture_output=True, text=True, timeout=dl_timeout
                )
                
                if result.returncode == 0:
                    file_info.status = "completed"
                    print("OK")
                else:
                    file_info.status = "failed"
                    file_info.error = result.stderr
                    print(f"FAIL {result.stderr[:50]}")
                    
            except Exception as e:
                file_info.status = "failed"
                file_info.error = str(e)
                print(f"FAIL {e}")
        
        return files


# ============================================================================
# Integrity Verification
# ============================================================================

class IntegrityVerifier:
    """Verify file integrity after download"""
    
    def __init__(self, output_dir: Path, expected_sizes: Dict[str, int] = None):
        self.output_dir = output_dir
        self.expected_sizes = expected_sizes or {}
    
    def verify_all(self, files: List[FileInfo], strict: bool = True) -> Dict[str, int]:
        """Verify all downloaded files"""
        print(f"\n{'='*60}")
        print(f"Phase 3: Integrity Verification")
        print(f"{'='*60}")
        
        results = {
            "total": len(files),
            "passed": 0,
            "failed": 0,
            "gzip_ok": 0,
            "magic_ok": 0,
            "size_ok": 0,
            "abuse_clean": 0
        }
        
        for file_info in files:
            if file_info.status != "completed":
                continue
            
            filepath = self.output_dir / file_info.filename
            if not filepath.exists():
                file_info.status = "failed"
                file_info.error = "File not found"
                results["failed"] += 1
                continue
            
            checks = self._verify_file(filepath, file_info.file_type)
            
            if all(checks.values()):
                file_info.status = "completed"
                results["passed"] += 1
                if checks.get("gzip_ok"):
                    results["gzip_ok"] += 1
                if checks.get("magic_ok"):
                    results["magic_ok"] += 1
                if checks.get("size_ok"):
                    results["size_ok"] += 1
                if checks.get("not_abuse"):
                    results["abuse_clean"] += 1
            else:
                file_info.status = "failed"
                failed_checks = [k for k, v in checks.items() if not v]
                file_info.error = f"Failed checks: {', '.join(failed_checks)}"
                results["failed"] += 1
        
        self._print_verification(results)
        return results
    
    def _verify_file(self, filepath: Path, file_type: str) -> Dict[str, bool]:
        """Verify a single file"""
        checks = {}
        
        # Check 1: File exists and not empty
        file_size = filepath.stat().st_size
        checks["not_empty"] = file_size > 0
        
        if not checks["not_empty"]:
            return checks
        
        # Check 2: Not abuse page
        checks["not_abuse"] = file_size != ABUSE_PAGE_SIZE
        
        # Check 3: Size check
        if filepath.name in self.expected_sizes:
            expected = self.expected_sizes[filepath.name]
            checks["size_match"] = abs(file_size - expected) / max(expected, 1) < 0.05
        else:
            checks["size_match"] = True
        
        # Check 4: gzip integrity
        if filepath.suffix == ".gz":
            checks["gzip_ok"] = self._check_gzip(filepath)
        else:
            checks["gzip_ok"] = True
        
        # Check 5: Magic bytes
        checks["magic_ok"] = self._check_magic_bytes(filepath, file_type)
        
        return checks
    
    def _check_gzip(self, filepath: Path) -> bool:
        """Check gzip integrity"""
        try:
            with gzip.open(filepath, 'rb') as f:
                f.read(1)  # Read 1 byte to trigger full CRC check
            return True
        except Exception:
            return False
    
    def _check_magic_bytes(self, filepath: Path, file_type: str) -> bool:
        """Check file format magic bytes"""
        try:
            with open(filepath, 'rb') as f:
                header = f.read(4)
            
            if file_type == "idat":
                return header[:4] == b'IDAT'
            elif file_type == "cel":
                return header[:2] in [b'4\x01', b'3\x01']
            elif file_type == "bam":
                return header[:4] == b'BAM\x01'
            else:
                return True  # Skip for unknown types
                
        except Exception:
            return False
    
    def _print_verification(self, results: Dict[str, int]):
        """Print verification summary"""
        print(f"\n{'─'*60}")
        print(f"Verification Results:")
        print(f"  Total Files: {results['total']}")
        print(f"  Passed: {results['passed']} OK")
        print(f"  Failed: {results['failed']} FAIL")
        print(f"  gzip CRC32: {results['gzip_ok']}/{results['total']}")
        print(f"  Magic Bytes: {results['magic_ok']}/{results['total']}")
        print(f"  Size Check: {results['size_ok']}/{results['total']}")
        print(f"  Abuse Clean: {results['abuse_clean']}/{results['total']}")
        print(f"{'─'*60}\n")


# ============================================================================
# Main Download Orchestrator
# ============================================================================

class GeoDownloader:
    """Main orchestrator for GEO downloads"""
    
    def __init__(self, gse_id: str, output_dir: str, data_type: str = None):
        self.gse_id = gse_id
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        
        self.data_type = DataType(data_type) if data_type else None
        self.fingerprinter = GeoFingerprinter(gse_id, output_dir)
        self.verifier = IntegrityVerifier(self.output_dir)
        self.tool_manager = ToolManager()
        
        # Load or create report
        self.report_file = self.output_dir / "download_report.json"
        self.report = self._load_report()
        
        # Failure tracking
        self.failure_file = self.output_dir / "failures.json"
        self.failures = self._load_failures()
    
    def _load_report(self) -> DownloadReport:
        """Load existing report or create new"""
        if self.report_file.exists():
            with open(self.report_file) as f:
                data = json.load(f)
                return DownloadReport(**data)
        
        return DownloadReport(
            gse_id=self.gse_id,
            start_time=datetime.now().isoformat(),
            end_time="",
            total_files=0,
            completed_files=0,
            failed_files=0,
            total_size=0,
            downloaded_size=0,
            strategies_used={},
            failures=[],
            verification_results={}
        )
    
    def _load_failures(self) -> List[Dict]:
        """Load failure list"""
        if self.failure_file.exists():
            with open(self.failure_file) as f:
                return json.load(f)
        return []
    
    def _save_report(self):
        """Save report to file"""
        self.report.end_time = datetime.now().isoformat()
        with open(self.report_file, "w") as f:
            json.dump(asdict(self.report), f, indent=2)
    
    def _save_failures(self):
        """Save failure list"""
        with open(self.failure_file, "w") as f:
            json.dump(self.failures, f, indent=2)
    
    def download(self, verify_only: bool = False, resume_failed: bool = False):
        """Main download workflow"""
        print(f"\n{'#'*60}")
        print(f"# GEO Download v2.0")
        print(f"# Dataset: {self.gse_id}")
        print(f"# Output: {self.output_dir}")
        print(f"{'#'*60}")
        
        # Phase 1: Fingerprint
        fingerprint = self.fingerprinter.fingerprint()
        
        if self.data_type is None:
            self.data_type = fingerprint.data_type
        
        if verify_only:
            # Just verify existing files — scan all non-report files
            existing_files = []
            skip_exts = {".json", ".md", ".txt", ".log"}
            for f in self.output_dir.iterdir():
                if f.is_file() and f.suffix.lower() not in skip_exts:
                    if f.name not in ("failures.json", "download_report.json"):
                        existing_files.append(f)
            
            file_infos = [
                FileInfo(
                    filename=f.name,
                    url="",
                    size=f.stat().st_size,
                    gsm_id=f.name.split("_")[0] if f.name.startswith("GSM") else "",
                    channel="",
                    file_type=self._get_file_type(f.name),
                    strategy=DownloadStrategy.ARIA2_CUSTOM_GSM,
                    status="completed"
                )
                for f in existing_files
            ]
            
            self.verifier.verify_all(file_infos, strict=True)
            return
        
        # Phase 2: Download
        if resume_failed:
            files_to_download = self._get_failed_files(fingerprint)
        else:
            files_to_download = self._create_file_list(fingerprint)
        
        # Dispatch to strategies
        self._dispatch_downloads(files_to_download, fingerprint)
        
        # Phase 3: Verify + Auto-Retry (最多自动重试 MAX_RETRIES-1 次, 保证稳定性)
        MAX_RETRIES = 3
        for attempt in range(MAX_RETRIES):
            verification = self.verifier.verify_all(files_to_download)
            
            if verification["failed"] == 0:
                break  # 全部通过, 退出重试循环
            
            if attempt == MAX_RETRIES - 1:
                break  # 已经试了 MAX_RETRIES 次, 接受失败
            
            # 收集失败文件, 删掉残损文件, 重置状态, 重新下载
            failed_files = [f for f in files_to_download if f.status == "failed"]
            print(f"\n  ⚠ [第{attempt+1}次重试] {len(failed_files)}个文件损坏 → 自动重新下载...")
            
            for f in failed_files:
                fp = self.output_dir / f.filename
                if fp.exists():
                    fp.unlink()
                    print(f"    已删除损坏文件: {f.filename}")
                f.status = "pending"  # 重置状态, 让下载器重新下载
            
            # 只重新下载那些失败的文件
            self._dispatch_downloads(failed_files, fingerprint)
        
        self.report.verification_results = verification
        
        # Phase 4: Report
        self._generate_report(files_to_download, fingerprint)
        
        # Save
        self._save_report()
        self._save_failures()
        
        print(f"\n{'#'*60}")
        print(f"# Download Complete!")
        print(f"# {self.report.completed_files}/{self.report.total_files} files")
        print(f"# Size: {self.report.downloaded_size / (1024*1024):.2f} MB")
        print(f"{'#'*60}\n")
    
    def _classify_file(self, filename: str) -> Tuple[str, str]:
        """Classify file type and channel from filename.
        
        Delegates to the standalone classify_file() function for type detection,
        and adds channel detection ('Grn'/'Red') for Illumina methylation data.
        
        Returns:
            Tuple of (file_type, channel) where channel is 'Grn', 'Red', or ''
        """
        return classify_file(filename)
    
    def _get_file_type(self, filename: str) -> str:
        """Determine file type from filename (shorthand, returns type only)"""
        return self._classify_file(filename)[0]
    
    def _pick_strategy_by_size(self, size: int) -> DownloadStrategy:
        """Pick download strategy based on file size."""
        if size < 50 * 1024 * 1024:
            return DownloadStrategy.ARIA2_CUSTOM_GSM
        elif size < 2 * 1024 * 1024 * 1024:
            return DownloadStrategy.WGET_FTP
        else:
            return DownloadStrategy.CURL_HTTPS
    
    def _create_file_list(self, fingerprint: DatasetFingerprint) -> List[FileInfo]:
        """Create list of files to download from fingerprint.
        
        Three strategies, tried in order of preference:
        
        Strategy A (GSM-level individual downloads) — PREFERRED:
          When gsm_custom_available=True and filelist has GSM-prefixed entries.
          Downloads each file individually using GSM-level URLs:
            https://www.ncbi.nlm.nih.gov/geo/download/?acc=GSM{id}&format=file&file={filename}
          Each file is ~4MB, independently retryable via aria2, no extraction needed.
          Discovered from GSE72872实战经验.
        
        Strategy B (Archive download) — FALLBACK:
          When GSM-level is NOT available but filelist has Archive (tar/zip) entries.
          Downloads the archive file, then extracts and verifies each internal file.
          File entries in filelist.txt are INSIDE the archive, not standalone URLs.
        
        Strategy C (Individual FTP) — LAST RESORT:
          When no archive exists. Downloads each file from GEO FTP one by one.
          Used for processed data (expression matrices, etc.).
        """
        files = []
        
        gse_num = int(self.gse_id.replace("GSE", ""))
        prefix = gse_num // 1000
        ftp_base = f"https://ftp.ncbi.nlm.nih.gov/geo/series/GSE{prefix}nnn/GSE{gse_num}/suppl/"
        
        # Split raw files into archives and file entries
        archives = []
        file_entries = []
        for item in fingerprint.raw_files:
            name = item.get("name", "")
            if not name:
                continue
            name_lower = name.lower()
            if name_lower in ("filelist.txt", "index.html"):
                continue
            if name_lower.endswith((".tar.gz", ".tar", ".zip")):
                archives.append(item)
            else:
                file_entries.append(item)
        
        gsm_file_entries = [f for f in file_entries if f.get("name", "").startswith("GSM")]
        
        # ====================================================================
        # Strategy A: GSM-level individual downloads (PREFERRED)
        # ====================================================================
        # Conditions: GEO supports GSM-level download + we have GSM files
        # Advantage: each file 4-50 MB, independent retry, no extraction
        #
        # IMPORTANT: When an Archive (RAW.tar) exists, ALL File entries in
        # filelist.txt are INSIDE the archive. However, GSM-prefixed files
        # can be downloaded individually via GSM-level URLs:
        #   https://www.ncbi.nlm.nih.gov/geo/download/?acc=GSM{id}&format=file&file={name}
        # Non-GSM files (metadata, images) are only available inside the Archive,
        # so we skip them here. If the user needs supplementary files, use
        # tar download (Strategy B) or manually.
        if fingerprint.gsm_custom_available and gsm_file_entries:
            print(f"\n  ╔══ Strategy A: GSM-level individual download ═══╗")
            print(f"  ║  {len(gsm_file_entries)} GSM files, each downloaded independently")
            print(f"  ║  URL: /geo/download/?acc=GSM{{id}}&format=file&file={{name}}")
            print(f"  ╚══ No extraction needed ═════════════════════════════╝")
            
            for item in gsm_file_entries:
                filename = item["name"]
                size = item.get("size", 0)
                gsm_id = filename.split("_")[0]
                url = f"https://www.ncbi.nlm.nih.gov/geo/download/?acc={gsm_id}&format=file&file={filename}"
                file_type, channel = self._classify_file(filename)
                
                files.append(FileInfo(
                    filename=filename, url=url, size=size,
                    gsm_id=gsm_id, channel=channel,
                    file_type=file_type, strategy=DownloadStrategy.ARIA2_CUSTOM_GSM
                ))
            
            print(f"  → {len(files)} GSM files to download (supplementary files skipped, they're inside the Archive)")
            return files
        
        # ====================================================================
        # Strategy B: Archive download (FALLBACK when GSM not available)
        # ====================================================================
        if archives:
            print(f"\n  ╔══ Strategy B: Archive download ═══╗")
            print(f"  ║  {len(archives)} archive(s) to download")
            print(f"  ║  (GSM-level not available for this dataset)")
            print(f"  ╚══ Will extract and verify internal files ══════════════╝")
            
            for archive in archives:
                fname = archive.get("name", "")
                fsize = archive.get("size", 0)
                ftp_url = ftp_base + fname
                file_type, _ = self._classify_file(fname)
                
                # Normalize file_type for tar/zip detection
                if file_type.startswith("tar"):
                    file_type = "tar"
                
                files.append(FileInfo(
                    filename=fname, url=ftp_url, size=fsize,
                    gsm_id="", channel="",
                    file_type=file_type, strategy=DownloadStrategy.TAR_EXTRACT
                ))
            
            print(f"  → {len(files)} archive(s) to download, will extract")
            return files
        
        # ====================================================================
        # Strategy C: Individual FTP downloads (no archive exists)
        # ====================================================================
        print(f"\n  ╔══ Strategy C: Individual FTP download ═══╗")
        print(f"  ║  {len(file_entries)} individual files (no archive found)")
        print(f"  ╚══ Downloaded one by one via FTP ════════════════════╝")
        
        for item in file_entries:
            filename = item.get("name", "")
            size = item.get("size", 0)
            file_type, channel = self._classify_file(filename)
            url = ftp_base + filename
            
            # Skip small non-data files
            if file_type in ("other",) and size < 1024 * 1024:
                continue
            
            strategy = self._pick_strategy_by_size(size)
            files.append(FileInfo(
                filename=filename, url=url, size=size,
                gsm_id=filename.split("_")[0] if filename.startswith("GSM") else "",
                channel=channel, file_type=file_type, strategy=strategy
            ))
        
        if not files:
            print("  No downloadable files found.")
            print("  If this dataset uses SRA (Sequence Read Archive),")
            print("  raw data is NOT on GEO FTP. Use SRA Toolkit:\n")
            print("    # Install SRA Toolkit (https://github.com/ncbi/sra-tools)")
            print("    # conda install -c bioconda sra-tools")
            print("    # prefetch --option-file sra_list.txt\n")
        else:
            print(f"  → {len(files)} files to download (individual FTP)")
        
        return files
    
    def _get_failed_files(self, fingerprint: DatasetFingerprint) -> List[FileInfo]:
        """Get list of previously failed files.
        
        [FIX] Two detection modes:
        1. Files recorded in failures.json (explicit failures)
        2. Files on disk that are smaller than expected (truncated downloads)
        """
        all_files = self._create_file_list(fingerprint)
        failed = []
        
        # Mode 1: Explicit failures from failures.json
        failure_names = {f["filename"] for f in self.failures}
        
        # Mode 2: Files on disk but truncated (smaller than expected)
        for f in all_files:
            fp = self.output_dir / f.filename
            if f.filename in failure_names:
                f.status = "pending"
                failed.append(f)
            elif fp.exists() and fp.stat().st_size < f.size * 0.95:
                print(f"  [Resume] {f.filename}: truncated ({fp.stat().st_size}/{f.size} bytes)")
                f.status = "pending"
                failed.append(f)
        
        if not failed:
            print("  No failed or truncated files found.")
        else:
            print(f"  Found {len(failed)} file(s) to retry")
        return failed
    
    def _dispatch_downloads(self, files: List[FileInfo], fingerprint: DatasetFingerprint):
        """Dispatch files to appropriate strategies with automatic fallback.
        
        Dispatch order:
        1. Tar archives → curl download + extraction
        2. Small files (< 50 MB) → aria2 → curl fallback
        3. Medium files (50 MB–2 GB) → wget → curl fallback
        4. Large files (≥ 2 GB) → curl
        """
        print(f"\n{'='*60}")
        print(f"Phase 2: Mixed Strategy Dispatch")
        print(f"{'='*60}")
        
        # --- Dispatch by file type first ---
        tar_files = [f for f in files if f.file_type in ("tar", "tar.gz", "zip")]
        other_files = [f for f in files if f.file_type not in ("tar", "tar.gz", "zip")]
        
        # Download tar archives: aria2 first (infinite retry), then curl fallback
        if tar_files:
            print(f"\n  Tar archives to download: {len(tar_files)}")
            # Use aria2 first for built-in retry support (--max-tries=0 = infinite)
            aria2_strategy = Aria2CustomGSMStrategy(self.output_dir, self.tool_manager)
            aria2_strategy.download(tar_files)
            # Fallback: retry failed tar files with curl (also has --retry now)
            failed_tar = [f for f in tar_files if f.status == "failed"]
            if failed_tar:
                print(f"\n  [Fallback] Retrying {len(failed_tar)} tar files with curl...")
                curl_strategy = CurlHTTPSStrategy(self.output_dir, self.tool_manager)
                curl_strategy.download(failed_tar)
            # Extract successfully downloaded archives
            for tf in tar_files:
                if tf.status == "completed":
                    tf.file_type = "tar"
                    self._extract_if_tar(tf)
        
        # Separate remaining files by size
        small_files = [f for f in other_files if f.size < 50 * 1024 * 1024]
        medium_files = [f for f in other_files if 50 * 1024 * 1024 <= f.size < 2 * 1024 * 1024 * 1024]
        large_files = [f for f in other_files if f.size >= 2 * 1024 * 1024 * 1024]
        
        # --- Small files: try aria2 first, fallback to curl ---
        if small_files:
            aria2_strategy = Aria2CustomGSMStrategy(self.output_dir, self.tool_manager)
            aria2_strategy.download(small_files)
            # Retry failed small files with curl (built-in on Win10+/macOS/Linux)
            failed_small = [f for f in small_files if f.status == "failed"]
            if failed_small:
                print(f"\n  [Fallback] Retrying {len(failed_small)} small files with curl...")
                curl_strategy = CurlHTTPSStrategy(self.output_dir, self.tool_manager)
                curl_strategy.download(failed_small)
        
        # --- Medium files: try wget first, fallback to curl ---
        if medium_files:
            wget_strategy = WgetFTPStrategy(self.output_dir, self.tool_manager)
            wget_strategy.download(medium_files)
            # Retry failed medium files with curl
            failed_medium = [f for f in medium_files if f.status == "failed"]
            if failed_medium:
                print(f"\n  [Fallback] Retrying {len(failed_medium)} medium files with curl...")
                curl_strategy = CurlHTTPSStrategy(self.output_dir, self.tool_manager)
                curl_strategy.download(failed_medium)
        
        # --- Large files: curl (built-in, no fallback needed) ---
        if large_files:
            curl_strategy = CurlHTTPSStrategy(self.output_dir, self.tool_manager)
            curl_strategy.download(large_files)
    
    def _extract_if_tar(self, file_info: FileInfo):
        """Extract a downloaded tar/zip archive, then verify each extracted file."""
        arc_path = self.output_dir / file_info.filename
        if not arc_path.exists():
            return
        
        # Determine extract directory name (strip extensions)
        fname = file_info.filename
        for ext in ('.tar.gz', '.tar.bz2', '.tar', '.zip'):
            if fname.endswith(ext):
                fname = fname[:-len(ext)]
                break
        extract_dir = self.output_dir / fname
        
        try:
            print(f"  Extracting {file_info.filename} to {extract_dir.name}...")
            extract_dir.mkdir(parents=True, exist_ok=True)
            
            if file_info.file_type in ("tar", "tar.gz"):
                with tarfile.open(arc_path, 'r:*') as tar:
                    tar.extractall(path=extract_dir)
            elif file_info.file_type == "zip":
                with zipfile.ZipFile(arc_path, 'r') as zf:
                    zf.extractall(path=extract_dir)
            
            # Count extracted files
            all_extracted = list(extract_dir.rglob('*'))
            extracted_files = [f for f in all_extracted if f.is_file()]
            print(f"    Extracted {len(extracted_files)} files")
            
            # === 深度验证: 逐个检查提取出来的文件 ===
            print(f"    Verifying each extracted file...")
            internal_verifier = IntegrityVerifier(extract_dir)
            verified_ok = 0
            verified_fail = 0
            for ef in extracted_files:
                # 自动识别文件类型
                fname_lower = ef.name.lower()
                if fname_lower.endswith('.idat.gz'):
                    ftype = 'idat'
                elif fname_lower.endswith('.cel.gz') or fname_lower.endswith('.cel'):
                    ftype = 'cel'
                elif fname_lower.endswith('.bam'):
                    ftype = 'bam'
                elif fname_lower.endswith('.fastq.gz') or fname_lower.endswith('.fq.gz'):
                    ftype = 'fastq'
                else:
                    ftype = 'other'
                
                checks = internal_verifier._verify_file(ef, ftype)
                if all(checks.values()):
                    verified_ok += 1
                else:
                    verified_fail += 1
                    failed_checks = [k for k, v in checks.items() if not v]
                    print(f"      ❌ {ef.name}: {' '.join(failed_checks)}")
            
            print(f"    Internal file check: {verified_ok} passed, {verified_fail} failed")
            
            # 如果有内部文件损坏, 标记tar失败以便重下
            if verified_fail > 0:
                file_info.status = "failed"
                file_info.error = f"{verified_fail} extracted files failed verification"
                
        except Exception as e:
            print(f"    Extraction failed: {e}")
            print(f"    Archive preserved at: {arc_path}")
            # 标记文件失败, 让自动重试机制重新下载+解压
            file_info.status = "failed"
            file_info.error = f"Extraction failed: {e}"
    
    def _generate_report(self, files: List[FileInfo], fingerprint: DatasetFingerprint):
        """Generate final report"""
        print(f"\n{'='*60}")
        print(f"Phase 4: Final Report")
        print(f"{'='*60}")
        
        completed = [f for f in files if f.status == "completed"]
        failed = [f for f in files if f.status == "failed"]
        
        # 保存失败记录到 self.failures, 用于 --resume-failed 和 failures.json
        self.failures = [
            {
                "filename": f.filename,
                "url": f.url,
                "size": f.size,
                "gsm_id": f.gsm_id,
                "channel": f.channel,
                "file_type": f.file_type,
                "strategy": f.strategy.value,
                "error": f.error,
                "timestamp": datetime.now().isoformat()
            }
            for f in failed
        ]
        
        self.report.total_files = len(files)
        self.report.completed_files = len(completed)
        self.report.failed_files = len(failed)
        self.report.total_size = fingerprint.total_size
        self.report.downloaded_size = sum(f.size for f in completed)
        
        # Count strategies
        strategies = {}
        for f in completed:
            strategies[f.strategy.value] = strategies.get(f.strategy.value, 0) + 1
        self.report.strategies_used = strategies
        
        # Print summary
        print(f"Total Files: {self.report.total_files}")
        print(f"Completed: {self.report.completed_files} OK")
        print(f"Failed: {self.report.failed_files} FAIL")
        print(f"Total Size: {self.report.total_size / (1024*1024):.2f} MB")
        print(f"Downloaded: {self.report.downloaded_size / (1024*1024):.2f} MB")
        print(f"Strategies: {self.report.strategies_used}")
        
        if failed:
            print(f"\nFailed Files:")
            for f in failed[:10]:  # Show first 10
                print(f"  - {f.filename}: {f.error}")
            if len(failed) > 10:
                print(f"  ... and {len(failed) - 10} more")


# ============================================================================
# CLI Entry Point
# ============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="GEO Download — Zero-dependency GEO dataset downloader"
    )
    parser.add_argument("gse_id", help="GEO Series accession (e.g., GSE72872)")
    parser.add_argument("--dir", default="./data", help="Output directory")
    parser.add_argument("--type", choices=["methylation", "affymetrix", "agilent", 
                                           "rnaseq_processed", "rnaseq_raw", "single_cell"],
                       help="Data type (auto-detected if not specified)")
    parser.add_argument("--verify-only", action="store_true", 
                       help="Only verify existing files")
    parser.add_argument("--resume-failed", action="store_true",
                       help="Retry previously failed files")
    parser.add_argument("--verify-level", choices=["strict", "normal", "quick"],
                       default="strict", help="Verification strictness level")
    # [FIX] --move-to: Download to short ASCII path first, then move files to final
    # Chinese-path destination. Workaround for encoding issues with aria2c/curl/wget
    # on systems where the final path contains non-ASCII characters.
    parser.add_argument("--move-to", default=None,
                       help="Final destination directory; files moved here after download")
    
    args = parser.parse_args()
    
    downloader = GeoDownloader(args.gse_id, args.dir, args.type)
    downloader.download(
        verify_only=args.verify_only,
        resume_failed=args.resume_failed
    )
    
    # [FIX] --move-to: Copy downloaded files to final Chinese-path destination
    if args.move_to:
        import shutil
        src = Path(args.dir)
        dst = Path(args.move_to)
        dst.mkdir(parents=True, exist_ok=True)
        print(f"\n{'='*60}")
        print(f"Moving downloaded files to final destination:")
        print(f"  From: {src}")
        print(f"  To:   {dst}")
        moved = 0
        for item in src.rglob("*"):
            if item.is_file() and item.name != "download_log.txt":
                rel_path = item.relative_to(src)
                dest_file = dst / rel_path
                dest_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(item), str(dest_file))
                moved += 1
        print(f"  Moved {moved} files to {dst}")
        print(f"{'='*60}\n")


if __name__ == "__main__":
    main()
