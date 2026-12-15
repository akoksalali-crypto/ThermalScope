"""Realistic Virtual Camera (Demo) generators for 4K PCB Microscope & InfiRay P2 Pro Y16."""

from __future__ import annotations

import math
import time
import cv2
import numpy as np


class DemoMicroscopeGenerator:
    """Synthesizes a crisp PCB board image at 4K/FHD/HD with SMD/BGA detail."""

    def __init__(self) -> None:
        self._cached_size: tuple[int, int] | None = None
        self._base_pcb: np.ndarray | None = None
        self._fault_active: bool = True
        self._t0 = time.perf_counter()

    def set_fault_active(self, active: bool) -> None:
        self._fault_active = bool(active)

    def _build_base_pcb(self, width: int, height: int) -> np.ndarray:
        canvas = np.zeros((height, width, 3), dtype=np.uint8)
        # Dark solder-mask PCB green
        canvas[:, :] = (32, 62, 22)

        sx = width / 1920.0
        sy = height / 1080.0

        def pt(x: float, y: float) -> tuple[int, int]:
            return (int(round(x * sx)), int(round(y * sy)))

        # Copper ground planes & traces
        trace_col = (54, 118, 42)
        pad_col = (185, 198, 210)
        gold_col = (85, 185, 225)
        silk_col = (225, 232, 235)

        cv2.rectangle(canvas, pt(140, 90), pt(1780, 990), (42, 85, 30), max(2, int(4 * sx)))
        for y in range(150, 960, 48):
            cv2.line(canvas, pt(160, y), pt(1760, y), trace_col, max(1, int(3 * sx)))
        for x in range(200, 1740, 80):
            cv2.line(canvas, pt(x, 120), pt(x, 960), trace_col, max(1, int(2 * sx)))

        # Diagonal routing bus
        for i in range(10):
            off = i * 14
            cv2.line(
                canvas,
                pt(360 + off, 520),
                pt(640 + off, 520),
                (70, 145, 58),
                max(1, int(2 * sx)),
            )
            cv2.line(
                canvas,
                pt(640 + off, 520),
                pt(760 + off, 640),
                (70, 145, 58),
                max(1, int(2 * sx)),
            )

        # Main QFP/BGA Power Management IC (U1)
        u1_tl, u1_br = pt(720, 360), pt(960, 600)
        # Leads
        for p in range(740, 950, 18):
            cv2.rectangle(canvas, pt(p, 336), pt(p + 9, 362), pad_col, -1)
            cv2.rectangle(canvas, pt(p, 598), pt(p + 9, 624), pad_col, -1)
        for p in range(380, 590, 18):
            cv2.rectangle(canvas, pt(696, p), pt(722, p + 9), pad_col, -1)
            cv2.rectangle(canvas, pt(958, p), pt(984, p + 9), pad_col, -1)
        cv2.rectangle(canvas, u1_tl, u1_br, (28, 30, 34), -1)
        cv2.rectangle(canvas, u1_tl, u1_br, (75, 80, 88), max(1, int(2 * sx)))
        cv2.circle(canvas, pt(744, 384), max(3, int(7 * sx)), (180, 185, 190), -1)
        cv2.putText(
            canvas,
            "U1 PMIC-8842",
            pt(755, 485),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.75 * sx,
            (195, 200, 208),
            max(1, int(2 * sx)),
            cv2.LINE_AA,
        )

        # Inductor L1
        cv2.rectangle(canvas, pt(1060, 380), pt(1210, 530), (55, 58, 64), -1)
        cv2.rectangle(canvas, pt(1060, 380), pt(1210, 530), (110, 115, 125), max(1, int(2 * sx)))
        cv2.putText(
            canvas,
            "L1 2R2",
            pt(1082, 465),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.8 * sx,
            (215, 220, 225),
            max(1, int(2 * sx)),
            cv2.LINE_AA,
        )

        # SMD Capacitor C104 (target hotspot location around norm x=0.635, y=0.64)
        c104_x, c104_y = 1190, 675
        cv2.rectangle(canvas, pt(c104_x - 38, c104_y - 20), pt(c104_x - 18, c104_y + 20), pad_col, -1)
        cv2.rectangle(canvas, pt(c104_x + 18, c104_y - 20), pt(c104_x + 38, c104_y + 20), pad_col, -1)
        cv2.rectangle(canvas, pt(c104_x - 20, c104_y - 18), pt(c104_x + 20, c104_y + 18), (62, 108, 172), -1)
        cv2.putText(
            canvas,
            "C104",
            pt(c104_x - 30, c104_y - 30),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6 * sx,
            silk_col,
            max(1, int(1.5 * sx)),
            cv2.LINE_AA,
        )

        # SMD Resistors & Caps array
        smd_specs = [
            (460, 360, "R201", (32, 34, 38)),
            (460, 430, "R202", (32, 34, 38)),
            (460, 500, "C101", (64, 112, 178)),
            (540, 360, "C102", (64, 112, 178)),
            (540, 430, "R208", (32, 34, 38)),
            (1320, 420, "C108", (64, 112, 178)),
            (1320, 500, "R214", (32, 34, 38)),
            (1080, 675, "C103", (64, 112, 178)),
        ]
        for cx, cy, label, body_col in smd_specs:
            cv2.rectangle(canvas, pt(cx - 28, cy - 14), pt(cx - 12, cy + 14), pad_col, -1)
            cv2.rectangle(canvas, pt(cx + 12, cy - 14), pt(cx + 28, cy + 14), pad_col, -1)
            cv2.rectangle(canvas, pt(cx - 14, cy - 12), pt(cx + 14, cy + 12), body_col, -1)
            cv2.putText(
                canvas,
                label,
                pt(cx - 22, cy - 20),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.48 * sx,
                silk_col,
                max(1, int(1.2 * sx)),
                cv2.LINE_AA,
            )

        # Fiducial gold pads & test vias
        for vx, vy in [(280, 220), (1600, 220), (280, 860), (1600, 860)]:
            cv2.circle(canvas, pt(vx, vy), max(5, int(14 * sx)), gold_col, -1)
            cv2.circle(canvas, pt(vx, vy), max(2, int(5 * sx)), (18, 22, 24), -1)

        # Silkscreen board ID + 10mm reference scale bar on PCB
        cv2.putText(
            canvas,
            "THERMALSCOPE REV 2.4  [DEMO PCB]",
            pt(190, 935),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7 * sx,
            silk_col,
            max(1, int(2 * sx)),
            cv2.LINE_AA,
        )
        cv2.line(canvas, pt(1320, 910), pt(1720, 910), silk_col, max(2, int(3 * sx)))
        cv2.putText(
            canvas,
            "5 mm REF",
            pt(1465, 895),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6 * sx,
            silk_col,
            max(1, int(1.5 * sx)),
            cv2.LINE_AA,
        )

        return canvas

    def read_frame(self, width: int, height: int) -> np.ndarray:
        if self._cached_size != (width, height) or self._base_pcb is None:
            self._base_pcb = self._build_base_pcb(width, height)
            self._cached_size = (width, height)

        frame = self._base_pcb.copy()
        elapsed = time.perf_counter() - self._t0
        # Subtle live lighting breath + tiny thermal heat discoloration indicator when fault active
        shimmer = int(3 * math.sin(elapsed * 2.2))
        if shimmer != 0:
            frame = np.clip(frame.astype(np.int16) + shimmer, 0, 255).astype(np.uint8)
        return frame


class DemoP2ProGenerator:
    """Emits authentic (384, 256, 2) uint8 YUY2/Y16 double-layer InfiRay P2 Pro frames."""

    WIDTH = 256
    HALF_HEIGHT = 192
    TOTAL_HEIGHT = 384

    def __init__(self) -> None:
        self._fault_active = True
        self._t0 = time.perf_counter()
        yy, xx = np.mgrid[0 : self.HALF_HEIGHT, 0 : self.WIDTH].astype(np.float32)
        self._xx = xx
        self._yy = yy

    def set_fault_active(self, active: bool) -> None:
        self._fault_active = bool(active)

    def read_raw_frame(self) -> np.ndarray:
        """Return (384, 256, 2) uint8 matching Windows CAP_PROP_CONVERT_RGB=0 P2 Pro output."""
        elapsed = time.perf_counter() - self._t0

        # Base PCB ambient temperature field (~28.5 C)
        temp_c = np.full((self.HALF_HEIGHT, self.WIDTH), 28.5, dtype=np.float32)
        # Subtle PCB warmth gradient
        temp_c += 1.5 * np.exp(
            -(((self._xx - 128.0) / 110.0) ** 2 + ((self._yy - 96.0) / 80.0) ** 2)
        )

        # U1 PMIC normal operating heat (~43.5 C when active, ~33 C when repaired)
        u1_peak = 16.0 if self._fault_active else 6.0
        # Map 16:9 coords (U1 ~ x=0.43, y=0.44) into 4:3 thermal plane
        u1_x, u1_y = 104.0, 84.0
        temp_c += u1_peak * np.exp(
            -(((self._xx - u1_x) / 20.0) ** 2 + ((self._yy - u1_y) / 18.0) ** 2)
        )

        # C104 shorted SMD capacitor hotspot (norm ~0.62, 0.625 -> thermal x~164, y~120)
        c104_x, c104_y = 164.0, 120.0
        if self._fault_active:
            osc = 4.5 * math.sin(elapsed * 1.4)
            c104_peak = 55.5 + osc  # ~84 C peak
            radius = 12.5
        else:
            c104_peak = 3.0  # Repaired: ~31.5 C
            radius = 10.0

        temp_c += c104_peak * np.exp(
            -(((self._xx - c104_x) / radius) ** 2 + ((self._yy - c104_y) / radius) ** 2)
        )

        # Realistic NETD sensor noise (~0.12 C)
        noise = np.random.normal(0.0, 0.12, size=temp_c.shape).astype(np.float32)
        temp_c += noise

        # Encode bottom half (192x256) as little-endian uint16: raw = (T_C + 273.15) * 64.0
        raw_u16 = np.clip((temp_c + 273.15) * 64.0, 0.0, 65535.0).astype("<u2")
        bottom_bytes = raw_u16.view(np.uint8).reshape(self.HALF_HEIGHT, self.WIDTH, 2)

        # Encode top half (192x256) as valid YUY2 preview bytes
        t_min = float(np.min(temp_c))
        t_max = float(np.max(temp_c))
        span = max(t_max - t_min, 1.0)
        y_plane = np.clip((temp_c - t_min) / span * 235.0 + 16.0, 16, 240).astype(np.uint8)
        uv_plane = np.full((self.HALF_HEIGHT, self.WIDTH), 128, dtype=np.uint8)
        top_bytes = np.stack([y_plane, uv_plane], axis=2)

        return np.vstack([top_bytes, bottom_bytes])
