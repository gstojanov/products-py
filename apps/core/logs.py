"""Logging: JSON format, request / task ids, and the log level kept in the database.

The level of the `apps.*` loggers is the value of the `core_loglevel` row, changed manually
(SQL or shell). Each process re-reads it every LOG_LEVEL_REFRESH_SECONDS, at the start of a
request or task. If it cannot be read (database failure, no row, unknown value) it is INFO:
every request is still logged (one line), so it is known what happened in the meantime.

This module is imported while logging is configured: no model imports at module level.
"""
import logging
import os
import socket
import sys
import time
from datetime import datetime, timezone

from celery import current_task
from django.conf import settings
from opentelemetry import trace
from pythonjsonlogger.json import JsonFormatter

LEVELS = ('DEBUG', 'INFO', 'WARNING', 'ERROR')
FALLBACK_LEVEL = 'INFO'

logger = logging.getLogger(__name__)

_next_check = 0.0


def refresh_log_level():
    """Apply the level from the database, at most once per refresh interval."""
    global _next_check
    if not settings.LOG_LEVEL_FROM_DB or time.monotonic() < _next_check:
        return
    _next_check = time.monotonic() + settings.LOG_LEVEL_REFRESH_SECONDS

    from apps.core.models import LogLevel

    problem = None
    try:
        level = (LogLevel.objects.order_by('pk').values_list('level', flat=True).first() or '').upper()
        if level not in LEVELS:
            problem = f'no valid level in the database: {level!r}'
    except Exception as exc:        # logging must never break a request
        problem = f'{type(exc).__name__}: {exc}'
    if problem:
        level = FALLBACK_LEVEL

    logging.getLogger('apps').setLevel(level)
    if problem:
        logger.warning('Log level set to %s: %s', level, problem)


def log_uncaught_exceptions(logger_name='apps.core'):
    """An exception that ends the process is logged as JSON instead of printed as plain text."""
    def hook(error_type, error, tb):
        if issubclass(error_type, KeyboardInterrupt):
            return sys.__excepthook__(error_type, error, tb)
        logging.getLogger(logger_name).critical('Uncaught exception', exc_info=(error_type, error, tb))

    sys.excepthook = hook


class ContextFilter(logging.Filter):
    """Adds the service, the instance and the ids of the current request / task to a record."""

    def filter(self, record):
        record.service = settings.SERVICE_NAME
        record.instance = f'{settings.SERVICE_INSTANCE_ID or socket.gethostname()}:{os.getpid()}'
        context = trace.get_current_span().get_span_context()
        record.trace_id = trace.format_trace_id(context.trace_id) if context.is_valid else None
        record.span_id = trace.format_span_id(context.span_id) if context.is_valid else None
        record.task_id = current_task.request.id if current_task else None
        return True


class JsonLogFormatter(JsonFormatter):
    """One JSON object per line. Values passed as `extra=` become fields of their own."""

    FIRST = ('timestamp', 'level', 'service', 'instance', 'logger', 'function', 'line',
             'trace_id', 'span_id', 'task_id', 'message')

    def add_fields(self, log_data, record, message_dict):
        super().add_fields(log_data, record, message_dict)
        extra = dict(log_data)
        for name in ('request', 'exc_info', 'server_time', 'taskName'):   # objects / duplicates
            extra.pop(name, None)
        stack_trace = self.formatException(record.exc_info) if record.exc_info else None
        created = datetime.fromtimestamp(record.created, tz=timezone.utc)
        fields = {
            'timestamp': created.isoformat(timespec='milliseconds').replace('+00:00', 'Z'),
            'level': record.levelname,
            'logger': record.name,
            'function': record.funcName,
            'line': record.lineno,
            'message': record.getMessage(),
            **{name: getattr(record, name, None)
               for name in ('service', 'instance', 'trace_id', 'span_id', 'task_id')},
        }
        log_data.clear()
        log_data.update({name: fields[name] for name in self.FIRST})
        log_data.update({name: value for name, value in extra.items() if name not in fields})
        if stack_trace:
            error_type, error = record.exc_info[:2]
            log_data['error'] = {'type': error_type.__name__, 'message': str(error)}
            log_data['stack_trace'] = stack_trace
