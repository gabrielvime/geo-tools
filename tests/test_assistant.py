"""Unit and end-to-end tests for the Docker-ready multi-provider AI Assistant."""

from __future__ import annotations

import http.server
import io
import json
import threading
import urllib.request
from pathlib import Path
from typing import Any

import numpy as np
import rasterio
from PIL import Image

from assistant.agent import AssistantAgent
from assistant.llm_client import call_llm_provider
from assistant.providers import CredentialStore, audit_provider_auth, mask_api_key
from assistant.server import make_assistant_handler
from assistant.tools import GeoToolsBridgeClient
from hub.config import StudioConfig
from hub.tool_bridge import StudioToolExecutor


class _FakeHttpResp:
  def __init__(self, status_code: int = 200, json_data: Any = None, content: bytes = b"") -> None:
    self.status_code = status_code
    self._json = json_data
    self.content = content or (
        json.dumps(json_data).encode("utf-8") if json_data is not None else b""
    )
    self.text = self.content.decode("utf-8", errors="ignore")

  def raise_for_status(self) -> None:
    if self.status_code >= 400:
      raise RuntimeError(f"HTTP {self.status_code}")

  def json(self) -> Any:
    return self._json

  def iter_content(self, chunk_size: int = 8192):
    for i in range(0, len(self.content), chunk_size):
      yield self.content[i : i + chunk_size]


def test_credential_store_masking_and_live_auth_audit(tmp_path: Path, monkeypatch) -> None:
  cred_file = tmp_path / "creds.json"
  store = CredentialStore(cred_file)
  for env_k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
    monkeypatch.delenv(env_k, raising=False)

  assert mask_api_key("AIzaSyTestSecretKey9876") == "AIza...9876"

  # 1. Missing key audit returns clear missing_key status.
  res_missing = audit_provider_auth("gemini", store=store)
  assert res_missing["authenticated"] is False
  assert res_missing["status"] == "missing_key"

  # 2. Save key and verify public state never leaks plaintext secret.
  pub = store.save_provider_credentials(
      "gemini", api_key="AIzaSyTestSecretKey9876", model="gemini-2.5-flash"
  )
  assert pub["configured"] is True
  assert pub["api_key_masked"] == "AIza...9876"
  assert "AIzaSyTestSecretKey9876" not in json.dumps(store.list_public_providers())

  # 3. Live audit across 200 OK, 401 Invalid Key, and 429 Quota/Billing.
  class _AuditSession:
    def __init__(self, code: int, payload: dict[str, Any]) -> None:
      self.code = code
      self.payload = payload

    def get(self, url, **kwargs):
      return _FakeHttpResp(self.code, self.payload)

    def post(self, url, **kwargs):
      return _FakeHttpResp(self.code, self.payload)

  ok_res = audit_provider_auth(
      "gemini",
      store=store,
      session=_AuditSession(200, {"models": [{"name": "models/gemini-2.5-flash"}]}),  # type: ignore[arg-type]
  )
  assert ok_res["authenticated"] is True
  assert ok_res["status"] == "authenticated"
  assert "gemini-2.5-flash" in ok_res["available_models"]

  bad_res = audit_provider_auth(
      "openai",
      store=store,
      api_key_override="wrong_prefix_key",
      session=_AuditSession(401, {"error": {"message": "Invalid API key"}}),  # type: ignore[arg-type]
  )
  assert bad_res["authenticated"] is False
  assert bad_res["status"] == "invalid_key"
  assert len(bad_res["warnings"]) == 1  # Prefix mismatch warning!

  quota_res = audit_provider_auth(
      "claude",
      store=store,
      api_key_override="sk-ant-validprefix",
      session=_AuditSession(429, {"error": {"message": "Rate limit"}}),  # type: ignore[arg-type]
  )
  assert quota_res["authenticated"] is False
  assert quota_res["status"] == "quota_or_billing"


def test_multi_protocol_llm_tool_parsing() -> None:
  class _ProtoSession:
    def post(self, url, **kwargs):
      if "generativelanguage.googleapis.com" in url:
        return _FakeHttpResp(
            200,
            {
                "candidates": [{
                    "content": {
                        "parts": [{"functionCall": {"name": "mapbiomas_monitor_stats", "args": {"filters": {"mend": "Sim"}}}}]
                    }
                }]
            },
        )
      if "api.anthropic.com" in url:
        return _FakeHttpResp(
            200,
            {
                "content": [{
                    "type": "tool_use",
                    "id": "toolu_1",
                    "name": "review_get_summary",
                    "input": {},
                }]
            },
        )
      if "api.perplexity.ai" in url:
        return _FakeHttpResp(
            200,
            {
                "choices": [{
                    "message": {
                        "content": 'Checking stats...\n```tool_call\n{"name": "mapbiomas_monitor_stats", "arguments": {"filters": {"mend": "Sim"}}}\n```'
                    }
                }]
            },
        )
      return _FakeHttpResp(
          200,
          {
              "choices": [{
                  "message": {
                      "content": "",
                      "tool_calls": [{
                          "id": "call_oai_1",
                          "type": "function",
                          "function": {
                              "name": "acquisition_list_presets",
                              "arguments": "{}",
                          },
                      }],
                  }
              }]
          },
      )

  sess = _ProtoSession()
  r_gem = call_llm_provider(
      provider_id="gemini",
      api_key="AIzaTest",
      model="gemini-2.5-flash",
      base_url="https://generativelanguage.googleapis.com/v1beta",
      system_prompt="sys",
      messages=[{"role": "user", "content": "hi"}],
      tool_schemas=[{"name": "mapbiomas_monitor_stats", "description": "d", "parameters": {"type": "object", "properties": {}}}],
      session=sess,  # type: ignore[arg-type]
  )
  assert r_gem.tool_calls[0].name == "mapbiomas_monitor_stats"
  assert r_gem.tool_calls[0].arguments == {"filters": {"mend": "Sim"}}

  r_claude = call_llm_provider(
      provider_id="claude",
      api_key="sk-ant-test",
      model="claude-sonnet-4-20250514",
      base_url="https://api.anthropic.com/v1",
      system_prompt="sys",
      messages=[{"role": "user", "content": "hi"}],
      tool_schemas=[{"name": "review_get_summary", "description": "d", "parameters": {"type": "object", "properties": {}}}],
      session=sess,  # type: ignore[arg-type]
  )
  assert r_claude.tool_calls[0].name == "review_get_summary"

  r_pplx = call_llm_provider(
      provider_id="perplexity",
      api_key="pplx-test",
      model="sonar",
      base_url="https://api.perplexity.ai",
      system_prompt="sys",
      messages=[{"role": "user", "content": "hi"}],
      tool_schemas=[{"name": "mapbiomas_monitor_stats", "description": "d", "parameters": {"type": "object", "properties": {}}}],
      session=sess,  # type: ignore[arg-type]
  )
  assert r_pplx.tool_calls[0].name == "mapbiomas_monitor_stats"

  r_ds = call_llm_provider(
      provider_id="deepseek",
      api_key="sk-test",
      model="deepseek-chat",
      base_url="https://api.deepseek.com/v1",
      system_prompt="sys",
      messages=[{"role": "user", "content": "hi"}],
      tool_schemas=[{"name": "acquisition_list_presets", "description": "d", "parameters": {"type": "object", "properties": {}}}],
      session=sess,  # type: ignore[arg-type]
  )
  assert r_ds.tool_calls[0].name == "acquisition_list_presets"


def test_end_to_end_mend_512px_workflow_across_all_three_modules(
    tmp_path: Path, monkeypatch
) -> None:
  """Verifies: 'procure processos com MEND no mapbiomas e baixe aois em 512px' end-to-end."""
  # 1. Mock external MapBiomas WFS/REST and XYZ tile downloads so test is 100% offline.
  mend_geojson = json.dumps({
      "type": "FeatureCollection",
      "features": [
          {
              "type": "Feature",
              "properties": {"id": 101, "processo": "850101/2024", "mend": True, "uf": "PA", "substancia": "OURO"},
              "geometry": {
                  "type": "Polygon",
                  "coordinates": [[
                      [-56.010, -5.010], [-56.005, -5.010],
                      [-56.005, -5.005], [-56.010, -5.005], [-56.010, -5.010],
                  ]],
              },
          },
          {
              "type": "Feature",
              "properties": {"id": 102, "processo": "850102/2024", "mend": True, "uf": "PA", "substancia": "OURO"},
              "geometry": {
                  "type": "Polygon",
                  "coordinates": [[
                      [-55.510, -5.510], [-55.505, -5.510],
                      [-55.505, -5.505], [-55.510, -5.505], [-55.510, -5.510],
                  ]],
              },
          },
      ],
  }).encode("utf-8")

  def _fake_mapbiomas_req(self, method, url, **kwargs):
    if "geoserver" in url:
      assert "mend = TRUE" in (kwargs.get("params") or {}).get("CQL_FILTER", "")
      return _FakeHttpResp(200, content=mend_geojson)
    if "/stats/" in url:
      assert (kwargs.get("json") or {}).get("mend") == "Sim"
      return _FakeHttpResp(200, {"count": 2, "updatedAt": "2026-12-12"})
    raise AssertionError(f"Unexpected MapBiomas URL: {url}")

  monkeypatch.setattr("inventory.mapbiomas.requests.Session.request", _fake_mapbiomas_req)

  # Mock XYZ HTTP tile fetches with a real 256x256 PNG so the entire real tile stitcher runs!
  png_buf = io.BytesIO()
  Image.new("RGB", (256, 256), color=(60, 140, 80)).save(png_buf, format="PNG")
  tile_bytes = png_buf.getvalue()

  class _TileResp:
    status_code = 200
    content = tile_bytes
    headers: dict[str, str] = {}

  monkeypatch.setattr("webtiles.client.requests.Session.get", lambda *a, **kw: _TileResp())

  # 2. Drive the 5-step tool chain through AssistantAgent with a scripted OpenAI LLM stub.
  scripted_turns = [
      # Step 1: Query MapBiomas stats for MEND=Sim
      {
          "tool_calls": [{
              "id": "c1",
              "type": "function",
              "function": {
                  "name": "mapbiomas_monitor_stats",
                  "arguments": json.dumps({"kind": "processes", "metric": "summary", "filters": {"mend": "Sim"}}),
              },
          }]
      },
      # Step 2: Download filtered MEND processes from Monitor WFS
      {
          "tool_calls": [{
              "id": "c2",
              "type": "function",
              "function": {
                  "name": "mapbiomas_monitor_download",
                  "arguments": json.dumps({
                      "layer": "mining_processes_filtered",
                      "output_format": "geojson",
                      "filename": "mend_processes.geojson",
                      "max_features": 10,
                      "process_filters": {"mend": "Sim"},
                  }),
              },
          }]
      },
      # Step 3: Build modular inventory from downloaded GeoJSON
      {
          "tool_calls": [{
              "id": "c3",
              "type": "function",
              "function": {
                  "name": "inventory_build",
                  "arguments": json.dumps({
                      "name": "mend_aois",
                      "sources": [{"path": "mapbiomas_downloads/mend_processes.geojson", "role": "positive"}],
                      "aoi_mode": "bounding_box",
                      "organization_mode": "single",
                      "sensors": ["google"],
                  }),
              },
          }]
      },
      # Step 4: Run 512px XYZ acquisition + build Review workspace
      {
          "tool_calls": [{
              "id": "c4",
              "type": "function",
              "function": {
                  "name": "acquisition_run",
                  "arguments": json.dumps({
                      "inventory_path": "inventories/mend_aois/inventory_manifest.parquet",
                      "preset": "google_satellite",
                      "size_px": 512,
                      "zoom": 15,
                      "pilot": True,
                      "pilot_limit": 2,
                      "workers": 1,
                      "build_review_workspace": True,
                  }),
              },
          }]
      },
      # Step 5: Final human-readable summary in Portuguese
      {
          "content": "Concluído! Encontrei 2 processos com MEND no MapBiomas, montei o inventário e baixei 2 AOIs em 512x512 px com workspace de revisão pronto."
      },
  ]
  turn_idx = {"i": 0}

  class _ScriptedLlmSession:
    def post(self, url, **kwargs):
      idx = turn_idx["i"]
      turn_idx["i"] += 1
      return _FakeHttpResp(200, {"choices": [{"message": scripted_turns[idx]}]})

  opened_review: list[Path] = []
  studio_cfg = StudioConfig(workspace_dir=tmp_path, project_name="MEND 512px Test")
  executor = StudioToolExecutor(
      studio_cfg=studio_cfg,
      set_review_workspace_cb=lambda p: opened_review.append(p),
  )
  store = CredentialStore(tmp_path / "creds.json")
  store.save_provider_credentials("openai", api_key="sk-test-key", model="gpt-4o-mini")

  agent = AssistantAgent(
      store=store,
      bridge=GeoToolsBridgeClient(local_executor=executor.execute),
      session=_ScriptedLlmSession(),  # type: ignore[arg-type]
  )

  # Also test via standalone assistant HTTP sidecar server!
  server = http.server.ThreadingHTTPServer(
      ("127.0.0.1", 0),
      make_assistant_handler(agent=agent, runtime_label="docker"),
  )
  port = server.server_address[1]
  thread = threading.Thread(target=server.serve_forever, daemon=True)
  thread.start()
  base = f"http://127.0.0.1:{port}"

  try:
    with urllib.request.urlopen(f"{base}/health") as r:
      h = json.loads(r.read().decode("utf-8"))
      assert h["ok"] is True and h["runtime"] == "docker"

    req = urllib.request.Request(
        f"{base}/api/assistant/chat",
        data=json.dumps({
            "message": "procure processos com MEND no mapbiomas e baixe aois em 512px",
            "provider_id": "openai",
            "project_name": "MEND 512px Test",
        }).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req) as r:
      res = json.loads(r.read().decode("utf-8"))

    assert res["ok"] is True
    assert [t["tool"] for t in res["tool_trace"]] == [
        "mapbiomas_monitor_stats",
        "mapbiomas_monitor_download",
        "inventory_build",
        "acquisition_run",
    ]
    assert all(t["ok"] for t in res["tool_trace"])

    # Verify real 512x512 GeoTIFFs and Review Hub HTML were created on disk!
    acq_res = res["tool_trace"][3]["result"]
    assert acq_res["succeeded"] == 2
    assert acq_res["size_px"] == 512
    run_dir = Path(acq_res["run_dir"])
    tifs = list((run_dir / "processed").rglob("*.tif"))
    assert len(tifs) == 2
    with rasterio.open(tifs[0]) as src:
      assert (src.width, src.height) == (512, 512)
    rev_ws = Path(acq_res["review_workspace_dir"])
    assert (rev_ws / "review_app.html").is_file()
    assert any(ev.get("type") == "review_workspace_ready" for ev in res["ui_events"])
  finally:
    server.shutdown()
    server.server_close()
