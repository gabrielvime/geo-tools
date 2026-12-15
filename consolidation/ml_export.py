"""ML manifest export, per-band normalization statistics, and class weights.

Exports:
  - `manifest.csv` (+ `splits/*.csv`) conforming strictly to `dual-stem-model`
  - Rich `manifests/dataset.csv`, `manifests/dataset.parquet`, `manifests/dataset.jsonl`
  - `ml/dataset_stats.json` (per-sensor band mean/std/percentiles + class weights)
  - `ml/class_map.json`
"""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import rasterio

from acquisition.config import write_strict_json
from acquisition.manifest_export import (
    DUALSTEM_MANIFEST_COLUMNS,
    validate_dualstem_manifest,
)
from consolidation.config import ConsolidationConfig


def _fmt_path(output_dir: Path, rel_path: str, path_style: str) -> str:
  if not rel_path:
    return ""
  if path_style == "absolute":
    return str((output_dir / rel_path).resolve())
  return rel_path


def _dualstem_rows(
    records: list[dict[str, Any]],
    output_dir: Path,
    cfg: ConsolidationConfig,
) -> list[dict[str, str]]:
  rows: list[dict[str, str]] = []
  style = cfg.ml_export.path_style
  for r in records:
    sensor_raw = str(r.get("sensor_id") or "").lower()
    sensor = cfg.packaging.sensor_aliases.get(sensor_raw, sensor_raw)
    rows.append({
        "id": str(r["final_id"]),
        "sensor": sensor,
        "image": _fmt_path(output_dir, str(r.get("pkg_image") or ""), style),
        "mask": _fmt_path(output_dir, str(r.get("pkg_mask") or ""), style),
        "group": str(r.get("group_id") or r.get("aoi_id") or r["final_id"]),
        "split": str(r.get("final_split") or "all"),
        "validity": _fmt_path(output_dir, str(r.get("pkg_validity") or ""), style),
        "pair": str(r.get("final_pair_id") or ""),
    })
  rows.sort(key=lambda item: (item["split"], item["sensor"], item["id"]))
  return rows


def _rich_rows(
    records: list[dict[str, Any]],
    output_dir: Path,
    cfg: ConsolidationConfig,
) -> list[dict[str, Any]]:
  style = cfg.ml_export.path_style
  rows: list[dict[str, Any]] = []
  for r in records:
    sensor_raw = str(r.get("sensor_id") or "").lower()
    sensor = cfg.packaging.sensor_aliases.get(sensor_raw, sensor_raw)
    rows.append({
        "id": str(r["final_id"]),
        "sample_id": str(r["sample_id"]),
        "aoi_id": str(r["aoi_id"]),
        "sensor": sensor,
        "split": str(r.get("final_split") or "all"),
        "group": str(r.get("group_id") or r.get("aoi_id") or r["final_id"]),
        "pair": str(r.get("final_pair_id") or ""),
        "confirmed_class": str(r.get("confirmed_class") or "positive"),
        "image": _fmt_path(output_dir, str(r.get("pkg_image") or ""), style),
        "mask": _fmt_path(output_dir, str(r.get("pkg_mask") or ""), style),
        "validity": _fmt_path(output_dir, str(r.get("pkg_validity") or ""), style),
        "mining_vector": _fmt_path(output_dir, str(r.get("pkg_mining_vector") or ""), style),
        "cloud_vector": _fmt_path(output_dir, str(r.get("pkg_cloud_vector") or ""), style),
        "width": int(r.get("width") or 0),
        "height": int(r.get("height") or 0),
        "band_count": int(r.get("band_count") or 0),
        "gsd_m": float(r.get("gsd_m") or 0.0),
        "crs": str(r.get("crs") or ""),
        "valid_fraction": float(r.get("valid_fraction") or 0.0),
        "mining_fraction": float(r.get("mining_fraction") or 0.0),
        "mining_pixel_count": int(r.get("mining_pixel_count") or 0),
        "review_confidence": str(r.get("review_confidence") or ""),
        "review_tags": str(r.get("review_tags") or ""),
    })
  rows.sort(key=lambda item: (item["split"], item["sensor"], item["id"]))
  return rows


def compute_band_statistics(
    records: list[dict[str, Any]],
    output_dir: Path,
    cfg: ConsolidationConfig,
) -> dict[str, Any]:
  """Computes per-sensor band mean, std, min, max, and quantiles on valid pixels."""
  stats_split = str(cfg.ml_export.stats_split or "train").lower()
  selected = [r for r in records if str(r.get("final_split") or "").lower() == stats_split]
  if not selected:
    selected = list(records)

  by_sensor: dict[str, list[dict[str, Any]]] = defaultdict(list)
  for r in selected:
    s_raw = str(r.get("sensor_id") or "").lower()
    s_alias = cfg.packaging.sensor_aliases.get(s_raw, s_raw)
    by_sensor[s_alias].append(r)

  max_px = max(1000, int(cfg.ml_export.max_pixels_per_image or 20000))
  rng = np.random.default_rng(cfg.splits.seed)
  result: dict[str, Any] = {}

  for sensor, s_rows in sorted(by_sensor.items()):
    band_samples: list[list[np.ndarray]] = []
    band_names: list[str] = []
    used = 0

    for r in s_rows:
      img_rel = str(r.get("pkg_image") or "")
      val_rel = str(r.get("pkg_validity") or "")
      img_path = output_dir / img_rel if img_rel else Path(str(r.get("src_image") or ""))
      if not img_path.is_file():
        continue
      with rasterio.open(img_path) as src:
        arr = src.read().astype(np.float32)
        if not band_names:
          descs = [d or f"B{i + 1}" for i, d in enumerate(src.descriptions)]
          band_names = list(descs)
          band_samples = [[] for _ in range(src.count)]

      valid_mask = np.ones((arr.shape[1], arr.shape[2]), dtype=bool)
      if val_rel and (output_dir / val_rel).is_file():
        with rasterio.open(output_dir / val_rel) as sv:
          v = sv.read(1)
          if v.shape == valid_mask.shape:
            valid_mask = v > 0

      valid_idx = np.flatnonzero(valid_mask.ravel())
      if valid_idx.size == 0:
        continue
      if valid_idx.size > max_px:
        valid_idx = rng.choice(valid_idx, size=max_px, replace=False)

      used += 1
      for b_idx in range(min(len(band_samples), arr.shape[0])):
        vals = arr[b_idx].ravel()[valid_idx]
        vals = vals[np.isfinite(vals)]
        if vals.size:
          band_samples[b_idx].append(vals)

    bands_out: list[dict[str, Any]] = []
    for b_idx, chunks in enumerate(band_samples):
      name = band_names[b_idx] if b_idx < len(band_names) else f"B{b_idx + 1}"
      if not chunks:
        bands_out.append({
            "band": name,
            "mean": 0.0,
            "std": 1.0,
            "min": 0.0,
            "max": 0.0,
            "p02": 0.0,
            "p50": 0.0,
            "p98": 0.0,
        })
        continue
      merged = np.concatenate(chunks)
      p02, p50, p98 = np.percentile(merged, [2, 50, 98])
      bands_out.append({
          "band": name,
          "mean": round(float(np.mean(merged)), 6),
          "std": round(float(np.std(merged)), 6),
          "min": round(float(np.min(merged)), 6),
          "max": round(float(np.max(merged)), 6),
          "p02": round(float(p02), 6),
          "p50": round(float(p50), 6),
          "p98": round(float(p98), 6),
      })

    result[sensor] = {
        "stats_split": stats_split,
        "sample_count": used,
        "bands": bands_out,
    }
  return result


def compute_class_weights(
    records: list[dict[str, Any]],
    cfg: ConsolidationConfig,
) -> dict[str, Any]:
  """Computes pixel-level binary class distribution and inverse-frequency weights."""
  stats_split = str(cfg.ml_export.stats_split or "train").lower()
  selected = [r for r in records if str(r.get("final_split") or "").lower() == stats_split]
  if not selected:
    selected = list(records)

  total_valid = sum(int(r.get("valid_pixels") or 0) for r in selected)
  pos_px = sum(int(r.get("mining_valid_pixel_count") or 0) for r in selected)
  neg_px = max(0, total_valid - pos_px)
  denom = max(1, total_valid)

  class_map = cfg.ml_export.class_map or {"background": 0, "mining": 1}
  bg_name = next((k for k, v in class_map.items() if v == 0), "background")
  fg_name = next((k for k, v in class_map.items() if v == 1), "mining")

  bg_frac = neg_px / denom
  fg_frac = pos_px / denom
  n_classes = 2
  bg_weight = (denom / (n_classes * neg_px)) if neg_px > 0 else 1.0
  fg_weight = (denom / (n_classes * pos_px)) if pos_px > 0 else 1.0

  return {
      bg_name: {
          "class_id": 0,
          "pixel_count": int(neg_px),
          "fraction": round(bg_frac, 6),
          "inverse_freq_weight": round(bg_weight, 4),
      },
      fg_name: {
          "class_id": 1,
          "pixel_count": int(pos_px),
          "fraction": round(fg_frac, 6),
          "inverse_freq_weight": round(fg_weight, 4),
      },
  }


def export_ml_manifests(
    records: list[dict[str, Any]],
    output_dir: Path,
    cfg: ConsolidationConfig,
) -> dict[str, Any]:
  """Exports requested ML manifests, per-split CSVs/JSONLs, and training stats."""
  exported_files: dict[str, str] = {}
  errors: list[str] = []
  warnings: list[str] = []
  formats = [f.lower() for f in cfg.ml_export.formats]

  manifests_dir = output_dir / "manifests"
  splits_dir = output_dir / "splits"
  ml_dir = output_dir / "ml"
  manifests_dir.mkdir(parents=True, exist_ok=True)
  splits_dir.mkdir(parents=True, exist_ok=True)
  ml_dir.mkdir(parents=True, exist_ok=True)

  # 1. Dual-Stem contract manifest.csv.
  if "dualstem" in formats:
    ds_rows = _dualstem_rows(records, output_dir, cfg)
    ds_errors = validate_dualstem_manifest(ds_rows, dataset_root=output_dir, check_files=True)
    if ds_errors:
      # If dataset uses non-Dual-Stem sensors/splits, warn rather than crashing generic datasets.
      sensors = {r["sensor"] for r in ds_rows}
      if sensors.issubset({"cbers", "s2"}):
        errors.extend(ds_errors)
      else:
        warnings.append(
            f"Dual-Stem manifest skipped strict check ({len(ds_errors)} issue(s); non-CBERS/S2 sensors)."
        )
    ds_csv = output_dir / "manifest.csv"
    with ds_csv.open("w", newline="", encoding="utf-8") as handle:
      writer = csv.DictWriter(handle, fieldnames=DUALSTEM_MANIFEST_COLUMNS)
      writer.writeheader()
      writer.writerows(ds_rows)
    exported_files["dualstem_manifest_csv"] = ds_csv.relative_to(output_dir).as_posix()

    if cfg.ml_export.per_split_files:
      split_names = sorted({r["split"] for r in ds_rows} | {"train", "val", "test_exclusive", "test_paired"})
      for sp in split_names:
        sub = [r for r in ds_rows if r["split"] == sp]
        if not sub and sp not in ("train", "val", "test_exclusive", "test_paired"):
          continue
        sp_path = splits_dir / f"{sp}.csv"
        with sp_path.open("w", newline="", encoding="utf-8") as handle:
          writer = csv.DictWriter(handle, fieldnames=DUALSTEM_MANIFEST_COLUMNS)
          writer.writeheader()
          writer.writerows(sub)
        exported_files[f"split_{sp}_csv"] = sp_path.relative_to(output_dir).as_posix()

  # 2. Rich ML manifests (CSV, Parquet, JSONL).
  rich = _rich_rows(records, output_dir, cfg)
  rich_df = pd.DataFrame(rich)
  if "csv" in formats:
    csv_path = manifests_dir / "dataset.csv"
    rich_df.to_csv(csv_path, index=False)
    exported_files["ml_csv"] = csv_path.relative_to(output_dir).as_posix()

  if "parquet" in formats:
    pq_path = manifests_dir / "dataset.parquet"
    rich_df.to_parquet(pq_path, index=False)
    exported_files["ml_parquet"] = pq_path.relative_to(output_dir).as_posix()

  if "jsonl" in formats:
    jsonl_path = manifests_dir / "dataset.jsonl"
    with jsonl_path.open("w", encoding="utf-8") as handle:
      for row in rich:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    exported_files["ml_jsonl"] = jsonl_path.relative_to(output_dir).as_posix()
    if cfg.ml_export.per_split_files:
      for sp in sorted({r["split"] for r in rich}):
        sp_jsonl = splits_dir / f"{sp}.jsonl"
        with sp_jsonl.open("w", encoding="utf-8") as handle:
          for row in rich:
            if row["split"] == sp:
              handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        exported_files[f"split_{sp}_jsonl"] = sp_jsonl.relative_to(output_dir).as_posix()

  # 3. Class map & normalization stats.
  class_map_path = ml_dir / "class_map.json"
  write_strict_json(
      class_map_path,
      {
          "class_map": cfg.ml_export.class_map,
          "ignore_index": cfg.masks.ignore_index,
      },
  )
  exported_files["class_map_json"] = class_map_path.relative_to(output_dir).as_posix()

  band_stats = (
      compute_band_statistics(records, output_dir, cfg)
      if cfg.ml_export.compute_band_stats and records
      else {}
  )
  class_weights = (
      compute_class_weights(records, cfg)
      if cfg.ml_export.compute_class_weights and records
      else {}
  )
  stats_path = ml_dir / "dataset_stats.json"
  write_strict_json(
      stats_path,
      {
          "dataset_name": cfg.dataset_name,
          "dataset_version": cfg.dataset_version,
          "stats_split": cfg.ml_export.stats_split,
          "class_map": cfg.ml_export.class_map,
          "ignore_index": cfg.masks.ignore_index,
          "band_stats": band_stats,
          "class_weights": class_weights,
      },
  )
  exported_files["dataset_stats_json"] = stats_path.relative_to(output_dir).as_posix()

  return {
      "exported_files": exported_files,
      "band_stats": band_stats,
      "class_weights": class_weights,
      "errors": errors,
      "warnings": warnings,
  }
