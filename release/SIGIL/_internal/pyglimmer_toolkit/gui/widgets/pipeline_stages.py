# PipelineStages Widget — shows 4 pipeline stages with status indicators.
from __future__ import annotations

from enum import Enum
from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QPainter, QColor
from PySide6.QtWidgets import (
    QWidget,
    QHBoxLayout,
    QVBoxLayout,
    QLabel,
    QFrame,
)


class StageStatus(Enum):
    """Pipeline stage status."""
    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"


class SpinnerWidget(QWidget):
    """Animated spinner for running stages."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._angle = 0
        self.setFixedSize(20, 20)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._rotate)
        self._timer.start(50)

    def _rotate(self) -> None:
        self._angle = (self._angle + 30) % 360
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(10, 10)
        painter.rotate(self._angle)

        pen = painter.pen()
        pen.setWidth(2)
        pen.setColor(QColor("#58a6ff"))
        painter.setPen(pen)

        # Draw arc segments
        for i in range(8):
            if i % 2 == 0:
                painter.drawLine(6, 0, 9, 0)
            painter.rotate(45)


class StageIndicator(QFrame):
    """Individual pipeline stage with icon, label, and status."""

    ICONS = {
        StageStatus.PENDING: "—",
        StageStatus.RUNNING: None,  # Uses spinner
        StageStatus.SUCCESS: "✓",
        StageStatus.FAILED: "✗",
    }

    STYLES = {
        StageStatus.PENDING: """
            QFrame {{
                background-color: {bg};
                border: 2px solid {border};
                border-radius: 8px;
                padding: 8px 12px;
                min-width: 100px;
            }}
            QLabel {{
                color: {text};
                font-weight: 500;
            }}
        """,
        StageStatus.RUNNING: """
            QFrame {{
                background-color: {bg};
                border: 2px solid {border};
                border-radius: 8px;
                padding: 8px 12px;
                min-width: 100px;
            }}
            QLabel {{
                color: {text};
                font-weight: 600;
            }}
        """,
        StageStatus.SUCCESS: """
            QFrame {{
                background-color: {bg};
                border: 2px solid {border};
                border-radius: 8px;
                padding: 8px 12px;
                min-width: 100px;
            }}
            QLabel {{
                color: {text};
                font-weight: 600;
            }}
        """,
        StageStatus.FAILED: """
            QFrame {{
                background-color: {bg};
                border: 2px solid {border};
                border-radius: 8px;
                padding: 8px 12px;
                min-width: 100px;
            }}
            QLabel {{
                color: {text};
                font-weight: 600;
            }}
        """,
    }

    def __init__(self, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._name = name
        self._status = StageStatus.PENDING
        self._setup_ui()
        self._apply_style()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(4)
        layout.setAlignment(Qt.AlignCenter)

        # Stage name
        self._name_label = QLabel(self._name)
        self._name_label.setAlignment(Qt.AlignCenter)
        self._name_label.setStyleSheet("font-weight: 600; font-size: 12pt;")
        layout.addWidget(self._name_label)

        # Icon container
        self._icon_container = QVBoxLayout()
        self._icon_container.setAlignment(Qt.AlignCenter)

        self._icon_label = QLabel()
        self._icon_label.setAlignment(Qt.AlignCenter)
        self._icon_label.setFixedSize(24, 24)
        self._spinner = SpinnerWidget()
        self._spinner.setVisible(False)

        self._icon_container.addWidget(self._icon_label)
        self._icon_container.addWidget(self._spinner)
        layout.addLayout(self._icon_container)

        # Status text
        self._status_label = QLabel("Pending")
        self._status_label.setAlignment(Qt.AlignCenter)
        self._status_label.setStyleSheet("font-size: 10pt; color: #7d8590;")
        layout.addWidget(self._status_label)

    def set_status(self, status: StageStatus | str) -> None:
        """Set the stage status."""
        if isinstance(status, str):
            status = StageStatus(status)
        self._status = status
        self._apply_style()

    def _apply_style(self) -> None:
        """Apply styling based on current status."""
        styles = {
            StageStatus.PENDING: {
                "bg": "#161b22",
                "border": "#30363d",
                "text": "#7d8590",
                "icon_color": "#7d8590",
            },
            StageStatus.RUNNING: {
                "bg": "#161b22",
                "border": "#58a6ff",
                "text": "#58a6ff",
                "icon_color": "#58a6ff",
            },
            StageStatus.SUCCESS: {
                "bg": "rgba(63, 185, 80, 0.15)",
                "border": "#3fb950",
                "text": "#3fb950",
                "icon_color": "#3fb950",
            },
            StageStatus.FAILED: {
                "bg": "rgba(248, 81, 73, 0.15)",
                "border": "#f85149",
                "text": "#f85149",
                "icon_color": "#f85149",
            },
        }

        colors = styles[self._status]
        style = self.STYLES[self._status].format(**colors)
        self.setStyleSheet(style)

        # Update icon/spinner visibility
        if self._status == StageStatus.RUNNING:
            self._icon_label.setVisible(False)
            self._spinner.setVisible(True)
            self._status_label.setText("Running...")
            self._status_label.setStyleSheet("font-size: 10pt; color: #58a6ff;")
        else:
            self._icon_label.setVisible(True)
            self._spinner.setVisible(False)
            self._icon_label.setText(self.ICONS[self._status])
            self._icon_label.setStyleSheet(
                f"font-size: 22pt; color: {colors['icon_color']}; font-weight: bold;"
            )

            status_texts = {
                StageStatus.PENDING: "Pending",
                StageStatus.SUCCESS: "Complete",
                StageStatus.FAILED: "Failed",
            }
            self._status_label.setText(status_texts[self._status])
            self._status_label.setStyleSheet(
                f"font-size: 10pt; color: {colors['icon_color']};"
            )


class PipelineStages(QWidget):
    """Widget displaying 4 pipeline stages with flow arrows and status indicators."""

    STAGES = ["EXTRACT", "UNWRAP", "DECOMPILE", "CLEANUP"]

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._stage_widgets: dict[str, StageIndicator] = {}
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 8)
        layout.setSpacing(4)

        # Add connectors CSS
        connector_style = """
            QLabel.connector {
                color: #30363d;
                font-size: 16pt;
                padding: 0 4px;
            }
        """

        for i, stage_name in enumerate(self.STAGES):
            # Create stage indicator
            indicator = StageIndicator(stage_name)
            self._stage_widgets[stage_name] = indicator
            layout.addWidget(indicator)

            # Add arrow connector (except after last stage)
            if i < len(self.STAGES) - 1:
                arrow = QLabel("→")
                arrow.setObjectName("connector")
                arrow.setStyleSheet(connector_style)
                arrow.setAlignment(Qt.AlignCenter)
                layout.addWidget(arrow)

        layout.addStretch()

    def set_stage_status(self, stage: str, status: str) -> None:
        """Set status for a specific stage.

        Args:
            stage: Stage name (EXTRACT, UNWRAP, DECOMPILE, CLEANUP)
            status: One of 'pending', 'running', 'success', 'failed'
        """
        if stage in self._stage_widgets:
            self._stage_widgets[stage].set_status(status)

    def reset_all(self) -> None:
        """Reset all stages to pending."""
        for indicator in self._stage_widgets.values():
            indicator.set_status(StageStatus.PENDING)

    def mark_failed_stage(self, stage_name: str) -> None:
        """Mark a specific stage as failed."""
        self.set_stage_status(stage_name, "failed")

    def complete_all(self) -> None:
        """Mark all stages as success."""
        for stage in self.STAGES:
            self.set_stage_status(stage, "success")
