"""Catalog admin API, mounted under /api/v1/admin/ (see config/urls.py)."""

from rest_framework.routers import SimpleRouter

from apps.catalog.api.category_admin_views import CategoryAdminViewSet
from apps.catalog.api.product_admin_views import ProductAdminViewSet

router = SimpleRouter(use_regex_path=False)   # Django path converters, e.g. <int:pk>
# Generates (from the viewset's method names):
#   categories/            POST -> create
#   categories/<int:pk>/   GET -> retrieve, PUT -> update, DELETE -> destroy
router.register('categories', CategoryAdminViewSet, basename='admin-category')
#   products/                                         GET -> list, POST -> create
#   products/<int:pk>/                                PATCH -> partial_update, DELETE -> destroy
#   products/<int:pk>/attachments/                    POST -> add_attachment
#   products/<int:pk>/attachments/<int:attachment_id>/  DELETE -> remove_attachment
router.register('products', ProductAdminViewSet, basename='admin-product')

urlpatterns = router.urls
