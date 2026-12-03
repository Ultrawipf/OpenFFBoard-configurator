"""Modern annular polar torque visualization widget for TMC4671 anti-cogging.

Reconstructs compensation torque I_q,comp(theta, omega) over a full mechanical
revolution from the firmware harmonic model and renders low-speed vs high-speed
curves with a real-time rotor position marker.
"""

from dataclasses import dataclass
import math
import re
from typing import List, Optional, Tuple

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
    QPolygonF,
)
from PyQt6.QtWidgets import QApplication, QSizePolicy, QWidget


OMEGA_CUTOFF_RPS = 0.6  # Firmware cutoff speed (36 RPM)
_COGGING_TABLE_RE = re.compile(r"^lead_us:(-?\d+),harm:\(([^)]*)\)$")


@dataclass(frozen=True)
class CoggingHarmonic:
    """Single active cogging harmonic from tmc.<axis>.coggingTable."""

    order: int        # Spatial order k (cycles / mechanical revolution)
    amp_x10: int      # Static amplitude * 10 (Iq units)
    phase_mrad: int   # Static phase in milliradians
    speed_delta: int  # Asymptotic amplitude delta at high speed (Iq units)

    @property
    def a0(self) -> float:
        return self.amp_x10 / 10.0

    @property
    def phase_rad(self) -> float:
        return self.phase_mrad / 1000.0

    def dynamic_amplitude(self, omega_rps: float) -> float:
        """Dynamic amplitude A_dyn(k, omega) in raw Iq units."""
        abs_w = abs(omega_rps)
        speed_factor = abs_w / (abs_w + OMEGA_CUTOFF_RPS)
        a0 = self.a0
        val = a0 + self.speed_delta * speed_factor
        return max(0.0, min(3.0 * a0, val))


def parse_cogging_table(raw: str) -> Tuple[int, List[CoggingHarmonic]]:
    """Parse tmc.<axis>.coggingTable response string.

    Format:
        lead_us:<int>,harm:(<order>:<amp_x10>:<phase_mrad>:<speed_delta>,...)

    Returns:
        (lead_us, harmonics_list)

    Raises:
        ValueError: If the payload does not match the protocol format.
    """
    text = raw.strip()
    match = _COGGING_TABLE_RE.match(text)
    if not match:
        raise ValueError(f"Invalid coggingTable format: {raw!r}")

    lead_us = int(match.group(1))
    harm_body = match.group(2).strip()
    if not harm_body:
        return lead_us, []

    harmonics: List[CoggingHarmonic] = []
    for entry in harm_body.split(","):
        entry = entry.strip()
        if not entry:
            continue
        parts = entry.split(":")
        if len(parts) < 4:
            raise ValueError(f"Invalid harmonic tuple: {entry!r}")
        order = int(parts[0])
        amp_x10 = int(parts[1])
        phase_mrad = int(parts[2])
        speed_delta = int(parts[3])
        if order > 0 and amp_x10 > 0:
            harmonics.append(
                CoggingHarmonic(
                    order=order,
                    amp_x10=amp_x10,
                    phase_mrad=phase_mrad,
                    speed_delta=speed_delta,
                )
            )
    return lead_us, harmonics


def eval_cogging_torque_iq(
    theta_rad: float,
    rpm: float,
    harmonics: List[CoggingHarmonic],
    lead_us: int,
    scale: float,
) -> float:
    """Evaluate reconstructed compensation torque I_q,comp(theta, omega) in Iq units."""
    if not harmonics or scale == 0.0:
        return 0.0
    omega_rps = rpm / 60.0
    tau_lead = lead_us * 1e-6
    theta_eff = theta_rad + (2.0 * math.pi * omega_rps * tau_lead)
    total = 0.0
    for h in harmonics:
        a_dyn = h.dynamic_amplitude(omega_rps)
        if a_dyn != 0.0:
            total += a_dyn * math.sin(h.order * theta_eff + h.phase_rad)
    return scale * total


def _nice_scale_max(value: float) -> float:
    """Round an upper torque bound to a clean human-readable tick value."""
    if value <= 1e-9:
        return 1.0
    exp = math.floor(math.log10(value))
    base = 10.0 ** exp
    frac = value / base
    for step in (1.0, 1.2, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0):
        if frac <= step:
            return step * base
    return 10.0 * base


class CoggingPolarWidget(QWidget):
    """Annular polar chart widget displaying reconstructed cogging torque curves."""

    # Radial layout ratios relative to outer plot radius R
    INNER_RATIO = 0.30
    ZERO_RATIO = 0.65
    OUTER_RATIO = 1.00
    HALF_SPAN_RATIO = 0.35  # (OUTER_RATIO - INNER_RATIO) / 2

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(260, 260)
        self.setMouseTracking(True)

        # Model parameters
        self._lead_us: int = 0
        self._harmonics: List[CoggingHarmonic] = []
        self._scale: float = 1.0
        self._unit_factor: float = 100.0 / 0x7FFF  # Default to % until iScale arrives
        self._unit_label: str = "%"

        # Curve configuration
        self._low_rpm: float = 10.0
        self._high_rpm: float = 120.0
        self._show_low: bool = True
        self._show_high: bool = True

        # Precomputed curve samples in display units (A or %)
        self._sample_count: int = 720
        self._low_samples: List[float] = []
        self._high_samples: List[float] = []
        self._plot_max: float = 1.0
        self._low_p2p: float = 0.0
        self._high_p2p: float = 0.0

        # Live telemetry state
        self._current_angle_rad: Optional[float] = None
        self._live_cogging_val: Optional[float] = None
        self._anticogging_enabled: bool = False

        # Hover state
        self._hover_angle_rad: Optional[float] = None

        # Cached static layer (background + grid + curves)
        self._static_cache: Optional[QPixmap] = None
        self._cache_dirty: bool = True
        self._last_center: QPointF = QPointF()
        self._last_radius: float = 100.0

    # --- Public API ---

    def set_model(self, lead_us: int, harmonics: List[CoggingHarmonic]) -> None:
        self._lead_us = lead_us
        self._harmonics = list(harmonics)
        self._recompute_curves()

    def clear_model(self) -> None:
        self._lead_us = 0
        self._harmonics = []
        self._recompute_curves()

    def set_scale(self, scale: float) -> None:
        if abs(scale - self._scale) > 1e-7:
            self._scale = scale
            self._recompute_curves()

    def set_unit_conversion(self, adc_to_amps: float) -> None:
        if adc_to_amps > 0.0:
            new_factor = adc_to_amps
            new_label = "A"
        else:
            new_factor = 100.0 / 0x7FFF
            new_label = "%"
        if new_factor != self._unit_factor or new_label != self._unit_label:
            self._unit_factor = new_factor
            self._unit_label = new_label
            self._recompute_curves()

    def set_speeds(self, low_rpm: float, high_rpm: float) -> None:
        if low_rpm != self._low_rpm or high_rpm != self._high_rpm:
            self._low_rpm = low_rpm
            self._high_rpm = high_rpm
            self._recompute_curves()

    def set_curve_visibility(self, show_low: bool, show_high: bool) -> None:
        if show_low != self._show_low or show_high != self._show_high:
            self._show_low = show_low
            self._show_high = show_high
            self._invalidate_cache()

    def set_current_position(self, angle_rad: Optional[float]) -> None:
        if angle_rad is not None:
            angle_rad = angle_rad % (2.0 * math.pi)
        if angle_rad != self._current_angle_rad:
            self._current_angle_rad = angle_rad
            self.update()

    def set_live_cogging(self, val_display: Optional[float], enabled: bool) -> None:
        if val_display != self._live_cogging_val or enabled != self._anticogging_enabled:
            self._live_cogging_val = val_display
            self._anticogging_enabled = enabled
            self.update()

    def get_metrics(self) -> dict:
        """Return summary statistics for the companion info panel."""
        atten_pct = 0.0
        if self._low_p2p > 1e-9:
            atten_pct = (1.0 - (self._high_p2p / self._low_p2p)) * 100.0
        calc_low = None
        calc_high = None
        if self._current_angle_rad is not None and self._harmonics:
            calc_low = (
                eval_cogging_torque_iq(
                    self._current_angle_rad,
                    self._low_rpm,
                    self._harmonics,
                    self._lead_us,
                    self._scale,
                )
                * self._unit_factor
            )
            calc_high = (
                eval_cogging_torque_iq(
                    self._current_angle_rad,
                    self._high_rpm,
                    self._harmonics,
                    self._lead_us,
                    self._scale,
                )
                * self._unit_factor
            )
        return {
            "lead_us": self._lead_us,
            "harmonic_count": len(self._harmonics),
            "low_p2p": self._low_p2p,
            "high_p2p": self._high_p2p,
            "attenuation_pct": atten_pct,
            "unit": self._unit_label,
            "calc_low": calc_low,
            "calc_high": calc_high,
        }

    # --- Theme helpers ---

    def _is_dark_theme(self) -> bool:
        bg = self.palette().color(QPalette.ColorRole.Window)
        return bg.lightness() < 128

    def _colors(self) -> dict:
        dark = self._is_dark_theme()
        if dark:
            return {
                "card_bg": QColor(20, 23, 29),
                "card_border": QColor(52, 58, 70),
                "ring_fill": QColor(28, 32, 41),
                "hub_bg": QColor(18, 21, 27),
                "hub_border": QColor(64, 72, 88),
                "grid": QColor(255, 255, 255, 26),
                "grid_major": QColor(255, 255, 255, 48),
                "zero_ring": QColor(200, 210, 228, 125),
                "label": QColor(175, 185, 202),
                "label_muted": QColor(135, 145, 165),
                "text_main": QColor(242, 246, 252),
                "low_line": QColor(56, 189, 248),       # Sky cyan-blue
                "low_fill": QColor(56, 189, 248, 42),
                "high_line": QColor(251, 146, 60),      # Warm amber-orange
                "high_fill": QColor(251, 146, 60, 28),
                "needle": QColor(248, 250, 252, 215),
                "live_dot": QColor(52, 211, 153),       # Emerald
                "hover_line": QColor(255, 255, 255, 95),
                "tooltip_bg": QColor(15, 18, 24, 235),
                "tooltip_border": QColor(80, 92, 112),
            }
        return {
            "card_bg": QColor(248, 250, 252),
            "card_border": QColor(209, 217, 228),
            "ring_fill": QColor(241, 245, 249),
            "hub_bg": QColor(255, 255, 255),
            "hub_border": QColor(188, 198, 212),
            "grid": QColor(15, 23, 42, 24),
            "grid_major": QColor(15, 23, 42, 46),
            "zero_ring": QColor(51, 65, 85, 130),
            "label": QColor(71, 85, 105),
            "label_muted": QColor(100, 116, 139),
            "text_main": QColor(15, 23, 42),
            "low_line": QColor(37, 99, 235),        # Royal blue
            "low_fill": QColor(37, 99, 235, 36),
            "high_line": QColor(234, 88, 12),       # Deep orange
            "high_fill": QColor(234, 88, 12, 24),
            "needle": QColor(15, 23, 42, 210),
            "live_dot": QColor(16, 185, 129),       # Emerald
            "hover_line": QColor(15, 23, 42, 95),
            "tooltip_bg": QColor(255, 255, 255, 242),
            "tooltip_border": QColor(180, 192, 208),
        }

    # --- Curve computation ---

    def _recompute_curves(self) -> None:
        if not self._harmonics:
            self._low_samples = []
            self._high_samples = []
            self._low_p2p = 0.0
            self._high_p2p = 0.0
            self._plot_max = 1.0
            self._invalidate_cache()
            return

        max_order = max(h.order for h in self._harmonics)
        # Ensure at least ~14 samples per period for the highest active harmonic
        n_samples = max(720, min(1800, max_order * 16))
        self._sample_count = n_samples

        two_pi = 2.0 * math.pi
        step = two_pi / n_samples

        low_vals = self._synthesize_curve(self._low_rpm, n_samples, step)
        high_vals = self._synthesize_curve(self._high_rpm, n_samples, step)

        self._low_samples = low_vals
        self._high_samples = high_vals

        low_min, low_max = min(low_vals), max(low_vals)
        high_min, high_max = min(high_vals), max(high_vals)
        self._low_p2p = low_max - low_min
        self._high_p2p = high_max - high_min

        peak = max(abs(low_min), abs(low_max), abs(high_min), abs(high_max))
        if peak <= 1e-9:
            self._plot_max = 1.0
        else:
            self._plot_max = _nice_scale_max(peak * 1.12)

        self._invalidate_cache()

    def _synthesize_curve(self, rpm: float, n_samples: int, step: float) -> List[float]:
        scale_unit = self._scale * self._unit_factor
        if scale_unit == 0.0:
            return [0.0] * n_samples

        omega_rps = rpm / 60.0
        tau_lead = self._lead_us * 1e-6
        lead_angle = 2.0 * math.pi * omega_rps * tau_lead

        # Precompute per-harmonic amplitude & effective phase once
        terms = []
        for h in self._harmonics:
            a_dyn = h.dynamic_amplitude(omega_rps)
            if a_dyn != 0.0:
                terms.append((h.order, a_dyn * scale_unit, h.order * lead_angle + h.phase_rad))

        if not terms:
            return [0.0] * n_samples

        samples = [0.0] * n_samples
        for k, amp, phi in terms:
            k_step = k * step
            for i in range(n_samples):
                samples[i] += amp * math.sin(k_step * i + phi)
        return samples

    # --- Geometry & Coordinate mapping ---

    def _compute_geometry(self) -> Tuple[QPointF, float]:
        w = self.width()
        h = self.height()
        margin = 34.0
        radius = max(40.0, (min(w, h) / 2.0) - margin)
        center = QPointF(w / 2.0, h / 2.0)
        return center, radius

    def _val_to_radius(self, val: float, outer_r: float) -> float:
        norm = max(-1.0, min(1.0, val / self._plot_max)) if self._plot_max > 0 else 0.0
        return outer_r * (self.ZERO_RATIO + norm * self.HALF_SPAN_RATIO)

    @staticmethod
    def _polar_to_xy(center: QPointF, r: float, theta_rad: float) -> QPointF:
        # 0 deg at top (12 o'clock), increasing clockwise (natural for steering wheel angle)
        return QPointF(
            center.x() + r * math.sin(theta_rad),
            center.y() - r * math.cos(theta_rad),
        )

    def _build_curve_path(
        self, samples: List[float], center: QPointF, outer_r: float
    ) -> QPainterPath:
        path = QPainterPath()
        n = len(samples)
        if n == 0:
            return path
        step = (2.0 * math.pi) / n
        for i, val in enumerate(samples):
            pt = self._polar_to_xy(center, self._val_to_radius(val, outer_r), i * step)
            if i == 0:
                path.moveTo(pt)
            else:
                path.lineTo(pt)
        path.closeSubpath()
        return path

    def _build_ribbon_path(
        self, curve_path: QPainterPath, center: QPointF, outer_r: float
    ) -> QPainterPath:
        """OddEven fill path between the curve and the zero reference circle."""
        ribbon = QPainterPath(curve_path)
        ribbon.setFillRule(Qt.FillRule.OddEvenFill)
        r_zero = outer_r * self.ZERO_RATIO
        ribbon.addEllipse(center, r_zero, r_zero)
        return ribbon

    def _format_val(self, val: float, signed: bool = True) -> str:
        abs_v = abs(val)
        if self._unit_label == "A":
            prec = 3 if abs_v < 1.0 else 2
        else:
            prec = 2 if abs_v < 10.0 else 1
        fmt = f"{{:+.{prec}f}} {{}}" if signed else f"{{:.{prec}f}} {{}}"
        return fmt.format(val, self._unit_label)

    # --- Caching & Painting ---

    def _invalidate_cache(self) -> None:
        self._cache_dirty = True
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._cache_dirty = True

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() in (event.Type.PaletteChange, event.Type.ApplicationPaletteChange):
            self._cache_dirty = True

    def _render_static_cache(self) -> None:
        dpr = self.devicePixelRatioF()
        w = max(1, self.width())
        h = max(1, self.height())
        pixmap = QPixmap(int(math.ceil(w * dpr)), int(math.ceil(h * dpr)))
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.GlobalColor.transparent)

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        colors = self._colors()
        center, outer_r = self._compute_geometry()
        self._last_center = center
        self._last_radius = outer_r

        # 1. Card background
        card_rect = QRectF(0.5, 0.5, w - 1.0, h - 1.0)
        painter.setPen(QPen(colors["card_border"], 1.0))
        painter.setBrush(QBrush(colors["card_bg"]))
        painter.drawRoundedRect(card_rect, 8.0, 8.0)

        # 2. Annular plot track background
        r_inner = outer_r * self.INNER_RATIO
        r_zero = outer_r * self.ZERO_RATIO

        track_path = QPainterPath()
        track_path.setFillRule(Qt.FillRule.OddEvenFill)
        track_path.addEllipse(center, outer_r, outer_r)
        track_path.addEllipse(center, r_inner, r_inner)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(colors["ring_fill"]))
        painter.drawPath(track_path)

        # 3. Radial spokes (every 30 deg)
        for deg in range(0, 360, 30):
            rad = math.radians(deg)
            p1 = self._polar_to_xy(center, r_inner, rad)
            p2 = self._polar_to_xy(center, outer_r, rad)
            is_cardinal = (deg % 90 == 0)
            pen = QPen(colors["grid_major"] if is_cardinal else colors["grid"], 1.0)
            painter.setPen(pen)
            painter.drawLine(p1, p2)

        # 4. Concentric grid rings (-max, -max/2, 0, +max/2, +max)
        for frac in (-1.0, -0.5, 0.5, 1.0):
            r = outer_r * (self.ZERO_RATIO + frac * self.HALF_SPAN_RATIO)
            pen = QPen(colors["grid_major"] if abs(frac) == 1.0 else colors["grid"], 1.0)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(center, r, r)

        # Zero reference ring (dashed, prominent)
        zero_pen = QPen(colors["zero_ring"], 1.25, Qt.PenStyle.DashLine)
        zero_pen.setDashPattern([4.0, 4.0])
        painter.setPen(zero_pen)
        painter.drawEllipse(center, r_zero, r_zero)

        # 5. Degree labels around outer rim
        deg_font = QFont(self.font())
        deg_font.setPointSizeF(max(7.5, deg_font.pointSizeF() - 0.5))
        painter.setFont(deg_font)
        fm = QFontMetrics(deg_font)
        painter.setPen(colors["label"])

        for deg in range(0, 360, 45):
            rad = math.radians(deg)
            label_r = outer_r + 16.0
            pos = self._polar_to_xy(center, label_r, rad)
            text = f"{deg}°"
            tw = fm.horizontalAdvance(text)
            th = fm.height()
            rect = QRectF(pos.x() - tw / 2.0 - 2.0, pos.y() - th / 2.0, tw + 4.0, th)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

        # 6. Torque curves
        if self._harmonics:
            if self._show_low and self._low_samples:
                low_path = self._build_curve_path(self._low_samples, center, outer_r)
                ribbon = self._build_ribbon_path(low_path, center, outer_r)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(colors["low_fill"]))
                painter.drawPath(ribbon)

                pen_low = QPen(colors["low_line"], 2.0)
                pen_low.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                pen_low.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.setPen(pen_low)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(low_path)

            if self._show_high and self._high_samples:
                high_path = self._build_curve_path(self._high_samples, center, outer_r)
                if not self._show_low:
                    ribbon = self._build_ribbon_path(high_path, center, outer_r)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QBrush(colors["high_fill"]))
                    painter.drawPath(ribbon)

                pen_high = QPen(colors["high_line"], 1.9)
                pen_high.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                pen_high.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.setPen(pen_high)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(high_path)

        # 7. Central hub disk
        painter.setPen(QPen(colors["hub_border"], 1.2))
        painter.setBrush(QBrush(colors["hub_bg"]))
        painter.drawEllipse(center, r_inner, r_inner)

        # 8. Radial scale tick labels (drawn above hub/curves along the 22 deg spoke)
        if self._harmonics:
            scale_font = QFont(self.font())
            scale_font.setPointSizeF(max(7.0, scale_font.pointSizeF() - 1.5))
            painter.setFont(scale_font)
            sfm = QFontMetrics(scale_font)
            tick_angle = math.radians(22.0)
            for r_tick, label_txt in (
                (outer_r - 7.0, f"+{self._format_val(self._plot_max, signed=False)}"),
                (r_zero, "0"),
                (r_inner + 8.0, f"-{self._format_val(self._plot_max, signed=False)}"),
            ):
                pt = self._polar_to_xy(center, r_tick, tick_angle)
                tw = sfm.horizontalAdvance(label_txt) + 6.0
                th = sfm.height() + 1.0
                pill = QRectF(pt.x() - tw / 2.0, pt.y() - th / 2.0, tw, th)
                bg = QColor(colors["card_bg"])
                bg.setAlpha(215)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(bg)
                painter.drawRoundedRect(pill, 3.0, 3.0)
                painter.setPen(colors["label_muted"])
                painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, label_txt)

        painter.end()
        self._static_cache = pixmap
        self._cache_dirty = False

    def paintEvent(self, event) -> None:
        if self._cache_dirty or self._static_cache is None:
            self._render_static_cache()

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        if self._static_cache is not None:
            painter.drawPixmap(0, 0, self._static_cache)

        colors = self._colors()
        center = self._last_center
        outer_r = self._last_radius
        r_inner = outer_r * self.INNER_RATIO

        # 1. Hover crosshair
        if self._hover_angle_rad is not None and self._harmonics:
            p1 = self._polar_to_xy(center, r_inner, self._hover_angle_rad)
            p2 = self._polar_to_xy(center, outer_r, self._hover_angle_rad)
            hover_pen = QPen(colors["hover_line"], 1.0, Qt.PenStyle.DotLine)
            painter.setPen(hover_pen)
            painter.drawLine(p1, p2)

        # 2. Real-time rotor position marker
        cur_calc_low: Optional[float] = None
        if self._current_angle_rad is not None:
            theta = self._current_angle_rad
            p_start = self._polar_to_xy(center, r_inner, theta)
            p_end = self._polar_to_xy(center, outer_r, theta)

            # Subtle halo + crisp needle
            halo_pen = QPen(colors["low_line"], 4.0)
            halo_color = QColor(colors["low_line"])
            halo_color.setAlpha(45)
            halo_pen.setColor(halo_color)
            painter.setPen(halo_pen)
            painter.drawLine(p_start, p_end)

            painter.setPen(QPen(colors["needle"], 1.6))
            painter.drawLine(p_start, p_end)

            # Outer rim pointer triangle
            tip = self._polar_to_xy(center, outer_r + 1.0, theta)
            left = self._polar_to_xy(center, outer_r + 7.5, theta - 0.04)
            right = self._polar_to_xy(center, outer_r + 7.5, theta + 0.04)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(colors["low_line"]))
            painter.drawPolygon(QPolygonF([tip, left, right]))

            if self._harmonics:
                if self._show_high:
                    val_high = (
                        eval_cogging_torque_iq(
                            theta, self._high_rpm, self._harmonics, self._lead_us, self._scale
                        )
                        * self._unit_factor
                    )
                    pt_h = self._polar_to_xy(center, self._val_to_radius(val_high, outer_r), theta)
                    painter.setPen(QPen(colors["hub_bg"], 1.5))
                    painter.setBrush(QBrush(colors["high_line"]))
                    painter.drawEllipse(pt_h, 4.0, 4.0)

                val_low = (
                    eval_cogging_torque_iq(
                        theta, self._low_rpm, self._harmonics, self._lead_us, self._scale
                    )
                    * self._unit_factor
                )
                cur_calc_low = val_low
                if self._show_low:
                    pt_l = self._polar_to_xy(center, self._val_to_radius(val_low, outer_r), theta)
                    painter.setPen(QPen(colors["text_main"], 1.6))
                    painter.setBrush(QBrush(colors["low_line"]))
                    painter.drawEllipse(pt_l, 4.8, 4.8)

            # Live firmware cogging torque marker (emerald diamond)
            if self._live_cogging_val is not None and self._anticogging_enabled and self._harmonics:
                pt_live = self._polar_to_xy(
                    center, self._val_to_radius(self._live_cogging_val, outer_r), theta
                )
                d = 5.5
                diamond = QPolygonF(
                    [
                        QPointF(pt_live.x(), pt_live.y() - d),
                        QPointF(pt_live.x() + d, pt_live.y()),
                        QPointF(pt_live.x(), pt_live.y() + d),
                        QPointF(pt_live.x() - d, pt_live.y()),
                    ]
                )
                painter.setPen(QPen(colors["hub_bg"], 1.2))
                painter.setBrush(QBrush(colors["live_dot"]))
                painter.drawPolygon(diamond)

        # 3. Central hub readout
        self._paint_hub_text(painter, center, r_inner, colors, cur_calc_low)

        # 4. Hover badge (top-left corner of card)
        if self._hover_angle_rad is not None and self._harmonics:
            self._paint_hover_badge(painter, colors)

        painter.end()

    def _paint_hub_text(
        self,
        painter: QPainter,
        center: QPointF,
        r_inner: float,
        colors: dict,
        cur_calc_low: Optional[float],
    ) -> None:
        if not self._harmonics:
            font = QFont(self.font())
            font.setPointSizeF(max(7.5, min(9.5, r_inner * 0.17)))
            painter.setFont(font)
            painter.setPen(colors["label_muted"])
            rect = QRectF(
                center.x() - r_inner * 0.85,
                center.y() - r_inner * 0.55,
                r_inner * 1.7,
                r_inner * 1.1,
            )
            painter.drawText(
                rect,
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                self.tr("No harmonics"),
            )
            return

        if abs(self._scale) < 1e-7:
            font = QFont(self.font())
            font.setPointSizeF(max(7.5, min(9.5, r_inner * 0.17)))
            painter.setFont(font)
            painter.setPen(colors["label_muted"])
            rect = QRectF(
                center.x() - r_inner * 0.85,
                center.y() - r_inner * 0.55,
                r_inner * 1.7,
                r_inner * 1.1,
            )
            painter.drawText(
                rect,
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                self.tr("Scale = 0"),
            )
            return

        angle_str = (
            f"{math.degrees(self._current_angle_rad):.1f}°"
            if self._current_angle_rad is not None
            else "—°"
        )
        val_to_show = cur_calc_low
        if val_to_show is None and self._live_cogging_val is not None:
            val_to_show = self._live_cogging_val
        val_str = self._format_val(val_to_show) if val_to_show is not None else f"— {self._unit_label}"

        angle_font = QFont(self.font())
        angle_font.setBold(True)
        angle_font.setPointSizeF(max(8.5, min(13.0, r_inner * 0.25)))
        painter.setFont(angle_font)
        painter.setPen(colors["text_main"])
        top_rect = QRectF(
            center.x() - r_inner * 0.9,
            center.y() - r_inner * 0.48,
            r_inner * 1.8,
            r_inner * 0.50,
        )
        painter.drawText(top_rect, Qt.AlignmentFlag.AlignCenter, angle_str)

        val_font = QFont(self.font())
        val_font.setPointSizeF(max(7.5, min(10.0, r_inner * 0.18)))
        painter.setFont(val_font)
        painter.setPen(colors["low_line"])
        bot_rect = QRectF(
            center.x() - r_inner * 0.9,
            center.y() + r_inner * 0.02,
            r_inner * 1.8,
            r_inner * 0.42,
        )
        painter.drawText(bot_rect, Qt.AlignmentFlag.AlignCenter, val_str)

    def _paint_hover_badge(self, painter: QPainter, colors: dict) -> None:
        theta = self._hover_angle_rad
        if theta is None:
            return
        deg = math.degrees(theta)
        v_low = (
            eval_cogging_torque_iq(theta, self._low_rpm, self._harmonics, self._lead_us, self._scale)
            * self._unit_factor
        )
        v_high = (
            eval_cogging_torque_iq(theta, self._high_rpm, self._harmonics, self._lead_us, self._scale)
            * self._unit_factor
        )

        lines = [f"θ = {deg:.1f}°"]
        if self._show_low:
            lines.append(f"{self._low_rpm:.0f} RPM: {self._format_val(v_low)}")
        if self._show_high:
            lines.append(f"{self._high_rpm:.0f} RPM: {self._format_val(v_high)}")

        font = QFont(self.font())
        font.setPointSizeF(max(7.5, font.pointSizeF() - 1.0))
        painter.setFont(font)
        fm = QFontMetrics(font)

        pad_x, pad_y = 8.0, 5.0
        line_h = fm.height() + 1.0
        box_w = max(fm.horizontalAdvance(line) for line in lines) + 2.0 * pad_x
        box_h = len(lines) * line_h + 2.0 * pad_y

        rect = QRectF(8.0, 8.0, box_w, box_h)
        painter.setPen(QPen(colors["tooltip_border"], 1.0))
        painter.setBrush(QBrush(colors["tooltip_bg"]))
        painter.drawRoundedRect(rect, 6.0, 6.0)

        y = rect.top() + pad_y
        for idx, line in enumerate(lines):
            if idx == 0:
                painter.setPen(colors["text_main"])
            elif idx == 1 and self._show_low:
                painter.setPen(colors["low_line"])
            else:
                painter.setPen(colors["high_line"])
            painter.drawText(
                QRectF(rect.left() + pad_x, y, box_w - 2.0 * pad_x, line_h),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                line,
            )
            y += line_h

    # --- Mouse interaction ---

    def mouseMoveEvent(self, event) -> None:
        if not self._harmonics:
            if self._hover_angle_rad is not None:
                self._hover_angle_rad = None
                self.update()
            return

        pos = event.position()
        dx = pos.x() - self._last_center.x()
        dy = pos.y() - self._last_center.y()
        dist = math.hypot(dx, dy)
        r_inner = self._last_radius * self.INNER_RATIO
        if r_inner <= dist <= self._last_radius + 14.0:
            angle = math.atan2(dx, -dy) % (2.0 * math.pi)
            self._hover_angle_rad = angle
            self.update()
        elif self._hover_angle_rad is not None:
            self._hover_angle_rad = None
            self.update()

    def leaveEvent(self, event) -> None:
        if self._hover_angle_rad is not None:
            self._hover_angle_rad = None
            self.update()
        super().leaveEvent(event)
