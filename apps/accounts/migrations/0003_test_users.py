"""Test users for local development, all with password 1234.

Created only when CREATE_TEST_USERS=true (env / .env) at the time this migration runs,
so other environments (production) never get them. Existing users are not changed.
"""
from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.db import migrations

PASSWORD = '1234'

TEST_USERS = {
    'admin': 'ADMINISTRATOR',
    'manager': 'PRODUCT-MANAGER',
    'merchandiser': 'MERCHANDISER',
    'analyst': 'ANALYST',
    'user1': None,
    'user2': None,
    'user3': None,
}


def create_test_users(apps, schema_editor):
    if not settings.CREATE_TEST_USERS:
        return
    User = apps.get_model('accounts', 'User')
    Group = apps.get_model('auth', 'Group')
    for username, role in TEST_USERS.items():
        user, created = User.objects.get_or_create(username=username,
                                                   defaults={'password': make_password(PASSWORD)})
        if created and role:
            user.groups.add(Group.objects.get(name=role))


def delete_test_users(apps, schema_editor):
    apps.get_model('accounts', 'User').objects.filter(username__in=TEST_USERS).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0002_roles'),
    ]

    operations = [
        migrations.RunPython(create_test_users, delete_test_users),
    ]
