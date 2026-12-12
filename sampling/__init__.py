"""Spatial sampling, geographic grouping, STAC availability, and sensor assignment."""

from sampling.assignment import (
    MANIFEST_COLUMNS,
    SENSOR_BOTH,
    SENSOR_CBERS,
    SENSOR_SENTINEL,
    SensorAssignmentResult,
    assign_sensors_and_build_manifest,
)
from sampling.availability import (
    AvailabilityResult,
    apply_availability_to_plan,
    check_partition_orbital_feasibility,
    query_stac_availability,
)
from sampling.config import SamplingConfig, load_sampling_config
from sampling.grouping import (
    GeographicGroupingResult,
    UnionFind,
    build_geographic_groups,
    cell_boundary_distance_m,
    format_group_id,
)
from sampling.inventory_loader import (
    CLASS_NEGATIVE,
    CLASS_POSITIVE,
    LoadedInventory,
    SAMPLING_PLAN_COLUMNS,
    SAMPLING_PLAN_LAYER,
    assign_l3_blocks,
    format_block_id,
    load_and_validate_inventory,
    parse_block_id,
    read_sampling_plan_gpkg,
    write_sampling_plan_gpkg,
)
from sampling.partitioning import PartitionSolution, solve_partition_milp
from sampling.selection import (
    LiveGeographicConflictChecker,
    PrioritySelectionResult,
    find_positive_replacement,
    select_priority_aois,
)
from sampling.validation import validate_sampling_outputs, write_sampling_report

__all__ = [
    "AvailabilityResult",
    "CLASS_NEGATIVE",
    "CLASS_POSITIVE",
    "GeographicGroupingResult",
    "LiveGeographicConflictChecker",
    "LoadedInventory",
    "MANIFEST_COLUMNS",
    "PartitionSolution",
    "PrioritySelectionResult",
    "SAMPLING_PLAN_COLUMNS",
    "SAMPLING_PLAN_LAYER",
    "SENSOR_BOTH",
    "SENSOR_CBERS",
    "SENSOR_SENTINEL",
    "SamplingConfig",
    "SensorAssignmentResult",
    "UnionFind",
    "apply_availability_to_plan",
    "assign_l3_blocks",
    "assign_sensors_and_build_manifest",
    "build_geographic_groups",
    "cell_boundary_distance_m",
    "check_partition_orbital_feasibility",
    "find_positive_replacement",
    "format_block_id",
    "format_group_id",
    "load_and_validate_inventory",
    "load_sampling_config",
    "parse_block_id",
    "query_stac_availability",
    "read_sampling_plan_gpkg",
    "select_priority_aois",
    "solve_partition_milp",
    "validate_sampling_outputs",
    "write_sampling_plan_gpkg",
    "write_sampling_report",
]
