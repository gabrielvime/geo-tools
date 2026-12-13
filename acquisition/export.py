"""P07: Quality flags, N/V masks, atomic GeoTIFF export + verification, and pair audits.

Implements pilot specification §10, §11, and §12:
  - `quality_flags.tif` UInt8 bitmask:
      bit 0 (1): cloud
      bit 1 (2): obstructive shadow
      bit 2 (4): obstructive defect / saturation
      bit 3 (8): inconclusive / unknown quality
      bit 4 (16): confirmed snow / ice
  - `nodata_mask.tif` UInt8: 1 = originally invalid/warp-affected, 0 = valid.
  - `validity_mask.tif` UInt8: `V = (~N) & (quality_flags == 0)` (1 = usable, 0 = exclude).
  - Atomic GeoTIFF writing (tiled 256x256, DEFLATE, predictor 3 for Float32 /
    predictor 2 for UInt8, no NoData tag, exact band descriptions) followed by
    reopen verification of dtype, CRS, affine, shape, finiteness, range, and SHA-256.
  - Pair geometry and 5x5 CBERS degradation diagnostics (§11).
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
import shapely
from PIL import Image, ImageDraw
from rasterio.crs import CRS
from rasterio.enums import Resampling
from rasterio.features import rasterize
from rasterio.warp import reproject
from shapely.geometry import Polygon, box

from acquisition.config import sha256_file
from acquisition.geometry import TargetGridSpec

FLAG_CLOUD = 1 << 0
FLAG_SHADOW = 1 << 1
FLAG_DEFECT = 1 << 2
FLAG_UNKNOWN = 1 << 3
FLAG_SNOW_ICE = 1 << 4


@dataclass(frozen=True)
class QualityMasksResult:
  """Provisional or reviewed N, cloud/shadow, V, and quality_flags arrays + fractions."""

  nodata_u8: np.ndarray
  cloud_shadow_u8: np.ndarray
  quality_flags_u8: np.ndarray
  validity_u8: np.ndarray
  numeric_valid_fraction: float
  aoi_cloud_fraction: float | None
  aoi_shadow_fraction: float | None
  cloud_shadow_fraction: float | None
  valid_pixel_count: int
  valid_fraction: float | None
  atmospheric_review_status: str  # "pending" | "scl_provisional" | "reviewed"
  scl_histogram: dict[str, int] | None
  manual_mask_source: str = "none"
  manual_mask_path: str | None = None
  manual_mask_sha256: str | None = None


@dataclass(frozen=True)
class ExportedAttemptFiles:
  """Paths, SHA-256 checksums, and verification flags for one exported attempt."""

  image_path: Path
  image_sha256: str
  nodata_mask_path: Path
  nodata_mask_sha256: str
  cloud_shadow_mask_path: Path
  cloud_shadow_mask_sha256: str
  validity_mask_path: Path
  validity_mask_sha256: str
  quality_flags_path: Path
  quality_flags_sha256: str
  bytes_stored: int
  grid_pass: bool
  finite_pass: bool
  range_pass: bool
  mask_pass: bool


def _extract_polygons(geom: Any) -> list[Polygon]:
  """Extracts non-empty polygonal components with positive area from any geometry."""
  if geom is None or geom.is_empty:
    return []
  gtype = geom.geom_type
  if gtype == "Polygon":
    return [geom] if geom.area > 0.0 else []
  if gtype in ("MultiPolygon", "GeometryCollection"):
    out: list[Polygon] = []
    for sub in geom.geoms:
      out.extend(_extract_polygons(sub))
    return out
  return []


def clean_and_clip_mask_geometries(
    geoms: list[Any],
    aoi_bounds: tuple[float, float, float, float],
    *,
    dissolve: bool = True,
) -> tuple[list[Polygon], dict[str, Any]]:
  """Repairs invalid geometries, clips to AOI bounds, and optionally dissolves overlaps.

  Args:
    geoms: Raw Shapely geometries loaded from a QGIS vector mask.
    aoi_bounds: `(minx, miny, maxx, maxy)` bounding box of the target AOI grid.
    dissolve: If True, merges overlapping/touching polygons via `unary_union`
      and explodes the result into clean, disjoint `Polygon` parts.

  Returns:
    Tuple `(clean_polygons, hygiene_stats)` where every output polygon is valid,
    has positive area, lies strictly inside `aoi_bounds`, and (when `dissolve`
    is True) has zero pairwise interior overlaps.
  """
  aoi_box = box(*aoi_bounds)
  valid_inputs = [g for g in geoms if g is not None and not g.is_empty]
  raw_count = len(valid_inputs)
  if raw_count == 0:
    return [], {
        "raw_polygon_count": 0,
        "invalid_repaired_count": 0,
        "out_of_bounds_clipped_count": 0,
        "overlapping_pairs_count": 0,
        "final_polygon_count": 0,
        "area_before_clip_m2": 0.0,
        "area_after_clip_m2": 0.0,
        "area_clipped_m2": 0.0,
    }

  invalid_count = 0
  repaired: list[Polygon] = []
  for g in valid_inputs:
    if not g.is_valid:
      invalid_count += 1
      g = shapely.make_valid(g)
    repaired.extend(_extract_polygons(g))

  out_of_bounds_count = 0
  overlapping_pairs = 0
  for i in range(len(repaired)):
    if not aoi_box.contains(repaired[i]):
      out_of_bounds_count += 1
    for j in range(i + 1, len(repaired)):
      if repaired[i].intersects(repaired[j]):
        overlapping_pairs += 1

  union_before = shapely.unary_union(repaired) if repaired else None
  area_before = float(union_before.area) if union_before is not None else 0.0

  clipped_parts: list[Polygon] = []
  for poly in repaired:
    inter = poly.intersection(aoi_box)
    clipped_parts.extend(_extract_polygons(inter))

  if not clipped_parts:
    return [], {
        "raw_polygon_count": raw_count,
        "invalid_repaired_count": invalid_count,
        "out_of_bounds_clipped_count": out_of_bounds_count,
        "overlapping_pairs_count": overlapping_pairs,
        "final_polygon_count": 0,
        "area_before_clip_m2": area_before,
        "area_after_clip_m2": 0.0,
        "area_clipped_m2": area_before,
    }

  if dissolve:
    merged = shapely.unary_union(clipped_parts)
    if not merged.is_valid:
      merged = shapely.make_valid(merged)
    final_polys = _extract_polygons(merged)
  else:
    final_polys = clipped_parts

  area_after = float(sum(p.area for p in final_polys))
  stats = {
      "raw_polygon_count": raw_count,
      "invalid_repaired_count": invalid_count,
      "out_of_bounds_clipped_count": out_of_bounds_count,
      "overlapping_pairs_count": overlapping_pairs,
      "final_polygon_count": len(final_polys),
      "area_before_clip_m2": area_before,
      "area_after_clip_m2": area_after,
      "area_clipped_m2": max(0.0, area_before - area_after),
  }
  return final_polys, stats


def write_clean_vector_mask(
    gpkg_path: Path,
    polygons: list[Polygon],
    *,
    layer: str,
    crs: str,
    attributes: dict[str, Any] | None = None,
) -> str:
  """Writes a sanitized single-layer Polygon/MultiPolygon GeoPackage atomically."""
  gpkg_path.parent.mkdir(parents=True, exist_ok=True)
  attrs = attributes or {}
  if polygons:
    rows = []
    for idx, poly in enumerate(polygons, start=1):
      rec = {"part_id": idx, "area_m2": float(poly.area), **attrs, "geometry": poly}
      rows.append(rec)
    gdf = gpd.GeoDataFrame(rows, crs=crs)
  else:
    cols: dict[str, Any] = {
        "part_id": pd.Series(dtype="int64"),
        "area_m2": pd.Series(dtype="float64"),
    }
    for k, v in attrs.items():
      cols[k] = pd.Series(dtype="int64" if isinstance(v, int) else "object")
    cols["geometry"] = gpd.GeoSeries([], crs=crs)
    gdf = gpd.GeoDataFrame(cols, crs=crs)

  tmp = gpkg_path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp.gpkg")
  if tmp.exists():
    tmp.unlink()
  gdf.to_file(tmp, layer=layer, driver="GPKG", geometry_type="MultiPolygon")
  tmp.replace(gpkg_path)
  return sha256_file(gpkg_path)


def load_manual_cloud_shadow_mask(
    manual_mask_path: Path,
    grid: TargetGridSpec,
) -> tuple[np.ndarray, np.ndarray, str, str | None]:
  """Loads a QGIS-authored binary raster (.tif) or polygon (.gpkg/.shp/.geojson) mask.

  Conventions supported:
    - Raster (.tif/.tiff): 0 = clear, 1 = cloud (or combined cloud/shadow),
      2 = shadow, 3 = cloud + shadow (any value > 0 marks obstruction).
    - Vector (.gpkg/.shp/.geojson): polygons in layer `cloud_shadow_polygons`
      (or default layer). Optional attribute `mask_class` (`cloud` | `shadow`);
      unspecified polygons default to `cloud`.

  Returns:
    Tuple `(cloud_hw_bool, shadow_hw_bool, source_type, file_sha256)`.
    If a vector file exists with 0 polygons, returns empty masks and `source_type="none"`.
  """
  shape_hw = (grid.height, grid.width)
  empty = np.zeros(shape_hw, dtype=bool)
  if not manual_mask_path.is_file():
    return empty, empty.copy(), "none", None

  suffix = manual_mask_path.suffix.lower()
  file_sha = sha256_file(manual_mask_path)

  if suffix in (".tif", ".tiff"):
    with rasterio.open(manual_mask_path) as src:
      src_arr = src.read(1)
      expected_crs = CRS.from_user_input(grid.crs)
      same_grid = (
          src.crs == expected_crs
          and src.height == grid.height
          and src.width == grid.width
          and all(
              abs(a - b) <= 1e-6
              for a, b in zip(tuple(src.transform)[:6], tuple(grid.transform)[:6])
          )
      )
      if same_grid:
        aligned = src_arr.astype(np.uint8, copy=False)
      else:
        aligned = np.zeros(shape_hw, dtype=np.uint8)
        reproject(
            source=src_arr.astype(np.uint8, copy=False),
            destination=aligned,
            src_transform=src.transform,
            src_crs=src.crs,
            dst_transform=grid.transform,
            dst_crs=expected_crs,
            resampling=Resampling.nearest,
            src_nodata=0,
            dst_nodata=0,
        )
    cloud_hw = (aligned == 1) | (aligned >= 3)
    shadow_hw = (aligned == 2) | (aligned == 3)
    return cloud_hw, shadow_hw, "qgis_raster", file_sha

  if suffix in (".gpkg", ".shp", ".geojson", ".json"):
    try:
      gdf = gpd.read_file(manual_mask_path, layer="cloud_shadow_polygons")
    except Exception:  # pylint: disable=broad-except
      gdf = gpd.read_file(manual_mask_path)

    if gdf.empty or gdf.geometry.isna().all():
      return empty, empty.copy(), "none", None

    gdf = gdf[gdf.geometry.notna() & (~gdf.geometry.is_empty)].copy()
    if gdf.empty:
      return empty, empty.copy(), "none", None

    if gdf.crs is not None and CRS.from_user_input(gdf.crs) != CRS.from_user_input(grid.crs):
      gdf = gdf.to_crs(grid.crs)

    class_col = None
    for col in ("mask_class", "class", "type", "classe"):
      if col in gdf.columns:
        class_col = col
        break

    cloud_raw = []
    shadow_raw = []
    for rec in gdf.itertuples(index=False):
      geom = rec.geometry
      cls_val = str(getattr(rec, class_col, "cloud") or "cloud").strip().lower() if class_col else "cloud"
      if cls_val in ("shadow", "sombra", "cloud_shadow"):
        shadow_raw.append(geom)
      else:
        cloud_raw.append(geom)

    cloud_clean, _ = clean_and_clip_mask_geometries(cloud_raw, grid.bounds, dissolve=True)
    shadow_clean, _ = clean_and_clip_mask_geometries(shadow_raw, grid.bounds, dissolve=True)
    cloud_geoms = [(g, 1) for g in cloud_clean]
    shadow_geoms = [(g, 1) for g in shadow_clean]

    cloud_hw = (
        rasterize(
            cloud_geoms,
            out_shape=shape_hw,
            transform=grid.transform,
            fill=0,
            dtype="uint8",
        ) > 0
        if cloud_geoms
        else empty.copy()
    )
    shadow_hw = (
        rasterize(
            shadow_geoms,
            out_shape=shape_hw,
            transform=grid.transform,
            fill=0,
            dtype="uint8",
        ) > 0
        if shadow_geoms
        else empty.copy()
    )
    return cloud_hw, shadow_hw, "qgis_vector", file_sha

  raise ValueError(f"Unsupported manual mask format: {manual_mask_path}")


def load_manual_mining_mask(
    mask_path: Path,
    grid: TargetGridSpec,
) -> tuple[np.ndarray, str, str | None]:
  """Loads a QGIS-authored binary mining mask from vector (.gpkg/.shp) or raster (.tif).

  Returns:
    Tuple `(mining_hw_bool, source_type, file_sha256)` where `source_type` is
    `"qgis_vector"`, `"qgis_raster"`, or `"none"` (if empty/unannotated).
  """
  shape_hw = (grid.height, grid.width)
  empty = np.zeros(shape_hw, dtype=bool)
  if not mask_path.is_file():
    return empty, "none", None

  suffix = mask_path.suffix.lower()
  file_sha = sha256_file(mask_path)

  if suffix in (".tif", ".tiff"):
    with rasterio.open(mask_path) as src:
      src_arr = src.read(1)
      expected_crs = CRS.from_user_input(grid.crs)
      same_grid = (
          src.crs == expected_crs
          and src.height == grid.height
          and src.width == grid.width
          and all(
              abs(a - b) <= 1e-6
              for a, b in zip(tuple(src.transform)[:6], tuple(grid.transform)[:6])
          )
      )
      if same_grid:
        aligned = src_arr.astype(np.uint8, copy=False)
      else:
        aligned = np.zeros(shape_hw, dtype=np.uint8)
        reproject(
            source=src_arr.astype(np.uint8, copy=False),
            destination=aligned,
            src_transform=src.transform,
            src_crs=src.crs,
            dst_transform=grid.transform,
            dst_crs=expected_crs,
            resampling=Resampling.nearest,
            src_nodata=0,
            dst_nodata=0,
        )
    mining_hw = aligned > 0
    if not np.any(mining_hw):
      return empty, "none", None
    return mining_hw, "qgis_raster", file_sha

  if suffix in (".gpkg", ".shp", ".geojson", ".json"):
    try:
      gdf = gpd.read_file(mask_path, layer="mining_polygons")
    except Exception:  # pylint: disable=broad-except
      gdf = gpd.read_file(mask_path)

    if gdf.empty or gdf.geometry.isna().all():
      return empty, "none", None
    gdf = gdf[gdf.geometry.notna() & (~gdf.geometry.is_empty)].copy()
    if gdf.empty:
      return empty, "none", None

    if gdf.crs is not None and CRS.from_user_input(gdf.crs) != CRS.from_user_input(grid.crs):
      gdf = gdf.to_crs(grid.crs)

    clean_polys, _ = clean_and_clip_mask_geometries(
        list(gdf.geometry), grid.bounds, dissolve=True
    )
    if not clean_polys:
      return empty, "none", None
    geoms = [(geom, 1) for geom in clean_polys]
    mining_hw = (
        rasterize(
            geoms,
            out_shape=shape_hw,
            transform=grid.transform,
            fill=0,
            dtype="uint8",
        ) > 0
    )
    return mining_hw, "qgis_vector", file_sha

  raise ValueError(f"Unsupported manual mining mask format: {mask_path}")


def build_quality_masks(
    nodata_mask_hw: np.ndarray,
    *,
    sensor_id: str,
    scl_hw: np.ndarray | None = None,
    scl_support_hw: np.ndarray | None = None,
    manual_cloud_hw: np.ndarray | None = None,
    manual_shadow_hw: np.ndarray | None = None,
    manual_mask_source: str = "none",
    manual_mask_path: str | None = None,
    manual_mask_sha256: str | None = None,
) -> QualityMasksResult:
  """Builds `nodata_mask`, binary `cloud_shadow_mask`, `quality_flags`, and `validity_mask`.

  When no atmospheric classification exists yet (e.g., CBERS prior to manual
  review), `cloud_fraction`, `shadow_fraction`, `cloud_shadow_fraction`, and
  `valid_fraction` remain `None` (`atmospheric_review_status="pending"`), while
  `numeric_valid_fraction` always reports the radiometrically valid fraction `~N`.
  """
  n_bool = nodata_mask_hw.astype(bool, copy=False)
  flags = np.zeros(n_bool.shape, dtype=np.uint8)
  scl_hist: dict[str, int] | None = None
  cloud_mask = np.zeros(n_bool.shape, dtype=bool)
  shadow_mask = np.zeros(n_bool.shape, dtype=bool)
  has_scl = sensor_id == "sentinel" and scl_hw is not None
  has_manual = manual_cloud_hw is not None or manual_shadow_hw is not None
  has_atmospheric_info = has_scl or has_manual
  total_px = int(n_bool.size)
  numeric_valid_fraction = (
      float(np.count_nonzero(~n_bool)) / total_px if total_px else 0.0
  )

  if has_scl:
    scl_u8 = scl_hw.astype(np.uint8, copy=False)
    scl_ok = (
        scl_support_hw.astype(bool, copy=False)
        if scl_support_hw is not None
        else np.ones(n_bool.shape, dtype=bool)
    )
    scl_hist = {str(code): int(np.count_nonzero(scl_ok & (scl_u8 == code))) for code in range(12)}
    scl_hist["unsupported"] = int(np.count_nonzero(~scl_ok))

    # Map initial SCL codes to quality_flags bits (2 & 7 are kept for human review, §10.1).
    cloud_mask |= scl_ok & np.isin(scl_u8, (8, 9, 10))
    shadow_mask |= scl_ok & (scl_u8 == 3)
    defect_mask = scl_ok & (scl_u8 == 1)
    unknown_mask = (~scl_ok) | (scl_ok & (scl_u8 == 0))
    snow_mask = scl_ok & (scl_u8 == 11)

    flags[defect_mask] |= FLAG_DEFECT
    flags[unknown_mask] |= FLAG_UNKNOWN
    flags[snow_mask] |= FLAG_SNOW_ICE

  if manual_cloud_hw is not None:
    cloud_mask |= manual_cloud_hw.astype(bool, copy=False)
  if manual_shadow_hw is not None:
    shadow_mask |= manual_shadow_hw.astype(bool, copy=False)

  flags[cloud_mask] |= FLAG_CLOUD
  flags[shadow_mask] |= FLAG_SHADOW

  cloud_shadow_bool = cloud_mask | shadow_mask
  # Invariant (§10.3): V = (~N) & (~cloud_shadow) & (quality_flags == 0); N=1 always implies V=0.
  v_bool = (~n_bool) & (~cloud_shadow_bool) & (flags == 0)
  valid_count = int(np.count_nonzero(v_bool))

  if has_manual:
    atm_status = "reviewed"
  elif has_scl:
    atm_status = "scl_provisional"
  else:
    atm_status = "pending"

  if has_atmospheric_info and total_px:
    cloud_frac: float | None = float(np.count_nonzero(cloud_mask)) / total_px
    shadow_frac: float | None = float(np.count_nonzero(shadow_mask)) / total_px
    cs_frac: float | None = float(np.count_nonzero(cloud_shadow_bool)) / total_px
    valid_frac: float | None = valid_count / total_px
  else:
    cloud_frac = None
    shadow_frac = None
    cs_frac = None
    valid_frac = None

  return QualityMasksResult(
      nodata_u8=n_bool.astype(np.uint8),
      cloud_shadow_u8=cloud_shadow_bool.astype(np.uint8),
      quality_flags_u8=flags,
      validity_u8=v_bool.astype(np.uint8),
      numeric_valid_fraction=numeric_valid_fraction,
      aoi_cloud_fraction=cloud_frac,
      aoi_shadow_fraction=shadow_frac,
      cloud_shadow_fraction=cs_frac,
      valid_pixel_count=valid_count,
      valid_fraction=valid_frac,
      atmospheric_review_status=atm_status,
      scl_histogram=scl_hist,
      manual_mask_source=manual_mask_source,
      manual_mask_path=manual_mask_path,
      manual_mask_sha256=manual_mask_sha256,
  )


def _write_geotiff_atomic(
    path: Path,
    arr_chw: np.ndarray,
    grid: TargetGridSpec,
    band_descriptions: tuple[str, ...],
    *,
    dtype: str,
    predictor: int,
    unit_tag: str | None = None,
) -> str:
  """Atomically writes a tiled DEFLATE GeoTIFF with identity scale/offset and no NoData tag."""
  path.parent.mkdir(parents=True, exist_ok=True)
  profile = {
      "driver": "GTiff",
      "height": grid.height,
      "width": grid.width,
      "count": int(arr_chw.shape[0]),
      "dtype": dtype,
      "crs": grid.crs,
      "transform": grid.transform,
      "nodata": None,
      "tiled": True,
      "blockxsize": 256,
      "blockysize": 256,
      "compress": "DEFLATE",
      "predictor": predictor,
  }
  tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tif.part")
  with rasterio.open(tmp, "w", **profile) as dst:
    for idx, desc in enumerate(band_descriptions, start=1):
      dst.write(arr_chw[idx - 1], idx)
      dst.set_band_description(idx, desc)
    dst.scales = (1.0,) * int(arr_chw.shape[0])
    dst.offsets = (0.0,) * int(arr_chw.shape[0])
    if unit_tag is not None:
      dst.update_tags(RADIOMETRIC_UNIT=unit_tag)
  tmp.replace(path)
  return sha256_file(path)


def export_and_verify_attempt(
    *,
    image_chw_f32: np.ndarray,
    masks: QualityMasksResult,
    grid: TargetGridSpec,
    band_names: tuple[str, ...],
    radiometric_unit: str,
    processed_dir: Path,
    quality_dir: Path,
) -> ExportedAttemptFiles:
  """Writes image + N/V/flags GeoTIFFs atomically and reopens to verify all invariants (§12)."""
  image_path = processed_dir / f"{processed_dir.name}.tif"
  nodata_path = quality_dir / "nodata_mask.tif"
  cloud_shadow_path = quality_dir / "cloud_shadow_mask.tif"
  validity_path = quality_dir / "validity_mask.tif"
  flags_path = quality_dir / "quality_flags.tif"

  img_sha = _write_geotiff_atomic(
      image_path,
      image_chw_f32,
      grid,
      band_names,
      dtype="float32",
      predictor=3,
      unit_tag=radiometric_unit,
  )
  n_sha = _write_geotiff_atomic(
      nodata_path,
      masks.nodata_u8[np.newaxis, :, :],
      grid,
      ("NODATA_MASK",),
      dtype="uint8",
      predictor=2,
  )
  cs_sha = _write_geotiff_atomic(
      cloud_shadow_path,
      masks.cloud_shadow_u8[np.newaxis, :, :],
      grid,
      ("CLOUD_SHADOW_MASK",),
      dtype="uint8",
      predictor=2,
  )
  v_sha = _write_geotiff_atomic(
      validity_path,
      masks.validity_u8[np.newaxis, :, :],
      grid,
      ("VALIDITY_MASK",),
      dtype="uint8",
      predictor=2,
  )
  f_sha = _write_geotiff_atomic(
      flags_path,
      masks.quality_flags_u8[np.newaxis, :, :],
      grid,
      ("QUALITY_FLAGS",),
      dtype="uint8",
      predictor=2,
  )

  # Reopen and independently verify every invariant (§12).
  expected_crs = CRS.from_user_input(grid.crs)
  with rasterio.open(image_path) as src:
    img_read = src.read()
    grid_pass = (
        src.crs == expected_crs
        and src.width == grid.width
        and src.height == grid.height
        and src.count == len(band_names)
        and src.dtypes[0] == "float32"
        and src.descriptions == band_names
        and src.nodata is None
        and all(
            abs(a - b) <= 1e-6
            for a, b in zip(tuple(src.transform)[:6], tuple(grid.transform)[:6])
        )
    )
    finite_pass = bool(np.all(np.isfinite(img_read)))
    range_pass = finite_pass and bool(
        float(np.min(img_read)) >= 0.0 and float(np.max(img_read)) <= 1.0
    )

  with (
      rasterio.open(nodata_path) as sn,
      rasterio.open(cloud_shadow_path) as scs,
      rasterio.open(validity_path) as sv,
      rasterio.open(flags_path) as sf,
  ):
    n_read = sn.read(1)
    cs_read = scs.read(1)
    v_read = sv.read(1)
    f_read = sf.read(1)
    mask_pass = (
        sn.crs == expected_crs
        and scs.crs == expected_crs
        and sv.crs == expected_crs
        and sf.crs == expected_crs
        and n_read.shape == (grid.height, grid.width)
        and cs_read.shape == (grid.height, grid.width)
        and v_read.shape == (grid.height, grid.width)
        and f_read.shape == (grid.height, grid.width)
        and set(np.unique(n_read).tolist()).issubset({0, 1})
        and set(np.unique(cs_read).tolist()).issubset({0, 1})
        and set(np.unique(v_read).tolist()).issubset({0, 1})
        and not bool(np.any((n_read == 1) & (v_read == 1)))
        and not bool(np.any((cs_read == 1) & (v_read == 1)))
        and bool(np.array_equal(v_read == 1, (n_read == 0) & (cs_read == 0) & (f_read == 0)))
    )

  if not (grid_pass and finite_pass and range_pass and mask_pass):
    raise ValueError(
        f"EXPORT_INTEGRITY_FAILED: grid={grid_pass}, finite={finite_pass}, "
        f"range={range_pass}, mask={mask_pass}"
    )

  total_bytes = sum(
      p.stat().st_size
      for p in (image_path, nodata_path, cloud_shadow_path, validity_path, flags_path)
  )
  return ExportedAttemptFiles(
      image_path=image_path,
      image_sha256=img_sha,
      nodata_mask_path=nodata_path,
      nodata_mask_sha256=n_sha,
      cloud_shadow_mask_path=cloud_shadow_path,
      cloud_shadow_mask_sha256=cs_sha,
      validity_mask_path=validity_path,
      validity_mask_sha256=v_sha,
      quality_flags_path=flags_path,
      quality_flags_sha256=f_sha,
      bytes_stored=int(total_bytes),
      grid_pass=grid_pass,
      finite_pass=finite_pass,
      range_pass=range_pass,
      mask_pass=mask_pass,
  )


def save_gs_before_after_png(
    *,
    sample_id: str,
    ms_before_chw_unit: np.ndarray,
    fused_after_chw_unit: np.ndarray,
    pan_hw_unit: np.ndarray,
    valid_hw: np.ndarray,
    gs_stats: dict[str, Any],
    output_png: Path,
    panel_size: int = 300,
    zoom_px: int = 256,
) -> Path:
  """Saves a side-by-side before/after Gram-Schmidt visual comparison PNG (global + zoom)."""
  h, w = valid_hw.shape

  def _compute_bounds(arr3: np.ndarray) -> list[tuple[float, float]]:
    bounds_c = []
    for c in range(3):
      vals = arr3[c][valid_hw & np.isfinite(arr3[c])]
      if vals.size == 0:
        bounds_c.append((0.0, 1.0))
      else:
        lo, hi = np.percentile(vals, [2, 98])
        if hi - lo <= 1e-6:
          hi = lo + 1.0
        bounds_c.append((float(lo), float(hi)))
    return bounds_c

  def _render_rgb(arr3: np.ndarray, bounds_c: list[tuple[float, float]]) -> Image.Image:
    out = np.zeros((arr3.shape[1], arr3.shape[2], 3), dtype=np.uint8)
    for c in range(3):
      lo, hi = bounds_c[c]
      scaled = np.clip((arr3[c] - lo) / (hi - lo), 0.0, 1.0) * 255.0
      out[:, :, c] = np.nan_to_num(scaled, nan=0.0).astype(np.uint8)
    return Image.fromarray(out, mode="RGB")

  pan_vals = pan_hw_unit[valid_hw & np.isfinite(pan_hw_unit)]
  pan_lo, pan_hi = np.percentile(pan_vals, [2, 98]) if pan_vals.size else (0.0, 1.0)
  if pan_hi - pan_lo <= 1e-6:
    pan_hi = pan_lo + 1.0

  def _render_gray(arr2: np.ndarray) -> Image.Image:
    scaled = np.clip((arr2 - float(pan_lo)) / (float(pan_hi) - float(pan_lo)), 0.0, 1.0) * 255.0
    g8 = np.nan_to_num(scaled, nan=0.0).astype(np.uint8)
    return Image.fromarray(np.stack([g8, g8, g8], axis=-1), mode="RGB")

  # Pick a high-contrast zoom window inside the image so spatial sharpening is clearly visible.
  z = min(zoom_px, h, w)
  best_r, best_c, best_std = max(0, (h - z) // 2), max(0, (w - z) // 2), -1.0
  step = max(z // 2, 64)
  for r0 in range(0, max(1, h - z + 1), step):
    for c0 in range(0, max(1, w - z + 1), step):
      v_sub = valid_hw[r0 : r0 + z, c0 : c0 + z]
      if np.mean(v_sub) < 0.98:
        continue
      p_sub = pan_hw_unit[r0 : r0 + z, c0 : c0 + z]
      finite = p_sub[np.isfinite(p_sub)]
      if finite.size == 0:
        continue
      s = float(np.std(finite))
      if s > best_std:
        best_std = s
        best_r, best_c = r0, c0

  # Shared stretch bounds from fused RGB so colors are directly comparable before vs after.
  shared_bounds = _compute_bounds(fused_after_chw_unit[:3])
  full_before = _render_rgb(ms_before_chw_unit[:3], shared_bounds).resize(
      (panel_size, panel_size), Image.Resampling.BILINEAR
  )
  full_after = _render_rgb(fused_after_chw_unit[:3], shared_bounds).resize(
      (panel_size, panel_size), Image.Resampling.BILINEAR
  )
  full_pan = _render_gray(pan_hw_unit).resize(
      (panel_size, panel_size), Image.Resampling.BILINEAR
  )

  # Draw zoom rectangle onto global previews.
  rx0 = int(round(best_c * panel_size / w))
  ry0 = int(round(best_r * panel_size / h))
  rx1 = int(round((best_c + z) * panel_size / w))
  ry1 = int(round((best_r + z) * panel_size / h))
  for im in (full_before, full_after, full_pan):
    ImageDraw.Draw(im).rectangle([rx0, ry0, rx1, ry1], outline=(255, 230, 0), width=2)

  zoom_before = _render_rgb(
      ms_before_chw_unit[:3, best_r : best_r + z, best_c : best_c + z], shared_bounds
  ).resize((panel_size, panel_size), Image.Resampling.NEAREST)
  zoom_after = _render_rgb(
      fused_after_chw_unit[:3, best_r : best_r + z, best_c : best_c + z], shared_bounds
  ).resize((panel_size, panel_size), Image.Resampling.NEAREST)
  zoom_pan = _render_gray(
      pan_hw_unit[best_r : best_r + z, best_c : best_c + z]
  ).resize((panel_size, panel_size), Image.Resampling.NEAREST)

  pad = 14
  header_h = 54
  label_h = 20
  canvas_w = pad * 4 + panel_size * 3
  canvas_h = header_h + 2 * (label_h + panel_size + pad) + pad
  canvas = Image.new("RGB", (canvas_w, canvas_h), color=(248, 249, 250))
  draw = ImageDraw.Draw(canvas)

  sam = gs_stats.get("sam_mean_deg")
  ergas = gs_stats.get("ergas")
  inv_err = gs_stats.get("gs_inverse_max_abs_error")
  sam_s = f"{sam:.3f} deg" if sam is not None else "n/a"
  ergas_s = f"{ergas:.3f}" if ergas is not None else "n/a"
  inv_s = f"{inv_err:.2e}" if inv_err is not None else "n/a"
  draw.text((pad, 10), f"Gram-Schmidt Before vs After — {sample_id}", fill=(20, 20, 20))
  draw.text(
      (pad, 30),
      f"SAM={sam_s} | ERGAS={ergas_s} | InverseErr={inv_s} | Zoom box=({best_c},{best_r}) {z}x{z}px ({z*2}m)",
      fill=(70, 70, 70),
  )

  rows_panels = [
      (
          header_h,
          [
              ("1. Before GS (8m bicubic -> 2m RGB)", full_before),
              ("2. After GS (2m pansharpened RGB)", full_after),
              ("3. Native PAN (2m)", full_pan),
          ],
      ),
      (
          header_h + label_h + panel_size + pad,
          [
              ("4. Zoom Before GS (8m -> 2m)", zoom_before),
              ("5. Zoom After GS (2m)", zoom_after),
              ("6. Zoom PAN (2m)", zoom_pan),
          ],
      ),
  ]
  for y0, items in rows_panels:
    for col_i, (lbl, img) in enumerate(items):
      x0 = pad + col_i * (panel_size + pad)
      draw.text((x0, y0), lbl, fill=(15, 45, 90))
      canvas.paste(img, (x0, y0 + label_h))

  output_png.parent.mkdir(parents=True, exist_ok=True)
  tmp = output_png.with_suffix(f".{os.getpid()}.{threading.get_ident()}.png.tmp")
  canvas.save(tmp, format="PNG")
  tmp.replace(output_png)
  return output_png


def measure_pair_coregistration(
    *,
    cbers_image_path: Path,
    sentinel_image_path: Path,
    cbers_validity_path: Path,
    sentinel_validity_path: Path,
    patch_size_px: int = 80,
    grid_divisions: int = 4,
    min_patch_valid_frac: float = 0.90,
    min_phase_response: float = 0.08,
    max_plausible_shift_px: float = 15.0,
) -> dict[str, Any]:
  """Measures residual (dx, dy) shift and RMSE between 5x5-degraded CBERS and Sentinel (10 m).

  Uses sub-pixel phase correlation (`cv2.phaseCorrelate`) across a grid of
  mutually valid 10 m patches over the common R/G/B/NIR intensity channel.
  Positive `dx_m` / `dy_m` indicate the shift needed to align CBERS to Sentinel.
  """
  with (
      rasterio.open(cbers_image_path) as sc_img,
      rasterio.open(sentinel_image_path) as ss_img,
      rasterio.open(cbers_validity_path) as sc_val,
      rasterio.open(sentinel_validity_path) as ss_val,
  ):
    c_arr = sc_img.read().astype(np.float64)  # (4, 1920, 1920)
    s_arr = ss_img.read([1, 2, 3, 4]).astype(np.float64)  # (4, 384, 384)
    vc = sc_val.read(1) == 1
    vs = ss_val.read(1) == 1
    gsd_m = float(abs(ss_img.res[0]))

  h10, w10 = vs.shape
  vc_10m = np.all(vc.reshape(h10, 5, w10, 5), axis=(1, 3))
  common_valid = vc_10m & vs
  common_valid_frac = float(np.count_nonzero(common_valid)) / float(vs.size)

  # Degrade CBERS 2 m -> 10 m via 5x5 area mean on common channels (R, G, B, NIR).
  c_10m = c_arr.reshape(4, h10, 5, w10, 5).mean(axis=(2, 4))
  # Use NIR + Red luminance (strongest vegetation/mining/water contrast in Amazonia).
  c_lum = (0.5 * c_10m[3] + 0.5 * c_10m[0]).astype(np.float32)
  s_lum = (0.5 * s_arr[3] + 0.5 * s_arr[0]).astype(np.float32)

  # Evaluate sub-pixel phase correlation across distributed patches.
  ps = min(patch_size_px, h10, w10)
  hann = cv2.createHanningWindow((ps, ps), cv2.CV_32F)
  r_starts = np.linspace(0, max(0, h10 - ps), num=grid_divisions, dtype=int)
  c_starts = np.linspace(0, max(0, w10 - ps), num=grid_divisions, dtype=int)

  dx_list: list[float] = []
  dy_list: list[float] = []
  resp_list: list[float] = []
  attempted = 0

  for r0 in r_starts:
    for c0 in c_starts:
      vm = common_valid[r0 : r0 + ps, c0 : c0 + ps]
      if float(np.mean(vm)) < min_patch_valid_frac:
        continue
      attempted += 1
      sp = s_lum[r0 : r0 + ps, c0 : c0 + ps].copy()
      cp = c_lum[r0 : r0 + ps, c0 : c0 + ps].copy()
      sp_valid = sp[vm]
      cp_valid = cp[vm]
      if float(np.std(sp_valid)) < 1e-4 or float(np.std(cp_valid)) < 1e-4:
        continue
      # Normalize each patch locally (zero mean, unit std) for radiometric invariance.
      sp = np.where(vm, (sp - float(np.mean(sp_valid))) / float(np.std(sp_valid)), 0.0).astype(np.float32)
      cp = np.where(vm, (cp - float(np.mean(cp_valid))) / float(np.std(cp_valid)), 0.0).astype(np.float32)
      (dx_px, dy_px), response = cv2.phaseCorrelate(sp, cp, hann)
      if response >= min_phase_response and float(np.hypot(dx_px, dy_px)) <= max_plausible_shift_px:
        dx_list.append(float(dx_px * gsd_m))
        dy_list.append(float(dy_px * gsd_m))
        resp_list.append(float(response))

  if not dx_list:
    return {
        "coregistration_method": "phase_correlation_5x5_degraded_patches",
        "tie_points_attempted": attempted,
        "tie_points_count": 0,
        "shift_dx_m": None,
        "shift_dy_m": None,
        "coregistration_rmse_m": None,
        "residual_rmse_after_shift_m": None,
        "common_valid_fraction": common_valid_frac,
        "shift_adjusted_common_valid_fraction": common_valid_frac,
        "note": "No high-confidence texture tie-points found (possible uniform cloud/haze).",
    }

  dx_arr = np.asarray(dx_list, dtype=np.float64)
  dy_arr = np.asarray(dy_list, dtype=np.float64)
  # Robust MAD outlier rejection when at least 4 patches succeeded.
  if dx_arr.size >= 4:
    med_x = float(np.median(dx_arr))
    med_y = float(np.median(dy_arr))
    dists = np.hypot(dx_arr - med_x, dy_arr - med_y)
    mad = float(np.median(dists))
    thresh = max(15.0, 3.0 * 1.4826 * mad)
    inliers = dists <= thresh
    if np.count_nonzero(inliers) >= 2:
      dx_arr = dx_arr[inliers]
      dy_arr = dy_arr[inliers]

  shift_dx = float(np.median(dx_arr))
  shift_dy = float(np.median(dy_arr))
  total_rmse = float(np.sqrt(np.mean(dx_arr**2 + dy_arr**2)))
  residual_rmse = float(
      np.sqrt(np.mean((dx_arr - shift_dx) ** 2 + (dy_arr - shift_dy) ** 2))
  )

  # Recompute shift-adjusted common valid support within AOI bounds.
  sx = int(round(shift_dx / gsd_m))
  sy = int(round(shift_dy / gsd_m))
  shifted_vc = np.zeros_like(vc_10m, dtype=bool)
  src_r0 = max(0, -sy)
  src_r1 = min(h10, h10 - sy)
  src_c0 = max(0, -sx)
  src_c1 = min(w10, w10 - sx)
  dst_r0 = max(0, sy)
  dst_r1 = min(h10, h10 + sy)
  dst_c0 = max(0, sx)
  dst_c1 = min(w10, w10 + sx)
  if dst_r1 > dst_r0 and dst_c1 > dst_c0:
    shifted_vc[dst_r0:dst_r1, dst_c0:dst_c1] = vc_10m[src_r0:src_r1, src_c0:src_c1]
  shift_common_frac = float(np.count_nonzero(shifted_vc & vs)) / float(vs.size)

  return {
      "coregistration_method": "phase_correlation_5x5_degraded_patches",
      "tie_points_attempted": attempted,
      "tie_points_count": int(dx_arr.size),
      "shift_dx_m": round(shift_dx, 3),
      "shift_dy_m": round(shift_dy, 3),
      "coregistration_rmse_m": round(total_rmse, 3),
      "residual_rmse_after_shift_m": round(residual_rmse, 3),
      "common_valid_fraction": common_valid_frac,
      "shift_adjusted_common_valid_fraction": shift_common_frac,
      "note": (
          f"Measured {int(dx_arr.size)}/{attempted} valid patches: "
          f"dx={shift_dx:+.2f}m, dy={shift_dy:+.2f}m, RMSE={total_rmse:.2f}m "
          f"(residual={residual_rmse:.2f}m), shift_common_valid={shift_common_frac:.4f}."
      ),
  }


def audit_pair_geometry(
    *,
    pair_id: str,
    aoi_id: str,
    group_id: str,
    class_candidate: str,
    cbers_sample_id: str,
    sentinel_sample_id: str,
    cbers_attempt_id: str,
    sentinel_attempt_id: str,
    cbers_datetime: str,
    sentinel_datetime: str,
    cbers_validity_path: Path | None,
    sentinel_validity_path: Path | None,
    cbers_image_path: Path | None = None,
    sentinel_image_path: Path | None = None,
    max_pair_delta_seconds: int = 604800,
) -> dict[str, Any]:
  """Audits temporal delta, 5:1 grid alignment, residual shift, and common valid support (§11)."""
  dt_c = datetime.fromisoformat(cbers_datetime.replace("Z", "+00:00"))
  dt_s = datetime.fromisoformat(sentinel_datetime.replace("Z", "+00:00"))
  delta_seconds = abs((dt_c - dt_s).total_seconds())
  delta_days = delta_seconds / 86400.0

  if delta_seconds > max_pair_delta_seconds:
    return {
        "pair_id": pair_id,
        "aoi_id": aoi_id,
        "group_id": group_id,
        "class_candidate": class_candidate,
        "cbers_sample_id": cbers_sample_id,
        "sentinel_sample_id": sentinel_sample_id,
        "cbers_attempt_id": cbers_attempt_id,
        "sentinel_attempt_id": sentinel_attempt_id,
        "cbers_datetime": cbers_datetime,
        "sentinel_datetime": sentinel_datetime,
        "delta_seconds": delta_seconds,
        "delta_days": delta_days,
        "footprint_overlap_fraction": None,
        "common_valid_fraction": None,
        "shift_adjusted_common_valid_fraction": None,
        "coregistration_method": "phase_correlation_5x5_degraded_patches",
        "tie_points_count": None,
        "shift_dx_m": None,
        "shift_dy_m": None,
        "coregistration_rmse_m": None,
        "residual_rmse_after_shift_m": None,
        "visible_change": "uncertain",
        "pair_status": "rejected",
        "review_note": f"PAIR_DELTA_EXCEEDED ({delta_seconds:.1f}s > {max_pair_delta_seconds}s)",
        "reference_iou_10m": None,
        "reference_dice_10m": None,
    }

  overlap_frac: float | None = None
  common_valid_frac: float | None = None
  shift_common_frac: float | None = None
  coreg_method = "grid_comparison_pending_visual_review"
  tie_points: int | None = None
  shift_dx: float | None = None
  shift_dy: float | None = None
  coreg_rmse: float | None = None
  residual_rmse: float | None = None
  pair_status = "pending"
  note = "Awaiting human visual review."

  if (
      cbers_validity_path is not None
      and sentinel_validity_path is not None
      and cbers_validity_path.is_file()
      and sentinel_validity_path.is_file()
  ):
    with rasterio.open(cbers_validity_path) as sc, rasterio.open(
        sentinel_validity_path
    ) as ss:
      bounds_match = (
          sc.crs == ss.crs
          and all(abs(a - b) <= 1e-6 for a, b in zip(sc.bounds, ss.bounds))
          and sc.width == ss.width * 5
          and sc.height == ss.height * 5
      )
      overlap_frac = 1.0 if bounds_match else 0.0
      if bounds_match:
        vc = sc.read(1) == 1
        vs = ss.read(1) == 1
        # Require all 25 CBERS 2 m pixels valid inside each 10 m Sentinel cell (§11).
        vc_10m = np.all(vc.reshape(ss.height, 5, ss.width, 5), axis=(1, 3))
        common = vc_10m & vs
        common_valid_frac = float(np.count_nonzero(common)) / float(vs.size)
        shift_common_frac = common_valid_frac
      else:
        pair_status = "rejected"
        note = "GRID_MISMATCH between CBERS and Sentinel pair grids."

    if (
        overlap_frac == 1.0
        and cbers_image_path is not None
        and sentinel_image_path is not None
        and cbers_image_path.is_file()
        and sentinel_image_path.is_file()
    ):
      coreg = measure_pair_coregistration(
          cbers_image_path=cbers_image_path,
          sentinel_image_path=sentinel_image_path,
          cbers_validity_path=cbers_validity_path,
          sentinel_validity_path=sentinel_validity_path,
      )
      coreg_method = coreg["coregistration_method"]
      tie_points = coreg["tie_points_count"]
      shift_dx = coreg["shift_dx_m"]
      shift_dy = coreg["shift_dy_m"]
      coreg_rmse = coreg["coregistration_rmse_m"]
      residual_rmse = coreg["residual_rmse_after_shift_m"]
      common_valid_frac = coreg["common_valid_fraction"]
      shift_common_frac = coreg["shift_adjusted_common_valid_fraction"]
      note = coreg["note"]
  else:
    pair_status = "rejected"
    note = "One or both pair attempts did not produce valid masks."

  return {
      "pair_id": pair_id,
      "aoi_id": aoi_id,
      "group_id": group_id,
      "class_candidate": class_candidate,
      "cbers_sample_id": cbers_sample_id,
      "sentinel_sample_id": sentinel_sample_id,
      "cbers_attempt_id": cbers_attempt_id,
      "sentinel_attempt_id": sentinel_attempt_id,
      "cbers_datetime": cbers_datetime,
      "sentinel_datetime": sentinel_datetime,
      "delta_seconds": delta_seconds,
      "delta_days": delta_days,
      "footprint_overlap_fraction": overlap_frac,
      "common_valid_fraction": common_valid_frac,
      "shift_adjusted_common_valid_fraction": shift_common_frac,
      "coregistration_method": coreg_method,
      "tie_points_count": tie_points,
      "shift_dx_m": shift_dx,
      "shift_dy_m": shift_dy,
      "coregistration_rmse_m": coreg_rmse,
      "residual_rmse_after_shift_m": residual_rmse,
      "visible_change": "uncertain",
      "pair_status": pair_status,
      "review_note": note,
      "reference_iou_10m": None,
      "reference_dice_10m": None,
  }
