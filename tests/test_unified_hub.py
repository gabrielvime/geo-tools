"""Integration tests for the unified single-port geo-tools Studio Hub."""

from __future__ import annotations

import http.server
import json
import threading
import urllib.request
from pathlib import Path

from hub.config import StudioConfig, discover_review_workspaces
from hub.server import make_unified_hub_handler


def _create_dummy_review_workspace(root: Path) -> Path:
  ws = root / "runs" / "run_001" / "review_workspace"
  ws.mkdir(parents=True, exist_ok=True)
  (ws / "review_app.html").write_text(
      "<!DOCTYPE html><html><body><h1>Review App Unmodified</h1></body></html>",
      encoding="utf-8",
  )
  (ws / "workspace_config.json").write_text(
      json.dumps({"workspace_id": "run_001_review", "workspace_dir": str(ws)}),
      encoding="utf-8",
  )
  return ws


def test_unified_studio_hub_mounts_all_modules_and_persists_state(tmp_path: Path) -> None:
  review_ws = _create_dummy_review_workspace(tmp_path)
  discovered = discover_review_workspaces(tmp_path)
  assert str(review_ws.resolve()) in discovered

  cfg = StudioConfig(
      workspace_dir=tmp_path,
      project_name="Amazon Mining v1",
      review_workspace_dir=review_ws,
  )
  handler = make_unified_hub_handler(cfg)
  server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
  port = server.server_address[1]
  thread = threading.Thread(target=server.serve_forever, daemon=True)
  thread.start()
  base = f"http://127.0.0.1:{port}"

  def _get_text(path: str) -> str:
    with urllib.request.urlopen(f"{base}{path}") as r:
      assert r.status == 200
      return r.read().decode("utf-8")

  def _get_json(path: str) -> dict:
    return json.loads(_get_text(path))

  def _post_json(path: str, payload: dict) -> dict:
    req = urllib.request.Request(
        f"{base}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req) as r:
      assert r.status == 200
      return json.loads(r.read().decode("utf-8"))

  try:
    # 1. Unified shell HTML contains left nav, module top tabs, project name box, & assistant sidebar
    shell = _get_text("/")
    assert "projectNameInput" in shell
    assert "Inventory Builder" in shell
    assert "MapBiomas Connectors" in shell
    assert "Statistics &amp; Metadata" in shell
    assert "Acquisition Setup" in shell
    assert "Live Downloads" in shell
    assert "Previews &amp; Reports" in shell
    assert "Setup &amp; Packaging" in shell
    assert "Audit &amp; Verification" in shell
    assert "ML Export &amp; Reports" in shell
    assert 'id="frame-consolidation"' in shell
    assert "assistantSidebar" in shell

    # 2. Studio project state load & update persistence
    st = _get_json("/api/studio/state")
    assert st["ok"] is True
    assert st["project_name"] == "Amazon Mining v1"
    assert st["review_workspace_dir"] == str(review_ws.resolve())

    upd = _post_json("/api/studio/state", {"project_name": "Tapajos Gold 2026"})
    assert upd["ok"] is True and upd["project_name"] == "Tapajos Gold 2026"
    assert (tmp_path / "geotools_project.json").is_file()

    # 3. Embedded Inventory module routes work through `/modules/inventory/*`
    inv_html = _get_text("/modules/inventory/?embed=1&group=builder")
    assert "geo-tools Inventory Hub" in inv_html
    inv_presets = _get_json("/modules/inventory/api/presets")
    assert inv_presets["ok"] is True
    mb_cat = _get_json("/modules/inventory/api/mapbiomas/catalog")
    assert mb_cat["ok"] is True and len(mb_cat["monitor_layers"]) >= 10

    # 4. Embedded Acquisition module routes work through `/modules/acquisition/*`
    acq_html = _get_text("/modules/acquisition/?embed=1&group=main")
    assert "geo-tools Acquisition Hub" in acq_html
    acq_presets = _get_json("/modules/acquisition/api/presets")
    assert acq_presets["ok"] is True and len(acq_presets["presets"]) >= 14
    acq_status = _get_json("/modules/acquisition/api/run/status")
    assert acq_status["ok"] is True and acq_status["status"] == "idle"

    # 5. Embedded Review module serves unmodified HTML & root API routes (`/api/config`, `/save-review`)
    rev_html = _get_text("/modules/review/review_app.html")
    assert "Review App Unmodified" in rev_html
    rev_cfg = _get_json("/api/config")
    assert rev_cfg["ok"] is True and rev_cfg["workspace_id"] == "run_001_review"
    saved_rev = _post_json(
        "/save-review",
        {"samples": [{"sample_id": "S2_AOI_001", "decision": "ACCEPT"}]},
    )
    assert saved_rev["ok"] is True and saved_rev["count"] == 1
    assert (review_ws / "human_review.json").is_file()
    assert (review_ws / "human_review.csv").is_file()

    # 5b. Embedded Consolidation module routes work through `/modules/consolidation/*`
    cons_html = _get_text("/modules/consolidation/?embed=1&group=setup")
    assert "geo-tools Dataset Consolidation Hub" in cons_html
    cons_defaults = _get_json("/modules/consolidation/api/defaults")
    assert cons_defaults["ok"] is True
    assert cons_defaults["initial_config"]["dataset_name"] == "Tapajos Gold 2026"
    cons_status = _get_json("/modules/consolidation/api/run/status")
    assert cons_status["ok"] is True and cons_status["status"] == "idle"

    # 6. Assistant provider catalog and host tool-bridge endpoints respond cleanly
    prov = _get_json("/api/assistant/providers")
    assert prov["ok"] is True
    prov_ids = {p["provider_id"] for p in prov["providers"]}
    assert {"gemini", "openai", "claude", "deepseek", "perplexity"} <= prov_ids

    tool_res = _post_json(
        "/api/studio/tools/execute",
        {"tool": "acquisition_list_presets", "arguments": {}},
    )
    assert tool_res["ok"] is True and tool_res["count"] >= 14
  finally:
    server.shutdown()
    server.server_close()


def test_geotools_local_config_and_host_qgis_launcher_isolation(
    tmp_path: Path, monkeypatch
) -> None:
  from hub.settings import (
      AssistantRuntimeConfig,
      GeoToolsConfig,
      QgisRuntimeConfig,
      load_geotools_config,
      save_geotools_config,
  )
  from review.config import ReviewConfig
  from review.qgis_launcher import build_qgis_subprocess_env, find_qgis_executable

  # 1. Local geotools_config.yaml round-trip & relative path resolution.
  cfg_path = tmp_path / "geotools_config.yaml"
  fake_host_qgis = tmp_path / "qgis"
  fake_host_qgis.write_text("#!/bin/sh\necho QGIS\n", encoding="utf-8")

  cfg = GeoToolsConfig(
      project_name="Mining Studio",
      workspace_dir="../dataset",
      port=8765,
      consolidation_config="consolidation_config.yaml",
      qgis=QgisRuntimeConfig(qgis_bin=str(fake_host_qgis)),
      assistant=AssistantRuntimeConfig(enabled=False, endpoint="http://127.0.0.1:8769"),
  )
  save_geotools_config(cfg, cfg_path)
  reloaded = load_geotools_config(cfg_path)
  assert reloaded.project_name == "Mining Studio"
  assert reloaded.port == 8765
  assert reloaded.consolidation_config == "consolidation_config.yaml"
  assert reloaded.resolve_path(reloaded.workspace_dir) == (tmp_path / "../dataset").resolve()
  assert reloaded.qgis.resolved_qgis_bin == str(fake_host_qgis)
  assert reloaded.assistant.docker_service == "assistant"

  # 2. find_qgis_executable resolves explicit qgis_bin cleanly.
  rev_cfg = ReviewConfig(workspace_dir=tmp_path)
  rev_cfg.qgis.qgis_bin = str(fake_host_qgis)
  assert find_qgis_executable(rev_cfg) == str(fake_host_qgis)

  # 3. Launching a host QGIS wrapper strips geo-tools' local .venv / Conda vars while
  #    preserving the user's real writable HOME so installed QGIS plugins load natively.
  fake_home = tmp_path / "user_home"
  fake_home.mkdir()
  sub_env = build_qgis_subprocess_env(
      str(fake_host_qgis),
      base_env={
          "PATH": f"{tmp_path / '.venv' / 'bin'}:/usr/local/bin:/usr/bin:/bin",
          "VIRTUAL_ENV": str(tmp_path / ".venv"),
          "CONDA_PREFIX": str(tmp_path / ".venv"),
          "CONDA_DEFAULT_ENV": "geo-tools",
          "PYTHONHOME": str(tmp_path / ".venv"),
          "PYTHONPATH": "/app",
          "PROJ_LIB": "/wrong/proj",
          "GDAL_DATA": "/wrong/gdal",
          "HOME": str(fake_home),
      },
  )
  assert "PYTHONHOME" not in sub_env
  assert "PYTHONPATH" not in sub_env
  assert "VIRTUAL_ENV" not in sub_env
  assert "CONDA_PREFIX" not in sub_env
  assert "PROJ_LIB" not in sub_env
  assert "GDAL_DATA" not in sub_env
  assert str(tmp_path / ".venv" / "bin") not in sub_env["PATH"].split(":")
  assert sub_env["HOME"] == str(fake_home)
