"""End-to-end pilot acquisition & preprocessing orchestrator (P01–P08).

Preserves all `inventory/` inputs read-only, writes every artifact strictly
under `<output_dir>/<run_id>/`, never promotes to `dataset/` automatically, and
stops at the `READY_FOR_REVIEW` / `BLOCKED` human review gate (§1 & §16).
"""

from __future__ import annotations

import concurrent.futures
import csv
import json
import logging
import platform
import shutil
import subprocess
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import pyproj
import rasterio
import scipy

from acquisition.config import PilotConfig, sha256_file, write_strict_json
from acquisition.export import (
    audit_pair_geometry,
    build_quality_masks,
    export_and_verify_attempt,
    load_manual_cloud_shadow_mask,
    save_gs_before_after_png,
)
from acquisition.geometry import (
    align_categorical_band,
    align_continuous_band,
    build_target_grid,
    compute_source_valid_mask,
)
from acquisition.pilot import (
    format_attempt_id,
    format_sample_id,
    plan_pilot,
    sort_manifest_by_order,
)
from acquisition.radiometry import (
    CBERS_BAND_NAMES,
    SENTINEL_BAND_NAMES,
    decode_sentinel_band_float64,
    fill_and_scale,
    fuse_cbers_and_audit,
    resolve_sentinel_encoding,
    verify_cbers_10bit_coding,
)
from acquisition.report import build_pilot_reports
from acquisition.review_workspace import build_review_workspace, find_manual_mask_for_sample
from acquisition.scene_cache import SceneCacheManager
from acquisition.screening import screen_rgb_preview, search_alternative_stac_items
from acquisition.stac_client import (
    RawAssetRecord,
    acquire_raw_window,
    apply_cbers_cog_mirror_to_item,
    archive_stac_item_dict,
    inspect_cloud_metadata,
    resolve_and_archive_stac_item,
)

logger = logging.getLogger(__name__)

AUDIT_LOG_COLUMNS = (
    "event_id",
    "run_id",
    "timestamp_utc",
    "aoi_id",
    "sample_id",
    "attempt_id",
    "stage",
    "event_type",
    "severity",
    "reason_code",
    "old_value",
    "new_value",
    "message",
)


@dataclass(frozen=True)
class PilotRunSummary:
  """Compact summary returned by `run_pilot_pipeline`."""

  run_id: str
  run_dir: Path
  automatic_gate: str
  planned_images: int
  review_pending: int
  rejected: int
  failed: int
  report_json_path: Path
  report_md_path: Path


class _AuditLogger:
  """Thread-safe append-only CSV audit event logger (`metadata/audit_log.csv`, §13)."""

  def __init__(self, path: Path, run_id: str):
    self._path = path
    self._run_id = run_id
    self._lock = threading.Lock()
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.is_file():
      self._seq = 0
      with path.open("w", newline="", encoding="utf-8") as handle:
        csv.DictWriter(handle, fieldnames=AUDIT_LOG_COLUMNS).writeheader()
    else:
      with path.open("r", encoding="utf-8") as handle:
        self._seq = max(0, sum(1 for _ in handle) - 1)

  def log(
      self,
      *,
      stage: str,
      event_type: str,
      severity: str = "INFO",
      aoi_id: str = "",
      sample_id: str = "",
      attempt_id: str = "",
      reason_code: str = "",
      old_value: str = "",
      new_value: str = "",
      message: str = "",
  ) -> None:
    with self._lock:
      self._seq += 1
      row = {
          "event_id": f"EVT_{self._seq:06d}",
          "run_id": self._run_id,
          "timestamp_utc": datetime.now(timezone.utc).isoformat(),
          "aoi_id": aoi_id,
          "sample_id": sample_id,
          "attempt_id": attempt_id,
          "stage": stage,
          "event_type": event_type,
          "severity": severity,
          "reason_code": reason_code,
          "old_value": old_value,
          "new_value": new_value,
          "message": message,
      }
      with self._path.open("a", newline="", encoding="utf-8") as handle:
        csv.DictWriter(handle, fieldnames=AUDIT_LOG_COLUMNS).writerow(row)


def _code_revision() -> str:
  try:
    out = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"],
        stderr=subprocess.DEVNULL,
        text=True,
    ).strip()
    return out or "unknown"
  except Exception:  # pylint: disable=broad-except
    return "no_git"


def _write_run_metadata(
    run_dir: Path,
    run_id: str,
    cfg: PilotConfig,
    manifest_sha: str,
    code_rev: str,
) -> Path:
  meta = {
      "run_id": run_id,
      "created_at_utc": datetime.now(timezone.utc).isoformat(),
      "code_revision": code_rev,
      "config_sha256": cfg.config_sha256,
      "manifest_sha256": manifest_sha,
      "seed": int(cfg.pilot["seed"]),
      "preprocessing_version": cfg.preprocessing["version"],
      "versions": {
          "python": platform.python_version(),
          "numpy": np.__version__,
          "scipy": scipy.__version__,
          "rasterio": rasterio.__version__,
          "gdal": rasterio.__gdal_version__,
          "pyproj": pyproj.__version__,
          "pandas": pd.__version__,
          "geopandas": gpd.__version__,
      },
  }
  out = run_dir / "run_metadata.json"
  write_strict_json(out, meta)
  return out


def _classify_error(exc: Exception) -> tuple[str, str]:
  """Extracts standard reason code and category (`CODE` vs `SCENE`) from an exception."""
  msg = str(exc)
  for code in (
      "STAC_ITEM_UNAVAILABLE",
      "ASSET_MISSING",
      "DOWNLOAD_FAILED",
      "ASSET_CORRUPT",
      "INSUFFICIENT_COVERAGE",
      "CRS_MISMATCH",
      "GRID_MISMATCH",
      "RADIOMETRY_UNRESOLVED",
      "EXCESS_NODATA",
      "NODATA_UNFILLABLE",
      "GS_DEGENERATE_PAN",
      "GS_INVERSE_ERROR",
      "NONFINITE_OUTPUT",
      "OUT_OF_RANGE",
      "EXPORT_INTEGRITY_FAILED",
  ):
    if code in msg:
      cat = (
          "SCENE"
          if code in ("STAC_ITEM_UNAVAILABLE", "INSUFFICIENT_COVERAGE", "EXCESS_NODATA", "NODATA_UNFILLABLE", "GS_DEGENERATE_PAN")
          else "CODE"
      )
      return code, cat
  return "DOWNLOAD_FAILED", "CODE"


@dataclass
class _SampleOutcome:
  """Per-sample result persisted atomically to support `--resume` and parallel workers."""

  row_out: dict[str, Any]
  band_rows: list[dict[str, Any]]
  candidate_row: dict[str, Any] | None
  issues: list[dict[str, Any]]
  cloud_entry: dict[str, Any] | None
  encoding_entries: list[dict[str, Any]]
  validity_mask_rel: str | None
  image_rel: str | None
  config_sha256: str
  resumed: bool = False


def _find_latest_run_id(output_base_dir: Path) -> str | None:
  """Returns the most recent existing run directory containing `pilot_manifest.parquet`."""
  if not output_base_dir.is_dir():
    return None
  candidates = [
      d
      for d in output_base_dir.iterdir()
      if d.is_dir() and (d / "pilot_manifest.parquet").is_file()
  ]
  if not candidates:
    return None
  latest = max(
      candidates,
      key=lambda d: ((d / "pilot_manifest.parquet").stat().st_mtime, d.name),
  )
  return latest.name


def _sample_state_path(run_dir: Path, sample_id: str) -> Path:
  return run_dir / "metadata" / "sample_state" / f"{sample_id}.json"


def _save_sample_outcome(run_dir: Path, sample_id: str, outcome: _SampleOutcome) -> None:
  """Atomically checkpoints one sample's full outcome for crash-safe `--resume`."""
  payload = {
      "row_out": outcome.row_out,
      "band_rows": outcome.band_rows,
      "candidate_row": outcome.candidate_row,
      "issues": outcome.issues,
      "cloud_entry": outcome.cloud_entry,
      "encoding_entries": outcome.encoding_entries,
      "validity_mask_rel": outcome.validity_mask_rel,
      "image_rel": outcome.image_rel,
      "config_sha256": outcome.config_sha256,
  }
  write_strict_json(_sample_state_path(run_dir, sample_id), payload)


def _try_load_resumed_outcome(
    run_dir: Path,
    sample_id: str,
    config_sha256: str,
) -> _SampleOutcome | None:
  """Loads a verified prior sample checkpoint when resuming a run.

  Completed (`review_pending`/`accepted`) samples are preserved if their exported
  GeoTIFF and validity mask exist on disk. Scene-rejected (`rejected`) samples are
  preserved only when the preprocessing config hash is unchanged. `failed` samples
  are never skipped so transient errors are automatically retried.
  """
  state_path = _sample_state_path(run_dir, sample_id)
  if not state_path.is_file():
    return None
  try:
    data = json.loads(state_path.read_text(encoding="utf-8"))
  except Exception:  # pylint: disable=broad-except
    return None

  row_out = data.get("row_out")
  if not isinstance(row_out, dict):
    return None
  status = row_out.get("attempt_status")
  image_rel = data.get("image_rel")
  validity_rel = data.get("validity_mask_rel")

  if status in ("review_pending", "accepted"):
    if not image_rel or not validity_rel:
      return None
    if not ((run_dir / image_rel).is_file() and (run_dir / validity_rel).is_file()):
      return None
  elif status == "rejected":
    if data.get("config_sha256") != config_sha256:
      return None
  else:
    return None

  return _SampleOutcome(
      row_out=row_out,
      band_rows=list(data.get("band_rows") or []),
      candidate_row=data.get("candidate_row"),
      issues=list(data.get("issues") or []),
      cloud_entry=data.get("cloud_entry"),
      encoding_entries=list(data.get("encoding_entries") or []),
      validity_mask_rel=validity_rel,
      image_rel=image_rel,
      config_sha256=str(data.get("config_sha256") or config_sha256),
      resumed=True,
  )


def _build_encoding_entry(
    sensor_id: str,
    band_name: str,
    rrec: RawAssetRecord,
    applied_scale: float | None,
    applied_offset: float | None,
    item_id: str,
) -> dict[str, Any]:
  """Creates a JSON-serializable encoding observation for one band/item."""
  return {
      "sensor_id": sensor_id,
      "band_name": band_name,
      "asset_key": rrec.asset_key,
      "source_dtype": rrec.source_dtype,
      "source_nbits": rrec.source_nbits,
      "source_nodata": rrec.source_nodata,
      "stac_scale": rrec.stac_scale,
      "stac_offset": rrec.stac_offset,
      "declared_scale": rrec.stac_scale if rrec.stac_scale is not None else rrec.source_scale,
      "declared_offset": rrec.stac_offset if rrec.stac_offset is not None else rrec.source_offset,
      "applied_scale": applied_scale,
      "applied_offset": applied_offset,
      "evidence": rrec.encoding_evidence,
      "item_id": item_id,
  }


def _merge_encoding_entry(
    tracker: dict[tuple[Any, ...], dict[str, Any]],
    entry: dict[str, Any],
) -> None:
  """Aggregates a per-sample encoding observation into the run-level tracker."""
  key = (
      entry["sensor_id"],
      entry["band_name"],
      entry["source_dtype"],
      entry["source_nbits"],
      str(entry["source_nodata"]),
      entry.get("stac_scale"),
      entry.get("stac_offset"),
      entry.get("applied_scale"),
      entry.get("applied_offset"),
  )
  item_id = str(entry["item_id"])
  existing = tracker.get(key)
  if existing is None:
    tracker[key] = {
        "sensor_id": entry["sensor_id"],
        "band_name": entry["band_name"],
        "asset_key": entry["asset_key"],
        "source_dtype": entry["source_dtype"],
        "source_nbits": entry["source_nbits"],
        "source_nodata": entry["source_nodata"],
        "declared_scale": entry["declared_scale"],
        "declared_offset": entry["declared_offset"],
        "applied_scale": entry.get("applied_scale"),
        "applied_offset": entry.get("applied_offset"),
        "evidence": entry["evidence"],
        "count": 1,
        "example_items": [item_id],
    }
  else:
    existing["count"] += 1
    if item_id not in existing["example_items"] and len(existing["example_items"]) < 3:
      existing["example_items"].append(item_id)


def _index_prior_raw_dirs(reuse_raw_from: Path | None) -> dict[tuple[str, str], Path]:
  """Maps `(sample_id, stac_item_id)` to existing raw directories from a prior run."""
  if reuse_raw_from is None or not reuse_raw_from.is_dir():
    return {}
  mapping: dict[tuple[str, str], Path] = {}
  samples_pq = reuse_raw_from / "metadata" / "samples.parquet"
  if samples_pq.is_file():
    df = pd.read_parquet(samples_pq)
    for rec in df.to_dict("records"):
      sid = str(rec["sample_id"])
      aid = str(rec["attempt_id"])
      sensor = str(rec["sensor_id"])
      iid = str(rec["stac_item_id"])
      raw_dir = reuse_raw_from / "raw" / sensor / sid / aid
      if raw_dir.is_dir():
        mapping[(sid, iid)] = raw_dir
  return mapping


def _seed_stac_cache(reuse_raw_from: Path | None, stac_root: Path) -> None:
  """Copies cached STAC JSONs from a prior run to avoid redundant catalog GETs."""
  if reuse_raw_from is None:
    return
  src_stac = reuse_raw_from / "stac"
  if not src_stac.is_dir():
    return
  for src_file in src_stac.rglob("*.json"):
    dst_file = stac_root / src_file.relative_to(src_stac)
    if not dst_file.is_file():
      dst_file.parent.mkdir(parents=True, exist_ok=True)
      shutil.copy2(src_file, dst_file)


def _process_single_sample(
    *,
    idx: int,
    total: int,
    rec: dict[str, Any],
    cfg: PilotConfig,
    run_dir: Path,
    audit: _AuditLogger,
    aoi_bounds_map: dict[str, tuple[float, float, float, float]],
    aoi_block_map: dict[str, str],
    scene_count_map: dict[tuple[str, str], int | None],
    partner_datetime_map: dict[str, str],
    prior_raw_map: dict[tuple[str, str], Path],
    manual_masks_dir: Path | None,
    screen_previews: bool,
    enable_substitution: bool,
    resume: bool,
    scene_cache: SceneCacheManager | None = None,
) -> _SampleOutcome:
  """Executes P02–P07 for a single sample (thread-safe, timed per stage, checkpointed)."""
  t0 = time.perf_counter()
  aoi_id = str(rec["aoi_id"])
  sensor_id = str(rec["sensor_id"])
  sample_id = str(rec["sample_id"])
  attempt_id = format_attempt_id(sample_id, 1)
  collection_id = str(rec["collection_id"])
  original_stac_item_id = str(rec["stac_item_id"])
  stac_item_id = original_stac_item_id
  pair_id = None if pd.isna(rec.get("pair_id")) else str(rec["pair_id"])
  sensor_acq = cfg.acquisition[sensor_id]
  log_prefix = f"[{idx}/{total} {sample_id}] "

  if resume:
    loaded = _try_load_resumed_outcome(run_dir, sample_id, cfg.config_sha256)
    if loaded is not None:
      logger.info(
          "%sResumed (%s, preserved)",
          log_prefix,
          loaded.row_out.get("attempt_status"),
      )
      return loaded

  stac_root = run_dir / "stac"
  halo_px = int(cfg.pilot["raw_window_halo_native_px"])
  max_attempts = int(cfg.pilot["max_http_attempts"])
  timeout_s = int(cfg.pilot["http_timeout_s"])
  retry_wait_s = float(cfg.pilot.get("http_retry_wait_s", 60.0))
  epsg = int(cfg.preprocessing["grid"]["epsg"])
  conservative = bool(cfg.preprocessing["resampling"]["conservative_support"])
  nodata_cfg = cfg.preprocessing["nodata"]
  max_nodata_frac = float(nodata_cfg["max_fraction"])
  default_max_dist_m = float(nodata_cfg["max_distance_m"])
  max_dist_by_sensor = nodata_cfg.get("max_distance_m_by_sensor") or {}
  sensor_max_dist_m = float(max_dist_by_sensor.get(sensor_id, default_max_dist_m))
  idw_power = float(nodata_cfg["power"])
  clip_min = float(cfg.preprocessing["radiometry"]["clip_min"])
  clip_max = float(cfg.preprocessing["radiometry"]["clip_max"])
  cbers_dn_max = int(cfg.preprocessing["cbers"]["expected_dn_max"])

  row_out: dict[str, Any] = {
      "sample_id": sample_id,
      "attempt_id": attempt_id,
      "aoi_id": aoi_id,
      "sensor_id": sensor_id,
      "split": str(rec["split"]),
      "block_id": aoi_block_map.get(aoi_id),
      "group_id": str(rec["group_id"]),
      "source_type": str(rec["source_type"]),
      "class_candidate": str(rec["class_candidate"]),
      "sample_class": None,
      "pair_id": pair_id,
      "is_initial_plan": True,
      "is_effective_attempt": True,
      "collection_id": collection_id,
      "stac_item_id": stac_item_id,
      "original_stac_item_id": original_stac_item_id,
      "scene_substituted": False,
      "acquisition_datetime": str(rec["acquisition_datetime"]),
      "scene_cloud_cover_raw": None,
      "scene_cloud_cover_pct": None,
      "cloud_metadata_status": "missing",
      "preview_visibility_score": None,
      "preview_nodata_fraction": None,
      "preview_bright_fraction": None,
      "attempt_status": "planned",
      "reason_code": None,
      "available_scene_count": scene_count_map.get((aoi_id, sensor_id)),
      "source_encoding_status": "unresolved",
      "cbers_native_dn_min": None,
      "cbers_native_dn_max": None,
      "grid_pass": False,
      "raw_integrity_pass": False,
      "nodata_pixel_count": None,
      "nodata_fraction": None,
      "nodata_max_distance_m": None,
      "nodata_max_distance_limit_m": sensor_max_dist_m,
      "inpaint_applied": None,
      "inpainted_pixel_count": None,
      "inpaint_unfilled_count": None,
      "donor_count_min": None,
      "gs_inverse_max_abs_error": None,
      "gs_equivalence_max_abs_error": None,
      "sam_mean_deg": None,
      "ergas": None,
      "gs_comparison_count": None,
      "cloud_fraction": None,
      "shadow_fraction": None,
      "cloud_shadow_fraction": None,
      "numeric_valid_fraction": None,
      "valid_fraction": None,
      "atmospheric_review_status": "pending",
      "cloud_shadow_mask_path": None,
      "cloud_shadow_mask_sha256": None,
      "manual_cloud_shadow_mask_source": "none",
      "manual_cloud_shadow_mask_path": None,
      "manual_cloud_shadow_mask_sha256": None,
      "mining_mask_source": "negative_zero_auto" if str(rec["class_candidate"]) == "negative" else "pending",
      "mining_mask_path": None,
      "mining_mask_sha256": None,
      "mining_pixel_count": None,
      "mining_fraction": None,
      "finite_pass": False,
      "range_pass": False,
      "mask_pass": False,
      "target_visibility": "uncertain",
      "candidate_class_review": "pending",
      "review_status": "pending",
      "t_p02_stac_s": None,
      "t_p03_download_s": None,
      "t_p04_align_s": None,
      "t_p05_radiometry_s": None,
      "t_p06_nodata_idw_s": None,
      "t_p07_export_s": None,
      "elapsed_seconds": None,
      "bytes_stored": 0,
      "review_note": "",
  }
  sample_band_rows: list[dict[str, Any]] = []
  sample_issues: list[dict[str, Any]] = []
  encoding_entries: list[dict[str, Any]] = []
  candidate_row: dict[str, Any] | None = None
  cloud_entry: dict[str, Any] | None = None
  validity_rel: str | None = None
  image_rel: str | None = None

  try:
    t_p02_start = time.perf_counter()
    logger.info(
        "%sStarting (%s) | item=%s",
        log_prefix,
        sensor_id,
        stac_item_id,
    )
    audit.log(
        stage="P02",
        event_type="state_transition",
        aoi_id=aoi_id,
        sample_id=sample_id,
        attempt_id=attempt_id,
        old_value="planned",
        new_value="downloading",
    )
    cog_mirror_url = sensor_acq.get("cog_mirror_base_url")
    require_cog_mirror = bool(sensor_acq.get("require_cog_mirror", False))
    logger.info("  %s[P02] Resolving STAC item %s/%s...", log_prefix, collection_id, stac_item_id)
    resolve_kwargs: dict[str, Any] = {
        "provider": str(sensor_acq["provider"]),
        "stac_url": str(sensor_acq["stac_url"]),
        "collection": collection_id,
        "item_id": stac_item_id,
        "stac_root": stac_root,
        "max_attempts": max_attempts,
        "timeout_s": timeout_s,
        "retry_wait_s": retry_wait_s,
    }
    if cog_mirror_url:
      resolve_kwargs["cog_mirror_base_url"] = str(cog_mirror_url)
    wrapper, stac_path, stac_sha, retries = resolve_and_archive_stac_item(**resolve_kwargs)
    item_dict = wrapper["item"]
    aoi_bounds = aoi_bounds_map[aoi_id]
    asset_cfg = sensor_acq["assets"]
    prior_raw_dir = prior_raw_map.get((sample_id, stac_item_id))

    # P02b: RGB preview screening & optional alternative scene substitution before heavy download.
    if screen_previews:
      preview_dir = run_dir / "previews" / sensor_id / sample_id
      prev_max_nd = float(cfg.pilot.get("preview_max_nodata_fraction", max_nodata_frac))
      prev_max_br = float(cfg.pilot.get("preview_max_bright_fraction", 0.25))
      prev_sz = int(cfg.pilot.get("preview_size_px", 192))

      staged_for_orig = (
          scene_cache.get_scene_assets(stac_item_id) if scene_cache is not None else None
      )
      orig_score = screen_rgb_preview(
          item_dict=item_dict,
          sensor_id=sensor_id,
          asset_cfg=asset_cfg,
          aoi_bounds_metric=aoi_bounds,
          aoi_crs=f"EPSG:{epsg}",
          preview_png_path=preview_dir / f"{stac_item_id}_rgb_preview.png",
          run_root=run_dir,
          local_raw_dir=prior_raw_dir,
          local_scene_assets=staged_for_orig,
          preview_size_px=prev_sz,
          max_nodata_fraction=prev_max_nd,
          max_bright_fraction=prev_max_br,
          retry_wait_s=min(retry_wait_s, 15.0),
      )
      best_score = orig_score
      logger.info(
          "  %s[P02] RGB preview %s (%s): vis=%.3f, nd=%.2f%%, bright=%.2f%%, haze=%.2f, rec=%s",
          log_prefix,
          stac_item_id,
          orig_score.screening_source,
          orig_score.visibility_score,
          100.0 * orig_score.preview_nodata_fraction,
          100.0 * orig_score.preview_bright_fraction,
          orig_score.preview_haze_score,
          orig_score.recommended,
      )

      if enable_substitution and not orig_score.recommended:
        partner_dt = partner_datetime_map.get(sample_id)
        alt_items = search_alternative_stac_items(
            stac_url=str(sensor_acq["stac_url"]),
            collection=collection_id,
            aoi_bounds_metric=aoi_bounds,
            aoi_crs=f"EPSG:{epsg}",
            start_date=str(cfg.acquisition["start_date"]),
            end_exclusive=str(cfg.acquisition["end_exclusive"]),
            exclude_item_ids={stac_item_id},
            partner_datetime=partner_dt,
            max_pair_delta_seconds=int(cfg.acquisition["max_pair_delta_seconds"]),
            max_candidates=int(cfg.pilot.get("max_alternative_candidates", 4)),
            timeout_s=timeout_s,
            max_attempts=max_attempts,
            retry_wait_s=retry_wait_s,
        )
        logger.info(
            "  %s[P02] Planned scene flagged by RGB screening; testing %d STAC alternatives...",
            log_prefix,
            len(alt_items),
        )
        best_alt_item = None
        for alt in alt_items:
          alt_id = str(alt["id"])
          if cog_mirror_url:
            alt, mirrored = apply_cbers_cog_mirror_to_item(
                alt, mirror_base_url=str(cog_mirror_url)
            )
            if require_cog_mirror and not mirrored:
              logger.info("    %s[P02] Skipping alt %s (not on AWS COG mirror).", log_prefix, alt_id)
              continue
          alt_score = screen_rgb_preview(
              item_dict=alt,
              sensor_id=sensor_id,
              asset_cfg=asset_cfg,
              aoi_bounds_metric=aoi_bounds,
              aoi_crs=f"EPSG:{epsg}",
              preview_png_path=preview_dir / f"{alt_id}_rgb_preview.png",
              run_root=run_dir,
              local_raw_dir=prior_raw_map.get((sample_id, alt_id)),
              preview_size_px=prev_sz,
              max_nodata_fraction=prev_max_nd,
              max_bright_fraction=prev_max_br,
              retry_wait_s=min(retry_wait_s, 15.0),
          )
          logger.info(
              "    %s[P02] Alt %s: vis=%.3f, nd=%.2f%%, bright=%.2f%%, haze=%.2f, rec=%s",
              log_prefix,
              alt_id,
              alt_score.visibility_score,
              100.0 * alt_score.preview_nodata_fraction,
              100.0 * alt_score.preview_bright_fraction,
              alt_score.preview_haze_score,
              alt_score.recommended,
          )
          improves_nodata = (
              orig_score.preview_nodata_fraction > prev_max_nd
              and alt_score.preview_nodata_fraction <= prev_max_nd
          )
          improves_vis = (
              alt_score.preview_nodata_fraction <= prev_max_nd
              and alt_score.visibility_score > best_score.visibility_score + 0.05
          )
          if improves_nodata or improves_vis:
            best_score = alt_score
            best_alt_item = alt

        if best_alt_item is not None:
          stac_item_id = str(best_alt_item["id"])
          wrapper, stac_path, stac_sha = archive_stac_item_dict(
              provider=str(sensor_acq["provider"]),
              stac_url=str(sensor_acq["stac_url"]),
              collection=collection_id,
              item_dict=best_alt_item,
              stac_root=stac_root,
          )
          item_dict = wrapper["item"]
          prior_raw_dir = prior_raw_map.get((sample_id, stac_item_id))
          row_out["stac_item_id"] = stac_item_id
          row_out["scene_substituted"] = True
          new_dt = (item_dict.get("properties") or {}).get("datetime")
          if new_dt:
            row_out["acquisition_datetime"] = str(new_dt)
          row_out["review_note"] = (
              f"Substituted {original_stac_item_id} (vis={orig_score.visibility_score:.2f}, "
              f"nd={100*orig_score.preview_nodata_fraction:.1f}%) -> {stac_item_id} "
              f"(vis={best_score.visibility_score:.2f}, nd={100*best_score.preview_nodata_fraction:.1f}%)."
          )
          logger.info("  %s[P02] SUBSTITUTED scene: %s -> %s", log_prefix, original_stac_item_id, stac_item_id)
          audit.log(
              stage="P02",
              event_type="scene_substituted",
              aoi_id=aoi_id,
              sample_id=sample_id,
              attempt_id=attempt_id,
              old_value=original_stac_item_id,
              new_value=stac_item_id,
              message=row_out["review_note"],
          )

      row_out["preview_visibility_score"] = best_score.visibility_score
      row_out["preview_nodata_fraction"] = best_score.preview_nodata_fraction
      row_out["preview_bright_fraction"] = best_score.preview_bright_fraction

    props = item_dict.get("properties") or {}
    cloud_info = inspect_cloud_metadata(props)
    row_out["scene_cloud_cover_raw"] = cloud_info.scene_cloud_cover_raw
    row_out["scene_cloud_cover_pct"] = cloud_info.scene_cloud_cover_pct
    row_out["cloud_metadata_status"] = cloud_info.cloud_metadata_status
    cloud_entry = {
        "sensor_id": sensor_id,
        "cloud_property": cloud_info.cloud_property,
        "cloud_metadata_status": cloud_info.cloud_metadata_status,
        "stac_item_id": stac_item_id,
        "scene_cloud_cover_raw": cloud_info.scene_cloud_cover_raw,
    }
    candidate_row = {
        "aoi_id": aoi_id,
        "sensor_id": sensor_id,
        "collection_id": collection_id,
        "stac_item_id": stac_item_id,
        "acquisition_datetime": props.get("datetime") or str(rec["acquisition_datetime"]),
        "coverage_complete": True,
        "scene_cloud_cover_raw": str(cloud_info.scene_cloud_cover_raw)
        if cloud_info.scene_cloud_cover_raw is not None
        else None,
        "scene_cloud_cover_pct": cloud_info.scene_cloud_cover_pct,
        "cloud_metadata_status": cloud_info.cloud_metadata_status,
        "cloud_property": cloud_info.cloud_property,
        "candidate_rank": 2 if row_out["scene_substituted"] else 1,
        "stac_json_path": stac_path.relative_to(run_dir).as_posix(),
        "stac_sha256": stac_sha,
        "http_retries": retries,
    }
    row_out["t_p02_stac_s"] = round(time.perf_counter() - t_p02_start, 3)

    # P03: Download raw windowed assets + 4-px native halo (or reuse from prior run / resume).
    t_p03_start = time.perf_counter()
    assets_map = item_dict.get("assets") or {}
    raw_dir = run_dir / "raw" / sensor_id / sample_id / attempt_id

    raw_records: dict[str, RawAssetRecord] = {}
    staged_for_final = (
        scene_cache.get_scene_assets(stac_item_id) if scene_cache is not None else None
    )
    for logical_name, stac_key in asset_cfg.items():
      if stac_key not in assets_map:
        if logical_name == "scl":
          continue  # SCL missing is recorded as unknown quality, not radiometric NoData (§6).
        raise KeyError(f"ASSET_MISSING: {stac_item_id} missing asset '{stac_key}'.")
      fallback_raw = (prior_raw_dir / f"{stac_key}.tif") if prior_raw_dir is not None else None
      cached_scene_band = (
          staged_for_final.get(stac_key) if staged_for_final is not None else None
      )
      raw_records[logical_name] = acquire_raw_window(
          href=assets_map[stac_key]["href"],
          asset_key=stac_key,
          band_code=logical_name.upper(),
          stac_asset_meta=assets_map[stac_key],
          aoi_bounds_metric=aoi_bounds,
          aoi_crs=f"EPSG:{epsg}",
          output_path=raw_dir / f"{stac_key}.tif",
          run_root=run_dir,
          halo_px=halo_px,
          max_attempts=max_attempts,
          retry_wait_s=retry_wait_s,
          reuse_existing=resume,
          fallback_raw_path=fallback_raw,
          source_override_path=cached_scene_band,
          log_prefix=log_prefix,
      )
    row_out["raw_integrity_pass"] = True
    row_out["t_p03_download_s"] = round(time.perf_counter() - t_p03_start, 3)
    audit.log(
        stage="P03",
        event_type="state_transition",
        aoi_id=aoi_id,
        sample_id=sample_id,
        attempt_id=attempt_id,
        old_value="downloading",
        new_value="processing",
    )

    # P04 & P05: Align, decode, fuse / compute N union (timed separately).
    logger.info(
        "  %s[P04-P05] Aligning to EPSG:%d and running %s radiometry...",
        log_prefix,
        epsg,
        sensor_id,
    )
    out_cfg = cfg.preprocessing[sensor_id]["output"]
    dst_grid = build_target_grid(
        aoi_id=aoi_id,
        sensor_id=sensor_id,
        bounds=aoi_bounds,
        epsg=epsg,
        gsd_m=float(out_cfg["gsd_m"]),
        width=int(out_cfg["width"]),
        height=int(out_cfg["height"]),
    )

    scl_aligned_arr: np.ndarray | None = None
    scl_aligned_support: np.ndarray | None = None
    band_meta_by_name: dict[str, dict[str, Any]] = {}
    cbers_ms_before_gs: np.ndarray | None = None
    cbers_pan_aligned: np.ndarray | None = None
    cbers_gs_stats: dict[str, Any] | None = None

    if sensor_id == "cbers":
      t_p04_start = time.perf_counter()
      cbers_order = ("red", "green", "blue", "nir")
      raw_arrays: dict[str, np.ndarray] = {}
      raw_valids: dict[str, np.ndarray] = {}
      raw_meta_geo: dict[str, tuple[Any, Any]] = {}

      for lname in (*cbers_order, "pan"):
        rrec = raw_records[lname]
        with rasterio.open(run_dir / rrec.local_path) as src:
          arr = src.read(1)
          msk = src.read_masks(1)
          raw_arrays[lname] = arr
          raw_valids[lname] = compute_source_valid_mask(
              arr, msk, src.nodata, zero_is_nodata=(src.nodata == 0)
          )
          raw_meta_geo[lname] = (src.transform, src.crs)

      dn_summary = verify_cbers_10bit_coding(raw_arrays, raw_valids, expected_dn_max=cbers_dn_max)
      row_out["source_encoding_status"] = "confirmed_10bit_dn"
      row_out["cbers_native_dn_min"] = dn_summary.get("global_min")
      row_out["cbers_native_dn_max"] = dn_summary.get("global_max")

      aligned_ms = []
      valid_union_ok = np.ones((dst_grid.height, dst_grid.width), dtype=bool)
      for b_idx, lname in enumerate(cbers_order):
        tr, crs = raw_meta_geo[lname]
        ab = align_continuous_band(
            raw_arrays[lname].astype(np.float64),
            raw_valids[lname],
            tr,
            crs,
            dst_grid,
            conservative_support=conservative,
        )
        aligned_ms.append(ab.data)
        valid_union_ok &= ab.valid_mask
        rrec = raw_records[lname]
        bname = CBERS_BAND_NAMES[b_idx]
        band_meta_by_name[bname] = {
            "raw": rrec,
            "applied_scale": 1.0 / float(cbers_dn_max),
            "applied_offset": 0.0,
            "aligned_invalid_count": ab.aligned_invalid_count,
        }
        encoding_entries.append(
            _build_encoding_entry(
                sensor_id, bname, rrec, 1.0 / float(cbers_dn_max), 0.0, stac_item_id
            )
        )

      pan_tr, pan_crs = raw_meta_geo["pan"]
      pan_ab = align_continuous_band(
          raw_arrays["pan"].astype(np.float64),
          raw_valids["pan"],
          pan_tr,
          pan_crs,
          dst_grid,
          conservative_support=conservative,
      )
      valid_union_ok &= pan_ab.valid_mask
      pan_rrec = raw_records["pan"]
      encoding_entries.append(
          _build_encoding_entry(
              sensor_id, "PAN", pan_rrec, None, None, stac_item_id
          )
      )

      # Build 8 m reference grid for SAM/ERGAS spectral consistency (§7.5).
      ref_8m_grid = build_target_grid(
          aoi_id=aoi_id,
          sensor_id="cbers",
          bounds=aoi_bounds,
          epsg=epsg,
          gsd_m=8.0,
          width=dst_grid.width // 4,
          height=dst_grid.height // 4,
      )
      ref_8m_bands = []
      ref_8m_ok = np.ones((ref_8m_grid.height, ref_8m_grid.width), dtype=bool)
      for lname in cbers_order:
        tr, crs = raw_meta_geo[lname]
        ab8 = align_continuous_band(
            raw_arrays[lname].astype(np.float64),
            raw_valids[lname],
            tr,
            crs,
            ref_8m_grid,
            conservative_support=conservative,
        )
        ref_8m_bands.append(ab8.data)
        ref_8m_ok &= ab8.valid_mask
      row_out["t_p04_align_s"] = round(time.perf_counter() - t_p04_start, 3)

      # P05: Gram-Schmidt Mode 1 fusion (preserved untouched) + audit.
      t_p05_start = time.perf_counter()
      n_mask_hw = ~valid_union_ok
      gs_weights = tuple(float(w) for w in cfg.preprocessing["cbers"]["gs"]["weights"])
      ms_stack = np.stack(aligned_ms, axis=0)
      cbers_ms_before_gs = ms_stack
      cbers_pan_aligned = pan_ab.data
      pre_fill_chw, gs_stats = fuse_cbers_and_audit(
          ms_aligned_chw=ms_stack,
          pan_aligned_hw=pan_ab.data,
          common_valid_k=valid_union_ok,
          ref_8m_chw=np.stack(ref_8m_bands, axis=0),
          ref_8m_valid_hw=ref_8m_ok,
          weights=gs_weights,
      )
      cbers_gs_stats = gs_stats
      row_out["gs_inverse_max_abs_error"] = gs_stats["gs_inverse_max_abs_error"]
      row_out["gs_equivalence_max_abs_error"] = gs_stats["gs_equivalence_max_abs_error"]
      row_out["sam_mean_deg"] = gs_stats["sam_mean_deg"]
      row_out["ergas"] = gs_stats["ergas"]
      row_out["gs_comparison_count"] = gs_stats["gs_comparison_count"]
      row_out["t_p05_radiometry_s"] = round(time.perf_counter() - t_p05_start, 3)
      band_names = CBERS_BAND_NAMES
    else:
      t_p04_acc = 0.0
      t_p05_acc = 0.0
      s2_order = ("red", "green", "blue", "nir", "swir16", "swir22")
      aligned_s2 = []
      valid_union_ok = np.ones((dst_grid.height, dst_grid.width), dtype=bool)

      for b_idx, lname in enumerate(s2_order):
        rrec = raw_records[lname]
        t_rad = time.perf_counter()
        enc = resolve_sentinel_encoding(
            stac_scale=rrec.stac_scale,
            stac_offset=rrec.stac_offset,
            tiff_scale=rrec.source_scale,
            tiff_offset=rrec.source_offset,
            fail_on_unknown=bool(cfg.pilot["fail_on_unknown_encoding"]),
        )
        with rasterio.open(run_dir / rrec.local_path) as src:
          arr = src.read(1)
          msk = src.read_masks(1)
          # In Sentinel-2 C1 L2A, DN == 0 is explicitly reserved for NoData (§8.2).
          s_valid = compute_source_valid_mask(
              arr, msk, src.nodata, zero_is_nodata=True
          )
          tr, crs = src.transform, src.crs
        refl64, _, _ = decode_sentinel_band_float64(arr, s_valid, enc)
        t_p05_acc += time.perf_counter() - t_rad

        t_aln = time.perf_counter()
        ab = align_continuous_band(
            refl64, s_valid, tr, crs, dst_grid, conservative_support=conservative
        )
        t_p04_acc += time.perf_counter() - t_aln

        aligned_s2.append(ab.data)
        valid_union_ok &= ab.valid_mask
        bname = SENTINEL_BAND_NAMES[b_idx]
        band_meta_by_name[bname] = {
            "raw": rrec,
            "applied_scale": enc.applied_scale,
            "applied_offset": enc.applied_offset,
            "aligned_invalid_count": ab.aligned_invalid_count,
        }
        encoding_entries.append(
            _build_encoding_entry(
                sensor_id, bname, rrec, enc.applied_scale, enc.applied_offset, stac_item_id
            )
        )

      row_out["source_encoding_status"] = "resolved_asset_scale_offset"
      if "scl" in raw_records:
        t_aln = time.perf_counter()
        with rasterio.open(run_dir / raw_records["scl"].local_path) as src:
          scl_raw = src.read(1)
          scl_msk = src.read_masks(1)
          scl_sv = compute_source_valid_mask(scl_raw, scl_msk, None)
          scl_ab = align_categorical_band(
              scl_raw, scl_sv, src.transform, src.crs, dst_grid
          )
          scl_aligned_arr = scl_ab.data
          scl_aligned_support = scl_ab.valid_mask
        t_p04_acc += time.perf_counter() - t_aln

      row_out["t_p04_align_s"] = round(t_p04_acc, 3)
      row_out["t_p05_radiometry_s"] = round(t_p05_acc, 3)
      n_mask_hw = ~valid_union_ok
      pre_fill_chw = np.stack(aligned_s2, axis=0)
      band_names = SENTINEL_BAND_NAMES

    # Check if user already provided a manual QGIS cloud/shadow mask for this sample.
    manual_cloud_hw = None
    manual_shadow_hw = None
    manual_src = "none"
    manual_rel = None
    manual_sha = None
    if manual_masks_dir is not None:
      mpath = find_manual_mask_for_sample(sample_id, run_dir=run_dir, masks_dir=manual_masks_dir)
      if mpath is not None:
        mc, ms, msrc, msha = load_manual_cloud_shadow_mask(mpath, dst_grid)
        if msrc != "none":
          manual_cloud_hw = mc
          manual_shadow_hw = ms
          manual_src = msrc
          manual_sha = msha
          manual_rel = (
              mpath.relative_to(run_dir).as_posix()
              if mpath.is_relative_to(run_dir)
              else mpath.as_posix()
          )

    # Build provisional/reviewed quality masks so known clouds/shadows are excluded as IDW donors (§9.2).
    q_masks = build_quality_masks(
        n_mask_hw,
        sensor_id=sensor_id,
        scl_hw=scl_aligned_arr,
        scl_support_hw=scl_aligned_support,
        manual_cloud_hw=manual_cloud_hw,
        manual_shadow_hw=manual_shadow_hw,
        manual_mask_source=manual_src,
        manual_mask_path=manual_rel,
        manual_mask_sha256=manual_sha,
    )
    excluded_donors = q_masks.quality_flags_u8 > 0

    # P06: NoData fraction gate, deterministic IDW, fixed scaling, and [0, 1] clipping.
    t_p06_start = time.perf_counter()
    logger.info(
        "  %s[P06-P07] Checking NoData (max_frac=%.2f%%, max_dist=%.1fm), IDW, scaling, and exporting...",
        log_prefix,
        100.0 * max_nodata_frac,
        sensor_max_dist_m,
    )
    fs_res = fill_and_scale(
        pre_fill_chw,
        n_mask_hw,
        sensor_id=sensor_id,
        gsd_m=dst_grid.gsd_m,
        max_fraction=max_nodata_frac,
        max_distance_m=sensor_max_dist_m,
        idw_power=idw_power,
        excluded_donors_hw=excluded_donors if np.any(excluded_donors) else None,
        cbers_divisor=float(cbers_dn_max),
        clip_min=clip_min,
        clip_max=clip_max,
    )
    row_out["t_p06_nodata_idw_s"] = round(time.perf_counter() - t_p06_start, 3)
    row_out["nodata_pixel_count"] = fs_res.nodata_pixel_count
    row_out["nodata_fraction"] = fs_res.nodata_fraction
    if fs_res.idw is not None:
      row_out["nodata_max_distance_m"] = fs_res.idw.nodata_max_distance_m
      row_out["inpaint_applied"] = fs_res.idw.inpaint_applied
      row_out["inpainted_pixel_count"] = fs_res.idw.inpainted_pixel_count
      row_out["inpaint_unfilled_count"] = fs_res.idw.inpaint_unfilled_count
      row_out["donor_count_min"] = fs_res.idw.donor_count_min

    if not fs_res.accepted:
      row_out["attempt_status"] = "rejected"
      row_out["reason_code"] = fs_res.rejection_reason
      row_out["elapsed_seconds"] = round(time.perf_counter() - t0, 3)
      obs_dist = row_out["nodata_max_distance_m"]
      dist_msg = f"{obs_dist:.2f}m" if obs_dist is not None else "n/a"
      logger.warning(
          "%sREJECTED: %s (N=%d / %.4f%%, max_dist=%s, limit=%.1fm, %.1fs)",
          log_prefix,
          fs_res.rejection_reason,
          fs_res.nodata_pixel_count,
          100.0 * fs_res.nodata_fraction,
          dist_msg,
          sensor_max_dist_m,
          row_out["elapsed_seconds"],
      )
      sample_issues.append({
          "severity": "WARNING",
          "category": "SCENE",
          "reason_code": fs_res.rejection_reason,
          "sample_id": sample_id,
          "attempt_id": attempt_id,
          "pair_id": pair_id,
          "evidence": (
              f"nodata_fraction={fs_res.nodata_fraction:.5f}, "
              f"nodata_max_distance_m={obs_dist}, limit_m={sensor_max_dist_m}"
          ),
          "recommended_action": "Try alternative STAC scene for this AOI/sensor.",
          "resolved": False,
      })
      audit.log(
          stage="P06",
          event_type="attempt_rejected",
          severity="WARNING",
          aoi_id=aoi_id,
          sample_id=sample_id,
          attempt_id=attempt_id,
          reason_code=str(fs_res.rejection_reason),
          new_value="rejected",
          message=f"N={fs_res.nodata_pixel_count} ({100.0 * fs_res.nodata_fraction:.4f}%), max_dist={dist_msg}, limit={sensor_max_dist_m:.1f}m",
      )
      outcome = _SampleOutcome(
          row_out=row_out,
          band_rows=sample_band_rows,
          candidate_row=candidate_row,
          issues=sample_issues,
          cloud_entry=cloud_entry,
          encoding_entries=encoding_entries,
          validity_mask_rel=None,
          image_rel=None,
          config_sha256=cfg.config_sha256,
      )
      _save_sample_outcome(run_dir, sample_id, outcome)
      return outcome

    # P07: Atomic GeoTIFF export + reopen verification + GS before/after visual plate.
    t_p07_start = time.perf_counter()
    exported = export_and_verify_attempt(
        image_chw_f32=fs_res.image_chw_f32,
        masks=q_masks,
        grid=dst_grid,
        band_names=band_names,
        radiometric_unit=fs_res.radiometric_unit,
        processed_dir=run_dir / "processed" / sensor_id / sample_id / attempt_id,
        quality_dir=run_dir / "quality" / sensor_id / sample_id / attempt_id,
    )
    if (
        sensor_id == "cbers"
        and cbers_ms_before_gs is not None
        and cbers_pan_aligned is not None
        and cbers_gs_stats is not None
    ):
      save_gs_before_after_png(
          sample_id=sample_id,
          ms_before_chw_unit=np.clip(cbers_ms_before_gs / float(cbers_dn_max), 0.0, 1.0),
          fused_after_chw_unit=fs_res.image_chw_f32,
          pan_hw_unit=np.clip(cbers_pan_aligned / float(cbers_dn_max), 0.0, 1.0),
          valid_hw=~n_mask_hw,
          gs_stats=cbers_gs_stats,
          output_png=run_dir / "report" / "gs_comparisons" / f"{sample_id}_gs_before_after.png",
      )
    row_out["t_p07_export_s"] = round(time.perf_counter() - t_p07_start, 3)

    validity_rel = exported.validity_mask_path.relative_to(run_dir).as_posix()
    image_rel = exported.image_path.relative_to(run_dir).as_posix()
    row_out["grid_pass"] = exported.grid_pass
    row_out["finite_pass"] = exported.finite_pass
    row_out["range_pass"] = exported.range_pass
    row_out["mask_pass"] = exported.mask_pass
    row_out["cloud_fraction"] = q_masks.aoi_cloud_fraction
    row_out["shadow_fraction"] = q_masks.aoi_shadow_fraction
    row_out["cloud_shadow_fraction"] = q_masks.cloud_shadow_fraction
    row_out["numeric_valid_fraction"] = q_masks.numeric_valid_fraction
    row_out["valid_fraction"] = q_masks.valid_fraction
    row_out["atmospheric_review_status"] = q_masks.atmospheric_review_status
    row_out["cloud_shadow_mask_path"] = exported.cloud_shadow_mask_path.relative_to(run_dir).as_posix()
    row_out["cloud_shadow_mask_sha256"] = exported.cloud_shadow_mask_sha256
    row_out["manual_cloud_shadow_mask_source"] = q_masks.manual_mask_source
    row_out["manual_cloud_shadow_mask_path"] = q_masks.manual_mask_path
    row_out["manual_cloud_shadow_mask_sha256"] = q_masks.manual_mask_sha256
    row_out["bytes_stored"] = exported.bytes_stored
    row_out["attempt_status"] = "review_pending"
    row_out["elapsed_seconds"] = round(time.perf_counter() - t0, 3)

    if sensor_id == "cbers" and "pan" in raw_records:
      pan_rec = raw_records["pan"]
      sample_band_rows.append({
          "sample_id": sample_id,
          "attempt_id": attempt_id,
          "sensor_id": sensor_id,
          "band_name": "PAN",
          "source_asset": pan_rec.asset_key,
          "source_dtype": pan_rec.source_dtype,
          "source_nbits": pan_rec.source_nbits,
          "source_nodata": pan_rec.source_nodata,
          "source_scale": pan_rec.stac_scale if pan_rec.stac_scale is not None else pan_rec.source_scale,
          "source_offset": pan_rec.stac_offset if pan_rec.stac_offset is not None else pan_rec.source_offset,
          "applied_scale": None,
          "applied_offset": None,
          "encoding_evidence": pan_rec.encoding_evidence,
          "native_dn_min": pan_rec.native_dn_min,
          "native_dn_max": pan_rec.native_dn_max,
          "native_invalid_count": pan_rec.native_invalid_count,
          "native_pixel_count": pan_rec.native_pixel_count,
          "aligned_invalid_count": None,
          "stats_valid_count": None,
      })

    for bs in fs_res.band_stats:
      bm = band_meta_by_name[bs.band_name]
      rrec = bm["raw"]
      sample_band_rows.append({
          "sample_id": sample_id,
          "attempt_id": attempt_id,
          "sensor_id": sensor_id,
          "source_asset": rrec.asset_key,
          "source_dtype": rrec.source_dtype,
          "source_nbits": rrec.source_nbits,
          "source_nodata": rrec.source_nodata,
          "source_scale": rrec.stac_scale if rrec.stac_scale is not None else rrec.source_scale,
          "source_offset": rrec.stac_offset if rrec.stac_offset is not None else rrec.source_offset,
          "applied_scale": bm["applied_scale"],
          "applied_offset": bm["applied_offset"],
          "encoding_evidence": rrec.encoding_evidence,
          "native_dn_min": rrec.native_dn_min,
          "native_dn_max": rrec.native_dn_max,
          "native_invalid_count": rrec.native_invalid_count,
          "native_pixel_count": rrec.native_pixel_count,
          "aligned_invalid_count": bm["aligned_invalid_count"],
          **asdict(bs),
      })

    review_below = float(cfg.pilot["diagnostics"]["valid_fraction_review_below"])
    if q_masks.valid_fraction is not None and q_masks.valid_fraction < review_below:
      sample_issues.append({
          "severity": "WARNING",
          "category": "REVIEW",
          "reason_code": "LOW_VALID_FRACTION",
          "sample_id": sample_id,
          "attempt_id": attempt_id,
          "pair_id": pair_id,
          "evidence": f"valid_fraction={q_masks.valid_fraction:.4f} < {review_below}",
          "recommended_action": "Inspect visual_review.pdf to decide scene acceptance.",
          "resolved": False,
      })

    v_msg = (
        f"valid_fraction={q_masks.valid_fraction:.4f}"
        if q_masks.valid_fraction is not None
        else f"valid_fraction=pending(numeric={q_masks.numeric_valid_fraction:.4f})"
    )
    audit.log(
        stage="P07",
        event_type="state_transition",
        aoi_id=aoi_id,
        sample_id=sample_id,
        attempt_id=attempt_id,
        old_value="processing",
        new_value="review_pending",
        message=f"{v_msg}, nodata={fs_res.nodata_fraction:.5f}",
    )
    v_log = (
        f"V={100.0 * q_masks.valid_fraction:.2f}%"
        if q_masks.valid_fraction is not None
        else f"V=pending(num={100.0 * q_masks.numeric_valid_fraction:.2f}%)"
    )
    logger.info(
        "%sreview_pending -> %s (N=%.4f%%, %s, %.1fs [dl=%.1fs])",
        log_prefix,
        exported.image_path.name,
        100.0 * fs_res.nodata_fraction,
        v_log,
        row_out["elapsed_seconds"],
        row_out["t_p03_download_s"] or 0.0,
    )
  except Exception as exc:  # pylint: disable=broad-except
    reason, category = _classify_error(exc)
    row_out["attempt_status"] = "failed" if category == "CODE" else "rejected"
    row_out["reason_code"] = reason
    row_out["elapsed_seconds"] = round(time.perf_counter() - t0, 3)
    row_out["review_note"] = str(exc)[:300]
    sample_issues.append({
        "severity": "BLOCKER" if category == "CODE" else "WARNING",
        "category": category,
        "reason_code": reason,
        "sample_id": sample_id,
        "attempt_id": attempt_id,
        "pair_id": pair_id,
        "evidence": str(exc)[:300],
        "recommended_action": "Inspect error and fix pipeline or try alternative scene.",
        "resolved": False,
    })
    audit.log(
        stage="PIPELINE",
        event_type="attempt_error",
        severity="ERROR",
        aoi_id=aoi_id,
        sample_id=sample_id,
        attempt_id=attempt_id,
        reason_code=reason,
        new_value=row_out["attempt_status"],
        message=str(exc)[:300],
    )
    logger.error("%s%s: %s", log_prefix, reason, exc)

  outcome = _SampleOutcome(
      row_out=row_out,
      band_rows=sample_band_rows,
      candidate_row=candidate_row,
      issues=sample_issues,
      cloud_entry=cloud_entry,
      encoding_entries=encoding_entries,
      validity_mask_rel=validity_rel,
      image_rel=image_rel,
      config_sha256=cfg.config_sha256,
  )
  _save_sample_outcome(run_dir, sample_id, outcome)
  return outcome


def run_pilot_pipeline(
    cfg: PilotConfig,
    *,
    output_base_dir: Path | None = None,
    run_id: str | None = None,
    plan_only: bool = False,
    limit: int | None = None,
    acquisition_order: str | None = None,
    workers: int | None = None,
    resume: bool = False,
    reuse_raw_from: Path | None = None,
    manual_masks_dir: Path | None = None,
    tests_results: list[dict[str, Any]] | None = None,
    screen_previews: bool | None = None,
    enable_substitution: bool | None = None,
    full_dataset: bool = False,
    sensor_filter: str | None = None,
    use_cbers_scene_cache: bool = False,
    scene_download_workers: int = 2,
) -> PilotRunSummary:
  """Executes P01–P08 for the pilot (32 images) or full dataset (`full_dataset=True`)."""
  effective_workers = int(
      workers if workers is not None else cfg.pilot.get("max_concurrent_acquisitions", 1)
  )
  if effective_workers < 1:
    raise ValueError(f"workers must be >= 1, got {effective_workers}.")

  eff_screen = (
      bool(screen_previews)
      if screen_previews is not None
      else bool(cfg.pilot.get("screen_rgb_previews", True))
  )
  eff_subst = (
      bool(enable_substitution)
      if enable_substitution is not None
      else bool(cfg.pilot.get("enable_scene_substitution", True))
  )

  base = (output_base_dir or Path(cfg.pilot["output_dir"])).expanduser().resolve()
  if run_id is not None:
    actual_run_id = run_id
  elif resume:
    latest_id = _find_latest_run_id(base)
    if latest_id is not None:
      actual_run_id = latest_id
      logger.info("[P01] --resume selected latest existing run: %s", actual_run_id)
    else:
      actual_run_id = cfg.make_run_id()
      logger.info(
          "[P01] --resume requested but no previous run found in %s; starting new run %s.",
          base,
          actual_run_id,
      )
  else:
    actual_run_id = cfg.make_run_id()

  run_dir = (base / actual_run_id).expanduser().resolve()
  run_dir.mkdir(parents=True, exist_ok=True)

  prior_run_dir = reuse_raw_from.expanduser().resolve() if reuse_raw_from is not None else None
  prior_raw_map = _index_prior_raw_dirs(prior_run_dir)
  if prior_run_dir is not None:
    _seed_stac_cache(prior_run_dir, run_dir / "stac")
    logger.info(
        "[P01] Reusing STAC cache & %d raw sample directories from %s",
        len(prior_raw_map),
        prior_run_dir,
    )

  code_rev = _code_revision()
  manifest_sha = sha256_file(cfg.acquisition_manifest_parquet)
  if not (resume and (run_dir / "config_snapshot.yaml").is_file()):
    cfg.write_snapshot(run_dir)
  _write_run_metadata(run_dir, actual_run_id, cfg, manifest_sha, code_rev)
  audit = _AuditLogger(run_dir / "metadata" / "audit_log.csv", actual_run_id)

  # P01: Load existing plan on resume, or build pilot / full-dataset manifest.
  avail_df = (
      pd.read_parquet(cfg.availability_parquet)
      if cfg.availability_parquet.is_file()
      else None
  )
  full_manifest_all = pd.read_parquet(cfg.acquisition_manifest_parquet)
  normalized_sensor = sensor_filter.strip().lower() if sensor_filter else None
  if normalized_sensor not in (None, "cbers", "sentinel"):
    raise ValueError(
        f"Invalid sensor_filter={sensor_filter!r}; expected 'cbers', 'sentinel', or None."
    )

  existing_manifest = run_dir / "pilot_manifest.parquet"
  existing_selection = run_dir / "pilot_selection.json"
  if resume and existing_manifest.is_file() and existing_selection.is_file():
    logger.info("[P01] Resuming run %s -> %s", actual_run_id, run_dir)
    pilot_df = pd.read_parquet(existing_manifest)
    selection_metadata = json.loads(existing_selection.read_text(encoding="utf-8"))
    if normalized_sensor is not None:
      pilot_df = pilot_df[
          pilot_df["sensor_id"].astype(str).str.lower() == normalized_sensor
      ].copy()
      selection_metadata["planned_images"] = len(pilot_df)
    audit.log(
        stage="P01",
        event_type="pilot_resumed",
        message=f"Resumed run with {len(pilot_df)} planned images (workers={effective_workers}).",
    )
  elif full_dataset:
    logger.info(
        "[P01] Planning FULL dataset run %s (sensor=%s) -> %s",
        actual_run_id,
        normalized_sensor or "all",
        run_dir,
    )
    pilot_df = full_manifest_all.copy()
    if normalized_sensor is not None:
      pilot_df = pilot_df[
          pilot_df["sensor_id"].astype(str).str.lower() == normalized_sensor
      ].copy()
    pilot_df["sample_id"] = [
        format_sample_id(s, a)
        for s, a in zip(pilot_df["sensor_id"], pilot_df["aoi_id"])
    ]
    pilot_df["pilot_stratum"] = [
        f"full_{s}_{sp}" for s, sp in zip(pilot_df["sensor_id"], pilot_df["split"])
    ]
    selection_metadata = {
        "mode": "full_dataset",
        "sensor_filter": normalized_sensor,
        "seed": int(cfg.pilot["seed"]),
        "planned_aois": int(pilot_df["aoi_id"].nunique()),
        "planned_images": int(len(pilot_df)),
        "distinct_stac_items": int(pilot_df["stac_item_id"].nunique()),
        "case_coverage": [],
    }
    pilot_df.to_parquet(existing_manifest, index=False)
    write_strict_json(existing_selection, selection_metadata)
    logger.info(
        "[P01] Queued FULL dataset: %d AOIs / %d images (%d distinct STAC items).",
        selection_metadata["planned_aois"],
        len(pilot_df),
        selection_metadata["distinct_stac_items"],
    )
    audit.log(
        stage="P01",
        event_type="full_dataset_planned",
        message=(
            f"Full dataset (sensor={normalized_sensor or 'all'}): "
            f"{selection_metadata['planned_aois']} AOIs / {len(pilot_df)} images."
        ),
    )
  else:
    logger.info("[P01] Planning pilot run %s -> %s", actual_run_id, run_dir)
    plan_res = plan_pilot(full_manifest_all, avail_df, seed=int(cfg.pilot["seed"]))
    pilot_df = plan_res.pilot_manifest_df
    selection_metadata = plan_res.selection_metadata
    if normalized_sensor is not None:
      pilot_df = pilot_df[
          pilot_df["sensor_id"].astype(str).str.lower() == normalized_sensor
      ].copy()
      selection_metadata["planned_aois"] = int(pilot_df["aoi_id"].nunique())
      selection_metadata["planned_images"] = int(len(pilot_df))
      selection_metadata["distinct_stac_items"] = int(pilot_df["stac_item_id"].nunique())
    pilot_df.to_parquet(existing_manifest, index=False)
    write_strict_json(existing_selection, selection_metadata)
    logger.info(
        "[P01] Selected %d AOIs / %d images (%d distinct STAC items).",
        selection_metadata["planned_aois"],
        len(pilot_df),
        selection_metadata["distinct_stac_items"],
    )
    audit.log(
        stage="P01",
        event_type="pilot_planned",
        message=f"Selected {selection_metadata['planned_aois']} AOIs / {len(pilot_df)} images.",
    )

  nodata_policy = {
      "max_fraction": float(cfg.preprocessing["nodata"]["max_fraction"]),
      "max_distance_m_by_sensor": dict(
          cfg.preprocessing["nodata"].get("max_distance_m_by_sensor")
          or {"cbers": 20.0, "sentinel": 10.0}
      ),
  }

  if plan_only:
    report = build_pilot_reports(
        run_id=actual_run_id,
        run_dir=run_dir,
        code_revision=code_rev,
        config_sha256=cfg.config_sha256,
        manifest_sha256=manifest_sha,
        seed=int(cfg.pilot["seed"]),
        selection_metadata=selection_metadata,
        sample_rows=[],
        band_rows=[],
        pair_rows=[],
        cloud_audit=[],
        encoding_variants=[],
        issues=[],
        tests_results=tests_results,
        nodata_policy=nodata_policy,
    )
    return PilotRunSummary(
        run_id=actual_run_id,
        run_dir=run_dir,
        automatic_gate=report["automatic_gate"],
        planned_images=len(pilot_df),
        review_pending=0,
        rejected=0,
        failed=0,
        report_json_path=run_dir / "report" / "pilot_report.json",
        report_md_path=run_dir / "report" / "pilot_report.md",
    )

  # Read AOI geometries directly from sampling_plan.gpkg (§6).
  plan_gdf = gpd.read_file(cfg.sampling_plan_gpkg)
  aoi_bounds_map = {
      str(r.aoi_id): tuple(r.geometry.bounds)
      for r in plan_gdf[["aoi_id", "geometry"]].itertuples(index=False)
  }
  aoi_block_map = {
      str(r.aoi_id): str(r.block_id)
      for r in plan_gdf[["aoi_id", "block_id"]].itertuples(index=False)
  }
  scene_count_map: dict[tuple[str, str], int | None] = {}
  if avail_df is not None:
    for r in avail_df.to_dict("records"):
      scene_count_map[(str(r["aoi_id"]), "cbers")] = (
          int(r["cbers_scene_count"]) if pd.notna(r.get("cbers_scene_count")) else None
      )
      scene_count_map[(str(r["aoi_id"]), "sentinel")] = (
          int(r["sentinel_scene_count"]) if pd.notna(r.get("sentinel_scene_count")) else None
      )

  # Map each paired sample_id to its partner's acquisition datetime from the full manifest
  # so <= 7d substitution constraints hold even when running one sensor per terminal window.
  partner_datetime_map: dict[str, str] = {}
  paired_source = full_manifest_all.copy()
  paired_source["sample_id"] = [
      format_sample_id(s, a)
      for s, a in zip(paired_source["sensor_id"], paired_source["aoi_id"])
  ]
  for pid, grp in paired_source[paired_source["pair_id"].notna()].groupby("pair_id"):
    del pid
    g_recs = grp.to_dict("records")
    if len(g_recs) == 2:
      partner_datetime_map[str(g_recs[0]["sample_id"])] = str(g_recs[1]["acquisition_datetime"])
      partner_datetime_map[str(g_recs[1]["sample_id"])] = str(g_recs[0]["acquisition_datetime"])

  effective_order = acquisition_order or str(
      cfg.pilot.get("acquisition_order", "sentinel-train-first")
  )
  ordered_df = sort_manifest_by_order(pilot_df, order=effective_order)
  work_df = ordered_df.head(limit) if limit is not None else ordered_df
  records = work_df.to_dict("records")
  total = len(records)
  logger.info(
      "[P01] Acquisition order='%s' (%d images queued, workers=%d, resume=%s, screen=%s, subst=%s).",
      effective_order,
      total,
      effective_workers,
      resume,
      eff_screen,
      eff_subst,
  )

  outcomes_by_idx: dict[int, _SampleOutcome] = {}
  scene_cache = (
      SceneCacheManager(run_dir, max_concurrent_downloads=scene_download_workers)
      if use_cbers_scene_cache
      else None
  )

  def _run_batch(
      batch_items: list[tuple[int, dict[str, Any]]],
      *,
      cache: SceneCacheManager | None,
      stagger_s: float = 0.0,
  ) -> None:
    if effective_workers == 1 or len(batch_items) <= 1:
      for idx, rec in batch_items:
        outcomes_by_idx[idx] = _process_single_sample(
            idx=idx,
            total=total,
            rec=rec,
            cfg=cfg,
            run_dir=run_dir,
            audit=audit,
            aoi_bounds_map=aoi_bounds_map,
            aoi_block_map=aoi_block_map,
            scene_count_map=scene_count_map,
            partner_datetime_map=partner_datetime_map,
            prior_raw_map=prior_raw_map,
            manual_masks_dir=manual_masks_dir,
            screen_previews=eff_screen,
            enable_substitution=eff_subst,
            resume=resume,
            scene_cache=cache,
        )
    else:
      with concurrent.futures.ThreadPoolExecutor(
          max_workers=min(effective_workers, len(batch_items))
      ) as pool:
        future_to_idx: dict[concurrent.futures.Future[_SampleOutcome], int] = {}
        for pos, (idx, rec) in enumerate(batch_items):
          if stagger_s > 0.0 and 0 < pos < effective_workers:
            time.sleep(stagger_s)
          fut = pool.submit(
              _process_single_sample,
              idx=idx,
              total=total,
              rec=rec,
              cfg=cfg,
              run_dir=run_dir,
              audit=audit,
              aoi_bounds_map=aoi_bounds_map,
              aoi_block_map=aoi_block_map,
              scene_count_map=scene_count_map,
              partner_datetime_map=partner_datetime_map,
              prior_raw_map=prior_raw_map,
              manual_masks_dir=manual_masks_dir,
              screen_previews=eff_screen,
              enable_substitution=eff_subst,
              resume=resume,
              scene_cache=cache,
          )
          future_to_idx[fut] = idx
        for fut in concurrent.futures.as_completed(future_to_idx):
          idx = future_to_idx[fut]
          outcomes_by_idx[idx] = fut.result()

  # Partition ordered records into Sentinel runs (direct COG parallel) and CBERS
  # scene-grouped batches (stage each STAC scene once, crop all AOIs locally, clean up).
  indexed_records = list(enumerate(records, start=1))
  cbers_items = [(i, r) for i, r in indexed_records if str(r["sensor_id"]).lower() == "cbers"]
  other_items = [(i, r) for i, r in indexed_records if str(r["sensor_id"]).lower() != "cbers"]

  # Preserve whether Sentinel or CBERS came first in `ordered_df`.
  sentinel_first = (
      bool(other_items)
      and (not cbers_items or other_items[0][0] < cbers_items[0][0])
  )

  def _execute_cbers_scene_grouped() -> None:
    if not cbers_items:
      return
    if scene_cache is None:
      # Keep AOIs grouped by (split, stac_item_id, aoi_id) so adjacent AOIs on the
      # same CBERS row share 16 MB strips inside GDAL's 256 MB VSI RAM cache.
      split_rank: dict[str, int] = {}
      for _, rec in cbers_items:
        sp = str(rec["split"]).strip().lower()
        if sp not in split_rank:
          split_rank[sp] = len(split_rank)
      cbers_locality_ordered = sorted(
          cbers_items,
          key=lambda pair: (
              split_rank[str(pair[1]["split"]).strip().lower()],
              str(pair[1]["stac_item_id"]),
              str(pair[1]["aoi_id"]),
          ),
      )
      cbers_has_cog_mirror = bool(cfg.acquisition["cbers"].get("cog_mirror_base_url"))
      _run_batch(
          cbers_locality_ordered,
          cache=None,
          stagger_s=0.0 if cbers_has_cog_mirror else 1.5,
      )
      return

    # Load already-completed CBERS checkpoints upfront so completed scenes are skipped.
    pending_cbers: list[tuple[int, dict[str, Any]]] = []
    for idx, rec in cbers_items:
      sid = str(rec["sample_id"])
      if resume:
        loaded = _try_load_resumed_outcome(run_dir, sid, cfg.config_sha256)
        if loaded is not None:
          logger.info(
              "[%d/%d %s] Resumed (%s, preserved)",
              idx,
              total,
              sid,
              loaded.row_out.get("attempt_status"),
          )
          outcomes_by_idx[idx] = loaded
          continue
      pending_cbers.append((idx, rec))

    if not pending_cbers:
      return

    # Group pending CBERS AOIs by (split, stac_item_id) while keeping `--order` split priority.
    scene_groups: dict[tuple[str, str], list[tuple[int, dict[str, Any]]]] = {}
    group_order: list[tuple[str, str]] = []
    for idx, rec in pending_cbers:
      key = (str(rec["split"]).strip().lower(), str(rec["stac_item_id"]))
      if key not in scene_groups:
        scene_groups[key] = []
        group_order.append(key)
      scene_groups[key].append((idx, rec))

    logger.info(
        "[SCENE-CACHE] CBERS grouped into %d scene batches covering %d pending AOIs "
        "(download_workers=%d, processing_workers=%d).",
        len(group_order),
        len(pending_cbers),
        scene_download_workers,
        effective_workers,
    )

    cbers_acq = cfg.acquisition["cbers"]
    cbers_asset_keys = list(cbers_acq["assets"].values())
    stac_root = run_dir / "stac"
    max_attempts = int(cfg.pilot["max_http_attempts"])
    timeout_s = int(cfg.pilot["http_timeout_s"])
    retry_wait_s = float(cfg.pilot.get("http_retry_wait_s", 60.0))

    for g_idx, (split_key, item_id) in enumerate(group_order, start=1):
      batch = scene_groups[(split_key, item_id)]
      collection_id = str(batch[0][1]["collection_id"])

      # Skip downloading the full scene if every AOI in this batch already has raw cutouts.
      all_have_prior_raw = all(
          prior_raw_map.get((str(r["sample_id"]), item_id)) is not None
          for _, r in batch
      )
      staged_ok = False
      if not all_have_prior_raw:
        try:
          logger.info(
              "[SCENE-CACHE] Batch %d/%d (%s | %s | %d AOIs)",
              g_idx,
              len(group_order),
              split_key,
              item_id,
              len(batch),
          )
          wrapper, _, _, _ = resolve_and_archive_stac_item(
              provider=str(cbers_acq["provider"]),
              stac_url=str(cbers_acq["stac_url"]),
              collection=collection_id,
              item_id=item_id,
              stac_root=stac_root,
              max_attempts=max_attempts,
              timeout_s=timeout_s,
              retry_wait_s=retry_wait_s,
          )
          assets_map = (wrapper.get("item") or {}).get("assets") or {}
          present_keys = [k for k in cbers_asset_keys if k in assets_map]
          if present_keys:
            scene_cache.stage_scene(
                stac_item_id=item_id,
                assets_map=assets_map,
                asset_keys=present_keys,
                aoi_count=len(batch),
                max_attempts=max(max_attempts, 5),
                retry_wait_s=retry_wait_s,
            )
            staged_ok = True
        except Exception as exc:  # pylint: disable=broad-except
          logger.warning(
              "[SCENE-CACHE] Could not stage %s (%s); falling back to per-AOI reads.",
              item_id,
              exc,
          )

      try:
        _run_batch(batch, cache=scene_cache if staged_ok else None)
      finally:
        if staged_ok:
          scene_cache.release_scene(item_id)

  if sentinel_first:
    _run_batch(other_items, cache=None)
    _execute_cbers_scene_grouped()
  else:
    _execute_cbers_scene_grouped()
    _run_batch(other_items, cache=None)

  # Aggregate outcomes strictly in work_df order for deterministic tables and reports.
  sample_rows: list[dict[str, Any]] = []
  band_rows: list[dict[str, Any]] = []
  candidate_rows: list[dict[str, Any]] = []
  issues: list[dict[str, Any]] = []
  encoding_tracker: dict[tuple[Any, ...], dict[str, Any]] = {}
  cloud_tracker: dict[tuple[str, str | None, str], list[Any]] = {}
  attempt_validity_paths: dict[str, Path] = {}
  attempt_image_paths: dict[str, Path] = {}
  resumed_count = 0

  for idx in range(1, total + 1):
    out = outcomes_by_idx[idx]
    if out.resumed:
      resumed_count += 1
    sample_rows.append(out.row_out)
    band_rows.extend(out.band_rows)
    if out.candidate_row is not None:
      candidate_rows.append(out.candidate_row)
    issues.extend(out.issues)
    if out.cloud_entry is not None:
      ce = out.cloud_entry
      cloud_tracker.setdefault(
          (ce["sensor_id"], ce["cloud_property"], ce["cloud_metadata_status"]), []
      ).append((ce["stac_item_id"], ce["scene_cloud_cover_raw"]))
    for enc_entry in out.encoding_entries:
      _merge_encoding_entry(encoding_tracker, enc_entry)
    sid_str = str(out.row_out["sample_id"])
    if out.validity_mask_rel:
      attempt_validity_paths[sid_str] = run_dir / out.validity_mask_rel
    if out.image_rel:
      attempt_image_paths[sid_str] = run_dir / out.image_rel

  if resume:
    logger.info(
        "[P07] Resume summary: %d preserved from checkpoint, %d processed in this run.",
        resumed_count,
        total - resumed_count,
    )

  # Pair geometry & residual coregistration diagnostics (§11).
  pair_rows: list[dict[str, Any]] = []
  max_delta_s = int(cfg.acquisition["max_pair_delta_seconds"])
  geom_warn_m = float(cfg.pilot["diagnostics"]["geometric_residual_review_above_m"])
  paired_ids = sorted({str(r["pair_id"]) for r in sample_rows if r.get("pair_id")})
  for pid in paired_ids:
    p_entries = [r for r in sample_rows if r.get("pair_id") == pid]
    c_row = next((r for r in p_entries if r["sensor_id"] == "cbers"), None)
    s_row = next((r for r in p_entries if r["sensor_id"] == "sentinel"), None)
    if c_row is None or s_row is None:
      continue
    pr = audit_pair_geometry(
        pair_id=pid,
        aoi_id=str(c_row["aoi_id"]),
        group_id=str(c_row["group_id"]),
        class_candidate=str(c_row["class_candidate"]),
        cbers_sample_id=str(c_row["sample_id"]),
        sentinel_sample_id=str(s_row["sample_id"]),
        cbers_attempt_id=str(c_row["attempt_id"]),
        sentinel_attempt_id=str(s_row["attempt_id"]),
        cbers_datetime=str(c_row["acquisition_datetime"]),
        sentinel_datetime=str(s_row["acquisition_datetime"]),
        cbers_validity_path=attempt_validity_paths.get(str(c_row["sample_id"])),
        sentinel_validity_path=attempt_validity_paths.get(str(s_row["sample_id"])),
        cbers_image_path=attempt_image_paths.get(str(c_row["sample_id"])),
        sentinel_image_path=attempt_image_paths.get(str(s_row["sample_id"])),
        max_pair_delta_seconds=max_delta_s,
    )
    pair_rows.append(pr)
    rmse_val = pr.get("coregistration_rmse_m")
    if rmse_val is not None and float(rmse_val) > geom_warn_m:
      issues.append({
          "severity": "WARNING",
          "category": "REVIEW",
          "reason_code": "GEOMETRIC_RESIDUAL_HIGH",
          "sample_id": str(c_row["sample_id"]),
          "attempt_id": str(c_row["attempt_id"]),
          "pair_id": pid,
          "evidence": (
              f"dx={pr.get('shift_dx_m')}m, dy={pr.get('shift_dy_m')}m, "
              f"rmse={rmse_val}m > {geom_warn_m}m"
          ),
          "recommended_action": "Inspect pair alignment visually in review_workspace.",
          "resolved": False,
      })

  # Persist structured Parquet tables (§13).
  meta_dir = run_dir / "metadata"
  meta_dir.mkdir(parents=True, exist_ok=True)
  pd.DataFrame(sample_rows).to_parquet(meta_dir / "attempts.parquet", index=False)
  pd.DataFrame(sample_rows).to_parquet(meta_dir / "samples.parquet", index=False)
  pd.DataFrame(candidate_rows).to_parquet(
      meta_dir / "acquisition_candidates.parquet", index=False
  )
  pd.DataFrame(pair_rows).to_parquet(meta_dir / "pairs.parquet", index=False)

  cloud_audit = [
      {
          "sensor_id": k[0],
          "cloud_property": k[1],
          "cloud_metadata_status": k[2],
          "count": len(v),
          "example_items": [x[0] for x in v[:3]],
          "example_raw_values": [x[1] for x in v[:3]],
      }
      for k, v in sorted(cloud_tracker.items(), key=str)
  ]
  encoding_variants = list(encoding_tracker.values())

  # P08: Generate compact report package, visual PDF, and interactive review workspace.
  logger.info("[P08] Building pilot reports, visual_review.pdf, and review_workspace...")
  report = build_pilot_reports(
      run_id=actual_run_id,
      run_dir=run_dir,
      code_revision=code_rev,
      config_sha256=cfg.config_sha256,
      manifest_sha256=manifest_sha,
      seed=int(cfg.pilot["seed"]),
      selection_metadata=selection_metadata,
      sample_rows=sample_rows,
      band_rows=band_rows,
      pair_rows=pair_rows,
      cloud_audit=cloud_audit,
      encoding_variants=encoding_variants,
      issues=issues,
      tests_results=tests_results,
      nodata_policy=nodata_policy,
  )
  build_review_workspace(
      run_dir=run_dir,
      sample_rows=sample_rows,
      pair_rows=pair_rows,
      aoi_bounds_map=aoi_bounds_map,
      epsg=int(cfg.preprocessing["grid"]["epsg"]),
  )

  return PilotRunSummary(
      run_id=actual_run_id,
      run_dir=run_dir,
      automatic_gate=str(report["automatic_gate"]),
      planned_images=len(work_df),
      review_pending=int(report["observed"]["review_pending"]),
      rejected=int(report["observed"]["rejected"]),
      failed=int(report["observed"]["failed"]),
      report_json_path=run_dir / "report" / "pilot_report.json",
      report_md_path=run_dir / "report" / "pilot_report.md",
  )
