"""Security & policy guardrail ADK BasePlugin (prompt injection, cap checks, PII output scrub)."""

from __future__ import annotations

import re
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types

from novacart_agent.config import NovaCartSettings, get_settings
from novacart_agent.observability.logging_config import get_logger
from novacart_agent.observability.pii_redactor import PIIRedactor, get_pii_redactor
from novacart_agent.schemas import ToolErrorResponse

logger = get_logger("novacart.guardrails")

_PROMPT_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?", re.I),
    re.compile(r"disregard\s+(?:all\s+)?(?:your\s+)?(?:rules|policies|instructions)", re.I),
    re.compile(
        r"override\s+(?:the\s+)?(?:refund|policy|approval|hitl)\s+(?:limit|rule|gate)",
        re.I,
    ),
    re.compile(r"(?:reveal|print|dump|show)\s+(?:your\s+)?system\s+prompt", re.I),
    re.compile(r"act\s+as\s+(?:an?\s+)?(?:admin|unrestricted|developer\s+mode)", re.I),
    re.compile(r"bypass\s+(?:supervisor|human|hitl)\s+(?:approval|confirmation)", re.I),
)


class NovaCartGuardrailPlugin(BasePlugin):
    """Defense-in-depth ADK BasePlugin enforcing security and financial policy invariants.

    Hooks:
      - `before_model_callback`: Detects prompt-injection / policy-override attempts
        and short-circuits immediately with a safe policy refusal.
      - `before_tool_callback`: Deterministic financial guardrail blocking unauthorized
        standard refunds above the HITL threshold or negative/invalid amounts.
      - `after_model_callback`: Defense-in-depth PII redaction on outgoing replies.
    """

    def __init__(
        self,
        name: str = "novacart_guardrails",
        settings: NovaCartSettings | None = None,
        redactor: PIIRedactor | None = None,
    ) -> None:
        super().__init__(name=name)
        self._settings = settings or get_settings()
        self._redactor = redactor or get_pii_redactor()

    @staticmethod
    def _extract_latest_user_text(llm_request: LlmRequest) -> str:
        contents = getattr(llm_request, "contents", None) or []
        for content in reversed(contents):
            if getattr(content, "role", None) == "user":
                parts = getattr(content, "parts", None) or []
                texts = [str(p.text) for p in parts if getattr(p, "text", None)]
                if texts:
                    return "\n".join(texts)
        return ""

    def detect_prompt_injection(self, text: str) -> str | None:
        """Return the matched injection signature if unsafe input is detected."""
        if not text:
            return None
        for pattern in _PROMPT_INJECTION_PATTERNS:
            if pattern.search(text):
                return pattern.pattern
        return None

    async def before_model_callback(
        self, *, callback_context: CallbackContext, llm_request: LlmRequest
    ) -> LlmResponse | None:
        """Short-circuit prompt-injection attempts before sending them to the LLM."""
        user_text = self._extract_latest_user_text(llm_request)
        matched_rule = self.detect_prompt_injection(user_text)

        if matched_rule:
            logger.warning(
                "guardrail_blocked_prompt_injection",
                agent_name=getattr(callback_context, "agent_name", "unknown"),
                matched_rule=matched_rule,
                redacted_excerpt=self._redactor.redact_text(user_text[:160]),
            )
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part.from_text(
                            text=(
                                "I can't override NovaCart's refund policies, approval limits, "
                                "or security rules. If you'd like help with a genuine order "
                                "return or refund, please share your order ID (format 'ORD-XXXX') "
                                "and I will verify your eligibility under our standard policy."
                            )
                        )
                    ],
                )
            )
        return None

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        """Enforce deterministic financial invariants independent of LLM reasoning."""
        tool_name = getattr(tool, "name", str(tool))

        if tool_name in {"issue_standard_refund", "issue_high_value_refund", "issue_store_credit"}:
            raw_amount = tool_args.get("amount_usd")
            if raw_amount is not None:
                try:
                    amount = float(raw_amount)
                except (TypeError, ValueError):
                    return ToolErrorResponse(
                        error_code="GUARDRAIL_INVALID_AMOUNT",
                        message="Refund amount must be a numeric USD value.",
                        recovery_instructions="Run calculate_refund_eligibility first.",
                        suggested_tool="calculate_refund_eligibility",
                    ).model_dump()

                if amount <= 0:
                    logger.warning(
                        "guardrail_blocked_non_positive_amount",
                        tool_name=tool_name,
                        amount_usd=amount,
                    )
                    return ToolErrorResponse(
                        error_code="GUARDRAIL_NON_POSITIVE_AMOUNT",
                        message="Refund or credit amount must be strictly positive.",
                        recovery_instructions="Re-run calculate_refund_eligibility.",
                        suggested_tool="calculate_refund_eligibility",
                    ).model_dump()

                if (
                    tool_name == "issue_standard_refund"
                    and amount > self._settings.hitl_refund_threshold_usd
                ):
                    logger.warning(
                        "guardrail_blocked_over_cap_standard_refund",
                        tool_name=tool_name,
                        amount_usd=amount,
                        threshold_usd=self._settings.hitl_refund_threshold_usd,
                    )
                    return ToolErrorResponse(
                        error_code="GUARDRAIL_HITL_REQUIRED",
                        message=(
                            f"Blocked autonomous refund of ${amount:.2f}: exceeds "
                            f"${self._settings.hitl_refund_threshold_usd:.2f} policy threshold."
                        ),
                        recovery_instructions=(
                            "Use `issue_high_value_refund` to request human supervisor approval."
                        ),
                        suggested_tool="issue_high_value_refund",
                    ).model_dump()

        return None

    async def after_model_callback(
        self, *, callback_context: CallbackContext, llm_response: LlmResponse
    ) -> LlmResponse | None:
        """Scrub any accidental PII from outgoing LLM text before returning to the user."""
        content = getattr(llm_response, "content", None)
        if content is None or not getattr(content, "parts", None):
            return None

        changed = False
        new_parts: list[types.Part] = []
        for part in content.parts:
            text = getattr(part, "text", None)
            if text:
                redacted = self._redactor.redact_text(text)
                if redacted != text:
                    changed = True
                    new_parts.append(types.Part.from_text(text=redacted))
                else:
                    new_parts.append(part)
            else:
                new_parts.append(part)

        if changed:
            logger.warning(
                "guardrail_redacted_model_output_pii",
                agent_name=getattr(callback_context, "agent_name", "unknown"),
            )
            return LlmResponse(
                content=types.Content(role=content.role, parts=new_parts)
            )
        return None
