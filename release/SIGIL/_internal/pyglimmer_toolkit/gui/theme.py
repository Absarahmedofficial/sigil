"""
SIGIL Dark Theme — Professional developer-tool aesthetic.
Slate palette + green accent, Inter font, 8px spacing grid.
"""
from PySide6.QtGui import QFont, QColor
from PySide6.QtCore import Qt

# ---------------------------------------------------------------------------
# Color tokens (semantic names, not raw hex scattered everywhere)
# ---------------------------------------------------------------------------
BG_ROOT      = "#0B0F19"   # deepest background (window chrome)
BG_BASE      = "#0F172A"   # main canvas (tab pane, scroll area)
BG_RAISED    = "#1E293B"   # cards, panels, group boxes
BG_OVERLAY   = "#273449"   # input fields, dropdowns
BORDER       = "#334155"   # default border
BORDER_FOCUS = "#22C55E"   # focus ring (green accent)
TEXT_PRIMARY = "#F1F5F9"   # headings, body
TEXT_SECONDARY = "#94A3B8" # labels, muted info
TEXT_TERTIARY = "#64748B"  # placeholders, disabled

ACCENT       = "#22C55E"   # primary CTA, progress, success
ACCENT_HOVER = "#16A34A"
ACCENT_SUBTLE = "rgba(34,197,94,0.12)"  # tinted backgrounds

DANGER       = "#EF4444"
DANGER_HOVER = "#DC2626"
WARNING      = "#F59E0B"
INFO         = "#38BDF8"

# ---------------------------------------------------------------------------
# Font stack
# ---------------------------------------------------------------------------
FONT_FAMILY = "Inter, Segoe UI, system-ui, -apple-system, sans-serif"

def _font(size: int, weight: int = 400) -> QFont:
    f = QFont(FONT_FAMILY, size, weight)
    f.setStyleStrategy(QFont.PreferAntialias)
    return f

# Pre-built fonts for common sizes
FONT_TITLE   = _font(18, 600)
FONT_HEADING = _font(13, 600)
FONT_BODY    = _font(10, 400)
FONT_SMALL   = _font(9,  400)
FONT_MONO    = QFont("Cascadia Code, Fira Code, Consolas, monospace", 9)

# ---------------------------------------------------------------------------
# Spacing scale (8px base)
# ---------------------------------------------------------------------------
SP = 4   # micro (gap between icon + label)
S  = 8   # small  (button padding, form row gap)
M  = 12  # medium (section gap)
L  = 16  # large  (page margins)
XL = 24  # xlarge (between major sections)

# ---------------------------------------------------------------------------
# Radius
# ---------------------------------------------------------------------------
R_SM = 4
R_MD = 6
R_LG = 8

# ---------------------------------------------------------------------------
# QSS — applied once to the QApplication
# ---------------------------------------------------------------------------
QSS = f"""
/* ===== Root ===== */
QWidget {{
    background-color: {BG_BASE};
    color: {TEXT_PRIMARY};
    font-family: "{FONT_FAMILY}";
    font-size: 10pt;
    selection-background-color: {ACCENT};
    selection-color: {BG_ROOT};
    outline: none;
}}

QMainWindow {{
    background-color: {BG_ROOT};
}}

/* ===== Cards / Panels ===== */
QFrame#panel {{
    background-color: {BG_RAISED};
    border: 1px solid {BORDER};
    border-radius: {R_MD}px;
    padding: {L}px;
}}

QFrame#card {{
    background-color: {BG_RAISED};
    border: 1px solid {BORDER};
    border-radius: {R_LG}px;
    padding: {L}px;
}}

/* ===== Inputs ===== */
QLineEdit, QTextEdit, QPlainTextEdit {{
    background-color: {BG_OVERLAY};
    border: 1px solid {BORDER};
    border-radius: {R_MD}px;
    padding: {S}px {M}px;
    color: {TEXT_PRIMARY};
    font-family: "{FONT_FAMILY}";
    font-size: 10pt;
    min-height: 20px;
}}

QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus {{
    border: 1.5px solid {BORDER_FOCUS};
}}

QLineEdit:disabled, QTextEdit:disabled {{
    background-color: {BG_RAISED};
    color: {TEXT_TERTIARY};
}}

/* ===== Buttons ===== */
QPushButton {{
    background-color: {BG_OVERLAY};
    border: 1px solid {BORDER};
    border-radius: {R_MD}px;
    padding: {S}px {M}px;
    color: {TEXT_PRIMARY};
    font-family: "{FONT_FAMILY}";
    font-size: 10pt;
    font-weight: 500;
    min-height: 36px;
    min-width: 80px;
}}

QPushButton:hover {{
    background-color: {BG_RAISED};
    border-color: {TEXT_TERTIARY};
}}

QPushButton:pressed {{
    background-color: {BG_OVERLAY};
    border-color: {ACCENT};
}}

QPushButton:disabled {{
    background-color: {BG_RAISED};
    color: {TEXT_TERTIARY};
    border-color: transparent;
}}

/* Primary button (green accent) */
QPushButton#primary {{
    background-color: {ACCENT};
    border-color: {ACCENT};
    color: {BG_ROOT};
    font-weight: 600;
}}

QPushButton#primary:hover {{
    background-color: {ACCENT_HOVER};
    border-color: {ACCENT_HOVER};
}}

QPushButton#primary:pressed {{
    background-color: {ACCENT};
}}

QPushButton#primary:disabled {{
    background-color: {BG_RAISED};
    color: {TEXT_TERTIARY};
    border-color: transparent;
}}

/* Danger button */
QPushButton#danger {{
    background-color: transparent;
    border-color: {DANGER};
    color: {DANGER};
}}

QPushButton#danger:hover {{
    background-color: rgba(239,68,68,0.12);
}}

/* Ghost / text button */
QPushButton#ghost {{
    background-color: transparent;
    border-color: transparent;
    color: {TEXT_SECONDARY};
}}

QPushButton#ghost:hover {{
    background-color: {BG_OVERLAY};
    color: {TEXT_PRIMARY};
}}

/* ===== Tabs ===== */
QTabWidget::pane {{
    border: 1px solid {BORDER};
    border-radius: {R_MD}px;
    background-color: {BG_BASE};
    padding: {L}px;
}}

QTabBar::tab {{
    background-color: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    padding: {S}px {L}px;
    margin-right: {S}px;
    color: {TEXT_SECONDARY};
    font-weight: 500;
    font-size: 10pt;
    min-width: 80px;
}}

QTabBar::tab:hover {{
    color: {TEXT_PRIMARY};
    background-color: {BG_RAISED};
    border-radius: {R_MD}px {R_MD}px 0 0;
}}

QTabBar::tab:selected {{
    color: {ACCENT};
    border-bottom: 2px solid {ACCENT};
    background-color: {BG_RAISED};
    border-radius: {R_MD}px {R_MD}px 0 0;
}}

/* ===== ComboBox ===== */
QComboBox {{
    background-color: {BG_OVERLAY};
    border: 1px solid {BORDER};
    border-radius: {R_MD}px;
    padding: {S}px {M}px;
    color: {TEXT_PRIMARY};
    min-height: 36px;
}}

QComboBox:hover {{
    border-color: {TEXT_TERTIARY};
}}

QComboBox:focus {{
    border: 1.5px solid {BORDER_FOCUS};
}}

QComboBox::drop-down {{
    border: none;
    width: 28px;
}}

QComboBox::down-arrow {{
    image: none;
    border-left: 5px solid transparent;
    border-right: 5px solid transparent;
    border-top: 5px solid {TEXT_SECONDARY};
    margin-right: 8px;
}}

QComboBox QAbstractItemView {{
    background-color: {BG_RAISED};
    border: 1px solid {BORDER};
    border-radius: {R_MD}px;
    selection-background-color: {ACCENT};
    selection-color: {BG_ROOT};
    padding: 4px;
}}

/* ===== ScrollBar ===== */
QScrollBar:vertical {{
    background-color: transparent;
    width: 10px;
    border-radius: 5px;
    margin: 4px 0;
}}

QScrollBar::handle:vertical {{
    background-color: {BORDER};
    border-radius: 5px;
    min-height: 40px;
}}

QScrollBar::handle:vertical:hover {{
    background-color: {TEXT_TERTIARY};
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}

QScrollBar:horizontal {{
    background-color: transparent;
    height: 10px;
    border-radius: 5px;
    margin: 0 4px;
}}

QScrollBar::handle:horizontal {{
    background-color: {BORDER};
    border-radius: 5px;
    min-width: 40px;
}}

QScrollBar::handle:horizontal:hover {{
    background-color: {TEXT_TERTIARY};
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0;
}}

/* ===== Progress Bar ===== */
QProgressBar {{
    background-color: {BG_OVERLAY};
    border: 1px solid {BORDER};
    border-radius: {R_SM}px;
    height: 8px;
    text-align: center;
    color: {TEXT_PRIMARY};
    font-size: 9pt;
}}

QProgressBar::chunk {{
    background-color: {ACCENT};
    border-radius: {R_SM}px;
}}

/* ===== Labels ===== */
QLabel {{
    color: {TEXT_PRIMARY};
    background: transparent;
}}

QLabel#muted {{
    color: {TEXT_SECONDARY};
}}

QLabel#title {{
    font-size: 18pt;
    font-weight: 600;
    color: {TEXT_PRIMARY};
}}

QLabel#heading {{
    font-size: 13pt;
    font-weight: 600;
    color: {TEXT_PRIMARY};
}}

QLabel#subtitle {{
    font-size: 10pt;
    font-weight: 400;
    color: {TEXT_SECONDARY};
}}

QLabel#accent {{
    color: {ACCENT};
}}

QLabel#success {{
    color: {ACCENT};
}}

QLabel#danger {{
    color: {DANGER};
}}

QLabel#mono {{
    font-family: "{FONT_MONO.family()}";
    font-size: 9pt;
    color: {TEXT_SECONDARY};
}}

/* Status dot */
QLabel.status-dot {{
    background-color: {ACCENT};
    border-radius: 5px;
    min-width: 10px;
    max-width: 10px;
    min-height: 10px;
    max-height: 10px;
}}

QLabel.status-dot.warning {{
    background-color: {WARNING};
}}

QLabel.status-dot.error {{
    background-color: {DANGER};
}}

QLabel.status-dot.info {{
    background-color: {INFO};
}}

/* ===== Menu Bar ===== */
QMenuBar {{
    background-color: {BG_ROOT};
    color: {TEXT_PRIMARY};
    border-bottom: 1px solid {BORDER};
    padding: 4px;
}}

QMenuBar::item {{
    background-color: transparent;
    padding: 6px 12px;
    border-radius: {R_SM}px;
}}

QMenuBar::item:selected {{
    background-color: {BG_OVERLAY};
}}

QMenu {{
    background-color: {BG_RAISED};
    border: 1px solid {BORDER};
    border-radius: {R_MD}px;
    padding: 4px;
}}

QMenu::item {{
    padding: 8px 24px 8px 12px;
    border-radius: {R_SM}px;
}}

QMenu::item:selected {{
    background-color: {BG_OVERLAY};
    color: {ACCENT};
}}

QMenu::separator {{
    height: 1px;
    background-color: {BORDER};
    margin: 4px 8px;
}}

/* ===== Status Bar ===== */
QStatusBar {{
    background-color: {BG_ROOT};
    border-top: 1px solid {BORDER};
    color: {TEXT_TERTIARY};
    padding: 4px {L}px;
    font-size: 9pt;
}}

/* ===== ToolTip ===== */
QToolTip {{
    background-color: {BG_OVERLAY};
    border: 1px solid {BORDER};
    border-radius: {R_SM}px;
    padding: 6px 10px;
    color: {TEXT_PRIMARY};
    font-size: 9pt;
}}

/* ===== CheckBox ===== */
QCheckBox {{
    color: {TEXT_PRIMARY};
    spacing: 10px;
    font-size: 10pt;
}}

QCheckBox::indicator {{
    width: 18px;
    height: 18px;
    border-radius: 4px;
    border: 1.5px solid {BORDER};
    background-color: {BG_OVERLAY};
}}

QCheckBox::indicator:hover {{
    border-color: {ACCENT};
}}

QCheckBox::indicator:checked {{
    background-color: {ACCENT};
    border-color: {ACCENT};
    image: none;
}}

QCheckBox::indicator:checked:hover {{
    background-color: {ACCENT_HOVER};
}}

/* ===== RadioButton ===== */
QRadioButton {{
    color: {TEXT_PRIMARY};
    spacing: 10px;
}}

QRadioButton::indicator {{
    width: 18px;
    height: 18px;
    border-radius: 9px;
    border: 1.5px solid {BORDER};
    background-color: {BG_OVERLAY};
}}

QRadioButton::indicator:checked {{
    background-color: {ACCENT};
    border-color: {ACCENT};
}}

/* ===== GroupBox ===== */
QGroupBox {{
    border: 1px solid {BORDER};
    border-radius: {R_MD}px;
    margin-top: {L}px;
    padding-top: {L}px;
    font-weight: 600;
    font-size: 10pt;
    color: {TEXT_PRIMARY};
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: {L}px;
    padding: 0 {S}px;
    color: {ACCENT};
}}

/* ===== SpinBox ===== */
QSpinBox, QDoubleSpinBox {{
    background-color: {BG_OVERLAY};
    border: 1px solid {BORDER};
    border-radius: {R_MD}px;
    padding: {S}px {M}px;
    color: {TEXT_PRIMARY};
    min-height: 36px;
}}

QSpinBox:focus, QDoubleSpinBox:focus {{
    border: 1.5px solid {BORDER_FOCUS};
}}

/* ===== Slider ===== */
QSlider::groove:horizontal {{
    border: none;
    height: 6px;
    background-color: {BG_OVERLAY};
    border-radius: 3px;
}}

QSlider::handle:horizontal {{
    background-color: {ACCENT};
    width: 16px;
    margin: -5px 0;
    border-radius: 8px;
    border: none;
}}

QSlider::groove:vertical {{
    border: none;
    width: 6px;
    background-color: {BG_OVERLAY};
    border-radius: 3px;
}}

QSlider::handle:vertical {{
    background-color: {ACCENT};
    height: 16px;
    margin: 0 -5px;
    border-radius: 8px;
    border: none;
}}

/* ===== ToolBar ===== */
QToolBar {{
    background-color: {BG_ROOT};
    border-bottom: 1px solid {BORDER};
    spacing: {S}px;
    padding: {S}px;
}}

QToolBar::separator {{
    background-color: {BORDER};
    width: 1px;
    margin: 4px 8px;
}}

/* ===== Dock Widget ===== */
QDockWidget {{
    color: {TEXT_PRIMARY};
    titlebar-close-icon: none;
}}

QDockWidget::titlebar {{
    background-color: {BG_RAISED};
    border-bottom: 1px solid {BORDER};
    padding: {S}px;
}}

/* ===== Header / Section label helper ===== */
QLabel.section-header {{
    font-size: 11pt;
    font-weight: 600;
    color: {TEXT_PRIMARY};
    padding-bottom: 4px;
}}

QLabel.section-sub {{
    font-size: 9pt;
    color: {TEXT_SECONDARY};
}}
"""
