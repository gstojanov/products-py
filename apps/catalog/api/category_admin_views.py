import logging

from django.db import transaction
from django.db.models import ProtectedError
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status, viewsets
from rest_framework.response import Response

from apps.accounts.permissions import IsCategoryAdmin
from apps.core.locks import named_lock
from apps.catalog.api.category_mixins import CategoryAdminMixin
from apps.catalog.api.category_serializers import CategoryCreateRequest, CategoryUpdateRequest, CategoryResponse
from apps.catalog.models import Category
from apps.catalog.cache import category_cache

logger = logging.getLogger(__name__)


@extend_schema(tags=['Admin - Categories'])
class CategoryAdminViewSet(CategoryAdminMixin, viewsets.ViewSet):
    """Admin viewset for managing categories."""

    # Routing: {id} is an <int:pk> path converter: anything else is 404 from the URL resolver
    # (not 500 from the ORM), and Swagger documents it as an integer.
    lookup_value_converter = 'int'
    permission_classes = [IsCategoryAdmin]

    CATEGORY_LOCK_NAME = 'catalog_category_tree'

    @extend_schema(
        request=CategoryCreateRequest,
        responses={
            201: CategoryResponse,
            400: OpenApiResponse(description='Invalid request or unknown parent.'),
            503: OpenApiResponse(description='Another category change is in progress; try again later.'),
        },
        summary="Create a new category",
        description="Creates a new category with the provided details.",
    )
    def create(self, request):
        validated_data, error_response = self.validate_category_request(request, False)
        if error_response:
            return error_response
        
        with named_lock(self.CATEGORY_LOCK_NAME):
            with transaction.atomic():
                # validate the parent category if provided
                if validated_data.get('parent_id') is not None:
                    # checked in the database: the cache may be stale
                    if not Category.objects.filter(pk=validated_data['parent_id']).exists():
                        return Response({"detail": "Parent category does not exist."}, status=status.HTTP_400_BAD_REQUEST)
                category = Category.objects.create(**validated_data)
        # The cache is invalidated by the post_save signal after the commit (check signals.py).
        logger.info('Category %s created', category.id)
        return Response(category_cache.refresh(category.id), status=status.HTTP_201_CREATED)

    @extend_schema(
        responses={
            200: CategoryResponse,
            404: OpenApiResponse(description='Category not found.'),
        },
        summary="Get a category",
        description="Returns a category with its whole parent chain up to the root.",
    )
    def retrieve(self, request, pk=None):
        # No lock; the database is queried only if the category cache is missing.
        category = category_cache.get(pk)
        if category is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(category, status=status.HTTP_200_OK)

    @extend_schema(
        request=CategoryUpdateRequest,
        responses={
            200: CategoryResponse,
            400: OpenApiResponse(description='Invalid request, unknown parent, or the parent is the category itself or one of its subcategories.'),
            404: OpenApiResponse(description='Category not found.'),
            409: OpenApiResponse(description='Stale version: the category was modified in the meantime.'),
            503: OpenApiResponse(description='Another category change is in progress; try again later.'),
        },
        summary="Update an existing category",
        description="Updates an existing category with the provided details.",
    )
    def update(self, request, pk=None):
        # Order of checks: invalid request -> 400, unknown category -> 404, stale version -> 409
        validated_data, error_response = self.validate_category_request(request, True)
        if error_response:
            return error_response

        version = validated_data.pop('version')
        with named_lock(self.CATEGORY_LOCK_NAME):
            with transaction.atomic():
                # validate the category exists and lock it for update
                try:
                    category = Category.objects.select_for_update().get(pk=pk)
                except Category.DoesNotExist:
                    return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
                # validate the version for optimistic locking
                if version != category.version:
                    return Response(
                        {"detail": "Category was modified in the meantime."},
                        status=status.HTTP_409_CONFLICT,
                    )
                # validate the parent category if provided
                if 'parent_id' in validated_data and validated_data['parent_id'] is not None:
                    # checked in the database: the cache may be stale
                    if not Category.objects.filter(pk=validated_data['parent_id']).exists():
                        return Response({"detail": "Parent category not exist."}, status=status.HTTP_400_BAD_REQUEST)
                    # the parent cannot be the category itself or one of its descendants (loop)
                    if self.is_same_or_descendant(category.id, validated_data['parent_id']):
                        return Response(
                            {"detail": "The parent cannot be the category itself or one of its subcategories."},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                for attr, value in validated_data.items():
                    setattr(category, attr, value)
                category.version += 1  # Increment version for optimistic locking
                category.save()
        # The cache is invalidated by the post_save signal after the commit (check signals.py).
        logger.info('Category %s updated', category.id)
        return Response(category_cache.refresh(category.id), status=status.HTTP_200_OK)

    @extend_schema(
        request=None,
        responses={204: None, 404: None, 409: None},
        summary="Delete a category",
        description="Deletes a category. A category that has subcategories cannot be deleted (409).",
    )
    def destroy(self, request, pk=None):
        # lock the category for deletion to prevent concurrent modifications
        with named_lock(self.CATEGORY_LOCK_NAME):
            try:
                with transaction.atomic():
                    try:
                        category = Category.objects.get(pk=pk)
                    except Category.DoesNotExist:
                        return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
                    # on_delete=PROTECT on Category.parent raises ProtectedError if it has children
                    category.delete()
            except ProtectedError:
                return Response(
                    {"detail": "Category is in use and cannot be deleted."},
                    status=status.HTTP_409_CONFLICT,
                )
        # The cache is invalidated by the post_delete signal after the commit (check signals.py).
        logger.info('Category %s deleted', pk)
        return Response(status=status.HTTP_204_NO_CONTENT)

    def is_same_or_descendant(self, category_id, parent_id):
        """True if `parent_id` is the category itself or any of its descendants
        (children, grandchildren, ...), i.e. using it as the parent would create a loop."""
        # Read from the database (one query), not from the cache: a stale tree could let a loop in
        parents = dict(Category.objects.values_list('id', 'parent_id'))
        visited = set()     # guards against a loop already present in the data
        node_id = parent_id
        while node_id is not None and node_id not in visited:
            if node_id == category_id:
                return True
            visited.add(node_id)
            node_id = parents.get(node_id)
        return False
