import io
import re
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models import QuerySet
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient, APIRequestFactory, force_authenticate

from apps.accounts.testing import TEST_SUPERUSER
from apps.attachments.api.admin_views import AttachmentAdminViewSet
from apps.attachments.api.public_views import AttachmentPublicViewSet
from apps.attachments.models import Attachment
from apps.attachments.tasks import delete_orphan_attachments
from apps.attachments.validation import detect_content_type

factory = APIRequestFactory()


def image_bytes(fmt='PNG'):
    buffer = io.BytesIO()
    Image.new('RGB', (4, 4), 'red').save(buffer, fmt)
    return buffer.getvalue()


PDF_BYTES = b'%PDF-1.4\n1 0 obj << >> endobj\ntrailer << >>\n%%EOF\n'


def upload(content, name='logo.png', client_type='image/png', **fields):
    data = {'file': SimpleUploadedFile(name, content, content_type=client_type), **fields}
    request = factory.post('/api/v1/admin/attachments/', data, format='multipart')
    force_authenticate(request, user=TEST_SUPERUSER)
    return AttachmentAdminViewSet.as_view({'post': 'create'})(request)


def admin_get(pk):
    request = factory.get(f'/x/{pk}/')
    force_authenticate(request, user=TEST_SUPERUSER)
    return AttachmentAdminViewSet.as_view({'get': 'retrieve'})(request, pk=pk)


def public_get(pk):
    return AttachmentPublicViewSet.as_view({'get': 'retrieve'})(factory.get(f'/x/{pk}/'), pk=pk)


def patch(pk, data):
    request = factory.patch(f'/x/{pk}/', data, format='json')
    force_authenticate(request, user=TEST_SUPERUSER)
    return AttachmentAdminViewSet.as_view({'patch': 'partial_update'})(request, pk=pk)


def delete(pk):
    request = factory.delete(f'/x/{pk}/')
    force_authenticate(request, user=TEST_SUPERUSER)
    return AttachmentAdminViewSet.as_view({'delete': 'destroy'})(request, pk=pk)


class AttachmentTestCase(TestCase):
    """Real MariaDB (test database); files go to a temporary MEDIA_ROOT, removed afterwards."""

    def setUp(self):
        self.media_root = tempfile.mkdtemp(prefix='test-media-')
        self.addCleanup(shutil.rmtree, self.media_root, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=self.media_root)
        override.enable()
        self.addCleanup(override.disable)

    def stored(self, attachment_or_path):
        path = getattr(attachment_or_path, 'location', attachment_or_path)
        return Path(self.media_root, str(path)).exists()

    def create_attachment(self, content=None, **fields):
        response = upload(content or image_bytes(), **fields)
        self.assertEqual(response.status_code, 201, response.data)
        return Attachment.objects.get(pk=response.data['id'])


class DetectContentTypeTests(TestCase):

    def test_detects_from_content(self):
        for content, expected in [(image_bytes('PNG'), 'image/png'), (image_bytes('JPEG'), 'image/jpeg'),
                                  (image_bytes('WEBP'), 'image/webp'), (PDF_BYTES, 'application/pdf'),
                                  (b'just some text', None), (b'', None)]:
            file = io.BytesIO(content)
            self.assertEqual(detect_content_type(file), expected)
            self.assertEqual(file.tell(), 0)        # read position restored


class AttachmentCreateTests(AttachmentTestCase):
    """POST /api/v1/admin/attachments/ (multipart)"""

    def test_upload_stores_file_and_metadata(self):
        content = image_bytes()
        response = upload(content, name='Logo ACME.png', description='Main logo')

        self.assertEqual(response.status_code, 201, response.data)
        data = response.data
        self.assertEqual((data['name'], data['description'], data['size'], data['content_type'], data['version']),
                         ('Logo ACME.png', 'Main logo', len(content), 'image/png', 1))
        attachment = Attachment.objects.get(pk=data['id'])
        # Generated path: never the client's name
        self.assertRegex(attachment.location.name, r'^attachments/\d{4}/\d{2}/[0-9a-f]{32}\.png$')
        self.assertEqual(data['url'], '/media/' + attachment.location.name)
        self.assertEqual(Path(self.media_root, attachment.location.name).read_bytes(), content)

    def test_name_is_optional_and_defaults_to_file_name(self):
        response = upload(PDF_BYTES, name='manual.pdf', client_type='application/pdf')

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual((response.data['name'], response.data['content_type']), ('manual.pdf', 'application/pdf'))

    def test_client_content_type_and_extension_are_not_trusted(self):
        response = upload(image_bytes('JPEG'), name='photo.pdf', client_type='application/pdf')

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['content_type'], 'image/jpeg')
        self.assertTrue(Attachment.objects.get(pk=response.data['id']).location.name.endswith('.jpg'))

    def test_unsupported_type_is_400(self):
        response = upload(b'not an image at all', name='fake.png', client_type='image/png')

        self.assertEqual(response.status_code, 400)
        self.assertIn('file', response.data['errors'])
        self.assertFalse(Attachment.objects.exists())

    def test_too_large_is_400(self):
        with override_settings(ATTACHMENT_MAX_SIZE=10):
            response = upload(image_bytes())

        self.assertEqual(response.status_code, 400)
        self.assertIn('too large', str(response.data['errors']['file']))

    def test_missing_file_is_400(self):
        request = factory.post('/api/v1/admin/attachments/', {'name': 'x'}, format='multipart')
        force_authenticate(request, user=TEST_SUPERUSER)
        response = AttachmentAdminViewSet.as_view({'post': 'create'})(request)

        self.assertEqual(response.status_code, 400)

    def test_file_removed_if_row_cannot_be_saved(self):
        with mock.patch.object(Attachment, 'save_base', side_effect=RuntimeError('db down')):
            with self.assertRaises(RuntimeError):
                upload(image_bytes())

        stored = [p for p in Path(self.media_root).rglob('*') if p.is_file()]
        self.assertEqual(stored, [])


class AttachmentGetTests(AttachmentTestCase):

    def test_public_get_has_no_version(self):
        attachment = self.create_attachment(name='logo.png')
        response = public_get(attachment.id)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.data),
                         {'id', 'name', 'description', 'size', 'content_type', 'url', 'created_on'})

    def test_admin_get_has_version(self):
        attachment = self.create_attachment()
        self.assertEqual(admin_get(attachment.id).data['version'], 1)

    def test_unknown_is_404(self):
        self.assertEqual(public_get(999999).status_code, 404)
        self.assertEqual(admin_get(999999).status_code, 404)


class AttachmentUpdateTests(AttachmentTestCase):
    """PATCH /api/v1/admin/attachments/{id}/ — order of checks: 400, then 404, then 409."""

    def test_updates_metadata_and_version_keeps_file(self):
        attachment = self.create_attachment(name='old.png')
        path = attachment.location.name

        response = patch(attachment.id, {'name': 'new.png', 'description': 'New', 'version': 1})

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data['name'], response.data['description'], response.data['version']),
                         ('new.png', 'New', 2))
        attachment.refresh_from_db()
        self.assertEqual(attachment.location.name, path)
        self.assertTrue(self.stored(attachment))

    def test_changes_only_fields_sent(self):
        attachment = self.create_attachment(name='old.png')
        Attachment.objects.filter(pk=attachment.pk).update(description='Old')

        response = patch(attachment.id, {'description': 'New', 'version': 1})

        self.assertEqual(response.status_code, 200, response.data)
        attachment.refresh_from_db()
        self.assertEqual((attachment.name, attachment.description, attachment.version), ('old.png', 'New', 2))

    def test_put_is_not_allowed(self):
        attachment = self.create_attachment()
        client = APIClient()
        client.force_authenticate(user=TEST_SUPERUSER)
        response = client.put(f'/api/v1/admin/attachments/{attachment.id}/', {'name': 'x', 'version': 1}, format='json')
        self.assertEqual(response.status_code, 405)

    def test_stale_version_is_409(self):
        attachment = self.create_attachment(name='old.png')
        self.assertEqual(patch(attachment.id, {'name': 'new.png', 'version': 5}).status_code, 409)
        attachment.refresh_from_db()
        self.assertEqual(attachment.name, 'old.png')

    def test_unknown_is_404(self):
        self.assertEqual(patch(999999, {'name': 'x', 'version': 1}).status_code, 404)

    def test_missing_version_is_400(self):
        attachment = self.create_attachment()
        self.assertEqual(patch(attachment.id, {'name': 'x'}).status_code, 400)


class AttachmentDeleteTests(AttachmentTestCase):

    def test_deletes_row_and_file_after_commit(self):
        attachment = self.create_attachment()
        self.assertTrue(self.stored(attachment))

        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            response = delete(attachment.id)
        self.assertEqual(response.status_code, 204)
        self.assertFalse(Attachment.objects.filter(pk=attachment.id).exists())
        self.assertTrue(self.stored(attachment))          # file still there until the commit

        for callback in callbacks:
            callback()
        self.assertFalse(self.stored(attachment))

    def test_storage_error_after_commit_is_logged_not_raised(self):
        attachment = self.create_attachment()
        with mock.patch('apps.attachments.api.admin_views.delete_stored_file', side_effect=OSError('disk error')):
            with self.assertLogs('apps.attachments', 'ERROR') as logs:
                with self.captureOnCommitCallbacks(execute=True):
                    response = delete(attachment.id)

        self.assertEqual(response.status_code, 204)
        self.assertIn('disk error', logs.output[0])

    def test_unknown_is_404(self):
        self.assertEqual(delete(999999).status_code, 404)


class DeleteOrphanAttachmentsTests(AttachmentTestCase):

    def make_old(self, attachment, hours=25):
        Attachment.objects.filter(pk=attachment.pk).update(created_on=timezone.now() - timedelta(hours=hours))

    def test_deletes_old_unused_and_keeps_recent(self):
        old = self.create_attachment(name='old.png')
        recent = self.create_attachment(name='recent.png')
        self.make_old(old, hours=25)
        self.make_old(recent, hours=23)

        with self.assertLogs('apps.attachments', 'INFO') as logs:
            result = delete_orphan_attachments()

        self.assertEqual(result, {'candidates': 1, 'deleted': 1, 'failed': 0})
        self.assertFalse(Attachment.objects.filter(pk=old.pk).exists())
        self.assertFalse(self.stored(old))
        self.assertTrue(Attachment.objects.filter(pk=recent.pk).exists())
        self.assertTrue(self.stored(recent))
        self.assertTrue(any(re.search(rf"id={old.pk} name='old.png' deleted", line) for line in logs.output))

    def test_file_deletion_failure_is_logged_with_reason(self):
        old = self.create_attachment(name='old.png')
        self.make_old(old)

        with mock.patch('apps.attachments.tasks.delete_stored_file', side_effect=PermissionError('read-only')):
            with self.assertLogs('apps.attachments', 'INFO') as logs:
                result = delete_orphan_attachments()

        self.assertEqual(result, {'candidates': 1, 'deleted': 0, 'failed': 1})
        failure = [line for line in logs.output if line.startswith('ERROR')]
        self.assertEqual(len(failure), 1)
        self.assertIn('PermissionError: read-only', failure[0])

    def test_row_deletion_failure_is_logged_and_others_continue(self):
        first = self.create_attachment(name='first.png')
        second = self.create_attachment(name='second.png')
        self.make_old(first)
        self.make_old(second)

        original_delete = QuerySet.delete

        def delete_or_fail(queryset):          # the DELETE of `first` fails, e.g. a DB lock timeout
            if queryset.filter(pk=first.pk).exists():
                raise RuntimeError('lock wait timeout')
            return original_delete(queryset)

        with mock.patch.object(QuerySet, 'delete', delete_or_fail):
            with self.assertLogs('apps.attachments', 'INFO') as logs:
                result = delete_orphan_attachments()

        self.assertEqual(result, {'candidates': 2, 'deleted': 1, 'failed': 1})
        self.assertTrue(Attachment.objects.filter(pk=first.pk).exists())
        self.assertFalse(Attachment.objects.filter(pk=second.pk).exists())
        warning = [line for line in logs.output if line.startswith('WARNING')]
        self.assertIn('RuntimeError: lock wait timeout', warning[0])
