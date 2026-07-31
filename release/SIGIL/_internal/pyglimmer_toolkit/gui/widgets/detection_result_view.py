# DetectionResultView — Professional analysis card for detect results.
from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QLabel,
    QPushButton,
    QFrame,
    QGraphicsDropShadowEffect,
    QFileDialog,
)

from ..theme import (
    BG_RAISED,
    BG_OVERLAY,
    BORDER,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    WARNING,
    ACCENT,
    DANGER,
)

# Protection type definitions
ProtectionKind = Literal[
    "pyarmor",
    "pyinstaller",
    "pyc",
    "py_source",
    "unknown",
]

PROTECTION_CONFIG: dict[str, dict] = {
    "pyarmor": {
        "label": "PyArmor",
        "color": WARNING,          # gold/amber
        "bg_color": "#2d2510",         # dark gold-tinted bg
        "border_color": WARNING,
        "icon": "\U0001F3F0",          # castle emoji as shield proxy
        "confidence": 0.95,
        "description": "PyArmor obfuscation detected",
    },
    "pyinstaller": {
        "label": "PyInstaller",
        "color": ACCENT,          # blue
        "bg_color": "#0d1f33",          # dark blue-tinted bg
        "border_color": ACCENT,
        "icon": "\U0001f6e1",          # shield emoji
        "confidence": 0.90,
        "description": "PyInstaller executable detected",
    },
    "pyc": {
        "label": "Compiled Python",
        "color": ACCENT,         # green
        "bg_color": "#0d2d1f",         # dark green-tinted bg
        "border_color": ACCENT,
        "icon": "\U0001f4dc",          # scroll emoji
        "confidence": 0.85,
        "description": "Compiled .pyc bytecode detected",
    },
    "py_source": {
        "label": "Plain Python",
        "color": TEXT_SECONDARY,           # muted gray
        "bg_color": "#1a1a1a",         # dark gray bg
        "border_color": BORDER,
        "icon": "\U0001f4dd",          # memo emoji
        "confidence": 1.0,
        "description": "Plain Python source (no obfuscation)",
    },
    "unknown": {
        "label": "Unknown",
        "color": DANGER,               # red
        "bg_color": "#2d0d0d",          # dark red-tinted bg
        "border_color": DANGER,
        "icon": "\U0001f50d",          # magnifying glass
        "confidence": 0.0,
        "description": "Could not determine protection type",
    },
}

# Fallback for any unrecognized kind
DEFAULT_CONFIG = PROTECTION_CONFIG["unknown"]


class DetectionResultView(QWidget):
    """Professional analysis card widget for detection results.

    Signals:
        export_requested: Emitted with the result dict when user clicks Export.
    """

    export_requested = Signal(dict)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._result: dict | None = None
        self._setup_ui()
        self._apply_theme()

    def _setup_ui(self) -> None:
        """Build the card layout."""
        self.setMinimumSize(480, 320)

        # Main container
        container = QVBoxLayout(self)
        container.setContentsMargins(0, 0, 0, 0)
        container.setSpacing(0)

        # Card frame
        self.card = QFrame()
        self.card.setObjectName("detection_card")
        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(20, 20, 20, 20)
        card_layout.setSpacing(16)

        # === PROTECTION BADGE SECTION ===
        badge_layout = QHBoxLayout()
        badge_layout.setSpacing(12)

        # Shield icon
        self.badge_icon = QLabel()
        self.badge_icon.setFont(QFont("Segoe UI Emoji", 32))
        self.badge_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge_icon.setFixedSize(56, 56)
        self.badge_icon.setObjectName("badge_icon")

        # Badge text container
        badge_text = QVBoxLayout()
        badge_text.setSpacing(2)

        self.badge_label = QLabel()
        self.badge_label.setObjectName("badge_label")
        badge_text.addWidget(self.badge_label)

        self.badge_description = QLabel()
        self.badge_description.setObjectName("badge_description")
        badge_text.addWidget(self.badge_description)

        badge_layout.addWidget(self.badge_icon)
        badge_layout.addLayout(badge_text)
        badge_layout.addStretch()

        # Confidence indicator
        conf_layout = QVBoxLayout()
        conf_layout.setSpacing(2)
        conf_label = QLabel("Confidence")
        conf_label.setObjectName("conf_label")
        conf_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        conf_layout.addWidget(conf_label)

        self.confidence_bar = ConfidenceBar(self)
        conf_layout.addWidget(self.confidence_bar)

        badge_layout.addLayout(conf_layout)

        card_layout.addLayout(badge_layout)

        # === SEPARATOR ===
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setObjectName("separator")
        card_layout.addWidget(sep)

        # === INFO GRID ===
        self.info_grid = QGridLayout()
        self.info_grid.setSpacing(8)
        self.info_grid.setColumnMinimumWidth(0, 140)
        self.info_grid.setColumnStretch(1, 1)
        card_layout.addLayout(self.info_grid)

        # === ACTION BUTTONS ===
        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addStretch()

        self.copy_btn = QPushButton("Copy")
        self.copy_btn.setFixedWidth(90)
        self.copy_btn.setObjectName("action_btn")
        self.copy_btn.clicked.connect(self._on_copy)

        self.export_btn = QPushButton("Export")
        self.export_btn.setFixedWidth(90)
        self.export_btn.setObjectName("action_btn")
        self.export_btn.clicked.connect(self._on_export)

        actions.addWidget(self.copy_btn)
        actions.addWidget(self.export_btn)

        card_layout.addLayout(actions)

        container.addWidget(self.card)

        # Initially empty
        self._set_empty()

    def _apply_theme(self) -> None:
        """Apply stylesheet theming."""
        self.setStyleSheet("")

        # Apply shadow effect to card
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(20)
        shadow.setColor(QColor(0, 0, 0, 80))
        shadow.setOffset(0, 4)
        self.card.setGraphicsEffect(shadow)

    def _set_empty(self) -> None:
        """Show empty state."""
        self.badge_icon.setText("")
        self.badge_label.setText("No Result")
        self.badge_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 16pt; font-weight: 600;")
        self.badge_description.setText("Run detection to see results")
        self.confidence_bar.set_confidence(0)

        # Clear grid
        while self.info_grid.count():
            item = self.info_grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def set_result(self, result: dict) -> None:
        """Populate the card with detection results.

        Args:
            result: Dict containing detection data with keys like:
                - path: file path
                - size_bytes: file size
                - detected_kind: protection type (e.g., "pyarmor", "pyinstaller")
                - magic_bytes: hex magic bytes
                - raw_output: original CLI output
        """
        self._result = result

        # Determine protection kind
        detected = result.get("detected_kind", "unknown")
        kind: ProtectionKind = detected if detected in PROTECTION_CONFIG else "unknown"
        config = PROTECTION_CONFIG.get(kind, DEFAULT_CONFIG)

        # Update badge
        color = config["color"]
        self.badge_icon.setText(config["icon"])
        self.badge_icon.setStyleSheet(f"""
            QLabel {{
                color: {color};
                background-color: {config["bg_color"]};
                border: 2px solid {config["border_color"]};
                border-radius: 8px;
            }}
        """)

        self.badge_label.setText(config["label"])
        self.badge_label.setStyleSheet(f"color: {color}; font-size: 16pt; font-weight: 700;")
        self.badge_description.setText(config["description"])

        # Update confidence bar
        self.confidence_bar.set_confidence(config["confidence"])

        # Update card border to match protection type
        self.card.setStyleSheet(f"""
            QFrame#detection_card {{
                background-color: {BG_RAISED};
                border: 2px solid {config["border_color"]};
                border-radius: 12px;
            }}

            QLabel {{
                color: {TEXT_PRIMARY};
                background: transparent;
            }}

            QLabel#badge_label {{
                font-size: 16pt;
                font-weight: 700;
            }}

            QLabel#badge_description {{
                font-size: 12pt;
                color: {TEXT_SECONDARY};
            }}

            QLabel#conf_label {{
                font-size: 10pt;
                color: {TEXT_SECONDARY};
            }}

            QLabel#info_field {{
                font-size: 10pt;
                color: {TEXT_SECONDARY};
                font-weight: 500;
            }}

            QLabel#info_value {{
                font-size: 10pt;
                color: {TEXT_PRIMARY};
            }}

            QFrame#separator {{
                background-color: {BORDER};
                border: none;
                max-height: 1px;
            }}

            QPushButton#action_btn {{
                background-color: {BG_OVERLAY};
                border: 1px solid {BORDER};
                border-radius: 6px;
                padding: 8px 16px;
                color: {TEXT_PRIMARY};
                font-weight: 500;
            }}

            QPushButton#action_btn:hover {{
                background-color: {BG_RAISED};
                border-color: {config["border_color"]};
            }}
        """)

        # Build info grid
        self._populate_info_grid(result, kind, config)

    def _populate_info_grid(
        self, result: dict, kind: ProtectionKind, config: dict
    ) -> None:
        """Populate the info grid with detection details."""
        # Clear existing
        while self.info_grid.count():
            item = self.info_grid.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        # Define fields to display
        fields: list[tuple[str, str]] = []

        # Path
        path = result.get("path", "")
        if path:
            path_short = Path(path).name  # Just filename for display
            fields.append(("File", path_short))

        # Full path as tooltip
        if len(path) > 40:
            full_path_tip = path
        else:
            full_path_tip = ""

        # Size
        size_bytes = result.get("size_bytes", -1)
        if size_bytes >= 0:
            size_str = self._format_size(size_bytes)
            fields.append(("Size", size_str))

        # Magic bytes
        magic = result.get("magic_bytes", "")
        if magic:
            fields.append(("Magic Bytes", magic))

        # Kind
        fields.append(("Detected As", config["label"]))

        # Add kind-specific fields
        if kind == "pyc":
            # Could add python version hint here
            pass
        elif kind == "pyinstaller":
            offset = result.get("pyinstaller_cookie_offset", "")
            if offset:
                fields.append(("Cookie Offset", offset))

        # Add raw output preview if present
        raw = result.get("raw_output", "")
        if raw and len(raw) > 100:
            preview = raw[:100].replace("\n", " ") + "..."
            fields.append(("Raw Output", preview))

        # Populate grid
        for row, (field_label, field_value) in enumerate(fields):
            field_lbl = QLabel(field_label)
            field_lbl.setObjectName("info_field")

            value_lbl = QLabel(field_value)
            value_lbl.setObjectName("info_value")
            value_lbl.setWordWrap(True)

            if full_path_tip and field_label == "File":
                value_lbl.setToolTip(full_path_tip)

            self.info_grid.addWidget(field_lbl, row, 0, Qt.AlignmentFlag.AlignTop)
            self.info_grid.addWidget(value_lbl, row, 1)

    def _format_size(self, size_bytes: int) -> str:
        """Format bytes as human-readable string."""
        if size_bytes < 1024:
            return f"{size_bytes} B"
        elif size_bytes < 1024 * 1024:
            return f"{size_bytes / 1024:.1f} KB"
        else:
            return f"{size_bytes / (1024 * 1024):.1f} MB"

    def _on_copy(self) -> None:
        """Copy detection result to clipboard."""
        if not self._result:
            return

        # Format as structured text
        lines = ["Detection Result", "=" * 40, ""]

        detected = self._result.get("detected_kind", "unknown")
        config = PROTECTION_CONFIG.get(detected, DEFAULT_CONFIG)
        lines.append(f"Type: {config['label']}")
        lines.append(f"Confidence: {int(config['confidence'] * 100)}%")
        lines.append("")

        if self._result.get("path"):
            lines.append(f"Path: {self._result['path']}")
        if self._result.get("size_bytes", -1) >= 0:
            lines.append(f"Size: {self._format_size(self._result['size_bytes'])}")
        if self._result.get("magic_bytes"):
            lines.append(f"Magic: {self._result['magic_bytes']}")

        lines.append("")
        lines.append(f"Detected: {detected}")

        clipboard = QGuiApplication.clipboard()
        clipboard.setText("\n".join(lines))

    def _on_export(self) -> None:
        """Export detection result to JSON file."""
        if not self._result:
            return

        # Get save location
        suggested = "detection_result.json"
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Detection Result",
            suggested,
            "JSON Files (*.json);;All Files (*)",
        )

        if not path:
            return

        # Prepare export data
        export_data = {
            "type": self._result.get("detected_kind", "unknown"),
            "path": self._result.get("path"),
            "size_bytes": self._result.get("size_bytes"),
            "magic_bytes": self._result.get("magic_bytes"),
            "raw_output": self._result.get("raw_output"),
        }

        # Write JSON
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(export_data, f, indent=2, ensure_ascii=False)
        except Exception as e:
            # Could show error dialog here
            pass

    def clear(self) -> None:
        """Reset the view to empty state."""
        self._result = None
        self._set_empty()


class ConfidenceBar(QWidget):
    """Visual confidence indicator bar."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._confidence: float = 0.0
        self._setup_ui()

    def _setup_ui(self) -> None:
        self.setFixedWidth(100)
        self.setMinimumHeight(8)
        self.setMaximumHeight(8)

    def set_confidence(self, confidence: float) -> None:
        """Set confidence level (0.0 to 1.0)."""
        self._confidence = max(0.0, min(1.0, confidence))
        self.update()

    def paintEvent(self, event) -> None:
        """Paint the confidence bar."""
        from PySide6.QtWidgets import QStyleOptionProgressBar, QStyle
        from PySide6.QtGui import QPainter, QLinearGradient, QGradient

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Background track
        track_rect = self.rect()
        track_rect.setHeight(8)
        track_rect.moveTop((self.height() - 8) // 2)

        # Draw track background
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(BG_OVERLAY))
        painter.drawRoundedRect(track_rect, 4, 4)

        # Draw filled portion
        fill_width = int(track_rect.width() * self._confidence)
        if fill_width > 0:
            fill_rect = track_rect.adjusted(0, 0, -(track_rect.width() - fill_width), 0)

            # Color based on confidence
            if self._confidence >= 0.8:
                color = QColor(ACCENT)
            elif self._confidence >= 0.5:
                color = QColor(WARNING)
            else:
                color = QColor(DANGER)

            # Gradient for visual appeal
            gradient = QLinearGradient(fill_rect.topLeft(), fill_rect.topRight())
            gradient.setColorAt(0, color.lighter(120))
            gradient.setColorAt(1, color)

            painter.setBrush(gradient)
            painter.drawRoundedRect(fill_rect, 4, 4)
