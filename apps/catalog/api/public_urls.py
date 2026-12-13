"""Catalog public API, mounted under /api/v1/public/ (see config/urls.py)."""

from rest_framework.routers import SimpleRouter

from apps.catalog.api.public_views import CategoryPublicViewSet

router = SimpleRouter(use_regex_path=False)
# Generates (from the viewset's method names):
#   categories/   GET -> list
router.register('categories', CategoryPublicViewSet, basename='public-category')

urlpatterns = router.urls
