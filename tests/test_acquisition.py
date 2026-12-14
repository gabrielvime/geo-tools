"""Automated synthetic unit tests covering pilot specification §14."""

from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import rasterio
from rasterio.transform import Affine, from_bounds

from acquisition.export import (
    FLAG_CLOUD,
    FLAG_DEFECT,
    FLAG_SHADOW,
    FLAG_UNKNOWN,
    audit_pair_geometry,
    build_quality_masks,
    export_and_verify_attempt,
)
from acquisition.geometry import (
    align_categorical_band,
    align_continuous_band,
    build_target_grid,
    compute_conservative_support_mask,
    compute_source_valid_mask,
)
from acquisition.manifest_export import (
    export_dualstem_manifest,
    validate_dualstem_manifest,
)
from acquisition.pilot import (
    PILOT_QUOTAS,
    format_attempt_id,
    format_sample_id,
    plan_pilot,
    sort_manifest_by_order,
)
from acquisition.radiometry import (
    CBERS_BAND_NAMES,
    SENTINEL_BAND_NAMES,
    check_nodata_limit_1pct,
    decode_sentinel_band_float64,
    fill_and_scale,
    fuse_cbers_and_audit,
    resolve_sentinel_encoding,
    verify_cbers_10bit_coding,
)
from acquisition.stac_client import (
    _retry_delay_seconds,
    acquire_raw_window,
    compute_native_window_with_halo,
    fetch_stac_item_with_retry,
    inspect_cloud_metadata,
)
from raster.interpolate import closed_disk_offsets, idw_fill
from raster.pansharpening import gram_schmidt_float64


# 1. Grid (§14)
def test_target_grid_dimensions_affine_and_5_to_1_ratio() -> None:
  bounds = (5_000_000.0, 9_000_000.0, 5_003_840.0, 9_003_840.0)
  cg = build_target_grid("AOI_1", "cbers", bounds)
  sg = build_target_grid("AOI_1", "sentinel", bounds)

  assert (cg.width, cg.height, cg.gsd_m) == (1920, 1920, 2.0)
  assert (sg.width, sg.height, sg.gsd_m) == (384, 384, 10.0)
  assert cg.transform == Affine(2.0, 0.0, 5_000_000.0, 0.0, -2.0, 9_003_840.0)
  assert sg.transform == Affine(10.0, 0.0, 5_000_000.0, 0.0, -10.0, 9_003_840.0)
  assert cg.width == sg.width * 5 and cg.height == sg.height * 5


# 2. Window + halo (§14)
def test_native_window_with_halo_clamps_to_raster_bounds(tmp_path: Path) -> None:
  tif = tmp_path / "src.tif"
  bounds = (5_000_000.0, 9_000_000.0, 5_001_000.0, 9_001_000.0)
  tr = from_bounds(*bounds, 100, 100)  # 10 m pixels
  with rasterio.open(
      tif, "w", driver="GTiff", height=100, width=100, count=1, dtype="uint16",
      crs="EPSG:10857", transform=tr,
  ) as dst:
    dst.write(np.ones((1, 100, 100), dtype=np.uint16))

  with rasterio.open(tif) as src:
    # Interior AOI gets full 4-px halo on all sides.
    w_in = compute_native_window_with_halo(
        src, (5_000_200.0, 9_000_200.0, 5_000_600.0, 9_000_600.0), "EPSG:10857", halo_px=4
    )
    assert (w_in.col_off, w_in.row_off, w_in.width, w_in.height) == (16, 36, 48, 48)

    # Border-touching AOI clamps strictly to [0..100] without artificial replication.
    w_edge = compute_native_window_with_halo(
        src, (5_000_000.0, 9_000_600.0, 5_000_400.0, 9_001_000.0), "EPSG:10857", halo_px=4
    )
    assert w_edge.col_off == 0 and w_edge.row_off == 0
    assert w_edge.width == 44 and w_edge.height == 44


# 3. Conservative 4x4 bicubic warp support & categorical nearest (§14)
def test_conservative_support_excludes_invalid_4x4_footprint_and_nearest_for_scl() -> None:
  bounds = (5_000_000.0, 9_000_000.0, 5_000_320.0, 9_000_320.0)
  src_tr = Affine(20.0, 0.0, 5_000_000.0, 0.0, -20.0, 9_000_320.0)
  dst_grid = build_target_grid(
      "AOI_SUP", "sentinel", bounds, gsd_m=10.0, width=32, height=32
  )

  # Isolated invalid pixel in center of 16x16 source -> invalidates its 4x4 cubic footprint.
  src_valid = np.ones((16, 16), dtype=bool)
  src_valid[8, 8] = False
  src_data = np.full((16, 16), 0.25, dtype=np.float64)
  src_data[8, 8] = np.nan

  aligned = align_continuous_band(
      src_data, src_valid, src_tr, "EPSG:10857", dst_grid, conservative_support=True
  )
  # Center destination pixels whose 4x4 stencil hits (8,8) must be marked invalid & NaN.
  assert aligned.valid_mask[16, 16] is np.bool_(False)
  assert np.isnan(aligned.data[16, 16])
  # Well-interior pixels far from (8,8) and borders stay valid & exact.
  assert aligned.valid_mask[8, 8] is np.bool_(True)
  assert aligned.data[8, 8] == pytest.approx(0.25, abs=1e-6)

  # Categorical SCL preserves exact codes with nearest-neighbor only (no blended values).
  scl_src = np.full((16, 16), 4, dtype=np.uint8)
  scl_src[:8, :] = 9
  scl_aligned = align_categorical_band(
      scl_src, np.ones((16, 16), dtype=bool), src_tr, "EPSG:10857", dst_grid
  )
  assert set(np.unique(scl_aligned.data).tolist()) == {4, 9}


# 4 & 5. Exact integer 1% NoData limit & union (§14)
def test_exact_1pct_nodata_limit_cbers_and_sentinel() -> None:
  # CBERS: 1920*1920 = 3,686,400 -> 36,864 accepted, 36,865 rejected.
  c_mask = np.zeros((1920, 1920), dtype=bool)
  c_mask.ravel()[:36_864] = True
  ok, cnt, _ = check_nodata_limit_1pct(c_mask)
  assert ok is True and cnt == 36_864
  c_mask.ravel()[36_864] = True
  ok2, cnt2, _ = check_nodata_limit_1pct(c_mask)
  assert ok2 is False and cnt2 == 36_865

  # Sentinel: 384*384 = 147,456 -> 1,474 accepted, 1,475 rejected.
  s_mask = np.zeros((384, 384), dtype=bool)
  s_mask.ravel()[:1_474] = True
  assert check_nodata_limit_1pct(s_mask)[0] is True
  s_mask.ravel()[1_474] = True
  assert check_nodata_limit_1pct(s_mask)[0] is False


# 6 & 7. Deterministic IDW + failure modes (§14)
def test_idw_offsets_exact_weights_and_failure_modes() -> None:
  assert len(closed_disk_offsets(gsd_m=2.0, max_distance_m=10.0)) == 80
  assert len(closed_disk_offsets(gsd_m=10.0, max_distance_m=10.0)) == 4

  # Sentinel isolated center pixel filled from 4 orthogonal neighbors (diagonals excluded!).
  img = np.zeros((2, 5, 5), dtype=np.float64)
  img[0, 1, 2] = 10.0  # N
  img[0, 3, 2] = 20.0  # S
  img[0, 2, 1] = 30.0  # W
  img[0, 2, 3] = 40.0  # E
  img[0, 1, 1] = 9999.0  # Diagonal at 14.14 m -> MUST NOT be used!
  img[1] = img[0] * 2.0
  n_mask = np.zeros((5, 5), dtype=bool)
  n_mask[2, 2] = True
  img[:, 2, 2] = np.nan

  res = idw_fill(img, n_mask, gsd_m=10.0, max_distance_m=10.0, power=2.0)
  assert res.accepted is True
  assert res.donor_count_min == 4 and res.donor_count_max == 4
  assert res.image_chw[0, 2, 2] == pytest.approx(25.0)
  assert res.image_chw[1, 2, 2] == pytest.approx(50.0)
  # Original valid pixels untouched.
  assert res.image_chw[0, 1, 1] == 9999.0

  # Sentinel failure: all 4 orthogonal neighbors excluded as cloud -> only diagonals remain -> REJECT!
  excl = np.zeros((5, 5), dtype=bool)
  excl[1, 2] = excl[3, 2] = excl[2, 1] = excl[2, 3] = True
  res_fail = idw_fill(
      img, n_mask, gsd_m=10.0, max_distance_m=10.0, excluded_donors_hw=excl
  )
  assert res_fail.accepted is False
  assert res_fail.rejection_reason == "NODATA_UNFILLABLE"

  # Distance > 10 m on CBERS (2 m GSD, 13x13 hole -> center is 14 m from donor -> REJECT at 10 m, PASS at 20 m!).
  big_img = np.ones((4, 30, 30), dtype=np.float64)
  big_n = np.zeros((30, 30), dtype=bool)
  big_n[8:21, 8:21] = True
  big_img[:, big_n] = np.nan
  res_far = idw_fill(big_img, big_n, gsd_m=2.0, max_distance_m=10.0)
  assert res_far.accepted is False
  assert res_far.rejection_reason == "NODATA_UNFILLABLE"

  # Single 8 m pixel 4x4 bicubic footprint (16x16 at 2 m -> max_dist = 16.0 m) passes with CBERS 20.0 m limit!
  hole16_img = np.full((4, 40, 40), 250.0, dtype=np.float64)
  hole16_n = np.zeros((40, 40), dtype=bool)
  hole16_n[12:28, 12:28] = True
  hole16_img[:, hole16_n] = np.nan
  res_8m_ok = idw_fill(hole16_img, hole16_n, gsd_m=2.0, max_distance_m=20.0)
  assert res_8m_ok.accepted is True
  assert res_8m_ok.nodata_max_distance_m == pytest.approx(16.0)
  assert res_8m_ok.image_chw[0, 20, 20] == pytest.approx(250.0)


# 8. Masks & SCL (§14)
def test_quality_masks_invariants_and_scl_flags() -> None:
  n_mask = np.zeros((4, 4), dtype=bool)
  n_mask[0, 0] = True
  scl = np.full((4, 4), 4, dtype=np.uint8)  # Vegetation (valid)
  scl[0, 0] = 4  # Overlaps N=1 -> V must still be 0
  scl[0, 1] = 9  # Cloud high prob -> bit 0
  scl[0, 2] = 3  # Shadow -> bit 1
  scl[0, 3] = 1  # Saturated/defective -> bit 2
  scl[1, 0] = 0  # Missing SCL -> bit 3
  scl[1, 1] = 2  # Dark/topo shadow -> kept for visual review, NOT auto-masked!

  qm = build_quality_masks(n_mask, sensor_id="sentinel", scl_hw=scl)
  assert qm.nodata_u8[0, 0] == 1 and qm.validity_u8[0, 0] == 0
  assert qm.quality_flags_u8[0, 1] == FLAG_CLOUD and qm.validity_u8[0, 1] == 0
  assert qm.quality_flags_u8[0, 2] == FLAG_SHADOW and qm.validity_u8[0, 2] == 0
  assert qm.quality_flags_u8[0, 3] == FLAG_DEFECT and qm.validity_u8[0, 3] == 0
  assert qm.quality_flags_u8[1, 0] == FLAG_UNKNOWN and qm.validity_u8[1, 0] == 0
  assert qm.quality_flags_u8[1, 1] == 0 and qm.validity_u8[1, 1] == 1
  assert qm.valid_pixel_count == 11
  assert qm.atmospheric_review_status == "scl_provisional"

  # CBERS before manual atmospheric review: numeric_valid_fraction known, cloud/valid fractions None.
  qm_cbers = build_quality_masks(n_mask, sensor_id="cbers")
  assert qm_cbers.numeric_valid_fraction == pytest.approx(15.0 / 16.0)
  assert qm_cbers.aoi_cloud_fraction is None
  assert qm_cbers.aoi_shadow_fraction is None
  assert qm_cbers.cloud_shadow_fraction is None
  assert qm_cbers.valid_fraction is None
  assert qm_cbers.atmospheric_review_status == "pending"


# 9. Gram-Schmidt mathematical tests (§14)
def test_gram_schmidt_identity_linear_match_degenerate_and_spectral_consistency() -> None:
  rng = np.random.default_rng(7)
  ms = rng.uniform(80.0, 500.0, size=(32, 32, 4)).astype(np.float64)
  ps = np.mean(ms, axis=-1)

  # Case A: PAN == simulated PAN -> output equals MS identically!
  fused_id, stats_id = gram_schmidt_float64(ps, ms)
  np.testing.assert_allclose(fused_id, ms, atol=1e-9)
  assert stats_id["gs_inverse_max_abs_error"] <= 1e-8
  assert stats_id["gs_equivalence_max_abs_error"] <= 1e-8

  # Case B: Positive linear transform of PAN matches back to simulated PAN -> equals MS!
  fused_lin, _ = gram_schmidt_float64(2.5 * ps + 100.0, ms)
  np.testing.assert_allclose(fused_lin, ms, atol=1e-8)

  # Case C: Constant PAN -> rejects with GS_DEGENERATE_PAN.
  with pytest.raises(ValueError, match="GS_DEGENERATE_PAN"):
    gram_schmidt_float64(np.full((32, 32), 200.0), ms)

  # Case D: Spectral consistency SAM/ERGAS on identical degraded image == 0.
  ms_chw = np.transpose(ms, (2, 0, 1))
  ref_8m = ms_chw.reshape(4, 8, 4, 8, 4).mean(axis=(2, 4))
  _, gs_full = fuse_cbers_and_audit(
      ms_chw, ps, np.ones((32, 32), dtype=bool),
      ref_8m_chw=ref_8m, ref_8m_valid_hw=np.ones((8, 8), dtype=bool),
  )
  assert gs_full["gs_comparison_count"] == 64
  assert gs_full["sam_mean_deg"] == pytest.approx(0.0, abs=1e-5)
  assert gs_full["ergas"] == pytest.approx(0.0, abs=1e-5)


# 10, 11 & 12. CBERS/Sentinel radiometry & clipping (§14)
def test_radiometry_cbers_sentinel_and_clipping_counts() -> None:
  # CBERS 10-bit verification & scaling (0, 512, 1023 -> 0, 512/1023, 1).
  raw_ok = {"red": np.array([[0, 512, 1023]], dtype=np.uint16)}
  vm = {"red": np.ones((1, 3), dtype=bool)}
  dn_res = verify_cbers_10bit_coding(raw_ok, vm, expected_dn_max=1023)
  assert dn_res["confirmed"] is True
  assert dn_res["global_min"] == 0.0 and dn_res["global_max"] == 1023.0

  raw_bad = {"red": np.array([[0, 2000]], dtype=np.uint16)}
  with pytest.raises(ValueError, match="RADIOMETRY_UNRESOLVED"):
    verify_cbers_10bit_coding(raw_bad, {"red": np.ones((1, 2), dtype=bool)})

  # Sentinel decoding: DN=3000, scale=0.0001, offsets 0 and -0.1 -> 0.3 and 0.2.
  enc0 = resolve_sentinel_encoding(stac_scale=0.0001, stac_offset=0.0, tiff_scale=None, tiff_offset=None)
  enc1 = resolve_sentinel_encoding(stac_scale=0.0001, stac_offset=-0.1, tiff_scale=None, tiff_offset=None)
  dn = np.array([[0, 3000]], dtype=np.uint16)
  sv = compute_source_valid_mask(dn, None, 0, zero_is_nodata=True)
  r0, _, _ = decode_sentinel_band_float64(dn, sv, enc0)
  r1, _, _ = decode_sentinel_band_float64(dn, sv, enc1)
  assert np.isnan(r0[0, 0]) and r0[0, 1] == pytest.approx(0.3)
  assert np.isnan(r1[0, 0]) and r1[0, 1] == pytest.approx(0.2)

  # Conflict between STAC and TIFF tags must block.
  with pytest.raises(ValueError, match="RADIOMETRY_UNRESOLVED"):
    resolve_sentinel_encoding(stac_scale=0.0001, stac_offset=-0.1, tiff_scale=0.0001, tiff_offset=0.0)

  # Clipping [-0.1, 0, 0.5, 1, 1.1] -> [0, 0, 0.5, 1, 1] with exact counts on K.
  arr = np.tile(np.array([[-0.1, 0.0, 0.5, 1.0, 1.1]], dtype=np.float64), (6, 1, 1))
  fs = fill_and_scale(arr, np.zeros((1, 5), dtype=bool), sensor_id="sentinel", gsd_m=10.0)
  assert fs.accepted is True
  np.testing.assert_allclose(fs.image_chw_f32[0, 0], [0.0, 0.0, 0.5, 1.0, 1.0])
  assert fs.band_stats[0].clipped_below_zero_count == 1
  assert fs.band_stats[0].clipped_above_one_count == 1


# 13 & 14. Pairs & atomic GeoTIFF persistence (§14)
def test_atomic_export_reopen_and_pair_delta_boundary(tmp_path: Path) -> None:
  bounds = (5_000_000.0, 9_000_000.0, 5_000_320.0, 9_000_320.0)
  cg = build_target_grid("AOI_P", "cbers", bounds, gsd_m=2.0, width=160, height=160)
  sg = build_target_grid("AOI_P", "sentinel", bounds, gsd_m=10.0, width=32, height=32)

  c_exp = export_and_verify_attempt(
      image_chw_f32=np.full((4, 160, 160), 0.3, dtype=np.float32),
      masks=build_quality_masks(np.zeros((160, 160), dtype=bool), sensor_id="cbers"),
      grid=cg,
      band_names=CBERS_BAND_NAMES,
      radiometric_unit="scaled_dn",
      processed_dir=tmp_path / "CBERS_AOI_P_A0001",
      quality_dir=tmp_path / "q_c",
  )
  s_exp = export_and_verify_attempt(
      image_chw_f32=np.full((6, 32, 32), 0.2, dtype=np.float32),
      masks=build_quality_masks(np.zeros((32, 32), dtype=bool), sensor_id="sentinel"),
      grid=sg,
      band_names=SENTINEL_BAND_NAMES,
      radiometric_unit="boa_reflectance",
      processed_dir=tmp_path / "SENTINEL_AOI_P_A0001",
      quality_dir=tmp_path / "q_s",
  )
  assert c_exp.grid_pass and c_exp.finite_pass and c_exp.range_pass and c_exp.mask_pass
  assert c_exp.image_path.name == "CBERS_AOI_P_A0001.tif"
  assert s_exp.image_path.name == "SENTINEL_AOI_P_A0001.tif"
  assert not (tmp_path / "CBERS_AOI_P_A0001" / "image.tif").exists()

  # Exactly 7 days (604,800 s) accepted; 7 days + 1 s rejected.
  p_ok = audit_pair_geometry(
      pair_id="P1", aoi_id="AOI_P", group_id="G1", class_candidate="positive",
      cbers_sample_id="CBERS_AOI_P", sentinel_sample_id="SENTINEL_AOI_P",
      cbers_attempt_id="CBERS_AOI_P_A0001", sentinel_attempt_id="SENTINEL_AOI_P_A0001",
      cbers_datetime="2023-08-01T00:00:00Z", sentinel_datetime="2023-08-08T00:00:00Z",
      cbers_validity_path=c_exp.validity_mask_path,
      sentinel_validity_path=s_exp.validity_mask_path,
  )
  assert p_ok["pair_status"] == "pending" and p_ok["common_valid_fraction"] == pytest.approx(1.0)

  p_bad = audit_pair_geometry(
      pair_id="P1", aoi_id="AOI_P", group_id="G1", class_candidate="positive",
      cbers_sample_id="CBERS_AOI_P", sentinel_sample_id="SENTINEL_AOI_P",
      cbers_attempt_id="CBERS_AOI_P_A0001", sentinel_attempt_id="SENTINEL_AOI_P_A0001",
      cbers_datetime="2023-08-01T00:00:00Z", sentinel_datetime="2023-08-08T00:00:01Z",
      cbers_validity_path=c_exp.validity_mask_path,
      sentinel_validity_path=s_exp.validity_mask_path,
  )
  assert p_bad["pair_status"] == "rejected" and "PAIR_DELTA_EXCEEDED" in p_bad["review_note"]


# 15. Reproducible pilot selection & cloud audit (§3, §4, §5.2)
def test_plan_pilot_reproducible_26_aois_32_images_and_cloud_audit() -> None:
  assert format_sample_id("cbers", "AOI_1") == "CBERS_AOI_1"
  assert format_attempt_id("SENTINEL_AOI_1", 1) == "SENTINEL_AOI_1_A0001"

  assert inspect_cloud_metadata({}).cloud_metadata_status == "missing"
  assert inspect_cloud_metadata({"eo:cloud_cover": None}).scene_cloud_cover_pct is None
  assert inspect_cloud_metadata({"eo:cloud_cover": 12.5}).scene_cloud_cover_pct == pytest.approx(12.5)

  rows = []
  avail = []
  idx = 0

  def add(sensor: str, cls: str, split: str, src_type: str, dt: str, pair: str | None = None, c_cnt: int = 2, delta: float | None = None):
    nonlocal idx
    idx += 1
    aoi = f"AOI_R000001_C{idx:06d}" if pair is None else f"AOI_PAIR_{pair}"
    rows.append({
        "aoi_id": aoi, "sensor_id": sensor, "split": split,
        "group_id": f"GRP_{idx}", "class_candidate": cls, "source_type": src_type,
        "pair_id": pair,
        "collection_id": "CB4A-WPM-L4-DN-1" if sensor == "cbers" else "sentinel-2-c1-l2a",
        "stac_item_id": f"ITEM_{sensor}_{idx}", "acquisition_datetime": dt,
        "download_status": "planned",
    })
    avail.append({
        "aoi_id": aoi, "cbers_scene_count": c_cnt, "sentinel_scene_count": 4,
        "best_pair_delta_days": delta,
    })

  for k in range(20):
    st = "both" if k % 2 == 0 else "process"
    dt = "2023-07-15T14:00:00Z" if k % 2 == 0 else "2023-08-15T14:00:00Z"
    add("cbers", "positive", "train", st, dt, c_cnt=1 if k < 5 else 3)
    add("sentinel", "positive", "train", st, dt)
  for k in range(6):
    add("cbers", "negative", "train", "manual_negative_point", "2023-07-20T14:00:00Z")
    add("sentinel", "negative", "train", "manual_negative_point", "2023-08-20T14:00:00Z")
  for p in range(8):
    pid = f"PAIR_POS_{p:02d}"
    d = 5.0 if p < 4 else 1.5
    add("cbers", "positive", "test", "both" if p % 2 == 0 else "process", "2023-07-10T14:00:00Z", pair=pid, delta=d)
    add("sentinel", "positive", "test", "both" if p % 2 == 0 else "process", "2023-07-12T14:00:00Z", pair=pid, delta=d)
  for p in range(4):
    pid = f"PAIR_NEG_{p:02d}"
    add("cbers", "negative", "test", "manual_negative_point", "2023-09-01T14:00:00Z", pair=pid, delta=2.0)
    add("sentinel", "negative", "test", "manual_negative_point", "2023-09-03T14:00:00Z", pair=pid, delta=2.0)

  df = pd.DataFrame(rows)
  adf = pd.DataFrame(avail).drop_duplicates("aoi_id")
  r1 = plan_pilot(df, adf, seed=42)
  r2 = plan_pilot(df, adf, seed=42)

  assert len(r1.pilot_manifest_df) == 32
  assert r1.pilot_manifest_df["aoi_id"].nunique() == 26
  assert r1.pilot_manifest_df.drop_duplicates("aoi_id")["pilot_stratum"].value_counts().to_dict() == PILOT_QUOTAS
  pd.testing.assert_frame_equal(r1.pilot_manifest_df, r2.pilot_manifest_df)


# 16. Dual-stem manifest exporter contract
def test_export_dualstem_manifest_matches_model_contract(tmp_path: Path) -> None:
  df = pd.DataFrame([
      {"aoi_id": "AOI_1", "sensor_id": "cbers", "split": "train", "group_id": "G1", "pair_id": None, "download_status": "acquired"},
      {"aoi_id": "AOI_2", "sensor_id": "sentinel", "split": "val", "group_id": "G2", "pair_id": None, "download_status": "acquired"},
      {"aoi_id": "AOI_3", "sensor_id": "cbers", "split": "test", "group_id": "G3", "pair_id": None, "download_status": "acquired"},
      {"aoi_id": "AOI_4", "sensor_id": "cbers", "split": "test", "group_id": "G4", "pair_id": "P1", "download_status": "acquired"},
      {"aoi_id": "AOI_4", "sensor_id": "sentinel", "split": "test", "group_id": "G4", "pair_id": "P1", "download_status": "acquired"},
  ])
  csv_path, rows = export_dualstem_manifest(df, tmp_path, check_files=False)
  assert len(rows) == 5 and validate_dualstem_manifest(rows) == []
  with csv_path.open("r", encoding="utf-8") as handle:
    loaded = {r["id"]: r for r in csv.DictReader(handle)}
  assert loaded["AOI_3_cbers"]["split"] == "test_exclusive"
  assert loaded["AOI_4_s2"]["split"] == "test_paired"


# 17. Configurable download / processing order
def test_sort_manifest_by_order_presets_and_custom_rules() -> None:
  df = pd.DataFrame([
      {"aoi_id": "A1", "sensor_id": "cbers", "split": "test"},
      {"aoi_id": "A2", "sensor_id": "cbers", "split": "train"},
      {"aoi_id": "A3", "sensor_id": "sentinel", "split": "test"},
      {"aoi_id": "A4", "sensor_id": "sentinel", "split": "train"},
      {"aoi_id": "A5", "sensor_id": "sentinel", "split": "val"},
  ])
  ordered = sort_manifest_by_order(df, "sentinel-train-first")
  assert list(zip(ordered["sensor_id"], ordered["split"])) == [
      ("sentinel", "train"),
      ("cbers", "train"),
      ("sentinel", "test"),
      ("sentinel", "val"),
      ("cbers", "test"),
  ]

  custom = sort_manifest_by_order(df, "cbers:test,sentinel:val,sentinel:*,cbers:*")
  assert list(zip(custom["sensor_id"], custom["split"]))[:2] == [
      ("cbers", "test"),
      ("sentinel", "val"),
  ]


# 18. Connection error retry (60 s default wait) & raw cutout reuse on resume
def test_connection_retry_waits_60s_and_reuses_existing_raw(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
  import acquisition.stac_client as sc

  assert _retry_delay_seconds(0, ConnectionError("reset")) == pytest.approx(60.0)

  # Transient connection error on STAC fetch sleeps 60 s and succeeds on retry.
  sleeps: list[float] = []
  monkeypatch.setattr(sc.time, "sleep", lambda s: sleeps.append(float(s)))

  attempts = {"n": 0}

  class _FakeItem:
    def to_dict(self) -> dict:
      return {"id": "ITEM_1", "properties": {"eo:cloud_cover": 5.0}, "assets": {}}

  class _FakeSearch:
    def items(self):
      return [_FakeItem()]

  class _FakeClient:
    def search(self, **_kwargs):
      return _FakeSearch()

  def _flaky_open(_url: str, timeout: int = 120):
    del timeout
    attempts["n"] += 1
    if attempts["n"] == 1:
      raise ConnectionError("network unreachable")
    return _FakeClient()

  monkeypatch.setattr(sc.Client, "open", staticmethod(_flaky_open))
  item, retries = fetch_stac_item_with_retry(
      "https://example.invalid/stac", "col", "ITEM_1", max_attempts=3, retry_wait_s=60.0
  )
  assert item["id"] == "ITEM_1"
  assert retries == 1
  assert sleeps == [60.0]

  # Raw cutout written once is reused when reuse_existing=True without touching href.
  bounds = (5_000_000.0, 9_000_000.0, 5_003_840.0, 9_003_840.0)
  src_tif = tmp_path / "src_band.tif"
  tr = from_bounds(*bounds, 384, 384)
  with rasterio.open(
      src_tif, "w", driver="GTiff", height=384, width=384, count=1, dtype="uint16",
      crs="EPSG:10857", transform=tr, nodata=0,
  ) as dst:
    dst.write(np.full((1, 384, 384), 2500, dtype=np.uint16))

  out_raw = tmp_path / "run" / "raw" / "red.tif"
  rec1 = acquire_raw_window(
      href=str(src_tif),
      asset_key="red",
      band_code="RED",
      stac_asset_meta={"raster:bands": [{"scale": 0.0001, "offset": -0.1}]},
      aoi_bounds_metric=bounds,
      aoi_crs="EPSG:10857",
      output_path=out_raw,
      run_root=tmp_path / "run",
      retry_wait_s=0.0,
      reuse_existing=False,
  )
  assert rec1.read_mode == "partial_cog_window"

  rec2 = acquire_raw_window(
      href=str(tmp_path / "nonexistent_remote.tif"),
      asset_key="red",
      band_code="RED",
      stac_asset_meta={"raster:bands": [{"scale": 0.0001, "offset": -0.1}]},
      aoi_bounds_metric=bounds,
      aoi_crs="EPSG:10857",
      output_path=out_raw,
      run_root=tmp_path / "run",
      retry_wait_s=0.0,
      reuse_existing=True,
  )
  assert rec2.read_mode == "resumed_local_raw"
  assert rec2.sha256 == rec1.sha256


# 19. Parallel workers + crash-safe resume + parent-folder GeoTIFF naming
def test_pipeline_parallel_workers_and_resume_preserves_completed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
  import geopandas as gpd
  from shapely.geometry import box
  import yaml

  import acquisition.pipeline as pipe
  from acquisition.config import load_pilot_config

  inv_dir = tmp_path / "inventory"
  sampling_dir = inv_dir / "metadata" / "sampling"
  sampling_dir.mkdir(parents=True)

  # Create minimal synthetic Sentinel-2 source bands on EPSG:10857 (2 AOIs).
  bounds_map = {
      "AOI_R000001_C000001": (5_000_000.0, 9_000_000.0, 5_003_840.0, 9_003_840.0),
      "AOI_R000001_C000002": (5_003_840.0, 9_000_000.0, 5_007_680.0, 9_003_840.0),
  }
  src_dir = tmp_path / "stac_assets"
  src_dir.mkdir()
  asset_paths: dict[str, dict[str, Path]] = {}
  for aoi_id, b in bounds_map.items():
    asset_paths[aoi_id] = {}
    tr = from_bounds(b[0] - 80.0, b[1] - 80.0, b[2] + 80.0, b[3] + 80.0, 400, 400)
    for bkey in ("red", "green", "blue", "nir", "swir16", "swir22", "scl"):
      p = src_dir / f"{aoi_id}_{bkey}.tif"
      dtype = "uint8" if bkey == "scl" else "uint16"
      val = 4 if bkey == "scl" else 3000
      nodata = None if bkey == "scl" else 0
      with rasterio.open(
          p, "w", driver="GTiff", height=400, width=400, count=1, dtype=dtype,
          crs="EPSG:10857", transform=tr, nodata=nodata,
      ) as dst:
        dst.write(np.full((1, 400, 400), val, dtype=dtype))
      asset_paths[aoi_id][bkey] = p

  gdf = gpd.GeoDataFrame(
      [
          {"aoi_id": aid, "block_id": "BLK_1", "geometry": box(*b)}
          for aid, b in bounds_map.items()
      ],
      crs="EPSG:10857",
  )
  gdf.to_file(sampling_dir / "sampling_plan.gpkg", driver="GPKG")

  manifest_df = pd.DataFrame([
      {
          "aoi_id": "AOI_R000001_C000001",
          "sensor_id": "sentinel",
          "split": "train",
          "group_id": "G1",
          "class_candidate": "positive",
          "source_type": "both",
          "pair_id": None,
          "collection_id": "sentinel-2-c1-l2a",
          "stac_item_id": "S2_ITEM_1",
          "acquisition_datetime": "2023-08-01T14:00:00Z",
          "download_status": "planned",
      },
      {
          "aoi_id": "AOI_R000001_C000002",
          "sensor_id": "sentinel",
          "split": "train",
          "group_id": "G2",
          "class_candidate": "negative",
          "source_type": "manual_negative_point",
          "pair_id": None,
          "collection_id": "sentinel-2-c1-l2a",
          "stac_item_id": "S2_ITEM_2",
          "acquisition_datetime": "2023-08-02T14:00:00Z",
          "download_status": "planned",
      },
  ])
  manifest_df.to_parquet(sampling_dir / "acquisition_manifest.parquet", index=False)

  cfg_path = inv_dir / "config.yaml"
  cfg_path.write_text(
      yaml.safe_dump({
          "grid": {"crs": "EPSG:10857", "aoi_size_m": 3840.0},
          "pilot": {"http_retry_wait_s": 0, "max_http_attempts": 2},
      }),
      encoding="utf-8",
  )
  cfg = load_pilot_config(cfg_path)

  # Bypass 26-AOI quota planner so our 2-row synthetic manifest runs directly.
  from acquisition.pilot import PilotSelectionResult

  def _fake_plan(df: pd.DataFrame, _avail, seed: int = 42):
    del _avail, seed
    out = df.copy()
    out["sample_id"] = [format_sample_id(r["sensor_id"], r["aoi_id"]) for r in out.to_dict("records")]
    out["pilot_stratum"] = "train_sentinel_positive"
    return PilotSelectionResult(
        pilot_manifest_df=out,
        selection_metadata={"planned_aois": len(out), "distinct_stac_items": len(out), "case_coverage": []},
    )

  monkeypatch.setattr(pipe, "plan_pilot", _fake_plan)

  # Fail S2_ITEM_2 on first run, succeed on resumed run; count STAC calls per item.
  fail_item2 = {"fail": True}
  stac_calls: dict[str, int] = {"S2_ITEM_1": 0, "S2_ITEM_2": 0}
  item_to_aoi = {"S2_ITEM_1": "AOI_R000001_C000001", "S2_ITEM_2": "AOI_R000001_C000002"}

  def _fake_resolve(
      *, provider, stac_url, collection, item_id, stac_root, max_attempts=3, timeout_s=120, retry_wait_s=60.0
  ):
    del provider, stac_url, collection, max_attempts, timeout_s, retry_wait_s
    stac_calls[item_id] += 1
    if item_id == "S2_ITEM_2" and fail_item2["fail"]:
      raise RuntimeError("DOWNLOAD_FAILED: simulated connection drop")
    aid = item_to_aoi[item_id]
    assets = {
        k: {
            "href": str(p),
            "raster:bands": [] if k == "scl" else [{"scale": 0.0001, "offset": -0.1}],
        }
        for k, p in asset_paths[aid].items()
    }
    stac_path = stac_root / "s2" / f"{item_id}.json"
    stac_path.parent.mkdir(parents=True, exist_ok=True)
    stac_path.write_text("{}", encoding="utf-8")
    return (
        {"item": {"id": item_id, "properties": {"eo:cloud_cover": 2.0}, "assets": assets}},
        stac_path,
        "0" * 64,
        0,
    )

  monkeypatch.setattr(pipe, "resolve_and_archive_stac_item", _fake_resolve)

  runs_base = tmp_path / "runs"
  summary1 = pipe.run_pilot_pipeline(
      cfg, output_base_dir=runs_base, run_id="TEST_RUN_01", workers=2, resume=False
  )
  assert summary1.review_pending == 1
  assert summary1.failed == 1
  expected_tif1 = (
      summary1.run_dir
      / "processed" / "sentinel" / "SENTINEL_AOI_R000001_C000001"
      / "SENTINEL_AOI_R000001_C000001_A0001"
      / "SENTINEL_AOI_R000001_C000001_A0001.tif"
  )
  assert expected_tif1.is_file()
  assert not (expected_tif1.parent / "image.tif").exists()
  assert stac_calls == {"S2_ITEM_1": 1, "S2_ITEM_2": 1}

  # Resume without specifying run_id -> auto-picks latest run TEST_RUN_01, skips ITEM_1, retries ITEM_2.
  fail_item2["fail"] = False
  summary2 = pipe.run_pilot_pipeline(
      cfg, output_base_dir=runs_base, run_id=None, workers=2, resume=True
  )
  assert summary2.run_id == "TEST_RUN_01"
  assert summary2.review_pending == 2
  assert summary2.failed == 0
  # S2_ITEM_1 was NOT re-resolved (preserved from checkpoint); S2_ITEM_2 was retried once.
  assert stac_calls == {"S2_ITEM_1": 1, "S2_ITEM_2": 2}
  expected_tif2 = (
      summary2.run_dir
      / "processed" / "sentinel" / "SENTINEL_AOI_R000001_C000002"
      / "SENTINEL_AOI_R000001_C000002_A0001"
      / "SENTINEL_AOI_R000001_C000002_A0001.tif"
  )
  assert expected_tif2.is_file()
  # Verify review_workspace (self-contained per-AOI folders) and per-stage timing columns.
  ws = summary2.run_dir / "review_workspace"
  assert (ws / "review_app.html").is_file()
  assert (ws / "serve_review.py").is_file()
  pos_dir = ws / "qgis_aois" / "sentinel" / "positive" / "SENTINEL_AOI_R000001_C000001"
  neg_dir = ws / "qgis_aois" / "sentinel" / "negative" / "SENTINEL_AOI_R000001_C000002"
  assert (pos_dir / "SENTINEL_AOI_R000001_C000001_A0001.tif").is_file()
  assert (pos_dir / "cloud_mask.gpkg").is_file()
  assert (pos_dir / "mining_mask.gpkg").is_file()
  assert (pos_dir / "mining_mask.tif").is_file()
  assert (neg_dir / "SENTINEL_AOI_R000001_C000002_A0001.tif").is_file()
  assert (neg_dir / "cloud_mask.gpkg").is_file()
  assert (neg_dir / "mining_mask.tif").is_file()
  assert not (neg_dir / "mining_mask.gpkg").exists()
  samples_out = pd.read_parquet(summary2.run_dir / "metadata" / "samples.parquet")
  assert "t_p03_download_s" in samples_out.columns
  assert samples_out["t_p07_export_s"].notna().all()


# 20. RGB preview triage metrics
def test_rgb_preview_screening_flags_nodata_and_clouds() -> None:
  from acquisition.screening import compute_rgb_visibility_metrics

  clean = np.full((3, 64, 64), 0.15, dtype=np.float32)
  valid = np.ones((64, 64), dtype=bool)
  m_clean = compute_rgb_visibility_metrics(clean, valid, sensor_id="cbers")
  assert m_clean["recommended"] is True
  assert m_clean["visibility_score"] > 0.9

  # >1% NoData must fail recommendation.
  valid_nd = valid.copy()
  valid_nd[:10, :] = False
  m_nd = compute_rgb_visibility_metrics(clean, valid_nd, sensor_id="cbers")
  assert m_nd["recommended"] is False

  # Heavily clouded CBERS scene (bright across RGB) must fail recommendation.
  cloudy = clean.copy()
  cloudy[:, :40, :] = 0.85
  m_cloud = compute_rgb_visibility_metrics(cloudy, valid, sensor_id="cbers")
  assert m_cloud["recommended"] is False
  assert m_cloud["preview_bright_fraction"] > 0.5


# 21. Manual QGIS cloud/shadow mask ingestion + automatic validity_mask recalculation
def test_qgis_manual_mask_updates_validity_and_metadata(tmp_path: Path) -> None:
  import geopandas as gpd
  from shapely.geometry import box

  from acquisition.export import load_manual_cloud_shadow_mask, save_gs_before_after_png
  from acquisition.review_workspace import apply_human_review_and_masks, build_review_workspace

  bounds = (5_000_000.0, 9_000_000.0, 5_003_840.0, 9_003_840.0)
  grid = build_target_grid("AOI_M", "sentinel", bounds, gsd_m=10.0, width=384, height=384)

  run_dir = tmp_path / "RUN_MASK"
  sid = "SENTINEL_AOI_M"
  aid = "SENTINEL_AOI_M_A0001"
  exp = export_and_verify_attempt(
      image_chw_f32=np.full((6, 384, 384), 0.2, dtype=np.float32),
      masks=build_quality_masks(np.zeros((384, 384), dtype=bool), sensor_id="sentinel"),
      grid=grid,
      band_names=SENTINEL_BAND_NAMES,
      radiometric_unit="boa_reflectance",
      processed_dir=run_dir / "processed" / "sentinel" / sid / aid,
      quality_dir=run_dir / "quality" / "sentinel" / sid / aid,
  )
  assert exp.cloud_shadow_mask_path.is_file()

  # Populate minimal run metadata and build review_workspace.
  meta_dir = run_dir / "metadata"
  meta_dir.mkdir(parents=True, exist_ok=True)
  sample_row = {
      "sample_id": sid, "attempt_id": aid, "aoi_id": "AOI_M", "sensor_id": "sentinel",
      "split": "train", "group_id": "G1", "source_type": "both", "class_candidate": "positive",
      "pair_id": None, "is_initial_plan": True, "is_effective_attempt": True,
      "stac_item_id": "S2_1", "acquisition_datetime": "2023-08-01T14:00:00Z",
      "attempt_status": "review_pending", "grid_pass": True, "finite_pass": True,
      "range_pass": True, "mask_pass": True, "valid_fraction": 1.0,
      "nodata_fraction": 0.0, "nodata_max_distance_m": 0.0,
  }
  pd.DataFrame([sample_row]).to_parquet(meta_dir / "samples.parquet", index=False)
  pd.DataFrame([sample_row]).to_parquet(meta_dir / "attempts.parquet", index=False)
  (run_dir / "pilot_selection.json").write_text('{"case_coverage": []}', encoding="utf-8")

  ws_dir = build_review_workspace(
      run_dir=run_dir,
      sample_rows=[sample_row],
      pair_rows=[],
      aoi_bounds_map={"AOI_M": bounds},
  )
  # Draw a cloud polygon covering the west half (50%) in the AOI folder GeoPackage.
  aoi_folder = ws_dir / "qgis_aois" / "sentinel" / "positive" / sid
  assert (aoi_folder / f"{aid}.tif").is_file()
  gpkg = aoi_folder / "cloud_mask.gpkg"
  poly = box(bounds[0], bounds[1], bounds[0] + 1920.0, bounds[3])
  gdf = gpd.GeoDataFrame(
      [{"mask_class": "cloud", "note": "manual qgis test", "geometry": poly}],
      crs="EPSG:10857",
  )
  gdf.to_file(gpkg, layer="cloud_shadow_polygons", driver="GPKG")

  cloud_hw, shadow_hw, src_type, sha = load_manual_cloud_shadow_mask(gpkg, grid)
  assert src_type == "qgis_vector" and sha is not None
  assert np.mean(cloud_hw) == pytest.approx(0.5, abs=0.01)
  assert not np.any(shadow_hw)

  # Draw a mining polygon covering the east quarter (25%) in the AOI folder mining_mask.gpkg.
  mining_gpkg = aoi_folder / "mining_mask.gpkg"
  assert mining_gpkg.is_file()
  assert (aoi_folder / "mining_mask.tif").is_file()
  mining_poly = box(bounds[0] + 2880.0, bounds[1], bounds[2], bounds[3])
  gpd.GeoDataFrame(
      [{"class_id": 1, "note": "garimpo test", "geometry": mining_poly}],
      crs="EPSG:10857",
  ).to_file(mining_gpkg, layer="mining_polygons", driver="GPKG")

  # Apply review + QGIS masks (cloud + mining) and confirm validity_mask & metadata updated.
  res = apply_human_review_and_masks(run_dir)
  assert res["masks_applied"] == 1
  assert res["mining_masks_applied"] == 1
  updated = pd.read_parquet(meta_dir / "samples.parquet").iloc[0]
  assert updated["atmospheric_review_status"] == "reviewed"
  assert updated["manual_cloud_shadow_mask_source"] == "qgis_vector"
  assert updated["manual_cloud_shadow_mask_sha256"] == sha
  assert float(updated["cloud_shadow_fraction"]) == pytest.approx(0.5, abs=0.01)
  assert float(updated["valid_fraction"]) == pytest.approx(0.5, abs=0.01)
  assert updated["mining_mask_source"] == "qgis_vector"
  assert float(updated["mining_fraction"]) == pytest.approx(0.25, abs=0.01)
  assert (run_dir / updated["mining_mask_path"]).is_file()
  with rasterio.open(exp.validity_mask_path) as sv:
    assert float(np.mean(sv.read(1) == 1)) == pytest.approx(0.5, abs=0.01)

  # Verify GS before/after comparison PNG helper runs cleanly.
  gs_png = save_gs_before_after_png(
      sample_id="CBERS_TEST",
      ms_before_chw_unit=np.full((4, 128, 128), 0.25, dtype=np.float32),
      fused_after_chw_unit=np.full((4, 128, 128), 0.26, dtype=np.float32),
      pan_hw_unit=np.linspace(0.1, 0.8, 128 * 128, dtype=np.float32).reshape(128, 128),
      valid_hw=np.ones((128, 128), dtype=bool),
      gs_stats={"sam_mean_deg": 1.1, "ergas": 1.5, "gs_inverse_max_abs_error": 1e-13},
      output_png=tmp_path / "gs_cmp.png",
      zoom_px=64,
  )
  assert gs_png.is_file() and gs_png.stat().st_size > 500


# 22. Pair residual coregistration shift measurement & shift-adjusted common validity
def test_measure_pair_coregistration_detects_known_shift(tmp_path: Path) -> None:
  from acquisition.export import measure_pair_coregistration

  bounds = (5_000_000.0, 9_000_000.0, 5_003_840.0, 9_003_840.0)
  cg = build_target_grid("AOI_SHIFT", "cbers", bounds, gsd_m=2.0, width=1920, height=1920)
  sg = build_target_grid("AOI_SHIFT", "sentinel", bounds, gsd_m=10.0, width=384, height=384)

  # Create structured textured scene on 10 m grid (checker/sinusoid + random features).
  rng = np.random.default_rng(123)
  yy, xx = np.mgrid[0:384, 0:384]
  base_10m = (
      0.35
      + 0.15 * np.sin(xx / 9.0) * np.cos(yy / 11.0)
      + 0.10 * rng.uniform(-1.0, 1.0, size=(384, 384))
  ).clip(0.05, 0.95).astype(np.float32)

  s_img = np.repeat(base_10m[np.newaxis, :, :], 6, axis=0)
  # Shift CBERS by (+20 m in X, -10 m in Y) => (+2 px col, -1 px row) on 10 m grid.
  shifted_10m = np.roll(np.roll(base_10m, shift=-1, axis=0), shift=2, axis=1)
  c_2m = np.repeat(np.repeat(shifted_10m, 5, axis=0), 5, axis=1)
  c_img = np.repeat(c_2m[np.newaxis, :, :], 4, axis=0)

  c_exp = export_and_verify_attempt(
      image_chw_f32=c_img,
      masks=build_quality_masks(np.zeros((1920, 1920), dtype=bool), sensor_id="cbers"),
      grid=cg,
      band_names=CBERS_BAND_NAMES,
      radiometric_unit="scaled_dn",
      processed_dir=tmp_path / "CBERS_SHIFT_A0001",
      quality_dir=tmp_path / "q_c_shift",
  )
  s_exp = export_and_verify_attempt(
      image_chw_f32=s_img,
      masks=build_quality_masks(np.zeros((384, 384), dtype=bool), sensor_id="sentinel"),
      grid=sg,
      band_names=SENTINEL_BAND_NAMES,
      radiometric_unit="boa_reflectance",
      processed_dir=tmp_path / "SENTINEL_SHIFT_A0001",
      quality_dir=tmp_path / "q_s_shift",
  )

  coreg = measure_pair_coregistration(
      cbers_image_path=c_exp.image_path,
      sentinel_image_path=s_exp.image_path,
      cbers_validity_path=c_exp.validity_mask_path,
      sentinel_validity_path=s_exp.validity_mask_path,
  )
  assert coreg["tie_points_count"] >= 8
  assert abs(abs(coreg["shift_dx_m"]) - 20.0) <= 2.5
  assert abs(abs(coreg["shift_dy_m"]) - 10.0) <= 2.5
  assert coreg["coregistration_rmse_m"] == pytest.approx(np.hypot(20.0, 10.0), abs=3.0)
  assert coreg["shift_adjusted_common_valid_fraction"] < coreg["common_valid_fraction"]


# 23. Cloud-free confirmation (deleted cloud_mask.gpkg / no_clouds=True) & exclusive decision
def test_cloud_free_deletion_and_exclusive_decision(tmp_path: Path) -> None:
  import json

  from acquisition.review_workspace import apply_human_review_and_masks, build_review_workspace

  bounds = (5_000_000.0, 9_000_000.0, 5_003_840.0, 9_003_840.0)
  grid = build_target_grid("AOI_CLR", "sentinel", bounds, gsd_m=10.0, width=384, height=384)
  run_dir = tmp_path / "RUN_CLEAR"
  sid = "SENTINEL_AOI_CLR"
  aid = "SENTINEL_AOI_CLR_A0001"
  nodata = np.zeros((384, 384), dtype=bool)
  nodata[0, :10] = True
  exp = export_and_verify_attempt(
      image_chw_f32=np.full((6, 384, 384), 0.2, dtype=np.float32),
      masks=build_quality_masks(nodata, sensor_id="sentinel"),
      grid=grid,
      band_names=SENTINEL_BAND_NAMES,
      radiometric_unit="boa_reflectance",
      processed_dir=run_dir / "processed" / "sentinel" / sid / aid,
      quality_dir=run_dir / "quality" / "sentinel" / sid / aid,
  )
  meta_dir = run_dir / "metadata"
  meta_dir.mkdir(parents=True, exist_ok=True)
  sample_row = {
      "sample_id": sid, "attempt_id": aid, "aoi_id": "AOI_CLR", "sensor_id": "sentinel",
      "split": "train", "group_id": "G1", "source_type": "manual_negative_point",
      "class_candidate": "negative", "pair_id": None, "is_initial_plan": True,
      "is_effective_attempt": True, "stac_item_id": "S2_CLR",
      "acquisition_datetime": "2023-08-01T14:00:00Z", "attempt_status": "review_pending",
      "grid_pass": True, "finite_pass": True, "range_pass": True, "mask_pass": True,
      "numeric_valid_fraction": float(1.0 - 10 / (384 * 384)),
      "valid_fraction": None, "cloud_fraction": None, "shadow_fraction": None,
      "cloud_shadow_fraction": None, "atmospheric_review_status": "pending",
      "nodata_fraction": float(10 / (384 * 384)), "nodata_max_distance_m": 10.0,
  }
  pd.DataFrame([sample_row]).to_parquet(meta_dir / "samples.parquet", index=False)
  pd.DataFrame([sample_row]).to_parquet(meta_dir / "attempts.parquet", index=False)
  (run_dir / "pilot_selection.json").write_text('{"case_coverage": []}', encoding="utf-8")

  ws_dir = build_review_workspace(
      run_dir=run_dir, sample_rows=[sample_row], pair_rows=[], aoi_bounds_map={"AOI_CLR": bounds},
  )
  neg_folder = ws_dir / "qgis_aois" / "sentinel" / "negative" / sid
  assert (neg_folder / f"{aid}.tif").is_file()
  assert (neg_folder / "mining_mask.tif").is_file()
  assert not (neg_folder / "mining_mask.gpkg").exists()

  # Simulate user deleting cloud_mask.gpkg and marking Accepted + No clouds in review_app.html.
  (neg_folder / "cloud_mask.gpkg").unlink()
  review_data = json.loads((ws_dir / "human_review.json").read_text(encoding="utf-8"))
  review_data["samples"][0]["decision"] = "accepted"
  review_data["samples"][0]["approved"] = True
  review_data["samples"][0]["rejected"] = False
  review_data["samples"][0]["no_clouds"] = True
  (ws_dir / "human_review.json").write_text(json.dumps(review_data), encoding="utf-8")

  res = apply_human_review_and_masks(run_dir)
  assert res["reviews_applied"] == 1
  assert res["masks_applied"] == 0

  updated = pd.read_parquet(meta_dir / "samples.parquet").iloc[0]
  assert updated["attempt_status"] == "accepted"
  assert updated["review_status"] == "approved"
  assert updated["atmospheric_review_status"] == "reviewed"
  assert updated["manual_cloud_shadow_mask_source"] == "human_confirmed_clear"
  assert float(updated["cloud_fraction"]) == 0.0
  assert float(updated["cloud_shadow_fraction"]) == 0.0
  assert float(updated["valid_fraction"]) == pytest.approx(float(updated["numeric_valid_fraction"]), abs=1e-6)
  assert updated["mining_mask_source"] == "negative_zero_auto"
  assert float(updated["mining_fraction"]) == 0.0
  assert exp.validity_mask_path.is_file()


# 24. Vector mask repair, AOI clipping, overlap dissolve, relabeling & final dataset consolidation
def test_vector_hygiene_and_finalize_dataset(tmp_path: Path) -> None:
  import json

  import geopandas as gpd
  from shapely.geometry import Polygon, box

  from acquisition.export import clean_and_clip_mask_geometries
  from acquisition.finalize import finalize_dataset_from_run
  from acquisition.review_workspace import build_review_workspace

  bounds = (5_000_000.0, 9_000_000.0, 5_003_840.0, 9_003_840.0)
  x0, y0, x1, y1 = bounds

  # 1. Unit check: self-intersecting bowtie + overlapping + out-of-bounds polygons.
  bowtie = Polygon([
      (x0 + 100, y0 + 100), (x0 + 500, y0 + 500),
      (x0 + 500, y0 + 100), (x0 + 100, y0 + 500), (x0 + 100, y0 + 100),
  ])
  overlap_a = box(x0 + 1000, y0 + 1000, x0 + 2000, y0 + 2000)
  overlap_b = box(x0 + 1500, y0 + 1500, x0 + 2500, y0 + 2500)
  oob_poly = box(x1 - 200, y0 + 100, x1 + 500, y0 + 600)

  polys, stats = clean_and_clip_mask_geometries(
      [bowtie, overlap_a, overlap_b, oob_poly], bounds, dissolve=True
  )
  assert stats["raw_polygon_count"] == 4
  assert stats["invalid_repaired_count"] == 1
  assert stats["out_of_bounds_clipped_count"] == 1
  assert stats["overlapping_pairs_count"] >= 1
  assert stats["area_clipped_m2"] > 0.0
  aoi_box = box(*bounds).buffer(1e-6)
  for p in polys:
    assert p.is_valid
    assert aoi_box.contains(p)
  for i in range(len(polys)):
    for j in range(i + 1, len(polys)):
      assert not polys[i].overlaps(polys[j])

  # 2. End-to-end finalize-dataset:
  #    - AOI_P1 (train, s2): positive with overlapping + OOB mining polygons -> accepted
  #    - AOI_R1 (train, s2): candidate positive relabeled to negative -> accepted with 0 mask
  #    - AOI_PAIR (test_paired, cbers rejected + s2 accepted) -> s2 demoted to test_exclusive
  run_dir = tmp_path / "RUN_FIN"
  meta_dir = run_dir / "metadata"
  meta_dir.mkdir(parents=True, exist_ok=True)
  (run_dir / "pilot_selection.json").write_text('{"case_coverage": []}', encoding="utf-8")

  rows = []
  bounds_map = {}
  specs = [
      ("AOI_P1", "sentinel", "train", "G1", "positive", None, 10.0, 384),
      ("AOI_R1", "sentinel", "train", "G2", "positive", None, 10.0, 384),
      ("AOI_PAIR", "cbers", "test", "G3", "positive", "PAIR_T1", 2.0, 1920),
      ("AOI_PAIR", "sentinel", "test", "G3", "positive", "PAIR_T1", 10.0, 384),
  ]
  for aoi_id, sensor, split, grp, cls_c, pid, gsd, dim in specs:
    sid = format_sample_id(sensor, aoi_id)
    aid = f"{sid}_A0001"
    b = bounds
    bounds_map[aoi_id] = b
    grid = build_target_grid(aoi_id, sensor, b, gsd_m=gsd, width=dim, height=dim)
    nbands = 4 if sensor == "cbers" else 6
    bnames = CBERS_BAND_NAMES if sensor == "cbers" else SENTINEL_BAND_NAMES
    unit = "scaled_dn" if sensor == "cbers" else "boa_reflectance"
    export_and_verify_attempt(
        image_chw_f32=np.full((nbands, dim, dim), 0.25, dtype=np.float32),
        masks=build_quality_masks(np.zeros((dim, dim), dtype=bool), sensor_id=sensor),
        grid=grid,
        band_names=bnames,
        radiometric_unit=unit,
        processed_dir=run_dir / "processed" / sensor / sid / aid,
        quality_dir=run_dir / "quality" / sensor / sid / aid,
    )
    rows.append({
        "sample_id": sid, "attempt_id": aid, "aoi_id": aoi_id, "sensor_id": sensor,
        "split": split, "group_id": grp, "source_type": "both", "class_candidate": cls_c,
        "pair_id": pid, "is_initial_plan": True, "is_effective_attempt": True,
        "stac_item_id": f"ITEM_{sid}", "acquisition_datetime": "2023-08-01T14:00:00Z",
        "attempt_status": "review_pending", "grid_pass": True, "finite_pass": True,
        "range_pass": True, "mask_pass": True, "numeric_valid_fraction": 1.0,
        "valid_fraction": None, "cloud_fraction": None, "shadow_fraction": None,
        "cloud_shadow_fraction": None, "atmospheric_review_status": "pending",
        "nodata_fraction": 0.0, "nodata_max_distance_m": 0.0,
    })

  pd.DataFrame(rows).to_parquet(meta_dir / "samples.parquet", index=False)
  pd.DataFrame(rows).to_parquet(meta_dir / "attempts.parquet", index=False)

  ws_dir = build_review_workspace(
      run_dir=run_dir, sample_rows=rows, pair_rows=[], aoi_bounds_map=bounds_map
  )

  # Draw overlapping + OOB mining polygons on SENTINEL_AOI_P1 and SENTINEL_AOI_PAIR.
  for target_sid in ("SENTINEL_AOI_P1", "SENTINEL_AOI_PAIR"):
    mgpkg = ws_dir / "qgis_aois" / "sentinel" / "positive" / target_sid / "mining_mask.gpkg"
    gpd.GeoDataFrame(
        [
            {"class_id": 1, "note": "a", "geometry": overlap_a},
            {"class_id": 1, "note": "b", "geometry": overlap_b},
            {"class_id": 1, "note": "oob", "geometry": oob_poly},
        ],
        crs="EPSG:10857",
    ).to_file(mgpkg, layer="mining_polygons", driver="GPKG", geometry_type="MultiPolygon")

  # Set human_review decisions.
  hr = json.loads((ws_dir / "human_review.json").read_text(encoding="utf-8"))
  for rec in hr["samples"]:
    sid = rec["sample_id"]
    if sid == "CBERS_AOI_PAIR":
      rec["decision"] = "rejected"
      rec["rejection_reason"] = "EXCESS_CLOUD"
    elif sid == "SENTINEL_AOI_R1":
      rec["decision"] = "accepted"
      rec["no_clouds"] = True
      rec["candidate_class_review"] = "relabel_to_negative"
    else:
      rec["decision"] = "accepted"
      rec["no_clouds"] = True
      rec["candidate_class_review"] = "confirmed_positive"
  (ws_dir / "human_review.json").write_text(json.dumps(hr), encoding="utf-8")

  final_dir = tmp_path / "final_dataset"
  audit = finalize_dataset_from_run(run_dir, final_dir)
  assert audit["audit_status"] == "PASS"
  assert audit["counts"]["accepted"] == 3
  assert audit["counts"]["rejected"] == 1
  assert audit["counts"]["reclassified"] == 1
  assert len(audit["pair_demotions"]) == 1
  assert audit["pair_demotions"][0]["sample_id"] == "SENTINEL_AOI_PAIR"

  manifest_df = pd.read_csv(final_dir / "manifest.csv", keep_default_na=False)
  assert len(manifest_df) == 3
  pair_row = manifest_df[manifest_df["id"] == "AOI_PAIR_s2"].iloc[0]
  assert pair_row["split"] == "test_exclusive"
  assert pair_row["pair"] == ""

  final_meta = pd.read_parquet(final_dir / "metadata" / "samples.parquet")
  relabeled = final_meta[final_meta["sample_id"] == "SENTINEL_AOI_R1"].iloc[0]
  assert relabeled["confirmed_class"] == "negative"
  assert relabeled["reclassified_from"] == "positive"
  assert relabeled["mining_mask_source"] == "relabeled_negative_zero"
  assert int(relabeled["mining_pixel_count"]) == 0


# 25. CBERS scene-level cache, HTTP 429 retry, local window override & cleanup
def test_cbers_scene_cache_http429_retry_and_cleanup(tmp_path: Path, monkeypatch) -> None:
  from acquisition.scene_cache import (
      GDAL_RESILIENT_ENV,
      SceneCacheManager,
      download_file_with_retry,
  )
  from acquisition.stac_client import acquire_raw_window

  assert "429" in GDAL_RESILIENT_ENV["GDAL_HTTP_RETRY_CODES"]
  assert int(GDAL_RESILIENT_ENV["GDAL_HTTP_MAX_RETRY"]) >= 4

  # Create a tiny valid GeoTIFF payload on disk to stream from a mocked HTTP response.
  bounds = (5_000_000.0, 9_000_000.0, 5_003_840.0, 9_003_840.0)
  src_tif = tmp_path / "remote_band0.tif"
  tr = from_bounds(bounds[0] - 80.0, bounds[1] - 80.0, bounds[2] + 80.0, bounds[3] + 80.0, 100, 100)
  with rasterio.open(
      src_tif, "w", driver="GTiff", height=100, width=100, count=1, dtype="uint16",
      crs="EPSG:10857", transform=tr, nodata=0,
  ) as dst:
    dst.write(np.full((1, 100, 100), 320, dtype=np.uint16))
  payload_bytes = src_tif.read_bytes()

  calls = {"n": 0}
  sleeps: list[float] = []
  monkeypatch.setattr("acquisition.scene_cache.time.sleep", lambda s: sleeps.append(float(s)))

  class _FakeResp:
    def __init__(self, status_code: int, body: bytes = b"", headers: dict[str, str] | None = None):
      self.status_code = status_code
      self._body = body
      self.headers = headers or {}

    def __enter__(self):
      return self

    def __exit__(self, *_):
      return False

    def raise_for_status(self):
      if self.status_code >= 400:
        raise RuntimeError(f"HTTP {self.status_code}")

    def iter_content(self, chunk_size: int = 1024):
      for i in range(0, len(self._body), chunk_size):
        yield self._body[i : i + chunk_size]

  def _fake_get(url, stream=True, timeout=None):
    del url, stream, timeout
    calls["n"] += 1
    if calls["n"] == 1:
      return _FakeResp(429, headers={"Retry-After": "12"})
    return _FakeResp(200, body=payload_bytes, headers={"Content-Length": str(len(payload_bytes))})

  monkeypatch.setattr("acquisition.scene_cache.requests.get", _fake_get)

  run_dir = tmp_path / "run_cache_test"
  cache = SceneCacheManager(run_dir, max_concurrent_downloads=2)
  remote_url = "https://data.inpe.br/bdc/data/CBERS_4A_WPM_20230806_218_135_L4_BAND0.tif?token=secret"
  staged = cache.stage_scene(
      stac_item_id="CBERS_TEST_ITEM",
      assets_map={"BAND0": {"href": remote_url}},
      asset_keys=["BAND0"],
      aoi_count=4,
      max_attempts=3,
      retry_wait_s=5.0,
      stagger_s=0.0,
  )
  assert calls["n"] == 2
  assert sleeps == [12.0]  # Respected Retry-After > retry_wait_s
  assert staged["BAND0"].is_file()

  # Second download call reuses cached file without another HTTP request.
  reused = download_file_with_retry(remote_url, staged["BAND0"], retry_wait_s=1.0)
  assert reused == staged["BAND0"]
  assert calls["n"] == 2

  # Window read via source_override_path reads locally while preserving remote href_clean.
  rec = acquire_raw_window(
      href=remote_url,
      asset_key="BAND0",
      band_code="PAN",
      stac_asset_meta={},
      aoi_bounds_metric=bounds,
      aoi_crs="EPSG:10857",
      output_path=run_dir / "raw" / "BAND0.tif",
      run_root=run_dir,
      source_override_path=staged["BAND0"],
  )
  assert rec.read_mode == "local_scene_cache_window"
  assert rec.href_clean == "https://data.inpe.br/bdc/data/CBERS_4A_WPM_20230806_218_135_L4_BAND0.tif"
  assert (run_dir / rec.local_path).is_file()

  # Releasing the scene removes the temporary cache folder cleanly.
  cache.release_scene("CBERS_TEST_ITEM")
  assert cache.get_scene_assets("CBERS_TEST_ITEM") is None
  assert not (run_dir / "_scene_cache" / "CBERS_TEST_ITEM").exists()


# 26. AWS brazil-eosats CBERS COG mirror URL rewriting & end_exclusive derivation
def test_aws_cbers_cog_mirror_rewrite_and_end_exclusive(tmp_path: Path, monkeypatch) -> None:
  import yaml

  from acquisition.config import load_pilot_config
  from acquisition.stac_client import (
      apply_cbers_cog_mirror_to_item,
      build_cbers_cog_mirror_url,
  )

  base = "https://brazil-eosats.s3.us-west-2.amazonaws.com/CBERS4A/WPM"
  item_id = "CBERS_4A_WPM_20250819_218_135_L4"
  url0 = build_cbers_cog_mirror_url(item_id, "BAND0", base)
  assert url0 == (
      "https://brazil-eosats.s3.us-west-2.amazonaws.com/CBERS4A/WPM/"
      "218/135/CBERS_4A_WPM_20250819_218_135_L4/CBERS_4A_WPM_20250819_218_135_L4_BAND0.tif"
  )

  monkeypatch.setattr("acquisition.stac_client._head_url_ok", lambda url, timeout_s=15.0: True)
  item = {
      "id": item_id,
      "assets": {
          "BAND0": {"href": "https://data.inpe.br/bdc/data/BAND0.tif?sig=1"},
          "BAND1": {"href": "https://data.inpe.br/bdc/data/BAND1.tif"},
      },
  }
  rewritten, applied = apply_cbers_cog_mirror_to_item(item, mirror_base_url=base)
  assert applied is True
  assert rewritten["assets"]["BAND0"]["href"] == url0
  assert rewritten["assets"]["BAND0"]["original_inpe_href"] == "https://data.inpe.br/bdc/data/BAND0.tif"
  assert rewritten["assets"]["BAND0"]["mirror_source"] == "aws_brazil_eosats"

  # Verify load_pilot_config derives end_exclusive from end_date automatically.
  cfg_path = tmp_path / "config.yaml"
  cfg_path.write_text(
      yaml.safe_dump({
          "grid": {"crs": "EPSG:10857", "aoi_size_m": 3840},
          "acquisition": {
              "start_date": "2025-07-01",
              "end_date": "2025-09-30",
              "cbers": {"cog_mirror_base_url": base, "require_cog_mirror": True},
          },
      }),
      encoding="utf-8",
  )
  cfg = load_pilot_config(cfg_path)
  assert cfg.acquisition["start_date"] == "2025-07-01T00:00:00Z"
  assert cfg.acquisition["end_exclusive"] == "2025-10-01T00:00:00Z"
  assert cfg.acquisition["cbers"]["cog_mirror_base_url"] == base
  assert cfg.acquisition["cbers"]["require_cog_mirror"] is True


# 27. Review workspace v3 schema (dark theme, English UI, cloud_status, OUT_OF_SCOPE, locked null reason)
def test_review_workspace_v3_english_dark_theme_and_metadata(tmp_path: Path) -> None:
  import json

  from acquisition.review_workspace import (
      CLASS_REVIEW_OPTIONS,
      CLOUD_STATUS_OPTIONS,
      REJECTION_REASONS,
      REVIEW_CONFIDENCE_OPTIONS,
      REVIEW_TAGS,
      TARGET_VISIBILITY_OPTIONS,
      apply_human_review_and_masks,
      build_review_workspace,
  )

  # Verify English schema constants.
  assert set(CLOUD_STATUS_OPTIONS) == {
      "clear", "haze_smoke", "cloudy", "cloud_covered", "undetermined"
  }
  assert "OUT_OF_SCOPE" in REJECTION_REASONS
  assert "out_of_scope" in CLASS_REVIEW_OPTIONS
  assert REVIEW_CONFIDENCE_OPTIONS == ("low", "medium", "high")
  assert TARGET_VISIBILITY_OPTIONS == ("uncertain", "clear", "partial", "obstructed", "negative")
  for required_tag in (
      "target_near_cloud",
      "target_partially_covered",
      "lakes",
      "river",
      "agriculture",
      "sandbank",
      "non_forest_natural_formation",
      "indigenous_locality",
      "urban_area",
      "deforestation",
      "aquaculture",
      "industrial",
      "turbid_water",
      "false_positive",
  ):
    assert required_tag in REVIEW_TAGS
  assert list(REVIEW_TAGS) == sorted(REVIEW_TAGS)
  assert "agua_turva_falso_positivo" not in REVIEW_TAGS

  bounds = (5_000_000.0, 9_000_000.0, 5_003_840.0, 9_003_840.0)
  grid = build_target_grid("AOI_V3", "sentinel", bounds, gsd_m=10.0, width=384, height=384)
  run_dir = tmp_path / "RUN_V3"
  meta_dir = run_dir / "metadata"
  meta_dir.mkdir(parents=True, exist_ok=True)
  (run_dir / "pilot_selection.json").write_text('{"case_coverage": []}', encoding="utf-8")

  rows = []
  for aoi_id, cls_c in (
      ("AOI_V3_ACC", "positive"),
      ("AOI_V3_OOS", "positive"),
      ("AOI_V3_NEG", "negative"),
  ):
    sid = format_sample_id("sentinel", aoi_id)
    aid = f"{sid}_A0001"
    export_and_verify_attempt(
        image_chw_f32=np.full((6, 384, 384), 0.22, dtype=np.float32),
        masks=build_quality_masks(np.zeros((384, 384), dtype=bool), sensor_id="sentinel"),
        grid=grid,
        band_names=SENTINEL_BAND_NAMES,
        radiometric_unit="boa_reflectance",
        processed_dir=run_dir / "processed" / "sentinel" / sid / aid,
        quality_dir=run_dir / "quality" / "sentinel" / sid / aid,
    )
    rows.append({
        "sample_id": sid, "attempt_id": aid, "aoi_id": aoi_id, "sensor_id": "sentinel",
        "split": "val", "group_id": "G1", "source_type": "both", "class_candidate": cls_c,
        "pair_id": None, "is_initial_plan": True, "is_effective_attempt": True,
        "stac_item_id": f"S2_{aoi_id}", "acquisition_datetime": "2025-08-10T14:00:00Z",
        "attempt_status": "review_pending", "reason_code": "EXCESS_CLOUD",
        "grid_pass": True, "finite_pass": True, "range_pass": True, "mask_pass": True,
        "numeric_valid_fraction": 1.0, "valid_fraction": None, "cloud_fraction": None,
        "shadow_fraction": None, "cloud_shadow_fraction": None,
        "atmospheric_review_status": "pending", "nodata_fraction": 0.0,
        "nodata_max_distance_m": 0.0,
    })

  pd.DataFrame(rows).to_parquet(meta_dir / "samples.parquet", index=False)
  pd.DataFrame(rows).to_parquet(meta_dir / "attempts.parquet", index=False)

  ws_dir = build_review_workspace(
      run_dir=run_dir,
      sample_rows=rows,
      pair_rows=[],
      aoi_bounds_map={"AOI_V3_ACC": bounds, "AOI_V3_OOS": bounds, "AOI_V3_NEG": bounds},
  )

  html_text = (ws_dir / "review_app.html").read_text(encoding="utf-8")
  assert '<html lang="en" data-theme="dark">' in html_text
  assert "Visual Review &amp; Annotation" in html_text
  assert "null (locked — scene accepted)" in html_text
  assert "OUT_OF_SCOPE" in html_text
  assert "out_of_scope" in html_text
  assert "target_near_cloud" in html_text
  assert "turbid_water" in html_text
  assert "false_positive" in html_text
  assert "non_forest_natural_formation" in html_text
  assert "sandbank" in html_text
  assert "cloud_covered" in html_text
  assert "haze_smoke" in html_text
  assert "openInQgis(" in html_text
  assert "Open in QGIS" in html_text
  assert "zoomModalBy(" in html_text
  assert "modalZoomLabel" in html_text
  assert "missingForAccept(" in html_text
  assert "missingForReject(" in html_text
  assert "review_confidence" in html_text
  assert "cls-pill" in html_text
  assert "conf-pill" in html_text
  serve_text = (ws_dir / "serve_review.py").read_text(encoding="utf-8")
  assert "serve_review_workspace" in serve_text
  assert (ws_dir / "workspace_config.json").is_file()
  assert (ws_dir / "QGIS_ANNOTATION_GUIDE.md").is_file()

  # Simulate accepted positive, rejected OUT_OF_SCOPE industrial, and accepted confirmed negative.
  hr = json.loads((ws_dir / "human_review.json").read_text(encoding="utf-8"))
  for rec in hr["samples"]:
    if rec["aoi_id"] == "AOI_V3_ACC":
      rec["decision"] = "accepted"
      rec["cloud_status"] = "clear"
      rec["rejection_reason"] = "EXCESS_CLOUD"  # Should be ignored/cleared for accepted scenes.
      rec["candidate_class_review"] = "confirmed_positive"
      rec["tags"] = ["visible_mining", "lakes", "river"]
    elif rec["aoi_id"] == "AOI_V3_NEG":
      rec["decision"] = "accepted"
      rec["cloud_status"] = "clear"
      rec["candidate_class_review"] = "confirmed_negative"
      rec["target_visibility"] = "uncertain"  # Must auto-default to "negative".
      rec["tags"] = ["agriculture", "sandbank", "non_forest_natural_formation"]
    else:
      rec["decision"] = "rejected"
      rec["cloud_status"] = "haze_smoke"
      rec["rejection_reason"] = "OUT_OF_SCOPE"
      rec["candidate_class_review"] = "out_of_scope"
      rec["tags"] = ["industrial", "turbid_water", "false_positive"]
  (ws_dir / "human_review.json").write_text(json.dumps(hr), encoding="utf-8")

  res = apply_human_review_and_masks(run_dir)
  assert res["reviews_applied"] == 3

  updated = pd.read_parquet(meta_dir / "samples.parquet").set_index("aoi_id")
  acc = updated.loc["AOI_V3_ACC"]
  assert acc["attempt_status"] == "accepted"
  assert pd.isna(acc["reason_code"])
  assert acc["cloud_status"] == "clear"
  assert acc["review_confidence"] == "high"
  assert float(acc["cloud_fraction"]) == 0.0
  assert acc["atmospheric_review_status"] == "reviewed"

  neg = updated.loc["AOI_V3_NEG"]
  assert neg["attempt_status"] == "accepted"
  assert neg["confirmed_class"] == "negative"
  assert neg["target_visibility"] == "negative"
  assert neg["review_confidence"] == "high"

  oos = updated.loc["AOI_V3_OOS"]
  assert oos["attempt_status"] == "rejected"
  assert oos["reason_code"] == "OUT_OF_SCOPE"
  assert oos["cloud_status"] == "haze_smoke"
  assert oos["confirmed_class"] == "out_of_scope"
  assert pd.isna(oos["cloud_fraction"])  # Haze/smoke without manual mask stays pending atmospheric review.
