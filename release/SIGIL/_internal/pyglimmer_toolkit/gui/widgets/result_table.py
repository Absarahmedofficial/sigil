# ResultTable — Key/value table for results
from PySide6.QtWidgets import QWidget, QVBoxLayout, QTableWidget, QTableWidgetItem, QPushButton, QApplication
from PySide6.QtGui import QColor, QFont
from PySide6.QtCore import Qt

from ..theme import (
    BG_RAISED, BG_OVERLAY, BORDER, TEXT_PRIMARY, TEXT_SECONDARY,
    ACCENT, WARNING, DANGER
)


class ResultTable(QWidget):
    """Key/value table for displaying detection/stripping results."""

    def __init__(self, parent=None):
        super().__init__(parent)

        # Layout
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 8)
        layout.setSpacing(8)

        # Prevent the whole widget from collapsing when empty
        self.setMinimumHeight(120)
        self.setMinimumWidth(300)  # ensure minimum readable width

        # Table
        self.table = QTableWidget()
        self.table.setColumnCount(2)
        self.table.setHorizontalHeaderLabels(["Field", "Value"])
        self.table.setColumnWidth(0, 200)
        self.table.setColumnWidth(1, 400)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setMinimumHeight(80)   # prevent collapse when empty
        self.table.verticalHeader().setMinimumSectionSize(28)
        self.table.setStyleSheet(f"""
        QTableWidget {{
            background-color: {BG_RAISED};
            border: 1px solid {BORDER};
            border-radius: 6px;
            color: {TEXT_PRIMARY};
            gridline-color: {BORDER};
        }}
        QTableWidget::item {{
            padding: 6px 8px;
        }}
        QTableWidget::item:selected {{
            background-color: {ACCENT};
            color: {TEXT_PRIMARY};
        }}
        QHeaderView::section {{
            background-color: {BG_OVERLAY};
            color: {TEXT_SECONDARY};
            padding: 8px;
            border: none;
            border-bottom: 1px solid {BORDER};
            font-weight: 600;
        }}
        """)

        # Copy button
        self.copy_btn = QPushButton("Copy to Clipboard")
        self.copy_btn.clicked.connect(self._copy_all)
        self.copy_btn.setFixedWidth(140)
        self.copy_btn.setStyleSheet(f"""
        QPushButton {{
            background-color: {BG_RAISED};
            border: 1px solid {BORDER};
            border-radius: 6px;
            padding: 6px 12px;
            color: {TEXT_SECONDARY};
        }}
        QPushButton:hover {{
            background-color: {BG_OVERLAY};
            color: {TEXT_PRIMARY};
            border-color: {TEXT_SECONDARY};
        }}
        """)

        layout.addWidget(self.table)
        layout.addWidget(self.copy_btn, alignment=Qt.AlignmentFlag.AlignLeft)  # left align

    def set_results(self, rows: list[tuple[str, str]]) -> None:
        """Fill table with field/value pairs. Colors OK/FAIL/UNKNOWN based on value."""
        self.table.setRowCount(len(rows))

        for i, (field, value) in enumerate(rows):
            # Field column
            field_item = QTableWidgetItem(field)
            field_item.setFont(QFont("Segoe UI", 9))
            field_item.setForeground(QColor(TEXT_SECONDARY))
            self.table.setItem(i, 0, field_item)

            # Value column
            value_item = QTableWidgetItem(value)
            value_item.setFont(QFont("Segoe UI", 9))

            # Color code based on value
            upper_val = value.upper()
            if "OK" in upper_val or "YES" in upper_val or "FOUND" in upper_val or "ACCENT" in upper_val:
                value_item.setForeground(QColor(ACCENT))
            elif "FAIL" in upper_val or "NO" in upper_val or "ERROR" in upper_val or "NOT FOUND" in upper_val:
                value_item.setForeground(QColor(DANGER))
            elif "UNKNOWN" in upper_val or "MAYBE" in upper_val or "?" in upper_val:
                value_item.setForeground(QColor(WARNING))
            else:
                value_item.setForeground(QColor(TEXT_PRIMARY))

            self.table.setItem(i, 1, value_item)

        # Resize rows to content
        self.table.resizeRowsToContents()

    def _copy_all(self) -> None:
        """Copy all rows to clipboard as 'Field: Value' format."""
        rows_text = []
        for i in range(self.table.rowCount()):
            field = self.table.item(i, 0).text() if self.table.item(i, 0) else ""
            value = self.table.item(i, 1).text() if self.table.item(i, 1) else ""
            rows_text.append(f"{field}: {value}")

        clipboard_text = "\n".join(rows_text)
        QApplication.instance().clipboard().setText(clipboard_text)