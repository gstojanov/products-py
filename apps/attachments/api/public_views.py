from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status, viewsets
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from apps.attachments.api.serializers import AttachmentPublicResponse
from apps.attachments.models import Attachment


@extend_schema(tags=['Public - Attachments'])
class AttachmentPublicViewSet(viewsets.ViewSet):
    """Public, read-only attachment metadata (with the download URL)."""

    # Explicit, so the endpoint stays public when authentication becomes the default (step 3).
    permission_classes = [AllowAny]
    lookup_value_converter = 'int'

    @extend_schema(
        responses={200: AttachmentPublicResponse, 404: OpenApiResponse(description='Attachment not found.')},
        summary="Get attachment metadata",
        description="Metadata and the download URL of the file.",
    )
    def retrieve(self, request, pk=None):
        attachment = Attachment.objects.filter(pk=pk).first()
        if attachment is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(AttachmentPublicResponse(attachment).data)
