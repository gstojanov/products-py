import uuid
from typing import NamedTuple

from django.db import models
from django.utils import timezone


class FileType(NamedTuple):
    extension: str
    pillow_format: str | None = None    # set for images detected by Pillow


# Allowed content types. To support a new format, add it here (non-images also need detection code).
ALLOWED_FILE_TYPES = {
    'image/jpeg': FileType('.jpg', 'JPEG'),
    'image/png': FileType('.png', 'PNG'),
    'image/webp': FileType('.webp', 'WEBP'),
    'application/pdf': FileType('.pdf'),
}


def attachment_path(instance, filename):
    """attachments/<year>/<month>/<uuid><ext>: the client's file name is never used on disk
    (no path tricks, no collisions); it is kept in `Attachment.name`."""
    now = timezone.now()
    file_type = ALLOWED_FILE_TYPES.get(instance.content_type)
    extension = file_type.extension if file_type else ''
    return f'attachments/{now:%Y/%m}/{uuid.uuid4().hex}{extension}'


class Attachment(models.Model):
    """Metadata of an uploaded file. The file itself is in the storage (file system, later S3)."""

    name = models.CharField(max_length=255)                       # original file name, e.g. manual.pdf
    description = models.CharField(max_length=1024, blank=True, null=True)
    size = models.PositiveBigIntegerField()                       # bytes
    content_type = models.CharField(max_length=100)               # detected by the server
    location = models.FileField(upload_to=attachment_path, max_length=255)   # path in the storage
    created_on = models.DateTimeField(auto_now_add=True, db_index=True)
    version = models.PositiveIntegerField(default=1)              # optimistic locking

    def __str__(self):
        return self.name
