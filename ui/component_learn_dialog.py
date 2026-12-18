"""Studio modal dialog for teaching & editing SMD/THT components in local SQLite DB."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Optional

import cv2
import numpy as np
from PySide6.QtCore import QEvent, QObject, Qt, QThread, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QCompleter,
    QDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from services.package_catalog import (
    COMMON_PIN_LABELS,
    STANDARD_CATEGORIES,
    STANDARD_PACKAGES,
    PackageSpec,
    format_pin_map_to_text,
    get_pinout_templates,
    parse_datasheet_pinout_text,
    resolve_package_spec,
)
from ui.pinout_widget import PinoutDiagramWidget, parse_pinout_entries

if TYPE_CHECKING:
    from services.component_db import ComponentDatabase
    from services.elektro_client import ElektroClient
    from services.vision_client import VisionClient

_VMAX_ALIASES = ("vceo_v", "vds_v", "vrrm_v", "vz_v", "vin_max_v", "vmax_v", "vclamp_v")
_IMAX_ALIASES = ("ic_max_a", "id_a", "if_a", "iout_a", "imax_a", "ifsm_a")
_PMAX_ALIASES = ("pmax_w", "pd_w", "ptot_w")
_TJ_ALIASES = ("tj_max_c", "tj_c")
_AUX_ALIASES = ("rds_on_mohm", "vf_v", "vout_v", "hfe", "vce_sat_v")


def _coerce_scalar(val: str) -> Any:
    s = str(val).strip()
    try:
        if "." not in s and "e" not in s.lower():
            return int(s)
        return float(s)
    except ValueError:
        return s


def parse_specs_text(text: str) -> dict[str, Any]:
    """Parse either JSON dict or 'key=val, key2=val2' / 'key:val' spec strings."""
    raw = str(text or "").strip()
    if not raw:
        return {}
    if raw.startswith("{"):
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, dict):
                return loaded
        except json.JSONDecodeError:
            pass
    out: dict[str, Any] = {}
    for chunk in raw.replace(";", ",").replace("|", ",").split(","):
        part = chunk.strip()
        if not part:
            continue
        if "=" in part:
            k, v = part.split("=", 1)
        elif ":" in part:
            k, v = part.split(":", 1)
        else:
            continue
        key = k.strip()
        if key:
            out[key] = _coerce_scalar(v)
    return out


def format_specs_text(specs: Any) -> str:
    if not isinstance(specs, dict) or not specs:
        return ""
    return ", ".join(f"{k}={v}" for k, v in specs.items())


def _bgr_to_thumb_pixmap(bgr: Optional[np.ndarray], max_side: int = 112) -> Optional[QPixmap]:
    if bgr is None or not isinstance(bgr, np.ndarray) or bgr.size == 0:
        return None
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    h, w, ch = rgb.shape
    qimg = QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888)
    pm = QPixmap.fromImage(qimg.copy())
    return pm.scaled(
        max_side,
        max_side,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def _merge_unique_strings(*lists: list[str] | tuple[str, ...]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for seq in lists:
        for item in seq:
            clean = str(item or "").strip()
            if clean and clean.upper() not in seen:
                seen.add(clean.upper())
                out.append(clean)
    return out


class _PinFocusFilter(QObject):
    """Forwards FocusIn events on dynamic pin QLineEdits to highlight the diagram."""

    def __init__(self, pin_key: str, callback, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._pin_key = pin_key
        self._callback = callback

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.FocusIn:
            self._callback(self._pin_key)
        return super().eventFilter(obj, event)


class _PinoutPasteDialog(QDialog):
    """Multi-line datasheet pinout paste & parse helper dialog."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Datasheet Pinout Yapıştır")
        self.setMinimumSize(420, 280)
        self._parsed: dict[str, str] = {}

        lay = QVBoxLayout(self)
        info = QLabel(
            "PDF datasheet veya tablodan kopyaladığınız pin listesini yapıştırın.\n"
            "Örnek: '1  VIN  Input' | 'Pin 2 - GND' | '3,4  SW' | 'EPAD: GND'"
        )
        info.setWordWrap(True)
        info.setStyleSheet("color:#94A3B8; font-size:11px;")
        lay.addWidget(info)

        self.text_edit = QPlainTextEdit()
        self.text_edit.setPlaceholderText("1  VIN\n2  GND\n3  EN\n4  FB\n5  SW")
        lay.addWidget(self.text_edit, 1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel = QPushButton("İptal")
        apply_btn = QPushButton("Pinlere Yerleştir")
        apply_btn.setObjectName("AccentBtn")
        btns.addWidget(cancel)
        btns.addWidget(apply_btn)
        lay.addLayout(btns)

        cancel.clicked.connect(self.reject)
        apply_btn.clicked.connect(self._on_apply)

    def _on_apply(self) -> None:
        self._parsed = parse_datasheet_pinout_text(self.text_edit.toPlainText())
        self.accept()

    def parsed_pins(self) -> dict[str, str]:
        return dict(self._parsed)


class _DialogAiFillWorker(QThread):
    """Non-blocking AI lookup worker launched from inside ComponentLearnDialog."""

    finished_fill = Signal(object)  # VisionResult

    def __init__(
        self,
        vision_client: Any,
        roi_bgr: Optional[np.ndarray],
        verified_code: str,
        context_hint: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.vision_client = vision_client
        self.roi_bgr = roi_bgr
        self.verified_code = verified_code
        self.context_hint = context_hint

    def run(self) -> None:
        res = self.vision_client.analyze_component_image(
            self.roi_bgr,
            context_hint=self.context_hint,
            verified_code=self.verified_code,
        )
        self.finished_fill.emit(res)


class ComponentLearnDialog(QDialog):
    """Wide 2-column studio dialog for teaching SMD/THT components to local SQLite DB."""

    def __init__(
        self,
        initial_entry: Optional[dict[str, Any]] = None,
        parent: QWidget | None = None,
        *,
        db: Optional["ComponentDatabase"] = None,
        vision_client: Optional["VisionClient"] = None,
        roi_bgr: Optional[np.ndarray] = None,
        elektro_client: Optional["ElektroClient"] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("ComponentLens — Yerel DB'ye Parça Öğret / Düzenle")
        self.setMinimumSize(820, 560)

        entry = dict(initial_entry or {})
        self._db = db
        self._vision_client = vision_client
        self._roi_bgr = roi_bgr
        self._elektro_client = elektro_client
        self._origin_source = str(entry.get("source", "")).strip()
        self._saved_entry: dict[str, Any] = {}
        self._ai_worker: Optional[_DialogAiFillWorker] = None

        self._syncing_pinout = False
        self._syncing_specs = False
        self._pin_edits: dict[str, QLineEdit] = {}
        self._pin_filters: list[_PinFocusFilter] = []
        self._pin_cache: dict[str, str] = {}
        self._current_spec: PackageSpec = resolve_package_spec("")

        root = QVBoxLayout(self)
        root.setSpacing(8)

        # --- Top Bar: Clone Existing + DB Collision Warning ---
        top_bar = QHBoxLayout()
        top_bar.setSpacing(6)
        self.clone_combo = QComboBox()
        self.clone_combo.setEditable(True)
        self.clone_combo.setMinimumWidth(240)
        self.clone_combo.setToolTip("Benzer bir kayıtlı parçayı şablon olarak yükleyin")
        self.clone_load_btn = QPushButton("Şablondan Yükle")
        self._clone_records: list[dict[str, Any]] = []

        if self._db is not None:
            top_bar.addWidget(QLabel("Kayıttan Çoğalt:"))
            top_bar.addWidget(self.clone_combo, 1)
            top_bar.addWidget(self.clone_load_btn)
        else:
            self.clone_combo.setVisible(False)
            self.clone_load_btn.setVisible(False)

        self.collision_lbl = QLabel("")
        self.collision_lbl.setStyleSheet("color:#F59E0B; font-size:11px; font-weight:700;")
        self.collision_lbl.setVisible(False)
        top_bar.addWidget(self.collision_lbl)
        if self._db is not None or self.collision_lbl.isVisible():
            root.addLayout(top_bar)

        # --- Main 2-Column Body ---
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)

        # === LEFT COLUMN: Identity, Categories, Packages, Limits ===
        left_w = QWidget()
        left_lay = QVBoxLayout(left_w)
        left_lay.setContentsMargins(0, 0, 4, 0)
        left_lay.setSpacing(6)

        gb_id = QGroupBox("Parça Kimliği & Sınıflandırma")
        form_id = QFormLayout(gb_id)
        form_id.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form_id.setSpacing(6)

        self.marking_edit = QLineEdit(str(entry.get("marking_code", "")).strip())
        self.marking_edit.setPlaceholderText("Üzerindeki kod (ör. J3Y, A7, BQ24725)")

        self.part_edit = QLineEdit(str(entry.get("part_number", "")).strip())
        self.part_edit.setPlaceholderText("Gerçek parça adı (ör. S8050, BAV99, TPS51125)")

        self.category_combo = QComboBox()
        self.category_combo.setEditable(True)
        self.category_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        db_cats = self._db.list_distinct_categories() if self._db is not None else []
        all_cats = _merge_unique_strings(STANDARD_CATEGORIES, db_cats)
        self.category_combo.addItems(all_cats)
        cat_comp = QCompleter(all_cats, self)
        cat_comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        cat_comp.setFilterMode(Qt.MatchFlag.MatchContains)
        self.category_combo.setCompleter(cat_comp)
        self.category_combo.setEditText(str(entry.get("category", "")).strip() or "SMD Component")

        self.package_combo = QComboBox()
        self.package_combo.setEditable(True)
        self.package_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        std_pkg_names = [p.name for p in STANDARD_PACKAGES]
        db_pkgs = self._db.list_distinct_packages() if self._db is not None else []
        all_pkgs = _merge_unique_strings(std_pkg_names, db_pkgs)
        self.package_combo.addItems(all_pkgs)
        pkg_comp = QCompleter(all_pkgs, self)
        pkg_comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        pkg_comp.setFilterMode(Qt.MatchFlag.MatchContains)
        self.package_combo.setCompleter(pkg_comp)
        self.package_combo.setEditText(str(entry.get("package", "")).strip() or "SOT-23")

        form_id.addRow("Marking Kodu *:", self.marking_edit)
        form_id.addRow("Parça No *:", self.part_edit)
        form_id.addRow("Kategori:", self.category_combo)
        form_id.addRow("Kılıf (Package):", self.package_combo)
        left_lay.addWidget(gb_id)

        # Structured Electrical Limits
        gb_specs = QGroupBox("Elektriksel Limitler & Termal Sınır")
        sg = QGridLayout(gb_specs)
        sg.setSpacing(5)

        self.vmax_edit = QLineEdit()
        self.vmax_edit.setPlaceholderText("ör. 30")
        self.imax_edit = QLineEdit()
        self.imax_edit.setPlaceholderText("ör. 0.5")
        self.pmax_edit = QLineEdit()
        self.pmax_edit.setPlaceholderText("ör. 0.35")
        self.tj_max_edit = QLineEdit()
        self.tj_max_edit.setPlaceholderText("ör. 150")
        self.aux_spec_lbl = QLabel("Ek Param.:")
        self.aux_spec_edit = QLineEdit()
        self.aux_spec_edit.setPlaceholderText("ör. Rds/Vf/Vout/hFE")

        sg.addWidget(QLabel("Vmax (V):"), 0, 0)
        sg.addWidget(self.vmax_edit, 0, 1)
        sg.addWidget(QLabel("Imax (A):"), 0, 2)
        sg.addWidget(self.imax_edit, 0, 3)
        sg.addWidget(QLabel("Pmax (W):"), 1, 0)
        sg.addWidget(self.pmax_edit, 1, 1)
        sg.addWidget(QLabel("Tj_max (°C):"), 1, 2)
        sg.addWidget(self.tj_max_edit, 1, 3)
        sg.addWidget(self.aux_spec_lbl, 2, 0)
        sg.addWidget(self.aux_spec_edit, 2, 1, 1, 3)

        self.specs_edit = QLineEdit(format_specs_text(entry.get("specs")))
        self.specs_edit.setPlaceholderText("Ham/Ek: vceo_v=25, ic_max_a=0.5, tj_max_c=150")
        sg.addWidget(QLabel("Tüm Limitler:"), 3, 0)
        sg.addWidget(self.specs_edit, 3, 1, 1, 3)
        left_lay.addWidget(gb_specs)

        # Equivalents & Datasheet
        gb_extra = QGroupBox("Muadil & Dokümantasyon")
        ex_form = QFormLayout(gb_extra)
        ex_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        ex_form.setSpacing(5)
        self.equiv_edit = QLineEdit(str(entry.get("equivalents", "")).strip())
        self.equiv_edit.setPlaceholderText("Virgülle ayrılmış muadiller (ör. SS8050, BC817-25)")
        self.datasheet_edit = QLineEdit(str(entry.get("datasheet_url", "")).strip())
        self.datasheet_edit.setPlaceholderText("Opsiyonel datasheet URL")
        ex_form.addRow("Muadiller:", self.equiv_edit)
        ex_form.addRow("Datasheet:", self.datasheet_edit)
        left_lay.addWidget(gb_extra)
        left_lay.addStretch(1)

        # === RIGHT COLUMN: Interactive Pinout Diagram & Package-Aware Pin Editor ===
        right_w = QWidget()
        right_lay = QVBoxLayout(right_w)
        right_lay.setContentsMargins(4, 0, 0, 0)
        right_lay.setSpacing(6)

        gb_pin = QGroupBox("Kılıf Şeması & İnteraktif Pinout Editörü")
        pin_vlay = QVBoxLayout(gb_pin)
        pin_vlay.setSpacing(6)

        # Toolbar: Templates + Rotate + Paste + Clear
        tbar = QHBoxLayout()
        tbar.setSpacing(4)
        self.template_combo = QComboBox()
        self.template_combo.setMinimumWidth(140)
        self.apply_template_btn = QPushButton("Şablon Uygula")
        self.rotate_preview_btn = QPushButton("90°")
        self.rotate_preview_btn.setFixedWidth(40)
        self.rotate_preview_btn.setToolTip("Kılıf şemasını mikroskop yönüne göre 90° döndür")
        self.paste_pinout_btn = QPushButton("Metinden Yapıştır")
        self.clear_pins_btn = QPushButton("Temizle")
        tbar.addWidget(self.template_combo, 1)
        tbar.addWidget(self.apply_template_btn)
        tbar.addWidget(self.rotate_preview_btn)
        tbar.addWidget(self.paste_pinout_btn)
        tbar.addWidget(self.clear_pins_btn)
        pin_vlay.addLayout(tbar)

        # Diagram + Optional ROI Thumbnail
        prev_row = QHBoxLayout()
        prev_row.setSpacing(6)
        self.pinout_preview = PinoutDiagramWidget()
        self.pinout_preview.setMinimumHeight(192)
        self.pinout_preview.setMaximumHeight(224)
        self.pinout_preview.set_interactive(True)
        prev_row.addWidget(self.pinout_preview, 1)

        self.roi_thumb_lbl = QLabel()
        self.roi_thumb_lbl.setFixedSize(116, 116)
        self.roi_thumb_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.roi_thumb_lbl.setStyleSheet("background:#0D1014; border:1px solid #2E3642; border-radius:4px;")
        pm = _bgr_to_thumb_pixmap(self._roi_bgr, max_side=112)
        if pm is not None:
            self.roi_thumb_lbl.setPixmap(pm)
            self.roi_thumb_lbl.setToolTip("Kameradan yakalanan ROI referans görüntüsü")
            prev_row.addWidget(self.roi_thumb_lbl)
        else:
            self.roi_thumb_lbl.setVisible(False)
        pin_vlay.addLayout(prev_row)

        # Scrollable package-aware pin grid
        self.pin_grid_scroll = QScrollArea()
        self.pin_grid_scroll.setWidgetResizable(True)
        self.pin_grid_scroll.setMinimumHeight(165)
        self.pin_grid_container = QWidget()
        self.pin_grid_layout = QGridLayout(self.pin_grid_container)
        self.pin_grid_layout.setContentsMargins(4, 4, 4, 4)
        self.pin_grid_layout.setSpacing(4)
        self.pin_grid_scroll.setWidget(self.pin_grid_container)
        pin_vlay.addWidget(self.pin_grid_scroll, 1)

        # Raw pinout text (bidirectional sync)
        raw_row = QHBoxLayout()
        raw_row.setSpacing(4)
        raw_row.addWidget(QLabel("Ham Pinout:"))
        self.pinout_edit = QLineEdit(str(entry.get("pinout_text", "")).strip())
        self.pinout_edit.setPlaceholderText("1:Base, 2:Emitter, 3:Collector")
        raw_row.addWidget(self.pinout_edit, 1)
        pin_vlay.addLayout(raw_row)

        right_lay.addWidget(gb_pin, 1)

        splitter.addWidget(left_w)
        splitter.addWidget(right_w)
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 6)
        root.addWidget(splitter, 1)

        # Error label
        self.error_lbl = QLabel("")
        self.error_lbl.setStyleSheet("color:#EF4444; font-weight:600; font-size:11px;")
        self.error_lbl.setVisible(False)
        root.addWidget(self.error_lbl)

        # Bottom Action Row: AI Fill + Elektro Sync + Cancel/Save
        btns = QHBoxLayout()
        btns.setSpacing(6)
        self.ai_fill_btn = QPushButton("AI ile Doldur")
        self.ai_fill_btn.setObjectName("CyanBtn")
        self.ai_fill_btn.setEnabled(self._vision_client is not None)
        self.ai_fill_btn.setToolTip("Marking/Parça No ve/veya ROI kullanarak AI ile alanları doldur")
        btns.addWidget(self.ai_fill_btn)

        self.elektro_sync_chk = QCheckBox("Elektro'ya da ekle")
        self.elektro_shelf_edit = QLineEdit()
        self.elektro_shelf_edit.setPlaceholderText("Raf (ör. B-14)")
        self.elektro_shelf_edit.setMaximumWidth(110)
        self.elektro_shelf_edit.setEnabled(False)
        if self._elektro_client is None:
            self.elektro_sync_chk.setVisible(False)
            self.elektro_shelf_edit.setVisible(False)
        else:
            btns.addWidget(self.elektro_sync_chk)
            btns.addWidget(self.elektro_shelf_edit)

        btns.addStretch(1)
        self.cancel_btn = QPushButton("İptal")
        self.save_btn = QPushButton("Veritabanına Kaydet")
        self.save_btn.setObjectName("AccentBtn")
        btns.addWidget(self.cancel_btn)
        btns.addWidget(self.save_btn)
        root.addLayout(btns)

        # --- Populate initial state & connect signals ---
        self._load_clone_list()
        self._seed_structured_specs_from_dict(entry.get("specs"))
        self._update_aux_spec_label()
        self._rebuild_template_combo()
        self._seed_pin_cache_from_text(self.pinout_edit.text())
        self._rebuild_pin_grid()
        self._check_db_collision()

        self.marking_edit.textChanged.connect(self._check_db_collision)
        self.package_combo.currentTextChanged.connect(self._on_package_changed)
        self.category_combo.currentTextChanged.connect(self._on_category_changed)
        self.part_edit.textChanged.connect(self._refresh_pinout_preview)

        for e in (self.vmax_edit, self.imax_edit, self.pmax_edit, self.tj_max_edit, self.aux_spec_edit):
            e.textChanged.connect(self._on_structured_specs_changed)
        self.specs_edit.textChanged.connect(self._on_raw_specs_changed)

        self.pinout_edit.textChanged.connect(self._on_raw_pinout_changed)
        self.pinout_preview.pin_clicked.connect(self._on_diagram_pin_clicked)
        self.apply_template_btn.clicked.connect(self._apply_selected_template)
        self.rotate_preview_btn.clicked.connect(self.pinout_preview.rotate_90)
        self.paste_pinout_btn.clicked.connect(self._open_paste_dialog)
        self.clear_pins_btn.clicked.connect(self._clear_all_pins)
        self.clone_load_btn.clicked.connect(self._load_selected_clone)
        self.ai_fill_btn.clicked.connect(self._start_ai_fill)
        self.elektro_sync_chk.toggled.connect(self.elektro_shelf_edit.setEnabled)

        self.cancel_btn.clicked.connect(self.reject)
        self.save_btn.clicked.connect(self._on_save)
        self._refresh_pinout_preview()

    # ------------------------------------------------------------------
    # Clone & Collision Helpers
    # ------------------------------------------------------------------
    def _load_clone_list(self) -> None:
        if self._db is None:
            return
        self._clone_records = self._db.list_markings_for_clone(limit=200)
        self.clone_combo.clear()
        labels: list[str] = []
        for idx, rec in enumerate(self._clone_records):
            lbl = f"{rec.get('marking_code', '')} | {rec.get('part_number', '')} [{rec.get('package', '')}]"
            self.clone_combo.addItem(lbl, idx)
            labels.append(lbl)
        comp = QCompleter(labels, self)
        comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        comp.setFilterMode(Qt.MatchFlag.MatchContains)
        self.clone_combo.setCompleter(comp)

    def _load_selected_clone(self) -> None:
        idx = self.clone_combo.currentIndex()
        rec: Optional[dict[str, Any]] = None
        if 0 <= idx < len(self._clone_records) and self.clone_combo.currentText().strip() == self.clone_combo.itemText(idx):
            rec = self._clone_records[idx]
        else:
            txt = self.clone_combo.currentText().strip().upper()
            for r in self._clone_records:
                if str(r.get("marking_code", "")).strip().upper() == txt or str(r.get("part_number", "")).strip().upper() == txt:
                    rec = r
                    break
        if rec is None:
            return
        self._apply_entry_dict(rec)

    def _apply_entry_dict(self, rec: dict[str, Any]) -> None:
        self.marking_edit.setText(str(rec.get("marking_code", "")).strip())
        self.part_edit.setText(str(rec.get("part_number", "")).strip())
        if rec.get("category"):
            self.category_combo.setEditText(str(rec["category"]).strip())
        if rec.get("package"):
            self.package_combo.setEditText(str(rec["package"]).strip())
        if rec.get("equivalents") is not None:
            self.equiv_edit.setText(str(rec.get("equivalents", "")).strip())
        if rec.get("datasheet_url") is not None:
            self.datasheet_edit.setText(str(rec.get("datasheet_url", "")).strip())
        if isinstance(rec.get("specs"), dict):
            self.specs_edit.setText(format_specs_text(rec["specs"]))
        self.pinout_edit.setText(str(rec.get("pinout_text", "")).strip())

    def _check_db_collision(self) -> None:
        if self._db is None:
            self.collision_lbl.setVisible(False)
            return
        code = self.marking_edit.text().strip()
        pkg = self.package_combo.currentText().strip()
        if not code:
            self.collision_lbl.setVisible(False)
            return
        hits = self._db.find_existing_marking(code, pkg)
        if hits:
            part = hits[0].get("part_number", "")
            self.collision_lbl.setText(f"Mevcut kayıt güncellenecek ({part})")
            self.collision_lbl.setVisible(True)
        else:
            any_hits = self._db.find_existing_marking(code, "")
            if any_hits:
                pkgs = ", ".join(str(h.get("package", "")) for h in any_hits[:3])
                self.collision_lbl.setText(f"Bilgi: '{code}' farklı kılıfta var ({pkgs})")
                self.collision_lbl.setVisible(True)
            else:
                self.collision_lbl.setVisible(False)

    # ------------------------------------------------------------------
    # Category & Package Adaptive Specs
    # ------------------------------------------------------------------
    def _spec_keys_for_category(self) -> tuple[str, str, str, str, str, str]:
        cat = self.category_combo.currentText().upper()
        if "MOSFET" in cat:
            return ("vds_v", "id_a", "pmax_w", "tj_max_c", "rds_on_mohm", "Rds(on) (mΩ):")
        if "DIODE" in cat or "TVS" in cat or "RECTIFIER" in cat or "ZENER" in cat:
            return ("vrrm_v", "if_a", "pmax_w", "tj_max_c", "vf_v", "Vf (V):")
        if "LDO" in cat or "REGULATOR" in cat or "BUCK" in cat or "BOOST" in cat:
            return ("vin_max_v", "iout_a", "pmax_w", "tj_max_c", "vout_v", "Vout (V):")
        if "NPN" in cat or "PNP" in cat or "TRANSISTOR" in cat or "IGBT" in cat:
            return ("vceo_v", "ic_max_a", "pmax_w", "tj_max_c", "hfe", "hFE / Kazanç:")
        return ("vmax_v", "imax_a", "pmax_w", "tj_max_c", "notes", "Ek Değer:")

    def _update_aux_spec_label(self) -> None:
        _, _, _, _, _, aux_lbl = self._spec_keys_for_category()
        self.aux_spec_lbl.setText(aux_lbl)

    def _seed_structured_specs_from_dict(self, raw_specs: Any) -> None:
        if not isinstance(raw_specs, dict):
            return
        self._syncing_specs = True
        try:
            lower_map = {str(k).lower(): v for k, v in raw_specs.items()}

            def _pick(aliases: tuple[str, ...]) -> str:
                for k in aliases:
                    if k in lower_map and lower_map[k] not in (None, ""):
                        return str(lower_map[k])
                return ""

            self.vmax_edit.setText(_pick(_VMAX_ALIASES))
            self.imax_edit.setText(_pick(_IMAX_ALIASES))
            self.pmax_edit.setText(_pick(_PMAX_ALIASES))
            self.tj_max_edit.setText(_pick(_TJ_ALIASES))
            self.aux_spec_edit.setText(_pick(_AUX_ALIASES))
        finally:
            self._syncing_specs = False

    def _on_raw_specs_changed(self) -> None:
        if self._syncing_specs:
            return
        parsed = parse_specs_text(self.specs_edit.text())
        self._seed_structured_specs_from_dict(parsed)

    def _on_structured_specs_changed(self) -> None:
        if self._syncing_specs:
            return
        self._syncing_specs = True
        try:
            vk, ik, pk, tjk, ak, _ = self._spec_keys_for_category()
            parsed = parse_specs_text(self.specs_edit.text())
            pairs = (
                (vk, _VMAX_ALIASES, self.vmax_edit.text().strip()),
                (ik, _IMAX_ALIASES, self.imax_edit.text().strip()),
                (pk, _PMAX_ALIASES, self.pmax_edit.text().strip()),
                (tjk, _TJ_ALIASES, self.tj_max_edit.text().strip()),
                (ak, _AUX_ALIASES, self.aux_spec_edit.text().strip()),
            )
            for canonical_key, aliases, val in pairs:
                for a in aliases:
                    parsed.pop(a, None)
                if val:
                    parsed[canonical_key] = _coerce_scalar(val)
            self.specs_edit.setText(format_specs_text(parsed))
        finally:
            self._syncing_specs = False

    def _merged_specs_dict(self) -> dict[str, Any]:
        specs = parse_specs_text(self.specs_edit.text())
        vk, ik, pk, tjk, ak, _ = self._spec_keys_for_category()
        for key, edit in (
            (vk, self.vmax_edit),
            (ik, self.imax_edit),
            (pk, self.pmax_edit),
            (tjk, self.tj_max_edit),
            (ak, self.aux_spec_edit),
        ):
            val = edit.text().strip()
            if val and not any(k.lower() == key for k in specs):
                specs[key] = _coerce_scalar(val)
        return specs

    # ------------------------------------------------------------------
    # Package-Aware Pin Grid & Bidirectional Pinout Sync
    # ------------------------------------------------------------------
    def _on_category_changed(self) -> None:
        self._update_aux_spec_label()
        self._rebuild_template_combo()
        self._refresh_pinout_preview()

    def _on_package_changed(self) -> None:
        self._capture_pin_cache()
        self._rebuild_template_combo()
        self._rebuild_pin_grid()
        self._check_db_collision()
        self._refresh_pinout_preview()

    def _rebuild_template_combo(self) -> None:
        cat = self.category_combo.currentText().strip()
        pkg = self.package_combo.currentText().strip()
        templates = get_pinout_templates(cat, pkg)
        self.template_combo.clear()
        for title, pinout in templates:
            self.template_combo.addItem(title, pinout)

    def _apply_selected_template(self) -> None:
        pinout = str(self.template_combo.currentData() or "").strip()
        if not pinout:
            return
        self.pinout_edit.setText(pinout)

    def _seed_pin_cache_from_text(self, text: str) -> None:
        entries = parse_pinout_entries(text)
        self._pin_cache = {str(p).strip().upper(): lbl for p, lbl in entries if str(p).strip()}

    def _capture_pin_cache(self) -> None:
        for k, edit in self._pin_edits.items():
            val = edit.text().strip()
            if val:
                self._pin_cache[k.upper()] = val
            else:
                self._pin_cache.pop(k.upper(), None)

    def _make_pin_edit(self, pin_key: str) -> QLineEdit:
        val = self._pin_cache.get(pin_key.upper(), "")
        if not val and pin_key.upper() in ("TAB", "EPAD"):
            val = self._pin_cache.get("4", "")
        edit = QLineEdit(val)
        edit.setPlaceholderText("VIN / GND / OUT...")
        comp = QCompleter(list(COMMON_PIN_LABELS), edit)
        comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        comp.setFilterMode(Qt.MatchFlag.MatchContains)
        edit.setCompleter(comp)
        filt = _PinFocusFilter(pin_key, self.pinout_preview.set_active_pin, edit)
        edit.installEventFilter(filt)
        self._pin_filters.append(filt)
        edit.textChanged.connect(self._on_pin_box_edited)
        self._pin_edits[pin_key] = edit
        return edit

    def _clear_pin_grid_widgets(self) -> None:
        self._pin_edits.clear()
        self._pin_filters.clear()
        while self.pin_grid_layout.count():
            item = self.pin_grid_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _add_pin_pair(self, row: int, col: int, pin_key: str, display_label: str) -> None:
        lbl = QLabel(display_label)
        lbl.setStyleSheet("color:#94A3B8; font-size:11px; font-weight:600;")
        edit = self._make_pin_edit(pin_key)
        self.pin_grid_layout.addWidget(lbl, row, col)
        self.pin_grid_layout.addWidget(edit, row, col + 1)

    def _rebuild_pin_grid(self) -> None:
        self._clear_pin_grid_widgets()
        pkg_name = self.package_combo.currentText().strip()
        max_pin = max([int(k) for k in self._pin_cache if k.isdigit()] or [0])
        spec = resolve_package_spec(pkg_name, pin_hint=max_pin)
        self._current_spec = spec
        g = self.pin_grid_layout

        if spec.layout == "TWO_PIN":
            self._add_pin_pair(0, 0, "1", "Pin 1 (Katot/-):")
            self._add_pin_pair(0, 2, "2", "Pin 2 (Anot/+):")
        elif spec.layout == "SOT23_3":
            self._add_pin_pair(0, 1, "3", "Pin 3 (Üst):")
            self._add_pin_pair(1, 0, "1", "Pin 1 (Sol-Alt):")
            self._add_pin_pair(1, 2, "2", "Pin 2 (Sağ-Alt):")
        elif spec.layout == "TAB_4":
            self._add_pin_pair(0, 1, "TAB", "Tab (Pin 4):")
            self._add_pin_pair(1, 0, "1", "Pin 1:")
            self._add_pin_pair(2, 0, "2", "Pin 2:")
            self._add_pin_pair(3, 0, "3", "Pin 3:")
        elif spec.layout == "INLINE":
            r = 0
            if spec.has_tab:
                self._add_pin_pair(r, 0, "TAB", "Tab / Gövde:")
                r += 1
            for i in range(1, spec.pin_count + 1):
                self._add_pin_pair(r, ((i - 1) % 3) * 2, str(i), f"Pin {i}:")
                if i % 3 == 0:
                    r += 1
        elif spec.layout == "DUAL_ROW":
            total = max(4, spec.pin_count)
            left_n = (total + 1) // 2
            right_n = total - left_n
            hdr_l = QLabel("Sol Kenar (1..)")
            hdr_r = QLabel("Sağ Kenar (..N)")
            hdr_l.setStyleSheet("color:#06B6D4; font-size:11px; font-weight:700;")
            hdr_r.setStyleSheet("color:#06B6D4; font-size:11px; font-weight:700;")
            g.addWidget(hdr_l, 0, 0, 1, 2)
            g.addWidget(hdr_r, 0, 2, 1, 2)
            for i in range(max(left_n, right_n)):
                if i < left_n:
                    self._add_pin_pair(i + 1, 0, str(i + 1), f"Pin {i + 1}:")
                if i < right_n:
                    rp = total - i
                    self._add_pin_pair(i + 1, 2, str(rp), f"Pin {rp}:")
            if spec.has_tab:
                self._add_pin_pair(max(left_n, right_n) + 1, 0, spec.tab_label, f"{spec.tab_label}:")
        else:
            # QUAD_FLAT: 4 physical edges (Left, Bottom, Right bottom->top, Top right->left)
            total = max(8, spec.pin_count)
            per = max(2, total // 4)
            extra = total - per * 4
            counts = [
                per + (1 if extra > 0 else 0),
                per + (1 if extra > 1 else 0),
                per + (1 if extra > 2 else 0),
                per,
            ]
            sides = ("Sol Kenar", "Alt Kenar", "Sağ Kenar (Aşağı→Yukarı)", "Üst Kenar (Sağ→Sol)")
            p_idx = 1
            row = 0
            for s_name, cnt in zip(sides, counts):
                sh = QLabel(f"— {s_name} —")
                sh.setStyleSheet("color:#06B6D4; font-size:11px; font-weight:700;")
                g.addWidget(sh, row, 0, 1, 4)
                row += 1
                for c in range(cnt):
                    col = (c % 2) * 2
                    self._add_pin_pair(row, col, str(p_idx), f"Pin {p_idx}:")
                    if col == 2 or c == cnt - 1:
                        row += 1
                    p_idx += 1
            if spec.has_tab:
                self._add_pin_pair(row, 0, spec.tab_label, f"{spec.tab_label}:")

    def _on_pin_box_edited(self) -> None:
        if self._syncing_pinout:
            return
        self._capture_pin_cache()
        text = format_pin_map_to_text(self._pin_cache, self._current_spec)
        self._syncing_pinout = True
        try:
            self.pinout_edit.setText(text)
        finally:
            self._syncing_pinout = False
        self._refresh_pinout_preview()

    def _on_raw_pinout_changed(self) -> None:
        if self._syncing_pinout:
            return
        self._seed_pin_cache_from_text(self.pinout_edit.text())
        self._syncing_pinout = True
        try:
            for k, edit in self._pin_edits.items():
                val = self._pin_cache.get(k.upper(), "")
                if not val and k.upper() in ("TAB", "EPAD"):
                    val = self._pin_cache.get("4", "")
                if edit.text() != val:
                    edit.setText(val)
        finally:
            self._syncing_pinout = False
        self._refresh_pinout_preview()

    def _on_diagram_pin_clicked(self, pin_key: str) -> None:
        target = self._pin_edits.get(pin_key)
        if target is None and pin_key == "4":
            target = self._pin_edits.get("TAB")
        elif target is None and pin_key.upper() in ("TAB", "EPAD"):
            target = self._pin_edits.get("TAB") or self._pin_edits.get("EPAD") or self._pin_edits.get("4")
        if target is not None:
            self.pin_grid_scroll.ensureWidgetVisible(target)
            target.setFocus()
            target.selectAll()

    def _open_paste_dialog(self) -> None:
        dlg = _PinoutPasteDialog(parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        parsed = dlg.parsed_pins()
        if not parsed:
            return
        self._pin_cache.update({str(k).upper(): v for k, v in parsed.items()})
        max_pin = max([int(k) for k in self._pin_cache if k.isdigit()] or [0])
        if max_pin > self._current_spec.pin_count:
            self._rebuild_pin_grid()
        else:
            self._syncing_pinout = True
            try:
                for k, edit in self._pin_edits.items():
                    val = self._pin_cache.get(k.upper(), "")
                    if not val and k.upper() in ("TAB", "EPAD"):
                        val = self._pin_cache.get("4", "")
                    edit.setText(val)
            finally:
                self._syncing_pinout = False
        self.pinout_edit.setText(format_pin_map_to_text(self._pin_cache, self._current_spec))
        self._refresh_pinout_preview()

    def _clear_all_pins(self) -> None:
        self._pin_cache.clear()
        self._syncing_pinout = True
        try:
            for edit in self._pin_edits.values():
                edit.clear()
            self.pinout_edit.clear()
        finally:
            self._syncing_pinout = False
        self._refresh_pinout_preview()

    def _refresh_pinout_preview(self) -> None:
        self.pinout_preview.set_component(
            package=self.package_combo.currentText().strip(),
            pinout_text=self.pinout_edit.text().strip(),
            part_number=self.part_edit.text().strip(),
            category=self.category_combo.currentText().strip(),
        )

    # ------------------------------------------------------------------
    # In-Dialog AI Auto-Fill
    # ------------------------------------------------------------------
    def _start_ai_fill(self) -> None:
        if self._vision_client is None or (self._ai_worker is not None and self._ai_worker.isRunning()):
            return
        code = self.marking_edit.text().strip() or self.part_edit.text().strip()
        if not code and (self._roi_bgr is None or self._roi_bgr.size == 0):
            self.error_lbl.setText("AI ile doldurmak için Marking Kodu veya Parça No girin.")
            self.error_lbl.setVisible(True)
            return
        self.error_lbl.setVisible(False)
        self.ai_fill_btn.setEnabled(False)
        self.ai_fill_btn.setText("AI Yorumluyor...")
        pkg_hint = self.package_combo.currentText().strip()
        cat_hint = self.category_combo.currentText().strip()
        ctx = f"Selected package: {pkg_hint}; category hint: {cat_hint}"
        self._ai_worker = _DialogAiFillWorker(
            vision_client=self._vision_client,
            roi_bgr=self._roi_bgr,
            verified_code=code,
            context_hint=ctx,
            parent=self,
        )
        self._ai_worker.finished_fill.connect(self._on_ai_fill_finished)
        self._ai_worker.start()

    def _on_ai_fill_finished(self, vres: Any) -> None:
        self.ai_fill_btn.setEnabled(self._vision_client is not None)
        self.ai_fill_btn.setText("AI ile Doldur")
        if vres is None or not getattr(vres, "ok", False):
            err = getattr(vres, "error", "AI yanıtı alınamadı.")
            self.error_lbl.setText(f"AI Doldurma Hatası: {err}")
            self.error_lbl.setVisible(True)
            return

        if vres.marking_code and not self.marking_edit.text().strip():
            self.marking_edit.setText(vres.marking_code)
        if vres.part_number:
            self.part_edit.setText(vres.part_number)
        if vres.category:
            self.category_combo.setEditText(vres.category)
        if vres.package:
            self.package_combo.setEditText(vres.package)
        if vres.equivalents:
            self.equiv_edit.setText(vres.equivalents)
        if isinstance(vres.specs, dict) and vres.specs:
            self.specs_edit.setText(format_specs_text(vres.specs))
        if vres.pinout_text:
            self.pinout_edit.setText(vres.pinout_text)
        self._origin_source = "AI_VISION"

    # ------------------------------------------------------------------
    # Save & Accessors
    # ------------------------------------------------------------------
    def _on_save(self) -> None:
        code = self.marking_edit.text().strip()
        part = self.part_edit.text().strip()
        if not code or not part:
            self.error_lbl.setText("Marking Kodu ve Parça No alanları zorunludur.")
            self.error_lbl.setVisible(True)
            return

        src = "AI_LEARNED" if self._origin_source == "AI_VISION" else "USER"
        self._saved_entry = {
            "marking_code": code,
            "part_number": part,
            "category": self.category_combo.currentText().strip() or "SMD Component",
            "package": self.package_combo.currentText().strip() or "Unknown",
            "pinout_text": self.pinout_edit.text().strip(),
            "specs": self._merged_specs_dict(),
            "equivalents": self.equiv_edit.text().strip(),
            "datasheet_url": self.datasheet_edit.text().strip(),
            "source": src,
        }
        self.accept()

    def result_entry(self) -> dict[str, Any]:
        return dict(self._saved_entry)

    def should_sync_elektro(self) -> bool:
        return bool(self._elektro_client is not None and self.elektro_sync_chk.isChecked())

    def elektro_shelf(self) -> str:
        return self.elektro_shelf_edit.text().strip()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._ai_worker is not None and self._ai_worker.isRunning():
            self._ai_worker.wait(1000)
        super().closeEvent(event)
