"""Screenshot thumbnails for the 线索记录 xlsx export.

Each unlocked listing gets a small JPEG (about 240px wide). Images are fetched in
parallel with an overall deadline; a missing, broken or slow image never fails the
export, the row just says why there is no picture.
"""

from __future__ import annotations

import io
import logging
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass

from PIL import Image

from nadou.v3 import frame_bar

log = logging.getLogger(__name__)

THUMB_WIDTH = 240
THUMB_MAX_HEIGHT = 180
JPEG_QUALITY = 70
WORKERS = 8
DEADLINE_SECONDS = 25.0
MAX_IMAGES = 300

NO_SHOT = "无截图"
FAILED = "截图获取失败"
OVER_LIMIT = "截图过多未嵌入"


@dataclass(frozen=True)
class ShotSource:
    listing_id: str
    shot_key: str | None
    source_frame_key: str | None

    @property
    def has_shot(self) -> bool:
        return bool(self.shot_key or self.source_frame_key)


@dataclass(frozen=True)
class Thumb:
    data: bytes | None = None
    width: int = 0
    height: int = 0
    note: str = ""


def thumbnail(raw: bytes) -> Thumb | None:
    """Bar cut off, watermarked, shrunk to THUMB_WIDTH x THUMB_MAX_HEIGHT. None if no image."""
    try:
        with Image.open(io.BytesIO(raw)) as image:
            image.load()
            image = frame_bar.crop_bar(image.convert("RGB"), frame_bar.digest(raw))
            # Same mark the old export burns into clear frames, drawn at its 600 px scale.
            image = frame_bar.watermark_scaled(image)
            image.thumbnail((THUMB_WIDTH, THUMB_MAX_HEIGHT), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            image.save(out, "JPEG", quality=JPEG_QUALITY, optimize=True)
            return Thumb(out.getvalue(), image.width, image.height)
    except Exception:  # noqa: BLE001 - any undecodable bytes mean "no picture"
        return None


def fetch_thumbs(
    sources: Iterable[ShotSource],
    fetch: Callable[[ShotSource], bytes | None],
    *,
    workers: int = WORKERS,
    deadline: float = DEADLINE_SECONDS,
    max_images: int = MAX_IMAGES,
) -> dict[str, Thumb]:
    """listing_id -> Thumb. Never raises; failures become a note on the row."""
    out: dict[str, Thumb] = {}
    wanted: list[ShotSource] = []
    seen: set[str] = set()
    for s in sources:
        if s.listing_id in seen:
            continue
        seen.add(s.listing_id)
        if not s.has_shot:
            out[s.listing_id] = Thumb(note=NO_SHOT)
        elif len(wanted) >= max_images:
            out[s.listing_id] = Thumb(note=OVER_LIMIT)
        else:
            wanted.append(s)
    if not wanted:
        return out

    def one(s: ShotSource) -> Thumb:
        try:
            raw = fetch(s)
        except Exception as exc:  # noqa: BLE001 - storage errors must not fail the export
            log.warning("clue export: image fetch failed for %s: %s", s.listing_id, exc)
            return Thumb(note=FAILED)
        if not raw:
            return Thumb(note=NO_SHOT)
        return thumbnail(raw) or Thumb(note=FAILED)

    started = time.monotonic()
    pool = ThreadPoolExecutor(max_workers=max(1, min(workers, len(wanted))))
    try:
        futures = {pool.submit(one, s): s for s in wanted}
        done, pending = wait(futures, timeout=deadline)
        for future in done:
            out[futures[future].listing_id] = future.result()
        for future in pending:
            future.cancel()
            out[futures[future].listing_id] = Thumb(note=FAILED)
        if pending:
            log.warning(
                "clue export: %d of %d images over the %.0fs deadline",
                len(pending),
                len(wanted),
                deadline,
            )
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    log.info("clue export: %d images in %.1fs", len(wanted), time.monotonic() - started)
    return out
