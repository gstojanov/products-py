from rest_framework import status
from rest_framework.response import Response


from apps.catalog.api.category_serializers import CategoryCreateRequest, CategoryUpdateRequest, CategoryResponse


class CategoryAdminMixin:
    """Reusable category lookup and request validation helpers."""

    def validate_category_request(self, request, is_existing_category=False):
        """Validated request data, or a 400 response. Use CategoryUpdateRequest for updates."""
        request_class = CategoryCreateRequest if not is_existing_category else CategoryUpdateRequest
        serializer = request_class(data=request.data)
        try:
            serializer.is_valid(raise_exception=True)
        except Exception as exc:
            return None, Response(
                {
                    "detail": "Bad request.",
                    "errors": getattr(exc, "detail", str(exc)),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        return serializer.validated_data, None