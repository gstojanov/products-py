from django.db.models import Prefetch

from apps.catalog.cache import category_cache
from apps.catalog.models import Product, ProductAttachment


def products_with_details():
    """Products with logo and attachments loaded in a fixed number of queries (no query per product)."""
    links = ProductAttachment.objects.select_related('attachment').order_by('position', 'id')
    return Product.objects.select_related('logo').prefetch_related(Prefetch('attachment_links', queryset=links))


def category_context(products):
    """Serializer context with the products' categories, read from the category cache in one call."""
    return {'categories': category_cache.get_many({product.category_id for product in products})}
