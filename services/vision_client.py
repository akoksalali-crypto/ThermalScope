"""Vision LLM client supporting native OpenCode server (:4096) and OpenAI-compatible APIs."""

from __future__ import annotations

import base64
from dataclasses import asdict, dataclass, field
import json
import re
import socket
from typing import Any, Optional
import urllib.error
import urllib.request

import cv2
import numpy as np


GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
GEMINI_MODELS: tuple[str, ...] = (
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
    "gemini-3.5-flash-lite",
)

AI_VISION_PRESETS: dict[str, dict[str, str]] = {
    "Gemini API": {
        "backend": "openai_compat",
        "base_url": GEMINI_BASE_URL,
        "provider_id": "",
        "model": "gemini-2.5-flash-lite",
        "username": "",
        "hint": "Gemini API — Google AI Studio anahtarınızı API Key alanına girin.",
    },
}


class _HtmlFallbackError(ValueError):
    """Raised when an SPA server returns HTML instead of JSON API output."""


@dataclass
class VisionResult:
    ok: bool
    marking_code: str = ""
    part_number: str = ""
    category: str = ""
    package: str = ""
    pinout_text: str = ""
    specs: dict[str, Any] = field(default_factory=dict)
    equivalents: str = ""
    notes: str = ""
    confidence: float = 0.0
    error: str = ""
    raw_response: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _encode_roi_jpeg_b64(roi_bgr: np.ndarray, max_dim: int = 640, quality: int = 82) -> str:
    h, w = roi_bgr.shape[:2]
    img = roi_bgr
    if max(h, w) > max_dim:
        scale = max_dim / float(max(h, w))
        img = cv2.resize(
            roi_bgr,
            (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
            interpolation=cv2.INTER_AREA,
        )
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    if not ok:
        raise ValueError("ROI görüntüsü JPEG olarak kodlanamadı.")
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _extract_json_object(text: str) -> dict[str, Any]:
    cleaned = str(text or "").strip()
    if not cleaned:
        raise ValueError("Model boş yanıt döndürdü.")
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, flags=re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        cleaned = cleaned[start : end + 1]
    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError("Vision yanıtı JSON nesnesi değil.")
    return parsed


def _extract_openai_content(resp_json: dict[str, Any]) -> tuple[str, str]:
    choices = resp_json.get("choices")
    if not isinstance(choices, list) or not choices:
        return "", ""
    first = choices[0] if isinstance(choices[0], dict) else {}
    finish_reason = str(first.get("finish_reason") or "").strip()
    msg = first.get("message")
    if not isinstance(msg, dict):
        return "", finish_reason
    raw_content = msg.get("content")
    if isinstance(raw_content, str):
        return raw_content, finish_reason
    if isinstance(raw_content, list):
        chunks = []
        for part in raw_content:
            if isinstance(part, dict):
                txt = part.get("text")
                if isinstance(txt, str) and txt:
                    chunks.append(txt)
            elif isinstance(part, str) and part:
                chunks.append(part)
        return "\n".join(chunks), finish_reason
    return "", finish_reason


def _extract_opencode_text(resp_json: dict[str, Any]) -> str:
    data = resp_json.get("data")
    if isinstance(data, dict) and isinstance(data.get("text"), str) and data["text"]:
        return data["text"]
    parts = resp_json.get("parts")
    if not isinstance(parts, list) and isinstance(resp_json.get("message"), dict):
        parts = resp_json["message"].get("parts")
    if not isinstance(parts, list) and isinstance(data, dict):
        parts = data.get("parts")
    if isinstance(parts, list):
        chunks = [
            str(p.get("text", ""))
            for p in parts
            if isinstance(p, dict) and p.get("type") == "text" and p.get("text")
        ]
        if chunks:
            return "\n".join(chunks)
    if isinstance(resp_json.get("text"), str):
        return resp_json["text"]
    if isinstance(resp_json.get("content"), str):
        return resp_json["content"]
    return ""


class VisionClient:
    """Lightweight stdlib client for local OpenCode server or OpenAI-compatible Vision APIs."""

    SYSTEM_PROMPT = (
        "You are an expert electronics repair engineer specializing in SMD component "
        "identification under a 4K microscope. Inspect the cropped component image and "
        "return ONLY a valid JSON object (no markdown commentary) with keys:\n"
        '{"marking_code": str, "part_number": str, "category": str, "package": str, '
        '"pinout_text": str, "specs": object, "equivalents": str, "notes": str, "confidence": number}'
    )

    def __init__(
        self,
        backend: str = "openai_compat",
        base_url: str = GEMINI_BASE_URL,
        provider_id: str = "",
        model: str = "gemini-2.5-flash-lite",
        username: str = "",
        api_key: str = "",
        timeout_sec: float = 90.0,
        proxy_url: Optional[str] = None,
    ) -> None:
        if proxy_url is not None:
            backend = "openai_compat"
            base_url = proxy_url
        self.backend = str(backend or "openai_compat").strip().lower()
        self.base_url = str(base_url or "").strip().rstrip("/")
        self.provider_id = str(provider_id or "").strip()
        self.model = str(model or "").strip()
        self.username = str(username or "").strip()
        self.api_key = str(api_key or "").strip()
        self.timeout_sec = max(3.0, float(timeout_sec or 90.0))
        self._prefer_api_prefix = False

    @staticmethod
    def _gemini_reasoning_effort(model_name: str) -> str:
        low = str(model_name or "").strip().lower()
        if "2.5" in low:
            return "none"
        return "low"

    def _build_headers(self, include_json: bool = True) -> dict[str, str]:
        headers: dict[str, str] = {}
        if include_json:
            headers["Content-Type"] = "application/json"
        if self.api_key:
            if self.backend == "opencode":
                token = base64.b64encode(f"{self.username}:{self.api_key}".encode("utf-8")).decode("ascii")
                headers["Authorization"] = f"Basic {token}"
            else:
                headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _request_json(
        self,
        method: str,
        url: str,
        payload: Optional[dict[str, Any]] = None,
        timeout: Optional[float] = None,
    ) -> tuple[int, Any, str]:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(
            url,
            data=data,
            headers=self._build_headers(include_json=(payload is not None)),
            method=method,
        )
        with urllib.request.urlopen(req, timeout=timeout or self.timeout_sec) as resp:
            status = int(getattr(resp, "status", 200))
            ctype = str(resp.headers.get("Content-Type") or "").lower()
            raw = resp.read().decode("utf-8", errors="replace")
            stripped = raw.lstrip()
            if "text/html" in ctype or stripped.startswith("<"):
                raise _HtmlFallbackError("HTML SPA yanıtı döndü.")
            parsed = json.loads(raw) if stripped else {}
            return status, parsed, raw

    def _opencode_url(self, route: str, api_prefix: bool = False) -> str:
        clean_route = "/" + route.lstrip("/")
        if api_prefix and not self.base_url.endswith("/api"):
            return f"{self.base_url}/api{clean_route}"
        return f"{self.base_url}{clean_route}"

    def _opencode_request(
        self,
        method: str,
        route: str,
        payload: Optional[dict[str, Any]] = None,
        timeout: Optional[float] = None,
    ) -> tuple[Any, str]:
        last_err: Optional[Exception] = None
        order = (True, False) if self._prefer_api_prefix else (False, True)
        for idx, use_api_prefix in enumerate(order):
            url = self._opencode_url(route, api_prefix=use_api_prefix)
            try:
                _, parsed, raw = self._request_json(method, url, payload=payload, timeout=timeout)
                if use_api_prefix:
                    self._prefer_api_prefix = True
                return parsed, raw
            except _HtmlFallbackError as exc:
                last_err = exc
                if idx == 0:
                    continue
                raise
            except urllib.error.HTTPError as exc:
                last_err = exc
                if exc.code == 401 and use_api_prefix:
                    self._prefer_api_prefix = True
                if exc.code in (404, 405) and idx == 0:
                    continue
                raise
        if last_err is not None:
            raise last_err
        raise RuntimeError("OpenCode isteği gönderilemedi.")

    def _openai_chat_url(self) -> str:
        url = self.base_url
        if not url:
            return ""
        low = url.lower()
        if low.endswith("/chat/completions") or low.endswith("/completions"):
            return url
        if low.endswith("/v1") or low.endswith("/openai") or "/v1beta/openai" in low:
            return f"{url}/chat/completions"
        return f"{url}/v1/chat/completions"

    def _openai_models_url(self) -> str:
        url = self.base_url
        if not url:
            return ""
        low = url.lower()
        if low.endswith("/chat/completions"):
            return url[: -len("/chat/completions")] + "/models"
        if low.endswith("/v1") or low.endswith("/openai") or "/v1beta/openai" in low:
            return f"{url}/models"
        return f"{url}/v1/models"

    def test_connection(self, timeout_sec: float = 4.0) -> dict[str, Any]:
        """Verify connection to OpenCode or OpenAI-compat server and list providers/models."""
        if not self.base_url:
            return {"ok": False, "message": "Sunucu adresi boş.", "providers": [], "models": []}

        if self.backend == "opencode":
            healthy = False
            health_msg = ""
            last_err = ""
            for route in ("/global/health", "/model", "/session"):
                try:
                    data, _ = self._opencode_request("GET", route, timeout=timeout_sec)
                    healthy = True
                    health_msg = ""
                    if isinstance(data, dict) and data.get("version"):
                        health_msg = f"OpenCode v{data['version']}"
                    break
                except urllib.error.HTTPError as exc:
                    if exc.code == 401:
                        return {
                            "ok": False,
                            "message": "OpenCode sunucusu şifre istiyor (HTTP 401). ComponentLens ⚙ ayarlarından kullanıcı adı/şifre girin.",
                            "providers": [],
                            "models": [],
                        }
                    last_err = f"HTTP {exc.code}"
                except urllib.error.URLError as exc:
                    return {
                        "ok": False,
                        "message": f"OpenCode sunucusuna ulaşılamadı ({self.base_url}): {exc.reason}",
                        "providers": [],
                        "models": [],
                    }
                except Exception as exc:
                    last_err = str(exc)

            if not healthy:
                return {
                    "ok": False,
                    "message": f"OpenCode sağlık kontrolü başarısız: {last_err}",
                    "providers": [],
                    "models": [],
                }

            providers: list[dict[str, Any]] = []
            models: list[str] = []

            # 1) Try /model (OpenCode HttpApi: returns capabilities.input including 'image')
            try:
                mdata, _ = self._opencode_request("GET", "/model", timeout=timeout_sec)
                raw_models = mdata.get("data") if isinstance(mdata, dict) else mdata
                if isinstance(raw_models, list):
                    grouped: dict[str, list[tuple[bool, str]]] = {}
                    for m in raw_models:
                        if not isinstance(m, dict):
                            continue
                        mid = str(m.get("id") or "").strip()
                        pid = str(m.get("providerID") or "opencode").strip()
                        if not mid:
                            continue
                        caps = m.get("capabilities") or m.get("modalities") or {}
                        inp = caps.get("input") if isinstance(caps, dict) else []
                        has_img = isinstance(inp, list) and ("image" in inp)
                        grouped.setdefault(pid, []).append((has_img, mid))
                    for pid, entries in grouped.items():
                        # Sort vision-capable models first
                        entries.sort(key=lambda item: (0 if item[0] else 1, item[1]))
                        m_ids = [mid for _, mid in entries]
                        providers.append({"id": pid, "models": m_ids})
                        for mid in m_ids:
                            models.append(f"{pid}/{mid}")
            except Exception:
                pass

            # 2) Fallback to /config/providers or /provider on classic OpenCode servers
            if not providers:
                for p_route in ("/config/providers", "/provider"):
                    try:
                        pdata, _ = self._opencode_request("GET", p_route, timeout=timeout_sec)
                        raw_provs = pdata.get("providers") if isinstance(pdata, dict) else (
                            pdata.get("data") if isinstance(pdata, dict) and isinstance(pdata.get("data"), list) else pdata
                        )
                        if isinstance(raw_provs, list):
                            for p in raw_provs:
                                if not isinstance(p, dict):
                                    continue
                                pid = str(p.get("id") or p.get("providerID") or "").strip()
                                if not pid:
                                    continue
                                m_map = p.get("models")
                                m_ids: list[str] = []
                                if isinstance(m_map, dict):
                                    m_ids = [str(k) for k in m_map.keys()]
                                elif isinstance(m_map, list):
                                    for m in m_map:
                                        mid = str(m.get("id") if isinstance(m, dict) else m).strip()
                                        if mid:
                                            m_ids.append(mid)
                                providers.append({"id": pid, "models": m_ids})
                                for mid in m_ids:
                                    models.append(f"{pid}/{mid}")
                        if providers:
                            break
                    except Exception:
                        continue

            label = health_msg or "OpenCode Sunucusu"
            extra = f" ({len(providers)} sağlayıcı, {len(models)} model)" if providers else ""
            return {
                "ok": True,
                "message": f"{label} bağlantısı başarılı{extra}",
                "providers": providers,
                "models": models,
            }

        # OpenAI-compatible test
        m_url = self._openai_models_url()
        try:
            _, data, _ = self._request_json("GET", m_url, timeout=timeout_sec)
            is_gemini = "generativelanguage.googleapis.com" in self.base_url.lower()
            models = []
            if isinstance(data, dict) and isinstance(data.get("data"), list):
                for m in data["data"]:
                    if isinstance(m, dict) and m.get("id"):
                        mid = str(m.get("id", "")).strip()
                        if is_gemini and mid.startswith("models/"):
                            mid = mid[len("models/") :]
                        if mid:
                            models.append(mid)
            if is_gemini and models:
                models = [
                    m for m in models
                    if "embedding" not in m.lower() and "aqa" not in m.lower()
                ]
                models.sort(key=lambda m: (0 if "gemini" in m.lower() else 1, m))
            return {
                "ok": True,
                "message": f"Gemini API bağlantısı başarılı ({len(models)} model)" if is_gemini else f"OpenAI uyumlu API bağlantısı başarılı ({len(models)} model)",
                "providers": [],
                "models": models,
            }
        except urllib.error.URLError as exc:
            return {
                "ok": False,
                "message": f"API sunucusuna ulaşılamadı ({self.base_url}): {exc.reason}",
                "providers": [],
                "models": [],
            }
        except Exception as exc:
            return {"ok": False, "message": f"Bağlantı testi hatası: {exc}", "providers": [], "models": []}

    @staticmethod
    def _build_user_prompt(v_code: str, has_image: bool, context_hint: str = "") -> str:
        if v_code and has_image:
            user_text = (
                f"The technician has visually verified and corrected the SMD marking / part code as '{v_code}'. "
                f"Treat '{v_code}' as authoritative — do NOT replace it with a different guessed marking from the photo. "
                "Use the attached microscope photo only to verify the physical package, pin count, and orientation, "
                "and return the most likely full part number, category, package, pinout, key electrical limits "
                "(V, I, W, Tj_max), and common repair equivalents. Respond concisely in JSON."
            )
        elif v_code:
            user_text = (
                f"Identify the electronic component with SMD marking / part code '{v_code}'. "
                "Return the most likely full part number, category, package, pinout, key electrical limits "
                "(V, I, W, Tj_max), and common repair equivalents. Respond concisely in JSON."
            )
        else:
            user_text = (
                "Read the SMD marking / color bands / package on this electronic component, "
                "identify the most likely part number, package, pinout, key electrical limits "
                "(V, I, W, Tj_max), and common repair equivalents. Respond concisely in JSON."
            )
        if context_hint:
            user_text += f"\nContext from local measurements: {context_hint}"
        return user_text

    def _dispatch_analysis(
        self,
        b64_jpeg: Optional[str],
        user_text: str,
        timeout: Optional[float] = None,
    ) -> VisionResult:
        if self.backend == "opencode":
            return self._analyze_via_opencode(b64_jpeg, user_text)
        return self._analyze_via_openai_compat(b64_jpeg, user_text, timeout=timeout)

    def analyze_component_image(
        self,
        roi_bgr: Optional[np.ndarray],
        context_hint: str = "",
        verified_code: str = "",
    ) -> VisionResult:
        if not self.base_url:
            return VisionResult(ok=False, error="AI Vision sunucu adresi yapılandırılmamış.")

        v_code = str(verified_code or "").strip()
        has_roi = roi_bgr is not None and roi_bgr.size > 0
        if not has_roi and not v_code:
            return VisionResult(ok=False, error="Geçersiz boş ROI görüntüsü.")

        b64: Optional[str] = None
        if has_roi:
            try:
                b64 = _encode_roi_jpeg_b64(roi_bgr)
            except Exception as exc:
                if not v_code:
                    return VisionResult(ok=False, error=f"Görsel kodlama hatası: {exc}")
                b64 = None

        user_text = self._build_user_prompt(v_code, has_image=bool(b64), context_hint=context_hint)
        res = self._dispatch_analysis(b64, user_text)

        if v_code and b64 and not res.ok:
            err_low = res.error.lower()
            if "bağlanılamadı" not in err_low and "bağlantısı kurulamadı" not in err_low:
                text_only_prompt = self._build_user_prompt(v_code, has_image=False, context_hint=context_hint)
                retry_res = self._dispatch_analysis(
                    None,
                    text_only_prompt,
                    timeout=min(30.0, self.timeout_sec),
                )
                if retry_res.ok:
                    return retry_res
        return res

    def _analyze_via_opencode(self, b64_jpeg: Optional[str], user_text: str) -> VisionResult:
        session_id = ""
        try:
            pid = self.provider_id.strip()
            mid = self.model.strip()
            if not pid and "/" in mid:
                pid, mid = mid.split("/", 1)
                pid, mid = pid.strip(), mid.strip()

            sess_payload: dict[str, Any] = {"title": "ThermalScope ComponentLens"}
            if pid and mid:
                sess_payload["model"] = {"providerID": pid, "id": mid}

            sess_data, _ = self._opencode_request(
                "POST",
                "/session",
                payload=sess_payload,
                timeout=min(10.0, self.timeout_sec),
            )
            if isinstance(sess_data, dict):
                inner = sess_data.get("data") if isinstance(sess_data.get("data"), dict) else sess_data
                session_id = str(inner.get("id") or inner.get("sessionID") or "").strip()
            if not session_id:
                return VisionResult(ok=False, error="OpenCode sunucusu geçerli bir oturum ID döndürmedi.")

            full_prompt = f"{self.SYSTEM_PROMPT}\n\n{user_text}"
            data_uri = f"data:image/jpeg;base64,{b64_jpeg}" if b64_jpeg else ""

            # Primary path: OpenCode HttpApi synchronous one-shot /session/{id}/generate
            resp_data: Any = None
            raw_body = ""
            try:
                gen_body: dict[str, Any] = {"prompt": full_prompt}
                if data_uri:
                    gen_body["files"] = [
                        {
                            "uri": data_uri,
                            "name": "component_roi.jpg",
                        }
                    ]
                resp_data, raw_body = self._opencode_request(
                    "POST",
                    f"/session/{session_id}/generate",
                    payload=gen_body,
                    timeout=self.timeout_sec,
                )
            except (urllib.error.HTTPError, _HtmlFallbackError) as exc:
                if isinstance(exc, urllib.error.HTTPError) and exc.code not in (404, 405):
                    raise
                # Fallback path: classic OpenCode POST /session/{id}/message
                parts: list[dict[str, Any]] = [{"type": "text", "text": full_prompt}]
                if data_uri:
                    parts.append(
                        {
                            "type": "file",
                            "mime": "image/jpeg",
                            "url": data_uri,
                            "filename": "component_roi.jpg",
                        }
                    )
                msg_body: dict[str, Any] = {"parts": parts}
                if pid and mid:
                    msg_body["model"] = {"providerID": pid, "modelID": mid}
                resp_data, raw_body = self._opencode_request(
                    "POST",
                    f"/session/{session_id}/message",
                    payload=msg_body,
                    timeout=self.timeout_sec,
                )

            content = _extract_opencode_text(resp_data if isinstance(resp_data, dict) else {})
            if not content:
                return VisionResult(
                    ok=False,
                    error="OpenCode yanıtında metin içeriği bulunamadı (seçili model görsel desteklemiyor olabilir).",
                    raw_response=raw_body[:400],
                )
            return self._parse_vision_json(content, raw_body)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:240]
            return VisionResult(ok=False, error=f"OpenCode HTTP {exc.code}: {detail}")
        except urllib.error.URLError as exc:
            return VisionResult(
                ok=False,
                error=f"OpenCode sunucusuna bağlanılamadı ({self.base_url}): {exc.reason}",
            )
        except Exception as exc:
            return VisionResult(ok=False, error=f"OpenCode Vision isteği başarısız: {exc}")
        finally:
            if session_id:
                try:
                    self._opencode_request("DELETE", f"/session/{session_id}", timeout=2.5)
                except Exception:
                    pass

    def _analyze_via_openai_compat(
        self,
        b64_jpeg: Optional[str],
        user_text: str,
        timeout: Optional[float] = None,
    ) -> VisionResult:
        chat_url = self._openai_chat_url()
        eff_timeout = float(timeout or self.timeout_sec)
        user_content: Any = (
            [
                {"type": "text", "text": user_text},
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{b64_jpeg}"},
                },
            ]
            if b64_jpeg
            else user_text
        )
        is_gemini = "generativelanguage.googleapis.com" in self.base_url.lower()
        model_name = (self.model or "gpt-4o-mini").strip()
        if is_gemini and model_name.startswith("models/"):
            model_name = model_name[len("models/") :]
        payload: dict[str, Any] = {
            "model": model_name,
            "temperature": 0.1,
            "max_tokens": 2048,
            "messages": [
                {"role": "system", "content": self.SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
        }
        if is_gemini:
            payload["response_format"] = {"type": "json_object"}
            payload["reasoning_effort"] = self._gemini_reasoning_effort(model_name)

        timeout_msg = (
            f"Gemini API yanıtı zaman aşımına uğradı ({eff_timeout:.0f} sn). "
            "Zaman aşımını artırın veya daha hızlı bir model (ör. gemini-2.5-flash-lite) seçin."
        )
        try:
            try:
                _, resp_json, raw_body = self._request_json(
                    "POST", chat_url, payload=payload, timeout=eff_timeout
                )
            except urllib.error.HTTPError as exc:
                if exc.code == 400 and ("response_format" in payload or "reasoning_effort" in payload):
                    payload_fallback = {
                        k: v for k, v in payload.items() if k not in ("response_format", "reasoning_effort")
                    }
                    _, resp_json, raw_body = self._request_json(
                        "POST", chat_url, payload=payload_fallback, timeout=eff_timeout
                    )
                else:
                    raise
            content, finish_reason = _extract_openai_content(
                resp_json if isinstance(resp_json, dict) else {}
            )
            if not str(content or "").strip():
                if finish_reason == "length":
                    msg = "Model yanıtı max_tokens sınırı nedeniyle boş kaldı (finish_reason=length)."
                else:
                    msg = "Model yanıtında metin içeriği bulunamadı."
                return VisionResult(
                    ok=False,
                    error=msg,
                    raw_response=raw_body[:400],
                )
            return self._parse_vision_json(content, raw_body)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:240]
            return VisionResult(ok=False, error=f"Vision API HTTP {exc.code}: {detail}")
        except (socket.timeout, TimeoutError):
            return VisionResult(ok=False, error=timeout_msg)
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (socket.timeout, TimeoutError)):
                return VisionResult(ok=False, error=timeout_msg)
            return VisionResult(
                ok=False,
                error=f"Vision API bağlantısı kurulamadı ({chat_url}): {exc.reason}",
            )
        except Exception as exc:
            return VisionResult(ok=False, error=f"Vision isteği başarısız: {exc}")

    @staticmethod
    def _parse_vision_json(content: str, raw_body: str) -> VisionResult:
        try:
            data = _extract_json_object(content)
        except Exception as exc:
            return VisionResult(
                ok=False,
                error=f"Vision JSON ayrıştırılamadı: {exc}",
                raw_response=(content or raw_body)[:400],
            )

        eq = data.get("equivalents", "")
        if isinstance(eq, list):
            eq = ", ".join(str(x).strip() for x in eq if str(x).strip())
        specs = data.get("specs", {})
        if not isinstance(specs, dict):
            specs = {}

        try:
            conf = float(data.get("confidence", 0.75))
        except (TypeError, ValueError):
            conf = 0.75

        return VisionResult(
            ok=True,
            marking_code=str(data.get("marking_code", "")).strip(),
            part_number=str(data.get("part_number", "")).strip(),
            category=str(data.get("category", "SMD Component")).strip(),
            package=str(data.get("package", "")).strip(),
            pinout_text=str(data.get("pinout_text", "")).strip(),
            specs=specs,
            equivalents=str(eq).strip(),
            notes=str(data.get("notes", "")).strip(),
            confidence=max(0.0, min(1.0, conf)),
            raw_response=content,
        )
