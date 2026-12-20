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
    thermal_zoom_pan_changed = Signal(float, float, float)  # th_zoom, th_pan_nx, th_pan_ny
    pip_rect_changed = Signal(list)  # [rx, ry, rw, rh]
    swap_panels_requested = Signal()
    split_ratio_changed = Signal(float)
    split_ratio_committed = Signal(float)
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
    component_roi_changed = Signal(tuple)  # (nx0, ny0, nx1, ny1)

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
        self._display_mode: Optional[DisplayMode] = None
        self._zoom = 1.0
        self._pan_nx = 0.5
        self._pan_ny = 0.5
        self._thermal_zoom = 1.0
        self._thermal_pan_nx = 0.5
        self._thermal_pan_ny = 0.5
        self._sync_zoom = False
        self._swap_panels = False
        self._split_ratio = 0.5

        self._panning = False
        self._pan_target = "micro"
        self._pan_last_pos = QPoint()

        self._split_dragging = False
        self._panel_drag_source: Optional[str] = None
        self._panel_drag_pos: Optional[QPoint] = None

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

        # ComponentLens interactive ROI overlay
        self._component_lens_active: bool = False
        self._comp_roi_norm: tuple[float, float, float, float] = (0.33, 0.36, 0.67, 0.64)
        self._comp_rot_deg: int = 0
        self._comp_dragging: bool = False
        self._comp_resizing: bool = False
        self._comp_drag_offset: tuple[float, float] = (0.0, 0.0)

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
        self._split_dragging = False
        self._panel_drag_source = None
        self._panel_drag_pos = None
        if tool == InteractionTool.NONE:
            self.setCursor(Qt.CursorShape.ArrowCursor)
        elif tool == InteractionTool.HOMOGRAPHY_CALIBRATE:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.setCursor(Qt.CursorShape.CrossCursor)
        self.update()

    def set_display_mode(self, mode: DisplayMode) -> None:
        self._display_mode = mode

    def set_zoom_pan(self, zoom: float, pan_nx: float, pan_ny: float) -> None:
        self._zoom = max(1.0, min(8.0, float(zoom)))
        self._pan_nx = max(0.0, min(1.0, float(pan_nx)))
        self._pan_ny = max(0.0, min(1.0, float(pan_ny)))

    def set_thermal_zoom_pan(self, zoom: float, pan_nx: float, pan_ny: float) -> None:
        self._thermal_zoom = max(1.0, min(8.0, float(zoom)))
        self._thermal_pan_nx = max(0.0, min(1.0, float(pan_nx)))
        self._thermal_pan_ny = max(0.0, min(1.0, float(pan_ny)))

    def set_sync_zoom(self, enabled: bool) -> None:
        self._sync_zoom = bool(enabled)

    def set_swap_panels(self, swapped: bool) -> None:
        self._swap_panels = bool(swapped)
        self.update()

    def set_split_ratio(self, ratio: float) -> None:
        self._split_ratio = max(0.30, min(0.70, float(ratio)))
        self.update()

    def _effective_swap(self, mode: DisplayMode) -> bool:
        if self._meta is not None and self._meta.display_mode == mode:
            return bool(self._meta.swap_panels)
        return self._swap_panels

    def _effective_split_norm(self) -> float:
        if (
            self._meta is not None
            and self._meta.display_mode == DisplayMode.SPLIT_SCREEN
            and self._meta.split_divider_x is not None
            and self._meta.canvas_w > 0
        ):
            return float(self._meta.split_divider_x) / float(self._meta.canvas_w)
        return self._split_ratio

    def _canvas_rect_to_widget(self, rect: tuple[int, int, int, int]) -> QRect:
        r = self._draw_rect
        cw = max(1, self._meta.canvas_w) if self._meta is not None else max(1, r.width())
        ch = max(1, self._meta.canvas_h) if self._meta is not None else max(1, r.height())
        rx, ry, rw, rh = rect
        wx = r.x() + int(round((rx / float(cw)) * r.width()))
        wy = r.y() + int(round((ry / float(ch)) * r.height()))
        ww = max(1, int(round((rw / float(cw)) * r.width())))
        wh = max(1, int(round((rh / float(ch)) * r.height())))
        return QRect(wx, wy, ww, wh)

    def _hit_panel_drag_handle(self, pos: QPoint) -> Optional[str]:
        if self._tool != InteractionTool.NONE or self._meta is None:
            return None
        mode = self._effective_display_mode()
        if mode not in (DisplayMode.SPLIT_SCREEN, DisplayMode.PIP):
            return None
        if self._meta.display_mode != mode:
            return None
        for cam_key, crect in self._meta.panel_drag_handles:
            wrect = self._canvas_rect_to_widget(crect).adjusted(-4, -4, 4, 4)
            if wrect.contains(pos):
                return cam_key
        return None

    def _is_on_split_divider(self, pos: QPoint) -> bool:
        if self._tool != InteractionTool.NONE:
            return False
        mode = self._effective_display_mode()
        if mode != DisplayMode.SPLIT_SCREEN or self._draw_rect.width() <= 0:
            return False
        div_x = self._draw_rect.x() + int(round(self._effective_split_norm() * self._draw_rect.width()))
        return abs(pos.x() - div_x) <= 7

    def _drop_zone_for_swap(
        self, source_cam: str, pos: QPoint
    ) -> tuple[bool, Optional[QRect]]:
        r = self._draw_rect
        if r.isEmpty():
            return False, None
        mode = self._effective_display_mode()
        swapped = self._effective_swap(mode)
        nx, ny = self._widget_to_norm(pos)

        if mode == DisplayMode.SPLIT_SCREEN:
            split_n = self._effective_split_norm()
            div_wx = r.x() + int(round(split_n * r.width()))
            src_on_left = (not swapped and source_cam == "micro") or (swapped and source_cam == "thermal")
            if src_on_left:
                target_rect = QRect(div_wx, r.y(), max(1, r.right() - div_wx + 1), r.height())
                return nx >= split_n, target_rect
            target_rect = QRect(r.x(), r.y(), max(1, div_wx - r.x()), r.height())
            return nx < split_n, target_rect

        if mode == DisplayMode.PIP:
            meta_matches = self._meta is not None and self._meta.display_mode == mode
            if meta_matches and self._meta.pip_rect_px is not None:
                pip_wrect = self._canvas_rect_to_widget(self._meta.pip_rect_px)
            else:
                rx, ry, rw, rh = self._pip_norm
                pip_wrect = QRect(
                    r.x() + int(round(rx * r.width())),
                    r.y() + int(round(ry * r.height())),
                    max(1, int(round(rw * r.width()))),
                    max(1, int(round(rh * r.height()))),
                )
            src_in_pip = (not swapped and source_cam == "thermal") or (swapped and source_cam == "micro")
            in_pip = pip_wrect.contains(pos)
            if src_in_pip:
                return (not in_pip), r
            return in_pip, pip_wrect

        return False, None

    def _effective_display_mode(self) -> DisplayMode:
        if self._display_mode is not None:
            return self._display_mode
        if self._meta is not None:
            return self._meta.display_mode
        return DisplayMode.OVERLAY

    def hover_zoom_target(self) -> str:
        mode = self._effective_display_mode()
        if self._hover_pos is None:
            return "thermal" if mode == DisplayMode.THERMAL_ONLY else "micro"
        return self._hit_zoom_target(self._hover_pos)[0]

    def set_pip_rect_norm(self, rect_norm: list[float]) -> None:
        if len(rect_norm) == 4:
            self._pip_norm = list(rect_norm)

    def set_component_lens_active(self, active: bool) -> None:
        self._component_lens_active = bool(active)
        self._comp_dragging = False
        self._comp_resizing = False
        self.update()

    def set_component_roi_norm(self, rect_norm: tuple[float, float, float, float]) -> None:
        x0, y0, x1, y1 = [max(0.02, min(0.98, float(v))) for v in rect_norm]
        if x1 < x0:
            x0, x1 = x1, x0
        if y1 < y0:
            y0, y1 = y1, y0
        if (x1 - x0) < 0.06:
            x1 = min(0.98, x0 + 0.06)
        if (y1 - y0) < 0.06:
            y1 = min(0.98, y0 + 0.06)
        self._comp_roi_norm = (x0, y0, x1, y1)
        self.update()

    def get_component_roi_norm(self) -> tuple[float, float, float, float]:
        return self._comp_roi_norm

    def set_component_rotation_deg(self, deg: int) -> None:
        self._comp_rot_deg = int(deg) % 360
        self.update()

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

    @staticmethod
    def _rect_panel_coords(
        nx: float,
        ny: float,
        cw: int,
        ch: int,
        rect: tuple[int, int, int, int],
    ) -> tuple[tuple[float, float], tuple[float, float]]:
        ox, oy, nw, nh = rect
        px = (nx * cw - ox) / float(max(1, nw))
        py = (ny * ch - oy) / float(max(1, nh))
        return (
            (max(0.0, min(1.0, px)), max(0.0, min(1.0, py))),
            (float(cw) / float(max(1, nw)), float(ch) / float(max(1, nh))),
        )

    def _hit_zoom_target(
        self, pos: QPoint
    ) -> tuple[str, tuple[float, float], tuple[float, float]]:
        """Return `(target ['micro'|'thermal'], (anchor_nx, anchor_ny), (pan_sx, pan_sy))`."""
        nx, ny = self._widget_to_norm(pos)
        mode = self._effective_display_mode()
        meta_matches = self._meta is not None and self._meta.display_mode == mode
        cw = max(1, self._meta.canvas_w) if self._meta is not None else max(1, self._draw_rect.width())
        ch = max(1, self._meta.canvas_h) if self._meta is not None else max(1, self._draw_rect.height())

        if mode == DisplayMode.THERMAL_ONLY:
            if meta_matches and self._meta.thermal_dst_rect is not None:
                anchor, pscale = self._rect_panel_coords(
                    nx, ny, cw, ch, self._meta.thermal_dst_rect
                )
                return "thermal", anchor, pscale
            return "thermal", (nx, ny), (1.0, 1.0)

        if mode == DisplayMode.SPLIT_SCREEN:
            split_n = self._effective_split_norm()
            swapped = self._effective_swap(mode)
            on_left = nx < split_n
            if on_left:
                target = "thermal" if swapped else "micro"
                default_nx = max(0.0, min(1.0, nx / max(1e-4, split_n)))
                default_sx = 1.0 / max(1e-4, split_n)
            else:
                target = "micro" if swapped else "thermal"
                default_nx = max(0.0, min(1.0, (nx - split_n) / max(1e-4, 1.0 - split_n)))
                default_sx = 1.0 / max(1e-4, 1.0 - split_n)
            dst_rect = (
                (self._meta.thermal_dst_rect if target == "thermal" else self._meta.micro_dst_rect)
                if meta_matches
                else None
            )
            if dst_rect is not None:
                anchor, pscale = self._rect_panel_coords(nx, ny, cw, ch, dst_rect)
                return target, anchor, pscale
            return target, (default_nx, ny), (default_sx, 1.0)

        if mode == DisplayMode.SPLIT_FREEZE:
            hx = (nx * 2.0) if nx < 0.5 else ((nx - 0.5) * 2.0)
            return "micro", (max(0.0, min(1.0, hx)), ny), (2.0, 1.0)

        if mode == DisplayMode.PIP:
            swapped = self._effective_swap(mode)
            pip_target = "micro" if swapped else "thermal"
            bg_target = "thermal" if swapped else "micro"
            if meta_matches and self._meta.pip_rect_px is not None:
                px, py, pw, ph = self._meta.pip_rect_px
                cx_px = nx * cw
                cy_px = ny * ch
                if px <= cx_px <= px + pw and py <= cy_px <= py + ph:
                    inner_rect = (
                        self._meta.micro_dst_rect if pip_target == "micro" else self._meta.thermal_dst_rect
                    ) or self._meta.pip_rect_px
                    anchor, pscale = self._rect_panel_coords(nx, ny, cw, ch, inner_rect)
                    return pip_target, anchor, pscale
            elif len(self._pip_norm) == 4:
                rx, ry, rw, rh = self._pip_norm
                if rx <= nx <= rx + rw and ry <= ny <= ry + rh:
                    return (
                        pip_target,
                        (
                            max(0.0, min(1.0, (nx - rx) / max(1e-4, rw))),
                            max(0.0, min(1.0, (ny - ry) / max(1e-4, rh))),
                        ),
                        (1.0 / max(1e-4, rw), 1.0 / max(1e-4, rh)),
                    )
            bg_rect = (
                (self._meta.thermal_dst_rect if bg_target == "thermal" else self._meta.micro_dst_rect)
                if meta_matches
                else None
            )
            if bg_rect is not None:
                anchor, pscale = self._rect_panel_coords(nx, ny, cw, ch, bg_rect)
                return bg_target, anchor, pscale
            return bg_target, (nx, ny), (1.0, 1.0)

        if meta_matches and self._meta.micro_dst_rect is not None:
            anchor, pscale = self._rect_panel_coords(
                nx, ny, cw, ch, self._meta.micro_dst_rect
            )
            return "micro", anchor, pscale
        return "micro", (nx, ny), (1.0, 1.0)

    @staticmethod
    def _apply_zoom_step(
        old_zoom: float,
        pan_nx: float,
        pan_ny: float,
        factor: float,
        anchor_nx: float,
        anchor_ny: float,
    ) -> Optional[tuple[float, float, float]]:
        new_zoom = max(1.0, min(8.0, old_zoom * factor))
        if abs(new_zoom - old_zoom) < 1e-4:
            return None
        if new_zoom <= 1.02:
            return 1.0, 0.5, 0.5
        half_old = 0.5 / old_zoom
        src_x = pan_nx + (anchor_nx - 0.5) * (2.0 * half_old)
        src_y = pan_ny + (anchor_ny - 0.5) * (2.0 * half_old)
        half_new = 0.5 / new_zoom
        new_pan_x = max(half_new, min(1.0 - half_new, src_x - (anchor_nx - 0.5) * (2.0 * half_new)))
        new_pan_y = max(half_new, min(1.0 - half_new, src_y - (anchor_ny - 0.5) * (2.0 * half_new)))
        return new_zoom, new_pan_x, new_pan_y

    @staticmethod
    def _apply_pan_delta(
        zoom: float,
        pan_nx: float,
        pan_ny: float,
        dx: float,
        dy: float,
    ) -> tuple[float, float]:
        z = max(1.0, float(zoom))
        half = 0.5 / z
        return (
            max(half, min(1.0 - half, pan_nx - dx / z)),
            max(half, min(1.0 - half, pan_ny - dy / z)),
        )

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta == 0:
            return
        if event.modifiers() & Qt.KeyboardModifier.AltModifier:
            self.alignment_scale_delta.emit(0.02 if delta > 0 else -0.02)
            return
        factor = 1.18 if delta > 0 else (1.0 / 1.18)
        target, (ax, ay), _ = self._hit_zoom_target(event.position().toPoint())
        mode = self._effective_display_mode()
        sync_both = self._sync_zoom and mode in (DisplayMode.SPLIT_SCREEN, DisplayMode.PIP)

        if sync_both or target == "micro":
            res_m = self._apply_zoom_step(self._zoom, self._pan_nx, self._pan_ny, factor, ax, ay)
            if res_m is not None:
                self._zoom, self._pan_nx, self._pan_ny = res_m
                self.zoom_pan_changed.emit(self._zoom, self._pan_nx, self._pan_ny)

        if sync_both or target == "thermal":
            res_t = self._apply_zoom_step(
                self._thermal_zoom, self._thermal_pan_nx, self._thermal_pan_ny, factor, ax, ay
            )
            if res_t is not None:
                self._thermal_zoom, self._thermal_pan_nx, self._thermal_pan_ny = res_t
                self.thermal_zoom_pan_changed.emit(
                    self._thermal_zoom, self._thermal_pan_nx, self._thermal_pan_ny
                )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        pos = event.position().toPoint()
        ctrl_held = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if ctrl_held and event.button() == Qt.MouseButton.RightButton:
            self.reticle_reset_requested.emit()
            return
        if ctrl_held and event.button() == Qt.MouseButton.LeftButton:
            nx, ny = self._widget_to_norm(pos)
            mode = self._effective_display_mode()
            if mode == DisplayMode.SPLIT_SCREEN:
                split_n = self._effective_split_norm()
                if nx < split_n:
                    hx = nx / max(1e-4, split_n)
                else:
                    hx = (nx - split_n) / max(1e-4, 1.0 - split_n)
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
            self._pan_target, _, _ = self._hit_zoom_target(pos)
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

        if self._tool == InteractionTool.NONE and self._component_lens_active:
            rx0, ry0, rx1, ry1 = self._comp_roi_norm
            p0 = self._norm_to_widget(rx0, ry0)
            p1 = self._norm_to_widget(rx1, ry1)
            grip = QRect(p1.x() - 18, p1.y() - 18, 24, 24)
            roi_rect = QRect(p0, p1).normalized()
            if grip.contains(pos):
                self._comp_resizing = True
                return
            if roi_rect.contains(pos):
                self._comp_dragging = True
                self._comp_drag_offset = (nx - rx0, ny - ry0)
                self.setCursor(Qt.CursorShape.SizeAllCursor)
                return

        if self._tool == InteractionTool.NONE and self._is_on_split_divider(pos):
            self._split_dragging = True
            self.setCursor(Qt.CursorShape.SplitHCursor)
            return

        drag_cam = self._hit_panel_drag_handle(pos)
        if drag_cam is not None:
            self._panel_drag_source = drag_cam
            self._panel_drag_pos = pos
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.update()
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

        if self._split_dragging:
            r = self._draw_rect
            if r.width() > 0:
                ratio = (pos.x() - r.x()) / float(r.width())
                self._split_ratio = max(0.30, min(0.70, ratio))
                self.split_ratio_changed.emit(self._split_ratio)
            return

        if self._panel_drag_source is not None:
            self._panel_drag_pos = pos
            self.update()
            return

        if self._panning:
            r = self._draw_rect
            if r.width() > 0 and r.height() > 0:
                dx = (pos.x() - self._pan_last_pos.x()) / float(r.width())
                dy = (pos.y() - self._pan_last_pos.y()) / float(r.height())
                _, _, (psx, psy) = self._hit_zoom_target(self._pan_last_pos)
                self._pan_last_pos = pos
                mode = self._effective_display_mode()
                sync_both = self._sync_zoom and mode in (DisplayMode.SPLIT_SCREEN, DisplayMode.PIP)
                if sync_both or self._pan_target == "micro":
                    self._pan_nx, self._pan_ny = self._apply_pan_delta(
                        self._zoom, self._pan_nx, self._pan_ny, dx * psx, dy * psy
                    )
                    self.zoom_pan_changed.emit(self._zoom, self._pan_nx, self._pan_ny)
                if sync_both or self._pan_target == "thermal":
                    self._thermal_pan_nx, self._thermal_pan_ny = self._apply_pan_delta(
                        self._thermal_zoom,
                        self._thermal_pan_nx,
                        self._thermal_pan_ny,
                        dx * psx,
                        dy * psy,
                    )
                    self.thermal_zoom_pan_changed.emit(
                        self._thermal_zoom, self._thermal_pan_nx, self._thermal_pan_ny
                    )
            return

        if self._split_dragging:
            self._split_dragging = False
            self.set_tool(self._tool)
            self.split_ratio_committed.emit(self._split_ratio)
            return

        if self._panel_drag_source is not None:
            src_cam = self._panel_drag_source
            self._panel_drag_source = None
            self._panel_drag_pos = None
            ok_drop, _ = self._drop_zone_for_swap(src_cam, event.position().toPoint())
            self.set_tool(self._tool)
            self.update()
            if ok_drop:
                self.swap_panels_requested.emit()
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

        if self._comp_dragging:
            rx0, ry0, rx1, ry1 = self._comp_roi_norm
            rw, rh = rx1 - rx0, ry1 - ry0
            ox, oy = self._comp_drag_offset
            nx0 = max(0.02, min(0.98 - rw, nx - ox))
            ny0 = max(0.02, min(0.98 - rh, ny - oy))
            self._comp_roi_norm = (nx0, ny0, nx0 + rw, ny0 + rh)
            self.component_roi_changed.emit(self._comp_roi_norm)
            self.update()
            return

        if self._comp_resizing:
            rx0, ry0, _, _ = self._comp_roi_norm
            nx1 = max(rx0 + 0.08, min(0.98, nx))
            ny1 = max(ry0 + 0.08, min(0.98, ny))
            self._comp_roi_norm = (rx0, ry0, nx1, ny1)
            self.component_roi_changed.emit(self._comp_roi_norm)
            self.update()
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
            return

        if self._tool == InteractionTool.NONE:
            if self._is_on_split_divider(pos):
                self.setCursor(Qt.CursorShape.SplitHCursor)
            elif self._hit_panel_drag_handle(pos) is not None:
                self.setCursor(Qt.CursorShape.OpenHandCursor)
            else:
                self.setCursor(Qt.CursorShape.ArrowCursor)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton):
            if self._panning:
                self._panning = False
                self.set_tool(self._tool)
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return

        if self._split_dragging:
            self._split_dragging = False
            self.set_tool(self._tool)
            self.split_ratio_committed.emit(self._split_ratio)
            return

        if self._panel_drag_source is not None:
            src_cam = self._panel_drag_source
            self._panel_drag_source = None
            self._panel_drag_pos = None
            ok_drop, _ = self._drop_zone_for_swap(src_cam, event.position().toPoint())
            self.set_tool(self._tool)
            self.update()
            if ok_drop:
                self.swap_panels_requested.emit()
            return

        if self._align_dragging:
            self._align_dragging = False
            self.set_tool(self._tool)
            return

        if self._comp_dragging or self._comp_resizing:
            self._comp_dragging = False
            self._comp_resizing = False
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

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._tool == InteractionTool.NONE:
            pos = event.position().toPoint()
            mode = self._effective_display_mode()
            if self._is_on_split_divider(pos):
                self._split_ratio = 0.5
                self.split_ratio_changed.emit(0.5)
                self.split_ratio_committed.emit(0.5)
                return
            if self._hit_panel_drag_handle(pos) is not None:
                self.swap_panels_requested.emit()
                return
            if mode == DisplayMode.PIP and self._meta is not None and self._meta.pip_rect_px is not None:
                if self._canvas_rect_to_widget(self._meta.pip_rect_px).contains(pos):
                    self.swap_panels_requested.emit()
                    return
        super().mouseDoubleClickEvent(event)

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

        # ComponentLens target ROI frame
        if self._component_lens_active:
            self._draw_component_roi(p)

        # Drag & Drop panel swap Ghost overlay
        if self._panel_drag_source is not None and self._panel_drag_pos is not None:
            self._draw_panel_drag_overlay(p)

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

    def _draw_panel_drag_overlay(self, p: QPainter) -> None:
        src = self._panel_drag_source
        pos = self._panel_drag_pos
        if src is None or pos is None:
            return
        is_valid, target_rect = self._drop_zone_for_swap(src, pos)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if target_rect is not None and not target_rect.isEmpty():
            if is_valid:
                p.fillRect(target_rect, QColor(6, 182, 212, 48))
                p.setPen(QPen(QColor("#06B6D4"), 3, Qt.PenStyle.DashLine))
                p.drawRect(target_rect.adjusted(2, 2, -2, -2))
                pill_w, pill_h = 220, 34
                px = target_rect.center().x() - pill_w // 2
                py = target_rect.center().y() - pill_h // 2
                pill = QRect(px, py, pill_w, pill_h)
                p.setBrush(QColor(15, 23, 32, 235))
                p.setPen(QPen(QColor("#06B6D4"), 1.5))
                p.drawRoundedRect(pill, 8, 8)
                p.setPen(QColor("#F8FAFC"))
                p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
                p.drawText(pill, Qt.AlignmentFlag.AlignCenter, "⇄ Bırak: Panelleri Değiştir")
            else:
                p.setPen(QPen(QColor(245, 158, 11, 180), 2, Qt.PenStyle.DashLine))
                p.drawRect(target_rect.adjusted(2, 2, -2, -2))

        label = "⇄ 4K MİKROSKOP" if src == "micro" else "⇄ TERMAL P2 PRO"
        ghost = QRect(pos.x() + 12, pos.y() + 12, 144, 26)
        p.setBrush(QColor(20, 26, 34, 230))
        p.setPen(QPen(QColor("#06B6D4" if is_valid else "#F59E0B"), 1.5))
        p.drawRoundedRect(ghost, 6, 6)
        p.setPen(QColor("#F8FAFC"))
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        p.drawText(ghost, Qt.AlignmentFlag.AlignCenter, label)
        p.restore()

    def _draw_component_roi(self, p: QPainter) -> None:
        r = self._draw_rect
        if r.isEmpty():
            return
        rx0, ry0, rx1, ry1 = self._comp_roi_norm
        tl = self._norm_to_widget(rx0, ry0)
        br = self._norm_to_widget(rx1, ry1)
        roi = QRect(tl, br).normalized()

        # Subtle dark vignette outside ROI to spotlight target component
        shade = QColor(8, 12, 18, 95)
        p.fillRect(QRect(r.left(), r.top(), r.width(), max(0, roi.top() - r.top())), shade)
        p.fillRect(QRect(r.left(), roi.bottom() + 1, r.width(), max(0, r.bottom() - roi.bottom())), shade)
        p.fillRect(QRect(r.left(), roi.top(), max(0, roi.left() - r.left()), roi.height()), shade)
        p.fillRect(QRect(roi.right() + 1, roi.top(), max(0, r.right() - roi.right()), roi.height()), shade)

        # Main cyan frame + amber corner brackets
        p.setPen(QPen(QColor("#06B6D4"), 1.8))
        p.drawRect(roi)

        c_len = max(10, min(20, min(roi.width(), roi.height()) // 5))
        p.setPen(QPen(QColor("#F59E0B"), 3.0))
        # TL
        p.drawLine(roi.left(), roi.top(), roi.left() + c_len, roi.top())
        p.drawLine(roi.left(), roi.top(), roi.left(), roi.top() + c_len)
        # TR
        p.drawLine(roi.right(), roi.top(), roi.right() - c_len, roi.top())
        p.drawLine(roi.right(), roi.top(), roi.right(), roi.top() + c_len)
        # BL
        p.drawLine(roi.left(), roi.bottom(), roi.left() + c_len, roi.bottom())
        p.drawLine(roi.left(), roi.bottom(), roi.left(), roi.bottom() - c_len)
        # BR resize handle
        p.drawLine(roi.right(), roi.bottom(), roi.right() - c_len, roi.bottom())
        p.drawLine(roi.right(), roi.bottom(), roi.right(), roi.bottom() - c_len)
        p.fillRect(QRect(roi.right() - 8, roi.bottom() - 8, 8, 8), QColor("#F59E0B"))

        # Top HUD label
        rot_tag = f" | {self._comp_rot_deg}°" if self._comp_rot_deg else ""
        label = f"COMPONENT LENS ROI{rot_tag}  [Space: Tara | R: 90° | S: Kaydet | Esc: Çık]"
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        fm = p.fontMetrics()
        lw = fm.horizontalAdvance(label) + 16
        lx = max(r.left() + 4, min(r.right() - lw - 4, roi.center().x() - lw // 2))
        ly = max(r.top() + 4, roi.top() - 24)
        lbox = QRect(lx, ly, lw, 20)
        p.fillRect(lbox, QColor(15, 23, 42, 220))
        p.setPen(QPen(QColor("#06B6D4"), 1))
        p.drawRect(lbox)
        p.setPen(QColor("#E2E8F0"))
        p.drawText(lbox, Qt.AlignmentFlag.AlignCenter, label)
