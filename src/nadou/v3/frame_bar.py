"""Cut the capture tool's title bar off a hit screenshot.

Frames shot with the capture tool carry its window title bar across the top: the operator
name and device id on the left and six window buttons (sound, record, screenshot, minimize,
maximize, close) on the right. Users must not see it. The bar height varies by a few pixels
and some platforms have no bar at all, so a fixed crop is wrong. This module finds the bar
instead:

1. Template-match the button cluster (``assets/capture_bar_buttons.png``) in the top-right
   corner with normalized cross-correlation. Threshold ``SCORE_MIN``. The template is tried at
   the scales the frame sizes imply (1200 px captures as they are, 960 px exports shrunk).
2. In the button columns, the strongest row-to-row colour change below the template is the
   bottom edge of the bar. No sharp edge: template top + 41 px (scaled).
3. The crop height is capped, so a wrong match can never eat the picture.

Everything here is best effort. No bar found, numpy missing, a broken image, any exception:
the input comes back unchanged. Producing the image must never fail because of the crop.

Also here: the in-memory cache for processed shots, the ETag helper and the shot renderer
(crop + 「飞刀帮」 watermark).
"""

from __future__ import annotations

import hashlib
import io
import logging
import math
import threading
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path

from PIL import Image

log = logging.getLogger(__name__)

# Bump when detection, crop, watermark or blur output changes: it is part of every cache key
# and ETag, so clients and the server cache never serve the old rendering.
PROCESS_VERSION = "fb1"

SCORE_MIN = 0.5  # normalized cross-correlation needed at full resolution
COARSE_MIN = 0.35  # looser gate on the half-resolution pass
GOOD_ENOUGH = 0.8  # stop trying other scales
FALLBACK_OFFSET = 41  # bar bottom = template top + 41 px at 1200 px width
# The buttons sit in the window's top-right corner: at most 16 px down and 70 px in from the
# right edge (measured 0-7 and 4-44 on real frames, at template scale 1). A look-alike icon
# row elsewhere, e.g. a website's menu, is not a title bar.
MAX_TOP = 16
MAX_RIGHT_GAP = 70
REFERENCE_WIDTHS = (1200, 1208, 1280)  # capture window widths; frames may be shrunk from these
SCALE_RANGE = (0.45, 1.3)  # the tool window is 1200-1650 px wide on screen; frames are shrunk
SCALE_STEP = 1.025  # matching tolerates about +-2 % scale error
MIN_WIDTH, MIN_HEIGHT = 500, 200
MAX_CROP_RATIO = 0.10  # never crop more than 10 % of the height ...
MAX_CROP_PX = 70  # ... or 70 px at scale 1
MIN_STD = 4.0  # grey levels: windows flatter than this cannot hold the buttons
EDGE_DELTA = 15  # colour change that counts as an edge pixel
EDGE_SHARE = 0.5  # share of button columns that must show it
SHOT_QUALITY = 88
MARK_WIDTH = 600  # watermark is drawn at the old export's width, then scaled with the image

TEMPLATE_PATH = Path(__file__).resolve().parent.parent / "assets" / "capture_bar_buttons.png"


# ------------------------------------------------------------------ detection


@lru_cache(maxsize=1)
def _template() -> Image.Image:
    with Image.open(TEMPLATE_PATH) as image:
        return image.convert("L")


def _scales(width: int) -> list[float]:
    """Likely scales first (frame width over the usual window widths), then a sweep."""
    found: list[float] = []

    def add(s: float) -> None:
        if SCALE_RANGE[0] <= s <= SCALE_RANGE[1] and all(abs(s - t) > 0.012 for t in found):
            found.append(s)

    for s in (1.0, *(width / ref for ref in REFERENCE_WIDTHS)):
        add(s)
    s = SCALE_RANGE[0]
    while s <= SCALE_RANGE[1]:
        add(s)
        s *= SCALE_STEP
    return found


def _ncc(np, img, tpl):
    """Normalized cross-correlation of ``tpl`` over ``img`` (valid positions only)."""
    ih, iw = img.shape
    th, tw = tpl.shape
    if ih < th or iw < tw:
        return None
    t = tpl - tpl.mean()
    tn = float(np.sqrt((t * t).sum()))
    if tn < 1e-6:
        return None
    shape = (ih, iw)
    corr = np.fft.irfft2(np.fft.rfft2(img, shape) * np.fft.rfft2(t[::-1, ::-1], shape), shape)
    corr = corr[th - 1 :, tw - 1 :]

    def window_sum(a):
        s = np.zeros((a.shape[0] + 1, a.shape[1] + 1))
        s[1:, 1:] = a.cumsum(0).cumsum(1)
        return s[th:, tw:] - s[:-th, tw:] - s[th:, :-tw] + s[:-th, :-tw]

    img64 = img.astype(np.float64)
    var = window_sum(img64 * img64) - window_sum(img64) ** 2 / (th * tw)
    flat = var < MIN_STD**2 * th * tw  # a flat patch correlates with anything, by rounding noise
    var[flat] = 1.0
    score = corr / (np.sqrt(var) * tn + 1e-9)
    score[flat] = 0.0
    return score


def _peak(np, m):
    i = np.unravel_index(int(np.argmax(m)), m.shape)
    return float(m[i]), int(i[0]), int(i[1])


def _match(np, image: Image.Image, scale: float):
    """(score, top, left, template_w, template_h) of the best button-cluster match, or None."""
    w, h = image.size
    template = _template()
    tw, th = max(8, round(template.width * scale)), max(4, round(template.height * scale))
    rows = min(h, math.ceil((MAX_TOP + template.height + 4) * scale))
    x0 = max(0, w - math.ceil((template.width + MAX_RIGHT_GAP + 4) * scale))
    region = image.crop((x0, 0, w, rows)).convert("L")
    tpl = template if scale == 1.0 else template.resize((tw, th), Image.Resampling.LANCZOS)
    if region.width < tw or region.height < th:
        return None
    # coarse pass at half resolution finds the place cheaply ...
    coarse = _ncc(
        np,
        np.asarray(region.reduce(2), dtype=np.float32),
        np.asarray(tpl.reduce(2), dtype=np.float32),
    )
    if coarse is None:
        return None
    score, cy, cx = _peak(np, coarse)
    if score < COARSE_MIN:
        return None
    # ... and the full-resolution pass around it confirms and pins the position.
    ya, xa = max(0, 2 * cy - 4), max(0, 2 * cx - 4)
    yb, xb = min(region.height, 2 * cy + th + 6), min(region.width, 2 * cx + tw + 6)
    fine = _ncc(
        np,
        np.asarray(region.crop((xa, ya, xb, yb)), dtype=np.float32),
        np.asarray(tpl, dtype=np.float32),
    )
    if fine is None:
        return None
    score, fy, fx = _peak(np, fine)
    return score, ya + fy, x0 + xa + fx, tw, th


def _bottom_edge(np, image: Image.Image, top: int, left: int, tw: int, th: int, scale: float):
    """Row just below the bar: strongest sustained colour change in the button columns."""
    w, h = image.size
    lo = top + th - 2
    hi = min(h - 3, top + th + round(30 * scale))
    if hi <= lo:
        return None
    strip = np.asarray(image.crop((0, top, w, hi + 2)).convert("RGB"), dtype=np.int16)
    d = np.abs(strip[2:] - strip[:-2]).max(axis=2)  # d[k]: row k+2 against row k
    c0, c1 = left + 5, min(w - 5, left + tw - 5)
    if c1 <= c0:
        return None
    best_share, best_y = 0.0, None
    for y in range(lo, hi):
        share = float((d[y - 1 - top, c0:c1] > EDGE_DELTA).mean())
        if share > best_share:
            best_share, best_y = share, y
    if best_y is not None and best_share >= EDGE_SHARE:
        return best_y + 1
    return None


def detect_bar_bottom(image: Image.Image) -> int | None:
    """Pixel row where the content starts, None for "no bar". Raises when it cannot tell."""
    import numpy as np  # noqa: PLC0415 - kept out of import time, see the module docstring

    w, h = image.size
    if w < MIN_WIDTH or h < MIN_HEIGHT:
        return None
    best = None
    for scale in _scales(w):
        hit = _match(np, image, scale)
        if hit is not None and (best is None or hit[0] > best[0][0]):
            best = (hit, scale)
        if best is not None and best[0][0] >= GOOD_ENOUGH:
            break
    if best is not None and best[0][0] < GOOD_ENOUGH:  # polish the scale around the peak
        for scale in (best[1] * 0.99, best[1] * 1.01):
            hit = _match(np, image, scale)
            if hit is not None and hit[0] > best[0][0]:
                best = (hit, scale)
    if best is None or best[0][0] < SCORE_MIN:
        return None
    (_score, top, left, tw, th), scale = best
    cap = min(round(MAX_CROP_RATIO * h), round(MAX_CROP_PX * scale))
    bottom = _bottom_edge(np, image, top, left, tw, th, scale)
    if bottom is None or bottom > cap:
        bottom = top + round(FALLBACK_OFFSET * scale)
    bottom = min(bottom, cap)
    return bottom if bottom > 0 else None


def find_bar_bottom(image: Image.Image) -> int | None:
    """``detect_bar_bottom`` that treats any failure as "no bar"."""
    try:
        return detect_bar_bottom(image)
    except Exception:  # noqa: BLE001 - the crop is optional, the picture is not
        log.warning("title bar detection failed", exc_info=True)
        return None


# ------------------------------------------------------------------ memo + crop


class _Memo:
    """Detection result per image digest, so the same frame is only analysed once."""

    def __init__(self, size: int = 20000) -> None:
        self.size = size
        self._data: OrderedDict[str, int] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> int | None:
        with self._lock:
            value = self._data.get(key)
            if value is not None:
                self._data.move_to_end(key)
            return value

    def put(self, key: str, value: int) -> None:
        with self._lock:
            self._data[key] = value
            self._data.move_to_end(key)
            while len(self._data) > self.size:
                self._data.popitem(last=False)


_memo = _Memo()


def digest(raw: bytes) -> str:
    return hashlib.blake2b(raw, digest_size=12).hexdigest()


def crop_bar(image: Image.Image, memo_key: str | None = None) -> Image.Image:
    """The image without its title bar; the same object when there is none. Never raises."""
    try:
        bottom = _memo.get(memo_key) if memo_key else None
        if bottom is None:
            bottom = detect_bar_bottom(image) or 0
            if memo_key:  # only a real answer is remembered, never a failure
                _memo.put(memo_key, bottom)
        if 0 < bottom < image.height - 8:
            return image.crop((0, bottom, image.width, image.height))
    except Exception:  # noqa: BLE001
        log.warning("title bar crop failed", exc_info=True)
    return image


def crop_title_bar(raw: bytes) -> bytes:
    """JPEG bytes without the bar, or ``raw`` itself when there is no bar or anything fails."""
    try:
        with Image.open(io.BytesIO(raw)) as src:
            image = src.convert("RGB")
        cropped = crop_bar(image, digest(raw))
        if cropped is image:
            return raw
        out = io.BytesIO()
        cropped.save(out, "JPEG", quality=SHOT_QUALITY, optimize=True)
        return out.getvalue()
    except Exception:  # noqa: BLE001
        return raw


# ------------------------------------------------------------------ watermark + shot


def watermark(image: Image.Image) -> None:
    """The old API's corner mark (bottom right, semi-transparent), in place. Never raises."""
    try:
        from nadou.frames import FrameImage  # noqa: PLC0415 - frames imports this module

        FrameImage.watermark(image)
    except Exception:  # noqa: BLE001
        log.warning("watermark failed", exc_info=True)


def watermark_scaled(image: Image.Image) -> Image.Image:
    """Watermark as the 600 px wide old export draws it, then let the caller shrink it."""
    try:
        if image.width > MARK_WIDTH:
            height = max(1, round(image.height * MARK_WIDTH / image.width))
            image = image.resize((MARK_WIDTH, height), Image.Resampling.LANCZOS)
        watermark(image)
    except Exception:  # noqa: BLE001
        log.warning("scaled watermark failed", exc_info=True)
    return image


def shot_jpeg(raw: bytes) -> bytes:
    """Unlocked screenshot: bar cut off, watermark on, full size. ``raw`` when undecodable."""
    try:
        with Image.open(io.BytesIO(raw)) as src:
            image = src.convert("RGB")
        image = crop_bar(image, digest(raw))
        watermark(image)
        out = io.BytesIO()
        image.save(out, "JPEG", quality=SHOT_QUALITY, optimize=True)
        return out.getvalue()
    except Exception:  # noqa: BLE001
        log.warning("shot rendering failed, sending the original", exc_info=True)
        return raw


# ------------------------------------------------------------------ cache + ETag


class ByteCache:
    """Thread-safe in-memory LRU bounded by total bytes. Lives and dies with the process."""

    def __init__(self, max_bytes: int) -> None:
        self.max_bytes = max_bytes
        self._data: OrderedDict[str, bytes] = OrderedDict()
        self._size = 0
        self._lock = threading.Lock()

    def get(self, key: str) -> bytes | None:
        with self._lock:
            value = self._data.get(key)
            if value is not None:
                self._data.move_to_end(key)
            return value

    def put(self, key: str, value: bytes) -> None:
        if self.max_bytes <= 0 or len(value) > self.max_bytes // 4:
            return
        with self._lock:
            old = self._data.pop(key, None)
            if old is not None:
                self._size -= len(old)
            self._data[key] = value
            self._size += len(value)
            while self._size > self.max_bytes and self._data:
                _key, dropped = self._data.popitem(last=False)
                self._size -= len(dropped)

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {"entries": len(self._data), "bytes": self._size, "max_bytes": self.max_bytes}


_cache: ByteCache | None = None
_cache_lock = threading.Lock()


def frame_cache() -> ByteCache:
    """Processed screenshots, ``NADOU_FRAME_CACHE_MB`` per web worker (0 = off)."""
    global _cache
    with _cache_lock:
        if _cache is None:
            from nadou.config import get_settings  # noqa: PLC0415

            _cache = ByteCache(get_settings().frame_cache_mb * 1024 * 1024)
        return _cache


def reset_cache() -> None:
    global _cache
    with _cache_lock:
        _cache = None


def etag(*parts: object) -> str:
    """Strong ETag from the original's key and the processing version, not from the bytes.

    It can be answered (304) before the original is fetched, and any change to the original
    key, the blur settings or ``PROCESS_VERSION`` produces a different tag.
    """
    material = "\x1f".join(str(p) for p in (PROCESS_VERSION, *parts))
    return f'"{PROCESS_VERSION}-{hashlib.sha256(material.encode()).hexdigest()[:24]}"'


def etag_matches(header: str | None, tag: str) -> bool:
    if not header:
        return False
    wanted = tag.removeprefix("W/")
    return header.strip() == "*" or any(
        item.strip().removeprefix("W/") == wanted for item in header.split(",")
    )


def media_type(data: bytes) -> str:
    """Content-Type from the bytes themselves (the originals are JPEG, but not guaranteed)."""
    if data[:2] == b"\xff\xd8":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return "image/jpeg"
