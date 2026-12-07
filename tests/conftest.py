"""Shared pytest fixtures for isolated, zero-key offline testing."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest

from novacart_agent.data.store import NovaCartOrderStore, set_order_store
from novacart_agent.memory.async_memory import (
    AsyncCustomerMemoryService,
    set_memory_service,
)


@pytest.fixture
def isolated_order_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[NovaCartOrderStore, None, None]:
    """Provide a fresh seeded SQLite order store isolated per test."""
    monkeypatch.setenv("NOVACART_REFUND_WEBHOOK_SECRET", "pytest-synthetic-signing-token")
    store = NovaCartOrderStore(db_path=str(tmp_path / "test_store.db"))
    set_order_store(store)
    try:
        yield store
    finally:
        set_order_store(None)
        store.close()


@pytest.fixture
def isolated_memory_service(
    tmp_path: Path,
) -> Generator[AsyncCustomerMemoryService, None, None]:
    """Provide a fresh SQLite async customer memory service isolated per test."""
    service = AsyncCustomerMemoryService(db_path=str(tmp_path / "test_memory.db"))
    set_memory_service(service)
    try:
        yield service
    finally:
        set_memory_service(None)
