"""M07: Sensor assignment, test pairing, reserve replacement, and manifest export.

Assigns CBERS-4A, Sentinel-2, and paired (`both`) acquisitions per split using:
  1. Exact MILP with randomized tie-breaking weights and strict priority
     (`both > process > mapped_surface`) to satisfy pair and exclusive quotas.
  2. Automatic positive replacement from reserve (`both` -> `process` ->
     `mapped_surface`) with live geographic isolation & on-demand STAC queries
     whenever orbital unavailability prevents hitting split quotas.
  3. Construction of `acquisition_manifest.parquet` (1 row per planned image).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, milp

from sampling.availability import (
    apply_availability_to_plan,
    query_stac_availability,
)
from sampling.config import SamplingConfig
from sampling.inventory_loader import (
    CLASS_NEGATIVE,
    CLASS_POSITIVE,
    SENSOR_UNASSIGNED,
    STATUS_EXCLUDED,
    STATUS_RESERVE,
    STATUS_SELECTED,
)
from sampling.selection import (
    LiveGeographicConflictChecker,
    REJECTION_NO_AVAILABLE_SCENE,
    REJECTION_QUOTA_NOT_SELECTED,
    find_positive_replacement,
)

logger = logging.getLogger(__name__)

SENSOR_CBERS = "cbers"
SENSOR_SENTINEL = "sentinel"
SENSOR_BOTH = "both"

MANIFEST_COLUMNS = (
    "aoi_id",
    "sensor_id",
    "split",
    "group_id",
    "class_candidate",
    "source_type",
    "pair_id",
    "collection_id",
    "stac_item_id",
    "acquisition_datetime",
    "download_status",
)


@dataclass(frozen=True)
class SensorAssignmentResult:
  """Outputs and metrics produced by M07."""

  sampling_plan_gdf: gpd.GeoDataFrame
  groups_df: pd.DataFrame
  selected_df: pd.DataFrame
  reserve_df: pd.DataFrame
  availability_df: pd.DataFrame
  manifest_df: pd.DataFrame
  replacements_made: int


def _solve_stratum_assignment_milp(
    candidates_df: pd.DataFrame,
    *,
    target_cbers_excl: int,
    target_sentinel_excl: int,
    target_pairs: int,
    rng: np.random.Generator,
) -> dict[str, str]:
  """Assigns `cbers`, `sentinel`, or `both` inside one `(split, class)` stratum.

  Uses Section 11.3 binary formulation `z_{i,C} + z_{i,S} + z_{i,P} <= 1`
  with:
    - Unavailable sensor options fixed to 0.
    - Strict priority hierarchy `both > process > mapped_surface` (and
      already-selected priority AOIs favored over reserve).
    - Randomized small weights so test pair selection and flexible exclusive
      distribution remain unbiased across eligible locations & groups.
    - Soft source-origin balance term avoiding systematic concentration of
      `both` or `process` in a single sensor.

  Returns:
    Mapping `aoi_id -> sensor_assignment` (`"cbers"`, `"sentinel"`, `"both"`)
    for the assigned AOIs.

  Raises:
    RuntimeError: If the stratum cannot satisfy the requested quotas.
  """
  n = len(candidates_df)
  total_needed = target_cbers_excl + target_sentinel_excl + target_pairs
  if n < total_needed:
    raise RuntimeError(
        f"Insufficient eligible candidates ({n}) for stratum quota ({total_needed})."
    )

  # Variables: z_c[0..n-1], z_s[n..2n-1], z_p[2n..3n-1], bal_pos, bal_neg
  off_c = 0
  off_s = n
  off_p = 2 * n
  idx_bpos = 3 * n
  idx_bneg = 3 * n + 1
  n_vars = 3 * n + 2

  lb = np.zeros(n_vars, dtype=float)
  ub = np.zeros(n_vars, dtype=float)
  ub[idx_bpos] = np.inf
  ub[idx_bneg] = np.inf

  integrality = np.ones(n_vars, dtype=int)
  integrality[idx_bpos] = 0
  integrality[idx_bneg] = 0

  # Priority rewards (negative cost in minimization):
  #   both:           -1_000_000
  #   process:          -10_000
  #   mapped_surface:      -100
  #   already selected:     -50 bonus
  #   random tie-break:   [-1.0, 0.0] (guarantees randomized selection among equal-priority AOIs!)
  source_reward = {
      "both": 1_000_000.0,
      "process": 10_000.0,
      "mapped_surface": 100.0,
      "manual_negative_point": 1_000_000.0,
  }

  # Stratified group noise + per-AOI noise so pair selection spreads randomly
  # across groups instead of clustering in one group.
  unique_groups = sorted(
      candidates_df["group_id"].fillna("UNGROUPED").astype(str).unique()
  )
  group_perm = {
      gid: float(rank) / max(1, len(unique_groups))
      for rank, gid in enumerate(rng.permutation(unique_groups))
  }

  c = np.zeros(n_vars, dtype=float)
  c[idx_bpos] = 5.0
  c[idx_bneg] = 5.0

  aoi_ids = candidates_df["aoi_id"].astype(str).tolist()
  is_both_src = (candidates_df["source_type"] == "both").to_numpy(dtype=float)

  for i, row in enumerate(candidates_df.itertuples(index=False)):
    elig_c = bool(row.eligible_cbers)
    elig_s = bool(row.eligible_sentinel)
    elig_p = bool(row.eligible_pair) and (target_pairs > 0)

    if elig_c:
      ub[off_c + i] = 1.0
    if elig_s:
      ub[off_s + i] = 1.0
    if elig_p:
      ub[off_p + i] = 1.0

    base_rew = source_reward.get(str(row.source_type), 100.0)
    sel_bonus = 50.0 if str(row.sampling_status) == STATUS_SELECTED else 0.0
    rnd_c = float(rng.uniform(0.0, 1.0))
    rnd_s = float(rng.uniform(0.0, 1.0))
    gid = str(row.group_id) if pd.notna(row.group_id) else "UNGROUPED"
    rnd_p = 0.5 * group_perm[gid] + 0.5 * float(rng.uniform(0.0, 1.0))

    c[off_c + i] = -(base_rew + sel_bonus + rnd_c)
    c[off_s + i] = -(base_rew + sel_bonus + rnd_s)
    c[off_p + i] = -(base_rew + sel_bonus + rnd_p)

  rows_a: list[np.ndarray] = []
  lhs: list[float] = []
  rhs: list[float] = []

  def add_con(vec: np.ndarray, lo: float, hi: float) -> None:
    rows_a.append(vec)
    lhs.append(lo)
    rhs.append(hi)

  # 1. Each AOI gets at most one assignment: z_c + z_s + z_p <= 1
  for i in range(n):
    vec = np.zeros(n_vars, dtype=float)
    vec[off_c + i] = 1.0
    vec[off_s + i] = 1.0
    vec[off_p + i] = 1.0
    add_con(vec, 0.0, 1.0)

  # 2. Exact exclusive CBERS quota
  vec_c = np.zeros(n_vars, dtype=float)
  vec_c[off_c : off_c + n] = 1.0
  add_con(vec_c, float(target_cbers_excl), float(target_cbers_excl))

  # 3. Exact exclusive Sentinel quota
  vec_s = np.zeros(n_vars, dtype=float)
  vec_s[off_s : off_s + n] = 1.0
  add_con(vec_s, float(target_sentinel_excl), float(target_sentinel_excl))

  # 4. Exact pair quota
  vec_p = np.zeros(n_vars, dtype=float)
  vec_p[off_p : off_p + n] = 1.0
  add_con(vec_p, float(target_pairs), float(target_pairs))

  # 5. Soft balance of `both` origin across exclusive CBERS vs Sentinel:
  # sum_i is_both_src[i] * (z_c[i] - z_s[i]) - bal_pos + bal_neg == 0
  vec_bal = np.zeros(n_vars, dtype=float)
  vec_bal[off_c : off_c + n] = is_both_src
  vec_bal[off_s : off_s + n] = -is_both_src
  vec_bal[idx_bpos] = -1.0
  vec_bal[idx_bneg] = 1.0
  add_con(vec_bal, 0.0, 0.0)

  res = milp(
      c=c,
      integrality=integrality,
      bounds=Bounds(lb, ub),
      constraints=LinearConstraint(
          np.vstack(rows_a),
          np.array(lhs, dtype=float),
          np.array(rhs, dtype=float),
      ),
      options={"time_limit": 30.0},
  )
  if not res.success or res.x is None:
    raise RuntimeError(
        f"Sensor assignment MILP infeasible for targets "
        f"(cbers={target_cbers_excl}, sentinel={target_sentinel_excl}, "
        f"pairs={target_pairs}): {res.message}"
    )

  sol = res.x
  assignments: dict[str, str] = {}
  for i, aoi_id in enumerate(aoi_ids):
    if sol[off_p + i] > 0.5:
      assignments[aoi_id] = SENSOR_BOTH
    elif sol[off_c + i] > 0.5:
      assignments[aoi_id] = SENSOR_CBERS
    elif sol[off_s + i] > 0.5:
      assignments[aoi_id] = SENSOR_SENTINEL

  return assignments


def _ensure_positive_stratum_feasible(
    plan: gpd.GeoDataFrame,
    availability_df: pd.DataFrame,
    split_name: str,
    target_cbers_excl: int,
    target_sentinel_excl: int,
    target_pairs: int,
    conflict_checker: LiveGeographicConflictChecker,
    config: SamplingConfig,
    rng: np.random.Generator,
) -> tuple[gpd.GeoDataFrame, pd.DataFrame, int]:
  """Admits reserve positive AOIs (with on-demand STAC checks) if stratum lacks capacity."""
  replacements = 0
  avail = availability_df.copy()

  def _stratum_pool() -> pd.DataFrame:
    sub = plan[
        (plan["split"] == split_name)
        & (plan["class_candidate"] == CLASS_POSITIVE)
        & (plan["sampling_status"].isin([STATUS_SELECTED, STATUS_RESERVE]))
    ][["aoi_id", "source_type", "group_id", "sampling_status"]].merge(
        avail[["aoi_id", "eligible_cbers", "eligible_sentinel", "eligible_pair"]],
        on="aoi_id",
        how="left",
    )
    sub["eligible_cbers"] = sub["eligible_cbers"].fillna(False).astype(bool)
    sub["eligible_sentinel"] = sub["eligible_sentinel"].fillna(False).astype(bool)
    sub["eligible_pair"] = sub["eligible_pair"].fillna(False).astype(bool)
    return sub

  def _is_feasible(sub: pd.DataFrame) -> bool:
    try:
      _solve_stratum_assignment_milp(
          sub,
          target_cbers_excl=target_cbers_excl,
          target_sentinel_excl=target_sentinel_excl,
          target_pairs=target_pairs,
          rng=np.random.default_rng(config.random.seed),
      )
      return True
    except RuntimeError:
      return False

  pool = _stratum_pool()
  if _is_feasible(pool):
    return plan, avail, 0

  # Pull reserve `mapped_surface` candidates in small batches, query STAC on
  # demand, verify live geographic isolation, and admit until stratum is feasible.
  logger.warning(
      "Split '%s' positive stratum requires reserve replacements; admitting "
      "conflict-free reserve candidates with on-demand STAC verification...",
      split_name,
  )
  queried_ids = set(avail["aoi_id"].astype(str).tolist())
  max_attempts = 200
  attempts = 0

  while not _is_feasible(pool) and attempts < max_attempts:
    attempts += 1
    cand_idx, reason = find_positive_replacement(
        plan,
        target_split=split_name,
        conflict_checker=conflict_checker,
        rng=rng,
        max_mapped_per_block=config.sampling.max_mapped_surface_per_block_initial,
    )
    if cand_idx is None or reason is None:
      break

    cand_aoi_id = str(plan.at[cand_idx, "aoi_id"])
    if cand_aoi_id not in queried_ids:
      cand_gdf = plan.loc[[cand_idx], ["aoi_id", "geometry"]]
      stac_res = query_stac_availability(cand_gdf, config, max_workers=2)
      avail = pd.concat([avail, stac_res.availability_df], ignore_index=True)
      queried_ids.add(cand_aoi_id)
      plan = apply_availability_to_plan(plan, stac_res.availability_df)

    cand_avail = avail[avail["aoi_id"] == cand_aoi_id].iloc[0]
    if not (bool(cand_avail["eligible_cbers"]) or bool(cand_avail["eligible_sentinel"])):
      plan.at[cand_idx, "sampling_status"] = STATUS_EXCLUDED
      plan.at[cand_idx, "exclusion_reason"] = REJECTION_NO_AVAILABLE_SCENE
      continue

    # Admit into target_split and update live geographic conflict tracker immediately.
    plan.at[cand_idx, "split"] = split_name
    plan.at[cand_idx, "sampling_status"] = STATUS_SELECTED
    plan.at[cand_idx, "selection_reason"] = reason
    plan.at[cand_idx, "exclusion_reason"] = None
    if pd.isna(plan.at[cand_idx, "group_id"]):
      plan.at[cand_idx, "group_id"] = f"GRP_{plan.at[cand_idx, 'block_id']}"
    conflict_checker.register_aoi(
        row_idx=int(plan.at[cand_idx, "row"]),
        col_idx=int(plan.at[cand_idx, "col"]),
        block_id=str(plan.at[cand_idx, "block_id"]),
        split=split_name,
        geometry=plan.at[cand_idx, "geometry"],
        is_mapped_surface=(str(plan.at[cand_idx, "source_type"]) == "mapped_surface"),
    )
    replacements += 1
    pool = _stratum_pool()

  return plan, avail, replacements


def assign_sensors_and_build_manifest(
    sampling_plan_gdf: gpd.GeoDataFrame,
    groups_df: pd.DataFrame,
    availability_df: pd.DataFrame,
    processes_gdf: gpd.GeoDataFrame,
    config: SamplingConfig,
) -> SensorAssignmentResult:
  """Executes M07 sensor assignment, test pairing, and manifest generation.

  Args:
    sampling_plan_gdf: GeoDataFrame after M05 & M06.
    groups_df: Group summary DataFrame after M05.
    availability_df: STAC availability DataFrame from M06.
    processes_gdf: Candidate processes GeoDataFrame for live replacement checks.
    config: Loaded SamplingConfig.

  Returns:
    SensorAssignmentResult with finalized `sampling_plan_gdf`, `groups_df`,
    `selected_df`, `reserve_df`, updated `availability_df`, and
    `acquisition_manifest` DataFrame (1 row per planned image).
  """
  rng = np.random.default_rng(config.random.seed)
  plan = apply_availability_to_plan(sampling_plan_gdf, availability_df)
  avail = availability_df.copy()
  conflict_checker = LiveGeographicConflictChecker(plan, processes_gdf, config)

  # Reset sensor assignments cleanly.
  plan["sensor_assignment"] = SENSOR_UNASSIGNED

  stratum_specs = [
      (
          "test",
          CLASS_POSITIVE,
          config.sensor_targets.cbers.test_exclusive_positive,
          config.sensor_targets.sentinel.test_exclusive_positive,
          config.pairing.positive_pairs if config.pairing.enabled else 0,
      ),
      (
          "test",
          CLASS_NEGATIVE,
          config.sensor_targets.cbers.test_exclusive_negative,
          config.sensor_targets.sentinel.test_exclusive_negative,
          config.pairing.negative_pairs if config.pairing.enabled else 0,
      ),
      (
          "val",
          CLASS_POSITIVE,
          config.sensor_targets.cbers.val_positive,
          config.sensor_targets.sentinel.val_positive,
          0,
      ),
      (
          "val",
          CLASS_NEGATIVE,
          config.sensor_targets.cbers.val_negative,
          config.sensor_targets.sentinel.val_negative,
          0,
      ),
      (
          "train",
          CLASS_POSITIVE,
          config.sensor_targets.cbers.train_positive,
          config.sensor_targets.sentinel.train_positive,
          0,
      ),
      (
          "train",
          CLASS_NEGATIVE,
          config.sensor_targets.cbers.train_negative,
          config.sensor_targets.sentinel.train_negative,
          0,
      ),
  ]

  total_replacements = 0
  all_assignments: dict[str, str] = {}

  for split_name, cls_name, t_cbers, t_sent, t_pairs in stratum_specs:
    if cls_name == CLASS_POSITIVE:
      plan, avail, rep_cnt = _ensure_positive_stratum_feasible(
          plan=plan,
          availability_df=avail,
          split_name=split_name,
          target_cbers_excl=t_cbers,
          target_sentinel_excl=t_sent,
          target_pairs=t_pairs,
          conflict_checker=conflict_checker,
          config=config,
          rng=rng,
      )
      total_replacements += rep_cnt

    stratum_df = plan[
        (plan["split"] == split_name)
        & (plan["class_candidate"] == cls_name)
        & (plan["sampling_status"].isin([STATUS_SELECTED, STATUS_RESERVE]))
    ][["aoi_id", "source_type", "group_id", "sampling_status"]].merge(
        avail[["aoi_id", "eligible_cbers", "eligible_sentinel", "eligible_pair"]],
        on="aoi_id",
        how="left",
    )
    stratum_df["eligible_cbers"] = stratum_df["eligible_cbers"].fillna(False).astype(bool)
    stratum_df["eligible_sentinel"] = stratum_df["eligible_sentinel"].fillna(False).astype(bool)
    stratum_df["eligible_pair"] = stratum_df["eligible_pair"].fillna(False).astype(bool)

    stratum_assignments = _solve_stratum_assignment_milp(
        stratum_df,
        target_cbers_excl=t_cbers,
        target_sentinel_excl=t_sent,
        target_pairs=t_pairs,
        rng=rng,
    )
    all_assignments.update(stratum_assignments)

    # Sync sampling_status inside this stratum: assigned -> selected;
    # unassigned orbitally-available -> reserve; orbitally-unavailable -> excluded.
    stratum_mask = (plan["split"] == split_name) & (
        plan["class_candidate"] == cls_name
    )
    for idx in plan.index[stratum_mask]:
      aoi_id = str(plan.at[idx, "aoi_id"])
      assigned_sensor = stratum_assignments.get(aoi_id)
      if assigned_sensor is not None:
        plan.at[idx, "sensor_assignment"] = assigned_sensor
        plan.at[idx, "sampling_status"] = STATUS_SELECTED
        plan.at[idx, "exclusion_reason"] = None
        if pd.isna(plan.at[idx, "selection_reason"]) or plan.at[idx, "selection_reason"] is None:
          src_t = str(plan.at[idx, "source_type"])
          plan.at[idx, "selection_reason"] = (
              "PRIMARY_BOTH"
              if src_t == "both"
              else "PRIMARY_PROCESS"
              if src_t == "process"
              else "PRIMARY_NEGATIVE"
              if src_t == "manual_negative_point"
              else "REPLACEMENT_MAPPED_SURFACE"
          )
      else:
        elig_any = bool(plan.at[idx, "eligible_cbers"]) or bool(
            plan.at[idx, "eligible_sentinel"]
        )
        plan.at[idx, "sensor_assignment"] = SENSOR_UNASSIGNED
        if not elig_any and pd.notna(plan.at[idx, "eligible_cbers"]):
          plan.at[idx, "sampling_status"] = STATUS_EXCLUDED
          plan.at[idx, "exclusion_reason"] = REJECTION_NO_AVAILABLE_SCENE
        else:
          plan.at[idx, "sampling_status"] = STATUS_RESERVE
          plan.at[idx, "exclusion_reason"] = REJECTION_QUOTA_NOT_SELECTED

  # Recompute deterministic selection_rank within each split for selected AOIs.
  plan["selection_rank"] = pd.Series([pd.NA] * len(plan), dtype="Int64")
  for split_name in ("train", "val", "test"):
    sel_split = plan[
        (plan["split"] == split_name)
        & (plan["sampling_status"] == STATUS_SELECTED)
    ].sort_values(["source_priority", "aoi_id"])
    for rank, idx in enumerate(sel_split.index, start=1):
      plan.at[idx, "selection_rank"] = rank

  # Update groups_df with final selected counts (adding any new replacement groups).
  updated_groups = groups_df.copy()
  sel_counts = (
      plan[plan["sampling_status"] == STATUS_SELECTED]
      .groupby("group_id")["aoi_id"]
      .count()
      .to_dict()
  )
  updated_groups["selected_count"] = (
      updated_groups["group_id"].map(sel_counts).fillna(0).astype(int)
  )

  # Build acquisition manifest (1 row per planned image, target 1,600 rows).
  avail_lookup = avail.set_index("aoi_id")
  manifest_rows: list[dict[str, object]] = []
  pair_pos_seq = 0
  pair_neg_seq = 0

  selected_plan = plan[plan["sampling_status"] == STATUS_SELECTED].sort_values(
      ["split", "class_candidate", "aoi_id"]
  )
  for row in selected_plan.itertuples(index=False):
    aoi_id = str(row.aoi_id)
    sensor_assign = str(row.sensor_assignment)
    av = avail_lookup.loc[aoi_id]

    if sensor_assign == SENSOR_BOTH:
      if str(row.class_candidate) == CLASS_POSITIVE:
        pair_pos_seq += 1
        pair_id = f"PAIR_POS_{pair_pos_seq:03d}"
      else:
        pair_neg_seq += 1
        pair_id = f"PAIR_NEG_{pair_neg_seq:03d}"

      manifest_rows.append({
          "aoi_id": aoi_id,
          "sensor_id": SENSOR_CBERS,
          "split": str(row.split),
          "group_id": str(row.group_id),
          "class_candidate": str(row.class_candidate),
          "source_type": str(row.source_type),
          "pair_id": pair_id,
          "collection_id": config.acquisition.cbers.collection,
          "stac_item_id": str(av["best_pair_cbers_item_id"]),
          "acquisition_datetime": str(av["best_pair_cbers_datetime"]),
          "download_status": "planned",
      })
      manifest_rows.append({
          "aoi_id": aoi_id,
          "sensor_id": SENSOR_SENTINEL,
          "split": str(row.split),
          "group_id": str(row.group_id),
          "class_candidate": str(row.class_candidate),
          "source_type": str(row.source_type),
          "pair_id": pair_id,
          "collection_id": config.acquisition.sentinel.collection,
          "stac_item_id": str(av["best_pair_sentinel_item_id"]),
          "acquisition_datetime": str(av["best_pair_sentinel_datetime"]),
          "download_status": "planned",
      })
    elif sensor_assign == SENSOR_CBERS:
      manifest_rows.append({
          "aoi_id": aoi_id,
          "sensor_id": SENSOR_CBERS,
          "split": str(row.split),
          "group_id": str(row.group_id),
          "class_candidate": str(row.class_candidate),
          "source_type": str(row.source_type),
          "pair_id": None,
          "collection_id": config.acquisition.cbers.collection,
          "stac_item_id": str(av["best_cbers_item_id"]),
          "acquisition_datetime": str(av["best_cbers_datetime"]),
          "download_status": "planned",
      })
    elif sensor_assign == SENSOR_SENTINEL:
      manifest_rows.append({
          "aoi_id": aoi_id,
          "sensor_id": SENSOR_SENTINEL,
          "split": str(row.split),
          "group_id": str(row.group_id),
          "class_candidate": str(row.class_candidate),
          "source_type": str(row.source_type),
          "pair_id": None,
          "collection_id": config.acquisition.sentinel.collection,
          "stac_item_id": str(av["best_sentinel_item_id"]),
          "acquisition_datetime": str(av["best_sentinel_datetime"]),
          "download_status": "planned",
      })

  manifest_df = (
      pd.DataFrame(manifest_rows, columns=list(MANIFEST_COLUMNS))
      .sort_values(["split", "sensor_id", "aoi_id"])
      .reset_index(drop=True)
  )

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

  logger.info(
      "M07 complete: selected_aois=%d, manifest_images=%d (cbers=%d, "
      "sentinel=%d, pairs=%d), replacements=%d.",
      len(selected_df),
      len(manifest_df),
      int((manifest_df["sensor_id"] == SENSOR_CBERS).sum()),
      int((manifest_df["sensor_id"] == SENSOR_SENTINEL).sum()),
      int(manifest_df["pair_id"].dropna().nunique()),
      total_replacements,
  )

  return SensorAssignmentResult(
      sampling_plan_gdf=plan,
      groups_df=updated_groups,
      selected_df=selected_df,
      reserve_df=reserve_df,
      availability_df=avail,
      manifest_df=manifest_df,
      replacements_made=total_replacements,
  )
