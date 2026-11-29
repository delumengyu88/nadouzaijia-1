"""HMAC-SHA256 client for 大刀's recognition service (scheme v3.2 §6).

Config: NADOU_RECOGNIZE_BASE_URL and NADOU_RECOGNIZE_HMAC_SECRET. Both empty
(the default) means the image/PDF path is off; text / Excel / paste still work.
The HTTP client is only constructed when both are set. Unit tests inject
``FakeRecognizeClient`` via ``set_recognize_client``.

Signing:

    digest = SHA256(body).hexdigest()
    canonical = "{timestamp}\\n{nonce}\\n{METHOD}\\n{path}\\n{digest}"
    signature = HMAC-SHA256(secret, canonical).hexdigest()

    ``body`` is the raw request body bytes. For POST multipart this is the
    complete encoded form (fixed boundary): encode first, hash those bytes,
    sign, then send that same body. Never hash a different stream than the
    one on the wire.

    ``path`` is the request path only when there is no query string (never a
    trailing ``?``). If a query is present, it is ``/path?x=1``.

Headers: X-Recognize-Timestamp (unix seconds), X-Recognize-Nonce,
X-Recognize-Signature. The service must reject a timestamp outside a 5-minute
window, a reused nonce, or a bad signature.

Contract (locked to the live service):

    POST   /internal/recognize/jobs     multipart: type=image|pdf, file, max_titles
                                        202 {job_id, status: "queued"}
    GET    /internal/recognize/jobs/{job_id}
    DELETE /internal/recognize/jobs/{job_id}
    GET    /internal/recognize/matrix   {matrix_version, title_count, loaded_at}
    GET    /healthz

Job status: queued | running | succeeded | failed | cancelled.
Item fields: title, title_primary, title_review, ocr_primary, ocr_review,
status (一致/分歧/未识别), location {page, row}, and locations [{page, row}, ...]
when the same title is de-duplicated. ``normalize_item`` maps these into our
internal raw_text / verdict / matrix_title / page / row / locations shape.
"""

from __future__ import annotations

import hashlib
import hmac
import time
import uuid
from urllib.parse import urlparse

import httpx

from nadou.config import get_settings
from nadou.v3.errors import V3Error

SIGN_HEADERS = (
    "X-Recognize-Timestamp",
    "X-Recognize-Nonce",
    "X-Recognize-Signature",
)
CLOCK_SKEW = 300
MAX_TITLES = 200
PROVIDER_DEADLINE_SECONDS = 120


class RecognizeServiceError(V3Error):
    pass


def signature_path(path: str | bytes, query: str | bytes | None = "") -> str:
    """Canonical path for HMAC: ``/path`` with no query, ``/path?x=1`` when one exists.

    An empty query never adds a trailing ``?``. httpx may give the query as bytes.
    """
    if isinstance(path, bytes):
        path = path.decode()
    if isinstance(query, bytes):
        query = query.decode()
    query = (query or "").lstrip("?")
    return f"{path}?{query}" if query else path


def sign(secret: str, method: str, path: str, body: bytes, timestamp: str, nonce: str) -> str:
    digest = hashlib.sha256(body or b"").hexdigest()
    canonical = f"{timestamp}\n{nonce}\n{method.upper()}\n{path}\n{digest}"
    return hmac.new(secret.encode(), canonical.encode(), hashlib.sha256).hexdigest()


def _form_token(value: str) -> str:
    text = str(value).replace('\\', '\\\\')
    text = text.replace('"', '\\"')
    return text.replace('\r', ' ').replace('\n', ' ')

def encode_multipart(
    fields: dict[str, str],
    files: list[tuple[str, bytes, str]],
    *,
    boundary: str | None = None,
    file_field: str = "file",
) -> tuple[bytes, str]:
    """Encode multipart/form-data with a fixed boundary.

    The returned body is the exact byte string that must be SHA256-hashed for
    HMAC and then sent as the HTTP request body, with the matching
    ``Content-Type``.
    """
    boundary = boundary or uuid.uuid4().hex
    parts: list[bytes] = []
    dash = f"--{boundary}".encode()
    crlf = b"\r\n"
    for name, value in fields.items():
        parts.extend(
            [
                dash,
                crlf,
                f'Content-Disposition: form-data; name="{_form_token(name)}"'.encode(),
                crlf,
                crlf,
                str(value).encode(),
                crlf,
            ]
        )
    for filename, data, ctype in files:
        disposition = (
            f'Content-Disposition: form-data; name="{_form_token(file_field)}"; '
            f'filename="{_form_token(filename)}"'
        )
        content_type = f"Content-Type: {ctype or 'application/octet-stream'}"
        parts.extend(
            [
                dash,
                crlf,
                disposition.encode(),
                crlf,
                content_type.encode(),
                crlf,
                crlf,
                data or b"",
                crlf,
            ]
        )
    parts.extend([dash, b"--", crlf])
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def provider_error(payload: dict | None) -> tuple[str, str]:
    """Read a provider error from ``error``, ``code``, or legacy fields."""
    payload = payload or {}
    err = payload.get("error")
    code = message = None
    if isinstance(err, dict):
        code = err.get("code") or err.get("error_code")
        message = err.get("message") or err.get("error_message")
    elif isinstance(err, str) and err.strip():
        message = err.strip()
    code = code or payload.get("code") or payload.get("error_code")
    message = message or payload.get("message") or payload.get("error_message")
    return str(code or "model_error"), str(message or "识别失败")


def verify(
    secret: str,
    method: str,
    path: str,
    body: bytes,
    timestamp: str,
    nonce: str,
    signature: str,
    now: float,
    seen_nonces: set[str] | None = None,
) -> None:
    try:
        ts = int(timestamp)
    except (TypeError, ValueError) as exc:
        raise RecognizeServiceError(401, "bad_signature", "时间戳无效") from exc
    if abs(now - ts) > CLOCK_SKEW:
        raise RecognizeServiceError(401, "bad_signature", "时间戳超出窗口")
    if seen_nonces is not None:
        if not nonce or nonce in seen_nonces:
            raise RecognizeServiceError(401, "bad_signature", "随机数无效")
        seen_nonces.add(nonce)
    expected = sign(secret, method, path, body, str(ts), nonce)
    if not hmac.compare_digest(expected, signature or ""):
        raise RecognizeServiceError(401, "bad_signature", "签名不匹配")


def _as_text(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _point(obj) -> dict | None:
    if not isinstance(obj, dict):
        return None
    out = {}
    if obj.get("page") is not None:
        try:
            out["page"] = int(obj["page"])
        except (TypeError, ValueError):
            pass
    if obj.get("row") is not None:
        try:
            out["row"] = int(obj["row"])
        except (TypeError, ValueError):
            pass
    if obj.get("bbox") is not None:
        out["bbox"] = obj["bbox"]
    return out or None


def normalize_item(raw: dict) -> dict:
    """Map a provider item (or a legacy test dict) into our internal shape."""
    raw = raw or {}
    verdict = raw.get("status") or raw.get("verdict") or "未识别"
    if verdict not in {"一致", "分歧", "未识别"}:
        verdict = "未识别"
    loc = _point(raw.get("location") if isinstance(raw.get("location"), dict) else None)
    if loc is None:
        loc = _point({"page": raw.get("page"), "row": raw.get("row")})
    locations = []
    for item in raw.get("locations") or []:
        point = _point(item)
        if point:
            locations.append(point)
    if not locations and loc:
        locations = [loc]
    page = (loc or {}).get("page")
    row = (loc or {}).get("row")
    if page is None and locations:
        page = locations[0].get("page")
        row = locations[0].get("row") if row is None else row
    ocr_primary = _as_text(raw.get("ocr_primary"))
    ocr_review = _as_text(raw.get("ocr_review"))
    raw_text = _as_text(raw.get("raw_text")) or ocr_primary or ocr_review or _as_text(
        raw.get("ocr_text")
    ) or ""
    title = _as_text(raw.get("title")) or _as_text(raw.get("matrix_title"))
    title_primary = _as_text(raw.get("title_primary"))
    title_review = _as_text(raw.get("title_review"))
    if verdict == "未识别":
        title = None
    elif not title:
        title = title_primary or title_review
    candidates = raw.get("candidates") or []
    if not isinstance(candidates, list):
        candidates = []
    if not candidates:
        seen: set[str] = set()
        for value, match in (
            (title, "matrix"),
            (title_primary, "primary"),
            (title_review, "review"),
        ):
            if value and value not in seen:
                seen.add(value)
                candidates.append({"title": value, "match": match})
    return {
        "raw_text": raw_text[:200],
        "verdict": verdict,
        "matrix_title": title[:200] if title else None,
        "title_primary": title_primary[:200] if title_primary else None,
        "title_review": title_review[:200] if title_review else None,
        "ocr_primary": ocr_primary[:200] if ocr_primary else None,
        "ocr_review": ocr_review[:200] if ocr_review else None,
        "page": page,
        "row": row,
        "locations": locations,
        "candidates": candidates,
        "engine_primary": _as_text(raw.get("engine_primary")),
        "engine_review": _as_text(raw.get("engine_review")),
    }


def infer_type(files: list[tuple[str, bytes, str]]) -> str:
    if files and all(
        (ctype or "").lower() == "application/pdf" or (name or "").lower().endswith(".pdf")
        for name, _data, ctype in files
    ):
        return "pdf"
    return "image"


class HttpRecognizeClient:
    def __init__(
        self,
        base_url: str,
        secret: str,
        *,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
        now=time.time,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.secret = secret
        self._now = now
        self._client = httpx.Client(
            base_url=self.base_url,
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
        )

    def close(self) -> None:
        self._client.close()

    def _headers(self, method: str, path: str, body: bytes) -> dict[str, str]:
        ts = str(int(self._now()))
        nonce = uuid.uuid4().hex
        return {
            "X-Recognize-Timestamp": ts,
            "X-Recognize-Nonce": nonce,
            "X-Recognize-Signature": sign(self.secret, method, path, body, ts, nonce),
        }

    def _request(
        self,
        method: str,
        path: str,
        *,
        content: bytes = b"",
        headers: dict[str, str] | None = None,
        params: dict | None = None,
    ) -> dict:
        # Body is finalized first (multipart is pre-encoded with a fixed
        # boundary). HMAC hashes those exact bytes, then we send the same body.
        body = content or b""
        request = self._client.build_request(
            method,
            path,
            content=body,
            headers=headers,
            params=params,
        )
        sent = request.content if isinstance(getattr(request, "content", None), bytes) else None
        if sent != body:
            request.read()
            if (request.content or b"") != body:
                request._content = body
                request.stream = httpx.ByteStream(body)
                request.headers["Content-Length"] = str(len(body))
        parsed = urlparse(str(request.url))
        sig_path = signature_path(parsed.path, parsed.query)
        for key, value in self._headers(method, sig_path, body).items():
            request.headers[key] = value
        try:
            response = self._client.send(request)
        except httpx.HTTPError as exc:
            raise RecognizeServiceError(502, "recognize_unavailable", "识别服务暂时不可用") from exc
        payload = _json(response)
        code = str(payload.get("code") or "")
        if response.status_code == 404:
            raise RecognizeServiceError(404, code or "not_found", "识别任务不存在")
        if response.status_code in (401, 403):
            raise RecognizeServiceError(502, code or "unauthorized", "识别服务鉴权失败")
        if response.status_code == 429:
            raise RecognizeServiceError(502, code or "queue_full", "识别服务繁忙，请稍后重试")
        if response.status_code == 503:
            raise RecognizeServiceError(502, code or "matrix_unavailable", "识别清单暂不可用")
        if response.status_code == 504:
            raise RecognizeServiceError(502, code or "timeout", "识别超时")
        if response.status_code >= 500:
            raise RecognizeServiceError(502, code or "model_error", "识别服务暂时不可用")
        if response.status_code >= 400:
            raise RecognizeServiceError(
                502,
                code or "recognize_error",
                str(payload.get("message") or "识别服务拒绝请求"),
            )
        return payload

    def create(
        self,
        files: list[tuple[str, bytes, str]],
        typ: str | None = None,
        max_titles: int = MAX_TITLES,
    ) -> dict:
        typ = typ or infer_type(files)
        if typ not in {"image", "pdf"}:
            raise RecognizeServiceError(400, "unsupported_type", "识别服务只接受图片或 PDF")
        body, content_type = encode_multipart(
            {"type": typ, "max_titles": str(max_titles)},
            [
                (name, data, ctype or "application/octet-stream")
                for name, data, ctype in files
            ],
        )
        return self._request(
            "POST",
            "/internal/recognize/jobs",
            content=body,
            headers={"Content-Type": content_type},
        )

    def get(self, job_id: str, params: dict | None = None) -> dict:
        return self._request(
            "GET", f"/internal/recognize/jobs/{job_id}", params=params or None
        )

    def cancel(self, job_id: str) -> dict:
        return self._request("DELETE", f"/internal/recognize/jobs/{job_id}")

    def matrix(self) -> dict:
        return self._request("GET", "/internal/recognize/matrix")

    def healthz(self) -> dict:
        return self._request("GET", "/healthz")


def _json(response: httpx.Response) -> dict:
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


class FakeRecognizeClient:
    """In-process stand-in used by unit tests. No network, no secrets."""

    def __init__(self) -> None:
        self.jobs: dict[str, dict] = {}
        self.uploads: dict[str, list[tuple[str, bytes, str]]] = {}
        self.forms: dict[str, dict] = {}
        self.auto_succeed = True
        self.default_items: list[dict] | None = None
        self.matrix_version = "test-matrix"
        self.title_count = 331000
        self.fail_with: tuple[str, str] | None = None
        self.truncated = False
        self.created = 0

    def create(
        self,
        files: list[tuple[str, bytes, str]],
        typ: str | None = None,
        max_titles: int = MAX_TITLES,
    ) -> dict:
        typ = typ or infer_type(files)
        self.created += 1
        job_id = f"prv-{self.created:04d}"
        self.uploads[job_id] = [(n, d, t) for n, d, t in files]
        self.forms[job_id] = {"type": typ, "max_titles": int(max_titles)}
        if self.fail_with:
            code, message = self.fail_with
            job = {
                "job_id": job_id,
                "status": "failed",
                "code": code,
                "message": message,
                "error_code": code,
                "error_message": message,
                "items": [],
                "truncated": False,
            }
        else:
            job = {
                "job_id": job_id,
                "status": "queued",
                "items": [],
                "truncated": False,
            }
            if self.auto_succeed:
                self._succeed(job)
        self.jobs[job_id] = job
        return {"job_id": job_id, "status": "queued"}

    def get(self, job_id: str, params: dict | None = None) -> dict:
        job = self.jobs.get(job_id)
        if job is None:
            raise RecognizeServiceError(404, "not_found", "识别任务不存在")
        return dict(job)

    def cancel(self, job_id: str) -> dict:
        job = self.jobs.get(job_id)
        if job is None:
            raise RecognizeServiceError(404, "not_found", "识别任务不存在")
        job["status"] = "cancelled"
        return {"job_id": job_id, "status": "cancelled"}

    def matrix(self) -> dict:
        return {
            "matrix_version": self.matrix_version,
            "title_count": self.title_count,
            "loaded_at": self.matrix_version,
        }

    def healthz(self) -> dict:
        return {"ok": True}

    def finish(self, job_id: str, items: list[dict] | None = None, *, matrix_version=None) -> None:
        job = self.jobs[job_id]
        self._succeed(job, items, matrix_version=matrix_version)

    def fail(self, job_id: str, code="model_error", message="识别失败", items=None) -> None:
        job = self.jobs[job_id]
        job["status"] = "failed"
        job["error"] = {"code": code, "message": message}
        job["code"] = code
        job["message"] = message
        job["error_code"] = code
        job["error_message"] = message
        if items is not None:
            job["items"] = list(items)
            job["item_count"] = len(job["items"])

    def _succeed(self, job: dict, items: list[dict] | None = None, *, matrix_version=None) -> None:
        job["status"] = "succeeded"
        job["matrix_version"] = matrix_version or self.matrix_version
        job["items"] = list(items if items is not None else self.default_items or _default_items())
        job["item_count"] = len(job["items"])
        job["truncated"] = bool(self.truncated)


def _default_items() -> list[dict]:
    return [
        {
            "title": "狂飙",
            "title_primary": "狂飙",
            "title_review": "狂飙",
            "ocr_primary": "狂飙",
            "ocr_review": "狂飙",
            "status": "一致",
            "location": {"page": 1, "row": 1},
        }
    ]


_override = None


def set_recognize_client(client) -> None:
    """Tests inject a fake. None restores the configured client (or None if unset)."""
    global _override
    _override = client


def recognize_client():
    if _override is not None:
        return _override
    settings = get_settings()
    if not settings.recognize_configured:
        return None
    return HttpRecognizeClient(
        settings.recognize_base_url,
        settings.recognize_hmac_secret.get_secret_value(),
        timeout=settings.recognize_timeout,
    )
