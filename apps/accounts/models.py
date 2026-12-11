from django.contrib.auth.models import AbstractUser


class User(AbstractUser):
    """Custom user model. Defined before the first migration so it can be extended later."""
