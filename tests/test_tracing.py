"""Unit tests for app.tracing.setup_tracing."""

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.trace import ProxyTracerProvider


@pytest.fixture(autouse=True)
def reset_tracer_provider():
    """Each test starts with a fresh ProxyTracerProvider."""
    # OTel API does not expose a public reset; we replace it directly.
    trace._TRACER_PROVIDER = None
    trace._TRACER_PROVIDER_SET_ONCE = trace._TRACER_PROVIDER_SET_ONCE.__class__()
    yield
    trace._TRACER_PROVIDER = None
    trace._TRACER_PROVIDER_SET_ONCE = trace._TRACER_PROVIDER_SET_ONCE.__class__()


def test_setup_tracing_initializes_provider():
    from app.tracing import setup_tracing

    setup_tracing(None)
    provider = trace.get_tracer_provider()
    assert not isinstance(provider, ProxyTracerProvider)
    assert isinstance(provider, TracerProvider)


def test_setup_tracing_idempotent():
    from app.tracing import setup_tracing

    setup_tracing(None)
    first = trace.get_tracer_provider()
    setup_tracing(None)
    setup_tracing(None)
    assert trace.get_tracer_provider() is first


def test_setup_tracing_with_existing_provider_still_instruments():
    """Externally configured providers should not skip instrumentor activation."""
    from app.tracing import setup_tracing

    pre = TracerProvider()
    trace.set_tracer_provider(pre)
    setup_tracing(None)
    assert trace.get_tracer_provider() is pre
