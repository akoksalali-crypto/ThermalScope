"""Unit tests for ConfigManager persistence and Turkish UTF-8 PDF generation."""

import json
import numpy as np

from core.config_manager import AlignmentProfile, ConfigManager, RulerProfile
from utils.pdf_report import ReportData, generate_repair_report_pdf


def test_config_roundtrip(tmp_path):
    cfg_file = tmp_path / "config.json"
    mgr = ConfigManager(cfg_file)
    mgr.config.display_mode = "PIP"
    mgr.config.thermal.emissivity = 0.88
    mgr.config.thermal.isotherm_enabled = True
    mgr.config.alignment_profiles["Yüksek Lens"] = AlignmentProfile(
        name="Yüksek Lens", offset_x=24.0, offset_y=-12.0, scale=1.15, rotation_deg=3.5
    )
    mgr.config.active_alignment_profile = "Yüksek Lens"
    mgr.config.ruler_profiles["BGA"] = RulerProfile(name="BGA", px_per_mm=145.0)
    mgr.save()

    mgr2 = ConfigManager(cfg_file)
    loaded = mgr2.load()
    assert loaded.display_mode == "PIP"
    assert loaded.thermal.emissivity == 0.88
    assert loaded.thermal.isotherm_enabled is True
    assert loaded.current_alignment().offset_x == 24.0
    assert loaded.ruler_profiles["BGA"].px_per_mm == 145.0


def test_config_loads_utf8_bom(tmp_path):
    cfg_file = tmp_path / "config.json"
    cfg_file.write_bytes(b'\xef\xbb\xbf{"kiosk_mode": true, "display_mode": "SIDE_BY_SIDE"}')
    mgr = ConfigManager(cfg_file)
    loaded = mgr.load()
    assert loaded.kiosk_mode is True
    assert loaded.display_mode == "SIDE_BY_SIDE"


def test_generate_turkish_pdf_report_and_archive(tmp_path):
    before = np.zeros((360, 640, 3), dtype=np.uint8)
    before[:, :, 2] = 200
    after = np.zeros((360, 640, 3), dtype=np.uint8)
    after[:, :, 1] = 180

    data = ReportData(
        company_name="Marmara Mikro Elektronik A.Ş.",
        technician="Mehmet Öztürk",
        customer_name="Çağrı Şahin",
        work_order_no="IE-2026-042",
        device_model="MacBook Pro A2338 M2",
        fault_description="PPBUS_G3H hattında kısa devre ve C104 aşırı ısınma",
        repair_action="Kısa devreli C104 kondansatör değiştirildi, akım testi geçti",
        technician_notes="Onarım sonrası termal kararlılık 10 dk test edildi. ΔT normal.",
        before_image_bgr=before,
        before_max_c=87.4,
        before_timestamp="13:05:10",
        after_image_bgr=after,
        after_max_c=31.8,
        after_timestamp="13:20:45",
    )

    pdf_path, archive_dir = generate_repair_report_pdf(data, output_dir=tmp_path)
    assert pdf_path.exists()
    assert pdf_path.stat().st_size > 5000
    assert pdf_path.read_bytes().startswith(b"%PDF-")
    assert (archive_dir / "before.png").exists()
    assert (archive_dir / "after.png").exists()
    meta = json.loads((archive_dir / "report_meta.json").read_text(encoding="utf-8"))
    assert meta["work_order_no"] == "IE-2026-042"
    assert meta["before_max_c"] == 87.4
