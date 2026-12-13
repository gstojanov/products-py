from rest_framework import serializers


class CategoryCreateRequest(serializers.Serializer):
    name = serializers.CharField(max_length=255)
    description = serializers.CharField(max_length=1024, required=False, allow_blank=True)
    parent_id = serializers.IntegerField(required=False, allow_null=True)
    position = serializers.IntegerField(required=False)     # order among siblings; default 0

class CategoryUpdateRequest(CategoryCreateRequest):
    version = serializers.IntegerField()    # optimistic locking

class CategoryResponse(serializers.Serializer):
    """A category with its parent, which has its own parent, and so on up to the root (parent = null).
    Same shape as the entries of the category cache (apps/catalog/cache.py)."""
    id = serializers.IntegerField()
    name = serializers.CharField(max_length=255)
    description = serializers.CharField(max_length=1024, required=False, allow_blank=True, allow_null=True)
    version = serializers.IntegerField()    # optimistic locking
    position = serializers.IntegerField()


# Self-reference must be added after the class exists: parent -> parent -> ... -> null
CategoryResponse._declared_fields['parent'] = CategoryResponse(read_only=True, allow_null=True)


class CategoryTreeResponse(serializers.Serializer):
    """A category with its subcategories nested in `children` (whole tree from the roots down)."""
    id = serializers.IntegerField()
    name = serializers.CharField(max_length=255)
    description = serializers.CharField(max_length=1024, required=False, allow_blank=True, allow_null=True)
    version = serializers.IntegerField()
    position = serializers.IntegerField()


CategoryTreeResponse._declared_fields['children'] = CategoryTreeResponse(many=True, read_only=True)

class CategoryPublicTreeResponse(serializers.Serializer):
    """Public tree: like CategoryTreeResponse, without internal fields (`version`)."""
    id = serializers.IntegerField()
    name = serializers.CharField(max_length=255)
    description = serializers.CharField(max_length=1024, allow_null=True)


CategoryPublicTreeResponse._declared_fields['children'] = CategoryPublicTreeResponse(many=True, read_only=True)
