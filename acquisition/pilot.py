"""P01: Reproducible pilot sample selection (26 AOIs / 32 images, §3 & §4).

Selects 6 fixed strata from the M08 acquisition manifest (preserving all input
files read-only):
  - 8 positive exclusive CBERS (train)
  - 8 positive exclusive Sentinel (train)
  - 2 negative exclusive CBERS (train)
  - 2 negative exclusive Sentinel (train)
  - 4 positive paired (test -> 8 images)
  - 2 negative paired (test -> 4 images)

Uses lexicographical pre-sorting, `numpy.random.default_rng(seed)`, round-robin
selection across geographic groups, preference for unseen STAC scenes, and
soft case-coverage goals documented in `pilot_case_tags` and `pilot_selection.json`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

PILOT_QUOTAS: dict[str, int] = {
    "exclusive_cbers_positive": 8,
    "exclusive_sentinel_positive": 8,
    "exclusive_cbers_negative": 2,
    "exclusive_sentinel_negative": 2,
    "paired_positive": 4,
    "paired_negative": 2,
}

SENSOR_PREFIX = {"cbers": "CBERS", "sentinel": "SENTINEL"}


@dataclass(frozen=True)
class PilotSelectionResult:
  """Output of P01 reproducible pilot planning."""

  pilot_manifest_df: pd.DataFrame
  selection_metadata: dict[str, Any]


def format_sample_id(sensor_id: str, aoi_id: str) -> str:
  """Builds logical image ID `<SENSOR>_<aoi_id>` (§4)."""
  key = str(sensor_id).strip().lower()
  if key not in SENSOR_PREFIX:
    raise ValueError(f"Unsupported sensor_id: {sensor_id!r}")
  return f"{SENSOR_PREFIX[key]}_{aoi_id}"


def format_attempt_id(sample_id: str, attempt_number: int = 1) -> str:
  """Builds attempt ID `<sample_id>_A0001` (§4)."""
  if attempt_number < 1:
    raise ValueError(f"attempt_number must be >= 1, got {attempt_number}.")
  return f"{sample_id}_A{attempt_number:04d}"


def _extract_month(dt_str: Any) -> str | None:
  if dt_str is None or (isinstance(dt_str, float) and pd.isna(dt_str)):
    return None
  text = str(dt_str).strip()
  return text[:7] if len(text) >= 7 else None


def _select_round_robin(
    df: pd.DataFrame,
    count: int,
    rng: np.random.Generator,
    used_stac: set[str],
    *,
    case_priorities: list[tuple[str, Any, int]] | None = None,
) -> tuple[list[str], dict[str, list[str]]]:
  """Selects `count` AOIs in shuffled group rounds with soft case-coverage goals.

  Args:
    df: Candidate rows (1 row per AOI) for a single stratum.
    count: Target number of AOIs to select.
    rng: NumPy random generator.
    used_stac: Mutable set of already-chosen STAC item IDs.
    case_priorities: Optional list of `(tag_name, predicate_fn, target_min_count)`
      for soft coverage goals.

  Returns:
    Tuple `(selected_aoi_ids, aoi_id -> list_of_tags)`.
  """
  if len(df) < count:
    raise ValueError(
        f"Insufficient candidates in stratum: requested {count}, available {len(df)}."
    )

  work = df.sort_values("aoi_id").copy()
  groups = sorted(work["group_id"].astype(str).unique().tolist())
  shuffled_groups = list(rng.permutation(groups))
  group_queues: dict[str, list[dict[str, Any]]] = {}
  for gid in shuffled_groups:
    sub = work[work["group_id"].astype(str) == gid].sort_values("aoi_id")
    order = rng.permutation(len(sub))
    group_queues[gid] = [sub.iloc[int(i)].to_dict() for i in order]

  selected_rows: list[dict[str, Any]] = []
  selected_ids: set[str] = set()
  tag_counts: dict[str, int] = {name: 0 for name, _, _ in (case_priorities or [])}
  used_months: set[str] = set()

  def _record(row: dict[str, Any]) -> None:
    aoi_id = str(row["aoi_id"])
    selected_ids.add(aoi_id)
    selected_rows.append(row)
    used_stac.add(str(row["stac_item_id"]))
    month = _extract_month(row.get("acquisition_datetime"))
    if month:
      used_months.add(month)
    for tag, pred, _ in (case_priorities or []):
      if pred(row):
        tag_counts[tag] += 1

  # Pass 1: satisfy soft case-coverage goals while preferring unseen groups/STAC/months.
  for tag, pred, target_min in (case_priorities or []):
    while tag_counts[tag] < target_min and len(selected_rows) < count:
      candidates = []
      for gid in shuffled_groups:
        for row in group_queues[gid]:
          aoi_id = str(row["aoi_id"])
          if aoi_id in selected_ids or not pred(row):
            continue
          stac_seen = int(str(row["stac_item_id"]) in used_stac)
          month = _extract_month(row.get("acquisition_datetime"))
          month_seen = int(month in used_months) if month else 1
          group_used = sum(
              1 for r in selected_rows if str(r["group_id"]) == gid
          )
          candidates.append((group_used, stac_seen, month_seen, aoi_id, row))
      if not candidates:
        break
      candidates.sort(key=lambda t: t[:4])
      _record(candidates[0][4])

  # Pass 2: round-robin across shuffled groups preferring unseen STAC items & months.
  while len(selected_rows) < count:
    picked_in_round = False
    for gid in shuffled_groups:
      if len(selected_rows) >= count:
        break
      avail = [r for r in group_queues[gid] if str(r["aoi_id"]) not in selected_ids]
      if not avail:
        continue
      avail.sort(
          key=lambda r: (
              int(str(r["stac_item_id"]) in used_stac),
              int((_extract_month(r.get("acquisition_datetime")) or "") in used_months),
              str(r["aoi_id"]),
          )
      )
      _record(avail[0])
      picked_in_round = True
    if not picked_in_round:
      break

  aoi_tags: dict[str, list[str]] = {}
  for row in selected_rows:
    aoi_id = str(row["aoi_id"])
    tags: list[str] = []
    for tag, pred, _ in (case_priorities or []):
      if pred(row):
        tags.append(tag)
    month = _extract_month(row.get("acquisition_datetime"))
    if month:
      tags.append(f"month:{month}")
    if bool(row.get("_shared_cross_split", False)):
      tags.append("shared_scene_cross_split")
    aoi_tags[aoi_id] = sorted(set(tags))

  return [str(r["aoi_id"]) for r in selected_rows], aoi_tags


def plan_pilot(
    manifest_df: pd.DataFrame,
    availability_df: pd.DataFrame | None = None,
    *,
    seed: int = 42,
) -> PilotSelectionResult:
  """Selects the reproducible 26 AOI / 32 image pilot manifest (P01).

  Args:
    manifest_df: M08 `acquisition_manifest.parquet` (1,600 rows).
    availability_df: Optional M06 `availability.parquet` for scene-count,
      pair-delta, and cloud-cover case tags.
    seed: Reproducibility seed (default 42).

  Returns:
    PilotSelectionResult with 32-row `pilot_manifest_df` and `selection_metadata`.
  """
  required_cols = {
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
  }
  missing = required_cols - set(manifest_df.columns)
  if missing:
    raise ValueError(f"Manifest missing required columns: {sorted(missing)}")

  work = manifest_df.copy()
  # Flag STAC scenes shared across >1 split for case-coverage diversity.
  splits_per_item = work.groupby("stac_item_id")["split"].nunique()
  shared_items = set(splits_per_item[splits_per_item > 1].index.astype(str))
  work["_shared_cross_split"] = work["stac_item_id"].astype(str).isin(shared_items)

  if availability_df is not None:
    avail_cols = [
        c
        for c in (
            "aoi_id",
            "cbers_scene_count",
            "sentinel_scene_count",
            "best_cbers_cloud_cover",
            "best_sentinel_cloud_cover",
            "best_pair_delta_days",
        )
        if c in availability_df.columns
    ]
    if "aoi_id" in avail_cols:
      work = work.merge(
          availability_df[avail_cols].drop_duplicates("aoi_id"),
          on="aoi_id",
          how="left",
      )

  rng = np.random.default_rng(seed)
  used_stac: set[str] = set()
  chosen_stratum: dict[str, str] = {}
  chosen_tags: dict[str, list[str]] = {}

  is_paired = work["pair_id"].notna() & (work["pair_id"].astype(str).str.strip() != "")

  # 1. Paired test strata (anchor on CBERS rows, require split == 'test').
  paired_cbers = work[
      is_paired & (work["sensor_id"] == "cbers") & (work["split"] == "test")
  ]
  for cls_name, stratum_key in (
      ("positive", "paired_positive"),
      ("negative", "paired_negative"),
  ):
    sub = paired_cbers[paired_cbers["class_candidate"] == cls_name]
    priorities: list[tuple[str, Any, int]] = []
    if cls_name == "positive":
      priorities.extend([
          ("pair_delta_gt_3d", lambda r: pd.notna(r.get("best_pair_delta_days")) and float(r["best_pair_delta_days"]) > 3.0, 1),
          ("pair_delta_le_3d", lambda r: pd.notna(r.get("best_pair_delta_days")) and float(r["best_pair_delta_days"]) <= 3.0, 1),
          ("source_both", lambda r: str(r["source_type"]) == "both", 1),
          ("source_process", lambda r: str(r["source_type"]) == "process", 1),
      ])
    picked, tags = _select_round_robin(
        sub, PILOT_QUOTAS[stratum_key], rng, used_stac, case_priorities=priorities
    )
    for aoi_id in picked:
      chosen_stratum[aoi_id] = stratum_key
      chosen_tags[aoi_id] = tags[aoi_id]
      for s2_id in work.loc[
          (work["aoi_id"] == aoi_id) & (work["sensor_id"] == "sentinel"),
          "stac_item_id",
      ].astype(str):
        used_stac.add(s2_id)

  # 2. Exclusive train strata (§3 table: 20 train AOIs + 6 test AOIs = 26 AOIs).
  exclusive_train = work[~is_paired & (work["split"] == "train")]
  for sensor_id, cls_name, stratum_key in (
      ("cbers", "positive", "exclusive_cbers_positive"),
      ("sentinel", "positive", "exclusive_sentinel_positive"),
      ("cbers", "negative", "exclusive_cbers_negative"),
      ("sentinel", "negative", "exclusive_sentinel_negative"),
  ):
    sub = exclusive_train[
        (exclusive_train["sensor_id"] == sensor_id)
        & (exclusive_train["class_candidate"] == cls_name)
    ]
    priorities = []
    if stratum_key == "exclusive_cbers_positive":
      priorities.extend([
          ("single_cbers_scene", lambda r: pd.notna(r.get("cbers_scene_count")) and int(r["cbers_scene_count"]) == 1, 2),
          ("multi_cbers_scene", lambda r: pd.notna(r.get("cbers_scene_count")) and int(r["cbers_scene_count"]) > 1, 2),
          ("source_both", lambda r: str(r["source_type"]) == "both", 2),
          ("source_process", lambda r: str(r["source_type"]) == "process", 2),
      ])
    elif cls_name == "positive":
      priorities.extend([
          ("source_both", lambda r: str(r["source_type"]) == "both", 2),
          ("source_process", lambda r: str(r["source_type"]) == "process", 2),
      ])
    picked, tags = _select_round_robin(
        sub, PILOT_QUOTAS[stratum_key], rng, used_stac, case_priorities=priorities
    )
    for aoi_id in picked:
      chosen_stratum[aoi_id] = stratum_key
      chosen_tags[aoi_id] = tags[aoi_id]

  pilot_df = manifest_df[manifest_df["aoi_id"].isin(chosen_stratum)].copy()
  pilot_df["sample_id"] = [
      format_sample_id(s, a)
      for s, a in zip(pilot_df["sensor_id"], pilot_df["aoi_id"])
  ]
  pilot_df["pilot_stratum"] = pilot_df["aoi_id"].map(chosen_stratum)
  pilot_df["pilot_case_tags"] = pilot_df["aoi_id"].map(chosen_tags)
  pilot_df = pilot_df.sort_values(
      ["pilot_stratum", "aoi_id", "sensor_id"]
  ).reset_index(drop=True)

  # Summarize soft case-coverage goals for pilot_selection.json.
  all_tags: dict[str, int] = {}
  for tag_list in chosen_tags.values():
    for t in tag_list:
      all_tags[t] = all_tags.get(t, 0) + 1

  months_covered = sorted(
      {m for m in pilot_df["acquisition_datetime"].map(_extract_month) if m}
  )
  case_coverage = [
      {
          "goal": "cbers_pos_single_scene_ge_2",
          "actual": all_tags.get("single_cbers_scene", 0),
          "satisfied": all_tags.get("single_cbers_scene", 0) >= 2,
      },
      {
          "goal": "cbers_pos_multi_scene_ge_2",
          "actual": all_tags.get("multi_cbers_scene", 0),
          "satisfied": all_tags.get("multi_cbers_scene", 0) >= 2,
      },
      {
          "goal": "positive_both_and_process_covered",
          "actual": {
              "both": int((pilot_df["source_type"] == "both").sum()),
              "process": int((pilot_df["source_type"] == "process").sum()),
          },
          "satisfied": (
              (pilot_df["source_type"] == "both").any()
              and (pilot_df["source_type"] == "process").any()
          ),
      },
      {
          "goal": "pair_delta_gt_3d_and_le_3d",
          "actual": {
              "gt_3d": all_tags.get("pair_delta_gt_3d", 0),
              "le_3d": all_tags.get("pair_delta_le_3d", 0),
          },
          "satisfied": (
              all_tags.get("pair_delta_gt_3d", 0) >= 1
              and all_tags.get("pair_delta_le_3d", 0) >= 1
          ),
      },
      {
          "goal": "distinct_months",
          "actual": months_covered,
          "satisfied": len(months_covered) >= 2,
      },
      {
          "goal": "shared_stac_cross_split",
          "actual": all_tags.get("shared_scene_cross_split", 0),
          "satisfied": all_tags.get("shared_scene_cross_split", 0) >= 1,
      },
  ]

  selection_metadata: dict[str, Any] = {
      "seed": int(seed),
      "strategy": "lexicographic_sort_round_robin_groups_unseen_stac_with_soft_case_goals",
      "planned_aois": int(pilot_df["aoi_id"].nunique()),
      "planned_images": int(len(pilot_df)),
      "strata_counts_aois": pilot_df.drop_duplicates("aoi_id")["pilot_stratum"]
      .value_counts()
      .to_dict(),
      "distinct_stac_items": int(pilot_df["stac_item_id"].nunique()),
      "sample_ids": pilot_df["sample_id"].tolist(),
      "aoi_ids": sorted(pilot_df["aoi_id"].unique().tolist()),
      "pair_ids": sorted(pilot_df["pair_id"].dropna().unique().tolist()),
      "case_coverage": case_coverage,
  }
  return PilotSelectionResult(
      pilot_manifest_df=pilot_df,
      selection_metadata=selection_metadata,
  )


# Backwards-compatible alias
def select_pilot_manifest(
    manifest_df: pd.DataFrame,
    availability_df: pd.DataFrame | None = None,
    *,
    seed: int = 42,
) -> pd.DataFrame:
  """Returns only the 32-row pilot manifest DataFrame."""
  return plan_pilot(manifest_df, availability_df, seed=seed).pilot_manifest_df


ORDER_PRESETS: dict[str, tuple[str, ...]] = {
    "sentinel-train-first": ("sentinel:train", "cbers:train", "sentinel:*", "cbers:*"),
    "cbers-train-first": ("cbers:train", "sentinel:train", "cbers:*", "sentinel:*"),
    "sentinel-first": ("sentinel:*", "cbers:*"),
    "cbers-first": ("cbers:*", "sentinel:*"),
    "manifest": (),
}


def sort_manifest_by_order(
    manifest_df: pd.DataFrame,
    order: str = "sentinel-train-first",
) -> pd.DataFrame:
  """Orders manifest rows for download/processing according to a preset or rule list.

  Supported presets:
    - ``sentinel-train-first``: Sentinel train -> CBERS train -> remaining Sentinel -> remaining CBERS
    - ``cbers-train-first``: CBERS train -> Sentinel train -> remaining CBERS -> remaining Sentinel
    - ``sentinel-first``: all Sentinel -> all CBERS
    - ``cbers-first``: all CBERS -> all Sentinel
    - ``manifest``: keep original manifest order

  Custom rules can also be passed as comma-separated ``sensor:split`` tokens
  (with ``*`` as wildcard), e.g. ``sentinel:train,cbers:train,sentinel:*,cbers:*``.
  """
  key = str(order).strip().lower()
  if key == "manifest":
    return manifest_df.reset_index(drop=True)

  if key in ORDER_PRESETS:
    raw_rules = ORDER_PRESETS[key]
  else:
    raw_rules = tuple(tok.strip() for tok in key.split(",") if tok.strip())
    if not raw_rules:
      raise ValueError(f"Invalid acquisition order specification: {order!r}")

  parsed_rules: list[tuple[str, str]] = []
  for token in raw_rules:
    if ":" not in token:
      raise ValueError(
          f"Invalid order rule {token!r}; expected 'sensor:split' or preset "
          f"{sorted(ORDER_PRESETS)}."
      )
    s_pat, sp_pat = token.split(":", 1)
    parsed_rules.append((s_pat.strip().lower(), sp_pat.strip().lower()))

  def _rank(sensor: str, split: str) -> int:
    s_norm = str(sensor).strip().lower()
    sp_norm = str(split).strip().lower()
    for idx, (s_pat, sp_pat) in enumerate(parsed_rules):
      s_ok = s_pat == "*" or s_pat == s_norm
      sp_ok = sp_pat == "*" or sp_pat == sp_norm
      if s_ok and sp_ok:
        return idx
    return len(parsed_rules)

  work = manifest_df.copy()
  work["_order_rank"] = [
      _rank(s, sp) for s, sp in zip(work["sensor_id"], work["split"])
  ]
  sort_cols = ["_order_rank", "split", "sensor_id", "aoi_id"]
  work = work.sort_values(sort_cols, kind="mergesort").drop(columns=["_order_rank"])
  return work.reset_index(drop=True)
