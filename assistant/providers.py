"""External AI provider registry, secure credential store, and live auth auditor.

Supports BYOK (API Key) authentication for external LLM providers:
  - Google Gemini (native REST generateContent + functionDeclarations)
  - OpenAI (Chat Completions + tools)
  - Anthropic Claude (Messages API + tool_use)
  - DeepSeek (OpenAI-compatible + tools)
  - Perplexity (OpenAI-compatible + JSON-action fallback)
  - OpenRouter (OpenAI-compatible + tools)
  - Groq (OpenAI-compatible + tools)
  - Custom OpenAI-compatible endpoints

Note: Consumer web logins (browser cookies for ChatGPT/Gemini/Claude web UIs)
are not supported for independent third-party apps; official programmatic access
uses provider API keys verified via `audit_provider_auth`.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

DEFAULT_CREDENTIALS_PATH = Path.home() / ".config" / "geo-tools" / "assistant_credentials.json"


@dataclass(frozen=True)
class ProviderSpec:
  """Metadata and API protocol specification for an external LLM provider."""

  provider_id: str
  display_name: str
  protocol: str  # "gemini" | "openai_compat" | "anthropic"
  base_url: str
  default_model: str
  models: tuple[str, ...]
  env_vars: tuple[str, ...]
  key_prefix_hint: str
  docs_url: str
  supports_native_tools: bool = True
  notes: str = ""

  def to_public_dict(self) -> dict[str, Any]:
    return {
        "provider_id": self.provider_id,
        "display_name": self.display_name,
        "protocol": self.protocol,
        "base_url": self.base_url,
        "default_model": self.default_model,
        "models": list(self.models),
        "env_vars": list(self.env_vars),
        "key_prefix_hint": self.key_prefix_hint,
        "docs_url": self.docs_url,
        "supports_native_tools": self.supports_native_tools,
        "notes": self.notes,
    }


EXTERNAL_PROVIDERS: dict[str, ProviderSpec] = {
    "gemini": ProviderSpec(
        provider_id="gemini",
        display_name="Google Gemini",
        protocol="gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta",
        default_model="gemini-3.8-flash",
        models=("gemini-3.8-flash", "gemini-2.5-flash", "gemini-2.5-flash-lite"),
        env_vars=("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        key_prefix_hint="AIza",
        docs_url="https://aistudio.google.com/apikey",
        supports_native_tools=True,
        notes="Free & paid API keys via Google AI Studio. Supports native function calling.",
    ),
    "openai": ProviderSpec(
        provider_id="openai",
        display_name="OpenAI (ChatGPT API)",
        protocol="openai_compat",
        base_url="https://api.openai.com/v1",
        default_model="gpt-4o-mini",
        models=("gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1"),
        env_vars=("OPENAI_API_KEY",),
        key_prefix_hint="sk-",
        docs_url="https://platform.openai.com/api-keys",
        supports_native_tools=True,
        notes="Requires an OpenAI Platform API key (separate from ChatGPT Plus web subscription).",
    ),
    "claude": ProviderSpec(
        provider_id="claude",
        display_name="Anthropic Claude",
        protocol="anthropic",
        base_url="https://api.anthropic.com/v1",
        default_model="claude-sonnet-4-20250514",
        models=("claude-sonnet-4-20250514", "claude-3-5-haiku-latest", "claude-3-7-sonnet-latest"),
        env_vars=("ANTHROPIC_API_KEY",),
        key_prefix_hint="sk-ant-",
        docs_url="https://console.anthropic.com/settings/keys",
        supports_native_tools=True,
        notes="Requires an Anthropic Console API key (separate from claude.ai web subscription).",
    ),
    "deepseek": ProviderSpec(
        provider_id="deepseek",
        display_name="DeepSeek",
        protocol="openai_compat",
        base_url="https://api.deepseek.com/v1",
        default_model="deepseek-chat",
        models=("deepseek-chat", "deepseek-reasoner"),
        env_vars=("DEEPSEEK_API_KEY",),
        key_prefix_hint="sk-",
        docs_url="https://platform.deepseek.com/api_keys",
        supports_native_tools=True,
        notes="Low-cost OpenAI-compatible API with native function calling on deepseek-chat.",
    ),
    "perplexity": ProviderSpec(
        provider_id="perplexity",
        display_name="Perplexity (Sonar)",
        protocol="openai_compat",
        base_url="https://api.perplexity.ai",
        default_model="sonar",
        models=("sonar", "sonar-pro", "sonar-reasoning-pro"),
        env_vars=("PERPLEXITY_API_KEY", "PPLX_API_KEY"),
        key_prefix_hint="pplx-",
        docs_url="https://www.perplexity.ai/settings/api",
        supports_native_tools=False,
        notes="Uses structured JSON tool-action fallback since Sonar API focuses on web-grounded chat.",
    ),
    "openrouter": ProviderSpec(
        provider_id="openrouter",
        display_name="OpenRouter",
        protocol="openai_compat",
        base_url="https://openrouter.ai/api/v1",
        default_model="google/gemini-2.5-flash",
        models=(
            "google/gemini-2.5-flash",
            "anthropic/claude-sonnet-4",
            "openai/gpt-4o-mini",
            "deepseek/deepseek-chat-v3-0324",
            "qwen/qwen-2.5-72b-instruct",
        ),
        env_vars=("OPENROUTER_API_KEY",),
        key_prefix_hint="sk-or-",
        docs_url="https://openrouter.ai/keys",
        supports_native_tools=True,
        notes="Unified API gateway to 200+ models with one key (includes free-tier models).",
    ),
    "groq": ProviderSpec(
        provider_id="groq",
        display_name="Groq",
        protocol="openai_compat",
        base_url="https://api.groq.com/openai/v1",
        default_model="llama-3.3-70b-versatile",
        models=("llama-3.3-70b-versatile", "qwen-qwq-32b", "llama-3.1-8b-instant"),
        env_vars=("GROQ_API_KEY",),
        key_prefix_hint="gsk_",
        docs_url="https://console.groq.com/keys",
        supports_native_tools=True,
        notes="Ultra-fast inference with free developer tier and OpenAI-compatible tool calling.",
    ),
    "custom": ProviderSpec(
        provider_id="custom",
        display_name="Custom OpenAI-Compatible",
        protocol="openai_compat",
        base_url="http://127.0.0.1:8000/v1",
        default_model="gpt-4o-mini",
        models=("gpt-4o-mini",),
        env_vars=("CUSTOM_LLM_API_KEY",),
        key_prefix_hint="",
        docs_url="",
        supports_native_tools=True,
        notes="Any OpenAI-compatible base URL (LiteLLM, vLLM, Azure proxy, self-hosted gateway).",
    ),
}


def mask_api_key(key: str | None) -> str:
  """Returns a safe masked preview of an API key (never exposing the full secret)."""
  raw = str(key or "").strip()
  if not raw:
    return ""
  if len(raw) <= 8:
    return "*" * len(raw)
  return f"{raw[:4]}...{raw[-4:]}"


class CredentialStore:
  """Persists per-provider API keys, selected models, and base URLs locally (`chmod 600`)."""

  def __init__(self, path: Path | None = None) -> None:
    env_override = os.environ.get("GEOTOOLS_ASSISTANT_CREDENTIALS", "").strip()
    self.path = (
        Path(path).expanduser().resolve()
        if path is not None
        else Path(env_override).expanduser().resolve()
        if env_override
        else DEFAULT_CREDENTIALS_PATH
    )

  def _load_raw(self) -> dict[str, Any]:
    if not self.path.is_file():
      return {"active_provider": "gemini", "providers": {}}
    try:
      data = json.loads(self.path.read_text(encoding="utf-8"))
      if isinstance(data, dict):
        data.setdefault("providers", {})
        return data
    except Exception:  # pylint: disable=broad-except
      pass
    return {"active_provider": "gemini", "providers": {}}

  def _save_raw(self, data: dict[str, Any]) -> None:
    self.path.parent.mkdir(parents=True, exist_ok=True)
    self.path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    try:
      os.chmod(self.path, 0o600)
    except OSError:
      pass

  def get_active_provider(self) -> str:
    raw = self._load_raw()
    pid = str(raw.get("active_provider") or "gemini").strip().lower()
    return pid if pid in EXTERNAL_PROVIDERS else "gemini"

  def get_provider_credentials(self, provider_id: str) -> dict[str, Any]:
    """Resolves credentials for `provider_id` (stored config > environment variables)."""
    pid = provider_id.strip().lower()
    if pid not in EXTERNAL_PROVIDERS:
      raise ValueError(f"Unsupported provider: {provider_id!r}")
    spec = EXTERNAL_PROVIDERS[pid]
    raw = self._load_raw()
    stored = (raw.get("providers") or {}).get(pid) or {}

    api_key = str(stored.get("api_key") or "").strip()
    key_source = "stored" if api_key else "none"
    if not api_key:
      for env_name in spec.env_vars:
        env_val = os.environ.get(env_name, "").strip()
        if env_val:
          api_key = env_val
          key_source = f"env:{env_name}"
          break

    model = str(stored.get("model") or spec.default_model).strip() or spec.default_model
    base_url = str(stored.get("base_url") or spec.base_url).strip().rstrip("/")
    return {
        "provider_id": pid,
        "api_key": api_key,
        "key_source": key_source,
        "model": model,
        "base_url": base_url,
    }

  def save_provider_credentials(
      self,
      provider_id: str,
      *,
      api_key: str | None = None,
      clear_key: bool = False,
      model: str | None = None,
      base_url: str | None = None,
      set_active: bool = True,
  ) -> dict[str, Any]:
    """Updates stored credentials/settings for `provider_id` and returns sanitized state."""
    pid = provider_id.strip().lower()
    if pid not in EXTERNAL_PROVIDERS:
      raise ValueError(f"Unsupported provider: {provider_id!r}")
    raw = self._load_raw()
    providers = raw.setdefault("providers", {})
    entry = dict(providers.get(pid) or {})
    if clear_key:
      entry.pop("api_key", None)
    elif api_key is not None and api_key.strip():
      entry["api_key"] = api_key.strip()
    if model is not None and model.strip():
      entry["model"] = model.strip()
    if base_url is not None and base_url.strip():
      entry["base_url"] = base_url.strip().rstrip("/")
    providers[pid] = entry
    if set_active:
      raw["active_provider"] = pid
    self._save_raw(raw)
    return self.get_public_provider_state(pid)

  def get_public_provider_state(self, provider_id: str) -> dict[str, Any]:
    """Returns sanitized metadata & masked credential status (never raw secrets)."""
    spec = EXTERNAL_PROVIDERS[provider_id]
    creds = self.get_provider_credentials(provider_id)
    return {
        **spec.to_public_dict(),
        "configured": bool(creds["api_key"]),
        "key_source": creds["key_source"],
        "api_key_masked": mask_api_key(creds["api_key"]),
        "active_model": creds["model"],
        "active_base_url": creds["base_url"],
    }

  def list_public_providers(self) -> dict[str, Any]:
    return {
        "active_provider": self.get_active_provider(),
        "credentials_path": str(self.path),
        "providers": [self.get_public_provider_state(pid) for pid in EXTERNAL_PROVIDERS],
    }


def audit_provider_auth(
    provider_id: str,
    *,
    store: CredentialStore | None = None,
    api_key_override: str | None = None,
    model_override: str | None = None,
    base_url_override: str | None = None,
    timeout_s: float = 15.0,
    session: requests.Session | None = None,
) -> dict[str, Any]:
  """Performs a live login/authentication audit against an external LLM provider.

  Checks:
    1. Credential availability (stored key or env var).
    2. Key prefix sanity warning (informational, non-blocking).
    3. Live HTTP verification against the provider's official auth/models endpoint
       so invalid keys (401), billing/quota issues (402/429), or network blocks
       are diagnosed clearly before running multi-step geospatial workflows.
  """
  pid = provider_id.strip().lower()
  if pid not in EXTERNAL_PROVIDERS:
    return {
        "ok": False,
        "provider_id": pid,
        "authenticated": False,
        "status": "unsupported_provider",
        "message": f"Unknown provider: {provider_id!r}",
    }

  spec = EXTERNAL_PROVIDERS[pid]
  cred_store = store or CredentialStore()
  creds = cred_store.get_provider_credentials(pid)
  api_key = (api_key_override or "").strip() or creds["api_key"]
  model = (model_override or "").strip() or creds["model"]
  base_url = ((base_url_override or "").strip() or creds["base_url"]).rstrip("/")

  warnings: list[str] = []
  if not api_key and pid != "custom":
    return {
        "ok": True,
        "provider_id": pid,
        "display_name": spec.display_name,
        "authenticated": False,
        "status": "missing_key",
        "key_source": "none",
        "api_key_masked": "",
        "model": model,
        "base_url": base_url,
        "docs_url": spec.docs_url,
        "warnings": [],
        "message": (
            f"No API key configured for {spec.display_name}. "
            f"Set {', '.join(spec.env_vars)} or enter your key in Provider Settings."
        ),
    }

  if spec.key_prefix_hint and api_key and not api_key.startswith(spec.key_prefix_hint):
    warnings.append(
        f"Key does not start with expected prefix '{spec.key_prefix_hint}' — double-check you pasted a {spec.display_name} API key."
    )

  http = session or requests.Session()
  t0 = time.monotonic()
  try:
    if spec.protocol == "gemini":
      resp = http.get(
          f"{base_url}/models",
          params={"key": api_key, "pageSize": 50},
          timeout=timeout_s,
      )
    elif spec.protocol == "anthropic":
      resp = http.get(
          f"{base_url}/models",
          headers={
              "x-api-key": api_key,
              "anthropic-version": "2023-06-01",
          },
          timeout=timeout_s,
      )
    elif pid == "perplexity":
      # Perplexity does not expose GET /models; verify with a minimal 1-token request.
      resp = http.post(
          f"{base_url}/chat/completions",
          headers={
              "Authorization": f"Bearer {api_key}",
              "Content-Type": "application/json",
          },
          json={
              "model": model,
              "messages": [{"role": "user", "content": "ping"}],
              "max_tokens": 1,
          },
          timeout=timeout_s,
      )
    else:
      headers: dict[str, str] = {}
      if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
      resp = http.get(f"{base_url}/models", headers=headers, timeout=timeout_s)

    latency_ms = int((time.monotonic() - t0) * 1000)
    code = int(resp.status_code)

    available_models: list[str] = []
    try:
      body = resp.json()
      if isinstance(body, dict):
        if isinstance(body.get("models"), list):
          available_models = [
              str(m.get("name", "")).removeprefix("models/")
              for m in body["models"]
              if isinstance(m, dict) and m.get("name")
          ][:30]
        elif isinstance(body.get("data"), list):
          available_models = [
              str(m.get("id", ""))
              for m in body["data"]
              if isinstance(m, dict) and m.get("id")
          ][:30]
    except Exception:  # pylint: disable=broad-except
      body = {}

    if 200 <= code < 300:
      return {
          "ok": True,
          "provider_id": pid,
          "display_name": spec.display_name,
          "authenticated": True,
          "status": "authenticated",
          "http_status": code,
          "latency_ms": latency_ms,
          "key_source": "override" if api_key_override else creds["key_source"],
          "api_key_masked": mask_api_key(api_key),
          "model": model,
          "base_url": base_url,
          "available_models": available_models,
          "warnings": [],
          "message": f"Authenticated with {spec.display_name} ({code} OK · {latency_ms} ms).",
      }

    if code in (401, 403):
      msg = f"Authentication failed ({code}) — invalid or revoked API key for {spec.display_name}."
      status_label = "invalid_key"
    elif code in (402, 429):
      msg = f"Key recognized but quota/billing limit reached ({code}) on {spec.display_name}."
      status_label = "quota_or_billing"
    else:
      err_detail = ""
      if isinstance(body, dict):
        err_obj = body.get("error")
        err_detail = err_obj.get("message", "") if isinstance(err_obj, dict) else str(err_obj or "")
      msg = f"Unexpected response HTTP {code} from {spec.display_name}: {err_detail[:180]}"
      status_label = "http_error"

    return {
        "ok": True,
        "provider_id": pid,
        "display_name": spec.display_name,
        "authenticated": False,
        "status": status_label,
        "http_status": code,
        "latency_ms": latency_ms,
        "key_source": "override" if api_key_override else creds["key_source"],
        "api_key_masked": mask_api_key(api_key),
        "model": model,
        "base_url": base_url,
        "docs_url": spec.docs_url,
        "warnings": warnings,
        "message": msg,
    }
  except requests.RequestException as exc:
    latency_ms = int((time.monotonic() - t0) * 1000)
    return {
        "ok": True,
        "provider_id": pid,
        "display_name": spec.display_name,
        "authenticated": False,
        "status": "network_error",
        "latency_ms": latency_ms,
        "key_source": "override" if api_key_override else creds["key_source"],
        "api_key_masked": mask_api_key(api_key),
        "model": model,
        "base_url": base_url,
        "warnings": warnings,
        "message": f"Network error reaching {base_url}: {exc}",
    }
