from django.db import models

from apps.attachments.models import Attachment


class Category(models.Model):
    name = models.CharField(max_length=255, unique=False)
    description = models.CharField(max_length=1024, blank=True, null=True)
    version = models.PositiveIntegerField(default=1)
    # Order among siblings (same parent): by position, then by name
    position = models.IntegerField(default=0)
    parent = models.ForeignKey(
        'self', null=True, blank=True,
        on_delete=models.PROTECT,        # can't delete a category that has subcategories
        related_name='children',
    )

    def __str__(self):
        return self.name


class Product(models.Model):
    sku = models.CharField(max_length=64, unique=True)
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True, null=True)
    price = models.DecimalField(max_digits=12, decimal_places=2)
    category = models.ForeignKey(Category, on_delete=models.PROTECT, related_name='products')
    logo = models.ForeignKey(
        Attachment, null=True, blank=True,
        on_delete=models.PROTECT,        # an attachment used as a logo can't be deleted
        related_name='logo_of_products',
    )
    unactive = models.BooleanField(default=False)     # True: hidden from the public API
    created_on = models.DateTimeField(auto_now_add=True)
    modified_on = models.DateTimeField(auto_now=True)
    version = models.PositiveIntegerField(default=1)  # optimistic locking

    def __str__(self):
        return f'{self.sku} {self.title}'


class ProductAttachment(models.Model):
    """A file attached to a product (the logo is `Product.logo`, not a row here)."""

    class Role(models.TextChoices):
        PRESENTATION = 'PRESENTATION'
        MANUAL = 'MANUAL'
        CERTIFICATE = 'CERTIFICATE'
        OTHER = 'OTHER'

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='attachment_links')
    attachment = models.ForeignKey(Attachment, on_delete=models.PROTECT, related_name='product_links')
    role = models.CharField(max_length=20, choices=Role.choices)
    position = models.IntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['product', 'attachment'], name='unique_product_attachment'),
        ]
