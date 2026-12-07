"""Stage 2 Resolution & Action Planner routed to Gemini Pro for complex policy reasoning."""

from __future__ import annotations

from google.adk.agents import LlmAgent

from novacart_agent.config import NovaCartSettings, get_settings
from novacart_agent.sub_agents.prompts import RESOLUTION_PLANNER_INSTRUCTION
from novacart_agent.tools.action_tools import (
    cancel_express_shipment,
    escalate_billing_dispute,
    issue_high_value_refund,
    issue_standard_refund,
    issue_store_credit,
)
from novacart_agent.tools.order_tools import calculate_refund_eligibility


def build_resolution_planner(settings: NovaCartSettings | None = None) -> LlmAgent:
    """Build Stage 2 Resolution Planner using Gemini Pro for multi-clause reasoning."""
    cfg = settings or get_settings()

    return LlmAgent(
        name="resolution_planner",
        model=cfg.reasoning_model,
        description=(
            "Reconciles order, shipment, loyalty, and policy rules to calculate exact "
            "eligibility and execute standard, HITL-gated, store-credit, or escalation actions."
        ),
        instruction=RESOLUTION_PLANNER_INSTRUCTION,
        tools=[
            calculate_refund_eligibility,
            issue_standard_refund,
            issue_high_value_refund,
            issue_store_credit,
            cancel_express_shipment,
            escalate_billing_dispute,
        ],
        output_key="draft_resolution",
    )
