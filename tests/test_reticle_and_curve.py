"""Tests for TBK R-2201 precision reticle, real-time thermal curve, and compact PDF integration."""

from __future__ import annotations

import json
import re

import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QMouseEvent, QPointingDevice
from PySide6.QtWidgets import QApplication

from core.compositor import CompositeState, CompositorEngine, DisplayMode
from core.config_manager import ConfigManager
from core.demo_simulator import DemoMicroscopeGenerator, DemoP2ProGenerator
from ui.thermal_curve_widget import ThermalCurvePanel
from utils.pdf_report import ReportData, generate_repair_report_pdf


def test_precision_reticle_all_modes_and_pin_zoom():
    micro = DemoMicroscopeGenerator().read_frame(1920, 1080)
    raw_th = DemoP2ProGenerator().read_raw_frame()

    # Every mode (including PIP where center is outside the PiP box) must produce target_temp_c
    for mode in (
        DisplayMode.OVERLAY,
        DisplayMode.SPLIT_SCREEN,
        DisplayMode.PIP,
        DisplayMode.THERMAL_ONLY,
        DisplayMode.MICROSCOPE_ONLY,
    ):
        state = CompositeState(
            display_mode=mode,
            pip_rect_norm=[0.02, 0.02, 0.25, 0.25],  # outside canvas center (0.5, 0.5)
            reticle_enabled=True,
            reticle_pinned=False,
            reticle_sample_size=3,
        )
        meta = CompositorEngine.compose(micro, raw_th, state, (1280, 720))
        assert meta.composed_bgr.shape == (720, 1280, 3)
        assert meta.target_temp_c is not None
        assert 20.0 <= meta.target_temp_c <= 110.0
        assert meta.reticle_canvas_px is not None

    # Pinned target tracks across 2.0x zoom & pan and visibly draws on canvas
    pinned_on = CompositeState(
        display_mode=DisplayMode.OVERLAY,
        digital_zoom=2.0,
        pan_norm_x=0.60,
        pan_norm_y=0.70,
        reticle_enabled=True,
        reticle_pinned=True,
        reticle_pos_norm=(0.60, 0.70),
    )
    pinned_off = CompositeState(
        display_mode=DisplayMode.OVERLAY,
        digital_zoom=2.0,
        pan_norm_x=0.60,
        pan_norm_y=0.70,
        reticle_enabled=False,
        reticle_pinned=True,
        reticle_pos_norm=(0.60, 0.70),
    )
    meta_on = CompositorEngine.compose(micro, raw_th, pinned_on, (1280, 720))
    meta_off = CompositorEngine.compose(micro, raw_th, pinned_off, (1280, 720))
    assert meta_on.reticle_canvas_px is not None
    assert abs(meta_on.reticle_canvas_px[0] - 640) <= 4
    assert abs(meta_on.reticle_canvas_px[1] - 360) <= 4
    assert not np.array_equal(meta_on.composed_bgr, meta_off.composed_bgr)


def test_thermal_curve_stats_rate_trigger_csv_and_pdf_render(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    _app = QApplication.instance() or QApplication([])

    panel = ThermalCurvePanel()
    panel.set_auto_trigger(True)

    # 2 baseline points at 25°C then +3.0 °C/s ramp
    temps = [25.0, 25.0] + [25.0 + 3.0 * (i - 1) for i in range(2, 11)]
    for t_s, temp_v in enumerate(temps):
        panel.push_sample(
            target_c=temp_v,
            max_c=temp_v + 2.0,
            roi_max_c=temp_v + 1.0,
            is_delta=False,
            target_pinned=True,
            now_mono=100.0 + float(t_s),
        )

    metrics = panel.get_summary_metrics()
    assert metrics["sample_count"] == len(temps)
    assert metrics["t0_c"] == 25.0
    assert metrics["peak_c"] >= 50.0
    assert metrics["current_rate_c_per_s"] is not None
    assert 2.4 <= metrics["current_rate_c_per_s"] <= 3.6
    assert metrics["peak_rate_c_per_s"] >= 2.4
    assert any(m.label == "Tetik" for m in panel._markers)

    csv_path = panel.export_csv(tmp_path / "curve.csv")
    assert csv_path is not None and csv_path.exists()
    raw_bytes = csv_path.read_bytes()
    assert raw_bytes.startswith(b"\xef\xbb\xbf")
    csv_txt = raw_bytes.decode("utf-8-sig")
    assert "timestamp_iso,elapsed_s,target_c,max_c,roi_max_c,rate_c_per_s,is_delta,target_mode" in csv_txt
    assert ",pinned" in csv_txt

    pdf_img = panel.render_for_pdf(width=1200, height=340)
    assert pdf_img is not None
    assert pdf_img.shape == (340, 1200, 3)
    assert pdf_img.dtype == np.uint8
    assert tuple(int(c) for c in pdf_img[2, 2]) == (255, 255, 255)


def test_pdf_report_with_thermal_curve_stays_single_page(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    _app = QApplication.instance() or QApplication([])

    panel = ThermalCurvePanel()
    for i in range(8):
        panel.push_sample(
            target_c=30.0 + i * 4.0,
            max_c=32.0 + i * 4.5,
            now_mono=50.0 + float(i),
        )
    curve_img = panel.render_for_pdf()
    metrics = panel.get_summary_metrics()

    before = np.full((360, 640, 3), 80, dtype=np.uint8)
    after = np.full((360, 640, 3), 140, dtype=np.uint8)

    data = ReportData(
        company_name="ThermalScope Test Lab",
        technician="Ali Veli",
        customer_name="Örnek Servis A.Ş.",
        work_order_no="IE-2026-901",
        device_model="MacBook Pro A2338",
        fault_description="PPBUS kısa devre",
        repair_action="C104 kondansatör değişimi",
        technician_notes="Isınma eğrisi normalleşti.",
        before_image_bgr=before,
        before_max_c=84.2,
        before_timestamp="10:00:00",
        after_image_bgr=after,
        after_max_c=32.5,
        after_timestamp="10:15:00",
        include_thermal_curve=True,
        thermal_curve_image_bgr=curve_img,
        curve_t0_c=metrics["t0_c"],
        curve_peak_c=metrics["peak_c"],
        curve_peak_rate_c_per_s=metrics["peak_rate_c_per_s"],
        curve_csv_text=panel.format_csv_text(),
    )

    pdf_path, archive_dir = generate_repair_report_pdf(data, output_dir=tmp_path)
    assert pdf_path.exists()
    assert (archive_dir / "thermal_curve.png").exists()
    assert (archive_dir / "thermal_curve.csv").exists()

    meta = json.loads((archive_dir / "report_meta.json").read_text(encoding="utf-8"))
    assert "thermal_curve_image_bgr" not in meta
    assert meta["include_thermal_curve"] is True
    assert meta["curve_peak_c"] == metrics["peak_c"]

    pdf_bytes = pdf_path.read_bytes()
    page_objs = re.findall(rb"/Type\s*/Page(?!s)\b", pdf_bytes)
    assert len(page_objs) == 1


def test_main_window_reticle_and_curve_shortcuts_and_layout(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    for kiosk, size in [(False, (1460, 880)), (True, (1366, 768))]:
        cfg_mgr = ConfigManager(tmp_path / f"cfg_{kiosk}.json")
        win = MainWindow(
            config_manager=cfg_mgr,
            demo_mode=True,
            enable_tray=False,
            kiosk_mode=kiosk,
        )
        try:
            win.resize(*size)
            win.show()
            app.processEvents()

            assert win._state.reticle_enabled is True
            assert win.reticle_btn.isChecked() is True
            assert win.thermal_curve_panel.isVisible() is (not kiosk)

            # Toggle reticle via handler ('C')
            win._toggle_reticle()
            assert win._state.reticle_enabled is False
            assert win.reticle_btn.isChecked() is False
            win._toggle_reticle()
            assert win._state.reticle_enabled is True

            # Toggle curve panel via handler ('G')
            win._toggle_curve_panel()
            assert win.thermal_curve_panel.isVisible() is kiosk
            if not win.thermal_curve_panel.isVisible():
                win._toggle_curve_panel()
            app.processEvents()
            assert win.thermal_curve_panel.isVisible() is True

            # Ctrl+LeftClick pins target; Ctrl+RightClick resets without starting pan
            pos = QPointF(win.viewport.width() * 0.65, win.viewport.height() * 0.35)
            dev = QPointingDevice.primaryPointingDevice()
            ev_pin = QMouseEvent(
                QMouseEvent.Type.MouseButtonPress,
                pos,
                pos,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.ControlModifier,
                dev,
            )
            win.viewport.mousePressEvent(ev_pin)
            assert win._state.reticle_pinned is True

            ev_reset = QMouseEvent(
                QMouseEvent.Type.MouseButtonPress,
                pos,
                pos,
                Qt.MouseButton.RightButton,
                Qt.MouseButton.RightButton,
                Qt.KeyboardModifier.ControlModifier,
                dev,
            )
            win.viewport.mousePressEvent(ev_reset)
            assert win._state.reticle_pinned is False
            assert win.viewport._panning is False

            # Freeze pauses curve sampling
            before_cnt = len(win.thermal_curve_panel._samples)
            win.set_frozen(True)
            win.thermal_curve_panel.push_sample(40.0, 45.0, now_mono=999.0)
            assert len(win.thermal_curve_panel._samples) == before_cnt
            win.set_frozen(False)

            # Layout bounds check: no overlap between viewport, curve panel, and side panel
            assert win.viewport.geometry().bottom() < win.thermal_curve_panel.geometry().top()
            if win.control_panel.isVisible():
                assert win.viewport.geometry().right() < win.control_panel.geometry().left()
            top_bar = win.centralWidget().layout().itemAt(0).widget()
            assert top_bar.width() <= win.width()
            if app.platformName() != "offscreen":
                assert top_bar.minimumSizeHint().width() <= size[0]
        finally:
            win._force_quit = True
            win.close()
            app.processEvents()
