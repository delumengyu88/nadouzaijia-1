"""HMAC-SHA256 client for 大刀's recognition service (scheme v3.1 §6).

Config: NADOU_RECOGNIZE_BASE_URL and NADOU_RECOGNIZE_HMAC_SECRET. Both empty
(the default) means the image/PDF path is off; text / Excel / paste still work.
The HTTP client is only constructed when both are set. Unit tests inject
``FakeRecognizeClient`` via ``set_recognize_client``.

Signing (to be aligned with 大刀 before integration):

    digest = SHA256(body).hexdigest()
    canonical = "{timestamp}\\n{nonce}\\n{METHOD}\\n{path}\\n{digest}"
    signature = HMAC-SHA256(secret, canonical).hexdigest()

Headers: X-Recognize-Timestamp (unix seconds), X-Recognize-Nonce,
X-Recognize-Signature. The service must reject a timestamp outside a 5-minute
window, a reused nonce, or a bad signature.

Contract paths (scheme §6):

    POST   /internal/recognize/jobs          multipart field ``files``
    GET    /internal/recognize/jobs/{job_id}
    DELETE /internal/recognize/jobs/{job_id}

Job status: queued | running | succeeded | failed | cancelled.
A succeeded payload includes ``matrix_version`` and ``items`` with
raw_text, verdict (一致/分歧/未识别), matrix_title, candidates, page, row,
and optional engine_primary / engine_review.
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

    def _request(self, method: str, path: str, **kwargs) -> dict:
        # For multipart, httpx builds the body after we would have signed.
        # Sign the exact bytes we send by preparing the request first.
        request = self._client.build_request(method, path, **kwargs)
        # Multipart bodies are streamed until read(); GET has no body.
        request.read()
        body = request.content or b""
        parsed = urlparse(str(request.url))
        sig_path = signature_path(parsed.path, parsed.query)
        for key, value in self._headers(method, sig_path, body).items():
            request.headers[key] = value
        try:
            response = self._client.send(request)
        except httpx.HTTPError as exc:
            raise RecognizeServiceError(502, "recognize_unavailable", "识别服务暂时不可用") from exc
        if response.status_code == 404:
            raise RecognizeServiceError(404, "provider_job_missing", "识别任务不存在")
        if response.status_code in (401, 403):
            raise RecognizeServiceError(502, "recognize_auth", "识别服务鉴权失败")
        if response.status_code >= 500:
            raise RecognizeServiceError(502, "recognize_unavailable", "识别服务暂时不可用")
        if response.status_code >= 400:
            payload = _json(response)
            raise RecognizeServiceError(
                502,
                str(payload.get("code") or "recognize_error"),
                str(payload.get("message") or "识别服务拒绝请求"),
            )
        return _json(response)

    def create(self, files: list[tuple[str, bytes, str]]) -> dict:
        # files: (filename, content, content_type)
        multipart = [
            ("files", (name, data, ctype or "application/octet-stream"))
            for name, data, ctype in files
        ]
        return self._request("POST", "/internal/recognize/jobs", files=multipart)

    def get(self, job_id: str, params: dict | None = None) -> dict:
        kwargs = {} if not params else {"params": params}
        return self._request("GET", f"/internal/recognize/jobs/{job_id}", **kwargs)

    def cancel(self, job_id: str) -> dict:
        return self._request("DELETE", f"/internal/recognize/jobs/{job_id}")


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
        self.auto_succeed = True
        self.default_items: list[dict] | None = None
        self.matrix_version = "test-matrix"
        self.fail_with: tuple[str, str] | None = None
        self.created = 0

    def create(self, files: list[tuple[str, bytes, str]]) -> dict:
        self.created += 1
        job_id = f"prv-{self.created:04d}"
        self.uploads[job_id] = [(n, d, t) for n, d, t in files]
        if self.fail_with:
            code, message = self.fail_with
            job = {
                "job_id": job_id,
                "status": "failed",
                "error_code": code,
                "error_message": message,
                "items": [],
            }
        elif self.auto_succeed:
            job = {
                "job_id": job_id,
                "status": "succeeded",
                "matrix_version": self.matrix_version,
                "items": list(self.default_items or _default_items()),
            }
        else:
            job = {"job_id": job_id, "status": "queued", "items": []}
        self.jobs[job_id] = job
        return {"job_id": job_id, "status": job["status"]}

    def get(self, job_id: str) -> dict:
        job = self.jobs.get(job_id)
        if job is None:
            raise RecognizeServiceError(404, "provider_job_missing", "识别任务不存在")
        return dict(job)

    def cancel(self, job_id: str) -> dict:
        job = self.jobs.get(job_id)
        if job is None:
            raise RecognizeServiceError(404, "provider_job_missing", "识别任务不存在")
        job["status"] = "cancelled"
        return {"job_id": job_id, "status": "cancelled"}

    def finish(self, job_id: str, items: list[dict] | None = None, *, matrix_version=None) -> None:
        job = self.jobs[job_id]
        job["status"] = "succeeded"
        job["matrix_version"] = matrix_version or self.matrix_version
        job["items"] = list(items if items is not None else self.default_items or _default_items())

    def fail(self, job_id: str, code="recognize_failed", message="识别失败") -> None:
        job = self.jobs[job_id]
        job["status"] = "failed"
        job["error_code"] = code
        job["error_message"] = message


def _default_items() -> list[dict]:
    return [
        {
            "raw_text": "狂飙",
            "verdict": "一致",
            "matrix_title": "狂飙",
            "candidates": [{"title": "狂飙", "match": "exact"}],
            "page": 1,
            "row": 1,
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
