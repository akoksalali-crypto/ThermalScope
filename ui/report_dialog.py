"""Corporate Turkish PDF Customer Repair Report dialog (F12)."""

from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
from typing import Callable, Optional

import cv2
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.config_manager import ReportDefaults
from utils.pdf_report import ReportData, generate_repair_report_pdf


def _bgr_to_pixmap(bgr: np.ndarray, max_w: int = 280, max_h: int = 160) -> QPixmap:
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    h, w, ch = rgb.shape
    qimg = QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888).copy()
    return QPixmap.fromImage(qimg).scaled(
        max_w, max_h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
    )


class RepairReportDialog(QDialog):
    """Modal dialog for reviewing Before/After captures and generating PDF reports."""

    def __init__(
        self,
        defaults: ReportDefaults,
        before_snap: Optional[tuple[np.ndarray, Optional[float], str]],
        after_snap: Optional[tuple[np.ndarray, Optional[float], str]],
        live_capture_fn: Callable[[], Optional[tuple[np.ndarray, Optional[float], str]]],
        on_defaults_updated: Callable[[str, str, str], None],
        thermal_curve_provider: Optional[Callable[[], Optional[dict]]] = None,
        on_history_updated: Optional[Callable[[str, str, str], None]] = None,
        initial_notes: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("PDF Müşteri Tamir Raporu — ThermalScope")
        self.setMinimumSize(760, 700)
        self._live_capture_fn = live_capture_fn
        self._on_defaults_updated = on_defaults_updated
        self._on_history_updated = on_history_updated
        self._curve_bundle = thermal_curve_provider() if thermal_curve_provider else None

        self._before_snap = before_snap
        self._after_snap = after_snap

        root = QVBoxLayout(self)
        root.setSpacing(10)

        # Preview cards
        prev_row = QHBoxLayout()
        self.before_preview_lbl = QLabel("Yakalanmadı")
        self.before_preview_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.before_preview_lbl.setMinimumHeight(165)
        self.before_preview_lbl.setStyleSheet("background:#0D1014; border:1px solid #2E3642;")
        self.before_info_lbl = QLabel("Max: -")
        self.cap_before_now_btn = QPushButton("Canlıdan Öncesi Yakala")

        gb_before = QGroupBox("Onarım Öncesi")
        bl = QVBoxLayout(gb_before)
        bl.addWidget(self.before_preview_lbl)
        bl.addWidget(self.before_info_lbl)
        bl.addWidget(self.cap_before_now_btn)

        self.after_preview_lbl = QLabel("Yakalanmadı")
        self.after_preview_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.after_preview_lbl.setMinimumHeight(165)
        self.after_preview_lbl.setStyleSheet("background:#0D1014; border:1px solid #2E3642;")
        self.after_info_lbl = QLabel("Max: -")
        self.cap_after_now_btn = QPushButton("Canlıdan Sonrası Yakala")

        gb_after = QGroupBox("Onarım Sonrası")
        al = QVBoxLayout(gb_after)
        al.addWidget(self.after_preview_lbl)
        al.addWidget(self.after_info_lbl)
        al.addWidget(self.cap_after_now_btn)

        prev_row.addWidget(gb_before)
        prev_row.addWidget(gb_after)
        root.addLayout(prev_row)

        self.delta_badge = QLabel("ΔT Kıyaslama: -")
        self.delta_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.delta_badge.setStyleSheet(
            "background:#1E293B; border:1px solid #06B6D4; border-radius:4px; padding:6px; font-weight:700; color:#E2E8F0;"
        )
        root.addWidget(self.delta_badge)

        curve_row = QHBoxLayout()
        self.include_curve_chk = QCheckBox("Isınma Grafiğini Rapora Ekle")
        curve_img = self._curve_bundle.get("image_bgr") if self._curve_bundle else None
        metrics = (self._curve_bundle.get("metrics") or {}) if self._curve_bundle else {}
        if curve_img is not None:
            self.include_curve_chk.setChecked(True)
            t0_v = metrics.get("t0_c")
            pk_v = metrics.get("peak_c")
            rt_v = metrics.get("peak_rate_c_per_s")
            t0_s = f"{t0_v:.1f} °C" if t0_v is not None else "-"
            pk_s = f"{pk_v:.1f} °C" if pk_v is not None else "-"
            rt_s = f"{rt_v:+.2f} °C/sn" if rt_v is not None else "-"
            summary_txt = f"T0: {t0_s}  |  Tepe: {pk_s}  |  Max Hız: {rt_s}"
        else:
            self.include_curve_chk.setChecked(False)
            self.include_curve_chk.setEnabled(False)
            summary_txt = "Yeterli grafik verisi yok"
        self.curve_summary_lbl = QLabel(summary_txt)
        self.curve_summary_lbl.setStyleSheet("color:#94A3B8;")
        curve_row.addWidget(self.include_curve_chk)
        curve_row.addStretch(1)
        curve_row.addWidget(self.curve_summary_lbl)
        root.addLayout(curve_row)

        # Form metadata
        gb_form = QGroupBox("Servis & Müşteri Bilgileri")
        form = QFormLayout(gb_form)
        form.setSpacing(6)

        self.company_edit = QLineEdit(defaults.company_name)
        logo_row = QHBoxLayout()
        self.logo_edit = QLineEdit(defaults.logo_path)
        self.logo_edit.setPlaceholderText("Opsiyonel firma logosu (PNG/JPG)")
        self.logo_browse_btn = QPushButton("Seç...")
        logo_row.addWidget(self.logo_edit)
        logo_row.addWidget(self.logo_browse_btn)

        self.tech_edit = QLineEdit(defaults.technician)
        self.customer_edit = QLineEdit()
        self.customer_edit.setPlaceholderText("Müşteri / Firma Adı")
        self.work_order_edit = QLineEdit(f"IE-{datetime.now().strftime('%Y%m%d-%H%M')}")
        self.device_edit = self._make_mru_combo(
            defaults.recent_devices,
            "Örn: MacBook Pro A2338 / iPhone 14 Pro / GPU PCB",
        )
        self.fault_edit = self._make_mru_combo(
            defaults.recent_faults,
            "Örn: PPBUS_G3H hattında kısa devre, C104 aşırı ısınma",
        )
        self.repair_edit = self._make_mru_combo(
            defaults.recent_repairs,
            "Örn: Arızalı C104 SMD kondansatör değiştirildi",
        )
        self.notes_edit = QPlainTextEdit()
        self.notes_edit.setMaximumHeight(68)
        self.notes_edit.setPlaceholderText("Teknisyen ölçüm notları ve test sonucu...")
        if initial_notes and initial_notes.strip():
            self.notes_edit.setPlainText(initial_notes.strip())

        form.addRow("Servis / Firma Adı:", self.company_edit)
        form.addRow("Firma Logosu:", logo_row)
        form.addRow("Teknisyen:", self.tech_edit)
        form.addRow("Müşteri Adı:", self.customer_edit)
        form.addRow("İş Emri No:", self.work_order_edit)
        form.addRow("Cihaz / Anakart Modeli:", self.device_edit)
        form.addRow("Arıza Tanımı:", self.fault_edit)
        form.addRow("Yapılan İşlem:", self.repair_edit)
        form.addRow("Teknisyen Notu:", self.notes_edit)
        root.addWidget(gb_form)

        # Action buttons
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.cancel_btn = QPushButton("Kapat")
        self.generate_btn = QPushButton("PDF Oluştur ve Kaydet")
        self.generate_btn.setObjectName("AccentBtn")
        self.generate_btn.setMinimumHeight(34)
        actions.addWidget(self.cancel_btn)
        actions.addWidget(self.generate_btn)
        root.addLayout(actions)

        self.logo_browse_btn.clicked.connect(self._browse_logo)
        self.cap_before_now_btn.clicked.connect(self._capture_before_now)
        self.cap_after_now_btn.clicked.connect(self._capture_after_now)
        self.cancel_btn.clicked.connect(self.reject)
        self.generate_btn.clicked.connect(self._generate_pdf)

        self._refresh_previews()

    @staticmethod
    def _make_mru_combo(items: list[str], placeholder: str) -> QComboBox:
        combo = QComboBox()
        combo.setEditable(True)
        combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        for item in items:
            clean = str(item).strip()
            if clean:
                combo.addItem(clean)
        combo.setCurrentIndex(-1)
        if combo.lineEdit() is not None:
            combo.lineEdit().clear()
            combo.lineEdit().setPlaceholderText(placeholder)
        return combo

    def _browse_logo(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Firma Logosu Seç", "", "Görseller (*.png *.jpg *.jpeg *.bmp)"
        )
        if path:
            self.logo_edit.setText(path)

    def _capture_before_now(self) -> None:
        snap = self._live_capture_fn()
        if snap is not None:
            self._before_snap = snap
            self._refresh_previews()

    def _capture_after_now(self) -> None:
        snap = self._live_capture_fn()
        if snap is not None:
            self._after_snap = snap
            self._refresh_previews()

    def _refresh_previews(self) -> None:
        b_max: Optional[float] = None
        a_max: Optional[float] = None

        if self._before_snap is not None:
            img, b_max, ts = self._before_snap
            self.before_preview_lbl.setPixmap(_bgr_to_pixmap(img))
            self.before_info_lbl.setText(
                f"Max: {b_max:.1f} °C ({ts})" if b_max is not None else f"Yakalandı ({ts})"
            )
        if self._after_snap is not None:
            img, a_max, ts = self._after_snap
            self.after_preview_lbl.setPixmap(_bgr_to_pixmap(img))
            self.after_info_lbl.setText(
                f"Max: {a_max:.1f} °C ({ts})" if a_max is not None else f"Yakalandı ({ts})"
            )

        if b_max is not None and a_max is not None:
            dt = a_max - b_max
            sign = "+" if dt > 0 else ""
            self.delta_badge.setText(
                f"Onarım Öncesi: {b_max:.1f} °C  →  Onarım Sonrası: {a_max:.1f} °C  |  ΔT: {sign}{dt:.1f} °C"
            )

    def _generate_pdf(self) -> None:
        company = self.company_edit.text().strip() or "ThermalScope Elektronik Servis"
        tech = self.tech_edit.text().strip()
        logo = self.logo_edit.text().strip()
        self._on_defaults_updated(company, tech, logo)

        device = self.device_edit.currentText().strip()
        fault = self.fault_edit.currentText().strip()
        repair = self.repair_edit.currentText().strip()
        if self._on_history_updated is not None:
            self._on_history_updated(device, fault, repair)

        data = ReportData(
            company_name=company,
            technician=tech,
            customer_name=self.customer_edit.text().strip(),
            work_order_no=self.work_order_edit.text().strip(),
            device_model=device,
            fault_description=fault,
            repair_action=repair,
            technician_notes=self.notes_edit.toPlainText().strip(),
            logo_path=logo,
            before_image_bgr=self._before_snap[0] if self._before_snap else None,
            before_max_c=self._before_snap[1] if self._before_snap else None,
            before_timestamp=self._before_snap[2] if self._before_snap else "",
            after_image_bgr=self._after_snap[0] if self._after_snap else None,
            after_max_c=self._after_snap[1] if self._after_snap else None,
            after_timestamp=self._after_snap[2] if self._after_snap else "",
            include_thermal_curve=bool(
                self.include_curve_chk.isChecked()
                and self._curve_bundle
                and self._curve_bundle.get("image_bgr") is not None
            ),
            thermal_curve_image_bgr=(
                self._curve_bundle.get("image_bgr") if self._curve_bundle else None
            ),
            curve_t0_c=(
                (self._curve_bundle.get("metrics") or {}).get("t0_c")
                if self._curve_bundle
                else None
            ),
            curve_peak_c=(
                (self._curve_bundle.get("metrics") or {}).get("peak_c")
                if self._curve_bundle
                else None
            ),
            curve_peak_rate_c_per_s=(
                (self._curve_bundle.get("metrics") or {}).get("peak_rate_c_per_s")
                if self._curve_bundle
                else None
            ),
            curve_csv_text=(
                str(self._curve_bundle.get("csv_text") or "")
                if self._curve_bundle
                else ""
            ),
        )

        try:
            pdf_path, archive_dir = generate_repair_report_pdf(data)
        except Exception as exc:
            QMessageBox.critical(self, "PDF Hatası", f"Rapor oluşturulamadı:\n{exc}")
            return

        box = QMessageBox(self)
        box.setWindowTitle("Rapor Oluşturuldu")
        box.setText(f"PDF raporu başarıyla kaydedildi:\n{pdf_path}")
        open_pdf_btn = box.addButton("PDF'i Aç", QMessageBox.ButtonRole.AcceptRole)
        open_dir_btn = box.addButton("Klasörü Aç", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Tamam", QMessageBox.ButtonRole.RejectRole)
        box.exec()

        clicked = box.clickedButton()
        if clicked == open_pdf_btn:
            os.startfile(str(pdf_path))
        elif clicked == open_dir_btn:
            os.startfile(str(archive_dir))
        self.accept()
