"""Modular pilot acquisition, preprocessing, quality, and reporting package (P01–P08)."""

from __future__ import annotations

from acquisition.config import PilotConfig, load_pilot_config
from acquisition.export import (
    FLAG_CLOUD,
    FLAG_DEFECT,
    FLAG_SHADOW,
    FLAG_SNOW_ICE,
    FLAG_UNKNOWN,
    ExportedAttemptFiles,
    QualityMasksResult,
    audit_pair_geometry,
    build_quality_masks,
    export_and_verify_attempt,
)
from acquisition.geometry import (
    AlignedBand,
    TargetGridSpec,
    align_categorical_band,
    align_continuous_band,
    build_target_grid,
    compute_conservative_support_mask,
    compute_source_valid_mask,
)
from acquisition.hub_server import make_acquisition_hub_handler, serve_acquisition_hub
from acquisition.manifest_export import (
    DUALSTEM_MANIFEST_COLUMNS,
    export_dualstem_manifest,
    validate_dualstem_manifest,
)
from acquisition.pilot import (
    ORDER_PRESETS,
    PILOT_QUOTAS,
    PilotSelectionResult,
    format_attempt_id,
    format_sample_id,
    plan_pilot,
    select_pilot_manifest,
    sort_manifest_by_order,
)
from acquisition.pipeline import PilotRunSummary, run_pilot_pipeline
from acquisition.presets import (
    ALL_PRESETS,
    STAC_PRESETS,
    XYZ_PRESETS,
    AcquisitionPreset,
    get_acquisition_preset,
    list_acquisition_presets,
)
from acquisition.radiometry import (
    CBERS_BAND_NAMES,
    SENTINEL_BAND_NAMES,
    BandStatsRecord,
    FillAndScaleResult,
    ResolvedEncoding,
    check_nodata_limit,
    check_nodata_limit_1pct,
    decode_sentinel_band_float64,
    fill_and_scale,
    fuse_cbers_and_audit,
    resolve_sentinel_encoding,
    verify_cbers_10bit_coding,
)
from acquisition.report import build_pilot_reports
from acquisition.stac_client import (
    CloudAuditInfo,
    RawAssetRecord,
    acquire_raw_window,
    compute_native_window_with_halo,
    inspect_cloud_metadata,
    resolve_and_archive_stac_item,
)
from acquisition.unified_config import (
    ExecutionConfig,
    InventoryInputConfig,
    OutputOptionsConfig,
    PilotOptionsConfig,
    ProviderTargetConfig,
    UnifiedAcquisitionConfig,
    create_default_unified_config,
    load_unified_config,
    save_unified_config,
)
from acquisition.unified_engine import (
    AcquisitionProgress,
    UnifiedRunSummary,
    inspect_inventory_manifest,
    plan_unified_acquisition,
    run_unified_acquisition,
)

__all__ = [
    "AlignedBand",
    "BandStatsRecord",
    "CBERS_BAND_NAMES",
    "CloudAuditInfo",
    "DUALSTEM_MANIFEST_COLUMNS",
    "ExportedAttemptFiles",
    "FLAG_CLOUD",
    "FLAG_DEFECT",
    "FLAG_SHADOW",
    "FLAG_SNOW_ICE",
    "FLAG_UNKNOWN",
    "FillAndScaleResult",
    "ORDER_PRESETS",
    "PILOT_QUOTAS",
    "PilotConfig",
    "PilotRunSummary",
    "PilotSelectionResult",
    "QualityMasksResult",
    "RawAssetRecord",
    "ResolvedEncoding",
    "SENTINEL_BAND_NAMES",
    "TargetGridSpec",
    "acquire_raw_window",
    "align_categorical_band",
    "align_continuous_band",
    "audit_pair_geometry",
    "build_pilot_reports",
    "build_quality_masks",
    "build_target_grid",
    "check_nodata_limit",
    "check_nodata_limit_1pct",
    "compute_conservative_support_mask",
    "compute_native_window_with_halo",
    "compute_source_valid_mask",
    "decode_sentinel_band_float64",
    "export_and_verify_attempt",
    "export_dualstem_manifest",
    "fill_and_scale",
    "format_attempt_id",
    "format_sample_id",
    "fuse_cbers_and_audit",
    "inspect_cloud_metadata",
    "load_pilot_config",
    "plan_pilot",
    "resolve_and_archive_stac_item",
    "resolve_sentinel_encoding",
    "run_pilot_pipeline",
    "select_pilot_manifest",
    "sort_manifest_by_order",
    "validate_dualstem_manifest",
    "verify_cbers_10bit_coding",
]
