"""Roles = Django groups with the application permissions (defined in User.Meta.permissions)."""
from django.db import migrations

PERMISSIONS = {
    'category_admin': 'Manage categories',
    'product_admin': 'Manage products and attachments',
    'reports_seller': 'View hot product reports',
}

ROLES = {
    'ADMINISTRATOR': ['category_admin', 'product_admin', 'reports_seller'],
    'PRODUCT-MANAGER': ['product_admin', 'reports_seller'],
    'MERCHANDISER': ['product_admin'],
    'ANALYST': ['reports_seller'],
}


def create_roles(apps, schema_editor):
    ContentType = apps.get_model('contenttypes', 'ContentType')
    Permission = apps.get_model('auth', 'Permission')
    Group = apps.get_model('auth', 'Group')

    # Django creates model permissions only after all migrations (post_migrate): create them here
    content_type, _ = ContentType.objects.get_or_create(app_label='accounts', model='user')
    permissions = {
        codename: Permission.objects.get_or_create(content_type=content_type, codename=codename,
                                                   defaults={'name': name})[0]
        for codename, name in PERMISSIONS.items()
    }
    for role, codenames in ROLES.items():
        group, _ = Group.objects.get_or_create(name=role)
        group.permissions.set([permissions[c] for c in codenames])


def delete_roles(apps, schema_editor):
    apps.get_model('auth', 'Group').objects.filter(name__in=ROLES).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0001_initial'),
        ('contenttypes', '0002_remove_content_type_name'),
    ]

    operations = [
        migrations.RunPython(create_roles, delete_roles),
    ]
