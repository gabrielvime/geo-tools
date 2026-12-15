"""Collects reviewed samples from acquisition runs (non-destructive).

Reads `<run>/metadata/samples.parquet` for every configured run, merges human
review decisions from the Review Hub (`human_review.json`) and resolves every
source artifact path (image, nodata/validity masks, STAC item, QGIS AOI
folder). Source runs and the review workspace are never modified.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import pandas as pd

from consolidation.config import DEFAULT_SENSOR_ALIASES, ConsolidationConfig
from consolidation.splits import split_family
from review.schema import clean_str, resolve_confirmed_class, resolve_processed_image

CONFIDENCE_RANK = {"": 0, "low": 1, "medium": 2, "high": 3}


def _read_samples_table(run_dir: Path) -> pd.DataFrame:
  pq = run_dir / "metadata" / "samples.parquet"
  if pq.is_file():
    return pd.read_parquet(pq)
  csv_path = run_dir / "metadata" / "samples.csv"
  if csv_path.is_file():
    return pd.read_csv(csv_path)
  raise FileNotFoundError(f"No samples table found in {run_dir / 'metadata'}")


def load_review_decisions(paths: list[Path]) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
  """Loads `human_review.json` files (later files override earlier ones)."""
  by_sample: dict[str, dict[str, Any]] = {}
  meta: dict[str, Any] = {}
  for path in paths:
    if not path.is_file():
      continue
    try:
      payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # pylint: disable=broad-except
      continue
    meta = payload.get("review_meta") or meta
    for entry in payload.get("samples") or []:
      sid = clean_str(entry.get("sample_id"))
      if sid:
        by_sample[sid] = entry
  return by_sample, meta


def normalize_decision(review: dict[str, Any] | None, row: dict[str, Any]) -> tuple[str, str]:
  """Returns `(decision, decision_source)` with decision in accepted|rejected|pending."""
  if review:
    dec = clean_str(review.get("decision")).lower()
    if dec in ("accepted", "rejected", "pending"):
      if dec != "pending":
        return dec, "review_hub"
    elif review.get("rejected") or clean_str(review.get("review_status")) == "rejected":
      return "rejected", "review_hub"
    elif clean_str(review.get("review_status")) in ("approved", "accepted"):
      return "accepted", "review_hub"

  status = clean_str(row.get("attempt_status")).lower()
  rev_status = clean_str(row.get("review_status")).lower()
  if rev_status in ("approved", "accepted") or status == "accepted":
    return "accepted", "run_metadata"
  if rev_status == "rejected":
    return "rejected", "run_metadata"
  if status == "rejected":
    return "rejected", "acquisition_qc"
  return "pending", "none"


def _index_stac_items(run_dir: Path) -> dict[str, Path]:
  index: dict[str, Path] = {}
  stac_root = run_dir / "stac"
  if stac_root.is_dir():
    for path in stac_root.rglob("*.json"):
      index.setdefault(path.stem, path)
  return index


def _run_path(run_dir: Path, raw: Any) -> Path | None:
  text = clean_str(raw)
  if not text:
    return None
  p = Path(text)
  return p if p.is_absolute() else run_dir / p


def _locate_aoi_dir(
    workspace_dir: Path | None, sample_id: str, sensor_id: str, class_candidate: str
) -> Path | None:
  if workspace_dir is None:
    return None
  root = workspace_dir / "qgis_aois"
  flat = root / sample_id
  if flat.is_dir():
    return flat
  for cls_dir in (class_candidate, "positive", "negative"):
    cand = root / sensor_id / cls_dir / sample_id
    if cand.is_dir():
      return cand
  return None


def _resolve_source_paths(
    run_dir: Path, row: dict[str, Any], stac_index: dict[str, Path]
) -> dict[str, str]:
  sensor = clean_str(row.get("sensor_id")).lower()
  sample_id = clean_str(row.get("sample_id"))
  attempt_id = clean_str(row.get("attempt_id"), sample_id)
  qual_dir = run_dir / "quality" / sensor / sample_id / attempt_id

  image = _run_path(run_dir, row.get("image_path"))
  if image is None or not image.is_file():
    image = resolve_processed_image(run_dir, sensor, sample_id, attempt_id)
  validity = _run_path(run_dir, row.get("validity_mask_path")) or qual_dir / "validity_mask.tif"
  nodata = _run_path(run_dir, row.get("nodata_mask_path")) or qual_dir / "nodata_mask.tif"
  flags = _run_path(run_dir, row.get("quality_flags_path")) or qual_dir / "quality_flags.tif"
  stac = _run_path(run_dir, row.get("stac_json_path"))
  if stac is None or not stac.is_file():
    stac = stac_index.get(clean_str(row.get("stac_item_id")))

  def _fmt(path: Path | None) -> str:
    return str(path) if path is not None and path.is_file() else ""

  return {
      "src_image": _fmt(image),
      "src_validity": _fmt(validity),
      "src_nodata": _fmt(nodata),
      "src_flags": _fmt(flags),
      "src_stac": _fmt(stac),
  }


def _review_fields(review: dict[str, Any] | None) -> dict[str, Any]:
  review = review or {}
  tags = review.get("tags") or []
  if isinstance(tags, str):
    tags = [t for t in tags.split(";") if t]
  return {
      "cloud_status": clean_str(review.get("cloud_status")).lower(),
      "no_clouds": bool(review.get("no_clouds", False)),
      "candidate_class_review": clean_str(review.get("candidate_class_review")).lower(),
      "review_confidence": clean_str(review.get("review_confidence")).lower(),
      "target_visibility": clean_str(review.get("target_visibility")).lower(),
      "rejection_reason": clean_str(review.get("rejection_reason")),
      "review_tags": ";".join(str(t) for t in tags),
      "review_note": clean_str(review.get("review_note")),
      "visible_change": clean_str(review.get("visible_change")),
      "pair_status": clean_str(review.get("pair_status")),
  }


def _resolve_class(class_candidate: str, class_review: str) -> tuple[str, str]:
  if class_review == "ambiguous":
    orig = "negative" if class_candidate == "negative" else "positive"
    return "ambiguous", orig
  confirmed, reclassified_from = resolve_confirmed_class(class_candidate, class_review or None)
  return confirmed, reclassified_from or ""


def _apply_inclusion_rules(rec: dict[str, Any], cfg: ConsolidationConfig) -> None:
  inc = cfg.inclusion
  rec["included"] = True
  rec["exclusion_reason"] = ""
  if rec["decision"] not in inc.decisions:
    rec["included"] = False
    rec["exclusion_reason"] = f"DECISION_{rec['decision'].upper()}"
    return
  if rec["confirmed_class"] in inc.exclude_classes:
    rec["included"] = False
    rec["exclusion_reason"] = f"CLASS_{rec['confirmed_class'].upper()}"
    return
  needed = CONFIDENCE_RANK.get(inc.min_confidence, 0)
  have = CONFIDENCE_RANK.get(rec.get("review_confidence") or "", 0)
  if needed and have < needed:
    rec["included"] = False
    rec["exclusion_reason"] = "LOW_CONFIDENCE"
    return
  if not rec["src_image"]:
    rec["included"] = False
    rec["exclusion_reason"] = "MISSING_IMAGE"


def resolve_runs(cfg: ConsolidationConfig) -> list[Path]:
  """Returns configured runs or falls back to the review workspace runs list."""
  if cfg.runs:
    return [r.expanduser().resolve() for r in cfg.runs]
  if cfg.review_workspace is not None:
    try:
      from review.server import load_config_for_workspace  # pylint: disable=import-outside-toplevel

      rcfg = load_config_for_workspace(workspace_dir=cfg.review_workspace)
      return [Path(r).expanduser().resolve() for r in rcfg.runs]
    except Exception:  # pylint: disable=broad-except
      return []
  return []


def collect_samples(cfg: ConsolidationConfig) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
  """Collects every sample across runs and merges review decisions.

  Returns:
    Tuple `(records, pair_rows)` where each record is a flat dict with review
    fields, resolved source paths, `included` and `exclusion_reason`.
  """
  runs = resolve_runs(cfg)
  ws = cfg.review_workspace.expanduser().resolve() if cfg.review_workspace else None

  review_paths = [r / "review_workspace" / "human_review.json" for r in runs]
  if ws is not None:
    review_paths.append(ws / "human_review.json")
  reviews, _ = load_review_decisions(review_paths)

  records: list[dict[str, Any]] = []
  pair_rows: list[dict[str, Any]] = []
  seen: set[str] = set()
  keep_cols = list(cfg.packaging.keep_columns)

  for run_dir in runs:
    df = _read_samples_table(run_dir)
    stac_index = _index_stac_items(run_dir)
    pairs_pq = run_dir / "metadata" / "pairs.parquet"
    if pairs_pq.is_file():
      pair_rows.extend(pd.read_parquet(pairs_pq).to_dict("records"))

    for row in df.to_dict("records"):
      sample_id = clean_str(row.get("sample_id"))
      if not sample_id or sample_id in seen:
        continue
      seen.add(sample_id)
      review = reviews.get(sample_id)
      decision, decision_source = normalize_decision(review, row)
      sensor = clean_str(row.get("sensor_id")).lower()
      cls_cand = "negative" if clean_str(row.get("class_candidate")).lower() == "negative" else "positive"
      rev_fields = _review_fields(review)
      confirmed, reclassified_from = _resolve_class(cls_cand, rev_fields["candidate_class_review"])

      rec: dict[str, Any] = {
          "sample_id": sample_id,
          "attempt_id": clean_str(row.get("attempt_id"), sample_id),
          "aoi_id": clean_str(row.get("aoi_id"), sample_id),
          "sensor_id": sensor,
          "source_run": run_dir.name,
          "run_dir": str(run_dir),
          "original_split": clean_str(row.get("split"), "all").lower(),
          "group_id": clean_str(row.get("group_id")) or clean_str(row.get("block_id")) or clean_str(row.get("aoi_id")),
          "pair_id": clean_str(row.get("pair_id")),
          "class_candidate": cls_cand,
          "confirmed_class": confirmed,
          "reclassified_from": reclassified_from,
          "decision": decision,
          "decision_source": decision_source,
          "acquisition_qc_status": clean_str(row.get("attempt_status")).lower(),
          "acquisition_reason_code": clean_str(row.get("reason_code")),
          **rev_fields,
          **_resolve_source_paths(run_dir, row, stac_index),
      }
      aoi_dir = _locate_aoi_dir(ws, sample_id, sensor, cls_cand)
      rec["aoi_dir"] = str(aoi_dir) if aoi_dir is not None else ""
      for col in keep_cols:
        if col in row and col not in rec:
          val = row.get(col)
          rec[f"meta_{col}"] = None if (val is None or (isinstance(val, float) and pd.isna(val))) else val
      _apply_inclusion_rules(rec, cfg)
      records.append(rec)

  return records, pair_rows


def summarize_collection(records: list[dict[str, Any]], goals: dict[str, Any] | None = None) -> dict[str, Any]:
  """Builds readiness counts (decisions per sensor/split/class + goal progress)."""
  by_decision = Counter(r["decision"] for r in records)
  by_sensor: dict[str, Counter] = defaultdict(Counter)
  by_split: dict[str, Counter] = defaultdict(Counter)
  exclusion = Counter(r["exclusion_reason"] for r in records if not r["included"])
  for r in records:
    by_sensor[r["sensor_id"]][r["decision"]] += 1
    by_split[r["original_split"]][r["decision"]] += 1

  goal_rows: list[dict[str, Any]] = []
  for sensor, splits in (goals or {}).items():
    s_key = str(sensor).strip().lower()
    s_alias = DEFAULT_SENSOR_ALIASES.get(s_key, s_key)
    for split, cls_goals in (splits or {}).items():
      fam_target = split_family(split)
      for short, cls_name in (("pos", "positive"), ("neg", "negative")):
        target = int((cls_goals or {}).get(short) or 0)
        if not target:
          continue
        done = sum(
            1 for r in records
            if DEFAULT_SENSOR_ALIASES.get(r["sensor_id"], r["sensor_id"]) == s_alias
            and split_family(r["original_split"]) == fam_target
            and r["confirmed_class"] == cls_name
            and r["included"]
        )
        goal_rows.append({
            "sensor": sensor,
            "split": split,
            "class": cls_name,
            "goal": target,
            "done": done,
            "progress": round(min(1.0, done / target), 4),
        })

  return {
      "total_samples": len(records),
      "included": sum(1 for r in records if r["included"]),
      "excluded": sum(1 for r in records if not r["included"]),
      "decisions": dict(by_decision),
      "by_sensor": {k: dict(v) for k, v in sorted(by_sensor.items())},
      "by_split": {k: dict(v) for k, v in sorted(by_split.items())},
      "exclusion_reasons": dict(exclusion),
      "reclassified": sum(1 for r in records if r["reclassified_from"] and r["included"]),
      "with_qgis_folder": sum(1 for r in records if r["aoi_dir"]),
      "missing_image": sum(1 for r in records if not r["src_image"]),
      "goals": goal_rows,
      "runs": sorted({r["source_run"] for r in records}),
  }
