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

  <!-- TAB 5: PREVIEW, MAP & EXPORT -->
  <section id="tab-preview" class="panel">
    <div class="card">
      <h2>
        <span>Export Formats &amp; Actions</span>
        <div class="header-actions">
          <button class="primary" onclick="runPreview()">Refresh Preview</button>
          <button class="success" onclick="runBuild()">Build &amp; Export Inventory</button>
        </div>
      </h2>
      <div class="row">
        <label class="check-row"><input type="checkbox" class="fmtChk" value="gpkg" onchange="syncFormats()" /> GeoPackage (.gpkg)</label>
        <label class="check-row"><input type="checkbox" class="fmtChk" value="parquet" onchange="syncFormats()" /> Manifest Parquet (.parquet)</label>
        <label class="check-row"><input type="checkbox" class="fmtChk" value="csv" onchange="syncFormats()" /> Manifest CSV (.csv)</label>
        <label class="check-row"><input type="checkbox" class="fmtChk" value="geojson" onchange="syncFormats()" /> WGS 84 GeoJSON (.geojson)</label>
      </div>
      <div id="buildResultBox" style="display:none; margin-top:10px; padding:10px; border-radius:8px; background:var(--ok-bg); color:var(--ok-ink);"></div>
    </div>

    <div class="kpi-grid">
      <div class="kpi"><div class="label">Unique AOIs</div><div class="val" id="kpiAois">—</div></div>
      <div class="kpi"><div class="label">Manifest Rows</div><div class="val" id="kpiRows">—</div></div>
      <div class="kpi"><div class="label">Spatial Groups</div><div class="val" id="kpiGroups">—</div></div>
      <div class="kpi"><div class="label">Paired AOIs</div><div class="val" id="kpiPairs">—</div></div>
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
        <div id="mapHover" class="muted" style="margin-top:6px;">Run Preview to visualize AOIs on the map.</div>
      </div>

      <div class="card">
        <h2>Distribution Breakdown</h2>
        <div id="breakdownContainer" class="muted">Run Preview to compute split, class, and sensor counts.</div>
      </div>
    </div>

    <div class="card">
      <h2>Resulting Manifest Schema &amp; Sample Rows</h2>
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

function closeModal(id) { document.getElementById(id).classList.remove('open'); }

async function apiGet(url) {
  const r = await fetch(url);
  const data = await r.json();
  if (!r.ok || data.ok === false) throw new Error(data.error || ('HTTP ' + r.status));
  return data;
}

async function apiPost(url, body) {
  const r = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  const data = await r.json();
  if (!r.ok || data.ok === false) throw new Error(data.error || ('HTTP ' + r.status));
  return data;
}

async function init() {
  try {
    PRESETS = await apiGet('/api/presets');
    CONFIG = PRESETS.initial_config;
    populatePresetControls();
    renderAll();
  } catch (err) {
    toast('Failed to initialize Inventory Hub: ' + err.message, true);
  }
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
    await runPreview();
  } catch (err) {
    toast('Build failed: ' + err.message, true);
  }
}

function renderPreviewResults(data) {
  document.getElementById('kpiAois').textContent = data.total_aois;
  document.getElementById('kpiRows').textContent = data.total_manifest_rows;
  document.getElementById('kpiGroups').textContent = data.total_groups;
  document.getElementById('kpiPairs').textContent = data.paired_aois;

  const sections = [
    ['By Split', data.counts_by_split, data.total_aois],
    ['By Class', data.counts_by_class, data.total_aois],
    ['By Sensor (Manifest Rows)', data.counts_by_sensor, data.total_manifest_rows],
    ['By Source', data.counts_by_source, data.total_aois],
  ];
  document.getElementById('breakdownContainer').innerHTML = sections.map(([title, counts, total]) => {
    const rows = Object.entries(counts || {}).map(([k, v]) => {
      const pct = total > 0 ? Math.round((v / total) * 100) : 0;
      return `<div class="bar-row"><span style="width:120px; overflow:hidden; text-overflow:ellipsis;">${escapeHtml(k)}</span>
        <div class="bar-track"><div class="bar-fill" style="width:${pct}%;"></div></div>
        <span style="width:75px; text-align:right;">${v} (${pct}%)</span></div>`;
    }).join('');
    return `<h3>${title}</h3>${rows || '<div class="muted">—</div>'}`;
  }).join('');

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
