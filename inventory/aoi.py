"""AOI candidate extraction from complementary vector and raster sources.

Implements the spatial domain of interest:
    I = (P U M_2023) ∩ B
where P denotes candidate mining processes, M_2023 denotes 2023 mapped mining
surfaces, and B denotes the IBGE Amazon boundary. Queries are executed
independently per source with strict positive-area intersection semantics,
preserving unclipped square 3,840 m AOIs on the virtual quadtree grid.
"""

from __future__ import annotations

import logging
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
from pyproj import Transformer
from rasterio.features import shapes
from shapely import make_valid, segmentize
from shapely.geometry import box, shape as shapely_shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import transform as shapely_transform
from shapely.ops import unary_union
from shapely.prepared import prep

from inventory.grid import VirtualQuadtreeGrid
from inventory.processes import (
    SELECTION_STATUS_CANDIDATE,
    ensure_valid_polygonal,
    read_vector_source,
)

logger = logging.getLogger(__name__)

SOURCE_TYPE_BOTH = "both"
SOURCE_TYPE_MAPPED_SURFACE = "mapped_surface"
SOURCE_TYPE_PROCESS = "process"
VALID_SOURCE_TYPES = frozenset({
    SOURCE_TYPE_BOTH,
    SOURCE_TYPE_MAPPED_SURFACE,
    SOURCE_TYPE_PROCESS,
})

AOI_OUTPUT_COLUMNS = (
    "aoi_id",
    "row",
    "col",
    "source_type",
    "selection_status",
    "exclusion_reason",
    "geometry",
)


def load_biome_boundary(path: str | Path, target_crs: str) -> BaseGeometry:
  """Loads, validates, reprojects, and unions the IBGE biome boundary.

  Args:
    path: Path to the IBGE biome vector file (`.gpkg`, `.shp`, or `.zip`).
    target_crs: Target projected CRS identifier (e.g., `"EPSG:10857"`).

  Returns:
    Valid unified polygonal geometry in `target_crs`.

  Raises:
    ValueError: If the boundary file has no CRS or contains no valid polygons.
  """
  biome_gdf = read_vector_source(path)
  if biome_gdf.crs is None:
    raise ValueError(f"Biome boundary file has no CRS defined: {path}")

  valid_geoms = [ensure_valid_polygonal(g) for g in biome_gdf.geometry]
  biome_gdf = biome_gdf.set_geometry(valid_geoms, crs=biome_gdf.crs).to_crs(
      target_crs
  )
  unified = ensure_valid_polygonal(unary_union(biome_gdf.geometry.tolist()))
  logger.info(
      "Loaded biome boundary from %s in %s (area=%.2f km^2).",
      path,
      target_crs,
      unified.area / 1_000_000.0,
  )
  return unified


def _add_positive_area_cells(
    geometry: BaseGeometry,
    grid: VirtualQuadtreeGrid,
    selected_cells: set[tuple[int, int]],
) -> None:
  """Adds all grid cells having strictly positive-area intersection with `geometry`.

  Edge-only or vertex-only contacts (`intersection.area == 0.0`) are rejected.

  Args:
    geometry: Polygonal geometry in `grid.crs` already restricted to the biome.
    grid: Virtual quadtree grid definition.
    selected_cells: Mutable set updated in-place with `(row, col)` indices.
  """
  if geometry.is_empty or geometry.area <= 0.0:
    return

  minx, miny, maxx, maxy = geometry.bounds
  row_min, row_max, col_min, col_max = grid.bounds_to_cell_range(
      minx, miny, maxx, maxy
  )

  # Fast path: geometry bounds lie within a single cell.
  if row_min == row_max and col_min == col_max:
    cell_key = (row_min, col_min)
    if cell_key in selected_cells:
      return
    c_xmin, c_ymin, c_xmax, c_ymax = grid.cell_bounds(row_min, col_min)
    if minx >= c_xmin and maxx <= c_xmax and miny >= c_ymin and maxy <= c_ymax:
      selected_cells.add(cell_key)
      return

  prepared_geom = prep(geometry)
  for row in range(row_min, row_max + 1):
    for col in range(col_min, col_max + 1):
      cell_key = (row, col)
      if cell_key in selected_cells:
        continue
      cell_poly = grid.cell_geometry(row, col)
      if not prepared_geom.intersects(cell_poly):
        continue
      if geometry.intersection(cell_poly).area > 0.0:
        selected_cells.add(cell_key)


def extract_process_cells(
    processes_gdf: gpd.GeoDataFrame,
    biome_geom: BaseGeometry,
    grid: VirtualQuadtreeGrid,
) -> set[tuple[int, int]]:
  """Finds all final grid cells with positive-area intersection with P ∩ B.

  Only processes with `selection_status == "candidate"` are queried; excluded
  fluvial processes are ignored.

  Args:
    processes_gdf: Consolidated processes GeoDataFrame in `grid.crs`.
    biome_geom: Unified biome boundary geometry in `grid.crs`.
    grid: Virtual quadtree grid specification.

  Returns:
    Set of `(row, col)` grid cell indices intersecting candidate processes
    inside the biome with positive area.
  """
  if processes_gdf.crs is None:
    raise ValueError("processes_gdf must have a valid CRS.")

  if str(processes_gdf.crs) != grid.crs:
    processes_gdf = processes_gdf.to_crs(grid.crs)

  candidates = processes_gdf[
      processes_gdf["selection_status"] == SELECTION_STATUS_CANDIDATE
  ]
  prepared_biome = prep(biome_geom)
  selected_cells: set[tuple[int, int]] = set()

  for geom in candidates.geometry:
    if geom is None or geom.is_empty:
      continue
    if not prepared_biome.intersects(geom):
      continue
    if prepared_biome.contains(geom):
      clipped = geom
    else:
      clipped = geom.intersection(biome_geom)
    if clipped.is_empty or clipped.area <= 0.0:
      continue
    _add_positive_area_cells(clipped, grid, selected_cells)

  logger.info(
      "Selected %d unique grid cells from %d candidate mining processes.",
      len(selected_cells),
      len(candidates),
  )
  return selected_cells


def extract_mining_raster_cells(
    raster_path: str | Path,
    biome_geom_target: BaseGeometry,
    grid: VirtualQuadtreeGrid,
) -> set[tuple[int, int]]:
  """Finds all final grid cells with positive-area intersection with M_2023 ∩ B.

  Processes the annual mining raster block-by-block without materializing or
  vectorizing the entire dataset in memory.

  Args:
    raster_path: Path to the 2023 mining surface GeoTIFF.
    biome_geom_target: Unified biome boundary geometry in `grid.crs`.
    grid: Virtual quadtree grid specification.

  Returns:
    Set of `(row, col)` grid cell indices intersecting mapped mining surfaces
    inside the biome with positive area.

  Raises:
    FileNotFoundError: If `raster_path` does not exist.
    ValueError: If the raster has no CRS defined.
  """
  resolved = Path(raster_path).expanduser().resolve()
  if not resolved.is_file():
    raise FileNotFoundError(f"Mining raster not found: {resolved}")

  selected_cells: set[tuple[int, int]] = set()
  prepared_biome_target = prep(biome_geom_target)
  non_empty_blocks = 0
  total_blocks = 0

  with rasterio.open(resolved) as src:
    if src.crs is None:
      raise ValueError(f"Mining raster has no CRS defined: {resolved}")

    to_target = Transformer.from_crs(
        src.crs, grid.crs, always_xy=True
    ).transform
    to_src = Transformer.from_crs(
        grid.crs, src.crs, always_xy=True
    ).transform

    biome_geom_src = shapely_transform(to_src, biome_geom_target)
    if not biome_geom_src.is_valid:
      biome_geom_src = make_valid(biome_geom_src)
    prepared_biome_src = prep(biome_geom_src)

    nodata = src.nodata

    for (block_row, block_col), window in src.block_windows(1):
      total_blocks += 1

      # Skip sparse/unallocated GeoTIFF tiles without decompressing pixels.
      block_byte_size = src.get_tag_item(
          f"BLOCK_SIZE_{block_col}_{block_row}", "TIFF"
      )
      if block_byte_size == "0":
        continue

      win_bounds = rasterio.windows.bounds(window, src.transform)
      win_box_src = box(*win_bounds)
      if not prepared_biome_src.intersects(win_box_src):
        continue

      block_data = src.read(1, window=window)
      if nodata is not None:
        positive_mask = (block_data != nodata) & (block_data > 0)
      else:
        positive_mask = block_data > 0

      if not np.any(positive_mask):
        continue

      non_empty_blocks += 1

      # Densify the block boundary before reprojection to check exact
      # containment inside the biome in the target equal-area projection.
      block_span = max(
          win_bounds[2] - win_bounds[0], win_bounds[3] - win_bounds[1]
      )
      densified_box_src = segmentize(win_box_src, max_segment_length=block_span / 8.0)
      win_poly_target = shapely_transform(to_target, densified_box_src)
      block_fully_inside_biome = prepared_biome_target.contains(win_poly_target)

      win_transform = src.window_transform(window)
      mask_uint8 = positive_mask.astype(np.uint8)

      for geom_dict, _ in shapes(
          mask_uint8, mask=positive_mask, transform=win_transform
      ):
        poly_target = shapely_transform(to_target, shapely_shape(geom_dict))
        if not poly_target.is_valid:
          poly_target = make_valid(poly_target)

        if block_fully_inside_biome:
          clipped = poly_target
        else:
          if not prepared_biome_target.intersects(poly_target):
            continue
          if prepared_biome_target.contains(poly_target):
            clipped = poly_target
          else:
            clipped = poly_target.intersection(biome_geom_target)

        if clipped.is_empty or clipped.area <= 0.0:
          continue
        _add_positive_area_cells(clipped, grid, selected_cells)

  logger.info(
      "Selected %d unique grid cells from %d/%d non-empty blocks in %s.",
      len(selected_cells),
      non_empty_blocks,
      total_blocks,
      resolved.name,
  )
  return selected_cells


def classify_source_type(
    in_processes: bool,
    in_mapped_surface: bool,
) -> str:
  """Classifies AOI provenance from complementary source membership.

  Args:
    in_processes: True if cell intersects candidate processes inside the biome.
    in_mapped_surface: True if cell intersects 2023 mapped mining surfaces
      inside the biome.

  Returns:
    One of `"both"`, `"mapped_surface"`, or `"process"`.

  Raises:
    ValueError: If neither source intersects the cell.
  """
  if in_processes and in_mapped_surface:
    return SOURCE_TYPE_BOTH
  if in_mapped_surface:
    return SOURCE_TYPE_MAPPED_SURFACE
  if in_processes:
    return SOURCE_TYPE_PROCESS
  raise ValueError("AOI cell must intersect at least one source of interest.")


def build_aoi_candidates(
    process_cells: set[tuple[int, int]],
    mapped_surface_cells: set[tuple[int, int]],
    grid: VirtualQuadtreeGrid,
) -> gpd.GeoDataFrame:
  """Consolidates, deduplicates, and formats the `aoi_candidates` layer.

  Args:
    process_cells: Set of `(row, col)` cells intersecting P ∩ B.
    mapped_surface_cells: Set of `(row, col)` cells intersecting M_2023 ∩ B.
    grid: Virtual quadtree grid specification.

  Returns:
    GeoDataFrame in `grid.crs` matching the `aoi_candidates` schema, sorted
    deterministically by `(row, col)`.
  """
  all_cells = sorted(process_cells | mapped_surface_cells)
  records: list[dict[str, object]] = []

  for row, col in all_cells:
    source_type = classify_source_type(
        in_processes=(row, col) in process_cells,
        in_mapped_surface=(row, col) in mapped_surface_cells,
    )
    records.append({
        "aoi_id": grid.format_aoi_id(row, col),
        "row": int(row),
        "col": int(col),
        "source_type": source_type,
        "selection_status": SELECTION_STATUS_CANDIDATE,
        "exclusion_reason": None,
        "geometry": grid.cell_geometry(row, col),
    })

  aoi_gdf = gpd.GeoDataFrame(
      records,
      columns=list(AOI_OUTPUT_COLUMNS),
      geometry="geometry",
      crs=grid.crs,
  )

  counts = aoi_gdf["source_type"].value_counts().to_dict() if len(aoi_gdf) else {}
  logger.info(
      "Built %d unique AOI candidates (both=%d, mapped_surface=%d, process=%d).",
      len(aoi_gdf),
      counts.get(SOURCE_TYPE_BOTH, 0),
      counts.get(SOURCE_TYPE_MAPPED_SURFACE, 0),
      counts.get(SOURCE_TYPE_PROCESS, 0),
  )
  return aoi_gdf
