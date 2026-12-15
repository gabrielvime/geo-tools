"""Tool schemas and HTTP bridge connecting the Assistant to all geo-tools modules.

All 12 tools span the full geo-tools pipeline:
  - MapBiomas connectors (Monitor da Mineração WFS/REST + MapBiomas Brasil)
  - Modular Inventory (statistics, file inspection, inventory building)
  - Unified Acquisition (STAC & XYZ presets, pilot/full downloads at custom px/GSD)
  - Centralized Review (live review summary, workspace switching)
"""

from __future__ import annotations

import json
from typing import Any, Callable

import requests

GEOTOOLS_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "mapbiomas_monitor_filter_options",
        "description": (
            "Fetch official Monitor da Mineração filter option IDs and names for a field "
            "(biomes, states, municipalities, conservationUnits, indigenousLands, miningPhases, "
            "substances, illegalitySigns). Always use this when you need numeric territory IDs "
            "(e.g. Pará -> state id, Amazônia -> biome id) before querying stats or WFS downloads."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "field": {
                    "type": "string",
                    "enum": [
                        "biomes",
                        "states",
                        "municipalities",
                        "conservationUnits",
                        "indigenousLands",
                        "miningPhases",
                        "substances",
                        "illegalitySigns",
                    ],
                    "description": "Filter dimension to list.",
                },
                "query": {
                    "type": "string",
                    "description": "Optional case-insensitive substring to narrow large lists (e.g. 'Pará', 'Ouro').",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum matching items to return (default 25).",
                },
            },
            "required": ["field"],
        },
    },
    {
        "name": "mapbiomas_monitor_stats",
        "description": (
            "Query live Monitor da Mineração REST v2 statistics for mining processes or SAG alerts "
            "using official filters (mend='Sim'|'Não', processosMinerariosHasMining, biomes/states/"
            "municipalities/conservationUnits/indigenousLands integer IDs, miningPhases, substances, "
            "illegalitySigns, temporalInconsistency, transbordamentoLavra, cfem, guiaUtilizacao, "
            "min_year, max_year, search)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": ["processes", "alerts"],
                    "description": "Dataset kind (default 'processes').",
                },
                "metric": {
                    "type": "string",
                    "description": "Metric name such as 'summary', 'count-by-state', 'count-by-mining-phase', 'count-by-has-mining', 'count-by-year'.",
                },
                "filters": {
                    "type": "object",
                    "description": "Official Monitor da Mineração filter object (e.g. {'mend': 'Sim', 'biomes': [2]}).",
                },
            },
            "required": [],
        },
    },
    {
        "name": "mapbiomas_monitor_download",
        "description": (
            "Download filtered vector polygons from MapBiomas Monitor da Mineração via GeoServer WFS "
            "to disk (GeoJSON or Shapefile ZIP). Use layer='mining_processes_filtered' with "
            "process_filters (e.g. {'mend': 'Sim'}) to fetch matching ANM mining processes."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "layer": {
                    "type": "string",
                    "description": "Layer key (default 'mining_processes_filtered'; also 'garimpo_alerts', 'airstrips', 'biomes', 'states').",
                },
                "output_format": {
                    "type": "string",
                    "enum": ["geojson", "shapefile"],
                    "description": "Vector export format (default 'geojson').",
                },
                "filename": {
                    "type": "string",
                    "description": "Output filename stem (e.g. 'mend_processes.geojson').",
                },
                "max_features": {
                    "type": "integer",
                    "description": "Maximum features to download (default 50; keep reasonable unless user asks for all).",
                },
                "process_filters": {
                    "type": "object",
                    "description": (
                        "Official Monitor filters: processosMinerariosHasMining, biomes, states, "
                        "municipalities, conservationUnits, indigenousLands, miningPhases, "
                        "illegalitySigns, temporalInconsistency, transbordamentoLavra, cfem, "
                        "substances, mend, guiaUtilizacao, min_year, max_year, search."
                    ),
                },
                "cql_filter": {
                    "type": "string",
                    "description": "Optional extra raw OGC CQL_FILTER.",
                },
            },
            "required": [],
        },
    },
    {
        "name": "mapbiomas_brasil_catalog",
        "description": "Browse MapBiomas Brasil public catalog: themes, subthemes (with GEE assetIds), territory_categories, or layer_types.",
        "parameters": {
            "type": "object",
            "properties": {
                "section": {
                    "type": "string",
                    "enum": ["themes", "subthemes", "territory_categories", "layer_types", "overlay_layers"],
                    "description": "Catalog section to query.",
                },
                "theme_key": {
                    "type": "string",
                    "description": "Optional theme filter when section='subthemes' (e.g. 'mining').",
                },
                "type_key": {
                    "type": "string",
                    "description": "Overlay type key when section='overlay_layers' (e.g. 'processos-minerais').",
                },
            },
            "required": ["section"],
        },
    },
    {
        "name": "inventory_get_statistics",
        "description": "Load the active inventory_main.json statistics (AOI counts, splits, sensors, processes, files, layers, and live review progress).",
        "parameters": {
            "type": "object",
            "properties": {
                "main_path": {
                    "type": "string",
                    "description": "Optional path to inventory_main.json (omit to use the active configured project inventory).",
                },
                "refresh": {
                    "type": "boolean",
                    "description": "Re-scan underlying inventory files on disk before returning.",
                },
            },
            "required": [],
        },
    },
    {
        "name": "inventory_inspect_file",
        "description": "Inspect a local shapefile, GeoPackage, GeoJSON, CSV, or GeoTIFF (CRS, geometry types, feature count, columns, sample rows).",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Local file path to inspect."},
                "layer": {"type": "string", "description": "Optional GPKG layer name."},
            },
            "required": ["path"],
        },
    },
    {
        "name": "inventory_build",
        "description": (
            "Build a modular geo-tools inventory (GeoPackage + Parquet/CSV manifest + inventory_main.json) "
            "from one or more local/downloaded vector or raster files. Ready to feed straight into acquisition_run."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Inventory name (e.g. 'mend_processes_inv')."},
                "output_dir": {
                    "type": "string",
                    "description": "Output directory path (optional; defaults to '<workspace>/inventories/<name>').",
                },
                "sources": {
                    "type": "array",
                    "description": "List of source objects with 'path' (required), optional 'name', 'role' ('positive'|'negative'|'boundary'), 'class_label'.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "name": {"type": "string"},
                            "role": {"type": "string"},
                            "class_label": {"type": "string"},
                        },
                        "required": ["path"],
                    },
                },
                "crs": {
                    "type": "string",
                    "description": "Target CRS (default 'EPSG:10857'; use 'EPSG:3857' or 'EPSG:10857' for metric grids/boxes).",
                },
                "aoi_mode": {
                    "type": "string",
                    "enum": ["bounding_box", "grid", "direct_geometry"],
                    "description": "AOI spatialization mode (default 'bounding_box' for individual process chips, or 'grid' for fixed tile grids).",
                },
                "cell_size_m": {
                    "type": "number",
                    "description": "Grid cell size in meters when aoi_mode='grid' (default 3840).",
                },
                "point_buffer_m": {
                    "type": "number",
                    "description": "Minimum half-side buffer in meters for bounding_box/direct_geometry (default 512).",
                },
                "organization_mode": {
                    "type": "string",
                    "enum": ["single", "train_val_test"],
                    "description": "Split mode (default 'single').",
                },
                "sensors": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional target sensor IDs (e.g. ['google'] or ['sentinel', 'cbers']).",
                },
            },
            "required": ["name", "sources"],
        },
    },
    {
        "name": "acquisition_list_presets",
        "description": "List all built-in STAC (CBERS INPE/AWS, Sentinel-2, Landsat 8/9, Sentinel-1, DEM) and XYZ tile presets (Google Satellite, Bing Aerial, OSM, Esri).",
        "parameters": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
    {
        "name": "acquisition_run",
        "description": (
            "Run unified satellite/tile imagery acquisition (STAC or XYZ tiles) for AOIs from an inventory "
            "file (inventory_manifest.parquet, inventory.gpkg, or GeoJSON), exporting GeoTIFFs at exact "
            "pixel resolution (`size_px`, e.g. 512) or GSD (`gsd_m`), RGB previews, reports, and an optional "
            "Review Hub workspace ready for annotation."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "inventory_path": {
                    "type": "string",
                    "description": "Path to inventory GeoPackage, Parquet/CSV manifest, or GeoJSON with AOIs.",
                },
                "preset": {
                    "type": "string",
                    "description": (
                        "Preset key from acquisition_list_presets (e.g. 'google_satellite' for fast 512px "
                        "RGB web tiles, 'sentinel2_aws' for Sentinel-2 L2A STAC, 'cbers4a_aws_cog' for CBERS-4A, "
                        "'bing_aerial', 'esri_world_imagery'). Default 'google_satellite'."
                    ),
                },
                "output_dir": {
                    "type": "string",
                    "description": "Output run directory (optional; auto-generated under workspace/runs/ if omitted).",
                },
                "size_px": {
                    "type": "integer",
                    "description": "Fixed output image width & height in pixels (e.g. 512 for 512x512 px chips).",
                },
                "gsd_m": {
                    "type": "number",
                    "description": "Optional target ground sampling distance in meters (used if size_px is not set).",
                },
                "zoom": {
                    "type": "integer",
                    "description": "XYZ tile zoom level for web-tile presets (default 17).",
                },
                "date_start": {
                    "type": "string",
                    "description": "STAC start date YYYY-MM-DD (default '2025-01-01').",
                },
                "date_end": {
                    "type": "string",
                    "description": "STAC end date YYYY-MM-DD (default '2026-12-31').",
                },
                "max_cloud_cover": {
                    "type": "number",
                    "description": "Maximum STAC cloud cover % (default 30).",
                },
                "pilot": {
                    "type": "boolean",
                    "description": "Run in pilot mode capped to `pilot_limit` AOIs (default true for safe/fast runs unless user asks for full).",
                },
                "pilot_limit": {
                    "type": "integer",
                    "description": "Maximum number of AOIs to download in pilot mode (default 10).",
                },
                "workers": {
                    "type": "integer",
                    "description": "Concurrent download workers (default 4).",
                },
                "build_review_workspace": {
                    "type": "boolean",
                    "description": "Build a Review Hub workspace (`review_app.html`) automatically after download (default true).",
                },
            },
            "required": ["inventory_path"],
        },
    },
    {
        "name": "review_get_summary",
        "description": "Get live annotation progress from the active Review Hub (accepted, rejected, pending counts by sensor/split/class and drawn QGIS mask counts).",
        "parameters": {
            "type": "object",
            "properties": {
                "workspace_dir": {
                    "type": "string",
                    "description": "Optional review workspace directory (omit for active project review hub).",
                },
            },
            "required": [],
        },
    },
    {
        "name": "review_open_workspace",
        "description": "List discovered review workspaces or switch the geo-tools Studio Review tab to a specific review workspace directory.",
        "parameters": {
            "type": "object",
            "properties": {
                "workspace_dir": {
                    "type": "string",
                    "description": "Path to a review_workspace containing review_app.html to open in the Review panel (omit to only list available workspaces).",
                },
            },
            "required": [],
        },
    },
    {
        "name": "consolidation_inspect",
        "description": "Run a fast non-destructive readiness check on reviewed acquisition runs before dataset consolidation (returns accepted/rejected/pending counts and goal progress).",
        "parameters": {
            "type": "object",
            "properties": {
                "config_path": {
                    "type": "string",
                    "description": "Optional path to a consolidation_config.yaml file.",
                },
                "review_workspace": {
                    "type": "string",
                    "description": "Optional review workspace directory (defaults to active Review Hub workspace).",
                },
                "runs": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of acquisition run directories.",
                },
            },
            "required": [],
        },
    },
    {
        "name": "consolidation_run",
        "description": "Run dataset consolidation (dry-run audit by default, or full packaging, mask verification, split auditing, and ML manifest export).",
        "parameters": {
            "type": "object",
            "properties": {
                "dry_run": {
                    "type": "boolean",
                    "description": "If true (default), audit masks and splits without writing output files. Set false for full packaging.",
                },
                "config_path": {
                    "type": "string",
                    "description": "Optional path to consolidation_config.yaml.",
                },
                "review_workspace": {
                    "type": "string",
                    "description": "Optional review workspace directory.",
                },
                "runs": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional acquisition run directories.",
                },
                "output_dir": {
                    "type": "string",
                    "description": "Destination directory for the consolidated dataset.",
                },
                "layout": {
                    "type": "string",
                    "enum": ["dualstem", "by_split", "flat", "custom"],
                    "description": "Output directory layout preset.",
                },
                "link_mode": {
                    "type": "string",
                    "enum": ["hardlink", "symlink", "copy"],
                    "description": "How source imagery files are placed in output_dir.",
                },
                "split_strategy": {
                    "type": "string",
                    "enum": ["auto", "keep", "dualstem", "grouped_random", "single"],
                    "description": "Final split resolution strategy.",
                },
                "overwrite": {
                    "type": "boolean",
                    "description": "Allow writing into a non-empty output directory.",
                },
            },
            "required": [],
        },
    },
    {
        "name": "consolidation_get_audit",
        "description": "Read an existing consolidation_audit.json report from a consolidated dataset directory (or the latest consolidated output).",
        "parameters": {
            "type": "object",
            "properties": {
                "output_dir": {
                    "type": "string",
                    "description": "Consolidated dataset directory (omit to load the latest audit under consolidated/).",
                },
            },
            "required": [],
        },
    },
]


class GeoToolsBridgeClient:
  """Executes geo-tools actions via HTTP bridge (Docker mode) or local callable (in-process mode)."""

  def __init__(
      self,
      *,
      geotools_url: str = "http://127.0.0.1:8760",
      local_executor: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
      timeout_s: float = 300.0,
      session: requests.Session | None = None,
  ) -> None:
    self.geotools_url = geotools_url.rstrip("/")
    self._local_executor = local_executor
    self.timeout_s = float(timeout_s)
    self._session = session or requests.Session()

  def execute(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Executes `tool_name` with `arguments` and returns a JSON-safe dict."""
    if self._local_executor is not None:
      return self._local_executor(tool_name, arguments)

    url = f"{self.geotools_url}/api/studio/tools/execute"
    try:
      resp = self._session.post(
          url,
          json={"tool": tool_name, "arguments": arguments},
          timeout=self.timeout_s,
      )
      data = resp.json()
      if not isinstance(data, dict):
        return {"ok": False, "error": f"Invalid response from geo-tools bridge: {data}"}
      return data
    except requests.RequestException as exc:
      return {
          "ok": False,
          "error": f"Could not reach geo-tools host bridge at {url}: {exc}",
      }


def truncate_tool_output(result: dict[str, Any], max_chars: int = 8000) -> str:
  """Serializes a tool result cleanly while capping size for LLM context safety."""
  raw = json.dumps(result, ensure_ascii=False)
  if len(raw) <= max_chars:
    return raw
  return raw[:max_chars] + "... [truncated]"
