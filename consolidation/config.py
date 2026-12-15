"""Configuration for the post-review dataset consolidation module.

All options are stored in a portable `consolidation_config.yaml` (paths are
written relative to the config file whenever possible).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

VALID_LINK_MODES = ("hardlink", "symlink", "copy")
VALID_SPLIT_STRATEGIES = ("auto", "keep", "dualstem", "grouped_random", "single")
VALID_EMPTY_POSITIVE_POLICIES = ("warn", "exclude", "relabel_negative")
VALID_LAYOUTS = ("dualstem", "by_split", "flat", "custom")
VALID_ARCHIVES = ("none", "zip", "tar.gz")
VALID_ML_FORMATS = ("dualstem", "csv", "parquet", "jsonl")
VALID_PATH_STYLES = ("relative", "absolute")

LAYOUT_PRESETS: dict[str, dict[str, str]] = {
    "dualstem": {
        "image": "processed/{sensor_folder}/{id}.tif",
        "mask": "annotations/masks/{sensor_folder}/{id}_mask.tif",
        "validity": "annotations/validity/{sensor_folder}/{id}_validity.tif",
        "vector": "annotations/vectors/{sensor_folder}/{id}_{kind}.gpkg",
        "stac": "raw/stac_items/{sensor_folder}/{stac_name}",
    },
    "by_split": {
        "image": "{split}/{sensor_folder}/images/{id}.tif",
        "mask": "{split}/{sensor_folder}/masks/{id}.tif",
        "validity": "{split}/{sensor_folder}/validity/{id}.tif",
        "vector": "{split}/{sensor_folder}/vectors/{id}_{kind}.gpkg",
        "stac": "{split}/{sensor_folder}/stac/{stac_name}",
    },
    "flat": {
        "image": "images/{id}.tif",
        "mask": "masks/{id}.tif",
        "validity": "validity/{id}.tif",
        "vector": "vectors/{id}_{kind}.gpkg",
        "stac": "stac/{stac_name}",
    },
}

DEFAULT_SENSOR_ALIASES: dict[str, str] = {
    "sentinel": "s2",
    "sentinel2": "s2",
    "sentinel-2": "s2",
    "cbers": "cbers",
    "cbers4a": "cbers",
}

DEFAULT_KEEP_COLUMNS: tuple[str, ...] = (
    "stac_item_id",
    "collection_id",
    "acquisition_datetime",
    "scene_cloud_cover_pct",
    "block_id",
    "source_type",
    "provider_name",
    "gsd_m",
    "bands",
)

CONFIG_FILENAME = "consolidation_config.yaml"


def slugify(text: str) -> str:
  """Returns a filesystem-safe lowercase slug."""
  slug = re.sub(r"[^a-zA-Z0-9._-]+", "_", str(text).strip()).strip("_").lower()
  return slug or "dataset"


def _to_portable(path: Path | None, base_dir: Path) -> str | None:
  if path is None:
    return None
  try:
    return os.path.relpath(path.expanduser().resolve(), base_dir.resolve())
  except ValueError:
    return str(path)


def _resolve(raw: Any, base_dir: Path) -> Path | None:
  if raw is None or not str(raw).strip():
    return None
  p = Path(str(raw).strip()).expanduser()
  return p.resolve() if p.is_absolute() else (base_dir / p).resolve()


@dataclass
class InclusionConfig:
  """Rules deciding which reviewed samples enter the final dataset."""

  decisions: list[str] = field(default_factory=lambda: ["accepted"])
  exclude_classes: list[str] = field(default_factory=lambda: ["out_of_scope", "ambiguous"])
  min_valid_fraction: float = 0.0
  warn_valid_fraction: float = 0.5
  empty_positive_policy: str = "warn"
  min_confidence: str = ""  # "", "low", "medium", "high"

  def to_dict(self) -> dict[str, Any]:
    return {
        "decisions": list(self.decisions),
        "exclude_classes": list(self.exclude_classes),
        "min_valid_fraction": self.min_valid_fraction,
        "warn_valid_fraction": self.warn_valid_fraction,
        "empty_positive_policy": self.empty_positive_policy,
        "min_confidence": self.min_confidence,
    }

  @classmethod
  def from_dict(cls, raw: dict[str, Any] | None) -> InclusionConfig:
    raw = raw or {}
    return cls(
        decisions=[str(v).lower() for v in raw.get("decisions") or ["accepted"]],
        exclude_classes=[
            str(v).lower() for v in raw.get("exclude_classes", ["out_of_scope", "ambiguous"]) or []
        ],
        min_valid_fraction=float(raw.get("min_valid_fraction", 0.0) or 0.0),
        warn_valid_fraction=float(raw.get("warn_valid_fraction", 0.5) or 0.0),
        empty_positive_policy=str(raw.get("empty_positive_policy") or "warn").lower(),
        min_confidence=str(raw.get("min_confidence") or "").lower(),
    )


@dataclass
class SplitConfig:
  """Final split resolution and audit options."""

  strategy: str = "auto"
  rename: dict[str, str] = field(default_factory=dict)
  ratios: dict[str, float] = field(
      default_factory=lambda: {"train": 0.7, "val": 0.15, "test": 0.15}
  )
  seed: int = 42
  spatial_leakage_m: float = 1000.0
  max_ratio_deviation: float = 0.05
  goals: dict[str, Any] | None = None

  def to_dict(self) -> dict[str, Any]:
    return {
        "strategy": self.strategy,
        "rename": dict(self.rename),
        "ratios": dict(self.ratios),
        "seed": self.seed,
        "spatial_leakage_m": self.spatial_leakage_m,
        "max_ratio_deviation": self.max_ratio_deviation,
        "goals": self.goals,
    }

  @classmethod
  def from_dict(cls, raw: dict[str, Any] | None) -> SplitConfig:
    raw = raw or {}
    ratios = raw.get("ratios") or {"train": 0.7, "val": 0.15, "test": 0.15}
    return cls(
        strategy=str(raw.get("strategy") or "auto").lower(),
        rename={str(k): str(v) for k, v in (raw.get("rename") or {}).items()},
        ratios={str(k): float(v) for k, v in ratios.items()},
        seed=int(raw.get("seed", 42)),
        spatial_leakage_m=float(raw.get("spatial_leakage_m", 1000.0) or 0.0),
        max_ratio_deviation=float(raw.get("max_ratio_deviation", 0.05) or 0.0),
        goals=raw.get("goals") or None,
    )


@dataclass
class MaskConfig:
  """Mask rasterization and verification options."""

  apply_manual_clouds: bool = True
  clear_auto_clouds_when_confirmed: bool = True
  ignore_index: int | None = None
  min_polygon_area_px: float = 4.0
  write_vectors: bool = True
  max_positive_mining_fraction: float = 0.95
  expected_grids: dict[str, dict[str, Any]] = field(default_factory=dict)

  def to_dict(self) -> dict[str, Any]:
    return {
        "apply_manual_clouds": self.apply_manual_clouds,
        "clear_auto_clouds_when_confirmed": self.clear_auto_clouds_when_confirmed,
        "ignore_index": self.ignore_index,
        "min_polygon_area_px": self.min_polygon_area_px,
        "write_vectors": self.write_vectors,
        "max_positive_mining_fraction": self.max_positive_mining_fraction,
        "expected_grids": dict(self.expected_grids),
    }

  @classmethod
  def from_dict(cls, raw: dict[str, Any] | None) -> MaskConfig:
    raw = raw or {}
    ign = raw.get("ignore_index")
    return cls(
        apply_manual_clouds=bool(raw.get("apply_manual_clouds", True)),
        clear_auto_clouds_when_confirmed=bool(raw.get("clear_auto_clouds_when_confirmed", True)),
        ignore_index=int(ign) if ign not in (None, "", "null") else None,
        min_polygon_area_px=float(raw.get("min_polygon_area_px", 4.0) or 0.0),
        write_vectors=bool(raw.get("write_vectors", True)),
        max_positive_mining_fraction=float(raw.get("max_positive_mining_fraction", 0.95) or 1.0),
        expected_grids={str(k): dict(v or {}) for k, v in (raw.get("expected_grids") or {}).items()},
    )


@dataclass
class PackagingConfig:
  """Final directory layout and file placement options."""

  layout: str = "dualstem"
  templates: dict[str, str] = field(default_factory=dict)
  id_template: str = "{aoi_id}_{sensor_alias}"
  sensor_aliases: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_SENSOR_ALIASES))
  link_mode: str = "hardlink"
  include_stac: bool = True
  include_previews: bool = False
  preview_bands: list[int] = field(default_factory=lambda: [3, 2, 1])
  compute_checksums: bool = True
  archive: str = "none"
  overwrite: bool = False
  keep_columns: list[str] = field(default_factory=lambda: list(DEFAULT_KEEP_COLUMNS))

  def resolved_templates(self) -> dict[str, str]:
    """Returns the effective path templates (preset merged with overrides)."""
    base = dict(LAYOUT_PRESETS.get(self.layout, LAYOUT_PRESETS["dualstem"]))
    base.update({k: v for k, v in self.templates.items() if v})
    return base

  def to_dict(self) -> dict[str, Any]:
    return {
        "layout": self.layout,
        "templates": dict(self.templates),
        "id_template": self.id_template,
        "sensor_aliases": dict(self.sensor_aliases),
        "link_mode": self.link_mode,
        "include_stac": self.include_stac,
        "include_previews": self.include_previews,
        "preview_bands": list(self.preview_bands),
        "compute_checksums": self.compute_checksums,
        "archive": self.archive,
        "overwrite": self.overwrite,
        "keep_columns": list(self.keep_columns),
    }

  @classmethod
  def from_dict(cls, raw: dict[str, Any] | None) -> PackagingConfig:
    raw = raw or {}
    aliases = dict(DEFAULT_SENSOR_ALIASES)
    aliases.update({str(k).lower(): str(v) for k, v in (raw.get("sensor_aliases") or {}).items()})
    return cls(
        layout=str(raw.get("layout") or "dualstem").lower(),
        templates={str(k): str(v) for k, v in (raw.get("templates") or {}).items()},
        id_template=str(raw.get("id_template") or "{aoi_id}_{sensor_alias}"),
        sensor_aliases=aliases,
        link_mode=str(raw.get("link_mode") or "hardlink").lower(),
        include_stac=bool(raw.get("include_stac", True)),
        include_previews=bool(raw.get("include_previews", False)),
        preview_bands=[int(b) for b in raw.get("preview_bands") or [3, 2, 1]][:3],
        compute_checksums=bool(raw.get("compute_checksums", True)),
        archive=str(raw.get("archive") or "none").lower(),
        overwrite=bool(raw.get("overwrite", False)),
        keep_columns=[str(c) for c in raw.get("keep_columns", DEFAULT_KEEP_COLUMNS) or []],
    )


@dataclass
class MlExportConfig:
  """ML manifest export and training statistics options."""

  formats: list[str] = field(default_factory=lambda: ["dualstem", "csv", "parquet", "jsonl"])
  per_split_files: bool = True
  path_style: str = "relative"
  class_map: dict[str, int] = field(default_factory=lambda: {"background": 0, "mining": 1})
  compute_band_stats: bool = True
  stats_split: str = "train"
  max_pixels_per_image: int = 20000
  compute_class_weights: bool = True

  def to_dict(self) -> dict[str, Any]:
    return {
        "formats": list(self.formats),
        "per_split_files": self.per_split_files,
        "path_style": self.path_style,
        "class_map": dict(self.class_map),
        "compute_band_stats": self.compute_band_stats,
        "stats_split": self.stats_split,
        "max_pixels_per_image": self.max_pixels_per_image,
        "compute_class_weights": self.compute_class_weights,
    }

  @classmethod
  def from_dict(cls, raw: dict[str, Any] | None) -> MlExportConfig:
    raw = raw or {}
    return cls(
        formats=[str(f).lower() for f in raw.get("formats") or ["dualstem", "csv", "parquet", "jsonl"]],
        per_split_files=bool(raw.get("per_split_files", True)),
        path_style=str(raw.get("path_style") or "relative").lower(),
        class_map={str(k): int(v) for k, v in (raw.get("class_map") or {"background": 0, "mining": 1}).items()},
        compute_band_stats=bool(raw.get("compute_band_stats", True)),
        stats_split=str(raw.get("stats_split") or "train"),
        max_pixels_per_image=int(raw.get("max_pixels_per_image", 20000) or 20000),
        compute_class_weights=bool(raw.get("compute_class_weights", True)),
    )


@dataclass
class ConsolidationConfig:
  """Top-level configuration for a dataset consolidation job."""

  dataset_name: str = "geo-tools-dataset"
  dataset_version: str = "1.0.0"
  description: str = ""
  license: str = ""
  citation: str = ""
  runs: list[Path] = field(default_factory=list)
  review_workspace: Path | None = None
  review_config: Path | None = None
  output_dir: Path = field(default_factory=lambda: Path("consolidated"))
  workers: int = 4
  inclusion: InclusionConfig = field(default_factory=InclusionConfig)
  splits: SplitConfig = field(default_factory=SplitConfig)
  masks: MaskConfig = field(default_factory=MaskConfig)
  packaging: PackagingConfig = field(default_factory=PackagingConfig)
  ml_export: MlExportConfig = field(default_factory=MlExportConfig)

  def validate(self) -> list[str]:
    """Returns a list of human-readable configuration errors (empty if valid)."""
    errors: list[str] = []
    if not self.runs and self.review_workspace is None:
      errors.append("Provide at least one acquisition run or a review workspace.")
    for run in self.runs:
      if not (run / "metadata" / "samples.parquet").is_file() and not (
          run / "metadata" / "samples.csv"
      ).is_file():
        errors.append(f"Run has no metadata/samples.parquet: {run}")
    if self.review_workspace is not None and not self.review_workspace.is_dir():
      errors.append(f"Review workspace not found: {self.review_workspace}")
    if self.splits.strategy not in VALID_SPLIT_STRATEGIES:
      errors.append(f"Invalid split strategy {self.splits.strategy!r}.")
    if self.inclusion.empty_positive_policy not in VALID_EMPTY_POSITIVE_POLICIES:
      errors.append(f"Invalid empty_positive_policy {self.inclusion.empty_positive_policy!r}.")
    if self.packaging.layout not in VALID_LAYOUTS:
      errors.append(f"Invalid layout {self.packaging.layout!r}.")
    if self.packaging.link_mode not in VALID_LINK_MODES:
      errors.append(f"Invalid link_mode {self.packaging.link_mode!r}.")
    if self.packaging.archive not in VALID_ARCHIVES:
      errors.append(f"Invalid archive {self.packaging.archive!r}.")
    if self.ml_export.path_style not in VALID_PATH_STYLES:
      errors.append(f"Invalid path_style {self.ml_export.path_style!r}.")
    for fmt in self.ml_export.formats:
      if fmt not in VALID_ML_FORMATS:
        errors.append(f"Invalid ML format {fmt!r}.")
    if self.splits.strategy == "grouped_random":
      total = sum(self.splits.ratios.values())
      if total <= 0:
        errors.append("Split ratios must sum to a positive value.")
    if "{id}" not in "".join(self.packaging.resolved_templates().values()):
      errors.append("Path templates must contain the {id} placeholder.")
    return errors

  def to_dict(self, base_dir: Path | None = None) -> dict[str, Any]:
    base = (base_dir or Path.cwd()).resolve()
    return {
        "dataset_name": self.dataset_name,
        "dataset_version": self.dataset_version,
        "description": self.description,
        "license": self.license,
        "citation": self.citation,
        "runs": [_to_portable(r, base) for r in self.runs],
        "review_workspace": _to_portable(self.review_workspace, base),
        "review_config": _to_portable(self.review_config, base),
        "output_dir": _to_portable(self.output_dir, base),
        "workers": self.workers,
        "inclusion": self.inclusion.to_dict(),
        "splits": self.splits.to_dict(),
        "masks": self.masks.to_dict(),
        "packaging": self.packaging.to_dict(),
        "ml_export": self.ml_export.to_dict(),
    }

  @classmethod
  def from_dict(cls, raw: dict[str, Any] | None, base_dir: Path | None = None) -> ConsolidationConfig:
    raw = raw or {}
    base = (base_dir or Path.cwd()).resolve()
    runs = [_resolve(r, base) for r in raw.get("runs") or []]
    out_dir = _resolve(raw.get("output_dir"), base) or (base / "consolidated")
    return cls(
        dataset_name=str(raw.get("dataset_name") or "geo-tools-dataset"),
        dataset_version=str(raw.get("dataset_version") or "1.0.0"),
        description=str(raw.get("description") or ""),
        license=str(raw.get("license") or ""),
        citation=str(raw.get("citation") or ""),
        runs=[r for r in runs if r is not None],
        review_workspace=_resolve(raw.get("review_workspace"), base),
        review_config=_resolve(raw.get("review_config"), base),
        output_dir=out_dir,
        workers=max(1, int(raw.get("workers", 4) or 4)),
        inclusion=InclusionConfig.from_dict(raw.get("inclusion")),
        splits=SplitConfig.from_dict(raw.get("splits")),
        masks=MaskConfig.from_dict(raw.get("masks")),
        packaging=PackagingConfig.from_dict(raw.get("packaging")),
        ml_export=MlExportConfig.from_dict(raw.get("ml_export")),
    )


def load_consolidation_config(path: str | Path) -> ConsolidationConfig:
  """Loads a `consolidation_config.yaml` (relative paths resolve to its folder)."""
  cfg_path = Path(path).expanduser().resolve()
  raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
  return ConsolidationConfig.from_dict(raw, base_dir=cfg_path.parent)


def save_consolidation_config(cfg: ConsolidationConfig, path: str | Path) -> Path:
  """Writes `cfg` as portable YAML next to `path`."""
  cfg_path = Path(path).expanduser().resolve()
  cfg_path.parent.mkdir(parents=True, exist_ok=True)
  header = "# geo-tools dataset consolidation configuration\n"
  cfg_path.write_text(
      header + yaml.safe_dump(cfg.to_dict(cfg_path.parent), sort_keys=False, allow_unicode=True),
      encoding="utf-8",
  )
  return cfg_path


def create_default_consolidation_config(
    *,
    workspace_dir: Path,
    review_workspace: Path | None = None,
    review_config: Path | None = None,
    project_name: str | None = None,
) -> ConsolidationConfig:
  """Builds a sensible default config from the review workspace/config if available."""
  ws = workspace_dir.expanduser().resolve()
  runs: list[Path] = []
  goals: dict[str, Any] | None = None
  rev_ws = review_workspace.expanduser().resolve() if review_workspace else None

  try:
    from review.server import load_config_for_workspace  # pylint: disable=import-outside-toplevel

    if review_config is not None and review_config.is_file():
      rcfg = load_config_for_workspace(config_path=review_config)
    elif rev_ws is not None and rev_ws.is_dir():
      rcfg = load_config_for_workspace(workspace_dir=rev_ws)
    else:
      rcfg = None
    if rcfg is not None:
      runs = [Path(r).expanduser().resolve() for r in rcfg.runs]
      goals = rcfg.goals
      if rev_ws is None and rcfg.workspace_dir.is_dir():
        rev_ws = rcfg.workspace_dir.expanduser().resolve()
  except Exception:  # pylint: disable=broad-except
    pass

  name = project_name or "geo-tools-dataset"
  cfg = ConsolidationConfig(
      dataset_name=name,
      runs=runs,
      review_workspace=rev_ws,
      review_config=review_config.expanduser().resolve() if review_config else None,
      output_dir=ws / "consolidated" / f"{slugify(name)}_v1.0.0",
  )
  cfg.splits.goals = goals
  return cfg
