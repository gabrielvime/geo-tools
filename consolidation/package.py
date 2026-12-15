"""Final dataset packaging, checksums, dataset card, and archive generation."""

from __future__ import annotations

import os
import shutil
import tarfile
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import rasterio
from PIL import Image

from acquisition.config import sha256_file, write_strict_json
from consolidation.config import ConsolidationConfig


def sensor_folder_name(sensor_id: str) -> str:
  """Maps sensor aliases to clean directory names."""
  s = str(sensor_id or "").strip().lower()
  if s in ("s2", "sentinel", "sentinel2", "sentinel-2"):
    return "sentinel"
  if s in ("cbers", "cbers4a", "cbers-4a"):
    return "cbers"
  return s or "unknown"


def format_sample_id(rec: dict[str, Any], cfg: ConsolidationConfig) -> str:
  """Builds the final packaged sample ID from `cfg.packaging.id_template`."""
  sensor_raw = str(rec.get("sensor_id") or "").strip().lower()
  sensor_alias = cfg.packaging.sensor_aliases.get(sensor_raw, sensor_raw or "unknown")
  ctx = {
      "id": str(rec.get("sample_id") or ""),
      "sample_id": str(rec.get("sample_id") or ""),
      "aoi_id": str(rec.get("aoi_id") or rec.get("sample_id") or ""),
      "sensor": sensor_raw,
      "sensor_id": sensor_raw,
      "sensor_alias": sensor_alias,
      "sensor_folder": sensor_folder_name(sensor_alias),
      "split": str(rec.get("final_split") or rec.get("original_split") or "all"),
  }
  return cfg.packaging.id_template.format(**ctx)


def resolve_sample_output_paths(
    rec: dict[str, Any],
    cfg: ConsolidationConfig,
    output_dir: Path,
) -> dict[str, Path]:
  """Computes destination paths for image, mask, validity, vectors, and STAC JSON."""
  templates = cfg.packaging.resolved_templates()
  sensor_raw = str(rec.get("sensor_id") or "").strip().lower()
  sensor_alias = cfg.packaging.sensor_aliases.get(sensor_raw, sensor_raw or "unknown")
  final_id = str(rec.get("final_id") or format_sample_id(rec, cfg))
  stac_src = Path(rec["src_stac"]) if rec.get("src_stac") else None
  ctx = {
      "id": final_id,
      "aoi_id": str(rec.get("aoi_id") or final_id),
      "sensor": sensor_alias,
      "sensor_id": sensor_raw,
      "sensor_alias": sensor_alias,
      "sensor_folder": sensor_folder_name(sensor_alias),
      "split": str(rec.get("final_split") or "all"),
      "stac_name": stac_src.name if stac_src is not None else f"{final_id}.json",
  }
  paths: dict[str, Path] = {
      "image": output_dir / templates["image"].format(**ctx),
      "mask": output_dir / templates["mask"].format(**ctx),
      "validity": output_dir / templates["validity"].format(**ctx),
      "mining_vector": output_dir / templates["vector"].format(**ctx, kind="mining"),
      "cloud_vector": output_dir / templates["vector"].format(**ctx, kind="cloud"),
      "stac": output_dir / templates["stac"].format(**ctx),
      "preview": output_dir / "previews" / ctx["sensor_folder"] / f"{final_id}_rgb.png",
  }
  return paths


def place_file(src: Path, dst: Path, *, link_mode: str = "hardlink") -> None:
  """Places `src` at `dst` using hardlink, symlink, or copy."""
  if not src.is_file():
    raise FileNotFoundError(f"Source file not found: {src}")
  dst.parent.mkdir(parents=True, exist_ok=True)
  if dst.exists() or dst.is_symlink():
    dst.unlink()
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
  try:
    os.link(src, dst)
  except OSError:
    shutil.copy2(src, dst)


def generate_rgb_preview(
    image_path: Path,
    dst_png: Path,
    *,
    bands_1based: list[int] | tuple[int, ...] = (3, 2, 1),
    size_px: int = 384,
) -> bool:
  """Generates a percentile-stretched RGB PNG preview from a GeoTIFF."""
  try:
    with rasterio.open(image_path) as src:
      count = src.count
      idxs = [min(max(1, int(b)), count) for b in bands_1based[:3]]
      while len(idxs) < 3:
        idxs.append(idxs[-1] if idxs else 1)
      arr = src.read(idxs).astype(np.float32)
    rgb = np.zeros((arr.shape[1], arr.shape[2], 3), dtype=np.uint8)
    for c in range(3):
      ch = arr[c]
      finite = ch[np.isfinite(ch)]
      if finite.size == 0:
        continue
      lo, hi = np.percentile(finite, [2, 98])
      if hi <= lo:
        hi = lo + 1.0
      norm = np.clip((np.nan_to_num(ch, nan=lo) - lo) / (hi - lo), 0.0, 1.0)
      rgb[:, :, c] = (norm * 255.0).astype(np.uint8)
    dst_png.parent.mkdir(parents=True, exist_ok=True)
    img = Image.fromarray(rgb, mode="RGB")
    if max(img.size) > size_px:
      img.thumbnail((size_px, size_px), Image.Resampling.BILINEAR)
    img.save(dst_png, format="PNG")
    return True
  except Exception:  # pylint: disable=broad-except
    return False


def write_checksums(output_dir: Path, rel_paths: list[str]) -> tuple[Path, int]:
  """Writes GNU `sha256sum`-compatible `checksums.sha256` for packaged artifacts."""
  out_path = output_dir / "checksums.sha256"
  lines: list[str] = []
  for rel in sorted(set(rel_paths)):
    full = output_dir / rel
    if full.is_file():
      digest = sha256_file(full)
      lines.append(f"{digest}  {rel}")
  out_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
  return out_path, len(lines)


def write_metadata_tables(
    output_dir: Path,
    included_rows: list[dict[str, Any]],
    excluded_rows: list[dict[str, Any]],
    pair_rows: list[dict[str, Any]],
) -> dict[str, str]:
  """Writes consolidated Parquet and CSV metadata tables under `metadata/`."""
  meta_dir = output_dir / "metadata"
  meta_dir.mkdir(parents=True, exist_ok=True)

  def _sanitize_df(rows: list[dict[str, Any]]) -> pd.DataFrame:
    if not rows:
      return pd.DataFrame()
    clean = []
    for r in rows:
      item = {}
      for k, v in r.items():
        if isinstance(v, (list, dict)):
          item[k] = str(v)
        else:
          item[k] = v
      clean.append(item)
    return pd.DataFrame(clean)

  inc_df = _sanitize_df(included_rows)
  exc_df = _sanitize_df(excluded_rows)

  surviving_pairs = {
      str(r.get("final_pair_id") or "") for r in included_rows if r.get("final_pair_id")
  }
  filt_pairs = [
      p for p in pair_rows if str(p.get("pair_id") or "") in surviving_pairs
  ]
  pairs_df = _sanitize_df(filt_pairs)

  paths: dict[str, str] = {}
  inc_pq = meta_dir / "samples.parquet"
  inc_csv = meta_dir / "samples.csv"
  inc_df.to_parquet(inc_pq, index=False)
  inc_df.to_csv(inc_csv, index=False)
  paths["samples_parquet"] = inc_pq.relative_to(output_dir).as_posix()
  paths["samples_csv"] = inc_csv.relative_to(output_dir).as_posix()

  pairs_pq = meta_dir / "pairs.parquet"
  pairs_csv = meta_dir / "pairs.csv"
  pairs_df.to_parquet(pairs_pq, index=False)
  pairs_df.to_csv(pairs_csv, index=False)
  paths["pairs_parquet"] = pairs_pq.relative_to(output_dir).as_posix()
  paths["pairs_csv"] = pairs_csv.relative_to(output_dir).as_posix()

  exc_csv = meta_dir / "excluded_samples.csv"
  exc_df.to_csv(exc_csv, index=False)
  paths["excluded_csv"] = exc_csv.relative_to(output_dir).as_posix()
  return paths


def render_audit_markdown(audit: dict[str, Any]) -> str:
  """Renders the human-readable consolidation audit report."""
  counts = audit.get("counts") or {}
  split_audit = audit.get("split_audit") or {}
  hygiene = audit.get("mask_hygiene") or {}
  lines = [
      f"# Dataset Consolidation Audit — `{audit.get('dataset_name', 'dataset')}` v{audit.get('dataset_version', '1.0.0')}",
      "",
      f"- **Generated (UTC):** `{audit.get('generated_at_utc', '')}`",
      f"- **Mode:** `{'DRY-RUN' if audit.get('dry_run') else 'FULL PACKAGING'}`",
      f"- **Status:** **{audit.get('status', 'UNKNOWN')}** "
      f"(`{len(audit.get('errors') or [])}` errors, `{len(audit.get('warnings') or [])}` warnings)",
      f"- **Output Directory:** `{audit.get('output_dir', '')}`",
      f"- **Samples:** `{counts.get('total_collected', 0)}` collected | "
      f"`{counts.get('included', 0)}` included | `{counts.get('excluded', 0)}` excluded | "
      f"`{counts.get('complete_pairs', 0)}` complete pairs",
      "",
      "## 1. Split × Sensor × Class Matrix",
      "",
  ]
  sensors = split_audit.get("sensors") or []
  header = "| Split | " + " | ".join(f"{s} (+ / -)" for s in sensors) + " | Pos | Neg | Total |"
  sep = "|---|" + "|".join("---:" for _ in sensors) + "|---:|---:|---:|"
  lines.extend([header, sep])
  for sp, row in (split_audit.get("matrix") or {}).items():
    s_cells = " | ".join(f"{row.get(f'{s}_positive', 0)} / {row.get(f'{s}_negative', 0)}" for s in sensors)
    lines.append(
        f"| `{sp}` | {s_cells} | {row.get('positive', 0)} | {row.get('negative', 0)} | **{row.get('total', 0)}** |"
    )

  lines.extend([
      "",
      "## 2. Leakage & Split Integrity",
      "",
      f"- **Group leakage:** `{len(split_audit.get('group_leakage') or [])}`",
      f"- **AOI leakage:** `{len(split_audit.get('aoi_leakage') or [])}`",
      f"- **Spatial proximity alerts:** `{split_audit.get('spatial_leakage_total', 0)}`",
      f"- **Pair demotions:** `{len(split_audit.get('pair_demotions') or [])}`",
      "",
      "## 3. Mask & Vector Hygiene",
      "",
      f"- **Mining polygons:** `{hygiene.get('mining_raw_polygons', 0)}` raw → "
      f"`{hygiene.get('mining_final_polygons', 0)}` clean disjoint "
      f"(`{hygiene.get('mining_invalid_repaired', 0)}` repaired, "
      f"`{hygiene.get('mining_overlapping_pairs', 0)}` overlaps merged, "
      f"`{hygiene.get('mining_clipped_count', 0)}` clipped, "
      f"`{hygiene.get('mining_sliver_removed', 0)}` slivers removed)",
      f"- **Cloud polygons:** `{hygiene.get('cloud_raw_polygons', 0)}` raw → "
      f"`{hygiene.get('cloud_final_polygons', 0)}` clean disjoint",
      f"- **Mean valid fraction:** `{hygiene.get('mean_valid_fraction', 0.0):.2%}`",
      f"- **Empty positive masks:** `{hygiene.get('empty_positive_count', 0)}`",
  ])

  if audit.get("errors"):
    lines.extend(["", "## 4. Verification Errors", ""])
    for err in audit["errors"][:50]:
      lines.append(f"- ❌ {err}")

  if audit.get("warnings"):
    lines.extend(["", "## 5. Warnings", ""])
    for warn in audit["warnings"][:50]:
      lines.append(f"- ⚠️ {warn}")

  lines.append("")
  return "\n".join(lines)


def render_dataset_card(
    cfg: ConsolidationConfig,
    audit: dict[str, Any],
    ml_summary: dict[str, Any],
) -> str:
  """Generates a concise `dataset_card.md` describing the packaged ML dataset."""
  counts = audit.get("counts") or {}
  lines = [
      f"# {cfg.dataset_name} (`v{cfg.dataset_version}`)",
      "",
      cfg.description or "Geospatial segmentation dataset consolidated with geo-tools.",
      "",
      "## Overview",
      "",
      f"- **Included samples:** `{counts.get('included', 0)}` "
      f"(`{counts.get('confirmed_positive', 0)}` positive, `{counts.get('confirmed_negative', 0)}` negative)",
      f"- **Complete cross-sensor pairs:** `{counts.get('complete_pairs', 0)}`",
      f"- **Layout preset:** `{cfg.packaging.layout}` (`link_mode={cfg.packaging.link_mode}`)",
      f"- **Audit status:** **{audit.get('status', 'UNKNOWN')}**",
  ]
  if cfg.license:
    lines.append(f"- **License:** {cfg.license}")
  if cfg.citation:
    lines.extend(["", "## Citation", "", f"```text\n{cfg.citation}\n```"])

  exports = ml_summary.get("exported_files") or {}
  if exports:
    lines.extend(["", "## Exported ML Manifests", ""])
    for key, rel in exports.items():
      lines.append(f"- `{key}`: `{rel}`")

  band_stats = ml_summary.get("band_stats") or {}
  if band_stats:
    lines.extend(["", "## Normalization Statistics (Valid Pixels)", ""])
    for sensor, stats in band_stats.items():
      lines.append(f"### Sensor `{sensor}` ({stats.get('sample_count', 0)} scenes)")
      lines.append("")
      lines.append("| Band | Mean | Std | P02 | P50 | P98 |")
      lines.append("|---|---:|---:|---:|---:|---:|")
      for b in stats.get("bands") or []:
        lines.append(
            f"| `{b['band']}` | {b['mean']:.5f} | {b['std']:.5f} | "
            f"{b['p02']:.5f} | {b['p50']:.5f} | {b['p98']:.5f} |"
        )
      lines.append("")

  cw = ml_summary.get("class_weights") or {}
  if cw:
    lines.extend(["## Pixel Class Distribution & Weights", ""])
    lines.append("| Class | ID | Valid Pixels | Fraction | Inv-Freq Weight |")
    lines.append("|---|---:|---:|---:|---:|")
    for cls_name, info in cw.items():
      lines.append(
          f"| `{cls_name}` | {info['class_id']} | {info['pixel_count']:,} | "
          f"{info['fraction']:.4%} | {info['inverse_freq_weight']:.4f} |"
      )
    lines.append("")

  return "\n".join(lines)


def write_audit_files(
    output_dir: Path,
    audit: dict[str, Any],
    cfg: ConsolidationConfig,
    ml_summary: dict[str, Any],
) -> dict[str, str]:
  """Writes `quality/consolidation_audit.{json,md}` and `dataset_card.md`."""
  qual_dir = output_dir / "quality"
  qual_dir.mkdir(parents=True, exist_ok=True)
  audit_json = qual_dir / "consolidation_audit.json"
  audit_md = qual_dir / "consolidation_audit.md"
  card_md = output_dir / "dataset_card.md"

  write_strict_json(audit_json, audit)
  audit_md.write_text(render_audit_markdown(audit), encoding="utf-8")
  card_md.write_text(render_dataset_card(cfg, audit, ml_summary), encoding="utf-8")
  return {
      "audit_json": audit_json.relative_to(output_dir).as_posix(),
      "audit_md": audit_md.relative_to(output_dir).as_posix(),
      "dataset_card": card_md.relative_to(output_dir).as_posix(),
  }


def create_dataset_archive(output_dir: Path, archive_format: str) -> Path | None:
  """Packages `output_dir` into a `.zip` or `.tar.gz` archive next to it."""
  fmt = str(archive_format or "none").lower()
  if fmt == "none":
    return None
  if fmt == "zip":
    dst = output_dir.parent / f"{output_dir.name}.zip"
    with zipfile.ZipFile(dst, "w", compression=zipfile.ZIP_DEFLATED) as zf:
      for path in sorted(output_dir.rglob("*")):
        if path.is_file():
          zf.write(path, arcname=f"{output_dir.name}/{path.relative_to(output_dir).as_posix()}")
    return dst
  if fmt == "tar.gz":
    dst = output_dir.parent / f"{output_dir.name}.tar.gz"
    with tarfile.open(dst, "w:gz") as tf:
      tf.add(output_dir, arcname=output_dir.name)
    return dst
  raise ValueError(f"Unsupported archive format: {archive_format!r}")
