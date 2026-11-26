"""Validation of uploaded images and videos (by content, not by file name)."""
from __future__ import annotations

import io

from PIL import Image, ImageOps

from config import MAX_VIDEO_MB

ANGLES = ["Front", "Back", "Side", "Top", "Detail / close-up", "Worn / on model", "Packaging", "Other"]
MAX_IMAGE_MB = 10
MAX_PIXELS = 40_000_000
THUMB_SIZE = (1280, 720)
THUMB_MAX_BYTES = 2 * 1024 * 1024


class MediaError(ValueError):
    pass


def clean_image(data: bytes, filename: str = "") -> tuple[bytes, str, str, int, int]:
    """Check an image, fix its rotation and strip metadata (including GPS). Returns
    (bytes, extension, content_type, width, height)."""
    if len(data) > MAX_IMAGE_MB * 1024 * 1024:
        raise MediaError(f"Image is larger than {MAX_IMAGE_MB} MB.")
    try:
        probe = Image.open(io.BytesIO(data))
        fmt = (probe.format or "").upper()
        if fmt not in ("JPEG", "PNG", "WEBP"):
            raise MediaError("Use a JPG, PNG or WebP image.")
        if probe.width * probe.height > MAX_PIXELS:
            raise MediaError("Image is too large in pixels (over 40 megapixels).")
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
        img.load()
    except MediaError:
        raise
    except Exception as exc:  # noqa: BLE001 - Pillow raises many types for bad files
        raise MediaError("That file is not a readable image.") from exc
    out = io.BytesIO()
    if fmt == "JPEG":
        img.convert("RGB").save(out, "JPEG", quality=92, optimize=True)
        ext, ctype = "jpg", "image/jpeg"
    elif fmt == "PNG":
        img.save(out, "PNG", optimize=True)
        ext, ctype = "png", "image/png"
    else:
        img.save(out, "WEBP", quality=92)
        ext, ctype = "webp", "image/webp"
    return out.getvalue(), ext, ctype, img.width, img.height


def video_type(head: bytes) -> str:
    """Content type from the first bytes of a file."""
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "video/quicktime" if head[8:12] == b"qt  " else "video/mp4"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "video/webm"
    if head[:4] == b"RIFF" and head[8:12] == b"AVI ":
        return "video/x-msvideo"
    raise MediaError("Use an MP4, MOV, WebM or AVI video.")


def check_video(head: bytes, size: int) -> str:
    if size <= 0:
        raise MediaError("The video file is empty.")
    if size > MAX_VIDEO_MB * 1024 * 1024:
        raise MediaError(f"Video is larger than {MAX_VIDEO_MB} MB.")
    return video_type(head)


def make_thumbnail(image_bytes: bytes) -> bytes:
    """1280x720 JPEG under 2 MB (centre crop) for YouTube."""
    img = ImageOps.fit(Image.open(io.BytesIO(image_bytes)).convert("RGB"), THUMB_SIZE, Image.Resampling.LANCZOS)
    for q in (90, 80, 70, 55, 40):
        out = io.BytesIO()
        img.save(out, "JPEG", quality=q, optimize=True)
        if out.tell() <= THUMB_MAX_BYTES:
            return out.getvalue()
    raise MediaError("Could not make a thumbnail under 2 MB.")
