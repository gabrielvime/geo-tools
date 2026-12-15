"""Unit and integration tests for the modular inventory builder and Hub."""

from __future__ import annotations

import http.server
import json
import threading
import urllib.request
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import pytest
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import Point, box

import build_inventory as cli
from inventory.builder import build_modular_inventory, preview_modular_inventory
from inventory.hub_server import make_inventory_hub_handler
from inventory.inspect import inspect_source_file, list_directory_sources
from inventory.schema import (
    AutofillRuleConfig,
    FeatureFilterConfig,
    MetadataConfig,
    ModularInventoryConfig,
    OrganizationConfig,
    ProjectionConfig,
    SensorAssignmentConfig,
    SensorProfileConfig,
    SourceLayerConfig,
    load_modular_config,
    save_modular_config,
)


def _write_sample_sources(tmp_path: Path) -> dict[str, Path]:
  """Creates synthetic polygon shapefile, point GPKG, raster, boundary, and filter list."""
  crs = "EPSG:10857"
  base_x, base_y = 1000 * 3840.0, 2000 * 3840.0
  step = 15 * 3840.0  # Grid-aligned and well separated so each site maps to 1 unique cell/group.

  # 1. Generic polygons shapefile (10 well-separated polygons, 1 to exclude, 2 sharing ID)
  poly_rows = []
  for i in range(10):
    x0 = base_x + i * step
    y0 = base_y + (i % 3) * step
    poly_rows.append({
        "site_id": f"SITE_{i:02d}",
        "region": "north" if i < 5 else "south",
        "category": "industrial" if i % 2 == 0 else "artisanal",
        "score": float(10 + i),
        "geometry": box(x0 + 200, y0 + 200, x0 + 1200, y0 + 1200),
    })
  # Add a second polygon sharing SITE_00 to verify dissolve.
  poly_rows.append({
      "site_id": "SITE_00",
      "region": "north",
      "category": "industrial",
      "score": 10.0,
      "geometry": box(base_x + 1300, base_y + 200, base_x + 1800, base_y + 1000),
  })
  poly_shp = tmp_path / "sites_polygons.shp"
  gpd.GeoDataFrame(poly_rows, crs=crs).to_file(poly_shp)

  # 2. Exclusion list text file (excludes SITE_09)
  excl_txt = tmp_path / "excluded_sites.txt"
  excl_txt.write_text("SITE_09\n", encoding="utf-8")

  # 3. Point GeoPackage for negative locations (overlaps SITE_01 + 5 standalone points)
  pt_rows = [
      {
          "pt_id": "NEG_OVERRIDE",
          "note": "false_positive",
          "geometry": Point(base_x + step + 500, base_y + step + 500),
      }
  ]
  for j in range(5):
    pt_rows.append({
        "pt_id": f"NEG_{j:02d}",
        "note": "forest",
        "geometry": Point(base_x + j * step + 500, base_y + 5 * step + 500),
    })
  pts_gpkg = tmp_path / "negative_points.gpkg"
  gpd.GeoDataFrame(pt_rows, crs=crs).to_file(
      pts_gpkg, layer="neg_pts", driver="GPKG"
  )

  # 4. Small GeoTIFF raster source (positive pixels at a separate location)
  ras_path = tmp_path / "surface_mask.tif"
  ras_x = base_x + 12 * step
  ras_y = base_y + 2 * step
  arr = np.zeros((20, 20), dtype=np.uint8)
  arr[5:10, 5:10] = 1
  with rasterio.open(
      ras_path,
      "w",
      driver="GTiff",
      height=20,
      width=20,
      count=1,
      dtype="uint8",
      crs=crs,
      transform=from_origin(ras_x, ras_y + 2000, 100.0, 100.0),
      nodata=0,
  ) as dst:
    dst.write(arr, 1)

  # 5. Boundary polygon covering all above sites
  boundary_gpkg = tmp_path / "study_area.gpkg"
  boundary_box = box(base_x - 20_000, base_y - 20_000, base_x + 15 * step, base_y + 8 * step)
  gpd.GeoDataFrame([{"name": "study_area", "geometry": boundary_box}], crs=crs).to_file(
      boundary_gpkg, driver="GPKG"
  )

  return {
      "polygons": poly_shp,
      "excluded_txt": excl_txt,
      "points": pts_gpkg,
      "raster": ras_path,
      "boundary": boundary_gpkg,
  }


def test_source_inspector_and_browser(tmp_path: Path) -> None:
  files = _write_sample_sources(tmp_path)

  poly_info = inspect_source_file(files["polygons"], sample_limit=3)
  assert poly_info["kind"] == "vector"
  assert poly_info["feature_count"] == 11
  assert "Polygon" in poly_info["geometry_types"]
  col_names = [c["name"] for c in poly_info["columns"]]
  assert {"site_id", "region", "category", "score"}.issubset(set(col_names))
  assert len(poly_info["sample_rows"]) == 3

  pt_info = inspect_source_file(files["points"])
  assert pt_info["layers"] == ["neg_pts"]
  assert "Point" in pt_info["geometry_types"]
  assert pt_info["feature_count"] == 6

  ras_info = inspect_source_file(files["raster"])
  assert ras_info["kind"] == "raster"
  assert ras_info["width"] == 20 and ras_info["height"] == 20

  listing = list_directory_sources(tmp_path)
  listed_names = {f["name"] for f in listing["files"]}
  assert {"sites_polygons.shp", "negative_points.gpkg", "surface_mask.tif", "excluded_sites.txt"} <= listed_names


def test_modular_inventory_grid_filters_autofill_splits_and_paired_sensors(
    tmp_path: Path,
) -> None:
  files = _write_sample_sources(tmp_path)
  out_dir = tmp_path / "out_modular"

  cfg = ModularInventoryConfig(
      name="generic_multi_source",
      version="2.0",
      output_dir=out_dir,
      export_formats=["gpkg", "parquet", "csv", "geojson"],
      sources=[
          SourceLayerConfig(
              name="sites",
              path=files["polygons"],
              role="positive",
              class_label="positive",
              priority=10,
              group_by_column="site_id",
              keep_columns=["site_id", "region", "category"],
              column_renames={"region": "macro_region"},
              filters=[
                  FeatureFilterConfig(
                      column="site_id",
                      op="exclude_file",
                      value=str(files["excluded_txt"]),
                      mode="tag_excluded",
                      exclusion_reason="EXCLUDED_LIST",
                  )
              ],
          ),
          SourceLayerConfig(
              name="neg_points",
              path=files["points"],
              role="negative",
              class_label="negative",
              priority=20,
              keep_columns=["pt_id", "note"],
          ),
          SourceLayerConfig(
              name="surface",
              path=files["raster"],
              role="positive",
              class_label="positive",
              priority=10,
          ),
          SourceLayerConfig(
              name="study_boundary",
              path=files["boundary"],
              role="boundary",
          ),
      ],
      projection=ProjectionConfig(
          crs="EPSG:10857",
          aoi_mode="grid",
          cell_size_m=3840.0,
          block_cells_per_side=8,
      ),
      metadata=MetadataConfig(
          carry_source_columns=["site_id", "macro_region", "note"],
          autofill_rules=[
              AutofillRuleConfig(column="area_ha", generator="area_ha"),
              AutofillRuleConfig(column="centroid_lon", generator="centroid_lon"),
              AutofillRuleConfig(column="centroid_lat", generator="centroid_lat"),
              AutofillRuleConfig(column="created_at", generator="created_at_utc"),
              AutofillRuleConfig(column="status", generator="constant", value="ready"),
              AutofillRuleConfig(
                  column="tag", generator="template", value="{class_label}:{split}"
              ),
              AutofillRuleConfig(
                  column="site_or_fallback",
                  generator="copy_column",
                  source_column="site_id",
                  value="NO_SITE",
              ),
          ],
          extra_constants={"project": "dual_stem"},
      ),
      organization=OrganizationConfig(
          mode="train_val_test",
          enabled_splits=["train", "val", "test"],
          split_ratios={"train": 0.6, "val": 0.2, "test": 0.2},
          spatial_group_exclusive=True,
          min_distance_m=2000.0,
          stratify_by="class_label",
          seed=42,
          layer_layout="by_split_and_sensor",
      ),
      sensors=SensorAssignmentConfig(
          enabled=True,
          profiles=[
              SensorProfileConfig(sensor_id="cbers", weight=0.5),
              SensorProfileConfig(sensor_id="sentinel", weight=0.5),
          ],
          strategy="paired_test",
          paired_splits=["test"],
          paired_fraction=1.0,
      ),
      config_dir=tmp_path,
  )

  # YAML round-trip check
  cfg_yaml = save_modular_config(cfg, tmp_path / "modular_config.yaml")
  reloaded = load_modular_config(cfg_yaml)

  report = build_modular_inventory(reloaded)
  # 9 non-excluded sites (SITE_01 overridden by neg_points -> 8 pos) + 1 raster pos = 9 pos, 6 neg = 15 AOIs
  assert report.total_aois == 15
  assert report.counts_by_class == {"negative": 6, "positive": 9}
  assert report.output_gpkg_path is not None and report.output_gpkg_path.is_file()
  assert report.manifest_parquet_path is not None and report.manifest_parquet_path.is_file()
  assert report.manifest_csv_path is not None and report.manifest_csv_path.is_file()
  assert (out_dir / "inventory_aois.geojson").is_file()

  # Verify GPKG layers include unified, manifest, split slices, sensor slices, and tagged source
  layer_names = {str(r[0]) for r in pyogrio.list_layers(report.output_gpkg_path)}
  assert {"aois", "acquisition_manifest", "split_train", "sensor_cbers", "sensor_sentinel", "source_sites"} <= layer_names

  # Verify excluded feature stayed tagged in source_sites layer
  src_sites = gpd.read_file(report.output_gpkg_path, layer="source_sites")
  assert len(src_sites) == 10  # dissolved from 11 features
  assert (src_sites.loc[src_sites["site_id"] == "SITE_09", "selection_status"] == "excluded").all()

  # Verify manifest invariants: zero spatial group leakage + paired test across CBERS & Sentinel
  manifest = pd.read_csv(report.manifest_csv_path)
  assert {"area_ha", "centroid_lon", "centroid_lat", "created_at", "status", "tag", "site_or_fallback", "project"} <= set(manifest.columns)
  assert (manifest["status"] == "ready").all()
  assert (manifest["project"] == "dual_stem").all()

  group_splits = manifest.groupby("group_id")["split"].nunique()
  assert (group_splits == 1).all()

  test_rows = manifest[manifest["split"] == "test"]
  assert len(test_rows) > 0
  assert test_rows["is_paired"].all()
  for pid, grp in test_rows.groupby("pair_id"):
    assert set(grp["sensor_id"]) == {"cbers", "sentinel"}, f"Incomplete pair {pid}"

  # Verify negative override provenance
  aois = gpd.read_file(report.output_gpkg_path, layer="aois")
  reclassified = aois[aois["reclassified_from"].notna()]
  assert len(reclassified) == 1
  assert reclassified.iloc[0]["class_label"] == "negative"
  assert reclassified.iloc[0]["reclassified_from"] == "positive"


def test_single_and_custom_column_organization_and_direct_geometry_mode(
    tmp_path: Path,
) -> None:
  files = _write_sample_sources(tmp_path)

  # 1. Single split + direct geometry + WGS84 projection + no sensors
  cfg_single = ModularInventoryConfig(
      name="single_direct",
      output_dir=tmp_path / "out_single",
      sources=[
          SourceLayerConfig(name="pts", path=files["points"], role="negative", class_label="negative"),
      ],
      projection=ProjectionConfig(
          crs="EPSG:4326",
          aoi_mode="direct_geometry",
          point_buffer_m=0.01,
          id_prefix="PT",
      ),
      organization=OrganizationConfig(mode="single", enabled_splits=["all"]),
      sensors=SensorAssignmentConfig(enabled=False),
      config_dir=tmp_path,
  )
  rep_single = build_modular_inventory(cfg_single)
  assert rep_single.total_aois == 6
  assert rep_single.counts_by_split == {"all": 6}
  assert rep_single.counts_by_sensor == {"unassigned": 6}

  # 2. Custom split by attribute column + duplicate_all with custom sensor
  cfg_custom = ModularInventoryConfig(
      name="custom_by_col",
      output_dir=tmp_path / "out_custom",
      sources=[
          SourceLayerConfig(
              name="sites",
              path=files["polygons"],
              role="positive",
              class_label="positive",
              group_by_column="site_id",
          ),
      ],
      projection=ProjectionConfig(crs="EPSG:10857", aoi_mode="bounding_box", point_buffer_m=1000.0),
      metadata=MetadataConfig(carry_all_source_columns=True),
      organization=OrganizationConfig(mode="custom", split_by_column="region"),
      sensors=SensorAssignmentConfig(
          enabled=True,
          profiles=[
              SensorProfileConfig(sensor_id="cbers"),
              SensorProfileConfig(sensor_id="my_custom_sat", display_name="CustomSat", resolution_m=5.0),
          ],
          strategy="duplicate_all",
      ),
      config_dir=tmp_path,
  )
  rep_custom = build_modular_inventory(cfg_custom)
  assert rep_custom.counts_by_split == {"north": 5, "south": 5}
  assert rep_custom.total_manifest_rows == 20
  assert rep_custom.counts_by_sensor == {"cbers": 10, "my_custom_sat": 10}


def test_inventory_hub_http_endpoints_and_cli(tmp_path: Path) -> None:
  files = _write_sample_sources(tmp_path)

  # Test CLI init-config & inspect
  init_yaml = tmp_path / "starter.yaml"
  assert cli.main(["init-config", "--output", str(init_yaml)]) == 0
  assert init_yaml.is_file()
  assert cli.main(["inspect", str(files["polygons"])]) == 0

  # Start ephemeral Inventory Hub HTTP server in background thread
  handler = make_inventory_hub_handler(workspace_dir=tmp_path)
  server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
  port = server.server_address[1]
  thread = threading.Thread(target=server.serve_forever, daemon=True)
  thread.start()

  base_url = f"http://127.0.0.1:{port}"
  try:
    with urllib.request.urlopen(f"{base_url}/") as resp:
      html = resp.read().decode("utf-8")
      assert resp.status == 200
      assert "geo-tools Inventory Hub" in html

    with urllib.request.urlopen(f"{base_url}/api/presets") as resp:
      presets = json.loads(resp.read().decode("utf-8"))
      assert presets["ok"] is True
      sensor_ids = {s["sensor_id"] for s in presets["sensors"]}
      assert {"cbers", "sentinel"} <= sensor_ids

    with urllib.request.urlopen(f"{base_url}/api/browse?dir={tmp_path}") as resp:
      browse = json.loads(resp.read().decode("utf-8"))
      assert browse["ok"] is True
      assert any(f["name"] == "sites_polygons.shp" for f in browse["files"])

    def _post(path: str, payload: dict) -> dict:
      req = urllib.request.Request(
          f"{base_url}{path}",
          data=json.dumps(payload).encode("utf-8"),
          headers={"Content-Type": "application/json"},
          method="POST",
      )
      with urllib.request.urlopen(req) as r:
        return json.loads(r.read().decode("utf-8"))

    inspected = _post("/api/inspect", {"path": str(files["polygons"])})
    assert inspected["ok"] is True
    assert inspected["source"]["feature_count"] == 11

    hub_cfg = presets["initial_config"]
    hub_cfg["sources"] = [
        {
            "name": "sites",
            "path": str(files["polygons"]),
            "role": "positive",
            "class_label": "positive",
            "priority": 10,
            "group_by_column": "site_id",
        }
    ]
    hub_cfg["inventory"]["output_dir"] = str(tmp_path / "hub_built")

    saved = _post("/api/config/save", {"path": str(tmp_path / "saved_hub.yaml"), "config": hub_cfg})
    assert saved["ok"] is True and Path(saved["saved_path"]).is_file()

    loaded = _post("/api/config/load", {"path": saved["saved_path"]})
    assert loaded["ok"] is True and len(loaded["config"]["sources"]) == 1

    prev = _post("/api/preview", {"config": hub_cfg})
    assert prev["ok"] is True
    assert prev["total_aois"] == 10
    assert len(prev["map_points"]) == 10

    built = _post("/api/build", {"config": hub_cfg})
    assert built["ok"] is True
    assert Path(built["report"]["output_gpkg_path"]).is_file()
    main_json = Path(built["report"]["output_dir"]) / "inventory_main.json"
    assert main_json.is_file()

    # Verify /api/inventory-main/load & /api/inventory-main/scan return full statistics + map points
    loaded_main = _post("/api/inventory-main/load", {"path": str(main_json), "refresh": True})
    assert loaded_main["ok"] is True
    assert loaded_main["total_aois"] == 10
    assert len(loaded_main["map_points"]) == 10
    assert len(loaded_main["files"]["core"]) >= 3
    assert len(loaded_main["layers"]) >= 1

    scanned_main = _post("/api/inventory-main/scan", {"directory": built["report"]["output_dir"]})
    assert scanned_main["ok"] is True
    assert scanned_main["total_aois"] == 10

    # Also verify CLI `build` and `index` run cleanly
    assert cli.main(["build", "--config", saved["saved_path"]]) == 0
    assert cli.main(["index", "--dir", built["report"]["output_dir"]]) == 0
  finally:
    server.shutdown()
    server.server_close()
