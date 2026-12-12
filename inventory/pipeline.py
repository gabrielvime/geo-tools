"""End-to-end orchestration for building and exporting the geographic inventory."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd

from inventory.aoi import (
    SOURCE_TYPE_BOTH,
    SOURCE_TYPE_MAPPED_SURFACE,
    SOURCE_TYPE_PROCESS,
    build_aoi_candidates,
    extract_mining_raster_cells,
    extract_process_cells,
    load_biome_boundary,
)
from inventory.config import InventoryConfig
from inventory.grid import VirtualQuadtreeGrid
from inventory.negatives import (
    DEFAULT_NEGATIVE_AOI_LAYER,
    NegativeAoiSummary,
    build_negative_aois,
    extract_negative_cells,
    load_negative_points,
    reconcile_positive_cells_with_negatives,
    validate_negative_aois,
)
from inventory.processes import (
    ProcessConsolidationSummary,
    consolidate_processes,
    load_fluvial_process_ids,
    read_vector_source,
)
from inventory.validation import InventoryValidationReport, validate_inventory

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class InventoryBuildReport:
  """Structured execution summary for the geographic inventory build."""

  output_gpkg_path: Path
  processes_summary: ProcessConsolidationSummary
  total_aois: int
  aois_both: int
  aois_mapped_surface: int
  aois_process: int
  validation_report: InventoryValidationReport
  elapsed_seconds: float
  negative_summary: NegativeAoiSummary | None = None
  negative_validation_report: InventoryValidationReport | None = None

  def summary_text(self) -> str:
    """Formats a human-readable execution report."""
    lines = [
        "=== Geographic Inventory Build Summary ===",
        f"Output GeoPackage: {self.output_gpkg_path}",
        f"Elapsed time: {self.elapsed_seconds:.2f}s",
        "",
        "Mining Processes:",
        f"  Raw features: {self.processes_summary.raw_feature_count}",
        f"  Unique processes: {self.processes_summary.unique_process_count}",
        f"  Excluded fluvial: {self.processes_summary.excluded_fluvial_count}",
        f"  Remaining candidates: {self.processes_summary.candidate_process_count}",
        "  By state:",
    ]
    for stats in self.processes_summary.by_state:
      lines.append(
          f"    {stats.state}: original={stats.original_processes}, "
          f"excluded={stats.excluded_fluvial}, "
          f"remaining={stats.remaining_candidates}"
      )
    lines.extend([
        "",
        "Positive AOI Candidates (3,840 x 3,840 m, EPSG:10857):",
        f"  Total positive AOIs: {self.total_aois}",
        f"  both: {self.aois_both}",
        f"  mapped_surface: {self.aois_mapped_surface}",
        f"  process: {self.aois_process}",
    ])
    if self.negative_summary is not None:
      lines.extend([
          "",
          "Negative AOIs (3,840 x 3,840 m, EPSG:10857):",
          f"  Raw annotated points: {self.negative_summary.raw_point_count}",
          f"  Points inside biome: {self.negative_summary.points_inside_biome}",
          f"  Unique negative AOIs: {self.negative_summary.unique_negative_aois}",
          (
              "  Deduplicated points (same cell): "
              f"{self.negative_summary.deduplicated_point_count}"
          ),
          (
              "  Reclassified from positive candidates: "
              f"{self.negative_summary.reclassified_from_positive_count}"
          ),
      ])
    lines.extend(["", self.validation_report.summary_text()])
    if self.negative_validation_report is not None:
      lines.extend(["", self.negative_validation_report.summary_text()])
    return "\n".join(lines)


def export_inventory_geopackage(
    output_path: str | Path,
    processes_gdf: gpd.GeoDataFrame,
    aoi_gdf: gpd.GeoDataFrame,
    *,
    processes_layer: str = "processos_candidatos",
    aoi_layer: str = "aoi_candidates",
    negative_aoi_gdf: gpd.GeoDataFrame | None = None,
    negative_aoi_layer: str = DEFAULT_NEGATIVE_AOI_LAYER,
) -> Path:
  """Atomically exports inventory layers into a single GeoPackage.

  Writes to a temporary file in the destination directory and atomically
  replaces `output_path` upon completion to prevent partial writes.

  Args:
    output_path: Destination `.gpkg` file path.
    processes_gdf: Validated `processos_candidatos` GeoDataFrame.
    aoi_gdf: Validated `aoi_candidates` GeoDataFrame.
    processes_layer: Layer name for consolidated processes.
    aoi_layer: Layer name for positive AOI candidates.
    negative_aoi_gdf: Optional validated `aoi_negatives` GeoDataFrame.
    negative_aoi_layer: Layer name for manually annotated negative AOIs.

  Returns:
    Resolved Path to the written GeoPackage.
  """
  resolved = Path(output_path).expanduser().resolve()
  resolved.parent.mkdir(parents=True, exist_ok=True)
  temp_path = resolved.with_name(f".{resolved.stem}.tmp.gpkg")
  if temp_path.exists():
    temp_path.unlink()

  try:
    processes_gdf.to_file(
        temp_path,
        layer=processes_layer,
        driver="GPKG",
    )
    aoi_gdf.to_file(
        temp_path,
        layer=aoi_layer,
        driver="GPKG",
        mode="a",
    )
    if negative_aoi_gdf is not None:
      negative_aoi_gdf.to_file(
          temp_path,
          layer=negative_aoi_layer,
          driver="GPKG",
          mode="a",
      )
    temp_path.replace(resolved)
  except Exception:
    if temp_path.exists():
      temp_path.unlink()
    raise

  extra_info = (
      f" and '{negative_aoi_layer}' ({len(negative_aoi_gdf)} features)"
      if negative_aoi_gdf is not None
      else ""
  )
  logger.info(
      "Exported GeoPackage %s with layers '%s' (%d features), '%s' (%d features)%s.",
      resolved,
      processes_layer,
      len(processes_gdf),
      aoi_layer,
      len(aoi_gdf),
      extra_info,
  )
  return resolved


def build_inventory(config: InventoryConfig) -> InventoryBuildReport:
  """Executes the complete 10-step geographic inventory pipeline.

  Steps:
    1. Import processes, annual mining raster, fluvial list, and biome boundary.
    2. Validate and consolidate mining processes, tagging fluvial exclusions.
    3. Reproject vector sources to EPSG:10857.
    4. Restrict both vector and raster sources to the Amazon boundary.
    5. Index final 3,840 m virtual quadtree cells directly.
    6. Select cells with strictly positive-area intersection.
    7. Deduplicate cells and record complementary source provenance.
    8. Assign deterministic AOI_R{row}_C{col} identifiers.
    9. Execute all 11 automated validation checks before export.
   10. Export `processos_candidatos` and `aoi_candidates` to `inventory.gpkg`.

  Args:
    config: Validated InventoryConfig loaded from `config.yaml`.

  Returns:
    An InventoryBuildReport with summary counts and validation results.
  """
  start_time = time.perf_counter()
  grid = VirtualQuadtreeGrid.from_config(config.grid)

  logger.info(
      "Starting geographic inventory build for %s v%s (CRS=%s, AOI=%.0fm).",
      config.dataset.name,
      config.dataset.version,
      grid.crs,
      grid.final_size_m,
  )

  # Step 1-3: Load sources, validate geometries, reproject to EPSG:10857, and
  # consolidate processes while tagging fluvial exclusions.
  raw_processes = read_vector_source(
      config.sources.processes.shapefile_path,
      encoding="utf-8",
  )
  fluvial_ids = load_fluvial_process_ids(
      config.sources.processes.fluvial_list_path
  )
  processes_gdf, processes_summary = consolidate_processes(
      raw_processes,
      fluvial_ids,
      target_crs=grid.crs,
      exclude_fluvial=config.selection.exclude_fluvial_processes,
  )

  biome_geom = load_biome_boundary(
      config.sources.biome.vector_path,
      target_crs=grid.crs,
  )

  # Step 4-6: Independent spatial queries restricted to biome B.
  process_cells = extract_process_cells(processes_gdf, biome_geom, grid)
  mapped_surface_cells = extract_mining_raster_cells(
      config.sources.mining_map.raster_path,
      biome_geom,
      grid,
  )

  # Optional manual negative points reconciliation: remove overridden cells
  # from positive candidate sets and place them in `aoi_negatives`.
  negative_aoi_gdf: gpd.GeoDataFrame | None = None
  negative_summary: NegativeAoiSummary | None = None
  negative_validation_report: InventoryValidationReport | None = None
  negative_cells: set[tuple[int, int]] = set()

  if config.sources.negative_points is not None:
    neg_points_gdf = load_negative_points(
        config.sources.negative_points.vector_path,
        target_crs=grid.crs,
    )
    cell_to_point_ids, points_inside_biome = extract_negative_cells(
        neg_points_gdf, biome_geom, grid
    )
    negative_cells = set(cell_to_point_ids.keys())
    process_cells, mapped_surface_cells, reclassified_from = (
        reconcile_positive_cells_with_negatives(
            process_cells, mapped_surface_cells, negative_cells
        )
    )
    negative_aoi_gdf = build_negative_aois(
        cell_to_point_ids,
        grid,
        reclassified_from_map=reclassified_from,
    )
    negative_summary = NegativeAoiSummary(
        raw_point_count=int(len(neg_points_gdf)),
        points_inside_biome=points_inside_biome,
        unique_negative_aois=int(len(negative_aoi_gdf)),
        deduplicated_point_count=points_inside_biome - len(negative_aoi_gdf),
        reclassified_from_positive_count=len(reclassified_from),
    )

  # Step 7-8: Consolidate cells, deduplicate, record provenance, and build IDs.
  aoi_gdf = build_aoi_candidates(process_cells, mapped_surface_cells, grid)

  # Step 9: Run mandatory pre-export validation checks.
  validation_report = validate_inventory(
      processes_gdf=processes_gdf,
      aoi_gdf=aoi_gdf,
      grid=grid,
      candidate_process_cells=process_cells,
      mapped_surface_cells=mapped_surface_cells,
      fluvial_process_ids=fluvial_ids,
      exclude_fluvial_processes=config.selection.exclude_fluvial_processes,
      raise_on_failure=True,
  )
  if negative_aoi_gdf is not None:
    negative_validation_report = validate_negative_aois(
        negative_aoi_gdf=negative_aoi_gdf,
        positive_aoi_gdf=aoi_gdf,
        grid=grid,
        expected_negative_cells=negative_cells,
        raise_on_failure=True,
    )

  # Step 10: Export validated GeoPackage.
  output_path = export_inventory_geopackage(
      config.output.inventory_gpkg_path,
      processes_gdf,
      aoi_gdf,
      processes_layer=config.output.processes_layer,
      aoi_layer=config.output.aoi_layer,
      negative_aoi_gdf=negative_aoi_gdf,
      negative_aoi_layer=config.output.negative_aoi_layer,
  )

  source_counts = aoi_gdf["source_type"].value_counts().to_dict()
  elapsed = time.perf_counter() - start_time

  return InventoryBuildReport(
      output_gpkg_path=output_path,
      processes_summary=processes_summary,
      total_aois=int(len(aoi_gdf)),
      aois_both=int(source_counts.get(SOURCE_TYPE_BOTH, 0)),
      aois_mapped_surface=int(source_counts.get(SOURCE_TYPE_MAPPED_SURFACE, 0)),
      aois_process=int(source_counts.get(SOURCE_TYPE_PROCESS, 0)),
      validation_report=validation_report,
      elapsed_seconds=elapsed,
      negative_summary=negative_summary,
      negative_validation_report=negative_validation_report,
  )
