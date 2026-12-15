"""Unified geo-tools Studio Hub integrating Inventory, Acquisition, Review, and Consolidation."""

from typing import Any

from hub.config import StudioConfig, discover_review_workspaces, load_studio_state, save_studio_state
from hub.settings import (
    AssistantRuntimeConfig,
    GeoToolsConfig,
    QgisRuntimeConfig,
    detect_host_qgis_bin,
    load_geotools_config,
    save_geotools_config,
)

__all__ = [
    "AssistantRuntimeConfig",
    "GeoToolsConfig",
    "QgisRuntimeConfig",
    "StudioConfig",
    "detect_host_qgis_bin",
    "discover_review_workspaces",
    "load_geotools_config",
    "load_studio_state",
    "make_unified_hub_handler",
    "save_geotools_config",
    "save_studio_state",
    "serve_unified_hub",
]


def __getattr__(name: str) -> Any:
  """Lazily imports HTTP server symbols so lightweight CLI commands stay fast."""
  if name in ("make_unified_hub_handler", "serve_unified_hub"):
    from hub import server  # pylint: disable=import-outside-toplevel

    return getattr(server, name)
  raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
