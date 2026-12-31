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
        bg_deep="#050811",
        bg_mid="#0B1426",
        bg_panel="rgba(13, 21, 38, 178)",
        bg_panel_alt="rgba(18, 29, 52, 205)",
        accent_primary="#22E6FF",
        accent_secondary="#3B82F6",
        accent_soft="rgba(34, 230, 255, 28)",
        border_subtle="rgba(130, 210, 255, 36)",
        border_bright="#22E6FF",
        glow_rgba="rgba(34, 230, 255, 95)",
        status_ok="#10F4A0",
        status_warn="#FFB830",
        status_crit="#FF3B66",
        text_primary="#F1F7FF",
        text_secondary="#97B2CE",
        text_muted="#556F8E",
    ),
    "electric_blue": HudPalette(
        name="electric_blue",
        bg_deep="#050714",
        bg_mid="#0C1734",
        bg_panel="rgba(14, 22, 46, 178)",
        bg_panel_alt="rgba(20, 32, 64, 205)",
        accent_primary="#52B6FF",
        accent_secondary="#2563EB",
        accent_soft="rgba(82, 182, 255, 30)",
        border_subtle="rgba(130, 185, 255, 38)",
        border_bright="#52B6FF",
        glow_rgba="rgba(82, 182, 255, 100)",
        status_ok="#10F4A0",
        status_warn="#FFB830",
        status_crit="#FF3B66",
        text_primary="#F2F6FF",
        text_secondary="#95B0D8",
        text_muted="#546D94",
    ),
    "emerald": HudPalette(
        name="emerald",
        bg_deep="#040D10",
        bg_mid="#092126",
        bg_panel="rgba(10, 28, 34, 178)",
        bg_panel_alt="rgba(15, 38, 46, 205)",
        accent_primary="#14F1B8",
        accent_secondary="#06B6D4",
        accent_soft="rgba(20, 241, 184, 28)",
        border_subtle="rgba(120, 240, 205, 36)",
        border_bright="#14F1B8",
        glow_rgba="rgba(20, 241, 184, 95)",
        status_ok="#10F4A0",
        status_warn="#FFB830",
        status_crit="#FF3B66",
        text_primary="#EEFFF9",
        text_secondary="#8EC7B9",
        text_muted="#4F7D74",
    ),
    "combat_red": HudPalette(
        name="combat_red",
        bg_deep="#0A0408",
        bg_mid="#1F070E",
        bg_panel="rgba(28, 10, 16, 185)",
        bg_panel_alt="rgba(42, 14, 22, 210)",
        accent_primary="#FF2A4D",
        accent_secondary="#FF6B00",
        accent_soft="rgba(255, 42, 77, 36)",
        border_subtle="rgba(255, 70, 95, 55)",
        border_bright="#FF2A4D",
        glow_rgba="rgba(255, 42, 77, 135)",
        status_ok="#10F4A0",
        status_warn="#FFB830",
        status_crit="#FF2A4D",
        text_primary="#FFF0F3",
        text_secondary="#D89AA8",
        text_muted="#8A5260",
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
        color: {palette.text_primary};
        font-family: {DISPLAY_FONT_FAMILY};
        font-size: 10.5px;
        font-weight: 700;
        letter-spacing: 1.8px;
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
        background-color: rgba(18, 28, 48, 165);
        color: {palette.text_primary};
        border: 1px solid {palette.border_subtle};
        border-radius: 10px;
        padding: 6px 12px;
        font-size: 11.5px;
        font-weight: 600;
    }}

    QPushButton:hover {{
        background-color: {a28};
        border: 1px solid {palette.accent_primary};
        color: #FFFFFF;
    }}

    QPushButton:pressed {{
        background-color: {a48};
    }}

    QPushButton:disabled {{
        background-color: rgba(12, 20, 34, 110);
        color: {palette.text_muted};
        border: 1px solid rgba(100, 125, 160, 35);
    }}

    QPushButton#PrimaryHudButton {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
            stop:0 {a48}, stop:1 rgba(59, 130, 246, 70));
        border: 1px solid {palette.accent_primary};
        border-radius: 12px;
        color: #FFFFFF;
        font-family: {DISPLAY_FONT_FAMILY};
        font-weight: 700;
        letter-spacing: 1px;
    }}

    QPushButton#PrimaryHudButton:hover {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
            stop:0 {a95}, stop:1 {a48});
        color: #FFFFFF;
    }}

    QFrame#NavCapsule {{
        background-color: rgba(11, 19, 34, 195);
        border: 1px solid {palette.border_subtle};
        border-radius: 15px;
    }}

    QPushButton#NavTabButton {{
        background-color: transparent;
        border: none;
        border-radius: 11px;
        padding: 5px 14px;
        color: {palette.text_secondary};
        font-family: {DISPLAY_FONT_FAMILY};
        font-size: 11px;
        font-weight: 700;
        letter-spacing: 1.2px;
    }}

    QPushButton#NavTabButton:hover {{
        background-color: {a20};
        color: #FFFFFF;
    }}

    QPushButton#NavTabButton:checked {{
        background-color: {a36};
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
        background-color: rgba(14, 22, 40, 200);
        color: {palette.text_primary};
        border: 1px solid {palette.border_subtle};
        border-radius: 16px;
        padding: 7px 14px;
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

    QFrame#HudTelemetryBox {{
        background-color: rgba(7, 13, 25, 165);
        border: 1px solid {palette.border_subtle};
        border-radius: 10px;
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
