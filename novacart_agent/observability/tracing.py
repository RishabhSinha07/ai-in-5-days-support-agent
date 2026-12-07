"""OpenTelemetry distributed tracing setup (Cloud Trace in prod; local exporter in demo)."""

from __future__ import annotations

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
)
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from novacart_agent.config import NovaCartSettings, get_settings

_tracer_provider: TracerProvider | None = None
_in_memory_exporter: InMemorySpanExporter | None = None


def configure_tracing(
    settings: NovaCartSettings | None = None,
    *,
    exporter: SpanExporter | None = None,
    force: bool = False,
) -> TracerProvider:
    """Initialize OpenTelemetry TracerProvider for end-to-end span linking.

    Production mode (`enable_cloud_trace=True`):
        Exports spans to Google Cloud Trace via `CloudTraceSpanExporter`.

    Local demo / test mode (`enable_cloud_trace=False`):
        Uses an in-memory span exporter so spans link end-to-end and can be
        inspected in CLI telemetry summaries or asserted in pytest without
        requiring Cloud Trace IAM setup.
    """
    global _tracer_provider, _in_memory_exporter
    if _tracer_provider is not None and not force:
        return _tracer_provider

    if _tracer_provider is not None and exporter is not None:
        _tracer_provider.add_span_processor(SimpleSpanProcessor(exporter))
        return _tracer_provider

    cfg = settings or get_settings()
    resource = Resource.create(
        {
            "service.name": cfg.app_name,
            "service.version": "0.1.0",
            "deployment.environment": "production" if cfg.enable_cloud_trace else "local-demo",
        }
    )
    provider = TracerProvider(resource=resource)

    if exporter is not None:
        provider.add_span_processor(SimpleSpanProcessor(exporter))
    elif cfg.enable_cloud_trace:
        from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter

        cloud_exporter = CloudTraceSpanExporter(project_id=cfg.gcp_project_id)
        provider.add_span_processor(BatchSpanProcessor(cloud_exporter))
    else:
        _in_memory_exporter = InMemorySpanExporter()
        provider.add_span_processor(SimpleSpanProcessor(_in_memory_exporter))

    if isinstance(trace.get_tracer_provider(), trace.ProxyTracerProvider):
        trace.set_tracer_provider(provider)
    _tracer_provider = provider
    return provider


def get_tracer(name: str = "novacart_agent") -> trace.Tracer:
    """Return an OpenTelemetry tracer backed by the configured provider."""
    provider = configure_tracing()
    return provider.get_tracer(name)


def get_in_memory_span_exporter() -> InMemorySpanExporter | None:
    """Return the active in-memory span exporter when running in local demo/test mode."""
    return _in_memory_exporter
