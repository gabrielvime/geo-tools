"""Modular, satellite-agnostic geographic inventory builder.

Ingests arbitrary polygon, point, line, and raster sources, applies declarative
feature filtering and metadata autofill, spatializes onto a configurable CRS
and grid/geometry mode, partitions with spatial anti-leakage grouping, assigns
optional target sensors without downloading imagery, and exports acquisition-
ready GeoPackage, Parquet, and CSV artifacts.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from pyproj import CRS, Transformer
from rasterio.features import shapes
from shapely import STRtree, make_valid, segmentize
from shapely.geometry import (
    GeometryCollection,
    MultiPoint,
    MultiPolygon,
    Point,
    Polygon,
    box,
    shape as shapely_shape,
)
from shapely.geometry.base import BaseGeometry
from shapely.ops import transform as shapely_transform
from shapely.ops import unary_union
from shapely.prepared import prep

from inventory.inspect import detect_source_kind, read_generic_vector
from inventory.schema import (
    AutofillRuleConfig,
    FeatureFilterConfig,
    ModularInventoryConfig,
    ProjectionConfig,
    SourceLayerConfig,
    save_modular_config,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ModularInventoryReport:
  """Structured execution summary returned by `build_modular_inventory`."""

  name: str
  output_dir: Path
  output_gpkg_path: Path | None
  manifest_parquet_path: Path | None
  manifest_csv_path: Path | None
  config_snapshot_path: Path
  summary_json_path: Path
  total_aois: int
  total_manifest_rows: int
  total_groups: int
  counts_by_class: dict[str, int]
  counts_by_split: dict[str, int]
  counts_by_sensor: dict[str, int]
  counts_by_source: dict[str, int]
  paired_aois: int
  elapsed_seconds: float

  def to_dict(self) -> dict[str, Any]:
    return {
        "name": self.name,
        "output_dir": str(self.output_dir),
        "output_gpkg_path": str(self.output_gpkg_path) if self.output_gpkg_path else None,
        "manifest_parquet_path": (
            str(self.manifest_parquet_path) if self.manifest_parquet_path else None
        ),
        "manifest_csv_path": str(self.manifest_csv_path) if self.manifest_csv_path else None,
        "config_snapshot_path": str(self.config_snapshot_path),
        "summary_json_path": str(self.summary_json_path),
        "total_aois": self.total_aois,
        "total_manifest_rows": self.total_manifest_rows,
        "total_groups": self.total_groups,
        "counts_by_class": self.counts_by_class,
        "counts_by_split": self.counts_by_split,
        "counts_by_sensor": self.counts_by_sensor,
        "counts_by_source": self.counts_by_source,
        "paired_aois": self.paired_aois,
        "elapsed_seconds": round(self.elapsed_seconds, 3),
    }

  def summary_text(self) -> str:
    lines = [
        f"=== Modular Inventory Build Summary ({self.name}) ===",
        f"Output dir: {self.output_dir}",
        f"GeoPackage: {self.output_gpkg_path}",
        f"Manifest CSV: {self.manifest_csv_path}",
        f"Elapsed time: {self.elapsed_seconds:.2f}s",
        f"Unique AOIs: {self.total_aois} | Manifest rows: {self.total_manifest_rows} | "
        f"Spatial groups: {self.total_groups} | Paired AOIs: {self.paired_aois}",
        f"By class:  {self.counts_by_class}",
        f"By split:  {self.counts_by_split}",
        f"By sensor: {self.counts_by_sensor}",
        f"By source: {self.counts_by_source}",
    ]
    return "\n".join(lines)


class _SpatialGrid:
  """Signed-index spatial grid supporting any projected or geographic CRS."""

  def __init__(self, cfg: ProjectionConfig) -> None:
    self.crs = cfg.crs
    self.origin_x = float(cfg.origin_x)
    self.origin_y = float(cfg.origin_y)
    self.cell_size = float(cfg.cell_size_m)
    self.block_cells = int(cfg.block_cells_per_side)
    self.id_prefix = cfg.id_prefix or "AOI"

  def point_to_cell(self, x: float, y: float) -> tuple[int, int]:
    col = math.floor((x - self.origin_x) / self.cell_size)
    row = math.floor((y - self.origin_y) / self.cell_size)
    return row, col

  def bounds_to_cell_range(
      self, minx: float, miny: float, maxx: float, maxy: float
  ) -> tuple[int, int, int, int]:
    r_min, c_min = self.point_to_cell(minx, miny)
    r_max, c_max = self.point_to_cell(maxx, maxy)
    return r_min, r_max, c_min, c_max

  def cell_bounds(self, row: int, col: int) -> tuple[float, float, float, float]:
    xmin = self.origin_x + col * self.cell_size
    ymin = self.origin_y + row * self.cell_size
    return xmin, ymin, xmin + self.cell_size, ymin + self.cell_size

  def cell_geometry(self, row: int, col: int) -> Polygon:
    return box(*self.cell_bounds(row, col))

  def format_cell_id(self, row: int, col: int) -> str:
    if row >= 0 and col >= 0:
      return f"{self.id_prefix}_R{row:06d}_C{col:06d}"
    r_str = f"N{abs(row):06d}" if row < 0 else f"{row:06d}"
    c_str = f"N{abs(col):06d}" if col < 0 else f"{col:06d}"
    return f"{self.id_prefix}_R{r_str}_C{c_str}"

  def block_id(self, row: int, col: int) -> str:
    b_row = math.floor(row / self.block_cells)
    b_col = math.floor(col / self.block_cells)
    return f"BLK_R{b_row}_C{b_col}"


class _UnionFind:
  """Minimal deterministic Disjoint-Set Union for spatial group construction."""

  def __init__(self, count: int) -> None:
    self._parent = list(range(count))

  def find(self, x: int) -> int:
    root = x
    while self._parent[root] != root:
      root = self._parent[root]
    while self._parent[x] != root:
      nxt = self._parent[x]
      self._parent[x] = root
      x = nxt
    return root

  def union(self, a: int, b: int) -> None:
    ra, rb = self.find(a), self.find(b)
    if ra == rb:
      return
    if ra < rb:
      self._parent[rb] = ra
    else:
      self._parent[ra] = rb


def _safe_layer_name(raw: str) -> str:
  cleaned = re.sub(r"[^a-zA-Z0-9_]+", "_", str(raw).strip()).strip("_")
  return cleaned or "layer"


def _stable_hash(seed: int, key: str) -> str:
  return hashlib.sha256(f"{seed}|{key}".encode("utf-8")).hexdigest()


def _load_id_list_file(path_value: str | Path, base_dir: Path) -> set[str]:
  cand = Path(path_value).expanduser()
  resolved = cand.resolve() if cand.is_absolute() else (base_dir / cand).resolve()
  if not resolved.is_file():
    raise FileNotFoundError(f"Filter ID list file not found: {resolved}")
  return {
      line.strip()
      for line in resolved.read_text(encoding="utf-8").splitlines()
      if line.strip()
  }


def _evaluate_filter_mask(
    gdf: gpd.GeoDataFrame,
    flt: FeatureFilterConfig,
    base_dir: Path,
) -> pd.Series:
  """Returns boolean Series where True means the feature passes the filter."""
  if flt.column not in gdf.columns:
    raise ValueError(
        f"Filter column {flt.column!r} not found in source columns {list(gdf.columns)}."
    )
  series = gdf[flt.column]
  op = flt.op

  if op == "notna":
    return series.notna()
  if op == "isna":
    return series.isna()

  if op in ("exclude_file", "include_file"):
    id_set = _load_id_list_file(str(flt.value), base_dir)
    as_str = series.astype(str).str.strip()
    matched = as_str.isin(id_set)
    return ~matched if op == "exclude_file" else matched

  if op in ("in", "not_in"):
    raw_vals = flt.value
    if isinstance(raw_vals, str):
      targets = {v.strip() for v in raw_vals.split(",") if v.strip()}
    elif isinstance(raw_vals, (list, tuple, set)):
      targets = {str(v).strip() for v in raw_vals}
    else:
      targets = {str(raw_vals).strip()}
    matched = series.astype(str).str.strip().isin(targets)
    return matched if op == "in" else ~matched

  if op == "contains":
    return series.astype(str).str.contains(str(flt.value), case=False, na=False)

  if op in ("gt", "gte", "lt", "lte"):
    num_series = pd.to_numeric(series, errors="coerce")
    threshold = float(flt.value)
    if op == "gt":
      return num_series > threshold
    if op == "gte":
      return num_series >= threshold
    if op == "lt":
      return num_series < threshold
    return num_series <= threshold

  # eq / neq (string-normalized comparison handles int/str smoothly)
  target_str = str(flt.value).strip()
  matched = series.astype(str).str.strip() == target_str
  return matched if op == "eq" else ~matched


def _apply_feature_filters(
    gdf: gpd.GeoDataFrame,
    filters: list[FeatureFilterConfig],
    base_dir: Path,
) -> gpd.GeoDataFrame:
  """Applies declarative attribute filters in either `drop` or `tag_excluded` mode."""
  working = gdf.copy()
  working["selection_status"] = "candidate"
  working["exclusion_reason"] = None

  for flt in filters:
    passes = _evaluate_filter_mask(working, flt, base_dir)
    if flt.mode == "drop":
      working = working[passes].copy()
    else:
      failing = ~passes
      working.loc[failing, "selection_status"] = "excluded"
      working.loc[failing, "exclusion_reason"] = flt.exclusion_reason
  return working.reset_index(drop=True)


def _repair_geometry(geom: BaseGeometry) -> BaseGeometry | None:
  if geom is None or geom.is_empty:
    return None
  fixed = geom if geom.is_valid else make_valid(geom)
  if fixed is None or fixed.is_empty:
    return None
  return fixed


def _join_unique(values: list[Any]) -> str | None:
  seen: list[str] = []
  for val in values:
    if val is None or (isinstance(val, float) and math.isnan(val)):
      continue
    if pd.isna(val):
      continue
    text = str(val).strip()
    if text and text not in seen:
      seen.append(text)
  return "; ".join(seen) if seen else None


def _dissolve_source(
    gdf: gpd.GeoDataFrame,
    group_col: str,
) -> gpd.GeoDataFrame:
  """Dissolves features sharing `group_col`, aggregating metadata cleanly."""
  if group_col not in gdf.columns:
    raise ValueError(f"group_by_column {group_col!r} not found in {list(gdf.columns)}.")

  geom_col = gdf.geometry.name
  attr_cols = [c for c in gdf.columns if c not in (geom_col, group_col)]
  records: list[dict[str, Any]] = []

  for key, grp in gdf.groupby(group_col, sort=True, dropna=False):
    merged = _repair_geometry(unary_union(grp.geometry.tolist()))
    if merged is None:
      continue
    rec: dict[str, Any] = {
        group_col: key,
        "source_feature_count": int(len(grp)),
        "geometry": merged,
    }
    for col in attr_cols:
      if col == "selection_status":
        statuses = set(grp[col].dropna().astype(str))
        rec[col] = "excluded" if statuses == {"excluded"} else "candidate"
      else:
        rec[col] = _join_unique(grp[col].tolist())
    records.append(rec)

  return gpd.GeoDataFrame(records, geometry="geometry", crs=gdf.crs)


def _prepare_vector_source(
    src_cfg: SourceLayerConfig,
    target_crs: str,
    base_dir: Path,
) -> gpd.GeoDataFrame:
  """Loads, validates, filters, renames, dissolves, and reprojects a vector source."""
  gdf = read_generic_vector(
      src_cfg.path,
      layer=src_cfg.layer,
      encoding=src_cfg.encoding,
  )
  if gdf.crs is None:
    gdf = gdf.set_crs(target_crs)

  gdf = _apply_feature_filters(gdf, src_cfg.filters, base_dir)

  geom_col = gdf.geometry.name
  valid_geoms = [_repair_geometry(g) for g in gdf.geometry]
  keep_mask = [g is not None for g in valid_geoms]
  gdf = gdf.loc[keep_mask].copy()
  gdf = gdf.set_geometry([g for g in valid_geoms if g is not None], crs=gdf.crs)

  if str(gdf.crs) != target_crs:
    gdf = gdf.to_crs(target_crs)

  if src_cfg.keep_columns is not None:
    system_cols = {"selection_status", "exclusion_reason", geom_col}
    if src_cfg.group_by_column:
      system_cols.add(src_cfg.group_by_column)
    keep_set = set(src_cfg.keep_columns) | system_cols
    selected_cols = [c for c in gdf.columns if c in keep_set]
    gdf = gdf[selected_cols].copy()

  if src_cfg.column_renames:
    rename_map = {
        old: new
        for old, new in src_cfg.column_renames.items()
        if old in gdf.columns and old != geom_col
    }
    if rename_map:
      gdf = gdf.rename(columns=rename_map)

  if src_cfg.group_by_column:
    dissolve_col = src_cfg.column_renames.get(src_cfg.group_by_column, src_cfg.group_by_column)
    gdf = _dissolve_source(gdf, dissolve_col)

  return gdf.reset_index(drop=True)


def _load_boundary_union(
    boundary_sources: list[SourceLayerConfig],
    target_crs: str,
    base_dir: Path,
) -> BaseGeometry | None:
  """Loads and unions all enabled boundary layers into one polygonal geometry."""
  if not boundary_sources:
    return None
  geoms: list[BaseGeometry] = []
  for b_src in boundary_sources:
    gdf = _prepare_vector_source(b_src, target_crs, base_dir)
    active = gdf[gdf["selection_status"] == "candidate"]
    geoms.extend(active.geometry.tolist())
  if not geoms:
    return None
  merged = _repair_geometry(unary_union(geoms))
  return merged


def _cells_for_geometry(
    geom: BaseGeometry,
    grid: _SpatialGrid,
) -> set[tuple[int, int]]:
  """Maps any Point, MultiPoint, LineString, or Polygon to intersecting grid cells."""
  cells: set[tuple[int, int]] = set()
  if geom is None or geom.is_empty:
    return cells

  if isinstance(geom, Point):
    cells.add(grid.point_to_cell(geom.x, geom.y))
    return cells

  if isinstance(geom, MultiPoint):
    for pt in geom.geoms:
      cells.add(grid.point_to_cell(pt.x, pt.y))
    return cells

  if isinstance(geom, GeometryCollection):
    for part in geom.geoms:
      cells.update(_cells_for_geometry(part, grid))
    return cells

  minx, miny, maxx, maxy = geom.bounds
  r_min, r_max, c_min, c_max = grid.bounds_to_cell_range(minx, miny, maxx, maxy)
  is_polygonal = isinstance(geom, (Polygon, MultiPolygon))

  if r_min == r_max and c_min == c_max:
    if not is_polygonal or geom.area > 0.0:
      cells.add((r_min, c_min))
    return cells

  prepared = prep(geom)
  for row in range(r_min, r_max + 1):
    for col in range(c_min, c_max + 1):
      cell_poly = grid.cell_geometry(row, col)
      if not prepared.intersects(cell_poly):
        continue
      if is_polygonal:
        if geom.intersection(cell_poly).area > 0.0:
          cells.add((row, col))
      else:
        cells.add((row, col))
  return cells


def _extract_raster_cells(
    src_cfg: SourceLayerConfig,
    boundary_geom: BaseGeometry | None,
    grid: _SpatialGrid,
) -> set[tuple[int, int]]:
  """Extracts grid cells with positive pixels (`> raster_min_value`) from a raster."""
  resolved = src_cfg.path.expanduser().resolve()
  if not resolved.is_file():
    raise FileNotFoundError(f"Raster source not found: {resolved}")

  selected: set[tuple[int, int]] = set()
  prep_boundary = prep(boundary_geom) if boundary_geom is not None else None

  with rasterio.open(resolved) as src:
    if src.crs is None:
      raise ValueError(f"Raster source has no CRS defined: {resolved}")

    to_target = Transformer.from_crs(src.crs, grid.crs, always_xy=True).transform
    prep_boundary_src = None
    if boundary_geom is not None:
      to_src = Transformer.from_crs(grid.crs, src.crs, always_xy=True).transform
      b_src = _repair_geometry(shapely_transform(to_src, boundary_geom))
      if b_src is not None:
        prep_boundary_src = prep(b_src)

    nodata = src.nodata
    min_val = float(src_cfg.raster_min_value)

    for (b_row, b_col), window in src.block_windows(1):
      if src.get_tag_item(f"BLOCK_SIZE_{b_col}_{b_row}", "TIFF") == "0":
        continue
      win_bounds = rasterio.windows.bounds(window, src.transform)
      win_box = box(*win_bounds)
      if prep_boundary_src is not None and not prep_boundary_src.intersects(win_box):
        continue

      data = src.read(1, window=window)
      if nodata is not None and not (isinstance(nodata, float) and math.isnan(nodata)):
        mask = (data != nodata) & (data > min_val)
      else:
        mask = np.isfinite(data) & (data > min_val)
      if not np.any(mask):
        continue

      fully_inside = False
      if prep_boundary is not None:
        span = max(win_bounds[2] - win_bounds[0], win_bounds[3] - win_bounds[1])
        win_poly_t = shapely_transform(
            to_target, segmentize(win_box, max_segment_length=max(span / 8.0, 1e-6))
        )
        fully_inside = prep_boundary.contains(win_poly_t)

      win_tf = src.window_transform(window)
      for geom_dict, _ in shapes(mask.astype(np.uint8), mask=mask, transform=win_tf):
        poly_t = _repair_geometry(shapely_transform(to_target, shapely_shape(geom_dict)))
        if poly_t is None:
          continue
        if boundary_geom is not None and not fully_inside:
          if not prep_boundary.intersects(poly_t):
            continue
          poly_t = poly_t if prep_boundary.contains(poly_t) else poly_t.intersection(boundary_geom)
          if poly_t.is_empty or poly_t.area <= 0.0:
            continue
        selected.update(_cells_for_geometry(poly_t, grid))

  return selected


def _build_grid_aois(
    config: ModularInventoryConfig,
    loaded_vectors: dict[str, gpd.GeoDataFrame],
    raster_sources: list[SourceLayerConfig],
    boundary_geom: BaseGeometry | None,
    grid: _SpatialGrid,
) -> gpd.GeoDataFrame:
  """Builds deduplicated grid AOIs across all polygon, point, line, and raster sources."""
  prep_boundary = prep(boundary_geom) if boundary_geom is not None else None
  carry_all = config.metadata.carry_all_source_columns
  carry_cols = set(config.metadata.carry_source_columns)

  # Map (row, col) -> list of source hits with metadata
  cell_hits: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)

  for src_cfg in config.sources:
    if not src_cfg.enabled or src_cfg.role == "boundary":
      continue
    kind = detect_source_kind(src_cfg.path) if src_cfg.kind == "auto" else src_cfg.kind

    if kind == "raster":
      cells = _extract_raster_cells(src_cfg, boundary_geom, grid)
      for cell in cells:
        cell_hits[cell].append({
            "source_name": src_cfg.name,
            "source_file": src_cfg.path.name,
            "class_label": src_cfg.class_label,
            "role": src_cfg.role,
            "priority": src_cfg.priority,
            "geom_type": "Raster",
            "attrs": {},
        })
      continue

    gdf = loaded_vectors[src_cfg.name]
    candidates = gdf[gdf["selection_status"] == "candidate"]
    geom_col = candidates.geometry.name
    exportable_cols = [
        c
        for c in candidates.columns
        if c not in (geom_col, "selection_status", "exclusion_reason")
        and (carry_all or c in carry_cols)
    ]

    for _, row in candidates.iterrows():
      geom = row[geom_col]
      if geom is None or geom.is_empty:
        continue
      if prep_boundary is not None:
        if not prep_boundary.intersects(geom):
          continue
        if isinstance(geom, (Polygon, MultiPolygon)) and not prep_boundary.contains(geom):
          geom = geom.intersection(boundary_geom)
          if geom.is_empty or geom.area <= 0.0:
            continue

      attrs = {c: row[c] for c in exportable_cols}
      for cell in _cells_for_geometry(geom, grid):
        cell_hits[cell].append({
            "source_name": src_cfg.name,
            "source_file": src_cfg.path.name,
            "class_label": src_cfg.class_label,
            "role": src_cfg.role,
            "priority": src_cfg.priority,
            "geom_type": geom.geom_type,
            "attrs": attrs,
        })

  records: list[dict[str, Any]] = []
  for row_i, col_i in sorted(cell_hits.keys()):
    hits = cell_hits[(row_i, col_i)]
    # Highest priority source determines winning class_label; ties break by name.
    ordered_hits = sorted(hits, key=lambda h: (-int(h["priority"]), str(h["source_name"])))
    winner = ordered_hits[0]
    distinct_sources = sorted({str(h["source_name"]) for h in hits})
    distinct_files = sorted({str(h["source_file"]) for h in hits})
    distinct_geom_types = sorted({str(h["geom_type"]) for h in hits})
    overridden_classes = sorted(
        {str(h["class_label"]) for h in hits if h["class_label"] != winner["class_label"]}
    )

    cell_poly = grid.cell_geometry(row_i, col_i)
    if config.projection.clip_to_boundary and boundary_geom is not None:
      clipped = cell_poly.intersection(boundary_geom)
      if not clipped.is_empty:
        cell_poly = clipped

    rec: dict[str, Any] = {
        "aoi_id": grid.format_cell_id(row_i, col_i),
        "row": int(row_i),
        "col": int(col_i),
        "block_id": grid.block_id(row_i, col_i),
        "class_label": str(winner["class_label"]),
        "source_name": "; ".join(distinct_sources),
        "source_file": "; ".join(distinct_files),
        "source_type": "both" if len(distinct_sources) > 1 else distinct_sources[0],
        "source_geom_type": "; ".join(distinct_geom_types),
        "source_hit_count": int(len(hits)),
        "reclassified_from": "; ".join(overridden_classes) if overridden_classes else None,
        "geometry": cell_poly,
    }

    # Aggregate carried source metadata columns across all hits in this cell.
    all_attr_keys: list[str] = []
    for h in hits:
      for k in h["attrs"].keys():
        if k not in all_attr_keys:
          all_attr_keys.append(k)
    for k in all_attr_keys:
      if k in rec:
        continue
      rec[k] = _join_unique([h["attrs"].get(k) for h in hits if k in h["attrs"]])

    records.append(rec)

  return gpd.GeoDataFrame(records, geometry="geometry", crs=grid.crs)


def _build_direct_or_bbox_aois(
    config: ModularInventoryConfig,
    loaded_vectors: dict[str, gpd.GeoDataFrame],
    boundary_geom: BaseGeometry | None,
    grid: _SpatialGrid,
) -> gpd.GeoDataFrame:
  """Builds AOIs directly from feature geometries or feature bounding boxes."""
  prep_boundary = prep(boundary_geom) if boundary_geom is not None else None
  aoi_mode = config.projection.aoi_mode
  point_buf = float(config.projection.point_buffer_m)
  carry_all = config.metadata.carry_all_source_columns
  carry_cols = set(config.metadata.carry_source_columns)

  records: list[dict[str, Any]] = []
  seq = 0

  for src_cfg in config.sources:
    if not src_cfg.enabled or src_cfg.role == "boundary":
      continue
    kind = detect_source_kind(src_cfg.path) if src_cfg.kind == "auto" else src_cfg.kind
    if kind == "raster":
      raise ValueError(
          f"Raster source {src_cfg.name!r} requires aoi_mode='grid' (got {aoi_mode!r})."
      )

    gdf = loaded_vectors[src_cfg.name]
    candidates = gdf[gdf["selection_status"] == "candidate"]
    geom_col = candidates.geometry.name
    exportable_cols = [
        c
        for c in candidates.columns
        if c not in (geom_col, "selection_status", "exclusion_reason")
        and (carry_all or not carry_cols or c in carry_cols)
    ]

    for _, row in candidates.iterrows():
      geom = row[geom_col]
      if geom is None or geom.is_empty:
        continue
      if prep_boundary is not None and not prep_boundary.intersects(geom):
        continue

      orig_type = geom.geom_type
      if isinstance(geom, (Point, MultiPoint)):
        pt = geom if isinstance(geom, Point) else geom.centroid
        aoi_geom: BaseGeometry = box(
            pt.x - point_buf, pt.y - point_buf, pt.x + point_buf, pt.y + point_buf
        )
      elif aoi_mode == "bounding_box":
        minx, miny, maxx, maxy = geom.bounds
        side = max(maxx - minx, maxy - miny, 2.0 * point_buf)
        cx, cy = (minx + maxx) / 2.0, (miny + maxy) / 2.0
        aoi_geom = box(cx - side / 2.0, cy - side / 2.0, cx + side / 2.0, cy + side / 2.0)
      else:
        aoi_geom = geom

      if config.projection.clip_to_boundary and boundary_geom is not None:
        aoi_geom = aoi_geom.intersection(boundary_geom)
        if aoi_geom.is_empty:
          continue

      seq += 1
      cx, cy = aoi_geom.centroid.x, aoi_geom.centroid.y
      g_row, g_col = grid.point_to_cell(cx, cy)

      rec: dict[str, Any] = {
          "aoi_id": f"{config.projection.id_prefix}_{seq:06d}",
          "row": int(g_row),
          "col": int(g_col),
          "block_id": grid.block_id(g_row, g_col),
          "class_label": src_cfg.class_label,
          "source_name": src_cfg.name,
          "source_file": src_cfg.path.name,
          "source_type": src_cfg.name,
          "source_geom_type": orig_type,
          "source_hit_count": 1,
          "reclassified_from": None,
          "geometry": aoi_geom,
      }
      for c in exportable_cols:
        if c not in rec:
          rec[c] = row[c]
      records.append(rec)

  return gpd.GeoDataFrame(records, geometry="geometry", crs=grid.crs)


def _assign_spatial_groups(
    aoi_gdf: gpd.GeoDataFrame,
    min_distance_m: float,
) -> pd.Series:
  """Groups AOIs sharing a block or within `min_distance_m` via Union-Find."""
  n = len(aoi_gdf)
  if n == 0:
    return pd.Series([], dtype="object")

  uf = _UnionFind(n)

  # 1. Union AOIs in the same spatial block.
  block_first: dict[str, int] = {}
  for idx, blk in enumerate(aoi_gdf["block_id"].astype(str).tolist()):
    if blk in block_first:
      uf.union(block_first[blk], idx)
    else:
      block_first[blk] = idx

  # 2. Union AOIs whose geometries are closer than min_distance_m.
  if min_distance_m > 0.0 and n > 1:
    geoms = list(aoi_gdf.geometry)
    tree = STRtree(geoms)
    pairs = tree.query(geoms, predicate="dwithin", distance=float(min_distance_m))
    for i_idx, j_idx in zip(pairs[0], pairs[1]):
      if i_idx < j_idx:
        uf.union(int(i_idx), int(j_idx))

  roots = [uf.find(i) for i in range(n)]
  root_to_gid: dict[int, str] = {}
  for root in sorted(set(roots)):
    root_to_gid[root] = f"GRP_{len(root_to_gid) + 1:05d}"

  return pd.Series([root_to_gid[r] for r in roots], index=aoi_gdf.index, dtype="object")


def _assign_splits(
    aoi_gdf: gpd.GeoDataFrame,
    config: ModularInventoryConfig,
) -> pd.Series:
  """Assigns each AOI to a split according to `config.organization`."""
  org = config.organization
  n = len(aoi_gdf)
  if n == 0:
    return pd.Series([], dtype="object")

  if org.mode == "single":
    single_name = org.enabled_splits[0] if org.enabled_splits else "all"
    return pd.Series([single_name] * n, index=aoi_gdf.index, dtype="object")

  if org.mode == "custom" and org.split_by_column:
    col = org.split_by_column
    if col not in aoi_gdf.columns:
      raise ValueError(
          f"split_by_column {col!r} not found in AOI columns {list(aoi_gdf.columns)}."
      )
    return aoi_gdf[col].fillna("unassigned").astype(str).str.strip()

  splits = [s for s in org.enabled_splits if s.strip()]
  raw_weights = [max(0.0, float(org.split_ratios.get(s, 0.0))) for s in splits]
  total_w = sum(raw_weights)
  norm_ratios = {s: w / total_w for s, w in zip(splits, raw_weights)}

  # Group units: indivisible spatial groups or individual AOIs.
  if org.spatial_group_exclusive:
    unit_ids = aoi_gdf["group_id"].astype(str)
  else:
    unit_ids = aoi_gdf["aoi_id"].astype(str)

  strat_col = org.stratify_by if (org.stratify_by and org.stratify_by in aoi_gdf.columns) else None

  # Build unit summary sorted deterministically by (largest first, hashed ID).
  unit_counts: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
  unit_sizes: dict[str, int] = defaultdict(int)
  total_by_stratum: dict[str, int] = defaultdict(int)

  for idx in aoi_gdf.index:
    uid = str(unit_ids.loc[idx])
    stratum = str(aoi_gdf.loc[idx, strat_col]) if strat_col else "__all__"
    unit_counts[uid][stratum] += 1
    unit_sizes[uid] += 1
    total_by_stratum[stratum] += 1

  ordered_units = sorted(
      unit_sizes.keys(),
      key=lambda u: (-unit_sizes[u], _stable_hash(org.seed, u)),
  )

  # Greedy deficit-minimizing allocation keeps both global and per-stratum ratios balanced.
  assigned_total: dict[str, int] = {s: 0 for s in splits}
  assigned_stratum: dict[str, dict[str, int]] = {s: defaultdict(int) for s in splits}
  unit_to_split: dict[str, str] = {}

  for uid in ordered_units:
    u_size = unit_sizes[uid]
    u_strata = unit_counts[uid]
    best_split = splits[0]
    best_score = float("inf")

    for s in splits:
      target_total = norm_ratios[s] * n
      global_err = ((assigned_total[s] + u_size) - target_total) / max(target_total, 1.0)
      strata_err = 0.0
      for st, cnt in u_strata.items():
        t_st = norm_ratios[s] * total_by_stratum[st]
        strata_err += ((assigned_stratum[s][st] + cnt) - t_st) / max(t_st, 1.0)
      score = global_err + strata_err
      if score < best_score:
        best_score = score
        best_split = s

    unit_to_split[uid] = best_split
    assigned_total[best_split] += u_size
    for st, cnt in u_strata.items():
      assigned_stratum[best_split][st] += cnt

  return unit_ids.map(unit_to_split)


def _apply_metadata_and_autofill(
    aoi_gdf: gpd.GeoDataFrame,
    config: ModularInventoryConfig,
) -> gpd.GeoDataFrame:
  """Applies extra constant columns and declarative autofill rules."""
  gdf = aoi_gdf.copy()
  now_utc = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

  for key, val in config.metadata.extra_constants.items():
    gdf[str(key)] = val

  if not config.metadata.autofill_rules:
    return gdf

  # Precompute WGS84 centroids only if requested.
  needed_gens = {r.generator for r in config.metadata.autofill_rules}
  wgs_lons: list[float | None] | None = None
  wgs_lats: list[float | None] | None = None
  if "centroid_lon" in needed_gens or "centroid_lat" in needed_gens:
    centroids = gdf.geometry.centroid
    try:
      tf = Transformer.from_crs(config.projection.crs, "EPSG:4326", always_xy=True)
      lons, lats = tf.transform(centroids.x.to_numpy(), centroids.y.to_numpy())
      wgs_lons = [round(float(v), 6) for v in lons]
      wgs_lats = [round(float(v), 6) for v in lats]
    except Exception:  # pylint: disable=broad-except
      wgs_lons = [None] * len(gdf)
      wgs_lats = [None] * len(gdf)

  # Compute metric area safely (reprojecting to EPSG:6933 equal-area if CRS is geographic).
  area_m2: np.ndarray | None = None
  if "area_ha" in needed_gens or "area_km2" in needed_gens:
    crs_obj = CRS.from_user_input(config.projection.crs)
    if crs_obj.is_geographic:
      area_m2 = gdf.to_crs("EPSG:6933").geometry.area.to_numpy(dtype=float)
    else:
      area_m2 = gdf.geometry.area.to_numpy(dtype=float)

  for rule in config.metadata.autofill_rules:
    generated = _compute_autofill_series(
        gdf,
        rule,
        crs_str=config.projection.crs,
        now_utc=now_utc,
        wgs_lons=wgs_lons,
        wgs_lats=wgs_lats,
        area_m2=area_m2,
    )
    if rule.only_if_missing and rule.column in gdf.columns:
      gdf[rule.column] = gdf[rule.column].where(gdf[rule.column].notna(), generated)
    else:
      gdf[rule.column] = generated

  return gdf


def _compute_autofill_series(
    gdf: gpd.GeoDataFrame,
    rule: AutofillRuleConfig,
    *,
    crs_str: str,
    now_utc: str,
    wgs_lons: list[float | None] | None,
    wgs_lats: list[float | None] | None,
    area_m2: np.ndarray | None,
) -> pd.Series:
  """Computes values for a single `AutofillRuleConfig`."""
  gen = rule.generator
  idx = gdf.index

  if gen in ("aoi_id", "source_name", "source_file", "class_label", "block_id", "group_id"):
    return gdf[gen].copy() if gen in gdf.columns else pd.Series([None] * len(gdf), index=idx)
  if gen == "geometry_type":
    return (
        gdf["source_geom_type"].copy()
        if "source_geom_type" in gdf.columns
        else gdf.geometry.geom_type
    )
  if gen == "grid_row":
    return gdf["row"].copy() if "row" in gdf.columns else pd.Series([None] * len(gdf), index=idx)
  if gen == "grid_col":
    return gdf["col"].copy() if "col" in gdf.columns else pd.Series([None] * len(gdf), index=idx)
  if gen == "crs":
    return pd.Series([crs_str] * len(gdf), index=idx)
  if gen == "area_ha":
    assert area_m2 is not None
    return pd.Series(np.round(area_m2 / 10_000.0, 4), index=idx)
  if gen == "area_km2":
    assert area_m2 is not None
    return pd.Series(np.round(area_m2 / 1_000_000.0, 6), index=idx)
  if gen == "centroid_x":
    return pd.Series(np.round(gdf.geometry.centroid.x.to_numpy(dtype=float), 4), index=idx)
  if gen == "centroid_y":
    return pd.Series(np.round(gdf.geometry.centroid.y.to_numpy(dtype=float), 4), index=idx)
  if gen == "centroid_lon":
    return pd.Series(wgs_lons, index=idx)
  if gen == "centroid_lat":
    return pd.Series(wgs_lats, index=idx)
  if gen == "bounds":
    vals = [
        ",".join(f"{v:.4f}" for v in geom.bounds) if geom is not None and not geom.is_empty else None
        for geom in gdf.geometry
    ]
    return pd.Series(vals, index=idx)
  if gen == "created_at_utc":
    return pd.Series([now_utc] * len(gdf), index=idx)
  if gen == "constant":
    return pd.Series([rule.value] * len(gdf), index=idx)
  if gen == "copy_column":
    src_col = rule.source_column or ""
    if src_col not in gdf.columns:
      return pd.Series([rule.value] * len(gdf), index=idx)
    copied = gdf[src_col].copy()
    if rule.value is not None:
      copied = copied.where(copied.notna(), rule.value)
    return copied
  if gen == "template":
    tmpl = str(rule.value or "")
    out_vals: list[str] = []
    non_geom_cols = [c for c in gdf.columns if c != gdf.geometry.name]
    for _, row in gdf[non_geom_cols].iterrows():
      ctx = {c: ("" if pd.isna(row[c]) else row[c]) for c in non_geom_cols}
      try:
        out_vals.append(tmpl.format(**ctx))
      except KeyError:
        out_vals.append(tmpl)
    return pd.Series(out_vals, index=idx)

  raise ValueError(f"Unsupported autofill generator: {gen!r}")


def _assign_sensors_to_manifest(
    aoi_gdf: gpd.GeoDataFrame,
    config: ModularInventoryConfig,
) -> gpd.GeoDataFrame:
  """Expands/annotates AOIs with satellite-agnostic sensor targets and pair IDs."""
  sensors_cfg = config.sensors
  seed = config.organization.seed

  if not sensors_cfg.enabled or not sensors_cfg.profiles:
    out = aoi_gdf.copy()
    out["sample_id"] = out["aoi_id"].astype(str)
    out["sensor_id"] = "unassigned"
    out["sensor_name"] = "Unassigned"
    out["pair_id"] = None
    out["is_paired"] = False
    return out

  profiles = list(sensors_cfg.profiles)
  strategy = sensors_cfg.strategy
  paired_splits = {s.strip() for s in sensors_cfg.paired_splits}
  weights = [float(p.weight) for p in profiles]
  total_w = sum(weights)
  norm_w = [w / total_w for w in weights]

  def _make_record(base_row: dict[str, Any], prof_idx: int, pair_id: str | None) -> dict[str, Any]:
    prof = profiles[prof_idx]
    rec = dict(base_row)
    rec["sample_id"] = f"{prof.sensor_id.upper()}_{base_row['aoi_id']}"
    rec["sensor_id"] = prof.sensor_id
    rec["sensor_name"] = prof.display_name
    rec["target_resolution_m"] = prof.resolution_m
    rec["target_bands"] = ",".join(prof.bands) if prof.bands else None
    rec["pair_id"] = pair_id
    rec["is_paired"] = pair_id is not None
    return rec

  manifest_rows: list[dict[str, Any]] = []

  if strategy == "duplicate_all":
    for _, row in aoi_gdf.iterrows():
      base = row.to_dict()
      pid = f"PAIR_{base['aoi_id']}" if len(profiles) > 1 else None
      for idx in range(len(profiles)):
        manifest_rows.append(_make_record(base, idx, pid))
    return gpd.GeoDataFrame(manifest_rows, geometry="geometry", crs=aoi_gdf.crs)

  # Group AOIs by (split, class_label) so sensor allocation stays balanced in every bucket.
  buckets: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
  for _, row in aoi_gdf.iterrows():
    base = row.to_dict()
    buckets[(str(base["split"]), str(base["class_label"]))].append(base)

  for (split_name, _cls), items in sorted(buckets.items()):
    ordered = sorted(items, key=lambda r: _stable_hash(seed, f"sensor|{r['aoi_id']}"))
    pair_cutoff = 0
    if strategy == "paired_test" and split_name in paired_splits and len(profiles) > 1:
      pair_cutoff = int(round(len(ordered) * float(sensors_cfg.paired_fraction)))

    # First `pair_cutoff` AOIs are paired across every configured sensor.
    for base in ordered[:pair_cutoff]:
      pid = f"PAIR_{base['aoi_id']}"
      for idx in range(len(profiles)):
        manifest_rows.append(_make_record(base, idx, pid))

    # Remaining AOIs are split proportionally across sensors.
    remaining = ordered[pair_cutoff:]
    rem_n = len(remaining)
    counts = [0] * len(profiles)
    for base in remaining:
      best_idx = min(
          range(len(profiles)),
          key=lambda i: (counts[i] + 1) / max(norm_w[i] * max(rem_n, 1), 1e-6),
      )
      counts[best_idx] += 1
      manifest_rows.append(_make_record(base, best_idx, None))

  return gpd.GeoDataFrame(manifest_rows, geometry="geometry", crs=aoi_gdf.crs)


def _run_in_memory(
    config: ModularInventoryConfig,
) -> tuple[gpd.GeoDataFrame, gpd.GeoDataFrame, dict[str, gpd.GeoDataFrame]]:
  """Runs the complete modular inventory logic in memory without writing files."""
  config.validate()
  grid = _SpatialGrid(config.projection)

  boundary_sources = [s for s in config.sources if s.enabled and s.role == "boundary"]
  boundary_geom = _load_boundary_union(boundary_sources, grid.crs, config.config_dir)

  loaded_vectors: dict[str, gpd.GeoDataFrame] = {}
  raster_sources: list[SourceLayerConfig] = []

  for src_cfg in config.sources:
    if not src_cfg.enabled or src_cfg.role == "boundary":
      continue
    kind = detect_source_kind(src_cfg.path) if src_cfg.kind == "auto" else src_cfg.kind
    if kind == "raster":
      raster_sources.append(src_cfg)
    else:
      loaded_vectors[src_cfg.name] = _prepare_vector_source(
          src_cfg, grid.crs, config.config_dir
      )

  if config.projection.aoi_mode == "grid":
    aoi_gdf = _build_grid_aois(config, loaded_vectors, raster_sources, boundary_geom, grid)
  else:
    aoi_gdf = _build_direct_or_bbox_aois(config, loaded_vectors, boundary_geom, grid)

  if aoi_gdf.empty:
    raise ValueError("Inventory build produced 0 AOIs. Check source files, filters, and boundary.")

  aoi_gdf["group_id"] = _assign_spatial_groups(aoi_gdf, config.organization.min_distance_m)
  aoi_gdf["split"] = _assign_splits(aoi_gdf, config)
  aoi_gdf = _apply_metadata_and_autofill(aoi_gdf, config)

  # Ensure bounds are always available in tabular exports for acquisition modules.
  bounds_df = aoi_gdf.geometry.bounds
  aoi_gdf["minx"] = np.round(bounds_df["minx"].to_numpy(dtype=float), 4)
  aoi_gdf["miny"] = np.round(bounds_df["miny"].to_numpy(dtype=float), 4)
  aoi_gdf["maxx"] = np.round(bounds_df["maxx"].to_numpy(dtype=float), 4)
  aoi_gdf["maxy"] = np.round(bounds_df["maxy"].to_numpy(dtype=float), 4)
  aoi_gdf["crs"] = config.projection.crs

  manifest_gdf = _assign_sensors_to_manifest(aoi_gdf, config)
  return aoi_gdf, manifest_gdf, loaded_vectors


def _atomic_write_gpkg(
    output_path: Path,
    layers: list[tuple[str, gpd.GeoDataFrame]],
) -> Path:
  """Writes one or more GeoDataFrame layers atomically to a GeoPackage."""
  resolved = output_path.expanduser().resolve()
  resolved.parent.mkdir(parents=True, exist_ok=True)
  tmp = resolved.with_name(f".{resolved.stem}.tmp.gpkg")
  if tmp.exists():
    tmp.unlink()

  try:
    for idx, (layer_name, gdf) in enumerate(layers):
      if gdf.empty:
        continue
      gdf.to_file(
          tmp,
          layer=layer_name,
          driver="GPKG",
          mode="w" if idx == 0 else "a",
      )
    tmp.replace(resolved)
  except Exception:
    if tmp.exists():
      tmp.unlink()
    raise
  return resolved


def _to_tabular_manifest(manifest_gdf: gpd.GeoDataFrame) -> pd.DataFrame:
  """Drops geometry column and orders core acquisition columns first."""
  geom_col = manifest_gdf.geometry.name
  df = pd.DataFrame(manifest_gdf.drop(columns=[geom_col]))
  priority_cols = [
      "sample_id",
      "aoi_id",
      "sensor_id",
      "sensor_name",
      "split",
      "group_id",
      "block_id",
      "pair_id",
      "is_paired",
      "class_label",
      "source_name",
      "source_type",
      "crs",
      "minx",
      "miny",
      "maxx",
      "maxy",
  ]
  ordered = [c for c in priority_cols if c in df.columns] + [
      c for c in df.columns if c not in priority_cols
  ]
  return df[ordered]


def _count_dict(series: pd.Series) -> dict[str, int]:
  if series.empty:
    return {}
  return {str(k): int(v) for k, v in series.astype(str).value_counts().sort_index().items()}


def preview_modular_inventory(
    config: ModularInventoryConfig,
    *,
    max_map_points: int = 1500,
    max_sample_rows: int = 25,
) -> dict[str, Any]:
  """Runs a fast dry-run preview for the Inventory Hub UI without writing files."""
  t0 = time.perf_counter()
  aoi_gdf, manifest_gdf, _ = _run_in_memory(config)
  tab = _to_tabular_manifest(manifest_gdf)

  # Build lightweight WGS84 centroids for interactive SVG/Canvas map preview.
  sample_aois = aoi_gdf.head(max_map_points)
  centroids = sample_aois.geometry.centroid
  try:
    tf = Transformer.from_crs(config.projection.crs, "EPSG:4326", always_xy=True)
    lons, lats = tf.transform(centroids.x.to_numpy(), centroids.y.to_numpy())
  except Exception:  # pylint: disable=broad-except
    lons = centroids.x.to_numpy()
    lats = centroids.y.to_numpy()

  # Map each AOI to its sensor summary for map coloring.
  aoi_sensor_map = (
      manifest_gdf.groupby("aoi_id")["sensor_id"]
      .apply(lambda s: "paired" if len(set(s)) > 1 else str(s.iloc[0]))
      .to_dict()
  )

  map_points: list[dict[str, Any]] = []
  for (_, row), lon, lat in zip(sample_aois.iterrows(), lons, lats):
    if math.isnan(float(lon)) or math.isnan(float(lat)):
      continue
    aid = str(row["aoi_id"])
    map_points.append({
        "aoi_id": aid,
        "lon": round(float(lon), 5),
        "lat": round(float(lat), 5),
        "split": str(row["split"]),
        "class_label": str(row["class_label"]),
        "sensor": str(aoi_sensor_map.get(aid, "unassigned")),
        "group_id": str(row["group_id"]),
    })

  sample_rows: list[dict[str, Any]] = []
  for _, row in tab.head(max_sample_rows).iterrows():
    rec: dict[str, Any] = {}
    for col in tab.columns:
      val = row[col]
      if val is None or (isinstance(val, float) and math.isnan(val)) or pd.isna(val):
        rec[col] = None
      elif hasattr(val, "item"):
        rec[col] = val.item()
      else:
        rec[col] = val
    sample_rows.append(rec)

  paired_aois = int(manifest_gdf.loc[manifest_gdf["is_paired"], "aoi_id"].nunique())

  return {
      "ok": True,
      "elapsed_seconds": round(time.perf_counter() - t0, 3),
      "total_aois": int(len(aoi_gdf)),
      "total_manifest_rows": int(len(manifest_gdf)),
      "total_groups": int(aoi_gdf["group_id"].nunique()),
      "paired_aois": paired_aois,
      "counts_by_class": _count_dict(aoi_gdf["class_label"]),
      "counts_by_split": _count_dict(aoi_gdf["split"]),
      "counts_by_sensor": _count_dict(manifest_gdf["sensor_id"]),
      "counts_by_source": _count_dict(aoi_gdf["source_name"]),
      "columns": list(tab.columns),
      "sample_rows": sample_rows,
      "map_points": map_points,
      "map_truncated": len(aoi_gdf) > max_map_points,
  }


def build_modular_inventory(config: ModularInventoryConfig) -> ModularInventoryReport:
  """Executes the modular inventory build and writes all configured outputs."""
  t0 = time.perf_counter()
  aoi_gdf, manifest_gdf, loaded_vectors = _run_in_memory(config)

  out_dir = config.output_dir.expanduser().resolve()
  out_dir.mkdir(parents=True, exist_ok=True)
  formats = {f.lower() for f in config.export_formats}

  gpkg_path: Path | None = None
  if "gpkg" in formats:
    layers: list[tuple[str, gpd.GeoDataFrame]] = [("aois", aoi_gdf)]
    if config.sensors.enabled:
      layers.append(("acquisition_manifest", manifest_gdf))

    layout = config.organization.layer_layout
    if layout in ("by_split", "by_split_and_sensor"):
      for split_name, grp in aoi_gdf.groupby("split", sort=True):
        layers.append((f"split_{_safe_layer_name(str(split_name))}", grp))
    if layout in ("by_sensor", "by_split_and_sensor") and config.sensors.enabled:
      for sensor_name, grp in manifest_gdf.groupby("sensor_id", sort=True):
        layers.append((f"sensor_{_safe_layer_name(str(sensor_name))}", grp))

    for src_name, src_gdf in loaded_vectors.items():
      layers.append((f"source_{_safe_layer_name(src_name)}", src_gdf))

    gpkg_path = _atomic_write_gpkg(config.output_gpkg_path, layers)

  tab = _to_tabular_manifest(manifest_gdf)
  parquet_path: Path | None = None
  csv_path: Path | None = None

  if "parquet" in formats:
    parquet_path = out_dir / "inventory_manifest.parquet"
    tab.to_parquet(parquet_path, index=False)

  if "csv" in formats:
    csv_path = out_dir / "inventory_manifest.csv"
    tab.to_csv(csv_path, index=False)

    # Also emit per-split / per-sensor CSV slices when requested by layer_layout.
    layout = config.organization.layer_layout
    if layout in ("by_split", "by_split_and_sensor"):
      splits_dir = out_dir / "splits"
      splits_dir.mkdir(parents=True, exist_ok=True)
      for split_name, grp in tab.groupby("split", sort=True):
        grp.to_csv(splits_dir / f"{_safe_layer_name(str(split_name))}.csv", index=False)
    if layout in ("by_sensor", "by_split_and_sensor") and config.sensors.enabled:
      sensors_dir = out_dir / "sensors"
      sensors_dir.mkdir(parents=True, exist_ok=True)
      for sensor_name, grp in tab.groupby("sensor_id", sort=True):
        grp.to_csv(sensors_dir / f"{_safe_layer_name(str(sensor_name))}.csv", index=False)

  if "geojson" in formats:
    aoi_gdf.to_crs("EPSG:4326").to_file(out_dir / "inventory_aois.geojson", driver="GeoJSON")

  cfg_snapshot = save_modular_config(config, out_dir / "inventory_config.yaml")
  paired_aois = int(manifest_gdf.loc[manifest_gdf["is_paired"], "aoi_id"].nunique())

  report = ModularInventoryReport(
      name=config.name,
      output_dir=out_dir,
      output_gpkg_path=gpkg_path,
      manifest_parquet_path=parquet_path,
      manifest_csv_path=csv_path,
      config_snapshot_path=cfg_snapshot,
      summary_json_path=out_dir / "inventory_summary.json",
      total_aois=int(len(aoi_gdf)),
      total_manifest_rows=int(len(manifest_gdf)),
      total_groups=int(aoi_gdf["group_id"].nunique()),
      counts_by_class=_count_dict(aoi_gdf["class_label"]),
      counts_by_split=_count_dict(aoi_gdf["split"]),
      counts_by_sensor=_count_dict(manifest_gdf["sensor_id"]),
      counts_by_source=_count_dict(aoi_gdf["source_name"]),
      paired_aois=paired_aois,
      elapsed_seconds=time.perf_counter() - t0,
  )

  report.summary_json_path.write_text(
      json.dumps(report.to_dict(), indent=2, ensure_ascii=False) + "\n",
      encoding="utf-8",
  )
  try:
    from inventory.manifest import scan_and_build_inventory_main  # pylint: disable=import-outside-toplevel

    scan_and_build_inventory_main(out_dir, save=True)
  except Exception as exc:  # pylint: disable=broad-except
    logger.warning("Could not write inventory_main.json: %s", exc)
  logger.info("\n%s", report.summary_text())
  return report
