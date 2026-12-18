"""Integration tests for the ThermalScope <-> Elektro live inventory bridge."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import threading
import urllib.parse

from PySide6.QtWidgets import QApplication

from services.elektro_client import ElektroClient
from ui.component_lens_panel import ComponentLensPanel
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
