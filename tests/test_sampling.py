"""Unit and integration tests for the M01-M08 spatial sampling pipeline."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import box

from inventory.grid import VirtualQuadtreeGrid
from sampling.assignment import (
    SENSOR_BOTH,
    SENSOR_CBERS,
    SENSOR_SENTINEL,
    assign_sensors_and_build_manifest,
)
from sampling.availability import (
    StacSceneRecord,
    _find_best_temporal_pair,
    _match_covering_scenes,
    _parse_cloud_cover,
)
from sampling.config import load_sampling_config
from sampling.grouping import (
    build_geographic_groups,
    cell_boundary_distance_m,
    format_group_id,
)
from sampling.inventory_loader import (
    CLASS_NEGATIVE,
    CLASS_POSITIVE,
    STATUS_SELECTED,
    assign_l3_blocks,
    format_block_id,
    load_and_validate_inventory,
)
from sampling.partitioning import solve_partition_milp
from sampling.selection import (
    LiveGeographicConflictChecker,
    find_positive_replacement,
    select_priority_aois,
)
from sampling.validation import validate_sampling_outputs


def test_m02_l3_block_indexing_matches_specification_example() -> None:
  """Verifies L3 block indexing against the Section 6.2 spec example."""
  assert format_block_id(2433 // 8, 1206 // 8, level=3) == "L3_R000304_C000150"
  assert format_group_id(329, 156, level=3) == "GRP_L3_R000329_C000156"

  grid = VirtualQuadtreeGrid()
  gdf = gpd.GeoDataFrame(
      [
          {
              "aoi_id": grid.format_aoi_id(2433, 1206),
              "row": 2433,
              "col": 1206,
              "geometry": grid.cell_geometry(2433, 1206),
          }
      ],
      crs=grid.crs,
  )
  indexed = assign_l3_blocks(gdf, cells_per_block_side=8, block_level=3)
  assert indexed.iloc[0]["block_id"] == "L3_R000304_C000150"


def test_m03_cell_distance_and_8_neighbor_proximity() -> None:
  """Verifies exact boundary distance formula for adjacent and separated cells."""
  # Edge-adjacent and corner-adjacent cells have 0 m boundary distance (< 2,000 m).
  assert cell_boundary_distance_m(100, 100, 100, 101, 3840.0) == 0.0
  assert cell_boundary_distance_m(100, 100, 101, 101, 3840.0) == 0.0
  # One full empty cell apart -> 3,840 m (>= 2,000 m).
  assert cell_boundary_distance_m(100, 100, 100, 102, 3840.0) == pytest.approx(3840.0)
  assert cell_boundary_distance_m(100, 100, 102, 102, 3840.0) == pytest.approx(
      3840.0 * np.sqrt(2.0)
  )


def test_m06_full_coverage_and_temporal_pair_matching() -> None:
  """Verifies full-AOI coverage filtering and <= 7 day cloud-prioritized pairing."""
  aoi_poly = box(-55.0, -6.0, -54.96, -5.96)
  aois_4326 = gpd.GeoDataFrame(
      [{"aoi_id": "AOI_TEST_1", "geometry": aoi_poly}], crs="EPSG:4326"
  )

  # Partial scene covers only half the AOI -> must be rejected.
  partial_scene = StacSceneRecord(
      item_id="CBERS_PARTIAL",
      collection_id="CB4A-WPM-L4-DN-1",
      acquisition_datetime=datetime(2023, 8, 1, tzinfo=timezone.utc),
      cloud_cover=0.0,
      footprint=box(-55.0, -6.0, -54.98, -5.96),
  )
  full_cbers_1 = StacSceneRecord(
      item_id="CBERS_FULL_1",
      collection_id="CB4A-WPM-L4-DN-1",
      acquisition_datetime=datetime(2023, 8, 1, tzinfo=timezone.utc),
      cloud_cover=5.0,
      footprint=box(-55.5, -6.5, -54.5, -5.5),
  )
  full_sent_far = StacSceneRecord(
      item_id="S2_FAR",
      collection_id="sentinel-2-c1-l2a",
      acquisition_datetime=datetime(2023, 8, 20, tzinfo=timezone.utc),
      cloud_cover=0.0,
      footprint=box(-55.5, -6.5, -54.5, -5.5),
  )
  full_sent_close = StacSceneRecord(
      item_id="S2_CLOSE",
      collection_id="sentinel-2-c1-l2a",
      acquisition_datetime=datetime(2023, 8, 6, tzinfo=timezone.utc),
      cloud_cover=8.0,
      footprint=box(-55.5, -6.5, -54.5, -5.5),
  )

  c_matches = _match_covering_scenes(aois_4326, [partial_scene, full_cbers_1])
  assert [s.item_id for s in c_matches["AOI_TEST_1"]] == ["CBERS_FULL_1"]

  s_matches = _match_covering_scenes(aois_4326, [full_sent_far, full_sent_close])
  assert len(s_matches["AOI_TEST_1"]) == 2

  best_c, best_s, delta_days, pair_count = _find_best_temporal_pair(
      c_matches["AOI_TEST_1"], s_matches["AOI_TEST_1"], max_delta_days=7
  )
  assert pair_count == 1
  assert best_c is not None and best_c.item_id == "CBERS_FULL_1"
  assert best_s is not None and best_s.item_id == "S2_CLOSE"
  assert delta_days == pytest.approx(5.0)


def test_m06_missing_cloud_cover_preserved_as_none_and_does_not_mask_sentinel() -> None:
  """Verifies null/absent eo:cloud_cover stays None and Sentinel cloud guides pairs."""
  assert _parse_cloud_cover({}) is None
  assert _parse_cloud_cover({"eo:cloud_cover": None}) is None
  assert _parse_cloud_cover({"eo:cloud_cover": float("nan")}) is None
  assert _parse_cloud_cover({"eo:cloud_cover": 12.5}) == pytest.approx(12.5)

  fp = box(-55.5, -6.5, -54.5, -5.5)
  cbers_no_cloud = StacSceneRecord(
      item_id="CBERS_NULL_CLOUD",
      collection_id="CB4A-WPM-L4-DN-1",
      acquisition_datetime=datetime(2023, 8, 10, tzinfo=timezone.utc),
      cloud_cover=None,
      footprint=fp,
  )
  s2_cloudy_close = StacSceneRecord(
      item_id="S2_CLOUDY",
      collection_id="sentinel-2-c1-l2a",
      acquisition_datetime=datetime(2023, 8, 10, tzinfo=timezone.utc),
      cloud_cover=45.0,
      footprint=fp,
  )
  s2_clear_within_7d = StacSceneRecord(
      item_id="S2_CLEAR",
      collection_id="sentinel-2-c1-l2a",
      acquisition_datetime=datetime(2023, 8, 12, tzinfo=timezone.utc),
      cloud_cover=1.5,
      footprint=fp,
  )
  best_c, best_s, delta_days, pair_count = _find_best_temporal_pair(
      [cbers_no_cloud], [s2_cloudy_close, s2_clear_within_7d], max_delta_days=7
  )
  assert pair_count == 2
  assert best_c is not None and best_c.cloud_cover is None
  assert best_s is not None and best_s.item_id == "S2_CLEAR"
  assert delta_days == pytest.approx(2.0)


def _write_synthetic_sampling_workspace(tmp_path: Path) -> Path:
  """Creates a compact synthetic inventory.gpkg and config.yaml for M01-M08."""
  grid = VirtualQuadtreeGrid()
  meta_dir = tmp_path / "metadata"
  meta_dir.mkdir(parents=True)

  # Create 10 well-separated L3 blocks (stride 16 cells = 61.44 km apart):
  #   - 6 positive-only groups: each with 2 both + 1 process (total 12 both, 6 process)
  #   - 4 negative-only groups: each with 1 negative (total 4 negatives)
  #   - Plus 2 extra mapped_surface AOIs in separate blocks (reserve)
  # Targets:
  #   train: 8 pos (6 both + 2 proc), 2 neg -> 4 CBERS pos, 4 S2 pos, 1 CBERS neg, 1 S2 neg
  #   val:   4 pos (4 both + 0 proc), 1 neg -> 2 CBERS pos, 2 S2 pos, 1 CBERS neg, 0 S2 neg
  #   test:  4 pos (2 both + 2 proc), 1 neg -> 2 pos pairs + 1 CBERS/1 S2 excl pos, 1 neg pair
  # Total: 16 pos + 4 neg = 20 AOIs, 3 pairs -> 23 images? Let's make symmetric 24 images:
  #   train: 8 pos, 2 neg (5 CBERS, 5 S2)
  #   val:   2 pos, 2 neg (2 CBERS, 2 S2)
  #   test:  4 pos (2 paired + 1 C + 1 S), 2 neg (2 paired) -> 6 AOIs, 10 images (5 C, 5 S)
  # Total: 14 pos + 6 neg = 20 AOIs, 4 pairs -> 24 images (12 CBERS, 12 Sentinel)!
  pos_rows = []
  neg_rows = []
  proc_rows = []

  # 7 positive groups, each in its own well-separated L3 block (2 both + 1 process = 14 both? Make 10 both + 6 process = 16 avail for 14 needed!)
  # Groups 0..4: 2 both + 1 process each (10 both, 5 process)
  # Groups 5..6: 0 both + 1 process each? Better:
  #   Groups 0..4: 2 both + 1 process (10 both, 5 process)
  #   Group 5: 1 both + 1 process -> total 11 both, 6 process (17 avail) -> targets 14 pos:
  #     train: 8 pos (pref 6 both, 2 proc)
  #     val:   2 pos (pref 2 both, 0 proc)
  #     test:  4 pos (pref 3 both, 1 proc)
  #   And 6 negative groups of 1 negative each -> train=2, val=2, test=2!
  group_specs = [
      (2, 1),  # G0
      (2, 1),  # G1
      (2, 1),  # G2
      (2, 1),  # G3
      (2, 1),  # G4
      (1, 1),  # G5
  ]
  base_row = 2600
  base_col = 1200
  proc_seq = 0

  for g_idx, (n_both, n_proc) in enumerate(group_specs):
    r0 = base_row + g_idx * 16
    c0 = base_col
    for k in range(n_both):
      r, c = r0, c0 + k
      geom = grid.cell_geometry(r, c)
      pos_rows.append({
          "aoi_id": grid.format_aoi_id(r, c),
          "row": r,
          "col": c,
          "source_type": "both",
          "selection_status": "candidate",
          "exclusion_reason": None,
          "geometry": geom,
      })
      proc_seq += 1
      minx, miny, maxx, maxy = geom.bounds
      proc_rows.append({
          "process_id": f"P_{proc_seq}",
          "selection_status": "candidate",
          "geometry": box(minx + 500, miny + 500, maxx - 500, maxy - 500),
      })
    for k in range(n_proc):
      r, c = r0 + 1, c0 + k
      geom = grid.cell_geometry(r, c)
      pos_rows.append({
          "aoi_id": grid.format_aoi_id(r, c),
          "row": r,
          "col": c,
          "source_type": "process",
          "selection_status": "candidate",
          "exclusion_reason": None,
          "geometry": geom,
      })
      proc_seq += 1
      minx, miny, maxx, maxy = geom.bounds
      proc_rows.append({
          "process_id": f"P_{proc_seq}",
          "selection_status": "candidate",
          "geometry": box(minx + 500, miny + 500, maxx - 500, maxy - 500),
      })

  # 6 negative groups in separate L3 blocks
  for n_idx in range(6):
    r = base_row + n_idx * 16
    c = base_col + 32
    neg_rows.append({
        "aoi_id": grid.format_aoi_id(r, c),
        "row": r,
        "col": c,
        "source_type": "manual_negative_point",
        "selection_status": "candidate",
        "exclusion_reason": None,
        "geometry": grid.cell_geometry(r, c),
    })

  # 3 reserve mapped_surface AOIs in separate L3 blocks
  for m_idx in range(3):
    r = base_row + m_idx * 16
    c = base_col + 64
    pos_rows.append({
        "aoi_id": grid.format_aoi_id(r, c),
        "row": r,
        "col": c,
        "source_type": "mapped_surface",
        "selection_status": "candidate",
        "exclusion_reason": None,
        "geometry": grid.cell_geometry(r, c),
    })

  inv_path = meta_dir / "inventory.gpkg"
  gpd.GeoDataFrame(proc_rows, crs=grid.crs).to_file(
      inv_path, layer="processos_candidatos", driver="GPKG"
  )
  gpd.GeoDataFrame(pos_rows, crs=grid.crs).to_file(
      inv_path, layer="aoi_candidates", driver="GPKG", mode="a"
  )
  gpd.GeoDataFrame(neg_rows, crs=grid.crs).to_file(
      inv_path, layer="aoi_negatives", driver="GPKG", mode="a"
  )

  config_path = tmp_path / "config.yaml"
  config_path.write_text(
      """dataset:
  name: SyntheticTest
  inventory_version: "1.0"
random:
  seed: 42
  sort_key: aoi_id
inventory:
  path: metadata/inventory.gpkg
  layers:
    processes: processos_candidatos
    positives: aoi_candidates
    negatives: aoi_negatives
  accepted_status: candidate
grid:
  crs: "EPSG:10857"
  origin_x: 0
  origin_y: 0
  aoi_size_m: 3840
  root_size_m: 245760
geographic_grouping:
  block_level: 3
  block_size_m: 30720
  cells_per_block_side: 8
  minimum_distance_m: 2000
  connectivity: 8
  enforce_block_exclusivity: true
  enforce_process_dependency: true
  initial_sources: [both, process, manual_negative_point]
sampling:
  method: priority_spatial_random
  positive_priority: {both: 1, process: 2, mapped_surface: 3}
  preserve_all_both: true
  preserve_all_negatives: true
  max_both_per_block: null
  max_process_per_block: null
  max_mapped_surface_per_block_initial: 2
  targets:
    positive_locations: 14
    negative_locations: 6
    total_locations: 20
    total_images: 24
  preferred_source_counts: {both: 11, process: 3, mapped_surface: 0}
partitions:
  group_exclusive: true
  train: {positive_locations: 8, negative_locations: 2, preferred_both: 6, preferred_process: 2}
  val:   {positive_locations: 2, negative_locations: 2, preferred_both: 2, preferred_process: 0}
  test:  {positive_locations: 4, negative_locations: 2, preferred_both: 3, preferred_process: 1}
pairing:
  enabled: true
  test_only: true
  max_delta_days: 7
  positive_pairs: 2
  negative_pairs: 2
  total_pairs: 4
sensor_targets:
  cbers:
    train: {positive: 4, negative: 1}
    val:   {positive: 1, negative: 1}
    test_exclusive: {positive: 1, negative: 0}
  sentinel:
    train: {positive: 4, negative: 1}
    val:   {positive: 1, negative: 1}
    test_exclusive: {positive: 1, negative: 0}
acquisition:
  start_date: "2023-07-01"
  end_date: "2023-09-30"
  cbers: {collection: CB4A-WPM-L4-DN-1, resolution_m: 2, width_px: 1920, height_px: 1920}
  sentinel: {collection: sentinel-2-c1-l2a, resolution_m: 10, width_px: 384, height_px: 384}
replacement:
  preserve_split: true
  preserve_class_candidate: true
  verify_geographic_conflicts: true
  priority: [both, process, mapped_surface]
validation:
  require_unique_aois: true
  require_unique_groups_per_split: true
  require_no_spatial_overlap: true
  require_minimum_distance: true
  require_pairs_in_test: true
  require_sensor_balance: true
""",
      encoding="utf-8",
  )
  return config_path


def test_end_to_end_m01_to_m08_pipeline_on_synthetic_inventory(
    tmp_path: Path,
) -> None:
  """Runs M01->M08 end-to-end with synthetic STAC availability and verifies all audits."""
  config_path = _write_synthetic_sampling_workspace(tmp_path)
  config = load_sampling_config(config_path)

  # M01 & M02
  loaded = load_and_validate_inventory(config)
  assert loaded.total_aois == 26
  assert loaded.positive_aois == 20
  assert loaded.negative_aois == 6

  # M03
  grouping = build_geographic_groups(
      loaded.sampling_plan_gdf, loaded.processes_gdf, config
  )
  assert grouping.initial_universe_aois == 23
  assert grouping.connected_components == 12

  # M04 & M05
  solution = solve_partition_milp(grouping.groups_df, config)
  selection = select_priority_aois(
      grouping.sampling_plan_gdf, grouping.groups_df, solution, config
  )
  assert len(selection.selected_df) == 20
  assert selection.selected_both == 11
  assert selection.selected_process == 3
  assert selection.selected_negative == 6

  # Synthetic M06 availability (all universe AOIs eligible for both sensors & pair)
  dt_c = datetime(2023, 8, 10, 14, 0, tzinfo=timezone.utc)
  dt_s = dt_c + timedelta(days=3)
  u_ids = selection.sampling_plan_gdf[
      selection.sampling_plan_gdf["group_id"].notna()
  ]["aoi_id"].tolist()
  avail_df = pd.DataFrame([
      {
          "aoi_id": aid,
          "eligible_cbers": True,
          "eligible_sentinel": True,
          "eligible_pair": True,
          "cbers_scene_count": 2,
          "sentinel_scene_count": 5,
          "pair_count": 2,
          "best_cbers_item_id": f"CBERS_{aid}",
          "best_cbers_datetime": dt_c.isoformat(),
          "best_cbers_cloud_cover": 2.0,
          "best_sentinel_item_id": f"S2_{aid}",
          "best_sentinel_datetime": dt_s.isoformat(),
          "best_sentinel_cloud_cover": 1.0,
          "best_pair_cbers_item_id": f"CBERS_{aid}",
          "best_pair_cbers_datetime": dt_c.isoformat(),
          "best_pair_sentinel_item_id": f"S2_{aid}",
          "best_pair_sentinel_datetime": dt_s.isoformat(),
          "best_pair_delta_days": 3.0,
      }
      for aid in u_ids
  ])

  # M07
  assigned = assign_sensors_and_build_manifest(
      sampling_plan_gdf=selection.sampling_plan_gdf,
      groups_df=selection.groups_df,
      availability_df=avail_df,
      processes_gdf=loaded.processes_gdf,
      config=config,
  )
  assert len(assigned.manifest_df) == 24
  assert (assigned.manifest_df["sensor_id"] == SENSOR_CBERS).sum() == 12
  assert (assigned.manifest_df["sensor_id"] == SENSOR_SENTINEL).sum() == 12
  assert assigned.manifest_df["pair_id"].dropna().nunique() == 4

  # M08
  report = validate_sampling_outputs(
      assigned.sampling_plan_gdf, assigned.manifest_df, loaded.processes_gdf, config
  )
  assert report["mandatory_passed"] is True
  # Every geographic and structural check passes.
  for grp_name in ("structural", "geographic", "provenance"):
    for item in report["checks"][grp_name]:
      assert item["passed"], f"Failed check: {item}"

  # Verify LiveGeographicConflictChecker blocks cross-split neighbor admission.
  checker = LiveGeographicConflictChecker(
      assigned.sampling_plan_gdf, loaded.processes_gdf, config
  )
  train_row = assigned.sampling_plan_gdf[
      (assigned.sampling_plan_gdf["split"] == "train")
      & (assigned.sampling_plan_gdf["sampling_status"] == STATUS_SELECTED)
  ].iloc[0]
  ok, _ = checker.can_admit(
      row_idx=int(train_row["row"]) + 1,
      col_idx=int(train_row["col"]),
      block_id=str(train_row["block_id"]),
      target_split="val",
      geometry=VirtualQuadtreeGrid().cell_geometry(
          int(train_row["row"]) + 1, int(train_row["col"])
      ),
  )
  assert ok is False

  # Replacement finder returns a conflict-free positive reserve candidate.
  rep_idx, rep_reason = find_positive_replacement(
      assigned.sampling_plan_gdf,
      target_split="train",
      conflict_checker=checker,
      rng=np.random.default_rng(42),
  )
  assert rep_idx is not None
  assert rep_reason is not None
