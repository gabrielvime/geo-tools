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
import time
import urllib.parse
from pathlib import Path
from typing import Any

from inventory.builder import build_modular_inventory, preview_modular_inventory
from inventory.hub_ui import render_inventory_hub_html
from inventory.inspect import inspect_source_file, list_directory_sources
from inventory.manifest import (
    discover_inventory_mains,
    load_inventory_main,
    scan_and_build_inventory_main,
)
from inventory.mapbiomas import (
    BRASIL_STATS_ENDPOINTS,
    MONITOR_ALERT_STATS_METRICS,
    MONITOR_DEFAULT_BIOMES,
    MONITOR_DEFAULT_MINING_PHASES,
    MONITOR_HAS_MINING_OPTIONS,
    MONITOR_ILLEGALITY_SIGN_OPTIONS,
    MONITOR_PROCESS_FILTER_PROPERTIES,
    MONITOR_PROCESS_STATS_METRICS,
    MONITOR_TERRITORIAL_CUTS,
    MONITOR_WFS_LAYERS,
    MONITOR_YES_NO_OPTIONS,
    MapBiomasBrasilClient,
    MonitorMineracaoClient,
    build_cql_filter,
    build_monitor_process_cql,
    build_monitor_process_rest_payload,
    build_monitor_process_viewparams,
    save_stats_export,
)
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
    inventory_main_path: Path | None = None,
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
  explicit_main_path = (
      inventory_main_path.expanduser().resolve() if inventory_main_path is not None else None
  )
  html_bytes = render_inventory_hub_html().encode("utf-8")
  filter_options_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
  cache_ttl_s = 300.0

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
        discovered_mains = discover_inventory_mains([base_dir, base_dir.parent])
        if explicit_main_path and explicit_main_path.is_file():
          exp_str = str(explicit_main_path)
          discovered_mains = [exp_str, *[m for m in discovered_mains if m != exp_str]]
        default_main = (
            str(explicit_main_path)
            if (explicit_main_path and explicit_main_path.is_file())
            else (discovered_mains[0] if discovered_mains else "")
        )
        self._send_json(
            200,
            {
                "ok": True,
                "workspace_dir": str(base_dir),
                "default_config_path": str(default_cfg_path),
                "default_inventory_main": default_main,
                "discovered_inventory_mains": discovered_mains,
                "projections": list(PROJECTION_PRESETS),
                "sensors": list(SENSOR_PRESETS.values()),
                "autofill_generators": list(AUTOFILL_GENERATORS),
                "filter_ops": list(VALID_FILTER_OPS),
                "initial_config": active_cfg.to_dict(base_dir=base_dir),
            },
        )
        return

      if route == "/api/inventory-main/discover":
        discovered_mains = discover_inventory_mains([base_dir, base_dir.parent])
        if explicit_main_path and explicit_main_path.is_file():
          exp_str = str(explicit_main_path)
          discovered_mains = [exp_str, *[m for m in discovered_mains if m != exp_str]]
        self._send_json(200, {"ok": True, "mains": discovered_mains})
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

      if route == "/api/mapbiomas/catalog":
        self._send_json(
            200,
            {
                "ok": True,
                "monitor_layers": MonitorMineracaoClient.list_layers(),
                "monitor_process_metrics": list(MONITOR_PROCESS_STATS_METRICS),
                "monitor_alert_metrics": list(MONITOR_ALERT_STATS_METRICS),
                "monitor_filters": {
                    "has_mining_options": list(MONITOR_HAS_MINING_OPTIONS),
                    "territorial_cuts": list(MONITOR_TERRITORIAL_CUTS),
                    "illegality_sign_options": list(MONITOR_ILLEGALITY_SIGN_OPTIONS),
                    "yes_no_options": list(MONITOR_YES_NO_OPTIONS),
                    "default_mining_phases": list(MONITOR_DEFAULT_MINING_PHASES),
                    "default_biomes": list(MONITOR_DEFAULT_BIOMES),
                },
                "brasil_stats_metrics": sorted(BRASIL_STATS_ENDPOINTS.keys()),
                "download_dir": str(base_dir / "mapbiomas_downloads"),
            },
        )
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

      if route == "/api/inventory-main/load":
        raw_path = str(payload.get("path") or "").strip()
        if not raw_path:
          self._send_json(400, {"ok": False, "error": "Field 'path' is required."})
          return
        cand = Path(raw_path).expanduser()
        target = cand.resolve() if cand.is_absolute() else (base_dir / cand).resolve()
        try:
          data = load_inventory_main(target, refresh=bool(payload.get("refresh", False)))
          self._send_json(200, data)
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      if route == "/api/inventory-main/scan":
        raw_dir = str(payload.get("directory") or "").strip()
        if not raw_dir:
          self._send_json(400, {"ok": False, "error": "Field 'directory' is required."})
          return
        cand = Path(raw_dir).expanduser()
        target_dir = cand.resolve() if cand.is_absolute() else (base_dir / cand).resolve()
        ds_raw = str(payload.get("dataset_dir") or "").strip()
        ds_dir: Path | None = None
        if ds_raw:
          dc = Path(ds_raw).expanduser()
          ds_dir = dc.resolve() if dc.is_absolute() else (base_dir / dc).resolve()
        try:
          doc = scan_and_build_inventory_main(target_dir, dataset_dir=ds_dir, save=True)
          data = load_inventory_main(doc["main_path"], refresh=False)
          self._send_json(200, data)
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

      if route == "/api/mapbiomas/monitor/filter-options":
        try:
          field = str(payload.get("field") or "").strip()
          if not field:
            raise ValueError("Field 'field' is required.")
          kind = str(payload.get("kind") or "processes").strip().lower()
          raw_filters = payload.get("filters") if isinstance(payload.get("filters"), dict) else {}
          clean_filters = build_monitor_process_rest_payload(raw_filters) if raw_filters else {}
          cache_key = f"{kind}:{field}:{json.dumps(clean_filters, sort_keys=True)}"
          now = time.monotonic()
          cached = filter_options_cache.get(cache_key)
          if cached is not None and (now - cached[0]) < cache_ttl_s:
            items = cached[1]
          else:
            client = MonitorMineracaoClient()
            items = client.fetch_filter_options(field, filters=clean_filters, kind=kind)
            filter_options_cache[cache_key] = (now, items)
          self._send_json(200, {"ok": True, "field": field, "items": items})
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      if route == "/api/mapbiomas/monitor/download":
        try:
          layer_key = str(payload.get("layer") or "mining_processes").strip()
          out_fmt = str(payload.get("output_format") or "geojson").strip().lower()
          dl_dir = Path(str(payload.get("output_dir") or (base_dir / "mapbiomas_downloads"))).expanduser()
          dl_dir = dl_dir.resolve() if dl_dir.is_absolute() else (base_dir / dl_dir).resolve()
          ext = ".geojson" if out_fmt == "geojson" else ".zip"
          stem = str(payload.get("filename") or f"monitor_{layer_key}").strip()
          if not stem.endswith(ext):
            stem = f"{stem}{ext}"

          raw_cql = str(payload.get("cql_filter") or "").strip() or None
          proc_filters = (
              payload.get("process_filters")
              if isinstance(payload.get("process_filters"), dict)
              else None
          )
          viewparams: str | None = None
          prop_names: list[str] | None = None
          effective_layer = layer_key

          if proc_filters is not None and layer_key in (
              "mining_processes",
              "mining_processes_filtered",
          ):
            viewparams = build_monitor_process_viewparams(proc_filters)
            cql = build_monitor_process_cql(proc_filters, raw_cql=raw_cql)
            if viewparams or layer_key == "mining_processes_filtered":
              effective_layer = "mining_processes_filtered"
              prop_names = list(MONITOR_PROCESS_FILTER_PROPERTIES)
          else:
            is_alerts = layer_key == "garimpo_alerts"
            uf_col = "uf_nome" if is_alerts else "uf"
            biome_col = "bioma_nome" if is_alerts else "biomas"
            year_col = "year" if is_alerts else "ano"

            contains_map: dict[str, str] = {}
            equals_map: dict[str, Any] = {}
            min_map: dict[str, int] = {}
            max_map: dict[str, int] = {}

            if payload.get("uf"):
              equals_map[uf_col] = str(payload["uf"]).strip()
            if payload.get("biome"):
              contains_map[biome_col] = str(payload["biome"]).strip()
            if payload.get("substance"):
              contains_map["substancias" if is_alerts else "substancia"] = str(payload["substance"]).strip()
            if payload.get("phase"):
              contains_map["fases" if is_alerts else "fase"] = str(payload["phase"]).strip()
            if payload.get("min_year") not in (None, ""):
              min_map[year_col] = int(payload["min_year"])
            if payload.get("max_year") not in (None, ""):
              max_map[year_col] = int(payload["max_year"])

            cql = build_cql_filter(
                equals=equals_map,
                contains=contains_map,
                min_values=min_map,
                max_values=max_map,
                raw_cql=raw_cql,
            )

          max_feat = int(payload["max_features"]) if payload.get("max_features") not in (None, "") else None

          client = MonitorMineracaoClient()
          artifact = client.download_wfs_layer(
              effective_layer,
              dl_dir / stem,
              output_format=out_fmt,
              cql_filter=cql,
              viewparams=viewparams,
              max_features=max_feat,
              property_names=prop_names,
          )
          default_role = str((MONITOR_WFS_LAYERS.get(layer_key) or {}).get("default_role", "positive"))
          self._send_json(
              200,
              {"ok": True, "artifact": artifact.to_dict(), "default_role": default_role},
          )
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      if route == "/api/mapbiomas/monitor/stats":
        try:
          kind = str(payload.get("kind") or "processes").strip().lower()
          metric = str(payload.get("metric") or "summary").strip()
          raw_filters = payload.get("filters") if isinstance(payload.get("filters"), dict) else {}
          filters = (
              build_monitor_process_rest_payload(raw_filters)
              if (kind == "processes" and raw_filters)
              else raw_filters
          )
          client = MonitorMineracaoClient()
          data = (
              client.fetch_alerts_stats(metric, filters=filters)
              if kind == "alerts"
              else client.fetch_processes_stats(metric, filters=filters)
          )
          saved = save_stats_export(
              data,
              base_dir / "mapbiomas_downloads" / "stats",
              f"monitor_{kind}_{metric}",
          )
          self._send_json(200, {"ok": True, "stats": data, "saved": saved})
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      if route == "/api/mapbiomas/brasil/catalog":
        try:
          section = str(payload.get("section") or "themes").strip().lower()
          client = MapBiomasBrasilClient()
          if section == "themes":
            items = client.list_themes()
          elif section == "subthemes":
            items = client.list_subthemes(theme_key=payload.get("theme_key") or None)
          elif section == "territory_categories":
            items = client.list_territory_categories()
          elif section == "territories":
            items = client.search_territories(
                category_id=payload.get("category_id"),
                query=payload.get("query") or None,
                limit=int(payload.get("limit", 100)),
            )
          elif section == "layer_types":
            items = client.list_overlay_layer_types()
          elif section == "overlay_layers":
            items = client.list_overlay_layers(str(payload.get("type_key") or "processos-minerais"))
          else:
            raise ValueError(f"Unknown MapBiomas Brasil catalog section: {section!r}")
          self._send_json(200, {"ok": True, "section": section, "items": items})
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      if route == "/api/mapbiomas/brasil/download":
        try:
          kind = str(payload.get("kind") or "territory").strip().lower()
          target_id = str(payload.get("id") or "").strip()
          if not target_id:
            raise ValueError("Field 'id' (territory categoryId or overlay type_key) is required.")
          dl_dir = base_dir / "mapbiomas_downloads"
          filename = str(payload.get("filename") or f"mapbiomas_{kind}_{target_id}.zip").strip()
          if not filename.endswith(".zip"):
            filename = f"{filename}.zip"

          client = MapBiomasBrasilClient()
          if kind == "territory":
            artifact = client.download_territory_category_shapefile(target_id, dl_dir / filename)
            default_role = "boundary"
          elif kind == "layer":
            artifact = client.download_overlay_layer_shapefile(
                target_id,
                dl_dir / filename,
                category_index=int(payload.get("category_index", 0)),
            )
            default_role = "positive" if "miner" in target_id.lower() else "custom"
          else:
            raise ValueError(f"Unsupported download kind={kind!r}; expected 'territory' or 'layer'.")
          self._send_json(
              200,
              {"ok": True, "artifact": artifact.to_dict(), "default_role": default_role},
          )
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      if route == "/api/mapbiomas/brasil/stats":
        try:
          metric = str(payload.get("metric") or "area").strip().lower()
          params = payload.get("params") if isinstance(payload.get("params"), dict) else {}
          client = MapBiomasBrasilClient()
          data = client.fetch_statistics(metric=metric, params=params)
          saved = save_stats_export(
              data,
              base_dir / "mapbiomas_downloads" / "stats",
              f"brasil_{metric}",
          )
          self._send_json(200, {"ok": True, "stats": data, "saved": saved})
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      if route == "/api/mapbiomas/brasil/export-geotiff":
        try:
          action = str(payload.get("action") or "request").strip().lower()
          client = MapBiomasBrasilClient()
          if action == "request":
            years = [int(y) for y in (payload.get("years") or [2023])]
            res = client.request_geotiff_export(
                territory_id=payload["territory_id"],
                subtheme_key=str(payload["subtheme_key"]),
                years=years,
                notify_email=payload.get("email") or None,
            )
            self._send_json(200, {"ok": True, "export": res})
          elif action == "poll":
            res = client.poll_geotiff_export(str(payload["export_id"]))
            self._send_json(200, {"ok": True, "export": res})
          else:
            raise ValueError(f"Unsupported action={action!r}; use 'request' or 'poll'.")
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
