"""P02 & P03: STAC item resolution, cloud metadata audit, and raw windowed acquisition.

Implements pilot specification §5.1–§5.3:
  - Fetch full STAC Item JSON once per `(provider, collection, item_id)` with
    3 total HTTP attempts and 2 s / 4 s backoff respecting `Retry-After`.
  - Audit cloud properties without synthesizing 100% when absent/ambiguous.
  - Perform partial COG window reads with a native-pixel halo (default 4 px)
    clamped strictly to source raster extent (no artificial border replication).
  - Persist raw cutouts unmodified (exact native DN, dtype, CRS, nodata, scale,
    offset, internal mask) via atomic rename + reopen integrity verification.
"""

from __future__ import annotations

import json
import logging
import math
import os
import shutil
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit
import urllib.request

import numpy as np
import rasterio
from pystac_client import Client
from rasterio.crs import CRS
from rasterio.warp import transform_bounds
from rasterio.windows import Window, from_bounds as window_from_bounds

from acquisition.config import sha256_file, write_strict_json
from acquisition.scene_cache import GDAL_RESILIENT_ENV

logger = logging.getLogger(__name__)

# Cloud property keys to inspect in priority order.
CLOUD_PROPERTY_CANDIDATES = (
    "eo:cloud_cover",
    "bdc:cloud_cover",
    "s2:cloud_percentage",
    "cloud_cover",
)


@dataclass(frozen=True)
class CloudAuditInfo:
  """Parsed cloud-cover metadata distinguishing measured, missing, and ambiguous."""

  cloud_property: str | None
  scene_cloud_cover_raw: Any
  scene_cloud_cover_pct: float | None
  cloud_metadata_status: str  # "measured" | "missing" | "ambiguous"


@dataclass(frozen=True)
class RawAssetRecord:
  """Provenance and local path of one raw windowed asset cutout."""

  asset_key: str
  band_code: str
  href_clean: str
  local_path: str
  native_gsd_m: float | None
  source_dtype: str
  source_nbits: int | None
  source_nodata: Any
  source_scale: float | None
  source_offset: float | None
  stac_scale: float | None
  stac_offset: float | None
  encoding_evidence: str
  source_window: list[int]
  source_transform: list[float]
  source_crs: str
  source_shape: list[int]
  native_invalid_count: int
  native_pixel_count: int
  native_dn_min: float | None
  native_dn_max: float | None
  sha256: str
  bytes_size: int
  read_mode: str


def strip_url_credentials(url: str) -> str:
  """Removes query strings / credentials from a URL before logging or saving."""
  parts = urlsplit(str(url))
  host = parts.hostname or ""
  if parts.port:
    host = f"{host}:{parts.port}"
  return urlunsplit((parts.scheme, host, parts.path, "", ""))


def inspect_cloud_metadata(properties: dict[str, Any]) -> CloudAuditInfo:
  """Inspects STAC item properties for cloud cover without inventing values (§5.2)."""
  for key in CLOUD_PROPERTY_CANDIDATES:
    if key in properties:
      raw = properties[key]
      if raw is None or (isinstance(raw, str) and not raw.strip()):
        return CloudAuditInfo(key, raw, None, "missing")
      try:
        val = float(raw)
      except (TypeError, ValueError):
        return CloudAuditInfo(key, raw, None, "ambiguous")
      if not math.isfinite(val) or val < 0.0 or val > 100.0:
        return CloudAuditInfo(key, raw, None, "ambiguous")
      return CloudAuditInfo(key, raw, val, "measured")

  return CloudAuditInfo(None, None, None, "missing")


def _retry_delay_seconds(
    attempt_index: int,
    exc: Exception,
    default_wait_s: float = 60.0,
) -> float:
  """Returns wait time before retrying (default 60 s), respecting Retry-After if larger."""
  del attempt_index  # Fixed connection-recovery wait by default.
  resp = getattr(exc, "response", None)
  if resp is not None:
    retry_after = getattr(resp, "headers", {}).get("Retry-After")
    if retry_after is not None:
      try:
        return max(default_wait_s, float(retry_after))
      except ValueError:
        pass
  return float(default_wait_s)


def _is_permanent_http_error(exc: Exception) -> bool:
  if isinstance(exc, ValueError) and "ASSET_CORRUPT" in str(exc):
    return False
  if isinstance(exc, (LookupError, KeyError, ValueError)):
    return True
  resp = getattr(exc, "response", None)
  status = getattr(resp, "status_code", None)
  return status in (401, 403, 404)


def fetch_stac_item_with_retry(
    stac_url: str,
    collection: str,
    item_id: str,
    *,
    max_attempts: int = 3,
    timeout_s: int = 120,
    retry_wait_s: float = 60.0,
) -> tuple[dict[str, Any], int]:
  """Fetches one full STAC Item JSON with bounded retries; returns `(item, retries)`."""
  last_err: Exception | None = None
  for attempt in range(max_attempts):
    try:
      client = Client.open(stac_url, timeout=timeout_s)
      search = client.search(collections=[collection], ids=[item_id], limit=1)
      items = list(search.items())
      if not items:
        raise LookupError(f"STAC_ITEM_UNAVAILABLE: {collection}/{item_id}")
      return items[0].to_dict(), attempt
    except LookupError:
      raise
    except Exception as exc:  # pylint: disable=broad-except
      last_err = exc
      if _is_permanent_http_error(exc) or attempt + 1 >= max_attempts:
        break
      wait_s = _retry_delay_seconds(attempt, exc, default_wait_s=retry_wait_s)
      logger.warning(
          "Connection/STAC error for %s/%s (attempt %d/%d): %s; waiting %.0fs before retry...",
          collection,
          item_id,
          attempt + 1,
          max_attempts,
          exc,
          wait_s,
      )
      time.sleep(wait_s)
  raise RuntimeError(
      f"DOWNLOAD_FAILED: STAC fetch {collection}/{item_id} failed after "
      f"{max_attempts} attempts: {last_err}"
  )


_STAC_CACHE_LOCK = threading.Lock()
_MIRROR_VERIFY_LOCK = threading.Lock()
_MIRROR_VERIFY_CACHE: dict[tuple[str, str], bool] = {}

_CBERS_MIRROR_ASSET_KEYS = ("BAND0", "BAND1", "BAND2", "BAND3", "BAND4")


def build_cbers_cog_mirror_url(
    item_id: str,
    asset_key: str,
    mirror_base_url: str,
) -> str | None:
  """Maps a CBERS-4A WPM item ID + band key to its AWS `brazil-eosats` COG URL."""
  parts = str(item_id).strip().split("_")
  if len(parts) < 6 or not parts[0].startswith("CBERS"):
    return None
  path, row = parts[4], parts[5]
  base = mirror_base_url.rstrip("/")
  return f"{base}/{path}/{row}/{item_id}/{item_id}_{asset_key}.tif"


def _head_url_ok(url: str, *, timeout_s: float = 15.0) -> bool:
  """Checks whether a remote COG mirror URL responds HTTP 200 to HEAD."""
  try:
    req = urllib.request.Request(url, method="HEAD")
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
      return int(getattr(resp, "status", 200)) == 200
  except Exception:  # pylint: disable=broad-except
    return False


def apply_cbers_cog_mirror_to_item(
    item_dict: dict[str, Any],
    *,
    mirror_base_url: str | None,
    asset_keys: tuple[str, ...] = _CBERS_MIRROR_ASSET_KEYS,
    verify_head: bool = True,
    timeout_s: float = 15.0,
) -> tuple[dict[str, Any], bool]:
  """Rewrites CBERS asset hrefs to fast AWS COG mirror URLs when available.

  Preserves the original INPE asset URL under `original_inpe_href` for full
  provenance traceability. Returns `(updated_item_dict, mirror_applied)`.
  """
  if not mirror_base_url:
    return item_dict, False
  item_id = str(item_dict.get("id") or "").strip()
  assets = item_dict.get("assets") or {}
  if not item_id or not isinstance(assets, dict):
    return item_dict, False

  probe_key = next((k for k in asset_keys if k in assets), None)
  if probe_key is None:
    return item_dict, False
  probe_url = build_cbers_cog_mirror_url(item_id, probe_key, mirror_base_url)
  if probe_url is None:
    return item_dict, False

  cache_key = (mirror_base_url.rstrip("/"), item_id)
  if verify_head:
    with _MIRROR_VERIFY_LOCK:
      available = _MIRROR_VERIFY_CACHE.get(cache_key)
    if available is None:
      available = _head_url_ok(probe_url, timeout_s=timeout_s)
      with _MIRROR_VERIFY_LOCK:
        _MIRROR_VERIFY_CACHE[cache_key] = available
    if not available:
      return item_dict, False

  updated = dict(item_dict)
  new_assets = {k: dict(v) if isinstance(v, dict) else v for k, v in assets.items()}
  for key in asset_keys:
    if key not in new_assets or not isinstance(new_assets[key], dict):
      continue
    mirror_url = build_cbers_cog_mirror_url(item_id, key, mirror_base_url)
    if mirror_url is None:
      continue
    old_href = str(new_assets[key].get("href") or "")
    if old_href and old_href != mirror_url and "original_inpe_href" not in new_assets[key]:
      new_assets[key]["original_inpe_href"] = strip_url_credentials(old_href)
    new_assets[key]["href"] = mirror_url
    new_assets[key]["mirror_source"] = "aws_brazil_eosats"
  updated["assets"] = new_assets
  return updated, True


def resolve_and_archive_stac_item(
    *,
    provider: str,
    stac_url: str,
    collection: str,
    item_id: str,
    stac_root: Path,
    max_attempts: int = 3,
    timeout_s: int = 120,
    retry_wait_s: float = 60.0,
    cog_mirror_base_url: str | None = None,
) -> tuple[dict[str, Any], Path, str, int]:
  """Thread-safely loads cached STAC JSON or fetches and persists it once."""
  target = stac_root / provider / collection / f"{item_id}.json"
  with _STAC_CACHE_LOCK:
    if target.is_file():
      payload = json.loads(target.read_text(encoding="utf-8"))
      if cog_mirror_base_url:
        rewritten, applied = apply_cbers_cog_mirror_to_item(
            payload["item"], mirror_base_url=cog_mirror_base_url
        )
        if applied:
          payload["item"] = rewritten
          payload["cog_mirror_base_url"] = cog_mirror_base_url
      return payload, target, sha256_file(target), 0

  item_dict, retries = fetch_stac_item_with_retry(
      stac_url,
      collection,
      item_id,
      max_attempts=max_attempts,
      timeout_s=timeout_s,
      retry_wait_s=retry_wait_s,
  )
  mirror_applied = False
  if cog_mirror_base_url:
    item_dict, mirror_applied = apply_cbers_cog_mirror_to_item(
        item_dict, mirror_base_url=cog_mirror_base_url
    )
  wrapper = {
      "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
      "source_url": strip_url_credentials(stac_url),
      "provider": provider,
      "collection": collection,
      "cog_mirror_base_url": cog_mirror_base_url if mirror_applied else None,
      "item": item_dict,
  }
  with _STAC_CACHE_LOCK:
    if target.is_file():
      payload = json.loads(target.read_text(encoding="utf-8"))
      return payload, target, sha256_file(target), retries
    checksum = write_strict_json(target, wrapper)
  return wrapper, target, checksum, retries


def archive_stac_item_dict(
    *,
    provider: str,
    stac_url: str,
    collection: str,
    item_dict: dict[str, Any],
    stac_root: Path,
) -> tuple[dict[str, Any], Path, str]:
  """Persists an already-fetched STAC item dict once under `stac_root`."""
  item_id = str(item_dict["id"])
  target = stac_root / provider / collection / f"{item_id}.json"
  wrapper = {
      "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
      "source_url": strip_url_credentials(stac_url),
      "provider": provider,
      "collection": collection,
      "item": item_dict,
  }
  with _STAC_CACHE_LOCK:
    if target.is_file():
      payload = json.loads(target.read_text(encoding="utf-8"))
      return payload, target, sha256_file(target)
    checksum = write_strict_json(target, wrapper)
  return wrapper, target, checksum


def compute_native_window_with_halo(
    src: rasterio.DatasetReader,
    aoi_bounds_metric: tuple[float, float, float, float],
    aoi_crs: str,
    *,
    halo_px: int = 4,
) -> Window:
  """Computes outward-rounded native raster window expanded by `halo_px` clamped to raster."""
  src_bounds = transform_bounds(
      CRS.from_user_input(aoi_crs),
      src.crs,
      *aoi_bounds_metric,
      densify_pts=32,
  )
  raw_win = window_from_bounds(*src_bounds, transform=src.transform)
  col_off = max(0, int(math.floor(raw_win.col_off)) - halo_px)
  row_off = max(0, int(math.floor(raw_win.row_off)) - halo_px)
  col_end = min(src.width, int(math.ceil(raw_win.col_off + raw_win.width)) + halo_px)
  row_end = min(src.height, int(math.ceil(raw_win.row_off + raw_win.height)) + halo_px)
  if col_end <= col_off or row_end <= row_off:
    raise ValueError("INSUFFICIENT_COVERAGE: AOI does not intersect source raster.")
  return Window(col_off, row_off, col_end - col_off, row_end - row_off)


def _record_from_existing_raw(
    *,
    output_path: Path,
    href: str,
    asset_key: str,
    band_code: str,
    stac_scale: float | None,
    stac_offset: float | None,
    run_root: Path,
) -> RawAssetRecord:
  """Rebuilds a verified RawAssetRecord from an existing local raw cutout (resume)."""
  with rasterio.open(output_path) as src:
    arr = src.read(1)
    mask = src.read_masks(1)
    tr = src.transform
    src_crs_str = src.crs.to_string() if src.crs else ""
    src_nodata = src.nodata
    src_dtype = src.dtypes[0]
    src_scales = src.scales
    src_offsets = src.offsets
    tags_img = src.tags(ns="IMAGE_STRUCTURE")
    nbits_raw = tags_img.get("NBITS")
    source_nbits = int(nbits_raw) if nbits_raw and str(nbits_raw).isdigit() else None
    native_gsd = float(abs(src.res[0])) if src.res else None

  native_invalid, dn_min, dn_max = _native_valid_stats(arr, mask, src_nodata)
  tiff_scale = (
      float(src_scales[0])
      if src_scales and (abs(src_scales[0] - 1.0) > 1e-12 or abs(src_offsets[0]) > 1e-12)
      else None
  )
  tiff_offset = (
      float(src_offsets[0])
      if src_offsets and (abs(src_scales[0] - 1.0) > 1e-12 or abs(src_offsets[0]) > 1e-12)
      else None
  )
  evidence_parts = []
  if stac_scale is not None or stac_offset is not None:
    evidence_parts.append(f"stac_raster_bands(scale={stac_scale},offset={stac_offset})")
  if tiff_scale is not None or tiff_offset is not None:
    evidence_parts.append(f"tiff_tags(scale={tiff_scale},offset={tiff_offset})")
  if not evidence_parts:
    evidence_parts.append("no_explicit_scale_offset_tags")

  rel_local = (
      output_path.relative_to(run_root).as_posix()
      if output_path.is_relative_to(run_root)
      else output_path.as_posix()
  )
  return RawAssetRecord(
      asset_key=asset_key,
      band_code=band_code,
      href_clean=strip_url_credentials(href),
      local_path=rel_local,
      native_gsd_m=native_gsd,
      source_dtype=str(src_dtype),
      source_nbits=source_nbits,
      source_nodata=src_nodata,
      source_scale=tiff_scale,
      source_offset=tiff_offset,
      stac_scale=stac_scale,
      stac_offset=stac_offset,
      encoding_evidence=";".join(evidence_parts),
      source_window=[0, 0, int(arr.shape[1]), int(arr.shape[0])],
      source_transform=[
          float(tr.a), float(tr.b), float(tr.c),
          float(tr.d), float(tr.e), float(tr.f),
      ],
      source_crs=src_crs_str,
      source_shape=[int(arr.shape[0]), int(arr.shape[1])],
      native_invalid_count=native_invalid,
      native_pixel_count=int(arr.size),
      native_dn_min=dn_min,
      native_dn_max=dn_max,
      sha256=sha256_file(output_path),
      bytes_size=int(output_path.stat().st_size),
      read_mode="resumed_local_raw",
  )


def acquire_raw_window(
    *,
    href: str,
    asset_key: str,
    band_code: str,
    stac_asset_meta: dict[str, Any],
    aoi_bounds_metric: tuple[float, float, float, float],
    aoi_crs: str,
    output_path: Path,
    run_root: Path,
    halo_px: int = 4,
    max_attempts: int = 3,
    retry_wait_s: float = 60.0,
    reuse_existing: bool = False,
    fallback_raw_path: Path | None = None,
    source_override_path: Path | None = None,
    log_prefix: str = "",
) -> RawAssetRecord:
  """Reads a native-CRS window + halo from a COG/GeoTIFF and writes an unmodified raw GeoTIFF.

  Preserves exact native DN, dtype, nodata, internal mask, scale, offset, and CRS.
  When `reuse_existing=True` and `output_path` already exists and opens cleanly,
  reuses the local raw file without re-downloading.
  """
  output_path.parent.mkdir(parents=True, exist_ok=True)
  rb = (stac_asset_meta.get("raster:bands") or [{}])[0]
  stac_scale = float(rb["scale"]) if rb.get("scale") is not None else None
  stac_offset = float(rb["offset"]) if rb.get("offset") is not None else None

  if (
      not output_path.is_file()
      and fallback_raw_path is not None
      and fallback_raw_path.is_file()
  ):
    try:
      tmp_copy = output_path.with_suffix(
          f".{os.getpid()}.{threading.get_ident()}.tif.part"
      )
      try:
        os.link(fallback_raw_path, tmp_copy)
      except OSError:
        shutil.copy2(fallback_raw_path, tmp_copy)
      tmp_copy.replace(output_path)
      reuse_existing = True
    except Exception as exc:  # pylint: disable=broad-except
      logger.warning(
          "  %s[P03] Could not reuse prior raw %s (%s); will download.",
          log_prefix,
          fallback_raw_path,
          exc,
      )

  if reuse_existing and output_path.is_file():
    try:
      rec = _record_from_existing_raw(
          output_path=output_path,
          href=href,
          asset_key=asset_key,
          band_code=band_code,
          stac_scale=stac_scale,
          stac_offset=stac_offset,
          run_root=run_root,
      )
      logger.info(
          "  %s[P03] Reused existing raw %s (%dx%d, %.2f MB)",
          log_prefix,
          asset_key,
          rec.source_shape[0],
          rec.source_shape[1],
          rec.bytes_size / (1024 * 1024),
      )
      return rec
    except Exception as exc:  # pylint: disable=broad-except
      logger.warning(
          "  %s[P03] Existing raw %s unreadable (%s); re-downloading...",
          log_prefix,
          asset_key,
          exc,
      )

  last_err: Exception | None = None
  gdal_env = dict(GDAL_RESILIENT_ENV)
  use_local_scene = source_override_path is not None and source_override_path.is_file()
  read_target = str(source_override_path) if use_local_scene else href
  read_mode = "local_scene_cache_window" if use_local_scene else "partial_cog_window"
  for attempt in range(max_attempts):
    try:
      t_asset = time.perf_counter()
      logger.info(
          "  %s[P03] Reading %s (%s%s)...",
          log_prefix,
          asset_key,
          band_code,
          " [local-cache]" if use_local_scene else "",
      )
      with rasterio.Env(**gdal_env), rasterio.open(read_target) as src:
        win = compute_native_window_with_halo(
            src, aoi_bounds_metric, aoi_crs, halo_px=halo_px
        )
        data = src.read(1, window=win)
        mask = src.read_masks(1, window=win)
        win_transform = rasterio.windows.transform(win, src.transform)
        src_crs_str = src.crs.to_string() if src.crs else ""
        src_nodata = src.nodata
        src_dtype = src.dtypes[0]
        src_scales = src.scales
        src_offsets = src.offsets
        tags_img = src.tags(ns="IMAGE_STRUCTURE")
        nbits_raw = tags_img.get("NBITS")
        source_nbits = int(nbits_raw) if nbits_raw and str(nbits_raw).isdigit() else None
        native_gsd = float(abs(src.res[0])) if src.res else None

        profile = {
            "driver": "GTiff",
            "height": int(data.shape[0]),
            "width": int(data.shape[1]),
            "count": 1,
            "dtype": src_dtype,
            "crs": src.crs,
            "transform": win_transform,
            "nodata": src_nodata,
            "compress": "DEFLATE",
            "tiled": data.shape[0] >= 256 and data.shape[1] >= 256,
        }
        if profile["tiled"]:
          profile["blockxsize"] = 256
          profile["blockysize"] = 256

        tmp_path = output_path.with_suffix(
            f".{os.getpid()}.{threading.get_ident()}.tif.part"
        )
        with rasterio.open(tmp_path, "w", **profile) as dst:
          dst.write(data, 1)
          # Preserve explicit GDAL scale/offset tags when non-default.
          if src_scales and src_offsets:
            if abs(src_scales[0] - 1.0) > 1e-12 or abs(src_offsets[0]) > 1e-12:
              dst.scales = (src_scales[0],)
              dst.offsets = (src_offsets[0],)
          if src_nodata is None and np.any(mask == 0):
            dst.write_mask(mask)
          if source_nbits is not None:
            dst.update_tags(ns="IMAGE_STRUCTURE", NBITS=str(source_nbits))
        tmp_path.replace(output_path)

      # Reopen to verify raw integrity (§5.3).
      with rasterio.open(output_path) as check_src:
        chk = check_src.read(1)
        chk_mask = check_src.read_masks(1)
        if chk.shape != data.shape or str(chk.dtype) != str(data.dtype):
          raise ValueError(f"ASSET_CORRUPT: reopened shape/dtype mismatch for {asset_key}")

      native_invalid, dn_min, dn_max = _native_valid_stats(chk, chk_mask, src_nodata)
      tiff_scale = (
          float(src_scales[0])
          if src_scales and (abs(src_scales[0] - 1.0) > 1e-12 or abs(src_offsets[0]) > 1e-12)
          else None
      )
      tiff_offset = (
          float(src_offsets[0])
          if src_offsets and (abs(src_scales[0] - 1.0) > 1e-12 or abs(src_offsets[0]) > 1e-12)
          else None
      )
      evidence_parts = []
      if stac_scale is not None or stac_offset is not None:
        evidence_parts.append(f"stac_raster_bands(scale={stac_scale},offset={stac_offset})")
      if tiff_scale is not None or tiff_offset is not None:
        evidence_parts.append(f"tiff_tags(scale={tiff_scale},offset={tiff_offset})")
      if not evidence_parts:
        evidence_parts.append("no_explicit_scale_offset_tags")

      rel_local = (
          output_path.relative_to(run_root).as_posix()
          if output_path.is_relative_to(run_root)
          else output_path.as_posix()
      )
      size_bytes = int(output_path.stat().st_size)
      logger.info(
          "  %s[P03] Saved %s (%dx%d, %.2f MB, %.1fs)",
          log_prefix,
          asset_key,
          int(data.shape[0]),
          int(data.shape[1]),
          size_bytes / (1024 * 1024),
          time.perf_counter() - t_asset,
      )
      return RawAssetRecord(
          asset_key=asset_key,
          band_code=band_code,
          href_clean=strip_url_credentials(href),
          local_path=rel_local,
          native_gsd_m=native_gsd,
          source_dtype=str(src_dtype),
          source_nbits=source_nbits,
          source_nodata=src_nodata,
          source_scale=tiff_scale,
          source_offset=tiff_offset,
          stac_scale=stac_scale,
          stac_offset=stac_offset,
          encoding_evidence=";".join(evidence_parts),
          source_window=[int(win.col_off), int(win.row_off), int(win.width), int(win.height)],
          source_transform=[
              float(win_transform.a),
              float(win_transform.b),
              float(win_transform.c),
              float(win_transform.d),
              float(win_transform.e),
              float(win_transform.f),
          ],
          source_crs=src_crs_str,
          source_shape=[int(data.shape[0]), int(data.shape[1])],
          native_invalid_count=native_invalid,
          native_pixel_count=int(data.size),
          native_dn_min=dn_min,
          native_dn_max=dn_max,
          sha256=sha256_file(output_path),
          bytes_size=size_bytes,
          read_mode=read_mode,
      )
    except Exception as exc:  # pylint: disable=broad-except
      last_err = exc
      if _is_permanent_http_error(exc) or attempt + 1 >= max_attempts:
        break
      wait_s = _retry_delay_seconds(attempt, exc, default_wait_s=retry_wait_s)
      logger.warning(
          "  %s[P03] Connection/read failed for %s (attempt %d/%d): %s; waiting %.0fs before retry...",
          log_prefix,
          asset_key,
          attempt + 1,
          max_attempts,
          exc,
          wait_s,
      )
      time.sleep(wait_s)
  raise RuntimeError(f"DOWNLOAD_FAILED: asset '{asset_key}' failed: {last_err}")


def _native_valid_stats(
    arr: np.ndarray,
    mask: np.ndarray,
    nodata: Any,
) -> tuple[int, float | None, float | None]:
  """Returns `(native_invalid_count, valid_min, valid_max)` on native pixels."""
  valid = (mask > 0)
  if np.issubdtype(arr.dtype, np.floating):
    valid &= np.isfinite(arr)
  if nodata is not None:
    if isinstance(nodata, float) and math.isnan(nodata):
      if np.issubdtype(arr.dtype, np.floating):
        valid &= ~np.isnan(arr)
    else:
      valid &= arr != nodata
  valid_count = int(np.count_nonzero(valid))
  invalid_count = int(arr.size - valid_count)
  if valid_count == 0:
    return invalid_count, None, None
  vals = arr[valid]
  return invalid_count, float(np.min(vals)), float(np.max(vals))
