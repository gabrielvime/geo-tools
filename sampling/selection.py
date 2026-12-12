"""M05: Priority AOI selection, reserve ordering, and conflict-safe replacement."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely import STRtree

from sampling.config import SamplingConfig
from sampling.grouping import cell_boundary_distance_m
from sampling.inventory_loader import (
    CLASS_NEGATIVE,
    CLASS_POSITIVE,
    SENSOR_UNASSIGNED,
    SPLIT_UNASSIGNED,
    STATUS_EXCLUDED,
    STATUS_RESERVE,
    STATUS_SELECTED,
)
from sampling.partitioning import PartitionSolution

logger = logging.getLogger(__name__)

# Controlled selection reason codes.
REASON_PRIMARY_BOTH = "PRIMARY_BOTH"
REASON_PRIMARY_PROCESS = "PRIMARY_PROCESS"
REASON_PRIMARY_NEGATIVE = "PRIMARY_NEGATIVE"
REASON_REPLACEMENT_BOTH = "REPLACEMENT_BOTH"
REASON_REPLACEMENT_PROCESS = "REPLACEMENT_PROCESS"
REASON_REPLACEMENT_MAPPED_SURFACE = "REPLACEMENT_MAPPED_SURFACE"

# Controlled rejection / reserve codes (Section 9.1).
REJECTION_NO_AVAILABLE_SCENE = "NO_AVAILABLE_SCENE"
REJECTION_NO_TEMPORAL_PAIR = "NO_TEMPORAL_PAIR"
REJECTION_CLOUD_OVER_TARGET = "CLOUD_OVER_TARGET"
REJECTION_INSUFFICIENT_COVERAGE = "INSUFFICIENT_COVERAGE"
REJECTION_EXCESS_NODATA = "EXCESS_NODATA"
REJECTION_NO_VISIBLE_MINING = "NO_VISIBLE_MINING"
REJECTION_INDUSTRIAL_MINING = "INDUSTRIAL_MINING"
REJECTION_FLUVIAL_ONLY = "FLUVIAL_ONLY"
REJECTION_AMBIGUOUS_TARGET = "AMBIGUOUS_TARGET"
REJECTION_GEOGRAPHIC_CONFLICT = "GEOGRAPHIC_CONFLICT"
REJECTION_QUOTA_NOT_SELECTED = "QUOTA_NOT_SELECTED"


@dataclass(frozen=True)
class PrioritySelectionResult:
  """Outputs and metrics from M05 priority selection."""

  sampling_plan_gdf: gpd.GeoDataFrame
  groups_df: pd.DataFrame
  selected_df: pd.DataFrame
  reserve_df: pd.DataFrame
  selected_both: int
  selected_process: int
  selected_negative: int
  reserved_process: int
  reserved_mapped_surface: int


def select_priority_aois(
    sampling_plan_gdf: gpd.GeoDataFrame,
    groups_df: pd.DataFrame,
    solution: PartitionSolution,
    config: SamplingConfig,
    *,
    availability_df: pd.DataFrame | None = None,
) -> PrioritySelectionResult:
  """Executes M05 priority selection (Round 1 both/negatives, Round 2 process).

  Round 1 selects all `both` and `manual_negative_point` AOIs in each assigned
  group (excluding orbitally unavailable AOIs if `availability_df` is supplied).
  Round 2 selects `process` AOIs inside each group in randomized round-robin
  passes across shuffled L3 blocks up to the MILP quota `y[g, s]`. Remaining
  `process` AOIs and all `mapped_surface` AOIs are placed in `reserve` with
  `exclusion_reason = "QUOTA_NOT_SELECTED"`.

  Args:
    sampling_plan_gdf: AOI GeoDataFrame with `block_id` and `group_id` from M03.
    groups_df: Group summary DataFrame from M03.
    solution: PartitionSolution from M04 MILP.
    config: Loaded SamplingConfig.
    availability_df: Optional per-AOI STAC availability table; when provided,
      orbitally unavailable AOIs (`~eligible_cbers & ~eligible_sentinel`) are
      marked `excluded` with `NO_AVAILABLE_SCENE` instead of selected.

  Returns:
    PrioritySelectionResult with updated `sampling_plan_gdf`, `groups_df`,
    `selected_df`, and `reserve_df`.
  """
  rng = np.random.default_rng(config.random.seed)
  plan = sampling_plan_gdf.copy()

  # Reset selection columns cleanly (idempotent if re-run after STAC replan).
  plan["split"] = SPLIT_UNASSIGNED
  plan["selection_rank"] = pd.Series([pd.NA] * len(plan), dtype="Int64")
  plan["sampling_status"] = STATUS_RESERVE
  plan["sensor_assignment"] = SENSOR_UNASSIGNED
  plan["selection_reason"] = None
  plan["exclusion_reason"] = None
  plan["replacement_for"] = None

  # Propagate group -> split assignment to all AOIs in U.
  has_group = plan["group_id"].notna()
  plan.loc[has_group, "split"] = plan.loc[has_group, "group_id"].map(
      solution.group_to_split
  )

  # Optional orbital eligibility lookup.
  eligible_any_map: dict[str, bool] = {}
  if availability_df is not None:
    for row in availability_df.itertuples(index=False):
      elig = bool(getattr(row, "eligible_cbers", False)) or bool(
          getattr(row, "eligible_sentinel", False)
      )
      eligible_any_map[str(row.aoi_id)] = elig

  def is_orbitally_available(aoi_id: str) -> bool:
    if not eligible_any_map:
      return True
    return eligible_any_map.get(aoi_id, True)

  # Track per-split selection rank counters.
  rank_counter: dict[str, int] = {"train": 0, "val": 0, "test": 0}

  # Round 1a: Select all eligible `both` AOIs in deterministic `aoi_id` order.
  both_mask = (plan["source_type"] == "both") & has_group
  for idx in plan.index[both_mask]:
    aoi_id = str(plan.at[idx, "aoi_id"])
    split_name = str(plan.at[idx, "split"])
    if not is_orbitally_available(aoi_id):
      plan.at[idx, "sampling_status"] = STATUS_EXCLUDED
      plan.at[idx, "exclusion_reason"] = REJECTION_NO_AVAILABLE_SCENE
      continue
    rank_counter[split_name] += 1
    plan.at[idx, "sampling_status"] = STATUS_SELECTED
    plan.at[idx, "selection_reason"] = REASON_PRIMARY_BOTH
    plan.at[idx, "selection_rank"] = rank_counter[split_name]

  # Round 1b: Select all eligible negative AOIs in deterministic `aoi_id` order.
  neg_mask = (plan["class_candidate"] == CLASS_NEGATIVE) & has_group
  for idx in plan.index[neg_mask]:
    aoi_id = str(plan.at[idx, "aoi_id"])
    split_name = str(plan.at[idx, "split"])
    if not is_orbitally_available(aoi_id):
      plan.at[idx, "sampling_status"] = STATUS_EXCLUDED
      plan.at[idx, "exclusion_reason"] = REJECTION_NO_AVAILABLE_SCENE
      continue
    rank_counter[split_name] += 1
    plan.at[idx, "sampling_status"] = STATUS_SELECTED
    plan.at[idx, "selection_reason"] = REASON_PRIMARY_NEGATIVE
    plan.at[idx, "selection_rank"] = rank_counter[split_name]

  # Round 2: Round-robin `process` selection across shuffled L3 blocks per group.
  process_mask = (plan["source_type"] == "process") & has_group
  for group_id in sorted(solution.group_to_split.keys()):
    quota = solution.group_process_quota.get(group_id, 0)
    split_name = solution.group_to_split[group_id]
    grp_proc = plan[process_mask & (plan["group_id"] == group_id)]
    if grp_proc.empty:
      continue

    # Separate orbitally unavailable process AOIs first.
    eligible_indices: list[int] = []
    for idx in grp_proc.index:
      aoi_id = str(plan.at[idx, "aoi_id"])
      if not is_orbitally_available(aoi_id):
        plan.at[idx, "sampling_status"] = STATUS_EXCLUDED
        plan.at[idx, "exclusion_reason"] = REJECTION_NO_AVAILABLE_SCENE
      else:
        eligible_indices.append(int(idx))

    if not eligible_indices:
      continue

    # Group eligible process AOIs by L3 block_id, shuffle block order and
    # intra-block AOI order deterministically with NumPy Generator.
    block_queues: dict[str, list[int]] = {}
    for idx in eligible_indices:
      bid = str(plan.at[idx, "block_id"])
      block_queues.setdefault(bid, []).append(idx)

    sorted_blocks = sorted(block_queues.keys())
    shuffled_blocks = [
        sorted_blocks[i] for i in rng.permutation(len(sorted_blocks))
    ]
    for bid in sorted_blocks:
      items = block_queues[bid]
      perm = rng.permutation(len(items))
      block_queues[bid] = [items[i] for i in perm]

    selected_in_group: list[int] = []
    active_blocks = list(shuffled_blocks)
    while len(selected_in_group) < quota and active_blocks:
      next_round_blocks: list[str] = []
      for bid in active_blocks:
        if len(selected_in_group) >= quota:
          break
        queue = block_queues[bid]
        if queue:
          selected_in_group.append(queue.pop(0))
          if queue:
            next_round_blocks.append(bid)
      active_blocks = next_round_blocks

    selected_set = set(selected_in_group)
    for idx in selected_in_group:
      rank_counter[split_name] += 1
      plan.at[idx, "sampling_status"] = STATUS_SELECTED
      plan.at[idx, "selection_reason"] = REASON_PRIMARY_PROCESS
      plan.at[idx, "selection_rank"] = rank_counter[split_name]

    # Remaining eligible process AOIs stay in reserve (with their group's split).
    for idx in eligible_indices:
      if idx not in selected_set:
        plan.at[idx, "sampling_status"] = STATUS_RESERVE
        plan.at[idx, "exclusion_reason"] = REJECTION_QUOTA_NOT_SELECTED

  # Round 3: Mark unassigned `mapped_surface` AOIs as reserve.
  mapped_mask = plan["source_type"] == "mapped_surface"
  plan.loc[mapped_mask, "split"] = SPLIT_UNASSIGNED
  plan.loc[mapped_mask, "sampling_status"] = STATUS_RESERVE
  plan.loc[mapped_mask, "exclusion_reason"] = REJECTION_QUOTA_NOT_SELECTED

  # Update groups_df with split and selected_count.
  updated_groups = groups_df.copy()
  updated_groups["split"] = updated_groups["group_id"].map(
      solution.group_to_split
  )
  sel_counts = (
      plan[plan["sampling_status"] == STATUS_SELECTED]
      .groupby("group_id")["aoi_id"]
      .count()
      .to_dict()
  )
  updated_groups["selected_count"] = (
      updated_groups["group_id"].map(sel_counts).fillna(0).astype(int)
  )

  # Export tabular views (without geometry) for selected.parquet and reserve.parquet.
  tabular_cols = [c for c in plan.columns if c != "geometry"]
  selected_df = (
      plan[plan["sampling_status"] == STATUS_SELECTED][tabular_cols]
      .sort_values(["split", "selection_rank", "aoi_id"])
      .reset_index(drop=True)
  )
  reserve_df = (
      plan[plan["sampling_status"] == STATUS_RESERVE][tabular_cols]
      .sort_values(["source_priority", "aoi_id"])
      .reset_index(drop=True)
  )

  selected_both = int((selected_df["source_type"] == "both").sum())
  selected_process = int((selected_df["source_type"] == "process").sum())
  selected_negative = int((selected_df["class_candidate"] == CLASS_NEGATIVE).sum())
  reserved_process = int((reserve_df["source_type"] == "process").sum())
  reserved_mapped_surface = int(
      (reserve_df["source_type"] == "mapped_surface").sum()
  )

  logger.info(
      "M05 complete: selected=%d (both=%d, process=%d, negative=%d), "
      "reserve=%d (process=%d, mapped_surface=%d).",
      len(selected_df),
      selected_both,
      selected_process,
      selected_negative,
      len(reserve_df),
      reserved_process,
      reserved_mapped_surface,
  )

  return PrioritySelectionResult(
      sampling_plan_gdf=plan,
      groups_df=updated_groups,
      selected_df=selected_df,
      reserve_df=reserve_df,
      selected_both=selected_both,
      selected_process=selected_process,
      selected_negative=selected_negative,
      reserved_process=reserved_process,
      reserved_mapped_surface=reserved_mapped_surface,
  )


class LiveGeographicConflictChecker:
  """Stateful geographic isolation guard for incremental reserve admissions.

  Maintains live indices of assigned L3 blocks, active AOI grid cells, and
  intersected candidate processes per split so every replacement candidate is
  validated immediately before admission (Section 8.3 & Section 9.2).
  """

  def __init__(
      self,
      sampling_plan_gdf: gpd.GeoDataFrame,
      processes_gdf: gpd.GeoDataFrame,
      config: SamplingConfig,
  ) -> None:
    self._aoi_size = config.grid.aoi_size_m
    self._min_dist = config.geographic_grouping.minimum_distance_m
    self._step_radius = max(1, math.ceil(self._min_dist / self._aoi_size))
    self._processes_gdf = processes_gdf
    self._proc_geoms = processes_gdf.geometry.tolist()
    self._proc_tree = STRtree(self._proc_geoms) if self._proc_geoms else None

    self._block_to_split: dict[str, str] = {}
    self._cell_to_split: dict[tuple[int, int], str] = {}
    self._proc_idx_to_splits: dict[int, set[str]] = {}
    self._block_mapped_count: dict[str, int] = {}

    assigned = sampling_plan_gdf[
        sampling_plan_gdf["split"].isin(["train", "val", "test"])
    ]
    for row in assigned.itertuples(index=False):
      self.register_aoi(
          row_idx=int(row.row),
          col_idx=int(row.col),
          block_id=str(row.block_id),
          split=str(row.split),
          geometry=row.geometry,
          is_mapped_surface=(str(row.source_type) == "mapped_surface"),
      )

  def _intersected_process_indices(self, geometry: object) -> list[int]:
    if self._proc_tree is None or geometry is None:
      return []
    hits = self._proc_tree.query(geometry, predicate="intersects")
    return [
        int(idx)
        for idx in hits
        if geometry.intersection(self._proc_geoms[int(idx)]).area > 0.0
    ]

  def mapped_surface_count_in_block(self, block_id: str) -> int:
    """Returns count of admitted `mapped_surface` AOIs in `block_id`."""
    return self._block_mapped_count.get(block_id, 0)

  def can_admit(
      self,
      *,
      row_idx: int,
      col_idx: int,
      block_id: str,
      target_split: str,
      geometry: object,
      max_mapped_in_block: int | None = None,
      is_mapped_surface: bool = False,
  ) -> tuple[bool, str | None]:
    """Checks whether admitting an AOI into `target_split` preserves isolation."""
    # 1. Block exclusivity check
    existing_block_split = self._block_to_split.get(block_id)
    if existing_block_split is not None and existing_block_split != target_split:
      return False, f"block {block_id} already belongs to {existing_block_split}"

    # 2. Optional per-block cap for mapped_surface candidates
    if (
        is_mapped_surface
        and max_mapped_in_block is not None
        and self.mapped_surface_count_in_block(block_id) >= max_mapped_in_block
    ):
      return False, f"block {block_id} reached mapped_surface cap {max_mapped_in_block}"

    # 3. Minimum distance (< 2,000 m) against all cells in other splits
    for dr in range(-self._step_radius, self._step_radius + 1):
      for dc in range(-self._step_radius, self._step_radius + 1):
        other_split = self._cell_to_split.get((row_idx + dr, col_idx + dc))
        if other_split is None or other_split == target_split:
          continue
        if (
            cell_boundary_distance_m(
                row_idx, col_idx, row_idx + dr, col_idx + dc, self._aoi_size
            )
            < self._min_dist
        ):
          return (
              False,
              f"cell ({row_idx},{col_idx}) within {self._min_dist}m of {other_split}",
          )

    # 4. Candidate mining process dependency check
    for proc_idx in self._intersected_process_indices(geometry):
      other_splits = self._proc_idx_to_splits.get(proc_idx, set()) - {
          target_split
      }
      if other_splits:
        return (
            False,
            f"process index {proc_idx} already linked to {sorted(other_splits)}",
        )

    return True, None

  def register_aoi(
      self,
      *,
      row_idx: int,
      col_idx: int,
      block_id: str,
      split: str,
      geometry: object,
      is_mapped_surface: bool = False,
  ) -> None:
    """Immediately updates live conflict state upon admitting an AOI."""
    self._block_to_split[block_id] = split
    self._cell_to_split[(row_idx, col_idx)] = split
    if is_mapped_surface:
      self._block_mapped_count[block_id] = (
          self._block_mapped_count.get(block_id, 0) + 1
      )
    for proc_idx in self._intersected_process_indices(geometry):
      self._proc_idx_to_splits.setdefault(proc_idx, set()).add(split)


def find_positive_replacement(
    plan: gpd.GeoDataFrame,
    target_split: str,
    conflict_checker: LiveGeographicConflictChecker,
    rng: np.random.Generator,
    *,
    max_mapped_per_block: int = 2,
    eligibility_fn: object | None = None,
) -> tuple[int | None, str | None]:
  """Finds the highest-priority conflict-free positive reserve candidate.

  Follows Section 8.3 ordering:
    1. Unselected eligible `both` in `target_split`.
    2. Reserve eligible `process` in `target_split`.
    3. Reserve `mapped_surface` preferring least-represented L3 blocks,
       enforcing `max_mapped_per_block` initially and relaxing gradually.

  Args:
    plan: Current `sampling_plan` GeoDataFrame.
    target_split: Partition requiring replacement (`train`, `val`, or `test`).
    conflict_checker: LiveGeographicConflictChecker tracking active splits.
    rng: Seeded NumPy Generator for reproducible tie-breaking.
    max_mapped_per_block: Initial cap on additional `mapped_surface` AOIs per
      L3 block.
    eligibility_fn: Optional callable `(aoi_id: str) -> bool` verifying sensor
      or pair eligibility.

  Returns:
    Tuple `(plan_index, selection_reason)` or `(None, None)` if exhausted.
  """
  def _check_elig(aoi_id: str) -> bool:
    if eligibility_fn is None:
      return True
    return bool(eligibility_fn(aoi_id))

  # 1 & 2: Priority sources (`both`, then `process`) already in `target_split`.
  for source_type, reason in (
      ("both", REASON_REPLACEMENT_BOTH),
      ("process", REASON_REPLACEMENT_PROCESS),
  ):
    pool = plan[
        (plan["class_candidate"] == CLASS_POSITIVE)
        & (plan["source_type"] == source_type)
        & (plan["sampling_status"] == STATUS_RESERVE)
        & (plan["split"] == target_split)
    ]
    if not pool.empty:
      idxs = pool.index.to_numpy()
      for idx in idxs[rng.permutation(len(idxs))]:
        row = plan.loc[idx]
        ok, _ = conflict_checker.can_admit(
            row_idx=int(row["row"]),
            col_idx=int(row["col"]),
            block_id=str(row["block_id"]),
            target_split=target_split,
            geometry=row["geometry"],
            is_mapped_surface=False,
        )
        if ok and _check_elig(str(row["aoi_id"])):
          return int(idx), reason

  # 3: Stratified `mapped_surface` reserve preferring least-represented L3 blocks.
  mapped_pool = plan[
      (plan["class_candidate"] == CLASS_POSITIVE)
      & (plan["source_type"] == "mapped_surface")
      & (plan["sampling_status"] == STATUS_RESERVE)
  ]
  if mapped_pool.empty:
    return None, None

  block_sel_counts = (
      plan[plan["sampling_status"] == STATUS_SELECTED]
      .groupby("block_id")["aoi_id"]
      .count()
      .to_dict()
  )

  # Try initial per-block cap first, then relax gradually if necessary.
  for cap in (max_mapped_per_block, max_mapped_per_block * 2, None):
    block_groups = list(mapped_pool.groupby("block_id", sort=True))
    # Sort by current representation (ascending) with reproducible shuffle inside ties.
    tie_noise = rng.random(len(block_groups))
    ordered_blocks = sorted(
        zip(block_groups, tie_noise),
        key=lambda item: (block_sel_counts.get(str(item[0][0]), 0), item[1]),
    )
    for (bid, bdf), _ in ordered_blocks:
      idxs = bdf.index.to_numpy()
      for idx in idxs[rng.permutation(len(idxs))]:
        row = plan.loc[idx]
        ok, _ = conflict_checker.can_admit(
            row_idx=int(row["row"]),
            col_idx=int(row["col"]),
            block_id=str(bid),
            target_split=target_split,
            geometry=row["geometry"],
            max_mapped_in_block=cap,
            is_mapped_surface=True,
        )
        if ok and _check_elig(str(row["aoi_id"])):
          return int(idx), REASON_REPLACEMENT_MAPPED_SURFACE

  return None, None
