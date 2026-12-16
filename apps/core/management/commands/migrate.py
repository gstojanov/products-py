"""Overrides Django's `migrate` to create the MariaDB database first if it does not exist.

In MariaDB a database and a schema are the same thing, so creating the database is
all that is needed; the tables are then created by the regular migrations.

Also logs what it does (JSON, like every other log line), whatever the verbosity:
`migrate -v 0` gives only the log lines (used in the Docker setup).
"""
import logging

import MySQLdb
from django.conf import settings
from django.core.management.commands.migrate import Command as MigrateCommand
from django.db import DEFAULT_DB_ALIAS

logger = logging.getLogger(__name__)


class Command(MigrateCommand):
    help = 'Creates the database if it does not exist, then updates the schema with migrations.'

    def execute(self, *args, **options):
        # Runs before Django's system checks, which already need to connect to the database.
        self.applied = 0
        self.create_database(options.get('database', DEFAULT_DB_ALIAS), options.get('verbosity', 1))
        result = super().execute(*args, **options)
        logger.info('Migrations done: %d applied', self.applied, extra={'applied': self.applied})
        return result

    def migration_progress_callback(self, action, migration=None, fake=False):
        super().migration_progress_callback(action, migration, fake)
        if action == 'apply_success':
            self.applied += 1
            logger.info('Applied migration %s%s', migration, ' (fake)' if fake else '')
        elif action == 'unapply_success':
            logger.info('Unapplied migration %s%s', migration, ' (fake)' if fake else '')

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

        if created:
            logger.info('Created database %s', db['NAME'])
        if created and verbosity > 0:
            self.stdout.write(self.style.SUCCESS(f"Created database '{db['NAME']}'"))
