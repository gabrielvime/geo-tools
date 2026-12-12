"""M08: Automated structural, geographic, sampling, and STAC provenance audit."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely import STRtree

from sampling.assignment import SENSOR_BOTH, SENSOR_CBERS, SENSOR_SENTINEL
from sampling.config import SamplingConfig
from sampling.grouping import cell_boundary_distance_m
from sampling.inventory_loader import (
    CLASS_NEGATIVE,
    CLASS_POSITIVE,
    STATUS_SELECTED,
)

logger = logging.getLogger(__name__)


def _check_entry(
    name: str,
    passed: bool,
    actual: Any,
    expected: Any,
    mandatory: bool = True,
) -> dict[str, Any]:
  """Creates a standardized JSON-serializable audit check entry."""
  return {
      "check": name,
      "passed": bool(passed),
      "mandatory": bool(mandatory),
      "actual": actual,
      "expected": expected,
  }


def validate_sampling_outputs(
    sampling_plan_gdf: gpd.GeoDataFrame,
    manifest_df: pd.DataFrame,
    processes_gdf: gpd.GeoDataFrame,
    config: SamplingConfig,
) -> dict[str, Any]:
  """Executes the full Section 17 audit suite across all sampling outputs.

  Covers:
    - 17.1 Structural checks (locations, images, sensor totals, pairs)
    - 17.2 Geographic isolation checks (0 shared blocks/groups/processes/AOIs,
      0 m^2 area overlap, >= 2,000 m inter-split boundary distance, 0 pairs
      outside test)
    - 17.3 Sampling composition checks (`both`, `process`, `mapped_surface`,
      negatives, pair breakdown, negative fraction per sensor)
    - 17.4 Post-STAC provenance checks (`<= 7 day` pair delta, recoverable
      STAC item IDs, shared STAC scene audit across splits)

  Args:
    sampling_plan_gdf: Final `sampling_plan` GeoDataFrame.
    manifest_df: Final `acquisition_manifest` DataFrame.
    processes_gdf: Candidate mining processes GeoDataFrame in EPSG:10857.
    config: Loaded SamplingConfig.

  Returns:
    Structured audit report dictionary ready for `sampling_report.json`.
  """
  selected = sampling_plan_gdf[
      sampling_plan_gdf["sampling_status"] == STATUS_SELECTED
  ].copy()

  # --- 17.1 Structural validation ---
  n_selected = int(len(selected))
  n_dup_aois = int(selected["aoi_id"].duplicated().sum())
  n_pos = int((selected["class_candidate"] == CLASS_POSITIVE).sum())
  n_neg = int((selected["class_candidate"] == CLASS_NEGATIVE).sum())
  n_images = int(len(manifest_df))
  n_cbers_img = int((manifest_df["sensor_id"] == SENSOR_CBERS).sum())
  n_sent_img = int((manifest_df["sensor_id"] == SENSOR_SENTINEL).sum())
  n_paired_aois = int((selected["sensor_assignment"] == SENSOR_BOTH).sum())
  n_excl_aois = int(
      selected["sensor_assignment"].isin([SENSOR_CBERS, SENSOR_SENTINEL]).sum()
  )

  expected_cbers = config.sampling.targets.total_images // 2
  expected_sent = config.sampling.targets.total_images // 2
  expected_excl = (
      config.sampling.targets.total_locations - config.pairing.total_pairs
  )

  structural_checks = [
      _check_entry(
          "selected_aois_total",
          n_selected == config.sampling.targets.total_locations,
          n_selected,
          config.sampling.targets.total_locations,
      ),
      _check_entry("duplicate_selected_aois", n_dup_aois == 0, n_dup_aois, 0),
      _check_entry(
          "selected_positive_aois",
          n_pos == config.sampling.targets.positive_locations,
          n_pos,
          config.sampling.targets.positive_locations,
      ),
      _check_entry(
          "selected_negative_aois",
          n_neg == config.sampling.targets.negative_locations,
          n_neg,
          config.sampling.targets.negative_locations,
      ),
      _check_entry(
          "planned_images_total",
          n_images == config.sampling.targets.total_images,
          n_images,
          config.sampling.targets.total_images,
      ),
      _check_entry(
          "planned_cbers_images",
          n_cbers_img == expected_cbers,
          n_cbers_img,
          expected_cbers,
      ),
      _check_entry(
          "planned_sentinel_images",
          n_sent_img == expected_sent,
          n_sent_img,
          expected_sent,
      ),
      _check_entry(
          "paired_aois_total",
          n_paired_aois == config.pairing.total_pairs,
          n_paired_aois,
          config.pairing.total_pairs,
      ),
      _check_entry(
          "exclusive_aois_total",
          n_excl_aois == expected_excl,
          n_excl_aois,
          expected_excl,
      ),
  ]

  # --- 17.2 Geographic isolation validation (mandatory) ---
  shared_blocks = int(
      (selected.groupby("block_id")["split"].nunique() > 1).sum()
  )
  shared_groups = int(
      (selected.groupby("group_id")["split"].nunique() > 1).sum()
  )
  shared_aois = int((selected.groupby("aoi_id")["split"].nunique() > 1).sum())
  pairs_outside_test = int(
      (
          (selected["sensor_assignment"] == SENSOR_BOTH)
          & (selected["split"] != "test")
      ).sum()
  )

  # Candidate processes shared spatially across splits (positive area)
  sel_geoms = selected.geometry.tolist()
  sel_splits = selected["split"].astype(str).tolist()
  sel_tree = STRtree(sel_geoms) if sel_geoms else None
  shared_processes = 0
  if sel_tree is not None and not processes_gdf.empty:
    for proc_geom in processes_gdf.geometry:
      if proc_geom is None or proc_geom.is_empty:
        continue
      hits = sel_tree.query(proc_geom, predicate="intersects")
      splits_hit: set[str] = set()
      for idx in hits:
        if sel_geoms[int(idx)].intersection(proc_geom).area > 0.0:
          splits_hit.add(sel_splits[int(idx)])
      if len(splits_hit) > 1:
        shared_processes += 1

  # Area overlap and minimum boundary distance between AOIs in different splits
  inter_split_overlap_m2 = 0.0
  min_inter_split_dist_m = float("inf")
  aoi_size = config.grid.aoi_size_m
  sel_rows = selected["row"].astype(int).to_numpy()
  sel_cols = selected["col"].astype(int).to_numpy()

  if sel_tree is not None:
    # Check any spatial overlap between splits
    pairs = sel_tree.query(sel_geoms, predicate="intersects")
    for i_idx, j_idx in zip(pairs[0], pairs[1]):
      if i_idx >= j_idx or sel_splits[i_idx] == sel_splits[j_idx]:
        continue
      ov = sel_geoms[i_idx].intersection(sel_geoms[j_idx]).area
      if ov > inter_split_overlap_m2:
        inter_split_overlap_m2 = float(ov)

  # Exact minimum Euclidean boundary distance across splits using vectorized numpy
  split_names = ("train", "val", "test")
  for s_i in range(len(split_names)):
    mask_a = selected["split"].to_numpy() == split_names[s_i]
    r_a = sel_rows[mask_a]
    c_a = sel_cols[mask_a]
    if r_a.size == 0:
      continue
    for s_j in range(s_i + 1, len(split_names)):
      mask_b = selected["split"].to_numpy() == split_names[s_j]
      r_b = sel_rows[mask_b]
      c_b = sel_cols[mask_b]
      if r_b.size == 0:
        continue
      dx = aoi_size * np.maximum(0, np.abs(c_a[:, None] - c_b[None, :]) - 1)
      dy = aoi_size * np.maximum(0, np.abs(r_a[:, None] - r_b[None, :]) - 1)
      dist = np.hypot(dx, dy)
      d_min = float(dist.min())
      if d_min < min_inter_split_dist_m:
        min_inter_split_dist_m = d_min

  if not selected.empty and min_inter_split_dist_m == float("inf"):
    min_inter_split_dist_m = 0.0

  min_required_dist = config.geographic_grouping.minimum_distance_m
  geographic_checks = [
      _check_entry("shared_l3_blocks_across_splits", shared_blocks == 0, shared_blocks, 0),
      _check_entry("shared_groups_across_splits", shared_groups == 0, shared_groups, 0),
      _check_entry("shared_processes_across_splits", shared_processes == 0, shared_processes, 0),
      _check_entry("shared_aois_across_splits", shared_aois == 0, shared_aois, 0),
      _check_entry(
          "inter_split_area_overlap_m2",
          inter_split_overlap_m2 <= 1e-6,
          round(inter_split_overlap_m2, 6),
          0.0,
      ),
      _check_entry(
          "minimum_inter_split_distance_m",
          min_inter_split_dist_m >= min_required_dist,
          round(min_inter_split_dist_m, 2),
          f">= {min_required_dist:.0f}",
      ),
      _check_entry("pairs_outside_test", pairs_outside_test == 0, pairs_outside_test, 0),
  ]

  # --- 17.3 Sampling composition validation ---
  n_both = int((selected["source_type"] == "both").sum())
  n_proc = int((selected["source_type"] == "process").sum())
  n_map = int((selected["source_type"] == "mapped_surface").sum())
  n_pos_pairs = int(
      (
          (selected["sensor_assignment"] == SENSOR_BOTH)
          & (selected["class_candidate"] == CLASS_POSITIVE)
      ).sum()
  )
  n_neg_pairs = int(
      (
          (selected["sensor_assignment"] == SENSOR_BOTH)
          & (selected["class_candidate"] == CLASS_NEGATIVE)
      ).sum()
  )

  cbers_neg_frac = (
      float(
          (
              (manifest_df["sensor_id"] == SENSOR_CBERS)
              & (manifest_df["class_candidate"] == CLASS_NEGATIVE)
          ).sum()
      )
      / max(1, n_cbers_img)
  )
  sent_neg_frac = (
      float(
          (
              (manifest_df["sensor_id"] == SENSOR_SENTINEL)
              & (manifest_df["class_candidate"] == CLASS_NEGATIVE)
          ).sum()
      )
      / max(1, n_sent_img)
  )

  pref_both = config.sampling.preferred_source_counts.get("both", 934)
  pref_proc = config.sampling.preferred_source_counts.get("process", 266)
  pref_map = config.sampling.preferred_source_counts.get("mapped_surface", 0)

  expected_cbers_neg_frac = (
      config.sensor_targets.cbers.train_negative
      + config.sensor_targets.cbers.val_negative
      + config.sensor_targets.cbers.test_exclusive_negative
      + (config.pairing.negative_pairs if config.pairing.enabled else 0)
  ) / max(1, expected_cbers)
  expected_sent_neg_frac = (
      config.sensor_targets.sentinel.train_negative
      + config.sensor_targets.sentinel.val_negative
      + config.sensor_targets.sentinel.test_exclusive_negative
      + (config.pairing.negative_pairs if config.pairing.enabled else 0)
  ) / max(1, expected_sent)

  sampling_checks = [
      _check_entry(
          "selected_both_aois",
          n_both == pref_both,
          n_both,
          pref_both,
          mandatory=False,
      ),
      _check_entry(
          "selected_process_aois",
          n_proc == pref_proc,
          n_proc,
          pref_proc,
          mandatory=False,
      ),
      _check_entry(
          "selected_mapped_surface_aois",
          n_map == pref_map,
          n_map,
          pref_map,
          mandatory=False,
      ),
      _check_entry(
          "selected_negative_aois_composition",
          n_neg == config.sampling.targets.negative_locations,
          n_neg,
          config.sampling.targets.negative_locations,
      ),
      _check_entry(
          "positive_pairs",
          n_pos_pairs == config.pairing.positive_pairs,
          n_pos_pairs,
          config.pairing.positive_pairs,
      ),
      _check_entry(
          "negative_pairs",
          n_neg_pairs == config.pairing.negative_pairs,
          n_neg_pairs,
          config.pairing.negative_pairs,
      ),
      _check_entry(
          "cbers_negative_fraction",
          abs(cbers_neg_frac - expected_cbers_neg_frac) <= 1e-6,
          round(cbers_neg_frac, 4),
          round(expected_cbers_neg_frac, 4),
      ),
      _check_entry(
          "sentinel_negative_fraction",
          abs(sent_neg_frac - expected_sent_neg_frac) <= 1e-6,
          round(sent_neg_frac, 4),
          round(expected_sent_neg_frac, 4),
      ),
  ]

  # --- 17.4 Post-STAC provenance & pair delta validation ---
  missing_stac_ids = int(
      manifest_df["stac_item_id"].isna().sum()
      + (manifest_df["stac_item_id"].astype(str).str.strip() == "").sum()
      + (manifest_df["stac_item_id"].astype(str) == "None").sum()
  )
  max_pair_delta_days = 0.0
  bad_pair_deltas = 0
  paired_manifest = manifest_df[manifest_df["pair_id"].notna()]
  for _, pgrp in paired_manifest.groupby("pair_id"):
    if len(pgrp) != 2:
      bad_pair_deltas += 1
      continue
    dts = [datetime.fromisoformat(str(v)) for v in pgrp["acquisition_datetime"]]
    delta_days = abs((dts[0] - dts[1]).total_seconds()) / 86400.0
    max_pair_delta_days = max(max_pair_delta_days, delta_days)
    if delta_days > config.pairing.max_delta_days + 1e-9:
      bad_pair_deltas += 1

  # Audit shared STAC scene IDs across AOIs and across splits (Section 17.4).
  scene_aoi_counts = manifest_df.groupby("stac_item_id")["aoi_id"].nunique()
  shared_scenes_total = int((scene_aoi_counts > 1).sum())
  scene_split_counts = manifest_df.groupby("stac_item_id")["split"].nunique()
  cross_split_scenes = sorted(
      scene_split_counts[scene_split_counts > 1].index.astype(str).tolist()
  )

  provenance_checks = [
      _check_entry(
          "recoverable_stac_item_ids",
          missing_stac_ids == 0,
          missing_stac_ids,
          0,
      ),
      _check_entry(
          "pair_temporal_delta_within_limit",
          bad_pair_deltas == 0,
          {
              "exceeding_pairs": bad_pair_deltas,
              "max_delta_days": round(max_pair_delta_days, 4),
          },
          f"<= {config.pairing.max_delta_days} days",
      ),
  ]

  all_checks = (
      structural_checks + geographic_checks + sampling_checks + provenance_checks
  )
  mandatory_passed = all(c["passed"] for c in all_checks if c["mandatory"])
  all_passed = all(c["passed"] for c in all_checks)

  # Breakdown table by split x class x sensor for human auditability.
  split_breakdown: dict[str, Any] = {}
  for split_name in ("train", "val", "test"):
    sub_aoi = selected[selected["split"] == split_name]
    sub_img = manifest_df[manifest_df["split"] == split_name]
    split_breakdown[split_name] = {
        "aois": int(len(sub_aoi)),
        "positive_aois": int((sub_aoi["class_candidate"] == CLASS_POSITIVE).sum()),
        "negative_aois": int((sub_aoi["class_candidate"] == CLASS_NEGATIVE).sum()),
        "both_aois": int((sub_aoi["source_type"] == "both").sum()),
        "process_aois": int((sub_aoi["source_type"] == "process").sum()),
        "mapped_surface_aois": int((sub_aoi["source_type"] == "mapped_surface").sum()),
        "groups": int(sub_aoi["group_id"].nunique()),
        "l3_blocks": int(sub_aoi["block_id"].nunique()),
        "paired_aois": int((sub_aoi["sensor_assignment"] == SENSOR_BOTH).sum()),
        "images": int(len(sub_img)),
        "cbers_images": int((sub_img["sensor_id"] == SENSOR_CBERS).sum()),
        "sentinel_images": int((sub_img["sensor_id"] == SENSOR_SENTINEL).sum()),
    }

  report: dict[str, Any] = {
      "dataset": config.dataset_name,
      "inventory_version": config.inventory_version,
      "seed": config.random.seed,
      "mandatory_passed": mandatory_passed,
      "all_passed": all_passed,
      "split_breakdown": split_breakdown,
      "stac_scene_audit": {
          "unique_stac_items_used": int(manifest_df["stac_item_id"].nunique()),
          "stac_items_shared_across_multiple_aois": shared_scenes_total,
          "stac_items_shared_across_multiple_splits_count": len(cross_split_scenes),
          "note": (
              "Shared STAC scene IDs across splits do not imply spatial overlap "
              "(verified 0 m^2 overlap and >= 2,000 m separation), but are logged "
              "for downstream radiometric/cropping audit per Section 17.4."
          ),
      },
      "checks": {
          "structural": structural_checks,
          "geographic": geographic_checks,
          "sampling": sampling_checks,
          "provenance": provenance_checks,
      },
  }

  logger.info(
      "M08 validation finished: mandatory_passed=%s, all_passed=%s, "
      "min_inter_split_distance=%.1fm.",
      mandatory_passed,
      all_passed,
      min_inter_split_dist_m,
  )
  return report


def write_sampling_report(report: dict[str, Any], output_path: str | Path) -> Path:
  """Writes the formatted JSON validation report to disk."""
  resolved = Path(output_path).expanduser().resolve()
  resolved.parent.mkdir(parents=True, exist_ok=True)
  with resolved.open("w", encoding="utf-8") as handle:
    json.dump(report, handle, indent=2, ensure_ascii=False)
  return resolved
