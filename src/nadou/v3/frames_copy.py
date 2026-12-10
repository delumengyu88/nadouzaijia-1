"""Copy hit screenshots from W2's COS export into the new private bucket.

For each listing that has a source key and no copy yet:
``shot/<listing_id>.jpg`` is the original (shown only after unlock, via a signed URL);
``blur/<listing_id>.jpg`` is a small, lightly blurred copy for locked results.
Failures are recorded on the listing and retried on the next run.
"""

import hashlib
import io
from collections.abc import Callable
from datetime import datetime

from PIL import Image, ImageFilter
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from nadou.v3 import frame_bar
from nadou.v3.models import Listing
from nadou.v3.policy import ConfigStore

SourceFetch = Callable[[str], bytes | None]


def blurred(raw: bytes, width: int, radius: float) -> bytes:
    with Image.open(io.BytesIO(raw)) as image:
        image = frame_bar.crop_bar(image.convert("RGB"), frame_bar.digest(raw))
        if image.width > width:
            height = max(1, round(image.height * width / image.width))
            image = image.resize((width, height), Image.Resampling.BILINEAR)
        image = image.filter(ImageFilter.GaussianBlur(radius))
        out = io.BytesIO()
        image.save(out, "JPEG", quality=70, optimize=True)
        return out.getvalue()


def normalized_jpeg(raw: bytes) -> bytes:
    with Image.open(io.BytesIO(raw)) as image:
        image.load()
        if image.format == "JPEG":
            return raw
        out = io.BytesIO()
        image.convert("RGB").save(out, "JPEG", quality=88)
        return out.getvalue()


def copy_frames(
    session: Session,
    store,
    fetch: SourceFetch,
    now: datetime,
    *,
    limit: int = 500,
    retry_failed: bool = False,
) -> dict[str, int]:
    data = ConfigStore.get(session, "data")
    query = select(Listing).where(Listing.source_frame_key.is_not(None), Listing.shot_key.is_(None))
    if not retry_failed:
        query = query.where(or_(Listing.frame_error.is_(None), Listing.frame_error == ""))
    rows = session.scalars(query.order_by(Listing.ingested_at).limit(limit)).all()
    result = {"copied": 0, "missing": 0, "failed": 0}
    for row in rows:
        try:
            raw = fetch(row.source_frame_key)
            if raw is None:
                row.frame_error = "missing"
                result["missing"] += 1
                continue
            original = frame_bar.crop_title_bar(normalized_jpeg(raw))
            small = blurred(original, data["blur_width"], data["blur_radius"])
            shot_key, blur_key = f"shot/{row.id}.jpg", f"blur/{row.id}.jpg"
            store.put(shot_key, original, "image/jpeg")
            store.put(blur_key, small, "image/jpeg")
            row.shot_key, row.blur_key = shot_key, blur_key
            row.shot_sha256 = hashlib.sha256(original).hexdigest()
            row.frame_error = None
            result["copied"] += 1
        except Exception as exc:  # one bad object must not stop the batch
            row.frame_error = f"error: {type(exc).__name__}"[:200]
            result["failed"] += 1
        finally:
            row.updated_at = now
    session.flush()
    return result
