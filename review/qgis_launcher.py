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
import sys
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


def _resolve_executable(candidate: str | None) -> str | None:
  """Resolves an executable path from a file path or PATH lookup."""
  if not candidate or not candidate.strip():
    return None
  raw = candidate.strip()
  cand_path = Path(raw).expanduser()
  if cand_path.is_file():
    return str(cand_path)
  return shutil.which(raw)


def _find_qgis_in_dir(base_dir: str | Path | None) -> str | None:
  """Searches standard executable subpaths inside a mounted QGIS directory."""
  if not base_dir:
    return None
  root = Path(str(base_dir)).expanduser()
  if not root.is_dir():
    return None
  for rel in ("bin/qgis", "qgis", "bin/qgis-bin"):
    cand = root / rel
    if cand.is_file():
      return str(cand)
  return None


def find_qgis_executable(cfg: ReviewConfig) -> str | None:
  """Locates QGIS from config, `QGIS_BIN`, `QGIS_DIR`, `/opt/qgis`, or PATH."""
  for candidate in (cfg.qgis.qgis_bin, os.environ.get("QGIS_BIN")):
    resolved = _resolve_executable(candidate)
    if resolved:
      return resolved
  for base_dir in (os.environ.get("QGIS_DIR"), "/opt/qgis"):
    resolved = _find_qgis_in_dir(base_dir)
    if resolved:
      return resolved
  return shutil.which("qgis") or shutil.which("qgis-bin")


def _infer_qgis_prefix(qgis_bin: str, env: dict[str, str]) -> Path | None:
  """Infers a self-contained (e.g. Conda/bind-mounted) QGIS prefix directory."""
  env_dir = env.get("QGIS_DIR", "").strip()
  if env_dir:
    cand = Path(env_dir).expanduser()
    if cand.is_dir():
      return cand
  bin_path = Path(qgis_bin).expanduser()
  if bin_path.parent.name == "bin":
    prefix = bin_path.parent.parent
    if prefix not in (Path("/"), Path("/usr"), Path("/usr/local")) and (
        (prefix / "conda-meta").is_dir() or (prefix / "share" / "qgis").is_dir()
    ):
      return prefix
  return None


def build_qgis_subprocess_env(
    qgis_bin: str,
    base_env: dict[str, str] | None = None,
) -> dict[str, str]:
  """Builds an isolated environment for launching QGIS without Python venv leakage.

  Strips active geo-tools virtualenv / Conda variables so the host QGIS runtime
  (and its bundled PyQGIS + user plugins under `$HOME`) never collides with
  geo-tools' local Python environment. When invoking a self-contained prefix
  binary directly (rather than a host wrapper like `/usr/local/bin/qgis`), also
  wires Conda/Qt/GDAL/PROJ paths cleanly.
  """
  env = dict(os.environ if base_env is None else base_env)

  venv_dir = env.get("VIRTUAL_ENV", "").strip()
  old_conda = env.get("CONDA_PREFIX", "").strip()
  for key in (
      "PYTHONHOME",
      "PYTHONPATH",
      "VIRTUAL_ENV",
      "CONDA_PREFIX",
      "CONDA_DEFAULT_ENV",
      "CONDA_SHLVL",
      "CONDA_PROMPT_MODIFIER",
      "PROJ_LIB",
      "PROJ_DATA",
      "GDAL_DATA",
  ):
    env.pop(key, None)

  strip_bins = {"/opt/venv/bin"}
  if venv_dir:
    strip_bins.add(str(Path(venv_dir) / "bin"))
  if old_conda:
    strip_bins.add(str(Path(old_conda) / "bin"))
  # Also strip current Python interpreter's bin dir when running inside a local .venv.
  cur_py_bin = Path(sys.executable).resolve().parent
  if cur_py_bin not in (Path("/usr/bin"), Path("/usr/local/bin"), Path("/bin")):
    strip_bins.add(str(cur_py_bin))

  path_entries = [p for p in env.get("PATH", "").split(os.pathsep) if p]
  filtered_path = [p for p in path_entries if p not in strip_bins]

  prefix = _infer_qgis_prefix(qgis_bin, env)
  if prefix is not None:
    bin_dir = prefix / "bin"
    if bin_dir.is_dir():
      filtered_path = [str(bin_dir), *[p for p in filtered_path if p != str(bin_dir)]]
    env["CONDA_PREFIX"] = str(prefix)
    env["QGIS_PREFIX_PATH"] = str(prefix)

    proj_dir = prefix / "share" / "proj"
    if proj_dir.is_dir():
      env["PROJ_LIB"] = str(proj_dir)
      env["PROJ_DATA"] = str(proj_dir)

    gdal_dir = prefix / "share" / "gdal"
    if gdal_dir.is_dir():
      env["GDAL_DATA"] = str(gdal_dir)

    qt_plugin_dirs = [
        d for d in (
            prefix / "lib" / "qt6" / "plugins",
            prefix / "plugins",
            prefix / "lib" / "qt5" / "plugins",
        )
        if d.is_dir()
    ]
    if qt_plugin_dirs:
      env["QT_PLUGIN_PATH"] = os.pathsep.join(str(d) for d in qt_plugin_dirs)

    lib_dir = prefix / "lib"
    if lib_dir.is_dir():
      existing_ld = [p for p in env.get("LD_LIBRARY_PATH", "").split(os.pathsep) if p]
      env["LD_LIBRARY_PATH"] = os.pathsep.join(
          [str(lib_dir), *[p for p in existing_ld if p != str(lib_dir)]]
      )

  env["PATH"] = os.pathsep.join(filtered_path)

  forced_qpa = env.get("GEOTOOLS_QT_QPA_PLATFORM", "").strip()
  if forced_qpa and forced_qpa.lower() != "auto":
    env["QT_QPA_PLATFORM"] = forced_qpa
  elif prefix is not None and not env.get("QT_QPA_PLATFORM"):
    has_wayland_plugin = False
    for plugin_root in (
        prefix / "lib" / "qt6" / "plugins",
        prefix / "plugins",
        prefix / "lib" / "qt5" / "plugins",
    ):
      if any(
          (plugin_root / "platforms" / fname).is_file()
          for fname in ("libqwayland.so", "libqwayland-generic.so")
      ):
        has_wayland_plugin = True
        break
    if env.get("WAYLAND_DISPLAY") and has_wayland_plugin:
      env["QT_QPA_PLATFORM"] = "wayland;xcb" if env.get("DISPLAY") else "wayland"
    elif env.get("DISPLAY"):
      env["QT_QPA_PLATFORM"] = "xcb"

  # Ensure a writable HOME if running in a minimal environment where HOME is unset or '/'.
  home_val = env.get("HOME", "").strip()
  if not home_val or home_val == "/" or not os.access(home_val, os.W_OK):
    fallback_home = Path("/tmp/geotools_qgis_home")
    try:
      fallback_home.mkdir(parents=True, exist_ok=True)
    except OSError:
      pass
    env["HOME"] = str(fallback_home)
    env.setdefault("XDG_CONFIG_HOME", str(fallback_home / ".config"))
    env.setdefault("XDG_CACHE_HOME", str(fallback_home / ".cache"))
    env.setdefault("XDG_DATA_HOME", str(fallback_home / ".local" / "share"))

  return env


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
        "error": (
            "QGIS executable not found in PATH. Configure qgis.qgis_bin in "
            "geotools_config.yaml or set QGIS_BIN."
        ),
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
        env=build_qgis_subprocess_env(qgis_bin),
    )
  except Exception as exc:  # pylint: disable=broad-except
    return {"ok": False, "status": 500, "error": f"Failed to launch QGIS: {exc}"}
  return {
      "ok": True,
      "status": 200,
      "files": layer_names,
      "launcher": str(launcher_py),
      "qgis_bin": qgis_bin,
  }
