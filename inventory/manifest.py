"""Canonical `inventory_main.json` index builder and statistics analyzer.

Acts as the single entry point ("main") for any geo-tools inventory — whether
built with the new modular builder or an existing/legacy MapBiomas/dual-stem
inventory — without modifying any original geospatial data files.

Stores:
  - Inventory identity, layout (`modular` or `legacy`), CRS, and root directory.
  - Relative/resolved paths and metadata for all inventory files (GeoPackages,
    sampling plans, Parquet/CSV manifests, raw sources, configs, and linked
    acquisition runs / review workspaces).
  - Precomputed summary counts, categorical metadata distributions, layer
    schemas, and linked annotation progress so the Statistics & Metadata panel
    can load and inspect the inventory immediately.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import pandas as pd
import pyogrio
import yaml

INVENTORY_MAIN_FILENAME = "inventory_main.json"
INVENTORY_MAIN_SCHEMA_VERSION = "1.0"


def _utc_now_iso() -> str:
  return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _rel_or_abs(path: Path, root: Path) -> str:
  """Formats `path` relative to `root` when possible, preserving portability."""
  try:
    rel = os.path.relpath(str(path.resolve()), str(root.resolve()))
    return rel
  except ValueError:
    return str(path.resolve())


def _resolve_from_root(raw: str | Path | None, root: Path) -> Path | None:
  if not raw or not str(raw).strip():
    return None
  p = Path(str(raw).strip()).expanduser()
  if p.is_absolute():
    return p.resolve()
  return (root / p).resolve()


def _file_entry(
    key: str,
    label: str,
    role: str,
    path: Path | None,
    root: Path,
) -> dict[str, Any] | None:
  if path is None:
    return None
  resolved = path.expanduser().resolve()
  exists = resolved.exists()
  size_bytes = resolved.stat().st_size if resolved.is_file() else None
  return {
      "key": key,
      "label": label,
      "role": role,
      "path": _rel_or_abs(resolved, root),
      "absolute_path": str(resolved),
      "exists": exists,
      "is_dir": resolved.is_dir(),
      "size_bytes": size_bytes,
      "size_mb": round(size_bytes / (1024 * 1024), 3) if size_bytes is not None else None,
  }


def _value_counts_dict(series: pd.Series, *, top_n: int = 25) -> dict[str, int]:
  if series is None or series.empty:
    return {}
  cleaned = series.dropna().astype(str).str.strip()
  cleaned = cleaned[cleaned != ""]
  if cleaned.empty:
    return {}
  vc = cleaned.value_counts().head(top_n)
  return {str(k): int(v) for k, v in vc.items()}


def _inspect_gpkg_layers(gpkg_path: Path, root: Path) -> list[dict[str, Any]]:
  """Lists all layers, feature counts, CRS, and column names in a GeoPackage."""
  if not gpkg_path.is_file():
    return []
  layers: list[dict[str, Any]] = []
  try:
    for layer_name, geom_type in pyogrio.list_layers(gpkg_path):
      info = pyogrio.read_info(gpkg_path, layer=layer_name)
      raw_fields = info.get("fields")
      cols = [str(c) for c in raw_fields] if raw_fields is not None else []
      layers.append({
          "file": _rel_or_abs(gpkg_path, root),
          "layer": str(layer_name),
          "geometry_type": str(geom_type),
          "feature_count": int(info.get("features") or 0),
          "crs": str(info.get("crs") or ""),
          "columns": cols,
      })
  except Exception:  # pylint: disable=broad-except
    return layers
  return layers


def _read_table(path: Path | None) -> pd.DataFrame:
  if path is None or not path.is_file():
    return pd.DataFrame()
  ext = path.suffix.lower()
  try:
    if ext == ".parquet":
      return pd.read_parquet(path)
    if ext == ".csv":
      return pd.read_csv(path)
  except Exception:  # pylint: disable=broad-except
    return pd.DataFrame()
  return pd.DataFrame()


def _detect_review_progress(review_json_path: Path | None) -> dict[str, Any] | None:
  """Summarizes human review / annotation progress from `human_review.json`."""
  if review_json_path is None or not review_json_path.is_file():
    return None
  try:
    raw = json.loads(review_json_path.read_text(encoding="utf-8"))
  except Exception:  # pylint: disable=broad-except
    return None
  samples = raw.get("samples") if isinstance(raw, dict) else None
  if not isinstance(samples, list) or not samples:
    return None

  df = pd.DataFrame(samples)
  decision_col = (
      df["decision"].fillna("pending").astype(str).str.lower()
      if "decision" in df.columns
      else pd.Series(["pending"] * len(df))
  )
  by_decision = {str(k): int(v) for k, v in decision_col.value_counts().items()}
  accepted = int(by_decision.get("accepted", 0) + by_decision.get("accept", 0))
  rejected = int(by_decision.get("rejected", 0) + by_decision.get("reject", 0))
  pending = int(len(df) - accepted - rejected)

  breakdown: list[dict[str, Any]] = []
  group_cols = [c for c in ("sensor_id", "split", "class_candidate") if c in df.columns]
  if group_cols:
    tmp = df[group_cols].copy()
    tmp["_decision"] = decision_col.values
    grouped = tmp.groupby(group_cols + ["_decision"], dropna=False).size().unstack(fill_value=0)
    for idx, row in grouped.iterrows():
      keys = idx if isinstance(idx, tuple) else (idx,)
      entry = {col: str(val) for col, val in zip(group_cols, keys)}
      acc_n = int(row.get("accepted", 0) + row.get("accept", 0))
      rej_n = int(row.get("rejected", 0) + row.get("reject", 0))
      tot_n = int(row.sum())
      entry["accepted"] = acc_n
      entry["rejected"] = rej_n
      entry["pending"] = int(tot_n - acc_n - rej_n)
      entry["total"] = tot_n
      breakdown.append(entry)

  # Check optional goals from sibling workspace_config.json or review_config.yaml.
  goal_total: int | None = None
  ws_cfg_path = review_json_path.parent / "workspace_config.json"
  if ws_cfg_path.is_file():
    try:
      ws_cfg = json.loads(ws_cfg_path.read_text(encoding="utf-8"))
      goals = ws_cfg.get("goals")
      if isinstance(goals, dict):
        acc_goal = 0
        for splits in goals.values():
          if isinstance(splits, dict):
            for cls_map in splits.values():
              if isinstance(cls_map, dict):
                acc_goal += int(cls_map.get("pos", 0)) + int(cls_map.get("neg", 0))
        if acc_goal > 0:
          goal_total = acc_goal
    except Exception:  # pylint: disable=broad-except
      goal_total = None

  return {
      "review_json": str(review_json_path.resolve()),
      "total_samples": int(len(df)),
      "accepted": accepted,
      "rejected": rejected,
      "pending": pending,
      "reviewed": accepted + rejected,
      "goal_accepted": goal_total,
      "by_decision": by_decision,
      "by_class_review": (
          _value_counts_dict(df["candidate_class_review"])
          if "candidate_class_review" in df.columns
          else {}
      ),
      "by_cloud_status": (
          _value_counts_dict(df["cloud_status"]) if "cloud_status" in df.columns else {}
      ),
      "by_confidence": (
          _value_counts_dict(df["review_confidence"])
          if "review_confidence" in df.columns
          else {}
      ),
      "breakdown": breakdown,
  }


def _find_first_existing(root: Path, candidates: tuple[str, ...]) -> Path | None:
  for rel in candidates:
    cand = (root / rel).resolve()
    if cand.exists():
      return cand
  return None


def _detect_config_sources(cfg_raw: dict[str, Any], root: Path) -> list[dict[str, Any]]:
  """Extracts raw source file pointers from either modular or legacy YAML configs."""
  entries: list[dict[str, Any]] = []
  sources_raw = cfg_raw.get("sources")
  if isinstance(sources_raw, list):
    # Modular config format.
    for idx, src in enumerate(sources_raw):
      if not isinstance(src, dict) or not src.get("path"):
        continue
      p = _resolve_from_root(src["path"], root)
      ent = _file_entry(
          f"source_{idx}",
          str(src.get("name") or f"source_{idx}"),
          str(src.get("role") or "positive"),
          p,
          root,
      )
      if ent:
        entries.append(ent)
  elif isinstance(sources_raw, dict):
    # Legacy dual-stem MapBiomas/IBGE config format.
    role_map = {
        "processes": "positive",
        "mining_map": "positive",
        "negative_points": "negative",
        "biome": "boundary",
    }
    for key, obj in sources_raw.items():
      if not isinstance(obj, dict):
        continue
      if obj.get("path"):
        ent = _file_entry(
            f"source_{key}",
            f"Source: {key}",
            role_map.get(key, "source"),
            _resolve_from_root(obj["path"], root),
            root,
        )
        if ent:
          entries.append(ent)
      if obj.get("fluvial_list_path"):
        ent = _file_entry(
            f"source_{key}_fluvial",
            f"Exclusion list ({key})",
            "filter",
            _resolve_from_root(obj["fluvial_list_path"], root),
            root,
        )
        if ent:
          entries.append(ent)
    # Check IBGE boundary GPKG when biome.path isn't explicitly listed.
    ibge_gpkg = _find_first_existing(root, ("sources/ibge/amazonia.gpkg",))
    if ibge_gpkg and not any(e["absolute_path"] == str(ibge_gpkg) for e in entries):
      ent = _file_entry("source_biome", "Source: biome boundary", "boundary", ibge_gpkg, root)
      if ent:
        entries.append(ent)
  return entries


def scan_and_build_inventory_main(
    inventory_root: str | Path,
    *,
    dataset_dir: str | Path | None = None,
    output_path: str | Path | None = None,
    save: bool = True,
) -> dict[str, Any]:
  """Scans an inventory directory (modular or legacy) and writes `inventory_main.json`.

  Non-destructive: never alters any existing GeoPackage, Parquet, CSV, or YAML
  file inside the inventory or dataset directories.
  """
  root = Path(inventory_root).expanduser().resolve()
  if not root.is_dir():
    raise FileNotFoundError(f"Inventory directory not found: {root}")

  # Locate config file (modular or legacy).
  cfg_path = _find_first_existing(
      root,
      (
          "inventory_config.yaml",
          "config_snapshot.yaml",
          "config.yaml",
      ),
  )
  cfg_raw: dict[str, Any] = {}
  if cfg_path and cfg_path.is_file():
    try:
      loaded = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
      if isinstance(loaded, dict):
        cfg_raw = loaded
    except Exception:  # pylint: disable=broad-except
      cfg_raw = {}

  # Detect layout (`modular` vs `legacy`).
  is_modular = (
      isinstance(cfg_raw.get("sources"), list)
      or (root / "inventory_manifest.parquet").is_file()
      or (root / "manifest.parquet").is_file()
  )
  layout = "modular" if is_modular else "legacy"

  # Locate primary geospatial & tabular artifacts.
  inv_section = cfg_raw.get("inventory") if isinstance(cfg_raw.get("inventory"), dict) else {}
  gpkg_candidates: list[str] = []
  if inv_section.get("output_gpkg_name"):
    gpkg_candidates.append(str(inv_section["output_gpkg_name"]))
  if inv_section.get("path"):
    gpkg_candidates.append(str(inv_section["path"]))
  gpkg_candidates.extend(["inventory.gpkg", "metadata/inventory.gpkg"])
  inv_gpkg = _find_first_existing(root, tuple(gpkg_candidates))
  if inv_gpkg is None:
    root_gpkgs = sorted(
        p for p in root.glob("*.gpkg") if p.name != "sampling_plan.gpkg"
    )
    if root_gpkgs:
      inv_gpkg = root_gpkgs[0].resolve()
  sampling_gpkg = _find_first_existing(
      root,
      (
          "metadata/sampling/sampling_plan.gpkg",
          "sampling_plan.gpkg",
      ),
  )
  manifest_path = _find_first_existing(
      root,
      (
          "metadata/sampling/acquisition_manifest.parquet",
          "inventory_manifest.parquet",
          "inventory_manifest.csv",
          "manifest.parquet",
          "manifest.csv",
          "acquisition_manifest.parquet",
      ),
  )
  manifest_csv = _find_first_existing(root, ("inventory_manifest.csv", "manifest.csv"))
  selected_path = _find_first_existing(
      root,
      ("metadata/sampling/selected.parquet", "selected.parquet"),
  )
  reserve_path = _find_first_existing(
      root,
      ("metadata/sampling/reserve.parquet", "reserve.parquet"),
  )
  groups_path = _find_first_existing(
      root,
      ("metadata/sampling/groups.parquet", "groups.parquet"),
  )
  availability_path = _find_first_existing(
      root,
      ("metadata/sampling/availability.parquet", "availability.parquet"),
  )
  sampling_report_path = _find_first_existing(
      root,
      (
          "quality/sampling_report.json",
          "inventory_summary.json",
          "inventory_report.json",
          "sampling_report.json",
      ),
  )
  geojson_path = _find_first_existing(
      root,
      ("inventory_aois.geojson", "inventory_wgs84.geojson"),
  )

  # Optionally locate sibling dataset directory (for runs & review_hub progress).
  ds_root: Path | None = None
  if dataset_dir is not None:
    cand_ds = Path(dataset_dir).expanduser().resolve()
    if cand_ds.is_dir():
      ds_root = cand_ds
  if ds_root is None:
    sibling_ds = root.parent / "dataset"
    if sibling_ds.is_dir():
      ds_root = sibling_ds.resolve()

  review_hub_dir: Path | None = None
  review_json: Path | None = None
  review_config: Path | None = None
  run_entries: list[dict[str, Any]] = []
  if ds_root is not None:
    cand_rh = ds_root / "review_hub"
    if (cand_rh / "human_review.json").is_file():
      review_hub_dir = cand_rh
      review_json = cand_rh / "human_review.json"
    if (ds_root / "review_config.yaml").is_file():
      review_config = ds_root / "review_config.yaml"
    runs_dir = ds_root / "runs"
    if runs_dir.is_dir():
      for rdir in sorted(runs_dir.iterdir()):
        if rdir.is_dir():
          ent = _file_entry(f"run_{rdir.name}", f"Run: {rdir.name}", "acquisition_run", rdir, root)
          if ent:
            run_entries.append(ent)

  # Assemble identity metadata.
  inv_meta_raw = cfg_raw.get("inventory") if isinstance(cfg_raw.get("inventory"), dict) else {}
  ds_meta_raw = cfg_raw.get("dataset") if isinstance(cfg_raw.get("dataset"), dict) else {}
  name = str(
      ds_meta_raw.get("name")
      or inv_meta_raw.get("name")
      or root.name
  ).strip()
  version = str(
      ds_meta_raw.get("version")
      or inv_meta_raw.get("version")
      or "1.0"
  ).strip()
  crs = str(
      (cfg_raw.get("projection") or {}).get("crs")
      or (cfg_raw.get("grid") or {}).get("crs")
      or ""
  ).strip()

  # Inspect GeoPackage layers.
  layers: list[dict[str, Any]] = []
  for gp in (inv_gpkg, sampling_gpkg):
    if gp is not None:
      layers.extend(_inspect_gpkg_layers(gp, root))
  if not crs and layers:
    crs = layers[0].get("crs", "")

  # Compute rich summary statistics from the real files.
  manifest_df = _read_table(manifest_path)
  selected_df = _read_table(selected_path)
  reserve_df = _read_table(reserve_path)
  groups_df = _read_table(groups_path)
  availability_df = _read_table(availability_path)

  # Primary AOI table for KPIs (prefer sampling_plan selected, fallback to manifest or aois layer).
  total_candidate_aois = 0
  processes_count = 0
  for lyr in layers:
    if lyr["layer"] == "sampling_plan":
      total_candidate_aois = max(total_candidate_aois, lyr["feature_count"])
    elif lyr["layer"] == "aois":
      total_candidate_aois = max(total_candidate_aois, lyr["feature_count"])
    elif lyr["layer"] == "processos_candidatos":
      processes_count = lyr["feature_count"]
  if total_candidate_aois == 0:
    cand_sum = sum(
        lyr["feature_count"]
        for lyr in layers
        if lyr["layer"] in ("aoi_candidates", "aoi_negatives")
    )
    total_candidate_aois = cand_sum or len(manifest_df)

  selected_aois = (
      int(len(selected_df))
      if not selected_df.empty
      else (
          int(manifest_df["aoi_id"].nunique())
          if ("aoi_id" in manifest_df.columns and not manifest_df.empty)
          else total_candidate_aois
      )
  )
  reserve_aois = int(len(reserve_df)) if not reserve_df.empty else max(0, total_candidate_aois - selected_aois)
  total_manifest_rows = int(len(manifest_df)) if not manifest_df.empty else selected_aois

  if not groups_df.empty:
    total_groups = int(len(groups_df))
  elif "group_id" in selected_df.columns:
    total_groups = int(selected_df["group_id"].nunique())
  elif "group_id" in manifest_df.columns:
    total_groups = int(manifest_df["group_id"].nunique())
  else:
    total_groups = 0

  paired_aois = 0
  if "pair_id" in manifest_df.columns:
    paired_rows = manifest_df[manifest_df["pair_id"].notna() & (manifest_df["pair_id"].astype(str) != "")]
    if "aoi_id" in paired_rows.columns:
      paired_aois = int(paired_rows["aoi_id"].nunique())
    else:
      paired_aois = int(paired_rows["pair_id"].nunique())
  elif "is_paired" in manifest_df.columns:
    paired_aois = int(manifest_df.loc[manifest_df["is_paired"] == True, "aoi_id"].nunique())  # noqa: E712

  ref_df = manifest_df if not manifest_df.empty else selected_df
  split_col = "split" if "split" in ref_df.columns else None
  class_col = (
      "class_label"
      if "class_label" in ref_df.columns
      else ("class_candidate" if "class_candidate" in ref_df.columns else None)
  )
  sensor_col = (
      "sensor_id"
      if "sensor_id" in ref_df.columns
      else ("sensor" if "sensor" in ref_df.columns else ("sensor_assignment" if "sensor_assignment" in ref_df.columns else None))
  )
  source_col = (
      "source_name"
      if "source_name" in ref_df.columns
      else ("source_type" if "source_type" in ref_df.columns else None)
  )

  counts_by_split = _value_counts_dict(ref_df[split_col]) if split_col else {}
  counts_by_class = _value_counts_dict(ref_df[class_col]) if class_col else {}
  counts_by_sensor = _value_counts_dict(ref_df[sensor_col]) if sensor_col else {}
  counts_by_source = _value_counts_dict(ref_df[source_col]) if source_col else {}
  counts_by_selected_split = (
      _value_counts_dict(selected_df["split"])
      if ("split" in selected_df.columns and not selected_df.empty)
      else counts_by_split
  )
  counts_by_selected_class = (
      _value_counts_dict(selected_df["class_candidate"])
      if ("class_candidate" in selected_df.columns and not selected_df.empty)
      else counts_by_class
  )

  # Extra categorical distributions from `processos_candidatos` or manifest metadata columns.
  extra_distributions: dict[str, dict[str, int]] = {}
  if inv_gpkg is not None and any(l["layer"] == "processos_candidatos" for l in layers):
    try:
      proc_df = pyogrio.read_dataframe(inv_gpkg, layer="processos_candidatos", read_geometry=False)
      for col, title in (
          ("state", "Processes by State (UF)"),
          ("phase", "Processes by Mining Phase"),
          ("substance", "Processes by Substance"),
          ("terrain_type", "Processes by Terrain Type"),
          ("selection_status", "Processes by Selection Status"),
      ):
        if col in proc_df.columns:
          dist = _value_counts_dict(proc_df[col], top_n=12)
          if dist:
            extra_distributions[title] = dist
    except Exception:  # pylint: disable=broad-except
      pass

  if not availability_df.empty:
    avail_summary: dict[str, int] = {}
    for col, label in (
        ("eligible_cbers", "CBERS Eligible"),
        ("eligible_sentinel", "Sentinel-2 Eligible"),
        ("eligible_pair", "Cross-Sensor Pair Eligible"),
    ):
      if col in availability_df.columns:
        avail_summary[label] = int(availability_df[col].fillna(False).astype(bool).sum())
    if avail_summary:
      extra_distributions["STAC Orbital Availability (AOIs)"] = avail_summary

  review_progress = _detect_review_progress(review_json)

  # Collect file directory entries.
  core_files: list[dict[str, Any]] = []
  for key, label, role, path_obj in (
      ("config", "Inventory Configuration YAML", "config", cfg_path),
      ("inventory_gpkg", "Primary Inventory GeoPackage", "inventory_gpkg", inv_gpkg),
      ("sampling_plan_gpkg", "Sampling Plan GeoPackage", "sampling_gpkg", sampling_gpkg),
      ("acquisition_manifest", "Acquisition / Inventory Manifest", "manifest", manifest_path),
      ("manifest_csv", "Manifest CSV", "manifest", manifest_csv if manifest_csv != manifest_path else None),
      ("selected_aois", "Selected AOIs Table", "sampling", selected_path),
      ("reserve_aois", "Reserve AOIs Table", "sampling", reserve_path),
      ("groups", "Spatial Groups Table", "sampling", groups_path),
      ("availability", "STAC Availability Table", "sampling", availability_path),
      ("sampling_report", "Quality / Sampling Report JSON", "report", sampling_report_path),
      ("geojson_wgs84", "WGS 84 GeoJSON Export", "export", geojson_path),
      ("review_config", "Review Hub Configuration", "review", review_config),
      ("review_hub", "Central Review Hub Workspace", "review", review_hub_dir),
      ("review_json", "Human Review Annotations JSON", "review", review_json),
  ):
    ent = _file_entry(key, label, role, path_obj, root)
    if ent is not None:
      core_files.append(ent)

  source_files = _detect_config_sources(cfg_raw, root)

  main_doc: dict[str, Any] = {
      "schema_version": INVENTORY_MAIN_SCHEMA_VERSION,
      "generated_utc": _utc_now_iso(),
      "inventory": {
          "name": name,
          "version": version,
          "layout": layout,
          "root_dir": str(root),
          "crs": crs,
          "config_path": _rel_or_abs(cfg_path, root) if cfg_path else None,
      },
      "files": {
          "core": core_files,
          "sources": source_files,
          "runs": run_entries,
          "primary_gpkg": _rel_or_abs(sampling_gpkg or inv_gpkg, root) if (sampling_gpkg or inv_gpkg) else None,
          "primary_manifest": _rel_or_abs(manifest_path, root) if manifest_path else None,
          "review_json": _rel_or_abs(review_json, root) if review_json else None,
      },
      "layers": layers,
      "summary": {
          "total_candidate_aois": total_candidate_aois,
          "selected_aois": selected_aois,
          "reserve_aois": reserve_aois,
          "total_manifest_rows": total_manifest_rows,
          "total_groups": total_groups,
          "paired_aois": paired_aois,
          "processes_count": processes_count,
          "counts_by_split": counts_by_split,
          "counts_by_class": counts_by_class,
          "counts_by_sensor": counts_by_sensor,
          "counts_by_source": counts_by_source,
          "counts_by_selected_split": counts_by_selected_split,
          "counts_by_selected_class": counts_by_selected_class,
          "extra_distributions": extra_distributions,
          "review_progress": review_progress,
      },
  }

  target_path = (
      Path(output_path).expanduser().resolve()
      if output_path is not None
      else root / INVENTORY_MAIN_FILENAME
  )
  if save:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text(
        json.dumps(main_doc, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
  main_doc["main_path"] = str(target_path)
  return main_doc


def _extract_map_points_from_gpkg(
    gpkg_path: Path | None,
    *,
    preferred_layers: tuple[str, ...] = ("sampling_plan", "aois", "aoi_candidates"),
    max_map_points: int = 2500,
) -> tuple[list[dict[str, Any]], bool]:
  """Reads lightweight WGS 84 AOI centroids for the Statistics map preview."""
  if gpkg_path is None or not gpkg_path.is_file():
    return [], False
  try:
    available = [name for name, _ in pyogrio.list_layers(gpkg_path)]
  except Exception:  # pylint: disable=broad-except
    return [], False
  chosen = next((l for l in preferred_layers if l in available), available[0] if available else None)
  if not chosen:
    return [], False

  try:
    info = pyogrio.read_info(gpkg_path, layer=chosen)
    raw_fields = info.get("fields")
    fields = {str(c) for c in raw_fields} if raw_fields is not None else set()
    want_cols = [
        c for c in (
            "aoi_id",
            "split",
            "class_label",
            "class_candidate",
            "sensor",
            "sensor_id",
            "sensor_assignment",
            "sampling_status",
            "source_type",
        )
        if c in fields
    ]
    gdf = gpd.read_file(gpkg_path, layer=chosen, columns=want_cols)
    if gdf.empty:
      return [], False
    # For sampling plans with selected + reserve, prioritize selected AOIs first.
    if "sampling_status" in gdf.columns:
      sel = gdf[gdf["sampling_status"].astype(str).str.lower() == "selected"]
      if not sel.empty:
        gdf = sel
    truncated = len(gdf) > max_map_points
    if truncated:
      gdf = gdf.sample(n=max_map_points, random_state=42)
    centroids = gdf.geometry.centroid
    if gdf.crs is not None:
      centroids_wgs = gpd.GeoSeries(centroids, crs=gdf.crs).to_crs("EPSG:4326")
    else:
      centroids_wgs = centroids

    pts: list[dict[str, Any]] = []
    for (_, row), pt in zip(gdf.iterrows(), centroids_wgs):
      if pt is None or pt.is_empty:
        continue
      pts.append({
          "aoi_id": str(row.get("aoi_id", "")),
          "lon": round(float(pt.x), 5),
          "lat": round(float(pt.y), 5),
          "split": str(row.get("split", "all")),
          "class_label": str(row.get("class_label") or row.get("class_candidate") or "unknown"),
          "sensor": str(
              row.get("sensor_id")
              or row.get("sensor")
              or row.get("sensor_assignment")
              or "unassigned"
          ),
      })
    return pts, truncated
  except Exception:  # pylint: disable=broad-except
    return [], False


def load_inventory_main(
    main_path: str | Path,
    *,
    refresh: bool = False,
    max_map_points: int = 2500,
    sample_limit: int = 30,
) -> dict[str, Any]:
  """Loads `inventory_main.json` and attaches live map points and manifest sample rows."""
  resolved = Path(main_path).expanduser().resolve()
  if not resolved.is_file():
    raise FileNotFoundError(f"inventory_main.json not found: {resolved}")

  doc = json.loads(resolved.read_text(encoding="utf-8"))
  root_raw = (doc.get("inventory") or {}).get("root_dir")
  root = Path(root_raw).expanduser().resolve() if root_raw else resolved.parent

  if refresh:
    # Detect sibling dataset_dir from existing review_json if present.
    ds_dir: Path | None = None
    rev_raw = (doc.get("files") or {}).get("review_json")
    rev_p = _resolve_from_root(rev_raw, root)
    if rev_p is not None and rev_p.parent.parent.is_dir():
      ds_dir = rev_p.parent.parent
    doc = scan_and_build_inventory_main(root, dataset_dir=ds_dir, output_path=resolved, save=True)
  else:
    doc["main_path"] = str(resolved)

  files_block = doc.get("files") or {}
  primary_gpkg = _resolve_from_root(files_block.get("primary_gpkg"), root)
  primary_manifest = _resolve_from_root(files_block.get("primary_manifest"), root)

  map_points, map_truncated = _extract_map_points_from_gpkg(
      primary_gpkg, max_map_points=max_map_points
  )

  sample_rows: list[dict[str, Any]] = []
  columns: list[str] = []
  manifest_df = _read_table(primary_manifest)
  if not manifest_df.empty:
    columns = [str(c) for c in manifest_df.columns]
    head = manifest_df.head(sample_limit).astype(object)
    head = head.where(pd.notna(head), None)
    for rec in head.to_dict(orient="records"):
      sample_rows.append({str(k): (None if v is None else str(v)) for k, v in rec.items()})

  summary = dict(doc.get("summary") or {})
  # Always read live review annotation progress from disk so Statistics stays 100% in sync.
  live_rev_path = _resolve_from_root(files_block.get("review_json"), root)
  if live_rev_path is not None and live_rev_path.is_file():
    live_rp = _detect_review_progress(live_rev_path)
    if live_rp is not None:
      summary["review_progress"] = live_rp
  return {
      "ok": True,
      "main_path": str(resolved),
      "inventory": doc.get("inventory") or {},
      "generated_utc": doc.get("generated_utc"),
      "files": files_block,
      "layers": doc.get("layers") or [],
      "summary": summary,
      # Top-level fields compatible with the Statistics & Preview renderer.
      "total_aois": int(summary.get("selected_aois") or summary.get("total_candidate_aois") or 0),
      "total_candidate_aois": int(summary.get("total_candidate_aois") or 0),
      "total_manifest_rows": int(summary.get("total_manifest_rows") or 0),
      "total_groups": int(summary.get("total_groups") or 0),
      "paired_aois": int(summary.get("paired_aois") or 0),
      "counts_by_split": summary.get("counts_by_split") or {},
      "counts_by_class": summary.get("counts_by_class") or {},
      "counts_by_sensor": summary.get("counts_by_sensor") or {},
      "counts_by_source": summary.get("counts_by_source") or {},
      "extra_distributions": summary.get("extra_distributions") or {},
      "review_progress": summary.get("review_progress"),
      "columns": columns,
      "sample_rows": sample_rows,
      "map_points": map_points,
      "map_truncated": map_truncated,
  }


def discover_inventory_mains(search_roots: list[Path]) -> list[str]:
  """Finds `inventory_main.json` files across common workspace and sibling directories."""
  found: list[str] = []
  seen: set[Path] = set()
  candidates: list[Path] = []
  for root in search_roots:
    if not root or not root.exists():
      continue
    r = root.expanduser().resolve()
    candidates.extend([
        r / INVENTORY_MAIN_FILENAME,
        r / "inventory_output" / INVENTORY_MAIN_FILENAME,
        r.parent / "inventory" / INVENTORY_MAIN_FILENAME,
    ])
    if r.is_dir():
      try:
        for child in sorted(r.iterdir()):
          if child.is_dir() and not child.name.startswith("."):
            candidates.append(child / INVENTORY_MAIN_FILENAME)
      except OSError:
        pass
  for cand in candidates:
    try:
      resolved = cand.resolve()
    except OSError:
      continue
    if resolved.is_file() and resolved not in seen:
      seen.add(resolved)
      found.append(str(resolved))
  return found
