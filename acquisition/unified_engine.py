"""Unified STAC + XYZ/Quadkey acquisition engine with live progress and reporting.

Consumes any inventory output (`inventory_manifest.parquet`/`.csv`,
`inventory.gpkg`, `sampling_plan.gpkg`, or custom vector layers), supports
pilot or full concurrent execution across STAC and XYZ providers, writes
Review-Hub-compatible GeoTIFFs, quality masks, previews, structured logs, and
Markdown/JSON/CSV statistical reports.
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import math
import shutil
import threading
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
import requests
from PIL import Image
from pystac_client import Client
from rasterio.crs import CRS
from rasterio.enums import Resampling
from rasterio.transform import from_bounds
from rasterio.warp import transform_bounds

from acquisition.config import sha256_file, write_strict_json
from acquisition.export import build_quality_masks
from acquisition.geometry import (
    TargetGridSpec,
    align_categorical_band,
    align_continuous_band,
    compute_source_valid_mask,
)
from acquisition.radiometry import (
    decode_sentinel_band_float64,
    fuse_cbers_and_audit,
    resolve_sentinel_encoding,
)
from acquisition.stac_client import (
    acquire_raw_window,
    apply_cbers_cog_mirror_to_item,
    archive_stac_item_dict,
    inspect_cloud_metadata,
)
from acquisition.unified_config import (
    ProviderTargetConfig,
    UnifiedAcquisitionConfig,
    save_unified_config,
)
from inventory.inspect import read_generic_vector
from raster.interpolate import idw_fill
from webtiles.client import ProviderRateLimiter, fetch_aoi_mosaic
from webtiles.config import WebTileProviderConfig

logger = logging.getLogger(__name__)

AUDIT_COLUMNS = (
    "timestamp_utc",
    "level",
    "sample_id",
    "provider",
    "protocol",
    "stage",
    "status",
    "message",
)

_RESAMPLING_ENUM: dict[str, Resampling] = {
    "cubic": Resampling.cubic,
    "bilinear": Resampling.bilinear,
    "lanczos": Resampling.lanczos,
    "nearest": Resampling.nearest,
}


@dataclass(frozen=True)
class UnifiedRunSummary:
  """Compact summary returned by `run_unified_acquisition`."""

  run_id: str
  run_dir: Path
  mode: str  # "plan" | "pilot" | "full"
  status: str  # "planned" | "completed" | "cancelled"
  planned_images: int
  succeeded: int
  rejected: int
  failed: int
  skipped: int
  elapsed_seconds: float
  report_json_path: Path | None
  report_md_path: Path | None
  review_workspace_dir: Path | None

  def to_dict(self) -> dict[str, Any]:
    return {
        "run_id": self.run_id,
        "run_dir": str(self.run_dir),
        "mode": self.mode,
        "status": self.status,
        "planned_images": self.planned_images,
        "succeeded": self.succeeded,
        "rejected": self.rejected,
        "failed": self.failed,
        "skipped": self.skipped,
        "elapsed_seconds": round(self.elapsed_seconds, 2),
        "report_json_path": str(self.report_json_path) if self.report_json_path else None,
        "report_md_path": str(self.report_md_path) if self.report_md_path else None,
        "review_workspace_dir": (
            str(self.review_workspace_dir) if self.review_workspace_dir else None
        ),
    }


class AcquisitionProgress:
  """Thread-safe live progress, throughput, and log tracker for CLI & Hub."""

  def __init__(
      self,
      *,
      run_id: str,
      run_dir: Path,
      mode: str,
      total: int,
      provider_totals: dict[str, int],
      max_logs: int = 400,
  ) -> None:
    self.run_id = run_id
    self.run_dir = run_dir
    self.mode = mode
    self.total = int(total)
    self.cancel_event = threading.Event()
    self._lock = threading.Lock()
    self._start_mono = time.monotonic()
    self.started_utc = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    self.finished_utc: str | None = None
    self.status = "running"
    self.completed = 0
    self.succeeded = 0
    self.rejected = 0
    self.failed = 0
    self.skipped = 0
    self.active_workers = 0
    self.bytes_written = 0
    self.error_message: str | None = None
    self.report_summary: dict[str, Any] | None = None
    self.per_provider: dict[str, dict[str, int]] = {
        p: {"total": int(cnt), "done": 0, "ok": 0, "rejected": 0, "failed": 0, "skipped": 0}
        for p, cnt in provider_totals.items()
    }
    self._logs: deque[dict[str, Any]] = deque(maxlen=max_logs)
    self._recent_samples: deque[dict[str, Any]] = deque(maxlen=80)

    self._audit_csv = run_dir / "metadata" / "audit_log.csv"
    self._audit_csv.parent.mkdir(parents=True, exist_ok=True)
    if not self._audit_csv.is_file():
      with self._audit_csv.open("w", newline="", encoding="utf-8") as fh:
        csv.DictWriter(fh, fieldnames=AUDIT_COLUMNS).writeheader()

    self._log_file = run_dir / "logs" / "acquisition.log"
    self._log_file.parent.mkdir(parents=True, exist_ok=True)

  def log(
      self,
      message: str,
      *,
      level: str = "INFO",
      sample_id: str = "",
      provider: str = "",
      protocol: str = "",
      stage: str = "engine",
      status: str = "",
  ) -> None:
    ts = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    entry = {
        "timestamp_utc": ts,
        "level": level.upper(),
        "sample_id": sample_id,
        "provider": provider,
        "protocol": protocol,
        "stage": stage,
        "status": status,
        "message": message,
    }
    with self._lock:
      self._logs.append(entry)
      with self._audit_csv.open("a", newline="", encoding="utf-8") as fh:
        csv.DictWriter(fh, fieldnames=AUDIT_COLUMNS).writerow(entry)
      with self._log_file.open("a", encoding="utf-8") as fh:
        fh.write(f"{ts} [{entry['level']}] {provider or stage} {sample_id}: {message}\n")

  def worker_enter(self) -> None:
    with self._lock:
      self.active_workers += 1

  def worker_exit(self) -> None:
    with self._lock:
      self.active_workers = max(0, self.active_workers - 1)

  def record_result(
      self,
      *,
      provider: str,
      outcome: str,  # "ok" | "rejected" | "failed" | "skipped"
      sample_meta: dict[str, Any],
      bytes_written: int = 0,
  ) -> None:
    with self._lock:
      self.completed += 1
      self.bytes_written += max(0, int(bytes_written))
      if outcome == "ok":
        self.succeeded += 1
      elif outcome == "rejected":
        self.rejected += 1
      elif outcome == "skipped":
        self.skipped += 1
        self.succeeded += 1
      else:
        self.failed += 1

      bucket = self.per_provider.setdefault(
          provider, {"total": 0, "done": 0, "ok": 0, "rejected": 0, "failed": 0, "skipped": 0}
      )
      bucket["done"] += 1
      bucket[outcome] = bucket.get(outcome, 0) + 1
      if outcome == "skipped":
        bucket["ok"] += 1

      self._recent_samples.appendleft(sample_meta)

  def mark_finished(self, status: str, *, report: dict[str, Any] | None = None, error: str | None = None) -> None:
    with self._lock:
      self.status = status
      self.finished_utc = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
      self.report_summary = report
      self.error_message = error

  def snapshot(self) -> dict[str, Any]:
    with self._lock:
      elapsed = max(0.001, time.monotonic() - self._start_mono)
      rate_per_s = self.completed / elapsed if self.completed > 0 else 0.0
      remaining = max(0, self.total - self.completed)
      eta_s = (remaining / rate_per_s) if (rate_per_s > 0 and self.status == "running") else 0.0
      pct = round((100.0 * self.completed / self.total), 1) if self.total > 0 else 100.0
      return {
          "run_id": self.run_id,
          "run_dir": str(self.run_dir),
          "mode": self.mode,
          "status": self.status,
          "started_utc": self.started_utc,
          "finished_utc": self.finished_utc,
          "total": self.total,
          "completed": self.completed,
          "succeeded": self.succeeded,
          "rejected": self.rejected,
          "failed": self.failed,
          "skipped": self.skipped,
          "active_workers": self.active_workers,
          "percent": pct,
          "elapsed_s": round(elapsed, 1),
          "eta_s": round(eta_s, 1),
          "items_per_min": round(rate_per_s * 60.0, 2),
          "downloaded_mb": round(self.bytes_written / (1024.0 * 1024.0), 2),
          "per_provider": {k: dict(v) for k, v in self.per_provider.items()},
          "logs": list(self._logs)[-120:],
          "recent_samples": list(self._recent_samples),
          "report_summary": self.report_summary,
          "error": self.error_message,
      }


def _stable_hash(seed: int, key: str) -> str:
  return hashlib.sha256(f"{seed}|{key}".encode("utf-8")).hexdigest()


def inspect_inventory_manifest(
    path: str | Path,
    *,
    layer: str | None = None,
) -> dict[str, Any]:
  """Inspects an inventory manifest (parquet/csv/gpkg/shp) for the Acquisition Hub."""
  resolved = Path(path).expanduser().resolve()
  if not resolved.is_file():
    raise FileNotFoundError(f"Inventory file not found: {resolved}")

  ext = resolved.suffix.lower()
  if ext == ".parquet":
    df = pd.read_parquet(resolved)
    crs = str(df["crs"].dropna().iloc[0]) if ("crs" in df.columns and df["crs"].notna().any()) else "EPSG:10857"
  elif ext == ".csv":
    df = pd.read_csv(resolved)
    crs = str(df["crs"].dropna().iloc[0]) if ("crs" in df.columns and df["crs"].notna().any()) else "EPSG:10857"
  else:
    gdf = read_generic_vector(resolved, layer=layer)
    crs = str(gdf.crs) if gdf.crs else "EPSG:10857"
    df = pd.DataFrame(gdf.drop(columns=[gdf.geometry.name]))

  def _counts(col: str) -> dict[str, int]:
    if col not in df.columns:
      return {}
    return {str(k): int(v) for k, v in df[col].fillna("unassigned").astype(str).value_counts().items()}

  aoi_col = "aoi_id" if "aoi_id" in df.columns else None
  class_col = "class_label" if "class_label" in df.columns else ("class_candidate" if "class_candidate" in df.columns else None)
  return {
      "path": str(resolved),
      "name": resolved.name,
      "format": ext.lstrip(".").upper(),
      "crs": crs,
      "row_count": int(len(df)),
      "unique_aois": int(df[aoi_col].nunique()) if aoi_col else int(len(df)),
      "columns": list(df.columns),
      "splits": _counts("split"),
      "classes": _counts(class_col) if class_col else {},
      "sensors": _counts("sensor_id"),
  }


def _load_base_inventory_rows(
    cfg: UnifiedAcquisitionConfig,
) -> tuple[pd.DataFrame, dict[str, tuple[float, float, float, float]], str]:
  """Loads AOI rows and metric/projected bounds from parquet, csv, gpkg, or shp."""
  path = cfg.inventory.manifest_path
  assert path is not None
  resolved = path.expanduser().resolve()
  if not resolved.is_file():
    raise FileNotFoundError(f"Inventory manifest not found: {resolved}")

  ext = resolved.suffix.lower()
  aoi_bounds: dict[str, tuple[float, float, float, float]] = {}

  if ext in (".parquet", ".csv"):
    df = pd.read_parquet(resolved) if ext == ".parquet" else pd.read_csv(resolved)
    src_crs = (
        str(df["crs"].dropna().iloc[0])
        if ("crs" in df.columns and df["crs"].notna().any())
        else "EPSG:10857"
    )
    target_crs = cfg.inventory.target_crs or src_crs
    if not {"minx", "miny", "maxx", "maxy"}.issubset(df.columns):
      raise ValueError(
          f"Tabular manifest {resolved.name} must contain minx, miny, maxx, maxy columns."
      )
    if "aoi_id" not in df.columns:
      df["aoi_id"] = [f"AOI_{i:06d}" for i in range(len(df))]

    reproj = str(CRS.from_user_input(src_crs)) != str(CRS.from_user_input(target_crs))
    for _, row in df.iterrows():
      aid = str(row["aoi_id"])
      b = (float(row["minx"]), float(row["miny"]), float(row["maxx"]), float(row["maxy"]))
      if reproj:
        b = tuple(transform_bounds(CRS.from_user_input(src_crs), CRS.from_user_input(target_crs), *b))
      aoi_bounds[aid] = b
    return df.copy(), aoi_bounds, target_crs

  gdf = read_generic_vector(resolved, layer=cfg.inventory.layer)
  if gdf.empty:
    raise ValueError(f"Inventory vector file is empty: {resolved}")
  if gdf.crs is None:
    gdf = gdf.set_crs(cfg.inventory.target_crs or "EPSG:10857")
  target_crs = cfg.inventory.target_crs or str(gdf.crs)
  if str(gdf.crs) != target_crs:
    gdf = gdf.to_crs(target_crs)

  if "aoi_id" not in gdf.columns:
    gdf["aoi_id"] = [f"AOI_{i:06d}" for i in range(len(gdf))]
  for aid, geom in zip(gdf["aoi_id"].astype(str), gdf.geometry):
    if geom is not None and not geom.is_empty:
      aoi_bounds[aid] = tuple(float(v) for v in geom.bounds)

  df = pd.DataFrame(gdf.drop(columns=[gdf.geometry.name]))
  return df, aoi_bounds, target_crs


def _select_pilot_subset(
    planned_df: pd.DataFrame,
    cfg: UnifiedAcquisitionConfig,
) -> pd.DataFrame:
  """Selects a deterministic stratified pilot subset of AOIs before full runs."""
  max_aois = int(cfg.pilot.max_aois)
  unique_aois = planned_df["aoi_id"].astype(str).unique().tolist()
  if len(unique_aois) <= max_aois:
    return planned_df.copy()

  seed = int(cfg.pilot.seed)
  strat_cols = [c for c in cfg.pilot.stratify_by if c in planned_df.columns]

  aoi_meta = planned_df.drop_duplicates(subset=["aoi_id"]).copy()
  if "pair_id" in planned_df.columns:
    paired_set = set(
        planned_df.loc[planned_df["pair_id"].notna() & (planned_df["pair_id"].astype(str) != ""), "aoi_id"]
        .astype(str)
    )
  else:
    paired_set = set()

  buckets: dict[tuple[str, ...], list[str]] = defaultdict(list)
  for _, row in aoi_meta.iterrows():
    aid = str(row["aoi_id"])
    key = tuple(str(row[c]) for c in strat_cols) if strat_cols else ("all",)
    buckets[key].append(aid)

  # Sort each bucket preferring paired AOIs first when configured, then stable hash.
  for key in buckets:
    buckets[key].sort(
        key=lambda a: (0 if (cfg.pilot.prefer_paired and a in paired_set) else 1, _stable_hash(seed, a))
    )

  # Round-robin across strata until `max_aois` reached.
  chosen: list[str] = []
  chosen_set: set[str] = set()
  bucket_keys = sorted(buckets.keys())
  while len(chosen) < max_aois:
    progressed = False
    for key in bucket_keys:
      if len(chosen) >= max_aois:
        break
      while buckets[key]:
        cand = buckets[key].pop(0)
        if cand not in chosen_set:
          chosen.append(cand)
          chosen_set.add(cand)
          progressed = True
          break
    if not progressed:
      break

  return planned_df[planned_df["aoi_id"].astype(str).isin(chosen_set)].reset_index(drop=True)


def plan_unified_acquisition(
    cfg: UnifiedAcquisitionConfig,
    *,
    pilot_override: bool | None = None,
    limit: int | None = None,
) -> tuple[pd.DataFrame, dict[str, tuple[float, float, float, float]], str]:
  """Builds the acquisition plan DataFrame across all enabled STAC & XYZ providers."""
  cfg.validate()
  base_df, aoi_bounds, target_crs = _load_base_inventory_rows(cfg)

  # Normalize standard metadata columns.
  if "split" not in base_df.columns:
    base_df["split"] = "all"
  if "class_label" not in base_df.columns:
    base_df["class_label"] = base_df["class_candidate"] if "class_candidate" in base_df.columns else "positive"
  if "group_id" not in base_df.columns:
    base_df["group_id"] = base_df["block_id"] if "block_id" in base_df.columns else base_df["aoi_id"]
  if "source_type" not in base_df.columns:
    base_df["source_type"] = "inventory"

  if cfg.inventory.splits_filter:
    allowed = {s.lower() for s in cfg.inventory.splits_filter}
    base_df = base_df[base_df["split"].astype(str).str.lower().isin(allowed)]
  if cfg.inventory.classes_filter:
    allowed = {c.lower() for c in cfg.inventory.classes_filter}
    base_df = base_df[base_df["class_label"].astype(str).str.lower().isin(allowed)]
  if cfg.inventory.sensors_filter and "sensor_id" in base_df.columns:
    allowed = {s.lower() for s in cfg.inventory.sensors_filter}
    base_df = base_df[base_df["sensor_id"].astype(str).str.lower().isin(allowed)]

  enabled_providers = [p for p in cfg.providers if p.enabled]
  has_assigned_sensors = (
      "sensor_id" in base_df.columns
      and base_df["sensor_id"].notna().any()
      and set(base_df["sensor_id"].dropna().astype(str).str.lower()) - {"unassigned", ""} != set()
  )

  rows: list[dict[str, Any]] = []
  seen_keys: set[tuple[str, str]] = set()

  for prov in enabled_providers:
    if has_assigned_sensors and cfg.inventory.respect_manifest_sensor:
      matched = base_df[
          base_df["sensor_id"].astype(str).str.lower().isin({prov.sensor_id.lower(), prov.name.lower()})
      ]
      subset = matched if not matched.empty else pd.DataFrame(columns=base_df.columns)
    else:
      subset = base_df.drop_duplicates(subset=["aoi_id"])

    for _, row in subset.iterrows():
      aid = str(row["aoi_id"])
      if aid not in aoi_bounds or (prov.name, aid) in seen_keys:
        continue
      seen_keys.add((prov.name, aid))
      rec = row.to_dict()
      rec["aoi_id"] = aid
      rec["provider_name"] = prov.name
      rec["protocol"] = prov.protocol
      rec["sensor_id"] = prov.sensor_id
      rec["sample_id"] = f"{prov.name.upper()}_{aid}"
      rec["attempt_id"] = f"{rec['sample_id']}_A0001"
      rec["class_candidate"] = str(rec.get("class_label") or "positive")
      rows.append(rec)

  if not rows:
    raise ValueError(
        "Planned acquisition has 0 rows. Check inventory filters, respect_manifest_sensor, "
        "and enabled provider sensor_id matching."
    )

  planned = pd.DataFrame(rows)
  use_pilot = cfg.pilot.enabled if pilot_override is None else bool(pilot_override)
  if use_pilot:
    planned = _select_pilot_subset(planned, cfg)

  if cfg.execution.order == "by_sensor":
    planned = planned.sort_values(["provider_name", "split", "aoi_id"]).reset_index(drop=True)
  elif cfg.execution.order == "by_split":
    planned = planned.sort_values(["split", "provider_name", "aoi_id"]).reset_index(drop=True)
  else:
    planned = planned.reset_index(drop=True)

  if limit is not None and limit > 0:
    planned = planned.head(int(limit)).reset_index(drop=True)

  return planned, aoi_bounds, target_crs


def _resolve_target_grid(
    aoi_id: str,
    prov: ProviderTargetConfig,
    bounds: tuple[float, float, float, float],
    crs: str,
) -> TargetGridSpec:
  """Computes exact target raster grid from either meters (GSD) or pixels (W x H)."""
  minx, miny, maxx, maxy = bounds
  span_x = max(maxx - minx, 1e-6)
  span_y = max(maxy - miny, 1e-6)

  if prov.resolution_mode == "pixels":
    width = int(prov.width_px)
    height = int(prov.height_px)
    gsd_m = span_x / float(width)
  else:
    gsd_m = float(prov.gsd_m)
    width = max(16, int(round(span_x / gsd_m)))
    height = max(16, int(round(span_y / gsd_m)))

  return TargetGridSpec(
      aoi_id=aoi_id,
      sensor_id=prov.sensor_id,
      crs=crs,
      gsd_m=gsd_m,
      width=width,
      height=height,
      bounds=bounds,
      transform=from_bounds(minx, miny, maxx, maxy, width, height),
  )


def _stretch_u8_preview(
    arr_chw: np.ndarray,
    indices: tuple[int, int, int],
    size_px: int,
) -> Image.Image:
  """Creates a 2%-98% percentile stretched RGB preview PNG (never alters scientific array)."""
  c = arr_chw.shape[0]
  safe_idx = tuple(min(i, c - 1) for i in indices)
  if arr_chw.dtype == np.uint8:
    rgb = np.stack([arr_chw[i] for i in safe_idx], axis=-1)
    return Image.fromarray(rgb, mode="RGB").resize((size_px, size_px), Image.Resampling.BILINEAR)

  out = np.zeros((arr_chw.shape[1], arr_chw.shape[2], 3), dtype=np.uint8)
  for ch_out, ch_in in enumerate(safe_idx):
    band = arr_chw[ch_in].astype(np.float32, copy=False)
    finite = band[np.isfinite(band)]
    if finite.size == 0:
      continue
    lo, hi = np.percentile(finite, [2, 98])
    if hi - lo <= 1e-8:
      hi = lo + 1.0
    scaled = np.clip((band - lo) / (hi - lo), 0.0, 1.0) * 255.0
    out[:, :, ch_out] = np.nan_to_num(scaled, nan=0.0).astype(np.uint8)
  return Image.fromarray(out, mode="RGB").resize((size_px, size_px), Image.Resampling.BILINEAR)


def _save_sample_previews(
    run_dir: Path,
    *,
    provider_name: str,
    sample_id: str,
    arr_chw: np.ndarray,
    band_names: list[str],
    nodata_hw: np.ndarray,
    validity_hw: np.ndarray,
    size_px: int,
) -> dict[str, str]:
  """Generates RGB, optional False-Color NIR-R-G, and N/V mask overlay PNGs."""
  prev_dir = run_dir / "previews" / provider_name / sample_id
  prev_dir.mkdir(parents=True, exist_ok=True)
  upper = [b.upper() for b in band_names]

  r_i = upper.index("R") if "R" in upper else 0
  g_i = upper.index("G") if "G" in upper else min(1, len(upper) - 1)
  b_i = upper.index("B") if "B" in upper else min(2, len(upper) - 1)

  rgb_img = _stretch_u8_preview(arr_chw, (r_i, g_i, b_i), size_px)
  rgb_path = prev_dir / "rgb.png"
  rgb_img.save(rgb_path, format="PNG")
  out_paths: dict[str, str] = {"rgb_preview": str(rgb_path.relative_to(run_dir))}

  if "NIR" in upper:
    nir_i = upper.index("NIR")
    fc_img = _stretch_u8_preview(arr_chw, (nir_i, r_i, g_i), size_px)
    fc_path = prev_dir / "nir_rg.png"
    fc_img.save(fc_path, format="PNG")
    out_paths["nir_rg_preview"] = str(fc_path.relative_to(run_dir))

  base = np.asarray(rgb_img, dtype=np.uint8).copy()
  n_small = np.asarray(
      Image.fromarray((nodata_hw > 0).astype(np.uint8) * 255).resize((size_px, size_px), Image.Resampling.NEAREST)
  ) > 0
  v_small = np.asarray(
      Image.fromarray((validity_hw > 0).astype(np.uint8) * 255).resize((size_px, size_px), Image.Resampling.NEAREST)
  ) > 0
  other_inv = (~v_small) & (~n_small)
  base[other_inv] = (0.5 * base[other_inv] + 0.5 * np.array([255, 215, 0])).astype(np.uint8)
  base[n_small] = np.array([255, 40, 40], dtype=np.uint8)
  ov_path = prev_dir / "overlay.png"
  Image.fromarray(base, mode="RGB").save(ov_path, format="PNG")
  out_paths["overlay_preview"] = str(ov_path.relative_to(run_dir))
  return out_paths


def _search_stac_candidates(
    prov: ProviderTargetConfig,
    bounds: tuple[float, float, float, float],
    crs: str,
    *,
    preset_item_id: str | None = None,
    max_items: int = 8,
) -> list[dict[str, Any]]:
  """Searches STAC catalog for items covering `bounds` within the configured date window."""
  west, south, east, north = transform_bounds(
      CRS.from_user_input(crs), CRS.from_epsg(4326), *bounds, densify_pts=15
  )
  client = Client.open(str(prov.stac_url))

  if preset_item_id:
    search = client.search(collections=[str(prov.collection)], ids=[str(preset_item_id)])
    found = [it.to_dict() for it in search.items()]
    if found:
      return found

  dt_range = f"{prov.start_date}/{prov.end_date}"
  kwargs: dict[str, Any] = {
      "collections": [str(prov.collection)],
      "bbox": [west, south, east, north],
      "datetime": dt_range,
      "max_items": max_items * 3,
  }
  search = client.search(**kwargs)
  items = [it.to_dict() for it in search.items()]

  def _sort_key(item: dict[str, Any]) -> tuple[int, float, str]:
    audit = inspect_cloud_metadata(item.get("properties") or {})
    cc = audit.scene_cloud_cover_pct
    over_limit = (
        1
        if (prov.max_cloud_cover_pct is not None and cc is not None and cc > prov.max_cloud_cover_pct)
        else 0
    )
    cc_sort = cc if cc is not None else 50.0
    dt = str((item.get("properties") or {}).get("datetime") or "")
    return (over_limit, cc_sort, dt)

  items.sort(key=_sort_key)
  if prov.max_cloud_cover_pct is not None:
    filtered = [
        it
        for it in items
        if (inspect_cloud_metadata(it.get("properties") or {}).scene_cloud_cover_pct or 0.0)
        <= prov.max_cloud_cover_pct
    ]
    if filtered:
      items = filtered
  return items[:max_items]


def _normalize_band_array(
    arr_f64: np.ndarray,
    valid_hw: np.ndarray,
    *,
    prov: ProviderTargetConfig,
    stac_scale: float | None,
    stac_offset: float | None,
    tiff_scale: float | None,
    tiff_offset: float | None,
) -> tuple[np.ndarray, str]:
  """Decodes/normalizes a single warped float64 band according to `prov.normalization`."""
  mode = prov.normalization

  if mode == "s2_reflectance":
    try:
      enc = resolve_sentinel_encoding(
          stac_scale=stac_scale if stac_scale is not None else prov.scale,
          stac_offset=stac_offset if stac_offset is not None else prov.offset,
          tiff_scale=tiff_scale,
          tiff_offset=tiff_offset,
          fail_on_unknown=False,
      )
      refl_arr, _, _ = decode_sentinel_band_float64(arr_f64, valid_hw, enc)
      return refl_arr, "s2_reflectance"
    except Exception:  # pylint: disable=broad-except
      scale = prov.scale if prov.scale is not None else 0.0001
      offset = prov.offset if prov.offset is not None else -0.1
      out = np.where(valid_hw, arr_f64 * scale + offset, np.nan)
      return out, "s2_reflectance_fallback"

  if mode == "fixed_10bit":
    denom = float(prov.expected_dn_max or 1023.0)
    return np.where(valid_hw, arr_f64 / denom, np.nan), f"fixed_div_{int(denom)}"

  if mode == "scale_offset":
    scale = stac_scale if stac_scale is not None else (tiff_scale if tiff_scale is not None else (prov.scale or 1.0))
    offset = stac_offset if stac_offset is not None else (tiff_offset if tiff_offset is not None else (prov.offset or 0.0))
    return np.where(valid_hw, arr_f64 * scale + offset, np.nan), f"scale_{scale}_offset_{offset}"

  if mode == "uint8_unit":
    return np.where(valid_hw, arr_f64 / 255.0, np.nan), "uint8_unit"

  if mode == "raw":
    return np.where(valid_hw, arr_f64, np.nan), "raw"

  # mode == "auto"
  scale = stac_scale if stac_scale is not None else (tiff_scale if tiff_scale is not None else prov.scale)
  offset = stac_offset if stac_offset is not None else (tiff_offset if tiff_offset is not None else prov.offset)
  if scale is not None:
    off = offset or 0.0
    return np.where(valid_hw, arr_f64 * scale + off, np.nan), f"auto_scale_{scale}"
  if prov.expected_dn_max:
    return np.where(valid_hw, arr_f64 / prov.expected_dn_max, np.nan), f"auto_div_{prov.expected_dn_max}"
  return np.where(valid_hw, arr_f64, np.nan), "auto_raw"


def _compute_band_row(
    arr_hw: np.ndarray,
    valid_hw: np.ndarray,
    *,
    sample_id: str,
    provider_name: str,
    sensor_id: str,
    band_name: str,
    clip_unit: bool,
) -> dict[str, Any]:
  """Computes pre/post-clip radiometric summary statistics for one band."""
  vals = arr_hw[valid_hw & np.isfinite(arr_hw)]
  if vals.size == 0:
    return {
        "sample_id": sample_id,
        "provider_name": provider_name,
        "sensor_id": sensor_id,
        "band_name": band_name,
        "preclip_min": None,
        "preclip_p50": None,
        "preclip_max": None,
        "postclip_mean": None,
        "postclip_std": None,
        "clipped_above_one_fraction": None,
    }
  post = np.clip(vals, 0.0, 1.0) if clip_unit else vals
  above_frac = float(np.count_nonzero(vals > 1.0)) / float(vals.size) if clip_unit else 0.0
  return {
      "sample_id": sample_id,
      "provider_name": provider_name,
      "sensor_id": sensor_id,
      "band_name": band_name,
      "preclip_min": round(float(np.min(vals)), 6),
      "preclip_p50": round(float(np.median(vals)), 6),
      "preclip_max": round(float(np.max(vals)), 6),
      "postclip_mean": round(float(np.mean(post)), 6),
      "postclip_std": round(float(np.std(post)), 6),
      "clipped_above_one_fraction": round(above_frac, 6),
  }


def _write_raster_atomic(
    path: Path,
    arr_chw: np.ndarray,
    grid: TargetGridSpec,
    band_names: tuple[str, ...],
    *,
    dtype: str,
    nodata: float | int | None = None,
    compression: str = "DEFLATE",
    tiled: bool = True,
    block_size: int = 256,
    predictor: int | None = None,
    tags: dict[str, str] | None = None,
) -> str:
  """Atomically writes a GeoTIFF with configurable compression, tiling, and tags."""
  path.parent.mkdir(parents=True, exist_ok=True)
  profile: dict[str, Any] = {
      "driver": "GTiff",
      "height": grid.height,
      "width": grid.width,
      "count": int(arr_chw.shape[0]),
      "dtype": dtype,
      "crs": CRS.from_user_input(grid.crs),
      "transform": grid.transform,
      "nodata": nodata,
  }
  if compression and compression.upper() != "NONE":
    profile["compress"] = compression.upper()
    profile["predictor"] = predictor if predictor is not None else (3 if dtype == "float32" else 2)
  if tiled and grid.width >= 16 and grid.height >= 16:
    bs = min(int(block_size), grid.width, grid.height)
    bs = max(16, (bs // 16) * 16)
    profile["tiled"] = True
    profile["blockxsize"] = bs
    profile["blockysize"] = bs

  tmp = path.with_suffix(f".{threading.get_ident()}.tmp.tif")
  with rasterio.open(tmp, "w", **profile) as dst:
    dst.write(arr_chw)
    for idx, bname in enumerate(band_names, start=1):
      dst.set_band_description(idx, bname)
    if tags:
      dst.update_tags(**tags)
  tmp.replace(path)
  return sha256_file(path)


def _convert_output_dtype(arr_f64: np.ndarray, nodata_hw: np.ndarray, dtype: str, clip_unit: bool) -> tuple[np.ndarray, float | int | None]:
  """Converts processed CHW float64 array to configured export dtype."""
  work = arr_f64.copy()
  if clip_unit:
    work = np.clip(work, 0.0, 1.0)
  if dtype == "uint8":
    if clip_unit:
      work = np.round(np.nan_to_num(work, nan=0.0) * 255.0)
    else:
      work = np.nan_to_num(work, nan=0.0)
    return np.clip(work, 0, 255).astype(np.uint8), None
  if dtype == "uint16":
    if clip_unit:
      work = np.round(np.nan_to_num(work, nan=0.0) * 65535.0)
    else:
      work = np.nan_to_num(work, nan=0.0)
    return np.clip(work, 0, 65535).astype(np.uint16), 0
  out = work.astype(np.float32)
  if np.any(nodata_hw):
    out[:, nodata_hw] = np.nan
  return out, np.nan


def _acquire_stac_sample(
    *,
    row: dict[str, Any],
    prov: ProviderTargetConfig,
    grid: TargetGridSpec,
    cfg: UnifiedAcquisitionConfig,
    run_dir: Path,
    progress: AcquisitionProgress,
) -> tuple[dict[str, Any], list[dict[str, Any]], int]:
  """Acquires, warps, normalizes, exports, and audits a single STAC AOI."""
  t0 = time.monotonic()
  sample_id = str(row["sample_id"])
  attempt_id = str(row["attempt_id"])
  aoi_id = str(row["aoi_id"])

  preset_item = str(row.get("stac_item_id") or "").strip() or None
  candidates = _search_stac_candidates(prov, grid.bounds, grid.crs, preset_item_id=preset_item)
  if not candidates:
    raise RuntimeError(
        f"NO_STAC_ITEMS: no scenes found in {prov.collection} ({prov.start_date}..{prov.end_date})."
    )

  chosen_item = candidates[0]
  if prov.cog_mirror_base_url:
    chosen_item, _ = apply_cbers_cog_mirror_to_item(
        chosen_item,
        mirror_base_url=prov.cog_mirror_base_url,
        require_mirror=False,
    )

  item_id = str(chosen_item.get("id") or "unknown")
  _, stac_json_path, _ = archive_stac_item_dict(
      provider=prov.name,
      stac_url=str(prov.stac_url or ""),
      collection=str(prov.collection or ""),
      item_dict=chosen_item,
      stac_root=run_dir / "raw" / "stac_items",
  )
  cloud_audit = inspect_cloud_metadata(chosen_item.get("properties") or {})
  acq_dt = str((chosen_item.get("properties") or {}).get("datetime") or "")

  raw_dir = run_dir / "raw" / prov.sensor_id / sample_id / attempt_id
  assets_dict = chosen_item.get("assets") or {}
  resamp = _RESAMPLING_ENUM.get(prov.resampling, Resampling.cubic)

  warped_bands: list[np.ndarray] = []
  valid_masks: list[np.ndarray] = []
  raw_records_meta: list[dict[str, Any]] = []
  norm_method = prov.normalization

  for logical_band in prov.bands:
    asset_key = prov.band_assets.get(logical_band, logical_band)
    if asset_key not in assets_dict:
      raise RuntimeError(
          f"MISSING_ASSET: asset {asset_key!r} (for band {logical_band!r}) absent in item {item_id}."
      )
    asset_meta = assets_dict[asset_key]
    raw_rec = acquire_raw_window(
        href=str(asset_meta["href"]),
        asset_key=asset_key,
        band_code=logical_band,
        stac_asset_meta=asset_meta,
        aoi_bounds_metric=grid.bounds,
        aoi_crs=grid.crs,
        output_path=raw_dir / f"{logical_band}.tif",
        run_root=run_dir,
        halo_px=4,
        max_attempts=cfg.execution.max_retries,
        retry_wait_s=cfg.execution.retry_wait_s,
    )
    raw_path = run_dir / raw_rec.local_path

    with rasterio.open(raw_path) as src:
      src_arr = src.read(1).astype(np.float64)
      gdal_mask = src.read_masks(1)
      src_valid = compute_source_valid_mask(
          src_arr,
          gdal_mask,
          src.nodata,
          zero_is_nodata=(prov.sensor_id in ("cbers", "sentinel")),
      )
      aligned = align_continuous_band(
          src_arr,
          src_valid,
          src.transform,
          src.crs,
          grid,
          conservative_support=(resamp == Resampling.cubic),
      )

    warped_bands.append(aligned.data)
    valid_masks.append(aligned.valid_mask)
    raw_records_meta.append({
        "band": logical_band,
        "stac_scale": raw_rec.stac_scale,
        "stac_offset": raw_rec.stac_offset,
        "tiff_scale": raw_rec.source_scale,
        "tiff_offset": raw_rec.source_offset,
    })

  # Optional Gram-Schmidt Mode 1 pansharpening when PAN band is configured & present.
  gs_diag: dict[str, Any] = {}
  if prov.pansharpen and prov.pan_asset_key and prov.pan_asset_key in assets_dict and len(warped_bands) >= 3:
    pan_meta = assets_dict[prov.pan_asset_key]
    pan_rec = acquire_raw_window(
        href=str(pan_meta["href"]),
        asset_key=prov.pan_asset_key,
        band_code="PAN",
        stac_asset_meta=pan_meta,
        aoi_bounds_metric=grid.bounds,
        aoi_crs=grid.crs,
        output_path=raw_dir / "PAN.tif",
        run_root=run_dir,
        halo_px=4,
        max_attempts=cfg.execution.max_retries,
        retry_wait_s=cfg.execution.retry_wait_s,
    )
    pan_path = run_dir / pan_rec.local_path
    with rasterio.open(pan_path) as src:
      pan_arr = src.read(1).astype(np.float64)
      pan_valid = compute_source_valid_mask(
          pan_arr,
          src.read_masks(1),
          src.nodata,
          zero_is_nodata=(prov.sensor_id == "cbers"),
      )
      pan_aligned = align_continuous_band(
          pan_arr,
          pan_valid,
          src.transform,
          src.crs,
          grid,
          conservative_support=(resamp == Resampling.cubic),
      )
    common_valid = pan_aligned.valid_mask.copy()
    for vm in valid_masks:
      common_valid &= vm
    ms_stack = np.stack(warped_bands, axis=0)
    fused_chw, gs_metrics = fuse_cbers_and_audit(
        ms_stack,
        pan_aligned.data,
        common_valid,
        weights=tuple(1.0 / len(warped_bands) for _ in warped_bands),
    )
    warped_bands = [fused_chw[i] for i in range(fused_chw.shape[0])]
    valid_masks = [common_valid] * len(warped_bands)
    gs_diag = {
        "sam_mean_deg": gs_metrics.get("sam_mean_deg"),
        "ergas": gs_metrics.get("ergas"),
        "gs_inverse_max_abs_error": gs_metrics.get("gs_inverse_max_abs_error"),
    }

  # Combine common validity across all bands.
  common_valid = np.ones((grid.height, grid.width), dtype=bool)
  for vm in valid_masks:
    common_valid &= vm
  nodata_hw = ~common_valid
  nodata_fraction = float(np.count_nonzero(nodata_hw)) / float(grid.height * grid.width)

  # Radiometric decoding per band.
  decoded_bands: list[np.ndarray] = []
  for b_arr, meta in zip(warped_bands, raw_records_meta):
    dec, norm_method = _normalize_band_array(
        b_arr,
        common_valid,
        prov=prov,
        stac_scale=meta["stac_scale"],
        stac_offset=meta["stac_offset"],
        tiff_scale=meta["tiff_scale"],
        tiff_offset=meta["tiff_offset"],
    )
    decoded_bands.append(dec)
  stack_f64 = np.stack(decoded_bands, axis=0)

  # Optional SCL cloud/shadow mask (Sentinel-2).
  scl_hw: np.ndarray | None = None
  if prov.scl_asset_key and prov.scl_asset_key in assets_dict:
    scl_meta = assets_dict[prov.scl_asset_key]
    scl_rec = acquire_raw_window(
        href=str(scl_meta["href"]),
        asset_key=prov.scl_asset_key,
        band_code="SCL",
        stac_asset_meta=scl_meta,
        aoi_bounds_metric=grid.bounds,
        aoi_crs=grid.crs,
        output_path=raw_dir / "SCL.tif",
        run_root=run_dir,
        halo_px=4,
        max_attempts=cfg.execution.max_retries,
        retry_wait_s=cfg.execution.retry_wait_s,
    )
    scl_path = run_dir / scl_rec.local_path
    with rasterio.open(scl_path) as src:
      scl_raw = src.read(1).astype(np.uint8)
      scl_valid = compute_source_valid_mask(scl_raw, src.read_masks(1), src.nodata)
      scl_aligned = align_categorical_band(
          scl_raw,
          scl_valid,
          src.transform,
          src.crs,
          grid,
      )
      scl_hw = scl_aligned.data

  # NoData gate & optional deterministic IDW gap fill.
  accepted = nodata_fraction <= float(prov.max_nodata_fraction)
  rejection_reason = None if accepted else "NODATA_EXCEEDS_LIMIT"
  inpaint_applied = False
  if accepted and np.any(nodata_hw) and prov.idw_fill_enabled:
    idw_res = idw_fill(
        stack_f64,
        nodata_hw,
        gsd_m=grid.gsd_m,
        max_distance_m=prov.idw_max_distance_m,
    )
    if idw_res.accepted:
      stack_f64 = idw_res.image_chw
      inpaint_applied = idw_res.inpaint_applied
    else:
      accepted = False
      rejection_reason = idw_res.rejection_reason or "NODATA_UNFILLABLE"

  clip_unit = prov.normalization not in ("raw", "auto_raw")
  band_rows = [
      _compute_band_row(
          stack_f64[i],
          common_valid,
          sample_id=sample_id,
          provider_name=prov.name,
          sensor_id=prov.sensor_id,
          band_name=prov.bands[i],
          clip_unit=clip_unit,
      )
      for i in range(len(prov.bands))
  ]

  out_arr, out_nodata = _convert_output_dtype(
      stack_f64,
      nodata_hw if not inpaint_applied else np.zeros_like(nodata_hw),
      prov.output_dtype,
      clip_unit=clip_unit,
  )

  # Build quality masks (nodata, quality_flags, validity).
  q_res = build_quality_masks(
      nodata_hw,
      sensor_id=prov.sensor_id,
      scl_hw=scl_hw,
  )
  n_u8 = q_res.nodata_u8
  flags_u8 = q_res.quality_flags_u8
  v_u8 = q_res.validity_u8

  proc_dir = run_dir / "processed" / prov.sensor_id / sample_id / attempt_id
  qual_dir = run_dir / "quality" / prov.sensor_id / sample_id / attempt_id
  img_path = proc_dir / f"{attempt_id}.tif"
  n_path = qual_dir / "nodata_mask.tif"
  f_path = qual_dir / "quality_flags.tif"
  v_path = qual_dir / "validity_mask.tif"

  img_sha = _write_raster_atomic(
      img_path,
      out_arr,
      grid,
      tuple(prov.bands),
      dtype=prov.output_dtype,
      nodata=out_nodata,
      compression=cfg.output.compression,
      tiled=cfg.output.tiled,
      block_size=cfg.output.block_size,
      tags={
          "GEO_TOOLS_PROTOCOL": "stac",
          "GEO_TOOLS_PROVIDER": prov.name,
          "GEO_TOOLS_STAC_ITEM": item_id,
          "GEO_TOOLS_NORM": norm_method,
      },
  )
  _write_raster_atomic(n_path, n_u8[None, :, :], grid, ("NODATA_MASK",), dtype="uint8", predictor=2)
  _write_raster_atomic(f_path, flags_u8[None, :, :], grid, ("QUALITY_FLAGS",), dtype="uint8", predictor=2)
  _write_raster_atomic(v_path, v_u8[None, :, :], grid, ("VALIDITY_MASK",), dtype="uint8", predictor=2)

  # Delete raw band cutouts when keep_raw=False (retains compact STAC JSON provenance).
  if not cfg.output.keep_raw:
    shutil.rmtree(raw_dir, ignore_errors=True)

  previews: dict[str, str] = {}
  if cfg.output.generate_previews:
    previews = _save_sample_previews(
        run_dir,
        provider_name=prov.name,
        sample_id=sample_id,
        arr_chw=out_arr,
        band_names=prov.bands,
        nodata_hw=nodata_hw,
        validity_hw=v_u8 > 0,
        size_px=cfg.output.preview_size_px,
    )

  bytes_written = sum(p.stat().st_size for p in (img_path, n_path, f_path, v_path) if p.is_file())
  elapsed = round(time.monotonic() - t0, 3)

  sample_rec = {
      **{k: v for k, v in row.items() if k not in ("geometry",)},
      "sample_id": sample_id,
      "attempt_id": attempt_id,
      "aoi_id": aoi_id,
      "provider_name": prov.name,
      "protocol": "stac",
      "sensor_id": prov.sensor_id,
      "stac_item_id": item_id,
      "stac_json_path": str(stac_json_path.relative_to(run_dir)),
      "acquisition_datetime": acq_dt,
      "scene_cloud_cover_pct": cloud_audit.scene_cloud_cover_pct,
      "cloud_metadata_status": cloud_audit.cloud_metadata_status,
      "attempt_status": "REVIEW_PENDING" if accepted else "REJECTED",
      "reason_code": rejection_reason,
      "is_effective_attempt": True,
      "width_px": grid.width,
      "height_px": grid.height,
      "gsd_m": round(grid.gsd_m, 4),
      "bands": ",".join(prov.bands),
      "output_dtype": prov.output_dtype,
      "normalization": norm_method,
      "nodata_fraction": round(nodata_fraction, 6),
      "cloud_fraction": q_res.aoi_cloud_fraction,
      "shadow_fraction": q_res.aoi_shadow_fraction,
      "valid_fraction": q_res.valid_fraction if q_res.valid_fraction is not None else q_res.numeric_valid_fraction,
      "inpaint_applied": inpaint_applied,
      "raw_retained": cfg.output.keep_raw,
      "image_path": str(img_path.relative_to(run_dir)),
      "image_sha256": img_sha,
      "nodata_mask_path": str(n_path.relative_to(run_dir)),
      "quality_flags_path": str(f_path.relative_to(run_dir)),
      "validity_mask_path": str(v_path.relative_to(run_dir)),
      "bytes_written": bytes_written,
      "elapsed_s": elapsed,
      **gs_diag,
      **previews,
  }
  progress.log(
      f"STAC {item_id} ({grid.width}x{grid.height}, nodata={nodata_fraction:.3%}, {elapsed:.2f}s)",
      sample_id=sample_id,
      provider=prov.name,
      protocol="stac",
      stage="export",
      status=sample_rec["attempt_status"],
  )
  return sample_rec, band_rows, bytes_written


def _acquire_xyz_sample(
    *,
    row: dict[str, Any],
    prov: ProviderTargetConfig,
    grid: TargetGridSpec,
    cfg: UnifiedAcquisitionConfig,
    run_dir: Path,
    rate_limiter: ProviderRateLimiter,
    progress: AcquisitionProgress,
) -> tuple[dict[str, Any], list[dict[str, Any]], int]:
  """Acquires, stitches, warps, exports, and audits a single XYZ/Quadkey AOI."""
  t0 = time.monotonic()
  sample_id = str(row["sample_id"])
  attempt_id = str(row["attempt_id"])
  aoi_id = str(row["aoi_id"])

  wt_cfg = WebTileProviderConfig(
      provider_id=prov.xyz_provider or prov.sensor_id,
      style=prov.xyz_style,
      zoom=prov.zoom,
      url_template=prov.url_template,
      subdomains=tuple(prov.subdomains),
      display_name=prov.display_name,
      api_key=prov.api_key,
      requests_per_second=prov.requests_per_second,
  )
  cache_dir = cfg.tile_cache_dir if cfg.output.keep_tile_cache else None

  with requests.Session() as sess:
    mosaic = fetch_aoi_mosaic(
        provider_cfg=wt_cfg,
        aoi_bounds=grid.bounds,
        target_crs=grid.crs,
        width_px=grid.width,
        height_px=grid.height,
        resampling=prov.resampling,
        target_gsd_m=grid.gsd_m,
        tile_workers=cfg.execution.tile_workers,
        cache_dir=cache_dir,
        rate_limiter=rate_limiter,
        session=sess,
    )

  nodata_hw = mosaic.nodata_hw
  valid_hw = ~nodata_hw
  accepted = mosaic.nodata_fraction <= float(prov.max_nodata_fraction)
  rejection_reason = None if accepted else "TILE_NODATA_EXCEEDS_LIMIT"

  if prov.output_dtype == "float32":
    out_arr = (mosaic.rgb_chw_u8.astype(np.float32) / 255.0).clip(0.0, 1.0)
    if np.any(nodata_hw):
      out_arr[:, nodata_hw] = np.nan
    out_nodata: float | int | None = np.nan
    stats_src = out_arr.astype(np.float64)
  else:
    out_arr = mosaic.rgb_chw_u8.astype(np.uint8)
    out_nodata = None
    stats_src = out_arr.astype(np.float64) / 255.0

  band_names = ["R", "G", "B"]
  band_rows = [
      _compute_band_row(
          stats_src[i],
          valid_hw,
          sample_id=sample_id,
          provider_name=prov.name,
          sensor_id=prov.sensor_id,
          band_name=band_names[i],
          clip_unit=True,
      )
      for i in range(3)
  ]

  n_u8 = nodata_hw.astype(np.uint8)
  f_u8 = np.where(nodata_hw, 1, 0).astype(np.uint8)
  v_u8 = valid_hw.astype(np.uint8)

  proc_dir = run_dir / "processed" / prov.sensor_id / sample_id / attempt_id
  qual_dir = run_dir / "quality" / prov.sensor_id / sample_id / attempt_id
  img_path = proc_dir / f"{attempt_id}.tif"
  n_path = qual_dir / "nodata_mask.tif"
  f_path = qual_dir / "quality_flags.tif"
  v_path = qual_dir / "validity_mask.tif"

  img_sha = _write_raster_atomic(
      img_path,
      out_arr,
      grid,
      tuple(band_names),
      dtype=prov.output_dtype,
      nodata=out_nodata,
      compression=cfg.output.compression,
      tiled=cfg.output.tiled,
      block_size=cfg.output.block_size,
      tags={
          "GEO_TOOLS_PROTOCOL": "xyz",
          "GEO_TOOLS_PROVIDER": prov.name,
          "GEO_TOOLS_ZOOM": str(mosaic.zoom_used),
      },
  )
  _write_raster_atomic(n_path, n_u8[None, :, :], grid, ("NODATA_MASK",), dtype="uint8", predictor=2)
  _write_raster_atomic(f_path, f_u8[None, :, :], grid, ("QUALITY_FLAGS",), dtype="uint8", predictor=2)
  _write_raster_atomic(v_path, v_u8[None, :, :], grid, ("VALIDITY_MASK",), dtype="uint8", predictor=2)

  previews: dict[str, str] = {}
  if cfg.output.generate_previews:
    previews = _save_sample_previews(
        run_dir,
        provider_name=prov.name,
        sample_id=sample_id,
        arr_chw=out_arr,
        band_names=band_names,
        nodata_hw=nodata_hw,
        validity_hw=valid_hw,
        size_px=cfg.output.preview_size_px,
    )

  bytes_written = sum(p.stat().st_size for p in (img_path, n_path, f_path, v_path) if p.is_file())
  elapsed = round(time.monotonic() - t0, 3)

  sample_rec = {
      **{k: v for k, v in row.items() if k not in ("geometry",)},
      "sample_id": sample_id,
      "attempt_id": attempt_id,
      "aoi_id": aoi_id,
      "provider_name": prov.name,
      "protocol": "xyz",
      "sensor_id": prov.sensor_id,
      "stac_item_id": f"{prov.name}_z{mosaic.zoom_used}",
      "acquisition_datetime": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
      "zoom_used": mosaic.zoom_used,
      "tiles_total": mosaic.tiles_total,
      "tiles_cached": mosaic.tiles_cached,
      "tiles_failed": mosaic.tiles_failed,
      "attempt_status": "REVIEW_PENDING" if accepted else "REJECTED",
      "reason_code": rejection_reason,
      "is_effective_attempt": True,
      "width_px": grid.width,
      "height_px": grid.height,
      "gsd_m": round(grid.gsd_m, 4),
      "bands": "R,G,B",
      "output_dtype": prov.output_dtype,
      "normalization": "uint8_unit" if prov.output_dtype == "float32" else "uint8_raw",
      "nodata_fraction": round(mosaic.nodata_fraction, 6),
      "valid_fraction": round(1.0 - mosaic.nodata_fraction, 6),
      "raw_retained": cfg.output.keep_tile_cache,
      "image_path": str(img_path.relative_to(run_dir)),
      "image_sha256": img_sha,
      "nodata_mask_path": str(n_path.relative_to(run_dir)),
      "quality_flags_path": str(f_path.relative_to(run_dir)),
      "validity_mask_path": str(v_path.relative_to(run_dir)),
      "bytes_written": bytes_written,
      "elapsed_s": elapsed,
      **previews,
  }
  progress.log(
      f"XYZ z={mosaic.zoom_used} ({mosaic.tiles_total} tiles, {mosaic.tiles_cached} cached, {elapsed:.2f}s)",
      sample_id=sample_id,
      provider=prov.name,
      protocol="xyz",
      stage="export",
      status=sample_rec["attempt_status"],
  )
  return sample_rec, band_rows, bytes_written


def _build_pairs_table(samples_df: pd.DataFrame) -> pd.DataFrame:
  """Builds `metadata/pairs.parquet` for AOIs sharing a `pair_id`."""
  if "pair_id" not in samples_df.columns:
    return pd.DataFrame(columns=["pair_id", "aoi_id", "split", "sensors", "pair_status"])
  paired = samples_df[samples_df["pair_id"].notna() & (samples_df["pair_id"].astype(str) != "")]
  if paired.empty:
    return pd.DataFrame(columns=["pair_id", "aoi_id", "split", "sensors", "pair_status"])
  rows = []
  for pid, grp in paired.groupby("pair_id", sort=True):
    statuses = set(grp["attempt_status"].astype(str))
    rows.append({
        "pair_id": str(pid),
        "aoi_id": str(grp["aoi_id"].iloc[0]),
        "split": str(grp["split"].iloc[0]),
        "sensors": ",".join(sorted(set(grp["sensor_id"].astype(str)))),
        "sample_count": int(len(grp)),
        "pair_status": "COMPLETE" if (len(grp) >= 2 and statuses <= {"REVIEW_PENDING", "ACCEPTED"}) else "INCOMPLETE",
    })
  return pd.DataFrame(rows)


def _write_reports_and_review(
    *,
    cfg: UnifiedAcquisitionConfig,
    run_id: str,
    run_dir: Path,
    mode: str,
    samples: list[dict[str, Any]],
    band_rows: list[dict[str, Any]],
    target_crs: str,
    elapsed_s: float,
) -> tuple[Path, Path, Path | None, dict[str, Any]]:
  """Writes samples/pairs/bands tables, JSON & Markdown reports, and optional Review Hub."""
  meta_dir = run_dir / "metadata"
  rep_dir = run_dir / "report"
  meta_dir.mkdir(parents=True, exist_ok=True)
  rep_dir.mkdir(parents=True, exist_ok=True)

  samples_df = pd.DataFrame(samples)
  if cfg.output.save_metadata_columns:
    essential = {
        "sample_id", "attempt_id", "aoi_id", "provider_name", "protocol", "sensor_id",
        "split", "group_id", "pair_id", "class_label", "class_candidate", "attempt_status",
        "reason_code", "is_effective_attempt", "image_path", "nodata_mask_path",
        "quality_flags_path", "validity_mask_path", "rgb_preview", "nir_rg_preview",
        "overlay_preview", "nodata_fraction", "valid_fraction",
    }
    keep = essential | set(cfg.output.save_metadata_columns)
    samples_df = samples_df[[c for c in samples_df.columns if c in keep]]

  samples_df.to_parquet(meta_dir / "samples.parquet", index=False)
  samples_df.to_csv(meta_dir / "samples.csv", index=False)

  pairs_df = _build_pairs_table(samples_df)
  pairs_df.to_parquet(meta_dir / "pairs.parquet", index=False)
  pairs_df.to_csv(meta_dir / "pairs.csv", index=False)

  bands_df = pd.DataFrame(band_rows) if band_rows else pd.DataFrame(columns=["sample_id", "provider_name", "band_name"])
  bands_df.to_csv(meta_dir / "bands.csv", index=False)

  def _vc(df: pd.DataFrame, col: str) -> dict[str, int]:
    if df.empty or col not in df.columns:
      return {}
    return {str(k): int(v) for k, v in df[col].fillna("none").astype(str).value_counts().sort_index().items()}

  total_bytes = int(samples_df["bytes_written"].fillna(0).sum()) if "bytes_written" in samples_df.columns else 0
  mean_nodata = (
      round(float(samples_df["nodata_fraction"].dropna().mean()), 6)
      if ("nodata_fraction" in samples_df.columns and samples_df["nodata_fraction"].notna().any())
      else None
  )
  mean_valid = (
      round(float(samples_df["valid_fraction"].dropna().mean()), 6)
      if ("valid_fraction" in samples_df.columns and samples_df["valid_fraction"].notna().any())
      else None
  )

  provider_stats: list[dict[str, Any]] = []
  if not samples_df.empty and "provider_name" in samples_df.columns:
    for pname, grp in samples_df.groupby("provider_name", sort=True):
      provider_stats.append({
          "provider": str(pname),
          "protocol": str(grp["protocol"].iloc[0]) if "protocol" in grp.columns else "",
          "total": int(len(grp)),
          "review_pending": int((grp["attempt_status"] == "REVIEW_PENDING").sum()),
          "rejected": int((grp["attempt_status"] == "REJECTED").sum()),
          "failed": int((grp["attempt_status"] == "FAILED").sum()),
          "mean_nodata": (
              round(float(grp["nodata_fraction"].dropna().mean()), 5)
              if ("nodata_fraction" in grp.columns and grp["nodata_fraction"].notna().any())
              else None
          ),
          "mean_elapsed_s": (
              round(float(grp["elapsed_s"].dropna().mean()), 2)
              if ("elapsed_s" in grp.columns and grp["elapsed_s"].notna().any())
              else None
          ),
          "disk_mb": round(float(grp["bytes_written"].fillna(0).sum()) / (1024 * 1024), 2)
          if "bytes_written" in grp.columns
          else 0.0,
      })

  band_summary: list[dict[str, Any]] = []
  if not bands_df.empty and "postclip_mean" in bands_df.columns:
    for (pname, bname), grp in bands_df.groupby(["provider_name", "band_name"], sort=True):
      band_summary.append({
          "provider": str(pname),
          "band": str(bname),
          "count": int(len(grp)),
          "mean": round(float(grp["postclip_mean"].dropna().mean()), 4) if grp["postclip_mean"].notna().any() else None,
          "std": round(float(grp["postclip_std"].dropna().mean()), 4) if grp["postclip_std"].notna().any() else None,
          "min": round(float(grp["preclip_min"].dropna().min()), 4) if grp["preclip_min"].notna().any() else None,
          "max": round(float(grp["preclip_max"].dropna().max()), 4) if grp["preclip_max"].notna().any() else None,
      })

  report_payload: dict[str, Any] = {
      "run_id": run_id,
      "name": cfg.name,
      "mode": mode,
      "generated_utc": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
      "crs": target_crs,
      "elapsed_seconds": round(elapsed_s, 2),
      "counts": {
          "total": int(len(samples_df)),
          "review_pending": int((samples_df["attempt_status"] == "REVIEW_PENDING").sum()) if not samples_df.empty else 0,
          "rejected": int((samples_df["attempt_status"] == "REJECTED").sum()) if not samples_df.empty else 0,
          "failed": int((samples_df["attempt_status"] == "FAILED").sum()) if not samples_df.empty else 0,
          "pairs_total": int(len(pairs_df)),
      },
      "quality": {
          "mean_nodata_fraction": mean_nodata,
          "mean_valid_fraction": mean_valid,
          "total_disk_mb": round(total_bytes / (1024.0 * 1024.0), 2),
          "throughput_img_per_min": round((len(samples_df) / max(elapsed_s, 0.001)) * 60.0, 2),
      },
      "by_status": _vc(samples_df, "attempt_status"),
      "by_split": _vc(samples_df, "split"),
      "by_class": _vc(samples_df, "class_label"),
      "by_reason": _vc(samples_df[samples_df["reason_code"].notna()], "reason_code") if ("reason_code" in samples_df.columns and not samples_df.empty) else {},
      "providers": provider_stats,
      "band_summary": band_summary,
      "artifacts": {
          "samples_csv": "metadata/samples.csv",
          "samples_parquet": "metadata/samples.parquet",
          "bands_csv": "metadata/bands.csv",
          "audit_log_csv": "metadata/audit_log.csv",
          "log_file": "logs/acquisition.log",
          "config_yaml": "metadata/acquisition_config.yaml",
      },
  }

  rep_json = rep_dir / "acquisition_report.json"
  write_strict_json(rep_json, report_payload)

  md_lines = [
      f"# Acquisition Report — {cfg.name} (`{run_id}`)",
      "",
      f"- **Mode:** `{mode}` | **CRS:** `{target_crs}` | **Elapsed:** `{elapsed_s:.2f} s`",
      f"- **Total Images:** `{report_payload['counts']['total']}` "
      f"(Review Pending: `{report_payload['counts']['review_pending']}`, "
      f"Rejected: `{report_payload['counts']['rejected']}`, "
      f"Failed: `{report_payload['counts']['failed']}`)",
      f"- **Disk Output:** `{report_payload['quality']['total_disk_mb']} MB` | "
      f"**Throughput:** `{report_payload['quality']['throughput_img_per_min']} img/min`",
      "",
      "## Providers Breakdown",
      "",
      "| Provider | Protocol | Total | OK | Rejected | Failed | Mean NoData | Mean Time (s) | Disk (MB) |",
      "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
  ]
  for p in provider_stats:
    md_lines.append(
        f"| `{p['provider']}` | `{p['protocol']}` | {p['total']} | {p['review_pending']} | "
        f"{p['rejected']} | {p['failed']} | {p['mean_nodata']} | {p['mean_elapsed_s']} | {p['disk_mb']} |"
    )

  if band_summary:
    md_lines.extend([
        "",
        "## Radiometric Band Summary",
        "",
        "| Provider | Band | Count | Mean | Std | Min | Max |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ])
    for b in band_summary:
      md_lines.append(
          f"| `{b['provider']}` | `{b['band']}` | {b['count']} | {b['mean']} | {b['std']} | {b['min']} | {b['max']} |"
      )

  rep_md = rep_dir / "acquisition_report.md"
  rep_md.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

  # Automatically build Review Hub workspace ready for visual review & QGIS annotation!
  review_ws_dir: Path | None = None
  if cfg.output.build_review_workspace and report_payload["counts"]["review_pending"] > 0:
    try:
      from review.config import ReviewConfig  # pylint: disable=import-outside-toplevel
      from review.workspace import build_central_review_workspace  # pylint: disable=import-outside-toplevel

      crs_epsg = CRS.from_user_input(target_crs).to_epsg() or 10857
      ws_dir = run_dir / "review_workspace"
      rev_cfg = ReviewConfig(
          workspace_dir=ws_dir,
          workspace_id=f"{run_id}_review",
          runs=[run_dir],
          epsg=int(crs_epsg),
          link_mode="hardlink",
      )
      review_ws_dir = build_central_review_workspace(rev_cfg)
    except Exception as exc:  # pylint: disable=broad-except
      logger.warning("Failed to build review_workspace automatically: %s", exc)

  return rep_json, rep_md, review_ws_dir, report_payload


def run_unified_acquisition(
    cfg: UnifiedAcquisitionConfig,
    *,
    run_id: str | None = None,
    plan_only: bool = False,
    pilot_override: bool | None = None,
    workers_override: int | None = None,
    resume_override: bool | None = None,
    limit: int | None = None,
    progress_holder: list[AcquisitionProgress] | None = None,
) -> UnifiedRunSummary:
  """Executes unified STAC + XYZ acquisition with concurrency, resume, progress, and reports."""
  t0 = time.monotonic()
  planned_df, aoi_bounds, target_crs = plan_unified_acquisition(
      cfg, pilot_override=pilot_override, limit=limit
  )
  use_pilot = cfg.pilot.enabled if pilot_override is None else bool(pilot_override)
  mode = "plan" if plan_only else ("pilot" if use_pilot else "full")

  resolved_run_id = run_id or (
      f"{'pilot' if use_pilot else 'run'}_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
  )
  run_dir = cfg.output_dir.expanduser().resolve() / resolved_run_id
  (run_dir / "metadata").mkdir(parents=True, exist_ok=True)
  save_unified_config(cfg, run_dir / "metadata" / "acquisition_config.yaml")
  planned_df.to_parquet(run_dir / "metadata" / "planned_manifest.parquet", index=False)
  planned_df.to_csv(run_dir / "metadata" / "planned_manifest.csv", index=False)

  if plan_only:
    return UnifiedRunSummary(
        run_id=resolved_run_id,
        run_dir=run_dir,
        mode="plan",
        status="planned",
        planned_images=int(len(planned_df)),
        succeeded=0,
        rejected=0,
        failed=0,
        skipped=0,
        elapsed_seconds=time.monotonic() - t0,
        report_json_path=None,
        report_md_path=None,
        review_workspace_dir=None,
    )

  provider_map = {p.name: p for p in cfg.providers if p.enabled}
  prov_totals = {
      str(k): int(v) for k, v in planned_df["provider_name"].astype(str).value_counts().items()
  }
  progress = AcquisitionProgress(
      run_id=resolved_run_id,
      run_dir=run_dir,
      mode=mode,
      total=int(len(planned_df)),
      provider_totals=prov_totals,
  )
  if progress_holder is not None:
    progress_holder.append(progress)

  progress.log(
      f"Started {mode} acquisition: {len(planned_df)} images across {len(prov_totals)} provider(s), "
      f"CRS={target_crs}, workers={workers_override or cfg.execution.workers}."
  )

  # Load previously completed samples for safe resume.
  use_resume = cfg.execution.resume if resume_override is None else bool(resume_override)
  existing_ok: dict[str, dict[str, Any]] = {}
  prior_samples_path = run_dir / "metadata" / "samples.parquet"
  if use_resume and prior_samples_path.is_file():
    try:
      prior_df = pd.read_parquet(prior_samples_path)
      for rec in prior_df.to_dict("records"):
        img_rel = rec.get("image_path")
        if (
            rec.get("attempt_status") in ("REVIEW_PENDING", "ACCEPTED")
            and img_rel
            and (run_dir / str(img_rel)).is_file()
        ):
          existing_ok[str(rec["sample_id"])] = rec
    except Exception:  # pylint: disable=broad-except
      existing_ok = {}

  limiters: dict[str, ProviderRateLimiter] = {
      p.name: ProviderRateLimiter(p.requests_per_second)
      for p in provider_map.values()
      if p.protocol == "xyz"
  }

  samples_out: list[dict[str, Any]] = []
  bands_out: list[dict[str, Any]] = []
  results_lock = threading.Lock()

  def _process_one(row_dict: dict[str, Any]) -> None:
    if progress.cancel_event.is_set():
      return
    sample_id = str(row_dict["sample_id"])
    prov_name = str(row_dict["provider_name"])
    prov = provider_map[prov_name]

    if sample_id in existing_ok:
      rec = existing_ok[sample_id]
      with results_lock:
        samples_out.append(rec)
      progress.record_result(
          provider=prov_name,
          outcome="skipped",
          sample_meta={
              "sample_id": sample_id,
              "provider": prov_name,
              "status": "SKIPPED_RESUME",
              "rgb_preview": rec.get("rgb_preview"),
          },
      )
      return

    progress.worker_enter()
    try:
      bounds = aoi_bounds[str(row_dict["aoi_id"])]
      grid = _resolve_target_grid(str(row_dict["aoi_id"]), prov, bounds, target_crs)
      if prov.protocol == "stac":
        rec, b_rows, n_bytes = _acquire_stac_sample(
            row=row_dict,
            prov=prov,
            grid=grid,
            cfg=cfg,
            run_dir=run_dir,
            progress=progress,
        )
      else:
        rec, b_rows, n_bytes = _acquire_xyz_sample(
            row=row_dict,
            prov=prov,
            grid=grid,
            cfg=cfg,
            run_dir=run_dir,
            rate_limiter=limiters[prov_name],
            progress=progress,
        )
      with results_lock:
        samples_out.append(rec)
        bands_out.extend(b_rows)
      outcome = "ok" if rec["attempt_status"] == "REVIEW_PENDING" else "rejected"
      progress.record_result(
          provider=prov_name,
          outcome=outcome,
          bytes_written=n_bytes,
          sample_meta={
              "sample_id": sample_id,
              "provider": prov_name,
              "status": rec["attempt_status"],
              "nodata_fraction": rec.get("nodata_fraction"),
              "rgb_preview": rec.get("rgb_preview"),
              "nir_rg_preview": rec.get("nir_rg_preview"),
              "overlay_preview": rec.get("overlay_preview"),
          },
      )
    except Exception as exc:  # pylint: disable=broad-except
      err_msg = str(exc)
      fail_rec = {
          **{k: v for k, v in row_dict.items() if k != "geometry"},
          "sample_id": sample_id,
          "attempt_id": str(row_dict["attempt_id"]),
          "aoi_id": str(row_dict["aoi_id"]),
          "provider_name": prov_name,
          "protocol": prov.protocol,
          "sensor_id": prov.sensor_id,
          "attempt_status": "FAILED",
          "reason_code": err_msg[:180],
          "is_effective_attempt": True,
          "bytes_written": 0,
      }
      with results_lock:
        samples_out.append(fail_rec)
      progress.log(
          f"Failed: {err_msg}",
          level="ERROR",
          sample_id=sample_id,
          provider=prov_name,
          protocol=prov.protocol,
          stage="acquire",
          status="FAILED",
      )
      progress.record_result(
          provider=prov_name,
          outcome="failed",
          sample_meta={"sample_id": sample_id, "provider": prov_name, "status": "FAILED", "error": err_msg},
      )
    finally:
      progress.worker_exit()

  workers = max(1, int(workers_override if workers_override is not None else cfg.execution.workers))
  row_dicts = planned_df.to_dict("records")

  if workers == 1:
    for rd in row_dicts:
      if progress.cancel_event.is_set():
        break
      _process_one(rd)
  else:
    with ThreadPoolExecutor(max_workers=workers) as pool:
      futures = [pool.submit(_process_one, rd) for rd in row_dicts]
      for fut in as_completed(futures):
        fut.result()

  elapsed = time.monotonic() - t0
  final_status = "cancelled" if progress.cancel_event.is_set() else "completed"
  rep_json, rep_md, rev_ws, report_payload = _write_reports_and_review(
      cfg=cfg,
      run_id=resolved_run_id,
      run_dir=run_dir,
      mode=mode,
      samples=samples_out,
      band_rows=bands_out,
      target_crs=target_crs,
      elapsed_s=elapsed,
  )
  progress.log(
      f"Run {final_status} in {elapsed:.2f}s | ok={progress.succeeded}, rejected={progress.rejected}, failed={progress.failed}.",
      stage="finish",
      status=final_status.upper(),
  )
  progress.mark_finished(final_status, report=report_payload)

  return UnifiedRunSummary(
      run_id=resolved_run_id,
      run_dir=run_dir,
      mode=mode,
      status=final_status,
      planned_images=int(len(planned_df)),
      succeeded=progress.succeeded,
      rejected=progress.rejected,
      failed=progress.failed,
      skipped=progress.skipped,
      elapsed_seconds=elapsed,
      report_json_path=rep_json,
      report_md_path=rep_md,
      review_workspace_dir=rev_ws,
  )
