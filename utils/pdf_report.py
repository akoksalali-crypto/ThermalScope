"""Corporate Turkish UTF-8 PDF repair report generator using FPDF2."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
import json
from pathlib import Path
import re
from typing import Optional

import cv2
from fpdf import FPDF
import numpy as np

from utils.paths import reports_dir, resource_path


@dataclass
class ReportData:
    company_name: str = "ThermalScope Elektronik Servis"
    technician: str = ""
    customer_name: str = ""
    work_order_no: str = ""
    device_model: str = ""
    fault_description: str = ""
    repair_action: str = ""
    technician_notes: str = ""
    logo_path: str = ""
    before_image_bgr: Optional[np.ndarray] = None
    before_max_c: Optional[float] = None
    before_timestamp: str = ""
    after_image_bgr: Optional[np.ndarray] = None
    after_max_c: Optional[float] = None
    after_timestamp: str = ""
    include_thermal_curve: bool = False
    thermal_curve_image_bgr: Optional[np.ndarray] = None
    curve_t0_c: Optional[float] = None
    curve_peak_c: Optional[float] = None
    curve_peak_rate_c_per_s: Optional[float] = None
    curve_csv_text: str = ""


def _sanitize_slug(value: str, fallback: str = "RAPOR") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", value.strip()).strip("_")
    return cleaned[:48] or fallback


def _resolve_font_pair() -> tuple[Path, Path]:
    """Find a Unicode TTF regular/bold pair supporting Turkish and thermal symbols."""
    candidates = [
        (
            resource_path("assets/fonts/DejaVuSans.ttf"),
            resource_path("assets/fonts/DejaVuSans-Bold.ttf"),
        ),
        (
            Path(r"C:\Windows\Fonts\segoeui.ttf"),
            Path(r"C:\Windows\Fonts\segoeuib.ttf"),
        ),
        (
            Path(r"C:\Windows\Fonts\arial.ttf"),
            Path(r"C:\Windows\Fonts\arialbd.ttf"),
        ),
    ]
    for reg, bold in candidates:
        if reg.exists():
            return reg, bold if bold.exists() else reg
    raise FileNotFoundError(
        "UTF-8 destekli TTF font bulunamadı (assets/fonts/DejaVuSans.ttf veya Windows Fonts)."
    )


def _save_bgr_png(path: Path, image_bgr: np.ndarray) -> None:
    ok, buf = cv2.imencode(".png", image_bgr)
    if not ok:
        raise ValueError(f"PNG kodlanamadı: {path}")
    path.write_bytes(buf.tobytes())


def _fit_image_box(
    img_w: int, img_h: int, box_x: float, box_y: float, box_w: float, box_h: float
) -> tuple[float, float, float, float]:
    if img_w <= 0 or img_h <= 0:
        return box_x, box_y, box_w, box_h
    scale = min(box_w / img_w, box_h / img_h)
    draw_w = img_w * scale
    draw_h = img_h * scale
    draw_x = box_x + (box_w - draw_w) / 2.0
    draw_y = box_y + (box_h - draw_h) / 2.0
    return draw_x, draw_y, draw_w, draw_h


def generate_repair_report_pdf(
    data: ReportData, output_dir: Path | None = None
) -> tuple[Path, Path]:
    """Generate a single-page Turkish UTF-8 PDF report and archive media + metadata.

    Returns (pdf_path, archive_folder).
    """
    now = datetime.now()
    work_order = data.work_order_no.strip() or f"IE-{now.strftime('%Y%m%d-%H%M%S')}"
    slug = _sanitize_slug(work_order, "IS_EMRI")
    base_reports = output_dir if output_dir is not None else reports_dir()
    archive_dir = base_reports / f"{now.strftime('%Y%m%d')}_{slug}"
    archive_dir.mkdir(parents=True, exist_ok=True)

    before_png: Path | None = None
    after_png: Path | None = None
    curve_png: Path | None = None
    if data.before_image_bgr is not None:
        before_png = archive_dir / "before.png"
        _save_bgr_png(before_png, data.before_image_bgr)
    if data.after_image_bgr is not None:
        after_png = archive_dir / "after.png"
        _save_bgr_png(after_png, data.after_image_bgr)
    if data.include_thermal_curve and data.thermal_curve_image_bgr is not None:
        curve_png = archive_dir / "thermal_curve.png"
        _save_bgr_png(curve_png, data.thermal_curve_image_bgr)
    if data.include_thermal_curve and data.curve_csv_text:
        (archive_dir / "thermal_curve.csv").write_text(
            data.curve_csv_text, encoding="utf-8-sig"
        )

    meta = asdict(data)
    meta.pop("before_image_bgr", None)
    meta.pop("after_image_bgr", None)
    meta.pop("thermal_curve_image_bgr", None)
    meta.pop("curve_csv_text", None)
    meta["generated_at"] = now.isoformat(timespec="seconds")
    meta["work_order_no"] = work_order
    (archive_dir / "report_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    reg_font, bold_font = _resolve_font_pair()

    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=False)
    pdf.add_font("AppFont", "", str(reg_font))
    pdf.add_font("AppFont", "B", str(bold_font))
    pdf.add_page()

    # Palette (RGB)
    dark_bg = (24, 28, 34)
    amber = (245, 158, 11)
    slate_border = (205, 212, 220)
    light_fill = (246, 248, 250)
    text_dark = (26, 32, 44)
    text_muted = (90, 100, 115)

    margin_x = 12.0
    content_w = 210.0 - 2 * margin_x

    # Header bar
    pdf.set_fill_color(*dark_bg)
    pdf.rect(0, 0, 210, 28, style="F")
    pdf.set_fill_color(*amber)
    pdf.rect(0, 28, 210, 1.4, style="F")

    text_start_x = margin_x
    logo_file = Path(data.logo_path) if data.logo_path else None
    if logo_file and logo_file.exists() and logo_file.is_file():
        try:
            pdf.image(str(logo_file), x=margin_x, y=4.0, h=20.0)
            text_start_x = margin_x + 24.0
        except Exception:
            text_start_x = margin_x

    pdf.set_xy(text_start_x, 5.5)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("AppFont", "B", 13)
    pdf.cell(120, 6.5, data.company_name.strip() or "ThermalScope", new_x="LMARGIN", new_y="NEXT")

    pdf.set_x(text_start_x)
    pdf.set_text_color(245, 190, 80)
    pdf.set_font("AppFont", "B", 9.5)
    pdf.cell(120, 5.5, "ELEKTRONİK ONARIM & TERMAL ANALİZ RAPORU")

    pdf.set_xy(margin_x + content_w - 58, 6.0)
    pdf.set_text_color(220, 226, 234)
    pdf.set_font("AppFont", "", 8.5)
    pdf.cell(58, 5.0, f"İş Emri: {work_order}", align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.set_x(margin_x + content_w - 58)
    pdf.cell(58, 5.0, f"Tarih: {now.strftime('%d.%m.%Y %H:%M')}", align="R")

    # Metadata 2-column table
    cur_y = 33.5
    row_h = 7.2
    half_w = content_w / 2.0
    label_w = 34.0
    val_w = half_w - label_w

    pairs = [
        ("Müşteri Adı", data.customer_name or "-", "Teknisyen", data.technician or "-"),
        ("Cihaz / Kart", data.device_model or "-", "İş Emri No", work_order),
    ]
    for l1, v1, l2, v2 in pairs:
        pdf.set_xy(margin_x, cur_y)
        pdf.set_draw_color(*slate_border)
        pdf.set_fill_color(*light_fill)
        pdf.set_text_color(*text_muted)
        pdf.set_font("AppFont", "B", 8.5)
        pdf.cell(label_w, row_h, f" {l1}", border=1, fill=True)

        pdf.set_text_color(*text_dark)
        pdf.set_font("AppFont", "", 8.5)
        pdf.cell(val_w, row_h, f" {v1[:34]}", border=1, fill=False)

        pdf.set_text_color(*text_muted)
        pdf.set_font("AppFont", "B", 8.5)
        pdf.cell(label_w, row_h, f" {l2}", border=1, fill=True)

        pdf.set_text_color(*text_dark)
        pdf.set_font("AppFont", "", 8.5)
        pdf.cell(val_w, row_h, f" {v2[:34]}", border=1, fill=False)
        cur_y += row_h

    # Full-width text rows: Fault & Repair
    full_rows = [
        ("Arıza Tanımı", data.fault_description or "-"),
        ("Yapılan İşlem", data.repair_action or "-"),
    ]
    for lbl, txt in full_rows:
        pdf.set_xy(margin_x, cur_y)
        pdf.set_fill_color(*light_fill)
        pdf.set_text_color(*text_muted)
        pdf.set_font("AppFont", "B", 8.5)
        pdf.cell(label_w, 12.0, f" {lbl}", border=1, fill=True)
        pdf.set_text_color(*text_dark)
        pdf.set_font("AppFont", "", 8.5)
        pdf.multi_cell(
            content_w - label_w,
            6.0,
            f" {txt[:220]}",
            border=1,
            align="L",
            max_line_height=6.0,
        )
        cur_y += 12.0

    cur_y += 4.0

    # ΔT Improvement Badge
    b_max = data.before_max_c
    a_max = data.after_max_c
    b_str = f"{b_max:.1f} °C" if b_max is not None else "N/A"
    a_str = f"{a_max:.1f} °C" if a_max is not None else "N/A"
    if b_max is not None and a_max is not None:
        delta = a_max - b_max
        sign = "+" if delta > 0 else ""
        delta_str = f"{sign}{delta:.1f} °C"
        improved = delta < -1.0
    else:
        delta_str = "N/A"
        improved = False

    if improved:
        badge_fill = (232, 248, 239)
        badge_border = (34, 197, 94)
        badge_text = (21, 128, 61)
    else:
        badge_fill = (254, 243, 199)
        badge_border = (245, 158, 11)
        badge_text = (146, 64, 14)

    pdf.set_fill_color(*badge_fill)
    pdf.set_draw_color(*badge_border)
    pdf.rect(margin_x, cur_y, content_w, 10.5, style="FD")
    pdf.set_xy(margin_x, cur_y + 1.8)
    pdf.set_text_color(*badge_text)
    pdf.set_font("AppFont", "B", 9.5)
    pdf.cell(
        content_w,
        7.0,
        f"TERMAL KIYASLAMA   |   Onarım Öncesi Max: {b_str}   →   Onarım Sonrası Max: {a_str}   |   ΔT: {delta_str}",
        align="C",
    )
    cur_y += 14.5

    has_curve = bool(
        data.include_thermal_curve and curve_png is not None and curve_png.exists()
    )

    # Side-by-side Before & After images
    gap = 6.0
    card_w = (content_w - gap) / 2.0
    card_header_h = 7.0 if has_curve else 8.0
    img_box_h = 52.0 if has_curve else 72.0
    caption_h = 6.5 if has_curve else 7.0
    total_card_h = card_header_h + img_box_h + caption_h

    cards = [
        (
            margin_x,
            "ONARIM ÖNCESİ",
            (185, 28, 28),
            before_png,
            data.before_image_bgr,
            b_str,
            data.before_timestamp,
        ),
        (
            margin_x + card_w + gap,
            "ONARIM SONRASI",
            (21, 128, 61),
            after_png,
            data.after_image_bgr,
            a_str,
            data.after_timestamp,
        ),
    ]

    for cx, title, hdr_rgb, png_path, bgr_arr, max_lbl, ts in cards:
        pdf.set_draw_color(*slate_border)
        pdf.set_fill_color(252, 253, 255)
        pdf.rect(cx, cur_y, card_w, total_card_h, style="FD")

        pdf.set_fill_color(*hdr_rgb)
        pdf.rect(cx, cur_y, card_w, card_header_h, style="F")
        pdf.set_xy(cx + 2, cur_y + 1.2)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("AppFont", "B", 9)
        pdf.cell(card_w - 4, 5.5, title, align="C")

        img_x = cx + 2.0
        img_y = cur_y + card_header_h + 2.0
        img_w = card_w - 4.0
        img_h = img_box_h - 4.0

        if png_path and png_path.exists() and bgr_arr is not None:
            ih, iw = bgr_arr.shape[:2]
            dx, dy, dw, dh = _fit_image_box(iw, ih, img_x, img_y, img_w, img_h)
            pdf.image(str(png_path), x=dx, y=dy, w=dw, h=dh)
        else:
            pdf.set_xy(img_x, img_y + img_h / 2.0 - 4.0)
            pdf.set_text_color(*text_muted)
            pdf.set_font("AppFont", "", 8.5)
            pdf.cell(img_w, 8.0, "Görsel yakalanmadı", align="C")

        cap_y = cur_y + card_header_h + img_box_h
        pdf.set_fill_color(*light_fill)
        pdf.rect(cx, cap_y, card_w, caption_h, style="FD")
        pdf.set_xy(cx + 2, cap_y + 1.0)
        pdf.set_text_color(*text_dark)
        pdf.set_font("AppFont", "B", 8.5)
        ts_part = f" ({ts})" if ts else ""
        pdf.cell(card_w - 4, 5.0, f"Tespit Edilen Max: {max_lbl}{ts_part}", align="C")

    cur_y += total_card_h + (4.5 if has_curve else 6.0)

    if has_curve and curve_png is not None and data.thermal_curve_image_bgr is not None:
        curve_hdr_h = 6.5
        curve_img_h = 42.0
        total_curve_h = curve_hdr_h + curve_img_h

        pdf.set_draw_color(*slate_border)
        pdf.set_fill_color(255, 255, 255)
        pdf.rect(margin_x, cur_y, content_w, total_curve_h, style="FD")

        pdf.set_fill_color(30, 41, 59)
        pdf.rect(margin_x, cur_y, content_w, curve_hdr_h, style="F")
        pdf.set_xy(margin_x + 3, cur_y + 1.0)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("AppFont", "B", 8.5)
        pdf.cell(78, 4.5, "SICAKLIK–ZAMAN ISINMA GRAFİĞİ")

        t0_s = f"{data.curve_t0_c:.1f} °C" if data.curve_t0_c is not None else "-"
        pk_s = f"{data.curve_peak_c:.1f} °C" if data.curve_peak_c is not None else "-"
        rt_s = (
            f"{data.curve_peak_rate_c_per_s:+.2f} °C/sn"
            if data.curve_peak_rate_c_per_s is not None
            else "-"
        )
        pdf.set_xy(margin_x + 80, cur_y + 1.0)
        pdf.set_text_color(245, 190, 80)
        pdf.set_font("AppFont", "B", 8.0)
        pdf.cell(content_w - 83, 4.5, f"T0: {t0_s}  |  Tepe: {pk_s}  |  Max Hız: {rt_s}", align="R")

        ch_px, cw_px = data.thermal_curve_image_bgr.shape[:2]
        dx, dy, dw, dh = _fit_image_box(
            cw_px,
            ch_px,
            margin_x + 2.0,
            cur_y + curve_hdr_h + 1.5,
            content_w - 4.0,
            curve_img_h - 3.0,
        )
        pdf.image(str(curve_png), x=dx, y=dy, w=dw, h=dh)
        cur_y += total_curve_h + 4.5

    # Technician Notes
    notes_h = 24.0 if has_curve else 34.0
    pdf.set_fill_color(*light_fill)
    pdf.set_draw_color(*slate_border)
    pdf.rect(margin_x, cur_y, content_w, notes_h, style="FD")
    pdf.set_xy(margin_x + 3, cur_y + 2.0)
    pdf.set_text_color(*text_muted)
    pdf.set_font("AppFont", "B", 8.5)
    pdf.cell(content_w - 6, 5.0, "TEKNİSYEN NOTLARI VE ÖLÇÜM ÖZETİ", new_x="LMARGIN", new_y="NEXT")
    pdf.set_x(margin_x + 3)
    pdf.set_text_color(*text_dark)
    pdf.set_font("AppFont", "", 8.5)
    notes_txt = (data.technician_notes or "Ek not girilmedi.")[:480]
    pdf.multi_cell(content_w - 6, 4.8 if has_curve else 5.2, notes_txt)

    cur_y += notes_h + (4.5 if has_curve else 6.0)

    # Signature blocks
    sig_h = 22.0 if has_curve else 26.0
    sig_w = (content_w - 14.0) / 2.0
    pdf.set_draw_color(*slate_border)
    pdf.rect(margin_x, cur_y, sig_w, sig_h, style="D")
    pdf.rect(margin_x + sig_w + 14.0, cur_y, sig_w, sig_h, style="D")

    sig_txt_y = cur_y + (15.0 if has_curve else 18.0)
    pdf.set_xy(margin_x + 3, cur_y + 2.5)
    pdf.set_text_color(*text_muted)
    pdf.set_font("AppFont", "B", 8.5)
    pdf.cell(sig_w - 6, 5.0, "Teknisyen Adı / İmza")
    pdf.set_xy(margin_x + 3, sig_txt_y)
    pdf.set_text_color(*text_dark)
    pdf.set_font("AppFont", "", 8.5)
    pdf.cell(sig_w - 6, 5.0, data.technician or "______________________")

    pdf.set_xy(margin_x + sig_w + 17.0, cur_y + 2.5)
    pdf.set_text_color(*text_muted)
    pdf.set_font("AppFont", "B", 8.5)
    pdf.cell(sig_w - 6, 5.0, "Müşteri Teslim / Kaşe")
    pdf.set_xy(margin_x + sig_w + 17.0, sig_txt_y)
    pdf.set_text_color(*text_dark)
    pdf.set_font("AppFont", "", 8.5)
    pdf.cell(sig_w - 6, 5.0, data.customer_name or "______________________")

    # Footer
    pdf.set_xy(margin_x, 285.0)
    pdf.set_text_color(*text_muted)
    pdf.set_font("AppFont", "", 7.5)
    pdf.cell(
        content_w,
        5.0,
        f"ThermalScope ile oluşturuldu — {now.strftime('%Y-%m-%d %H:%M:%S')}",
        align="C",
    )

    pdf_path = archive_dir / f"Rapor_{slug}.pdf"
    pdf.output(str(pdf_path))
    return pdf_path, archive_dir
