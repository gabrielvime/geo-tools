"""P08: Compact pilot report generator (JSON, Markdown, CSVs, visual plates, gate).

Implements pilot specification §15 and §16:
  - `report/pilot_samples.csv` (exact column contract from §15.4)
  - `report/pilot_bands.csv` (exact column contract from §15.4)
  - `report/pilot_pairs.csv` (exact column contract from §15.4)
  - `report/pilot_report.json` (strict JSON matching §15.3 schema, no NaN/Inf)
  - `report/pilot_report.md` (8-section human-review report matching §15.2)
  - `report/visual_review.pdf` (1 annotated plate per AOI using Pillow; RGB,
    false-color NIR-R-G, and N/V overlay; never modifies scientific arrays!)
  - Automatic gate (`NOT_RUN` / `BLOCKED` / `READY_FOR_REVIEW`); `human_review.decision`
    always stays `"PENDING"`.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import rasterio
from PIL import Image, ImageDraw

from acquisition.config import sha256_file, write_strict_json

PILOT_SAMPLES_COLUMNS = (
    "sample_id",
    "attempt_id",
    "aoi_id",
    "sensor_id",
    "split",
    "group_id",
    "source_type",
    "class_candidate",
    "pair_id",
    "is_initial_plan",
    "is_effective_attempt",
    "stac_item_id",
    "original_stac_item_id",
    "scene_substituted",
    "acquisition_datetime",
    "scene_cloud_cover_raw",
    "scene_cloud_cover_pct",
    "cloud_metadata_status",
    "preview_visibility_score",
    "preview_nodata_fraction",
    "preview_bright_fraction",
    "attempt_status",
    "reason_code",
    "available_scene_count",
    "source_encoding_status",
    "cbers_native_dn_min",
    "cbers_native_dn_max",
    "grid_pass",
    "raw_integrity_pass",
    "nodata_pixel_count",
    "nodata_fraction",
    "nodata_max_distance_m",
    "nodata_max_distance_limit_m",
    "inpaint_applied",
    "inpainted_pixel_count",
    "inpaint_unfilled_count",
    "donor_count_min",
    "gs_inverse_max_abs_error",
    "gs_equivalence_max_abs_error",
    "sam_mean_deg",
    "ergas",
    "gs_comparison_count",
    "cloud_fraction",
    "shadow_fraction",
    "cloud_shadow_fraction",
    "numeric_valid_fraction",
    "valid_fraction",
    "cloud_status",
    "atmospheric_review_status",
    "cloud_shadow_mask_path",
    "cloud_shadow_mask_sha256",
    "manual_cloud_shadow_mask_source",
    "manual_cloud_shadow_mask_path",
    "manual_cloud_shadow_mask_sha256",
    "mining_mask_source",
    "mining_mask_path",
    "mining_mask_sha256",
    "mining_pixel_count",
    "mining_fraction",
    "finite_pass",
    "range_pass",
    "mask_pass",
    "target_visibility",
    "candidate_class_review",
    "review_confidence",
    "review_status",
    "t_p02_stac_s",
    "t_p03_download_s",
    "t_p04_align_s",
    "t_p05_radiometry_s",
    "t_p06_nodata_idw_s",
    "t_p07_export_s",
    "elapsed_seconds",
    "bytes_stored",
    "review_note",
)

PILOT_BANDS_COLUMNS = (
    "sample_id",
    "attempt_id",
    "sensor_id",
    "band_name",
    "source_asset",
    "source_dtype",
    "source_nbits",
    "source_nodata",
    "source_scale",
    "source_offset",
    "applied_scale",
    "applied_offset",
    "encoding_evidence",
    "native_dn_min",
    "native_dn_max",
    "native_invalid_count",
    "native_pixel_count",
    "aligned_invalid_count",
    "stats_valid_count",
    "preclip_min",
    "preclip_p01",
    "preclip_p50",
    "preclip_p99",
    "preclip_max",
    "preclip_mean",
    "preclip_std",
    "clipped_below_zero_count",
    "clipped_above_one_count",
    "clipped_below_zero_fraction",
    "clipped_above_one_fraction",
    "filled_clipped_count",
    "postclip_min",
    "postclip_p01",
    "postclip_p50",
    "postclip_p99",
    "postclip_max",
    "postclip_mean",
    "postclip_std",
)

PILOT_PAIRS_COLUMNS = (
    "pair_id",
    "aoi_id",
    "group_id",
    "class_candidate",
    "cbers_sample_id",
    "sentinel_sample_id",
    "cbers_attempt_id",
    "sentinel_attempt_id",
    "cbers_datetime",
    "sentinel_datetime",
    "delta_seconds",
    "delta_days",
    "footprint_overlap_fraction",
    "common_valid_fraction",
    "shift_adjusted_common_valid_fraction",
    "coregistration_method",
    "tie_points_count",
    "shift_dx_m",
    "shift_dy_m",
    "coregistration_rmse_m",
    "residual_rmse_after_shift_m",
    "visible_change",
    "pair_status",
    "review_note",
)

BLOCKING_CODE_REASONS = {
    "CRS_MISMATCH",
    "GRID_MISMATCH",
    "RADIOMETRY_UNRESOLVED",
    "GS_INVERSE_ERROR",
    "NONFINITE_OUTPUT",
    "OUT_OF_RANGE",
    "EXPORT_INTEGRITY_FAILED",
    "METADATA_INCOMPLETE",
}


def _write_csv(path: Path, columns: tuple[str, ...], rows: list[dict[str, Any]]) -> None:
  path.parent.mkdir(parents=True, exist_ok=True)
  tmp = path.with_suffix(".csv.tmp")
  with tmp.open("w", newline="", encoding="utf-8") as handle:
    writer = csv.DictWriter(handle, fieldnames=columns)
    writer.writeheader()
    for row in rows:
      out = {}
      for col in columns:
        val = row.get(col)
        if val is None or (isinstance(val, float) and np.isnan(val)):
          out[col] = ""
        else:
          out[col] = val
      writer.writerow(out)
  tmp.replace(path)


def _metric_summary(values: list[Any]) -> dict[str, Any]:
  """Computes min/median/max over measurable finite values plus n_valid and n_missing."""
  valid = []
  for v in values:
    if v is None:
      continue
    try:
      f = float(v)
      if np.isfinite(f):
        valid.append(f)
    except (TypeError, ValueError):
      continue
  n_valid = len(valid)
  n_missing = len(values) - n_valid
  if not valid:
    return {"n_valid": 0, "n_missing": n_missing, "min": None, "median": None, "max": None}
  arr = np.asarray(valid, dtype=np.float64)
  return {
      "n_valid": n_valid,
      "n_missing": n_missing,
      "min": float(np.min(arr)),
      "median": float(np.median(arr)),
      "max": float(np.max(arr)),
  }


def _stretch_rgb(chw: np.ndarray, indices: tuple[int, int, int], size: int = 320) -> Image.Image:
  """Creates a 2–98% preview RGB PIL image (visual review only; never modifies arrays)."""
  rgb = np.stack([chw[i] for i in indices], axis=-1).astype(np.float32)
  out = np.zeros_like(rgb, dtype=np.uint8)
  for c in range(3):
    band = rgb[:, :, c]
    finite = band[np.isfinite(band)]
    if finite.size == 0:
      continue
    lo, hi = np.percentile(finite, [2, 98])
    if hi - lo <= 1e-8:
      hi = lo + 1.0
    scaled = np.clip((band - lo) / (hi - lo), 0.0, 1.0) * 255.0
    out[:, :, c] = np.nan_to_num(scaled, nan=0.0).astype(np.uint8)
  return Image.fromarray(out, mode="RGB").resize((size, size), Image.Resampling.BILINEAR)


def _mask_overlay(rgb_img: Image.Image, n_hw: np.ndarray, v_hw: np.ndarray) -> Image.Image:
  """Overlays NoData (red) and other invalid V=0 (yellow) onto an RGB preview."""
  base = np.asarray(rgb_img, dtype=np.uint8).copy()
  size = base.shape[0]
  n_small = np.asarray(
      Image.fromarray((n_hw > 0).astype(np.uint8) * 255).resize(
          (size, size), Image.Resampling.NEAREST
      )
  ) > 0
  v_small = np.asarray(
      Image.fromarray((v_hw > 0).astype(np.uint8) * 255).resize(
          (size, size), Image.Resampling.NEAREST
      )
  ) > 0
  other_inv = (~v_small) & (~n_small)
  base[other_inv] = (0.5 * base[other_inv] + 0.5 * np.array([255, 220, 0])).astype(np.uint8)
  base[n_small] = np.array([255, 40, 40], dtype=np.uint8)
  return Image.fromarray(base, mode="RGB")


def generate_visual_review_pdf(
    sample_rows: list[dict[str, Any]],
    run_dir: Path,
    output_pdf: Path,
) -> Path | None:
  """Generates one compact annotated preview plate per AOI into a single PDF (§15.5)."""
  by_aoi: dict[str, list[dict[str, Any]]] = {}
  for r in sample_rows:
    if r.get("is_effective_attempt"):
      by_aoi.setdefault(str(r["aoi_id"]), []).append(r)

  pages: list[Image.Image] = []
  panel = 280
  pad = 16
  header_h = 56

  for aoi_id in sorted(by_aoi.keys()):
    entries = sorted(by_aoi[aoi_id], key=lambda x: str(x["sensor_id"]))
    n_rows = len(entries)
    page_w = pad * 4 + panel * 3
    page_h = header_h + n_rows * (panel + 36) + pad
    canvas = Image.new("RGB", (page_w, page_h), color=(250, 250, 250))
    draw = ImageDraw.Draw(canvas)

    first = entries[0]
    title = (
        f"AOI: {aoi_id} | split={first['split']} | group={first['group_id']} | "
        f"candidate={first['class_candidate']} ({first['source_type']})"
    )
    draw.text((pad, 14), title, fill=(20, 20, 20))
    draw.text(
        (pad, 34),
        "Stretch: 2-98% preview only (scientific arrays unchanged). Red=N(NoData), Yellow=V=0(quality).",
        fill=(80, 80, 80),
    )

    for row_idx, row in enumerate(entries):
      y0 = header_h + row_idx * (panel + 36)
      sensor = str(row["sensor_id"])
      sid = str(row["sample_id"])
      aid = str(row["attempt_id"])
      img_dir = run_dir / "processed" / sensor / sid / aid
      img_file = img_dir / f"{aid}.tif"
      if not img_file.is_file():
        img_file = img_dir / "image.tif"
      n_file = run_dir / "quality" / sensor / sid / aid / "nodata_mask.tif"
      v_file = run_dir / "quality" / sensor / sid / aid / "validity_mask.tif"

      label = (
          f"{sid} ({aid}) | status={row['attempt_status']} | "
          f"date={str(row.get('acquisition_datetime') or '')[:10]} | "
          f"N={row.get('nodata_fraction')} | V={row.get('valid_fraction')}"
      )
      draw.text((pad, y0), label, fill=(10, 40, 80))

      if img_file.is_file() and n_file.is_file() and v_file.is_file():
        with rasterio.open(img_file) as si, rasterio.open(n_file) as sn, rasterio.open(v_file) as sv:
          arr = si.read()
          n_hw = sn.read(1)
          v_hw = sv.read(1)
        rgb = _stretch_rgb(arr, (0, 1, 2), size=panel)
        fcc = _stretch_rgb(arr, (3, 0, 1), size=panel)  # NIR-R-G
        ovl = _mask_overlay(rgb, n_hw, v_hw)
        canvas.paste(rgb, (pad, y0 + 18))
        canvas.paste(fcc, (pad * 2 + panel, y0 + 18))
        canvas.paste(ovl, (pad * 3 + panel * 2, y0 + 18))
      else:
        draw.rectangle([pad, y0 + 18, page_w - pad, y0 + 18 + panel], outline=(180, 40, 40))
        draw.text(
            (pad + 12, y0 + 40),
            f"No raster exported ({row.get('reason_code') or row.get('attempt_status')})",
            fill=(180, 40, 40),
        )

    pages.append(canvas)

    # Append CBERS Gram-Schmidt before/after visual comparison plate if generated.
    for row in entries:
      if str(row.get("sensor_id")) == "cbers":
        gs_png = run_dir / "report" / "gs_comparisons" / f"{row['sample_id']}_gs_before_after.png"
        if gs_png.is_file():
          with Image.open(gs_png) as g_im:
            pages.append(g_im.convert("RGB"))

  if not pages:
    return None
  output_pdf.parent.mkdir(parents=True, exist_ok=True)
  tmp_pdf = output_pdf.with_suffix(".pdf.tmp")
  pages[0].save(tmp_pdf, format="PDF", save_all=True, append_images=pages[1:])
  tmp_pdf.replace(output_pdf)
  return output_pdf


def build_pilot_reports(
    *,
    run_id: str,
    run_dir: Path,
    code_revision: str,
    config_sha256: str,
    manifest_sha256: str,
    seed: int,
    selection_metadata: dict[str, Any],
    sample_rows: list[dict[str, Any]],
    band_rows: list[dict[str, Any]],
    pair_rows: list[dict[str, Any]],
    cloud_audit: list[dict[str, Any]],
    encoding_variants: list[dict[str, Any]],
    issues: list[dict[str, Any]],
    tests_results: list[dict[str, Any]] | None = None,
    nodata_policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
  """Generates all §15 report deliverables and computes the §16 automatic gate."""
  report_dir = run_dir / "report"
  report_dir.mkdir(parents=True, exist_ok=True)

  samples_csv = report_dir / "pilot_samples.csv"
  bands_csv = report_dir / "pilot_bands.csv"
  pairs_csv = report_dir / "pilot_pairs.csv"
  _write_csv(samples_csv, PILOT_SAMPLES_COLUMNS, sample_rows)
  _write_csv(bands_csv, PILOT_BANDS_COLUMNS, band_rows)
  _write_csv(pairs_csv, PILOT_PAIRS_COLUMNS, pair_rows)

  visual_pdf = (
      generate_visual_review_pdf(sample_rows, run_dir, report_dir / "visual_review.pdf")
      if len(sample_rows) <= 64
      else None
  )

  # Summarize per sensor without mixing radiometric units (§15.1).
  effective = [r for r in sample_rows if r.get("is_effective_attempt")]
  sensor_summary: list[dict[str, Any]] = []
  for sensor in ("cbers", "sentinel"):
    sub = [r for r in effective if r.get("sensor_id") == sensor]
    by_status = pd.Series([r.get("attempt_status") for r in sub]).value_counts().to_dict() if sub else {}
    sensor_summary.append({
        "sensor_id": sensor,
        "planned_images": len(sub),
        "status_counts": by_status,
        "nodata_fraction": _metric_summary([r.get("nodata_fraction") for r in sub]),
        "nodata_max_distance_m": _metric_summary([r.get("nodata_max_distance_m") for r in sub]),
        "numeric_valid_fraction": _metric_summary([r.get("numeric_valid_fraction") for r in sub]),
        "valid_fraction": _metric_summary([r.get("valid_fraction") for r in sub]),
        "atmospheric_review_counts": pd.Series(
            [r.get("atmospheric_review_status") for r in sub]
        ).value_counts().to_dict() if sub else {},
        "inpaint_applied_count": sum(1 for r in sub if r.get("inpaint_applied") is True),
        "elapsed_seconds": _metric_summary([r.get("elapsed_seconds") for r in sub]),
        "bytes_stored_total": int(sum(int(r.get("bytes_stored") or 0) for r in sub)),
    })

  # Per-band summary across processed attempts.
  band_summary: list[dict[str, Any]] = []
  for sensor in ("cbers", "sentinel"):
    s_bands = [b for b in band_rows if b.get("sensor_id") == sensor]
    for bname in sorted({str(b["band_name"]) for b in s_bands}):
      sub = [b for b in s_bands if b["band_name"] == bname]
      band_summary.append({
          "sensor_id": sensor,
          "band_name": bname,
          "n_attempts": len(sub),
          "clipped_below_zero_fraction": _metric_summary(
              [b.get("clipped_below_zero_fraction") for b in sub]
          ),
          "clipped_above_one_fraction": _metric_summary(
              [b.get("clipped_above_one_fraction") for b in sub]
          ),
          "postclip_mean": _metric_summary([b.get("postclip_mean") for b in sub]),
      })

  cbers_eff = [r for r in effective if r.get("sensor_id") == "cbers"]
  cbers_dn_by_band: list[dict[str, Any]] = []
  cbers_bands_all = [b for b in band_rows if b.get("sensor_id") == "cbers"]
  for bname in ("PAN", "R", "G", "B", "NIR"):
    sub_b = [b for b in cbers_bands_all if b.get("band_name") == bname]
    if not sub_b:
      continue
    mins = [float(b["native_dn_min"]) for b in sub_b if b.get("native_dn_min") is not None and np.isfinite(float(b["native_dn_min"]))]
    maxs = [float(b["native_dn_max"]) for b in sub_b if b.get("native_dn_max") is not None and np.isfinite(float(b["native_dn_max"]))]
    cbers_dn_by_band.append({
        "band_name": bname,
        "n_samples": len(sub_b),
        "native_dn_min_global": min(mins) if mins else None,
        "native_dn_max_global": max(maxs) if maxs else None,
        "native_dn_min_median": float(np.median(mins)) if mins else None,
        "native_dn_max_median": float(np.median(maxs)) if maxs else None,
    })

  cbers_native_dn_summary = {
      "global_min": _metric_summary([r.get("cbers_native_dn_min") for r in cbers_eff])["min"],
      "global_max": _metric_summary([r.get("cbers_native_dn_max") for r in cbers_eff])["max"],
      "by_band": cbers_dn_by_band,
  }

  # Stage timing & bottleneck summary by sensor.
  stage_fields = (
      ("t_p02_stac_s", "P02 STAC & RGB Screening"),
      ("t_p03_download_s", "P03 Raw Window Download"),
      ("t_p04_align_s", "P04 Alignment EPSG:10857"),
      ("t_p05_radiometry_s", "P05 Radiometry & GS Fusion"),
      ("t_p06_nodata_idw_s", "P06 NoData & IDW"),
      ("t_p07_export_s", "P07 Export & Verification"),
      ("elapsed_seconds", "Total Per Image"),
  )
  stage_timing_summary: dict[str, list[dict[str, Any]]] = {}
  for sensor in ("cbers", "sentinel"):
    sub = [r for r in effective if r.get("sensor_id") == sensor]
    total_sum = sum(float(r.get("elapsed_seconds") or 0.0) for r in sub)
    rows_t = []
    for col, label in stage_fields:
      stats = _metric_summary([r.get(col) for r in sub])
      stage_sum = sum(
          float(r.get(col))
          for r in sub
          if r.get(col) is not None and np.isfinite(float(r.get(col)))
      )
      pct = (100.0 * stage_sum / total_sum) if total_sum > 0 else None
      rows_t.append({
          "stage": col,
          "label": label,
          "sum_seconds": round(stage_sum, 3),
          "pct_of_total": round(pct, 2) if pct is not None else None,
          **stats,
      })
    stage_timing_summary[sensor] = rows_t

  gs_summary = {
      "inverse_max_abs_error": _metric_summary(
          [r.get("gs_inverse_max_abs_error") for r in cbers_eff]
      ),
      "equivalence_max_abs_error": _metric_summary(
          [r.get("gs_equivalence_max_abs_error") for r in cbers_eff]
      ),
      "sam_mean_deg": _metric_summary([r.get("sam_mean_deg") for r in cbers_eff]),
      "ergas": _metric_summary([r.get("ergas") for r in cbers_eff]),
      "degenerate_count": sum(
          1 for r in sample_rows if r.get("reason_code") == "GS_DEGENERATE_PAN"
      ),
      "before_after_plates_count": len(list((report_dir / "gs_comparisons").glob("*.png")))
      if (report_dir / "gs_comparisons").is_dir()
      else 0,
  }

  pair_summary = {
      "planned_pairs": len(pair_rows),
      "status_counts": pd.Series([p.get("pair_status") for p in pair_rows]).value_counts().to_dict()
      if pair_rows
      else {},
      "delta_days": _metric_summary([p.get("delta_days") for p in pair_rows]),
      "common_valid_fraction": _metric_summary(
          [p.get("common_valid_fraction") for p in pair_rows]
      ),
      "shift_adjusted_common_valid_fraction": _metric_summary(
          [p.get("shift_adjusted_common_valid_fraction") for p in pair_rows]
      ),
      "shift_dx_m": _metric_summary([p.get("shift_dx_m") for p in pair_rows]),
      "shift_dy_m": _metric_summary([p.get("shift_dy_m") for p in pair_rows]),
      "coregistration_rmse_m": _metric_summary(
          [p.get("coregistration_rmse_m") for p in pair_rows]
      ),
      "pairs_detail": [
          {
              "pair_id": p.get("pair_id"),
              "aoi_id": p.get("aoi_id"),
              "delta_days": p.get("delta_days"),
              "tie_points_count": p.get("tie_points_count"),
              "shift_dx_m": p.get("shift_dx_m"),
              "shift_dy_m": p.get("shift_dy_m"),
              "coregistration_rmse_m": p.get("coregistration_rmse_m"),
              "residual_rmse_after_shift_m": p.get("residual_rmse_after_shift_m"),
              "common_valid_fraction": p.get("common_valid_fraction"),
              "shift_adjusted_common_valid_fraction": p.get("shift_adjusted_common_valid_fraction"),
          }
          for p in pair_rows
      ],
  }

  # Mandatory technical checks & automatic gate (§16).
  processed_ok = [
      r for r in effective if r.get("attempt_status") in ("review_pending", "accepted")
  ]
  blockers = [i for i in issues if i.get("severity") == "BLOCKER"]
  failed_unexplained = [
      r
      for r in effective
      if r.get("attempt_status") in ("planned", "failed")
      or r.get("reason_code") in BLOCKING_CODE_REASONS
  ]
  expected_denominator = int(selection_metadata.get("planned_images") or 32)
  checks = [
      {
          "id": "pilot_initial_denominator",
          "scope": "selection",
          "status": "PASS" if len(effective) == expected_denominator else "FAIL",
          "mandatory": True,
          "expected": expected_denominator,
          "actual": len(effective),
          "n_evaluated": len(effective),
          "affected_ids": [],
          "evidence": "pilot_samples.csv effective attempts count",
      },
      {
          "id": "processed_export_integrity",
          "scope": "export",
          "status": "PASS"
          if all(
              r.get("grid_pass") and r.get("finite_pass") and r.get("range_pass") and r.get("mask_pass")
              for r in processed_ok
          )
          else "FAIL",
          "mandatory": True,
          "expected": True,
          "actual": len(processed_ok),
          "n_evaluated": len(processed_ok),
          "affected_ids": [
              r["sample_id"]
              for r in processed_ok
              if not (r.get("grid_pass") and r.get("finite_pass") and r.get("range_pass") and r.get("mask_pass"))
          ],
          "evidence": "Reopened GeoTIFF & mask verification on all processed attempts",
      },
      {
          "id": "zero_blocking_code_issues",
          "scope": "pipeline",
          "status": "PASS" if (not blockers and not failed_unexplained) else "FAIL",
          "mandatory": True,
          "expected": 0,
          "actual": len(blockers) + len(failed_unexplained),
          "n_evaluated": len(effective),
          "affected_ids": [r["sample_id"] for r in failed_unexplained],
          "evidence": "Blocker issues and unexplained/code-failed attempts",
      },
      {
          "id": "human_visual_review",
          "scope": "quality",
          "status": "REVIEW",
          "mandatory": False,
          "expected": "Manual review of visual_review.pdf and pilot_report.md",
          "actual": "PENDING",
          "n_evaluated": len(effective),
          "affected_ids": [],
          "evidence": "Human gate required before any promotion (§16)",
      },
  ]

  if not effective:
    gate = "NOT_RUN"
  elif any(c["mandatory"] and c["status"] != "PASS" for c in checks):
    gate = "BLOCKED"
  else:
    gate = "READY_FOR_REVIEW"

  artifact_paths = [samples_csv, bands_csv, pairs_csv]
  if visual_pdf is not None and visual_pdf.is_file():
    artifact_paths.append(visual_pdf)
  pytest_json = report_dir / "pytest_results.json"
  if tests_results:
    write_strict_json(pytest_json, {"total": len(tests_results), "tests": tests_results})
    artifact_paths.append(pytest_json)
  artifacts = [
      {
          "path": p.relative_to(run_dir).as_posix(),
          "sha256": sha256_file(p),
          "bytes": int(p.stat().st_size),
      }
      for p in artifact_paths
  ]

  manual_masks_registered = [
      {
          "sample_id": r["sample_id"],
          "source": r.get("manual_cloud_shadow_mask_source"),
          "path": r.get("manual_cloud_shadow_mask_path"),
          "sha256": r.get("manual_cloud_shadow_mask_sha256"),
          "cloud_shadow_fraction": r.get("cloud_shadow_fraction"),
          "valid_fraction": r.get("valid_fraction"),
      }
      for r in effective
      if r.get("manual_cloud_shadow_mask_source") not in (None, "", "none")
  ]

  effective_nodata_policy = nodata_policy or {
      "max_fraction": 0.01,
      "max_distance_m_by_sensor": {"cbers": 20.0, "sentinel": 10.0},
  }

  report_json = {
      "schema_version": "1.1",
      "run_id": run_id,
      "code_revision": code_revision,
      "config_sha256": config_sha256,
      "manifest_sha256": manifest_sha256,
      "seed": int(seed),
      "nodata_policy": effective_nodata_policy,
      "planned": {
          "aois": int(selection_metadata.get("planned_aois") or 26),
          "images": expected_denominator,
          "cbers": sum(1 for r in effective if r.get("sensor_id") == "cbers") or 16,
          "sentinel": sum(1 for r in effective if r.get("sensor_id") == "sentinel") or 16,
          "pairs": len(pair_rows) if selection_metadata.get("mode") == "full_dataset" else 6,
      },
      "observed": {
          "effective_attempts": len(effective),
          "total_attempts": len(sample_rows),
          "review_pending": len(processed_ok),
          "rejected": sum(1 for r in effective if r.get("attempt_status") == "rejected"),
          "failed": sum(1 for r in effective if r.get("attempt_status") == "failed"),
          "scenes_substituted": sum(1 for r in effective if r.get("scene_substituted") is True),
          "manual_masks_registered": len(manual_masks_registered),
      },
      "case_coverage": selection_metadata.get("case_coverage", []),
      "tests": tests_results or [],
      "checks": checks,
      "catalog_cloud_audit": cloud_audit,
      "encoding_variants": encoding_variants,
      "cbers_native_dn_summary": cbers_native_dn_summary,
      "sensor_summary": sensor_summary,
      "band_summary": band_summary,
      "gs_summary": gs_summary,
      "stage_timing_summary": stage_timing_summary,
      "manual_masks_summary": manual_masks_registered,
      "pair_summary": pair_summary,
      "attempt_summary": {
          "total_attempts": len(sample_rows),
          "effective_attempts": len(effective),
      },
      "issues": issues,
      "artifacts": artifacts,
      "automatic_gate": gate,
      "human_review": {
          "decision": "PENDING",
          "reviewer": None,
          "date": None,
          "required_changes": [],
          "approved_config_hash": None,
      },
  }

  write_strict_json(report_dir / "pilot_report.json", report_json)
  _write_markdown_report(report_dir / "pilot_report.md", report_json)
  return report_json


def _write_markdown_report(path: Path, r: dict[str, Any]) -> None:
  """Writes the 8-section Markdown pilot report (§15.2)."""
  lines = [
      f"# Pilot Acquisition & Preprocessing Report — `{r['run_id']}`",
      "",
      "## 1. Run Identification",
      f"- **Run ID:** `{r['run_id']}`",
      f"- **Code revision:** `{r['code_revision']}`",
      f"- **Config SHA-256:** `{r['config_sha256']}`",
      f"- **Manifest SHA-256:** `{r['manifest_sha256']}`",
      f"- **Seed:** `{r['seed']}`",
      f"- **Planned:** {r['planned']['aois']} AOIs / {r['planned']['images']} images "
      f"({r['planned']['cbers']} CBERS, {r['planned']['sentinel']} Sentinel, {r['planned']['pairs']} pairs)",
      f"- **Observed:** {r['observed']}",
      "",
      "## 2. Executive Summary & Automatic Gate",
      f"- **Automatic Gate:** **`{r['automatic_gate']}`** (never auto-approved for bulk acquisition)",
      f"- **Human Review Decision:** `{r['human_review']['decision']}`",
      "",
      "| Check | Scope | Mandatory | Status | Actual | Expected |",
      "|---|---|---|---|---|---|",
  ]
  for chk in r["checks"]:
    lines.append(
        f"| `{chk['id']}` | {chk['scope']} | {chk['mandatory']} | **{chk['status']}** | "
        f"`{chk['actual']}` | `{chk['expected']}` |"
    )

  lines.extend([
      "",
      "## 3. Acquisition & Catalog Cloud Audit",
      "| Sensor | Planned | Status Counts | Inpaint Applied | Bytes Stored |",
      "|---|---:|---|---:|---:|",
  ])
  for s in r["sensor_summary"]:
    lines.append(
        f"| `{s['sensor_id']}` | {s['planned_images']} | `{s['status_counts']}` | "
        f"{s['inpaint_applied_count']} | {s['bytes_stored_total']} |"
    )
  lines.append("")
  lines.append("### Cloud Metadata Audit")
  for ca in r["catalog_cloud_audit"]:
    lines.append(f"- `{ca}`")

  lines.extend([
      "",
      "## 4. Radiometry, Native CBERS DNs & Gram-Schmidt Diagnostics",
      f"- **Encoding variants observed:** {len(r['encoding_variants'])}",
      f"- **CBERS native DN range (global):** min=`{r.get('cbers_native_dn_summary', {}).get('global_min')}`, "
      f"max=`{r.get('cbers_native_dn_summary', {}).get('global_max')}`",
      f"- **GS inverse max abs error:** `{r['gs_summary']['inverse_max_abs_error']}`",
      f"- **GS gain equivalence max abs error:** `{r['gs_summary']['equivalence_max_abs_error']}`",
      f"- **GS SAM (deg):** `{r['gs_summary']['sam_mean_deg']}`",
      f"- **GS ERGAS:** `{r['gs_summary']['ergas']}`",
      f"- **GS degenerate PAN count:** `{r['gs_summary']['degenerate_count']}`",
      f"- **GS before/after visual comparison plates:** `{r['gs_summary'].get('before_after_plates_count', 0)}`",
      "",
  ])
  dn_bands = (r.get("cbers_native_dn_summary") or {}).get("by_band") or []
  if dn_bands:
    lines.extend([
        "### CBERS Native Valid DN Min/Max by Band",
        "| Band | Samples | Global Min DN | Global Max DN | Median Min DN | Median Max DN |",
        "|---|---:|---:|---:|---:|---:|",
    ])
    for db in dn_bands:
      lines.append(
          f"| `{db['band_name']}` | {db['n_samples']} | `{db['native_dn_min_global']}` | "
          f"`{db['native_dn_max_global']}` | `{db['native_dn_min_median']}` | `{db['native_dn_max_median']}` |"
      )
    lines.append("")

  nd_pol = r.get("nodata_policy") or {}
  lines.extend([
      "## 5. NoData, IDW Policy & Atmospheric Validity Summary",
      f"- **Formal NoData/IDW policy:** max_fraction=`{nd_pol.get('max_fraction', 0.01)}` (1%), "
      f"max_distance_m_by_sensor=`{nd_pol.get('max_distance_m_by_sensor', {'cbers': 20.0, 'sentinel': 10.0})}`",
      f"- **Manual QGIS cloud/shadow masks registered:** `{len(r.get('manual_masks_summary') or [])}`",
  ])
  for s in r["sensor_summary"]:
    lines.append(
        f"- **{s['sensor_id']}**: nodata_fraction=`{s['nodata_fraction']}`, "
        f"max_dist_m=`{s['nodata_max_distance_m']}`, "
        f"numeric_valid_fraction=`{s.get('numeric_valid_fraction')}`, "
        f"valid_fraction=`{s['valid_fraction']}`, "
        f"atmospheric_review=`{s.get('atmospheric_review_counts')}`"
    )

  lines.extend([
      "",
      "## 6. Test Pairs & Residual Geometry",
      f"- **Pair summary:** planned=`{r['pair_summary'].get('planned_pairs')}`, "
      f"status=`{r['pair_summary'].get('status_counts')}`, "
      f"RMSE(m)=`{r['pair_summary'].get('coregistration_rmse_m')}`",
      "",
  ])
  p_det = r["pair_summary"].get("pairs_detail") or []
  if p_det:
    lines.extend([
        "| Pair ID | AOI | Δt (days) | Tie Pts | dx (m) | dy (m) | RMSE (m) | Residual (m) | Common V | Shift-Adj V |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ])
    for pd_row in p_det:
      def _f(val, fmt=".2f"):
        return f"{float(val):{fmt}}" if val is not None else "n/a"
      lines.append(
          f"| `{pd_row['pair_id']}` | `{pd_row['aoi_id']}` | {_f(pd_row.get('delta_days'))} | "
          f"{pd_row.get('tie_points_count') if pd_row.get('tie_points_count') is not None else 'n/a'} | "
          f"{_f(pd_row.get('shift_dx_m'))} | {_f(pd_row.get('shift_dy_m'))} | "
          f"{_f(pd_row.get('coregistration_rmse_m'))} | {_f(pd_row.get('residual_rmse_after_shift_m'))} | "
          f"{_f(pd_row.get('common_valid_fraction'), '.4f')} | {_f(pd_row.get('shift_adjusted_common_valid_fraction'), '.4f')} |"
      )
    lines.append("")

  lines.extend([
      "## 7. Stage Timing & Bottlenecks",
  ])
  for sensor_k, rows_t in (r.get("stage_timing_summary") or {}).items():
    lines.extend([
        f"### Sensor: `{sensor_k}`",
        "| Stage | Median (s) | Max (s) | Total (s) | Share (%) |",
        "|---|---:|---:|---:|---:|",
    ])
    for rt in rows_t:
      med = f"{rt['median']:.2f}" if rt.get("median") is not None else "n/a"
      mx = f"{rt['max']:.2f}" if rt.get("max") is not None else "n/a"
      sm = f"{rt['sum_seconds']:.2f}" if rt.get("sum_seconds") is not None else "n/a"
      pc = f"{rt['pct_of_total']:.1f}%" if rt.get("pct_of_total") is not None else "n/a"
      lines.append(f"| {rt['label']} | {med} | {mx} | {sm} | {pc} |")
    lines.append("")

  tests_list = r.get("tests") or []
  lines.extend([
      "## 8. Automated Test Suite Results",
      f"- **Exported automated tests:** {len(tests_list)} "
      f"(passed={sum(1 for t in tests_list if t.get('status') == 'PASS')}, "
      f"failed={sum(1 for t in tests_list if t.get('status') != 'PASS')})",
  ])
  if tests_list:
    lines.extend([
        "",
        "| Test | Status | Duration (s) |",
        "|---|---|---:|",
    ])
    for t in tests_list:
      dur = f"{float(t['duration_s']):.3f}" if t.get("duration_s") is not None else "n/a"
      lines.append(f"| `{t.get('nodeid')}` | **{t.get('status')}** | {dur} |")

  lines.extend([
      "",
      "## 9. Issues & Exceptions",
      f"- Total logged issues: **{len(r['issues'])}**",
  ])
  for iss in r["issues"][:40]:
    lines.append(
        f"  - [{iss.get('severity')}/{iss.get('category')}] `{iss.get('reason_code')}` "
        f"({iss.get('sample_id')}): {iss.get('evidence')}"
    )

  lines.extend([
      "",
      "## 10. Human Decision Record",
      "- `decision`: `PENDING` (`APPROVED` | `CHANGES_REQUIRED` | `REPEAT_PILOT`)",
      "- `reviewer`: _to be filled_",
      "- `date`: _to be filled_",
      "- `required_changes`: `[]`",
      f"- `approved_config_hash`: `{r['config_sha256']}` (upon approval)",
      "",
  ])
  tmp = path.with_suffix(".md.tmp")
  tmp.write_text("\n".join(lines), encoding="utf-8")
  tmp.replace(path)
