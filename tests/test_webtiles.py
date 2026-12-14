"""Unit and integration tests for `geo-tools/webtiles` (Google, Bing, OSM, custom)."""

from __future__ import annotations

import ast
import json
from io import BytesIO
from pathlib import Path

import geopandas as gpd
import mercantile
import numpy as np
import pandas as pd
import rasterio
from PIL import Image
from shapely.geometry import box

from review.config import ReviewConfig
from review.qgis_launcher import resolve_aoi_qgis_files, write_qgis_launcher_script
from review.workspace import build_central_review_workspace
from webtiles.config import (
    WebTileDatasetConfig,
    WebTileExportConfig,
    WebTileGridConfig,
    WebTileInventoryConfig,
    WebTileProviderConfig,
    load_webtiles_config,
    save_default_webtiles_config,
)
from webtiles.pipeline import run_webtiles_pipeline
from webtiles.planner import plan_webtiles_manifest
from webtiles.providers import (
    build_tile_url,
    compute_auto_zoom,
    list_builtin_providers,
    resolve_provider_spec,
)


def _make_png_tile(color: tuple[int, int, int]) -> bytes:
  buf = BytesIO()
  Image.new("RGB", (256, 256), color=color).save(buf, format="PNG")
  return buf.getvalue()


def test_builtin_providers_urls_quadkey_osm_and_custom() -> None:
  specs = list_builtin_providers()
  ids = {s.provider_id for s in specs}
  assert {"google", "bing", "osm"}.issubset(ids)

  g = resolve_provider_spec("google", style="satellite")
  g_url = build_tile_url(g, 100, 200, 10)
  assert g_url == "https://mt0.google.com/vt/lyrs=s&x=100&y=200&z=10"

  b = resolve_provider_spec("bing", style="aerial")
  qk = mercantile.quadkey(100, 201, 10)
  b_url = build_tile_url(b, 100, 201, 10)
  assert f"a{qk}.jpeg" in b_url
  assert "ecn.t1.tiles.virtualearth.net" in b_url

  o = resolve_provider_spec("openstreetmap")
  assert o.provider_id == "osm"
  assert o.default_rps <= 2.0
  assert build_tile_url(o, 10, 20, 5) == "https://tile.openstreetmap.org/5/10/20.png"

  custom = resolve_provider_spec(
      "my_tiles",
      url_template="https://tiles.example.org/{s}/{z}/{x}/{y}.png?key={api_key}",
      subdomains=("a", "b"),
  )
  assert build_tile_url(custom, 3, 4, 12, api_key="XYZ") == (
      "https://tiles.example.org/b/12/3/4.png?key=XYZ"
  )

  # Auto-zoom around equator for 2 m GSD should select zoom 17 (~1.19 m/px).
  assert compute_auto_zoom(2.0, 0.0, max_zoom=19) == 17


def test_webtiles_config_yaml_roundtrip_and_inventory_planning(tmp_path: Path) -> None:
  inv_gpkg = tmp_path / "inventory.gpkg"
  pos_gdf = gpd.GeoDataFrame(
      [
          {"aoi_id": f"AOI_P{i}", "block_id": f"BLK_{i}", "geometry": box(5_000_000 + i * 4000, 9_000_000, 5_003_840 + i * 4000, 9_003_840)}
          for i in range(6)
      ],
      crs="EPSG:10857",
  )
  neg_gdf = gpd.GeoDataFrame(
      [
          {"aoi_id": f"AOI_N{i}", "block_id": f"BLK_N{i}", "geometry": box(5_100_000 + i * 4000, 9_000_000, 5_103_840 + i * 4000, 9_003_840)}
          for i in range(4)
      ],
      crs="EPSG:10857",
  )
  pos_gdf.to_file(inv_gpkg, layer="aoi_candidates", driver="GPKG")
  neg_gdf.to_file(inv_gpkg, layer="aoi_negatives", driver="GPKG")

  cfg_path = save_default_webtiles_config(
      tmp_path / "webtiles_config.yaml",
      inventory_gpkg="inventory.gpkg",
      sampling_plan_gpkg=None,
      output_dir="runs",
      tile_cache_dir="cache",
  )
  cfg = load_webtiles_config(cfg_path)
  assert len(cfg.enabled_providers()) == 3
  assert [p.provider_id for p in cfg.enabled_providers()] == ["google", "bing", "osm"]

  planned = plan_webtiles_manifest(cfg)
  df = planned.manifest_df
  assert len(df) == 10 * 3  # 10 AOIs x 3 providers
  assert set(df["sensor_id"]) == {"google", "bing", "osm"}
  assert set(df["class_candidate"]) == {"positive", "negative"}

  # Verify group-exclusive splits (no block_id appears in more than one split).
  splits_per_group = df.groupby("group_id")["split"].nunique()
  assert (splits_per_group == 1).all()


def test_webtiles_end_to_end_pipeline_cache_resume_and_review_integration(
    tmp_path: Path, monkeypatch
) -> None:
  # Build a small 2-AOI inventory (1 positive, 1 negative) in EPSG:10857.
  inv_gpkg = tmp_path / "inventory.gpkg"
  pos_gdf = gpd.GeoDataFrame(
      [{"aoi_id": "AOI_WT_POS", "block_id": "B1", "geometry": box(5_000_000, 9_000_000, 5_003_840, 9_003_840)}],
      crs="EPSG:10857",
  )
  neg_gdf = gpd.GeoDataFrame(
      [{"aoi_id": "AOI_WT_NEG", "block_id": "B2", "geometry": box(5_010_000, 9_000_000, 5_013_840, 9_003_840)}],
      crs="EPSG:10857",
  )
  pos_gdf.to_file(inv_gpkg, layer="aoi_candidates", driver="GPKG")
  neg_gdf.to_file(inv_gpkg, layer="aoi_negatives", driver="GPKG")

  google_bytes = _make_png_tile((200, 40, 40))
  bing_bytes = _make_png_tile((40, 180, 40))
  osm_bytes = _make_png_tile((40, 80, 220))
  http_calls = {"count": 0}

  class _FakeResp:
    def __init__(self, body: bytes):
      self.status_code = 200
      self.content = body
      self.headers: dict[str, str] = {}

  def _fake_get(self, url: str, headers=None, timeout=None):  # pylint: disable=unused-argument
    http_calls["count"] += 1
    if "google.com" in url:
      return _FakeResp(google_bytes)
    if "virtualearth.net" in url:
      return _FakeResp(bing_bytes)
    return _FakeResp(osm_bytes)

  monkeypatch.setattr("webtiles.client.requests.Session.get", _fake_get)

  cache_dir = tmp_path / "tile_cache"
  cfg = WebTileDatasetConfig(
      dataset_name="Test-WebTiles",
      output_dir=tmp_path / "runs",
      tile_cache_dir=cache_dir,
      providers=[
          WebTileProviderConfig(provider_id="google", style="satellite", zoom=13, requests_per_second=1000.0),
          WebTileProviderConfig(provider_id="bing", style="aerial", zoom=13, requests_per_second=1000.0),
          WebTileProviderConfig(provider_id="osm", style="standard", zoom=13, requests_per_second=1000.0),
      ],
      inventory=WebTileInventoryConfig(inventory_gpkg=inv_gpkg, seed=42),
      grid=WebTileGridConfig(crs="EPSG:10857", width_px=128, height_px=128, resampling="bilinear"),
      export=WebTileExportConfig(dtype="float32", build_review_workspace=True),
      workers=2,
      tile_workers=2,
      resume=True,
  )

  summary = run_webtiles_pipeline(cfg, run_id="wt_run_01")
  assert summary.planned_images == 6
  assert summary.review_pending == 6
  assert summary.failed == 0
  assert summary.summary_json_path.is_file()
  assert summary.summary_md_path.is_file()
  assert summary.manifest_csv_path.is_file()
  first_http_calls = http_calls["count"]
  assert first_http_calls > 0

  # Verify exported GeoTIFF properties (3 RGB bands, float32 [0, 1], EPSG:10857).
  samples_df = pd.read_parquet(summary.run_dir / "metadata" / "samples.parquet")
  assert len(samples_df) == 6
  assert set(samples_df["sensor_id"]) == {"google", "bing", "osm"}
  g_row = samples_df[samples_df["sample_id"] == "GOOGLE_AOI_WT_POS"].iloc[0]
  img_path = summary.run_dir / g_row["image_path"]
  with rasterio.open(img_path) as src:
    assert src.count == 3
    assert src.width == 128 and src.height == 128
    assert src.crs.to_epsg() == 10857
    assert src.descriptions == ("R", "G", "B")
    arr = src.read()
    assert arr.dtype == np.float32
    assert np.isfinite(arr).all()
    assert float(arr[0].mean()) > 0.7  # Red channel from Google mock tile

  # Second run with same run_id & resume=True must perform ZERO HTTP requests.
  summary_resume = run_webtiles_pipeline(cfg, run_id="wt_run_01", resume=True)
  assert summary_resume.review_pending == 6
  assert http_calls["count"] == first_http_calls

  # New run_id sharing tile_cache_dir must ALSO hit 100% cache (ZERO new HTTP calls!).
  summary_cached = run_webtiles_pipeline(cfg, run_id="wt_run_02", resume=False)
  assert summary_cached.review_pending == 6
  assert http_calls["count"] == first_http_calls

  # Verify review_workspace & centralized review hub work natively with Google/Bing/OSM!
  assert (summary.run_dir / "review_workspace" / "review_app.html").is_file()
  hub_dir = tmp_path / "central_hub"
  hub_cfg = ReviewConfig(workspace_dir=hub_dir, runs=[summary.run_dir])
  build_central_review_workspace(hub_cfg)
  hub_html = (hub_dir / "review_app.html").read_text(encoding="utf-8")
  assert '"google"' in hub_html and '"bing"' in hub_html and '"osm"' in hub_html

  # Verify QGIS launcher handles 3-band RGB GeoTIFF cleanly.
  g_files = resolve_aoi_qgis_files(hub_dir, "qgis_aois/google/positive/GOOGLE_AOI_WT_POS", "GOOGLE_AOI_WT_POS_A0001")
  assert len(g_files) == 3
  launcher_py, _ = write_qgis_launcher_script(
      workspace_dir=hub_dir, sample_id="GOOGLE_AOI_WT_POS", aoi_files=g_files, cfg=hub_cfg
  )
  src_py = launcher_py.read_text(encoding="utf-8")
  ast.parse(src_py)
  assert "QgsMultiBandColorRenderer(provider, 1, 2, 3)" in src_py


def test_legacy_imagery_web_tiles_supports_google_bing_osm(tmp_path: Path, monkeypatch) -> None:
  from imagery import web_tiles

  tile_bytes = _make_png_tile((120, 140, 160))

  class _FakeResp:
    status_code = 200
    content = tile_bytes
    headers: dict[str, str] = {}

  monkeypatch.setattr("webtiles.client.requests.Session.get", lambda *a, **kw: _FakeResp())
  gdf = gpd.GeoDataFrame(
      [{"geometry": box(-6_500_000, -900_000, -6_498_000, -898_000)}],
      crs="EPSG:3857",
  )
  for src in ("google", "bing", "osm"):
    files = web_tiles.fetch_web_tiles(
        gdf,
        f"test_{src}",
        src,
        output_dir=tmp_path / src,
        zoom=14,
        resolution=128,
        draw_polygon=False,
    )
    assert len(files) >= 1
    assert files[0].is_file()
    with rasterio.open(files[0]) as ds:
      assert ds.count == 3 and ds.width == 128 and ds.height == 128
