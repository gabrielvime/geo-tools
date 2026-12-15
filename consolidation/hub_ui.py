"""Dark/light English HTML/CSS/JS UI for the geo-tools Dataset Consolidation Hub."""

from __future__ import annotations


def render_consolidation_hub_html() -> str:
  """Returns the self-contained single-page Consolidation Hub application."""
  return """<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>geo-tools Dataset Consolidation Hub</title>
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
    padding: 10px 18px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    border-bottom: 1px solid var(--border);
  }
  .brand { display: flex; align-items: center; gap: 10px; }
  .brand h1 { margin: 0; font-size: 15px; font-weight: 700; }
  .pill {
    font-size: 11px;
    padding: 2px 8px;
    border-radius: 999px;
    background: var(--badge-bg);
    color: #7dd3fc;
    border: 1px solid var(--border);
  }
  .toolbar {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
    padding: 8px 18px;
    background: var(--surface);
    border-bottom: 1px solid var(--border);
  }
  .toolbar-spacer { flex: 1; }
  button {
    font-family: inherit;
    font-size: 12px;
    font-weight: 600;
    padding: 6px 11px;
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
  button:disabled { opacity: 0.5; cursor: not-allowed; }
  input, select, textarea {
    font-family: inherit;
    font-size: 12px;
    background: var(--input-bg);
    color: var(--ink);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 6px 8px;
    width: 100%;
  }
  input[type="checkbox"] { width: auto; }
  label { display: block; font-size: 11px; color: var(--muted); margin-bottom: 3px; font-weight: 600; }
  .container { max-width: 1320px; margin: 0 auto; padding: 14px 18px 36px; }
  .group-section { display: none; }
  .group-section.active { display: block; }
  .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(360px, 1fr)); gap: 14px; }
  .grid-3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 10px; }
  .card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 14px;
    margin-bottom: 14px;
  }
  .card h2 { margin: 0 0 10px; font-size: 14px; display: flex; justify-content: space-between; align-items: center; }
  .form-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 10px; margin-bottom: 10px; }
  .check-row { display: flex; flex-wrap: wrap; gap: 14px; align-items: center; margin: 8px 0; }
  .check-row label { display: inline-flex; align-items: center; gap: 5px; margin: 0; color: var(--ink); font-weight: 500; cursor: pointer; }
  .kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(145px, 1fr)); gap: 10px; margin-bottom: 14px; }
  .kpi {
    background: var(--surface-2);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 10px 12px;
  }
  .kpi .k-label { font-size: 11px; color: var(--muted); }
  .kpi .k-val { font-size: 20px; font-weight: 700; margin-top: 2px; }
  .badge {
    display: inline-block;
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 700;
  }
  .badge.ok { background: var(--ok-bg); color: var(--ok-ink); border: 1px solid var(--ok); }
  .badge.warn { background: var(--warn-bg); color: var(--warn-ink); border: 1px solid var(--warn); }
  .badge.bad { background: var(--danger-bg); color: var(--danger-ink); border: 1px solid var(--danger); }
  table { width: 100%; border-collapse: collapse; font-size: 12px; }
  th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid var(--border); }
  th { color: var(--muted); font-weight: 600; background: var(--surface-2); }
  .progress-bar { height: 10px; border-radius: 999px; background: var(--input-bg); border: 1px solid var(--border); overflow: hidden; }
  .progress-fill { height: 100%; background: var(--accent); transition: width 0.2s; }
  .log-box {
    background: var(--input-bg);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 8px 10px;
    max-height: 220px;
    overflow-y: auto;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 11px;
  }
  .log-line { margin-bottom: 2px; }
  .log-line.error { color: var(--danger-ink); }
  .issue-list { margin: 0; padding-left: 18px; max-height: 220px; overflow-y: auto; }
  .issue-list li { margin-bottom: 4px; }
  .muted { color: var(--muted); font-size: 11px; }
  .toast {
    position: fixed;
    right: 16px;
    bottom: 16px;
    background: var(--surface-2);
    border: 1px solid var(--accent);
    color: var(--ink);
    padding: 8px 14px;
    border-radius: 8px;
    font-size: 12px;
    display: none;
    z-index: 99;
  }
</style>
</head>
<body>
<header id="standaloneHeader">
  <div class="brand">
    <h1>geo-tools Dataset Consolidation Hub</h1>
    <span class="pill">Packaging · Mask Audit · Split Audit · ML Export</span>
  </div>
  <div>
    <button onclick="switchGroup('setup')">Setup &amp; Packaging</button>
    <button onclick="switchGroup('audit')">Audit &amp; Verification</button>
    <button onclick="switchGroup('export')">ML Export &amp; Reports</button>
  </div>
</header>

<div class="toolbar">
  <button onclick="checkReadiness()">Check Readiness</button>
  <button class="warn" onclick="startConsolidation(true)">Dry-Run Audit</button>
  <button class="success" id="runFullBtn" onclick="startConsolidation(false)">Consolidate Dataset</button>
  <button class="danger" id="cancelBtn" onclick="cancelConsolidation()" style="display:none;">Cancel</button>
  <div class="toolbar-spacer"></div>
  <button onclick="loadConfigYaml()">Load YAML</button>
  <button onclick="saveConfigYaml()">Save YAML</button>
</div>

<div class="container">
  <!-- TAB 1: SETUP & PACKAGING -->
  <section id="group-setup" class="group-section active">
    <div class="grid-2">
      <div class="card">
        <h2>Dataset &amp; Sources</h2>
        <div class="form-row">
          <div><label>Dataset Name</label><input id="dsName" /></div>
          <div><label>Version</label><input id="dsVersion" placeholder="1.0.0" /></div>
        </div>
        <div class="form-row">
          <div><label>Review Workspace Directory</label><input id="reviewWs" /></div>
          <div><label>Output Consolidated Directory</label><input id="outputDir" /></div>
        </div>
        <div style="margin-bottom:10px;">
          <label>Acquisition Run Directories (one path per line)</label>
          <textarea id="runsList" rows="3" placeholder="/path/to/runs/full_sentinel_2025"></textarea>
          <div class="muted" id="discoveredRunsHint"></div>
        </div>
        <div class="form-row">
          <div><label>License (optional)</label><input id="dsLicense" placeholder="CC-BY-4.0" /></div>
          <div><label>Workers</label><input id="workersCount" type="number" min="1" max="32" value="4" /></div>
        </div>
        <div><label>Description</label><input id="dsDesc" placeholder="Short dataset card description..." /></div>
      </div>

      <div class="card">
        <h2>Packaging Layout &amp; File Mode</h2>
        <div class="form-row">
          <div>
            <label>Directory Layout Preset</label>
            <select id="pkgLayout">
              <option value="dualstem">Dual-Stem Canonical (processed/ + annotations/)</option>
              <option value="by_split">By Split ({split}/{sensor}/images,masks)</option>
              <option value="flat">Flat (images/ + masks/ + validity/)</option>
              <option value="custom">Custom</option>
            </select>
          </div>
          <div>
            <label>File Placement Mode</label>
            <select id="pkgLinkMode">
              <option value="hardlink">Hardlink (fast, zero extra disk)</option>
              <option value="copy">Copy (self-contained)</option>
              <option value="symlink">Symlink (relative)</option>
            </select>
          </div>
        </div>
        <div class="form-row">
          <div><label>Sample ID Template</label><input id="pkgIdTemplate" value="{aoi_id}_{sensor_alias}" /></div>
          <div>
            <label>Archive Package</label>
            <select id="pkgArchive">
              <option value="none">None (directory only)</option>
              <option value="zip">ZIP Archive (.zip)</option>
              <option value="tar.gz">Tar Gzip (.tar.gz)</option>
            </select>
          </div>
        </div>
        <div class="check-row">
          <label><input type="checkbox" id="pkgStac" checked /> Include STAC JSONs</label>
          <label><input type="checkbox" id="pkgPreviews" /> Generate RGB Previews</label>
          <label><input type="checkbox" id="pkgChecksums" checked /> Write SHA-256 Checksums</label>
          <label><input type="checkbox" id="pkgOverwrite" /> Overwrite Existing Output</label>
        </div>
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <h2>Inclusion &amp; Mask Verification Rules</h2>
        <div class="form-row">
          <div>
            <label>Empty Positive Mask Policy</label>
            <select id="incEmptyPos">
              <option value="warn">Warn only (keep as positive)</option>
              <option value="exclude">Exclude sample</option>
              <option value="relabel_negative">Relabel to negative</option>
            </select>
          </div>
          <div>
            <label>Minimum Confidence</label>
            <select id="incMinConf">
              <option value="">Any confidence</option>
              <option value="low">Low+</option>
              <option value="medium">Medium+</option>
              <option value="high">High only</option>
            </select>
          </div>
        </div>
        <div class="form-row">
          <div><label>Min Valid Fraction (0–1)</label><input id="incMinValid" type="number" step="0.05" min="0" max="1" value="0" /></div>
          <div><label>Min Polygon Area (px)</label><input id="maskMinPx" type="number" step="1" min="0" value="4" /></div>
          <div><label>Ignore Index (blank = none)</label><input id="maskIgnoreIdx" placeholder="e.g. 255" /></div>
        </div>
        <div class="check-row">
          <label><input type="checkbox" id="maskApplyClouds" checked /> Apply manual QGIS cloud masks</label>
          <label><input type="checkbox" id="maskClearClouds" checked /> Clear auto clouds when confirmed clear</label>
          <label><input type="checkbox" id="maskWriteVec" checked /> Export cleaned vector GPKGs</label>
        </div>
      </div>

      <div class="card">
        <h2>Split Resolution &amp; ML Manifest Export</h2>
        <div class="form-row">
          <div>
            <label>Split Strategy</label>
            <select id="splitStrategy">
              <option value="auto">Auto (Dual-Stem when paired, else keep)</option>
              <option value="dualstem">Dual-Stem (train/val/test_exclusive/test_paired)</option>
              <option value="keep">Keep existing splits</option>
              <option value="grouped_random">Grouped Random (by group_id)</option>
              <option value="single">Single pool (all)</option>
            </select>
          </div>
          <div><label>Spatial Leakage Threshold (m)</label><input id="splitSpatialM" type="number" min="0" step="100" value="1000" /></div>
          <div>
            <label>Manifest Path Style</label>
            <select id="mlPathStyle">
              <option value="relative">Relative to dataset root</option>
              <option value="absolute">Absolute paths</option>
            </select>
          </div>
        </div>
        <div class="check-row">
          <label><input type="checkbox" id="fmtDualstem" checked /> Dual-Stem manifest.csv</label>
          <label><input type="checkbox" id="fmtCsv" checked /> Rich CSV</label>
          <label><input type="checkbox" id="fmtParquet" checked /> Parquet</label>
          <label><input type="checkbox" id="fmtJsonl" checked /> JSONL</label>
        </div>
        <div class="check-row">
          <label><input type="checkbox" id="mlPerSplit" checked /> Per-split manifests</label>
          <label><input type="checkbox" id="mlBandStats" checked /> Compute band normalization stats</label>
          <label><input type="checkbox" id="mlClassWeights" checked /> Compute pixel class weights</label>
        </div>
      </div>
    </div>

    <div class="card" id="readinessCard" style="display:none;">
      <h2>Pre-Flight Readiness Check <span id="readinessBadge" class="badge ok">READY</span></h2>
      <div class="kpi-grid" id="readinessKpis"></div>
      <div id="readinessGoals"></div>
    </div>
  </section>

  <!-- TAB 2: AUDIT & VERIFICATION -->
  <section id="group-audit" class="group-section">
    <div class="card">
      <h2>Consolidation Progress <span id="jobStatusBadge" class="badge">IDLE</span></h2>
      <div class="progress-bar"><div id="jobProgressBar" class="progress-fill" style="width:0%;"></div></div>
      <div class="muted" id="jobProgressText" style="margin:6px 0 8px;">Run "Dry-Run Audit" or "Consolidate Dataset" to verify masks and splits.</div>
      <div class="log-box" id="jobLogs"></div>
    </div>

    <div class="kpi-grid" id="auditKpis"></div>

    <div class="grid-2">
      <div class="card">
        <h2>Split × Sensor × Class Matrix</h2>
        <div id="splitMatrixWrap" class="muted">No audit run yet.</div>
      </div>
      <div class="card">
        <h2>Leakage &amp; Mask Hygiene</h2>
        <div id="leakageHygieneWrap" class="muted">No audit run yet.</div>
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <h2>Verification Errors</h2>
        <ul id="errorsList" class="issue-list"><li class="muted">None.</li></ul>
      </div>
      <div class="card">
        <h2>Warnings &amp; Pair Demotions</h2>
        <ul id="warningsList" class="issue-list"><li class="muted">None.</li></ul>
      </div>
    </div>
  </section>

  <!-- TAB 3: ML EXPORT & REPORTS -->
  <section id="group-export" class="group-section">
    <div class="card">
      <h2>Load Existing Consolidated Audit</h2>
      <div style="display:flex; gap:8px;">
        <input id="reportDirInput" placeholder="Path to consolidated output directory..." />
        <button onclick="loadExistingReport()">Load Audit</button>
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <h2>Exported ML Manifests &amp; Artifacts</h2>
        <div id="exportedFilesWrap" class="muted">Run full consolidation to generate manifests, checksums, and dataset card.</div>
      </div>
      <div class="card">
        <h2>Pixel Class Distribution &amp; Weights</h2>
        <div id="classWeightsWrap" class="muted">No class weights computed yet.</div>
      </div>
    </div>

    <div class="card">
      <h2>Per-Sensor Band Normalization Statistics (Valid Pixels)</h2>
      <div id="bandStatsWrap" class="muted">No band statistics computed yet.</div>
    </div>
  </section>
</div>

<div class="toast" id="toast"></div>

<script>
const IS_EMBED = new URLSearchParams(window.location.search).get('embed') === '1';
if (IS_EMBED) {
  document.getElementById('standaloneHeader').style.display = 'none';
}

let DEFAULTS = null;
let LOADED_CONFIG = {};
let POLL_TIMER = null;
let LAST_AUDIT = null;

const API_BASE = window.location.pathname.replace(/\/(?:index\.html|consolidation_hub\.html)?$/, '');

function apiUrl(url) {
  return API_BASE + (url.startsWith('/') ? url : '/' + url);
}

function toast(msg, isErr) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.style.borderColor = isErr ? 'var(--danger)' : 'var(--accent)';
  el.style.display = 'block';
  clearTimeout(window._toastTimer);
  window._toastTimer = setTimeout(() => { el.style.display = 'none'; }, 3600);
}

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

async function apiGet(url) {
  const r = await fetch(apiUrl(url));
  return await r.json();
}
async function apiPost(url, body) {
  const r = await fetch(apiUrl(url), {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body),
  });
  return await r.json();
}

function switchGroup(group) {
  document.querySelectorAll('.group-section').forEach(s => s.classList.toggle('active', s.id === 'group-' + group));
}

window.addEventListener('message', ev => {
  const msg = ev.data || {};
  if (msg.type === 'geotools:theme' && msg.theme) {
    document.documentElement.setAttribute('data-theme', msg.theme);
  } else if (msg.type === 'geotools:consolidationGroup' && msg.group) {
    switchGroup(msg.group);
  } else if (msg.type === 'geotools:projectName' && msg.name) {
    document.getElementById('dsName').value = msg.name;
  } else if (msg.type === 'geotools:reviewWorkspace' && msg.workspace) {
    document.getElementById('reviewWs').value = msg.workspace;
  }
});

function populateForm(cfg) {
  LOADED_CONFIG = JSON.parse(JSON.stringify(cfg || {}));
  document.getElementById('dsName').value = cfg.dataset_name || '';
  document.getElementById('dsVersion').value = cfg.dataset_version || '1.0.0';
  document.getElementById('dsDesc').value = cfg.description || '';
  document.getElementById('dsLicense').value = cfg.license || '';
  document.getElementById('reviewWs').value = cfg.review_workspace || '';
  document.getElementById('outputDir').value = cfg.output_dir || '';
  document.getElementById('runsList').value = (cfg.runs || []).join('\\n');
  document.getElementById('workersCount').value = cfg.workers || 4;

  const pkg = cfg.packaging || {};
  document.getElementById('pkgLayout').value = pkg.layout || 'dualstem';
  document.getElementById('pkgLinkMode').value = pkg.link_mode || 'hardlink';
  document.getElementById('pkgIdTemplate').value = pkg.id_template || '{aoi_id}_{sensor_alias}';
  document.getElementById('pkgArchive').value = pkg.archive || 'none';
  document.getElementById('pkgStac').checked = pkg.include_stac !== false;
  document.getElementById('pkgPreviews').checked = !!pkg.include_previews;
  document.getElementById('pkgChecksums').checked = pkg.compute_checksums !== false;
  document.getElementById('pkgOverwrite').checked = !!pkg.overwrite;

  const inc = cfg.inclusion || {};
  document.getElementById('incEmptyPos').value = inc.empty_positive_policy || 'warn';
  document.getElementById('incMinConf').value = inc.min_confidence || '';
  document.getElementById('incMinValid').value = inc.min_valid_fraction ?? 0;

  const masks = cfg.masks || {};
  document.getElementById('maskMinPx').value = masks.min_polygon_area_px ?? 4;
  document.getElementById('maskIgnoreIdx').value = masks.ignore_index ?? '';
  document.getElementById('maskApplyClouds').checked = masks.apply_manual_clouds !== false;
  document.getElementById('maskClearClouds').checked = masks.clear_auto_clouds_when_confirmed !== false;
  document.getElementById('maskWriteVec').checked = masks.write_vectors !== false;

  const sp = cfg.splits || {};
  document.getElementById('splitStrategy').value = sp.strategy || 'auto';
  document.getElementById('splitSpatialM').value = sp.spatial_leakage_m ?? 1000;

  const ml = cfg.ml_export || {};
  const fmts = new Set(ml.formats || ['dualstem', 'csv', 'parquet', 'jsonl']);
  document.getElementById('fmtDualstem').checked = fmts.has('dualstem');
  document.getElementById('fmtCsv').checked = fmts.has('csv');
  document.getElementById('fmtParquet').checked = fmts.has('parquet');
  document.getElementById('fmtJsonl').checked = fmts.has('jsonl');
  document.getElementById('mlPathStyle').value = ml.path_style || 'relative';
  document.getElementById('mlPerSplit').checked = ml.per_split_files !== false;
  document.getElementById('mlBandStats').checked = ml.compute_band_stats !== false;
  document.getElementById('mlClassWeights').checked = ml.compute_class_weights !== false;
}

function readConfigFromForm() {
  const base = JSON.parse(JSON.stringify(LOADED_CONFIG || {}));
  const fmts = [];
  if (document.getElementById('fmtDualstem').checked) fmts.push('dualstem');
  if (document.getElementById('fmtCsv').checked) fmts.push('csv');
  if (document.getElementById('fmtParquet').checked) fmts.push('parquet');
  if (document.getElementById('fmtJsonl').checked) fmts.push('jsonl');
  const rawIgn = document.getElementById('maskIgnoreIdx').value.trim();

  return {
    ...base,
    dataset_name: document.getElementById('dsName').value.trim() || 'geo-tools-dataset',
    dataset_version: document.getElementById('dsVersion').value.trim() || '1.0.0',
    description: document.getElementById('dsDesc').value.trim(),
    license: document.getElementById('dsLicense').value.trim(),
    review_workspace: document.getElementById('reviewWs').value.trim() || null,
    output_dir: document.getElementById('outputDir').value.trim() || 'consolidated',
    runs: document.getElementById('runsList').value.split(/\\r?\\n/).map(s => s.trim()).filter(Boolean),
    workers: Number(document.getElementById('workersCount').value || 4),
    inclusion: {
      decisions: ['accepted'],
      exclude_classes: ['out_of_scope', 'ambiguous'],
      ...(base.inclusion || {}),
      min_valid_fraction: Number(document.getElementById('incMinValid').value || 0),
      empty_positive_policy: document.getElementById('incEmptyPos').value,
      min_confidence: document.getElementById('incMinConf').value,
    },
    masks: {
      ...(base.masks || {}),
      apply_manual_clouds: document.getElementById('maskApplyClouds').checked,
      clear_auto_clouds_when_confirmed: document.getElementById('maskClearClouds').checked,
      ignore_index: rawIgn === '' ? null : Number(rawIgn),
      min_polygon_area_px: Number(document.getElementById('maskMinPx').value || 0),
      write_vectors: document.getElementById('maskWriteVec').checked,
    },
    splits: {
      ...(base.splits || {}),
      strategy: document.getElementById('splitStrategy').value,
      spatial_leakage_m: Number(document.getElementById('splitSpatialM').value || 0),
    },
    packaging: {
      ...(base.packaging || {}),
      layout: document.getElementById('pkgLayout').value,
      link_mode: document.getElementById('pkgLinkMode').value,
      id_template: document.getElementById('pkgIdTemplate').value.trim() || '{aoi_id}_{sensor_alias}',
      archive: document.getElementById('pkgArchive').value,
      include_stac: document.getElementById('pkgStac').checked,
      include_previews: document.getElementById('pkgPreviews').checked,
      compute_checksums: document.getElementById('pkgChecksums').checked,
      overwrite: document.getElementById('pkgOverwrite').checked,
    },
    ml_export: {
      ...(base.ml_export || {}),
      formats: fmts.length ? fmts : ['csv'],
      per_split_files: document.getElementById('mlPerSplit').checked,
      path_style: document.getElementById('mlPathStyle').value,
      compute_band_stats: document.getElementById('mlBandStats').checked,
      compute_class_weights: document.getElementById('mlClassWeights').checked,
    },
  };
}

async function checkReadiness() {
  const res = await apiPost('/api/inspect', { config: readConfigFromForm() });
  if (!res.ok) {
    toast((res.config_errors || [res.error]).join('; '), true);
    return;
  }
  const s = res.summary;
  const card = document.getElementById('readinessCard');
  card.style.display = 'block';
  const pending = (s.decisions && s.decisions.pending) || 0;
  const badge = document.getElementById('readinessBadge');
  badge.className = 'badge ' + (s.included > 0 ? (pending > 0 ? 'warn' : 'ok') : 'bad');
  badge.textContent = pending > 0 ? `${s.included} READY · ${pending} PENDING` : `${s.included} READY`;

  document.getElementById('readinessKpis').innerHTML = [
    ['Total Samples', s.total_samples],
    ['Included (Accepted)', s.included],
    ['Pending Review', pending],
    ['Rejected', (s.decisions && s.decisions.rejected) || 0],
    ['Reclassified', s.reclassified],
    ['With QGIS Folder', s.with_qgis_folder],
  ].map(([k, v]) => `<div class="kpi"><div class="k-label">${k}</div><div class="k-val">${v}</div></div>`).join('');

  if (s.goals && s.goals.length) {
    document.getElementById('readinessGoals').innerHTML =
      '<table><thead><tr><th>Sensor</th><th>Split</th><th>Class</th><th>Done / Goal</th><th>Progress</th></tr></thead><tbody>' +
      s.goals.map(g => `<tr><td>${esc(g.sensor)}</td><td>${esc(g.split)}</td><td>${esc(g.class)}</td><td>${g.done} / ${g.goal}</td><td>${Math.round(g.progress * 100)}%</td></tr>`).join('') +
      '</tbody></table>';
  } else {
    document.getElementById('readinessGoals').innerHTML = '';
  }
  toast(`Readiness check complete: ${s.included} accepted sample(s) ready.`);
}

async function startConsolidation(dryRun) {
  const res = await apiPost('/api/run/start', { config: readConfigFromForm(), dry_run: dryRun });
  if (!res.ok) {
    toast(res.error || 'Failed to start consolidation.', true);
    return;
  }
  switchGroup('audit');
  if (IS_EMBED) window.parent.postMessage({ type: 'geotools:consolidationGroupSync', group: 'audit' }, '*');
  document.getElementById('cancelBtn').style.display = 'inline-block';
  startPolling();
}

async function cancelConsolidation() {
  await apiPost('/api/run/cancel', {});
  toast('Cancellation requested.');
}

function startPolling() {
  clearInterval(POLL_TIMER);
  POLL_TIMER = setInterval(pollStatus, 900);
  pollStatus();
}

async function pollStatus() {
  const st = await apiGet('/api/run/status');
  const badge = document.getElementById('jobStatusBadge');
  badge.textContent = String(st.status || 'idle').toUpperCase();
  badge.className = 'badge ' + (st.status === 'completed' ? 'ok' : (st.status === 'failed' ? 'bad' : 'warn'));
  document.getElementById('jobProgressBar').style.width = `${st.percent || 0}%`;
  document.getElementById('jobProgressText').textContent =
    `Stage: ${st.stage || 'idle'} · ${st.completed || 0}/${st.total || 0} samples · ` +
    `${st.passed || 0} passed · ${st.failed || 0} failed · ${st.warnings_count || 0} warnings · ${st.elapsed_s || 0}s`;
  document.getElementById('jobLogs').innerHTML = (st.logs || []).map(l =>
    `<div class="log-line ${esc(l.level)}">[${esc(l.ts)}] ${esc(l.message)}</div>`
  ).join('');

  if (st.result) renderAudit(st.result);
  if (st.status === 'completed' || st.status === 'failed' || st.status === 'cancelled') {
    clearInterval(POLL_TIMER);
    document.getElementById('cancelBtn').style.display = 'none';
    if (st.error) toast(st.error, true);
  }
}

function renderAudit(audit) {
  LAST_AUDIT = audit;
  const c = audit.counts || {};
  const sa = audit.split_audit || {};
  const hyg = audit.mask_hygiene || {};
  document.getElementById('auditKpis').innerHTML = [
    ['Status', audit.status || 'UNKNOWN'],
    ['Included', c.included || 0],
    ['Excluded', c.excluded || 0],
    ['Positive / Negative', `${c.confirmed_positive || 0} / ${c.confirmed_negative || 0}`],
    ['Complete Pairs', c.complete_pairs || 0],
    ['Errors / Warnings', `${(audit.errors || []).length} / ${(audit.warnings || []).length}`],
  ].map(([k, v]) => `<div class="kpi"><div class="k-label">${k}</div><div class="k-val">${esc(v)}</div></div>`).join('');

  const sensors = sa.sensors || [];
  const mat = sa.matrix || {};
  const rowsHtml = Object.entries(mat).map(([sp, r]) => {
    const sc = sensors.map(s => `<td>${r[s + '_positive'] || 0} / ${r[s + '_negative'] || 0}</td>`).join('');
    return `<tr><td><strong>${esc(sp)}</strong></td>${sc}<td>${r.positive || 0}</td><td>${r.negative || 0}</td><td><strong>${r.total || 0}</strong></td></tr>`;
  }).join('');
  document.getElementById('splitMatrixWrap').innerHTML = rowsHtml
    ? `<table><thead><tr><th>Split</th>${sensors.map(s => `<th>${esc(s)} (+/-)</th>`).join('')}<th>Pos</th><th>Neg</th><th>Total</th></tr></thead><tbody>${rowsHtml}</tbody></table>`
    : '<span class="muted">No included samples.</span>';

  document.getElementById('leakageHygieneWrap').innerHTML = `
    <table>
      <tbody>
        <tr><td>Group Leakage</td><td><span class="badge ${(sa.group_leakage || []).length ? 'bad' : 'ok'}">${(sa.group_leakage || []).length}</span></td></tr>
        <tr><td>AOI Leakage</td><td><span class="badge ${(sa.aoi_leakage || []).length ? 'bad' : 'ok'}">${(sa.aoi_leakage || []).length}</span></td></tr>
        <tr><td>Spatial Proximity Alerts</td><td><span class="badge ${(sa.spatial_leakage_total || 0) ? 'warn' : 'ok'}">${sa.spatial_leakage_total || 0}</span></td></tr>
        <tr><td>Pair Demotions</td><td>${(sa.pair_demotions || []).length}</td></tr>
        <tr><td>Mining Polygons (raw → clean)</td><td>${hyg.mining_raw_polygons || 0} → ${hyg.mining_final_polygons || 0} (${hyg.mining_invalid_repaired || 0} repaired, ${hyg.mining_sliver_removed || 0} slivers)</td></tr>
        <tr><td>Mean Valid Fraction</td><td>${((hyg.mean_valid_fraction || 0) * 100).toFixed(2)}%</td></tr>
      </tbody>
    </table>`;

  const errs = audit.errors || [];
  document.getElementById('errorsList').innerHTML = errs.length
    ? errs.slice(0, 60).map(e => `<li>${esc(e)}</li>`).join('')
    : '<li class="muted">No verification errors.</li>';

  const warns = audit.warnings || [];
  document.getElementById('warningsList').innerHTML = warns.length
    ? warns.slice(0, 60).map(w => `<li>${esc(w)}</li>`).join('')
    : '<li class="muted">No warnings.</li>';

  // ML Export tab.
  const ml = audit.ml_export || {};
  const files = { ...(ml.exported_files || {}), ...(audit.metadata_files || {}), ...(audit.audit_files || {}) };
  if (audit.checksums_file) files.checksums = `${audit.checksums_file} (${audit.checksums_count || 0} files)`;
  if (audit.archive_path) files.archive = audit.archive_path;
  document.getElementById('exportedFilesWrap').innerHTML = Object.keys(files).length
    ? '<table><thead><tr><th>Artifact</th><th>Path</th></tr></thead><tbody>' +
      Object.entries(files).map(([k, v]) => `<tr><td><code>${esc(k)}</code></td><td><code>${esc(v)}</code></td></tr>`).join('') +
      '</tbody></table>'
    : '<span class="muted">Dry-run mode does not write files. Run "Consolidate Dataset" to export.</span>';

  const cw = ml.class_weights || {};
  document.getElementById('classWeightsWrap').innerHTML = Object.keys(cw).length
    ? '<table><thead><tr><th>Class</th><th>ID</th><th>Valid Pixels</th><th>Fraction</th><th>Inv-Freq Weight</th></tr></thead><tbody>' +
      Object.entries(cw).map(([name, info]) =>
        `<tr><td>${esc(name)}</td><td>${info.class_id}</td><td>${Number(info.pixel_count).toLocaleString()}</td><td>${(info.fraction * 100).toFixed(3)}%</td><td>${info.inverse_freq_weight}</td></tr>`
      ).join('') + '</tbody></table>'
    : '<span class="muted">No class weights computed.</span>';

  const bs = ml.band_stats || {};
  document.getElementById('bandStatsWrap').innerHTML = Object.keys(bs).length
    ? Object.entries(bs).map(([sensor, info]) =>
        `<div style="margin-bottom:12px;"><strong>${esc(sensor)}</strong> <span class="muted">(${info.sample_count} scenes, split=${esc(info.stats_split)})</span>` +
        '<table><thead><tr><th>Band</th><th>Mean</th><th>Std</th><th>P02</th><th>P50</th><th>P98</th></tr></thead><tbody>' +
        (info.bands || []).map(b =>
          `<tr><td><code>${esc(b.band)}</code></td><td>${b.mean.toFixed(5)}</td><td>${b.std.toFixed(5)}</td><td>${b.p02.toFixed(5)}</td><td>${b.p50.toFixed(5)}</td><td>${b.p98.toFixed(5)}</td></tr>`
        ).join('') + '</tbody></table></div>'
      ).join('')
    : '<span class="muted">No band statistics computed.</span>';
}

async function loadExistingReport() {
  const dir = document.getElementById('reportDirInput').value.trim() || document.getElementById('outputDir').value.trim();
  const res = await apiGet('/api/report?output_dir=' + encodeURIComponent(dir));
  if (!res.ok) {
    toast(res.error || 'Audit report not found.', true);
    return;
  }
  renderAudit(res.audit);
  toast('Loaded consolidation audit report.');
}

async function loadConfigYaml() {
  const path = prompt('Path to consolidation_config.yaml:', (DEFAULTS && DEFAULTS.default_config_path) || '');
  if (!path) return;
  const res = await apiPost('/api/config/load', { path });
  if (!res.ok) { toast(res.error || 'Failed to load YAML', true); return; }
  populateForm(res.config);
  toast('Loaded config: ' + res.path);
}

async function saveConfigYaml() {
  const path = prompt('Save consolidation_config.yaml to:', (DEFAULTS && DEFAULTS.default_config_path) || '');
  if (!path) return;
  const res = await apiPost('/api/config/save', { path, config: readConfigFromForm() });
  if (!res.ok) { toast(res.error || 'Failed to save YAML', true); return; }
  toast('Saved config: ' + res.path);
}

async function init() {
  const initialGroup = new URLSearchParams(window.location.search).get('group') || 'setup';
  switchGroup(initialGroup);
  DEFAULTS = await apiGet('/api/defaults');
  if (DEFAULTS && DEFAULTS.initial_config) {
    populateForm(DEFAULTS.initial_config);
    document.getElementById('reportDirInput').value = DEFAULTS.initial_config.output_dir || '';
  }
  if (DEFAULTS && DEFAULTS.discovered_runs && DEFAULTS.discovered_runs.length) {
    document.getElementById('discoveredRunsHint').textContent =
      `Discovered ${DEFAULTS.discovered_runs.length} run(s) in workspace.`;
  }
  const st = await apiGet('/api/run/status');
  if (st && st.status && st.status !== 'idle') {
    if (st.status === 'running' || st.status === 'cancelling') {
      document.getElementById('cancelBtn').style.display = 'inline-block';
      startPolling();
    } else {
      pollStatus();
    }
  }
}

init();
</script>
</body>
</html>
"""
