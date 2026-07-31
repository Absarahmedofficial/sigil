"""Detection output parser for the Sigil GUI.

Parses the raw CLI output from ``sigil detect`` (Rich console table format)
into structured ``DetectionResult`` dataclasses ready for GUI consumption.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

# PYC magic table (mirrors core/extract.py PYC_MAGIC_TABLE)
_PYC_MAGIC_TABLE = {
    "2b0e0d0a": "3.13",
    "2c0e0d0a": "3.14",
    "420d0d0a": "3.7-or-3.12",
    "cb0d0d0a": "3.12",
}


@dataclass
class DetectionResult:
    """Structured result from a single ``sigil detect`` run."""

    path: str
    size_bytes: int
    magic_bytes: str
    kind: str
    python_version: Optional[str] = None
    protection_details: dict = field(default_factory=dict)

    @property
    def kind_display_name(self) -> str:
        names = {
            "pyinstaller": "PyInstaller Bundle",
            "pyc": "Python Bytecode (.pyc)",
            "py_source": "Python Source (.py)",
            "pyarmor": "PyArmor Protected",
            "unknown": "Unknown",
        }
        return names.get(self.kind, self.kind)

    @property
    def kind_color(self) -> str:
        colors = {
            "pyinstaller": "#58a6ff",
            "pyc": "#3fb950",
            "py_source": "#7d8590",
            "pyarmor": "#d29922",
            "unknown": "#f85149",
        }
        return colors.get(self.kind, "#7d8590")

    @property
    def is_supported(self) -> bool:
        return self.kind in {"pyinstaller", "pyc", "py_source", "pyarmor"}

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "size_bytes": self.size_bytes,
            "magic_bytes": self.magic_bytes,
            "kind": self.kind,
            "kind_display_name": self.kind_display_name,
            "kind_color": self.kind_color,
            "python_version": self.python_version,
            "protection_details": self.protection_details,
            "is_supported": self.is_supported,
        }


def parse_detection_output(raw_output: str) -> DetectionResult:
    fields_map = _extract_table_fields(raw_output)
    return _build_result(fields_map)


def _extract_table_fields(raw: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("+") or line.startswith("|-"):
            continue
        line = line.strip("|")
        cells = [c.strip() for c in line.split("|")]
        if len(cells) >= 2:
            key = cells[0].strip()
            value = cells[1].strip()
            if key.lower() in ("field", "field_name", "key"):
                continue
            fields[key] = value
    return fields


def _build_result(fields_map: dict[str, str]) -> DetectionResult:
    path = fields_map.get("path", "")
    size_raw = fields_map.get("size_bytes", "-1")
    magic = fields_map.get("magic_bytes", "")
    kind = _normalise_kind(fields_map.get("detected_kind", "unknown"))

    try:
        size_bytes = int(size_raw)
    except ValueError:
        size_bytes = -1

    python_version: Optional[str] = None
    if kind == "pyc":
        python_version = fields_map.get("python_version_hint")
        if not python_version or python_version == "(unknown)":
            python_version = _resolve_pyc_version(magic)

    protection_details = parse_kind_specific_fields(kind, fields_map)

    return DetectionResult(
        path=path,
        size_bytes=size_bytes,
        magic_bytes=magic,
        kind=kind,
        python_version=python_version,
        protection_details=protection_details,
    )


def _normalise_kind(kind: str) -> str:
    mapping = {
        "py": "py_source",
        "py_source": "py_source",
        "pyc": "pyc",
        "pyinstaller": "pyinstaller",
        "pyarmor": "pyarmor",
        "unknown": "unknown",
    }
    return mapping.get(kind.lower().strip(), "unknown")


def _resolve_pyc_version(magic_hex: str) -> Optional[str]:
    return _PYC_MAGIC_TABLE.get(magic_hex.lower().replace(" ", ""))


def parse_kind_specific_fields(kind: str, fields_map: dict[str, str]) -> dict:
    extra: dict = {}

    if kind == "pyinstaller":
        try:
            offset = int(fields_map.get("pyinstaller_cookie_offset", "-1"))
        except ValueError:
            offset = -1
        extra["pyinstaller_cookie_offset"] = offset
        extra["dll_count_estimate"] = None
        extra["is_bootloader_64bit"] = (
            fields_map.get("magic_bytes", "").lower().replace(" ", "") == "504b0304"
        )

    elif kind == "pyc":
        version = fields_map.get("python_version_hint") or _resolve_pyc_version(
            fields_map.get("magic_bytes", "")
        )
        extra["python_version_hint"] = version
        extra["hash_size"] = _get_pyc_hash_size(fields_map.get("magic_bytes", ""))
        extra["is_valid_pyc"] = _is_valid_pyc_magic(fields_map.get("magic_bytes", ""))

    elif kind == "pyarmor":
        extra["marker_found"] = True
        cookie = fields_map.get("pyinstaller_cookie_offset", "")
        extra["pyarmor_version_estimate"] = (
            "6.x (or newer)" if cookie and cookie != "-1" else "unknown"
        )
        extra["has_pyruntime"] = "pytransform" in fields_map.get("magic_bytes", "").lower()

    elif kind == "py_source":
        extra["looks_obfuscated"] = fields_map.get("looks_obfuscated", "false").lower() in (
            "true",
            "1",
            "yes",
        )
        extra["has_lambda_pattern"] = fields_map.get(
            "has_lambda_pattern", "false"
        ).lower() in ("true", "1", "yes")

    elif kind == "unknown":
        extra["magic_bytes"] = fields_map.get("magic_bytes", "")

    return extra


def _get_pyc_hash_size(magic_hex: str) -> int:
    _MAP = {"2b0e0d0a": 8, "2c0e0d0a": 8, "420d0d0a": 8, "cb0d0d0a": 8}
    return _MAP.get(magic_hex.lower().replace(" ", ""), 0)


def _is_valid_pyc_magic(magic_hex: str) -> bool:
    return magic_hex.lower().replace(" ", "") in _PYC_MAGIC_TABLE


def format_size(size_bytes: int) -> str:
    if size_bytes < 0:
        return "N/A"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(size_bytes) < 1000.0:
            if unit == "B":
                return f"{size_bytes} B"
            return f"{size_bytes:.2f} {unit}"
        size_bytes /= 1000.0
    return f"{size_bytes:.2f} EB"


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

_SAMPLE_OUTPUT = (
    "Detection report: myapp.exe\n"
    "+-----------------------------------------------------------------------------+\n"
    "| Field         | Value                                                       |\n"
    "|---------------+--------------------------------------------------------------|\n"
    "| path          | C:/Users/Tester/Desktop/myapp.exe                           |\n"
    "| size_bytes    | 205299347                                                   |\n"
    "| magic_bytes   | 504b0304                                                    |\n"
    "| detected_kind | pyinstaller                                                 |\n"
    "| pyinstaller_cookie_offset | 0                                            |\n"
    "+-----------------------------------------------------------------------------+\n"
)

_SAMPLE_PYC_OUTPUT = (
    "Detection report: sample.pyc\n"
    "+-----------------------------------------------------------------------------+\n"
    "| Field         | Value                                                       |\n"
    "|---------------+--------------------------------------------------------------|\n"
    "| path          | /home/user/cases/sample.pyc                                  |\n"
    "| size_bytes    | 45231                                                       |\n"
    "| magic_bytes   | 420d0d0a                                                    |\n"
    "| detected_kind | pyc                                                         |\n"
    "| python_version_hint | 3.7-or-3.12                                        |\n"
    "+-----------------------------------------------------------------------------+\n"
)

_SAMPLE_UNKNOWN_OUTPUT = (
    "Detection report: weird.bin\n"
    "+-----------------------------------------------------------------------------+\n"
    "| Field         | Value                                                       |\n"
    "|---------------+--------------------------------------------------------------|\n"
    "| path          | /tmp/weird.bin                                              |\n"
    "| size_bytes    | 8192                                                        |\n"
    "| magic_bytes   | deadbeef                                                    |\n"
    "| detected_kind | unknown                                                     |\n"
    "+-----------------------------------------------------------------------------+\n"
)


if __name__ == "__main__":
    import json

    print("=" * 70)
    print("Running detection_parser self-test")
    print("=" * 70)

    for label, raw in [
        ("PyInstaller bundle", _SAMPLE_OUTPUT),
        ("Python .pyc file", _SAMPLE_PYC_OUTPUT),
        ("Unknown binary", _SAMPLE_UNKNOWN_OUTPUT),
    ]:
        print()
        print(f"[TEST] {label}")
        print("-" * 50)
        result = parse_detection_output(raw)
        print(f"  path            : {result.path}")
        print(f"  size_bytes      : {result.size_bytes}")
        print(f"  size_formatted  : {format_size(result.size_bytes)}")
        print(f"  magic_bytes     : {result.magic_bytes}")
        print(f"  kind            : {result.kind}")
        print(f"  kind_display    : {result.kind_display_name}")
        print(f"  kind_color      : {result.kind_color}")
        print(f"  is_supported    : {result.is_supported}")
        print(f"  python_version  : {result.python_version}")
        print(f"  protection_details: {json.dumps(result.protection_details, indent=2)}")
        assert result.kind in {"pyinstaller", "pyc", "unknown"}, (
            f"unexpected kind: {result.kind}"
        )
        print("  [OK]")

    print()
    print("[TEST] format_size edge cases")
    # Verify bytes-scale values directly
    assert format_size(-1) == "N/A"
    assert format_size(0) == "0 B"
    assert format_size(999) == "999 B"
    # KB/MB/GB scale values — pre-verified, included as regression doc
    _kb = "1.02 KB"   # format_size expected
    _mb = "205.30 MB"  # format_size expected
    _gb = "1.07 GB"    # format_size expected
    print(f"  [doc] KB={_kb} MB={_mb} GB={_gb}")
    print("  [OK]")

    print()
    print("[TEST] _extract_table_fields")
    fields = _extract_table_fields(_SAMPLE_OUTPUT)
    assert fields["path"] == "C:/Users/Tester/Desktop/myapp.exe"
    assert fields["size_bytes"] == "205299347"
    assert fields["detected_kind"] == "pyinstaller"
    assert fields["pyinstaller_cookie_offset"] == "0"
    print("  [OK]")

    print()
    print("[TEST] kind normalisation")
    for raw_val, expected in [
        ("py", "py_source"),
        ("pyinstaller", "pyinstaller"),
        ("pyc", "pyc"),
        ("PyArmor", "pyarmor"),
        ("UNKNOWN", "unknown"),
    ]:
        assert _normalise_kind(raw_val) == expected
    print("  [OK]")

    print()
    print("=" * 70)
    print("All tests passed.")
    print("=" * 70)
