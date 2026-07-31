"""Decompiler result cache.

Caches decompiled .pyc output by SHA-256 content hash.
Avoids redundant subprocess calls to pycdc/pylingual.

Cache layout:
    ~/.sigil/cache/
        index.json              # {cache_key: {pyc_hash, tool, tool_version, timestamp}}
        <cache_key>.py          # decompiled source
        <cache_key>.meta.json   # metadata
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

DEFAULT_CACHE_DIR = Path.home() / ".sigil" / "cache"


@dataclass
class CacheEntry:
    """One cached decompilation result."""
    cache_key: str
    pyc_hash: str
    tool: str          # "pycdc" or "pylingual"
    tool_version: str
    timestamp: str
    source_hash: str   # hash of the decompiled source (for integrity)


@dataclass
class DecompilerCache:
    """File-based cache for decompiler results."""

    cache_dir: Path = field(default_factory=lambda: DEFAULT_CACHE_DIR)

    def __post_init__(self):
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._index_path = self.cache_dir / "index.json"
        self._index: dict = {}
        self._load_index()

    def _load_index(self):
        if self._index_path.exists():
            try:
                self._index = json.loads(self._index_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                self._index = {}

    def _save_index(self):
        self._index_path.write_text(
            json.dumps(self._index, indent=2), encoding="utf-8"
        )

    def _pyc_key(self, pyc_path: Path) -> str:
        """Generate cache key from .pyc content hash."""
        h = hashlib.sha256()
        with open(pyc_path, "rb") as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()[:16]

    def get(self, pyc_path: Path) -> Optional[str]:
        """Return cached decompiled source, or None if not cached."""
        key = self._pyc_key(pyc_path)
        entry = self._index.get(key)
        if entry is None:
            return None

        cached_src = self.cache_dir / f"{key}.py"
        if not cached_src.exists():
            # Stale index entry
            self._index.pop(key, None)
            self._save_index()
            return None

        return cached_src.read_text(encoding="utf-8")

    def put(self, pyc_path: Path, source: str, tool: str, tool_version: str = "unknown"):
        """Store decompiled source in cache."""
        key = self._pyc_key(pyc_path)
        src_hash = hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]

        # Write source
        (self.cache_dir / f"{key}.py").write_text(source, encoding="utf-8")

        # Write metadata
        meta = {
            "cache_key": key,
            "pyc_hash": key,
            "tool": tool,
            "tool_version": tool_version,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "source_hash": src_hash,
        }
        (self.cache_dir / f"{key}.meta.json").write_text(
            json.dumps(meta, indent=2), encoding="utf-8"
        )

        # Update index
        self._index[key] = meta
        self._save_index()

    def invalidate(self, pyc_path: Optional[Path] = None):
        """Invalidate cache entry, or everything if no path given."""
        if pyc_path:
            key = self._pyc_key(pyc_path)
            self._index.pop(key, None)
            (self.cache_dir / f"{key}.py").unlink(missing_ok=True)
            (self.cache_dir / f"{key}.meta.json").unlink(missing_ok=True)
        else:
            self._index.clear()
            for f in self.cache_dir.iterdir():
                if f.is_file():
                    f.unlink()
        self._save_index()

    def stats(self) -> dict:
        """Return cache statistics."""
        total_entries = len(self._index)
        total_bytes = sum(
            (self.cache_dir / f"{k}.py").stat().st_size
            for k in self._index
            if (self.cache_dir / f"{k}.py").exists()
        )
        tools: dict = {}
        for entry in self._index.values():
            t = entry.get("tool", "unknown")
            tools[t] = tools.get(t, 0) + 1

        return {
            "entries": total_entries,
            "size_mb": round(total_bytes / 1024 / 1024, 2),
            "tools": tools,
            "cache_dir": str(self.cache_dir),
        }

    def __len__(self) -> int:
        """Number of cached entries (for `sigil cache clear` and stats)."""
        return len(self._index)
