"""Validate and re-encode chat image uploads.

Nothing the browser sends is trusted: not the filename, not the Content-Type. The bytes are decoded
with Pillow, and only a freshly encoded WEBP is stored and sent to the AI. That means:
  - SVG/HTML/anything-else renamed to .png is rejected (it does not decode as an allowed raster format),
    so a stored file can never be script served from our own origin;
  - EXIF (GPS location, camera serial) is dropped, because the new file is written without it;
  - huge images are scaled down before they cost upload bandwidth and vision tokens.
"""
import base64
import io
import uuid
from dataclasses import dataclass

from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10MB, checked before decoding
MAX_PIXELS = 40_000_000  # refuse decompression bombs before decoding the pixel data
MAX_SIDE = 2048  # longest side after resizing; plenty for reading text in a photo
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
OUTPUT_QUALITY = 85


class ImageRejected(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code  # a key of chat_service.ERRORS


@dataclass(frozen=True)
class ProcessedImage:
    file: ContentFile  # random name, .webp, ready for Message.image
    data_url: str  # same bytes as base64, for the AI request


def process_upload(upload) -> ProcessedImage:
    if upload.size > MAX_UPLOAD_BYTES:
        raise ImageRejected("file_too_large")
    try:
        upload.seek(0)
        with Image.open(upload) as probe:  # reads the header only
            if probe.format not in ALLOWED_FORMATS:
                raise ImageRejected("unsupported_image")
            if probe.width * probe.height > MAX_PIXELS:
                raise ImageRejected("image_too_large")
            probe.verify()  # structural check; the object is unusable afterwards
        upload.seek(0)
        with Image.open(upload) as img:
            img = ImageOps.exif_transpose(img)  # keep the photo upright once EXIF is gone
            img.thumbnail((MAX_SIDE, MAX_SIDE))
            has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
            img = img.convert("RGBA" if has_alpha else "RGB")
            out = io.BytesIO()
            img.save(out, format="WEBP", quality=OUTPUT_QUALITY)  # no exif= argument: metadata is dropped
    except ImageRejected:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError):
        raise ImageRejected("invalid_image") from None
    finally:
        try:
            upload.seek(0)
        except (OSError, ValueError):
            pass

    data = out.getvalue()
    return ProcessedImage(
        file=ContentFile(data, name=f"{uuid.uuid4().hex}.webp"),
        data_url="data:image/webp;base64," + base64.b64encode(data).decode("ascii"),
    )
