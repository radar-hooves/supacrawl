"""
Configuration for Supacrawl MCP server.

The MCP transport and deployment fields only; the scrape, search, LLM and guard
settings are ``supacrawl.config.Settings``, which the services and health share.

Security notes:
- ``SUPACRAWL_MCP_AUTH_TOKEN``: when set, the HTTP transport requires a bearer
  token on every inbound request. Omitting this env var leaves the HTTP surface
  unauthenticated — acceptable only on a loopback-bound, private network, or
  when the ``--insecure`` flag is explicitly passed to ``supacrawl-mcp``.
"""

from functools import lru_cache
from typing import ClassVar

from dotenv import load_dotenv
from mcp_common.config import BaseMCPSettings
from mcp_common.logging import setup_server_logging
from pydantic import Field, field_validator
from pydantic_settings import SettingsConfigDict

import supacrawl

load_dotenv()


class SupacrawlSettings(BaseMCPSettings):
    """Supacrawl MCP server settings.

    Extends the household base settings, which carry the fleet-wide broker
    fields (``PORTCULLIS_URL``, ``SIGNET_*``) the Portcullis consumer mixin
    reads, the shared ``ALLOWED_ORIGINS`` / ``ALLOWED_HOSTS`` /
    ``mask_error_details`` fields, and the lenient env source that lets a
    comma-separated list env var through.
    """

    # No upstream account: tools get the real SupacrawlServices, not a routing
    # proxy (which cannot be iterated, so supacrawl_health read "unhealthy").
    accountless: ClassVar[bool] = True

    model_config = SettingsConfigDict(
        env_prefix="SUPACRAWL_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Logging
    log_level: str = Field(default="INFO", description="Logging level")

    # ``package.module:callable``, a ``str -> str`` text filter every tool result
    # passes through. Unset changes nothing; unusable stops the server at start.
    output_filter: str | None = Field(
        default=None,
        description="Import path of a str -> str filter applied to every returned string (SUPACRAWL_OUTPUT_FILTER).",
    )

    # Bearer token for HTTP transport auth. No default — an empty/absent value
    # means the HTTP surface starts unauthenticated. The token is consumed at
    # startup only; it never appears in logs, errors, or tool responses.
    mcp_auth_token: str | None = Field(default=None)

    # MCP Server Configuration (without SUPACRAWL_ prefix). ALLOWED_ORIGINS and
    # ALLOWED_HOSTS are inherited from BaseMCPSettings; SERVICE_NAME stays here
    # because its default IS this server's identity.
    service_name: str = Field(default="supacrawl-mcp", alias="SERVICE_NAME")

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, v: str) -> str:
        """Ensure log level is valid."""
        valid_levels = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        upper = v.upper()
        if upper not in valid_levels:
            raise ValueError(f"Invalid log level: {v}. Must be one of {valid_levels}")
        return upper

    @field_validator("mcp_auth_token", mode="before")
    @classmethod
    def _reject_empty_token(cls, v: str | None) -> str | None:
        """Treat an all-whitespace token as absent so it cannot accidentally open auth."""
        if v is not None and not v.strip():
            return None
        return v


@lru_cache
def get_settings() -> SupacrawlSettings:
    """Get cached settings instance."""
    return SupacrawlSettings()


# Create settings instance
settings = get_settings()

# Export module-level constants for explicit imports
ALLOWED_ORIGINS = settings.allowed_origins
ALLOWED_HOSTS = settings.allowed_hosts
SERVICE_NAME = settings.service_name
SUPACRAWL_MASK_ERROR_DETAILS = settings.mask_error_details
SUPACRAWL_MCP_AUTH_TOKEN: str | None = settings.mcp_auth_token

# Setup logging using mcp-common structured JSON logging
# Version tracks the underlying supacrawl library for debugging clarity
SERVICE_VERSION = supacrawl.__version__

logger = setup_server_logging(SERVICE_NAME, SERVICE_VERSION)
