"""Detect the real type of an uploaded file from its content.

The client's file name and Content-Type header are not trusted: a text file renamed to .png
must be rejected.
"""
from PIL import Image, UnidentifiedImageError

from apps.attachments.models import ALLOWED_FILE_TYPES

# Pillow format -> content type, e.g. 'JPEG' -> 'image/jpeg'
PILLOW_FORMATS = {t.pillow_format: ct for ct, t in ALLOWED_FILE_TYPES.items() if t.pillow_format}


def detect_content_type(file):
    """Content type of `file` (an open, seekable file), or None if not recognised.
    The read position is restored to the start."""
    try:
        file.seek(0)
        if file.read(5) == b'%PDF-':
            return 'application/pdf'

        file.seek(0)
        try:
            with Image.open(file) as image:
                image.verify()             # checks the image structure without decoding all pixels
                return PILLOW_FORMATS.get(image.format)
        except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
            return None
    finally:
        file.seek(0)
