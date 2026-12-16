import logging
from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.attachments.models import Attachment
from apps.attachments.storage import delete_stored_file

logger = logging.getLogger(__name__)


def unused_attachments(created_before):
    """Attachments created before `created_before` that nothing refers to.

    "Refers to" = any foreign key to Attachment in any app (e.g. Product.logo, the product-attachment
    relation table), found through Django's reverse relations, so this app does not import catalog.
    """
    queryset = Attachment.objects.filter(created_on__lt=created_before)
    for relation in Attachment._meta.related_objects:
        queryset = queryset.filter(**{f'{relation.name}__isnull': True})
    return queryset


@shared_task
def delete_orphan_attachments():
    """Delete attachments (row and file) that are not related to any product, are not a product logo,
    and were uploaded at least ATTACHMENT_ORPHAN_AGE_HOURS ago. Scheduled in CELERY_BEAT_SCHEDULE."""
    created_before = timezone.now() - timedelta(hours=settings.ATTACHMENT_ORPHAN_AGE_HOURS)
    candidates = list(unused_attachments(created_before).values_list('id', 'name', 'location'))
    deleted = failed = 0

    for attachment_id, name, path in candidates:
        # 1. The row. Checked again in the DELETE itself: it may have been attached in the meantime.
        try:
            with transaction.atomic():
                count, _ = unused_attachments(created_before).filter(pk=attachment_id).delete()
        except Exception as exc:
            failed += 1
            logger.warning('Orphan attachment id=%s name=%r file=%s was not deleted: %s: %s',
                           attachment_id, name, path, type(exc).__name__, exc, exc_info=True)
            continue
        if not count:
            logger.info('Orphan attachment id=%s name=%r skipped: it is in use now or already deleted',
                        attachment_id, name)
            continue

        # 2. The file, after the row is committed.
        try:
            delete_stored_file(path)
        except Exception as exc:
            failed += 1
            logger.error('Orphan attachment id=%s name=%r: row deleted, but file %s was not deleted: %s: %s',
                         attachment_id, name, path, type(exc).__name__, exc, exc_info=True)
            continue

        deleted += 1
        logger.info('Orphan attachment id=%s name=%r deleted (file %s)', attachment_id, name, path)

    logger.info('Orphan attachments cleanup: %d candidate(s), %d deleted, %d failed',
                len(candidates), deleted, failed)
    return {'candidates': len(candidates), 'deleted': deleted, 'failed': failed}
