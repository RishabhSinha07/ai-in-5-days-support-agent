"""Non-blocking async customer memory consolidation backed by persistent SQLite.

Demo vs. Production Note:
    Uses aiosqlite (`novacart_memory.db`) strictly for local demo/testing.
    In production, customer memory consolidation persists to Vertex AI Memory
    Bank, Cloud SQL, or Firestore.
"""

from __future__ import annotations

import asyncio
import re
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path

import aiosqlite

from novacart_agent.config import NovaCartSettings, get_settings
from novacart_agent.observability.logging_config import get_logger
from novacart_agent.observability.pii_redactor import PIIRedactor, get_pii_redactor
from novacart_agent.observability.tracing import get_tracer

logger = get_logger("novacart.memory")

_PREFERENCE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bprefer[s]?\s+store\s+credit\b", re.I), "Prefers NovaCart store credit"),
    (re.compile(r"\bprefer[s]?\s+replacement\b", re.I), "Prefers product replacement over refund"),
    (re.compile(r"\bprefer[s]?\s+cash\s+refund\b", re.I), "Prefers cash refund to original card"),
    (re.compile(r"\bexpress\s+shipping\b", re.I), "Frequently uses express shipping"),
    (re.compile(r"\bcontact\s+via\s+(?:chat|portal)\b", re.I), "Prefers in-portal chat updates"),
)


class AsyncCustomerMemoryService:
    """Consolidates PII-scrubbed customer preferences asynchronously without blocking turns."""

    def __init__(
        self,
        db_path: str | None = None,
        redactor: PIIRedactor | None = None,
        settings: NovaCartSettings | None = None,
    ) -> None:
        cfg = settings or get_settings()
        self.db_path = db_path or cfg.memory_db_path
        self._redactor = redactor or get_pii_redactor()
        self._pending_tasks: set[asyncio.Task[None]] = set()
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema_sync()

    def _init_schema_sync(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS customer_memories (
                    memory_id TEXT PRIMARY KEY,
                    customer_id TEXT NOT NULL,
                    preference_summary TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(customer_id, preference_summary)
                )
                """
            )
            conn.commit()

    def extract_preferences(self, conversation_text: str) -> list[str]:
        """Extract durable preference signals and scrub any PII before persistence."""
        scrubbed = self._redactor.redact_text(conversation_text)
        extracted: list[str] = []
        for pattern, label in _PREFERENCE_PATTERNS:
            if pattern.search(scrubbed):
                extracted.append(label)

        # Also capture explicit "remember that ..." customer statements (PII-redacted).
        explicit_match = re.search(
            r"\b(?:please\s+)?remember\s+(?:that\s+)?([^.!?\n]{6,140})",
            scrubbed,
            re.IGNORECASE,
        )
        if explicit_match:
            note = self._redactor.redact_text(explicit_match.group(1).strip())
            extracted.append(f"Customer note: {note}")

        return list(dict.fromkeys(extracted))

    async def consolidate_turn_memory(self, customer_id: str, conversation_text: str) -> list[str]:
        """Asynchronously extract, redact, and persist durable customer preferences."""
        tracer = get_tracer("novacart.memory")
        with tracer.start_as_current_span("memory.consolidate") as span:
            span.set_attribute("novacart.customer_id", customer_id)
            preferences = self.extract_preferences(conversation_text)
            if not preferences:
                span.set_attribute("novacart.preferences_saved", 0)
                return []

            now = datetime.now(UTC).isoformat()
            async with aiosqlite.connect(self.db_path) as db:
                for pref in preferences:
                    safe_pref = self._redactor.redact_text(pref)
                    await db.execute(
                        """
                        INSERT INTO customer_memories
                            (memory_id, customer_id, preference_summary, updated_at)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(customer_id, preference_summary)
                        DO UPDATE SET updated_at = excluded.updated_at
                        """,
                        (f"MEM-{uuid.uuid4().hex[:8].upper()}", customer_id, safe_pref, now),
                    )
                await db.commit()

            span.set_attribute("novacart.preferences_saved", len(preferences))
            logger.info(
                "memory_consolidated",
                customer_id=customer_id,
                preferences_count=len(preferences),
                preferences=preferences,
            )
            return preferences

    def schedule_consolidation(
        self, customer_id: str, conversation_text: str
    ) -> asyncio.Task[None] | None:
        """Fire-and-forget background task so user turns never block on memory writes."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return None

        async def _runner() -> None:
            try:
                await self.consolidate_turn_memory(customer_id, conversation_text)
            except Exception as exc:  # pragma: no cover - defensive background guard
                logger.error(
                    "memory_consolidation_failed",
                    customer_id=customer_id,
                    error=str(exc),
                )

        task = loop.create_task(_runner(), name=f"consolidate-memory-{customer_id}")
        self._pending_tasks.add(task)
        task.add_done_callback(self._pending_tasks.discard)
        return task

    async def drain(self) -> None:
        """Await all pending background memory tasks cleanly (for CLI exit & tests)."""
        if not self._pending_tasks:
            return
        pending = list(self._pending_tasks)
        await asyncio.gather(*pending, return_exceptions=True)

    async def get_preferences(self, customer_id: str) -> list[str]:
        """Fetch stored, PII-redacted customer preferences asynchronously."""
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                """
                SELECT preference_summary
                FROM customer_memories
                WHERE customer_id = ?
                ORDER BY updated_at DESC
                """,
                (customer_id,),
            ) as cursor:
                rows = await cursor.fetchall()
        return [str(row[0]) for row in rows]

    def get_preferences_sync(self, customer_id: str) -> list[str]:
        """Synchronous preference lookup for synchronous read tools."""
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT preference_summary
                FROM customer_memories
                WHERE customer_id = ?
                ORDER BY updated_at DESC
                """,
                (customer_id,),
            ).fetchall()
        return [str(row[0]) for row in rows]


_default_memory_service: AsyncCustomerMemoryService | None = None


def get_memory_service() -> AsyncCustomerMemoryService:
    global _default_memory_service
    if _default_memory_service is None:
        _default_memory_service = AsyncCustomerMemoryService()
    return _default_memory_service


def set_memory_service(service: AsyncCustomerMemoryService | None) -> None:
    """Allow dependency injection in offline tests."""
    global _default_memory_service
    _default_memory_service = service
