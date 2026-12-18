"""Unit tests for SMD passive decoders, OCR fuzzy matcher, ResistorColorReader, and package estimation."""

from __future__ import annotations

import cv2
import numpy as np

from services.component_decoders import (
    ResistorColorReader,
    decode_passive_code,
    decode_smd_capacitor,
    decode_smd_inductor,
    decode_smd_resistor,
    estimate_smd_package_from_roi,
    generate_ocr_fuzzy_variants,
)


def test_smd_resistor_decoding_all_schemes():
    # Jumper
    r0 = decode_smd_resistor("000")
    assert r0 is not None and r0.numeric_value == 0.0 and "Jumper" in r0.formatted_value

    # R/K/M notation
    r4r7 = decode_smd_resistor("4R7")
    assert r4r7 is not None and abs(r4r7.numeric_value - 4.7) < 1e-6 and "4.7 Ω" in r4r7.formatted_value

    r010 = decode_smd_resistor("R010")
    assert r010 is not None and abs(r010.numeric_value - 0.01) < 1e-6

    r4k7 = decode_smd_resistor("4K7")
    assert r4k7 is not None and abs(r4k7.numeric_value - 4700.0) < 1e-6

    # 3-digit & 4-digit
    r103 = decode_smd_resistor("103")
    assert r103 is not None and abs(r103.numeric_value - 10_000.0) < 1e-6 and "10 kΩ" in r103.formatted_value

    r1002 = decode_smd_resistor("1002")
    assert r1002 is not None and abs(r1002.numeric_value - 10_000.0) < 1e-6 and "±1%" in r1002.formatted_value

    # EIA-96
    eia = decode_smd_resistor("01C")
    assert eia is not None and eia.scheme == "EIA-96" and abs(eia.numeric_value - 10_000.0) < 1e-6
    eia2 = decode_smd_resistor("68X")
    assert eia2 is not None and abs(eia2.numeric_value - 49.9) < 1e-6


def test_smd_capacitor_and_inductor_decoding():
    c104 = decode_smd_capacitor("104")
    assert c104 is not None and "100 nF" in c104.formatted_value

    ctant = decode_smd_capacitor("106A")
    assert ctant is not None and "10 µF" in ctant.formatted_value and "10V" in ctant.formatted_value

    celec = decode_smd_capacitor("100u/16V")
    assert celec is not None and "100 µF" in celec.formatted_value and "16V" in celec.formatted_value

    l4r7 = decode_smd_inductor("4R7")
    assert l4r7 is not None and "4.7 µH" in l4r7.formatted_value

    passives = decode_passive_code("104")
    assert any(p.component_type == "Capacitor" for p in passives)
    assert any(p.component_type == "Resistor" for p in passives)


def test_ocr_fuzzy_variants():
    variants = generate_ocr_fuzzy_variants("J3Y")
    assert isinstance(variants, list)

    v_o = generate_ocr_fuzzy_variants("5O50")
    assert "5050" in v_o or "S050" in v_o

    v_l = generate_ocr_fuzzy_variants("AMS1117")
    assert any("AMS" in v for v in v_l)


def test_resistor_color_band_reader_synthetic_4_and_5_band():
    reader = ResistorColorReader()

    # Pure decode_bands test (4-band: brown, black, red, gold -> 1kOhm ±5%)
    d4 = reader.decode_bands(["brown", "black", "red", "gold"])
    assert d4 is not None
    assert abs(d4.resistance_ohm - 1000.0) < 1e-6
    assert d4.tolerance_pct == 5.0

    # Reverse orientation auto-flip
    d4_rev = reader.decode_bands(["gold", "red", "black", "brown"])
    assert d4_rev is not None
    assert abs(d4_rev.resistance_ohm - 1000.0) < 1e-6

    # Synthetic 4-band image: tan body + yellow(4), violet(7), red(x100), gold(±5%) -> 4.7 kΩ
    img = np.full((120, 320, 3), (140, 185, 215), dtype=np.uint8)  # BGR tan body
    # Draw crisp vertical bands inside central area (x=40..280)
    band_specs = [
        (65, 85, (20, 225, 235)),   # yellow BGR
        (115, 135, (150, 50, 130)),  # violet BGR
        (165, 185, (25, 30, 210)),   # red BGR
        (225, 245, (45, 165, 195)),  # gold BGR
    ]
    for x0, x1, bgr in band_specs:
        img[20:100, x0:x1] = bgr

    res = reader.read_roi(img)
    assert res is not None
    assert abs(res.resistance_ohm - 4700.0) < 1e-3
    assert res.tolerance_pct == 5.0


def test_estimate_smd_package_from_roi():
    # Create synthetic dark SOT-23 body (~2.9mm x 1.6mm) at 100 px/mm -> 290 x 160 px
    img = np.full((300, 440, 3), (65, 110, 55), dtype=np.uint8)  # green PCB background
    cv2.rectangle(img, (75, 70), (365, 230), (20, 20, 22), -1)  # 290x160 dark IC/SOT body
    est = estimate_smd_package_from_roi(img, px_per_mm=100.0)
    assert est is not None
    assert 2.6 <= est.length_mm <= 3.2
    assert 1.3 <= est.width_mm <= 1.9
    assert "SOT-23" in est.best_package or "SOT-23" in est.candidates


def test_package_catalog_spec_templates_roles_and_datasheet_parser():
    from services.package_catalog import (
        classify_pin_role,
        format_pin_map_to_text,
        get_pinout_templates,
        parse_datasheet_pinout_text,
        resolve_package_spec,
    )

    sot = resolve_package_spec("SOT-23")
    assert sot.layout == "SOT23_3" and sot.pin_count == 3

    qfn = resolve_package_spec("QFN-40")
    assert qfn.layout == "QUAD_FLAT" and qfn.pin_count == 40 and qfn.has_tab is True

    tssop = resolve_package_spec("TSSOP-24")
    assert tssop.layout == "DUAL_ROW" and tssop.pin_count == 24

    to220 = resolve_package_spec("TO-220")
    assert to220.layout == "INLINE" and to220.has_tab is True

    assert classify_pin_role("VIN") == "POWER"
    assert classify_pin_role("PGND") == "GND"
    assert classify_pin_role("SW") == "OUTPUT"
    assert classify_pin_role("EN") == "SIGNAL"
    assert classify_pin_role("NC") == "NC"

    tpls = get_pinout_templates("LDO Voltage Regulator", "SOT-223")
    assert tpls and "1117" in tpls[0][0]

    parsed = parse_datasheet_pinout_text("1  VIN  Input Power\nPin 2 - GND\n3,4  SW  Switch\nEPAD: GND")
    assert parsed == {"1": "VIN", "2": "GND", "3": "SW", "4": "SW", "EPAD": "GND"}

    formatted = format_pin_map_to_text(parsed, resolve_package_spec("DFN-6"))
    assert formatted == "1:VIN, 2:GND, 3:SW, 4:SW, EPAD:GND"
