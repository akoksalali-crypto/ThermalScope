"""SMD/THT package geometry catalog, pinout templates, and datasheet pinout parser.

Zero Qt/PySide6 dependencies so both backend services and UI widgets can share it.
"""

from __future__ import annotations

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class PackageSpec:
    """Physical pin layout descriptor for an electronic component package."""

    name: str
    group: str
    layout: str  # TWO_PIN | SOT23_3 | INLINE | TAB_4 | DUAL_ROW | QUAD_FLAT
    pin_count: int
    has_tab: bool = False
    tab_label: str = "TAB"


STANDARD_CATEGORIES: tuple[str, ...] = (
    # Transistors & MOSFETs
    "NPN Transistor",
    "PNP Transistor",
    "N-Channel MOSFET",
    "P-Channel MOSFET",
    "Dual MOSFET",
    "IGBT",
    # Diodes & Protection
    "Schottky Diode",
    "Switching Diode",
    "Dual Switching Diode",
    "Rectifier Diode",
    "Zener Diode",
    "TVS / ESD Diode",
    "Bridge Rectifier",
    # Power & Regulators
    "LDO Voltage Regulator",
    "Linear Voltage Regulator",
    "Buck DC-DC Converter",
    "Boost DC-DC Converter",
    "Battery Charger IC",
    "PMIC / Power Switch",
    # Analog / Digital / Interface
    "Op-Amp / Comparator",
    "Optocoupler",
    "EEPROM / SPI Flash",
    "MCU / SoC",
    "USB / UART Bridge",
    "Motor Driver",
    "Logic Gate / Shift Register",
    # Passives & Sensors
    "SMD Resistor",
    "SMD Capacitor",
    "Inductor / Ferrite",
    "Crystal / Oscillator",
    "Sensor",
    "SMD Component",
)


STANDARD_PACKAGES: tuple[PackageSpec, ...] = (
    # 2-pin SMD & axial
    PackageSpec("0402", "2-Pin Passif / Diyot", "TWO_PIN", 2),
    PackageSpec("0603", "2-Pin Passif / Diyot", "TWO_PIN", 2),
    PackageSpec("0805", "2-Pin Passif / Diyot", "TWO_PIN", 2),
    PackageSpec("1206", "2-Pin Passif / Diyot", "TWO_PIN", 2),
    PackageSpec("SOD-323", "2-Pin Passif / Diyot", "TWO_PIN", 2),
    PackageSpec("SOD-123", "2-Pin Passif / Diyot", "TWO_PIN", 2),
    PackageSpec("SMA", "2-Pin Passif / Diyot", "TWO_PIN", 2),
    PackageSpec("SMB", "2-Pin Passif / Diyot", "TWO_PIN", 2),
    PackageSpec("SMC", "2-Pin Passif / Diyot", "TWO_PIN", 2),
    PackageSpec("DO-35", "2-Pin Passif / Diyot", "TWO_PIN", 2),
    PackageSpec("DO-41", "2-Pin Passif / Diyot", "TWO_PIN", 2),
    # 3-pin SOT
    PackageSpec("SOT-23", "3-Pin SOT", "SOT23_3", 3),
    PackageSpec("SOT-323", "3-Pin SOT", "SOT23_3", 3),
    PackageSpec("SOT-523", "3-Pin SOT", "SOT23_3", 3),
    # Multi-pin SOT-23
    PackageSpec("SOT-23-5", "Çok Pinli SOT", "DUAL_ROW", 5),
    PackageSpec("SOT-23-6", "Çok Pinli SOT", "DUAL_ROW", 6),
    PackageSpec("SOT-23-8", "Çok Pinli SOT", "DUAL_ROW", 8),
    # Tabbed power packages
    PackageSpec("SOT-89", "Tablı Güç Kılıfı", "TAB_4", 3, has_tab=True, tab_label="TAB"),
    PackageSpec("SOT-223", "Tablı Güç Kılıfı", "TAB_4", 3, has_tab=True, tab_label="TAB"),
    PackageSpec("TO-252", "Tablı Güç Kılıfı", "TAB_4", 3, has_tab=True, tab_label="TAB"),
    PackageSpec("TO-263", "Tablı Güç Kılıfı", "TAB_4", 3, has_tab=True, tab_label="TAB"),
    # Inline / Through-hole power
    PackageSpec("TO-92", "Sıralı (Inline / TO)", "INLINE", 3),
    PackageSpec("TO-126", "Sıralı (Inline / TO)", "INLINE", 3, has_tab=True, tab_label="TAB"),
    PackageSpec("TO-220", "Sıralı (Inline / TO)", "INLINE", 3, has_tab=True, tab_label="TAB"),
    PackageSpec("TO-220-5", "Sıralı (Inline / TO)", "INLINE", 5, has_tab=True, tab_label="TAB"),
    # Dual-row SMD / DIP
    PackageSpec("SOP-4", "Çift Sıra (SOIC / SOP)", "DUAL_ROW", 4),
    PackageSpec("SOP-8", "Çift Sıra (SOIC / SOP)", "DUAL_ROW", 8),
    PackageSpec("SOIC-8", "Çift Sıra (SOIC / SOP)", "DUAL_ROW", 8),
    PackageSpec("SOIC-14", "Çift Sıra (SOIC / SOP)", "DUAL_ROW", 14),
    PackageSpec("SOIC-16", "Çift Sıra (SOIC / SOP)", "DUAL_ROW", 16),
    PackageSpec("MSOP-8", "Çift Sıra (SOIC / SOP)", "DUAL_ROW", 8),
    PackageSpec("MSOP-10", "Çift Sıra (SOIC / SOP)", "DUAL_ROW", 10),
    PackageSpec("TSSOP-8", "Çift Sıra (SOIC / SOP)", "DUAL_ROW", 8),
    PackageSpec("TSSOP-14", "Çift Sıra (SOIC / SOP)", "DUAL_ROW", 14),
    PackageSpec("TSSOP-16", "Çift Sıra (SOIC / SOP)", "DUAL_ROW", 16),
    PackageSpec("TSSOP-20", "Çift Sıra (SOIC / SOP)", "DUAL_ROW", 20),
    PackageSpec("SSOP-28", "Çift Sıra (SOIC / SOP)", "DUAL_ROW", 28),
    PackageSpec("DIP-4", "DIP Kılıf", "DUAL_ROW", 4),
    PackageSpec("DIP-6", "DIP Kılıf", "DUAL_ROW", 6),
    PackageSpec("DIP-8", "DIP Kılıf", "DUAL_ROW", 8),
    PackageSpec("DIP-14", "DIP Kılıf", "DUAL_ROW", 14),
    PackageSpec("DIP-16", "DIP Kılıf", "DUAL_ROW", 16),
    PackageSpec("DIP-28", "DIP Kılıf", "DUAL_ROW", 28),
    PackageSpec("DFN-6", "DFN / QFN / LQFP", "DUAL_ROW", 6, has_tab=True, tab_label="EPAD"),
    PackageSpec("DFN-8", "DFN / QFN / LQFP", "DUAL_ROW", 8, has_tab=True, tab_label="EPAD"),
    # Quad flat
    PackageSpec("QFN-16", "DFN / QFN / LQFP", "QUAD_FLAT", 16, has_tab=True, tab_label="EPAD"),
    PackageSpec("QFN-20", "DFN / QFN / LQFP", "QUAD_FLAT", 20, has_tab=True, tab_label="EPAD"),
    PackageSpec("QFN-24", "DFN / QFN / LQFP", "QUAD_FLAT", 24, has_tab=True, tab_label="EPAD"),
    PackageSpec("QFN-28", "DFN / QFN / LQFP", "QUAD_FLAT", 28, has_tab=True, tab_label="EPAD"),
    PackageSpec("QFN-32", "DFN / QFN / LQFP", "QUAD_FLAT", 32, has_tab=True, tab_label="EPAD"),
    PackageSpec("LQFP-32", "DFN / QFN / LQFP", "QUAD_FLAT", 32),
    PackageSpec("LQFP-48", "DFN / QFN / LQFP", "QUAD_FLAT", 48),
)

_PACKAGE_INDEX: dict[str, PackageSpec] = {
    re.sub(r"[^A-Z0-9]", "", spec.name.upper()): spec for spec in STANDARD_PACKAGES
}

COMMON_PIN_LABELS: tuple[str, ...] = (
    "GND",
    "VCC",
    "VDD",
    "VIN",
    "VOUT",
    "ADJ",
    "EN",
    "FB",
    "SW",
    "LX",
    "BOOT",
    "BST",
    "COMP",
    "SS",
    "PG",
    "Base",
    "Emitter",
    "Collector",
    "Gate",
    "Drain",
    "Source",
    "Anode",
    "Cathode",
    "Common",
    "IN+",
    "IN-",
    "OUT",
    "SDA",
    "SCL",
    "MOSI",
    "MISO",
    "SCK",
    "CS",
    "TX",
    "RX",
    "RST",
    "CLK",
    "NC",
    "TAB",
    "EPAD",
)

_PIN_NUM_RE = re.compile(r"(?:-|_|\b)(\d{1,3})$")


def resolve_package_spec(package_name: str, pin_hint: int = 0) -> PackageSpec:
    """Resolve package name (standard or custom) to its physical PackageSpec."""
    raw = str(package_name or "").strip()
    upper = raw.upper()
    norm = re.sub(r"[^A-Z0-9]", "", upper)

    if norm in _PACKAGE_INDEX:
        spec = _PACKAGE_INDEX[norm]
        if pin_hint > spec.pin_count and spec.layout in ("DUAL_ROW", "QUAD_FLAT", "INLINE"):
            return PackageSpec(
                name=raw or spec.name,
                group=spec.group,
                layout=spec.layout,
                pin_count=int(pin_hint),
                has_tab=spec.has_tab,
                tab_label=spec.tab_label,
            )
        return spec

    # Extract trailing pin count if any (e.g. TSSOP-24, QFN-40, SIP-4)
    extracted_pins = 0
    m = _PIN_NUM_RE.search(upper)
    if m and not any(k in upper for k in ("0402", "0603", "0805", "1206", "SOT-23", "SOT-89", "SOT-223", "SOT-323", "SOT-523", "TO-92", "TO-126", "TO-220", "TO-252", "TO-263", "DO-35", "DO-41", "SOD-123", "SOD-323")):
        extracted_pins = max(1, min(128, int(m.group(1))))

    eff_pins = extracted_pins or max(0, int(pin_hint))

    if any(k in upper for k in ("QFN", "LQFP", "TQFP", "QFP", "VQFN", "MLF")):
        is_qfn = "QFN" in upper or "MLF" in upper
        return PackageSpec(
            name=raw or "QFN-16",
            group="DFN / QFN / LQFP",
            layout="QUAD_FLAT",
            pin_count=max(8, eff_pins or 16),
            has_tab=is_qfn,
            tab_label="EPAD" if is_qfn else "TAB",
        )

    if any(k in upper for k in ("SOT-223", "SOT223", "SOT-89", "SOT89", "TO-252", "TO252", "TO-263", "TO263", "DPAK", "D2PAK")):
        return PackageSpec(
            name=raw or "SOT-223",
            group="Tablı Güç Kılıfı",
            layout="TAB_4",
            pin_count=3,
            has_tab=True,
            tab_label="TAB",
        )

    if any(k in upper for k in ("TO-220", "TO220", "TO-92", "TO92", "TO-126", "TO126", "SIP", "MULTIWATT")):
        has_tab = any(k in upper for k in ("TO-220", "TO220", "TO-126", "TO126", "MULTIWATT"))
        return PackageSpec(
            name=raw or "TO-220",
            group="Sıralı (Inline / TO)",
            layout="INLINE",
            pin_count=max(3, eff_pins or 3),
            has_tab=has_tab,
            tab_label="TAB",
        )

    if any(k in upper for k in ("SOD", "SMA", "SMB", "SMC", "DO-", "0402", "0603", "0805", "1206", "MELF")):
        return PackageSpec(
            name=raw or "SOD-123",
            group="2-Pin Passif / Diyot",
            layout="TWO_PIN",
            pin_count=2,
        )

    if any(k in upper for k in ("SOIC", "SOP", "DIP", "TSSOP", "MSOP", "SSOP", "DFN", "SMD-")):
        is_dfn = "DFN" in upper
        return PackageSpec(
            name=raw or "SOIC-8",
            group="Çift Sıra (SOIC / SOP)",
            layout="DUAL_ROW",
            pin_count=max(4, eff_pins or 8),
            has_tab=is_dfn,
            tab_label="EPAD" if is_dfn else "TAB",
        )

    if any(k in upper for k in ("SOT-23", "SOT23", "SOT-323", "SOT323", "SOT-523", "SOT523")):
        if eff_pins >= 5:
            return PackageSpec(raw, "Çok Pinli SOT", "DUAL_ROW", eff_pins)
        return PackageSpec(raw, "3-Pin SOT", "SOT23_3", 3)

    if eff_pins == 2:
        return PackageSpec(raw or "2-Pin", "Genel", "TWO_PIN", 2)
    if eff_pins == 3:
        return PackageSpec(raw or "SOT-23", "3-Pin SOT", "SOT23_3", 3)
    if eff_pins >= 16:
        return PackageSpec(raw or f"QFP-{eff_pins}", "Genel", "QUAD_FLAT", eff_pins)
    return PackageSpec(raw or "SOIC-8", "Çift Sıra (SOIC / SOP)", "DUAL_ROW", max(4, eff_pins or 8))


def classify_pin_role(label: str) -> str:
    """Classify a pin label into POWER, GND, OUTPUT, SIGNAL, NC, or DEFAULT."""
    up = str(label or "").strip().upper()
    if not up:
        return "DEFAULT"
    tokens = [t for t in re.split(r"[^A-Z0-9+-]+", up) if t]
    joined = " ".join(tokens)

    if up in ("NC", "N.C.", "N/C", "DNC", "UNUSED") or "NO CONNECT" in up:
        return "NC"
    if any(t in ("GND", "VSS", "AGND", "PGND", "DGND", "EPAD", "GND1", "GND2") for t in tokens) or "GROUND" in up:
        return "GND"
    if any(t in ("VCC", "VDD", "VIN", "VS", "VBAT", "VBUS", "AVDD", "DVDD", "PVDD", "IN", "V+") for t in tokens) or up.startswith(("VCC", "VDD", "VIN")):
        return "POWER"
    if any(
        t in ("OUT", "VOUT", "SW", "LX", "PH", "DRAIN", "D", "COLLECTOR", "C", "OUT1", "OUT2", "VO")
        for t in tokens
    ) or "DRAIN" in joined or "COLLECTOR" in joined:
        return "OUTPUT"
    if any(
        t in (
            "EN", "FB", "VSENSE", "ADJ", "BOOT", "BST", "COMP", "SS", "PG",
            "BASE", "B", "GATE", "G", "EMITTER", "E", "SOURCE", "S",
            "ANODE", "A", "CATHODE", "K", "SDA", "SCL", "MOSI", "MISO",
            "SCK", "CS", "TX", "RX", "RST", "CLK", "IN+", "IN-",
        )
        for t in tokens
    ):
        return "SIGNAL"
    return "DEFAULT"


_PINOUT_TEMPLATES: list[tuple[tuple[str, ...], tuple[str, ...], str, str]] = [
    # (category_keywords, package_keywords, title, pinout_text)
    (("NPN",), ("SOT-23", "SOT-323"), "NPN Transistör (SOT-23)", "1:Base, 2:Emitter, 3:Collector"),
    (("PNP",), ("SOT-23", "SOT-323"), "PNP Transistör (SOT-23)", "1:Base, 2:Emitter, 3:Collector"),
    (("NPN", "PNP"), ("TO-92", "TO-126", "TO-220"), "BJT Transistör (TO-92 / TO-220)", "1:Emitter, 2:Base, 3:Collector"),
    (("N-CHANNEL", "MOSFET"), ("SOT-23", "SOT-323"), "N-MOSFET (SOT-23)", "1:Gate, 2:Source, 3:Drain"),
    (("P-CHANNEL", "MOSFET"), ("SOT-23", "SOT-323"), "P-MOSFET (SOT-23)", "1:Gate, 2:Source, 3:Drain"),
    (("MOSFET", "IGBT"), ("TO-252", "TO-263", "TO-220", "SOT-223"), "Güç MOSFET (GDS + Tab)", "1:Gate, 2:Drain, 3:Source, 4:TAB (Drain)"),
    (("DUAL MOSFET",), ("SOIC-8", "SOP-8"), "Çift MOSFET (SOIC-8)", "1:S1, 2:G1, 3:S2, 4:G2, 5:D2, 6:D2, 7:D1, 8:D1"),
    (("SCHOTTKY", "ZENER", "SWITCHING", "RECTIFIER", "TVS", "DIODE"), ("SOD", "SMA", "SMB", "SMC", "DO-"), "2-Pin Diyot (Katot-Anot)", "1:Cathode, 2:Anode"),
    (("DUAL SWITCHING", "DIODE"), ("SOT-23", "SOT-323"), "Çift Seri Diyot (BAV99 / SOT-23)", "1:Anode1, 2:Cathode2, 3:Common"),
    (("LDO", "REGULATOR"), ("SOT-223", "SOT-89", "TO-252"), "AMS1117 / Sabit LDO (SOT-223)", "1:GND/ADJ, 2:VOUT, 3:VIN, 4:TAB (VOUT)"),
    (("LDO", "REGULATOR"), ("TO-220",), "78xx Lineer Regülatör (TO-220)", "1:VIN, 2:GND, 3:VOUT, 4:TAB (GND)"),
    (("LDO", "REGULATOR"), ("SOT-23-5",), "5-Pin LDO Regülatör (SOT-23-5)", "1:VIN, 2:GND, 3:EN, 4:NC/BP, 5:VOUT"),
    (("BUCK", "BOOST", "DC-DC"), ("SOT-23-5",), "5-Pin Buck Konvertör (SOT-23-5)", "1:EN, 2:GND, 3:SW, 4:VIN, 5:FB"),
    (("BUCK", "BOOST", "DC-DC"), ("SOT-23-6",), "6-Pin Buck Konvertör (SOT-23-6)", "1:BST, 2:GND, 3:FB, 4:EN, 5:VIN, 6:SW"),
    (("BUCK", "BOOST", "DC-DC"), ("SOIC-8", "SOP-8"), "8-Pin Buck Konvertör (SOIC-8)", "1:BOOT, 2:VIN, 3:SW, 4:GND, 5:FB, 6:COMP, 7:EN, 8:SS"),
    (("OPTOCOUPLER",), ("SOP-4", "DIP-4"), "4-Pin Optokuplör (PC817 / EL817)", "1:Anode, 2:Cathode, 3:Emitter, 4:Collector"),
    (("OP-AMP", "COMPARATOR"), ("SOIC-8", "DIP-8"), "Çift Op-Amp (LM358 / SOIC-8)", "1:OUT1, 2:IN1-, 3:IN1+, 4:GND, 5:IN2+, 6:IN2-, 7:OUT2, 8:VCC"),
    (("EEPROM", "FLASH"), ("SOIC-8", "SOP-8", "DIP-8"), "SPI NOR Flash (25Qxx / SOIC-8)", "1:CS, 2:DO/MISO, 3:WP, 4:GND, 5:DI/MOSI, 6:CLK, 7:HOLD, 8:VCC"),
    (("EEPROM",), ("SOIC-8", "SOP-8", "DIP-8"), "I2C EEPROM (24Cxx / SOIC-8)", "1:A0, 2:A1, 3:A2, 4:GND, 5:SDA, 6:SCL, 7:WP, 8:VCC"),
]


def get_pinout_templates(category: str = "", package: str = "") -> list[tuple[str, str]]:
    """Return pinout templates sorted by relevance to category and package."""
    cat_u = str(category or "").upper()
    pkg_u = str(package or "").upper()

    scored: list[tuple[int, str, str]] = []
    for cat_kws, pkg_kws, title, pinout in _PINOUT_TEMPLATES:
        score = 0
        if any(k in cat_u for k in cat_kws):
            score += 4
        if any(k in pkg_u for k in pkg_kws):
            score += 3
        scored.append((score, title, pinout))

    scored.sort(key=lambda item: (-item[0], item[1]))
    return [(title, pinout) for _, title, pinout in scored]


def _normalize_pin_token(tok: str) -> str:
    up = str(tok or "").strip().upper()
    if up in ("TAB", "HEATSINK", "FLANGE"):
        return "TAB"
    if up in ("EPAD", "EP", "EXP", "PAD", "THERMAL", "THERMAL PAD"):
        return "EPAD"
    m = re.match(r"^(?:PIN\s*)?(\d{1,3})$", up)
    if m:
        return m.group(1)
    return ""


def parse_datasheet_pinout_text(raw_text: str) -> dict[str, str]:
    """Parse inline or multi-line datasheet pinout tables into {pin_key: label}."""
    raw = str(raw_text or "").strip()
    if not raw:
        return {}

    pin_map: dict[str, str] = {}
    lines = [ln.strip() for ln in re.split(r"[\r\n]+", raw) if ln.strip()]

    # Single-line comma/semicolon format: "1:Base, 2:Emitter, 3:Collector"
    if len(lines) == 1 and (":" in lines[0] or "," in lines[0] or ";" in lines[0]):
        chunks = [c.strip() for c in re.split(r"[,;]+", lines[0]) if c.strip()]
        seq = 1
        for chunk in chunks:
            if ":" in chunk:
                k_raw, v_raw = chunk.split(":", 1)
                key = _normalize_pin_token(k_raw) or str(seq)
                val = v_raw.strip()
                if val:
                    pin_map[key] = val
                seq += 1
            else:
                m = re.match(r"^(?:PIN\s*)?(\d{1,3})\s*[-=:\s]\s*(.+)$", chunk, re.IGNORECASE)
                if m:
                    pin_map[m.group(1)] = m.group(2).strip()
                else:
                    pin_map[str(seq)] = chunk
                seq += 1
        return pin_map

    # Multi-line datasheet table:
    # e.g. "1  VIN  Input supply voltage" | "Pin 2 - GND" | "3, 4: SW (Switch)" | "EPAD: GND"
    for line in lines:
        # Check TAB / EPAD lines
        m_tab = re.match(
            r"^(TAB|EPAD|EP|THERMAL\s*PAD|EXPOSED\s*PAD)\s*[-:=\t\s]+\s*(.+)$",
            line,
            re.IGNORECASE,
        )
        if m_tab:
            t_key = "EPAD" if "EP" in m_tab.group(1).upper() or "EXPOSED" in m_tab.group(1).upper() or "THERMAL" in m_tab.group(1).upper() else "TAB"
            lbl = m_tab.group(2).strip().split("  ")[0].strip()
            if lbl:
                pin_map[t_key] = lbl
            continue

        # Multi-pin e.g. "3,4  SW  Switch" or "1-3  GND"
        m_multi = re.match(r"^(?:PIN\s*)?(\d+(?:\s*,\s*\d+)+)\s*[-:=\t\s]+\s*(.+)$", line, re.IGNORECASE)
        if m_multi:
            nums = [n.strip() for n in m_multi.group(1).split(",") if n.strip()]
            lbl = re.split(r"\s{2,}|\t", m_multi.group(2).strip())[0].strip()
            for n in nums:
                pin_map[n] = lbl
            continue

        # Single pin e.g. "1  VIN  Power Input" or "Pin 2: GND"
        m_single = re.match(r"^(?:PIN\s*)?(\d{1,3})\s*[-:=\t\s]+\s*(.+)$", line, re.IGNORECASE)
        if m_single:
            pnum = m_single.group(1).strip()
            rest = m_single.group(2).strip()
            lbl = re.split(r"\s{2,}|\t", rest)[0].strip()
            if lbl:
                pin_map[pnum] = lbl

    return pin_map


def format_pin_map_to_text(pin_map: dict[str, str], spec: PackageSpec) -> str:
    """Serialize pin_map into canonical '1:Label, 2:Label, ...' text in package order."""
    ordered_keys: list[str] = [str(i) for i in range(1, max(1, spec.pin_count) + 1)]
    if spec.has_tab:
        tab_key = "4" if spec.layout == "TAB_4" and "4" in pin_map and spec.tab_label not in pin_map else spec.tab_label
        if tab_key not in ordered_keys:
            ordered_keys.append(tab_key)

    parts: list[str] = []
    seen: set[str] = set()
    for k in ordered_keys:
        val = str(pin_map.get(k, "")).strip()
        if val:
            parts.append(f"{k}:{val}")
            seen.add(k)

    for k, v in pin_map.items():
        if k not in seen and str(v).strip():
            parts.append(f"{k}:{str(v).strip()}")
    return ", ".join(parts)
