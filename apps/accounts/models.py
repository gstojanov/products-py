from django.contrib.auth.models import AbstractUser


class User(AbstractUser):
    """Custom user model. Defined before the first migration so it can be extended later."""

    class Meta:
        # Application permissions, grouped into roles (Django groups) in migration 0002_roles
        permissions = [
            ('category_admin', 'Manage categories'),
            ('product_admin', 'Manage products and attachments'),
            ('reports_seller', 'View hot product reports'),
        ]
