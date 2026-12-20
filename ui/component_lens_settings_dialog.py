"""In-app settings dialog for ComponentLens AI Vision (OpenCode / OpenAI-compat) and Inventory API."""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.config_manager import ComponentLensConfig
from services.elektro_client import ElektroClient, parse_elektro_pairing_code
from services.vision_client import GEMINI_BASE_URL, GEMINI_MODELS, VisionClient


def apply_elektro_pairing_input(
    raw: str,
    url_edit: QLineEdit,
    token_edit: QLineEdit,
) -> bool:
    """Split an `elektro-pair:...` string into separate URL and token edits."""
    parsed = parse_elektro_pairing_code(raw)
    if parsed is None:
        return False
    url, token = parsed
    url_edit.blockSignals(True)
    token_edit.blockSignals(True)
    try:
        url_edit.setText(url)
        token_edit.setText(token)
    finally:
        url_edit.blockSignals(False)
        token_edit.blockSignals(False)
    return True


class ComponentLensSettingsDialog(QDialog):
    """Modal dialog for configuring Gemini AI Vision and local Inventory bridge."""

    def __init__(self, cfg: ComponentLensConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("ComponentLens — Gemini AI & Envanter Ayarları")
        self.setMinimumWidth(560)
        self._cfg = replace(cfg)

        root = QVBoxLayout(self)
        root.setSpacing(10)

        # AI Vision Server Group
        gb_ai = QGroupBox("Gemini AI Vision")
        form_ai = QFormLayout(gb_ai)
        form_ai.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form_ai.setSpacing(6)

        self.base_url_edit = QLineEdit(str(cfg.vision_base_url or GEMINI_BASE_URL))
        self.base_url_edit.setPlaceholderText(GEMINI_BASE_URL)
        self.base_url_edit.setMinimumWidth(360)

        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        self.model_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.model_combo.setMinimumWidth(360)
        if self.model_combo.view() is not None:
            self.model_combo.view().setMinimumWidth(380)
        self.model_combo.addItems(GEMINI_MODELS)
        if self.model_combo.lineEdit() is not None:
            self.model_combo.lineEdit().setPlaceholderText("gemini-2.5-flash-lite")
        self.model_combo.setEditText(str(cfg.vision_model or GEMINI_MODELS[0]))

        self.api_key_edit = QLineEdit(str(cfg.vision_api_key or ""))
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_edit.setPlaceholderText("Google AI Studio API Key")

        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(5, 180)
        self.timeout_spin.setSuffix(" sn")
        self.timeout_spin.setValue(int(round(float(cfg.vision_timeout_sec or 90.0))))

        test_row = QHBoxLayout()
        self.test_btn = QPushButton("Bağlantıyı Test Et & Modelleri Getir")
        self.test_btn.setObjectName("CyanBtn")
        self.test_status_lbl = QLabel("Hazır")
        self.test_status_lbl.setWordWrap(True)
        self.test_status_lbl.setStyleSheet("color:#94A3B8; font-size:11px;")
        test_row.addWidget(self.test_btn, 0)
        test_row.addWidget(self.test_status_lbl, 1)

        form_ai.addRow("API URL:", self.base_url_edit)
        form_ai.addRow("Model:", self.model_combo)
        form_ai.addRow("API Key:", self.api_key_edit)
        form_ai.addRow("Zaman Aşımı:", self.timeout_spin)
        form_ai.addRow(test_row)
        root.addWidget(gb_ai)

        # Inventory & Local API Group
        gb_inv = QGroupBox("Yerel REST API & Envanter Köprüsü")
        form_inv = QFormLayout(gb_inv)
        form_inv.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form_inv.setSpacing(6)

        self.api_enabled_chk = QCheckBox("Yerel REST API & SSE Sunucusunu Etkinleştir")
        self.api_enabled_chk.setChecked(bool(cfg.api_enabled))

        self.api_port_spin = QSpinBox()
        self.api_port_spin.setRange(1024, 65535)
        self.api_port_spin.setValue(int(cfg.api_port or 8766))

        self.inv_url_edit = QLineEdit(str(cfg.inventory_endpoint_url or ""))
        self.inv_url_edit.setPlaceholderText("http://127.0.0.1:8765 veya elektro-pair:... yapıştırın")
        self.inv_token_edit = QLineEdit(str(getattr(cfg, "inventory_api_token", "") or ""))
        self.inv_token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.inv_token_edit.setPlaceholderText("Eşleştirme anahtarı (x-elektro-token) veya elektro-pair:...")
        self.inv_show_token_chk = QCheckBox("Göster")
        tok_row = QHBoxLayout()
        tok_row.setContentsMargins(0, 0, 0, 0)
        tok_row.setSpacing(4)
        tok_row.addWidget(self.inv_token_edit, 1)
        tok_row.addWidget(self.inv_show_token_chk, 0)

        self.elektro_test_btn = QPushButton("Elektro Bağlantı Testi")
        self.elektro_status_lbl = QLabel("")
        self.elektro_status_lbl.setWordWrap(True)
        self.elektro_status_lbl.setStyleSheet("color:#94A3B8; font-size:11px;")

        self.keep_panel_chk = QCheckBox("Komponent (L) modundan çıkınca sağ paneli açık tut")
        self.keep_panel_chk.setChecked(bool(cfg.keep_panel_open_after_exit))

        form_inv.addRow(self.api_enabled_chk)
        form_inv.addRow(self.keep_panel_chk)
        form_inv.addRow("Yerel API Portu:", self.api_port_spin)
        form_inv.addRow("Elektro Sunucu URL:", self.inv_url_edit)
        form_inv.addRow("Eşleştirme Anahtarı:", tok_row)
        form_inv.addRow(self.elektro_test_btn, self.elektro_status_lbl)
        root.addWidget(gb_inv)

        # Bottom actions
        btns = QHBoxLayout()
        btns.addStretch(1)
        self.cancel_btn = QPushButton("İptal")
        self.save_btn = QPushButton("Kaydet ve Uygula")
        self.save_btn.setObjectName("AccentBtn")
        btns.addWidget(self.cancel_btn)
        btns.addWidget(self.save_btn)
        root.addLayout(btns)

        self.inv_show_token_chk.toggled.connect(
            lambda show: self.inv_token_edit.setEchoMode(
                QLineEdit.EchoMode.Normal if show else QLineEdit.EchoMode.Password
            )
        )
        self.inv_url_edit.textChanged.connect(
            lambda txt: apply_elektro_pairing_input(txt, self.inv_url_edit, self.inv_token_edit)
        )
        self.inv_token_edit.textChanged.connect(
            lambda txt: apply_elektro_pairing_input(txt, self.inv_url_edit, self.inv_token_edit)
        )
        self.test_btn.clicked.connect(self._run_connection_test)
        self.elektro_test_btn.clicked.connect(self._run_elektro_test)
        self.cancel_btn.clicked.connect(self.reject)
        self.save_btn.clicked.connect(self._on_save)

    def _build_client_preview(self) -> VisionClient:
        return VisionClient(
            backend="openai_compat",
            base_url=self.base_url_edit.text().strip() or GEMINI_BASE_URL,
            provider_id="",
            model=self.model_combo.currentText().strip() or GEMINI_MODELS[0],
            username="",
            api_key=self.api_key_edit.text().strip(),
            timeout_sec=float(self.timeout_spin.value()),
        )

    def _run_connection_test(self) -> None:
        self.test_status_lbl.setText("Test ediliyor...")
        self.test_status_lbl.setStyleSheet("color:#F59E0B; font-size:11px;")
        res = self._build_client_preview().test_connection(timeout_sec=4.0)
        ok = bool(res.get("ok"))
        self.test_status_lbl.setText(str(res.get("message", "")))
        self.test_status_lbl.setStyleSheet(
            f"color:{'#22C55E' if ok else '#EF4444'}; font-size:11px; font-weight:600;"
        )
        if not ok:
            return

        models = res.get("models") or []
        if models:
            cur_m = self.model_combo.currentText().strip()
            self.model_combo.blockSignals(True)
            self.model_combo.clear()
            for m in models:
                self.model_combo.addItem(m)
            self.model_combo.setEditText(cur_m)
            self.model_combo.blockSignals(False)

    def _run_elektro_test(self) -> None:
        apply_elektro_pairing_input(
            self.inv_url_edit.text(), self.inv_url_edit, self.inv_token_edit
        ) or apply_elektro_pairing_input(
            self.inv_token_edit.text(), self.inv_url_edit, self.inv_token_edit
        )
        url = self.inv_url_edit.text().strip() or "http://127.0.0.1:8765"
        token = self.inv_token_edit.text().strip()
        res = ElektroClient(base_url=url, timeout_sec=2.5, access_token=token).test_status()
        ok = bool(res.get("ok"))
        self.elektro_status_lbl.setText(str(res.get("message", "")))
        self.elektro_status_lbl.setStyleSheet(
            f"color:{'#22C55E' if ok else '#F59E0B'}; font-size:11px; font-weight:600;"
        )

    def _on_save(self) -> None:
        self._cfg.vision_backend = "openai_compat"
        self._cfg.vision_base_url = self.base_url_edit.text().strip() or GEMINI_BASE_URL
        self._cfg.vision_provider_id = ""
        self._cfg.vision_model = self.model_combo.currentText().strip() or GEMINI_MODELS[0]
        self._cfg.vision_username = ""
        self._cfg.vision_api_key = self.api_key_edit.text().strip()
        self._cfg.vision_timeout_sec = float(self.timeout_spin.value())
        self._cfg.api_enabled = self.api_enabled_chk.isChecked()
        self._cfg.keep_panel_open_after_exit = self.keep_panel_chk.isChecked()
        self._cfg.api_port = int(self.api_port_spin.value())
        self._cfg.inventory_endpoint_url = self.inv_url_edit.text().strip()
        self._cfg.inventory_api_token = self.inv_token_edit.text().strip()
        self.accept()

    def updated_config(self) -> ComponentLensConfig:
        return replace(self._cfg)
