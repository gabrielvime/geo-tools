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

import numpy as np
import rasterio
from rasterio.crs import CRS

from acquisition.config import sha256_file
from acquisition.geometry import TargetGridSpec

FLAG_CLOUD = 1 << 0
FLAG_SHADOW = 1 << 1
FLAG_DEFECT = 1 << 2
FLAG_UNKNOWN = 1 << 3
FLAG_SNOW_ICE = 1 << 4


@dataclass(frozen=True)
class QualityMasksResult:
  """Provisional N, V, and quality_flags arrays plus AOI quality fractions."""

  nodata_u8: np.ndarray
  quality_flags_u8: np.ndarray
  validity_u8: np.ndarray
  aoi_cloud_fraction: float | None
  aoi_shadow_fraction: float | None
  valid_pixel_count: int
  valid_fraction: float
  scl_histogram: dict[str, int] | None


@dataclass(frozen=True)
class ExportedAttemptFiles:
  """Paths, SHA-256 checksums, and verification flags for one exported attempt."""

  image_path: Path
  image_sha256: str
  nodata_mask_path: Path
  nodata_mask_sha256: str
  validity_mask_path: Path
  validity_mask_sha256: str
  quality_flags_path: Path
  quality_flags_sha256: str
  bytes_stored: int
  grid_pass: bool
  finite_pass: bool
  range_pass: bool
  mask_pass: bool


def build_quality_masks(
    nodata_mask_hw: np.ndarray,
    *,
    sensor_id: str,
    scl_hw: np.ndarray | None = None,
    scl_support_hw: np.ndarray | None = None,
) -> QualityMasksResult:
  """Builds `nodata_mask`, provisional `quality_flags`, and `validity_mask` (§10.1–§10.3)."""
  n_bool = nodata_mask_hw.astype(bool, copy=False)
  flags = np.zeros(n_bool.shape, dtype=np.uint8)
  scl_hist: dict[str, int] | None = None
  cloud_frac: float | None = None
  shadow_frac: float | None = None
  total_px = int(n_bool.size)

  if sensor_id == "sentinel" and scl_hw is not None:
    scl_u8 = scl_hw.astype(np.uint8, copy=False)
    scl_ok = (
        scl_support_hw.astype(bool, copy=False)
        if scl_support_hw is not None
        else np.ones(n_bool.shape, dtype=bool)
    )
    scl_hist = {str(code): int(np.count_nonzero(scl_ok & (scl_u8 == code))) for code in range(12)}
    scl_hist["unsupported"] = int(np.count_nonzero(~scl_ok))

    # Map initial SCL codes to quality_flags bits (2 & 7 are kept for human review, §10.1).
    cloud_mask = scl_ok & np.isin(scl_u8, (8, 9, 10))
    shadow_mask = scl_ok & (scl_u8 == 3)
    defect_mask = scl_ok & (scl_u8 == 1)
    unknown_mask = (~scl_ok) | (scl_ok & (scl_u8 == 0))
    snow_mask = scl_ok & (scl_u8 == 11)

    flags[cloud_mask] |= FLAG_CLOUD
    flags[shadow_mask] |= FLAG_SHADOW
    flags[defect_mask] |= FLAG_DEFECT
    flags[unknown_mask] |= FLAG_UNKNOWN
    flags[snow_mask] |= FLAG_SNOW_ICE

    cloud_frac = float(np.count_nonzero(cloud_mask)) / total_px
    shadow_frac = float(np.count_nonzero(shadow_mask)) / total_px

  # Invariant (§10.3): V = (~N) & (quality_flags == 0); N=1 always implies V=0.
  v_bool = (~n_bool) & (flags == 0)
  valid_count = int(np.count_nonzero(v_bool))
  return QualityMasksResult(
      nodata_u8=n_bool.astype(np.uint8),
      quality_flags_u8=flags,
      validity_u8=v_bool.astype(np.uint8),
      aoi_cloud_fraction=cloud_frac,
      aoi_shadow_fraction=shadow_frac,
      valid_pixel_count=valid_count,
      valid_fraction=valid_count / total_px if total_px else 0.0,
      scl_histogram=scl_hist,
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

  with rasterio.open(nodata_path) as sn, rasterio.open(validity_path) as sv, rasterio.open(
      flags_path
  ) as sf:
    n_read = sn.read(1)
    v_read = sv.read(1)
    f_read = sf.read(1)
    mask_pass = (
        sn.crs == expected_crs
        and sv.crs == expected_crs
        and sf.crs == expected_crs
        and n_read.shape == (grid.height, grid.width)
        and v_read.shape == (grid.height, grid.width)
        and f_read.shape == (grid.height, grid.width)
        and set(np.unique(n_read).tolist()).issubset({0, 1})
        and set(np.unique(v_read).tolist()).issubset({0, 1})
        and not bool(np.any((n_read == 1) & (v_read == 1)))
        and bool(np.array_equal(v_read == 1, (n_read == 0) & (f_read == 0)))
    )

  if not (grid_pass and finite_pass and range_pass and mask_pass):
    raise ValueError(
        f"EXPORT_INTEGRITY_FAILED: grid={grid_pass}, finite={finite_pass}, "
        f"range={range_pass}, mask={mask_pass}"
    )

  total_bytes = sum(
      p.stat().st_size for p in (image_path, nodata_path, validity_path, flags_path)
  )
  return ExportedAttemptFiles(
      image_path=image_path,
      image_sha256=img_sha,
      nodata_mask_path=nodata_path,
      nodata_mask_sha256=n_sha,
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
    max_pair_delta_seconds: int = 604800,
) -> dict[str, Any]:
  """Audits temporal delta, 5:1 grid alignment, and common valid support of a pair (§11)."""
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
        "coregistration_method": "grid_comparison_pending_visual_review",
        "tie_points_count": None,
        "shift_dx_m": None,
        "shift_dy_m": None,
        "coregistration_rmse_m": None,
        "visible_change": "uncertain",
        "pair_status": "rejected",
        "review_note": f"PAIR_DELTA_EXCEEDED ({delta_seconds:.1f}s > {max_pair_delta_seconds}s)",
        "reference_iou_10m": None,
        "reference_dice_10m": None,
    }

  overlap_frac: float | None = None
  common_valid_frac: float | None = None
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
      else:
        pair_status = "rejected"
        note = "GRID_MISMATCH between CBERS and Sentinel pair grids."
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
      "coregistration_method": "grid_comparison_pending_visual_review",
      "tie_points_count": None,
      "shift_dx_m": None,
      "shift_dy_m": None,
      "coregistration_rmse_m": None,
      "visible_change": "uncertain",
      "pair_status": pair_status,
      "review_note": note,
      "reference_iou_10m": None,
      "reference_dice_10m": None,
  }
