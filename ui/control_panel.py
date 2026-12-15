"""Collapsible right-side industrial control panel for ThermalScope."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.camera_discovery import (
    CameraDevice,
    DEMO_MICROSCOPE_INDEX,
    DEMO_THERMAL_INDEX,
)
from core.compositor import DisplayMode
from core.config_manager import AlignmentProfile, AppConfig, RESOLUTION_PRESETS, RulerProfile
from core.thermal_parser import PALETTE_NAMES
from ui.sparkline_widget import TempSparklineWidget
from ui.viewport_widget import InteractionTool


class ControlPanel(QFrame):
    """Tabbed right-hand side control panel synchronized with AppConfig."""

    camera_selection_changed = Signal(int, int, int, int, int)  # micro_idx, w, h, fps, thermal_idx
    camera_aspect_mode_changed = Signal(str)  # "fit", "fill", "stretch"
    camera_transform_changed = Signal(bool, bool, int, bool, bool, int)  # mh, mv, mrot, th, tv, trot
    camera_uvc_changed = Signal(dict)
    camera_driver_settings_requested = Signal()
    camera_uvc_reset_requested = Signal()
    refresh_cameras_requested = Signal()
    demo_fault_toggled = Signal(bool)
    kiosk_mode_pref_changed = Signal(bool)
    display_mode_requested = Signal(object)  # DisplayMode
    split_freeze_capture_requested = Signal()

    thermal_params_changed = Signal()
    delta_capture_requested = Signal()
    delta_clear_requested = Signal()

    alignment_changed = Signal()
    alignment_save_requested = Signal()
    alignment_reset_requested = Signal()
    alignment_profile_selected = Signal(str)
    alignment_profile_add = Signal()
    alignment_profile_delete = Signal()
    homography_edit_toggled = Signal(bool)

    ruler_profile_selected = Signal(str)
    ruler_profile_add = Signal()
    ruler_profile_delete = Signal()
    ruler_changed = Signal()
    tool_selected = Signal(object)  # InteractionTool
    clear_measurements_requested = Signal()
    clear_spot_pins_requested = Signal()

    capture_before_requested = Signal()
    capture_after_requested = Signal()
    screenshot_requested = Signal()
    record_toggled = Signal(bool)
    report_dialog_requested = Signal()
    open_captures_folder_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ControlPanelFrame")
        self.setFixedWidth(372)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self._block_signals = False

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs)

        self._build_camera_tab()
        self._build_thermal_tab()
        self._build_alignment_tab()
        self._build_ruler_tab()
        self._build_report_tab()

    def _wrap_scroll(self, inner: QWidget) -> QScrollArea:
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sa.setWidget(inner)
        return sa

    @staticmethod
    def _configure_combo(combo: QComboBox) -> QComboBox:
        combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        combo.setMinimumContentsLength(10)
        combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        return combo

    def _build_camera_tab(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(8)

        gb_hw = QGroupBox("Donanım Seçimi (DirectShow / Demo)")
        form = QFormLayout(gb_hw)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.setSpacing(6)

        self.micro_combo = self._configure_combo(QComboBox())
        self.res_combo = self._configure_combo(QComboBox())
        for label, mw, mh, mfps in RESOLUTION_PRESETS:
            self.res_combo.addItem(label, (mw, mh, mfps))
        self.aspect_mode_combo = self._configure_combo(QComboBox())
        self.aspect_mode_combo.addItem("Sığdır (Oranı Koru)", "fit")
        self.aspect_mode_combo.addItem("Doldur (Kırp)", "fill")
        self.aspect_mode_combo.addItem("Esnet (Tam Alan)", "stretch")
        self.thermal_combo = self._configure_combo(QComboBox())
        self.micro_flip_h_chk = QCheckBox("Yatay")
        self.micro_flip_v_chk = QCheckBox("Dikey")
        self.micro_rot_combo = QComboBox()
        self.micro_rot_combo.setFixedWidth(62)
        for deg in (0, 90, 180, 270):
            self.micro_rot_combo.addItem(f"{deg}°", deg)
        micro_flip_row = QHBoxLayout()
        micro_flip_row.addWidget(self.micro_flip_h_chk)
        micro_flip_row.addWidget(self.micro_flip_v_chk)
        micro_flip_row.addWidget(self.micro_rot_combo)

        self.thermal_flip_h_chk = QCheckBox("Yatay")
        self.thermal_flip_v_chk = QCheckBox("Dikey")
        self.thermal_rot_combo = QComboBox()
        self.thermal_rot_combo.setFixedWidth(62)
        for deg in (0, 90, 180, 270):
            self.thermal_rot_combo.addItem(f"{deg}°", deg)
        thermal_flip_row = QHBoxLayout()
        thermal_flip_row.addWidget(self.thermal_flip_h_chk)
        thermal_flip_row.addWidget(self.thermal_flip_v_chk)
        thermal_flip_row.addWidget(self.thermal_rot_combo)

        self.refresh_cams_btn = QPushButton("Kameraları Yenile")
        self.kiosk_mode_chk = QCheckBox("Açılışta Kiosk Modu (Tam Ekran Cihaz)")

        form.addRow("4K Mikroskop:", self.micro_combo)
        form.addRow("Çözünürlük:", self.res_combo)
        form.addRow("En-Boy Oranı:", self.aspect_mode_combo)
        form.addRow("Mikroskop Yön:", micro_flip_row)
        form.addRow("Termal P2 Pro:", self.thermal_combo)
        form.addRow("Termal Yön:", thermal_flip_row)
        form.addRow(self.refresh_cams_btn)
        form.addRow(self.kiosk_mode_chk)
        lay.addWidget(gb_hw)

        gb_uvc = QGroupBox("Mikroskop Görüntü (UVC)")
        uform = QFormLayout(gb_uvc)
        uform.setSpacing(6)
        br_row = QHBoxLayout()
        self.brightness_slider = QSlider(Qt.Orientation.Horizontal)
        self.brightness_slider.setRange(-64, 64)
        self.brightness_lbl = QLabel("0")
        self.brightness_lbl.setFixedWidth(28)
        br_row.addWidget(self.brightness_slider)
        br_row.addWidget(self.brightness_lbl)
        self.exposure_spin = QSpinBox()
        self.exposure_spin.setRange(-13, 0)
        self.exposure_spin.setToolTip("0 = Otomatik pozlama, -1..-13 = Manuel")
        self.contrast_spin = QSpinBox()
        self.contrast_spin.setRange(-1, 100)
        self.contrast_spin.setSpecialValueText("Oto")
        self.saturation_spin = QSpinBox()
        self.saturation_spin.setRange(-1, 100)
        self.saturation_spin.setSpecialValueText("Oto")
        self.sharpness_spin = QSpinBox()
        self.sharpness_spin.setRange(-1, 100)
        self.sharpness_spin.setSpecialValueText("Oto")

        wb_row = QHBoxLayout()
        self.wb_auto_chk = QCheckBox("Oto")
        self.wb_auto_chk.setChecked(True)
        self.wb_temp_spin = QSpinBox()
        self.wb_temp_spin.setRange(2800, 6500)
        self.wb_temp_spin.setSingleStep(100)
        self.wb_temp_spin.setSuffix(" K")
        self.wb_temp_spin.setValue(4500)
        self.wb_temp_spin.setEnabled(False)
        wb_row.addWidget(self.wb_auto_chk)
        wb_row.addWidget(self.wb_temp_spin)

        self.powerline_combo = self._configure_combo(QComboBox())
        self.powerline_combo.addItem("50 Hz (TR/EU)", 50)
        self.powerline_combo.addItem("60 Hz (US)", 60)
        self.powerline_combo.addItem("Kapalı", 0)
        self.safe_startup_chk = QCheckBox("Açılışta 1080p@60fps + 50Hz")
        self.safe_startup_chk.setToolTip(
            "Açılışta 4K sensör resetini önlemek için güvenli 1080p@60fps modunda başlatır"
        )
        uvc_btn_row = QHBoxLayout()
        self.driver_settings_btn = QPushButton("Sürücü Ayarları")
        self.driver_settings_btn.setToolTip(
            "Windows DirectShow kamera sürücü ayar penceresini açar"
        )
        self.uvc_reset_btn = QPushButton("UVC Sıfırla")
        uvc_btn_row.addWidget(self.driver_settings_btn)
        uvc_btn_row.addWidget(self.uvc_reset_btn)

        uform.addRow("Parlaklık:", br_row)
        uform.addRow("Pozlama (0=Oto):", self.exposure_spin)
        uform.addRow("Kontrast:", self.contrast_spin)
        uform.addRow("Doygunluk:", self.saturation_spin)
        uform.addRow("Keskinlik:", self.sharpness_spin)
        uform.addRow("Beyaz Dengesi:", wb_row)
        uform.addRow("Anti-Flicker:", self.powerline_combo)
        uform.addRow(self.safe_startup_chk)
        uform.addRow(uvc_btn_row)
        lay.addWidget(gb_uvc)

        gb_demo = QGroupBox("Sanal Demo Simülasyonu")
        dlay = QVBoxLayout(gb_demo)
        self.demo_fault_chk = QCheckBox("Arızalı Kart (C104 Kısa Devre ~84°C)")
        self.demo_fault_chk.setChecked(True)
        dlay.addWidget(self.demo_fault_chk)
        lay.addWidget(gb_demo)

        gb_mode = QGroupBox("Görüntüleme Modları (F1–F6)")
        glay = QGridLayout(gb_mode)
        glay.setSpacing(6)
        self.mode_buttons: dict[DisplayMode, QPushButton] = {}
        specs = [
            (DisplayMode.SPLIT_SCREEN, "F1 Yan Yana", 0, 0),
            (DisplayMode.OVERLAY, "F2 Bindirme", 0, 1),
            (DisplayMode.PIP, "F3 PiP Pencere", 1, 0),
            (DisplayMode.MICROSCOPE_ONLY, "F4 Sadece 4K", 1, 1),
            (DisplayMode.SPLIT_FREEZE, "F5 Kıyaslama", 2, 0),
            (DisplayMode.THERMAL_ONLY, "F6 Sadece Termal", 2, 1),
        ]
        for mode, txt, r, c in specs:
            btn = QPushButton(txt)
            btn.setCheckable(True)
            btn.clicked.connect(lambda _checked, m=mode: self.display_mode_requested.emit(m))
            glay.addWidget(btn, r, c)
            self.mode_buttons[mode] = btn

        self.split_ref_btn = QPushButton("Referans Karesi Al")
        self.split_ref_btn.setObjectName("CyanBtn")
        glay.addWidget(self.split_ref_btn, 3, 0, 1, 2)
        lay.addWidget(gb_mode)
        lay.addStretch(1)

        self.micro_combo.currentIndexChanged.connect(self._emit_camera_change)
        self.res_combo.currentIndexChanged.connect(self._emit_camera_change)
        self.aspect_mode_combo.currentIndexChanged.connect(self._emit_aspect_mode_change)
        self.thermal_combo.currentIndexChanged.connect(self._emit_camera_change)
        self.micro_flip_h_chk.toggled.connect(self._emit_camera_transform_change)
        self.micro_flip_v_chk.toggled.connect(self._emit_camera_transform_change)
        self.micro_rot_combo.currentIndexChanged.connect(self._emit_camera_transform_change)
        self.thermal_flip_h_chk.toggled.connect(self._emit_camera_transform_change)
        self.thermal_flip_v_chk.toggled.connect(self._emit_camera_transform_change)
        self.thermal_rot_combo.currentIndexChanged.connect(self._emit_camera_transform_change)
        self.brightness_slider.valueChanged.connect(self._on_uvc_changed)
        self.exposure_spin.valueChanged.connect(self._on_uvc_changed)
        self.contrast_spin.valueChanged.connect(self._on_uvc_changed)
        self.saturation_spin.valueChanged.connect(self._on_uvc_changed)
        self.sharpness_spin.valueChanged.connect(self._on_uvc_changed)
        self.wb_auto_chk.toggled.connect(self._on_uvc_changed)
        self.wb_temp_spin.valueChanged.connect(self._on_uvc_changed)
        self.powerline_combo.currentIndexChanged.connect(self._on_uvc_changed)
        self.safe_startup_chk.toggled.connect(self._on_uvc_changed)
        self.driver_settings_btn.clicked.connect(self.camera_driver_settings_requested)
        self.uvc_reset_btn.clicked.connect(self.camera_uvc_reset_requested)
        self.refresh_cams_btn.clicked.connect(self.refresh_cameras_requested)
        self.kiosk_mode_chk.toggled.connect(
            lambda checked: not self._block_signals and self.kiosk_mode_pref_changed.emit(checked)
        )
        self.demo_fault_chk.toggled.connect(self.demo_fault_toggled)
        self.split_ref_btn.clicked.connect(self.split_freeze_capture_requested)

        self.tabs.addTab(self._wrap_scroll(w), "Kamera")

    def _build_thermal_tab(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(8)

        gb_vis = QGroupBox("Görünüm ve Palet")
        form = QFormLayout(gb_vis)

        op_row = QHBoxLayout()
        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(0, 100)
        self.opacity_lbl = QLabel("55%")
        self.opacity_lbl.setFixedWidth(38)
        op_row.addWidget(self.opacity_slider)
        op_row.addWidget(self.opacity_lbl)
        form.addRow("Opaklık (- / +):", op_row)

        self.palette_combo = self._configure_combo(QComboBox())
        self.palette_combo.addItems(PALETTE_NAMES)
        form.addRow("Palet (F8):", self.palette_combo)

        self.hotspot_chk = QCheckBox("Otomatik Max/Min İşaretçisi (F9)")
        form.addRow(self.hotspot_chk)

        self.colorbar_chk = QCheckBox("Renk Skalası (Colorbar)")
        form.addRow(self.colorbar_chk)

        span_row = QHBoxLayout()
        self.span_lock_chk = QCheckBox("Kilitle")
        self.span_min_spin = QDoubleSpinBox()
        self.span_min_spin.setRange(-20.0, 250.0)
        self.span_min_spin.setDecimals(0)
        self.span_min_spin.setSuffix("°")
        self.span_max_spin = QDoubleSpinBox()
        self.span_max_spin.setRange(-10.0, 300.0)
        self.span_max_spin.setDecimals(0)
        self.span_max_spin.setSuffix("°")
        span_row.addWidget(self.span_lock_chk)
        span_row.addWidget(self.span_min_spin)
        span_row.addWidget(self.span_max_spin)
        form.addRow("Aralık Kilidi:", span_row)
        lay.addWidget(gb_vis)

        gb_rad = QGroupBox("Radyometrik Kalibrasyon && Alarm")
        rform = QFormLayout(gb_rad)

        self.emissivity_spin = QDoubleSpinBox()
        self.emissivity_spin.setRange(0.10, 1.00)
        self.emissivity_spin.setSingleStep(0.01)
        self.emissivity_spin.setDecimals(2)

        self.ambient_spin = QDoubleSpinBox()
        self.ambient_spin.setRange(-20.0, 80.0)
        self.ambient_spin.setSuffix(" °C")

        self.offset_spin = QDoubleSpinBox()
        self.offset_spin.setRange(-30.0, 30.0)
        self.offset_spin.setSingleStep(0.5)
        self.offset_spin.setSuffix(" °C")

        alarm_row = QHBoxLayout()
        self.alarm_chk = QCheckBox("Aktif")
        self.alarm_spin = QDoubleSpinBox()
        self.alarm_spin.setRange(20.0, 250.0)
        self.alarm_spin.setSuffix(" °C")
        alarm_row.addWidget(self.alarm_chk)
        alarm_row.addWidget(self.alarm_spin)

        rform.addRow("Emissivity:", self.emissivity_spin)
        rform.addRow("Ortam Sıcaklığı:", self.ambient_spin)
        rform.addRow("Kalibrasyon Ofseti:", self.offset_spin)
        rform.addRow("Sıcaklık Alarmı:", alarm_row)

        alarm_opt_row = QHBoxLayout()
        self.alarm_sound_chk = QCheckBox("Sesli Uyarı")
        self.alarm_auto_snap_chk = QCheckBox("Oto PNG")
        alarm_opt_row.addWidget(self.alarm_sound_chk)
        alarm_opt_row.addWidget(self.alarm_auto_snap_chk)
        rform.addRow("Alarm Eylemi:", alarm_opt_row)
        lay.addWidget(gb_rad)
        lay.addWidget(gb_rad)

        gb_adv = QGroupBox("Akıllı Teşhis (İzoterm / ΔT / MSX)")
        alay = QVBoxLayout(gb_adv)

        iso_row = QHBoxLayout()
        self.isotherm_chk = QCheckBox("İzoterm Eşik")
        self.isotherm_spin = QDoubleSpinBox()
        self.isotherm_spin.setRange(15.0, 180.0)
        self.isotherm_spin.setSuffix(" °C")
        iso_row.addWidget(self.isotherm_chk)
        iso_row.addWidget(self.isotherm_spin)
        alay.addLayout(iso_row)

        msx_row = QHBoxLayout()
        self.msx_chk = QCheckBox("MSX Kenar")
        self.msx_slider = QSlider(Qt.Orientation.Horizontal)
        self.msx_slider.setRange(10, 100)
        msx_row.addWidget(self.msx_chk)
        msx_row.addWidget(self.msx_slider)
        alay.addLayout(msx_row)

        dt_row = QHBoxLayout()
        self.delta_take_btn = QPushButton("ΔT Referans Al")
        self.delta_take_btn.setObjectName("CyanBtn")
        self.delta_clear_btn = QPushButton("ΔT Sıfırla")
        dt_row.addWidget(self.delta_take_btn)
        dt_row.addWidget(self.delta_clear_btn)
        alay.addLayout(dt_row)

        roi_row = QHBoxLayout()
        self.roi_draw_btn = QPushButton("Bölge (ROI) Çiz")
        self.roi_draw_btn.setCheckable(True)
        self.roi_clear_btn = QPushButton("ROI Temizle")
        roi_row.addWidget(self.roi_draw_btn)
        roi_row.addWidget(self.roi_clear_btn)
        alay.addLayout(roi_row)

        pin_row = QHBoxLayout()
        self.spot_pin_btn = QPushButton("Sıcaklık Pini")
        self.spot_pin_btn.setCheckable(True)
        self.spot_pin_btn.setToolTip("Görüntüye tıklayarak P1, P2... sabit sıcaklık ölçüm noktası ekle")
        self.spot_clear_btn = QPushButton("Pinleri Temizle")
        pin_row.addWidget(self.spot_pin_btn)
        pin_row.addWidget(self.spot_clear_btn)
        alay.addLayout(pin_row)
        lay.addWidget(gb_adv)

        self.sparkline = TempSparklineWidget()
        lay.addWidget(self.sparkline)
        lay.addStretch(1)

        # Signals
        self.opacity_slider.valueChanged.connect(self._on_thermal_changed)
        self.palette_combo.currentIndexChanged.connect(self._on_thermal_changed)
        self.hotspot_chk.toggled.connect(self._on_thermal_changed)
        self.colorbar_chk.toggled.connect(self._on_thermal_changed)
        self.span_lock_chk.toggled.connect(self._on_thermal_changed)
        self.span_min_spin.valueChanged.connect(self._on_thermal_changed)
        self.span_max_spin.valueChanged.connect(self._on_thermal_changed)
        self.emissivity_spin.valueChanged.connect(self._on_thermal_changed)
        self.ambient_spin.valueChanged.connect(self._on_thermal_changed)
        self.offset_spin.valueChanged.connect(self._on_thermal_changed)
        self.alarm_chk.toggled.connect(self._on_thermal_changed)
        self.alarm_spin.valueChanged.connect(self._on_thermal_changed)
        self.alarm_sound_chk.toggled.connect(self._on_thermal_changed)
        self.alarm_auto_snap_chk.toggled.connect(self._on_thermal_changed)
        self.isotherm_chk.toggled.connect(self._on_thermal_changed)
        self.isotherm_spin.valueChanged.connect(self._on_thermal_changed)
        self.msx_chk.toggled.connect(self._on_thermal_changed)
        self.msx_slider.valueChanged.connect(self._on_thermal_changed)

        self.delta_take_btn.clicked.connect(self.delta_capture_requested)
        self.delta_clear_btn.clicked.connect(self.delta_clear_requested)
        self.roi_draw_btn.clicked.connect(
            lambda checked: self.tool_selected.emit(
                InteractionTool.ROI if checked else InteractionTool.NONE
            )
        )
        self.roi_clear_btn.clicked.connect(self.clear_measurements_requested)
        self.spot_pin_btn.clicked.connect(
            lambda checked: self.tool_selected.emit(
                InteractionTool.SPOT_PIN if checked else InteractionTool.NONE
            )
        )
        self.spot_clear_btn.clicked.connect(self.clear_spot_pins_requested)

        self.tabs.addTab(self._wrap_scroll(w), "Termal")

    def _build_alignment_tab(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(8)

        gb_prof = QGroupBox("Hizalama Profili")
        play = QVBoxLayout(gb_prof)
        top_row = QHBoxLayout()
        self.align_profile_combo = self._configure_combo(QComboBox())
        self.align_add_btn = QPushButton("+")
        self.align_add_btn.setFixedWidth(28)
        self.align_del_btn = QPushButton("-")
        self.align_del_btn.setFixedWidth(28)
        top_row.addWidget(self.align_profile_combo, 1)
        top_row.addWidget(self.align_add_btn)
        top_row.addWidget(self.align_del_btn)
        play.addLayout(top_row)

        self.align_mode_combo = self._configure_combo(QComboBox())
        self.align_mode_combo.addItem("5-Parametre (X/Y/Ölçek/Açı)", "affine")
        self.align_mode_combo.addItem("4-Nokta Perspektif (Homografi)", "homography")
        play.addWidget(self.align_mode_combo)
        lay.addWidget(gb_prof)

        gb_dof = QGroupBox("Paralaks && Perspektif Ayarları")
        form = QFormLayout(gb_dof)

        self.align_x_spin = QSpinBox()
        self.align_x_spin.setRange(-800, 800)
        self.align_x_spin.setSuffix(" px")

        self.align_y_spin = QSpinBox()
        self.align_y_spin.setRange(-800, 800)
        self.align_y_spin.setSuffix(" px")

        self.align_scale_spin = QDoubleSpinBox()
        self.align_scale_spin.setRange(0.20, 3.00)
        self.align_scale_spin.setSingleStep(0.02)
        self.align_scale_spin.setSuffix(" x")

        self.align_rot_spin = QDoubleSpinBox()
        self.align_rot_spin.setRange(-180.0, 180.0)
        self.align_rot_spin.setSingleStep(0.5)
        self.align_rot_spin.setSuffix(" °")

        flip_row = QHBoxLayout()
        self.flip_h_chk = QCheckBox("Yatay Ayna")
        self.flip_v_chk = QCheckBox("Dikey Ayna")
        flip_row.addWidget(self.flip_h_chk)
        flip_row.addWidget(self.flip_v_chk)

        form.addRow("X Kaydırma:", self.align_x_spin)
        form.addRow("Y Kaydırma:", self.align_y_spin)
        form.addRow("Ölçek:", self.align_scale_spin)
        form.addRow("Döndürme:", self.align_rot_spin)
        form.addRow("Ayna:", flip_row)
        lay.addWidget(gb_dof)

        self.homography_edit_btn = QPushButton("4-Nokta Köşeleri Sürükle")
        self.homography_edit_btn.setCheckable(True)
        self.homography_edit_btn.setObjectName("CyanBtn")
        lay.addWidget(self.homography_edit_btn)

        btn_row = QHBoxLayout()
        self.save_align_btn = QPushButton("Kalibrasyonu Kaydet")
        self.save_align_btn.setObjectName("AccentBtn")
        self.reset_align_btn = QPushButton("Varsayılana Sıfırla")
        btn_row.addWidget(self.save_align_btn)
        btn_row.addWidget(self.reset_align_btn)
        lay.addLayout(btn_row)
        lay.addStretch(1)

        self.align_profile_combo.currentTextChanged.connect(
            lambda txt: not self._block_signals and self.alignment_profile_selected.emit(txt)
        )
        self.align_add_btn.clicked.connect(self.alignment_profile_add)
        self.align_del_btn.clicked.connect(self.alignment_profile_delete)
        self.align_mode_combo.currentIndexChanged.connect(self._on_align_changed)
        self.align_x_spin.valueChanged.connect(self._on_align_changed)
        self.align_y_spin.valueChanged.connect(self._on_align_changed)
        self.align_scale_spin.valueChanged.connect(self._on_align_changed)
        self.align_rot_spin.valueChanged.connect(self._on_align_changed)
        self.flip_h_chk.toggled.connect(self._on_align_changed)
        self.flip_v_chk.toggled.connect(self._on_align_changed)
        self.homography_edit_btn.toggled.connect(self.homography_edit_toggled)
        self.save_align_btn.clicked.connect(self.alignment_save_requested)
        self.reset_align_btn.clicked.connect(self.alignment_reset_requested)

        self.tabs.addTab(self._wrap_scroll(w), "Hizalama")

    def _build_ruler_tab(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(8)

        gb_prof = QGroupBox("Optik Zoom Profili")
        play = QVBoxLayout(gb_prof)
        prow = QHBoxLayout()
        self.ruler_profile_combo = self._configure_combo(QComboBox())
        self.ruler_add_btn = QPushButton("+")
        self.ruler_add_btn.setFixedWidth(28)
        self.ruler_del_btn = QPushButton("-")
        self.ruler_del_btn.setFixedWidth(28)
        prow.addWidget(self.ruler_profile_combo, 1)
        prow.addWidget(self.ruler_add_btn)
        prow.addWidget(self.ruler_del_btn)
        play.addLayout(prow)

        self.ruler_info_lbl = QLabel("Ölçek: 80.0 px/mm")
        self.ruler_info_lbl.setStyleSheet("color: #06B6D4; font-weight: 600;")
        play.addWidget(self.ruler_info_lbl)

        self.calibrate_ruler_btn = QPushButton("Kalibrasyon Sihirbazı (2 Nokta → mm)")
        self.calibrate_ruler_btn.setCheckable(True)
        self.calibrate_ruler_btn.setObjectName("AccentBtn")
        play.addWidget(self.calibrate_ruler_btn)
        lay.addWidget(gb_prof)

        gb_tools = QGroupBox("Ölçüm Araçları")
        tlay = QGridLayout(gb_tools)
        self.tool_none_btn = QPushButton("Seçim / PiP")
        self.tool_line_btn = QPushButton("Çizgi (mm/mil)")
        self.tool_rect_btn = QPushButton("Alan (mm²)")
        self.tool_clear_btn = QPushButton("Ölçümleri Temizle")
        for b in (self.tool_none_btn, self.tool_line_btn, self.tool_rect_btn):
            b.setCheckable(True)
        self.tool_none_btn.setChecked(True)

        tlay.addWidget(self.tool_none_btn, 0, 0)
        tlay.addWidget(self.tool_line_btn, 0, 1)
        tlay.addWidget(self.tool_rect_btn, 1, 0)
        tlay.addWidget(self.tool_clear_btn, 1, 1)
        lay.addWidget(gb_tools)

        gb_grid = QGroupBox("Milimetrik Referans Izgara (F10)")
        glay = QHBoxLayout(gb_grid)
        self.grid_chk = QCheckBox("Izgara Göster")
        self.grid_spacing_combo = self._configure_combo(QComboBox())
        self.grid_spacing_combo.addItem("0.5 mm", 0.5)
        self.grid_spacing_combo.addItem("1.0 mm", 1.0)
        glay.addWidget(self.grid_chk)
        glay.addWidget(self.grid_spacing_combo)
        lay.addWidget(gb_grid)
        lay.addStretch(1)

        self.ruler_profile_combo.currentTextChanged.connect(
            lambda txt: not self._block_signals and self.ruler_profile_selected.emit(txt)
        )
        self.ruler_add_btn.clicked.connect(self.ruler_profile_add)
        self.ruler_del_btn.clicked.connect(self.ruler_profile_delete)
        self.calibrate_ruler_btn.clicked.connect(
            lambda checked: self.tool_selected.emit(
                InteractionTool.RULER_CALIBRATE if checked else InteractionTool.NONE
            )
        )
        self.tool_none_btn.clicked.connect(lambda: self.tool_selected.emit(InteractionTool.NONE))
        self.tool_line_btn.clicked.connect(lambda: self.tool_selected.emit(InteractionTool.RULER_LINE))
        self.tool_rect_btn.clicked.connect(lambda: self.tool_selected.emit(InteractionTool.RULER_RECT))
        self.tool_clear_btn.clicked.connect(self.clear_measurements_requested)
        self.grid_chk.toggled.connect(lambda _c: not self._block_signals and self.ruler_changed.emit())
        self.grid_spacing_combo.currentIndexChanged.connect(
            lambda _i: not self._block_signals and self.ruler_changed.emit()
        )

        self.tabs.addTab(self._wrap_scroll(w), "Cetvel")

    def _build_report_tab(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(10)

        gb_snap = QGroupBox("Onarım Öncesi / Sonrası Kıyaslama")
        slay = QVBoxLayout(gb_snap)
        self.capture_before_btn = QPushButton("Onarım Öncesi Görsel Yakala")
        self.capture_before_btn.setObjectName("CyanBtn")
        self.before_status_lbl = QLabel("Durum: Yakalanmadı")
        self.before_status_lbl.setStyleSheet("color: #94A3B8;")

        self.capture_after_btn = QPushButton("Onarım Sonrası Görsel Yakala")
        self.capture_after_btn.setObjectName("CyanBtn")
        self.after_status_lbl = QLabel("Durum: Yakalanmadı")
        self.after_status_lbl.setStyleSheet("color: #94A3B8;")

        slay.addWidget(self.capture_before_btn)
        slay.addWidget(self.before_status_lbl)
        slay.addSpacing(4)
        slay.addWidget(self.capture_after_btn)
        slay.addWidget(self.after_status_lbl)
        lay.addWidget(gb_snap)

        gb_media = QGroupBox("Kayıt ve Kurumsal PDF Rapor")
        mlay = QVBoxLayout(gb_media)
        self.screenshot_btn = QPushButton("Anlık Ekran Görüntüsü (PNG - S)")
        self.record_btn = QPushButton("MP4 Video Kaydını Başlat")
        self.record_btn.setObjectName("DangerBtn")
        self.record_btn.setCheckable(True)
        self.open_report_btn = QPushButton("PDF Müşteri Tamir Raporu (F12)")
        self.open_report_btn.setObjectName("AccentBtn")
        self.open_report_btn.setMinimumHeight(36)
        self.open_captures_btn = QPushButton("Kayıt Klasörünü Aç")

        mlay.addWidget(self.screenshot_btn)
        mlay.addWidget(self.record_btn)
        mlay.addWidget(self.open_captures_btn)
        mlay.addSpacing(6)
        mlay.addWidget(self.open_report_btn)
        lay.addWidget(gb_media)
        lay.addStretch(1)

        self.capture_before_btn.clicked.connect(self.capture_before_requested)
        self.capture_after_btn.clicked.connect(self.capture_after_requested)
        self.screenshot_btn.clicked.connect(self.screenshot_requested)
        self.record_btn.toggled.connect(self.record_toggled)
        self.open_captures_btn.clicked.connect(self.open_captures_folder_requested)
        self.open_report_btn.clicked.connect(self.report_dialog_requested)

        self.tabs.addTab(self._wrap_scroll(w), "Rapor")

    def _emit_camera_change(self) -> None:
        if self._block_signals:
            return
        m_dev = self.micro_combo.currentData()
        t_dev = self.thermal_combo.currentData()
        res = self.res_combo.currentData()
        if m_dev is None or t_dev is None or res is None:
            return
        m_idx = m_dev.index if isinstance(m_dev, CameraDevice) else int(m_dev)
        t_idx = t_dev.index if isinstance(t_dev, CameraDevice) else int(t_dev)
        mw, mh, mfps = res
        self.camera_selection_changed.emit(int(m_idx), int(mw), int(mh), int(mfps), int(t_idx))

    def _emit_aspect_mode_change(self) -> None:
        if self._block_signals:
            return
        mode = str(self.aspect_mode_combo.currentData() or "fit")
        self.camera_aspect_mode_changed.emit(mode)

    def _emit_camera_transform_change(self) -> None:
        if self._block_signals:
            return
        m_rot = int(self.micro_rot_combo.currentData() or 0)
        t_rot = int(self.thermal_rot_combo.currentData() or 0)
        self.camera_transform_changed.emit(
            self.micro_flip_h_chk.isChecked(),
            self.micro_flip_v_chk.isChecked(),
            m_rot,
            self.thermal_flip_h_chk.isChecked(),
            self.thermal_flip_v_chk.isChecked(),
            t_rot,
        )

    def _on_uvc_changed(self) -> None:
        self.brightness_lbl.setText(str(self.brightness_slider.value()))
        wb_auto = self.wb_auto_chk.isChecked()
        self.wb_temp_spin.setEnabled(not wb_auto)
        if not self._block_signals:
            hz = int(
                self.powerline_combo.currentData()
                if self.powerline_combo.currentData() is not None
                else 50
            )
            self.camera_uvc_changed.emit(
                {
                    "brightness": self.brightness_slider.value(),
                    "exposure": self.exposure_spin.value(),
                    "contrast": self.contrast_spin.value(),
                    "saturation": self.saturation_spin.value(),
                    "sharpness": self.sharpness_spin.value(),
                    "wb_temp": 0 if wb_auto else self.wb_temp_spin.value(),
                    "powerline_hz": hz,
                    "safe_startup_1080p": self.safe_startup_chk.isChecked(),
                }
            )

    def selected_camera_devices(self) -> tuple[CameraDevice | None, CameraDevice | None]:
        m_dev = self.micro_combo.currentData()
        t_dev = self.thermal_combo.currentData()
        return (
            m_dev if isinstance(m_dev, CameraDevice) else None,
            t_dev if isinstance(t_dev, CameraDevice) else None,
        )

    def _on_thermal_changed(self) -> None:
        self.opacity_lbl.setText(f"{self.opacity_slider.value()}%")
        self.sparkline.set_alarm_threshold(self.alarm_spin.value(), self.alarm_chk.isChecked())
        if not self._block_signals:
            self.thermal_params_changed.emit()

    def _on_align_changed(self) -> None:
        if not self._block_signals:
            self.alignment_changed.emit()

    def populate_cameras(self, devices: list[CameraDevice], cfg: AppConfig) -> None:
        self._block_signals = True
        try:
            self.micro_combo.clear()
            self.thermal_combo.clear()
            for dev in devices:
                if not dev.is_demo or dev.index == DEMO_MICROSCOPE_INDEX:
                    self.micro_combo.addItem(dev.name, dev)
                if not dev.is_demo or dev.index == DEMO_THERMAL_INDEX:
                    self.thermal_combo.addItem(dev.name, dev)

            for i in range(self.micro_combo.count()):
                d = self.micro_combo.itemData(i)
                if isinstance(d, CameraDevice) and d.index == cfg.camera.microscope_index:
                    self.micro_combo.setCurrentIndex(i)
                    break

            for i in range(self.thermal_combo.count()):
                d = self.thermal_combo.itemData(i)
                if isinstance(d, CameraDevice) and d.index == cfg.camera.thermal_index:
                    self.thermal_combo.setCurrentIndex(i)
                    break

            for i in range(self.res_combo.count()):
                mw, mh, _ = self.res_combo.itemData(i)
                if mw == cfg.camera.microscope_width and mh == cfg.camera.microscope_height:
                    self.res_combo.setCurrentIndex(i)
                    break
        finally:
            self._block_signals = False

    def load_config(self, cfg: AppConfig) -> None:
        self._block_signals = True
        try:
            self.kiosk_mode_chk.setChecked(bool(cfg.kiosk_mode))
            ar_idx = self.aspect_mode_combo.findData(str(cfg.camera.microscope_aspect_mode or "fit"))
            if ar_idx >= 0:
                self.aspect_mode_combo.setCurrentIndex(ar_idx)
            self.micro_flip_h_chk.setChecked(bool(cfg.camera.microscope_flip_h))
            self.micro_flip_v_chk.setChecked(bool(cfg.camera.microscope_flip_v))
            mr_idx = self.micro_rot_combo.findData(int(cfg.camera.microscope_rotation) % 360)
            if mr_idx >= 0:
                self.micro_rot_combo.setCurrentIndex(mr_idx)
            self.thermal_flip_h_chk.setChecked(bool(cfg.camera.thermal_flip_h))
            self.thermal_flip_v_chk.setChecked(bool(cfg.camera.thermal_flip_v))
            tr_idx = self.thermal_rot_combo.findData(int(cfg.camera.thermal_rotation) % 360)
            if tr_idx >= 0:
                self.thermal_rot_combo.setCurrentIndex(tr_idx)
            self.brightness_slider.setValue(int(cfg.camera.microscope_brightness))
            self.brightness_lbl.setText(str(int(cfg.camera.microscope_brightness)))
            self.exposure_spin.setValue(int(cfg.camera.microscope_exposure))
            self.contrast_spin.setValue(int(cfg.camera.microscope_contrast))
            self.saturation_spin.setValue(int(cfg.camera.microscope_saturation))
            self.sharpness_spin.setValue(int(cfg.camera.microscope_sharpness))
            wb_val = int(cfg.camera.microscope_wb_temp)
            self.wb_auto_chk.setChecked(wb_val <= 0)
            self.wb_temp_spin.setEnabled(wb_val > 0)
            if wb_val > 0:
                self.wb_temp_spin.setValue(wb_val)
            pl_idx = self.powerline_combo.findData(int(cfg.camera.microscope_powerline_hz))
            if pl_idx >= 0:
                self.powerline_combo.setCurrentIndex(pl_idx)
            self.safe_startup_chk.setChecked(bool(cfg.camera.microscope_safe_startup_1080p))
            # Mode
            for m, btn in self.mode_buttons.items():
                btn.setChecked(m.value == cfg.display_mode)

            # Thermal
            th = cfg.thermal
            self.opacity_slider.setValue(int(round(th.opacity * 100)))
            self.opacity_lbl.setText(f"{self.opacity_slider.value()}%")
            p_idx = self.palette_combo.findText(th.palette)
            if p_idx >= 0:
                self.palette_combo.setCurrentIndex(p_idx)
            self.hotspot_chk.setChecked(th.hotspot_enabled)
            self.colorbar_chk.setChecked(th.colorbar_enabled)
            self.span_lock_chk.setChecked(th.span_lock_enabled)
            self.span_min_spin.setValue(th.span_min_c)
            self.span_max_spin.setValue(th.span_max_c)
            self.emissivity_spin.setValue(th.emissivity)
            self.ambient_spin.setValue(th.ambient_c)
            self.offset_spin.setValue(th.offset_c)
            self.alarm_chk.setChecked(th.alarm_enabled)
            self.alarm_spin.setValue(th.alarm_threshold_c)
            self.alarm_sound_chk.setChecked(th.alarm_sound_enabled)
            self.alarm_auto_snap_chk.setChecked(th.alarm_auto_snapshot)
            self.isotherm_chk.setChecked(th.isotherm_enabled)
            self.isotherm_spin.setValue(th.isotherm_threshold_c)
            self.msx_chk.setChecked(th.msx_enabled)
            self.msx_slider.setValue(int(round(th.msx_strength * 100)))
            self.sparkline.set_alarm_threshold(th.alarm_threshold_c, th.alarm_enabled)

            # Alignment profiles
            self.align_profile_combo.clear()
            for name in cfg.alignment_profiles:
                self.align_profile_combo.addItem(name)
            self.align_profile_combo.setCurrentText(cfg.active_alignment_profile)
            self._set_alignment_fields(cfg.current_alignment())

            # Ruler profiles
            self.ruler_profile_combo.clear()
            for name in cfg.ruler_profiles:
                self.ruler_profile_combo.addItem(name)
            self.ruler_profile_combo.setCurrentText(cfg.active_ruler_profile)
            self._set_ruler_fields(cfg.current_ruler())
        finally:
            self._block_signals = False

    def _set_alignment_fields(self, prof: AlignmentProfile) -> None:
        m_idx = self.align_mode_combo.findData(prof.mode)
        if m_idx >= 0:
            self.align_mode_combo.setCurrentIndex(m_idx)
        self.align_x_spin.setValue(int(round(prof.offset_x)))
        self.align_y_spin.setValue(int(round(prof.offset_y)))
        self.align_scale_spin.setValue(prof.scale)
        self.align_rot_spin.setValue(prof.rotation_deg)
        self.flip_h_chk.setChecked(prof.flip_h)
        self.flip_v_chk.setChecked(prof.flip_v)

    def _set_ruler_fields(self, prof: RulerProfile) -> None:
        self.ruler_info_lbl.setText(
            f"Ölçek: {prof.px_per_mm:.1f} px/mm ({prof.calibrated_width}x{prof.calibrated_height})"
        )
        self.grid_chk.setChecked(prof.grid_enabled)
        g_idx = self.grid_spacing_combo.findData(prof.grid_spacing_mm)
        if g_idx >= 0:
            self.grid_spacing_combo.setCurrentIndex(g_idx)

    def set_active_mode_button(self, mode: DisplayMode) -> None:
        for m, btn in self.mode_buttons.items():
            btn.setChecked(m == mode)

    def set_active_tool_button(self, tool: InteractionTool) -> None:
        self.tool_none_btn.setChecked(tool == InteractionTool.NONE)
        self.tool_line_btn.setChecked(tool == InteractionTool.RULER_LINE)
        self.tool_rect_btn.setChecked(tool == InteractionTool.RULER_RECT)
        self.roi_draw_btn.setChecked(tool == InteractionTool.ROI)
        self.spot_pin_btn.setChecked(tool == InteractionTool.SPOT_PIN)
        self.calibrate_ruler_btn.setChecked(tool == InteractionTool.RULER_CALIBRATE)
        self.homography_edit_btn.setChecked(tool == InteractionTool.HOMOGRAPHY_CALIBRATE)

    def set_before_status(self, max_c: float | None, ts: str) -> None:
        if max_c is not None:
            self.before_status_lbl.setText(f"Yakalandı: Max {max_c:.1f} °C ({ts})")
        else:
            self.before_status_lbl.setText(f"Yakalandı ({ts})")
        self.before_status_lbl.setStyleSheet("color: #F59E0B; font-weight: 600;")

    def set_after_status(self, max_c: float | None, ts: str) -> None:
        if max_c is not None:
            self.after_status_lbl.setText(f"Yakalandı: Max {max_c:.1f} °C ({ts})")
        else:
            self.after_status_lbl.setText(f"Yakalandı ({ts})")
        self.after_status_lbl.setStyleSheet("color: #22C55E; font-weight: 600;")
