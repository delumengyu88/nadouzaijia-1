"""Capture-tool title bar: detection, crop, watermark, cache and the image route."""

import io
import json
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from nadou.frames import FrameImage
from nadou.v3 import clue_shots, frame_bar, samples
from nadou.v3.frames_copy import blurred, copy_frames
from nadou.v3.ingest import MatrixImporter
from nadou.v3.models import Listing
from tests.test_v3 import _beans, _search, env, v3_env  # noqa: F401,F811

FIXTURES = Path(__file__).parent / "fixtures" / "frame_bar"
# (file, size, bar bottom measured on the real frame before it was masked)
REAL_BARS = [("bar_1200.jpg", 45), ("bar_960.jpg", 35), ("bar_960_small.jpg", 27)]


@pytest.fixture(autouse=True)
def _fresh_memo():
    frame_bar._memo._data.clear()
    yield
    frame_bar._memo._data.clear()


def _jpeg(image: Image.Image, quality=92) -> bytes:
    out = io.BytesIO()
    image.save(out, "JPEG", quality=quality)
    return out.getvalue()


def _open(name: str) -> Image.Image:
    return Image.open(FIXTURES / name).convert("RGB")


def _flat(w=1200, h=600, color=(90, 110, 130)) -> Image.Image:
    return Image.new("RGB", (w, h), color)


def _with_bar(w=1200, h=600, bar=45, tall=False) -> Image.Image:
    """Flat picture with a drawn title bar: dark strip + the window buttons at the right."""
    image = _flat(w, h)
    ImageDraw.Draw(image).rectangle((0, 0, w, h if tall else bar - 1), fill=(20, 20, 24))
    buttons = Image.open(frame_bar.TEMPLATE_PATH).convert("RGB")
    image.paste(buttons, (w - 310, 4))
    return image


def _icon_row(w=1000, h=600) -> Image.Image:
    """A web page's header: six icons in a row, but 60 px down, not a window title bar."""
    image = _flat(w, h, (240, 240, 240))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 50, w, 100), fill=(20, 20, 24))
    for i in range(6):
        x = w - 330 + i * 50
        draw.rectangle((x, 62, x + 22, 84), outline=(230, 230, 230), width=3)
    return image


# ------------------------------------------------------------------ detection and crop


@pytest.mark.parametrize(("name", "bottom"), REAL_BARS)
def test_real_bar_is_cropped_at_its_bottom_edge(name, bottom):
    image = _open(name)
    assert frame_bar.find_bar_bottom(image) == bottom
    cropped = frame_bar.crop_bar(image)
    assert cropped.size == (image.width, image.height - bottom)
    # the window buttons were inside the cut part and are gone from what is left
    right = (image.width - 310, 0, image.width, bottom)
    assert image.crop(right).convert("L").getextrema()[1] > 150
    assert (
        cropped.crop((cropped.width - 310, 0, cropped.width, 40)).convert("L").getextrema()[1] < 90
    )


def test_crop_title_bar_returns_a_smaller_jpeg_for_a_bar_image():
    raw = (FIXTURES / "bar_1200.jpg").read_bytes()
    out = frame_bar.crop_title_bar(raw)
    assert out != raw and out[:2] == b"\xff\xd8"
    assert Image.open(io.BytesIO(out)).size == (1200, 600 - 45)


def test_synthetic_bar_with_sharp_edge_and_without_edge():
    assert frame_bar.find_bar_bottom(_with_bar(bar=45)) == 45
    # no edge at all below the buttons: template top + 41 px, and never more than the cap
    no_edge = frame_bar.find_bar_bottom(_with_bar(tall=True))
    assert no_edge == 4 + frame_bar.FALLBACK_OFFSET


def test_crop_height_is_capped():
    image = _with_bar(w=1200, h=300, bar=45)  # 10 % of 300 px is 30 px
    assert frame_bar.find_bar_bottom(image) == 30


@pytest.mark.parametrize(
    "image",
    [
        _flat(),
        _flat(1200, 600, (20, 20, 24)),
        _icon_row(),  # same kind of icons, wrong place
        _flat(324, 720),  # phone screenshot
        _flat(1200, 120),  # too short to hold a bar plus a picture
    ],
    ids=["plain", "dark", "icon-row-elsewhere", "phone", "short"],
)
def test_pictures_without_a_bar_keep_their_size(image):
    assert frame_bar.find_bar_bottom(image) is None
    assert frame_bar.crop_bar(image) is image
    raw = _jpeg(image)
    assert frame_bar.crop_title_bar(raw) == raw  # the very same bytes


def test_a_frame_that_is_mostly_black_at_the_top_is_left_alone():
    image = _flat()
    ImageDraw.Draw(image).rectangle((0, 0, 1200, 40), fill=(0, 0, 0))
    assert frame_bar.find_bar_bottom(image) is None


def test_any_exception_returns_the_original(monkeypatch):
    raw = (FIXTURES / "bar_1200.jpg").read_bytes()

    def boom(*_a, **_k):
        raise RuntimeError("matcher exploded")

    monkeypatch.setattr(frame_bar, "_match", boom)
    assert frame_bar.find_bar_bottom(_open("bar_1200.jpg")) is None
    assert frame_bar.crop_title_bar(raw) == raw
    image = _open("bar_1200.jpg")
    assert frame_bar.crop_bar(image) is image
    # the callers that embed the crop still produce their pictures
    assert blurred(raw, 160, 4)[:2] == b"\xff\xd8"
    assert FrameImage.prepare(raw).jpeg[:2] == b"\xff\xd8"
    assert clue_shots.thumbnail(raw) is not None


def test_crop_failure_inside_crop_bar_is_swallowed(monkeypatch):
    monkeypatch.setattr(frame_bar, "detect_bar_bottom", lambda _img: 1 / 0)
    image = _open("bar_1200.jpg")
    assert frame_bar.crop_bar(image) is image


def test_missing_numpy_or_template_means_no_crop(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "numpy", None)  # `import numpy` now raises ImportError
    assert frame_bar.find_bar_bottom(_open("bar_1200.jpg")) is None
    monkeypatch.undo()
    frame_bar._template.cache_clear()
    monkeypatch.setattr(frame_bar, "TEMPLATE_PATH", Path("/nonexistent/template.png"))
    try:
        assert frame_bar.find_bar_bottom(_open("bar_1200.jpg")) is None
    finally:
        monkeypatch.undo()
        frame_bar._template.cache_clear()


def test_garbage_bytes_come_back_unchanged():
    assert frame_bar.crop_title_bar(b"not an image") == b"not an image"
    assert frame_bar.shot_jpeg(b"not an image") == b"not an image"
    assert blurred_or_none(b"not an image") is None


def blurred_or_none(raw):
    try:
        return blurred(raw, 160, 4)
    except Exception:  # noqa: BLE001 - blurred() has always raised on garbage
        return None


# ------------------------------------------------------------------ watermark


def _mark_region(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data)).convert("RGB")
    x0, y0, x1, y1 = FrameImage.mark_box(image.width, image.height)
    return image.crop((x0, y0, x1, y1))


def _spread(region: Image.Image) -> int:
    low, high = region.convert("L").getextrema()
    return high - low


def test_shot_is_cropped_and_watermarked_bottom_right():
    shot = frame_bar.shot_jpeg(_jpeg(_with_bar()))
    image = Image.open(io.BytesIO(shot))
    assert image.size == (1200, 600 - 45)
    assert _spread(_mark_region(shot)) > 40  # light text on the flat grey picture
    # the rest of the picture is untouched: no mark in the opposite corner
    assert _spread(image.crop((0, 0, 200, 60)).convert("RGB")) < 10


def test_shot_without_a_bar_keeps_its_size_and_still_gets_the_mark():
    shot = frame_bar.shot_jpeg(_jpeg(_flat()))
    assert Image.open(io.BytesIO(shot)).size == (1200, 600)
    assert _spread(_mark_region(shot)) > 40


def test_blur_is_cropped_and_has_no_watermark():
    raw = _jpeg(_with_bar())
    out = blurred(raw, 320, 3)
    image = Image.open(io.BytesIO(out))
    assert image.size == (320, round((600 - 45) * 320 / 1200))
    x0, y0, x1, y1 = FrameImage.mark_box(image.width, image.height)
    assert _spread(image.crop((x0, y0, x1, y1)).convert("RGB")) < 10
    # not even a trace of the dark bar at the top
    assert image.convert("L").getextrema()[0] > 80


def test_shot_watermark_failure_still_returns_the_cropped_picture(monkeypatch):
    monkeypatch.setattr(FrameImage, "watermark", staticmethod(lambda _i: 1 / 0))
    shot = frame_bar.shot_jpeg(_jpeg(_with_bar()))
    assert Image.open(io.BytesIO(shot)).size == (1200, 600 - 45)


def test_legacy_frame_image_crops_before_it_resizes():
    raw = (FIXTURES / "bar_1200.jpg").read_bytes()
    prepared = FrameImage.prepare(raw)
    assert (prepared.width, prepared.height) == (600, round((600 - 45) * 600 / 1200))
    assert FrameImage.blurred(raw).height == prepared.height
    plain = FrameImage.prepare(_jpeg(_flat()))
    assert (plain.width, plain.height) == (600, 300)


def test_clue_thumbnail_is_cropped_and_follows_the_old_export_watermark():
    thumb = clue_shots.thumbnail(_jpeg(_with_bar()))
    assert thumb is not None and thumb.width == 240
    assert thumb.height == round((600 - 45) * 240 / 1200)
    image = Image.open(io.BytesIO(thumb.data)).convert("RGB")
    corner = image.crop((image.width - 70, image.height - 22, image.width, image.height))
    assert _spread(corner) > 25
    plain = clue_shots.thumbnail(_jpeg(_flat()))
    assert (plain.width, plain.height) == (240, 120)


def test_copy_frames_stores_the_cropped_original_and_blur(session, clock):
    from nadou.v3.storage import MemoryStorage

    matrix, manifest, frames, tasks = samples.build(clock)
    MatrixImporter(session, clock).run(matrix, manifest, tasks=tasks)
    store = MemoryStorage()
    bar = _jpeg(_with_bar())
    copy_frames(session, store, lambda _key: bar, clock)
    row = session.query(Listing).filter(Listing.shot_key.is_not(None)).first()
    assert Image.open(io.BytesIO(store.get(row.shot_key))).size == (1200, 600 - 45)
    assert Image.open(io.BytesIO(store.get(row.blur_key))).convert("L").getextrema()[0] > 80


# ------------------------------------------------------------------ cache and ETag


def test_byte_cache_is_a_bounded_lru():
    cache = frame_bar.ByteCache(1000)
    for i in range(8):
        cache.put(f"k{i}", b"x" * 200)
    assert cache.stats()["bytes"] <= 1000
    assert cache.get("k0") is None and cache.get("k7") is not None
    cache.get("k4")  # most recently used now
    cache.put("k8", b"x" * 200)
    cache.put("k9", b"x" * 200)
    assert cache.get("k4") is not None
    cache.put("huge", b"x" * 900)  # over a quarter of the budget: not worth keeping
    assert cache.get("huge") is None
    assert frame_bar.ByteCache(0).stats()["max_bytes"] == 0
    off = frame_bar.ByteCache(0)
    off.put("a", b"1")
    assert off.get("a") is None


def test_etag_follows_key_and_version(monkeypatch):
    a = frame_bar.etag("shot", "k1", "")
    assert a == frame_bar.etag("shot", "k1", "")
    assert a != frame_bar.etag("shot", "k2", "") != frame_bar.etag("blur", "k1", "")
    monkeypatch.setattr(frame_bar, "PROCESS_VERSION", "fb999")
    assert frame_bar.etag("shot", "k1", "") != a
    assert frame_bar.etag_matches(f'W/{a}, "other"', a)
    assert frame_bar.etag_matches("*", a) and not frame_bar.etag_matches(None, a)


def test_media_type_comes_from_the_bytes():
    assert frame_bar.media_type(b"\xff\xd8\xff") == "image/jpeg"
    assert frame_bar.media_type(b"\x89PNG\r\n\x1a\n....") == "image/png"
    assert frame_bar.media_type(b"RIFF\0\0\0\0WEBPVP8 ") == "image/webp"
    assert frame_bar.media_type(b"junk") == "image/jpeg"


# ------------------------------------------------------------------ the route


def _source_frame_listing(env):  # noqa: F811
    """An unlocked listing whose picture is read from its source key, as in production."""
    matrix, manifest, frames, tasks = samples.build(env.clock.now)
    index = samples.frames_index(env.clock.now)
    for key, data in frames.items():
        env.store.put(key, data, "image/jpeg")
    MatrixImporter(env.session, env.clock.now).run(
        matrix, manifest, tasks=tasks, frames_index=index
    )
    env.session.commit()
    user, headers = env.user()
    found = _search(env, headers, ["狂飙"])
    item = found["results"][0]["programs"][0]["listings"][0]
    _beans(env, user, 1)
    unlocked = env.client.post(
        "/api/v3/unlock",
        json={"programs": ["狂飙"], "search_id": found["search_id"], "request_id": "req-fb-1"},
        headers=headers,
    )
    assert unlocked.status_code == 200, unlocked.text
    row = env.session.get(Listing, item["listing_id"])
    return row, headers


def test_image_route_crops_marks_caches_and_revalidates(env, monkeypatch):  # noqa: F811
    frame_bar.reset_cache()
    row, headers = _source_frame_listing(env)
    env.store.put(row.source_frame_key, _jpeg(_with_bar()), "image/jpeg")
    url = f"/api/v3/listings/{row.id}/image"

    shot = env.client.get(url, params={"variant": "shot"}, headers=headers)
    assert shot.status_code == 200
    assert shot.headers["content-type"] == "image/jpeg"
    assert shot.headers["cache-control"] == "private, no-cache"
    tag = shot.headers["etag"]
    assert tag.startswith('"' + frame_bar.PROCESS_VERSION)
    assert Image.open(io.BytesIO(shot.content)).size == (1200, 600 - 45)
    assert _spread(_mark_region(shot.content)) > 40

    blur = env.client.get(url, params={"variant": "blur"}, headers=headers)
    assert blur.status_code == 200 and blur.headers["etag"] != tag
    blur_image = Image.open(io.BytesIO(blur.content))
    assert blur_image.convert("L").getextrema()[0] > 80  # bar is gone from the thumb too
    x0, y0, x1, y1 = FrameImage.mark_box(blur_image.width, blur_image.height)
    assert _spread(blur_image.crop((x0, y0, x1, y1)).convert("RGB")) < 10

    # second request: served from the cache, original not fetched, not rendered again
    calls = []
    monkeypatch.setattr(frame_bar, "shot_jpeg", lambda raw: calls.append(1) or raw)
    monkeypatch.setattr(
        "nadou.v3.api.fetch_source_frame", lambda _k: pytest.fail("cache miss fetched the source")
    )
    again = env.client.get(url, params={"variant": "shot"}, headers=headers)
    assert again.status_code == 200 and again.content == shot.content and not calls

    # conditional request: 304 with the same validators, still behind the unlock check
    cond = env.client.get(
        url, params={"variant": "shot"}, headers={**headers, "If-None-Match": tag}
    )
    assert cond.status_code == 304 and cond.headers["etag"] == tag and cond.content == b""
    other_user, other_headers = env.user("openid-other")
    denied = env.client.get(
        url, params={"variant": "shot"}, headers={**other_headers, "If-None-Match": tag}
    )
    assert denied.status_code == 403

    # a new processing version: the old validator no longer matches, the cache is bypassed
    monkeypatch.undo()
    monkeypatch.setattr(frame_bar, "PROCESS_VERSION", "fb999")
    fresh = env.client.get(
        url, params={"variant": "shot"}, headers={**headers, "If-None-Match": tag}
    )
    assert fresh.status_code == 200 and fresh.headers["etag"] != tag
    frame_bar.reset_cache()


def test_image_route_never_fails_on_an_undecodable_original(env):  # noqa: F811
    frame_bar.reset_cache()
    row, headers = _source_frame_listing(env)
    env.store.put(row.source_frame_key, b"\xff\xd8 broken jpeg", "image/jpeg")
    shot = env.client.get(f"/api/v3/listings/{row.id}/image?variant=shot", headers=headers)
    assert shot.status_code == 200 and shot.content == b"\xff\xd8 broken jpeg"
    frame_bar.reset_cache()


def test_listing_urls_carry_the_processing_version(env):  # noqa: F811
    row, headers = _source_frame_listing(env)
    body = env.client.get(f"/api/v3/listings/{row.id}", headers=headers).json()
    assert body["image_url"].endswith(f"variant=shot&v={frame_bar.PROCESS_VERSION}")
    assert body["thumb_url"].endswith(f"variant=blur&v={frame_bar.PROCESS_VERSION}")
    assert json.dumps(body).count("cos.") == 0
