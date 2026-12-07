"""Persistent SQLite Order/Ledger Store and Dual-Mode Policy Retriever.

Demo vs. Production Note:
    Local SQLite (`novacart_store.db`) and the local TF-IDF vector index are used
    strictly for local demo and offline testing. In production, the Order Store maps
    to Cloud SQL (PostgreSQL) / Spanner and PolicyRetriever queries Vertex AI Search.
"""

from __future__ import annotations

import math
import re
import sqlite3
import uuid
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from novacart_agent.config import NovaCartSettings, get_settings
from novacart_agent.data.seed_data import (
    POLICY_CLAUSES,
    SEED_CUSTOMERS,
    SEED_ORDERS,
    PolicyClause,
)
from novacart_agent.schemas import PolicyClauseMatch, PolicySearchResponse

_TOKEN_RE = re.compile(r"[a-z0-9]+")


class NovaCartOrderStore:
    """Persistent SQLite store for synthetic orders, customers, refunds, and tickets."""

    def __init__(self, db_path: str | None = None) -> None:
        settings = get_settings()
        self.db_path = db_path or settings.order_db_path
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        self._seed_if_empty()

    def _init_schema(self) -> None:
        with self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS customers (
                    customer_id TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    loyalty_tier TEXT NOT NULL,
                    account_standing TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS orders (
                    order_id TEXT PRIMARY KEY,
                    customer_id TEXT NOT NULL,
                    item_name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    unit_price_usd REAL NOT NULL,
                    delivered_days_ago INTEGER,
                    opened INTEGER NOT NULL,
                    reported_defective INTEGER NOT NULL,
                    shipment_status TEXT NOT NULL,
                    carrier TEXT NOT NULL,
                    tracking_number TEXT NOT NULL,
                    refund_status TEXT NOT NULL DEFAULT 'none',
                    FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
                );

                CREATE TABLE IF NOT EXISTS refund_ledger (
                    refund_id TEXT PRIMARY KEY,
                    order_id TEXT NOT NULL UNIQUE,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    action_type TEXT NOT NULL,
                    amount_usd REAL NOT NULL,
                    hitl_approved INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (order_id) REFERENCES orders(order_id)
                );

                CREATE TABLE IF NOT EXISTS escalation_tickets (
                    ticket_id TEXT PRIMARY KEY,
                    order_id TEXT NOT NULL,
                    reason_code TEXT NOT NULL,
                    summary_redacted TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def _seed_if_empty(self) -> None:
        cur = self._conn.execute("SELECT COUNT(*) FROM customers")
        if cur.fetchone()[0] > 0:
            return
        with self._conn:
            self._conn.executemany(
                """
                INSERT OR IGNORE INTO customers
                    (customer_id, display_name, loyalty_tier, account_standing)
                VALUES (?, ?, ?, ?)
                """,
                [
                    (c.customer_id, c.display_name, c.loyalty_tier, c.account_standing)
                    for c in SEED_CUSTOMERS
                ],
            )
            self._conn.executemany(
                """
                INSERT OR IGNORE INTO orders
                    (order_id, customer_id, item_name, category, unit_price_usd,
                     delivered_days_ago, opened, reported_defective, shipment_status,
                     carrier, tracking_number, refund_status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        o.order_id,
                        o.customer_id,
                        o.item_name,
                        o.category,
                        o.unit_price_usd,
                        o.delivered_days_ago,
                        int(o.opened),
                        int(o.reported_defective),
                        o.shipment_status,
                        o.carrier,
                        o.tracking_number,
                        o.refund_status,
                    )
                    for o in SEED_ORDERS
                ],
            )

    def get_order(self, order_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM orders WHERE order_id = ?", (order_id,)
        ).fetchone()
        if not row:
            return None
        data = dict(row)
        data["opened"] = bool(data["opened"])
        data["reported_defective"] = bool(data["reported_defective"])
        return data

    def get_customer(self, customer_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM customers WHERE customer_id = ?", (customer_id,)
        ).fetchone()
        return dict(row) if row else None

    def resolve_customer_by_order(self, order_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            """
            SELECT c.*
            FROM customers c
            JOIN orders o ON o.customer_id = c.customer_id
            WHERE o.order_id = ?
            """,
            (order_id,),
        ).fetchone()
        return dict(row) if row else None

    def get_refund_by_order_or_key(
        self, order_id: str, idempotency_key: str
    ) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM refund_ledger WHERE order_id = ? OR idempotency_key = ?",
            (order_id, idempotency_key),
        ).fetchone()
        return dict(row) if row else None

    def record_refund_transaction(
        self,
        *,
        order_id: str,
        action_type: str,
        amount_usd: float,
        hitl_approved: bool,
        reason: str,
        idempotency_key: str,
    ) -> tuple[dict[str, Any], bool]:
        """Idempotently record a refund/store-credit payout.

        Returns `(record, created)` where `created=False` indicates an existing
        record was returned without duplicating the payout.
        """
        existing = self.get_refund_by_order_or_key(order_id, idempotency_key)
        if existing:
            return existing, False

        refund_id = f"REF-{uuid.uuid4().hex[:8].upper()}"
        created_at = datetime.now(UTC).isoformat()
        new_order_status = "store_credit" if action_type == "store_credit" else "refunded"

        with self._conn:
            self._conn.execute(
                """
                INSERT INTO refund_ledger
                    (refund_id, order_id, idempotency_key, action_type, amount_usd,
                     hitl_approved, reason, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    refund_id,
                    order_id,
                    idempotency_key,
                    action_type,
                    round(amount_usd, 2),
                    int(hitl_approved),
                    reason,
                    created_at,
                ),
            )
            self._conn.execute(
                "UPDATE orders SET refund_status = ? WHERE order_id = ?",
                (new_order_status, order_id),
            )

        record = {
            "refund_id": refund_id,
            "order_id": order_id,
            "idempotency_key": idempotency_key,
            "action_type": action_type,
            "amount_usd": round(amount_usd, 2),
            "hitl_approved": hitl_approved,
            "reason": reason,
            "created_at": created_at,
        }
        return record, True

    def cancel_shipment(self, order_id: str) -> bool:
        with self._conn:
            cur = self._conn.execute(
                """
                UPDATE orders
                SET shipment_status = 'cancelled', refund_status = 'cancelled'
                WHERE order_id = ? AND shipment_status IN ('processing', 'in_transit_express')
                """,
                (order_id,),
            )
            return cur.rowcount > 0

    def create_escalation_ticket(
        self, *, order_id: str, reason_code: str, summary_redacted: str
    ) -> dict[str, Any]:
        ticket_id = f"ESC-{uuid.uuid4().hex[:8].upper()}"
        created_at = datetime.now(UTC).isoformat()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO escalation_tickets
                    (ticket_id, order_id, reason_code, summary_redacted, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (ticket_id, order_id, reason_code, summary_redacted, created_at),
            )
        return {
            "ticket_id": ticket_id,
            "order_id": order_id,
            "reason_code": reason_code,
            "summary_redacted": summary_redacted,
            "created_at": created_at,
        }

    def close(self) -> None:
        self._conn.close()


class PolicyRetriever:
    """Dual-mode policy RAG retriever (Vertex AI Search in prod; local TF-IDF in demo)."""

    def __init__(
        self,
        settings: NovaCartSettings | None = None,
        clauses: tuple[PolicyClause, ...] = POLICY_CLAUSES,
    ) -> None:
        self._settings = settings or get_settings()
        self._clauses = clauses
        self._doc_tokens = [self._tokenize_clause(c) for c in self._clauses]
        self._idf = self._compute_idf(self._doc_tokens)

    @staticmethod
    def _tokenize(text: str) -> list[str]:
        return _TOKEN_RE.findall(text.lower())

    def _tokenize_clause(self, clause: PolicyClause) -> Counter[str]:
        combined = f"{clause.section_id} {clause.title} {clause.content} {' '.join(clause.tags)}"
        return Counter(self._tokenize(combined))

    @staticmethod
    def _compute_idf(docs: list[Counter[str]]) -> dict[str, float]:
        n = len(docs)
        df: Counter[str] = Counter()
        for doc in docs:
            for term in doc:
                df[term] += 1
        return {term: math.log((n + 1) / (count + 1)) + 1.0 for term, count in df.items()}

    def _cosine_similarity(self, query_counts: Counter[str], doc_counts: Counter[str]) -> float:
        q_vec = {t: c * self._idf.get(t, 1.0) for t, c in query_counts.items()}
        d_vec = {t: c * self._idf.get(t, 1.0) for t, c in doc_counts.items()}
        dot = sum(q_vec[t] * d_vec.get(t, 0.0) for t in q_vec)
        q_norm = math.sqrt(sum(v * v for v in q_vec.values()))
        d_norm = math.sqrt(sum(v * v for v in d_vec.values()))
        if q_norm == 0.0 or d_norm == 0.0:
            return 0.0
        return min(1.0, max(0.0, dot / (q_norm * d_norm)))

    def _search_vertex_ai(self, query: str, top_k: int) -> PolicySearchResponse:
        from google.cloud import discoveryengine_v1 as discoveryengine

        client = discoveryengine.SearchServiceClient()
        serving_config = (
            f"{self._settings.vertex_search_datastore}/servingConfigs/default_config"
        )
        request = discoveryengine.SearchRequest(
            serving_config=serving_config,
            query=query,
            page_size=top_k,
        )
        response = client.search(request=request)
        matches: list[PolicyClauseMatch] = []
        for idx, result in enumerate(response.results):
            struct_data = dict(result.document.struct_data) if result.document.struct_data else {}
            matches.append(
                PolicyClauseMatch(
                    section_id=str(struct_data.get("section_id", f"VAI-{idx + 1}")),
                    title=str(struct_data.get("title", "Policy Clause")),
                    content=str(struct_data.get("content", "")),
                    relevance_score=round(max(0.1, 1.0 - idx * 0.1), 4),
                )
            )
        return PolicySearchResponse(
            backend="vertex_ai_search",
            query=query,
            matches=matches[:top_k],
        )

    def search(self, query: str, top_k: int = 3) -> PolicySearchResponse:
        """Search NovaCart return/refund policies via Vertex AI Search or local vector index."""
        if self._settings.vertex_search_datastore:
            return self._search_vertex_ai(query, top_k)

        query_counts = Counter(self._tokenize(query))
        scored = [
            (self._cosine_similarity(query_counts, doc_tokens), clause)
            for doc_tokens, clause in zip(self._doc_tokens, self._clauses, strict=True)
        ]
        scored.sort(key=lambda item: item[0], reverse=True)
        matches = [
            PolicyClauseMatch(
                section_id=clause.section_id,
                title=clause.title,
                content=clause.content,
                relevance_score=round(score, 4),
            )
            for score, clause in scored[:top_k]
            if score > 0.0
        ]
        if not matches:
            fallback = self._clauses[0]
            matches = [
                PolicyClauseMatch(
                    section_id=fallback.section_id,
                    title=fallback.title,
                    content=fallback.content,
                    relevance_score=0.05,
                )
            ]
        return PolicySearchResponse(
            backend="local_vector_index",
            query=query,
            matches=matches,
        )


_default_order_store: NovaCartOrderStore | None = None
_default_policy_retriever: PolicyRetriever | None = None


def get_order_store() -> NovaCartOrderStore:
    global _default_order_store
    if _default_order_store is None:
        _default_order_store = NovaCartOrderStore()
    return _default_order_store


def set_order_store(store: NovaCartOrderStore | None) -> None:
    """Allow dependency injection in offline tests."""
    global _default_order_store
    _default_order_store = store


def get_policy_retriever() -> PolicyRetriever:
    global _default_policy_retriever
    if _default_policy_retriever is None:
        _default_policy_retriever = PolicyRetriever()
    return _default_policy_retriever
