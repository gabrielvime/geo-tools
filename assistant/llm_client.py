"""Unified multi-provider LLM chat & tool-calling client (pure `requests`).

Supports three wire protocols transparently through one `ProviderResponse`:
  - `gemini`        Google Gemini `generateContent` with `functionDeclarations`.
  - `openai_compat` OpenAI, DeepSeek, Perplexity, OpenRouter, Groq, Custom.
  - `anthropic`     Anthropic Claude Messages API with `tool_use` / `tool_result`.

For providers without native function calling (e.g. Perplexity Sonar), falls
back cleanly to structured JSON tool-action blocks embedded in assistant text.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

import requests

from assistant.providers import EXTERNAL_PROVIDERS, ProviderSpec


@dataclass(frozen=True)
class ToolCall:
  """Normalized tool invocation emitted by any LLM provider."""

  call_id: str
  name: str
  arguments: dict[str, Any]


@dataclass
class ProviderResponse:
  """Normalized single-turn response from an LLM provider."""

  text: str = ""
  tool_calls: list[ToolCall] = field(default_factory=list)
  raw_assistant_message: dict[str, Any] | None = None
  usage: dict[str, Any] = field(default_factory=dict)


def _extract_json_tool_calls(text: str) -> tuple[str, list[ToolCall]]:
  """Parses fallback ```tool_call { "name": ..., "arguments": {...} } ``` blocks."""
  calls: list[ToolCall] = []
  pattern = re.compile(r"```tool_call\s*(\{.*?\})\s*```", re.DOTALL)
  for idx, match in enumerate(pattern.finditer(text), start=1):
    try:
      obj = json.loads(match.group(1))
      if isinstance(obj, dict) and obj.get("name"):
        args = obj.get("arguments")
        calls.append(
            ToolCall(
                call_id=f"fallback_call_{idx}",
                name=str(obj["name"]).strip(),
                arguments=args if isinstance(args, dict) else {},
            )
        )
    except json.JSONDecodeError:
      continue
  cleaned = pattern.sub("", text).strip()
  return cleaned, calls


def _sanitize_gemini_schema(schema: dict[str, Any]) -> dict[str, Any]:
  """Strips JSON Schema keywords rejected by Gemini's OpenAPI subset."""
  allowed = {"type", "description", "properties", "required", "items", "enum"}
  out: dict[str, Any] = {}
  for k, v in schema.items():
    if k not in allowed:
      continue
    if k == "properties" and isinstance(v, dict):
      out[k] = {
          pk: _sanitize_gemini_schema(pv) if isinstance(pv, dict) else pv
          for pk, pv in v.items()
      }
    elif k == "items" and isinstance(v, dict):
      out[k] = _sanitize_gemini_schema(v)
    else:
      out[k] = v
  return out


def _call_gemini(
    *,
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    messages: list[dict[str, Any]],
    tool_schemas: list[dict[str, Any]],
    timeout_s: float,
    session: requests.Session,
) -> ProviderResponse:
  """Calls Google Gemini `generateContent` with native function calling."""
  contents: list[dict[str, Any]] = []
  for msg in messages:
    role = msg["role"]
    if role == "user":
      contents.append({"role": "user", "parts": [{"text": str(msg.get("content") or "")}]})
    elif role == "assistant":
      parts: list[dict[str, Any]] = []
      if msg.get("content"):
        parts.append({"text": str(msg["content"])})
      for tc in msg.get("tool_calls") or []:
        parts.append({
            "functionCall": {
                "name": tc["name"],
                "args": tc.get("arguments") or {},
            }
        })
      if parts:
        contents.append({"role": "model", "parts": parts})
    elif role == "tool":
      try:
        resp_obj = json.loads(msg.get("content") or "{}")
        if not isinstance(resp_obj, dict):
          resp_obj = {"result": resp_obj}
      except json.JSONDecodeError:
        resp_obj = {"result": str(msg.get("content") or "")}
      contents.append({
          "role": "user",
          "parts": [{
              "functionResponse": {
                  "name": str(msg.get("name") or "tool"),
                  "response": resp_obj,
              }
          }],
      })

  payload: dict[str, Any] = {
      "systemInstruction": {"parts": [{"text": system_prompt}]},
      "contents": contents,
      "generationConfig": {"temperature": 0.2},
  }
  if tool_schemas:
    payload["tools"] = [{
        "functionDeclarations": [
            {
                "name": t["name"],
                "description": t["description"],
                "parameters": _sanitize_gemini_schema(t["parameters"]),
            }
            for t in tool_schemas
        ]
    }]

  url = f"{base_url.rstrip('/')}/models/{model}:generateContent"
  resp = session.post(url, params={"key": api_key}, json=payload, timeout=timeout_s)
  if resp.status_code >= 400:
    raise RuntimeError(f"Gemini HTTP {resp.status_code}: {resp.text[:400]}")
  data = resp.json()
  candidates = data.get("candidates") or []
  if not candidates:
    raise RuntimeError(f"Gemini returned no candidates: {json.dumps(data)[:300]}")

  parts = ((candidates[0].get("content") or {}).get("parts")) or []
  texts: list[str] = []
  calls: list[ToolCall] = []
  for idx, p in enumerate(parts, start=1):
    if isinstance(p, dict) and p.get("text"):
      texts.append(str(p["text"]))
    elif isinstance(p, dict) and isinstance(p.get("functionCall"), dict):
      fc = p["functionCall"]
      calls.append(
          ToolCall(
              call_id=f"gemini_call_{idx}",
              name=str(fc.get("name") or ""),
              arguments=dict(fc.get("args") or {}),
          )
      )
  return ProviderResponse(
      text="\n".join(texts).strip(),
      tool_calls=calls,
      usage=data.get("usageMetadata") or {},
  )


def _call_anthropic(
    *,
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    messages: list[dict[str, Any]],
    tool_schemas: list[dict[str, Any]],
    timeout_s: float,
    session: requests.Session,
) -> ProviderResponse:
  """Calls Anthropic Claude Messages API with native `tool_use`."""
  anth_msgs: list[dict[str, Any]] = []
  for msg in messages:
    role = msg["role"]
    if role == "user":
      anth_msgs.append({"role": "user", "content": str(msg.get("content") or "")})
    elif role == "assistant":
      blocks: list[dict[str, Any]] = []
      if msg.get("content"):
        blocks.append({"type": "text", "text": str(msg["content"])})
      for tc in msg.get("tool_calls") or []:
        blocks.append({
            "type": "tool_use",
            "id": tc["call_id"],
            "name": tc["name"],
            "input": tc.get("arguments") or {},
        })
      if blocks:
        anth_msgs.append({"role": "assistant", "content": blocks})
    elif role == "tool":
      block = {
          "type": "tool_result",
          "tool_use_id": str(msg.get("call_id") or "tool_call"),
          "content": str(msg.get("content") or ""),
      }
      if anth_msgs and anth_msgs[-1]["role"] == "user" and isinstance(anth_msgs[-1]["content"], list):
        anth_msgs[-1]["content"].append(block)
      else:
        anth_msgs.append({"role": "user", "content": [block]})

  payload: dict[str, Any] = {
      "model": model,
      "max_tokens": 4096,
      "system": system_prompt,
      "messages": anth_msgs,
      "temperature": 0.2,
  }
  if tool_schemas:
    payload["tools"] = [
        {
            "name": t["name"],
            "description": t["description"],
            "input_schema": t["parameters"],
        }
        for t in tool_schemas
    ]

  resp = session.post(
      f"{base_url.rstrip('/')}/messages",
      headers={
          "x-api-key": api_key,
          "anthropic-version": "2023-06-01",
          "Content-Type": "application/json",
      },
      json=payload,
      timeout=timeout_s,
  )
  if resp.status_code >= 400:
    raise RuntimeError(f"Anthropic HTTP {resp.status_code}: {resp.text[:400]}")
  data = resp.json()
  texts: list[str] = []
  calls: list[ToolCall] = []
  for block in data.get("content") or []:
    if not isinstance(block, dict):
      continue
    if block.get("type") == "text":
      texts.append(str(block.get("text") or ""))
    elif block.get("type") == "tool_use":
      calls.append(
          ToolCall(
              call_id=str(block.get("id") or f"claude_{len(calls) + 1}"),
              name=str(block.get("name") or ""),
              arguments=dict(block.get("input") or {}),
          )
      )
  return ProviderResponse(
      text="\n".join(texts).strip(),
      tool_calls=calls,
      usage=data.get("usage") or {},
  )


def _call_openai_compat(
    *,
    spec: ProviderSpec,
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    messages: list[dict[str, Any]],
    tool_schemas: list[dict[str, Any]],
    timeout_s: float,
    session: requests.Session,
) -> ProviderResponse:
  """Calls OpenAI-compatible Chat Completions (OpenAI, DeepSeek, Perplexity, OpenRouter, Groq)."""
  use_native_tools = bool(spec.supports_native_tools and tool_schemas)
  eff_system = system_prompt
  if tool_schemas and not use_native_tools:
    tool_desc = json.dumps(
        [{"name": t["name"], "description": t["description"], "parameters": t["parameters"]} for t in tool_schemas],
        ensure_ascii=False,
    )
    eff_system += (
        "\n\nTo execute a geo-tools tool, reply with one or more fenced blocks:\n"
        "```tool_call\n{\"name\": \"<tool_name>\", \"arguments\": {...}}\n```\n"
        f"Available tools JSON: {tool_desc}"
    )

  oai_msgs: list[dict[str, Any]] = [{"role": "system", "content": eff_system}]
  for msg in messages:
    role = msg["role"]
    if role == "user":
      oai_msgs.append({"role": "user", "content": str(msg.get("content") or "")})
    elif role == "assistant":
      entry: dict[str, Any] = {"role": "assistant", "content": str(msg.get("content") or "")}
      if use_native_tools and msg.get("tool_calls"):
        entry["tool_calls"] = [
            {
                "id": tc["call_id"],
                "type": "function",
                "function": {
                    "name": tc["name"],
                    "arguments": json.dumps(tc.get("arguments") or {}, ensure_ascii=False),
                },
            }
            for tc in msg["tool_calls"]
        ]
      oai_msgs.append(entry)
    elif role == "tool":
      if use_native_tools:
        oai_msgs.append({
            "role": "tool",
            "tool_call_id": str(msg.get("call_id") or "tool_call"),
            "name": str(msg.get("name") or "tool"),
            "content": str(msg.get("content") or ""),
        })
      else:
        oai_msgs.append({
            "role": "user",
            "content": f"Tool result for `{msg.get('name')}`:\n{msg.get('content')}",
        })

  payload: dict[str, Any] = {
      "model": model,
      "messages": oai_msgs,
      "temperature": 0.2,
  }
  if use_native_tools:
    payload["tools"] = [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t["description"],
                "parameters": t["parameters"],
            },
        }
        for t in tool_schemas
    ]
    payload["tool_choice"] = "auto"

  headers: dict[str, str] = {"Content-Type": "application/json"}
  if api_key:
    headers["Authorization"] = f"Bearer {api_key}"
  if spec.provider_id == "openrouter":
    headers["HTTP-Referer"] = "https://geo-tools.local"
    headers["X-Title"] = "geo-tools Studio Assistant"

  endpoint = (
      f"{base_url.rstrip('/')}/chat/completions"
      if not base_url.rstrip("/").endswith("/chat/completions")
      else base_url.rstrip("/")
  )
  resp = session.post(endpoint, headers=headers, json=payload, timeout=timeout_s)
  if resp.status_code >= 400:
    raise RuntimeError(f"{spec.display_name} HTTP {resp.status_code}: {resp.text[:400]}")
  data = resp.json()
  choices = data.get("choices") or []
  if not choices:
    raise RuntimeError(f"{spec.display_name} returned no choices: {json.dumps(data)[:300]}")

  msg_obj = choices[0].get("message") or {}
  text = str(msg_obj.get("content") or "").strip()
  calls: list[ToolCall] = []

  for idx, tc in enumerate(msg_obj.get("tool_calls") or [], start=1):
    fn = tc.get("function") or {}
    raw_args = fn.get("arguments")
    if isinstance(raw_args, str):
      try:
        parsed_args = json.loads(raw_args) if raw_args.strip() else {}
      except json.JSONDecodeError:
        parsed_args = {}
    elif isinstance(raw_args, dict):
      parsed_args = raw_args
    else:
      parsed_args = {}
    calls.append(
        ToolCall(
            call_id=str(tc.get("id") or f"call_{idx}"),
            name=str(fn.get("name") or ""),
            arguments=parsed_args,
        )
    )

  if not calls and not use_native_tools and text:
    text, calls = _extract_json_tool_calls(text)

  return ProviderResponse(text=text, tool_calls=calls, usage=data.get("usage") or {})


def call_llm_provider(
    *,
    provider_id: str,
    api_key: str,
    model: str,
    base_url: str,
    system_prompt: str,
    messages: list[dict[str, Any]],
    tool_schemas: list[dict[str, Any]],
    timeout_s: float = 90.0,
    session: requests.Session | None = None,
) -> ProviderResponse:
  """Dispatches a chat+tools request to the configured external LLM provider."""
  pid = provider_id.strip().lower()
  if pid not in EXTERNAL_PROVIDERS:
    raise ValueError(f"Unsupported provider: {provider_id!r}")
  spec = EXTERNAL_PROVIDERS[pid]
  http = session or requests.Session()

  if spec.protocol == "gemini":
    return _call_gemini(
        base_url=base_url,
        api_key=api_key,
        model=model,
        system_prompt=system_prompt,
        messages=messages,
        tool_schemas=tool_schemas,
        timeout_s=timeout_s,
        session=http,
    )
  if spec.protocol == "anthropic":
    return _call_anthropic(
        base_url=base_url,
        api_key=api_key,
        model=model,
        system_prompt=system_prompt,
        messages=messages,
        tool_schemas=tool_schemas,
        timeout_s=timeout_s,
        session=http,
    )
  return _call_openai_compat(
      spec=spec,
      base_url=base_url,
      api_key=api_key,
      model=model,
      system_prompt=system_prompt,
      messages=messages,
      tool_schemas=tool_schemas,
      timeout_s=timeout_s,
      session=http,
  )
