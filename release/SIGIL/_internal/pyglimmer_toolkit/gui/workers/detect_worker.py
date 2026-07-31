# DetectWorker — runs `sigil detect` as a subprocess in a background thread.
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot


class DetectWorker(QObject):
    """Async worker that runs ``sigil detect`` and streams output."""

    log_line = Signal(str)     # real-time output line
    finished = Signal(dict)    # parsed result dict
    error = Signal(str)        # error message

    def __init__(self, target: Path, parent: QObject | None = None):
        super().__init__(parent)
        self._target = target
        self._process: object | None = None

    @Slot()
    def run(self) -> None:
        """Execute ``sigil detect <target>`` in a subprocess."""
        try:
            cmd = [sys.executable, "-m", "pyglimmer_toolkit.cli", "detect", str(self._target)]
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                cwd=_find_project_root(),
            )
            self._process = proc

            # Stream output lines
            raw_lines: list[str] = []
            for line in proc.stdout:
                line = line.rstrip("\n\r")
                self.log_line.emit(line)
                raw_lines.append(line)

            returncode = proc.wait()
            raw_output = "\n".join(raw_lines)

            # Parse detection output
            parsed: dict = {
                "path": str(self._target),
                "size_bytes": self._target.stat().st_size if self._target.exists() else -1,
                "raw_output": raw_output,
                "stderr": "",
                "returncode": returncode,
            }

            if returncode != 0:
                self.error.emit(f"Detection failed with exit code {returncode}")
            else:
                self.finished.emit(parsed)

        except subprocess.TimeoutExpired:
            self.error.emit("Detection timed out (120 s)")
        except FileNotFoundError:
            self.error.emit("sigil CLI entry point not found")
        except Exception as exc:  # noqa: BLE001
            self.error.emit(str(exc))

    def stop(self) -> None:
        """Kill the subprocess if still running."""
        if self._process:
            try:
                self._process.kill()
            except Exception:  # noqa: BLE001
                pass


def _find_project_root() -> Path:
    """Return the sigil-dist root (the directory that contains pyglimmer_toolkit/)."""
    # __file__ = .../sigil-dist/pyglimmer_toolkit/gui/workers/detect_worker.py
    # parent = workers/
    # parent = gui/
    # parent = pyglimmer_toolkit/
    # parent = sigil-dist/  ← this is what we need
    return Path(__file__).resolve().parent.parent.parent.parent
