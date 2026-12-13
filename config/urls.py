"""Root URL configuration.

Each app keeps its own API routes in `apps/<app>/api/admin_urls.py` / `public_urls.py`;
they are mounted here under /api/v1/admin/ and /api/v1/public/.
"""
from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

urlpatterns = [
    path('admin/', admin.site.urls),

    # Admin API
    path('api/v1/admin/', include('apps.catalog.api.admin_urls')),

    # Public API
    path('api/v1/public/', include('apps.catalog.api.public_urls')),

    # OpenAPI schema and Swagger UI
    path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
    path('api/docs/', SpectacularSwaggerView.as_view(url_name='schema'), name='swagger-ui'),
]
