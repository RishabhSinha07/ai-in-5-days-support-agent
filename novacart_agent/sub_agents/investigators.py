"""Stage 1 ParallelAgent: concurrent Order/Shipment & Policy/Loyalty investigation."""

from __future__ import annotations

from google.adk.agents import LlmAgent, ParallelAgent

from novacart_agent.config import NovaCartSettings, get_settings
from novacart_agent.sub_agents.prompts import (
    ORDER_INVESTIGATOR_INSTRUCTION,
    POLICY_RESEARCHER_INSTRUCTION,
)
from novacart_agent.tools.order_tools import (
    check_shipment_tracking_status,
    get_customer_loyalty_tier,
    lookup_customer_order,
    search_return_policy_clauses,
)


def build_investigation_stage(settings: NovaCartSettings | None = None) -> ParallelAgent:
    """Build Stage 1 ParallelAgent using Gemini Flash for low-latency concurrent lookups."""
    cfg = settings or get_settings()

    order_investigator = LlmAgent(
        name="order_investigator",
        model=cfg.fast_model,
        description="Looks up NovaCart order records and live carrier shipment tracking.",
        instruction=ORDER_INVESTIGATOR_INSTRUCTION,
        tools=[lookup_customer_order, check_shipment_tracking_status],
        output_key="order_findings",
    )

    policy_researcher = LlmAgent(
        name="policy_researcher",
        model=cfg.fast_model,
        description=(
            "Searches NovaCart return/refund policies and retrieves customer loyalty perks "
            "and remembered preferences."
        ),
        instruction=POLICY_RESEARCHER_INSTRUCTION,
        tools=[search_return_policy_clauses, get_customer_loyalty_tier],
        output_key="policy_findings",
    )

    # Note: google-adk 2.x marks ParallelAgent deprecated in favor of google.adk.Workflow,
    # but Workflow cannot yet be used as an LlmAgent sub-agent under a Coordinator.
    return ParallelAgent(
        name="investigation_stage",
        description="Concurrently gathers order, shipment, policy, and loyalty facts.",
        sub_agents=[order_investigator, policy_researcher],
    )
