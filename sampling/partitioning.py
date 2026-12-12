"""M04: Partition planning via Mixed-Integer Linear Programming (MILP).

Assigns indivisible geographic groups exclusively to `train`, `val`, or `test`
while meeting positive/negative partition quotas and balancing `both`/`process`
source proportions. Never splits a geographic group across partitions.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, milp

from sampling.config import SamplingConfig

logger = logging.getLogger(__name__)

SPLITS = ("train", "val", "test")


@dataclass(frozen=True)
class PartitionSolution:
  """Result of the M04 MILP partition solver."""

  group_to_split: dict[str, str]
  group_process_quota: dict[str, int]
  split_summary: dict[str, dict[str, int]]
  objective_value: float
  relaxed_positive_targets: bool


def solve_partition_milp(
    groups_df: pd.DataFrame,
    config: SamplingConfig,
    *,
    availability_df: pd.DataFrame | None = None,
    sampling_plan_gdf: pd.DataFrame | None = None,
    allow_positive_deficit: bool = False,
) -> PartitionSolution:
  """Solves exact group-to-split partition assignment using `scipy.optimize.milp`.

  Decision variables for each group `g` and split `s` in `(train, val, test)`:
    - Binary `x[g, s]`: 1 iff group `g` is assigned to split `s`.
    - Integer `y[g, s]`: number of `process` AOIs selected from group `g` in `s`.
    - Continuous `d_pos[s], d_neg[s] >= 0`: L1 deviations from preferred `both`
      count per split (equivalently balancing `both` and `process`).
    - Optional continuous `pos_deficit[s] >= 0` when `allow_positive_deficit`
      is True (used only if orbital unavailability reduces eligible `both +
      process` below `T_s^+` so `mapped_surface` reserve can fill the gap).

  Args:
    groups_df: Group summary table with `group_id`, `both_count`,
      `process_count`, `negative_count`.
    config: Loaded SamplingConfig.
    availability_df: Optional per-AOI STAC availability table (M06) to enforce
      test pairing and per-sensor availability constraints during replanning.
    sampling_plan_gdf: Required when `availability_df` is provided, to map
      eligible counts per group.
    allow_positive_deficit: If True, permits positive shortfall `pos_deficit[s]`
      with a very high penalty while still maximizing eligible `both` and
      `process` counts.

  Returns:
    PartitionSolution assigning every group to exactly one split and allocating
    integer `process` selection quotas per group.

  Raises:
    RuntimeError: If no feasible group assignment exists without splitting
      geographic groups.
  """
  ordered = groups_df.sort_values("group_id").reset_index(drop=True)
  num_groups = len(ordered)
  num_splits = len(SPLITS)
  if num_groups == 0:
    raise ValueError("Cannot solve partition MILP with zero groups.")

  group_ids = ordered["group_id"].astype(str).tolist()
  both_counts = ordered["both_count"].to_numpy(dtype=float)
  process_counts = ordered["process_count"].to_numpy(dtype=float)
  negative_counts = ordered["negative_count"].to_numpy(dtype=float)

  # Optional availability-aware counts per group.
  pair_pos_counts = np.zeros(num_groups, dtype=float)
  pair_neg_counts = np.zeros(num_groups, dtype=float)
  cbers_pos_counts = np.zeros(num_groups, dtype=float)
  sentinel_pos_counts = np.zeros(num_groups, dtype=float)
  cbers_neg_counts = np.zeros(num_groups, dtype=float)
  sentinel_neg_counts = np.zeros(num_groups, dtype=float)
  has_availability = availability_df is not None and sampling_plan_gdf is not None

  if has_availability:
    merged = sampling_plan_gdf[
        sampling_plan_gdf["group_id"].notna()
    ][["aoi_id", "group_id", "source_type", "class_candidate"]].merge(
        availability_df[
            ["aoi_id", "eligible_cbers", "eligible_sentinel", "eligible_pair"]
        ],
        on="aoi_id",
        how="left",
    )
    merged["eligible_cbers"] = merged["eligible_cbers"].fillna(False).astype(bool)
    merged["eligible_sentinel"] = (
        merged["eligible_sentinel"].fillna(False).astype(bool)
    )
    merged["eligible_pair"] = merged["eligible_pair"].fillna(False).astype(bool)
    merged["eligible_any"] = (
        merged["eligible_cbers"] | merged["eligible_sentinel"]
    )

    grp_lookup = merged.groupby("group_id")
    for idx, gid in enumerate(group_ids):
      if gid not in grp_lookup.groups:
        continue
      sub = grp_lookup.get_group(gid)
      pos_sub = sub[sub["class_candidate"] == "positive"]
      neg_sub = sub[sub["class_candidate"] == "negative"]

      # Only orbitally available both/process AOIs count toward eligible quotas.
      both_counts[idx] = float(
          ((pos_sub["source_type"] == "both") & pos_sub["eligible_any"]).sum()
      )
      process_counts[idx] = float(
          ((pos_sub["source_type"] == "process") & pos_sub["eligible_any"]).sum()
      )
      # Preserve negative group counts unless unavailable.
      pair_pos_counts[idx] = float(pos_sub["eligible_pair"].sum())
      pair_neg_counts[idx] = float(neg_sub["eligible_pair"].sum())
      cbers_pos_counts[idx] = float(pos_sub["eligible_cbers"].sum())
      sentinel_pos_counts[idx] = float(pos_sub["eligible_sentinel"].sum())
      cbers_neg_counts[idx] = float(neg_sub["eligible_cbers"].sum())
      sentinel_neg_counts[idx] = float(neg_sub["eligible_sentinel"].sum())

  # Variable indexing layout:
  #   x[g, s]:          0 .. G*S - 1                   (binary)
  #   y[g, s]:          G*S .. 2*G*S - 1               (integer)
  #   d_pos[s]:         2*G*S .. 2*G*S + S - 1         (continuous >= 0)
  #   d_neg[s]:         2*G*S + S .. 2*G*S + 2*S - 1   (continuous >= 0)
  #   pos_deficit[s]:   2*G*S + 2*S .. 2*G*S + 3*S - 1 (continuous >= 0, optional)
  n_x = num_groups * num_splits
  n_y = num_groups * num_splits
  off_y = n_x
  off_dpos = off_y + n_y
  off_dneg = off_dpos + num_splits
  off_def = off_dneg + num_splits
  n_vars = off_def + (num_splits if allow_positive_deficit else 0)

  def x_idx(g: int, s: int) -> int:
    return g * num_splits + s

  def y_idx(g: int, s: int) -> int:
    return off_y + g * num_splits + s

  # Objective:
  # Priority order (Section 7.3):
  #   1. Minimize any positive deficit (weight 1e5, only when relaxed)
  #   2. Minimize L1 deviation from preferred `both`/`process` split targets (weight 1.0)
  #   3. Tiny tie-breaker favoring balanced process allocation
  c = np.zeros(n_vars, dtype=float)
  for s in range(num_splits):
    c[off_dpos + s] = 1.0
    c[off_dneg + s] = 1.0
    if allow_positive_deficit:
      c[off_def + s] = 100_000.0

  integrality = np.zeros(n_vars, dtype=int)
  integrality[: off_dpos] = 1  # x and y are integer; x bounded to [0, 1]

  lb = np.zeros(n_vars, dtype=float)
  ub = np.full(n_vars, np.inf, dtype=float)
  ub[:n_x] = 1.0
  for g in range(num_groups):
    for s in range(num_splits):
      ub[y_idx(g, s)] = process_counts[g]

  part_map = config.partitions.by_name()
  rows_a: list[np.ndarray] = []
  lhs_list: list[float] = []
  rhs_list: list[float] = []

  def add_constraint(coeffs: np.ndarray, lo: float, hi: float) -> None:
    rows_a.append(coeffs)
    lhs_list.append(lo)
    rhs_list.append(hi)

  # 1. Group exclusivity: sum_s x[g, s] == 1
  for g in range(num_groups):
    row = np.zeros(n_vars, dtype=float)
    for s in range(num_splits):
      row[x_idx(g, s)] = 1.0
    add_constraint(row, 1.0, 1.0)

  # 2. Process selection cap: y[g, s] - P_g * x[g, s] <= 0
  for g in range(num_groups):
    for s in range(num_splits):
      row = np.zeros(n_vars, dtype=float)
      row[y_idx(g, s)] = 1.0
      row[x_idx(g, s)] = -process_counts[g]
      add_constraint(row, -np.inf, 0.0)

  # 3. Positive quota per split: sum_g (B_g * x[g, s] + y[g, s]) (+ deficit) == T_s^+
  for s, split_name in enumerate(SPLITS):
    target_pos = float(part_map[split_name].positive_locations)
    row = np.zeros(n_vars, dtype=float)
    for g in range(num_groups):
      row[x_idx(g, s)] = both_counts[g]
      row[y_idx(g, s)] = 1.0
    if allow_positive_deficit:
      row[off_def + s] = 1.0
    add_constraint(row, target_pos, target_pos)

  # 4. Negative quota per split: sum_g N_g * x[g, s] == T_s^-
  for s, split_name in enumerate(SPLITS):
    target_neg = float(part_map[split_name].negative_locations)
    row = np.zeros(n_vars, dtype=float)
    for g in range(num_groups):
      row[x_idx(g, s)] = negative_counts[g]
    add_constraint(row, target_neg, target_neg)

  # 5. Soft proportional balance: sum_g B_g * x[g, s] - d_pos[s] + d_neg[s] == pref_both[s]
  for s, split_name in enumerate(SPLITS):
    pref_both = float(part_map[split_name].preferred_both)
    row = np.zeros(n_vars, dtype=float)
    for g in range(num_groups):
      row[x_idx(g, s)] = both_counts[g]
    row[off_dpos + s] = -1.0
    row[off_dneg + s] = 1.0
    add_constraint(row, pref_both, pref_both)

  # 6. Availability-aware constraints when replanning after M06 STAC queries.
  if has_availability:
    test_s = SPLITS.index("test")
    # Test pairability minimums: >= 80 positive pairs and >= 20 negative pairs.
    row_pp = np.zeros(n_vars, dtype=float)
    row_pn = np.zeros(n_vars, dtype=float)
    for g in range(num_groups):
      row_pp[x_idx(g, test_s)] = pair_pos_counts[g]
      row_pn[x_idx(g, test_s)] = pair_neg_counts[g]
    if config.pairing.enabled:
      add_constraint(row_pp, float(config.pairing.positive_pairs), np.inf)
      add_constraint(row_pn, float(config.pairing.negative_pairs), np.inf)

    # Per-split sensor availability minimums for negatives (since negative
    # reserve has zero margin).
    neg_sensor_mins = {
        "train": (
            config.sensor_targets.cbers.train_negative,
            config.sensor_targets.sentinel.train_negative,
        ),
        "val": (
            config.sensor_targets.cbers.val_negative,
            config.sensor_targets.sentinel.val_negative,
        ),
        "test": (
            config.sensor_targets.cbers.test_exclusive_negative
            + config.pairing.negative_pairs,
            config.sensor_targets.sentinel.test_exclusive_negative
            + config.pairing.negative_pairs,
        ),
    }
    for s, split_name in enumerate(SPLITS):
      min_c_neg, min_s_neg = neg_sensor_mins[split_name]
      row_cn = np.zeros(n_vars, dtype=float)
      row_sn = np.zeros(n_vars, dtype=float)
      for g in range(num_groups):
        row_cn[x_idx(g, s)] = cbers_neg_counts[g]
        row_sn[x_idx(g, s)] = sentinel_neg_counts[g]
      add_constraint(row_cn, float(min_c_neg), np.inf)
      add_constraint(row_sn, float(min_s_neg), np.inf)

    # Per-split sensor availability minimums for positives (when not relaxed).
    if not allow_positive_deficit:
      pos_sensor_mins = {
          "train": (
              config.sensor_targets.cbers.train_positive,
              config.sensor_targets.sentinel.train_positive,
          ),
          "val": (
              config.sensor_targets.cbers.val_positive,
              config.sensor_targets.sentinel.val_positive,
          ),
          "test": (
              config.sensor_targets.cbers.test_exclusive_positive
              + config.pairing.positive_pairs,
              config.sensor_targets.sentinel.test_exclusive_positive
              + config.pairing.positive_pairs,
          ),
      }
      for s, split_name in enumerate(SPLITS):
        min_c_pos, min_s_pos = pos_sensor_mins[split_name]
        row_cp = np.zeros(n_vars, dtype=float)
        row_sp = np.zeros(n_vars, dtype=float)
        for g in range(num_groups):
          row_cp[x_idx(g, s)] = cbers_pos_counts[g]
          row_sp[x_idx(g, s)] = sentinel_pos_counts[g]
        add_constraint(row_cp, float(min_c_pos), np.inf)
        add_constraint(row_sp, float(min_s_pos), np.inf)

  matrix_a = np.vstack(rows_a)
  constraint = LinearConstraint(
      matrix_a,
      np.array(lhs_list, dtype=float),
      np.array(rhs_list, dtype=float),
  )

  result = milp(
      c=c,
      integrality=integrality,
      bounds=Bounds(lb, ub),
      constraints=constraint,
      options={"time_limit": 60.0},
  )

  if not result.success or result.x is None:
    raise RuntimeError(
        f"Partition MILP infeasible (status={result.status}, "
        f"message={result.message!r}, availability_aware={has_availability}, "
        f"allow_positive_deficit={allow_positive_deficit}). "
        "Geographic groups will never be split automatically."
    )

  sol = result.x
  group_to_split: dict[str, str] = {}
  group_process_quota: dict[str, int] = {}
  split_summary: dict[str, dict[str, int]] = {
      s: {"groups": 0, "both": 0, "process": 0, "negative": 0, "positive": 0}
      for s in SPLITS
  }

  for g, gid in enumerate(group_ids):
    assigned_s = int(np.argmax([sol[x_idx(g, s)] for s in range(num_splits)]))
    split_name = SPLITS[assigned_s]
    proc_q = int(round(sol[y_idx(g, assigned_s)]))
    group_to_split[gid] = split_name
    group_process_quota[gid] = proc_q

    split_summary[split_name]["groups"] += 1
    split_summary[split_name]["both"] += int(round(both_counts[g]))
    split_summary[split_name]["process"] += proc_q
    split_summary[split_name]["negative"] += int(round(negative_counts[g]))
    split_summary[split_name]["positive"] += int(round(both_counts[g])) + proc_q

  logger.info(
      "M04 MILP solved (obj=%.3f, availability_aware=%s, relaxed=%s): %s",
      float(result.fun),
      has_availability,
      allow_positive_deficit,
      split_summary,
  )

  return PartitionSolution(
      group_to_split=group_to_split,
      group_process_quota=group_process_quota,
      split_summary=split_summary,
      objective_value=float(result.fun),
      relaxed_positive_targets=allow_positive_deficit,
  )
