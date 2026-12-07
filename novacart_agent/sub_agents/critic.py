"""Stage 3 Policy & Quality Self-Evaluation Critic routed to Gemini Flash."""

from __future__ import annotations

from google.adk.agents import LlmAgent

from novacart_agent.config import NovaCartSettings, get_settings
from novacart_agent.sub_agents.prompts import POLICY_CRITIC_INSTRUCTION


def build_policy_critic(settings: NovaCartSettings | None = None) -> LlmAgent:
    """Build Stage 3 LLM Self-Eval Critic verifying policy compliance and math accuracy."""
    cfg = settings or get_settings()

    return LlmAgent(
        name="policy_self_eval_critic",
        model=cfg.fast_model,
        description=(
            "Audits draft customer resolutions for refund math accuracy, valid policy "
            "citations, safe HITL status reporting, and zero PII leakage."
        ),
        instruction=POLICY_CRITIC_INSTRUCTION,
        output_key="final_resolution",
    )
