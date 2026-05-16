"""OpenTelemetry tracing setup.

Two idempotency layers:
- Provider/exporter: set once. If already set, skip provider creation but
  still attempt instrumentor activation.
- Instrumentors: each call is guarded by the instrumentor implementation.

CAVEAT: Do not early-return when a provider is already set; instrumentors still
need activation.
"""

from __future__ import annotations

import os

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.asyncpg import AsyncPGInstrumentor
from opentelemetry.instrumentation.redis import RedisInstrumentor
from opentelemetry.instrumentation.starlette import StarletteInstrumentor
from opentelemetry.sdk.resources import (
    DEPLOYMENT_ENVIRONMENT,
    SERVICE_NAME,
    SERVICE_VERSION,
    Resource,
)
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import ProxyTracerProvider

from app.settings import settings


def _provider_set() -> bool:
    return not isinstance(trace.get_tracer_provider(), ProxyTracerProvider)


def setup_tracing(app=None) -> None:
    """Configure tracing after setup_logging() and request-id middleware setup."""
    if not _provider_set():
        resource = Resource.create(
            {
                SERVICE_NAME: settings.service_name,
                SERVICE_VERSION: settings.service_version,
                DEPLOYMENT_ENVIRONMENT: settings.environment,
            }
        )
        provider = TracerProvider(resource=resource)
        endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "http://alloy:4317")
        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, insecure=True))
        )
        trace.set_tracer_provider(provider)

    AsyncPGInstrumentor().instrument()
    RedisInstrumentor().instrument()
    if app is not None:
        StarletteInstrumentor.instrument_app(app)
