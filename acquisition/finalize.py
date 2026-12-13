"""Final dataset consolidation, mask hygiene verification, and Dual-Stem export.

Organizes reviewed pilot (or production) acquisitions into the canonical final
dataset layout defined in `documents/documentacao_dataset.tex` and validated
against `dual-stem-model/src/dualstem/data/manifest.py`:

  <output_dir>/
  ├── manifest.csv                                    # Dual-Stem contract
  ├── raw/stac_items/{cbers,sentinel}/*.json
  ├── processed/{cbers,sentinel}/{aoi_id}_{cbers|s2}.tif
  ├── annotations/
  │   ├── vectors/{cbers,sentinel}/{aoi_id}_{cbers|s2}_{mining,cloud}.gpkg
  │   ├── masks/{cbers,sentinel}/{aoi_id}_{cbers|s2}_mask.tif
  │   └── validity/{cbers,sentinel}/{aoi_id}_{cbers|s2}_validity.tif
  ├── splits/{train,val,test_exclusive,test_paired}.csv
  ├── metadata/{samples.parquet,samples.csv,pairs.parquet,pairs.csv,rejected_samples.csv}
  └── quality/{acquisition_audit.json,acquisition_audit.md}
"""

from __future__ import annotations

import csv
import logging
import os
import shutil
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.crs import CRS
from shapely.geometry import box

from acquisition.config import sha256_file, write_strict_json
from acquisition.manifest_export import (
    DUALSTEM_MANIFEST_COLUMNS,
    build_sample_id,
    default_relative_paths,
    export_dualstem_manifest,
    normalize_sensor_for_dualstem,
)
from acquisition.review_workspace import apply_human_review_and_masks

logger = logging.getLogger(__name__)


def _place_file(src: Path, dst: Path, *, copy_files: bool = False) -> None:
  """Places `src` at `dst` using a hardlink (default) or copy, replacing stale dst."""
  if not src.is_file():
    raise FileNotFoundError(f"Expected source artifact not found: {src}")
  dst.parent.mkdir(parents=True, exist_ok=True)
  if dst.exists() or dst.is_symlink():
    dst.unlink()
  if copy_files:
    shutil.copy2(src, dst)
    return
  try:
    os.link(src, dst)
  except OSError:
    shutil.copy2(src, dst)


def _clean_str(value: Any) -> str:
  if value is None or (isinstance(value, float) and pd.isna(value)):
    return ""
  s = str(value).strip()
  return "" if s in ("None", "nan", "NaN") else s


def _resolve_split_and_pairs(
    accepted_rows: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
  """Demotes incomplete `test_paired` pairs to `test_exclusive` so manifest is valid."""
  pair_sensors: dict[str, set[str]] = defaultdict(set)
  for r in accepted_rows:
    pid = _clean_str(r.get("pair_id"))
    if pid:
      pair_sensors[pid].add(normalize_sensor_for_dualstem(str(r["sensor_id"])))

  demotions: list[dict[str, Any]] = []
  for r in accepted_rows:
    raw_split = _clean_str(r.get("split")).lower()
    pid = _clean_str(r.get("pair_id"))
    r["original_split"] = "test_paired" if (raw_split == "test" and pid) else raw_split
    r["original_pair_id"] = pid or None
    r["pair_demotion_reason"] = None

    if pid and pair_sensors[pid] != {"cbers", "s2"}:
      r["pair_id"] = None
      r["split"] = "test_exclusive"
      r["pair_demotion_reason"] = "partner_rejected_or_missing"
      demotions.append({
          "sample_id": r["sample_id"],
          "aoi_id": r["aoi_id"],
          "sensor_id": r["sensor_id"],
          "original_pair_id": pid,
          "original_split": r["original_split"],
          "final_split": "test_exclusive",
          "reason": "partner_rejected_or_missing",
      })
    elif raw_split == "test":
      r["split"] = "test_paired" if pid else "test_exclusive"

  return accepted_rows, demotions


def _verify_exported_sample(
    output_dir: Path,
    sample_row: dict[str, Any],
) -> list[str]:
  """Reopens exported image, mask, validity, and vectors to verify all invariants."""
  errors: list[str] = []
  sid = str(sample_row["id"])
  sensor = str(sample_row["sensor"])
  img_path = output_dir / str(sample_row["image_path"])
  mask_path = output_dir / str(sample_row["mask_path"])
  val_path = output_dir / str(sample_row["validity_path"])

  with rasterio.open(img_path) as si:
    expected_bands = 4 if sensor == "cbers" else 6
    expected_hw = (1920, 1920) if sensor == "cbers" else (384, 384)
    if si.count != expected_bands:
      errors.append(f"{sid}: image band count {si.count} != {expected_bands}")
    if (si.height, si.width) != expected_hw:
      errors.append(f"{sid}: image shape {(si.height, si.width)} != {expected_hw}")
    if si.crs != CRS.from_epsg(10857):
      errors.append(f"{sid}: image CRS {si.crs} != EPSG:10857")
    if si.dtypes[0] != "float32":
      errors.append(f"{sid}: image dtype {si.dtypes[0]} != float32")
    arr = si.read()
    if not np.all(np.isfinite(arr)):
      errors.append(f"{sid}: non-finite values in image")
    img_bounds = si.bounds
    img_transform = si.transform
    img_crs = si.crs

  for label, path in (("mask", mask_path), ("validity", val_path)):
    with rasterio.open(path) as sm:
      if sm.count != 1 or sm.dtypes[0] != "uint8":
        errors.append(f"{sid}: {label} must be 1-band uint8")
      if (sm.height, sm.width) != expected_hw or sm.crs != img_crs:
        errors.append(f"{sid}: {label} grid mismatch with image")
      if any(abs(a - b) > 1e-6 for a, b in zip(tuple(sm.transform)[:6], tuple(img_transform)[:6])):
        errors.append(f"{sid}: {label} affine mismatch with image")
      vals = np.unique(sm.read(1))
      if not set(vals.tolist()).issubset({0, 1}):
        errors.append(f"{sid}: {label} values {vals.tolist()} not binary {{0, 1}}")

  aoi_box = box(*img_bounds).buffer(1e-6)
  for vlabel, col in (("mining_vector", "mining_vector_path"), ("cloud_vector", "cloud_vector_path")):
    vrel = _clean_str(sample_row.get(col))
    if not vrel:
      continue
    vpath = output_dir / vrel
    if not vpath.is_file():
      errors.append(f"{sid}: missing {vlabel} {vpath}")
      continue
    gdf = gpd.read_file(vpath)
    geoms = [g for g in gdf.geometry if g is not None and not g.is_empty]
    for idx, g in enumerate(geoms):
      if not g.is_valid:
        errors.append(f"{sid}: {vlabel} polygon #{idx + 1} is invalid")
      if not aoi_box.contains(g):
        errors.append(f"{sid}: {vlabel} polygon #{idx + 1} extends outside AOI bounds")
    for i in range(len(geoms)):
      for j in range(i + 1, len(geoms)):
        if geoms[i].overlaps(geoms[j]):
          errors.append(f"{sid}: {vlabel} polygons #{i + 1} and #{j + 1} overlap")

  return errors


def _render_audit_markdown(audit: dict[str, Any]) -> str:
  lines = [
      f"# Auditoria do Dataset Consolidado (`{audit['source_run_id']}`)",
      "",
      f"- **Gerado em (UTC):** `{audit['generated_at_utc']}`",
      f"- **Diretório de saída:** `{audit['output_dir']}`",
      f"- **Status da auditoria:** **{audit['audit_status']}** (`{len(audit['verification_errors'])}` erros, `{len(audit['warnings'])}` alertas)",
      f"- **Amostras revisadas (total):** `{audit['counts']['total_reviewed']}` | **Aceitas:** `{audit['counts']['accepted']}` | **Rejeitadas:** `{audit['counts']['rejected']}`",
      "",
      "## 1. Distribuição por partição, sensor e classe confirmada",
      "",
      "| Partição | CBERS (+) | CBERS (-) | Sentinel (+) | Sentinel (-) | Total |",
      "|---|---:|---:|---:|---:|---:|",
  ]
  for split_name, row in audit["split_sensor_class_matrix"].items():
    lines.append(
        f"| `{split_name}` | {row['cbers_positive']} | {row['cbers_negative']} "
        f"| {row['s2_positive']} | {row['s2_negative']} | **{row['total']}** |"
    )

  relabels = audit["reclassified_samples"]
  lines.extend([
      "",
      f"## 2. Reclassificações (`relabel_to_negative` / `relabel_to_positive`): {len(relabels)}",
      "",
  ])
  if relabels:
    lines.append("| Amostra | Original | Confirmada | Motivo / Nota |")
    lines.append("|---|---|---|---|")
    for r in relabels:
      lines.append(
          f"| `{r['sample_id']}` | {r['reclassified_from']} | **{r['confirmed_class']}** | {r['review_note'] or '-'} |"
      )
  else:
    lines.append("_Nenhuma reclassificação registrada._")

  hyg = audit["vector_hygiene_summary"]
  lines.extend([
      "",
      "## 3. Higienização vetorial (reparo topológico, clip na AOI e dissolve)",
      "",
      f"- **Máscaras de mineração:** `{hyg['mining_raw_polygons']}` → `{hyg['mining_final_polygons']}` polígonos disjuntos "
      f"| `{hyg['mining_invalid_repaired']}` geometrias inválidas reparadas "
      f"| `{hyg['mining_overlapping_pairs']}` pares sobrepostos fundidos "
      f"| `{hyg['mining_clipped_count']}` polígonos recortados na borda (`{hyg['mining_area_clipped_m2']:.1f} m²` removidos fora da cena).",
      f"- **Máscaras de nuvens:** `{hyg['cloud_raw_polygons']}` → `{hyg['cloud_final_polygons']}` polígonos disjuntos "
      f"| `{hyg['cloud_invalid_repaired']}` geometrias inválidas reparadas "
      f"| `{hyg['cloud_overlapping_pairs']}` pares sobrepostos fundidos "
      f"| `{hyg['cloud_clipped_count']}` polígonos recortados na borda (`{hyg['cloud_area_clipped_m2']:.1f} m²` removidos fora da cena).",
  ])

  if audit["pair_demotions"]:
    lines.extend(["", "## 4. Pares incompletos rebaixados para `test_exclusive`", ""])
    for d in audit["pair_demotions"]:
      lines.append(
          f"- `{d['sample_id']}` (par original `{d['original_pair_id']}`): rebaixada de `test_paired` para `test_exclusive` ({d['reason']})."
      )

  if audit["rejected_samples"]:
    lines.extend(["", "## 5. Amostras rejeitadas (excluídas do `manifest.csv`)", ""])
    for r in audit["rejected_samples"]:
      lines.append(
          f"- `{r['sample_id']}` ({r['sensor_id']}): `{r['reason_code'] or 'HUMAN_REJECTED'}` — {r['review_note'] or '-'}"
      )

  if audit["warnings"]:
    lines.extend(["", "## 6. Alertas para conferência", ""])
    for w in audit["warnings"]:
      lines.append(f"- ⚠️ {w}")

  lines.append("")
  return "\n".join(lines)


def finalize_dataset_from_run(
    run_dir: Path,
    output_dir: Path,
    *,
    review_json_path: Path | None = None,
    masks_dir: Path | None = None,
    skip_apply_review: bool = False,
    copy_files: bool = False,
) -> dict[str, Any]:
  """Consolidates a reviewed pilot run into the canonical final dataset layout."""
  run_dir = run_dir.expanduser().resolve()
  output_dir = output_dir.expanduser().resolve()

  review_summary: dict[str, Any] | None = None
  if not skip_apply_review:
    review_summary = apply_human_review_and_masks(
        run_dir,
        review_json_path=review_json_path,
        masks_dir=masks_dir,
    )

  samples_df = pd.read_parquet(run_dir / "metadata" / "samples.parquet")
  pairs_path = run_dir / "metadata" / "pairs.parquet"
  raw_pairs_df = pd.read_parquet(pairs_path) if pairs_path.is_file() else pd.DataFrame()

  all_rows = samples_df.to_dict("records")
  accepted_rows = [r for r in all_rows if _clean_str(r.get("attempt_status")) == "accepted"]
  rejected_rows = [r for r in all_rows if _clean_str(r.get("attempt_status")) != "accepted"]

  accepted_rows, pair_demotions = _resolve_split_and_pairs(accepted_rows)

  # Cleanly prepare output subdirectories.
  for sub in (
      "processed/cbers",
      "processed/sentinel",
      "annotations/vectors/cbers",
      "annotations/vectors/sentinel",
      "annotations/masks/cbers",
      "annotations/masks/sentinel",
      "annotations/validity/cbers",
      "annotations/validity/sentinel",
      "raw/stac_items/cbers",
      "raw/stac_items/sentinel",
      "splits",
      "metadata",
      "quality",
  ):
    (output_dir / sub).mkdir(parents=True, exist_ok=True)

  stac_index: dict[str, Path] = {}
  stac_root = run_dir / "stac"
  if stac_root.is_dir():
    for stac_file in stac_root.rglob("*.json"):
      stac_index[stac_file.stem] = stac_file

  final_rows: list[dict[str, Any]] = []
  warnings: list[str] = []
  verification_errors: list[str] = []

  for r in accepted_rows:
    aoi_id = _clean_str(r["aoi_id"])
    sample_id_orig = _clean_str(r["sample_id"])
    attempt_id = _clean_str(r["attempt_id"])
    sensor_orig = _clean_str(r["sensor_id"]).lower()
    sensor_ds = normalize_sensor_for_dualstem(sensor_orig)
    folder = "cbers" if sensor_ds == "cbers" else "sentinel"
    ds_id = build_sample_id(aoi_id, sensor_ds)
    defaults = default_relative_paths(aoi_id, sensor_ds)

    img_dir = run_dir / "processed" / sensor_orig / sample_id_orig / attempt_id
    src_img = (
        run_dir / _clean_str(r.get("image_path"))
        if _clean_str(r.get("image_path"))
        else (
            img_dir / f"{attempt_id}.tif"
            if (img_dir / f"{attempt_id}.tif").is_file()
            else img_dir / "image.tif"
        )
    )
    src_mask = (
        run_dir / _clean_str(r["mining_mask_path"])
        if _clean_str(r.get("mining_mask_path"))
        else run_dir / "annotations" / "masks" / sensor_orig / f"{sample_id_orig}_mining_mask.tif"
    )
    src_val = (
        run_dir / _clean_str(r.get("validity_mask_path"))
        if _clean_str(r.get("validity_mask_path"))
        else run_dir / "quality" / sensor_orig / sample_id_orig / attempt_id / "validity_mask.tif"
    )
    src_mining_vec = (
        run_dir / _clean_str(r.get("mining_vector_path"))
        if _clean_str(r.get("mining_vector_path"))
        else run_dir / "annotations" / "vectors" / sensor_orig / f"{sample_id_orig}_mining.gpkg"
    )
    src_cloud_vec = (
        run_dir / _clean_str(r.get("cloud_vector_path"))
        if _clean_str(r.get("cloud_vector_path"))
        else run_dir / "annotations" / "vectors" / sensor_orig / f"{sample_id_orig}_cloud.gpkg"
    )

    dst_img_rel = defaults["image"]
    dst_mask_rel = defaults["mask"]
    dst_val_rel = defaults["validity"]
    dst_mining_vec_rel = f"annotations/vectors/{folder}/{ds_id}_mining.gpkg"
    dst_cloud_vec_rel = f"annotations/vectors/{folder}/{ds_id}_cloud.gpkg"

    _place_file(src_img, output_dir / dst_img_rel, copy_files=copy_files)
    _place_file(src_mask, output_dir / dst_mask_rel, copy_files=copy_files)
    _place_file(src_val, output_dir / dst_val_rel, copy_files=copy_files)
    if src_mining_vec.is_file():
      _place_file(src_mining_vec, output_dir / dst_mining_vec_rel, copy_files=copy_files)
    if src_cloud_vec.is_file():
      _place_file(src_cloud_vec, output_dir / dst_cloud_vec_rel, copy_files=copy_files)

    # Archive STAC item JSON if present.
    stac_item_id = _clean_str(r.get("stac_item_id"))
    dst_stac_rel = None
    src_stac = stac_index.get(stac_item_id)
    if src_stac is not None and src_stac.is_file():
      dst_stac_rel = f"raw/stac_items/{folder}/{src_stac.name}"
      _place_file(src_stac, output_dir / dst_stac_rel, copy_files=copy_files)

    out_rec = dict(r)
    out_rec["id"] = ds_id
    out_rec["sensor"] = sensor_ds
    out_rec["image_path"] = dst_img_rel
    out_rec["mask_path"] = dst_mask_rel
    out_rec["validity_path"] = dst_val_rel
    out_rec["mining_mask_path"] = dst_mask_rel
    out_rec["validity_mask_path"] = dst_val_rel
    out_rec["mining_vector_path"] = dst_mining_vec_rel if src_mining_vec.is_file() else None
    out_rec["cloud_vector_path"] = dst_cloud_vec_rel if src_cloud_vec.is_file() else None
    out_rec["stac_item_path"] = dst_stac_rel
    out_rec["image_sha256"] = sha256_file(output_dir / dst_img_rel)
    out_rec["mask_sha256"] = sha256_file(output_dir / dst_mask_rel)
    out_rec["validity_sha256"] = sha256_file(output_dir / dst_val_rel)

    # Check semantic anomaly: confirmed_positive with 0 mining pixels.
    if (
        _clean_str(out_rec.get("confirmed_class")) == "positive"
        and int(out_rec.get("mining_pixel_count") or 0) == 0
    ):
      warnings.append(
          f"{out_rec['sample_id']} ({ds_id}) está marcada como confirmed_positive, "
          "mas possui 0 pixels de mineração em mining_mask.gpkg (máscara zerada)."
      )

    verification_errors.extend(_verify_exported_sample(output_dir, out_rec))
    final_rows.append(out_rec)

  # Export and strictly validate Dual-Stem manifest.csv.
  final_df = pd.DataFrame(final_rows)
  manifest_input = final_df.copy()
  manifest_input["sample_id"] = manifest_input["id"]
  manifest_csv, manifest_rows = export_dualstem_manifest(
      manifest_input,
      dataset_root=output_dir,
      output_csv=output_dir / "manifest.csv",
      only_accepted=False,
      check_files=True,
  )

  # Export per-split CSV sub-manifests under splits/.
  for split_name in ("train", "val", "test_exclusive", "test_paired"):
    sub_rows = [mr for mr in manifest_rows if mr["split"] == split_name]
    split_csv = output_dir / "splits" / f"{split_name}.csv"
    with split_csv.open("w", newline="", encoding="utf-8") as handle:
      writer = csv.DictWriter(handle, fieldnames=DUALSTEM_MANIFEST_COLUMNS)
      writer.writeheader()
      writer.writerows(sub_rows)

  # Filter pairs table to surviving complete pairs.
  surviving_pair_ids = {
      _clean_str(r.get("pair_id")) for r in final_rows if _clean_str(r.get("pair_id"))
  }
  final_pairs_df = (
      raw_pairs_df[raw_pairs_df["pair_id"].astype(str).isin(surviving_pair_ids)].copy()
      if not raw_pairs_df.empty and "pair_id" in raw_pairs_df.columns
      else pd.DataFrame()
  )

  # Write metadata tables.
  final_df.to_parquet(output_dir / "metadata" / "samples.parquet", index=False)
  final_df.to_csv(output_dir / "metadata" / "samples.csv", index=False)
  final_pairs_df.to_parquet(output_dir / "metadata" / "pairs.parquet", index=False)
  final_pairs_df.to_csv(output_dir / "metadata" / "pairs.csv", index=False)
  pd.DataFrame(rejected_rows).to_csv(
      output_dir / "metadata" / "rejected_samples.csv", index=False
  )

  # Build audit summary.
  matrix: dict[str, dict[str, int]] = {}
  for split_name in ("train", "val", "test_exclusive", "test_paired"):
    sub = [r for r in final_rows if r["split"] == split_name]
    if not sub:
      continue
    matrix[split_name] = {
        "cbers_positive": sum(1 for r in sub if r["sensor"] == "cbers" and r.get("confirmed_class") == "positive"),
        "cbers_negative": sum(1 for r in sub if r["sensor"] == "cbers" and r.get("confirmed_class") == "negative"),
        "s2_positive": sum(1 for r in sub if r["sensor"] == "s2" and r.get("confirmed_class") == "positive"),
        "s2_negative": sum(1 for r in sub if r["sensor"] == "s2" and r.get("confirmed_class") == "negative"),
        "total": len(sub),
    }

  reclassified = [
      {
          "sample_id": r["sample_id"],
          "id": r["id"],
          "reclassified_from": r.get("reclassified_from"),
          "confirmed_class": r.get("confirmed_class"),
          "review_note": _clean_str(r.get("review_note")),
      }
      for r in final_rows
      if _clean_str(r.get("reclassified_from"))
  ]

  hygiene_summary = {
      "mining_raw_polygons": int(sum(int(r.get("mining_raw_polygons") or 0) for r in final_rows)),
      "mining_final_polygons": int(sum(int(r.get("mining_final_polygons") or 0) for r in final_rows)),
      "mining_invalid_repaired": int(sum(int(r.get("mining_invalid_repaired") or 0) for r in final_rows)),
      "mining_overlapping_pairs": int(sum(int(r.get("mining_overlapping_pairs") or 0) for r in final_rows)),
      "mining_clipped_count": int(sum(int(r.get("mining_clipped_count") or 0) for r in final_rows)),
      "mining_area_clipped_m2": float(sum(float(r.get("mining_area_clipped_m2") or 0.0) for r in final_rows)),
      "cloud_raw_polygons": int(sum(int(r.get("cloud_raw_polygons") or 0) for r in final_rows)),
      "cloud_final_polygons": int(sum(int(r.get("cloud_final_polygons") or 0) for r in final_rows)),
      "cloud_invalid_repaired": int(sum(int(r.get("cloud_invalid_repaired") or 0) for r in final_rows)),
      "cloud_overlapping_pairs": int(sum(int(r.get("cloud_overlapping_pairs") or 0) for r in final_rows)),
      "cloud_clipped_count": int(sum(int(r.get("cloud_clipped_count") or 0) for r in final_rows)),
      "cloud_area_clipped_m2": float(sum(float(r.get("cloud_area_clipped_m2") or 0.0) for r in final_rows)),
  }

  audit: dict[str, Any] = {
      "generated_at_utc": datetime.now(timezone.utc).isoformat(),
      "source_run_id": run_dir.name,
      "source_run_dir": str(run_dir),
      "output_dir": str(output_dir),
      "manifest_csv": str(manifest_csv),
      "manifest_sha256": sha256_file(manifest_csv),
      "audit_status": "PASS" if not verification_errors else "FAIL",
      "counts": {
          "total_reviewed": len(all_rows),
          "accepted": len(final_rows),
          "rejected": len(rejected_rows),
          "complete_pairs": len(surviving_pair_ids),
          "confirmed_positive": sum(1 for r in final_rows if r.get("confirmed_class") == "positive"),
          "confirmed_negative": sum(1 for r in final_rows if r.get("confirmed_class") == "negative"),
          "reclassified": len(reclassified),
      },
      "split_sensor_class_matrix": matrix,
      "vector_hygiene_summary": hygiene_summary,
      "reclassified_samples": reclassified,
      "pair_demotions": pair_demotions,
      "rejected_samples": [
          {
              "sample_id": r["sample_id"],
              "sensor_id": r["sensor_id"],
              "reason_code": _clean_str(r.get("reason_code")),
              "review_note": _clean_str(r.get("review_note")),
          }
          for r in rejected_rows
      ],
      "verification_errors": verification_errors,
      "warnings": warnings,
      "review_apply_summary": review_summary,
  }

  write_strict_json(output_dir / "quality" / "acquisition_audit.json", audit)
  (output_dir / "quality" / "acquisition_audit.md").write_text(
      _render_audit_markdown(audit), encoding="utf-8"
  )

  if verification_errors:
    raise ValueError(
        f"Final dataset verification failed ({len(verification_errors)} errors): "
        + "; ".join(verification_errors[:10])
    )

  return audit
