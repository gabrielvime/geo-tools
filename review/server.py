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
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from review.config import ReviewConfig, load_review_config
from review.qgis_launcher import discover_auxiliary_layers, launch_aoi_in_qgis
from review.schema import REVIEW_CSV_COLUMNS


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
  """Writes normalized review entries to `human_review.csv`."""
  path.parent.mkdir(parents=True, exist_ok=True)
  with path.open("w", newline="", encoding="utf-8") as handle:
    writer = csv.DictWriter(handle, fieldnames=REVIEW_CSV_COLUMNS)
    writer.writeheader()
    for entry in sample_reviews:
      row = dict(entry)
      if isinstance(row.get("tags"), list):
        row["tags"] = ";".join(row["tags"])
      writer.writerow({k: ("" if row.get(k) is None else row.get(k)) for k in REVIEW_CSV_COLUMNS})


def make_review_handler(cfg: ReviewConfig) -> type[http.server.SimpleHTTPRequestHandler]:
  """Builds a request handler bound to `cfg`."""
  ws_dir = cfg.workspace_dir.expanduser().resolve()
  ws_cfg_path = ws_dir / "workspace_config.json"

  class ReviewRequestHandler(http.server.SimpleHTTPRequestHandler):
    """Serves static workspace assets and review API endpoints."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
      super().__init__(*args, directory=str(ws_dir), **kwargs)

    def _send_json(self, status: int, data: dict[str, Any]) -> None:
      payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
      self.send_response(status)
      self.send_header("Content-Type", "application/json; charset=utf-8")
      self.send_header("Content-Length", str(len(payload)))
      self.end_headers()
      self.wfile.write(payload)

    def do_GET(self) -> None:  # pylint: disable=invalid-name
      if self.path == "/api/config":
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
      length = int(self.headers.get("Content-Length", "0"))
      body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"

      if self.path == "/save-review":
        payload = json.loads(body)
        json_out = ws_dir / "human_review.json"
        json_out.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        samples = payload.get("samples") or []
        write_review_csv(ws_dir / "human_review.csv", samples)
        self._send_json(200, {"ok": True, "saved": str(json_out), "count": len(samples)})
        return

      if self.path == "/open-qgis":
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

      if self.path == "/copy-pair-mask":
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

      if self.path == "/api/config":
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
