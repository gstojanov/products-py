"""Root URL configuration.

Each app keeps its own API routes in `apps/<app>/api/admin_urls.py` / `public_urls.py`;
they are mounted here under /api/v1/admin/ and /api/v1/public/.
"""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from apps.core import health

urlpatterns = [
    path('admin/', admin.site.urls),

    # Probes (see apps/core/health.py)
    path('health/live/', health.live, name='health-live'),
    path('health/ready/', health.ready, name='health-ready'),

    # Authentication (JWT)
    path('api/v1/auth/', include('apps.accounts.api.urls')),

    # Admin API
    path('api/v1/admin/', include('apps.attachments.api.admin_urls')),
    path('api/v1/admin/', include('apps.catalog.api.admin_urls')),

    # Public API
    path('api/v1/public/', include('apps.attachments.api.public_urls')),
    path('api/v1/public/', include('apps.catalog.api.public_urls')),

    # OpenAPI schema and Swagger UI
    path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
    path('api/docs/', SpectacularSwaggerView.as_view(url_name='schema'), name='swagger-ui'),
]

# Uploaded files: served by Django only in development (DEBUG). In production by nginx or S3.
urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
