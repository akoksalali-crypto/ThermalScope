"""Main desktop workbench window for ThermalScope."""

from __future__ import annotations

from datetime import datetime
import os
import subprocess
import sys
import time
from typing import Optional

import numpy as np
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QAction, QCloseEvent, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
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
from core.compositor import CompositeMeta, CompositeState, CompositorThread, DisplayMode
from core.config_manager import AlignmentProfile, ConfigManager, RulerProfile
from core.media_recorder import VideoWriterThread, save_screenshot_png
from core.thermal_parser import PALETTE_NAMES
from ui.control_panel import ControlPanel
from ui.report_dialog import RepairReportDialog
from ui.viewport_widget import InteractionTool, ViewportWidget
from utils.paths import captures_dir, is_frozen, project_root, reports_dir, resource_path
from utils.system_power import prevent_display_sleep, run_system_power_command
from utils.win_tray import WinTrayController, is_autostart_enabled, set_autostart


class MainWindow(QMainWindow):
    """Main ThermalScope window integrating threads, viewport, shortcuts, and Win32 tray."""

    _tray_action_signal = Signal(str)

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

        icon_file = resource_path("assets/icons/app_icon.png")
        if icon_file.exists():
            self.setWindowIcon(QIcon(str(icon_file)))

        self.cfg_mgr = config_manager if config_manager is not None else ConfigManager()
        self.cfg = self.cfg_mgr.load()
        self._demo_forced = demo_mode
        self._kiosk_mode = bool(kiosk_mode)
        self._enable_tray = False if self._kiosk_mode else enable_tray
        self._force_quit = False
        self._sleeping = False if self._kiosk_mode else bool(start_hidden)
        self._frozen = False
        self._last_sparkline_push = 0.0
        self._last_alarm_beep = 0.0
        self._alarm_snap_taken_for_episode = False

        if self._kiosk_mode:
            self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
            prevent_display_sleep(True)

        self._before_snapshot: Optional[tuple[np.ndarray, Optional[float], str]] = None
        self._after_snapshot: Optional[tuple[np.ndarray, Optional[float], str]] = None
        self._video_writer: Optional[VideoWriterThread] = None

        # State shared with CompositorThread
        self._state = CompositeState()
        self._sync_state_from_config()

        # Worker threads
        self.micro_thread = MicroscopeThread(self)
        self.thermal_thread = ThermalThread(self)
        self.compositor_thread = CompositorThread(self.micro_thread, self.thermal_thread, self)

        self._build_ui()
        self._bind_shortcuts()
        self._connect_signals()

        # Discover cameras (default to Demo if forced or no physical cameras present)
        self._refresh_cameras(initial=True)
        self.control_panel.load_config(self.cfg)
        self.viewport.set_pip_rect_norm(self.cfg.pip_rect_norm)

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

        # Start threads (or keep sleeping if --tray-only)
        if self._sleeping:
            self.micro_thread.set_sleeping(True)
            self.thermal_thread.set_sleeping(True)
            self.compositor_thread.set_sleeping(True)

        self.micro_thread.start()
        self.thermal_thread.start()
        self.compositor_thread.start()

    def _sync_state_from_config(self) -> None:
        try:
            self._state.display_mode = DisplayMode(self.cfg.display_mode)
        except ValueError:
            self._state.display_mode = DisplayMode.OVERLAY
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

    def _push_state_to_compositor(self) -> None:
        # Pass a shallow copy of CompositeState so compositor reads consistent snapshot
        snap = CompositeState(
            display_mode=self._state.display_mode,
            digital_zoom=self._state.digital_zoom,
            pan_norm_x=self._state.pan_norm_x,
            pan_norm_y=self._state.pan_norm_y,
            pip_rect_norm=list(self._state.pip_rect_norm),
            opacity=self._state.opacity,
            palette=self._state.palette,
            emissivity=self._state.emissivity,
            ambient_c=self._state.ambient_c,
            offset_c=self._state.offset_c,
            alarm_enabled=self._state.alarm_enabled,
            alarm_threshold_c=self._state.alarm_threshold_c,
            hotspot_enabled=self._state.hotspot_enabled,
            isotherm_enabled=self._state.isotherm_enabled,
            isotherm_threshold_c=self._state.isotherm_threshold_c,
            msx_enabled=self._state.msx_enabled,
            msx_strength=self._state.msx_strength,
            colorbar_enabled=self._state.colorbar_enabled,
            span_lock_enabled=self._state.span_lock_enabled,
            span_min_c=self._state.span_min_c,
            span_max_c=self._state.span_max_c,
            grid_enabled=self._state.grid_enabled,
            grid_spacing_mm=self._state.grid_spacing_mm,
            roi_norm=self._state.roi_norm,
            spot_pins_norm=list(self._state.spot_pins_norm),
            lines_norm=list(self._state.lines_norm),
            rects_norm=list(self._state.rects_norm),
            calibration_line_norm=self._state.calibration_line_norm,
            show_homography_handles=self._state.show_homography_handles,
            alignment=self._state.alignment,
            ruler=self._state.ruler,
            micro_flip_h=self._state.micro_flip_h,
            micro_flip_v=self._state.micro_flip_v,
            micro_rotation=self._state.micro_rotation,
            micro_aspect_mode=self._state.micro_aspect_mode,
            thermal_flip_h=self._state.thermal_flip_h,
            thermal_flip_v=self._state.thermal_flip_v,
            thermal_rotation=self._state.thermal_rotation,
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
        top_bar.setStyleSheet("QPushButton { padding: 4px 7px; }")
        tlay = QHBoxLayout(top_bar)
        tlay.setContentsMargins(8, 4, 8, 4)
        tlay.setSpacing(4)

        brand = QLabel("THERMALSCOPE")
        brand.setStyleSheet("color:#F59E0B; font-weight:800; font-size:13px; letter-spacing:0.6px;")
        tlay.addWidget(brand)
        tlay.addSpacing(8)

        self.top_mode_btns: dict[DisplayMode, QPushButton] = {}
        for mode, lbl, tip in [
            (DisplayMode.SPLIT_SCREEN, "F1 Yan Yana", "4K Mikroskop ve Termal yan yana (F1)"),
            (DisplayMode.OVERLAY, "F2 Bindirme", "Termal katmanı 4K üzerine bindir (F2)"),
            (DisplayMode.PIP, "F3 PiP", "Resim içinde resim penceresi (F3)"),
            (DisplayMode.MICROSCOPE_ONLY, "F4 4K", "Sadece 4K mikroskop görüntüsü (F4)"),
            (DisplayMode.SPLIT_FREEZE, "F5 Kıyas", "Referans kart ile canlı kart kıyası (F5)"),
            (DisplayMode.THERMAL_ONLY, "F6 Termal", "Sadece termal kamera görüntüsü (F6)"),
        ]:
            b = QPushButton(lbl)
            b.setCheckable(True)
            b.setToolTip(tip)
            b.clicked.connect(lambda _c, m=mode: self.set_display_mode(m))
            tlay.addWidget(b)
            self.top_mode_btns[mode] = b

        tlay.addStretch(1)

        self.freeze_btn = QPushButton("Dondur (Space)")
        self.freeze_btn.setCheckable(True)
        self.freeze_btn.setToolTip("Canlı görüntüyü dondur / devam ettir (Space)")
        self.zoom_lbl = QLabel("Zoom: 1.0x")
        self.zoom_lbl.setStyleSheet("color:#06B6D4; font-weight:700; padding:0 6px;")
        self.reset_zoom_btn = QPushButton("1.0x (R)")
        self.reset_zoom_btn.setToolTip("Dijital yakınlaştırmayı sıfırla (R)")
        self.quick_before_btn = QPushButton("Öncesi")
        self.quick_before_btn.setToolTip("Rapor için onarım öncesi görseli yakala")
        self.quick_after_btn = QPushButton("Sonrası")
        self.quick_after_btn.setToolTip("Rapor için onarım sonrası görseli yakala")
        self.quick_report_btn = QPushButton("PDF Rapor (F12)")
        self.quick_report_btn.setObjectName("AccentBtn")
        self.quick_report_btn.setToolTip("PDF müşteri tamir raporu oluştur (F12)")
        self.help_btn = QPushButton("?")
        self.help_btn.setFixedWidth(28)
        self.help_btn.setToolTip("Klavye Kısayolları (H / ?)")
        self.toggle_panel_btn = QPushButton("Paneli Gizle")
        self.toggle_panel_btn.setCheckable(True)
        self.toggle_panel_btn.setToolTip("Sağ ayar panelini gizle / göster")

        tlay.addWidget(self.freeze_btn)
        tlay.addWidget(self.zoom_lbl)
        tlay.addWidget(self.reset_zoom_btn)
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
            self.kiosk_reboot_btn = QPushButton("Yeniden Başlat")
            self.kiosk_reboot_btn.clicked.connect(lambda: self._confirm_system_power("restart"))
            self.kiosk_shutdown_btn = QPushButton("Sistemi Kapat")
            self.kiosk_shutdown_btn.setObjectName("DangerBtn")
            self.kiosk_shutdown_btn.clicked.connect(lambda: self._confirm_system_power("shutdown"))
            self.kiosk_exit_btn = QPushButton("Masaüstü")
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
        self.control_panel = ControlPanel()
        self.kiosk_edge_toggle_btn: Optional[QPushButton] = None

        body_hbox.addWidget(self.viewport, 1)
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

        body_hbox.addWidget(self.control_panel, 0)
        main_vbox.addLayout(body_hbox, 1)

        if self._kiosk_mode:
            self.control_panel.setVisible(False)
            self.toggle_panel_btn.setChecked(True)
            self.toggle_panel_btn.setText("Paneli Göster")

        # Status bar
        sb = QStatusBar()
        self.setStatusBar(sb)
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
            ("F1", lambda: self.set_display_mode(DisplayMode.SPLIT_SCREEN)),
            ("F2", lambda: self.set_display_mode(DisplayMode.OVERLAY)),
            ("F3", lambda: self.set_display_mode(DisplayMode.PIP)),
            ("F4", lambda: self.set_display_mode(DisplayMode.MICROSCOPE_ONLY)),
            ("F5", lambda: self.set_display_mode(DisplayMode.SPLIT_FREEZE)),
            ("F6", lambda: self.set_display_mode(DisplayMode.THERMAL_ONLY)),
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
            ("Space", self.toggle_freeze),
            ("S", self.capture_screenshot),
            ("R", self.reset_zoom_pan),
            ("-", lambda: self._step_opacity(-5)),
            ("+", lambda: self._step_opacity(5)),
            ("=", lambda: self._step_opacity(5)),
            ("H", self.open_shortcuts_help),
            ("?", self.open_shortcuts_help),
        ]:
            sc = QShortcut(QKeySequence(key), self)
            sc.setContext(Qt.ShortcutContext.WindowShortcut)
            sc.activated.connect(lambda f=fn: (not self._is_text_input_focused()) and f())

        if self._kiosk_mode:
            exit_sc = QShortcut(QKeySequence("Ctrl+Shift+Alt+X"), self)
            exit_sc.setContext(Qt.ShortcutContext.WindowShortcut)
            exit_sc.activated.connect(self._exit_kiosk_to_desktop)

    def _connect_signals(self) -> None:
        cp = self.control_panel
        vp = self.viewport

        # Toolbar
        self.freeze_btn.toggled.connect(self.set_frozen)
        self.reset_zoom_btn.clicked.connect(self.reset_zoom_pan)
        self.quick_before_btn.clicked.connect(self.capture_before_snapshot)
        self.quick_after_btn.clicked.connect(self.capture_after_snapshot)
        self.quick_report_btn.clicked.connect(self.open_report_dialog)
        self.help_btn.clicked.connect(self.open_shortcuts_help)
        self.toggle_panel_btn.toggled.connect(self._toggle_side_panel)

        # Viewport -> State/Compositor
        vp.viewport_resized.connect(self.compositor_thread.set_canvas_size)
        vp.zoom_pan_changed.connect(self._on_zoom_pan_changed)
        vp.pip_rect_changed.connect(self._on_pip_rect_changed)
        vp.roi_changed.connect(self._on_roi_changed)
        vp.spot_pin_added.connect(self._on_spot_pin_added)
        vp.line_added.connect(self._on_line_added)
        vp.rect_added.connect(self._on_rect_added)
        vp.calibration_line_drawn.connect(self._on_calibration_line_drawn)
        vp.homography_corner_moved.connect(self._on_homography_corner_moved)
        vp.cursor_telemetry.connect(self._on_cursor_telemetry)

        # Control Panel -> MainWindow
        cp.camera_selection_changed.connect(self._on_camera_selection_changed)
        cp.camera_aspect_mode_changed.connect(self._on_camera_aspect_mode_changed)
        cp.camera_transform_changed.connect(self._on_camera_transform_changed)
        cp.camera_uvc_changed.connect(self._on_camera_uvc_changed)
        cp.camera_driver_settings_requested.connect(self._open_microscope_driver_settings)
        cp.camera_uvc_reset_requested.connect(self._reset_camera_uvc)
        cp.refresh_cameras_requested.connect(lambda: self._refresh_cameras(initial=False))
        cp.kiosk_mode_pref_changed.connect(self._on_kiosk_pref_changed)
        cp.demo_fault_toggled.connect(self._on_demo_fault_toggled)
        cp.display_mode_requested.connect(self.set_display_mode)
        cp.split_freeze_capture_requested.connect(self._capture_split_freeze_ref)

        cp.thermal_params_changed.connect(self._on_thermal_params_changed)
        cp.delta_capture_requested.connect(self._capture_delta_baseline)
        cp.delta_clear_requested.connect(self._clear_delta_baseline)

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

        # Threads -> UI
        self.micro_thread.status_changed.connect(self._on_micro_status)
        self.micro_thread.device_rebound.connect(self._on_micro_device_rebound)
        self.thermal_thread.status_changed.connect(self._on_thermal_status)
        self.thermal_thread.device_rebound.connect(self._on_thermal_device_rebound)
        self.compositor_thread.frame_composed.connect(self._on_frame_composed)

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

    def _on_camera_aspect_mode_changed(self, mode: str) -> None:
        self.cfg.camera.microscope_aspect_mode = str(mode or "fit")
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
        self._state.display_mode = mode
        self.cfg.display_mode = mode.value
        for m, btn in self.top_mode_btns.items():
            btn.setChecked(m == mode)
        self.control_panel.set_active_mode_button(mode)
        self._push_state_to_compositor()
        self.cfg_mgr.save()

    def _capture_split_freeze_ref(self) -> None:
        if self.compositor_thread.capture_split_freeze_reference():
            self.set_display_mode(DisplayMode.SPLIT_FREEZE)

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
            self.showNormal()
        else:
            self.showFullScreen()

    def _toggle_side_panel(self, hidden: bool) -> None:
        self.control_panel.setVisible(not hidden)
        self.toggle_panel_btn.setText("Paneli Göster" if hidden else "Paneli Gizle")
        if self.kiosk_edge_toggle_btn is not None:
            self.kiosk_edge_toggle_btn.setText(
                "◀\nA\nY\nA\nR" if hidden else "▶\nG\nİ\nZ\nL\nE"
            )

    def toggle_freeze(self) -> None:
        self.freeze_btn.setChecked(not self.freeze_btn.isChecked())

    def set_frozen(self, frozen: bool) -> None:
        self._frozen = bool(frozen)
        self.compositor_thread.set_frozen(self._frozen)
        self.freeze_btn.setText("Devam (Space)" if self._frozen else "Dondur (Space)")

    def reset_zoom_pan(self) -> None:
        self._state.digital_zoom = 1.0
        self._state.pan_norm_x = 0.5
        self._state.pan_norm_y = 0.5
        self.viewport.set_zoom_pan(1.0, 0.5, 0.5)
        self.zoom_lbl.setText("Zoom: 1.0x")
        self._push_state_to_compositor()

    def _on_zoom_pan_changed(self, zoom: float, pan_nx: float, pan_ny: float) -> None:
        self._state.digital_zoom = zoom
        self._state.pan_norm_x = pan_nx
        self._state.pan_norm_y = pan_ny
        self.zoom_lbl.setText(f"Zoom: {zoom:.1f}x")
        self._push_state_to_compositor()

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
        th.colorbar_enabled = cp.colorbar_chk.isChecked()
        th.span_lock_enabled = cp.span_lock_chk.isChecked()
        th.span_min_c = cp.span_min_spin.value()
        th.span_max_c = cp.span_max_spin.value()
        th.emissivity = cp.emissivity_spin.value()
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

        self._sync_state_from_config()
        self._push_state_to_compositor()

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
        prof.offset_x = float(cp.align_x_spin.value())
        prof.offset_y = float(cp.align_y_spin.value())
        prof.scale = float(cp.align_scale_spin.value())
        prof.rotation_deg = float(cp.align_rot_spin.value())
        prof.flip_h = cp.flip_h_chk.isChecked()
        prof.flip_v = cp.flip_v_chk.isChecked()
        self._state.alignment = prof
        self._push_state_to_compositor()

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

    def _select_ruler_profile(self, name: str) -> None:
        if name in self.cfg.ruler_profiles:
            self.cfg.active_ruler_profile = name
            self._sync_state_from_config()
            self.control_panel.load_config(self.cfg)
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
            self._push_state_to_compositor()

    def _delete_ruler_profile(self) -> None:
        if len(self.cfg.ruler_profiles) <= 1:
            return
        cur = self.cfg.active_ruler_profile
        self.cfg.ruler_profiles.pop(cur, None)
        self.cfg.active_ruler_profile = next(iter(self.cfg.ruler_profiles))
        self.cfg_mgr.save()
        self.control_panel.load_config(self.cfg)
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
            ref_w = cw // 2 if (meta and meta.display_mode in (DisplayMode.SPLIT_SCREEN, DisplayMode.SPLIT_FREEZE)) else cw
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
        if any(k in text for k in ("Boşta", "Bekleniyor", "Koptu")):
            self.sb_micro_lbl.setStyleSheet("color:#F59E0B; font-weight:600; padding: 0 10px;")
        else:
            self.sb_micro_lbl.setStyleSheet("padding: 0 10px;")

    def _on_thermal_status(self, text: str, fps: float, _rad: bool) -> None:
        self.sb_therm_lbl.setText(f"{text} | {fps:.1f} FPS")
        if any(k in text for k in ("Boşta", "Bekleniyor", "Koptu")):
            self.sb_therm_lbl.setStyleSheet("color:#F59E0B; font-weight:600; padding: 0 10px;")
        else:
            self.sb_therm_lbl.setStyleSheet("padding: 0 10px;")

    def _on_frame_composed(self, qimage, meta: CompositeMeta) -> None:
        self.viewport.update_frame(qimage, meta)

        if self._video_writer is not None:
            self._video_writer.enqueue_frame(meta.composed_bgr)

        if meta.min_c is not None and meta.max_c is not None:
            unit = "ΔT" if meta.is_delta else "°C"
            self.sb_minmax_lbl.setText(
                f"Min: {meta.min_c:.1f} {unit}  |  Max: {meta.max_c:.1f} {unit}"
            )
            now = time.monotonic()
            if now - self._last_sparkline_push >= 0.25:
                roi_max = meta.roi_stats["max_c"] if meta.roi_stats else None
                self.control_panel.sparkline.push_sample(meta.max_c, roi_max)
                self._last_sparkline_push = now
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
        self.statusBar().showMessage("Onarım Öncesi görsel hafızaya alındı.", 3000)
        self.viewport.show_toast("Onarım Öncesi görsel yakalandı")
        return True

    def capture_after_snapshot(self) -> bool:
        snap = self._take_live_snapshot_tuple()
        if snap is None:
            return False
        self._after_snapshot = snap
        self.control_panel.set_after_status(snap[1], snap[2])
        self.statusBar().showMessage("Onarım Sonrası görsel hafızaya alındı.", 3000)
        self.viewport.show_toast("Onarım Sonrası görsel yakalandı")
        return True

    def capture_screenshot(self) -> Optional[str]:
        snap = self._take_live_snapshot_tuple()
        if snap is None:
            return None
        path = save_screenshot_png(snap[0])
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
            "• <b>F1</b>: Yan Yana (4K + Termal)<br>"
            "• <b>F2</b>: Termal Bindirme (Overlay)<br>"
            "• <b>F3</b>: PiP Pencere (Sürükle / Boyutlandır)<br>"
            "• <b>F4</b>: Sadece 4K Mikroskop<br>"
            "• <b>F5</b>: Referans / Canlı Kıyaslama<br>"
            "• <b>F6</b>: Sadece Termal Kamera<br><br>"
            "<b>Termal &amp; Görünüm</b><br>"
            "• <b>- / +</b>: Termal opaklık (%5 azalt / artır)<br>"
            "• <b>F8</b>: Termal renk paletini değiştir<br>"
            "• <b>F9</b>: Otomatik Max/Min işaretçisi<br>"
            "• <b>F10</b>: Milimetrik referans ızgara<br>"
            "• <b>F11</b>: Tam ekran (Masaüstü modu)<br>"
            "• <b>F12</b>: PDF Müşteri Tamir Raporu<br><br>"
            "<b>Diğer İşlemler</b><br>"
            "• <b>Space</b>: Görüntüyü dondur / devam et<br>"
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

        dlg = RepairReportDialog(
            defaults=self.cfg.report_defaults,
            before_snap=self._before_snapshot,
            after_snap=self._after_snapshot,
            live_capture_fn=self._take_live_snapshot_tuple,
            on_defaults_updated=_save_defaults,
            parent=self,
        )
        dlg.exec()

    # ---- Tray / Sleep / Lifecycle Management ----
    def enter_sleep_mode(self) -> None:
        """Stop recording, release hardware cameras, and hide window to system tray."""
        self._stop_recording()
        self._sleeping = True
        self.compositor_thread.set_sleeping(True)
        self.micro_thread.set_sleeping(True)
        self.thermal_thread.set_sleeping(True)
        if self.tray:
            self.tray.set_status("Uykuda (Kameralar Kapalı)")
        self.hide()

    def wake_from_tray(self) -> None:
        """Restore window to foreground and wake camera & compositor threads."""
        self._sleeping = False
        self.micro_thread.set_sleeping(False)
        self.thermal_thread.set_sleeping(False)
        self.compositor_thread.set_sleeping(False)
        if self.tray:
            self.tray.set_status("Çalışıyor")
        self.showNormal()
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
            self.showNormal()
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
        self.cfg_mgr.save()
        self.compositor_thread.stop()
        self.micro_thread.stop()
        self.thermal_thread.stop()
        if self.tray:
            self.tray.stop()
        if self._kiosk_mode:
            prevent_display_sleep(False)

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
