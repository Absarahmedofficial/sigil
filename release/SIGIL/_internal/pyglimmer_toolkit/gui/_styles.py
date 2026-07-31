"""
Reusable QSS style helpers for PySide6 widgets.
Provides styled components for cards, badges, and status indicators.
"""

from typing import Optional

from .theme import (
    BG_RAISED,
    BORDER,
    TEXT_PRIMARY,
    ACCENT,
    WARNING,
    INFO,
    DANGER,
    R_MD,
    M,
)

# Status color aliases mapping old token names to new theme tokens
STATUS_GREEN = ACCENT
STATUS_YELLOW = WARNING
STATUS_BLUE = INFO
STATUS_RED = DANGER


# Result card with colored left accent border
RESULT_CARD_QSS = f"""
QFrame#result-card {{
    background-color: {BG_RAISED};
    border: 1px solid {BORDER};
    border-left: 3px solid {INFO};
    border-radius: {R_MD}px;
    padding: {M}px;
    margin: 4px;
}}
"""


def STATUS_DOT_QSS(status_color: Optional[str] = None) -> str:
    """
    Returns QSS for a colored status dot indicator.

    Args:
        status_color: Hex color string (e.g., "#22C55E") or None for default green.
                      Accepts named shortcuts: "green", "yellow", "blue", "red"
                      Also accepts raw hex strings.

    Returns:
        QSS string for a small circular status indicator.
    """
    color_map = {
        "green": STATUS_GREEN,
        "yellow": STATUS_YELLOW,
        "blue": STATUS_BLUE,
        "red": STATUS_RED,
        STATUS_GREEN: STATUS_GREEN,
        STATUS_YELLOW: STATUS_YELLOW,
        STATUS_BLUE: STATUS_BLUE,
        STATUS_RED: STATUS_RED,
    }

    if status_color is None:
        color = STATUS_GREEN
    elif isinstance(status_color, str):
        color = color_map.get(status_color.lower(), status_color)
    else:
        color = STATUS_GREEN

    return f"""
    QLabel {{
        background-color: {color};
        border-radius: 4px;
        min-width: 8px;
        max-width: 8px;
        min-height: 8px;
        max-height: 8px;
    }}
    """


def BADGE_QSS(bg_color: str, text_color: str = "#ffffff") -> str:
    """
    Returns QSS for a badge/label style.

    Args:
        bg_color: Background color as hex string (e.g., "#22C55E")
        text_color: Text color as hex string, defaults to white

    Returns:
        QSS string for a styled badge label.
    """
    return f"""
    QLabel {{
        background-color: {bg_color};
        color: {text_color};
        border-radius: 4px;
        padding: 2px 8px;
        font-size: 12pt;
        font-weight: 500;
    }}
    """


# Pre-configured badge styles for common use cases
BADGE_SUCCESS = BADGE_QSS(STATUS_GREEN)
BADGE_WARNING = BADGE_QSS(STATUS_YELLOW, "#0d1117")
BADGE_ERROR = BADGE_QSS(STATUS_RED)
BADGE_INFO = BADGE_QSS(STATUS_BLUE)
BADGE_DEFAULT = BADGE_QSS("#30363d", TEXT_PRIMARY)


# Card variant styles
def RESULT_CARD_WITH_ACCENT(accent_color: str) -> str:
    """
    Returns QSS for a result card with custom accent color.

    Args:
        accent_color: Hex color for the left border accent

    Returns:
        QSS string for styled result card.
    """
    return f"""
    QFrame#result-card {{
        background-color: {BG_RAISED};
        border: 1px solid {BORDER};
        border-left: 3px solid {accent_color};
        border-radius: {R_MD}px;
        padding: {M}px;
        margin: 4px;
    }}
    """


# Status dot shortcuts
class StatusDot:
    """Pre-configured status dot styles."""
    GREEN = STATUS_DOT_QSS(STATUS_GREEN)
    YELLOW = STATUS_DOT_QSS(STATUS_YELLOW)
    RED = STATUS_DOT_QSS(STATUS_RED)
    BLUE = STATUS_DOT_QSS(STATUS_BLUE)

    @staticmethod
    def custom(color: str) -> str:
        """Get a status dot with a custom color."""
        return STATUS_DOT_QSS(color)


# Result card accent variants
class ResultCard:
    """Pre-configured result card styles with different accent colors."""
    DEFAULT = RESULT_CARD_QSS
    SUCCESS = RESULT_CARD_WITH_ACCENT(STATUS_GREEN)
    WARNING = RESULT_CARD_WITH_ACCENT(STATUS_YELLOW)
    ERROR = RESULT_CARD_WITH_ACCENT(STATUS_RED)
    INFO = RESULT_CARD_WITH_ACCENT(STATUS_BLUE)

    @staticmethod
    def custom(accent_color: str) -> str:
        """Get a result card with a custom accent color."""
        return RESULT_CARD_WITH_ACCENT(accent_color)
