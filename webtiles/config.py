"""YAML configuration schema and loader for configurable web-tile datasets."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from webtiles.providers import TileProviderSpec, resolve_provider_spec

VALID_DTYPES = ("float32", "uint8")
VALID_RESAMPLINGS = ("bilinear", "cubic", "lanczos", "nearest")


@dataclass
class WebTileProviderConfig:
  """Per-provider acquisition settings (Google, Bing, OSM, or custom XYZ/Quadkey)."""

  provider_id: str
  enabled: bool = True
  style: str | None = None
  zoom: int | str = 17  # int or "auto"
  url_template: str | None = None
  subdomains: tuple[str, ...] | None = None
  display_name: str | None = None
  api_key: str | None = None
  headers: dict[str, str] = field(default_factory=dict)
  requests_per_second: float | None = None
  pause_every_n_requests: int = 0
  pause_seconds: float = 0.0
  max_retries: int = 4
  timeout_s: float = 30.0
  retry_wait_s: float = 5.0
  max_zoom: int | None = None

  def to_spec(self) -> TileProviderSpec:
    return resolve_provider_spec(
        self.provider_id,
        style=self.style,
        url_template=self.url_template,
        subdomains=self.subdomains,
        display_name=self.display_name,
        headers=self.headers or None,
        max_zoom=self.max_zoom,
        default_rps=self.requests_per_second,
    )


@dataclass
class WebTileInventoryConfig:
  """Input AOI inventory / vector source and deterministic spatial split settings."""

  inventory_gpkg: Path | None = None
  sampling_plan_gpkg: Path | None = None
  manifest_parquet: Path | None = None
  aoi_vector_path: Path | None = None
  positives_layer: str = "aoi_candidates"
  negatives_layer: str = "aoi_negatives"
  id_column: str | None = None
  split_ratios: dict[str, float] = field(
      default_factory=lambda: {"train": 0.70, "val": 0.15, "test": 0.15}
  )
  seed: int = 42
  max_aois: int | None = None
  include_negatives: bool = True
  subdivide_large_polygons: bool = False
  pair_providers_in_test: bool = True


@dataclass
class WebTileGridConfig:
  """Output spatial grid and resolution settings."""

  crs: str = "EPSG:10857"
  width_px: int = 1024
  height_px: int = 1024
  gsd_m: float | None = None  # If set with aoi_size_m or auto zoom, guides resolution
  resampling: str = "bilinear"


@dataclass
class WebTileExportConfig:
  """GeoTIFF radiometry, quality mask, and packaging settings."""

  dtype: str = "float32"  # "float32" ([0, 1] for DL/review) or "uint8" ([0, 255])
  compression: str = "DEFLATE"
  tiled: bool = True
  block_size: int = 256
  max_nodata_fraction: float = 0.01
  draw_polygon: bool = False
  polygon_color: str = "red"
  polygon_width: int = 3
  build_review_workspace: bool = True


@dataclass
class WebTileDatasetConfig:
  """Top-level configuration for planning and running a web-tile dataset build."""

  dataset_name: str = "WebTiles-Dataset"
  output_dir: Path = Path("webtiles/runs")
  tile_cache_dir: Path | None = None
  providers: list[WebTileProviderConfig] = field(default_factory=list)
  inventory: WebTileInventoryConfig = field(default_factory=WebTileInventoryConfig)
  grid: WebTileGridConfig = field(default_factory=WebTileGridConfig)
  export: WebTileExportConfig = field(default_factory=WebTileExportConfig)
  workers: int = 4
  tile_workers: int = 4
  resume: bool = True
  raw_dict: dict[str, Any] = field(default_factory=dict)

  def enabled_providers(self, filter_ids: list[str] | None = None) -> list[WebTileProviderConfig]:
    wanted = {str(p).strip().lower() for p in filter_ids} if filter_ids else None
    out: list[WebTileProviderConfig] = []
    for prov in self.providers:
      if not prov.enabled:
        continue
      spec = prov.to_spec()
      if wanted is not None and spec.provider_id not in wanted:
        continue
      out.append(prov)
    return out

  def config_sha256(self) -> str:
    canonical = json.dumps(self.to_snapshot_dict(), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

  def make_run_id(self, now_utc: datetime | None = None) -> str:
    ts = (now_utc or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    return f"webtiles_{ts}_{self.config_sha256()[:8]}"

  def validate(self) -> None:
    if self.export.dtype not in VALID_DTYPES:
      raise ValueError(f"Invalid export.dtype={self.export.dtype!r}; expected one of {VALID_DTYPES}.")
    if self.grid.resampling not in VALID_RESAMPLINGS:
      raise ValueError(
          f"Invalid grid.resampling={self.grid.resampling!r}; expected one of {VALID_RESAMPLINGS}."
      )
    if self.grid.width_px <= 0 or self.grid.height_px <= 0:
      raise ValueError("grid.width_px and grid.height_px must be positive integers.")
    if not self.providers:
      raise ValueError("At least one web-tile provider must be configured.")
    for prov in self.providers:
      prov.to_spec()
      if prov.zoom != "auto" and not isinstance(prov.zoom, int):
        raise ValueError(f"Provider {prov.provider_id!r} zoom must be int or 'auto', got {prov.zoom!r}.")

  def to_snapshot_dict(self) -> dict[str, Any]:
    return {
        "dataset_name": self.dataset_name,
        "output_dir": str(self.output_dir),
        "tile_cache_dir": str(self.tile_cache_dir) if self.tile_cache_dir else None,
        "workers": self.workers,
        "tile_workers": self.tile_workers,
        "resume": self.resume,
        "providers": [
            {
                "provider_id": p.provider_id,
                "enabled": p.enabled,
                "style": p.style,
                "zoom": p.zoom,
                "url_template": p.url_template,
                "subdomains": list(p.subdomains) if p.subdomains is not None else None,
                "display_name": p.display_name,
                "requests_per_second": p.requests_per_second,
                "pause_every_n_requests": p.pause_every_n_requests,
                "pause_seconds": p.pause_seconds,
                "max_retries": p.max_retries,
                "timeout_s": p.timeout_s,
                "retry_wait_s": p.retry_wait_s,
                "max_zoom": p.max_zoom,
            }
            for p in self.providers
        ],
        "inventory": {
            "inventory_gpkg": str(self.inventory.inventory_gpkg) if self.inventory.inventory_gpkg else None,
            "sampling_plan_gpkg": (
                str(self.inventory.sampling_plan_gpkg) if self.inventory.sampling_plan_gpkg else None
            ),
            "manifest_parquet": (
                str(self.inventory.manifest_parquet) if self.inventory.manifest_parquet else None
            ),
            "aoi_vector_path": (
                str(self.inventory.aoi_vector_path) if self.inventory.aoi_vector_path else None
            ),
            "positives_layer": self.inventory.positives_layer,
            "negatives_layer": self.inventory.negatives_layer,
            "id_column": self.inventory.id_column,
            "split_ratios": dict(self.inventory.split_ratios),
            "seed": self.inventory.seed,
            "max_aois": self.inventory.max_aois,
            "include_negatives": self.inventory.include_negatives,
            "subdivide_large_polygons": self.inventory.subdivide_large_polygons,
            "pair_providers_in_test": self.inventory.pair_providers_in_test,
        },
        "grid": {
            "crs": self.grid.crs,
            "width_px": self.grid.width_px,
            "height_px": self.grid.height_px,
            "gsd_m": self.grid.gsd_m,
            "resampling": self.grid.resampling,
        },
        "export": {
            "dtype": self.export.dtype,
            "compression": self.export.compression,
            "tiled": self.export.tiled,
            "block_size": self.export.block_size,
            "max_nodata_fraction": self.export.max_nodata_fraction,
            "draw_polygon": self.export.draw_polygon,
            "polygon_color": self.export.polygon_color,
            "polygon_width": self.export.polygon_width,
            "build_review_workspace": self.export.build_review_workspace,
        },
    }


def _resolve_opt_path(raw: Any, base_dir: Path) -> Path | None:
  if raw is None or str(raw).strip() == "":
    return None
  p = Path(str(raw)).expanduser()
  return p.resolve() if p.is_absolute() else (base_dir / p).resolve()


def load_webtiles_config(path: Path) -> WebTileDatasetConfig:
  """Loads and validates a `WebTileDatasetConfig` from YAML."""
  cfg_path = path.expanduser().resolve()
  base_dir = cfg_path.parent
  raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}

  inv_raw = raw.get("inventory") or {}
  inv_cfg = WebTileInventoryConfig(
      inventory_gpkg=_resolve_opt_path(inv_raw.get("inventory_gpkg"), base_dir),
      sampling_plan_gpkg=_resolve_opt_path(inv_raw.get("sampling_plan_gpkg"), base_dir),
      manifest_parquet=_resolve_opt_path(inv_raw.get("manifest_parquet"), base_dir),
      aoi_vector_path=_resolve_opt_path(inv_raw.get("aoi_vector_path"), base_dir),
      positives_layer=str(inv_raw.get("positives_layer") or "aoi_candidates"),
      negatives_layer=str(inv_raw.get("negatives_layer") or "aoi_negatives"),
      id_column=inv_raw.get("id_column") or None,
      split_ratios=dict(inv_raw.get("split_ratios") or {"train": 0.70, "val": 0.15, "test": 0.15}),
      seed=int(inv_raw.get("seed", 42)),
      max_aois=int(inv_raw["max_aois"]) if inv_raw.get("max_aois") is not None else None,
      include_negatives=bool(inv_raw.get("include_negatives", True)),
      subdivide_large_polygons=bool(inv_raw.get("subdivide_large_polygons", False)),
      pair_providers_in_test=bool(inv_raw.get("pair_providers_in_test", True)),
  )

  grid_raw = raw.get("grid") or {}
  grid_cfg = WebTileGridConfig(
      crs=str(grid_raw.get("crs") or "EPSG:10857"),
      width_px=int(grid_raw.get("width_px", 1024)),
      height_px=int(grid_raw.get("height_px", 1024)),
      gsd_m=float(grid_raw["gsd_m"]) if grid_raw.get("gsd_m") is not None else None,
      resampling=str(grid_raw.get("resampling") or "bilinear").lower(),
  )

  exp_raw = raw.get("export") or {}
  exp_cfg = WebTileExportConfig(
      dtype=str(exp_raw.get("dtype") or "float32").lower(),
      compression=str(exp_raw.get("compression") or "DEFLATE"),
      tiled=bool(exp_raw.get("tiled", True)),
      block_size=int(exp_raw.get("block_size", 256)),
      max_nodata_fraction=float(exp_raw.get("max_nodata_fraction", 0.01)),
      draw_polygon=bool(exp_raw.get("draw_polygon", False)),
      polygon_color=str(exp_raw.get("polygon_color") or "red"),
      polygon_width=int(exp_raw.get("polygon_width", 3)),
      build_review_workspace=bool(exp_raw.get("build_review_workspace", True)),
  )

  providers: list[WebTileProviderConfig] = []
  for p_raw in raw.get("providers") or []:
    if isinstance(p_raw, str):
      providers.append(WebTileProviderConfig(provider_id=p_raw))
      continue
    if not isinstance(p_raw, dict):
      continue
    zoom_val = p_raw.get("zoom", 17)
    zoom_norm: int | str = "auto" if str(zoom_val).strip().lower() == "auto" else int(zoom_val)
    subs = p_raw.get("subdomains")
    providers.append(
        WebTileProviderConfig(
            provider_id=str(p_raw["provider_id"]),
            enabled=bool(p_raw.get("enabled", True)),
            style=p_raw.get("style") or None,
            zoom=zoom_norm,
            url_template=p_raw.get("url_template") or None,
            subdomains=tuple(subs) if subs is not None else None,
            display_name=p_raw.get("display_name") or None,
            api_key=p_raw.get("api_key") or None,
            headers=dict(p_raw.get("headers") or {}),
            requests_per_second=(
                float(p_raw["requests_per_second"])
                if p_raw.get("requests_per_second") is not None
                else None
            ),
            pause_every_n_requests=int(p_raw.get("pause_every_n_requests", 0)),
            pause_seconds=float(p_raw.get("pause_seconds", 0.0)),
            max_retries=int(p_raw.get("max_retries", 4)),
            timeout_s=float(p_raw.get("timeout_s", 30.0)),
            retry_wait_s=float(p_raw.get("retry_wait_s", 5.0)),
            max_zoom=int(p_raw["max_zoom"]) if p_raw.get("max_zoom") is not None else None,
        )
    )

  exec_raw = raw.get("execution") or {}
  out_dir = _resolve_opt_path(raw.get("output_dir"), base_dir) or (base_dir / "webtiles_runs").resolve()
  cache_dir = _resolve_opt_path(raw.get("tile_cache_dir"), base_dir)

  cfg = WebTileDatasetConfig(
      dataset_name=str(raw.get("dataset_name") or "WebTiles-Dataset"),
      output_dir=out_dir,
      tile_cache_dir=cache_dir,
      providers=providers,
      inventory=inv_cfg,
      grid=grid_cfg,
      export=exp_cfg,
      workers=int(exec_raw.get("workers", raw.get("workers", 4))),
      tile_workers=int(exec_raw.get("tile_workers", raw.get("tile_workers", 4))),
      resume=bool(exec_raw.get("resume", raw.get("resume", True))),
      raw_dict=raw,
  )
  cfg.validate()
  return cfg


def save_default_webtiles_config(
    output_path: Path,
    *,
    inventory_gpkg: str = "../inventory/metadata/inventory.gpkg",
    sampling_plan_gpkg: str | None = "../inventory/metadata/sampling/sampling_plan.gpkg",
    output_dir: str = "webtiles/runs",
    tile_cache_dir: str = "webtiles/tile_cache",
) -> Path:
  """Writes a clean, documented `webtiles_config.yaml` template."""
  out = output_path.expanduser().resolve()
  out.parent.mkdir(parents=True, exist_ok=True)
  payload: dict[str, Any] = {
      "dataset_name": "WebTiles-CrossSource",
      "output_dir": output_dir,
      "tile_cache_dir": tile_cache_dir,
      "inventory": {
          "sampling_plan_gpkg": sampling_plan_gpkg,
          "inventory_gpkg": inventory_gpkg,
          "positives_layer": "aoi_candidates",
          "negatives_layer": "aoi_negatives",
          "split_ratios": {"train": 0.70, "val": 0.15, "test": 0.15},
          "seed": 42,
          "max_aois": None,
          "include_negatives": True,
          "subdivide_large_polygons": False,
          "pair_providers_in_test": True,
      },
      "providers": [
          {
              "provider_id": "google",
              "enabled": True,
              "style": "satellite",
              "zoom": 17,
              "requests_per_second": 8.0,
              "max_retries": 4,
              "timeout_s": 30.0,
          },
          {
              "provider_id": "bing",
              "enabled": True,
              "style": "aerial",
              "zoom": 17,
              "requests_per_second": 8.0,
              "max_retries": 4,
              "timeout_s": 30.0,
          },
          {
              "provider_id": "osm",
              "enabled": True,
              "style": "standard",
              "zoom": 16,
              "requests_per_second": 2.0,
              "max_retries": 4,
              "timeout_s": 30.0,
          },
      ],
      "grid": {
          "crs": "EPSG:10857",
          "width_px": 1024,
          "height_px": 1024,
          "gsd_m": None,
          "resampling": "bilinear",
      },
      "export": {
          "dtype": "float32",
          "compression": "DEFLATE",
          "tiled": True,
          "block_size": 256,
          "max_nodata_fraction": 0.01,
          "draw_polygon": False,
          "build_review_workspace": True,
      },
      "execution": {
          "workers": 4,
          "tile_workers": 4,
          "resume": True,
      },
  }
  out.write_text(yaml.safe_dump(payload, sort_keys=False, allow_unicode=True), encoding="utf-8")
  return out
