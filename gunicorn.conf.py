"""gunicorn settings, read automatically from the working directory (`gunicorn config.wsgi`).

gunicorn's own lines (start, stop, worker boot / exit / timeout) use the application's logging:
the same JSON format on STDOUT as every other line.
"""
import os

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

from django.conf import settings  # noqa: E402  (needs DJANGO_SETTINGS_MODULE)

from apps.core.logs import log_uncaught_exceptions  # noqa: E402

# The master process does not load the Django apps: a crash there (e.g. no worker can boot) is logged as JSON too
log_uncaught_exceptions('gunicorn.error')

bind = '0.0.0.0:8000'
workers = 3
timeout = 30                # seconds; a request running longer gets its worker killed (logged)
graceful_timeout = 30       # seconds to finish running requests on stop

# Not used (management socket of gunicorn 27; would need a writable home directory)
control_socket_disable = True

# gunicorn's lines go up to the root logger, whose handler writes JSON (settings.LOGGING).
# No access log: the application writes one line per request (apps/core/middleware.py);
# access lines are INFO, so WARNING drops them.
logconfig_dict = {
    **settings.LOGGING,
    'loggers': {
        **settings.LOGGING['loggers'],
        'gunicorn.error': {'level': 'INFO', 'handlers': [], 'propagate': True},
        'gunicorn.access': {'level': 'WARNING', 'handlers': [], 'propagate': True},
    },
}
