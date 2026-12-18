"""Collapsible right-side industrial control panel for ThermalScope."""

from __future__ import annotations

from dataclasses import replace
from typing import Callable

from PySide6.QtCore import Qt, QTimer, Signal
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
    QLineEdit,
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
from core.config_manager import (
    AlignmentProfile,
    AppConfig,
    ComponentLensConfig,
    RESOLUTION_PRESETS,
    RulerProfile,
)
from core.thermal_parser import PALETTE_NAMES
from services.elektro_client import ElektroClient
from services.vision_client import AI_VISION_PRESETS, VisionClient
from ui.viewport_widget import InteractionTool


class ControlPanel(QFrame):
    """Tabbed right-hand side control panel synchronized with AppConfig."""

    camera_selection_changed = Signal(int, int, int, int, int)  # micro_idx, w, h, fps, thermal_idx
    auto_power_mode_changed = Signal(bool)
    camera_aspect_mode_changed = Signal(str)  # "fit", "fill", "stretch"
    camera_transform_changed = Signal(bool, bool, int, bool, bool, int)  # mh, mv, mrot, th, tv, trot
    camera_uvc_changed = Signal(dict)
    camera_driver_settings_requested = Signal()
    camera_uvc_reset_requested = Signal()
    refresh_cameras_requested = Signal()
    demo_fault_toggled = Signal(bool)
    kiosk_mode_pref_changed = Signal(bool)

    thermal_params_changed = Signal()
    delta_capture_requested = Signal()
    delta_clear_requested = Signal()
    reticle_reset_requested = Signal()
    curve_panel_toggled = Signal(bool)
    uvc_preset_applied = Signal(str)
    peak_hold_reset_requested = Signal()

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
    component_lens_settings_saved = Signal(object)  # ComponentLensConfig

    UVC_PRESETS: dict[str, dict[str, int]] = {
        "Parlak Lehim": {
            "brightness": 42,
            "exposure": -7,
            "contrast": 58,
            "saturation": 45,
            "sharpness": 55,
            "wb_temp": 4800,
        },
        "Mat PCB": {
            "brightness": 58,
            "exposure": -5,
            "contrast": 52,
            "saturation": 55,
            "sharpness": 50,
            "wb_temp": 4500,
        },
        "BGA Yakın": {
            "brightness": 50,
            "exposure": -6,
            "contrast": 68,
            "saturation": 40,
            "sharpness": 78,
            "wb_temp": 5000,
        },
        "SMD OCR (Lazer)": {
            "brightness": 44,
            "exposure": -7,
            "contrast": 72,
            "saturation": 20,
            "sharpness": 82,
            "wb_temp": 5000,
        },
    }

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ControlPanelFrame")
        self.setFixedWidth(372)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self._block_signals = False
        self._cl_cfg_base = ComponentLensConfig()
        self._ai_providers_cache: list[dict] = []
        self._uvc_debounce_timer = QTimer(self)
        self._uvc_debounce_timer.setSingleShot(True)
        self._uvc_debounce_timer.setInterval(70)
        self._uvc_debounce_timer.timeout.connect(self._emit_uvc_now)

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
        self._build_ai_lens_tab()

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

    @staticmethod
    def _make_step_slider(
        minimum: int,
        maximum: int,
        step: int = 1,
        auto_value: int | None = None,
        suffix: str = "",
        label_width: int = 38,
        tooltip: str = "",
        formatter: Callable[[int], str] | None = None,
    ) -> tuple[QHBoxLayout, QSlider, QLabel, QPushButton, QPushButton]:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(3)

        minus_btn = QPushButton("-")
        minus_btn.setFixedSize(22, 22)
        minus_btn.setAutoRepeat(True)
        minus_btn.setAutoRepeatDelay(350)
        minus_btn.setAutoRepeatInterval(60)
        minus_btn.setStyleSheet("padding: 0px; font-weight: 700;")

        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(int(minimum), int(maximum))
        slider.setSingleStep(int(step))
        slider.setPageStep(max(int(step), (int(maximum) - int(minimum)) // 10))

        plus_btn = QPushButton("+")
        plus_btn.setFixedSize(22, 22)
        plus_btn.setAutoRepeat(True)
        plus_btn.setAutoRepeatDelay(350)
        plus_btn.setAutoRepeatInterval(60)
        plus_btn.setStyleSheet("padding: 0px; font-weight: 700;")

        val_lbl = QLabel()
        val_lbl.setFixedWidth(int(label_width))
        val_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        val_lbl.setStyleSheet("color: #CBD5E1; font-weight: 600;")

        if tooltip:
            slider.setToolTip(tooltip)
            minus_btn.setToolTip(tooltip)
            plus_btn.setToolTip(tooltip)

        def _fmt(v: int) -> str:
            if formatter is not None:
                return formatter(v)
            if auto_value is not None and v == auto_value:
                return "Oto"
            return f"{v}{suffix}"

        def _step_by(delta: int) -> None:
            nxt = max(int(minimum), min(int(maximum), slider.value() + delta))
            slider.setValue(nxt)

        minus_btn.clicked.connect(lambda: _step_by(-int(step)))
        plus_btn.clicked.connect(lambda: _step_by(int(step)))
        slider.valueChanged.connect(lambda v: val_lbl.setText(_fmt(v)))
        val_lbl.setText(_fmt(slider.value()))

        row.addWidget(minus_btn)
        row.addWidget(slider, 1)
        row.addWidget(plus_btn)
        row.addWidget(val_lbl)
        return row, slider, val_lbl, minus_btn, plus_btn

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
        self.auto_power_chk = QCheckBox("Tekli modda (F1/F2) diğer kamerayı kapat")
        self.auto_power_chk.setToolTip(
            "F1 (4K) modunda termali, F2 (Termal) modunda 4K kamerayı otomatik kapatır"
        )
        self.kiosk_mode_chk = QCheckBox("Açılışta Kiosk Modu (Tam Ekran Cihaz)")

        form.addRow("4K Mikroskop:", self.micro_combo)
        form.addRow("Çözünürlük:", self.res_combo)
        form.addRow("En-Boy Oranı:", self.aspect_mode_combo)
        form.addRow("Mikroskop Yön:", micro_flip_row)
        form.addRow("Termal P2 Pro:", self.thermal_combo)
        form.addRow("Termal Yön:", thermal_flip_row)
        form.addRow(self.auto_power_chk)
        form.addRow(self.refresh_cams_btn)
        form.addRow(self.kiosk_mode_chk)
        lay.addWidget(gb_hw)

        gb_uvc = QGroupBox("Mikroskop Görüntü (UVC)")
        uform = QFormLayout(gb_uvc)
        uform.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        uform.setSpacing(6)

        preset_row = QHBoxLayout()
        preset_row.setContentsMargins(0, 0, 0, 0)
        preset_row.setSpacing(4)
        self.uvc_preset_solder_btn = QPushButton("Parlak Lehim")
        self.uvc_preset_pcb_btn = QPushButton("Mat PCB")
        self.uvc_preset_bga_btn = QPushButton("BGA Yakın")
        self.uvc_preset_ocr_btn = QPushButton("SMD OCR")
        for btn, tip in (
            (self.uvc_preset_solder_btn, "Parlak lehim yansımasını azaltır (düşük parlaklık/pozlama)"),
            (self.uvc_preset_pcb_btn, "Standart mat anakart incelemesi için dengeli ışık"),
            (self.uvc_preset_bga_btn, "Yüksek keskinlik ve kontrast ile BGA/pin inceleme"),
            (self.uvc_preset_ocr_btn, "Lazer kazımalı SMD yazıları için yüksek kontrast / düşük parlama"),
        ):
            btn.setStyleSheet("padding: 3px 4px; font-size: 11px;")
            btn.setToolTip(tip)
            preset_row.addWidget(btn)

        br_row, self.brightness_slider, self.brightness_lbl, self.brightness_minus_btn, self.brightness_plus_btn = self._make_step_slider(
            -64, 64, step=1, label_width=34
        )
        ex_row, self.exposure_slider, self.exposure_lbl, self.exposure_minus_btn, self.exposure_plus_btn = self._make_step_slider(
            -13,
            0,
            step=1,
            auto_value=0,
            label_width=34,
            tooltip="0 = Otomatik pozlama, -1..-13 = Manuel",
        )
        self.exposure_slider.setValue(0)
        ct_row, self.contrast_slider, self.contrast_lbl, self.contrast_minus_btn, self.contrast_plus_btn = self._make_step_slider(
            -1, 100, step=1, auto_value=-1, label_width=34
        )
        sat_row, self.saturation_slider, self.saturation_lbl, self.saturation_minus_btn, self.saturation_plus_btn = self._make_step_slider(
            -1, 100, step=1, auto_value=-1, label_width=34
        )
        sh_row, self.sharpness_slider, self.sharpness_lbl, self.sharpness_minus_btn, self.sharpness_plus_btn = self._make_step_slider(
            -1, 100, step=1, auto_value=-1, label_width=34
        )

        wb_row = QHBoxLayout()
        wb_row.setContentsMargins(0, 0, 0, 0)
        wb_row.setSpacing(4)
        self.wb_auto_chk = QCheckBox("Oto")
        self.wb_auto_chk.setChecked(True)
        wb_sl_row, self.wb_temp_slider, self.wb_temp_lbl, self.wb_temp_minus_btn, self.wb_temp_plus_btn = self._make_step_slider(
            2800, 6500, step=100, suffix="K", label_width=44
        )
        self.wb_temp_slider.setValue(4500)
        self.wb_temp_slider.setEnabled(False)
        self.wb_temp_minus_btn.setEnabled(False)
        self.wb_temp_plus_btn.setEnabled(False)
        self.wb_temp_lbl.setText("Oto")
        wb_row.addWidget(self.wb_auto_chk)
        wb_row.addLayout(wb_sl_row, 1)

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

        uform.addRow("Işık Modu:", preset_row)
        uform.addRow("Parlaklık:", br_row)
        uform.addRow("Pozlama:", ex_row)
        uform.addRow("Kontrast:", ct_row)
        uform.addRow("Doygunluk:", sat_row)
        uform.addRow("Keskinlik:", sh_row)
        uform.addRow("Beyaz D.:", wb_row)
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
        self.brightness_slider.valueChanged.connect(self._on_uvc_slider_changed)
        self.exposure_slider.valueChanged.connect(self._on_uvc_slider_changed)
        self.contrast_slider.valueChanged.connect(self._on_uvc_slider_changed)
        self.saturation_slider.valueChanged.connect(self._on_uvc_slider_changed)
        self.sharpness_slider.valueChanged.connect(self._on_uvc_slider_changed)
        self.wb_temp_slider.valueChanged.connect(self._on_uvc_slider_changed)
        self.wb_auto_chk.toggled.connect(self._on_uvc_changed)
        self.powerline_combo.currentIndexChanged.connect(self._on_uvc_changed)
        self.safe_startup_chk.toggled.connect(self._on_uvc_changed)
        self.uvc_preset_solder_btn.clicked.connect(lambda: self.apply_uvc_preset("Parlak Lehim"))
        self.uvc_preset_pcb_btn.clicked.connect(lambda: self.apply_uvc_preset("Mat PCB"))
        self.uvc_preset_bga_btn.clicked.connect(lambda: self.apply_uvc_preset("BGA Yakın"))
        self.uvc_preset_ocr_btn.clicked.connect(lambda: self.apply_uvc_preset("SMD OCR (Lazer)"))
        self.driver_settings_btn.clicked.connect(self.camera_driver_settings_requested)
        self.uvc_reset_btn.clicked.connect(self.camera_uvc_reset_requested)
        self.auto_power_chk.toggled.connect(
            lambda checked: not self._block_signals and self.auto_power_mode_changed.emit(checked)
        )
        self.refresh_cams_btn.clicked.connect(self.refresh_cameras_requested)
        self.kiosk_mode_chk.toggled.connect(
            lambda checked: not self._block_signals and self.kiosk_mode_pref_changed.emit(checked)
        )
        self.demo_fault_chk.toggled.connect(self.demo_fault_toggled)

        self.tabs.addTab(self._wrap_scroll(w), "Kamera")

    def _build_thermal_tab(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(8)

        gb_vis = QGroupBox("Görünüm ve Palet")
        form = QFormLayout(gb_vis)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.setSpacing(6)

        op_row, self.opacity_slider, self.opacity_lbl, self.opacity_minus_btn, self.opacity_plus_btn = self._make_step_slider(
            0,
            100,
            step=5,
            suffix="%",
            label_width=38,
            tooltip="Termal katman opaklığı (- / + kısayolları)",
        )
        form.addRow("Opaklık:", op_row)

        self.palette_combo = self._configure_combo(QComboBox())
        self.palette_combo.addItems(PALETTE_NAMES)
        form.addRow("Palet (F8):", self.palette_combo)

        self.hotspot_chk = QCheckBox("Otomatik Max/Min İşaretçisi (F9)")
        form.addRow(self.hotspot_chk)

        reticle_row = QHBoxLayout()
        self.reticle_chk = QCheckBox("Merkez Hedef Artısı (C)")
        self.reticle_reset_btn = QPushButton("Merkez")
        self.reticle_reset_btn.setFixedWidth(64)
        self.reticle_reset_btn.setToolTip("Hedefi ekran merkezine sıfırla (Ctrl+Sağ Tık)")
        reticle_row.addWidget(self.reticle_chk, 1)
        reticle_row.addWidget(self.reticle_reset_btn)
        form.addRow(reticle_row)

        self.reticle_sample_combo = self._configure_combo(QComboBox())
        self.reticle_sample_combo.addItem("3×3 Ortalama (Düşük Gürültü)", 3)
        self.reticle_sample_combo.addItem("1×1 Tek Piksel", 1)
        form.addRow("Hedef Örnekleme:", self.reticle_sample_combo)

        self.curve_panel_chk = QCheckBox("Canlı Isınma Grafiği Paneli (G)")
        form.addRow(self.curve_panel_chk)

        self.colorbar_chk = QCheckBox("Renk Skalası (Colorbar)")
        form.addRow(self.colorbar_chk)

        span_row = QHBoxLayout()
        span_row.setContentsMargins(0, 0, 0, 0)
        span_row.setSpacing(4)
        self.span_lock_chk = QCheckBox("Kilitle")
        self.span_min_spin = QDoubleSpinBox()
        self.span_min_spin.setRange(-20.0, 250.0)
        self.span_min_spin.setDecimals(0)
        self.span_min_spin.setSuffix("°")
        self.span_min_spin.setMinimumWidth(52)
        self.span_max_spin = QDoubleSpinBox()
        self.span_max_spin.setRange(-10.0, 300.0)
        self.span_max_spin.setDecimals(0)
        self.span_max_spin.setSuffix("°")
        self.span_max_spin.setMinimumWidth(52)
        span_row.addWidget(self.span_lock_chk)
        span_row.addWidget(self.span_min_spin, 1)
        span_row.addWidget(self.span_max_spin, 1)
        form.addRow("Aralık Kilidi:", span_row)
        lay.addWidget(gb_vis)

        gb_rad = QGroupBox("Radyometrik Kalibrasyon && Alarm")
        rform = QFormLayout(gb_rad)
        rform.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        rform.setSpacing(6)

        em_row, self.emissivity_slider, self.emissivity_lbl, self.emissivity_minus_btn, self.emissivity_plus_btn = self._make_step_slider(
            10,
            100,
            step=1,
            label_width=38,
            tooltip="Yüzey yayım katsayısı (Mat PCB: 0.92, Parlak Lehim: 0.30)",
            formatter=lambda v: f"{v / 100.0:.2f}",
        )
        self.emissivity_slider.setValue(95)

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

        rform.addRow("Emissivity:", em_row)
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

        pk_row = QHBoxLayout()
        pk_row.setSpacing(4)
        self.peak_hold_chk = QCheckBox("Tepe Tut (P)")
        self.peak_hold_chk.setToolTip("Kısa anlık ısı sıçramalarını ekranda iz olarak tutar")
        self.peak_hold_decay_combo = self._configure_combo(QComboBox())
        self.peak_hold_decay_combo.setMinimumContentsLength(6)
        self.peak_hold_decay_combo.addItem("5 sn", 5.0)
        self.peak_hold_decay_combo.addItem("10 sn", 10.0)
        self.peak_hold_decay_combo.addItem("Sonsuz", 0.0)
        self.peak_hold_decay_combo.setCurrentIndex(1)
        self.peak_hold_reset_btn = QPushButton("Sıfırla")
        self.peak_hold_reset_btn.setFixedWidth(54)
        pk_row.addWidget(self.peak_hold_chk)
        pk_row.addWidget(self.peak_hold_decay_combo, 1)
        pk_row.addWidget(self.peak_hold_reset_btn)
        alay.addLayout(pk_row)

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
        lay.addStretch(1)

        # Signals
        self.opacity_slider.valueChanged.connect(self._on_thermal_changed)
        self.palette_combo.currentIndexChanged.connect(self._on_thermal_changed)
        self.hotspot_chk.toggled.connect(self._on_thermal_changed)
        self.reticle_chk.toggled.connect(self._on_thermal_changed)
        self.reticle_sample_combo.currentIndexChanged.connect(self._on_thermal_changed)
        self.reticle_reset_btn.clicked.connect(self.reticle_reset_requested)
        self.curve_panel_chk.toggled.connect(
            lambda checked: not self._block_signals and self.curve_panel_toggled.emit(checked)
        )
        self.colorbar_chk.toggled.connect(self._on_thermal_changed)
        self.span_lock_chk.toggled.connect(self._on_thermal_changed)
        self.span_min_spin.valueChanged.connect(self._on_thermal_changed)
        self.span_max_spin.valueChanged.connect(self._on_thermal_changed)
        self.emissivity_slider.valueChanged.connect(self._on_thermal_changed)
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
        self.peak_hold_chk.toggled.connect(self._on_thermal_changed)
        self.peak_hold_decay_combo.currentIndexChanged.connect(self._on_thermal_changed)
        self.peak_hold_reset_btn.clicked.connect(self.peak_hold_reset_requested)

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
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.setSpacing(6)

        ax_row, self.align_x_slider, self.align_x_lbl, self.align_x_minus_btn, self.align_x_plus_btn = self._make_step_slider(
            -400, 400, step=1, suffix=" px", label_width=48
        )
        ay_row, self.align_y_slider, self.align_y_lbl, self.align_y_minus_btn, self.align_y_plus_btn = self._make_step_slider(
            -400, 400, step=1, suffix=" px", label_width=48
        )
        as_row, self.align_scale_slider, self.align_scale_lbl, self.align_scale_minus_btn, self.align_scale_plus_btn = self._make_step_slider(
            20,
            300,
            step=2,
            label_width=48,
            formatter=lambda v: f"{v / 100.0:.2f}x",
        )
        self.align_scale_slider.setValue(100)
        ar_row, self.align_rot_slider, self.align_rot_lbl, self.align_rot_minus_btn, self.align_rot_plus_btn = self._make_step_slider(
            -360,
            360,
            step=1,
            label_width=48,
            formatter=lambda v: f"{v / 2.0:.1f}°",
        )

        flip_row = QHBoxLayout()
        self.flip_h_chk = QCheckBox("Yatay Ayna")
        self.flip_v_chk = QCheckBox("Dikey Ayna")
        flip_row.addWidget(self.flip_h_chk)
        flip_row.addWidget(self.flip_v_chk)

        form.addRow("X Kaydırma:", ax_row)
        form.addRow("Y Kaydırma:", ay_row)
        form.addRow("Ölçek:", as_row)
        form.addRow("Döndürme:", ar_row)
        form.addRow("Ayna:", flip_row)
        hint_lbl = QLabel("İpucu: Görüntüde Alt+Sürükle (X/Y), Alt+Tekerlek (Ölçek)")
        hint_lbl.setWordWrap(True)
        hint_lbl.setStyleSheet("color:#94A3B8; font-size:11px;")
        form.addRow(hint_lbl)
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
        self.align_x_slider.valueChanged.connect(self._on_align_changed)
        self.align_y_slider.valueChanged.connect(self._on_align_changed)
        self.align_scale_slider.valueChanged.connect(self._on_align_changed)
        self.align_rot_slider.valueChanged.connect(self._on_align_changed)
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

    def _build_ai_lens_tab(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(8)

        gb_ai = QGroupBox("AI Vision Sunucusu (OpenCode / API)")
        form_ai = QFormLayout(gb_ai)
        form_ai.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form_ai.setSpacing(6)

        self.ai_backend_combo = self._configure_combo(QComboBox())
        self.ai_backend_combo.addItem("OpenCode Sunucusu", "opencode")
        self.ai_backend_combo.addItem("OpenAI Uyumlu API", "openai_compat")

        self.ai_base_url_edit = QLineEdit("http://127.0.0.1:4096")
        self.ai_base_url_edit.setPlaceholderText("http://127.0.0.1:28894")

        self.ai_provider_combo = self._configure_combo(QComboBox())
        self.ai_provider_combo.setEditable(True)
        if self.ai_provider_combo.lineEdit() is not None:
            self.ai_provider_combo.lineEdit().setPlaceholderText("Boş = OpenCode varsayılanı")

        self.ai_model_combo = self._configure_combo(QComboBox())
        self.ai_model_combo.setEditable(True)
        if self.ai_model_combo.lineEdit() is not None:
            self.ai_model_combo.lineEdit().setPlaceholderText("Boş = Sunucu varsayılanı")

        self.ai_username_edit = QLineEdit("opencode")

        key_row = QHBoxLayout()
        key_row.setContentsMargins(0, 0, 0, 0)
        key_row.setSpacing(4)
        self.ai_api_key_edit = QLineEdit()
        self.ai_api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.ai_api_key_edit.setPlaceholderText("OpenCode şifresi / API Key")
        self.ai_show_key_chk = QCheckBox("Göster")
        key_row.addWidget(self.ai_api_key_edit, 1)
        key_row.addWidget(self.ai_show_key_chk)

        self.ai_timeout_spin = QSpinBox()
        self.ai_timeout_spin.setRange(5, 180)
        self.ai_timeout_spin.setSuffix(" sn")
        self.ai_timeout_spin.setValue(45)

        self.ai_test_btn = QPushButton("Bağlantıyı Test Et & Modelleri Getir")
        self.ai_test_btn.setObjectName("CyanBtn")
        self.ai_test_status_lbl = QLabel("Hazır")
        self.ai_test_status_lbl.setWordWrap(True)
        self.ai_test_status_lbl.setStyleSheet("color: #94A3B8; font-size: 11px;")

        preset_grid = QGridLayout()
        preset_grid.setContentsMargins(0, 0, 0, 0)
        preset_grid.setSpacing(4)
        self.ai_preset_btns: dict[str, QPushButton] = {}
        for idx, (pkey, label, tip) in enumerate((
            ("OpenCode", "OpenCode", "Yerel OpenCode sunucusu (:28894 / :4096)"),
            ("Gemini API", "Gemini API", "Google AI Studio tek anahtarlı bulut Vision"),
            ("Ollama", "Ollama (Offline)", "İnternetsiz yerel model (qwen2.5vl:3b)"),
            ("LM Studio", "LM Studio", "İnternetsiz yerel LM Studio sunucusu (:1234)"),
        )):
            btn = QPushButton(label)
            btn.setStyleSheet("padding: 3px 4px; font-size: 11px;")
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _c, k=pkey: self.apply_ai_vision_preset(k))
            preset_grid.addWidget(btn, idx // 2, idx % 2)
            self.ai_preset_btns[pkey] = btn

        form_ai.addRow("Hazır Profil:", preset_grid)
        form_ai.addRow("Sunucu Tipi:", self.ai_backend_combo)
        form_ai.addRow("Sunucu URL:", self.ai_base_url_edit)
        form_ai.addRow("Provider ID:", self.ai_provider_combo)
        form_ai.addRow("Model ID:", self.ai_model_combo)
        form_ai.addRow("Kullanıcı:", self.ai_username_edit)
        form_ai.addRow("Şifre / Key:", key_row)
        form_ai.addRow("Zaman Aşımı:", self.ai_timeout_spin)
        form_ai.addRow(self.ai_test_btn)
        form_ai.addRow(self.ai_test_status_lbl)
        lay.addWidget(gb_ai)

        gb_inv = QGroupBox("ComponentLens & Envanter API")
        form_inv = QFormLayout(gb_inv)
        form_inv.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form_inv.setSpacing(6)

        self.cl_api_enabled_chk = QCheckBox("Yerel REST API & SSE Sunucusu Aktif")
        self.cl_api_port_spin = QSpinBox()
        self.cl_api_port_spin.setRange(1024, 65535)
        self.cl_api_port_spin.setValue(8766)
        self.cl_inv_url_edit = QLineEdit()
        self.cl_inv_url_edit.setPlaceholderText("http://127.0.0.1:8765 (Elektro Wi-Fi Sunucu)")
        self.cl_elektro_test_btn = QPushButton("Elektro Bağlantı Testi (:8765)")
        self.cl_elektro_status_lbl = QLabel("")
        self.cl_elektro_status_lbl.setWordWrap(True)
        self.cl_elektro_status_lbl.setStyleSheet("color: #94A3B8; font-size: 11px;")
        self.cl_keep_thermal_chk = QCheckBox("Termal Füzyon (Sıcaklık Okuma)")
        self.cl_auto_rotate_chk = QCheckBox("Otomatik 4-Yön OCR Rotasyonu")

        form_inv.addRow(self.cl_api_enabled_chk)
        form_inv.addRow("Yerel Port:", self.cl_api_port_spin)
        form_inv.addRow("Elektro URL:", self.cl_inv_url_edit)
        form_inv.addRow(self.cl_elektro_test_btn)
        form_inv.addRow(self.cl_elektro_status_lbl)
        form_inv.addRow(self.cl_keep_thermal_chk)
        form_inv.addRow(self.cl_auto_rotate_chk)
        lay.addWidget(gb_inv)

        self.ai_save_btn = QPushButton("AI & Lens Ayarlarını Kaydet")
        self.ai_save_btn.setObjectName("AccentBtn")
        self.ai_save_btn.setMinimumHeight(34)
        lay.addWidget(self.ai_save_btn)
        lay.addStretch(1)

        self.ai_show_key_chk.toggled.connect(
            lambda show: self.ai_api_key_edit.setEchoMode(
                QLineEdit.EchoMode.Normal if show else QLineEdit.EchoMode.Password
            )
        )
        self.ai_backend_combo.currentIndexChanged.connect(self._on_ai_backend_changed)
        self.ai_provider_combo.currentTextChanged.connect(self._on_ai_provider_changed)
        self.ai_test_btn.clicked.connect(self._run_ai_connection_test)
        self.cl_elektro_test_btn.clicked.connect(self._run_elektro_connection_test)
        self.ai_save_btn.clicked.connect(self._emit_component_lens_settings)

        self.tabs.addTab(self._wrap_scroll(w), "AI")

    def apply_ai_vision_preset(self, preset_name: str) -> None:
        preset = AI_VISION_PRESETS.get(preset_name)
        if not preset:
            return
        b_idx = self.ai_backend_combo.findData(preset["backend"])
        if b_idx >= 0:
            self.ai_backend_combo.setCurrentIndex(b_idx)
        self.ai_base_url_edit.setText(preset["base_url"])
        self.ai_provider_combo.setEditText(preset["provider_id"])
        self.ai_model_combo.setEditText(preset["model"])
        self.ai_username_edit.setText(preset["username"])
        self._on_ai_backend_changed()
        self.ai_test_status_lbl.setText(preset["hint"])
        self.ai_test_status_lbl.setStyleSheet("color: #06B6D4; font-size: 11px;")

    def _on_ai_backend_changed(self) -> None:
        is_oc = str(self.ai_backend_combo.currentData() or "opencode") == "opencode"
        self.ai_provider_combo.setEnabled(is_oc)
        self.ai_username_edit.setEnabled(is_oc)
        self.ai_base_url_edit.setPlaceholderText(
            "http://127.0.0.1:4096" if is_oc else "http://127.0.0.1:11434/v1"
        )

    def _on_ai_provider_changed(self, pid: str) -> None:
        clean_pid = pid.strip()
        if not self._ai_providers_cache:
            return
        cur_model = self.ai_model_combo.currentText().strip()
        self.ai_model_combo.blockSignals(True)
        self.ai_model_combo.clear()
        for p in self._ai_providers_cache:
            if not clean_pid or p["id"] == clean_pid:
                for mid in p.get("models", []):
                    self.ai_model_combo.addItem(mid if clean_pid else f"{p['id']}/{mid}")
        self.ai_model_combo.setEditText(cur_model)
        self.ai_model_combo.blockSignals(False)

    def _run_ai_connection_test(self) -> None:
        self.ai_test_status_lbl.setText("Test ediliyor...")
        self.ai_test_status_lbl.setStyleSheet("color: #F59E0B; font-size: 11px;")
        client = VisionClient(
            backend=str(self.ai_backend_combo.currentData() or "opencode"),
            base_url=self.ai_base_url_edit.text().strip(),
            provider_id=self.ai_provider_combo.currentText().strip(),
            model=self.ai_model_combo.currentText().strip(),
            username=self.ai_username_edit.text().strip() or "opencode",
            api_key=self.ai_api_key_edit.text().strip(),
            timeout_sec=float(self.ai_timeout_spin.value()),
        )
        res = client.test_connection(timeout_sec=4.0)
        ok = bool(res.get("ok"))
        self.ai_test_status_lbl.setText(str(res.get("message", "")))
        self.ai_test_status_lbl.setStyleSheet(
            f"color: {'#22C55E' if ok else '#EF4444'}; font-size: 11px; font-weight: 600;"
        )
        if not ok:
            return
        providers = res.get("providers") or []
        models = res.get("models") or []
        self._ai_providers_cache = providers
        if providers:
            cur_pid = self.ai_provider_combo.currentText().strip()
            self.ai_provider_combo.blockSignals(True)
            self.ai_provider_combo.clear()
            for p in providers:
                self.ai_provider_combo.addItem(p["id"])
            self.ai_provider_combo.setEditText(cur_pid)
            self.ai_provider_combo.blockSignals(False)
            self._on_ai_provider_changed(cur_pid)
        elif models:
            cur_m = self.ai_model_combo.currentText().strip()
            self.ai_model_combo.blockSignals(True)
            self.ai_model_combo.clear()
            for m in models:
                self.ai_model_combo.addItem(m)
            self.ai_model_combo.setEditText(cur_m)
            self.ai_model_combo.blockSignals(False)

    def _run_elektro_connection_test(self) -> None:
        url = self.cl_inv_url_edit.text().strip() or "http://127.0.0.1:8765"
        res = ElektroClient(base_url=url, timeout_sec=2.5).test_status()
        ok = bool(res.get("ok"))
        self.cl_elektro_status_lbl.setText(str(res.get("message", "")))
        self.cl_elektro_status_lbl.setStyleSheet(
            f"color: {'#22C55E' if ok else '#F59E0B'}; font-size: 11px; font-weight: 600;"
        )

    def _emit_component_lens_settings(self) -> None:
        cfg = replace(self._cl_cfg_base)
        cfg.vision_backend = str(self.ai_backend_combo.currentData() or "opencode")
        cfg.vision_base_url = self.ai_base_url_edit.text().strip() or "http://127.0.0.1:4096"
        cfg.vision_provider_id = self.ai_provider_combo.currentText().strip()
        cfg.vision_model = self.ai_model_combo.currentText().strip()
        cfg.vision_username = self.ai_username_edit.text().strip() or "opencode"
        cfg.vision_api_key = self.ai_api_key_edit.text().strip()
        cfg.vision_timeout_sec = float(self.ai_timeout_spin.value())
        cfg.vision_proxy_url = ""
        cfg.api_enabled = self.cl_api_enabled_chk.isChecked()
        cfg.api_port = int(self.cl_api_port_spin.value())
        cfg.inventory_endpoint_url = self.cl_inv_url_edit.text().strip()
        cfg.keep_thermal_active = self.cl_keep_thermal_chk.isChecked()
        cfg.auto_rotate_ocr = self.cl_auto_rotate_chk.isChecked()
        self._cl_cfg_base = replace(cfg)
        self.component_lens_settings_saved.emit(cfg)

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

    def _sync_wb_controls(self) -> None:
        wb_auto = self.wb_auto_chk.isChecked()
        self.wb_temp_slider.setEnabled(not wb_auto)
        self.wb_temp_minus_btn.setEnabled(not wb_auto)
        self.wb_temp_plus_btn.setEnabled(not wb_auto)
        self.wb_temp_lbl.setText("Oto" if wb_auto else f"{self.wb_temp_slider.value()}K")

    def _on_uvc_slider_changed(self) -> None:
        self._sync_wb_controls()
        if not self._block_signals:
            self._uvc_debounce_timer.start()

    def _on_uvc_changed(self) -> None:
        self._sync_wb_controls()
        if not self._block_signals:
            self._uvc_debounce_timer.stop()
            self._emit_uvc_now()

    def _emit_uvc_now(self) -> None:
        if self._block_signals:
            return
        wb_auto = self.wb_auto_chk.isChecked()
        hz = int(
            self.powerline_combo.currentData()
            if self.powerline_combo.currentData() is not None
            else 50
        )
        self.camera_uvc_changed.emit(
            {
                "brightness": self.brightness_slider.value(),
                "exposure": self.exposure_slider.value(),
                "contrast": self.contrast_slider.value(),
                "saturation": self.saturation_slider.value(),
                "sharpness": self.sharpness_slider.value(),
                "wb_temp": 0 if wb_auto else self.wb_temp_slider.value(),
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

    def apply_uvc_preset(self, preset_name: str) -> None:
        preset = self.UVC_PRESETS.get(preset_name)
        if not preset:
            return
        self._block_signals = True
        try:
            self.brightness_slider.setValue(int(preset["brightness"]))
            self.exposure_slider.setValue(int(preset["exposure"]))
            self.contrast_slider.setValue(int(preset["contrast"]))
            self.saturation_slider.setValue(int(preset["saturation"]))
            self.sharpness_slider.setValue(int(preset["sharpness"]))
            self.wb_auto_chk.setChecked(False)
            self.wb_temp_slider.setValue(int(preset["wb_temp"]))
            self._sync_wb_controls()
        finally:
            self._block_signals = False
        self._uvc_debounce_timer.stop()
        self._emit_uvc_now()
        self.uvc_preset_applied.emit(preset_name)

    def _on_thermal_changed(self) -> None:
        self.opacity_lbl.setText(f"{self.opacity_slider.value()}%")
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
        self._cl_cfg_base = ComponentLensConfig()
        self._ai_providers_cache: list[dict] = []
        self._uvc_debounce_timer = QTimer(self)
        self._uvc_debounce_timer.setSingleShot(True)
        self._uvc_debounce_timer.setInterval(70)
        self._uvc_debounce_timer.timeout.connect(self._emit_uvc_now)

    def load_config(self, cfg: AppConfig) -> None:
        self._block_signals = True
        try:
            self.kiosk_mode_chk.setChecked(bool(cfg.kiosk_mode))
            self.auto_power_chk.setChecked(bool(cfg.camera.auto_power_by_mode))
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
            self._uvc_debounce_timer.stop()
            self.brightness_slider.setValue(int(cfg.camera.microscope_brightness))
            self.exposure_slider.setValue(int(cfg.camera.microscope_exposure))
            self.contrast_slider.setValue(int(cfg.camera.microscope_contrast))
            self.saturation_slider.setValue(int(cfg.camera.microscope_saturation))
            self.sharpness_slider.setValue(int(cfg.camera.microscope_sharpness))
            wb_val = int(cfg.camera.microscope_wb_temp)
            self.wb_auto_chk.setChecked(wb_val <= 0)
            if wb_val > 0:
                self.wb_temp_slider.setValue(wb_val)
            self._sync_wb_controls()
            pl_idx = self.powerline_combo.findData(int(cfg.camera.microscope_powerline_hz))
            if pl_idx >= 0:
                self.powerline_combo.setCurrentIndex(pl_idx)
            self.safe_startup_chk.setChecked(bool(cfg.camera.microscope_safe_startup_1080p))

            # Thermal
            th = cfg.thermal
            self.opacity_slider.setValue(int(round(th.opacity * 100)))
            self.opacity_lbl.setText(f"{self.opacity_slider.value()}%")
            p_idx = self.palette_combo.findText(th.palette)
            if p_idx >= 0:
                self.palette_combo.setCurrentIndex(p_idx)
            self.hotspot_chk.setChecked(th.hotspot_enabled)
            self.reticle_chk.setChecked(bool(th.reticle_enabled))
            rs_idx = self.reticle_sample_combo.findData(int(th.reticle_sample_size))
            if rs_idx >= 0:
                self.reticle_sample_combo.setCurrentIndex(rs_idx)
            self.curve_panel_chk.setChecked(bool(th.curve_panel_visible))
            self.colorbar_chk.setChecked(th.colorbar_enabled)
            self.span_lock_chk.setChecked(th.span_lock_enabled)
            self.span_min_spin.setValue(th.span_min_c)
            self.span_max_spin.setValue(th.span_max_c)
            self.emissivity_slider.setValue(max(10, min(100, int(round(th.emissivity * 100)))))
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
            self.peak_hold_chk.setChecked(bool(th.peak_hold_enabled))
            pk_idx = self.peak_hold_decay_combo.findData(float(th.peak_hold_decay_sec))
            self.peak_hold_decay_combo.setCurrentIndex(pk_idx if pk_idx >= 0 else 1)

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

            # ComponentLens / AI Vision
            cl = cfg.component_lens
            self._cl_cfg_base = replace(cl)
            b_idx = self.ai_backend_combo.findData(str(cl.vision_backend or "opencode"))
            self.ai_backend_combo.setCurrentIndex(max(0, b_idx))
            self.ai_base_url_edit.setText(str(cl.vision_base_url or "http://127.0.0.1:4096"))
            self.ai_provider_combo.setEditText(str(cl.vision_provider_id or ""))
            self.ai_model_combo.setEditText(str(cl.vision_model or ""))
            self.ai_username_edit.setText(str(cl.vision_username or "opencode"))
            self.ai_api_key_edit.setText(str(cl.vision_api_key or ""))
            self.ai_timeout_spin.setValue(max(5, min(180, int(round(float(cl.vision_timeout_sec or 45.0))))))
            self.cl_api_enabled_chk.setChecked(bool(cl.api_enabled))
            self.cl_api_port_spin.setValue(max(1024, min(65535, int(cl.api_port or 8766))))
            self.cl_inv_url_edit.setText(str(cl.inventory_endpoint_url or ""))
            self.cl_keep_thermal_chk.setChecked(bool(cl.keep_thermal_active))
            self.cl_auto_rotate_chk.setChecked(bool(cl.auto_rotate_ocr))
            self._on_ai_backend_changed()
        finally:
            self._block_signals = False

    def set_alignment_fields_silent(self, prof: AlignmentProfile) -> None:
        self._block_signals = True
        try:
            self._set_alignment_fields(prof)
        finally:
            self._block_signals = False

    def _set_alignment_fields(self, prof: AlignmentProfile) -> None:
        m_idx = self.align_mode_combo.findData(prof.mode)
        if m_idx >= 0:
            self.align_mode_combo.setCurrentIndex(m_idx)
        self.align_x_slider.setValue(max(-400, min(400, int(round(prof.offset_x)))))
        self.align_y_slider.setValue(max(-400, min(400, int(round(prof.offset_y)))))
        self.align_scale_slider.setValue(max(20, min(300, int(round(prof.scale * 100.0)))))
        self.align_rot_slider.setValue(max(-360, min(360, int(round(prof.rotation_deg * 2.0)))))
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
