"""RGB preview screening and STAC alternative scene search before full download.

Inspects lightweight RGB previews (from existing local raw bands or fast remote
COG overview/window reads) before downloading heavy full-resolution bands (such
as the 2 m CBERS-4A PAN band), prioritizing scenes with low NoData and good
visual visibility, and proposing alternative STAC candidates when a planned
scene is rejected for NoData or heavily obscured by clouds/haze.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import rasterio
from PIL import Image
from pystac_client import Client
from rasterio.crs import CRS
from rasterio.enums import Resampling
from rasterio.warp import transform_bounds
from shapely.geometry import box, shape

from acquisition.scene_cache import GDAL_RESILIENT_ENV
from acquisition.stac_client import (
    _is_permanent_http_error,
    _retry_delay_seconds,
    compute_native_window_with_halo,
    inspect_cloud_metadata,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RgbPreviewScore:
  """Screening metrics computed from a lightweight RGB preview of an AOI."""

  stac_item_id: str
  acquisition_datetime: str
  scene_cloud_cover_pct: float | None
  preview_nodata_fraction: float
  preview_bright_fraction: float
  preview_haze_score: float
  visibility_score: float
  recommended: bool
  screening_source: str
  preview_png_rel: str | None
  elapsed_seconds: float
  note: str = ""


def compute_rgb_visibility_metrics(
    rgb_chw_unit: np.ndarray,
    valid_hw: np.ndarray,
    *,
    sensor_id: str,
    max_nodata_fraction: float = 0.01,
    max_bright_fraction: float = 0.25,
) -> dict[str, Any]:
  """Computes deterministic NoData, cloud-brightness, haze, and visibility scores.

  Args:
    rgb_chw_unit: Array `(3, H, W)` in approximate `[0, 1]` scale (R, G, B).
    valid_hw: Boolean mask `(H, W)` where True denotes valid radiometric pixels.
    sensor_id: `'cbers'` or `'sentinel'`.
    max_nodata_fraction: Maximum acceptable NoData fraction (default 0.01).
    max_bright_fraction: Maximum acceptable bright-cloud fraction before
      flagging the scene for alternative screening (default 0.25).

  Returns:
    Dictionary with `preview_nodata_fraction`, `preview_bright_fraction`,
    `preview_haze_score`, `visibility_score`, and `recommended`.
  """
  total_px = int(valid_hw.size)
  valid_count = int(np.count_nonzero(valid_hw))
  nodata_frac = 1.0 - (valid_count / total_px) if total_px > 0 else 1.0

  if valid_count == 0:
    return {
        "preview_nodata_fraction": 1.0,
        "preview_bright_fraction": 1.0,
        "preview_haze_score": 1.0,
        "visibility_score": 0.0,
        "recommended": False,
    }

  r = rgb_chw_unit[0]
  g = rgb_chw_unit[1]
  b = rgb_chw_unit[2]

  if sensor_id == "cbers":
    # In CBERS-4A WPM 10-bit DN/1023, dense clouds are bright across R, G, B.
    bright_mask = valid_hw & (r > 0.42) & (g > 0.42) & (b > 0.42)
    b_med = float(np.median(b[valid_hw]))
    # Clear Amazon forest CBERS Blue median is ~0.14-0.21; pervasive haze > 0.30.
    haze_score = float(np.clip((b_med - 0.23) / 0.22, 0.0, 1.0))
  else:
    # In Sentinel-2 L2A BOA reflectance, clouds exceed ~0.25 in R, G, B.
    bright_mask = valid_hw & (r > 0.25) & (g > 0.25) & (b > 0.25)
    b_med = float(np.median(b[valid_hw]))
    haze_score = float(np.clip((b_med - 0.09) / 0.16, 0.0, 1.0))

  bright_frac = float(np.count_nonzero(bright_mask)) / float(valid_count)

  if nodata_frac > max_nodata_fraction:
    visibility = max(0.0, 0.2 * (1.0 - nodata_frac))
  else:
    visibility = float(
        np.clip(
            1.0 - nodata_frac - 1.2 * bright_frac - 0.45 * haze_score,
            0.0,
            1.0,
        )
    )

  recommended = (
      nodata_frac <= max_nodata_fraction
      and bright_frac <= max_bright_fraction
      and haze_score <= 0.65
  )
  return {
      "preview_nodata_fraction": round(nodata_frac, 6),
      "preview_bright_fraction": round(bright_frac, 6),
      "preview_haze_score": round(haze_score, 6),
      "visibility_score": round(visibility, 6),
      "recommended": bool(recommended),
  }


def save_rgb_preview_png(
    rgb_chw_unit: np.ndarray,
    valid_hw: np.ndarray,
    output_png: Path,
    *,
    size: int = 256,
) -> Path:
  """Saves a 2–98% stretched RGB preview PNG for visual triage (never alters raw data)."""
  output_png.parent.mkdir(parents=True, exist_ok=True)
  rgb = np.transpose(rgb_chw_unit, (1, 2, 0)).astype(np.float32)
  out = np.zeros_like(rgb, dtype=np.uint8)
  for c in range(3):
    band = rgb[:, :, c]
    vals = band[valid_hw & np.isfinite(band)]
    if vals.size == 0:
      continue
    lo, hi = np.percentile(vals, [2, 98])
    if hi - lo <= 1e-6:
      hi = lo + 1.0
    scaled = np.clip((band - lo) / (hi - lo), 0.0, 1.0) * 255.0
    out[:, :, c] = np.where(valid_hw, np.nan_to_num(scaled, nan=0.0), 0.0).astype(np.uint8)

  img = Image.fromarray(out, mode="RGB").resize((size, size), Image.Resampling.BILINEAR)
  tmp = output_png.with_suffix(f".{os.getpid()}.{threading.get_ident()}.png.tmp")
  img.save(tmp, format="PNG")
  tmp.replace(output_png)
  return output_png


def _scale_preview_band(
    arr: np.ndarray,
    *,
    sensor_id: str,
    stac_asset_meta: dict[str, Any] | None = None,
    tiff_scale: float | None = None,
    tiff_offset: float | None = None,
) -> np.ndarray:
  """Converts a native preview band array to approximate [0, 1] float32 for triage."""
  f = arr.astype(np.float32)
  if sensor_id == "cbers":
    return f / 1023.0
  rb = ((stac_asset_meta or {}).get("raster:bands") or [{}])[0]
  scale = float(rb["scale"]) if rb.get("scale") is not None else (tiff_scale or 0.0001)
  offset = float(rb["offset"]) if rb.get("offset") is not None else (tiff_offset if tiff_offset is not None else -0.1)
  return f * scale + offset


def screen_rgb_preview(
    *,
    item_dict: dict[str, Any],
    sensor_id: str,
    asset_cfg: dict[str, str],
    aoi_bounds_metric: tuple[float, float, float, float],
    aoi_crs: str,
    preview_png_path: Path,
    run_root: Path,
    local_raw_dir: Path | None = None,
    local_scene_assets: dict[str, Path] | None = None,
    preview_size_px: int = 192,
    max_nodata_fraction: float = 0.01,
    max_bright_fraction: float = 0.25,
    max_attempts: int = 2,
    retry_wait_s: float = 15.0,
) -> RgbPreviewScore:
  """Inspects an RGB preview (local raw, staged scene cache, or remote COG read)."""
  t0 = time.perf_counter()
  item_id = str(item_dict.get("id") or "unknown")
  props = item_dict.get("properties") or {}
  acq_dt = str(props.get("datetime") or "")
  cloud_info = inspect_cloud_metadata(props)
  assets_map = item_dict.get("assets") or {}

  gdal_env = dict(GDAL_RESILIENT_ENV)

  rgb_keys = ("red", "green", "blue")
  local_files: dict[str, Path] = {}
  if local_raw_dir is not None:
    for lname in rgb_keys:
      stac_key = asset_cfg[lname]
      candidate = local_raw_dir / f"{stac_key}.tif"
      if candidate.is_file():
        local_files[lname] = candidate

  scene_files: dict[str, Path] = {}
  if len(local_files) < 3 and local_scene_assets:
    for lname in rgb_keys:
      stac_key = asset_cfg[lname]
      candidate = local_scene_assets.get(stac_key)
      if candidate is not None and candidate.is_file():
        scene_files[lname] = candidate

  use_local_raw = len(local_files) == 3
  use_local_scene = (not use_local_raw) and (len(scene_files) == 3)
  if use_local_raw:
    screening_source = "local_raw"
  elif use_local_scene:
    screening_source = "local_scene_cache"
  else:
    screening_source = "remote_cog_preview"

  try:
    bands_unit: list[np.ndarray] = []
    valid_union = np.ones((preview_size_px, preview_size_px), dtype=bool)
    for lname in rgb_keys:
      stac_key = asset_cfg[lname]
      asset_meta = assets_map.get(stac_key) or {}
      if use_local_raw:
        href = str(local_files[lname])
      elif use_local_scene:
        href = str(scene_files[lname])
      else:
        href = str(asset_meta["href"])

      last_err: Exception | None = None
      band_data = None
      band_valid = None
      for attempt in range(max_attempts):
        try:
          with rasterio.Env(**gdal_env), rasterio.open(href) as src:
            if use_local_raw:
              win = None
            else:
              win = compute_native_window_with_halo(
                  src, aoi_bounds_metric, aoi_crs, halo_px=0
              )
            arr = src.read(
                1,
                window=win,
                out_shape=(preview_size_px, preview_size_px),
                resampling=Resampling.nearest,
            )
            msk = src.read_masks(
                1,
                window=win,
                out_shape=(preview_size_px, preview_size_px),
                resampling=Resampling.nearest,
            )
            nodata = src.nodata
            tiff_scale = src.scales[0] if src.scales and abs(src.scales[0] - 1.0) > 1e-12 else None
            tiff_offset = src.offsets[0] if src.offsets and abs(src.offsets[0]) > 1e-12 else None

          valid = (msk > 0)
          if nodata is not None:
            valid &= arr != nodata
          if sensor_id == "sentinel" or nodata == 0:
            valid &= arr != 0
          band_data = _scale_preview_band(
              arr,
              sensor_id=sensor_id,
              stac_asset_meta=asset_meta,
              tiff_scale=tiff_scale,
              tiff_offset=tiff_offset,
          )
          band_valid = valid
          break
        except Exception as exc:  # pylint: disable=broad-except
          last_err = exc
          if _is_permanent_http_error(exc) or attempt + 1 >= max_attempts:
            break
          time.sleep(_retry_delay_seconds(attempt, exc, default_wait_s=retry_wait_s))

      if band_data is None or band_valid is None:
        raise RuntimeError(f"Preview read failed for {stac_key}: {last_err}")

      bands_unit.append(band_data)
      valid_union &= band_valid

    rgb_chw = np.stack(bands_unit, axis=0)
    metrics = compute_rgb_visibility_metrics(
        rgb_chw,
        valid_union,
        sensor_id=sensor_id,
        max_nodata_fraction=max_nodata_fraction,
        max_bright_fraction=max_bright_fraction,
    )
    saved_png = save_rgb_preview_png(rgb_chw, valid_union, preview_png_path)
    rel_png = (
        saved_png.relative_to(run_root).as_posix()
        if saved_png.is_relative_to(run_root)
        else saved_png.as_posix()
    )
    return RgbPreviewScore(
        stac_item_id=item_id,
        acquisition_datetime=acq_dt,
        scene_cloud_cover_pct=cloud_info.scene_cloud_cover_pct,
        preview_nodata_fraction=metrics["preview_nodata_fraction"],
        preview_bright_fraction=metrics["preview_bright_fraction"],
        preview_haze_score=metrics["preview_haze_score"],
        visibility_score=metrics["visibility_score"],
        recommended=metrics["recommended"],
        screening_source=screening_source,
        preview_png_rel=rel_png,
        elapsed_seconds=round(time.perf_counter() - t0, 3),
    )
  except Exception as exc:  # pylint: disable=broad-except
    logger.warning("RGB preview screening unavailable for %s: %s", item_id, exc)
    return RgbPreviewScore(
        stac_item_id=item_id,
        acquisition_datetime=acq_dt,
        scene_cloud_cover_pct=cloud_info.scene_cloud_cover_pct,
        preview_nodata_fraction=1.0,
        preview_bright_fraction=1.0,
        preview_haze_score=1.0,
        visibility_score=0.0,
        recommended=False,
        screening_source="unavailable",
        preview_png_rel=None,
        elapsed_seconds=round(time.perf_counter() - t0, 3),
        note=str(exc)[:200],
    )


def search_alternative_stac_items(
    *,
    stac_url: str,
    collection: str,
    aoi_bounds_metric: tuple[float, float, float, float],
    aoi_crs: str,
    start_date: str,
    end_exclusive: str,
    exclude_item_ids: set[str],
    partner_datetime: str | None = None,
    max_pair_delta_seconds: int = 604800,
    max_candidates: int = 4,
    timeout_s: int = 120,
    max_attempts: int = 3,
    retry_wait_s: float = 60.0,
) -> list[dict[str, Any]]:
  """Searches STAC for alternative items fully covering an AOI within date/pair bounds."""
  wgs_bounds = transform_bounds(
      CRS.from_user_input(aoi_crs),
      CRS.from_epsg(4326),
      *aoi_bounds_metric,
      densify_pts=16,
  )
  aoi_poly_wgs = box(*wgs_bounds)

  partner_dt = (
      datetime.fromisoformat(partner_datetime.replace("Z", "+00:00"))
      if partner_datetime
      else None
  )

  # STAC datetime range uses closed start / end; trim end_exclusive slightly or filter in Python.
  dt_range = f"{start_date}/{end_exclusive}"
  items: list[dict[str, Any]] = []
  last_err: Exception | None = None
  for attempt in range(max_attempts):
    try:
      client = Client.open(stac_url, timeout=timeout_s)
      search = client.search(
          collections=[collection],
          bbox=list(wgs_bounds),
          datetime=dt_range,
          limit=50,
      )
      items = [it.to_dict() for it in search.items()]
      break
    except Exception as exc:  # pylint: disable=broad-except
      last_err = exc
      if _is_permanent_http_error(exc) or attempt + 1 >= max_attempts:
        logger.warning(
            "Alternative STAC search failed for %s: %s", collection, last_err
        )
        return []
      time.sleep(_retry_delay_seconds(attempt, exc, default_wait_s=retry_wait_s))

  eligible: list[tuple[float, str, dict[str, Any]]] = []
  end_dt = datetime.fromisoformat(end_exclusive.replace("Z", "+00:00"))
  for item in items:
    iid = str(item.get("id") or "")
    if not iid or iid in exclude_item_ids:
      continue
    geom = item.get("geometry")
    if geom is not None:
      try:
        item_poly = shape(geom)
        if not item_poly.covers(aoi_poly_wgs):
          continue
      except Exception:  # pylint: disable=broad-except
        pass
    props = item.get("properties") or {}
    dt_str = str(props.get("datetime") or "")
    if dt_str:
      try:
        item_dt = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
        if item_dt >= end_dt:
          continue
        if partner_dt is not None:
          if abs((item_dt - partner_dt).total_seconds()) > max_pair_delta_seconds:
            continue
      except ValueError:
        pass
    cloud = inspect_cloud_metadata(props)
    sort_cloud = cloud.scene_cloud_cover_pct if cloud.scene_cloud_cover_pct is not None else 50.0
    eligible.append((sort_cloud, iid, item))

  eligible.sort(key=lambda x: (x[0], x[1]))
  return [x[2] for x in eligible[:max_candidates]]
