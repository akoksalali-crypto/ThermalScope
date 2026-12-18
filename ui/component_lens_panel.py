"""Dark-mode right-hand ComponentLens technical card & inventory bridge panel."""

from __future__ import annotations

from typing import Any, Optional

import cv2
import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from services.component_lens_service import ComponentAnalysisResult
from services.elektro_client import ElektroStockItem
from ui.pinout_widget import PinoutDiagramWidget


def _bgr_to_pixmap(bgr: Optional[np.ndarray], max_w: int = 152, max_h: int = 84) -> Optional[QPixmap]:
    if bgr is None or bgr.size == 0:
        return None
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    h, w, ch = rgb.shape
    qimg = QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888).copy()
    return QPixmap.fromImage(qimg).scaled(
        max_w, max_h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
    )


class ComponentLensPanel(QFrame):
    """Collapsible dark-mode ComponentLens inspection & inventory bridge panel."""

    scan_requested = Signal()
    rotate_requested = Signal()
    manual_lookup_requested = Signal(str)
    ai_vision_requested = Signal()
    learn_requested = Signal(dict)
    save_card_requested = Signal()
    add_to_report_requested = Signal(str)
    inventory_lookup_requested = Signal(dict)
    elektro_adjust_requested = Signal(str, float)  # barcode, delta
    elektro_quick_add_requested = Signal(dict)
    uvc_ocr_preset_toggled = Signal(bool)
    mode_changed = Signal(str)
    settings_requested = Signal()
    close_requested = Signal()
    rescan_mode_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ControlPanelFrame")
        self.setFixedWidth(372)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)

        self._current_result: Optional[ComponentAnalysisResult] = None
        self._code_user_edited: bool = False
        self._report_added_count = 0
        self._api_url = "http://127.0.0.1:8766"
        self._scan_mode_active: bool = False
        self._history: list[tuple[ComponentAnalysisResult, Optional[np.ndarray]]] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(6)

        # Header bar
        hdr = QHBoxLayout()
        hdr.setSpacing(4)
        title = QLabel("COMPONENT LENS")
        title.setStyleSheet("color:#06B6D4; font-weight:800; font-size:13px; letter-spacing:0.5px;")
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Otomatik", "AUTO")
        self.mode_combo.addItem("SMD Marking", "SMD_MARKING")
        self.mode_combo.addItem("Direnç / Kap.", "PASSIVE")
        self.mode_combo.addItem("Renk Bantlı", "COLOR_RESISTOR")
        self.mode_combo.setFixedHeight(24)
        self.close_btn = QPushButton("Çık (Esc)")
        self.close_btn.setFixedHeight(24)
        self.close_btn.setStyleSheet("padding:2px 6px; font-size:11px;")
        hdr.addWidget(title)
        hdr.addStretch(1)
        hdr.addWidget(self.mode_combo)
        hdr.addWidget(self.close_btn)
        outer.addLayout(hdr)

        # Quick single-hand action strip (scan mode)
        self.scan_actions_bar = QWidget()
        qrow = QHBoxLayout(self.scan_actions_bar)
        qrow.setContentsMargins(0, 0, 0, 0)
        qrow.setSpacing(4)
        self.scan_btn = QPushButton("Tara (Space)")
        self.scan_btn.setObjectName("AccentBtn")
        self.rotate_btn = QPushButton("90° (R)")
        self.ocr_light_btn = QPushButton("OCR Işık")
        self.ocr_light_btn.setCheckable(True)
        self.ocr_light_btn.setToolTip("Lazer SMD yazıları için düşük parlama UVC ışık profili")
        for b in (self.scan_btn, self.rotate_btn, self.ocr_light_btn):
            b.setStyleSheet("padding:4px 6px; font-size:11px;")
        qrow.addWidget(self.scan_btn, 2)
        qrow.addWidget(self.rotate_btn, 1)
        qrow.addWidget(self.ocr_light_btn, 1)
        outer.addWidget(self.scan_actions_bar)

        # Compact view-mode strip (when browsing 4K / Thermal / Overlay)
        self.view_mode_bar = QWidget()
        vrow = QHBoxLayout(self.view_mode_bar)
        vrow.setContentsMargins(0, 0, 0, 0)
        vrow.setSpacing(4)
        view_lbl = QLabel("Kalıcı Pinout Görünümü")
        view_lbl.setStyleSheet("color:#06B6D4; font-size:11px; font-weight:600;")
        self.rescan_mode_btn = QPushButton("Tekrar Tara (L)")
        self.rescan_mode_btn.setObjectName("AccentBtn")
        self.rescan_mode_btn.setStyleSheet("padding:3px 8px; font-size:11px;")
        vrow.addWidget(view_lbl, 1)
        vrow.addWidget(self.rescan_mode_btn, 0)
        outer.addWidget(self.view_mode_bar)

        # Recent scanned components quick switcher
        self.history_row_widget = QWidget()
        hrow = QHBoxLayout(self.history_row_widget)
        hrow.setContentsMargins(0, 0, 0, 0)
        hrow.setSpacing(4)
        hrow.addWidget(QLabel("Geçmiş:"))
        self.history_combo = QComboBox()
        self.history_combo.setToolTip("Son taranan/bulunan parçalara hızlı dönüş")
        hrow.addWidget(self.history_combo, 1)
        self.history_row_widget.setVisible(False)
        outer.addWidget(self.history_row_widget)

        # Scrollable details area
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        blay = QVBoxLayout(body)
        blay.setContentsMargins(2, 2, 2, 2)
        blay.setSpacing(8)

        # ROI Preview + Physical Size + Thermal Fusion
        gb_prev = QGroupBox("ROI Önizleme & Termal Füzyon")
        pv_lay = QVBoxLayout(gb_prev)
        pv_lay.setSpacing(5)
        thumbs = QHBoxLayout()
        thumbs.setSpacing(6)
        self.raw_preview_lbl = QLabel("Ham ROI")
        self.proc_preview_lbl = QLabel("CLAHE / Top-Hat")
        for lbl in (self.raw_preview_lbl, self.proc_preview_lbl):
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setFixedHeight(86)
            lbl.setStyleSheet("background:#0D1014; border:1px solid #2E3642; color:#64748B; font-size:11px;")
            thumbs.addWidget(lbl, 1)
        pv_lay.addLayout(thumbs)

        badges = QHBoxLayout()
        self.size_badge_lbl = QLabel("Boyut: -")
        self.size_badge_lbl.setStyleSheet("color:#94A3B8; font-size:11px; font-weight:600;")
        self.thermal_badge_lbl = QLabel("Termal: -")
        self.thermal_badge_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.thermal_badge_lbl.setStyleSheet("color:#94A3B8; font-size:11px; font-weight:700;")
        badges.addWidget(self.size_badge_lbl, 1)
        badges.addWidget(self.thermal_badge_lbl, 1)
        pv_lay.addLayout(badges)
        blay.addWidget(gb_prev)

        # Code input + Package disambiguation
        gb_code = QGroupBox("Okunan Kod & Eşleşme")
        c_lay = QVBoxLayout(gb_code)
        c_lay.setSpacing(5)

        code_row = QHBoxLayout()
        self.code_edit = QLineEdit()
        self.code_edit.setPlaceholderText("Kod (ör. J3Y, A7, 103, 01C)...")
        self.code_lookup_btn = QPushButton("Ara")
        self.code_lookup_btn.setFixedWidth(48)
        code_row.addWidget(self.code_edit, 1)
        code_row.addWidget(self.code_lookup_btn)
        c_lay.addLayout(code_row)

        self.source_status_lbl = QLabel("Hazır — Space ile hedef çerçeveyi tarayın.")
        self.source_status_lbl.setWordWrap(True)
        self.source_status_lbl.setStyleSheet("color:#06B6D4; font-size:11px;")
        c_lay.addWidget(self.source_status_lbl)

        self.match_combo = QComboBox()
        self.match_combo.setToolTip("Aynı koda sahip farklı kılıf/üretici eşleşmeleri")
        c_lay.addWidget(self.match_combo)
        blay.addWidget(gb_code)

        # Passive Value Card (Resistors / Capacitors / Inductors / Color-Band)
        self.gb_passive = QGroupBox("Pasif Değer Çözümleyici")
        p_lay = QVBoxLayout(self.gb_passive)
        self.passive_value_lbl = QLabel("-")
        self.passive_value_lbl.setWordWrap(True)
        self.passive_value_lbl.setStyleSheet("color:#FACC15; font-size:13px; font-weight:700;")
        self.passive_detail_lbl = QLabel("")
        self.passive_detail_lbl.setWordWrap(True)
        self.passive_detail_lbl.setStyleSheet("color:#94A3B8; font-size:11px;")
        p_lay.addWidget(self.passive_value_lbl)
        p_lay.addWidget(self.passive_detail_lbl)
        self.gb_passive.setVisible(False)
        blay.addWidget(self.gb_passive)

        # Technical Datasheet Card + Vector Pinout
        gb_spec = QGroupBox("Teknik Kart & Pinout")
        s_lay = QVBoxLayout(gb_spec)
        s_lay.setSpacing(5)

        form = QFormLayout()
        form.setSpacing(3)
        self.part_val_lbl = QLabel("-")
        self.part_val_lbl.setStyleSheet("color:#F8FAFC; font-weight:700; font-size:13px;")
        self.part_val_lbl.setWordWrap(True)
        self.cat_val_lbl = QLabel("-")
        self.cat_val_lbl.setWordWrap(True)
        self.pkg_val_lbl = QLabel("-")
        self.pkg_val_lbl.setStyleSheet("color:#06B6D4; font-weight:700;")
        self.limits_val_lbl = QLabel("-")
        self.limits_val_lbl.setWordWrap(True)
        self.equiv_val_lbl = QLabel("-")
        self.equiv_val_lbl.setWordWrap(True)
        self.equiv_val_lbl.setStyleSheet("color:#CBD5E1;")

        form.addRow("Parça:", self.part_val_lbl)
        form.addRow("Kategori:", self.cat_val_lbl)
        form.addRow("Kılıf:", self.pkg_val_lbl)
        form.addRow("Limitler:", self.limits_val_lbl)
        form.addRow("Muadiller:", self.equiv_val_lbl)
        s_lay.addLayout(form)

        pin_hdr = QHBoxLayout()
        pin_hdr.setSpacing(4)
        pin_lbl = QLabel("Pin Şeması:")
        pin_lbl.setStyleSheet("color:#94A3B8; font-size:11px; font-weight:600;")
        self.pinout_rot_btn = QPushButton("↻ 90° (0°)")
        self.pinout_rot_btn.setFixedHeight(22)
        self.pinout_rot_btn.setStyleSheet("padding:1px 8px; font-size:11px;")
        self.pinout_rot_btn.setToolTip("Pinout diyagramını mikroskoptaki çip yönüne göre 90° döndür")
        pin_hdr.addWidget(pin_lbl)
        pin_hdr.addStretch(1)
        pin_hdr.addWidget(self.pinout_rot_btn)
        s_lay.addLayout(pin_hdr)

        self.pinout_widget = PinoutDiagramWidget()
        s_lay.addWidget(self.pinout_widget)

        self.pinout_raw_lbl = QLabel("")
        self.pinout_raw_lbl.setWordWrap(True)
        self.pinout_raw_lbl.setStyleSheet("color:#94A3B8; font-size:11px;")
        s_lay.addWidget(self.pinout_raw_lbl)
        blay.addWidget(gb_spec)

        # Inventory Bridge & Elektro Live Stock
        gb_inv = QGroupBox("Elektro Canlı Stok & Envanter Köprüsü")
        i_lay = QVBoxLayout(gb_inv)
        i_lay.setSpacing(4)
        self.inventory_status_lbl = QLabel(f"REST API Hazır: {self._api_url}/api/v1/component/last")
        self.inventory_status_lbl.setWordWrap(True)
        self.inventory_status_lbl.setStyleSheet("color:#94A3B8; font-size:11px;")
        self.elektro_match_combo = QComboBox()
        self.elektro_match_combo.setToolTip("Elektro envanterinde bulunan stok ve muadil kayıtları")
        self.elektro_match_combo.setVisible(False)

        e_btn_row = QHBoxLayout()
        e_btn_row.setSpacing(4)
        self.elektro_dec_btn = QPushButton("-1 Düş")
        self.elektro_dec_btn.setEnabled(False)
        self.elektro_dec_btn.setToolTip("Seçili stoktan 1 adet düş (Elektro atomik hareket)")
        self.elektro_inc_btn = QPushButton("+1 Ekle")
        self.elektro_inc_btn.setEnabled(False)
        self.elektro_inc_btn.setToolTip("Seçili stoğa 1 adet ekle")
        self.elektro_add_new_btn = QPushButton("Elektro'ya Ekle")
        self.elektro_add_new_btn.setObjectName("CyanBtn")
        self.elektro_add_new_btn.setToolTip("Bu parçayı Elektro envanterine yeni stok kartı olarak ekle")
        for eb in (self.elektro_dec_btn, self.elektro_inc_btn, self.elektro_add_new_btn):
            eb.setStyleSheet("padding:3px 6px; font-size:11px;")
        e_btn_row.addWidget(self.elektro_dec_btn, 1)
        e_btn_row.addWidget(self.elektro_inc_btn, 1)
        e_btn_row.addWidget(self.elektro_add_new_btn, 2)

        i_lay.addWidget(self.inventory_status_lbl)
        i_lay.addWidget(self.elektro_match_combo)
        i_lay.addLayout(e_btn_row)
        blay.addWidget(gb_inv)

        blay.addStretch(1)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        # Bottom action buttons
        act_grid = QVBoxLayout()
        act_grid.setSpacing(4)

        row_ai = QHBoxLayout()
        row_ai.setSpacing(4)
        self.ai_btn = QPushButton("AI ile Yorumla (Gemini)")
        self.ai_btn.setObjectName("CyanBtn")
        self.learn_btn = QPushButton("DB'ye Öğret")
        self.learn_btn.setEnabled(True)
        self.learn_btn.setToolTip("Eşleşme yoksa elle yeni parça öğret veya mevcut/AI kaydını düzenleyip DB'ye kaydet")
        row_ai.addWidget(self.ai_btn, 2)
        row_ai.addWidget(self.learn_btn, 1)

        row_out = QHBoxLayout()
        row_out.setSpacing(4)
        self.report_note_btn = QPushButton("Rapor Notuna Ekle")
        self.save_card_btn = QPushButton("Kartı Kaydet (S)")
        self.save_card_btn.setObjectName("AccentBtn")
        row_out.addWidget(self.report_note_btn, 1)
        row_out.addWidget(self.save_card_btn, 1)

        row_inv = QHBoxLayout()
        row_inv.setSpacing(4)
        self.inventory_btn = QPushButton("Envanterde Ara")
        self.inventory_btn.setToolTip("Parça JSON verisini üret veya harici envanter API'sini sorgula")
        self.ai_settings_btn = QPushButton("AI & API Ayarları")
        self.ai_settings_btn.setToolTip("Gemini AI & Envanter Ayarları")
        row_inv.addWidget(self.inventory_btn, 1)
        row_inv.addWidget(self.ai_settings_btn, 1)

        act_grid.addLayout(row_ai)
        act_grid.addLayout(row_out)
        act_grid.addLayout(row_inv)
        outer.addLayout(act_grid)

        # Signals
        self.close_btn.clicked.connect(self.close_requested)
        self.rescan_mode_btn.clicked.connect(self.rescan_mode_requested)
        self.history_combo.currentIndexChanged.connect(self._on_history_selected)
        self.pinout_rot_btn.clicked.connect(self._rotate_pinout_diagram)
        self.scan_btn.clicked.connect(self.scan_requested)
        self.rotate_btn.clicked.connect(self.rotate_requested)
        self.ocr_light_btn.toggled.connect(self.uvc_ocr_preset_toggled)
        self.mode_combo.currentIndexChanged.connect(
            lambda: self.mode_changed.emit(self.selected_mode())
        )
        self.code_edit.returnPressed.connect(self._emit_manual_lookup)
        self.code_edit.textEdited.connect(self._on_code_text_edited)
        self.code_lookup_btn.clicked.connect(self._emit_manual_lookup)
        self.match_combo.currentIndexChanged.connect(self._on_match_selected)
        self.ai_btn.clicked.connect(self.ai_vision_requested)
        self.learn_btn.clicked.connect(self._emit_learn)
        self.ai_settings_btn.clicked.connect(self.settings_requested)
        self.report_note_btn.clicked.connect(self._emit_report_note)
        self.save_card_btn.clicked.connect(self.save_card_requested)
        self.inventory_btn.clicked.connect(self._emit_inventory_lookup)
        self.elektro_dec_btn.clicked.connect(lambda: self._emit_elektro_adjust(-1.0))
        self.elektro_inc_btn.clicked.connect(lambda: self._emit_elektro_adjust(1.0))
        self.elektro_add_new_btn.clicked.connect(self._emit_elektro_quick_add)
        self.set_scan_mode(False)

    def set_scan_mode(self, active: bool) -> None:
        flag = bool(active)
        self._scan_mode_active = flag
        self.scan_actions_bar.setVisible(flag)
        self.view_mode_bar.setVisible(not flag)
        self.mode_combo.setVisible(flag)
        self.close_btn.setText("Çık (Esc)" if flag else "Ayarlar")

    def _rotate_pinout_diagram(self) -> None:
        deg = self.pinout_widget.rotate_90()
        self.pinout_rot_btn.setText(f"↻ 90° ({deg}°)")

    def has_result(self) -> bool:
        return self._current_result is not None

    @staticmethod
    def _history_entry_meta(result: ComponentAnalysisResult) -> tuple[tuple[str, str, str], str]:
        if result.matches:
            m0 = result.matches[0]
            part = str(m0.get("part_number") or "").strip()
            code = str(m0.get("marking_code") or result.detected_code or "").strip()
            pkg = str(m0.get("package") or "").strip()
            key = (part.upper(), code.upper(), pkg.upper())
            if pkg and code:
                label = f"{part or code} [{pkg}] ({code})"
            elif pkg:
                label = f"{part or code} [{pkg}]"
            else:
                label = part or code or "Bilinmeyen"
            return key, label

        code = str(result.detected_code or "").strip()
        key = (code.upper(), str(result.source or "").upper(), "")
        if result.color_band_result:
            val = str(result.color_band_result.get("formatted_value") or "").strip()
            label = f"{val or code or 'Direnç'} (Renk)"
        elif result.passive_interpretations:
            val = str(result.passive_interpretations[0].get("formatted_value") or "").strip()
            label = f"{code} — {val}" if code and val else (val or code)
        else:
            label = code or "Bilinmeyen"
        return key, label

    def _record_history(
        self,
        result: ComponentAnalysisResult,
        raw_roi_bgr: Optional[np.ndarray],
    ) -> None:
        has_content = bool(
            result.matches
            or (result.detected_code or "").strip()
            or result.passive_interpretations
            or result.color_band_result
        )
        if not has_content:
            return

        key, _ = self._history_entry_meta(result)
        roi_copy = raw_roi_bgr.copy() if raw_roi_bgr is not None else None
        filtered = [
            (item_res, item_roi)
            for item_res, item_roi in self._history
            if self._history_entry_meta(item_res)[0] != key
        ]
        self._history = [(result, roi_copy)] + filtered[:9]

        self.history_combo.blockSignals(True)
        self.history_combo.clear()
        for h_res, _ in self._history:
            self.history_combo.addItem(self._history_entry_meta(h_res)[1])
        self.history_combo.setCurrentIndex(0)
        self.history_combo.blockSignals(False)
        self.history_row_widget.setVisible(len(self._history) > 0)

    def _on_history_selected(self, idx: int) -> None:
        if 0 <= idx < len(self._history):
            hist_res, hist_roi = self._history[idx]
            self.display_result(hist_res, raw_roi_bgr=hist_roi, _from_history=True)

    def _refresh_ai_btn_tooltip(self, verified_code: str = "") -> None:
        if verified_code:
            self.ai_btn.setToolTip(f"Düzeltilen '{verified_code}' kodu ile AI yorumlama yap")
        else:
            self.ai_btn.setToolTip("ROI görüntüsünü AI Vision ile analiz et")

    def _on_code_text_edited(self, text: str) -> None:
        clean = text.strip()
        self._code_user_edited = bool(clean)
        self._refresh_ai_btn_tooltip(clean)
        if clean:
            self.source_status_lbl.setText(
                f"Kod düzenlendi: '{clean}' — Ara (Enter) veya AI ile Yorumla'ya basın."
            )
            self.source_status_lbl.setStyleSheet("color:#06B6D4; font-size:11px;")

    def user_verified_code(self) -> str:
        txt = self.code_edit.text().strip()
        if not txt:
            return ""
        if self._code_user_edited or self._current_result is None:
            return txt
        if txt.upper() != str(self._current_result.detected_code or "").strip().upper():
            return txt
        return ""

    def selected_mode(self) -> str:
        return str(self.mode_combo.currentData() or "AUTO")

    def selected_match_index(self) -> int:
        idx = self.match_combo.currentIndex()
        return max(0, idx)

    def selected_match(self) -> Optional[dict[str, Any]]:
        if self._current_result is None or not self._current_result.matches:
            return None
        idx = self.selected_match_index()
        if 0 <= idx < len(self._current_result.matches):
            return self._current_result.matches[idx]
        return self._current_result.matches[0]

    def set_api_url(self, base_url: str, running: bool) -> None:
        self._api_url = base_url
        if running:
            self.inventory_status_lbl.setText(
                f"Envanter Köprüsü Hazır\nGET {base_url}/api/v1/component/last"
            )
            self.inventory_status_lbl.setStyleSheet("color:#22C55E; font-size:11px;")
        else:
            self.inventory_status_lbl.setText("Yerel REST API kapalı veya port meşgul.")
            self.inventory_status_lbl.setStyleSheet("color:#94A3B8; font-size:11px;")

    def set_ai_backend_label(self, _backend: str = "openai_compat") -> None:
        self.ai_btn.setText("AI ile Yorumla (Gemini)")

    def set_busy(self, busy: bool, message: str = "") -> None:
        self.scan_btn.setEnabled(not busy)
        self.ai_btn.setEnabled(not busy)
        self.code_lookup_btn.setEnabled(not busy)
        if message:
            self.source_status_lbl.setText(message)
            self.source_status_lbl.setStyleSheet("color:#F59E0B; font-size:11px; font-weight:600;")

    def set_report_added_count(self, count: int) -> None:
        self._report_added_count = max(0, int(count))
        if self._report_added_count > 0:
            self.report_note_btn.setText(f"Rapor Notuna Ekle ({self._report_added_count})")
        else:
            self.report_note_btn.setText("Rapor Notuna Ekle")

    def show_inventory_feedback(self, text: str, ok: bool = True) -> None:
        self.inventory_status_lbl.setText(text)
        self.inventory_status_lbl.setStyleSheet(
            f"color:{'#22C55E' if ok else '#F59E0B'}; font-size:11px; font-weight:600;"
        )

    def display_elektro_result(self, res: dict[str, Any]) -> None:
        online = bool(res.get("online"))
        exact: list[ElektroStockItem] = list(res.get("exact") or [])
        equiv: list[ElektroStockItem] = list(res.get("equivalents") or [])
        combined = exact + equiv

        self.elektro_match_combo.blockSignals(True)
        self.elektro_match_combo.clear()
        for it in combined:
            self.elektro_match_combo.addItem(it.format_combo_label(), it)
        self.elektro_match_combo.blockSignals(False)

        has_items = len(combined) > 0
        self.elektro_match_combo.setVisible(has_items)
        self.elektro_dec_btn.setEnabled(has_items)
        self.elektro_inc_btn.setEnabled(has_items)

        if not online:
            err = str(res.get("error") or "Elektro kapalı")
            self.inventory_status_lbl.setText(f"Elektro çevrimdışı — {err}\nYerel API: {self._api_url}")
            self.inventory_status_lbl.setStyleSheet("color:#94A3B8; font-size:11px;")
            return

        if not bool(res.get("ok", True)):
            err = str(res.get("error") or "Elektro arama hatası")
            self.inventory_status_lbl.setText(err)
            self.inventory_status_lbl.setStyleSheet("color:#F59E0B; font-size:11px; font-weight:700;")
            return

        if exact:
            top = exact[0]
            raf = f" | Raf: {top.raf_konum}" if top.raf_konum else ""
            in_stock = top.miktar > 0
            self.inventory_status_lbl.setText(
                f"Elektro Stok: {top.miktar:g} {top.birim}{raf} ({top.stok_adi})"
            )
            self.inventory_status_lbl.setStyleSheet(
                f"color:{'#22C55E' if in_stock else '#EF4444'}; font-size:11px; font-weight:700;"
            )
        elif equiv:
            top = equiv[0]
            raf = f" | Raf: {top.raf_konum}" if top.raf_konum else ""
            self.inventory_status_lbl.setText(
                f"Ana parça yok — Muadil {top.equivalent_code}: {top.miktar:g} {top.birim}{raf}"
            )
            self.inventory_status_lbl.setStyleSheet("color:#F59E0B; font-size:11px; font-weight:700;")
        else:
            self.inventory_status_lbl.setText("Elektro bağlı — Bu parça stokta yok ('Elektro'ya Ekle' ile ekleyebilirsiniz).")
            self.inventory_status_lbl.setStyleSheet("color:#F59E0B; font-size:11px;")

    def _emit_elektro_adjust(self, delta: float) -> None:
        item = self.elektro_match_combo.currentData()
        if isinstance(item, ElektroStockItem) and item.barkod:
            self.elektro_adjust_requested.emit(item.barkod, float(delta))

    def _emit_elektro_quick_add(self) -> None:
        m = self.selected_match() or {}
        code = self.code_edit.text().strip() or str(m.get("marking_code") or "")
        part = str(m.get("part_number") or code)
        pkg = str(m.get("package") or "SMD")
        cat = str(m.get("category") or "")
        ds = str(m.get("datasheet_url") or "")
        self.elektro_quick_add_requested.emit(
            {
                "marking_code": code,
                "part_number": part,
                "package": pkg,
                "category": cat,
                "datasheet_url": ds,
            }
        )

    def display_result(
        self,
        result: ComponentAnalysisResult,
        raw_roi_bgr: Optional[np.ndarray] = None,
        *,
        _from_history: bool = False,
    ) -> None:
        self._current_result = result
        self.set_busy(False)
        if not _from_history:
            self._record_history(result, raw_roi_bgr)

        raw_pm = _bgr_to_pixmap(raw_roi_bgr)
        if raw_pm is not None:
            self.raw_preview_lbl.setPixmap(raw_pm)
        proc_pm = _bgr_to_pixmap(result.preprocessed_preview_bgr)
        if proc_pm is not None:
            self.proc_preview_lbl.setPixmap(proc_pm)

        # Physical size badge
        pkg_est = result.package_estimate
        if pkg_est:
            self.size_badge_lbl.setText(
                f"~{pkg_est['length_mm']:.1f}×{pkg_est['width_mm']:.1f} mm → {pkg_est['best_package']}"
            )
        else:
            self.size_badge_lbl.setText("Boyut: Kalibrasyon yok")

        # Thermal fusion badge
        t_status = result.thermal_status
        t_note = result.thermal_note or "-"
        if t_status == "CRITICAL_OVERHEAT":
            self.thermal_badge_lbl.setStyleSheet("color:#EF4444; font-size:11px; font-weight:800;")
        elif t_status == "WARM":
            self.thermal_badge_lbl.setStyleSheet("color:#F59E0B; font-size:11px; font-weight:700;")
        elif t_status == "NORMAL":
            self.thermal_badge_lbl.setStyleSheet("color:#22C55E; font-size:11px; font-weight:700;")
        else:
            self.thermal_badge_lbl.setStyleSheet("color:#94A3B8; font-size:11px;")
        self.thermal_badge_lbl.setText(t_note)

        # Code & status
        self.code_edit.setText(result.detected_code)
        self._code_user_edited = (
            result.source == "MANUAL" and bool((result.detected_code or "").strip())
        )
        self._refresh_ai_btn_tooltip(self.user_verified_code())
        if result.error:
            self.source_status_lbl.setText(f"Hata: {result.error}")
            self.source_status_lbl.setStyleSheet("color:#EF4444; font-size:11px;")
        else:
            conf_pct = int(round(result.confidence * 100))
            cands = ", ".join(result.ocr_candidates[:4])
            extra = f" | Adaylar: {cands}" if cands and len(result.ocr_candidates) > 1 else ""
            note_txt = f" — {result.notes}" if result.notes else ""
            self.source_status_lbl.setText(
                f"Kaynak: {result.source} ({conf_pct}%){extra}{note_txt}"
            )
            self.source_status_lbl.setStyleSheet("color:#06B6D4; font-size:11px;")

        # Passive / color-band card
        if result.color_band_result:
            cb = result.color_band_result
            self.gb_passive.setVisible(True)
            self.passive_value_lbl.setText(f"Renk Bantlı Direnç: {cb.get('formatted_value', '-')}")
            self.passive_detail_lbl.setText(str(cb.get("notes", "")))
        elif result.passive_interpretations:
            self.gb_passive.setVisible(True)
            p0 = result.passive_interpretations[0]
            self.passive_value_lbl.setText(f"{p0.get('component_type')}: {p0.get('formatted_value')}")
            others = [
                f"{p.get('component_type')}: {p.get('formatted_value')} ({p.get('scheme')})"
                for p in result.passive_interpretations[1:]
            ]
            scheme_info = f"Şema: {p0.get('scheme', '')}"
            if others:
                scheme_info += " | Alternatif: " + "; ".join(others)
            self.passive_detail_lbl.setText(scheme_info)
        else:
            self.gb_passive.setVisible(False)

        # Matches combo
        self.match_combo.blockSignals(True)
        self.match_combo.clear()
        for m in result.matches:
            lbl = f"[{m.get('package', '?')}] {m.get('part_number', '?')} ({m.get('marking_code', '')})"
            self.match_combo.addItem(lbl, m)
        self.match_combo.blockSignals(False)

        self._render_selected_match()

    def _on_match_selected(self) -> None:
        self._render_selected_match()

    def _render_selected_match(self) -> None:
        m = self.selected_match()
        if m is None:
            self.part_val_lbl.setText("SQLite eşleşmesi bulunamadı")
            self.cat_val_lbl.setText("-")
            self.pkg_val_lbl.setText("-")
            self.limits_val_lbl.setText("Kod düzenleyip Ara'ya basın veya AI ile Yorumla'yı deneyin.")
            self.equiv_val_lbl.setText("-")
            self.pinout_widget.clear()
            self.pinout_raw_lbl.setText("")
            return

        part = str(m.get("part_number", "-"))
        cat = str(m.get("category", "-"))
        pkg = str(m.get("package", "-"))
        pinout = str(m.get("pinout_text", ""))
        equiv = str(m.get("equivalents", "-")) or "-"
        specs = m.get("specs") if isinstance(m.get("specs"), dict) else {}

        self.part_val_lbl.setText(part)
        self.cat_val_lbl.setText(cat)
        self.pkg_val_lbl.setText(pkg)
        if specs:
            spec_items = [f"{k}: {v}" for k, v in list(specs.items())[:8]]
            self.limits_val_lbl.setText(" | ".join(spec_items))
        else:
            self.limits_val_lbl.setText("-")
        self.equiv_val_lbl.setText(equiv)
        self.pinout_widget.set_component(pkg, pinout, part_number=part, category=cat)
        self.pinout_rot_btn.setText(f"↻ 90° ({self.pinout_widget.rotation_deg()}°)")
        self.pinout_raw_lbl.setText(f"Pinout: {pinout}" if pinout else "")
        self.learn_btn.setEnabled(True)

    def _emit_manual_lookup(self) -> None:
        code = self.code_edit.text().strip()
        if code:
            self.manual_lookup_requested.emit(code)

    def _emit_learn(self) -> None:
        m = self.selected_match()
        if m is not None:
            entry = dict(m)
            if not entry.get("marking_code"):
                entry["marking_code"] = self.code_edit.text().strip()
            self.learn_requested.emit(entry)
            return
        pkg_hint = ""
        if self._current_result and isinstance(self._current_result.package_estimate, dict):
            pkg_hint = str(self._current_result.package_estimate.get("best_package") or "")
        self.learn_requested.emit(
            {
                "marking_code": self.code_edit.text().strip(),
                "package": pkg_hint or "SOT-23",
                "source": "USER",
            }
        )

    def _emit_report_note(self) -> None:
        if self._current_result is None:
            return
        note = self._current_result.format_report_note(self.selected_match_index())
        self.add_to_report_requested.emit(note)

    def _emit_inventory_lookup(self) -> None:
        m = self.selected_match()
        payload = {
            "code": self.code_edit.text().strip() or (self._current_result.detected_code if self._current_result else ""),
            "part_number": m.get("part_number", "") if m else "",
            "package": m.get("package", "") if m else "",
            "result": self._current_result.to_dict() if self._current_result else {},
        }
        self.inventory_lookup_requested.emit(payload)
