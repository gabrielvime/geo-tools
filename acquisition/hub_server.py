"""Local HTTP server for the geo-tools Acquisition Hub (pure stdlib).

Serves the interactive Acquisition Hub UI and exposes REST endpoints for:
  - `GET  /api/presets`           STAC + XYZ presets and initial config.
  - `GET  /api/browse`            Browse workspace files for manifests/configs.
  - `POST /api/inspect-inventory` Inspect inventory splits, classes, and sensors.
  - `POST /api/config/load|save`  Load/save portable acquisition_config.yaml.
  - `POST /api/plan`              Dry-run pilot or full acquisition plan.
  - `POST /api/run/start`         Launch concurrent acquisition in background.
  - `GET  /api/run/status`        Poll live progress, throughput, logs, previews.
  - `POST /api/run/cancel`        Gracefully cancel active run.
  - `GET  /api/run/report`        Load report JSON & samples for any run dir.
  - `GET  /files`                 Serve preview PNGs & report artifacts safely.
"""

from __future__ import annotations

import http.server
import json
import mimetypes
import threading
import urllib.parse
from pathlib import Path
from typing import Any

import pandas as pd

from acquisition.presets import list_acquisition_presets
from acquisition.unified_config import (
    VALID_DTYPES,
    VALID_NORMALIZATIONS,
    VALID_RESAMPLINGS,
    UnifiedAcquisitionConfig,
    create_default_unified_config,
    load_unified_config,
    save_unified_config,
)
from acquisition.unified_engine import (
    AcquisitionProgress,
    inspect_inventory_manifest,
    plan_unified_acquisition,
    run_unified_acquisition,
)

BROWSE_EXTS = frozenset({
    ".parquet", ".csv", ".gpkg", ".shp", ".zip", ".geojson", ".json", ".yaml", ".yml",
})


def _list_workspace_dir(directory: Path) -> dict[str, Any]:
  target = directory.expanduser().resolve()
  if not target.is_dir():
    raise FileNotFoundError(f"Directory not found: {target}")
  dirs = []
  files = []
  for entry in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
    if entry.name.startswith("."):
      continue
    if entry.is_dir():
      dirs.append({"name": entry.name, "path": str(entry)})
    elif entry.is_file() and entry.suffix.lower() in BROWSE_EXTS:
      files.append({
          "name": entry.name,
          "path": str(entry),
          "ext": entry.suffix.lower(),
          "size_kb": round(entry.stat().st_size / 1024.0, 1),
      })
  return {
      "directory": str(target),
      "parent": str(target.parent) if target.parent != target else None,
      "directories": dirs,
      "files": files,
  }


def make_acquisition_hub_handler(
    *,
    workspace_dir: Path,
    initial_config: UnifiedAcquisitionConfig | None = None,
    config_path: Path | None = None,
) -> type[http.server.BaseHTTPRequestHandler]:
  """Creates an HTTP handler bound to `workspace_dir` with background job state."""
  from acquisition.hub_ui import render_acquisition_hub_html  # pylint: disable=import-outside-toplevel

  base_dir = workspace_dir.expanduser().resolve()
  active_cfg = initial_config or create_default_unified_config(
      output_dir=base_dir / "acquisition_runs",
      base_dir=base_dir,
  )
  default_cfg_path = (
      config_path.expanduser().resolve()
      if config_path is not None
      else base_dir / "acquisition_config.yaml"
  )
  html_bytes = render_acquisition_hub_html().encode("utf-8")

  job_lock = threading.Lock()
  job_state: dict[str, Any] = {
      "thread": None,
      "progress": None,
      "error": None,
      "last_run_dir": None,
  }

  class AcquisitionHubHandler(http.server.BaseHTTPRequestHandler):
    """HTTP handler serving the Acquisition Hub UI and REST APIs."""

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

      if route in ("/", "/index.html", "/acquisition_hub.html"):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html_bytes)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(html_bytes)
        return

      if route == "/api/presets":
        self._send_json(
            200,
            {
                "ok": True,
                "workspace_dir": str(base_dir),
                "default_config_path": str(default_cfg_path),
                "presets": [p.to_dict() for p in list_acquisition_presets()],
                "dtypes": list(VALID_DTYPES),
                "normalizations": list(VALID_NORMALIZATIONS),
                "resamplings": list(VALID_RESAMPLINGS),
                "initial_config": active_cfg.to_dict(base_dir=base_dir),
            },
        )
        return

      if route == "/api/browse":
        req_dir = qs.get("dir", [str(base_dir)])[0] or str(base_dir)
        try:
          self._send_json(200, {"ok": True, **_list_workspace_dir(Path(req_dir))})
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      if route == "/api/run/status":
        with job_lock:
          prog: AcquisitionProgress | None = job_state.get("progress")
          err = job_state.get("error")
        if prog is None:
          self._send_json(200, {"ok": True, "status": "idle", "error": err})
          return
        snap = prog.snapshot()
        self._send_json(200, {"ok": True, **snap})
        return

      if route == "/api/run/report":
        raw_rd = qs.get("run_dir", [""])[0] or str(job_state.get("last_run_dir") or "")
        if not raw_rd:
          self._send_json(400, {"ok": False, "error": "No run_dir specified."})
          return
        rd = Path(raw_rd).expanduser().resolve()
        rep_json = rd / "report" / "acquisition_report.json"
        if not rep_json.is_file():
          self._send_json(404, {"ok": False, "error": f"Report not found in {rd}"})
          return
        report_data = json.loads(rep_json.read_text(encoding="utf-8"))
        samples_csv = rd / "metadata" / "samples.csv"
        samples_list: list[dict[str, Any]] = []
        if samples_csv.is_file():
          df = pd.read_csv(samples_csv)
          df = df.astype(object).where(pd.notna(df), "")
          samples_list = df.head(200).to_dict("records")
        rev_ws = rd / "review_workspace"
        self._send_json(
            200,
            {
                "ok": True,
                "run_dir": str(rd),
                "report": report_data,
                "samples": samples_list,
                "review_workspace_dir": str(rev_ws) if rev_ws.is_dir() else None,
            },
        )
        return

      if route == "/files":
        raw_rd = qs.get("run_dir", [""])[0]
        rel = qs.get("rel", [""])[0]
        if not raw_rd or not rel:
          self.send_error(400)
          return
        rd = Path(raw_rd).expanduser().resolve()
        target = (rd / rel).resolve()
        if not target.is_relative_to(rd) or not target.is_file():
          self.send_error(404)
          return
        ctype, _ = mimetypes.guess_type(str(target))
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)
        return

      self._send_json(404, {"ok": False, "error": f"Unknown endpoint: {route}"})

    def do_POST(self) -> None:  # pylint: disable=invalid-name
      route = urllib.parse.urlparse(self.path).path
      try:
        payload = self._read_json()
      except Exception as exc:  # pylint: disable=broad-except
        self._send_json(400, {"ok": False, "error": f"Invalid JSON: {exc}"})
        return

      if route == "/api/inspect-inventory":
        raw_p = str(payload.get("path") or "").strip()
        if not raw_p:
          self._send_json(400, {"ok": False, "error": "Field 'path' is required."})
          return
        cand = Path(raw_p).expanduser()
        target = cand.resolve() if cand.is_absolute() else (base_dir / cand).resolve()
        try:
          info = inspect_inventory_manifest(target, layer=payload.get("layer") or None)
          self._send_json(200, {"ok": True, "inventory": info})
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      if route == "/api/config/load":
        raw_p = str(payload.get("path") or "").strip()
        cand = Path(raw_p).expanduser()
        target = cand.resolve() if cand.is_absolute() else (base_dir / cand).resolve()
        try:
          loaded = load_unified_config(target)
          self._send_json(
              200,
              {"ok": True, "path": str(target), "config": loaded.to_dict(base_dir=base_dir)},
          )
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      if route == "/api/config/save":
        raw_cfg = payload.get("config")
        raw_p = str(payload.get("path") or default_cfg_path).strip()
        if not isinstance(raw_cfg, dict):
          self._send_json(400, {"ok": False, "error": "Field 'config' must be an object."})
          return
        cand = Path(raw_p).expanduser()
        target = cand.resolve() if cand.is_absolute() else (base_dir / cand).resolve()
        try:
          cfg = UnifiedAcquisitionConfig.from_dict(raw_cfg, base_dir)
          saved = save_unified_config(cfg, target)
          self._send_json(200, {"ok": True, "saved_path": str(saved)})
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      if route == "/api/plan":
        raw_cfg = payload.get("config")
        pilot_ovr = payload.get("pilot")
        if not isinstance(raw_cfg, dict):
          self._send_json(400, {"ok": False, "error": "Field 'config' must be an object."})
          return
        try:
          cfg = UnifiedAcquisitionConfig.from_dict(raw_cfg, base_dir)
          planned_df, _, crs = plan_unified_acquisition(cfg, pilot_override=pilot_ovr)
          def _vc(col: str) -> dict[str, int]:
            if col not in planned_df.columns:
              return {}
            return {
                str(k): int(v)
                for k, v in planned_df[col].fillna("none").astype(str).value_counts().sort_index().items()
            }
          sample_cols = [
              c for c in ("sample_id", "aoi_id", "provider_name", "protocol", "sensor_id", "split", "class_label", "pair_id")
              if c in planned_df.columns
          ]
          self._send_json(
              200,
              {
                  "ok": True,
                  "crs": crs,
                  "total_images": int(len(planned_df)),
                  "unique_aois": int(planned_df["aoi_id"].nunique()),
                  "by_provider": _vc("provider_name"),
                  "by_split": _vc("split"),
                  "by_class": _vc("class_label"),
                  "sample_rows": planned_df[sample_cols].fillna("").head(30).to_dict("records"),
              },
          )
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      if route == "/api/run/start":
        raw_cfg = payload.get("config")
        pilot_ovr = payload.get("pilot")
        run_id = str(payload.get("run_id") or "").strip() or None
        if not isinstance(raw_cfg, dict):
          self._send_json(400, {"ok": False, "error": "Field 'config' must be an object."})
          return
        with job_lock:
          t_cur = job_state.get("thread")
          if t_cur is not None and t_cur.is_alive():
            self._send_json(409, {"ok": False, "error": "An acquisition job is already running."})
            return
          try:
            cfg = UnifiedAcquisitionConfig.from_dict(raw_cfg, base_dir)
            cfg.validate()
          except Exception as exc:  # pylint: disable=broad-except
            self._send_json(400, {"ok": False, "error": str(exc)})
            return

          holder: list[AcquisitionProgress] = []
          job_state["progress"] = None
          job_state["error"] = None

          def _runner() -> None:
            try:
              summary = run_unified_acquisition(
                  cfg,
                  run_id=run_id,
                  pilot_override=pilot_ovr,
                  progress_holder=holder,
              )
              with job_lock:
                if holder:
                  job_state["progress"] = holder[0]
                job_state["last_run_dir"] = str(summary.run_dir)
            except Exception as exc:  # pylint: disable=broad-except
              with job_lock:
                job_state["error"] = str(exc)
                if holder:
                  holder[0].mark_finished("failed", error=str(exc))
                  job_state["progress"] = holder[0]

          worker = threading.Thread(target=_runner, daemon=True)
          job_state["thread"] = worker
          worker.start()

          # Wait briefly so progress object attaches immediately when planning is fast.
          for _ in range(25):
            if holder:
              job_state["progress"] = holder[0]
              break
            if not worker.is_alive():
              break
            threading.Event().wait(0.02)

        self._send_json(200, {"ok": True, "started": True})
        return

      if route == "/api/run/cancel":
        with job_lock:
          prog = job_state.get("progress")
          if prog is not None:
            prog.cancel_event.set()
            prog.log("Cancellation requested by user.", level="WARNING", stage="cancel")
        self._send_json(200, {"ok": True, "cancelling": True})
        return

      self._send_json(404, {"ok": False, "error": f"Unknown endpoint: {route}"})

  return AcquisitionHubHandler


def serve_acquisition_hub(
    *,
    workspace_dir: Path | None = None,
    config_path: Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8767,
) -> None:
  """Starts the blocking local HTTP server for the Acquisition Hub."""
  loaded: UnifiedAcquisitionConfig | None = None
  if config_path is not None and config_path.expanduser().is_file():
    loaded = load_unified_config(config_path)
    base_dir = (workspace_dir or config_path.expanduser().resolve().parent).resolve()
  else:
    base_dir = (workspace_dir or Path.cwd()).expanduser().resolve()

  handler_cls = make_acquisition_hub_handler(
      workspace_dir=base_dir,
      initial_config=loaded,
      config_path=config_path,
  )
  print(f"[geo-tools/acquisition-hub] Workspace: {base_dir}")
  print(f"[geo-tools/acquisition-hub] Open URL:  http://{host}:{port}/")
  print("Press Ctrl+C to stop.")
  server = http.server.ThreadingHTTPServer((host, int(port)), handler_cls)
  try:
    server.serve_forever()
  except KeyboardInterrupt:
    print("\n[geo-tools/acquisition-hub] Stopped.")
  finally:
    server.server_close()
