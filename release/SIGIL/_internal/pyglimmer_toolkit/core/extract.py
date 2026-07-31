"""Stage 1: EXTRACT.

Sniff the target and produce something the next stages can chew on:

    .py source        -> copy to <out>/extracted/<name>.py
    .pyc bytecode     -> parse header, copy to <out>/extracted/<name>.pyc,
                         record magic -> Python version in notes
    PyInstaller .exe  -> call `pyinstxtractor.py` (the user must supply the
                         tool path via StripperConfig.pyinstxtractor_path;
                         we do NOT bundle it). The resulting folder of .pyc
                         files is the extracted output.

Magic-number table covers CPython 3.7 through 3.13. Adding a newer Python
just means appending to PYC_MAGIC_TABLE - every other piece of the pipeline
already routes on the version string.

This module is intentionally stdlib-only. No third-party imports. The whole
EXTRACT stage must work offline with nothing but a Python interpreter.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

# PYC_MAGIC_TABLE: (4-byte magic) -> (python_version_string, source_hash_size)
# Source: CPython's Lib/importlib/_bootstrap_external.py (PEP 552 added source
# hash in 3.7). 3.7 and 3.13 share the first three bytes 42 0d - resolve below.
# NOTE: the 4th byte is 0x0a (newline), NOT 0x0d (carriage return).  \r\n in
# Python source is the *escape sequence*, not raw bytes.
PYC_MAGIC_TABLE: dict = {
    b"\x2b\x0e\x0d\x0a": ("3.13", 8),
    b"\x2c\x0e\x0d\x0a": ("3.14", 8),
    b"\x42\x0d\x0d\x0a": ("3.7-or-3.12", 8),  # ambiguous: 3.7, 3.8, 3.9, 3.10, 3.11, 3.12 all share this prefix
    b"\xcb\x0d\x0d\x0a": ("3.12", 8),  # canonical 3.12 magic
}


def _resolve_magic(magic: bytes):
    """Look up magic -> (version, hash_size).  Disambiguates 3.7..3.12."""
    entry = PYC_MAGIC_TABLE.get(magic)
    if entry is not None:
        return entry
    return ("unknown", 0)


PYINSTALLER_MAGIC = b"MEI\014\013\012\013\016"
PYARMOR_MAGIC_MARKERS = (b"__pyarmor__", b"pytransform")
SNIFF_BYTES = 64          # fast pass: just for plain .py text sniffing
DEEP_SCAN_BYTES = 512 * 1024   # scan deeper for markers in PE overlays/embedded data

TOOLS_DIR = Path(__file__).parent.parent.parent / "tools"


def find_pyinstxtractor(user_path: Optional[Path]) -> Optional[Path]:
    """Locate pyinstxtractor.py.

    Priority order:
    1. Explicit user path (always wins)
    2. Bundled tool: <tools_dir>/pyinstxtractor.py
    3. On PATH: shutil.which('pyinstxtractor.py') or 'pyinstxtractor'

    Returns the resolved Path or None if nothing found.
    """
    # 1. User-supplied override — always wins, trust it verbatim
    if user_path is not None:
        if user_path.is_file():
            return user_path
        # Accept a directory — look for pyinstxtractor.py inside it
        candidate = user_path / "pyinstxtractor.py"
        if candidate.is_file():
            return candidate
        # User provided something — either a nonexistent file or a directory
        # without pyinstxtractor.py. Return None to trigger clear error.
        return None

    # 2. Bundled tool (next to this file's tools/ directory)
    bundled = TOOLS_DIR / "pyinstxtractor.py"
    if bundled.is_file():
        return bundled

    # 3. On PATH
    on_path = shutil.which("pyinstxtractor.py") or shutil.which("pyinstxtractor")
    if on_path:
        return Path(on_path)

    return None


def sniff(path: Path) -> str:
    """Return one of 'pyarmor', 'pyinstaller', 'pyc', 'py', 'unknown'. Never raises."""
    try:
        with path.open("rb") as f:
            head = f.read(SNIFF_BYTES)
    except OSError:
        return "unknown"

    # Fast pass: PyArmor markers in first 64 bytes
    if any(marker in head for marker in PYARMOR_MAGIC_MARKERS):
        return "pyarmor"

    if PYINSTALLER_MAGIC in head:
        return "pyinstaller"

    if len(head) >= 4 and (head[:4] in PYC_MAGIC_TABLE or head[:4] == b"\x42\x0d\r\n"):
        return "pyc"

    # Deep scan: PyArmor markers can be buried in PE overlays (>64 bytes in).
    # Only scan if the file is not tiny (skip .py/.pyc already handled above).
    try:
        file_size = path.stat().st_size
        if file_size > SNIFF_BYTES:
            scan_size = min(DEEP_SCAN_BYTES, file_size)
            with path.open("rb") as f:
                f.seek(0)
                chunk = f.read(scan_size)
            if any(marker in chunk for marker in PYARMOR_MAGIC_MARKERS):
                return "pyarmor"
            # Also check tail for PyInstaller cookie (can be at end of file)
            tail_size = min(8192, file_size)
            with path.open("rb") as f:
                f.seek(-tail_size, 2)
                tail = f.read(tail_size)
            if PYINSTALLER_MAGIC in tail:
                return "pyinstaller"
    except OSError:
        pass

    try:
        text = head.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return "unknown"

    if any(kw in text for kw in ("def ", "import ", "class ", "from ", "if ", "#")):
        return "py"

    # Lambda-wrapped sources (e.g. (lambda: (lambda: ...))()) contain no
    # top-level def/class/import, so the keyword check above misses them.
    # `lambda` is a reliable signal: it never appears in binary blobs.
    if "lambda" in text or "exec(" in text or "marshal" in text:
        return "py"

    return "unknown"


def extract_py(target: Path, out_dir: Path, notes: list):
    """Plain .py: copy through."""
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / target.name
    shutil.copy2(target, dest)
    notes.append(f"copied .py source to {dest}")
    return dest, [dest]


def extract_pyc(target: Path, out_dir: Path, notes: list):
    """Read .pyc header, copy to out_dir, record magic -> version."""
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / target.name
    shutil.copy2(target, dest)

    with target.open("rb") as f:
        magic = f.read(4)
        if len(magic) != 4:
            notes.append(f"file too short to be a .pyc: {target}")
            return None, []

    version, hash_size = _resolve_magic(magic)
    notes.append(f"detected .pyc magic {magic.hex()} -> Python {version} (hash_size={hash_size})")
    notes.append(f"copied .pyc to {dest}")
    return dest, [dest]


def extract_pyinstaller(
    target: Path,
    out_dir: Path,
    pyinstxtractor_path: Optional[Path],
    notes: list,
):
    """PyInstaller bundle: extract using pyinstxtractor.py.

    Auto-discovers the tool in priority order:
    1. Explicit path supplied via StripperConfig.pyinstxtractor_path
    2. Bundled tools/pyinstxtractor.py (next to this package)
    3. pyinstxtractor on PATH

    If no tool found, returns (None, []) with a helpful error note.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    # Prefer pyinstxtractor-ng via its importable API (works inside a frozen
    # PyInstaller exe, where `python -m ...` subprocess can't run). It also
    # extracts the PYZ across Python versions; the bundled v2.0 skips the PYZ
    # when run under a different Python than the target.
    ng_ok = False
    try:
        import importlib.util as _ilu
        if _ilu.find_spec("pyinstxtractor_ng") is not None:
            from pyinstxtractor_ng import PyInstArchive
            import os as _os
            cwd = _os.getcwd()
            try:
                _os.chdir(target.parent)  # so {name}_extracted lands next to target
                arch = PyInstArchive(str(target))
                if arch.open() and arch.checkFile() and arch.getCArchiveInfo():
                    arch.parseTOC()
                    arch.extractFiles(False)
                    arch.close()
                    ng_ok = True
                    notes.append("pyinstxtractor-ng: extracted via API")
                else:
                    arch.close()
                    notes.append("pyinstxtractor-ng: failed to parse PyInstaller archive")
            finally:
                _os.chdir(cwd)
    except Exception as e:  # noqa: BLE001
        notes.append(f"pyinstxtractor-ng API raised: {type(e).__name__}: {e}")

    if not ng_ok:
        # Fallback: bundled pyinstxtractor.py via subprocess — only works when a
        # real python interpreter is available (NOT inside a frozen exe).
        if getattr(sys, "frozen", False):
            notes.append("pyinstxtractor-ng unavailable; subprocess fallback can't run in frozen exe")
            return None, []
        pyinstxtractor_path = find_pyinstxtractor(pyinstxtractor_path)
        if pyinstxtractor_path is None:
            notes.append(
                "PyInstaller bundle detected but no pyinstxtractor found. "
                "Install pyinstxtractor-ng (`pip install pyinstxtractor-ng`) for "
                "best results, or place pyinstxtractor.py in tools/. "
                "Download from https://github.com/extremecoders-re/pyinstxtractor"
            )
            return None, []
        cmd = [sys.executable, str(pyinstxtractor_path), str(target)]
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=300, check=False,
            cwd=target.parent,
        )
        notes.append(f"running {pyinstxtractor_path.name}: {' '.join(cmd)}")
        notes.append(f"{pyinstxtractor_path.name} stdout: {result.stdout.strip()[:400]}")
        if result.returncode != 0:
            notes.append(
                f"pyinstxtractor exited {result.returncode}; stderr: "
                f"{result.stderr.strip()[:300]}"
            )
            return None, []

    expected = target.parent / f"{target.stem}_extracted"
    if not expected.is_dir():
        # pyinstxtractor sometimes uses target.name (with suffix) instead of stem
        expected2 = target.parent / f"{target.name}_extracted"
        if expected2.is_dir():
            expected = expected2
        else:
            # Fallback: check cwd (older pyinstxtractor versions)
            cwd_fallback = Path.cwd() / f"{target.stem}_extracted"
            if cwd_fallback.is_dir():
                expected = cwd_fallback
            else:
                cwd_fallback2 = Path.cwd() / f"{target.name}_extracted"
                if cwd_fallback2.is_dir():
                    expected = cwd_fallback2
                else:
                    notes.append(f"expected output folder not found: {expected}")
                    return None, []

    dest = out_dir / expected.name
    if dest.exists():
        shutil.rmtree(dest)
    shutil.move(str(expected), str(dest))

    files = sorted(p for p in dest.rglob("*") if p.is_file())
    notes.append(f"pyinstxtractor produced {len(files)} files in {dest}")
    return dest, files