"""Interactive human-review workspace and QGIS manual cloud/mining mask integration.

Organizes every AOI into a self-contained folder for effortless QGIS loading:

  <run_dir>/review_workspace/
  ├── review_app.html               # Offline UI (Aceito/Rejeitado exclusivo + Sem nuvens)
  ├── serve_review.py               # Optional local server for 1-click save to disk
  ├── human_review.json             # Saved review decisions
  ├── qgis_layers_catalog.csv       # Flat catalog of every AOI folder & files
  ├── INSTRUCOES_ANOTACAO_QGIS.md
  ├── previews/                     # RGB, NIR-R-G, N/V overlay, GS before/after PNGs
  └── qgis_aois/
      ├── cbers/
      │   ├── positive/<sample_id>/
      │   │   ├── <attempt_id>.tif  # Hardlink to processed GeoTIFF (no disk duplication)
      │   │   ├── cloud_mask.gpkg   # Editable cloud polygons (delete if cloud-free)
      │   │   ├── mining_mask.gpkg  # Editable mining polygons
      │   │   └── mining_mask.tif   # Binary UInt8 mining raster (optional raster edit)
      │   └── negative/<sample_id>/
      │       ├── <attempt_id>.tif
      │       ├── cloud_mask.gpkg   # Editable cloud polygons (delete if cloud-free)
      │       └── mining_mask.tif   # Pre-filled all-zeros binary mining mask
      └── sentinel/
          ├── positive/<sample_id>/ ...
          └── negative/<sample_id>/ ...
"""

from __future__ import annotations

import csv
import json
import logging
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
from shapely.geometry import box

from acquisition.config import sha256_file, write_strict_json
from acquisition.export import (
    FLAG_CLOUD,
    FLAG_SHADOW,
    _write_geotiff_atomic,
    audit_pair_geometry,
    clean_and_clip_mask_geometries,
    load_manual_cloud_shadow_mask,
    load_manual_mining_mask,
    write_clean_vector_mask,
)
from acquisition.geometry import TargetGridSpec

logger = logging.getLogger(__name__)

REJECTION_REASONS = (
    "",
    "EXCESS_CLOUD",
    "EXCESS_SHADOW",
    "HAZE_SMOKE",
    "EXCESS_NODATA",
    "SENSOR_ARTIFACT",
    "MISREGISTRATION",
    "TARGET_NOT_VISIBLE",
    "CLASS_CANDIDATE_MISMATCH",
    "GS_ARTIFACT",
    "OTHER",
)

REVIEW_TAGS = (
    "nuvem_parcial",
    "fumaca_neblina",
    "garimpo_visivel",
    "artefato_fusao",
    "desalinhamento_par",
    "agua_turva_falso_positivo",
    "solo_exposto",
)


def _stretch_preview(chw: np.ndarray, indices: tuple[int, int, int], size: int = 384) -> Image.Image:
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


def _resolve_processed_image(run_dir: Path, sensor: str, sample_id: str, attempt_id: str) -> Path:
  img_dir = run_dir / "processed" / sensor / sample_id / attempt_id
  named = img_dir / f"{attempt_id}.tif"
  if named.is_file():
    return named
  return img_dir / "image.tif"


def _aoi_folder(ws_dir: Path, sensor_id: str, class_candidate: str, sample_id: str) -> Path:
  cls_dir = "negative" if str(class_candidate).strip().lower() == "negative" else "positive"
  return ws_dir / "qgis_aois" / str(sensor_id).strip().lower() / cls_dir / sample_id


def _link_or_copy(src: Path, dst: Path) -> None:
  if not src.is_file() or dst.is_file():
    return
  dst.parent.mkdir(parents=True, exist_ok=True)
  try:
    os.link(src, dst)
  except OSError:
    shutil.copy2(src, dst)


def _ensure_cloud_gpkg(
    gpkg_path: Path,
    *,
    aoi_id: str,
    sample_id: str,
    bounds: tuple[float, float, float, float],
    epsg: int,
) -> None:
  """Creates an empty single-layer Polygon GeoPackage for clouds (never overwrites)."""
  del aoi_id, sample_id, bounds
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


def _ensure_mining_gpkg(
    gpkg_path: Path,
    *,
    aoi_id: str,
    sample_id: str,
    bounds: tuple[float, float, float, float],
    epsg: int,
) -> None:
  """Creates an empty single-layer Polygon GeoPackage for mining (never overwrites)."""
  del aoi_id, sample_id, bounds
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


def _ensure_zero_mining_tif(
    mask_path: Path,
    *,
    reference_image_path: Path,
    aoi_id: str,
    sensor_id: str,
) -> str | None:
  """Creates a binary UInt8 all-zeros mining GeoTIFF aligned to `reference_image_path`."""
  if mask_path.is_file():
    return sha256_file(mask_path)
  if not reference_image_path.is_file():
    return None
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


def build_review_workspace(
    *,
    run_dir: Path,
    sample_rows: list[dict[str, Any]],
    pair_rows: list[dict[str, Any]],
    aoi_bounds_map: dict[str, tuple[float, float, float, float]],
    epsg: int = 10857,
) -> Path:
  """Creates `<run_dir>/review_workspace/` grouped by `<sensor>/<positive|negative>/<sample_id>/`."""
  ws_dir = run_dir / "review_workspace"
  previews_dir = ws_dir / "previews"
  ws_dir.mkdir(parents=True, exist_ok=True)
  previews_dir.mkdir(parents=True, exist_ok=True)

  pair_by_sample: dict[str, dict[str, Any]] = {}
  for pr in pair_rows:
    pair_by_sample[str(pr["cbers_sample_id"])] = pr
    pair_by_sample[str(pr["sentinel_sample_id"])] = pr

  # Preserve prior human review entries if rebuilding workspace.
  existing_review_path = ws_dir / "human_review.json"
  prior_reviews: dict[str, dict[str, Any]] = {}
  prior_meta: dict[str, Any] = {}
  if existing_review_path.is_file():
    try:
      loaded = json.loads(existing_review_path.read_text(encoding="utf-8"))
      prior_meta = loaded.get("review_meta") or {}
      for entry in loaded.get("samples") or []:
        prior_reviews[str(entry["sample_id"])] = entry
    except Exception:  # pylint: disable=broad-except
      pass

  catalog_rows: list[dict[str, Any]] = []
  ui_items: list[dict[str, Any]] = []

  effective_rows = [r for r in sample_rows if r.get("is_effective_attempt", True)]
  for row in effective_rows:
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

    # Self-contained per-AOI folder: qgis_aois/<sensor>/<positive|negative>/<sample_id>/
    aoi_dir = _aoi_folder(ws_dir, sensor_id, class_cand, sample_id)
    aoi_dir.mkdir(parents=True, exist_ok=True)

    aoi_tif = aoi_dir / f"{attempt_id}.tif"
    if img_src.is_file():
      _link_or_copy(img_src, aoi_tif)

    cloud_gpkg = aoi_dir / "cloud_mask.gpkg"
    cloud_tif = aoi_dir / "cloud_mask.tif"
    mining_gpkg = aoi_dir / "mining_mask.gpkg"
    mining_tif = aoi_dir / "mining_mask.tif"

    prev = prior_reviews.get(sample_id, {})
    user_marked_no_clouds = bool(prev.get("no_clouds", False))

    if aoi_id in aoi_bounds_map:
      # Respect deletion if user already flagged no_clouds.
      if not user_marked_no_clouds:
        _ensure_cloud_gpkg(
            cloud_gpkg,
            aoi_id=aoi_id,
            sample_id=sample_id,
            bounds=aoi_bounds_map[aoi_id],
            epsg=epsg,
        )
      if not is_negative:
        _ensure_mining_gpkg(
            mining_gpkg,
            aoi_id=aoi_id,
            sample_id=sample_id,
            bounds=aoi_bounds_map[aoi_id],
            epsg=epsg,
        )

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

    # Render PNG previews for fast browser triage.
    rgb_rel = None
    fcc_rel = None
    ovl_rel = None
    if img_src.is_file() and n_path.is_file() and v_path.is_file():
      rgb_out = previews_dir / f"{sample_id}_rgb.png"
      fcc_out = previews_dir / f"{sample_id}_fcc.png"
      ovl_out = previews_dir / f"{sample_id}_overlay.png"
      with rasterio.open(img_src) as si, rasterio.open(n_path) as sn, rasterio.open(v_path) as sv:
        arr = si.read()
        n_hw = sn.read(1)
        v_hw = sv.read(1)
      rgb_img = _stretch_preview(arr, (0, 1, 2), size=384)
      fcc_img = _stretch_preview(arr, (3, 0, 1), size=384)
      ovl_img = _overlay_masks(rgb_img, n_hw, v_hw)
      rgb_img.save(rgb_out, format="PNG")
      fcc_img.save(fcc_out, format="PNG")
      ovl_img.save(ovl_out, format="PNG")
      rgb_rel = rgb_out.relative_to(ws_dir).as_posix()
      fcc_rel = fcc_out.relative_to(ws_dir).as_posix()
      ovl_rel = ovl_out.relative_to(ws_dir).as_posix()

    gs_cmp_src = run_dir / "report" / "gs_comparisons" / f"{sample_id}_gs_before_after.png"
    gs_rel = None
    if gs_cmp_src.is_file():
      gs_dst = previews_dir / f"{sample_id}_gs_before_after.png"
      gs_dst.write_bytes(gs_cmp_src.read_bytes())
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

    # Normalize exclusive decision: "pending" | "accepted" | "rejected".
    default_decision = "rejected" if row.get("attempt_status") == "rejected" else "pending"
    prev_dec = prev.get("decision")
    if prev_dec not in ("pending", "accepted", "rejected"):
      if prev.get("rejected") or prev.get("review_status") == "rejected":
        prev_dec = "rejected"
      elif prev.get("review_status") in ("approved", "accepted"):
        prev_dec = "accepted"
      else:
        prev_dec = default_decision

    ui_items.append({
        "sample_id": sample_id,
        "attempt_id": attempt_id,
        "aoi_id": aoi_id,
        "sensor_id": sensor_id,
        "split": str(row.get("split") or ""),
        "group_id": str(row.get("group_id") or ""),
        "source_type": str(row.get("source_type") or ""),
        "class_candidate": class_cand,
        "pair_id": row.get("pair_id") or "",
        "stac_item_id": str(row.get("stac_item_id") or ""),
        "acquisition_datetime": str(row.get("acquisition_datetime") or ""),
        "attempt_status": str(row.get("attempt_status") or ""),
        "reason_code": row.get("reason_code") or "",
        "available_scene_count": row.get("available_scene_count"),
        "nodata_fraction": row.get("nodata_fraction"),
        "nodata_max_distance_m": row.get("nodata_max_distance_m"),
        "numeric_valid_fraction": row.get("numeric_valid_fraction"),
        "valid_fraction": row.get("valid_fraction"),
        "cloud_shadow_fraction": row.get("cloud_shadow_fraction"),
        "atmospheric_review_status": str(row.get("atmospheric_review_status") or "pending"),
        "mining_mask_source": str(row.get("mining_mask_source") or ("negative_zero_auto" if is_negative else "pending")),
        "sam_mean_deg": row.get("sam_mean_deg"),
        "ergas": row.get("ergas"),
        "cbers_native_dn_min": row.get("cbers_native_dn_min"),
        "cbers_native_dn_max": row.get("cbers_native_dn_max"),
        "preview_visibility_score": row.get("preview_visibility_score"),
        "scene_substituted": bool(row.get("scene_substituted", False)),
        "pair_metrics": {
            "delta_days": pair_info.get("delta_days"),
            "shift_dx_m": pair_info.get("shift_dx_m"),
            "shift_dy_m": pair_info.get("shift_dy_m"),
            "coregistration_rmse_m": pair_info.get("coregistration_rmse_m"),
            "common_valid_fraction": pair_info.get("common_valid_fraction"),
            "shift_adjusted_common_valid_fraction": pair_info.get("shift_adjusted_common_valid_fraction"),
        } if pair_info else None,
        "paths": {
            "aoi_folder": aoi_dir.relative_to(run_dir).as_posix(),
            "processed_tif": aoi_tif.relative_to(run_dir).as_posix() if aoi_tif.is_file() else "",
            "cloud_mask_gpkg": cloud_gpkg.relative_to(run_dir).as_posix() if cloud_gpkg.is_file() else "",
            "mining_mask_gpkg": mining_gpkg.relative_to(run_dir).as_posix() if (not is_negative and mining_gpkg.is_file()) else "",
            "mining_mask_tif": mining_tif.relative_to(run_dir).as_posix() if mining_tif.is_file() else "",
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
            "decision": prev_dec,  # "pending" | "accepted" | "rejected"
            "rejected": prev_dec == "rejected",
            "review_status": "approved" if prev_dec == "accepted" else prev_dec,
            "no_clouds": bool(prev.get("no_clouds", cloud_deleted)),
            "has_manual_qgis_mask": bool(prev.get("has_manual_qgis_mask", has_cloud_polygons or cloud_tif.is_file())),
            "rejection_reason": prev.get("rejection_reason", row.get("reason_code") or ""),
            "tags": list(prev.get("tags") or []),
            "target_visibility": prev.get("target_visibility", str(row.get("target_visibility") or "uncertain")),
            "candidate_class_review": prev.get("candidate_class_review", str(row.get("candidate_class_review") or "pending")),
            "visible_change": prev.get("visible_change", pair_info.get("visible_change", "uncertain") if pair_info else ""),
            "pair_status": prev.get("pair_status", pair_info.get("pair_status", "pending") if pair_info else ""),
            "review_note": prev.get("review_note", str(row.get("review_note") or "")),
        },
    })

    catalog_rows.append({
        "sample_id": sample_id,
        "aoi_id": aoi_id,
        "sensor_id": sensor_id,
        "class_candidate": class_cand,
        "split": row.get("split"),
        "pair_id": row.get("pair_id") or "",
        "aoi_folder": aoi_dir.relative_to(run_dir).as_posix(),
        "processed_tif": aoi_tif.relative_to(run_dir).as_posix() if aoi_tif.is_file() else "",
        "cloud_mask_gpkg": cloud_gpkg.relative_to(run_dir).as_posix() if cloud_gpkg.is_file() else "(deleted/no_clouds)",
        "mining_mask_gpkg": mining_gpkg.relative_to(run_dir).as_posix() if not is_negative else "",
        "mining_mask_tif": mining_tif.relative_to(run_dir).as_posix() if mining_tif.is_file() else "",
        "mining_mask_status": "negative_zero_auto" if is_negative else "positive_to_annotate",
    })

  # Write flat QGIS catalog CSV directly in review_workspace/.
  cat_csv = ws_dir / "qgis_layers_catalog.csv"
  with cat_csv.open("w", newline="", encoding="utf-8") as handle:
    cols = list(catalog_rows[0].keys()) if catalog_rows else ["sample_id"]
    w = csv.DictWriter(handle, fieldnames=cols)
    w.writeheader()
    w.writerows(catalog_rows)

  template_payload = {
      "run_id": run_dir.name,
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
              **it["review"],
          }
          for it in ui_items
      ],
  }
  write_strict_json(ws_dir / "human_review_template.json", template_payload)
  if not existing_review_path.is_file():
    write_strict_json(existing_review_path, template_payload)

  _write_review_csv(ws_dir / "human_review_template.csv", template_payload["samples"])
  _write_review_html(ws_dir / "review_app.html", run_dir.name, ui_items, template_payload["review_meta"])
  _write_serve_script(ws_dir / "serve_review.py")
  _write_instructions_md(ws_dir / "INSTRUCOES_ANOTACAO_QGIS.md", run_dir)
  return ws_dir


def _write_review_csv(path: Path, sample_reviews: list[dict[str, Any]]) -> None:
  cols = (
      "sample_id", "aoi_id", "sensor_id", "split", "class_candidate", "pair_id",
      "stac_item_id", "decision", "rejected", "review_status", "no_clouds",
      "has_manual_qgis_mask", "rejection_reason", "tags", "target_visibility",
      "candidate_class_review", "visible_change", "pair_status", "review_note",
  )
  with path.open("w", newline="", encoding="utf-8") as handle:
    writer = csv.DictWriter(handle, fieldnames=cols)
    writer.writeheader()
    for s in sample_reviews:
      out = dict(s)
      if isinstance(out.get("tags"), list):
        out["tags"] = ";".join(out["tags"])
      writer.writerow({k: out.get(k, "") for k in cols})


def _write_serve_script(path: Path) -> None:
  script = '''#!/usr/bin/env python3
"""Servidor local leve para abrir o review_app.html e salvar human_review.json direto no disco."""
import csv
import http.server
import json
from pathlib import Path

WS_DIR = Path(__file__).resolve().parent
PORT = 8765


class Handler(http.server.SimpleHTTPRequestHandler):
  def __init__(self, *args, **kwargs):
    super().__init__(*args, directory=str(WS_DIR), **kwargs)

  def do_POST(self):
    if self.path != "/save-review":
      self.send_error(404)
      return
    length = int(self.headers.get("Content-Length", "0"))
    body = self.rfile.read(length).decode("utf-8")
    payload = json.loads(body)
    json_out = WS_DIR / "human_review.json"
    json_out.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\\n", encoding="utf-8")
    csv_out = WS_DIR / "human_review.csv"
    samples = payload.get("samples") or []
    cols = (
        "sample_id", "aoi_id", "sensor_id", "split", "class_candidate", "pair_id",
        "stac_item_id", "decision", "rejected", "review_status", "no_clouds",
        "has_manual_qgis_mask", "rejection_reason", "tags", "target_visibility",
        "candidate_class_review", "visible_change", "pair_status", "review_note",
    )
    with csv_out.open("w", newline="", encoding="utf-8") as handle:
      writer = csv.DictWriter(handle, fieldnames=cols)
      writer.writeheader()
      for s in samples:
        row = dict(s)
        if isinstance(row.get("tags"), list):
          row["tags"] = ";".join(row["tags"])
        writer.writerow({k: row.get(k, "") for k in cols})
    self.send_response(200)
    self.send_header("Content-Type", "application/json")
    self.end_headers()
    self.wfile.write(json.dumps({"ok": True, "saved": str(json_out)}).encode("utf-8"))


if __name__ == "__main__":
  print(f"Ambiente de revisao aberto em: http://127.0.0.1:{PORT}/review_app.html")
  print("Pressione Ctrl+C para encerrar.")
  http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
'''
  path.write_text(script, encoding="utf-8")
  path.chmod(0o755)


def _write_instructions_md(path: Path, run_dir: Path) -> None:
  run_id = run_dir.name
  text = f"""# Ambiente de Anotação no QGIS & Revisão — `{run_id}`

## 1. Estrutura de pastas por AOI (tudo junto para arrastar no QGIS!)

```text
review_workspace/qgis_aois/
├── cbers/
│   ├── positive/<sample_id>/
│   │   ├── <attempt_id>.tif    ← Imagem processada (2 m, EPSG:10857)
│   │   ├── cloud_mask.gpkg     ← Polígonos de nuvens (pode deletar se não houver nuvens!)
│   │   ├── mining_mask.gpkg    ← Polígonos de garimpo (desenhe na camada mining_polygons)
│   │   └── mining_mask.tif     ← Raster binário 0/1 (opcional, caso prefira editar raster)
│   └── negative/<sample_id>/
│       ├── <attempt_id>.tif    ← Imagem processada
│       ├── cloud_mask.gpkg     ← Polígonos de nuvens (pode deletar se não houver nuvens!)
│       └── mining_mask.tif     ← JÁ PRONTA com zeros (0) — não precisa editar!
└── sentinel/
    ├── positive/<sample_id>/ ...
    └── negative/<sample_id>/ ...
```

---

## 2. Como abrir o painel interativo (`review_app.html`)

```bash
python3 "{run_dir}/review_workspace/serve_review.py"
```
Abra `http://127.0.0.1:8765/review_app.html` no navegador.
- Em cada AOI, escolha **uma** opção exclusiva: **Pendente**, **Aceito** ou **Rejeitado**.
- Se a cena **não tiver nuvens**: delete o `cloud_mask.gpkg` (se quiser) e marque **"Sem nuvens (máscara deletada/vazia)"**.
- Clique em **Salvar no disco** (ou **Baixar `human_review.json`** se abriu o HTML sem servidor).

---

## 3. Aplicar anotações e gerar máscaras + metadados finais

A partir de `geo-tools/`:

```bash
docker compose run --rm geotools \\
  python /inventory/scripts/acquire_dataset.py apply-review \\
  --run-dir /dataset/pilot/runs/{run_id}
```

Isso irá automaticamente:
1. Ler suas decisões (`Aceito`/`Rejeitado`), flags `Sem nuvens` e polígonos de `cloud_mask.gpkg` (ou ausência/deleção do arquivo).
2. Atualizar `cloud_shadow_mask.tif`, `quality_flags.tif` e recalcular **`validity_mask.tif`**, mudando `atmospheric_review_status` para `reviewed` e preenchendo `cloud_fraction`, `cloud_shadow_fraction` e `valid_fraction`.
3. Rasterizar `mining_mask.gpkg` dos positivos (ou validar `mining_mask.tif`) para `annotations/masks/<sensor>/<sample_id>_mining_mask.tif`, mantendo as máscaras zeradas dos negativos.
4. Registrar todos os caminhos e SHA-256 nos metadados (`samples.parquet`, `pilot_samples.csv`, `pilot_pairs.csv`, `pilot_report.json` e `pilot_report.md`).
"""
  path.write_text(text, encoding="utf-8")


def _write_review_html(
    path: Path,
    run_id: str,
    ui_items: list[dict[str, Any]],
    review_meta: dict[str, Any],
) -> None:
  data_json = json.dumps(
      {
          "run_id": run_id,
          "review_meta": review_meta,
          "reasons": list(REJECTION_REASONS),
          "tags": list(REVIEW_TAGS),
          "items": ui_items,
      },
      ensure_ascii=False,
  )
  html = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Revisão Piloto — {run_id}</title>
<style>
  :root {{
    --bg: #f4f6f9; --card: #ffffff; --ink: #1b2430; --muted: #5c6b7a;
    --border: #dce3ec; --accent: #1f6feb; --ok: #1a7f37; --danger: #cf222e; --warn: #9a6700;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; background: var(--bg); color: var(--ink); }}
  header {{ position: sticky; top: 0; z-index: 20; background: #0d1117; color: #fff; padding: 12px 20px; border-bottom: 1px solid #30363d; }}
  .header-row {{ display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; }}
  .title {{ font-size: 16px; font-weight: 700; }}
  .stats {{ display: flex; flex-wrap: wrap; gap: 8px; font-size: 12px; }}
  .pill {{ padding: 3px 9px; border-radius: 999px; background: #21262d; color: #e6edf3; }}
  .pill.ok {{ background: #1a7f37; }}
  .pill.bad {{ background: #cf222e; }}
  .pill.sky {{ background: #0969da; }}
  .toolbar {{ background: #fff; padding: 10px 20px; border-bottom: 1px solid var(--border); display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }}
  .toolbar input, .toolbar select {{ padding: 6px 8px; border: 1px solid var(--border); border-radius: 6px; font-size: 13px; }}
  button {{ cursor: pointer; padding: 6px 12px; border-radius: 6px; border: 1px solid var(--border); background: #fff; font-size: 13px; font-weight: 600; }}
  button.primary {{ background: var(--accent); color: #fff; border-color: var(--accent); }}
  button.success {{ background: var(--ok); color: #fff; border-color: var(--ok); }}
  main {{ max-width: 1500px; margin: 16px auto; padding: 0 16px 40px; display: flex; flex-direction: column; gap: 16px; }}
  .card {{ background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 16px; box-shadow: 0 1px 2px rgba(0,0,0,.04); }}
  .card.rejected {{ border-left: 6px solid var(--danger); background: #fffafa; }}
  .card.accepted {{ border-left: 6px solid var(--ok); background: #f6fff8; }}
  .card-head {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; gap: 8px; margin-bottom: 10px; border-bottom: 1px solid var(--border); padding-bottom: 8px; }}
  .sid {{ font-size: 15px; font-weight: 700; font-family: ui-monospace, monospace; }}
  .badges {{ display: flex; flex-wrap: wrap; gap: 6px; font-size: 12px; }}
  .badge {{ padding: 2px 8px; border-radius: 5px; background: #eef2f7; color: #243447; }}
  .badge.cbers {{ background: #e6f0ff; color: #0b4db5; }}
  .badge.sentinel {{ background: #e6f7ed; color: #116329; }}
  .badge.pos {{ background: #fff3cd; color: #7a5200; }}
  .badge.neg {{ background: #f1f3f5; color: #495057; }}
  .badge.pair {{ background: #f3e8ff; color: #6b21a8; }}
  .grid-body {{ display: grid; grid-template-columns: 1.45fr 1fr; gap: 16px; }}
  @media (max-width: 1080px) {{ .grid-body {{ grid-template-columns: 1fr; }} }}
  .previews {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 8px; }}
  .prev-box {{ border: 1px solid var(--border); border-radius: 6px; overflow: hidden; background: #111; text-align: center; }}
  .prev-box img {{ width: 100%; height: 200px; object-fit: contain; display: block; cursor: zoom-in; }}
  .prev-cap {{ background: #f8fafc; color: #334155; font-size: 11px; padding: 4px; border-top: 1px solid var(--border); }}
  .controls {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; align-content: start; }}
  .field {{ display: flex; flex-direction: column; gap: 4px; font-size: 12px; }}
  .field.full {{ grid-column: 1 / -1; }}
  .field label {{ font-weight: 600; color: var(--muted); }}
  .field select, .field textarea, .field input[type="text"] {{ padding: 6px 8px; border: 1px solid var(--border); border-radius: 6px; font-size: 13px; width: 100%; }}
  .radio-group {{ display: flex; gap: 8px; flex-wrap: wrap; }}
  .radio-pill {{ display: inline-flex; align-items: center; gap: 6px; padding: 7px 14px; border-radius: 8px; border: 2px solid var(--border); background: #f8fafc; font-size: 13px; font-weight: 700; cursor: pointer; user-select: none; }}
  .radio-pill.sel-accepted {{ background: #dafbe1; border-color: var(--ok); color: #116329; }}
  .radio-pill.sel-rejected {{ background: #ffebe9; border-color: var(--danger); color: #82071e; }}
  .radio-pill.sel-pending {{ background: #eef2f7; border-color: #64748b; color: #334155; }}
  .check-row {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }}
  .check-item {{ display: inline-flex; align-items: center; gap: 5px; font-size: 12px; background: #f8fafc; padding: 5px 9px; border: 1px solid var(--border); border-radius: 6px; cursor: pointer; }}
  .check-item.clear-toggle {{ background: #ddf4ff; border-color: #54aeff; color: #0550ae; font-weight: 600; }}
  .meta-line {{ font-size: 12px; color: var(--muted); margin-top: 6px; line-height: 1.5; }}
  .path-row {{ display: flex; gap: 6px; align-items: center; margin-top: 4px; }}
  .path-code {{ font-family: ui-monospace, monospace; font-size: 11px; background: #f1f5f9; padding: 3px 6px; border-radius: 4px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 1; }}
  .modal {{ display: none; position: fixed; inset: 0; background: rgba(0,0,0,.86); z-index: 100; align-items: center; justify-content: center; padding: 20px; }}
  .modal.open {{ display: flex; }}
  .modal img {{ max-width: 95vw; max-height: 92vh; border-radius: 6px; }}
  #toast {{ position: fixed; bottom: 20px; right: 20px; background: #0d1117; color: #fff; padding: 10px 16px; border-radius: 8px; font-size: 13px; display: none; z-index: 200; }}
</style>
</head>
<body>
<header>
  <div class="header-row">
    <div class="title">Revisão Visual & Anotação do Piloto — <code>{run_id}</code></div>
    <div class="stats" id="statsBar"></div>
  </div>
</header>

<div class="toolbar">
  <input type="text" id="fSearch" placeholder="Buscar AOI, sample_id ou STAC..." />
  <select id="fSensor"><option value="">Sensor: Todos</option><option value="cbers">CBERS-4A</option><option value="sentinel">Sentinel-2</option></select>
  <select id="fSplit"><option value="">Split: Todos</option><option value="train">train</option><option value="test">test</option></select>
  <select id="fClass"><option value="">Classe: Todas</option><option value="positive">positive</option><option value="negative">negative</option></select>
  <select id="fDecision">
    <option value="">Decisão: Todas</option>
    <option value="pending">Pendente</option>
    <option value="accepted">Aceito</option>
    <option value="rejected">Rejeitado</option>
  </select>
  <label class="check-item"><input type="checkbox" id="fPairsOnly" /> Somente pares</label>
  <input type="text" id="reviewerInput" placeholder="Seu nome (reviewer_id)" />
  <select id="decisionSelect">
    <option value="PENDING">Decisão piloto: PENDING</option>
    <option value="APPROVED">APPROVED</option>
    <option value="CHANGES_REQUIRED">CHANGES_REQUIRED</option>
    <option value="REPEAT_PILOT">REPEAT_PILOT</option>
  </select>
  <button class="success" id="btnSaveServer">Salvar no disco</button>
  <button class="primary" id="btnExportJson">Baixar human_review.json</button>
  <button id="btnExportCsv">Baixar CSV</button>
  <button id="btnImportJson">Importar JSON</button>
  <input type="file" id="importFile" accept=".json" style="display:none" />
</div>

<main id="cards"></main>
<div class="modal" id="imgModal"><img id="modalImg" src="" alt="Preview ampliado" /></div>
<div id="toast"></div>

<script>
const BOOTSTRAP = {data_json};
const STORAGE_KEY = "pilot_review_v2_" + BOOTSTRAP.run_id;

function loadState() {{
  const base = {{
    run_id: BOOTSTRAP.run_id,
    review_meta: Object.assign({{ reviewer_id: "", decision: "PENDING", notes: "" }}, BOOTSTRAP.review_meta || {{}}),
    by_sample: {{}}
  }};
  for (const it of BOOTSTRAP.items) {{
    base.by_sample[it.sample_id] = Object.assign({{}}, it.review);
  }}
  try {{
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || "null");
    if (saved && saved.by_sample) {{
      Object.assign(base.review_meta, saved.review_meta || {{}});
      for (const [k, v] of Object.entries(saved.by_sample)) {{
        if (base.by_sample[k]) Object.assign(base.by_sample[k], v);
      }}
    }}
  }} catch (e) {{}}
  return base;
}}

let STATE = loadState();

function persistLocal() {{
  try {{ localStorage.setItem(STORAGE_KEY, JSON.stringify(STATE)); }} catch (e) {{}}
  renderStats();
}}

function toast(msg) {{
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.style.display = "block";
  setTimeout(() => t.style.display = "none", 2600);
}}

function copyText(txt) {{
  navigator.clipboard.writeText(txt).then(() => toast("Copiado: " + txt));
}}

function buildExportPayload() {{
  return {{
    run_id: BOOTSTRAP.run_id,
    updated_at_utc: new Date().toISOString(),
    review_meta: STATE.review_meta,
    samples: BOOTSTRAP.items.map(it => {{
      const rev = STATE.by_sample[it.sample_id];
      const dec = rev.decision || "pending";
      return Object.assign({{
        sample_id: it.sample_id,
        aoi_id: it.aoi_id,
        sensor_id: it.sensor_id,
        split: it.split,
        class_candidate: it.class_candidate,
        pair_id: it.pair_id,
        stac_item_id: it.stac_item_id
      }}, rev, {{
        decision: dec,
        rejected: dec === "rejected",
        review_status: dec === "accepted" ? "approved" : dec
      }});
    }})
  }};
}}

function renderStats() {{
  const vals = Object.values(STATE.by_sample);
  const tot = vals.length;
  const acc = vals.filter(v => v.decision === "accepted").length;
  const rej = vals.filter(v => v.decision === "rejected").length;
  const pen = vals.filter(v => !v.decision || v.decision === "pending").length;
  const nocl = vals.filter(v => v.no_clouds).length;
  const msk = vals.filter(v => v.has_manual_qgis_mask && !v.no_clouds).length;
  document.getElementById("statsBar").innerHTML = `
    <span class="pill">Total: ${{tot}}</span>
    <span class="pill ok">Aceitas: ${{acc}}</span>
    <span class="pill bad">Rejeitadas: ${{rej}}</span>
    <span class="pill">Pendentes: ${{pen}}</span>
    <span class="pill sky">Sem nuvens: ${{nocl}}</span>
    <span class="pill">Com máscara nuvem: ${{msk}}</span>
  `;
}}

function fmtPct(v) {{ return (v === null || v === undefined) ? "n/a" : (v * 100).toFixed(3) + "%"; }}
function fmtNum(v, d=2) {{ return (v === null || v === undefined) ? "n/a" : Number(v).toFixed(d); }}

function renderCards() {{
  const q = document.getElementById("fSearch").value.trim().toLowerCase();
  const fSensor = document.getElementById("fSensor").value;
  const fSplit = document.getElementById("fSplit").value;
  const fClass = document.getElementById("fClass").value;
  const fDec = document.getElementById("fDecision").value;
  const fPairs = document.getElementById("fPairsOnly").checked;

  const container = document.getElementById("cards");
  container.innerHTML = "";

  for (const it of BOOTSTRAP.items) {{
    const rev = STATE.by_sample[it.sample_id];
    const dec = rev.decision || "pending";
    if (fSensor && it.sensor_id !== fSensor) continue;
    if (fSplit && it.split !== fSplit) continue;
    if (fClass && it.class_candidate !== fClass) continue;
    if (fDec && dec !== fDec) continue;
    if (fPairs && !it.pair_id) continue;
    if (q && !(it.sample_id.toLowerCase().includes(q) || it.aoi_id.toLowerCase().includes(q) || it.stac_item_id.toLowerCase().includes(q))) continue;

    const card = document.createElement("section");
    card.className = "card " + dec;

    const prevBoxes = [];
    if (it.previews.rgb) prevBoxes.push(`<div class="prev-box"><img src="${{it.previews.rgb}}" onclick="openModal(this.src)" /><div class="prev-cap">RGB (2-98%)</div></div>`);
    if (it.previews.fcc) prevBoxes.push(`<div class="prev-box"><img src="${{it.previews.fcc}}" onclick="openModal(this.src)" /><div class="prev-cap">Falsa Cor (NIR-R-G)</div></div>`);
    if (it.previews.overlay) prevBoxes.push(`<div class="prev-box"><img src="${{it.previews.overlay}}" onclick="openModal(this.src)" /><div class="prev-cap">Overlay (Verm=NoData, Amar=V=0)</div></div>`);
    if (it.previews.gs_before_after) prevBoxes.push(`<div class="prev-box"><img src="${{it.previews.gs_before_after}}" onclick="openModal(this.src)" /><div class="prev-cap">Gram-Schmidt Antes vs Depois</div></div>`);
    if (!prevBoxes.length) prevBoxes.push(`<div class="prev-box"><div style="color:#ff8182;padding:40px 12px;">Sem raster exportado (${{it.reason_code || it.attempt_status}})</div></div>`);

    const reasonOpts = BOOTSTRAP.reasons.map(r => `<option value="${{r}}" ${{rev.rejection_reason === r ? "selected" : ""}}>${{r || "— Nenhum —"}}</option>`).join("");
    const tagBoxes = BOOTSTRAP.tags.map(t => {{
      const chk = (rev.tags || []).includes(t) ? "checked" : "";
      return `<label class="check-item"><input type="checkbox" data-sid="${{it.sample_id}}" data-tag="${{t}}" ${{chk}} /> ${{t}}</label>`;
    }}).join("");

    const pairHtml = it.pair_id ? `
      <div class="field">
        <label>Mudança visível no par (${{it.pair_id}})</label>
        <select data-sid="${{it.sample_id}}" data-field="visible_change">
          ${{["uncertain","none_observed","suspected","clear"].map(o => `<option value="${{o}}" ${{rev.visible_change===o?"selected":""}}>${{o}}</option>`).join("")}}
        </select>
      </div>
      <div class="field">
        <label>Status do par</label>
        <select data-sid="${{it.sample_id}}" data-field="pair_status">
          ${{["pending","approved","rejected"].map(o => `<option value="${{o}}" ${{rev.pair_status===o?"selected":""}}>${{o}}</option>`).join("")}}
        </select>
      </div>
    ` : "";

    const pairMeta = it.pair_metrics ? ` | <b>Par:</b> Δt=${{fmtNum(it.pair_metrics.delta_days,2)}}d, dx=${{fmtNum(it.pair_metrics.shift_dx_m,1)}}m, dy=${{fmtNum(it.pair_metrics.shift_dy_m,1)}}m, RMSE=${{fmtNum(it.pair_metrics.coregistration_rmse_m,1)}}m` : "";
    const cbersMeta = it.sensor_id === "cbers" ? ` | <b>DN nativo:</b> [${{it.cbers_native_dn_min ?? "n/a"}}, ${{it.cbers_native_dn_max ?? "n/a"}}] | <b>SAM:</b> ${{fmtNum(it.sam_mean_deg,2)}}° | <b>ERGAS:</b> ${{fmtNum(it.ergas,2)}}` : "";

    const radioName = "dec_" + it.sample_id;
    card.innerHTML = `
      <div class="card-head">
        <div class="sid">${{it.sample_id}} <span style="font-weight:400;color:#64748b">(${{it.stac_item_id}})</span></div>
        <div class="badges">
          <span class="badge ${{it.sensor_id}}">${{it.sensor_id.toUpperCase()}}</span>
          <span class="badge">${{it.split}}</span>
          <span class="badge ${{it.class_candidate === "positive" ? "pos" : "neg"}}">${{it.class_candidate}} (${{it.source_type}})</span>
          ${{it.pair_id ? `<span class="badge pair">${{it.pair_id}}</span>` : ""}}
          ${{it.scene_substituted ? `<span class="badge" style="background:#dbeafe;color:#1e40af">CENA SUBSTITUÍDA</span>` : ""}}
          <span class="badge">Data: ${{it.acquisition_datetime.slice(0,10)}}</span>
        </div>
      </div>
      <div class="grid-body">
        <div>
          <div class="previews">${{prevBoxes.join("")}}</div>
          <div class="meta-line">
            <b>NoData:</b> ${{fmtPct(it.nodata_fraction)}} |
            <b>Validez numérica (~N):</b> ${{fmtPct(it.numeric_valid_fraction)}} |
            <b>Nuvens:</b> ${{it.cloud_shadow_fraction === null || it.cloud_shadow_fraction === undefined ? "<i>pendente</i>" : fmtPct(it.cloud_shadow_fraction)}} |
            <b>Validez final (V):</b> ${{it.valid_fraction === null || it.valid_fraction === undefined ? "<i>pendente</i>" : fmtPct(it.valid_fraction)}}
            <span class="badge">${{it.atmospheric_review_status}}</span>${{cbersMeta}}${{pairMeta}}
          </div>
          <div class="path-row">
            <span style="font-size:11px;font-weight:700;width:115px;">Pasta AOI (QGIS):</span>
            <span class="path-code">${{it.paths.aoi_folder}}</span>
            <button onclick="copyText('${{it.paths.aoi_folder.replace(/\\\\/g,"\\\\\\\\")}}')">Copiar pasta</button>
          </div>
          <div class="path-row">
            <span style="font-size:11px;font-weight:600;width:115px;">Arquivos na pasta:</span>
            <span class="path-code">${{it.class_candidate === "negative"
              ? it.attempt_id + ".tif | cloud_mask.gpkg | mining_mask.tif (ZERADA)"
              : it.attempt_id + ".tif | cloud_mask.gpkg | mining_mask.gpkg | mining_mask.tif"}}</span>
          </div>
        </div>
        <div class="controls">
          <div class="field full">
            <label>Decisão da AOI (escolha apenas uma)</label>
            <div class="radio-group">
              <label class="radio-pill ${{dec === "accepted" ? "sel-accepted" : ""}}">
                <input type="radio" name="${{radioName}}" data-sid="${{it.sample_id}}" data-field="decision" value="accepted" ${{dec === "accepted" ? "checked" : ""}} />
                ✓ Aceito
              </label>
              <label class="radio-pill ${{dec === "rejected" ? "sel-rejected" : ""}}">
                <input type="radio" name="${{radioName}}" data-sid="${{it.sample_id}}" data-field="decision" value="rejected" ${{dec === "rejected" ? "checked" : ""}} />
                ✕ Rejeitado
              </label>
              <label class="radio-pill ${{dec === "pending" ? "sel-pending" : ""}}">
                <input type="radio" name="${{radioName}}" data-sid="${{it.sample_id}}" data-field="decision" value="pending" ${{dec === "pending" ? "checked" : ""}} />
                • Pendente
              </label>
            </div>
          </div>

          <div class="field full">
            <label>Controle de Nuvens</label>
            <div class="check-row">
              <label class="check-item clear-toggle">
                <input type="checkbox" data-sid="${{it.sample_id}}" data-field="no_clouds" ${{rev.no_clouds ? "checked" : ""}} />
                ☀ Cena sem nuvens (máscara de nuvem deletada / vazia)
              </label>
              <label class="check-item">
                <input type="checkbox" data-sid="${{it.sample_id}}" data-field="has_manual_qgis_mask" ${{rev.has_manual_qgis_mask ? "checked" : ""}} />
                Máscara de nuvem desenhada no QGIS ${{it.cloud_mask_detected ? "(detectada!)" : ""}}
              </label>
            </div>
          </div>

          <div class="field">
            <label>Motivo principal (se rejeitado ou ressalva)</label>
            <select data-sid="${{it.sample_id}}" data-field="rejection_reason">${{reasonOpts}}</select>
          </div>
          <div class="field">
            <label>Visibilidade do alvo (target_visibility)</label>
            <select data-sid="${{it.sample_id}}" data-field="target_visibility">
              ${{["uncertain","clear","partial","obstructed"].map(o => `<option value="${{o}}" ${{rev.target_visibility===o?"selected":""}}>${{o}}</option>`).join("")}}
            </select>
          </div>
          <div class="field">
            <label>Revisão de classe (candidate_class_review)</label>
            <select data-sid="${{it.sample_id}}" data-field="candidate_class_review">
              ${{["pending","confirmed_positive","confirmed_negative","relabel_to_positive","relabel_to_negative","ambiguous"].map(o => `<option value="${{o}}" ${{rev.candidate_class_review===o?"selected":""}}>${{o}}</option>`).join("")}}
            </select>
          </div>
          ${{pairHtml}}
          <div class="field full">
            <label>Observações rápidas</label>
            <div class="check-row">${{tagBoxes}}</div>
          </div>
          <div class="field full">
            <label>Notas livres (review_note)</label>
            <textarea rows="2" data-sid="${{it.sample_id}}" data-field="review_note" placeholder="Anotações sobre nuvens, garimpo, registro ou substituição...">${{rev.review_note || ""}}</textarea>
          </div>
        </div>
      </div>
    `;
    container.appendChild(card);
  }}
}}

function openModal(src) {{
  document.getElementById("modalImg").src = src;
  document.getElementById("imgModal").classList.add("open");
}}
document.getElementById("imgModal").addEventListener("click", () => document.getElementById("imgModal").classList.remove("open"));

document.getElementById("cards").addEventListener("change", (ev) => {{
  const el = ev.target;
  const sid = el.dataset.sid;
  if (!sid) return;
  const rev = STATE.by_sample[sid];
  if (el.dataset.tag) {{
    const set = new Set(rev.tags || []);
    if (el.checked) set.add(el.dataset.tag); else set.delete(el.dataset.tag);
    rev.tags = Array.from(set);
  }} else if (el.dataset.field === "decision") {{
    rev.decision = el.value;
    rev.rejected = (el.value === "rejected");
    rev.review_status = (el.value === "accepted") ? "approved" : el.value;
    renderCards();
  }} else if (el.dataset.field === "no_clouds") {{
    rev.no_clouds = el.checked;
    if (el.checked) rev.has_manual_qgis_mask = false;
    renderCards();
  }} else if (el.dataset.field === "has_manual_qgis_mask") {{
    rev.has_manual_qgis_mask = el.checked;
    if (el.checked) rev.no_clouds = false;
    renderCards();
  }} else if (el.type === "checkbox") {{
    rev[el.dataset.field] = el.checked;
  }} else {{
    rev[el.dataset.field] = el.value;
  }}
  persistLocal();
}});

document.getElementById("cards").addEventListener("input", (ev) => {{
  const el = ev.target;
  if (el.tagName === "TEXTAREA" && el.dataset.sid) {{
    STATE.by_sample[el.dataset.sid][el.dataset.field] = el.value;
    persistLocal();
  }}
}});

for (const id of ["fSearch","fSensor","fSplit","fClass","fDecision","fPairsOnly"]) {{
  document.getElementById(id).addEventListener("input", renderCards);
  document.getElementById(id).addEventListener("change", renderCards);
}}

const revInp = document.getElementById("reviewerInput");
revInp.value = STATE.review_meta.reviewer_id || "";
revInp.addEventListener("input", () => {{ STATE.review_meta.reviewer_id = revInp.value; persistLocal(); }});

const decSel = document.getElementById("decisionSelect");
decSel.value = STATE.review_meta.decision || "PENDING";
decSel.addEventListener("change", () => {{ STATE.review_meta.decision = decSel.value; persistLocal(); }});

document.getElementById("btnSaveServer").addEventListener("click", async () => {{
  try {{
    const resp = await fetch("/save-review", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify(buildExportPayload())
    }});
    if (!resp.ok) throw new Error("HTTP " + resp.status);
    toast("Salvo em review_workspace/human_review.json e human_review.csv!");
  }} catch (e) {{
    toast("Servidor local não ativo. Use 'Baixar human_review.json' ou rode serve_review.py.");
  }}
}});

function downloadBlob(content, filename, mime) {{
  const blob = new Blob([content], {{ type: mime }});
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
}}

document.getElementById("btnExportJson").addEventListener("click", () => {{
  downloadBlob(JSON.stringify(buildExportPayload(), null, 2) + "\\n", "human_review.json", "application/json");
  toast("human_review.json baixado!");
}});

document.getElementById("btnExportCsv").addEventListener("click", () => {{
  const p = buildExportPayload();
  const cols = ["sample_id","aoi_id","sensor_id","split","class_candidate","pair_id","stac_item_id","decision","rejected","review_status","no_clouds","has_manual_qgis_mask","rejection_reason","tags","target_visibility","candidate_class_review","visible_change","pair_status","review_note"];
  const esc = v => '"' + String(v ?? "").replace(/"/g, '""') + '"';
  const lines = [cols.join(",")];
  for (const s of p.samples) {{
    const row = Object.assign({{}}, s, {{ tags: (s.tags || []).join(";") }});
    lines.push(cols.map(c => esc(row[c])).join(","));
  }}
  downloadBlob(lines.join("\\n") + "\\n", "human_review.csv", "text/csv;charset=utf-8");
  toast("human_review.csv baixado!");
}});

document.getElementById("btnImportJson").addEventListener("click", () => document.getElementById("importFile").click());
document.getElementById("importFile").addEventListener("change", async (ev) => {{
  const file = ev.target.files[0];
  if (!file) return;
  const parsed = JSON.parse(await file.text());
  if (parsed.review_meta) Object.assign(STATE.review_meta, parsed.review_meta);
  for (const s of (parsed.samples || [])) {{
    if (STATE.by_sample[s.sample_id]) Object.assign(STATE.by_sample[s.sample_id], s);
  }}
  revInp.value = STATE.review_meta.reviewer_id || "";
  decSel.value = STATE.review_meta.decision || "PENDING";
  persistLocal();
  renderCards();
  toast("Revisão importada com sucesso!");
}});

renderStats();
renderCards();
</script>
</body>
</html>
"""
  path.write_text(html, encoding="utf-8")


def _locate_aoi_dir(
    sample_id: str,
    *,
    run_dir: Path,
    sensor_id: str | None = None,
    class_candidate: str | None = None,
) -> Path | None:
  """Finds the per-AOI folder under `review_workspace/qgis_aois/`."""
  root = run_dir / "review_workspace" / "qgis_aois"
  if not root.is_dir():
    return None
  sensors = [sensor_id] if sensor_id else ["cbers", "sentinel"]
  classes = (
      ["negative" if str(class_candidate).lower() == "negative" else "positive"]
      if class_candidate
      else ["positive", "negative"]
  )
  for s in sensors:
    for c in classes:
      cand = root / str(s).lower() / c / sample_id
      if cand.is_dir():
        return cand
  return None


def find_manual_mask_for_sample(
    sample_id: str,
    *,
    run_dir: Path,
    masks_dir: Path | None = None,
    sensor_id: str | None = None,
    class_candidate: str | None = None,
) -> Path | None:
  """Locates a QGIS-created cloud raster (.tif) or vector (.gpkg/.shp) mask."""
  if masks_dir is None:
    aoi_dir = _locate_aoi_dir(
        sample_id, run_dir=run_dir, sensor_id=sensor_id, class_candidate=class_candidate
    )
    if aoi_dir is not None:
      for cand in (
          aoi_dir / "cloud_mask.tif",
          aoi_dir / "cloud_shadow_mask.tif",
          aoi_dir / "cloud_mask.gpkg",
          aoi_dir / "cloud_shadow.gpkg",
      ):
        if cand.is_file():
          return cand

  base = masks_dir if masks_dir is not None else (run_dir / "review_workspace" / "qgis_masks")
  for cand in (
      base / "rasters" / f"{sample_id}_cloud_shadow_mask.tif",
      base / "rasters" / f"{sample_id}.tif",
      base / f"{sample_id}_cloud_shadow_mask.tif",
      base / "vectors" / f"{sample_id}_cloud_shadow.gpkg",
      base / "vectors" / f"{sample_id}.gpkg",
      base / "vectors" / f"{sample_id}_cloud_shadow.shp",
      base / f"{sample_id}_cloud_shadow.gpkg",
  ):
    if cand.is_file():
      return cand
  return None


def find_manual_mining_mask_for_sample(
    sample_id: str,
    *,
    run_dir: Path,
    masks_dir: Path | None = None,
    sensor_id: str | None = None,
    class_candidate: str | None = None,
) -> Path | None:
  """Locates a QGIS-edited mining vector (.gpkg/.shp) or binary raster (.tif) mask."""
  vec_candidates: list[Path] = []
  ras_candidates: list[Path] = []

  if masks_dir is None:
    aoi_dir = _locate_aoi_dir(
        sample_id, run_dir=run_dir, sensor_id=sensor_id, class_candidate=class_candidate
    )
    if aoi_dir is not None:
      vec_candidates.extend([aoi_dir / "mining_mask.gpkg", aoi_dir / "mining_mask.shp"])
      ras_candidates.append(aoi_dir / "mining_mask.tif")

  base = masks_dir if masks_dir is not None else (run_dir / "review_workspace" / "qgis_masks")
  vec_candidates.extend([
      base / "mining_vectors" / f"{sample_id}_mining.gpkg",
      base / "mining_vectors" / f"{sample_id}.gpkg",
      base / "mining_vectors" / f"{sample_id}_mining.shp",
  ])
  ras_candidates.extend([
      base / "mining_rasters" / f"{sample_id}_mining_mask.tif",
      base / "mining_rasters" / f"{sample_id}.tif",
  ])

  for cand in vec_candidates:
    if cand.is_file():
      try:
        gdf = gpd.read_file(cand, layer="mining_polygons")
      except Exception:  # pylint: disable=broad-except
        try:
          gdf = gpd.read_file(cand)
        except Exception:  # pylint: disable=broad-except
          gdf = gpd.GeoDataFrame()
      if not gdf.empty and not gdf.geometry.isna().all():
        return cand

  for cand in ras_candidates:
    if cand.is_file():
      return cand
  return None


def _resolve_confirmed_class(
    class_candidate: str, candidate_class_review: str | None
) -> tuple[str, str | None]:
  """Resolves final class ('positive'|'negative') and optional `reclassified_from`."""
  orig = "negative" if str(class_candidate).strip().lower() == "negative" else "positive"
  rev = str(candidate_class_review or "").strip().lower()
  if rev in ("relabel_to_negative", "confirmed_negative"):
    confirmed = "negative"
  elif rev in ("relabel_to_positive", "confirmed_positive"):
    confirmed = "positive"
  else:
    confirmed = orig
  reclassified_from = orig if confirmed != orig else None
  return confirmed, reclassified_from


def _export_cleaned_vector_mask(
    src_path: Path | None,
    dst_path: Path,
    *,
    preferred_layer: str,
    out_layer: str,
    grid: TargetGridSpec,
    attributes: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
  """Reads, repairs, clips to AOI bounds, dissolves overlaps, and saves a clean GPKG."""
  raw_geoms: list[Any] = []
  if src_path is not None and src_path.is_file() and src_path.suffix.lower() in (
      ".gpkg", ".shp", ".geojson", ".json"
  ):
    try:
      gdf = gpd.read_file(src_path, layer=preferred_layer)
    except Exception:  # pylint: disable=broad-except
      gdf = gpd.read_file(src_path)
    if not gdf.empty and not gdf.geometry.isna().all():
      gdf = gdf[gdf.geometry.notna() & (~gdf.geometry.is_empty)].copy()
      if not gdf.empty:
        if gdf.crs is not None and str(gdf.crs) != str(grid.crs):
          gdf = gdf.to_crs(grid.crs)
        raw_geoms = list(gdf.geometry)

  clean_polys, stats = clean_and_clip_mask_geometries(
      raw_geoms, grid.bounds, dissolve=True
  )
  sha = write_clean_vector_mask(
      dst_path, clean_polys, layer=out_layer, crs=grid.crs, attributes=attributes
  )
  return sha, stats


def apply_human_review_and_masks(
    run_dir: Path,
    *,
    review_json_path: Path | None = None,
    masks_dir: Path | None = None,
) -> dict[str, Any]:
  """Ingests QGIS cloud + mining masks and human review decisions into pilot metadata."""
  from acquisition.report import build_pilot_reports  # pylint: disable=import-outside-toplevel

  run_dir = run_dir.expanduser().resolve()
  meta_dir = run_dir / "metadata"
  samples_df = pd.read_parquet(meta_dir / "samples.parquet")
  sample_rows = samples_df.to_dict("records")

  bands_csv = run_dir / "report" / "pilot_bands.csv"
  band_rows = pd.read_csv(bands_csv).to_dict("records") if bands_csv.is_file() else []

  report_json_path = run_dir / "report" / "pilot_report.json"
  prev_report = json.loads(report_json_path.read_text(encoding="utf-8")) if report_json_path.is_file() else {}
  selection_meta = json.loads((run_dir / "pilot_selection.json").read_text(encoding="utf-8")) if (run_dir / "pilot_selection.json").is_file() else {}

  rev_path = review_json_path or (run_dir / "review_workspace" / "human_review.json")
  review_by_sample: dict[str, dict[str, Any]] = {}
  review_meta: dict[str, Any] = {}
  if rev_path.is_file():
    rev_payload = json.loads(rev_path.read_text(encoding="utf-8"))
    review_meta = rev_payload.get("review_meta") or {}
    for entry in rev_payload.get("samples") or []:
      review_by_sample[str(entry["sample_id"])] = entry

  masks_applied = 0
  mining_masks_applied = 0
  reviews_applied = 0
  validity_paths: dict[str, Path] = {}
  image_paths: dict[str, Path] = {}

  for row in sample_rows:
    sample_id = str(row["sample_id"])
    attempt_id = str(row["attempt_id"])
    sensor_id = str(row["sensor_id"])
    class_cand = str(row.get("class_candidate") or "positive")
    img_path = _resolve_processed_image(run_dir, sensor_id, sample_id, attempt_id)
    qual_dir = run_dir / "quality" / sensor_id / sample_id / attempt_id
    n_path = qual_dir / "nodata_mask.tif"
    v_path = qual_dir / "validity_mask.tif"
    f_path = qual_dir / "quality_flags.tif"
    cs_path = qual_dir / "cloud_shadow_mask.tif"

    if img_path.is_file():
      image_paths[sample_id] = img_path
    if v_path.is_file():
      validity_paths[sample_id] = v_path

    nd_val = row.get("nodata_fraction")
    if nd_val is not None and not pd.isna(nd_val):
      row["numeric_valid_fraction"] = 1.0 - float(nd_val)
    if not row.get("atmospheric_review_status") or pd.isna(row.get("atmospheric_review_status")):
      row["atmospheric_review_status"] = "scl_provisional" if sensor_id == "sentinel" else "pending"

    grid: TargetGridSpec | None = None
    n_arr: np.ndarray | None = None
    flags_arr: np.ndarray | None = None
    if n_path.is_file() and f_path.is_file():
      with rasterio.open(n_path) as sn, rasterio.open(f_path) as sf:
        n_arr = sn.read(1) > 0
        flags_arr = sf.read(1).copy()
        grid = TargetGridSpec(
            aoi_id=str(row["aoi_id"]),
            sensor_id=sensor_id,
            crs=sn.crs.to_string(),
            gsd_m=float(abs(sn.res[0])),
            width=sn.width,
            height=sn.height,
            bounds=tuple(sn.bounds),
            transform=sn.transform,
        )

    # Check whether user deleted cloud_mask.gpkg in the per-AOI folder.
    aoi_dir = _locate_aoi_dir(
        sample_id, run_dir=run_dir, sensor_id=sensor_id, class_candidate=class_cand
    )
    cloud_file_deleted = (
        aoi_dir is not None
        and not (aoi_dir / "cloud_mask.gpkg").is_file()
        and not (aoi_dir / "cloud_mask.tif").is_file()
    )

    # 1. Apply manual QGIS cloud mask if polygons/raster exist (repaired, clipped & dissolved).
    manual_cloud_applied = False
    v_bool_current: np.ndarray | None = None
    if v_path.is_file():
      with rasterio.open(v_path) as sv_init:
        v_bool_current = sv_init.read(1) > 0
    ann_vec_dir = run_dir / "annotations" / "vectors" / sensor_id
    manual_path = find_manual_mask_for_sample(
        sample_id,
        run_dir=run_dir,
        masks_dir=masks_dir,
        sensor_id=sensor_id,
        class_candidate=class_cand,
    )
    if grid is not None:
      clean_cloud_vec = ann_vec_dir / f"{sample_id}_cloud.gpkg"
      cloud_vec_sha, cloud_vec_stats = _export_cleaned_vector_mask(
          manual_path,
          clean_cloud_vec,
          preferred_layer="cloud_shadow_polygons",
          out_layer="cloud_shadow_polygons",
          grid=grid,
          attributes={"mask_class": "cloud"},
      )
      row["cloud_vector_path"] = clean_cloud_vec.relative_to(run_dir).as_posix()
      row["cloud_vector_sha256"] = cloud_vec_sha
      row["cloud_raw_polygons"] = cloud_vec_stats["raw_polygon_count"]
      row["cloud_final_polygons"] = cloud_vec_stats["final_polygon_count"]
      row["cloud_invalid_repaired"] = cloud_vec_stats["invalid_repaired_count"]
      row["cloud_clipped_count"] = cloud_vec_stats["out_of_bounds_clipped_count"]
      row["cloud_overlapping_pairs"] = cloud_vec_stats["overlapping_pairs_count"]
      row["cloud_area_clipped_m2"] = cloud_vec_stats["area_clipped_m2"]

    if manual_path is not None and grid is not None and n_arr is not None and flags_arr is not None:
      cloud_hw, shadow_hw, src_type, manual_sha = load_manual_cloud_shadow_mask(manual_path, grid)
      if src_type != "none":
        masks_applied += 1
        manual_cloud_applied = True
        flags_arr &= np.uint8(~(FLAG_CLOUD | FLAG_SHADOW) & 0xFF)
        flags_arr[cloud_hw] |= np.uint8(FLAG_CLOUD)
        flags_arr[shadow_hw] |= np.uint8(FLAG_SHADOW)
        cs_bool = cloud_hw | shadow_hw
        v_bool = (~n_arr) & (~cs_bool) & (flags_arr == 0)
        v_bool_current = v_bool

        cs_sha = _write_geotiff_atomic(
            cs_path, cs_bool.astype(np.uint8)[np.newaxis, :, :], grid, ("CLOUD_SHADOW_MASK",), dtype="uint8", predictor=2
        )
        _write_geotiff_atomic(
            f_path, flags_arr[np.newaxis, :, :], grid, ("QUALITY_FLAGS",), dtype="uint8", predictor=2
        )
        _write_geotiff_atomic(
            v_path, v_bool.astype(np.uint8)[np.newaxis, :, :], grid, ("VALIDITY_MASK",), dtype="uint8", predictor=2
        )
        total_px = float(n_arr.size)
        row["numeric_valid_fraction"] = float(np.count_nonzero(~n_arr)) / total_px
        row["cloud_fraction"] = float(np.count_nonzero(cloud_hw)) / total_px
        row["shadow_fraction"] = float(np.count_nonzero(shadow_hw)) / total_px
        row["cloud_shadow_fraction"] = float(np.count_nonzero(cs_bool)) / total_px
        row["valid_fraction"] = float(np.count_nonzero(v_bool)) / total_px
        row["atmospheric_review_status"] = "reviewed"
        row["cloud_shadow_mask_path"] = cs_path.relative_to(run_dir).as_posix()
        row["cloud_shadow_mask_sha256"] = cs_sha
        row["manual_cloud_shadow_mask_source"] = src_type
        row["manual_cloud_shadow_mask_path"] = (
            manual_path.relative_to(run_dir).as_posix()
            if manual_path.is_relative_to(run_dir)
            else manual_path.as_posix()
        )
        row["manual_cloud_shadow_mask_sha256"] = manual_sha
        validity_paths[sample_id] = v_path

    # 2. Apply human review decisions (exclusive Aceito/Rejeitado + no_clouds flag).
    rev = review_by_sample.get(sample_id)
    confirmed_no_clouds = cloud_file_deleted
    if rev:
      reviews_applied += 1
      dec = str(rev.get("decision") or "").strip().lower()
      if dec not in ("pending", "accepted", "rejected"):
        if rev.get("rejected") or rev.get("review_status") == "rejected":
          dec = "rejected"
        elif rev.get("review_status") in ("approved", "accepted"):
          dec = "accepted"
        else:
          dec = "pending"

      row["review_status"] = "approved" if dec == "accepted" else dec
      if dec == "rejected":
        row["attempt_status"] = "rejected"
        if rev.get("rejection_reason"):
          row["reason_code"] = str(rev["rejection_reason"])
      elif dec == "accepted" and row.get("attempt_status") in ("review_pending", "accepted"):
        row["attempt_status"] = "accepted"

      if rev.get("no_clouds"):
        confirmed_no_clouds = True
      if rev.get("target_visibility"):
        row["target_visibility"] = str(rev["target_visibility"])
      if rev.get("candidate_class_review"):
        row["candidate_class_review"] = str(rev["candidate_class_review"])
      tags_str = ";".join(rev.get("tags") or [])
      note = str(rev.get("review_note") or "").strip()
      if tags_str and tags_str not in note:
        note = f"{note} [tags: {tags_str}]".strip() if note else f"[tags: {tags_str}]"
      row["review_note"] = note

    confirmed_class, reclassified_from = _resolve_confirmed_class(
        class_cand, row.get("candidate_class_review")
    )
    row["confirmed_class"] = confirmed_class
    row["reclassified_from"] = reclassified_from

    # If scene confirmed cloud-free (no_clouds flag, deleted cloud_mask.gpkg, or approved without polygons):
    if not manual_cloud_applied and (confirmed_no_clouds or row.get("review_status") == "approved"):
      if grid is not None and n_arr is not None and flags_arr is not None:
        flags_arr &= np.uint8(~(FLAG_CLOUD | FLAG_SHADOW) & 0xFF)
        zeros = np.zeros((1, grid.height, grid.width), dtype=np.uint8)
        v_bool = (~n_arr) & (flags_arr == 0)
        v_bool_current = v_bool
        cs_sha = _write_geotiff_atomic(
            cs_path, zeros, grid, ("CLOUD_SHADOW_MASK",), dtype="uint8", predictor=2
        )
        _write_geotiff_atomic(
            f_path, flags_arr[np.newaxis, :, :], grid, ("QUALITY_FLAGS",), dtype="uint8", predictor=2
        )
        _write_geotiff_atomic(
            v_path, v_bool.astype(np.uint8)[np.newaxis, :, :], grid, ("VALIDITY_MASK",), dtype="uint8", predictor=2
        )
        row["cloud_shadow_mask_path"] = cs_path.relative_to(run_dir).as_posix()
        row["cloud_shadow_mask_sha256"] = cs_sha
        validity_paths[sample_id] = v_path
      row["atmospheric_review_status"] = "reviewed"
      row["cloud_fraction"] = 0.0
      row["shadow_fraction"] = 0.0
      row["cloud_shadow_fraction"] = 0.0
      row["valid_fraction"] = row.get("numeric_valid_fraction")
      if row.get("manual_cloud_shadow_mask_source") in (None, "", "none"):
        row["manual_cloud_shadow_mask_source"] = "human_confirmed_clear"

    # Enforce semantic consistency when still pending atmospheric review.
    if row.get("atmospheric_review_status") == "pending":
      row["cloud_fraction"] = None
      row["shadow_fraction"] = None
      row["cloud_shadow_fraction"] = None
      row["valid_fraction"] = None

    # 3. Ingest or generate binary mining class mask (confirmed negatives -> automatic all-zeros).
    if grid is not None:
      ann_mining_path = run_dir / "annotations" / "masks" / sensor_id / f"{sample_id}_mining_mask.tif"
      clean_mining_vec = ann_vec_dir / f"{sample_id}_mining.gpkg"
      aoi_mining_tif = (aoi_dir / "mining_mask.tif") if aoi_dir is not None else None
      if confirmed_class == "negative":
        zeros = np.zeros((1, grid.height, grid.width), dtype=np.uint8)
        m_sha = _write_geotiff_atomic(
            ann_mining_path, zeros, grid, ("MINING_MASK",), dtype="uint8", predictor=2
        )
        if aoi_mining_tif is not None:
          _write_geotiff_atomic(
              aoi_mining_tif, zeros, grid, ("MINING_MASK",), dtype="uint8", predictor=2
          )
        m_vec_sha, m_vec_stats = _export_cleaned_vector_mask(
            None,
            clean_mining_vec,
            preferred_layer="mining_polygons",
            out_layer="mining_polygons",
            grid=grid,
            attributes={"class_id": 1},
        )
        row["mining_mask_source"] = (
            "relabeled_negative_zero" if reclassified_from == "positive" else "negative_zero_auto"
        )
        row["mining_mask_path"] = ann_mining_path.relative_to(run_dir).as_posix()
        row["mining_mask_sha256"] = m_sha
        row["mining_vector_path"] = clean_mining_vec.relative_to(run_dir).as_posix()
        row["mining_vector_sha256"] = m_vec_sha
        row["mining_pixel_count"] = 0
        row["mining_fraction"] = 0.0
        row["mining_valid_pixel_count"] = 0
        row["mining_valid_fraction"] = 0.0
        row["mining_raw_polygons"] = m_vec_stats["raw_polygon_count"]
        row["mining_final_polygons"] = m_vec_stats["final_polygon_count"]
        row["mining_invalid_repaired"] = m_vec_stats["invalid_repaired_count"]
        row["mining_clipped_count"] = m_vec_stats["out_of_bounds_clipped_count"]
        row["mining_overlapping_pairs"] = m_vec_stats["overlapping_pairs_count"]
        row["mining_area_clipped_m2"] = m_vec_stats["area_clipped_m2"]
      else:
        m_path = find_manual_mining_mask_for_sample(
            sample_id,
            run_dir=run_dir,
            masks_dir=masks_dir,
            sensor_id=sensor_id,
            class_candidate=class_cand,
        )
        m_vec_sha, m_vec_stats = _export_cleaned_vector_mask(
            m_path,
            clean_mining_vec,
            preferred_layer="mining_polygons",
            out_layer="mining_polygons",
            grid=grid,
            attributes={"class_id": 1},
        )
        row["mining_vector_path"] = clean_mining_vec.relative_to(run_dir).as_posix()
        row["mining_vector_sha256"] = m_vec_sha
        row["mining_raw_polygons"] = m_vec_stats["raw_polygon_count"]
        row["mining_final_polygons"] = m_vec_stats["final_polygon_count"]
        row["mining_invalid_repaired"] = m_vec_stats["invalid_repaired_count"]
        row["mining_clipped_count"] = m_vec_stats["out_of_bounds_clipped_count"]
        row["mining_overlapping_pairs"] = m_vec_stats["overlapping_pairs_count"]
        row["mining_area_clipped_m2"] = m_vec_stats["area_clipped_m2"]
        if m_path is not None:
          mining_hw, m_src, _ = load_manual_mining_mask(m_path, grid)
          if m_src != "none":
            mining_masks_applied += 1
            m_u8 = mining_hw.astype(np.uint8)[np.newaxis, :, :]
            m_sha = _write_geotiff_atomic(
                ann_mining_path, m_u8, grid, ("MINING_MASK",), dtype="uint8", predictor=2
            )
            if m_src == "qgis_vector" and aoi_mining_tif is not None:
              _write_geotiff_atomic(
                  aoi_mining_tif, m_u8, grid, ("MINING_MASK",), dtype="uint8", predictor=2
              )
            px_cnt = int(np.count_nonzero(mining_hw))
            valid_px_total = (
                int(np.count_nonzero(v_bool_current))
                if v_bool_current is not None
                else int(mining_hw.size)
            )
            valid_mining_cnt = (
                int(np.count_nonzero(mining_hw & v_bool_current))
                if v_bool_current is not None
                else px_cnt
            )
            row["mining_mask_source"] = m_src
            row["mining_mask_path"] = ann_mining_path.relative_to(run_dir).as_posix()
            row["mining_mask_sha256"] = m_sha
            row["mining_pixel_count"] = px_cnt
            row["mining_fraction"] = float(px_cnt) / float(mining_hw.size)
            row["mining_valid_pixel_count"] = valid_mining_cnt
            row["mining_valid_fraction"] = (
                float(valid_mining_cnt) / float(valid_px_total) if valid_px_total > 0 else 0.0
            )
          else:
            zeros = np.zeros((1, grid.height, grid.width), dtype=np.uint8)
            m_sha = _write_geotiff_atomic(
                ann_mining_path, zeros, grid, ("MINING_MASK",), dtype="uint8", predictor=2
            )
            row["mining_mask_source"] = "pending_empty"
            row["mining_mask_path"] = ann_mining_path.relative_to(run_dir).as_posix()
            row["mining_mask_sha256"] = m_sha
            row["mining_pixel_count"] = 0
            row["mining_fraction"] = 0.0
            row["mining_valid_pixel_count"] = 0
            row["mining_valid_fraction"] = 0.0
        else:
          row["mining_mask_source"] = row.get("mining_mask_source") or "pending"

  # 4. Recompute pair geometry & common valid support after updated validity masks.
  pair_rows: list[dict[str, Any]] = []
  paired_ids = sorted({
      str(r["pair_id"]) for r in sample_rows
      if r.get("pair_id") is not None and str(r.get("pair_id")).strip() not in ("", "nan", "None")
  })
  for pid in paired_ids:
    p_entries = [r for r in sample_rows if str(r.get("pair_id") or "") == pid]
    c_row = next((r for r in p_entries if r["sensor_id"] == "cbers"), None)
    s_row = next((r for r in p_entries if r["sensor_id"] == "sentinel"), None)
    if c_row is None or s_row is None:
      continue
    pr = audit_pair_geometry(
        pair_id=pid,
        aoi_id=str(c_row["aoi_id"]),
        group_id=str(c_row["group_id"]),
        class_candidate=str(c_row["class_candidate"]),
        cbers_sample_id=str(c_row["sample_id"]),
        sentinel_sample_id=str(s_row["sample_id"]),
        cbers_attempt_id=str(c_row["attempt_id"]),
        sentinel_attempt_id=str(s_row["attempt_id"]),
        cbers_datetime=str(c_row["acquisition_datetime"]),
        sentinel_datetime=str(s_row["acquisition_datetime"]),
        cbers_validity_path=validity_paths.get(str(c_row["sample_id"])),
        sentinel_validity_path=validity_paths.get(str(s_row["sample_id"])),
        cbers_image_path=image_paths.get(str(c_row["sample_id"])),
        sentinel_image_path=image_paths.get(str(s_row["sample_id"])),
    )
    for sid_k in (str(c_row["sample_id"]), str(s_row["sample_id"])):
      if sid_k in review_by_sample:
        if review_by_sample[sid_k].get("visible_change"):
          pr["visible_change"] = str(review_by_sample[sid_k]["visible_change"])
        if review_by_sample[sid_k].get("pair_status"):
          pr["pair_status"] = str(review_by_sample[sid_k]["pair_status"])
    pair_rows.append(pr)

  pd.DataFrame(sample_rows).to_parquet(meta_dir / "attempts.parquet", index=False)
  pd.DataFrame(sample_rows).to_parquet(meta_dir / "samples.parquet", index=False)
  pd.DataFrame(pair_rows).to_parquet(meta_dir / "pairs.parquet", index=False)

  report = build_pilot_reports(
      run_id=str(prev_report.get("run_id") or run_dir.name),
      run_dir=run_dir,
      code_revision=str(prev_report.get("code_revision") or "unknown"),
      config_sha256=str(prev_report.get("config_sha256") or ""),
      manifest_sha256=str(prev_report.get("manifest_sha256") or ""),
      seed=int(prev_report.get("seed") or 42),
      selection_metadata=selection_meta,
      sample_rows=sample_rows,
      band_rows=band_rows,
      pair_rows=pair_rows,
      cloud_audit=list(prev_report.get("catalog_cloud_audit") or []),
      encoding_variants=list(prev_report.get("encoding_variants") or []),
      issues=list(prev_report.get("issues") or []),
      tests_results=list(prev_report.get("tests") or []),
      nodata_policy=prev_report.get("nodata_policy"),
  )
  if review_meta:
    report["human_review"]["reviewer"] = review_meta.get("reviewer_id") or None
    report["human_review"]["decision"] = review_meta.get("decision") or "PENDING"
    report["human_review"]["date"] = datetime.now(timezone.utc).date().isoformat()
    write_strict_json(run_dir / "report" / "pilot_report.json", report)

  return {
      "run_dir": str(run_dir),
      "masks_applied": masks_applied,
      "mining_masks_applied": mining_masks_applied,
      "reviews_applied": reviews_applied,
      "pairs_updated": len(pair_rows),
      "automatic_gate": report["automatic_gate"],
  }
