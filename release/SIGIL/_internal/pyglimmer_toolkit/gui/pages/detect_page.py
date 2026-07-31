# DetectPage — Detection tab with file drop + run button + results.
from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import QThread, Qt
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QFileDialog,
    QFrame,
)

from ..theme import (
    BG_BASE, BG_RAISED, BG_OVERLAY, BORDER, TEXT_PRIMARY, TEXT_SECONDARY,
    ACCENT, DANGER
)
from ..widgets import FileDropZone, AnimatedProgressBar, DetectionResultView, TerminalWidget
from ..recent_files import RecentFiles
from ..workers import DetectWorker


def _parse_detect_output(raw_output: str) -> dict:
    """Parse the Rich table output from `sigil detect`.

    Extracts field/value pairs from the ASCII table format:
        | Field         | Value                                                       |
        |---------------+---------------------------------------------------------------|
        | path          | /some/path.py                                               |
        | size_bytes    | 496                                                          |
        | detected_kind | py_source                                                    |

    Returns a dict with extracted fields.
    """
    result: dict = {}

    # Match table rows: | field_name | value |
    # The separator line has |----...----+| so we skip those
    row_pattern = re.compile(r"\|\s*([a-zA-Z_]+)\s*\|\s*(.+?)\s*\|")

    for match in row_pattern.finditer(raw_output):
        key = match.group(1).strip()
        value = match.group(2).strip()

        # Skip separator-like lines (contain only dashes)
        if key == "" or set(key) == {"-"}:
            continue

        # Convert numeric strings
        if key == "size_bytes":
            try:
                value = int(value)
            except ValueError:
                pass

        result[key] = value

    # Extract title if present (for filename)
    title_pattern = re.compile(r"Detection report:\s*(.+)")
    title_match = title_pattern.search(raw_output)
    if title_match:
        result["_title"] = title_match.group(1).strip()

    return result


class DetectPage(QWidget):
    """Detect tab — identify obfuscation in Python files."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        self._worker: DetectWorker | None = None
        self._worker_thread: QThread | None = None
        self._target_path: Path | None = None

        self._setup_ui()
        self._apply_theme()

    def _setup_ui(self) -> None:
        """Build the page layout."""
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(12)

        # Header
        header = QHBoxLayout()
        title = QLabel("Detection")
        title.setObjectName("title")
        title.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 13pt; font-weight: 600;")
        subtitle = QLabel("Analyze a file for obfuscation signatures")
        subtitle.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10pt;")
        subtitle.setWordWrap(True)
        header.addWidget(title)
        header.addWidget(subtitle)
        header.addStretch()
        main_layout.addLayout(header)

        # File drop zone
        self.drop_zone = FileDropZone("Drop target file here", self)
        self.drop_zone.file_selected.connect(self._on_file_selected)
        main_layout.addWidget(self.drop_zone)

        # Controls row
        controls = QHBoxLayout()
        controls.setSpacing(8)

        self.run_btn = QPushButton("Run Detection")
        self.run_btn.setObjectName("primary")
        self.run_btn.setEnabled(False)
        self.run_btn.clicked.connect(self._run_detection)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._cancel_detection)

        self.clear_btn = QPushButton("Clear")
        self.clear_btn.clicked.connect(self._clear_results)

        controls.addWidget(self.run_btn)
        controls.addWidget(self.cancel_btn)
        controls.addWidget(self.clear_btn)
        controls.addStretch()

        main_layout.addLayout(controls)

        # Progress bar
        self.progress = AnimatedProgressBar(self)
        self.progress.setVisible(False)
        main_layout.addWidget(self.progress)

        # Output log terminal
        log_label = QLabel("Output Log")
        log_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10pt; font-weight: 600;")
        main_layout.addWidget(log_label)

        self.log_widget = TerminalWidget(self)
        self.log_widget.setMaximumHeight(200)
        main_layout.addWidget(self.log_widget)

        # Results card
        self.result_view = DetectionResultView(self)
        main_layout.addWidget(self.result_view)

        main_layout.addStretch()

    def _apply_theme(self) -> None:
        """Theme is handled globally via QApplication stylesheet."""
        pass

    def _on_file_selected(self, path: str) -> None:
        """Handle file selection."""
        self._target_path = Path(path)
        self.run_btn.setEnabled(True)
        self.run_btn.setText(f"Run Detection: {self._target_path.name}")

    def _run_detection(self) -> None:
        """Start detection in a worker thread."""
        if not self._target_path:
            return

        self._clear_results()
        self._set_running(True)

        # Create worker and thread
        self._worker_thread = QThread()
        self._worker = DetectWorker(self._target_path)
        self._worker.moveToThread(self._worker_thread)

        # Connect signals
        self._worker_thread.started.connect(self._worker.run)
        self._worker.log_line.connect(self.log_widget.append_line)
        self._worker.finished.connect(self._on_finished)
        self._worker.error.connect(self._on_error)
        self._worker.error.connect(self._worker_thread.quit)
        self._worker.finished.connect(self._worker_thread.quit)
        self._worker_thread.finished.connect(self._cleanup_thread)

        # Start
        self._worker_thread.start()

    def _on_finished(self, result: dict) -> None:
        """Handle successful detection."""
        self._set_running(False)
        self.progress.set_progress(1.0, "Detection complete")

        # Add to recent files
        if self._target_path:
            RecentFiles().add(str(self._target_path.resolve()))
            self.drop_zone.update_recent_files()

        # Parse the raw CLI output to extract structured fields
        raw_output = result.get("raw_output", "")
        parsed = _parse_detect_output(raw_output)

        # Merge parsed fields with result dict
        result.setdefault("detected_kind", parsed.get("detected_kind", "unknown"))
        result.setdefault("magic_bytes", parsed.get("magic_bytes", ""))
        result.setdefault("_title", parsed.get("_title", ""))

        # Populate the card
        self.result_view.set_result(result)

    def _on_error(self, message: str) -> None:
        """Handle detection error."""
        self._set_running(False)
        self.progress.set_error(f"Error: {message}")

        # Show error state in result view
        self.result_view.set_result({
            "detected_kind": "unknown",
            "path": str(self._target_path) if self._target_path else "",
            "size_bytes": -1,
            "magic_bytes": "",
            "raw_output": f"Error: {message}",
        })

    def _clear_results(self) -> None:
        """Clear all results and reset state."""
        self.progress.reset()
        self.progress.setVisible(False)
        self.result_view.clear()
        if self._target_path:
            self.run_btn.setText(f"Run Detection: {self._target_path.name}")

    def _set_running(self, running: bool) -> None:
        """Update UI state during operation."""
        self.run_btn.setEnabled(not running)
        self.cancel_btn.setEnabled(running)
        self.clear_btn.setEnabled(not running)
        self.drop_zone.setEnabled(not running)
        self.progress.setVisible(running)
        if running:
            self.progress.set_progress(0.0, "Starting detection...")

    def _cancel_detection(self) -> None:
        """Cancel the running detection."""
        if self._worker and self._worker_thread and self._worker_thread.isRunning():
            self._worker.stop()
            self._worker_thread.quit()
            # Wait up to 3s for clean exit
            self._worker_thread.wait()
            if self._worker_thread.isRunning():
                self._worker_thread.terminate()
                self._worker_thread.wait()
            self._set_running(False)
            self.progress.set_error("Cancelled by user")

    def _cleanup_thread(self) -> None:
        """Clean up thread references."""
        if self._worker_thread:
            self._worker_thread.deleteLater()
            self._worker_thread = None
        if self._worker:
            self._worker.deleteLater()
            self._worker = None
