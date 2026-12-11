"""Overrides Django's `migrate` to create the MariaDB database first if it does not exist.

In MariaDB a database and a schema are the same thing, so creating the database is
all that is needed; the tables are then created by the regular migrations.
"""

import MySQLdb
from django.conf import settings
from django.core.management.commands.migrate import Command as MigrateCommand
from django.db import DEFAULT_DB_ALIAS


class Command(MigrateCommand):
    help = 'Creates the database if it does not exist, then updates the schema with migrations.'

    def execute(self, *args, **options):
        # Runs before Django's system checks, which already need to connect to the database.
        self.create_database(options.get('database', DEFAULT_DB_ALIAS), options.get('verbosity', 1))
        return super().execute(*args, **options)

    def create_database(self, alias, verbosity):
        db = settings.DATABASES[alias]
        if db['ENGINE'] != 'django.db.backends.mysql':
            return

        name = db['NAME'].replace('`', '``')
        charset = getattr(settings, 'DB_CHARSET', 'utf8mb4')
        collation = getattr(settings, 'DB_COLLATION', 'utf8mb4_uca1400_ai_ci')

        # Connect to the server without selecting a database, since it may not exist yet.
        connection = MySQLdb.connect(
            host=db['HOST'] or '127.0.0.1',
            port=int(db['PORT'] or 3306),
            user=db['USER'],
            password=db['PASSWORD'],
        )
        try:
            with connection.cursor() as cursor:
                created = cursor.execute(
                    f'CREATE DATABASE IF NOT EXISTS `{name}` '
                    f'CHARACTER SET {charset} COLLATE {collation}'
                )
        finally:
            connection.close()

        if created and verbosity > 0:
            self.stdout.write(self.style.SUCCESS(f"Created database '{db['NAME']}'"))
