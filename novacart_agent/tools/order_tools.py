"""Read, lookup, policy RAG, and deterministic eligibility computation tools.

Every tool validates inputs and outputs with strict Pydantic v2 JSON schemas
and returns structured ToolErrorResponse objects with recovery instructions
rather than raising unhandled exceptions.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from novacart_agent.config import get_settings
from novacart_agent.data.store import get_order_store, get_policy_retriever
from novacart_agent.memory.async_memory import get_memory_service
from novacart_agent.schemas import (
    CustomerLoyaltyInput,
    CustomerLoyaltyResponse,
    ItemCategory,
    LookupOrderInput,
    LoyaltyTier,
    OrderRecord,
    PolicySearchInput,
    RefundEligibilityInput,
    RefundEligibilityResponse,
    RefundStatus,
    ResolutionEligibility,
    ShipmentStatus,
    ShipmentStatusInput,
    ShipmentStatusResponse,
    ToolErrorResponse,
)


def _validation_error_response(exc: ValidationError, hint: str) -> dict[str, Any]:
    details = "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors())
    return ToolErrorResponse(
        error_code="INVALID_TOOL_ARGUMENTS",
        message=f"Input schema validation failed: {details}",
        recovery_instructions=hint,
    ).model_dump()


def lookup_customer_order(order_id: str) -> dict[str, Any]:
    """Retrieve synthetic NovaCart order details by canonical order ID.

    Use this tool whenever a customer mentions an order number or asks about a
    return, refund, exchange, or delivery status. Never fabricate order data.

    Args:
        order_id: NovaCart order identifier in 'ORD-XXXX' format (e.g., 'ORD-1001').

    Returns:
        A validated OrderRecord dictionary containing item details, category,
        price, delivery age in days, opened/defective flags, shipment status,
        and refund status; or a ToolErrorResponse with recovery instructions if
        the order ID is malformed or not found.
    """
    try:
        parsed = LookupOrderInput(order_id=order_id.strip().upper())
    except ValidationError as exc:
        return _validation_error_response(
            exc,
            "Order IDs must follow 'ORD-XXXX' (for example, 'ORD-1001'). Ask the "
            "customer to confirm the exact order number from their confirmation email.",
        )

    store = get_order_store()
    row = store.get_order(parsed.order_id)
    if row is None:
        return ToolErrorResponse(
            error_code="ORDER_NOT_FOUND",
            message=f"No NovaCart order found matching '{parsed.order_id}'.",
            recovery_instructions=(
                "Do not assume or guess order details. Politely ask the customer to "
                "double-check their 4-digit order number (format 'ORD-XXXX') from their "
                "receipt, or offer to escalate if they cannot locate it."
            ),
        ).model_dump()

    record = OrderRecord(
        order_id=row["order_id"],
        customer_id=row["customer_id"],
        item_name=row["item_name"],
        category=ItemCategory(row["category"]),
        unit_price_usd=float(row["unit_price_usd"]),
        delivered_days_ago=row["delivered_days_ago"],
        opened=bool(row["opened"]),
        reported_defective=bool(row["reported_defective"]),
        shipment_status=ShipmentStatus(row["shipment_status"]),
        refund_status=RefundStatus(row["refund_status"]),
    )
    return record.model_dump()


def check_shipment_tracking_status(order_id: str) -> dict[str, Any]:
    """Check carrier tracking status and express-cancellation eligibility for an order.

    Use this tool alongside `lookup_customer_order` to confirm whether an order
    is delivered, processing, or an in-transit express shipment requiring HITL
    approval to cancel.

    Args:
        order_id: NovaCart order identifier in 'ORD-XXXX' format (e.g., 'ORD-1006').

    Returns:
        A validated ShipmentStatusResponse dictionary with carrier, tracking
        number, delivery age, and `cancellable_with_hitl` flag; or a structured
        ToolErrorResponse if the order cannot be found.
    """
    try:
        parsed = ShipmentStatusInput(order_id=order_id.strip().upper())
    except ValidationError as exc:
        return _validation_error_response(
            exc,
            "Provide a valid order_id matching 'ORD-XXXX' before checking shipment tracking.",
        )

    store = get_order_store()
    row = store.get_order(parsed.order_id)
    if row is None:
        return ToolErrorResponse(
            error_code="SHIPMENT_NOT_FOUND",
            message=f"No shipment record found for order '{parsed.order_id}'.",
            recovery_instructions=(
                "Ask the customer to verify the order number ('ORD-XXXX') before "
                "re-checking shipment tracking."
            ),
        ).model_dump()

    ship_status = ShipmentStatus(row["shipment_status"])
    response = ShipmentStatusResponse(
        order_id=row["order_id"],
        carrier=row["carrier"],
        tracking_number=row["tracking_number"],
        shipment_status=ship_status,
        delivered_days_ago=row["delivered_days_ago"],
        cancellable_with_hitl=ship_status in {
            ShipmentStatus.PROCESSING,
            ShipmentStatus.IN_TRANSIT_EXPRESS,
        },
    )
    return response.model_dump()


def search_return_policy_clauses(query: str, top_k: int = 3) -> dict[str, Any]:
    """Search NovaCart's return, refund, restocking, and approval policy knowledge base.

    Queries Vertex AI Search in production or the local synthetic policy vector
    index in local demo mode. Always cite returned section IDs when explaining
    policy decisions to customers.

    Args:
        query: Natural-language description of the policy topic (e.g.,
            'opened electronics restocking fee waiver', '31 to 60 day store credit').
        top_k: Maximum number of policy clauses to return (1 to 6, default 3).

    Returns:
        A validated PolicySearchResponse dictionary with matching policy sections
        and relevance scores; or a ToolErrorResponse if the query is invalid.
    """
    try:
        parsed = PolicySearchInput(query=query.strip(), top_k=top_k)
    except ValidationError as exc:
        return _validation_error_response(
            exc,
            "Provide a concise non-empty search query (2-300 chars) and top_k between 1 and 6.",
        )

    retriever = get_policy_retriever()
    result = retriever.search(parsed.query, top_k=parsed.top_k)
    return result.model_dump()


def get_customer_loyalty_tier(
    customer_id: str | None = None,
    order_id: str | None = None,
) -> dict[str, Any]:
    """Look up a customer's loyalty tier and PII-redacted remembered preferences.

    Accepts either `customer_id` OR `order_id` (resolving order_id -> customer_id
    internally) so parallel policy investigation can execute independently of
    order lookup.

    Args:
        customer_id: Optional NovaCart customer ID in 'CUST-XXX' format.
        order_id: Optional NovaCart order ID in 'ORD-XXXX' format used to look up
            the associated customer when customer_id is not yet known.

    Returns:
        A validated CustomerLoyaltyResponse containing loyalty tier, whether the
        tier waives restocking fees, and stored preference notes; or a
        ToolErrorResponse with recovery guidance.
    """
    norm_cust = customer_id.strip().upper() if customer_id else None
    norm_order = order_id.strip().upper() if order_id else None
    try:
        parsed = CustomerLoyaltyInput(customer_id=norm_cust, order_id=norm_order)
    except ValidationError as exc:
        return _validation_error_response(
            exc,
            "Provide either a valid customer_id ('CUST-XXX') or order_id ('ORD-XXXX').",
        )

    store = get_order_store()
    customer = (
        store.get_customer(parsed.customer_id)
        if parsed.customer_id
        else store.resolve_customer_by_order(parsed.order_id or "")
    )
    if customer is None:
        return ToolErrorResponse(
            error_code="CUSTOMER_NOT_FOUND",
            message="No NovaCart customer record matched the provided identifier.",
            recovery_instructions=(
                "Verify the customer_id ('CUST-XXX') or order_id ('ORD-XXXX') with the "
                "customer before evaluating loyalty perks."
            ),
        ).model_dump()

    tier = LoyaltyTier(customer["loyalty_tier"])
    memory_service = get_memory_service()
    prefs = memory_service.get_preferences_sync(customer["customer_id"])

    response = CustomerLoyaltyResponse(
        customer_id=customer["customer_id"],
        display_name=customer["display_name"],
        loyalty_tier=tier,
        account_standing=customer["account_standing"],
        restocking_fee_waived_by_tier=(tier == LoyaltyTier.PREMIER),
        remembered_preferences=prefs,
    )
    return response.model_dump()


def calculate_refund_eligibility(
    order_id: str,
    reported_defective: bool | None = None,
    item_opened: bool | None = None,
) -> dict[str, Any]:
    """Deterministically compute refund eligibility, restocking fees, and HITL requirements.

    Always invoke this tool before calling any refund, store-credit, or
    escalation action tool. Encodes NovaCart Policy Sections 1.1-4.1 verbatim:
      - Already refunded/credited/cancelled -> ALREADY_RESOLVED (idempotent block).
      - 0-30 days post-delivery -> Cash refund (auto <= $100; HITL > $100).
      - 31-60 days post-delivery -> Store credit only (regardless of tier).
      - > 60 days post-delivery -> Tier-2 escalation required.
      - 15% restocking fee applies strictly to opened, non-defective electronics
        for Standard/Plus customers; waived (0%) for Premier or defective items.

    Args:
        order_id: NovaCart order identifier in 'ORD-XXXX' format.
        reported_defective: Optional boolean override if customer reports a defect.
        item_opened: Optional boolean override indicating whether item was opened.

    Returns:
        A validated RefundEligibilityResponse specifying exact payout math,
        policy sections applied, whether HITL approval is required, and the exact
        recommended action tool; or a ToolErrorResponse if invalid/not found.
    """
    try:
        parsed = RefundEligibilityInput(
            order_id=order_id.strip().upper(),
            reported_defective=reported_defective,
            item_opened=item_opened,
        )
    except ValidationError as exc:
        return _validation_error_response(
            exc,
            "Provide a valid order_id ('ORD-XXXX') to calculate refund eligibility.",
        )

    settings = get_settings()
    store = get_order_store()
    order = store.get_order(parsed.order_id)
    if order is None:
        return ToolErrorResponse(
            error_code="ORDER_NOT_FOUND",
            message=f"Cannot compute eligibility: order '{parsed.order_id}' does not exist.",
            recovery_instructions=(
                "Call lookup_customer_order or ask the customer to verify their order ID "
                "(format 'ORD-XXXX') before calculating eligibility."
            ),
            suggested_tool="lookup_customer_order",
        ).model_dump()

    customer = store.get_customer(order["customer_id"])
    tier = LoyaltyTier(customer["loyalty_tier"]) if customer else LoyaltyTier.STANDARD
    original_price = round(float(order["unit_price_usd"]), 2)
    refund_status = RefundStatus(order["refund_status"])
    shipment_status = ShipmentStatus(order["shipment_status"])

    if refund_status != RefundStatus.NONE:
        return RefundEligibilityResponse(
            order_id=order["order_id"],
            customer_id=order["customer_id"],
            loyalty_tier=tier,
            eligibility=ResolutionEligibility.ALREADY_RESOLVED,
            original_price_usd=original_price,
            restocking_fee_rate=0.0,
            restocking_fee_usd=0.0,
            eligible_amount_usd=0.0,
            requires_hitl_confirmation=False,
            recommended_action_tool="escalate_billing_dispute",
            applied_policy_sections=["4.1"],
            explanation=(
                f"Order {order['order_id']} already has refund_status='{refund_status.value}'. "
                "Policy 4.1 forbids duplicate payouts; escalate only if the customer disputes "
                "the prior transaction."
            ),
        ).model_dump()

    if shipment_status in {ShipmentStatus.PROCESSING, ShipmentStatus.IN_TRANSIT_EXPRESS}:
        return RefundEligibilityResponse(
            order_id=order["order_id"],
            customer_id=order["customer_id"],
            loyalty_tier=tier,
            eligibility=ResolutionEligibility.CASH_REFUND_HITL_REQUIRED,
            original_price_usd=original_price,
            restocking_fee_rate=0.0,
            restocking_fee_usd=0.0,
            eligible_amount_usd=original_price,
            requires_hitl_confirmation=True,
            recommended_action_tool="cancel_express_shipment",
            applied_policy_sections=["3.2"],
            explanation=(
                f"Order {order['order_id']} is currently '{shipment_status.value}' and not yet "
                "delivered. Use cancel_express_shipment (HITL required under Policy 3.2)."
            ),
        ).model_dump()

    days = int(order["delivered_days_ago"] or 0)
    is_opened = order["opened"] if parsed.item_opened is None else parsed.item_opened
    is_defective = (
        order["reported_defective"]
        if parsed.reported_defective is None
        else parsed.reported_defective
    )
    category = ItemCategory(order["category"])

    if days > settings.store_credit_window_days:
        return RefundEligibilityResponse(
            order_id=order["order_id"],
            customer_id=order["customer_id"],
            loyalty_tier=tier,
            eligibility=ResolutionEligibility.ESCALATION_REQUIRED,
            original_price_usd=original_price,
            restocking_fee_rate=0.0,
            restocking_fee_usd=0.0,
            eligible_amount_usd=0.0,
            requires_hitl_confirmation=False,
            recommended_action_tool="escalate_billing_dispute",
            applied_policy_sections=["1.3"],
            explanation=(
                f"Order {order['order_id']} was delivered {days} days ago (beyond the 60-day "
                "window). Policy 1.3 requires Tier-2 escalation via escalate_billing_dispute."
            ),
        ).model_dump()

    # Determine restocking fee (Policy 2.1 & 2.2)
    applied_sections: list[str] = []
    if (
        category == ItemCategory.ELECTRONICS
        and is_opened
        and not is_defective
        and tier != LoyaltyTier.PREMIER
    ):
        fee_rate = settings.opened_electronics_restocking_fee_rate
        applied_sections.append("2.1")
    else:
        fee_rate = 0.0
        if category == ItemCategory.ELECTRONICS and is_opened:
            applied_sections.append("2.2")

    fee_usd = round(original_price * fee_rate, 2)
    eligible_usd = round(original_price - fee_usd, 2)

    if days > settings.cash_refund_window_days:
        applied_sections.insert(0, "1.2")
        return RefundEligibilityResponse(
            order_id=order["order_id"],
            customer_id=order["customer_id"],
            loyalty_tier=tier,
            eligibility=ResolutionEligibility.STORE_CREDIT_ONLY,
            original_price_usd=original_price,
            restocking_fee_rate=fee_rate,
            restocking_fee_usd=fee_usd,
            eligible_amount_usd=eligible_usd,
            requires_hitl_confirmation=False,
            recommended_action_tool="issue_store_credit",
            applied_policy_sections=applied_sections,
            explanation=(
                f"Order {order['order_id']} was delivered {days} days ago (31-60 day window). "
                f"Eligible for ${eligible_usd:.2f} store credit under Policy 1.2."
            ),
        ).model_dump()

    # 0-30 day cash refund window
    applied_sections.insert(0, "1.1")
    applied_sections.append("3.1")
    needs_hitl = eligible_usd > settings.hitl_refund_threshold_usd
    eligibility = (
        ResolutionEligibility.CASH_REFUND_HITL_REQUIRED
        if needs_hitl
        else ResolutionEligibility.CASH_REFUND_AUTO
    )
    recommended_tool = "issue_high_value_refund" if needs_hitl else "issue_standard_refund"

    return RefundEligibilityResponse(
        order_id=order["order_id"],
        customer_id=order["customer_id"],
        loyalty_tier=tier,
        eligibility=eligibility,
        original_price_usd=original_price,
        restocking_fee_rate=fee_rate,
        restocking_fee_usd=fee_usd,
        eligible_amount_usd=eligible_usd,
        requires_hitl_confirmation=needs_hitl,
        recommended_action_tool=recommended_tool,
        applied_policy_sections=applied_sections,
        explanation=(
            f"Order {order['order_id']} delivered {days} days ago is eligible for a "
            f"${eligible_usd:.2f} cash refund (restocking fee: ${fee_usd:.2f}). "
            + (
                f"Exceeds ${settings.hitl_refund_threshold_usd:.2f} autonomous limit -> "
                "requires human confirmation via issue_high_value_refund."
                if needs_hitl
                else "Within autonomous limit -> eligible for issue_standard_refund."
            )
        ),
    ).model_dump()
