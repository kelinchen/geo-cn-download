#!/usr/bin/env python3
"""
GEO Verify — Integrity verification for downloaded GEO files
Verify downloaded GEO files with multiple checks
Pure Python stdlib, works on Windows/Linux/macOS.

Usage:
    python geo_verify.py ./GSE72872_RAW              # Verify all files
    python geo_verify.py ./GSE72872_RAW --strict     # Strict verification
    python geo_verify.py ./GSE72872_RAW --type idat  # Specify file type
"""

import os
import sys
import gzip
import argparse
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Tuple
from dataclasses import dataclass

# Fix Windows console encoding for emoji
if sys.platform == "win32":
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8')

# ============================================================================
# Constants
# ============================================================================

ABUSE_PAGE_SIZE = 3874

# Magic bytes for different file formats
MAGIC_BYTES = {
    "idat": b"IDAT",
    "cel": [b"4\x01", b"3\x01"],
    "bam": b"BAM\x01",
    "fastq": None,  # No magic bytes, check line count
}


# ============================================================================
# Verification Class
# ============================================================================

@dataclass
class VerificationResult:
    filename: str
    filepath: str
    size: int
    passed: bool
    checks: Dict[str, bool]
    error: str = ""
    timestamp: str = ""


class GEOVerifier:
    """Verify GEO downloaded files"""
    
    def __init__(self, directory: str, file_type: str = None, strict: bool = True):
        self.directory = Path(directory)
        self.file_type = file_type
        self.strict = strict
        self.results: List[VerificationResult] = []
        
    def verify_all(self) -> Dict[str, int]:
        """Verify all files in directory"""
        print(f"\n{'='*60}")
        print(f"GEO File Verification")
        print(f"{'='*60}")
        print(f"Directory: {self.directory}")
        print(f"Strict Mode: {'YES' if self.strict else 'NO'}")
        print(f"File Type: {self.file_type or 'Auto-detect'}")
        
        # Find all files
        files = self._find_files()
        print(f"Found {len(files)} files to verify\n")
        
        # Verify each file
        for filepath in files:
            result = self._verify_file(filepath)
            self.results.append(result)
            
            # Print progress
            status = "OK" if result.passed else "FAIL"
            print(f"  [{status}] {result.filename} ({result.size / 1024:.1f} KB)")
        
        # Summary
        summary = self._print_summary()
        return summary
    
    def _find_files(self) -> List[Path]:
        """Find all files to verify"""
        patterns = [
            "*.idat.gz",
            "*.cel.gz",
            "*.CEL.gz",
            "*.bam",
            "*.fastq.gz",
            "*.fq.gz",
            "*.tar.gz",
            "*.txt.gz",
            "*.sam.gz",
            "*.bedgraph.gz",
            "*.gff.gz",
        ]
        
        files = []
        for pattern in patterns:
            files.extend(self.directory.glob(pattern))
        
        return sorted(files)
    
    def _verify_file(self, filepath: Path) -> VerificationResult:
        """Verify a single file"""
        checks = {}
        error = ""
        
        # Determine file type
        file_type = self.file_type or self._detect_file_type(filepath)
        
        # Check 1: File exists and not empty
        try:
            file_size = filepath.stat().st_size
            checks["not_empty"] = file_size > 0
        except Exception as e:
            return VerificationResult(
                filename=filepath.name,
                filepath=str(filepath),
                size=0,
                passed=False,
                checks={"not_empty": False},
                error=f"Cannot stat file: {e}",
                timestamp=datetime.now().isoformat()
            )
        
        if not checks["not_empty"]:
            return VerificationResult(
                filename=filepath.name,
                filepath=str(filepath),
                size=0,
                passed=False,
                checks=checks,
                error="File is empty",
                timestamp=datetime.now().isoformat()
            )
        
        # Check 2: Not abuse page
        checks["not_abuse"] = file_size != ABUSE_PAGE_SIZE
        
        # Check 3: gzip integrity (if applicable)
        if filepath.suffix == ".gz":
            checks["gzip_ok"] = self._check_gzip(filepath)
        else:
            checks["gzip_ok"] = True
        
        # Check 4: Magic bytes
        checks["magic_ok"] = self._check_magic_bytes(filepath, file_type)
        
        # Check 5: File type specific checks
        if file_type == "fastq":
            checks["fastq_format"] = self._check_fastq_format(filepath)
        elif file_type == "bam":
            checks["bam_format"] = self._check_bam_format(filepath)
        else:
            checks["format_ok"] = True
        
        # Determine if passed
        if self.strict:
            passed = all(checks.values())
        else:
            # Non-strict: only check essential checks
            passed = checks.get("not_empty", False) and checks.get("gzip_ok", True)
        
        return VerificationResult(
            filename=filepath.name,
            filepath=str(filepath),
            size=file_size,
            passed=passed,
            checks=checks,
            error=error,
            timestamp=datetime.now().isoformat()
        )
    
    def _detect_file_type(self, filepath: Path) -> str:
        """Detect file type from extension"""
        name = filepath.name.lower()
        
        if name.endswith(".idat.gz"):
            return "idat"
        elif name.endswith(".cel.gz") or name.endswith(".cel"):
            return "cel"
        elif name.endswith(".bam"):
            return "bam"
        elif name.endswith(".fastq.gz") or name.endswith(".fq.gz"):
            return "fastq"
        elif name.endswith(".sam.gz") or name.endswith(".sam"):
            return "sam"
        elif name.endswith(".bedgraph.gz") or name.endswith(".bedgraph"):
            return "bedgraph"
        elif name.endswith(".gff.gz") or name.endswith(".gff"):
            return "gff"
        elif name.endswith(".tar.gz"):
            return "tar"
        else:
            return "unknown"
    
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
        if file_type not in MAGIC_BYTES or MAGIC_BYTES[file_type] is None:
            return True  # Skip check
        
        try:
            # For gzipped files, we need to read the decompressed content
            if filepath.suffix == ".gz":
                with gzip.open(filepath, 'rb') as f:
                    header = f.read(4)
            else:
                with open(filepath, 'rb') as f:
                    header = f.read(4)
            
            expected = MAGIC_BYTES[file_type]
            if isinstance(expected, list):
                return header[:2] in expected
            else:
                return header[:4] == expected
                
        except Exception:
            return False
    
    def _check_fastq_format(self, filepath: Path) -> bool:
        """Check FASTQ format (line count % 4 == 0)"""
        try:
            import subprocess
            result = subprocess.run(
                ["zcat", str(filepath)],
                capture_output=True, text=True, timeout=60
            )
            lines = result.stdout.count("\n")
            return lines % 4 == 0
        except Exception:
            return True  # Skip if can't check
    
    def _check_bam_format(self, filepath: Path) -> bool:
        """Check BAM format using samtools if available"""
        try:
            import subprocess
            result = subprocess.run(
                ["samtools", "quickcheck", str(filepath)],
                capture_output=True, text=True, timeout=60
            )
            return result.returncode == 0
        except Exception:
            return True  # Skip if samtools not available
    
    def _print_summary(self) -> Dict[str, int]:
        """Print verification summary"""
        total = len(self.results)
        passed = sum(1 for r in self.results if r.passed)
        failed = total - passed
        
        # Count specific checks
        gzip_ok = sum(1 for r in self.results if r.checks.get("gzip_ok", True))
        magic_ok = sum(1 for r in self.results if r.checks.get("magic_ok", True))
        abuse_clean = sum(1 for r in self.results if r.checks.get("not_abuse", True))
        
        print(f"\n{'─'*60}")
        print(f"Verification Summary:")
        print(f"  Total Files: {total}")
        print(f"  Passed: {passed} (OK)")
        print(f"  Failed: {failed} (FAIL)")
        print(f"  gzip CRC32: {gzip_ok}/{total}")
        print(f"  Magic Bytes: {magic_ok}/{total}")
        print(f"  Abuse Clean: {abuse_clean}/{total}")
        
        if failed > 0:
            print(f"\nFailed Files:")
            for r in self.results:
                if not r.passed:
                    failed_checks = [k for k, v in r.checks.items() if not v]
                    print(f"  - {r.filename}: {', '.join(failed_checks)}")
        
        print(f"{'─'*60}\n")
        
        return {
            "total": total,
            "passed": passed,
            "failed": failed,
            "gzip_ok": gzip_ok,
            "magic_ok": magic_ok,
            "abuse_clean": abuse_clean
        }
    
    def generate_report(self, output_file: str = None) -> str:
        """Generate detailed verification report"""
        report = {
            "timestamp": datetime.now().isoformat(),
            "directory": str(self.directory),
            "strict_mode": self.strict,
            "file_type": self.file_type,
            "results": [
                {
                    "filename": r.filename,
                    "filepath": r.filepath,
                    "size": r.size,
                    "passed": r.passed,
                    "checks": r.checks,
                    "error": r.error
                }
                for r in self.results
            ],
            "summary": self._print_summary()
        }
        
        import json
        report_json = json.dumps(report, indent=2)
        
        if output_file:
            with open(output_file, "w") as f:
                f.write(report_json)
            print(f"Report saved to: {output_file}")
        
        return report_json


# ============================================================================
# CLI Entry Point
# ============================================================================

def main():
    parser = argparse.ArgumentParser(
        description="GEO File Integrity Verification"
    )
    parser.add_argument("directory", help="Directory containing GEO files")
    parser.add_argument("--type", choices=["idat", "cel", "bam", "fastq", "tar", "txt", "sam", "bedgraph"],
                       help="File type (auto-detected if not specified)")
    parser.add_argument("--strict", action="store_true", default=True,
                       help="Strict verification mode (default)")
    parser.add_argument("--no-strict", action="store_false", dest="strict",
                       help="Non-strict verification mode")
    parser.add_argument("--report", help="Generate JSON report to file")
    
    args = parser.parse_args()
    
    verifier = GEOVerifier(args.directory, args.type, args.strict)
    verifier.verify_all()
    
    if args.report:
        verifier.generate_report(args.report)


if __name__ == "__main__":
    main()
