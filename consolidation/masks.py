"""Mask rasterization, topological hygiene, and artifact verification.

Processes and verifies per-sample imagery, mining masks, cloud/shadow masks,
validity masks, and cleaned vector GeoPackages without modifying source runs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import rasterio
from rasterio.crs import CRS
from rasterio.features import rasterize
from shapely.geometry import box

from acquisition.export import (
    _write_geotiff_atomic,
    clean_and_clip_mask_geometries,
    load_manual_cloud_shadow_mask,
    load_manual_mining_mask,
    write_clean_vector_mask,
)
from acquisition.geometry import TargetGridSpec
from consolidation.config import ConsolidationConfig
from review.ingest import (
    find_manual_mask_for_sample,
    find_manual_mining_mask_for_sample,
)


@dataclass
class MaskVerificationResult:
  """Outcome of preparing and verifying masks for a single sample."""

  sample_id: str
  passed: bool = True
  excluded: bool = False
  exclusion_reason: str = ""
  reclassified_to: str = ""
  errors: list[str] = field(default_factory=list)
  warnings: list[str] = field(default_factory=list)
  metrics: dict[str, Any] = field(default_factory=dict)


def read_image_grid(image_path: Path, aoi_id: str, sensor_id: str) -> tuple[TargetGridSpec, dict[str, Any]]:
  """Reads raster grid metadata and verifies finite pixel values."""
  with rasterio.open(image_path) as src:
    crs_str = src.crs.to_string() if src.crs is not None else ""
    gsd_m = float(abs(src.res[0])) if src.res else 0.0
    grid = TargetGridSpec(
        aoi_id=aoi_id,
        sensor_id=sensor_id,
        crs=crs_str,
        bounds=tuple(float(v) for v in src.bounds),
        width=int(src.width),
        height=int(src.height),
        gsd_m=gsd_m,
        transform=src.transform,
    )
    arr = src.read()
    finite_ok = bool(np.all(np.isfinite(arr)))
    info = {
        "band_count": int(src.count),
        "width": int(src.width),
        "height": int(src.height),
        "dtype": str(src.dtypes[0]) if src.dtypes else "",
        "crs": crs_str,
        "gsd_m": round(gsd_m, 4),
        "bounds": list(grid.bounds),
        "centroid_x": 0.5 * (grid.bounds[0] + grid.bounds[2]),
        "centroid_y": 0.5 * (grid.bounds[1] + grid.bounds[3]),
        "finite_ok": finite_ok,
    }
  return grid, info


def _check_expected_grid(
    sample_id: str,
    sensor_id: str,
    img_info: dict[str, Any],
    expected_grids: dict[str, dict[str, Any]],
) -> list[str]:
  """Validates optional per-sensor grid constraints (shape, bands, CRS, dtype)."""
  spec = expected_grids.get(sensor_id) or expected_grids.get(sensor_id.lower())
  if not spec:
    return []
  errors: list[str] = []
  if spec.get("bands") and int(img_info["band_count"]) != int(spec["bands"]):
    errors.append(f"{sample_id}: band count {img_info['band_count']} != {spec['bands']}")
  if spec.get("width") and int(img_info["width"]) != int(spec["width"]):
    errors.append(f"{sample_id}: width {img_info['width']} != {spec['width']}")
  if spec.get("height") and int(img_info["height"]) != int(spec["height"]):
    errors.append(f"{sample_id}: height {img_info['height']} != {spec['height']}")
  if spec.get("dtype") and str(img_info["dtype"]) != str(spec["dtype"]):
    errors.append(f"{sample_id}: dtype {img_info['dtype']} != {spec['dtype']}")
  if spec.get("crs") and img_info["crs"]:
    try:
      if CRS.from_user_input(img_info["crs"]) != CRS.from_user_input(spec["crs"]):
        errors.append(f"{sample_id}: CRS {img_info['crs']} != {spec['crs']}")
    except Exception:  # pylint: disable=broad-except
      if str(img_info["crs"]) != str(spec["crs"]):
        errors.append(f"{sample_id}: CRS {img_info['crs']} != {spec['crs']}")
  return errors


def _load_clean_vector_polygons(
    src_path: Path | None,
    *,
    preferred_layer: str,
    grid: TargetGridSpec,
    min_area_m2: float = 0.0,
) -> tuple[list[Any], dict[str, Any]]:
  """Loads, repairs, clips, dissolves, and filters tiny sliver polygons."""
  raw_geoms: list[Any] = []
  if src_path is not None and src_path.is_file() and src_path.suffix.lower() in (
      ".gpkg", ".shp", ".geojson", ".json"
  ):
    try:
      gdf = gpd.read_file(src_path, layer=preferred_layer)
    except Exception:  # pylint: disable=broad-except
      gdf = gpd.read_file(src_path)
    if not gdf.empty and not gdf.geometry.isna().all():
      gdf = gdf[gdf.geometry.notna() & (~gdf.geometry.is_empty)].copy()
      if not gdf.empty:
        if gdf.crs is not None and grid.crs:
          try:
            if CRS.from_user_input(gdf.crs) != CRS.from_user_input(grid.crs):
              gdf = gdf.to_crs(grid.crs)
          except Exception:  # pylint: disable=broad-except
            pass
        raw_geoms = list(gdf.geometry)

  clean_polys, stats = clean_and_clip_mask_geometries(
      raw_geoms, grid.bounds, dissolve=True
  )
  sliver_count = 0
  if min_area_m2 > 0.0 and clean_polys:
    kept = []
    for poly in clean_polys:
      if float(poly.area) < min_area_m2:
        sliver_count += 1
      else:
        kept.append(poly)
    clean_polys = kept
    stats["final_polygon_count"] = len(clean_polys)
    stats["area_after_clip_m2"] = float(sum(p.area for p in clean_polys))
  stats["sliver_removed_count"] = sliver_count
  return clean_polys, stats


def _load_bool_raster(path: Path | None, shape_hw: tuple[int, int], *, default: bool) -> np.ndarray:
  if path is not None and path.is_file():
    with rasterio.open(path) as src:
      arr = src.read(1)
      if arr.shape == shape_hw:
        return arr > 0
  return np.full(shape_hw, default, dtype=bool)


def process_and_verify_sample_masks(
    rec: dict[str, Any],
    cfg: ConsolidationConfig,
    *,
    dst_mask: Path | None = None,
    dst_validity: Path | None = None,
    dst_mining_vec: Path | None = None,
    dst_cloud_vec: Path | None = None,
    write_outputs: bool = True,
) -> MaskVerificationResult:
  """Verifies image + masks for one sample and optionally writes clean artifacts."""
  sample_id = str(rec["sample_id"])
  sensor_id = str(rec["sensor_id"]).lower()
  aoi_id = str(rec["aoi_id"])
  run_dir = Path(rec["run_dir"])
  ws_dir = cfg.review_workspace.expanduser().resolve() if cfg.review_workspace else None
  img_path = Path(rec["src_image"])

  res = MaskVerificationResult(sample_id=sample_id)
  if not img_path.is_file():
    res.passed = False
    res.excluded = True
    res.exclusion_reason = "MISSING_IMAGE"
    res.errors.append(f"{sample_id}: image file missing ({img_path})")
    return res

  try:
    grid, img_info = read_image_grid(img_path, aoi_id, sensor_id)
  except Exception as exc:  # pylint: disable=broad-except
    res.passed = False
    res.excluded = True
    res.exclusion_reason = "UNREADABLE_IMAGE"
    res.errors.append(f"{sample_id}: failed reading image: {exc}")
    return res

  if not img_info["finite_ok"]:
    res.passed = False
    res.errors.append(f"{sample_id}: image contains non-finite (NaN/Inf) pixels")

  res.errors.extend(_check_expected_grid(sample_id, sensor_id, img_info, cfg.masks.expected_grids))

  shape_hw = (grid.height, grid.width)
  total_px = int(grid.height * grid.width)
  px_area_m2 = grid.gsd_m * grid.gsd_m if grid.gsd_m > 0 else 0.0
  min_area_m2 = cfg.masks.min_polygon_area_px * px_area_m2

  nodata_path = Path(rec["src_nodata"]) if rec.get("src_nodata") else None
  val_path = Path(rec["src_validity"]) if rec.get("src_validity") else None
  nodata_hw = _load_bool_raster(nodata_path, shape_hw, default=False)
  validity_hw = _load_bool_raster(val_path, shape_hw, default=True) & (~nodata_hw)

  # 1. Cloud / shadow manual mask + validity update.
  cloud_src = find_manual_mask_for_sample(
      sample_id,
      run_dir=run_dir,
      workspace_dir=ws_dir,
      sensor_id=sensor_id,
      class_candidate=rec.get("class_candidate"),
  )
  cloud_polys: list[Any] = []
  cloud_vec_stats = {
      "raw_polygon_count": 0,
      "invalid_repaired_count": 0,
      "out_of_bounds_clipped_count": 0,
      "overlapping_pairs_count": 0,
      "final_polygon_count": 0,
      "area_before_clip_m2": 0.0,
      "area_after_clip_m2": 0.0,
      "area_clipped_m2": 0.0,
      "sliver_removed_count": 0,
  }
  cloud_hw = np.zeros(shape_hw, dtype=bool)
  shadow_hw = np.zeros(shape_hw, dtype=bool)
  manual_cloud_applied = False
  cloud_mask_source = "none"

  if cfg.masks.apply_manual_clouds and cloud_src is not None:
    cloud_polys, cloud_vec_stats = _load_clean_vector_polygons(
        cloud_src,
        preferred_layer="cloud_shadow_polygons",
        grid=grid,
        min_area_m2=0.0,
    )
    c_hw, s_hw, src_type, _ = load_manual_cloud_shadow_mask(cloud_src, grid)
    if src_type != "none":
      cloud_hw = c_hw
      shadow_hw = s_hw
      manual_cloud_applied = True
      cloud_mask_source = src_type
      validity_hw = (~nodata_hw) & (~(cloud_hw | shadow_hw))

  if (
      not manual_cloud_applied
      and cfg.masks.clear_auto_clouds_when_confirmed
      and (rec.get("no_clouds") or rec.get("cloud_status") == "clear")
  ):
    validity_hw = ~nodata_hw
    cloud_mask_source = "human_confirmed_clear"

  valid_px = int(np.count_nonzero(validity_hw))
  nodata_px = int(np.count_nonzero(nodata_hw))
  cloud_px = int(np.count_nonzero(cloud_hw | shadow_hw))
  valid_fraction = float(valid_px) / float(total_px) if total_px else 0.0

  if valid_fraction < cfg.inclusion.min_valid_fraction:
    res.excluded = True
    res.exclusion_reason = "LOW_VALID_FRACTION"
    res.warnings.append(
        f"{sample_id}: valid_fraction={valid_fraction:.3f} < min {cfg.inclusion.min_valid_fraction:.3f}"
    )
  elif valid_fraction < cfg.inclusion.warn_valid_fraction:
    res.warnings.append(
        f"{sample_id}: low valid_fraction={valid_fraction:.3f} (< {cfg.inclusion.warn_valid_fraction:.3f})"
    )

  # 2. Mining mask (vector hygiene + rasterization).
  confirmed_class = str(rec.get("confirmed_class") or "positive").lower()
  mining_src = find_manual_mining_mask_for_sample(
      sample_id,
      run_dir=run_dir,
      workspace_dir=ws_dir,
      sensor_id=sensor_id,
      class_candidate=rec.get("class_candidate"),
  )
  mining_polys: list[Any] = []
  mining_vec_stats = {
      "raw_polygon_count": 0,
      "invalid_repaired_count": 0,
      "out_of_bounds_clipped_count": 0,
      "overlapping_pairs_count": 0,
      "final_polygon_count": 0,
      "area_before_clip_m2": 0.0,
      "area_after_clip_m2": 0.0,
      "area_clipped_m2": 0.0,
      "sliver_removed_count": 0,
  }
  mining_hw = np.zeros(shape_hw, dtype=bool)
  mining_source = "negative_zero_auto"

  if confirmed_class == "negative":
    if mining_src is not None:
      raw_m_hw, raw_m_src, _ = load_manual_mining_mask(mining_src, grid)
      if raw_m_src != "none" and np.any(raw_m_hw):
        res.warnings.append(
            f"{sample_id}: confirmed negative had manual mining polygons; zeroed in final mask."
        )
    mining_source = (
        "relabeled_negative_zero"
        if rec.get("reclassified_from") == "positive"
        else "negative_zero_auto"
    )
  else:
    if mining_src is not None:
      if mining_src.suffix.lower() in (".gpkg", ".shp", ".geojson", ".json"):
        mining_polys, mining_vec_stats = _load_clean_vector_polygons(
            mining_src,
            preferred_layer="mining_polygons",
            grid=grid,
            min_area_m2=min_area_m2,
        )
        if mining_polys:
          mining_hw = (
              rasterize(
                  [(geom, 1) for geom in mining_polys],
                  out_shape=shape_hw,
                  transform=grid.transform,
                  fill=0,
                  dtype="uint8",
              )
              > 0
          )
          mining_source = "qgis_vector"
        else:
          mining_source = "empty_vector"
      else:
        mining_hw, m_src, _ = load_manual_mining_mask(mining_src, grid)
        mining_source = m_src if m_src != "none" else "empty_raster"
    else:
      mining_source = "missing"

  mining_px = int(np.count_nonzero(mining_hw))
  mining_valid_px = int(np.count_nonzero(mining_hw & validity_hw))
  mining_fraction = float(mining_px) / float(total_px) if total_px else 0.0
  mining_valid_fraction = float(mining_valid_px) / float(valid_px) if valid_px else 0.0

  if mining_vec_stats.get("sliver_removed_count", 0) > 0:
    res.warnings.append(
        f"{sample_id}: removed {mining_vec_stats['sliver_removed_count']} sliver polygon(s) "
        f"(< {cfg.masks.min_polygon_area_px:g} px)."
    )

  # Semantic checks for positive samples.
  if confirmed_class == "positive" and mining_px == 0:
    policy = cfg.inclusion.empty_positive_policy
    if policy == "exclude":
      res.excluded = True
      res.exclusion_reason = "EMPTY_POSITIVE_MASK"
      res.warnings.append(f"{sample_id}: positive sample has 0 mining pixels (excluded by policy).")
    elif policy == "relabel_negative":
      res.reclassified_to = "negative"
      mining_source = "empty_positive_relabeled_negative"
      res.warnings.append(
          f"{sample_id}: positive sample has 0 mining pixels (relabeled to negative by policy)."
      )
    else:
      res.warnings.append(f"{sample_id}: confirmed positive has 0 mining pixels (empty mask).")
  elif confirmed_class == "positive" and mining_fraction > cfg.masks.max_positive_mining_fraction:
    res.warnings.append(
        f"{sample_id}: mining mask covers {mining_fraction:.1%} of scene "
        f"(> {cfg.masks.max_positive_mining_fraction:.0%}, verify mask is not inverted)."
    )

  # 3. Materialize final rasters and clean vector GPKGs if requested.
  mask_u8 = mining_hw.astype(np.uint8)
  if cfg.masks.ignore_index is not None:
    mask_u8 = np.where(validity_hw, mask_u8, np.uint8(cfg.masks.ignore_index))
  val_u8 = validity_hw.astype(np.uint8)

  if write_outputs and not res.excluded:
    if dst_mask is not None:
      _write_geotiff_atomic(
          dst_mask,
          mask_u8[np.newaxis, :, :],
          grid,
          ("MINING_MASK",),
          dtype="uint8",
          predictor=2,
      )
    if dst_validity is not None:
      _write_geotiff_atomic(
          dst_validity,
          val_u8[np.newaxis, :, :],
          grid,
          ("VALIDITY_MASK",),
          dtype="uint8",
          predictor=2,
      )
    if cfg.masks.write_vectors:
      if dst_mining_vec is not None:
        write_clean_vector_mask(
            dst_mining_vec,
            mining_polys,
            layer="mining_polygons",
            crs=grid.crs,
            attributes={"class_id": 1},
        )
      if dst_cloud_vec is not None:
        write_clean_vector_mask(
            dst_cloud_vec,
            cloud_polys,
            layer="cloud_shadow_polygons",
            crs=grid.crs,
            attributes={"mask_class": "cloud"},
        )

    # Re-open exported artifacts to verify invariants.
    res.errors.extend(
        verify_exported_artifacts(
            sample_id=sample_id,
            image_path=img_path,
            mask_path=dst_mask,
            validity_path=dst_validity,
            mining_vec_path=dst_mining_vec if cfg.masks.write_vectors else None,
            cloud_vec_path=dst_cloud_vec if cfg.masks.write_vectors else None,
            ignore_index=cfg.masks.ignore_index,
        )
    )

  if res.errors:
    res.passed = False

  res.metrics = {
      **img_info,
      "total_pixels": total_px,
      "nodata_pixels": nodata_px,
      "cloud_pixels": cloud_px,
      "valid_pixels": valid_px,
      "valid_fraction": round(valid_fraction, 6),
      "cloud_mask_source": cloud_mask_source,
      "mining_mask_source": mining_source,
      "mining_pixel_count": mining_px,
      "mining_fraction": round(mining_fraction, 6),
      "mining_valid_pixel_count": mining_valid_px,
      "mining_valid_fraction": round(mining_valid_fraction, 6),
      "mining_raw_polygons": int(mining_vec_stats["raw_polygon_count"]),
      "mining_final_polygons": int(mining_vec_stats["final_polygon_count"]),
      "mining_invalid_repaired": int(mining_vec_stats["invalid_repaired_count"]),
      "mining_overlapping_pairs": int(mining_vec_stats["overlapping_pairs_count"]),
      "mining_clipped_count": int(mining_vec_stats["out_of_bounds_clipped_count"]),
      "mining_area_clipped_m2": float(mining_vec_stats["area_clipped_m2"]),
      "mining_sliver_removed": int(mining_vec_stats["sliver_removed_count"]),
      "cloud_raw_polygons": int(cloud_vec_stats["raw_polygon_count"]),
      "cloud_final_polygons": int(cloud_vec_stats["final_polygon_count"]),
      "cloud_invalid_repaired": int(cloud_vec_stats["invalid_repaired_count"]),
      "cloud_overlapping_pairs": int(cloud_vec_stats["overlapping_pairs_count"]),
      "cloud_clipped_count": int(cloud_vec_stats["out_of_bounds_clipped_count"]),
      "cloud_area_clipped_m2": float(cloud_vec_stats["area_clipped_m2"]),
  }
  return res


def verify_exported_artifacts(
    *,
    sample_id: str,
    image_path: Path,
    mask_path: Path | None,
    validity_path: Path | None,
    mining_vec_path: Path | None = None,
    cloud_vec_path: Path | None = None,
    ignore_index: int | None = None,
) -> list[str]:
  """Reopens exported rasters and vectors to verify alignment, dtype, and topology."""
  errors: list[str] = []
  with rasterio.open(image_path) as si:
    img_hw = (si.height, si.width)
    img_crs = si.crs
    img_transform = si.transform
    img_bounds = si.bounds

  allowed_mask_vals = {0, 1}
  if ignore_index is not None:
    allowed_mask_vals.add(int(ignore_index))

  for label, path, allowed in (
      ("mask", mask_path, allowed_mask_vals),
      ("validity", validity_path, {0, 1}),
  ):
    if path is None:
      continue
    if not path.is_file():
      errors.append(f"{sample_id}: missing exported {label} {path}")
      continue
    with rasterio.open(path) as sm:
      if sm.count != 1 or sm.dtypes[0] != "uint8":
        errors.append(f"{sample_id}: {label} must be 1-band uint8")
      if (sm.height, sm.width) != img_hw or sm.crs != img_crs:
        errors.append(f"{sample_id}: {label} grid/CRS mismatch with image")
      if any(abs(a - b) > 1e-6 for a, b in zip(tuple(sm.transform)[:6], tuple(img_transform)[:6])):
        errors.append(f"{sample_id}: {label} affine transform mismatch with image")
      vals = set(np.unique(sm.read(1)).tolist())
      if not vals.issubset(allowed):
        errors.append(f"{sample_id}: {label} values {sorted(vals)} outside {sorted(allowed)}")

  aoi_box = box(*img_bounds).buffer(1e-6)
  for vlabel, vpath in (("mining_vector", mining_vec_path), ("cloud_vector", cloud_vec_path)):
    if vpath is None or not vpath.is_file():
      continue
    try:
      gdf = gpd.read_file(vpath)
    except Exception as exc:  # pylint: disable=broad-except
      errors.append(f"{sample_id}: unreadable {vlabel}: {exc}")
      continue
    geoms = [g for g in gdf.geometry if g is not None and not g.is_empty]
    for idx, geom in enumerate(geoms):
      if not geom.is_valid:
        errors.append(f"{sample_id}: {vlabel} polygon #{idx + 1} is invalid")
      if not aoi_box.contains(geom):
        errors.append(f"{sample_id}: {vlabel} polygon #{idx + 1} extends outside AOI bounds")
    for i in range(len(geoms)):
      for j in range(i + 1, len(geoms)):
        if geoms[i].overlaps(geoms[j]):
          errors.append(f"{sample_id}: {vlabel} polygons #{i + 1} and #{j + 1} overlap")

  return errors


def summarize_mask_hygiene(records: list[dict[str, Any]]) -> dict[str, Any]:
  """Aggregates per-sample mask and vector hygiene metrics across the dataset."""
  int_keys = (
      "mining_raw_polygons",
      "mining_final_polygons",
      "mining_invalid_repaired",
      "mining_overlapping_pairs",
      "mining_clipped_count",
      "mining_sliver_removed",
      "cloud_raw_polygons",
      "cloud_final_polygons",
      "cloud_invalid_repaired",
      "cloud_overlapping_pairs",
      "cloud_clipped_count",
      "mining_pixel_count",
      "mining_valid_pixel_count",
      "valid_pixels",
      "total_pixels",
  )
  out: dict[str, Any] = {
      k: int(sum(int(r.get(k) or 0) for r in records)) for k in int_keys
  }
  out["mining_area_clipped_m2"] = round(
      sum(float(r.get("mining_area_clipped_m2") or 0.0) for r in records), 2
  )
  out["cloud_area_clipped_m2"] = round(
      sum(float(r.get("cloud_area_clipped_m2") or 0.0) for r in records), 2
  )
  out["empty_positive_count"] = sum(
      1
      for r in records
      if r.get("confirmed_class") == "positive" and int(r.get("mining_pixel_count") or 0) == 0
  )
  out["mean_valid_fraction"] = round(
      float(np.mean([float(r.get("valid_fraction") or 0.0) for r in records])) if records else 0.0,
      4,
  )
  out["mean_positive_mining_fraction"] = round(
      float(
          np.mean([
              float(r.get("mining_fraction") or 0.0)
              for r in records
              if r.get("confirmed_class") == "positive"
          ])
      )
      if any(r.get("confirmed_class") == "positive" for r in records)
      else 0.0,
      6,
  )
  return out
