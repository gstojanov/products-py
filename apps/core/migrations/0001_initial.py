from django.db import migrations, models


def create_level(apps, schema_editor):
    apps.get_model('core', 'LogLevel').objects.create(level='WARNING')


class Migration(migrations.Migration):

    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name='LogLevel',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('level', models.CharField(choices=[('DEBUG', 'DEBUG'), ('INFO', 'INFO'), ('WARNING', 'WARNING'),
                                                    ('ERROR', 'ERROR')], default='WARNING', max_length=8)),
                ('modified_on', models.DateTimeField(auto_now=True)),
            ],
        ),
        migrations.RunPython(create_level, migrations.RunPython.noop),
    ]
