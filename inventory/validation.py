"""Automated pre-export validation suite for the geographic inventory.

Enforces all mandatory geometric, topological, provenance, hierarchical, and
fluvial exclusion invariants prior to writing `inventory.gpkg`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import geopandas as gpd
from pyproj import CRS
from shapely import STRtree

from inventory.aoi import VALID_SOURCE_TYPES, classify_source_type
from inventory.grid import VirtualQuadtreeGrid
from inventory.processes import (
    EXCLUSION_REASON_FLUVIAL_ONLY,
    SELECTION_STATUS_EXCLUDED,
    TERRAIN_TYPE_FLUVIAL_ONLY,
    VALID_SELECTION_STATUSES,
    VALID_TERRAIN_TYPES,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ValidationCheckResult:
  """Result of a single automated inventory validation check."""

  name: str
  passed: bool
  details: str


@dataclass(frozen=True)
class InventoryValidationReport:
  """Aggregated validation results across all mandatory inventory checks."""

  checks: tuple[ValidationCheckResult, ...]

  @property
  def passed(self) -> bool:
    """Returns True if and only if every validation check succeeded."""
    return all(check.passed for check in self.checks)

  def failed_checks(self) -> list[ValidationCheckResult]:
    """Returns all failed validation checks."""
    return [check for check in self.checks if not check.passed]

  def summary_text(self) -> str:
    """Formats a human-readable multi-line validation report."""
    lines = ["Inventory Validation Report:"]
    for check in self.checks:
      status = "PASS" if check.passed else "FAIL"
      lines.append(f"  [{status}] {check.name}: {check.details}")
    return "\n".join(lines)


class InventoryValidationError(RuntimeError):
  """Raised when one or more mandatory inventory validation checks fail."""

  def __init__(self, report: InventoryValidationReport) -> None:
    self.report = report
    super().__init__(report.summary_text())


def _check_valid_geometries(
    processes_gdf: gpd.GeoDataFrame,
    aoi_gdf: gpd.GeoDataFrame,
) -> ValidationCheckResult:
  """Verifies zero invalid, empty, or null geometries across both layers."""
  proc_bad = int(
      (
          processes_gdf.geometry.isna()
          | processes_gdf.geometry.is_empty
          | ~processes_gdf.geometry.is_valid
      ).sum()
  )
  aoi_bad = int(
      (
          aoi_gdf.geometry.isna()
          | aoi_gdf.geometry.is_empty
          | ~aoi_gdf.geometry.is_valid
      ).sum()
  )
  total_bad = proc_bad + aoi_bad
  return ValidationCheckResult(
      name="invalid_geometries",
      passed=total_bad == 0,
      details=(
          f"invalid_processes={proc_bad}, invalid_aois={aoi_bad} (expected 0)"
      ),
  )


def _check_duplicate_identifiers(
    processes_gdf: gpd.GeoDataFrame,
    aoi_gdf: gpd.GeoDataFrame,
) -> ValidationCheckResult:
  """Verifies zero duplicate process_id and aoi_id identifiers."""
  dup_proc = int(processes_gdf["process_id"].duplicated().sum())
  dup_aoi = int(aoi_gdf["aoi_id"].duplicated().sum())
  null_ids = int(
      processes_gdf["process_id"].isna().sum() + aoi_gdf["aoi_id"].isna().sum()
  )
  total_bad = dup_proc + dup_aoi + null_ids
  return ValidationCheckResult(
      name="duplicate_identifiers",
      passed=total_bad == 0,
      details=(
          f"duplicate_process_ids={dup_proc}, duplicate_aoi_ids={dup_aoi}, "
          f"null_ids={null_ids} (expected 0)"
      ),
  )


def _check_duplicate_aois(aoi_gdf: gpd.GeoDataFrame) -> ValidationCheckResult:
  """Verifies zero duplicate (row, col) grid cells in `aoi_candidates`."""
  dup_cells = int(aoi_gdf.duplicated(subset=["row", "col"]).sum())
  return ValidationCheckResult(
      name="duplicate_aois",
      passed=dup_cells == 0,
      details=f"duplicate_row_col_cells={dup_cells} (expected 0)",
  )


def _check_aoi_area_overlap(
    aoi_gdf: gpd.GeoDataFrame,
    tol: float = 1e-6,
) -> ValidationCheckResult:
  """Verifies 0 m^2 area overlap between any pair of distinct AOIs."""
  geoms = list(aoi_gdf.geometry)
  if len(geoms) <= 1:
    return ValidationCheckResult(
        name="aoi_area_overlap",
        passed=True,
        details="max_overlap_m2=0.0, overlapping_pairs=0",
    )

  tree = STRtree(geoms)
  pairs = tree.query(geoms, predicate="intersects")
  overlapping_pairs = 0
  max_overlap = 0.0

  for i_idx, j_idx in zip(pairs[0], pairs[1]):
    if i_idx >= j_idx:
      continue
    overlap_area = geoms[i_idx].intersection(geoms[j_idx]).area
    if overlap_area > tol:
      overlapping_pairs += 1
      if overlap_area > max_overlap:
        max_overlap = overlap_area

  return ValidationCheckResult(
      name="aoi_area_overlap",
      passed=overlapping_pairs == 0,
      details=(
          f"overlapping_pairs={overlapping_pairs}, "
          f"max_overlap_m2={max_overlap:.6f} (expected 0 m^2)"
      ),
  )


def _check_nominal_dimensions(
    aoi_gdf: gpd.GeoDataFrame,
    grid: VirtualQuadtreeGrid,
    tol: float = 1e-6,
) -> ValidationCheckResult:
  """Verifies every AOI is an exact square of `final_size_m x final_size_m`."""
  bad_count = 0
  expected_size = grid.final_size_m
  expected_area = grid.nominal_area_m2

  for geom in aoi_gdf.geometry:
    minx, miny, maxx, maxy = geom.bounds
    width = maxx - minx
    height = maxy - miny
    area = geom.area
    if (
        abs(width - expected_size) > tol
        or abs(height - expected_size) > tol
        or abs(area - expected_area) > tol
    ):
      bad_count += 1

  return ValidationCheckResult(
      name="aoi_nominal_dimensions",
      passed=bad_count == 0,
      details=(
          f"non_conforming_aois={bad_count}/{len(aoi_gdf)} "
          f"(expected {expected_size:.0f} x {expected_size:.0f} m, "
          f"area={expected_area:.0f} m^2)"
      ),
  )


def _check_grid_crs(
    processes_gdf: gpd.GeoDataFrame,
    aoi_gdf: gpd.GeoDataFrame,
    grid: VirtualQuadtreeGrid,
) -> ValidationCheckResult:
  """Verifies both layers use the configured grid CRS (EPSG:10857)."""
  expected_crs = CRS.from_user_input(grid.crs)
  proc_ok = processes_gdf.crs is not None and CRS.from_user_input(
      processes_gdf.crs
  ) == expected_crs
  aoi_ok = aoi_gdf.crs is not None and CRS.from_user_input(
      aoi_gdf.crs
  ) == expected_crs
  return ValidationCheckResult(
      name="grid_crs",
      passed=proc_ok and aoi_ok,
      details=(
          f"processes_crs={processes_gdf.crs}, aoi_crs={aoi_gdf.crs} "
          f"(expected {grid.crs})"
      ),
  )


def _check_grid_origin_and_ids(
    aoi_gdf: gpd.GeoDataFrame,
    grid: VirtualQuadtreeGrid,
    tol: float = 1e-6,
) -> ValidationCheckResult:
  """Verifies fixed-origin alignment and deterministic AOI_R{row}_C{col} IDs."""
  misaligned = 0
  bad_id = 0

  for row_val, col_val, aoi_id, geom in zip(
      aoi_gdf["row"], aoi_gdf["col"], aoi_gdf["aoi_id"], aoi_gdf.geometry
  ):
    row_i = int(row_val)
    col_i = int(col_val)
    if aoi_id != grid.format_aoi_id(row_i, col_i):
      bad_id += 1
    expected_bounds = grid.cell_bounds(row_i, col_i)
    actual_bounds = geom.bounds
    if any(abs(a - e) > tol for a, e in zip(actual_bounds, expected_bounds)):
      misaligned += 1

  return ValidationCheckResult(
      name="grid_origin_alignment",
      passed=(misaligned == 0 and bad_id == 0),
      details=(
          f"misaligned_cells={misaligned}, mismatched_ids={bad_id}, "
          f"origin=({grid.origin_x}, {grid.origin_y})"
      ),
  )


def _check_source_intersection_and_provenance(
    processes_gdf: gpd.GeoDataFrame,
    aoi_gdf: gpd.GeoDataFrame,
    candidate_process_cells: set[tuple[int, int]],
    mapped_surface_cells: set[tuple[int, int]],
) -> tuple[ValidationCheckResult, ValidationCheckResult]:
  """Verifies mandatory source intersection and 100% provenance consistency."""
  valid_union = candidate_process_cells | mapped_surface_cells
  actual_cells = {
      (int(r), int(c)) for r, c in zip(aoi_gdf["row"], aoi_gdf["col"])
  }
  unbacked_cells = len(actual_cells - valid_union)
  missing_cells = len(valid_union - actual_cells)

  intersection_check = ValidationCheckResult(
      name="source_intersection_mandatory",
      passed=(unbacked_cells == 0 and missing_cells == 0 and len(aoi_gdf) > 0),
      details=(
          f"unbacked_aois={unbacked_cells}, missing_source_aois={missing_cells}, "
          f"total_aois={len(aoi_gdf)}"
      ),
  )

  invalid_source_types = 0
  mismatched_provenance = 0
  for row_val, col_val, source_type in zip(
      aoi_gdf["row"], aoi_gdf["col"], aoi_gdf["source_type"]
  ):
    if source_type not in VALID_SOURCE_TYPES:
      invalid_source_types += 1
      continue
    key = (int(row_val), int(col_val))
    expected = classify_source_type(
        in_processes=key in candidate_process_cells,
        in_mapped_surface=key in mapped_surface_cells,
    )
    if source_type != expected:
      mismatched_provenance += 1

  invalid_proc_enums = int(
      (~processes_gdf["terrain_type"].isin(VALID_TERRAIN_TYPES)).sum()
      + (~processes_gdf["selection_status"].isin(VALID_SELECTION_STATUSES)).sum()
      + (~aoi_gdf["selection_status"].isin(VALID_SELECTION_STATUSES)).sum()
  )

  provenance_check = ValidationCheckResult(
      name="provenance_identification",
      passed=(
          invalid_source_types == 0
          and mismatched_provenance == 0
          and invalid_proc_enums == 0
      ),
      details=(
          f"invalid_source_types={invalid_source_types}, "
          f"mismatched_provenance={mismatched_provenance}, "
          f"invalid_enum_values={invalid_proc_enums}"
      ),
  )
  return intersection_check, provenance_check


def _check_hierarchical_reconstruction(
    aoi_gdf: gpd.GeoDataFrame,
    grid: VirtualQuadtreeGrid,
) -> ValidationCheckResult:
  """Verifies 100% lossless L0..L6 hierarchical index reconstruction."""
  failed_count = 0
  for row_val, col_val in zip(aoi_gdf["row"], aoi_gdf["col"]):
    if not grid.verify_hierarchy_containment(int(row_val), int(col_val)):
      failed_count += 1

  return ValidationCheckResult(
      name="hierarchical_index_reconstruction",
      passed=failed_count == 0,
      details=(
          f"verified={len(aoi_gdf) - failed_count}/{len(aoi_gdf)} "
          f"(levels L0..L{grid.depth})"
      ),
  )


def _check_fluvial_exclusion(
    processes_gdf: gpd.GeoDataFrame,
    fluvial_process_ids: set[str],
    exclude_fluvial_processes: bool,
) -> ValidationCheckResult:
  """Verifies that zero fluvial processes remain eligible as candidate sources."""
  if not exclude_fluvial_processes:
    return ValidationCheckResult(
        name="fluvial_processes_excluded_from_source",
        passed=True,
        details="Fluvial exclusion disabled in configuration.",
    )

  fluvial_rows = processes_gdf[
      processes_gdf["process_id"].isin(fluvial_process_ids)
  ]
  missing_fluvial = len(fluvial_process_ids) - len(fluvial_rows)
  bad_status = int(
      (fluvial_rows["selection_status"] != SELECTION_STATUS_EXCLUDED).sum()
  )
  bad_reason = int(
      (fluvial_rows["exclusion_reason"] != EXCLUSION_REASON_FLUVIAL_ONLY).sum()
  )
  bad_terrain = int(
      (fluvial_rows["terrain_type"] != TERRAIN_TYPE_FLUVIAL_ONLY).sum()
  )

  total_bad = missing_fluvial + bad_status + bad_reason + bad_terrain
  return ValidationCheckResult(
      name="fluvial_processes_excluded_from_source",
      passed=total_bad == 0,
      details=(
          f"fluvial_excluded={len(fluvial_rows)}/{len(fluvial_process_ids)}, "
          f"missing={missing_fluvial}, bad_status={bad_status}, "
          f"bad_reason={bad_reason}, bad_terrain={bad_terrain}"
      ),
  )


def validate_inventory(
    processes_gdf: gpd.GeoDataFrame,
    aoi_gdf: gpd.GeoDataFrame,
    grid: VirtualQuadtreeGrid,
    candidate_process_cells: set[tuple[int, int]],
    mapped_surface_cells: set[tuple[int, int]],
    fluvial_process_ids: set[str],
    *,
    exclude_fluvial_processes: bool = True,
    raise_on_failure: bool = True,
) -> InventoryValidationReport:
  """Runs all 11 mandatory pre-export inventory validation checks.

  Args:
    processes_gdf: Consolidated `processos_candidatos` GeoDataFrame.
    aoi_gdf: Generated `aoi_candidates` GeoDataFrame.
    grid: Virtual quadtree grid specification.
    candidate_process_cells: Cells selected from candidate processes P ∩ B.
    mapped_surface_cells: Cells selected from 2023 mining surfaces M_2023 ∩ B.
    fluvial_process_ids: Set of exclusively fluvial process IDs.
    exclude_fluvial_processes: Whether fluvial processes must be excluded.
    raise_on_failure: If True, raises InventoryValidationError when any check
      fails.

  Returns:
    An InventoryValidationReport summarizing all checks.

  Raises:
    InventoryValidationError: If `raise_on_failure` is True and any check fails.
  """
  intersection_check, provenance_check = (
      _check_source_intersection_and_provenance(
          processes_gdf,
          aoi_gdf,
          candidate_process_cells,
          mapped_surface_cells,
      )
  )

  checks = (
      _check_valid_geometries(processes_gdf, aoi_gdf),
      _check_duplicate_identifiers(processes_gdf, aoi_gdf),
      _check_duplicate_aois(aoi_gdf),
      _check_aoi_area_overlap(aoi_gdf),
      _check_nominal_dimensions(aoi_gdf, grid),
      _check_grid_crs(processes_gdf, aoi_gdf, grid),
      _check_grid_origin_and_ids(aoi_gdf, grid),
      intersection_check,
      provenance_check,
      _check_hierarchical_reconstruction(aoi_gdf, grid),
      _check_fluvial_exclusion(
          processes_gdf, fluvial_process_ids, exclude_fluvial_processes
      ),
  )

  report = InventoryValidationReport(checks=checks)
  logger.info("\n%s", report.summary_text())

  if raise_on_failure and not report.passed:
    raise InventoryValidationError(report)

  return report
