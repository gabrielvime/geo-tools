"""Virtual hierarchical quadtree spatial grid utilities.

Implements sensor-independent deterministic spatial indexing and geometry
reconstruction in SIRGAS 2000 / Brazil Albers (EPSG:10857) without
materializing intermediate grid levels.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from shapely.geometry import Polygon, box

from inventory.config import GridConfig

AOI_ID_PATTERN = re.compile(r"^AOI_R(\d{6,})_C(\d{6,})$")


@dataclass(frozen=True)
class VirtualQuadtreeGrid:
  """Sensor-independent virtual quadtree spatial grid.

  Attributes:
    crs: Coordinate reference system identifier (e.g., "EPSG:10857").
    origin_x: Fixed X origin in CRS units (meters).
    origin_y: Fixed Y origin in CRS units (meters).
    root_size_m: Side length of level-0 root cell in meters (245,760 m).
    final_size_m: Side length of final AOI cell in meters (3,840 m).
    depth: Hierarchical depth from L0 to final level (6).
    overlap_m: Spatial overlap between adjacent AOIs in meters (0 m).
    stride_m: Spatial stride between adjacent AOIs in meters (3,840 m).
  """

  crs: str = "EPSG:10857"
  origin_x: float = 0.0
  origin_y: float = 0.0
  root_size_m: float = 245760.0
  final_size_m: float = 3840.0
  depth: int = 6
  overlap_m: float = 0.0
  stride_m: float = 3840.0

  def __post_init__(self) -> None:
    expected_final = self.root_size_m / (2**self.depth)
    if abs(expected_final - self.final_size_m) > 1e-9:
      raise ValueError(
          f"final_size_m ({self.final_size_m}) must equal "
          f"root_size_m / 2**depth ({expected_final})."
      )
    if self.overlap_m != 0.0:
      raise ValueError(f"overlap_m must be 0.0, got {self.overlap_m}.")
    if abs(self.stride_m - self.final_size_m) > 1e-9:
      raise ValueError(
          f"stride_m ({self.stride_m}) must equal final_size_m "
          f"({self.final_size_m})."
      )

  @classmethod
  def from_config(cls, config: GridConfig) -> VirtualQuadtreeGrid:
    """Constructs a VirtualQuadtreeGrid from a GridConfig dataclass."""
    return cls(
        crs=config.crs,
        origin_x=config.origin_x,
        origin_y=config.origin_y,
        root_size_m=config.root_size_m,
        final_size_m=config.final_size_m,
        depth=config.hierarchy.depth,
        overlap_m=config.overlap_m,
        stride_m=config.stride_m,
    )

  @property
  def nominal_area_m2(self) -> float:
    """Returns nominal area of a final AOI cell in square meters."""
    return self.final_size_m * self.final_size_m

  @property
  def nominal_area_km2(self) -> float:
    """Returns nominal area of a final AOI cell in square kilometers."""
    return self.nominal_area_m2 / 1_000_000.0

  @property
  def nominal_area_ha(self) -> float:
    """Returns nominal area of a final AOI cell in hectares."""
    return self.nominal_area_m2 / 10_000.0

  def level_size(self, level: int) -> float:
    """Returns the cell side length in meters for a given hierarchy level.

    Args:
      level: Hierarchy level in [0, self.depth].

    Returns:
      Cell side length in meters.

    Raises:
      ValueError: If `level` is out of range.
    """
    if level < 0 or level > self.depth:
      raise ValueError(f"Level must be in [0, {self.depth}], got {level}.")
    return self.root_size_m / (2**level)

  def point_to_cell(self, x: float, y: float) -> tuple[int, int]:
    """Maps a projected coordinate `(x, y)` to its final `(row, col)` index.

    Args:
      x: Easting coordinate in grid CRS meters.
      y: Northing coordinate in grid CRS meters.

    Returns:
      Tuple `(row, col)` of integer spatial grid indices.
    """
    col = math.floor((x - self.origin_x) / self.final_size_m)
    row = math.floor((y - self.origin_y) / self.final_size_m)
    return row, col

  def bounds_to_cell_range(
      self,
      minx: float,
      miny: float,
      maxx: float,
      maxy: float,
  ) -> tuple[int, int, int, int]:
    """Computes inclusive `(row_min, row_max, col_min, col_max)` for a bbox.

    Args:
      minx: Minimum X coordinate in meters.
      miny: Minimum Y coordinate in meters.
      maxx: Maximum X coordinate in meters.
      maxy: Maximum Y coordinate in meters.

    Returns:
      Tuple `(row_min, row_max, col_min, col_max)` covering all potentially
      intersecting final cells.
    """
    row_min, col_min = self.point_to_cell(minx, miny)
    row_max, col_max = self.point_to_cell(maxx, maxy)
    return row_min, row_max, col_min, col_max

  def cell_bounds(
      self,
      row: int,
      col: int,
      level: int | None = None,
  ) -> tuple[float, float, float, float]:
    """Reconstructs metric `(xmin, ymin, xmax, ymax)` bounds for a grid cell.

    Args:
      row: Grid row index at `level`.
      col: Grid column index at `level`.
      level: Hierarchy level; defaults to `self.depth` (final AOI level).

    Returns:
      Tuple `(xmin, ymin, xmax, ymax)` in grid CRS meters.
    """
    size = self.final_size_m if level is None else self.level_size(level)
    xmin = self.origin_x + col * size
    ymin = self.origin_y + row * size
    return xmin, ymin, xmin + size, ymin + size

  def cell_geometry(
      self,
      row: int,
      col: int,
      level: int | None = None,
  ) -> Polygon:
    """Reconstructs the exact square Shapely Polygon for a grid cell.

    Args:
      row: Grid row index at `level`.
      col: Grid column index at `level`.
      level: Hierarchy level; defaults to `self.depth` (final AOI level).

    Returns:
      Axis-aligned square Polygon.
    """
    return box(*self.cell_bounds(row, col, level=level))

  @staticmethod
  def format_aoi_id(row: int, col: int) -> str:
    """Formats a deterministic AOI identifier (`AOI_R{row:06d}_C{col:06d}`).

    Args:
      row: Non-negative final grid row index.
      col: Non-negative final grid column index.

    Returns:
      Deterministic string identifier, e.g., `"AOI_R002714_C001386"`.

    Raises:
      ValueError: If `row` or `col` is negative.
    """
    if row < 0 or col < 0:
      raise ValueError(
          f"AOI grid indices must be non-negative, got row={row}, col={col}."
      )
    return f"AOI_R{row:06d}_C{col:06d}"

  @staticmethod
  def parse_aoi_id(aoi_id: str) -> tuple[int, int]:
    """Parses `(row, col)` indices from an AOI identifier string.

    Args:
      aoi_id: Deterministic AOI identifier string.

    Returns:
      Tuple `(row, col)`.

    Raises:
      ValueError: If `aoi_id` does not match the required pattern.
    """
    match = AOI_ID_PATTERN.match(aoi_id)
    if match is None:
      raise ValueError(f"Invalid AOI identifier format: {aoi_id!r}")
    return int(match.group(1)), int(match.group(2))

  def parent_index(self, row: int, col: int, level: int) -> tuple[int, int]:
    """Derives the `(row_n, col_n)` index at hierarchy level `level`.

    Args:
      row: Final-level grid row index (`row_depth`).
      col: Final-level grid column index (`col_depth`).
      level: Target ancestor hierarchy level in `[0, self.depth]`.

    Returns:
      Tuple `(row_n, col_n)`.

    Raises:
      ValueError: If `level` is outside `[0, self.depth]`.
    """
    if level < 0 or level > self.depth:
      raise ValueError(f"Level must be in [0, {self.depth}], got {level}.")
    divisor = 1 << (self.depth - level)
    return row // divisor, col // divisor

  def reconstruct_hierarchy(self, row: int, col: int) -> dict[int, tuple[int, int]]:
    """Reconstructs `(row_n, col_n)` indices for all levels `0..self.depth`.

    Args:
      row: Final-level grid row index.
      col: Final-level grid column index.

    Returns:
      Dictionary mapping hierarchy level `n` to `(row_n, col_n)`.
    """
    return {
        level: self.parent_index(row, col, level)
        for level in range(self.depth + 1)
    }

  def verify_hierarchy_containment(
      self,
      row: int,
      col: int,
      tol: float = 1e-6,
  ) -> bool:
    """Verifies mathematically consistent ancestor containment for `(row, col)`.

    Checks that for every level `n` in `0..depth`, the reconstructed parent
    cell bounds completely contain the final AOI cell bounds and match the
    exact hierarchical progression.

    Args:
      row: Final-level grid row index.
      col: Final-level grid column index.
      tol: Floating-point tolerance in meters.

    Returns:
      True if all levels reconstruct consistently, False otherwise.
    """
    if row < 0 or col < 0:
      return False

    c_xmin, c_ymin, c_xmax, c_ymax = self.cell_bounds(row, col)
    hierarchy = self.reconstruct_hierarchy(row, col)
    if hierarchy[self.depth] != (row, col):
      return False

    for level, (parent_row, parent_col) in hierarchy.items():
      p_xmin, p_ymin, p_xmax, p_ymax = self.cell_bounds(
          parent_row, parent_col, level=level
      )
      expected_size = self.level_size(level)
      if abs((p_xmax - p_xmin) - expected_size) > tol:
        return False
      if abs((p_ymax - p_ymin) - expected_size) > tol:
        return False
      if (
          c_xmin < p_xmin - tol
          or c_ymin < p_ymin - tol
          or c_xmax > p_xmax + tol
          or c_ymax > p_ymax + tol
      ):
        return False
    return True
