"""Global local-first configuration (`geotools_config.yaml`) for geo-tools Studio.

geo-tools runs natively on the host machine (for direct local file access and
native QGIS + user plugins), while the optional AI Assistant is isolated in its
own Docker service defined in `docker-compose.yml`.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CONFIG_FILENAME = "geotools_config.yaml"


@dataclass
class QgisRuntimeConfig:
  """Local host QGIS executable configuration."""

  qgis_bin: str | None = None
  qt_qpa_platform: str = "auto"

  @property
  def resolved_qgis_bin(self) -> str | None:
    if self.qgis_bin and self.qgis_bin.strip():
      return self.qgis_bin.strip()
    return None

  def to_dict(self) -> dict[str, Any]:
    return {
        "qgis_bin": self.qgis_bin,
        "qt_qpa_platform": self.qt_qpa_platform,
    }

  @classmethod
  def from_dict(cls, data: dict[str, Any] | None) -> QgisRuntimeConfig:
    raw = data or {}
    return cls(
        qgis_bin=str(raw["qgis_bin"]).strip() if raw.get("qgis_bin") else None,
        qt_qpa_platform=str(raw.get("qt_qpa_platform") or "auto").strip().lower(),
    )


@dataclass
class AssistantRuntimeConfig:
  """Connection settings for the future Docker-isolated AI Assistant service."""

  enabled: bool = False
  endpoint: str = "http://127.0.0.1:8769"
  docker_service: str = "assistant"

  def to_dict(self) -> dict[str, Any]:
    return {
        "enabled": self.enabled,
        "endpoint": self.endpoint,
        "docker_service": self.docker_service,
    }

  @classmethod
  def from_dict(cls, data: dict[str, Any] | None) -> AssistantRuntimeConfig:
    raw = data or {}
    return cls(
        enabled=bool(raw.get("enabled", False)),
        endpoint=str(raw.get("endpoint") or "http://127.0.0.1:8769").strip(),
        docker_service=str(raw.get("docker_service") or "assistant").strip(),
    )


@dataclass
class GeoToolsConfig:
  """Top-level geo-tools Studio local runtime configuration."""

  project_name: str = "Untitled Project"
  workspace_dir: str = "../dataset"
  host: str = "127.0.0.1"
  port: int = 8760
  inventory_config: str | None = None
  inventory_main: str | None = None
  acquisition_config: str | None = None
  review_workspace: str | None = None
  review_config: str | None = None
  consolidation_config: str | None = None
  aux_dir: str | None = None
  qgis: QgisRuntimeConfig = field(default_factory=QgisRuntimeConfig)
  assistant: AssistantRuntimeConfig = field(default_factory=AssistantRuntimeConfig)
  config_dir: Path | None = None

  def resolve_path(self, raw_path: str | None) -> Path | None:
    """Resolves a configured path relative to `config_dir` when not absolute."""
    if not raw_path or not str(raw_path).strip():
      return None
    p = Path(str(raw_path).strip()).expanduser()
    if p.is_absolute():
      return p.resolve()
    base = self.config_dir or Path.cwd()
    return (base / p).resolve()

  def to_dict(self) -> dict[str, Any]:
    return {
        "project_name": self.project_name,
        "workspace_dir": self.workspace_dir,
        "server": {
            "host": self.host,
            "port": self.port,
        },
        "paths": {
            "inventory_config": self.inventory_config,
            "inventory_main": self.inventory_main,
            "acquisition_config": self.acquisition_config,
            "review_workspace": self.review_workspace,
            "review_config": self.review_config,
            "consolidation_config": self.consolidation_config,
            "aux_dir": self.aux_dir,
        },
        "qgis": self.qgis.to_dict(),
        "assistant": self.assistant.to_dict(),
    }

  @classmethod
  def from_dict(
      cls,
      data: dict[str, Any] | None,
      *,
      config_dir: Path | None = None,
  ) -> GeoToolsConfig:
    raw = data or {}
    srv = raw.get("server") or {}
    paths = raw.get("paths") or {}
    return cls(
        project_name=str(raw.get("project_name") or "Untitled Project").strip(),
        workspace_dir=str(raw.get("workspace_dir") or "../dataset").strip(),
        host=str(srv.get("host") or "127.0.0.1").strip(),
        port=int(srv.get("port", 8760)),
        inventory_config=str(paths["inventory_config"]) if paths.get("inventory_config") else None,
        inventory_main=str(paths["inventory_main"]) if paths.get("inventory_main") else None,
        acquisition_config=(
            str(paths["acquisition_config"]) if paths.get("acquisition_config") else None
        ),
        review_workspace=str(paths["review_workspace"]) if paths.get("review_workspace") else None,
        review_config=str(paths["review_config"]) if paths.get("review_config") else None,
        consolidation_config=(
            str(paths["consolidation_config"]) if paths.get("consolidation_config") else None
        ),
        aux_dir=str(paths["aux_dir"]) if paths.get("aux_dir") else None,
        qgis=QgisRuntimeConfig.from_dict(raw.get("qgis")),
        assistant=AssistantRuntimeConfig.from_dict(raw.get("assistant")),
        config_dir=config_dir,
    )


def detect_host_qgis_bin() -> str | None:
  """Detects the native QGIS executable installed on the host PATH."""
  return shutil.which("qgis") or shutil.which("qgis-bin")


def load_geotools_config(config_path: str | Path) -> GeoToolsConfig:
  """Loads `geotools_config.yaml` from disk."""
  resolved = Path(config_path).expanduser().resolve()
  if not resolved.is_file():
    raise FileNotFoundError(f"geo-tools config not found: {resolved}")
  raw = yaml.safe_load(resolved.read_text(encoding="utf-8"))
  if not isinstance(raw, dict):
    raise ValueError("geotools_config.yaml must define a YAML mapping.")
  return GeoToolsConfig.from_dict(raw, config_dir=resolved.parent)


def save_geotools_config(cfg: GeoToolsConfig, output_path: str | Path) -> Path:
  """Writes `GeoToolsConfig` cleanly to YAML."""
  resolved = Path(output_path).expanduser().resolve()
  resolved.parent.mkdir(parents=True, exist_ok=True)
  header = (
      "# geo-tools local configuration\n"
      "# geo-tools runs natively on the host (full filesystem & native QGIS plugin access).\n"
      "# The optional AI Assistant will run isolated in Docker (see docker-compose.yml).\n"
  )
  resolved.write_text(
      header + yaml.safe_dump(cfg.to_dict(), sort_keys=False, allow_unicode=True),
      encoding="utf-8",
  )
  return resolved
