"""Animated holographic J.A.R.V.I.S. Liquid Plasma Iris & Orbital Arc Core widget."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QFont,
    QFontMetricsF,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

from core.event_manager import AssistantState
from ui.styles.theme import DISPLAY_FONT_FAMILY, MONO_FONT_FAMILY, HudPalette, get_palette


def _build_iris_nodes(count: int) -> list[tuple[float, float, float]]:
    """Distribute subtle constellation nodes along outer iris shell via golden angle."""
    nodes: list[tuple[float, float, float]] = []
    golden_angle = math.pi * (3.0 - math.sqrt(5.0))
    for i in range(count):
        y = 1.0 - (i / float(max(1, count - 1))) * 2.0
        radius = math.sqrt(max(0.0, 1.0 - y * y))
        theta = golden_angle * i
        x = math.cos(theta) * radius
        z = math.sin(theta) * radius
        # Bias outward toward iris rim so center wordmark stays razor-clean
        radial_bias = 0.68 + 0.32 * (i % 3) / 2.0
        nodes.append((x * radial_bias, y * radial_bias, z * radial_bias))
    return nodes


class AICoreWidget(QWidget):
    """Iron Man / Stark glassmorphic AI Core with sleek tapered plasma arcs & sonar ripples."""

    def __init__(self, palette: HudPalette | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._palette = palette or get_palette("cyan")
        self._state = AssistantState.IDLE
        self._animations_enabled = True
        self._phase = 0.0
        self._pulse = 0.0
        self._nodes = _build_iris_nodes(32)
        self._left_label = "GEMINI • READY"
        self._right_label = "STANDBY"
        self._turns = 0
        self._backdrop_cache: QPixmap | None = None
        self._backdrop_key: tuple[int, int, str, str, str] | None = None
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(235)

    def set_hud_telemetry(self, left_label: str, right_label: str, turns: int) -> None:
        self._left_label = left_label.upper()
        self._right_label = right_label.upper()
        self._turns = max(0, int(turns))
        self.update()

    def set_palette(self, palette: HudPalette) -> None:
        self._palette = palette
        self._backdrop_cache = None
        self.update()

    def set_state(self, state: AssistantState) -> None:
        if state != self._state:
            self._state = state
            self._backdrop_cache = None
            self.update()

    def state(self) -> AssistantState:
        return self._state

    def set_animations_enabled(self, enabled: bool) -> None:
        self._animations_enabled = enabled
        self.update()

    def tick(self, dt: float) -> None:
        if not self._animations_enabled:
            return
        speed_map = {
            AssistantState.IDLE: 0.72,
            AssistantState.LISTENING: 1.55,
            AssistantState.THINKING: 2.35,
            AssistantState.SPEAKING: 1.95,
            AssistantState.PAUSED: 0.25,
            AssistantState.MUTED: 0.20,
        }
        speed = speed_map.get(self._state, 0.8)
        self._phase = (self._phase + dt * speed) % (math.tau * 24.0)
        self._pulse = (self._pulse + dt * (2.8 if self._state == AssistantState.SPEAKING else 1.5)) % math.tau
        self.update()

    def _state_colors(self) -> tuple[QColor, QColor]:
        """Resolve plasma arc primary/secondary hues (Combat Crimson overrides core even in subtle states)."""
        is_combat = self._palette.name == "combat_red"
        if is_combat:
            if self._state in (AssistantState.PAUSED, AssistantState.MUTED):
                return QColor("#B91C1C"), QColor("#7F1D1D")
            return QColor(self._palette.accent_primary), QColor(self._palette.accent_secondary)

        if self._state == AssistantState.LISTENING:
            return QColor("#38F8D4"), QColor(self._palette.accent_primary)
        if self._state == AssistantState.THINKING:
            return QColor("#A855F7"), QColor("#38BDF8")
        if self._state == AssistantState.SPEAKING:
            return QColor(self._palette.accent_primary), QColor("#60A5FA")
        if self._state == AssistantState.PAUSED:
            return QColor("#F59E0B"), QColor("#92400E")
        if self._state == AssistantState.MUTED:
            return QColor("#F43F5E"), QColor("#881337")
        return QColor(self._palette.accent_primary), QColor(self._palette.accent_secondary)

    def _ensure_backdrop(self, w: int, h: int, primary: QColor, secondary: QColor) -> QPixmap:
        key = (w, h, self._palette.name, primary.name(), secondary.name())
        if self._backdrop_cache is not None and self._backdrop_key == key:
            return self._backdrop_cache

        pix = QPixmap(w, h)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        cx = w * 0.5
        cy = h * 0.5
        outer_r = min(w, h) * 0.48

        # Soft atmospheric plasma halo around orb (no harsh circle border)
        glow = QRadialGradient(cx, cy, outer_r * 1.15)
        c0 = QColor(primary)
        c0.setAlpha(58 if self._state in (AssistantState.LISTENING, AssistantState.SPEAKING, AssistantState.THINKING) else 38)
        c1 = QColor(secondary)
        c1.setAlpha(20)
        c2 = QColor(0, 0, 0, 0)
        glow.setColorAt(0.0, c0)
        glow.setColorAt(0.45, c1)
        glow.setColorAt(1.0, c2)
        p.setBrush(glow)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx, cy), outer_r * 1.15, outer_r * 1.15)

        # Ultra-clean precision orbital hairline + minimal 12-tick bezel
        hair = QColor(primary)
        hair.setAlpha(38)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(hair, 0.9))
        p.drawEllipse(QPointF(cx, cy), outer_r * 0.94, outer_r * 0.94)

        inner_hair = QColor(secondary)
        inner_hair.setAlpha(32)
        p.setPen(QPen(inner_hair, 0.8))
        p.drawEllipse(QPointF(cx, cy), outer_r * 0.62, outer_r * 0.62)

        tick_major = QColor(primary)
        tick_major.setAlpha(90)
        tick_minor = QColor(primary)
        tick_minor.setAlpha(32)
        for i in range(48):
            ang = i * (math.tau / 48.0)
            is_cardinal = i % 12 == 0
            is_major = i % 4 == 0
            r1 = outer_r * (0.94 if is_major else 0.955)
            r2 = outer_r * (1.005 if is_cardinal else (0.985 if is_major else 0.972))
            p.setPen(QPen(tick_major if is_major else tick_minor, 1.4 if is_cardinal else 0.8))
            p.drawLine(
                QPointF(cx + math.cos(ang) * r1, cy + math.sin(ang) * r1),
                QPointF(cx + math.cos(ang) * r2, cy + math.sin(ang) * r2),
            )

        p.end()
        self._backdrop_cache = pix
        self._backdrop_key = key
        return pix

    def _draw_tapered_arc(
        self,
        painter: QPainter,
        cx: float,
        cy: float,
        radius: float,
        start_deg: float,
        span_deg: float,
        width: float,
        head_color: QColor,
        tail_color: QColor,
        clockwise: bool = True,
    ) -> None:
        """Draw a luminous glassmorphic plasma arc with glowing comet head."""
        rect = QRectF(cx - radius, cy - radius, radius * 2.0, radius * 2.0)

        # Soft outer bloom behind arc
        bloom_c = QColor(head_color)
        bloom_c.setAlpha(46)
        painter.setPen(QPen(bloom_c, width + 5.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawArc(rect, int(start_deg * 16), int(span_deg * 16))

        # Conical gradient along arc length from bright head -> translucent tail
        head_angle = start_deg + span_deg if not clockwise else start_deg
        grad = QConicalGradient(QPointF(cx, cy), head_angle)
        c_head = QColor(head_color)
        c_head.setAlpha(240)
        c_mid = QColor(tail_color)
        c_mid.setAlpha(155)
        c_tail = QColor(tail_color)
        c_tail.setAlpha(18)
        if clockwise:
            grad.setColorAt(0.0, c_head)
            grad.setColorAt(0.22, c_mid)
            grad.setColorAt(0.65, c_tail)
            grad.setColorAt(1.0, c_head)
        else:
            grad.setColorAt(0.0, c_head)
            grad.setColorAt(0.35, c_tail)
            grad.setColorAt(0.78, c_mid)
            grad.setColorAt(1.0, c_head)

        painter.setPen(QPen(QBrush(grad), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawArc(rect, int(start_deg * 16), int(span_deg * 16))

        # Bright specular plasma node at leading tip
        tip_deg = start_deg if clockwise else (start_deg + span_deg)
        tip_rad = math.radians(-tip_deg)
        tx = cx + math.cos(tip_rad) * radius
        ty = cy + math.sin(tip_rad) * radius
        tip_glow = QRadialGradient(tx, ty, width * 2.2)
        white_core = QColor(245, 252, 255, 235)
        halo_c = QColor(head_color)
        halo_c.setAlpha(0)
        tip_glow.setColorAt(0.0, white_core)
        tip_glow.setColorAt(0.45, c_head)
        tip_glow.setColorAt(1.0, halo_c)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(tip_glow)
        painter.drawEllipse(QPointF(tx, ty), width * 2.2, width * 2.2)

    def paintEvent(self, event) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        w = float(self.width())
        h = float(self.height())
        cx = w * 0.5
        cy = h * 0.5
        outer_r = min(w, h) * 0.45
        if outer_r < 32:
            return

        primary, secondary = self._state_colors()
        breath = 0.5 + 0.5 * math.sin(self._pulse)
        if self._state == AssistantState.SPEAKING:
            breath_scale = 1.0 + 0.042 * math.sin(self._pulse * 2.2)
        elif self._state == AssistantState.LISTENING:
            breath_scale = 1.0 + 0.032 * math.sin(self._pulse * 1.5)
        elif self._state == AssistantState.THINKING:
            breath_scale = 1.0 + 0.020 * math.sin(self._pulse * 2.5)
        else:
            breath_scale = 1.0 + 0.015 * math.sin(self._pulse)

        # 1. Atmospheric plasma backdrop + crisp bezel
        backdrop = self._ensure_backdrop(int(w), int(h), primary, secondary)
        painter.drawPixmap(0, 0, backdrop)

        # 2. Outward sonar pulse ripples during active voice/thinking states
        if self._state in (AssistantState.LISTENING, AssistantState.SPEAKING, AssistantState.THINKING):
            ripple_count = 2
            for idx in range(ripple_count):
                prog = ((self._phase * 0.36) + idx * (1.0 / ripple_count)) % 1.0
                rr = outer_r * (0.60 + prog * 0.44)
                alpha = int((1.0 - prog) * (120 if self._state == AssistantState.SPEAKING else 95))
                rc = QColor(primary if idx % 2 == 0 else secondary)
                rc.setAlpha(max(0, alpha))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(rc, 1.35))
                painter.drawEllipse(QPointF(cx, cy), rr, rr)

        # 3. Thin rotating dashed telemetry guide ring
        painter.save()
        painter.translate(cx, cy)
        painter.rotate(math.degrees(self._phase * 0.28))
        dash_c = QColor(secondary)
        dash_c.setAlpha(72)
        painter.setPen(QPen(dash_c, 1.0, Qt.PenStyle.DashLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        dash_r = outer_r * 0.87
        painter.drawEllipse(QPointF(0.0, 0.0), dash_r, dash_r)
        painter.restore()

        # 4. Three Sleek Tapered Orbiting Plasma Arcs (Stark Liquid Iris)
        deg1 = (self._phase * 48.0) % 360.0
        deg2 = (-self._phase * 64.0 + 135.0) % 360.0
        deg3 = (self._phase * 92.0 + 240.0) % 360.0

        self._draw_tapered_arc(
            painter, cx, cy, outer_r * 0.82 * breath_scale,
            start_deg=deg1, span_deg=118.0, width=3.4,
            head_color=primary, tail_color=secondary, clockwise=True,
        )
        self._draw_tapered_arc(
            painter, cx, cy, outer_r * 0.72,
            start_deg=deg2, span_deg=-132.0, width=2.8,
            head_color=secondary, tail_color=primary, clockwise=False,
        )
        self._draw_tapered_arc(
            painter, cx, cy, outer_r * 0.61 * (2.0 - breath_scale),
            start_deg=deg3, span_deg=96.0, width=2.2,
            head_color=primary, tail_color=secondary, clockwise=True,
        )

        # 5. Subtle slow-orbiting constellation particles in the iris halo
        cos_y = math.cos(self._phase * 0.42)
        sin_y = math.sin(self._phase * 0.42)
        cos_x = math.cos(0.32)
        sin_x = math.sin(0.32)
        iris_r = outer_r * 0.50 * breath_scale
        for px, py, pz in self._nodes:
            rx = px * cos_y + pz * sin_y
            rz = -px * sin_y + pz * cos_y
            ry = py * cos_x - rz * sin_x
            fz = py * sin_x + rz * cos_x
            sx = cx + rx * iris_r
            sy = cy + ry * iris_r
            depth = max(0.25, (fz + 1.15) * 0.45)
            dot_c = QColor(primary if fz >= 0 else secondary)
            dot_c.setAlpha(int(40 + 115 * depth))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(dot_c)
            dot_sz = 1.1 + 1.3 * depth
            painter.drawEllipse(QPointF(sx, sy), dot_sz, dot_sz)

        # 6. Frosted 3D Fresnel Obsidian Glass Lens Core
        lens_r = outer_r * 0.47 * breath_scale
        lens_grad = QRadialGradient(cx - lens_r * 0.24, cy - lens_r * 0.28, lens_r * 1.25)
        hi = QColor(primary)
        hi.setAlpha(68 + int(34 * breath))
        mid_dark = QColor(10, 18, 34, 232)
        rim_tint = QColor(secondary)
        rim_tint.setAlpha(75)
        lens_grad.setColorAt(0.0, hi)
        lens_grad.setColorAt(0.45, mid_dark)
        lens_grad.setColorAt(0.90, QColor(6, 11, 22, 245))
        lens_grad.setColorAt(1.0, rim_tint)
        painter.setBrush(lens_grad)
        rim_pen = QColor(primary)
        rim_pen.setAlpha(160)
        painter.setPen(QPen(rim_pen, 1.4))
        painter.drawEllipse(QPointF(cx, cy), lens_r, lens_r)

        # Crisp top glass specular sheen arc
        sheen_rect = QRectF(cx - lens_r * 0.84, cy - lens_r * 0.84, lens_r * 1.68, lens_r * 1.68)
        sheen_grad = QLinearGradient(cx, cy - lens_r, cx, cy)
        sheen_grad.setColorAt(0.0, QColor(255, 255, 255, 85))
        sheen_grad.setColorAt(0.6, QColor(255, 255, 255, 0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QBrush(sheen_grad), 1.4))
        painter.drawArc(sheen_rect, 45 * 16, 90 * 16)

        # 7. Crisp Centered Wordmark ("J A R V I S") & Sleek Status Pill
        font_family = DISPLAY_FONT_FAMILY.split(",")[0].strip()
        title_size = max(12, int(lens_r * 0.27))
        title_font = QFont(font_family, title_size, QFont.Weight.Bold)
        title_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, max(3.5, lens_r * 0.09))
        painter.setFont(title_font)

        # Subtle glowing shadow pass + razor-crisp foreground wordmark
        glow_txt = QColor(primary)
        glow_txt.setAlpha(90)
        painter.setPen(glow_txt)
        painter.drawText(
            QRectF(cx - lens_r, cy - title_size * 1.25 + 1.0, lens_r * 2.0, title_size * 1.7),
            Qt.AlignmentFlag.AlignCenter,
            "JARVIS",
        )
        painter.setPen(QColor("#F4FAFF"))
        painter.drawText(
            QRectF(cx - lens_r, cy - title_size * 1.25, lens_r * 2.0, title_size * 1.7),
            Qt.AlignmentFlag.AlignCenter,
            "JARVIS",
        )

        # Sleek capsule badge inside lower iris showing live state (or COMBAT)
        mono_family = MONO_FONT_FAMILY.split(",")[0].strip()
        badge_font = QFont(mono_family, max(8, int(lens_r * 0.125)), QFont.Weight.DemiBold)
        badge_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.4)
        painter.setFont(badge_font)
        state_text = self._state.value
        if self._palette.name == "combat_red" and self._state == AssistantState.IDLE:
            state_text = "COMBAT ACTIVE"
        fm = QFontMetricsF(badge_font)
        pill_w = max(78.0, fm.horizontalAdvance(state_text) + 22.0)
        pill_h = max(18.0, fm.height() + 6.0)
        pill_rect = QRectF(cx - pill_w * 0.5, cy + lens_r * 0.16, pill_w, pill_h)

        pill_bg = QColor(primary)
        pill_bg.setAlpha(34)
        pill_border = QColor(primary)
        pill_border.setAlpha(155)
        painter.setBrush(pill_bg)
        painter.setPen(QPen(pill_border, 1.0))
        pill_path = QPainterPath()
        pill_path.addRoundedRect(pill_rect, pill_h * 0.5, pill_h * 0.5)
        painter.drawPath(pill_path)

        painter.setPen(QColor(primary))
        painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, state_text)

        # 8. Flanking Subtle Floating Wing Telemetry (stays neutral cyan/slate even when Core is Combat Red)
        if w >= 420:
            wing_font = QFont(mono_family, 8, QFont.Weight.DemiBold)
            painter.setFont(wing_font)
            wing_c = QColor("#8DA9C4")
            wing_c.setAlpha(185)
            wing_accent = QColor("#38BDF8") if self._palette.name == "combat_red" else QColor(primary)
            wing_accent.setAlpha(205)

            left_x = cx - outer_r - 125.0
            if left_x >= 12.0:
                painter.setPen(wing_c)
                painter.drawText(QRectF(12.0, cy - 16.0, cx - outer_r - 28.0, 14.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "NEURAL CORE")
                painter.setPen(wing_accent)
                painter.drawText(QRectF(12.0, cy + 1.0, cx - outer_r - 28.0, 14.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self._left_label[:22])

            right_start = cx + outer_r + 16.0
            right_w = w - right_start - 12.0
            if right_w >= 95.0:
                painter.setPen(wing_c)
                painter.drawText(QRectF(right_start, cy - 16.0, right_w, 14.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"TURNS {self._turns:02d}")
                painter.setPen(wing_accent)
                painter.drawText(QRectF(right_start, cy + 1.0, right_w, 14.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._right_label[:22])
