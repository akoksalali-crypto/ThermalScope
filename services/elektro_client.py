"""Pure-stdlib HTTP client bridging ThermalScope ComponentLens with Elektro WifiSyncServer."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import base64
import json
import re
from typing import Any, Optional
import urllib.error
import urllib.parse
import urllib.request


ELEKTRO_PAIR_PREFIX = "elektro-pair:"
ELEKTRO_TOKEN_HEADER = "x-elektro-token"


def parse_elektro_pairing_code(raw: str) -> Optional[tuple[str, str]]:
    """Decode an `elektro-pair:...` payload into `(url, token)`, or return None."""
    trimmed = str(raw or "").strip()
    if not trimmed.startswith(ELEKTRO_PAIR_PREFIX):
        return None
    encoded = trimmed[len(ELEKTRO_PAIR_PREFIX) :].strip()
    if not encoded:
        return None
    try:
        padded = encoded + "=" * (-len(encoded) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        obj = json.loads(decoded)
        if not isinstance(obj, dict):
            return None
        url = str(obj.get("url") or "").strip().rstrip("/")
        token = str(obj.get("token") or "").strip()
        if not url or not token:
            return None
        return url, token
    except Exception:
        return None


def _safe_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        return float(str(val).replace(",", "."))
    except (TypeError, ValueError):
        return default


@dataclass
class ElektroStockItem:
    barkod: str
    stok_adi: str
    stok_kodu: str = ""
    miktar: float = 0.0
    birim: str = "ADET"
    raf_konum: str = ""
    kilif_tipi: str = ""
    tl_satis: float = 0.0
    minimum_stok: float = 1.0
    datasheet_url: str = ""
    is_equivalent: bool = False
    equivalent_code: str = ""

    @classmethod
    def from_elektro_map(
        cls,
        m: dict[str, Any],
        is_equivalent: bool = False,
        equivalent_code: str = "",
    ) -> "ElektroStockItem":
        return cls(
            barkod=str(m.get("BARKOD") or "").strip(),
            stok_adi=str(m.get("STOK_ADI") or "").strip(),
            stok_kodu=str(m.get("STOK_KODU") or m.get("STOK_KOD") or "").strip(),
            miktar=_safe_float(m.get("MIKTAR"), 0.0),
            birim=str(m.get("BIRIM") or "ADET").strip() or "ADET",
            raf_konum=str(m.get("RAF_KONUM") or m.get("LOT") or "").strip(),
            kilif_tipi=str(m.get("KILIF_TIPI") or m.get("TART") or "").strip(),
            tl_satis=_safe_float(m.get("TL_SATIS") or m.get("SATIS"), 0.0),
            minimum_stok=_safe_float(m.get("MINIMUM_STOK") or m.get("MINIMUM"), 1.0),
            datasheet_url=str(m.get("DATASHEET_URL") or m.get("DataSheet_Path") or "").strip(),
            is_equivalent=bool(is_equivalent),
            equivalent_code=str(equivalent_code or "").strip(),
        )

    def format_combo_label(self) -> str:
        qty_str = f"{self.miktar:g} {self.birim}"
        raf_str = f" | Raf: {self.raf_konum}" if self.raf_konum else ""
        if self.is_equivalent and self.equivalent_code:
            return f"[MUADİL {self.equivalent_code} | {qty_str}{raf_str}] {self.stok_adi}"
        return f"[{qty_str}{raf_str}] {self.stok_adi}"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _extract_search_tokens(part_number: str, marking_code: str = "") -> list[str]:
    terms: list[str] = []
    seen: set[str] = set()

    def _push(val: str) -> None:
        clean = str(val or "").strip()
        if len(clean) >= 2 and clean.upper() not in seen:
            seen.add(clean.upper())
            terms.append(clean)

    _push(part_number)
    # Strip trailing parenthetical marking e.g. "S8050 (J3Y)" -> "S8050"
    base_part = re.sub(r"\s*\([^)]*\)", "", str(part_number or "")).strip()
    _push(base_part)
    if "/" in base_part:
        for sub in base_part.split("/"):
            _push(sub)
    _push(marking_code)
    return terms


class ElektroClient:
    """Thread-safe REST client targeting Elektro's built-in Shelf HTTP server."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8765",
        timeout_sec: float = 2.5,
        access_token: str = "",
    ) -> None:
        self.base_url = str(base_url or "").strip().rstrip("/")
        self.timeout_sec = max(0.8, float(timeout_sec or 2.5))
        self.access_token = str(access_token or "").strip()

    def _request_json(
        self,
        method: str,
        path: str,
        payload: Optional[dict[str, Any]] = None,
        timeout: Optional[float] = None,
    ) -> dict[str, Any]:
        if not self.base_url:
            raise ValueError("Elektro sunucu adresi tanımlı değil.")
        url = f"{self.base_url}{path}"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        headers: dict[str, str] = {}
        if payload is not None:
            headers["Content-Type"] = "application/json; charset=utf-8"
        if self.access_token:
            headers[ELEKTRO_TOKEN_HEADER] = self.access_token
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=timeout or self.timeout_sec) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}

    def test_status(self) -> dict[str, Any]:
        """Check GET /api/status and verify token auth if Elektro requires pairing."""
        if not self.base_url:
            return {"ok": False, "message": "Elektro sunucu URL boş."}
        try:
            data = self._request_json("GET", "/api/status", timeout=min(3.0, self.timeout_sec))
            dev = str(data.get("deviceName") or "Elektro")
            cnt = int(data.get("productCount") or 0)
            tot = _safe_float(data.get("totalStock"), 0.0)
            auth_required = bool(data.get("authRequired"))
            if auth_required:
                if not self.access_token:
                    return {
                        "ok": False,
                        "auth_required": True,
                        "message": f"{dev} bulundu ({cnt} ürün), ancak eşleştirme anahtarı girilmemiş.",
                        "device_name": dev,
                        "product_count": cnt,
                        "total_stock": tot,
                    }
                try:
                    self._request_json(
                        "GET",
                        "/api/stock/search?q=",
                        timeout=min(3.0, self.timeout_sec),
                    )
                except urllib.error.HTTPError as exc:
                    if exc.code == 401:
                        return {
                            "ok": False,
                            "auth_required": True,
                            "message": f"{dev} eşleştirme anahtarı geçersiz (HTTP 401).",
                            "device_name": dev,
                            "product_count": cnt,
                            "total_stock": tot,
                        }
                    if exc.code != 404:
                        raise
            return {
                "ok": True,
                "auth_required": auth_required,
                "message": f"{dev} bağlı ({cnt} ürün, {tot:g} toplam stok)",
                "device_name": dev,
                "product_count": cnt,
                "total_stock": tot,
            }
        except urllib.error.URLError as exc:
            return {"ok": False, "message": f"Elektro kapalı/erişilemiyor ({self.base_url}): {exc.reason}"}
        except Exception as exc:
            return {"ok": False, "message": f"Elektro durum hatası: {exc}"}

    def _search_query(self, q: str) -> list[dict[str, Any]]:
        qs = urllib.parse.urlencode({"q": q})
        data = self._request_json("GET", f"/api/stock/search?{qs}")
        items = data.get("items") or []
        return [it for it in items if isinstance(it, dict)]

    def search_component(
        self,
        part_number: str,
        marking_code: str = "",
        equivalents: str = "",
    ) -> dict[str, Any]:
        """Query Elektro live inventory for primary component and its equivalents."""
        if not self.base_url:
            return {"ok": False, "online": False, "exact": [], "equivalents": [], "error": "URL boş"}

        primary_terms = _extract_search_tokens(part_number, marking_code)
        if not primary_terms and not equivalents:
            return {"ok": True, "online": True, "exact": [], "equivalents": [], "error": ""}

        exact_items: list[ElektroStockItem] = []
        seen_barcodes: set[str] = set()

        try:
            for term in primary_terms[:3]:
                for raw_item in self._search_query(term):
                    item = ElektroStockItem.from_elektro_map(raw_item, is_equivalent=False)
                    key = item.barkod or item.stok_adi
                    if key and key not in seen_barcodes:
                        seen_barcodes.add(key)
                        exact_items.append(item)
                if len(exact_items) >= 8:
                    break

            equiv_items: list[ElektroStockItem] = []
            eq_tokens = [e.strip() for e in str(equivalents or "").split(",") if len(e.strip()) >= 2]
            for eq in eq_tokens[:4]:
                eq_clean = re.sub(r"\s*\([^)]*\)", "", eq).strip()
                if not eq_clean:
                    continue
                for raw_item in self._search_query(eq_clean):
                    item = ElektroStockItem.from_elektro_map(
                        raw_item, is_equivalent=True, equivalent_code=eq_clean
                    )
                    key = item.barkod or item.stok_adi
                    if key and key not in seen_barcodes:
                        seen_barcodes.add(key)
                        equiv_items.append(item)

            return {
                "ok": True,
                "online": True,
                "exact": exact_items[:12],
                "equivalents": equiv_items[:12],
                "error": "",
            }
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace").strip()[:160]
            if exc.code == 401:
                return {
                    "ok": False,
                    "online": True,
                    "route_missing": False,
                    "exact": [],
                    "equivalents": [],
                    "error": "Elektro eşleştirme anahtarı eksik veya geçersiz (HTTP 401).",
                }
            if exc.code == 404:
                return {
                    "ok": False,
                    "online": True,
                    "route_missing": True,
                    "exact": [],
                    "equivalents": [],
                    "error": "Elektro bağlı ama eski derleme (/api/stock/search yok) — Elektro'yu yeniden derleyip başlatın.",
                }
            return {
                "ok": False,
                "online": True,
                "route_missing": False,
                "exact": [],
                "equivalents": [],
                "error": f"Elektro HTTP {exc.code}: {body}",
            }
        except urllib.error.URLError as exc:
            return {
                "ok": False,
                "online": False,
                "exact": [],
                "equivalents": [],
                "error": f"Elektro kapalı/erişilemiyor ({exc.reason})",
            }
        except Exception as exc:
            return {
                "ok": False,
                "online": False,
                "exact": [],
                "equivalents": [],
                "error": f"Elektro arama hatası: {exc}",
            }

    @staticmethod
    def _format_http_error(exc: urllib.error.HTTPError, route: str) -> str:
        body = exc.read().decode("utf-8", errors="replace").strip()[:200]
        if exc.code == 401:
            return "Elektro eşleştirme anahtarı eksik veya geçersiz (HTTP 401)."
        if exc.code == 404 and "route not found" in body.lower():
            return f"Elektro bağlı ama eski derleme ({route} yok) — Elektro'yu yeniden derleyip başlatın."
        return f"Elektro HTTP {exc.code}: {body}"

    def adjust_stock(
        self,
        barcode: str,
        delta: float,
        note: str = "ThermalScope Tamir",
    ) -> dict[str, Any]:
        """Atomically increment or decrement stock via Elektro POST /api/stock/adjust."""
        try:
            data = self._request_json(
                "POST",
                "/api/stock/adjust",
                payload={"barcode": str(barcode).strip(), "delta": float(delta), "note": note},
            )
            if not data.get("success"):
                return {"ok": False, "error": str(data.get("error") or "Stok güncellenemedi")}
            item_map = data.get("item")
            item = ElektroStockItem.from_elektro_map(item_map) if isinstance(item_map, dict) else None
            return {
                "ok": True,
                "new_quantity": _safe_float(data.get("newQuantity"), item.miktar if item else 0.0),
                "item": item,
                "error": "",
            }
        except urllib.error.HTTPError as exc:
            return {"ok": False, "error": self._format_http_error(exc, "/api/stock/adjust")}
        except urllib.error.URLError as exc:
            return {"ok": False, "error": f"Elektro sunucusuna ulaşılamadı: {exc.reason}"}
        except Exception as exc:
            return {"ok": False, "error": f"Stok güncelleme hatası: {exc}"}

    def quick_add_stock(
        self,
        barkod: str,
        stok_adi: str,
        stok_kodu: str = "",
        kilif_tipi: str = "SMD",
        raf_konum: str = "",
        miktar: float = 1.0,
        datasheet_url: str = "",
        note: str = "ThermalScope ComponentLens",
    ) -> dict[str, Any]:
        """Create a new stock item in Elektro via POST /api/stock/quick_add."""
        payload = {
            "BARKOD": str(barkod).strip(),
            "STOK_ADI": str(stok_adi).strip(),
            "STOK_KODU": str(stok_kodu or barkod).strip(),
            "MIKTAR": float(miktar),
            "BIRIM": "ADET",
            "KILIF_TIPI": str(kilif_tipi or "SMD").strip(),
            "RAF_KONUM": str(raf_konum or "").strip(),
            "AKTIF": 1,
            "MINIMUM_STOK": "1",
            "DATASHEET_URL": str(datasheet_url or "").strip(),
            "OZEL_NOT_1": str(note or "ThermalScope ComponentLens").strip(),
        }
        try:
            data = self._request_json("POST", "/api/stock/quick_add", payload=payload)
            if not data.get("success"):
                return {"ok": False, "error": str(data.get("error") or "Elektro'ya eklenemedi")}
            item_map = data.get("item")
            item = ElektroStockItem.from_elektro_map(item_map) if isinstance(item_map, dict) else None
            return {"ok": True, "item": item, "error": ""}
        except urllib.error.HTTPError as exc:
            return {"ok": False, "error": self._format_http_error(exc, "/api/stock/quick_add")}
        except urllib.error.URLError as exc:
            return {"ok": False, "error": f"Elektro sunucusuna ulaşılamadı: {exc.reason}"}
        except Exception as exc:
            return {"ok": False, "error": f"Elektro kayıt hatası: {exc}"}
