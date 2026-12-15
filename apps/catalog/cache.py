"""Redis cache for categories.

Categories change rarely and are read very often (every product needs its category and
all of that category's parents), so every category read is served from Redis.

How it works:
- The whole category table is loaded from the database in one query and stored in Redis:
  - `items`: a hash with one field per category id. Each value is the category with its
    whole parent chain up to the root (same shape as `CategoryResponse`), so one lookup
    returns everything and no tree walking is needed at read time.
  - `tree`: all categories as a tree of root categories with nested `children`.
- Any change to a category (create / update / delete) invalidates the cache. Nothing is
  rebuilt at that moment; the next read rebuilds it from the database.
- Invalidation increments a generation number that is part of every key. Readers use the
  current generation, so a rebuild that was running while a change happened writes to the
  old generation, which nobody reads any more. Old generations expire through their TTL.
"""

import json
from collections import defaultdict

from django_redis import get_redis_connection

from apps.catalog.models import Category

CATEGORY_FIELDS = ('id', 'name', 'description', 'version', 'position')


class CategoryCache:
    KEY_PREFIX = 'catalog:categories'
    # Safety net and cleanup of old generations; data is replaced on every change anyway.
    TTL_SECONDS = 24 * 60 * 60

    def __init__(self, client=None):
        self._client = client

    @property
    def client(self):
        if self._client is None:
            self._client = get_redis_connection('default')
        return self._client

    # --- Reading -----------------------------------------------------------------------

    def get(self, category_id):
        """Category with its whole parent chain, or None if it does not exist."""
        return self.get_many([category_id]).get(int(category_id))

    def get_many(self, category_ids):
        """{id: category with parent chain} for the given ids; unknown ids are left out.

        One Redis round trip for any number of ids, e.g. for the categories of a product list.
        """
        ids = list(dict.fromkeys(int(i) for i in category_ids))
        if not ids:
            return {}

        generation = self._generation()
        values = self.client.hmget(self._items_key(generation), ids)

        if any(value is None for value in values) and not self._is_built(generation):
            items = self._build(generation)['items']
            return {i: items[i] for i in ids if i in items}

        return {i: json.loads(value) for i, value in zip(ids, values) if value is not None}

    def get_tree(self):
        """All categories as a list of root categories with nested `children`."""
        generation = self._generation()
        raw = self.client.get(self._tree_key(generation))
        if raw is None:
            return self._build(generation)['tree']
        return json.loads(raw)

    def with_descendants(self, category_ids):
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

        walk(self.get_tree())
        return result

    # --- Invalidation ------------------------------------------------------------------

    def invalidate(self):
        """Drop the cached categories; the next read rebuilds them from the database."""
        self.client.incr(self._generation_key())

    # --- Building ----------------------------------------------------------------------

    def _build(self, generation):
        rows = list(Category.objects.values(*CATEGORY_FIELDS, 'parent_id'))
        items, tree = build_categories(rows)

        pipe = self.client.pipeline(transaction=True)
        items_key = self._items_key(generation)
        if items:
            pipe.hset(items_key, mapping={cid: json.dumps(item) for cid, item in items.items()})
            pipe.expire(items_key, self.TTL_SECONDS)
        # Written last in the same transaction: its presence means the build is complete.
        pipe.set(self._tree_key(generation), json.dumps(tree), ex=self.TTL_SECONDS)
        pipe.execute()

        return {'items': items, 'tree': tree}

    # --- Keys --------------------------------------------------------------------------

    def _generation(self):
        return int(self.client.get(self._generation_key()) or 0)

    def _is_built(self, generation):
        return bool(self.client.exists(self._tree_key(generation)))

    def _generation_key(self):
        return f'{self.KEY_PREFIX}:generation'

    def _items_key(self, generation):
        return f'{self.KEY_PREFIX}:{generation}:items'

    def _tree_key(self, generation):
        return f'{self.KEY_PREFIX}:{generation}:tree'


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
