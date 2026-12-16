"""Real-time Temperature-Time heating curve panel with rate estimation, CSV export, and PDF rendering."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import time
from typing import Optional

import cv2
import numpy as np
from PySide6.QtCore import QPoint, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QMouseEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from utils.paths import reports_dir


@dataclass
class CurveSample:
    """Single timestamped telemetry point on the thermal heating curve."""

    t_mono: float
    elapsed_s: float
    timestamp_iso: str
    target_c: Optional[float]
    max_c: Optional[float]
    roi_max_c: Optional[float]
    rate_c_per_s: Optional[float]
    is_delta: bool
    target_pinned: bool


@dataclass
class CurveMarker:
    """Vertical event marker on the thermal curve (e.g. DC voltage injection)."""

    t_mono: float
    label: str


def compute_heating_rate(
    times: list[float], values: list[float], window_sec: float = 2.5
) -> Optional[float]:
    """Estimate heating rate (°C/s) via ordinary least squares over the trailing window."""
    if len(times) < 2 or len(times) != len(values):
        return None
    t_last = times[-1]
    t_cut = t_last - max(0.5, float(window_sec))
    pts = [(t, v) for t, v in zip(times, values) if t >= t_cut]
    if len(pts) < 2:
        return None
    dt_span = pts[-1][0] - pts[0][0]
    if dt_span < 0.35:
        return None
    t0 = pts[0][0]
    xs = [t - t0 for t, _ in pts]
    ys = [v for _, v in pts]
    n = float(len(xs))
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    num = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    den = sum((x - mean_x) ** 2 for x in xs)
    if den <= 1e-9:
        return None
    return float(num / den)


def _paint_thermal_chart(
    p: QPainter,
    rect: QRect,
    samples: list[CurveSample],
    markers: list[CurveMarker],
    window_sec: int,
    alarm_c: float,
    alarm_enabled: bool,
    hover_pos: Optional[QPoint] = None,
    light_theme: bool = False,
) -> None:
    """Render the dual-curve temperature-time plot in either dark UI or crisp light PDF theme."""
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    bg_col = QColor("#FFFFFF") if light_theme else QColor("#0E1115")
    border_col = QColor("#CBD5E1") if light_theme else QColor("#28303B")
    grid_col = QColor("#E2E8F0") if light_theme else QColor("#1E252E")
    text_col = QColor("#334155") if light_theme else QColor("#94A3B8")
    target_col = QColor("#D97706") if light_theme else QColor("#F59E0B")
    max_col = QColor("#DC2626") if light_theme else QColor("#EF4444")
    roi_col = QColor("#0891B2") if light_theme else QColor("#06B6D4")
    marker_col = QColor("#0284C7") if light_theme else QColor("#38BDF8")
    alarm_col = QColor("#B91C1C") if light_theme else QColor("#F87171")

    p.fillRect(rect, bg_col)
    p.setPen(QPen(border_col, 1))
    p.drawRoundedRect(rect.adjusted(0, 0, -1, -1), 4, 4)

    if len(samples) < 2:
        p.setPen(text_col)
        p.setFont(QFont("Segoe UI", 9))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Canlı Sıcaklık–Zaman Grafiği bekleniyor...")
        return

    is_delta = samples[-1].is_delta
    unit = "ΔT" if is_delta else "°C"

    all_vals: list[float] = []
    for s in samples:
        if s.target_c is not None:
            all_vals.append(s.target_c)
        if s.max_c is not None:
            all_vals.append(s.max_c)
        if s.roi_max_c is not None:
            all_vals.append(s.roi_max_c)
    if alarm_enabled and not is_delta:
        all_vals.append(alarm_c)

    if not all_vals:
        return

    v_min = min(all_vals) - 2.0
    v_max = max(all_vals) + 2.0
    span = max(v_max - v_min, 5.0)
    v_max = v_min + span

    t_end = samples[-1].t_mono
    t_start = min(samples[0].t_mono, t_end - 1.0)
    if (t_end - samples[0].t_mono) > float(window_sec):
        t_start = t_end - float(window_sec)
    t_span = max(t_end - t_start, 1.0)

    pad_l = 48 if light_theme else 44
    pad_r = 14
    pad_t = 20 if light_theme else 10
    pad_b = 22 if light_theme else 18

    plot_rect = QRectF(
        rect.left() + pad_l,
        rect.top() + pad_t,
        max(20.0, rect.width() - pad_l - pad_r),
        max(20.0, rect.height() - pad_t - pad_b),
    )

    def to_xy(t: float, v: float) -> tuple[float, float]:
        nx = max(0.0, min(1.0, (t - t_start) / t_span))
        ny = max(0.0, min(1.0, 1.0 - ((v - v_min) / span)))
        return (plot_rect.left() + nx * plot_rect.width(), plot_rect.top() + ny * plot_rect.height())

    axis_font = QFont("Segoe UI", 9 if light_theme else 8)
    p.setFont(axis_font)

    # Horizontal grid + Y-axis labels
    grid_steps = 4
    for gi in range(grid_steps + 1):
        frac = gi / float(grid_steps)
        val = v_min + (1.0 - frac) * span
        gy = plot_rect.top() + frac * plot_rect.height()
        p.setPen(QPen(grid_col, 1))
        p.drawLine(int(plot_rect.left()), int(gy), int(plot_rect.right()), int(gy))
        p.setPen(text_col)
        p.drawText(
            QRectF(rect.left() + 2, gy - 8, pad_l - 6, 16),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"{val:.0f}{unit}",
        )

    # Vertical time grid + X-axis labels
    x_ticks = 4
    for xi in range(x_ticks + 1):
        frac = xi / float(x_ticks)
        gx = plot_rect.left() + frac * plot_rect.width()
        p.setPen(QPen(grid_col, 1))
        p.drawLine(int(gx), int(plot_rect.top()), int(gx), int(plot_rect.bottom()))
        rel_s = -(1.0 - frac) * t_span
        if xi == x_ticks or abs(rel_s) < 0.05:
            lbl = "0s"
        elif t_span < 5.0:
            lbl = f"{rel_s:.1f}s"
        else:
            lbl = f"{rel_s:.0f}s"
        p.setPen(text_col)
        if xi == 0:
            lbl_rect = QRectF(gx, plot_rect.bottom() + 2, 48, 16)
            align = Qt.AlignmentFlag.AlignLeft
        elif xi == x_ticks:
            lbl_rect = QRectF(gx - 48, plot_rect.bottom() + 2, 48, 16)
            align = Qt.AlignmentFlag.AlignRight
        else:
            lbl_rect = QRectF(gx - 24, plot_rect.bottom() + 2, 48, 16)
            align = Qt.AlignmentFlag.AlignCenter
        p.drawText(lbl_rect, align | Qt.AlignmentFlag.AlignVCenter, lbl)

    # Alarm line
    if alarm_enabled and not is_delta:
        _, ay = to_xy(t_start, alarm_c)
        p.setPen(QPen(alarm_col, 1.2, Qt.PenStyle.DashLine))
        p.drawLine(int(plot_rect.left()), int(ay), int(plot_rect.right()), int(ay))

    # Event markers
    for mk in markers:
        if t_start <= mk.t_mono <= t_end:
            mx, _ = to_xy(mk.t_mono, v_min)
            p.setPen(QPen(marker_col, 1.2, Qt.PenStyle.DashDotLine))
            p.drawLine(int(mx), int(plot_rect.top()), int(mx), int(plot_rect.bottom()))
            p.setPen(marker_col)
            p.drawText(
                QRectF(mx + 3, plot_rect.top() + 1, 80, 14),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                mk.label,
            )

    def draw_series(pts: list[tuple[float, float]], color: QColor, width_px: float, style=Qt.PenStyle.SolidLine) -> None:
        if len(pts) < 2:
            return
        path = QPainterPath()
        for idx, (ts, val) in enumerate(pts):
            px, py = to_xy(ts, val)
            if idx == 0:
                path.moveTo(px, py)
            else:
                path.lineTo(px, py)
        p.setPen(QPen(color, width_px, style))
        p.drawPath(path)

    max_pts = [(s.t_mono, s.max_c) for s in samples if s.max_c is not None]
    target_pts = [(s.t_mono, s.target_c) for s in samples if s.target_c is not None]
    roi_pts = [(s.t_mono, s.roi_max_c) for s in samples if s.roi_max_c is not None]

    line_w = 2.4 if light_theme else 1.9
    draw_series(roi_pts, roi_col, line_w * 0.85, Qt.PenStyle.DashLine)
    draw_series(max_pts, max_col, line_w)
    draw_series(target_pts, target_col, line_w)

    if light_theme:
        p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        lx = plot_rect.left() + 4
        p.setPen(target_col)
        p.drawText(QRectF(lx, rect.top() + 2, 130, 16), Qt.AlignmentFlag.AlignLeft, "■ Hedef Nokta")
        p.setPen(max_col)
        p.drawText(QRectF(lx + 115, rect.top() + 2, 130, 16), Qt.AlignmentFlag.AlignLeft, "■ Kare Max")
        if len(roi_pts) >= 2:
            p.setPen(roi_col)
            p.drawText(QRectF(lx + 210, rect.top() + 2, 120, 16), Qt.AlignmentFlag.AlignLeft, "--- ROI Max")

    # Interactive hover guide
    if hover_pos is not None and plot_rect.contains(float(hover_pos.x()), float(hover_pos.y())):
        hx_norm = (hover_pos.x() - plot_rect.left()) / float(max(1.0, plot_rect.width()))
        target_t = t_start + hx_norm * t_span
        nearest = min(samples, key=lambda s: abs(s.t_mono - target_t))
        sx, _ = to_xy(nearest.t_mono, v_min)
        p.setPen(QPen(QColor("#64748B"), 1, Qt.PenStyle.DotLine))
        p.drawLine(int(sx), int(plot_rect.top()), int(sx), int(plot_rect.bottom()))

        t_str = f"t+{nearest.elapsed_s:.1f}s"
        tgt_s = f"{nearest.target_c:.1f}{unit}" if nearest.target_c is not None else "-"
        max_s = f"{nearest.max_c:.1f}{unit}" if nearest.max_c is not None else "-"
        rate_s = f"{nearest.rate_c_per_s:+.2f}°C/s" if nearest.rate_c_per_s is not None else "-"
        tip = f"{t_str} | Hedef: {tgt_s} | Max: {max_s} | {rate_s}"

        tip_w = min(310, int(plot_rect.width()) - 8)
        tip_h = 20
        bx = int(max(plot_rect.left() + 4, min(plot_rect.right() - tip_w - 4, sx + 8)))
        by = int(plot_rect.top() + 4)
        box = QRect(bx, by, tip_w, tip_h)
        p.fillRect(box, QColor(15, 18, 22, 220))
        p.setPen(QPen(QColor("#06B6D4"), 1))
        p.drawRect(box)
        p.setPen(QColor("#F8FAFC"))
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        p.drawText(box.adjusted(6, 0, -6, 0), Qt.AlignmentFlag.AlignVCenter, tip)


class _ThermalCurvePlot(QWidget):
    """QPainter canvas for the bottom thermal-time curve with hover readout."""

    def __init__(self, panel: "ThermalCurvePanel", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._panel = panel
        self.setMouseTracking(True)
        self._hover_pos: Optional[QPoint] = None

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        self._hover_pos = event.position().toPoint()
        self.update()

    def leaveEvent(self, event) -> None:
        self._hover_pos = None
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        _paint_thermal_chart(
            p=p,
            rect=self.rect().adjusted(1, 1, -1, -1),
            samples=list(self._panel._samples),
            markers=list(self._panel._markers),
            window_sec=self._panel._window_sec,
            alarm_c=self._panel._alarm_c,
            alarm_enabled=self._panel._alarm_enabled,
            hover_pos=self._hover_pos,
            light_theme=False,
        )


class ThermalCurvePanel(QFrame):
    """Collapsible bottom Temperature-Time heating analysis panel."""

    window_changed = Signal(int)
    auto_trigger_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ThermalCurvePanel")
        self.setMinimumHeight(148)
        self.setMaximumHeight(172)
        self.setStyleSheet(
            "QFrame#ThermalCurvePanel { background-color:#161A20; border:1px solid #2A313B; border-radius:4px; }"
        )

        self._samples: deque[CurveSample] = deque(maxlen=1500)
        self._markers: list[CurveMarker] = []
        self._window_sec: int = 60
        self._alarm_c: float = 65.0
        self._alarm_enabled: bool = True
        self._user_paused: bool = False
        self._external_paused: bool = False
        self._auto_trigger_enabled: bool = False
        self._triggered: bool = False

        self._origin_t: Optional[float] = None
        self._t0_c: Optional[float] = None
        self._peak_c: Optional[float] = None
        self._current_rate: Optional[float] = None
        self._peak_rate: Optional[float] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 4)
        root.setSpacing(3)

        hdr = QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(8)

        self.lbl_target = QLabel("Hedef: -")
        self.lbl_target.setStyleSheet("color:#F59E0B; font-weight:700;")
        self.lbl_max = QLabel("Max: -")
        self.lbl_max.setStyleSheet("color:#EF4444; font-weight:700;")
        self.lbl_t0 = QLabel("T0: -")
        self.lbl_t0.setStyleSheet("color:#CBD5E1;")
        self.lbl_peak = QLabel("Tepe: -")
        self.lbl_peak.setStyleSheet("color:#F8FAFC; font-weight:600;")
        self.lbl_rate = QLabel("ΔT/sn: -")
        self.lbl_rate.setStyleSheet("color:#38BDF8; font-weight:700;")

        hdr.addWidget(self.lbl_target)
        hdr.addWidget(self.lbl_max)
        hdr.addWidget(self.lbl_t0)
        hdr.addWidget(self.lbl_peak)
        hdr.addWidget(self.lbl_rate)
        hdr.addStretch(1)

        self.window_combo = QComboBox()
        self.window_combo.addItem("60 sn", 60)
        self.window_combo.addItem("120 sn", 120)
        self.window_combo.setFixedHeight(24)

        self.auto_trigger_chk = QCheckBox("Oto Tetik")
        self.auto_trigger_chk.setToolTip(
            "Isınma hızı >= +1.5 °C/sn olduğunda T0'ı kilitleyip zamanı 0.0s olarak işaretler"
        )

        self.marker_btn = QPushButton("Olay (M)")
        self.marker_btn.setFixedHeight(24)
        self.marker_btn.setToolTip("Grafiğe 'Voltaj' olay çizgisi ekle (M)")

        self.pause_btn = QPushButton("Duraklat")
        self.pause_btn.setCheckable(True)
        self.pause_btn.setFixedHeight(24)

        self.reset_btn = QPushButton("Sıfırla")
        self.reset_btn.setFixedHeight(24)

        self.csv_btn = QPushButton("CSV Aktar")
        self.csv_btn.setObjectName("CyanBtn")
        self.csv_btn.setFixedHeight(24)

        for w in (
            self.window_combo,
            self.auto_trigger_chk,
            self.marker_btn,
            self.pause_btn,
            self.reset_btn,
            self.csv_btn,
        ):
            hdr.addWidget(w)

        root.addLayout(hdr)

        self._plot = _ThermalCurvePlot(self)
        root.addWidget(self._plot, 1)

        self.window_combo.currentIndexChanged.connect(self._on_window_combo_changed)
        self.auto_trigger_chk.toggled.connect(self._on_auto_trigger_toggled)
        self.marker_btn.clicked.connect(lambda: self.add_marker("Voltaj"))
        self.pause_btn.toggled.connect(self.set_paused)
        self.reset_btn.clicked.connect(self.reset)
        self.csv_btn.clicked.connect(lambda: self.export_csv())

    def _on_window_combo_changed(self) -> None:
        sec = int(self.window_combo.currentData() or 60)
        self.set_window_sec(sec)
        self.window_changed.emit(sec)

    def _on_auto_trigger_toggled(self, checked: bool) -> None:
        self._auto_trigger_enabled = bool(checked)
        self.auto_trigger_changed.emit(self._auto_trigger_enabled)

    def set_window_sec(self, seconds: int) -> None:
        sec = 120 if int(seconds) >= 120 else 60
        self._window_sec = sec
        idx = self.window_combo.findData(sec)
        if idx >= 0 and self.window_combo.currentIndex() != idx:
            self.window_combo.blockSignals(True)
            self.window_combo.setCurrentIndex(idx)
            self.window_combo.blockSignals(False)
        self._trim_samples()
        self._plot.update()

    def set_auto_trigger(self, enabled: bool) -> None:
        self._auto_trigger_enabled = bool(enabled)
        if self.auto_trigger_chk.isChecked() != self._auto_trigger_enabled:
            self.auto_trigger_chk.blockSignals(True)
            self.auto_trigger_chk.setChecked(self._auto_trigger_enabled)
            self.auto_trigger_chk.blockSignals(False)

    def set_alarm_threshold(self, threshold_c: float, enabled: bool) -> None:
        self._alarm_c = float(threshold_c)
        self._alarm_enabled = bool(enabled)
        self._plot.update()

    def set_paused(self, paused: bool) -> None:
        self._user_paused = bool(paused)
        self.pause_btn.blockSignals(True)
        self.pause_btn.setChecked(self._user_paused)
        self.pause_btn.setText("Devam Et" if self._user_paused else "Duraklat")
        self.pause_btn.blockSignals(False)

    def set_external_paused(self, paused: bool) -> None:
        self._external_paused = bool(paused)

    def add_marker(self, label: str = "Voltaj") -> None:
        t_now = self._samples[-1].t_mono if self._samples else time.monotonic()
        self._markers.append(CurveMarker(t_mono=t_now, label=str(label)))
        self._plot.update()

    def reset(self) -> None:
        self._samples.clear()
        self._markers.clear()
        self._origin_t = None
        self._t0_c = None
        self._peak_c = None
        self._current_rate = None
        self._peak_rate = None
        self._triggered = False
        self._refresh_header_labels(is_delta=False)
        self._plot.update()

    def _trim_samples(self) -> None:
        if not self._samples:
            return
        cutoff = self._samples[-1].t_mono - float(self._window_sec)
        while self._samples and self._samples[0].t_mono < cutoff:
            self._samples.popleft()
        self._markers = [m for m in self._markers if m.t_mono >= cutoff]

    def push_sample(
        self,
        target_c: Optional[float],
        max_c: Optional[float],
        roi_max_c: Optional[float] = None,
        is_delta: bool = False,
        target_pinned: bool = False,
        now_mono: Optional[float] = None,
    ) -> None:
        if self._user_paused or self._external_paused:
            return
        if target_c is None and max_c is None:
            return

        now = float(now_mono) if now_mono is not None else time.monotonic()
        if self._origin_t is None:
            self._origin_t = now
        elapsed = max(0.0, now - self._origin_t)

        primary_val = target_c if target_c is not None else max_c
        if self._t0_c is None and primary_val is not None:
            self._t0_c = float(primary_val)

        # Compute trailing OLS heating rate using preferred series
        times: list[float] = []
        vals: list[float] = []
        use_target = target_c is not None
        for s in self._samples:
            v = s.target_c if use_target else s.max_c
            if v is not None:
                times.append(s.t_mono)
                vals.append(v)
        if primary_val is not None:
            times.append(now)
            vals.append(float(primary_val))

        rate = compute_heating_rate(times, vals, window_sec=2.5)
        self._current_rate = rate

        if (
            self._auto_trigger_enabled
            and not self._triggered
            and rate is not None
            and rate >= 1.5
        ):
            self._triggered = True
            anchor_cut = now - 2.0
            anchor = next((s for s in self._samples if s.t_mono >= anchor_cut), None)
            if anchor is None and self._samples:
                anchor = self._samples[0]
            if anchor is not None:
                self._origin_t = anchor.t_mono
                a_val = anchor.target_c if anchor.target_c is not None else anchor.max_c
                if a_val is not None:
                    self._t0_c = float(a_val)
                for s in self._samples:
                    s.elapsed_s = max(0.0, s.t_mono - self._origin_t)
                elapsed = max(0.0, now - self._origin_t)
            self._markers.append(CurveMarker(t_mono=now, label="Tetik"))

        sample = CurveSample(
            t_mono=now,
            elapsed_s=elapsed,
            timestamp_iso=datetime.now().isoformat(timespec="milliseconds"),
            target_c=float(target_c) if target_c is not None else None,
            max_c=float(max_c) if max_c is not None else None,
            roi_max_c=float(roi_max_c) if roi_max_c is not None else None,
            rate_c_per_s=rate,
            is_delta=bool(is_delta),
            target_pinned=bool(target_pinned),
        )
        self._samples.append(sample)
        self._trim_samples()

        peak_candidates = [
            v
            for s in self._samples
            for v in (s.target_c, s.max_c)
            if v is not None
        ]
        self._peak_c = max(peak_candidates) if peak_candidates else None
        if rate is not None:
            if self._peak_rate is None or rate > self._peak_rate:
                self._peak_rate = rate

        self._refresh_header_labels(is_delta=bool(is_delta))
        self._plot.update()

    def _refresh_header_labels(self, is_delta: bool) -> None:
        unit = "ΔT" if is_delta else "°C"
        last = self._samples[-1] if self._samples else None
        if last and last.target_c is not None:
            self.lbl_target.setText(f"Hedef: {last.target_c:.1f} {unit}")
        else:
            self.lbl_target.setText("Hedef: -")
        if last and last.max_c is not None:
            self.lbl_max.setText(f"Max: {last.max_c:.1f} {unit}")
        else:
            self.lbl_max.setText("Max: -")
        self.lbl_t0.setText(f"T0: {self._t0_c:.1f} {unit}" if self._t0_c is not None else "T0: -")
        self.lbl_peak.setText(f"Tepe: {self._peak_c:.1f} {unit}" if self._peak_c is not None else "Tepe: -")

        if self._current_rate is not None:
            max_r = self._peak_rate if self._peak_rate is not None else self._current_rate
            self.lbl_rate.setText(f"ΔT/sn: {self._current_rate:+.2f} {unit}/s (Tepe {max_r:+.2f})")
        else:
            self.lbl_rate.setText("ΔT/sn: -")

    def get_summary_metrics(self) -> dict[str, object]:
        return {
            "t0_c": self._t0_c,
            "peak_c": self._peak_c,
            "current_rate_c_per_s": self._current_rate,
            "peak_rate_c_per_s": self._peak_rate,
            "sample_count": len(self._samples),
            "is_delta": self._samples[-1].is_delta if self._samples else False,
        }

    def format_csv_text(self) -> str:
        lines = [
            "timestamp_iso,elapsed_s,target_c,max_c,roi_max_c,rate_c_per_s,is_delta,target_mode"
        ]
        for s in self._samples:
            tgt = f"{s.target_c:.3f}" if s.target_c is not None else ""
            mx = f"{s.max_c:.3f}" if s.max_c is not None else ""
            rmx = f"{s.roi_max_c:.3f}" if s.roi_max_c is not None else ""
            rt = f"{s.rate_c_per_s:.4f}" if s.rate_c_per_s is not None else ""
            mode = "pinned" if s.target_pinned else "center"
            lines.append(
                f"{s.timestamp_iso},{s.elapsed_s:.3f},{tgt},{mx},{rmx},{rt},{int(s.is_delta)},{mode}"
            )
        return "\n".join(lines) + "\n"

    def export_csv(self, path: Optional[Path] = None) -> Optional[Path]:
        if path is None:
            default_name = f"thermal_curve_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
            chosen, _ = QFileDialog.getSaveFileName(
                self,
                "Sıcaklık–Zaman Verisini CSV Olarak Kaydet",
                str(reports_dir() / default_name),
                "CSV Dosyası (*.csv)",
            )
            if not chosen:
                return None
            path = Path(chosen)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.format_csv_text(), encoding="utf-8-sig")
        return path

    def render_for_pdf(self, width: int = 1200, height: int = 340) -> Optional[np.ndarray]:
        if len(self._samples) < 2:
            return None
        img = QImage(width, height, QImage.Format.Format_RGB888)
        img.fill(QColor("#FFFFFF"))
        p = QPainter(img)
        try:
            _paint_thermal_chart(
                p=p,
                rect=QRect(0, 0, width, height),
                samples=list(self._samples),
                markers=list(self._markers),
                window_sec=self._window_sec,
                alarm_c=self._alarm_c,
                alarm_enabled=self._alarm_enabled,
                hover_pos=None,
                light_theme=True,
            )
        finally:
            p.end()

        ptr = img.constBits()
        arr = np.frombuffer(ptr, dtype=np.uint8, count=img.sizeInBytes()).reshape(
            (height, img.bytesPerLine())
        )
        rgb = arr[:, : width * 3].reshape((height, width, 3)).copy()
        return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
