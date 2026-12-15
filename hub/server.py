"""Unified single-port HTTP server integrating all geo-tools modules.

Mounts every module cleanly under one local server (default `127.0.0.1:8760`):
  - `/`                         Unified geo-tools Studio Shell UI
  - `/api/studio/*`             Project state, Review workspace switching, Assistant stub
  - `/modules/inventory/*`      Inventory Builder + MapBiomas Connectors + Stats
  - `/modules/acquisition/*`    STAC + XYZ Acquisition + Live Downloads + Previews
  - `/modules/review/*`         Unmodified Review Hub (`review_app.html` + PNGs)
  - `/modules/consolidation/*`  Dataset Consolidation Hub (packaging, audits, ML export)
  - `/save-review`, `/open-qgis`, `/copy-pair-mask`, `/api/config`
                                Direct Review API routes (zero edits to `review/ui.py`)
"""

from __future__ import annotations

import http.server
import json
import threading
import urllib.parse
from pathlib import Path
from typing import Any

import requests

from acquisition.hub_server import make_acquisition_hub_handler
from acquisition.unified_config import load_unified_config
from consolidation.config import load_consolidation_config
from consolidation.hub_server import make_consolidation_hub_handler
from assistant.agent import AssistantAgent
from assistant.providers import CredentialStore, audit_provider_auth
from assistant.tools import GeoToolsBridgeClient
from hub.config import (
    StudioConfig,
    discover_review_workspaces,
    load_studio_state,
    save_studio_state,
)
from hub.tool_bridge import StudioToolExecutor
from hub.ui import render_unified_hub_html
from inventory.hub_server import make_inventory_hub_handler
from inventory.schema import load_modular_config
from review.server import load_config_for_workspace, make_review_handler

REVIEW_ROOT_ROUTES = frozenset({
    "/save-review",
    "/open-qgis",
    "/copy-pair-mask",
    "/api/config",
    "/api/review-state",
    "/api/review-sample",
})


def _delegate_request(
    sub_handler_cls: type[http.server.BaseHTTPRequestHandler],
    orig: http.server.BaseHTTPRequestHandler,
    *,
    rewritten_path: str,
    method: str,
    directory: str | None = None,
) -> None:
  """Delegates an active HTTP request to an existing module handler class."""
  proxy = object.__new__(sub_handler_cls)
  for attr in (
      "request",
      "client_address",
      "server",
      "connection",
      "rfile",
      "wfile",
      "raw_requestline",
      "requestline",
      "command",
      "request_version",
      "headers",
      "close_connection",
  ):
    if hasattr(orig, attr):
      setattr(proxy, attr, getattr(orig, attr))
  proxy.path = rewritten_path
  if directory is not None:
    proxy.directory = directory
  if method == "GET":
    proxy.do_GET()
  elif method == "POST":
    proxy.do_POST()
  else:
    orig.send_error(405)


def make_unified_hub_handler(
    cfg: StudioConfig,
) -> type[http.server.BaseHTTPRequestHandler]:
  """Creates the unified HTTP handler mounting Inventory, Acquisition, and Review."""
  ws_dir = cfg.workspace_dir.expanduser().resolve()
  persisted = load_studio_state(ws_dir)
  if cfg.project_name == "Untitled Project" and persisted.get("project_name"):
    cfg.project_name = str(persisted["project_name"])
  if cfg.review_workspace_dir is None and persisted.get("review_workspace_dir"):
    cand = Path(str(persisted["review_workspace_dir"])).expanduser()
    if cand.is_dir() and (cand / "review_app.html").is_file():
      cfg.review_workspace_dir = cand.resolve()

  if cfg.review_workspace_dir is None:
    discovered = discover_review_workspaces(ws_dir)
    if discovered:
      cfg.review_workspace_dir = Path(discovered[0])

  inv_cfg = (
      load_modular_config(cfg.inventory_config_path)
      if (cfg.inventory_config_path and cfg.inventory_config_path.is_file())
      else None
  )
  acq_cfg = (
      load_unified_config(cfg.acquisition_config_path)
      if (cfg.acquisition_config_path and cfg.acquisition_config_path.is_file())
      else None
  )

  inv_handler_cls = make_inventory_hub_handler(
      workspace_dir=ws_dir,
      initial_config=inv_cfg,
      config_path=cfg.inventory_config_path,
      inventory_main_path=cfg.inventory_main_path,
  )
  acq_handler_cls = make_acquisition_hub_handler(
      workspace_dir=ws_dir,
      initial_config=acq_cfg,
      config_path=cfg.acquisition_config_path,
  )

  state_lock = threading.Lock()
  review_state: dict[str, Any] = {
      "workspace_dir": cfg.review_workspace_dir,
      "handler_cls": None,
  }

  def _refresh_review_handler() -> None:
    rws: Path | None = review_state["workspace_dir"]
    if rws is not None and rws.is_dir():
      rev_cfg = load_config_for_workspace(
          config_path=cfg.review_config_path if (cfg.review_config_path and cfg.review_config_path.is_file()) else None,
          workspace_dir=rws,
          aux_dir_override=cfg.aux_dir,
      )
      if cfg.qgis_bin and not rev_cfg.qgis.qgis_bin:
        rev_cfg.qgis.qgis_bin = cfg.qgis_bin
      review_state["handler_cls"] = make_review_handler(rev_cfg)
    else:
      review_state["handler_cls"] = None

  _refresh_review_handler()

  def _switch_review_ws(new_ws: Path) -> None:
    with state_lock:
      cfg.review_workspace_dir = new_ws
      review_state["workspace_dir"] = new_ws
      _refresh_review_handler()
      save_studio_state(ws_dir, cfg.to_state_dict())

  def _get_review_ws() -> Path | None:
    with state_lock:
      return review_state["workspace_dir"]

  cons_cfg = (
      load_consolidation_config(cfg.consolidation_config_path)
      if (cfg.consolidation_config_path and cfg.consolidation_config_path.is_file())
      else None
  )
  cons_handler_cls = make_consolidation_hub_handler(
      workspace_dir=ws_dir,
      review_workspace_dir=cfg.review_workspace_dir,
      review_config_path=cfg.review_config_path,
      project_name=cfg.project_name,
      initial_config=cons_cfg,
      config_path=cfg.consolidation_config_path,
      get_review_workspace_cb=_get_review_ws,
      get_project_name_cb=lambda: cfg.project_name,
  )

  tool_executor = StudioToolExecutor(
      studio_cfg=cfg,
      set_review_workspace_cb=_switch_review_ws,
      get_review_workspace_cb=_get_review_ws,
  )
  # Fallback in-process agent when the Docker sidecar is not running.
  local_cred_store = CredentialStore()
  local_agent = AssistantAgent(
      store=local_cred_store,
      bridge=GeoToolsBridgeClient(local_executor=tool_executor.execute),
  )
  assistant_base = (cfg.assistant_endpoint or "http://127.0.0.1:8769").rstrip("/")

  def _try_proxy_assistant(
      method: str,
      path: str,
      payload: dict[str, Any] | None = None,
      *,
      timeout_s: float = 180.0,
  ) -> tuple[int, dict[str, Any]] | None:
    """Proxies to the Docker Assistant container when reachable; returns None if offline."""
    if not assistant_base:
      return None
    url = f"{assistant_base}{path}"
    try:
      if method == "GET":
        resp = requests.get(url, timeout=min(timeout_s, 3.0))
      else:
        resp = requests.post(url, json=payload or {}, timeout=timeout_s)
      data = resp.json()
      if isinstance(data, dict):
        return int(resp.status_code), data
    except requests.RequestException:
      return None
    except ValueError:
      return None
    return None

  shell_html_bytes = render_unified_hub_html().encode("utf-8")

  class UnifiedHubHandler(http.server.BaseHTTPRequestHandler):
    """Single-port router serving the Studio shell and all embedded module hubs."""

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

    def _route_module(self, method: str) -> bool:
      parsed = urllib.parse.urlparse(self.path)
      route = parsed.path
      query = f"?{parsed.query}" if parsed.query else ""

      if route.startswith("/modules/inventory"):
        sub = route[len("/modules/inventory") :] or "/"
        _delegate_request(inv_handler_cls, self, rewritten_path=sub + query, method=method)
        return True

      if route.startswith("/modules/acquisition"):
        sub = route[len("/modules/acquisition") :] or "/"
        _delegate_request(acq_handler_cls, self, rewritten_path=sub + query, method=method)
        return True

      if route.startswith("/modules/consolidation"):
        sub = route[len("/modules/consolidation") :] or "/"
        _delegate_request(cons_handler_cls, self, rewritten_path=sub + query, method=method)
        return True

      if route.startswith("/modules/review") or route in REVIEW_ROOT_ROUTES:
        with state_lock:
          r_cls = review_state["handler_cls"]
          r_dir = review_state["workspace_dir"]
        if r_cls is None or r_dir is None:
          if route in REVIEW_ROOT_ROUTES:
            self._send_json(
                404,
                {"ok": False, "error": "No review_workspace configured. Select one in the Review panel."},
            )
          else:
            msg = (
                "<!DOCTYPE html><html><body style='background:#0b1120;color:#94a3b8;"
                "font-family:sans-serif;padding:40px;text-align:center;'>"
                "<h3>No Review Workspace Loaded</h3>"
                "<p>Select an existing <code>review_workspace/</code> folder above or run an acquisition first.</p>"
                "</body></html>"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(msg)))
            self.end_headers()
            self.wfile.write(msg)
          return True

        sub = route[len("/modules/review") :] if route.startswith("/modules/review") else route
        if sub in ("", "/"):
          sub = "/review_app.html"
        _delegate_request(
            r_cls,
            self,
            rewritten_path=sub + query,
            method=method,
            directory=str(r_dir),
        )
        return True

      return False

    def do_GET(self) -> None:  # pylint: disable=invalid-name
      if self._route_module("GET"):
        return

      route = urllib.parse.urlparse(self.path).path
      if route in ("/", "/index.html", "/studio.html"):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(shell_html_bytes)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(shell_html_bytes)
        return

      if route == "/api/studio/state":
        with state_lock:
          cur_review = review_state["workspace_dir"]
        discovered = discover_review_workspaces(ws_dir)
        self._send_json(
            200,
            {
                "ok": True,
                "project_name": cfg.project_name,
                "workspace_dir": str(ws_dir),
                "review_workspace_dir": str(cur_review) if cur_review else "",
                "discovered_review_workspaces": discovered,
            },
        )
        return

      if route == "/api/assistant/providers":
        proxied = _try_proxy_assistant("GET", "/api/assistant/providers", timeout_s=3.0)
        if proxied is not None:
          self._send_json(proxied[0], proxied[1])
          return
        data = local_cred_store.list_public_providers()
        self._send_json(200, {"ok": True, "runtime": "local_fallback", **data})
        return

      if route == "/api/assistant/health":
        proxied = _try_proxy_assistant("GET", "/health", timeout_s=2.0)
        if proxied is not None:
          self._send_json(proxied[0], proxied[1])
          return
        self._send_json(
            200,
            {
                "ok": True,
                "service": "geo-tools-assistant",
                "runtime": "local_fallback",
                "docker_endpoint": assistant_base,
            },
        )
        return

      self._send_json(404, {"ok": False, "error": f"Unknown studio route: {route}"})

    def do_POST(self) -> None:  # pylint: disable=invalid-name
      if self._route_module("POST"):
        return

      route = urllib.parse.urlparse(self.path).path
      try:
        payload = self._read_json()
      except Exception as exc:  # pylint: disable=broad-except
        self._send_json(400, {"ok": False, "error": f"Invalid JSON: {exc}"})
        return

      if route == "/api/studio/state":
        with state_lock:
          if "project_name" in payload:
            name = str(payload.get("project_name") or "").strip()
            cfg.project_name = name or "Untitled Project"
          if "review_workspace_dir" in payload:
            raw_rws = str(payload.get("review_workspace_dir") or "").strip()
            if raw_rws:
              cand = Path(raw_rws).expanduser()
              resolved = cand.resolve() if cand.is_absolute() else (ws_dir / cand).resolve()
              if not resolved.is_dir() or not (resolved / "review_app.html").is_file():
                self._send_json(
                    400,
                    {"ok": False, "error": f"review_app.html not found in: {resolved}"},
                )
                return
              cfg.review_workspace_dir = resolved
              review_state["workspace_dir"] = resolved
            else:
              cfg.review_workspace_dir = None
              review_state["workspace_dir"] = None
            _refresh_review_handler()
          save_studio_state(ws_dir, cfg.to_state_dict())
          cur_review = review_state["workspace_dir"]

        self._send_json(
            200,
            {
                "ok": True,
                "project_name": cfg.project_name,
                "review_workspace_dir": str(cur_review) if cur_review else "",
                "discovered_review_workspaces": discover_review_workspaces(ws_dir),
            },
        )
        return

      if route == "/api/studio/tools/execute":
        tool_name = str(payload.get("tool") or "").strip()
        args = payload.get("arguments") if isinstance(payload.get("arguments"), dict) else {}
        res = tool_executor.execute(tool_name, args)
        self._send_json(200 if res.get("ok") else 400, res)
        return

      if route == "/api/assistant/auth/save":
        proxied = _try_proxy_assistant("POST", "/api/assistant/auth/save", payload, timeout_s=10.0)
        if proxied is not None:
          self._send_json(proxied[0], proxied[1])
          return
        try:
          pid = str(payload.get("provider_id") or "").strip().lower()
          state = local_cred_store.save_provider_credentials(
              pid,
              api_key=payload.get("api_key"),
              clear_key=bool(payload.get("clear_key", False)),
              model=payload.get("model"),
              base_url=payload.get("base_url"),
              set_active=bool(payload.get("set_active", True)),
          )
          self._send_json(200, {"ok": True, "runtime": "local_fallback", "provider": state})
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      if route == "/api/assistant/auth/audit":
        proxied = _try_proxy_assistant("POST", "/api/assistant/auth/audit", payload, timeout_s=20.0)
        if proxied is not None:
          self._send_json(proxied[0], proxied[1])
          return
        pid = str(payload.get("provider_id") or local_cred_store.get_active_provider()).strip().lower()
        res = audit_provider_auth(
            pid,
            store=local_cred_store,
            api_key_override=payload.get("api_key") or None,
            model_override=payload.get("model") or None,
            base_url_override=payload.get("base_url") or None,
        )
        res["runtime"] = "local_fallback"
        self._send_json(200, res)
        return

      if route == "/api/assistant/reset":
        proxied = _try_proxy_assistant("POST", "/api/assistant/reset", payload, timeout_s=5.0)
        if proxied is not None:
          self._send_json(proxied[0], proxied[1])
          return
        sid = str(payload.get("session_id") or "default")
        local_agent.reset_session(sid)
        self._send_json(200, {"ok": True, "session_id": sid, "runtime": "local_fallback"})
        return

      if route in ("/api/assistant/chat", "/api/studio/assistant"):
        chat_body = {
            "message": str(payload.get("message") or ""),
            "provider_id": payload.get("provider_id") or payload.get("backend") or None,
            "model": payload.get("model") or None,
            "session_id": str(payload.get("session_id") or "default"),
            "project_name": cfg.project_name,
            "active_module": str(payload.get("active_module") or "inventory"),
            "active_tab": str(payload.get("active_tab") or ""),
        }
        proxied = _try_proxy_assistant("POST", "/api/assistant/chat", chat_body, timeout_s=300.0)
        if proxied is not None:
          self._send_json(proxied[0], proxied[1])
          return
        res = local_agent.run_turn(
            message=chat_body["message"],
            provider_id=chat_body["provider_id"],
            model_override=chat_body["model"],
            session_id=chat_body["session_id"],
            project_name=chat_body["project_name"],
            active_module=chat_body["active_module"],
            active_tab=chat_body["active_tab"],
        )
        res["runtime"] = "local_fallback"
        self._send_json(200 if res.get("ok") else 400, res)
        return

      self._send_json(404, {"ok": False, "error": f"Unknown studio route: {route}"})

  return UnifiedHubHandler


def serve_unified_hub(cfg: StudioConfig) -> None:
  """Starts the blocking local HTTP server for the unified geo-tools Studio Hub."""
  handler_cls = make_unified_hub_handler(cfg)
  print(f"[geo-tools/studio] Project:   {cfg.project_name}")
  print(f"[geo-tools/studio] Workspace: {cfg.workspace_dir.expanduser().resolve()}")
  print(f"[geo-tools/studio] Open URL:  http://{cfg.host}:{cfg.port}/")
  print("Press Ctrl+C to stop.")
  server = http.server.ThreadingHTTPServer((cfg.host, int(cfg.port)), handler_cls)
  try:
    server.serve_forever()
  except KeyboardInterrupt:
    print("\n[geo-tools/studio] Stopped.")
  finally:
    server.server_close()
