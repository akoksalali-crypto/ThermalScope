"""Integration tests for the ThermalScope <-> Elektro live inventory bridge."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import base64
import json
import threading
import urllib.parse

from PySide6.QtWidgets import QApplication

from core.config_manager import ComponentLensConfig
from services.elektro_client import (
    ELEKTRO_PAIR_PREFIX,
    ELEKTRO_TOKEN_HEADER,
    ElektroClient,
    parse_elektro_pairing_code,
)
from ui.component_lens_panel import ComponentLensPanel
from ui.component_lens_settings_dialog import ComponentLensSettingsDialog
from ui.elektro_quick_add_dialog import ElektroQuickAddDialog


def _get_app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_elektro_client_live_search_adjust_quick_add_and_offline():
    inventory: dict[str, dict] = {
        "J3Y": {
            "ID": 1,
            "BARKOD": "J3Y",
            "STOK_ADI": "S8050 NPN Transistör",
            "STOK_KODU": "S8050",
            "MIKTAR": 12.0,
            "BIRIM": "ADET",
            "KILIF_TIPI": "SOT-23",
            "RAF_KONUM": "B-14",
            "TL_SATIS": 3.5,
            "MINIMUM_STOK": "2",
            "DATASHEET_URL": "",
        },
        "BC817": {
            "ID": 2,
            "BARKOD": "BC817",
            "STOK_ADI": "BC817-25 NPN Muadil",
            "STOK_KODU": "BC817",
            "MIKTAR": 5.0,
            "BIRIM": "ADET",
            "KILIF_TIPI": "SOT-23",
            "RAF_KONUM": "B-15",
            "TL_SATIS": 4.0,
            "MINIMUM_STOK": "2",
            "DATASHEET_URL": "",
        },
    }

    class _FakeElektroHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # noqa: A002
            return

        def _json(self, code: int, payload: dict):
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/api/status":
                self._json(
                    200,
                    {
                        "status": "online",
                        "deviceName": "Elektro Windows PC",
                        "productCount": len(inventory),
                        "totalStock": sum(x["MIKTAR"] for x in inventory.values()),
                    },
                )
            elif parsed.path == "/api/stock/search":
                q = (urllib.parse.parse_qs(parsed.query).get("q") or [""])[0].strip().lower()
                hits = [
                    v
                    for v in inventory.values()
                    if q in v["STOK_ADI"].lower()
                    or q in v["STOK_KODU"].lower()
                    or q in v["BARKOD"].lower()
                ]
                self._json(200, {"items": hits})
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            if self.path == "/api/stock/adjust":
                bc = str(body.get("barcode") or "")
                delta = float(body.get("delta") or 0.0)
                if bc not in inventory:
                    self._json(404, {"success": False, "error": "Ürün bulunamadı"})
                    return
                inventory[bc]["MIKTAR"] = inventory[bc]["MIKTAR"] + delta
                self._json(
                    200,
                    {
                        "success": True,
                        "newQuantity": inventory[bc]["MIKTAR"],
                        "item": inventory[bc],
                    },
                )
            elif self.path == "/api/stock/quick_add":
                bc = str(body.get("BARKOD") or "").strip()
                inventory[bc] = dict(body)
                self._json(200, {"success": True, "item": inventory[bc]})
            else:
                self._json(404, {"error": "not found"})

    srv = HTTPServer(("127.0.0.1", 0), _FakeElektroHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        client = ElektroClient(base_url=f"http://127.0.0.1:{port}", timeout_sec=2.5)
        st = client.test_status()
        assert st["ok"] is True
        assert st["product_count"] == 2

        search = client.search_component(
            part_number="S8050",
            marking_code="J3Y",
            equivalents="BC817, 2SC1815",
        )
        assert search["online"] is True
        assert len(search["exact"]) == 1
        assert search["exact"][0].raf_konum == "B-14"
        assert len(search["equivalents"]) == 1
        assert search["equivalents"][0].barkod == "BC817"

        adj = client.adjust_stock("J3Y", -1.0, note="ThermalScope Tamir")
        assert adj["ok"] is True
        assert adj["new_quantity"] == 11.0

        qa = client.quick_add_stock(
            barkod="AMS1117-3.3",
            stok_adi="AMS1117-3.3 LDO",
            stok_kodu="AMS1117-3.3",
            kilif_tipi="SOT-223",
            raf_konum="C-02",
            miktar=10.0,
        )
        assert qa["ok"] is True
        assert "AMS1117-3.3" in inventory
    finally:
        srv.shutdown()
        srv.server_close()

    # After server stops, ElektroClient degrades gracefully without throwing
    offline = client.search_component(part_number="S8050", marking_code="J3Y")
    assert offline["online"] is False
    assert offline["exact"] == []


def test_elektro_quick_add_dialog_and_panel_display(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    _get_app()

    dlg = ElektroQuickAddDialog(
        initial_data={
            "marking_code": "A7",
            "part_number": "BAV99",
            "package": "SOT-23",
            "category": "Dual Switching Diode",
        }
    )
    dlg.raf_edit.setText("D-08")
    dlg.miktar_spin.setValue(25)
    dlg._on_save()
    payload = dlg.result_payload()
    assert payload["BARKOD"] if "BARKOD" in payload else payload["barkod"] == "A7"
    assert payload["raf_konum"] == "D-08"
    assert payload["miktar"] == 25.0
    dlg.close()

    panel = ComponentLensPanel()
    c = ElektroClient(base_url="http://127.0.0.1:1", timeout_sec=0.8)
    panel.display_elektro_result(c.search_component("S8050"))
    assert panel.elektro_dec_btn.isEnabled() is False
    assert "çevrimdışı" in panel.inventory_status_lbl.text().lower()
    panel.close()


def test_elektro_client_old_build_404_distinguished_from_offline(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    _get_app()

    class _OldElektroHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # noqa: A002
            return

        def do_GET(self):  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/api/status":
                raw = json.dumps(
                    {
                        "status": "online",
                        "deviceName": "Elektro Windows PC",
                        "productCount": 359,
                        "totalStock": 20428.0,
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            else:
                raw = b"Route not found"
                self.send_response(404)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

    srv = HTTPServer(("127.0.0.1", 0), _OldElektroHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        client = ElektroClient(base_url=f"http://127.0.0.1:{port}", timeout_sec=2.0)
        st = client.test_status()
        assert st["ok"] is True
        assert st["product_count"] == 359

        search = client.search_component(part_number="S8050", marking_code="J3Y")
        assert search["online"] is True
        assert search["ok"] is False
        assert search["route_missing"] is True
        assert "eski derleme" in search["error"].lower()

        panel = ComponentLensPanel()
        panel.display_elektro_result(search)
        lbl_text = panel.inventory_status_lbl.text().lower()
        assert "eski derleme" in lbl_text
        assert "çevrimdışı" not in lbl_text
        assert "stokta yok" not in lbl_text
        panel.close()
    finally:
        srv.shutdown()
        srv.server_close()


def test_elektro_pairing_code_parsing_and_token_auth(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    _get_app()

    secret = "elektro_test_secret_token_123456"
    raw_json = json.dumps({"url": "http://192.168.1.42:8765/", "token": secret}).encode("utf-8")
    pair_code = ELEKTRO_PAIR_PREFIX + base64.urlsafe_b64encode(raw_json).decode("ascii").rstrip("=")

    parsed = parse_elektro_pairing_code(pair_code)
    assert parsed == ("http://192.168.1.42:8765", secret)
    assert parse_elektro_pairing_code("http://127.0.0.1:8765") is None
    assert parse_elektro_pairing_code("elektro-pair:invalid!!!") is None

    inventory = {
        "J3Y": {
            "ID": 1,
            "BARKOD": "J3Y",
            "STOK_ADI": "S8050 NPN",
            "STOK_KODU": "S8050",
            "MIKTAR": 7.0,
            "BIRIM": "ADET",
            "KILIF_TIPI": "SOT-23",
            "RAF_KONUM": "A-01",
        }
    }

    class _AuthElektroHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # noqa: A002
            return

        def _json(self, code: int, payload: dict):
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _authorized(self) -> bool:
            tok = (self.headers.get(ELEKTRO_TOKEN_HEADER) or "").strip()
            return tok == secret

        def do_GET(self):  # noqa: N802
            parsed_url = urllib.parse.urlparse(self.path)
            if parsed_url.path == "/api/status":
                self._json(
                    200,
                    {
                        "status": "online",
                        "deviceName": "Elektro Korumalı PC",
                        "productCount": len(inventory),
                        "totalStock": 7.0,
                        "authRequired": True,
                    },
                )
                return
            if not self._authorized():
                self._json(401, {"success": False, "error": "Yetkisiz erişim"})
                return
            if parsed_url.path == "/api/stock/search":
                q = (urllib.parse.parse_qs(parsed_url.query).get("q") or [""])[0].strip().lower()
                hits = [v for v in inventory.values() if not q or q in v["STOK_ADI"].lower() or q in v["BARKOD"].lower()]
                self._json(200, {"items": hits})
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            if not self._authorized():
                self._json(401, {"success": False, "error": "Yetkisiz erişim"})
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            if self.path == "/api/stock/adjust":
                bc = str(body.get("barcode") or "")
                delta = float(body.get("delta") or 0.0)
                inventory[bc]["MIKTAR"] += delta
                self._json(200, {"success": True, "newQuantity": inventory[bc]["MIKTAR"], "item": inventory[bc]})
            else:
                self._json(404, {"error": "not found"})

    srv = HTTPServer(("127.0.0.1", 0), _AuthElektroHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        url = f"http://127.0.0.1:{port}"
        no_tok = ElektroClient(base_url=url, timeout_sec=2.0)
        st_missing = no_tok.test_status()
        assert st_missing["ok"] is False
        assert st_missing["auth_required"] is True
        assert "anahtarı girilmemiş" in st_missing["message"].lower()

        bad_tok = ElektroClient(base_url=url, timeout_sec=2.0, access_token="wrong-token")
        assert bad_tok.test_status()["ok"] is False
        assert "401" in bad_tok.search_component("S8050")["error"]
        assert "401" in bad_tok.adjust_stock("J3Y", -1.0)["error"]

        good_tok = ElektroClient(base_url=url, timeout_sec=2.0, access_token=secret)
        st_ok = good_tok.test_status()
        assert st_ok["ok"] is True
        assert st_ok["auth_required"] is True
        srch = good_tok.search_component("S8050", "J3Y")
        assert srch["ok"] is True and len(srch["exact"]) == 1
        adj = good_tok.adjust_stock("J3Y", -1.0)
        assert adj["ok"] is True and adj["new_quantity"] == 6.0
    finally:
        srv.shutdown()
        srv.server_close()

    # Settings dialog automatically splits pasted elektro-pair:... into URL + token
    dlg = ComponentLensSettingsDialog(ComponentLensConfig())
    try:
        dlg.inv_url_edit.setText(pair_code)
        assert dlg.inv_url_edit.text() == "http://192.168.1.42:8765"
        assert dlg.inv_token_edit.text() == secret
        dlg._on_save()
        saved = dlg.updated_config()
        assert saved.inventory_endpoint_url == "http://192.168.1.42:8765"
        assert saved.inventory_api_token == secret
    finally:
        dlg.close()
