"""Lightweight 60-second scrolling temperature sparkline widget."""

from __future__ import annotations

from collections import deque
import time
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget


class TempSparklineWidget(QWidget):
    """Plots live Max °C and optional ROI Max °C over a sliding 60s window."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(86)
        self.setMaximumHeight(96)
        self._samples: deque[tuple[float, float, Optional[float]]] = deque(maxlen=240)
        self._alarm_c: float = 65.0
        self._alarm_enabled: bool = True

    def set_alarm_threshold(self, threshold_c: float, enabled: bool) -> None:
        self._alarm_c = float(threshold_c)
        self._alarm_enabled = bool(enabled)
        self.update()

    def push_sample(self, max_c: Optional[float], roi_max_c: Optional[float] = None) -> None:
        if max_c is None:
            return
        now = time.monotonic()
        self._samples.append((now, float(max_c), float(roi_max_c) if roi_max_c is not None else None))
        cutoff = now - 60.0
        while self._samples and self._samples[0][0] < cutoff:
            self._samples.popleft()
        self.update()

    def clear_samples(self) -> None:
        self._samples.clear()
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect().adjusted(2, 2, -2, -2)

        p.fillRect(rect, QColor("#0F1215"))
        p.setPen(QPen(QColor("#28303B"), 1))
        p.drawRoundedRect(rect, 4, 4)

        if len(self._samples) < 2:
            p.setPen(QColor("#64748B"))
            p.setFont(QFont("Segoe UI", 8))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Sıcaklık Eğrisi (60 sn) bekleniyor...")
            return

        vals = [s[1] for s in self._samples]
        roi_vals = [s[2] for s in self._samples if s[2] is not None]
        all_vals = vals + roi_vals
        if self._alarm_enabled:
            all_vals.append(self._alarm_c)

        v_min = min(all_vals) - 2.0
        v_max = max(all_vals) + 2.0
        span = max(v_max - v_min, 4.0)

        t_end = self._samples[-1][0]
        t_start = max(self._samples[0][0], t_end - 60.0)
        t_span = max(t_end - t_start, 1.0)

        pad_l, pad_r, pad_t, pad_b = 6, 6, 16, 6
        plot_w = max(10, rect.width() - pad_l - pad_r)
        plot_h = max(10, rect.height() - pad_t - pad_b)

        def to_xy(t: float, v: float) -> tuple[float, float]:
            nx = (t - t_start) / t_span
            ny = 1.0 - ((v - v_min) / span)
            return (
                rect.left() + pad_l + nx * plot_w,
                rect.top() + pad_t + ny * plot_h,
            )

        # Alarm threshold dashed line
        if self._alarm_enabled:
            _, ay = to_xy(t_start, self._alarm_c)
            pen_alarm = QPen(QColor("#EF4444"), 1, Qt.PenStyle.DashLine)
            p.setPen(pen_alarm)
            p.drawLine(int(rect.left() + pad_l), int(ay), int(rect.right() - pad_r), int(ay))

        # Main Max °C curve
        path_max = QPainterPath()
        for idx, (ts, mv, _) in enumerate(self._samples):
            x, y = to_xy(ts, mv)
            if idx == 0:
                path_max.moveTo(x, y)
            else:
                path_max.lineTo(x, y)
        p.setPen(QPen(QColor("#F59E0B"), 1.8))
        p.drawPath(path_max)

        # ROI Max °C curve
        roi_pts = [(ts, rv) for ts, _, rv in self._samples if rv is not None]
        if len(roi_pts) >= 2:
            path_roi = QPainterPath()
            for idx, (ts, rv) in enumerate(roi_pts):
                x, y = to_xy(ts, rv)
                if idx == 0:
                    path_roi.moveTo(x, y)
                else:
                    path_roi.lineTo(x, y)
            p.setPen(QPen(QColor("#06B6D4"), 1.5))
            p.drawPath(path_roi)

        latest_max = self._samples[-1][1]
        p.setPen(QColor("#E2E8F0"))
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        p.drawText(
            rect.adjusted(6, 2, -6, -2),
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft,
            f"60s Max: {latest_max:.1f} °C",
        )
        p.setPen(QColor("#94A3B8"))
        p.setFont(QFont("Segoe UI", 7))
        p.drawText(
            rect.adjusted(6, 2, -6, -2),
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight,
            f"[{v_min:.0f}..{v_max:.0f} °C]",
        )
