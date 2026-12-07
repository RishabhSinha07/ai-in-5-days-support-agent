"""Active PII redaction pipeline using Google Cloud DLP with deterministic local fallback.

All logging, OpenTelemetry span attributes, and persistent memory writes pass
through PIIRedactor so raw emails, phone numbers, card numbers, SSNs, street
addresses, and tokens are never stored. Patterns are strictly scoped to preserve
synthetic business identifiers (ORD-XXXX, CUST-XXX), currency values, and dates.
"""

from __future__ import annotations

import re
from typing import Any

from novacart_agent.config import NovaCartSettings, get_settings

# Ordered carefully so more specific patterns (cards, SSNs, tokens) match before phones.
_SECRET_TOKEN_RE = re.compile(
    r"\b(?:Bearer\s+[A-Za-z0-9\-._~+/]+=*|AIza[0-9A-Za-z\-_]{20,}|"
    r"sk-[A-Za-z0-9]{16,}|gh[pousr]_[A-Za-z0-9]{20,})\b"
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_CARD_RE = re.compile(r"\b(?:\d[ \-]?){13,19}\b")
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_PHONE_RE = re.compile(
    r"(?<!\w)(?:\+?1[\s\-.]?)?(?:\(\d{3}\)|\d{3})[\s\-.]\d{3}[\s\-.]\d{4}(?!\w)"
)
_STREET_ADDRESS_RE = re.compile(
    r"\b\d{1,5}\s+[A-Z][A-Za-z0-9.\-]+(?:\s+[A-Z][A-Za-z0-9.\-]+){0,3}\s+"
    r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr|Court|Ct|Way)\b\.?",
    re.IGNORECASE,
)


class PIIRedactor:
    """Scrubs sensitive PII from text and nested payloads.

    Production mode (`enable_cloud_dlp=True`):
        Calls Google Cloud Sensitive Data Protection (Cloud DLP)
        `DlpServiceClient.deidentify_content` using INFO_TYPE masking, then runs
        local token/pattern defense-in-depth scrubbing.

    Local demo mode (`enable_cloud_dlp=False`):
        Runs deterministic regex-based redaction without requiring Cloud DLP APIs.
    """

    def __init__(self, settings: NovaCartSettings | None = None) -> None:
        self._settings = settings or get_settings()
        self._dlp_client: Any = None

    def _get_dlp_client(self) -> Any:
        if self._dlp_client is None:
            from google.cloud import dlp_v2

            self._dlp_client = dlp_v2.DlpServiceClient()
        return self._dlp_client

    def _redact_via_cloud_dlp(self, text: str) -> str:
        project_id = self._settings.gcp_project_id
        if not project_id:
            return text
        client = self._get_dlp_client()
        parent = f"projects/{project_id}/locations/global"
        inspect_config = {
            "info_types": [
                {"name": "EMAIL_ADDRESS"},
                {"name": "PHONE_NUMBER"},
                {"name": "CREDIT_CARD_NUMBER"},
                {"name": "US_SOCIAL_SECURITY_NUMBER"},
                {"name": "STREET_ADDRESS"},
            ]
        }
        deidentify_config = {
            "info_type_transformations": {
                "transformations": [
                    {
                        "primitive_transformation": {
                            "replace_with_info_type_config": {}
                        }
                    }
                ]
            }
        }
        response = client.deidentify_content(
            request={
                "parent": parent,
                "inspect_config": inspect_config,
                "deidentify_config": deidentify_config,
                "item": {"value": text},
            }
        )
        return str(response.item.value)

    @staticmethod
    def _redact_card_match(match: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", match.group(0))
        if 13 <= len(digits) <= 19:
            return "[REDACTED_CARD]"
        return match.group(0)

    def redact_text(self, text: str) -> str:
        """Return text with all detected PII and secrets replaced by redaction markers."""
        if not text:
            return text
        scrubbed = text
        if self._settings.enable_cloud_dlp:
            scrubbed = self._redact_via_cloud_dlp(scrubbed)

        scrubbed = _SECRET_TOKEN_RE.sub("[REDACTED_SECRET]", scrubbed)
        scrubbed = _EMAIL_RE.sub("[REDACTED_EMAIL]", scrubbed)
        scrubbed = _SSN_RE.sub("[REDACTED_SSN]", scrubbed)
        scrubbed = _CARD_RE.sub(self._redact_card_match, scrubbed)
        scrubbed = _PHONE_RE.sub("[REDACTED_PHONE]", scrubbed)
        scrubbed = _STREET_ADDRESS_RE.sub("[REDACTED_ADDRESS]", scrubbed)
        return scrubbed

    def redact_payload(self, value: Any) -> Any:
        """Recursively scrub strings inside dicts, lists, and tuples."""
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, dict):
            return {str(k): self.redact_payload(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.redact_payload(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self.redact_payload(item) for item in value)
        return value


_default_redactor: PIIRedactor | None = None


def get_pii_redactor() -> PIIRedactor:
    global _default_redactor
    if _default_redactor is None:
        _default_redactor = PIIRedactor()
    return _default_redactor
