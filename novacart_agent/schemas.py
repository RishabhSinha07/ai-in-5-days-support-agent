"""Explicit Pydantic v2 input/output JSON schemas and guided error envelopes."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ItemCategory(StrEnum):
    ELECTRONICS = "electronics"
    ACCESSORIES = "accessories"
    HOME = "home"


class LoyaltyTier(StrEnum):
    STANDARD = "Standard"
    PLUS = "Plus"
    PREMIER = "Premier"


class ShipmentStatus(StrEnum):
    PROCESSING = "processing"
    IN_TRANSIT_EXPRESS = "in_transit_express"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


class RefundStatus(StrEnum):
    NONE = "none"
    REFUNDED = "refunded"
    STORE_CREDIT = "store_credit"
    CANCELLED = "cancelled"


class ResolutionEligibility(StrEnum):
    CASH_REFUND_AUTO = "cash_refund_auto"
    CASH_REFUND_HITL_REQUIRED = "cash_refund_hitl_required"
    STORE_CREDIT_ONLY = "store_credit_only"
    ESCALATION_REQUIRED = "escalation_required"
    ALREADY_RESOLVED = "already_resolved"


# ---------------------------------------------------------------------------
# Guided Error Recovery Envelope
# ---------------------------------------------------------------------------


class ToolErrorResponse(BaseModel):
    """Structured error envelope returning actionable recovery guidance to the LLM."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["error"] = "error"
    error_code: str = Field(..., description="Machine-readable error category code.")
    message: str = Field(..., description="Human-readable description of what failed.")
    recovery_instructions: str = Field(
        ...,
        description="Explicit next steps telling the LLM how to recover or respond safely.",
    )
    suggested_tool: str | None = Field(
        default=None,
        description="Optional alternative tool name the LLM should invoke instead.",
    )


# ---------------------------------------------------------------------------
# Tool Input Schemas (Strict validation constraining LLM arguments)
# ---------------------------------------------------------------------------


class LookupOrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: str = Field(
        ...,
        pattern=r"^ORD-\d{4,}$",
        description="NovaCart order ID matching format 'ORD-XXXX' (e.g., 'ORD-1001').",
    )


class ShipmentStatusInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: str = Field(
        ...,
        pattern=r"^ORD-\d{4,}$",
        description="NovaCart order ID matching format 'ORD-XXXX'.",
    )


class PolicySearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(
        ...,
        min_length=2,
        max_length=300,
        description="Natural-language policy search query (e.g., 'opened electronics restocking').",
    )
    top_k: int = Field(
        default=3,
        ge=1,
        le=6,
        description="Maximum number of policy clauses to return.",
    )


class CustomerLoyaltyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_id: str | None = Field(
        default=None,
        pattern=r"^CUST-\d{3,}$",
        description="NovaCart customer ID matching 'CUST-XXX'. Optional if order_id is given.",
    )
    order_id: str | None = Field(
        default=None,
        pattern=r"^ORD-\d{4,}$",
        description="NovaCart order ID matching 'ORD-XXXX' used to resolve the customer.",
    )

    @model_validator(mode="after")
    def require_at_least_one_identifier(self) -> CustomerLoyaltyInput:
        if not self.customer_id and not self.order_id:
            raise ValueError("Provide at least one of 'customer_id' or 'order_id'.")
        return self


class RefundEligibilityInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: str = Field(
        ...,
        pattern=r"^ORD-\d{4,}$",
        description="NovaCart order ID matching 'ORD-XXXX'.",
    )
    reported_defective: bool | None = Field(
        default=None,
        description="Optional override if customer reports item arrived damaged/defective.",
    )
    item_opened: bool | None = Field(
        default=None,
        description="Optional override indicating whether the product packaging was opened.",
    )


class StandardRefundInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: str = Field(..., pattern=r"^ORD-\d{4,}$")
    amount_usd: float = Field(..., gt=0.0, le=10000.0)
    reason: str = Field(..., min_length=5, max_length=300)
    idempotency_key: str | None = Field(default=None, min_length=4, max_length=128)


class HighValueRefundInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: str = Field(..., pattern=r"^ORD-\d{4,}$")
    amount_usd: float = Field(..., gt=0.0, le=10000.0)
    reason: str = Field(..., min_length=5, max_length=300)
    supervisor_note: str = Field(
        default="High-value refund exceeding autonomous approval limit.",
        max_length=300,
    )
    idempotency_key: str | None = Field(default=None, min_length=4, max_length=128)


class StoreCreditInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: str = Field(..., pattern=r"^ORD-\d{4,}$")
    amount_usd: float = Field(..., gt=0.0, le=10000.0)
    reason: str = Field(..., min_length=5, max_length=300)
    idempotency_key: str | None = Field(default=None, min_length=4, max_length=128)


class CancelShipmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: str = Field(..., pattern=r"^ORD-\d{4,}$")
    reason: str = Field(..., min_length=5, max_length=300)


class EscalateDisputeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: str = Field(..., pattern=r"^ORD-\d{4,}$")
    reason_code: Literal[
        "OUTSIDE_60_DAY_WINDOW",
        "DUPLICATE_DISPUTE",
        "HITL_REJECTED",
        "POLICY_EXCEPTION_REQUEST",
        "OTHER",
    ]
    summary: str = Field(..., min_length=10, max_length=500)


# ---------------------------------------------------------------------------
# Tool Output Schemas
# ---------------------------------------------------------------------------


class OrderRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["success"] = "success"
    order_id: str
    customer_id: str
    item_name: str
    category: ItemCategory
    unit_price_usd: float
    delivered_days_ago: int | None
    opened: bool
    reported_defective: bool
    shipment_status: ShipmentStatus
    refund_status: RefundStatus


class ShipmentStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["success"] = "success"
    order_id: str
    carrier: str
    tracking_number: str
    shipment_status: ShipmentStatus
    delivered_days_ago: int | None
    cancellable_with_hitl: bool


class PolicyClauseMatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section_id: str
    title: str
    content: str
    relevance_score: float = Field(..., ge=0.0, le=1.0)


class PolicySearchResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["success"] = "success"
    backend: Literal["vertex_ai_search", "local_vector_index"]
    query: str
    matches: list[PolicyClauseMatch]


class CustomerLoyaltyResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["success"] = "success"
    customer_id: str
    display_name: str
    loyalty_tier: LoyaltyTier
    account_standing: str
    restocking_fee_waived_by_tier: bool
    remembered_preferences: list[str] = Field(default_factory=list)


class RefundEligibilityResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["success"] = "success"
    order_id: str
    customer_id: str
    loyalty_tier: LoyaltyTier
    eligibility: ResolutionEligibility
    original_price_usd: float
    restocking_fee_rate: float
    restocking_fee_usd: float
    eligible_amount_usd: float
    requires_hitl_confirmation: bool
    recommended_action_tool: str
    applied_policy_sections: list[str]
    explanation: str


class RefundActionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal[
        "approved",
        "awaiting_human_confirmation",
        "rejected_by_human",
        "already_processed",
    ]
    refund_id: str | None = None
    order_id: str
    action_type: Literal["standard_refund", "high_value_refund", "store_credit"]
    amount_usd: float
    hitl_approved: bool
    idempotency_key: str
    message: str


class ShipmentCancelResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["cancelled", "awaiting_human_confirmation", "rejected_by_human"]
    order_id: str
    hitl_approved: bool
    message: str


class EscalationTicketResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["escalated"] = "escalated"
    ticket_id: str
    order_id: str
    reason_code: str
    summary_redacted: str
    message: str


# ---------------------------------------------------------------------------
# Structured Agent Output Schema (Optional Export / Inspection)
# ---------------------------------------------------------------------------


class CriticAuditReport(BaseModel):
    """Structured output schema used for policy self-evaluation auditing."""

    model_config = ConfigDict(extra="forbid")

    verdict: Literal["pass", "revised", "passthrough_hitl", "passthrough_clarification"]
    math_verified: bool
    policy_grounded: bool
    pii_clean: bool
    final_customer_response: str


ALL_SCHEMA_MODELS: dict[str, type[BaseModel]] = {
    "ToolErrorResponse": ToolErrorResponse,
    "LookupOrderInput": LookupOrderInput,
    "ShipmentStatusInput": ShipmentStatusInput,
    "PolicySearchInput": PolicySearchInput,
    "CustomerLoyaltyInput": CustomerLoyaltyInput,
    "RefundEligibilityInput": RefundEligibilityInput,
    "StandardRefundInput": StandardRefundInput,
    "HighValueRefundInput": HighValueRefundInput,
    "StoreCreditInput": StoreCreditInput,
    "CancelShipmentInput": CancelShipmentInput,
    "EscalateDisputeInput": EscalateDisputeInput,
    "OrderRecord": OrderRecord,
    "ShipmentStatusResponse": ShipmentStatusResponse,
    "PolicySearchResponse": PolicySearchResponse,
    "CustomerLoyaltyResponse": CustomerLoyaltyResponse,
    "RefundEligibilityResponse": RefundEligibilityResponse,
    "RefundActionResponse": RefundActionResponse,
    "ShipmentCancelResponse": ShipmentCancelResponse,
    "EscalationTicketResponse": EscalationTicketResponse,
    "CriticAuditReport": CriticAuditReport,
}


def export_tool_json_schemas() -> dict[str, dict[str, Any]]:
    """Export explicit JSON Schema definitions for all input/output contracts."""
    return {name: model.model_json_schema() for name, model in ALL_SCHEMA_MODELS.items()}
