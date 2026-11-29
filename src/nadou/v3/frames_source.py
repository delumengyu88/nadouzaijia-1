"""Read a listing's source frame without writing to any COS bucket.

Looks at the destination store first (tests and already-copied keys), then an
optional local source directory, then a read-only GET against the W3 bucket
when NADOU_W3_COS_* is configured. The public CDN 帧URL is never used.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from nadou.config import get_settings
from nadou.v3.storage import storage


def fetch_source_frame(key: str | None) -> bytes | None:
    if not key:
        return None
    key = key.lstrip("/")
    store = storage()
    if store is not None:
        data = store.get(key)
        if data:
            return data
    settings = get_settings()
    root = (settings.w3_source_dir or "").strip()
    if root:
        path = (Path(root) / key).resolve()
        try:
            path.relative_to(Path(root).resolve())
        except ValueError:
            path = None
        if path is not None and path.is_file():
            return path.read_bytes()
    if settings.w3_cos_configured:
        return _cos_get(key)
    return None


def _cos_get(key: str) -> bytes | None:

    client = _cos_client()
    response = client.get(key)
    if response.status == 200 and response.body:
        return response.body
    return None


@lru_cache(maxsize=1)
def _cos_client():
    import httpx

    from nadou.cos_frames import CosObjectClient

    settings = get_settings()
    return CosObjectClient(
        settings.w3_cos_secret_id,
        settings.w3_cos_secret_key.get_secret_value(),
        settings.w3_cos_bucket,
        settings.w3_cos_region,
        timeout=httpx.Timeout(15.0, connect=5.0),
    )


def clear_source_client() -> None:
    _cos_client.cache_clear()
