"""DRF permission classes for the application permissions (see User.Meta.permissions).

No token -> 401; a valid token without the permission -> 403. Superusers have every permission.
"""
from rest_framework.permissions import BasePermission


class HasPermission(BasePermission):
    permission = None    # e.g. 'accounts.category_admin'

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.has_perm(self.permission))


class IsCategoryAdmin(HasPermission):
    permission = 'accounts.category_admin'


class IsProductAdmin(HasPermission):
    permission = 'accounts.product_admin'


class IsReportsSeller(HasPermission):
    permission = 'accounts.reports_seller'
