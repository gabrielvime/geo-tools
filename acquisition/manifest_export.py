"""Exporter and validator bridging `inventory/` manifests to `dual-stem-model`.

Produces `dataset/manifest.csv` conforming strictly to `dualstem/data/manifest.py`:
  - Columns: `id, sensor, image, mask, group, split, validity, pair`
  - `id`: unique per image (`{aoi_id}_{sensor}`), avoiding collisions on paired AOIs
  - `sensor`: `cbers` | `s2`
  - `split`: `train` | `val` | `test_exclusive` | `test_paired`
  - `pair`: non-empty if and only if `split == "test_paired"`, with exactly one
    `cbers` and one `s2` entry per `pair`
  - No `group` appears in more than one split family (`train`, `val`, `test`)
"""

from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path
from typing import Any

import pandas as pd

DUALSTEM_MANIFEST_COLUMNS = (
    "id",
    "sensor",
    "image",
    "mask",
    "group",
    "split",
    "validity",
    "pair",
)

_SENSOR_MAP = {
    "cbers": "cbers",
    "cbers4a": "cbers",
    "cbers-4a": "cbers",
    "sentinel": "s2",
    "sentinel2": "s2",
    "sentinel-2": "s2",
    "s2": "s2",
}

_SPLIT_FAMILY = {
    "train": "train",
    "val": "val",
    "test_exclusive": "test",
    "test_paired": "test",
}


def normalize_sensor_for_dualstem(sensor_id: str) -> str:
  """Maps inventory sensor IDs (`cbers`, `sentinel`) to `dualstem` (`cbers`, `s2`)."""
  key = str(sensor_id).strip().lower()
  if key not in _SENSOR_MAP:
    raise ValueError(f"Unsupported sensor_id for dualstem manifest: {sensor_id!r}")
  return _SENSOR_MAP[key]


def build_sample_id(aoi_id: str, sensor_id: str) -> str:
  """Builds a unique per-image sample ID (`{aoi_id}_{sensor}`)."""
  sensor = normalize_sensor_for_dualstem(sensor_id)
  return f"{aoi_id}_{sensor}"


def _resolve_split(raw_split: str, pair_id: str) -> str:
  """Maps `train|val|test` + `pair_id` onto `dualstem`'s four split names."""
  s = str(raw_split).strip().lower()
  if s in ("train", "val", "test_exclusive", "test_paired"):
    return s
  if s == "test":
    return "test_paired" if pair_id else "test_exclusive"
  raise ValueError(f"Unsupported split value: {raw_split!r}")


def default_relative_paths(aoi_id: str, sensor_id: str) -> dict[str, str]:
  """Returns canonical relative paths under `dataset/` for image, mask, and validity."""
  sensor_ds = normalize_sensor_for_dualstem(sensor_id)
  folder = "cbers" if sensor_ds == "cbers" else "sentinel"
  sample_id = build_sample_id(aoi_id, sensor_ds)
  return {
      "image": f"processed/{folder}/{sample_id}.tif",
      "mask": f"annotations/masks/{folder}/{sample_id}_mask.tif",
      "validity": f"annotations/validity/{folder}/{sample_id}_validity.tif",
  }


def validate_dualstem_manifest(
    rows: list[dict[str, str]],
    *,
    dataset_root: Path | None = None,
    check_files: bool = False,
) -> list[str]:
  """Validates `dualstem/data/manifest.py` structural invariants on `rows`."""
  errors: list[str] = []
  seen_ids: dict[str, int] = defaultdict(int)
  pair_sensors: dict[str, list[str]] = defaultdict(list)
  group_families: dict[str, set[str]] = defaultdict(set)

  for r in rows:
    sid = r.get("id", "").strip()
    sensor = r.get("sensor", "").strip()
    split = r.get("split", "").strip()
    group = r.get("group", "").strip()
    pair = r.get("pair", "").strip()
    seen_ids[sid] += 1

    if not sid:
      errors.append("Row with empty id.")
    if sensor not in ("cbers", "s2"):
      errors.append(f"{sid}: invalid sensor '{sensor}'.")
    if split not in _SPLIT_FAMILY:
      errors.append(f"{sid}: invalid split '{split}'.")
    if not group:
      errors.append(f"{sid}: empty group.")
    if bool(pair) != (split == "test_paired"):
      errors.append(
          f"{sid}: 'pair' must be non-empty if and only if split == 'test_paired'."
      )
    if pair:
      pair_sensors[pair].append(sensor)
    if split in _SPLIT_FAMILY and group:
      group_families[group].add(_SPLIT_FAMILY[split])

    if check_files and dataset_root is not None:
      for col in ("image", "mask", "validity"):
        rel = r.get(col, "").strip()
        if col == "validity" and not rel:
          continue
        p = Path(rel)
        full = p if p.is_absolute() else dataset_root / p
        if not full.is_file():
          errors.append(f"{sid}: missing {col} file {full}")

  for sid, cnt in seen_ids.items():
    if cnt > 1:
      errors.append(f"Duplicate id '{sid}' ({cnt} occurrences).")

  for pair, sensors in pair_sensors.items():
    if sorted(sensors) != ["cbers", "s2"]:
      errors.append(
          f"Pair '{pair}' must have exactly ['cbers', 's2'], got {sorted(sensors)}."
      )

  for group, fams in group_families.items():
    if len(fams) > 1:
      errors.append(f"Group '{group}' crosses split families: {sorted(fams)}.")

  return errors


def export_dualstem_manifest(
    manifest_df: pd.DataFrame,
    dataset_root: str | Path,
    output_csv: str | Path | None = None,
    *,
    only_accepted: bool = False,
    check_files: bool = False,
) -> tuple[Path, list[dict[str, str]]]:
  """Exports `dataset/manifest.csv` compatible with `dual-stem-model`.

  Args:
    manifest_df: Acquisition manifest (`acquisition_manifest.parquet`) or
      consolidated `samples.parquet` table.
    dataset_root: Root of the consolidated `dataset/` directory.
    output_csv: Destination CSV path (defaults to `<dataset_root>/manifest.csv`).
    only_accepted: If True and `download_status` exists, keep only rows marked
      `acquired` or `confirmed`.
    check_files: If True, verify that every referenced image, mask, and validity
      GeoTIFF exists on disk.

  Returns:
    Tuple `(written_csv_path, exported_rows)`.

  Raises:
    ValueError: If any `dualstem` manifest invariant fails.
  """
  root = Path(dataset_root).expanduser().resolve()
  csv_path = (
      Path(output_csv).expanduser().resolve()
      if output_csv is not None
      else root / "manifest.csv"
  )

  work = manifest_df.copy()
  if only_accepted and "download_status" in work.columns:
    work = work[work["download_status"].isin(["acquired", "confirmed"])].copy()

  rows: list[dict[str, str]] = []
  for rec in work.to_dict("records"):
    aoi_id = str(rec["aoi_id"]).strip()
    sensor = normalize_sensor_for_dualstem(str(rec["sensor_id"]))
    raw_pair = rec.get("pair_id")
    pair = (
        ""
        if raw_pair is None or (isinstance(raw_pair, float) and pd.isna(raw_pair))
        else str(raw_pair).strip()
    )
    split = _resolve_split(str(rec["split"]), pair)
    group = str(rec["group_id"]).strip()
    sample_id = str(rec.get("sample_id") or build_sample_id(aoi_id, sensor)).strip()

    defaults = default_relative_paths(aoi_id, sensor)
    image_rel = _clean_path_field(rec.get("image_path"), defaults["image"])
    mask_rel = _clean_path_field(rec.get("mask_path"), defaults["mask"])
    validity_rel = _clean_path_field(rec.get("validity_path"), defaults["validity"])

    rows.append({
        "id": sample_id,
        "sensor": sensor,
        "image": image_rel,
        "mask": mask_rel,
        "group": group,
        "split": split,
        "validity": validity_rel,
        "pair": pair,
    })

  rows.sort(key=lambda r: (r["split"], r["sensor"], r["id"]))
  errors = validate_dualstem_manifest(
      rows, dataset_root=root, check_files=check_files
  )
  if errors:
    preview = "\n  ".join(errors[:30])
    raise ValueError(
        f"Invalid dualstem manifest ({len(errors)} errors):\n  {preview}"
    )

  csv_path.parent.mkdir(parents=True, exist_ok=True)
  tmp_path = csv_path.with_suffix(".tmp.csv")
  with tmp_path.open("w", newline="", encoding="utf-8") as handle:
    writer = csv.DictWriter(handle, fieldnames=DUALSTEM_MANIFEST_COLUMNS)
    writer.writeheader()
    writer.writerows(rows)
  tmp_path.replace(csv_path)

  return csv_path, rows


def _clean_path_field(value: Any, fallback: str) -> str:
  if value is None or (isinstance(value, float) and pd.isna(value)):
    return fallback
  text = str(value).strip()
  return text if text else fallback
