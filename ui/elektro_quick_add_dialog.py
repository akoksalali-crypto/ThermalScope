"""Dialog for quickly adding a recognized SMD component into Elektro inventory."""

from __future__ import annotations

from typing import Any, Optional

from PySide6.QtWidgets import (
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class ElektroQuickAddDialog(QDialog):
    """Modal dialog pre-filled with ComponentLens data for Elektro /api/stock/quick_add."""

    def __init__(
        self,
        initial_data: Optional[dict[str, Any]] = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Elektro Envanterine Yeni Parça Ekle")
        self.setMinimumWidth(420)
        d = dict(initial_data or {})
        self._result: dict[str, Any] = {}

        code = str(d.get("marking_code") or "").strip()
        part = str(d.get("part_number") or code).strip()
        pkg = str(d.get("package") or "SMD").strip()
        cat = str(d.get("category") or "").strip()
        ds_url = str(d.get("datasheet_url") or "").strip()

        default_name = f"{part} ({code})" if (code and code.upper() not in part.upper()) else part
        if cat:
            default_name = f"{default_name} - {cat}"

        root = QVBoxLayout(self)
        root.setSpacing(10)

        gb = QGroupBox("Elektro Stok Kartı")
        form = QFormLayout(gb)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.setSpacing(6)

        self.barkod_edit = QLineEdit(str(d.get("barkod") or code or part).strip())
        self.barkod_edit.setPlaceholderText("Benzersiz barkod veya SMD kodu (zorunlu)")
        self.stok_adi_edit = QLineEdit(str(d.get("stok_adi") or default_name).strip())
        self.stok_kodu_edit = QLineEdit(str(d.get("stok_kodu") or part or code).strip())
        self.kilif_edit = QLineEdit(pkg)
        self.raf_edit = QLineEdit(str(d.get("raf_konum") or "").strip())
        self.raf_edit.setPlaceholderText("Örn: B-14, Çekmece 3")

        self.miktar_spin = QDoubleSpinBox()
        self.miktar_spin.setRange(0.0, 999999.0)
        self.miktar_spin.setDecimals(0)
        self.miktar_spin.setValue(float(d.get("miktar") or 1.0))

        self.not_edit = QLineEdit(str(d.get("note") or "ThermalScope ComponentLens").strip())
        self.datasheet_edit = QLineEdit(ds_url)

        form.addRow("Barkod *:", self.barkod_edit)
        form.addRow("Stok Adı *:", self.stok_adi_edit)
        form.addRow("Stok Kodu:", self.stok_kodu_edit)
        form.addRow("Kılıf Tipi:", self.kilif_edit)
        form.addRow("Raf / Kutu:", self.raf_edit)
        form.addRow("Başlangıç Adet:", self.miktar_spin)
        form.addRow("Datasheet:", self.datasheet_edit)
        form.addRow("Not:", self.not_edit)
        root.addWidget(gb)

        self.err_lbl = QLabel("")
        self.err_lbl.setStyleSheet("color:#EF4444; font-weight:600; font-size:11px;")
        self.err_lbl.setVisible(False)
        root.addWidget(self.err_lbl)

        btns = QHBoxLayout()
        btns.addStretch(1)
        self.cancel_btn = QPushButton("İptal")
        self.save_btn = QPushButton("Elektro'ya Kaydet")
        self.save_btn.setObjectName("AccentBtn")
        btns.addWidget(self.cancel_btn)
        btns.addWidget(self.save_btn)
        root.addLayout(btns)

        self.cancel_btn.clicked.connect(self.reject)
        self.save_btn.clicked.connect(self._on_save)

    def _on_save(self) -> None:
        barkod = self.barkod_edit.text().strip()
        adi = self.stok_adi_edit.text().strip()
        if not barkod or not adi:
            self.err_lbl.setText("Barkod ve Stok Adı alanları zorunludur.")
            self.err_lbl.setVisible(True)
            return
        self._result = {
            "barkod": barkod,
            "stok_adi": adi,
            "stok_kodu": self.stok_kodu_edit.text().strip() or barkod,
            "kilif_tipi": self.kilif_edit.text().strip() or "SMD",
            "raf_konum": self.raf_edit.text().strip(),
            "miktar": float(self.miktar_spin.value()),
            "datasheet_url": self.datasheet_edit.text().strip(),
            "note": self.not_edit.text().strip() or "ThermalScope ComponentLens",
        }
        self.accept()

    def result_payload(self) -> dict[str, Any]:
        return dict(self._result)
