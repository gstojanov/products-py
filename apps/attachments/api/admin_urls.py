"""Attachments admin API, mounted under /api/v1/admin/ (see config/urls.py)."""

from rest_framework.routers import SimpleRouter

from apps.attachments.api.admin_views import AttachmentAdminViewSet

router = SimpleRouter(use_regex_path=False)
# Generates (from the viewset's method names):
#   attachments/            POST -> create
#   attachments/<int:pk>/   GET -> retrieve, PATCH -> partial_update, DELETE -> destroy
router.register('attachments', AttachmentAdminViewSet, basename='admin-attachment')

urlpatterns = router.urls
