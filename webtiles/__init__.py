"""Modular, configurable XYZ/Quadkey web-tile acquisition package for geo-tools.

Supports Google, Bing, OpenStreetMap (OSM), and arbitrary custom XYZ/Quadkey
providers with inventory-driven planning, rate limiting, disk caching, atomic
GeoTIFF + quality mask export, and full compatibility with `geo-tools/review`.
"""

from webtiles.config import (
    WebTileDatasetConfig,
    WebTileExportConfig,
    WebTileGridConfig,
    WebTileInventoryConfig,
    WebTileProviderConfig,
    load_webtiles_config,
    save_default_webtiles_config,
)
from webtiles.providers import (
    BUILTIN_PROVIDERS,
    TileProviderSpec,
    build_tile_url,
    compute_auto_zoom,
    list_builtin_providers,
    resolve_provider_spec,
)

__all__ = [
    "BUILTIN_PROVIDERS",
    "TileProviderSpec",
    "WebTileDatasetConfig",
    "WebTileExportConfig",
    "WebTileGridConfig",
    "WebTileInventoryConfig",
    "WebTileProviderConfig",
    "build_tile_url",
    "compute_auto_zoom",
    "list_builtin_providers",
    "load_webtiles_config",
    "resolve_provider_spec",
    "save_default_webtiles_config",
]
