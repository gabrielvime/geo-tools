"""Host-side cross-module tool executor for the geo-tools AI Assistant.

Executes every Assistant tool directly against the live local geo-tools modules
(MapBiomas connectors, Modular Inventory, Unified STAC/XYZ Acquisition, and
Centralized Review Hub), whether invoked via HTTP from the Docker Assistant
container (`POST /api/studio/tools/execute`) or in-process.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable

from acquisition.presets import get_acquisition_preset, list_acquisition_presets
from acquisition.unified_config import (
    ExecutionConfig,
    InventoryInputConfig,
    OutputOptionsConfig,
    PilotOptionsConfig,
    ProviderTargetConfig,
    UnifiedAcquisitionConfig,
)
from acquisition.unified_engine import run_unified_acquisition
from consolidation.config import (
    ConsolidationConfig,
    create_default_consolidation_config,
    load_consolidation_config,
)
from consolidation.engine import inspect_consolidation_readiness, run_consolidation
from hub.config import StudioConfig, discover_review_workspaces
from inventory.builder import build_modular_inventory
from inventory.inspect import inspect_source_file
from inventory.manifest import (
    discover_inventory_mains,
    load_inventory_main,
)
from inventory.mapbiomas import (
    MONITOR_PROCESS_FILTER_PROPERTIES,
    MapBiomasBrasilClient,
    MonitorMineracaoClient,
    build_monitor_process_cql,
    build_monitor_process_rest_payload,
    build_monitor_process_viewparams,
    save_stats_export,
)
from inventory.schema import (
    SENSOR_PRESETS,
    ModularInventoryConfig,
    OrganizationConfig,
    ProjectionConfig,
    SensorAssignmentConfig,
    SensorProfileConfig,
    SourceLayerConfig,
)
from review.server import (
    _read_review_state_from_disk,
    _scan_mask_polygon_counts,
    _summarize_decisions,
)


def _safe_slug(name: str) -> str:
  cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(name or "").strip()).strip("_")
  return cleaned or "assistant_job"


def _resolve_path(raw: str | Path, base_dir: Path) -> Path:
  cand = Path(str(raw)).expanduser()
  return cand.resolve() if cand.is_absolute() else (base_dir / cand).resolve()


class StudioToolExecutor:
  """Dispatches Assistant tool calls across Inventory, MapBiomas, Acquisition, and Review."""

  def __init__(
      self,
      *,
      studio_cfg: StudioConfig,
      set_review_workspace_cb: Callable[[Path], None] | None = None,
      get_review_workspace_cb: Callable[[], Path | None] | None = None,
  ) -> None:
    self.cfg = studio_cfg
    self.ws_dir = studio_cfg.workspace_dir.expanduser().resolve()
    self._set_review_ws = set_review_workspace_cb
    self._get_review_ws = get_review_workspace_cb

  def execute(self, tool_name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Executes one named geo-tools tool and returns a JSON-serializable dict."""
    args = arguments if isinstance(arguments, dict) else {}
    handler = getattr(self, f"_tool_{tool_name}", None)
    if handler is None:
      return {"ok": False, "error": f"Unknown geo-tools tool: {tool_name!r}"}
    try:
      return handler(args)
    except Exception as exc:  # pylint: disable=broad-except
      return {"ok": False, "error": str(exc)}

  def _tool_mapbiomas_monitor_filter_options(self, args: dict[str, Any]) -> dict[str, Any]:
    field = str(args.get("field") or "").strip()
    if not field:
      return {"ok": False, "error": "Field 'field' is required."}
    query = str(args.get("query") or "").strip().lower()
    limit = max(1, min(100, int(args.get("limit") or 25)))
    items = MonitorMineracaoClient().fetch_filter_options(field)
    if query:
      items = [it for it in items if query in str(it.get("name", "")).lower()]
    return {"ok": True, "field": field, "total_matches": len(items), "items": items[:limit]}

  def _tool_mapbiomas_monitor_stats(self, args: dict[str, Any]) -> dict[str, Any]:
    kind = str(args.get("kind") or "processes").strip().lower()
    metric = str(args.get("metric") or "summary").strip()
    raw_flt = args.get("filters") if isinstance(args.get("filters"), dict) else {}
    client = MonitorMineracaoClient()
    if kind == "alerts":
      data = client.fetch_alerts_stats(metric, filters=raw_flt)
    else:
      rest_flt = build_monitor_process_rest_payload(raw_flt) if raw_flt else {}
      data = client.fetch_processes_stats(metric, filters=rest_flt)
    saved = save_stats_export(
        data,
        self.ws_dir / "mapbiomas_downloads" / "stats",
        f"assistant_monitor_{kind}_{metric}",
    )
    return {"ok": True, "kind": kind, "metric": metric, "stats": data, "saved": saved}

  def _tool_mapbiomas_monitor_download(self, args: dict[str, Any]) -> dict[str, Any]:
    layer = str(args.get("layer") or "mining_processes_filtered").strip()
    out_fmt = str(args.get("output_format") or "geojson").strip().lower()
    ext = ".geojson" if out_fmt == "geojson" else ".zip"
    filename = str(args.get("filename") or f"assistant_{_safe_slug(layer)}{ext}").strip()
    if not filename.endswith(ext):
      filename = f"{filename}{ext}"

    proc_filters = (
        args.get("process_filters") if isinstance(args.get("process_filters"), dict) else {}
    )
    raw_cql = str(args.get("cql_filter") or "").strip() or None
    max_features = int(args.get("max_features") or 50)

    viewparams: str | None = None
    prop_names: list[str] | None = None
    effective_layer = layer
    if layer in ("mining_processes", "mining_processes_filtered"):
      viewparams = build_monitor_process_viewparams(proc_filters)
      cql = build_monitor_process_cql(proc_filters, raw_cql=raw_cql)
      effective_layer = "mining_processes_filtered"
      prop_names = list(MONITOR_PROCESS_FILTER_PROPERTIES)
    else:
      cql = raw_cql

    out_path = self.ws_dir / "mapbiomas_downloads" / filename
    artifact = MonitorMineracaoClient().download_wfs_layer(
        effective_layer,
        out_path,
        output_format=out_fmt,
        cql_filter=cql,
        viewparams=viewparams,
        max_features=max_features,
        property_names=prop_names,
    )
    return {"ok": True, "artifact": artifact.to_dict()}

  def _tool_mapbiomas_brasil_catalog(self, args: dict[str, Any]) -> dict[str, Any]:
    section = str(args.get("section") or "themes").strip().lower()
    client = MapBiomasBrasilClient()
    if section == "themes":
      items = client.list_themes()
    elif section == "subthemes":
      items = client.list_subthemes(theme_key=args.get("theme_key") or None)
    elif section == "territory_categories":
      items = client.list_territory_categories()
    elif section == "layer_types":
      items = client.list_overlay_layer_types()
    elif section == "overlay_layers":
      items = client.list_overlay_layers(str(args.get("type_key") or "processos-minerais"))
    else:
      return {"ok": False, "error": f"Unknown MapBiomas Brasil section: {section!r}"}
    return {"ok": True, "section": section, "count": len(items), "items": items[:30]}

  def _tool_inventory_get_statistics(self, args: dict[str, Any]) -> dict[str, Any]:
    raw_main = str(args.get("main_path") or "").strip()
    if raw_main:
      target = _resolve_path(raw_main, self.ws_dir)
    elif self.cfg.inventory_main_path and self.cfg.inventory_main_path.is_file():
      target = self.cfg.inventory_main_path
    else:
      found = discover_inventory_mains([self.ws_dir, self.ws_dir.parent])
      if not found:
        return {"ok": False, "error": "No inventory_main.json found in workspace."}
      target = Path(found[0])

    data = load_inventory_main(target, refresh=bool(args.get("refresh", False)), max_map_points=0)
    return {
        "ok": True,
        "main_path": data["main_path"],
        "inventory": data["inventory"],
        "summary": data["summary"],
        "layers_count": len(data.get("layers") or []),
    }

  def _tool_inventory_inspect_file(self, args: dict[str, Any]) -> dict[str, Any]:
    raw_path = str(args.get("path") or "").strip()
    if not raw_path:
      return {"ok": False, "error": "Field 'path' is required."}
    target = _resolve_path(raw_path, self.ws_dir)
    info = inspect_source_file(target, layer=args.get("layer") or None, sample_limit=5)
    return {"ok": True, "source": info}

  def _tool_inventory_build(self, args: dict[str, Any]) -> dict[str, Any]:
    name = _safe_slug(str(args.get("name") or "assistant_inventory"))
    raw_sources = args.get("sources")
    if not isinstance(raw_sources, list) or not raw_sources:
      return {"ok": False, "error": "Field 'sources' must be a non-empty list of source objects."}

    sources: list[SourceLayerConfig] = []
    for idx, src in enumerate(raw_sources):
      if not isinstance(src, dict) or not src.get("path"):
        continue
      src_path = _resolve_path(src["path"], self.ws_dir)
      role = str(src.get("role") or "positive").strip().lower()
      sources.append(
          SourceLayerConfig(
              name=str(src.get("name") or src_path.stem or f"source_{idx}"),
              path=src_path,
              role=role,
              class_label=str(src.get("class_label") or role),
          )
      )
    if not sources:
      return {"ok": False, "error": "No valid source paths provided."}

    out_dir = (
        _resolve_path(args["output_dir"], self.ws_dir)
        if args.get("output_dir")
        else (self.ws_dir / "inventories" / name).resolve()
    )
    crs = str(args.get("crs") or "EPSG:10857").strip()
    aoi_mode = str(args.get("aoi_mode") or "bounding_box").strip().lower()
    org_mode = str(args.get("organization_mode") or "single").strip().lower()

    sensor_ids = [str(s).strip().lower() for s in (args.get("sensors") or []) if str(s).strip()]
    profiles: list[SensorProfileConfig] = []
    for sid in sensor_ids:
      preset = SENSOR_PRESETS.get(sid)
      if preset:
        profiles.append(
            SensorProfileConfig(
                sensor_id=sid,
                display_name=str(preset.get("display_name") or sid),
                resolution_m=preset.get("resolution_m"),
                bands=list(preset.get("bands") or []),
            )
        )
      else:
        profiles.append(SensorProfileConfig(sensor_id=sid, display_name=sid))

    inv_cfg = ModularInventoryConfig(
        name=name,
        output_dir=out_dir,
        sources=sources,
        projection=ProjectionConfig(
            crs=crs,
            aoi_mode=aoi_mode,
            cell_size_m=float(args.get("cell_size_m") or 3840.0),
            point_buffer_m=float(args.get("point_buffer_m") or 512.0),
        ),
        organization=OrganizationConfig(
            mode=org_mode,
            enabled_splits=["all"] if org_mode == "single" else ["train", "val", "test"],
        ),
        sensors=SensorAssignmentConfig(
            enabled=bool(profiles),
            profiles=profiles,
            strategy="duplicate_all" if len(profiles) == 1 else "split_proportion",
        ),
        export_formats=["gpkg", "parquet", "csv"],
        config_dir=self.ws_dir,
    )
    report = build_modular_inventory(inv_cfg)
    rep_dict = report.to_dict()
    rep_dict["inventory_main_path"] = str(out_dir / "inventory_main.json")
    return {
        "ok": True,
        "report": rep_dict,
        "ui_event": {"type": "inventory_built", "inventory_main_path": rep_dict["inventory_main_path"]},
    }

  def _tool_acquisition_list_presets(self, _args: dict[str, Any]) -> dict[str, Any]:
    presets = [
        {
            "preset_id": p.preset_id,
            "display_name": p.display_name,
            "protocol": p.protocol,
            "sensor_id": p.sensor_id,
            "default_gsd_m": p.default_gsd_m,
            "description": p.description,
        }
        for p in list_acquisition_presets()
    ]
    return {"ok": True, "count": len(presets), "presets": presets}

  def _tool_acquisition_run(self, args: dict[str, Any]) -> dict[str, Any]:
    inv_raw = str(args.get("inventory_path") or "").strip()
    if not inv_raw:
      return {"ok": False, "error": "Field 'inventory_path' is required."}
    inv_path = _resolve_path(inv_raw, self.ws_dir)
    if not inv_path.exists():
      return {"ok": False, "error": f"Inventory file not found: {inv_path}"}

    preset_key = str(args.get("preset") or "google_satellite").strip()
    preset = get_acquisition_preset(preset_key)
    if preset is None:
      return {
          "ok": False,
          "error": (
              f"Unknown acquisition preset {preset_key!r}. Call acquisition_list_presets "
              "to see valid preset IDs."
          ),
      }

    size_px = int(args["size_px"]) if args.get("size_px") not in (None, "") else None
    gsd_m = float(args["gsd_m"]) if args.get("gsd_m") not in (None, "") else None
    if size_px is not None:
      res_mode = "pixels"
      w_px = h_px = max(32, size_px)
      eff_gsd = preset.default_gsd_m
    else:
      res_mode = "meters"
      w_px = h_px = 512
      eff_gsd = gsd_m or preset.default_gsd_m

    provider_cfg = ProviderTargetConfig.from_preset(
        preset.preset_id,
        name=preset.preset_id,
        resolution_mode=res_mode,
        gsd_m=eff_gsd,
        width_px=w_px,
        height_px=h_px,
        start_date=str(args.get("date_start") or "2025-01-01"),
        end_date=str(args.get("date_end") or "2026-12-31"),
        max_cloud_cover_pct=float(args.get("max_cloud_cover") or 30.0),
        zoom=(
            int(args["zoom"])
            if args.get("zoom") not in (None, "", "auto")
            else preset.default_zoom
        ),
    )

    out_dir = (
        _resolve_path(args["output_dir"], self.ws_dir)
        if args.get("output_dir")
        else (self.ws_dir / "runs").resolve()
    )
    use_pilot = bool(args.get("pilot", True))
    pilot_limit = max(1, int(args.get("pilot_limit") or 10))
    workers = max(1, min(8, int(args.get("workers") or 4)))
    build_review = bool(args.get("build_review_workspace", True))

    inv_layer = "aois" if inv_path.suffix.lower() == ".gpkg" else None
    acq_cfg = UnifiedAcquisitionConfig(
        name=f"assistant_{preset.preset_id}",
        output_dir=out_dir,
        tile_cache_dir=(self.ws_dir / "tile_cache").resolve(),
        inventory=InventoryInputConfig(
            manifest_path=inv_path,
            layer=inv_layer,
            respect_manifest_sensor=False,
        ),
        providers=[provider_cfg],
        pilot=PilotOptionsConfig(enabled=use_pilot, max_aois=pilot_limit),
        output=OutputOptionsConfig(
            keep_raw=False,
            generate_previews=True,
            build_review_workspace=build_review,
        ),
        execution=ExecutionConfig(workers=workers, resume=True),
        config_dir=self.ws_dir,
    )
    summary = run_unified_acquisition(acq_cfg, pilot_override=use_pilot, workers_override=workers)
    out: dict[str, Any] = {
        "ok": True,
        "run_id": summary.run_id,
        "run_dir": str(summary.run_dir),
        "preset": preset.preset_id,
        "resolution_mode": res_mode,
        "size_px": w_px if res_mode == "pixels" else None,
        "gsd_m": eff_gsd if res_mode == "meters" else None,
        "total_tasks": summary.planned_images,
        "succeeded": summary.succeeded,
        "rejected": summary.rejected,
        "failed": summary.failed,
        "elapsed_seconds": round(summary.elapsed_seconds, 2),
        "report_md": str(summary.report_md_path) if summary.report_md_path else None,
        "review_workspace_dir": (
            str(summary.review_workspace_dir) if summary.review_workspace_dir else None
        ),
    }
    if summary.review_workspace_dir and summary.review_workspace_dir.is_dir():
      out["ui_event"] = {
          "type": "review_workspace_ready",
          "workspace": str(summary.review_workspace_dir),
      }
    return out

  def _tool_review_get_summary(self, args: dict[str, Any]) -> dict[str, Any]:
    raw_ws = str(args.get("workspace_dir") or "").strip()
    if raw_ws:
      rws = _resolve_path(raw_ws, self.ws_dir)
    elif self._get_review_ws is not None and self._get_review_ws() is not None:
      rws = self._get_review_ws()
    elif self.cfg.review_workspace_dir is not None:
      rws = self.cfg.review_workspace_dir
    else:
      found = discover_review_workspaces(self.ws_dir)
      if not found:
        return {"ok": False, "error": "No review workspace found."}
      rws = Path(found[0])

    assert rws is not None
    state = _read_review_state_from_disk(rws)
    counts = _summarize_decisions(state.get("samples") or [])
    masks = _scan_mask_polygon_counts(rws)
    return {
        "ok": True,
        "workspace_dir": str(rws),
        **counts,
        "aois_with_qgis_masks": len(masks),
    }

  def _tool_review_open_workspace(self, args: dict[str, Any]) -> dict[str, Any]:
    discovered = discover_review_workspaces(self.ws_dir)
    raw_ws = str(args.get("workspace_dir") or "").strip()
    if not raw_ws:
      return {"ok": True, "discovered_workspaces": discovered}
    target = _resolve_path(raw_ws, self.ws_dir)
    if not (target / "review_app.html").is_file():
      return {"ok": False, "error": f"review_app.html not found in {target}"}
    if self._set_review_ws is not None:
      self._set_review_ws(target)
    return {
        "ok": True,
        "active_review_workspace": str(target),
        "discovered_workspaces": discovered,
        "ui_event": {"type": "open_review", "workspace": str(target)},
    }

  def _resolve_consolidation_config(self, args: dict[str, Any]) -> ConsolidationConfig:
    if args.get("config_path"):
      return load_consolidation_config(_resolve_path(args["config_path"], self.ws_dir))
    if isinstance(args.get("config"), dict):
      return ConsolidationConfig.from_dict(args["config"], base_dir=self.ws_dir)

    rws = (
        _resolve_path(args["review_workspace"], self.ws_dir)
        if args.get("review_workspace")
        else (
            self._get_review_ws()
            if self._get_review_ws is not None and self._get_review_ws() is not None
            else self.cfg.review_workspace_dir
        )
    )
    cfg = create_default_consolidation_config(
        workspace_dir=self.ws_dir,
        review_workspace=rws,
        review_config=self.cfg.review_config_path,
        project_name=str(args.get("dataset_name") or self.cfg.project_name),
    )
    if args.get("runs"):
      cfg.runs = [_resolve_path(r, self.ws_dir) for r in args["runs"]]
    if args.get("output_dir"):
      cfg.output_dir = _resolve_path(args["output_dir"], self.ws_dir)
    if args.get("layout"):
      cfg.packaging.layout = str(args["layout"]).lower()
    if args.get("link_mode"):
      cfg.packaging.link_mode = str(args["link_mode"]).lower()
    if args.get("split_strategy"):
      cfg.splits.strategy = str(args["split_strategy"]).lower()
    if "overwrite" in args:
      cfg.packaging.overwrite = bool(args["overwrite"])
    return cfg

  def _tool_consolidation_inspect(self, args: dict[str, Any]) -> dict[str, Any]:
    cfg = self._resolve_consolidation_config(args)
    return inspect_consolidation_readiness(cfg)

  def _tool_consolidation_run(self, args: dict[str, Any]) -> dict[str, Any]:
    cfg = self._resolve_consolidation_config(args)
    dry_run = bool(args.get("dry_run", True))
    audit = run_consolidation(cfg, dry_run=dry_run)
    return {
        "ok": True,
        "status": audit["status"],
        "dry_run": dry_run,
        "output_dir": audit["output_dir"],
        "counts": audit["counts"],
        "errors_count": len(audit.get("errors") or []),
        "warnings_count": len(audit.get("warnings") or []),
        "errors": (audit.get("errors") or [])[:20],
        "warnings": (audit.get("warnings") or [])[:20],
        "audit_files": audit.get("audit_files") or {},
        "ui_event": {"type": "consolidation_completed", "output_dir": audit["output_dir"]},
    }

  def _tool_consolidation_get_audit(self, args: dict[str, Any]) -> dict[str, Any]:
    if args.get("output_dir"):
      out_dir = _resolve_path(args["output_dir"], self.ws_dir)
      audit_path = out_dir / "quality" / "consolidation_audit.json"
    else:
      cons_root = self.ws_dir / "consolidated"
      candidates = (
          sorted(
              cons_root.rglob("consolidation_audit.json"),
              key=lambda p: p.stat().st_mtime,
              reverse=True,
          )
          if cons_root.is_dir()
          else []
      )
      if not candidates:
        return {"ok": False, "error": "No consolidation_audit.json found under consolidated/."}
      audit_path = candidates[0]
      out_dir = audit_path.parent.parent

    if not audit_path.is_file():
      return {"ok": False, "error": f"Audit file not found: {audit_path}"}
    data = json.loads(audit_path.read_text(encoding="utf-8"))
    return {"ok": True, "output_dir": str(out_dir), "audit": data}
