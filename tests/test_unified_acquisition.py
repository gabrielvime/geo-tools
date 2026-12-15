"""Unit and integration tests for unified STAC + XYZ acquisition and Hub."""

from __future__ import annotations

import http.server
import json
import threading
import time
import urllib.parse
import urllib.request
from io import BytesIO
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from PIL import Image
from rasterio.transform import from_bounds
from shapely.geometry import box

import acquire_dataset as cli
from acquisition.hub_server import make_acquisition_hub_handler
from acquisition.presets import ALL_PRESETS, get_acquisition_preset
from acquisition.unified_config import (
    ExecutionConfig,
    InventoryInputConfig,
    OutputOptionsConfig,
    PilotOptionsConfig,
    ProviderTargetConfig,
    UnifiedAcquisitionConfig,
    load_unified_config,
    save_unified_config,
)
from acquisition.unified_engine import (
    inspect_inventory_manifest,
    run_unified_acquisition,
)
from inventory.builder import build_modular_inventory
from inventory.schema import (
    ModularInventoryConfig,
    OrganizationConfig,
    ProjectionConfig,
    SensorAssignmentConfig,
    SourceLayerConfig,
)


def _make_png_tile(color: tuple[int, int, int]) -> bytes:
  buf = BytesIO()
  Image.new("RGB", (256, 256), color=color).save(buf, format="PNG")
  return buf.getvalue()


def _create_inventory_and_local_stac_assets(tmp_path: Path) -> tuple[Path, dict[str, dict]]:
  """Builds a real modular inventory (4 AOIs) and local GeoTIFF assets for mocked STAC."""
  crs = "EPSG:10857"
  base_x, base_y = 1000 * 3840.0, 2000 * 3840.0
  step = 15 * 3840.0

  rows = []
  for i in range(4):
    x0 = base_x + i * step
    rows.append({
        "site_id": f"S_{i:02d}",
        "region": "north" if i < 2 else "south",
        "geometry": box(x0 + 300, base_y + 300, x0 + 1300, base_y + 1300),
    })
  shp = tmp_path / "sites.shp"
  gpd.GeoDataFrame(rows, crs=crs).to_file(shp)

  inv_cfg = ModularInventoryConfig(
      name="test_inv",
      output_dir=tmp_path / "inv_out",
      sources=[SourceLayerConfig(name="sites", path=shp, role="positive", class_label="positive")],
      projection=ProjectionConfig(crs=crs, aoi_mode="grid", cell_size_m=3840.0),
      organization=OrganizationConfig(
          mode="train_val_test",
          enabled_splits=["train", "test"],
          split_ratios={"train": 0.5, "test": 0.5},
          seed=42,
      ),
      sensors=SensorAssignmentConfig(enabled=False),
      config_dir=tmp_path,
  )
  inv_rep = build_modular_inventory(inv_cfg)
  assert inv_rep.manifest_parquet_path is not None

  # Create local GeoTIFFs covering the full extent of all 4 AOIs for mocked STAC item.
  manifest_df = pd.read_parquet(inv_rep.manifest_parquet_path)
  minx = float(manifest_df["minx"].min()) - 5000.0
  miny = float(manifest_df["miny"].min()) - 5000.0
  maxx = float(manifest_df["maxx"].max()) + 5000.0
  maxy = float(manifest_df["maxy"].max()) + 5000.0

  assets_dir = tmp_path / "mock_stac_assets"
  assets_dir.mkdir(parents=True, exist_ok=True)
  h, w = 256, 256
  tf = from_bounds(minx, miny, maxx, maxy, w, h)

  asset_map: dict[str, dict] = {}
  for asset_key, val in (("red", 2500), ("green", 2200), ("blue", 1800), ("nir", 4500), ("scl", 4)):
    p = assets_dir / f"{asset_key}.tif"
    dtype = "uint8" if asset_key == "scl" else "uint16"
    arr = np.full((1, h, w), val, dtype=dtype)
    with rasterio.open(
        p,
        "w",
        driver="GTiff",
        height=h,
        width=w,
        count=1,
        dtype=dtype,
        crs=crs,
        transform=tf,
        nodata=0,
    ) as dst:
      dst.write(arr)
    asset_map[asset_key] = {
        "href": str(p),
        "type": "image/tiff; application=geotiff",
        "raster:bands": [{"scale": 0.0001, "offset": -0.1}] if asset_key != "scl" else [],
    }

  fake_item = {
      "type": "Feature",
      "stac_version": "1.0.0",
      "id": "S2A_MOCK_ITEM_001",
      "collection": "sentinel-2-c1-l2a",
      "properties": {
          "datetime": "2023-08-15T14:00:00Z",
          "eo:cloud_cover": 2.5,
      },
      "assets": asset_map,
  }
  return inv_rep.manifest_parquet_path, {"item": fake_item}


def test_builtin_presets_and_unified_config_yaml_roundtrip(tmp_path: Path) -> None:
  expected = {
      "cbers_inpe",
      "cbers_aws",
      "sentinel2",
      "sentinel2_pc",
      "landsat_aws",
      "landsat_inpe",
      "sentinel1_rtc",
      "cop_dem_30",
      "naip",
      "google_satellite",
      "bing_aerial",
      "osm_standard",
      "esri_world_imagery",
      "carto_positron",
  }
  assert expected <= set(ALL_PRESETS.keys())
  assert get_acquisition_preset("cbers") is not None
  assert get_acquisition_preset("esri") is not None

  manifest_stub = tmp_path / "dummy.parquet"
  manifest_stub.write_bytes(b"")

  cfg = UnifiedAcquisitionConfig(
      name="roundtrip_test",
      output_dir=tmp_path / "runs",
      tile_cache_dir=tmp_path / "cache",
      inventory=InventoryInputConfig(manifest_path=manifest_stub, respect_manifest_sensor=False),
      providers=[
          ProviderTargetConfig.from_preset("cbers_aws", name="cbers_aws", resolution_mode="meters", gsd_m=2.0),
          ProviderTargetConfig.from_preset("esri_world_imagery", name="esri", resolution_mode="pixels", width_px=128, height_px=128, zoom=15),
          ProviderTargetConfig(
              name="my_custom_xyz",
              protocol="xyz",
              sensor_id="custom_xyz",
              xyz_provider="custom",
              url_template="https://tiles.example.com/{z}/{x}/{y}.png",
              zoom=14,
              resolution_mode="pixels",
              width_px=64,
              height_px=64,
          ),
      ],
      pilot=PilotOptionsConfig(enabled=True, max_aois=10),
      output=OutputOptionsConfig(keep_raw=False, generate_previews=True, build_review_workspace=True),
      execution=ExecutionConfig(workers=2, tile_workers=2, resume=True),
      config_dir=tmp_path,
  )
  saved = save_unified_config(cfg, tmp_path / "acq_config.yaml")
  loaded = load_unified_config(saved)
  assert loaded.name == "roundtrip_test"
  assert len(loaded.providers) == 3
  assert loaded.providers[0].cog_mirror_base_url == "https://cbers-pds.s3.amazonaws.com"
  assert loaded.providers[1].resolution_mode == "pixels"
  assert loaded.output.keep_raw is False


def test_unified_stac_and_xyz_pilot_resume_reports_and_review_integration(
    tmp_path: Path,
    monkeypatch,
) -> None:
  manifest_path, stac_bundle = _create_inventory_and_local_stac_assets(tmp_path)

  # Mock STAC search & XYZ tile HTTP requests cleanly (zero network access).
  monkeypatch.setattr(
      "acquisition.unified_engine._search_stac_candidates",
      lambda *a, **kw: [stac_bundle["item"]],
  )
  tile_bytes = _make_png_tile((90, 140, 110))

  class _FakeResp:
    status_code = 200
    content = tile_bytes
    headers: dict[str, str] = {}

  monkeypatch.setattr("webtiles.client.requests.Session.get", lambda *a, **kw: _FakeResp())

  inv_info = inspect_inventory_manifest(manifest_path)
  assert inv_info["unique_aois"] == 4

  cfg = UnifiedAcquisitionConfig(
      name="stac_plus_xyz",
      output_dir=tmp_path / "runs",
      tile_cache_dir=tmp_path / "tile_cache",
      inventory=InventoryInputConfig(manifest_path=manifest_path, respect_manifest_sensor=False),
      providers=[
          ProviderTargetConfig.from_preset(
              "sentinel2",
              name="sentinel2",
              resolution_mode="meters",
              gsd_m=60.0,  # 3840 / 60 = 64x64 px
              bands=["R", "G", "B", "NIR"],
          ),
          ProviderTargetConfig.from_preset(
              "esri_world_imagery",
              name="esri_imagery",
              resolution_mode="pixels",
              width_px=64,
              height_px=64,
              zoom=14,
              output_dtype="uint8",
          ),
      ],
      pilot=PilotOptionsConfig(enabled=True, max_aois=2, seed=42),
      output=OutputOptionsConfig(
          keep_raw=False,
          keep_tile_cache=True,
          generate_previews=True,
          preview_size_px=128,
          build_review_workspace=True,
      ),
      execution=ExecutionConfig(workers=2, tile_workers=2, resume=True),
      config_dir=tmp_path,
  )

  # 1. Run Pilot (2 AOIs x 2 providers = 4 images)
  summary = run_unified_acquisition(cfg, run_id="pilot_001", pilot_override=True)
  assert summary.status == "completed"
  assert summary.planned_images == 4
  assert summary.succeeded == 4
  assert summary.failed == 0
  assert summary.report_json_path is not None and summary.report_json_path.is_file()
  assert summary.report_md_path is not None and summary.report_md_path.is_file()
  assert summary.review_workspace_dir is not None
  assert (summary.review_workspace_dir / "review_app.html").is_file()

  # Verify keep_raw=False cleaned up STAC raw band rasters while keeping STAC JSON archive
  raw_band_tifs = list((summary.run_dir / "raw" / "sentinel").rglob("*.tif")) if (summary.run_dir / "raw" / "sentinel").exists() else []
  assert raw_band_tifs == []
  assert list((summary.run_dir / "raw" / "stac_items").rglob("*.json"))

  # Verify previews, logs, band stats, and report JSON contents
  samples_df = pd.read_csv(summary.run_dir / "metadata" / "samples.csv")
  assert len(samples_df) == 4
  assert set(samples_df["protocol"]) == {"stac", "xyz"}
  assert (samples_df["width_px"] == 64).all()
  assert (summary.run_dir / "metadata" / "bands.csv").is_file()
  assert (summary.run_dir / "metadata" / "audit_log.csv").is_file()
  assert (summary.run_dir / "logs" / "acquisition.log").is_file()
  for rel in samples_df["rgb_preview"].dropna():
    assert (summary.run_dir / str(rel)).is_file()
  s2_rows = samples_df[samples_df["provider_name"] == "sentinel2"]
  for rel in s2_rows["nir_rg_preview"].dropna():
    assert (summary.run_dir / str(rel)).is_file()

  report_data = json.loads(summary.report_json_path.read_text(encoding="utf-8"))
  assert report_data["counts"]["review_pending"] == 4
  assert len(report_data["providers"]) == 2
  assert len(report_data["band_summary"]) >= 7  # 4 bands STAC + 3 bands XYZ

  # 2. Resume on same run_id skips all 4 completed images
  resumed = run_unified_acquisition(cfg, run_id="pilot_001", pilot_override=True, resume_override=True)
  assert resumed.skipped == 4
  assert resumed.succeeded == 4


def test_acquisition_hub_http_live_progress_and_cli(tmp_path: Path, monkeypatch) -> None:
  manifest_path, stac_bundle = _create_inventory_and_local_stac_assets(tmp_path)
  monkeypatch.setattr(
      "acquisition.unified_engine._search_stac_candidates",
      lambda *a, **kw: [stac_bundle["item"]],
  )
  tile_bytes = _make_png_tile((110, 120, 130))

  class _FakeResp:
    status_code = 200
    content = tile_bytes
    headers: dict[str, str] = {}

  monkeypatch.setattr("webtiles.client.requests.Session.get", lambda *a, **kw: _FakeResp())

  # Test CLI commands
  assert cli.main(["list-presets"]) == 0
  starter = tmp_path / "starter_acq.yaml"
  assert cli.main(["init-config", "--output", str(starter)]) == 0
  assert starter.is_file()

  # Launch ephemeral Acquisition Hub HTTP server
  handler = make_acquisition_hub_handler(workspace_dir=tmp_path)
  server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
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
    with urllib.request.urlopen(f"{base}/") as resp:
      assert resp.status == 200
      assert "geo-tools Acquisition Hub" in resp.read().decode("utf-8")

    with urllib.request.urlopen(f"{base}/api/presets") as resp:
      presets = json.loads(resp.read().decode("utf-8"))
      assert presets["ok"] is True
      assert len(presets["presets"]) >= 14

    inv = _post("/api/inspect-inventory", {"path": str(manifest_path)})
    assert inv["ok"] is True and inv["inventory"]["unique_aois"] == 4

    hub_cfg = presets["initial_config"]
    hub_cfg["inventory"]["manifest_path"] = str(manifest_path)
    hub_cfg["inventory"]["respect_manifest_sensor"] = False
    hub_cfg["acquisition"]["output_dir"] = str(tmp_path / "hub_runs")
    hub_cfg["providers"] = [
        ProviderTargetConfig.from_preset(
            "google_satellite",
            name="google_sat",
            resolution_mode="pixels",
            width_px=64,
            height_px=64,
            zoom=14,
        ).to_dict()
    ]
    hub_cfg["pilot"] = {"enabled": True, "max_aois": 2, "seed": 42, "stratify_by": ["split"], "prefer_paired": True}

    plan_res = _post("/api/plan", {"config": hub_cfg, "pilot": True})
    assert plan_res["ok"] is True and plan_res["total_images"] == 2

    saved = _post("/api/config/save", {"path": str(tmp_path / "hub_acq.yaml"), "config": hub_cfg})
    assert saved["ok"] is True
    assert cli.main(["plan", "--config", saved["saved_path"], "--pilot"]) == 0

    started = _post("/api/run/start", {"config": hub_cfg, "pilot": True, "run_id": "hub_job_1"})
    assert started["ok"] is True

    # Poll live status until completed
    final_snap = None
    for _ in range(100):
      with urllib.request.urlopen(f"{base}/api/run/status") as r:
        snap = json.loads(r.read().decode("utf-8"))
      if snap.get("status") in ("completed", "failed", "cancelled"):
        final_snap = snap
        break
      time.sleep(0.1)

    assert final_snap is not None
    assert final_snap["status"] == "completed"
    assert final_snap["succeeded"] == 2
    assert final_snap["percent"] == 100.0
    assert len(final_snap["logs"]) >= 2

    run_dir = final_snap["run_dir"]
    with urllib.request.urlopen(f"{base}/api/run/report?run_dir={urllib.parse.quote(run_dir)}") as r:
      rep_resp = json.loads(r.read().decode("utf-8"))
    assert rep_resp["ok"] is True
    assert rep_resp["review_workspace_dir"] is not None
    assert len(rep_resp["samples"]) == 2

    # Verify preview PNG is served over /files
    prev_rel = rep_resp["samples"][0]["rgb_preview"]
    with urllib.request.urlopen(
        f"{base}/files?run_dir={urllib.parse.quote(run_dir)}&rel={urllib.parse.quote(prev_rel)}"
    ) as r:
      assert r.status == 200
      assert r.headers.get("Content-Type") == "image/png"
  finally:
    server.shutdown()
    server.server_close()
