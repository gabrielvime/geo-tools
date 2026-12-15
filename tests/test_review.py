"""Unit tests for the centralized `geo-tools/review` module."""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

from acquisition.export import build_quality_masks, export_and_verify_attempt
from acquisition.geometry import build_target_grid
from acquisition.pilot import format_sample_id
from acquisition.radiometry import CBERS_BAND_NAMES, SENTINEL_BAND_NAMES
from review.config import (
    AuxiliaryLayerConfig,
    ReviewConfig,
    load_review_config,
    save_default_review_config,
)
from review.ingest import apply_central_review
from review.qgis_launcher import (
    discover_auxiliary_layers,
    resolve_aoi_qgis_files,
    write_qgis_launcher_script,
)
from review.workspace import build_central_review_workspace


def _make_synthetic_run(
    run_dir: Path,
    *,
    sensor: str,
    aoi_id: str,
    class_candidate: str,
    bounds: tuple[float, float, float, float],
) -> tuple[str, str, Path]:
  sid = format_sample_id(sensor, aoi_id)
  aid = f"{sid}_A0001"
  gsd, dim = (2.0, 1920) if sensor == "cbers" else (10.0, 384)
  nbands = 4 if sensor == "cbers" else 6
  bnames = CBERS_BAND_NAMES if sensor == "cbers" else SENTINEL_BAND_NAMES
  unit = "scaled_dn" if sensor == "cbers" else "boa_reflectance"
  grid = build_target_grid(aoi_id, sensor, bounds, gsd_m=gsd, width=dim, height=dim)
  exp = export_and_verify_attempt(
      image_chw_f32=np.full((nbands, dim, dim), 0.25, dtype=np.float32),
      masks=build_quality_masks(np.zeros((dim, dim), dtype=bool), sensor_id=sensor),
      grid=grid,
      band_names=bnames,
      radiometric_unit=unit,
      processed_dir=run_dir / "processed" / sensor / sid / aid,
      quality_dir=run_dir / "quality" / sensor / sid / aid,
  )
  meta_dir = run_dir / "metadata"
  meta_dir.mkdir(parents=True, exist_ok=True)
  (run_dir / "pilot_selection.json").write_text('{"case_coverage": []}', encoding="utf-8")
  row = {
      "sample_id": sid,
      "attempt_id": aid,
      "aoi_id": aoi_id,
      "sensor_id": sensor,
      "split": "train",
      "group_id": "G1",
      "source_type": "both",
      "class_candidate": class_candidate,
      "pair_id": None,
      "is_initial_plan": True,
      "is_effective_attempt": True,
      "stac_item_id": f"ITEM_{sid}",
      "acquisition_datetime": "2025-08-15T14:00:00Z",
      "attempt_status": "review_pending",
      "reason_code": None,
      "grid_pass": True,
      "finite_pass": True,
      "range_pass": True,
      "mask_pass": True,
      "numeric_valid_fraction": 1.0,
      "valid_fraction": None,
      "cloud_fraction": None,
      "shadow_fraction": None,
      "cloud_shadow_fraction": None,
      "atmospheric_review_status": "pending",
      "nodata_fraction": 0.0,
      "nodata_max_distance_m": 0.0,
  }
  pd.DataFrame([row]).to_parquet(meta_dir / "samples.parquet", index=False)
  pd.DataFrame([row]).to_parquet(meta_dir / "attempts.parquet", index=False)
  return sid, aid, exp.image_path


def test_review_config_yaml_roundtrip_and_aux_discovery(tmp_path: Path) -> None:
  aux_dir = tmp_path / "aux_layers"
  aux_dir.mkdir()
  aux_tif = aux_dir / "mining_mined-substance_2025.tif"
  aux_tif.write_bytes(b"fake-tif")

  cfg_yaml = save_default_review_config(
      tmp_path / "review_config.yaml",
      workspace_dir="hub",
      runs=["run_s2", "run_cb"],
      aux_dir="aux_layers",
      sampling_plan_gpkg="",
  )
  cfg = load_review_config(cfg_yaml)
  assert cfg.workspace_dir == (tmp_path / "hub").resolve()
  assert cfg.link_mode == "hardlink"
  assert cfg.organization == "sensor_class_aoi"
  assert cfg.qgis.false_color_bands == (4, 1, 2)
  assert cfg.qgis.contrast_limits == "min_max"
  assert cfg.aux_dir == aux_dir.resolve()
  discovered = discover_auxiliary_layers(cfg)
  assert len(discovered) == 1
  assert discovered[0]["name"] == "MapBiomas Mining 2025"
  assert discovered[0]["opacity"] == 0.5

  # Verify automatic aux_dir discovery when auxiliary_layers is empty.
  cfg_auto = ReviewConfig(workspace_dir=tmp_path / "hub", aux_dir=aux_dir)
  auto_layers = discover_auxiliary_layers(cfg_auto)
  assert len(auto_layers) == 1
  assert Path(auto_layers[0]["path"]) == aux_tif.resolve()


def test_central_multi_run_hub_hardlinks_qgis_launcher_and_apply(tmp_path: Path) -> None:
  bounds = (5_000_000.0, 9_000_000.0, 5_003_840.0, 9_003_840.0)
  run_s2 = tmp_path / "runs" / "full_sentinel_2025"
  run_cb = tmp_path / "runs" / "full_cbers_2025"
  s2_sid, s2_aid, s2_img = _make_synthetic_run(
      run_s2, sensor="sentinel", aoi_id="AOI_HUB_NEG", class_candidate="negative", bounds=bounds
  )
  cb_sid, cb_aid, cb_img = _make_synthetic_run(
      run_cb, sensor="cbers", aoi_id="AOI_HUB_POS", class_candidate="positive", bounds=bounds
  )

  # Seed an existing accepted Sentinel review in the legacy per-run workspace (must be imported & backfilled).
  legacy_ws = run_s2 / "review_workspace"
  legacy_ws.mkdir(parents=True, exist_ok=True)
  (legacy_ws / "human_review.json").write_text(
      json.dumps({
          "run_id": "full_sentinel_2025",
          "review_meta": {"reviewer_id": "tester", "decision": "PENDING", "notes": ""},
          "samples": [{
              "sample_id": s2_sid,
              "decision": "accepted",
              "cloud_status": "clear",
              "candidate_class_review": "confirmed_negative",
              "tags": ["agriculture"],
          }],
      }),
      encoding="utf-8",
  )

  aux_dir = tmp_path / "aux"
  aux_dir.mkdir()
  mb_tif = aux_dir / "mining_mined-substance_2025.tif"
  mb_tif.write_bytes(b"mock-mapbiomas")

  hub_dir = tmp_path / "review_hub"
  cfg = ReviewConfig(
      workspace_dir=hub_dir,
      workspace_id="review_hub",
      runs=[run_s2, run_cb],
      aux_dir=aux_dir,
      auxiliary_layers=[AuxiliaryLayerConfig(name="MapBiomas Mining 2025", path=mb_tif)],
      link_mode="hardlink",
      organization="sensor_class_aoi",
  )

  out_ws = build_central_review_workspace(cfg)
  assert out_ws == hub_dir.resolve()
  assert (hub_dir / "workspace_config.json").is_file()
  assert (hub_dir / "review_app.html").is_file()
  assert (hub_dir / "serve_review.py").is_file()

  # Verify hardlinks share exact same inode as source processed GeoTIFFs (0 duplicated bytes).
  hub_s2_tif = hub_dir / "qgis_aois" / "sentinel" / "negative" / s2_sid / f"{s2_aid}.tif"
  hub_cb_tif = hub_dir / "qgis_aois" / "cbers" / "positive" / cb_sid / f"{cb_aid}.tif"
  assert hub_s2_tif.is_file() and hub_cb_tif.is_file()
  assert os.stat(hub_s2_tif).st_ino == os.stat(s2_img).st_ino
  assert os.stat(hub_cb_tif).st_ino == os.stat(cb_img).st_ino

  # Verify merged human_review.json imported Sentinel's accepted decision & backfilled confidence="high".
  hr = json.loads((hub_dir / "human_review.json").read_text(encoding="utf-8"))
  by_sid = {s["sample_id"]: s for s in hr["samples"]}
  assert set(by_sid.keys()) == {s2_sid, cb_sid}
  assert by_sid[s2_sid]["decision"] == "accepted"
  assert by_sid[s2_sid]["review_confidence"] == "high"
  assert by_sid[s2_sid]["target_visibility"] == "negative"

  # Verify PyQGIS launcher script compiles cleanly and includes False Color + MinMax + aux + basemap.
  cb_files = resolve_aoi_qgis_files(hub_dir, f"qgis_aois/cbers/positive/{cb_sid}", cb_aid)
  assert [p.name for p in cb_files] == [f"{cb_aid}.tif", "cloud_mask.gpkg", "mining_mask.gpkg"]
  launcher_py, layer_names = write_qgis_launcher_script(
      workspace_dir=hub_dir, sample_id=cb_sid, aoi_files=cb_files, cfg=cfg
  )
  src = launcher_py.read_text(encoding="utf-8")
  ast.parse(src)
  assert "QgsMultiBandColorRenderer" in src
  assert "MinMax" in src
  assert "MapBiomas Mining 2025" in layer_names
  assert "Google Satellite Hybrid" in layer_names

  # Mark CBERS sample accepted in the central hub and apply back to both source runs.
  by_sid[cb_sid]["decision"] = "accepted"
  by_sid[cb_sid]["cloud_status"] = "clear"
  by_sid[cb_sid]["candidate_class_review"] = "confirmed_positive"
  by_sid[cb_sid]["review_confidence"] = "medium"
  (hub_dir / "human_review.json").write_text(json.dumps(hr), encoding="utf-8")

  results = apply_central_review(cfg)
  assert len(results) == 2
  s2_meta = pd.read_parquet(run_s2 / "metadata" / "samples.parquet").iloc[0]
  cb_meta = pd.read_parquet(run_cb / "metadata" / "samples.parquet").iloc[0]
  assert s2_meta["attempt_status"] == "accepted"
  assert s2_meta["review_confidence"] == "high"
  assert cb_meta["attempt_status"] == "accepted"
  assert cb_meta["review_confidence"] == "medium"


def test_copy_pair_mining_mask_and_progress_counter(tmp_path: Path) -> None:
  import geopandas as gpd
  from shapely.geometry import box

  from review.server import copy_pair_mining_mask

  bounds = (5_000_000.0, 9_000_000.0, 5_003_840.0, 9_003_840.0)
  run_s2 = tmp_path / "runs" / "full_sentinel_2025"
  run_cb = tmp_path / "runs" / "full_cbers_2025"
  s2_sid, _, _ = _make_synthetic_run(
      run_s2, sensor="sentinel", aoi_id="AOI_PAIR_01", class_candidate="positive", bounds=bounds
  )
  cb_sid, _, _ = _make_synthetic_run(
      run_cb, sensor="cbers", aoi_id="AOI_PAIR_01", class_candidate="positive", bounds=bounds
  )
  # Tag both rows with the same pair_id.
  for rdir in (run_s2, run_cb):
    df = pd.read_parquet(rdir / "metadata" / "samples.parquet")
    df["pair_id"] = "PAIR_0001"
    df["split"] = "test"
    df.to_parquet(rdir / "metadata" / "samples.parquet", index=False)

  hub = tmp_path / "review_hub"
  custom_goals = {
      "sentinel": {"train": {"pos": 224, "neg": 56}, "val": {"pos": 48, "neg": 12}, "test": {"pos": 48, "neg": 12}},
      "cbers": {"train": {"pos": 224, "neg": 56}, "val": {"pos": 48, "neg": 12}, "test": {"pos": 48, "neg": 12}},
  }
  cfg = ReviewConfig(workspace_dir=hub, runs=[run_s2, run_cb], goals=custom_goals)
  build_central_review_workspace(cfg)

  html = (hub / "review_app.html").read_text(encoding="utf-8")
  assert "progressStrip" in html
  assert "copyPairMask(" in html
  assert "PAIR_PARTNER_BY_SID" in html
  assert "computeQueueSets(" in html
  assert "cfgGoalsContainer" in html
  assert "fQueueMode" in html
  assert "fHideRejected" in html
  assert "chkAutoSave" in html
  assert "saveReviewToServer(" in html

  ws_cfg = load_review_config(hub / "workspace_config.json")
  assert ws_cfg.goals == custom_goals

  cb_rel = f"qgis_aois/cbers/positive/{cb_sid}"
  s2_rel = f"qgis_aois/sentinel/positive/{s2_sid}"

  # Empty partner mask returns 400.
  res_empty = copy_pair_mining_mask(hub, source_aoi_folder=cb_rel, target_aoi_folder=s2_rel)
  assert res_empty["ok"] is False and res_empty["status"] == 400

  # Draw 2 mining polygons in CBERS partner mask and copy to Sentinel.
  cb_gpkg = hub / cb_rel / "mining_mask.gpkg"
  gpd.GeoDataFrame(
      [
          {"class_id": 1, "note": "p1", "geometry": box(5_000_500, 9_000_500, 5_001_000, 9_001_000)},
          {"class_id": 1, "note": "p2", "geometry": box(5_001_500, 9_001_500, 5_002_000, 9_002_000)},
      ],
      crs="EPSG:10857",
  ).to_file(cb_gpkg, layer="mining_polygons", driver="GPKG", geometry_type="MultiPolygon")

  res_ok = copy_pair_mining_mask(hub, source_aoi_folder=cb_rel, target_aoi_folder=s2_rel)
  assert res_ok["ok"] is True and res_ok["copied_polygons"] == 2
  s2_gdf = gpd.read_file(hub / s2_rel / "mining_mask.gpkg", layer="mining_polygons")
  assert len(s2_gdf) == 2

  # Second copy without overwrite=True returns 409 confirmation guard.
  res_guard = copy_pair_mining_mask(hub, source_aoi_folder=cb_rel, target_aoi_folder=s2_rel)
  assert res_guard["ok"] is False and res_guard["status"] == 409 and res_guard["needs_confirm"] is True

  # Copy with overwrite=True succeeds cleanly.
  res_force = copy_pair_mining_mask(
      hub, source_aoi_folder=cb_rel, target_aoi_folder=s2_rel, overwrite=True
  )
  assert res_force["ok"] is True and res_force["copied_polygons"] == 2


def test_review_server_authoritative_state_single_upsert_and_stale_protection(
    tmp_path: Path,
) -> None:
  import http.server
  import threading
  import urllib.request

  from review.server import make_review_handler

  hub = tmp_path / "review_hub"
  hub.mkdir(parents=True)
  (hub / "human_review.json").write_text(
      json.dumps({
          "run_id": "test_hub",
          "review_meta": {"reviewer_id": "vime", "decision": "PENDING", "notes": ""},
          "samples": [
              {"sample_id": "S2_001", "decision": "accepted", "cloud_status": "clear"},
              {"sample_id": "S2_002", "decision": "pending", "cloud_status": "undetermined"},
              # Duplicate entry for S2_001 as pending must NOT override accepted on read!
              {"sample_id": "S2_001", "decision": "pending", "cloud_status": "undetermined"},
          ],
      }),
      encoding="utf-8",
  )

  cfg = ReviewConfig(workspace_dir=hub, workspace_id="test_hub")
  server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), make_review_handler(cfg))
  port = server.server_address[1]
  thread = threading.Thread(target=server.serve_forever, daemon=True)
  thread.start()
  base = f"http://127.0.0.1:{port}"

  def _post(path: str, payload: dict) -> dict:
    req = urllib.request.Request(
        f"{base}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req) as r:
      return json.loads(r.read().decode("utf-8"))

  try:
    # 1. GET /api/review-state deduplicates and preserves accepted S2_001.
    with urllib.request.urlopen(f"{base}/api/review-state") as r:
      st = json.loads(r.read().decode("utf-8"))
    assert st["ok"] is True
    assert len(st["review"]["samples"]) == 2
    by_sid = {s["sample_id"]: s for s in st["review"]["samples"]}
    assert by_sid["S2_001"]["decision"] == "accepted"
    assert by_sid["S2_002"]["decision"] == "pending"

    # 2. Atomic single-sample upsert updates ONLY S2_002 without touching S2_001.
    up = _post(
        "/api/review-sample",
        {"sample": {"sample_id": "S2_002", "decision": "accepted", "cloud_status": "clear"}},
    )
    assert up["ok"] is True
    assert up["counts"] == {"total": 2, "accepted": 2, "rejected": 0, "pending": 0}

    # 3. Stale browser full-save with S2_001='pending' (not in explicitly_modified) MUST NOT wipe disk!
    stale = _post(
        "/save-review",
        {
            "run_id": "test_hub",
            "explicitly_modified": [],
            "samples": [
                {"sample_id": "S2_001", "decision": "pending"},
                {"sample_id": "S2_002", "decision": "accepted"},
            ],
        },
    )
    assert stale["ok"] is True
    assert stale["counts"]["accepted"] == 2

    # 4. Explicit revert to pending (sample_id in explicitly_modified) IS respected.
    explicit = _post(
        "/save-review",
        {
            "run_id": "test_hub",
            "explicitly_modified": ["S2_001"],
            "samples": [
                {"sample_id": "S2_001", "decision": "pending"},
                {"sample_id": "S2_002", "decision": "accepted"},
            ],
        },
    )
    assert explicit["ok"] is True
    assert explicit["counts"]["accepted"] == 1
    assert explicit["counts"]["pending"] == 1
  finally:
    server.shutdown()
    server.server_close()
