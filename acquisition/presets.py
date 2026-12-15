"""Unified built-in STAC and XYZ/Quadkey satellite presets for acquisition.

Provides ready-to-use provider definitions for optical satellites, SAR, DEMs,
and web-tile basemaps, plus custom STAC/XYZ support.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from webtiles.providers import BUILTIN_PROVIDERS


@dataclass(frozen=True)
class AcquisitionPreset:
  """Declarative specification for a STAC or XYZ/Quadkey acquisition source."""

  preset_id: str
  display_name: str
  protocol: str  # "stac" | "xyz"
  sensor_id: str  # Canonical sensor key used in manifests & review hub
  category: str  # "optical" | "sar" | "elevation" | "webtiles"
  description: str
  default_gsd_m: float
  default_dtype: str = "float32"
  default_normalization: str = "auto"
  # STAC-specific fields
  stac_url: str | None = None
  collection: str | None = None
  cog_mirror_base_url: str | None = None
  available_bands: dict[str, str] = field(default_factory=dict)  # logical -> asset key
  default_bands: tuple[str, ...] = ()
  pan_asset_key: str | None = None
  scl_asset_key: str | None = None
  default_pansharpen: bool = False
  expected_dn_max: float | None = None
  default_scale: float | None = None
  default_offset: float | None = None
  # XYZ-specific fields
  xyz_provider: str | None = None
  xyz_style: str | None = None
  url_template: str | None = None
  subdomains: tuple[str, ...] = ()
  default_zoom: int | str = "auto"
  max_zoom: int = 19
  default_rps: float = 6.0

  def to_dict(self) -> dict[str, Any]:
    return {
        "preset_id": self.preset_id,
        "display_name": self.display_name,
        "protocol": self.protocol,
        "sensor_id": self.sensor_id,
        "category": self.category,
        "description": self.description,
        "default_gsd_m": self.default_gsd_m,
        "default_dtype": self.default_dtype,
        "default_normalization": self.default_normalization,
        "stac_url": self.stac_url,
        "collection": self.collection,
        "cog_mirror_base_url": self.cog_mirror_base_url,
        "available_bands": dict(self.available_bands),
        "default_bands": list(self.default_bands),
        "pan_asset_key": self.pan_asset_key,
        "scl_asset_key": self.scl_asset_key,
        "default_pansharpen": self.default_pansharpen,
        "expected_dn_max": self.expected_dn_max,
        "default_scale": self.default_scale,
        "default_offset": self.default_offset,
        "xyz_provider": self.xyz_provider,
        "xyz_style": self.xyz_style,
        "url_template": self.url_template,
        "subdomains": list(self.subdomains),
        "default_zoom": self.default_zoom,
        "max_zoom": self.max_zoom,
        "default_rps": self.default_rps,
    }


STAC_PRESETS: dict[str, AcquisitionPreset] = {
    "cbers_inpe": AcquisitionPreset(
        preset_id="cbers_inpe",
        display_name="CBERS-4A / WPM (INPE BDC)",
        protocol="stac",
        sensor_id="cbers",
        category="optical",
        description="INPE Brazil Data Cube CBERS-4A WPM L4 with optional 2 m Gram-Schmidt pansharpening.",
        default_gsd_m=2.0,
        default_dtype="float32",
        default_normalization="fixed_10bit",
        stac_url="https://data.inpe.br/bdc/stac/v1",
        collection="CB4A-WPM-L4-DN-1",
        available_bands={
            "R": "BAND3",
            "G": "BAND2",
            "B": "BAND1",
            "NIR": "BAND4",
        },
        default_bands=("R", "G", "B", "NIR"),
        pan_asset_key="BAND0",
        default_pansharpen=True,
        expected_dn_max=1023.0,
    ),
    "cbers_aws": AcquisitionPreset(
        preset_id="cbers_aws",
        display_name="CBERS-4A / WPM (AWS Open Data COG)",
        protocol="stac",
        sensor_id="cbers",
        category="optical",
        description="CBERS-4A WPM via INPE STAC catalog rewritten to the fast AWS S3 COG mirror.",
        default_gsd_m=2.0,
        default_dtype="float32",
        default_normalization="fixed_10bit",
        stac_url="https://data.inpe.br/bdc/stac/v1",
        collection="CB4A-WPM-L4-DN-1",
        cog_mirror_base_url="https://cbers-pds.s3.amazonaws.com",
        available_bands={
            "R": "BAND3",
            "G": "BAND2",
            "B": "BAND1",
            "NIR": "BAND4",
        },
        default_bands=("R", "G", "B", "NIR"),
        pan_asset_key="BAND0",
        default_pansharpen=True,
        expected_dn_max=1023.0,
    ),
    "sentinel2": AcquisitionPreset(
        preset_id="sentinel2",
        display_name="Sentinel-2 / MSI L2A (AWS Earth Search)",
        protocol="stac",
        sensor_id="sentinel",
        category="optical",
        description="Copernicus Sentinel-2 Collection 1 L2A surface reflectance COGs with SCL mask.",
        default_gsd_m=10.0,
        default_dtype="float32",
        default_normalization="s2_reflectance",
        stac_url="https://earth-search.aws.element84.com/v1",
        collection="sentinel-2-c1-l2a",
        available_bands={
            "R": "red",
            "G": "green",
            "B": "blue",
            "NIR": "nir",
            "SWIR16": "swir16",
            "SWIR22": "swir22",
            "REDEDGE1": "rededge1",
            "REDEDGE2": "rededge2",
            "REDEDGE3": "rededge3",
            "NIR08": "nir08",
        },
        default_bands=("R", "G", "B", "NIR", "SWIR16", "SWIR22"),
        scl_asset_key="scl",
        default_scale=0.0001,
        default_offset=-0.1,
    ),
    "sentinel2_pc": AcquisitionPreset(
        preset_id="sentinel2_pc",
        display_name="Sentinel-2 / MSI L2A (Planetary Computer)",
        protocol="stac",
        sensor_id="sentinel",
        category="optical",
        description="Microsoft Planetary Computer Sentinel-2 L2A COG collection.",
        default_gsd_m=10.0,
        default_dtype="float32",
        default_normalization="s2_reflectance",
        stac_url="https://planetarycomputer.microsoft.com/api/stac/v1",
        collection="sentinel-2-l2a",
        available_bands={
            "R": "B04",
            "G": "B03",
            "B": "B02",
            "NIR": "B08",
            "SWIR16": "B11",
            "SWIR22": "B12",
            "REDEDGE1": "B05",
            "REDEDGE2": "B06",
            "REDEDGE3": "B07",
            "NIR08": "B8A",
        },
        default_bands=("R", "G", "B", "NIR", "SWIR16", "SWIR22"),
        scl_asset_key="SCL",
        default_scale=0.0001,
        default_offset=-0.1,
    ),
    "landsat_aws": AcquisitionPreset(
        preset_id="landsat_aws",
        display_name="Landsat 8/9 C2 L2 (AWS Earth Search)",
        protocol="stac",
        sensor_id="landsat",
        category="optical",
        description="USGS/NASA Landsat Collection 2 Level-2 surface reflectance COGs (30 m).",
        default_gsd_m=30.0,
        default_dtype="float32",
        default_normalization="scale_offset",
        stac_url="https://earth-search.aws.element84.com/v1",
        collection="landsat-c2-l2",
        available_bands={
            "R": "red",
            "G": "green",
            "B": "blue",
            "NIR": "nir08",
            "SWIR16": "swir16",
            "SWIR22": "swir22",
            "COASTAL": "coastal",
        },
        default_bands=("R", "G", "B", "NIR", "SWIR16", "SWIR22"),
        default_scale=0.0000275,
        default_offset=-0.2,
    ),
    "landsat_inpe": AcquisitionPreset(
        preset_id="landsat_inpe",
        display_name="Landsat 8/9 (INPE BDC)",
        protocol="stac",
        sensor_id="landsat",
        category="optical",
        description="INPE Brazil Data Cube Landsat Collection 2 imagery (30 m).",
        default_gsd_m=30.0,
        default_dtype="float32",
        default_normalization="scale_offset",
        stac_url="https://data.inpe.br/bdc/stac/v1",
        collection="landsat-2",
        available_bands={
            "R": "red",
            "G": "green",
            "B": "blue",
            "NIR": "nir08",
            "SWIR16": "swir16",
            "SWIR22": "swir22",
        },
        default_bands=("R", "G", "B", "NIR", "SWIR16", "SWIR22"),
        default_scale=0.0001,
        default_offset=0.0,
    ),
    "sentinel1_rtc": AcquisitionPreset(
        preset_id="sentinel1_rtc",
        display_name="Sentinel-1 RTC SAR (Planetary Computer)",
        protocol="stac",
        sensor_id="sentinel1",
        category="sar",
        description="Radiometrically Terrain Corrected C-band SAR backscatter (VV/VH, 10 m).",
        default_gsd_m=10.0,
        default_dtype="float32",
        default_normalization="raw",
        stac_url="https://planetarycomputer.microsoft.com/api/stac/v1",
        collection="sentinel-1-rtc",
        available_bands={"VV": "vv", "VH": "vh"},
        default_bands=("VV", "VH"),
    ),
    "cop_dem_30": AcquisitionPreset(
        preset_id="cop_dem_30",
        display_name="Copernicus DEM GLO-30 (AWS Earth Search)",
        protocol="stac",
        sensor_id="cop_dem",
        category="elevation",
        description="Global 30 m Copernicus Digital Elevation Model (meters).",
        default_gsd_m=30.0,
        default_dtype="float32",
        default_normalization="raw",
        stac_url="https://earth-search.aws.element84.com/v1",
        collection="cop-dem-glo-30",
        available_bands={"DEM": "data"},
        default_bands=("DEM",),
    ),
    "naip": AcquisitionPreset(
        preset_id="naip",
        display_name="USDA NAIP Aerial (AWS Earth Search)",
        protocol="stac",
        sensor_id="naip",
        category="optical",
        description="High-resolution US aerial orthoimagery (0.6-1.0 m).",
        default_gsd_m=1.0,
        default_dtype="float32",
        default_normalization="uint8_unit",
        stac_url="https://earth-search.aws.element84.com/v1",
        collection="naip",
        available_bands={"IMAGE": "image"},
        default_bands=("IMAGE",),
    ),
}


def _build_xyz_presets() -> dict[str, AcquisitionPreset]:
  """Builds AcquisitionPreset entries for every built-in XYZ/Quadkey provider."""
  presets: dict[str, AcquisitionPreset] = {}
  for provider_id, styles in BUILTIN_PROVIDERS.items():
    for style_name, spec in styles.items():
      preset_id = f"{provider_id}_{style_name}"
      presets[preset_id] = AcquisitionPreset(
          preset_id=preset_id,
          display_name=spec.display_name,
          protocol="xyz",
          sensor_id=provider_id,
          category="webtiles",
          description=f"XYZ/Quadkey web tiles ({spec.attribution or spec.display_name}).",
          default_gsd_m=1.0,
          default_dtype="uint8",
          default_normalization="uint8_unit",
          available_bands={"R": "R", "G": "G", "B": "B"},
          default_bands=("R", "G", "B"),
          xyz_provider=provider_id,
          xyz_style=style_name,
          url_template=spec.url_template,
          subdomains=spec.subdomains,
          default_zoom=spec.default_zoom,
          max_zoom=spec.max_zoom,
          default_rps=spec.default_rps,
      )
  return presets


XYZ_PRESETS: dict[str, AcquisitionPreset] = _build_xyz_presets()
ALL_PRESETS: dict[str, AcquisitionPreset] = {**STAC_PRESETS, **XYZ_PRESETS}


def list_acquisition_presets(protocol: str | None = None) -> list[AcquisitionPreset]:
  """Lists all built-in acquisition presets, optionally filtered by protocol."""
  items = list(ALL_PRESETS.values())
  if protocol:
    proto = protocol.strip().lower()
    items = [p for p in items if p.protocol == proto]
  return items


def get_acquisition_preset(preset_id: str) -> AcquisitionPreset | None:
  """Looks up a preset by `preset_id` or common alias (e.g. 'cbers', 'google')."""
  key = str(preset_id).strip().lower()
  aliases = {
      "cbers": "cbers_inpe",
      "cbers4a": "cbers_inpe",
      "sentinel": "sentinel2",
      "s2": "sentinel2",
      "landsat": "landsat_aws",
      "google": "google_satellite",
      "bing": "bing_aerial",
      "osm": "osm_standard",
      "esri": "esri_world_imagery",
      "carto": "carto_positron",
  }
  key = aliases.get(key, key)
  return ALL_PRESETS.get(key)
