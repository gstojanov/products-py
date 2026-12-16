import threading
import uuid
from unittest import mock

from django.db import connection, connections
from django.test import Client, TestCase, TransactionTestCase

from apps.core import health
from apps.core.locks import LockTimeout, named_lock


def try_lock_from_other_connection(name):
    """Try to take the lock with no waiting from another DB connection (thread).
    Returns True if it was free, False if someone else holds it."""
    result = {}

    def run():
        try:
            with named_lock(name, timeout=0):
                result['acquired'] = True
        except LockTimeout:
            result['acquired'] = False
        finally:
            connection.close()

    thread = threading.Thread(target=run)
    thread.start()
    thread.join(timeout=5)
    return result['acquired']


class NamedLockTests(TransactionTestCase):
    """Runs against the real MariaDB."""

    def setUp(self):
        self.name = f'test_{uuid.uuid4().hex[:16]}'

    def test_lock_is_held_inside_block_and_released_after(self):
        with named_lock(self.name):
            self.assertFalse(try_lock_from_other_connection(self.name))
        self.assertTrue(try_lock_from_other_connection(self.name))

    def test_released_after_exception(self):
        with self.assertRaises(ZeroDivisionError):
            with named_lock(self.name):
                1 / 0
        self.assertTrue(try_lock_from_other_connection(self.name))

    def test_released_after_early_return(self):
        def update():
            with named_lock(self.name):
                return 'early'

        self.assertEqual(update(), 'early')
        self.assertTrue(try_lock_from_other_connection(self.name))

    def test_timeout_raises_lock_timeout_with_503(self):
        with named_lock(self.name):
            errors = []

            def run():
                try:
                    with named_lock(self.name, timeout=1):
                        pass
                except LockTimeout as exc:
                    errors.append(exc)
                finally:
                    connection.close()

            thread = threading.Thread(target=run)
            thread.start()
            thread.join(timeout=5)

        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0].status_code, 503)

    def test_waiting_caller_gets_lock_when_released(self):
        holder_released = threading.Event()
        acquired = threading.Event()

        def waiter():
            try:
                with named_lock(self.name, timeout=5):
                    self.assertTrue(holder_released.is_set())   # only after the holder let go
                    acquired.set()
            finally:
                connection.close()

        with named_lock(self.name):
            thread = threading.Thread(target=waiter)
            thread.start()
            self.assertFalse(acquired.wait(timeout=0.3))         # still waiting
            holder_released.set()
        thread.join(timeout=5)
        self.assertTrue(acquired.is_set())

    def test_invalid_name(self):
        for name in ('', 'x' * 65):
            with self.assertRaises(ValueError):
                with named_lock(name):
                    pass


class HealthTests(TestCase):

    def test_live_does_not_use_the_database(self):
        with self.assertNumQueries(0):
            response = self.client.get('/health/live/')

        self.assertEqual((response.status_code, response.json()), (200, {'status': 'ok'}))
        self.assertIn('no-cache', response['Cache-Control'])

    def test_ready_when_the_database_answers(self):
        response = self.client.get('/health/ready/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'status': 'ok', 'checks': {'database': 'ok'}})

    def test_ready_is_503_when_the_database_is_unreachable(self):
        # A real connection to a closed port; the server itself is not touched
        database = connections['default']
        unreachable = type(database)({**database.settings_dict, 'PORT': '1'}, 'default')

        with mock.patch.object(health, 'connections', {'default': unreachable}), \
                self.assertLogs('apps.core.health', 'ERROR'):
            response = self.client.get('/health/ready/')

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {'status': 'error', 'checks': {'database': 'error'}})

    def test_a_bad_token_is_ignored(self):
        response = self.client.get('/health/ready/', HTTP_AUTHORIZATION='Bearer nonsense')

        self.assertEqual(response.status_code, 200)

    def test_only_get_and_head(self):
        client = Client(enforce_csrf_checks=True)
        for url in ('/health/live/', '/health/ready/'):
            self.assertEqual(client.head(url).status_code, 200)
            self.assertEqual(client.post(url).status_code, 405)
