"""Pure-logic SMD passive decoders, OCR fuzzy matcher, color-band resistor reader, and package estimator."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from itertools import combinations, product
import math
import re
from typing import Any, Optional

import cv2
import numpy as np

from services.component_db import (
    EIA96_BASE_VALUES,
    EIA96_MULTIPLIERS,
    format_ohms_si,
    normalize_marking,
)


@dataclass
class PassiveInterpretation:
    component_type: str  # "Resistor", "Capacitor", "Inductor"
    raw_code: str
    formatted_value: str
    numeric_value: float
    unit: str
    tolerance: str = ""
    scheme: str = ""
    confidence: float = 0.85
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _format_capacitance_pf(value_pf: float) -> str:
    if value_pf >= 1_000_000.0:
        uf = value_pf / 1_000_000.0
        return f"{uf:g} µF"
    if value_pf >= 1_000.0:
        nf = value_pf / 1_000.0
        if nf >= 100.0:
            return f"{nf:g} nF ({nf / 1000.0:g} µF)"
        return f"{nf:g} nF"
    return f"{value_pf:g} pF"


def _format_inductance_uh(value_uh: float) -> str:
    if value_uh >= 1_000.0:
        return f"{value_uh / 1_000.0:g} mH"
    return f"{value_uh:g} µH"


def decode_smd_resistor(code: str) -> Optional[PassiveInterpretation]:
    """Decode SMD resistor markings (0-ohm jumper, R/K/M, 3-digit, 4-digit, EIA-96)."""
    raw = str(code or "").strip().upper().replace("Ω", "R")
    clean = re.sub(r"[^A-Z0-9.]", "", raw)
    if not clean:
        return None

    # 1. Zero-ohm jumpers
    if clean in ("0", "00", "000", "0000", "0R0", "0R00", "R0", "R00"):
        return PassiveInterpretation(
            component_type="Resistor",
            raw_code=raw,
            formatted_value="0 Ω (Jumper)",
            numeric_value=0.0,
            unit="Ω",
            tolerance="Jumper",
            scheme="0-Ohm Jumper",
            confidence=0.98,
        )

    # 2. R / K / M radix notation (e.g. 4R7, R010, R22, 4K7, 1M2, 47R, 10R0)
    m = re.fullmatch(r"(\d*)([RKM])(\d*)", clean)
    if m:
        left, letter, right = m.groups()
        if left or right:
            mult = {"R": 1.0, "K": 1_000.0, "M": 1_000_000.0}[letter]
            num_str = f"{left or '0'}.{right or '0'}"
            val_ohm = float(num_str) * mult
            tol = "±1%" if len(clean) >= 4 else "±5%"
            return PassiveInterpretation(
                component_type="Resistor",
                raw_code=raw,
                formatted_value=f"{format_ohms_si(val_ohm)} ({tol})",
                numeric_value=val_ohm,
                unit="Ω",
                tolerance=tol,
                scheme=f"{letter}-Notation",
                confidence=0.95,
            )

    # 3. EIA-96 1% precision marking: 2 digits (01..96) + multiplier letter
    m_eia = re.fullmatch(r"(\d{2})([ZYRXSABHCDFE])", clean)
    if m_eia:
        idx = int(m_eia.group(1))
        m_code = m_eia.group(2)
        if 1 <= idx <= 96 and m_code in EIA96_MULTIPLIERS:
            base = EIA96_BASE_VALUES[idx - 1]
            val_ohm = base * EIA96_MULTIPLIERS[m_code]
            return PassiveInterpretation(
                component_type="Resistor",
                raw_code=raw,
                formatted_value=f"{format_ohms_si(val_ohm)} (±1%)",
                numeric_value=val_ohm,
                unit="Ω",
                tolerance="±1%",
                scheme="EIA-96",
                confidence=0.97,
                notes=f"Base {base} × {EIA96_MULTIPLIERS[m_code]:g}",
            )

    # 4. Standard 3-digit (2 sig + 10^exp)
    if re.fullmatch(r"\d{3}", clean):
        sig = int(clean[:2])
        exp = int(clean[2])
        if exp <= 8:
            val_ohm = sig * (10.0 ** exp)
            return PassiveInterpretation(
                component_type="Resistor",
                raw_code=raw,
                formatted_value=f"{format_ohms_si(val_ohm)} (±5%)",
                numeric_value=val_ohm,
                unit="Ω",
                tolerance="±5%",
                scheme="3-Digit SMD",
                confidence=0.90,
            )

    # 5. Precision 4-digit (3 sig + 10^exp)
    if re.fullmatch(r"\d{4}", clean):
        sig = int(clean[:3])
        exp = int(clean[3])
        if exp <= 7:
            val_ohm = sig * (10.0 ** exp)
            return PassiveInterpretation(
                component_type="Resistor",
                raw_code=raw,
                formatted_value=f"{format_ohms_si(val_ohm)} (±1%)",
                numeric_value=val_ohm,
                unit="Ω",
                tolerance="±1%",
                scheme="4-Digit SMD",
                confidence=0.92,
            )

    return None


_TANTALUM_VOLT_MAP: dict[str, str] = {
    "G": "4V",
    "J": "6.3V",
    "A": "10V",
    "C": "16V",
    "D": "20V",
    "E": "25V",
    "V": "35V",
    "T": "50V",
}


def decode_smd_capacitor(code: str) -> Optional[PassiveInterpretation]:
    """Decode SMD ceramic/tantalum/electrolytic capacitor markings."""
    raw = str(code or "").strip()
    upper = raw.upper()
    if not upper:
        return None

    # Electrolytic explicit format (e.g. "100u/16V", "47uF 25V", "220u 10V")
    m_elec = re.search(r"(\d+(?:\.\d+)?)\s*(U|UF|ΜF|NF|PF)\s*[/\s,-]*(\d+(?:\.\d+)?\s*V)?", upper)
    if m_elec:
        val = float(m_elec.group(1))
        unit_tok = m_elec.group(2)
        volt = (m_elec.group(3) or "").replace(" ", "")
        if unit_tok in ("U", "UF", "ΜF"):
            val_pf = val * 1_000_000.0
        elif unit_tok == "NF":
            val_pf = val * 1_000.0
        else:
            val_pf = val
        v_suffix = f" / {volt}" if volt else ""
        return PassiveInterpretation(
            component_type="Capacitor",
            raw_code=raw,
            formatted_value=f"{_format_capacitance_pf(val_pf)}{v_suffix}",
            numeric_value=val_pf,
            unit="pF",
            scheme="Electrolytic Label",
            confidence=0.94,
        )

    clean = re.sub(r"[^A-Z0-9]", "", upper)

    # Tantalum 3-digit + voltage code letter (e.g. 106A -> 10 uF / 10V)
    m_tant = re.fullmatch(r"(\d{3})([GJACDEVT])", clean)
    if m_tant:
        digits, v_code = m_tant.groups()
        sig = int(digits[:2])
        exp = int(digits[2])
        if exp <= 7:
            val_pf = sig * (10.0 ** exp)
            volt_s = _TANTALUM_VOLT_MAP[v_code]
            return PassiveInterpretation(
                component_type="Capacitor",
                raw_code=raw,
                formatted_value=f"{_format_capacitance_pf(val_pf)} / {volt_s}",
                numeric_value=val_pf,
                unit="pF",
                tolerance="Tantalum",
                scheme="Tantalum EIA",
                confidence=0.93,
            )

    # 3-digit pF code (e.g. 104 -> 100 nF)
    if re.fullmatch(r"\d{3}", clean):
        sig = int(clean[:2])
        exp = int(clean[2])
        if sig > 0 and exp <= 7:
            val_pf = sig * (10.0 ** exp)
            return PassiveInterpretation(
                component_type="Capacitor",
                raw_code=raw,
                formatted_value=_format_capacitance_pf(val_pf),
                numeric_value=val_pf,
                unit="pF",
                scheme="3-Digit EIA (pF)",
                confidence=0.80,
            )

    # R-notation pF (e.g. 4R7 -> 4.7 pF)
    m_r = re.fullmatch(r"(\d*)R(\d+)", clean)
    if m_r:
        left, right = m_r.groups()
        val_pf = float(f"{left or '0'}.{right}")
        return PassiveInterpretation(
            component_type="Capacitor",
            raw_code=raw,
            formatted_value=_format_capacitance_pf(val_pf),
            numeric_value=val_pf,
            unit="pF",
            scheme="R-Notation (pF)",
            confidence=0.68,
        )

    return None


def decode_smd_inductor(code: str) -> Optional[PassiveInterpretation]:
    """Decode SMD power inductor markings (e.g. 4R7 -> 4.7 µH, 100 -> 10 µH, 101 -> 100 µH)."""
    clean = normalize_marking(code)
    if not clean:
        return None

    m_r = re.fullmatch(r"(\d*)R(\d+)", clean)
    if m_r:
        left, right = m_r.groups()
        val_uh = float(f"{left or '0'}.{right}")
        return PassiveInterpretation(
            component_type="Inductor",
            raw_code=code,
            formatted_value=_format_inductance_uh(val_uh),
            numeric_value=val_uh,
            unit="µH",
            scheme="R-Notation (µH)",
            confidence=0.82,
        )

    if re.fullmatch(r"\d{3}", clean):
        sig = int(clean[:2])
        exp = int(clean[2])
        if sig > 0 and exp <= 5:
            val_uh = sig * (10.0 ** exp)
            return PassiveInterpretation(
                component_type="Inductor",
                raw_code=code,
                formatted_value=_format_inductance_uh(val_uh),
                numeric_value=val_uh,
                unit="µH",
                scheme="3-Digit (µH)",
                confidence=0.72,
            )
    return None


def decode_passive_code(code: str) -> list[PassiveInterpretation]:
    """Return all plausible passive interpretations sorted by confidence."""
    results: list[PassiveInterpretation] = []
    for fn in (decode_smd_resistor, decode_smd_capacitor, decode_smd_inductor):
        res = fn(code)
        if res is not None:
            results.append(res)
    results.sort(key=lambda item: -item.confidence)
    return results


_OCR_CONFUSION_MAP: dict[str, tuple[str, ...]] = {
    "0": ("O", "D", "Q"),
    "O": ("0", "D"),
    "1": ("I", "L", "T"),
    "I": ("1", "L"),
    "L": ("1", "I"),
    "5": ("S",),
    "S": ("5",),
    "8": ("B",),
    "B": ("8", "3"),
    "2": ("Z",),
    "Z": ("2",),
    "6": ("G",),
    "G": ("6",),
    "U": ("V",),
    "V": ("U",),
}


def generate_ocr_fuzzy_variants(code: str, max_variants: int = 32) -> list[str]:
    """Generate OCR confusion-matrix variants ordered by edit distance (1-char then 2-char)."""
    norm = normalize_marking(code)
    if not norm or len(norm) > 14:
        return []

    seen: set[str] = {norm}
    ordered: list[str] = []

    ambiguous_positions = [
        (idx, _OCR_CONFUSION_MAP[ch])
        for idx, ch in enumerate(norm)
        if ch in _OCR_CONFUSION_MAP
    ]

    # 1-character substitutions first
    for idx, alts in ambiguous_positions:
        for alt in alts:
            cand = norm[:idx] + alt + norm[idx + 1 :]
            if cand not in seen:
                seen.add(cand)
                ordered.append(cand)
                if len(ordered) >= max_variants:
                    return ordered

    # 2-character substitutions second
    for (i1, alts1), (i2, alts2) in combinations(ambiguous_positions, 2):
        for a1, a2 in product(alts1, alts2):
            chars = list(norm)
            chars[i1] = a1
            chars[i2] = a2
            cand = "".join(chars)
            if cand not in seen:
                seen.add(cand)
                ordered.append(cand)
                if len(ordered) >= max_variants:
                    return ordered

    return ordered


# ---- Modular Color-Band Resistor Reader ----

@dataclass
class ColorBandResult:
    bands: list[str]
    resistance_ohm: float
    formatted_value: str
    tolerance_pct: Optional[float]
    confidence: float
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_COLOR_DIGIT: dict[str, int] = {
    "black": 0,
    "brown": 1,
    "red": 2,
    "orange": 3,
    "yellow": 4,
    "green": 5,
    "blue": 6,
    "violet": 7,
    "grey": 8,
    "white": 9,
}

_COLOR_MULTIPLIER: dict[str, float] = {
    "black": 1.0,
    "brown": 10.0,
    "red": 100.0,
    "orange": 1_000.0,
    "yellow": 10_000.0,
    "green": 100_000.0,
    "blue": 1_000_000.0,
    "violet": 10_000_000.0,
    "grey": 100_000_000.0,
    "white": 1_000_000_000.0,
    "gold": 0.1,
    "silver": 0.01,
}

_COLOR_TOLERANCE: dict[str, float] = {
    "brown": 1.0,
    "red": 2.0,
    "green": 0.5,
    "blue": 0.25,
    "violet": 0.1,
    "grey": 0.05,
    "gold": 5.0,
    "silver": 10.0,
}

_COLOR_TR_LABELS: dict[str, str] = {
    "black": "Siyah",
    "brown": "Kahverengi",
    "red": "Kırmızı",
    "orange": "Turuncu",
    "yellow": "Sarı",
    "green": "Yeşil",
    "blue": "Mavi",
    "violet": "Mor",
    "grey": "Gri",
    "white": "Beyaz",
    "gold": "Altın",
    "silver": "Gümüş",
}

# Reference CIE-LAB centroids in OpenCV uint8 LAB space (L:0..255, a:0..255, b:0..255)
_LAB_PROTOTYPES: dict[str, tuple[float, float, float]] = {
    "black": (24.0, 128.0, 128.0),
    "brown": (72.0, 146.0, 152.0),
    "red": (118.0, 186.0, 168.0),
    "orange": (162.0, 168.0, 188.0),
    "yellow": (220.0, 122.0, 204.0),
    "green": (132.0, 82.0, 158.0),
    "blue": (108.0, 134.0, 74.0),
    "violet": (95.0, 165.0, 92.0),
    "grey": (138.0, 128.0, 128.0),
    "white": (238.0, 128.0, 128.0),
    "gold": (175.0, 134.0, 178.0),
    "silver": (192.0, 128.0, 129.0),
}


class ResistorColorReader:
    """Modular OpenCV HSV+CIE-LAB 4-band and 5-band axial resistor color decoder."""

    @staticmethod
    def _classify_color(bgr_pixel: np.ndarray) -> tuple[str, float]:
        patch = bgr_pixel.reshape(1, 1, 3).astype(np.uint8)
        lab = cv2.cvtColor(patch, cv2.COLOR_BGR2LAB)[0, 0].astype(float)
        hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)[0, 0].astype(float)
        h, s, v = hsv[0], hsv[1], hsv[2]
        l_val, a_val, b_val = lab[0], lab[1], lab[2]

        # Achromatic rules first (black / grey / silver / white)
        if v < 52 and s < 95:
            return "black", 0.90
        if s < 36:
            if v > 215:
                return "white", 0.85
            if v > 160:
                return "silver", 0.80
            if v > 85:
                return "grey", 0.82
            return "black", 0.80

        # Hue-assisted refinement for chromatic colors
        best_name = "brown"
        best_dist = 1e9
        for name, (pl, pa, pb) in _LAB_PROTOTYPES.items():
            dist = math.sqrt((l_val - pl) ** 2 + 1.35 * (a_val - pa) ** 2 + 1.35 * (b_val - pb) ** 2)
            # Disambiguate gold vs yellow vs brown vs orange using HSV
            if name == "gold" and not (14 <= h <= 30 and 75 <= s <= 210 and 110 <= v <= 215):
                dist += 25.0
            if name == "yellow" and h >= 22 and s >= 120 and v >= 180:
                dist -= 10.0
            if name == "red" and (h <= 7 or h >= 168) and s >= 110:
                dist -= 12.0
            if name == "orange" and 8 <= h <= 18 and s >= 130 and v >= 150:
                dist -= 12.0
            if name == "brown" and (h <= 18) and v < 145:
                dist -= 10.0
            if dist < best_dist:
                best_dist = dist
                best_name = name

        conf = max(0.35, min(0.96, 1.0 - (best_dist / 130.0)))
        return best_name, conf

    @staticmethod
    def decode_bands(bands: list[str]) -> Optional[ColorBandResult]:
        """Decode an ordered 4-band or 5-band list (choosing forward or reverse orientation)."""
        n = len(bands)
        if n not in (4, 5):
            return None

        def _try_order(seq: list[str]) -> Optional[ColorBandResult]:
            tol_color = seq[-1]
            if tol_color not in _COLOR_TOLERANCE:
                return None
            mult_color = seq[-2]
            if mult_color not in _COLOR_MULTIPLIER:
                return None
            digits = seq[:-2]
            if any(d not in _COLOR_DIGIT for d in digits):
                return None
            if digits[0] == "black":
                return None
            sig = 0
            for d in digits:
                sig = sig * 10 + _COLOR_DIGIT[d]
            ohm = sig * _COLOR_MULTIPLIER[mult_color]
            tol = _COLOR_TOLERANCE[tol_color]
            tr_names = " - ".join(_COLOR_TR_LABELS.get(b, b) for b in seq)
            return ColorBandResult(
                bands=list(seq),
                resistance_ohm=ohm,
                formatted_value=f"{format_ohms_si(ohm)} (±{tol:g}%)",
                tolerance_pct=tol,
                confidence=0.88,
                notes=f"{n}-Bant: {tr_names}",
            )

        fwd = _try_order(bands)
        rev = _try_order(list(reversed(bands)))
        if fwd and not rev:
            return fwd
        if rev and not fwd:
            return rev
        if fwd and rev:
            # Prefer orientation ending in gold or silver tolerance band
            if fwd.bands[-1] in ("gold", "silver"):
                return fwd
            if rev.bands[-1] in ("gold", "silver"):
                return rev
            return fwd
        return None

    def read_roi(self, roi_bgr: np.ndarray, band_count: int = 0) -> Optional[ColorBandResult]:
        """Detect and decode axial resistor color bands from an ROI image."""
        if roi_bgr is None or roi_bgr.size == 0:
            return None
        img = roi_bgr
        h, w = img.shape[:2]
        if h > w:
            img = cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
            h, w = img.shape[:2]
        if w < 24 or h < 12:
            return None

        # Central horizontal strip (avoids background board edges and top/bottom glare)
        y0 = int(h * 0.30)
        y1 = max(y0 + 2, int(h * 0.70))
        x0 = int(w * 0.08)
        x1 = max(x0 + 8, int(w * 0.92))
        strip = img[y0:y1, x0:x1]
        if strip.size == 0:
            return None

        # Median BGR across vertical axis suppresses specular glare lines
        col_bgr = np.median(strip, axis=0).astype(np.uint8)  # shape (W', 3)
        col_lab = cv2.cvtColor(col_bgr.reshape(1, -1, 3), cv2.COLOR_BGR2LAB)[0].astype(float)

        # Estimate dominant resistor body color via column median LAB
        body_lab = np.median(col_lab, axis=0)
        delta_e = np.linalg.norm(col_lab - body_lab, axis=1)

        # Dynamic threshold to isolate painted bands from body
        thr = max(16.0, float(np.percentile(delta_e, 62)) * 0.85)
        mask = delta_e > thr

        # Morphological 1D cleanup: close tiny gaps, drop thin noise
        sw = len(mask)
        min_band_w = max(2, sw // 65)
        merge_gap = max(1, sw // 90)

        segments: list[tuple[int, int]] = []
        in_seg = False
        seg_start = 0
        for idx, active in enumerate(mask):
            if active and not in_seg:
                in_seg = True
                seg_start = idx
            elif not active and in_seg:
                in_seg = False
                segments.append((seg_start, idx - 1))
        if in_seg:
            segments.append((seg_start, sw - 1))

        # Merge nearby segments
        merged: list[tuple[int, int]] = []
        for s, e in segments:
            if merged and (s - merged[-1][1]) <= merge_gap:
                merged[-1] = (merged[-1][0], e)
            else:
                merged.append((s, e))

        valid_segs = [(s, e) for (s, e) in merged if (e - s + 1) >= min_band_w]
        if band_count in (4, 5) and len(valid_segs) > band_count:
            # Keep strongest delta_e segments ordered left-to-right
            scored = sorted(
                valid_segs,
                key=lambda se: float(np.mean(delta_e[se[0] : se[1] + 1])) * (se[1] - se[0] + 1),
                reverse=True,
            )[:band_count]
            valid_segs = sorted(scored, key=lambda se: se[0])
        elif band_count == 0 and len(valid_segs) > 5:
            scored = sorted(
                valid_segs,
                key=lambda se: float(np.mean(delta_e[se[0] : se[1] + 1])) * (se[1] - se[0] + 1),
                reverse=True,
            )[:5]
            valid_segs = sorted(scored, key=lambda se: se[0])

        if len(valid_segs) not in (4, 5):
            return None

        bands: list[str] = []
        confs: list[float] = []
        for s, e in valid_segs:
            med_bgr = np.median(col_bgr[s : e + 1], axis=0).astype(np.uint8)
            c_name, c_conf = self._classify_color(med_bgr)
            bands.append(c_name)
            confs.append(c_conf)

        decoded = self.decode_bands(bands)
        if decoded is None:
            return None
        decoded.confidence = round(float(np.mean(confs)) * 0.95, 3)
        return decoded


# ---- Metric SMD Physical Package Estimator ----

@dataclass
class PackageEstimate:
    length_mm: float
    width_mm: float
    best_package: str
    candidates: list[str] = field(default_factory=list)
    confidence: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# Nominal body (length_mm, width_mm) footprints
_SMD_PACKAGE_DIMENSIONS_MM: dict[str, tuple[float, float]] = {
    "0402": (1.0, 0.5),
    "0603": (1.6, 0.8),
    "0805": (2.0, 1.25),
    "1206": (3.2, 1.6),
    "1210": (3.2, 2.5),
    "2512": (6.3, 3.2),
    "SOD-323": (1.7, 1.25),
    "SOD-123": (2.7, 1.6),
    "SOT-323": (2.1, 1.25),
    "SOT-23": (2.9, 1.6),
    "SOT-23-5": (2.9, 1.6),
    "SOT-23-6": (2.9, 1.6),
    "SOT-89": (4.5, 2.5),
    "SOT-223": (6.5, 3.5),
    "SMA": (4.3, 2.6),
    "SMB": (4.6, 3.6),
    "SMC": (6.9, 5.9),
    "SOIC-8": (4.9, 3.9),
    "SOIC-16": (9.9, 3.9),
    "TO-252": (6.6, 6.1),
}


def estimate_smd_package_from_roi(
    roi_bgr: np.ndarray,
    px_per_mm: Optional[float],
) -> Optional[PackageEstimate]:
    """Estimate SMD package footprint in mm using calibrated ruler px_per_mm."""
    if roi_bgr is None or roi_bgr.size == 0 or px_per_mm is None or px_per_mm <= 1.0:
        return None
    h, w = roi_bgr.shape[:2]
    if h < 16 or w < 16:
        return None

    gray = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    _, thresh_inv = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    _, thresh_pos = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

    roi_cx, roi_cy = w * 0.5, h * 0.5
    best_rect = None
    best_score = -1.0

    for mask in (thresh_inv, thresh_pos):
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
        cleaned = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
        contours, _ = cv2.findContours(cleaned, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for cnt in contours:
            area = cv2.contourArea(cnt)
            frac = area / float(w * h)
            if frac < 0.04 or frac > 0.88:
                continue
            rect = cv2.minAreaRect(cnt)
            (rcx, rcy), (rw, rh), _ = rect
            if rw < 6 or rh < 6:
                continue
            dist_center = math.hypot(rcx - roi_cx, rcy - roi_cy) / max(1.0, math.hypot(w, h))
            # Prefer centered contours of reasonable fill ratio
            score = frac * max(0.2, 1.0 - dist_center * 1.8)
            if score > best_score:
                best_score = score
                best_rect = (max(rw, rh), min(rw, rh))

    if best_rect is None:
        return None

    length_mm = round(best_rect[0] / float(px_per_mm), 2)
    width_mm = round(best_rect[1] / float(px_per_mm), 2)
    if length_mm < 0.4 or length_mm > 30.0:
        return None

    ranked: list[tuple[float, str]] = []
    for pkg, (pl, pw) in _SMD_PACKAGE_DIMENSIONS_MM.items():
        err = math.hypot((length_mm - pl) / max(0.5, pl), (width_mm - pw) / max(0.5, pw))
        ranked.append((err, pkg))
    ranked.sort(key=lambda item: item[0])

    best_err, best_pkg = ranked[0]
    candidates = [pkg for err, pkg in ranked[:4] if err < 0.45] or [best_pkg]
    conf = round(max(0.25, min(0.95, 1.0 - best_err)), 3)
    return PackageEstimate(
        length_mm=length_mm,
        width_mm=width_mm,
        best_package=best_pkg,
        candidates=candidates,
        confidence=conf,
    )
