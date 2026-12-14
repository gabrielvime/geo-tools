"""PyQGIS project launcher for AOI visual inspection and mask annotation.

Generates a lightweight PyQGIS startup script (`qgis --nologo --code ...`)
configured from `ReviewConfig` / `workspace_config.json`, loading:
  1. Optional XYZ basemap (bottom layer, e.g. Google Satellite Hybrid)
  2. AOI GeoTIFF styled in configurable False Color with exact Min/Max stretch
  3. Configurable auxiliary layers from `aux_dir` (e.g. MapBiomas Mining 2025)
  4. Editable `cloud_mask.gpkg` and `mining_mask.gpkg` vector layers on top
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from review.config import AuxiliaryLayerConfig, ReviewConfig


def discover_auxiliary_layers(cfg: ReviewConfig) -> list[dict[str, Any]]:
  """Resolves enabled auxiliary layers from explicit config or `aux_dir` fallback."""
  resolved: list[dict[str, Any]] = []
  seen: set[Path] = set()

  for layer in cfg.auxiliary_layers:
    if not layer.enabled:
      continue
    p = layer.path.expanduser().resolve()
    if p.is_file():
      seen.add(p)
      resolved.append(_serialize_aux_layer(layer, p))

  # If no explicit layers were configured but `aux_dir` is set, auto-discover
  # MapBiomas mining rasters or GIS layers inside `aux_dir`.
  if not cfg.auxiliary_layers and cfg.aux_dir is not None and cfg.aux_dir.is_dir():
    for ext in ("*.tif", "*.tiff", "*.gpkg", "*.shp"):
      for cand in sorted(cfg.aux_dir.glob(ext)):
        p = cand.resolve()
        if p in seen or p.name.endswith(".aux.xml"):
          continue
        seen.add(p)
        is_ras = p.suffix.lower() in (".tif", ".tiff")
        auto_layer = AuxiliaryLayerConfig(
            name=p.stem,
            path=p,
            layer_type="raster" if is_ras else "vector",
            style="single_color_orange" if is_ras else "vector_outline",
            color="#ff7f00",
            opacity=0.5,
            nodata_value=0.0 if is_ras else None,
            enabled=True,
        )
        resolved.append(_serialize_aux_layer(auto_layer, p))

  return resolved


def _serialize_aux_layer(layer: AuxiliaryLayerConfig, resolved_path: Path) -> dict[str, Any]:
  ltype = layer.layer_type
  if ltype == "auto":
    ltype = "raster" if resolved_path.suffix.lower() in (".tif", ".tiff") else "vector"
  return {
      "name": layer.name,
      "path": str(resolved_path),
      "layer_type": ltype,
      "style": layer.style,
      "color": layer.color,
      "opacity": layer.opacity,
      "nodata_value": layer.nodata_value,
  }


def resolve_aoi_qgis_files(
    workspace_dir: Path,
    aoi_folder: str,
    attempt_id: str = "",
) -> list[Path]:
  """Resolves validated GeoTIFF and GPKG mask paths inside `<workspace>/qgis_aois/`."""
  if not aoi_folder:
    return []
  ws_res = workspace_dir.expanduser().resolve()
  qgis_root = (ws_res / "qgis_aois").resolve()

  # Accept paths relative to workspace_dir or parent run_dir (`review_workspace/qgis_aois/...`).
  cand_rel = Path(aoi_folder)
  if cand_rel.is_absolute():
    aoi_dir = cand_rel.resolve()
  elif (ws_res / cand_rel).is_dir():
    aoi_dir = (ws_res / cand_rel).resolve()
  elif (ws_res.parent / cand_rel).is_dir():
    aoi_dir = (ws_res.parent / cand_rel).resolve()
  else:
    return []

  if not aoi_dir.is_relative_to(qgis_root) or not aoi_dir.is_dir():
    return []

  files: list[Path] = []
  tif_cand = aoi_dir / f"{attempt_id}.tif" if attempt_id else None
  if tif_cand is not None and tif_cand.is_file():
    files.append(tif_cand)
  else:
    for p in sorted(aoi_dir.glob("*.tif")):
      if p.name not in ("mining_mask.tif", "cloud_mask.tif", "cloud_shadow_mask.tif"):
        files.append(p)
        break
  for mask_name in ("cloud_mask.gpkg", "mining_mask.gpkg"):
    cand = aoi_dir / mask_name
    if cand.is_file():
      files.append(cand)
  return files


def write_qgis_launcher_script(
    *,
    workspace_dir: Path,
    sample_id: str,
    aoi_files: list[Path],
    cfg: ReviewConfig,
) -> tuple[Path, list[str]]:
  """Writes `<workspace>/.qgis_launch/launch_<sample_id>.py` and returns `(path, layer_names)`."""
  launch_dir = workspace_dir.expanduser().resolve() / ".qgis_launch"
  launch_dir.mkdir(parents=True, exist_ok=True)
  safe_id = re.sub(r"[^A-Za-z0-9_.-]+", "_", sample_id or "aoi")
  cfg_path = launch_dir / f"launch_{safe_id}.json"
  py_path = launch_dir / f"launch_{safe_id}.py"

  tif_path = next((str(p) for p in aoi_files if p.suffix.lower() == ".tif"), None)
  cloud_gpkg = next((str(p) for p in aoi_files if p.name == "cloud_mask.gpkg"), None)
  mining_gpkg = next((str(p) for p in aoi_files if p.name == "mining_mask.gpkg"), None)
  aux_layers = discover_auxiliary_layers(cfg)

  launch_cfg = {
      "sample_id": sample_id,
      "tif_path": tif_path,
      "cloud_gpkg": cloud_gpkg,
      "mining_gpkg": mining_gpkg,
      "auxiliary_layers": aux_layers,
      "basemap": cfg.basemap.to_dict(),
      "qgis": cfg.qgis.to_dict(),
  }
  cfg_path.write_text(json.dumps(launch_cfg, indent=2) + "\n", encoding="utf-8")

  launcher_code = f'''# Auto-generated PyQGIS launcher by geo-tools/review for {safe_id}
import json
import sys
from pathlib import Path

from qgis.PyQt.QtCore import QTimer
from qgis.PyQt.QtGui import QColor
from qgis.core import (
    Qgis,
    QgsColorRampShader,
    QgsContrastEnhancement,
    QgsFillSymbol,
    QgsMultiBandColorRenderer,
    QgsProject,
    QgsRasterBandStats,
    QgsRasterLayer,
    QgsRasterMinMaxOrigin,
    QgsRasterRange,
    QgsRasterShader,
    QgsSingleBandPseudoColorRenderer,
    QgsSingleSymbolRenderer,
    QgsVectorLayer,
)
from qgis.utils import iface

CFG = json.loads(Path({json.dumps(str(cfg_path))}).read_text(encoding="utf-8"))
Q_CFG = CFG.get("qgis") or {{}}
BM_CFG = CFG.get("basemap") or {{}}
project = QgsProject.instance()
project.clear()

# 1. Bottom layer: configurable XYZ basemap
if BM_CFG.get("enabled", True) and BM_CFG.get("uri"):
  basemap = QgsRasterLayer(
      BM_CFG["uri"],
      BM_CFG.get("name") or "Google Satellite Hybrid",
      BM_CFG.get("provider") or "wms",
  )
  if basemap.isValid():
    project.addMapLayer(basemap)

# 2. AOI GeoTIFF: False Color + Min/Max stretch
img_layer = None
if CFG.get("tif_path") and Path(CFG["tif_path"]).is_file():
  tif_p = Path(CFG["tif_path"])
  img_layer = QgsRasterLayer(str(tif_p), tif_p.stem)
  if img_layer.isValid():
    provider = img_layer.dataProvider()
    fc = Q_CFG.get("false_color_bands") or [4, 1, 2]
    b_r, b_g, b_b = int(fc[0]), int(fc[1]), int(fc[2])
    try:
      if provider.bandCount() >= max(b_r, b_g, b_b):
        renderer = QgsMultiBandColorRenderer(provider, b_r, b_g, b_b)
        if Q_CFG.get("contrast_limits", "min_max") == "min_max":
          for band_idx, setter in (
              (b_r, renderer.setRedContrastEnhancement),
              (b_g, renderer.setGreenContrastEnhancement),
              (b_b, renderer.setBlueContrastEnhancement),
          ):
            stats = provider.bandStatistics(band_idx, QgsRasterBandStats.Min | QgsRasterBandStats.Max)
            ce = QgsContrastEnhancement(provider.dataType(band_idx))
            ce.setContrastEnhancementAlgorithm(QgsContrastEnhancement.StretchToMinimumMaximum)
            ce.setMinimumValue(stats.minimumValue)
            ce.setMaximumValue(stats.maximumValue)
            setter(ce)
          origin = QgsRasterMinMaxOrigin()
          lim = getattr(QgsRasterMinMaxOrigin, "MinMax", None)
          if lim is None and hasattr(Qgis, "RasterRangeLimit"):
            lim = Qgis.RasterRangeLimit.MinMax
          if lim is not None:
            origin.setLimits(lim)
          ext = getattr(QgsRasterMinMaxOrigin, "WholeRaster", None)
          if ext is None and hasattr(Qgis, "RasterRangeExtent"):
            ext = Qgis.RasterRangeExtent.WholeRaster
          if ext is not None:
            origin.setExtent(ext)
          acc = getattr(QgsRasterMinMaxOrigin, "Exact", None)
          if acc is None and hasattr(Qgis, "RasterRangeAccuracy"):
            acc = Qgis.RasterRangeAccuracy.Exact
          if acc is not None:
            origin.setStatAccuracy(acc)
          renderer.setMinMaxOrigin(origin)
        img_layer.setRenderer(renderer)
      elif provider.bandCount() == 3:
        # 3-band RGB imagery (Google, Bing, OSM): natural RGB bands (1, 2, 3)
        img_layer.setRenderer(QgsMultiBandColorRenderer(provider, 1, 2, 3))
    except Exception as exc:
      print(f"[geo-tools/review] Raster styling warning: {{exc}}", file=sys.stderr)
    project.setCrs(img_layer.crs())
    project.addMapLayer(img_layer)

# 3. Configurable auxiliary reference layers
for aux in CFG.get("auxiliary_layers") or []:
  aux_path = aux.get("path")
  if not aux_path or not Path(aux_path).is_file():
    continue
  aux_name = aux.get("name") or Path(aux_path).stem
  opacity = float(aux.get("opacity", 0.5))
  color_hex = aux.get("color") or "#ff7f00"
  if aux.get("layer_type") == "vector":
    vl = QgsVectorLayer(aux_path, aux_name, "ogr")
    if vl.isValid():
      try:
        c = QColor(color_hex)
        rgba = f"{{c.red()}},{{c.green()}},{{c.blue()}},{{int(round(opacity * 255))}}"
        sym = QgsFillSymbol.createSimple({{"color": rgba, "outline_color": color_hex, "outline_width": "0.4"}})
        vl.setRenderer(QgsSingleSymbolRenderer(sym))
      except Exception as exc:
        print(f"[geo-tools/review] Aux vector styling warning: {{exc}}", file=sys.stderr)
      project.addMapLayer(vl)
  else:
    rl = QgsRasterLayer(aux_path, aux_name)
    if rl.isValid():
      try:
        if aux.get("style", "single_color_orange") == "single_color_orange":
          prov = rl.dataProvider()
          nd = aux.get("nodata_value", 0.0)
          if nd is not None:
            prov.setUserNoDataValue(1, [QgsRasterRange(float(nd), float(nd))])
          shader_fn = QgsColorRampShader()
          disc = getattr(QgsColorRampShader, "Discrete", None)
          if disc is None and hasattr(Qgis, "ShaderInterpolationMethod"):
            disc = Qgis.ShaderInterpolationMethod.Discrete
          if disc is not None:
            shader_fn.setColorRampType(disc)
          c = QColor(color_hex)
          shader_fn.setColorRampItemList([
              QgsColorRampShader.ColorRampItem(float(nd if nd is not None else 0.0), QColor(0, 0, 0, 0), "Background"),
              QgsColorRampShader.ColorRampItem(1e9, QColor(c.red(), c.green(), c.blue(), 255), aux_name),
          ])
          rs = QgsRasterShader()
          rs.setRasterShaderFunction(shader_fn)
          rl.setRenderer(QgsSingleBandPseudoColorRenderer(prov, 1, rs))
        rl.setOpacity(opacity)
      except Exception as exc:
        print(f"[geo-tools/review] Aux raster styling warning: {{exc}}", file=sys.stderr)
      project.addMapLayer(rl)


def _add_mask_layer(gpkg_path, layer_name, display_name, fill_rgba, stroke_hex, stroke_width):
  if not gpkg_path or not Path(gpkg_path).is_file():
    return None
  vl = QgsVectorLayer(f"{{gpkg_path}}|layername={{layer_name}}", display_name, "ogr")
  if not vl.isValid():
    vl = QgsVectorLayer(gpkg_path, display_name, "ogr")
  if not vl.isValid():
    return None
  try:
    sym = QgsFillSymbol.createSimple({{
        "color": fill_rgba,
        "outline_color": stroke_hex,
        "outline_width": stroke_width,
    }})
    vl.setRenderer(QgsSingleSymbolRenderer(sym))
  except Exception as exc:
    print(f"[geo-tools/review] Mask styling warning: {{exc}}", file=sys.stderr)
  project.addMapLayer(vl)
  return vl


# 4. Cloud & Mining editable vector masks on top
cloud_layer = _add_mask_layer(
    CFG.get("cloud_gpkg"), "cloud_shadow_polygons", "cloud_mask",
    Q_CFG.get("cloud_mask_fill") or "250,204,21,55",
    Q_CFG.get("cloud_mask_stroke") or "#facc15",
    "0.5",
)
mining_layer = _add_mask_layer(
    CFG.get("mining_gpkg"), "mining_polygons", "mining_mask",
    Q_CFG.get("mining_mask_fill") or "0,229,255,55",
    Q_CFG.get("mining_mask_stroke") or "#00e5ff",
    "0.6",
)


def _finalize_view():
  if iface is None:
    return
  active = mining_layer or cloud_layer or img_layer
  if active is not None:
    iface.setActiveLayer(active)
  if img_layer is not None and img_layer.isValid():
    ext = img_layer.extent()
    ext.scale(1.04)
    iface.mapCanvas().setExtent(ext)
    iface.mapCanvas().refresh()


_finalize_view()
QTimer.singleShot(400, _finalize_view)
'''
  py_path.write_text(launcher_code, encoding="utf-8")

  layer_names = [p.name for p in aoi_files]
  layer_names.extend(a["name"] for a in aux_layers)
  if cfg.basemap.enabled:
    layer_names.append(cfg.basemap.name)
  return py_path, layer_names


def find_qgis_executable(cfg: ReviewConfig) -> str | None:
  """Locates the QGIS executable from config, `QGIS_BIN`, or PATH."""
  if cfg.qgis.qgis_bin:
    cand = shutil.which(cfg.qgis.qgis_bin) or (
        cfg.qgis.qgis_bin if Path(cfg.qgis.qgis_bin).is_file() else None
    )
    if cand:
      return cand
  return os.environ.get("QGIS_BIN") or shutil.which("qgis") or shutil.which("qgis-bin")


def launch_aoi_in_qgis(
    *,
    cfg: ReviewConfig,
    sample_id: str,
    aoi_folder: str,
    attempt_id: str = "",
) -> dict[str, Any]:
  """Resolves files, writes launcher script, and spawns QGIS detached."""
  files = resolve_aoi_qgis_files(cfg.workspace_dir, aoi_folder, attempt_id)
  if not files:
    return {"ok": False, "status": 404, "error": "No GeoTIFF/GPKG files found in AOI folder."}
  qgis_bin = find_qgis_executable(cfg)
  if not qgis_bin:
    return {
        "ok": False,
        "status": 500,
        "error": "QGIS executable not found in PATH (configure qgis.qgis_bin or QGIS_BIN).",
    }
  launcher_py, layer_names = write_qgis_launcher_script(
      workspace_dir=cfg.workspace_dir,
      sample_id=sample_id,
      aoi_files=files,
      cfg=cfg,
  )
  try:
    subprocess.Popen(
        [qgis_bin, "--nologo", "--code", str(launcher_py)],
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
  except Exception as exc:  # pylint: disable=broad-except
    return {"ok": False, "status": 500, "error": f"Failed to launch QGIS: {exc}"}
  return {"ok": True, "status": 200, "files": layer_names, "launcher": str(launcher_py)}
