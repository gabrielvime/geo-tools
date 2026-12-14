"""Geospatial source file inspector and directory browser for the Inventory Hub.

Reads vector datasets (`.shp`, `.zip`, `.gpkg`, `.geojson`, `.csv`) and raster
datasets (`.tif`, `.tiff`) to expose CRS, geometry types, feature counts,
bounding boxes, column metadata statistics, and sample rows without modifying
the source files.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import geopandas as gpd
import pandas as pd
import pyogrio
import rasterio
from pyproj import Transformer

VECTOR_EXTENSIONS = frozenset({".shp", ".zip", ".gpkg", ".geojson", ".json", ".fgb", ".csv"})
RASTER_EXTENSIONS = frozenset({".tif", ".tiff", ".vrt"})
BROWSE_EXTENSIONS = VECTOR_EXTENSIONS | RASTER_EXTENSIONS | frozenset({".txt", ".yaml", ".yml"})


def _to_json_safe(value: Any) -> Any:
  """Converts numpy/pandas scalars to strict JSON-compatible Python types."""
  if value is None:
    return None
  if isinstance(value, float):
    if math.isnan(value) or math.isinf(value):
      return None
    return value
  if pd.isna(value):
    return None
  if hasattr(value, "item"):
    try:
      val = value.item()
      if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
        return None
      return val
    except Exception:  # pylint: disable=broad-except
      pass
  if isinstance(value, (bool, int, str)):
    return value
  return str(value)


def detect_source_kind(path: Path) -> str:
  """Infers `'raster'` or `'vector'` from file extension."""
  ext = path.suffix.lower()
  if ext in RASTER_EXTENSIONS:
    return "raster"
  return "vector"


def read_generic_vector(
    path: str | Path,
    *,
    layer: str | None = None,
    encoding: str | None = None,
    lon_col: str | None = None,
    lat_col: str | None = None,
) -> gpd.GeoDataFrame:
  """Reads a vector dataset from shapefile, zip, GeoPackage, GeoJSON, or CSV.

  Args:
    path: Source vector file path.
    layer: Optional layer name (for multi-layer GeoPackages).
    encoding: Optional text encoding override.
    lon_col: Optional longitude column name when loading CSV points.
    lat_col: Optional latitude column name when loading CSV points.

  Returns:
    Loaded GeoDataFrame.
  """
  resolved = Path(path).expanduser().resolve()
  if not resolved.is_file():
    raise FileNotFoundError(f"Source file not found: {resolved}")

  ext = resolved.suffix.lower()
  if ext == ".csv":
    df = pd.read_csv(resolved, encoding=encoding or "utf-8")
    lon_candidates = [lon_col] if lon_col else ["lon", "longitude", "lng", "x", "LONGITUDE", "LON"]
    lat_candidates = [lat_col] if lat_col else ["lat", "latitude", "y", "LATITUDE", "LAT"]
    found_lon = next((c for c in lon_candidates if c and c in df.columns), None)
    found_lat = next((c for c in lat_candidates if c and c in df.columns), None)
    if not found_lon or not found_lat:
      raise ValueError(
          f"CSV {resolved.name} requires longitude/latitude columns; found {list(df.columns)}."
      )
    geoms = gpd.points_from_xy(df[found_lon], df[found_lat])
    return gpd.GeoDataFrame(df, geometry=geoms, crs="EPSG:4326")

  source_uri = f"zip://{resolved}" if ext == ".zip" else resolved
  kwargs: dict[str, Any] = {}
  if layer:
    kwargs["layer"] = layer
  if encoding:
    kwargs["encoding"] = encoding
  return gpd.read_file(source_uri, **kwargs)


def _transform_bounds_to_wgs84(
    bounds: tuple[float, float, float, float],
    src_crs: Any,
) -> list[float] | None:
  """Transforms `(minx, miny, maxx, maxy)` into WGS 84 degrees if possible."""
  if src_crs is None:
    return None
  try:
    transformer = Transformer.from_crs(src_crs, "EPSG:4326", always_xy=True)
    xs, ys = transformer.transform(
        [bounds[0], bounds[2], bounds[0], bounds[2]],
        [bounds[1], bounds[1], bounds[3], bounds[3]],
    )
    vals = [float(min(xs)), float(min(ys)), float(max(xs)), float(max(ys))]
    if any(math.isnan(v) or math.isinf(v) for v in vals):
      return None
    return [round(v, 6) for v in vals]
  except Exception:  # pylint: disable=broad-except
    return None


def inspect_source_file(
    path: str | Path,
    *,
    layer: str | None = None,
    encoding: str | None = None,
    sample_limit: int = 8,
) -> dict[str, Any]:
  """Inspects a vector or raster file and returns metadata and sample records.

  Args:
    path: Path to the geospatial file.
    layer: Optional layer name for multi-layer GeoPackages.
    encoding: Optional text encoding override.
    sample_limit: Maximum number of sample rows/values returned.

  Returns:
    JSON-serializable dictionary describing CRS, geometry types, bounds,
    feature count, columns, and sample rows.
  """
  resolved = Path(path).expanduser().resolve()
  if not resolved.is_file():
    raise FileNotFoundError(f"Source file not found: {resolved}")

  kind = detect_source_kind(resolved)
  if kind == "raster":
    with rasterio.open(resolved) as src:
      bounds = tuple(float(v) for v in src.bounds)
      return {
          "path": str(resolved),
          "name": resolved.name,
          "kind": "raster",
          "format": str(src.driver),
          "layers": [],
          "crs": str(src.crs) if src.crs else None,
          "geometry_types": ["Raster"],
          "feature_count": int(src.width * src.height),
          "width": int(src.width),
          "height": int(src.height),
          "band_count": int(src.count),
          "dtypes": [str(d) for d in src.dtypes],
          "nodata": _to_json_safe(src.nodata),
          "resolution": [float(src.res[0]), float(src.res[1])],
          "bounds_native": [round(v, 4) for v in bounds],
          "bounds_wgs84": _transform_bounds_to_wgs84(bounds, src.crs),
          "columns": [],
          "sample_rows": [],
      }

  layers: list[str] = []
  if resolved.suffix.lower() == ".gpkg":
    try:
      layers = [str(row[0]) for row in pyogrio.list_layers(resolved)]
    except Exception:  # pylint: disable=broad-except
      layers = []

  chosen_layer = layer or (layers[0] if layers else None)
  gdf = read_generic_vector(resolved, layer=chosen_layer, encoding=encoding)
  geom_col = gdf.geometry.name if gdf.geometry is not None else "geometry"
  attr_cols = [c for c in gdf.columns if c != geom_col]

  geom_types = sorted({str(t) for t in gdf.geometry.geom_type.dropna().unique().tolist()})
  bounds_native = (
      [round(float(v), 4) for v in gdf.total_bounds] if len(gdf) > 0 else None
  )
  bounds_wgs84 = (
      _transform_bounds_to_wgs84(tuple(gdf.total_bounds), gdf.crs)
      if len(gdf) > 0
      else None
  )

  columns_info: list[dict[str, Any]] = []
  for col in attr_cols:
    series = gdf[col]
    null_count = int(series.isna().sum())
    non_null = series.dropna()
    unique_vals = non_null.unique().tolist()
    sample_vals = [_to_json_safe(v) for v in unique_vals[:6]]
    columns_info.append({
        "name": str(col),
        "dtype": str(series.dtype),
        "null_count": null_count,
        "non_null_count": int(len(non_null)),
        "unique_count": int(len(unique_vals)),
        "sample_values": sample_vals,
    })

  sample_rows: list[dict[str, Any]] = []
  preview_df = gdf[attr_cols].head(sample_limit)
  for _, row in preview_df.iterrows():
    sample_rows.append({str(c): _to_json_safe(row[c]) for c in attr_cols})

  return {
      "path": str(resolved),
      "name": resolved.name,
      "kind": "vector",
      "format": resolved.suffix.lstrip(".").upper(),
      "layers": layers,
      "active_layer": chosen_layer,
      "crs": str(gdf.crs) if gdf.crs else None,
      "geometry_types": geom_types,
      "feature_count": int(len(gdf)),
      "bounds_native": bounds_native,
      "bounds_wgs84": bounds_wgs84,
      "columns": columns_info,
      "sample_rows": sample_rows,
  }


def list_directory_sources(directory: str | Path) -> dict[str, Any]:
  """Lists subdirectories and geospatial files in `directory` for the Hub UI."""
  target = Path(directory).expanduser().resolve()
  if not target.is_dir():
    raise FileNotFoundError(f"Directory not found: {target}")

  dirs: list[dict[str, str]] = []
  files: list[dict[str, Any]] = []
  for entry in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
    if entry.name.startswith("."):
      continue
    if entry.is_dir():
      dirs.append({"name": entry.name, "path": str(entry)})
    elif entry.is_file() and entry.suffix.lower() in BROWSE_EXTENSIONS:
      size_kb = round(entry.stat().st_size / 1024.0, 1)
      files.append({
          "name": entry.name,
          "path": str(entry),
          "ext": entry.suffix.lower(),
          "kind": detect_source_kind(entry),
          "size_kb": size_kb,
      })

  return {
      "directory": str(target),
      "parent": str(target.parent) if target.parent != target else None,
      "directories": dirs,
      "files": files,
  }
