"""Decoupled local REST API and SSE event server for external inventory integration."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import queue
import threading
from typing import Any, Callable, Optional
import urllib.error
import urllib.parse
import urllib.request

from services.component_decoders import decode_passive_code, generate_ocr_fuzzy_variants
from services.component_lens_service import ComponentLensService


class _ComponentHttpServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], handler_cls: type[BaseHTTPRequestHandler], owner: "LocalComponentApiServer"):
        self.owner = owner
        super().__init__(server_address, handler_cls)


class _RequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Suppress stdout noise inside GUI/kiosk runtime
        return

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()
        self.wfile.write(raw)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        owner: LocalComponentApiServer = self.server.owner  # type: ignore[attr-defined]
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/v1/health":
            self._send_json(
                200,
                {
                    "status": "ok",
                    "service": "ThermalScope ComponentLens API",
                    "host": owner.host,
                    "port": owner.bound_port,
                    "ocr_available": owner.service.ocr_available,
                    "db_stats": owner.service.db.stats(),
                },
            )
            return

        if path == "/api/v1/component/lookup":
            code = (qs.get("code") or [""])[0].strip()
            package = (qs.get("package") or [""])[0].strip() or None
            if not code:
                self._send_json(400, {"error": "Missing 'code' query parameter."})
                return
            fuzzy = generate_ocr_fuzzy_variants(code, max_variants=24)
            matches = owner.service.db.lookup_marking(code, package=package, fuzzy_variants=fuzzy, limit=12)
            passives = [p.to_dict() for p in decode_passive_code(code)]
            eia96 = owner.service.db.lookup_eia96(code)
            self._send_json(
                200,
                {
                    "code": code,
                    "package_filter": package,
                    "matches": matches,
                    "passive_interpretations": passives,
                    "eia96": eia96,
                },
            )
            return

        if path == "/api/v1/component/last":
            last_mem = owner.get_last_event_payload()
            if last_mem is not None:
                self._send_json(200, {"source": "live", "component": last_mem})
                return
            last_db = owner.service.db.get_last_scan()
            self._send_json(200, {"source": "history", "component": last_db})
            return

        if path == "/api/v1/component/history":
            try:
                limit = int((qs.get("limit") or ["20"])[0])
            except ValueError:
                limit = 20
            items = owner.service.db.list_scan_history(limit=limit)
            self._send_json(200, {"count": len(items), "items": items})
            return

        if path == "/api/v1/events":
            self._handle_sse(owner)
            return

        self._send_json(404, {"error": f"Unknown endpoint: {path}"})

    def _handle_sse(self, owner: "LocalComponentApiServer") -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

        q = owner.register_sse_client()
        try:
            hello = json.dumps({"event": "connected", "port": owner.bound_port})
            self.wfile.write(f"event: connected\ndata: {hello}\n\n".encode("utf-8"))
            self.wfile.flush()

            while not owner.is_stopped:
                try:
                    msg = q.get(timeout=1.0)
                except queue.Empty:
                    try:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
                    except OSError:
                        break
                    continue
                if msg is None:
                    break
                ev_type = msg.get("event", "message")
                data_str = json.dumps(msg, ensure_ascii=False)
                self.wfile.write(f"event: {ev_type}\ndata: {data_str}\n\n".encode("utf-8"))
                self.wfile.flush()
        except OSError:
            pass
        finally:
            owner.unregister_sse_client(q)

    def do_POST(self) -> None:  # noqa: N802
        owner: LocalComponentApiServer = self.server.owner  # type: ignore[attr-defined]
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        if path != "/api/v1/component/event":
            self._send_json(404, {"error": f"Unknown endpoint: {path}"})
            return

        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        raw_body = self.rfile.read(max(0, min(length, 1_048_576)))
        try:
            payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        except json.JSONDecodeError as exc:
            self._send_json(400, {"error": f"Invalid JSON: {exc}"})
            return
        if not isinstance(payload, dict):
            self._send_json(400, {"error": "JSON payload must be an object."})
            return

        ev_name = str(payload.get("event", "external_event")).strip() or "external_event"
        owner.notify_external_event(payload)
        owner.publish_event(ev_name, payload)
        self._send_json(200, {"ok": True, "event": ev_name})


class LocalComponentApiServer:
    """Zero-dependency local HTTP + SSE bridge for Electronic Inventory integration."""

    def __init__(
        self,
        service: ComponentLensService,
        host: str = "127.0.0.1",
        port: int = 8766,
        on_external_event: Optional[Callable[[dict[str, Any]], None]] = None,
    ) -> None:
        self.service = service
        self.host = str(host or "127.0.0.1")
        self.port = int(port)
        self.bound_port: int = 0
        self._on_external_event = on_external_event
        self._server: Optional[_ComponentHttpServer] = None
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._sse_clients: list[queue.Queue[Optional[dict[str, Any]]]] = []
        self._last_payload: Optional[dict[str, Any]] = None

    @property
    def is_stopped(self) -> bool:
        return self._stop_event.is_set()

    @property
    def is_running(self) -> bool:
        return self._server is not None and not self._stop_event.is_set()

    def base_url(self) -> str:
        p = self.bound_port or self.port
        return f"http://{self.host}:{p}"

    def start(self) -> bool:
        with self._lock:
            if self._server is not None:
                return True
            self._stop_event.clear()
            try:
                srv = _ComponentHttpServer((self.host, self.port), _RequestHandler, self)
            except OSError:
                return False
            self._server = srv
            self.bound_port = int(srv.server_address[1])
            self._thread = threading.Thread(
                target=srv.serve_forever,
                name="ComponentLensApiServer",
                daemon=True,
            )
            self._thread.start()
            return True

    def stop(self) -> None:
        with self._lock:
            self._stop_event.set()
            srv = self._server
            self._server = None
            clients = list(self._sse_clients)
            self._sse_clients.clear()
        for q in clients:
            try:
                q.put_nowait(None)
            except queue.Full:
                pass
        if srv is not None:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None

    def register_sse_client(self) -> queue.Queue[Optional[dict[str, Any]]]:
        q: queue.Queue[Optional[dict[str, Any]]] = queue.Queue(maxsize=64)
        with self._lock:
            self._sse_clients.append(q)
        return q

    def unregister_sse_client(self, q: queue.Queue[Optional[dict[str, Any]]]) -> None:
        with self._lock:
            if q in self._sse_clients:
                self._sse_clients.remove(q)

    def get_last_event_payload(self) -> Optional[dict[str, Any]]:
        with self._lock:
            return dict(self._last_payload) if self._last_payload is not None else None

    def publish_event(self, event_type: str, payload: dict[str, Any]) -> None:
        envelope = {"event": str(event_type), "data": payload}
        with self._lock:
            if event_type == "component_scanned":
                self._last_payload = dict(payload)
            clients = list(self._sse_clients)
        for q in clients:
            try:
                q.put_nowait(envelope)
            except queue.Full:
                pass

    def notify_external_event(self, payload: dict[str, Any]) -> None:
        if self._on_external_event is not None:
            try:
                self._on_external_event(payload)
            except Exception:
                pass


def query_inventory_endpoint(
    endpoint_url: str,
    code: str,
    part_number: str = "",
    package: str = "",
    timeout_sec: float = 3.0,
) -> dict[str, Any]:
    """Optional outbound HTTP bridge to query an external Electronic Inventory service."""
    url = str(endpoint_url or "").strip()
    if not url:
        return {"ok": False, "error": "Harici envanter endpoint URL tanımlı değil."}
    params = urllib.parse.urlencode(
        {"code": code, "part_number": part_number, "package": package}
    )
    sep = "&" if "?" in url else "?"
    full_url = f"{url}{sep}{params}"
    req = urllib.request.Request(full_url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw) if raw else {}
            return {"ok": True, "data": data}
    except urllib.error.URLError as exc:
        return {"ok": False, "error": f"Envanter sunucusuna ulaşılamadı: {exc.reason}"}
    except Exception as exc:
        return {"ok": False, "error": f"Envanter sorgu hatası: {exc}"}
