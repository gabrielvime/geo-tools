"""Resilient GDAL HTTP settings and temporary scene-level cache for CBERS-4A.

INPE/BDC CBERS-4A L4 GeoTIFFs are stored as stripped (non-COG) rasters and
enforce strict rate limits (HTTP 429) on concurrent range requests. Because many
AOIs share the same CBERS scene (e.g., 800 AOIs across 129 STAC items), staging
each scene once via polite sequential HTTP streams, cropping all AOIs locally in
parallel, and deleting the temporary scene folder immediately afterwards cuts
INPE HTTP requests by >100x while keeping peak temporary disk usage bounded to
a single scene.
"""

from __future__ import annotations

import concurrent.futures
import logging
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any

import rasterio
import requests

logger = logging.getLogger(__name__)

# GDAL /vsicurl/ environment with large 16 MB chunks, consecutive range merging,
# shared 256 MB VSI RAM cache, and HTTP 429 / 5xx retry & backoff.
GDAL_RESILIENT_ENV: dict[str, str] = {
    "GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR",
    "CPL_VSIL_CURL_ALLOWED_EXTENSIONS": ".tif,.tiff,.TIF,.TIFF",
    "CPL_VSIL_CURL_CHUNK_SIZE": "16777216",
    "GDAL_HTTP_MERGE_CONSECUTIVE_RANGES": "YES",
    "GDAL_HTTP_MULTIRANGE": "YES",
    "GDAL_HTTP_CONNECTTIMEOUT": "30",
    "GDAL_HTTP_TIMEOUT": "180",
    "GDAL_HTTP_MAX_RETRY": "6",
    "GDAL_HTTP_RETRY_DELAY": "10",
    "GDAL_HTTP_RETRY_CODES": "429,500,502,503,504",
    "VSI_CACHE": "TRUE",
    "VSI_CACHE_SIZE": "268435456",
}


def _is_local_path(href: str) -> bool:
  """Returns True when `href` points to a local filesystem path rather than HTTP(S)."""
  lower = str(href).strip().lower()
  return not (lower.startswith("http://") or lower.startswith("https://"))


def _verify_raster_readable(path: Path) -> bool:
  """Quickly verifies that a downloaded GeoTIFF opens cleanly with rasterio."""
  if not path.is_file() or path.stat().st_size == 0:
    return False
  try:
    with rasterio.open(path) as src:
      return src.count >= 1 and src.width > 0 and src.height > 0
  except Exception:  # pylint: disable=broad-except
    return False


def download_file_with_retry(
    href: str,
    dst_path: Path,
    *,
    max_attempts: int = 5,
    timeout_s: float = 300.0,
    retry_wait_s: float = 60.0,
    chunk_bytes: int = 1024 * 1024,
    label: str = "",
) -> Path:
  """Streams a remote GeoTIFF atomically to `dst_path` with HTTP 429/5xx backoff.

  If `href` is already a local path, returns `Path(href)` directly without copy.
  If `dst_path` already exists and opens cleanly, reuses it immediately.
  """
  if _is_local_path(href):
    return Path(href)

  if _verify_raster_readable(dst_path):
    size_mb = dst_path.stat().st_size / (1024 * 1024)
    logger.info("  [SCENE-CACHE] Reused cached %s (%.1f MB)", label or dst_path.name, size_mb)
    return dst_path

  dst_path.parent.mkdir(parents=True, exist_ok=True)
  last_err: Exception | None = None

  for attempt in range(max_attempts):
    tmp_path = dst_path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.part")
    t0 = time.perf_counter()
    try:
      logger.info(
          "  [SCENE-CACHE] Downloading %s (attempt %d/%d)...",
          label or dst_path.name,
          attempt + 1,
          max_attempts,
      )
      with requests.get(href, stream=True, timeout=(30.0, timeout_s)) as resp:
        if resp.status_code in (429, 500, 502, 503, 504):
          retry_after = resp.headers.get("Retry-After")
          wait_s = retry_wait_s
          if retry_after is not None:
            try:
              wait_s = max(retry_wait_s, float(retry_after))
            except ValueError:
              pass
          raise _RetryableHttpError(
              f"HTTP {resp.status_code} for {label or dst_path.name}",
              wait_s=wait_s,
          )
        resp.raise_for_status()

        expected_len = resp.headers.get("Content-Length")
        expected_bytes = int(expected_len) if expected_len and expected_len.isdigit() else None
        written = 0
        with tmp_path.open("wb") as handle:
          for chunk in resp.iter_content(chunk_size=chunk_bytes):
            if chunk:
              handle.write(chunk)
              written += len(chunk)

        if expected_bytes is not None and written != expected_bytes:
          raise IOError(
              f"Incomplete download for {label or dst_path.name}: "
              f"got {written} bytes, expected {expected_bytes}."
          )

      if not _verify_raster_readable(tmp_path):
        raise ValueError(f"Downloaded file unreadable as GeoTIFF: {label or dst_path.name}")

      tmp_path.replace(dst_path)
      elapsed = time.perf_counter() - t0
      size_mb = dst_path.stat().st_size / (1024 * 1024)
      speed_mb_s = size_mb / max(elapsed, 1e-3)
      logger.info(
          "  [SCENE-CACHE] Ready %s (%.1f MB in %.1fs, %.1f MB/s)",
          label or dst_path.name,
          size_mb,
          elapsed,
          speed_mb_s,
      )
      return dst_path
    except Exception as exc:  # pylint: disable=broad-except
      if tmp_path.exists():
        try:
          tmp_path.unlink()
        except OSError:
          pass
      last_err = exc
      if attempt + 1 >= max_attempts:
        break
      wait_s = getattr(exc, "wait_s", retry_wait_s)
      logger.warning(
          "  [SCENE-CACHE] Download failed for %s (attempt %d/%d): %s; waiting %.0fs...",
          label or dst_path.name,
          attempt + 1,
          max_attempts,
          exc,
          wait_s,
      )
      time.sleep(wait_s)

  raise RuntimeError(
      f"SCENE_CACHE_DOWNLOAD_FAILED for {label or dst_path.name}: {last_err}"
  )


class _RetryableHttpError(RuntimeError):
  """Internal exception carrying the recommended retry delay for HTTP 429/5xx."""

  def __init__(self, message: str, *, wait_s: float = 60.0) -> None:
    super().__init__(message)
    self.wait_s = float(wait_s)


class SceneCacheManager:
  """Manages temporary on-disk staging and cleanup of shared STAC scene GeoTIFFs."""

  def __init__(self, run_dir: Path, *, max_concurrent_downloads: int = 2) -> None:
    self.cache_root = run_dir / "_scene_cache"
    self.max_concurrent_downloads = max(1, int(max_concurrent_downloads))
    self._lock = threading.Lock()
    self._staged: dict[str, dict[str, Path]] = {}

  def stage_scene(
      self,
      *,
      stac_item_id: str,
      assets_map: dict[str, dict[str, Any]],
      asset_keys: list[str],
      aoi_count: int = 1,
      max_attempts: int = 5,
      retry_wait_s: float = 60.0,
      stagger_s: float = 0.5,
  ) -> dict[str, Path]:
    """Downloads all requested bands of one scene with polite concurrency."""
    scene_dir = self.cache_root / stac_item_id
    scene_dir.mkdir(parents=True, exist_ok=True)
    logger.info(
        "[SCENE-CACHE] Staging %s (%d bands for %d AOIs, download_workers=%d)...",
        stac_item_id,
        len(asset_keys),
        aoi_count,
        self.max_concurrent_downloads,
    )

    t0 = time.perf_counter()
    results: dict[str, Path] = {}

    def _fetch_one(idx: int, stac_key: str) -> tuple[str, Path]:
      if idx > 0 and stagger_s > 0.0:
        time.sleep(min(stagger_s * idx, 2.0))
      href = str(assets_map[stac_key]["href"])
      dst = scene_dir / f"{stac_key}.tif"
      local_path = download_file_with_retry(
          href,
          dst,
          max_attempts=max_attempts,
          retry_wait_s=retry_wait_s,
          label=f"{stac_item_id}/{stac_key}",
      )
      return stac_key, local_path

    if self.max_concurrent_downloads == 1 or len(asset_keys) <= 1:
      for idx, skey in enumerate(asset_keys):
        k, p = _fetch_one(idx, skey)
        results[k] = p
    else:
      with concurrent.futures.ThreadPoolExecutor(
          max_workers=self.max_concurrent_downloads
      ) as pool:
        futs = [
            pool.submit(_fetch_one, idx, skey)
            for idx, skey in enumerate(asset_keys)
        ]
        for fut in concurrent.futures.as_completed(futs):
          k, p = fut.result()
          results[k] = p

    with self._lock:
      self._staged[stac_item_id] = dict(results)

    logger.info(
        "[SCENE-CACHE] Staged %s complete (%d bands in %.1fs).",
        stac_item_id,
        len(results),
        time.perf_counter() - t0,
    )
    return results

  def get_scene_assets(self, stac_item_id: str) -> dict[str, Path] | None:
    """Returns `{stac_key: local_path}` if `stac_item_id` is currently staged."""
    with self._lock:
      entry = self._staged.get(stac_item_id)
      return dict(entry) if entry is not None else None

  def release_scene(self, stac_item_id: str) -> None:
    """Deletes temporary cached files for `stac_item_id` after all its AOIs finish."""
    with self._lock:
      self._staged.pop(stac_item_id, None)
    scene_dir = self.cache_root / stac_item_id
    if scene_dir.exists():
      try:
        shutil.rmtree(scene_dir)
        logger.info("[SCENE-CACHE] Cleaned up temporary cache for %s.", stac_item_id)
      except OSError as exc:
        logger.warning(
            "[SCENE-CACHE] Failed to remove temporary cache %s: %s", scene_dir, exc
        )
