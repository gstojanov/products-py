import threading
import time
import uuid
from unittest import mock

from django.db import connection, transaction
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.accounts.testing import TEST_SUPERUSER

from apps.catalog.api.category_admin_views import CategoryAdminViewSet
from apps.catalog.api.category_public_views import CategoryPublicViewSet
from apps.catalog.cache import category_cache
from apps.catalog.models import Category


class IsolatedCategoryCacheMixin:
    """Gives each test a Redis key prefix of its own on the real Redis (REDIS_URL),
    deleted afterwards, so tests never touch the real category cache."""

    def isolate_category_cache(self):
        prefix = f'test:{uuid.uuid4().hex}:catalog:categories'
        patcher = mock.patch.object(category_cache, 'KEY_PREFIX', prefix)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._delete_keys, prefix)

    @staticmethod
    def _delete_keys(prefix):
        keys = list(category_cache.client.scan_iter(match=f'{prefix}:*'))
        if keys:
            category_cache.client.delete(*keys)


def put_category(pk, data):
    request = APIRequestFactory().put(f'/api/v1/admin/categories/{pk}/', data, format='json')
    force_authenticate(request, user=TEST_SUPERUSER)
    return CategoryAdminViewSet.as_view({'put': 'update'})(request, pk=pk)


class CategoryTestCase(IsolatedCategoryCacheMixin, TestCase):
    """Runs against the real MariaDB (test database) and the real Redis."""

    def setUp(self):
        self.isolate_category_cache()
        with self.captureOnCommitCallbacks(execute=True):
            self.food = Category.objects.create(name='Food', description='All food')
            self.sweets = Category.objects.create(name='Sweets', parent_id=self.food.id)
            self.choco = Category.objects.create(name='Chocolate', parent_id=self.sweets.id)
            self.drinks = Category.objects.create(name='Drinks')


class CategoryCacheTests(CategoryTestCase):

    def test_category_has_full_parent_chain(self):
        category = category_cache.get(self.choco.id)

        self.assertEqual(category['name'], 'Chocolate')
        self.assertEqual(category['parent']['name'], 'Sweets')
        self.assertEqual(category['parent']['parent'],
                         {'id': self.food.id, 'name': 'Food', 'description': 'All food',
                          'version': 1, 'position': 0, 'parent': None})

    def test_reads_after_first_are_served_from_cache(self):
        with self.assertNumQueries(1):          # builds the cache
            category_cache.get(self.choco.id)
        with self.assertNumQueries(0):
            category_cache.get(self.sweets.id)
            category_cache.get_many([self.food.id, self.drinks.id])
            category_cache.get_tree()

    def test_unknown_category_returns_none_without_rebuild(self):
        category_cache.get(self.food.id)
        with self.assertNumQueries(0):
            self.assertIsNone(category_cache.get(999999))

    def test_tree(self):
        tree = category_cache.get_tree()

        self.assertEqual([c['name'] for c in tree], ['Drinks', 'Food'])     # roots, sorted by name
        food = tree[1]
        self.assertEqual(food['children'][0]['name'], 'Sweets')
        self.assertEqual(food['children'][0]['children'][0]['name'], 'Chocolate')

    def test_siblings_sorted_by_position_then_name(self):
        with self.captureOnCommitCallbacks(execute=True):
            Category.objects.create(name='Water', parent_id=self.drinks.id, position=1)
            Category.objects.create(name='juice', parent_id=self.drinks.id, position=2)
            Category.objects.create(name='Coffee', parent_id=self.drinks.id, position=2)
            Category.objects.create(name='Beer', parent_id=self.drinks.id, position=3)
            Category.objects.create(name='Tea', parent_id=self.drinks.id, position=-1)
            Category.objects.create(name='Alcohol', position=5)               # root

        tree = category_cache.get_tree()

        # roots: Drinks and Food have position 0 -> by name; Alcohol has position 5 -> last
        self.assertEqual([c['name'] for c in tree], ['Drinks', 'Food', 'Alcohol'])
        # same position (2): by name, case-insensitive ('Coffee' before 'juice')
        self.assertEqual([c['name'] for c in tree[0]['children']],
                         ['Tea', 'Water', 'Coffee', 'juice', 'Beer'])

    def test_change_invalidates_and_next_read_rebuilds(self):
        self.assertEqual(category_cache.get(self.choco.id)['parent']['parent']['name'], 'Food')

        with self.captureOnCommitCallbacks(execute=True):
            self.food.name = 'Groceries'
            self.food.save()

        with self.assertNumQueries(1):
            self.assertEqual(category_cache.get(self.choco.id)['parent']['parent']['name'], 'Groceries')

    def test_delete_invalidates(self):
        drinks_id = self.drinks.id          # delete() sets the instance id to None
        self.assertIsNotNone(category_cache.get(drinks_id))
        with self.captureOnCommitCallbacks(execute=True):
            self.drinks.delete()
        self.assertIsNone(category_cache.get(drinks_id))


class CategoryAdminUpdateTests(CategoryTestCase):
    """PUT /api/v1/admin/categories/{id}/ — order of checks: 400, then 404, then 409."""

    def put(self, pk, data):
        return put_category(pk, data)

    def test_update_increments_version(self):
        response = self.put(self.drinks.id, {'name': 'Beverages', 'version': 1})

        self.assertEqual(response.status_code, 200, response.data)
        self.drinks.refresh_from_db()
        self.assertEqual((self.drinks.name, self.drinks.version), ('Beverages', 2))

    def test_stale_version_is_409(self):
        response = self.put(self.drinks.id, {'name': 'Beverages', 'version': 7})

        self.assertEqual(response.status_code, 409)
        self.drinks.refresh_from_db()
        self.assertEqual(self.drinks.name, 'Drinks')

    def test_unknown_category_is_404(self):
        self.assertEqual(self.put(999999, {'name': 'X', 'version': 1}).status_code, 404)

    def test_missing_version_is_400(self):
        self.assertEqual(self.put(self.drinks.id, {'name': 'Beverages'}).status_code, 400)

    def test_invalid_request_is_400_even_with_stale_version(self):
        self.assertEqual(self.put(self.drinks.id, {'version': 7}).status_code, 400)   # no name

    def test_invalid_request_for_unknown_category_is_400(self):
        self.assertEqual(self.put(999999, {'version': 1}).status_code, 400)


def post_category(data):
    request = APIRequestFactory().post('/api/v1/admin/categories/', data, format='json')
    force_authenticate(request, user=TEST_SUPERUSER)
    return CategoryAdminViewSet.as_view({'post': 'create'})(request)


class CategoryCommittedTestCase(IsolatedCategoryCacheMixin, TransactionTestCase):
    """Real commits, so the on_commit cache invalidation runs inside the request, as in production.
    Needed to check the response of a write: it is read from the cache after the commit.
    (In TestCase nothing is committed, so the cache would still hold the old data.)"""

    def setUp(self):
        self.isolate_category_cache()
        self.food = Category.objects.create(name='Food', description='All food')
        self.drinks = Category.objects.create(name='Drinks')


class CategoryAdminCreateTests(CategoryCommittedTestCase):
    """POST /api/v1/admin/categories/"""

    def test_position_defaults_to_0(self):
        response = post_category({'name': 'Fruit', 'parent_id': self.food.id})

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual((response.data['position'], response.data['parent']['name']), (0, 'Food'))

    def test_position_is_saved(self):
        response = post_category({'name': 'Fruit', 'position': 3})

        self.assertEqual((response.status_code, response.data['position']), (201, 3))
        self.assertEqual(Category.objects.get(pk=response.data['id']).position, 3)

    def test_unknown_parent_is_400(self):
        self.assertEqual(post_category({'name': 'Fruit', 'parent_id': 999999}).status_code, 400)
        self.assertFalse(Category.objects.filter(name='Fruit').exists())


class CategoryAdminUpdateResponseTests(CategoryCommittedTestCase):
    """PUT response is read from the cache after the commit: it must show the new data."""

    def test_position_is_updated_and_kept_when_omitted(self):
        response = put_category(self.drinks.id, {'name': 'Drinks', 'position': 7, 'version': 1})
        self.assertEqual((response.status_code, response.data['position']), (200, 7))

        response = put_category(self.drinks.id, {'name': 'Beverages', 'version': 2})   # no position
        self.assertEqual(response.status_code, 200)
        self.assertEqual((response.data['name'], response.data['position'], response.data['version']),
                         ('Beverages', 7, 3))


def get_category(pk):
    request = APIRequestFactory().get(f'/api/v1/admin/categories/{pk}/')
    force_authenticate(request, user=TEST_SUPERUSER)
    return CategoryAdminViewSet.as_view({'get': 'retrieve'})(request, pk=pk)


class CategoryAdminRetrieveTests(CategoryTestCase):
    """GET /api/v1/admin/categories/{id}/"""

    def test_returns_category_with_parent_chain(self):
        response = get_category(self.choco.id)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['name'], 'Chocolate')
        self.assertEqual(response.data['parent']['name'], 'Sweets')
        self.assertEqual(response.data['parent']['parent']['name'], 'Food')
        self.assertIsNone(response.data['parent']['parent']['parent'])

    def test_root_category_has_no_parent(self):
        response = get_category(self.drinks.id)

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data['parent'])

    def test_unknown_category_is_404(self):
        self.assertEqual(get_category(999999).status_code, 404)


class CategoryPublicTreeTests(CategoryTestCase):
    """GET /api/v1/public/categories/"""

    def get_tree(self):
        request = APIRequestFactory().get('/api/v1/public/categories/')
        return CategoryPublicViewSet.as_view({'get': 'list'})(request)

    def test_returns_whole_tree_sorted_by_name(self):
        response = self.get_tree()

        self.assertEqual(response.status_code, 200)
        self.assertEqual([root['name'] for root in response.data], ['Drinks', 'Food'])
        food = response.data[1]
        self.assertEqual(food['children'][0]['name'], 'Sweets')
        self.assertEqual(food['children'][0]['children'][0]['name'], 'Chocolate')
        self.assertEqual(food['children'][0]['children'][0]['children'], [])

    def test_does_not_expose_version(self):
        def keys(nodes):
            for node in nodes:
                yield set(node)
                yield from keys(node['children'])

        for node_keys in keys(self.get_tree().data):
            self.assertEqual(node_keys, {'id', 'name', 'description', 'children'})

    def test_served_from_cache(self):
        self.get_tree()                       # builds the cache
        with self.assertNumQueries(0):
            self.assertEqual(self.get_tree().status_code, 200)


def delete_category(pk):
    request = APIRequestFactory().delete(f'/api/v1/admin/categories/{pk}/')
    force_authenticate(request, user=TEST_SUPERUSER)
    return CategoryAdminViewSet.as_view({'delete': 'destroy'})(request, pk=pk)


class CategoryAdminDeleteTests(CategoryTestCase):
    """DELETE /api/v1/admin/categories/{id}/"""

    def test_delete_leaf_is_204_and_removes_it_from_cache(self):
        self.assertIsNotNone(category_cache.get(self.choco.id))   # cache built

        with self.captureOnCommitCallbacks(execute=True):
            response = delete_category(self.choco.id)

        self.assertEqual(response.status_code, 204)
        self.assertFalse(Category.objects.filter(pk=self.choco.id).exists())
        self.assertIsNone(category_cache.get(self.choco.id))
        self.assertIsNotNone(category_cache.get(self.sweets.id))  # its parent is kept

    def test_category_with_subcategories_is_409(self):
        response = delete_category(self.sweets.id)

        self.assertEqual(response.status_code, 409)
        self.assertTrue(Category.objects.filter(pk=self.sweets.id).exists())

    def test_unknown_category_is_404(self):
        self.assertEqual(delete_category(999999).status_code, 404)


class CategoryAdminConcurrentUpdateTests(IsolatedCategoryCacheMixin, TransactionTestCase):
    """Two updates of the same category with the same version, at the same time:
    only the first may succeed, the second must get 409 (no lost update).

    TransactionTestCase: data is really committed, so a second DB connection (thread) sees it.
    """

    def setUp(self):
        self.isolate_category_cache()
        self.drinks = Category.objects.create(name='Drinks')

    def test_second_update_with_same_version_waits_and_gets_409(self):
        first_has_lock = threading.Event()
        first_result = {}

        def first_update():
            # Same steps as the view: lock, check version 1, change, save; but holds the lock
            # long enough for the second request to arrive in between.
            try:
                with transaction.atomic():
                    category = Category.objects.select_for_update().get(pk=self.drinks.pk)
                    first_has_lock.set()
                    time.sleep(0.5)
                    category.name = 'Beverages'
                    category.version += 1
                    category.save()
                first_result['ok'] = True
            finally:
                connection.close()      # each thread has its own DB connection

        thread = threading.Thread(target=first_update)
        thread.start()
        self.assertTrue(first_has_lock.wait(timeout=5))

        # Arrives while the first update holds the lock, with the same (old) version 1
        started = time.monotonic()
        response = put_category(self.drinks.pk, {'name': 'Drinks', 'description': 'Soft drinks', 'version': 1})
        waited = time.monotonic() - started
        thread.join(timeout=5)

        self.assertTrue(first_result.get('ok'))
        self.assertEqual(response.status_code, 409, response.data)
        self.assertGreater(waited, 0.3)          # it waited for the lock instead of reading stale data
        self.drinks.refresh_from_db()
        self.assertEqual((self.drinks.name, self.drinks.description, self.drinks.version),
                         ('Beverages', None, 2))   # first update kept, nothing overwritten

    # --- The lock must be released however the update ends -----------------------------------

    def assert_row_not_locked(self, pk):
        """From another DB connection, lock the row with NOWAIT: fails at once if still locked."""
        errors = []

        def try_lock():
            try:
                with transaction.atomic():
                    Category.objects.select_for_update(nowait=True).get(pk=pk)
            except Exception as exc:        # DatabaseError if the row is still locked
                errors.append(exc)
            finally:
                connection.close()

        thread = threading.Thread(target=try_lock)
        thread.start()
        thread.join(timeout=5)
        self.assertEqual(errors, [])

    def test_lock_released_after_409(self):
        response = put_category(self.drinks.pk, {'name': 'X', 'version': 7})
        self.assertEqual(response.status_code, 409)
        self.assert_row_not_locked(self.drinks.pk)

    def test_lock_released_after_success(self):
        response = put_category(self.drinks.pk, {'name': 'Beverages', 'version': 1})
        self.assertEqual(response.status_code, 200)
        self.assert_row_not_locked(self.drinks.pk)

    def test_lock_released_after_exception(self):
        # save() fails inside the locked block
        with mock.patch.object(Category, 'save', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                put_category(self.drinks.pk, {'name': 'Beverages', 'version': 1})
        self.assert_row_not_locked(self.drinks.pk)
        self.drinks.refresh_from_db()
        self.assertEqual((self.drinks.name, self.drinks.version), ('Drinks', 1))   # rolled back
