"""Secure secret injection using Google Cloud Secret Manager with local env fallback."""

from __future__ import annotations

import os
from typing import Protocol

from novacart_agent.config import NovaCartSettings, get_settings


class SecretNotFoundError(RuntimeError):
    """Raised when a required runtime secret cannot be resolved securely."""


class _SecretClientProtocol(Protocol):
    def get_secret(self, resource_name: str) -> str: ...


class SecretProvider:
    """Fetches runtime credentials via ADK SecretManagerClient or local env fallback.

    Production mode (`use_secret_manager=True`):
        Uses `google.adk.integrations.secret_manager.SecretManagerClient`
        authenticated via Application Default Credentials (ADC) and scoped
        `roles/secretmanager.secretAccessor` IAM bindings.

    Local demo mode (`use_secret_manager=False`):
        Reads from environment variables so developers never hardcode secrets
        and can run tests without deploying Secret Manager resources.
    """

    def __init__(
        self,
        settings: NovaCartSettings | None = None,
        client: _SecretClientProtocol | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._client = client

    def _get_gcp_client(self) -> _SecretClientProtocol:
        if self._client is not None:
            return self._client
        from google.adk.integrations.secret_manager import SecretManagerClient

        self._client = SecretManagerClient()
        return self._client

    def build_resource_name(self, secret_id: str, version: str = "latest") -> str:
        """Build a canonical Google Cloud Secret Manager resource path."""
        project_id = self._settings.gcp_project_id
        if not project_id:
            raise SecretNotFoundError(
                "GOOGLE_CLOUD_PROJECT must be set when NOVACART_USE_SECRET_MANAGER=TRUE."
            )
        return f"projects/{project_id}/secrets/{secret_id}/versions/{version}"

    def get_secret(
        self,
        secret_id: str,
        *,
        env_var_fallback: str | None = None,
        version: str = "latest",
    ) -> str:
        """Retrieve a secret value securely without logging or hardcoding fallbacks."""
        if self._settings.use_secret_manager:
            resource_name = self.build_resource_name(secret_id, version=version)
            client = self._get_gcp_client()
            value = client.get_secret(resource_name)
            if not value:
                raise SecretNotFoundError(f"Empty secret payload for '{secret_id}'.")
            return value

        env_name = env_var_fallback or secret_id.upper().replace("-", "_")
        env_value = os.getenv(env_name)
        if env_value:
            return env_value

        raise SecretNotFoundError(
            f"Secret '{secret_id}' not found in environment variable '{env_name}'. "
            "Enable Secret Manager (NOVACART_USE_SECRET_MANAGER=TRUE) or set the "
            "environment variable locally in .env."
        )

    def get_safe_metadata(self, secret_id: str) -> dict[str, str]:
        """Return non-sensitive metadata safe to attach to structured logs or spans."""
        source = "gcp_secret_manager" if self._settings.use_secret_manager else "local_env"
        return {"secret_id": secret_id, "secret_source": source}
