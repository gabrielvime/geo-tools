"""Inventory-driven spatial planner for web-tile datasets (Google, Bing, OSM, custom).

Accepts any of:
  1. `sampling_plan_gpkg` (reuses M01–M08 spatial groups and train/val/test splits)
  2. `inventory_gpkg` (`aoi_candidates` + optional `aoi_negatives`, group-split by `block_id`)
  3. `aoi_vector_path` (arbitrary GeoPackage, Shapefile, or GeoJSON; optional subdivision)
and produces a standardized manifest compatible with `webtiles.pipeline` and `review`.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import geopandas as gpd
import pandas as pd

from webtiles.config import WebTileDatasetConfig, WebTileProviderConfig

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PlannedWebTileManifest:
  """Planned multi-provider acquisition manifest and AOI geometry bounds map."""

  manifest_df: pd.DataFrame
  aoi_bounds_map: dict[str, tuple[float, float, float, float]]
  aoi_geometries_gdf: gpd.GeoDataFrame


def format_webtile_sample_id(provider_id: str, aoi_id: str) -> str:
  """Canonical sample ID `<PROVIDER>_<AOI_ID>`, matching CBERS/Sentinel naming."""
  return f"{str(provider_id).strip().upper()}_{str(aoi_id).strip()}"


def _assign_group_splits(
    gdf: gpd.GeoDataFrame,
    *,
    split_ratios: dict[str, float],
    seed: int,
) -> pd.Series:
  """Assigns deterministic group-exclusive train/val/test splits (zero spatial leakage)."""
  train_r = float(split_ratios.get("train", 0.70))
  val_r = float(split_ratios.get("val", 0.15))
  test_r = float(split_ratios.get("test", 0.15))
  total_r = train_r + val_r + test_r
  if total_r <= 0:
    raise ValueError(f"split_ratios sum must be > 0, got {split_ratios}")
  train_p = train_r / total_r
  val_p = val_r / total_r

  group_col = "group_id" if "group_id" in gdf.columns else (
      "block_id" if "block_id" in gdf.columns else "aoi_id"
  )
  unique_groups = sorted({str(g) for g in gdf[group_col].tolist()})

  # Deterministic shuffle via SHA-256(seed|group) so results are stable across Python versions.
  ordered = sorted(
      unique_groups,
      key=lambda g: hashlib.sha256(f"{seed}|{g}".encode("utf-8")).hexdigest(),
  )
  n_groups = len(ordered)
  n_train = max(1, int(round(n_groups * train_p))) if n_groups >= 1 else 0
  n_val = int(round(n_groups * val_p)) if n_groups >= 2 else 0
  if n_train + n_val > n_groups:
    n_val = max(0, n_groups - n_train)

  group_to_split: dict[str, str] = {}
  for idx, grp in enumerate(ordered):
    if idx < n_train:
      group_to_split[grp] = "train"
    elif idx < n_train + n_val:
      group_to_split[grp] = "val"
    else:
      group_to_split[grp] = "test"
  return gdf[group_col].astype(str).map(group_to_split)


def _load_aois_from_inventory_gpkg(cfg: WebTileDatasetConfig) -> gpd.GeoDataFrame:
  inv_path = cfg.inventory.inventory_gpkg
  assert inv_path is not None and inv_path.is_file()
  frames: list[gpd.GeoDataFrame] = []

  pos = gpd.read_file(inv_path, layer=cfg.inventory.positives_layer)
  if not pos.empty:
    pos = pos.copy()
    if "class_candidate" not in pos.columns:
      pos["class_candidate"] = "positive"
    frames.append(pos)

  if cfg.inventory.include_negatives:
    try:
      neg = gpd.read_file(inv_path, layer=cfg.inventory.negatives_layer)
      if not neg.empty:
        neg = neg.copy()
        if "class_candidate" not in neg.columns:
          neg["class_candidate"] = "negative"
        frames.append(neg)
    except Exception:  # pylint: disable=broad-except
      logger.info("No negatives layer %r found in %s; continuing with positives only.", cfg.inventory.negatives_layer, inv_path)

  if not frames:
    raise ValueError(f"No AOI features found in {inv_path}.")
  return gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), crs=frames[0].crs)


def _subdivide_geometries(
    gdf: gpd.GeoDataFrame,
    *,
    crs: str = "EPSG:3857",
    tile_size_m: float = 1024.0,
    overlap_m: float = 51.2,
) -> list[gpd.GeoDataFrame]:
  """Subdivides large polygons into intersecting square tiles in `crs`."""
  import numpy as np  # pylint: disable=import-outside-toplevel
  from shapely.geometry import box  # pylint: disable=import-outside-toplevel
  from shapely.ops import unary_union  # pylint: disable=import-outside-toplevel

  if overlap_m >= tile_size_m:
    raise ValueError("overlap_m must be strictly less than tile_size_m.")
  projected = gdf.to_crs(crs) if str(gdf.crs) != crs else gdf
  target_geom = unary_union(projected.geometry)
  minx, miny, maxx, maxy = projected.total_bounds
  step = tile_size_m - overlap_m

  parts: list[gpd.GeoDataFrame] = []
  for x in np.arange(minx, maxx, step):
    for y in np.arange(miny, maxy, step):
      tile_box = box(x, y, x + tile_size_m, y + tile_size_m)
      if target_geom.intersects(tile_box):
        parts.append(gpd.GeoDataFrame({"geometry": [tile_box]}, crs=crs))
  return parts


def _load_aois_from_custom_vector(cfg: WebTileDatasetConfig) -> gpd.GeoDataFrame:
  vec_path = cfg.inventory.aoi_vector_path
  assert vec_path is not None and vec_path.is_file()
  gdf = gpd.read_file(vec_path)
  if gdf.empty:
    raise ValueError(f"No geometries found in {vec_path}.")
  if gdf.crs is None:
    gdf = gdf.set_crs(cfg.grid.crs)

  if cfg.inventory.subdivide_large_polygons:
    parts = _subdivide_geometries(gdf, crs="EPSG:3857")
    rows: list[dict[str, Any]] = []
    stem = vec_path.stem
    for idx, part_gdf in enumerate(parts):
      geom = part_gdf.geometry.iloc[0]
      rows.append({
          "aoi_id": f"{stem}_P{idx:04d}",
          "group_id": stem,
          "block_id": stem,
          "class_candidate": "positive",
          "source_type": "custom_vector_tile",
          "geometry": geom,
      })
    return gpd.GeoDataFrame(rows, crs="EPSG:3857")

  gdf = gdf.copy()
  id_col = cfg.inventory.id_column
  if id_col and id_col in gdf.columns:
    gdf["aoi_id"] = gdf[id_col].astype(str)
  elif "aoi_id" not in gdf.columns:
    gdf["aoi_id"] = [f"{vec_path.stem}_{i:05d}" for i in range(len(gdf))]
  if "class_candidate" not in gdf.columns:
    gdf["class_candidate"] = "positive"
  if "source_type" not in gdf.columns:
    gdf["source_type"] = "custom_vector"
  return gdf


def load_base_aois(cfg: WebTileDatasetConfig) -> gpd.GeoDataFrame:
  """Loads and normalizes base AOI polygons in `cfg.grid.crs`."""
  inv = cfg.inventory
  if inv.sampling_plan_gpkg is not None and inv.sampling_plan_gpkg.is_file():
    gdf = gpd.read_file(inv.sampling_plan_gpkg)
  elif inv.inventory_gpkg is not None and inv.inventory_gpkg.is_file():
    gdf = _load_aois_from_inventory_gpkg(cfg)
  elif inv.aoi_vector_path is not None and inv.aoi_vector_path.is_file():
    gdf = _load_aois_from_custom_vector(cfg)
  else:
    raise FileNotFoundError(
        "No valid AOI input found. Configure one of inventory.sampling_plan_gpkg, "
        "inventory.inventory_gpkg, or inventory.aoi_vector_path."
    )

  if gdf.crs is None:
    gdf = gdf.set_crs(cfg.grid.crs)
  if str(gdf.crs) != str(cfg.grid.crs):
    gdf = gdf.to_crs(cfg.grid.crs)

  gdf = gdf[gdf.geometry.notna() & (~gdf.geometry.is_empty)].copy()
  if "aoi_id" not in gdf.columns:
    gdf["aoi_id"] = [f"AOI_{i:06d}" for i in range(len(gdf))]
  gdf["aoi_id"] = gdf["aoi_id"].astype(str)
  gdf = gdf.drop_duplicates(subset=["aoi_id"]).sort_values("aoi_id").reset_index(drop=True)

  if "block_id" not in gdf.columns:
    gdf["block_id"] = gdf["aoi_id"]
  if "group_id" not in gdf.columns:
    gdf["group_id"] = gdf["block_id"].astype(str)
  if "class_candidate" not in gdf.columns:
    gdf["class_candidate"] = "positive"
  if "source_type" not in gdf.columns:
    gdf["source_type"] = "inventory"

  if "split" not in gdf.columns or gdf["split"].isna().any():
    gdf["split"] = _assign_group_splits(
        gdf,
        split_ratios=inv.split_ratios,
        seed=inv.seed,
    )

  if inv.max_aois is not None and len(gdf) > inv.max_aois:
    # Deterministic stratified head preserving splits and classes.
    gdf = (
        gdf.assign(
            _ord=gdf["aoi_id"].map(
                lambda x: hashlib.sha256(f"{inv.seed}|{x}".encode("utf-8")).hexdigest()
            )
        )
        .sort_values(["split", "class_candidate", "_ord"])
        .head(inv.max_aois)
        .drop(columns=["_ord"])
        .sort_values("aoi_id")
        .reset_index(drop=True)
    )
  return gdf


def plan_webtiles_manifest(
    cfg: WebTileDatasetConfig,
    *,
    provider_filter: list[str] | None = None,
) -> PlannedWebTileManifest:
  """Plans the full per-provider acquisition manifest from the configured inventory."""
  providers: list[WebTileProviderConfig] = cfg.enabled_providers(provider_filter)
  if not providers:
    raise ValueError(f"No enabled providers match filter={provider_filter!r}.")

  aois_gdf = load_base_aois(cfg)
  bounds_map: dict[str, tuple[float, float, float, float]] = {
      str(r.aoi_id): tuple(float(v) for v in r.geometry.bounds)
      for r in aois_gdf[["aoi_id", "geometry"]].itertuples(index=False)
  }

  pair_enabled = cfg.inventory.pair_providers_in_test and len(providers) >= 2
  rows: list[dict[str, Any]] = []
  for r in aois_gdf.itertuples(index=False):
    aoi_id = str(r.aoi_id)
    split = str(r.split)
    group_id = str(r.group_id)
    block_id = str(r.block_id)
    class_cand = str(r.class_candidate)
    source_type = str(r.source_type)
    pair_id = f"WT_PAIR_{aoi_id}" if (pair_enabled and split == "test") else None

    for prov in providers:
      spec = prov.to_spec()
      sample_id = format_webtile_sample_id(spec.provider_id, aoi_id)
      rows.append({
          "sample_id": sample_id,
          "aoi_id": aoi_id,
          "sensor_id": spec.provider_id,
          "provider_style": spec.style,
          "provider_display_name": spec.display_name,
          "zoom_config": str(prov.zoom),
          "split": split,
          "group_id": group_id,
          "block_id": block_id,
          "source_type": source_type,
          "class_candidate": class_cand,
          "pair_id": pair_id,
      })

  manifest_df = pd.DataFrame(rows)
  return PlannedWebTileManifest(
      manifest_df=manifest_df,
      aoi_bounds_map=bounds_map,
      aoi_geometries_gdf=aois_gdf,
  )
