from drf_spectacular.utils import extend_schema
from rest_framework import viewsets
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from apps.catalog.api.category_serializers import CategoryPublicTreeResponse
from apps.catalog.cache import category_cache


@extend_schema(tags=['Public - Categories'])
class CategoryPublicViewSet(viewsets.ViewSet):
    """Public, read-only categories."""

    # Explicit, so the endpoint stays public when authentication becomes the default (step 3).
    permission_classes = [AllowAny]

    @extend_schema(
        responses={200: CategoryPublicTreeResponse(many=True)},
        summary="All categories as a tree",
        description="Root categories with their subcategories nested in `children`; siblings are sorted by position, then by name.",
    )
    def list(self, request):
        # From the cache only; the serializer drops internal fields (version).
        return Response(CategoryPublicTreeResponse(category_cache.get_tree(), many=True).data)
