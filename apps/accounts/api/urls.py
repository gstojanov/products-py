"""JWT authentication, mounted under /api/v1/auth/ (see config/urls.py)."""
from django.urls import path
from drf_spectacular.utils import extend_schema
from rest_framework_simplejwt.views import TokenBlacklistView, TokenObtainPairView, TokenRefreshView

auth = extend_schema(tags=['Auth'])

urlpatterns = [
    # username + password -> access + refresh token
    path('token/', auth(TokenObtainPairView).as_view(), name='token-obtain'),
    # refresh -> new access + new refresh token (the old refresh token is blacklisted)
    path('token/refresh/', auth(TokenRefreshView).as_view(), name='token-refresh'),
    # blacklists the refresh token; the access token stays valid until it expires (15 minutes)
    path('logout/', auth(TokenBlacklistView).as_view(), name='logout'),
]
