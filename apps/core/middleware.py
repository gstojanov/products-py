"""Logs every request (except health probes and static files).

- One summary line per request: method, path, status, duration, user. INFO on success;
  ERROR for 4xx on the API and for 5xx; WARNING for 4xx elsewhere (e.g. scanners hitting
  unknown URLs).
- At DEBUG, also the API request and response with their bodies.
"""
import logging
import time

from opentelemetry import trace

from apps.core.logs import refresh_log_level

logger = logging.getLogger(__name__)

API_PREFIX = '/api/v1/'
AUTH_PREFIX = '/api/v1/auth/'       # bodies hold passwords and tokens: never logged
MAX_BODY = 2048                     # characters logged
MAX_READ = 64 * 1024                # bytes; larger request bodies are not read for logging
NOT_LOGGED = ('/health/', '/static/')   # probes and static files: no noise, no database query


class RequestLogMiddleware:

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith(NOT_LOGGED):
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
            # status, duration and user are in the summary line
            logger.debug('Response: %s %s -> %s', request.method, request.path, response.status_code, extra={
                'files': _uploaded_files(request),
                'body': _response_body(response) if log_bodies else None,
            })
        _log_summary(request, response, is_api, started)
        return response


def _log_summary(request, response, is_api, started):
    status = response.status_code
    if status >= 500 or (status >= 400 and is_api):
        level = logging.ERROR
    elif status >= 400:
        level = logging.WARNING
    else:
        level = logging.INFO
    user = getattr(request, 'user', None)
    logger.log(level, '%s %s -> %s', request.method, request.path, status, extra={
        'status': status,
        'duration_ms': round((time.monotonic() - started) * 1000),
        'user_id': user.pk if user else None,
    })
    # Django would log some of these again later, after the trace has ended (without the trace id).
    # Unhandled exceptions are already logged by then, with the stack trace.
    response._has_been_logged = True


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
