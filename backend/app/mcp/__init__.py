"""Model Context Protocol (MCP) server package for Personagraph (RAGbot)."""

from .client import (
    DEFAULT_BASE_URL,
    DEFAULT_TIMEOUT,
    MAX_UPLOAD_BYTES,
    OWNER_PREFIX,
    RagbotAPIError,
    RagbotClient,
    build_auth_headers,
    get_base_url,
    get_timeout,
    opaque_owner_id,
)

__all__ = [
    "DEFAULT_BASE_URL",
    "DEFAULT_TIMEOUT",
    "MAX_UPLOAD_BYTES",
    "OWNER_PREFIX",
    "RagbotAPIError",
    "RagbotClient",
    "build_auth_headers",
    "get_base_url",
    "get_timeout",
    "opaque_owner_id",
]
