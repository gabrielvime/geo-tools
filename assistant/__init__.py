"""Isolated multi-provider AI Assistant package for geo-tools Studio."""

from assistant.agent import AssistantAgent
from assistant.llm_client import ProviderResponse, ToolCall, call_llm_provider
from assistant.providers import (
    EXTERNAL_PROVIDERS,
    CredentialStore,
    ProviderSpec,
    audit_provider_auth,
    mask_api_key,
)
from assistant.tools import GEOTOOLS_TOOL_SCHEMAS, GeoToolsBridgeClient

__all__ = [
    "AssistantAgent",
    "CredentialStore",
    "EXTERNAL_PROVIDERS",
    "GEOTOOLS_TOOL_SCHEMAS",
    "GeoToolsBridgeClient",
    "ProviderResponse",
    "ProviderSpec",
    "ToolCall",
    "audit_provider_auth",
    "call_llm_provider",
    "mask_api_key",
]
