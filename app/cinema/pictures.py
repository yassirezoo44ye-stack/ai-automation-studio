"""Checks and re-encodes pictures that people upload for their scenes."""
from __future__ import annotations

import io
import threading

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_PIXELS = 25_000_000
LONG_SIDE = 1600          # a 720p shot with room for camera moves
_ONE = threading.Lock()   # a decoded photo needs up to 75 MB; a small server takes one at a time


class BadPicture(ValueError):
    pass


def prepare(data: bytes) -> bytes:
    """A clean JPEG: right way up, no metadata (photos can carry a location), bounded size."""
    with _ONE:
        try:
            with Image.open(io.BytesIO(data), formats=("JPEG", "PNG", "WEBP")) as img:
                if img.width * img.height > MAX_PIXELS:
                    raise BadPicture("The picture has too many pixels (25 million at most).")
                if min(img.size) < 256:
                    raise BadPicture("The picture is too small (256 pixels at least).")
                img = ImageOps.exif_transpose(img)
                img.thumbnail((LONG_SIDE, LONG_SIDE), Image.LANCZOS)
                flat = Image.new("RGB", img.size, (0, 0, 0))
                flat.paste(img, mask=img.convert("RGBA").getchannel("A") if "A" in img.getbands() or "transparency" in img.info else None)
        except BadPicture:
            raise
        except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            raise BadPicture("Use a JPEG, PNG or WebP picture.") from None
        out = io.BytesIO()
        flat.save(out, "JPEG", quality=90)
        return out.getvalue()
