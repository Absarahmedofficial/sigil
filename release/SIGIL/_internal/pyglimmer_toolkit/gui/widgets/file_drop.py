# FileDropZone — Drag-drop file zone with browse button and recent files
from pathlib import Path
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFileDialog, QComboBox
from PySide6.QtCore import Signal, QSize, Qt
from PySide6.QtGui import QDragEnterEvent, QDropEvent

from ..theme import (
    BG_BASE, BG_RAISED, BG_OVERLAY, BORDER, TEXT_PRIMARY, TEXT_SECONDARY, ACCENT
)
from ..recent_files import RecentFiles


class FileDropZone(QWidget):
    """Drag-and-drop file zone with browse button fallback and recent files."""

    file_selected = Signal(str)  # emits path string

    def __init__(self, label: str = "Drop target file here", parent=None):
        super().__init__(parent)
        self._path: str | None = None
        self._recent = RecentFiles()

        # Accept drops
        self.setAcceptDrops(True)
        self.setMinimumWidth(386)
        self.setMinimumHeight(100)

        # Build UI
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)

        # Icon and label row
        row = QHBoxLayout()
        row.setSpacing(12)

        self.icon_label = QLabel("\U0001f40d")
        self.icon_label.setStyleSheet("font-size: 24px;")
        self.label_widget = QLabel(label)
        self.label_widget.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 12pt;")

        row.addWidget(self.icon_label)
        row.addWidget(self.label_widget)
        row.addStretch()

        # Path display
        self.path_label = QLabel()
        self.path_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10pt;")
        self.path_label.setWordWrap(True)
        self.path_label.setVisible(False)

        # Browse button + Recent dropdown
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.browse_btn = QPushButton("Browse...")
        self.browse_btn.setObjectName("primary")
        self.browse_btn.setFixedWidth(100)
        self.browse_btn.clicked.connect(self._browse)

        self.recent_combo = QComboBox()
        self.recent_combo.setFixedWidth(200)
        self.recent_combo.setStyleSheet(f"""
            QComboBox {{
                background-color: {BG_OVERLAY};
                border: 1px solid {BORDER};
                border-radius: 6px;
                padding: 4px 8px;
                color: {TEXT_SECONDARY};
                font-size: 10pt;
            }}
            QComboBox:hover {{
                border-color: {TEXT_SECONDARY};
            }}
            QComboBox::drop-down {{
                border: none;
                width: 16px;
            }}
            QComboBox QAbstractItemView {{
                background-color: {BG_RAISED};
                border: 1px solid {BORDER};
                color: {TEXT_PRIMARY};
                selection-background-color: {BG_OVERLAY};
            }}
        """)
        self._populate_recent()

        # Clear recent action
        self.recent_combo.model().item(self.recent_combo.count() - 1).setEnabled(False)

        self.recent_combo.currentIndexChanged.connect(self._on_recent_selected)

        btn_row.addWidget(self.browse_btn)
        btn_row.addWidget(QLabel("<span style='color:#7d8590;font-size:9pt'>Recent:</span>"))
        btn_row.addWidget(self.recent_combo)
        btn_row.addStretch()

        layout.addLayout(row)
        layout.addWidget(self.path_label)
        layout.addLayout(btn_row)

        self.setStyleSheet(self._build_stylesheet())

    def _populate_recent(self) -> None:
        """Populate the recent files dropdown."""
        self.recent_combo.blockSignals(True)
        self.recent_combo.clear()
        recent = self._recent.get_all()
        if recent:
            for f in recent:
                self.recent_combo.addItem(Path(f).name, f)
                self.recent_combo.setItemData(self.recent_combo.count() - 1, f, Qt.ItemDataRole.ToolTipRole)
            # Disabled separator line
            self.recent_combo.addItem("──────────────", "")
            self.recent_combo.model().item(self.recent_combo.count() - 1).setEnabled(False)
            self.recent_combo.addItem("Clear Recent", "__clear__")
            self.recent_combo.model().item(self.recent_combo.count() - 1).setEnabled(True)
            self.recent_combo.setVisible(True)
        else:
            self.recent_combo.addItem("(no recent files)")
            self.recent_combo.model().item(0).setEnabled(False)
            self.recent_combo.setVisible(False)
        self.recent_combo.blockSignals(False)

    def _on_recent_selected(self, index: int) -> None:
        """Handle recent file selection."""
        if index < 0:
            return
        data = self.recent_combo.currentData()
        if data == "__clear__":
            self._recent.clear()
            self._populate_recent()
        elif data:
            self.set_path(data)
        # Reset to first item to allow re-selecting same file
        self.recent_combo.setCurrentIndex(0)

    def update_recent_files(self) -> None:
        """Refresh the recent files list from storage."""
        self._populate_recent()

    def _build_stylesheet(self) -> str:
        return f"""
        QWidget {{
            background-color: {BG_RAISED};
            border: 2px dashed {BORDER};
            border-radius: 8px;
        }}
        QWidget[drag-over="true"] {{
            border: 2px dashed {ACCENT};
            background-color: {BG_OVERLAY};
        }}
        QPushButton {{
            background-color: {ACCENT};
            border: 1px solid {ACCENT};
            border-radius: 6px;
            padding: 6px 16px;
            color: {BG_BASE};
            font-weight: 600;
        }}
        QPushButton:hover {{
            background-color: #79b8ff;
            border-color: #79b8ff;
        }}
        """

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self.setProperty("drag-over", True)
            self.setStyleSheet(self._build_stylesheet())

    def dragLeaveEvent(self, event) -> None:
        self.setProperty("drag-over", False)
        self.setStyleSheet(self._build_stylesheet())

    def dropEvent(self, event: QDropEvent) -> None:
        urls = event.mimeData().urls()
        if urls:
            path = urls[0].toLocalFile()
            self.set_path(path)
            event.acceptProposedAction()

        self.setProperty("drag-over", False)
        self.setStyleSheet(self._build_stylesheet())

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Target File",
            "",
            "All Files (*.*)"
        )
        if path:
            self.set_path(path)

    def set_path(self, path: str) -> None:
        """Set the selected file path and emit signal."""
        self._path = path
        self.path_label.setText(path)
        self.path_label.setVisible(True)
        self.path_label.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 10pt;")
        self.file_selected.emit(path)