from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.attachments.api.serializers import AttachmentPublicResponse
from apps.catalog.models import ProductAttachment

# --- Requests ----------------------------------------------------------------------------


class ProductCreateRequest(serializers.Serializer):
    sku = serializers.CharField(max_length=64)
    title = serializers.CharField(max_length=255)
    description = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    price = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=0)
    category_id = serializers.IntegerField()
    logo_id = serializers.IntegerField(required=False, allow_null=True)     # an image attachment
    unactive = serializers.BooleanField(required=False)                     # default false


class ProductUpdateRequest(ProductCreateRequest):
    """PATCH: only the fields sent are changed; `version` is required."""
    version = serializers.IntegerField()    # optimistic locking

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if name != 'version':
                field.required = False


class ProductAttachmentAddRequest(serializers.Serializer):
    attachment_id = serializers.IntegerField()
    role = serializers.ChoiceField(choices=ProductAttachment.Role.choices)
    position = serializers.IntegerField(required=False, default=0)


SORT_FIELDS = ('title', 'price')


def sort_choices(fields):
    """Allowed `sort` values: for each field `field` (ascending), `field|asc` and `field|desc`."""
    choices = []
    for name in fields:
        choices.append(name)
        choices.append(f'{name}|asc')
        choices.append(f'{name}|desc')
    return choices


SORT_CHOICES = sort_choices(SORT_FIELDS)


class ProductSearchParams(serializers.Serializer):
    """Query parameters of the public search. `category` can be repeated: ?category=1&category=5"""
    sku = serializers.CharField(required=False, help_text='Exact SKU.')
    title = serializers.CharField(required=False, help_text='Part of the title, case-insensitive.')
    category = serializers.ListField(
        child=serializers.IntegerField(), required=False,
        help_text='Category ids; products of their subcategories are included.')
    from_price = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, min_value=0)
    to_price = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, min_value=0)
    sort = serializers.ListField(
        child=serializers.ChoiceField(choices=SORT_CHOICES), required=False,
        help_text='Sort order, repeatable: ?sort=price|desc&sort=title. The first value is the main order. '
                  '`field` or `field|asc` ascending, `field|desc` descending. Products in the same '
                  'position are ordered by id. Default: title.')

    def validate_sort(self, values):
        """Returns the values as `order_by` arguments: 'price|desc' -> '-price'."""
        names = [value.partition('|')[0] for value in values]
        repeated = sorted({name for name in names if names.count(name) > 1})
        if repeated:
            raise serializers.ValidationError(f'Field sorted more than once: {", ".join(repeated)}.')
        return [f'-{name}' if value.endswith('|desc') else name for name, value in zip(names, values)]


# --- Responses ---------------------------------------------------------------------------


class ProductCategoryResponse(serializers.Serializer):
    """The product's category with its parent chain up to the root (from the category cache)."""
    id = serializers.IntegerField()
    name = serializers.CharField()


ProductCategoryResponse._declared_fields['parent'] = ProductCategoryResponse(read_only=True, allow_null=True)


class ProductCategoryShortResponse(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class ProductAttachmentResponse(serializers.Serializer):
    role = serializers.CharField()
    position = serializers.IntegerField()
    attachment = AttachmentPublicResponse()


class ProductResponse(serializers.Serializer):
    """A product with category chain, logo and attachments.
    Needs context['categories'] = {id: cached category} (see `category_context`)."""
    id = serializers.IntegerField()
    sku = serializers.CharField()
    title = serializers.CharField()
    description = serializers.CharField(allow_null=True)
    price = serializers.DecimalField(max_digits=12, decimal_places=2)
    category = serializers.SerializerMethodField()
    logo = AttachmentPublicResponse(allow_null=True)
    attachments = ProductAttachmentResponse(many=True, source='attachment_links.all')
    created_on = serializers.DateTimeField()
    modified_on = serializers.DateTimeField()
    version = serializers.IntegerField()

    @extend_schema_field(ProductCategoryResponse)
    def get_category(self, product):
        category = self.context['categories'].get(product.category_id)
        return ProductCategoryResponse(category).data if category else None


class ProductAdminResponse(ProductResponse):
    unactive = serializers.BooleanField()


class ProductSummaryResponse(serializers.Serializer):
    """A search result: the main fields, category id / name and the logo."""
    id = serializers.IntegerField()
    sku = serializers.CharField()
    title = serializers.CharField()
    price = serializers.DecimalField(max_digits=12, decimal_places=2)
    category = serializers.SerializerMethodField()
    logo = AttachmentPublicResponse(allow_null=True)
    version = serializers.IntegerField()

    @extend_schema_field(ProductCategoryShortResponse)
    def get_category(self, product):
        category = self.context['categories'].get(product.category_id)
        return ProductCategoryShortResponse(category).data if category else None
