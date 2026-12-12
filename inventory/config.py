"""Configuration loading and validation for the geographic inventory pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

DEFAULT_PROCESSES_LAYER = "processos_candidatos"
DEFAULT_AOI_LAYER = "aoi_candidates"
DEFAULT_NEGATIVE_AOI_LAYER = "aoi_negatives"

DEFAULT_RELATIVE_PATHS = {
    "processes_shapefile": (
        "sources/mapbiomas/monitor_v2/processos_filtrados_2026-12-10.zip"
    ),
    "fluvial_list": "sources/mapbiomas/monitor_v2/processos_fluviais.txt",
    "mining_raster": "sources/mapbiomas/mining_2023.tif",
    "biome_vector": "sources/ibge/amazonia.gpkg",
    "negative_points": "sources/qgis/negative_points.shp",
    "inventory_gpkg": "metadata/inventory.gpkg",
}


@dataclass(frozen=True)
class DatasetMetadataConfig:
  """Top-level dataset identification metadata."""

  name: str
  version: str
  biome: str


@dataclass(frozen=True)
class ProcessSourceConfig:
  """Configuration for the MapBiomas Monitor mining processes source."""

  provider: str
  product: str
  version: str
  export_date: str
  initial_year: int
  final_year: int
  shapefile_path: Path
  fluvial_list_path: Path


@dataclass(frozen=True)
class MiningMapSourceConfig:
  """Configuration for the annual mining surface raster source."""

  provider: str
  year: int
  spatial_resolution_m: float
  collection: str | None
  raster_path: Path


@dataclass(frozen=True)
class BiomeSourceConfig:
  """Configuration for the IBGE territorial boundary source."""

  provider: str
  version: str | None
  vector_path: Path


@dataclass(frozen=True)
class NegativePointsSourceConfig:
  """Configuration for manually annotated negative AOI point sources."""

  provider: str
  vector_path: Path


@dataclass(frozen=True)
class SourcesConfig:
  """Grouped input data source configurations."""

  processes: ProcessSourceConfig
  mining_map: MiningMapSourceConfig
  biome: BiomeSourceConfig
  negative_points: NegativePointsSourceConfig | None = None


@dataclass(frozen=True)
class GridHierarchyConfig:
  """Virtual quadtree hierarchy definition."""

  type: str
  depth: int
  sizes_m: tuple[float, ...]


@dataclass(frozen=True)
class GridConfig:
  """Global spatial grid parameters."""

  crs: str
  origin_x: float
  origin_y: float
  root_size_m: float
  final_size_m: float
  hierarchy: GridHierarchyConfig
  overlap_m: float
  stride_m: float


@dataclass(frozen=True)
class SelectionConfig:
  """Spatial selection rules for AOI generation."""

  method: str
  intersection: str
  exclude_fluvial_processes: bool
  preserve_square_geometry: bool
  clip_aoi_to_biome: bool


@dataclass(frozen=True)
class OutputConfig:
  """Output GeoPackage path and layer naming configuration."""

  inventory_gpkg_path: Path
  processes_layer: str = DEFAULT_PROCESSES_LAYER
  aoi_layer: str = DEFAULT_AOI_LAYER
  negative_aoi_layer: str = DEFAULT_NEGATIVE_AOI_LAYER


@dataclass(frozen=True)
class InventoryConfig:
  """Complete configuration for building the geographic inventory."""

  dataset: DatasetMetadataConfig
  sources: SourcesConfig
  grid: GridConfig
  selection: SelectionConfig
  output: OutputConfig
  config_dir: Path
  raw_config: dict[str, Any]


def _resolve_path(
    base_dir: Path,
    configured_path: str | Path | None,
    default_relative: str,
    override: Path | None = None,
) -> Path:
  """Resolves an input or output path with optional override.

  Args:
    base_dir: Base directory used to resolve relative paths.
    configured_path: Path declared in YAML, if present.
    default_relative: Fallback relative path from the standard dataset layout.
    override: Optional explicit CLI override path.

  Returns:
    Resolved absolute Path object.
  """
  if override is not None:
    return override.expanduser().resolve()
  raw_value = configured_path if configured_path is not None else default_relative
  candidate = Path(raw_value).expanduser()
  if candidate.is_absolute():
    return candidate.resolve()
  return (base_dir / candidate).resolve()


def _validate_grid_config(grid: GridConfig) -> None:
  """Validates mathematical consistency of the virtual quadtree grid config.

  Args:
    grid: Parsed grid configuration.

  Raises:
    ValueError: If any hierarchy, stride, overlap, or dimension parameter is
      inconsistent.
  """
  if grid.root_size_m <= 0 or grid.final_size_m <= 0:
    raise ValueError("Grid root_size_m and final_size_m must be positive.")
  if grid.hierarchy.depth < 0:
    raise ValueError("Grid hierarchy depth must be non-negative.")

  expected_final = grid.root_size_m / (2**grid.hierarchy.depth)
  if abs(expected_final - grid.final_size_m) > 1e-9:
    raise ValueError(
        f"Inconsistent grid dimensions: root_size_m / 2^{grid.hierarchy.depth} "
        f"= {expected_final}, expected final_size_m = {grid.final_size_m}."
    )

  expected_sizes = tuple(
      grid.root_size_m / (2**level) for level in range(grid.hierarchy.depth + 1)
  )
  if len(grid.hierarchy.sizes_m) != len(expected_sizes) or any(
      abs(actual - expected) > 1e-9
      for actual, expected in zip(grid.hierarchy.sizes_m, expected_sizes)
  ):
    raise ValueError(
        f"Grid hierarchy sizes_m {grid.hierarchy.sizes_m} do not match "
        f"expected progression {expected_sizes}."
    )

  if grid.overlap_m != 0:
    raise ValueError(
        f"Grid overlap_m must be 0 for non-overlapping AOIs, got {grid.overlap_m}."
    )
  if abs(grid.stride_m - grid.final_size_m) > 1e-9:
    raise ValueError(
        f"Grid stride_m ({grid.stride_m}) must equal final_size_m "
        f"({grid.final_size_m})."
    )


def load_inventory_config(
    config_path: str | Path,
    *,
    processes_shapefile: Path | None = None,
    fluvial_list: Path | None = None,
    mining_raster: Path | None = None,
    biome_vector: Path | None = None,
    negative_points: Path | None = None,
    output_gpkg: Path | None = None,
) -> InventoryConfig:
  """Loads and validates the global inventory YAML configuration.

  Args:
    config_path: Path to the global `config.yaml` file.
    processes_shapefile: Optional override for the mining processes shapefile.
    fluvial_list: Optional override for the fluvial process IDs text file.
    mining_raster: Optional override for the 2023 mining surface raster.
    biome_vector: Optional override for the IBGE biome boundary vector file.
    negative_points: Optional override for manually annotated negative points.
    output_gpkg: Optional override for the output GeoPackage path.

  Returns:
    A validated InventoryConfig instance.

  Raises:
    FileNotFoundError: If `config_path` does not exist.
    ValueError: If required YAML sections are missing or invalid.
  """
  resolved_config_path = Path(config_path).expanduser().resolve()
  if not resolved_config_path.is_file():
    raise FileNotFoundError(f"Configuration file not found: {resolved_config_path}")

  with resolved_config_path.open("r", encoding="utf-8") as handle:
    raw = yaml.safe_load(handle)

  if not isinstance(raw, dict):
    raise ValueError("Configuration YAML must define a top-level mapping.")

  base_dir = resolved_config_path.parent
  paths_section = raw.get("paths", {}) or {}

  dataset_raw = raw["dataset"]
  dataset = DatasetMetadataConfig(
      name=str(dataset_raw["name"]),
      version=str(dataset_raw["version"]),
      biome=str(dataset_raw["biome"]),
  )

  sources_raw = raw["sources"]
  proc_raw = sources_raw["processes"]
  mining_raw = sources_raw["mining_map"]
  biome_raw = sources_raw["biome"]
  neg_raw = sources_raw.get("negative_points")

  negative_points_cfg: NegativePointsSourceConfig | None = None
  if neg_raw is not None or negative_points is not None:
    neg_dict = neg_raw if isinstance(neg_raw, dict) else {}
    negative_points_cfg = NegativePointsSourceConfig(
        provider=str(neg_dict.get("provider", "Manual")),
        vector_path=_resolve_path(
            base_dir,
            neg_dict.get("path") or paths_section.get("negative_points"),
            DEFAULT_RELATIVE_PATHS["negative_points"],
            override=negative_points,
        ),
    )

  sources = SourcesConfig(
      processes=ProcessSourceConfig(
          provider=str(proc_raw["provider"]),
          product=str(proc_raw["product"]),
          version=str(proc_raw["version"]),
          export_date=str(proc_raw["export_date"]),
          initial_year=int(proc_raw["initial_year"]),
          final_year=int(proc_raw["final_year"]),
          shapefile_path=_resolve_path(
              base_dir,
              proc_raw.get("path") or paths_section.get("processes_shapefile"),
              DEFAULT_RELATIVE_PATHS["processes_shapefile"],
              override=processes_shapefile,
          ),
          fluvial_list_path=_resolve_path(
              base_dir,
              proc_raw.get("fluvial_list_path")
              or paths_section.get("fluvial_list"),
              DEFAULT_RELATIVE_PATHS["fluvial_list"],
              override=fluvial_list,
          ),
      ),
      mining_map=MiningMapSourceConfig(
          provider=str(mining_raw["provider"]),
          year=int(mining_raw["year"]),
          spatial_resolution_m=float(mining_raw["spatial_resolution_m"]),
          collection=(
              str(mining_raw["collection"])
              if mining_raw.get("collection") is not None
              else None
          ),
          raster_path=_resolve_path(
              base_dir,
              mining_raw.get("path") or paths_section.get("mining_raster"),
              DEFAULT_RELATIVE_PATHS["mining_raster"],
              override=mining_raster,
          ),
      ),
      biome=BiomeSourceConfig(
          provider=str(biome_raw["provider"]),
          version=(
              str(biome_raw["version"])
              if biome_raw.get("version") is not None
              else None
          ),
          vector_path=_resolve_path(
              base_dir,
              biome_raw.get("path") or paths_section.get("biome_vector"),
              DEFAULT_RELATIVE_PATHS["biome_vector"],
              override=biome_vector,
          ),
      ),
      negative_points=negative_points_cfg,
  )

  grid_raw = raw["grid"]
  hier_raw = grid_raw["hierarchy"]
  grid = GridConfig(
      crs=str(grid_raw["crs"]),
      origin_x=float(grid_raw["origin_x"]),
      origin_y=float(grid_raw["origin_y"]),
      root_size_m=float(grid_raw["root_size_m"]),
      final_size_m=float(grid_raw["final_size_m"]),
      hierarchy=GridHierarchyConfig(
          type=str(hier_raw["type"]),
          depth=int(hier_raw["depth"]),
          sizes_m=tuple(float(v) for v in hier_raw["sizes_m"]),
      ),
      overlap_m=float(grid_raw["overlap_m"]),
      stride_m=float(grid_raw["stride_m"]),
  )
  _validate_grid_config(grid)

  sel_raw = raw["selection"]
  selection = SelectionConfig(
      method=str(sel_raw["method"]),
      intersection=str(sel_raw["intersection"]),
      exclude_fluvial_processes=bool(sel_raw["exclude_fluvial_processes"]),
      preserve_square_geometry=bool(sel_raw["preserve_square_geometry"]),
      clip_aoi_to_biome=bool(sel_raw["clip_aoi_to_biome"]),
  )

  out_raw = raw.get("output", {}) or {}
  output = OutputConfig(
      inventory_gpkg_path=_resolve_path(
          base_dir,
          out_raw.get("inventory_gpkg") or paths_section.get("inventory_gpkg"),
          DEFAULT_RELATIVE_PATHS["inventory_gpkg"],
          override=output_gpkg,
      ),
      processes_layer=str(
          out_raw.get("processes_layer", DEFAULT_PROCESSES_LAYER)
      ),
      aoi_layer=str(out_raw.get("aoi_layer", DEFAULT_AOI_LAYER)),
      negative_aoi_layer=str(
          out_raw.get("negative_aoi_layer", DEFAULT_NEGATIVE_AOI_LAYER)
      ),
  )

  return InventoryConfig(
      dataset=dataset,
      sources=sources,
      grid=grid,
      selection=selection,
      output=output,
      config_dir=base_dir,
      raw_config=raw,
  )
