import logging

from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.accounts.permissions import IsProductAdmin
from apps.attachments.models import ALLOWED_FILE_TYPES, Attachment
from apps.catalog.api.product_queries import category_context, products_with_details
from apps.catalog.api.product_serializers import (
    ProductAdminResponse, ProductAttachmentAddRequest, ProductAttachmentResponse,
    ProductCreateRequest, ProductUpdateRequest,
)
from apps.catalog.cache import category_cache
from apps.catalog.models import Product, ProductAttachment
from apps.core.pagination import StandardPagination

NOT_FOUND = OpenApiResponse(description='Product not found.')


def bad_request(serializer):
    return Response({"detail": "Bad request.", "errors": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)


def error(detail, status_code):
    return Response({"detail": detail}, status=status_code)


def reference_error(data, product_id=None):
    """400 for an unknown category / logo or a logo that is not an image, 409 for a taken SKU; else None."""
    if 'category_id' in data and category_cache.get(data['category_id'], fresh=True) is None:
        return error("Category does not exist.", status.HTTP_400_BAD_REQUEST)
    if data.get('logo_id') is not None:
        content_type = Attachment.objects.filter(pk=data['logo_id']).values_list('content_type', flat=True).first()
        if content_type is None:
            return error("Logo attachment does not exist.", status.HTTP_400_BAD_REQUEST)
        if not ALLOWED_FILE_TYPES[content_type].pillow_format:
            return error("The logo must be an image.", status.HTTP_400_BAD_REQUEST)
    if 'sku' in data and Product.objects.filter(sku=data['sku']).exclude(pk=product_id).exists():
        return error("A product with this SKU already exists.", status.HTTP_409_CONFLICT)
    return None


logger = logging.getLogger(__name__)


@extend_schema(tags=['Admin - Products'])
class ProductAdminViewSet(viewsets.ViewSet):
    """Admin: create, change, list and delete products; add / remove attachments."""

    lookup_value_converter = 'int'
    permission_classes = [IsProductAdmin]
    pagination_class = StandardPagination

    def product_response(self, product_id, status_code=status.HTTP_200_OK):
        product = products_with_details().get(pk=product_id)
        return Response(ProductAdminResponse(product, context=category_context([product])).data, status=status_code)

    @extend_schema(
        responses={200: ProductAdminResponse(many=True)},
        summary="List all products",
        description="All products, including unactive ones, sorted by title; paginated (10 per page by default).",
    )
    def list(self, request):
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(products_with_details().order_by('title', 'id'), request, view=self)
        return paginator.get_paginated_response(ProductAdminResponse(page, many=True, context=category_context(page)).data)

    @extend_schema(
        request=ProductCreateRequest,
        responses={
            201: ProductAdminResponse,
            400: OpenApiResponse(description='Invalid request, unknown category or logo, or the logo is not an image.'),
            409: OpenApiResponse(description='A product with this SKU already exists.'),
        },
        summary="Create a product",
    )
    def create(self, request):
        serializer = ProductCreateRequest(data=request.data)
        if not serializer.is_valid():
            return bad_request(serializer)
        data = serializer.validated_data

        try:
            with transaction.atomic():
                failure = reference_error(data)
                if failure:
                    return failure
                product = Product.objects.create(**data)
        except IntegrityError:
            # A concurrent change between the checks and the INSERT (same SKU, category / logo deleted)
            failure = reference_error(data)
            if failure:
                return failure
            raise
        logger.info('Product %s created', product.id)
        return self.product_response(product.id, status.HTTP_201_CREATED)

    @extend_schema(
        request=ProductUpdateRequest,
        responses={
            200: ProductAdminResponse,
            400: OpenApiResponse(description='Invalid request, unknown category or logo, or the logo is not an image.'),
            404: NOT_FOUND,
            409: OpenApiResponse(description='Stale version, or a product with this SKU already exists.'),
        },
        summary="Update a product",
        description="Changes only the fields sent; `version` is required. `logo_id: null` removes the logo.",
    )
    def partial_update(self, request, pk=None):
        # Order of checks: invalid request -> 400, unknown product -> 404, stale version -> 409
        serializer = ProductUpdateRequest(data=request.data)
        if not serializer.is_valid():
            return bad_request(serializer)
        data = dict(serializer.validated_data)
        version = data.pop('version')

        try:
            with transaction.atomic():
                product = Product.objects.select_for_update().filter(pk=pk).first()
                if product is None:
                    return error("Not found.", status.HTTP_404_NOT_FOUND)
                if version != product.version:
                    return error("Product was modified in the meantime.", status.HTTP_409_CONFLICT)
                failure = reference_error(data, product.id)
                if failure:
                    return failure
                for field, value in data.items():
                    setattr(product, field, value)
                product.version += 1
                product.save()
        except IntegrityError:
            failure = reference_error(data, pk)
            if failure:
                return failure
            raise
        logger.info('Product %s updated', product.id)
        return self.product_response(product.id)

    @extend_schema(
        request=None,
        responses={204: None, 404: NOT_FOUND, 409: OpenApiResponse(description='Product is in use.')},
        summary="Delete a product",
        description="Deletes the product and its attachment links. The attachments themselves are kept; "
                    "unused ones are removed later by the cleanup task.",
    )
    def destroy(self, request, pk=None):
        try:
            with transaction.atomic():
                deleted, _ = Product.objects.filter(pk=pk).delete()
        except ProtectedError:
            return error("Product is in use and cannot be deleted.", status.HTTP_409_CONFLICT)
        if not deleted:
            return error("Not found.", status.HTTP_404_NOT_FOUND)
        logger.info('Product %s deleted', pk)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        request=ProductAttachmentAddRequest,
        responses={
            201: ProductAttachmentResponse,
            400: OpenApiResponse(description='Invalid request or unknown attachment.'),
            404: NOT_FOUND,
            409: OpenApiResponse(description='The attachment is already attached to this product.'),
        },
        summary="Attach a file to a product",
        description="The file must be uploaded first through the attachments API.",
    )
    @action(detail=True, methods=['post'], url_path='attachments')
    def add_attachment(self, request, pk=None):
        serializer = ProductAttachmentAddRequest(data=request.data)
        if not serializer.is_valid():
            return bad_request(serializer)
        data = serializer.validated_data

        def check():
            if not Product.objects.filter(pk=pk).exists():
                return error("Not found.", status.HTTP_404_NOT_FOUND)
            if not Attachment.objects.filter(pk=data['attachment_id']).exists():
                return error("Attachment does not exist.", status.HTTP_400_BAD_REQUEST)
            if ProductAttachment.objects.filter(product_id=pk, attachment_id=data['attachment_id']).exists():
                return error("The attachment is already attached to this product.", status.HTTP_409_CONFLICT)
            return None

        try:
            with transaction.atomic():
                failure = check()
                if failure:
                    return failure
                link = ProductAttachment.objects.create(product_id=pk, **data)
        except IntegrityError:
            failure = check()      # added / deleted concurrently
            if failure:
                return failure
            raise
        logger.info('Attachment %s added to product %s', data['attachment_id'], pk)
        link = ProductAttachment.objects.select_related('attachment').get(pk=link.pk)
        return Response(ProductAttachmentResponse(link).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        request=None,
        responses={204: None, 404: OpenApiResponse(description='Product not found or the file is not attached to it.')},
        summary="Remove a file from a product",
        description="Removes the link only. The attachment is kept; if unused, the cleanup task removes it later.",
    )
    @action(detail=True, methods=['delete'], url_path='attachments/<int:attachment_id>')
    def remove_attachment(self, request, pk=None, attachment_id=None):
        deleted, _ = ProductAttachment.objects.filter(product_id=pk, attachment_id=attachment_id).delete()
        if not deleted:
            return error("Not found.", status.HTTP_404_NOT_FOUND)
        logger.info('Attachment %s removed from product %s', attachment_id, pk)
        return Response(status=status.HTTP_204_NO_CONTENT)
