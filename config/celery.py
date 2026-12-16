"""Celery application. Worker: `celery -A config worker -l info`; scheduler: `celery -A config beat -l info`."""
import os
from logging.config import dictConfig

from celery import Celery
from celery.signals import setup_logging

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

app = Celery('products')
app.config_from_object('django.conf:settings', namespace='CELERY')   # CELERY_* settings
app.autodiscover_tasks()                                              # tasks.py in every app


@setup_logging.connect
def configure_logging(**kwargs):
    """Use Django's LOGGING in the worker and beat, instead of Celery's own format."""
    from django.conf import settings
    dictConfig(settings.LOGGING)
