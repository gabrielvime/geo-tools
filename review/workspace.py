"""Centralized and single-run review workspace organizer with configurable linking.

Supports unifying multiple acquisition runs (e.g. Sentinel-2 + CBERS-4A) into
a single centralized review hub using hardlinks, symlinks, or file copies,
while preserving all prior human reviews and QGIS vector masks.
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import math
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from PIL import Image

from review.config import AuxiliaryLayerConfig, ReviewConfig
from review.schema import (
    CLOUD_STATUS_OPTIONS,
    REVIEW_CONFIDENCE_OPTIONS,
    clean_int,
    clean_num,
    clean_str,
    is_missing,
    resolve_confirmed_class,
    resolve_processed_image as _resolve_processed_image,
)
from review.server import write_review_csv
from review.ui import write_review_html

logger = logging.getLogger(__name__)


def _stretch_preview(chw: np.ndarray, indices: tuple[int, int, int], size: int = 384) -> Image.Image:
  if chw.dtype == np.uint8:
    rgb_u8 = np.stack([chw[i] for i in indices], axis=-1)
    return Image.fromarray(rgb_u8, mode="RGB").resize((size, size), Image.Resampling.BILINEAR)
  rgb = np.stack([chw[i] for i in indices], axis=-1).astype(np.float32)
  out = np.zeros_like(rgb, dtype=np.uint8)
  for c in range(3):
    band = rgb[:, :, c]
    finite = band[np.isfinite(band)]
    if finite.size == 0:
      continue
    lo, hi = np.percentile(finite, [2, 98])
    if hi - lo <= 1e-8:
      hi = lo + 1.0
    scaled = np.clip((band - lo) / (hi - lo), 0.0, 1.0) * 255.0
    out[:, :, c] = np.nan_to_num(scaled, nan=0.0).astype(np.uint8)
  return Image.fromarray(out, mode="RGB").resize((size, size), Image.Resampling.BILINEAR)


def _overlay_masks(rgb_img: Image.Image, n_hw: np.ndarray, v_hw: np.ndarray) -> Image.Image:
  base = np.asarray(rgb_img, dtype=np.uint8).copy()
  size = base.shape[0]
  n_small = np.asarray(
      Image.fromarray((n_hw > 0).astype(np.uint8) * 255).resize(
          (size, size), Image.Resampling.NEAREST
      )
  ) > 0
  v_small = np.asarray(
      Image.fromarray((v_hw > 0).astype(np.uint8) * 255).resize(
          (size, size), Image.Resampling.NEAREST
      )
  ) > 0
  other_inv = (~v_small) & (~n_small)
  base[other_inv] = (0.5 * base[other_inv] + 0.5 * np.array([255, 215, 0])).astype(np.uint8)
  base[n_small] = np.array([255, 40, 40], dtype=np.uint8)
  return Image.fromarray(base, mode="RGB")


def _aoi_folder(
    ws_dir: Path,
    sensor_id: str,
    class_candidate: str,
    sample_id: str,
    organization: str = "sensor_class_aoi",
) -> Path:
  if organization == "flat":
    return ws_dir / "qgis_aois" / sample_id
  cls_dir = "negative" if str(class_candidate).strip().lower() == "negative" else "positive"
  return ws_dir / "qgis_aois" / str(sensor_id).strip().lower() / cls_dir / sample_id


def link_or_copy(src: Path, dst: Path, link_mode: str = "hardlink") -> None:
  """Materializes `src` at `dst` using hardlink, symlink, or copy (never overwrites)."""
  if not src.is_file() or dst.is_file() or dst.is_symlink():
    return
  dst.parent.mkdir(parents=True, exist_ok=True)
  if link_mode == "copy":
    shutil.copy2(src, dst)
    return
  if link_mode == "symlink":
    try:
      os.symlink(os.path.relpath(src.resolve(), dst.parent.resolve()), dst)
      return
    except OSError:
      shutil.copy2(src, dst)
      return
  # Default: hardlink (falls back to copy across filesystems).
  try:
    os.link(src, dst)
  except OSError:
    shutil.copy2(src, dst)


def _ensure_cloud_gpkg(gpkg_path: Path, *, epsg: int) -> None:
  """Creates an empty single-layer Polygon GeoPackage for clouds (never overwrites)."""
  if gpkg_path.is_file():
    return
  gpkg_path.parent.mkdir(parents=True, exist_ok=True)
  crs = f"EPSG:{epsg}"
  gpd.GeoDataFrame(
      {
          "mask_class": pd.Series(dtype="object"),
          "note": pd.Series(dtype="object"),
          "geometry": gpd.GeoSeries([], crs=crs),
      },
      crs=crs,
  ).to_file(
      gpkg_path,
      layer="cloud_shadow_polygons",
      driver="GPKG",
      geometry_type="MultiPolygon",
  )


def _ensure_mining_gpkg(gpkg_path: Path, *, epsg: int) -> None:
  """Creates an empty single-layer Polygon GeoPackage for mining (never overwrites)."""
  if gpkg_path.is_file():
    return
  gpkg_path.parent.mkdir(parents=True, exist_ok=True)
  crs = f"EPSG:{epsg}"
  gpd.GeoDataFrame(
      {
          "class_id": pd.Series(dtype="int64"),
          "note": pd.Series(dtype="object"),
          "geometry": gpd.GeoSeries([], crs=crs),
      },
      crs=crs,
  ).to_file(
      gpkg_path,
      layer="mining_polygons",
      driver="GPKG",
      geometry_type="MultiPolygon",
  )


def _sha256_file(path: Path) -> str:
  h = hashlib.sha256()
  with path.open("rb") as fh:
    for chunk in iter(lambda: fh.read(1 << 20), b""):
      h.update(chunk)
  return h.hexdigest()


def _sanitize_json(obj: Any) -> Any:
  if isinstance(obj, dict):
    return {str(k): _sanitize_json(v) for k, v in obj.items()}
  if isinstance(obj, (list, tuple)):
    return [_sanitize_json(v) for v in obj]
  if isinstance(obj, float):
    return obj if math.isfinite(obj) else None
  if isinstance(obj, (np.floating, np.integer)):
    val = obj.item()
    return val if (not isinstance(val, float) or math.isfinite(val)) else None
  if isinstance(obj, np.bool_):
    return bool(obj)
  return obj


def _write_strict_json(path: Path, payload: Any) -> None:
  path.parent.mkdir(parents=True, exist_ok=True)
  path.write_text(
      json.dumps(_sanitize_json(payload), indent=2, ensure_ascii=False, allow_nan=False) + "\n",
      encoding="utf-8",
  )


def _ensure_zero_mining_tif(
    mask_path: Path,
    *,
    reference_image_path: Path,
    aoi_id: str,
    sensor_id: str,
) -> str | None:
  """Creates a binary UInt8 all-zeros mining GeoTIFF aligned to `reference_image_path`."""
  if mask_path.is_file():
    return _sha256_file(mask_path)
  if not reference_image_path.is_file():
    return None
  from acquisition.export import _write_geotiff_atomic  # pylint: disable=import-outside-toplevel
  from acquisition.geometry import TargetGridSpec  # pylint: disable=import-outside-toplevel

  with rasterio.open(reference_image_path) as src:
    grid = TargetGridSpec(
        aoi_id=aoi_id,
        sensor_id=sensor_id,
        crs=src.crs.to_string(),
        gsd_m=float(abs(src.res[0])),
        width=src.width,
        height=src.height,
        bounds=tuple(src.bounds),
        transform=src.transform,
    )
  zeros = np.zeros((1, grid.height, grid.width), dtype=np.uint8)
  return _write_geotiff_atomic(
      mask_path,
      zeros,
      grid,
      ("MINING_MASK",),
      dtype="uint8",
      predictor=2,
  )


def _write_serve_shim(path: Path) -> None:
  """Writes a minimal host launcher delegating directly to `geo-tools/review/server.py`."""
  geo_tools_dir = Path(__file__).resolve().parent.parent
  script = f'''#!/usr/bin/env python3
"""Thin launcher delegating to geo-tools/review/server.py."""
import argparse
import sys
from pathlib import Path

WS_DIR = Path(__file__).resolve().parent
# Locate geo-tools dynamically (works on both host and Docker).
for cand in (
    Path({json.dumps(str(geo_tools_dir))}),
    *(p / "geo-tools" for p in WS_DIR.parents),
):
  if (cand / "review" / "server.py").is_file():
    sys.path.insert(0, str(cand))
    break

from review.server import load_config_for_workspace, serve_review_workspace

if __name__ == "__main__":
  parser = argparse.ArgumentParser(description="Serve geo-tools review workspace locally.")
  parser.add_argument("--port", type=int, default=None, help="Override HTTP port (default: config/8765)")
  parser.add_argument("--host", type=str, default=None, help="Override bind host (default: 127.0.0.1)")
  parser.add_argument("--aux-dir", type=Path, default=None, help="Override auxiliary layers directory")
  args = parser.parse_args()
  cfg = load_config_for_workspace(workspace_dir=WS_DIR, aux_dir_override=args.aux_dir)
  serve_review_workspace(cfg, host=args.host, port=args.port)
'''
  path.write_text(script, encoding="utf-8")
  path.chmod(0o755)


def _write_guide_md(path: Path, cfg: ReviewConfig) -> None:
  ws_dir = cfg.workspace_dir
  runs_str = "\n".join(f"- `{r.name}` (`{r}`)" for r in cfg.runs) or "- (single run)"
  text = f"""# QGIS Annotation & Visual Review Guide — `{cfg.workspace_id}`

Managed by **`geo-tools/review`** (`link_mode={cfg.link_mode}`, `organization={cfg.organization}`).

## 1. Included Runs
{runs_str}

## 2. Launching the Centralized Review Panel (Host Python, no Docker needed)

```bash
python3 geo-tools/review_dataset.py serve --workspace "{ws_dir}"
```

Or with a custom auxiliary directory / port:

```bash
python3 geo-tools/review_dataset.py serve \\
  --workspace "{ws_dir}" \\
  --aux-dir "/path/to/auxiliary_layers" \\
  --port {cfg.port}
```

Open `http://{cfg.host}:{cfg.port}/review_app.html` in your browser.
- Click **Open in QGIS** on any AOI to launch QGIS automatically with False Color (`R=NIR, G=Red, B=Green`), exact `Min / max`, configured auxiliary layers, `Google Satellite Hybrid`, and editable vector masks.
- Click **⚙ Settings** in the top bar to inspect or update `aux_dir` at runtime.

## 3. Applying Reviews Back to Run Metadata

From `geo-tools/`:

```bash
docker compose run --rm geotools \\
  python /app/review_dataset.py apply --workspace "{ws_dir}"
```
"""
  path.write_text(text, encoding="utf-8")


def _load_prior_reviews(paths: list[Path]) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
  """Merges prior `human_review.json` files (later paths take precedence on edited entries)."""
  merged: dict[str, dict[str, Any]] = {}
  meta: dict[str, Any] = {}
  for path in paths:
    if not path.is_file():
      continue
    try:
      loaded = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # pylint: disable=broad-except
      continue
    loaded_meta = loaded.get("review_meta") or {}
    for k, v in loaded_meta.items():
      if v and not meta.get(k):
        meta[k] = v
    for entry in loaded.get("samples") or []:
      sid = str(entry.get("sample_id") or "")
      if not sid:
        continue
      # Prefer edited/non-pending entries over blank template entries.
      prev = merged.get(sid)
      is_edited = (
          entry.get("decision") in ("accepted", "rejected")
          or bool(entry.get("tags"))
          or bool(str(entry.get("review_note") or "").strip())
          or entry.get("cloud_status") not in (None, "", "undetermined")
          or entry.get("candidate_class_review") not in (None, "", "pending")
      )
      if prev is None or is_edited:
        merged[sid] = entry
  return merged, meta


def _find_default_aux_dir(anchor: Path) -> tuple[Path | None, list[AuxiliaryLayerConfig]]:
  rel = Path("inventory/sources/mapbiomas/monitor_v2/mining_mined-substance_2025.tif")
  for parent in anchor.expanduser().resolve().parents:
    cand = parent / rel
    if cand.is_file():
      return cand.parent, [
          AuxiliaryLayerConfig(
              name="MapBiomas Mining 2025",
              path=cand,
              layer_type="raster",
              style="single_color_orange",
              color="#ff7f00",
              opacity=0.5,
              nodata_value=0.0,
              enabled=True,
          )
      ]
  return None, []


def _build_workspace_from_records(
    *,
    cfg: ReviewConfig,
    sample_records: list[tuple[Path, dict[str, Any]]],
    pair_rows: list[dict[str, Any]],
    aoi_bounds_map: dict[str, tuple[float, float, float, float]],
    prior_review_paths: list[Path],
) -> Path:
  """Core workspace builder shared by both centralized multi-run hubs and single runs."""
  cfg.validate()
  ws_dir = cfg.workspace_dir.expanduser().resolve()
  previews_dir = ws_dir / "previews"
  ws_dir.mkdir(parents=True, exist_ok=True)
  previews_dir.mkdir(parents=True, exist_ok=True)

  pair_by_sample: dict[str, dict[str, Any]] = {}
  for pr in pair_rows:
    pair_by_sample[str(pr["cbers_sample_id"])] = pr
    pair_by_sample[str(pr["sentinel_sample_id"])] = pr

  existing_review_path = ws_dir / "human_review.json"
  prior_reviews, prior_meta = _load_prior_reviews(prior_review_paths + [existing_review_path])

  catalog_rows: list[dict[str, Any]] = []
  ui_items: list[dict[str, Any]] = []

  for run_dir, row in sample_records:
    if not row.get("is_effective_attempt", True):
      continue
    run_dir = run_dir.expanduser().resolve()
    sample_id = str(row["sample_id"])
    attempt_id = str(row["attempt_id"])
    aoi_id = str(row["aoi_id"])
    sensor_id = str(row["sensor_id"])
    class_cand = str(row.get("class_candidate") or "positive")
    is_negative = class_cand.strip().lower() == "negative"

    img_src = _resolve_processed_image(run_dir, sensor_id, sample_id, attempt_id)
    qual_dir = run_dir / "quality" / sensor_id / sample_id / attempt_id
    n_path = qual_dir / "nodata_mask.tif"
    v_path = qual_dir / "validity_mask.tif"

    # Locate optional legacy per-run QGIS folder so existing edits are hardlinked seamlessly.
    src_aoi_dir = _aoi_folder(run_dir / "review_workspace", sensor_id, class_cand, sample_id)
    aoi_dir = _aoi_folder(ws_dir, sensor_id, class_cand, sample_id, cfg.organization)
    aoi_dir.mkdir(parents=True, exist_ok=True)

    aoi_tif = aoi_dir / f"{attempt_id}.tif"
    if img_src.is_file():
      link_or_copy(img_src, aoi_tif, cfg.link_mode)

    cloud_gpkg = aoi_dir / "cloud_mask.gpkg"
    cloud_tif = aoi_dir / "cloud_mask.tif"
    mining_gpkg = aoi_dir / "mining_mask.gpkg"
    mining_tif = aoi_dir / "mining_mask.tif"

    # Link existing masks from the source run's review_workspace if present (same inode via hardlink!).
    if src_aoi_dir.is_dir() and src_aoi_dir.resolve() != aoi_dir.resolve():
      for fname in ("cloud_mask.gpkg", "cloud_mask.tif", "mining_mask.gpkg", "mining_mask.tif"):
        if (src_aoi_dir / fname).is_file():
          link_or_copy(src_aoi_dir / fname, aoi_dir / fname, cfg.link_mode)

    bounds = aoi_bounds_map.get(aoi_id)
    if bounds is not None:
      prev = prior_reviews.get(sample_id, {})
      was_deleted = bool(prev.get("no_clouds")) or (
          src_aoi_dir.is_dir()
          and src_aoi_dir.resolve() != aoi_dir.resolve()
          and not (src_aoi_dir / "cloud_mask.gpkg").is_file()
          and not (src_aoi_dir / "cloud_mask.tif").is_file()
      )
      if not cloud_gpkg.is_file() and not cloud_tif.is_file() and not was_deleted:
        _ensure_cloud_gpkg(cloud_gpkg, epsg=cfg.epsg)
      if not is_negative and not mining_gpkg.is_file():
        _ensure_mining_gpkg(mining_gpkg, epsg=cfg.epsg)

    if img_src.is_file():
      _ensure_zero_mining_tif(
          mining_tif,
          reference_image_path=img_src,
          aoi_id=aoi_id,
          sensor_id=sensor_id,
      )
      if is_negative:
        neg_ann_path = run_dir / "annotations" / "masks" / sensor_id / f"{sample_id}_mining_mask.tif"
        neg_sha = _ensure_zero_mining_tif(
            neg_ann_path,
            reference_image_path=img_src,
            aoi_id=aoi_id,
            sensor_id=sensor_id,
        )
        row["mining_mask_source"] = "negative_zero_auto"
        row["mining_mask_path"] = neg_ann_path.relative_to(run_dir).as_posix()
        row["mining_mask_sha256"] = neg_sha
        row["mining_pixel_count"] = 0
        row["mining_fraction"] = 0.0

    # Reuse or hardlink PNG previews from source run before rendering from GeoTIFF.
    rgb_rel = None
    fcc_rel = None
    ovl_rel = None
    if img_src.is_file() and n_path.is_file() and v_path.is_file():
      rgb_out = previews_dir / f"{sample_id}_rgb.png"
      fcc_out = previews_dir / f"{sample_id}_fcc.png"
      ovl_out = previews_dir / f"{sample_id}_overlay.png"
      src_prev_dir = run_dir / "review_workspace" / "previews"
      if src_prev_dir.is_dir() and src_prev_dir.resolve() != previews_dir.resolve():
        for fn in (f"{sample_id}_rgb.png", f"{sample_id}_fcc.png", f"{sample_id}_overlay.png"):
          if (src_prev_dir / fn).is_file():
            link_or_copy(src_prev_dir / fn, previews_dir / fn, cfg.link_mode)
      if not (rgb_out.is_file() and ovl_out.is_file()):
        with rasterio.open(img_src) as si, rasterio.open(n_path) as sn, rasterio.open(v_path) as sv:
          arr = si.read()
          n_hw = sn.read(1)
          v_hw = sv.read(1)
        rgb_img = _stretch_preview(arr, (0, 1, 2), size=384)
        ovl_img = _overlay_masks(rgb_img, n_hw, v_hw)
        rgb_img.save(rgb_out, format="PNG")
        ovl_img.save(ovl_out, format="PNG")
        if arr.shape[0] >= 4:
          fcc_img = _stretch_preview(arr, (3, 0, 1), size=384)
          fcc_img.save(fcc_out, format="PNG")
      rgb_rel = rgb_out.relative_to(ws_dir).as_posix()
      fcc_rel = fcc_out.relative_to(ws_dir).as_posix() if fcc_out.is_file() else None
      ovl_rel = ovl_out.relative_to(ws_dir).as_posix()

    gs_cmp_src = run_dir / "report" / "gs_comparisons" / f"{sample_id}_gs_before_after.png"
    gs_rel = None
    if gs_cmp_src.is_file():
      gs_dst = previews_dir / f"{sample_id}_gs_before_after.png"
      link_or_copy(gs_cmp_src, gs_dst, cfg.link_mode)
      gs_rel = gs_dst.relative_to(ws_dir).as_posix()

    has_cloud_polygons = False
    if cloud_gpkg.is_file():
      try:
        gdf_c = gpd.read_file(cloud_gpkg, layer="cloud_shadow_polygons")
        has_cloud_polygons = not gdf_c.empty
      except Exception:  # pylint: disable=broad-except
        has_cloud_polygons = False
    cloud_deleted = (not cloud_gpkg.is_file()) and (not cloud_tif.is_file())

    pair_info = pair_by_sample.get(sample_id)
    prev = prior_reviews.get(sample_id, {})

    default_decision = "rejected" if row.get("attempt_status") == "rejected" else "pending"
    prev_dec = prev.get("decision")
    if prev_dec not in ("pending", "accepted", "rejected"):
      if prev.get("rejected") or prev.get("review_status") == "rejected":
        prev_dec = "rejected"
      elif prev.get("review_status") in ("approved", "accepted"):
        prev_dec = "accepted"
      else:
        prev_dec = default_decision

    prev_cloud_status = str(prev.get("cloud_status") or "").strip().lower()
    if prev_cloud_status not in CLOUD_STATUS_OPTIONS:
      if prev.get("no_clouds") or cloud_deleted:
        prev_cloud_status = "clear"
      elif prev.get("has_manual_qgis_mask") or has_cloud_polygons or cloud_tif.is_file():
        prev_cloud_status = "cloudy"
      else:
        prev_cloud_status = "undetermined"

    raw_rej_reason = prev.get("rejection_reason")
    if is_missing(raw_rej_reason):
      raw_rej_reason = row.get("reason_code")
    if prev_dec == "accepted" or is_missing(raw_rej_reason):
      norm_rej_reason: str | None = None
    else:
      norm_rej_reason = str(raw_rej_reason).strip()

    pair_id_clean = clean_str(row.get("pair_id"), "")
    reason_code_clean = clean_str(row.get("reason_code"), "")

    prev_class_rev = clean_str(
        prev.get("candidate_class_review", row.get("candidate_class_review")), "pending"
    )
    prev_target_vis = clean_str(
        prev.get("target_visibility", row.get("target_visibility")), "uncertain"
    )
    raw_conf = clean_str(prev.get("review_confidence", row.get("review_confidence")), "").lower()
    if raw_conf in REVIEW_CONFIDENCE_OPTIONS:
      prev_confidence: str | None = raw_conf
    elif prev_dec == "accepted":
      prev_confidence = "high"
    else:
      prev_confidence = None

    confirmed_cls_init, _ = resolve_confirmed_class(class_cand, prev_class_rev)
    if (
        prev_dec == "accepted"
        and confirmed_cls_init == "negative"
        and prev_target_vis == "uncertain"
    ):
      prev_target_vis = "negative"

    aoi_rel = aoi_dir.relative_to(ws_dir).as_posix()
    ui_items.append({
        "sample_id": sample_id,
        "attempt_id": attempt_id,
        "aoi_id": aoi_id,
        "sensor_id": sensor_id,
        "split": clean_str(row.get("split")),
        "group_id": clean_str(row.get("group_id")),
        "source_type": clean_str(row.get("source_type")),
        "class_candidate": class_cand,
        "pair_id": pair_id_clean,
        "stac_item_id": clean_str(row.get("stac_item_id")),
        "source_run": run_dir.name,
        "acquisition_datetime": clean_str(row.get("acquisition_datetime")),
        "attempt_status": clean_str(row.get("attempt_status")),
        "reason_code": reason_code_clean,
        "available_scene_count": clean_int(row.get("available_scene_count")),
        "nodata_fraction": clean_num(row.get("nodata_fraction")),
        "nodata_max_distance_m": clean_num(row.get("nodata_max_distance_m")),
        "numeric_valid_fraction": clean_num(row.get("numeric_valid_fraction")),
        "valid_fraction": clean_num(row.get("valid_fraction")),
        "cloud_shadow_fraction": clean_num(row.get("cloud_shadow_fraction")),
        "atmospheric_review_status": clean_str(row.get("atmospheric_review_status"), "pending"),
        "mining_mask_source": clean_str(
            row.get("mining_mask_source"), "negative_zero_auto" if is_negative else "pending"
        ),
        "sam_mean_deg": clean_num(row.get("sam_mean_deg")),
        "ergas": clean_num(row.get("ergas")),
        "cbers_native_dn_min": clean_int(row.get("cbers_native_dn_min")),
        "cbers_native_dn_max": clean_int(row.get("cbers_native_dn_max")),
        "preview_visibility_score": clean_num(row.get("preview_visibility_score")),
        "scene_substituted": (
            False if is_missing(row.get("scene_substituted")) else bool(row.get("scene_substituted"))
        ),
        "pair_metrics": {
            "delta_days": clean_num(pair_info.get("delta_days")),
            "shift_dx_m": clean_num(pair_info.get("shift_dx_m")),
            "shift_dy_m": clean_num(pair_info.get("shift_dy_m")),
            "coregistration_rmse_m": clean_num(pair_info.get("coregistration_rmse_m")),
            "common_valid_fraction": clean_num(pair_info.get("common_valid_fraction")),
            "shift_adjusted_common_valid_fraction": clean_num(
                pair_info.get("shift_adjusted_common_valid_fraction")
            ),
        } if pair_info else None,
        "paths": {
            "aoi_folder": aoi_rel,
            "processed_tif": aoi_tif.relative_to(ws_dir).as_posix() if aoi_tif.is_file() else "",
            "cloud_mask_gpkg": cloud_gpkg.relative_to(ws_dir).as_posix() if cloud_gpkg.is_file() else "",
            "mining_mask_gpkg": (
                mining_gpkg.relative_to(ws_dir).as_posix()
                if (not is_negative and mining_gpkg.is_file())
                else ""
            ),
            "mining_mask_tif": mining_tif.relative_to(ws_dir).as_posix() if mining_tif.is_file() else "",
        },
        "previews": {
            "rgb": rgb_rel,
            "fcc": fcc_rel,
            "overlay": ovl_rel,
            "gs_before_after": gs_rel,
        },
        "cloud_mask_detected": has_cloud_polygons or cloud_tif.is_file(),
        "cloud_file_deleted": cloud_deleted,
        "review": {
            "decision": prev_dec,
            "rejected": prev_dec == "rejected",
            "review_status": "approved" if prev_dec == "accepted" else prev_dec,
            "cloud_status": prev_cloud_status,
            "no_clouds": prev_cloud_status == "clear",
            "has_manual_qgis_mask": bool(
                prev.get("has_manual_qgis_mask", has_cloud_polygons or cloud_tif.is_file())
            ),
            "rejection_reason": norm_rej_reason,
            "tags": list(prev.get("tags") or []),
            "target_visibility": prev_target_vis,
            "candidate_class_review": prev_class_rev,
            "review_confidence": prev_confidence,
            "visible_change": clean_str(
                prev.get("visible_change", pair_info.get("visible_change", "uncertain") if pair_info else "")
            ),
            "pair_status": clean_str(
                prev.get("pair_status", pair_info.get("pair_status", "pending") if pair_info else "")
            ),
            "review_note": clean_str(prev.get("review_note", row.get("review_note"))),
        },
    })

    catalog_rows.append({
        "sample_id": sample_id,
        "aoi_id": aoi_id,
        "sensor_id": sensor_id,
        "class_candidate": class_cand,
        "split": clean_str(row.get("split")),
        "pair_id": pair_id_clean,
        "source_run": run_dir.name,
        "aoi_folder": aoi_rel,
        "processed_tif": aoi_tif.relative_to(ws_dir).as_posix() if aoi_tif.is_file() else "",
        "cloud_mask_gpkg": (
            cloud_gpkg.relative_to(ws_dir).as_posix() if cloud_gpkg.is_file() else "(deleted/no_clouds)"
        ),
        "mining_mask_gpkg": mining_gpkg.relative_to(ws_dir).as_posix() if not is_negative else "",
        "mining_mask_tif": mining_tif.relative_to(ws_dir).as_posix() if mining_tif.is_file() else "",
        "mining_mask_status": "negative_zero_auto" if is_negative else "positive_to_annotate",
    })

  cat_csv = ws_dir / "qgis_layers_catalog.csv"
  with cat_csv.open("w", newline="", encoding="utf-8") as handle:
    cols = list(catalog_rows[0].keys()) if catalog_rows else ["sample_id"]
    w = csv.DictWriter(handle, fieldnames=cols)
    w.writeheader()
    w.writerows(catalog_rows)

  template_payload = {
      "run_id": cfg.workspace_id,
      "generated_at_utc": datetime.now(timezone.utc).isoformat(),
      "review_meta": {
          "reviewer_id": prior_meta.get("reviewer_id", ""),
          "decision": prior_meta.get("decision", "PENDING"),
          "notes": prior_meta.get("notes", ""),
      },
      "samples": [
          {
              "sample_id": it["sample_id"],
              "aoi_id": it["aoi_id"],
              "sensor_id": it["sensor_id"],
              "split": it["split"],
              "class_candidate": it["class_candidate"],
              "pair_id": it["pair_id"],
              "stac_item_id": it["stac_item_id"],
              "source_run": it["source_run"],
              **it["review"],
          }
          for it in ui_items
      ],
  }
  _write_strict_json(ws_dir / "human_review_template.json", template_payload)
  if not existing_review_path.is_file():
    _write_strict_json(existing_review_path, template_payload)

  write_review_csv(ws_dir / "human_review_template.csv", template_payload["samples"])
  _write_strict_json(ws_dir / "workspace_config.json", cfg.to_workspace_json())
  write_review_html(
      ws_dir / "review_app.html",
      cfg.workspace_id,
      ui_items,
      template_payload["review_meta"],
      workspace_info={
          "link_mode": cfg.link_mode,
          "organization": cfg.organization,
          "goals": cfg.goals,
      },
  )
  _write_serve_shim(ws_dir / "serve_review.py")
  _write_guide_md(ws_dir / "QGIS_ANNOTATION_GUIDE.md", cfg)
  return ws_dir


def build_central_review_workspace(cfg: ReviewConfig) -> Path:
  """Builds a unified centralized review workspace across all `cfg.runs`."""
  if not cfg.runs:
    raise ValueError("ReviewConfig.runs must contain at least one acquisition run directory.")

  aoi_bounds_map: dict[str, tuple[float, float, float, float]] = {}
  if cfg.sampling_plan_gpkg is not None and cfg.sampling_plan_gpkg.is_file():
    plan_gdf = gpd.read_file(cfg.sampling_plan_gpkg)
    aoi_bounds_map = {
        str(r.aoi_id): tuple(r.geometry.bounds)
        for r in plan_gdf[["aoi_id", "geometry"]].itertuples(index=False)
    }

  sample_records: list[tuple[Path, dict[str, Any]]] = []
  pair_rows: list[dict[str, Any]] = []
  prior_review_paths: list[Path] = []
  seen_samples: set[str] = set()

  for run_dir in cfg.runs:
    rdir = run_dir.expanduser().resolve()
    samples_pq = rdir / "metadata" / "samples.parquet"
    if not samples_pq.is_file():
      raise FileNotFoundError(f"Run metadata not found: {samples_pq}")
    df = pd.read_parquet(samples_pq)
    for rec in df.to_dict("records"):
      sid = str(rec["sample_id"])
      if sid in seen_samples:
        continue
      seen_samples.add(sid)
      sample_records.append((rdir, rec))
    pairs_pq = rdir / "metadata" / "pairs.parquet"
    if pairs_pq.is_file():
      pair_rows.extend(pd.read_parquet(pairs_pq).to_dict("records"))
    legacy_hr = rdir / "review_workspace" / "human_review.json"
    if legacy_hr.is_file():
      prior_review_paths.append(legacy_hr)

  # Fallback AOI bounds from processed GeoTIFFs if sampling_plan_gpkg was not provided.
  if not aoi_bounds_map:
    for rdir, rec in sample_records:
      aoi_id = str(rec["aoi_id"])
      if aoi_id in aoi_bounds_map:
        continue
      img_p = _resolve_processed_image(
          rdir, str(rec["sensor_id"]), str(rec["sample_id"]), str(rec["attempt_id"])
      )
      if img_p.is_file():
        with rasterio.open(img_p) as src:
          aoi_bounds_map[aoi_id] = tuple(src.bounds)

  return _build_workspace_from_records(
      cfg=cfg,
      sample_records=sample_records,
      pair_rows=pair_rows,
      aoi_bounds_map=aoi_bounds_map,
      prior_review_paths=prior_review_paths,
  )


def build_review_workspace(
    *,
    run_dir: Path,
    sample_rows: list[dict[str, Any]],
    pair_rows: list[dict[str, Any]],
    aoi_bounds_map: dict[str, tuple[float, float, float, float]],
    epsg: int = 10857,
) -> Path:
  """Backward-compatible single-run builder creating `<run_dir>/review_workspace/`."""
  rdir = run_dir.expanduser().resolve()
  aux_dir, aux_layers = _find_default_aux_dir(rdir)
  cfg = ReviewConfig(
      workspace_dir=rdir / "review_workspace",
      workspace_id=rdir.name,
      runs=[rdir],
      aux_dir=aux_dir,
      auxiliary_layers=aux_layers,
      epsg=epsg,
      link_mode="hardlink",
      organization="sensor_class_aoi",
  )
  return _build_workspace_from_records(
      cfg=cfg,
      sample_records=[(rdir, row) for row in sample_rows],
      pair_rows=pair_rows,
      aoi_bounds_map=aoi_bounds_map,
      prior_review_paths=[],
  )
