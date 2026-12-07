"""Tests for PII redaction, structured JSON Intent-vs-Outcome logging, and OTel span linking."""

from __future__ import annotations

import ast
import io
import json
from dataclasses import dataclass, field
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from novacart_agent.config import NovaCartSettings
from novacart_agent.observability.logging_config import configure_logging
from novacart_agent.observability.pii_redactor import PIIRedactor
from novacart_agent.observability.tracing import configure_tracing
from novacart_agent.plugins.observability_plugin import NovaCartObservabilityPlugin


@dataclass
class _FakeSession:
    id: str = "sess-obs-1"
    user_id: str = "CUST-101"


@dataclass
class _FakeInvocationContext:
    invocation_id: str = "inv-obs-1"
    session: _FakeSession = field(default_factory=_FakeSession)


@dataclass
class _FakeAgent:
    name: str = "resolution_planner"


@dataclass
class _FakeCallbackContext:
    invocation_id: str = "inv-obs-1"


@dataclass
class _FakeTool:
    name: str = "issue_standard_refund"


@dataclass
class _FakeToolContext:
    invocation_id: str = "inv-obs-1"
    function_call_id: str = "fc-obs-1"
    tool_confirmation: None = None


def test_pii_redactor_scrubs_sensitive_data_and_preserves_business_ids() -> None:
    redactor = PIIRedactor(settings=NovaCartSettings(enable_cloud_dlp=False))
    raw = (
        "Order ORD-1002 for CUST-102 ($280.00 on 2026-12-07): email alice@example.com, "
        "phone (415) 555-0199, card 4111-1111-1111-1234, SSN 123-45-6789, "
        "address 742 Evergreen Terrace Street, token Bearer secret_tok_abc123."
    )
    scrubbed = redactor.redact_text(raw)

    # Non-corruption invariant
    assert "ORD-1002" in scrubbed
    assert "CUST-102" in scrubbed
    assert "$280.00" in scrubbed
    assert "2026-12-07" in scrubbed

    # All PII scrubbed
    assert "alice@example.com" not in scrubbed
    assert "555-0199" not in scrubbed
    assert "4111-1111-1111-1234" not in scrubbed
    assert "123-45-6789" not in scrubbed
    assert "742 Evergreen Terrace Street" not in scrubbed
    assert "secret_tok_abc123" not in scrubbed
    assert "[REDACTED_EMAIL]" in scrubbed
    assert "[REDACTED_PHONE]" in scrubbed
    assert "[REDACTED_CARD]" in scrubbed
    assert "[REDACTED_SSN]" in scrubbed
    assert "[REDACTED_ADDRESS]" in scrubbed
    assert "[REDACTED_SECRET]" in scrubbed


def test_pii_redactor_cloud_dlp_path_invokes_dlp_client() -> None:
    settings = NovaCartSettings(enable_cloud_dlp=True, gcp_project_id="demo-project")
    redactor = PIIRedactor(settings=settings)
    fake_dlp = MagicMock()
    fake_dlp.deidentify_content.return_value = MagicMock(
        item=MagicMock(value="Contact [EMAIL_ADDRESS] about ORD-1001")
    )
    redactor._dlp_client = fake_dlp

    result = redactor.redact_text("Contact bob@example.com about ORD-1001")
    fake_dlp.deidentify_content.assert_called_once()
    assert "[EMAIL_ADDRESS]" in result
    assert "ORD-1001" in result


@pytest.mark.asyncio
async def test_observability_plugin_emits_json_intent_outcome_and_linked_otel_spans(
    isolated_memory_service,
) -> None:
    log_stream = io.StringIO()
    configure_logging(force=True, stream=log_stream)
    exporter = InMemorySpanExporter()
    configure_tracing(exporter=exporter, force=True)

    plugin = NovaCartObservabilityPlugin(memory_service=isolated_memory_service)
    inv_ctx = _FakeInvocationContext()
    cb_ctx = _FakeCallbackContext()
    tool_ctx = _FakeToolContext()
    tool = _FakeTool()

    await plugin.before_run_callback(invocation_context=inv_ctx)  # type: ignore[arg-type]
    await plugin.before_agent_callback(
        agent=_FakeAgent(),  # type: ignore[arg-type]
        callback_context=cb_ctx,  # type: ignore[arg-type]
    )
    await plugin.before_tool_callback(
        tool=tool,  # type: ignore[arg-type]
        tool_args={"order_id": "ORD-1001", "note": "email leak@example.com"},
        tool_context=tool_ctx,  # type: ignore[arg-type]
    )
    await plugin.after_tool_callback(
        tool=tool,  # type: ignore[arg-type]
        tool_args={"order_id": "ORD-1001"},
        tool_context=tool_ctx,  # type: ignore[arg-type]
        result={"status": "approved", "refund_id": "REF-12345678"},
    )
    await plugin.after_agent_callback(
        agent=_FakeAgent(),  # type: ignore[arg-type]
        callback_context=cb_ctx,  # type: ignore[arg-type]
    )
    await plugin.after_run_callback(invocation_context=inv_ctx)  # type: ignore[arg-type]

    # 1. Verify structured JSON logs contain paired tool_intent + tool_outcome with PII scrubbed
    lines = [line for line in log_stream.getvalue().splitlines() if line.strip()]
    events = [json.loads(line) for line in lines]
    event_names = [e["event"] for e in events]
    assert "tool_intent" in event_names
    assert "tool_outcome" in event_names

    intent_event = next(e for e in events if e["event"] == "tool_intent")
    outcome_event = next(e for e in events if e["event"] == "tool_outcome")
    assert intent_event["intended_action"] == "invoke:issue_standard_refund"
    assert "leak@example.com" not in json.dumps(intent_event)
    assert "[REDACTED_EMAIL]" in json.dumps(intent_event)
    assert outcome_event["actual_status"] == "approved"
    assert "trace_id" in intent_event and "trace_id" in outcome_event

    # 2. Verify linked OpenTelemetry spans (session.turn -> agent.invoke -> tool.execute)
    spans = exporter.get_finished_spans()
    by_name = {s.name: s for s in spans}
    assert "session.turn" in by_name
    assert "agent.invoke.resolution_planner" in by_name
    assert "tool.execute.issue_standard_refund" in by_name

    root = by_name["session.turn"]
    agent_span = by_name["agent.invoke.resolution_planner"]
    tool_span = by_name["tool.execute.issue_standard_refund"]

    assert agent_span.context.trace_id == root.context.trace_id
    assert tool_span.context.trace_id == root.context.trace_id
    assert agent_span.parent is not None
    assert agent_span.parent.span_id == root.context.span_id
    assert tool_span.parent is not None
    assert tool_span.parent.span_id == agent_span.context.span_id


def test_zero_bare_print_calls_in_runtime_package() -> None:
    package_root = Path(__file__).resolve().parent.parent / "novacart_agent"
    offenders: list[str] = []
    for py_file in package_root.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "print":
                offenders.append(f"{py_file.name}:{node.lineno}")
    assert offenders == [], f"Bare print() calls found in runtime modules: {offenders}"
