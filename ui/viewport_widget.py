"""Interactive live viewport supporting Zoom-to-Cursor, Pan, PiP drag/resize, ROI, Ruler, and 4-Point Homography."""

from __future__ import annotations

from enum import Enum
import math
from typing import Optional

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QMouseEvent, QPainter, QPen, QWheelEvent
from PySide6.QtWidgets import QSizePolicy, QWidget

from core.compositor import CompositeMeta, DisplayMode


class InteractionTool(str, Enum):
    NONE = "NONE"
    ROI = "ROI"
    SPOT_PIN = "SPOT_PIN"
    RULER_LINE = "RULER_LINE"
    RULER_RECT = "RULER_RECT"
    RULER_CALIBRATE = "RULER_CALIBRATE"
    HOMOGRAPHY_CALIBRATE = "HOMOGRAPHY_CALIBRATE"


class ViewportWidget(QWidget):
    """High-speed live display surface translating mouse gestures into compositor coordinates."""

    viewport_resized = Signal(int, int)
    zoom_pan_changed = Signal(float, float, float)  # zoom, pan_nx, pan_ny
    pip_rect_changed = Signal(list)  # [rx, ry, rw, rh]
    roi_changed = Signal(object)  # (nx0, ny0, nx1, ny1) or None
    spot_pin_added = Signal(float, float)  # norm_x, norm_y
    reticle_pin_requested = Signal(float, float)  # source-normalized (src_nx, src_ny)
    reticle_reset_requested = Signal()
    line_added = Signal(tuple, tuple)  # (nx0, ny0), (nx1, ny1)
    rect_added = Signal(tuple, tuple)
    calibration_line_drawn = Signal(tuple, tuple)
    homography_corner_moved = Signal(int, float, float)  # corner_idx, norm_x, norm_y
    cursor_telemetry = Signal(float, float, object)  # norm_x, norm_y, temp_c_or_None
    alignment_drag_delta = Signal(float, float)  # dx_src_px, dy_src_px
    alignment_scale_delta = Signal(float)  # delta_scale

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumSize(320, 240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)

        self._qimage: Optional[QImage] = None
        self._meta: Optional[CompositeMeta] = None
        self._draw_rect = QRect()

        self._tool = InteractionTool.NONE
        self._zoom = 1.0
        self._pan_nx = 0.5
        self._pan_ny = 0.5

        self._panning = False
        self._pan_last_pos = QPoint()

        self._align_dragging = False
        self._align_last_pos = QPoint()

        self._pip_dragging = False
        self._pip_resizing = False
        self._pip_drag_offset = (0.0, 0.0)
        self._pip_norm = [0.66, 0.62, 0.31, 0.34]

        self._drag_start_norm: Optional[tuple[float, float]] = None
        self._drag_curr_norm: Optional[tuple[float, float]] = None
        self._active_homography_idx: Optional[int] = None

        self._hover_pos: Optional[QPoint] = None
        self._hover_temp_c: Optional[float] = None
        self._hover_is_delta: bool = False

        self._toast_text: str = ""
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._clear_toast)

        self._flash_alpha: float = 0.0
        self._flash_timer = QTimer(self)
        self._flash_timer.setInterval(24)
        self._flash_timer.timeout.connect(self._tick_flash)

    def trigger_flash(self) -> None:
        self._flash_alpha = 0.48
        self._flash_timer.start()
        self.update()

    def _tick_flash(self) -> None:
        self._flash_alpha = max(0.0, self._flash_alpha - 0.08)
        if self._flash_alpha <= 0.0:
            self._flash_timer.stop()
        self.update()

    def show_toast(self, message: str, duration_ms: int = 2600) -> None:
        self._toast_text = str(message)
        self._toast_timer.start(max(500, int(duration_ms)))
        self.update()

    def _clear_toast(self) -> None:
        self._toast_text = ""
        self.update()

    def set_tool(self, tool: InteractionTool) -> None:
        self._tool = tool
        self._drag_start_norm = None
        self._drag_curr_norm = None
        self._active_homography_idx = None
        if tool == InteractionTool.NONE:
            self.setCursor(Qt.CursorShape.ArrowCursor)
        elif tool == InteractionTool.HOMOGRAPHY_CALIBRATE:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.setCursor(Qt.CursorShape.CrossCursor)
        self.update()

    def set_zoom_pan(self, zoom: float, pan_nx: float, pan_ny: float) -> None:
        self._zoom = max(1.0, min(8.0, float(zoom)))
        self._pan_nx = max(0.0, min(1.0, float(pan_nx)))
        self._pan_ny = max(0.0, min(1.0, float(pan_ny)))

    def set_pip_rect_norm(self, rect_norm: list[float]) -> None:
        if len(rect_norm) == 4:
            self._pip_norm = list(rect_norm)

    def update_frame(self, qimage: QImage, meta: CompositeMeta) -> None:
        self._qimage = qimage
        self._meta = meta
        self._refresh_hover_temp()
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.viewport_resized.emit(max(320, self.width()), max(240, self.height()))

    def _compute_draw_rect(self) -> QRect:
        if self._qimage is None or self._qimage.isNull():
            return self.rect()
        iw, ih = self._qimage.width(), self._qimage.height()
        ww, wh = max(1, self.width()), max(1, self.height())
        scale = min(ww / float(iw), wh / float(ih))
        dw = max(1, int(round(iw * scale)))
        dh = max(1, int(round(ih * scale)))
        dx = (ww - dw) // 2
        dy = (wh - dh) // 2
        return QRect(dx, dy, dw, dh)

    def _widget_to_norm(self, pos: QPoint) -> tuple[float, float]:
        r = self._draw_rect
        if r.width() <= 0 or r.height() <= 0:
            return (0.5, 0.5)
        nx = (pos.x() - r.x()) / float(r.width())
        ny = (pos.y() - r.y()) / float(r.height())
        return (max(0.0, min(1.0, nx)), max(0.0, min(1.0, ny)))

    def _norm_to_widget(self, nx: float, ny: float) -> QPoint:
        r = self._draw_rect
        return QPoint(
            int(round(r.x() + nx * r.width())),
            int(round(r.y() + ny * r.height())),
        )

    def _refresh_hover_temp(self) -> None:
        if self._hover_pos is None or self._meta is None or self._meta.temp_map_canvas is None:
            self._hover_temp_c = None
            return
        nx, ny = self._widget_to_norm(self._hover_pos)
        tm = self._meta.temp_map_canvas
        th, tw = tm.shape[:2]
        tx = max(0, min(tw - 1, int(round(nx * (tw - 1)))))
        ty = max(0, min(th - 1, int(round(ny * (th - 1)))))
        val = float(tm[ty, tx])
        if math.isnan(val):
            self._hover_temp_c = None
        else:
            self._hover_temp_c = val
            self._hover_is_delta = self._meta.is_delta
        self.cursor_telemetry.emit(nx, ny, self._hover_temp_c)

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta == 0:
            return
        if event.modifiers() & Qt.KeyboardModifier.AltModifier:
            self.alignment_scale_delta.emit(0.02 if delta > 0 else -0.02)
            return
        factor = 1.18 if delta > 0 else (1.0 / 1.18)
        old_zoom = self._zoom
        new_zoom = max(1.0, min(8.0, old_zoom * factor))
        if abs(new_zoom - old_zoom) < 1e-4:
            return

        # Zoom toward mouse cursor position
        nx, ny = self._widget_to_norm(event.position().toPoint())
        if new_zoom <= 1.02:
            new_zoom = 1.0
            new_pan_x, new_pan_y = 0.5, 0.5
        else:
            # Map viewport cursor norm into source normalized coords at old zoom, keep under cursor
            half_old = 0.5 / old_zoom
            src_x = self._pan_nx + (nx - 0.5) * (2.0 * half_old)
            src_y = self._pan_ny + (ny - 0.5) * (2.0 * half_old)
            half_new = 0.5 / new_zoom
            new_pan_x = src_x - (nx - 0.5) * (2.0 * half_new)
            new_pan_y = src_y - (ny - 0.5) * (2.0 * half_new)
            new_pan_x = max(half_new, min(1.0 - half_new, new_pan_x))
            new_pan_y = max(half_new, min(1.0 - half_new, new_pan_y))

        self._zoom = new_zoom
        self._pan_nx = new_pan_x
        self._pan_ny = new_pan_y
        self.zoom_pan_changed.emit(self._zoom, self._pan_nx, self._pan_ny)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        pos = event.position().toPoint()
        ctrl_held = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if ctrl_held and event.button() == Qt.MouseButton.RightButton:
            self.reticle_reset_requested.emit()
            return
        if ctrl_held and event.button() == Qt.MouseButton.LeftButton:
            nx, ny = self._widget_to_norm(pos)
            mode = self._meta.display_mode if self._meta is not None else DisplayMode.OVERLAY
            if mode == DisplayMode.SPLIT_SCREEN:
                hx = (nx * 2.0) if nx < 0.5 else ((nx - 0.5) * 2.0)
                half = 0.5 / max(1.0, self._zoom)
                src_nx = max(0.0, min(1.0, self._pan_nx + (hx - 0.5) * (2.0 * half)))
                src_ny = max(0.0, min(1.0, self._pan_ny + (ny - 0.5) * (2.0 * half)))
            elif mode == DisplayMode.SPLIT_FREEZE:
                hx = ((nx - 0.5) * 2.0) if nx >= 0.5 else (nx * 2.0)
                half = 0.5 / max(1.0, self._zoom)
                src_nx = max(0.0, min(1.0, self._pan_nx + (hx - 0.5) * (2.0 * half)))
                src_ny = max(0.0, min(1.0, self._pan_ny + (ny - 0.5) * (2.0 * half)))
            else:
                half = 0.5 / max(1.0, self._zoom)
                src_nx = max(0.0, min(1.0, self._pan_nx + (nx - 0.5) * (2.0 * half)))
                src_ny = max(0.0, min(1.0, self._pan_ny + (ny - 0.5) * (2.0 * half)))
            self.reticle_pin_requested.emit(src_nx, src_ny)
            return

        alt_held = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
        if alt_held and event.button() == Qt.MouseButton.LeftButton:
            self._align_dragging = True
            self._align_last_pos = pos
            self.setCursor(Qt.CursorShape.SizeAllCursor)
            return

        if event.button() in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton):
            self._panning = True
            self._pan_last_pos = pos
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return

        nx, ny = self._widget_to_norm(pos)

        if self._tool == InteractionTool.SPOT_PIN:
            self.spot_pin_added.emit(nx, ny)
            return

        if self._tool == InteractionTool.HOMOGRAPHY_CALIBRATE and self._meta is not None:
            handles = self._meta.homography_handles_px
            cw = max(1, self._meta.canvas_w)
            ch = max(1, self._meta.canvas_h)
            cx_px = nx * cw
            cy_px = ny * ch
            best_idx = None
            best_dist = 24.0
            for idx, (hx, hy) in enumerate(handles):
                d = math.hypot(cx_px - hx, cy_px - hy)
                if d < best_dist:
                    best_dist = d
                    best_idx = idx
            self._active_homography_idx = best_idx
            return

        if self._tool == InteractionTool.NONE and self._meta is not None:
            if (
                self._meta.display_mode == DisplayMode.PIP
                and self._meta.pip_rect_px is not None
            ):
                px, py, pw, ph = self._meta.pip_rect_px
                cw, ch = max(1, self._meta.canvas_w), max(1, self._meta.canvas_h)
                cx_px, cy_px = nx * cw, ny * ch
                # Check bottom-right 18x18 resize grip first
                if px + pw - 20 <= cx_px <= px + pw + 6 and py + ph - 20 <= cy_px <= py + ph + 6:
                    self._pip_resizing = True
                    return
                if px <= cx_px <= px + pw and py <= cy_px <= py + ph:
                    self._pip_dragging = True
                    self._pip_drag_offset = (nx - self._pip_norm[0], ny - self._pip_norm[1])
                    return

        if self._tool in (
            InteractionTool.ROI,
            InteractionTool.RULER_LINE,
            InteractionTool.RULER_RECT,
            InteractionTool.RULER_CALIBRATE,
        ):
            self._drag_start_norm = (nx, ny)
            self._drag_curr_norm = (nx, ny)
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position().toPoint()
        self._hover_pos = pos
        self._refresh_hover_temp()

        if self._panning:
            r = self._draw_rect
            if r.width() > 0 and r.height() > 0:
                dx = (pos.x() - self._pan_last_pos.x()) / float(r.width())
                dy = (pos.y() - self._pan_last_pos.y()) / float(r.height())
                self._pan_last_pos = pos
                half = 0.5 / max(1.0, self._zoom)
                self._pan_nx = max(half, min(1.0 - half, self._pan_nx - dx / self._zoom))
                self._pan_ny = max(half, min(1.0 - half, self._pan_ny - dy / self._zoom))
                self.zoom_pan_changed.emit(self._zoom, self._pan_nx, self._pan_ny)
            return

        if self._align_dragging:
            dx_w = float(pos.x() - self._align_last_pos.x())
            dy_w = float(pos.y() - self._align_last_pos.y())
            self._align_last_pos = pos
            r = self._draw_rect
            if self._meta is not None and r.width() > 0 and r.height() > 0:
                sx = self._meta.micro_src_w / (float(r.width()) * max(1.0, self._zoom))
                sy = self._meta.micro_src_h / (float(r.height()) * max(1.0, self._zoom))
            else:
                sx = 1.0
                sy = 1.0
            self.alignment_drag_delta.emit(dx_w * sx, dy_w * sy)
            return

        nx, ny = self._widget_to_norm(pos)

        if self._active_homography_idx is not None:
            # Map canvas norm to full-source norm considering current zoom crop
            if self._meta is not None:
                half = 0.5 / max(1.0, self._zoom)
                src_nx = self._pan_nx + (nx - 0.5) * (2.0 * half)
                src_ny = self._pan_ny + (ny - 0.5) * (2.0 * half)
            else:
                src_nx, src_ny = nx, ny
            self.homography_corner_moved.emit(
                self._active_homography_idx,
                max(0.0, min(1.0, src_nx)),
                max(0.0, min(1.0, src_ny)),
            )
            return

        if self._pip_dragging:
            ox, oy = self._pip_drag_offset
            w, h = self._pip_norm[2], self._pip_norm[3]
            new_x = max(0.01, min(0.99 - w, nx - ox))
            new_y = max(0.01, min(0.99 - h, ny - oy))
            self._pip_norm[0] = new_x
            self._pip_norm[1] = new_y
            self.pip_rect_changed.emit(list(self._pip_norm))
            return

        if self._pip_resizing:
            new_w = max(0.14, min(0.85, nx - self._pip_norm[0]))
            new_h = max(0.14, min(0.85, ny - self._pip_norm[1]))
            self._pip_norm[2] = new_w
            self._pip_norm[3] = new_h
            self.pip_rect_changed.emit(list(self._pip_norm))
            return

        if self._drag_start_norm is not None:
            self._drag_curr_norm = (nx, ny)
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton):
            if self._panning:
                self._panning = False
                self.set_tool(self._tool)
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return

        if self._align_dragging:
            self._align_dragging = False
            self.set_tool(self._tool)
            return

        self._pip_dragging = False
        self._pip_resizing = False
        self._active_homography_idx = None

        if self._drag_start_norm is not None and self._drag_curr_norm is not None:
            p1 = self._drag_start_norm
            p2 = self._drag_curr_norm
            dist = math.hypot(p2[0] - p1[0], p2[1] - p1[1])
            self._drag_start_norm = None
            self._drag_curr_norm = None

            if dist > 0.01:
                if self._tool == InteractionTool.ROI:
                    self.roi_changed.emit((p1[0], p1[1], p2[0], p2[1]))
                elif self._tool == InteractionTool.RULER_LINE:
                    self.line_added.emit(p1, p2)
                elif self._tool == InteractionTool.RULER_RECT:
                    self.rect_added.emit(p1, p2)
                elif self._tool == InteractionTool.RULER_CALIBRATE:
                    self.calibration_line_drawn.emit(p1, p2)
            self.update()

    def leaveEvent(self, event) -> None:
        self._hover_pos = None
        self._hover_temp_c = None
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0B0D10"))

        if self._qimage is not None and not self._qimage.isNull():
            self._draw_rect = self._compute_draw_rect()
            p.drawImage(self._draw_rect, self._qimage)
        else:
            self._draw_rect = self.rect()
            p.setPen(QColor("#64748B"))
            p.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
            p.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "Kamera akışı başlatılıyor...",
            )
            self._draw_toast(p)
            return

        # Rubberband preview during interactive drag
        if self._drag_start_norm is not None and self._drag_curr_norm is not None:
            w1 = self._norm_to_widget(*self._drag_start_norm)
            w2 = self._norm_to_widget(*self._drag_curr_norm)
            if self._tool in (InteractionTool.RULER_LINE, InteractionTool.RULER_CALIBRATE):
                col = QColor("#22C55E") if self._tool == InteractionTool.RULER_CALIBRATE else QColor("#F59E0B")
                p.setPen(QPen(col, 2, Qt.PenStyle.DashLine))
                p.drawLine(w1, w2)
            else:
                col = QColor("#FACC15") if self._tool == InteractionTool.ROI else QColor("#06B6D4")
                p.setPen(QPen(col, 2, Qt.PenStyle.DashLine))
                p.drawRect(QRect(w1, w2).normalized())

        # Live cursor temperature badge
        if self._hover_pos is not None and self._hover_temp_c is not None:
            unit = "ΔT" if self._hover_is_delta else "°C"
            txt = f"{self._hover_temp_c:.1f} {unit}"
            bx = min(self.width() - 88, self._hover_pos.x() + 14)
            by = max(24, self._hover_pos.y() - 10)
            badge = QRect(bx, by - 16, 76, 20)
            p.fillRect(badge, QColor(15, 18, 22, 210))
            p.setPen(QPen(QColor("#06B6D4"), 1))
            p.drawRect(badge)
            p.setPen(QColor("#F8FAFC"))
            p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, txt)

        if self._flash_alpha > 0.0:
            target_rect = self._draw_rect if not self._draw_rect.isEmpty() else self.rect()
            p.fillRect(target_rect, QColor(255, 255, 255, int(round(self._flash_alpha * 255))))
            p.setPen(QPen(QColor(245, 158, 11, int(round(min(1.0, self._flash_alpha * 2.0) * 255))), 3))
            p.drawRect(target_rect.adjusted(1, 1, -2, -2))

        self._draw_toast(p)

    def _draw_toast(self, p: QPainter) -> None:
        if not self._toast_text:
            return
        font = QFont("Segoe UI", 9, QFont.Weight.Bold)
        p.setFont(font)
        fm = p.fontMetrics()
        tw = fm.horizontalAdvance(self._toast_text) + 28
        th = 30
        tx = max(12, (self.width() - tw) // 2)
        ty = max(12, self.height() - th - 16)
        box = QRect(tx, ty, tw, th)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setBrush(QColor(18, 22, 28, 230))
        p.setPen(QPen(QColor("#F59E0B"), 1.5))
        p.drawRoundedRect(box, 8, 8)
        p.setPen(QColor("#F8FAFC"))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, self._toast_text)
