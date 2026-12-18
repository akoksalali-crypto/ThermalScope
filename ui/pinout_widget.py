"""Interactive vector QPainter pinout diagram widget for SMD & THT packages."""

from __future__ import annotations

import re

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QTransform
from PySide6.QtWidgets import QSizePolicy, QWidget

from services.package_catalog import PackageSpec, classify_pin_role, resolve_package_spec

_ROLE_COLORS: dict[str, str] = {
    "POWER": "#EF4444",
    "GND": "#3B82F6",
    "OUTPUT": "#F59E0B",
    "SIGNAL": "#06B6D4",
    "NC": "#64748B",
    "DEFAULT": "#E2E8F0",
}


def parse_pinout_entries(pinout_text: str) -> list[tuple[str, str]]:
    """Parse pinout strings like '1:Base, 2:Emitter, 3:Collector' into [(pin, label)]."""
    raw = str(pinout_text or "").strip()
    if not raw:
        return []
    out: list[tuple[str, str]] = []
    for chunk in re.split(r"[,;\n]+", raw):
        part = chunk.strip()
        if not part:
            continue
        if ":" in part:
            pin, lbl = part.split(":", 1)
            out.append((pin.strip(), lbl.strip()))
        else:
            out.append((str(len(out) + 1), part))
    return out


class PinoutDiagramWidget(QWidget):
    """Compact interactive vector pinout diagram rendered via QPainter."""

    pin_clicked = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(132)
        self.setMaximumHeight(156)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._package = ""
        self._part_number = ""
        self._category = ""
        self._entries: list[tuple[str, str]] = []
        self._spec: PackageSpec = resolve_package_spec("")
        self._rotation_deg = 0
        self._active_pin = ""
        self._hover_pin = ""
        self._interactive = False
        self._pin_hit_rects: list[tuple[str, QRectF]] = []

    def set_interactive(self, enabled: bool) -> None:
        self._interactive = bool(enabled)
        self.setMouseTracking(self._interactive)
        if not self._interactive:
            self._hover_pin = ""
            self.unsetCursor()

    def set_active_pin(self, pin_key: str) -> None:
        clean = str(pin_key or "").strip().upper()
        if clean != self._active_pin:
            self._active_pin = clean
            self.update()

    def rotation_deg(self) -> int:
        return self._rotation_deg

    def set_rotation(self, deg: int) -> None:
        self._rotation_deg = (int(deg) // 90 * 90) % 360
        self.update()

    def rotate_90(self) -> int:
        self._rotation_deg = (self._rotation_deg + 90) % 360
        self.update()
        return self._rotation_deg

    def set_component(
        self,
        package: str,
        pinout_text: str,
        part_number: str = "",
        category: str = "",
    ) -> None:
        self._package = str(package or "").strip().upper()
        self._part_number = str(part_number or "").strip()
        self._category = str(category or "").strip()
        self._entries = parse_pinout_entries(pinout_text)
        numeric_max = 0
        for p, _ in self._entries:
            if p.isdigit():
                numeric_max = max(numeric_max, int(p))
        self._spec = resolve_package_spec(self._package, pin_hint=max(len(self._entries), numeric_max))
        self.update()

    def clear(self) -> None:
        self._package = ""
        self._part_number = ""
        self._category = ""
        self._entries = []
        self._active_pin = ""
        self._hover_pin = ""
        self._pin_hit_rects = []
        self.update()

    def _pin_label(self, pin_key: int | str, default: str = "") -> str:
        s_key = str(pin_key).strip().upper()
        for p, lbl in self._entries:
            p_up = p.strip().upper()
            if p_up == s_key or p_up.startswith(f"{s_key}-"):
                return lbl
        if isinstance(pin_key, int) and 1 <= pin_key <= len(self._entries):
            return self._entries[pin_key - 1][1]
        return default

    def _role_color(self, label: str, pin_key: str) -> QColor:
        if pin_key.upper() == self._active_pin and self._active_pin:
            return QColor("#FDE047")
        role = classify_pin_role(label)
        return QColor(_ROLE_COLORS.get(role, "#E2E8F0"))

    def _is_pin_highlighted(self, pin_key: str) -> bool:
        k = pin_key.strip().upper()
        return bool(k and (k == self._active_pin or k == self._hover_pin))

    def _draw_lead(
        self,
        p: QPainter,
        x: float,
        y: float,
        w: float,
        h: float,
        pin_key: str,
        label: str = "",
        is_pin1: bool = False,
    ) -> None:
        rect = QRectF(x, y, w, h)
        self._pin_hit_rects.append((pin_key, rect.adjusted(-5, -5, 5, 5)))
        highlighted = self._is_pin_highlighted(pin_key)
        role = classify_pin_role(label)
        if highlighted:
            fill = QColor("#FDE047")
            border = QColor("#F59E0B")
        elif is_pin1 and role == "DEFAULT":
            fill = QColor("#F59E0B")
            border = QColor("#78350F")
        elif role != "DEFAULT":
            fill = QColor(_ROLE_COLORS[role])
            border = QColor("#1E293B")
        else:
            fill = QColor("#CBD5E1")
            border = QColor("#475569")
        p.setBrush(fill)
        p.setPen(QPen(border, 1.4 if highlighted else 1.0))
        p.drawRoundedRect(rect, 1.5, 1.5)

    def _register_text_hit(self, pin_key: str, rect: QRectF) -> None:
        self._pin_hit_rects.append((pin_key, rect))

    def _rotation_transform(self, rect: QRectF) -> QTransform:
        t = QTransform()
        if self._rotation_deg % 360 != 0:
            c = rect.center()
            t.translate(c.x(), c.y())
            t.rotate(float(self._rotation_deg))
            t.translate(-c.x(), -c.y())
        return t

    def _hit_test(self, pos: QPointF) -> str:
        rect = QRectF(self.rect().adjusted(1, 1, -2, -2))
        inv, ok = self._rotation_transform(rect).inverted()
        pt = inv.map(pos) if ok else pos
        for pin_key, hit_rect in self._pin_hit_rects:
            if hit_rect.contains(pt):
                return pin_key
        return ""

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if not self._interactive:
            super().mouseMoveEvent(event)
            return
        hit = self._hit_test(event.position())
        if hit != self._hover_pin:
            self._hover_pin = hit
            if hit:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.unsetCursor()
            self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._hover_pin:
            self._hover_pin = ""
            self.unsetCursor()
            self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self._interactive and event.button() == Qt.MouseButton.LeftButton:
            hit = self._hit_test(event.position())
            if hit:
                self.set_active_pin(hit)
                self.pin_clicked.emit(hit)
                return
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        self._pin_hit_rects = []
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect().adjusted(1, 1, -2, -2))
        p.fillRect(rect, QColor("#0D1117"))
        p.setPen(QPen(QColor("#2A313B"), 1))
        p.drawRoundedRect(rect, 6, 6)

        if not self._entries and not self._package:
            p.setPen(QColor("#64748B"))
            p.setFont(QFont("Segoe UI", 9))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Pinout şeması için komponent tarayın")
            return

        # Package title + rotation badge (unrotated so always readable)
        p.setPen(QColor("#94A3B8"))
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        badge = self._package or self._spec.name or "PINOUT"
        if self._rotation_deg:
            badge += f" ({self._rotation_deg}°)"
        p.drawText(rect.adjusted(8, 4, -8, -4), Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft, badge)

        p.save()
        if self._rotation_deg % 360 != 0:
            p.setTransform(self._rotation_transform(rect), combine=True)

        cx = rect.center().x()
        cy = rect.center().y() + 4.0
        layout = self._spec.layout

        if layout == "TWO_PIN":
            self._draw_two_pin(p, cx, cy)
        elif layout == "SOT23_3":
            self._draw_sot23(p, cx, cy)
        elif layout == "INLINE":
            self._draw_inline(p, rect, cx, cy, self._spec)
        elif layout == "TAB_4":
            self._draw_tab_package(p, cx, cy)
        elif layout == "DUAL_ROW":
            if self._spec.pin_count <= 16:
                self._draw_dual_row(p, rect, cx, cy, self._spec)
            else:
                self._draw_generic_list(p, rect)
        elif layout == "QUAD_FLAT":
            self._draw_quad_flat(p, rect, cx, cy, self._spec)
        else:
            self._draw_generic_list(p, rect)
        p.restore()

    def _draw_two_pin(self, p: QPainter, cx: float, cy: float) -> None:
        body = QRectF(cx - 38, cy - 16, 76, 32)
        lbl1 = self._pin_label(1, "Pin1")
        lbl2 = self._pin_label(2, "Pin2")
        self._draw_lead(p, body.left() - 12, cy - 8, 12, 16, "1", lbl1, is_pin1=True)
        self._draw_lead(p, body.right(), cy - 8, 12, 16, "2", lbl2)
        p.setBrush(QColor("#1E293B"))
        p.setPen(QPen(QColor("#06B6D4"), 1.6))
        p.drawRoundedRect(body, 4, 4)

        is_diode = "DIODE" in self._category.upper() or "TVS" in self._category.upper() or "CATHODE" in lbl1.upper()
        if is_diode:
            p.fillRect(QRectF(body.left() + 8, body.top() + 2, 7, body.height() - 4), QColor("#E2E8F0"))

        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        r1 = QRectF(body.left() - 118, cy - 12, 100, 24)
        p.setPen(self._role_color(lbl1, "1"))
        p.drawText(r1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"1: {lbl1[:12]}")
        self._register_text_hit("1", r1)

        r2 = QRectF(body.right() + 18, cy - 12, 100, 24)
        p.setPen(self._role_color(lbl2, "2"))
        p.drawText(r2, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"2: {lbl2[:12]}")
        self._register_text_hit("2", r2)

    def _draw_sot23(self, p: QPainter, cx: float, cy: float) -> None:
        body = QRectF(cx - 38, cy - 18, 76, 36)
        lbl1 = self._pin_label(1, "Pin1")
        lbl2 = self._pin_label(2, "Pin2")
        lbl3 = self._pin_label(3, "Pin3")

        self._draw_lead(p, body.left() + 10, body.bottom(), 12, 12, "1", lbl1, is_pin1=True)
        self._draw_lead(p, body.right() - 22, body.bottom(), 12, 12, "2", lbl2)
        self._draw_lead(p, cx - 6, body.top() - 12, 12, 12, "3", lbl3)

        p.setBrush(QColor("#1E293B"))
        p.setPen(QPen(QColor("#06B6D4"), 1.6))
        p.drawRoundedRect(body, 4, 4)
        p.setBrush(QColor("#F59E0B"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(body.left() + 16, body.bottom() - 8), 3.2, 3.2)

        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        r3 = QRectF(cx - 84, body.top() - 32, 168, 18)
        p.setPen(self._role_color(lbl3, "3"))
        p.drawText(r3, Qt.AlignmentFlag.AlignCenter, f"3: {lbl3[:14]}")
        self._register_text_hit("3", r3)

        r1 = QRectF(body.left() - 88, body.bottom() + 12, 118, 18)
        p.setPen(self._role_color(lbl1, "1"))
        p.drawText(r1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"1: {lbl1[:14]}")
        self._register_text_hit("1", r1)

        r2 = QRectF(body.right() - 28, body.bottom() + 12, 118, 18)
        p.setPen(self._role_color(lbl2, "2"))
        p.drawText(r2, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"2: {lbl2[:14]}")
        self._register_text_hit("2", r2)

    def _draw_inline(self, p: QPainter, rect: QRectF, cx: float, cy: float, spec: PackageSpec) -> None:
        pins = max(3, min(5, spec.pin_count))
        body_w = max(72.0, pins * 26.0)
        body_h = 34.0
        body = QRectF(cx - body_w / 2.0, cy - 12.0, body_w, body_h)

        if spec.has_tab:
            tab_lbl = self._pin_label("TAB") or self._pin_label(4) or self._pin_label(2, "TAB")
            tab_rect = QRectF(cx - body_w * 0.38, body.top() - 16, body_w * 0.76, 16)
            self._draw_lead(p, tab_rect.x(), tab_rect.y(), tab_rect.width(), tab_rect.height(), "TAB", tab_lbl)
            p.setFont(QFont("Segoe UI", 7.5, QFont.Weight.Bold))
            p.setPen(self._role_color(tab_lbl, "TAB"))
            tr = QRectF(cx - 90, tab_rect.top() - 17, 180, 16)
            p.drawText(tr, Qt.AlignmentFlag.AlignCenter, f"Tab: {tab_lbl[:14]}")
            self._register_text_hit("TAB", tr)

        p.setBrush(QColor("#1E293B"))
        p.setPen(QPen(QColor("#06B6D4"), 1.6))
        p.drawRoundedRect(body, 4, 4)

        step = body_w / float(pins + 1)
        p.setFont(QFont("Segoe UI", 7.5, QFont.Weight.Bold))
        for i in range(pins):
            pin_no = i + 1
            pk = str(pin_no)
            lx = body.left() + step * (i + 1) - 5.0
            lbl = self._pin_label(pin_no, f"P{pin_no}")
            self._draw_lead(p, lx, body.bottom(), 10, 14, pk, lbl, is_pin1=(pin_no == 1))
            col_w = max(52.0, (rect.width() - 24.0) / float(pins))
            tr = QRectF(lx + 5.0 - col_w / 2.0, body.bottom() + 15, col_w, 18)
            p.setPen(self._role_color(lbl, pk))
            p.drawText(tr, Qt.AlignmentFlag.AlignCenter, f"{pin_no}:{lbl[:7]}")
            self._register_text_hit(pk, tr)

    def _draw_tab_package(self, p: QPainter, cx: float, cy: float) -> None:
        body = QRectF(cx - 42, cy - 16, 84, 34)
        tab_key = "TAB" if self._pin_label("TAB") else "4"
        tab_lbl = self._pin_label("TAB") or self._pin_label(4) or self._pin_label(2, "TAB")
        self._draw_lead(p, cx - 20, body.top() - 12, 40, 12, tab_key, tab_lbl)

        xs = (body.left() + 8, cx - 6, body.right() - 20)
        for i, lx in enumerate(xs, start=1):
            lbl = self._pin_label(i, f"P{i}")
            self._draw_lead(p, lx, body.bottom(), 12, 12, str(i), lbl, is_pin1=(i == 1))

        p.setBrush(QColor("#1E293B"))
        p.setPen(QPen(QColor("#06B6D4"), 1.6))
        p.drawRoundedRect(body, 4, 4)

        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        tr = QRectF(cx - 96, body.top() - 31, 192, 18)
        p.setPen(self._role_color(tab_lbl, tab_key))
        p.drawText(tr, Qt.AlignmentFlag.AlignCenter, f"Tab: {tab_lbl[:15]}")
        self._register_text_hit(tab_key, tr)

        lbl1, lbl2, lbl3 = self._pin_label(1, "P1"), self._pin_label(2, "P2"), self._pin_label(3, "P3")
        r1 = QRectF(body.left() - 62, body.bottom() + 13, 86, 18)
        p.setPen(self._role_color(lbl1, "1"))
        p.drawText(r1, Qt.AlignmentFlag.AlignCenter, f"1:{lbl1[:10]}")
        self._register_text_hit("1", r1)

        r2 = QRectF(cx - 43, body.bottom() + 13, 86, 18)
        p.setPen(self._role_color(lbl2, "2"))
        p.drawText(r2, Qt.AlignmentFlag.AlignCenter, f"2:{lbl2[:10]}")
        self._register_text_hit("2", r2)

        r3 = QRectF(body.right() - 24, body.bottom() + 13, 86, 18)
        p.setPen(self._role_color(lbl3, "3"))
        p.drawText(r3, Qt.AlignmentFlag.AlignCenter, f"3:{lbl3[:10]}")
        self._register_text_hit("3", r3)

    def _draw_dual_row(self, p: QPainter, rect: QRectF, cx: float, cy: float, spec: PackageSpec) -> None:
        total_pins = max(4, spec.pin_count)
        left_count = (total_pins + 1) // 2
        right_count = total_pins - left_count
        rows = max(left_count, right_count)
        avail_h = max(62.0, rect.height() - 32.0)
        pitch = min(18.0, avail_h / float(rows + 1))
        body_w = min(68.0, max(46.0, rect.width() * 0.18))
        body_h = max(48.0, rows * pitch + 8.0)
        body = QRectF(cx - body_w / 2.0, cy - body_h / 2.0, body_w, body_h)

        p.setBrush(QColor("#1E293B"))
        p.setPen(QPen(QColor("#06B6D4"), 1.6))
        p.drawRoundedRect(body, 4, 4)

        if spec.has_tab:
            epad_lbl = self._pin_label("EPAD") or self._pin_label("TAB") or "EPAD"
            epad_r = body.adjusted(10, 10, -10, -10)
            p.setBrush(QColor("#334155") if not self._is_pin_highlighted("EPAD") else QColor("#FDE047"))
            p.setPen(QPen(QColor("#64748B"), 1))
            p.drawRect(epad_r)
            self._register_text_hit("EPAD", epad_r)
            p.setPen(QColor("#94A3B8"))
            p.setFont(QFont("Segoe UI", 6.5, QFont.Weight.Bold))
            p.drawText(epad_r, Qt.AlignmentFlag.AlignCenter, epad_lbl[:6])

        # Pin 1 orientation dot
        p.setBrush(QColor("#F59E0B"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(body.left() + 8, body.top() + 8), 3.0, 3.0)

        font_sz = 8 if rows <= 5 else 7
        p.setFont(QFont("Segoe UI", font_sz))
        lead_h = max(5.0, min(8.0, pitch * 0.45))

        step_l = body_h / float(left_count + 1)
        for i in range(left_count):
            pin_no = i + 1
            pk = str(pin_no)
            py = body.top() + step_l * (i + 1)
            lbl = self._pin_label(pin_no, f"P{pin_no}")
            self._draw_lead(p, body.left() - 10, py - lead_h / 2.0, 10, lead_h, pk, lbl, is_pin1=(pin_no == 1))
            p.setPen(self._role_color(lbl, pk))
            tr = QRectF(6, py - 8, body.left() - 20, 16)
            p.drawText(tr, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{pin_no}:{lbl[:11]}")
            self._register_text_hit(pk, tr)

        step_r = body_h / float(max(1, right_count) + 1)
        for i in range(right_count):
            pin_no = total_pins - i
            pk = str(pin_no)
            py = body.top() + step_r * (i + 1)
            lbl = self._pin_label(pin_no, f"P{pin_no}")
            self._draw_lead(p, body.right(), py - lead_h / 2.0, 10, lead_h, pk, lbl)
            p.setPen(self._role_color(lbl, pk))
            tr = QRectF(body.right() + 14, py - 8, max(40.0, rect.right() - body.right() - 18), 16)
            p.drawText(tr, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{pin_no}:{lbl[:11]}")
            self._register_text_hit(pk, tr)

    def _draw_quad_flat(self, p: QPainter, rect: QRectF, cx: float, cy: float, spec: PackageSpec) -> None:
        total = max(8, spec.pin_count)
        per_side = max(2, total // 4)
        extra = total - per_side * 4
        side_counts = [
            per_side + (1 if extra > 0 else 0),
            per_side + (1 if extra > 1 else 0),
            per_side + (1 if extra > 2 else 0),
            per_side,
        ]
        avail = min(rect.width() * 0.44, rect.height() - 54.0)
        box_sz = max(56.0, min(116.0, avail))
        body = QRectF(cx - box_sz / 2.0, cy - box_sz / 2.0, box_sz, box_sz)

        p.setBrush(QColor("#1E293B"))
        p.setPen(QPen(QColor("#06B6D4"), 1.6))
        p.drawRoundedRect(body, 4, 4)

        if spec.has_tab:
            epad_lbl = self._pin_label("EPAD") or self._pin_label("TAB") or "EPAD"
            epad_r = body.adjusted(box_sz * 0.24, box_sz * 0.24, -box_sz * 0.24, -box_sz * 0.24)
            p.setBrush(QColor("#334155") if not self._is_pin_highlighted("EPAD") else QColor("#FDE047"))
            p.setPen(QPen(QColor("#64748B"), 1))
            p.drawRect(epad_r)
            self._register_text_hit("EPAD", epad_r)
            p.setPen(QColor("#CBD5E1"))
            p.setFont(QFont("Segoe UI", 6.5, QFont.Weight.Bold))
            p.drawText(epad_r, Qt.AlignmentFlag.AlignCenter, epad_lbl[:7])

        # Pin 1 orientation dot at top-left
        p.setBrush(QColor("#F59E0B"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(body.left() + 8, body.top() + 8), 3.0, 3.0)

        pin_no = 1
        p.setFont(QFont("Segoe UI", 6.5))
        lead_t = max(3.5, min(6.0, box_sz / float(max(side_counts) * 2.2)))

        # Side 0: Left (top -> bottom)
        n_l = side_counts[0]
        for i in range(n_l):
            pk = str(pin_no)
            py = body.top() + (box_sz / float(n_l + 1)) * (i + 1)
            lbl = self._pin_label(pin_no, f"P{pin_no}")
            self._draw_lead(p, body.left() - 7, py - lead_t / 2.0, 7, lead_t, pk, lbl, is_pin1=(pin_no == 1))
            if n_l <= 8:
                p.setPen(self._role_color(lbl, pk))
                tr = QRectF(4, py - 7, body.left() - 14, 14)
                p.drawText(tr, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{pin_no}:{lbl[:8]}")
                self._register_text_hit(pk, tr)
            pin_no += 1

        # Side 1: Bottom (left -> right)
        n_b = side_counts[1]
        for i in range(n_b):
            pk = str(pin_no)
            px = body.left() + (box_sz / float(n_b + 1)) * (i + 1)
            lbl = self._pin_label(pin_no, f"P{pin_no}")
            self._draw_lead(p, px - lead_t / 2.0, body.bottom(), lead_t, 7, pk, lbl)
            if n_b <= 6:
                p.setPen(self._role_color(lbl, pk))
                tr = QRectF(px - 18, body.bottom() + 7, 36, 13)
                p.drawText(tr, Qt.AlignmentFlag.AlignCenter, f"{pin_no}:{lbl[:4]}")
                self._register_text_hit(pk, tr)
            pin_no += 1

        # Side 2: Right (bottom -> top)
        n_r = side_counts[2]
        for i in range(n_r):
            pk = str(pin_no)
            py = body.bottom() - (box_sz / float(n_r + 1)) * (i + 1)
            lbl = self._pin_label(pin_no, f"P{pin_no}")
            self._draw_lead(p, body.right(), py - lead_t / 2.0, 7, lead_t, pk, lbl)
            if n_r <= 8:
                p.setPen(self._role_color(lbl, pk))
                tr = QRectF(body.right() + 10, py - 7, max(40.0, rect.right() - body.right() - 14), 14)
                p.drawText(tr, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{pin_no}:{lbl[:8]}")
                self._register_text_hit(pk, tr)
            pin_no += 1

        # Side 3: Top (right -> left)
        n_t = side_counts[3]
        for i in range(n_t):
            pk = str(pin_no)
            px = body.right() - (box_sz / float(n_t + 1)) * (i + 1)
            lbl = self._pin_label(pin_no, f"P{pin_no}")
            self._draw_lead(p, px - lead_t / 2.0, body.top() - 7, lead_t, 7, pk, lbl)
            if n_t <= 6:
                p.setPen(self._role_color(lbl, pk))
                tr = QRectF(px - 18, body.top() - 20, 36, 13)
                p.drawText(tr, Qt.AlignmentFlag.AlignCenter, f"{pin_no}:{lbl[:4]}")
                self._register_text_hit(pk, tr)
            pin_no += 1

    def _draw_generic_list(self, p: QPainter, rect: QRectF) -> None:
        p.setFont(QFont("Segoe UI", 8))
        p.setPen(QColor("#E2E8F0"))
        text_rect = rect.adjusted(10, 24, -10, -8)
        summary = "   |   ".join(f"{pin}: {lbl}" for pin, lbl in self._entries[:12])
        if len(self._entries) > 12:
            summary += " ..."
        p.drawText(
            text_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
            summary or "-",
        )
