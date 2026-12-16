"""Named (advisory) locks in MariaDB: GET_LOCK / RELEASE_LOCK.

A named lock is one global lock identified by a name, shared by all processes that use the
same database server. It does not lock any table or row: it only makes the code that takes it
run one at a time, so every writer that must be serialized has to take the same lock. Reads are
never blocked.

Usage - take the lock outside the transaction, so the transaction is committed before the
lock is released and the next holder sees the committed data:

    with named_lock('catalog_category_tree'):
        with transaction.atomic():
            ...

The lock is released however the block is left (normal end, return, exception). If the
connection or the process dies, MariaDB releases the lock itself.
"""

import logging
from contextlib import contextmanager

from django.db import DatabaseError, connection
from opentelemetry import trace
from rest_framework import status
from rest_framework.exceptions import APIException

logger = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)

MAX_LOCK_NAME_LENGTH = 64   # MariaDB limit for GET_LOCK names


class LockTimeout(APIException):
    """The lock was not acquired within the timeout. In a DRF view it becomes a 503 response."""
    status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    default_detail = 'The resource is busy, try again later.'
    default_code = 'lock_timeout'


@contextmanager
def named_lock(name, timeout=10):
    """Hold the MariaDB named lock `name` for the duration of the `with` block.

    timeout: seconds to wait for the lock; 0 = do not wait. Raises LockTimeout if the lock is
    not acquired in time.
    """
    if not name or len(name) > MAX_LOCK_NAME_LENGTH:
        raise ValueError(f'Lock name must be 1-{MAX_LOCK_NAME_LENGTH} characters: {name!r}')

    # The span's duration is the time spent waiting for the lock
    with tracer.start_as_current_span('named_lock.acquire', attributes={'lock.name': name}):
        with connection.cursor() as cursor:
            cursor.execute('SELECT GET_LOCK(%s, %s)', [name, timeout])
            acquired = cursor.fetchone()[0]
    # 1 = acquired, 0 = timeout, NULL = error (e.g. the waiting query was killed)
    if acquired != 1:
        logger.warning('Named lock %r not acquired within %s s', name, timeout)
        raise LockTimeout(f'Could not acquire lock {name!r} within {timeout} s.')

    logger.info('Named lock %r acquired', name)
    try:
        yield
    finally:
        _release(name)
        logger.info('Named lock %r released', name)


def _release(name):
    try:
        with connection.cursor() as cursor:
            cursor.execute('SELECT RELEASE_LOCK(%s)', [name])
    except DatabaseError:
        # Connection lost: the server has already released the lock with it. Not raised, so
        # that an exception from inside the `with` block is not replaced by this one.
        logger.warning('Could not release named lock %r: connection lost', name, exc_info=True)
