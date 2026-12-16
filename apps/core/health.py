"""Health endpoints for load balancers and orchestrators.

Plain Django views, so no DRF authentication: probes send no token. Redis and Celery are
not checked: the service works without them.
"""
import logging

from django.db import DatabaseError, connections
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_safe

logger = logging.getLogger(__name__)


def database_is_up():
    try:
        with connections['default'].cursor() as cursor:
            cursor.execute('SELECT 1')
    except DatabaseError as exc:
        logger.error('Readiness: database check failed: %s: %s', type(exc).__name__, exc, exc_info=True)
        return False
    return True


@csrf_exempt        # so that other methods get 405, not a CSRF 403
@require_safe
@never_cache
def live(request):
    """The process is running and answers. Checks no dependencies: a failure means restart."""
    return JsonResponse({'status': 'ok'})


@csrf_exempt
@require_safe
@never_cache
def ready(request):
    """The service can handle requests: the database answers. 503 means send no traffic."""
    up = database_is_up()
    state = 'ok' if up else 'error'
    response = JsonResponse({'status': state, 'checks': {'database': state}}, status=200 if up else 503)
    response._has_been_logged = True    # logged above, with the trace id; no second line from Django
    return response
