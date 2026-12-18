"""UI & integration tests for ComponentLens mode, PinoutDiagramWidget, shortcuts, and PDF handoff."""

from __future__ import annotations

from pathlib import Path
import time

from PySide6.QtCore import QSize
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from core.compositor import DisplayMode
from core.config_manager import ComponentLensConfig, ConfigManager, ReportDefaults
from services.component_db import ComponentDatabase
from services.component_lens_service import ComponentAnalysisResult
from services.elektro_client import ElektroClient
from ui.component_learn_dialog import ComponentLearnDialog, parse_specs_text
from ui.component_lens_panel import ComponentLensPanel
from ui.component_lens_settings_dialog import ComponentLensSettingsDialog
from ui.main_window import MainWindow
from ui.pinout_widget import PinoutDiagramWidget
from ui.report_dialog import RepairReportDialog


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_pinout_diagram_renders_common_packages(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    _get_app()
    for pkg, pinout in (
        ("SOT-23", "1:Base, 2:Emitter, 3:Collector"),
        ("SOT-223", "1:GND, 2:VOUT (Tab), 3:VIN, 4:VOUT (Tab)"),
        ("TO-220", "1:VIN, 2:GND, 3:VOUT, TAB:GND"),
        ("SOIC-8", "1:CS#, 2:DO, 3:WP#, 4:GND, 5:DI, 6:CLK, 7:HOLD#, 8:VCC"),
        ("SOIC-16", "1:VCC, 8:GND, 16:OUT"),
        ("QFN-20", "1:VIN, 5:GND, 10:SW, 15:FB, 20:EN, EPAD:GND"),
        ("SOD-323", "1:Cathode, 2:Anode"),
    ):
        w = PinoutDiagramWidget()
        w.resize(QSize(400, 200))
        w.set_interactive(True)
        w.set_active_pin("1")
        w.set_component(pkg, pinout, part_number="TEST", category="Diode" if "SOD" in pkg else "IC")
        img = QImage(400, 200, QImage.Format.Format_ARGB32)
        w.render(img)
        assert not img.isNull()
        w.rotate_90()
        assert w.rotation_deg() == 90
        w.render(img)
        assert not img.isNull()


def test_main_window_component_lens_kiosk_restore_and_shortcuts(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = _get_app()
    cfg_mgr = ConfigManager(path=tmp_path / "cfg.json")
    cfg_mgr.config.kiosk_mode = True
    cfg_mgr.config.display_mode = "OVERLAY"
    cfg_mgr.config.component_lens.api_port = 0
    cfg_mgr.save()

    win = MainWindow(
        config_manager=cfg_mgr,
        demo_mode=True,
        enable_tray=False,
        kiosk_mode=True,
    )
    try:
        # Wait briefly for demo microscope frame thread to produce at least one frame
        for _ in range(25):
            if win.micro_thread.get_latest_frame()[0] is not None:
                break
            app.processEvents()
            time.sleep(0.02)

        assert win.control_panel.isHidden() is True
        assert win.component_lens_panel.isHidden() is True
        assert win._state.display_mode == DisplayMode.OVERLAY
        assert win.component_lens_panel.ai_settings_btn.text() == "AI & API Ayarları"
        assert win.component_lens_panel.learn_btn.isEnabled() is True

        # ControlPanel AI tab defaults to Gemini and updates ComponentLensConfig without restarting
        cp = win.control_panel
        assert cp.ai_base_url_edit.text().startswith("https://generativelanguage.googleapis.com")
        assert cp.ai_model_combo.currentText() == "gemini-2.5-flash-lite"

        cp.ai_base_url_edit.setText("https://generativelanguage.googleapis.com/v1beta/openai")
        cp.ai_model_combo.setEditText("gemini-3.5-flash-lite")
        cp.ai_api_key_edit.setText("my-gem-key")
        cp.ai_save_btn.click()
        app.processEvents()
        assert win.cfg.component_lens.vision_backend == "openai_compat"
        assert win.cfg.component_lens.vision_base_url == "https://generativelanguage.googleapis.com/v1beta/openai"
        assert win.component_service.vision_client.base_url == "https://generativelanguage.googleapis.com/v1beta/openai"
        assert win.component_service.vision_client.api_key == "my-gem-key"
        reloaded = ConfigManager(path=tmp_path / "cfg.json").load()
        assert reloaded.component_lens.vision_backend == "openai_compat"
        assert reloaded.component_lens.vision_model == "gemini-3.5-flash-lite"

        # Enter ComponentLens mode
        win.set_component_lens_mode(True)
        assert win._component_lens_active is True
        assert win._state.display_mode == DisplayMode.MICROSCOPE_ONLY
        assert win.component_lens_panel.isHidden() is False
        assert win.control_panel.isHidden() is True
        assert win.viewport._component_lens_active is True

        # Context-aware R rotates ROI 90 degrees without resetting zoom
        win._handle_r_shortcut()
        assert win._component_rot_deg == 90

        # Raw ROI extraction returns valid BGR crop from demo stream
        primary, crops, px_mm, _ = win._capture_component_roi_bundle(burst_count=2)
        assert primary is not None and primary.size > 0
        assert len(crops) >= 1
        assert px_mm is not None and px_mm > 0

        # Add to report notes and verify RepairReportDialog pre-fills notes
        win._add_component_to_report("[ComponentLens] J3Y -> S8050 (SOT-23)")
        dlg = RepairReportDialog(
            defaults=ReportDefaults(),
            before_snap=None,
            after_snap=None,
            live_capture_fn=lambda: None,
            on_defaults_updated=lambda *_: None,
            initial_notes="\n".join(win._component_report_notes),
        )
        assert "S8050" in dlg.notes_edit.toPlainText()
        dlg.close()

        # Escape exits ComponentLens and restores kiosk hidden control_panel & OVERLAY mode
        win._handle_escape_shortcut()
        assert win._component_lens_active is False
        assert win._state.display_mode == DisplayMode.OVERLAY
        assert win.component_lens_panel.isHidden() is True
        assert win.control_panel.isHidden() is True
        assert win.viewport._component_lens_active is False
    finally:
        win._force_quit = True
        win.close()
        app.processEvents()


def test_component_lens_settings_dialog_updates_config(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    _get_app()
    cfg = ComponentLensConfig()
    dlg = ComponentLensSettingsDialog(cfg)
    assert dlg.base_url_edit.text().startswith("https://generativelanguage.googleapis.com")
    assert dlg.model_combo.currentText() == "gemini-2.5-flash-lite"

    dlg.model_combo.setEditText("gemini-3.5-flash-lite")
    dlg.api_key_edit.setText("gem-key-123")
    dlg.api_port_spin.setValue(8788)
    dlg._on_save()
    updated = dlg.updated_config()
    assert updated.vision_backend == "openai_compat"
    assert updated.vision_base_url == "https://generativelanguage.googleapis.com/v1beta/openai"
    assert updated.vision_model == "gemini-3.5-flash-lite"
    assert updated.vision_api_key == "gem-key-123"
    assert updated.api_port == 8788
    dlg.close()


def test_component_learn_dialog_manual_teaching_and_specs(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    _get_app()

    specs = parse_specs_text("vceo_v=30, ic_max_a=0.8, tj_max_c=150")
    assert specs == {"vceo_v": 30, "ic_max_a": 0.8, "tj_max_c": 150}

    dlg = ComponentLearnDialog(initial_entry={"marking_code": "T1A", "package": "SOT-23"})
    # Validation blocks empty part_number
    dlg._on_save()
    assert dlg.error_lbl.isHidden() is False

    dlg.part_edit.setText("MMBT2222A_CUSTOM")
    dlg.category_combo.setEditText("NPN Transistor")
    dlg.pinout_edit.setText("1:Base, 2:Emitter, 3:Collector")
    dlg.specs_edit.setText("vceo_v=40, ic_max_a=0.6")
    dlg.equiv_edit.setText("2N2222A, BC817")
    dlg._on_save()

    entry = dlg.result_entry()
    assert entry["marking_code"] == "T1A"
    assert entry["part_number"] == "MMBT2222A_CUSTOM"
    assert entry["source"] == "USER"
    assert entry["specs"]["vceo_v"] == 40
    dlg.close()

    db = ComponentDatabase(db_path=tmp_path / "teach.db")
    db.initialize_and_seed()
    db.upsert_marking(**entry)
    found = db.lookup_marking("T1A")
    assert found and found[0]["part_number"] == "MMBT2222A_CUSTOM"


def test_component_lens_panel_user_verified_code_tracking(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    _get_app()

    panel = ComponentLensPanel()

    # 1) Fresh OCR result -> user hasn't edited -> returns ""
    ocr_res = ComponentAnalysisResult(
        timestamp="2026-12-18T15:00:00",
        mode="AUTO",
        source="LOCAL_OCR",
        detected_code="1B3",
    )
    panel.display_result(ocr_res)
    assert panel.user_verified_code() == ""

    # 2) User edits code_edit (simulated textEdited signal) -> returns corrected code
    panel.code_edit.setText("SY8089")
    panel.code_edit.textEdited.emit("SY8089")
    assert panel.user_verified_code() == "SY8089"
    assert "SY8089" in panel.ai_btn.toolTip()

    # 3) Manual lookup result (Ara) preserves verified code for follow-up AI analysis
    manual_res = ComponentAnalysisResult(
        timestamp="2026-12-18T15:00:05",
        mode="MANUAL",
        source="MANUAL",
        detected_code="SY8089",
    )
    panel.display_result(manual_res)
    assert panel.user_verified_code() == "SY8089"

    # 4) Emptying code_edit clears verified code
    panel.code_edit.setText("")
    panel.code_edit.textEdited.emit("")
    assert panel.user_verified_code() == ""
    panel.close()


def test_component_learn_dialog_studio_features(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    _get_app()

    db = ComponentDatabase(db_path=tmp_path / "studio.db")
    db.initialize_and_seed()
    db.upsert_marking(
        marking_code="CUST99",
        part_number="CUSTOM_REG_99",
        category="Custom LDO Category",
        package="TSSOP-20",
        pinout_text="1:VIN, 2:GND, 3:VOUT",
        specs={"vin_max_v": 18, "tj_max_c": 125},
        equivalents="LM1117",
        datasheet_url="",
        source="USER",
    )

    elektro = ElektroClient(base_url="http://127.0.0.1:1")
    dlg = ComponentLearnDialog(
        initial_entry={"marking_code": "J3Y", "package": "SOT-23"},
        db=db,
        elektro_client=elektro,
    )
    try:
        # 1) Dynamic DB categories and packages loaded + collision warning shown
        cats = [dlg.category_combo.itemText(i) for i in range(dlg.category_combo.count())]
        pkgs = [dlg.package_combo.itemText(i) for i in range(dlg.package_combo.count())]
        assert "Custom LDO Category" in cats
        assert "TSSOP-20" in pkgs
        assert dlg.collision_lbl.isHidden() is False

        # 2) Package switch rebuilds dynamic pin edits & preserves entered values
        assert set(dlg._pin_edits.keys()) == {"1", "2", "3"}
        dlg._pin_edits["1"].setText("Gate")
        assert "1:Gate" in dlg.pinout_edit.text()

        dlg.package_combo.setEditText("SOIC-8")
        assert len(dlg._pin_edits) == 8
        assert dlg._pin_edits["1"].text() == "Gate"

        dlg.package_combo.setEditText("QFN-20")
        assert len(dlg._pin_edits) == 21  # 20 pins + EPAD
        assert "EPAD" in dlg._pin_edits

        # 3) Apply pinout template syncs both pinout_edit and pin grid
        dlg.package_combo.setEditText("SOT-23")
        dlg.category_combo.setEditText("NPN Transistor")
        assert dlg.template_combo.count() >= 1
        dlg.template_combo.setCurrentIndex(0)
        dlg._apply_selected_template()
        assert dlg._pin_edits["1"].text() in ("Base", "Gate", "Anode1", "Emitter")

        # 4) Bidirectional raw pinout edit -> pin grid
        dlg.pinout_edit.setText("1:VIN, 2:GND, 3:VOUT")
        assert dlg._pin_edits["2"].text() == "GND"
        assert dlg._pin_edits["3"].text() == "VOUT"

        # 5) Structured limits merge cleanly into result_entry()['specs']
        dlg.marking_edit.setText("NEW01")
        dlg.part_edit.setText("TEST_FET_01")
        dlg.category_combo.setEditText("N-Channel MOSFET")
        dlg.vmax_edit.setText("60")
        dlg.tj_max_edit.setText("175")
        dlg.elektro_sync_chk.setChecked(True)
        dlg.elektro_shelf_edit.setText("C-04")
        dlg._on_save()

        saved = dlg.result_entry()
        assert saved["specs"]["vds_v"] == 60
        assert saved["specs"]["tj_max_c"] == 175
        assert dlg.should_sync_elektro() is True
        assert dlg.elektro_shelf() == "C-04"

        # 6) Clone existing DB record populates fields
        idx = next(
            i for i, r in enumerate(dlg._clone_records) if r.get("marking_code") == "CUST99"
        )
        dlg.clone_combo.setCurrentIndex(idx)
        dlg._load_selected_clone()
        assert dlg.part_edit.text() == "CUSTOM_REG_99"
        assert dlg.category_combo.currentText() == "Custom LDO Category"
    finally:
        dlg.close()


def test_persistent_component_panel_pinout_rotation_and_history(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = _get_app()
    cfg_mgr = ConfigManager(path=tmp_path / "cfg_persist.json")
    cfg_mgr.config.kiosk_mode = False
    cfg_mgr.config.display_mode = "OVERLAY"
    cfg_mgr.config.component_lens.api_port = 0
    assert cfg_mgr.config.component_lens.keep_panel_open_after_exit is True
    cfg_mgr.save()

    win = MainWindow(
        config_manager=cfg_mgr,
        demo_mode=True,
        enable_tray=False,
        kiosk_mode=False,
    )
    try:
        clp = win.component_lens_panel
        win.set_component_lens_mode(True)
        assert win._component_lens_active is True
        assert clp.scan_actions_bar.isHidden() is False
        assert clp.view_mode_bar.isHidden() is True

        res1 = ComponentAnalysisResult(
            timestamp="2026-12-18T21:00:00",
            mode="AUTO",
            source="SQLITE",
            detected_code="J3Y",
            confidence=0.95,
            matches=[
                {
                    "marking_code": "J3Y",
                    "part_number": "S8050",
                    "category": "NPN Transistor",
                    "package": "SOT-23",
                    "pinout_text": "1:Base, 2:Emitter, 3:Collector",
                }
            ],
        )
        res2 = ComponentAnalysisResult(
            timestamp="2026-12-18T21:01:00",
            mode="AUTO",
            source="SQLITE",
            detected_code="AMS1117",
            confidence=0.96,
            matches=[
                {
                    "marking_code": "AMS1117",
                    "part_number": "AMS1117-3.3",
                    "category": "LDO Regulator",
                    "package": "SOT-223",
                    "pinout_text": "1:GND, 2:VOUT, 3:VIN, 4:VOUT",
                }
            ],
        )
        clp.display_result(res1)
        clp.display_result(res2)

        assert clp.history_combo.count() == 2
        assert clp.part_val_lbl.text() == "AMS1117-3.3"
        clp.history_combo.setCurrentIndex(1)
        app.processEvents()
        assert clp.part_val_lbl.text() == "S8050"

        # Pinout rotation cycles 0 -> 90 -> 180
        assert clp.pinout_widget.rotation_deg() == 0
        clp.pinout_rot_btn.click()
        assert clp.pinout_widget.rotation_deg() == 90
        clp.pinout_rot_btn.click()
        assert clp.pinout_widget.rotation_deg() == 180

        # Switching directly to 4K screen (MICROSCOPE_ONLY) exits scan mode but keeps panel open
        win.set_display_mode(DisplayMode.MICROSCOPE_ONLY)
        assert win._component_lens_active is False
        assert win.viewport._component_lens_active is False
        assert clp.isHidden() is False
        assert clp.scan_actions_bar.isHidden() is True
        assert clp.view_mode_bar.isHidden() is False
        assert clp.part_val_lbl.text() == "S8050"

        # Tab switching preserves current component data
        win.right_tab_control_btn.click()
        app.processEvents()
        assert win.control_panel.isHidden() is False
        assert clp.isHidden() is True

        win.right_tab_component_btn.click()
        app.processEvents()
        assert clp.isHidden() is False
        assert clp.part_val_lbl.text() == "S8050"

        # Re-entering scan mode and pressing Escape keeps panel open while a result exists
        win.set_component_lens_mode(True)
        assert clp.scan_actions_bar.isHidden() is False
        win._handle_escape_shortcut()
        assert win._component_lens_active is False
        assert win.viewport._component_lens_active is False
        assert clp.isHidden() is False
        assert clp.view_mode_bar.isHidden() is False
    finally:
        win._force_quit = True
        win.close()
        app.processEvents()
