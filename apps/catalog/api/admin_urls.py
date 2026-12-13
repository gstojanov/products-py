"""Catalog admin API, mounted under /api/v1/admin/ (see config/urls.py)."""

from rest_framework.routers import SimpleRouter

from apps.catalog.api.admin_views import CategoryAdminViewSet

router = SimpleRouter(use_regex_path=False)   # Django path converters, e.g. <int:pk>
# Generates (from the viewset's method names):
#   categories/            POST -> create
#   categories/<int:pk>/   GET -> retrieve, PUT -> update, DELETE -> destroy
router.register('categories', CategoryAdminViewSet, basename='admin-category')

urlpatterns = router.urls
