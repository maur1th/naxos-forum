"""Shrink the images pasted in messages before they are stored."""
from io import BytesIO

from PIL import Image, ImageOps

MAX_UPLOAD_SIZE = 10 * 1024 * 1024  # nginx allows a little more, see forum.conf
MAX_ANIMATED_SIZE = 3 * 1024 * 1024
MAX_PIXELS = 40_000_000  # decoding takes up to 4 bytes per pixel
MAX_SIDE = 1920
FORMATS = {"PNG": "png", "JPEG": "jpg", "GIF": "gif", "WEBP": "webp"}


class InvalidImage(Exception):
    """The message is shown to the member."""


def shrink(upload):
    """Return (content, extension) of the image to store.

    Still images become WebP, at most MAX_SIDE pixels wide and high, without
    their metadata (photos may hold a GPS position). Animated ones are kept as
    they are: converting them is too slow for the server.
    """
    if upload.size > MAX_UPLOAD_SIZE:
        raise InvalidImage("Image trop volumineuse (10 Mo maximum).")
    try:
        image = Image.open(upload, formats=list(FORMATS))
        if image.width * image.height > MAX_PIXELS:
            raise InvalidImage("Image trop grande (40 mégapixels maximum).")
        if getattr(image, "is_animated", False):
            if upload.size > MAX_ANIMATED_SIZE:
                raise InvalidImage(
                    "Image animée trop volumineuse (3 Mo maximum).")
            upload.seek(0)
            return upload.read(), FORMATS[image.format]
        return to_webp(image), "webp"
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise InvalidImage("Image invalide ou format non pris en charge.")


def to_webp(image):
    # Resizing needs true colors. JPEGs already have them, and thumbnail()
    # decodes them at a reduced size if they were not loaded yet.
    if image.format != "JPEG":
        image = image.convert(
            "RGBA" if image.has_transparency_data else "RGB")
    image.thumbnail((MAX_SIDE, MAX_SIDE))
    image = ImageOps.exif_transpose(image)
    if image.mode not in ("RGB", "RGBA"):
        image = image.convert("RGB")
        image.info.pop("icc_profile", None)  # it described the old mode
    out = BytesIO()
    image.save(out, "WEBP", quality=80,
               icc_profile=image.info.get("icc_profile"))
    return out.getvalue()
