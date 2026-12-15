"""Declarative registry of XYZ and Quadkey web-tile providers (Google, Bing, OSM, custom)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

DEFAULT_BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
DEFAULT_OSM_UA = "geo-tools-webtiles/1.0 (geospatial research dataset builder)"

# Equatorial Web Mercator resolution (m/px) at zoom 0 for 256 px tiles.
WEB_MERCATOR_Z0_GSD_M = 156543.03392804097


@dataclass(frozen=True)
class TileProviderSpec:
  """Immutable specification for a web-tile provider & style."""

  provider_id: str
  display_name: str
  style: str
  url_template: str
  subdomains: tuple[str, ...] = ()
  tile_size_px: int = 256
  min_zoom: int = 0
  max_zoom: int = 19
  default_zoom: int = 17
  default_rps: float = 8.0
  default_headers: dict[str, str] = field(default_factory=dict)
  attribution: str = ""


BUILTIN_PROVIDERS: dict[str, dict[str, TileProviderSpec]] = {
    "google": {
        "satellite": TileProviderSpec(
            provider_id="google",
            display_name="Google Satellite",
            style="satellite",
            url_template="https://mt{s}.google.com/vt/lyrs=s&x={x}&y={y}&z={z}",
            subdomains=("0", "1", "2", "3"),
            max_zoom=20,
            default_zoom=17,
            default_rps=8.0,
            default_headers={"User-Agent": DEFAULT_BROWSER_UA},
            attribution="Google",
        ),
        "hybrid": TileProviderSpec(
            provider_id="google",
            display_name="Google Satellite Hybrid",
            style="hybrid",
            url_template="https://mt{s}.google.com/vt/lyrs=y&x={x}&y={y}&z={z}",
            subdomains=("0", "1", "2", "3"),
            max_zoom=20,
            default_zoom=17,
            default_rps=8.0,
            default_headers={"User-Agent": DEFAULT_BROWSER_UA},
            attribution="Google",
        ),
        "roadmap": TileProviderSpec(
            provider_id="google",
            display_name="Google Roadmap",
            style="roadmap",
            url_template="https://mt{s}.google.com/vt/lyrs=m&x={x}&y={y}&z={z}",
            subdomains=("0", "1", "2", "3"),
            max_zoom=20,
            default_zoom=16,
            default_rps=8.0,
            default_headers={"User-Agent": DEFAULT_BROWSER_UA},
            attribution="Google",
        ),
        "terrain": TileProviderSpec(
            provider_id="google",
            display_name="Google Terrain",
            style="terrain",
            url_template="https://mt{s}.google.com/vt/lyrs=p&x={x}&y={y}&z={z}",
            subdomains=("0", "1", "2", "3"),
            max_zoom=16,
            default_zoom=15,
            default_rps=8.0,
            default_headers={"User-Agent": DEFAULT_BROWSER_UA},
            attribution="Google",
        ),
    },
    "bing": {
        "aerial": TileProviderSpec(
            provider_id="bing",
            display_name="Bing Aerial",
            style="aerial",
            url_template="https://ecn.t{s}.tiles.virtualearth.net/tiles/a{quadkey}.jpeg?g=14609",
            subdomains=("0", "1", "2", "3"),
            max_zoom=19,
            default_zoom=17,
            default_rps=8.0,
            default_headers={"User-Agent": DEFAULT_BROWSER_UA},
            attribution="Microsoft Bing Maps",
        ),
        "aerial_labels": TileProviderSpec(
            provider_id="bing",
            display_name="Bing Aerial with Labels",
            style="aerial_labels",
            url_template="https://ecn.t{s}.tiles.virtualearth.net/tiles/h{quadkey}.jpeg?g=14609",
            subdomains=("0", "1", "2", "3"),
            max_zoom=19,
            default_zoom=17,
            default_rps=8.0,
            default_headers={"User-Agent": DEFAULT_BROWSER_UA},
            attribution="Microsoft Bing Maps",
        ),
        "road": TileProviderSpec(
            provider_id="bing",
            display_name="Bing Road",
            style="road",
            url_template="https://ecn.t{s}.tiles.virtualearth.net/tiles/r{quadkey}.png?g=14609",
            subdomains=("0", "1", "2", "3"),
            max_zoom=19,
            default_zoom=16,
            default_rps=8.0,
            default_headers={"User-Agent": DEFAULT_BROWSER_UA},
            attribution="Microsoft Bing Maps",
        ),
    },
    "osm": {
        "standard": TileProviderSpec(
            provider_id="osm",
            display_name="OpenStreetMap Standard",
            style="standard",
            url_template="https://tile.openstreetmap.org/{z}/{x}/{y}.png",
            subdomains=(),
            max_zoom=19,
            default_zoom=16,
            default_rps=2.0,
            default_headers={"User-Agent": DEFAULT_OSM_UA},
            attribution="© OpenStreetMap contributors",
        ),
        "hot": TileProviderSpec(
            provider_id="osm",
            display_name="OpenStreetMap Humanitarian",
            style="hot",
            url_template="https://tile-{s}.openstreetmap.fr/hot/{z}/{x}/{y}.png",
            subdomains=("a", "b", "c"),
            max_zoom=19,
            default_zoom=16,
            default_rps=2.0,
            default_headers={"User-Agent": DEFAULT_OSM_UA},
            attribution="© OpenStreetMap contributors, HOT",
        ),
        "opentopomap": TileProviderSpec(
            provider_id="osm",
            display_name="OpenTopoMap",
            style="opentopomap",
            url_template="https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png",
            subdomains=("a", "b", "c"),
            max_zoom=17,
            default_zoom=15,
            default_rps=2.0,
            default_headers={"User-Agent": DEFAULT_OSM_UA},
            attribution="© OpenStreetMap contributors, SRTM, OpenTopoMap",
        ),
    },
    "esri": {
        "world_imagery": TileProviderSpec(
            provider_id="esri",
            display_name="Esri World Imagery",
            style="world_imagery",
            url_template=(
                "https://server.arcgisonline.com/ArcGIS/rest/services/"
                "World_Imagery/MapServer/tile/{z}/{y}/{x}"
            ),
            subdomains=(),
            max_zoom=19,
            default_zoom=17,
            default_rps=6.0,
            default_headers={"User-Agent": DEFAULT_BROWSER_UA},
            attribution="Esri, Maxar, Earthstar Geographics",
        ),
        "world_topo": TileProviderSpec(
            provider_id="esri",
            display_name="Esri World Topographic",
            style="world_topo",
            url_template=(
                "https://server.arcgisonline.com/ArcGIS/rest/services/"
                "World_Topo_Map/MapServer/tile/{z}/{y}/{x}"
            ),
            subdomains=(),
            max_zoom=19,
            default_zoom=16,
            default_rps=6.0,
            default_headers={"User-Agent": DEFAULT_BROWSER_UA},
            attribution="Esri",
        ),
    },
    "carto": {
        "positron": TileProviderSpec(
            provider_id="carto",
            display_name="CARTO Positron",
            style="positron",
            url_template="https://{s}.basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png",
            subdomains=("a", "b", "c", "d"),
            max_zoom=19,
            default_zoom=16,
            default_rps=6.0,
            default_headers={"User-Agent": DEFAULT_BROWSER_UA},
            attribution="© OpenStreetMap contributors, © CARTO",
        ),
        "dark_matter": TileProviderSpec(
            provider_id="carto",
            display_name="CARTO Dark Matter",
            style="dark_matter",
            url_template="https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}.png",
            subdomains=("a", "b", "c", "d"),
            max_zoom=19,
            default_zoom=16,
            default_rps=6.0,
            default_headers={"User-Agent": DEFAULT_BROWSER_UA},
            attribution="© OpenStreetMap contributors, © CARTO",
        ),
    },
}

DEFAULT_STYLE_BY_PROVIDER: dict[str, str] = {
    "google": "satellite",
    "bing": "aerial",
    "osm": "standard",
    "esri": "world_imagery",
    "carto": "positron",
}


def list_builtin_providers() -> list[TileProviderSpec]:
  """Returns all built-in provider/style combinations sorted by provider and style."""
  specs: list[TileProviderSpec] = []
  for pid in sorted(BUILTIN_PROVIDERS):
    for style in sorted(BUILTIN_PROVIDERS[pid]):
      specs.append(BUILTIN_PROVIDERS[pid][style])
  return specs


def resolve_provider_spec(
    provider_id: str,
    *,
    style: str | None = None,
    url_template: str | None = None,
    subdomains: tuple[str, ...] | list[str] | None = None,
    display_name: str | None = None,
    headers: dict[str, str] | None = None,
    max_zoom: int | None = None,
    default_rps: float | None = None,
) -> TileProviderSpec:
  """Resolves a built-in provider/style or builds a custom `TileProviderSpec`."""
  pid = str(provider_id).strip().lower()
  if pid in ("openstreetmap", "open_street_map", "open-street-map"):
    pid = "osm"
  if pid in BUILTIN_PROVIDERS:
    resolved_style = str(style or DEFAULT_STYLE_BY_PROVIDER[pid]).strip().lower()
    styles_map = BUILTIN_PROVIDERS[pid]
    if resolved_style not in styles_map:
      if url_template:
        base = styles_map[DEFAULT_STYLE_BY_PROVIDER[pid]]
      else:
        raise ValueError(
            f"Unknown style {resolved_style!r} for provider {pid!r}. "
            f"Available: {sorted(styles_map)}"
        )
    else:
      base = styles_map[resolved_style]
    merged_headers = dict(base.default_headers)
    if headers:
      merged_headers.update(headers)
    return TileProviderSpec(
        provider_id=pid,
        display_name=display_name or base.display_name,
        style=resolved_style,
        url_template=url_template or base.url_template,
        subdomains=tuple(subdomains) if subdomains is not None else base.subdomains,
        tile_size_px=base.tile_size_px,
        min_zoom=base.min_zoom,
        max_zoom=int(max_zoom) if max_zoom is not None else base.max_zoom,
        default_zoom=base.default_zoom,
        default_rps=float(default_rps) if default_rps is not None else base.default_rps,
        default_headers=merged_headers,
        attribution=base.attribution,
    )

  if not url_template:
    raise ValueError(
        f"Unknown web tile provider {provider_id!r}. Built-ins: {sorted(BUILTIN_PROVIDERS)}. "
        "Provide an explicit `url_template` to define a custom XYZ/Quadkey provider."
    )
  return TileProviderSpec(
      provider_id=pid,
      display_name=display_name or pid.upper(),
      style=str(style or "custom").strip().lower(),
      url_template=url_template,
      subdomains=tuple(subdomains or ()),
      max_zoom=int(max_zoom) if max_zoom is not None else 19,
      default_zoom=17,
      default_rps=float(default_rps) if default_rps is not None else 4.0,
      default_headers=dict(headers or {"User-Agent": DEFAULT_BROWSER_UA}),
  )


def tile_to_quadkey(x: int, y: int, z: int) -> str:
  """Converts Web Mercator tile `(x, y, z)` to Microsoft Bing Maps quadkey."""
  digits: list[str] = []
  for i in range(z, 0, -1):
    digit = 0
    mask = 1 << (i - 1)
    if (x & mask) != 0:
      digit += 1
    if (y & mask) != 0:
      digit += 2
    digits.append(str(digit))
  return "".join(digits)


def build_tile_url(
    spec: TileProviderSpec,
    x: int,
    y: int,
    z: int,
    *,
    api_key: str | None = None,
) -> str:
  """Formats a concrete tile request URL for `(x, y, z)` using XYZ or Bing Quadkey."""
  subdomain = ""
  if spec.subdomains:
    subdomain = spec.subdomains[(x + y) % len(spec.subdomains)]
  quadkey = tile_to_quadkey(x, y, z)
  return spec.url_template.format(
      x=x,
      y=y,
      z=z,
      s=subdomain,
      quadkey=quadkey,
      api_key=api_key or "",
  )


def compute_auto_zoom(
    target_gsd_m: float,
    center_lat_deg: float,
    *,
    min_zoom: int = 0,
    max_zoom: int = 19,
) -> int:
  """Selects the smallest Web Mercator zoom whose native GSD <= `target_gsd_m`."""
  if target_gsd_m <= 0:
    raise ValueError(f"target_gsd_m must be > 0, got {target_gsd_m}")
  cos_lat = max(0.05, math.cos(math.radians(center_lat_deg)))
  z_float = math.log2((WEB_MERCATOR_Z0_GSD_M * cos_lat) / float(target_gsd_m))
  z = int(math.ceil(z_float))
  return max(min_zoom, min(max_zoom, z))
