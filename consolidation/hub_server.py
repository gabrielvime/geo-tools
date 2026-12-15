"""Local HTTP server for the geo-tools Dataset Consolidation Hub (pure stdlib).

Exposes REST endpoints for:
  - `GET  /`                  Interactive Consolidation Hub UI
  - `GET  /api/defaults`      Initial config, options, discovered runs/workspaces
  - `POST /api/inspect`       Fast non-destructive readiness check
  - `POST /api/config/load`   Load portable consolidation_config.yaml
  - `POST /api/config/save`   Save portable consolidation_config.yaml
  - `POST /api/run/start`     Launch dry-run audit or full consolidation in background
  - `GET  /api/run/status`    Poll live progress, stage, logs, and final audit
  - `POST /api/run/cancel`    Gracefully cancel active consolidation job
  - `GET  /api/report`        Load an existing consolidation_audit.json from disk
"""

from __future__ import annotations

import http.server
import json
import threading
import urllib.parse
from pathlib import Path
from typing import Any, Callable

from consolidation.config import (
    CONFIG_FILENAME,
    LAYOUT_PRESETS,
    VALID_ARCHIVES,
    VALID_EMPTY_POSITIVE_POLICIES,
    VALID_LAYOUTS,
    VALID_LINK_MODES,
    VALID_ML_FORMATS,
    VALID_PATH_STYLES,
    VALID_SPLIT_STRATEGIES,
    ConsolidationConfig,
    create_default_consolidation_config,
    load_consolidation_config,
    save_consolidation_config,
)
from consolidation.engine import (
    ConsolidationProgress,
    inspect_consolidation_readiness,
    run_consolidation,
)


def _discover_runs(workspace_dir: Path) -> list[str]:
  """Finds acquisition run folders containing `metadata/samples.parquet`."""
  found: list[str] = []
  runs_root = workspace_dir / "runs"
  search_roots = [runs_root, workspace_dir] if runs_root.is_dir() else [workspace_dir]
  seen: set[Path] = set()
  for root in search_roots:
    if not root.is_dir():
      continue
    for pq in sorted(root.rglob("samples.parquet")):
      if pq.parent.name != "metadata":
        continue
      run_dir = pq.parent.parent.resolve()
      if run_dir in seen or "consolidated" in run_dir.parts:
        continue
      seen.add(run_dir)
      found.append(str(run_dir))
      if len(found) >= 30:
        return found
  return found


def make_consolidation_hub_handler(
    *,
    workspace_dir: Path,
    review_workspace_dir: Path | None = None,
    review_config_path: Path | None = None,
    project_name: str = "geo-tools-dataset",
    initial_config: ConsolidationConfig | None = None,
    config_path: Path | None = None,
    get_review_workspace_cb: Callable[[], Path | None] | None = None,
    get_project_name_cb: Callable[[], str] | None = None,
) -> type[http.server.BaseHTTPRequestHandler]:
  """Creates the HTTP handler bound to `workspace_dir` with background job state."""
  from consolidation.hub_ui import render_consolidation_hub_html  # pylint: disable=import-outside-toplevel

  base_dir = workspace_dir.expanduser().resolve()
  default_cfg_path = (
      config_path.expanduser().resolve()
      if config_path is not None
      else base_dir / CONFIG_FILENAME
  )
  html_bytes = render_consolidation_hub_html().encode("utf-8")

  def _current_default_cfg() -> ConsolidationConfig:
    cur_rws = (
        get_review_workspace_cb() if get_review_workspace_cb is not None else review_workspace_dir
    )
    cur_name = get_project_name_cb() if get_project_name_cb is not None else project_name
    if initial_config is not None:
      return initial_config
    return create_default_consolidation_config(
        workspace_dir=base_dir,
        review_workspace=cur_rws,
        review_config=review_config_path,
        project_name=cur_name,
    )

  job_lock = threading.Lock()
  job_state: dict[str, Any] = {
      "thread": None,
      "progress": None,
      "error": None,
      "last_output_dir": None,
  }

  class ConsolidationHubHandler(http.server.BaseHTTPRequestHandler):
    """HTTP handler serving the Consolidation Hub UI and REST APIs."""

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
      parsed = urllib.parse.urlparse(self.path)
      route = parsed.path
      qs = urllib.parse.parse_qs(parsed.query)

      if route in ("/", "/index.html", "/consolidation_hub.html"):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html_bytes)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(html_bytes)
        return

      if route == "/api/defaults":
        self._send_json(
            200,
            {
                "ok": True,
                "workspace_dir": str(base_dir),
                "default_config_path": str(default_cfg_path),
                "discovered_runs": _discover_runs(base_dir),
                "options": {
                    "layouts": list(VALID_LAYOUTS),
                    "layout_presets": LAYOUT_PRESETS,
                    "link_modes": list(VALID_LINK_MODES),
                    "split_strategies": list(VALID_SPLIT_STRATEGIES),
                    "empty_positive_policies": list(VALID_EMPTY_POSITIVE_POLICIES),
                    "archives": list(VALID_ARCHIVES),
                    "ml_formats": list(VALID_ML_FORMATS),
                    "path_styles": list(VALID_PATH_STYLES),
                },
                "initial_config": _current_default_cfg().to_dict(base_dir=base_dir),
            },
        )
        return

      if route == "/api/run/status":
        with job_lock:
          prog: ConsolidationProgress | None = job_state.get("progress")
          err = job_state.get("error")
        if prog is None:
          self._send_json(200, {"ok": True, "status": "idle", "error": err})
          return
        self._send_json(200, {"ok": True, **prog.snapshot()})
        return

      if route == "/api/report":
        raw_dir = qs.get("output_dir", [""])[0] or str(job_state.get("last_output_dir") or "")
        if not raw_dir:
          self._send_json(400, {"ok": False, "error": "No output_dir specified."})
          return
        out_dir = Path(raw_dir).expanduser().resolve()
        audit_json = out_dir / "quality" / "consolidation_audit.json"
        if not audit_json.is_file():
          self._send_json(404, {"ok": False, "error": f"Audit report not found in {out_dir}"})
          return
        data = json.loads(audit_json.read_text(encoding="utf-8"))
        self._send_json(200, {"ok": True, "output_dir": str(out_dir), "audit": data})
        return

      self._send_json(404, {"ok": False, "error": f"Unknown route: {route}"})

    def do_POST(self) -> None:  # pylint: disable=invalid-name
      route = urllib.parse.urlparse(self.path).path
      try:
        payload = self._read_json()
      except Exception as exc:  # pylint: disable=broad-except
        self._send_json(400, {"ok": False, "error": f"Invalid JSON: {exc}"})
        return

      if route == "/api/inspect":
        try:
          cfg = ConsolidationConfig.from_dict(payload.get("config") or payload, base_dir=base_dir)
          res = inspect_consolidation_readiness(cfg)
          self._send_json(200 if res.get("ok") else 400, res)
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      if route == "/api/config/load":
        try:
          p = Path(str(payload.get("path") or default_cfg_path)).expanduser()
          resolved = p.resolve() if p.is_absolute() else (base_dir / p).resolve()
          cfg = load_consolidation_config(resolved)
          self._send_json(
              200,
              {"ok": True, "path": str(resolved), "config": cfg.to_dict(base_dir=base_dir)},
          )
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      if route == "/api/config/save":
        try:
          p = Path(str(payload.get("path") or default_cfg_path)).expanduser()
          resolved = p.resolve() if p.is_absolute() else (base_dir / p).resolve()
          cfg = ConsolidationConfig.from_dict(payload.get("config") or {}, base_dir=base_dir)
          saved = save_consolidation_config(cfg, resolved)
          self._send_json(200, {"ok": True, "path": str(saved)})
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      if route == "/api/run/start":
        with job_lock:
          cur_thread: threading.Thread | None = job_state.get("thread")
          if cur_thread is not None and cur_thread.is_alive():
            self._send_json(409, {"ok": False, "error": "A consolidation job is already running."})
            return
          try:
            cfg = ConsolidationConfig.from_dict(payload.get("config") or {}, base_dir=base_dir)
            cfg_errors = cfg.validate()
            if cfg_errors:
              self._send_json(400, {"ok": False, "error": "; ".join(cfg_errors)})
              return
          except Exception as exc:  # pylint: disable=broad-except
            self._send_json(400, {"ok": False, "error": str(exc)})
            return

          dry_run = bool(payload.get("dry_run", False))
          prog = ConsolidationProgress(dry_run=dry_run)
          job_state["progress"] = prog
          job_state["error"] = None
          job_state["last_output_dir"] = str(cfg.output_dir.expanduser().resolve())

          def _worker() -> None:
            try:
              run_consolidation(cfg, dry_run=dry_run, progress=prog)
            except Exception as exc:  # pylint: disable=broad-except
              prog.fail(str(exc))
              with job_lock:
                job_state["error"] = str(exc)

          t = threading.Thread(target=_worker, daemon=True)
          job_state["thread"] = t
          t.start()

        self._send_json(200, {"ok": True, "status": "running", "dry_run": dry_run})
        return

      if route == "/api/run/cancel":
        with job_lock:
          prog = job_state.get("progress")
          if prog is not None:
            prog.cancel()
        self._send_json(200, {"ok": True, "status": "cancelling"})
        return

      self._send_json(404, {"ok": False, "error": f"Unknown route: {route}"})

  return ConsolidationHubHandler


def serve_consolidation_hub(
    *,
    workspace_dir: Path,
    review_workspace_dir: Path | None = None,
    review_config_path: Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8764,
) -> None:
  """Starts the standalone Consolidation Hub HTTP server."""
  handler_cls = make_consolidation_hub_handler(
      workspace_dir=workspace_dir,
      review_workspace_dir=review_workspace_dir,
      review_config_path=review_config_path,
  )
  print(f"[geo-tools/consolidation] Workspace: {workspace_dir.expanduser().resolve()}")
  print(f"[geo-tools/consolidation] Open URL:  http://{host}:{port}/")
  server = http.server.ThreadingHTTPServer((host, int(port)), handler_cls)
  try:
    server.serve_forever()
  except KeyboardInterrupt:
    print("\n[geo-tools/consolidation] Stopped.")
  finally:
    server.server_close()
