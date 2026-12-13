"""P05 & P06: Sensor radiometry, Gram-Schmidt fusion, 1% NoData gate, IDW, and clipping.

Implements pilot specification §7, §8, and §9:
  - Sentinel-2 C1 L2A decoding (`rho = DN * scale + offset`) with strict STAC vs
    TIFF tag conflict checking and deterministic 5-pixel verification (§8.2, §8.4).
  - CBERS-4A 10-bit coding verification, Float64 Gram-Schmidt Mode 1 fusion, and
    8 m degraded SAM/ERGAS spectral consistency (§7.1–§7.5).
  - Exact integer 1% NoData threshold (`100 * n <= H * W`, §9.1).
  - Deterministic non-recursive closed-disk IDW (`r <= 10 m`, `p = 2`, common
    donors across all bands, §9.2).
  - Fixed CBERS `/1023` scaling, pre/post `[0, 1]` clipping statistics over `K`
    and filled pixels, and Float32 export conversion (§9.3).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from raster.interpolate import IdwFillResult, idw_fill
from raster.pansharpening import compute_spectral_consistency, gram_schmidt_float64

CBERS_BAND_NAMES = ("R", "G", "B", "NIR")
SENTINEL_BAND_NAMES = ("R", "G", "B", "NIR", "SWIR16", "SWIR22")


@dataclass(frozen=True)
class ResolvedEncoding:
  """Audited per-asset scale/offset encoding for Sentinel-2."""

  applied_scale: float
  applied_offset: float
  source_scale: float | None
  source_offset: float | None
  evidence: str
  conversion_count: int = 1


@dataclass(frozen=True)
class BandStatsRecord:
  """Pre- and post-clipping per-band statistics over original valid support `K`."""

  band_name: str
  stats_valid_count: int
  preclip_min: float | None
  preclip_p01: float | None
  preclip_p50: float | None
  preclip_p99: float | None
  preclip_max: float | None
  preclip_mean: float | None
  preclip_std: float | None
  clipped_below_zero_count: int
  clipped_above_one_count: int
  clipped_below_zero_fraction: float | None
  clipped_above_one_fraction: float | None
  filled_clipped_count: int
  postclip_min: float | None
  postclip_p01: float | None
  postclip_p50: float | None
  postclip_p99: float | None
  postclip_max: float | None
  postclip_mean: float | None
  postclip_std: float | None


@dataclass(frozen=True)
class FillAndScaleResult:
  """Result of P06: 1% NoData gate + IDW + fixed scaling + [0, 1] clipping."""

  image_chw_f32: np.ndarray  # float32 (C, H, W)
  nodata_mask_hw: np.ndarray  # bool (H, W), True = originally invalid/warp-affected
  nodata_pixel_count: int
  nodata_fraction: float
  idw: IdwFillResult | None
  band_stats: list[BandStatsRecord]
  radiometric_unit: str
  normalization_method: str
  accepted: bool
  rejection_reason: str | None = None


def resolve_sentinel_encoding(
    *,
    stac_scale: float | None,
    stac_offset: float | None,
    tiff_scale: float | None,
    tiff_offset: float | None,
    fail_on_unknown: bool = True,
) -> ResolvedEncoding:
  """Resolves Sentinel-2 scale/offset from STAC and TIFF metadata, blocking conflicts (§8.2)."""
  has_stac = stac_scale is not None or stac_offset is not None
  has_tiff = tiff_scale is not None or tiff_offset is not None

  if has_stac and has_tiff:
    if (
        stac_scale is not None
        and tiff_scale is not None
        and abs(stac_scale - tiff_scale) > 1e-12
    ) or (
        stac_offset is not None
        and tiff_offset is not None
        and abs(stac_offset - tiff_offset) > 1e-12
    ):
      raise ValueError(
          f"RADIOMETRY_UNRESOLVED: STAC (scale={stac_scale}, offset={stac_offset}) "
          f"conflicts with TIFF tags (scale={tiff_scale}, offset={tiff_offset})."
      )

  scale = stac_scale if stac_scale is not None else tiff_scale
  offset = stac_offset if stac_offset is not None else tiff_offset

  if scale is None or offset is None:
    if fail_on_unknown:
      raise ValueError(
          f"RADIOMETRY_UNRESOLVED: missing explicit scale/offset "
          f"(stac=({stac_scale},{stac_offset}), tiff=({tiff_scale},{tiff_offset}))."
      )
    raise ValueError("RADIOMETRY_UNRESOLVED: unresolved Sentinel-2 scale/offset.")

  evidence = "stac_raster_bands" if has_stac else "tiff_tags"
  if has_stac and has_tiff:
    evidence = "stac_and_tiff_consistent"

  return ResolvedEncoding(
      applied_scale=float(scale),
      applied_offset=float(offset),
      source_scale=stac_scale if stac_scale is not None else tiff_scale,
      source_offset=stac_offset if stac_offset is not None else tiff_offset,
      evidence=evidence,
  )


def decode_sentinel_band_float64(
    raw_dn: np.ndarray,
    src_valid: np.ndarray,
    encoding: ResolvedEncoding,
) -> tuple[np.ndarray, list[dict[str, Any]], dict[str, int]]:
  """Converts valid Sentinel-2 DN pixels to float64 BOA reflectance with 5-px audit (§8.4)."""
  raw64 = raw_dn.astype(np.float64, copy=False)
  refl = np.full(raw_dn.shape, np.nan, dtype=np.float64)
  if np.any(src_valid):
    refl[src_valid] = (
        raw64[src_valid] * encoding.applied_scale + encoding.applied_offset
    )

  # Deterministic 5-pixel spot check across valid indices (§8.4).
  valid_indices = np.flatnonzero(src_valid)
  checks: list[dict[str, Any]] = []
  if valid_indices.size > 0:
    sample_positions = np.linspace(
        0, valid_indices.size - 1, num=min(5, valid_indices.size), dtype=np.int64
    )
    flat_raw = raw64.ravel()
    flat_refl = refl.ravel()
    for pos in sample_positions:
      flat_idx = int(valid_indices[pos])
      r_idx, c_idx = divmod(flat_idx, raw_dn.shape[1])
      dn_val = float(flat_raw[flat_idx])
      actual = float(flat_refl[flat_idx])
      expected = dn_val * encoding.applied_scale + encoding.applied_offset
      tol = 1e-10 * max(1.0, abs(expected))
      if abs(actual - expected) > tol:
        raise ValueError(
            f"RADIOMETRY_UNRESOLVED: spot check failed at ({r_idx},{c_idx}): "
            f"actual={actual} vs expected={expected}"
        )
      checks.append({
          "row": r_idx,
          "col": c_idx,
          "dn": dn_val,
          "expected": expected,
          "actual": actual,
      })

  pre_warp_extrema = {
      "below_zero_count": int(np.count_nonzero(refl[src_valid] < 0.0))
      if np.any(src_valid)
      else 0,
      "above_one_count": int(np.count_nonzero(refl[src_valid] > 1.0))
      if np.any(src_valid)
      else 0,
  }
  return refl, checks, pre_warp_extrema


def verify_cbers_10bit_coding(
    raw_arrays: dict[str, np.ndarray],
    valid_masks: dict[str, np.ndarray],
    *,
    expected_dn_max: int = 1023,
) -> dict[str, Any]:
  """Confirms CBERS-4A raw bands conform to conventional 10-bit DN [0, 1023] (§7.1)."""
  per_band: dict[str, Any] = {}
  out_of_range_bands: list[str] = []
  for key, arr in raw_arrays.items():
    vm = valid_masks[key]
    if not np.any(vm):
      per_band[key] = {"min": None, "max": None, "above_expected": 0, "negative": 0}
      continue
    vals = arr[vm]
    b_min = float(np.min(vals))
    b_max = float(np.max(vals))
    above = int(np.count_nonzero(vals > expected_dn_max))
    neg = int(np.count_nonzero(vals < 0))
    per_band[key] = {"min": b_min, "max": b_max, "above_expected": above, "negative": neg}
    if above > 0 or neg > 0:
      out_of_range_bands.append(key)

  if out_of_range_bands:
    raise ValueError(
        f"RADIOMETRY_UNRESOLVED: CBERS raw values exceed [0, {expected_dn_max}] in "
        f"bands {out_of_range_bands}: {per_band}"
    )
  mins = [v["min"] for v in per_band.values() if v["min"] is not None]
  maxs = [v["max"] for v in per_band.values() if v["max"] is not None]
  return {
      "expected_dn_max": expected_dn_max,
      "per_band": per_band,
      "global_min": min(mins) if mins else None,
      "global_max": max(maxs) if maxs else None,
      "confirmed": True,
  }


def check_nodata_limit(
    nodata_mask_hw: np.ndarray,
    *,
    max_fraction: float = 0.01,
) -> tuple[bool, int, float]:
  """Checks NoData pixel count against `max_fraction` (exact integer check for 1%, §9.1)."""
  n_invalid = int(np.count_nonzero(nodata_mask_hw))
  total = int(nodata_mask_hw.size)
  if total == 0:
    return False, 0, 1.0
  if abs(max_fraction - 0.01) < 1e-12:
    within = 100 * n_invalid <= total
  else:
    within = n_invalid <= int(np.floor(max_fraction * total + 1e-9))
  return within, n_invalid, (n_invalid / total)


def check_nodata_limit_1pct(nodata_mask_hw: np.ndarray) -> tuple[bool, int, float]:
  """Exact integer 1% NoData limit `100 * n <= H * W` (§9.1)."""
  return check_nodata_limit(nodata_mask_hw, max_fraction=0.01)


def _compute_band_stats(
    band_name: str,
    pre_clip_hw: np.ndarray,
    post_clip_hw: np.ndarray,
    k_mask: np.ndarray,
    filled_mask: np.ndarray,
    clip_min: float,
    clip_max: float,
) -> BandStatsRecord:
  """Computes pre- and post-clipping linear quantiles & ddof=0 stats over K (§9.3)."""
  k_count = int(np.count_nonzero(k_mask))
  if k_count == 0:
    return BandStatsRecord(
        band_name=band_name,
        stats_valid_count=0,
        preclip_min=None,
        preclip_p01=None,
        preclip_p50=None,
        preclip_p99=None,
        preclip_max=None,
        preclip_mean=None,
        preclip_std=None,
        clipped_below_zero_count=0,
        clipped_above_one_count=0,
        clipped_below_zero_fraction=None,
        clipped_above_one_fraction=None,
        filled_clipped_count=0,
        postclip_min=None,
        postclip_p01=None,
        postclip_p50=None,
        postclip_p99=None,
        postclip_max=None,
        postclip_mean=None,
        postclip_std=None,
    )

  pre_k = pre_clip_hw[k_mask]
  post_k = post_clip_hw[k_mask]
  pre_q = np.percentile(pre_k, [1, 50, 99], method="linear")
  post_q = np.percentile(post_k, [1, 50, 99], method="linear")
  below_k = int(np.count_nonzero(pre_k < clip_min))
  above_k = int(np.count_nonzero(pre_k > clip_max))

  filled_clipped = 0
  if np.any(filled_mask):
    pre_f = pre_clip_hw[filled_mask]
    filled_clipped = int(np.count_nonzero((pre_f < clip_min) | (pre_f > clip_max)))

  return BandStatsRecord(
      band_name=band_name,
      stats_valid_count=k_count,
      preclip_min=float(np.min(pre_k)),
      preclip_p01=float(pre_q[0]),
      preclip_p50=float(pre_q[1]),
      preclip_p99=float(pre_q[2]),
      preclip_max=float(np.max(pre_k)),
      preclip_mean=float(np.mean(pre_k, dtype=np.float64)),
      preclip_std=float(np.std(pre_k, ddof=0, dtype=np.float64)),
      clipped_below_zero_count=below_k,
      clipped_above_one_count=above_k,
      clipped_below_zero_fraction=below_k / k_count,
      clipped_above_one_fraction=above_k / k_count,
      filled_clipped_count=filled_clipped,
      postclip_min=float(np.min(post_k)),
      postclip_p01=float(post_q[0]),
      postclip_p50=float(post_q[1]),
      postclip_p99=float(post_q[2]),
      postclip_max=float(np.max(post_k)),
      postclip_mean=float(np.mean(post_k, dtype=np.float64)),
      postclip_std=float(np.std(post_k, ddof=0, dtype=np.float64)),
  )


def fill_and_scale(
    image_chw_f64: np.ndarray,
    nodata_mask_hw: np.ndarray,
    *,
    sensor_id: str,
    gsd_m: float,
    max_fraction: float = 0.01,
    max_distance_m: float = 10.0,
    idw_power: float = 2.0,
    excluded_donors_hw: np.ndarray | None = None,
    cbers_divisor: float = 1023.0,
    clip_min: float = 0.0,
    clip_max: float = 1.0,
) -> FillAndScaleResult:
  """Executes P06: NoData fraction gate, deterministic IDW, fixed scaling, and [0, 1] clip."""
  n_mask = nodata_mask_hw.astype(bool, copy=False)
  within_limit, n_count, n_frac = check_nodata_limit(
      n_mask, max_fraction=max_fraction
  )

  if sensor_id == "cbers":
    band_names = CBERS_BAND_NAMES
    unit = "scaled_dn"
    norm_method = "fixed_dn_scale_clip"
  else:
    band_names = SENTINEL_BAND_NAMES
    unit = "boa_reflectance"
    norm_method = "asset_scale_offset_clip"

  if not within_limit:
    return FillAndScaleResult(
        image_chw_f32=np.empty((0, 0, 0), dtype=np.float32),
        nodata_mask_hw=n_mask,
        nodata_pixel_count=n_count,
        nodata_fraction=n_frac,
        idw=None,
        band_stats=[],
        radiometric_unit=unit,
        normalization_method=norm_method,
        accepted=False,
        rejection_reason="EXCESS_NODATA",
    )

  idw_res = idw_fill(
      image_chw_f64,
      n_mask,
      gsd_m=gsd_m,
      max_distance_m=max_distance_m,
      power=idw_power,
      excluded_donors_hw=excluded_donors_hw,
  )
  if not idw_res.accepted:
    return FillAndScaleResult(
        image_chw_f32=np.empty((0, 0, 0), dtype=np.float32),
        nodata_mask_hw=n_mask,
        nodata_pixel_count=n_count,
        nodata_fraction=n_frac,
        idw=idw_res,
        band_stats=[],
        radiometric_unit=unit,
        normalization_method=norm_method,
        accepted=False,
        rejection_reason=idw_res.rejection_reason or "NODATA_UNFILLABLE",
    )

  # Verify IDW left original K pixels bit-identical (§9.2).
  k_mask = ~n_mask
  if np.any(k_mask) and not np.array_equal(
      image_chw_f64[:, k_mask], idw_res.image_chw[:, k_mask]
  ):
    raise RuntimeError("IDW mutated original valid pixels outside N.")

  # Fixed scaling (§9.3): CBERS / 1023; Sentinel already in BOA reflectance.
  if sensor_id == "cbers":
    pre_clip = idw_res.image_chw / float(cbers_divisor)
  else:
    pre_clip = idw_res.image_chw

  if not np.all(np.isfinite(pre_clip)):
    return FillAndScaleResult(
        image_chw_f32=np.empty((0, 0, 0), dtype=np.float32),
        nodata_mask_hw=n_mask,
        nodata_pixel_count=n_count,
        nodata_fraction=n_frac,
        idw=idw_res,
        band_stats=[],
        radiometric_unit=unit,
        normalization_method=norm_method,
        accepted=False,
        rejection_reason="NONFINITE_OUTPUT",
    )

  post_clip_f64 = np.clip(pre_clip, clip_min, clip_max)
  out_f32 = post_clip_f64.astype(np.float32)

  filled_mask = n_mask if idw_res.inpaint_applied else np.zeros_like(n_mask)
  band_stats = [
      _compute_band_stats(
          band_names[b],
          pre_clip[b],
          out_f32[b].astype(np.float64),
          k_mask,
          filled_mask,
          clip_min,
          clip_max,
      )
      for b in range(out_f32.shape[0])
  ]

  return FillAndScaleResult(
      image_chw_f32=out_f32,
      nodata_mask_hw=n_mask,
      nodata_pixel_count=n_count,
      nodata_fraction=n_frac,
      idw=idw_res,
      band_stats=band_stats,
      radiometric_unit=unit,
      normalization_method=norm_method,
      accepted=True,
  )


def fuse_cbers_and_audit(
    ms_aligned_chw: np.ndarray,
    pan_aligned_hw: np.ndarray,
    common_valid_k: np.ndarray,
    *,
    ref_8m_chw: np.ndarray | None = None,
    ref_8m_valid_hw: np.ndarray | None = None,
    weights: tuple[float, ...] = (0.25, 0.25, 0.25, 0.25),
) -> tuple[np.ndarray, dict[str, Any]]:
  """Runs CBERS Gram-Schmidt Mode 1 in float64 and computes 8 m SAM/ERGAS (§7.3–§7.5)."""
  fused_hwc, gs_stats = gram_schmidt_float64(
      pan=pan_aligned_hw,
      ms=np.transpose(ms_aligned_chw, (1, 2, 0)),
      valid_mask=common_valid_k,
      weights=np.asarray(weights, dtype=np.float64),
  )
  fused_chw = np.transpose(fused_hwc, (2, 0, 1))  # float64 (4, H, W)

  if ref_8m_chw is not None and ref_8m_valid_hw is not None:
    spectral = compute_spectral_consistency(
        fused_chw=fused_chw,
        ref_8m_chw=ref_8m_chw,
        fused_valid_hw=common_valid_k,
        ref_valid_hw=ref_8m_valid_hw,
        scale_ratio=4,
    )
    gs_stats = {**gs_stats, **spectral}
  else:
    gs_stats = {
        **gs_stats,
        "gs_comparison_count": 0,
        "sam_mean_deg": None,
        "sam_median_deg": None,
        "ergas": None,
        "ergas_note": "8 m reference not provided.",
        "rmse_per_band": [None, None, None, None],
    }
  return fused_chw, gs_stats
