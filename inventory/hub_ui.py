"""Dark-theme English HTML/CSS/JS renderer for the geo-tools Inventory Hub."""

from __future__ import annotations


def render_inventory_hub_html() -> str:
  """Returns the self-contained single-page Inventory Hub HTML application."""
  return """<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>geo-tools Inventory Hub</title>
<style>
  :root, html[data-theme="dark"] {
    color-scheme: dark;
    --bg: #0b1120;
    --surface: #131c2e;
    --surface-2: #1a263d;
    --input-bg: #0e1626;
    --ink: #e2e8f0;
    --muted: #94a3b8;
    --border: #26354d;
    --border-strong: #384d6e;
    --header-bg: #070c17;
    --accent: #3b82f6;
    --accent-hover: #2563eb;
    --ok: #22c55e;
    --ok-bg: #0d2219;
    --ok-ink: #86efac;
    --danger: #ef4444;
    --danger-bg: #261217;
    --danger-ink: #fca5a5;
    --warn: #f59e0b;
    --warn-bg: #3b2a0e;
    --warn-ink: #fcd34d;
    --sky: #38bdf8;
    --purple: #c084fc;
    --badge-bg: #1e293b;
    --shadow: 0 2px 10px rgba(0, 0, 0, 0.35);
  }
  html[data-theme="light"] {
    color-scheme: light;
    --bg: #f1f5f9;
    --surface: #ffffff;
    --surface-2: #f8fafc;
    --input-bg: #ffffff;
    --ink: #0f172a;
    --muted: #475569;
    --border: #cbd5e1;
    --border-strong: #94a3b8;
    --header-bg: #0f172a;
    --accent: #2563eb;
    --accent-hover: #1d4ed8;
    --ok: #16a34a;
    --ok-bg: #dcfce7;
    --ok-ink: #166534;
    --danger: #dc2626;
    --danger-bg: #fee2e2;
    --danger-ink: #991b1b;
    --warn: #d97706;
    --warn-bg: #fef3c7;
    --warn-ink: #92400e;
    --sky: #0284c7;
    --purple: #7e22ce;
    --badge-bg: #e2e8f0;
    --shadow: 0 2px 8px rgba(15, 23, 42, 0.08);
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: var(--bg);
    color: var(--ink);
    font-size: 13px;
    line-height: 1.45;
  }
  header {
    background: var(--header-bg);
    color: #f8fafc;
    padding: 12px 20px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    border-bottom: 1px solid var(--border);
    position: sticky;
    top: 0;
    z-index: 30;
  }
  .brand { display: flex; align-items: center; gap: 10px; }
  .brand h1 { margin: 0; font-size: 16px; font-weight: 700; letter-spacing: 0.2px; }
  .brand .pill {
    font-size: 11px;
    padding: 2px 8px;
    border-radius: 999px;
    background: #1e293b;
    color: #7dd3fc;
    border: 1px solid #334155;
  }
  .header-actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  button {
    font-family: inherit;
    font-size: 12px;
    font-weight: 600;
    padding: 6px 12px;
    border-radius: 6px;
    border: 1px solid var(--border-strong);
    background: var(--surface-2);
    color: var(--ink);
    cursor: pointer;
    transition: background 0.15s, border-color 0.15s;
  }
  button:hover { border-color: var(--accent); }
  button.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
  button.primary:hover { background: var(--accent-hover); }
  button.success { background: var(--ok); border-color: var(--ok); color: #052e16; }
  button.danger { background: var(--danger-bg); border-color: var(--danger); color: var(--danger-ink); }
  button.sm { padding: 4px 8px; font-size: 11px; }
  button:disabled { opacity: 0.5; cursor: not-allowed; }
  input, select, textarea {
    font-family: inherit;
    font-size: 12px;
    background: var(--input-bg);
    color: var(--ink);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 6px 8px;
  }
  input:focus, select:focus, textarea:focus { outline: none; border-color: var(--accent); }
  .tabs {
    display: flex;
    gap: 4px;
    padding: 10px 20px 0;
    border-bottom: 1px solid var(--border);
    background: var(--surface);
    overflow-x: auto;
  }
  .tab {
    padding: 8px 14px;
    border-radius: 8px 8px 0 0;
    border: 1px solid transparent;
    border-bottom: none;
    background: transparent;
    color: var(--muted);
    font-weight: 600;
  }
  .tab.active {
    background: var(--bg);
    color: var(--ink);
    border-color: var(--border);
  }
  main { max-width: 1400px; margin: 0 auto; padding: 18px 20px 60px; }
  .panel { display: none; }
  .panel.active { display: block; }
  .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(380px, 1fr)); gap: 16px; }
  .grid-3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 12px; }
  .card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 14px 16px;
    box-shadow: var(--shadow);
    margin-bottom: 16px;
  }
  .card h2 {
    margin: 0 0 10px;
    font-size: 14px;
    font-weight: 700;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .card h3 { margin: 12px 0 8px; font-size: 13px; color: var(--muted); }
  .muted { color: var(--muted); font-size: 12px; }
  .row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 10px; }
  .field { display: flex; flex-direction: column; gap: 4px; min-width: 150px; flex: 1; }
  .field label { font-size: 11px; font-weight: 600; color: var(--muted); text-transform: uppercase; letter-spacing: 0.4px; }
  .check-row { display: flex; align-items: center; gap: 6px; font-size: 12px; cursor: pointer; }
  table { width: 100%; border-collapse: collapse; font-size: 12px; }
  th, td {
    text-align: left;
    padding: 7px 8px;
    border-bottom: 1px solid var(--border);
    vertical-align: middle;
  }
  th { color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: 0.4px; }
  .table-wrap { overflow-x: auto; max-height: 360px; overflow-y: auto; border: 1px solid var(--border); border-radius: 8px; }
  .badge {
    display: inline-block;
    padding: 2px 7px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 600;
    background: var(--badge-bg);
    color: var(--ink);
  }
  .badge.ok { background: var(--ok-bg); color: var(--ok-ink); }
  .badge.warn { background: var(--warn-bg); color: var(--warn-ink); }
  .badge.danger { background: var(--danger-bg); color: var(--danger-ink); }
  .chip-group { display: flex; flex-wrap: wrap; gap: 6px; }
  .chip {
    padding: 5px 10px;
    border-radius: 999px;
    border: 1px solid var(--border-strong);
    background: var(--surface-2);
    font-size: 12px;
    cursor: pointer;
    user-select: none;
  }
  .chip.active { background: var(--accent); border-color: var(--accent); color: #fff; }
  .kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 10px; margin-bottom: 14px; }
  .kpi {
    background: var(--surface-2);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 10px 12px;
  }
  .kpi .label { font-size: 11px; color: var(--muted); text-transform: uppercase; }
  .kpi .val { font-size: 22px; font-weight: 700; margin-top: 2px; }
  #mapCanvas {
    width: 100%;
    height: 360px;
    background: var(--input-bg);
    border: 1px solid var(--border);
    border-radius: 8px;
    display: block;
  }
  #toast {
    position: fixed;
    bottom: 18px;
    right: 20px;
    background: var(--surface-2);
    border: 1px solid var(--accent);
    color: var(--ink);
    padding: 10px 14px;
    border-radius: 8px;
    box-shadow: var(--shadow);
    z-index: 90;
    display: none;
    max-width: 460px;
  }
  .modal-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.65);
    display: none;
    align-items: center;
    justify-content: center;
    z-index: 60;
    padding: 16px;
  }
  .modal-backdrop.open { display: flex; }
  .modal {
    background: var(--surface);
    border: 1px solid var(--border-strong);
    border-radius: 10px;
    width: min(760px, 95vw);
    max-height: 82vh;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }
  .modal-head {
    padding: 12px 16px;
    border-bottom: 1px solid var(--border);
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  .modal-body { padding: 14px 16px; overflow-y: auto; flex: 1; }
  .file-item {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 6px 8px;
    border-bottom: 1px solid var(--border);
    cursor: pointer;
  }
  .file-item:hover { background: var(--surface-2); }
  .bar-row { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
  .bar-track { flex: 1; height: 10px; background: var(--input-bg); border-radius: 999px; overflow: hidden; }
  .bar-fill { height: 100%; background: var(--accent); border-radius: 999px; }
  code { background: var(--input-bg); padding: 2px 5px; border-radius: 4px; font-size: 11px; }
  .mb-picker {
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--input-bg);
    padding: 6px;
  }
  .mb-picker-chips {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
    margin-bottom: 5px;
  }
  .mb-sel-chip {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 11px;
    background: rgba(59, 130, 246, 0.18);
    border: 1px solid var(--accent);
    color: var(--text);
  }
  .mb-sel-chip button {
    all: unset;
    cursor: pointer;
    font-weight: 700;
    color: var(--text-muted);
    padding: 0 2px;
  }
  .mb-sel-chip button:hover { color: var(--danger); }
  .mb-picker-search {
    width: 100%;
    padding: 5px 8px;
    font-size: 12px;
    margin-bottom: 5px;
  }
  .mb-picker-list {
    max-height: 132px;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .mb-picker-opt {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 3px 6px;
    border-radius: 5px;
    font-size: 12px;
    cursor: pointer;
  }
  .mb-picker-opt:hover { background: var(--surface-2); }
  .mb-picker-opt input { width: auto; margin: 0; }
  .mb-filter-box {
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 10px 12px;
    margin-bottom: 10px;
    background: var(--surface-2);
  }
  .mb-filter-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
    gap: 8px;
    margin-bottom: 8px;
  }
</style>
</head>
<body>

<header>
  <div class="brand">
    <h1>geo-tools Inventory Hub</h1>
    <span class="pill">Satellite-Agnostic Builder</span>
  </div>
  <div class="header-actions">
    <button onclick="openConfigModal('load')">Load YAML</button>
    <button onclick="openConfigModal('save')">Save YAML</button>
    <button class="primary" onclick="runPreview()">Preview Inventory</button>
    <button class="success" onclick="runBuild()">Build Inventory</button>
    <button onclick="toggleTheme()">Theme</button>
  </div>
</header>

<div class="tabs">
  <button class="tab active" data-tab="sources" onclick="switchTab('sources')">1. Sources &amp; Metadata</button>
  <button class="tab" data-tab="mapbiomas" onclick="switchTab('mapbiomas')">MapBiomas Connectors</button>
  <button class="tab" data-tab="projection" onclick="switchTab('projection')">2. Projection &amp; Grid</button>
  <button class="tab" data-tab="metadata" onclick="switchTab('metadata')">3. Metadata &amp; Autofill</button>
  <button class="tab" data-tab="organization" onclick="switchTab('organization')">4. Splits &amp; Satellites</button>
  <button class="tab" data-tab="preview" onclick="switchTab('preview')">5. Preview, Map &amp; Export</button>
</div>

<main>
  <!-- TAB 1: SOURCES & METADATA -->
  <section id="tab-sources" class="panel active">
    <div class="card">
      <h2>
        <span>Inventory Identity &amp; Output</span>
      </h2>
      <div class="row">
        <div class="field">
          <label>Inventory Name</label>
          <input id="invName" type="text" onchange="syncBasicFields()" />
        </div>
        <div class="field" style="max-width:120px;">
          <label>Version</label>
          <input id="invVersion" type="text" onchange="syncBasicFields()" />
        </div>
        <div class="field" style="flex:2;">
          <label>Output Directory</label>
          <input id="invOutputDir" type="text" onchange="syncBasicFields()" />
        </div>
      </div>
    </div>

    <div class="card">
      <h2>
        <span>Input Geospatial Sources (Polygons, Points, Rasters)</span>
        <span class="muted">Add one or more .shp, .zip, .gpkg, .geojson, .csv, or .tif files</span>
      </h2>
      <div class="row">
        <input id="newSourcePath" type="text" style="flex:1;" placeholder="Path to shapefile (.shp/.zip), GeoPackage (.gpkg), GeoJSON, CSV, or GeoTIFF..." />
        <button onclick="openFileBrowser('source')">Browse Files</button>
        <button class="primary" onclick="addSourceFromInput()">+ Add Source</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>On</th>
              <th>Name</th>
              <th>File Path</th>
              <th>Role</th>
              <th>Class Label</th>
              <th>Priority</th>
              <th>Dissolve By</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody id="sourcesTableBody"></tbody>
        </table>
      </div>
    </div>

    <div class="card" id="inspectorCard" style="display:none;">
      <h2>
        <span id="inspectorTitle">Source Inspector</span>
        <span id="inspectorSummary" class="muted"></span>
      </h2>
      <div class="grid-2">
        <div>
          <h3>Metadata Columns (Select Columns to Keep &amp; Optional Renames)</h3>
          <div class="row">
            <button class="sm" onclick="toggleAllSourceColumns(true)">Keep All</button>
            <button class="sm" onclick="toggleAllSourceColumns(false)">Keep None</button>
            <label class="muted" style="margin-left:auto;">Layer (GPKG):</label>
            <select id="inspectorLayerSelect" onchange="changeActiveSourceLayer()"></select>
          </div>
          <div class="table-wrap" style="max-height:260px;">
            <table>
              <thead>
                <tr>
                  <th>Keep</th>
                  <th>Column</th>
                  <th>Rename To</th>
                  <th>Type</th>
                  <th>Unique / Nulls</th>
                  <th>Sample Values</th>
                </tr>
              </thead>
              <tbody id="inspectorColumnsBody"></tbody>
            </table>
          </div>
        </div>
        <div>
          <h3>Feature Filters (Include / Exclude Features)</h3>
          <div class="row">
            <select id="fltCol" style="flex:1;"></select>
            <select id="fltOp"></select>
            <input id="fltVal" type="text" placeholder="Value or path..." style="flex:1;" />
            <select id="fltMode">
              <option value="drop">Drop</option>
              <option value="tag_excluded">Tag Excluded</option>
            </select>
            <button class="sm primary" onclick="addFilterToActiveSource()">+ Add</button>
          </div>
          <div class="row">
            <button class="sm" onclick="openFileBrowser('filter')">Pick ID List File (.txt)</button>
            <span class="muted">Use <code>exclude_file</code> or <code>include_file</code> for text ID lists (like fluvial lists).</span>
          </div>
          <div class="table-wrap" style="max-height:190px;">
            <table>
              <thead>
                <tr><th>Column</th><th>Op</th><th>Value</th><th>Mode</th><th></th></tr>
              </thead>
              <tbody id="inspectorFiltersBody"></tbody>
            </table>
          </div>
        </div>
      </div>
      <h3>Sample Records</h3>
      <div class="table-wrap" style="max-height:220px;">
        <table id="inspectorSampleTable"></table>
      </div>
    </div>
  </section>

  <!-- TAB: MAPBIOMAS CONNECTORS -->
  <section id="tab-mapbiomas" class="panel">
    <div class="grid-2">
      <div class="card">
        <h2>
          <span>Monitor da Mineração — Official Filters &amp; WFS Download</span>
          <button class="sm" onclick="resetMonitorFilters()">Clear Filters</button>
        </h2>
        <p class="muted" style="margin-top:0;">
          Uses the exact official Monitor da Mineração filters (<code>viewparams</code> + <code>CQL_FILTER</code> + REST v2) for mining processes, SAG alerts, airstrips, and boundaries.
        </p>

        <div class="row">
          <div class="field" style="flex:2;">
            <label>WFS Layer</label>
            <select id="mbMonLayer" onchange="onMonitorLayerChanged()"></select>
          </div>
          <div class="field">
            <label>Format</label>
            <select id="mbMonFmt">
              <option value="geojson">GeoJSON (.geojson)</option>
              <option value="shapefile">Shapefile (.zip)</option>
            </select>
          </div>
          <div class="field" style="max-width:110px;">
            <label>Max Features</label>
            <input id="mbMonMax" type="number" value="500" min="1" />
          </div>
        </div>

        <div id="mbProcessFiltersPanel" class="mb-filter-box">
          <div class="row">
            <div class="field" style="flex:1;">
              <label>Mining Signal (Processos Minerários por Sinal de Mineração)</label>
              <select id="mbMonHasMining" onchange="updateMonitorFilterSummary()">
                <option value="">All (Todos)</option>
                <option value="Com Sinais de Mineração">Com Sinais de Mineração</option>
                <option value="Sem Sinais de Mineração">Sem Sinais de Mineração</option>
              </select>
            </div>
            <div class="field" style="flex:1;">
              <label>Territorial Cut (Recorte Territorial)</label>
              <select id="mbMonTerrCut" onchange="onTerritorialCutChanged()"></select>
            </div>
          </div>

          <div class="field" style="margin-bottom:10px;">
            <label style="display:flex; justify-content:space-between; align-items:center;">
              <span id="mbMonTerrLabel">Territory Selection</span>
              <span id="mbMonTerrStatus" class="muted"></span>
            </label>
            <div class="mb-picker">
              <div id="mbMonTerrChips" class="mb-picker-chips"></div>
              <input id="mbMonTerrSearch" class="mb-picker-search" placeholder="Search territories..." oninput="renderTerritorialList()" />
              <div id="mbMonTerrList" class="mb-picker-list"></div>
            </div>
          </div>

          <div class="grid-2" style="gap:10px; margin-bottom:10px;">
            <div class="field">
              <label style="display:flex; justify-content:space-between;">
                <span>Mining Phases (Fases dos Processos Minerários)</span>
                <span id="mbMonPhaseStatus" class="muted"></span>
              </label>
              <div class="mb-picker">
                <div id="mbMonPhaseChips" class="mb-picker-chips"></div>
                <input id="mbMonPhaseSearch" class="mb-picker-search" placeholder="Search phases..." oninput="renderPhaseList()" />
                <div id="mbMonPhaseList" class="mb-picker-list"></div>
              </div>
            </div>

            <div class="field">
              <label style="display:flex; justify-content:space-between;">
                <span>Substance (Substância)</span>
                <span id="mbMonSubStatus" class="muted"></span>
              </label>
              <div class="mb-picker">
                <div id="mbMonSubChips" class="mb-picker-chips"></div>
                <input id="mbMonSubSearch" class="mb-picker-search" placeholder="Search substances (e.g. Ouro, Zinco)..." oninput="renderSubstanceList()" />
                <div id="mbMonSubList" class="mb-picker-list"></div>
              </div>
            </div>
          </div>

          <div class="field" style="margin-bottom:10px;">
            <label>Procedural Inconsistency Signs (Sinais de Inconsistência Processual)</label>
            <div id="mbMonIllegalityChips" class="chip-group"></div>
          </div>

          <div class="mb-filter-grid">
            <div class="field">
              <label>Temporal Inconsistency</label>
              <select id="mbMonTemporal" onchange="updateMonitorFilterSummary()">
                <option value="">Any</option>
                <option value="Sim">Sim</option>
                <option value="Não">Não</option>
              </select>
            </div>
            <div class="field">
              <label>Mining Overflow (Transbordo)</label>
              <select id="mbMonOverflow" onchange="updateMonitorFilterSummary()">
                <option value="">Any</option>
                <option value="Sim">Sim</option>
                <option value="Não">Não</option>
              </select>
            </div>
            <div class="field">
              <label>CFEM Collection</label>
              <select id="mbMonCfem" onchange="updateMonitorFilterSummary()">
                <option value="">Any</option>
                <option value="Sim">Sim</option>
                <option value="Não">Não</option>
              </select>
            </div>
            <div class="field">
              <label>MEND (Expected Undetected)</label>
              <select id="mbMonMend" onchange="updateMonitorFilterSummary()">
                <option value="">Any</option>
                <option value="Sim">Sim</option>
                <option value="Não">Não</option>
              </select>
            </div>
            <div class="field">
              <label>Usage Permit (Guia de Utilização)</label>
              <select id="mbMonGuia" onchange="updateMonitorFilterSummary()">
                <option value="">Any</option>
                <option value="Sim">Sim</option>
                <option value="Não">Não</option>
              </select>
            </div>
          </div>

          <div class="row" style="margin-bottom:0;">
            <div class="field" style="max-width:120px;">
              <label>Process Year (From)</label>
              <input id="mbMonMinYear" type="number" min="1934" max="2030" placeholder="1934" oninput="updateMonitorFilterSummary()" />
            </div>
            <div class="field" style="max-width:120px;">
              <label>Process Year (To)</label>
              <input id="mbMonMaxYear" type="number" min="1934" max="2030" placeholder="2026" oninput="updateMonitorFilterSummary()" />
            </div>
            <div class="field" style="flex:2;">
              <label>Holder Name or Process Number (Titular ou N° Processo)</label>
              <input id="mbMonSearch" type="text" placeholder="e.g. VALE S.A. or 850001/2023" oninput="updateMonitorFilterSummary()" />
            </div>
          </div>
        </div>

        <details style="margin-bottom:10px;">
          <summary class="muted" style="cursor:pointer; font-size:12px;">Advanced: Optional Raw CQL_FILTER</summary>
          <div class="field" style="margin-top:6px;">
            <input id="mbMonCql" placeholder="e.g. area_ha >= 10" />
          </div>
        </details>

        <div id="mbMonFilterSummary" class="muted" style="font-size:11px; margin-bottom:8px;">Active filters: none (all records)</div>

        <div class="row">
          <button class="primary" onclick="downloadMonitorLayer(true)">Download &amp; Add to Inventory</button>
          <button onclick="downloadMonitorLayer(false)">Download Only</button>
        </div>
        <div id="mbMonResult" class="muted"></div>

        <h3>Monitor da Mineração — Live REST v2 Statistics</h3>
        <div class="row">
          <select id="mbMonStatKind" onchange="renderMonitorMetrics()">
            <option value="processes">Mining Processes</option>
            <option value="alerts">Garimpo Alerts (SAG)</option>
          </select>
          <select id="mbMonStatMetric" style="flex:1;"></select>
          <button class="sm primary" onclick="fetchMonitorStats()">Fetch Stats (JSON + CSV)</button>
        </div>
        <label class="check-row" style="font-size:12px;">
          <input id="mbMonStatsApplyFilters" type="checkbox" checked />
          Apply active process filters above to live REST v2 statistics
        </label>
      </div>

      <div class="card">
        <h2>MapBiomas Brasil — Public API &amp; GCS Downloads</h2>
        <p class="muted" style="margin-top:0;">
          Queries <code>prd.plataforma.mapbiomas.org/api/v1/brazil</code> (<code>tenant-id: mapbiomas</code>) for public GEE asset IDs, territory/overlay Shapefiles from GCS, and live area statistics.
        </p>
        <div class="row">
          <button class="sm" onclick="loadBrasilCatalog('themes')">Themes</button>
          <button class="sm" onclick="loadBrasilCatalog('subthemes')">Subthemes + GEE Assets</button>
          <button class="sm" onclick="loadBrasilCatalog('territory_categories')">Territory Categories</button>
          <button class="sm" onclick="loadBrasilCatalog('layer_types')">Overlay Layer Types</button>
        </div>

        <h3>Download Territory or Overlay Shapefile (.zip via GCS)</h3>
        <div class="row">
          <select id="mbBrDlKind">
            <option value="territory">Territory Category (by categoryId, e.g. 4 = Biomes)</option>
            <option value="layer">Overlay Layer (by typeKey, e.g. processos-minerais)</option>
          </select>
          <input id="mbBrDlId" placeholder="ID or typeKey (e.g. 4 or processos-minerais)" style="flex:1;" />
          <button class="sm primary" onclick="downloadBrasilVector(true)">Download &amp; Add</button>
        </div>

        <h3>Fetch Live Area / Transition / Ranking Statistics</h3>
        <div class="row">
          <select id="mbBrStatMetric"></select>
          <input id="mbBrStatParams" style="flex:1;" placeholder='Query JSON, e.g. {"territoryId":1,"subthemeKey":"mining_mined-substance-96k86r"}' />
          <button class="sm primary" onclick="fetchBrasilStats()">Fetch Stats</button>
        </div>
        <div id="mbBrResult" class="muted"></div>
      </div>
    </div>

    <div class="card">
      <h2>
        <span id="mbOutputTitle">Connector Response / Statistics Preview</span>
        <span id="mbOutputSaved" class="muted"></span>
      </h2>
      <pre id="mbJsonOut" style="background:var(--input-bg); border:1px solid var(--border); border-radius:8px; padding:10px; max-height:320px; overflow:auto; font-size:11px;">Use the Monitor da Mineração or MapBiomas Brasil controls above to query live statistics, catalogs, or download shapefiles.</pre>
    </div>
  </section>

  <!-- TAB 2: PROJECTION & GRID -->
  <section id="tab-projection" class="panel">
    <div class="card">
      <h2>Coordinate Reference System (Projection)</h2>
      <div class="row">
        <div class="field" style="flex:2;">
          <label>Projection Preset</label>
          <select id="crsPreset" onchange="applyCrsPreset()"></select>
        </div>
        <div class="field">
          <label>Target CRS (EPSG / WKT)</label>
          <input id="projCrs" type="text" onchange="syncProjection()" />
        </div>
        <div class="field" style="max-width:140px;">
          <label>AOI ID Prefix</label>
          <input id="projPrefix" type="text" onchange="syncProjection()" />
        </div>
      </div>
    </div>

    <div class="card">
      <h2>Spatialization / AOI Construction Mode</h2>
      <div class="chip-group" style="margin-bottom:14px;">
        <div class="chip" data-aoi-mode="grid" onclick="setAoiMode('grid')">Spatial Grid / Quadtree</div>
        <div class="chip" data-aoi-mode="direct_geometry" onclick="setAoiMode('direct_geometry')">Direct Feature Geometries</div>
        <div class="chip" data-aoi-mode="bounding_box" onclick="setAoiMode('bounding_box')">Square Bounding Boxes</div>
      </div>
      <div class="row">
        <div class="field">
          <label>Grid Cell Size (CRS units, e.g. 3840 m)</label>
          <input id="projCellSize" type="number" step="any" onchange="syncProjection()" />
        </div>
        <div class="field">
          <label>Grid Origin X</label>
          <input id="projOriginX" type="number" step="any" onchange="syncProjection()" />
        </div>
        <div class="field">
          <label>Grid Origin Y</label>
          <input id="projOriginY" type="number" step="any" onchange="syncProjection()" />
        </div>
        <div class="field">
          <label>Block Cells Per Side (Grouping)</label>
          <input id="projBlockCells" type="number" min="1" onchange="syncProjection()" />
        </div>
      </div>
      <div class="row">
        <div class="field" style="max-width:260px;">
          <label>Point Buffer Half-Side (Direct/BBox mode)</label>
          <input id="projPointBuf" type="number" step="any" onchange="syncProjection()" />
        </div>
        <label class="check-row" style="margin-top:16px;">
          <input id="projClipBoundary" type="checkbox" onchange="syncProjection()" />
          Clip AOIs to Boundary Layer (if a boundary source is added)
        </label>
      </div>
    </div>
  </section>

  <!-- TAB 3: METADATA & AUTOFILL -->
  <section id="tab-metadata" class="panel">
    <div class="card">
      <h2>Source Metadata Propagation</h2>
      <label class="check-row" style="margin-bottom:10px;">
        <input id="metaCarryAll" type="checkbox" onchange="syncMetadataCarry()" />
        Carry all kept source metadata columns onto every AOI (aggregated when multiple features intersect a grid cell)
      </label>
      <div class="field">
        <label>Or specify exact source columns to carry (comma-separated)</label>
        <input id="metaCarryCols" type="text" placeholder="e.g. processo, uf, substancia, fase" onchange="syncMetadataCarry()" />
      </div>
      <div id="discoveredColsChips" class="chip-group" style="margin-top:10px;"></div>
    </div>

    <div class="card">
      <h2>
        <span>Automatic Metadata Autofill Rules</span>
        <span class="muted">Populate geometric, spatial, provenance, constant, or template fields</span>
      </h2>
      <div class="chip-group" style="margin-bottom:12px;">
        <button class="sm" onclick="addQuickAutofill('area_ha', 'area_ha')">+ Area (ha)</button>
        <button class="sm" onclick="addQuickAutofill('area_km2', 'area_km2')">+ Area (km²)</button>
        <button class="sm" onclick="addQuickAutofill('centroid_lon', 'centroid_lon')">+ WGS84 Lon</button>
        <button class="sm" onclick="addQuickAutofill('centroid_lat', 'centroid_lat')">+ WGS84 Lat</button>
        <button class="sm" onclick="addQuickAutofill('bounds_str', 'bounds')">+ Bounds</button>
        <button class="sm" onclick="addQuickAutofill('created_at_utc', 'created_at_utc')">+ UTC Timestamp</button>
        <button class="sm" onclick="addQuickAutofill('selection_status', 'constant', 'candidate')">+ Status Constant</button>
        <button class="sm" onclick="addQuickAutofill('sample_tag', 'template', '{class_label}_{split}')">+ Template Field</button>
      </div>
      <div class="row">
        <input id="afCol" type="text" placeholder="Target column name" style="flex:1;" />
        <select id="afGen" style="flex:1;"></select>
        <input id="afVal" type="text" placeholder="Constant value / template / fallback" style="flex:1;" />
        <input id="afSrcCol" type="text" placeholder="Source col (for copy_column)" style="flex:1;" />
        <label class="check-row"><input id="afMissingOnly" type="checkbox" /> Only if missing</label>
        <button class="primary sm" onclick="addAutofillRule()">+ Add Rule</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr><th>Target Column</th><th>Generator</th><th>Value / Template</th><th>Source Column</th><th>Only If Missing</th><th></th></tr>
          </thead>
          <tbody id="autofillTableBody"></tbody>
        </table>
      </div>
    </div>
  </section>

  <!-- TAB 4: ORGANIZATION & SATELLITES -->
  <section id="tab-organization" class="panel">
    <div class="grid-2">
      <div class="card">
        <h2>Dataset Split Organization</h2>
        <div class="chip-group" style="margin-bottom:12px;">
          <div class="chip" data-org-mode="single" onclick="setOrgMode('single')">All Together (Single)</div>
          <div class="chip" data-org-mode="train_val_test" onclick="setOrgMode('train_val_test')">Train / Val / Test</div>
          <div class="chip" data-org-mode="custom" onclick="setOrgMode('custom')">Custom Organization</div>
        </div>

        <div id="orgTvtBox">
          <h3>Select Splits &amp; Ratios</h3>
          <div class="row">
            <label class="check-row"><input type="checkbox" id="chkTrain" onchange="syncTvtSplits()" /> train</label>
            <input type="number" id="ratioTrain" step="0.05" min="0" max="1" style="width:80px;" onchange="syncTvtSplits()" />
            <label class="check-row"><input type="checkbox" id="chkVal" onchange="syncTvtSplits()" /> val</label>
            <input type="number" id="ratioVal" step="0.05" min="0" max="1" style="width:80px;" onchange="syncTvtSplits()" />
            <label class="check-row"><input type="checkbox" id="chkTest" onchange="syncTvtSplits()" /> test</label>
            <input type="number" id="ratioTest" step="0.05" min="0" max="1" style="width:80px;" onchange="syncTvtSplits()" />
          </div>
        </div>

        <div id="orgCustomBox" style="display:none;">
          <h3>Custom Splits (By Ratios or Existing Metadata Column)</h3>
          <div class="field" style="margin-bottom:10px;">
            <label>Optional: Split Directly by Existing Column (leave blank to use custom ratios)</label>
            <input id="orgSplitByCol" type="text" placeholder="e.g. uf, biome, region" onchange="syncOrgOptions()" />
          </div>
          <div class="row">
            <input id="customSplitName" type="text" placeholder="Split name (e.g. fold_1)" />
            <input id="customSplitRatio" type="number" step="0.05" value="0.25" style="width:90px;" />
            <button class="sm primary" onclick="addCustomSplit()">+ Add Split</button>
          </div>
          <div id="customSplitsList" class="chip-group" style="margin-bottom:10px;"></div>
        </div>

        <h3>Spatial Anti-Leakage &amp; Export Layout</h3>
        <div class="row">
          <label class="check-row">
            <input id="orgGroupExcl" type="checkbox" onchange="syncOrgOptions()" />
            Keep spatial groups exclusive to one split (prevent spatial leakage)
          </label>
        </div>
        <div class="row">
          <div class="field">
            <label>Min Distance Between Splits (CRS units)</label>
            <input id="orgMinDist" type="number" step="100" onchange="syncOrgOptions()" />
          </div>
          <div class="field">
            <label>Stratify By Column</label>
            <input id="orgStratify" type="text" placeholder="class_label" onchange="syncOrgOptions()" />
          </div>
          <div class="field" style="max-width:100px;">
            <label>Seed</label>
            <input id="orgSeed" type="number" onchange="syncOrgOptions()" />
          </div>
        </div>
        <div class="field">
          <label>Output Layer / CSV Layout</label>
          <select id="orgLayerLayout" onchange="syncOrgOptions()">
            <option value="unified">Unified (single aois layer with split &amp; sensor columns)</option>
            <option value="by_split">Separate GPKG layers &amp; CSVs per split</option>
            <option value="by_sensor">Separate GPKG layers &amp; CSVs per sensor</option>
            <option value="by_split_and_sensor">Separate layers &amp; CSVs by split AND sensor</option>
          </select>
        </div>
      </div>

      <div class="card">
        <h2>
          <span>Satellites / Sensors (Target Assignment)</span>
          <label class="check-row">
            <input id="sensorsEnabled" type="checkbox" onchange="toggleSensorsEnabled()" />
            Enable Sensor Assignment
          </label>
        </h2>
        <p class="muted" style="margin-top:0;">
          Satellite-agnostic planning: assigns target sensors and cross-sensor pairs in the manifest without downloading imagery.
        </p>

        <div id="sensorsBody">
          <h3>Predefined Satellites &amp; Tile Sources</h3>
          <div id="sensorPresetChips" class="chip-group" style="margin-bottom:12px;"></div>

          <h3>Add Custom Sensor</h3>
          <div class="row">
            <input id="customSensorId" type="text" placeholder="sensor_id (e.g. spot6)" style="flex:1;" />
            <input id="customSensorName" type="text" placeholder="Display Name" style="flex:1;" />
            <input id="customSensorRes" type="number" step="any" placeholder="GSD (m)" style="width:90px;" />
            <button class="sm primary" onclick="addCustomSensor()">+ Add</button>
          </div>

          <h3>Active Sensors &amp; Allocation Weights</h3>
          <div class="table-wrap" style="max-height:200px; margin-bottom:12px;">
            <table>
              <thead>
                <tr><th>Sensor</th><th>GSD (m)</th><th>Bands</th><th>Weight</th><th></th></tr>
              </thead>
              <tbody id="activeSensorsBody"></tbody>
            </table>
          </div>

          <div class="row">
            <div class="field">
              <label>Assignment Strategy</label>
              <select id="sensorStrategy" onchange="syncSensorOptions()">
                <option value="split_proportion">Split Proportionally (1 sensor per AOI)</option>
                <option value="paired_test">Paired Test Splits + Proportional Others (CBERS/Sentinel style)</option>
                <option value="duplicate_all">All Selected Sensors for Every AOI</option>
              </select>
            </div>
          </div>
          <div class="row" id="pairedOptionsRow">
            <div class="field">
              <label>Paired Splits (comma-separated)</label>
              <input id="sensorPairedSplits" type="text" placeholder="test" onchange="syncSensorOptions()" />
            </div>
            <div class="field" style="max-width:150px;">
              <label>Paired Fraction (0..1)</label>
              <input id="sensorPairedFrac" type="number" min="0" max="1" step="0.05" onchange="syncSensorOptions()" />
            </div>
          </div>
        </div>
      </div>
    </div>
  </section>

  <!-- TAB 5: STATISTICS, METADATA & EXPORT -->
  <section id="tab-preview" class="panel">
    <div class="card">
      <h2>
        <span>Inventory Main Index (<code>inventory_main.json</code>)</span>
        <span id="invMainBadge" class="muted">No index loaded</span>
      </h2>
      <div class="row">
        <select id="invMainSelect" style="max-width:280px;" onchange="onInventoryMainSelectChanged()"></select>
        <input id="invMainPathInput" type="text" style="flex:1;" placeholder="Path to inventory_main.json or an inventory folder to scan..." />
        <button class="sm" onclick="openFileBrowser('inventory_main')">Browse</button>
        <button class="sm primary" onclick="loadInventoryMainFromInput(false)">Load Index</button>
        <button class="sm" onclick="loadInventoryMainFromInput(true)">Refresh Stats</button>
        <button class="sm success" onclick="scanDirectoryToMain()">Scan Folder → Index</button>
      </div>
      <details style="margin-top:8px;">
        <summary class="muted" style="cursor:pointer; font-size:12px;">Builder Draft Preview &amp; Export Options</summary>
        <div class="row" style="margin-top:8px;">
          <label class="check-row"><input type="checkbox" class="fmtChk" value="gpkg" onchange="syncFormats()" /> GeoPackage (.gpkg)</label>
          <label class="check-row"><input type="checkbox" class="fmtChk" value="parquet" onchange="syncFormats()" /> Manifest Parquet (.parquet)</label>
          <label class="check-row"><input type="checkbox" class="fmtChk" value="csv" onchange="syncFormats()" /> Manifest CSV (.csv)</label>
          <label class="check-row"><input type="checkbox" class="fmtChk" value="geojson" onchange="syncFormats()" /> WGS 84 GeoJSON (.geojson)</label>
          <button class="sm primary" style="margin-left:auto;" onclick="runPreview()">Preview Builder Draft</button>
          <button class="sm success" onclick="runBuild()">Build &amp; Export Inventory</button>
        </div>
      </details>
      <div id="buildResultBox" style="display:none; margin-top:10px; padding:10px; border-radius:8px; background:var(--ok-bg); color:var(--ok-ink);"></div>
    </div>

    <div class="kpi-grid">
      <div class="kpi"><div class="label" id="kpiAoisLabel">Unique / Selected AOIs</div><div class="val" id="kpiAois">—</div></div>
      <div class="kpi"><div class="label">Manifest Rows</div><div class="val" id="kpiRows">—</div></div>
      <div class="kpi"><div class="label">Spatial Groups</div><div class="val" id="kpiGroups">—</div></div>
      <div class="kpi"><div class="label">Paired AOIs</div><div class="val" id="kpiPairs">—</div></div>
      <div class="kpi" id="kpiCandidatesCard" style="display:none;"><div class="label">Total Candidate AOIs</div><div class="val" id="kpiCandidates">—</div></div>
      <div class="kpi" id="kpiReviewCard" style="display:none;"><div class="label">Reviewed / Accepted</div><div class="val" id="kpiReview">—</div></div>
    </div>

    <div class="card" id="reviewProgressCard" style="display:none;">
      <h2>
        <span>Linked Review &amp; Annotation Progress</span>
        <span id="reviewProgressMeta" class="muted"></span>
      </h2>
      <div id="reviewProgressBars" style="margin-bottom:10px;"></div>
      <div class="table-wrap" style="max-height:240px;">
        <table id="reviewBreakdownTable"></table>
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <h2>
          <span>Spatial Distribution Preview (WGS 84)</span>
          <select id="mapColorBy" onchange="drawMap()" style="width:150px;">
            <option value="split">Color by Split</option>
            <option value="class_label">Color by Class</option>
            <option value="sensor">Color by Sensor</option>
          </select>
        </h2>
        <canvas id="mapCanvas" width="640" height="360"></canvas>
        <div id="mapLegend" class="chip-group" style="margin-top:8px;"></div>
        <div id="mapHover" class="muted" style="margin-top:6px;">Load an inventory_main.json index or run Preview to visualize AOIs.</div>
      </div>

      <div class="card">
        <h2>Distribution Breakdown &amp; Metadata</h2>
        <div id="breakdownContainer" class="muted">Load an inventory_main.json index or run Preview to compute statistics.</div>
      </div>
    </div>

    <div class="card" id="invFilesCard" style="display:none;">
      <h2>
        <span>Inventory File Directory &amp; GeoPackage Layers</span>
        <span id="invFilesMeta" class="muted"></span>
      </h2>
      <div class="grid-2">
        <div>
          <h3>Registered Files &amp; Sources</h3>
          <div class="table-wrap" style="max-height:260px;">
            <table id="invFilesTable"></table>
          </div>
        </div>
        <div>
          <h3>GeoPackage Layers &amp; Schemas</h3>
          <div class="table-wrap" style="max-height:260px;">
            <table id="invLayersTable"></table>
          </div>
        </div>
      </div>
    </div>

    <div class="card">
      <h2>Manifest Schema &amp; Sample Rows</h2>
      <div class="table-wrap" style="max-height:340px;">
        <table id="previewRowsTable"></table>
      </div>
    </div>
  </section>
</main>

<!-- FILE BROWSER MODAL -->
<div id="browserModal" class="modal-backdrop">
  <div class="modal">
    <div class="modal-head">
      <strong>Browse Geospatial Files</strong>
      <button class="sm" onclick="closeModal('browserModal')">Close</button>
    </div>
    <div class="modal-body">
      <div class="row">
        <input id="browserDirInput" type="text" style="flex:1;" />
        <button class="sm" onclick="loadBrowserDir(document.getElementById('browserDirInput').value)">Go</button>
        <button class="sm" onclick="goParentDir()">Up</button>
      </div>
      <div id="browserList"></div>
    </div>
  </div>
</div>

<!-- CONFIG LOAD/SAVE MODAL -->
<div id="configModal" class="modal-backdrop">
  <div class="modal">
    <div class="modal-head">
      <strong id="configModalTitle">Config YAML</strong>
      <button class="sm" onclick="closeModal('configModal')">Close</button>
    </div>
    <div class="modal-body">
      <div class="field" style="margin-bottom:12px;">
        <label>YAML File Path</label>
        <input id="configPathInput" type="text" />
      </div>
      <div class="row">
        <button class="primary" id="configModalActionBtn" onclick="executeConfigModal()">Confirm</button>
        <button onclick="closeModal('configModal')">Cancel</button>
      </div>
    </div>
  </div>
</div>

<div id="toast"></div>

<script>
let PRESETS = null;
let MB_CATALOG = null;
let CONFIG = null;
let INSPECT_CACHE = {};
let ACTIVE_SOURCE_IDX = null;
let PREVIEW_DATA = null;
let BROWSER_TARGET = 'source';
let BROWSER_PARENT = null;
let CONFIG_MODAL_MODE = 'save';

const PALETTE = ['#3b82f6', '#22c55e', '#f59e0b', '#ec4899', '#a855f7', '#06b6d4', '#ef4444', '#84cc16'];

function toast(msg, isErr = false) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.style.borderColor = isErr ? 'var(--danger)' : 'var(--accent)';
  el.style.display = 'block';
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => { el.style.display = 'none'; }, 4200);
}

function toggleTheme() {
  const html = document.documentElement;
  html.setAttribute('data-theme', html.getAttribute('data-theme') === 'dark' ? 'light' : 'dark');
  drawMap();
}

function switchTab(name) {
  document.querySelectorAll('.tab').forEach(b => b.classList.toggle('active', b.dataset.tab === name));
  document.querySelectorAll('.panel').forEach(p => p.classList.toggle('active', p.id === 'tab-' + name));
  if (name === 'preview') drawMap();
}

const API_BASE = window.location.pathname.startsWith('/modules/inventory') ? '/modules/inventory' : '';
const IS_EMBED = new URLSearchParams(window.location.search).get('embed') === '1';

function closeModal(id) { document.getElementById(id).classList.remove('open'); }

async function apiGet(url) {
  const r = await fetch(API_BASE + url);
  const data = await r.json();
  if (!r.ok || data.ok === false) throw new Error(data.error || ('HTTP ' + r.status));
  return data;
}

async function apiPost(url, body) {
  const r = await fetch(API_BASE + url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  const data = await r.json();
  if (!r.ok || data.ok === false) throw new Error(data.error || ('HTTP ' + r.status));
  return data;
}

function applyInventoryGroup(group) {
  const tabBar = document.querySelector('.tabs');
  if (group === 'mapbiomas') {
    if (tabBar) tabBar.style.display = 'none';
    switchTab('mapbiomas');
  } else if (group === 'stats') {
    if (tabBar) tabBar.style.display = 'none';
    switchTab('preview');
  } else {
    if (tabBar) tabBar.style.display = 'flex';
    document.querySelectorAll('.tab').forEach(b => {
      const t = b.dataset.tab;
      b.style.display = (t === 'mapbiomas' || t === 'preview') ? 'none' : '';
    });
    const cur = document.querySelector('.panel.active');
    if (!cur || cur.id === 'tab-mapbiomas' || cur.id === 'tab-preview') {
      switchTab('sources');
    }
  }
}

function setupEmbedMode() {
  if (!IS_EMBED) return;
  const hdr = document.querySelector('header');
  if (hdr) hdr.style.display = 'none';
  const tabBar = document.querySelector('.tabs');
  if (tabBar && !document.getElementById('embedInvActions')) {
    const box = document.createElement('div');
    box.id = 'embedInvActions';
    box.style.cssText = 'margin-left:auto; display:flex; gap:6px; align-items:center; padding-bottom:6px;';
    box.innerHTML = `
      <button class="sm" onclick="openConfigModal('load')">Load YAML</button>
      <button class="sm" onclick="openConfigModal('save')">Save YAML</button>
      <button class="sm primary" onclick="runPreview()">Preview</button>
      <button class="sm success" onclick="runBuild()">Build Inventory</button>
    `;
    tabBar.appendChild(box);
  }
  const initialGroup = new URLSearchParams(window.location.search).get('group') || 'builder';
  applyInventoryGroup(initialGroup);
  window.addEventListener('message', ev => {
    const msg = ev.data || {};
    if (msg.type === 'geotools:theme' && msg.theme) {
      document.documentElement.setAttribute('data-theme', msg.theme);
      drawMap();
    } else if (msg.type === 'geotools:inventoryGroup' && msg.group) {
      applyInventoryGroup(msg.group);
    } else if (msg.type === 'geotools:projectName' && msg.name && CONFIG) {
      CONFIG.inventory.name = msg.name;
      const el = document.getElementById('invName');
      if (el) el.value = msg.name;
    } else if (msg.type === 'geotools:refreshInventoryStats') {
      const p = document.getElementById('invMainPathInput') && document.getElementById('invMainPathInput').value.trim();
      if (p) loadInventoryMainPath(p, false, true);
    }
  });
}

async function init() {
  setupEmbedMode();
  try {
    PRESETS = await apiGet('/api/presets');
    MB_CATALOG = await apiGet('/api/mapbiomas/catalog');
    CONFIG = PRESETS.initial_config;
    populatePresetControls();
    populateMapBiomasControls();
    populateInventoryMainSelector(PRESETS.discovered_inventory_mains || [], PRESETS.default_inventory_main || '');
    renderAll();
    if (PRESETS.default_inventory_main) {
      await loadInventoryMainPath(PRESETS.default_inventory_main, false, true);
    }
  } catch (err) {
    toast('Failed to initialize Inventory Hub: ' + err.message, true);
  }
}

const MB_PT_SMALL_WORDS = new Set(['a','de','da','do','das','dos','e','p/','para','em']);
function formatPtTitle(str) {
  return String(str || '').toLocaleLowerCase('pt-BR').split(' ').map((w, i) =>
    (i > 0 && MB_PT_SMALL_WORDS.has(w)) ? w : (w.charAt(0).toLocaleUpperCase('pt-BR') + w.slice(1))
  ).join(' ');
}

const MB_OPTIONS_CACHE = {};
const MB_MONITOR_STATE = {
  territorialCut: 'biomes',
  territories: {
    biomes: [],
    states: [],
    municipalities: [],
    conservationUnits: [],
    indigenousLands: [],
  },
  miningPhases: [],
  substances: [],
  illegalitySigns: [],
};

function populateMapBiomasControls() {
  if (!MB_CATALOG) return;
  const layerSel = document.getElementById('mbMonLayer');
  layerSel.innerHTML = MB_CATALOG.monitor_layers.map(l =>
    `<option value="${escapeHtml(l.key)}">${escapeHtml(l.display_name)} (${escapeHtml(l.layer)})</option>`
  ).join('');
  if (MB_CATALOG.monitor_layers.some(l => l.key === 'mining_processes_filtered')) {
    layerSel.value = 'mining_processes_filtered';
  }
  document.getElementById('mbBrStatMetric').innerHTML = MB_CATALOG.brasil_stats_metrics.map(m =>
    `<option value="${escapeHtml(m)}">${escapeHtml(m)}</option>`
  ).join('');

  const fltMeta = MB_CATALOG.monitor_filters || {};
  const cuts = fltMeta.territorial_cuts || [];
  document.getElementById('mbMonTerrCut').innerHTML = cuts.map(c =>
    `<option value="${escapeHtml(c.key)}">${escapeHtml(c.label)}</option>`
  ).join('');
  document.getElementById('mbMonTerrCut').value = MB_MONITOR_STATE.territorialCut;

  // Seed offline fallbacks before live API options resolve.
  if (fltMeta.default_biomes) {
    MB_OPTIONS_CACHE.biomes = fltMeta.default_biomes;
  }
  if (fltMeta.default_mining_phases) {
    MB_OPTIONS_CACHE.miningPhases = fltMeta.default_mining_phases.map(p => ({ id: p, name: formatPtTitle(p) }));
  }

  renderIllegalityChips();
  renderMonitorMetrics();
  onMonitorLayerChanged();
  loadTerritorialOptions('biomes');
  loadStaticMonitorOptions('miningPhases', 'mbMonPhaseStatus', renderPhaseList, true);
  loadStaticMonitorOptions('substances', 'mbMonSubStatus', renderSubstanceList, true);
  updateMonitorFilterSummary();
}

function onMonitorLayerChanged() {
  const layer = document.getElementById('mbMonLayer').value;
  const isProc = layer === 'mining_processes' || layer === 'mining_processes_filtered';
  document.getElementById('mbProcessFiltersPanel').style.display = isProc ? 'block' : 'none';
}

async function fetchMonitorFilterOptions(field) {
  if (MB_OPTIONS_CACHE[field] && MB_OPTIONS_CACHE[field]._live) {
    return MB_OPTIONS_CACHE[field];
  }
  const res = await apiPost('/api/mapbiomas/monitor/filter-options', { field, kind: 'processes' });
  const items = res.items || [];
  items._live = true;
  MB_OPTIONS_CACHE[field] = items;
  return items;
}

async function loadTerritorialOptions(cutKey) {
  const cuts = (MB_CATALOG && MB_CATALOG.monitor_filters && MB_CATALOG.monitor_filters.territorial_cuts) || [];
  const meta = cuts.find(c => c.key === cutKey);
  document.getElementById('mbMonTerrLabel').textContent = meta ? meta.label : cutKey;
  const statusEl = document.getElementById('mbMonTerrStatus');
  statusEl.textContent = 'Loading...';
  renderTerritorialList();
  try {
    const items = await fetchMonitorFilterOptions(cutKey);
    statusEl.textContent = `${items.length} available`;
  } catch (err) {
    const fallback = MB_OPTIONS_CACHE[cutKey] || [];
    statusEl.textContent = fallback.length ? `${fallback.length} cached (offline)` : 'Unavailable offline';
  }
  renderTerritorialList();
}

async function loadStaticMonitorOptions(field, statusId, renderFn, titleCase) {
  const statusEl = document.getElementById(statusId);
  statusEl.textContent = 'Loading...';
  renderFn();
  try {
    const raw = await fetchMonitorFilterOptions(field);
    const formatted = titleCase
      ? raw.map(it => ({ id: it.id, name: formatPtTitle(it.name) }))
      : raw;
    formatted._live = true;
    MB_OPTIONS_CACHE[field] = formatted;
    statusEl.textContent = `${formatted.length} available`;
  } catch (err) {
    const fallback = MB_OPTIONS_CACHE[field] || [];
    statusEl.textContent = fallback.length ? `${fallback.length} cached` : 'Unavailable offline';
  }
  renderFn();
}

function onTerritorialCutChanged() {
  MB_MONITOR_STATE.territorialCut = document.getElementById('mbMonTerrCut').value;
  document.getElementById('mbMonTerrSearch').value = '';
  loadTerritorialOptions(MB_MONITOR_STATE.territorialCut);
  updateMonitorFilterSummary();
}

function _renderMultiPicker({ options, selectedList, chipsId, listId, searchId, onToggleFn, maxRender = 120 }) {
  const selSet = new Set(selectedList.map(v => String(v)));
  const byId = new Map(options.map(o => [String(o.id), o.name]));
  const chipsEl = document.getElementById(chipsId);
  chipsEl.innerHTML = selectedList.map(val => {
    const label = byId.get(String(val)) || String(val);
    return `<span class="mb-sel-chip">${escapeHtml(label)}<button type="button" onclick="${onToggleFn}('${escapeAttr(String(val))}')">×</button></span>`;
  }).join('');

  const q = (document.getElementById(searchId).value || '').trim().toLocaleLowerCase('pt-BR');
  const filtered = q
    ? options.filter(o => String(o.name).toLocaleLowerCase('pt-BR').includes(q))
    : options;
  const shown = filtered.slice(0, maxRender);
  const listEl = document.getElementById(listId);
  if (!shown.length) {
    listEl.innerHTML = `<div class="muted" style="padding:4px 6px; font-size:11px;">${options.length ? 'No matches for search.' : 'No options loaded.'}</div>`;
    return;
  }
  let html = shown.map(o => {
    const checked = selSet.has(String(o.id)) ? 'checked' : '';
    return `<label class="mb-picker-opt"><input type="checkbox" ${checked} onchange="${onToggleFn}('${escapeAttr(String(o.id))}')" /><span>${escapeHtml(o.name)}</span></label>`;
  }).join('');
  if (filtered.length > maxRender) {
    html += `<div class="muted" style="padding:4px 6px; font-size:11px;">Showing ${maxRender} of ${filtered.length} — type above to narrow.</div>`;
  }
  listEl.innerHTML = html;
}

function renderTerritorialList() {
  const cut = MB_MONITOR_STATE.territorialCut;
  _renderMultiPicker({
    options: MB_OPTIONS_CACHE[cut] || [],
    selectedList: MB_MONITOR_STATE.territories[cut] || [],
    chipsId: 'mbMonTerrChips',
    listId: 'mbMonTerrList',
    searchId: 'mbMonTerrSearch',
    onToggleFn: 'toggleTerritorialItem',
  });
}

function toggleTerritorialItem(idStr) {
  const cut = MB_MONITOR_STATE.territorialCut;
  const arr = MB_MONITOR_STATE.territories[cut];
  const numId = /^[0-9]+$/.test(idStr) ? parseInt(idStr, 10) : idStr;
  const idx = arr.findIndex(v => String(v) === String(numId));
  if (idx >= 0) arr.splice(idx, 1);
  else arr.push(numId);
  renderTerritorialList();
  updateMonitorFilterSummary();
}

function renderPhaseList() {
  _renderMultiPicker({
    options: MB_OPTIONS_CACHE.miningPhases || [],
    selectedList: MB_MONITOR_STATE.miningPhases,
    chipsId: 'mbMonPhaseChips',
    listId: 'mbMonPhaseList',
    searchId: 'mbMonPhaseSearch',
    onToggleFn: 'togglePhaseItem',
  });
}

function togglePhaseItem(val) {
  const idx = MB_MONITOR_STATE.miningPhases.indexOf(val);
  if (idx >= 0) MB_MONITOR_STATE.miningPhases.splice(idx, 1);
  else MB_MONITOR_STATE.miningPhases.push(val);
  renderPhaseList();
  updateMonitorFilterSummary();
}

function renderSubstanceList() {
  _renderMultiPicker({
    options: MB_OPTIONS_CACHE.substances || [],
    selectedList: MB_MONITOR_STATE.substances,
    chipsId: 'mbMonSubChips',
    listId: 'mbMonSubList',
    searchId: 'mbMonSubSearch',
    onToggleFn: 'toggleSubstanceItem',
  });
}

function toggleSubstanceItem(val) {
  const idx = MB_MONITOR_STATE.substances.indexOf(val);
  if (idx >= 0) MB_MONITOR_STATE.substances.splice(idx, 1);
  else MB_MONITOR_STATE.substances.push(val);
  renderSubstanceList();
  updateMonitorFilterSummary();
}

function renderIllegalityChips() {
  const opts = (MB_CATALOG && MB_CATALOG.monitor_filters && MB_CATALOG.monitor_filters.illegality_sign_options) || [
    'Processo Minerário Em Área Restrita',
    'Sem Inconsistência Processual',
    'Sinal de Mineração em Fase Inapropriada',
  ];
  const sel = new Set(MB_MONITOR_STATE.illegalitySigns);
  document.getElementById('mbMonIllegalityChips').innerHTML = opts.map(opt =>
    `<div class="chip ${sel.has(opt) ? 'active' : ''}" onclick="toggleIllegalitySign('${escapeAttr(opt)}')">${escapeHtml(opt)}</div>`
  ).join('');
}

function toggleIllegalitySign(opt) {
  const idx = MB_MONITOR_STATE.illegalitySigns.indexOf(opt);
  if (idx >= 0) MB_MONITOR_STATE.illegalitySigns.splice(idx, 1);
  else MB_MONITOR_STATE.illegalitySigns.push(opt);
  renderIllegalityChips();
  updateMonitorFilterSummary();
}

function collectMonitorProcessFilters() {
  const cut = MB_MONITOR_STATE.territorialCut;
  const flt = {};
  const hasMining = document.getElementById('mbMonHasMining').value;
  if (hasMining) flt.processosMinerariosHasMining = hasMining;

  const terrIds = MB_MONITOR_STATE.territories[cut] || [];
  if (terrIds.length) flt[cut] = [...terrIds];
  if (MB_MONITOR_STATE.miningPhases.length) flt.miningPhases = [...MB_MONITOR_STATE.miningPhases];
  if (MB_MONITOR_STATE.illegalitySigns.length) flt.illegalitySigns = [...MB_MONITOR_STATE.illegalitySigns];
  if (MB_MONITOR_STATE.substances.length) flt.substances = [...MB_MONITOR_STATE.substances];

  const boolMap = [
    ['temporalInconsistency', 'mbMonTemporal'],
    ['transbordamentoLavra', 'mbMonOverflow'],
    ['cfem', 'mbMonCfem'],
    ['mend', 'mbMonMend'],
    ['guiaUtilizacao', 'mbMonGuia'],
  ];
  boolMap.forEach(([key, elId]) => {
    const v = document.getElementById(elId).value;
    if (v) flt[key] = v;
  });

  const minY = document.getElementById('mbMonMinYear').value.trim();
  const maxY = document.getElementById('mbMonMaxYear').value.trim();
  if (minY) flt.min_year = parseInt(minY, 10);
  if (maxY) flt.max_year = parseInt(maxY, 10);

  const search = document.getElementById('mbMonSearch').value.trim();
  if (search) flt.search = search;
  return flt;
}

function updateMonitorFilterSummary() {
  const flt = collectMonitorProcessFilters();
  const parts = [];
  if (flt.processosMinerariosHasMining) parts.push(flt.processosMinerariosHasMining);
  const cut = MB_MONITOR_STATE.territorialCut;
  if (flt[cut] && flt[cut].length) parts.push(`${cut}: ${flt[cut].length} selected`);
  if (flt.miningPhases) parts.push(`phases: ${flt.miningPhases.length}`);
  if (flt.illegalitySigns) parts.push(`inconsistency: ${flt.illegalitySigns.length}`);
  if (flt.temporalInconsistency) parts.push(`temporal: ${flt.temporalInconsistency}`);
  if (flt.transbordamentoLavra) parts.push(`overflow: ${flt.transbordamentoLavra}`);
  if (flt.cfem) parts.push(`CFEM: ${flt.cfem}`);
  if (flt.substances) parts.push(`substances: ${flt.substances.length}`);
  if (flt.mend) parts.push(`MEND: ${flt.mend}`);
  if (flt.guiaUtilizacao) parts.push(`usage permit: ${flt.guiaUtilizacao}`);
  if (flt.min_year || flt.max_year) parts.push(`year: ${flt.min_year || '...'}–${flt.max_year || '...'}`);
  if (flt.search) parts.push(`search: "${flt.search}"`);
  document.getElementById('mbMonFilterSummary').textContent = parts.length
    ? 'Active filters: ' + parts.join(' • ')
    : 'Active filters: none (all records)';
}

function resetMonitorFilters() {
  Object.keys(MB_MONITOR_STATE.territories).forEach(k => { MB_MONITOR_STATE.territories[k] = []; });
  MB_MONITOR_STATE.miningPhases = [];
  MB_MONITOR_STATE.substances = [];
  MB_MONITOR_STATE.illegalitySigns = [];
  ['mbMonHasMining', 'mbMonTemporal', 'mbMonOverflow', 'mbMonCfem', 'mbMonMend', 'mbMonGuia'].forEach(id => {
    document.getElementById(id).value = '';
  });
  ['mbMonMinYear', 'mbMonMaxYear', 'mbMonSearch', 'mbMonCql', 'mbMonTerrSearch', 'mbMonPhaseSearch', 'mbMonSubSearch'].forEach(id => {
    document.getElementById(id).value = '';
  });
  renderTerritorialList();
  renderPhaseList();
  renderSubstanceList();
  renderIllegalityChips();
  updateMonitorFilterSummary();
}

function renderMonitorMetrics() {
  if (!MB_CATALOG) return;
  const kind = document.getElementById('mbMonStatKind').value;
  const list = kind === 'alerts' ? MB_CATALOG.monitor_alert_metrics : MB_CATALOG.monitor_process_metrics;
  document.getElementById('mbMonStatMetric').innerHTML = list.map(m =>
    `<option value="${escapeHtml(m)}">${escapeHtml(m)}</option>`
  ).join('');
}

async function downloadMonitorLayer(addToInventory) {
  toast('Downloading layer from Monitor da Mineração WFS...');
  try {
    const layer = document.getElementById('mbMonLayer').value;
    const isProc = layer === 'mining_processes' || layer === 'mining_processes_filtered';
    const body = {
      layer,
      output_format: document.getElementById('mbMonFmt').value,
      max_features: document.getElementById('mbMonMax').value || null,
      cql_filter: document.getElementById('mbMonCql').value.trim() || null,
    };
    if (isProc) {
      body.process_filters = collectMonitorProcessFilters();
    }
    const res = await apiPost('/api/mapbiomas/monitor/download', body);
    const art = res.artifact;
    document.getElementById('mbMonResult').innerHTML =
      `Saved <code>${escapeHtml(art.local_path)}</code> (${(art.bytes_size/1024).toFixed(1)} KB, features: ${art.feature_count ?? 'zip'})`;
    document.getElementById('mbOutputTitle').textContent = 'Monitor WFS Download Result';
    document.getElementById('mbJsonOut').textContent = JSON.stringify(art, null, 2);
    if (addToInventory) {
      await addSourceByPath(art.local_path);
      if (res.default_role && CONFIG.sources.length) {
        updateSourceRole(CONFIG.sources.length - 1, res.default_role);
      }
      switchTab('sources');
    }
    toast('Monitor da Mineração layer downloaded!');
  } catch (err) { toast('Monitor WFS error: ' + err.message, true); }
}

async function fetchMonitorStats() {
  toast('Querying Monitor da Mineração statistics...');
  try {
    const kind = document.getElementById('mbMonStatKind').value;
    const metric = document.getElementById('mbMonStatMetric').value;
    const applyFilters = document.getElementById('mbMonStatsApplyFilters').checked;
    const filters = (kind === 'processes' && applyFilters) ? collectMonitorProcessFilters() : {};
    const res = await apiPost('/api/mapbiomas/monitor/stats', { kind, metric, filters });
    document.getElementById('mbOutputTitle').textContent = `Monitor Stats — ${kind} / ${metric}`;
    document.getElementById('mbOutputSaved').textContent = `Saved: ${res.saved.json_path}`;
    document.getElementById('mbJsonOut').textContent = JSON.stringify(res.stats, null, 2);
    toast('Monitor statistics loaded and saved!');
  } catch (err) { toast('Monitor stats error: ' + err.message, true); }
}

async function loadBrasilCatalog(section) {
  toast(`Loading MapBiomas Brasil ${section}...`);
  try {
    const res = await apiPost('/api/mapbiomas/brasil/catalog', { section });
    document.getElementById('mbOutputTitle').textContent = `MapBiomas Brasil — ${section} (${res.items.length} items)`;
    document.getElementById('mbOutputSaved').textContent = '';
    document.getElementById('mbJsonOut').textContent = JSON.stringify(res.items.slice(0, 60), null, 2);
    toast(`Loaded ${res.items.length} items from MapBiomas Brasil.`);
  } catch (err) { toast('MapBiomas Brasil catalog error: ' + err.message, true); }
}

async function downloadBrasilVector(addToInventory) {
  const kind = document.getElementById('mbBrDlKind').value;
  const id = document.getElementById('mbBrDlId').value.trim();
  if (!id) return toast('Enter a territory category ID (e.g. 4) or overlay typeKey (e.g. processos-minerais).', true);
  toast('Downloading Shapefile ZIP from MapBiomas Brasil GCS...');
  try {
    const res = await apiPost('/api/mapbiomas/brasil/download', { kind, id });
    const art = res.artifact;
    document.getElementById('mbBrResult').innerHTML =
      `Saved <code>${escapeHtml(art.local_path)}</code> (${(art.bytes_size/1024).toFixed(1)} KB)`;
    document.getElementById('mbOutputTitle').textContent = 'MapBiomas Brasil Download Result';
    document.getElementById('mbJsonOut').textContent = JSON.stringify(art, null, 2);
    if (addToInventory) {
      await addSourceByPath(art.local_path);
      if (res.default_role && CONFIG.sources.length) {
        updateSourceRole(CONFIG.sources.length - 1, res.default_role);
      }
      switchTab('sources');
    }
    toast('MapBiomas Brasil Shapefile downloaded!');
  } catch (err) { toast('MapBiomas download error: ' + err.message, true); }
}

async function fetchBrasilStats() {
  const metric = document.getElementById('mbBrStatMetric').value;
  let params = {};
  const raw = document.getElementById('mbBrStatParams').value.trim();
  if (raw) {
    try { params = JSON.parse(raw); } catch (e) { return toast('Invalid JSON query params: ' + e.message, true); }
  }
  toast('Querying MapBiomas Brasil statistics...');
  try {
    const res = await apiPost('/api/mapbiomas/brasil/stats', { metric, params });
    document.getElementById('mbOutputTitle').textContent = `MapBiomas Brasil Stats — ${metric}`;
    document.getElementById('mbOutputSaved').textContent = `Saved: ${res.saved.json_path}`;
    document.getElementById('mbJsonOut').textContent = JSON.stringify(res.stats, null, 2);
    toast('MapBiomas Brasil statistics loaded and saved!');
  } catch (err) { toast('MapBiomas Brasil stats error: ' + err.message, true); }
}

function populatePresetControls() {
  const crsSel = document.getElementById('crsPreset');
  crsSel.innerHTML = '<option value="">-- Choose Preset --</option>' +
    PRESETS.projections.map(p => `<option value="${p.crs}">${p.crs} — ${p.name}</option>`).join('');

  const opSel = document.getElementById('fltOp');
  opSel.innerHTML = PRESETS.filter_ops.map(op => `<option value="${op}">${op}</option>`).join('');

  const afSel = document.getElementById('afGen');
  afSel.innerHTML = PRESETS.autofill_generators.map(g =>
    `<option value="${g.generator}">${g.generator} — ${g.description}</option>`
  ).join('');
}

function renderAll() {
  const inv = CONFIG.inventory;
  document.getElementById('invName').value = inv.name || '';
  document.getElementById('invVersion').value = inv.version || '1.0';
  document.getElementById('invOutputDir').value = inv.output_dir || 'inventory_output';

  renderSourcesTable();
  renderProjection();
  renderMetadataTab();
  renderOrganizationTab();
  renderSensorsTab();
  renderFormats();
}

function syncBasicFields() {
  CONFIG.inventory.name = document.getElementById('invName').value.trim() || 'custom_inventory';
  CONFIG.inventory.version = document.getElementById('invVersion').value.trim() || '1.0';
  CONFIG.inventory.output_dir = document.getElementById('invOutputDir').value.trim() || 'inventory_output';
}

/* ---------- SOURCES & INSPECTOR ---------- */
async function addSourceFromInput() {
  const path = document.getElementById('newSourcePath').value.trim();
  if (!path) return toast('Enter or browse a geospatial file path first.', true);
  await addSourceByPath(path);
  document.getElementById('newSourcePath').value = '';
}

async function addSourceByPath(path) {
  const baseName = path.split('/').pop().replace(/\\.[^.]+$/, '').replace(/[^a-zA-Z0-9_]+/g, '_');
  let name = baseName || ('source_' + (CONFIG.sources.length + 1));
  const existing = new Set(CONFIG.sources.map(s => s.name));
  let idx = 2;
  while (existing.has(name)) { name = baseName + '_' + (idx++); }

  const src = {
    name,
    path,
    kind: 'auto',
    role: 'positive',
    class_label: 'positive',
    priority: 10,
    layer: null,
    encoding: null,
    group_by_column: null,
    keep_columns: null,
    column_renames: {},
    filters: [],
    raster_min_value: 0.0,
    enabled: true,
  };
  CONFIG.sources.push(src);
  renderSourcesTable();
  await inspectSource(CONFIG.sources.length - 1);
}

function renderSourcesTable() {
  const body = document.getElementById('sourcesTableBody');
  if (!CONFIG.sources.length) {
    body.innerHTML = '<tr><td colspan="8" class="muted">No sources added yet. Use the bar above or Browse Files to add shapefiles, GeoPackages, GeoJSON, CSV, or GeoTIFFs.</td></tr>';
    return;
  }
  body.innerHTML = CONFIG.sources.map((s, i) => `
    <tr>
      <td><input type="checkbox" ${s.enabled ? 'checked' : ''} onchange="CONFIG.sources[${i}].enabled=this.checked" /></td>
      <td><input type="text" value="${escapeHtml(s.name)}" style="width:130px;" onchange="CONFIG.sources[${i}].name=this.value.trim()" /></td>
      <td><code>${escapeHtml(s.path)}</code></td>
      <td>
        <select onchange="updateSourceRole(${i}, this.value)">
          ${['positive','negative','boundary','custom'].map(r => `<option value="${r}" ${s.role===r?'selected':''}>${r}</option>`).join('')}
        </select>
      </td>
      <td><input type="text" value="${escapeHtml(s.class_label)}" style="width:105px;" onchange="CONFIG.sources[${i}].class_label=this.value.trim()" /></td>
      <td><input type="number" value="${s.priority}" style="width:65px;" onchange="CONFIG.sources[${i}].priority=parseInt(this.value||0,10)" /></td>
      <td><input type="text" value="${escapeHtml(s.group_by_column || '')}" placeholder="(none)" style="width:110px;" onchange="CONFIG.sources[${i}].group_by_column=this.value.trim()||null" /></td>
      <td style="white-space:nowrap;">
        <button class="sm primary" onclick="inspectSource(${i})">Inspect</button>
        <button class="sm danger" onclick="removeSource(${i})">Remove</button>
      </td>
    </tr>
  `).join('');
}

function updateSourceRole(idx, role) {
  const s = CONFIG.sources[idx];
  s.role = role;
  if (role === 'negative') { s.class_label = 'negative'; s.priority = 20; }
  else if (role === 'positive') { s.class_label = 'positive'; s.priority = 10; }
  else if (role === 'boundary') { s.class_label = 'boundary'; }
  renderSourcesTable();
}

function removeSource(idx) {
  CONFIG.sources.splice(idx, 1);
  if (ACTIVE_SOURCE_IDX === idx) {
    ACTIVE_SOURCE_IDX = null;
    document.getElementById('inspectorCard').style.display = 'none';
  }
  renderSourcesTable();
  renderDiscoveredColsChips();
}

async function inspectSource(idx) {
  const s = CONFIG.sources[idx];
  ACTIVE_SOURCE_IDX = idx;
  try {
    const res = await apiPost('/api/inspect', { path: s.path, layer: s.layer, encoding: s.encoding, sample_limit: 8 });
    INSPECT_CACHE[s.path + '::' + (s.layer || '')] = res.source;
    if (!s.layer && res.source.active_layer) s.layer = res.source.active_layer;
    renderInspector(s, res.source);
    renderDiscoveredColsChips();
    toast(`Inspected ${res.source.name}: ${res.source.feature_count} features (${res.source.geometry_types.join(', ')})`);
  } catch (err) {
    toast('Inspect failed: ' + err.message, true);
  }
}

function renderInspector(src, info) {
  document.getElementById('inspectorCard').style.display = 'block';
  document.getElementById('inspectorTitle').textContent = `Source Inspector — ${src.name} (${info.name})`;
  document.getElementById('inspectorSummary').textContent =
    `${info.kind.toUpperCase()} | CRS: ${info.crs || 'None'} | Geom: ${info.geometry_types.join(', ')} | Count: ${info.feature_count}`;

  const layerSel = document.getElementById('inspectorLayerSelect');
  if (info.layers && info.layers.length) {
    layerSel.disabled = false;
    layerSel.innerHTML = info.layers.map(l => `<option value="${escapeHtml(l)}" ${l===src.layer?'selected':''}>${escapeHtml(l)}</option>`).join('');
  } else {
    layerSel.disabled = true;
    layerSel.innerHTML = '<option value="">(default)</option>';
  }

  const keepSet = src.keep_columns ? new Set(src.keep_columns) : null;
  const colsBody = document.getElementById('inspectorColumnsBody');
  if (!info.columns.length) {
    colsBody.innerHTML = '<tr><td colspan="6" class="muted">No tabular columns (raster or geometry-only layer).</td></tr>';
  } else {
    colsBody.innerHTML = info.columns.map(c => {
      const checked = keepSet === null || keepSet.has(c.name);
      const renamed = (src.column_renames && src.column_renames[c.name]) || '';
      const samples = c.sample_values.map(v => String(v)).join(', ');
      return `
        <tr>
          <td><input type="checkbox" ${checked ? 'checked' : ''} onchange="toggleSourceCol('${escapeAttr(c.name)}', this.checked)" /></td>
          <td><code>${escapeHtml(c.name)}</code></td>
          <td><input type="text" value="${escapeHtml(renamed)}" placeholder="${escapeHtml(c.name)}" style="width:110px;" onchange="renameSourceCol('${escapeAttr(c.name)}', this.value)" /></td>
          <td class="muted">${escapeHtml(c.dtype)}</td>
          <td class="muted">${c.unique_count} / ${c.null_count}</td>
          <td class="muted" style="max-width:220px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="${escapeHtml(samples)}">${escapeHtml(samples)}</td>
        </tr>`;
    }).join('');
  }

  const fltCol = document.getElementById('fltCol');
  fltCol.innerHTML = info.columns.map(c => `<option value="${escapeHtml(c.name)}">${escapeHtml(c.name)}</option>`).join('');
  renderActiveSourceFilters();

  const sampleTbl = document.getElementById('inspectorSampleTable');
  if (!info.sample_rows.length) {
    sampleTbl.innerHTML = '<tr><td class="muted">No sample rows available.</td></tr>';
  } else {
    const cols = info.columns.map(c => c.name);
    sampleTbl.innerHTML =
      '<thead><tr>' + cols.map(c => `<th>${escapeHtml(c)}</th>`).join('') + '</tr></thead>' +
      '<tbody>' + info.sample_rows.map(r =>
        '<tr>' + cols.map(c => `<td>${escapeHtml(r[c] == null ? '' : String(r[c]))}</td>`).join('') + '</tr>'
      ).join('') + '</tbody>';
  }
}

function getActiveInspectInfo() {
  if (ACTIVE_SOURCE_IDX === null) return null;
  const s = CONFIG.sources[ACTIVE_SOURCE_IDX];
  return INSPECT_CACHE[s.path + '::' + (s.layer || '')] || null;
}

function toggleSourceCol(col, checked) {
  const s = CONFIG.sources[ACTIVE_SOURCE_IDX];
  const info = getActiveInspectInfo();
  if (!info) return;
  if (s.keep_columns === null) {
    s.keep_columns = info.columns.map(c => c.name);
  }
  const set = new Set(s.keep_columns);
  if (checked) set.add(col); else set.delete(col);
  s.keep_columns = Array.from(set);
}

function toggleAllSourceColumns(keepAll) {
  const s = CONFIG.sources[ACTIVE_SOURCE_IDX];
  const info = getActiveInspectInfo();
  if (!info) return;
  s.keep_columns = keepAll ? null : [];
  renderInspector(s, info);
}

function renameSourceCol(col, newName) {
  const s = CONFIG.sources[ACTIVE_SOURCE_IDX];
  const trimmed = newName.trim();
  if (!trimmed || trimmed === col) delete s.column_renames[col];
  else s.column_renames[col] = trimmed;
}

async function changeActiveSourceLayer() {
  const s = CONFIG.sources[ACTIVE_SOURCE_IDX];
  s.layer = document.getElementById('inspectorLayerSelect').value || null;
  await inspectSource(ACTIVE_SOURCE_IDX);
}

function addFilterToActiveSource() {
  if (ACTIVE_SOURCE_IDX === null) return;
  const col = document.getElementById('fltCol').value;
  const op = document.getElementById('fltOp').value;
  const val = document.getElementById('fltVal').value.trim();
  const mode = document.getElementById('fltMode').value;
  if (!col) return toast('Select a column to filter.', true);
  CONFIG.sources[ACTIVE_SOURCE_IDX].filters.push({
    column: col, op, value: val, mode, exclusion_reason: 'FILTERED_' + col.toUpperCase()
  });
  document.getElementById('fltVal').value = '';
  renderActiveSourceFilters();
}

function renderActiveSourceFilters() {
  const s = CONFIG.sources[ACTIVE_SOURCE_IDX];
  const body = document.getElementById('inspectorFiltersBody');
  if (!s.filters.length) {
    body.innerHTML = '<tr><td colspan="5" class="muted">No filters configured (all features kept).</td></tr>';
    return;
  }
  body.innerHTML = s.filters.map((f, i) => `
    <tr>
      <td><code>${escapeHtml(f.column)}</code></td>
      <td><span class="badge">${escapeHtml(f.op)}</span></td>
      <td>${escapeHtml(String(f.value ?? ''))}</td>
      <td>${escapeHtml(f.mode)}</td>
      <td><button class="sm danger" onclick="CONFIG.sources[ACTIVE_SOURCE_IDX].filters.splice(${i},1); renderActiveSourceFilters();">x</button></td>
    </tr>
  `).join('');
}

/* ---------- PROJECTION & GRID ---------- */
function renderProjection() {
  const p = CONFIG.projection;
  document.getElementById('projCrs').value = p.crs;
  document.getElementById('projPrefix').value = p.id_prefix;
  document.getElementById('projCellSize').value = p.cell_size_m;
  document.getElementById('projOriginX').value = p.origin_x;
  document.getElementById('projOriginY').value = p.origin_y;
  document.getElementById('projBlockCells').value = p.block_cells_per_side;
  document.getElementById('projPointBuf').value = p.point_buffer_m;
  document.getElementById('projClipBoundary').checked = !!p.clip_to_boundary;
  document.querySelectorAll('[data-aoi-mode]').forEach(el =>
    el.classList.toggle('active', el.dataset.aoiMode === p.aoi_mode)
  );
}

function applyCrsPreset() {
  const v = document.getElementById('crsPreset').value;
  if (!v) return;
  CONFIG.projection.crs = v;
  document.getElementById('projCrs').value = v;
}

function setAoiMode(mode) {
  CONFIG.projection.aoi_mode = mode;
  renderProjection();
}

function syncProjection() {
  const p = CONFIG.projection;
  p.crs = document.getElementById('projCrs').value.trim() || 'EPSG:10857';
  p.id_prefix = document.getElementById('projPrefix').value.trim() || 'AOI';
  p.cell_size_m = parseFloat(document.getElementById('projCellSize').value || '3840');
  p.origin_x = parseFloat(document.getElementById('projOriginX').value || '0');
  p.origin_y = parseFloat(document.getElementById('projOriginY').value || '0');
  p.block_cells_per_side = parseInt(document.getElementById('projBlockCells').value || '8', 10);
  p.point_buffer_m = parseFloat(document.getElementById('projPointBuf').value || '1920');
  p.clip_to_boundary = document.getElementById('projClipBoundary').checked;
}

/* ---------- METADATA & AUTOFILL ---------- */
function renderMetadataTab() {
  document.getElementById('metaCarryAll').checked = !!CONFIG.metadata.carry_all_source_columns;
  document.getElementById('metaCarryCols').value = (CONFIG.metadata.carry_source_columns || []).join(', ');
  renderDiscoveredColsChips();
  renderAutofillTable();
}

function renderDiscoveredColsChips() {
  const cols = new Set();
  Object.values(INSPECT_CACHE).forEach(info => (info.columns || []).forEach(c => cols.add(c.name)));
  const selected = new Set(CONFIG.metadata.carry_source_columns || []);
  const box = document.getElementById('discoveredColsChips');
  if (!cols.size) {
    box.innerHTML = '<span class="muted">Inspect a source file to click-toggle its metadata columns here.</span>';
    return;
  }
  box.innerHTML = Array.from(cols).sort().map(c =>
    `<div class="chip ${selected.has(c)?'active':''}" onclick="toggleCarryCol('${escapeAttr(c)}')">${escapeHtml(c)}</div>`
  ).join('');
}

function toggleCarryCol(col) {
  const set = new Set(CONFIG.metadata.carry_source_columns || []);
  if (set.has(col)) set.delete(col); else set.add(col);
  CONFIG.metadata.carry_source_columns = Array.from(set);
  renderMetadataTab();
}

function syncMetadataCarry() {
  CONFIG.metadata.carry_all_source_columns = document.getElementById('metaCarryAll').checked;
  CONFIG.metadata.carry_source_columns = document.getElementById('metaCarryCols').value
    .split(',').map(s => s.trim()).filter(Boolean);
  renderDiscoveredColsChips();
}

function addQuickAutofill(col, gen, val = null) {
  CONFIG.metadata.autofill_rules.push({ column: col, generator: gen, value: val, source_column: null, only_if_missing: false });
  renderAutofillTable();
}

function addAutofillRule() {
  const col = document.getElementById('afCol').value.trim();
  const gen = document.getElementById('afGen').value;
  const val = document.getElementById('afVal').value.trim();
  const srcCol = document.getElementById('afSrcCol').value.trim();
  const onlyMissing = document.getElementById('afMissingOnly').checked;
  if (!col) return toast('Enter a target column name.', true);
  CONFIG.metadata.autofill_rules.push({
    column: col,
    generator: gen,
    value: val || null,
    source_column: srcCol || null,
    only_if_missing: onlyMissing,
  });
  document.getElementById('afCol').value = '';
  document.getElementById('afVal').value = '';
  document.getElementById('afSrcCol').value = '';
  renderAutofillTable();
}

function renderAutofillTable() {
  const body = document.getElementById('autofillTableBody');
  const rules = CONFIG.metadata.autofill_rules || [];
  if (!rules.length) {
    body.innerHTML = '<tr><td colspan="6" class="muted">No autofill rules yet. Use the quick buttons or form above.</td></tr>';
    return;
  }
  body.innerHTML = rules.map((r, i) => `
    <tr>
      <td><code>${escapeHtml(r.column)}</code></td>
      <td><span class="badge">${escapeHtml(r.generator)}</span></td>
      <td>${escapeHtml(r.value == null ? '' : String(r.value))}</td>
      <td>${escapeHtml(r.source_column || '')}</td>
      <td>${r.only_if_missing ? 'Yes' : 'No'}</td>
      <td><button class="sm danger" onclick="CONFIG.metadata.autofill_rules.splice(${i},1); renderAutofillTable();">x</button></td>
    </tr>
  `).join('');
}

/* ---------- ORGANIZATION & SPLITS ---------- */
function setOrgMode(mode) {
  CONFIG.organization.mode = mode;
  if (mode === 'single') {
    CONFIG.organization.enabled_splits = ['all'];
    CONFIG.organization.split_ratios = { all: 1.0 };
    CONFIG.organization.split_by_column = null;
  } else if (mode === 'train_val_test') {
    CONFIG.organization.enabled_splits = ['train', 'val', 'test'];
    CONFIG.organization.split_ratios = { train: 0.70, val: 0.15, test: 0.15 };
    CONFIG.organization.split_by_column = null;
  } else if (mode === 'custom' && !CONFIG.organization.enabled_splits.length) {
    CONFIG.organization.enabled_splits = ['fold_1', 'fold_2'];
    CONFIG.organization.split_ratios = { fold_1: 0.5, fold_2: 0.5 };
  }
  renderOrganizationTab();
}

function renderOrganizationTab() {
  const o = CONFIG.organization;
  document.querySelectorAll('[data-org-mode]').forEach(el =>
    el.classList.toggle('active', el.dataset.orgMode === o.mode)
  );
  document.getElementById('orgTvtBox').style.display = o.mode === 'train_val_test' ? 'block' : 'none';
  document.getElementById('orgCustomBox').style.display = o.mode === 'custom' ? 'block' : 'none';

  const enabled = new Set(o.enabled_splits || []);
  document.getElementById('chkTrain').checked = enabled.has('train');
  document.getElementById('chkVal').checked = enabled.has('val');
  document.getElementById('chkTest').checked = enabled.has('test');
  document.getElementById('ratioTrain').value = o.split_ratios.train ?? 0.7;
  document.getElementById('ratioVal').value = o.split_ratios.val ?? 0.15;
  document.getElementById('ratioTest').value = o.split_ratios.test ?? 0.15;

  document.getElementById('orgSplitByCol').value = o.split_by_column || '';
  document.getElementById('customSplitsList').innerHTML = (o.enabled_splits || []).map((s, i) => `
    <span class="badge">${escapeHtml(s)} (${o.split_ratios[s] ?? 0})
      <a href="#" style="color:var(--danger-ink); margin-left:4px; text-decoration:none;" onclick="removeCustomSplit(${i}); return false;">&times;</a>
    </span>
  `).join('');

  document.getElementById('orgGroupExcl').checked = !!o.spatial_group_exclusive;
  document.getElementById('orgMinDist').value = o.min_distance_m;
  document.getElementById('orgStratify').value = o.stratify_by || '';
  document.getElementById('orgSeed').value = o.seed;
  document.getElementById('orgLayerLayout').value = o.layer_layout || 'unified';
}

function syncTvtSplits() {
  const splits = [];
  const ratios = {};
  if (document.getElementById('chkTrain').checked) {
    splits.push('train');
    ratios.train = parseFloat(document.getElementById('ratioTrain').value || '0');
  }
  if (document.getElementById('chkVal').checked) {
    splits.push('val');
    ratios.val = parseFloat(document.getElementById('ratioVal').value || '0');
  }
  if (document.getElementById('chkTest').checked) {
    splits.push('test');
    ratios.test = parseFloat(document.getElementById('ratioTest').value || '0');
  }
  CONFIG.organization.enabled_splits = splits;
  CONFIG.organization.split_ratios = ratios;
}

function addCustomSplit() {
  const name = document.getElementById('customSplitName').value.trim();
  const ratio = parseFloat(document.getElementById('customSplitRatio').value || '0.25');
  if (!name) return;
  if (!CONFIG.organization.enabled_splits.includes(name)) CONFIG.organization.enabled_splits.push(name);
  CONFIG.organization.split_ratios[name] = ratio;
  document.getElementById('customSplitName').value = '';
  renderOrganizationTab();
}

function removeCustomSplit(idx) {
  const [removed] = CONFIG.organization.enabled_splits.splice(idx, 1);
  if (removed) delete CONFIG.organization.split_ratios[removed];
  renderOrganizationTab();
}

function syncOrgOptions() {
  const o = CONFIG.organization;
  o.split_by_column = document.getElementById('orgSplitByCol').value.trim() || null;
  o.spatial_group_exclusive = document.getElementById('orgGroupExcl').checked;
  o.min_distance_m = parseFloat(document.getElementById('orgMinDist').value || '0');
  o.stratify_by = document.getElementById('orgStratify').value.trim() || null;
  o.seed = parseInt(document.getElementById('orgSeed').value || '42', 10);
  o.layer_layout = document.getElementById('orgLayerLayout').value;
}

/* ---------- SENSORS ---------- */
function toggleSensorsEnabled() {
  CONFIG.sensors.enabled = document.getElementById('sensorsEnabled').checked;
  renderSensorsTab();
}

function renderSensorsTab() {
  const s = CONFIG.sensors;
  document.getElementById('sensorsEnabled').checked = !!s.enabled;
  document.getElementById('sensorsBody').style.opacity = s.enabled ? '1' : '0.45';

  const activeIds = new Set((s.profiles || []).map(p => p.sensor_id));
  document.getElementById('sensorPresetChips').innerHTML = PRESETS.sensors.map(p => `
    <div class="chip ${activeIds.has(p.sensor_id)?'active':''}" onclick="togglePresetSensor('${p.sensor_id}')" title="${escapeHtml(p.description)}">
      ${escapeHtml(p.display_name)}
    </div>
  `).join('');

  const body = document.getElementById('activeSensorsBody');
  if (!s.profiles.length) {
    body.innerHTML = '<tr><td colspan="5" class="muted">No sensors selected.</td></tr>';
  } else {
    body.innerHTML = s.profiles.map((p, i) => `
      <tr>
        <td><strong>${escapeHtml(p.display_name || p.sensor_id)}</strong> <code>${escapeHtml(p.sensor_id)}</code></td>
        <td>${p.resolution_m ?? '—'}</td>
        <td class="muted">${(p.bands || []).join(', ')}</td>
        <td><input type="number" step="0.1" min="0.05" value="${p.weight}" style="width:70px;" onchange="CONFIG.sensors.profiles[${i}].weight=parseFloat(this.value||'1')" /></td>
        <td><button class="sm danger" onclick="CONFIG.sensors.profiles.splice(${i},1); renderSensorsTab();">x</button></td>
      </tr>
    `).join('');
  }

  document.getElementById('sensorStrategy').value = s.strategy || 'split_proportion';
  document.getElementById('sensorPairedSplits').value = (s.paired_splits || ['test']).join(', ');
  document.getElementById('sensorPairedFrac').value = s.paired_fraction ?? 1.0;
  document.getElementById('pairedOptionsRow').style.display = s.strategy === 'paired_test' ? 'flex' : 'none';
}

function togglePresetSensor(sensorId) {
  const idx = CONFIG.sensors.profiles.findIndex(p => p.sensor_id === sensorId);
  if (idx >= 0) {
    CONFIG.sensors.profiles.splice(idx, 1);
  } else {
    const preset = PRESETS.sensors.find(p => p.sensor_id === sensorId);
    CONFIG.sensors.profiles.push({
      sensor_id: preset.sensor_id,
      display_name: preset.display_name,
      weight: 1.0,
      resolution_m: preset.resolution_m,
      bands: [...preset.bands],
      metadata: {},
    });
  }
  renderSensorsTab();
}

function addCustomSensor() {
  const id = document.getElementById('customSensorId').value.trim().toLowerCase();
  const name = document.getElementById('customSensorName').value.trim() || id;
  const res = parseFloat(document.getElementById('customSensorRes').value || '0') || null;
  if (!id) return toast('Enter a custom sensor_id.', true);
  if (CONFIG.sensors.profiles.some(p => p.sensor_id === id)) return toast('Sensor already added.', true);
  CONFIG.sensors.profiles.push({ sensor_id: id, display_name: name, weight: 1.0, resolution_m: res, bands: [], metadata: {} });
  document.getElementById('customSensorId').value = '';
  document.getElementById('customSensorName').value = '';
  document.getElementById('customSensorRes').value = '';
  renderSensorsTab();
}

function syncSensorOptions() {
  CONFIG.sensors.strategy = document.getElementById('sensorStrategy').value;
  CONFIG.sensors.paired_splits = document.getElementById('sensorPairedSplits').value
    .split(',').map(s => s.trim()).filter(Boolean);
  CONFIG.sensors.paired_fraction = parseFloat(document.getElementById('sensorPairedFrac').value || '1');
  document.getElementById('pairedOptionsRow').style.display = CONFIG.sensors.strategy === 'paired_test' ? 'flex' : 'none';
}

/* ---------- FORMATS, PREVIEW & BUILD ---------- */
function renderFormats() {
  const fmts = new Set(CONFIG.inventory.export_formats || ['gpkg', 'parquet', 'csv']);
  document.querySelectorAll('.fmtChk').forEach(el => { el.checked = fmts.has(el.value); });
}

function syncFormats() {
  CONFIG.inventory.export_formats = Array.from(document.querySelectorAll('.fmtChk'))
    .filter(el => el.checked).map(el => el.value);
}

async function runPreview() {
  syncBasicFields(); syncProjection(); syncMetadataCarry(); syncOrgOptions(); syncSensorOptions(); syncFormats();
  toast('Computing preview...');
  try {
    PREVIEW_DATA = await apiPost('/api/preview', { config: CONFIG });
    switchTab('preview');
    renderPreviewResults(PREVIEW_DATA);
    toast(`Preview ready: ${PREVIEW_DATA.total_aois} AOIs, ${PREVIEW_DATA.total_manifest_rows} manifest rows (${PREVIEW_DATA.elapsed_seconds}s)`);
  } catch (err) {
    toast('Preview error: ' + err.message, true);
  }
}

async function runBuild() {
  syncBasicFields(); syncProjection(); syncMetadataCarry(); syncOrgOptions(); syncSensorOptions(); syncFormats();
  toast('Building inventory...');
  try {
    const res = await apiPost('/api/build', { config: CONFIG });
    const rep = res.report;
    switchTab('preview');
    const box = document.getElementById('buildResultBox');
    box.style.display = 'block';
    box.innerHTML = `
      <strong>Inventory built successfully in ${rep.elapsed_seconds}s!</strong><br/>
      Output dir: <code>${escapeHtml(rep.output_dir)}</code><br/>
      GeoPackage: <code>${escapeHtml(rep.output_gpkg_path || '(disabled)')}</code> |
      Manifest CSV: <code>${escapeHtml(rep.manifest_csv_path || '(disabled)')}</code> |
      Config YAML: <code>${escapeHtml(rep.config_snapshot_path)}</code>
    `;
    toast('Inventory built and exported!');
    if (IS_EMBED) {
      window.parent.postMessage({ type: 'geotools:inventoryBuilt', report: rep }, '*');
    }
    await runPreview();
  } catch (err) {
    toast('Build failed: ' + err.message, true);
  }
}

/* ---------- INVENTORY MAIN INDEX & STATISTICS ---------- */
function populateInventoryMainSelector(mains, activePath) {
  const sel = document.getElementById('invMainSelect');
  const inp = document.getElementById('invMainPathInput');
  if (!sel || !inp) return;
  const list = Array.from(new Set([...(activePath ? [activePath] : []), ...(mains || [])].filter(Boolean)));
  if (!list.length) {
    sel.innerHTML = '<option value="">-- No inventory_main.json found --</option>';
  } else {
    sel.innerHTML = list.map(p => `<option value="${escapeHtml(p)}">${escapeHtml(p)}</option>`).join('');
  }
  if (activePath) {
    sel.value = activePath;
    inp.value = activePath;
  }
}

function onInventoryMainSelectChanged() {
  const val = document.getElementById('invMainSelect').value;
  if (val) {
    document.getElementById('invMainPathInput').value = val;
    loadInventoryMainPath(val, false);
  }
}

async function loadInventoryMainFromInput(refresh) {
  const p = document.getElementById('invMainPathInput').value.trim();
  if (!p) return toast('Enter a path to inventory_main.json (or use Scan Folder).', true);
  await loadInventoryMainPath(p, refresh);
}

async function loadInventoryMainPath(mainPath, refresh = false, silent = false) {
  if (!silent) toast(refresh ? 'Refreshing inventory statistics from disk...' : 'Loading inventory_main.json...');
  try {
    const data = await apiPost('/api/inventory-main/load', { path: mainPath, refresh: !!refresh });
    PREVIEW_DATA = data;
    populateInventoryMainSelector(PRESETS ? PRESETS.discovered_inventory_mains : [], data.main_path);
    renderPreviewResults(data);
    if (!silent) toast(`Loaded inventory index: ${(data.inventory && data.inventory.name) || data.main_path}`);
  } catch (err) {
    if (!silent) toast('Failed to load inventory index: ' + err.message, true);
  }
}

async function scanDirectoryToMain() {
  const raw = document.getElementById('invMainPathInput').value.trim();
  let dir = raw;
  if (dir.endsWith('inventory_main.json')) {
    dir = dir.replace(/[/]?inventory_main[.]json$/, '');
  }
  if (!dir) dir = (PRESETS && PRESETS.workspace_dir) || '';
  if (!dir) return toast('Enter an inventory folder path to scan.', true);
  toast('Scanning inventory directory & generating inventory_main.json...');
  try {
    const data = await apiPost('/api/inventory-main/scan', { directory: dir });
    PREVIEW_DATA = data;
    if (PRESETS) {
      const existing = PRESETS.discovered_inventory_mains || [];
      if (!existing.includes(data.main_path)) existing.unshift(data.main_path);
      PRESETS.discovered_inventory_mains = existing;
    }
    populateInventoryMainSelector(PRESETS ? PRESETS.discovered_inventory_mains : [], data.main_path);
    renderPreviewResults(data);
    toast(`Generated index: ${data.main_path}`);
  } catch (err) {
    toast('Directory scan failed: ' + err.message, true);
  }
}

function renderPreviewResults(data) {
  document.getElementById('kpiAois').textContent = data.total_aois ?? '—';
  document.getElementById('kpiRows').textContent = data.total_manifest_rows ?? '—';
  document.getElementById('kpiGroups').textContent = data.total_groups ?? '—';
  document.getElementById('kpiPairs').textContent = data.paired_aois ?? '—';

  const badge = document.getElementById('invMainBadge');
  if (badge) {
    if (data.inventory && data.inventory.name) {
      const inv = data.inventory;
      badge.innerHTML = `<strong>${escapeHtml(inv.name)}</strong> v${escapeHtml(inv.version || '1.0')} • <code>${escapeHtml(inv.layout || 'modular')}</code> • <code>${escapeHtml(inv.crs || '—')}</code>` +
        (data.generated_utc ? ` • synced ${escapeHtml(data.generated_utc)}` : '');
    } else {
      badge.textContent = 'In-memory builder draft preview';
    }
  }

  const candCard = document.getElementById('kpiCandidatesCard');
  if (data.total_candidate_aois && data.total_candidate_aois !== data.total_aois) {
    candCard.style.display = 'block';
    document.getElementById('kpiCandidates').textContent = data.total_candidate_aois;
  } else {
    candCard.style.display = 'none';
  }

  // Review progress card (when linked review_hub exists).
  const rp = data.review_progress;
  const rpCard = document.getElementById('reviewProgressCard');
  const kpiRevCard = document.getElementById('kpiReviewCard');
  if (rp && rp.total_samples > 0) {
    kpiRevCard.style.display = 'block';
    document.getElementById('kpiReview').textContent = `${rp.accepted} / ${rp.goal_accepted || rp.total_samples}`;
    rpCard.style.display = 'block';
    const pctDone = rp.goal_accepted
      ? Math.min(100, Math.round((rp.accepted / rp.goal_accepted) * 100))
      : Math.round((rp.reviewed / rp.total_samples) * 100);
    document.getElementById('reviewProgressMeta').textContent =
      `Accepted: ${rp.accepted} | Rejected: ${rp.rejected} | Pending: ${rp.pending} | Total: ${rp.total_samples}` +
      (rp.goal_accepted ? ` (Goal: ${rp.goal_accepted} accepted — ${pctDone}%)` : '');
    document.getElementById('reviewProgressBars').innerHTML = `
      <div class="bar-row">
        <span style="width:140px;">Accepted Progress</span>
        <div class="bar-track"><div class="bar-fill" style="width:${pctDone}%; background:var(--ok);"></div></div>
        <span style="width:95px; text-align:right;">${rp.accepted} (${pctDone}%)</span>
      </div>`;
    const rTbl = document.getElementById('reviewBreakdownTable');
    if (rp.breakdown && rp.breakdown.length) {
      rTbl.innerHTML =
        '<thead><tr><th>Sensor</th><th>Split</th><th>Class</th><th>Accepted</th><th>Rejected</th><th>Pending</th><th>Total</th></tr></thead>' +
        '<tbody>' + rp.breakdown.map(b => `
          <tr>
            <td><code>${escapeHtml(b.sensor_id || '—')}</code></td>
            <td>${escapeHtml(b.split || '—')}</td>
            <td>${escapeHtml(b.class_candidate || '—')}</td>
            <td style="color:var(--ok); font-weight:600;">${b.accepted}</td>
            <td style="color:var(--danger);">${b.rejected}</td>
            <td class="muted">${b.pending}</td>
            <td>${b.total}</td>
          </tr>`).join('') + '</tbody>';
    } else {
      rTbl.innerHTML = '';
    }
  } else {
    kpiRevCard.style.display = 'none';
    rpCard.style.display = 'none';
  }

  // Distribution breakdown bars (core + extra metadata distributions).
  const splitDenom = Object.values(data.counts_by_split || {}).reduce((a, b) => a + b, 0) || data.total_aois || 1;
  const classDenom = Object.values(data.counts_by_class || {}).reduce((a, b) => a + b, 0) || data.total_aois || 1;
  const sensorDenom = Object.values(data.counts_by_sensor || {}).reduce((a, b) => a + b, 0) || data.total_manifest_rows || 1;
  const sourceDenom = Object.values(data.counts_by_source || {}).reduce((a, b) => a + b, 0) || data.total_aois || 1;
  const sections = [
    ['By Split', data.counts_by_split, splitDenom],
    ['By Class', data.counts_by_class, classDenom],
    ['By Sensor (Manifest Rows)', data.counts_by_sensor, sensorDenom],
    ['By Source', data.counts_by_source, sourceDenom],
  ];
  Object.entries(data.extra_distributions || {}).forEach(([title, counts]) => {
    const denom = Object.values(counts || {}).reduce((a, b) => a + b, 0) || 1;
    sections.push([title, counts, denom]);
  });
  document.getElementById('breakdownContainer').innerHTML = sections.map(([title, counts, total]) => {
    const entries = Object.entries(counts || {});
    if (!entries.length) return '';
    const rows = entries.map(([k, v]) => {
      const pct = total > 0 ? Math.round((v / total) * 100) : 0;
      return `<div class="bar-row"><span style="width:155px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="${escapeHtml(k)}">${escapeHtml(k)}</span>
        <div class="bar-track"><div class="bar-fill" style="width:${pct}%;"></div></div>
        <span style="width:82px; text-align:right;">${v} (${pct}%)</span></div>`;
    }).join('');
    return `<h3>${escapeHtml(title)}</h3>${rows}`;
  }).join('') || '<div class="muted">No distributions available.</div>';

  // File directory & GeoPackage layers card.
  const filesCard = document.getElementById('invFilesCard');
  const filesObj = data.files;
  if (filesObj && ((filesObj.core && filesObj.core.length) || (filesObj.sources && filesObj.sources.length))) {
    filesCard.style.display = 'block';
    const allFiles = [
      ...(filesObj.core || []),
      ...(filesObj.sources || []),
      ...(filesObj.runs || []),
    ];
    document.getElementById('invFilesMeta').textContent =
      `${allFiles.length} registered paths • ${(data.layers || []).length} vector layers`;
    document.getElementById('invFilesTable').innerHTML =
      '<thead><tr><th>Role</th><th>Label</th><th>Path</th><th>Size</th><th>Status</th></tr></thead>' +
      '<tbody>' + allFiles.map(f => `
        <tr>
          <td><span class="badge">${escapeHtml(f.role)}</span></td>
          <td>${escapeHtml(f.label)}</td>
          <td><code title="${escapeHtml(f.absolute_path || f.path)}">${escapeHtml(f.path)}</code></td>
          <td class="muted">${f.is_dir ? 'DIR' : (f.size_mb != null ? f.size_mb + ' MB' : '—')}</td>
          <td>${f.exists ? '<span style="color:var(--ok);">OK</span>' : '<span style="color:var(--danger);">Missing</span>'}</td>
        </tr>`).join('') + '</tbody>';

    document.getElementById('invLayersTable').innerHTML =
      '<thead><tr><th>File</th><th>Layer</th><th>Geom</th><th>Features</th><th>CRS</th><th>Columns</th></tr></thead>' +
      '<tbody>' + (data.layers || []).map(l => `
        <tr>
          <td><code>${escapeHtml(l.file)}</code></td>
          <td><strong>${escapeHtml(l.layer)}</strong></td>
          <td class="muted">${escapeHtml(l.geometry_type)}</td>
          <td>${l.feature_count}</td>
          <td class="muted">${escapeHtml(l.crs || '—')}</td>
          <td class="muted" style="max-width:220px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap;" title="${escapeHtml((l.columns || []).join(', '))}">${(l.columns || []).length} cols</td>
        </tr>`).join('') + '</tbody>';
  } else {
    filesCard.style.display = 'none';
  }

  const tbl = document.getElementById('previewRowsTable');
  const cols = data.columns || [];
  tbl.innerHTML =
    '<thead><tr>' + cols.map(c => `<th>${escapeHtml(c)}</th>`).join('') + '</tr></thead>' +
    '<tbody>' + (data.sample_rows || []).map(r =>
      '<tr>' + cols.map(c => `<td>${escapeHtml(r[c] == null ? '' : String(r[c]))}</td>`).join('') + '</tr>'
    ).join('') + '</tbody>';

  drawMap();
}

function drawMap() {
  const canvas = document.getElementById('mapCanvas');
  const ctx = canvas.getContext('2d');
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  if (!PREVIEW_DATA || !PREVIEW_DATA.map_points || !PREVIEW_DATA.map_points.length) return;

  const pts = PREVIEW_DATA.map_points;
  const colorBy = document.getElementById('mapColorBy').value;
  const keys = Array.from(new Set(pts.map(p => p[colorBy]))).sort();
  const colorMap = {};
  keys.forEach((k, i) => { colorMap[k] = PALETTE[i % PALETTE.length]; });

  let minLon = Infinity, maxLon = -Infinity, minLat = Infinity, maxLat = -Infinity;
  pts.forEach(p => {
    if (p.lon < minLon) minLon = p.lon;
    if (p.lon > maxLon) maxLon = p.lon;
    if (p.lat < minLat) minLat = p.lat;
    if (p.lat > maxLat) maxLat = p.lat;
  });
  const pad = 28;
  const spanLon = Math.max(maxLon - minLon, 0.01);
  const spanLat = Math.max(maxLat - minLat, 0.01);

  pts.forEach(p => {
    const x = pad + ((p.lon - minLon) / spanLon) * (canvas.width - 2 * pad);
    const y = canvas.height - pad - ((p.lat - minLat) / spanLat) * (canvas.height - 2 * pad);
    ctx.fillStyle = colorMap[p[colorBy]] || '#3b82f6';
    ctx.beginPath();
    ctx.arc(x, y, pts.length > 500 ? 3 : 5, 0, Math.PI * 2);
    ctx.fill();
  });

  document.getElementById('mapLegend').innerHTML = keys.map(k =>
    `<span class="badge" style="border-left:6px solid ${colorMap[k]};">${escapeHtml(k)}</span>`
  ).join('');
  document.getElementById('mapHover').textContent =
    `Showing ${pts.length} AOI centroids (Lon ${minLon.toFixed(3)}..${maxLon.toFixed(3)}, Lat ${minLat.toFixed(3)}..${maxLat.toFixed(3)})` +
    (PREVIEW_DATA.map_truncated ? ' [truncated]' : '');
}

/* ---------- FILE BROWSER & CONFIG MODALS ---------- */
async function openFileBrowser(target) {
  BROWSER_TARGET = target;
  document.getElementById('browserModal').classList.add('open');
  await loadBrowserDir(PRESETS.workspace_dir);
}

async function loadBrowserDir(dirPath) {
  try {
    const data = await apiGet('/api/browse?dir=' + encodeURIComponent(dirPath));
    BROWSER_PARENT = data.parent;
    document.getElementById('browserDirInput').value = data.directory;
    const items = [];
    data.directories.forEach(d => {
      items.push(`<div class="file-item" onclick="loadBrowserDir('${escapeAttr(d.path)}')">
        <span><strong>[DIR]</strong> ${escapeHtml(d.name)}</span><span class="muted">Open</span>
      </div>`);
    });
    data.files.forEach(f => {
      items.push(`<div class="file-item" onclick="selectBrowserFile('${escapeAttr(f.path)}')">
        <span>${escapeHtml(f.name)} <span class="badge">${escapeHtml(f.ext)}</span></span>
        <span class="muted">${f.size_kb} KB</span>
      </div>`);
    });
    document.getElementById('browserList').innerHTML = items.join('') || '<div class="muted">No geospatial files in this folder.</div>';
  } catch (err) {
    toast('Browse error: ' + err.message, true);
  }
}

function goParentDir() {
  if (BROWSER_PARENT) loadBrowserDir(BROWSER_PARENT);
}

async function selectBrowserFile(filePath) {
  closeModal('browserModal');
  if (BROWSER_TARGET === 'filter') {
    document.getElementById('fltVal').value = filePath;
    document.getElementById('fltOp').value = 'exclude_file';
  } else if (BROWSER_TARGET === 'inventory_main') {
    document.getElementById('invMainPathInput').value = filePath;
    if (filePath.endsWith('.json')) {
      await loadInventoryMainPath(filePath, false);
    }
  } else {
    await addSourceByPath(filePath);
  }
}

function openConfigModal(mode) {
  CONFIG_MODAL_MODE = mode;
  document.getElementById('configModalTitle').textContent = mode === 'load' ? 'Load Modular Config YAML' : 'Save Modular Config YAML';
  document.getElementById('configPathInput').value = PRESETS.default_config_path || 'inventory_config.yaml';
  document.getElementById('configModal').classList.add('open');
}

async function executeConfigModal() {
  const path = document.getElementById('configPathInput').value.trim();
  if (!path) return;
  try {
    if (CONFIG_MODAL_MODE === 'load') {
      const res = await apiPost('/api/config/load', { path });
      CONFIG = res.config;
      renderAll();
      toast('Loaded config: ' + res.path);
    } else {
      syncBasicFields(); syncProjection(); syncMetadataCarry(); syncOrgOptions(); syncSensorOptions(); syncFormats();
      const res = await apiPost('/api/config/save', { path, config: CONFIG });
      toast('Saved config: ' + res.saved_path);
    }
    closeModal('configModal');
  } catch (err) {
    toast(err.message, true);
  }
}

function escapeHtml(s) {
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}
function escapeAttr(s) {
  return String(s).replace(/\\\\/g,'\\\\\\\\').replace(/'/g,"\\\\'");
}

init();
</script>
</body>
</html>
"""
