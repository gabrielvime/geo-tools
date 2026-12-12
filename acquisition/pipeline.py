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
from acquisition.export import audit_pair_geometry, build_quality_masks, export_and_verify_attempt
from acquisition.geometry import (
    align_categorical_band,
    align_continuous_band,
    build_target_grid,
    compute_source_valid_mask,
)
from acquisition.pilot import format_attempt_id, plan_pilot, sort_manifest_by_order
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
from acquisition.stac_client import (
    RawAssetRecord,
    acquire_raw_window,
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
    resume: bool,
) -> _SampleOutcome:
  """Executes P02–P07 for a single sample (thread-safe and checkpointed)."""
  t0 = time.perf_counter()
  aoi_id = str(rec["aoi_id"])
  sensor_id = str(rec["sensor_id"])
  sample_id = str(rec["sample_id"])
  attempt_id = format_attempt_id(sample_id, 1)
  collection_id = str(rec["collection_id"])
  stac_item_id = str(rec["stac_item_id"])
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
      "acquisition_datetime": str(rec["acquisition_datetime"]),
      "scene_cloud_cover_raw": None,
      "scene_cloud_cover_pct": None,
      "cloud_metadata_status": "missing",
      "attempt_status": "planned",
      "reason_code": None,
      "available_scene_count": scene_count_map.get((aoi_id, sensor_id)),
      "source_encoding_status": "unresolved",
      "grid_pass": False,
      "raw_integrity_pass": False,
      "nodata_pixel_count": None,
      "nodata_fraction": None,
      "nodata_max_distance_m": None,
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
      "valid_fraction": None,
      "finite_pass": False,
      "range_pass": False,
      "mask_pass": False,
      "target_visibility": "uncertain",
      "candidate_class_review": "pending",
      "review_status": "pending",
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
    logger.info("  %s[P02] Resolving STAC item %s/%s...", log_prefix, collection_id, stac_item_id)
    wrapper, stac_path, stac_sha, retries = resolve_and_archive_stac_item(
        provider=str(sensor_acq["provider"]),
        stac_url=str(sensor_acq["stac_url"]),
        collection=collection_id,
        item_id=stac_item_id,
        stac_root=stac_root,
        max_attempts=max_attempts,
        timeout_s=timeout_s,
        retry_wait_s=retry_wait_s,
    )
    item_dict = wrapper["item"]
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
        "candidate_rank": 1,
        "stac_json_path": stac_path.relative_to(run_dir).as_posix(),
        "stac_sha256": stac_sha,
        "http_retries": retries,
    }

    # P03: Download raw windowed assets + 4-px native halo.
    assets_map = item_dict.get("assets") or {}
    asset_cfg = sensor_acq["assets"]
    aoi_bounds = aoi_bounds_map[aoi_id]
    raw_dir = run_dir / "raw" / sensor_id / sample_id / attempt_id

    raw_records: dict[str, RawAssetRecord] = {}
    for logical_name, stac_key in asset_cfg.items():
      if stac_key not in assets_map:
        if logical_name == "scl":
          continue  # SCL missing is recorded as unknown quality, not radiometric NoData (§6).
        raise KeyError(f"ASSET_MISSING: {stac_item_id} missing asset '{stac_key}'.")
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
          log_prefix=log_prefix,
      )
    row_out["raw_integrity_pass"] = True
    audit.log(
        stage="P03",
        event_type="state_transition",
        aoi_id=aoi_id,
        sample_id=sample_id,
        attempt_id=attempt_id,
        old_value="downloading",
        new_value="processing",
    )

    # P04 & P05: Align, decode, fuse / compute N union.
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

    if sensor_id == "cbers":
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

      verify_cbers_10bit_coding(raw_arrays, raw_valids, expected_dn_max=cbers_dn_max)
      row_out["source_encoding_status"] = "confirmed_10bit_dn"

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
      encoding_entries.append(
          _build_encoding_entry(
              sensor_id, "PAN", raw_records["pan"], None, None, stac_item_id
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

      n_mask_hw = ~valid_union_ok
      gs_weights = tuple(float(w) for w in cfg.preprocessing["cbers"]["gs"]["weights"])
      pre_fill_chw, gs_stats = fuse_cbers_and_audit(
          ms_aligned_chw=np.stack(aligned_ms, axis=0),
          pan_aligned_hw=pan_ab.data,
          common_valid_k=valid_union_ok,
          ref_8m_chw=np.stack(ref_8m_bands, axis=0),
          ref_8m_valid_hw=ref_8m_ok,
          weights=gs_weights,
      )
      row_out["gs_inverse_max_abs_error"] = gs_stats["gs_inverse_max_abs_error"]
      row_out["gs_equivalence_max_abs_error"] = gs_stats["gs_equivalence_max_abs_error"]
      row_out["sam_mean_deg"] = gs_stats["sam_mean_deg"]
      row_out["ergas"] = gs_stats["ergas"]
      row_out["gs_comparison_count"] = gs_stats["gs_comparison_count"]
      band_names = CBERS_BAND_NAMES
    else:
      s2_order = ("red", "green", "blue", "nir", "swir16", "swir22")
      aligned_s2 = []
      valid_union_ok = np.ones((dst_grid.height, dst_grid.width), dtype=bool)

      for b_idx, lname in enumerate(s2_order):
        rrec = raw_records[lname]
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
        ab = align_continuous_band(
            refl64, s_valid, tr, crs, dst_grid, conservative_support=conservative
        )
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
        with rasterio.open(run_dir / raw_records["scl"].local_path) as src:
          scl_raw = src.read(1)
          scl_msk = src.read_masks(1)
          scl_sv = compute_source_valid_mask(scl_raw, scl_msk, None)
          scl_ab = align_categorical_band(
              scl_raw, scl_sv, src.transform, src.crs, dst_grid
          )
          scl_aligned_arr = scl_ab.data
          scl_aligned_support = scl_ab.valid_mask

      n_mask_hw = ~valid_union_ok
      pre_fill_chw = np.stack(aligned_s2, axis=0)
      band_names = SENTINEL_BAND_NAMES

    # Build provisional quality masks first so known clouds/shadows are excluded as IDW donors (§9.2).
    q_masks = build_quality_masks(
        n_mask_hw,
        sensor_id=sensor_id,
        scl_hw=scl_aligned_arr,
        scl_support_hw=scl_aligned_support,
    )
    excluded_donors = q_masks.quality_flags_u8 > 0

    # P06: NoData fraction gate, deterministic IDW, fixed scaling, and [0, 1] clipping.
    sensor_max_dist_m = float(max_dist_by_sensor.get(sensor_id, default_max_dist_m))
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

    # P07: Atomic GeoTIFF export + reopen verification.
    exported = export_and_verify_attempt(
        image_chw_f32=fs_res.image_chw_f32,
        masks=q_masks,
        grid=dst_grid,
        band_names=band_names,
        radiometric_unit=fs_res.radiometric_unit,
        processed_dir=run_dir / "processed" / sensor_id / sample_id / attempt_id,
        quality_dir=run_dir / "quality" / sensor_id / sample_id / attempt_id,
    )
    validity_rel = exported.validity_mask_path.relative_to(run_dir).as_posix()
    image_rel = exported.image_path.relative_to(run_dir).as_posix()
    row_out["grid_pass"] = exported.grid_pass
    row_out["finite_pass"] = exported.finite_pass
    row_out["range_pass"] = exported.range_pass
    row_out["mask_pass"] = exported.mask_pass
    row_out["cloud_fraction"] = q_masks.aoi_cloud_fraction
    row_out["shadow_fraction"] = q_masks.aoi_shadow_fraction
    row_out["valid_fraction"] = q_masks.valid_fraction
    row_out["bytes_stored"] = exported.bytes_stored
    row_out["attempt_status"] = "review_pending"
    row_out["elapsed_seconds"] = round(time.perf_counter() - t0, 3)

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
          "native_invalid_count": rrec.native_invalid_count,
          "native_pixel_count": rrec.native_pixel_count,
          "aligned_invalid_count": bm["aligned_invalid_count"],
          **asdict(bs),
      })

    review_below = float(cfg.pilot["diagnostics"]["valid_fraction_review_below"])
    if q_masks.valid_fraction < review_below:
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

    audit.log(
        stage="P07",
        event_type="state_transition",
        aoi_id=aoi_id,
        sample_id=sample_id,
        attempt_id=attempt_id,
        old_value="processing",
        new_value="review_pending",
        message=f"valid_fraction={q_masks.valid_fraction:.4f}, nodata={fs_res.nodata_fraction:.5f}",
    )
    logger.info(
        "%sreview_pending -> %s (N=%.4f%%, V=%.2f%%, %.1fs)",
        log_prefix,
        exported.image_path.name,
        100.0 * fs_res.nodata_fraction,
        100.0 * q_masks.valid_fraction,
        row_out["elapsed_seconds"],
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
) -> PilotRunSummary:
  """Executes P01–P08 for the 26 AOI / 32 image pilot in an isolated run directory.

  Args:
    cfg: Validated PilotConfig (read-only inventory reference).
    output_base_dir: Base directory for `<run_id>/` (defaults to `cfg.pilot["output_dir"]`).
    run_id: Optional explicit run ID (otherwise generated as `<UTC>_<config_hash8>`).
    plan_only: If True, executes P01 only (`pilot_manifest.parquet`, `pilot_selection.json`).
    limit: Optional cap on number of pilot rows processed (for smoke tests).
    acquisition_order: Optional preset or comma-separated `sensor:split` priority rules.
    workers: Number of concurrent image acquisitions (defaults to config, typically 1).
    resume: If True, resumes an interrupted run (specified by `run_id` or the latest
      existing run) preserving already-completed images and reusing valid raw cutouts.
  """
  effective_workers = int(
      workers if workers is not None else cfg.pilot.get("max_concurrent_acquisitions", 1)
  )
  if effective_workers < 1:
    raise ValueError(f"workers must be >= 1, got {effective_workers}.")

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

  code_rev = _code_revision()
  manifest_sha = sha256_file(cfg.acquisition_manifest_parquet)
  if not (resume and (run_dir / "config_snapshot.yaml").is_file()):
    cfg.write_snapshot(run_dir)
  _write_run_metadata(run_dir, actual_run_id, cfg, manifest_sha, code_rev)
  audit = _AuditLogger(run_dir / "metadata" / "audit_log.csv", actual_run_id)

  # P01: Load existing pilot plan on resume, or generate reproducible selection.
  avail_df = (
      pd.read_parquet(cfg.availability_parquet)
      if cfg.availability_parquet.is_file()
      else None
  )
  existing_manifest = run_dir / "pilot_manifest.parquet"
  existing_selection = run_dir / "pilot_selection.json"
  if resume and existing_manifest.is_file() and existing_selection.is_file():
    logger.info("[P01] Resuming pilot run %s -> %s", actual_run_id, run_dir)
    pilot_df = pd.read_parquet(existing_manifest)
    selection_metadata = json.loads(existing_selection.read_text(encoding="utf-8"))
    audit.log(
        stage="P01",
        event_type="pilot_resumed",
        message=f"Resumed run with {len(pilot_df)} planned images (workers={effective_workers}).",
    )
  else:
    logger.info("[P01] Planning pilot run %s -> %s", actual_run_id, run_dir)
    full_manifest = pd.read_parquet(cfg.acquisition_manifest_parquet)
    plan_res = plan_pilot(full_manifest, avail_df, seed=int(cfg.pilot["seed"]))
    pilot_df = plan_res.pilot_manifest_df
    selection_metadata = plan_res.selection_metadata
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

  effective_order = acquisition_order or str(
      cfg.pilot.get("acquisition_order", "sentinel-train-first")
  )
  ordered_df = sort_manifest_by_order(pilot_df, order=effective_order)
  work_df = ordered_df.head(limit) if limit is not None else ordered_df
  records = work_df.to_dict("records")
  total = len(records)
  logger.info(
      "[P01] Acquisition order='%s' (%d images queued, workers=%d, resume=%s, retry_wait=%ss).",
      effective_order,
      total,
      effective_workers,
      resume,
      cfg.pilot.get("http_retry_wait_s", 60),
  )

  outcomes_by_idx: dict[int, _SampleOutcome] = {}
  if effective_workers == 1:
    for idx, rec in enumerate(records, start=1):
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
          resume=resume,
      )
  else:
    with concurrent.futures.ThreadPoolExecutor(max_workers=effective_workers) as pool:
      future_to_idx = {
          pool.submit(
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
              resume=resume,
          ): idx
          for idx, rec in enumerate(records, start=1)
      }
      for fut in concurrent.futures.as_completed(future_to_idx):
        idx = future_to_idx[fut]
        outcomes_by_idx[idx] = fut.result()

  # Aggregate outcomes strictly in work_df order for deterministic tables and reports.
  sample_rows: list[dict[str, Any]] = []
  band_rows: list[dict[str, Any]] = []
  candidate_rows: list[dict[str, Any]] = []
  issues: list[dict[str, Any]] = []
  encoding_tracker: dict[tuple[Any, ...], dict[str, Any]] = {}
  cloud_tracker: dict[tuple[str, str | None, str], list[Any]] = {}
  attempt_validity_paths: dict[str, Path] = {}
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
    if out.validity_mask_rel:
      attempt_validity_paths[str(out.row_out["sample_id"])] = (
          run_dir / out.validity_mask_rel
      )

  if resume:
    logger.info(
        "[P07] Resume summary: %d preserved from checkpoint, %d processed in this run.",
        resumed_count,
        total - resumed_count,
    )

  # Pair geometry diagnostics (§11).
  pair_rows: list[dict[str, Any]] = []
  max_delta_s = int(cfg.acquisition["max_pair_delta_seconds"])
  paired_ids = sorted({str(r["pair_id"]) for r in sample_rows if r.get("pair_id")})
  for pid in paired_ids:
    p_entries = [r for r in sample_rows if r.get("pair_id") == pid]
    c_row = next((r for r in p_entries if r["sensor_id"] == "cbers"), None)
    s_row = next((r for r in p_entries if r["sensor_id"] == "sentinel"), None)
    if c_row is None or s_row is None:
      continue
    pair_rows.append(
        audit_pair_geometry(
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
            max_pair_delta_seconds=max_delta_s,
        )
    )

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

  # P08: Generate compact report package and automatic gate.
  logger.info("[P08] Building pilot reports and visual_review.pdf...")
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
