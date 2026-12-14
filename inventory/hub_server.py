"""Local HTTP server for the geo-tools Inventory Hub (pure stdlib).

Serves the interactive Inventory Hub web UI and exposes REST endpoints to:
  - `GET  /api/presets`      Projection, sensor, autofill, and filter presets.
  - `GET  /api/browse`       Browse local directories for vector/raster sources.
  - `POST /api/inspect`      Inspect file CRS, geometry types, columns, and samples.
  - `POST /api/config/load`  Load a portable YAML/JSON modular config.
  - `POST /api/config/save`  Save current configuration to YAML.
  - `POST /api/preview`      Run an in-memory preview (counts, schema, map points).
  - `POST /api/build`        Execute the modular inventory build to disk.
"""

from __future__ import annotations

import http.server
import json
import urllib.parse
from pathlib import Path
from typing import Any

from inventory.builder import build_modular_inventory, preview_modular_inventory
from inventory.hub_ui import render_inventory_hub_html
from inventory.inspect import inspect_source_file, list_directory_sources
from inventory.schema import (
    AUTOFILL_GENERATORS,
    PROJECTION_PRESETS,
    SENSOR_PRESETS,
    VALID_FILTER_OPS,
    ModularInventoryConfig,
    create_default_modular_config,
    load_modular_config,
    save_modular_config,
)


def make_inventory_hub_handler(
    *,
    workspace_dir: Path,
    initial_config: ModularInventoryConfig | None = None,
    config_path: Path | None = None,
) -> type[http.server.BaseHTTPRequestHandler]:
  """Creates an HTTP request handler class bound to `workspace_dir`."""
  base_dir = workspace_dir.expanduser().resolve()
  active_cfg = initial_config or create_default_modular_config(
      output_dir=base_dir / "inventory_output",
      base_dir=base_dir,
  )
  default_cfg_path = (
      config_path.expanduser().resolve()
      if config_path is not None
      else base_dir / "inventory_config.yaml"
  )
  html_bytes = render_inventory_hub_html().encode("utf-8")

  class InventoryHubHandler(http.server.BaseHTTPRequestHandler):
    """HTTP handler serving the Inventory Hub UI and JSON APIs."""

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

    def _read_json_body(self) -> dict[str, Any]:
      length = int(self.headers.get("Content-Length", "0"))
      raw = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
      parsed = json.loads(raw)
      if not isinstance(parsed, dict):
        raise ValueError("Request body must be a JSON object.")
      return parsed

    def do_GET(self) -> None:  # pylint: disable=invalid-name
      parsed = urllib.parse.urlparse(self.path)
      route = parsed.path

      if route in ("/", "/index.html", "/inventory_hub.html"):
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
                "projections": list(PROJECTION_PRESETS),
                "sensors": list(SENSOR_PRESETS.values()),
                "autofill_generators": list(AUTOFILL_GENERATORS),
                "filter_ops": list(VALID_FILTER_OPS),
                "initial_config": active_cfg.to_dict(base_dir=base_dir),
            },
        )
        return

      if route == "/api/browse":
        qs = urllib.parse.parse_qs(parsed.query)
        req_dir = qs.get("dir", [str(base_dir)])[0] or str(base_dir)
        try:
          listing = list_directory_sources(req_dir)
          self._send_json(200, {"ok": True, **listing})
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      self._send_json(404, {"ok": False, "error": f"Unknown endpoint: {route}"})

    def do_POST(self) -> None:  # pylint: disable=invalid-name
      route = urllib.parse.urlparse(self.path).path
      try:
        payload = self._read_json_body()
      except Exception as exc:  # pylint: disable=broad-except
        self._send_json(400, {"ok": False, "error": f"Invalid JSON payload: {exc}"})
        return

      if route == "/api/inspect":
        raw_path = str(payload.get("path") or "").strip()
        if not raw_path:
          self._send_json(400, {"ok": False, "error": "Field 'path' is required."})
          return
        cand = Path(raw_path).expanduser()
        target = cand.resolve() if cand.is_absolute() else (base_dir / cand).resolve()
        try:
          info = inspect_source_file(
              target,
              layer=payload.get("layer") or None,
              encoding=payload.get("encoding") or None,
              sample_limit=int(payload.get("sample_limit", 10)),
          )
          self._send_json(200, {"ok": True, "source": info})
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      if route == "/api/config/load":
        raw_path = str(payload.get("path") or "").strip()
        if not raw_path:
          self._send_json(400, {"ok": False, "error": "Field 'path' is required."})
          return
        cand = Path(raw_path).expanduser()
        target = cand.resolve() if cand.is_absolute() else (base_dir / cand).resolve()
        try:
          loaded = load_modular_config(target)
          self._send_json(
              200,
              {
                  "ok": True,
                  "path": str(target),
                  "config": loaded.to_dict(base_dir=base_dir),
              },
          )
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      if route == "/api/config/save":
        raw_cfg = payload.get("config")
        raw_path = str(payload.get("path") or default_cfg_path).strip()
        if not isinstance(raw_cfg, dict):
          self._send_json(400, {"ok": False, "error": "Field 'config' must be an object."})
          return
        cand = Path(raw_path).expanduser()
        target = cand.resolve() if cand.is_absolute() else (base_dir / cand).resolve()
        try:
          cfg = ModularInventoryConfig.from_dict(raw_cfg, base_dir)
          saved_path = save_modular_config(cfg, target)
          self._send_json(200, {"ok": True, "saved_path": str(saved_path)})
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      if route == "/api/preview":
        raw_cfg = payload.get("config")
        if not isinstance(raw_cfg, dict):
          self._send_json(400, {"ok": False, "error": "Field 'config' must be an object."})
          return
        try:
          cfg = ModularInventoryConfig.from_dict(raw_cfg, base_dir)
          result = preview_modular_inventory(cfg)
          self._send_json(200, result)
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      if route == "/api/build":
        raw_cfg = payload.get("config")
        if not isinstance(raw_cfg, dict):
          self._send_json(400, {"ok": False, "error": "Field 'config' must be an object."})
          return
        try:
          cfg = ModularInventoryConfig.from_dict(raw_cfg, base_dir)
          report = build_modular_inventory(cfg)
          self._send_json(200, {"ok": True, "report": report.to_dict()})
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      self._send_json(404, {"ok": False, "error": f"Unknown endpoint: {route}"})

  return InventoryHubHandler


def serve_inventory_hub(
    *,
    workspace_dir: Path | None = None,
    config_path: Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8766,
) -> None:
  """Starts the blocking local HTTP server for the Inventory Hub."""
  loaded_cfg: ModularInventoryConfig | None = None
  if config_path is not None and config_path.expanduser().is_file():
    loaded_cfg = load_modular_config(config_path)
    base_dir = (workspace_dir or config_path.expanduser().resolve().parent).resolve()
  else:
    base_dir = (workspace_dir or Path.cwd()).expanduser().resolve()

  handler_cls = make_inventory_hub_handler(
      workspace_dir=base_dir,
      initial_config=loaded_cfg,
      config_path=config_path,
  )
  print(f"[geo-tools/inventory-hub] Workspace: {base_dir}")
  print(f"[geo-tools/inventory-hub] Open URL:  http://{host}:{port}/")
  print("Press Ctrl+C to stop.")
  server = http.server.ThreadingHTTPServer((host, int(port)), handler_cls)
  try:
    server.serve_forever()
  except KeyboardInterrupt:
    print("\n[geo-tools/inventory-hub] Stopped.")
  finally:
    server.server_close()
