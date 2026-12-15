"""Split resolution and comprehensive split auditing.

Handles:
  - Resolving final split labels (`auto`, `keep`, `dualstem`, `grouped_random`, `single`)
  - Demoting incomplete `test_paired` pairs to `test_exclusive`
  - Detecting group leakage, AOI leakage, and spatial proximity leakage across splits
  - Auditing class balance, split ratio drift, pair completeness, and goal progress
"""

from __future__ import annotations

import math
import random
from collections import Counter, defaultdict
from typing import Any

from rasterio.crs import CRS
from rasterio.warp import transform as warp_transform

from consolidation.config import ConsolidationConfig


def split_family(split_name: str) -> str:
  """Maps split names onto their leakage-free family (`train`, `val`, `test`, or custom)."""
  s = str(split_name or "").strip().lower()
  if s.startswith("test"):
    return "test"
  if s.startswith("val"):
    return "val"
  if s.startswith("train"):
    return "train"
  return s or "all"


def _sensor_alias(sensor_id: str, cfg: ConsolidationConfig) -> str:
  key = str(sensor_id or "").strip().lower()
  return cfg.packaging.sensor_aliases.get(key, key or "unknown")


def _should_use_dualstem(records: list[dict[str, Any]], cfg: ConsolidationConfig) -> bool:
  if cfg.splits.strategy == "dualstem":
    return True
  if cfg.splits.strategy != "auto":
    return False
  sensors = {_sensor_alias(r.get("sensor_id", ""), cfg) for r in records}
  has_pairs = any(bool(r.get("pair_id")) for r in records)
  return has_pairs and sensors.issubset({"cbers", "s2"})


def _assign_grouped_random(records: list[dict[str, Any]], cfg: ConsolidationConfig) -> None:
  """Assigns splits deterministically by `group_id` matching `cfg.splits.ratios`."""
  ratios = {k: float(v) for k, v in cfg.splits.ratios.items() if float(v) > 0}
  total_w = sum(ratios.values())
  if total_w <= 0:
    for r in records:
      r["final_split"] = "all"
    return

  norm_ratios = {k: v / total_w for k, v in ratios.items()}
  split_names = list(norm_ratios.keys())

  by_group: dict[str, list[dict[str, Any]]] = defaultdict(list)
  for r in records:
    gid = str(r.get("group_id") or r.get("aoi_id") or r["sample_id"])
    by_group[gid].append(r)

  groups = sorted(by_group.keys())
  rng = random.Random(cfg.splits.seed)
  rng.shuffle(groups)
  # Place larger groups first for closer ratio matching.
  groups.sort(key=lambda g: len(by_group[g]), reverse=True)

  total_samples = len(records)
  targets = {s: norm_ratios[s] * total_samples for s in split_names}
  counts = {s: 0 for s in split_names}

  for gid in groups:
    best = max(split_names, key=lambda s: targets[s] - counts[s])
    for r in by_group[gid]:
      r["final_split"] = best
      r["final_pair_id"] = ""
    counts[best] += len(by_group[gid])


def resolve_splits(
    records: list[dict[str, Any]],
    cfg: ConsolidationConfig,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
  """Assigns `final_split` and `final_pair_id` on every included record.

  Returns:
    Tuple `(records, pair_demotions)`.
  """
  demotions: list[dict[str, Any]] = []
  strategy = cfg.splits.strategy
  use_dualstem = _should_use_dualstem(records, cfg)
  rename = {k.lower(): v for k, v in cfg.splits.rename.items()}

  if strategy == "single":
    target = rename.get("all", "all")
    for r in records:
      r["final_split"] = target
      r["final_pair_id"] = ""
      r["pair_demotion_reason"] = ""
    return records, demotions

  if strategy == "grouped_random":
    _assign_grouped_random(records, cfg)
    for r in records:
      r["final_split"] = rename.get(r["final_split"].lower(), r["final_split"])
      r["pair_demotion_reason"] = ""
    return records, demotions

  # `keep`, `dualstem`, or `auto`.
  pair_sensors: dict[str, set[str]] = defaultdict(set)
  for r in records:
    pid = str(r.get("pair_id") or "").strip()
    if pid:
      pair_sensors[pid].add(_sensor_alias(r.get("sensor_id", ""), cfg))

  for r in records:
    raw_split = str(r.get("original_split") or "all").strip().lower()
    pid = str(r.get("pair_id") or "").strip()
    r["pair_demotion_reason"] = ""

    if use_dualstem:
      if pid and pair_sensors[pid] != {"cbers", "s2"}:
        r["final_split"] = "test_exclusive"
        r["final_pair_id"] = ""
        r["pair_demotion_reason"] = "partner_rejected_or_missing"
        demotions.append({
            "sample_id": r["sample_id"],
            "aoi_id": r["aoi_id"],
            "sensor_id": r["sensor_id"],
            "original_pair_id": pid,
            "original_split": "test_paired" if raw_split == "test" else raw_split,
            "final_split": "test_exclusive",
            "reason": "partner_rejected_or_missing",
        })
      elif raw_split == "test":
        r["final_split"] = "test_paired" if pid else "test_exclusive"
        r["final_pair_id"] = pid
      else:
        r["final_split"] = raw_split
        r["final_pair_id"] = pid if raw_split == "test_paired" else ""
    else:
      r["final_split"] = raw_split
      r["final_pair_id"] = pid if (pid and len(pair_sensors[pid]) >= 2) else ""
      if pid and len(pair_sensors[pid]) < 2:
        r["pair_demotion_reason"] = "partner_rejected_or_missing"
        demotions.append({
            "sample_id": r["sample_id"],
            "aoi_id": r["aoi_id"],
            "sensor_id": r["sensor_id"],
            "original_pair_id": pid,
            "original_split": raw_split,
            "final_split": raw_split,
            "reason": "partner_rejected_or_missing",
        })

    r["final_split"] = rename.get(r["final_split"].lower(), r["final_split"])

  return records, demotions


def _find_spatial_leakage(
    records: list[dict[str, Any]],
    threshold_m: float,
) -> list[dict[str, Any]]:
  """Finds pairs of samples in different split families closer than `threshold_m`."""
  if threshold_m <= 0.0:
    return []

  # Deduplicate by (aoi_id, family) so paired sensors on the same AOI aren't double-counted.
  raw_points: list[tuple[str, str, str, str, float, float]] = []
  seen: set[tuple[str, str]] = set()
  for r in records:
    cx = r.get("centroid_x")
    cy = r.get("centroid_y")
    crs = str(r.get("crs") or "").strip()
    if cx is None or cy is None or not crs:
      continue
    fam = split_family(r.get("final_split", ""))
    key = (str(r["aoi_id"]), fam)
    if key in seen:
      continue
    seen.add(key)
    raw_points.append((str(r["aoi_id"]), str(r.get("final_split", "")), fam, crs, float(cx), float(cy)))

  if len(raw_points) < 2:
    return []

  # 1. Reproject all centroids to WGS84 (lon, lat), batched by source CRS.
  by_crs: dict[str, list[int]] = defaultdict(list)
  for idx, (_, _, _, crs, _, _) in enumerate(raw_points):
    by_crs[crs].append(idx)

  lons = [0.0] * len(raw_points)
  lats = [0.0] * len(raw_points)
  valid_indices: list[int] = []
  wgs84 = CRS.from_epsg(4326)
  for crs_str, idxs in by_crs.items():
    xs = [raw_points[i][4] for i in idxs]
    ys = [raw_points[i][5] for i in idxs]
    try:
      src_crs = CRS.from_user_input(crs_str)
      tx, ty = (xs, ys) if src_crs == wgs84 else warp_transform(src_crs, wgs84, xs, ys)
      for i, lo, la in zip(idxs, tx, ty):
        if math.isfinite(lo) and math.isfinite(la):
          lons[i] = float(lo)
          lats[i] = float(la)
          valid_indices.append(i)
    except Exception:  # pylint: disable=broad-except
      continue

  if len(valid_indices) < 2:
    return []

  # 2. Project to a local Azimuthal Equidistant metric CRS centered on dataset mean.
  mean_lon = sum(lons[i] for i in valid_indices) / len(valid_indices)
  mean_lat = sum(lats[i] for i in valid_indices) / len(valid_indices)
  metric_crs = CRS.from_proj4(
      f"+proj=aeqd +lat_0={mean_lat:.6f} +lon_0={mean_lon:.6f} +datum=WGS84 +units=m +no_defs"
  )
  mx, my = warp_transform(
      wgs84,
      metric_crs,
      [lons[i] for i in valid_indices],
      [lats[i] for i in valid_indices],
  )
  points: list[tuple[str, str, str, float, float]] = [
      (raw_points[i][0], raw_points[i][1], raw_points[i][2], float(x), float(y))
      for i, x, y in zip(valid_indices, mx, my)
      if math.isfinite(x) and math.isfinite(y)
  ]

  if len(points) < 2:
    return []

  # 3. Grid-hash spatial index with cell size = threshold_m for O(N) lookup.
  cell = float(threshold_m)
  buckets: dict[tuple[int, int], list[int]] = defaultdict(list)
  for idx, (_, _, _, x, y) in enumerate(points):
    buckets[(int(math.floor(x / cell)), int(math.floor(y / cell)))].append(idx)

  leaks: list[dict[str, Any]] = []
  seen_pairs: set[tuple[str, str]] = set()
  for i, (aoi_a, split_a, fam_a, xa, ya) in enumerate(points):
    gx, gy = int(math.floor(xa / cell)), int(math.floor(ya / cell))
    for dx in (-1, 0, 1):
      for dy in (-1, 0, 1):
        for j in buckets.get((gx + dx, gy + dy), ()):
          if j <= i:
            continue
          aoi_b, split_b, fam_b, xb, yb = points[j]
          if fam_a == fam_b:
            continue
          dist = math.hypot(xa - xb, ya - yb)
          if dist < threshold_m:
            pkey = (min(aoi_a, aoi_b), max(aoi_a, aoi_b))
            if pkey in seen_pairs:
              continue
            seen_pairs.add(pkey)
            leaks.append({
                "aoi_a": aoi_a,
                "split_a": split_a,
                "aoi_b": aoi_b,
                "split_b": split_b,
                "distance_m": round(dist, 1),
            })
  leaks.sort(key=lambda item: item["distance_m"])
  return leaks


def audit_splits(
    records: list[dict[str, Any]],
    cfg: ConsolidationConfig,
    *,
    pair_demotions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
  """Audits split balance, group/AOI/spatial leakage, pairs, and goal coverage."""
  errors: list[str] = []
  warnings: list[str] = []

  group_families: dict[str, set[str]] = defaultdict(set)
  aoi_families: dict[str, set[str]] = defaultdict(set)
  pair_members: dict[str, list[dict[str, Any]]] = defaultdict(list)
  split_counts: Counter = Counter()
  family_counts: Counter = Counter()
  sensors = sorted({_sensor_alias(r.get("sensor_id", ""), cfg) for r in records})

  # Split × sensor × class matrix.
  matrix: dict[str, dict[str, Any]] = {}
  by_split: dict[str, list[dict[str, Any]]] = defaultdict(list)
  for r in records:
    sp = str(r.get("final_split") or "all")
    fam = split_family(sp)
    by_split[sp].append(r)
    split_counts[sp] += 1
    family_counts[fam] += 1
    gid = str(r.get("group_id") or "").strip()
    if gid:
      group_families[gid].add(fam)
    aoi = str(r.get("aoi_id") or "").strip()
    if aoi:
      aoi_families[aoi].add(fam)
    pid = str(r.get("final_pair_id") or "").strip()
    if pid:
      pair_members[pid].append(r)

  ordered_splits = [
      s for s in ("train", "val", "test_exclusive", "test_paired", "test", "all") if s in by_split
  ] + sorted(s for s in by_split if s not in ("train", "val", "test_exclusive", "test_paired", "test", "all"))

  for sp in ordered_splits:
    sub = by_split[sp]
    row: dict[str, Any] = {"total": len(sub)}
    pos_total = sum(1 for r in sub if r.get("confirmed_class") == "positive")
    neg_total = sum(1 for r in sub if r.get("confirmed_class") == "negative")
    row["positive"] = pos_total
    row["negative"] = neg_total
    row["positive_ratio"] = round(pos_total / len(sub), 4) if sub else 0.0
    for s in sensors:
      row[f"{s}_positive"] = sum(
          1 for r in sub if _sensor_alias(r.get("sensor_id", ""), cfg) == s and r.get("confirmed_class") == "positive"
      )
      row[f"{s}_negative"] = sum(
          1 for r in sub if _sensor_alias(r.get("sensor_id", ""), cfg) == s and r.get("confirmed_class") == "negative"
      )
    matrix[sp] = row
    if pos_total == 0 or neg_total == 0:
      warnings.append(
          f"Split '{sp}' has single-class distribution (positive={pos_total}, negative={neg_total})."
      )

  # 1. Group leakage.
  group_leaks = [
      {"group_id": gid, "families": sorted(fams)}
      for gid, fams in sorted(group_families.items())
      if len(fams) > 1
  ]
  if group_leaks:
    errors.append(
        f"Group leakage detected: {len(group_leaks)} group(s) appear across multiple split families."
    )

  # 2. AOI leakage.
  aoi_leaks = [
      {"aoi_id": aid, "families": sorted(fams)}
      for aid, fams in sorted(aoi_families.items())
      if len(fams) > 1
  ]
  if aoi_leaks:
    errors.append(
        f"AOI leakage detected: {len(aoi_leaks)} AOI(s) appear across multiple split families."
    )

  # 3. Spatial proximity leakage.
  spatial_leaks = _find_spatial_leakage(records, cfg.splits.spatial_leakage_m)
  if spatial_leaks:
    warnings.append(
        f"Spatial proximity alert: {len(spatial_leaks)} cross-split AOI pair(s) closer than "
        f"{cfg.splits.spatial_leakage_m:g} m (closest={spatial_leaks[0]['distance_m']} m)."
    )

  # 4. Pair integrity.
  incomplete_pairs: list[dict[str, Any]] = []
  for pid, members in sorted(pair_members.items()):
    pair_fams = {split_family(m.get("final_split", "")) for m in members}
    pair_sens = sorted(_sensor_alias(m.get("sensor_id", ""), cfg) for m in members)
    if len(members) != 2 or len(set(pair_sens)) != 2:
      incomplete_pairs.append({"pair_id": pid, "sensors": pair_sens, "reason": "expected_two_distinct_sensors"})
      errors.append(f"Pair '{pid}' has invalid sensor set {pair_sens}.")
    elif len(pair_fams) > 1:
      incomplete_pairs.append({"pair_id": pid, "families": sorted(pair_fams), "reason": "split_family_mismatch"})
      errors.append(f"Pair '{pid}' crosses split families {sorted(pair_fams)}.")

  # 5. Split ratio drift (when standard train/val/test families exist).
  ratio_check: dict[str, dict[str, float]] = {}
  total = len(records)
  if total > 0 and cfg.splits.ratios and len(family_counts) > 1:
    r_sum = sum(cfg.splits.ratios.values())
    if r_sum > 0:
      for fam, target_w in cfg.splits.ratios.items():
        expected = target_w / r_sum
        actual = family_counts.get(fam, 0) / total
        diff = actual - expected
        ratio_check[fam] = {
            "expected": round(expected, 4),
            "actual": round(actual, 4),
            "diff": round(diff, 4),
        }
        if abs(diff) > cfg.splits.max_ratio_deviation:
          warnings.append(
              f"Split '{fam}' ratio is {actual:.1%} vs target {expected:.1%} (diff {diff:+.1%})."
          )

  # 6. Annotation goal coverage.
  goal_progress: list[dict[str, Any]] = []
  for sensor, splits in (cfg.splits.goals or {}).items():
    s_alias = _sensor_alias(sensor, cfg)
    for split_key, cls_map in (splits or {}).items():
      fam_target = split_family(split_key)
      for short, cls_name in (("pos", "positive"), ("neg", "negative")):
        target = int((cls_map or {}).get(short) or 0)
        if not target:
          continue
        have = sum(
            1
            for r in records
            if _sensor_alias(r.get("sensor_id", ""), cfg) == s_alias
            and split_family(r.get("final_split", "")) == fam_target
            and r.get("confirmed_class") == cls_name
        )
        goal_progress.append({
            "sensor": sensor,
            "split": split_key,
            "class": cls_name,
            "goal": target,
            "achieved": have,
            "pct": round(100.0 * have / target, 1),
        })
        if have < target:
          warnings.append(
              f"Goal shortfall for {sensor}/{split_key}/{cls_name}: {have}/{target}."
          )

  return {
      "status": "PASS" if not errors else "FAIL",
      "total_samples": total,
      "sensors": sensors,
      "split_counts": dict(split_counts),
      "family_counts": dict(family_counts),
      "matrix": matrix,
      "complete_pairs": len(pair_members) - len(incomplete_pairs),
      "pair_demotions": pair_demotions or [],
      "group_leakage": group_leaks,
      "aoi_leakage": aoi_leaks,
      "spatial_leakage": spatial_leaks[:100],
      "spatial_leakage_total": len(spatial_leaks),
      "ratio_check": ratio_check,
      "goal_progress": goal_progress,
      "errors": errors,
      "warnings": warnings,
  }
