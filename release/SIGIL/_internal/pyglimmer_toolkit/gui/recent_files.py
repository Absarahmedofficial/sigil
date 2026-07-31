"""Recent Files manager — stores last 10 processed files across sessions."""

from PySide6.QtCore import QSettings


class RecentFiles:
    """Persistent recent-files list backed by QSettings."""

    MAX_RECENT = 10
    ORG = "pyglimmer"
    APP = "sigil"
    KEY = "recent_files"

    def __init__(self) -> None:
        self._settings = QSettings(self.ORG, self.APP)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def add(self, file_path: str) -> None:
        """Add a file to the recent list. Moves to top if already present."""
        recent = self.get_all()
        # Remove if already there (will re-add at front)
        recent = [f for f in recent if f != file_path]
        recent.insert(0, file_path)
        recent = recent[: self.MAX_RECENT]
        self._save(recent)

    def get_all(self) -> list[str]:
        """Return the current recent-files list (oldest first, newest at index 0)."""
        raw = self._settings.value(self.KEY, "[]", str)
        try:
            import json

            return json.loads(raw)
        except Exception:
            return []

    def clear(self) -> None:
        """Remove all recent files."""
        self._settings.setValue(self.KEY, "[]")
        self._settings.sync()

    def remove(self, file_path: str) -> None:
        """Remove a specific file from the list."""
        recent = self.get_all()
        recent = [f for f in recent if f != file_path]
        self._save(recent)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _save(self, files: list[str]) -> None:
        import json

        self._settings.setValue(self.KEY, json.dumps(files))
        self._settings.sync()
