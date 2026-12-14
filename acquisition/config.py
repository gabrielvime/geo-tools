"""Normative configuration and strict JSON helpers for the pilot acquisition pipeline.

Loads inventory/sampling settings from `inventory/config.yaml` (read-only) and
merges optional `pilot` / `preprocessing` blocks (or an external pilot YAML)
with the normative defaults of `especificacao_aquisicao_piloto.md` (§2).
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

DEFAULT_PILOT_CONFIG: dict[str, Any] = {
    "pilot": {
        "enabled": True,
        "seed": 42,
        "target_aois": 26,
        "target_images": 32,
        "auto_promote_to_dataset": False,
        "fail_on_unknown_encoding": True,
        "max_http_attempts": 3,
        "http_timeout_s": 120,
        "http_retry_wait_s": 60,
        "retain_failed_attempts": True,
        "raw_window_halo_native_px": 4,
        "output_dir": "pilot/runs",
        "acquisition_order": "sentinel-train-first",
        "max_concurrent_acquisitions": 1,
        "max_concurrent_downloads": 4,
        "max_concurrent_processing": 2,
        "screen_rgb_previews": True,
        "enable_scene_substitution": True,
        "preview_max_nodata_fraction": 0.01,
        "preview_max_bright_fraction": 0.25,
        "preview_size_px": 192,
        "max_alternative_candidates": 4,
        "diagnostics": {
            "valid_fraction_review_below": 0.90,
            "geometric_residual_review_above_m": 10.0,
            "clipping_threshold": None,
            "sam_threshold_deg": None,
            "ergas_threshold": None,
        },
    },
    "acquisition": {
        "start_date": "2023-07-01T00:00:00Z",
        "end_exclusive": "2023-10-01T00:00:00Z",
        "max_pair_delta_seconds": 604800,
        "cbers": {
            "provider": "inpe_bdc",
            "stac_url": "https://data.inpe.br/bdc/stac/v1",
            "collection": "CB4A-WPM-L4-DN-1",
            "cog_mirror_base_url": None,
            "require_cog_mirror": False,
            "assets": {
                "pan": "BAND0",
                "blue": "BAND1",
                "green": "BAND2",
                "red": "BAND3",
                "nir": "BAND4",
            },
        },
        "sentinel": {
            "provider": "element84_earth_search",
            "stac_url": "https://earth-search.aws.element84.com/v1",
            "collection": "sentinel-2-c1-l2a",
            "assets": {
                "red": "red",
                "green": "green",
                "blue": "blue",
                "nir": "nir",
                "swir16": "swir16",
                "swir22": "swir22",
                "scl": "scl",
            },
        },
    },
    "preprocessing": {
        "version": "1.1.0",
        "grid": {
            "epsg": 10857,
            "origin_x": 0.0,
            "origin_y": 0.0,
            "aoi_size_m": 3840.0,
        },
        "cbers": {
            "output": {
                "gsd_m": 2.0,
                "width": 1920,
                "height": 1920,
                "bands": ["R", "G", "B", "NIR"],
            },
            "expected_dn_max": 1023,
            "gs": {
                "mode": 1,
                "weights": [0.25, 0.25, 0.25, 0.25],
                "scope": "aoi",
                "dtype": "float64",
                "ddof": 0,
            },
        },
        "sentinel": {
            "output": {
                "gsd_m": 10.0,
                "width": 384,
                "height": 384,
                "bands": ["R", "G", "B", "NIR", "SWIR16", "SWIR22"],
            },
        },
        "resampling": {
            "continuous": "cubic",
            "categorical": "nearest",
            "conservative_support": True,
        },
        "nodata": {
            "max_fraction": 0.01,
            "max_distance_m": 10.0,
            "max_distance_m_by_sensor": {
                "cbers": 20.0,
                "sentinel": 10.0,
            },
            "interpolation": "idw",
            "power": 2.0,
            "recursive": False,
            "common_valid_donors": True,
            "reject_unfillable": True,
        },
        "radiometry": {
            "clip_min": 0.0,
            "clip_max": 1.0,
            "zscore": False,
        },
        "export": {
            "driver": "GTiff",
            "dtype": "float32",
            "mask_dtype": "uint8",
            "compression": "DEFLATE",
            "tiled": True,
            "block_size": 256,
        },
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
  """Recursively merges `override` into a deep copy of `base`."""
  merged = copy.deepcopy(base)
  for key, value in override.items():
    if isinstance(value, dict) and isinstance(merged.get(key), dict):
      merged[key] = _deep_merge(merged[key], value)
    else:
      merged[key] = copy.deepcopy(value)
  return merged


def sanitize_json(obj: Any) -> Any:
  """Recursively converts objects into strict JSON (no NaN/Infinity literals)."""
  if obj is None or isinstance(obj, (bool, str, int)):
    return obj
  if isinstance(obj, float):
    if math.isnan(obj):
      return "NaN"
    if math.isinf(obj):
      return "Infinity" if obj > 0 else "-Infinity"
    return obj
  if isinstance(obj, Path):
    return obj.as_posix()
  if isinstance(obj, dict):
    return {str(k): sanitize_json(v) for k, v in obj.items()}
  if isinstance(obj, (list, tuple)):
    return [sanitize_json(v) for v in obj]
  # NumPy / Pandas scalar fallback without importing heavy deps unconditionally.
  if hasattr(obj, "item") and callable(obj.item):
    return sanitize_json(obj.item())
  return str(obj)


def write_strict_json(path: Path, payload: Any) -> str:
  """Atomically writes strict JSON (`allow_nan=False`) and returns its SHA-256."""
  import os
  import threading

  path.parent.mkdir(parents=True, exist_ok=True)
  text = json.dumps(
      sanitize_json(payload),
      indent=2,
      ensure_ascii=False,
      allow_nan=False,
  )
  tmp = path.with_suffix(f"{path.suffix}.{os.getpid()}.{threading.get_ident()}.tmp")
  tmp.write_text(text + "\n", encoding="utf-8")
  tmp.replace(path)
  return hashlib.sha256((text + "\n").encode("utf-8")).hexdigest()


def sha256_file(path: Path, block_size: int = 1 << 20) -> str:
  """Computes SHA-256 hex digest of a local file."""
  digest = hashlib.sha256()
  with path.open("rb") as handle:
    while chunk := handle.read(block_size):
      digest.update(chunk)
  return digest.hexdigest()


@dataclass(frozen=True)
class PilotConfig:
  """Validated pilot acquisition and preprocessing configuration."""

  inventory_config_path: Path
  inventory_dir: Path
  sampling_plan_gpkg: Path
  acquisition_manifest_parquet: Path
  availability_parquet: Path
  selected_parquet: Path
  groups_parquet: Path
  dataset_name: str
  dataset_version: str
  pilot: dict[str, Any]
  acquisition: dict[str, Any]
  preprocessing: dict[str, Any]
  merged_dict: dict[str, Any]
  config_sha256: str

  def make_run_id(self, now_utc: datetime | None = None) -> str:
    """Builds a deterministic run_id `<YYYYMMDDTHHMMSSZ>_<config_hash8>`."""
    ts = (now_utc or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    return f"{ts}_{self.config_sha256[:8]}"

  def write_snapshot(self, run_dir: Path) -> Path:
    """Writes `config_snapshot.yaml` into `run_dir`."""
    snapshot_path = run_dir / "config_snapshot.yaml"
    snapshot_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = snapshot_path.with_suffix(".yaml.tmp")
    tmp.write_text(
        yaml.safe_dump(self.merged_dict, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    tmp.replace(snapshot_path)
    return snapshot_path


def load_pilot_config(
    inventory_config_path: str | Path,
    pilot_override_path: str | Path | None = None,
) -> PilotConfig:
  """Loads and cross-validates pilot configuration against `inventory/config.yaml`.

  Raises:
    FileNotFoundError: If a specified config file does not exist.
    ValueError: If pilot parameters conflict with the inventory grid or
      `auto_promote_to_dataset` is enabled during a pilot run.
  """
  inv_cfg_path = Path(inventory_config_path).expanduser().resolve()
  if not inv_cfg_path.is_file():
    raise FileNotFoundError(f"Inventory config not found: {inv_cfg_path}")

  inv_raw = yaml.safe_load(inv_cfg_path.read_text(encoding="utf-8")) or {}
  if not isinstance(inv_raw, dict):
    raise ValueError("Inventory config YAML must be a mapping.")

  merged = copy.deepcopy(DEFAULT_PILOT_CONFIG)
  for section in ("pilot", "acquisition", "preprocessing"):
    if isinstance(inv_raw.get(section), dict):
      merged[section] = _deep_merge(merged[section], inv_raw[section])

  if pilot_override_path is not None:
    ov_path = Path(pilot_override_path).expanduser().resolve()
    if not ov_path.is_file():
      raise FileNotFoundError(f"Pilot override config not found: {ov_path}")
    ov_raw = yaml.safe_load(ov_path.read_text(encoding="utf-8")) or {}
    if not isinstance(ov_raw, dict):
      raise ValueError("Pilot override YAML must be a mapping.")
    merged = _deep_merge(merged, ov_raw)

  # Preserve inventory grid & safety invariants (§2).
  inv_grid = inv_raw.get("grid") or {}
  prep_grid = merged["preprocessing"]["grid"]
  inv_crs = str(inv_grid.get("crs", f"EPSG:{prep_grid['epsg']}")).upper()
  expected_crs = f"EPSG:{int(prep_grid['epsg'])}"
  if inv_crs != expected_crs:
    raise ValueError(
        f"CRS conflict between inventory ({inv_crs}) and preprocessing ({expected_crs})."
    )
  inv_aoi = float(inv_grid.get("aoi_size_m", inv_grid.get("final_size_m", 3840.0)))
  if abs(inv_aoi - float(prep_grid["aoi_size_m"])) > 1e-6:
    raise ValueError(
        f"AOI size conflict: inventory={inv_aoi} m vs preprocessing={prep_grid['aoi_size_m']} m."
    )
  if bool(merged["pilot"].get("auto_promote_to_dataset", False)):
    raise ValueError(
        "auto_promote_to_dataset must remain false in pilot mode (human review gate required)."
    )

  # Normalize acquisition window if inventory config used date-only strings.
  acq = merged["acquisition"]
  inv_acq = inv_raw.get("acquisition") if isinstance(inv_raw.get("acquisition"), dict) else {}
  if "T" not in str(acq.get("start_date", "")):
    acq["start_date"] = f"{acq['start_date']}T00:00:00Z"
  if inv_acq.get("end_date") and not inv_acq.get("end_exclusive"):
    end_raw = str(inv_acq["end_date"]).strip()[:10]
    next_day = date.fromisoformat(end_raw) + timedelta(days=1)
    acq["end_exclusive"] = f"{next_day.isoformat()}T00:00:00Z"

  ds_raw = inv_raw.get("dataset") or {}
  inv_dir = inv_cfg_path.parent
  sampling_dir = (inv_dir / "metadata" / "sampling").resolve()

  canonical_yaml = yaml.safe_dump(merged, sort_keys=True, allow_unicode=True)
  cfg_hash = hashlib.sha256(canonical_yaml.encode("utf-8")).hexdigest()

  return PilotConfig(
      inventory_config_path=inv_cfg_path,
      inventory_dir=inv_dir,
      sampling_plan_gpkg=sampling_dir / "sampling_plan.gpkg",
      acquisition_manifest_parquet=sampling_dir / "acquisition_manifest.parquet",
      availability_parquet=sampling_dir / "availability.parquet",
      selected_parquet=sampling_dir / "selected.parquet",
      groups_parquet=sampling_dir / "groups.parquet",
      dataset_name=str(ds_raw.get("name", "AmazonMining-CrossSensor")),
      dataset_version=str(ds_raw.get("version", "1.0")),
      pilot=merged["pilot"],
      acquisition=merged["acquisition"],
      preprocessing=merged["preprocessing"],
      merged_dict=merged,
      config_sha256=cfg_hash,
  )
