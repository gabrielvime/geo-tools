"""P04: Target EPSG:10857 AOI grids, direct warp, and conservative support masks.

Implements pilot specification §6:
  - Target grid built strictly from GeoPackage AOI bounds `(xmin, ymin, xmax, ymax)`
    using Rasterio Affine `(r, 0, xmin, 0, -r, ymax)` in `EPSG:10857`.
  - Direct single-pass warp in `float64` (`cubic` for continuous bands, `nearest`
    for categorical SCL), or direct slice if native grid already matches target.
  - Conservative 4x4 bicubic support mask: transforms destination pixel centers
    into continuous source pixel coordinates `(u, v) = inv_affine(x, y) - 0.5`
    and requires all 16 neighbors in `[floor(u)-1..floor(u)+2] x [floor(v)-1..floor(v)+2]`
    to be inside the source raster and valid in the source band.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from pyproj import Transformer
from rasterio.crs import CRS
from rasterio.transform import Affine
from rasterio.warp import Resampling, reproject


@dataclass(frozen=True)
class TargetGridSpec:
  """Exact target raster grid aligned to an AOI square in EPSG:10857."""

  aoi_id: str
  sensor_id: str
  crs: str
  bounds: tuple[float, float, float, float]  # (xmin, ymin, xmax, ymax)
  width: int
  height: int
  gsd_m: float
  transform: Affine


@dataclass(frozen=True)
class AlignedBand:
  """One warped band in float64 (or uint8 for SCL) with its conservative valid mask."""

  data: np.ndarray  # (H, W) float64 or uint8
  valid_mask: np.ndarray  # (H, W) bool
  aligned_invalid_count: int
  direct_slice_used: bool


def build_target_grid(
    aoi_id: str,
    sensor_id: str,
    bounds: tuple[float, float, float, float],
    *,
    epsg: int = 10857,
    gsd_m: float | None = None,
    width: int | None = None,
    height: int | None = None,
) -> TargetGridSpec:
  """Constructs exact Rasterio north-up Affine `(r, 0, xmin, 0, -r, ymax)` (§6)."""
  xmin, ymin, xmax, ymax = (float(v) for v in bounds)
  if xmax <= xmin or ymax <= ymin:
    raise ValueError(f"GRID_MISMATCH: invalid AOI bounds {bounds} for {aoi_id}")

  if sensor_id == "cbers":
    r = float(gsd_m if gsd_m is not None else 2.0)
    w = int(width if width is not None else 1920)
    h = int(height if height is not None else 1920)
  elif sensor_id in ("sentinel", "s2"):
    r = float(gsd_m if gsd_m is not None else 10.0)
    w = int(width if width is not None else 384)
    h = int(height if height is not None else 384)
  else:
    raise ValueError(f"Unsupported sensor_id: {sensor_id!r}")

  if abs((xmax - xmin) - w * r) > 1e-6 or abs((ymax - ymin) - h * r) > 1e-6:
    raise ValueError(
        f"GRID_MISMATCH: AOI bounds ({xmax - xmin}x{ymax - ymin} m) inconsistent "
        f"with {w}x{h} px @ {r} m."
    )

  transform = Affine(r, 0.0, xmin, 0.0, -r, ymax)
  return TargetGridSpec(
      aoi_id=aoi_id,
      sensor_id=sensor_id,
      crs=f"EPSG:{epsg}",
      bounds=(xmin, ymin, xmax, ymax),
      width=w,
      height=h,
      gsd_m=r,
      transform=transform,
  )


def compute_source_valid_mask(
    arr: np.ndarray,
    gdal_mask: np.ndarray | None,
    explicit_nodata: Any,
    *,
    zero_is_nodata: bool = False,
) -> np.ndarray:
  """Computes native source validity mask: finite AND mask>0 AND != explicit_nodata."""
  valid = np.ones(arr.shape, dtype=bool)
  if gdal_mask is not None:
    valid &= gdal_mask > 0
  if np.issubdtype(arr.dtype, np.floating):
    valid &= np.isfinite(arr)
  if explicit_nodata is not None:
    if isinstance(explicit_nodata, float) and math.isnan(explicit_nodata):
      if np.issubdtype(arr.dtype, np.floating):
        valid &= ~np.isnan(arr)
    else:
      valid &= arr != explicit_nodata
  if zero_is_nodata:
    valid &= arr != 0
  return valid


def _grids_exactly_aligned(
    src_crs: CRS,
    src_transform: Affine,
    dst_crs: CRS,
    dst_grid: TargetGridSpec,
    tol: float = 1e-6,
) -> tuple[bool, int, int]:
  """Checks if source and destination share CRS, pixel size, and integer pixel offset."""
  if src_crs != dst_crs:
    return False, 0, 0
  if (
      abs(src_transform.b) > tol
      or abs(src_transform.d) > tol
      or abs(src_transform.a - dst_grid.transform.a) > tol
      or abs(src_transform.e - dst_grid.transform.e) > tol
  ):
    return False, 0, 0
  col_off = (dst_grid.transform.c - src_transform.c) / src_transform.a
  row_off = (dst_grid.transform.f - src_transform.f) / src_transform.e
  c_int, r_int = round(col_off), round(row_off)
  if abs(col_off - c_int) <= tol and abs(row_off - r_int) <= tol:
    return True, int(r_int), int(c_int)
  return False, 0, 0


def compute_conservative_support_mask(
    src_valid: np.ndarray,
    src_transform: Affine,
    src_crs: Any,
    dst_grid: TargetGridSpec,
    *,
    mode: str = "cubic",
    block_rows: int = 256,
) -> np.ndarray:
  """Computes conservative support validity mask on `dst_grid` in row blocks (§6).

  For `mode == "cubic"`: transforms each destination pixel center `(x, y)` to
  continuous source pixel coordinates `(u, v) = inv_src(x, y) - 0.5` and marks a
  destination pixel valid iff ALL 16 neighbors in
  `[floor(u)-1 .. floor(u)+2] x [floor(v)-1 .. floor(v)+2]` lie inside `src_valid`
  and are True.

  For `mode == "nearest"`: requires the nearest source pixel `(round(u), round(v))`
  to lie inside `src_valid` and be True.
  """
  src_h, src_w = src_valid.shape
  src_crs_obj = CRS.from_user_input(src_crs)
  dst_crs_obj = CRS.from_user_input(dst_grid.crs)
  same_crs = src_crs_obj == dst_crs_obj
  transformer = (
      None
      if same_crs
      else Transformer.from_crs(dst_crs_obj, src_crs_obj, always_xy=True)
  )
  inv_src = ~src_transform

  # Precompute 2D cumulative sum of invalid source pixels for O(1) 4x4 box check!
  if mode == "cubic":
    inv_int = (~src_valid).astype(np.int32)
    integral = np.pad(inv_int, ((1, 0), (1, 0)), mode="constant", constant_values=0)
    integral = integral.cumsum(axis=0).cumsum(axis=1)

  out_valid = np.zeros((dst_grid.height, dst_grid.width), dtype=bool)
  col_centers = dst_grid.transform.c + (np.arange(dst_grid.width, dtype=np.float64) + 0.5) * dst_grid.transform.a

  for r0 in range(0, dst_grid.height, block_rows):
    r1 = min(dst_grid.height, r0 + block_rows)
    row_centers = dst_grid.transform.f + (np.arange(r0, r1, dtype=np.float64) + 0.5) * dst_grid.transform.e
    xs, ys = np.meshgrid(col_centers, row_centers)

    if transformer is not None:
      sx, sy = transformer.transform(xs, ys)
    else:
      sx, sy = xs, ys

    # Continuous center-referenced source pixel coordinates (u=col, v=row).
    u = inv_src.a * sx + inv_src.b * sy + inv_src.c - 0.5
    v = inv_src.d * sx + inv_src.e * sy + inv_src.f - 0.5
    finite_uv = np.isfinite(u) & np.isfinite(v)

    if mode == "nearest":
      ci = np.rint(np.where(finite_uv, u, -999999.0)).astype(np.int64)
      ri = np.rint(np.where(finite_uv, v, -999999.0)).astype(np.int64)
      in_bounds = finite_uv & (ri >= 0) & (ri < src_h) & (ci >= 0) & (ci < src_w)
      block_ok = np.zeros_like(in_bounds)
      if np.any(in_bounds):
        block_ok[in_bounds] = src_valid[ri[in_bounds], ci[in_bounds]]
      out_valid[r0:r1, :] = block_ok
    elif mode == "cubic":
      c0 = np.floor(np.where(finite_uv, u, -999999.0)).astype(np.int64) - 1
      r_lo = np.floor(np.where(finite_uv, v, -999999.0)).astype(np.int64) - 1
      c_hi = c0 + 4  # exclusive upper bound for 4x4 stencil
      r_hi = r_lo + 4
      in_bounds = (
          finite_uv
          & (r_lo >= 0)
          & (r_hi <= src_h)
          & (c0 >= 0)
          & (c_hi <= src_w)
      )
      block_ok = np.zeros_like(in_bounds)
      if np.any(in_bounds):
        rl = r_lo[in_bounds]
        rh = r_hi[in_bounds]
        cl = c0[in_bounds]
        ch = c_hi[in_bounds]
        bad_in_4x4 = (
            integral[rh, ch]
            - integral[rl, ch]
            - integral[rh, cl]
            + integral[rl, cl]
        )
        block_ok[in_bounds] = bad_in_4x4 == 0
      out_valid[r0:r1, :] = block_ok
    else:
      raise ValueError(f"Unsupported support mode: {mode!r}")

  return out_valid


def align_continuous_band(
    src_float64: np.ndarray,
    src_valid: np.ndarray,
    src_transform: Affine,
    src_crs: Any,
    dst_grid: TargetGridSpec,
    *,
    conservative_support: bool = True,
) -> AlignedBand:
  """Aligns a float64 continuous band onto `dst_grid` via direct slice or cubic warp."""
  src_crs_obj = CRS.from_user_input(src_crs)
  dst_crs_obj = CRS.from_user_input(dst_grid.crs)

  # Ensure invalid source pixels are strictly NaN so they never enter cubic kernels as 0.
  src_clean = np.where(src_valid, src_float64.astype(np.float64, copy=False), np.nan)

  aligned, r_off, c_off = _grids_exactly_aligned(
      src_crs_obj, src_transform, dst_crs_obj, dst_grid
  )
  if aligned:
    dst = np.full((dst_grid.height, dst_grid.width), np.nan, dtype=np.float64)
    dst_valid = np.zeros((dst_grid.height, dst_grid.width), dtype=bool)
    sr0 = max(0, r_off)
    sc0 = max(0, c_off)
    sr1 = min(src_clean.shape[0], r_off + dst_grid.height)
    sc1 = min(src_clean.shape[1], c_off + dst_grid.width)
    if sr1 > sr0 and sc1 > sc0:
      dr0, dc0 = sr0 - r_off, sc0 - c_off
      dr1, dc1 = dr0 + (sr1 - sr0), dc0 + (sc1 - sc0)
      dst[dr0:dr1, dc0:dc1] = src_clean[sr0:sr1, sc0:sc1]
      dst_valid[dr0:dr1, dc0:dc1] = src_valid[sr0:sr1, sc0:sc1] & np.isfinite(
          dst[dr0:dr1, dc0:dc1]
      )
    return AlignedBand(
        data=np.where(dst_valid, dst, np.nan),
        valid_mask=dst_valid,
        aligned_invalid_count=int(dst.size - np.count_nonzero(dst_valid)),
        direct_slice_used=True,
    )

  dst = np.full((dst_grid.height, dst_grid.width), np.nan, dtype=np.float64)
  reproject(
      source=src_clean,
      destination=dst,
      src_transform=src_transform,
      src_crs=src_crs_obj,
      src_nodata=np.nan,
      dst_transform=dst_grid.transform,
      dst_crs=dst_crs_obj,
      dst_nodata=np.nan,
      resampling=Resampling.cubic,
  )

  dst_valid = np.isfinite(dst)
  if conservative_support:
    dst_valid &= compute_conservative_support_mask(
        src_valid, src_transform, src_crs_obj, dst_grid, mode="cubic"
    )
  dst = np.where(dst_valid, dst, np.nan)
  return AlignedBand(
      data=dst,
      valid_mask=dst_valid,
      aligned_invalid_count=int(dst.size - np.count_nonzero(dst_valid)),
      direct_slice_used=False,
  )


def align_categorical_band(
    src_u8: np.ndarray,
    src_valid: np.ndarray,
    src_transform: Affine,
    src_crs: Any,
    dst_grid: TargetGridSpec,
    *,
    fill_value: int = 0,
) -> AlignedBand:
  """Aligns a categorical uint8 band (e.g. SCL) via nearest-neighbor only (§8.3)."""
  src_crs_obj = CRS.from_user_input(src_crs)
  dst_crs_obj = CRS.from_user_input(dst_grid.crs)
  dst = np.full((dst_grid.height, dst_grid.width), fill_value, dtype=np.uint8)
  reproject(
      source=src_u8.astype(np.uint8, copy=False),
      destination=dst,
      src_transform=src_transform,
      src_crs=src_crs_obj,
      dst_transform=dst_grid.transform,
      dst_crs=dst_crs_obj,
      resampling=Resampling.nearest,
  )
  support = compute_conservative_support_mask(
      src_valid, src_transform, src_crs_obj, dst_grid, mode="nearest"
  )
  return AlignedBand(
      data=dst,
      valid_mask=support,
      aligned_invalid_count=int(dst.size - np.count_nonzero(support)),
      direct_slice_used=False,
  )
