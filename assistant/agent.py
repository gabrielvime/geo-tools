"""Multi-step tool-calling AI Assistant agent for geo-tools Studio."""

from __future__ import annotations

import json
import threading
from typing import Any

import requests

from assistant.llm_client import call_llm_provider
from assistant.providers import EXTERNAL_PROVIDERS, CredentialStore
from assistant.tools import GEOTOOLS_TOOL_SCHEMAS, GeoToolsBridgeClient, truncate_tool_output

SYSTEM_PROMPT_TEMPLATE = """You are the geo-tools Studio AI Assistant — an expert geospatial remote-sensing engineer.
You have direct programmatic access to ALL geo-tools modules via tools:
1. MapBiomas Connectors:
   - Monitor da Mineração (GeoServer WFS `pto:geoserver_filtrada` + REST v2 stats) with all 12 official filters:
     `processosMinerariosHasMining` ("Com Sinais de Mineração" | "Sem Sinais de Mineração"),
     territorial IDs (`biomes`, `states`, `municipalities`, `conservationUnits`, `indigenousLands`),
     `miningPhases`, `illegalitySigns`, `temporalInconsistency`, `transbordamentoLavra`, `cfem`,
     `substances`, `mend` ("Sim" | "Não"), `guiaUtilizacao`, `min_year`, `max_year`, `search`.
   - Always call `mapbiomas_monitor_filter_options` first if the user names a Biome, State, Municipality, UC, TI, Phase, or Substance so you pass the exact official IDs/values.
2. Modular Inventory Builder (`inventory_get_statistics`, `inventory_inspect_file`, `inventory_build`):
   - Builds GeoPackages, Parquet/CSV manifests, and `inventory_main.json` from any downloaded or local shapefiles/GeoJSONs/rasters.
3. Unified Acquisition (`acquisition_list_presets`, `acquisition_run`):
   - Downloads STAC imagery (Sentinel-2, CBERS-4A, Landsat 8/9, Sentinel-1, DEM) OR XYZ web tiles (Google Satellite, Bing Aerial, OSM, Esri) at exact pixel dimensions (`size_px`, e.g. 512) or GSD (`gsd_m`), and can automatically generate a Review Hub workspace (`review_app.html`).
4. Visual Review & Annotation (`review_get_summary`, `review_open_workspace`):
   - Inspects live annotation progress and switches the Review tab to newly downloaded runs.
5. Dataset Consolidation (`consolidation_inspect`, `consolidation_run`, `consolidation_get_audit`):
   - Audits readiness, verifies masks and split leakage, packages final ML datasets, and reads consolidation audit reports.

Operational guidelines:
- Reply in the SAME language the user used (e.g. Portuguese if the user writes in Portuguese).
- For multi-step requests like "find processes with MEND on MapBiomas and download AOIs at 512px":
  1) Query `mapbiomas_monitor_stats` to see how many processes match.
  2) Call `mapbiomas_monitor_download` (with `layer="mining_processes_filtered"`, `process_filters={{"mend": "Sim"}}`, and a sensible `max_features` such as 20 unless the user specifies an exact count).
  3) Call `inventory_build` using the downloaded GeoJSON (e.g., `aoi_mode="bounding_box"`).
  4) Call `acquisition_run` with the built inventory path, `size_px=512`, `preset="google_satellite"` (unless the user asked for a specific satellite like Sentinel-2 or CBERS-4A), `pilot=true`, `pilot_limit=10` (unless user specified a count), and `build_review_workspace=true`.
  5) If a review workspace was built, call `review_open_workspace` or report the exact paths clearly!
- Be concise, accurate, and report real counts, file paths, and any errors honestly.

Active Studio Context:
- Project: {project_name}
- Active Module / Tab: {active_module} / {active_tab}
"""


class AssistantAgent:
  """Stateful multi-turn, multi-tool geospatial agent."""

  def __init__(
      self,
      *,
      store: CredentialStore | None = None,
      bridge: GeoToolsBridgeClient | None = None,
      max_steps: int = 10,
      session: requests.Session | None = None,
  ) -> None:
    self.store = store or CredentialStore()
    self.bridge = bridge or GeoToolsBridgeClient()
    self.max_steps = int(max_steps)
    self._http = session or requests.Session()
    self._lock = threading.Lock()
    self._sessions: dict[str, list[dict[str, Any]]] = {}

  def reset_session(self, session_id: str = "default") -> None:
    with self._lock:
      self._sessions.pop(session_id, None)

  def run_turn(
      self,
      *,
      message: str,
      provider_id: str | None = None,
      model_override: str | None = None,
      session_id: str = "default",
      project_name: str = "Untitled Project",
      active_module: str = "inventory",
      active_tab: str = "",
  ) -> dict[str, Any]:
    """Runs one user prompt through the LLM + geo-tools multi-step tool loop."""
    user_text = str(message or "").strip()
    if not user_text:
      return {"ok": False, "error": "Message cannot be empty."}

    pid = (provider_id or self.store.get_active_provider()).strip().lower()
    if pid not in EXTERNAL_PROVIDERS:
      return {
          "ok": False,
          "error": (
              f"Provider '{pid}' is not configured yet. Choose one of: "
              + ", ".join(EXTERNAL_PROVIDERS.keys())
          ),
      }

    creds = self.store.get_provider_credentials(pid)
    api_key = creds["api_key"]
    model = (model_override or "").strip() or creds["model"]
    base_url = creds["base_url"]
    spec = EXTERNAL_PROVIDERS[pid]

    if not api_key and pid != "custom":
      return {
          "ok": False,
          "needs_auth": True,
          "provider_id": pid,
          "error": (
              f"No API key configured for {spec.display_name}. Open 'Provider & Auth' in the "
              f"Assistant sidebar to configure your key and run Login Audit "
              f"(docs: {spec.docs_url})."
          ),
      }

    system_prompt = SYSTEM_PROMPT_TEMPLATE.format(
        project_name=project_name,
        active_module=active_module,
        active_tab=active_tab or "main",
    )

    with self._lock:
      history = list(self._sessions.get(session_id) or [])
    history.append({"role": "user", "content": user_text})

    tool_trace: list[dict[str, Any]] = []
    ui_events: list[dict[str, Any]] = []
    final_reply = ""

    for step_idx in range(1, self.max_steps + 1):
      try:
        resp = call_llm_provider(
            provider_id=pid,
            api_key=api_key,
            model=model,
            base_url=base_url,
            system_prompt=system_prompt,
            messages=history,
            tool_schemas=GEOTOOLS_TOOL_SCHEMAS,
            session=self._http,
        )
      except Exception as exc:  # pylint: disable=broad-except
        return {
            "ok": False,
            "provider_id": pid,
            "model": model,
            "tool_trace": tool_trace,
            "error": str(exc),
        }

      if not resp.tool_calls:
        final_reply = resp.text or "(No text response returned.)"
        history.append({"role": "assistant", "content": final_reply})
        break

      history.append({
          "role": "assistant",
          "content": resp.text,
          "tool_calls": [
              {"call_id": tc.call_id, "name": tc.name, "arguments": tc.arguments}
              for tc in resp.tool_calls
          ],
      })

      for tc in resp.tool_calls:
        result = self.bridge.execute(tc.name, tc.arguments)
        ok_flag = bool(result.get("ok", True))
        if isinstance(result.get("ui_event"), dict):
          ui_events.append(result["ui_event"])
        tool_trace.append({
            "step": step_idx,
            "tool": tc.name,
            "arguments": tc.arguments,
            "ok": ok_flag,
            "summary": _summarize_tool_result(tc.name, result),
            "result": result,
        })
        history.append({
            "role": "tool",
            "call_id": tc.call_id,
            "name": tc.name,
            "content": truncate_tool_output(result),
        })
    else:
      final_reply = (
          f"Reached maximum tool steps ({self.max_steps}). "
          f"Executed {len(tool_trace)} tool call(s); review the trace above for outputs."
      )
      history.append({"role": "assistant", "content": final_reply})

    # Keep bounded conversation history so context stays fast and clean.
    if len(history) > 40:
      history = history[-40:]
    with self._lock:
      self._sessions[session_id] = history

    return {
        "ok": True,
        "provider_id": pid,
        "model": model,
        "reply": final_reply,
        "tool_trace": tool_trace,
        "ui_events": ui_events,
    }


def _summarize_tool_result(tool_name: str, result: dict[str, Any]) -> str:
  """Builds a concise 1-line human summary for a tool trace badge."""
  if not result.get("ok", True):
    return f"Error: {str(result.get('error') or 'unknown')[:120]}"
  if tool_name == "mapbiomas_monitor_download" and isinstance(result.get("artifact"), dict):
    art = result["artifact"]
    return f"Downloaded {art.get('feature_count', '?')} features -> {art.get('local_path')}"
  if tool_name == "mapbiomas_monitor_stats":
    st = result.get("stats")
    if isinstance(st, dict) and "count" in st:
      return f"Count: {st['count']}"
    return f"Loaded stats ({type(st).__name__})"
  if tool_name == "inventory_build" and isinstance(result.get("report"), dict):
    rep = result["report"]
    return f"Built {rep.get('total_aois', '?')} AOIs -> {rep.get('output_dir')}"
  if tool_name == "acquisition_run":
    return (
        f"Acquired {result.get('succeeded', 0)}/{result.get('total_tasks', 0)} scenes "
        f"({result.get('size_px') or result.get('gsd_m')}) -> {result.get('run_dir')}"
    )
  if tool_name == "review_get_summary":
    return (
        f"Accepted: {result.get('accepted', 0)} · Rejected: {result.get('rejected', 0)} · "
        f"Pending: {result.get('pending', 0)}"
    )
  if tool_name == "mapbiomas_monitor_filter_options":
    return f"Found {len(result.get('items') or [])} option(s)"
  return json.dumps({k: v for k, v in result.items() if k != "ok"}, ensure_ascii=False)[:120]
