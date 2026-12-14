"""Configuration schema and YAML/JSON loader for the geo-tools review module.

All paths stored in `review_config.yaml` or `workspace_config.json` may be
relative so the exact same configuration works seamlessly both inside Docker
(`/dataset/...`, `/inventory/...`) and directly on the Linux host.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DEFAULT_BASEMAP_URI = (
    "type=xyz&url=https://mt1.google.com/vt/lyrs%3Dy%26x%3D%7Bx%7D%26y%3D%7By%7D%26z%3D%7Bz%7D"
    "&zmax=20&zmin=0"
)

VALID_LINK_MODES = ("hardlink", "symlink", "copy")
VALID_ORGANIZATIONS = ("sensor_class_aoi", "flat")


@dataclass
class AuxiliaryLayerConfig:
  """Specification for an auxiliary reference layer loaded into QGIS."""

  name: str
  path: Path
  layer_type: str = "auto"  # "auto" | "raster" | "vector"
  style: str = "single_color_orange"  # "single_color_orange" | "vector_outline" | "default"
  color: str = "#ff7f00"
  opacity: float = 0.5
  nodata_value: float | None = 0.0
  enabled: bool = True

  def to_rel_dict(self, base_dir: Path) -> dict[str, Any]:
    return {
        "name": self.name,
        "path": _to_portable_path(self.path, base_dir),
        "layer_type": self.layer_type,
        "style": self.style,
        "color": self.color,
        "opacity": self.opacity,
        "nodata_value": self.nodata_value,
        "enabled": self.enabled,
    }


@dataclass
class BasemapConfig:
  """XYZ basemap configuration for QGIS."""

  enabled: bool = True
  name: str = "Google Satellite Hybrid"
  uri: str = DEFAULT_BASEMAP_URI
  provider: str = "wms"

  def to_dict(self) -> dict[str, Any]:
    return {
        "enabled": self.enabled,
        "name": self.name,
        "uri": self.uri,
        "provider": self.provider,
    }


@dataclass
class QgisConfig:
  """QGIS rendering and launcher settings."""

  qgis_bin: str | None = None
  false_color_bands: tuple[int, int, int] = (4, 1, 2)  # R=NIR(4), G=Red(1), B=Green(2)
  contrast_limits: str = "min_max"  # "min_max" | "cumulative_count"
  cloud_mask_fill: str = "250,204,21,55"
  cloud_mask_stroke: str = "#facc15"
  mining_mask_fill: str = "0,229,255,55"
  mining_mask_stroke: str = "#00e5ff"

  def to_dict(self) -> dict[str, Any]:
    return {
        "qgis_bin": self.qgis_bin,
        "false_color_bands": list(self.false_color_bands),
        "contrast_limits": self.contrast_limits,
        "cloud_mask_fill": self.cloud_mask_fill,
        "cloud_mask_stroke": self.cloud_mask_stroke,
        "mining_mask_fill": self.mining_mask_fill,
        "mining_mask_stroke": self.mining_mask_stroke,
    }


@dataclass
class ReviewConfig:
  """Top-level configuration for a centralized geo-tools review workspace."""

  workspace_dir: Path
  workspace_id: str = "review_hub"
  runs: list[Path] = field(default_factory=list)
  aux_dir: Path | None = None
  auxiliary_layers: list[AuxiliaryLayerConfig] = field(default_factory=list)
  sampling_plan_gpkg: Path | None = None
  epsg: int = 10857
  link_mode: str = "hardlink"  # "hardlink" | "symlink" | "copy"
  organization: str = "sensor_class_aoi"  # "sensor_class_aoi" | "flat"
  sync_source_runs: bool = False
  goals: dict[str, dict[str, dict[str, int]]] | None = None
  basemap: BasemapConfig = field(default_factory=BasemapConfig)
  qgis: QgisConfig = field(default_factory=QgisConfig)
  host: str = "127.0.0.1"
  port: int = 8765

  def validate(self) -> None:
    if self.link_mode not in VALID_LINK_MODES:
      raise ValueError(f"Invalid link_mode={self.link_mode!r}; expected one of {VALID_LINK_MODES}.")
    if self.organization not in VALID_ORGANIZATIONS:
      raise ValueError(
          f"Invalid organization={self.organization!r}; expected one of {VALID_ORGANIZATIONS}."
      )
    if len(self.false_color_bands) != 3:
      raise ValueError("qgis.false_color_bands must have exactly 3 1-based band indices.")

  @property
  def false_color_bands(self) -> tuple[int, int, int]:
    return self.qgis.false_color_bands

  def to_workspace_json(self) -> dict[str, Any]:
    ws = self.workspace_dir.expanduser().resolve()
    return {
        "workspace_id": self.workspace_id,
        "epsg": self.epsg,
        "link_mode": self.link_mode,
        "organization": self.organization,
        "sync_source_runs": self.sync_source_runs,
        "goals": self.goals,
        "runs": [_to_portable_path(r, ws) for r in self.runs],
        "aux_dir": _to_portable_path(self.aux_dir, ws) if self.aux_dir else None,
        "auxiliary_layers": [layer.to_rel_dict(ws) for layer in self.auxiliary_layers],
        "sampling_plan_gpkg": (
            _to_portable_path(self.sampling_plan_gpkg, ws) if self.sampling_plan_gpkg else None
        ),
        "basemap": self.basemap.to_dict(),
        "qgis": self.qgis.to_dict(),
        "host": self.host,
        "port": self.port,
    }


def _to_portable_path(target: Path, base_dir: Path) -> str:
  """Encodes `target` relative to `base_dir` when possible for Docker/host portability."""
  t_res = target.expanduser().resolve()
  b_res = base_dir.expanduser().resolve()
  try:
    rel = os.path.relpath(t_res, b_res)
    return Path(rel).as_posix()
  except ValueError:
    return t_res.as_posix()


def _resolve_path(raw: Any, base_dir: Path) -> Path | None:
  if raw is None or str(raw).strip() == "":
    return None
  p = Path(str(raw)).expanduser()
  if p.is_absolute():
    return p.resolve()
  return (base_dir / p).resolve()


def _parse_aux_layers(raw_layers: Any, base_dir: Path, aux_dir: Path | None) -> list[AuxiliaryLayerConfig]:
  layers: list[AuxiliaryLayerConfig] = []
  for entry in raw_layers or []:
    if isinstance(entry, str):
      p = _resolve_path(entry, aux_dir or base_dir)
      if p is not None:
        layers.append(AuxiliaryLayerConfig(name=p.stem, path=p))
      continue
    if not isinstance(entry, dict):
      continue
    raw_p = entry.get("path")
    if not raw_p:
      continue
    p = Path(str(raw_p)).expanduser()
    if not p.is_absolute():
      if aux_dir is not None and (aux_dir / p).exists():
        p = (aux_dir / p).resolve()
      elif (base_dir / p).exists():
        p = (base_dir / p).resolve()
      else:
        p = ((aux_dir or base_dir) / p).resolve()
    else:
      p = p.resolve()
    layers.append(
        AuxiliaryLayerConfig(
            name=str(entry.get("name") or p.stem),
            path=p,
            layer_type=str(entry.get("layer_type") or "auto"),
            style=str(entry.get("style") or "single_color_orange"),
            color=str(entry.get("color") or "#ff7f00"),
            opacity=float(entry.get("opacity", 0.5)),
            nodata_value=(
                None if entry.get("nodata_value") is None else float(entry.get("nodata_value"))
            ),
            enabled=bool(entry.get("enabled", True)),
        )
    )
  return layers


def load_review_config(path: Path) -> ReviewConfig:
  """Loads a `ReviewConfig` from a YAML (`review_config.yaml`) or JSON (`workspace_config.json`)."""
  cfg_path = path.expanduser().resolve()
  base_dir = cfg_path.parent
  if cfg_path.suffix.lower() == ".json":
    raw = json.loads(cfg_path.read_text(encoding="utf-8"))
  else:
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}

  ws_raw = raw.get("workspace_dir")
  workspace_dir = _resolve_path(ws_raw, base_dir) if ws_raw else base_dir

  runs = [
      p for r in (raw.get("runs") or [])
      if (p := _resolve_path(r, base_dir)) is not None
  ]
  aux_dir = _resolve_path(raw.get("aux_dir"), base_dir)
  aux_layers = _parse_aux_layers(raw.get("auxiliary_layers"), base_dir, aux_dir)
  sampling_plan = _resolve_path(raw.get("sampling_plan_gpkg"), base_dir)

  bm_raw = raw.get("basemap") or {}
  basemap = BasemapConfig(
      enabled=bool(bm_raw.get("enabled", True)),
      name=str(bm_raw.get("name") or "Google Satellite Hybrid"),
      uri=str(bm_raw.get("uri") or DEFAULT_BASEMAP_URI),
      provider=str(bm_raw.get("provider") or "wms"),
  )

  q_raw = raw.get("qgis") or {}
  fc = q_raw.get("false_color_bands") or [4, 1, 2]
  qgis = QgisConfig(
      qgis_bin=q_raw.get("qgis_bin") or None,
      false_color_bands=(int(fc[0]), int(fc[1]), int(fc[2])),
      contrast_limits=str(q_raw.get("contrast_limits") or "min_max"),
      cloud_mask_fill=str(q_raw.get("cloud_mask_fill") or "250,204,21,55"),
      cloud_mask_stroke=str(q_raw.get("cloud_mask_stroke") or "#facc15"),
      mining_mask_fill=str(q_raw.get("mining_mask_fill") or "0,229,255,55"),
      mining_mask_stroke=str(q_raw.get("mining_mask_stroke") or "#00e5ff"),
  )

  raw_goals = raw.get("goals")
  goals: dict[str, dict[str, dict[str, int]]] | None = None
  if isinstance(raw_goals, dict) and raw_goals:
    goals = {}
    for sensor_k, splits_v in raw_goals.items():
      if not isinstance(splits_v, dict):
        continue
      goals[str(sensor_k).lower()] = {}
      for split_k, cls_v in splits_v.items():
        if not isinstance(cls_v, dict):
          continue
        goals[str(sensor_k).lower()][str(split_k).lower()] = {
            "pos": max(0, int(cls_v.get("pos", 0))),
            "neg": max(0, int(cls_v.get("neg", 0))),
        }

  server_raw = raw.get("server") or {}
  cfg = ReviewConfig(
      workspace_dir=workspace_dir,
      workspace_id=str(raw.get("workspace_id") or workspace_dir.name),
      runs=runs,
      aux_dir=aux_dir,
      auxiliary_layers=aux_layers,
      sampling_plan_gpkg=sampling_plan,
      epsg=int(raw.get("epsg", 10857)),
      link_mode=str(raw.get("link_mode") or "hardlink"),
      organization=str(raw.get("organization") or "sensor_class_aoi"),
      sync_source_runs=bool(raw.get("sync_source_runs", False)),
      goals=goals,
      basemap=basemap,
      qgis=qgis,
      host=str(server_raw.get("host") or raw.get("host") or "127.0.0.1"),
      port=int(server_raw.get("port") or raw.get("port") or 8765),
  )
  cfg.validate()
  return cfg


def save_default_review_config(
    output_path: Path,
    *,
    workspace_dir: str = "review_hub",
    runs: list[str] | None = None,
    aux_dir: str = "../inventory/sources/mapbiomas/monitor_v2",
    sampling_plan_gpkg: str = "../inventory/metadata/sampling/sampling_plan.gpkg",
) -> Path:
  """Writes a documented, portable `review_config.yaml` template."""
  out = output_path.expanduser().resolve()
  out.parent.mkdir(parents=True, exist_ok=True)
  runs_list = runs or ["runs/full_sentinel_2025", "runs/full_cbers_2025"]
  payload = {
      "workspace_id": Path(workspace_dir).name,
      "workspace_dir": workspace_dir,
      "epsg": 10857,
      "link_mode": "hardlink",
      "organization": "sensor_class_aoi",
      "sync_source_runs": False,
      "goals": None,
      "runs": runs_list,
      "sampling_plan_gpkg": sampling_plan_gpkg,
      "aux_dir": aux_dir,
      "auxiliary_layers": [
          {
              "name": "MapBiomas Mining 2025",
              "path": "mining_mined-substance_2025.tif",
              "layer_type": "raster",
              "style": "single_color_orange",
              "color": "#ff7f00",
              "opacity": 0.5,
              "nodata_value": 0.0,
              "enabled": True,
          }
      ],
      "basemap": {
          "enabled": True,
          "name": "Google Satellite Hybrid",
          "uri": DEFAULT_BASEMAP_URI,
          "provider": "wms",
      },
      "qgis": {
          "qgis_bin": None,
          "false_color_bands": [4, 1, 2],
          "contrast_limits": "min_max",
          "cloud_mask_fill": "250,204,21,55",
          "cloud_mask_stroke": "#facc15",
          "mining_mask_fill": "0,229,255,55",
          "mining_mask_stroke": "#00e5ff",
      },
      "server": {
          "host": "127.0.0.1",
          "port": 8765,
      },
  }
  out.write_text(yaml.safe_dump(payload, sort_keys=False, allow_unicode=True), encoding="utf-8")
  return out
