"""Structured JSON logging via structlog with automatic PII scrubbing and trace context."""

from __future__ import annotations

import logging
import sys
from typing import Any

import structlog
from opentelemetry import trace

from novacart_agent.config import NovaCartSettings, get_settings
from novacart_agent.observability.pii_redactor import get_pii_redactor

_configured = False


def _inject_otel_trace_context(
    _logger: Any, _method_name: str, event_dict: dict[str, Any]
) -> dict[str, Any]:
    """Attach active OpenTelemetry trace_id and span_id to every JSON log entry."""
    span = trace.get_current_span()
    ctx = span.get_span_context() if span is not None else None
    if ctx is not None and ctx.is_valid:
        event_dict["trace_id"] = f"{ctx.trace_id:032x}"
        event_dict["span_id"] = f"{ctx.span_id:016x}"
    return event_dict


def _redact_pii_processor(
    _logger: Any, _method_name: str, event_dict: dict[str, Any]
) -> dict[str, Any]:
    """Scrub PII across every structured log field before JSON serialization."""
    redactor = get_pii_redactor()
    return redactor.redact_payload(event_dict)


def configure_logging(
    settings: NovaCartSettings | None = None,
    *,
    force: bool = False,
    stream: Any | None = None,
) -> None:
    """Configure structured JSON logging once per process."""
    global _configured
    if _configured and not force:
        return

    cfg = settings or get_settings()
    level = getattr(logging, cfg.log_level.upper(), logging.INFO)

    logging.basicConfig(
        format="%(message)s",
        stream=stream or sys.stderr,
        level=level,
        force=True,
    )

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.stdlib.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            _inject_otel_trace_context,
            _redact_pii_processor,
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(file=stream or sys.stderr),
        cache_logger_on_first_use=False,
    )
    _configured = True


def get_logger(name: str) -> structlog.BoundLogger:
    """Return a structured JSON logger bound with component name."""
    configure_logging()
    return structlog.get_logger(component=name)
