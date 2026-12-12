"""Raster spatial interpolation utilities (IDW and FMM)."""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np
from scipy.ndimage import distance_transform_edt

from type_aliases import ImageHW


@dataclass(frozen=True)
class IdwFillResult:
  """Result and diagnostics of deterministic closed-disk IDW gap filling (§9.2)."""

  image_chw: np.ndarray  # float64 (C, H, W)
  inpaint_applied: bool
  nodata_pixel_count: int
  nodata_max_distance_m: float
  inpainted_pixel_count: int
  inpaint_unfilled_count: int
  donor_count_min: int | None
  donor_count_median: float | None
  donor_count_max: int | None
  accepted: bool
  rejection_reason: str | None = None


def closed_disk_offsets(gsd_m: float, max_distance_m: float) -> list[tuple[int, int, float]]:
  """Enumerates all non-zero integer `(dr, dc, dist_m)` offsets within `max_distance_m`.

  Examples:
    - CBERS (`gsd_m=2.0`, `max_distance_m=10.0`): `dr^2 + dc^2 <= 25` -> 80 offsets.
    - Sentinel (`gsd_m=10.0`, `max_distance_m=10.0`): `dr^2 + dc^2 <= 1` -> 4 orthogonal offsets.
  """
  if gsd_m <= 0.0 or max_distance_m < 0.0:
    raise ValueError(f"Invalid gsd_m={gsd_m} or max_distance_m={max_distance_m}.")
  max_px_sq = (max_distance_m / gsd_m) ** 2 + 1e-9
  radius_px = int(math.floor(max_distance_m / gsd_m + 1e-9))
  offsets: list[tuple[int, int, float]] = []
  for dr in range(-radius_px, radius_px + 1):
    for dc in range(-radius_px, radius_px + 1):
      if dr == 0 and dc == 0:
        continue
      dist_sq = dr * dr + dc * dc
      if dist_sq <= max_px_sq:
        offsets.append((dr, dc, math.sqrt(dist_sq) * gsd_m))
  return offsets


def idw_fill(
    image_chw: np.ndarray,
    nodata_mask_hw: np.ndarray,
    *,
    gsd_m: float,
    max_distance_m: float = 10.0,
    power: float = 2.0,
    excluded_donors_hw: np.ndarray | None = None,
) -> IdwFillResult:
  """Simultaneous non-recursive IDW filling over `nodata_mask_hw` using common donors.

  Strictly follows pilot specification §9.2:
    - Uses frozen donors ``K = (~nodata_mask) & (~excluded_donors)`` across ALL bands
      so weights and donors are identical per band (preserving spectral vectors).
    - Computes exact Euclidean center-to-center distance via ``distance_transform_edt``.
    - Rejects with ``NODATA_UNFILLABLE`` if no donors exist or any target pixel is
      farther than ``max_distance_m`` from the nearest donor.
    - Leaves all pixels outside ``nodata_mask_hw`` completely unchanged.
  """
  if image_chw.ndim != 3:
    raise ValueError(f"Expected 3D image (C, H, W), got {image_chw.shape}.")
  c, height, width = image_chw.shape
  n_mask = nodata_mask_hw.astype(bool, copy=False)
  if n_mask.shape != (height, width):
    raise ValueError(f"nodata_mask shape {n_mask.shape} != {(height, width)}.")

  out = image_chw.astype(np.float64, copy=True)
  nodata_count = int(np.count_nonzero(n_mask))
  if nodata_count == 0:
    return IdwFillResult(
        image_chw=out,
        inpaint_applied=False,
        nodata_pixel_count=0,
        nodata_max_distance_m=0.0,
        inpainted_pixel_count=0,
        inpaint_unfilled_count=0,
        donor_count_min=None,
        donor_count_median=None,
        donor_count_max=None,
        accepted=True,
    )

  donors = (~n_mask) & np.all(np.isfinite(out), axis=0)
  if excluded_donors_hw is not None:
    if excluded_donors_hw.shape != (height, width):
      raise ValueError("excluded_donors_hw shape mismatch.")
    donors &= ~excluded_donors_hw.astype(bool, copy=False)

  if not np.any(donors):
    return IdwFillResult(
        image_chw=out,
        inpaint_applied=False,
        nodata_pixel_count=nodata_count,
        nodata_max_distance_m=float("inf"),
        inpainted_pixel_count=0,
        inpaint_unfilled_count=nodata_count,
        donor_count_min=0,
        donor_count_median=0.0,
        donor_count_max=0,
        accepted=False,
        rejection_reason="NODATA_UNFILLABLE",
    )

  dist_map = distance_transform_edt(~donors, sampling=(gsd_m, gsd_m))
  target_rows, target_cols = np.nonzero(n_mask)
  target_dists = dist_map[target_rows, target_cols]
  max_dist = float(np.max(target_dists))

  if max_dist > max_distance_m + 1e-9:
    unfillable = int(np.count_nonzero(target_dists > max_distance_m + 1e-9))
    return IdwFillResult(
        image_chw=out,
        inpaint_applied=False,
        nodata_pixel_count=nodata_count,
        nodata_max_distance_m=max_dist,
        inpainted_pixel_count=0,
        inpaint_unfilled_count=unfillable,
        donor_count_min=None,
        donor_count_median=None,
        donor_count_max=None,
        accepted=False,
        rejection_reason="NODATA_UNFILLABLE",
    )

  offsets = closed_disk_offsets(gsd_m, max_distance_m)
  weight_sum = np.zeros(nodata_count, dtype=np.float64)
  donor_counts = np.zeros(nodata_count, dtype=np.int64)
  weighted_vals = np.zeros((c, nodata_count), dtype=np.float64)

  # Frozen donor source array (never mutated during simultaneous filling).
  frozen = out

  for dr, dc, dist_m in offsets:
    nr = target_rows + dr
    nc = target_cols + dc
    in_bounds = (nr >= 0) & (nr < height) & (nc >= 0) & (nc < width)
    if not np.any(in_bounds):
      continue
    idx_in = np.nonzero(in_bounds)[0]
    r_in = nr[idx_in]
    c_in = nc[idx_in]
    is_donor = donors[r_in, c_in]
    if not np.any(is_donor):
      continue
    idx_ok = idx_in[is_donor]
    r_ok = r_in[is_donor]
    c_ok = c_in[is_donor]
    w = 1.0 / (dist_m**power)
    weight_sum[idx_ok] += w
    donor_counts[idx_ok] += 1
    weighted_vals[:, idx_ok] += w * frozen[:, r_ok, c_ok]

  unfilled = int(np.count_nonzero(donor_counts == 0))
  if unfilled > 0:
    return IdwFillResult(
        image_chw=out,
        inpaint_applied=False,
        nodata_pixel_count=nodata_count,
        nodata_max_distance_m=max_dist,
        inpainted_pixel_count=0,
        inpaint_unfilled_count=unfilled,
        donor_count_min=int(np.min(donor_counts)),
        donor_count_median=float(np.median(donor_counts)),
        donor_count_max=int(np.max(donor_counts)),
        accepted=False,
        rejection_reason="NODATA_UNFILLABLE",
    )

  out[:, target_rows, target_cols] = weighted_vals / weight_sum[np.newaxis, :]
  return IdwFillResult(
      image_chw=out,
      inpaint_applied=True,
      nodata_pixel_count=nodata_count,
      nodata_max_distance_m=max_dist,
      inpainted_pixel_count=nodata_count,
      inpaint_unfilled_count=0,
      donor_count_min=int(np.min(donor_counts)),
      donor_count_median=float(np.median(donor_counts)),
      donor_count_max=int(np.max(donor_counts)),
      accepted=True,
  )


def fmm(image: ImageHW, grid: int = 3, no_data=np.nan) -> np.ndarray:
  """Legacy OpenCV Fast Marching Method (FMM) Telea inpainting."""
  if image.dtype != np.float32:
    raise ValueError("Image must be in np.float32 format.")
  work = np.where(image == no_data, np.nan, image).astype(np.float32, copy=True)
  mask = np.isnan(work).astype(np.uint8) * 255
  work[np.isnan(work)] = 0.0
  return cv2.inpaint(work, mask, inpaintRadius=grid, flags=cv2.INPAINT_TELEA)
