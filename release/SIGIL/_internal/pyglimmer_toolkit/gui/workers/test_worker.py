# TestWorker — runs `sigil self-test` with configurable options.
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot


class TestWorker(QObject):
    """Async worker that runs the self-test benchmark."""

    progress = Signal(float, str)  # fraction, message
    log_line = Signal(str)         # single line of stdout/stderr
    finished = Signal(dict)        # final result dict
    error = Signal(str)            # error message

    def __init__(
        self,
        cases_dir: Path,
        out: Path,
        decompiler: Path | None = None,
        with_cleanup: bool = False,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._cases_dir = cases_dir
        self._out = out
        self._decompiler = decompiler
        self._with_cleanup = with_cleanup
        self._process: object | None = None

    @Slot()
    def run(self) -> None:
        """Execute ``sigil self-test``."""
        import subprocess

        self.progress.emit(0.0, "Starting self-test...")

        cmd = [
            sys.executable,
            "-m",
            "pyglimmer_toolkit.cli",
            "self-test",
            "--cases",
            str(self._cases_dir),
            "--out",
            str(self._out),
        ]

        if self._decompiler:
            cmd.extend(["--decompiler", str(self._decompiler)])

        if self._with_cleanup:
            cmd.append("--with-cleanup")

        try:
            self.progress.emit(0.1, "Launching subprocess...")
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,  # line buffered
                cwd=_find_project_root(),
            )
            self._process = proc

            # Stream lines
            for line in proc.stdout:
                line = line.rstrip("\n\r")
                self.log_line.emit(line)
                # Heuristic progress
                self._guess_progress(line)

            returncode = proc.wait()
            if returncode != 0:
                self.error.emit(f"Self-test failed with exit code {returncode}")
            else:
                self.progress.emit(1.0, "Self-test complete")
                self.finished.emit({
                    "cases_dir": str(self._cases_dir),
                    "out": str(self._out),
                    "returncode": returncode,
                })

        except FileNotFoundError:
            self.error.emit("sigil CLI entry point not found")
        except Exception as exc:  # noqa: BLE001
            self.error.emit(str(exc))

    def stop(self) -> None:
        """Request cancellation by killing the subprocess."""
        if self._process:
            try:
                self._process.kill()
            except Exception:  # noqa: BLE001
                pass

    def _guess_progress(self, line: str) -> None:
        """Emit progress updates based on output heuristics."""
        line_lower = line.lower()
        if "running" in line_lower:
            self.progress.emit(0.3, "Running tests...")
        elif "compiling" in line_lower or "building" in line_lower:
            self.progress.emit(0.5, "Building test cases...")
        elif "evaluating" in line_lower or "testing" in line_lower:
            self.progress.emit(0.8, "Evaluating...")


def _find_project_root() -> Path:
    """Return the sigil-dist root (the directory that contains pyglimmer_toolkit/)."""
    # __file__ = .../sigil-dist/pyglimmer_toolkit/gui/workers/test_worker.py
    # 1 parent = workers/
    # 2 parent = gui/
    # 3 parent = pyglimmer_toolkit/
    # 4 parent = sigil-dist/  ← this is what we need
    return Path(__file__).resolve().parent.parent.parent.parent
