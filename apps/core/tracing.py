"""Tracing (OpenTelemetry), and the log records of Celery tasks.

Django, Celery, Redis and MariaDB calls are instrumented automatically; a few operations add
spans of their own with `trace.get_tracer(__name__)`. Spans are sent over OTLP/HTTP only if
OTEL_EXPORTER_OTLP_ENDPOINT is set; otherwise they only provide the ids in the logs.
The other standard OTEL_EXPORTER_OTLP_* variables (headers, timeout) work too.
"""
import logging
import os
import socket
import time
from urllib.parse import urlsplit

from celery.signals import task_postrun, task_prerun, worker_process_shutdown
from django.conf import settings
from opentelemetry import trace
from opentelemetry.instrumentation.celery import CeleryInstrumentor
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.django import DjangoInstrumentor
from opentelemetry.instrumentation.mysqlclient import MySQLClientInstrumentor
from opentelemetry.instrumentation.redis import RedisInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import Decision, ParentBased, Sampler, SamplingResult, TraceIdRatioBased

from apps.core.logs import refresh_log_level

logger = logging.getLogger(__name__)

_started = {}       # task id -> start time


def _task_started(task_id, task, **kwargs):
    refresh_log_level()
    _started[task_id] = time.monotonic()
    logger.debug('Task started: %s', task.name)


def _task_finished(task_id, task, state=None, **kwargs):
    started = _started.pop(task_id, None)
    duration = None if started is None else round((time.monotonic() - started) * 1000)
    logger.debug('Task finished: %s', task.name, extra={'state': state, 'duration_ms': duration})


class SkipHealthProbes(Sampler):
    """Does not record health probes (they would flood the traces); they still get ids for logs."""

    def __init__(self, sampler):
        self.sampler = sampler

    def should_sample(self, parent_context, trace_id, name, kind=None, attributes=None, links=None,
                      trace_state=None):
        attributes = attributes or {}
        # Which of these is set depends on the server and the semantic convention version
        path = attributes.get('url.path') or urlsplit(
            attributes.get('http.url') or attributes.get('http.target') or '').path
        if path.startswith('/health/'):
            return SamplingResult(Decision.DROP)
        return self.sampler.should_sample(parent_context, trace_id, name, kind, attributes, links, trace_state)

    def get_description(self):
        return f'SkipHealthProbes({self.sampler.get_description()})'


def _create_provider():
    instance = f'{settings.SERVICE_INSTANCE_ID or socket.gethostname()}:{os.getpid()}'
    provider = TracerProvider(
        resource=Resource.create({'service.name': settings.SERVICE_NAME, 'service.instance.id': instance}),
        # A trace started by the caller keeps the caller's decision; new ones use the ratio
        sampler=ParentBased(root=SkipHealthProbes(TraceIdRatioBased(settings.TRACE_SAMPLE_RATIO))),
    )
    if settings.TRACE_EXPORT:
        # Sends in a background thread: a slow or missing backend does not delay requests
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    return provider


def setup():
    """Called once, when Django starts (see CoreConfig.ready)."""
    provider = _create_provider()
    trace.set_tracer_provider(provider)
    # A worker's child process can exit before the next batch is sent
    worker_process_shutdown.connect(lambda **kwargs: provider.force_flush(), weak=False)
    RedisInstrumentor().instrument()
    MySQLClientInstrumentor().instrument()      # SQL text without the parameter values
    # Receivers run in the order connected: "finished" before, and "started" after the
    # instrumentation, so both are logged while the task's span is active.
    task_postrun.connect(_task_finished, weak=False)
    DjangoInstrumentor().instrument()
    CeleryInstrumentor().instrument()
    task_prerun.connect(_task_started, weak=False)
