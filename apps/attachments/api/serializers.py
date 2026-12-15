from django.conf import settings
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.attachments.models import ALLOWED_FILE_TYPES
from apps.attachments.validation import detect_content_type


@extend_schema_field(OpenApiTypes.BINARY)
class UploadFileField(serializers.FileField):
    """A FileField shown in Swagger as a file chooser (binary), not as a URI string."""


class AttachmentCreateRequest(serializers.Serializer):
    """multipart/form-data upload."""
    file = UploadFileField()
    name = serializers.CharField(max_length=255, required=False)     # default: the uploaded file name
    description = serializers.CharField(max_length=1024, required=False, allow_blank=True)

    def validate_file(self, file):
        if file.size > settings.ATTACHMENT_MAX_SIZE:
            raise serializers.ValidationError(
                f'File is too large: {file.size} bytes, the maximum is {settings.ATTACHMENT_MAX_SIZE}.')
        content_type = detect_content_type(file)
        if content_type not in ALLOWED_FILE_TYPES:
            raise serializers.ValidationError(
                f'Unsupported file type. Allowed: {", ".join(ALLOWED_FILE_TYPES)}.')
        file.detected_content_type = content_type
        return file


class AttachmentUpdateRequest(serializers.Serializer):
    """PATCH: only the fields sent are changed. Metadata only; to change the content, upload a new attachment."""
    name = serializers.CharField(max_length=255, required=False)
    description = serializers.CharField(max_length=1024, required=False, allow_blank=True, allow_null=True)
    version = serializers.IntegerField()    # optimistic locking


class AttachmentPublicResponse(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    description = serializers.CharField(allow_null=True)
    size = serializers.IntegerField()
    content_type = serializers.CharField()
    url = serializers.SerializerMethodField()
    created_on = serializers.DateTimeField()

    def get_url(self, attachment) -> str:
        """Download URL: /media/... on the file system, an absolute URL on S3."""
        return attachment.location.url


class AttachmentResponse(AttachmentPublicResponse):
    """Admin response: also `version`, needed for the next PATCH."""
    version = serializers.IntegerField()
