"""is_obfuscated() — heuristic check for clean vs obfuscated files.

Lightweight sniff to decide whether a file needs full pipeline processing.
Checks for PyArmor markers, _var_var_N placeholders, marshal layers,
and other telltale signs of obfuscation.

KNOWN_LIMITATION (calibrated 2026-07-06): against SIGIL's own toolkit source
as the clean control (out/sigil-dist/pyglimmer_toolkit, 51 .py), the best
achievable numbers are TP=98.6% / FP=17.6%. FP<5% is NOT achievable with
substring heuristics alone because SIGIL's source is itself a deobfuscator —
it legitimately contains __pyarmor__ markers (as data to search for),
pyarmor_unpacker identifiers, marshal.loads + exec( combos (loader logic),
and _var_var_N examples (in _name_recovery.py docstrings). The pipeline
early-exit gate therefore stays at PY_SOURCE-only and does NOT auto-skip
PYC_BYTECODE. To raise confidence on PYC, rely on the full decompile+inspect
pipeline rather than this sniff.

Calibration baseline 2026-07-06: TP=98.6%, FP=37.3% (single-marker rule).
Calibration final    2026-07-06: TP=98.6%, FP=17.6% (combo rule + tightened
                          PyArmor markers; see scripts/calibrate_is_obfuscated.py).
Gate decision: NOT EXPANDED to PYC (FP gate <5% not met).
"""
from __future__ import annotations

import re

# PyArmor runtime markers. NOTE: the bare substring b"pyarmor" was removed —
# it FPs on SIGIL's own source (pyarmor_unpacker.py, _pyarmor_runtime_key.py,
# etc. all contain the bare word as identifiers). Replaced with the more
# precise b"pyarmor_enter_" which matches the actual runtime-residue call
# __pyarmor_enter_NNNNN__(...) left in recovered files. b"_pytransform" was
# also dropped — strict substring of b"pytransform" already in the list.
_PYARMOR_MARKERS = [
    b"__pyarmor__",
    b"pytransform",
    b"pyarmor_enter_",
]

# Obfuscation layer markers in source
_SOURCE_OBFUSCATION = [
    "base64.b64decode",
    "base64.b64encode",
    "marshal.loads",
    "marshal.dumps",
    "zlib.decompress",
    "zlib.compress",
    "exec(",
    "compile(",
    "importlib._bootstrap",
    "builtins.__import__",
    "getattr(__builtins__",
    "eval(compile(",
]

# Variable name patterns
_MANGLED_PATTERN = re.compile(rb"_var_var_\d+")

# How much of a .pyc to scan for PyArmor markers. PyArmor v8+ buries markers
# well past the 16-byte header; 512KB covers the overlays we've seen in the wild
# (FarmReel, SDFarm) without reading multi-MB marshalled bodies in full.
DEEP_SCAN_BYTES = 512 * 1024


def is_obfuscated_pyc(pyc_path) -> bool:
    """Quick check on .pyc file headers for obfuscation markers."""
    try:
        with open(pyc_path, "rb") as f:
            head = f.read(DEEP_SCAN_BYTES)
        for marker in _PYARMOR_MARKERS:
            if marker in head:
                return True
    except OSError:
        pass
    return False


def is_obfuscated_source(source_text: str | bytes) -> tuple[bool, str]:
    """Check if source text shows signs of obfuscation.

    Returns (is_obfuscated, reason).
    """
    if isinstance(source_text, str):
        source_text = source_text.encode("utf-8", errors="replace")

    # Fastest check first: _var_var_N pattern
    if _MANGLED_PATTERN.search(source_text):
        return True, "mangled_var_names"

    # PyArmor markers
    for marker in _PYARMOR_MARKERS:
        if marker in source_text:
            return True, "pyarmor_marker"

    # Obfuscation layer patterns. A SINGLE base64/marshal/exec hit is too
    # weak — legit code (crypto, serialization, plugin loaders) trips it.
    # Require a COMBINATION: >=2 distinct layer markers, or 1 marker plus a
    # high base64 ratio (a packed blob), to count as obfuscation.
    hits = [p for p in _SOURCE_OBFUSCATION if p.encode() in source_text]
    b64_lines = sum(1 for line in source_text.split(b"\n")
                    if len(line) > 40 and re.match(rb"^[A-Za-z0-9+/=]+$", line.strip()))
    if len(hits) >= 2:
        return True, f"layer_combo:{','.join(sorted(set(hits)))}"
    if len(hits) >= 1 and b64_lines > 5:
        return True, f"layer_plus_blob:{hits[0]}"
    # high base64 ratio alone (a packed blob with no obvious loader)
    if b64_lines > 20:
        return True, "high_base64_ratio"

    return False, "clean"


def is_obfuscated_file(path) -> tuple[bool, str]:
    """Check a file for obfuscation without full processing."""
    suffix = str(path).lower()
    if suffix.endswith(".pyc") or suffix.endswith(".pyo"):
        if is_obfuscated_pyc(path):
            return True, "obfuscated_pyc"
        return False, "clean_pyc"

    try:
        source = path.read_bytes()
    except OSError:
        return False, "unreadable"

    return is_obfuscated_source(source)
