"""End-to-end and regression tests for `geo-tools/consolidation` and Studio Hub integration."""

from __future__ import annotations

import csv
import http.server
import json
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import rasterio
from rasterio.transform import from_bounds
from shapely.geometry import Polygon, box

from acquisition.manifest_export import validate_dualstem_manifest
from consolidation.collect import collect_samples, summarize_collection
from consolidation.config import (
    ConsolidationConfig,
    InclusionConfig,
    MaskConfig,
    MlExportConfig,
    PackagingConfig,
    SplitConfig,
    load_consolidation_config,
    save_consolidation_config,
)
from consolidation.engine import (
    ConsolidationProgress,
    inspect_consolidation_readiness,
    run_consolidation,
)
from consolidation.hub_server import make_consolidation_hub_handler
from consolidation.splits import audit_splits
from hub.config import StudioConfig
from hub.tool_bridge import StudioToolExecutor


def _write_geotiff(
    path: Path,
    arr_chw: np.ndarray,
    *,
    bounds: tuple[float, float, float, float],
    crs: str = "EPSG:32721",
    descriptions: tuple[str, ...] | None = None,
) -> Path:
  path.parent.mkdir(parents=True, exist_ok=True)
  count, height, width = arr_chw.shape
  transform = from_bounds(*bounds, width=width, height=height)
  with rasterio.open(
      path,
      "w",
      driver="GTiff",
      height=height,
      width=width,
      count=count,
      dtype=str(arr_chw.dtype),
      crs=crs,
      transform=transform,
  ) as dst:
    for idx in range(count):
      dst.write(arr_chw[idx], idx + 1)
      if descriptions and idx < len(descriptions):
        dst.set_band_description(idx + 1, descriptions[idx])
  return path


def _write_vector_gpkg(
    path: Path,
    geoms: list[Any],
    *,
    layer: str,
    crs: str = "EPSG:32721",
    extra_attrs: dict[str, Any] | None = None,
) -> Path:
  path.parent.mkdir(parents=True, exist_ok=True)
  attrs = extra_attrs or {}
  rows = [{"id": i + 1, **attrs, "geometry": g} for i, g in enumerate(geoms)]
  gdf = gpd.GeoDataFrame(rows, crs=crs)
  gdf.to_file(path, layer=layer, driver="GPKG")
  return path


def _add_synthetic_sample(
    run_dir: Path,
    *,
    sample_id: str,
    aoi_id: str,
    sensor_id: str,
    split: str,
    group_id: str,
    class_candidate: str,
    bounds: tuple[float, float, float, float],
    crs: str = "EPSG:32721",
    pair_id: str = "",
    attempt_status: str = "review_pending",
    valid_mask_hw: np.ndarray | None = None,
    nodata_mask_hw: np.ndarray | None = None,
    dim: int = 256,
) -> dict[str, Any]:
  attempt_id = f"{sample_id}_A0001"
  nbands = 4 if sensor_id == "cbers" else 6
  band_names = (
      ("B1", "B2", "B3", "B4")
      if sensor_id == "cbers"
      else ("B02", "B03", "B04", "B08", "B11", "B12")
  )
  rng = np.random.default_rng(abs(hash(sample_id)) % (2**32))
  img = rng.uniform(0.05, 0.45, size=(nbands, dim, dim)).astype(np.float32)

  img_path = run_dir / "processed" / sensor_id / sample_id / attempt_id / f"{sample_id}.tif"
  _write_geotiff(img_path, img, bounds=bounds, crs=crs, descriptions=band_names)

  qual_dir = run_dir / "quality" / sensor_id / sample_id / attempt_id
  val = (
      valid_mask_hw.astype(np.uint8)
      if valid_mask_hw is not None
      else np.ones((dim, dim), dtype=np.uint8)
  )
  nod = (
      nodata_mask_hw.astype(np.uint8)
      if nodata_mask_hw is not None
      else np.zeros((dim, dim), dtype=np.uint8)
  )
  val_path = _write_geotiff(
      qual_dir / "validity_mask.tif", val[np.newaxis, :, :], bounds=bounds, crs=crs
  )
  nod_path = _write_geotiff(
      qual_dir / "nodata_mask.tif", nod[np.newaxis, :, :], bounds=bounds, crs=crs
  )

  stac_item_id = f"STAC_{sample_id}"
  stac_path = run_dir / "stac" / sensor_id / f"{stac_item_id}.json"
  stac_path.parent.mkdir(parents=True, exist_ok=True)
  stac_path.write_text(json.dumps({"id": stac_item_id, "type": "Feature"}), encoding="utf-8")

  return {
      "sample_id": sample_id,
      "attempt_id": attempt_id,
      "aoi_id": aoi_id,
      "sensor_id": sensor_id,
      "split": split,
      "group_id": group_id,
      "pair_id": pair_id or None,
      "class_candidate": class_candidate,
      "attempt_status": attempt_status,
      "stac_item_id": stac_item_id,
      "image_path": str(img_path.relative_to(run_dir)),
      "validity_mask_path": str(val_path.relative_to(run_dir)),
      "nodata_mask_path": str(nod_path.relative_to(run_dir)),
      "stac_json_path": str(stac_path.relative_to(run_dir)),
  }


def _write_run_tables(
    run_dir: Path,
    sample_rows: list[dict[str, Any]],
    pair_rows: list[dict[str, Any]] | None = None,
) -> None:
  meta_dir = run_dir / "metadata"
  meta_dir.mkdir(parents=True, exist_ok=True)
  pd.DataFrame(sample_rows).to_parquet(meta_dir / "samples.parquet", index=False)
  if pair_rows is not None:
    pd.DataFrame(pair_rows).to_parquet(meta_dir / "pairs.parquet", index=False)


def _write_review_json(ws_dir: Path, entries: list[dict[str, Any]]) -> Path:
  ws_dir.mkdir(parents=True, exist_ok=True)
  path = ws_dir / "human_review.json"
  path.write_text(
      json.dumps({"review_meta": {"reviewer": "qa"}, "samples": entries}, indent=2),
      encoding="utf-8",
  )
  return path


# ---------------------------------------------------------------------------
# 1. Config round-trip & validation
# ---------------------------------------------------------------------------


def test_consolidation_config_roundtrip_and_validation(tmp_path: Path) -> None:
  run_dir = tmp_path / "runs" / "run_001"
  _write_run_tables(run_dir, [{"sample_id": "S1"}])
  review_ws = tmp_path / "review_ws"
  review_ws.mkdir()

  cfg = ConsolidationConfig(
      dataset_name="Tapajos Mining",
      dataset_version="2.0.0",
      description="Amazonia Legal multi-sensor dataset",
      license="CC-BY-4.0",
      runs=[run_dir],
      review_workspace=review_ws,
      output_dir=tmp_path / "consolidated" / "tapajos_v2",
      workers=2,
      inclusion=InclusionConfig(min_confidence="medium", empty_positive_policy="exclude"),
      splits=SplitConfig(strategy="dualstem", spatial_leakage_m=1500.0),
      masks=MaskConfig(ignore_index=255, min_polygon_area_px=6.0),
      packaging=PackagingConfig(layout="by_split", link_mode="copy", archive="zip"),
      ml_export=MlExportConfig(formats=["dualstem", "csv", "parquet", "jsonl"]),
  )
  assert cfg.validate() == []

  cfg_path = tmp_path / "consolidation_config.yaml"
  save_consolidation_config(cfg, cfg_path)
  reloaded = load_consolidation_config(cfg_path)

  assert reloaded.dataset_name == "Tapajos Mining"
  assert reloaded.dataset_version == "2.0.0"
  assert reloaded.runs == [run_dir.resolve()]
  assert reloaded.review_workspace == review_ws.resolve()
  assert reloaded.output_dir == (tmp_path / "consolidated" / "tapajos_v2").resolve()
  assert reloaded.inclusion.min_confidence == "medium"
  assert reloaded.masks.ignore_index == 255
  assert reloaded.packaging.layout == "by_split"

  bad = ConsolidationConfig(
      runs=[],
      review_workspace=None,
      splits=SplitConfig(strategy="invalid_strat"),
      inclusion=InclusionConfig(empty_positive_policy="drop_all"),
      packaging=PackagingConfig(
          layout="bogus",
          link_mode="magic",
          archive="7z",
          templates={"image": "no_id_here.tif", "mask": "m.tif", "validity": "v.tif", "vector": "x.gpkg", "stac": "s.json"},
      ),
      ml_export=MlExportConfig(formats=["xml"], path_style="weird"),
  )
  errs = bad.validate()
  assert len(errs) >= 7


# ---------------------------------------------------------------------------
# 2. Collection rules: min_confidence & normalized goals
# ---------------------------------------------------------------------------


def test_collect_min_confidence_and_goal_normalization(tmp_path: Path) -> None:
  run_dir = tmp_path / "runs" / "run_conf"
  ws_dir = tmp_path / "review_ws"
  b = (500000.0, 9600000.0, 502560.0, 9602560.0)

  rows = [
      _add_synthetic_sample(
          run_dir,
          sample_id="S_HIGH",
          aoi_id="AOI_1",
          sensor_id="sentinel2",
          split="test_paired",
          group_id="G1",
          class_candidate="positive",
          bounds=b,
      ),
      _add_synthetic_sample(
          run_dir,
          sample_id="S_BLANK",
          aoi_id="AOI_2",
          sensor_id="sentinel2",
          split="test_paired",
          group_id="G2",
          class_candidate="positive",
          bounds=b,
      ),
      _add_synthetic_sample(
          run_dir,
          sample_id="S_LOW",
          aoi_id="AOI_3",
          sensor_id="sentinel2",
          split="test_paired",
          group_id="G3",
          class_candidate="positive",
          bounds=b,
      ),
  ]
  _write_run_tables(run_dir, rows)
  _write_review_json(
      ws_dir,
      [
          {"sample_id": "S_HIGH", "decision": "accepted", "review_confidence": "high"},
          {"sample_id": "S_BLANK", "decision": "accepted", "review_confidence": ""},
          {"sample_id": "S_LOW", "decision": "accepted", "review_confidence": "low"},
      ],
  )

  cfg = ConsolidationConfig(
      runs=[run_dir],
      review_workspace=ws_dir,
      output_dir=tmp_path / "out",
      inclusion=InclusionConfig(min_confidence="high"),
      splits=SplitConfig(goals={"s2": {"test": {"pos": 2}}}),
  )
  records, _ = collect_samples(cfg)
  by_id = {r["sample_id"]: r for r in records}

  assert by_id["S_HIGH"]["included"] is True
  # Empty review_confidence must NOT bypass min_confidence="high".
  assert by_id["S_BLANK"]["included"] is False
  assert by_id["S_BLANK"]["exclusion_reason"] == "LOW_CONFIDENCE"
  assert by_id["S_LOW"]["included"] is False
  assert by_id["S_LOW"]["exclusion_reason"] == "LOW_CONFIDENCE"

  summary = summarize_collection(records, goals=cfg.splits.goals)
  assert len(summary["goals"]) == 1
  assert summary["goals"][0]["done"] == 1
  assert summary["goals"][0]["goal"] == 2


# ---------------------------------------------------------------------------
# 3. Full Dual-Stem consolidation (dry-run + packaging + hygiene + exports)
# ---------------------------------------------------------------------------


def test_end_to_end_dualstem_consolidation_masks_and_exports(tmp_path: Path) -> None:
  run_dir = tmp_path / "runs" / "run_full"
  ws_dir = tmp_path / "review_ws"
  out_dir = tmp_path / "consolidated" / "ds_v1"

  # Place groups well separated (> 5 km apart) in EPSG:32721.
  b_train_pos = (500000.0, 9600000.0, 502560.0, 9602560.0)
  b_train_rel = (510000.0, 9600000.0, 512560.0, 9602560.0)
  b_val_neg = (520000.0, 9600000.0, 522560.0, 9602560.0)
  b_pair_ok = (530000.0, 9600000.0, 532560.0, 9602560.0)
  b_pair_dem = (540000.0, 9600000.0, 542560.0, 9602560.0)

  rows = [
      _add_synthetic_sample(
          run_dir,
          sample_id="S2_TR_POS",
          aoi_id="AOI_TR_POS",
          sensor_id="sentinel",
          split="train",
          group_id="G_TR1",
          class_candidate="positive",
          bounds=b_train_pos,
      ),
      _add_synthetic_sample(
          run_dir,
          sample_id="S2_TR_REL",
          aoi_id="AOI_TR_REL",
          sensor_id="sentinel",
          split="train",
          group_id="G_TR2",
          class_candidate="positive",
          bounds=b_train_rel,
      ),
      _add_synthetic_sample(
          run_dir,
          sample_id="CB_VAL_NEG",
          aoi_id="AOI_VAL_NEG",
          sensor_id="cbers",
          split="val",
          group_id="G_VAL",
          class_candidate="negative",
          bounds=b_val_neg,
      ),
      # Complete test_paired pair (s2 + cbers)
      _add_synthetic_sample(
          run_dir,
          sample_id="S2_P1",
          aoi_id="AOI_P1",
          sensor_id="sentinel",
          split="test",
          group_id="G_P1",
          class_candidate="positive",
          bounds=b_pair_ok,
          pair_id="PAIR_001",
      ),
      _add_synthetic_sample(
          run_dir,
          sample_id="CB_P1",
          aoi_id="AOI_P1",
          sensor_id="cbers",
          split="test",
          group_id="G_P1",
          class_candidate="positive",
          bounds=b_pair_ok,
          pair_id="PAIR_001",
      ),
      # Incomplete pair: CB_P2 will be rejected -> S2_P2 must be demoted to test_exclusive
      _add_synthetic_sample(
          run_dir,
          sample_id="S2_P2",
          aoi_id="AOI_P2",
          sensor_id="sentinel",
          split="test",
          group_id="G_P2",
          class_candidate="negative",
          bounds=b_pair_dem,
          pair_id="PAIR_002",
      ),
      _add_synthetic_sample(
          run_dir,
          sample_id="CB_P2",
          aoi_id="AOI_P2",
          sensor_id="cbers",
          split="test",
          group_id="G_P2",
          class_candidate="negative",
          bounds=b_pair_dem,
          pair_id="PAIR_002",
      ),
  ]
  pair_rows = [
      {"pair_id": "PAIR_001", "aoi_id": "AOI_P1"},
      {"pair_id": "PAIR_002", "aoi_id": "AOI_P2"},
  ]
  _write_run_tables(run_dir, rows, pair_rows)

  # QGIS mining polygons for S2_TR_POS:
  #   - two overlapping polygons, one extending outside AOI bounds
  #   - one tiny sliver (< 4 px = 400 m^2) that should be removed
  x0, y0, x1, y1 = b_train_pos
  _write_vector_gpkg(
      ws_dir / "qgis_aois" / "S2_TR_POS" / "mining_mask.gpkg",
      [
          box(x0 + 200, y0 + 200, x0 + 600, y0 + 600),
          box(x0 + 500, y0 + 400, x1 + 300, y0 + 800),  # overlaps + out of bounds
          box(x0 + 50, y0 + 50, x0 + 60, y0 + 60),      # 100 m^2 = 1 px sliver
      ],
      layer="mining_polygons",
  )
  # Manual cloud polygon on S2_TR_POS
  _write_vector_gpkg(
      ws_dir / "qgis_aois" / "S2_TR_POS" / "cloud_mask.gpkg",
      [box(x0 + 1800, y0 + 1800, x0 + 2200, y0 + 2200)],
      layer="cloud_shadow_polygons",
      extra_attrs={"mask_class": "cloud"},
  )
  # Stray mining polygon on S2_TR_REL (will be reclassified to negative -> must be zeroed)
  rx0, ry0, _, _ = b_train_rel
  _write_vector_gpkg(
      ws_dir / "qgis_aois" / "S2_TR_REL" / "mining_mask.gpkg",
      [box(rx0 + 200, ry0 + 200, rx0 + 500, ry0 + 500)],
      layer="mining_polygons",
  )
  # Valid mining polygons for complete pair PAIR_001
  px0, py0, _, _ = b_pair_ok
  for sid in ("S2_P1", "CB_P1"):
    _write_vector_gpkg(
        ws_dir / "qgis_aois" / sid / "mining_mask.gpkg",
        [box(px0 + 400, py0 + 400, px0 + 900, py0 + 900)],
        layer="mining_polygons",
    )

  _write_review_json(
      ws_dir,
      [
          {"sample_id": "S2_TR_POS", "decision": "accepted", "candidate_class_review": "confirmed_positive"},
          {"sample_id": "S2_TR_REL", "decision": "accepted", "candidate_class_review": "relabel_to_negative", "review_note": "false positive bare soil"},
          {"sample_id": "CB_VAL_NEG", "decision": "accepted", "candidate_class_review": "confirmed_negative", "no_clouds": True},
          {"sample_id": "S2_P1", "decision": "accepted", "candidate_class_review": "confirmed_positive"},
          {"sample_id": "CB_P1", "decision": "accepted", "candidate_class_review": "confirmed_positive"},
          {"sample_id": "S2_P2", "decision": "accepted", "candidate_class_review": "confirmed_negative"},
          {"sample_id": "CB_P2", "decision": "rejected", "rejection_reason": "EXCESS_CLOUD"},
      ],
  )

  # 3a. Verify apply_manual_clouds=False does NOT count or export cloud polygons.
  cfg_no_clouds = ConsolidationConfig(
      dataset_name="NoCloudsDryRun",
      runs=[run_dir],
      review_workspace=ws_dir,
      output_dir=out_dir,
      workers=2,
      masks=MaskConfig(apply_manual_clouds=False, min_polygon_area_px=4.0),
  )
  dry_nc = run_consolidation(cfg_no_clouds, dry_run=True)
  assert dry_nc["status"] == "PASS"
  assert dry_nc["mask_hygiene"]["cloud_raw_polygons"] == 0
  assert not out_dir.exists()

  # 3b. Full consolidation with manual clouds, ignore_index=255, previews, checksums & ZIP.
  cfg = ConsolidationConfig(
      dataset_name="AmazonMining",
      dataset_version="1.0.0",
      runs=[run_dir],
      review_workspace=ws_dir,
      output_dir=out_dir,
      workers=2,
      masks=MaskConfig(apply_manual_clouds=True, ignore_index=255, min_polygon_area_px=4.0, write_vectors=True),
      packaging=PackagingConfig(
          layout="dualstem",
          link_mode="copy",
          include_stac=True,
          include_previews=True,
          compute_checksums=True,
          archive="zip",
      ),
      ml_export=MlExportConfig(formats=["dualstem", "csv", "parquet", "jsonl"]),
  )
  audit = run_consolidation(cfg, dry_run=False)
  assert audit["status"] == "PASS", audit["errors"]
  assert audit["counts"]["included"] == 6
  assert audit["counts"]["excluded"] == 1
  assert audit["counts"]["complete_pairs"] == 1
  assert audit["counts"]["reclassified"] == 1
  assert audit["mask_hygiene"]["mining_sliver_removed"] == 1
  assert audit["mask_hygiene"]["mining_overlapping_pairs"] >= 1
  assert audit["mask_hygiene"]["mining_clipped_count"] >= 1
  assert audit["mask_hygiene"]["cloud_final_polygons"] == 1
  assert len(audit["split_audit"]["pair_demotions"]) == 1

  # Verify Dual-Stem manifest contract strictly on disk.
  manifest_csv = out_dir / "manifest.csv"
  assert manifest_csv.is_file()
  with manifest_csv.open("r", encoding="utf-8") as handle:
    m_rows = list(csv.DictReader(handle))
  assert len(m_rows) == 6
  assert validate_dualstem_manifest(m_rows, dataset_root=out_dir, check_files=True) == []

  by_mid = {r["id"]: r for r in m_rows}
  assert by_mid["AOI_P1_s2"]["split"] == "test_paired"
  assert by_mid["AOI_P1_cbers"]["split"] == "test_paired"
  assert by_mid["AOI_P2_s2"]["split"] == "test_exclusive"
  assert by_mid["AOI_P2_s2"]["pair"] == ""

  # Check ignore_index=255 applied over manual cloud pixels on AOI_TR_POS_s2,
  # and zeroed mask on reclassified AOI_TR_REL_s2.
  with rasterio.open(out_dir / by_mid["AOI_TR_POS_s2"]["mask"]) as sm:
    vals = set(np.unique(sm.read(1)).tolist())
    assert {0, 1, 255} <= vals
  with rasterio.open(out_dir / by_mid["AOI_TR_REL_s2"]["mask"]) as sm:
    assert set(np.unique(sm.read(1)).tolist()) == {0}

  # Verify artifacts, stats, checksums, and ZIP archive.
  for rel in (
      "consolidation_config.yaml",
      "dataset_card.md",
      "checksums.sha256",
      "manifests/dataset.csv",
      "manifests/dataset.parquet",
      "manifests/dataset.jsonl",
      "ml/class_map.json",
      "ml/dataset_stats.json",
      "metadata/samples.parquet",
      "metadata/pairs.parquet",
      "metadata/excluded_samples.csv",
      "quality/consolidation_audit.json",
      "quality/consolidation_audit.md",
  ):
    assert (out_dir / rel).is_file(), f"Missing artifact: {rel}"

  stats = json.loads((out_dir / "ml" / "dataset_stats.json").read_text(encoding="utf-8"))
  assert "s2" in stats["band_stats"]
  assert stats["class_weights"]["mining"]["pixel_count"] > 0

  zip_path = Path(audit["archive_path"])
  assert zip_path.is_file()
  with zipfile.ZipFile(zip_path, "r") as zf:
    assert any(n.endswith("/manifest.csv") for n in zf.namelist())


# ---------------------------------------------------------------------------
# 4. Regression: Stage-3 exclusion relocates already-written files in by_split
# ---------------------------------------------------------------------------


def test_stage3_exclusion_relocates_by_split_files_and_demotes_partner(tmp_path: Path) -> None:
  run_dir = tmp_path / "runs" / "run_reloc"
  ws_dir = tmp_path / "review_ws"
  out_dir = tmp_path / "consolidated" / "reloc_out"
  b = (500000.0, 9600000.0, 502560.0, 9602560.0)

  rows = [
      _add_synthetic_sample(
          run_dir,
          sample_id="S2_PAIR",
          aoi_id="AOI_R1",
          sensor_id="sentinel",
          split="test",
          group_id="G_R1",
          class_candidate="positive",
          bounds=b,
          pair_id="PAIR_RELOC",
      ),
      _add_synthetic_sample(
          run_dir,
          sample_id="CB_PAIR",
          aoi_id="AOI_R1",
          sensor_id="cbers",
          split="test",
          group_id="G_R1",
          class_candidate="positive",
          bounds=b,
          pair_id="PAIR_RELOC",
      ),
  ]
  _write_run_tables(run_dir, rows, [{"pair_id": "PAIR_RELOC", "aoi_id": "AOI_R1"}])

  # Only S2_PAIR has a mining polygon; CB_PAIR has an empty positive mask and will be
  # excluded during Stage 3 (`empty_positive_policy="exclude"`).
  _write_vector_gpkg(
      ws_dir / "qgis_aois" / "S2_PAIR" / "mining_mask.gpkg",
      [box(b[0] + 300, b[1] + 300, b[0] + 800, b[1] + 800)],
      layer="mining_polygons",
  )
  _write_review_json(
      ws_dir,
      [
          {"sample_id": "S2_PAIR", "decision": "accepted", "candidate_class_review": "confirmed_positive"},
          {"sample_id": "CB_PAIR", "decision": "accepted", "candidate_class_review": "confirmed_positive"},
      ],
  )

  cfg = ConsolidationConfig(
      dataset_name="RelocateTest",
      runs=[run_dir],
      review_workspace=ws_dir,
      output_dir=out_dir,
      workers=1,
      inclusion=InclusionConfig(empty_positive_policy="exclude"),
      splits=SplitConfig(strategy="dualstem"),
      packaging=PackagingConfig(layout="by_split", link_mode="copy", compute_checksums=True),
      ml_export=MlExportConfig(formats=["dualstem", "csv"]),
  )
  audit = run_consolidation(cfg, dry_run=False)
  assert audit["status"] == "PASS", audit["errors"]
  assert audit["counts"]["included"] == 1
  assert audit["counts"]["excluded"] == 1
  assert len(audit["split_audit"]["pair_demotions"]) == 1

  with (out_dir / "manifest.csv").open("r", encoding="utf-8") as handle:
    m_rows = list(csv.DictReader(handle))
  assert len(m_rows) == 1
  row = m_rows[0]
  assert row["split"] == "test_exclusive"
  assert row["pair"] == ""
  assert row["image"].startswith("test_exclusive/")
  assert row["mask"].startswith("test_exclusive/")
  assert row["validity"].startswith("test_exclusive/")
  assert validate_dualstem_manifest(m_rows, dataset_root=out_dir, check_files=True) == []

  # Old test_paired/ file must no longer exist after relocation.
  assert not list((out_dir / "test_paired").rglob("*.tif")) if (out_dir / "test_paired").exists() else True

  # Checksums must reference the relocated paths, not stale test_paired paths.
  chk_text = (out_dir / "checksums.sha256").read_text(encoding="utf-8")
  assert "test_exclusive/sentinel/images/AOI_R1_s2.tif" in chk_text
  assert "test_paired/sentinel/images/AOI_R1_s2.tif" not in chk_text


# ---------------------------------------------------------------------------
# 5. Regression: Duplicate final_id collision detection
# ---------------------------------------------------------------------------


def test_duplicate_final_id_raises_in_full_run_and_flags_in_dry_run(tmp_path: Path) -> None:
  run_dir = tmp_path / "runs" / "run_dup"
  ws_dir = tmp_path / "review_ws"
  b = (500000.0, 9600000.0, 502560.0, 9602560.0)

  # Two different sample_ids sharing the same (aoi_id, sensor_id) collide under {aoi_id}_{sensor_alias}.
  rows = [
      _add_synthetic_sample(
          run_dir,
          sample_id="S2_AOI_DUP_T1",
          aoi_id="AOI_DUP",
          sensor_id="sentinel",
          split="train",
          group_id="G1",
          class_candidate="negative",
          bounds=b,
      ),
      _add_synthetic_sample(
          run_dir,
          sample_id="S2_AOI_DUP_T2",
          aoi_id="AOI_DUP",
          sensor_id="sentinel",
          split="train",
          group_id="G1",
          class_candidate="negative",
          bounds=b,
      ),
  ]
  _write_run_tables(run_dir, rows)
  _write_review_json(
      ws_dir,
      [
          {"sample_id": "S2_AOI_DUP_T1", "decision": "accepted"},
          {"sample_id": "S2_AOI_DUP_T2", "decision": "accepted"},
      ],
  )
  cfg = ConsolidationConfig(
      runs=[run_dir],
      review_workspace=ws_dir,
      output_dir=tmp_path / "out_dup",
      workers=1,
  )

  dry = run_consolidation(cfg, dry_run=True)
  assert dry["status"] == "FAIL"
  assert any("Duplicate packaged sample ID" in e for e in dry["errors"])

  with pytest.raises(ValueError, match="Duplicate packaged sample ID"):
    run_consolidation(cfg, dry_run=False)


# ---------------------------------------------------------------------------
# 6. Regression: Multi-UTM and WGS84 spatial leakage detection
# ---------------------------------------------------------------------------


def test_spatial_leakage_reprojects_across_utm_zones_and_wgs84() -> None:
  cfg = ConsolidationConfig(splits=SplitConfig(spatial_leakage_m=1000.0))

  # Case A: Identical local UTM coordinates in UTM 21S vs UTM 22S (~660 km apart) -> 0 leaks.
  recs_far = [
      {
          "sample_id": "A1",
          "aoi_id": "AOI_21S",
          "sensor_id": "sentinel",
          "final_split": "train",
          "group_id": "G1",
          "confirmed_class": "positive",
          "crs": "EPSG:32721",
          "centroid_x": 500000.0,
          "centroid_y": 9600000.0,
      },
      {
          "sample_id": "A2",
          "aoi_id": "AOI_22S",
          "sensor_id": "sentinel",
          "final_split": "test",
          "group_id": "G2",
          "confirmed_class": "positive",
          "crs": "EPSG:32722",
          "centroid_x": 500000.0,
          "centroid_y": 9600000.0,
      },
  ]
  sa_far = audit_splits(recs_far, cfg)
  assert sa_far["spatial_leakage_total"] == 0

  # Case B: Two points straddling the -54 deg boundary between UTM 21S and 22S (~400 m apart).
  # In WGS84 at lat=-4.0: lon=-54.0018 (UTM 21S) vs lon=-53.9982 (UTM 22S) -> ~400 m.
  from rasterio.crs import CRS
  from rasterio.warp import transform as warp_transform

  wgs84 = CRS.from_epsg(4326)
  x21, y21 = warp_transform(wgs84, CRS.from_epsg(32721), [-54.0018], [-4.0])
  x22, y22 = warp_transform(wgs84, CRS.from_epsg(32722), [-53.9982], [-4.0])
  recs_border = [
      {
          "sample_id": "B1",
          "aoi_id": "AOI_WEST",
          "sensor_id": "sentinel",
          "final_split": "train",
          "group_id": "G1",
          "confirmed_class": "positive",
          "crs": "EPSG:32721",
          "centroid_x": x21[0],
          "centroid_y": y21[0],
      },
      {
          "sample_id": "B2",
          "aoi_id": "AOI_EAST",
          "sensor_id": "sentinel",
          "final_split": "val",
          "group_id": "G2",
          "confirmed_class": "positive",
          "crs": "EPSG:32722",
          "centroid_x": x22[0],
          "centroid_y": y22[0],
      },
  ]
  sa_border = audit_splits(recs_border, cfg)
  assert sa_border["spatial_leakage_total"] == 1
  assert 300.0 < sa_border["spatial_leakage"][0]["distance_m"] < 500.0

  # Case C: EPSG:4326 lon/lat centroids (~330 m apart) must now be detected too.
  recs_wgs = [
      {
          "sample_id": "C1",
          "aoi_id": "AOI_W1",
          "sensor_id": "sentinel",
          "final_split": "train",
          "group_id": "G1",
          "confirmed_class": "positive",
          "crs": "EPSG:4326",
          "centroid_x": -55.000,
          "centroid_y": -5.000,
      },
      {
          "sample_id": "C2",
          "aoi_id": "AOI_W2",
          "sensor_id": "sentinel",
          "final_split": "test",
          "group_id": "G2",
          "confirmed_class": "positive",
          "crs": "EPSG:4326",
          "centroid_x": -55.003,
          "centroid_y": -5.000,
      },
  ]
  sa_wgs = audit_splits(recs_wgs, cfg)
  assert sa_wgs["spatial_leakage_total"] == 1
  assert 250.0 < sa_wgs["spatial_leakage"][0]["distance_m"] < 400.0


# ---------------------------------------------------------------------------
# 7. Regression: Cancellation skips remaining samples cleanly
# ---------------------------------------------------------------------------


def test_cancellation_skips_remaining_samples_cleanly(tmp_path: Path) -> None:
  run_dir = tmp_path / "runs" / "run_cancel"
  ws_dir = tmp_path / "review_ws"
  b = (500000.0, 9600000.0, 502560.0, 9602560.0)
  rows = [
      _add_synthetic_sample(
          run_dir,
          sample_id=f"S_{i}",
          aoi_id=f"AOI_{i}",
          sensor_id="sentinel",
          split="train",
          group_id=f"G_{i}",
          class_candidate="negative",
          bounds=(b[0] + i * 5000, b[1], b[2] + i * 5000, b[3]),
      )
      for i in range(3)
  ]
  _write_run_tables(run_dir, rows)
  _write_review_json(ws_dir, [{"sample_id": f"S_{i}", "decision": "accepted"} for i in range(3)])

  cfg = ConsolidationConfig(
      runs=[run_dir],
      review_workspace=ws_dir,
      output_dir=tmp_path / "out_cancel",
      workers=2,
  )
  prog = ConsolidationProgress(dry_run=True)
  prog.cancel()
  audit = run_consolidation(cfg, dry_run=True, progress=prog)

  assert audit["cancelled"] is True
  assert audit["counts"]["included"] == 0
  snap = prog.snapshot()
  assert snap["status"] == "cancelled"
  assert snap["passed"] == 0


# ---------------------------------------------------------------------------
# 8. Consolidation Hub HTTP endpoints & StudioToolExecutor integration
# ---------------------------------------------------------------------------


def test_consolidation_hub_server_and_tool_bridge_endpoints(tmp_path: Path) -> None:
  run_dir = tmp_path / "runs" / "run_hub"
  ws_dir = tmp_path / "review_ws"
  b = (500000.0, 9600000.0, 502560.0, 9602560.0)

  rows = [
      _add_synthetic_sample(
          run_dir,
          sample_id="S2_HUB_1",
          aoi_id="AOI_HUB_1",
          sensor_id="sentinel",
          split="train",
          group_id="G_HUB",
          class_candidate="negative",
          bounds=b,
      ),
  ]
  _write_run_tables(run_dir, rows)
  _write_review_json(ws_dir, [{"sample_id": "S2_HUB_1", "decision": "accepted"}])

  dynamic_state = {"project_name": "Dynamic Project", "review_ws": ws_dir}
  handler = make_consolidation_hub_handler(
      workspace_dir=tmp_path,
      get_review_workspace_cb=lambda: dynamic_state["review_ws"],
      get_project_name_cb=lambda: dynamic_state["project_name"],
  )
  server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
  port = server.server_address[1]
  thread = threading.Thread(target=server.serve_forever, daemon=True)
  thread.start()
  base = f"http://127.0.0.1:{port}"

  def _get_json(path: str) -> dict[str, Any]:
    with urllib.request.urlopen(f"{base}{path}") as r:
      return json.loads(r.read().decode("utf-8"))

  def _post_json(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    req = urllib.request.Request(
        f"{base}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req) as r:
      return json.loads(r.read().decode("utf-8"))

  try:
    defaults = _get_json("/api/defaults")
    assert defaults["ok"] is True
    assert defaults["initial_config"]["dataset_name"] == "Dynamic Project"
    assert str(run_dir.resolve()) in defaults["discovered_runs"]

    dynamic_state["project_name"] = "Renamed Live Project"
    defaults2 = _get_json("/api/defaults")
    assert defaults2["initial_config"]["dataset_name"] == "Renamed Live Project"

    req_cfg = {
        "dataset_name": "HubApiTest",
        "runs": [str(run_dir)],
        "review_workspace": str(ws_dir),
        "output_dir": str(tmp_path / "consolidated" / "api_out"),
        "packaging": {"layout": "dualstem", "link_mode": "copy"},
    }
    insp = _post_json("/api/inspect", {"config": req_cfg})
    assert insp["ok"] is True
    assert insp["summary"]["included"] == 1

    save_res = _post_json("/api/config/save", {"path": "my_cons.yaml", "config": req_cfg})
    assert save_res["ok"] is True
    load_res = _post_json("/api/config/load", {"path": "my_cons.yaml"})
    assert load_res["ok"] is True
    assert load_res["config"]["dataset_name"] == "HubApiTest"

    start_res = _post_json("/api/run/start", {"config": req_cfg, "dry_run": False})
    assert start_res["ok"] is True

    final_st: dict[str, Any] = {}
    for _ in range(60):
      final_st = _get_json("/api/run/status")
      if final_st.get("status") in ("completed", "failed"):
        break
      time.sleep(0.1)
    assert final_st.get("status") == "completed", final_st
    assert final_st["result"]["status"] == "PASS"

    rep = _get_json(f"/api/report?output_dir={urllib.request.quote(req_cfg['output_dir'])}")
    assert rep["ok"] is True
    assert rep["audit"]["counts"]["included"] == 1
  finally:
    server.shutdown()
    server.server_close()

  # Verify StudioToolExecutor consolidation tools.
  executor = StudioToolExecutor(
      studio_cfg=StudioConfig(workspace_dir=tmp_path, review_workspace_dir=ws_dir)
  )
  t_insp = executor.execute("consolidation_inspect", {"runs": [str(run_dir)]})
  assert t_insp["ok"] is True and t_insp["summary"]["included"] == 1

  t_run = executor.execute(
      "consolidation_run",
      {
          "runs": [str(run_dir)],
          "output_dir": str(tmp_path / "consolidated" / "bridge_out"),
          "dry_run": False,
          "link_mode": "copy",
      },
  )
  assert t_run["ok"] is True and t_run["status"] == "PASS"
  assert t_run["ui_event"]["type"] == "consolidation_completed"

  t_aud = executor.execute("consolidation_get_audit", {})
  assert t_aud["ok"] is True
  assert t_aud["audit"]["counts"]["included"] == 1
