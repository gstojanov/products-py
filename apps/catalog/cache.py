"""Redis cache for categories.

Categories change rarely and are read very often (every product needs its category and
all of that category's parents), so category reads are served from Redis. The cache only
makes reads faster: if Redis fails, the data is read from the database.

How it works:
- One key holds one JSON object with everything:
  - `items`: {id: category with its whole parent chain up to the root} (same shape as
    `CategoryResponse`)
  - `tree`: all categories as a tree of root categories with nested `children`
- A read takes the object from Redis. If it is not there, or Redis raises, the whole
  category table is loaded in one query, the object is built, cached if possible and used.
- Any change to a category deletes the key; the next read rebuilds it.
- Accepted limits: a rebuild that overlaps a change, or a failed deletion, can leave old
  data in the cache until the TTL expires.
- `fresh=True` (every read method): read from the database and re-cache, for decisions
  that must see the committed data (admin checks inside the category lock, write responses).

Callers never deal with Redis or the database directly: Redis failures and the fallback to
the database are handled here.
"""

import json
import logging
import time
from collections import defaultdict

from django_redis import get_redis_connection
from opentelemetry import trace
from redis.exceptions import RedisError

from apps.catalog.models import Category

CATEGORY_FIELDS = ('id', 'name', 'description', 'version', 'position')

logger = logging.getLogger(__name__)
tracer = trace.get_tracer(__name__)


class CategoryCache:
    KEY = 'catalog:categories'
    # Limits how long old data can stay if an invalidation was lost.
    TTL_SECONDS = 5 * 60

    def __init__(self, client=None):
        self._client = client

    @property
    def client(self):
        if self._client is None:
            self._client = get_redis_connection('default')
        return self._client

    # --- Reading -----------------------------------------------------------------------

    def get(self, category_id, fresh=False):
        """Category with its whole parent chain, or None if it does not exist."""
        return self.get_many([category_id], fresh).get(int(category_id))

    def get_many(self, category_ids, fresh=False):
        """{id: category with parent chain} for the given ids; unknown ids are left out.

        One cache read for any number of ids, e.g. for the categories of a product list.
        """
        ids = list(dict.fromkeys(int(i) for i in category_ids))
        if not ids:
            return {}

        items = self._load(fresh)['items']
        return {i: items[str(i)] for i in ids if str(i) in items}

    def get_tree(self, fresh=False):
        """All categories as a list of root categories with nested `children`."""
        return self._load(fresh)['tree']

    def with_descendants(self, category_ids, fresh=False):
        """The given category ids plus the ids of all their subcategories, at any depth.
        Unknown ids are kept as they are: they match nothing when used in a filter."""
        result = set()
        for id in category_ids:
            result.add(int(id))

        def walk(nodes):
            for node in nodes:
                if (node['id'] in result):
                    for child in node['children']:
                        result.add(child['id'])
                walk(node['children'])

        walk(self.get_tree(fresh))
        return result

    def is_same_or_descendant(self, category_id, other_id, fresh=False):
        """True if `other_id` is the category itself or any of its descendants (children,
        grandchildren, ...), i.e. making `other_id` the parent would create a loop.
        Walks up the parent chain of `other_id` (loops in bad data are already cut there)."""
        node = self.get(other_id, fresh)
        while node is not None:
            if node['id'] == category_id:
                return True
            node = node['parent']
        return False

    # --- Invalidation ------------------------------------------------------------------

    def invalidate(self):
        """Drop the cached categories; the next read rebuilds them from the database.

        Does not raise: it runs after the commit, so the change is already saved.
        """
        try:
            self.client.delete(self.KEY)
            logger.debug('Category cache invalidated')
        except RedisError as exc:
            logger.error('Category cache was not invalidated, it may be stale for up to %s s: %s: %s',
                         self.TTL_SECONDS, type(exc).__name__, exc, exc_info=True)

    # --- Loading -----------------------------------------------------------------------

    def _load(self, fresh=False):
        """The cached object; built from the database if `fresh`, if it is missing or if Redis fails."""
        if fresh:
            return self._build()
        try:
            raw = self.client.get(self.KEY)
            if raw is not None:
                logger.debug('Category cache hit')
                return json.loads(raw)
        except RedisError as exc:
            logger.warning('Category cache read failed: %s: %s', type(exc).__name__, exc)
        return self._build()

    @tracer.start_as_current_span('category_cache.build')
    def _build(self):
        started = time.monotonic()
        rows = list(Category.objects.values(*CATEGORY_FIELDS, 'parent_id'))
        items, tree = build_categories(rows)
        # String keys, as in the object read back from JSON
        data = {'items': {str(cid): item for cid, item in items.items()}, 'tree': tree}
        try:
            self.client.set(self.KEY, json.dumps(data), ex=self.TTL_SECONDS)
            logger.info('Category cache rebuilt')
        except RedisError as exc:
            logger.warning('Category cache write failed: %s: %s', type(exc).__name__, exc)
        logger.debug('Categories loaded from the database',
                     extra={'categories': len(rows), 'duration_ms': round((time.monotonic() - started) * 1000)})
        return data


def sibling_order(row):
    """Sort key for categories with the same parent: position, then name (case-insensitive);
    id only makes the order stable when both are equal."""
    return row['position'], row['name'].casefold(), row['id']


def build_categories(rows):
    """From flat rows (with `parent_id`) build:
    - nodes_with_parent: {id: category with nested `parent` chain up to the root}
    - tree:  root categories with nested `children`; siblings sorted by position, then by name
    """
    rows_by_id = {row['id']: row for row in rows}
    nodes_with_parent = {}

    def fields(row):
        return {field: row[field] for field in CATEGORY_FIELDS}

    def with_parents(category_id, path):
        if category_id in nodes_with_parent:
            return nodes_with_parent[category_id]
        row = rows_by_id[category_id]
        parent_id = row['parent_id']
        parent = None
        # `path` guards against a parent loop in bad data (A -> B -> A)
        if parent_id in rows_by_id and parent_id not in path:
            parent = with_parents(parent_id, path | {category_id})
        nodes_with_parent[category_id] = {**fields(row), 'parent': parent}
        return nodes_with_parent[category_id]

    for category_id in rows_by_id:
        with_parents(category_id, frozenset())

    children = defaultdict(list)
    for row in sorted(rows, key=sibling_order):
        parent_id = row['parent_id'] if row['parent_id'] in rows_by_id else None
        children[parent_id].append(row['id'])

    def node(category_id, path):
        return {
            **fields(rows_by_id[category_id]),
            'children': [node(c, path | {category_id}) for c in children[category_id] if c not in path],
        }

    tree = [node(category_id, frozenset()) for category_id in children[None]]
    return nodes_with_parent, tree


# Shared instance used by the API and by the invalidation signals.
category_cache = CategoryCache()
