"""Mining process ingestion, geometry consolidation, and fluvial filtering."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import geopandas as gpd
import pandas as pd
from shapely import make_valid
from shapely.geometry import GeometryCollection, MultiPolygon, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

logger = logging.getLogger(__name__)

TERRAIN_TYPE_TERRESTRIAL = "terrestrial"
TERRAIN_TYPE_FLUVIAL_ONLY = "fluvial_only"
TERRAIN_TYPE_MIXED = "mixed"
TERRAIN_TYPE_UNCERTAIN = "uncertain"
VALID_TERRAIN_TYPES = frozenset({
    TERRAIN_TYPE_TERRESTRIAL,
    TERRAIN_TYPE_FLUVIAL_ONLY,
    TERRAIN_TYPE_MIXED,
    TERRAIN_TYPE_UNCERTAIN,
})

SELECTION_STATUS_PENDING = "pending"
SELECTION_STATUS_CANDIDATE = "candidate"
SELECTION_STATUS_EXCLUDED = "excluded"
VALID_SELECTION_STATUSES = frozenset({
    SELECTION_STATUS_PENDING,
    SELECTION_STATUS_CANDIDATE,
    SELECTION_STATUS_EXCLUDED,
})

EXCLUSION_REASON_FLUVIAL_ONLY = "FLUVIAL_ONLY"

PROCESS_OUTPUT_COLUMNS = (
    "process_id",
    "source_ids",
    "source_feature_count",
    "process_year",
    "phase",
    "substance",
    "state",
    "municipalities",
    "biome",
    "area_miner_available",
    "geometry_area_ha",
    "terrain_type",
    "selection_status",
    "exclusion_reason",
    "review_note",
    "geometry",
)


@dataclass(frozen=True)
class StateProcessStats:
  """Per-state summary of original, excluded, and remaining processes."""

  state: str
  original_processes: int
  excluded_fluvial: int
  remaining_candidates: int


@dataclass(frozen=True)
class ProcessConsolidationSummary:
  """Summary metrics produced during mining process consolidation."""

  raw_feature_count: int
  unique_process_count: int
  repaired_geometry_count: int
  excluded_fluvial_count: int
  candidate_process_count: int
  by_state: tuple[StateProcessStats, ...]


def read_vector_source(
    path: str | Path,
    *,
    encoding: str | None = None,
) -> gpd.GeoDataFrame:
  """Reads a vector dataset from a shapefile, zip archive, or GeoPackage.

  Args:
    path: Path to a `.zip`, `.shp`, `.gpkg`, or `.geojson` vector file.
    encoding: Optional character encoding override (e.g., `"utf-8"` for
      GeoServer shapefile exports without a `.cpg` sidecar).

  Returns:
    Loaded GeoDataFrame.

  Raises:
    FileNotFoundError: If `path` does not exist.
  """
  resolved = Path(path).expanduser().resolve()
  if not resolved.is_file():
    raise FileNotFoundError(f"Vector source file not found: {resolved}")

  source_uri = f"zip://{resolved}" if resolved.suffix.lower() == ".zip" else resolved
  kwargs = {"encoding": encoding} if encoding is not None else {}
  return gpd.read_file(source_uri, **kwargs)


def load_fluvial_process_ids(path: str | Path) -> set[str]:
  """Loads the set of exclusively fluvial process identifiers from text file.

  Args:
    path: Path to `processos_fluviais.txt` (one process ID per line).

  Returns:
    Set of stripped non-empty process identifiers.

  Raises:
    FileNotFoundError: If `path` does not exist.
  """
  resolved = Path(path).expanduser().resolve()
  if not resolved.is_file():
    raise FileNotFoundError(f"Fluvial process list not found: {resolved}")

  process_ids: set[str] = set()
  with resolved.open("r", encoding="utf-8") as handle:
    for line in handle:
      stripped = line.strip()
      if stripped:
        process_ids.add(stripped)
  return process_ids


def ensure_valid_polygonal(geom: BaseGeometry) -> Polygon | MultiPolygon:
  """Validates and repairs a geometry, returning only polygonal components.

  Args:
    geom: Input Shapely geometry.

  Returns:
    A valid Polygon or MultiPolygon.

  Raises:
    ValueError: If `geom` is None, empty, or contains no polygonal area.
  """
  if geom is None or geom.is_empty:
    raise ValueError("Encountered null or empty geometry.")

  candidate = geom if geom.is_valid else make_valid(geom)
  if isinstance(candidate, (Polygon, MultiPolygon)):
    if candidate.is_empty or candidate.area <= 0.0:
      raise ValueError("Polygonal geometry has non-positive area.")
    return candidate

  if isinstance(candidate, GeometryCollection):
    polygons = [
        part
        for part in candidate.geoms
        if isinstance(part, (Polygon, MultiPolygon)) and not part.is_empty
    ]
    if not polygons:
      raise ValueError("Repaired GeometryCollection contains no polygons.")
    merged = unary_union(polygons)
    if isinstance(merged, (Polygon, MultiPolygon)) and merged.area > 0.0:
      return merged

  raise ValueError(f"Unsupported non-polygonal geometry type: {candidate.geom_type}")


def _join_unique_strings(values: Iterable[object]) -> str:
  """Aggregates non-null string values deterministically without duplicates."""
  seen: list[str] = []
  for value in values:
    if pd.isna(value):
      continue
    text = str(value).strip()
    if text and text not in seen:
      seen.append(text)
  return "; ".join(seen)


def _format_source_ids(values: Iterable[object]) -> str:
  """Formats original feature identifiers as a sorted JSON array string."""
  parsed_ints: list[int] = []
  parsed_strs: list[str] = []
  all_int = True
  for value in values:
    if pd.isna(value):
      continue
    try:
      parsed_ints.append(int(value))
    except (TypeError, ValueError):
      all_int = False
      parsed_strs.append(str(value).strip())

  if all_int:
    return json.dumps(sorted(set(parsed_ints)))
  return json.dumps(sorted(set(parsed_strs)))


def _build_review_note(
    feature_count: int,
    area_miner_available: int,
) -> str | None:
  """Generates a concise English inspection note when anomalies are present."""
  notes: list[str] = []
  if feature_count > 1:
    notes.append(
        f"Consolidated from {feature_count} source features; inspect small polygons"
    )
  if area_miner_available < feature_count:
    notes.append("Missing area_miner attribute in source")
  return "; ".join(notes) if notes else None


def consolidate_processes(
    raw_gdf: gpd.GeoDataFrame,
    fluvial_process_ids: set[str],
    target_crs: str,
    *,
    exclude_fluvial: bool = True,
    default_candidate_terrain_type: str = TERRAIN_TYPE_UNCERTAIN,
) -> tuple[gpd.GeoDataFrame, ProcessConsolidationSummary]:
  """Validates, reprojects, consolidates, and tags mining process features.

  All original processes are preserved in the consolidated output layer;
  fluvial processes are marked as `excluded` with `exclusion_reason =
  "FLUVIAL_ONLY"` rather than deleted.

  Args:
    raw_gdf: Raw GeoDataFrame loaded from the MapBiomas Monitor shapefile.
    fluvial_process_ids: Set of exclusively fluvial `process_id` strings.
    target_crs: Target projected CRS (e.g., `"EPSG:10857"`).
    exclude_fluvial: Whether to flag fluvial processes as excluded.
    default_candidate_terrain_type: Terrain classification assigned to
      non-fluvial processes pending 2023 image inspection.

  Returns:
    Tuple `(consolidated_gdf, summary)` where `consolidated_gdf` matches the
    `processos_candidatos` schema in `target_crs`.

  Raises:
    ValueError: If required columns are missing, unknown fluvial IDs exist, or
      invalid/empty geometries cannot be repaired.
  """
  if default_candidate_terrain_type not in VALID_TERRAIN_TYPES:
    raise ValueError(
        f"Invalid default_candidate_terrain_type: {default_candidate_terrain_type}"
    )

  required_columns = {
      "id",
      "processo",
      "ano",
      "fase",
      "substancia",
      "uf",
      "municipios",
      "biomas",
      "area_miner",
      "geometry",
  }
  missing_columns = required_columns - set(raw_gdf.columns)
  if missing_columns:
    raise ValueError(
        f"Missing required columns in processes shapefile: {sorted(missing_columns)}"
    )

  working = raw_gdf.copy()
  working["processo"] = working["processo"].astype(str).str.strip()

  repaired_count = 0
  validated_geoms: list[Polygon | MultiPolygon] = []
  for geom in working.geometry:
    if geom is None or geom.is_empty:
      raise ValueError("Source processes contain null or empty geometries.")
    if not geom.is_valid:
      repaired_count += 1
    validated_geoms.append(ensure_valid_polygonal(geom))
  working = working.set_geometry(validated_geoms, crs=raw_gdf.crs)

  if working.crs is None:
    raise ValueError("Source processes GeoDataFrame has no CRS defined.")
  working = working.to_crs(target_crs)

  available_process_ids = set(working["processo"].unique())
  unknown_fluvial_ids = sorted(fluvial_process_ids - available_process_ids)
  if unknown_fluvial_ids:
    raise ValueError(
        "Fluvial process list contains IDs absent from the source shapefile: "
        f"{unknown_fluvial_ids}"
    )

  records: list[dict[str, object]] = []
  for process_id, group in working.groupby("processo", sort=True):
    merged_geom = ensure_valid_polygonal(unary_union(group.geometry.tolist()))
    feature_count = int(len(group))
    area_miner_available = int(group["area_miner"].notna().sum())
    geometry_area_ha = float(merged_geom.area / 10_000.0)

    is_fluvial = exclude_fluvial and (process_id in fluvial_process_ids)
    if is_fluvial:
      terrain_type = TERRAIN_TYPE_FLUVIAL_ONLY
      selection_status = SELECTION_STATUS_EXCLUDED
      exclusion_reason = EXCLUSION_REASON_FLUVIAL_ONLY
    else:
      terrain_type = default_candidate_terrain_type
      selection_status = SELECTION_STATUS_CANDIDATE
      exclusion_reason = None

    year_values = group["ano"].dropna().unique()
    if len(year_values) != 1:
      raise ValueError(
          f"Process {process_id} has inconsistent process years: {year_values}"
      )

    records.append({
        "process_id": str(process_id),
        "source_ids": _format_source_ids(group["id"]),
        "source_feature_count": feature_count,
        "process_year": int(year_values[0]),
        "phase": _join_unique_strings(group["fase"]),
        "substance": _join_unique_strings(group["substancia"]),
        "state": _join_unique_strings(group["uf"]),
        "municipalities": _join_unique_strings(group["municipios"]),
        "biome": _join_unique_strings(group["biomas"]),
        "area_miner_available": area_miner_available,
        "geometry_area_ha": geometry_area_ha,
        "terrain_type": terrain_type,
        "selection_status": selection_status,
        "exclusion_reason": exclusion_reason,
        "review_note": _build_review_note(feature_count, area_miner_available),
        "geometry": merged_geom,
    })

  consolidated = gpd.GeoDataFrame(
      records,
      columns=list(PROCESS_OUTPUT_COLUMNS),
      geometry="geometry",
      crs=target_crs,
  )

  by_state: list[StateProcessStats] = []
  state_counts = (
      consolidated.groupby("state")
      .agg(
          original_processes=("process_id", "count"),
          excluded_fluvial=(
              "selection_status",
              lambda s: int((s == SELECTION_STATUS_EXCLUDED).sum()),
          ),
      )
      .sort_values("original_processes", ascending=False)
  )
  for state, row in state_counts.iterrows():
    orig = int(row["original_processes"])
    excl = int(row["excluded_fluvial"])
    by_state.append(
        StateProcessStats(
            state=str(state),
            original_processes=orig,
            excluded_fluvial=excl,
            remaining_candidates=orig - excl,
        )
    )

  excluded_count = int(
      (consolidated["selection_status"] == SELECTION_STATUS_EXCLUDED).sum()
  )
  candidate_count = int(
      (consolidated["selection_status"] == SELECTION_STATUS_CANDIDATE).sum()
  )

  summary = ProcessConsolidationSummary(
      raw_feature_count=int(len(raw_gdf)),
      unique_process_count=int(len(consolidated)),
      repaired_geometry_count=repaired_count,
      excluded_fluvial_count=excluded_count,
      candidate_process_count=candidate_count,
      by_state=tuple(by_state),
  )

  logger.info(
      "Consolidated %d raw features into %d unique processes "
      "(%d fluvial excluded, %d candidates).",
      summary.raw_feature_count,
      summary.unique_process_count,
      summary.excluded_fluvial_count,
      summary.candidate_process_count,
  )
  return consolidated, summary
