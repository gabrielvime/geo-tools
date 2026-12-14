"""Configurable, satellite-agnostic inventory schema and presets.

Defines portable YAML/JSON configuration dataclasses for building geographic
inventories from arbitrary polygon, point, or raster sources with flexible
filtering, metadata autofill, projection/grid control, split organization,
and satellite-agnostic sensor assignment.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

VALID_SOURCE_KINDS = ("auto", "vector", "raster")
VALID_SOURCE_ROLES = ("positive", "negative", "boundary", "custom")
VALID_AOI_MODES = ("grid", "direct_geometry", "bounding_box")
VALID_ORG_MODES = ("single", "train_val_test", "custom")
VALID_LAYER_LAYOUTS = ("unified", "by_split", "by_sensor", "by_split_and_sensor")
VALID_SENSOR_STRATEGIES = ("split_proportion", "paired_test", "duplicate_all")
VALID_FILTER_OPS = (
    "eq",
    "neq",
    "in",
    "not_in",
    "contains",
    "gt",
    "gte",
    "lt",
    "lte",
    "notna",
    "isna",
    "exclude_file",
    "include_file",
)
VALID_FILTER_MODES = ("drop", "tag_excluded")

PROJECTION_PRESETS: tuple[dict[str, str], ...] = (
    {
        "crs": "EPSG:10857",
        "name": "SIRGAS 2000 / Brazil Albers (Equal-Area, meters)",
        "unit": "m",
    },
    {
        "crs": "EPSG:3857",
        "name": "WGS 84 / Pseudo-Mercator (Web Tiles, meters)",
        "unit": "m",
    },
    {
        "crs": "EPSG:4326",
        "name": "WGS 84 (Geographic lon/lat, degrees)",
        "unit": "deg",
    },
    {
        "crs": "EPSG:5880",
        "name": "SIRGAS 2000 / Brazil Polyconic (meters)",
        "unit": "m",
    },
    {
        "crs": "EPSG:31981",
        "name": "SIRGAS 2000 / UTM Zone 21S (meters)",
        "unit": "m",
    },
    {
        "crs": "EPSG:31982",
        "name": "SIRGAS 2000 / UTM Zone 22S (meters)",
        "unit": "m",
    },
    {
        "crs": "EPSG:32721",
        "name": "WGS 84 / UTM Zone 21S (meters)",
        "unit": "m",
    },
    {
        "crs": "EPSG:32722",
        "name": "WGS 84 / UTM Zone 22S (meters)",
        "unit": "m",
    },
)

SENSOR_PRESETS: dict[str, dict[str, Any]] = {
    "cbers": {
        "sensor_id": "cbers",
        "display_name": "CBERS-4A / WPM",
        "resolution_m": 2.0,
        "bands": ["R", "G", "B", "NIR"],
        "description": "INPE CBERS-4A WPM pansharpened 4-band imagery (2 m)",
    },
    "sentinel": {
        "sensor_id": "sentinel",
        "display_name": "Sentinel-2 / MSI L2A",
        "resolution_m": 10.0,
        "bands": ["R", "G", "B", "NIR", "SWIR16", "SWIR22"],
        "description": "Copernicus Sentinel-2 MSI Level-2A 6-band imagery (10 m)",
    },
    "landsat": {
        "sensor_id": "landsat",
        "display_name": "Landsat 8/9 OLI",
        "resolution_m": 30.0,
        "bands": ["R", "G", "B", "NIR", "SWIR1", "SWIR2"],
        "description": "USGS/NASA Landsat 8/9 OLI multispectral imagery (30 m)",
    },
    "planet": {
        "sensor_id": "planet",
        "display_name": "PlanetScope",
        "resolution_m": 3.0,
        "bands": ["R", "G", "B", "NIR"],
        "description": "PlanetScope 4-band high-cadence imagery (3 m)",
    },
    "google": {
        "sensor_id": "google",
        "display_name": "Google Satellite Web-Tiles",
        "resolution_m": 1.0,
        "bands": ["R", "G", "B"],
        "description": "Google XYZ web-tile RGB imagery",
    },
    "bing": {
        "sensor_id": "bing",
        "display_name": "Bing Aerial Web-Tiles",
        "resolution_m": 1.0,
        "bands": ["R", "G", "B"],
        "description": "Microsoft Bing Quadkey web-tile RGB imagery",
    },
    "osm": {
        "sensor_id": "osm",
        "display_name": "OpenStreetMap Web-Tiles",
        "resolution_m": 1.0,
        "bands": ["R", "G", "B"],
        "description": "OpenStreetMap XYZ cartographic web-tiles",
    },
}

AUTOFILL_GENERATORS: tuple[dict[str, str], ...] = (
    {
        "generator": "aoi_id",
        "default_column": "aoi_id",
        "description": "Deterministic AOI identifier (grid row/col or sequential)",
    },
    {
        "generator": "source_name",
        "default_column": "source_name",
        "description": "Configured source label(s) backing each AOI",
    },
    {
        "generator": "source_file",
        "default_column": "source_file",
        "description": "Originating source filename(s)",
    },
    {
        "generator": "class_label",
        "default_column": "class_label",
        "description": "Assigned class label (e.g. positive, negative, custom)",
    },
    {
        "generator": "geometry_type",
        "default_column": "source_geom_type",
        "description": "Original input geometry type (Polygon, Point, Raster)",
    },
    {
        "generator": "crs",
        "default_column": "crs",
        "description": "Target coordinate reference system",
    },
    {
        "generator": "area_ha",
        "default_column": "area_ha",
        "description": "AOI area in hectares",
    },
    {
        "generator": "area_km2",
        "default_column": "area_km2",
        "description": "AOI area in square kilometers",
    },
    {
        "generator": "centroid_x",
        "default_column": "centroid_x",
        "description": "AOI centroid X coordinate in target CRS",
    },
    {
        "generator": "centroid_y",
        "default_column": "centroid_y",
        "description": "AOI centroid Y coordinate in target CRS",
    },
    {
        "generator": "centroid_lon",
        "default_column": "centroid_lon",
        "description": "AOI centroid longitude in WGS 84 (EPSG:4326)",
    },
    {
        "generator": "centroid_lat",
        "default_column": "centroid_lat",
        "description": "AOI centroid latitude in WGS 84 (EPSG:4326)",
    },
    {
        "generator": "bounds",
        "default_column": "bounds_str",
        "description": "AOI bounding box (minx,miny,maxx,maxy) in target CRS",
    },
    {
        "generator": "grid_row",
        "default_column": "row",
        "description": "Spatial grid row index (grid mode)",
    },
    {
        "generator": "grid_col",
        "default_column": "col",
        "description": "Spatial grid column index (grid mode)",
    },
    {
        "generator": "block_id",
        "default_column": "block_id",
        "description": "Spatial block identifier for anti-leakage grouping",
    },
    {
        "generator": "group_id",
        "default_column": "group_id",
        "description": "Indivisible spatial group identifier",
    },
    {
        "generator": "created_at_utc",
        "default_column": "created_at_utc",
        "description": "ISO-8601 UTC inventory creation timestamp",
    },
    {
        "generator": "constant",
        "default_column": "selection_status",
        "description": "Static constant value (e.g. candidate, v1.0)",
    },
    {
        "generator": "template",
        "default_column": "custom_tag",
        "description": "Format string referencing other columns, e.g. '{class_label}_{split}'",
    },
    {
        "generator": "copy_column",
        "default_column": "copied_field",
        "description": "Copy an existing source column with optional fallback value",
    },
)

VALID_AUTOFILL_GENERATORS = frozenset(g["generator"] for g in AUTOFILL_GENERATORS)


def _to_portable_path(path: Path, base_dir: Path) -> str:
  """Formats `path` relative to `base_dir` when portable, else absolute."""
  try:
    rel = os.path.relpath(path.expanduser().resolve(), base_dir.expanduser().resolve())
    return rel
  except ValueError:
    return str(path)


def _resolve_path(raw: str | Path, base_dir: Path) -> Path:
  """Resolves a relative or absolute path against `base_dir`."""
  candidate = Path(raw).expanduser()
  if candidate.is_absolute():
    return candidate.resolve()
  return (base_dir / candidate).resolve()


@dataclass
class FeatureFilterConfig:
  """Declarative attribute filter applied to a vector source layer."""

  column: str
  op: str = "eq"
  value: Any = None
  mode: str = "drop"
  exclusion_reason: str = "FILTERED_OUT"

  def validate(self) -> None:
    if not self.column.strip():
      raise ValueError("FeatureFilterConfig.column must be non-empty.")
    if self.op not in VALID_FILTER_OPS:
      raise ValueError(f"Unsupported filter op={self.op!r}; expected one of {VALID_FILTER_OPS}.")
    if self.mode not in VALID_FILTER_MODES:
      raise ValueError(
          f"Unsupported filter mode={self.mode!r}; expected one of {VALID_FILTER_MODES}."
      )

  def to_dict(self) -> dict[str, Any]:
    return {
        "column": self.column,
        "op": self.op,
        "value": self.value,
        "mode": self.mode,
        "exclusion_reason": self.exclusion_reason,
    }

  @classmethod
  def from_dict(cls, data: dict[str, Any]) -> FeatureFilterConfig:
    return cls(
        column=str(data["column"]),
        op=str(data.get("op", "eq")).strip().lower(),
        value=data.get("value"),
        mode=str(data.get("mode", "drop")).strip().lower(),
        exclusion_reason=str(data.get("exclusion_reason", "FILTERED_OUT")),
    )


@dataclass
class SourceLayerConfig:
  """Single geospatial input file (polygons, points, lines, or raster)."""

  name: str
  path: Path
  kind: str = "auto"
  role: str = "positive"
  class_label: str = "positive"
  priority: int = 10
  layer: str | None = None
  encoding: str | None = None
  group_by_column: str | None = None
  keep_columns: list[str] | None = None
  column_renames: dict[str, str] = field(default_factory=dict)
  filters: list[FeatureFilterConfig] = field(default_factory=list)
  raster_min_value: float = 0.0
  enabled: bool = True

  def validate(self) -> None:
    if not self.name.strip():
      raise ValueError("SourceLayerConfig.name must be non-empty.")
    if self.kind not in VALID_SOURCE_KINDS:
      raise ValueError(f"Invalid source kind={self.kind!r}; expected {VALID_SOURCE_KINDS}.")
    if self.role not in VALID_SOURCE_ROLES:
      raise ValueError(f"Invalid source role={self.role!r}; expected {VALID_SOURCE_ROLES}.")
    for flt in self.filters:
      flt.validate()

  def to_dict(self, base_dir: Path | None = None) -> dict[str, Any]:
    path_str = _to_portable_path(self.path, base_dir) if base_dir else str(self.path)
    return {
        "name": self.name,
        "path": path_str,
        "kind": self.kind,
        "role": self.role,
        "class_label": self.class_label,
        "priority": self.priority,
        "layer": self.layer,
        "encoding": self.encoding,
        "group_by_column": self.group_by_column,
        "keep_columns": self.keep_columns,
        "column_renames": dict(self.column_renames),
        "filters": [f.to_dict() for f in self.filters],
        "raster_min_value": self.raster_min_value,
        "enabled": self.enabled,
    }

  @classmethod
  def from_dict(cls, data: dict[str, Any], base_dir: Path) -> SourceLayerConfig:
    role = str(data.get("role", "positive")).strip().lower()
    default_label = "negative" if role == "negative" else ("boundary" if role == "boundary" else role)
    raw_keep = data.get("keep_columns")
    keep_cols = [str(c) for c in raw_keep] if isinstance(raw_keep, list) else None
    raw_renames = data.get("column_renames") or {}
    raw_filters = data.get("filters") or []
    return cls(
        name=str(data["name"]).strip(),
        path=_resolve_path(data["path"], base_dir),
        kind=str(data.get("kind", "auto")).strip().lower(),
        role=role,
        class_label=str(data.get("class_label") or default_label).strip(),
        priority=int(data.get("priority", 20 if role == "negative" else 10)),
        layer=str(data["layer"]).strip() if data.get("layer") else None,
        encoding=str(data["encoding"]).strip() if data.get("encoding") else None,
        group_by_column=(
            str(data["group_by_column"]).strip() if data.get("group_by_column") else None
        ),
        keep_columns=keep_cols,
        column_renames={str(k): str(v) for k, v in raw_renames.items()},
        filters=[FeatureFilterConfig.from_dict(f) for f in raw_filters],
        raster_min_value=float(data.get("raster_min_value", 0.0)),
        enabled=bool(data.get("enabled", True)),
    )


@dataclass
class ProjectionConfig:
  """Target CRS, AOI construction mode, and spatial grid parameters."""

  crs: str = "EPSG:10857"
  aoi_mode: str = "grid"
  cell_size_m: float = 3840.0
  origin_x: float = 0.0
  origin_y: float = 0.0
  quadtree_depth: int = 6
  block_cells_per_side: int = 8
  point_buffer_m: float = 1920.0
  clip_to_boundary: bool = False
  id_prefix: str = "AOI"

  def validate(self) -> None:
    if not self.crs.strip():
      raise ValueError("ProjectionConfig.crs must be non-empty.")
    if self.aoi_mode not in VALID_AOI_MODES:
      raise ValueError(
          f"Invalid aoi_mode={self.aoi_mode!r}; expected one of {VALID_AOI_MODES}."
      )
    if self.cell_size_m <= 0.0:
      raise ValueError(f"cell_size_m must be positive, got {self.cell_size_m}.")
    if self.block_cells_per_side < 1:
      raise ValueError("block_cells_per_side must be >= 1.")
    if self.point_buffer_m <= 0.0:
      raise ValueError(f"point_buffer_m must be positive, got {self.point_buffer_m}.")

  def to_dict(self) -> dict[str, Any]:
    return {
        "crs": self.crs,
        "aoi_mode": self.aoi_mode,
        "cell_size_m": self.cell_size_m,
        "origin_x": self.origin_x,
        "origin_y": self.origin_y,
        "quadtree_depth": self.quadtree_depth,
        "block_cells_per_side": self.block_cells_per_side,
        "point_buffer_m": self.point_buffer_m,
        "clip_to_boundary": self.clip_to_boundary,
        "id_prefix": self.id_prefix,
    }

  @classmethod
  def from_dict(cls, data: dict[str, Any] | None) -> ProjectionConfig:
    raw = data or {}
    return cls(
        crs=str(raw.get("crs", "EPSG:10857")).strip(),
        aoi_mode=str(raw.get("aoi_mode", "grid")).strip().lower(),
        cell_size_m=float(raw.get("cell_size_m", 3840.0)),
        origin_x=float(raw.get("origin_x", 0.0)),
        origin_y=float(raw.get("origin_y", 0.0)),
        quadtree_depth=int(raw.get("quadtree_depth", 6)),
        block_cells_per_side=int(raw.get("block_cells_per_side", 8)),
        point_buffer_m=float(raw.get("point_buffer_m", 1920.0)),
        clip_to_boundary=bool(raw.get("clip_to_boundary", False)),
        id_prefix=str(raw.get("id_prefix", "AOI")).strip() or "AOI",
    )


@dataclass
class AutofillRuleConfig:
  """Rule for automatically populating or creating an AOI metadata column."""

  column: str
  generator: str
  value: Any = None
  source_column: str | None = None
  only_if_missing: bool = False

  def validate(self) -> None:
    if not self.column.strip():
      raise ValueError("AutofillRuleConfig.column must be non-empty.")
    if self.generator not in VALID_AUTOFILL_GENERATORS:
      raise ValueError(
          f"Unsupported autofill generator={self.generator!r}; "
          f"expected one of {sorted(VALID_AUTOFILL_GENERATORS)}."
      )

  def to_dict(self) -> dict[str, Any]:
    return {
        "column": self.column,
        "generator": self.generator,
        "value": self.value,
        "source_column": self.source_column,
        "only_if_missing": self.only_if_missing,
    }

  @classmethod
  def from_dict(cls, data: dict[str, Any]) -> AutofillRuleConfig:
    return cls(
        column=str(data["column"]).strip(),
        generator=str(data["generator"]).strip().lower(),
        value=data.get("value"),
        source_column=(
            str(data["source_column"]).strip() if data.get("source_column") else None
        ),
        only_if_missing=bool(data.get("only_if_missing", False)),
    )


@dataclass
class MetadataConfig:
  """Controls which source metadata columns are preserved and autofilled."""

  carry_source_columns: list[str] = field(default_factory=list)
  carry_all_source_columns: bool = False
  autofill_rules: list[AutofillRuleConfig] = field(default_factory=list)
  extra_constants: dict[str, Any] = field(default_factory=dict)

  def validate(self) -> None:
    for rule in self.autofill_rules:
      rule.validate()

  def to_dict(self) -> dict[str, Any]:
    return {
        "carry_source_columns": list(self.carry_source_columns),
        "carry_all_source_columns": self.carry_all_source_columns,
        "autofill_rules": [r.to_dict() for r in self.autofill_rules],
        "extra_constants": dict(self.extra_constants),
    }

  @classmethod
  def from_dict(cls, data: dict[str, Any] | None) -> MetadataConfig:
    raw = data or {}
    return cls(
        carry_source_columns=[str(c) for c in (raw.get("carry_source_columns") or [])],
        carry_all_source_columns=bool(raw.get("carry_all_source_columns", False)),
        autofill_rules=[
            AutofillRuleConfig.from_dict(r) for r in (raw.get("autofill_rules") or [])
        ],
        extra_constants=dict(raw.get("extra_constants") or {}),
    )


@dataclass
class OrganizationConfig:
  """Split organization, spatial anti-leakage grouping, and layer layout."""

  mode: str = "train_val_test"
  enabled_splits: list[str] = field(default_factory=lambda: ["train", "val", "test"])
  split_ratios: dict[str, float] = field(
      default_factory=lambda: {"train": 0.70, "val": 0.15, "test": 0.15}
  )
  split_by_column: str | None = None
  spatial_group_exclusive: bool = True
  min_distance_m: float = 2000.0
  stratify_by: str | None = "class_label"
  seed: int = 42
  layer_layout: str = "unified"

  def validate(self) -> None:
    if self.mode not in VALID_ORG_MODES:
      raise ValueError(f"Invalid organization mode={self.mode!r}; expected {VALID_ORG_MODES}.")
    if self.layer_layout not in VALID_LAYER_LAYOUTS:
      raise ValueError(
          f"Invalid layer_layout={self.layer_layout!r}; expected {VALID_LAYER_LAYOUTS}."
      )
    if self.min_distance_m < 0.0:
      raise ValueError(f"min_distance_m must be >= 0, got {self.min_distance_m}.")
    if self.mode in ("train_val_test", "custom") and not self.split_by_column:
      active = [s for s in self.enabled_splits if s.strip()]
      if not active:
        raise ValueError("At least one split must be enabled when mode != 'single'.")
      total_weight = sum(float(self.split_ratios.get(s, 0.0)) for s in active)
      if total_weight <= 0.0:
        raise ValueError("Sum of split_ratios for enabled splits must be > 0.")

  def to_dict(self) -> dict[str, Any]:
    return {
        "mode": self.mode,
        "enabled_splits": list(self.enabled_splits),
        "split_ratios": {str(k): float(v) for k, v in self.split_ratios.items()},
        "split_by_column": self.split_by_column,
        "spatial_group_exclusive": self.spatial_group_exclusive,
        "min_distance_m": self.min_distance_m,
        "stratify_by": self.stratify_by,
        "seed": self.seed,
        "layer_layout": self.layer_layout,
    }

  @classmethod
  def from_dict(cls, data: dict[str, Any] | None) -> OrganizationConfig:
    raw = data or {}
    mode = str(raw.get("mode", "train_val_test")).strip().lower()
    default_splits = ["all"] if mode == "single" else ["train", "val", "test"]
    enabled = [str(s).strip() for s in (raw.get("enabled_splits") or default_splits) if str(s).strip()]
    ratios_raw = raw.get("split_ratios")
    if isinstance(ratios_raw, dict) and ratios_raw:
      ratios = {str(k): float(v) for k, v in ratios_raw.items()}
    else:
      ratios = (
          {"all": 1.0}
          if mode == "single"
          else {s: round(1.0 / max(1, len(enabled)), 4) for s in enabled}
      )
    return cls(
        mode=mode,
        enabled_splits=enabled,
        split_ratios=ratios,
        split_by_column=(
            str(raw["split_by_column"]).strip() if raw.get("split_by_column") else None
        ),
        spatial_group_exclusive=bool(raw.get("spatial_group_exclusive", True)),
        min_distance_m=float(raw.get("min_distance_m", 2000.0)),
        stratify_by=(
            str(raw["stratify_by"]).strip()
            if raw.get("stratify_by") is not None and str(raw.get("stratify_by")).strip()
            else None
        ),
        seed=int(raw.get("seed", 42)),
        layer_layout=str(raw.get("layer_layout", "unified")).strip().lower(),
    )


@dataclass
class SensorProfileConfig:
  """Satellite-agnostic sensor target profile for downstream acquisition."""

  sensor_id: str
  display_name: str = ""
  weight: float = 1.0
  resolution_m: float | None = None
  bands: list[str] = field(default_factory=list)
  metadata: dict[str, Any] = field(default_factory=dict)

  def __post_init__(self) -> None:
    preset = SENSOR_PRESETS.get(self.sensor_id.strip().lower())
    if preset:
      if not self.display_name:
        self.display_name = str(preset["display_name"])
      if self.resolution_m is None:
        self.resolution_m = float(preset["resolution_m"])
      if not self.bands:
        self.bands = list(preset["bands"])
    elif not self.display_name:
      self.display_name = self.sensor_id

  def validate(self) -> None:
    if not self.sensor_id.strip():
      raise ValueError("SensorProfileConfig.sensor_id must be non-empty.")
    if self.weight <= 0.0:
      raise ValueError(f"Sensor weight must be > 0 for {self.sensor_id!r}, got {self.weight}.")

  def to_dict(self) -> dict[str, Any]:
    return {
        "sensor_id": self.sensor_id,
        "display_name": self.display_name,
        "weight": self.weight,
        "resolution_m": self.resolution_m,
        "bands": list(self.bands),
        "metadata": dict(self.metadata),
    }

  @classmethod
  def from_dict(cls, data: dict[str, Any] | str) -> SensorProfileConfig:
    if isinstance(data, str):
      return cls(sensor_id=data.strip().lower())
    return cls(
        sensor_id=str(data["sensor_id"]).strip().lower(),
        display_name=str(data.get("display_name", "")).strip(),
        weight=float(data.get("weight", 1.0)),
        resolution_m=(
            float(data["resolution_m"]) if data.get("resolution_m") is not None else None
        ),
        bands=[str(b) for b in (data.get("bands") or [])],
        metadata=dict(data.get("metadata") or {}),
    )


@dataclass
class SensorAssignmentConfig:
  """Satellite-agnostic sensor allocation rules (zero imagery download)."""

  enabled: bool = False
  profiles: list[SensorProfileConfig] = field(default_factory=list)
  strategy: str = "split_proportion"
  paired_splits: list[str] = field(default_factory=lambda: ["test"])
  paired_fraction: float = 1.0

  def validate(self) -> None:
    if self.strategy not in VALID_SENSOR_STRATEGIES:
      raise ValueError(
          f"Invalid sensor strategy={self.strategy!r}; expected {VALID_SENSOR_STRATEGIES}."
      )
    if not (0.0 <= self.paired_fraction <= 1.0):
      raise ValueError(f"paired_fraction must be in [0, 1], got {self.paired_fraction}.")
    if self.enabled:
      if not self.profiles:
        raise ValueError("At least one sensor profile is required when sensors.enabled is True.")
      seen: set[str] = set()
      for prof in self.profiles:
        prof.validate()
        if prof.sensor_id in seen:
          raise ValueError(f"Duplicate sensor_id in sensor profiles: {prof.sensor_id!r}")
        seen.add(prof.sensor_id)

  def to_dict(self) -> dict[str, Any]:
    return {
        "enabled": self.enabled,
        "profiles": [p.to_dict() for p in self.profiles],
        "strategy": self.strategy,
        "paired_splits": list(self.paired_splits),
        "paired_fraction": self.paired_fraction,
    }

  @classmethod
  def from_dict(cls, data: dict[str, Any] | None) -> SensorAssignmentConfig:
    raw = data or {}
    profiles = [SensorProfileConfig.from_dict(p) for p in (raw.get("profiles") or [])]
    return cls(
        enabled=bool(raw.get("enabled", bool(profiles))),
        profiles=profiles,
        strategy=str(raw.get("strategy", "split_proportion")).strip().lower(),
        paired_splits=[str(s).strip() for s in (raw.get("paired_splits") or ["test"])],
        paired_fraction=float(raw.get("paired_fraction", 1.0)),
    )


@dataclass
class ModularInventoryConfig:
  """Top-level configuration for the modular, satellite-agnostic inventory builder."""

  name: str = "custom_inventory"
  version: str = "1.0"
  description: str = ""
  output_dir: Path = field(default_factory=lambda: Path("inventory_output").resolve())
  output_gpkg_name: str = "inventory.gpkg"
  export_formats: list[str] = field(default_factory=lambda: ["gpkg", "parquet", "csv"])
  sources: list[SourceLayerConfig] = field(default_factory=list)
  projection: ProjectionConfig = field(default_factory=ProjectionConfig)
  metadata: MetadataConfig = field(default_factory=MetadataConfig)
  organization: OrganizationConfig = field(default_factory=OrganizationConfig)
  sensors: SensorAssignmentConfig = field(default_factory=SensorAssignmentConfig)
  config_dir: Path = field(default_factory=lambda: Path.cwd())

  @property
  def output_gpkg_path(self) -> Path:
    return self.output_dir / self.output_gpkg_name

  def validate(self) -> None:
    if not self.name.strip():
      raise ValueError("Inventory name must be non-empty.")
    enabled_sources = [s for s in self.sources if s.enabled and s.role != "boundary"]
    if not enabled_sources:
      raise ValueError("At least one enabled non-boundary source layer is required.")
    seen_names: set[str] = set()
    for src in self.sources:
      src.validate()
      if src.name in seen_names:
        raise ValueError(f"Duplicate source layer name: {src.name!r}")
      seen_names.add(src.name)
    self.projection.validate()
    self.metadata.validate()
    self.organization.validate()
    self.sensors.validate()

  def to_dict(self, base_dir: Path | None = None) -> dict[str, Any]:
    ref_dir = base_dir or self.config_dir
    return {
        "schema_version": "modular_v1",
        "inventory": {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "output_dir": _to_portable_path(self.output_dir, ref_dir),
            "output_gpkg_name": self.output_gpkg_name,
            "export_formats": list(self.export_formats),
        },
        "sources": [s.to_dict(ref_dir) for s in self.sources],
        "projection": self.projection.to_dict(),
        "metadata": self.metadata.to_dict(),
        "organization": self.organization.to_dict(),
        "sensors": self.sensors.to_dict(),
    }

  @classmethod
  def from_dict(cls, raw: dict[str, Any], base_dir: Path) -> ModularInventoryConfig:
    inv = raw.get("inventory") or raw.get("dataset") or {}
    out_raw = inv.get("output_dir", "inventory_output")
    formats = [str(f).strip().lower() for f in (inv.get("export_formats") or ["gpkg", "parquet", "csv"])]
    return cls(
        name=str(inv.get("name", "custom_inventory")).strip(),
        version=str(inv.get("version", "1.0")).strip(),
        description=str(inv.get("description", "")).strip(),
        output_dir=_resolve_path(out_raw, base_dir),
        output_gpkg_name=str(inv.get("output_gpkg_name", "inventory.gpkg")).strip(),
        export_formats=formats,
        sources=[SourceLayerConfig.from_dict(s, base_dir) for s in (raw.get("sources") or [])],
        projection=ProjectionConfig.from_dict(raw.get("projection")),
        metadata=MetadataConfig.from_dict(raw.get("metadata")),
        organization=OrganizationConfig.from_dict(raw.get("organization")),
        sensors=SensorAssignmentConfig.from_dict(raw.get("sensors")),
        config_dir=base_dir,
    )


def is_modular_config_dict(raw: dict[str, Any]) -> bool:
  """Returns True when `raw` matches the modular inventory YAML/JSON format."""
  if not isinstance(raw, dict):
    return False
  if raw.get("schema_version") == "modular_v1":
    return True
  return isinstance(raw.get("sources"), list)


def load_modular_config(config_path: str | Path) -> ModularInventoryConfig:
  """Loads and validates a `ModularInventoryConfig` from YAML or JSON."""
  resolved = Path(config_path).expanduser().resolve()
  if not resolved.is_file():
    raise FileNotFoundError(f"Modular inventory config not found: {resolved}")
  raw = yaml.safe_load(resolved.read_text(encoding="utf-8"))
  if not isinstance(raw, dict):
    raise ValueError("Inventory configuration must be a YAML/JSON mapping.")
  cfg = ModularInventoryConfig.from_dict(raw, resolved.parent)
  cfg.validate()
  return cfg


def save_modular_config(
    cfg: ModularInventoryConfig,
    output_path: str | Path,
) -> Path:
  """Serializes `cfg` to a portable YAML file."""
  resolved = Path(output_path).expanduser().resolve()
  resolved.parent.mkdir(parents=True, exist_ok=True)
  payload = cfg.to_dict(base_dir=resolved.parent)
  resolved.write_text(
      yaml.safe_dump(payload, sort_keys=False, allow_unicode=True),
      encoding="utf-8",
  )
  return resolved


def create_default_modular_config(
    output_dir: str | Path = "inventory_output",
    *,
    base_dir: Path | None = None,
) -> ModularInventoryConfig:
  """Builds a ready-to-edit default modular inventory configuration."""
  ref = (base_dir or Path.cwd()).expanduser().resolve()
  return ModularInventoryConfig(
      name="custom_geospatial_inventory",
      version="1.0",
      description="Modular, satellite-agnostic geographic inventory.",
      output_dir=_resolve_path(output_dir, ref),
      sources=[],
      projection=ProjectionConfig(
          crs="EPSG:10857",
          aoi_mode="grid",
          cell_size_m=3840.0,
          origin_x=0.0,
          origin_y=0.0,
          quadtree_depth=6,
          block_cells_per_side=8,
      ),
      metadata=MetadataConfig(
          carry_all_source_columns=False,
          autofill_rules=[
              AutofillRuleConfig(column="area_ha", generator="area_ha"),
              AutofillRuleConfig(column="centroid_lon", generator="centroid_lon"),
              AutofillRuleConfig(column="centroid_lat", generator="centroid_lat"),
              AutofillRuleConfig(
                  column="selection_status", generator="constant", value="candidate"
              ),
          ],
      ),
      organization=OrganizationConfig(
          mode="train_val_test",
          enabled_splits=["train", "val", "test"],
          split_ratios={"train": 0.70, "val": 0.15, "test": 0.15},
          spatial_group_exclusive=True,
          min_distance_m=2000.0,
          stratify_by="class_label",
          seed=42,
      ),
      sensors=SensorAssignmentConfig(
          enabled=True,
          profiles=[
              SensorProfileConfig(sensor_id="cbers", weight=0.5),
              SensorProfileConfig(sensor_id="sentinel", weight=0.5),
          ],
          strategy="paired_test",
          paired_splits=["test"],
          paired_fraction=1.0,
      ),
      config_dir=ref,
  )
