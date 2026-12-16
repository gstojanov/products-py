"""Logs every REST call: request and response at DEBUG, with bodies."""
import logging
import time

from opentelemetry import trace

from apps.core.logs import refresh_log_level

logger = logging.getLogger(__name__)

API_PREFIX = '/api/v1/'
AUTH_PREFIX = '/api/v1/auth/'       # bodies hold passwords and tokens: never logged
MAX_BODY = 2048                     # characters logged
MAX_READ = 64 * 1024                # bytes; larger request bodies are not read for logging


class RequestLogMiddleware:

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith('/health/'):     # probes: no noise, no database query
            return self.get_response(request)

        refresh_log_level()
        is_api = request.path.startswith(API_PREFIX)
        log_bodies = is_api and not request.path.startswith(AUTH_PREFIX)
        started = time.monotonic()
        if is_api and logger.isEnabledFor(logging.DEBUG):
            logger.debug('Request: %s %s', request.method, request.get_full_path(),
                         extra={'body': _request_body(request) if log_bodies else None})

        response = self.get_response(request)

        context = trace.get_current_span().get_span_context()
        if context.is_valid:
            response['X-Trace-Id'] = trace.format_trace_id(context.trace_id)
        if is_api and logger.isEnabledFor(logging.DEBUG):
            user = getattr(request, 'user', None)
            logger.debug('Response: %s %s -> %s', request.method, request.path, response.status_code, extra={
                'status': response.status_code,
                'duration_ms': round((time.monotonic() - started) * 1000),
                'user_id': user.pk if user else None,
                'files': _uploaded_files(request),
                'body': _response_body(response) if log_bodies else None,
            })
        if request.path == f'{AUTH_PREFIX}token/' and response.status_code == 401:
            logger.warning('Failed login')
        # Django logs 4xx / 5xx after the trace has ended. Unhandled exceptions are already
        # logged by then; other 5xx are logged here, while the trace id is available.
        if response.status_code >= 500 and not getattr(response, '_has_been_logged', False):
            logger.error('%s %s failed with status %s', request.method, request.path, response.status_code)
            response._has_been_logged = True
        return response


def _cut(data):
    text = data[:MAX_BODY].decode('utf-8', errors='replace')
    return text if len(data) <= MAX_BODY else f'{text}... ({len(data)} bytes)'


def _request_body(request):
    length = int(request.META.get('CONTENT_LENGTH') or 0)
    if not length:
        return None
    if request.content_type != 'application/json' or length > MAX_READ:
        return f'<{request.content_type}, {length} bytes, not logged>'
    return _cut(request.body)


def _response_body(response):
    if response.streaming or not response.get('Content-Type', '').startswith('application/json'):
        return None
    return _cut(response.content) or None


def _uploaded_files(request):
    """Name and size of uploaded files (never the content), if the view has parsed them."""
    files = getattr(request, '_files', None)
    if not files:
        return None
    return [{'name': f.name, 'size': f.size} for name in files for f in files.getlist(name)]
