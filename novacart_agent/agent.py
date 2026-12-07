"""ADK App, multi-agent assembly, history compaction, resumability, and session runner."""

from __future__ import annotations

from google.adk.agents import LlmAgent, SequentialAgent
from google.adk.apps import App, ResumabilityConfig
from google.adk.apps.app import EventsCompactionConfig
from google.adk.runners import Runner
from google.adk.sessions import BaseSessionService, DatabaseSessionService

from novacart_agent.config import NovaCartSettings, get_settings
from novacart_agent.observability.logging_config import configure_logging
from novacart_agent.observability.tracing import configure_tracing
from novacart_agent.plugins.guardrails import NovaCartGuardrailPlugin
from novacart_agent.plugins.observability_plugin import NovaCartObservabilityPlugin
from novacart_agent.sub_agents.critic import build_policy_critic
from novacart_agent.sub_agents.investigators import build_investigation_stage
from novacart_agent.sub_agents.planner import build_resolution_planner
from novacart_agent.sub_agents.prompts import COORDINATOR_INSTRUCTION
from novacart_agent.tools.order_tools import search_return_policy_clauses


def build_root_agent(settings: NovaCartSettings | None = None) -> LlmAgent:
    """Assemble Coordinator -> SequentialAgent(ParallelAgent -> Pro Planner -> Flash Critic)."""
    cfg = settings or get_settings()

    investigation_stage = build_investigation_stage(cfg)
    resolution_planner = build_resolution_planner(cfg)
    policy_critic = build_policy_critic(cfg)

    # Note: google-adk 2.x marks SequentialAgent deprecated in favor of google.adk.Workflow,
    # but Workflow cannot yet be used as an LlmAgent sub-agent under a Coordinator.
    resolution_pipeline = SequentialAgent(
        name="resolution_pipeline",
        description=(
            "Deterministic 3-stage dispute resolution pipeline: concurrent order/policy "
            "investigation, Pro-powered refund planning/execution, and self-eval critique."
        ),
        sub_agents=[investigation_stage, resolution_planner, policy_critic],
    )

    return LlmAgent(
        name="novacart_coordinator",
        model=cfg.fast_model,
        description=(
            "Front-door NovaCart support coordinator handling general policy FAQs directly "
            "in Flash and delegating order/refund disputes to the resolution pipeline."
        ),
        instruction=COORDINATOR_INSTRUCTION,
        tools=[search_return_policy_clauses],
        sub_agents=[resolution_pipeline],
    )


def build_app(settings: NovaCartSettings | None = None) -> App:
    """Build the full ADK App with compaction, resumable HITL, guardrails, and observability."""
    cfg = settings or get_settings()
    configure_logging(cfg)
    configure_tracing(cfg)

    coordinator = build_root_agent(cfg)
    return App(
        name=cfg.app_name,
        root_agent=coordinator,
        plugins=[
            NovaCartGuardrailPlugin(settings=cfg),
            NovaCartObservabilityPlugin(),
        ],
        events_compaction_config=EventsCompactionConfig(
            compaction_interval=cfg.compaction_interval,
            overlap_size=cfg.compaction_overlap_size,
            token_threshold=cfg.compaction_token_threshold,
            event_retention_size=cfg.compaction_event_retention_size,
        ),
        resumability_config=ResumabilityConfig(is_resumable=True),
    )


def create_session_service(settings: NovaCartSettings | None = None) -> DatabaseSessionService:
    """Create persistent ADK DatabaseSessionService (SQLite in demo; Postgres/Cloud SQL in prod)."""
    cfg = settings or get_settings()
    cfg.ensure_runtime_dirs()
    return DatabaseSessionService(db_url=cfg.session_db_url)


def create_runner(
    *,
    settings: NovaCartSettings | None = None,
    session_service: BaseSessionService | None = None,
) -> Runner:
    """Create a production-configured ADK Runner backed by persistent session storage."""
    cfg = settings or get_settings()
    adk_app = build_app(cfg)
    sessions = session_service or create_session_service(cfg)
    return Runner(
        app=adk_app,
        session_service=sessions,
        auto_create_session=True,
    )


# Standard ADK CLI (`adk run` / `adk eval` / `adk deploy`) entrypoints
app = build_app()
root_agent = app.root_agent
