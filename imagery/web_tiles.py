"""Web-tile mosaic exporter (Google, Bing, OpenStreetMap) built on `geo-tools/webtiles`.

Preserves the legacy `getData(gdf, shapefile_name, source)` entry point for
existing scripts while delegating tile downloading, rate limiting, Bing quadkey
addressing, OpenStreetMap support, and GeoTIFF export to the modular
`webtiles` package.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
from rasterio.transform import from_bounds

import config
from shape import shape_tools
from webtiles.client import fetch_aoi_mosaic
from webtiles.config import WebTileProviderConfig

logger = logging.getLogger(__name__)


def fetch_web_tiles(
    gdf: gpd.GeoDataFrame,
    shapefile_name: str,
    source: str,
    *,
    output_dir: Path | str | None = None,
    zoom: int | str | None = None,
    resolution: int | None = None,
    style: str | None = None,
    draw_polygon: bool | None = None,
    tile_workers: int = 4,
    cache_dir: Path | None = None,
) -> list[Path]:
  """Downloads web-tile GeoTIFF mosaics for `gdf` using Google, Bing, or OSM.

  Args:
    gdf: Input GeoDataFrame (any CRS; projected to EPSG:3857 for subdivision).
    shapefile_name: Output folder / filename prefix.
    source: Provider ID (`'google'`, `'bing'`, `'osm'`, or custom).
    output_dir: Optional explicit output directory (defaults to `config.SOURCES`).
    zoom: Tile zoom level (int or `'auto'`; defaults to `config.ZOOM`).
    resolution: Output square pixel size (defaults to `config.RESOLUTION`).
    style: Optional provider style (e.g. `'satellite'`, `'hybrid'`, `'aerial'`, `'standard'`).
    draw_polygon: Whether to overlay the polygon outline (defaults to `config.DRAW_POLYGON`).
    tile_workers: Concurrent tile HTTP requests per sub-part.
    cache_dir: Optional local disk cache directory for raw tiles.

  Returns:
    List of exported GeoTIFF file paths.
  """
  src_key = str(source).strip().lower()
  if src_key in ("openstreetmap", "open_street_map", "open-street-map"):
    src_key = "osm"

  if output_dir is not None:
    out_path = Path(output_dir)
  else:
    source_entry = config.SOURCES.get(src_key)
    base_dir = source_entry[1] if source_entry else f"{src_key}_imagery"
    out_path = Path(base_dir) / shapefile_name
  out_path.mkdir(parents=True, exist_ok=True)

  gdf_3857 = gdf.to_crs("EPSG:3857") if gdf.crs is not None else gdf.set_crs("EPSG:3857")
  sub_parts = shape_tools.divide(gdf_3857)
  out_res = int(resolution if resolution is not None else config.RESOLUTION)
  use_zoom: int | str = config.ZOOM if zoom is None else zoom
  do_draw = bool(config.DRAW_POLYGON if draw_polygon is None else draw_polygon)

  prov_cfg = WebTileProviderConfig(
      provider_id=src_key,
      style=style,
      zoom=use_zoom,
  )

  exported: list[Path] = []
  for idx, part in enumerate(sub_parts):
    bounds_3857 = tuple(float(v) for v in part.total_bounds)
    mosaic = fetch_aoi_mosaic(
        provider_cfg=prov_cfg,
        aoi_bounds=bounds_3857,
        target_crs="EPSG:3857",
        width_px=out_res,
        height_px=out_res,
        tile_workers=tile_workers,
        cache_dir=cache_dir,
    )
    final_transform = from_bounds(*bounds_3857, out_res, out_res)
    rgb_u8 = mosaic.rgb_chw_u8
    if do_draw:
      hwc = np.transpose(rgb_u8, (1, 2, 0)).copy()
      drawn = shape_tools.draw(
          image=hwc,
          shape=gdf_3857,
          transform=final_transform,
          crs="EPSG:3857",
      )
      rgb_u8 = np.transpose(drawn, (2, 0, 1))

    out_file = out_path / f"{shapefile_name}_part_{idx}_z{mosaic.zoom_used}.tif"
    meta = {
        "driver": "GTiff",
        "height": out_res,
        "width": out_res,
        "count": 3,
        "dtype": "uint8",
        "crs": "EPSG:3857",
        "transform": final_transform,
        "compress": "DEFLATE",
    }
    with rasterio.open(out_file, "w", **meta) as dst:
      dst.write(rgb_u8)
      dst.set_band_description(1, "R")
      dst.set_band_description(2, "G")
      dst.set_band_description(3, "B")
    exported.append(out_file)
    logger.info("Exported %s (%d/%d tiles, failed=%d)", out_file, mosaic.tiles_total, mosaic.tiles_total, mosaic.tiles_failed)

  return exported


def getData(gdf, shapefile_name, source):  # pylint: disable=invalid-name
  """Backward-compatible wrapper around `fetch_web_tiles`."""
  return fetch_web_tiles(gdf, shapefile_name, source)
