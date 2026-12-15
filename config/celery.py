"""Celery application. Worker: `celery -A config worker -l info`; scheduler: `celery -A config beat -l info`."""
import os

from celery import Celery

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

app = Celery('products')
app.config_from_object('django.conf:settings', namespace='CELERY')   # CELERY_* settings
app.autodiscover_tasks()                                              # tasks.py in every app
