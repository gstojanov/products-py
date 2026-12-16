import importlib

from django.apps import apps
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.catalog.test_categories import IsolatedCategoryCacheMixin

PASSWORD = 'S3cret-pass'

# One admin endpoint per permission; each answers 404 for an unknown id once access is allowed.
CATEGORIES = '/api/v1/admin/categories/999999/'      # category_admin
PRODUCTS = '/api/v1/admin/products/999999/'          # product_admin (DELETE)
ATTACHMENTS = '/api/v1/admin/attachments/999999/'    # product_admin


class AuthTestCase(IsolatedCategoryCacheMixin, TestCase):
    """Real MariaDB: roles come from migration 0002_roles; real JWT login through the API."""

    def setUp(self):
        self.isolate_category_cache()
        self.api = APIClient()

    def user(self, username, *roles):
        user = User.objects.create_user(username, password=PASSWORD)
        user.groups.set(Group.objects.filter(name__in=roles))
        return user

    def login(self, username):
        response = self.api.post('/api/v1/auth/token/', {'username': username, 'password': PASSWORD}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def statuses(self, token=None):
        """Status of a call to each admin area: 404 = allowed, 403 = forbidden, 401 = not logged in."""
        client = APIClient()
        if token:
            client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')
        return (client.get(CATEGORIES).status_code,
                client.delete(PRODUCTS).status_code,
                client.get(ATTACHMENTS).status_code)


class RoleTests(AuthTestCase):

    def test_roles_have_their_permissions(self):
        roles = {group.name: sorted(group.permissions.values_list('codename', flat=True))
                 for group in Group.objects.all()}
        self.assertEqual(roles, {
            'ADMINISTRATOR': ['category_admin', 'product_admin', 'reports_seller'],
            'PRODUCT-MANAGER': ['product_admin', 'reports_seller'],
            'MERCHANDISER': ['product_admin'],
            'ANALYST': ['reports_seller'],
        })

    def test_access_by_role(self):
        expected = {
            'ADMINISTRATOR': (404, 404, 404),
            'PRODUCT-MANAGER': (403, 404, 404),
            'MERCHANDISER': (403, 404, 404),
            'ANALYST': (403, 403, 403),
        }
        for role, statuses in expected.items():
            with self.subTest(role=role):
                username = f'test-{role.lower()}'
                self.user(username, role)
                self.assertEqual(self.statuses(self.login(username)['access']), statuses)

    def test_user_without_role_is_forbidden(self):
        self.user('common')
        self.assertEqual(self.statuses(self.login('common')['access']), (403, 403, 403))

    def test_superuser_has_every_permission(self):
        User.objects.create_superuser('root', password=PASSWORD)
        self.assertEqual(self.statuses(self.login('root')['access']), (404, 404, 404))

    def test_without_token_is_401(self):
        self.assertEqual(self.statuses(), (401, 401, 401))

    def test_invalid_token_is_401(self):
        self.assertEqual(self.statuses('not-a-token'), (401, 401, 401))


class PublicEndpointTests(AuthTestCase):

    def test_public_endpoints_need_no_token(self):
        for url in ('/api/v1/public/categories/', '/api/v1/public/products/'):
            self.assertEqual(self.api.get(url).status_code, 200, url)

    def test_public_endpoint_accepts_a_valid_token(self):
        self.user('reader')
        self.api.credentials(HTTP_AUTHORIZATION=f"Bearer {self.login('reader')['access']}")
        self.assertEqual(self.api.get('/api/v1/public/products/').status_code, 200)

    def test_public_endpoint_with_invalid_token_is_401(self):
        # A token that is sent is always checked, also on public endpoints: the client must refresh or drop it
        self.api.credentials(HTTP_AUTHORIZATION='Bearer expired-or-broken')
        self.assertEqual(self.api.get('/api/v1/public/products/').status_code, 401)


class TokenTests(AuthTestCase):

    def test_wrong_password_is_401(self):
        self.user('alice')
        response = self.api.post('/api/v1/auth/token/', {'username': 'alice', 'password': 'wrong'}, format='json')
        self.assertEqual(response.status_code, 401)

    def test_inactive_user_cannot_log_in(self):
        user = self.user('alice', 'ADMINISTRATOR')
        user.is_active = False
        user.save()
        response = self.api.post('/api/v1/auth/token/', {'username': 'alice', 'password': PASSWORD}, format='json')
        self.assertEqual(response.status_code, 401)

    def test_refresh_rotates_and_old_refresh_token_is_rejected(self):
        self.user('alice')
        old = self.login('alice')['refresh']

        response = self.api.post('/api/v1/auth/token/refresh/', {'refresh': old}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertIn('access', response.data)
        self.assertNotEqual(response.data['refresh'], old)

        again = self.api.post('/api/v1/auth/token/refresh/', {'refresh': old}, format='json')
        self.assertEqual(again.status_code, 401)

    def test_logout_blacklists_refresh_token(self):
        self.user('alice')
        refresh = self.login('alice')['refresh']

        self.assertEqual(self.api.post('/api/v1/auth/logout/', {'refresh': refresh}, format='json').status_code, 200)
        response = self.api.post('/api/v1/auth/token/refresh/', {'refresh': refresh}, format='json')
        self.assertEqual(response.status_code, 401)


test_users_migration = importlib.import_module('apps.accounts.migrations.0003_test_users')


class TestUsersMigrationTests(AuthTestCase):

    def run_migration(self):
        test_users_migration.create_test_users(apps, None)

    @override_settings(CREATE_TEST_USERS=True)
    def test_creates_users_with_roles_and_password_1234(self):
        User.objects.filter(username__in=test_users_migration.TEST_USERS).delete()   # if .env has the flag on
        self.run_migration()

        roles = {user.username: list(user.groups.values_list('name', flat=True))
                 for user in User.objects.filter(username__in=test_users_migration.TEST_USERS)}
        self.assertEqual(roles, {'admin': ['ADMINISTRATOR'], 'manager': ['PRODUCT-MANAGER'],
                                 'merchandiser': ['MERCHANDISER'], 'analyst': ['ANALYST'],
                                 'user1': [], 'user2': [], 'user3': []})
        response = self.api.post('/api/v1/auth/token/', {'username': 'manager', 'password': '1234'}, format='json')
        self.assertEqual(response.status_code, 200)

    @override_settings(CREATE_TEST_USERS=True)
    def test_existing_users_are_not_changed(self):
        User.objects.filter(username='admin').delete()
        User.objects.create_user('admin', password='other')
        self.run_migration()
        admin = User.objects.get(username='admin')
        self.assertTrue(admin.check_password('other'))
        self.assertFalse(admin.groups.exists())

    @override_settings(CREATE_TEST_USERS=False)
    def test_nothing_is_created_when_disabled(self):
        User.objects.filter(username__in=test_users_migration.TEST_USERS).delete()
        self.run_migration()
        self.assertFalse(User.objects.filter(username__in=test_users_migration.TEST_USERS).exists())
