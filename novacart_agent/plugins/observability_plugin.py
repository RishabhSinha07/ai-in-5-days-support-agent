"""Observability ADK BasePlugin: Intent vs. Outcome logs, OTel spans, and async memory trigger."""

from __future__ import annotations

import re
import time
from typing import Any

from google.adk.agents.base_agent import BaseAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.agents.invocation_context import InvocationContext
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types
from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.trace import Span, Status, StatusCode

from novacart_agent.data.store import get_order_store
from novacart_agent.memory.async_memory import (
    AsyncCustomerMemoryService,
    get_memory_service,
)
from novacart_agent.observability.logging_config import get_logger
from novacart_agent.observability.pii_redactor import PIIRedactor, get_pii_redactor
from novacart_agent.observability.tracing import get_tracer

logger = get_logger("novacart.observability")

_ORDER_ID_RE = re.compile(r"\bORD-\d{4,}\b", re.I)
_CUSTOMER_ID_RE = re.compile(r"\bCUST-\d{3,}\b", re.I)


class NovaCartObservabilityPlugin(BasePlugin):
    """Captures Intent vs. Outcome structured JSON logs, linked OTel spans, and async memory.

    Lifecycle:
      - `before_run_callback` / `after_run_callback`: Opens/closes the root
        `session.turn` OTel span and schedules non-blocking async customer memory
        consolidation after each turn.
      - `before_agent_callback` / `after_agent_callback`: Wraps each sub-agent
        execution in a linked `agent.invoke` child span.
      - `before_tool_callback`: Logs explicit `tool_intent` (intended action +
        sanitized arguments) and opens a `tool.execute` child span.
      - `after_tool_callback` / `on_tool_error_callback`: Logs paired
        `tool_outcome` (actual status, latency_ms, sanitized summary) and ends
        the child span.
    """

    def __init__(
        self,
        name: str = "novacart_observability",
        redactor: PIIRedactor | None = None,
        memory_service: AsyncCustomerMemoryService | None = None,
    ) -> None:
        super().__init__(name=name)
        self._redactor = redactor or get_pii_redactor()
        self._memory_service = memory_service
        self._run_spans: dict[str, tuple[Span, Any, float]] = {}
        self._agent_spans: dict[str, tuple[Span, Any]] = {}
        self._tool_spans: dict[str, tuple[Span, Any, float]] = {}
        self._user_messages: dict[str, str] = {}

    def _get_memory_service(self) -> AsyncCustomerMemoryService:
        return self._memory_service or get_memory_service()

    async def on_user_message_callback(
        self, *, invocation_context: InvocationContext, user_message: types.Content
    ) -> types.Content | None:
        """Record sanitized user message text for post-turn async memory consolidation."""
        parts = getattr(user_message, "parts", None) or []
        text = "\n".join(str(p.text) for p in parts if getattr(p, "text", None))
        inv_id = getattr(invocation_context, "invocation_id", "default")
        self._user_messages[inv_id] = text
        return None

    async def before_run_callback(
        self, *, invocation_context: InvocationContext
    ) -> types.Content | None:
        """Start root OpenTelemetry span for the session turn."""
        inv_id = getattr(invocation_context, "invocation_id", "default")
        session = getattr(invocation_context, "session", None)
        session_id = getattr(session, "id", "unknown")
        user_id = getattr(session, "user_id", "unknown")

        tracer = get_tracer("novacart.runner")
        span = tracer.start_span(
            "session.turn",
            attributes={
                "novacart.invocation_id": inv_id,
                "novacart.session_id": session_id,
                "novacart.user_id": user_id,
            },
        )
        token = otel_context.attach(trace.set_span_in_context(span))
        self._run_spans[inv_id] = (span, token, time.perf_counter())

        logger.info(
            "turn_started",
            invocation_id=inv_id,
            session_id=session_id,
            user_id=user_id,
        )
        return None

    async def before_agent_callback(
        self, *, agent: BaseAgent, callback_context: CallbackContext
    ) -> types.Content | None:
        """Start linked child OTel span for each sub-agent invocation."""
        inv_id = getattr(callback_context, "invocation_id", "default")
        key = f"{inv_id}:{agent.name}"
        tracer = get_tracer("novacart.agent")
        span = tracer.start_span(
            f"agent.invoke.{agent.name}",
            attributes={
                "novacart.agent_name": agent.name,
                "novacart.invocation_id": inv_id,
            },
        )
        token = otel_context.attach(trace.set_span_in_context(span))
        self._agent_spans[key] = (span, token)
        return None

    async def after_agent_callback(
        self, *, agent: BaseAgent, callback_context: CallbackContext
    ) -> types.Content | None:
        """Close linked child OTel span for a sub-agent invocation."""
        inv_id = getattr(callback_context, "invocation_id", "default")
        key = f"{inv_id}:{agent.name}"
        entry = self._agent_spans.pop(key, None)
        if entry is not None:
            span, token = entry
            span.set_status(Status(StatusCode.OK))
            span.end()
            otel_context.detach(token)
        return None

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        """Log explicit INTENDED tool action before execution and start child span."""
        tool_name = getattr(tool, "name", str(tool))
        inv_id = getattr(tool_context, "invocation_id", "default")
        call_id = getattr(tool_context, "function_call_id", None) or f"{inv_id}:{tool_name}"
        safe_args = self._redactor.redact_payload(tool_args)

        tracer = get_tracer("novacart.tool")
        span = tracer.start_span(
            f"tool.execute.{tool_name}",
            attributes={
                "novacart.tool_name": tool_name,
                "novacart.tool_phase": "intent",
                "novacart.args_redacted": str(safe_args)[:400],
            },
        )
        token = otel_context.attach(trace.set_span_in_context(span))
        self._tool_spans[call_id] = (span, token, time.perf_counter())

        is_resume = getattr(tool_context, "tool_confirmation", None) is not None
        logger.info(
            "tool_intent",
            tool_name=tool_name,
            invocation_id=inv_id,
            is_hitl_resume=is_resume,
            intended_action=f"invoke:{tool_name}",
            intended_args=safe_args,
        )
        return None

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Log explicit ACTUAL tool outcome after execution and close child span."""
        tool_name = getattr(tool, "name", str(tool))
        inv_id = getattr(tool_context, "invocation_id", "default")
        call_id = getattr(tool_context, "function_call_id", None) or f"{inv_id}:{tool_name}"
        safe_result = self._redactor.redact_payload(result)
        actual_status = (
            str(safe_result.get("status", "completed"))
            if isinstance(safe_result, dict)
            else "completed"
        )

        entry = self._tool_spans.pop(call_id, None)
        latency_ms = 0.0
        if entry is not None:
            span, token, started = entry
            latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
            span.set_attribute("novacart.actual_status", actual_status)
            span.set_attribute("novacart.latency_ms", latency_ms)
            span.set_status(
                Status(StatusCode.ERROR) if actual_status == "error" else Status(StatusCode.OK)
            )
            span.end()
            otel_context.detach(token)

        logger.info(
            "tool_outcome",
            tool_name=tool_name,
            invocation_id=inv_id,
            actual_status=actual_status,
            latency_ms=latency_ms,
            outcome_summary=safe_result,
        )
        return None

    async def on_tool_error_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        error: Exception,
    ) -> dict[str, Any] | None:
        """Log unexpected tool errors as structured tool_outcome and close child span."""
        tool_name = getattr(tool, "name", str(tool))
        inv_id = getattr(tool_context, "invocation_id", "default")
        call_id = getattr(tool_context, "function_call_id", None) or f"{inv_id}:{tool_name}"

        entry = self._tool_spans.pop(call_id, None)
        latency_ms = 0.0
        if entry is not None:
            span, token, started = entry
            latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
            span.record_exception(error)
            span.set_status(Status(StatusCode.ERROR, str(error)))
            span.end()
            otel_context.detach(token)

        logger.error(
            "tool_outcome",
            tool_name=tool_name,
            invocation_id=inv_id,
            actual_status="exception",
            latency_ms=latency_ms,
            error_type=type(error).__name__,
            error_message=self._redactor.redact_text(str(error)),
        )
        return None

    def _resolve_customer_id(self, text: str, fallback_user_id: str) -> str:
        cust_match = _CUSTOMER_ID_RE.search(text)
        if cust_match:
            return cust_match.group(0).upper()
        order_match = _ORDER_ID_RE.search(text)
        if order_match:
            customer = get_order_store().resolve_customer_by_order(order_match.group(0).upper())
            if customer:
                return str(customer["customer_id"])
        return fallback_user_id

    async def after_run_callback(self, *, invocation_context: InvocationContext) -> None:
        """Close root span and fire non-blocking async customer memory consolidation."""
        inv_id = getattr(invocation_context, "invocation_id", "default")
        session = getattr(invocation_context, "session", None)
        session_id = getattr(session, "id", "unknown")
        user_id = getattr(session, "user_id", "unknown")

        raw_user_text = self._user_messages.pop(inv_id, "")
        if raw_user_text:
            customer_id = self._resolve_customer_id(raw_user_text, user_id)
            self._get_memory_service().schedule_consolidation(customer_id, raw_user_text)

        entry = self._run_spans.pop(inv_id, None)
        latency_ms = 0.0
        if entry is not None:
            span, token, started = entry
            latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
            span.set_attribute("novacart.turn_latency_ms", latency_ms)
            span.set_status(Status(StatusCode.OK))
            span.end()
            otel_context.detach(token)

        logger.info(
            "turn_completed",
            invocation_id=inv_id,
            session_id=session_id,
            latency_ms=latency_ms,
        )
