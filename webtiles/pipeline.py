"""End-to-end configurable web-tile dataset acquisition and packaging pipeline.

Produces the exact same directory layout and metadata contract as `acquisition/`
(`processed/`, `quality/`, `metadata/`, `report/`, optional `review_workspace/`,
and `dataset_manifest.csv`) so Google, Bing, and OpenStreetMap runs integrate
natively with `geo-tools/review` and downstream ML pipelines.
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
import requests
import yaml
from rasterio.crs import CRS
from rasterio.transform import from_bounds

from acquisition.config import sha256_file, write_strict_json
from webtiles.client import ProviderRateLimiter, fetch_aoi_mosaic
from webtiles.config import WebTileDatasetConfig, WebTileProviderConfig
from webtiles.planner import plan_webtiles_manifest

logger = logging.getLogger(__name__)

WEBTILE_BAND_NAMES: tuple[str, str, str] = ("R", "G", "B")


@dataclass(frozen=True)
class WebTileRunSummary:
  """Execution summary returned by `run_webtiles_pipeline`."""

  run_id: str
  run_dir: Path
  planned_images: int
  review_pending: int
  rejected: int
  failed: int
  summary_json_path: Path
  summary_md_path: Path
  manifest_csv_path: Path


def _draw_polygon_outline(
    rgb_chw: np.ndarray,
    shape_gdf: gpd.GeoDataFrame,
    *,
    transform: Any,
    crs: str,
    color: tuple[int, int, int] = (255, 0, 0),
    line_width_px: int = 5,
) -> np.ndarray:
  """Overlays polygon boundaries onto a CHW uint8 RGB array."""
  from rasterio.features import rasterize  # pylint: disable=import-outside-toplevel

  aligned = shape_gdf.to_crs(crs) if shape_gdf.crs is not None else shape_gdf
  boundaries = aligned.geometry.boundary
  if line_width_px > 1:
    boundaries = boundaries.buffer(line_width_px * abs(transform.a))

  mask = rasterize(
      shapes=boundaries,
      out_shape=(rgb_chw.shape[1], rgb_chw.shape[2]),
      transform=transform,
      fill=0,
      default_value=1,
      dtype=np.uint8,
      all_touched=True,
  ) > 0

  out = rgb_chw.copy()
  for idx, channel_val in enumerate(color):
    out[idx, mask] = channel_val
  return out


def _write_geotiff_atomic(
    path: Path,
    array_chw: np.ndarray,
    *,
    crs: str,
    bounds: tuple[float, float, float, float],
    band_names: tuple[str, ...],
    dtype: str,
    compression: str = "DEFLATE",
    tiled: bool = True,
    block_size: int = 256,
    nodata: float | int | None = None,
    tags: dict[str, str] | None = None,
) -> str:
  """Atomically writes a tiled, compressed GeoTIFF and returns its SHA-256."""
  path.parent.mkdir(parents=True, exist_ok=True)
  count, height, width = array_chw.shape
  transform = from_bounds(*bounds, width, height)
  profile: dict[str, Any] = {
      "driver": "GTiff",
      "height": height,
      "width": width,
      "count": count,
      "dtype": dtype,
      "crs": CRS.from_user_input(crs),
      "transform": transform,
      "compress": compression,
      "predictor": 3 if dtype == "float32" else 2,
      "nodata": nodata,
  }
  if tiled and width >= 16 and height >= 16:
    bs = min(block_size, width, height)
    bs = max(16, (bs // 16) * 16)
    profile["tiled"] = True
    profile["blockxsize"] = bs
    profile["blockysize"] = bs

  tmp = path.with_suffix(f".{threading.get_ident()}.tmp.tif")
  with rasterio.open(tmp, "w", **profile) as dst:
    dst.write(array_chw)
    for idx, bname in enumerate(band_names, start=1):
      dst.set_band_description(idx, bname)
    if tags:
      dst.update_tags(**tags)
  tmp.replace(path)
  return sha256_file(path)


def _export_dataset_manifest_csv(
    run_dir: Path,
    sample_rows: list[dict[str, Any]],
) -> Path:
  """Exports a clean ML-ready `dataset_manifest.csv` referencing relative paths."""
  out_csv = run_dir / "dataset_manifest.csv"
  cols = (
      "id",
      "sample_id",
      "aoi_id",
      "sensor",
      "provider_style",
      "zoom",
      "image",
      "nodata_mask",
      "validity",
      "class_candidate",
      "group",
      "split",
      "pair",
      "attempt_status",
  )
  with out_csv.open("w", newline="", encoding="utf-8") as handle:
    writer = csv.DictWriter(handle, fieldnames=cols)
    writer.writeheader()
    for row in sample_rows:
      if row.get("attempt_status") == "failed":
        continue
      writer.writerow({
          "id": f"{row['aoi_id']}_{row['sensor_id']}",
          "sample_id": row["sample_id"],
          "aoi_id": row["aoi_id"],
          "sensor": row["sensor_id"],
          "provider_style": row.get("provider_style", ""),
          "zoom": row.get("zoom_used", ""),
          "image": row.get("image_path", ""),
          "nodata_mask": row.get("nodata_mask_path", ""),
          "validity": row.get("validity_mask_path", ""),
          "class_candidate": row.get("class_candidate", "positive"),
          "group": row.get("group_id", ""),
          "split": row.get("split", ""),
          "pair": row.get("pair_id") or "",
          "attempt_status": row.get("attempt_status", ""),
      })
  return out_csv


def _write_summary_reports(
    *,
    run_dir: Path,
    run_id: str,
    cfg: WebTileDatasetConfig,
    sample_rows: list[dict[str, Any]],
) -> tuple[Path, Path]:
  """Writes compact `report/summary.json` and `report/summary.md`."""
  report_dir = run_dir / "report"
  report_dir.mkdir(parents=True, exist_ok=True)
  by_provider: dict[str, dict[str, int]] = {}
  by_split: dict[str, int] = {}
  status_counts = {"review_pending": 0, "rejected": 0, "failed": 0}
  total_bytes = 0

  for row in sample_rows:
    st = str(row.get("attempt_status") or "failed")
    status_counts[st] = status_counts.get(st, 0) + 1
    p = str(row.get("sensor_id") or "")
    by_provider.setdefault(p, {"total": 0, "review_pending": 0, "rejected": 0, "failed": 0})
    by_provider[p]["total"] += 1
    by_provider[p][st] = by_provider[p].get(st, 0) + 1
    sp = str(row.get("split") or "")
    by_split[sp] = by_split.get(sp, 0) + 1
    total_bytes += int(row.get("bytes_stored") or 0)

  summary = {
      "run_id": run_id,
      "dataset_name": cfg.dataset_name,
      "generated_at_utc": datetime.now(timezone.utc).isoformat(),
      "config_sha256": cfg.config_sha256(),
      "grid": {"crs": cfg.grid.crs, "width_px": cfg.grid.width_px, "height_px": cfg.grid.height_px},
      "export": {"dtype": cfg.export.dtype, "compression": cfg.export.compression},
      "totals": {
          "planned": len(sample_rows),
          **status_counts,
          "bytes_stored": total_bytes,
      },
      "by_provider": by_provider,
      "by_split": by_split,
  }
  json_path = report_dir / "summary.json"
  write_strict_json(json_path, summary)

  md_lines = [
      f"# Web-Tiles Acquisition Summary — `{run_id}`",
      "",
      f"- **Dataset:** {cfg.dataset_name}",
      f"- **CRS / Shape:** `{cfg.grid.crs}` · `{cfg.grid.width_px}×{cfg.grid.height_px}` · `{cfg.export.dtype}`",
      f"- **Planned:** `{len(sample_rows)}` | **Review pending:** `{status_counts['review_pending']}` "
      f"| **Rejected:** `{status_counts['rejected']}` | **Failed:** `{status_counts['failed']}`",
      f"- **Total stored:** `{total_bytes / (1024 * 1024):.2f} MB`",
      "",
      "## By Provider",
      "",
      "| Provider | Total | Review Pending | Rejected | Failed |",
      "|---|---:|---:|---:|---:|",
  ]
  for pid, stats in sorted(by_provider.items()):
    md_lines.append(
        f"| `{pid}` | {stats['total']} | {stats['review_pending']} | {stats['rejected']} | {stats['failed']} |"
    )
  md_path = report_dir / "summary.md"
  md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
  return json_path, md_path


def run_webtiles_pipeline(
    cfg: WebTileDatasetConfig,
    *,
    run_id: str | None = None,
    provider_filter: list[str] | None = None,
    plan_only: bool = False,
    limit: int | None = None,
    workers: int | None = None,
    resume: bool | None = None,
) -> WebTileRunSummary:
  """Executes the full configurable web-tile acquisition pipeline."""
  cfg.validate()
  actual_workers = int(workers if workers is not None else cfg.workers)
  do_resume = bool(cfg.resume if resume is None else resume)

  out_base = cfg.output_dir.expanduser().resolve()
  actual_run_id = run_id or cfg.make_run_id()
  run_dir = out_base / actual_run_id
  run_dir.mkdir(parents=True, exist_ok=True)
  meta_dir = run_dir / "metadata"
  state_dir = meta_dir / "sample_state"
  meta_dir.mkdir(parents=True, exist_ok=True)
  state_dir.mkdir(parents=True, exist_ok=True)

  (run_dir / "config_snapshot.yaml").write_text(
      yaml.safe_dump(cfg.to_snapshot_dict(), sort_keys=False, allow_unicode=True),
      encoding="utf-8",
  )

  planned = plan_webtiles_manifest(cfg, provider_filter=provider_filter)
  work_df = planned.manifest_df.copy()
  if limit is not None and limit > 0:
    work_df = work_df.head(int(limit)).copy()
  work_df.to_parquet(run_dir / "manifest.parquet", index=False)

  logger.info(
      "[webtiles] Run %s -> %s | %d images across %d AOIs (%s)",
      actual_run_id,
      run_dir,
      len(work_df),
      work_df["aoi_id"].nunique() if not work_df.empty else 0,
      ", ".join(sorted(work_df["sensor_id"].unique().tolist())) if not work_df.empty else "none",
  )

  if plan_only:
    json_path, md_path = _write_summary_reports(
        run_dir=run_dir, run_id=actual_run_id, cfg=cfg, sample_rows=[]
    )
    csv_path = _export_dataset_manifest_csv(run_dir, [])
    return WebTileRunSummary(
        run_id=actual_run_id,
        run_dir=run_dir,
        planned_images=len(work_df),
        review_pending=0,
        rejected=0,
        failed=0,
        summary_json_path=json_path,
        summary_md_path=md_path,
        manifest_csv_path=csv_path,
    )

  prov_by_id: dict[str, WebTileProviderConfig] = {
      p.to_spec().provider_id: p for p in cfg.enabled_providers(provider_filter)
  }
  limiters: dict[str, ProviderRateLimiter] = {}
  for pid, pcfg in prov_by_id.items():
    spec = pcfg.to_spec()
    rps = pcfg.requests_per_second if pcfg.requests_per_second is not None else spec.default_rps
    limiters[pid] = ProviderRateLimiter(
        rps,
        pause_every_n=pcfg.pause_every_n_requests,
        pause_seconds=pcfg.pause_seconds,
    )

  # Optional polygon lookup if draw_polygon is enabled.
  geom_by_aoi: dict[str, gpd.GeoDataFrame] = {}
  if cfg.export.draw_polygon:
    for aoi_id, grp in planned.aoi_geometries_gdf.groupby("aoi_id"):
      geom_by_aoi[str(aoi_id)] = grp

  audit_lock = threading.Lock()
  audit_csv = meta_dir / "audit_log.csv"
  audit_cols = (
      "timestamp_utc", "sample_id", "aoi_id", "sensor_id", "split",
      "zoom_used", "tiles_total", "tiles_failed", "nodata_fraction",
      "attempt_status", "reason_code", "elapsed_seconds",
  )
  if not audit_csv.is_file():
    with audit_csv.open("w", newline="", encoding="utf-8") as fh:
      csv.DictWriter(fh, fieldnames=audit_cols).writeheader()

  total_items = len(work_df)

  def _process_one(idx: int, rec: dict[str, Any]) -> dict[str, Any]:
    sample_id = str(rec["sample_id"])
    aoi_id = str(rec["aoi_id"])
    sensor_id = str(rec["sensor_id"])
    attempt_id = f"{sample_id}_A0001"
    state_file = state_dir / f"{sample_id}.json"

    if do_resume and state_file.is_file():
      try:
        prev = json.loads(state_file.read_text(encoding="utf-8"))
        if prev.get("attempt_status") in ("review_pending", "accepted", "rejected"):
          img_rel = prev.get("image_path")
          if not img_rel or (run_dir / img_rel).is_file():
            logger.info("[%d/%d %s] Resumed (%s)", idx, total_items, sample_id, prev["attempt_status"])
            return prev
      except Exception:  # pylint: disable=broad-except
        pass

    t_start = time.monotonic()
    pcfg = prov_by_id[sensor_id]
    spec = pcfg.to_spec()
    bounds = planned.aoi_bounds_map[aoi_id]
    now_iso = datetime.now(timezone.utc).isoformat()

    try:
      with requests.Session() as sess:
        mosaic = fetch_aoi_mosaic(
            provider_cfg=pcfg,
            aoi_bounds=bounds,
            target_crs=cfg.grid.crs,
            width_px=cfg.grid.width_px,
            height_px=cfg.grid.height_px,
            resampling=cfg.grid.resampling,
            target_gsd_m=cfg.grid.gsd_m,
            tile_workers=cfg.tile_workers,
            cache_dir=cfg.tile_cache_dir,
            rate_limiter=limiters[sensor_id],
            session=sess,
        )

      rgb_u8 = mosaic.rgb_chw_u8
      if cfg.export.draw_polygon and aoi_id in geom_by_aoi:
        rgb_u8 = _draw_polygon_outline(
            rgb_u8,
            geom_by_aoi[aoi_id],
            transform=from_bounds(*bounds, cfg.grid.width_px, cfg.grid.height_px),
            crs=cfg.grid.crs,
        )

      if cfg.export.dtype == "float32":
        out_arr = (rgb_u8.astype(np.float32) / 255.0).clip(0.0, 1.0)
        out_dtype = "float32"
        out_nodata: float | int | None = np.nan
        if np.any(mosaic.nodata_hw):
          out_arr[:, mosaic.nodata_hw] = np.nan
      else:
        out_arr = rgb_u8.astype(np.uint8)
        out_dtype = "uint8"
        out_nodata = None

      proc_dir = run_dir / "processed" / sensor_id / sample_id / attempt_id
      qual_dir = run_dir / "quality" / sensor_id / sample_id / attempt_id
      img_path = proc_dir / f"{attempt_id}.tif"
      n_path = qual_dir / "nodata_mask.tif"
      f_path = qual_dir / "quality_flags.tif"
      v_path = qual_dir / "validity_mask.tif"

      img_sha = _write_geotiff_atomic(
          img_path,
          out_arr,
          crs=cfg.grid.crs,
          bounds=bounds,
          band_names=WEBTILE_BAND_NAMES,
          dtype=out_dtype,
          compression=cfg.export.compression,
          tiled=cfg.export.tiled,
          block_size=cfg.export.block_size,
          nodata=out_nodata,
          tags={
              "PROVIDER_ID": spec.provider_id,
              "PROVIDER_STYLE": spec.style,
              "TILE_ZOOM": str(mosaic.zoom_used),
              "RADIOMETRIC_UNIT": "srgb_normalized_0_1" if out_dtype == "float32" else "srgb_uint8",
          },
      )
      n_u8 = mosaic.nodata_hw.astype(np.uint8)[np.newaxis, :, :]
      f_u8 = np.zeros_like(n_u8, dtype=np.uint8)
      v_u8 = (~mosaic.nodata_hw).astype(np.uint8)[np.newaxis, :, :]
      _write_geotiff_atomic(
          n_path, n_u8, crs=cfg.grid.crs, bounds=bounds, band_names=("NODATA_MASK",), dtype="uint8"
      )
      _write_geotiff_atomic(
          f_path, f_u8, crs=cfg.grid.crs, bounds=bounds, band_names=("QUALITY_FLAGS",), dtype="uint8"
      )
      _write_geotiff_atomic(
          v_path, v_u8, crs=cfg.grid.crs, bounds=bounds, band_names=("VALIDITY_MASK",), dtype="uint8"
      )

      nodata_frac = float(mosaic.nodata_fraction)
      num_valid = float(1.0 - nodata_frac)
      if nodata_frac > float(cfg.export.max_nodata_fraction):
        attempt_status = "rejected"
        reason_code: str | None = "EXCESS_NODATA"
      else:
        attempt_status = "review_pending"
        reason_code = None

      bytes_stored = sum(p.stat().st_size for p in (img_path, n_path, f_path, v_path) if p.is_file())
      elapsed = time.monotonic() - t_start
      row: dict[str, Any] = {
          "sample_id": sample_id,
          "attempt_id": attempt_id,
          "aoi_id": aoi_id,
          "sensor_id": sensor_id,
          "provider_style": spec.style,
          "split": str(rec["split"]),
          "group_id": str(rec["group_id"]),
          "source_type": str(rec["source_type"]),
          "class_candidate": str(rec["class_candidate"]),
          "pair_id": rec.get("pair_id"),
          "is_initial_plan": True,
          "is_effective_attempt": True,
          "stac_item_id": f"{spec.provider_id}_{spec.style}_z{mosaic.zoom_used}",
          "acquisition_datetime": now_iso,
          "zoom_used": mosaic.zoom_used,
          "tiles_total": mosaic.tiles_total,
          "tiles_fetched": mosaic.tiles_fetched,
          "tiles_cached": mosaic.tiles_cached,
          "tiles_failed": mosaic.tiles_failed,
          "attempt_status": attempt_status,
          "reason_code": reason_code,
          "grid_pass": True,
          "finite_pass": True,
          "range_pass": True,
          "mask_pass": True,
          "nodata_pixel_count": int(np.count_nonzero(mosaic.nodata_hw)),
          "nodata_fraction": nodata_frac,
          "numeric_valid_fraction": num_valid,
          "valid_fraction": None,
          "cloud_fraction": None,
          "shadow_fraction": None,
          "cloud_shadow_fraction": None,
          "atmospheric_review_status": "pending",
          "image_path": img_path.relative_to(run_dir).as_posix(),
          "image_sha256": img_sha,
          "nodata_mask_path": n_path.relative_to(run_dir).as_posix(),
          "validity_mask_path": v_path.relative_to(run_dir).as_posix(),
          "bytes_stored": bytes_stored,
          "elapsed_seconds": elapsed,
      }
      logger.info(
          "[%d/%d %s] %s | z=%d tiles=%d (cache=%d, fail=%d) nd=%.2f%% (%.1fs)",
          idx, total_items, sample_id, attempt_status,
          mosaic.zoom_used, mosaic.tiles_total, mosaic.tiles_cached, mosaic.tiles_failed,
          nodata_frac * 100.0, elapsed,
      )
    except Exception as exc:  # pylint: disable=broad-except
      elapsed = time.monotonic() - t_start
      logger.error("[%d/%d %s] FAILED: %s", idx, total_items, sample_id, exc)
      row = {
          "sample_id": sample_id,
          "attempt_id": attempt_id,
          "aoi_id": aoi_id,
          "sensor_id": sensor_id,
          "provider_style": spec.style,
          "split": str(rec["split"]),
          "group_id": str(rec["group_id"]),
          "source_type": str(rec["source_type"]),
          "class_candidate": str(rec["class_candidate"]),
          "pair_id": rec.get("pair_id"),
          "is_initial_plan": True,
          "is_effective_attempt": True,
          "stac_item_id": f"{spec.provider_id}_{spec.style}_failed",
          "acquisition_datetime": now_iso,
          "zoom_used": None,
          "tiles_total": 0,
          "tiles_fetched": 0,
          "tiles_cached": 0,
          "tiles_failed": 0,
          "attempt_status": "failed",
          "reason_code": f"TILE_FETCH_ERROR: {type(exc).__name__}",
          "grid_pass": False,
          "finite_pass": False,
          "range_pass": False,
          "mask_pass": False,
          "nodata_pixel_count": None,
          "nodata_fraction": None,
          "numeric_valid_fraction": None,
          "valid_fraction": None,
          "cloud_fraction": None,
          "shadow_fraction": None,
          "cloud_shadow_fraction": None,
          "atmospheric_review_status": "pending",
          "image_path": "",
          "image_sha256": "",
          "nodata_mask_path": "",
          "validity_mask_path": "",
          "bytes_stored": 0,
          "elapsed_seconds": elapsed,
      }

    write_strict_json(state_file, row)
    with audit_lock:
      with audit_csv.open("a", newline="", encoding="utf-8") as fh:
        csv.DictWriter(fh, fieldnames=audit_cols).writerow({
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "sample_id": sample_id,
            "aoi_id": aoi_id,
            "sensor_id": sensor_id,
            "split": row["split"],
            "zoom_used": row.get("zoom_used", ""),
            "tiles_total": row.get("tiles_total", 0),
            "tiles_failed": row.get("tiles_failed", 0),
            "nodata_fraction": row.get("nodata_fraction", ""),
            "attempt_status": row["attempt_status"],
            "reason_code": row.get("reason_code") or "",
            "elapsed_seconds": round(float(row["elapsed_seconds"]), 3),
        })
    return row

  records_in = work_df.to_dict("records")
  sample_rows: list[dict[str, Any]] = []
  max_w = max(1, min(actual_workers, max(1, len(records_in))))
  if max_w == 1:
    for idx, rec in enumerate(records_in, start=1):
      sample_rows.append(_process_one(idx, rec))
  else:
    by_idx: dict[int, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=max_w) as pool:
      futs = {pool.submit(_process_one, i, r): i for i, r in enumerate(records_in, start=1)}
      for fut in as_completed(futs):
        by_idx[futs[fut]] = fut.result()
    sample_rows = [by_idx[i] for i in sorted(by_idx)]

  samples_df = pd.DataFrame(sample_rows)
  samples_df.to_parquet(meta_dir / "samples.parquet", index=False)
  samples_df.to_parquet(meta_dir / "attempts.parquet", index=False)
  pd.DataFrame([]).to_parquet(meta_dir / "pairs.parquet", index=False)

  csv_path = _export_dataset_manifest_csv(run_dir, sample_rows)
  json_path, md_path = _write_summary_reports(
      run_dir=run_dir, run_id=actual_run_id, cfg=cfg, sample_rows=sample_rows
  )

  if cfg.export.build_review_workspace and sample_rows:
    from review.workspace import build_review_workspace  # pylint: disable=import-outside-toplevel

    epsg_code = CRS.from_user_input(cfg.grid.crs).to_epsg() or 10857
    build_review_workspace(
        run_dir=run_dir,
        sample_rows=sample_rows,
        pair_rows=[],
        aoi_bounds_map=planned.aoi_bounds_map,
        epsg=int(epsg_code),
    )

  n_pending = sum(1 for r in sample_rows if r.get("attempt_status") == "review_pending")
  n_rejected = sum(1 for r in sample_rows if r.get("attempt_status") == "rejected")
  n_failed = sum(1 for r in sample_rows if r.get("attempt_status") == "failed")
  return WebTileRunSummary(
      run_id=actual_run_id,
      run_dir=run_dir,
      planned_images=len(work_df),
      review_pending=n_pending,
      rejected=n_rejected,
      failed=n_failed,
      summary_json_path=json_path,
      summary_md_path=md_path,
      manifest_csv_path=csv_path,
  )
