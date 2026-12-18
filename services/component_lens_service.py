"""Decoupled ComponentLens recognition pipeline (preprocessing, lightweight OCR, decoders, OpenCode/AI Vision)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import threading
from typing import Any, Optional

import cv2
import numpy as np

from services.component_db import ComponentDatabase, normalize_marking
from services.component_decoders import (
    PackageEstimate,
    ResistorColorReader,
    decode_passive_code,
    estimate_smd_package_from_roi,
    generate_ocr_fuzzy_variants,
)
from services.vision_client import VisionClient
from utils.paths import component_scans_dir


def select_sharpest_frame(frames: list[np.ndarray]) -> Optional[np.ndarray]:
    """Select the sharpest frame from a burst using Laplacian variance."""
    valid = [f for f in frames if f is not None and f.size > 0]
    if not valid:
        return None
    if len(valid) == 1:
        return valid[0]
    best_frame = valid[0]
    best_score = -1.0
    for f in valid:
        gray = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) if f.ndim == 3 else f
        score = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        if score > best_score:
            best_score = score
            best_frame = f
    return best_frame


def rotate_image(img: np.ndarray, rotation_deg: int) -> np.ndarray:
    """Rotate image by 0, 90, 180, or 270 degrees clockwise."""
    deg = int(rotation_deg) % 360
    if deg == 90:
        return cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
    if deg == 180:
        return cv2.rotate(img, cv2.ROTATE_180)
    if deg == 270:
        return cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return img


def build_preprocess_variants(roi_bgr: np.ndarray) -> dict[str, np.ndarray]:
    """Generate lightweight contrast/glare-reduction variants for laser-etched SMD OCR."""
    if roi_bgr.ndim == 3:
        gray = cv2.cvtColor(roi_bgr, cv2.COLOR_BGR2GRAY)
    else:
        gray = roi_bgr.copy()

    # Upscale small crops so tiny 0402/SOT-23 fonts hit OCR comfortably
    h, w = gray.shape[:2]
    if max(h, w) < 260:
        scale = min(3.0, 260.0 / float(max(1, max(h, w))))
        gray = cv2.resize(
            gray,
            (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
            interpolation=cv2.INTER_CUBIC,
        )

    clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8)).apply(gray)
    blur = cv2.GaussianBlur(clahe, (0, 0), 1.4)
    clahe_unsharp = cv2.addWeighted(clahe, 1.65, blur, -0.65, 0)

    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))
    tophat_raw = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, kernel)
    tophat_norm = cv2.normalize(tophat_raw, None, 0, 255, cv2.NORM_MINMAX)
    tophat = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8)).apply(tophat_norm)

    inverted_clahe = cv2.bitwise_not(clahe_unsharp)

    return {
        "clahe_unsharp": cv2.cvtColor(clahe_unsharp, cv2.COLOR_GRAY2BGR),
        "tophat": cv2.cvtColor(tophat, cv2.COLOR_GRAY2BGR),
        "inverted_clahe": cv2.cvtColor(inverted_clahe, cv2.COLOR_GRAY2BGR),
    }


def _extract_smd_tokens(raw_texts: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """Split OCR lines into clean SMD candidate tokens (2..14 chars) with confidence."""
    scored: dict[str, float] = {}
    for text, conf in raw_texts:
        cleaned = str(text or "").strip().upper()
        if not cleaned:
            continue
        # Whole line compact form (e.g. "AMS1117 3.3" -> "AMS1117-3.3")
        compact = re.sub(r"\s+", "", cleaned)
        if 2 <= len(compact) <= 16 and re.search(r"[A-Z0-9]", compact):
            scored[compact] = max(scored.get(compact, 0.0), float(conf))
        for tok in re.split(r"[\s,;/|]+", cleaned):
            tok_clean = re.sub(r"^[^A-Z0-9]+|[^A-Z0-9]+$", "", tok)
            if 2 <= len(tok_clean) <= 14 and re.search(r"[A-Z0-9]", tok_clean):
                scored[tok_clean] = max(scored.get(tok_clean, 0.0), float(conf))
    return sorted(scored.items(), key=lambda kv: (-kv[1], -len(kv[0])))


class _RapidOcrEngine:
    """Lazy-loaded RapidOCR ONNX engine (thread-safe, optional dependency)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ocr: Any = None
        self._init_attempted = False
        self._available = False
        self._error = ""

    def is_available(self) -> bool:
        if self._init_attempted:
            return self._available
        try:
            import rapidocr_onnxruntime  # noqa: F401
            return True
        except ImportError:
            return False

    @property
    def last_error(self) -> str:
        return self._error

    def _ensure_loaded(self) -> bool:
        with self._lock:
            if self._init_attempted:
                return self._available
            self._init_attempted = True
            try:
                from rapidocr_onnxruntime import RapidOCR

                self._ocr = RapidOCR()
                self._available = True
            except Exception as exc:
                self._available = False
                self._error = str(exc)
            return self._available

    def read_texts(self, img_bgr: np.ndarray) -> list[tuple[str, float]]:
        if not self._ensure_loaded() or self._ocr is None:
            return []
        try:
            result, _ = self._ocr(img_bgr)
        except Exception:
            return []
        if not result:
            return []
        out: list[tuple[str, float]] = []
        for entry in result:
            # RapidOCR item format: [box, text, score]
            if isinstance(entry, (list, tuple)) and len(entry) >= 3:
                txt = str(entry[1] or "").strip()
                try:
                    score = float(entry[2])
                except (TypeError, ValueError):
                    score = 0.0
                if txt:
                    out.append((txt, score))
        return out


@dataclass
class ComponentAnalysisResult:
    timestamp: str
    mode: str
    source: str
    detected_code: str = ""
    ocr_candidates: list[str] = field(default_factory=list)
    confidence: float = 0.0
    matches: list[dict[str, Any]] = field(default_factory=list)
    passive_interpretations: list[dict[str, Any]] = field(default_factory=list)
    color_band_result: Optional[dict[str, Any]] = None
    package_estimate: Optional[dict[str, Any]] = None
    measured_temp_c: Optional[float] = None
    thermal_status: str = "UNKNOWN"
    thermal_note: str = ""
    rotation_deg: int = 0
    notes: str = ""
    error: str = ""
    preprocessed_preview_bgr: Optional[np.ndarray] = field(default=None, repr=False)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("preprocessed_preview_bgr", None)
        return d

    def format_report_note(self, selected_index: int = 0) -> str:
        """Build a concise Turkish repair report summary line for F12 PDF reports."""
        parts: list[str] = []
        if self.matches:
            idx = max(0, min(len(self.matches) - 1, int(selected_index)))
            m = self.matches[idx]
            code = m.get("marking_code") or self.detected_code or "-"
            part = m.get("part_number") or "-"
            pkg = m.get("package") or ""
            cat = m.get("category") or ""
            parts.append(f"[ComponentLens] {code} -> {part} ({pkg}, {cat})")
            pinout = str(m.get("pinout_text") or "").strip()
            if pinout:
                parts.append(f"Pinout: {pinout}")
        elif self.color_band_result:
            cb = self.color_band_result
            parts.append(
                f"[ComponentLens] Renk Bantlı Direnç: {cb.get('formatted_value', '-')}"
            )
        elif self.passive_interpretations:
            p0 = self.passive_interpretations[0]
            parts.append(
                f"[ComponentLens] {self.detected_code or '-'} -> "
                f"{p0.get('component_type')}: {p0.get('formatted_value')}"
            )
        else:
            parts.append(f"[ComponentLens] Kod: {self.detected_code or 'Tespit yok'}")

        if self.measured_temp_c is not None:
            parts.append(f"Sıcaklık: {self.measured_temp_c:.1f} °C ({self.thermal_status})")
        return " | ".join(parts)


def evaluate_thermal_status(
    measured_temp_c: Optional[float],
    matches: list[dict[str, Any]],
) -> tuple[str, str]:
    """Compare measured ROI temperature against component Tj_max rating."""
    if measured_temp_c is None:
        return "UNKNOWN", "Termal veri yok"
    tj_max: Optional[float] = None
    if matches:
        specs = matches[0].get("specs") or {}
        if isinstance(specs, dict) and specs.get("tj_max_c") is not None:
            try:
                tj_max = float(specs["tj_max_c"])
            except (TypeError, ValueError):
                tj_max = None

    critical_thr = min(90.0, tj_max - 20.0) if tj_max is not None else 85.0
    warm_thr = min(65.0, critical_thr - 18.0)

    if measured_temp_c >= critical_thr:
        suffix = f" (Tj_max: {tj_max:.0f} °C)" if tj_max is not None else ""
        return "CRITICAL_OVERHEAT", f"AŞIRI ISINMA: {measured_temp_c:.1f} °C{suffix}"
    if measured_temp_c >= warm_thr:
        return "WARM", f"Yüksek Sıcaklık: {measured_temp_c:.1f} °C"
    return "NORMAL", f"Normal: {measured_temp_c:.1f} °C"


class ComponentLensService:
    """Local-first component recognition service (zero PySide6 dependencies)."""

    def __init__(
        self,
        db: Optional[ComponentDatabase] = None,
        vision_client: Optional[VisionClient] = None,
    ) -> None:
        self.db = db if db is not None else ComponentDatabase()
        self.db.initialize_and_seed()
        self.vision_client = vision_client if vision_client is not None else VisionClient()
        self._ocr_engine = _RapidOcrEngine()
        self._color_reader = ResistorColorReader()
        self._last_result: Optional[ComponentAnalysisResult] = None

    @property
    def ocr_available(self) -> bool:
        return self._ocr_engine.is_available()

    @property
    def last_result(self) -> Optional[ComponentAnalysisResult]:
        return self._last_result

    def _resolve_code(
        self,
        code: str,
        pkg_hint: Optional[str],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        fuzzy = generate_ocr_fuzzy_variants(code, max_variants=24)
        matches = self.db.lookup_marking(code, package=pkg_hint, fuzzy_variants=fuzzy, limit=12)
        passives = [p.to_dict() for p in decode_passive_code(code)]
        return matches, passives

    def analyze_roi(
        self,
        roi_bgr: Optional[np.ndarray],
        mode: str = "AUTO",
        rotation_deg: int = 0,
        auto_rotate: bool = True,
        px_per_mm: Optional[float] = None,
        measured_temp_c: Optional[float] = None,
        manual_code: str = "",
        burst_frames: Optional[list[np.ndarray]] = None,
    ) -> ComponentAnalysisResult:
        """Analyze a cropped component ROI (or manual code) and enrich with DB/Thermal data."""
        ts = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

        best_roi = roi_bgr
        if burst_frames:
            picked = select_sharpest_frame(burst_frames)
            if picked is not None:
                best_roi = picked

        if best_roi is not None and best_roi.size > 0:
            best_roi = rotate_image(best_roi, rotation_deg)

        pkg_est: Optional[PackageEstimate] = (
            estimate_smd_package_from_roi(best_roi, px_per_mm)
            if best_roi is not None and best_roi.size > 0
            else None
        )
        pkg_hint = pkg_est.best_package if pkg_est is not None else None

        preview_bgr: Optional[np.ndarray] = None
        if best_roi is not None and best_roi.size > 0:
            variants = build_preprocess_variants(best_roi)
            preview_bgr = variants["clahe_unsharp"]
        else:
            variants = {}

        # 1. Manual code lookup fast-path
        manual_clean = str(manual_code or "").strip()
        if manual_clean:
            matches, passives = self._resolve_code(manual_clean, pkg_hint)
            t_status, t_note = evaluate_thermal_status(measured_temp_c, matches)
            res = ComponentAnalysisResult(
                timestamp=ts,
                mode=mode,
                source="MANUAL",
                detected_code=manual_clean.upper(),
                ocr_candidates=[manual_clean.upper()],
                confidence=1.0,
                matches=matches,
                passive_interpretations=passives,
                package_estimate=pkg_est.to_dict() if pkg_est else None,
                measured_temp_c=measured_temp_c,
                thermal_status=t_status,
                thermal_note=t_note,
                rotation_deg=int(rotation_deg) % 360,
                preprocessed_preview_bgr=preview_bgr,
                notes="Manuel kod sorgusu.",
            )
            self._last_result = res
            return res

        if best_roi is None or best_roi.size == 0:
            res = ComponentAnalysisResult(
                timestamp=ts,
                mode=mode,
                source="LOCAL_OCR",
                error="ROI görüntüsü boş.",
            )
            self._last_result = res
            return res

        # 2. Color-band resistor explicit mode
        if mode == "COLOR_RESISTOR":
            cb = self._color_reader.read_roi(best_roi)
            t_status, t_note = evaluate_thermal_status(measured_temp_c, [])
            res = ComponentAnalysisResult(
                timestamp=ts,
                mode=mode,
                source="COLOR_BAND",
                detected_code=cb.formatted_value if cb else "",
                confidence=cb.confidence if cb else 0.0,
                color_band_result=cb.to_dict() if cb else None,
                package_estimate=pkg_est.to_dict() if pkg_est else None,
                measured_temp_c=measured_temp_c,
                thermal_status=t_status,
                thermal_note=t_note,
                rotation_deg=int(rotation_deg) % 360,
                preprocessed_preview_bgr=preview_bgr,
                notes=cb.notes if cb else "Renk bandı net ayrıştırılamadı.",
            )
            self._last_result = res
            return res

        # 3. Local OCR (RapidOCR ONNX) across preprocessing variants and optional 4-way rotation
        all_tokens: list[tuple[str, float, np.ndarray]] = []
        best_code = ""
        best_conf = 0.0
        best_matches: list[dict[str, Any]] = []
        best_passives: list[dict[str, Any]] = []
        best_score = -1.0
        chosen_preview = preview_bgr

        def _evaluate_tokens(tokens: list[tuple[str, float]], vis: np.ndarray) -> bool:
            nonlocal best_code, best_conf, best_matches, best_passives, best_score, chosen_preview
            for tok, conf in tokens:
                all_tokens.append((tok, conf, vis))
                matches, passives = self._resolve_code(tok, pkg_hint)
                # Rank: DB exact/fuzzy hit > passive hit > raw OCR token
                if matches:
                    top_m_score = float(matches[0].get("match_score", 0.7))
                    rank_score = 2.0 + top_m_score * 0.6 + conf * 0.4
                elif passives:
                    rank_score = 1.4 + float(passives[0].get("confidence", 0.8)) * 0.4 + conf * 0.3
                else:
                    rank_score = conf * 0.8

                if rank_score > best_score:
                    best_score = rank_score
                    best_code = tok
                    best_conf = conf
                    best_matches = matches
                    best_passives = passives
                    chosen_preview = vis
                # Early exit when we found a strong DB or passive hit
                if (matches and float(matches[0].get("match_score", 0)) >= 0.94 and conf >= 0.70) or (
                    mode == "PASSIVE" and passives and conf >= 0.75
                ):
                    return True
            return False

        if self._ocr_engine.is_available():
            # Pass 1: base orientation on clahe_unsharp + tophat
            for key in ("clahe_unsharp", "tophat", "inverted_clahe"):
                img_var = variants[key]
                raw = self._ocr_engine.read_texts(img_var)
                tokens = _extract_smd_tokens(raw)
                if _evaluate_tokens(tokens, img_var):
                    break

            # Pass 2: try 90/180/270 rotations on clahe_unsharp if no strong DB/passive hit yet
            if auto_rotate and not best_matches and not best_passives:
                for extra_deg in (90, 180, 270):
                    rot_var = rotate_image(variants["clahe_unsharp"], extra_deg)
                    raw = self._ocr_engine.read_texts(rot_var)
                    tokens = _extract_smd_tokens(raw)
                    if _evaluate_tokens(tokens, rot_var):
                        break

        # 4. In AUTO mode, check passive color-band reader if OCR found no match
        cb_dict: Optional[dict[str, Any]] = None
        source = "PASSIVE_DECODER" if (best_passives and not best_matches) else "LOCAL_OCR"
        notes = ""
        if mode == "AUTO" and not best_matches and not best_passives and not best_code:
            cb = self._color_reader.read_roi(best_roi)
            if cb is not None:
                cb_dict = cb.to_dict()
                best_code = cb.formatted_value
                best_conf = cb.confidence
                source = "COLOR_BAND"
                notes = cb.notes

        if not self._ocr_engine.is_available() and not best_code and cb_dict is None:
            notes = (
                "Yerel OCR motoru (rapidocr-onnxruntime) yüklü değil; "
                "manuel kod girebilir veya 'AI ile Yorumla' butonunu kullanabilirsiniz."
            )

        dedup_cands = list(dict.fromkeys([t for t, _, _ in all_tokens]))[:10]
        t_status, t_note = evaluate_thermal_status(measured_temp_c, best_matches)
        res = ComponentAnalysisResult(
            timestamp=ts,
            mode=mode,
            source=source,
            detected_code=best_code,
            ocr_candidates=dedup_cands,
            confidence=round(float(best_conf), 3),
            matches=best_matches,
            passive_interpretations=best_passives,
            color_band_result=cb_dict,
            package_estimate=pkg_est.to_dict() if pkg_est else None,
            measured_temp_c=measured_temp_c,
            thermal_status=t_status,
            thermal_note=t_note,
            rotation_deg=int(rotation_deg) % 360,
            preprocessed_preview_bgr=chosen_preview,
            notes=notes,
        )
        self._last_result = res
        return res

    def analyze_with_ai_vision(
        self,
        roi_bgr: Optional[np.ndarray],
        context_hint: str = "",
        measured_temp_c: Optional[float] = None,
        px_per_mm: Optional[float] = None,
        rotation_deg: int = 0,
        verified_code: str = "",
    ) -> ComponentAnalysisResult:
        """Send ROI (and/or technician-verified code) to AI Vision LLM and cross-reference SQLite."""
        ts = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        clean_verified = str(verified_code or "").strip()
        img = rotate_image(roi_bgr, rotation_deg) if roi_bgr is not None and roi_bgr.size > 0 else None
        pkg_est = estimate_smd_package_from_roi(img, px_per_mm) if img is not None and img.size > 0 else None
        pkg_hint = pkg_est.best_package if pkg_est is not None else None

        hint_parts = [context_hint] if context_hint else []
        if pkg_est is not None:
            hint_parts.append(
                f"Estimated physical size ~{pkg_est.length_mm}x{pkg_est.width_mm}mm ({pkg_est.best_package})"
            )
        if measured_temp_c is not None:
            hint_parts.append(f"Measured temperature {measured_temp_c:.1f} C")

        vres = self.vision_client.analyze_component_image(
            img,
            context_hint="; ".join(hint_parts),
            verified_code=clean_verified,
        )
        if not vres.ok:
            res = ComponentAnalysisResult(
                timestamp=ts,
                mode="AI_VISION",
                source="AI_VISION",
                detected_code=clean_verified,
                package_estimate=pkg_est.to_dict() if pkg_est else None,
                measured_temp_c=measured_temp_c,
                thermal_status=evaluate_thermal_status(measured_temp_c, [])[0],
                error=vres.error,
                rotation_deg=int(rotation_deg) % 360,
            )
            self._last_result = res
            return res

        final_marking = vres.marking_code or clean_verified or vres.part_number
        final_part = vres.part_number or clean_verified or vres.marking_code
        detected = clean_verified or final_marking or final_part

        ai_entry = {
            "marking_code": final_marking,
            "part_number": final_part,
            "category": vres.category or "AI Predicted Component",
            "package": vres.package or (pkg_hint or "Unknown"),
            "pinout_text": vres.pinout_text,
            "specs": vres.specs,
            "equivalents": vres.equivalents,
            "datasheet_url": "",
            "source": "AI_VISION",
            "match_score": round(vres.confidence, 3),
            "match_kind": "AI_VISION",
        }

        db_matches: list[dict[str, Any]] = []
        passives: list[dict[str, Any]] = []
        seen_db_keys: set[tuple[str, str]] = {
            (
                normalize_marking(str(ai_entry["part_number"])),
                normalize_marking(str(ai_entry["package"])),
            )
        }
        seen_passive_keys: set[tuple[str, str]] = set()
        for key in dict.fromkeys(k for k in (clean_verified, vres.marking_code, vres.part_number) if k):
            m_list, p_list = self._resolve_code(key, pkg_hint or vres.package)
            for m in m_list:
                mk = (
                    normalize_marking(str(m.get("part_number", ""))),
                    normalize_marking(str(m.get("package", ""))),
                )
                if mk not in seen_db_keys:
                    seen_db_keys.add(mk)
                    db_matches.append(m)
            for p in p_list:
                pk = (str(p.get("component_type", "")), str(p.get("formatted_value", "")))
                if pk not in seen_passive_keys:
                    seen_passive_keys.add(pk)
                    passives.append(p)

        merged_matches = [ai_entry] + db_matches
        t_status, t_note = evaluate_thermal_status(measured_temp_c, merged_matches)

        preview_bgr = build_preprocess_variants(img)["clahe_unsharp"] if img is not None and img.size > 0 else None
        candidates = [c for c in dict.fromkeys((clean_verified, vres.marking_code, vres.part_number)) if c]
        default_note = (
            f"AI yorumu (düzeltilen kod: {clean_verified})."
            if clean_verified
            else "AI Vision tahmini."
        )
        res = ComponentAnalysisResult(
            timestamp=ts,
            mode="AI_VISION",
            source="AI_VISION",
            detected_code=detected,
            ocr_candidates=candidates,
            confidence=round(vres.confidence, 3),
            matches=merged_matches,
            passive_interpretations=passives,
            package_estimate=pkg_est.to_dict() if pkg_est else None,
            measured_temp_c=measured_temp_c,
            thermal_status=t_status,
            thermal_note=t_note,
            rotation_deg=int(rotation_deg) % 360,
            preprocessed_preview_bgr=preview_bgr,
            notes=vres.notes or default_note,
        )
        self._last_result = res
        return res

    def learn_component(self, entry: dict[str, Any]) -> int:
        """Persist an AI-identified or technician-verified component into SQLite."""
        return self.db.upsert_marking(
            marking_code=str(entry.get("marking_code", "")).strip(),
            part_number=str(entry.get("part_number", "")).strip(),
            category=str(entry.get("category", "SMD Component")).strip(),
            package=str(entry.get("package", "Unknown")).strip(),
            pinout_text=str(entry.get("pinout_text", "")).strip(),
            specs=entry.get("specs") if isinstance(entry.get("specs"), dict) else {},
            equivalents=str(entry.get("equivalents", "")).strip(),
            datasheet_url=str(entry.get("datasheet_url", "")).strip(),
            source=str(entry.get("source", "AI_LEARNED")).strip() or "AI_LEARNED",
        )

    def save_scan_card(
        self,
        result: ComponentAnalysisResult,
        roi_bgr: Optional[np.ndarray],
        selected_index: int = 0,
        notes: str = "",
        output_dir: Optional[Path] = None,
    ) -> tuple[Path, Path, int]:
        """Save ROI PNG + technical JSON card to component_scans_dir and log in SQLite."""
        out_dir = Path(output_dir) if output_dir is not None else component_scans_dir()
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        slug = normalize_marking(result.detected_code or "SCAN")[:20] or "SCAN"

        img_path = out_dir / f"comp_{stamp}_{slug}.png"
        if roi_bgr is not None and roi_bgr.size > 0:
            ok, buf = cv2.imencode(".png", roi_bgr)
            if ok:
                img_path.write_bytes(buf.tobytes())

        matched_part = ""
        matched_pkg = ""
        if result.matches:
            idx = max(0, min(len(result.matches) - 1, int(selected_index)))
            matched_part = str(result.matches[idx].get("part_number", ""))
            matched_pkg = str(result.matches[idx].get("package", ""))
        elif result.passive_interpretations:
            matched_part = str(result.passive_interpretations[0].get("formatted_value", ""))
        elif result.color_band_result:
            matched_part = str(result.color_band_result.get("formatted_value", ""))

        payload = result.to_dict()
        payload["selected_index"] = selected_index
        payload["image_path"] = str(img_path)
        if notes:
            payload["technician_notes"] = notes

        json_path = out_dir / f"comp_{stamp}_{slug}.json"
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

        row_id = self.db.add_scan_history(
            detected_code=result.detected_code,
            matched_part_number=matched_part,
            source=result.source,
            image_path=str(img_path) if img_path.exists() else "",
            package=matched_pkg,
            confidence=result.confidence,
            temp_c=result.measured_temp_c,
            notes=notes or result.notes,
            payload=payload,
        )
        return img_path, json_path, row_id
