# AnimatedProgressBar — Multi-stage progress with label
from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel, QProgressBar
from PySide6.QtCore import Property, Qt

from ..theme import (
    BG_OVERLAY, BORDER, TEXT_PRIMARY, TEXT_SECONDARY,
    ACCENT, DANGER
)


class AnimatedProgressBar(QWidget):
    """Animated progress bar with percentage and message display."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._value = 0.0

        # Layout
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(4)

        # Stage/message label
        self.stage_label = QLabel("Idle")
        self.stage_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10pt;")

        # Percentage label
        self.pct_label = QLabel("0%")
        self.pct_label.setAlignment(Qt.AlignmentFlag.AlignLeft)  # left align
        self.pct_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10pt;")

        # Progress bar - use 0-1000 for smooth animation
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)  # hide default text, we show pct_label
        self.bar.setMinimumHeight(20)   # prevent collapse in layout

        layout.addWidget(self.stage_label)
        layout.addWidget(self.pct_label)
        layout.addWidget(self.bar)

        self.setMinimumHeight(62)  # prevent collapse when visible=False is toggled
        self.setMinimumWidth(200)  # ensure minimum readable width

        self.setStyleSheet(f"""
        QProgressBar {{
            background-color: {BG_OVERLAY};
            border: 1px solid {BORDER};
            border-radius: 6px;
            height: 20px;
        }}
        QProgressBar::chunk {{
            background-color: {ACCENT};
            border-radius: 5px;
            margin: 1px;
        }}
        """)

    def set_progress(self, fraction: float, message: str = "") -> None:
        """Set progress from 0.0 to 1.0 with optional message."""
        # Clamp to 0-1 range
        fraction = max(0.0, min(1.0, fraction))
        self._value = fraction

        # Update bar (0-1000 range)
        self.bar.setValue(int(fraction * 1000))

        # Update percentage text
        pct = int(fraction * 100)
        self.pct_label.setText(f"{pct}%")
        self.pct_label.setStyleSheet(f"color: {ACCENT}; font-size: 10pt; font-weight: 600;")

        # Update message
        if message:
            self.stage_label.setText(message)
            self.stage_label.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 10pt;")
        else:
            self.stage_label.setText("Working...")
            self.stage_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10pt;")

    def reset(self) -> None:
        """Reset to idle state."""
        self._value = 0.0
        self.bar.setValue(0)
        self.pct_label.setText("0%")
        self.pct_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10pt;")
        self.stage_label.setText("Idle")
        self.stage_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10pt;")

    def set_error(self, message: str) -> None:
        """Show error state with red text."""
        self.stage_label.setText(message)
        self.stage_label.setStyleSheet(f"color: {DANGER}; font-size: 10pt; font-weight: 600;")
        self.pct_label.setText("ERROR")
        self.pct_label.setStyleSheet(f"color: {DANGER}; font-size: 10pt; font-weight: 600;")