"""A single generic server-side blurred thumbnail. No text, platform or province."""

from functools import lru_cache
from io import BytesIO

from PIL import Image, ImageDraw, ImageFilter

PLACEHOLDER_BLUR_PATH = "/api/v3/media/placeholder-blur"


@lru_cache(maxsize=1)
def placeholder_blur_jpeg() -> bytes:
    image = Image.new("RGB", (360, 200), (46, 52, 62))
    draw = ImageDraw.Draw(image)
    draw.ellipse((-60, -40, 230, 190), fill=(72, 92, 112))
    draw.ellipse((120, 10, 430, 250), fill=(88, 68, 98))
    draw.rectangle((0, 70, 360, 145), fill=(54, 64, 78))
    image = image.filter(ImageFilter.GaussianBlur(radius=28))
    buf = BytesIO()
    image.save(buf, "JPEG", quality=70)
    return buf.getvalue()
