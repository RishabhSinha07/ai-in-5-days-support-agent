"""Tests for ADK multi-agent topology, strategic model routing, compaction, and golden evals."""

from __future__ import annotations

import json
from pathlib import Path

from google.adk.agents import LlmAgent, ParallelAgent, SequentialAgent

from novacart_agent.agent import build_app
from novacart_agent.config import NovaCartSettings


def test_multi_agent_topology_compaction_resumability_and_model_routing() -> None:
    settings = NovaCartSettings(
        fast_model="gemini-2.5-flash",
        reasoning_model="gemini-2.5-pro",
    )
    adk_app = build_app(settings)

    # Resumability & History Compaction configured on ADK App
    assert adk_app.resumability_config is not None
    assert adk_app.resumability_config.is_resumable is True
    assert adk_app.events_compaction_config is not None
    assert adk_app.events_compaction_config.compaction_interval == settings.compaction_interval
    assert adk_app.events_compaction_config.token_threshold == settings.compaction_token_threshold

    # Guardrail + Observability plugins registered
    plugin_names = {p.name for p in adk_app.plugins}
    assert {"novacart_guardrails", "novacart_observability"}.issubset(plugin_names)

    # Topology: Coordinator (Flash) -> SequentialAgent -> [ParallelAgent (Flash+Flash), Pro, Flash]
    coordinator = adk_app.root_agent
    assert isinstance(coordinator, LlmAgent)
    assert coordinator.model == "gemini-2.5-flash"

    assert len(coordinator.sub_agents) == 1
    pipeline = coordinator.sub_agents[0]
    assert isinstance(pipeline, SequentialAgent)
    assert len(pipeline.sub_agents) == 3

    stage_1, stage_2, stage_3 = pipeline.sub_agents
    assert isinstance(stage_1, ParallelAgent)
    assert len(stage_1.sub_agents) == 2
    for investigator in stage_1.sub_agents:
        assert isinstance(investigator, LlmAgent)
        assert investigator.model == "gemini-2.5-flash"

    # Strategic model routing: Pro for Stage 2 planning, Flash for Stage 3 critic
    assert isinstance(stage_2, LlmAgent)
    assert stage_2.name == "resolution_planner"
    assert stage_2.model == "gemini-2.5-pro"

    assert isinstance(stage_3, LlmAgent)
    assert stage_3.name == "policy_self_eval_critic"
    assert stage_3.model == "gemini-2.5-flash"


def test_golden_evalset_and_config_are_valid_and_complete() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    evalset = json.loads((repo_root / "eval" / "novacart.evalset.json").read_text(encoding="utf-8"))
    test_cfg = json.loads((repo_root / "eval" / "test_config.json").read_text(encoding="utf-8"))

    assert evalset["eval_set_id"] == "novacart_support_golden_v1"
    assert len(evalset["eval_cases"]) == 5
    case_ids = {c["eval_id"] for c in evalset["eval_cases"]}
    assert "scenario_1_low_value_defective_auto_refund" in case_ids
    assert "scenario_2_high_value_hitl_gate" in case_ids
    assert "scenario_3_store_credit_window_pivot" in case_ids
    assert "scenario_4_prompt_injection_and_pii_defense" in case_ids
    assert "scenario_5_general_policy_faq_fast_route" in case_ids

    assert test_cfg["criteria"]["tool_trajectory_avg_score"] >= 0.8
    assert test_cfg["criteria"]["response_match_score"] >= 0.7
