"""Rate-limited, cache-aware XYZ/Quadkey tile downloader and AOI reprojector."""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import mercantile
import numpy as np
import rasterio
import requests
from PIL import Image
from rasterio.crs import CRS
from rasterio.enums import Resampling
from rasterio.transform import from_bounds
from rasterio.warp import reproject, transform_bounds

from webtiles.config import WebTileProviderConfig
from webtiles.providers import TileProviderSpec, build_tile_url, compute_auto_zoom

logger = logging.getLogger(__name__)

RESAMPLING_MAP: dict[str, Resampling] = {
    "bilinear": Resampling.bilinear,
    "cubic": Resampling.cubic,
    "lanczos": Resampling.lanczos,
    "nearest": Resampling.nearest,
}


class ProviderRateLimiter:
  """Thread-safe token-spacing rate limiter with optional periodic batch pause."""

  def __init__(
      self,
      requests_per_second: float,
      *,
      pause_every_n: int = 0,
      pause_seconds: float = 0.0,
  ) -> None:
    self._min_interval = (1.0 / float(requests_per_second)) if requests_per_second > 0 else 0.0
    self._pause_every_n = max(0, int(pause_every_n))
    self._pause_seconds = max(0.0, float(pause_seconds))
    self._lock = threading.Lock()
    self._next_allowed = 0.0
    self._count = 0

  def acquire(self) -> None:
    sleep_s = 0.0
    with self._lock:
      now = time.monotonic()
      if self._pause_every_n > 0 and self._count > 0 and (self._count % self._pause_every_n) == 0:
        self._next_allowed = max(self._next_allowed, now) + self._pause_seconds
      wait = max(0.0, self._next_allowed - now)
      self._next_allowed = max(now, self._next_allowed) + self._min_interval
      self._count += 1
      sleep_s = wait
    if sleep_s > 0.0:
      time.sleep(sleep_s)


@dataclass(frozen=True)
class TileMosaicResult:
  """Result of fetching, stitching, and warping web tiles for one AOI."""

  rgb_chw_u8: np.ndarray  # shape (3, H, W), uint8
  nodata_hw: np.ndarray  # shape (H, W), bool (True = missing/failed tile)
  zoom_used: int
  tiles_total: int
  tiles_fetched: int
  tiles_cached: int
  tiles_failed: int
  nodata_fraction: float
  elapsed_s: float


def _cache_tile_path(cache_dir: Path, spec: TileProviderSpec, z: int, x: int, y: int) -> Path:
  return cache_dir / spec.provider_id / spec.style / str(z) / str(x) / f"{y}.img"


def fetch_single_tile(
    spec: TileProviderSpec,
    x: int,
    y: int,
    z: int,
    *,
    session: requests.Session,
    rate_limiter: ProviderRateLimiter,
    api_key: str | None = None,
    cache_dir: Path | None = None,
    max_retries: int = 4,
    timeout_s: float = 30.0,
    retry_wait_s: float = 5.0,
) -> tuple[Image.Image | None, bool]:
  """Fetches one RGB tile, returning `(PIL.Image | None, from_cache)`."""
  if cache_dir is not None:
    cpath = _cache_tile_path(cache_dir, spec, z, x, y)
    if cpath.is_file():
      try:
        with Image.open(cpath) as im:
          return im.convert("RGB"), True
      except Exception:  # pylint: disable=broad-except
        try:
          cpath.unlink()
        except OSError:
          pass

  url = build_tile_url(spec, x, y, z, api_key=api_key)
  for attempt in range(1, max_retries + 1):
    rate_limiter.acquire()
    try:
      resp = session.get(url, headers=spec.default_headers, timeout=timeout_s)
      if resp.status_code == 200 and resp.content:
        with Image.open(BytesIO(resp.content)) as im:
          rgb = im.convert("RGB")
        if cache_dir is not None:
          cpath = _cache_tile_path(cache_dir, spec, z, x, y)
          cpath.parent.mkdir(parents=True, exist_ok=True)
          tmp = cpath.with_suffix(f".{threading.get_ident()}.tmp")
          tmp.write_bytes(resp.content)
          tmp.replace(cpath)
        return rgb, False
      if resp.status_code in (429, 500, 502, 503, 504):
        retry_after = resp.headers.get("Retry-After")
        wait_s = retry_wait_s * (2 ** (attempt - 1))
        if retry_after:
          try:
            wait_s = max(wait_s, float(retry_after))
          except ValueError:
            pass
        if attempt < max_retries:
          logger.warning(
              "[webtiles] %s tile (%d,%d,%d) HTTP %d (attempt %d/%d); retrying in %.1fs",
              spec.provider_id, z, x, y, resp.status_code, attempt, max_retries, wait_s,
          )
          time.sleep(min(wait_s, 120.0))
          continue
      return None, False
    except requests.RequestException as exc:
      if attempt < max_retries:
        wait_s = min(retry_wait_s * (2 ** (attempt - 1)), 120.0)
        logger.warning(
            "[webtiles] %s tile (%d,%d,%d) error (attempt %d/%d): %s; retrying in %.1fs",
            spec.provider_id, z, x, y, attempt, max_retries, exc, wait_s,
        )
        time.sleep(wait_s)
        continue
      return None, False
  return None, False


def fetch_aoi_mosaic(
    *,
    provider_cfg: WebTileProviderConfig,
    aoi_bounds: tuple[float, float, float, float],
    target_crs: str,
    width_px: int,
    height_px: int,
    resampling: str = "bilinear",
    target_gsd_m: float | None = None,
    tile_workers: int = 4,
    cache_dir: Path | None = None,
    rate_limiter: ProviderRateLimiter | None = None,
    session: requests.Session | None = None,
) -> TileMosaicResult:
  """Downloads XYZ/Quadkey tiles covering `aoi_bounds` and warps to exact target grid."""
  t0 = time.monotonic()
  spec = provider_cfg.to_spec()

  # Project target AOI bounds to WGS84 to enumerate covering Web Mercator tiles.
  west, south, east, north = transform_bounds(
      CRS.from_user_input(target_crs),
      CRS.from_epsg(4326),
      *aoi_bounds,
      densify_pts=21,
  )
  west = max(-180.0, min(180.0, west))
  east = max(-180.0, min(180.0, east))
  south = max(-85.0511, min(85.0511, south))
  north = max(-85.0511, min(85.0511, north))

  if provider_cfg.zoom == "auto":
    center_lat = 0.5 * (south + north)
    gsd = target_gsd_m
    if gsd is None:
      gsd = min(
          abs(aoi_bounds[2] - aoi_bounds[0]) / float(width_px),
          abs(aoi_bounds[3] - aoi_bounds[1]) / float(height_px),
      )
    zoom = compute_auto_zoom(gsd, center_lat, min_zoom=spec.min_zoom, max_zoom=spec.max_zoom)
  else:
    zoom = max(spec.min_zoom, min(spec.max_zoom, int(provider_cfg.zoom)))

  tiles = list(mercantile.tiles(west, south, east, north, zoom))
  if not tiles:
    raise RuntimeError(f"No web tiles intersect AOI bounds {aoi_bounds} at zoom={zoom}.")

  min_x = min(t.x for t in tiles)
  max_x = max(t.x for t in tiles)
  min_y = min(t.y for t in tiles)
  max_y = max(t.y for t in tiles)

  ts = spec.tile_size_px
  nx = max_x - min_x + 1
  ny = max_y - min_y + 1
  mosaic_w = nx * ts
  mosaic_h = ny * ts
  mosaic_rgb = np.zeros((3, mosaic_h, mosaic_w), dtype=np.uint8)
  mosaic_valid = np.zeros((mosaic_h, mosaic_w), dtype=np.uint8)

  limiter = rate_limiter or ProviderRateLimiter(
      provider_cfg.requests_per_second if provider_cfg.requests_per_second is not None else spec.default_rps,
      pause_every_n=provider_cfg.pause_every_n_requests,
      pause_seconds=provider_cfg.pause_seconds,
  )
  own_session = session is None
  http_session = session or requests.Session()
  coords = [(tx, ty) for ty in range(min_y, max_y + 1) for tx in range(min_x, max_x + 1)]

  tiles_fetched = 0
  tiles_cached = 0
  tiles_failed = 0

  try:
    def _worker(tx: int, ty: int) -> tuple[int, int, Image.Image | None, bool]:
      img, cached = fetch_single_tile(
          spec,
          tx,
          ty,
          zoom,
          session=http_session,
          rate_limiter=limiter,
          api_key=provider_cfg.api_key,
          cache_dir=cache_dir,
          max_retries=provider_cfg.max_retries,
          timeout_s=provider_cfg.timeout_s,
          retry_wait_s=provider_cfg.retry_wait_s,
      )
      return tx, ty, img, cached

    max_w = max(1, min(int(tile_workers), len(coords)))
    if max_w == 1:
      results_iter = [_worker(tx, ty) for tx, ty in coords]
    else:
      results_iter = []
      with ThreadPoolExecutor(max_workers=max_w) as pool:
        futs = [pool.submit(_worker, tx, ty) for tx, ty in coords]
        for fut in as_completed(futs):
          results_iter.append(fut.result())

    for tx, ty, tile_img, from_cache in results_iter:
      px = (tx - min_x) * ts
      py = (ty - min_y) * ts
      if tile_img is None:
        tiles_failed += 1
        continue
      if from_cache:
        tiles_cached += 1
      else:
        tiles_fetched += 1
      if tile_img.size != (ts, ts):
        tile_img = tile_img.resize((ts, ts), Image.Resampling.BILINEAR)
      arr_hwc = np.asarray(tile_img, dtype=np.uint8)
      mosaic_rgb[:, py : py + ts, px : px + ts] = np.transpose(arr_hwc, (2, 0, 1))
      mosaic_valid[py : py + ts, px : px + ts] = 1
  finally:
    if own_session:
      http_session.close()

  tl = mercantile.xy_bounds(min_x, min_y, zoom)
  br = mercantile.xy_bounds(max_x, max_y, zoom)
  src_transform = from_bounds(tl.left, br.bottom, br.right, tl.top, mosaic_w, mosaic_h)
  dst_transform = from_bounds(*aoi_bounds, width_px, height_px)
  src_crs = CRS.from_epsg(3857)
  dst_crs = CRS.from_user_input(target_crs)
  resamp_enum = RESAMPLING_MAP.get(resampling, Resampling.bilinear)

  dst_rgb = np.zeros((3, height_px, width_px), dtype=np.uint8)
  for band_idx in range(3):
    reproject(
        source=mosaic_rgb[band_idx],
        destination=dst_rgb[band_idx],
        src_transform=src_transform,
        src_crs=src_crs,
        dst_transform=dst_transform,
        dst_crs=dst_crs,
        resampling=resamp_enum,
    )

  # Warp tile validity footprint conservatively (minimum value across support -> 0 if any missing tile).
  dst_valid = np.zeros((height_px, width_px), dtype=np.uint8)
  reproject(
      source=mosaic_valid,
      destination=dst_valid,
      src_transform=src_transform,
      src_crs=src_crs,
      dst_transform=dst_transform,
      dst_crs=dst_crs,
      resampling=Resampling.nearest,
      src_nodata=None,
      dst_nodata=0,
  )
  nodata_hw = dst_valid == 0
  nodata_fraction = float(np.count_nonzero(nodata_hw)) / float(nodata_hw.size)

  return TileMosaicResult(
      rgb_chw_u8=dst_rgb,
      nodata_hw=nodata_hw,
      zoom_used=zoom,
      tiles_total=len(coords),
      tiles_fetched=tiles_fetched,
      tiles_cached=tiles_cached,
      tiles_failed=tiles_failed,
      nodata_fraction=nodata_fraction,
      elapsed_s=time.monotonic() - t0,
  )
