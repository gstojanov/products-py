import logging

from django.db import transaction
from django.db.models import ProtectedError
from drf_spectacular.utils import OpenApiResponse, extend_schema
from opentelemetry import trace
from rest_framework import status, viewsets
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from apps.accounts.permissions import IsProductAdmin
from apps.attachments.api.serializers import (
    AttachmentCreateRequest, AttachmentResponse, AttachmentUpdateRequest,
)
from apps.attachments.models import Attachment
from apps.attachments.storage import delete_stored_file

logger = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)

NOT_FOUND = OpenApiResponse(description='Attachment not found.')


def bad_request(serializer):
    return Response({"detail": "Bad request.", "errors": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)


@extend_schema(tags=['Admin - Attachments'])
class AttachmentAdminViewSet(viewsets.ViewSet):
    """Admin: upload, read, change metadata and delete attachments."""

    lookup_value_converter = 'int'
    permission_classes = [IsProductAdmin]
    parser_classes = [MultiPartParser, FormParser, JSONParser]    # upload: multipart; update: JSON

    @extend_schema(
        request={'multipart/form-data': AttachmentCreateRequest},
        responses={
            201: AttachmentResponse,
            400: OpenApiResponse(description='Invalid request, file too large or unsupported file type.'),
        },
        summary="Upload a file",
        description="Stores the file and its metadata. The content type is detected from the file content.",
    )
    def create(self, request):
        serializer = AttachmentCreateRequest(data=request.data)
        if not serializer.is_valid():
            return bad_request(serializer)
        data = serializer.validated_data
        file = data['file']

        attachment = Attachment(
            name=data.get('name') or file.name,
            description=data.get('description'),
            size=file.size,
            content_type=file.detected_content_type,
            location=file,
        )
        try:
            with tracer.start_as_current_span('attachment.store', attributes={'file.size': file.size}):
                with transaction.atomic():
                    attachment.save()          # writes the file to the storage, then INSERTs the row
        except Exception:
            # The row was not saved: don't leave the file behind in the storage
            if attachment.location.name:
                delete_stored_file(attachment.location.name)
            raise
        logger.info('Attachment %s uploaded', attachment.pk)
        return Response(AttachmentResponse(attachment).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        responses={200: AttachmentResponse, 404: NOT_FOUND},
        summary="Get attachment metadata (admin)",
        description="Like the public endpoint, plus `version`, needed for an update.",
    )
    def retrieve(self, request, pk=None):
        attachment = Attachment.objects.filter(pk=pk).first()
        if attachment is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(AttachmentResponse(attachment).data)

    @extend_schema(
        request=AttachmentUpdateRequest,
        responses={
            200: AttachmentResponse,
            400: OpenApiResponse(description='Invalid request.'),
            404: NOT_FOUND,
            409: OpenApiResponse(description='Stale version: the attachment was modified in the meantime.'),
        },
        summary="Update attachment metadata",
        description="Changes only the fields sent (`name`, `description`); `version` is required. "
                    "The file content cannot be changed: upload a new attachment.",
    )
    def partial_update(self, request, pk=None):
        # Order of checks: invalid request -> 400, unknown attachment -> 404, stale version -> 409
        serializer = AttachmentUpdateRequest(data=request.data)
        if not serializer.is_valid():
            return bad_request(serializer)
        data = serializer.validated_data

        with transaction.atomic():
            attachment = Attachment.objects.select_for_update().filter(pk=pk).first()
            if attachment is None:
                return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
            if data['version'] != attachment.version:
                return Response({"detail": "Attachment was modified in the meantime."},
                                status=status.HTTP_409_CONFLICT)
            changed = [field for field in ('name', 'description') if field in data]
            for field in changed:
                setattr(attachment, field, data[field])
            attachment.version += 1
            attachment.save(update_fields=[*changed, 'version'])
        logger.info('Attachment %s updated', attachment.pk)
        return Response(AttachmentResponse(attachment).data)

    @extend_schema(
        request=None,
        responses={
            204: None,
            404: NOT_FOUND,
            409: OpenApiResponse(description='The attachment is used by a product and cannot be deleted.'),
        },
        summary="Delete an attachment",
        description="Deletes the metadata and the file.",
    )
    def destroy(self, request, pk=None):
        try:
            with transaction.atomic():
                attachment = Attachment.objects.filter(pk=pk).first()
                if attachment is None:
                    return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
                path = attachment.location.name
                attachment.delete()        # ProtectedError if a product uses it (on_delete=PROTECT)
                # Remove the file only after the commit: a rollback must not leave a row without its file
                transaction.on_commit(lambda: _delete_file_after_commit(path))
        except ProtectedError:
            return Response({"detail": "Attachment is in use and cannot be deleted."},
                            status=status.HTTP_409_CONFLICT)
        logger.info('Attachment %s deleted', pk)
        return Response(status=status.HTTP_204_NO_CONTENT)


def _delete_file_after_commit(path):
    # The row is already deleted; a storage error must not turn the 204 into a 500.
    try:
        delete_stored_file(path)
    except Exception as exc:
        logger.error('Attachment file %s could not be deleted from the storage: %s', path, exc, exc_info=True)
