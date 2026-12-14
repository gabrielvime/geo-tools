"""Configuration loading and validation for the spatial sampling pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CBERS_STAC_URL = "https://data.inpe.br/bdc/stac/v1"
DEFAULT_SENTINEL_STAC_URL = "https://earth-search.aws.element84.com/v1"


@dataclass(frozen=True)
class RandomConfig:
  """Reproducibility parameters."""

  seed: int
  sort_key: str


@dataclass(frozen=True)
class InventoryInputConfig:
  """Read-only input GeoPackage inventory specification."""

  path: Path
  processes_layer: str
  positives_layer: str
  negatives_layer: str
  accepted_status: str


@dataclass(frozen=True)
class SamplingGridConfig:
  """Spatial grid constants shared with the geographic inventory."""

  crs: str
  origin_x: float
  origin_y: float
  aoi_size_m: float
  root_size_m: float


@dataclass(frozen=True)
class GeographicGroupingConfig:
  """Parameters governing L3 blocking and indivisible geographic groups."""

  block_level: int
  block_size_m: float
  cells_per_block_side: int
  minimum_distance_m: float
  connectivity: int
  enforce_block_exclusivity: bool
  enforce_process_dependency: bool
  initial_sources: tuple[str, ...]


@dataclass(frozen=True)
class SamplingTargetsConfig:
  """Global dataset location and image quotas."""

  positive_locations: int
  negative_locations: int
  total_locations: int
  total_images: int


@dataclass(frozen=True)
class SamplingRulesConfig:
  """Priority rules and reserve limits for candidate selection."""

  method: str
  positive_priority: dict[str, int]
  preserve_all_both: bool
  preserve_all_negatives: bool
  max_both_per_block: int | None
  max_process_per_block: int | None
  max_mapped_surface_per_block_initial: int
  targets: SamplingTargetsConfig
  preferred_source_counts: dict[str, int]


@dataclass(frozen=True)
class PartitionTargetConfig:
  """Location quotas and preferred source balance for a single split."""

  positive_locations: int
  negative_locations: int
  preferred_both: int
  preferred_process: int


@dataclass(frozen=True)
class PartitionsConfig:
  """Train/val/test partition quotas."""

  group_exclusive: bool
  train: PartitionTargetConfig
  val: PartitionTargetConfig
  test: PartitionTargetConfig

  def by_name(self) -> dict[str, PartitionTargetConfig]:
    """Returns mapping from split name to PartitionTargetConfig."""
    return {"train": self.train, "val": self.val, "test": self.test}


@dataclass(frozen=True)
class PairingConfig:
  """Cross-sensor pairing requirements in the test partition."""

  enabled: bool
  test_only: bool
  max_delta_days: int
  positive_pairs: int
  negative_pairs: int
  total_pairs: int


@dataclass(frozen=True)
class SensorSplitTargetsConfig:
  """Per-split exclusive image quotas for a single sensor."""

  train_positive: int
  train_negative: int
  val_positive: int
  val_negative: int
  test_exclusive_positive: int
  test_exclusive_negative: int


@dataclass(frozen=True)
class SensorTargetsConfig:
  """Per-sensor exclusive image quotas."""

  cbers: SensorSplitTargetsConfig
  sentinel: SensorSplitTargetsConfig


@dataclass(frozen=True)
class SensorAcquisitionConfig:
  """STAC catalog and product configuration for a single sensor."""

  collection: str
  stac_url: str
  resolution_m: float
  width_px: int
  height_px: int
  cog_mirror_base_url: str | None = None
  require_cog_mirror: bool = False


@dataclass(frozen=True)
class AcquisitionConfig:
  """Orbital acquisition time window and sensor STAC settings."""

  start_date: str
  end_date: str
  cbers: SensorAcquisitionConfig
  sentinel: SensorAcquisitionConfig


@dataclass(frozen=True)
class ReplacementConfig:
  """Replacement rules for rejected candidate AOIs."""

  preserve_split: bool
  preserve_class_candidate: bool
  verify_geographic_conflicts: bool
  priority: tuple[str, ...]


@dataclass(frozen=True)
class ValidationRulesConfig:
  """Flags controlling automated sampling validation checks."""

  require_unique_aois: bool
  require_unique_groups_per_split: bool
  require_no_spatial_overlap: bool
  require_minimum_distance: bool
  require_pairs_in_test: bool
  require_sensor_balance: bool


@dataclass(frozen=True)
class SamplingOutputsConfig:
  """Resolved output paths for all sampling artifacts."""

  sampling_dir: Path
  sampling_plan_gpkg: Path
  groups_parquet: Path
  selected_parquet: Path
  reserve_parquet: Path
  availability_parquet: Path
  acquisition_manifest_parquet: Path
  sampling_report_json: Path


@dataclass(frozen=True)
class SamplingConfig:
  """Complete validated configuration for the M01-M08 sampling pipeline."""

  dataset_name: str
  inventory_version: str
  random: RandomConfig
  inventory: InventoryInputConfig
  grid: SamplingGridConfig
  geographic_grouping: GeographicGroupingConfig
  sampling: SamplingRulesConfig
  partitions: PartitionsConfig
  pairing: PairingConfig
  sensor_targets: SensorTargetsConfig
  acquisition: AcquisitionConfig
  replacement: ReplacementConfig
  validation: ValidationRulesConfig
  outputs: SamplingOutputsConfig
  config_dir: Path
  raw_config: dict[str, Any]


def _resolve(base_dir: Path, path_value: str | Path) -> Path:
  """Resolves relative paths against `base_dir`."""
  candidate = Path(path_value).expanduser()
  if candidate.is_absolute():
    return candidate.resolve()
  return (base_dir / candidate).resolve()


def _parse_partition(raw_part: dict[str, Any]) -> PartitionTargetConfig:
  """Parses a single partition target block."""
  return PartitionTargetConfig(
      positive_locations=int(raw_part["positive_locations"]),
      negative_locations=int(raw_part["negative_locations"]),
      preferred_both=int(raw_part["preferred_both"]),
      preferred_process=int(raw_part["preferred_process"]),
  )


def _parse_sensor_targets(raw_sensor: dict[str, Any]) -> SensorSplitTargetsConfig:
  """Parses exclusive split quotas for one sensor."""
  return SensorSplitTargetsConfig(
      train_positive=int(raw_sensor["train"]["positive"]),
      train_negative=int(raw_sensor["train"]["negative"]),
      val_positive=int(raw_sensor["val"]["positive"]),
      val_negative=int(raw_sensor["val"]["negative"]),
      test_exclusive_positive=int(raw_sensor["test_exclusive"]["positive"]),
      test_exclusive_negative=int(raw_sensor["test_exclusive"]["negative"]),
  )


def load_sampling_config(config_path: str | Path) -> SamplingConfig:
  """Loads and validates the sampling pipeline configuration from YAML.

  Args:
    config_path: Path to `config.yaml`.

  Returns:
    Validated SamplingConfig instance.

  Raises:
    FileNotFoundError: If `config_path` does not exist.
    ValueError: If required keys or mathematical invariants are violated.
  """
  resolved_path = Path(config_path).expanduser().resolve()
  if not resolved_path.is_file():
    raise FileNotFoundError(f"Configuration file not found: {resolved_path}")

  with resolved_path.open("r", encoding="utf-8") as handle:
    raw = yaml.safe_load(handle)

  if not isinstance(raw, dict):
    raise ValueError("Configuration YAML must be a mapping.")

  base_dir = resolved_path.parent
  ds_raw = raw["dataset"]
  rnd_raw = raw["random"]
  inv_raw = raw["inventory"]
  grid_raw = raw["grid"]
  grp_raw = raw["geographic_grouping"]
  smp_raw = raw["sampling"]
  part_raw = raw["partitions"]
  pair_raw = raw["pairing"]
  st_raw = raw["sensor_targets"]
  acq_raw = raw["acquisition"]
  rep_raw = raw["replacement"]
  val_raw = raw["validation"]

  aoi_size_raw = (
      grid_raw["aoi_size_m"]
      if "aoi_size_m" in grid_raw
      else grid_raw["final_size_m"]
  )
  aoi_size = float(aoi_size_raw)
  grid = SamplingGridConfig(
      crs=str(grid_raw["crs"]),
      origin_x=float(grid_raw["origin_x"]),
      origin_y=float(grid_raw["origin_y"]),
      aoi_size_m=aoi_size,
      root_size_m=float(grid_raw["root_size_m"]),
  )

  grouping = GeographicGroupingConfig(
      block_level=int(grp_raw["block_level"]),
      block_size_m=float(grp_raw["block_size_m"]),
      cells_per_block_side=int(grp_raw["cells_per_block_side"]),
      minimum_distance_m=float(grp_raw["minimum_distance_m"]),
      connectivity=int(grp_raw["connectivity"]),
      enforce_block_exclusivity=bool(grp_raw["enforce_block_exclusivity"]),
      enforce_process_dependency=bool(grp_raw["enforce_process_dependency"]),
      initial_sources=tuple(str(s) for s in grp_raw["initial_sources"]),
  )

  expected_block_size = grid.aoi_size_m * grouping.cells_per_block_side
  if abs(expected_block_size - grouping.block_size_m) > 1e-6:
    raise ValueError(
        f"block_size_m ({grouping.block_size_m}) must equal "
        f"aoi_size_m * cells_per_block_side ({expected_block_size})."
    )

  targets_raw = smp_raw["targets"]
  targets = SamplingTargetsConfig(
      positive_locations=int(targets_raw["positive_locations"]),
      negative_locations=int(targets_raw["negative_locations"]),
      total_locations=int(targets_raw["total_locations"]),
      total_images=int(targets_raw["total_images"]),
  )

  sampling_rules = SamplingRulesConfig(
      method=str(smp_raw["method"]),
      positive_priority={
          str(k): int(v) for k, v in smp_raw["positive_priority"].items()
      },
      preserve_all_both=bool(smp_raw["preserve_all_both"]),
      preserve_all_negatives=bool(smp_raw["preserve_all_negatives"]),
      max_both_per_block=(
          int(smp_raw["max_both_per_block"])
          if smp_raw.get("max_both_per_block") is not None
          else None
      ),
      max_process_per_block=(
          int(smp_raw["max_process_per_block"])
          if smp_raw.get("max_process_per_block") is not None
          else None
      ),
      max_mapped_surface_per_block_initial=int(
          smp_raw["max_mapped_surface_per_block_initial"]
      ),
      targets=targets,
      preferred_source_counts={
          str(k): int(v) for k, v in smp_raw["preferred_source_counts"].items()
      },
  )

  partitions = PartitionsConfig(
      group_exclusive=bool(part_raw["group_exclusive"]),
      train=_parse_partition(part_raw["train"]),
      val=_parse_partition(part_raw["val"]),
      test=_parse_partition(part_raw["test"]),
  )

  pairing = PairingConfig(
      enabled=bool(pair_raw["enabled"]),
      test_only=bool(pair_raw["test_only"]),
      max_delta_days=int(pair_raw["max_delta_days"]),
      positive_pairs=int(pair_raw["positive_pairs"]),
      negative_pairs=int(pair_raw["negative_pairs"]),
      total_pairs=int(pair_raw["total_pairs"]),
  )

  sensor_targets = SensorTargetsConfig(
      cbers=_parse_sensor_targets(st_raw["cbers"]),
      sentinel=_parse_sensor_targets(st_raw["sentinel"]),
  )

  cbers_acq = acq_raw["cbers"]
  sentinel_acq = acq_raw["sentinel"]
  acquisition = AcquisitionConfig(
      start_date=str(acq_raw["start_date"]),
      end_date=str(acq_raw["end_date"]),
      cbers=SensorAcquisitionConfig(
          collection=str(cbers_acq["collection"]),
          stac_url=str(cbers_acq.get("stac_url", DEFAULT_CBERS_STAC_URL)),
          resolution_m=float(cbers_acq["resolution_m"]),
          width_px=int(cbers_acq["width_px"]),
          height_px=int(cbers_acq["height_px"]),
          cog_mirror_base_url=(
              str(cbers_acq["cog_mirror_base_url"])
              if cbers_acq.get("cog_mirror_base_url")
              else None
          ),
          require_cog_mirror=bool(cbers_acq.get("require_cog_mirror", False)),
      ),
      sentinel=SensorAcquisitionConfig(
          collection=str(sentinel_acq["collection"]),
          stac_url=str(sentinel_acq.get("stac_url", DEFAULT_SENTINEL_STAC_URL)),
          resolution_m=float(sentinel_acq["resolution_m"]),
          width_px=int(sentinel_acq["width_px"]),
          height_px=int(sentinel_acq["height_px"]),
          cog_mirror_base_url=(
              str(sentinel_acq["cog_mirror_base_url"])
              if sentinel_acq.get("cog_mirror_base_url")
              else None
          ),
          require_cog_mirror=bool(sentinel_acq.get("require_cog_mirror", False)),
      ),
  )

  replacement = ReplacementConfig(
      preserve_split=bool(rep_raw["preserve_split"]),
      preserve_class_candidate=bool(rep_raw["preserve_class_candidate"]),
      verify_geographic_conflicts=bool(rep_raw["verify_geographic_conflicts"]),
      priority=tuple(str(s) for s in rep_raw["priority"]),
  )

  validation = ValidationRulesConfig(
      require_unique_aois=bool(val_raw["require_unique_aois"]),
      require_unique_groups_per_split=bool(
          val_raw["require_unique_groups_per_split"]
      ),
      require_no_spatial_overlap=bool(val_raw["require_no_spatial_overlap"]),
      require_minimum_distance=bool(val_raw["require_minimum_distance"]),
      require_pairs_in_test=bool(val_raw["require_pairs_in_test"]),
      require_sensor_balance=bool(val_raw["require_sensor_balance"]),
  )

  sampling_dir = _resolve(base_dir, "metadata/sampling")
  outputs = SamplingOutputsConfig(
      sampling_dir=sampling_dir,
      sampling_plan_gpkg=sampling_dir / "sampling_plan.gpkg",
      groups_parquet=sampling_dir / "groups.parquet",
      selected_parquet=sampling_dir / "selected.parquet",
      reserve_parquet=sampling_dir / "reserve.parquet",
      availability_parquet=sampling_dir / "availability.parquet",
      acquisition_manifest_parquet=sampling_dir / "acquisition_manifest.parquet",
      sampling_report_json=_resolve(base_dir, "quality/sampling_report.json"),
  )

  inv_layers = inv_raw["layers"]
  inventory = InventoryInputConfig(
      path=_resolve(base_dir, inv_raw["path"]),
      processes_layer=str(inv_layers["processes"]),
      positives_layer=str(inv_layers["positives"]),
      negatives_layer=str(inv_layers["negatives"]),
      accepted_status=str(inv_raw["accepted_status"]),
  )

  return SamplingConfig(
      dataset_name=str(ds_raw["name"]),
      inventory_version=str(
          ds_raw.get("inventory_version", ds_raw.get("version", "1.0"))
      ),
      random=RandomConfig(
          seed=int(rnd_raw["seed"]),
          sort_key=str(rnd_raw["sort_key"]),
      ),
      inventory=inventory,
      grid=grid,
      geographic_grouping=grouping,
      sampling=sampling_rules,
      partitions=partitions,
      pairing=pairing,
      sensor_targets=sensor_targets,
      acquisition=acquisition,
      replacement=replacement,
      validation=validation,
      outputs=outputs,
      config_dir=base_dir,
      raw_config=raw,
  )
