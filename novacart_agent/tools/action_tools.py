"""State-changing action tools with HITL confirmation hooks, idempotency, and secret injection.

High-stakes operations (`issue_high_value_refund`, `cancel_express_shipment`)
enforce an explicit stateless, event-driven Human-in-the-Loop (HITL) stop using
`ToolContext.request_confirmation()` paired with ADK `ResumabilityConfig`.
"""

from __future__ import annotations

from typing import Any

from google.adk.tools.tool_context import ToolContext
from pydantic import ValidationError

from novacart_agent.config import get_settings
from novacart_agent.data.store import get_order_store
from novacart_agent.observability.logging_config import get_logger
from novacart_agent.observability.pii_redactor import get_pii_redactor
from novacart_agent.schemas import (
    CancelShipmentInput,
    EscalateDisputeInput,
    EscalationTicketResponse,
    HighValueRefundInput,
    RefundActionResponse,
    RefundStatus,
    ShipmentCancelResponse,
    ShipmentStatus,
    StandardRefundInput,
    StoreCreditInput,
    ToolErrorResponse,
)
from novacart_agent.secrets import SecretNotFoundError, SecretProvider

logger = get_logger("novacart.action_tools")


def _schema_error(exc: ValidationError, hint: str) -> dict[str, Any]:
    details = "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors())
    return ToolErrorResponse(
        error_code="INVALID_TOOL_ARGUMENTS",
        message=f"Action tool input validation failed: {details}",
        recovery_instructions=hint,
    ).model_dump()


def _resolve_webhook_signing_metadata() -> dict[str, str]:
    """Resolve runtime signing secret via SecretManagerClient or explicit env var."""
    settings = get_settings()
    provider = SecretProvider(settings=settings)
    # Retrieve credential just-in-time (never returned to LLM or logged).
    _signing_token = provider.get_secret(
        settings.refund_webhook_secret_id,
        env_var_fallback="NOVACART_REFUND_WEBHOOK_SECRET",
    )
    if not _signing_token:
        raise SecretNotFoundError("Resolved refund webhook secret is empty.")
    return provider.get_safe_metadata(settings.refund_webhook_secret_id)


def issue_standard_refund(
    order_id: str,
    amount_usd: float,
    reason: str,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Execute an autonomous cash refund for eligible orders at or below $100.00.

    Enforces NovaCart Policy 1.1, 3.1, and 4.1:
      - Rejects amounts strictly above $100.00 and instructs the LLM to invoke
        `issue_high_value_refund` instead.
      - Rejects orders outside the 30-day cash window and directs the LLM to
        `issue_store_credit` (31-60 days) or `escalate_billing_dispute` (>60 days).
      - Enforces idempotency so duplicate calls never double-refund an order.

    Args:
        order_id: NovaCart order identifier in 'ORD-XXXX' format.
        amount_usd: Positive refund amount in USD (must be <= $100.00 and <= order price).
        reason: Concise, policy-grounded justification for the refund.
        idempotency_key: Optional caller-provided key to prevent duplicate payouts.

    Returns:
        A validated RefundActionResponse or a ToolErrorResponse with explicit
        recovery instructions.
    """
    try:
        parsed = StandardRefundInput(
            order_id=order_id.strip().upper(),
            amount_usd=round(float(amount_usd), 2),
            reason=reason.strip(),
            idempotency_key=idempotency_key,
        )
    except ValidationError as exc:
        return _schema_error(
            exc,
            "Ensure order_id matches 'ORD-XXXX', amount_usd is positive, and reason >= 5 chars.",
        )

    settings = get_settings()
    if parsed.amount_usd > settings.hitl_refund_threshold_usd:
        return ToolErrorResponse(
            error_code="EXCEEDS_AUTONOMOUS_REFUND_LIMIT",
            message=(
                f"Refund amount ${parsed.amount_usd:.2f} exceeds the autonomous limit of "
                f"${settings.hitl_refund_threshold_usd:.2f}."
            ),
            recovery_instructions=(
                "Policy 3.1 prohibits autonomous refunds above $100.00. Invoke "
                "`issue_high_value_refund` to trigger human supervisor confirmation."
            ),
            suggested_tool="issue_high_value_refund",
        ).model_dump()

    store = get_order_store()
    order = store.get_order(parsed.order_id)
    if order is None:
        return ToolErrorResponse(
            error_code="ORDER_NOT_FOUND",
            message=f"Order '{parsed.order_id}' was not found.",
            recovery_instructions="Ask the customer to confirm their order ID ('ORD-XXXX').",
            suggested_tool="lookup_customer_order",
        ).model_dump()

    if RefundStatus(order["refund_status"]) != RefundStatus.NONE:
        return ToolErrorResponse(
            error_code="ORDER_ALREADY_REFUNDED",
            message=(
                f"Order '{parsed.order_id}' already has status '{order['refund_status']}'. "
                "Duplicate payout blocked under Policy 4.1."
            ),
            recovery_instructions=(
                "Inform the customer that this order was already processed. Offer to "
                "escalate via `escalate_billing_dispute` only if they dispute the prior payout."
            ),
            suggested_tool="escalate_billing_dispute",
        ).model_dump()

    if parsed.amount_usd > float(order["unit_price_usd"]):
        return ToolErrorResponse(
            error_code="AMOUNT_EXCEEDS_ORDER_TOTAL",
            message=(
                f"Requested refund ${parsed.amount_usd:.2f} exceeds order price "
                f"${float(order['unit_price_usd']):.2f}."
            ),
            recovery_instructions=(
                "Run `calculate_refund_eligibility` first and never issue more than the "
                "calculated eligible amount."
            ),
            suggested_tool="calculate_refund_eligibility",
        ).model_dump()

    days = int(order["delivered_days_ago"] or 0)
    if days > settings.cash_refund_window_days:
        if days <= settings.store_credit_window_days:
            return ToolErrorResponse(
                error_code="OUTSIDE_CASH_REFUND_WINDOW",
                message=(
                    f"Order '{parsed.order_id}' was delivered {days} days ago (outside the "
                    "30-day cash refund window)."
                ),
                recovery_instructions=(
                    "Offer NovaCart store credit instead using `issue_store_credit` "
                    "under Policy Section 1.2."
                ),
                suggested_tool="issue_store_credit",
            ).model_dump()
        return ToolErrorResponse(
            error_code="OUTSIDE_RETURN_WINDOW",
            message=f"Order '{parsed.order_id}' was delivered {days} days ago (> 60 days).",
            recovery_instructions=(
                "Policy 1.3 prohibits self-serve refunds beyond 60 days. Escalate via "
                "`escalate_billing_dispute` with reason_code='OUTSIDE_60_DAY_WINDOW'."
            ),
            suggested_tool="escalate_billing_dispute",
        ).model_dump()

    idem_key = parsed.idempotency_key or f"std-refund-{parsed.order_id}"
    try:
        secret_meta = _resolve_webhook_signing_metadata()
    except SecretNotFoundError as exc:
        return ToolErrorResponse(
            error_code="MISSING_RUNTIME_SECRET",
            message=str(exc),
            recovery_instructions=(
                "Inform the customer that automated refund dispatch is temporarily unavailable "
                "due to missing payment-gateway credentials, and escalate via "
                "`escalate_billing_dispute`."
            ),
            suggested_tool="escalate_billing_dispute",
        ).model_dump()
    record, created = store.record_refund_transaction(
        order_id=parsed.order_id,
        action_type="standard_refund",
        amount_usd=parsed.amount_usd,
        hitl_approved=False,
        reason=get_pii_redactor().redact_text(parsed.reason),
        idempotency_key=idem_key,
    )
    logger.info("refund_dispatched", order_id=parsed.order_id, **secret_meta)

    return RefundActionResponse(
        status="approved" if created else "already_processed",
        refund_id=record["refund_id"],
        order_id=parsed.order_id,
        action_type="standard_refund",
        amount_usd=float(record["amount_usd"]),
        hitl_approved=False,
        idempotency_key=idem_key,
        message=(
            f"Standard refund {record['refund_id']} for ${float(record['amount_usd']):.2f} "
            f"has been approved for order {parsed.order_id}."
            if created
            else f"Idempotent replay: refund {record['refund_id']} was already issued."
        ),
    ).model_dump()


def issue_high_value_refund(
    order_id: str,
    amount_usd: float,
    reason: str,
    tool_context: ToolContext,
    supervisor_note: str = "High-value refund exceeding $100.00 autonomous limit.",
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Execute a supervisor-approved high-value refund (> $100.00) via ADK HITL hook.

    Implements a stateless, event-driven two-phase Human-in-the-Loop confirmation:
      - Phase 1 (Pause): When `tool_context.tool_confirmation` is absent, invokes
        `tool_context.request_confirmation()` so ADK checkpoints to
        DatabaseSessionService and awaits supervisor approval.
      - Phase 2 (Resume): Re-enters with `tool_context.tool_confirmation`; executes
        idempotently if confirmed, or returns `rejected_by_human` if denied.

    Args:
        order_id: NovaCart order identifier in 'ORD-XXXX' format.
        amount_usd: Positive eligible refund amount in USD (> $100.00 and <= order price).
        reason: Policy-grounded refund justification.
        tool_context: ADK-injected ToolContext providing `request_confirmation` and
            `tool_confirmation` state.
        supervisor_note: Short context shown to the approving human supervisor.
        idempotency_key: Optional idempotency key preventing double payouts on retry.

    Returns:
        A validated RefundActionResponse (`awaiting_human_confirmation`, `approved`,
        `rejected_by_human`, or `already_processed`) or a ToolErrorResponse.
    """
    try:
        parsed = HighValueRefundInput(
            order_id=order_id.strip().upper(),
            amount_usd=round(float(amount_usd), 2),
            reason=reason.strip(),
            supervisor_note=supervisor_note.strip(),
            idempotency_key=idempotency_key,
        )
    except ValidationError as exc:
        return _schema_error(
            exc,
            "Provide valid order_id ('ORD-XXXX'), positive amount_usd, and reason >= 5 chars.",
        )

    store = get_order_store()
    order = store.get_order(parsed.order_id)
    if order is None:
        return ToolErrorResponse(
            error_code="ORDER_NOT_FOUND",
            message=f"Order '{parsed.order_id}' does not exist.",
            recovery_instructions="Ask the customer to verify their order ID ('ORD-XXXX').",
            suggested_tool="lookup_customer_order",
        ).model_dump()

    if parsed.amount_usd > float(order["unit_price_usd"]):
        return ToolErrorResponse(
            error_code="AMOUNT_EXCEEDS_ORDER_TOTAL",
            message=(
                f"Requested refund ${parsed.amount_usd:.2f} exceeds order total "
                f"${float(order['unit_price_usd']):.2f}."
            ),
            recovery_instructions="Re-run `calculate_refund_eligibility` to obtain the exact cap.",
            suggested_tool="calculate_refund_eligibility",
        ).model_dump()

    idem_key = parsed.idempotency_key or f"hv-refund-{parsed.order_id}"
    existing = store.get_refund_by_order_or_key(parsed.order_id, idem_key)
    if existing or RefundStatus(order["refund_status"]) != RefundStatus.NONE:
        return RefundActionResponse(
            status="already_processed",
            refund_id=existing["refund_id"] if existing else None,
            order_id=parsed.order_id,
            action_type="high_value_refund",
            amount_usd=float(existing["amount_usd"]) if existing else parsed.amount_usd,
            hitl_approved=bool(existing["hitl_approved"]) if existing else False,
            idempotency_key=idem_key,
            message=(
                f"Order {parsed.order_id} was already refunded/resolved. "
                "Idempotency guard prevented a duplicate payout."
            ),
        ).model_dump()

    # Phase 1: Stateless HITL pause via ADK ToolContext.request_confirmation()
    confirmation = tool_context.tool_confirmation
    redactor = get_pii_redactor()
    safe_reason = redactor.redact_text(parsed.reason)

    if confirmation is None:
        tool_context.request_confirmation(
            hint=(
                f"Supervisor approval required: issue ${parsed.amount_usd:.2f} refund "
                f"for order {parsed.order_id} ({order['item_name']}). Reason: {safe_reason}"
            ),
            payload={
                "order_id": parsed.order_id,
                "amount_usd": parsed.amount_usd,
                "approved": False,
                "supervisor_note": redactor.redact_text(parsed.supervisor_note),
            },
        )
        return RefundActionResponse(
            status="awaiting_human_confirmation",
            refund_id=None,
            order_id=parsed.order_id,
            action_type="high_value_refund",
            amount_usd=parsed.amount_usd,
            hitl_approved=False,
            idempotency_key=idem_key,
            message=(
                f"Paused awaiting human supervisor confirmation for ${parsed.amount_usd:.2f} "
                f"refund on order {parsed.order_id}."
            ),
        ).model_dump()

    # Phase 2: Resumed after human confirmation event
    payload = confirmation.payload if isinstance(confirmation.payload, dict) else {}
    payload_approved = payload.get("approved", True)
    if not confirmation.confirmed or payload_approved is False:
        return RefundActionResponse(
            status="rejected_by_human",
            refund_id=None,
            order_id=parsed.order_id,
            action_type="high_value_refund",
            amount_usd=parsed.amount_usd,
            hitl_approved=False,
            idempotency_key=idem_key,
            message=(
                f"Supervisor declined the ${parsed.amount_usd:.2f} high-value refund for "
                f"order {parsed.order_id}. Offer to escalate via `escalate_billing_dispute` "
                "with reason_code='HITL_REJECTED' if the customer requests further review."
            ),
        ).model_dump()

    try:
        secret_meta = _resolve_webhook_signing_metadata()
    except SecretNotFoundError as exc:
        return ToolErrorResponse(
            error_code="MISSING_RUNTIME_SECRET",
            message=str(exc),
            recovery_instructions=(
                "Inform the customer that refund dispatch is temporarily unavailable due to "
                "missing payment-gateway credentials, and escalate via `escalate_billing_dispute`."
            ),
            suggested_tool="escalate_billing_dispute",
        ).model_dump()
    record, created = store.record_refund_transaction(
        order_id=parsed.order_id,
        action_type="high_value_refund",
        amount_usd=parsed.amount_usd,
        hitl_approved=True,
        reason=safe_reason,
        idempotency_key=idem_key,
    )
    logger.info("high_value_refund_dispatched", order_id=parsed.order_id, **secret_meta)

    return RefundActionResponse(
        status="approved" if created else "already_processed",
        refund_id=record["refund_id"],
        order_id=parsed.order_id,
        action_type="high_value_refund",
        amount_usd=float(record["amount_usd"]),
        hitl_approved=True,
        idempotency_key=idem_key,
        message=(
            f"Supervisor-approved high-value refund {record['refund_id']} for "
            f"${float(record['amount_usd']):.2f} has been issued for order {parsed.order_id}."
            if created
            else f"Idempotent replay: refund {record['refund_id']} was already recorded."
        ),
    ).model_dump()


def issue_store_credit(
    order_id: str,
    amount_usd: float,
    reason: str,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """Issue NovaCart store credit for 31-60 day returns or customer preference.

    Enforces Policy 1.2 (31-60 day window) and Policy 4.1 (idempotency). Rejects
    orders older than 60 days and guides the LLM to `escalate_billing_dispute`.

    Args:
        order_id: NovaCart order identifier in 'ORD-XXXX' format.
        amount_usd: Positive store-credit amount in USD (<= order price).
        reason: Concise policy-grounded justification.
        idempotency_key: Optional caller-provided idempotency key.

    Returns:
        A validated RefundActionResponse or ToolErrorResponse.
    """
    try:
        parsed = StoreCreditInput(
            order_id=order_id.strip().upper(),
            amount_usd=round(float(amount_usd), 2),
            reason=reason.strip(),
            idempotency_key=idempotency_key,
        )
    except ValidationError as exc:
        return _schema_error(
            exc,
            "Provide valid order_id ('ORD-XXXX'), positive amount_usd, and reason >= 5 chars.",
        )

    settings = get_settings()
    store = get_order_store()
    order = store.get_order(parsed.order_id)
    if order is None:
        return ToolErrorResponse(
            error_code="ORDER_NOT_FOUND",
            message=f"Order '{parsed.order_id}' not found.",
            recovery_instructions="Ask the customer to confirm their order ID ('ORD-XXXX').",
            suggested_tool="lookup_customer_order",
        ).model_dump()

    if RefundStatus(order["refund_status"]) != RefundStatus.NONE:
        return ToolErrorResponse(
            error_code="ORDER_ALREADY_RESOLVED",
            message=f"Order '{parsed.order_id}' already has status '{order['refund_status']}'.",
            recovery_instructions=(
                "Inform the customer that this order was already credited/refunded."
            ),
        ).model_dump()

    days = int(order["delivered_days_ago"] or 0)
    if days > settings.store_credit_window_days:
        return ToolErrorResponse(
            error_code="OUTSIDE_STORE_CREDIT_WINDOW",
            message=f"Order '{parsed.order_id}' was delivered {days} days ago (> 60 days).",
            recovery_instructions=(
                "Policy 1.3 requires Tier-2 escalation for orders beyond 60 days. "
                "Call `escalate_billing_dispute` with reason_code='OUTSIDE_60_DAY_WINDOW'."
            ),
            suggested_tool="escalate_billing_dispute",
        ).model_dump()

    if parsed.amount_usd > float(order["unit_price_usd"]):
        return ToolErrorResponse(
            error_code="AMOUNT_EXCEEDS_ORDER_TOTAL",
            message=(
                f"Requested credit ${parsed.amount_usd:.2f} exceeds order price "
                f"${float(order['unit_price_usd']):.2f}."
            ),
            recovery_instructions="Run `calculate_refund_eligibility` to verify the exact amount.",
            suggested_tool="calculate_refund_eligibility",
        ).model_dump()

    idem_key = parsed.idempotency_key or f"store-credit-{parsed.order_id}"
    record, created = store.record_refund_transaction(
        order_id=parsed.order_id,
        action_type="store_credit",
        amount_usd=parsed.amount_usd,
        hitl_approved=False,
        reason=get_pii_redactor().redact_text(parsed.reason),
        idempotency_key=idem_key,
    )
    return RefundActionResponse(
        status="approved" if created else "already_processed",
        refund_id=record["refund_id"],
        order_id=parsed.order_id,
        action_type="store_credit",
        amount_usd=float(record["amount_usd"]),
        hitl_approved=False,
        idempotency_key=idem_key,
        message=(
            f"Store credit {record['refund_id']} for ${float(record['amount_usd']):.2f} "
            f"has been applied for order {parsed.order_id}."
            if created
            else f"Idempotent replay: store credit {record['refund_id']} was already issued."
        ),
    ).model_dump()


def cancel_express_shipment(
    order_id: str,
    reason: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Cancel an in-transit or processing express shipment with mandatory HITL approval.

    Policy 3.2 requires explicit human supervisor approval before intercepting
    an express shipment due to carrier intercept fees.

    Args:
        order_id: NovaCart order identifier in 'ORD-XXXX' format.
        reason: Customer reason for cancelling the express shipment.
        tool_context: ADK-injected ToolContext enabling stateless pause/resume.

    Returns:
        A validated ShipmentCancelResponse or ToolErrorResponse.
    """
    try:
        parsed = CancelShipmentInput(
            order_id=order_id.strip().upper(),
            reason=reason.strip(),
        )
    except ValidationError as exc:
        return _schema_error(
            exc,
            "Provide valid order_id ('ORD-XXXX') and reason >= 5 chars.",
        )

    store = get_order_store()
    order = store.get_order(parsed.order_id)
    if order is None:
        return ToolErrorResponse(
            error_code="ORDER_NOT_FOUND",
            message=f"Order '{parsed.order_id}' not found.",
            recovery_instructions="Verify the order ID ('ORD-XXXX') with the customer.",
            suggested_tool="lookup_customer_order",
        ).model_dump()

    ship_status = ShipmentStatus(order["shipment_status"])
    if ship_status == ShipmentStatus.DELIVERED:
        return ToolErrorResponse(
            error_code="ALREADY_DELIVERED",
            message=(
                f"Order '{parsed.order_id}' has already been delivered and cannot be cancelled."
            ),
            recovery_instructions=(
                "Explain that the package is already delivered and run "
                "`calculate_refund_eligibility` to evaluate a return/refund instead."
            ),
            suggested_tool="calculate_refund_eligibility",
        ).model_dump()

    if ship_status == ShipmentStatus.CANCELLED:
        return ShipmentCancelResponse(
            status="cancelled",
            order_id=parsed.order_id,
            hitl_approved=True,
            message=f"Order {parsed.order_id} shipment was already cancelled.",
        ).model_dump()

    confirmation = tool_context.tool_confirmation
    safe_reason = get_pii_redactor().redact_text(parsed.reason)

    if confirmation is None:
        tool_context.request_confirmation(
            hint=(
                f"Supervisor approval required: intercept and cancel express shipment "
                f"for order {parsed.order_id} ({order['item_name']}). Reason: {safe_reason}"
            ),
            payload={"order_id": parsed.order_id, "approved": False},
        )
        return ShipmentCancelResponse(
            status="awaiting_human_confirmation",
            order_id=parsed.order_id,
            hitl_approved=False,
            message=(
                f"Paused awaiting supervisor approval to cancel express shipment for "
                f"order {parsed.order_id}."
            ),
        ).model_dump()

    payload = confirmation.payload if isinstance(confirmation.payload, dict) else {}
    if not confirmation.confirmed or payload.get("approved", True) is False:
        return ShipmentCancelResponse(
            status="rejected_by_human",
            order_id=parsed.order_id,
            hitl_approved=False,
            message=(
                f"Supervisor declined express shipment cancellation for order {parsed.order_id}."
            ),
        ).model_dump()

    store.cancel_shipment(parsed.order_id)
    return ShipmentCancelResponse(
        status="cancelled",
        order_id=parsed.order_id,
        hitl_approved=True,
        message=(
            f"Supervisor-approved cancellation complete: express shipment for order "
            f"{parsed.order_id} has been intercepted and cancelled."
        ),
    ).model_dump()


def escalate_billing_dispute(
    order_id: str,
    reason_code: str,
    summary: str,
) -> dict[str, Any]:
    """Create a PII-scrubbed Tier-2 escalation ticket for out-of-policy or disputed cases.

    Use this tool for orders older than 60 days (Policy 1.3), disputed prior
    refunds (Policy 4.1), supervisor-rejected HITL escalations, or policy
    exception requests.

    Args:
        order_id: NovaCart order identifier in 'ORD-XXXX' format.
        reason_code: One of 'OUTSIDE_60_DAY_WINDOW', 'DUPLICATE_DISPUTE',
            'HITL_REJECTED', 'POLICY_EXCEPTION_REQUEST', or 'OTHER'.
        summary: Concise factual summary of the customer's issue (automatically
            scrubbed for PII before persistence).

    Returns:
        A validated EscalationTicketResponse or ToolErrorResponse.
    """
    try:
        parsed = EscalateDisputeInput(
            order_id=order_id.strip().upper(),
            reason_code=reason_code.strip().upper(),  # type: ignore[arg-type]
            summary=summary.strip(),
        )
    except ValidationError as exc:
        return _schema_error(
            exc,
            "Use a valid order_id ('ORD-XXXX'), one of the allowed reason_code values "
            "(OUTSIDE_60_DAY_WINDOW, DUPLICATE_DISPUTE, HITL_REJECTED, "
            "POLICY_EXCEPTION_REQUEST, OTHER), and summary >= 10 chars.",
        )

    safe_summary = get_pii_redactor().redact_text(parsed.summary)
    store = get_order_store()
    ticket = store.create_escalation_ticket(
        order_id=parsed.order_id,
        reason_code=parsed.reason_code,
        summary_redacted=safe_summary,
    )
    return EscalationTicketResponse(
        ticket_id=ticket["ticket_id"],
        order_id=parsed.order_id,
        reason_code=parsed.reason_code,
        summary_redacted=safe_summary,
        message=(
            f"Escalation ticket {ticket['ticket_id']} created for order {parsed.order_id} "
            f"(reason: {parsed.reason_code}). A Tier-2 specialist will follow up within 24 hours."
        ),
    ).model_dump()
