"""Tests for Async Memory, Persistent DatabaseSessionService, and SecretManagerClient."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from google.adk.sessions import DatabaseSessionService

from novacart_agent.config import NovaCartSettings
from novacart_agent.secrets import SecretNotFoundError, SecretProvider
from novacart_agent.tools.order_tools import get_customer_loyalty_tier


@pytest.mark.asyncio
async def test_async_memory_consolidates_redacted_preferences_non_blocking(
    isolated_order_store, isolated_memory_service
) -> None:
    task = isolated_memory_service.schedule_consolidation(
        "CUST-101",
        "I always prefer store credit and please remember that my backup email is bob@example.com.",
    )
    assert task is not None
    await isolated_memory_service.drain()

    prefs = await isolated_memory_service.get_preferences("CUST-101")
    assert any("store credit" in p.lower() for p in prefs)
    joined = " ".join(prefs)
    assert "bob@example.com" not in joined
    assert "[REDACTED_EMAIL]" in joined

    # Recalled in subsequent turns via get_customer_loyalty_tier
    loyalty = get_customer_loyalty_tier(customer_id="CUST-101")
    assert loyalty["status"] == "success"
    assert len(loyalty["remembered_preferences"]) >= 1


@pytest.mark.asyncio
async def test_database_session_service_persists_state_across_instances(tmp_path: Path) -> None:
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'sessions.db'}"

    service_1 = DatabaseSessionService(db_url=db_url)
    created = await service_1.create_session(
        app_name="novacart_support_agent",
        user_id="CUST-101",
        session_id="persist-001",
        state={"active_order": "ORD-1001"},
    )
    assert created.state["active_order"] == "ORD-1001"
    await service_1.close()

    # Re-open a fresh service instance against the same SQLite DB
    service_2 = DatabaseSessionService(db_url=db_url)
    loaded = await service_2.get_session(
        app_name="novacart_support_agent",
        user_id="CUST-101",
        session_id="persist-001",
    )
    assert loaded is not None
    assert loaded.state["active_order"] == "ORD-1001"
    await service_2.close()


def test_secret_provider_uses_gcp_secret_manager_when_enabled() -> None:
    settings = NovaCartSettings(
        use_secret_manager=True,
        gcp_project_id="sandbox-demo-proj",
    )
    fake_client = MagicMock()
    fake_client.get_secret.return_value = "resolved-runtime-token"

    provider = SecretProvider(settings=settings, client=fake_client)
    val = provider.get_secret("novacart-refund-webhook-secret")
    assert val == "resolved-runtime-token"
    fake_client.get_secret.assert_called_once_with(
        "projects/sandbox-demo-proj/secrets/novacart-refund-webhook-secret/versions/latest"
    )
    assert provider.get_safe_metadata("novacart-refund-webhook-secret") == {
        "secret_id": "novacart-refund-webhook-secret",
        "secret_source": "gcp_secret_manager",
    }


def test_secret_provider_local_env_fallback_and_missing_error(monkeypatch) -> None:
    settings = NovaCartSettings(use_secret_manager=False)
    provider = SecretProvider(settings=settings)

    monkeypatch.setenv("TEST_WEBHOOK_SECRET", "env-secret-value")
    assert provider.get_secret("my-secret", env_var_fallback="TEST_WEBHOOK_SECRET") == (
        "env-secret-value"
    )

    monkeypatch.delenv("MISSING_SECRET_XYZ", raising=False)
    with pytest.raises(SecretNotFoundError):
        provider.get_secret("missing-secret", env_var_fallback="MISSING_SECRET_XYZ")
