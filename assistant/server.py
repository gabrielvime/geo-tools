"""Standalone HTTP server for the Docker-isolated geo-tools AI Assistant."""

from __future__ import annotations

import argparse
import http.server
import json
import os
import urllib.parse
from pathlib import Path
from typing import Any, Sequence

from assistant.agent import AssistantAgent
from assistant.providers import CredentialStore, audit_provider_auth
from assistant.tools import GeoToolsBridgeClient


def make_assistant_handler(
    *,
    agent: AssistantAgent,
    runtime_label: str = "docker",
) -> type[http.server.BaseHTTPRequestHandler]:
  """Creates the HTTP request handler for the Assistant service."""

  class AssistantHandler(http.server.BaseHTTPRequestHandler):
    """REST API for provider auth/audit and multi-step geospatial agent turns."""

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
      return

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
      body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
      self.send_response(status)
      self.send_header("Content-Type", "application/json; charset=utf-8")
      self.send_header("Content-Length", str(len(body)))
      self.send_header("Cache-Control", "no-store")
      self.end_headers()
      self.wfile.write(body)

    def _read_json(self) -> dict[str, Any]:
      length = int(self.headers.get("Content-Length", "0"))
      raw = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
      parsed = json.loads(raw)
      if not isinstance(parsed, dict):
        raise ValueError("Request body must be a JSON object.")
      return parsed

    def do_GET(self) -> None:  # pylint: disable=invalid-name
      route = urllib.parse.urlparse(self.path).path
      if route == "/health":
        self._send_json(
            200,
            {
                "ok": True,
                "service": "geo-tools-assistant",
                "runtime": runtime_label,
                "geotools_url": agent.bridge.geotools_url,
            },
        )
        return
      if route == "/api/assistant/providers":
        data = agent.store.list_public_providers()
        self._send_json(200, {"ok": True, "runtime": runtime_label, **data})
        return
      self._send_json(404, {"ok": False, "error": f"Unknown route: {route}"})

    def do_POST(self) -> None:  # pylint: disable=invalid-name
      route = urllib.parse.urlparse(self.path).path
      try:
        payload = self._read_json()
      except Exception as exc:  # pylint: disable=broad-except
        self._send_json(400, {"ok": False, "error": f"Invalid JSON: {exc}"})
        return

      if route == "/api/assistant/auth/save":
        try:
          pid = str(payload.get("provider_id") or "").strip().lower()
          state = agent.store.save_provider_credentials(
              pid,
              api_key=payload.get("api_key"),
              clear_key=bool(payload.get("clear_key", False)),
              model=payload.get("model"),
              base_url=payload.get("base_url"),
              set_active=bool(payload.get("set_active", True)),
          )
          self._send_json(200, {"ok": True, "runtime": runtime_label, "provider": state})
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      if route == "/api/assistant/auth/audit":
        pid = str(payload.get("provider_id") or agent.store.get_active_provider()).strip().lower()
        res = audit_provider_auth(
            pid,
            store=agent.store,
            api_key_override=payload.get("api_key") or None,
            model_override=payload.get("model") or None,
            base_url_override=payload.get("base_url") or None,
        )
        res["runtime"] = runtime_label
        self._send_json(200, res)
        return

      if route == "/api/assistant/chat":
        res = agent.run_turn(
            message=str(payload.get("message") or ""),
            provider_id=payload.get("provider_id") or payload.get("backend") or None,
            model_override=payload.get("model") or None,
            session_id=str(payload.get("session_id") or "default"),
            project_name=str(payload.get("project_name") or "Untitled Project"),
            active_module=str(payload.get("active_module") or "inventory"),
            active_tab=str(payload.get("active_tab") or ""),
        )
        res["runtime"] = runtime_label
        self._send_json(200 if res.get("ok") else 400, res)
        return

      if route == "/api/assistant/reset":
        sid = str(payload.get("session_id") or "default")
        agent.reset_session(sid)
        self._send_json(200, {"ok": True, "session_id": sid, "runtime": runtime_label})
        return

      self._send_json(404, {"ok": False, "error": f"Unknown route: {route}"})

  return AssistantHandler


def main(argv: Sequence[str] | None = None) -> int:
  parser = argparse.ArgumentParser(description="geo-tools AI Assistant sidecar HTTP server.")
  parser.add_argument("--host", type=str, default=os.environ.get("ASSISTANT_HOST", "127.0.0.1"))
  parser.add_argument("--port", type=int, default=int(os.environ.get("ASSISTANT_PORT", "8769")))
  parser.add_argument(
      "--geotools-url",
      type=str,
      default=os.environ.get("GEOTOOLS_STUDIO_URL", "http://127.0.0.1:8760"),
  )
  parser.add_argument(
      "--credentials-path",
      type=Path,
      default=None,
  )
  parser.add_argument(
      "--runtime-label",
      type=str,
      default=os.environ.get("ASSISTANT_RUNTIME_LABEL", "docker"),
  )
  args = parser.parse_args(argv)

  store = CredentialStore(args.credentials_path)
  bridge = GeoToolsBridgeClient(geotools_url=args.geotools_url)
  agent = AssistantAgent(store=store, bridge=bridge)
  handler = make_assistant_handler(agent=agent, runtime_label=args.runtime_label)

  print(f"[geo-tools/assistant] Runtime:      {args.runtime_label}")
  print(f"[geo-tools/assistant] Listening:    http://{args.host}:{args.port}")
  print(f"[geo-tools/assistant] Host bridge:  {args.geotools_url}")
  print(f"[geo-tools/assistant] Credentials:  {store.path}")
  server = http.server.ThreadingHTTPServer((args.host, int(args.port)), handler)
  try:
    server.serve_forever()
  except KeyboardInterrupt:
    print("\n[geo-tools/assistant] Stopped.")
  finally:
    server.server_close()
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
