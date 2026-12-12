"""M01 & M02: Inventory loading, validation, consolidation, and L3 indexing."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
import pandas as pd
from pyproj import CRS

from sampling.config import SamplingConfig

logger = logging.getLogger(__name__)

SAMPLING_PLAN_LAYER = "sampling_plan"

CLASS_POSITIVE = "positive"
CLASS_NEGATIVE = "negative"

SPLIT_UNASSIGNED = "unassigned"
SENSOR_UNASSIGNED = "unassigned"

STATUS_PENDING = "pending"
STATUS_SELECTED = "selected"
STATUS_RESERVE = "reserve"
STATUS_EXCLUDED = "excluded"
STATUS_CONFIRMED = "confirmed"

SAMPLING_PLAN_COLUMNS = (
    "aoi_id",
    "row",
    "col",
    "source_type",
    "source_priority",
    "class_candidate",
    "block_id",
    "group_id",
    "split",
    "selection_rank",
    "sampling_status",
    "sensor_assignment",
    "eligible_cbers",
    "eligible_sentinel",
    "eligible_pair",
    "selection_reason",
    "exclusion_reason",
    "replacement_for",
    "geometry",
)


@dataclass(frozen=True)
class LoadedInventory:
  """Validated and consolidated inputs produced by M01 and M02."""

  processes_gdf: gpd.GeoDataFrame
  sampling_plan_gdf: gpd.GeoDataFrame
  total_aois: int
  positive_aois: int
  negative_aois: int
  source_counts: dict[str, int]
  total_l3_blocks: int


def format_block_id(block_row: int, block_col: int, level: int = 3) -> str:
  """Formats a deterministic L3 spatial block identifier.

  Args:
    block_row: Block row index (`row // cells_per_block_side`).
    block_col: Block column index (`col // cells_per_block_side`).
    level: Hierarchy level (default 3).

  Returns:
    Formatted identifier such as `"L3_R000304_C000150"`.
  """
  if block_row < 0 or block_col < 0:
    raise ValueError(
        f"Block indices must be non-negative, got ({block_row}, {block_col})."
    )
  return f"L{level}_R{block_row:06d}_C{block_col:06d}"


def parse_block_id(block_id: str) -> tuple[int, int]:
  """Extracts `(block_row, block_col)` from a formatted `block_id`."""
  parts = block_id.split("_")
  if len(parts) != 3 or not parts[1].startswith("R") or not parts[2].startswith("C"):
    raise ValueError(f"Invalid block_id format: {block_id!r}")
  return int(parts[1][1:]), int(parts[2][1:])


def assign_l3_blocks(
    aoi_gdf: gpd.GeoDataFrame,
    *,
    cells_per_block_side: int = 8,
    block_level: int = 3,
) -> gpd.GeoDataFrame:
  """Computes L3 block indices and `block_id` for every AOI (M02).

  Args:
    aoi_gdf: Consolidated AOI GeoDataFrame containing integer `row` and `col`.
    cells_per_block_side: Number of final AOIs along each side of a block (8).
    block_level: Hierarchy level label (3).

  Returns:
    Copy of `aoi_gdf` with `block_id` populated.
  """
  result = aoi_gdf.copy()
  block_rows = (result["row"].astype(int) // cells_per_block_side).tolist()
  block_cols = (result["col"].astype(int) // cells_per_block_side).tolist()
  result["block_id"] = [
      format_block_id(br, bc, level=block_level)
      for br, bc in zip(block_rows, block_cols)
  ]
  return result


def _validate_aois_geometry_and_grid(
    aoi_gdf: gpd.GeoDataFrame,
    config: SamplingConfig,
    tol: float = 1e-6,
) -> None:
  """Verifies uniqueness, CRS, geometry validity, and nominal square sizing."""
  if aoi_gdf["aoi_id"].isna().any() or aoi_gdf["aoi_id"].duplicated().any():
    raise ValueError("Consolidated AOIs contain null or duplicate aoi_id values.")

  if aoi_gdf.duplicated(subset=["row", "col"]).any():
    raise ValueError("Consolidated AOIs contain duplicate (row, col) cells.")

  expected_crs = CRS.from_user_input(config.grid.crs)
  if aoi_gdf.crs is None or CRS.from_user_input(aoi_gdf.crs) != expected_crs:
    raise ValueError(
        f"Expected CRS {config.grid.crs}, found {aoi_gdf.crs}."
    )

  if (
      aoi_gdf.geometry.isna().any()
      or aoi_gdf.geometry.is_empty.any()
      or (~aoi_gdf.geometry.is_valid).any()
  ):
    raise ValueError("Consolidated AOIs contain invalid, null, or empty geometries.")

  size = config.grid.aoi_size_m
  expected_area = size * size
  ox = config.grid.origin_x
  oy = config.grid.origin_y

  for row_val, col_val, geom in zip(
      aoi_gdf["row"], aoi_gdf["col"], aoi_gdf.geometry
  ):
    minx, miny, maxx, maxy = geom.bounds
    exp_xmin = ox + int(col_val) * size
    exp_ymin = oy + int(row_val) * size
    if (
        abs(minx - exp_xmin) > tol
        or abs(miny - exp_ymin) > tol
        or abs((maxx - minx) - size) > tol
        or abs((maxy - miny) - size) > tol
        or abs(geom.area - expected_area) > tol
    ):
      raise ValueError(
          f"AOI cell ({row_val}, {col_val}) does not conform to "
          f"{size:.0f} x {size:.0f} m grid aligned at ({ox}, {oy})."
      )


def load_and_validate_inventory(config: SamplingConfig) -> LoadedInventory:
  """Executes M01 (loading & validation) and M02 (L3 block indexing).

  Never modifies the original `inventory.gpkg`.

  Args:
    config: Loaded SamplingConfig.

  Returns:
    LoadedInventory with validated candidate processes and initialized
    `sampling_plan` GeoDataFrame sorted deterministically by `aoi_id`.
  """
  inv_path = config.inventory.path
  if not inv_path.is_file():
    raise FileNotFoundError(f"Inventory GeoPackage not found: {inv_path}")

  accepted = config.inventory.accepted_status
  expected_crs = CRS.from_user_input(config.grid.crs)

  # 1. Load all three inventory layers.
  processes_raw = gpd.read_file(
      inv_path, layer=config.inventory.processes_layer
  )
  positives_raw = gpd.read_file(
      inv_path, layer=config.inventory.positives_layer
  )
  negatives_raw = gpd.read_file(
      inv_path, layer=config.inventory.negatives_layer
  )

  # 2. Keep only candidate processes and validate them.
  processes_gdf = processes_raw[
      processes_raw["selection_status"] == accepted
  ].copy()
  if (
      processes_gdf.crs is None
      or CRS.from_user_input(processes_gdf.crs) != expected_crs
  ):
    raise ValueError(
        f"Candidate processes CRS {processes_gdf.crs} != {config.grid.crs}."
    )
  if (
      processes_gdf.geometry.isna().any()
      or processes_gdf.geometry.is_empty.any()
      or (~processes_gdf.geometry.is_valid).any()
  ):
    raise ValueError("Candidate processes contain invalid or empty geometries.")

  # 3. Filter positive and negative AOIs to accepted status.
  positives = positives_raw[positives_raw["selection_status"] == accepted][
      ["aoi_id", "row", "col", "source_type", "geometry"]
  ].copy()
  negatives = negatives_raw[negatives_raw["selection_status"] == accepted][
      ["aoi_id", "row", "col", "source_type", "geometry"]
  ].copy()

  # 4-5. Assign internal candidate class and source priority.
  priority_map = dict(config.sampling.positive_priority)
  positives["class_candidate"] = CLASS_POSITIVE
  positives["source_priority"] = positives["source_type"].map(priority_map)
  if positives["source_priority"].isna().any():
    unknown = sorted(
        positives.loc[positives["source_priority"].isna(), "source_type"].unique()
    )
    raise ValueError(f"Unmapped positive source_type values: {unknown}")

  negatives["class_candidate"] = CLASS_NEGATIVE
  negatives["source_priority"] = 0

  consolidated = pd.concat([positives, negatives], ignore_index=True)
  consolidated = gpd.GeoDataFrame(
      consolidated, geometry="geometry", crs=config.grid.crs
  )
  consolidated["row"] = consolidated["row"].astype(int)
  consolidated["col"] = consolidated["col"].astype(int)
  consolidated["source_priority"] = consolidated["source_priority"].astype(int)

  # 6. Sort deterministically by configured sort key (`aoi_id`).
  consolidated = consolidated.sort_values(
      config.random.sort_key, kind="mergesort"
  ).reset_index(drop=True)

  # 7-8. Verify uniqueness, dimensions, geometries, and CRS.
  _validate_aois_geometry_and_grid(consolidated, config)

  # M02: Assign L3 spatial block identifiers.
  consolidated = assign_l3_blocks(
      consolidated,
      cells_per_block_side=config.geographic_grouping.cells_per_block_side,
      block_level=config.geographic_grouping.block_level,
  )

  # 9. Initialize sampling plan fields with Section 13.1 controlled defaults.
  consolidated["group_id"] = pd.Series([None] * len(consolidated), dtype="object")
  consolidated["split"] = SPLIT_UNASSIGNED
  consolidated["selection_rank"] = pd.Series(
      [pd.NA] * len(consolidated), dtype="Int64"
  )
  consolidated["sampling_status"] = STATUS_PENDING
  consolidated["sensor_assignment"] = SENSOR_UNASSIGNED
  consolidated["eligible_cbers"] = pd.Series(
      [pd.NA] * len(consolidated), dtype="boolean"
  )
  consolidated["eligible_sentinel"] = pd.Series(
      [pd.NA] * len(consolidated), dtype="boolean"
  )
  consolidated["eligible_pair"] = pd.Series(
      [pd.NA] * len(consolidated), dtype="boolean"
  )
  consolidated["selection_reason"] = pd.Series(
      [None] * len(consolidated), dtype="object"
  )
  consolidated["exclusion_reason"] = pd.Series(
      [None] * len(consolidated), dtype="object"
  )
  consolidated["replacement_for"] = pd.Series(
      [None] * len(consolidated), dtype="object"
  )

  consolidated = gpd.GeoDataFrame(
      consolidated[list(SAMPLING_PLAN_COLUMNS)],
      geometry="geometry",
      crs=config.grid.crs,
  )

  source_counts = {
      str(k): int(v)
      for k, v in consolidated["source_type"].value_counts().items()
  }
  total_blocks = int(consolidated["block_id"].nunique())

  logger.info(
      "M01/M02 complete: %d AOIs (%d positive, %d negative), %d candidate "
      "processes, %d L3 blocks. Sources=%s",
      len(consolidated),
      len(positives),
      len(negatives),
      len(processes_gdf),
      total_blocks,
      source_counts,
  )
  return LoadedInventory(
      processes_gdf=processes_gdf,
      sampling_plan_gdf=consolidated,
      total_aois=int(len(consolidated)),
      positive_aois=int(len(positives)),
      negative_aois=int(len(negatives)),
      source_counts=source_counts,
      total_l3_blocks=total_blocks,
  )


def write_sampling_plan_gpkg(
    sampling_plan_gdf: gpd.GeoDataFrame,
    output_path: str | Path,
    layer: str = SAMPLING_PLAN_LAYER,
) -> Path:
  """Atomically writes the `sampling_plan` layer to a GeoPackage."""
  resolved = Path(output_path).expanduser().resolve()
  resolved.parent.mkdir(parents=True, exist_ok=True)
  temp_path = resolved.with_name(f".{resolved.stem}.tmp.gpkg")
  if temp_path.exists():
    temp_path.unlink()

  to_write = sampling_plan_gdf[list(SAMPLING_PLAN_COLUMNS)].copy()
  try:
    to_write.to_file(temp_path, layer=layer, driver="GPKG")
    temp_path.replace(resolved)
  except Exception:
    if temp_path.exists():
      temp_path.unlink()
    raise
  return resolved


def read_sampling_plan_gpkg(
    path: str | Path,
    layer: str = SAMPLING_PLAN_LAYER,
) -> gpd.GeoDataFrame:
  """Reads `sampling_plan.gpkg` and normalizes nullable dtypes."""
  gdf = gpd.read_file(path, layer=layer)
  gdf["row"] = gdf["row"].astype(int)
  gdf["col"] = gdf["col"].astype(int)
  gdf["source_priority"] = gdf["source_priority"].astype(int)
  if "selection_rank" in gdf.columns:
    gdf["selection_rank"] = gdf["selection_rank"].astype("Int64")
  for bool_col in ("eligible_cbers", "eligible_sentinel", "eligible_pair"):
    if bool_col in gdf.columns:
      gdf[bool_col] = gdf[bool_col].astype("boolean")
  return gdf
