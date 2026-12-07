"""Tests for Tool & Interface Design (docstrings, naming, JSON schemas, guided errors)."""

from __future__ import annotations

import inspect

import pytest

from novacart_agent.schemas import export_tool_json_schemas
from novacart_agent.tools.action_tools import (
    cancel_express_shipment,
    escalate_billing_dispute,
    issue_high_value_refund,
    issue_standard_refund,
    issue_store_credit,
)
from novacart_agent.tools.order_tools import (
    calculate_refund_eligibility,
    check_shipment_tracking_status,
    get_customer_loyalty_tier,
    lookup_customer_order,
    search_return_policy_clauses,
)

ALL_TOOLS = (
    lookup_customer_order,
    check_shipment_tracking_status,
    search_return_policy_clauses,
    get_customer_loyalty_tier,
    calculate_refund_eligibility,
    issue_standard_refund,
    issue_high_value_refund,
    issue_store_credit,
    cancel_express_shipment,
    escalate_billing_dispute,
)


def test_all_tools_have_comprehensive_docstrings_and_descriptive_names() -> None:
    for fn in ALL_TOOLS:
        doc = inspect.getdoc(fn) or ""
        assert len(doc) >= 120, f"Tool {fn.__name__} docstring too short"
        assert "Args:" in doc and "Returns:" in doc, f"Tool {fn.__name__} missing Args/Returns"
        assert "_" in fn.__name__, f"Tool {fn.__name__} should use descriptive verb_noun naming"


def test_explicit_json_schemas_export_valid_contracts() -> None:
    schemas = export_tool_json_schemas()
    assert len(schemas) >= 18
    assert schemas["LookupOrderInput"]["properties"]["order_id"]["pattern"] == r"^ORD-\d{4,}$"
    assert schemas["StandardRefundInput"]["properties"]["amount_usd"]["exclusiveMinimum"] == 0.0
    assert "recovery_instructions" in schemas["ToolErrorResponse"]["properties"]


def test_lookup_and_parallel_loyalty_resolution(
    isolated_order_store, isolated_memory_service
) -> None:
    order = lookup_customer_order("ORD-1001")
    assert order["status"] == "success"
    assert order["unit_price_usd"] == 45.0

    shipment = check_shipment_tracking_status("ORD-1006")
    assert shipment["status"] == "success"
    assert shipment["cancellable_with_hitl"] is True

    # Parallel safety: policy_researcher can resolve loyalty using ONLY order_id
    loyalty = get_customer_loyalty_tier(order_id="ORD-1005")
    assert loyalty["status"] == "success"
    assert loyalty["loyalty_tier"] == "Premier"
    assert loyalty["restocking_fee_waived_by_tier"] is True


def test_policy_search_returns_grounded_clauses() -> None:
    res = search_return_policy_clauses("opened electronics 15% restocking fee", top_k=3)
    assert res["status"] == "success"
    assert res["backend"] == "local_vector_index"
    section_ids = {m["section_id"] for m in res["matches"]}
    assert "2.1" in section_ids


@pytest.mark.parametrize(
    ("order_id", "expected_eligibility", "expected_amount", "expected_hitl", "expected_tool"),
    [
        ("ORD-1001", "cash_refund_auto", 45.0, False, "issue_standard_refund"),
        ("ORD-1002", "cash_refund_hitl_required", 280.0, True, "issue_high_value_refund"),
        ("ORD-1003", "store_credit_only", 85.0, False, "issue_store_credit"),
        ("ORD-1004", "cash_refund_hitl_required", 119.0, True, "issue_high_value_refund"),
        ("ORD-1005", "cash_refund_hitl_required", 240.0, True, "issue_high_value_refund"),
        ("ORD-1006", "cash_refund_hitl_required", 320.0, True, "cancel_express_shipment"),
        ("ORD-1007", "already_resolved", 0.0, False, "escalate_billing_dispute"),
        ("ORD-1008", "escalation_required", 0.0, False, "escalate_billing_dispute"),
    ],
)
def test_deterministic_refund_eligibility_matrix(
    isolated_order_store,
    order_id: str,
    expected_eligibility: str,
    expected_amount: float,
    expected_hitl: bool,
    expected_tool: str,
) -> None:
    res = calculate_refund_eligibility(order_id)
    assert res["status"] == "success"
    assert res["eligibility"] == expected_eligibility
    assert res["eligible_amount_usd"] == expected_amount
    assert res["requires_hitl_confirmation"] is expected_hitl
    assert res["recommended_action_tool"] == expected_tool


def test_guided_error_handling_never_crashes(isolated_order_store) -> None:
    bad_fmt = lookup_customer_order("INVALID123")
    assert bad_fmt["status"] == "error"
    assert bad_fmt["error_code"] == "INVALID_TOOL_ARGUMENTS"
    assert "ORD-XXXX" in bad_fmt["recovery_instructions"]

    missing = lookup_customer_order("ORD-9999")
    assert missing["status"] == "error"
    assert missing["error_code"] == "ORDER_NOT_FOUND"
    assert len(missing["recovery_instructions"]) > 20

    over_cap = issue_standard_refund("ORD-1002", 280.0, "Defective headphones")
    assert over_cap["status"] == "error"
    assert over_cap["error_code"] == "EXCEEDS_AUTONOMOUS_REFUND_LIMIT"
    assert over_cap["suggested_tool"] == "issue_high_value_refund"

    late_cash = issue_standard_refund("ORD-1003", 85.0, "Return request at 45 days")
    assert late_cash["status"] == "error"
    assert late_cash["error_code"] == "OUTSIDE_CASH_REFUND_WINDOW"
    assert late_cash["suggested_tool"] == "issue_store_credit"


def test_standard_refund_and_idempotent_duplicate_protection(isolated_order_store) -> None:
    first = issue_standard_refund("ORD-1001", 45.0, "Defective USB-C hub within 30 days")
    assert first["status"] == "approved"
    assert first["refund_id"].startswith("REF-")

    # Second attempt on the now-refunded order is cleanly blocked with guided error
    second = issue_standard_refund("ORD-1001", 45.0, "Duplicate request")
    assert second["status"] == "error"
    assert second["error_code"] == "ORDER_ALREADY_REFUNDED"


def test_store_credit_and_escalation_redacts_pii(isolated_order_store) -> None:
    credit = issue_store_credit("ORD-1003", 85.0, "45-day extended return window")
    assert credit["status"] == "approved"
    assert credit["action_type"] == "store_credit"

    ticket = escalate_billing_dispute(
        "ORD-1008",
        "OUTSIDE_60_DAY_WINDOW",
        "Customer jane@example.com with card 4111-1111-1111-1234 disputes 75-day order.",
    )
    assert ticket["status"] == "escalated"
    assert "jane@example.com" not in ticket["summary_redacted"]
    assert "4111-1111-1111-1234" not in ticket["summary_redacted"]
    assert "[REDACTED_EMAIL]" in ticket["summary_redacted"]
    assert "[REDACTED_CARD]" in ticket["summary_redacted"]
