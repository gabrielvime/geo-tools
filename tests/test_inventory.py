"""Unit and integration tests for the geographic inventory package."""

from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import rasterio
from rasterio.transform import from_origin
from shapely.geometry import Point, Polygon, box

from inventory.aoi import (
    SOURCE_TYPE_BOTH,
    SOURCE_TYPE_MAPPED_SURFACE,
    SOURCE_TYPE_PROCESS,
    build_aoi_candidates,
    classify_source_type,
    extract_mining_raster_cells,
    extract_process_cells,
)
from inventory.config import load_inventory_config
from inventory.grid import VirtualQuadtreeGrid
from inventory.negatives import (
    SOURCE_TYPE_MANUAL_NEGATIVE_POINT,
    build_negative_aois,
    extract_negative_cells,
    load_negative_points,
    reconcile_positive_cells_with_negatives,
    validate_negative_aois,
)
from inventory.pipeline import build_inventory
from inventory.processes import (
    EXCLUSION_REASON_FLUVIAL_ONLY,
    SELECTION_STATUS_CANDIDATE,
    SELECTION_STATUS_EXCLUDED,
    TERRAIN_TYPE_FLUVIAL_ONLY,
    TERRAIN_TYPE_UNCERTAIN,
    consolidate_processes,
)
from inventory.validation import InventoryValidationError, validate_inventory


def test_virtual_quadtree_hierarchy_matches_specification_example() -> None:
  """Verifies L0..L6 reconstruction against the Section 7.4 spec example."""
  grid = VirtualQuadtreeGrid()
  assert grid.nominal_area_m2 == pytest.approx(14_745_600.0)
  assert grid.nominal_area_km2 == pytest.approx(14.7456)
  assert grid.nominal_area_ha == pytest.approx(1474.56)

  aoi_id = grid.format_aoi_id(2714, 1386)
  assert aoi_id == "AOI_R002714_C001386"
  assert grid.parse_aoi_id(aoi_id) == (2714, 1386)

  hierarchy = grid.reconstruct_hierarchy(2714, 1386)
  assert hierarchy == {
      0: (42, 21),
      1: (84, 43),
      2: (169, 86),
      3: (339, 173),
      4: (678, 346),
      5: (1357, 693),
      6: (2714, 1386),
  }
  assert grid.verify_hierarchy_containment(2714, 1386)


def test_grid_rejects_invalid_parameters() -> None:
  """Ensures invalid grid parameters or negative AOI indices raise ValueError."""
  with pytest.raises(ValueError):
    VirtualQuadtreeGrid(overlap_m=10.0)
  with pytest.raises(ValueError):
    VirtualQuadtreeGrid(final_size_m=4000.0)
  with pytest.raises(ValueError):
    VirtualQuadtreeGrid.format_aoi_id(-1, 10)


def test_consolidate_processes_groups_repairs_and_tags_fluvial() -> None:
  """Tests grouping, bowtie geometry repair, area_miner nulls, and fluvial tags."""
  grid = VirtualQuadtreeGrid()
  c0_x, c0_y, _, _ = grid.cell_bounds(2700, 1300)

  # Self-intersecting bowtie polygon to verify automatic geometry repair.
  bowtie = Polygon([
      (c0_x + 100, c0_y + 100),
      (c0_x + 300, c0_y + 300),
      (c0_x + 300, c0_y + 100),
      (c0_x + 100, c0_y + 300),
      (c0_x + 100, c0_y + 100),
  ])

  raw_gdf = gpd.GeoDataFrame(
      [
          {
              "id": 200,
              "processo": "100/2020",
              "ano": 2020,
              "fase": "LAVRA GARIMPEIRA",
              "substancia": "OURO",
              "uf": "PA",
              "municipios": "Itaituba/PA",
              "biomas": "Amazônia",
              "area_miner": 10.5,
              "geometry": box(c0_x + 500, c0_y + 500, c0_x + 900, c0_y + 900),
          },
          {
              "id": 100,
              "processo": "100/2020",
              "ano": 2020,
              "fase": "LAVRA GARIMPEIRA",
              "substancia": "OURO",
              "uf": "PA",
              "municipios": "Itaituba/PA",
              "biomas": "Amazônia",
              "area_miner": 2.0,
              "geometry": box(c0_x + 1000, c0_y + 500, c0_x + 1200, c0_y + 700),
          },
          {
              "id": 300,
              "processo": "200/2021",
              "ano": 2021,
              "fase": "LAVRA GARIMPEIRA",
              "substancia": "OURO",
              "uf": "MT",
              "municipios": "Peixoto de Azevedo/MT",
              "biomas": "Amazônia",
              "area_miner": np.nan,
              "geometry": bowtie,
          },
          {
              "id": 400,
              "processo": "300/2019",
              "ano": 2019,
              "fase": "LAVRA GARIMPEIRA",
              "substancia": "OURO",
              "uf": "PA",
              "municipios": "Jacareacanga/PA",
              "biomas": "Amazônia",
              "area_miner": 5.0,
              "geometry": box(c0_x + 2000, c0_y + 2000, c0_x + 2500, c0_y + 2500),
          },
      ],
      crs=grid.crs,
  )

  consolidated, summary = consolidate_processes(
      raw_gdf,
      fluvial_process_ids={"300/2019"},
      target_crs=grid.crs,
  )

  assert summary.raw_feature_count == 4
  assert summary.unique_process_count == 3
  assert summary.repaired_geometry_count == 1
  assert summary.excluded_fluvial_count == 1
  assert summary.candidate_process_count == 2
  assert consolidated.geometry.is_valid.all()

  row_100 = consolidated[consolidated["process_id"] == "100/2020"].iloc[0]
  assert json.loads(row_100["source_ids"]) == [100, 200]
  assert row_100["source_feature_count"] == 2
  assert row_100["area_miner_available"] == 2
  assert row_100["selection_status"] == SELECTION_STATUS_CANDIDATE
  assert row_100["terrain_type"] == TERRAIN_TYPE_UNCERTAIN
  assert pd.isna(row_100["exclusion_reason"])
  assert "Consolidated from 2 source features" in row_100["review_note"]

  row_200 = consolidated[consolidated["process_id"] == "200/2021"].iloc[0]
  assert row_200["area_miner_available"] == 0
  assert "Missing area_miner" in row_200["review_note"]

  row_300 = consolidated[consolidated["process_id"] == "300/2019"].iloc[0]
  assert row_300["terrain_type"] == TERRAIN_TYPE_FLUVIAL_ONLY
  assert row_300["selection_status"] == SELECTION_STATUS_EXCLUDED
  assert row_300["exclusion_reason"] == EXCLUSION_REASON_FLUVIAL_ONLY


def test_edge_only_contact_is_rejected_and_fluvial_ignored() -> None:
  """Verifies boundary-only touches do not select adjacent AOI cells."""
  grid = VirtualQuadtreeGrid()
  xmin, ymin, xmax, ymax = grid.cell_bounds(2700, 1300)
  fluvial_xmin, fluvial_ymin, fluvial_xmax, fluvial_ymax = grid.cell_bounds(
      2705, 1305
  )

  # Polygon fills exactly cell (2700, 1300) and touches all 8 neighboring
  # cells only along edges/corners (zero overlap area with neighbors).
  exact_cell_poly = box(xmin, ymin, xmax, ymax)
  fluvial_poly = box(
      fluvial_xmin + 100,
      fluvial_ymin + 100,
      fluvial_xmax - 100,
      fluvial_ymax - 100,
  )

  processes_gdf = gpd.GeoDataFrame(
      [
          {
              "process_id": "cand_1",
              "selection_status": SELECTION_STATUS_CANDIDATE,
              "geometry": exact_cell_poly,
          },
          {
              "process_id": "fluv_1",
              "selection_status": SELECTION_STATUS_EXCLUDED,
              "geometry": fluvial_poly,
          },
      ],
      crs=grid.crs,
  )

  biome_geom = box(xmin - 50_000, ymin - 50_000, fluvial_xmax + 50_000, fluvial_ymax + 50_000)
  selected = extract_process_cells(processes_gdf, biome_geom, grid)

  assert selected == {(2700, 1300)}


def test_raster_block_extraction_respects_biome_and_keeps_square_aois(
    tmp_path: Path,
) -> None:
  """Tests block-wise raster extraction and provenance classification."""
  grid = VirtualQuadtreeGrid()
  x0, y0, x1, y1 = grid.cell_bounds(2700, 1300)
  x2 = x1 + grid.final_size_m  # Adjacent cell (2700, 1301)

  # Create a synthetic 2-cell wide raster in EPSG:10857 with 30m pixels.
  pixel_size = 30.0
  width = int((2 * grid.final_size_m) / pixel_size)
  height = int(grid.final_size_m / pixel_size)
  raster_path = tmp_path / "mining_test.tif"

  data = np.zeros((height, width), dtype=np.uint8)
  # Positive mining pixels inside cell (2700, 1300)
  data[10:20, 10:20] = 255
  # Positive mining pixels inside cell (2700, 1301), outside biome clip
  data[10:20, width - 20 : width - 10] = 255

  transform = from_origin(x0, y1, pixel_size, pixel_size)
  with rasterio.open(
      raster_path,
      "w",
      driver="GTiff",
      height=height,
      width=width,
      count=1,
      dtype="uint8",
      crs=grid.crs,
      transform=transform,
      nodata=0,
      tiled=True,
      blockxsize=64,
      blockysize=64,
  ) as dst:
    dst.write(data, 1)

  # Biome covers only half of cell (2700, 1300) — includes the mining pixels in
  # (2700, 1300) while excluding the pixels in (2700, 1301).
  biome_geom = box(x0, y0, x0 + 1500.0, y1)
  mapped_cells = extract_mining_raster_cells(raster_path, biome_geom, grid)
  assert mapped_cells == {(2700, 1300)}

  # AOI geometry remains unclipped 3,840 x 3,840 m square.
  aoi_gdf = build_aoi_candidates(
      process_cells={(2700, 1300), (2701, 1300)},
      mapped_surface_cells=mapped_cells,
      grid=grid,
  )
  assert len(aoi_gdf) == 2
  by_id = aoi_gdf.set_index("aoi_id")
  assert by_id.loc["AOI_R002700_C001300", "source_type"] == SOURCE_TYPE_BOTH
  assert by_id.loc["AOI_R002701_C001300", "source_type"] == SOURCE_TYPE_PROCESS
  assert by_id.loc["AOI_R002700_C001300", "geometry"].area == pytest.approx(
      grid.nominal_area_m2
  )
  assert classify_source_type(False, True) == SOURCE_TYPE_MAPPED_SURFACE


def test_validation_catches_overlap_and_bad_provenance() -> None:
  """Verifies pre-export validation blocks corrupted inventories."""
  grid = VirtualQuadtreeGrid()
  x0, y0, x1, y1 = grid.cell_bounds(2700, 1300)

  processes_gdf = gpd.GeoDataFrame(
      [
          {
              "process_id": "p1",
              "terrain_type": TERRAIN_TYPE_UNCERTAIN,
              "selection_status": SELECTION_STATUS_CANDIDATE,
              "exclusion_reason": None,
              "geometry": box(x0 + 100, y0 + 100, x0 + 500, y0 + 500),
          },
          {
              "process_id": "f1",
              "terrain_type": TERRAIN_TYPE_FLUVIAL_ONLY,
              "selection_status": SELECTION_STATUS_EXCLUDED,
              "exclusion_reason": EXCLUSION_REASON_FLUVIAL_ONLY,
              "geometry": box(x0 + 600, y0 + 600, x0 + 800, y0 + 800),
          },
      ],
      crs=grid.crs,
  )

  # Valid AOI layer passes all 11 checks.
  valid_aoi = build_aoi_candidates({(2700, 1300)}, set(), grid)
  report = validate_inventory(
      processes_gdf,
      valid_aoi,
      grid,
      candidate_process_cells={(2700, 1300)},
      mapped_surface_cells=set(),
      fluvial_process_ids={"f1"},
  )
  assert report.passed

  # Corrupt provenance must raise InventoryValidationError.
  bad_aoi = valid_aoi.copy()
  bad_aoi["source_type"] = SOURCE_TYPE_BOTH
  with pytest.raises(InventoryValidationError) as exc_info:
    validate_inventory(
        processes_gdf,
        bad_aoi,
        grid,
        candidate_process_cells={(2700, 1300)},
        mapped_surface_cells=set(),
        fluvial_process_ids={"f1"},
    )
  failed_names = {c.name for c in exc_info.value.report.failed_checks()}
  assert "provenance_identification" in failed_names

  # Overlapping AOI geometries must raise InventoryValidationError.
  overlap_aoi = gpd.GeoDataFrame(
      [
          {
              "aoi_id": grid.format_aoi_id(2700, 1300),
              "row": 2700,
              "col": 1300,
              "source_type": SOURCE_TYPE_PROCESS,
              "selection_status": SELECTION_STATUS_CANDIDATE,
              "exclusion_reason": None,
              "geometry": box(x0, y0, x1, y1),
          },
          {
              "aoi_id": grid.format_aoi_id(2700, 1301),
              "row": 2700,
              "col": 1301,
              "source_type": SOURCE_TYPE_PROCESS,
              "selection_status": SELECTION_STATUS_CANDIDATE,
              "exclusion_reason": None,
              "geometry": box(x0 + 1000, y0, x1 + 1000, y1),
          },
      ],
      crs=grid.crs,
  )
  with pytest.raises(InventoryValidationError) as exc_info_2:
    validate_inventory(
        processes_gdf,
        overlap_aoi,
        grid,
        candidate_process_cells={(2700, 1300), (2700, 1301)},
        mapped_surface_cells=set(),
        fluvial_process_ids={"f1"},
    )
  failed_names_2 = {c.name for c in exc_info_2.value.report.failed_checks()}
  assert "aoi_area_overlap" in failed_names_2
  assert "grid_origin_alignment" in failed_names_2


def test_end_to_end_pipeline_with_synthetic_sources(tmp_path: Path) -> None:
  """Runs full config-driven build_inventory on synthetic data."""
  grid = VirtualQuadtreeGrid()
  x0, y0, x1, y1 = grid.cell_bounds(2714, 1386)
  x2, y2, x3, y3 = grid.cell_bounds(2714, 1387)

  sources_dir = tmp_path / "sources"
  (sources_dir / "mapbiomas" / "monitor_v2").mkdir(parents=True)
  (sources_dir / "ibge").mkdir(parents=True)

  # Processes shapefile
  proc_path = (
      sources_dir / "mapbiomas" / "monitor_v2" / "processos_filtrados_2026-12-10.gpkg"
  )
  gpd.GeoDataFrame(
      [
          {
              "id": 1,
              "processo": "850001/2020",
              "ano": 2020,
              "fase": "LAVRA GARIMPEIRA",
              "substancia": "OURO",
              "uf": "PA",
              "municipios": "Itaituba/PA",
              "biomas": "Amazônia",
              "area_miner": 12.0,
              "geometry": box(x0 + 500, y0 + 500, x0 + 1500, y0 + 1500),
          },
          {
              "id": 2,
              "processo": "850002/2020",
              "ano": 2020,
              "fase": "LAVRA GARIMPEIRA",
              "substancia": "OURO",
              "uf": "PA",
              "municipios": "Itaituba/PA",
              "biomas": "Amazônia",
              "area_miner": 4.0,
              "geometry": box(x2 + 500, y2 + 500, x2 + 1500, y2 + 1500),
          },
      ],
      crs=grid.crs,
  ).to_file(proc_path, driver="GPKG")

  # Fluvial list excludes 850002/2020
  fluvial_path = sources_dir / "mapbiomas" / "monitor_v2" / "processos_fluviais.txt"
  fluvial_path.write_text("850002/2020\n", encoding="utf-8")

  # Biome covers both cells
  biome_path = sources_dir / "ibge" / "amazonia.gpkg"
  gpd.GeoDataFrame(
      [{"NOME": "Amazonia", "geometry": box(x0 - 5000, y0 - 5000, x3 + 5000, y3 + 5000)}],
      crs=grid.crs,
  ).to_file(biome_path, driver="GPKG")

  # Raster marks mining in cell (2714, 1386) and (2714, 1387)
  raster_path = sources_dir / "mapbiomas" / "mining_2023.tif"
  pixel_size = 30.0
  width = int((2 * grid.final_size_m) / pixel_size)
  height = int(grid.final_size_m / pixel_size)
  arr = np.zeros((height, width), dtype=np.uint8)
  arr[20:30, 20:30] = 255
  arr[20:30, width - 30 : width - 20] = 255
  with rasterio.open(
      raster_path,
      "w",
      driver="GTiff",
      height=height,
      width=width,
      count=1,
      dtype="uint8",
      crs=grid.crs,
      transform=from_origin(x0, y1, pixel_size, pixel_size),
      nodata=0,
  ) as dst:
    dst.write(arr, 1)

  config_path = tmp_path / "config.yaml"
  config_path.write_text(
      """dataset:
  name: AmazonMining-CrossSensor
  version: "1.0"
  biome: Amazonia
sources:
  processes:
    provider: MapBiomas
    product: Monitor da Mineracao
    version: "2.0"
    export_date: "2026-12-10"
    initial_year: 1980
    final_year: 2023
    path: sources/mapbiomas/monitor_v2/processos_filtrados_2026-12-10.gpkg
  mining_map:
    provider: MapBiomas
    year: 2023
    spatial_resolution_m: 30
    collection: null
  biome:
    provider: IBGE
    version: null
grid:
  crs: "EPSG:10857"
  origin_x: 0
  origin_y: 0
  root_size_m: 245760
  final_size_m: 3840
  hierarchy:
    type: virtual_quadtree
    depth: 6
    sizes_m: [245760, 122880, 61440, 30720, 15360, 7680, 3840]
  overlap_m: 0
  stride_m: 3840
selection:
  method: complementary_sources
  intersection: positive_area
  exclude_fluvial_processes: true
  preserve_square_geometry: true
  clip_aoi_to_biome: false
""",
      encoding="utf-8",
  )

  config = load_inventory_config(config_path)
  report = build_inventory(config)

  assert report.validation_report.passed
  assert report.output_gpkg_path.is_file()
  assert report.total_aois == 2
  assert report.aois_both == 1
  assert report.aois_mapped_surface == 1
  assert report.aois_process == 0

  procs_out = gpd.read_file(report.output_gpkg_path, layer="processos_candidatos")
  aois_out = gpd.read_file(report.output_gpkg_path, layer="aoi_candidates")
  assert len(procs_out) == 2
  assert len(aois_out) == 2
  assert set(aois_out["aoi_id"]) == {"AOI_R002714_C001386", "AOI_R002714_C001387"}


def test_negative_points_snap_deduplicate_reconcile_and_validate(
    tmp_path: Path,
) -> None:
  """Verifies point-to-grid snapping, deduplication, positive removal, and validation."""
  grid = VirtualQuadtreeGrid()
  x0, y0, x1, y1 = grid.cell_bounds(2714, 1386)
  x2, y2, x3, y3 = grid.cell_bounds(2714, 1387)
  x4, y4, x5, y5 = grid.cell_bounds(2715, 1387)

  # 3 points inside biome: two in cell (2714, 1387) (overlap positive),
  # one in cell (2715, 1387) (pure negative), plus one point outside biome.
  pts_path = tmp_path / "negative_points.shp"
  gpd.GeoDataFrame(
      [
          {"id": 10, "geometry": Point(x2 + 500, y2 + 500)},
          {"id": 11, "geometry": Point(x2 + 2000, y2 + 2500)},
          {"id": 12, "geometry": Point(x4 + 1000, y4 + 1000)},
          {"id": 13, "geometry": Point(x5 + 50_000, y5 + 50_000)},
      ],
      crs=grid.crs,
  ).to_file(pts_path)

  biome_geom = box(x0 - 1000, y0 - 1000, x5 + 1000, y5 + 1000)
  pts_gdf = load_negative_points(pts_path, grid.crs)
  cell_to_ids, inside_count = extract_negative_cells(pts_gdf, biome_geom, grid)

  assert inside_count == 3
  assert cell_to_ids == {
      (2714, 1387): [10, 11],
      (2715, 1387): [12],
  }

  # Cell (2714, 1387) was previously a positive mapped_surface candidate;
  # reconciliation must remove it from positive sets and track reclassified_from.
  proc_cells = {(2714, 1386)}
  mapped_cells = {(2714, 1386), (2714, 1387)}
  neg_cells = set(cell_to_ids.keys())

  filt_proc, filt_mapped, reclassified = reconcile_positive_cells_with_negatives(
      proc_cells, mapped_cells, neg_cells
  )
  assert filt_proc == {(2714, 1386)}
  assert filt_mapped == {(2714, 1386)}
  assert reclassified == {(2714, 1387): SOURCE_TYPE_MAPPED_SURFACE}

  pos_aoi = build_aoi_candidates(filt_proc, filt_mapped, grid)
  neg_aoi = build_negative_aois(
      cell_to_ids, grid, reclassified_from_map=reclassified
  )

  assert len(pos_aoi) == 1
  assert len(neg_aoi) == 2
  by_id = neg_aoi.set_index("aoi_id")
  assert by_id.loc["AOI_R002714_C001387", "source_type"] == SOURCE_TYPE_MANUAL_NEGATIVE_POINT
  assert json.loads(by_id.loc["AOI_R002714_C001387", "source_point_ids"]) == [10, 11]
  assert by_id.loc["AOI_R002714_C001387", "source_point_count"] == 2
  assert by_id.loc["AOI_R002714_C001387", "reclassified_from"] == SOURCE_TYPE_MAPPED_SURFACE
  assert pd.isna(by_id.loc["AOI_R002715_C001387", "reclassified_from"])

  neg_report = validate_negative_aois(neg_aoi, pos_aoi, grid, neg_cells)
  assert neg_report.passed

  # Cross-layer collision must fail negative validation.
  unreconciled_pos = build_aoi_candidates(proc_cells, mapped_cells, grid)
  with pytest.raises(InventoryValidationError) as exc_info:
    validate_negative_aois(neg_aoi, unreconciled_pos, grid, neg_cells)
  failed = {c.name for c in exc_info.value.report.failed_checks()}
  assert "negative_positive_disjointness" in failed


def test_end_to_end_pipeline_with_negative_points(tmp_path: Path) -> None:
  """Runs full build_inventory with negative_points overriding a positive AOI."""
  grid = VirtualQuadtreeGrid()
  x0, y0, x1, y1 = grid.cell_bounds(2714, 1386)
  x2, y2, x3, y3 = grid.cell_bounds(2714, 1387)
  x4, y4, x5, y5 = grid.cell_bounds(2715, 1387)

  sources_dir = tmp_path / "sources"
  (sources_dir / "mapbiomas" / "monitor_v2").mkdir(parents=True)
  (sources_dir / "ibge").mkdir(parents=True)
  (sources_dir / "qgis").mkdir(parents=True)

  proc_path = (
      sources_dir / "mapbiomas" / "monitor_v2" / "processos_filtrados_2026-12-10.gpkg"
  )
  gpd.GeoDataFrame(
      [
          {
              "id": 1,
              "processo": "850001/2020",
              "ano": 2020,
              "fase": "LAVRA GARIMPEIRA",
              "substancia": "OURO",
              "uf": "PA",
              "municipios": "Itaituba/PA",
              "biomas": "Amazônia",
              "area_miner": 12.0,
              "geometry": box(x0 + 500, y0 + 500, x0 + 1500, y0 + 1500),
          },
      ],
      crs=grid.crs,
  ).to_file(proc_path, driver="GPKG")

  (sources_dir / "mapbiomas" / "monitor_v2" / "processos_fluviais.txt").write_text(
      "", encoding="utf-8"
  )

  gpd.GeoDataFrame(
      [{"NOME": "Amazonia", "geometry": box(x0 - 5000, y0 - 5000, x5 + 5000, y5 + 5000)}],
      crs=grid.crs,
  ).to_file(sources_dir / "ibge" / "amazonia.gpkg", driver="GPKG")

  # Mining raster marks (2714, 1386) and (2714, 1387).
  pixel_size = 30.0
  width = int((2 * grid.final_size_m) / pixel_size)
  height = int(grid.final_size_m / pixel_size)
  arr = np.zeros((height, width), dtype=np.uint8)
  arr[20:30, 20:30] = 255
  arr[20:30, width - 30 : width - 20] = 255
  with rasterio.open(
      sources_dir / "mapbiomas" / "mining_2023.tif",
      "w",
      driver="GTiff",
      height=height,
      width=width,
      count=1,
      dtype="uint8",
      crs=grid.crs,
      transform=from_origin(x0, y1, pixel_size, pixel_size),
      nodata=0,
  ) as dst:
    dst.write(arr, 1)

  # Negative points: one overrides (2714, 1387), one adds (2715, 1387).
  gpd.GeoDataFrame(
      [
          {"id": 1, "geometry": Point(x2 + 1000, y2 + 1000)},
          {"id": 2, "geometry": Point(x4 + 1000, y4 + 1000)},
      ],
      crs=grid.crs,
  ).to_file(sources_dir / "qgis" / "negative_points.shp")

  config_path = tmp_path / "config.yaml"
  config_path.write_text(
      """dataset:
  name: AmazonMining-CrossSensor
  version: "1.0"
  biome: Amazonia
sources:
  processes:
    provider: MapBiomas
    product: Monitor da Mineracao
    version: "2.0"
    export_date: "2026-12-10"
    initial_year: 1980
    final_year: 2023
    path: sources/mapbiomas/monitor_v2/processos_filtrados_2026-12-10.gpkg
  mining_map:
    provider: MapBiomas
    year: 2023
    spatial_resolution_m: 30
    collection: null
  biome:
    provider: IBGE
    version: null
  negative_points:
    provider: Manual
    path: sources/qgis/negative_points.shp
grid:
  crs: "EPSG:10857"
  origin_x: 0
  origin_y: 0
  root_size_m: 245760
  final_size_m: 3840
  hierarchy:
    type: virtual_quadtree
    depth: 6
    sizes_m: [245760, 122880, 61440, 30720, 15360, 7680, 3840]
  overlap_m: 0
  stride_m: 3840
selection:
  method: complementary_sources
  intersection: positive_area
  exclude_fluvial_processes: true
  preserve_square_geometry: true
  clip_aoi_to_biome: false
""",
      encoding="utf-8",
  )

  config = load_inventory_config(config_path)
  report = build_inventory(config)

  assert report.validation_report.passed
  assert report.negative_validation_report is not None
  assert report.negative_validation_report.passed
  assert report.total_aois == 1
  assert report.negative_summary is not None
  assert report.negative_summary.unique_negative_aois == 2
  assert report.negative_summary.reclassified_from_positive_count == 1

  pos_out = gpd.read_file(report.output_gpkg_path, layer="aoi_candidates")
  neg_out = gpd.read_file(report.output_gpkg_path, layer="aoi_negatives")
  assert list(pos_out["aoi_id"]) == ["AOI_R002714_C001386"]
  assert set(neg_out["aoi_id"]) == {"AOI_R002714_C001387", "AOI_R002715_C001387"}
  assert set(pos_out["aoi_id"]).isdisjoint(set(neg_out["aoi_id"]))
