"""Private object storage for the new bucket: screenshots, blurred copies, deliverable PDFs.

``CosStorage`` signs requests itself (COS v5, same scheme as ``nadou.cos_frames``) and
hands out short-lived presigned GET URLs. ``LocalStorage`` is for development: no URL,
the API streams the bytes. ``MemoryStorage`` is for tests.
"""

import hashlib
import hmac
import time
from pathlib import Path
from urllib.parse import quote

import httpx

from nadou.config import get_settings


class StorageError(RuntimeError):
    pass


class MemoryStorage:
    def __init__(self, signed: bool = True) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.signed = signed

    def put(self, key: str, data: bytes, content_type: str) -> None:
        self.objects[key] = (data, content_type)

    def get(self, key: str) -> bytes | None:
        found = self.objects.get(key)
        return found[0] if found else None

    def delete(self, key: str) -> None:
        self.objects.pop(key, None)

    def url(self, key: str, ttl: int, filename: str | None = None) -> str | None:
        if not self.signed or key not in self.objects:
            return None
        return f"https://memory.invalid/{quote(key)}?ttl={ttl}"


class LocalStorage:
    def __init__(self, root: str) -> None:
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root.resolve() not in path.parents:
            raise StorageError("bad key")
        return path

    def put(self, key: str, data: bytes, content_type: str) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)

    def get(self, key: str) -> bytes | None:
        path = self._path(key)
        return path.read_bytes() if path.is_file() else None

    def delete(self, key: str) -> None:
        path = self._path(key)
        if path.is_file():
            path.unlink()

    def url(self, key: str, ttl: int, filename: str | None = None) -> str | None:
        return None


class CosStorage:
    def __init__(
        self,
        secret_id: str,
        secret_key: str,
        bucket: str,
        region: str,
        *,
        transport: httpx.BaseTransport | None = None,
        now=time.time,
    ) -> None:
        self._id = secret_id
        self._key = secret_key
        self.host = f"{bucket}.cos.{region}.myqcloud.com"
        self._now = now
        self._http = httpx.Client(timeout=httpx.Timeout(10.0, connect=3.0), transport=transport)

    def _sign(self, method: str, path: str, ttl: int, params: dict[str, str] | None = None) -> str:
        start = int(self._now()) - 30
        key_time = f"{start};{start + ttl}"
        sign_key = hmac.new(self._key.encode(), key_time.encode(), hashlib.sha1).hexdigest()
        params = params or {}
        names = sorted(k.lower() for k in params)
        param_string = "&".join(
            f"{quote(k.lower(), safe='')}={quote(params[k], safe='')}" for k in sorted(params)
        )
        headers = f"host={quote(self.host, safe='')}"
        http_string = f"{method.lower()}\n{path}\n{param_string}\n{headers}\n"
        digest = hashlib.sha1(http_string.encode()).hexdigest()
        to_sign = f"sha1\n{key_time}\n{digest}\n"
        signature = hmac.new(sign_key.encode(), to_sign.encode(), hashlib.sha1).hexdigest()
        return (
            f"q-sign-algorithm=sha1&q-ak={self._id}&q-sign-time={key_time}"
            f"&q-key-time={key_time}&q-header-list=host&q-url-param-list={';'.join(names)}"
            f"&q-signature={signature}"
        )

    def put(self, key: str, data: bytes, content_type: str) -> None:
        path = "/" + key.lstrip("/")
        headers = {
            "Host": self.host,
            "Authorization": self._sign("put", path, 600),
            "Content-Type": content_type,
        }
        response = self._http.put(
            f"https://{self.host}{quote(path)}", content=data, headers=headers
        )
        if response.status_code != 200:
            raise StorageError(f"put {response.status_code}")

    def get(self, key: str) -> bytes | None:
        path = "/" + key.lstrip("/")
        headers = {"Host": self.host, "Authorization": self._sign("get", path, 600)}
        response = self._http.get(f"https://{self.host}{quote(path)}", headers=headers)
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise StorageError(f"get {response.status_code}")
        return response.content

    def url(self, key: str, ttl: int, filename: str | None = None) -> str | None:
        path = "/" + key.lstrip("/")
        params = {}
        if filename:
            params["response-content-disposition"] = "attachment; filename*=UTF-8''" + quote(
                filename, safe=""
            )
        auth = self._sign("get", path, ttl, params)
        query = auth
        if params:
            query += "&" + "&".join(f"{k}={quote(v, safe='')}" for k, v in params.items())
        return f"https://{self.host}{quote(path)}?{query}"


_override = None


def set_storage(storage) -> None:
    """Tests and the app factory inject a storage. None restores the configured one."""
    global _override
    _override = storage


def storage():
    if _override is not None:
        return _override
    s = get_settings()
    if s.v3_cos_configured:
        return CosStorage(
            s.v3_cos_secret_id,
            s.v3_cos_secret_key.get_secret_value(),
            s.v3_cos_bucket,
            s.v3_cos_region,
        )
    return LocalStorage(s.v3_local_storage_dir)
