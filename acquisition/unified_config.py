"""Unified YAML/JSON configuration schema for STAC and XYZ/Quadkey acquisition.

Connects directly to outputs of the modular Inventory Hub (`inventory_manifest`,
`inventory.gpkg`), legacy `sampling_plan.gpkg`, or custom vector layers, and
produces runs directly compatible with `geo-tools/review`.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from acquisition.presets import AcquisitionPreset, get_acquisition_preset

VALID_PROTOCOLS = ("stac", "xyz")
VALID_RESOLUTION_MODES = ("meters", "pixels")
VALID_DTYPES = ("float32", "uint8", "uint16")
VALID_NORMALIZATIONS = (
    "auto",
    "fixed_10bit",
    "s2_reflectance",
    "scale_offset",
    "uint8_unit",
    "raw",
)
VALID_RESAMPLINGS = ("cubic", "bilinear", "lanczos", "nearest")
VALID_ORDERS = ("manifest", "by_sensor", "by_split")


def _to_portable_path(path: Path, base_dir: Path) -> str:
  try:
    return os.path.relpath(path.expanduser().resolve(), base_dir.expanduser().resolve())
  except ValueError:
    return str(path)


def _resolve_path(raw: str | Path, base_dir: Path) -> Path:
  cand = Path(raw).expanduser()
  if cand.is_absolute():
    return cand.resolve()
  return (base_dir / cand).resolve()


@dataclass
class InventoryInputConfig:
  """Input manifest or vector file defining AOIs to acquire."""

  manifest_path: Path | None = None
  layer: str | None = None
  target_crs: str | None = None  # None = inherit from manifest/vector
  splits_filter: list[str] = field(default_factory=list)
  classes_filter: list[str] = field(default_factory=list)
  sensors_filter: list[str] = field(default_factory=list)
  respect_manifest_sensor: bool = True  # Only acquire matching sensor rows when present

  def to_dict(self, base_dir: Path) -> dict[str, Any]:
    return {
        "manifest_path": (
            _to_portable_path(self.manifest_path, base_dir)
            if self.manifest_path is not None
            else None
        ),
        "layer": self.layer,
        "target_crs": self.target_crs,
        "splits_filter": list(self.splits_filter),
        "classes_filter": list(self.classes_filter),
        "sensors_filter": list(self.sensors_filter),
        "respect_manifest_sensor": self.respect_manifest_sensor,
    }

  @classmethod
  def from_dict(cls, data: dict[str, Any] | None, base_dir: Path) -> InventoryInputConfig:
    raw = data or {}
    mp = raw.get("manifest_path")
    return cls(
        manifest_path=_resolve_path(mp, base_dir) if mp else None,
        layer=str(raw["layer"]).strip() if raw.get("layer") else None,
        target_crs=str(raw["target_crs"]).strip() if raw.get("target_crs") else None,
        splits_filter=[str(s).strip() for s in (raw.get("splits_filter") or []) if str(s).strip()],
        classes_filter=[
            str(s).strip() for s in (raw.get("classes_filter") or []) if str(s).strip()
        ],
        sensors_filter=[
            str(s).strip() for s in (raw.get("sensors_filter") or []) if str(s).strip()
        ],
        respect_manifest_sensor=bool(raw.get("respect_manifest_sensor", True)),
    )


@dataclass
class ProviderTargetConfig:
  """Customizable STAC or XYZ acquisition target for a single satellite/provider."""

  name: str
  protocol: str = "stac"  # "stac" | "xyz"
  preset_id: str | None = None
  sensor_id: str = ""
  display_name: str = ""
  enabled: bool = True

  # Resolution control: either meters (GSD) or exact pixels (width_px x height_px)
  resolution_mode: str = "meters"  # "meters" | "pixels"
  gsd_m: float = 10.0
  width_px: int = 512
  height_px: int = 512
  resampling: str = "cubic"

  # Radiometry & bands
  bands: list[str] = field(default_factory=list)
  band_assets: dict[str, str] = field(default_factory=dict)  # logical -> STAC asset key
  output_dtype: str = "float32"
  normalization: str = "auto"
  scale: float | None = None
  offset: float | None = None
  expected_dn_max: float | None = None
  pansharpen: bool = False
  pan_asset_key: str | None = None
  scl_asset_key: str | None = None

  # STAC settings
  stac_url: str | None = None
  collection: str | None = None
  cog_mirror_base_url: str | None = None
  start_date: str = "2023-07-01"
  end_date: str = "2023-10-01"
  max_cloud_cover_pct: float | None = 20.0
  screen_previews: bool = True
  enable_substitution: bool = True
  max_nodata_fraction: float = 0.01
  idw_fill_enabled: bool = True
  idw_max_distance_m: float = 10.0

  # XYZ/Quadkey settings
  xyz_provider: str | None = None
  xyz_style: str | None = None
  url_template: str | None = None
  subdomains: list[str] = field(default_factory=list)
  zoom: int | str = "auto"
  api_key: str | None = None
  requests_per_second: float = 6.0

  def __post_init__(self) -> None:
    preset: AcquisitionPreset | None = (
        get_acquisition_preset(self.preset_id) if self.preset_id else None
    )
    if preset is not None:
      self.protocol = preset.protocol
      if not self.sensor_id:
        self.sensor_id = preset.sensor_id
      if not self.display_name:
        self.display_name = preset.display_name
      if not self.band_assets and preset.available_bands:
        self.band_assets = dict(preset.available_bands)
      if not self.bands and preset.default_bands:
        self.bands = list(preset.default_bands)
      if self.protocol == "stac":
        self.stac_url = self.stac_url or preset.stac_url
        self.collection = self.collection or preset.collection
        if self.cog_mirror_base_url is None and preset.cog_mirror_base_url:
          self.cog_mirror_base_url = preset.cog_mirror_base_url
        if self.pan_asset_key is None:
          self.pan_asset_key = preset.pan_asset_key
        if self.scl_asset_key is None:
          self.scl_asset_key = preset.scl_asset_key
        if self.expected_dn_max is None:
          self.expected_dn_max = preset.expected_dn_max
        if self.scale is None:
          self.scale = preset.default_scale
        if self.offset is None:
          self.offset = preset.default_offset
      else:
        self.xyz_provider = self.xyz_provider or preset.xyz_provider
        self.xyz_style = self.xyz_style or preset.xyz_style
        self.url_template = self.url_template or preset.url_template
        if not self.subdomains and preset.subdomains:
          self.subdomains = list(preset.subdomains)
    if not self.sensor_id:
      self.sensor_id = self.name.strip().lower()
    if not self.display_name:
      self.display_name = self.name

  def validate(self) -> None:
    if not self.name.strip():
      raise ValueError("ProviderTargetConfig.name must be non-empty.")
    if self.protocol not in VALID_PROTOCOLS:
      raise ValueError(f"Invalid protocol={self.protocol!r}; expected {VALID_PROTOCOLS}.")
    if self.resolution_mode not in VALID_RESOLUTION_MODES:
      raise ValueError(
          f"Invalid resolution_mode={self.resolution_mode!r}; expected {VALID_RESOLUTION_MODES}."
      )
    if self.resolution_mode == "meters" and self.gsd_m <= 0.0:
      raise ValueError(f"gsd_m must be > 0 for provider {self.name!r}.")
    if self.resolution_mode == "pixels" and (self.width_px < 16 or self.height_px < 16):
      raise ValueError(f"width_px/height_px must be >= 16 for provider {self.name!r}.")
    if self.output_dtype not in VALID_DTYPES:
      raise ValueError(f"Invalid output_dtype={self.output_dtype!r}; expected {VALID_DTYPES}.")
    if self.normalization not in VALID_NORMALIZATIONS:
      raise ValueError(
          f"Invalid normalization={self.normalization!r}; expected {VALID_NORMALIZATIONS}."
      )
    if self.resampling not in VALID_RESAMPLINGS:
      raise ValueError(f"Invalid resampling={self.resampling!r}; expected {VALID_RESAMPLINGS}.")
    if self.protocol == "stac":
      if not self.stac_url or not self.collection:
        raise ValueError(f"STAC provider {self.name!r} requires stac_url and collection.")
      if not self.bands:
        raise ValueError(f"STAC provider {self.name!r} requires at least one band.")
    else:
      if not self.xyz_provider and not self.url_template:
        raise ValueError(f"XYZ provider {self.name!r} requires xyz_provider or url_template.")

  def to_dict(self) -> dict[str, Any]:
    return {
        "name": self.name,
        "protocol": self.protocol,
        "preset_id": self.preset_id,
        "sensor_id": self.sensor_id,
        "display_name": self.display_name,
        "enabled": self.enabled,
        "resolution_mode": self.resolution_mode,
        "gsd_m": self.gsd_m,
        "width_px": self.width_px,
        "height_px": self.height_px,
        "resampling": self.resampling,
        "bands": list(self.bands),
        "band_assets": dict(self.band_assets),
        "output_dtype": self.output_dtype,
        "normalization": self.normalization,
        "scale": self.scale,
        "offset": self.offset,
        "expected_dn_max": self.expected_dn_max,
        "pansharpen": self.pansharpen,
        "pan_asset_key": self.pan_asset_key,
        "scl_asset_key": self.scl_asset_key,
        "stac_url": self.stac_url,
        "collection": self.collection,
        "cog_mirror_base_url": self.cog_mirror_base_url,
        "start_date": self.start_date,
        "end_date": self.end_date,
        "max_cloud_cover_pct": self.max_cloud_cover_pct,
        "screen_previews": self.screen_previews,
        "enable_substitution": self.enable_substitution,
        "max_nodata_fraction": self.max_nodata_fraction,
        "idw_fill_enabled": self.idw_fill_enabled,
        "idw_max_distance_m": self.idw_max_distance_m,
        "xyz_provider": self.xyz_provider,
        "xyz_style": self.xyz_style,
        "url_template": self.url_template,
        "subdomains": list(self.subdomains),
        "zoom": self.zoom,
        "api_key": self.api_key,
        "requests_per_second": self.requests_per_second,
    }

  @classmethod
  def from_preset(
      cls,
      preset_id: str,
      *,
      name: str | None = None,
      **overrides: Any,
  ) -> ProviderTargetConfig:
    preset = get_acquisition_preset(preset_id)
    if preset is None:
      raise ValueError(f"Unknown acquisition preset: {preset_id!r}")
    base: dict[str, Any] = {
        "name": name or preset.preset_id,
        "protocol": preset.protocol,
        "preset_id": preset.preset_id,
        "sensor_id": preset.sensor_id,
        "display_name": preset.display_name,
        "resolution_mode": "meters",
        "gsd_m": preset.default_gsd_m,
        "output_dtype": preset.default_dtype,
        "normalization": preset.default_normalization,
        "bands": list(preset.default_bands),
        "band_assets": dict(preset.available_bands),
        "pansharpen": preset.default_pansharpen,
        "pan_asset_key": preset.pan_asset_key,
        "scl_asset_key": preset.scl_asset_key,
        "expected_dn_max": preset.expected_dn_max,
        "scale": preset.default_scale,
        "offset": preset.default_offset,
        "stac_url": preset.stac_url,
        "collection": preset.collection,
        "cog_mirror_base_url": preset.cog_mirror_base_url,
        "xyz_provider": preset.xyz_provider,
        "xyz_style": preset.xyz_style,
        "url_template": preset.url_template,
        "subdomains": list(preset.subdomains),
        "zoom": preset.default_zoom,
        "requests_per_second": preset.default_rps,
        "resampling": "bilinear" if preset.protocol == "xyz" else "cubic",
    }
    base.update(overrides)
    return cls(**base)

  @classmethod
  def from_dict(cls, data: dict[str, Any]) -> ProviderTargetConfig:
    preset_id = str(data["preset_id"]).strip().lower() if data.get("preset_id") else None
    zoom_raw = data.get("zoom", "auto")
    zoom_val: int | str = (
        "auto"
        if str(zoom_raw).strip().lower() == "auto"
        else int(zoom_raw)
    )
    return cls(
        name=str(data["name"]).strip(),
        protocol=str(data.get("protocol", "stac")).strip().lower(),
        preset_id=preset_id,
        sensor_id=str(data.get("sensor_id", "")).strip().lower(),
        display_name=str(data.get("display_name", "")).strip(),
        enabled=bool(data.get("enabled", True)),
        resolution_mode=str(data.get("resolution_mode", "meters")).strip().lower(),
        gsd_m=float(data.get("gsd_m", 10.0)),
        width_px=int(data.get("width_px", 512)),
        height_px=int(data.get("height_px", 512)),
        resampling=str(data.get("resampling", "cubic")).strip().lower(),
        bands=[str(b).strip() for b in (data.get("bands") or []) if str(b).strip()],
        band_assets={str(k): str(v) for k, v in (data.get("band_assets") or {}).items()},
        output_dtype=str(data.get("output_dtype", "float32")).strip().lower(),
        normalization=str(data.get("normalization", "auto")).strip().lower(),
        scale=float(data["scale"]) if data.get("scale") is not None else None,
        offset=float(data["offset"]) if data.get("offset") is not None else None,
        expected_dn_max=(
            float(data["expected_dn_max"]) if data.get("expected_dn_max") is not None else None
        ),
        pansharpen=bool(data.get("pansharpen", False)),
        pan_asset_key=str(data["pan_asset_key"]) if data.get("pan_asset_key") else None,
        scl_asset_key=str(data["scl_asset_key"]) if data.get("scl_asset_key") else None,
        stac_url=str(data["stac_url"]).strip() if data.get("stac_url") else None,
        collection=str(data["collection"]).strip() if data.get("collection") else None,
        cog_mirror_base_url=(
            str(data["cog_mirror_base_url"]).strip() if data.get("cog_mirror_base_url") else None
        ),
        start_date=str(data.get("start_date", "2023-07-01")).strip(),
        end_date=str(data.get("end_date", "2023-10-01")).strip(),
        max_cloud_cover_pct=(
            float(data["max_cloud_cover_pct"])
            if data.get("max_cloud_cover_pct") is not None
            else None
        ),
        screen_previews=bool(data.get("screen_previews", True)),
        enable_substitution=bool(data.get("enable_substitution", True)),
        max_nodata_fraction=float(data.get("max_nodata_fraction", 0.01)),
        idw_fill_enabled=bool(data.get("idw_fill_enabled", True)),
        idw_max_distance_m=float(data.get("idw_max_distance_m", 10.0)),
        xyz_provider=str(data["xyz_provider"]).strip().lower() if data.get("xyz_provider") else None,
        xyz_style=str(data["xyz_style"]).strip().lower() if data.get("xyz_style") else None,
        url_template=str(data["url_template"]).strip() if data.get("url_template") else None,
        subdomains=[str(s) for s in (data.get("subdomains") or [])],
        zoom=zoom_val,
        api_key=str(data["api_key"]).strip() if data.get("api_key") else None,
        requests_per_second=float(data.get("requests_per_second", 6.0)),
    )


@dataclass
class PilotOptionsConfig:
  """Optional reproducible pilot subset before committing to a full acquisition."""

  enabled: bool = False
  max_aois: int = 20
  seed: int = 42
  stratify_by: list[str] = field(default_factory=lambda: ["split", "class_label"])
  prefer_paired: bool = True

  def validate(self) -> None:
    if self.max_aois < 1:
      raise ValueError(f"pilot.max_aois must be >= 1, got {self.max_aois}.")

  def to_dict(self) -> dict[str, Any]:
    return {
        "enabled": self.enabled,
        "max_aois": self.max_aois,
        "seed": self.seed,
        "stratify_by": list(self.stratify_by),
        "prefer_paired": self.prefer_paired,
    }

  @classmethod
  def from_dict(cls, data: dict[str, Any] | None) -> PilotOptionsConfig:
    raw = data or {}
    return cls(
        enabled=bool(raw.get("enabled", False)),
        max_aois=int(raw.get("max_aois", 20)),
        seed=int(raw.get("seed", 42)),
        stratify_by=[str(s) for s in (raw.get("stratify_by") or ["split", "class_label"])],
        prefer_paired=bool(raw.get("prefer_paired", True)),
    )


@dataclass
class OutputOptionsConfig:
  """Controls raw retention, metadata columns, previews, compression, and review hub."""

  keep_raw: bool = True
  keep_tile_cache: bool = True
  save_metadata_columns: list[str] | None = None
  generate_previews: bool = True
  preview_size_px: int = 384
  build_review_workspace: bool = True
  compression: str = "DEFLATE"
  tiled: bool = True
  block_size: int = 256

  def to_dict(self) -> dict[str, Any]:
    return {
        "keep_raw": self.keep_raw,
        "keep_tile_cache": self.keep_tile_cache,
        "save_metadata_columns": self.save_metadata_columns,
        "generate_previews": self.generate_previews,
        "preview_size_px": self.preview_size_px,
        "build_review_workspace": self.build_review_workspace,
        "compression": self.compression,
        "tiled": self.tiled,
        "block_size": self.block_size,
    }

  @classmethod
  def from_dict(cls, data: dict[str, Any] | None) -> OutputOptionsConfig:
    raw = data or {}
    cols = raw.get("save_metadata_columns")
    return cls(
        keep_raw=bool(raw.get("keep_raw", True)),
        keep_tile_cache=bool(raw.get("keep_tile_cache", True)),
        save_metadata_columns=[str(c) for c in cols] if isinstance(cols, list) else None,
        generate_previews=bool(raw.get("generate_previews", True)),
        preview_size_px=int(raw.get("preview_size_px", 384)),
        build_review_workspace=bool(raw.get("build_review_workspace", True)),
        compression=str(raw.get("compression", "DEFLATE")).upper(),
        tiled=bool(raw.get("tiled", True)),
        block_size=int(raw.get("block_size", 256)),
    )


@dataclass
class ExecutionConfig:
  """Concurrency, retry, resume, and ordering parameters."""

  workers: int = 4
  tile_workers: int = 4
  resume: bool = True
  max_retries: int = 3
  retry_wait_s: float = 15.0
  timeout_s: float = 120.0
  order: str = "manifest"

  def validate(self) -> None:
    if self.workers < 1 or self.tile_workers < 1:
      raise ValueError("workers and tile_workers must be >= 1.")
    if self.order not in VALID_ORDERS:
      raise ValueError(f"Invalid order={self.order!r}; expected {VALID_ORDERS}.")

  def to_dict(self) -> dict[str, Any]:
    return {
        "workers": self.workers,
        "tile_workers": self.tile_workers,
        "resume": self.resume,
        "max_retries": self.max_retries,
        "retry_wait_s": self.retry_wait_s,
        "timeout_s": self.timeout_s,
        "order": self.order,
    }

  @classmethod
  def from_dict(cls, data: dict[str, Any] | None) -> ExecutionConfig:
    raw = data or {}
    return cls(
        workers=int(raw.get("workers", 4)),
        tile_workers=int(raw.get("tile_workers", 4)),
        resume=bool(raw.get("resume", True)),
        max_retries=int(raw.get("max_retries", 3)),
        retry_wait_s=float(raw.get("retry_wait_s", 15.0)),
        timeout_s=float(raw.get("timeout_s", 120.0)),
        order=str(raw.get("order", "manifest")).strip().lower(),
    )


@dataclass
class UnifiedAcquisitionConfig:
  """Top-level configuration for unified STAC + XYZ acquisition runs."""

  name: str = "unified_acquisition"
  output_dir: Path = field(default_factory=lambda: Path("acquisition_runs").resolve())
  tile_cache_dir: Path = field(default_factory=lambda: Path("tile_cache").resolve())
  inventory: InventoryInputConfig = field(default_factory=InventoryInputConfig)
  providers: list[ProviderTargetConfig] = field(default_factory=list)
  pilot: PilotOptionsConfig = field(default_factory=PilotOptionsConfig)
  output: OutputOptionsConfig = field(default_factory=OutputOptionsConfig)
  execution: ExecutionConfig = field(default_factory=ExecutionConfig)
  config_dir: Path = field(default_factory=lambda: Path.cwd())

  def validate(self) -> None:
    if not self.name.strip():
      raise ValueError("UnifiedAcquisitionConfig.name must be non-empty.")
    if self.inventory.manifest_path is None:
      raise ValueError("inventory.manifest_path is required.")
    enabled = [p for p in self.providers if p.enabled]
    if not enabled:
      raise ValueError("At least one enabled STAC or XYZ provider is required.")
    seen: set[str] = set()
    for p in self.providers:
      p.validate()
      if p.name in seen:
        raise ValueError(f"Duplicate provider name: {p.name!r}")
      seen.add(p.name)
    self.pilot.validate()
    self.execution.validate()

  def to_dict(self, base_dir: Path | None = None) -> dict[str, Any]:
    ref = base_dir or self.config_dir
    return {
        "schema_version": "acquisition_v1",
        "acquisition": {
            "name": self.name,
            "output_dir": _to_portable_path(self.output_dir, ref),
            "tile_cache_dir": _to_portable_path(self.tile_cache_dir, ref),
        },
        "inventory": self.inventory.to_dict(ref),
        "providers": [p.to_dict() for p in self.providers],
        "pilot": self.pilot.to_dict(),
        "output": self.output.to_dict(),
        "execution": self.execution.to_dict(),
    }

  @classmethod
  def from_dict(cls, raw: dict[str, Any], base_dir: Path) -> UnifiedAcquisitionConfig:
    acq = raw.get("acquisition") or {}
    return cls(
        name=str(acq.get("name", "unified_acquisition")).strip(),
        output_dir=_resolve_path(acq.get("output_dir", "acquisition_runs"), base_dir),
        tile_cache_dir=_resolve_path(acq.get("tile_cache_dir", "tile_cache"), base_dir),
        inventory=InventoryInputConfig.from_dict(raw.get("inventory"), base_dir),
        providers=[ProviderTargetConfig.from_dict(p) for p in (raw.get("providers") or [])],
        pilot=PilotOptionsConfig.from_dict(raw.get("pilot")),
        output=OutputOptionsConfig.from_dict(raw.get("output")),
        execution=ExecutionConfig.from_dict(raw.get("execution")),
        config_dir=base_dir,
    )


def create_default_unified_config(
    output_dir: str | Path = "acquisition_runs",
    *,
    base_dir: Path | None = None,
) -> UnifiedAcquisitionConfig:
  """Creates a ready-to-customize unified STAC + XYZ acquisition config."""
  ref = (base_dir or Path.cwd()).expanduser().resolve()
  return UnifiedAcquisitionConfig(
      name="multi_sensor_acquisition",
      output_dir=_resolve_path(output_dir, ref),
      tile_cache_dir=_resolve_path("tile_cache", ref),
      inventory=InventoryInputConfig(manifest_path=None),
      providers=[
          ProviderTargetConfig.from_preset("sentinel2", name="sentinel2"),
          ProviderTargetConfig.from_preset("cbers_aws", name="cbers_aws"),
          ProviderTargetConfig.from_preset("google_satellite", name="google_satellite", enabled=False),
      ],
      pilot=PilotOptionsConfig(enabled=True, max_aois=16, seed=42),
      output=OutputOptionsConfig(
          keep_raw=True,
          generate_previews=True,
          build_review_workspace=True,
      ),
      execution=ExecutionConfig(workers=4, tile_workers=4, resume=True),
      config_dir=ref,
  )


def load_unified_config(config_path: str | Path) -> UnifiedAcquisitionConfig:
  """Loads and validates a `UnifiedAcquisitionConfig` from YAML/JSON."""
  resolved = Path(config_path).expanduser().resolve()
  if not resolved.is_file():
    raise FileNotFoundError(f"Acquisition config not found: {resolved}")
  raw = yaml.safe_load(resolved.read_text(encoding="utf-8"))
  if not isinstance(raw, dict):
    raise ValueError("Acquisition configuration must be a YAML/JSON mapping.")
  cfg = UnifiedAcquisitionConfig.from_dict(raw, resolved.parent)
  cfg.validate()
  return cfg


def save_unified_config(
    cfg: UnifiedAcquisitionConfig,
    output_path: str | Path,
) -> Path:
  """Writes `cfg` as a portable YAML file."""
  resolved = Path(output_path).expanduser().resolve()
  resolved.parent.mkdir(parents=True, exist_ok=True)
  resolved.write_text(
      yaml.safe_dump(cfg.to_dict(base_dir=resolved.parent), sort_keys=False, allow_unicode=True),
      encoding="utf-8",
  )
  return resolved
