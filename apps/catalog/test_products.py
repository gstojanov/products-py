import io
import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from apps.accounts.testing import TEST_SUPERUSER
from apps.attachments.models import Attachment
from apps.attachments.tasks import delete_orphan_attachments
from apps.catalog.models import Category, Product, ProductAttachment
from apps.catalog.test_categories import IsolatedCategoryCacheMixin

ADMIN = '/api/v1/admin/products/'
PUBLIC = '/api/v1/public/products/'


def png_bytes():
    buffer = io.BytesIO()
    Image.new('RGB', (4, 4), 'red').save(buffer, 'PNG')
    return buffer.getvalue()


class ProductTestCase(IsolatedCategoryCacheMixin, TestCase):
    """Real MariaDB (test database), real Redis (own key prefix), temporary MEDIA_ROOT.
    Categories: Food -> Sweets -> Chocolate, Drinks."""

    def setUp(self):
        self.isolate_category_cache()
        media_root = tempfile.mkdtemp(prefix='test-media-')
        self.addCleanup(shutil.rmtree, media_root, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=media_root)
        override.enable()
        self.addCleanup(override.disable)

        with self.captureOnCommitCallbacks(execute=True):
            self.food = Category.objects.create(name='Food')
            self.sweets = Category.objects.create(name='Sweets', parent=self.food)
            self.choco = Category.objects.create(name='Chocolate', parent=self.sweets)
            self.drinks = Category.objects.create(name='Drinks')
        self.api = APIClient()
        self.api.force_authenticate(user=TEST_SUPERUSER)

    def attachment(self, content_type='image/png', name='logo.png'):
        content = png_bytes() if content_type == 'image/png' else b'%PDF-1.4\n%%EOF\n'
        return Attachment.objects.create(name=name, size=len(content), content_type=content_type,
                                         location=SimpleUploadedFile(name, content))

    def product(self, sku='SKU-1', title='Milk chocolate', price='2.50', category=None, **fields):
        return Product.objects.create(sku=sku, title=title, price=Decimal(price),
                                      category=category or self.choco, **fields)


class ProductAdminCreateTests(ProductTestCase):

    def test_creates_product(self):
        logo = self.attachment()
        response = self.api.post(ADMIN, {'sku': 'C-1', 'title': 'Dark chocolate', 'price': '3.20',
                                         'category_id': self.choco.id, 'logo_id': logo.id}, format='json')

        self.assertEqual(response.status_code, 201, response.data)
        data = response.data
        self.assertEqual((data['sku'], data['price'], data['version'], data['unactive']), ('C-1', '3.20', 1, False))
        self.assertEqual(data['category']['name'], 'Chocolate')
        self.assertEqual(data['category']['parent']['parent'], {'id': self.food.id, 'name': 'Food', 'parent': None})
        self.assertEqual(data['logo']['id'], logo.id)
        self.assertEqual(data['attachments'], [])

    def test_invalid_references_are_400(self):
        pdf = self.attachment('application/pdf', 'manual.pdf')
        base = {'sku': 'C-1', 'title': 'T', 'price': '1.00', 'category_id': self.choco.id}
        for change, detail in [({'category_id': 999999}, 'Category does not exist.'),
                               ({'logo_id': 999999}, 'Logo attachment does not exist.'),
                               ({'logo_id': pdf.id}, 'The logo must be an image.')]:
            response = self.api.post(ADMIN, {**base, **change}, format='json')
            self.assertEqual((response.status_code, response.data['detail']), (400, detail))
        self.assertFalse(Product.objects.exists())

    def test_negative_price_is_400(self):
        response = self.api.post(ADMIN, {'sku': 'C-1', 'title': 'T', 'price': '-1',
                                         'category_id': self.choco.id}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('price', response.data['errors'])

    def test_duplicate_sku_is_409(self):
        self.product(sku='C-1')
        response = self.api.post(ADMIN, {'sku': 'C-1', 'title': 'T', 'price': '1',
                                         'category_id': self.choco.id}, format='json')
        self.assertEqual(response.status_code, 409)


class ProductAdminUpdateTests(ProductTestCase):

    def patch(self, product_id, data):
        return self.api.patch(f'{ADMIN}{product_id}/', data, format='json')

    def test_changes_only_fields_sent(self):
        product = self.product(description='Old')
        response = self.patch(product.id, {'price': '9.99', 'unactive': True, 'version': 1})

        self.assertEqual(response.status_code, 200, response.data)
        product.refresh_from_db()
        self.assertEqual((product.price, product.unactive, product.description, product.title, product.version),
                         (Decimal('9.99'), True, 'Old', 'Milk chocolate', 2))

    def test_null_logo_removes_it(self):
        product = self.product(logo=self.attachment())
        self.assertEqual(self.patch(product.id, {'logo_id': None, 'version': 1}).status_code, 200)
        product.refresh_from_db()
        self.assertIsNone(product.logo)

    def test_order_of_checks(self):
        product = self.product()
        self.assertEqual(self.patch(product.id, {'title': 'x'}).status_code, 400)            # no version
        self.assertEqual(self.patch(999999, {'title': 'x', 'version': 1}).status_code, 404)
        self.assertEqual(self.patch(product.id, {'title': 'x', 'version': 5}).status_code, 409)
        product.refresh_from_db()
        self.assertEqual(product.title, 'Milk chocolate')

    def test_sku_of_another_product_is_409(self):
        self.product(sku='TAKEN')
        product = self.product(sku='MINE')
        self.assertEqual(self.patch(product.id, {'sku': 'TAKEN', 'version': 1}).status_code, 409)
        self.assertEqual(self.patch(product.id, {'sku': 'MINE', 'version': 1}).status_code, 200)

    def test_put_is_not_allowed(self):
        product = self.product()
        self.assertEqual(self.api.put(f'{ADMIN}{product.id}/', {'version': 1}, format='json').status_code, 405)


class ProductAdminListTests(ProductTestCase):

    def test_lists_all_products_paginated_by_10(self):
        for i in range(12):
            self.product(sku=f'S-{i:02}', title=f'Product {i:02}', unactive=(i == 0))

        first = self.api.get(ADMIN).data
        self.assertEqual((first['count'], len(first['results'])), (12, 10))
        self.assertEqual(first['results'][0]['title'], 'Product 00')        # unactive products included
        self.assertTrue(first['results'][0]['unactive'])
        self.assertIn('version', first['results'][0])

        second = self.api.get(ADMIN, {'page': 2}).data
        self.assertEqual([p['title'] for p in second['results']], ['Product 10', 'Product 11'])

    def test_number_of_queries_does_not_grow_with_products(self):
        for i in range(5):
            product = self.product(sku=f'S-{i}', logo=self.attachment())
            ProductAttachment.objects.create(product=product, attachment=self.attachment(), role='MANUAL')
        self.api.get(ADMIN)                       # builds the category cache
        with self.assertNumQueries(3):            # count, products + logos, attachments
            self.api.get(ADMIN)


class ProductAdminDeleteTests(ProductTestCase):

    def test_deletes_product_and_links_keeps_attachments(self):
        attachment = self.attachment()
        product = self.product()
        ProductAttachment.objects.create(product=product, attachment=attachment, role='MANUAL')

        self.assertEqual(self.api.delete(f'{ADMIN}{product.id}/').status_code, 204)
        self.assertFalse(Product.objects.exists())
        self.assertFalse(ProductAttachment.objects.exists())
        self.assertTrue(Attachment.objects.filter(pk=attachment.pk).exists())

    def test_unknown_is_404(self):
        self.assertEqual(self.api.delete(f'{ADMIN}999999/').status_code, 404)

    def test_category_with_products_cannot_be_deleted(self):
        self.product(category=self.drinks)
        self.assertEqual(self.api.delete(f'/api/v1/admin/categories/{self.drinks.id}/').status_code, 409)


class ProductAttachmentTests(ProductTestCase):

    def add(self, product_id, data):
        return self.api.post(f'{ADMIN}{product_id}/attachments/', data, format='json')

    def test_add_and_remove(self):
        product = self.product()
        manual = self.attachment('application/pdf', 'manual.pdf')

        response = self.add(product.id, {'attachment_id': manual.id, 'role': 'MANUAL', 'position': 2})
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual((response.data['role'], response.data['position'], response.data['attachment']['name']),
                         ('MANUAL', 2, 'manual.pdf'))

        response = self.api.delete(f'{ADMIN}{product.id}/attachments/{manual.id}/')
        self.assertEqual(response.status_code, 204)
        self.assertFalse(ProductAttachment.objects.exists())
        self.assertEqual(self.api.delete(f'{ADMIN}{product.id}/attachments/{manual.id}/').status_code, 404)

    def test_errors(self):
        product = self.product()
        attachment = self.attachment()
        self.assertEqual(self.add(product.id, {'attachment_id': attachment.id, 'role': 'LOGO'}).status_code, 400)
        self.assertEqual(self.add(product.id, {'attachment_id': 999999, 'role': 'OTHER'}).status_code, 400)
        self.assertEqual(self.add(999999, {'attachment_id': attachment.id, 'role': 'OTHER'}).status_code, 404)
        self.assertEqual(self.add(product.id, {'attachment_id': attachment.id, 'role': 'OTHER'}).status_code, 201)
        self.assertEqual(self.add(product.id, {'attachment_id': attachment.id, 'role': 'OTHER'}).status_code, 409)

    def test_used_attachments_cannot_be_deleted(self):
        logo, manual = self.attachment(), self.attachment('application/pdf', 'manual.pdf')
        product = self.product(logo=logo)
        ProductAttachment.objects.create(product=product, attachment=manual, role='MANUAL')
        for attachment in (logo, manual):
            self.assertEqual(self.api.delete(f'/api/v1/admin/attachments/{attachment.id}/').status_code, 409)

    def test_cleanup_task_keeps_logos_and_attached_files(self):
        logo, manual, unused = self.attachment(), self.attachment(), self.attachment()
        product = self.product(logo=logo)
        ProductAttachment.objects.create(product=product, attachment=manual, role='MANUAL')
        Attachment.objects.update(created_on=timezone.now() - timedelta(hours=48))

        with self.assertLogs('apps.attachments.tasks', 'INFO'):
            result = delete_orphan_attachments()

        self.assertEqual(result['deleted'], 1)
        self.assertEqual(set(Attachment.objects.values_list('id', flat=True)), {logo.id, manual.id})
        self.assertNotIn(unused.id, Attachment.objects.values_list('id', flat=True))


class ProductPublicGetTests(ProductTestCase):

    def test_returns_product_with_details_and_version(self):
        product = self.product(logo=self.attachment())
        ProductAttachment.objects.create(product=product, attachment=self.attachment(name='b.png'),
                                         role='PRESENTATION', position=2)
        ProductAttachment.objects.create(product=product, attachment=self.attachment(name='a.png'),
                                         role='PRESENTATION', position=1)

        response = self.api.get(f'{PUBLIC}{product.id}/')

        self.assertEqual(response.status_code, 200)
        data = response.data
        self.assertEqual(data['version'], 1)
        self.assertNotIn('unactive', data)
        self.assertEqual(data['category']['parent']['name'], 'Sweets')
        self.assertTrue(data['logo']['url'].startswith('/media/attachments/'))
        self.assertEqual([a['attachment']['name'] for a in data['attachments']], ['a.png', 'b.png'])

    def test_unactive_or_unknown_is_404(self):
        product = self.product(unactive=True)
        self.assertEqual(self.api.get(f'{PUBLIC}{product.id}/').status_code, 404)
        self.assertEqual(self.api.get(f'{PUBLIC}999999/').status_code, 404)


class ProductSearchTests(ProductTestCase):

    def setUp(self):
        super().setUp()
        self.product(sku='CH-1', title='Milk Chocolate', price='2.50', category=self.choco)
        self.product(sku='SW-1', title='Candy', price='1.00', category=self.sweets)
        self.product(sku='DR-1', title='Hot chocolate drink', price='4.00', category=self.drinks)
        self.product(sku='CH-2', title='Hidden chocolate', price='3.00', category=self.choco, unactive=True)

    def search(self, query=''):
        response = self.api.get(f'{PUBLIC}?{query}')
        self.assertEqual(response.status_code, 200, response.data)
        return [p['sku'] for p in response.data['results']]

    def test_without_parameters_returns_active_products_by_title(self):
        self.assertEqual(self.search(), ['SW-1', 'DR-1', 'CH-1'])

    def test_title_contains_case_insensitive(self):
        self.assertEqual(self.search('title=CHOCOLATE'), ['DR-1', 'CH-1'])

    def test_sku_exact(self):
        self.assertEqual(self.search('sku=CH-1'), ['CH-1'])
        self.assertEqual(self.search('sku=CH'), [])

    def test_category_includes_subcategories(self):
        self.assertEqual(self.search(f'category={self.food.id}'), ['SW-1', 'CH-1'])
        self.assertEqual(self.search(f'category={self.choco.id}'), ['CH-1'])

    def test_multiple_categories(self):
        self.assertEqual(self.search(f'category={self.choco.id}&category={self.drinks.id}'), ['DR-1', 'CH-1'])

    def test_unknown_category_finds_nothing(self):
        self.assertEqual(self.search('category=999999'), [])

    def test_price_range_inclusive(self):
        self.assertEqual(self.search('from_price=1&to_price=2.50'), ['SW-1', 'CH-1'])

    def test_combined(self):
        self.assertEqual(self.search(f'title=chocolate&category={self.food.id}&to_price=3'), ['CH-1'])

    def test_result_item(self):
        item = self.api.get(f'{PUBLIC}?sku=CH-1').data['results'][0]
        self.assertEqual(item['category'], {'id': self.choco.id, 'name': 'Chocolate'})
        self.assertEqual((item['price'], item['logo'], item['version']), ('2.50', None, 1))

    def test_pagination(self):
        data = self.api.get(f'{PUBLIC}?page_size=2&page=2').data
        self.assertEqual((data['count'], [p['sku'] for p in data['results']]), (3, ['CH-1']))

    def test_sort_ascending_by_default(self):
        self.assertEqual(self.search('sort=price'), ['SW-1', 'CH-1', 'DR-1'])
        self.assertEqual(self.search('sort=price|asc'), ['SW-1', 'CH-1', 'DR-1'])

    def test_sort_descending(self):
        self.assertEqual(self.search('sort=price|desc'), ['DR-1', 'CH-1', 'SW-1'])
        self.assertEqual(self.search('sort=title|desc'), ['CH-1', 'DR-1', 'SW-1'])

    def test_sort_by_several_fields_in_order(self):
        self.product(sku='CH-3', title='Almond chocolate', price='2.50', category=self.choco)
        self.assertEqual(self.search('sort=price|desc&sort=title'), ['DR-1', 'CH-3', 'CH-1', 'SW-1'])
        self.assertEqual(self.search('sort=price&sort=title|desc'), ['SW-1', 'CH-1', 'CH-3', 'DR-1'])

    def test_sort_same_values_by_id_ascending(self):
        self.product(sku='SW-2', title='Another candy', price='1.00', category=self.sweets)
        self.assertEqual(self.search('sort=price'), ['SW-1', 'SW-2', 'CH-1', 'DR-1'])
        self.assertEqual(self.search('sort=price|desc'), ['DR-1', 'CH-1', 'SW-1', 'SW-2'])

    def test_invalid_parameters_are_400(self):
        for query in ('category=abc', 'from_price=cheap', 'to_price=-1', 'sort=color', 'sort=sku', 'sort=id', 'sort=price|up',
                      'sort=price|', 'sort=price&sort=price|desc'):
            self.assertEqual(self.api.get(f'{PUBLIC}?{query}').status_code, 400, query)
