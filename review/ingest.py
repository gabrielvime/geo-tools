"""Ingestion of human review decisions and QGIS vector/raster masks into run metadata.

Supports both single-run directories (`<run_dir>/review_workspace/`) and
centralized multi-run review hubs (`geo-tools/review` `workspace_dir`).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio

from review.config import ReviewConfig
from review.schema import (
    CLOUD_STATUS_OPTIONS,
    REVIEW_CONFIDENCE_OPTIONS,
    clean_str,
    resolve_confirmed_class,
    resolve_processed_image as _resolve_processed_image,
)


def _locate_aoi_dir(
    sample_id: str,
    *,
    run_dir: Path,
    workspace_dir: Path | None = None,
    sensor_id: str | None = None,
    class_candidate: str | None = None,
) -> Path | None:
  """Finds the per-AOI folder in `workspace_dir/qgis_aois/` or `run_dir/review_workspace/qgis_aois/`."""
  roots: list[Path] = []
  if workspace_dir is not None:
    roots.append(workspace_dir.expanduser().resolve() / "qgis_aois")
  roots.append(run_dir / "review_workspace" / "qgis_aois")

  classes = (
      ["negative" if str(class_candidate).lower() == "negative" else "positive"]
      if class_candidate
      else ["positive", "negative"]
  )
  for root in roots:
    if not root.is_dir():
      continue
    flat_cand = root / sample_id
    if flat_cand.is_dir():
      return flat_cand
    sensors = (
        [str(sensor_id).lower()]
        if sensor_id
        else sorted(p.name for p in root.iterdir() if p.is_dir())
    )
    for s in sensors:
      for c in classes:
        cand = root / s / c / sample_id
        if cand.is_dir():
          return cand
  return None


def find_manual_mask_for_sample(
    sample_id: str,
    *,
    run_dir: Path,
    masks_dir: Path | None = None,
    workspace_dir: Path | None = None,
    sensor_id: str | None = None,
    class_candidate: str | None = None,
) -> Path | None:
  """Locates a QGIS-created cloud raster (.tif) or vector (.gpkg/.shp) mask."""
  if masks_dir is None:
    aoi_dir = _locate_aoi_dir(
        sample_id,
        run_dir=run_dir,
        workspace_dir=workspace_dir,
        sensor_id=sensor_id,
        class_candidate=class_candidate,
    )
    if aoi_dir is not None:
      for cand in (
          aoi_dir / "cloud_mask.tif",
          aoi_dir / "cloud_shadow_mask.tif",
          aoi_dir / "cloud_mask.gpkg",
          aoi_dir / "cloud_shadow.gpkg",
      ):
        if cand.is_file():
          return cand

  base = masks_dir if masks_dir is not None else (run_dir / "review_workspace" / "qgis_masks")
  for cand in (
      base / "rasters" / f"{sample_id}_cloud_shadow_mask.tif",
      base / "rasters" / f"{sample_id}.tif",
      base / f"{sample_id}_cloud_shadow_mask.tif",
      base / "vectors" / f"{sample_id}_cloud_shadow.gpkg",
      base / "vectors" / f"{sample_id}.gpkg",
      base / "vectors" / f"{sample_id}_cloud_shadow.shp",
      base / f"{sample_id}_cloud_shadow.gpkg",
  ):
    if cand.is_file():
      return cand
  return None


def find_manual_mining_mask_for_sample(
    sample_id: str,
    *,
    run_dir: Path,
    masks_dir: Path | None = None,
    workspace_dir: Path | None = None,
    sensor_id: str | None = None,
    class_candidate: str | None = None,
) -> Path | None:
  """Locates a QGIS-edited mining vector (.gpkg/.shp) or binary raster (.tif) mask."""
  vec_candidates: list[Path] = []
  ras_candidates: list[Path] = []

  if masks_dir is None:
    aoi_dir = _locate_aoi_dir(
        sample_id,
        run_dir=run_dir,
        workspace_dir=workspace_dir,
        sensor_id=sensor_id,
        class_candidate=class_candidate,
    )
    if aoi_dir is not None:
      vec_candidates.extend([aoi_dir / "mining_mask.gpkg", aoi_dir / "mining_mask.shp"])
      ras_candidates.append(aoi_dir / "mining_mask.tif")

  base = masks_dir if masks_dir is not None else (run_dir / "review_workspace" / "qgis_masks")
  vec_candidates.extend([
      base / "mining_vectors" / f"{sample_id}_mining.gpkg",
      base / "mining_vectors" / f"{sample_id}.gpkg",
      base / "mining_vectors" / f"{sample_id}_mining.shp",
  ])
  ras_candidates.extend([
      base / "mining_rasters" / f"{sample_id}_mining_mask.tif",
      base / "mining_rasters" / f"{sample_id}.tif",
  ])

  for cand in vec_candidates:
    if cand.is_file():
      try:
        gdf = gpd.read_file(cand, layer="mining_polygons")
      except Exception:  # pylint: disable=broad-except
        try:
          gdf = gpd.read_file(cand)
        except Exception:  # pylint: disable=broad-except
          gdf = gpd.GeoDataFrame()
      if not gdf.empty and not gdf.geometry.isna().all():
        return cand

  for cand in ras_candidates:
    if cand.is_file():
      return cand
  return None


def _export_cleaned_vector_mask(
    src_path: Path | None,
    dst_path: Path,
    *,
    preferred_layer: str,
    out_layer: str,
    grid: Any,
    attributes: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
  """Reads, repairs, clips to AOI bounds, dissolves overlaps, and saves a clean GPKG."""
  from acquisition.export import (  # pylint: disable=import-outside-toplevel
      clean_and_clip_mask_geometries,
      write_clean_vector_mask,
  )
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
        if gdf.crs is not None and str(gdf.crs) != str(grid.crs):
          gdf = gdf.to_crs(grid.crs)
        raw_geoms = list(gdf.geometry)

  clean_polys, stats = clean_and_clip_mask_geometries(
      raw_geoms, grid.bounds, dissolve=True
  )
  sha = write_clean_vector_mask(
      dst_path, clean_polys, layer=out_layer, crs=grid.crs, attributes=attributes
  )
  return sha, stats


def apply_human_review_and_masks(
    run_dir: Path,
    *,
    review_json_path: Path | None = None,
    masks_dir: Path | None = None,
    workspace_dir: Path | None = None,
) -> dict[str, Any]:
  """Ingests QGIS cloud + mining masks and human review decisions into run metadata."""
  from acquisition.config import write_strict_json  # pylint: disable=import-outside-toplevel
  from acquisition.export import (  # pylint: disable=import-outside-toplevel
      FLAG_CLOUD,
      FLAG_SHADOW,
      _write_geotiff_atomic,
      audit_pair_geometry,
      load_manual_cloud_shadow_mask,
      load_manual_mining_mask,
  )
  from acquisition.geometry import TargetGridSpec  # pylint: disable=import-outside-toplevel
  from acquisition.report import build_pilot_reports  # pylint: disable=import-outside-toplevel

  run_dir = run_dir.expanduser().resolve()
  meta_dir = run_dir / "metadata"
  samples_df = pd.read_parquet(meta_dir / "samples.parquet")
  sample_rows = samples_df.to_dict("records")

  bands_csv = run_dir / "report" / "pilot_bands.csv"
  band_rows = pd.read_csv(bands_csv).to_dict("records") if bands_csv.is_file() else []

  report_json_path = run_dir / "report" / "pilot_report.json"
  prev_report = json.loads(report_json_path.read_text(encoding="utf-8")) if report_json_path.is_file() else {}
  selection_meta = (
      json.loads((run_dir / "pilot_selection.json").read_text(encoding="utf-8"))
      if (run_dir / "pilot_selection.json").is_file()
      else {}
  )

  if review_json_path is not None:
    rev_path = review_json_path
  elif workspace_dir is not None and (workspace_dir / "human_review.json").is_file():
    rev_path = workspace_dir / "human_review.json"
  else:
    rev_path = run_dir / "review_workspace" / "human_review.json"

  review_by_sample: dict[str, dict[str, Any]] = {}
  review_meta: dict[str, Any] = {}
  if rev_path.is_file():
    rev_payload = json.loads(rev_path.read_text(encoding="utf-8"))
    review_meta = rev_payload.get("review_meta") or {}
    for entry in rev_payload.get("samples") or []:
      review_by_sample[str(entry["sample_id"])] = entry

  masks_applied = 0
  mining_masks_applied = 0
  reviews_applied = 0
  validity_paths: dict[str, Path] = {}
  image_paths: dict[str, Path] = {}

  for row in sample_rows:
    sample_id = str(row["sample_id"])
    attempt_id = str(row["attempt_id"])
    sensor_id = str(row["sensor_id"])
    class_cand = str(row.get("class_candidate") or "positive")
    img_path = _resolve_processed_image(run_dir, sensor_id, sample_id, attempt_id)
    qual_dir = run_dir / "quality" / sensor_id / sample_id / attempt_id
    n_path = qual_dir / "nodata_mask.tif"
    v_path = qual_dir / "validity_mask.tif"
    f_path = qual_dir / "quality_flags.tif"
    cs_path = qual_dir / "cloud_shadow_mask.tif"

    if img_path.is_file():
      image_paths[sample_id] = img_path
    if v_path.is_file():
      validity_paths[sample_id] = v_path

    nd_val = row.get("nodata_fraction")
    if nd_val is not None and not pd.isna(nd_val):
      row["numeric_valid_fraction"] = 1.0 - float(nd_val)
    if not row.get("atmospheric_review_status") or pd.isna(row.get("atmospheric_review_status")):
      row["atmospheric_review_status"] = "scl_provisional" if sensor_id == "sentinel" else "pending"

    grid: TargetGridSpec | None = None
    n_arr: np.ndarray | None = None
    flags_arr: np.ndarray | None = None
    if n_path.is_file() and f_path.is_file():
      with rasterio.open(n_path) as sn, rasterio.open(f_path) as sf:
        n_arr = sn.read(1) > 0
        flags_arr = sf.read(1).copy()
        grid = TargetGridSpec(
            aoi_id=str(row["aoi_id"]),
            sensor_id=sensor_id,
            crs=sn.crs.to_string(),
            gsd_m=float(abs(sn.res[0])),
            width=sn.width,
            height=sn.height,
            bounds=tuple(sn.bounds),
            transform=sn.transform,
        )

    aoi_dir = _locate_aoi_dir(
        sample_id,
        run_dir=run_dir,
        workspace_dir=workspace_dir,
        sensor_id=sensor_id,
        class_candidate=class_cand,
    )
    cloud_file_deleted = (
        aoi_dir is not None
        and not (aoi_dir / "cloud_mask.gpkg").is_file()
        and not (aoi_dir / "cloud_mask.tif").is_file()
    )

    # 1. Apply manual QGIS cloud mask if polygons/raster exist.
    manual_cloud_applied = False
    v_bool_current: np.ndarray | None = None
    if v_path.is_file():
      with rasterio.open(v_path) as sv_init:
        v_bool_current = sv_init.read(1) > 0
    ann_vec_dir = run_dir / "annotations" / "vectors" / sensor_id
    manual_path = find_manual_mask_for_sample(
        sample_id,
        run_dir=run_dir,
        masks_dir=masks_dir,
        workspace_dir=workspace_dir,
        sensor_id=sensor_id,
        class_candidate=class_cand,
    )
    if grid is not None:
      clean_cloud_vec = ann_vec_dir / f"{sample_id}_cloud.gpkg"
      cloud_vec_sha, cloud_vec_stats = _export_cleaned_vector_mask(
          manual_path,
          clean_cloud_vec,
          preferred_layer="cloud_shadow_polygons",
          out_layer="cloud_shadow_polygons",
          grid=grid,
          attributes={"mask_class": "cloud"},
      )
      row["cloud_vector_path"] = clean_cloud_vec.relative_to(run_dir).as_posix()
      row["cloud_vector_sha256"] = cloud_vec_sha
      row["cloud_raw_polygons"] = cloud_vec_stats["raw_polygon_count"]
      row["cloud_final_polygons"] = cloud_vec_stats["final_polygon_count"]
      row["cloud_invalid_repaired"] = cloud_vec_stats["invalid_repaired_count"]
      row["cloud_clipped_count"] = cloud_vec_stats["out_of_bounds_clipped_count"]
      row["cloud_overlapping_pairs"] = cloud_vec_stats["overlapping_pairs_count"]
      row["cloud_area_clipped_m2"] = cloud_vec_stats["area_clipped_m2"]

    if manual_path is not None and grid is not None and n_arr is not None and flags_arr is not None:
      cloud_hw, shadow_hw, src_type, manual_sha = load_manual_cloud_shadow_mask(manual_path, grid)
      if src_type != "none":
        masks_applied += 1
        manual_cloud_applied = True
        flags_arr &= np.uint8(~(FLAG_CLOUD | FLAG_SHADOW) & 0xFF)
        flags_arr[cloud_hw] |= np.uint8(FLAG_CLOUD)
        flags_arr[shadow_hw] |= np.uint8(FLAG_SHADOW)
        cs_bool = cloud_hw | shadow_hw
        v_bool = (~n_arr) & (~cs_bool) & (flags_arr == 0)
        v_bool_current = v_bool

        cs_sha = _write_geotiff_atomic(
            cs_path, cs_bool.astype(np.uint8)[np.newaxis, :, :], grid, ("CLOUD_SHADOW_MASK",), dtype="uint8", predictor=2
        )
        _write_geotiff_atomic(
            f_path, flags_arr[np.newaxis, :, :], grid, ("QUALITY_FLAGS",), dtype="uint8", predictor=2
        )
        _write_geotiff_atomic(
            v_path, v_bool.astype(np.uint8)[np.newaxis, :, :], grid, ("VALIDITY_MASK",), dtype="uint8", predictor=2
        )
        total_px = float(n_arr.size)
        row["numeric_valid_fraction"] = float(np.count_nonzero(~n_arr)) / total_px
        row["cloud_fraction"] = float(np.count_nonzero(cloud_hw)) / total_px
        row["shadow_fraction"] = float(np.count_nonzero(shadow_hw)) / total_px
        row["cloud_shadow_fraction"] = float(np.count_nonzero(cs_bool)) / total_px
        row["valid_fraction"] = float(np.count_nonzero(v_bool)) / total_px
        row["atmospheric_review_status"] = "reviewed"
        row["cloud_shadow_mask_path"] = cs_path.relative_to(run_dir).as_posix()
        row["cloud_shadow_mask_sha256"] = cs_sha
        row["manual_cloud_shadow_mask_source"] = src_type
        row["manual_cloud_shadow_mask_path"] = (
            manual_path.relative_to(run_dir).as_posix()
            if manual_path.is_relative_to(run_dir)
            else manual_path.as_posix()
        )
        row["manual_cloud_shadow_mask_sha256"] = manual_sha
        validity_paths[sample_id] = v_path

    # 2. Apply human review decisions.
    rev = review_by_sample.get(sample_id)
    confirmed_no_clouds = cloud_file_deleted
    explicit_cloud_status: str | None = None
    if rev:
      reviews_applied += 1
      dec = str(rev.get("decision") or "").strip().lower()
      if dec not in ("pending", "accepted", "rejected"):
        if rev.get("rejected") or rev.get("review_status") == "rejected":
          dec = "rejected"
        elif rev.get("review_status") in ("approved", "accepted"):
          dec = "accepted"
        else:
          dec = "pending"

      row["review_status"] = "approved" if dec == "accepted" else dec
      if dec == "rejected":
        row["attempt_status"] = "rejected"
        if rev.get("rejection_reason"):
          row["reason_code"] = str(rev["rejection_reason"])
      elif dec == "accepted":
        if row.get("attempt_status") in ("review_pending", "accepted"):
          row["attempt_status"] = "accepted"
        row["reason_code"] = None

      raw_cs = str(rev.get("cloud_status") or "").strip().lower()
      if raw_cs in CLOUD_STATUS_OPTIONS:
        explicit_cloud_status = raw_cs
        row["cloud_status"] = raw_cs
        if raw_cs == "clear":
          confirmed_no_clouds = True
      elif rev.get("no_clouds"):
        row["cloud_status"] = "clear"
        confirmed_no_clouds = True
      elif manual_cloud_applied:
        row["cloud_status"] = "cloudy"
      else:
        row["cloud_status"] = row.get("cloud_status") or "undetermined"

      if rev.get("no_clouds"):
        confirmed_no_clouds = True
      if rev.get("target_visibility"):
        row["target_visibility"] = str(rev["target_visibility"])
      if rev.get("candidate_class_review"):
        row["candidate_class_review"] = str(rev["candidate_class_review"])

      raw_conf = str(rev.get("review_confidence") or "").strip().lower()
      if raw_conf in REVIEW_CONFIDENCE_OPTIONS:
        row["review_confidence"] = raw_conf
      elif dec == "accepted":
        row["review_confidence"] = "high"
      else:
        row["review_confidence"] = None

      if raw_cs == "cloud_covered":
        row["attempt_status"] = "rejected"
        row["review_status"] = "rejected"
        if not row.get("reason_code"):
          row["reason_code"] = "EXCESS_CLOUD"
        if clean_str(row.get("target_visibility"), "uncertain") == "uncertain":
          row["target_visibility"] = "obstructed"

      tags_str = ";".join(rev.get("tags") or [])
      note = str(rev.get("review_note") or "").strip()
      if tags_str and tags_str not in note:
        note = f"{note} [tags: {tags_str}]".strip() if note else f"[tags: {tags_str}]"
      row["review_note"] = note
    else:
      if manual_cloud_applied:
        row["cloud_status"] = row.get("cloud_status") or "cloudy"
      elif confirmed_no_clouds:
        row["cloud_status"] = "clear"
      else:
        row["cloud_status"] = row.get("cloud_status") or "undetermined"

    confirmed_class, reclassified_from = resolve_confirmed_class(
        class_cand, row.get("candidate_class_review")
    )
    row["confirmed_class"] = confirmed_class
    row["reclassified_from"] = reclassified_from
    if (
        row.get("review_status") == "approved"
        and confirmed_class == "negative"
        and clean_str(row.get("target_visibility"), "uncertain") == "uncertain"
    ):
      row["target_visibility"] = "negative"

    explicit_non_clear = explicit_cloud_status in (
        "haze_smoke",
        "cloudy",
        "cloud_covered",
        "undetermined",
    )
    if not manual_cloud_applied and (
        confirmed_no_clouds
        or (row.get("review_status") == "approved" and not explicit_non_clear)
    ):
      if grid is not None and n_arr is not None and flags_arr is not None:
        flags_arr &= np.uint8(~(FLAG_CLOUD | FLAG_SHADOW) & 0xFF)
        zeros = np.zeros((1, grid.height, grid.width), dtype=np.uint8)
        v_bool = (~n_arr) & (flags_arr == 0)
        v_bool_current = v_bool
        cs_sha = _write_geotiff_atomic(
            cs_path, zeros, grid, ("CLOUD_SHADOW_MASK",), dtype="uint8", predictor=2
        )
        _write_geotiff_atomic(
            f_path, flags_arr[np.newaxis, :, :], grid, ("QUALITY_FLAGS",), dtype="uint8", predictor=2
        )
        _write_geotiff_atomic(
            v_path, v_bool.astype(np.uint8)[np.newaxis, :, :], grid, ("VALIDITY_MASK",), dtype="uint8", predictor=2
        )
        row["cloud_shadow_mask_path"] = cs_path.relative_to(run_dir).as_posix()
        row["cloud_shadow_mask_sha256"] = cs_sha
        validity_paths[sample_id] = v_path
      row["atmospheric_review_status"] = "reviewed"
      row["cloud_fraction"] = 0.0
      row["shadow_fraction"] = 0.0
      row["cloud_shadow_fraction"] = 0.0
      row["valid_fraction"] = row.get("numeric_valid_fraction")
      if row.get("manual_cloud_shadow_mask_source") in (None, "", "none"):
        row["manual_cloud_shadow_mask_source"] = "human_confirmed_clear"

    if row.get("atmospheric_review_status") == "pending":
      row["cloud_fraction"] = None
      row["shadow_fraction"] = None
      row["cloud_shadow_fraction"] = None
      row["valid_fraction"] = None

    # 3. Ingest or generate binary mining class mask.
    if grid is not None:
      ann_mining_path = run_dir / "annotations" / "masks" / sensor_id / f"{sample_id}_mining_mask.tif"
      clean_mining_vec = ann_vec_dir / f"{sample_id}_mining.gpkg"
      aoi_mining_tif = (aoi_dir / "mining_mask.tif") if aoi_dir is not None else None
      if confirmed_class == "negative":
        zeros = np.zeros((1, grid.height, grid.width), dtype=np.uint8)
        m_sha = _write_geotiff_atomic(
            ann_mining_path, zeros, grid, ("MINING_MASK",), dtype="uint8", predictor=2
        )
        if aoi_mining_tif is not None:
          _write_geotiff_atomic(
              aoi_mining_tif, zeros, grid, ("MINING_MASK",), dtype="uint8", predictor=2
          )
        m_vec_sha, m_vec_stats = _export_cleaned_vector_mask(
            None,
            clean_mining_vec,
            preferred_layer="mining_polygons",
            out_layer="mining_polygons",
            grid=grid,
            attributes={"class_id": 1},
        )
        row["mining_mask_source"] = (
            "relabeled_negative_zero" if reclassified_from == "positive" else "negative_zero_auto"
        )
        row["mining_mask_path"] = ann_mining_path.relative_to(run_dir).as_posix()
        row["mining_mask_sha256"] = m_sha
        row["mining_vector_path"] = clean_mining_vec.relative_to(run_dir).as_posix()
        row["mining_vector_sha256"] = m_vec_sha
        row["mining_pixel_count"] = 0
        row["mining_fraction"] = 0.0
        row["mining_valid_pixel_count"] = 0
        row["mining_valid_fraction"] = 0.0
        row["mining_raw_polygons"] = m_vec_stats["raw_polygon_count"]
        row["mining_final_polygons"] = m_vec_stats["final_polygon_count"]
        row["mining_invalid_repaired"] = m_vec_stats["invalid_repaired_count"]
        row["mining_clipped_count"] = m_vec_stats["out_of_bounds_clipped_count"]
        row["mining_overlapping_pairs"] = m_vec_stats["overlapping_pairs_count"]
        row["mining_area_clipped_m2"] = m_vec_stats["area_clipped_m2"]
      else:
        m_path = find_manual_mining_mask_for_sample(
            sample_id,
            run_dir=run_dir,
            masks_dir=masks_dir,
            workspace_dir=workspace_dir,
            sensor_id=sensor_id,
            class_candidate=class_cand,
        )
        m_vec_sha, m_vec_stats = _export_cleaned_vector_mask(
            m_path,
            clean_mining_vec,
            preferred_layer="mining_polygons",
            out_layer="mining_polygons",
            grid=grid,
            attributes={"class_id": 1},
        )
        row["mining_vector_path"] = clean_mining_vec.relative_to(run_dir).as_posix()
        row["mining_vector_sha256"] = m_vec_sha
        row["mining_raw_polygons"] = m_vec_stats["raw_polygon_count"]
        row["mining_final_polygons"] = m_vec_stats["final_polygon_count"]
        row["mining_invalid_repaired"] = m_vec_stats["invalid_repaired_count"]
        row["mining_clipped_count"] = m_vec_stats["out_of_bounds_clipped_count"]
        row["mining_overlapping_pairs"] = m_vec_stats["overlapping_pairs_count"]
        row["mining_area_clipped_m2"] = m_vec_stats["area_clipped_m2"]
        if m_path is not None:
          mining_hw, m_src, _ = load_manual_mining_mask(m_path, grid)
          if m_src != "none":
            mining_masks_applied += 1
            m_u8 = mining_hw.astype(np.uint8)[np.newaxis, :, :]
            m_sha = _write_geotiff_atomic(
                ann_mining_path, m_u8, grid, ("MINING_MASK",), dtype="uint8", predictor=2
            )
            if m_src == "qgis_vector" and aoi_mining_tif is not None:
              _write_geotiff_atomic(
                  aoi_mining_tif, m_u8, grid, ("MINING_MASK",), dtype="uint8", predictor=2
              )
            px_cnt = int(np.count_nonzero(mining_hw))
            valid_px_total = (
                int(np.count_nonzero(v_bool_current))
                if v_bool_current is not None
                else int(mining_hw.size)
            )
            valid_mining_cnt = (
                int(np.count_nonzero(mining_hw & v_bool_current))
                if v_bool_current is not None
                else px_cnt
            )
            row["mining_mask_source"] = m_src
            row["mining_mask_path"] = ann_mining_path.relative_to(run_dir).as_posix()
            row["mining_mask_sha256"] = m_sha
            row["mining_pixel_count"] = px_cnt
            row["mining_fraction"] = float(px_cnt) / float(mining_hw.size)
            row["mining_valid_pixel_count"] = valid_mining_cnt
            row["mining_valid_fraction"] = (
                float(valid_mining_cnt) / float(valid_px_total) if valid_px_total > 0 else 0.0
            )
          else:
            zeros = np.zeros((1, grid.height, grid.width), dtype=np.uint8)
            m_sha = _write_geotiff_atomic(
                ann_mining_path, zeros, grid, ("MINING_MASK",), dtype="uint8", predictor=2
            )
            row["mining_mask_source"] = "pending_empty"
            row["mining_mask_path"] = ann_mining_path.relative_to(run_dir).as_posix()
            row["mining_mask_sha256"] = m_sha
            row["mining_pixel_count"] = 0
            row["mining_fraction"] = 0.0
            row["mining_valid_pixel_count"] = 0
            row["mining_valid_fraction"] = 0.0
        else:
          row["mining_mask_source"] = row.get("mining_mask_source") or "pending"

  # 4. Recompute pair geometry & common valid support.
  pair_rows: list[dict[str, Any]] = []
  paired_ids = sorted({
      str(r["pair_id"]) for r in sample_rows
      if r.get("pair_id") is not None and str(r.get("pair_id")).strip() not in ("", "nan", "None")
  })
  for pid in paired_ids:
    p_entries = [r for r in sample_rows if str(r.get("pair_id") or "") == pid]
    c_row = next((r for r in p_entries if r["sensor_id"] == "cbers"), None)
    s_row = next((r for r in p_entries if r["sensor_id"] == "sentinel"), None)
    if c_row is None or s_row is None:
      continue
    pr = audit_pair_geometry(
        pair_id=pid,
        aoi_id=str(c_row["aoi_id"]),
        group_id=str(c_row["group_id"]),
        class_candidate=str(c_row["class_candidate"]),
        cbers_sample_id=str(c_row["sample_id"]),
        sentinel_sample_id=str(s_row["sample_id"]),
        cbers_attempt_id=str(c_row["attempt_id"]),
        sentinel_attempt_id=str(s_row["attempt_id"]),
        cbers_datetime=str(c_row["acquisition_datetime"]),
        sentinel_datetime=str(s_row["acquisition_datetime"]),
        cbers_validity_path=validity_paths.get(str(c_row["sample_id"])),
        sentinel_validity_path=validity_paths.get(str(s_row["sample_id"])),
        cbers_image_path=image_paths.get(str(c_row["sample_id"])),
        sentinel_image_path=image_paths.get(str(s_row["sample_id"])),
    )
    for sid_k in (str(c_row["sample_id"]), str(s_row["sample_id"])):
      if sid_k in review_by_sample:
        if review_by_sample[sid_k].get("visible_change"):
          pr["visible_change"] = str(review_by_sample[sid_k]["visible_change"])
        if review_by_sample[sid_k].get("pair_status"):
          pr["pair_status"] = str(review_by_sample[sid_k]["pair_status"])
    pair_rows.append(pr)

  pd.DataFrame(sample_rows).to_parquet(meta_dir / "attempts.parquet", index=False)
  pd.DataFrame(sample_rows).to_parquet(meta_dir / "samples.parquet", index=False)
  pd.DataFrame(pair_rows).to_parquet(meta_dir / "pairs.parquet", index=False)

  report = build_pilot_reports(
      run_id=str(prev_report.get("run_id") or run_dir.name),
      run_dir=run_dir,
      code_revision=str(prev_report.get("code_revision") or "unknown"),
      config_sha256=str(prev_report.get("config_sha256") or ""),
      manifest_sha256=str(prev_report.get("manifest_sha256") or ""),
      seed=int(prev_report.get("seed") or 42),
      selection_metadata=selection_meta,
      sample_rows=sample_rows,
      band_rows=band_rows,
      pair_rows=pair_rows,
      cloud_audit=list(prev_report.get("catalog_cloud_audit") or []),
      encoding_variants=list(prev_report.get("encoding_variants") or []),
      issues=list(prev_report.get("issues") or []),
      tests_results=list(prev_report.get("tests") or []),
      nodata_policy=prev_report.get("nodata_policy"),
  )
  if review_meta:
    report["human_review"]["reviewer"] = review_meta.get("reviewer_id") or None
    report["human_review"]["decision"] = review_meta.get("decision") or "PENDING"
    report["human_review"]["date"] = datetime.now(timezone.utc).date().isoformat()
    write_strict_json(run_dir / "report" / "pilot_report.json", report)

  return {
      "run_dir": str(run_dir),
      "masks_applied": masks_applied,
      "mining_masks_applied": mining_masks_applied,
      "reviews_applied": reviews_applied,
      "pairs_updated": len(pair_rows),
      "automatic_gate": report["automatic_gate"],
  }


def apply_central_review(
    cfg: ReviewConfig,
    *,
    review_json_path: Path | None = None,
) -> list[dict[str, Any]]:
  """Applies reviews & QGIS masks from a centralized hub back into every source run."""
  ws_dir = cfg.workspace_dir.expanduser().resolve()
  rev_json = review_json_path or (ws_dir / "human_review.json")
  results: list[dict[str, Any]] = []
  for run_dir in cfg.runs:
    res = apply_human_review_and_masks(
        run_dir,
        review_json_path=rev_json,
        workspace_dir=ws_dir,
    )
    results.append(res)
  return results
