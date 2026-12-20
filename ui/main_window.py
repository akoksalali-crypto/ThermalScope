"""Main desktop workbench window for ThermalScope."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
import json
import os
import subprocess
import sys
import time
from typing import Any, Optional

import cv2
import numpy as np
from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QAction, QCloseEvent, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from core.camera_discovery import (
    CameraDevice,
    DEMO_MICROSCOPE_INDEX,
    DEMO_THERMAL_INDEX,
    WAITING_DEVICE_INDEX,
    enumerate_cameras,
    resolve_camera_device,
)
from core.calibration import MetricRuler
from core.capture_threads import MicroscopeThread, ThermalThread
from core.compositor import (
    CompositeMeta,
    CompositeState,
    CompositorEngine,
    CompositorThread,
    DisplayMode,
    _apply_flip,
    _apply_rotate,
)
from core.config_manager import (
    AlignmentProfile,
    ComponentLensConfig,
    ConfigManager,
    ReportDefaults,
    RulerProfile,
)
from core.media_recorder import VideoWriterThread, save_screenshot_png
from core.thermal_parser import PALETTE_NAMES
from services.component_lens_service import ComponentAnalysisResult, ComponentLensService
from services.elektro_client import ElektroClient
from services.local_api_server import LocalComponentApiServer
from services.vision_client import VisionClient
from ui.component_learn_dialog import ComponentLearnDialog
from ui.component_lens_panel import ComponentLensPanel
from ui.component_lens_settings_dialog import ComponentLensSettingsDialog
from ui.control_panel import ControlPanel
from ui.elektro_quick_add_dialog import ElektroQuickAddDialog
from ui.report_dialog import RepairReportDialog
from ui.thermal_curve_widget import ThermalCurvePanel
from ui.viewport_widget import InteractionTool, ViewportWidget
from utils.paths import app_icon_paths, captures_dir, is_frozen, project_root, reports_dir
from utils.system_power import prevent_display_sleep, run_system_power_command
from utils.win_tray import WinTrayController, is_autostart_enabled, set_autostart


class _ComponentAnalysisWorker(QThread):
    """Background worker for OCR / passive decoding / 9router Vision analysis."""

    finished_result = Signal(object, object)  # (ComponentAnalysisResult, raw_roi_bgr)

    def __init__(
        self,
        service: ComponentLensService,
        roi_bgr: Optional[np.ndarray],
        mode: str = "AUTO",
        rotation_deg: int = 0,
        auto_rotate: bool = True,
        px_per_mm: Optional[float] = None,
        measured_temp_c: Optional[float] = None,
        manual_code: str = "",
        burst_frames: Optional[list[np.ndarray]] = None,
        use_ai_vision: bool = False,
        context_hint: str = "",
        verified_code: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.service = service
        self.roi_bgr = roi_bgr
        self.mode = mode
        self.rotation_deg = rotation_deg
        self.auto_rotate = auto_rotate
        self.px_per_mm = px_per_mm
        self.measured_temp_c = measured_temp_c
        self.manual_code = manual_code
        self.burst_frames = burst_frames
        self.use_ai_vision = use_ai_vision
        self.context_hint = context_hint
        self.verified_code = verified_code

    def run(self) -> None:
        if self.use_ai_vision and (self.roi_bgr is not None or bool(self.verified_code)):
            res = self.service.analyze_with_ai_vision(
                self.roi_bgr,
                context_hint=self.context_hint,
                measured_temp_c=self.measured_temp_c,
                px_per_mm=self.px_per_mm,
                rotation_deg=self.rotation_deg,
                verified_code=self.verified_code,
            )
        else:
            res = self.service.analyze_roi(
                self.roi_bgr,
                mode=self.mode,
                rotation_deg=self.rotation_deg,
                auto_rotate=self.auto_rotate,
                px_per_mm=self.px_per_mm,
                measured_temp_c=self.measured_temp_c,
                manual_code=self.manual_code,
                burst_frames=self.burst_frames,
            )
        self.finished_result.emit(res, self.roi_bgr)


class _ElektroSearchWorker(QThread):
    """Non-blocking background query against Elektro's live HTTP stock server."""

    finished_search = Signal(dict)

    def __init__(
        self,
        base_url: str,
        part_number: str,
        marking_code: str = "",
        equivalents: str = "",
        access_token: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.base_url = base_url
        self.part_number = part_number
        self.marking_code = marking_code
        self.equivalents = equivalents
        self.access_token = access_token

    def run(self) -> None:
        res = ElektroClient(
            base_url=self.base_url,
            timeout_sec=2.0,
            access_token=self.access_token,
        ).search_component(
            part_number=self.part_number,
            marking_code=self.marking_code,
            equivalents=self.equivalents,
        )
        self.finished_search.emit(res)


class MainWindow(QMainWindow):
    """Main ThermalScope window integrating threads, viewport, shortcuts, and Win32 tray."""

    _tray_action_signal = Signal(str)
    _external_inventory_event_signal = Signal(dict)

    def __init__(
        self,
        config_manager: Optional[ConfigManager] = None,
        demo_mode: bool = False,
        enable_tray: bool = True,
        start_hidden: bool = False,
        kiosk_mode: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("ThermalScope — Elektronik Tamir & Termal-Optik Analiz")
        self.resize(1460, 880)

        icon = QIcon()
        for icon_file in app_icon_paths():
            icon.addFile(str(icon_file))
        if not icon.isNull():
            self.setWindowIcon(icon)

        self.cfg_mgr = config_manager if config_manager is not None else ConfigManager()
        self.cfg = self.cfg_mgr.load()
        self._demo_forced = demo_mode
        self._kiosk_mode = bool(kiosk_mode)
        self._enable_tray = False if self._kiosk_mode else enable_tray
        self._force_quit = False
        self._sleeping = False if self._kiosk_mode else bool(start_hidden)
        self._restore_maximized = not self._kiosk_mode
        self._restore_fullscreen = self._kiosk_mode
        self._was_maximized_before_fullscreen = not self._kiosk_mode
        self._frozen = False
        self._last_curve_push = 0.0
        self._last_alarm_beep = 0.0
        self._alarm_snap_taken_for_episode = False

        if self._kiosk_mode:
            self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
            prevent_display_sleep(True)

        self._before_snapshot: Optional[tuple[np.ndarray, Optional[float], str]] = None
        self._after_snapshot: Optional[tuple[np.ndarray, Optional[float], str]] = None
        self._video_writer: Optional[VideoWriterThread] = None

        # ComponentLens state & decoupled services
        self._component_lens_active = False
        self._right_panel_tab: str = "control"
        self._component_rot_deg = 0
        self._component_report_notes: list[str] = []
        self._last_component_roi_bgr: Optional[np.ndarray] = None
        self._last_component_result: Optional[ComponentAnalysisResult] = None
        self._component_worker: Optional[_ComponentAnalysisWorker] = None
        self._elektro_worker: Optional[_ElektroSearchWorker] = None
        self._prev_display_mode: Optional[DisplayMode] = None
        self._prev_panel_visible: Optional[bool] = None
        self._prev_frozen: bool = False
        self._prev_uvc_snapshot: Optional[dict[str, Any]] = None
        self._ocr_uvc_active = False

        cl_cfg = self.cfg.component_lens
        self.component_service = ComponentLensService(
            vision_client=self._build_vision_client(cl_cfg)
        )
        self._external_inventory_event_signal.connect(self._on_external_inventory_event)
        self.component_api_server = LocalComponentApiServer(
            service=self.component_service,
            host=cl_cfg.api_host,
            port=cl_cfg.api_port,
            on_external_event=self._external_inventory_event_signal.emit,
        )
        api_running = self.component_api_server.start() if cl_cfg.api_enabled else False

        # State shared with CompositorThread
        self._state = CompositeState()
        self._sync_state_from_config()

        # Worker threads
        self.micro_thread = MicroscopeThread(self)
        self.thermal_thread = ThermalThread(self)
        self.compositor_thread = CompositorThread(self.micro_thread, self.thermal_thread, self)

        self._build_ui()
        self.component_lens_panel.set_api_url(self.component_api_server.base_url(), api_running)
        self.component_lens_panel.set_ai_backend_label(cl_cfg.vision_backend)
        self._bind_shortcuts()
        self._connect_signals()

        # Discover cameras (default to Demo if forced or no physical cameras present)
        self._refresh_cameras(initial=True)
        self.control_panel.load_config(self.cfg)
        self._refresh_status_lens_combo()
        self.viewport.set_display_mode(self._state.display_mode)
        self.viewport.set_pip_rect_norm(self.cfg.pip_rect_norm)
        self.viewport.set_swap_panels(self._state.swap_panels)
        self.viewport.set_split_ratio(self._state.split_ratio)
        self.swap_panels_btn.blockSignals(True)
        self.swap_panels_btn.setChecked(self._state.swap_panels)
        self.swap_panels_btn.blockSignals(False)
        self._refresh_zoom_label()

        # Recording timer
        self._rec_timer = QTimer(self)
        self._rec_timer.setInterval(500)
        self._rec_timer.timeout.connect(self._update_recording_timer)

        # Optional Win32 System Tray
        self.tray: Optional[WinTrayController] = None
        if self._enable_tray:
            self._tray_action_signal.connect(self._handle_tray_action)
            self.tray = WinTrayController(self)
            self.tray.action_triggered.connect(self._tray_action_signal.emit)
            self.tray.start()
            self.tray.set_status("Uykuda" if self._sleeping else "Çalışıyor")

        # Start threads (or keep sleeping if --tray-only or camera disabled)
        if self._sleeping:
            self.compositor_thread.set_sleeping(True)
        self._apply_camera_power_states()

        self.micro_thread.start()
        self.thermal_thread.start()
        self.compositor_thread.start()

    def _sync_state_from_config(self) -> None:
        self._state.display_mode = DisplayMode(self.cfg.display_mode) if self.cfg.display_mode in {m.value for m in DisplayMode} else DisplayMode.OVERLAY
        self._state.swap_panels = bool(getattr(self.cfg, "swap_camera_panels", False))
        self._state.split_ratio = max(0.30, min(0.70, float(getattr(self.cfg, "split_ratio", 0.5) or 0.5)))
        self._state.pip_rect_norm = list(self.cfg.pip_rect_norm)
        th = self.cfg.thermal
        self._state.opacity = th.opacity
        self._state.palette = th.palette
        self._state.emissivity = th.emissivity
        self._state.ambient_c = th.ambient_c
        self._state.offset_c = th.offset_c
        self._state.alarm_enabled = th.alarm_enabled
        self._state.alarm_threshold_c = th.alarm_threshold_c
        self._state.hotspot_enabled = th.hotspot_enabled
        self._state.isotherm_enabled = th.isotherm_enabled
        self._state.isotherm_threshold_c = th.isotherm_threshold_c
        self._state.msx_enabled = th.msx_enabled
        self._state.msx_strength = th.msx_strength
        self._state.reticle_enabled = bool(th.reticle_enabled)
        self._state.reticle_sample_size = int(th.reticle_sample_size)
        self._state.peak_hold_enabled = bool(th.peak_hold_enabled)
        self._state.peak_hold_decay_sec = float(th.peak_hold_decay_sec)
        self._state.colorbar_enabled = th.colorbar_enabled
        self._state.span_lock_enabled = th.span_lock_enabled
        self._state.span_min_c = th.span_min_c
        self._state.span_max_c = th.span_max_c
        self._state.alignment = self.cfg.current_alignment()
        self._state.ruler = self.cfg.current_ruler()
        self._state.grid_enabled = self._state.ruler.grid_enabled
        self._state.grid_spacing_mm = self._state.ruler.grid_spacing_mm
        self._state.micro_flip_h = bool(self.cfg.camera.microscope_flip_h)
        self._state.micro_flip_v = bool(self.cfg.camera.microscope_flip_v)
        self._state.micro_rotation = int(self.cfg.camera.microscope_rotation) % 360
        self._state.micro_aspect_mode = str(self.cfg.camera.microscope_aspect_mode or "fit")
        self._state.thermal_flip_h = bool(self.cfg.camera.thermal_flip_h)
        self._state.thermal_flip_v = bool(self.cfg.camera.thermal_flip_v)
        self._state.thermal_rotation = int(self.cfg.camera.thermal_rotation) % 360
        self._state.thermal_aspect_mode = str(
            getattr(self.cfg.camera, "thermal_aspect_mode", "fit") or "fit"
        )

    def _push_state_to_compositor(self) -> None:
        # Pass a shallow copy of CompositeState so compositor reads consistent snapshot
        snap = replace(
            self._state,
            pip_rect_norm=list(self._state.pip_rect_norm),
            spot_pins_norm=list(self._state.spot_pins_norm),
            lines_norm=list(self._state.lines_norm),
            rects_norm=list(self._state.rects_norm),
        )
        self.compositor_thread.update_state(snap)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        main_vbox = QVBoxLayout(central)
        main_vbox.setContentsMargins(0, 0, 0, 0)
        main_vbox.setSpacing(0)

        # Top Compact Workbench Toolbar
        top_bar = QFrame()
        top_bar.setObjectName("TopToolbar")
        top_bar.setFixedHeight(44)
        top_bar.setStyleSheet("QPushButton { padding: 4px 5px; }")
        tlay = QHBoxLayout(top_bar)
        tlay.setContentsMargins(6, 4, 6, 4)
        tlay.setSpacing(3)

        brand = QLabel("THERMALSCOPE")
        brand.setStyleSheet("color:#F59E0B; font-weight:800; font-size:13px; letter-spacing:0.6px;")
        tlay.addWidget(brand)
        tlay.addSpacing(2)

        self.top_mode_btns: dict[DisplayMode, QPushButton] = {}
        for mode, lbl, tip in [
            (DisplayMode.MICROSCOPE_ONLY, "F1 4K", "Sadece 4K mikroskop görüntüsü (F1)"),
            (DisplayMode.THERMAL_ONLY, "F2 Termal", "Sadece termal kamera görüntüsü (F2)"),
            (DisplayMode.SPLIT_SCREEN, "F3 Yan Yana", "4K Mikroskop ve Termal yan yana (F3)"),
            (DisplayMode.PIP, "F4 PiP", "Resim içinde resim penceresi (F4)"),
            (DisplayMode.OVERLAY, "F5 Bindirme", "Termal katmanı 4K üzerine bindir (F5)"),
            (DisplayMode.SPLIT_FREEZE, "F6 Kıyas", "Referans kart ile canlı kart kıyası (F6)"),
        ]:
            b = QPushButton(lbl)
            b.setCheckable(True)
            b.setChecked(mode == self._state.display_mode)
            b.setToolTip(tip)
            b.clicked.connect(lambda _c, m=mode: self.set_display_mode(m))
            tlay.addWidget(b)
            self.top_mode_btns[mode] = b

        self.split_ref_btn = QPushButton("F7 Referans")
        self.split_ref_btn.setObjectName("CyanBtn")
        self.split_ref_btn.setToolTip("Kıyaslama için canlı karttan referans karesi al (F7)")
        self.split_ref_btn.clicked.connect(self._capture_split_freeze_ref)
        tlay.addWidget(self.split_ref_btn)

        self.component_lens_btn = QPushButton("Komponent (L)")
        self.component_lens_btn.setCheckable(True)
        self.component_lens_btn.setToolTip("ComponentLens SMD Parça Tanıma Modu (L)")
        self.component_lens_btn.clicked.connect(self.set_component_lens_mode)
        tlay.addWidget(self.component_lens_btn)

        tlay.addStretch(1)

        self.freeze_btn = QPushButton("Dondur")
        self.freeze_btn.setCheckable(True)
        self.freeze_btn.setToolTip("Canlı görüntüyü dondur / devam ettir (Space)")
        self.reticle_btn = QPushButton("Artı (C)")
        self.reticle_btn.setCheckable(True)
        self.reticle_btn.setChecked(bool(self.cfg.thermal.reticle_enabled))
        self.reticle_btn.setToolTip("Merkez hedefleme artısını aç / kapat (C)")
        self.curve_btn = QPushButton("Grafik (G)")
        self.curve_btn.setCheckable(True)
        self.curve_btn.setToolTip("Canlı sıcaklık-zaman grafiği panelini aç / gizle (G)")
        self.zoom_lbl = QLabel("Zoom: 1.0x")
        self.zoom_lbl.setStyleSheet("color:#06B6D4; font-weight:700; padding:0 4px;")
        self.reset_zoom_btn = QPushButton("1.0x (R)")
        self.reset_zoom_btn.setToolTip("Dijital yakınlaştırmayı sıfırla (R: Aktif | Shift+R: Tümü)")
        self.sync_zoom_btn = QPushButton("Senkron")
        self.sync_zoom_btn.setCheckable(True)
        self.sync_zoom_btn.setToolTip("4K ve Termal kameraları birlikte zoomla / bağımsız bırak")
        self.swap_panels_btn = QPushButton("⇄ (X)")
        self.swap_panels_btn.setCheckable(True)
        self.swap_panels_btn.setToolTip("Yan Yana / PiP modunda 4K ve Termal panellerini yer değiştir (X)")
        self.quick_before_btn = QPushButton("Öncesi")
        self.quick_before_btn.setToolTip("Rapor için onarım öncesi görseli yakala")
        self.quick_after_btn = QPushButton("Sonrası")
        self.quick_after_btn.setToolTip("Rapor için onarım sonrası görseli yakala")
        self.quick_report_btn = QPushButton("PDF (F12)")
        self.quick_report_btn.setObjectName("AccentBtn")
        self.quick_report_btn.setToolTip("PDF müşteri tamir raporu oluştur (F12)")
        self.help_btn = QPushButton("?")
        self.help_btn.setFixedWidth(26)
        self.help_btn.setToolTip("Klavye Kısayolları (H / ?)")
        self.toggle_panel_btn = QPushButton("Panel")
        self.toggle_panel_btn.setCheckable(True)
        self.toggle_panel_btn.setToolTip("Sağ ayar panelini gizle / göster")

        tlay.addWidget(self.freeze_btn)
        tlay.addWidget(self.reticle_btn)
        tlay.addWidget(self.curve_btn)
        tlay.addWidget(self.zoom_lbl)
        tlay.addWidget(self.reset_zoom_btn)
        tlay.addWidget(self.sync_zoom_btn)
        tlay.addWidget(self.swap_panels_btn)
        tlay.addWidget(self.quick_before_btn)
        tlay.addWidget(self.quick_after_btn)
        tlay.addWidget(self.quick_report_btn)
        tlay.addWidget(self.help_btn)
        tlay.addWidget(self.toggle_panel_btn)

        if self._enable_tray:
            self.tray_btn = QPushButton("Tepsiye Al")
            self.tray_btn.clicked.connect(self.enter_sleep_mode)
            tlay.addWidget(self.tray_btn)

        self.kiosk_reboot_btn: Optional[QPushButton] = None
        self.kiosk_shutdown_btn: Optional[QPushButton] = None
        self.kiosk_exit_btn: Optional[QPushButton] = None
        if self._kiosk_mode:
            self.kiosk_reboot_btn = QPushButton("Y. Başlat")
            self.kiosk_reboot_btn.setToolTip("Mini PC'yi yeniden başlat")
            self.kiosk_reboot_btn.clicked.connect(lambda: self._confirm_system_power("restart"))
            self.kiosk_shutdown_btn = QPushButton("Kapat")
            self.kiosk_shutdown_btn.setToolTip("Mini PC'yi güvenli kapat")
            self.kiosk_shutdown_btn.setObjectName("DangerBtn")
            self.kiosk_shutdown_btn.clicked.connect(lambda: self._confirm_system_power("shutdown"))
            self.kiosk_exit_btn = QPushButton("Masaüstü")
            self.kiosk_exit_btn.setToolTip("Kiosk modundan çıkıp masaüstüne dön (Ctrl+Shift+Alt+X)")
            self.kiosk_exit_btn.clicked.connect(self._exit_kiosk_to_desktop)
            tlay.addWidget(self.kiosk_reboot_btn)
            tlay.addWidget(self.kiosk_shutdown_btn)
            tlay.addWidget(self.kiosk_exit_btn)

        main_vbox.addWidget(top_bar)

        # Workspace body (maximized viewport + optional kiosk edge tab + collapsible side panel)
        body_hbox = QHBoxLayout()
        body_hbox.setContentsMargins(4, 4, 4, 4)
        body_hbox.setSpacing(6)

        self.viewport = ViewportWidget()
        self.thermal_curve_panel = ThermalCurvePanel()
        self.thermal_curve_panel.set_window_sec(self.cfg.thermal.curve_window_sec)
        self.thermal_curve_panel.set_auto_trigger(self.cfg.thermal.curve_auto_trigger)
        self.thermal_curve_panel.set_alarm_threshold(
            self.cfg.thermal.alarm_threshold_c, self.cfg.thermal.alarm_enabled
        )
        curve_vis = False if self._kiosk_mode else bool(self.cfg.thermal.curve_panel_visible)
        self.thermal_curve_panel.setVisible(curve_vis)
        self.curve_btn.setChecked(curve_vis)

        self.control_panel = ControlPanel()
        self.component_lens_panel = ComponentLensPanel()
        self.kiosk_edge_toggle_btn: Optional[QPushButton] = None

        self.right_tab_bar = QWidget()
        self.right_tab_bar.setFixedWidth(372)
        rt_lay = QHBoxLayout(self.right_tab_bar)
        rt_lay.setContentsMargins(0, 0, 0, 0)
        rt_lay.setSpacing(4)
        self.right_tab_control_btn = QPushButton("Ayarlar")
        self.right_tab_control_btn.setCheckable(True)
        self.right_tab_control_btn.setFixedHeight(26)
        self.right_tab_control_btn.clicked.connect(
            lambda: self._set_right_panel_tab("control", show_dock=True)
        )
        self.right_tab_component_btn = QPushButton("Komponent")
        self.right_tab_component_btn.setCheckable(True)
        self.right_tab_component_btn.setFixedHeight(26)
        self.right_tab_component_btn.clicked.connect(
            lambda: self._set_right_panel_tab("component", show_dock=True)
        )
        rt_lay.addWidget(self.right_tab_control_btn, 1)
        rt_lay.addWidget(self.right_tab_component_btn, 1)

        left_vbox = QVBoxLayout()
        left_vbox.setContentsMargins(0, 0, 0, 0)
        left_vbox.setSpacing(4)
        left_vbox.addWidget(self.viewport, 1)
        left_vbox.addWidget(self.thermal_curve_panel, 0)

        body_hbox.addLayout(left_vbox, 1)
        if self._kiosk_mode:
            self.kiosk_edge_toggle_btn = QPushButton("◀\nA\nY\nA\nR")
            self.kiosk_edge_toggle_btn.setFixedWidth(28)
            self.kiosk_edge_toggle_btn.setToolTip("Ayar Panelini Aç/Gizle")
            self.kiosk_edge_toggle_btn.setStyleSheet(
                "QPushButton { background:#1B1F24; color:#F59E0B; border:1px solid #36404E; font-weight:700; padding:6px 0px; }"
                "QPushButton:hover { border-color:#06B6D4; background:#262C34; }"
            )
            self.kiosk_edge_toggle_btn.clicked.connect(
                lambda: self.toggle_panel_btn.setChecked(not self.toggle_panel_btn.isChecked())
            )
            body_hbox.addWidget(self.kiosk_edge_toggle_btn, 0)

        right_vbox = QVBoxLayout()
        right_vbox.setContentsMargins(0, 0, 0, 0)
        right_vbox.setSpacing(4)
        right_vbox.addWidget(self.right_tab_bar, 0)
        right_vbox.addWidget(self.control_panel, 1)
        right_vbox.addWidget(self.component_lens_panel, 1)
        body_hbox.addLayout(right_vbox, 0)
        main_vbox.addLayout(body_hbox, 1)

        self._set_right_panel_tab("control", show_dock=not self._kiosk_mode)
        if self._kiosk_mode:
            self.right_tab_bar.setVisible(False)
            self.control_panel.setVisible(False)
            self.component_lens_panel.setVisible(False)
            self.toggle_panel_btn.setChecked(True)
            self.toggle_panel_btn.setText("Panel")

        # Status bar
        sb = QStatusBar()
        self.setStatusBar(sb)
        lens_lbl = QLabel("Lens:")
        lens_lbl.setStyleSheet("padding-left: 6px; color: #94A3B8; font-weight: 600;")
        self.sb_lens_combo = QComboBox()
        self.sb_lens_combo.setFixedHeight(22)
        self.sb_lens_combo.setMinimumWidth(110)
        self.sb_lens_combo.setMaximumWidth(155)
        self.sb_lens_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.sb_lens_combo.setToolTip(
            "Aktif lens profili (Cetvel ve eşleşen Hizalama profilini tek tıkla değiştirir)"
        )
        sb.addWidget(lens_lbl)
        sb.addWidget(self.sb_lens_combo)

        self.sb_micro_lbl = QLabel("Mikroskop: -")
        self.sb_therm_lbl = QLabel("Termal: -")
        self.sb_cursor_lbl = QLabel("İmleç: -")
        self.sb_minmax_lbl = QLabel("Min/Max: -")
        self.sb_alarm_lbl = QLabel("")
        self.sb_rec_lbl = QLabel("")
        for lbl in (
            self.sb_micro_lbl,
            self.sb_therm_lbl,
            self.sb_cursor_lbl,
            self.sb_minmax_lbl,
        ):
            lbl.setStyleSheet("padding: 0 10px;")
            sb.addWidget(lbl)
        sb.addPermanentWidget(self.sb_alarm_lbl)
        sb.addPermanentWidget(self.sb_rec_lbl)

    def _is_text_input_focused(self) -> bool:
        fw = QApplication.focusWidget()
        if fw is None:
            return False
        return fw.inherits("QLineEdit") or fw.inherits("QPlainTextEdit") or fw.inherits("QAbstractSpinBox")

    def _bind_shortcuts(self) -> None:
        bindings = [
            ("F1", lambda: self.set_display_mode(DisplayMode.MICROSCOPE_ONLY)),
            ("F2", lambda: self.set_display_mode(DisplayMode.THERMAL_ONLY)),
            ("F3", lambda: self.set_display_mode(DisplayMode.SPLIT_SCREEN)),
            ("F4", lambda: self.set_display_mode(DisplayMode.PIP)),
            ("F5", lambda: self.set_display_mode(DisplayMode.OVERLAY)),
            ("F6", lambda: self.set_display_mode(DisplayMode.SPLIT_FREEZE)),
            ("F7", self._capture_split_freeze_ref),
            ("F8", self._cycle_palette),
            ("F9", self._toggle_hotspot),
            ("F10", self._toggle_grid),
            ("F11", self._toggle_fullscreen),
            ("F12", self.open_report_dialog),
        ]
        for key, fn in bindings:
            sc = QShortcut(QKeySequence(key), self)
            sc.setContext(Qt.ShortcutContext.WindowShortcut)
            sc.activated.connect(fn)

        for key, fn in [
            ("Space", self._handle_space_shortcut),
            ("L", self.toggle_component_lens_mode),
            ("X", self.toggle_swap_panels),
            ("C", self._toggle_reticle),
            ("P", self._toggle_peak_hold),
            ("G", self._toggle_curve_panel),
            ("M", self._add_curve_marker),
            ("S", self._handle_s_shortcut),
            ("R", self._handle_r_shortcut),
            ("Shift+R", self.reset_zoom_pan),
            ("-", lambda: self._step_opacity(-5)),
            ("+", lambda: self._step_opacity(5)),
            ("=", lambda: self._step_opacity(5)),
            ("H", self.open_shortcuts_help),
            ("?", self.open_shortcuts_help),
        ]:
            sc = QShortcut(QKeySequence(key), self)
            sc.setContext(Qt.ShortcutContext.WindowShortcut)
            sc.activated.connect(lambda f=fn: (not self._is_text_input_focused()) and f())

        esc_sc = QShortcut(QKeySequence("Escape"), self)
        esc_sc.setContext(Qt.ShortcutContext.WindowShortcut)
        esc_sc.activated.connect(self._handle_escape_shortcut)

        if self._kiosk_mode:
            exit_sc = QShortcut(QKeySequence("Ctrl+Shift+Alt+X"), self)
            exit_sc.setContext(Qt.ShortcutContext.WindowShortcut)
            exit_sc.activated.connect(self._exit_kiosk_to_desktop)

    def _connect_signals(self) -> None:
        cp = self.control_panel
        vp = self.viewport

        # Toolbar
        self.freeze_btn.toggled.connect(self.set_frozen)
        self.reticle_btn.toggled.connect(self._set_reticle_enabled)
        self.curve_btn.toggled.connect(self._set_curve_panel_visible)
        self.reset_zoom_btn.clicked.connect(lambda _c=False: self.reset_zoom_pan("all"))
        self.sync_zoom_btn.toggled.connect(self._on_sync_zoom_toggled)
        self.swap_panels_btn.toggled.connect(self.set_swap_panels)
        self.quick_before_btn.clicked.connect(self.capture_before_snapshot)
        self.quick_after_btn.clicked.connect(self.capture_after_snapshot)
        self.quick_report_btn.clicked.connect(self.open_report_dialog)
        self.help_btn.clicked.connect(self.open_shortcuts_help)
        self.toggle_panel_btn.toggled.connect(self._toggle_side_panel)

        # Viewport -> State/Compositor
        vp.viewport_resized.connect(self.compositor_thread.set_canvas_size)
        vp.zoom_pan_changed.connect(self._on_zoom_pan_changed)
        vp.thermal_zoom_pan_changed.connect(self._on_thermal_zoom_pan_changed)
        vp.pip_rect_changed.connect(self._on_pip_rect_changed)
        vp.swap_panels_requested.connect(self.toggle_swap_panels)
        vp.split_ratio_changed.connect(self._on_split_ratio_changed)
        vp.split_ratio_committed.connect(self._on_split_ratio_committed)
        vp.roi_changed.connect(self._on_roi_changed)
        vp.spot_pin_added.connect(self._on_spot_pin_added)
        vp.reticle_pin_requested.connect(self._pin_reticle)
        vp.reticle_reset_requested.connect(self._reset_reticle)
        vp.line_added.connect(self._on_line_added)
        vp.rect_added.connect(self._on_rect_added)
        vp.calibration_line_drawn.connect(self._on_calibration_line_drawn)
        vp.homography_corner_moved.connect(self._on_homography_corner_moved)
        vp.cursor_telemetry.connect(self._on_cursor_telemetry)
        vp.alignment_drag_delta.connect(self._on_alignment_drag_delta)
        vp.alignment_scale_delta.connect(self._on_alignment_scale_delta)
        self.sb_lens_combo.currentTextChanged.connect(self._on_status_lens_changed)

        # Control Panel -> MainWindow
        cp.camera_selection_changed.connect(self._on_camera_selection_changed)
        cp.auto_power_mode_changed.connect(self._on_auto_power_mode_changed)
        cp.camera_aspect_mode_changed.connect(self._on_camera_aspect_mode_changed)
        cp.thermal_aspect_mode_changed.connect(self._on_thermal_aspect_mode_changed)
        cp.camera_transform_changed.connect(self._on_camera_transform_changed)
        cp.camera_uvc_changed.connect(self._on_camera_uvc_changed)
        cp.camera_driver_settings_requested.connect(self._open_microscope_driver_settings)
        cp.camera_uvc_reset_requested.connect(self._reset_camera_uvc)
        cp.uvc_preset_applied.connect(self._on_uvc_preset_applied)
        cp.refresh_cameras_requested.connect(lambda: self._refresh_cameras(initial=False))
        cp.kiosk_mode_pref_changed.connect(self._on_kiosk_pref_changed)
        cp.demo_fault_toggled.connect(self._on_demo_fault_toggled)

        cp.thermal_params_changed.connect(self._on_thermal_params_changed)
        cp.delta_capture_requested.connect(self._capture_delta_baseline)
        cp.delta_clear_requested.connect(self._clear_delta_baseline)
        cp.reticle_reset_requested.connect(self._reset_reticle)
        cp.peak_hold_reset_requested.connect(self._reset_peak_hold)
        cp.curve_panel_toggled.connect(self._set_curve_panel_visible)

        self.thermal_curve_panel.window_changed.connect(self._on_curve_window_changed)
        self.thermal_curve_panel.auto_trigger_changed.connect(self._on_curve_auto_trigger_changed)

        cp.alignment_changed.connect(self._on_alignment_ui_changed)
        cp.alignment_save_requested.connect(self._save_alignment_config)
        cp.alignment_reset_requested.connect(self._reset_alignment)
        cp.alignment_profile_selected.connect(self._select_alignment_profile)
        cp.alignment_profile_add.connect(self._add_alignment_profile)
        cp.alignment_profile_delete.connect(self._delete_alignment_profile)
        cp.homography_edit_toggled.connect(self._toggle_homography_edit)

        cp.ruler_profile_selected.connect(self._select_ruler_profile)
        cp.ruler_profile_add.connect(self._add_ruler_profile)
        cp.ruler_profile_delete.connect(self._delete_ruler_profile)
        cp.ruler_changed.connect(self._on_ruler_ui_changed)
        cp.tool_selected.connect(self._set_interaction_tool)
        cp.clear_measurements_requested.connect(self._clear_measurements)
        cp.clear_spot_pins_requested.connect(self._clear_spot_pins)

        cp.capture_before_requested.connect(self.capture_before_snapshot)
        cp.capture_after_requested.connect(self.capture_after_snapshot)
        cp.screenshot_requested.connect(self.capture_screenshot)
        cp.record_toggled.connect(self._toggle_recording)
        cp.report_dialog_requested.connect(self.open_report_dialog)
        cp.open_captures_folder_requested.connect(self._open_captures_folder)
        cp.component_lens_settings_saved.connect(self._apply_component_lens_config)

        # Threads -> UI
        self.micro_thread.status_changed.connect(self._on_micro_status)
        self.micro_thread.device_rebound.connect(self._on_micro_device_rebound)
        self.thermal_thread.status_changed.connect(self._on_thermal_status)
        self.thermal_thread.device_rebound.connect(self._on_thermal_device_rebound)
        self.compositor_thread.frame_composed.connect(self._on_frame_composed)

        # ComponentLens Panel
        clp = self.component_lens_panel
        clp.scan_requested.connect(self._scan_component_roi)
        clp.rotate_requested.connect(self._rotate_component_roi)
        clp.manual_lookup_requested.connect(self._manual_component_lookup)
        clp.ai_vision_requested.connect(self._analyze_component_with_ai)
        clp.learn_requested.connect(self._learn_component_to_db)
        clp.save_card_requested.connect(self._save_component_card)
        clp.add_to_report_requested.connect(self._add_component_to_report)
        clp.inventory_lookup_requested.connect(self._lookup_component_inventory)
        clp.elektro_adjust_requested.connect(self._adjust_elektro_stock)
        clp.elektro_quick_add_requested.connect(self._quick_add_to_elektro)
        clp.match_combo.currentIndexChanged.connect(lambda _idx: self._query_elektro_for_current())
        clp.uvc_ocr_preset_toggled.connect(self._toggle_component_ocr_uvc)
        clp.settings_requested.connect(self.open_component_lens_settings)
        clp.rescan_mode_requested.connect(lambda: self.set_component_lens_mode(True))
        clp.close_requested.connect(self._on_component_panel_close_requested)

    def _refresh_cameras(self, initial: bool = False) -> None:
        include_demo = not self._kiosk_mode or self._demo_forced
        devices = enumerate_cameras(include_demo=include_demo)
        allow_demo = self._demo_forced or (not self._kiosk_mode)

        micro_dev: Optional[CameraDevice] = None
        therm_dev: Optional[CameraDevice] = None

        if initial:
            if self._demo_forced:
                self.cfg.camera.microscope_index = DEMO_MICROSCOPE_INDEX
                self.cfg.camera.microscope_device_name = ""
                self.cfg.camera.microscope_device_path = ""
                self.cfg.camera.microscope_vid_pid = ""
                self.cfg.camera.thermal_index = DEMO_THERMAL_INDEX
                self.cfg.camera.thermal_device_name = ""
                self.cfg.camera.thermal_device_path = ""
                self.cfg.camera.thermal_vid_pid = ""
            else:
                micro_dev = resolve_camera_device(
                    devices,
                    saved_index=self.cfg.camera.microscope_index,
                    saved_name=self.cfg.camera.microscope_device_name,
                    saved_path=self.cfg.camera.microscope_device_path,
                    saved_vid_pid=self.cfg.camera.microscope_vid_pid,
                    prefer_p2pro=False,
                    allow_demo_fallback=allow_demo,
                )
                excl = {micro_dev.index} if (micro_dev and not micro_dev.is_demo) else set()
                therm_dev = resolve_camera_device(
                    devices,
                    saved_index=self.cfg.camera.thermal_index,
                    saved_name=self.cfg.camera.thermal_device_name,
                    saved_path=self.cfg.camera.thermal_device_path,
                    saved_vid_pid=self.cfg.camera.thermal_vid_pid,
                    exclude_indices=excl,
                    prefer_p2pro=True,
                    allow_demo_fallback=allow_demo,
                )

                changed = False
                if micro_dev is not None:
                    if (
                        self.cfg.camera.microscope_index != micro_dev.index
                        or self.cfg.camera.microscope_device_name != (micro_dev.raw_name or micro_dev.name)
                        or self.cfg.camera.microscope_device_path != micro_dev.device_path
                        or self.cfg.camera.microscope_vid_pid != micro_dev.vid_pid
                    ):
                        self.cfg.camera.microscope_index = micro_dev.index
                        self.cfg.camera.microscope_name = micro_dev.name
                        self.cfg.camera.microscope_device_name = micro_dev.raw_name or micro_dev.name
                        self.cfg.camera.microscope_device_path = micro_dev.device_path
                        self.cfg.camera.microscope_vid_pid = micro_dev.vid_pid
                        changed = True
                if therm_dev is not None:
                    if (
                        self.cfg.camera.thermal_index != therm_dev.index
                        or self.cfg.camera.thermal_device_name != (therm_dev.raw_name or therm_dev.name)
                        or self.cfg.camera.thermal_device_path != therm_dev.device_path
                        or self.cfg.camera.thermal_vid_pid != therm_dev.vid_pid
                    ):
                        self.cfg.camera.thermal_index = therm_dev.index
                        self.cfg.camera.thermal_name = therm_dev.name
                        self.cfg.camera.thermal_device_name = therm_dev.raw_name or therm_dev.name
                        self.cfg.camera.thermal_device_path = therm_dev.device_path
                        self.cfg.camera.thermal_vid_pid = therm_dev.vid_pid
                        changed = True
                if changed:
                    self.cfg_mgr.save()

        if initial and not self._demo_forced and self.cfg.camera.microscope_safe_startup_1080p:
            if (
                self.cfg.camera.microscope_width != 1920
                or self.cfg.camera.microscope_height != 1080
                or self.cfg.camera.microscope_fps != 60
            ):
                self.cfg.camera.microscope_width = 1920
                self.cfg.camera.microscope_height = 1080
                self.cfg.camera.microscope_fps = 60

        self.control_panel.populate_cameras(devices, self.cfg)

        m_idx = (
            WAITING_DEVICE_INDEX
            if (initial and not self._demo_forced and self._kiosk_mode and micro_dev is None)
            else self.cfg.camera.microscope_index
        )
        t_idx = (
            WAITING_DEVICE_INDEX
            if (initial and not self._demo_forced and self._kiosk_mode and therm_dev is None)
            else self.cfg.camera.thermal_index
        )

        self.micro_thread.configure(
            m_idx,
            self.cfg.camera.microscope_width,
            self.cfg.camera.microscope_height,
            self.cfg.camera.microscope_fps,
            device_name=self.cfg.camera.microscope_device_name,
            device_path=self.cfg.camera.microscope_device_path,
            vid_pid=self.cfg.camera.microscope_vid_pid,
            kiosk_strict=self._kiosk_mode and not self._demo_forced,
            exclude_indices={t_idx} if t_idx >= 0 else set(),
        )
        self.thermal_thread.configure(
            t_idx,
            device_name=self.cfg.camera.thermal_device_name,
            device_path=self.cfg.camera.thermal_device_path,
            vid_pid=self.cfg.camera.thermal_vid_pid,
            kiosk_strict=self._kiosk_mode and not self._demo_forced,
            exclude_indices={m_idx} if m_idx >= 0 else set(),
        )
        self.micro_thread.set_uvc_controls(
            self.cfg.camera.microscope_brightness,
            self.cfg.camera.microscope_exposure,
            self.cfg.camera.microscope_powerline_hz,
            contrast=self.cfg.camera.microscope_contrast,
            saturation=self.cfg.camera.microscope_saturation,
            sharpness=self.cfg.camera.microscope_sharpness,
            wb_temp=self.cfg.camera.microscope_wb_temp,
            apply_brightness=(self.cfg.camera.microscope_brightness != 0),
        )
        self._push_state_to_compositor()

    def _on_camera_selection_changed(
        self, micro_idx: int, width: int, height: int, fps: int, thermal_idx: int
    ) -> None:
        m_dev, t_dev = self.control_panel.selected_camera_devices()
        self.cfg.camera.microscope_index = micro_idx
        self.cfg.camera.microscope_width = width
        self.cfg.camera.microscope_height = height
        self.cfg.camera.microscope_fps = fps
        if m_dev is not None:
            self.cfg.camera.microscope_name = m_dev.name
            if m_dev.is_demo or micro_idx == DEMO_MICROSCOPE_INDEX:
                self.cfg.camera.microscope_device_name = ""
                self.cfg.camera.microscope_device_path = ""
                self.cfg.camera.microscope_vid_pid = ""
            else:
                self.cfg.camera.microscope_device_name = m_dev.raw_name or m_dev.name
                self.cfg.camera.microscope_device_path = m_dev.device_path
                self.cfg.camera.microscope_vid_pid = m_dev.vid_pid

        self.cfg.camera.thermal_index = thermal_idx
        if t_dev is not None:
            self.cfg.camera.thermal_name = t_dev.name
            if t_dev.is_demo or thermal_idx == DEMO_THERMAL_INDEX:
                self.cfg.camera.thermal_device_name = ""
                self.cfg.camera.thermal_device_path = ""
                self.cfg.camera.thermal_vid_pid = ""
            else:
                self.cfg.camera.thermal_device_name = t_dev.raw_name or t_dev.name
                self.cfg.camera.thermal_device_path = t_dev.device_path
                self.cfg.camera.thermal_vid_pid = t_dev.vid_pid

        self.cfg_mgr.save()

        self.micro_thread.configure(
            micro_idx,
            width,
            height,
            fps,
            device_name=self.cfg.camera.microscope_device_name,
            device_path=self.cfg.camera.microscope_device_path,
            vid_pid=self.cfg.camera.microscope_vid_pid,
            kiosk_strict=self._kiosk_mode and not self._demo_forced,
            exclude_indices={thermal_idx} if thermal_idx >= 0 else set(),
        )
        self.thermal_thread.configure(
            thermal_idx,
            device_name=self.cfg.camera.thermal_device_name,
            device_path=self.cfg.camera.thermal_device_path,
            vid_pid=self.cfg.camera.thermal_vid_pid,
            kiosk_strict=self._kiosk_mode and not self._demo_forced,
            exclude_indices={micro_idx} if micro_idx >= 0 else set(),
        )

    def _apply_camera_power_states(self) -> None:
        if self._sleeping:
            self.micro_thread.set_sleeping(True)
            self.thermal_thread.set_sleeping(True)
            return
        if self._component_lens_active:
            self.micro_thread.set_sleeping(False)
            keep_th = bool(self.cfg.component_lens.keep_thermal_active) or (
                not self.cfg.camera.auto_power_by_mode
            )
            self.thermal_thread.set_sleeping(not keep_th)
            return
        if self.cfg.camera.auto_power_by_mode:
            mode = self._state.display_mode
            self.micro_thread.set_sleeping(mode == DisplayMode.THERMAL_ONLY)
            self.thermal_thread.set_sleeping(mode == DisplayMode.MICROSCOPE_ONLY)
        else:
            self.micro_thread.set_sleeping(False)
            self.thermal_thread.set_sleeping(False)

    def _on_auto_power_mode_changed(self, enabled: bool) -> None:
        self.cfg.camera.auto_power_by_mode = bool(enabled)
        self._apply_camera_power_states()
        self.cfg_mgr.save()
        msg = (
            "Tekli modda (F1/F2) diğer kamera otomatik kapatılacak"
            if enabled
            else "Her iki kamera tüm modlarda açık kalacak"
        )
        self.viewport.show_toast(msg)

    def _on_camera_aspect_mode_changed(self, mode: str) -> None:
        self.cfg.camera.microscope_aspect_mode = str(mode or "fit")
        self._sync_state_from_config()
        self._push_state_to_compositor()
        self.cfg_mgr.save()

    def _on_thermal_aspect_mode_changed(self, mode: str) -> None:
        self.cfg.camera.thermal_aspect_mode = str(mode or "fit")
        self._sync_state_from_config()
        self._push_state_to_compositor()
        self.cfg_mgr.save()

    def _on_camera_transform_changed(
        self,
        micro_h: bool,
        micro_v: bool,
        micro_rot: int,
        thermal_h: bool,
        thermal_v: bool,
        thermal_rot: int,
    ) -> None:
        self.cfg.camera.microscope_flip_h = bool(micro_h)
        self.cfg.camera.microscope_flip_v = bool(micro_v)
        self.cfg.camera.microscope_rotation = int(micro_rot) % 360
        self.cfg.camera.thermal_flip_h = bool(thermal_h)
        self.cfg.camera.thermal_flip_v = bool(thermal_v)
        self.cfg.camera.thermal_rotation = int(thermal_rot) % 360
        self._sync_state_from_config()
        self._push_state_to_compositor()
        self.cfg_mgr.save()

    def _on_camera_uvc_changed(self, uvc: dict) -> None:
        cam = self.cfg.camera
        cam.microscope_brightness = int(uvc.get("brightness", 0))
        cam.microscope_exposure = int(uvc.get("exposure", 0))
        cam.microscope_contrast = int(uvc.get("contrast", -1))
        cam.microscope_saturation = int(uvc.get("saturation", -1))
        cam.microscope_sharpness = int(uvc.get("sharpness", -1))
        cam.microscope_wb_temp = int(uvc.get("wb_temp", 0))
        cam.microscope_powerline_hz = int(uvc.get("powerline_hz", 50))
        cam.microscope_safe_startup_1080p = bool(uvc.get("safe_startup_1080p", True))
        self.micro_thread.set_uvc_controls(
            cam.microscope_brightness,
            cam.microscope_exposure,
            cam.microscope_powerline_hz,
            contrast=cam.microscope_contrast,
            saturation=cam.microscope_saturation,
            sharpness=cam.microscope_sharpness,
            wb_temp=cam.microscope_wb_temp,
            apply_brightness=True,
        )
        self.cfg_mgr.save()

    def _open_microscope_driver_settings(self) -> None:
        if self.cfg.camera.microscope_index == DEMO_MICROSCOPE_INDEX:
            self.viewport.show_toast("Sürücü ayarları yalnızca fiziksel USB kamerada açılır")
            return
        self.micro_thread.open_driver_settings()
        self.viewport.show_toast("DirectShow kamera ayarları açılıyor...")

    def _reset_camera_uvc(self) -> None:
        cam = self.cfg.camera
        cam.microscope_brightness = 0
        cam.microscope_exposure = 0
        cam.microscope_contrast = -1
        cam.microscope_saturation = -1
        cam.microscope_sharpness = -1
        cam.microscope_wb_temp = 0
        cam.microscope_powerline_hz = 50
        self.control_panel.load_config(self.cfg)
        self.micro_thread.set_uvc_controls(
            0, 0, 50, contrast=-1, saturation=-1, sharpness=-1, wb_temp=0, apply_brightness=True
        )
        self.cfg_mgr.save()
        self.viewport.show_toast("Mikroskop UVC ayarları sıfırlandı")

    def _on_micro_device_rebound(self, dev: CameraDevice) -> None:
        if self.cfg.camera.microscope_index == DEMO_MICROSCOPE_INDEX:
            return
        self.cfg.camera.microscope_index = dev.index
        self.cfg.camera.microscope_name = dev.name
        self.cfg.camera.microscope_device_name = dev.raw_name or dev.name
        self.cfg.camera.microscope_device_path = dev.device_path
        self.cfg.camera.microscope_vid_pid = dev.vid_pid
        self.thermal_thread.set_exclude_indices({dev.index} if dev.index >= 0 else set())
        self.cfg_mgr.save()

    def _on_thermal_device_rebound(self, dev: CameraDevice) -> None:
        if self.cfg.camera.thermal_index == DEMO_THERMAL_INDEX:
            return
        self.cfg.camera.thermal_index = dev.index
        self.cfg.camera.thermal_name = dev.name
        self.cfg.camera.thermal_device_name = dev.raw_name or dev.name
        self.cfg.camera.thermal_device_path = dev.device_path
        self.cfg.camera.thermal_vid_pid = dev.vid_pid
        self.micro_thread.set_exclude_indices({dev.index} if dev.index >= 0 else set())
        self.cfg_mgr.save()

    def _on_kiosk_pref_changed(self, enabled: bool) -> None:
        self.cfg.kiosk_mode = bool(enabled)
        self.cfg_mgr.save()
        self.statusBar().showMessage(
            "Kiosk açılış tercihi kaydedildi (bir sonraki açılışta geçerli olur).", 4000
        )

    def _on_demo_fault_toggled(self, active: bool) -> None:
        self.micro_thread.set_demo_fault(active)
        self.thermal_thread.set_demo_fault(active)

    def set_display_mode(self, mode: DisplayMode) -> None:
        if self._component_lens_active:
            self.set_component_lens_mode(False, restore_display_mode=False)
        self._state.display_mode = mode
        self.cfg.display_mode = mode.value
        for m, btn in self.top_mode_btns.items():
            btn.setChecked(m == mode)
        self.viewport.set_display_mode(mode)
        self._refresh_zoom_label()
        self._apply_camera_power_states()
        self._push_state_to_compositor()
        self.cfg_mgr.save()

    def _capture_split_freeze_ref(self) -> None:
        if self.compositor_thread.capture_split_freeze_reference():
            self.set_display_mode(DisplayMode.SPLIT_FREEZE)
            self.viewport.show_toast("Kıyaslama referans karesi alındı")

    def _step_opacity(self, delta_pct: int) -> None:
        cur = self.control_panel.opacity_slider.value()
        nxt = max(0, min(100, cur + delta_pct))
        self.control_panel.opacity_slider.setValue(nxt)

    def _cycle_palette(self) -> None:
        combo = self.control_panel.palette_combo
        nxt = (combo.currentIndex() + 1) % combo.count()
        combo.setCurrentIndex(nxt)

    def _toggle_hotspot(self) -> None:
        chk = self.control_panel.hotspot_chk
        chk.setChecked(not chk.isChecked())

    def _toggle_grid(self) -> None:
        chk = self.control_panel.grid_chk
        chk.setChecked(not chk.isChecked())

    def _toggle_fullscreen(self) -> None:
        if self._kiosk_mode:
            return
        if self.isFullScreen():
            if self._was_maximized_before_fullscreen:
                self.showMaximized()
            else:
                self.showNormal()
        else:
            self._was_maximized_before_fullscreen = self.isMaximized()
            self.showFullScreen()

    def _set_right_panel_tab(self, tab: str, *, show_dock: bool = False) -> None:
        clean = "component" if tab == "component" else "control"
        self._right_panel_tab = clean
        dock_visible = show_dock or (not self.right_tab_bar.isHidden())
        self.right_tab_bar.setVisible(dock_visible)
        self.control_panel.setVisible(dock_visible and clean == "control")
        self.component_lens_panel.setVisible(dock_visible and clean == "component")

        for btn, is_active in (
            (self.right_tab_control_btn, clean == "control"),
            (self.right_tab_component_btn, clean == "component"),
        ):
            btn.blockSignals(True)
            btn.setChecked(is_active)
            btn.setObjectName("CyanBtn" if is_active else "")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
            btn.blockSignals(False)

        if show_dock:
            self.toggle_panel_btn.blockSignals(True)
            self.toggle_panel_btn.setChecked(False)
            self.toggle_panel_btn.blockSignals(False)
            if self.kiosk_edge_toggle_btn is not None:
                self.kiosk_edge_toggle_btn.setText("▶\nG\nİ\nZ\nL\nE")

    def _on_component_panel_close_requested(self) -> None:
        if self._component_lens_active:
            self.set_component_lens_mode(False)
        else:
            self._set_right_panel_tab("control", show_dock=True)

    def _toggle_side_panel(self, hidden: bool) -> None:
        self.right_tab_bar.setVisible(not hidden)
        self.control_panel.setVisible((not hidden) and self._right_panel_tab == "control")
        self.component_lens_panel.setVisible((not hidden) and self._right_panel_tab == "component")
        self.toggle_panel_btn.setText("Panel" if hidden else "Panel")
        if self.kiosk_edge_toggle_btn is not None:
            self.kiosk_edge_toggle_btn.setText(
                "◀\nA\nY\nA\nR" if hidden else "▶\nG\nİ\nZ\nL\nE"
            )

    def toggle_freeze(self) -> None:
        self.freeze_btn.setChecked(not self.freeze_btn.isChecked())

    def set_frozen(self, frozen: bool) -> None:
        self._frozen = bool(frozen)
        self.compositor_thread.set_frozen(self._frozen)
        self.thermal_curve_panel.set_external_paused(self._frozen or self._sleeping)
        self.freeze_btn.setText("Devam" if self._frozen else "Dondur")

    def _toggle_reticle(self) -> None:
        self._set_reticle_enabled(not self._state.reticle_enabled)

    def _set_reticle_enabled(self, enabled: bool) -> None:
        flag = bool(enabled)
        self.cfg.thermal.reticle_enabled = flag
        self._state.reticle_enabled = flag
        self.reticle_btn.blockSignals(True)
        self.reticle_btn.setChecked(flag)
        self.reticle_btn.blockSignals(False)
        self.control_panel.reticle_chk.blockSignals(True)
        self.control_panel.reticle_chk.setChecked(flag)
        self.control_panel.reticle_chk.blockSignals(False)
        self._push_state_to_compositor()
        self.cfg_mgr.save()

    def _pin_reticle(self, src_nx: float, src_ny: float) -> None:
        self._state.reticle_pinned = True
        self._state.reticle_pos_norm = (
            max(0.0, min(1.0, float(src_nx))),
            max(0.0, min(1.0, float(src_ny))),
        )
        if not self._state.reticle_enabled:
            self._set_reticle_enabled(True)
        else:
            self._push_state_to_compositor()
        self.viewport.show_toast("Hedef kilitlendi (Ctrl+Sağ Tık: Merkeze Sıfırla)")

    def _reset_reticle(self) -> None:
        self._state.reticle_pinned = False
        self._state.reticle_pos_norm = (0.5, 0.5)
        self._push_state_to_compositor()
        self.viewport.show_toast("Hedef ekran merkezine sıfırlandı")

    def _toggle_curve_panel(self) -> None:
        self._set_curve_panel_visible(not self.thermal_curve_panel.isVisible())

    def _set_curve_panel_visible(self, visible: bool) -> None:
        flag = bool(visible)
        self.thermal_curve_panel.setVisible(flag)
        self.curve_btn.blockSignals(True)
        self.curve_btn.setChecked(flag)
        self.curve_btn.blockSignals(False)
        self.control_panel.curve_panel_chk.blockSignals(True)
        self.control_panel.curve_panel_chk.setChecked(flag)
        self.control_panel.curve_panel_chk.blockSignals(False)
        if not self._kiosk_mode:
            self.cfg.thermal.curve_panel_visible = flag
            self.cfg_mgr.save()

    def _add_curve_marker(self) -> None:
        self.thermal_curve_panel.add_marker("Voltaj")
        self.viewport.show_toast("Grafiğe olay işareti eklendi (Voltaj)")

    def _on_curve_window_changed(self, seconds: int) -> None:
        self.cfg.thermal.curve_window_sec = 120 if int(seconds) >= 120 else 60
        self.cfg_mgr.save()

    def _on_curve_auto_trigger_changed(self, enabled: bool) -> None:
        self.cfg.thermal.curve_auto_trigger = bool(enabled)
        self.cfg_mgr.save()

    def _refresh_zoom_label(self) -> None:
        mz = float(self._state.digital_zoom)
        tz = float(self._state.thermal_zoom)
        mode = self._state.display_mode
        if mode == DisplayMode.SPLIT_SCREEN:
            sync_tag = " 🔗" if self._state.sync_zoom else ""
            if self._state.swap_panels:
                self.zoom_lbl.setText(f"T:{tz:.1f}x | 4K:{mz:.1f}x{sync_tag}")
            else:
                self.zoom_lbl.setText(f"4K:{mz:.1f}x | T:{tz:.1f}x{sync_tag}")
        elif mode == DisplayMode.PIP:
            sync_tag = " 🔗" if self._state.sync_zoom else ""
            if self._state.swap_panels:
                self.zoom_lbl.setText(f"T:{tz:.1f}x | PiP 4K:{mz:.1f}x{sync_tag}")
            else:
                self.zoom_lbl.setText(f"4K:{mz:.1f}x | T:{tz:.1f}x{sync_tag}")
        elif mode == DisplayMode.THERMAL_ONLY:
            self.zoom_lbl.setText(f"Termal: {tz:.1f}x")
        else:
            self.zoom_lbl.setText(f"Zoom: {mz:.1f}x")

    def reset_zoom_pan(self, target: str = "all") -> None:
        clean = str(target or "all").lower()
        if clean in ("all", "micro"):
            self._state.digital_zoom = 1.0
            self._state.pan_norm_x = 0.5
            self._state.pan_norm_y = 0.5
            self.viewport.set_zoom_pan(1.0, 0.5, 0.5)
        if clean in ("all", "thermal"):
            self._state.thermal_zoom = 1.0
            self._state.thermal_pan_nx = 0.5
            self._state.thermal_pan_ny = 0.5
            self.viewport.set_thermal_zoom_pan(1.0, 0.5, 0.5)
        self._refresh_zoom_label()
        self._push_state_to_compositor()

    def _on_zoom_pan_changed(self, zoom: float, pan_nx: float, pan_ny: float) -> None:
        self._state.digital_zoom = zoom
        self._state.pan_norm_x = pan_nx
        self._state.pan_norm_y = pan_ny
        self._refresh_zoom_label()
        self._push_state_to_compositor()

    def _on_thermal_zoom_pan_changed(self, zoom: float, pan_nx: float, pan_ny: float) -> None:
        self._state.thermal_zoom = zoom
        self._state.thermal_pan_nx = pan_nx
        self._state.thermal_pan_ny = pan_ny
        self._refresh_zoom_label()
        self._push_state_to_compositor()

    def _on_sync_zoom_toggled(self, enabled: bool) -> None:
        flag = bool(enabled)
        self._state.sync_zoom = flag
        self.viewport.set_sync_zoom(flag)
        self._refresh_zoom_label()
        self._push_state_to_compositor()
        self.viewport.show_toast(
            "4K + Termal Senkron Zoom Açık" if flag else "Kamera Zoom'ları Bağımsız"
        )

    def toggle_swap_panels(self) -> None:
        self.set_swap_panels(not self._state.swap_panels)

    def set_swap_panels(self, swapped: bool) -> None:
        flag = bool(swapped)
        self._state.swap_panels = flag
        self.cfg.swap_camera_panels = flag
        self.swap_panels_btn.blockSignals(True)
        self.swap_panels_btn.setChecked(flag)
        self.swap_panels_btn.blockSignals(False)
        self.viewport.set_swap_panels(flag)
        self._refresh_zoom_label()
        self._push_state_to_compositor()
        self.cfg_mgr.save()
        if self._state.display_mode == DisplayMode.PIP:
            msg = "PiP Değiştirildi: Termal Tam Ekran | 4K PiP" if flag else "PiP Normal: 4K Tam Ekran | Termal PiP"
        else:
            msg = "Paneller Değiştirildi: Termal (Sol) | 4K (Sağ)" if flag else "Paneller Normal: 4K (Sol) | Termal (Sağ)"
        self.viewport.show_toast(msg)

    def _on_split_ratio_changed(self, ratio: float) -> None:
        clamped = max(0.30, min(0.70, float(ratio)))
        self._state.split_ratio = clamped
        self.viewport.set_split_ratio(clamped)
        self._push_state_to_compositor()

    def _on_split_ratio_committed(self, ratio: float) -> None:
        clamped = max(0.30, min(0.70, float(ratio)))
        self._state.split_ratio = clamped
        self.cfg.split_ratio = clamped
        self.viewport.set_split_ratio(clamped)
        self._push_state_to_compositor()
        self.cfg_mgr.save()

    def _on_pip_rect_changed(self, rect_norm: list[float]) -> None:
        self._state.pip_rect_norm = list(rect_norm)
        self.cfg.pip_rect_norm = list(rect_norm)
        self._push_state_to_compositor()

    def _on_thermal_params_changed(self) -> None:
        cp = self.control_panel
        th = self.cfg.thermal
        th.opacity = cp.opacity_slider.value() / 100.0
        th.palette = cp.palette_combo.currentText()
        th.hotspot_enabled = cp.hotspot_chk.isChecked()
        th.reticle_enabled = cp.reticle_chk.isChecked()
        th.reticle_sample_size = int(cp.reticle_sample_combo.currentData() or 3)
        th.colorbar_enabled = cp.colorbar_chk.isChecked()
        th.span_lock_enabled = cp.span_lock_chk.isChecked()
        th.span_min_c = cp.span_min_spin.value()
        th.span_max_c = cp.span_max_spin.value()
        th.emissivity = cp.emissivity_slider.value() / 100.0
        th.ambient_c = cp.ambient_spin.value()
        th.offset_c = cp.offset_spin.value()
        th.alarm_enabled = cp.alarm_chk.isChecked()
        th.alarm_threshold_c = cp.alarm_spin.value()
        th.alarm_sound_enabled = cp.alarm_sound_chk.isChecked()
        th.alarm_auto_snapshot = cp.alarm_auto_snap_chk.isChecked()
        th.isotherm_enabled = cp.isotherm_chk.isChecked()
        th.isotherm_threshold_c = cp.isotherm_spin.value()
        th.msx_enabled = cp.msx_chk.isChecked()
        th.msx_strength = cp.msx_slider.value() / 100.0
        th.peak_hold_enabled = cp.peak_hold_chk.isChecked()
        decay_val = cp.peak_hold_decay_combo.currentData()
        th.peak_hold_decay_sec = float(decay_val) if decay_val is not None else 10.0

        self._sync_state_from_config()
        self.reticle_btn.blockSignals(True)
        self.reticle_btn.setChecked(bool(th.reticle_enabled))
        self.reticle_btn.blockSignals(False)
        self.thermal_curve_panel.set_alarm_threshold(th.alarm_threshold_c, th.alarm_enabled)
        self._push_state_to_compositor()

    def _on_uvc_preset_applied(self, name: str) -> None:
        self.viewport.show_toast(f"Işık modu: {name}")
        self.statusBar().showMessage(f"UVC ışık modu uygulandı: {name}", 3000)

    def _toggle_peak_hold(self) -> None:
        flag = not self.cfg.thermal.peak_hold_enabled
        self.cfg.thermal.peak_hold_enabled = flag
        self.control_panel.peak_hold_chk.blockSignals(True)
        self.control_panel.peak_hold_chk.setChecked(flag)
        self.control_panel.peak_hold_chk.blockSignals(False)
        self._sync_state_from_config()
        self._push_state_to_compositor()
        self.cfg_mgr.save()
        self.viewport.show_toast("Tepe Tut (Peak Hold) AÇIK" if flag else "Tepe Tut (Peak Hold) KAPALI")

    def _reset_peak_hold(self) -> None:
        self.compositor_thread.reset_peak_hold()
        self.viewport.show_toast("Tepe Tut izi sıfırlandı")

    def _capture_delta_baseline(self) -> None:
        if self.compositor_thread.capture_delta_baseline():
            self.statusBar().showMessage("ΔT kısa devre referans zemini alındı.", 3000)

    def _clear_delta_baseline(self) -> None:
        self.compositor_thread.clear_delta_baseline()
        self.statusBar().showMessage("ΔT referansı sıfırlandı.", 3000)

    def _on_alignment_ui_changed(self) -> None:
        cp = self.control_panel
        prof = self.cfg.current_alignment()
        prof.mode = str(cp.align_mode_combo.currentData() or "affine")
        prof.offset_x = float(cp.align_x_slider.value())
        prof.offset_y = float(cp.align_y_slider.value())
        prof.scale = float(cp.align_scale_slider.value()) / 100.0
        prof.rotation_deg = float(cp.align_rot_slider.value()) / 2.0
        prof.flip_h = cp.flip_h_chk.isChecked()
        prof.flip_v = cp.flip_v_chk.isChecked()
        self._state.alignment = prof
        self._push_state_to_compositor()

    def _on_alignment_drag_delta(self, dx_px: float, dy_px: float) -> None:
        prof = self.cfg.current_alignment()
        if prof.mode != "affine":
            prof.mode = "affine"
        prof.offset_x = max(-400.0, min(400.0, prof.offset_x + float(dx_px)))
        prof.offset_y = max(-400.0, min(400.0, prof.offset_y + float(dy_px)))
        self._state.alignment = prof
        self.control_panel.set_alignment_fields_silent(prof)
        self._push_state_to_compositor()
        self.statusBar().showMessage(
            f"Hizalama: X={prof.offset_x:.0f} px, Y={prof.offset_y:.0f} px, Ölçek={prof.scale:.2f}x",
            2500,
        )

    def _on_alignment_scale_delta(self, d_scale: float) -> None:
        prof = self.cfg.current_alignment()
        if prof.mode != "affine":
            prof.mode = "affine"
        prof.scale = round(max(0.20, min(3.00, prof.scale + float(d_scale))), 2)
        self._state.alignment = prof
        self.control_panel.set_alignment_fields_silent(prof)
        self._push_state_to_compositor()
        self.statusBar().showMessage(
            f"Hizalama: X={prof.offset_x:.0f} px, Y={prof.offset_y:.0f} px, Ölçek={prof.scale:.2f}x",
            2500,
        )

    def _save_alignment_config(self) -> None:
        self.cfg_mgr.save()
        self.statusBar().showMessage("Hizalama kalibrasyonu config.json dosyasına kaydedildi.", 3000)

    def _reset_alignment(self) -> None:
        name = self.cfg.active_alignment_profile
        self.cfg.alignment_profiles[name] = AlignmentProfile(name=name)
        self._state.alignment = self.cfg.current_alignment()
        self.control_panel.load_config(self.cfg)
        self._push_state_to_compositor()
        self.cfg_mgr.save()

    def _select_alignment_profile(self, name: str) -> None:
        if name in self.cfg.alignment_profiles:
            self.cfg.active_alignment_profile = name
            self._state.alignment = self.cfg.current_alignment()
            self.control_panel.load_config(self.cfg)
            self._push_state_to_compositor()

    def _add_alignment_profile(self) -> None:
        name, ok = QInputDialog.getText(self, "Yeni Hizalama Profili", "Profil adı:")
        if ok and name.strip():
            clean = name.strip()
            cur = self.cfg.current_alignment()
            self.cfg.alignment_profiles[clean] = AlignmentProfile(
                name=clean,
                mode=cur.mode,
                offset_x=cur.offset_x,
                offset_y=cur.offset_y,
                scale=cur.scale,
                rotation_deg=cur.rotation_deg,
                flip_h=cur.flip_h,
                flip_v=cur.flip_v,
                homography_dst_norm=[list(p) for p in cur.homography_dst_norm],
            )
            self.cfg.active_alignment_profile = clean
            self.cfg_mgr.save()
            self.control_panel.load_config(self.cfg)
            self._push_state_to_compositor()

    def _delete_alignment_profile(self) -> None:
        if len(self.cfg.alignment_profiles) <= 1:
            return
        cur = self.cfg.active_alignment_profile
        self.cfg.alignment_profiles.pop(cur, None)
        self.cfg.active_alignment_profile = next(iter(self.cfg.alignment_profiles))
        self.cfg_mgr.save()
        self.control_panel.load_config(self.cfg)
        self._push_state_to_compositor()

    def _toggle_homography_edit(self, enabled: bool) -> None:
        self._state.show_homography_handles = enabled
        if enabled:
            prof = self.cfg.current_alignment()
            prof.mode = "homography"
            self.control_panel.load_config(self.cfg)
            self._set_interaction_tool(InteractionTool.HOMOGRAPHY_CALIBRATE)
        else:
            self._set_interaction_tool(InteractionTool.NONE)
        self._push_state_to_compositor()

    def _on_homography_corner_moved(self, idx: int, nx: float, ny: float) -> None:
        prof = self.cfg.current_alignment()
        if 0 <= idx < len(prof.homography_dst_norm):
            prof.homography_dst_norm[idx] = [nx, ny]
            prof.mode = "homography"
            self._state.alignment = prof
            self._push_state_to_compositor()

    def _refresh_status_lens_combo(self) -> None:
        self.sb_lens_combo.blockSignals(True)
        try:
            self.sb_lens_combo.clear()
            for name in self.cfg.ruler_profiles:
                self.sb_lens_combo.addItem(name)
            self.sb_lens_combo.setCurrentText(self.cfg.active_ruler_profile)
        finally:
            self.sb_lens_combo.blockSignals(False)

    def _on_status_lens_changed(self, name: str) -> None:
        if not name or name not in self.cfg.ruler_profiles:
            return
        self.cfg.active_ruler_profile = name
        matched_align = name in self.cfg.alignment_profiles
        if matched_align:
            self.cfg.active_alignment_profile = name
        self._sync_state_from_config()
        self.control_panel.load_config(self.cfg)
        self._push_state_to_compositor()
        self.cfg_mgr.save()
        msg = f"Lens + Hizalama: {name}" if matched_align else f"Lens profili: {name}"
        self.viewport.show_toast(msg)

    def _select_ruler_profile(self, name: str) -> None:
        if name in self.cfg.ruler_profiles:
            self.cfg.active_ruler_profile = name
            self._sync_state_from_config()
            self.control_panel.load_config(self.cfg)
            self._refresh_status_lens_combo()
            self._push_state_to_compositor()

    def _add_ruler_profile(self) -> None:
        name, ok = QInputDialog.getText(self, "Yeni Optik Zoom Profili", "Profil adı:")
        if ok and name.strip():
            clean = name.strip()
            cur = self.cfg.current_ruler()
            self.cfg.ruler_profiles[clean] = RulerProfile(
                name=clean,
                px_per_mm=cur.px_per_mm,
                calibrated_width=cur.calibrated_width,
                calibrated_height=cur.calibrated_height,
                grid_enabled=cur.grid_enabled,
                grid_spacing_mm=cur.grid_spacing_mm,
            )
            self.cfg.active_ruler_profile = clean
            self.cfg_mgr.save()
            self.control_panel.load_config(self.cfg)
            self._refresh_status_lens_combo()
            self._push_state_to_compositor()

    def _delete_ruler_profile(self) -> None:
        if len(self.cfg.ruler_profiles) <= 1:
            return
        cur = self.cfg.active_ruler_profile
        self.cfg.ruler_profiles.pop(cur, None)
        self.cfg.active_ruler_profile = next(iter(self.cfg.ruler_profiles))
        self.cfg_mgr.save()
        self.control_panel.load_config(self.cfg)
        self._refresh_status_lens_combo()
        self._push_state_to_compositor()

    def _on_ruler_ui_changed(self) -> None:
        prof = self.cfg.current_ruler()
        prof.grid_enabled = self.control_panel.grid_chk.isChecked()
        prof.grid_spacing_mm = float(self.control_panel.grid_spacing_combo.currentData() or 1.0)
        self._state.grid_enabled = prof.grid_enabled
        self._state.grid_spacing_mm = prof.grid_spacing_mm
        self._push_state_to_compositor()
        self.cfg_mgr.save()

    def _set_interaction_tool(self, tool: InteractionTool) -> None:
        self.viewport.set_tool(tool)
        self.control_panel.set_active_tool_button(tool)
        if tool != InteractionTool.HOMOGRAPHY_CALIBRATE and self._state.show_homography_handles:
            self._state.show_homography_handles = False
            self._push_state_to_compositor()

    def _on_roi_changed(self, roi_norm) -> None:
        self._state.roi_norm = roi_norm
        self._push_state_to_compositor()

    def _on_spot_pin_added(self, nx: float, ny: float) -> None:
        if len(self._state.spot_pins_norm) >= 8:
            self._state.spot_pins_norm.pop(0)
        self._state.spot_pins_norm.append((float(nx), float(ny)))
        self._push_state_to_compositor()
        self.viewport.show_toast(f"Sıcaklık pini P{len(self._state.spot_pins_norm)} eklendi", 1600)

    def _clear_spot_pins(self) -> None:
        self._state.spot_pins_norm.clear()
        self._push_state_to_compositor()
        self.viewport.show_toast("Sıcaklık pinleri temizlendi", 1500)

    def _on_line_added(self, p1n: tuple, p2n: tuple) -> None:
        self._state.lines_norm.append((p1n, p2n))
        self._push_state_to_compositor()

    def _on_rect_added(self, p1n: tuple, p2n: tuple) -> None:
        self._state.rects_norm.append((p1n, p2n))
        self._push_state_to_compositor()

    def _on_calibration_line_drawn(self, p1n: tuple, p2n: tuple) -> None:
        self._state.calibration_line_norm = (p1n, p2n)
        self._push_state_to_compositor()

        real_mm, ok = QInputDialog.getDouble(
            self,
            "Cetvel Kalibrasyon Sihirbazı",
            "Çizilen referans uzunluğun gerçek değeri (mm):",
            value=5.0,
            minValue=0.05,
            maxValue=500.0,
            decimals=2,
        )
        self._state.calibration_line_norm = None
        if ok and real_mm > 0:
            meta = self.compositor_thread.get_latest_meta()
            cw = meta.canvas_w if meta else 1280
            ch = meta.canvas_h if meta else 720
            if meta and meta.micro_dst_rect is not None:
                ref_w = meta.micro_dst_rect[2]
            elif meta and meta.display_mode in (DisplayMode.SPLIT_SCREEN, DisplayMode.SPLIT_FREEZE):
                ref_w = cw // 2
            else:
                ref_w = cw
            p1 = (p1n[0] * cw, p1n[1] * ch)
            p2 = (p2n[0] * cw, p2n[1] * ch)
            try:
                MetricRuler.calibrate_from_two_points(
                    p1,
                    p2,
                    real_mm,
                    self.cfg.current_ruler(),
                    ref_w,
                    ch,
                    self._state.digital_zoom,
                )
                self.cfg_mgr.save()
                self.control_panel.load_config(self.cfg)
                self.statusBar().showMessage(
                    f"Cetvel kalibre edildi: {self.cfg.current_ruler().px_per_mm:.1f} px/mm",
                    4000,
                )
            except ValueError as exc:
                QMessageBox.warning(self, "Kalibrasyon Hatası", str(exc))

        self._set_interaction_tool(InteractionTool.NONE)
        self._push_state_to_compositor()

    def _clear_measurements(self) -> None:
        self._state.roi_norm = None
        self._state.lines_norm.clear()
        self._state.rects_norm.clear()
        self._push_state_to_compositor()

    def _on_cursor_telemetry(self, _nx: float, _ny: float, temp_val) -> None:
        if temp_val is None:
            self.sb_cursor_lbl.setText("İmleç: -")
        else:
            unit = "ΔT" if self._state and self.compositor_thread.get_latest_meta() and self.compositor_thread.get_latest_meta().is_delta else "°C"
            self.sb_cursor_lbl.setText(f"İmleç: {temp_val:.1f} {unit}")

    def _on_micro_status(self, text: str, fps: float) -> None:
        self.sb_micro_lbl.setText(f"{text} | {fps:.1f} FPS")
        if any(k in text for k in ("Boşta", "Bekleniyor", "Koptu", "Kapalı")):
            self.sb_micro_lbl.setStyleSheet("color:#F59E0B; font-weight:600; padding: 0 10px;")
        else:
            self.sb_micro_lbl.setStyleSheet("padding: 0 10px;")

    def _on_thermal_status(self, text: str, fps: float, _rad: bool) -> None:
        self.sb_therm_lbl.setText(f"{text} | {fps:.1f} FPS")
        if any(k in text for k in ("Boşta", "Bekleniyor", "Koptu", "Kapalı")):
            self.sb_therm_lbl.setStyleSheet("color:#F59E0B; font-weight:600; padding: 0 10px;")
        else:
            self.sb_therm_lbl.setStyleSheet("padding: 0 10px;")

    def _on_frame_composed(self, qimage, meta: CompositeMeta) -> None:
        self.viewport.update_frame(qimage, meta)

        if self._video_writer is not None:
            self._video_writer.enqueue_frame(meta.composed_bgr)

        if meta.min_c is not None and meta.max_c is not None:
            unit = "ΔT" if meta.is_delta else "°C"
            tgt_part = (
                f"  |  Hedef: {meta.target_temp_c:.1f} {unit}"
                if meta.target_temp_c is not None
                else ""
            )
            self.sb_minmax_lbl.setText(
                f"Min: {meta.min_c:.1f} {unit}  |  Max: {meta.max_c:.1f} {unit}{tgt_part}"
            )
            now = time.monotonic()
            if now - self._last_curve_push >= 0.20:
                roi_max = meta.roi_stats["max_c"] if meta.roi_stats else None
                self.thermal_curve_panel.push_sample(
                    target_c=meta.target_temp_c,
                    max_c=meta.max_c,
                    roi_max_c=roi_max,
                    is_delta=meta.is_delta,
                    target_pinned=self._state.reticle_pinned,
                    now_mono=now,
                )
                self._last_curve_push = now
        else:
            self.sb_minmax_lbl.setText("Min/Max: Standart UVC")

        if meta.alarm_active:
            self.sb_alarm_lbl.setText("  ⚠ SICAKLIK ALARMI  ")
            self.sb_alarm_lbl.setStyleSheet(
                "background:#DC2626; color:#FFFFFF; font-weight:700; border-radius:3px;"
            )
            now_mono = time.monotonic()
            if self.cfg.thermal.alarm_sound_enabled and (now_mono - self._last_alarm_beep >= 2.0):
                self._last_alarm_beep = now_mono
                if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
                    try:
                        import winsound

                        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
                    except Exception:
                        QApplication.beep()
            if self.cfg.thermal.alarm_auto_snapshot and not self._alarm_snap_taken_for_episode:
                self._alarm_snap_taken_for_episode = True
                snap_path = save_screenshot_png(meta.composed_bgr.copy())
                self.viewport.show_toast(f"Alarm PNG kaydedildi: {snap_path.name}")
        else:
            self._alarm_snap_taken_for_episode = False
            self.sb_alarm_lbl.setText("")
            self.sb_alarm_lbl.setStyleSheet("")

    def _take_live_snapshot_tuple(
        self,
    ) -> Optional[tuple[np.ndarray, Optional[float], str]]:
        meta = self.compositor_thread.render_full_res_snapshot()
        if meta is None:
            meta = self.compositor_thread.get_latest_meta()
        if meta is None:
            return None
        ts = datetime.now().strftime("%H:%M:%S")
        return (meta.composed_bgr.copy(), meta.max_c, ts)

    def capture_before_snapshot(self) -> bool:
        snap = self._take_live_snapshot_tuple()
        if snap is None:
            return False
        self._before_snapshot = snap
        self.control_panel.set_before_status(snap[1], snap[2])
        self.viewport.trigger_flash()
        self.statusBar().showMessage("Onarım Öncesi görsel hafızaya alındı.", 3000)
        self.viewport.show_toast("Onarım Öncesi görsel yakalandı")
        return True

    def capture_after_snapshot(self) -> bool:
        snap = self._take_live_snapshot_tuple()
        if snap is None:
            return False
        self._after_snapshot = snap
        self.control_panel.set_after_status(snap[1], snap[2])
        self.viewport.trigger_flash()
        self.statusBar().showMessage("Onarım Sonrası görsel hafızaya alındı.", 3000)
        self.viewport.show_toast("Onarım Sonrası görsel yakalandı")
        return True

    def capture_screenshot(self) -> Optional[str]:
        snap = self._take_live_snapshot_tuple()
        if snap is None:
            return None
        path = save_screenshot_png(snap[0])
        self.viewport.trigger_flash()
        self.statusBar().showMessage(f"PNG kaydedildi: {path.name}", 4000)
        self.viewport.show_toast(f"Kaydedildi: {path.name}")
        return str(path)

    def _toggle_recording(self, active: bool) -> None:
        if active:
            if self._video_writer is not None:
                return
            self._video_writer = VideoWriterThread(fps=25.0, parent=self)
            self._video_writer.recording_stopped.connect(self._on_video_stopped)
            out_path = self._video_writer.start_recording()
            self.control_panel.record_btn.setText("Video Kaydını Durdur")
            self._rec_timer.start()
            self.statusBar().showMessage(f"Video kaydı başladı: {out_path.name}", 3000)
        else:
            self._stop_recording()

    def _stop_recording(self) -> None:
        self._rec_timer.stop()
        if self._video_writer is not None:
            self._video_writer.stop_recording()
            self._video_writer = None
        self.control_panel.record_btn.blockSignals(True)
        self.control_panel.record_btn.setChecked(False)
        self.control_panel.record_btn.setText("MP4 Video Kaydını Başlat")
        self.control_panel.record_btn.blockSignals(False)
        self.sb_rec_lbl.setText("")

    def _update_recording_timer(self) -> None:
        if self._video_writer is None:
            return
        elapsed = int(time.monotonic() - self._video_writer.start_time)
        mins, secs = divmod(elapsed, 60)
        self.sb_rec_lbl.setText(f"  ● REC {mins:02d}:{secs:02d}  ")
        self.sb_rec_lbl.setStyleSheet("color:#EF4444; font-weight:700;")

    def _on_video_stopped(self, path: str) -> None:
        fname = os.path.basename(path)
        self.statusBar().showMessage(f"Video kaydedildi: {fname}", 4000)
        self.viewport.show_toast(f"Video kaydedildi: {fname}")

    def _open_captures_folder(self) -> None:
        try:
            os.startfile(str(captures_dir()))
        except Exception as exc:
            QMessageBox.warning(self, "Klasör Açılamadı", str(exc))

    def open_shortcuts_help(self) -> None:
        help_text = (
            "<b>Görüntüleme Modları</b><br>"
            "• <b>F1</b>: 4K Mikroskop<br>"
            "• <b>F2</b>: Termal Kamera<br>"
            "• <b>F3</b>: Yan Yana (4K + Termal)<br>"
            "• <b>F4</b>: PiP Pencere (Sürükle / Boyutlandır)<br>"
            "• <b>F5</b>: Termal Bindirme (Overlay)<br>"
            "• <b>F6</b>: Referans / Canlı Kıyaslama<br>"
            "• <b>F7</b>: Kıyaslama için Referans Karesi Al<br><br>"
            "<b>Termal &amp; Görünüm</b><br>"
            "• <b>- / +</b>: Termal opaklık (%5 azalt / artır)<br>"
            "• <b>F8</b>: Termal renk paletini değiştir<br>"
            "• <b>F9</b>: Otomatik Max/Min işaretçisi<br>"
            "• <b>F10</b>: Milimetrik referans ızgara<br>"
            "• <b>F11</b>: Tam ekran (Masaüstü modu)<br>"
            "• <b>F12</b>: PDF Müşteri Tamir Raporu<br><br>"
            "<b>Diğer İşlemler</b><br>"
            "• <b>Space</b>: Görüntüyü dondur / devam et<br>"
            "• <b>L</b>: ComponentLens SMD Parça Tanıma modunu aç/kapat<br>"
            "• <b>Space / R / S / Esc</b> (ComponentLens'te): ROI Tara / 90° Döndür / Kart Kaydet / Çık<br>"
            "• <b>Shift + R</b>: Her modda Zoom / Pan sıfırla (1.0x)<br>"
            "• <b>C</b>: Merkez hedefleme artısını aç / kapat<br>"
            "• <b>P</b>: Tepe Tut (Peak Hold) aç / kapat<br>"
            "• <b>Ctrl + Sol Tık / Sağ Tık</b>: Hedef artısını kilitle / merkeze sıfırla<br>"
            "• <b>Alt + Sol Sürükle / Tekerlek</b>: Canlı termal hizalama (X/Y &amp; Ölçek)<br>"
            "• <b>G / M</b>: Sıcaklık-zaman grafiği / olay işareti (Voltaj)<br>"
            "• <b>S</b>: Anlık PNG ekran görüntüsü<br>"
            "• <b>R</b>: Zoom / Pan sıfırla (1.0x)<br>"
            "• <b>Fare Tekerleği / Sağ Sürükle</b>: İmlece zoom &amp; kaydırma<br>"
            "• <b>H / ?</b>: Bu kısayol kılavuzu"
        )
        QMessageBox.information(self, "ThermalScope Klavye Kısayolları", help_text)

    def open_report_dialog(self) -> None:
        def _save_defaults(company: str, tech: str, logo: str) -> None:
            self.cfg.report_defaults.company_name = company
            self.cfg.report_defaults.technician = tech
            self.cfg.report_defaults.logo_path = logo
            self.cfg_mgr.save()

        def _save_history(device: str, fault: str, repair: str) -> None:
            rd = self.cfg.report_defaults
            rd.recent_devices = ReportDefaults.push_mru(rd.recent_devices, device)
            rd.recent_faults = ReportDefaults.push_mru(rd.recent_faults, fault)
            rd.recent_repairs = ReportDefaults.push_mru(rd.recent_repairs, repair)
            self.cfg_mgr.save()

        def _curve_provider() -> dict[str, object]:
            return {
                "image_bgr": self.thermal_curve_panel.render_for_pdf(),
                "metrics": self.thermal_curve_panel.get_summary_metrics(),
                "csv_text": self.thermal_curve_panel.format_csv_text(),
            }

        dlg = RepairReportDialog(
            defaults=self.cfg.report_defaults,
            before_snap=self._before_snapshot,
            after_snap=self._after_snapshot,
            live_capture_fn=self._take_live_snapshot_tuple,
            on_defaults_updated=_save_defaults,
            thermal_curve_provider=_curve_provider,
            on_history_updated=_save_history,
            initial_notes="\n".join(self._component_report_notes),
            parent=self,
        )
        dlg.exec()

    def _restore_window_presentation(self) -> None:
        if self._kiosk_mode or self._restore_fullscreen:
            self.showFullScreen()
        elif self._restore_maximized:
            self.showMaximized()
        else:
            self.showNormal()

    # ---- Tray / Sleep / Lifecycle Management ----
    def enter_sleep_mode(self) -> None:
        """Stop recording, release hardware cameras, and hide window to system tray."""
        self._restore_fullscreen = self.isFullScreen()
        self._restore_maximized = self.isMaximized()
        self._stop_recording()
        self._sleeping = True
        self.thermal_curve_panel.set_external_paused(True)
        self.compositor_thread.set_sleeping(True)
        self._apply_camera_power_states()
        if self.tray:
            self.tray.set_status("Uykuda (Kameralar Kapalı)")
        self.hide()

    def wake_from_tray(self) -> None:
        """Restore window to foreground and wake camera & compositor threads."""
        self._sleeping = False
        self.thermal_curve_panel.set_external_paused(self._frozen)
        self._apply_camera_power_states()
        self.compositor_thread.set_sleeping(False)
        if self.tray:
            self.tray.set_status("Çalışıyor")
        self._restore_window_presentation()
        self.raise_()
        self.activateWindow()

    def _handle_tray_action(self, action: str) -> None:
        if action == "show":
            self.wake_from_tray()
        elif action == "open_captures":
            os.startfile(str(captures_dir()))
        elif action == "open_reports":
            os.startfile(str(reports_dir()))
        elif action == "toggle_autostart":
            set_autostart(not is_autostart_enabled())
        elif action == "restart":
            self._restart_application()
        elif action == "exit":
            self._confirm_and_exit()

    def _confirm_and_exit(self) -> None:
        if self._sleeping:
            self._restore_window_presentation()
            self.raise_()
        ans = QMessageBox.question(
            self,
            "Çıkış Onayı",
            "ThermalScope tamamen kapatılsın mı?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self._force_quit = True
            self.close()
            QApplication.quit()

    def _restart_application(self) -> None:
        self._force_quit = True
        self._shutdown_threads()
        if is_frozen():
            cmd = [sys.executable]
        else:
            cmd = [sys.executable, str(project_root() / "main.py")]
        subprocess.Popen(cmd, close_fds=True)
        QApplication.quit()

    def _confirm_system_power(self, action: str) -> None:
        label = "kapatılsın" if action == "shutdown" else "yeniden başlatılsın"
        ans = QMessageBox.question(
            self,
            "Güç Onayı",
            f"Mini PC güvenli şekilde {label} mı?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self._force_quit = True
            self._shutdown_threads()
            run_system_power_command(action)
            QApplication.quit()

    def _exit_kiosk_to_desktop(self) -> None:
        ans = QMessageBox.question(
            self,
            "Kiosk Modundan Çıkış",
            "Kiosk modundan çıkıp Windows masaüstüne dönülsün mü?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self._force_quit = True
            self.close()
            QApplication.quit()
            QApplication.quit()

    def _shutdown_threads(self) -> None:
        self._stop_recording()
        if self._component_worker is not None and self._component_worker.isRunning():
            self._component_worker.wait(1500)
        if self._elektro_worker is not None and self._elektro_worker.isRunning():
            self._elektro_worker.wait(1000)
        self.component_api_server.stop()
        self.cfg_mgr.save()
        self.compositor_thread.stop()
        self.micro_thread.stop()
        self.thermal_thread.stop()
        if self.tray:
            self.tray.stop()
        if self._kiosk_mode:
            prevent_display_sleep(False)

    # ---- ComponentLens Mode & Workflows ----
    def toggle_component_lens_mode(self) -> None:
        self.set_component_lens_mode(not self._component_lens_active)

    def set_component_lens_mode(self, active: bool, *, restore_display_mode: bool = True) -> None:
        flag = bool(active)
        if flag == self._component_lens_active:
            return
        self._component_lens_active = flag
        self.component_lens_btn.blockSignals(True)
        self.component_lens_btn.setChecked(flag)
        self.component_lens_btn.blockSignals(False)

        if flag:
            self._prev_display_mode = self._state.display_mode
            self._prev_panel_visible = (
                (not self.control_panel.isHidden())
                or (not self.component_lens_panel.isHidden())
            )
            self._prev_frozen = self._frozen
            self._component_rot_deg = 0
            self.viewport.set_component_rotation_deg(0)

            rw = max(0.10, min(0.85, float(self.cfg.component_lens.roi_width_ratio)))
            rh = max(0.10, min(0.85, float(self.cfg.component_lens.roi_height_ratio)))
            self.viewport.set_component_roi_norm((0.5 - rw * 0.5, 0.5 - rh * 0.5, 0.5 + rw * 0.5, 0.5 + rh * 0.5))
            self.viewport.set_component_lens_active(True)

            # Switch viewport to clean Microscope-only optical stream (without overwriting config display_mode)
            self._state.display_mode = DisplayMode.MICROSCOPE_ONLY
            for m, btn in self.top_mode_btns.items():
                btn.setChecked(m == DisplayMode.MICROSCOPE_ONLY)
            self.viewport.set_display_mode(DisplayMode.MICROSCOPE_ONLY)
            self._refresh_zoom_label()
            self._apply_camera_power_states()
            self._push_state_to_compositor()

            self.component_lens_panel.set_scan_mode(True)
            self._set_right_panel_tab("component", show_dock=True)
            if self.cfg.component_lens.auto_uvc_ocr_preset:
                self.component_lens_panel.ocr_light_btn.setChecked(True)
            self.viewport.show_toast("ComponentLens Aktif — Space: Tara | R: 90° | Esc: Çık")
        else:
            if self._ocr_uvc_active:
                self.component_lens_panel.ocr_light_btn.setChecked(False)
            self.viewport.set_component_lens_active(False)

            if self._frozen and not self._prev_frozen:
                self.freeze_btn.setChecked(False)
            if restore_display_mode and self._prev_display_mode is not None:
                self.set_display_mode(self._prev_display_mode)

            self.component_lens_panel.set_scan_mode(False)
            keep_open = bool(self.cfg.component_lens.keep_panel_open_after_exit) and (
                self.component_lens_panel.has_result() or not restore_display_mode
            )
            if keep_open:
                self._set_right_panel_tab("component", show_dock=True)
                self.viewport.show_toast("Tarama kapatıldı — Komponent paneli sağda açık")
            else:
                restore_vis = (
                    self._prev_panel_visible
                    if self._prev_panel_visible is not None
                    else (not self._kiosk_mode)
                )
                self._set_right_panel_tab("control", show_dock=restore_vis)
                self.right_tab_bar.setVisible(restore_vis)
                self.control_panel.setVisible(restore_vis)
                self.component_lens_panel.setVisible(False)
                self.toggle_panel_btn.blockSignals(True)
                self.toggle_panel_btn.setChecked(not restore_vis)
                self.toggle_panel_btn.blockSignals(False)
                if self.kiosk_edge_toggle_btn is not None:
                    self.kiosk_edge_toggle_btn.setText(
                        "◀\nA\nY\nA\nR" if not restore_vis else "▶\nG\nİ\nZ\nL\nE"
                    )
                self.viewport.show_toast("ComponentLens modundan çıkıldı")
            self._apply_camera_power_states()

    def _handle_space_shortcut(self) -> None:
        if self._component_lens_active:
            if self._frozen:
                self.freeze_btn.setChecked(False)
                self.viewport.show_toast("Canlı akışa devam edildi")
            else:
                self._scan_component_roi()
            return
        self.toggle_freeze()

    def _handle_r_shortcut(self) -> None:
        if self._component_lens_active:
            self._rotate_component_roi()
            return
        if not self._state.sync_zoom and self._state.display_mode in (
            DisplayMode.THERMAL_ONLY,
            DisplayMode.SPLIT_SCREEN,
            DisplayMode.PIP,
        ):
            self.reset_zoom_pan(self.viewport.hover_zoom_target())
        else:
            self.reset_zoom_pan("all")

    def _handle_s_shortcut(self) -> None:
        if self._component_lens_active:
            self._save_component_card()
            return
        self.capture_screenshot()

    def _handle_escape_shortcut(self) -> None:
        if self._component_lens_active:
            self.set_component_lens_mode(False)

    def _rotate_component_roi(self) -> None:
        self._component_rot_deg = (self._component_rot_deg + 90) % 360
        self.viewport.set_component_rotation_deg(self._component_rot_deg)
        self.viewport.show_toast(f"ROI Açısı: {self._component_rot_deg}°")
        if self._last_component_roi_bgr is not None:
            self._start_component_worker(
                roi_bgr=self._last_component_roi_bgr,
                burst_frames=None,
                measured_temp_c=self._last_component_result.measured_temp_c if self._last_component_result else None,
            )

    def _capture_component_roi_bundle(
        self,
        burst_count: int = 4,
    ) -> tuple[Optional[np.ndarray], list[np.ndarray], Optional[float], Optional[float]]:
        """Extract raw full-res microscope ROI crops matching viewport ROI + zoom/pan."""
        meta = self.compositor_thread.get_latest_meta()
        canvas_w = meta.canvas_w if meta is not None else max(320, self.viewport.width())
        canvas_h = meta.canvas_h if meta is not None else max(240, self.viewport.height())
        rx0, ry0, rx1, ry1 = self.viewport.get_component_roi_norm()

        def _extract_single(raw_frame: np.ndarray) -> Optional[np.ndarray]:
            f = _apply_flip(raw_frame, self._state.micro_flip_h, self._state.micro_flip_v)
            f = _apply_rotate(f, self._state.micro_rotation)
            src_h, src_w = f.shape[:2]
            _, (cx0, cy0, cw, ch), (dx0, dy0, dw, dh) = CompositorEngine._crop_and_resize_microscope(
                f,
                self._state.digital_zoom,
                self._state.pan_norm_x,
                self._state.pan_norm_y,
                canvas_w,
                canvas_h,
                self._state.micro_aspect_mode,
            )
            # Map canvas-normalized ROI to displayed image rect, then to raw source pixels
            px0 = rx0 * canvas_w
            py0 = ry0 * canvas_h
            px1 = rx1 * canvas_w
            py1 = ry1 * canvas_h
            u0 = max(0.0, min(1.0, (px0 - dx0) / float(max(1, dw))))
            v0 = max(0.0, min(1.0, (py0 - dy0) / float(max(1, dh))))
            u1 = max(0.0, min(1.0, (px1 - dx0) / float(max(1, dw))))
            v1 = max(0.0, min(1.0, (py1 - dy0) / float(max(1, dh))))
            sx0 = max(0, min(src_w - 2, int(round(cx0 + u0 * cw))))
            sy0 = max(0, min(src_h - 2, int(round(cy0 + v0 * ch))))
            sx1 = max(sx0 + 2, min(src_w, int(round(cx0 + u1 * cw))))
            sy1 = max(sy0 + 2, min(src_h, int(round(cy0 + v1 * ch))))
            return f[sy0:sy1, sx0:sx1].copy()

        crops: list[np.ndarray] = []
        raw_w = 1920
        count = max(1, min(6, int(burst_count)))
        for i in range(count):
            frame, _, _ = self.micro_thread.get_latest_frame()
            if frame is not None and frame.size > 0:
                raw_w = frame.shape[1]
                c = _extract_single(frame)
                if c is not None and c.size > 0:
                    crops.append(c)
            if i + 1 < count:
                time.sleep(0.025)

        if not crops and meta is not None and meta.composed_bgr is not None:
            ch, cw = meta.composed_bgr.shape[:2]
            x0, y0 = int(rx0 * cw), int(ry0 * ch)
            x1, y1 = max(x0 + 2, int(rx1 * cw)), max(y0 + 2, int(ry1 * ch))
            crops.append(meta.composed_bgr[y0:y1, x0:x1].copy())

        ruler = self.cfg.current_ruler()
        eff_px_per_mm: Optional[float] = None
        if ruler.px_per_mm > 0 and ruler.calibrated_width > 0:
            eff_px_per_mm = ruler.px_per_mm * (raw_w / float(ruler.calibrated_width))

        measured_temp_c: Optional[float] = None
        if meta is not None and meta.temp_map_canvas is not None:
            tm = meta.temp_map_canvas
            th, tw = tm.shape[:2]
            tx0 = max(0, min(tw - 1, int(rx0 * tw)))
            ty0 = max(0, min(th - 1, int(ry0 * th)))
            tx1 = max(tx0 + 1, min(tw, int(rx1 * tw)))
            ty1 = max(ty0 + 1, min(th, int(ry1 * th)))
            sub = tm[ty0:ty1, tx0:tx1]
            valid = sub[~np.isnan(sub)]
            if valid.size > 0:
                measured_temp_c = float(np.percentile(valid, 95))

        primary = crops[0] if crops else None
        return primary, crops, eff_px_per_mm, measured_temp_c

    def _scan_component_roi(self) -> None:
        if not self._frozen:
            self.freeze_btn.setChecked(True)
        primary, crops, eff_px_per_mm, temp_c = self._capture_component_roi_bundle(
            burst_count=self.cfg.component_lens.burst_frame_count
        )
        if primary is None:
            self.viewport.show_toast("Mikroskop görüntüsü alınamadı")
            return
        self._last_component_roi_bgr = primary
        self._start_component_worker(
            roi_bgr=primary,
            burst_frames=crops,
            px_per_mm=eff_px_per_mm,
            measured_temp_c=temp_c,
        )

    def _manual_component_lookup(self, code: str) -> None:
        self._start_component_worker(
            roi_bgr=self._last_component_roi_bgr,
            manual_code=code,
            measured_temp_c=self._last_component_result.measured_temp_c if self._last_component_result else None,
        )

    def _analyze_component_with_ai(self) -> None:
        verified_code = self.component_lens_panel.user_verified_code()
        if self._last_component_roi_bgr is None:
            primary, _, eff_px_per_mm, temp_c = self._capture_component_roi_bundle(burst_count=1)
            if primary is not None:
                self._last_component_roi_bgr = primary
            elif not verified_code:
                self.viewport.show_toast("Önce Space ile ROI yakalayın veya kod kutusuna kod girin")
                return
            else:
                ruler = self.cfg.current_ruler()
                eff_px_per_mm = ruler.px_per_mm if ruler.px_per_mm > 0 else None
                temp_c = self._last_component_result.measured_temp_c if self._last_component_result else None
        else:
            ruler = self.cfg.current_ruler()
            eff_px_per_mm = ruler.px_per_mm if ruler.px_per_mm > 0 else None
            temp_c = self._last_component_result.measured_temp_c if self._last_component_result else None

        hint = ""
        if (
            not verified_code
            and self._last_component_result
            and self._last_component_result.detected_code
        ):
            hint = f"Local OCR candidate: {self._last_component_result.detected_code}"
        self._start_component_worker(
            roi_bgr=self._last_component_roi_bgr,
            px_per_mm=eff_px_per_mm,
            measured_temp_c=temp_c,
            use_ai_vision=True,
            context_hint=hint,
            verified_code=verified_code,
        )

    def _start_component_worker(
        self,
        roi_bgr: Optional[np.ndarray],
        burst_frames: Optional[list[np.ndarray]] = None,
        px_per_mm: Optional[float] = None,
        measured_temp_c: Optional[float] = None,
        manual_code: str = "",
        use_ai_vision: bool = False,
        context_hint: str = "",
        verified_code: str = "",
    ) -> None:
        if self._component_worker is not None and self._component_worker.isRunning():
            return
        if use_ai_vision and verified_code:
            msg = f"AI yorumluyor (Kod: {verified_code})..."
        elif use_ai_vision:
            msg = "AI Vision analiz ediyor..."
        else:
            msg = "Komponent analiz ediliyor..."
        self.component_lens_panel.set_busy(True, msg)
        worker = _ComponentAnalysisWorker(
            service=self.component_service,
            roi_bgr=roi_bgr,
            mode=self.component_lens_panel.selected_mode(),
            rotation_deg=self._component_rot_deg,
            auto_rotate=self.cfg.component_lens.auto_rotate_ocr,
            px_per_mm=px_per_mm,
            measured_temp_c=measured_temp_c,
            manual_code=manual_code,
            burst_frames=burst_frames,
            use_ai_vision=use_ai_vision,
            context_hint=context_hint,
            verified_code=verified_code,
            parent=self,
        )
        worker.finished_result.connect(self._on_component_analysis_finished)
        self._component_worker = worker
        worker.start()

    def _on_component_analysis_finished(
        self,
        result: ComponentAnalysisResult,
        raw_roi_bgr: Optional[np.ndarray],
    ) -> None:
        self._last_component_result = result
        self.component_lens_panel.display_result(result, raw_roi_bgr=raw_roi_bgr)
        self.component_api_server.publish_event("component_scanned", result.to_dict())
        if result.error:
            self.viewport.show_toast(result.error)
        elif result.matches:
            top = result.matches[0]
            self.viewport.show_toast(f"Tanındı: {top.get('part_number')} ({top.get('package')})")
        elif result.passive_interpretations:
            p0 = result.passive_interpretations[0]
            self.viewport.show_toast(f"{p0.get('component_type')}: {p0.get('formatted_value')}")
        self._query_elektro_for_current()

    def _learn_component_to_db(self, entry: dict[str, Any]) -> None:
        base_url = self._elektro_base_url()
        elektro_cli = (
            ElektroClient(
                base_url=base_url,
                timeout_sec=2.5,
                access_token=self._elektro_access_token(),
            )
            if base_url
            else None
        )
        dlg = ComponentLearnDialog(
            initial_entry=entry,
            parent=self,
            db=self.component_service.db,
            vision_client=self.component_service.vision_client,
            roi_bgr=self._last_component_roi_bgr,
            elektro_client=elektro_cli,
        )
        if dlg.exec() != dlg.DialogCode.Accepted:
            return
        saved = dlg.result_entry()
        try:
            row_id = self.component_service.learn_component(saved)
            toast_msg = f"Yerel DB'ye öğretildi: {saved.get('part_number')} (#{row_id})"
            if dlg.should_sync_elektro() and elektro_cli is not None:
                e_res = elektro_cli.quick_add_stock(
                    barkod=str(saved.get("marking_code") or saved.get("part_number") or ""),
                    stok_adi=f"{saved.get('part_number', '')} ({saved.get('category', '')})".strip(),
                    stok_kodu=str(saved.get("part_number") or ""),
                    kilif_tipi=str(saved.get("package") or "SMD"),
                    raf_konum=dlg.elektro_shelf(),
                    miktar=1.0,
                    datasheet_url=str(saved.get("datasheet_url") or ""),
                )
                if e_res.get("ok"):
                    toast_msg += " + Elektro'ya eklendi"
                else:
                    toast_msg += f" | Elektro uyarı: {e_res.get('error', '')}"
            self.viewport.show_toast(toast_msg)
            code = str(saved.get("marking_code") or saved.get("part_number") or "").strip()
            if code:
                self.component_lens_panel.code_edit.setText(code)
                self._manual_component_lookup(code)
        except Exception as exc:
            QMessageBox.warning(self, "Veritabanı Hatası", str(exc))

    def _save_component_card(self) -> None:
        if self._last_component_result is None:
            self._scan_component_roi()
            return
        idx = self.component_lens_panel.selected_match_index()
        img_path, json_path, row_id = self.component_service.save_scan_card(
            self._last_component_result,
            self._last_component_roi_bgr,
            selected_index=idx,
        )
        self.viewport.trigger_flash()
        self.viewport.show_toast(f"Kart kaydedildi: {json_path.name}")
        self.statusBar().showMessage(
            f"ComponentLens kartı kaydedildi (#{row_id}): {img_path.name}", 4000
        )

    def _add_component_to_report(self, note_line: str) -> None:
        clean = str(note_line or "").strip()
        if not clean:
            return
        self._component_report_notes.append(clean)
        self.component_lens_panel.set_report_added_count(len(self._component_report_notes))
        self.viewport.show_toast("Parça bilgisi F12 rapor notuna eklendi")

    def _elektro_base_url(self) -> str:
        return str(self.cfg.component_lens.inventory_endpoint_url or "").strip() or "http://127.0.0.1:8765"

    def _elektro_access_token(self) -> str:
        return str(getattr(self.cfg.component_lens, "inventory_api_token", "") or "").strip()

    def _query_elektro_for_current(self) -> None:
        url = str(self.cfg.component_lens.inventory_endpoint_url or "").strip()
        if not url:
            return
        m = self.component_lens_panel.selected_match()
        res = self._last_component_result
        part = str((m or {}).get("part_number") or "")
        code = str((m or {}).get("marking_code") or (res.detected_code if res else "") or "")
        eq = str((m or {}).get("equivalents") or "")
        if not part and not code:
            return
        if self._elektro_worker is not None and self._elektro_worker.isRunning():
            return
        worker = _ElektroSearchWorker(
            base_url=url,
            part_number=part,
            marking_code=code,
            equivalents=eq,
            access_token=self._elektro_access_token(),
            parent=self,
        )
        worker.finished_search.connect(self.component_lens_panel.display_elektro_result)
        self._elektro_worker = worker
        worker.start()

    def _adjust_elektro_stock(self, barcode: str, delta: float) -> None:
        client = ElektroClient(
            base_url=self._elektro_base_url(),
            timeout_sec=3.0,
            access_token=self._elektro_access_token(),
        )
        res = client.adjust_stock(barcode=barcode, delta=delta, note="ThermalScope Tamir")
        if res.get("ok"):
            nq = res.get("new_quantity", 0)
            self.viewport.show_toast(f"Elektro stok güncellendi: {barcode} → {nq:g}")
            self._query_elektro_for_current()
        else:
            QMessageBox.warning(self, "Elektro Stok Hatası", str(res.get("error", "")))

    def _quick_add_to_elektro(self, initial_data: dict[str, Any]) -> None:
        dlg = ElektroQuickAddDialog(initial_data=initial_data, parent=self)
        if dlg.exec() != dlg.DialogCode.Accepted:
            return
        p = dlg.result_payload()
        client = ElektroClient(
            base_url=self._elektro_base_url(),
            timeout_sec=3.0,
            access_token=self._elektro_access_token(),
        )
        res = client.quick_add_stock(**p)
        if res.get("ok"):
            self.viewport.show_toast(f"Elektro'ya eklendi: {p['stok_adi']}")
            self._query_elektro_for_current()
        else:
            QMessageBox.warning(self, "Elektro Kayıt Hatası", str(res.get("error", "")))

    def _lookup_component_inventory(self, payload: dict[str, Any]) -> None:
        ep = str(self.cfg.component_lens.inventory_endpoint_url or "").strip()
        code = str(payload.get("code", "")).strip()
        part = str(payload.get("part_number", "")).strip()

        if ep:
            res = ElektroClient(
                base_url=ep,
                timeout_sec=2.5,
                access_token=self._elektro_access_token(),
            ).search_component(
                part_number=part or code,
                marking_code=code,
                equivalents=str((self.component_lens_panel.selected_match() or {}).get("equivalents") or ""),
            )
            self.component_lens_panel.display_elektro_result(res)
            if res.get("online"):
                if res.get("ok"):
                    self.viewport.show_toast("Elektro canlı stok sorgulandı")
                else:
                    self.viewport.show_toast(str(res.get("error") or "Elektro arama hatası"))
                return

        # Offline / fallback: publish JSON & copy lookup URL to clipboard
        self.component_api_server.publish_event("component_inventory_query", payload)
        api_base = self.component_api_server.base_url()
        lookup_url = f"{api_base}/api/v1/component/lookup?code={code}"
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(json.dumps(payload, ensure_ascii=False, indent=2))
        self.component_lens_panel.show_inventory_feedback(
            f"Elektro çevrimdışı — JSON panoya kopyalandı | API: {lookup_url}", ok=False
        )
        self.viewport.show_toast("Envanter JSON panoya kopyalandı")

    def _on_external_inventory_event(self, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict):
            return
        stock = payload.get("stock_qty")
        bin_loc = payload.get("bin_location") or payload.get("shelf")
        part = payload.get("part_number") or payload.get("code") or ""
        if stock is not None or bin_loc:
            msg = f"Envanter [{part}]: Stok={stock if stock is not None else '-'} | Raf={bin_loc or '-'}"
        else:
            msg = f"Harici Olay: {payload.get('event', 'event')}"
        self.component_lens_panel.show_inventory_feedback(msg, ok=True)

    @staticmethod
    def _build_vision_client(cl_cfg: Any) -> VisionClient:
        backend = str(getattr(cl_cfg, "vision_backend", "opencode") or "opencode")
        base_url = str(getattr(cl_cfg, "vision_base_url", "http://127.0.0.1:4096") or "").strip()
        legacy_proxy = str(getattr(cl_cfg, "vision_proxy_url", "") or "").strip()
        if legacy_proxy and base_url == "http://127.0.0.1:4096" and backend == "opencode":
            # Respect explicit legacy proxy if user manually edited old config.json
            return VisionClient(
                backend="openai_compat",
                base_url=legacy_proxy,
                model=str(getattr(cl_cfg, "vision_model", "") or ""),
                api_key=str(getattr(cl_cfg, "vision_api_key", "") or ""),
                timeout_sec=float(getattr(cl_cfg, "vision_timeout_sec", 90.0) or 90.0),
            )
        return VisionClient(
            backend=backend,
            base_url=base_url,
            provider_id=str(getattr(cl_cfg, "vision_provider_id", "") or ""),
            model=str(getattr(cl_cfg, "vision_model", "") or ""),
            username=str(getattr(cl_cfg, "vision_username", "opencode") or "opencode"),
            api_key=str(getattr(cl_cfg, "vision_api_key", "") or ""),
            timeout_sec=float(getattr(cl_cfg, "vision_timeout_sec", 90.0) or 90.0),
        )

    def _apply_component_lens_config(self, new_cfg: ComponentLensConfig) -> None:
        old_cfg = self.cfg.component_lens
        new_cfg.vision_proxy_url = ""
        self.cfg.component_lens = new_cfg
        self.cfg_mgr.save()

        self.component_service.vision_client = self._build_vision_client(new_cfg)
        self.component_lens_panel.set_ai_backend_label(new_cfg.vision_backend)

        if (
            old_cfg.api_enabled != new_cfg.api_enabled
            or old_cfg.api_port != new_cfg.api_port
            or old_cfg.api_host != new_cfg.api_host
        ):
            self.component_api_server.stop()
            self.component_api_server = LocalComponentApiServer(
                service=self.component_service,
                host=new_cfg.api_host,
                port=new_cfg.api_port,
                on_external_event=self._external_inventory_event_signal.emit,
            )
            running = self.component_api_server.start() if new_cfg.api_enabled else False
            self.component_lens_panel.set_api_url(self.component_api_server.base_url(), running)

        self.control_panel.load_config(self.cfg)
        self.viewport.show_toast("ComponentLens / AI ayarları kaydedildi")

    def open_component_lens_settings(self) -> None:
        dlg = ComponentLensSettingsDialog(self.cfg.component_lens, parent=self)
        if dlg.exec() == dlg.DialogCode.Accepted:
            self._apply_component_lens_config(dlg.updated_config())

    def _toggle_component_ocr_uvc(self, enabled: bool) -> None:
        cam = self.cfg.camera
        if enabled:
            if not self._ocr_uvc_active:
                self._prev_uvc_snapshot = {
                    "brightness": cam.microscope_brightness,
                    "exposure": cam.microscope_exposure,
                    "contrast": cam.microscope_contrast,
                    "saturation": cam.microscope_saturation,
                    "sharpness": cam.microscope_sharpness,
                    "wb_temp": cam.microscope_wb_temp,
                    "powerline_hz": cam.microscope_powerline_hz,
                }
                self._ocr_uvc_active = True
            self.control_panel.apply_uvc_preset("SMD OCR (Lazer)")
        elif self._ocr_uvc_active:
            self._ocr_uvc_active = False
            snap = self._prev_uvc_snapshot or {}
            self._prev_uvc_snapshot = None
            if snap:
                self._on_camera_uvc_changed(snap)
                self.control_panel.load_config(self.cfg)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._kiosk_mode and not self._force_quit:
            event.ignore()
            return
        if self._enable_tray and not self._force_quit:
            event.ignore()
            self.enter_sleep_mode()
            return
        self._shutdown_threads()
        event.accept()
        if self._force_quit and self._enable_tray:
            QApplication.quit()
