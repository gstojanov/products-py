"""The service keeps working without Redis, and admin writes do not trust the cache.

"Redis down" is a real client pointed at a closed port, so the Redis server is not touched.
"""
from importlib import import_module
from unittest import mock

import redis
from django.conf import settings
from django.test import override_settings
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.accounts.testing import TEST_SUPERUSER
from apps.catalog.api.category_admin_views import CategoryAdminViewSet
from apps.catalog.cache import category_cache
from apps.catalog.models import Category
from apps.catalog.test_categories import CategoryCommittedTestCase, put_category

CLOSED_PORT_URL = 'redis://127.0.0.1:1/0'


def call(method, action, pk=None, data=None):
    request = getattr(APIRequestFactory(), method)('/', data, format='json')
    force_authenticate(request, user=TEST_SUPERUSER)
    kwargs = {} if pk is None else {'pk': pk}
    return CategoryAdminViewSet.as_view({method: action})(request, **kwargs)


class ThreeLevelTestCase(CategoryCommittedTestCase):
    """Adds Food > Sweets > Chocolate to the base categories."""

    def setUp(self):
        super().setUp()
        self.sweets = Category.objects.create(name='Sweets', parent_id=self.food.id)
        self.choco = Category.objects.create(name='Chocolate', parent_id=self.sweets.id)


class RedisDownTests(ThreeLevelTestCase):

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(category_cache, '_client', redis.Redis.from_url(CLOSED_PORT_URL))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_reads_use_the_database_every_time(self):
        with self.assertLogs('apps.catalog.cache', 'WARNING'), self.assertNumQueries(3):
            self.assertEqual(category_cache.get(self.choco.id)['parent']['name'], 'Sweets')
            self.assertEqual(list(category_cache.get_many([self.food.id, 999999])), [self.food.id])
            self.assertEqual([c['name'] for c in category_cache.get_tree()], ['Drinks', 'Food'])

    def test_create_update_and_delete_succeed(self):
        with self.assertLogs('apps.catalog.cache', 'ERROR'):     # invalidation fails
            created = call('post', 'create', data={'name': 'Tea', 'parent_id': self.drinks.id})
            self.assertEqual(created.status_code, 201, created.data)
            self.assertEqual(created.data['parent']['name'], 'Drinks')

            updated = put_category(created.data['id'], {'name': 'Green tea', 'version': 1})
            self.assertEqual(updated.status_code, 200, updated.data)
            self.assertEqual(updated.data['name'], 'Green tea')

            deleted = call('delete', 'destroy', pk=created.data['id'])
            self.assertEqual(deleted.status_code, 204)

        self.assertFalse(Category.objects.filter(pk=created.data['id']).exists())


class StaleCacheTests(ThreeLevelTestCase):
    """`QuerySet.update()` sends no signal, so the cache keeps the old data."""

    def test_loop_check_reads_the_database(self):
        category_cache.get_tree()
        Category.objects.filter(pk=self.drinks.id).update(parent_id=self.choco.id)

        response = put_category(self.food.id, {'name': 'Food', 'parent_id': self.drinks.id, 'version': 1})

        self.assertEqual(response.status_code, 400, response.data)

    def test_parent_check_reads_the_database(self):
        category_cache.get_tree()
        with mock.patch.object(category_cache, 'invalidate'):    # a lost invalidation
            Category.objects.filter(pk=self.drinks.id).delete()

        response = call('post', 'create', data={'name': 'Tea', 'parent_id': self.drinks.id})

        self.assertEqual((response.status_code, response.data['detail']), (400, 'Parent category does not exist.'))

    def test_fresh_read_updates_the_cache(self):
        category_cache.get_tree()
        Category.objects.filter(pk=self.drinks.id).update(name='Beverages')
        self.assertEqual(category_cache.get(self.drinks.id)['name'], 'Drinks')          # stale

        self.assertEqual(category_cache.get(self.drinks.id, fresh=True)['name'], 'Beverages')
        with self.assertNumQueries(0):
            self.assertEqual(category_cache.get(self.drinks.id)['name'], 'Beverages')   # re-cached

    def test_write_response_is_not_stale(self):
        category_cache.get_tree()
        with mock.patch.object(category_cache, 'invalidate'):    # a lost invalidation
            response = put_category(self.drinks.id, {'name': 'Beverages', 'version': 1})

        self.assertEqual(response.data['name'], 'Beverages')


class SessionWithoutRedisTests(CategoryCommittedTestCase):

    def test_session_is_saved_and_loaded_from_the_database(self):
        caches = {'default': {**settings.CACHES['default'], 'LOCATION': CLOSED_PORT_URL}}
        with override_settings(CACHES=caches), self.assertLogs('django_redis', 'ERROR'):
            store_class = import_module(settings.SESSION_ENGINE).SessionStore
            session = store_class()
            session['key'] = 'value'
            session.save()

            self.assertEqual(store_class(session.session_key)['key'], 'value')
