"""Dark-theme English HTML/CSS/JS renderer for the geo-tools review workspace."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from review.schema import (
    CLASS_REVIEW_OPTIONS,
    REJECTION_REASONS,
    REVIEW_CONFIDENCE_OPTIONS,
    REVIEW_TAGS,
    TARGET_VISIBILITY_OPTIONS,
)


def write_review_html(
    path: Path,
    workspace_id: str,
    ui_items: list[dict[str, Any]],
    review_meta: dict[str, Any],
    *,
    workspace_info: dict[str, Any] | None = None,
) -> None:
  """Generates standalone `review_app.html` with Dark Theme, zoom lightbox, and QGIS button."""
  data_json = json.dumps(
      {
          "run_id": workspace_id,
          "workspace_info": workspace_info or {},
          "review_meta": review_meta,
          "cloud_status_options": [
              "clear",
              "haze_smoke",
              "cloudy",
              "cloud_covered",
              "undetermined",
          ],
          "reasons": list(REJECTION_REASONS),
          "target_visibility_options": list(TARGET_VISIBILITY_OPTIONS),
          "class_review_options": list(CLASS_REVIEW_OPTIONS),
          "confidence_options": list(REVIEW_CONFIDENCE_OPTIONS),
          "tags": list(REVIEW_TAGS),
          "items": ui_items,
      },
      ensure_ascii=False,
      allow_nan=False,
  )
  html = f"""<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>geo-tools Review — {workspace_id}</title>
<style>
  :root,
  html[data-theme="dark"] {{
    color-scheme: dark;
    --bg: #0b1120;
    --surface: #131c2e;
    --surface-2: #1a263d;
    --input-bg: #0e1626;
    --input-disabled: #161f30;
    --ink: #e2e8f0;
    --muted: #94a3b8;
    --border: #26354d;
    --border-strong: #384d6e;
    --header-bg: #070c17;
    --toolbar-bg: #101829;
    --accent: #3b82f6;
    --accent-hover: #2563eb;
    --ok: #22c55e;
    --ok-bg: #0d2219;
    --ok-pill: #133524;
    --ok-ink: #86efac;
    --danger: #ef4444;
    --danger-bg: #261217;
    --danger-pill: #3f1820;
    --danger-ink: #fca5a5;
    --warn: #f59e0b;
    --warn-pill: #3b2a0e;
    --warn-ink: #fcd34d;
    --sky: #38bdf8;
    --sky-pill: #0f2c42;
    --sky-ink: #7dd3fc;
    --purple-pill: #2c1d45;
    --purple-ink: #d8b4fe;
    --badge-bg: #1e293b;
    --badge-ink: #cbd5e1;
    --prev-cap-bg: #0f172a;
    --prev-cap-ink: #cbd5e1;
    --code-bg: #0d1524;
    --shadow: 0 2px 10px rgba(0, 0, 0, 0.35);
  }}
  html[data-theme="light"] {{
    color-scheme: light;
    --bg: #f1f5f9;
    --surface: #ffffff;
    --surface-2: #f8fafc;
    --input-bg: #ffffff;
    --input-disabled: #e2e8f0;
    --ink: #0f172a;
    --muted: #475569;
    --border: #cbd5e1;
    --border-strong: #94a3b8;
    --header-bg: #0f172a;
    --toolbar-bg: #ffffff;
    --accent: #2563eb;
    --accent-hover: #1d4ed8;
    --ok: #16a34a;
    --ok-bg: #f0fdf4;
    --ok-pill: #dcfce7;
    --ok-ink: #166534;
    --danger: #dc2626;
    --danger-bg: #fef2f2;
    --danger-pill: #fee2e2;
    --danger-ink: #991b1b;
    --warn: #d97706;
    --warn-pill: #fef3c7;
    --warn-ink: #92400e;
    --sky: #0284c7;
    --sky-pill: #e0f2fe;
    --sky-ink: #075985;
    --purple-pill: #f3e8ff;
    --purple-ink: #6b21a8;
    --badge-bg: #e2e8f0;
    --badge-ink: #334155;
    --prev-cap-bg: #f8fafc;
    --prev-cap-ink: #334155;
    --code-bg: #f1f5f9;
    --shadow: 0 1px 3px rgba(15, 23, 42, 0.08);
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: Inter, system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
    background: var(--bg);
    color: var(--ink);
    transition: background-color 0.15s ease, color 0.15s ease;
  }}
  header {{
    position: sticky;
    top: 0;
    z-index: 30;
    background: var(--header-bg);
    color: #f8fafc;
    padding: 12px 20px;
    border-bottom: 1px solid var(--border);
  }}
  .header-row {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }}
  .header-left {{
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
  }}
  .title {{ font-size: 16px; font-weight: 700; letter-spacing: -0.01em; }}
  .title code {{
    background: rgba(148, 163, 184, 0.18);
    padding: 2px 7px;
    border-radius: 5px;
    font-size: 13px;
    color: #93c5fd;
  }}
  .stats {{ display: flex; flex-wrap: wrap; gap: 6px; font-size: 12px; align-items: center; }}
  .pill {{
    padding: 3px 10px;
    border-radius: 999px;
    background: #1e293b;
    color: #e2e8f0;
    font-weight: 600;
    border: 1px solid #334155;
  }}
  .pill.ok {{ background: #14532d; border-color: #16a34a; color: #bbf7d0; }}
  .pill.bad {{ background: #7f1d1d; border-color: #ef4444; color: #fecaca; }}
  .pill.sky {{ background: #0c4a6e; border-color: #0ea5e9; color: #bae6fd; }}
  .pill.warn {{ background: #78350f; border-color: #f59e0b; color: #fde68a; }}
  .theme-btn {{
    background: #1e293b;
    color: #f8fafc;
    border: 1px solid #475569;
    padding: 5px 11px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
  }}
  .theme-btn:hover {{ background: #334155; }}
  .toolbar {{
    background: var(--toolbar-bg);
    padding: 10px 20px;
    border-bottom: 1px solid var(--border);
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
  }}
  .toolbar input, .toolbar select {{
    padding: 6px 9px;
    border: 1px solid var(--border);
    border-radius: 6px;
    font-size: 13px;
    background: var(--input-bg);
    color: var(--ink);
  }}
  .toolbar input::placeholder {{ color: var(--muted); }}
  button {{
    cursor: pointer;
    padding: 6px 12px;
    border-radius: 6px;
    border: 1px solid var(--border);
    background: var(--surface-2);
    color: var(--ink);
    font-size: 13px;
    font-weight: 600;
    transition: background-color 0.12s ease, border-color 0.12s ease;
  }}
  button:hover:not(:disabled) {{ border-color: var(--border-strong); }}
  button:disabled {{ opacity: 0.45; cursor: not-allowed; }}
  button.primary {{ background: var(--accent); color: #fff; border-color: var(--accent); }}
  button.primary:hover:not(:disabled) {{ background: var(--accent-hover); }}
  button.success {{ background: #16a34a; color: #fff; border-color: #16a34a; }}
  button.success:hover:not(:disabled) {{ background: #15803d; }}
  button.qgis-btn {{ background: #0f766e; color: #f0fdfa; border-color: #14b8a6; white-space: nowrap; }}
  button.qgis-btn:hover:not(:disabled) {{ background: #0d9488; border-color: #2dd4bf; }}
  button.pair-copy-btn {{ background: #4c1d95; color: #f3e8ff; border-color: #8b5cf6; white-space: nowrap; }}
  button.pair-copy-btn:hover:not(:disabled) {{ background: #5b21b6; border-color: #a78bfa; }}
  .progress-strip {{
    background: var(--bg);
    border-bottom: 1px solid var(--border);
    padding: 10px 20px;
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(310px, 1fr));
    gap: 12px;
    font-size: 12px;
  }}
  .sensor-box {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 10px 12px;
    display: flex;
    flex-direction: column;
    gap: 7px;
    box-shadow: var(--shadow);
  }}
  .sensor-box.s2 {{ border-top: 3px solid var(--ok); }}
  .sensor-box.cb {{ border-top: 3px solid var(--sky); }}
  .sensor-box.summary {{ border-top: 3px solid #a855f7; justify-content: space-between; }}
  .sensor-box-head {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
  }}
  .sensor-box-title {{ font-size: 13.5px; font-weight: 700; color: var(--ink); }}
  .sensor-box-meta {{ font-size: 11.5px; color: var(--muted); font-family: ui-monospace, SFMono-Regular, monospace; }}
  .prog-bar-wrap {{
    width: 100%;
    height: 7px;
    background: var(--code-bg);
    border: 1px solid var(--border);
    border-radius: 999px;
    overflow: hidden;
  }}
  .prog-bar-fill {{
    height: 100%;
    background: linear-gradient(90deg, #16a34a, #22c55e, #38bdf8);
    width: 0%;
    transition: width 0.25s ease;
  }}
  .cnt-table {{
    width: 100%;
    border-collapse: collapse;
    font-family: ui-monospace, SFMono-Regular, monospace;
    font-size: 11.5px;
  }}
  .cnt-table th, .cnt-table td {{
    border: 1px solid var(--border);
    padding: 4px 7px;
    text-align: center;
  }}
  .cnt-table th {{
    background: var(--surface-2);
    color: var(--muted);
    font-weight: 700;
    font-family: inherit;
  }}
  .cnt-table td.row-lbl {{
    text-align: left;
    font-weight: 700;
    color: var(--muted);
    background: var(--surface-2);
    width: 58px;
  }}
  .cnt-table td.cell-click {{ cursor: pointer; transition: background-color 0.12s ease; }}
  .cnt-table td.cell-click:hover {{ background: var(--surface-2); }}
  .cnt-table td.cell-done {{ background: var(--ok-pill); color: var(--ok-ink); font-weight: 700; }}
  .cnt-table td.cell-short {{ background: var(--danger-pill); color: var(--danger-ink); }}
  .cnt-sub {{ font-size: 10px; color: var(--muted); display: block; }}
  .summary-lines {{ display: flex; flex-direction: column; gap: 5px; font-size: 12px; color: var(--muted); }}
  .summary-lines b {{ color: var(--ink); font-family: ui-monospace, SFMono-Regular, monospace; }}
  .summary-actions {{ display: flex; flex-wrap: wrap; gap: 6px; margin-top: 4px; }}
  .cfg-goals-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 10px; }}
  .cfg-goal-input {{
    width: 62px;
    padding: 3px 5px;
    border: 1px solid var(--border);
    border-radius: 5px;
    background: var(--input-bg);
    color: var(--ink);
    font-size: 12px;
    font-family: ui-monospace, SFMono-Regular, monospace;
    text-align: center;
  }}
  .pager {{
    max-width: 1560px;
    margin: 12px auto 0;
    padding: 0 16px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    font-size: 13px;
    color: var(--muted);
  }}
  .pager-controls {{ display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }}
  .pager select {{
    padding: 5px 8px;
    border: 1px solid var(--border);
    border-radius: 6px;
    background: var(--input-bg);
    color: var(--ink);
    font-size: 13px;
  }}
  main {{
    max-width: 1560px;
    margin: 12px auto 0;
    padding: 0 16px 32px;
    display: flex;
    flex-direction: column;
    gap: 16px;
  }}
  .card {{
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 16px;
    box-shadow: var(--shadow);
  }}
  .card.rejected {{ border-left: 6px solid var(--danger); background: var(--danger-bg); }}
  .card.accepted {{ border-left: 6px solid var(--ok); background: var(--ok-bg); }}
  .card-head {{
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: baseline;
    gap: 8px;
    margin-bottom: 12px;
    border-bottom: 1px solid var(--border);
    padding-bottom: 8px;
  }}
  .sid {{ font-size: 15px; font-weight: 700; font-family: ui-monospace, SFMono-Regular, monospace; }}
  .stac-sub {{ font-weight: 400; color: var(--muted); font-size: 12px; }}
  .badges {{ display: flex; flex-wrap: wrap; gap: 6px; font-size: 12px; }}
  .badge {{
    padding: 2px 8px;
    border-radius: 5px;
    background: var(--badge-bg);
    color: var(--badge-ink);
    font-weight: 600;
  }}
  .badge.cbers {{ background: var(--sky-pill); color: var(--sky-ink); }}
  .badge.sentinel {{ background: var(--ok-pill); color: var(--ok-ink); }}
  .badge.google {{ background: var(--warn-pill); color: var(--warn-ink); }}
  .badge.bing {{ background: var(--purple-pill); color: var(--purple-ink); }}
  .badge.osm {{ background: var(--ok-pill); color: var(--ok-ink); }}
  .badge.pos {{ background: var(--warn-pill); color: var(--warn-ink); }}
  .badge.neg {{ background: var(--badge-bg); color: var(--muted); }}
  .badge.pair {{ background: var(--purple-pill); color: var(--purple-ink); }}
  .badge.sub {{ background: var(--sky-pill); color: var(--sky-ink); border: 1px solid var(--sky); }}
  .grid-body {{ display: grid; grid-template-columns: 1.42fr 1fr; gap: 16px; }}
  @media (max-width: 1120px) {{ .grid-body {{ grid-template-columns: 1fr; }} }}
  .previews {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(185px, 1fr)); gap: 8px; }}
  .prev-box {{
    border: 1px solid var(--border);
    border-radius: 6px;
    overflow: hidden;
    background: #050811;
    text-align: center;
  }}
  .prev-box img {{
    width: 100%;
    height: 205px;
    object-fit: contain;
    display: block;
    cursor: zoom-in;
  }}
  .prev-cap {{
    background: var(--prev-cap-bg);
    color: var(--prev-cap-ink);
    font-size: 11px;
    padding: 5px 6px;
    border-top: 1px solid var(--border);
  }}
  .controls {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; align-content: start; }}
  .field {{ display: flex; flex-direction: column; gap: 4px; font-size: 12px; }}
  .field.full {{ grid-column: 1 / -1; }}
  .field label {{ font-weight: 600; color: var(--muted); }}
  .field select, .field textarea, .field input[type="text"] {{
    padding: 7px 9px;
    border: 1px solid var(--border);
    border-radius: 6px;
    font-size: 13px;
    width: 100%;
    background: var(--input-bg);
    color: var(--ink);
  }}
  .field select:disabled {{
    background: var(--input-disabled);
    color: var(--muted);
    border-style: dashed;
    cursor: not-allowed;
    opacity: 0.78;
  }}
  .field textarea {{ resize: vertical; font-family: inherit; }}
  .radio-group {{ display: flex; gap: 7px; flex-wrap: wrap; }}
  .radio-pill {{
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 6px 12px;
    border-radius: 8px;
    border: 1.5px solid var(--border);
    background: var(--surface-2);
    color: var(--ink);
    font-size: 12.5px;
    font-weight: 700;
    cursor: pointer;
    user-select: none;
  }}
  .radio-pill input {{ accent-color: var(--accent); cursor: pointer; }}
  .radio-pill.sel-accepted {{ background: var(--ok-pill); border-color: var(--ok); color: var(--ok-ink); }}
  .radio-pill.sel-rejected {{ background: var(--danger-pill); border-color: var(--danger); color: var(--danger-ink); }}
  .radio-pill.sel-pending {{ background: var(--badge-bg); border-color: var(--border-strong); color: var(--ink); }}
  .radio-pill.disabled-pill {{ opacity: 0.42; cursor: not-allowed; border-style: dashed; }}
  .radio-pill.disabled-pill input {{ cursor: not-allowed; }}
  .req-hint {{ font-size: 11px; color: var(--warn-ink); margin-top: 2px; }}
  .req-star {{ color: var(--warn); font-weight: 700; margin-left: 2px; }}
  .cls-pill, .conf-pill {{
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 5px 9px;
    border-radius: 7px;
    border: 1.5px solid var(--border);
    background: var(--surface-2);
    color: var(--ink);
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    user-select: none;
  }}
  .cls-pill input, .conf-pill input {{ accent-color: var(--accent); cursor: pointer; }}
  .cls-pill.sel-confirmed_positive, .cls-pill.sel-relabel_to_positive {{ background: var(--ok-pill); border-color: var(--ok); color: var(--ok-ink); }}
  .cls-pill.sel-confirmed_negative, .cls-pill.sel-relabel_to_negative {{ background: var(--sky-pill); border-color: var(--sky); color: var(--sky-ink); }}
  .cls-pill.sel-ambiguous {{ background: var(--warn-pill); border-color: var(--warn); color: var(--warn-ink); }}
  .cls-pill.sel-out_of_scope {{ background: var(--danger-pill); border-color: var(--danger); color: var(--danger-ink); }}
  .cls-pill.sel-pending {{ background: var(--badge-bg); border-color: var(--border-strong); color: var(--muted); }}
  .conf-pill.sel-low {{ background: var(--danger-pill); border-color: var(--danger); color: var(--danger-ink); }}
  .conf-pill.sel-medium {{ background: var(--warn-pill); border-color: var(--warn); color: var(--warn-ink); }}
  .conf-pill.sel-high {{ background: var(--ok-pill); border-color: var(--ok); color: var(--ok-ink); }}
  .cloud-pill {{
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 5px 10px;
    border-radius: 7px;
    border: 1.5px solid var(--border);
    background: var(--surface-2);
    color: var(--ink);
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    user-select: none;
  }}
  .cloud-pill.sel-clear {{ background: var(--sky-pill); border-color: var(--sky); color: var(--sky-ink); }}
  .cloud-pill.sel-haze_smoke {{ background: var(--warn-pill); border-color: var(--warn); color: var(--warn-ink); }}
  .cloud-pill.sel-cloudy {{ background: var(--purple-pill); border-color: #a855f7; color: var(--purple-ink); }}
  .cloud-pill.sel-cloud_covered {{ background: var(--danger-pill); border-color: var(--danger); color: var(--danger-ink); }}
  .cloud-pill.sel-undetermined {{ background: var(--badge-bg); border-color: var(--border-strong); color: var(--ink); }}
  .check-row {{ display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }}
  .check-item {{
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-size: 12px;
    background: var(--surface-2);
    color: var(--ink);
    padding: 4px 9px;
    border: 1px solid var(--border);
    border-radius: 6px;
    cursor: pointer;
    user-select: none;
  }}
  .check-item input {{ accent-color: var(--accent); cursor: pointer; }}
  .check-item.tag-checked {{
    background: var(--sky-pill);
    border-color: var(--sky);
    color: var(--sky-ink);
    font-weight: 600;
  }}
  .meta-line {{ font-size: 12px; color: var(--muted); margin-top: 8px; line-height: 1.6; }}
  .meta-line b {{ color: var(--ink); }}
  .path-row {{ display: flex; gap: 6px; align-items: center; margin-top: 5px; }}
  .path-label {{ font-size: 11px; font-weight: 700; width: 115px; color: var(--muted); flex-shrink: 0; }}
  .path-code {{
    font-family: ui-monospace, SFMono-Regular, monospace;
    font-size: 11px;
    background: var(--code-bg);
    color: var(--ink);
    border: 1px solid var(--border);
    padding: 4px 7px;
    border-radius: 4px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    flex: 1;
  }}
  .empty-state {{
    text-align: center;
    padding: 48px 20px;
    color: var(--muted);
    background: var(--surface);
    border: 1px dashed var(--border);
    border-radius: 10px;
    font-size: 14px;
  }}
  .modal {{
    display: none;
    position: fixed;
    inset: 0;
    background: rgba(4, 7, 15, 0.94);
    z-index: 100;
    flex-direction: column;
    overflow: hidden;
    user-select: none;
  }}
  .modal.open {{ display: flex; }}
  .modal-bar {{
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 10px 16px;
    background: rgba(15, 23, 42, 0.92);
    border-bottom: 1px solid #334155;
    color: #f8fafc;
    font-size: 13px;
    z-index: 102;
  }}
  .modal-title {{
    font-family: ui-monospace, SFMono-Regular, monospace;
    font-weight: 600;
    color: #e2e8f0;
  }}
  .modal-controls {{
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }}
  .modal-controls button {{
    background: #1e293b;
    color: #f8fafc;
    border: 1px solid #475569;
    padding: 5px 10px;
    font-size: 12.5px;
  }}
  .modal-controls button:hover:not(:disabled) {{ background: #334155; }}
  .modal-zoom-label {{
    min-width: 54px;
    text-align: center;
    font-family: ui-monospace, SFMono-Regular, monospace;
    font-weight: 700;
    color: #7dd3fc;
  }}
  .modal-stage {{
    position: relative;
    flex: 1;
    display: flex;
    align-items: center;
    justify-content: center;
    overflow: hidden;
    cursor: grab;
  }}
  .modal-stage.dragging {{ cursor: grabbing; }}
  .modal-stage img {{
    max-width: 90vw;
    max-height: 82vh;
    border-radius: 4px;
    border: 1px solid #334155;
    transform-origin: center center;
    will-change: transform;
    pointer-events: none;
  }}
  .modal-stage img.pixelated {{ image-rendering: pixelated; }}
  .modal-hint {{
    position: absolute;
    bottom: 10px;
    left: 50%;
    transform: translateX(-50%);
    background: rgba(15, 23, 42, 0.8);
    color: #94a3b8;
    padding: 4px 12px;
    border-radius: 999px;
    font-size: 11.5px;
    border: 1px solid #334155;
    pointer-events: none;
  }}
  .cfg-modal {{
    display: none;
    position: fixed;
    inset: 0;
    background: rgba(4, 7, 15, 0.78);
    z-index: 150;
    align-items: center;
    justify-content: center;
    padding: 20px;
  }}
  .cfg-modal.open {{ display: flex; }}
  .cfg-panel {{
    background: var(--surface);
    border: 1px solid var(--border-strong);
    border-radius: 12px;
    padding: 20px;
    width: 100%;
    max-width: 740px;
    max-height: 90vh;
    overflow-y: auto;
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.5);
    display: flex;
    flex-direction: column;
    gap: 12px;
  }}
  .cfg-panel h3 {{ margin: 0; font-size: 16px; }}
  .cfg-actions {{ display: flex; justify-content: flex-end; gap: 8px; margin-top: 6px; }}
  #toast {{
    position: fixed;
    bottom: 20px;
    right: 20px;
    background: #1e293b;
    color: #f8fafc;
    border: 1px solid #475569;
    padding: 10px 16px;
    border-radius: 8px;
    font-size: 13px;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45);
    display: none;
    z-index: 200;
  }}
</style>
</head>
<body>
<header>
  <div class="header-row">
    <div class="header-left">
      <div class="title">Visual Review &amp; Annotation — <code>{workspace_id}</code></div>
      <button class="theme-btn" id="btnTheme" title="Toggle Dark / Light theme">☀ Light Mode</button>
      <button class="theme-btn" id="btnConfig" title="Configure auxiliary layers &amp; QGIS">⚙ Settings</button>
    </div>
    <div class="stats" id="statsBar"></div>
  </div>
</header>

<div class="progress-strip" id="progressStrip"></div>

<div class="toolbar">
  <input type="text" id="fSearch" placeholder="Search AOI, sample_id, or STAC item..." />
  <select id="fSensor">
    <option value="">Sensor / Source: All</option>
  </select>
  <select id="fSplit">
    <option value="">Split: All</option>
    <option value="train">train</option>
    <option value="val">val</option>
    <option value="test">test</option>
  </select>
  <select id="fClass">
    <option value="">Class: All</option>
    <option value="positive">positive</option>
    <option value="negative">negative</option>
  </select>
  <select id="fDecision">
    <option value="">Decision: All</option>
    <option value="pending">Pending</option>
    <option value="accepted">Accepted</option>
    <option value="rejected">Rejected</option>
  </select>
  <select id="fCloudStatus">
    <option value="">Clouds: All</option>
    <option value="clear">Clear (no clouds)</option>
    <option value="haze_smoke">Haze / Smoke</option>
    <option value="cloudy">Cloudy</option>
    <option value="cloud_covered">Cloud covered</option>
    <option value="undetermined">Undetermined</option>
  </select>
  <select id="fConfidence">
    <option value="">Confidence: All</option>
    <option value="high">High</option>
    <option value="medium">Medium</option>
    <option value="low">Low</option>
    <option value="__unset__">Unset</option>
  </select>
  <select id="fQueueMode" title="Separate rejected scenes and auto-pull replacements from total pool until goals are met">
    <option value="all">Queue: All scenes</option>
    <option value="active">Queue: Active target (auto-replace rejected)</option>
    <option value="rejected">Queue: Rejected only (separated)</option>
    <option value="reserve">Queue: Reserve pool only</option>
  </select>
  <label class="check-item"><input type="checkbox" id="fHideRejected" /> Hide rejected</label>
  <label class="check-item"><input type="checkbox" id="fPairsOnly" /> Pairs only</label>
  <input type="text" id="reviewerInput" placeholder="Reviewer ID" />
  <select id="decisionSelect">
    <option value="PENDING">Run decision: PENDING</option>
    <option value="APPROVED">APPROVED</option>
    <option value="CHANGES_REQUIRED">CHANGES_REQUIRED</option>
    <option value="REPEAT_PILOT">REPEAT_PILOT</option>
  </select>
  <button class="success" id="btnSaveServer">Save to Disk</button>
  <label class="check-item" title="Automatically save to disk whenever an AOI is Accepted or Rejected"><input type="checkbox" id="chkAutoSave" /> Auto-save</label>
  <button class="primary" id="btnExportJson">Download JSON</button>
  <button id="btnExportCsv">Download CSV</button>
  <button id="btnImportJson">Import JSON</button>
  <input type="file" id="importFile" accept=".json" style="display:none" />
</div>

<div class="pager" id="pagerTop">
  <div id="pagerInfoTop"></div>
  <div class="pager-controls">
    <label for="pageSizeSelect">Per page:</label>
    <select id="pageSizeSelect">
      <option value="50" selected>50</option>
      <option value="100">100</option>
      <option value="250">250</option>
      <option value="0">All</option>
    </select>
    <button id="btnPrevTop">← Prev</button>
    <span id="pageNumTop"></span>
    <button id="btnNextTop">Next →</button>
  </div>
</div>

<main id="cards"></main>

<div class="pager" id="pagerBottom" style="margin-bottom: 36px;">
  <div id="pagerInfoBottom"></div>
  <div class="pager-controls">
    <button id="btnPrevBottom">← Prev</button>
    <span id="pageNumBottom"></span>
    <button id="btnNextBottom">Next →</button>
  </div>
</div>

<div class="modal" id="imgModal">
  <div class="modal-bar" id="modalBar">
    <div class="modal-title" id="modalTitle">Preview</div>
    <div class="modal-controls">
      <button id="btnZoomPrev" title="Previous preview (←)">← Prev</button>
      <button id="btnZoomNext" title="Next preview (→)">Next →</button>
      <button id="btnZoomOut" title="Zoom out (-)">−</button>
      <span class="modal-zoom-label" id="modalZoomLabel">100%</span>
      <button id="btnZoomIn" title="Zoom in (+)">+</button>
      <button id="btnZoomReset" title="Reset zoom (0)">Reset</button>
      <button id="btnZoomClose" title="Close (Esc)">✕ Close</button>
    </div>
  </div>
  <div class="modal-stage" id="modalStage">
    <img id="modalImg" src="" alt="Expanded preview" draggable="false" />
    <div class="modal-hint">Scroll: zoom (up to 12×) · Drag: pan · Double-click: 3×/1× · ←/→: switch band view · Esc: close</div>
  </div>
</div>

<div class="cfg-modal" id="cfgModal">
  <div class="cfg-panel">
    <h3>Review Workspace Settings (geo-tools/review)</h3>
    <div class="field">
      <label>Annotation Goals per Sensor / Split / Class (default: full dataset found)</label>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:6px;">
        <button type="button" id="btnGoalFull">Preset: 100% (Full dataset)</button>
        <button type="button" id="btnGoalHalf">Preset: 50% (Half dataset)</button>
      </div>
      <div class="cfg-goals-grid" id="cfgGoalsContainer"></div>
    </div>
    <div class="field">
      <label>Auxiliary Files Directory (aux_dir)</label>
      <input type="text" id="cfgAuxDir" placeholder="/path/to/auxiliary/layers" />
    </div>
    <div class="field">
      <label>Active Auxiliary Layers</label>
      <div class="path-code" id="cfgAuxList" style="white-space: normal; line-height: 1.5;">Loading...</div>
    </div>
    <div class="field">
      <label>QGIS Executable Override (optional, default: auto-detect qgis)</label>
      <input type="text" id="cfgQgisBin" placeholder="Leave blank for auto-detect" />
    </div>
    <label class="check-item"><input type="checkbox" id="cfgBasemap" checked /> Include Google Satellite Hybrid basemap in QGIS</label>
    <div class="cfg-actions">
      <button id="btnCfgCancel">Cancel</button>
      <button class="primary" id="btnCfgSave">Apply Settings</button>
    </div>
  </div>
</div>

<div id="toast"></div>

<script>
const BOOTSTRAP = {data_json};
const STORAGE_KEY = "dataset_review_v3_" + BOOTSTRAP.run_id;
const THEME_KEY = "dataset_review_ui_theme";

const CLOUD_STATUS_LABELS = {{
  clear: "Clear (no clouds)",
  haze_smoke: "Haze / Smoke",
  cloudy: "Cloudy",
  cloud_covered: "Cloud covered",
  undetermined: "Undetermined"
}};

const REASON_LABELS = {{
  "": "null (None)",
  "EXCESS_CLOUD": "EXCESS_CLOUD",
  "EXCESS_SHADOW": "EXCESS_SHADOW",
  "HAZE_SMOKE": "HAZE_SMOKE",
  "EXCESS_NODATA": "EXCESS_NODATA",
  "SENSOR_ARTIFACT": "SENSOR_ARTIFACT",
  "MISREGISTRATION": "MISREGISTRATION",
  "TARGET_NOT_VISIBLE": "TARGET_NOT_VISIBLE",
  "CLASS_CANDIDATE_MISMATCH": "CLASS_CANDIDATE_MISMATCH",
  "GS_ARTIFACT": "GS_ARTIFACT",
  "OUT_OF_SCOPE": "OUT_OF_SCOPE (Industrial / Non-artisanal)",
  "OTHER": "OTHER"
}};

const CLASS_REVIEW_LABELS = {{
  confirmed_positive: "Confirmed positive",
  confirmed_negative: "Confirmed negative",
  relabel_to_positive: "Relabel → positive",
  relabel_to_negative: "Relabel → negative",
  ambiguous: "Ambiguous",
  out_of_scope: "Out of scope",
  pending: "Pending"
}};

const CONFIDENCE_LABELS = {{
  low: "Low",
  medium: "Medium",
  high: "High"
}};

const TAG_LABELS = {{
  agriculture: "Agriculture",
  aquaculture: "Aquaculture",
  bare_soil: "Bare soil",
  deforestation: "Deforestation",
  false_positive: "False positive",
  fusion_artifact: "Fusion artifact",
  haze_smoke: "Haze / smoke",
  indigenous_locality: "Indigenous locality",
  industrial: "Industrial",
  lakes: "Lakes",
  non_forest_natural_formation: "Non-forest natural formation",
  pair_misalignment: "Pair misalignment",
  partial_cloud: "Partial cloud",
  river: "River",
  sandbank: "Sandbank",
  target_near_cloud: "Target near cloud",
  target_partially_covered: "Target partially covered",
  turbid_water: "Turbid water",
  urban_area: "Urban area",
  visible_mining: "Visible mining"
}};

const ITEM_BY_SID = Object.fromEntries(BOOTSTRAP.items.map(it => [it.sample_id, it]));
const PAIR_PARTNER_BY_SID = (() => {{
  const byPair = {{}};
  for (const it of BOOTSTRAP.items) {{
    if (!it.pair_id) continue;
    if (!byPair[it.pair_id]) byPair[it.pair_id] = [];
    byPair[it.pair_id].push(it);
  }}
  const partners = {{}};
  for (const list of Object.values(byPair)) {{
    if (list.length === 2) {{
      partners[list[0].sample_id] = list[1];
      partners[list[1].sample_id] = list[0];
    }}
  }}
  return partners;
}})();

const SENSORS_PRESENT = (() => {{
  const order = ["sentinel", "cbers", "google", "bing", "osm"];
  const found = Array.from(new Set(BOOTSTRAP.items.map(it => it.sensor_id)));
  return order.filter(s => found.includes(s)).concat(found.filter(s => !order.includes(s)));
}})();
const SENSOR_DISPLAY = {{
  sentinel: "Sentinel-2",
  cbers: "CBERS-4A",
  google: "Google",
  bing: "Bing",
  osm: "OpenStreetMap"
}};
(() => {{
  const sel = document.getElementById("fSensor");
  if (!sel) return;
  for (const s of SENSORS_PRESENT) {{
    const opt = document.createElement("option");
    opt.value = s;
    opt.textContent = SENSOR_DISPLAY[s] || s.toUpperCase();
    sel.appendChild(opt);
  }}
}})();
const SPLITS_ORDER = ["train", "val", "test"];

function computeFullDatasetGoals() {{
  const g = {{}};
  for (const s of SENSORS_PRESENT) {{
    g[s] = {{}};
    for (const sp of SPLITS_ORDER) g[s][sp] = {{ pos: 0, neg: 0 }};
  }}
  for (const it of BOOTSTRAP.items) {{
    const s = it.sensor_id;
    const sp = SPLITS_ORDER.includes(it.split) ? it.split : "train";
    if (!g[s]) g[s] = {{ train: {{pos:0,neg:0}}, val: {{pos:0,neg:0}}, test: {{pos:0,neg:0}} }};
    if (it.class_candidate === "negative") g[s][sp].neg++;
    else g[s][sp].pos++;
  }}
  return g;
}}

const FULL_DATASET_GOALS = computeFullDatasetGoals();
const GOALS_STORAGE_KEY = "dataset_review_goals_v2_" + BOOTSTRAP.run_id;

function cloneGoals(src) {{
  const out = {{}};
  for (const s of SENSORS_PRESENT) {{
    out[s] = {{}};
    for (const sp of SPLITS_ORDER) {{
      const cell = (src && src[s] && src[s][sp]) || FULL_DATASET_GOALS[s][sp];
      out[s][sp] = {{
        pos: Math.max(0, Number(cell.pos) || 0),
        neg: Math.max(0, Number(cell.neg) || 0)
      }};
    }}
  }}
  return out;
}}

let GOALS = (() => {{
  try {{
    const saved = JSON.parse(localStorage.getItem(GOALS_STORAGE_KEY) || "null");
    if (saved && typeof saved === "object") return cloneGoals(saved);
  }} catch (e) {{}}
  const cfgGoals = BOOTSTRAP.workspace_info && BOOTSTRAP.workspace_info.goals;
  if (cfgGoals && typeof cfgGoals === "object") return cloneGoals(cfgGoals);
  return cloneGoals(FULL_DATASET_GOALS);
}})();

const SESSION_COMPLETIONS = [];
const SESSION_COMPLETED_SIDS = new Set();
const MODIFIED_SIDS = new Set();
let MASK_COUNTS = {{}};
let SERVER_SYNCED = false;

function recordSessionCompletion(sid) {{
  if (!sid || SESSION_COMPLETED_SIDS.has(sid)) return;
  SESSION_COMPLETED_SIDS.add(sid);
  SESSION_COMPLETIONS.push(Date.now());
}}

function getEffectiveClass(it, rev) {{
  const cr = (rev && rev.candidate_class_review) || "pending";
  if (cr === "confirmed_positive" || cr === "relabel_to_positive") return "pos";
  if (cr === "confirmed_negative" || cr === "relabel_to_negative") return "neg";
  if (cr === "out_of_scope" || cr === "ambiguous") return "other";
  return it.class_candidate === "negative" ? "neg" : "pos";
}}

function computeQueueSets() {{
  const active = new Set();
  const rejected = new Set();
  const reserve = new Set();
  const acceptedCounts = {{}};
  const pendingBuckets = {{}};
  for (const s of SENSORS_PRESENT) {{
    acceptedCounts[s] = {{}};
    pendingBuckets[s] = {{}};
    for (const sp of SPLITS_ORDER) {{
      acceptedCounts[s][sp] = {{ pos: 0, neg: 0, other: 0 }};
      pendingBuckets[s][sp] = {{ pos: [], neg: [] }};
    }}
  }}

  for (const it of BOOTSTRAP.items) {{
    const rev = STATE.by_sample[it.sample_id] || {{}};
    const dec = rev.decision || "pending";
    const s = it.sensor_id;
    const sp = SPLITS_ORDER.includes(it.split) ? it.split : "train";
    if (dec === "rejected") {{
      rejected.add(it.sample_id);
    }} else if (dec === "accepted") {{
      active.add(it.sample_id);
      const eff = getEffectiveClass(it, rev);
      acceptedCounts[s][sp][eff] = (acceptedCounts[s][sp][eff] || 0) + 1;
    }} else {{
      const candCls = it.class_candidate === "negative" ? "neg" : "pos";
      pendingBuckets[s][sp][candCls].push(it);
    }}
  }}

  // For each (sensor, split, class), draw exactly (goal - accepted) replacement scenes from pending pool.
  for (const s of SENSORS_PRESENT) {{
    for (const sp of SPLITS_ORDER) {{
      for (const cls of ["pos", "neg"]) {{
        const goal = (GOALS[s] && GOALS[s][sp] && GOALS[s][sp][cls]) || 0;
        const acc = acceptedCounts[s][sp][cls] || 0;
        const deficit = Math.max(0, goal - acc);
        const candidates = pendingBuckets[s][sp][cls].slice().sort((a, b) => {{
          const ra = STATE.by_sample[a.sample_id] || {{}};
          const rb = STATE.by_sample[b.sample_id] || {{}};
          // 1. Keep scenes already partially annotated on top.
          const wa = ((ra.cloud_status && ra.cloud_status !== "undetermined") || (ra.tags && ra.tags.length)) ? 0 : 1;
          const wb = ((rb.cloud_status && rb.cloud_status !== "undetermined") || (rb.tags && rb.tags.length)) ? 0 : 1;
          if (wa !== wb) return wa - wb;
          // 2. Prioritize intact pairs (partner not rejected).
          const pa = PAIR_PARTNER_BY_SID[a.sample_id];
          const pb = PAIR_PARTNER_BY_SID[b.sample_id];
          const pairOkA = (a.pair_id && pa && (STATE.by_sample[pa.sample_id] || {{}}).decision !== "rejected") ? 0 : 1;
          const pairOkB = (b.pair_id && pb && (STATE.by_sample[pb.sample_id] || {{}}).decision !== "rejected") ? 0 : 1;
          if (pairOkA !== pairOkB) return pairOkA - pairOkB;
          // 3. Deterministic group + sample order.
          const ga = (a.group_id || "") + "|" + a.sample_id;
          const gb = (b.group_id || "") + "|" + b.sample_id;
          return ga.localeCompare(gb);
        }});
        candidates.forEach((it, idx) => {{
          if (idx < deficit) active.add(it.sample_id);
          else reserve.add(it.sample_id);
        }});
      }}
    }}
  }}

  return {{ active, rejected, reserve, acceptedCounts, pendingBuckets }};
}}

function quickFilterCell(sensor, split, cls) {{
  document.getElementById("fSensor").value = sensor;
  document.getElementById("fSplit").value = split;
  document.getElementById("fClass").value = cls === "neg" ? "negative" : "positive";
  CURRENT_PAGE = 1;
  renderCards();
}}

function setQueueMode(mode) {{
  document.getElementById("fQueueMode").value = mode;
  CURRENT_PAGE = 1;
  renderCards();
}}

function isConfirmedNegative(it, rev) {{
  const clsRev = rev.candidate_class_review || "pending";
  if (clsRev === "confirmed_negative" || clsRev === "relabel_to_negative") return true;
  if (clsRev === "pending" && it && it.class_candidate === "negative") return true;
  return false;
}}

function missingForAccept(rev) {{
  const missing = [];
  if (!rev.cloud_status || rev.cloud_status === "undetermined") missing.push("Cloud Status");
  if (rev.cloud_status === "cloud_covered") missing.push("Cloud Status ≠ Cloud covered");
  if (!rev.candidate_class_review || rev.candidate_class_review === "pending") missing.push("Class Review");
  if (!BOOTSTRAP.confidence_options.includes(rev.review_confidence)) missing.push("Confidence");
  return missing;
}}

function missingForReject(rev) {{
  const missing = [];
  if (!rev.rejection_reason) missing.push("Rejection Reason");
  if (!rev.candidate_class_review || rev.candidate_class_review === "pending") missing.push("Class Review");
  return missing;
}}

function applyTheme(theme) {{
  const resolved = theme === "light" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", resolved);
  const btn = document.getElementById("btnTheme");
  if (btn) {{
    btn.textContent = resolved === "dark" ? "☀ Light Mode" : "🌙 Dark Mode";
  }}
  try {{ localStorage.setItem(THEME_KEY, resolved); }} catch (e) {{}}
}}

applyTheme((() => {{
  try {{ return localStorage.getItem(THEME_KEY) || "dark"; }} catch (e) {{ return "dark"; }}
}})());

document.getElementById("btnTheme").addEventListener("click", () => {{
  const cur = document.documentElement.getAttribute("data-theme") || "dark";
  applyTheme(cur === "dark" ? "light" : "dark");
}});

function normalizeSampleReview(rev, it) {{
  const dec = ["pending", "accepted", "rejected"].includes(rev.decision) ? rev.decision : "pending";
  let cs = rev.cloud_status;
  if (!BOOTSTRAP.cloud_status_options.includes(cs)) {{
    if (rev.no_clouds) cs = "clear";
    else if (rev.has_manual_qgis_mask) cs = "cloudy";
    else cs = "undetermined";
  }}
  rev.decision = dec;
  rev.rejected = (dec === "rejected");
  rev.review_status = (dec === "accepted") ? "approved" : dec;
  rev.cloud_status = cs;
  rev.no_clouds = (cs === "clear");
  if (!BOOTSTRAP.confidence_options.includes(rev.review_confidence)) {{
    rev.review_confidence = (dec === "accepted") ? "high" : null;
  }}
  if (dec === "accepted") {{
    rev.rejection_reason = null;
    if (it && isConfirmedNegative(it, rev) && (!rev.target_visibility || rev.target_visibility === "uncertain")) {{
      rev.target_visibility = "negative";
    }}
  }} else if (rev.rejection_reason === "") {{
    rev.rejection_reason = null;
  }}
  if (!Array.isArray(rev.tags)) rev.tags = [];
  return rev;
}}

function loadState() {{
  const base = {{
    run_id: BOOTSTRAP.run_id,
    review_meta: Object.assign({{ reviewer_id: "", decision: "PENDING", notes: "" }}, BOOTSTRAP.review_meta || {{}}),
    by_sample: {{}}
  }};
  for (const it of BOOTSTRAP.items) {{
    base.by_sample[it.sample_id] = normalizeSampleReview(Object.assign({{}}, it.review), it);
  }}
  try {{
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || "null");
    if (saved && saved.by_sample) {{
      Object.assign(base.review_meta, saved.review_meta || {{}});
      for (const [k, v] of Object.entries(saved.by_sample)) {{
        if (base.by_sample[k]) {{
          Object.assign(base.by_sample[k], v);
          normalizeSampleReview(base.by_sample[k], ITEM_BY_SID[k]);
        }}
      }}
    }}
  }} catch (e) {{}}
  return base;
}}

let STATE = loadState();
let CURRENT_PAGE = 1;
let PAGE_SIZE = 50;

function persistLocal() {{
  try {{ localStorage.setItem(STORAGE_KEY, JSON.stringify(STATE)); }} catch (e) {{}}
  renderStats();
}}

function toast(msg) {{
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.style.display = "block";
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => t.style.display = "none", 2800);
}}

function copyText(txt) {{
  navigator.clipboard.writeText(txt).then(() => toast("Copied: " + txt));
}}

async function openInQgis(sid) {{
  const it = ITEM_BY_SID[sid];
  if (!it) return;
  try {{
    const resp = await fetch("/open-qgis", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{
        sample_id: it.sample_id,
        attempt_id: it.attempt_id,
        aoi_folder: it.paths.aoi_folder
      }})
    }});
    const data = await resp.json().catch(() => ({{}}));
    if (!resp.ok || !data.ok) {{
      throw new Error(data.error || ("HTTP " + resp.status));
    }}
    toast("Opening QGIS: " + (data.files || []).join(", "));
  }} catch (e) {{
    toast("Could not launch QGIS: " + (e.message || "start geo-tools/review_dataset.py serve"));
  }}
}}

async function copyPairMask(targetSid, overwrite = false) {{
  const target = ITEM_BY_SID[targetSid];
  const source = PAIR_PARTNER_BY_SID[targetSid];
  if (!target || !source) return;
  try {{
    const resp = await fetch("/copy-pair-mask", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{
        target_sample_id: target.sample_id,
        target_aoi_folder: target.paths.aoi_folder,
        source_sample_id: source.sample_id,
        source_aoi_folder: source.paths.aoi_folder,
        overwrite: overwrite
      }})
    }});
    const data = await resp.json().catch(() => ({{}}));
    if (resp.status === 409 && data.needs_confirm && !overwrite) {{
      if (window.confirm(data.error || "Overwrite existing mining_mask.gpkg polygons?")) {{
        return copyPairMask(targetSid, true);
      }}
      return;
    }}
    if (!resp.ok || !data.ok) {{
      throw new Error(data.error || ("HTTP " + resp.status));
    }}
    toast(`Copied ${{data.copied_polygons}} polygon(s) from ${{source.sensor_id.toUpperCase()}} (${{source.sample_id}}) → ${{target.sensor_id.toUpperCase()}}!`);
  }} catch (e) {{
    toast("Copy pair mask failed: " + (e.message || "start geo-tools/review_dataset.py serve"));
  }}
}}

function buildSampleRecord(sid) {{
  const it = ITEM_BY_SID[sid];
  if (!it) return null;
  const rev = normalizeSampleReview(Object.assign({{}}, STATE.by_sample[it.sample_id]), it);
  const dec = rev.decision || "pending";
  return Object.assign({{
    sample_id: it.sample_id,
    aoi_id: it.aoi_id,
    sensor_id: it.sensor_id,
    split: it.split,
    class_candidate: it.class_candidate,
    pair_id: it.pair_id,
    stac_item_id: it.stac_item_id,
    source_run: it.source_run || ""
  }}, rev, {{
    decision: dec,
    rejected: dec === "rejected",
    review_status: dec === "accepted" ? "approved" : dec,
    cloud_status: rev.cloud_status || "undetermined",
    no_clouds: rev.cloud_status === "clear",
    review_confidence: BOOTSTRAP.confidence_options.includes(rev.review_confidence) ? rev.review_confidence : null,
    rejection_reason: dec === "accepted" ? null : (rev.rejection_reason || null)
  }});
}}

function buildExportPayload() {{
  return {{
    run_id: BOOTSTRAP.run_id,
    updated_at_utc: new Date().toISOString(),
    review_meta: STATE.review_meta,
    explicitly_modified: Array.from(MODIFIED_SIDS),
    samples: BOOTSTRAP.items.map(it => buildSampleRecord(it.sample_id))
  }};
}}

function renderStats() {{
  const vals = Object.values(STATE.by_sample);
  const tot = vals.length;
  const acc = vals.filter(v => v.decision === "accepted").length;
  const rej = vals.filter(v => v.decision === "rejected").length;
  const pen = vals.filter(v => !v.decision || v.decision === "pending").length;
  const clr = vals.filter(v => v.cloud_status === "clear").length;
  const cld = vals.filter(v => ["haze_smoke", "cloudy", "cloud_covered"].includes(v.cloud_status)).length;
  document.getElementById("statsBar").innerHTML = `
    <span class="pill">Total: ${{tot}}</span>
    <span class="pill ok">Accepted: ${{acc}}</span>
    <span class="pill bad">Rejected: ${{rej}}</span>
    <span class="pill">Pending: ${{pen}}</span>
    <span class="pill sky">Clear: ${{clr}}</span>
    <span class="pill warn">Clouds/Haze: ${{cld}}</span>
  `;

  const qSets = computeQueueSets();
  let totalGoal = 0;
  let totalAcceptedForGoal = 0;

  const boxesHtml = [];
  for (const s of SENSORS_PRESENT) {{
    let sAccRaw = 0, sCapped = 0, sGoal = 0, sRej = 0;
    for (const it of BOOTSTRAP.items) {{
      if (it.sensor_id !== s) continue;
      const d = (STATE.by_sample[it.sample_id] || {{}}).decision || "pending";
      if (d === "rejected") sRej++;
      else if (d === "accepted") sAccRaw++;
    }}
    const rowsHtml = [];
    for (const sp of SPLITS_ORDER) {{
      const gPos = (GOALS[s] && GOALS[s][sp] && GOALS[s][sp].pos) || 0;
      const gNeg = (GOALS[s] && GOALS[s][sp] && GOALS[s][sp].neg) || 0;
      const aPos = (qSets.acceptedCounts[s][sp] && qSets.acceptedCounts[s][sp].pos) || 0;
      const aNeg = (qSets.acceptedCounts[s][sp] && qSets.acceptedCounts[s][sp].neg) || 0;
      const pPos = (qSets.pendingBuckets[s][sp] && qSets.pendingBuckets[s][sp].pos.length) || 0;
      const pNeg = (qSets.pendingBuckets[s][sp] && qSets.pendingBuckets[s][sp].neg.length) || 0;
      const cPos = Math.min(aPos, gPos);
      const cNeg = Math.min(aNeg, gNeg);
      const extraPos = Math.max(0, aPos - gPos);
      const extraNeg = Math.max(0, aNeg - gNeg);
      sGoal += gPos + gNeg;
      sCapped += cPos + cNeg;
      totalGoal += gPos + gNeg;
      totalAcceptedForGoal += cPos + cNeg;

      const posCls = aPos >= gPos && gPos > 0 ? "cell-done" : (aPos + pPos < gPos ? "cell-short" : "");
      const negCls = aNeg >= gNeg && gNeg > 0 ? "cell-done" : (aNeg + pNeg < gNeg ? "cell-short" : "");
      const rowCapped = cPos + cNeg;
      const rowExtra = extraPos + extraNeg;
      const rowGoal = gPos + gNeg;
      const posSub = extraPos > 0 ? `+${{extraPos}} extra` : `pool: ${{pPos}}`;
      const negSub = extraNeg > 0 ? `+${{extraNeg}} extra` : `pool: ${{pNeg}}`;
      rowsHtml.push(`
        <tr>
          <td class="row-lbl">${{sp}}</td>
          <td class="cell-click ${{posCls}}" onclick="quickFilterCell('${{s}}','${{sp}}','pos')" title="Click to filter | Counted: ${{cPos}} / ${{gPos}} (total annotated: ${{aPos}}, extra: ${{extraPos}}, pool: ${{pPos}})">
            ${{cPos}} / ${{gPos}}<span class="cnt-sub">${{posSub}}</span>
          </td>
          <td class="cell-click ${{negCls}}" onclick="quickFilterCell('${{s}}','${{sp}}','neg')" title="Click to filter | Counted: ${{cNeg}} / ${{gNeg}} (total annotated: ${{aNeg}}, extra: ${{extraNeg}}, pool: ${{pNeg}})">
            ${{cNeg}} / ${{gNeg}}<span class="cnt-sub">${{negSub}}</span>
          </td>
          <td title="Counted toward goal: ${{rowCapped}} / ${{rowGoal}} (extra not counted: ${{rowExtra}})">
            ${{rowCapped}} / ${{rowGoal}}${{rowExtra > 0 ? `<span class="cnt-sub">+${{rowExtra}} extra</span>` : ""}}
          </td>
        </tr>
      `);
    }}
    const sPct = Math.min(100, (sCapped / Math.max(1, sGoal)) * 100);
    const sExtra = Math.max(0, sAccRaw - sCapped);
    const boxCls = s === "sentinel" ? "s2" : (s === "cbers" ? "cb" : "");
    boxesHtml.push(`
      <div class="sensor-box ${{boxCls}}">
        <div class="sensor-box-head">
          <span class="sensor-box-title">${{SENSOR_DISPLAY[s] || s.toUpperCase()}}</span>
          <span class="sensor-box-meta" title="Extra annotations above cell goals are excluded from goal count"><b>${{sCapped}} / ${{sGoal}}</b> (${{sPct.toFixed(1)}}%)${{sExtra > 0 ? ` · +${{sExtra}} extra` : ""}} · Rej: ${{sRej}}</span>
        </div>
        <div class="prog-bar-wrap"><div class="prog-bar-fill" style="width: ${{sPct.toFixed(1)}}%"></div></div>
        <table class="cnt-table">
          <thead><tr><th>Split</th><th>pos</th><th>neg</th><th>Total</th></tr></thead>
          <tbody>${{rowsHtml.join("")}}</tbody>
        </table>
      </div>
    `);
  }}

  const pairIds = new Set(BOOTSTRAP.items.filter(it => it.pair_id).map(it => it.pair_id));
  let pairsDone = 0;
  for (const pid of pairIds) {{
    const members = BOOTSTRAP.items.filter(it => it.pair_id === pid);
    if (members.length === 2 && members.every(m => (STATE.by_sample[m.sample_id] || {{}}).decision === "accepted")) {{
      pairsDone++;
    }}
  }}
  const overallPct = Math.min(100, (totalAcceptedForGoal / Math.max(1, totalGoal)) * 100);
  const totalExtra = Math.max(0, acc - totalAcceptedForGoal);
  const remainingToGoal = Math.max(0, totalGoal - totalAcceptedForGoal);
  let paceLine = `Session: <b>+${{SESSION_COMPLETIONS.length}}</b> (pace after 2 decisions)`;
  if (SESSION_COMPLETIONS.length >= 2) {{
    const elapsedHr = Math.max(1 / 60, (SESSION_COMPLETIONS[SESSION_COMPLETIONS.length - 1] - SESSION_COMPLETIONS[0]) / 3600000);
    const rate = (SESSION_COMPLETIONS.length - 1) / elapsedHr;
    const etaHr = rate > 0 ? remainingToGoal / rate : 0;
    paceLine = `Session: <b>+${{SESSION_COMPLETIONS.length}}</b> · <b>${{rate.toFixed(1)}}/h</b> · ETA: <b>${{etaHr.toFixed(1)}}h</b>`;
  }}

  boxesHtml.push(`
    <div class="sensor-box summary">
      <div class="sensor-box-head">
        <span class="sensor-box-title">Overall &amp; Replacement Queue</span>
        <span class="sensor-box-meta" title="Total accepted including extras: ${{acc}}"><b>${{totalAcceptedForGoal}} / ${{totalGoal}}</b> (${{overallPct.toFixed(1)}}%)${{totalExtra > 0 ? ` · +${{totalExtra}} extra` : ""}}</span>
      </div>
      <div class="prog-bar-wrap"><div class="prog-bar-fill" style="width: ${{overallPct.toFixed(1)}}%"></div></div>
      <div class="summary-lines">
        <div>Active queue: <b>${{qSets.active.size}}</b> · Reserve pool: <b>${{qSets.reserve.size}}</b> · Rejected: <b>${{qSets.rejected.size}}</b></div>
        ${{pairIds.size ? `<div>Completed test pairs (S2 + CBERS): <b>${{pairsDone}} / ${{pairIds.size}}</b></div>` : ""}}
        <div>${{paceLine}}</div>
      </div>
      <div class="summary-actions">
        <button onclick="setQueueMode('active')" title="Hide rejected & auto-pull replacements until every goal cell is met">Active Queue</button>
        <button onclick="setQueueMode('rejected')" title="Inspect separated rejected scenes">Rejected (${{qSets.rejected.size}})</button>
        <button onclick="setQueueMode('all')" title="Show entire dataset pool">All (${{tot}})</button>
        <button onclick="document.getElementById('btnConfig').click()">⚙ Edit Goals</button>
      </div>
    </div>
  `);

  document.getElementById("progressStrip").innerHTML = boxesHtml.join("");
}}

function fmtPct(v) {{ return (v === null || v === undefined) ? "n/a" : (v * 100).toFixed(3) + "%"; }}
function fmtNum(v, d=2) {{ return (v === null || v === undefined) ? "n/a" : Number(v).toFixed(d); }}

function getFilteredItems() {{
  const q = document.getElementById("fSearch").value.trim().toLowerCase();
  const fSensor = document.getElementById("fSensor").value;
  const fSplit = document.getElementById("fSplit").value;
  const fClass = document.getElementById("fClass").value;
  const fDec = document.getElementById("fDecision").value;
  const fCloud = document.getElementById("fCloudStatus").value;
  const fConf = document.getElementById("fConfidence").value;
  const fQueue = document.getElementById("fQueueMode").value;
  const fHideRej = document.getElementById("fHideRejected").checked;
  const fPairs = document.getElementById("fPairsOnly").checked;
  const qSets = (fQueue !== "all") ? computeQueueSets() : null;

  return BOOTSTRAP.items.filter(it => {{
    const rev = STATE.by_sample[it.sample_id];
    const dec = rev.decision || "pending";
    const cs = rev.cloud_status || "undetermined";
    const conf = rev.review_confidence || "";
    if (fQueue === "active" && !qSets.active.has(it.sample_id)) return false;
    if (fQueue === "rejected" && !qSets.rejected.has(it.sample_id)) return false;
    if (fQueue === "reserve" && !qSets.reserve.has(it.sample_id)) return false;
    if (fHideRej && dec === "rejected") return false;
    if (fSensor && it.sensor_id !== fSensor) return false;
    if (fSplit && it.split !== fSplit) return false;
    if (fClass && it.class_candidate !== fClass) return false;
    if (fDec && dec !== fDec) return false;
    if (fCloud && cs !== fCloud) return false;
    if (fConf === "__unset__" && conf) return false;
    if (fConf && fConf !== "__unset__" && conf !== fConf) return false;
    if (fPairs && !it.pair_id) return false;
    if (q && !(it.sample_id.toLowerCase().includes(q) || it.aoi_id.toLowerCase().includes(q) || it.stac_item_id.toLowerCase().includes(q))) return false;
    return true;
  }});
}}

function updatePagerUI(totalFiltered, startIdx, endIdx, totalPages) {{
  const infoText = totalFiltered === 0
    ? "No scenes match the current filters."
    : `Showing ${{startIdx + 1}}–${{endIdx}} of ${{totalFiltered}} filtered scenes (total: ${{BOOTSTRAP.items.length}})`;
  const pageText = PAGE_SIZE > 0 ? `Page ${{CURRENT_PAGE}} / ${{totalPages}}` : "All";
  for (const suffix of ["Top", "Bottom"]) {{
    document.getElementById("pagerInfo" + suffix).textContent = infoText;
    document.getElementById("pageNum" + suffix).textContent = pageText;
    document.getElementById("btnPrev" + suffix).disabled = (PAGE_SIZE === 0 || CURRENT_PAGE <= 1);
    document.getElementById("btnNext" + suffix).disabled = (PAGE_SIZE === 0 || CURRENT_PAGE >= totalPages);
  }}
}}

function renderCards() {{
  const filtered = getFilteredItems();
  const totalFiltered = filtered.length;
  const totalPages = PAGE_SIZE > 0 ? Math.max(1, Math.ceil(totalFiltered / PAGE_SIZE)) : 1;
  if (CURRENT_PAGE > totalPages) CURRENT_PAGE = totalPages;
  if (CURRENT_PAGE < 1) CURRENT_PAGE = 1;

  const startIdx = PAGE_SIZE > 0 ? (CURRENT_PAGE - 1) * PAGE_SIZE : 0;
  const endIdx = PAGE_SIZE > 0 ? Math.min(totalFiltered, startIdx + PAGE_SIZE) : totalFiltered;
  const slice = filtered.slice(startIdx, endIdx);
  updatePagerUI(totalFiltered, startIdx, endIdx, totalPages);

  const container = document.getElementById("cards");
  container.innerHTML = "";

  if (!slice.length) {{
    container.innerHTML = `<div class="empty-state">No AOIs match the selected filters.</div>`;
    return;
  }}

  for (const it of slice) {{
    const rev = normalizeSampleReview(STATE.by_sample[it.sample_id], it);
    const dec = rev.decision || "pending";
    const isAccepted = (dec === "accepted");
    const cs = rev.cloud_status || "undetermined";

    const card = document.createElement("section");
    card.className = "card " + dec;

    const prevList = [];
    if (it.previews.rgb) prevList.push({{ key: "rgb", src: it.previews.rgb, cap: "RGB (2–98% stretch)" }});
    if (it.previews.fcc) prevList.push({{ key: "fcc", src: it.previews.fcc, cap: "False Color (NIR-R-G)" }});
    if (it.previews.overlay) prevList.push({{ key: "overlay", src: it.previews.overlay, cap: "Overlay (Red=NoData, Yellow=V=0)" }});
    if (it.previews.gs_before_after) prevList.push({{ key: "gs_before_after", src: it.previews.gs_before_after, cap: "Gram-Schmidt Before vs After" }});
    const prevBoxes = prevList.map((pv, idx) =>
      `<div class="prev-box"><img loading="lazy" src="${{pv.src}}" onclick="openModal('${{it.sample_id}}', ${{idx}})" /><div class="prev-cap">${{pv.cap}}</div></div>`
    );
    if (!prevBoxes.length) prevBoxes.push(`<div class="prev-box"><div style="color:#fca5a5;padding:40px 12px;">No exported raster (${{it.reason_code || it.attempt_status}})</div></div>`);

    const reasonVal = isAccepted ? "" : (rev.rejection_reason || "");
    const reasonList = reasonVal && !BOOTSTRAP.reasons.includes(reasonVal)
      ? BOOTSTRAP.reasons.concat([reasonVal])
      : BOOTSTRAP.reasons;
    const reasonOpts = reasonList.map(r => {{
      const label = (r === "" && isAccepted) ? "null (locked — scene accepted)" : (REASON_LABELS[r] || r);
      return `<option value="${{r}}" ${{reasonVal === r ? "selected" : ""}}>${{label}}</option>`;
    }}).join("");

    const cloudName = "cloud_" + it.sample_id;
    const cloudPills = BOOTSTRAP.cloud_status_options.map(opt => `
      <label class="cloud-pill ${{cs === opt ? "sel-" + opt : ""}}">
        <input type="radio" name="${{cloudName}}" data-sid="${{it.sample_id}}" data-field="cloud_status" value="${{opt}}" ${{cs === opt ? "checked" : ""}} />
        ${{CLOUD_STATUS_LABELS[opt] || opt}}
      </label>
    `).join("");

    const clsOrder = [
      "confirmed_positive", "confirmed_negative", "relabel_to_positive",
      "relabel_to_negative", "ambiguous", "out_of_scope", "pending"
    ];
    const clsName = "cls_" + it.sample_id;
    const clsVal = rev.candidate_class_review || "pending";
    const classPills = clsOrder.map(opt => `
      <label class="cls-pill ${{clsVal === opt ? "sel-" + opt : ""}}">
        <input type="radio" name="${{clsName}}" data-sid="${{it.sample_id}}" data-field="candidate_class_review" value="${{opt}}" ${{clsVal === opt ? "checked" : ""}} />
        ${{CLASS_REVIEW_LABELS[opt] || opt}}
      </label>
    `).join("");

    const confName = "conf_" + it.sample_id;
    const confVal = rev.review_confidence || "";
    const confPills = BOOTSTRAP.confidence_options.map(opt => `
      <label class="conf-pill ${{confVal === opt ? "sel-" + opt : ""}}">
        <input type="radio" name="${{confName}}" data-sid="${{it.sample_id}}" data-field="review_confidence" value="${{opt}}" ${{confVal === opt ? "checked" : ""}} />
        ${{CONFIDENCE_LABELS[opt] || opt}}
      </label>
    `).join("");

    const missAcc = missingForAccept(rev);
    const missRej = missingForReject(rev);
    const canAccept = missAcc.length === 0;
    const canReject = missRej.length === 0 || dec === "rejected";
    const gateHints = [];
    if (!canAccept && dec !== "accepted") gateHints.push("Accept needs: " + missAcc.join(", "));
    if (missRej.length > 0 && dec !== "rejected") gateHints.push("Reject needs: " + missRej.join(", "));

    const tagBoxes = BOOTSTRAP.tags.map(t => {{
      const isChk = (rev.tags || []).includes(t);
      return `<label class="check-item ${{isChk ? "tag-checked" : ""}}"><input type="checkbox" data-sid="${{it.sample_id}}" data-tag="${{t}}" ${{isChk ? "checked" : ""}} /> ${{TAG_LABELS[t] || t}}</label>`;
    }}).join("");

    const pairHtml = it.pair_id ? `
      <div class="field">
        <label>Visible change in pair (${{it.pair_id}})</label>
        <select data-sid="${{it.sample_id}}" data-field="visible_change">
          ${{["uncertain","none_observed","suspected","clear"].map(o => `<option value="${{o}}" ${{rev.visible_change===o?"selected":""}}>${{o}}</option>`).join("")}}
        </select>
      </div>
      <div class="field">
        <label>Pair status</label>
        <select data-sid="${{it.sample_id}}" data-field="pair_status">
          ${{["pending","approved","rejected"].map(o => `<option value="${{o}}" ${{rev.pair_status===o?"selected":""}}>${{o}}</option>`).join("")}}
        </select>
      </div>
    ` : "";

    const pairMeta = it.pair_metrics ? ` | <b>Pair:</b> Δt=${{fmtNum(it.pair_metrics.delta_days,2)}}d, dx=${{fmtNum(it.pair_metrics.shift_dx_m,1)}}m, dy=${{fmtNum(it.pair_metrics.shift_dy_m,1)}}m, RMSE=${{fmtNum(it.pair_metrics.coregistration_rmse_m,1)}}m` : "";
    const cbersMeta = it.sensor_id === "cbers" ? ` | <b>Native DN:</b> [${{it.cbers_native_dn_min ?? "n/a"}}, ${{it.cbers_native_dn_max ?? "n/a"}}] | <b>SAM:</b> ${{fmtNum(it.sam_mean_deg,2)}}° | <b>ERGAS:</b> ${{fmtNum(it.ergas,2)}}` : "";

    const radioName = "dec_" + it.sample_id;
    const escapedFolder = it.paths.aoi_folder.replace(/\\\\/g, "\\\\\\\\").replace(/'/g, "\\\\'");
    const partner = PAIR_PARTNER_BY_SID[it.sample_id];
    const copyPairBtnHtml = (partner && it.class_candidate !== "negative")
      ? `<button class="pair-copy-btn" onclick="copyPairMask('${{it.sample_id}}')" title="Copy mining_mask.gpkg polygons from ${{partner.sample_id}}">Copy mask from ${{partner.sensor_id.toUpperCase()}}</button>`
      : "";
    const mcInfo = MASK_COUNTS[it.sample_id] || null;
    const maskBadgeHtml = (mcInfo && (mcInfo.mining_polygons > 0 || mcInfo.cloud_polygons > 0))
      ? `<span class="badge ${{dec === "accepted" ? "pos" : "sub"}}" title="Drawn QGIS vector polygons detected on disk">${{mcInfo.mining_polygons > 0 ? `QGIS: ${{mcInfo.mining_polygons}} mining` : ""}}${{mcInfo.mining_polygons > 0 && mcInfo.cloud_polygons > 0 ? " + " : ""}}${{mcInfo.cloud_polygons > 0 ? `${{mcInfo.cloud_polygons}} cloud` : ""}}</span>`
      : "";
    card.innerHTML = `
      <div class="card-head">
        <div class="sid">${{it.sample_id}} <span class="stac-sub">(${{it.stac_item_id}})</span></div>
        <div class="badges">
          <span class="badge ${{it.sensor_id}}">${{it.sensor_id.toUpperCase()}}</span>
          <span class="badge">${{it.split}}</span>
          <span class="badge ${{it.class_candidate === "positive" ? "pos" : "neg"}}">${{it.class_candidate}} (${{it.source_type}})</span>
          ${{maskBadgeHtml}}
          ${{it.pair_id ? `<span class="badge pair">${{it.pair_id}}</span>` : ""}}
          ${{it.scene_substituted ? `<span class="badge sub">SCENE SUBSTITUTED</span>` : ""}}
          <span class="badge">Date: ${{it.acquisition_datetime.slice(0,10)}}</span>
        </div>
      </div>
      <div class="grid-body">
        <div>
          <div class="previews">${{prevBoxes.join("")}}</div>
          <div class="meta-line">
            <b>NoData:</b> ${{fmtPct(it.nodata_fraction)}} |
            <b>Numeric validity (~N):</b> ${{fmtPct(it.numeric_valid_fraction)}} |
            <b>Clouds:</b> ${{it.cloud_shadow_fraction === null || it.cloud_shadow_fraction === undefined ? "<i>pending</i>" : fmtPct(it.cloud_shadow_fraction)}} |
            <b>Final validity (V):</b> ${{it.valid_fraction === null || it.valid_fraction === undefined ? "<i>pending</i>" : fmtPct(it.valid_fraction)}}
            <span class="badge">${{it.atmospheric_review_status}}</span>${{cbersMeta}}${{pairMeta}}
          </div>
          <div class="path-row">
            <span class="path-label">AOI Folder (QGIS):</span>
            <span class="path-code">${{it.paths.aoi_folder}}</span>
            <button class="qgis-btn" onclick="openInQgis('${{it.sample_id}}')">Open in QGIS</button>
            ${{copyPairBtnHtml}}
            <button onclick="copyText('${{escapedFolder}}')">Copy path</button>
          </div>
          <div class="path-row">
            <span class="path-label">Files in folder:</span>
            <span class="path-code">${{it.class_candidate === "negative"
              ? it.attempt_id + ".tif | cloud_mask.gpkg | mining_mask.tif (ALL-ZEROS)"
              : it.attempt_id + ".tif | cloud_mask.gpkg | mining_mask.gpkg | mining_mask.tif"}}</span>
          </div>
        </div>
        <div class="controls">
          <div class="field full">
            <label>Cloud Status (cloud_status)<span class="req-star">*</span></label>
            <div class="radio-group">${{cloudPills}}</div>
            <div class="check-row" style="margin-top: 4px;">
              <label class="check-item">
                <input type="checkbox" data-sid="${{it.sample_id}}" data-field="has_manual_qgis_mask" ${{rev.has_manual_qgis_mask ? "checked" : ""}} />
                Manual QGIS cloud mask drawn ${{it.cloud_mask_detected ? "(detected)" : ""}}
              </label>
            </div>
          </div>

          <div class="field full">
            <label>Class Review (candidate_class_review)<span class="req-star">*</span></label>
            <div class="radio-group">${{classPills}}</div>
          </div>

          <div class="field full">
            <label>Review Confidence (review_confidence)<span class="req-star">*</span></label>
            <div class="radio-group">${{confPills}}</div>
          </div>

          <div class="field">
            <label>Rejection Reason (rejection_reason)<span class="req-star">*</span></label>
            <select data-sid="${{it.sample_id}}" data-field="rejection_reason" ${{isAccepted ? "disabled" : ""}}>${{reasonOpts}}</select>
          </div>
          <div class="field">
            <label>Target Visibility (target_visibility)</label>
            <select data-sid="${{it.sample_id}}" data-field="target_visibility">
              ${{BOOTSTRAP.target_visibility_options.map(o => `<option value="${{o}}" ${{rev.target_visibility===o?"selected":""}}>${{o}}</option>`).join("")}}
            </select>
          </div>

          <div class="field full">
            <label>AOI Decision (select one)</label>
            <div class="radio-group">
              <label class="radio-pill ${{dec === "accepted" ? "sel-accepted" : ""}} ${{(!canAccept && dec !== "accepted") ? "disabled-pill" : ""}}" title="${{canAccept ? "Accept scene" : "Missing: " + missAcc.join(", ")}}">
                <input type="radio" name="${{radioName}}" data-sid="${{it.sample_id}}" data-field="decision" value="accepted" ${{dec === "accepted" ? "checked" : ""}} ${{(!canAccept && dec !== "accepted") ? "disabled" : ""}} />
                ✓ Accepted
              </label>
              <label class="radio-pill ${{dec === "rejected" ? "sel-rejected" : ""}} ${{!canReject ? "disabled-pill" : ""}}" title="${{canReject ? "Reject scene" : "Missing: " + missRej.join(", ")}}">
                <input type="radio" name="${{radioName}}" data-sid="${{it.sample_id}}" data-field="decision" value="rejected" ${{dec === "rejected" ? "checked" : ""}} ${{!canReject ? "disabled" : ""}} />
                ✕ Rejected
              </label>
              <label class="radio-pill ${{dec === "pending" ? "sel-pending" : ""}}">
                <input type="radio" name="${{radioName}}" data-sid="${{it.sample_id}}" data-field="decision" value="pending" ${{dec === "pending" ? "checked" : ""}} />
                • Pending
              </label>
            </div>
            ${{gateHints.length ? `<div class="req-hint">${{gateHints.join(" · ")}}</div>` : ""}}
          </div>
          ${{pairHtml}}
          <div class="field full">
            <label>Quick Observations (tags)</label>
            <div class="check-row">${{tagBoxes}}</div>
          </div>
          <div class="field full">
            <label>Notes (review_note)</label>
            <textarea rows="2" data-sid="${{it.sample_id}}" data-field="review_note" placeholder="Notes on clouds, mining target, coregistration, or scene quality...">${{rev.review_note || ""}}</textarea>
          </div>
        </div>
      </div>
    `;
    container.appendChild(card);
  }}
}}

const MODAL = {{
  open: false,
  sid: "",
  previews: [],
  idx: 0,
  scale: 1,
  tx: 0,
  ty: 0,
  dragging: false,
  dragStartX: 0,
  dragStartY: 0,
  startTx: 0,
  startTy: 0
}};

function _getItemPreviews(it) {{
  const out = [];
  if (!it || !it.previews) return out;
  if (it.previews.rgb) out.push({{ src: it.previews.rgb, cap: "RGB (2–98% stretch)" }});
  if (it.previews.fcc) out.push({{ src: it.previews.fcc, cap: "False Color (NIR-R-G)" }});
  if (it.previews.overlay) out.push({{ src: it.previews.overlay, cap: "Overlay (Red=NoData, Yellow=V=0)" }});
  if (it.previews.gs_before_after) out.push({{ src: it.previews.gs_before_after, cap: "Gram-Schmidt Before vs After" }});
  return out;
}}

function applyModalTransform() {{
  const img = document.getElementById("modalImg");
  img.style.transform = `translate(${{MODAL.tx}}px, ${{MODAL.ty}}px) scale(${{MODAL.scale}})`;
  img.classList.toggle("pixelated", MODAL.scale >= 2.5);
  document.getElementById("modalZoomLabel").textContent = Math.round(MODAL.scale * 100) + "%";
}}

function updateModalImage() {{
  const cur = MODAL.previews[MODAL.idx];
  if (!cur) return;
  document.getElementById("modalImg").src = cur.src;
  document.getElementById("modalTitle").textContent =
    `${{MODAL.sid}} — ${{cur.cap}} (${{MODAL.idx + 1}}/${{MODAL.previews.length}})`;
  document.getElementById("btnZoomPrev").disabled = MODAL.previews.length <= 1;
  document.getElementById("btnZoomNext").disabled = MODAL.previews.length <= 1;
  applyModalTransform();
}}

function zoomModalBy(factor, clientX, clientY) {{
  const stage = document.getElementById("modalStage");
  const rect = stage.getBoundingClientRect();
  const cx = (clientX !== undefined ? clientX : rect.left + rect.width / 2) - (rect.left + rect.width / 2);
  const cy = (clientY !== undefined ? clientY : rect.top + rect.height / 2) - (rect.top + rect.height / 2);
  const nextScale = Math.min(12, Math.max(0.5, MODAL.scale * factor));
  const ratio = nextScale / MODAL.scale;
  MODAL.tx = cx - (cx - MODAL.tx) * ratio;
  MODAL.ty = cy - (cy - MODAL.ty) * ratio;
  MODAL.scale = nextScale;
  if (Math.abs(MODAL.scale - 1) < 0.02) {{
    MODAL.scale = 1;
    MODAL.tx = 0;
    MODAL.ty = 0;
  }}
  applyModalTransform();
}}

function resetModalZoom() {{
  MODAL.scale = 1;
  MODAL.tx = 0;
  MODAL.ty = 0;
  applyModalTransform();
}}

function openModal(sid, idx) {{
  const it = ITEM_BY_SID[sid];
  const previews = _getItemPreviews(it);
  if (!previews.length) return;
  MODAL.open = true;
  MODAL.sid = sid;
  MODAL.previews = previews;
  MODAL.idx = Math.max(0, Math.min(previews.length - 1, idx || 0));
  MODAL.scale = 1;
  MODAL.tx = 0;
  MODAL.ty = 0;
  updateModalImage();
  document.getElementById("imgModal").classList.add("open");
}}

function closeModal() {{
  MODAL.open = false;
  MODAL.dragging = false;
  document.getElementById("modalStage").classList.remove("dragging");
  document.getElementById("imgModal").classList.remove("open");
}}

function stepModalPreview(delta) {{
  if (!MODAL.previews.length) return;
  MODAL.idx = (MODAL.idx + delta + MODAL.previews.length) % MODAL.previews.length;
  updateModalImage();
}}

const _modalStage = document.getElementById("modalStage");
_modalStage.addEventListener("wheel", (ev) => {{
  if (!MODAL.open) return;
  ev.preventDefault();
  const factor = ev.deltaY < 0 ? 1.25 : 1 / 1.25;
  zoomModalBy(factor, ev.clientX, ev.clientY);
}}, {{ passive: false }});

_modalStage.addEventListener("mousedown", (ev) => {{
  if (ev.button !== 0) return;
  MODAL.dragging = true;
  MODAL.dragStartX = ev.clientX;
  MODAL.dragStartY = ev.clientY;
  MODAL.startTx = MODAL.tx;
  MODAL.startTy = MODAL.ty;
  _modalStage.classList.add("dragging");
}});

window.addEventListener("mousemove", (ev) => {{
  if (!MODAL.dragging) return;
  MODAL.tx = MODAL.startTx + (ev.clientX - MODAL.dragStartX);
  MODAL.ty = MODAL.startTy + (ev.clientY - MODAL.dragStartY);
  applyModalTransform();
}});

window.addEventListener("mouseup", () => {{
  if (!MODAL.dragging) return;
  MODAL.dragging = false;
  _modalStage.classList.remove("dragging");
}});

_modalStage.addEventListener("dblclick", (ev) => {{
  if (MODAL.scale > 1.1) {{
    resetModalZoom();
  }} else {{
    zoomModalBy(3.0, ev.clientX, ev.clientY);
  }}
}});

document.getElementById("btnZoomIn").addEventListener("click", () => zoomModalBy(1.4));
document.getElementById("btnZoomOut").addEventListener("click", () => zoomModalBy(1 / 1.4));
document.getElementById("btnZoomReset").addEventListener("click", resetModalZoom);
document.getElementById("btnZoomClose").addEventListener("click", closeModal);
document.getElementById("btnZoomPrev").addEventListener("click", () => stepModalPreview(-1));
document.getElementById("btnZoomNext").addEventListener("click", () => stepModalPreview(1));

document.addEventListener("keydown", (ev) => {{
  if (ev.key === "Escape") {{
    if (MODAL.open) closeModal();
    document.getElementById("cfgModal").classList.remove("open");
    return;
  }}
  if (!MODAL.open) return;
  if (ev.key === "+" || ev.key === "=") zoomModalBy(1.3);
  else if (ev.key === "-") zoomModalBy(1 / 1.3);
  else if (ev.key === "0") resetModalZoom();
  else if (ev.key === "ArrowLeft") stepModalPreview(-1);
  else if (ev.key === "ArrowRight") stepModalPreview(1);
}});

// Settings modal (goals per sensor/split/class + runtime aux_dir / QGIS config)
function renderCfgGoalsEditor(goalObj) {{
  const wrap = document.getElementById("cfgGoalsContainer");
  wrap.innerHTML = SENSORS_PRESENT.map(s => {{
    const rows = SPLITS_ORDER.map(sp => {{
      const g = (goalObj[s] && goalObj[s][sp]) || FULL_DATASET_GOALS[s][sp];
      const maxP = FULL_DATASET_GOALS[s][sp].pos;
      const maxN = FULL_DATASET_GOALS[s][sp].neg;
      return `
        <tr>
          <td class="row-lbl">${{sp}}</td>
          <td><input class="cfg-goal-input" type="number" min="0" max="${{maxP + maxN}}" data-gsensor="${{s}}" data-gsplit="${{sp}}" data-gcls="pos" value="${{g.pos}}" title="Pool available: ${{maxP}}" /></td>
          <td><input class="cfg-goal-input" type="number" min="0" max="${{maxP + maxN}}" data-gsensor="${{s}}" data-gsplit="${{sp}}" data-gcls="neg" value="${{g.neg}}" title="Pool available: ${{maxN}}" /></td>
        </tr>
      `;
    }}).join("");
    return `
      <div class="sensor-box" style="padding:8px;">
        <div class="sensor-box-title" style="font-size:12.5px;">${{SENSOR_DISPLAY[s] || s.toUpperCase()}}</div>
        <table class="cnt-table">
          <thead><tr><th>Split</th><th>pos</th><th>neg</th></tr></thead>
          <tbody>${{rows}}</tbody>
        </table>
      </div>
    `;
  }}).join("");
}}

function readCfgGoalsEditor() {{
  const out = cloneGoals(GOALS);
  document.querySelectorAll("#cfgGoalsContainer input.cfg-goal-input").forEach(inp => {{
    const s = inp.dataset.gsensor, sp = inp.dataset.gsplit, c = inp.dataset.gcls;
    out[s][sp][c] = Math.max(0, Number(inp.value) || 0);
  }});
  return out;
}}

document.getElementById("btnGoalFull").addEventListener("click", () => {{
  renderCfgGoalsEditor(cloneGoals(FULL_DATASET_GOALS));
}});

document.getElementById("btnGoalHalf").addEventListener("click", () => {{
  const half = {{}};
  for (const s of SENSORS_PRESENT) {{
    half[s] = {{}};
    for (const sp of SPLITS_ORDER) {{
      half[s][sp] = {{
        pos: Math.round(FULL_DATASET_GOALS[s][sp].pos / 2),
        neg: Math.round(FULL_DATASET_GOALS[s][sp].neg / 2)
      }};
    }}
  }}
  renderCfgGoalsEditor(half);
}});

document.getElementById("btnConfig").addEventListener("click", async () => {{
  renderCfgGoalsEditor(GOALS);
  try {{
    const resp = await fetch("/api/config");
    const data = await resp.json();
    document.getElementById("cfgAuxDir").value = data.aux_dir || "";
    document.getElementById("cfgQgisBin").value = (data.qgis && data.qgis.qgis_bin) || "";
    document.getElementById("cfgBasemap").checked = !data.basemap || data.basemap.enabled !== false;
    const layers = data.auxiliary_layers || [];
    document.getElementById("cfgAuxList").textContent = layers.length
      ? layers.map(l => `${{l.name}} (${{l.layer_type}}): ${{l.path}}`).join(" | ")
      : "No auxiliary layers detected in aux_dir.";
  }} catch (e) {{
    document.getElementById("cfgAuxList").textContent = "Server offline — goals will still save locally.";
  }}
  document.getElementById("cfgModal").classList.add("open");
}});

document.getElementById("btnCfgCancel").addEventListener("click", () => {{
  document.getElementById("cfgModal").classList.remove("open");
}});

document.getElementById("btnCfgSave").addEventListener("click", async () => {{
  GOALS = readCfgGoalsEditor();
  try {{ localStorage.setItem(GOALS_STORAGE_KEY, JSON.stringify(GOALS)); }} catch (e) {{}}
  renderStats();
  renderCards();
  try {{
    const resp = await fetch("/api/config", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{
        aux_dir: document.getElementById("cfgAuxDir").value.trim(),
        qgis_bin: document.getElementById("cfgQgisBin").value.trim(),
        basemap_enabled: document.getElementById("cfgBasemap").checked,
        goals: GOALS
      }})
    }});
    const data = await resp.json().catch(() => ({{}}));
    if (!resp.ok || !data.ok) throw new Error(data.error || ("HTTP " + resp.status));
    document.getElementById("cfgModal").classList.remove("open");
    toast("Settings & goals saved (" + (data.auxiliary_layers || []).length + " aux layer(s) active).");
  }} catch (e) {{
    document.getElementById("cfgModal").classList.remove("open");
    toast("Goals updated locally (server offline: " + e.message + ")");
  }}
}});

document.getElementById("cards").addEventListener("change", (ev) => {{
  const el = ev.target;
  const sid = el.dataset.sid;
  if (!sid) return;
  const rev = STATE.by_sample[sid];
  let triggerAutoSave = false;
  if (el.dataset.tag) {{
    const set = new Set(rev.tags || []);
    if (el.checked) set.add(el.dataset.tag); else set.delete(el.dataset.tag);
    rev.tags = Array.from(set);
    el.closest(".check-item").classList.toggle("tag-checked", el.checked);
  }} else if (el.dataset.field === "decision") {{
    if (el.value === "accepted") {{
      const miss = missingForAccept(rev);
      if (miss.length > 0) {{
        toast("Cannot accept yet — missing: " + miss.join(", "));
        renderCards();
        return;
      }}
    }} else if (el.value === "rejected") {{
      const miss = missingForReject(rev);
      if (miss.length > 0) {{
        toast("Cannot reject yet — missing: " + miss.join(", "));
        renderCards();
        return;
      }}
    }}
    const prevDecision = rev.decision || "pending";
    rev.decision = el.value;
    rev.rejected = (el.value === "rejected");
    rev.review_status = (el.value === "accepted") ? "approved" : el.value;
    if (prevDecision === "pending" && el.value !== "pending") {{
      recordSessionCompletion(sid);
    }}
    if (el.value === "accepted") {{
      rev.rejection_reason = null;
      if (isConfirmedNegative(ITEM_BY_SID[sid], rev) && rev.cloud_status !== "cloud_covered") {{
        rev.target_visibility = "negative";
      }}
      triggerAutoSave = true;
    }} else if (el.value === "rejected") {{
      if (rev.cloud_status !== "cloud_covered") {{
        rev.target_visibility = "negative";
      }}
      triggerAutoSave = true;
    }} else {{
      // Explicitly reverted to pending — also persist this change to disk.
      triggerAutoSave = true;
    }}
    renderCards();
  }} else if (el.dataset.field === "candidate_class_review") {{
    rev.candidate_class_review = el.value;
    if (el.value === "confirmed_negative" || el.value === "relabel_to_negative") {{
      if (rev.cloud_status !== "cloud_covered") {{
        rev.target_visibility = "negative";
      }}
    }} else if ((el.value === "confirmed_positive" || el.value === "relabel_to_positive") && rev.target_visibility === "negative") {{
      if (rev.cloud_status === "clear") rev.target_visibility = "clear";
      else if (rev.cloud_status === "haze_smoke" || rev.cloud_status === "cloudy") rev.target_visibility = "partial";
      else rev.target_visibility = "uncertain";
    }}
    renderCards();
  }} else if (el.dataset.field === "review_confidence") {{
    rev.review_confidence = el.value;
    renderCards();
  }} else if (el.dataset.field === "cloud_status") {{
    rev.cloud_status = el.value;
    rev.no_clouds = (el.value === "clear");
    if (el.value === "clear") {{
      rev.has_manual_qgis_mask = false;
      rev.target_visibility = (rev.candidate_class_review === "confirmed_negative" || rev.candidate_class_review === "relabel_to_negative")
        ? "negative" : "clear";
    }} else if (el.value === "haze_smoke" || el.value === "cloudy") {{
      rev.target_visibility = "partial";
    }} else if (el.value === "cloud_covered") {{
      const prevDecision = rev.decision || "pending";
      rev.target_visibility = "obstructed";
      rev.decision = "rejected";
      rev.rejected = true;
      rev.review_status = "rejected";
      if (!rev.rejection_reason) rev.rejection_reason = "EXCESS_CLOUD";
      if (prevDecision === "pending") recordSessionCompletion(sid);
      triggerAutoSave = true;
    }}
    renderCards();
  }} else if (el.dataset.field === "has_manual_qgis_mask") {{
    rev.has_manual_qgis_mask = el.checked;
    if (el.checked && rev.cloud_status === "clear") {{
      rev.cloud_status = "cloudy";
      rev.no_clouds = false;
      rev.target_visibility = "partial";
    }}
    renderCards();
  }} else if (el.dataset.field === "rejection_reason") {{
    if (rev.decision === "accepted") {{
      rev.rejection_reason = null;
    }} else {{
      rev.rejection_reason = el.value || null;
    }}
    renderCards();
  }} else if (el.type === "checkbox") {{
    rev[el.dataset.field] = el.checked;
  }} else {{
    rev[el.dataset.field] = el.value;
  }}
  MODIFIED_SIDS.add(sid);
  persistLocal();
  if (AUTO_SAVE_ENABLED) {{
    saveSingleSampleToServer(sid, !triggerAutoSave);
  }}
}});

let _noteSaveTimers = {{}};
document.getElementById("cards").addEventListener("input", (ev) => {{
  const el = ev.target;
  if (el.tagName === "TEXTAREA" && el.dataset.sid) {{
    const sid = el.dataset.sid;
    STATE.by_sample[sid][el.dataset.field] = el.value;
    MODIFIED_SIDS.add(sid);
    persistLocal();
    if (AUTO_SAVE_ENABLED) {{
      clearTimeout(_noteSaveTimers[sid]);
      _noteSaveTimers[sid] = setTimeout(() => saveSingleSampleToServer(sid, true), 450);
    }}
  }}
}});

function onFilterChange() {{
  CURRENT_PAGE = 1;
  renderCards();
}}

for (const id of ["fSearch","fSensor","fSplit","fClass","fDecision","fCloudStatus","fConfidence","fQueueMode","fHideRejected","fPairsOnly"]) {{
  document.getElementById(id).addEventListener("input", onFilterChange);
  document.getElementById(id).addEventListener("change", onFilterChange);
}}

document.getElementById("pageSizeSelect").addEventListener("change", (ev) => {{
  PAGE_SIZE = Number(ev.target.value) || 0;
  CURRENT_PAGE = 1;
  renderCards();
}});

function changePage(delta) {{
  CURRENT_PAGE += delta;
  renderCards();
  window.scrollTo({{ top: 0, behavior: "smooth" }});
}}
for (const suffix of ["Top", "Bottom"]) {{
  document.getElementById("btnPrev" + suffix).addEventListener("click", () => changePage(-1));
  document.getElementById("btnNext" + suffix).addEventListener("click", () => changePage(1));
}}

const revInp = document.getElementById("reviewerInput");
revInp.value = STATE.review_meta.reviewer_id || "";
revInp.addEventListener("input", () => {{ STATE.review_meta.reviewer_id = revInp.value; persistLocal(); }});

const decSel = document.getElementById("decisionSelect");
decSel.value = STATE.review_meta.decision || "PENDING";
decSel.addEventListener("change", () => {{ STATE.review_meta.decision = decSel.value; persistLocal(); }});

const AUTOSAVE_KEY = "dataset_review_autosave_" + BOOTSTRAP.run_id;
let AUTO_SAVE_ENABLED = (() => {{
  try {{
    const v = localStorage.getItem(AUTOSAVE_KEY);
    return v === null ? true : v === "true";
  }} catch (e) {{
    return true;
  }}
}})();

const chkAutoSave = document.getElementById("chkAutoSave");
chkAutoSave.checked = AUTO_SAVE_ENABLED;
chkAutoSave.closest(".check-item").classList.toggle("tag-checked", AUTO_SAVE_ENABLED);
chkAutoSave.addEventListener("change", () => {{
  AUTO_SAVE_ENABLED = chkAutoSave.checked;
  chkAutoSave.closest(".check-item").classList.toggle("tag-checked", AUTO_SAVE_ENABLED);
  try {{ localStorage.setItem(AUTOSAVE_KEY, String(AUTO_SAVE_ENABLED)); }} catch (e) {{}}
  toast(AUTO_SAVE_ENABLED ? "Auto-save enabled (saves on Accept/Reject)." : "Auto-save disabled.");
}});

let _saveInFlight = false;
let _saveQueued = false;

async function saveSingleSampleToServer(sid, silent = false) {{
  const rec = buildSampleRecord(sid);
  if (!rec) return;
  try {{
    const resp = await fetch("/api/review-sample", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify({{ sample: rec, review_meta: STATE.review_meta }})
    }});
    if (!resp.ok) throw new Error("HTTP " + resp.status);
    MODIFIED_SIDS.delete(sid);
    if (!silent) {{
      const ts = new Date().toLocaleTimeString([], {{ hour: "2-digit", minute: "2-digit", second: "2-digit" }});
      toast(`Saved ${{sid}} to disk (${{ts}})`);
    }}
    try {{
      if (window.parent && window.parent !== window) {{
        window.parent.postMessage({{ type: "geotools:reviewUpdated", sample_id: sid }}, "*");
      }}
    }} catch (e) {{}}
  }} catch (e) {{
    if (!silent) {{
      toast("Auto-save failed (local server offline — use Download JSON).");
    }}
  }}
}}

async function saveReviewToServer(isAuto = false) {{
  if (_saveInFlight) {{
    _saveQueued = true;
    return;
  }}
  _saveInFlight = true;
  try {{
    const resp = await fetch("/save-review", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json" }},
      body: JSON.stringify(buildExportPayload())
    }});
    if (!resp.ok) throw new Error("HTTP " + resp.status);
    MODIFIED_SIDS.clear();
    const ts = new Date().toLocaleTimeString([], {{ hour: "2-digit", minute: "2-digit", second: "2-digit" }});
    toast(isAuto ? `Auto-saved to disk (${{ts}})` : `Saved to human_review.json & CSV (${{ts}})!`);
  }} catch (e) {{
    toast(isAuto
      ? "Auto-save failed (local server offline — use Download JSON)."
      : "Local server not running. Use 'Download JSON' or run geo-tools/review_dataset.py serve.");
  }} finally {{
    _saveInFlight = false;
    if (_saveQueued) {{
      _saveQueued = false;
      saveReviewToServer(isAuto);
    }}
  }}
}}

async function syncStateFromServer() {{
  try {{
    const resp = await fetch("/api/review-state", {{ cache: "no-store" }});
    if (!resp.ok) throw new Error("HTTP " + resp.status);
    const data = await resp.json();
    if (data && data.ok && data.review) {{
      const revDoc = data.review;
      if (revDoc.review_meta && typeof revDoc.review_meta === "object") {{
        Object.assign(STATE.review_meta, revDoc.review_meta);
        revInp.value = STATE.review_meta.reviewer_id || "";
        decSel.value = STATE.review_meta.decision || "PENDING";
      }}
      for (const s of (revDoc.samples || [])) {{
        if (s && s.sample_id && STATE.by_sample[s.sample_id]) {{
          STATE.by_sample[s.sample_id] = normalizeSampleReview(
            Object.assign({{}}, STATE.by_sample[s.sample_id], s),
            ITEM_BY_SID[s.sample_id]
          );
        }}
      }}
      MASK_COUNTS = data.mask_counts || {{}};
      SERVER_SYNCED = true;
      persistLocal();
      renderCards();
    }}
  }} catch (e) {{
    SERVER_SYNCED = true;
  }}
}}

document.getElementById("btnSaveServer").addEventListener("click", () => saveReviewToServer(false));

function downloadBlob(content, filename, mime) {{
  const blob = new Blob([content], {{ type: mime }});
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
}}

document.getElementById("btnExportJson").addEventListener("click", () => {{
  downloadBlob(JSON.stringify(buildExportPayload(), null, 2) + "\\n", "human_review.json", "application/json");
  toast("Downloaded human_review.json!");
}});

document.getElementById("btnExportCsv").addEventListener("click", () => {{
  const p = buildExportPayload();
  const cols = [
    "sample_id","aoi_id","sensor_id","split","class_candidate","pair_id","stac_item_id","source_run",
    "decision","rejected","review_status","cloud_status","no_clouds","has_manual_qgis_mask",
    "rejection_reason","tags","target_visibility","candidate_class_review","review_confidence",
    "visible_change","pair_status","review_note"
  ];
  const esc = v => '"' + String(v ?? "").replace(/"/g, '""') + '"';
  const lines = [cols.join(",")];
  for (const s of p.samples) {{
    const row = Object.assign({{}}, s, {{ tags: (s.tags || []).join(";") }});
    lines.push(cols.map(c => esc(row[c])).join(","));
  }}
  downloadBlob(lines.join("\\n") + "\\n", "human_review.csv", "text/csv;charset=utf-8");
  toast("Downloaded human_review.csv!");
}});

document.getElementById("btnImportJson").addEventListener("click", () => document.getElementById("importFile").click());
document.getElementById("importFile").addEventListener("change", async (ev) => {{
  const file = ev.target.files[0];
  if (!file) return;
  const parsed = JSON.parse(await file.text());
  if (parsed.review_meta) Object.assign(STATE.review_meta, parsed.review_meta);
  for (const s of (parsed.samples || [])) {{
    if (STATE.by_sample[s.sample_id]) {{
      Object.assign(STATE.by_sample[s.sample_id], s);
      normalizeSampleReview(STATE.by_sample[s.sample_id], ITEM_BY_SID[s.sample_id]);
    }}
  }}
  revInp.value = STATE.review_meta.reviewer_id || "";
  decSel.value = STATE.review_meta.decision || "PENDING";
  persistLocal();
  renderCards();
  toast("Review JSON imported successfully!");
}});

renderStats();
renderCards();
syncStateFromServer();
</script>
</body>
</html>
"""
  path.write_text(html, encoding="utf-8")
