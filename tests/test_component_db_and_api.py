"""Integration tests for ComponentDatabase, ComponentLensService, and LocalComponentApiServer."""

from __future__ import annotations

import base64
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import threading
import time
import urllib.request

import cv2
import numpy as np

from services.component_db import ComponentDatabase
from services.component_lens_service import ComponentLensService
from services.local_api_server import LocalComponentApiServer
from services.vision_client import VisionClient


def test_component_db_seed_lookup_fuzzy_and_self_learning(tmp_path: Path):
    db_file = tmp_path / "components.db"
    db = ComponentDatabase(db_path=db_file)
    stats = db.initialize_and_seed()
    assert stats["smd_markings"] >= 60
    assert stats["eia96_codes"] == 96 * 12

    # Required prompt test codes
    j3y = db.lookup_marking("J3Y")
    assert j3y and j3y[0]["part_number"] == "S8050"

    ams = db.lookup_marking("AMS1117-3.3")
    assert ams and ams[0]["package"] == "SOT-223"

    ch340 = db.lookup_marking("CH340G")
    assert ch340 and ch340[0]["part_number"] == "CH340G"

    # A7 ambiguity across SOT-23 and SOD-323
    a7_all = db.lookup_marking("A7")
    pkgs = {m["package"] for m in a7_all}
    assert "SOT-23" in pkgs and "SOD-323" in pkgs

    a7_sod = db.lookup_marking("A7", package="SOD-323")
    assert a7_sod[0]["package"] == "SOD-323"

    # EIA-96 lookup
    eia = db.lookup_eia96("01C")
    assert eia is not None and abs(eia["value_ohm"] - 10_000.0) < 1e-6

    # Self-learning upsert
    row_id = db.upsert_marking(
        marking_code="X9Z",
        part_number="TEST_LDO_3V3",
        category="LDO",
        package="SOT-23-5",
        pinout_text="1:VIN, 2:GND, 3:EN, 5:VOUT",
        specs={"vout_v": 3.3, "tj_max_c": 125},
        source="AI_LEARNED",
    )
    assert row_id > 0
    learned = db.lookup_marking("X9Z")
    assert learned and learned[0]["part_number"] == "TEST_LDO_3V3"


def test_component_lens_service_and_local_rest_api(tmp_path: Path):
    db = ComponentDatabase(db_path=tmp_path / "comp.db")
    svc = ComponentLensService(db=db, vision_client=VisionClient(proxy_url=""))

    # Manual lookup + thermal overheat evaluation + scan card persistence
    roi = np.full((120, 180, 3), 40, dtype=np.uint8)
    cv2.putText(roi, "J3Y", (30, 75), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (220, 220, 220), 2)

    res = svc.analyze_roi(
        roi,
        manual_code="J3Y",
        measured_temp_c=135.0,  # near Tj_max=150 -> CRITICAL_OVERHEAT
    )
    assert res.detected_code == "J3Y"
    assert res.matches and res.matches[0]["part_number"] == "S8050"
    assert res.thermal_status == "CRITICAL_OVERHEAT"

    img_p, json_p, hist_id = svc.save_scan_card(res, roi, output_dir=tmp_path / "scans")
    assert img_p.exists() and json_p.exists() and hist_id > 0

    received_events: list[dict] = []
    api = LocalComponentApiServer(
        service=svc,
        host="127.0.0.1",
        port=0,
        on_external_event=received_events.append,
    )
    assert api.start()
    try:
        base = api.base_url()
        api.publish_event("component_scanned", res.to_dict())

        with urllib.request.urlopen(f"{base}/api/v1/health", timeout=3.0) as r:
            health = json.loads(r.read().decode("utf-8"))
            assert health["status"] == "ok"
            assert health["db_stats"]["smd_markings"] >= 60

        with urllib.request.urlopen(f"{base}/api/v1/component/lookup?code=A7&package=SOT-23", timeout=3.0) as r:
            lookup = json.loads(r.read().decode("utf-8"))
            assert lookup["matches"][0]["package"] == "SOT-23"

        with urllib.request.urlopen(f"{base}/api/v1/component/last", timeout=3.0) as r:
            last = json.loads(r.read().decode("utf-8"))
            assert last["source"] == "live"
            assert last["component"]["detected_code"] == "J3Y"

        with urllib.request.urlopen(f"{base}/api/v1/component/history?limit=5", timeout=3.0) as r:
            hist = json.loads(r.read().decode("utf-8"))
            assert hist["count"] >= 1

        req = urllib.request.Request(
            f"{base}/api/v1/component/event",
            data=json.dumps({"event": "inventory_stock", "part_number": "S8050", "stock_qty": 42, "bin_location": "A-07"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=3.0) as r:
            post_res = json.loads(r.read().decode("utf-8"))
            assert post_res["ok"] is True
        assert received_events and received_events[0]["stock_qty"] == 42
    finally:
        api.stop()


def test_component_lens_end_to_end_local_ocr(tmp_path: Path):
    db = ComponentDatabase(db_path=tmp_path / "ocr.db")
    svc = ComponentLensService(db=db, vision_client=VisionClient(proxy_url=""))
    if not svc.ocr_available:
        return

    img_j3y = np.full((120, 220, 3), 25, dtype=np.uint8)
    cv2.putText(img_j3y, "J3Y", (35, 82), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (235, 235, 235), 4)
    r1 = svc.analyze_roi(img_j3y)
    assert "J3Y" in r1.detected_code
    assert r1.matches and r1.matches[0]["part_number"] == "S8050"

    img_01c = np.full((120, 220, 3), 25, dtype=np.uint8)
    cv2.putText(img_01c, "01C", (35, 82), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (235, 235, 235), 4)
    r2 = svc.analyze_roi(img_01c)
    assert r2.passive_interpretations
    assert any("10 kΩ" in p["formatted_value"] for p in r2.passive_interpretations)


def test_vision_client_opencode_server_mock():
    state: dict[str, object] = {
        "created": 0,
        "deleted": 0,
        "auth_ok": False,
        "saw_image_part": False,
        "saw_model": None,
    }
    expected_auth = "Basic " + base64.b64encode(b"opencode:secret123").decode("ascii")

    class _FakeOpenCodeHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # noqa: A002
            return

        def _json(self, code: int, body: dict):
            raw = json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):  # noqa: N802
            if self.headers.get("Authorization") == expected_auth:
                state["auth_ok"] = True
            if self.path == "/global/health":
                self._json(200, {"healthy": True, "version": "1.2.0"})
            elif self.path == "/config/providers":
                self._json(200, {"providers": [{"id": "openai", "models": {"gpt-4o": {}}}]})
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            if self.path == "/session":
                state["created"] = int(state["created"]) + 1
                self._json(200, {"id": "ses_test_1"})
            elif self.path == "/session/ses_test_1/message":
                parts = body.get("parts") or []
                state["saw_model"] = body.get("model")
                state["saw_image_part"] = any(
                    isinstance(p, dict)
                    and p.get("type") == "file"
                    and str(p.get("url", "")).startswith("data:image/jpeg;base64,")
                    for p in parts
                )
                reply = {
                    "marking_code": "J3Y",
                    "part_number": "S8050",
                    "category": "NPN Transistor",
                    "package": "SOT-23",
                    "pinout_text": "1:Base, 2:Emitter, 3:Collector",
                    "specs": {"vceo_v": 25, "ic_max_a": 0.5},
                    "equivalents": "SS8050",
                    "notes": "OpenCode mock ok",
                    "confidence": 0.93,
                }
                self._json(
                    200,
                    {"parts": [{"type": "text", "text": json.dumps(reply)}]},
                )
            else:
                self._json(404, {"error": "not found"})

        def do_DELETE(self):  # noqa: N802
            if self.path == "/session/ses_test_1":
                state["deleted"] = int(state["deleted"]) + 1
                self._json(200, {"deleted": True})
            else:
                self._json(404, {"error": "not found"})

    srv = HTTPServer(("127.0.0.1", 0), _FakeOpenCodeHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        port = srv.server_address[1]
        client = VisionClient(
            backend="opencode",
            base_url=f"http://127.0.0.1:{port}",
            provider_id="openai",
            model="gpt-4o",
            username="opencode",
            api_key="secret123",
        )
        conn = client.test_connection()
        assert conn["ok"] is True
        assert state["auth_ok"] is True
        assert "openai/gpt-4o" in conn["models"]

        roi = np.full((80, 120, 3), 30, dtype=np.uint8)
        res = client.analyze_component_image(roi, context_hint="Test ROI")
        assert res.ok is True
        assert res.part_number == "S8050"
        assert res.package == "SOT-23"
        assert state["created"] == 1
        assert state["deleted"] == 1
        assert state["saw_image_part"] is True
        assert state["saw_model"] == {"providerID": "openai", "modelID": "gpt-4o"}
    finally:
        srv.shutdown()
        srv.server_close()


def test_vision_client_opencode_spa_html_fallback_to_api_prefix():
    class _SpaOpenCodeHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # noqa: A002
            return

        def _send(self, code: int, ctype: str, body: str):
            raw = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):  # noqa: N802
            if self.path == "/api/global/health":
                self._send(200, "application/json", json.dumps({"healthy": True, "version": "1.3.0"}))
            elif self.path == "/api/config/providers":
                self._send(200, "application/json", json.dumps({"providers": []}))
            else:
                self._send(200, "text/html", "<!doctype html><html><body>OpenCode SPA</body></html>")

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length > 0:
                self.rfile.read(length)
            if self.path == "/api/session":
                self._send(200, "application/json", json.dumps({"id": "ses_api_1"}))
            elif self.path == "/api/session/ses_api_1/message":
                reply = {
                    "marking_code": "A7",
                    "part_number": "BAV99",
                    "category": "Dual Switching Diode",
                    "package": "SOT-23",
                    "pinout_text": "1:Anode1, 2:Cathode2, 3:Common",
                    "specs": {"vrrm_v": 70},
                    "equivalents": "BAV99W",
                    "notes": "via /api prefix",
                    "confidence": 0.9,
                }
                self._send(200, "application/json", json.dumps({"parts": [{"type": "text", "text": json.dumps(reply)}]}))
            else:
                self._send(200, "text/html", "<!doctype html><html></html>")

        def do_DELETE(self):  # noqa: N802
            if self.path == "/api/session/ses_api_1":
                self._send(200, "application/json", json.dumps({"deleted": True}))
            else:
                self._send(404, "application/json", "{}")

    srv = HTTPServer(("127.0.0.1", 0), _SpaOpenCodeHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        port = srv.server_address[1]
        client = VisionClient(backend="opencode", base_url=f"http://127.0.0.1:{port}")
        conn = client.test_connection()
        assert conn["ok"] is True
        assert "1.3.0" in conn["message"]

        roi = np.full((60, 100, 3), 20, dtype=np.uint8)
        res = client.analyze_component_image(roi)
        assert res.ok is True
        assert res.part_number == "BAV99"
    finally:
        srv.shutdown()
        srv.server_close()


def test_vision_client_opencode_httpapi_generate_and_model_list():
    state = {"generate_called": False, "deleted": False, "file_uri_ok": False}

    class _HttpApiHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # noqa: A002
            return

        def _send(self, code: int, ctype: str, body: str):
            raw = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):  # noqa: N802
            if self.path == "/api/model":
                self._send(
                    200,
                    "application/json",
                    json.dumps(
                        {
                            "data": [
                                {"id": "big-pickle", "providerID": "opencode", "capabilities": {"input": ["text"]}},
                                {"id": "deepseek-v4.1-flash-free", "providerID": "opencode", "capabilities": {"input": ["text", "image"]}},
                            ]
                        }
                    ),
                )
            elif self.path in ("/global/health", "/api/global/health"):
                self._send(404, "application/json", json.dumps({"error": "not found"}))
            else:
                self._send(200, "text/html", "<!doctype html><html></html>")

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            if self.path == "/api/session":
                self._send(200, "application/json", json.dumps({"data": {"id": "ses_httpapi_1"}}))
            elif self.path == "/api/session/ses_httpapi_1/message":
                self._send(405, "application/json", json.dumps({"error": "Method Not Allowed"}))
            elif self.path == "/api/session/ses_httpapi_1/generate":
                state["generate_called"] = True
                files = body.get("files") or []
                state["file_uri_ok"] = bool(
                    files and str(files[0].get("uri", "")).startswith("data:image/jpeg;base64,")
                )
                reply = {
                    "marking_code": "J3Y",
                    "part_number": "S8050",
                    "category": "NPN Transistor",
                    "package": "SOT-23",
                    "pinout_text": "1:Base, 2:Emitter, 3:Collector",
                    "specs": {"vceo_v": 25},
                    "equivalents": "SS8050",
                    "notes": "via generate",
                    "confidence": 0.95,
                }
                self._send(200, "application/json", json.dumps({"data": {"text": json.dumps(reply)}}))
            else:
                self._send(404, "application/json", "{}")

        def do_DELETE(self):  # noqa: N802
            if self.path == "/api/session/ses_httpapi_1":
                state["deleted"] = True
                self._send(200, "application/json", json.dumps({"data": True}))
            else:
                self._send(404, "application/json", "{}")

    srv = HTTPServer(("127.0.0.1", 0), _HttpApiHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        port = srv.server_address[1]
        client = VisionClient(
            backend="opencode",
            base_url=f"http://127.0.0.1:{port}",
            provider_id="opencode",
            model="deepseek-v4.1-flash-free",
        )
        conn = client.test_connection()
        assert conn["ok"] is True
        assert "HTTP 404" not in conn["message"]
        # Vision-capable model should be sorted before text-only model
        assert conn["models"][0] == "opencode/deepseek-v4.1-flash-free"

        roi = np.full((60, 100, 3), 20, dtype=np.uint8)
        res = client.analyze_component_image(roi)
        assert res.ok is True
        assert res.part_number == "S8050"
        assert state["generate_called"] is True
        assert state["file_uri_ok"] is True
        assert state["deleted"] is True
    finally:
        srv.shutdown()
        srv.server_close()


def test_vision_verified_code_with_image_text_only_and_fallback(tmp_path: Path):
    calls: list[dict] = []
    mode = {"fail_with_image": False}

    class _VerifiedCodeHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _send(self, code: int, body: str):
            raw = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            if self.path == "/api/session":
                self._send(200, json.dumps({"data": {"id": "ses_vc_1"}}))
            elif self.path == "/api/session/ses_vc_1/generate":
                has_files = "files" in body and len(body.get("files") or []) > 0
                calls.append({"prompt": body.get("prompt", ""), "has_files": has_files})
                if mode["fail_with_image"] and has_files:
                    self._send(400, json.dumps({"error": "model does not support images"}))
                    return
                if "TPS5430" in body.get("prompt", ""):
                    reply = {
                        "marking_code": "TPS5430",
                        "part_number": "TPS5430DDA",
                        "category": "Step-Down Buck Converter",
                        "package": "SO-8",
                        "pinout_text": "1:BOOT, 2:NC, 3:NC, 4:VSENSE, 5:ENA, 6:GND, 7:VIN, 8:PH",
                        "specs": {"vin_max_v": 36, "iout_a": 3.0},
                        "equivalents": "TPS54331",
                        "notes": "text lookup",
                        "confidence": 0.91,
                    }
                else:
                    reply = {
                        "marking_code": "",
                        "part_number": "SY8089AAAC",
                        "category": "Synchronous Buck Regulator",
                        "package": "SOT-23-5",
                        "pinout_text": "1:EN, 2:GND, 3:LX, 4:IN, 5:FB",
                        "specs": {"vin_max_v": 5.5, "iout_a": 2.0},
                        "equivalents": "SY8088",
                        "notes": "verified code used",
                        "confidence": 0.93,
                    }
                self._send(200, json.dumps({"data": {"text": json.dumps(reply)}}))
            else:
                self._send(404, "{}")

        def do_DELETE(self):
            self._send(200, json.dumps({"data": True}))

    srv = HTTPServer(("127.0.0.1", 0), _VerifiedCodeHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        port = srv.server_address[1]
        db = ComponentDatabase(db_path=tmp_path / "vc.db")
        db.initialize_and_seed()
        client = VisionClient(
            backend="opencode",
            base_url=f"http://127.0.0.1:{port}",
            provider_id="opencode",
            model="deepseek-v4.1-flash-free",
        )
        svc = ComponentLensService(db=db, vision_client=client)

        # 1) ROI image + verified_code="SY8089"
        roi = np.full((60, 100, 3), 24, dtype=np.uint8)
        res1 = svc.analyze_with_ai_vision(roi, verified_code="SY8089")
        assert res1.error == ""
        assert res1.detected_code == "SY8089"
        assert res1.matches and res1.matches[0]["part_number"] == "SY8089AAAC"
        assert calls[-1]["has_files"] is True
        assert "SY8089" in calls[-1]["prompt"]

        # 2) Pure text AI lookup (roi_bgr=None, verified_code="TPS5430")
        res2 = svc.analyze_with_ai_vision(None, verified_code="TPS5430")
        assert res2.error == ""
        assert res2.detected_code == "TPS5430"
        assert res2.matches and res2.matches[0]["part_number"] == "TPS5430DDA"
        assert calls[-1]["has_files"] is False
        assert "TPS5430" in calls[-1]["prompt"]

        # 3) Image call rejected (HTTP 400) -> automatic text-only retry succeeds
        mode["fail_with_image"] = True
        calls.clear()
        res3 = svc.analyze_with_ai_vision(roi, verified_code="TPS5430")
        assert res3.error == ""
        assert res3.matches and res3.matches[0]["part_number"] == "TPS5430DDA"
        assert len(calls) == 2
        assert calls[0]["has_files"] is True
        assert calls[1]["has_files"] is False
    finally:
        srv.shutdown()
        srv.server_close()


def test_vision_client_fresh_opencode_405_falls_back_to_api_prefix():
    class _Method405Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _send(self, code: int, body: str):
            raw = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            if length:
                self.rfile.read(length)
            if self.path == "/session":
                self._send(405, "")
            elif self.path == "/api/session":
                self._send(200, json.dumps({"data": {"id": "ses_405"}}))
            elif self.path == "/api/session/ses_405/generate":
                reply = {
                    "marking_code": "J3Y",
                    "part_number": "S8050",
                    "category": "NPN Transistor",
                    "package": "SOT-23",
                    "pinout_text": "1:Base, 2:Emitter, 3:Collector",
                    "specs": {"vceo_v": 25},
                    "equivalents": "SS8050",
                    "notes": "fallback from 405",
                    "confidence": 0.94,
                }
                self._send(200, json.dumps({"data": {"text": json.dumps(reply)}}))
            else:
                self._send(404, "{}")

        def do_DELETE(self):
            if self.path == "/api/session/ses_405":
                self.send_response(204)
                self.end_headers()
            else:
                self._send(404, "{}")

    srv = HTTPServer(("127.0.0.1", 0), _Method405Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        port = srv.server_address[1]
        client = VisionClient(
            backend="opencode",
            base_url=f"http://127.0.0.1:{port}",
            provider_id="opencode",
            model="deepseek-v4.1-flash-free",
        )
        # Do NOT call test_connection() first — must recover from 405 on /session
        roi = np.full((60, 100, 3), 20, dtype=np.uint8)
        res = client.analyze_component_image(roi)
        assert res.ok is True
        assert res.part_number == "S8050"
        assert client._prefer_api_prefix is True
    finally:
        srv.shutdown()
        srv.server_close()


def test_vision_client_gemini_openai_compat_urls_and_parsing():
    gem = VisionClient(
        backend="openai_compat",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        model="gemini-2.5-flash-lite",
        api_key="test-key",
    )
    assert (
        gem._openai_chat_url()
        == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    )
    assert (
        gem._openai_models_url()
        == "https://generativelanguage.googleapis.com/v1beta/openai/models"
    )

    state: dict[str, object] = {"mode": "list_parts", "last_payload": None, "paths": []}

    class _FakeOpenAICompatHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _send(self, code: int, body: dict):
            raw = json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            state["paths"].append(("GET", self.path))
            self._send(
                200,
                {
                    "data": [
                        {"id": "models/gemini-2.5-flash-lite"},
                        {"id": "models/gemini-2.5-flash"},
                    ]
                },
            )

        def do_POST(self):
            state["paths"].append(("POST", self.path))
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            state["last_payload"] = body
            if state["mode"] == "empty_length":
                self._send(
                    200,
                    {
                        "choices": [
                            {
                                "finish_reason": "length",
                                "message": {"role": "assistant", "content": None},
                            }
                        ]
                    },
                )
            else:
                reply = {
                    "marking_code": "J3Y",
                    "part_number": "S8050",
                    "category": "NPN Transistor",
                    "package": "SOT-23",
                    "pinout_text": "1:Base, 2:Emitter, 3:Collector",
                    "specs": {"vceo_v": 25},
                    "equivalents": "SS8050",
                    "notes": "list parts ok",
                    "confidence": 0.92,
                }
                self._send(
                    200,
                    {
                        "choices": [
                            {
                                "finish_reason": "stop",
                                "message": {
                                    "role": "assistant",
                                    "content": [
                                        {"type": "text", "text": json.dumps(reply)}
                                    ],
                                },
                            }
                        ]
                    },
                )

    srv = HTTPServer(("127.0.0.1", 0), _FakeOpenAICompatHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        port = srv.server_address[1]
        client = VisionClient(
            backend="openai_compat",
            base_url=f"http://127.0.0.1:{port}/v1beta/openai",
            model="gemini-3.5-flash-lite",
            api_key="test-key",
        )
        assert client._openai_chat_url().endswith("/v1beta/openai/chat/completions")
        assert client._openai_models_url().endswith("/v1beta/openai/models")

        roi = np.full((60, 100, 3), 25, dtype=np.uint8)
        res_ok = client.analyze_component_image(roi)
        assert res_ok.ok is True
        assert res_ok.part_number == "S8050"
        assert state["last_payload"]["max_tokens"] >= 2048
        assert ("POST", "/v1beta/openai/chat/completions") in state["paths"]

        state["mode"] = "empty_length"
        res_empty = client.analyze_component_image(roi)
        assert res_empty.ok is False
        assert "finish_reason=length" in res_empty.error
    finally:
        srv.shutdown()
        srv.server_close()


def test_vision_client_gemini_reasoning_effort_timeout_and_400_fallback():
    assert VisionClient._gemini_reasoning_effort("gemini-2.5-flash-lite") == "none"
    assert VisionClient._gemini_reasoning_effort("gemini-3.5-flash-lite") == "low"

    state = {"slow": False, "attempts": []}

    class _GeminiCompatHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):  # noqa: A002
            return

        def _send(self, code: int, body: dict):
            raw = json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            state["attempts"].append(body)
            if state["slow"]:
                time.sleep(0.8)
                try:
                    self._send(200, {"choices": []})
                except Exception:
                    pass
                return
            if "reasoning_effort" in body or "response_format" in body:
                self._send(400, {"error": {"message": "unsupported fields"}})
                return
            reply = {
                "marking_code": "A7",
                "part_number": "BAV99",
                "category": "Dual Diode",
                "package": "SOT-23",
                "pinout_text": "1:A1, 2:K2, 3:Common",
                "specs": {"vrrm_v": 70},
                "equivalents": "BAV99W",
                "notes": "fallback ok",
                "confidence": 0.9,
            }
            self._send(
                200,
                {
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {"role": "assistant", "content": json.dumps(reply)},
                        }
                    ]
                },
            )

    srv = HTTPServer(("127.0.0.1", 0), _GeminiCompatHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        port = srv.server_address[1]
        client = VisionClient(
            backend="openai_compat",
            base_url=f"http://127.0.0.1:{port}/generativelanguage.googleapis.com/v1beta/openai",
            model="gemini-3.5-flash-lite",
            api_key="test-key",
        )
        res_fallback = client._analyze_via_openai_compat(None, "Identify A7")
        assert res_fallback.ok is True
        assert res_fallback.part_number == "BAV99"
        assert len(state["attempts"]) == 2
        assert state["attempts"][0].get("reasoning_effort") == "low"
        assert state["attempts"][0].get("response_format") == {"type": "json_object"}
        assert "reasoning_effort" not in state["attempts"][1]
        assert "response_format" not in state["attempts"][1]

        state["slow"] = True
        client.timeout_sec = 0.3
        res_timeout = client._analyze_via_openai_compat(None, "Identify slow")
        assert res_timeout.ok is False
        assert "zaman aşımına uğradı" in res_timeout.error
    finally:
        srv.shutdown()
        srv.server_close()
