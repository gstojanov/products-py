from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status, viewsets
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from apps.catalog.api.product_queries import category_context, products_with_details
from apps.catalog.api.product_serializers import ProductResponse, ProductSearchParams, ProductSummaryResponse
from apps.catalog.cache import category_cache
from apps.catalog.models import Product
from apps.core.pagination import StandardPagination


@extend_schema(tags=['Public - Products'])
class ProductPublicViewSet(viewsets.ViewSet):
    """Public, read-only products. Unactive products are not visible."""

    permission_classes = [AllowAny]
    lookup_value_converter = 'int'
    pagination_class = StandardPagination

    @extend_schema(
        responses={200: ProductResponse, 404: OpenApiResponse(description='Product not found or unactive.')},
        summary="Get a product",
        description="The product with its category (and parent chain), logo and attachments.",
    )
    def retrieve(self, request, pk=None):
        product = products_with_details().filter(pk=pk, unactive=False).first()
        if product is None:
            return Response({"detail": "Not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response(ProductResponse(product, context=category_context([product])).data)

    @extend_schema(
        parameters=[ProductSearchParams],
        responses={200: ProductSummaryResponse(many=True), 400: OpenApiResponse(description='Invalid parameter.')},
        summary="Search products",
        description="All parameters are optional and combined with AND. `category` can be repeated "
                    "(`?category=1&category=5`) and includes the subcategories. Prices are inclusive. "
                    "Sorted by `sort` (default title), then by id; paginated (10 per page by default).",
    )
    def list(self, request):
        params = ProductSearchParams(data=request.query_params)
        if not params.is_valid():
            return Response({"detail": "Bad request.", "errors": params.errors}, status=status.HTTP_400_BAD_REQUEST)
        products = search(params.validated_data)

        paginator = self.pagination_class()
        page = paginator.paginate_queryset(products, request, view=self)
        return paginator.get_paginated_response(
            ProductSummaryResponse(page, many=True, context=category_context(page)).data)


def search(params):
    products = Product.objects.select_related('logo').filter(unactive=False)
    if 'sku' in params:
        products = products.filter(sku=params['sku'])
    if 'title' in params:
        products = products.filter(title__icontains=params['title'])
    if 'category' in params:
        products = products.filter(category_id__in=category_cache.with_descendants(params['category']))
    if 'from_price' in params:
        products = products.filter(price__gte=params['from_price'])
    if 'to_price' in params:
        products = products.filter(price__lte=params['to_price'])
    order = params.get('sort') or ['title']
    return products.order_by(*order, 'id')     # same values: by id, so the order (and the pages) never change
