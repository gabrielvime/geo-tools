"""Local HTTP server for the geo-tools review workspace (stdlib-only, runs on host).

Serves `review_app.html` and PNG previews from `cfg.workspace_dir` and exposes:
  - `POST /save-review`  Save `human_review.json` and `human_review.csv` to disk.
  - `POST /open-qgis`    Launch QGIS with False Color + Min/Max + basemap + aux layers.
  - `GET  /api/config`   Return active `aux_dir`, auxiliary layers, and QGIS settings.
  - `POST /api/config`   Update `aux_dir` / basemap / QGIS settings at runtime & persist.
"""

from __future__ import annotations

import csv
import http.server
import json
import os
import shutil
import sqlite3
import threading
from pathlib import Path
from typing import Any

from review.config import ReviewConfig, load_review_config
from review.qgis_launcher import discover_auxiliary_layers, launch_aoi_in_qgis
from review.schema import REVIEW_CSV_COLUMNS


def _atomic_write_text(path: Path, text: str) -> None:
  """Writes UTF-8 text atomically via a temporary sibling file."""
  path.parent.mkdir(parents=True, exist_ok=True)
  tmp = path.with_suffix(f"{path.suffix}.{threading.get_ident()}.tmp")
  try:
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
  except Exception:
    if tmp.exists():
      try:
        tmp.unlink()
      except OSError:
        pass
    raise


def _decision_rank(decision: Any) -> int:
  d = str(decision or "pending").strip().lower()
  if d in ("accepted", "accept", "rejected", "reject"):
    return 2
  return 0


def _deduplicate_samples(samples: list[dict[str, Any]]) -> list[dict[str, Any]]:
  """Deduplicates review entries by `sample_id`, preserving reviewed rows over pending."""
  order: list[str] = []
  by_sid: dict[str, dict[str, Any]] = {}
  for raw in samples:
    if not isinstance(raw, dict):
      continue
    sid = str(raw.get("sample_id") or "").strip()
    if not sid:
      continue
    if sid not in by_sid:
      order.append(sid)
      by_sid[sid] = dict(raw)
    else:
      prev = by_sid[sid]
      if _decision_rank(raw.get("decision")) >= _decision_rank(prev.get("decision")):
        by_sid[sid] = dict(raw)
  return [by_sid[sid] for sid in order]


def _summarize_decisions(samples: list[dict[str, Any]]) -> dict[str, int]:
  acc = rej = pen = 0
  for s in samples:
    d = str(s.get("decision") or "pending").strip().lower()
    if d in ("accepted", "accept"):
      acc += 1
    elif d in ("rejected", "reject"):
      rej += 1
    else:
      pen += 1
  return {"total": len(samples), "accepted": acc, "rejected": rej, "pending": pen}


def _read_review_state_from_disk(ws_dir: Path) -> dict[str, Any]:
  """Reads and deduplicates the authoritative `human_review.json` on disk."""
  for fname in ("human_review.json", "human_review_template.json"):
    cand = ws_dir / fname
    if cand.is_file():
      try:
        parsed = json.loads(cand.read_text(encoding="utf-8"))
        if isinstance(parsed, dict):
          parsed["samples"] = _deduplicate_samples(parsed.get("samples") or [])
          return parsed
      except Exception:  # pylint: disable=broad-except
        continue
  return {
      "run_id": ws_dir.name,
      "review_meta": {"reviewer_id": "", "decision": "PENDING", "notes": ""},
      "samples": [],
  }


def _scan_mask_polygon_counts(ws_dir: Path) -> dict[str, dict[str, int]]:
  """Returns `{sample_id: {mining_polygons, cloud_polygons}}` for AOIs with drawn masks."""
  qgis_root = ws_dir / "qgis_aois"
  if not qgis_root.is_dir():
    return {}
  counts: dict[str, dict[str, int]] = {}
  for gpkg in qgis_root.rglob("mining_mask.gpkg"):
    aoi_dir = gpkg.parent
    sid = aoi_dir.name
    mc = _count_gpkg_features(gpkg, "mining_polygons")
    cc = _count_gpkg_features(aoi_dir / "cloud_mask.gpkg", "cloud_shadow_polygons")
    if mc > 0 or cc > 0:
      counts[sid] = {"mining_polygons": mc, "cloud_polygons": cc}
  return counts


def _count_gpkg_features(gpkg_path: Path, table_name: str = "mining_polygons") -> int:
  """Counts polygon features in a GeoPackage using stdlib sqlite3."""
  if not gpkg_path.is_file():
    return 0
  try:
    with sqlite3.connect(str(gpkg_path)) as conn:
      cur = conn.cursor()
      cur.execute(
          "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
          (table_name,),
      )
      if cur.fetchone() is None:
        return 0
      cur.execute(f'SELECT COUNT(*) FROM "{table_name}"')
      row = cur.fetchone()
      return int(row[0]) if row else 0
  except Exception:  # pylint: disable=broad-except
    return 0


def _resolve_aoi_dir_checked(ws_dir: Path, aoi_folder: str) -> Path | None:
  if not aoi_folder:
    return None
  qgis_root = (ws_dir / "qgis_aois").resolve()
  cand_rel = Path(aoi_folder)
  if cand_rel.is_absolute():
    aoi_dir = cand_rel.resolve()
  elif (ws_dir / cand_rel).is_dir():
    aoi_dir = (ws_dir / cand_rel).resolve()
  elif (ws_dir.parent / cand_rel).is_dir():
    aoi_dir = (ws_dir.parent / cand_rel).resolve()
  else:
    return None
  if not aoi_dir.is_relative_to(qgis_root) or not aoi_dir.is_dir():
    return None
  return aoi_dir


def copy_pair_mining_mask(
    ws_dir: Path,
    *,
    source_aoi_folder: str,
    target_aoi_folder: str,
    overwrite: bool = False,
) -> dict[str, Any]:
  """Copies `mining_mask.gpkg` from one paired AOI folder to its partner in place."""
  src_dir = _resolve_aoi_dir_checked(ws_dir, source_aoi_folder)
  dst_dir = _resolve_aoi_dir_checked(ws_dir, target_aoi_folder)
  if src_dir is None or dst_dir is None:
    return {"ok": False, "status": 404, "error": "Source or target AOI folder not found."}
  if src_dir == dst_dir:
    return {"ok": False, "status": 400, "error": "Source and target AOI folders are identical."}

  src_gpkg = src_dir / "mining_mask.gpkg"
  dst_gpkg = dst_dir / "mining_mask.gpkg"
  if not src_gpkg.is_file():
    return {"ok": False, "status": 404, "error": "Partner AOI has no mining_mask.gpkg."}

  src_count = _count_gpkg_features(src_gpkg, "mining_polygons")
  if src_count == 0:
    return {
        "ok": False,
        "status": 400,
        "error": "Partner mining_mask.gpkg has 0 polygons — annotate the partner first.",
    }

  dst_count = _count_gpkg_features(dst_gpkg, "mining_polygons")
  if dst_count > 0 and not overwrite:
    return {
        "ok": False,
        "status": 409,
        "needs_confirm": True,
        "source_polygons": src_count,
        "target_polygons": dst_count,
        "error": (
            f"Target mining_mask.gpkg already has {dst_count} polygon(s). "
            f"Confirm overwrite with {src_count} polygon(s) from partner?"
        ),
    }

  # Remove stale SQLite WAL/SHM sidecars before in-place copy (preserves hardlink inodes).
  for suffix in ("-wal", "-shm"):
    sidecar = Path(str(dst_gpkg) + suffix)
    if sidecar.is_file():
      try:
        sidecar.unlink()
      except OSError:
        pass
  shutil.copyfile(src_gpkg, dst_gpkg)
  return {
      "ok": True,
      "status": 200,
      "copied_polygons": src_count,
      "source_file": str(src_gpkg),
      "target_file": str(dst_gpkg),
  }


def write_review_csv(path: Path, sample_reviews: list[dict[str, Any]]) -> None:
  """Writes normalized review entries atomically to `human_review.csv`."""
  path.parent.mkdir(parents=True, exist_ok=True)
  tmp = path.with_suffix(f"{path.suffix}.{threading.get_ident()}.tmp")
  try:
    with tmp.open("w", newline="", encoding="utf-8") as handle:
      writer = csv.DictWriter(handle, fieldnames=REVIEW_CSV_COLUMNS)
      writer.writeheader()
      for entry in sample_reviews:
        row = dict(entry)
        if isinstance(row.get("tags"), list):
          row["tags"] = ";".join(row["tags"])
        writer.writerow({k: ("" if row.get(k) is None else row.get(k)) for k in REVIEW_CSV_COLUMNS})
    os.replace(tmp, path)
  except Exception:
    if tmp.exists():
      try:
        tmp.unlink()
      except OSError:
        pass
    raise


def make_review_handler(cfg: ReviewConfig) -> type[http.server.SimpleHTTPRequestHandler]:
  """Builds a request handler bound to `cfg`."""
  ws_dir = cfg.workspace_dir.expanduser().resolve()
  ws_cfg_path = ws_dir / "workspace_config.json"
  review_io_lock = threading.Lock()

  def _persist_merged_review(
      payload: dict[str, Any],
      *,
      explicitly_modified: set[str] | None = None,
      allow_revert_to_pending: bool = False,
  ) -> dict[str, Any]:
    with review_io_lock:
      disk = _read_review_state_from_disk(ws_dir)
      disk_by_sid = {str(s["sample_id"]): s for s in disk.get("samples") or [] if s.get("sample_id")}

      incoming_samples = _deduplicate_samples(payload.get("samples") or [])
      mod_set = explicitly_modified or set()
      merged_list: list[dict[str, Any]] = []
      seen_sids: set[str] = set()

      for entry in incoming_samples:
        sid = str(entry["sample_id"])
        seen_sids.add(sid)
        prev = disk_by_sid.get(sid)
        if (
            prev is not None
            and not allow_revert_to_pending
            and _decision_rank(prev.get("decision")) > _decision_rank(entry.get("decision"))
            and sid not in mod_set
        ):
          # Protect already-reviewed disk entries from being accidentally reverted by a stale tab.
          merged_list.append(prev)
        else:
          merged_list.append(entry)

      # Preserve any disk samples omitted from a partial payload.
      for sid, prev in disk_by_sid.items():
        if sid not in seen_sids:
          merged_list.append(prev)

      out_doc = dict(disk)
      if payload.get("run_id"):
        out_doc["run_id"] = payload["run_id"]
      if isinstance(payload.get("review_meta"), dict):
        meta = dict(out_doc.get("review_meta") or {})
        meta.update(payload["review_meta"])
        out_doc["review_meta"] = meta
      out_doc["samples"] = merged_list

      json_out = ws_dir / "human_review.json"
      _atomic_write_text(json_out, json.dumps(out_doc, indent=2, ensure_ascii=False) + "\n")
      write_review_csv(ws_dir / "human_review.csv", merged_list)
      return {
          "saved": str(json_out),
          "count": len(merged_list),
          "counts": _summarize_decisions(merged_list),
      }

  def _upsert_single_sample(
      sample_entry: dict[str, Any],
      review_meta: dict[str, Any] | None = None,
  ) -> dict[str, Any]:
    sid = str(sample_entry.get("sample_id") or "").strip()
    if not sid:
      raise ValueError("Field 'sample.sample_id' is required.")
    with review_io_lock:
      disk = _read_review_state_from_disk(ws_dir)
      samples = list(disk.get("samples") or [])
      replaced = False
      for i, existing in enumerate(samples):
        if str(existing.get("sample_id") or "") == sid:
          updated = dict(existing)
          updated.update(sample_entry)
          samples[i] = updated
          replaced = True
          break
      if not replaced:
        samples.append(dict(sample_entry))
      samples = _deduplicate_samples(samples)
      if isinstance(review_meta, dict):
        meta = dict(disk.get("review_meta") or {})
        meta.update(review_meta)
        disk["review_meta"] = meta
      disk["samples"] = samples

      json_out = ws_dir / "human_review.json"
      _atomic_write_text(json_out, json.dumps(disk, indent=2, ensure_ascii=False) + "\n")
      write_review_csv(ws_dir / "human_review.csv", samples)
      return {
          "saved": str(json_out),
          "sample_id": sid,
          "count": len(samples),
          "counts": _summarize_decisions(samples),
      }

  class ReviewRequestHandler(http.server.SimpleHTTPRequestHandler):
    """Serves static workspace assets and review API endpoints."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
      super().__init__(*args, directory=str(ws_dir), **kwargs)

    def _send_json(self, status: int, data: dict[str, Any]) -> None:
      payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
      self.send_response(status)
      self.send_header("Content-Type", "application/json; charset=utf-8")
      self.send_header("Content-Length", str(len(payload)))
      self.send_header("Cache-Control", "no-store")
      self.end_headers()
      self.wfile.write(payload)

    def do_GET(self) -> None:  # pylint: disable=invalid-name
      route = self.path.split("?", 1)[0]
      if route == "/api/review-state":
        with review_io_lock:
          state = _read_review_state_from_disk(ws_dir)
        mask_counts = _scan_mask_polygon_counts(ws_dir)
        self._send_json(
            200,
            {
                "ok": True,
                "review": state,
                "counts": _summarize_decisions(state.get("samples") or []),
                "mask_counts": mask_counts,
            },
        )
        return

      if route == "/api/config":
        aux_layers = discover_auxiliary_layers(cfg)
        self._send_json(
            200,
            {
                "ok": True,
                "workspace_id": cfg.workspace_id,
                "workspace_dir": str(ws_dir),
                "link_mode": cfg.link_mode,
                "organization": cfg.organization,
                "aux_dir": str(cfg.aux_dir) if cfg.aux_dir else "",
                "auxiliary_layers": aux_layers,
                "goals": cfg.goals,
                "basemap": cfg.basemap.to_dict(),
                "qgis": cfg.qgis.to_dict(),
                "runs": [str(r) for r in cfg.runs],
            },
        )
        return
      super().do_GET()

    def do_POST(self) -> None:  # pylint: disable=invalid-name
      route = self.path.split("?", 1)[0]
      length = int(self.headers.get("Content-Length", "0"))
      body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"

      if route == "/api/review-sample":
        try:
          payload = json.loads(body)
          sample_entry = payload.get("sample")
          if not isinstance(sample_entry, dict):
            raise ValueError("Field 'sample' must be an object.")
          res = _upsert_single_sample(
              sample_entry,
              review_meta=payload.get("review_meta") if isinstance(payload.get("review_meta"), dict) else None,
          )
          self._send_json(200, {"ok": True, **res})
        except Exception as exc:  # pylint: disable=broad-except
          self._send_json(400, {"ok": False, "error": str(exc)})
        return

      if route == "/save-review":
        payload = json.loads(body)
        explicitly_mod = {
            str(x) for x in (payload.get("explicitly_modified") or []) if str(x).strip()
        }
        res = _persist_merged_review(
            payload,
            explicitly_modified=explicitly_mod,
            allow_revert_to_pending=bool(payload.get("allow_revert_to_pending", False)),
        )
        self._send_json(200, {"ok": True, **res})
        return

      if route == "/open-qgis":
        payload = json.loads(body)
        res = launch_aoi_in_qgis(
            cfg=cfg,
            sample_id=str(payload.get("sample_id") or ""),
            aoi_folder=str(payload.get("aoi_folder") or ""),
            attempt_id=str(payload.get("attempt_id") or ""),
        )
        status = int(res.pop("status", 200 if res.get("ok") else 500))
        self._send_json(status, res)
        return

      if route == "/copy-pair-mask":
        payload = json.loads(body)
        res = copy_pair_mining_mask(
            ws_dir,
            source_aoi_folder=str(payload.get("source_aoi_folder") or ""),
            target_aoi_folder=str(payload.get("target_aoi_folder") or ""),
            overwrite=bool(payload.get("overwrite", False)),
        )
        status = int(res.pop("status", 200 if res.get("ok") else 500))
        self._send_json(status, res)
        return

      if route == "/api/config":
        payload = json.loads(body)
        if "aux_dir" in payload:
          raw_aux = str(payload.get("aux_dir") or "").strip()
          if raw_aux:
            cand = Path(raw_aux).expanduser()
            if not cand.is_absolute():
              cand = (ws_dir / cand).resolve()
            else:
              cand = cand.resolve()
            if not cand.is_dir():
              self._send_json(400, {"ok": False, "error": f"Auxiliary directory not found: {cand}"})
              return
            cfg.aux_dir = cand
            # Re-resolve relative auxiliary layers against the new aux_dir if needed.
            for layer in cfg.auxiliary_layers:
              candidate_file = cand / layer.path.name
              if candidate_file.is_file():
                layer.path = candidate_file.resolve()
          else:
            cfg.aux_dir = None
        if "basemap_enabled" in payload:
          cfg.basemap.enabled = bool(payload["basemap_enabled"])
        if "qgis_bin" in payload:
          cfg.qgis.qgis_bin = str(payload["qgis_bin"]).strip() or None
        if "goals" in payload:
          raw_g = payload["goals"]
          if raw_g is None:
            cfg.goals = None
          elif isinstance(raw_g, dict):
            parsed_g: dict[str, dict[str, dict[str, int]]] = {}
            for sk, sv in raw_g.items():
              if not isinstance(sv, dict):
                continue
              parsed_g[str(sk).lower()] = {}
              for spk, cv in sv.items():
                if not isinstance(cv, dict):
                  continue
                parsed_g[str(sk).lower()][str(spk).lower()] = {
                    "pos": max(0, int(cv.get("pos", 0))),
                    "neg": max(0, int(cv.get("neg", 0))),
                }
            cfg.goals = parsed_g
        if ws_cfg_path.parent.is_dir():
          ws_cfg_path.write_text(
              json.dumps(cfg.to_workspace_json(), indent=2, ensure_ascii=False) + "\n",
              encoding="utf-8",
          )
        self._send_json(
            200,
            {
                "ok": True,
                "aux_dir": str(cfg.aux_dir) if cfg.aux_dir else "",
                "auxiliary_layers": discover_auxiliary_layers(cfg),
                "goals": cfg.goals,
                "basemap": cfg.basemap.to_dict(),
            },
        )
        return

      self.send_error(404)

  return ReviewRequestHandler


def serve_review_workspace(
    cfg: ReviewConfig,
    *,
    host: str | None = None,
    port: int | None = None,
) -> None:
  """Starts the blocking local HTTP server for `cfg.workspace_dir`."""
  bind_host = host or cfg.host or "127.0.0.1"
  bind_port = int(port if port is not None else cfg.port)
  handler_cls = make_review_handler(cfg)
  aux_layers = discover_auxiliary_layers(cfg)
  print(f"[geo-tools/review] Workspace: {cfg.workspace_dir}")
  print(f"[geo-tools/review] Aux dir:   {cfg.aux_dir or '(none)'} ({len(aux_layers)} active layer(s))")
  print(f"[geo-tools/review] Open URL:  http://{bind_host}:{bind_port}/review_app.html")
  print("Press Ctrl+C to stop.")
  server = http.server.ThreadingHTTPServer((bind_host, bind_port), handler_cls)
  try:
    server.serve_forever()
  except KeyboardInterrupt:
    print("\n[geo-tools/review] Stopped.")
  finally:
    server.server_close()


def load_config_for_workspace(
    *,
    config_path: Path | None = None,
    workspace_dir: Path | None = None,
    aux_dir_override: Path | None = None,
) -> ReviewConfig:
  """Resolves `ReviewConfig` from explicit YAML/JSON or `<workspace>/workspace_config.json`."""
  if config_path is not None:
    cfg = load_review_config(config_path)
  elif workspace_dir is not None:
    ws = workspace_dir.expanduser().resolve()
    ws_cfg = ws / "workspace_config.json"
    if ws_cfg.is_file():
      cfg = load_review_config(ws_cfg)
    else:
      cfg = ReviewConfig(workspace_dir=ws, workspace_id=ws.name)
  else:
    raise ValueError("Provide either --config or --workspace.")

  if aux_dir_override is not None:
    new_aux = aux_dir_override.expanduser().resolve()
    cfg.aux_dir = new_aux
    for layer in cfg.auxiliary_layers:
      cand = new_aux / layer.path.name
      if cand.is_file():
        layer.path = cand.resolve()
  return cfg
