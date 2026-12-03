import io

import pytest
from PIL import Image

from margin import images


def _jpeg(size, exif_orientation=None, color=(200, 30, 30)) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    kwargs = {}
    if exif_orientation:
        exif = Image.Exif()
        exif[0x0112] = exif_orientation
        kwargs["exif"] = exif
    img.save(buf, format="JPEG", **kwargs)
    return buf.getvalue()


def _size(data: bytes):
    return Image.open(io.BytesIO(data)).size


def test_exif_rotation_is_applied():
    # Orientation 6 = "rotate 90 degrees": a 300x100 stored image should come out 100x300.
    out = images.preprocess(_jpeg((300, 100), exif_orientation=6))
    assert _size(out) == (100, 300)


def test_downscale_longest_side():
    out = images.preprocess(_jpeg((4000, 2000)))
    assert _size(out) == (2048, 1024)


def test_small_image_not_upscaled():
    assert _size(images.preprocess(_jpeg((400, 300)))) == (400, 300)


def test_rgba_png_becomes_rgb_jpeg():
    buf = io.BytesIO()
    Image.new("RGBA", (50, 50), (0, 0, 0, 0)).save(buf, format="PNG")
    out = images.preprocess(buf.getvalue())
    assert Image.open(io.BytesIO(out)).mode == "RGB"


def test_garbage_raises():
    with pytest.raises(ValueError):
        images.preprocess(b"not an image")


def test_crop_dimensions_with_padding():
    img = Image.new("RGB", (1000, 500))
    c = images.crop(img, (0.2, 0.2, 0.4, 0.2), pad=0.0)
    assert c.size == (400, 100)
    padded = images.crop(img, (0.2, 0.2, 0.4, 0.2), pad=0.05)
    assert padded.size == (500, 150)  # +50px each side horizontally, +25px vertically


def test_crop_clamps_at_edges_and_never_empty():
    img = Image.new("RGB", (100, 100))
    assert images.crop(img, (0.0, 0.0, 0.5, 0.5), pad=0.1).size == (60, 60)
    assert min(images.crop(img, (0.5, 0.5, 0.0, 0.0), pad=0.0).size) >= 1
