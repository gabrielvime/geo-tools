"""Manual negative-point AOI generation, reconciliation, and validation.

Converts manually annotated negative points into square cells on the global
virtual quadtree grid (EPSG:10857, 3,840 x 3,840 m), deduplicates multiple
points falling in the same cell, reconciles overlaps by removing overridden
cells from positive candidates, and validates all spatial invariants.
"""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
from pyproj import CRS
from shapely import STRtree
from shapely.geometry import Point
from shapely.geometry.base import BaseGeometry
from shapely.prepared import prep

from inventory.grid import VirtualQuadtreeGrid
from inventory.processes import (
    SELECTION_STATUS_CANDIDATE,
    VALID_SELECTION_STATUSES,
    read_vector_source,
)
from inventory.validation import (
    InventoryValidationError,
    InventoryValidationReport,
    ValidationCheckResult,
)

logger = logging.getLogger(__name__)

DEFAULT_NEGATIVE_AOI_LAYER = "aoi_negatives"
SOURCE_TYPE_MANUAL_NEGATIVE_POINT = "manual_negative_point"

NEGATIVE_AOI_OUTPUT_COLUMNS = (
    "aoi_id",
    "row",
    "col",
    "source_type",
    "source_point_ids",
    "source_point_count",
    "reclassified_from",
    "selection_status",
    "exclusion_reason",
    "geometry",
)


@dataclass(frozen=True)
class NegativeAoiSummary:
  """Summary metrics produced during negative-point AOI generation."""

  raw_point_count: int
  points_inside_biome: int
  unique_negative_aois: int
  deduplicated_point_count: int
  reclassified_from_positive_count: int


def load_negative_points(
    path: str | Path,
    target_crs: str,
) -> gpd.GeoDataFrame:
  """Loads, validates, and reprojects manually annotated negative points.

  Args:
    path: Path to the negative points vector file (e.g., `negative_points.shp`).
    target_crs: Target projected CRS identifier (e.g., `"EPSG:10857"`).

  Returns:
    Validated Point GeoDataFrame in `target_crs` with an integer/string `id`
    column preserved.

  Raises:
    ValueError: If CRS is missing or any geometry is null, empty, invalid, or
      not a Point.
  """
  points_gdf = read_vector_source(path)
  if points_gdf.crs is None:
    raise ValueError(f"Negative points file has no CRS defined: {path}")

  if (
      points_gdf.geometry.isna().any()
      or points_gdf.geometry.is_empty.any()
      or (~points_gdf.geometry.is_valid).any()
  ):
    raise ValueError(f"Negative points file contains invalid or empty geometries: {path}")

  non_points = [
      geom.geom_type
      for geom in points_gdf.geometry
      if not isinstance(geom, Point)
  ]
  if non_points:
    raise ValueError(
        f"Negative points file must contain only Point geometries, found: "
        f"{sorted(set(non_points))}"
    )

  reprojected = points_gdf.to_crs(target_crs).copy()
  if "id" not in reprojected.columns:
    reprojected["id"] = list(range(1, len(reprojected) + 1))

  logger.info(
      "Loaded %d manually annotated negative points from %s in %s.",
      len(reprojected),
      path,
      target_crs,
  )
  return reprojected


def extract_negative_cells(
    points_gdf: gpd.GeoDataFrame,
    biome_geom: BaseGeometry,
    grid: VirtualQuadtreeGrid,
) -> tuple[dict[tuple[int, int], list[int | str]], int]:
  """Maps negative points inside the biome to deduplicated virtual grid cells.

  Each point `(x, y)` in `grid.crs` selects the unique 3,840 x 3,840 m virtual
  quadtree cell containing it (`grid.point_to_cell(x, y)`). Multiple points
  falling within the same cell are consolidated under that cell while
  preserving all original point identifiers.

  Args:
    points_gdf: Validated Point GeoDataFrame in `grid.crs`.
    biome_geom: Unified biome boundary geometry in `grid.crs`.
    grid: Virtual quadtree grid specification.

  Returns:
    Tuple `(cell_to_point_ids, points_inside_biome)` where `cell_to_point_ids`
    maps `(row, col)` to sorted original point IDs.
  """
  if points_gdf.crs is None:
    raise ValueError("points_gdf must have a valid CRS.")
  if str(points_gdf.crs) != grid.crs:
    points_gdf = points_gdf.to_crs(grid.crs)

  prepared_biome = prep(biome_geom)
  cell_to_ids: dict[tuple[int, int], list[int | str]] = defaultdict(list)
  inside_count = 0

  for raw_id, geom in zip(points_gdf["id"], points_gdf.geometry):
    if not prepared_biome.intersects(geom):
      continue
    inside_count += 1
    cell_key = grid.point_to_cell(geom.x, geom.y)
    try:
      parsed_id: int | str = int(raw_id)
    except (TypeError, ValueError):
      parsed_id = str(raw_id).strip()
    cell_to_ids[cell_key].append(parsed_id)

  sorted_map = {
      cell_key: sorted(point_ids, key=str)
      if any(isinstance(v, str) for v in point_ids)
      else sorted(point_ids)
      for cell_key, point_ids in cell_to_ids.items()
  }

  logger.info(
      "Mapped %d/%d negative points inside biome into %d unique grid cells.",
      inside_count,
      len(points_gdf),
      len(sorted_map),
  )
  return sorted_map, inside_count


def build_negative_aois(
    cell_to_point_ids: dict[tuple[int, int], list[int | str]],
    grid: VirtualQuadtreeGrid,
    *,
    reclassified_from_map: dict[tuple[int, int], str] | None = None,
) -> gpd.GeoDataFrame:
  """Builds the `aoi_negatives` GeoDataFrame on the virtual quadtree grid.

  Args:
    cell_to_point_ids: Mapping from `(row, col)` to original point IDs.
    grid: Virtual quadtree grid specification.
    reclassified_from_map: Optional mapping from `(row, col)` to the previous
      positive `source_type` for cells removed from `aoi_candidates`.

  Returns:
    GeoDataFrame in `grid.crs` matching `NEGATIVE_AOI_OUTPUT_COLUMNS`, sorted
    deterministically by `(row, col)`.
  """
  reclassified = reclassified_from_map or {}
  records: list[dict[str, object]] = []

  for row, col in sorted(cell_to_point_ids.keys()):
    point_ids = cell_to_point_ids[(row, col)]
    records.append({
        "aoi_id": grid.format_aoi_id(row, col),
        "row": int(row),
        "col": int(col),
        "source_type": SOURCE_TYPE_MANUAL_NEGATIVE_POINT,
        "source_point_ids": json.dumps(point_ids),
        "source_point_count": int(len(point_ids)),
        "reclassified_from": reclassified.get((row, col)),
        "selection_status": SELECTION_STATUS_CANDIDATE,
        "exclusion_reason": None,
        "geometry": grid.cell_geometry(row, col),
    })

  negative_gdf = gpd.GeoDataFrame(
      records,
      columns=list(NEGATIVE_AOI_OUTPUT_COLUMNS),
      geometry="geometry",
      crs=grid.crs,
  )

  logger.info(
      "Built %d unique negative AOIs (%d reclassified from positive candidates).",
      len(negative_gdf),
      len(reclassified),
  )
  return negative_gdf


def reconcile_positive_cells_with_negatives(
    process_cells: set[tuple[int, int]],
    mapped_surface_cells: set[tuple[int, int]],
    negative_cells: set[tuple[int, int]],
) -> tuple[
    set[tuple[int, int]],
    set[tuple[int, int]],
    dict[tuple[int, int], str],
]:
  """Removes manually annotated negative cells from positive candidate sets.

  Records the previous positive provenance (`both`, `mapped_surface`, or
  `process`) for every overridden cell so traceability is preserved in
  `aoi_negatives.reclassified_from`.

  Args:
    process_cells: Cells selected from candidate mining processes P ∩ B.
    mapped_surface_cells: Cells selected from 2023 mining surfaces M_2023 ∩ B.
    negative_cells: Cells selected from manually annotated negative points.

  Returns:
    Tuple `(filtered_process_cells, filtered_mapped_cells, reclassified_from_map)`.
  """
  reclassified_from: dict[tuple[int, int], str] = {}
  overlapping = (process_cells | mapped_surface_cells) & negative_cells

  for cell in sorted(overlapping):
    in_proc = cell in process_cells
    in_map = cell in mapped_surface_cells
    if in_proc and in_map:
      reclassified_from[cell] = "both"
    elif in_map:
      reclassified_from[cell] = "mapped_surface"
    else:
      reclassified_from[cell] = "process"

  filtered_process_cells = process_cells - negative_cells
  filtered_mapped_cells = mapped_surface_cells - negative_cells

  if reclassified_from:
    logger.info(
        "Reclassified %d previously positive AOI cells as negative AOIs: %s",
        len(reclassified_from),
        sorted(reclassified_from.items()),
    )

  return filtered_process_cells, filtered_mapped_cells, reclassified_from


def validate_negative_aois(
    negative_aoi_gdf: gpd.GeoDataFrame,
    positive_aoi_gdf: gpd.GeoDataFrame,
    grid: VirtualQuadtreeGrid,
    expected_negative_cells: set[tuple[int, int]],
    *,
    raise_on_failure: bool = True,
    tol: float = 1e-6,
) -> InventoryValidationReport:
  """Validates geometric, grid, hierarchy, and cross-layer disjointness rules.

  Args:
    negative_aoi_gdf: Generated `aoi_negatives` GeoDataFrame.
    positive_aoi_gdf: Reconciled `aoi_candidates` GeoDataFrame.
    grid: Virtual quadtree grid specification.
    expected_negative_cells: Expected set of `(row, col)` negative grid cells.
    raise_on_failure: If True, raises InventoryValidationError on any failure.
    tol: Floating-point tolerance in meters / square meters.

  Returns:
    InventoryValidationReport summarizing all negative-AOI validation checks.

  Raises:
    InventoryValidationError: If `raise_on_failure` is True and any check fails.
  """
  checks: list[ValidationCheckResult] = []

  # 1. Geometry validity
  bad_geoms = int(
      (
          negative_aoi_gdf.geometry.isna()
          | negative_aoi_gdf.geometry.is_empty
          | ~negative_aoi_gdf.geometry.is_valid
      ).sum()
  )
  checks.append(
      ValidationCheckResult(
          name="negative_invalid_geometries",
          passed=bad_geoms == 0,
          details=f"invalid_negative_aois={bad_geoms} (expected 0)",
      )
  )

  # 2. Duplicate identifiers and cells
  dup_ids = int(negative_aoi_gdf["aoi_id"].duplicated().sum())
  dup_cells = int(negative_aoi_gdf.duplicated(subset=["row", "col"]).sum())
  checks.append(
      ValidationCheckResult(
          name="negative_duplicates",
          passed=(dup_ids == 0 and dup_cells == 0),
          details=(
              f"duplicate_aoi_ids={dup_ids}, "
              f"duplicate_row_col_cells={dup_cells} (expected 0)"
          ),
      )
  )

  # 3. Internal overlap (0 m^2)
  neg_geoms = list(negative_aoi_gdf.geometry)
  internal_overlaps = 0
  max_internal_overlap = 0.0
  if len(neg_geoms) > 1:
    tree = STRtree(neg_geoms)
    pairs = tree.query(neg_geoms, predicate="intersects")
    for i_idx, j_idx in zip(pairs[0], pairs[1]):
      if i_idx >= j_idx:
        continue
      area = neg_geoms[i_idx].intersection(neg_geoms[j_idx]).area
      if area > tol:
        internal_overlaps += 1
        max_internal_overlap = max(max_internal_overlap, area)
  checks.append(
      ValidationCheckResult(
          name="negative_internal_overlap",
          passed=internal_overlaps == 0,
          details=(
              f"overlapping_pairs={internal_overlaps}, "
              f"max_overlap_m2={max_internal_overlap:.6f} (expected 0 m^2)"
          ),
      )
  )

  # 4. Cross-layer disjointness vs positive aoi_candidates (0 shared cells, 0 m^2 overlap)
  pos_cells = {
      (int(r), int(c))
      for r, c in zip(positive_aoi_gdf["row"], positive_aoi_gdf["col"])
  }
  neg_cells = {
      (int(r), int(c))
      for r, c in zip(negative_aoi_gdf["row"], negative_aoi_gdf["col"])
  }
  shared_cells = len(pos_cells & neg_cells)

  cross_overlaps = 0
  max_cross_overlap = 0.0
  pos_geoms = list(positive_aoi_gdf.geometry)
  if neg_geoms and pos_geoms:
    pos_tree = STRtree(pos_geoms)
    pairs = pos_tree.query(neg_geoms, predicate="intersects")
    for neg_idx, pos_idx in zip(pairs[0], pairs[1]):
      area = neg_geoms[neg_idx].intersection(pos_geoms[pos_idx]).area
      if area > tol:
        cross_overlaps += 1
        max_cross_overlap = max(max_cross_overlap, area)
  checks.append(
      ValidationCheckResult(
          name="negative_positive_disjointness",
          passed=(shared_cells == 0 and cross_overlaps == 0),
          details=(
              f"shared_cells={shared_cells}, "
              f"cross_overlapping_pairs={cross_overlaps}, "
              f"max_overlap_m2={max_cross_overlap:.6f} (expected 0)"
          ),
      )
  )

  # 5. Nominal square dimensions (3,840 x 3,840 m)
  non_conforming = 0
  for geom in neg_geoms:
    minx, miny, maxx, maxy = geom.bounds
    if (
        abs((maxx - minx) - grid.final_size_m) > tol
        or abs((maxy - miny) - grid.final_size_m) > tol
        or abs(geom.area - grid.nominal_area_m2) > tol
    ):
      non_conforming += 1
  checks.append(
      ValidationCheckResult(
          name="negative_nominal_dimensions",
          passed=non_conforming == 0,
          details=(
              f"non_conforming_aois={non_conforming}/{len(neg_geoms)} "
              f"(expected {grid.final_size_m:.0f} x {grid.final_size_m:.0f} m)"
          ),
      )
  )

  # 6. CRS check
  expected_crs = CRS.from_user_input(grid.crs)
  crs_ok = (
      negative_aoi_gdf.crs is not None
      and CRS.from_user_input(negative_aoi_gdf.crs) == expected_crs
  )
  checks.append(
      ValidationCheckResult(
          name="negative_grid_crs",
          passed=crs_ok,
          details=f"negative_aoi_crs={negative_aoi_gdf.crs} (expected {grid.crs})",
      )
  )

  # 7. Origin alignment & deterministic IDs
  misaligned = 0
  bad_ids = 0
  for row_val, col_val, aoi_id, geom in zip(
      negative_aoi_gdf["row"],
      negative_aoi_gdf["col"],
      negative_aoi_gdf["aoi_id"],
      negative_aoi_gdf.geometry,
  ):
    row_i, col_i = int(row_val), int(col_val)
    if aoi_id != grid.format_aoi_id(row_i, col_i):
      bad_ids += 1
    expected_bounds = grid.cell_bounds(row_i, col_i)
    if any(abs(a - e) > tol for a, e in zip(geom.bounds, expected_bounds)):
      misaligned += 1
  checks.append(
      ValidationCheckResult(
          name="negative_grid_origin_alignment",
          passed=(misaligned == 0 and bad_ids == 0),
          details=f"misaligned_cells={misaligned}, mismatched_ids={bad_ids}",
      )
  )

  # 8. Source backing & provenance
  unbacked = len(neg_cells - expected_negative_cells)
  missing = len(expected_negative_cells - neg_cells)
  bad_source_type = int(
      (negative_aoi_gdf["source_type"] != SOURCE_TYPE_MANUAL_NEGATIVE_POINT).sum()
  )
  bad_status = int(
      (~negative_aoi_gdf["selection_status"].isin(VALID_SELECTION_STATUSES)).sum()
  )
  checks.append(
      ValidationCheckResult(
          name="negative_source_and_provenance",
          passed=(
              unbacked == 0
              and missing == 0
              and bad_source_type == 0
              and bad_status == 0
              and len(negative_aoi_gdf) > 0
          ),
          details=(
              f"unbacked={unbacked}, missing={missing}, "
              f"bad_source_type={bad_source_type}, bad_status={bad_status}"
          ),
      )
  )

  # 9. L0..L6 hierarchical index reconstruction
  failed_hier = sum(
      1
      for row_val, col_val in zip(
          negative_aoi_gdf["row"], negative_aoi_gdf["col"]
      )
      if not grid.verify_hierarchy_containment(int(row_val), int(col_val))
  )
  checks.append(
      ValidationCheckResult(
          name="negative_hierarchical_reconstruction",
          passed=failed_hier == 0,
          details=(
              f"verified={len(negative_aoi_gdf) - failed_hier}/"
              f"{len(negative_aoi_gdf)} (levels L0..L{grid.depth})"
          ),
      )
  )

  report = InventoryValidationReport(checks=tuple(checks))
  logger.info("\n%s", report.summary_text())

  if raise_on_failure and not report.passed:
    raise InventoryValidationError(report)

  return report
