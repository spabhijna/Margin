"""Pillow helpers: clean up phone photos and cut out line crops."""

import io

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_SIDE = 2048


def preprocess(data: bytes) -> bytes:
    """Fix EXIF rotation, force RGB, downscale to MAX_SIDE, return JPEG bytes.

    Bounding boxes are normalised, so they stay valid after the downscale. They are only
    valid for THIS output, which is why the API stores and serves it.
    """
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except (UnidentifiedImageError, OSError) as e:
        raise ValueError("not a readable image") from e
    img = ImageOps.exif_transpose(img)  # phones store rotation in EXIF, not in the pixels
    img = img.convert("RGB")
    if max(img.size) > MAX_SIDE:
        img.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)  # keeps aspect ratio
    return to_jpeg(img)


def to_jpeg(img: Image.Image, quality: int = 90) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def open_image(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data)).convert("RGB")


def crop(img: Image.Image, bbox: tuple[float, float, float, float], pad: float = 0.01) -> Image.Image:
    """Crop a normalised [x, y, w, h] box, grown by `pad` (fraction of the image) on each side."""
    x, y, w, h = bbox
    W, H = img.size
    left = max(0, round((x - pad) * W))
    top = max(0, round((y - pad) * H))
    right = min(W, round((x + w + pad) * W))
    bottom = min(H, round((y + h + pad) * H))
    # Guarantee a non-empty crop even for degenerate boxes.
    right = max(right, left + 1)
    bottom = max(bottom, top + 1)
    return img.crop((left, top, right, bottom))
