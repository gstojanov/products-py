"""Test helpers."""
from apps.accounts.models import User

# Unsaved active superuser: has every permission, needs no database row. Use with force_authenticate.
TEST_SUPERUSER = User(username='test-superuser', is_superuser=True, is_active=True)
