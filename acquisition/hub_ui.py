"""Dark-theme English HTML/CSS/JS renderer for the geo-tools Acquisition Hub."""

from __future__ import annotations


def render_acquisition_hub_html() -> str:
  """Returns the self-contained single-page Acquisition Hub HTML application."""
  return """<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>geo-tools Acquisition Hub</title>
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
  .brand h1 { margin: 0; font-size: 16px; font-weight: 700; }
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
  }
  button:hover { border-color: var(--accent); }
  button.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
  button.primary:hover { background: var(--accent-hover); }
  button.success { background: var(--ok); border-color: var(--ok); color: #052e16; }
  button.warn { background: var(--warn-bg); border-color: var(--warn); color: var(--warn-ink); }
  button.danger { background: var(--danger-bg); border-color: var(--danger); color: var(--danger-ink); }
  button.sm { padding: 4px 8px; font-size: 11px; }
  input, select {
    font-family: inherit;
    font-size: 12px;
    background: var(--input-bg);
    color: var(--ink);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 6px 8px;
  }
  input:focus, select:focus { outline: none; border-color: var(--accent); }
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
  .tab.active { background: var(--bg); color: var(--ink); border-color: var(--border); }
  main { max-width: 1440px; margin: 0 auto; padding: 18px 20px 60px; }
  .panel { display: none; }
  .panel.active { display: block; }
  .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(380px, 1fr)); gap: 16px; }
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
  .card h3 { margin: 12px 0 6px; font-size: 12px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.4px; }
  .muted { color: var(--muted); font-size: 12px; }
  .row { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 10px; }
  .field { display: flex; flex-direction: column; gap: 4px; min-width: 140px; flex: 1; }
  .field label { font-size: 11px; font-weight: 600; color: var(--muted); text-transform: uppercase; }
  .check-row { display: flex; align-items: center; gap: 6px; font-size: 12px; cursor: pointer; }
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
  .badge {
    display: inline-block;
    padding: 2px 7px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 600;
    background: var(--badge-bg);
  }
  .badge.ok { background: var(--ok-bg); color: var(--ok-ink); }
  .badge.warn { background: var(--warn-bg); color: var(--warn-ink); }
  .badge.danger { background: var(--danger-bg); color: var(--danger-ink); }
  table { width: 100%; border-collapse: collapse; font-size: 12px; }
  th, td { text-align: left; padding: 7px 8px; border-bottom: 1px solid var(--border); vertical-align: middle; }
  th { color: var(--muted); font-size: 11px; text-transform: uppercase; }
  .table-wrap { overflow-x: auto; max-height: 340px; overflow-y: auto; border: 1px solid var(--border); border-radius: 8px; }
  .kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(145px, 1fr)); gap: 10px; margin-bottom: 14px; }
  .kpi { background: var(--surface-2); border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; }
  .kpi .label { font-size: 11px; color: var(--muted); text-transform: uppercase; }
  .kpi .val { font-size: 20px; font-weight: 700; margin-top: 2px; }
  .progress-bar {
    width: 100%;
    height: 16px;
    background: var(--input-bg);
    border: 1px solid var(--border);
    border-radius: 999px;
    overflow: hidden;
    margin-bottom: 12px;
  }
  .progress-fill {
    height: 100%;
    width: 0%;
    background: linear-gradient(90deg, #3b82f6, #22c55e);
    transition: width 0.25s ease;
  }
  .log-box {
    background: var(--input-bg);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 10px;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 11px;
    max-height: 280px;
    overflow-y: auto;
    white-space: pre-wrap;
  }
  .gallery { display: grid; grid-template-columns: repeat(auto-fill, minmax(210px, 1fr)); gap: 12px; }
  .thumb-card {
    background: var(--surface-2);
    border: 1px solid var(--border);
    border-radius: 8px;
    overflow: hidden;
  }
  .thumb-card img { width: 100%; height: 180px; object-fit: cover; display: block; background: #000; }
  .thumb-card .cap { padding: 8px; font-size: 11px; }
  code { background: var(--input-bg); padding: 2px 5px; border-radius: 4px; font-size: 11px; }
  #toast {
    position: fixed; bottom: 18px; right: 20px;
    background: var(--surface-2); border: 1px solid var(--accent);
    padding: 10px 14px; border-radius: 8px; box-shadow: var(--shadow);
    z-index: 90; display: none; max-width: 480px;
  }
  .modal-backdrop {
    position: fixed; inset: 0; background: rgba(0, 0, 0, 0.65);
    display: none; align-items: center; justify-content: center; z-index: 60; padding: 16px;
  }
  .modal-backdrop.open { display: flex; }
  .modal {
    background: var(--surface); border: 1px solid var(--border-strong);
    border-radius: 10px; width: min(760px, 95vw); max-height: 82vh;
    display: flex; flex-direction: column; overflow: hidden;
  }
  .modal-head { padding: 12px 16px; border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; }
  .modal-body { padding: 14px 16px; overflow-y: auto; flex: 1; }
  .file-item { display: flex; justify-content: space-between; padding: 6px 8px; border-bottom: 1px solid var(--border); cursor: pointer; }
  .file-item:hover { background: var(--surface-2); }
</style>
</head>
<body>

<header>
  <div class="brand">
    <h1>geo-tools Acquisition Hub</h1>
    <span class="pill">Unified STAC + XYZ Tiles</span>
  </div>
  <div class="header-actions">
    <button onclick="openConfigModal('load')">Load YAML</button>
    <button onclick="openConfigModal('save')">Save YAML</button>
    <button class="primary" onclick="runPlan()">Dry-Run Plan</button>
    <button class="warn" onclick="startRun(true)">Run Pilot</button>
    <button class="success" onclick="startRun(false)">Run Full</button>
    <button onclick="toggleTheme()">Theme</button>
  </div>
</header>

<div class="tabs">
  <button class="tab active" data-tab="inventory" onclick="switchTab('inventory')">1. Inventory &amp; Pilot</button>
  <button class="tab" data-tab="providers" onclick="switchTab('providers')">2. Satellites &amp; XYZ Providers</button>
  <button class="tab" data-tab="output" onclick="switchTab('output')">3. Output, Metadata &amp; Workers</button>
  <button class="tab" data-tab="progress" onclick="switchTab('progress')">4. Live Download &amp; Logs</button>
  <button class="tab" data-tab="reports" onclick="switchTab('reports')">5. Previews, Reports &amp; Review</button>
</div>

<main>
  <!-- TAB 1: INVENTORY & PILOT -->
  <section id="tab-inventory" class="panel active">
    <div class="card">
      <h2>Acquisition Run Identity &amp; Inventory Source</h2>
      <div class="row">
        <div class="field"><label>Run Name</label><input id="acqName" type="text" onchange="syncBasic()" /></div>
        <div class="field" style="flex:2;"><label>Output Runs Directory</label><input id="acqOutDir" type="text" onchange="syncBasic()" /></div>
        <div class="field" style="flex:2;"><label>XYZ Tile Cache Directory</label><input id="acqCacheDir" type="text" onchange="syncBasic()" /></div>
      </div>
      <div class="row">
        <div class="field" style="flex:3;">
          <label>Inventory Manifest / Vector File (.parquet, .csv, .gpkg, .shp)</label>
          <input id="invPath" type="text" placeholder="Path to inventory_manifest.parquet, inventory.gpkg, sampling_plan.gpkg..." onchange="syncInventory()" />
        </div>
        <button style="margin-top:16px;" onclick="openBrowser()">Browse</button>
        <button class="primary" style="margin-top:16px;" onclick="inspectInventory()">Inspect Inventory</button>
      </div>
      <div id="invSummaryBox" class="muted">Select an inventory output from Inventory Hub or sampling pipeline and click Inspect.</div>
      <div class="row" style="margin-top:10px;">
        <div class="field"><label>Filter Splits (comma)</label><input id="fltSplits" placeholder="all or train,val,test" onchange="syncInventory()" /></div>
        <div class="field"><label>Filter Classes (comma)</label><input id="fltClasses" placeholder="all or positive,negative" onchange="syncInventory()" /></div>
        <div class="field"><label>Target CRS Override (optional)</label><input id="invCrs" placeholder="inherit from inventory" onchange="syncInventory()" /></div>
      </div>
      <label class="check-row">
        <input id="respectManifestSensor" type="checkbox" onchange="syncInventory()" />
        Respect pre-assigned <code>sensor_id</code> column from inventory manifest (uncheck to run every enabled provider on all AOIs)
      </label>
    </div>

    <div class="card">
      <h2>
        <span>Pilot Mode (Test Small Stratified Subset Before Full Download)</span>
        <label class="check-row"><input id="pilotEnabled" type="checkbox" onchange="syncPilot()" /> Enable Pilot by Default</label>
      </h2>
      <div class="row">
        <div class="field" style="max-width:160px;"><label>Max Pilot AOIs</label><input id="pilotMaxAois" type="number" min="1" onchange="syncPilot()" /></div>
        <div class="field" style="max-width:120px;"><label>Seed</label><input id="pilotSeed" type="number" onchange="syncPilot()" /></div>
        <div class="field"><label>Stratify By (comma)</label><input id="pilotStratify" placeholder="split,class_label" onchange="syncPilot()" /></div>
        <label class="check-row" style="margin-top:16px;"><input id="pilotPreferPaired" type="checkbox" onchange="syncPilot()" /> Prioritize paired cross-sensor AOIs</label>
      </div>
    </div>
  </section>

  <!-- TAB 2: PROVIDERS -->
  <section id="tab-providers" class="panel">
    <div class="card">
      <h2>Add Built-in Satellite (STAC) &amp; Web-Tile (XYZ/Quadkey) Presets</h2>
      <h3>Optical, SAR &amp; Elevation STAC Satellites</h3>
      <div id="stacPresetChips" class="chip-group" style="margin-bottom:12px;"></div>
      <h3>XYZ / Quadkey Web-Tile Basemaps</h3>
      <div id="xyzPresetChips" class="chip-group" style="margin-bottom:12px;"></div>
      <div class="row">
        <button class="primary sm" onclick="addCustomProvider('stac')">+ Add Custom STAC Provider</button>
        <button class="primary sm" onclick="addCustomProvider('xyz')">+ Add Custom XYZ / Quadkey Provider</button>
      </div>
    </div>

    <div class="card">
      <h2>Configured Acquisition Providers</h2>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>On</th><th>Name</th><th>Protocol</th><th>Sensor ID</th><th>Resolution</th><th>Bands / Zoom</th><th>Dtype</th><th>Actions</th>
            </tr>
          </thead>
          <tbody id="providersTableBody"></tbody>
        </table>
      </div>
    </div>

    <div class="card" id="providerEditorCard" style="display:none;">
      <h2>
        <span id="providerEditorTitle">Edit Provider</span>
        <span id="providerEditorProto" class="badge"></span>
      </h2>
      <div class="row">
        <div class="field"><label>Provider Name</label><input id="peName" onchange="saveProviderEdit()" /></div>
        <div class="field"><label>Sensor ID (Manifest / Review)</label><input id="peSensorId" onchange="saveProviderEdit()" /></div>
        <div class="field"><label>Resolution Mode</label>
          <select id="peResMode" onchange="saveProviderEdit(); toggleResModeUI();">
            <option value="meters">Meters (GSD m/px)</option>
            <option value="pixels">Exact Pixels (W x H)</option>
          </select>
        </div>
        <div class="field" id="peGsdWrap"><label>Target GSD (meters/px)</label><input id="peGsd" type="number" step="any" onchange="saveProviderEdit()" /></div>
        <div class="field" id="peWidthWrap" style="display:none;"><label>Width (px)</label><input id="peWidth" type="number" min="16" onchange="saveProviderEdit()" /></div>
        <div class="field" id="peHeightWrap" style="display:none;"><label>Height (px)</label><input id="peHeight" type="number" min="16" onchange="saveProviderEdit()" /></div>
      </div>

      <div class="row">
        <div class="field"><label>Output Dtype</label><select id="peDtype" onchange="saveProviderEdit()"></select></div>
        <div class="field"><label>Normalization</label><select id="peNorm" onchange="saveProviderEdit()"></select></div>
        <div class="field"><label>Resampling</label><select id="peResamp" onchange="saveProviderEdit()"></select></div>
        <div class="field"><label>Max NoData Fraction (0..1)</label><input id="peMaxNodata" type="number" step="0.01" min="0" max="1" onchange="saveProviderEdit()" /></div>
      </div>

      <div id="peStacSection">
        <h3>STAC Catalog, Bands &amp; Radiometry</h3>
        <div class="row">
          <div class="field" style="flex:2;"><label>STAC API URL</label><input id="peStacUrl" onchange="saveProviderEdit()" /></div>
          <div class="field"><label>Collection ID</label><input id="peCollection" onchange="saveProviderEdit()" /></div>
          <div class="field"><label>COG Mirror URL (optional)</label><input id="peCogMirror" placeholder="e.g. https://cbers-pds.s3.amazonaws.com" onchange="saveProviderEdit()" /></div>
        </div>
        <div class="row">
          <div class="field"><label>Start Date</label><input id="peStartDate" type="text" placeholder="2023-07-01" onchange="saveProviderEdit()" /></div>
          <div class="field"><label>End Date</label><input id="peEndDate" type="text" placeholder="2023-10-01" onchange="saveProviderEdit()" /></div>
          <div class="field"><label>Max Cloud Cover (%)</label><input id="peMaxCloud" type="number" min="0" max="100" onchange="saveProviderEdit()" /></div>
        </div>
        <div class="row">
          <div class="field" style="flex:2;"><label>Selected Bands (comma-separated, e.g. R,G,B,NIR)</label><input id="peBands" onchange="saveProviderEdit()" /></div>
          <div class="field" style="flex:2;"><label>Band-to-Asset Map (JSON, e.g. {"R":"red","NIR":"nir"})</label><input id="peBandAssets" onchange="saveProviderEdit()" /></div>
        </div>
        <div class="row">
          <label class="check-row"><input id="pePansharpen" type="checkbox" onchange="saveProviderEdit()" /> Enable Gram-Schmidt Pansharpening</label>
          <input id="pePanKey" placeholder="PAN asset key (e.g. BAND0)" style="width:180px;" onchange="saveProviderEdit()" />
          <label class="check-row"><input id="peIdw" type="checkbox" onchange="saveProviderEdit()" /> IDW NoData Gap Fill</label>
          <input id="peIdwDist" type="number" step="1" style="width:90px;" title="Max IDW distance (m)" onchange="saveProviderEdit()" />
          <label class="check-row"><input id="peScreen" type="checkbox" onchange="saveProviderEdit()" /> Preview Screening</label>
        </div>
      </div>

      <div id="peXyzSection" style="display:none;">
        <h3>XYZ / Quadkey Tile Settings</h3>
        <div class="row">
          <div class="field" style="flex:2;"><label>URL Template ({z},{x},{y},{s},{quadkey},{api_key})</label><input id="peUrlTpl" onchange="saveProviderEdit()" /></div>
          <div class="field" style="max-width:130px;"><label>Zoom (int or auto)</label><input id="peZoom" onchange="saveProviderEdit()" /></div>
          <div class="field" style="max-width:130px;"><label>Rate Limit (RPS)</label><input id="peRps" type="number" step="0.5" onchange="saveProviderEdit()" /></div>
        </div>
        <div class="row">
          <div class="field"><label>Subdomains (comma, e.g. 0,1,2,3)</label><input id="peSubdomains" onchange="saveProviderEdit()" /></div>
          <div class="field"><label>API Key (optional)</label><input id="peApiKey" onchange="saveProviderEdit()" /></div>
        </div>
      </div>
    </div>
  </section>

  <!-- TAB 3: OUTPUT, METADATA & WORKERS -->
  <section id="tab-output" class="panel">
    <div class="grid-2">
      <div class="card">
        <h2>Storage, Previews &amp; Review Hub Integration</h2>
        <div class="row"><label class="check-row"><input id="outKeepRaw" type="checkbox" onchange="syncOutput()" /> Keep raw STAC band cutouts on disk (uncheck to delete raw rasters after verified export)</label></div>
        <div class="row"><label class="check-row"><input id="outKeepCache" type="checkbox" onchange="syncOutput()" /> Keep XYZ tile cache across runs</label></div>
        <div class="row"><label class="check-row"><input id="outPreviews" type="checkbox" onchange="syncOutput()" /> Generate RGB, False-Color (NIR-R-G) &amp; Mask Overlay PNG previews</label></div>
        <div class="row"><label class="check-row"><input id="outReviewWs" type="checkbox" onchange="syncOutput()" /> Automatically build <code>review_workspace/</code> ready for Review Hub &amp; QGIS annotation</label></div>
        <div class="row">
          <div class="field"><label>Preview Size (px)</label><input id="outPrevSize" type="number" min="128" max="1024" onchange="syncOutput()" /></div>
          <div class="field"><label>GeoTIFF Compression</label>
            <select id="outComp" onchange="syncOutput()">
              <option value="DEFLATE">DEFLATE</option>
              <option value="LZW">LZW</option>
              <option value="ZSTD">ZSTD</option>
              <option value="NONE">NONE</option>
            </select>
          </div>
        </div>
        <div class="field">
          <label>Saved Metadata Columns (blank = save all inventory + acquisition metadata)</label>
          <input id="outMetaCols" placeholder="e.g. processo, uf, area_ha, centroid_lon, centroid_lat" onchange="syncOutput()" />
        </div>
      </div>

      <div class="card">
        <h2>Concurrency, Ordering &amp; Resilience</h2>
        <div class="row">
          <div class="field"><label>Concurrent Image Workers</label><input id="execWorkers" type="number" min="1" max="32" onchange="syncExec()" /></div>
          <div class="field"><label>Concurrent Tiles / XYZ AOI</label><input id="execTileWorkers" type="number" min="1" max="16" onchange="syncExec()" /></div>
        </div>
        <div class="row">
          <div class="field"><label>Max HTTP Retries</label><input id="execRetries" type="number" min="1" max="10" onchange="syncExec()" /></div>
          <div class="field"><label>Retry Wait (seconds)</label><input id="execRetryWait" type="number" min="0" onchange="syncExec()" /></div>
          <div class="field"><label>Order</label>
            <select id="execOrder" onchange="syncExec()">
              <option value="manifest">Manifest Order</option>
              <option value="by_sensor">Group by Provider/Sensor</option>
              <option value="by_split">Group by Split</option>
            </select>
          </div>
        </div>
        <label class="check-row"><input id="execResume" type="checkbox" onchange="syncExec()" /> Resume interrupted runs cleanly (skip already completed GeoTIFFs)</label>
      </div>
    </div>
  </section>

  <!-- TAB 4: LIVE DOWNLOAD & LOGS -->
  <section id="tab-progress" class="panel">
    <div class="card">
      <h2>
        <span>Execution Control &amp; Live Download Progress</span>
        <div class="header-actions">
          <input id="explicitRunId" placeholder="Optional run_id (for resume)" style="width:190px;" />
          <button class="primary" onclick="runPlan()">Dry-Run Plan</button>
          <button class="warn" onclick="startRun(true)">Start Pilot</button>
          <button class="success" onclick="startRun(false)">Start Full</button>
          <button class="danger" onclick="cancelRun()">Cancel</button>
        </div>
      </h2>
      <div class="progress-bar"><div class="progress-fill" id="liveProgFill"></div></div>
      <div class="kpi-grid">
        <div class="kpi"><div class="label">Status</div><div class="val" id="liveStatus">IDLE</div></div>
        <div class="kpi"><div class="label">Completed</div><div class="val" id="liveDone">0 / 0</div></div>
        <div class="kpi"><div class="label">Succeeded</div><div class="val" id="liveOk" style="color:var(--ok);">0</div></div>
        <div class="kpi"><div class="label">Rejected / Failed</div><div class="val" id="liveFail" style="color:var(--warn);">0 / 0</div></div>
        <div class="kpi"><div class="label">Active Workers</div><div class="val" id="liveWorkers">0</div></div>
        <div class="kpi"><div class="label">Speed / ETA</div><div class="val" id="liveSpeed">—</div></div>
        <div class="kpi"><div class="label">Output MB</div><div class="val" id="liveMb">0</div></div>
      </div>
      <div id="providerBars"></div>
    </div>

    <div class="card" id="planSummaryCard" style="display:none;">
      <h2>Dry-Run Acquisition Plan</h2>
      <div id="planSummaryBody"></div>
    </div>

    <div class="card">
      <h2>Live Audit Logs</h2>
      <div class="log-box" id="liveLogs">No acquisition started yet.</div>
    </div>
  </section>

  <!-- TAB 5: PREVIEWS, REPORTS & REVIEW -->
  <section id="tab-reports" class="panel">
    <div class="card">
      <h2>
        <span>Run Report, Statistics &amp; Review Hub Hand-off</span>
        <div class="header-actions">
          <input id="reportRunDir" placeholder="Run directory path" style="width:320px;" />
          <button class="primary sm" onclick="loadRunReport()">Load Report</button>
        </div>
      </h2>
      <div id="reviewHandoffBox" style="display:none; padding:10px; border-radius:8px; background:var(--ok-bg); color:var(--ok-ink); margin-bottom:12px;"></div>
      <div id="reportDownloads" class="chip-group" style="margin-bottom:12px;"></div>
      <div id="reportTables" class="muted">Run an acquisition or load an existing run directory to view full statistics and band reports.</div>
    </div>

    <div class="card">
      <h2>
        <span>Acquired Image Previews</span>
        <select id="previewModeSel" onchange="renderGallery()" style="width:200px;">
          <option value="rgb_preview">Natural RGB</option>
          <option value="nir_rg_preview">False Color (NIR-R-G)</option>
          <option value="overlay_preview">NoData / Validity Overlay</option>
        </select>
      </h2>
      <div class="gallery" id="previewGallery"><span class="muted">Previews will appear here once images are acquired.</span></div>
    </div>
  </section>
</main>

<!-- FILE BROWSER MODAL -->
<div id="browserModal" class="modal-backdrop">
  <div class="modal">
    <div class="modal-head"><strong>Browse Inventory / Config Files</strong><button class="sm" onclick="closeModal('browserModal')">Close</button></div>
    <div class="modal-body">
      <div class="row">
        <input id="browserDirInput" style="flex:1;" />
        <button class="sm" onclick="loadBrowserDir(document.getElementById('browserDirInput').value)">Go</button>
        <button class="sm" onclick="if(BROWSER_PARENT) loadBrowserDir(BROWSER_PARENT)">Up</button>
      </div>
      <div id="browserList"></div>
    </div>
  </div>
</div>

<!-- CONFIG LOAD/SAVE MODAL -->
<div id="configModal" class="modal-backdrop">
  <div class="modal">
    <div class="modal-head"><strong id="configModalTitle">YAML Config</strong><button class="sm" onclick="closeModal('configModal')">Close</button></div>
    <div class="modal-body">
      <div class="field" style="margin-bottom:12px;"><label>YAML Path</label><input id="configPathInput" /></div>
      <div class="row">
        <button class="primary" onclick="executeConfigModal()">Confirm</button>
        <button onclick="closeModal('configModal')">Cancel</button>
      </div>
    </div>
  </div>
</div>

<div id="toast"></div>

<script>
let PRESETS = null;
let CONFIG = null;
let ACTIVE_PROV_IDX = null;
let POLL_TIMER = null;
let BROWSER_PARENT = null;
let CONFIG_MODE = 'save';
let LAST_REPORT = null;

function toast(msg, isErr = false) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.style.borderColor = isErr ? 'var(--danger)' : 'var(--accent)';
  el.style.display = 'block';
  clearTimeout(window._t);
  window._t = setTimeout(() => { el.style.display = 'none'; }, 4200);
}
function toggleTheme() {
  const h = document.documentElement;
  h.setAttribute('data-theme', h.getAttribute('data-theme') === 'dark' ? 'light' : 'dark');
}
function switchTab(name) {
  document.querySelectorAll('.tab').forEach(b => b.classList.toggle('active', b.dataset.tab === name));
  document.querySelectorAll('.panel').forEach(p => p.classList.toggle('active', p.id === 'tab-' + name));
}
const API_BASE = window.location.pathname.startsWith('/modules/acquisition') ? '/modules/acquisition' : '';
const IS_EMBED = new URLSearchParams(window.location.search).get('embed') === '1';

function closeModal(id) { document.getElementById(id).classList.remove('open'); }
async function apiGet(url) {
  const r = await fetch(API_BASE + url);
  const d = await r.json();
  if (!r.ok || d.ok === false) throw new Error(d.error || ('HTTP ' + r.status));
  return d;
}
async function apiPost(url, body) {
  const r = await fetch(API_BASE + url, { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(body) });
  const d = await r.json();
  if (!r.ok || d.ok === false) throw new Error(d.error || ('HTTP ' + r.status));
  return d;
}

function applyAcquisitionGroup(group) {
  const tabBar = document.querySelector('.tabs');
  if (group === 'downloads') {
    if (tabBar) tabBar.style.display = 'none';
    switchTab('progress');
  } else if (group === 'previews') {
    if (tabBar) tabBar.style.display = 'none';
    switchTab('reports');
  } else {
    if (tabBar) tabBar.style.display = 'flex';
    document.querySelectorAll('.tab').forEach(b => {
      const t = b.dataset.tab;
      b.style.display = (t === 'progress' || t === 'reports') ? 'none' : '';
    });
    const cur = document.querySelector('.panel.active');
    if (!cur || cur.id === 'tab-progress' || cur.id === 'tab-reports') {
      switchTab('inventory');
    }
  }
}

function setupEmbedMode() {
  if (!IS_EMBED) return;
  const hdr = document.querySelector('header');
  if (hdr) hdr.style.display = 'none';
  const tabBar = document.querySelector('.tabs');
  if (tabBar && !document.getElementById('embedAcqActions')) {
    const box = document.createElement('div');
    box.id = 'embedAcqActions';
    box.style.cssText = 'margin-left:auto; display:flex; gap:6px; align-items:center; padding-bottom:6px;';
    box.innerHTML = `
      <button class="sm" onclick="openConfigModal('load')">Load YAML</button>
      <button class="sm" onclick="openConfigModal('save')">Save YAML</button>
      <button class="sm primary" onclick="runPlan()">Dry-Run</button>
      <button class="sm warn" onclick="startRun(true)">Run Pilot</button>
      <button class="sm success" onclick="startRun(false)">Run Full</button>
    `;
    tabBar.appendChild(box);
  }
  const initialGroup = new URLSearchParams(window.location.search).get('group') || 'main';
  applyAcquisitionGroup(initialGroup);
  window.addEventListener('message', ev => {
    const msg = ev.data || {};
    if (msg.type === 'geotools:theme' && msg.theme) {
      document.documentElement.setAttribute('data-theme', msg.theme);
    } else if (msg.type === 'geotools:acquisitionGroup' && msg.group) {
      applyAcquisitionGroup(msg.group);
    } else if (msg.type === 'geotools:projectName' && msg.name && CONFIG) {
      CONFIG.acquisition.name = msg.name;
      const el = document.getElementById('acqName');
      if (el) el.value = msg.name;
    } else if (msg.type === 'geotools:setInventoryManifest' && msg.path && CONFIG) {
      CONFIG.inventory.manifest_path = msg.path;
      const el = document.getElementById('invPath');
      if (el) el.value = msg.path;
      inspectInventory();
    }
  });
}

async function init() {
  setupEmbedMode();
  try {
    PRESETS = await apiGet('/api/presets');
    CONFIG = PRESETS.initial_config;
    document.getElementById('peDtype').innerHTML = PRESETS.dtypes.map(v => `<option value="${v}">${v}</option>`).join('');
    document.getElementById('peNorm').innerHTML = PRESETS.normalizations.map(v => `<option value="${v}">${v}</option>`).join('');
    document.getElementById('peResamp').innerHTML = PRESETS.resamplings.map(v => `<option value="${v}">${v}</option>`).join('');
    renderPresetChips();
    renderAll();
  } catch (err) {
    toast('Init failed: ' + err.message, true);
  }
}

function renderPresetChips() {
  const stac = PRESETS.presets.filter(p => p.protocol === 'stac');
  const xyz = PRESETS.presets.filter(p => p.protocol === 'xyz');
  document.getElementById('stacPresetChips').innerHTML = stac.map(p =>
    `<div class="chip" onclick="addPresetProvider('${p.preset_id}')" title="${escapeHtml(p.description)}">+ ${escapeHtml(p.display_name)}</div>`
  ).join('');
  document.getElementById('xyzPresetChips').innerHTML = xyz.map(p =>
    `<div class="chip" onclick="addPresetProvider('${p.preset_id}')" title="${escapeHtml(p.description)}">+ ${escapeHtml(p.display_name)}</div>`
  ).join('');
}

function renderAll() {
  document.getElementById('acqName').value = CONFIG.acquisition.name || '';
  document.getElementById('acqOutDir').value = CONFIG.acquisition.output_dir || '';
  document.getElementById('acqCacheDir').value = CONFIG.acquisition.tile_cache_dir || '';
  document.getElementById('invPath').value = CONFIG.inventory.manifest_path || '';
  document.getElementById('fltSplits').value = (CONFIG.inventory.splits_filter || []).join(', ');
  document.getElementById('fltClasses').value = (CONFIG.inventory.classes_filter || []).join(', ');
  document.getElementById('invCrs').value = CONFIG.inventory.target_crs || '';
  document.getElementById('respectManifestSensor').checked = !!CONFIG.inventory.respect_manifest_sensor;

  document.getElementById('pilotEnabled').checked = !!CONFIG.pilot.enabled;
  document.getElementById('pilotMaxAois').value = CONFIG.pilot.max_aois;
  document.getElementById('pilotSeed').value = CONFIG.pilot.seed;
  document.getElementById('pilotStratify').value = (CONFIG.pilot.stratify_by || []).join(', ');
  document.getElementById('pilotPreferPaired').checked = !!CONFIG.pilot.prefer_paired;

  document.getElementById('outKeepRaw').checked = !!CONFIG.output.keep_raw;
  document.getElementById('outKeepCache').checked = !!CONFIG.output.keep_tile_cache;
  document.getElementById('outPreviews').checked = !!CONFIG.output.generate_previews;
  document.getElementById('outReviewWs').checked = !!CONFIG.output.build_review_workspace;
  document.getElementById('outPrevSize').value = CONFIG.output.preview_size_px;
  document.getElementById('outComp').value = CONFIG.output.compression || 'DEFLATE';
  document.getElementById('outMetaCols').value = (CONFIG.output.save_metadata_columns || []).join(', ');

  document.getElementById('execWorkers').value = CONFIG.execution.workers;
  document.getElementById('execTileWorkers').value = CONFIG.execution.tile_workers;
  document.getElementById('execRetries').value = CONFIG.execution.max_retries;
  document.getElementById('execRetryWait').value = CONFIG.execution.retry_wait_s;
  document.getElementById('execOrder').value = CONFIG.execution.order || 'manifest';
  document.getElementById('execResume').checked = !!CONFIG.execution.resume;

  renderProvidersTable();
}

function syncBasic() {
  CONFIG.acquisition.name = document.getElementById('acqName').value.trim() || 'unified_acquisition';
  CONFIG.acquisition.output_dir = document.getElementById('acqOutDir').value.trim() || 'acquisition_runs';
  CONFIG.acquisition.tile_cache_dir = document.getElementById('acqCacheDir').value.trim() || 'tile_cache';
}
function syncInventory() {
  CONFIG.inventory.manifest_path = document.getElementById('invPath').value.trim() || null;
  CONFIG.inventory.splits_filter = document.getElementById('fltSplits').value.split(',').map(s=>s.trim()).filter(Boolean);
  CONFIG.inventory.classes_filter = document.getElementById('fltClasses').value.split(',').map(s=>s.trim()).filter(Boolean);
  CONFIG.inventory.target_crs = document.getElementById('invCrs').value.trim() || null;
  CONFIG.inventory.respect_manifest_sensor = document.getElementById('respectManifestSensor').checked;
}
function syncPilot() {
  CONFIG.pilot.enabled = document.getElementById('pilotEnabled').checked;
  CONFIG.pilot.max_aois = parseInt(document.getElementById('pilotMaxAois').value || '20', 10);
  CONFIG.pilot.seed = parseInt(document.getElementById('pilotSeed').value || '42', 10);
  CONFIG.pilot.stratify_by = document.getElementById('pilotStratify').value.split(',').map(s=>s.trim()).filter(Boolean);
  CONFIG.pilot.prefer_paired = document.getElementById('pilotPreferPaired').checked;
}
function syncOutput() {
  CONFIG.output.keep_raw = document.getElementById('outKeepRaw').checked;
  CONFIG.output.keep_tile_cache = document.getElementById('outKeepCache').checked;
  CONFIG.output.generate_previews = document.getElementById('outPreviews').checked;
  CONFIG.output.build_review_workspace = document.getElementById('outReviewWs').checked;
  CONFIG.output.preview_size_px = parseInt(document.getElementById('outPrevSize').value || '384', 10);
  CONFIG.output.compression = document.getElementById('outComp').value;
  const cols = document.getElementById('outMetaCols').value.split(',').map(s=>s.trim()).filter(Boolean);
  CONFIG.output.save_metadata_columns = cols.length ? cols : null;
}
function syncExec() {
  CONFIG.execution.workers = parseInt(document.getElementById('execWorkers').value || '4', 10);
  CONFIG.execution.tile_workers = parseInt(document.getElementById('execTileWorkers').value || '4', 10);
  CONFIG.execution.max_retries = parseInt(document.getElementById('execRetries').value || '3', 10);
  CONFIG.execution.retry_wait_s = parseFloat(document.getElementById('execRetryWait').value || '15');
  CONFIG.execution.order = document.getElementById('execOrder').value;
  CONFIG.execution.resume = document.getElementById('execResume').checked;
}

async function inspectInventory() {
  syncInventory();
  if (!CONFIG.inventory.manifest_path) return toast('Enter or browse an inventory manifest first.', true);
  try {
    const res = await apiPost('/api/inspect-inventory', { path: CONFIG.inventory.manifest_path });
    const inv = res.inventory;
    document.getElementById('invSummaryBox').innerHTML = `
      <span class="badge ok">${escapeHtml(inv.format)}</span>
      <strong>${escapeHtml(inv.name)}</strong> | CRS: <code>${escapeHtml(inv.crs)}</code> |
      Rows: <strong>${inv.row_count}</strong> | Unique AOIs: <strong>${inv.unique_aois}</strong><br/>
      Splits: <code>${escapeHtml(JSON.stringify(inv.splits))}</code> |
      Classes: <code>${escapeHtml(JSON.stringify(inv.classes))}</code> |
      Sensors: <code>${escapeHtml(JSON.stringify(inv.sensors))}</code>
    `;
    toast('Inventory inspected successfully.');
  } catch (err) { toast('Inspect failed: ' + err.message, true); }
}

/* ---------- PROVIDERS ---------- */
function addPresetProvider(presetId) {
  const preset = PRESETS.presets.find(p => p.preset_id === presetId);
  if (!preset) return;
  let name = preset.preset_id;
  let k = 2;
  while (CONFIG.providers.some(p => p.name === name)) { name = preset.preset_id + '_' + (k++); }
  CONFIG.providers.push({
    name,
    protocol: preset.protocol,
    preset_id: preset.preset_id,
    sensor_id: preset.sensor_id,
    display_name: preset.display_name,
    enabled: true,
    resolution_mode: 'meters',
    gsd_m: preset.default_gsd_m,
    width_px: 512,
    height_px: 512,
    resampling: preset.protocol === 'xyz' ? 'bilinear' : 'cubic',
    bands: [...preset.default_bands],
    band_assets: { ...preset.available_bands },
    output_dtype: preset.default_dtype,
    normalization: preset.default_normalization,
    scale: preset.default_scale,
    offset: preset.default_offset,
    expected_dn_max: preset.expected_dn_max,
    pansharpen: !!preset.default_pansharpen,
    pan_asset_key: preset.pan_asset_key,
    scl_asset_key: preset.scl_asset_key,
    stac_url: preset.stac_url,
    collection: preset.collection,
    cog_mirror_base_url: preset.cog_mirror_base_url,
    start_date: '2023-07-01',
    end_date: '2023-10-01',
    max_cloud_cover_pct: 20.0,
    screen_previews: true,
    enable_substitution: true,
    max_nodata_fraction: 0.01,
    idw_fill_enabled: true,
    idw_max_distance_m: 10.0,
    xyz_provider: preset.xyz_provider,
    xyz_style: preset.xyz_style,
    url_template: preset.url_template,
    subdomains: [...preset.subdomains],
    zoom: preset.default_zoom,
    api_key: null,
    requests_per_second: preset.default_rps,
  });
  renderProvidersTable();
  editProvider(CONFIG.providers.length - 1);
}

function addCustomProvider(protocol) {
  const name = 'custom_' + protocol + '_' + (CONFIG.providers.length + 1);
  CONFIG.providers.push({
    name, protocol, preset_id: null, sensor_id: name, display_name: name, enabled: true,
    resolution_mode: 'meters', gsd_m: protocol === 'stac' ? 10.0 : 1.0, width_px: 512, height_px: 512,
    resampling: protocol === 'xyz' ? 'bilinear' : 'cubic',
    bands: protocol === 'stac' ? ['R','G','B','NIR'] : ['R','G','B'],
    band_assets: protocol === 'stac' ? {R:'red',G:'green',B:'blue',NIR:'nir'} : {},
    output_dtype: protocol === 'stac' ? 'float32' : 'uint8',
    normalization: 'auto', scale: null, offset: null, expected_dn_max: null,
    pansharpen: false, pan_asset_key: null, scl_asset_key: null,
    stac_url: protocol === 'stac' ? 'https://earth-search.aws.element84.com/v1' : null,
    collection: protocol === 'stac' ? 'sentinel-2-c1-l2a' : null,
    cog_mirror_base_url: null, start_date: '2023-07-01', end_date: '2023-10-01',
    max_cloud_cover_pct: 20.0, screen_previews: true, enable_substitution: true,
    max_nodata_fraction: 0.01, idw_fill_enabled: true, idw_max_distance_m: 10.0,
    xyz_provider: protocol === 'xyz' ? 'custom' : null, xyz_style: 'custom',
    url_template: protocol === 'xyz' ? 'https://tile.openstreetmap.org/{z}/{x}/{y}.png' : null,
    subdomains: [], zoom: 'auto', api_key: null, requests_per_second: 4.0,
  });
  renderProvidersTable();
  editProvider(CONFIG.providers.length - 1);
}

function renderProvidersTable() {
  const body = document.getElementById('providersTableBody');
  if (!CONFIG.providers.length) {
    body.innerHTML = '<tr><td colspan="8" class="muted">No providers configured. Click a preset chip above to add one.</td></tr>';
    return;
  }
  body.innerHTML = CONFIG.providers.map((p, i) => {
    const resTxt = p.resolution_mode === 'pixels' ? `${p.width_px}x${p.height_px} px` : `${p.gsd_m} m/px`;
    const infoTxt = p.protocol === 'stac' ? (p.bands || []).join(',') : ('zoom=' + p.zoom);
    return `<tr>
      <td><input type="checkbox" ${p.enabled?'checked':''} onchange="CONFIG.providers[${i}].enabled=this.checked" /></td>
      <td><strong>${escapeHtml(p.name)}</strong></td>
      <td><span class="badge">${escapeHtml(p.protocol.toUpperCase())}</span></td>
      <td><code>${escapeHtml(p.sensor_id)}</code></td>
      <td>${escapeHtml(resTxt)}</td>
      <td class="muted">${escapeHtml(infoTxt)}</td>
      <td>${escapeHtml(p.output_dtype)}</td>
      <td style="white-space:nowrap;">
        <button class="sm primary" onclick="editProvider(${i})">Configure</button>
        <button class="sm danger" onclick="removeProvider(${i})">Remove</button>
      </td>
    </tr>`;
  }).join('');
}

function removeProvider(idx) {
  CONFIG.providers.splice(idx, 1);
  if (ACTIVE_PROV_IDX === idx) {
    ACTIVE_PROV_IDX = null;
    document.getElementById('providerEditorCard').style.display = 'none';
  }
  renderProvidersTable();
}

function editProvider(idx) {
  ACTIVE_PROV_IDX = idx;
  const p = CONFIG.providers[idx];
  document.getElementById('providerEditorCard').style.display = 'block';
  document.getElementById('providerEditorTitle').textContent = 'Configure Provider — ' + p.name;
  document.getElementById('providerEditorProto').textContent = p.protocol.toUpperCase();
  document.getElementById('peName').value = p.name;
  document.getElementById('peSensorId').value = p.sensor_id;
  document.getElementById('peResMode').value = p.resolution_mode;
  document.getElementById('peGsd').value = p.gsd_m;
  document.getElementById('peWidth').value = p.width_px;
  document.getElementById('peHeight').value = p.height_px;
  document.getElementById('peDtype').value = p.output_dtype;
  document.getElementById('peNorm').value = p.normalization;
  document.getElementById('peResamp').value = p.resampling;
  document.getElementById('peMaxNodata').value = p.max_nodata_fraction;

  document.getElementById('peStacSection').style.display = p.protocol === 'stac' ? 'block' : 'none';
  document.getElementById('peXyzSection').style.display = p.protocol === 'xyz' ? 'block' : 'none';

  document.getElementById('peStacUrl').value = p.stac_url || '';
  document.getElementById('peCollection').value = p.collection || '';
  document.getElementById('peCogMirror').value = p.cog_mirror_base_url || '';
  document.getElementById('peStartDate').value = p.start_date || '';
  document.getElementById('peEndDate').value = p.end_date || '';
  document.getElementById('peMaxCloud').value = p.max_cloud_cover_pct ?? '';
  document.getElementById('peBands').value = (p.bands || []).join(', ');
  document.getElementById('peBandAssets').value = JSON.stringify(p.band_assets || {});
  document.getElementById('pePansharpen').checked = !!p.pansharpen;
  document.getElementById('pePanKey').value = p.pan_asset_key || '';
  document.getElementById('peIdw').checked = !!p.idw_fill_enabled;
  document.getElementById('peIdwDist').value = p.idw_max_distance_m;
  document.getElementById('peScreen').checked = !!p.screen_previews;

  document.getElementById('peUrlTpl').value = p.url_template || '';
  document.getElementById('peZoom').value = String(p.zoom ?? 'auto');
  document.getElementById('peRps').value = p.requests_per_second;
  document.getElementById('peSubdomains').value = (p.subdomains || []).join(', ');
  document.getElementById('peApiKey').value = p.api_key || '';
  toggleResModeUI();
}

function toggleResModeUI() {
  const isPx = document.getElementById('peResMode').value === 'pixels';
  document.getElementById('peGsdWrap').style.display = isPx ? 'none' : 'flex';
  document.getElementById('peWidthWrap').style.display = isPx ? 'flex' : 'none';
  document.getElementById('peHeightWrap').style.display = isPx ? 'flex' : 'none';
}

function saveProviderEdit() {
  if (ACTIVE_PROV_IDX === null) return;
  const p = CONFIG.providers[ACTIVE_PROV_IDX];
  p.name = document.getElementById('peName').value.trim() || p.name;
  p.sensor_id = document.getElementById('peSensorId').value.trim().toLowerCase() || p.name;
  p.resolution_mode = document.getElementById('peResMode').value;
  p.gsd_m = parseFloat(document.getElementById('peGsd').value || '10');
  p.width_px = parseInt(document.getElementById('peWidth').value || '512', 10);
  p.height_px = parseInt(document.getElementById('peHeight').value || '512', 10);
  p.output_dtype = document.getElementById('peDtype').value;
  p.normalization = document.getElementById('peNorm').value;
  p.resampling = document.getElementById('peResamp').value;
  p.max_nodata_fraction = parseFloat(document.getElementById('peMaxNodata').value || '0.01');

  if (p.protocol === 'stac') {
    p.stac_url = document.getElementById('peStacUrl').value.trim() || null;
    p.collection = document.getElementById('peCollection').value.trim() || null;
    p.cog_mirror_base_url = document.getElementById('peCogMirror').value.trim() || null;
    p.start_date = document.getElementById('peStartDate').value.trim();
    p.end_date = document.getElementById('peEndDate').value.trim();
    const mc = document.getElementById('peMaxCloud').value.trim();
    p.max_cloud_cover_pct = mc === '' ? null : parseFloat(mc);
    p.bands = document.getElementById('peBands').value.split(',').map(s=>s.trim()).filter(Boolean);
    try { p.band_assets = JSON.parse(document.getElementById('peBandAssets').value || '{}'); } catch {}
    p.pansharpen = document.getElementById('pePansharpen').checked;
    p.pan_asset_key = document.getElementById('pePanKey').value.trim() || null;
    p.idw_fill_enabled = document.getElementById('peIdw').checked;
    p.idw_max_distance_m = parseFloat(document.getElementById('peIdwDist').value || '10');
    p.screen_previews = document.getElementById('peScreen').checked;
  } else {
    p.url_template = document.getElementById('peUrlTpl').value.trim() || null;
    const zRaw = document.getElementById('peZoom').value.trim();
    p.zoom = zRaw.toLowerCase() === 'auto' ? 'auto' : parseInt(zRaw || '17', 10);
    p.requests_per_second = parseFloat(document.getElementById('peRps').value || '6');
    p.subdomains = document.getElementById('peSubdomains').value.split(',').map(s=>s.trim()).filter(Boolean);
    p.api_key = document.getElementById('peApiKey').value.trim() || null;
  }
  renderProvidersTable();
}

/* ---------- PLAN, LIVE RUN & REPORTS ---------- */
function syncAll() { syncBasic(); syncInventory(); syncPilot(); syncOutput(); syncExec(); }

async function runPlan() {
  syncAll();
  try {
    const res = await apiPost('/api/plan', { config: CONFIG });
    switchTab('progress');
    document.getElementById('planSummaryCard').style.display = 'block';
    document.getElementById('planSummaryBody').innerHTML = `
      <p><strong>${res.total_images} images</strong> planned across <strong>${res.unique_aois} unique AOIs</strong> (CRS: <code>${escapeHtml(res.crs)}</code>).</p>
      <p>By Provider: <code>${escapeHtml(JSON.stringify(res.by_provider))}</code> |
         By Split: <code>${escapeHtml(JSON.stringify(res.by_split))}</code> |
         By Class: <code>${escapeHtml(JSON.stringify(res.by_class))}</code></p>
    `;
    toast(`Plan ready: ${res.total_images} images across ${res.unique_aois} AOIs.`);
  } catch (err) { toast('Plan error: ' + err.message, true); }
}

async function startRun(isPilot) {
  syncAll();
  const runId = document.getElementById('explicitRunId').value.trim() || null;
  try {
    await apiPost('/api/run/start', { config: CONFIG, pilot: isPilot, run_id: runId });
    if (IS_EMBED) {
      window.parent.postMessage({ type: 'geotools:acquisitionGroupSync', group: 'downloads' }, '*');
      applyAcquisitionGroup('downloads');
    } else {
      switchTab('progress');
    }
    toast(isPilot ? 'Pilot acquisition started!' : 'Full acquisition started!');
    startPolling();
  } catch (err) { toast('Start failed: ' + err.message, true); }
}

async function cancelRun() {
  try { await apiPost('/api/run/cancel', {}); toast('Cancellation requested.'); }
  catch (err) { toast(err.message, true); }
}

function startPolling() {
  clearInterval(POLL_TIMER);
  pollStatus();
  POLL_TIMER = setInterval(pollStatus, 1000);
}

async function pollStatus() {
  try {
    const s = await apiGet('/api/run/status');
    if (s.status === 'idle') return;
    document.getElementById('liveStatus').textContent = String(s.status).toUpperCase();
    document.getElementById('liveDone').textContent = `${s.completed} / ${s.total} (${s.percent}%)`;
    document.getElementById('liveOk').textContent = s.succeeded;
    document.getElementById('liveFail').textContent = `${s.rejected} / ${s.failed}`;
    document.getElementById('liveWorkers').textContent = s.active_workers;
    document.getElementById('liveSpeed').textContent = `${s.items_per_min}/m | ETA ${s.eta_s}s`;
    document.getElementById('liveMb').textContent = s.downloaded_mb;
    document.getElementById('liveProgFill').style.width = `${Math.min(100, s.percent)}%`;

    const bars = Object.entries(s.per_provider || {}).map(([pname, b]) => {
      const pct = b.total > 0 ? Math.round((b.done / b.total) * 100) : 0;
      return `<div class="row" style="margin-bottom:6px;">
        <span style="width:160px;"><strong>${escapeHtml(pname)}</strong></span>
        <div class="progress-bar" style="flex:1; margin:0; height:12px;"><div class="progress-fill" style="width:${pct}%;"></div></div>
        <span style="width:200px; text-align:right;" class="muted">${b.done}/${b.total} (ok:${b.ok}, rej:${b.rejected}, fail:${b.failed})</span>
      </div>`;
    }).join('');
    document.getElementById('providerBars').innerHTML = bars;

    const logLines = (s.logs || []).map(l => `[${l.timestamp_utc}] [${l.level}] ${l.provider || l.stage} ${l.sample_id}: ${l.message}`).join('\\n');
    const logEl = document.getElementById('liveLogs');
    logEl.textContent = logLines || 'Waiting for logs...';
    logEl.scrollTop = logEl.scrollHeight;

    if (s.status !== 'running') {
      clearInterval(POLL_TIMER);
      document.getElementById('reportRunDir').value = s.run_dir;
      await loadRunReport(s.run_dir);
      toast(`Run ${s.status}: ${s.succeeded} succeeded, ${s.rejected} rejected, ${s.failed} failed.`);
    }
  } catch (err) {
    clearInterval(POLL_TIMER);
  }
}

async function loadRunReport(explicitDir = null) {
  const rd = explicitDir || document.getElementById('reportRunDir').value.trim();
  if (!rd) return;
  try {
    const data = await apiGet('/api/run/report?run_dir=' + encodeURIComponent(rd));
    LAST_REPORT = data;
    const rep = data.report;

    const handoff = document.getElementById('reviewHandoffBox');
    if (data.review_workspace_dir) {
      handoff.style.display = 'block';
      const openBtn = IS_EMBED
        ? `<button class="sm primary" style="margin-top:6px;" onclick="window.parent.postMessage({type:'geotools:openReview', workspace:'${escapeAttr(data.review_workspace_dir)}'}, '*')">Open in Review Panel</button>`
        : '';
      handoff.innerHTML = `<strong>Ready for Visual Review &amp; QGIS Annotation!</strong><br/>
        Launch Review Hub: <code>python3 review_dataset.py serve --workspace "${escapeHtml(data.review_workspace_dir)}"</code><br/>${openBtn}`;
    } else {
      handoff.style.display = 'none';
    }

    const mkUrl = rel => `${API_BASE}/files?run_dir=${encodeURIComponent(data.run_dir)}&rel=${encodeURIComponent(rel)}`;
    document.getElementById('reportDownloads').innerHTML = [
      ['Report Markdown', 'report/acquisition_report.md'],
      ['Report JSON', 'report/acquisition_report.json'],
      ['Samples CSV', 'metadata/samples.csv'],
      ['Bands Stats CSV', 'metadata/bands.csv'],
      ['Audit Log CSV', 'metadata/audit_log.csv'],
      ['Run Log', 'logs/acquisition.log'],
    ].map(([lbl, rel]) => `<a class="chip" style="text-decoration:none; color:var(--ink);" href="${mkUrl(rel)}" target="_blank">${lbl}</a>`).join('');

    const provRows = (rep.providers || []).map(p =>
      `<tr><td><strong>${escapeHtml(p.provider)}</strong></td><td>${escapeHtml(p.protocol)}</td><td>${p.total}</td><td>${p.review_pending}</td><td>${p.rejected}</td><td>${p.failed}</td><td>${p.mean_nodata ?? '—'}</td><td>${p.mean_elapsed_s ?? '—'}s</td><td>${p.disk_mb} MB</td></tr>`
    ).join('');
    const bandRows = (rep.band_summary || []).map(b =>
      `<tr><td>${escapeHtml(b.provider)}</td><td><code>${escapeHtml(b.band)}</code></td><td>${b.count}</td><td>${b.mean ?? '—'}</td><td>${b.std ?? '—'}</td><td>${b.min ?? '—'}</td><td>${b.max ?? '—'}</td></tr>`
    ).join('');
    document.getElementById('reportTables').innerHTML = `
      <p><strong>Run:</strong> <code>${escapeHtml(rep.run_id)}</code> | Mode: <code>${escapeHtml(rep.mode)}</code> |
         Total: <strong>${rep.counts.total}</strong> | Disk: <strong>${rep.quality.total_disk_mb} MB</strong> |
         Throughput: <strong>${rep.quality.throughput_img_per_min} img/min</strong></p>
      <h3>Providers Breakdown</h3>
      <div class="table-wrap"><table><thead><tr><th>Provider</th><th>Proto</th><th>Total</th><th>OK</th><th>Rej</th><th>Fail</th><th>Mean NoData</th><th>Avg Time</th><th>Disk</th></tr></thead><tbody>${provRows}</tbody></table></div>
      <h3>Radiometric Band Statistics</h3>
      <div class="table-wrap"><table><thead><tr><th>Provider</th><th>Band</th><th>Count</th><th>Mean</th><th>Std</th><th>Min</th><th>Max</th></tr></thead><tbody>${bandRows || '<tr><td colspan="7" class="muted">No band statistics.</td></tr>'}</tbody></table></div>
    `;
    renderGallery();
  } catch (err) { toast('Load report failed: ' + err.message, true); }
}

function renderGallery() {
  const el = document.getElementById('previewGallery');
  if (!LAST_REPORT || !LAST_REPORT.samples.length) {
    el.innerHTML = '<span class="muted">No previews loaded.</span>';
    return;
  }
  const key = document.getElementById('previewModeSel').value;
  const rd = LAST_REPORT.run_dir;
  const cards = LAST_REPORT.samples.filter(s => s[key] || s.rgb_preview).slice(0, 48).map(s => {
    const rel = s[key] || s.rgb_preview;
    const src = `${API_BASE}/files?run_dir=${encodeURIComponent(rd)}&rel=${encodeURIComponent(rel)}`;
    const badgeCls = s.attempt_status === 'REVIEW_PENDING' ? 'ok' : (s.attempt_status === 'REJECTED' ? 'warn' : 'danger');
    return `<div class="thumb-card">
      <img src="${src}" loading="lazy" />
      <div class="cap">
        <strong>${escapeHtml(s.sample_id)}</strong><br/>
        <span class="badge ${badgeCls}">${escapeHtml(s.attempt_status)}</span>
        <span class="muted">${escapeHtml(s.provider_name)} | ${escapeHtml(s.split)}</span>
      </div>
    </div>`;
  }).join('');
  el.innerHTML = cards || '<span class="muted">No preview PNGs generated for this run.</span>';
}

/* ---------- BROWSER & CONFIG MODALS ---------- */
async function openBrowser() {
  document.getElementById('browserModal').classList.add('open');
  await loadBrowserDir(PRESETS.workspace_dir);
}
async function loadBrowserDir(dir) {
  try {
    const d = await apiGet('/api/browse?dir=' + encodeURIComponent(dir));
    BROWSER_PARENT = d.parent;
    document.getElementById('browserDirInput').value = d.directory;
    const html = [
      ...d.directories.map(x => `<div class="file-item" onclick="loadBrowserDir('${escapeAttr(x.path)}')"><span><strong>[DIR]</strong> ${escapeHtml(x.name)}</span><span class="muted">Open</span></div>`),
      ...d.files.map(x => `<div class="file-item" onclick="pickFile('${escapeAttr(x.path)}')"><span>${escapeHtml(x.name)} <span class="badge">${escapeHtml(x.ext)}</span></span><span class="muted">${x.size_kb} KB</span></div>`),
    ].join('');
    document.getElementById('browserList').innerHTML = html || '<div class="muted">No matching files.</div>';
  } catch (err) { toast(err.message, true); }
}
async function pickFile(p) {
  closeModal('browserModal');
  document.getElementById('invPath').value = p;
  syncInventory();
  await inspectInventory();
}
function openConfigModal(mode) {
  CONFIG_MODE = mode;
  document.getElementById('configModalTitle').textContent = mode === 'load' ? 'Load Acquisition YAML' : 'Save Acquisition YAML';
  document.getElementById('configPathInput').value = PRESETS.default_config_path;
  document.getElementById('configModal').classList.add('open');
}
async function executeConfigModal() {
  const path = document.getElementById('configPathInput').value.trim();
  if (!path) return;
  try {
    if (CONFIG_MODE === 'load') {
      const r = await apiPost('/api/config/load', { path });
      CONFIG = r.config;
      renderAll();
      toast('Loaded: ' + r.path);
    } else {
      syncAll();
      const r = await apiPost('/api/config/save', { path, config: CONFIG });
      toast('Saved: ' + r.saved_path);
    }
    closeModal('configModal');
  } catch (err) { toast(err.message, true); }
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
