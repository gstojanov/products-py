"""Invalidate the category cache whenever a category is created, changed or deleted.

Signals cover every change made through the ORM (API, Django admin, shell), not only the API.
`QuerySet.update()` and raw SQL do not send signals: call `category_cache.invalidate()` there.
"""

from django.db import transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from apps.catalog.cache import category_cache
from apps.catalog.models import Category


@receiver(post_save, sender=Category)
@receiver(post_delete, sender=Category)
def invalidate_category_cache(sender, **kwargs):
    # After commit: otherwise a read could rebuild the cache from data that is not committed yet.
    transaction.on_commit(category_cache.invalidate)
