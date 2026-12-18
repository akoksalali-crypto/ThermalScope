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
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.config_manager import ComponentLensConfig
from services.elektro_client import ElektroClient
from services.vision_client import AI_VISION_PRESETS, VisionClient


class ComponentLensSettingsDialog(QDialog):
    """Modal dialog for configuring OpenCode Server / API Vision and local Inventory bridge."""

    def __init__(self, cfg: ComponentLensConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("ComponentLens — AI Vision & Envanter Ayarları")
        self.setMinimumWidth(480)
        self._cfg = replace(cfg)
        self._providers_cache: list[dict] = []

        root = QVBoxLayout(self)
        root.setSpacing(10)

        # AI Vision Server Group
        gb_ai = QGroupBox("AI Vision Sunucusu (OpenCode / Harici API)")
        form_ai = QFormLayout(gb_ai)
        form_ai.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form_ai.setSpacing(6)

        self.backend_combo = QComboBox()
        self.backend_combo.addItem("OpenCode Sunucusu (Yerel — :4096)", "opencode")
        self.backend_combo.addItem("OpenAI Uyumlu API (Ollama / LM Studio / Proxy)", "openai_compat")
        b_idx = self.backend_combo.findData(str(cfg.vision_backend or "opencode"))
        self.backend_combo.setCurrentIndex(max(0, b_idx))

        self.base_url_edit = QLineEdit(str(cfg.vision_base_url or "http://127.0.0.1:4096"))
        self.base_url_edit.setPlaceholderText("http://127.0.0.1:4096")

        self.provider_combo = QComboBox()
        self.provider_combo.setEditable(True)
        if self.provider_combo.lineEdit() is not None:
            self.provider_combo.lineEdit().setPlaceholderText("Boş = OpenCode varsayılanı (ör. openai, anthropic, google)")
        self.provider_combo.setEditText(str(cfg.vision_provider_id or ""))

        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        if self.model_combo.lineEdit() is not None:
            self.model_combo.lineEdit().setPlaceholderText("Boş = Sunucu varsayılanı (ör. gpt-4o, gemini-2.5-pro)")
        self.model_combo.setEditText(str(cfg.vision_model or ""))

        self.username_edit = QLineEdit(str(cfg.vision_username or "opencode"))
        self.username_edit.setPlaceholderText("opencode")

        self.api_key_edit = QLineEdit(str(cfg.vision_api_key or ""))
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key_edit.setPlaceholderText("Opsiyonel (OPENCODE_SERVER_PASSWORD veya Bearer API Key)")

        self.timeout_spin = QSpinBox()
        self.timeout_spin.setRange(5, 180)
        self.timeout_spin.setSuffix(" sn")
        self.timeout_spin.setValue(int(round(float(cfg.vision_timeout_sec or 45.0))))

        test_row = QHBoxLayout()
        self.test_btn = QPushButton("Bağlantıyı Test Et & Modelleri Getir")
        self.test_btn.setObjectName("CyanBtn")
        self.test_status_lbl = QLabel("Hazır")
        self.test_status_lbl.setWordWrap(True)
        self.test_status_lbl.setStyleSheet("color:#94A3B8; font-size:11px;")
        test_row.addWidget(self.test_btn, 0)
        test_row.addWidget(self.test_status_lbl, 1)

        preset_row = QHBoxLayout()
        preset_row.setContentsMargins(0, 0, 0, 0)
        preset_row.setSpacing(4)
        self.preset_btns: dict[str, QPushButton] = {}
        for pkey, label in (
            ("OpenCode", "OpenCode"),
            ("Gemini API", "Gemini API"),
            ("Ollama", "Ollama (Offline)"),
            ("LM Studio", "LM Studio"),
        ):
            btn = QPushButton(label)
            btn.setStyleSheet("padding: 3px 6px; font-size: 11px;")
            btn.clicked.connect(lambda _c, k=pkey: self.apply_preset(k))
            preset_row.addWidget(btn)
            self.preset_btns[pkey] = btn

        form_ai.addRow("Hazır Profil:", preset_row)
        form_ai.addRow("Sunucu Tipi:", self.backend_combo)
        form_ai.addRow("Sunucu Adresi:", self.base_url_edit)
        form_ai.addRow("Provider ID:", self.provider_combo)
        form_ai.addRow("Model ID:", self.model_combo)
        form_ai.addRow("Kullanıcı Adı:", self.username_edit)
        form_ai.addRow("Şifre / API Key:", self.api_key_edit)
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
        self.inv_url_edit.setPlaceholderText("http://127.0.0.1:8765 (Elektro Wi-Fi Sunucu)")
        self.elektro_test_btn = QPushButton("Elektro Bağlantı Testi")
        self.elektro_status_lbl = QLabel("")
        self.elektro_status_lbl.setWordWrap(True)
        self.elektro_status_lbl.setStyleSheet("color:#94A3B8; font-size:11px;")

        form_inv.addRow(self.api_enabled_chk)
        form_inv.addRow("Yerel API Portu:", self.api_port_spin)
        form_inv.addRow("Elektro Sunucu URL:", self.inv_url_edit)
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

        self.backend_combo.currentIndexChanged.connect(self._on_backend_changed)
        self.provider_combo.currentTextChanged.connect(self._on_provider_changed)
        self.test_btn.clicked.connect(self._run_connection_test)
        self.elektro_test_btn.clicked.connect(self._run_elektro_test)
        self.cancel_btn.clicked.connect(self.reject)
        self.save_btn.clicked.connect(self._on_save)

        self._sync_backend_fields()

    def apply_preset(self, preset_name: str) -> None:
        preset = AI_VISION_PRESETS.get(preset_name)
        if not preset:
            return
        b_idx = self.backend_combo.findData(preset["backend"])
        if b_idx >= 0:
            self.backend_combo.setCurrentIndex(b_idx)
        self.base_url_edit.setText(preset["base_url"])
        self.provider_combo.setEditText(preset["provider_id"])
        self.model_combo.setEditText(preset["model"])
        self.username_edit.setText(preset["username"])
        self._sync_backend_fields()
        self.test_status_lbl.setText(preset["hint"])
        self.test_status_lbl.setStyleSheet("color:#06B6D4; font-size:11px;")

    def _selected_backend(self) -> str:
        return str(self.backend_combo.currentData() or "opencode")

    def _sync_backend_fields(self) -> None:
        is_oc = self._selected_backend() == "opencode"
        self.provider_combo.setEnabled(is_oc)
        self.username_edit.setEnabled(is_oc)
        self.base_url_edit.setPlaceholderText(
            "http://127.0.0.1:4096" if is_oc else "http://127.0.0.1:11434/v1"
        )

    def _on_backend_changed(self) -> None:
        is_oc = self._selected_backend() == "opencode"
        cur_url = self.base_url_edit.text().strip()
        if is_oc and (not cur_url or "11434" in cur_url or "20128" in cur_url):
            self.base_url_edit.setText("http://127.0.0.1:4096")
        elif (not is_oc) and cur_url == "http://127.0.0.1:4096":
            self.base_url_edit.setText("http://127.0.0.1:11434/v1")
        self._sync_backend_fields()

    def _on_provider_changed(self, pid: str) -> None:
        clean_pid = pid.strip()
        if not self._providers_cache:
            return
        cur_model = self.model_combo.currentText().strip()
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        for p in self._providers_cache:
            if not clean_pid or p["id"] == clean_pid:
                for mid in p.get("models", []):
                    self.model_combo.addItem(mid if clean_pid else f"{p['id']}/{mid}")
        self.model_combo.setEditText(cur_model)
        self.model_combo.blockSignals(False)

    def _build_client_preview(self) -> VisionClient:
        return VisionClient(
            backend=self._selected_backend(),
            base_url=self.base_url_edit.text().strip(),
            provider_id=self.provider_combo.currentText().strip(),
            model=self.model_combo.currentText().strip(),
            username=self.username_edit.text().strip() or "opencode",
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

        providers = res.get("providers") or []
        models = res.get("models") or []
        self._providers_cache = providers
        if providers:
            cur_pid = self.provider_combo.currentText().strip()
            self.provider_combo.blockSignals(True)
            self.provider_combo.clear()
            for p in providers:
                self.provider_combo.addItem(p["id"])
            self.provider_combo.setEditText(cur_pid)
            self.provider_combo.blockSignals(False)
            self._on_provider_changed(cur_pid)
        elif models:
            cur_m = self.model_combo.currentText().strip()
            self.model_combo.blockSignals(True)
            self.model_combo.clear()
            for m in models:
                self.model_combo.addItem(m)
            self.model_combo.setEditText(cur_m)
            self.model_combo.blockSignals(False)

    def _run_elektro_test(self) -> None:
        url = self.inv_url_edit.text().strip() or "http://127.0.0.1:8765"
        res = ElektroClient(base_url=url, timeout_sec=2.5).test_status()
        ok = bool(res.get("ok"))
        self.elektro_status_lbl.setText(str(res.get("message", "")))
        self.elektro_status_lbl.setStyleSheet(
            f"color:{'#22C55E' if ok else '#F59E0B'}; font-size:11px; font-weight:600;"
        )

    def _on_save(self) -> None:
        self._cfg.vision_backend = self._selected_backend()
        self._cfg.vision_base_url = self.base_url_edit.text().strip() or "http://127.0.0.1:4096"
        self._cfg.vision_provider_id = self.provider_combo.currentText().strip()
        self._cfg.vision_model = self.model_combo.currentText().strip()
        self._cfg.vision_username = self.username_edit.text().strip() or "opencode"
        self._cfg.vision_api_key = self.api_key_edit.text().strip()
        self._cfg.vision_timeout_sec = float(self.timeout_spin.value())
        self._cfg.api_enabled = self.api_enabled_chk.isChecked()
        self._cfg.api_port = int(self.api_port_spin.value())
        self._cfg.inventory_endpoint_url = self.inv_url_edit.text().strip()
        self.accept()

    def updated_config(self) -> ComponentLensConfig:
        return replace(self._cfg)
