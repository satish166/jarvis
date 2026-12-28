"""Color tokens, typography, and Qt stylesheets for the JARVIS HUD."""

from __future__ import annotations

from dataclasses import dataclass

DISPLAY_FONT_FAMILY = "Noto Sans Display, Ubuntu Sans, Noto Sans, Noto Sans Devanagari, sans-serif"
BODY_FONT_FAMILY = "Noto Sans, Ubuntu Sans, Noto Sans Devanagari, DejaVu Sans, sans-serif"
MONO_FONT_FAMILY = "Cascadia Code, Ubuntu Mono, DejaVu Sans Mono, monospace"


@dataclass(frozen=True)
class HudPalette:
    """Color palette for a HUD accent preset."""

    name: str
    bg_deep: str
    bg_mid: str
    bg_panel: str
    bg_panel_alt: str
    accent_primary: str
    accent_secondary: str
    accent_soft: str
    border_subtle: str
    border_bright: str
    glow_rgba: str
    status_ok: str
    status_warn: str
    status_crit: str
    text_primary: str
    text_secondary: str
    text_muted: str


PALETTES: dict[str, HudPalette] = {
    "cyan": HudPalette(
        name="cyan",
        bg_deep="#030812",
        bg_mid="#071528",
        bg_panel="rgba(7, 20, 38, 195)",
        bg_panel_alt="rgba(9, 27, 50, 215)",
        accent_primary="#00E5FF",
        accent_secondary="#1E90FF",
        accent_soft="rgba(0, 229, 255, 36)",
        border_subtle="rgba(0, 229, 255, 62)",
        border_bright="#00E5FF",
        glow_rgba="rgba(0, 229, 255, 110)",
        status_ok="#00F5A0",
        status_warn="#FFB020",
        status_crit="#FF4D6D",
        text_primary="#EAF8FF",
        text_secondary="#8EB8D4",
        text_muted="#4F7796",
    ),
    "electric_blue": HudPalette(
        name="electric_blue",
        bg_deep="#030714",
        bg_mid="#08142F",
        bg_panel="rgba(8, 19, 44, 195)",
        bg_panel_alt="rgba(12, 27, 60, 215)",
        accent_primary="#38B6FF",
        accent_secondary="#0066FF",
        accent_soft="rgba(56, 182, 255, 38)",
        border_subtle="rgba(56, 182, 255, 65)",
        border_bright="#38B6FF",
        glow_rgba="rgba(56, 182, 255, 115)",
        status_ok="#00F5A0",
        status_warn="#FFB020",
        status_crit="#FF4D6D",
        text_primary="#ECF5FF",
        text_secondary="#8FB3DB",
        text_muted="#4E6F96",
    ),
    "emerald": HudPalette(
        name="emerald",
        bg_deep="#030D10",
        bg_mid="#062026",
        bg_panel="rgba(6, 26, 32, 195)",
        bg_panel_alt="rgba(9, 34, 42, 215)",
        accent_primary="#00F5B8",
        accent_secondary="#00B8D9",
        accent_soft="rgba(0, 245, 184, 34)",
        border_subtle="rgba(0, 245, 184, 60)",
        border_bright="#00F5B8",
        glow_rgba="rgba(0, 245, 184, 105)",
        status_ok="#00F5A0",
        status_warn="#FFB020",
        status_crit="#FF4D6D",
        text_primary="#E9FFF9",
        text_secondary="#87C9BA",
        text_muted="#4B8076",
    ),
    "combat_red": HudPalette(
        name="combat_red",
        bg_deep="#110306",
        bg_mid="#28070E",
        bg_panel="rgba(34, 7, 13, 200)",
        bg_panel_alt="rgba(48, 10, 18, 220)",
        accent_primary="#FF2A4D",
        accent_secondary="#FF6B00",
        accent_soft="rgba(255, 42, 77, 42)",
        border_subtle="rgba(255, 42, 77, 78)",
        border_bright="#FF2A4D",
        glow_rgba="rgba(255, 42, 77, 130)",
        status_ok="#00F5A0",
        status_warn="#FFB020",
        status_crit="#FF2A4D",
        text_primary="#FFECEF",
        text_secondary="#E094A2",
        text_muted="#8A4B57",
    ),
}


def hex_rgba(hex_color: str, alpha: int) -> str:
    """Convert `#RRGGBB` hex color and 0..255 alpha into Qt QSS `rgba(...)`."""
    cleaned = hex_color.lstrip("#")
    r, g, b = int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16)
    return f"rgba({r}, {g}, {b}, {alpha})"


_hex_rgba = hex_rgba


def get_palette(accent_name: str) -> HudPalette:
    """Return the selected HUD palette with cyan fallback."""
    return PALETTES.get(accent_name, PALETTES["cyan"])


def build_stylesheet(palette: HudPalette) -> str:
    """Generate the global PySide6 Qt StyleSheet for the JARVIS HUD."""
    a20 = _hex_rgba(palette.accent_primary, 20)
    a28 = _hex_rgba(palette.accent_primary, 28)
    a36 = _hex_rgba(palette.accent_primary, 36)
    a48 = _hex_rgba(palette.accent_primary, 48)
    a68 = _hex_rgba(palette.accent_primary, 68)
    a95 = _hex_rgba(palette.accent_primary, 95)
    return f"""
    QMainWindow, QDialog {{
        background-color: {palette.bg_deep};
        color: {palette.text_primary};
        font-family: {BODY_FONT_FAMILY};
        font-size: 13px;
    }}

    QWidget {{
        color: {palette.text_primary};
        font-family: {BODY_FONT_FAMILY};
    }}

    QLabel {{
        background: transparent;
        border: none;
    }}

    QLabel#HudSectionTitle {{
        color: {palette.accent_primary};
        font-family: {DISPLAY_FONT_FAMILY};
        font-size: 11px;
        font-weight: 700;
        letter-spacing: 2px;
    }}

    QLabel#HudMono {{
        font-family: {MONO_FONT_FAMILY};
        color: {palette.text_primary};
    }}

    QLabel#HudMuted {{
        color: {palette.text_muted};
        font-size: 11px;
    }}

    QLabel#HudSecondary {{
        color: {palette.text_secondary};
        font-size: 12px;
    }}

    QLabel#StatusPill {{
        background-color: {a20};
        border: 1px solid {palette.border_subtle};
        border-radius: 11px;
        padding: 3px 10px;
        font-family: {MONO_FONT_FAMILY};
        font-size: 11px;
        font-weight: 600;
        color: {palette.accent_primary};
    }}

    QPushButton {{
        background-color: {palette.bg_panel};
        color: {palette.text_primary};
        border: 1px solid {palette.border_subtle};
        border-radius: 8px;
        padding: 6px 12px;
        font-size: 12px;
        font-weight: 600;
    }}

    QPushButton:hover {{
        background-color: {a36};
        border: 1px solid {palette.accent_primary};
        color: #FFFFFF;
    }}

    QPushButton:pressed {{
        background-color: {a68};
    }}

    QPushButton:disabled {{
        background-color: rgba(12, 24, 40, 120);
        color: {palette.text_muted};
        border: 1px solid rgba(79, 119, 150, 50);
    }}

    QPushButton#PrimaryHudButton {{
        background-color: {a36};
        border: 1px solid {palette.accent_primary};
        color: {palette.accent_primary};
        font-family: {DISPLAY_FONT_FAMILY};
        font-weight: 700;
        letter-spacing: 1px;
    }}

    QPushButton#PrimaryHudButton:hover {{
        background-color: {a68};
        color: #FFFFFF;
    }}

    QPushButton#NavTabButton {{
        background-color: transparent;
        border: 1px solid transparent;
        border-radius: 8px;
        padding: 5px 12px;
        color: {palette.text_secondary};
        font-family: {DISPLAY_FONT_FAMILY};
        font-size: 11px;
        font-weight: 700;
        letter-spacing: 1.2px;
    }}

    QPushButton#NavTabButton:hover {{
        background-color: {a20};
        color: {palette.text_primary};
    }}

    QPushButton#NavTabButton:checked {{
        background-color: {a36};
        border: 1px solid {palette.accent_primary};
        color: {palette.accent_primary};
    }}

    QPushButton#StatePill {{
        background-color: {palette.bg_panel};
        border: 1px solid {palette.border_subtle};
        border-radius: 12px;
        padding: 4px 11px;
        color: {palette.text_secondary};
        font-family: {MONO_FONT_FAMILY};
        font-size: 10px;
        font-weight: 700;
        letter-spacing: 1px;
    }}

    QPushButton#StatePill:checked {{
        background-color: {a48};
        border: 1px solid {palette.accent_primary};
        color: {palette.accent_primary};
    }}

    QPushButton#HistoryChip {{
        background-color: {palette.bg_panel};
        border: 1px solid {a48};
        border-radius: 12px;
        padding: 4px 10px;
        color: {palette.text_secondary};
        font-family: {MONO_FONT_FAMILY};
        font-size: 11px;
    }}

    QPushButton#HistoryChip:hover {{
        border-color: {palette.accent_primary};
        color: {palette.text_primary};
        background-color: {a28};
    }}

    QLineEdit {{
        background-color: {palette.bg_panel_alt};
        color: {palette.text_primary};
        border: 1px solid {palette.border_subtle};
        border-radius: 8px;
        padding: 6px 12px;
        min-height: 22px;
        font-size: 13px;
        selection-background-color: {palette.accent_secondary};
    }}

    QLineEdit:focus {{
        border: 1px solid {palette.accent_primary};
        background-color: {palette.bg_panel};
    }}

    QListWidget {{
        background-color: {palette.bg_panel_alt};
        color: {palette.text_primary};
        border: 1px solid {palette.border_subtle};
        border-radius: 8px;
        padding: 6px;
        outline: none;
    }}

    QListWidget::item {{
        padding: 6px 8px;
        border-radius: 5px;
    }}

    QListWidget::item:selected {{
        background-color: {a48};
        color: {palette.accent_primary};
        border: 1px solid {palette.accent_primary};
    }}

    QComboBox, QSpinBox, QDoubleSpinBox {{
        background-color: rgba(7, 20, 38, 220);
        color: {palette.text_primary};
        border: 1px solid {palette.border_subtle};
        border-radius: 7px;
        padding: 5px 10px;
        min-height: 24px;
    }}

    QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{
        border-color: {palette.accent_primary};
    }}

    QComboBox QAbstractItemView {{
        background-color: {palette.bg_mid};
        color: {palette.text_primary};
        border: 1px solid {palette.accent_primary};
        selection-background-color: {a48};
    }}

    QCheckBox {{
        spacing: 8px;
        color: {palette.text_primary};
    }}

    QCheckBox::indicator {{
        width: 16px;
        height: 16px;
        border-radius: 4px;
        border: 1px solid {palette.border_subtle};
        background-color: rgba(5, 16, 32, 220);
    }}

    QCheckBox::indicator:checked {{
        background-color: {palette.accent_primary};
        border-color: {palette.accent_primary};
    }}

    QSlider::groove:horizontal {{
        height: 6px;
        border-radius: 3px;
        background: rgba(18, 44, 74, 200);
    }}

    QSlider::sub-page:horizontal {{
        border-radius: 3px;
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
            stop:0 {palette.accent_secondary}, stop:1 {palette.accent_primary});
    }}

    QSlider::handle:horizontal {{
        width: 14px;
        height: 14px;
        margin: -4px 0;
        border-radius: 7px;
        background: {palette.accent_primary};
        border: 2px solid #FFFFFF;
    }}

    QScrollArea, QScrollArea > QWidget, QScrollArea > QWidget > QWidget {{
        background: transparent;
        border: none;
    }}

    QScrollBar:vertical {{
        background: rgba(4, 12, 24, 120);
        width: 6px;
        margin: 2px;
        border-radius: 3px;
    }}

    QScrollBar::handle:vertical {{
        background: rgba(0, 229, 255, 95);
        min-height: 24px;
        border-radius: 3px;
    }}

    QScrollBar::handle:vertical:hover {{
        background: {palette.accent_primary};
    }}

    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        height: 0px;
        background: none;
    }}

    QScrollBar:horizontal {{
        height: 6px;
        background: rgba(4, 12, 24, 120);
        border-radius: 3px;
    }}

    QScrollBar::handle:horizontal {{
        background: rgba(0, 229, 255, 95);
        border-radius: 3px;
    }}

    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
        width: 0px;
    }}

    QToolTip {{
        background-color: #061528;
        color: {palette.text_primary};
        border: 1px solid {palette.accent_primary};
        padding: 5px 8px;
        border-radius: 6px;
        font-size: 11px;
    }}
    """
