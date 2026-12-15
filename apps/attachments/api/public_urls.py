"""Attachments public API, mounted under /api/v1/public/ (see config/urls.py)."""

from rest_framework.routers import SimpleRouter

from apps.attachments.api.public_views import AttachmentPublicViewSet

router = SimpleRouter(use_regex_path=False)
# Generates (from the viewset's method names):
#   attachments/<int:pk>/   GET -> retrieve
router.register('attachments', AttachmentPublicViewSet, basename='public-attachment')

urlpatterns = router.urls
