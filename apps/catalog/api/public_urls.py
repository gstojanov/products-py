"""Catalog public API, mounted under /api/v1/public/ (see config/urls.py)."""

from rest_framework.routers import SimpleRouter

from apps.catalog.api.product_public_views import ProductPublicViewSet
from apps.catalog.api.category_public_views import CategoryPublicViewSet

router = SimpleRouter(use_regex_path=False)
# Generates (from the viewset's method names):
#   categories/          GET -> list
#   products/            GET -> list (search)
#   products/<int:pk>/   GET -> retrieve
router.register('categories', CategoryPublicViewSet, basename='public-category')
router.register('products', ProductPublicViewSet, basename='public-product')

urlpatterns = router.urls
