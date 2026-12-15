"""Unified multi-panel HTML/CSS/JS shell for geo-tools Studio.

Layout:
  - Top bar: geo-tools brand, editable Project Name, workspace badge, Theme, Assistant toggle
  - Left sidebar: Module navigation (Inventory, Acquisition, Review, Consolidation)
  - Center stage:
      * Inventory module with top tool tabs (Builder, MapBiomas Connectors, Statistics & Metadata)
      * Acquisition module with top tool tabs (Setup, Live Downloads, Previews & Reports)
      * Review module (unmodified review_app.html + slim workspace switcher)
      * Consolidation module with top tool tabs (Setup & Packaging, Audit & Verification, ML Export & Reports)
  - Right sidebar: Persistent AI Assistant panel independent of active module/tab
"""

from __future__ import annotations


def render_unified_hub_html() -> str:
  """Returns the self-contained geo-tools Studio shell HTML page."""
  return """<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>geo-tools Studio</title>
<style>
  :root, html[data-theme="dark"] {
    color-scheme: dark;
    --bg: #0b1120;
    --surface: #111a2c;
    --surface-2: #18243a;
    --input-bg: #0d1525;
    --ink: #e2e8f0;
    --muted: #94a3b8;
    --border: #24334b;
    --border-strong: #364b6b;
    --header-bg: #070c17;
    --accent: #3b82f6;
    --accent-soft: rgba(59, 130, 246, 0.16);
    --ok: #22c55e;
    --warn: #f59e0b;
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
    --accent-soft: rgba(37, 99, 235, 0.12);
    --ok: #16a34a;
    --warn: #d97706;
  }
  * { box-sizing: border-box; }
  html, body {
    margin: 0;
    padding: 0;
    height: 100%;
    overflow: hidden;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: var(--bg);
    color: var(--ink);
    font-size: 13px;
  }
  .app-shell {
    display: flex;
    flex-direction: column;
    height: 100vh;
    width: 100vw;
  }
  /* TOP BAR */
  .topbar {
    height: 52px;
    background: var(--header-bg);
    color: #f8fafc;
    border-bottom: 1px solid var(--border);
    padding: 0 16px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 14px;
    flex-shrink: 0;
  }
  .topbar-left {
    display: flex;
    align-items: center;
    gap: 14px;
    min-width: 0;
    flex: 1;
  }
  .brand {
    font-size: 15px;
    font-weight: 800;
    letter-spacing: 0.3px;
    white-space: nowrap;
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .brand-dot {
    width: 9px;
    height: 9px;
    border-radius: 50%;
    background: var(--accent);
    display: inline-block;
  }
  .project-box {
    display: flex;
    align-items: center;
    gap: 8px;
    background: rgba(255, 255, 255, 0.06);
    border: 1px solid #283a56;
    border-radius: 8px;
    padding: 4px 10px;
    max-width: 420px;
    flex: 1;
  }
  .project-box label {
    font-size: 10px;
    text-transform: uppercase;
    letter-spacing: 0.6px;
    color: #94a3b8;
    font-weight: 700;
    white-space: nowrap;
  }
  .project-box input {
    background: transparent;
    border: none;
    color: #f8fafc;
    font-size: 13px;
    font-weight: 600;
    width: 100%;
    outline: none;
  }
  .topbar-right {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-shrink: 0;
  }
  .ws-pill {
    font-size: 11px;
    color: #94a3b8;
    background: #111c30;
    border: 1px solid #26354d;
    border-radius: 6px;
    padding: 4px 8px;
    max-width: 240px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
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
  .topbar button {
    background: #162238;
    color: #e2e8f0;
    border-color: #2f4263;
  }
  .topbar button.active {
    background: var(--accent);
    border-color: var(--accent);
    color: #fff;
  }

  /* MAIN 3-COLUMN WORKSPACE */
  .workspace-body {
    display: flex;
    flex: 1;
    min-height: 0;
    overflow: hidden;
  }

  /* LEFT MODULE SIDEBAR */
  .left-nav {
    width: 210px;
    background: var(--surface);
    border-right: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    padding: 12px 10px;
    gap: 6px;
    flex-shrink: 0;
  }
  .nav-section-title {
    font-size: 10px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.7px;
    color: var(--muted);
    padding: 4px 10px 6px;
  }
  .nav-item {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 10px 12px;
    border-radius: 8px;
    border: 1px solid transparent;
    background: transparent;
    color: var(--ink);
    text-align: left;
    font-size: 13px;
    font-weight: 600;
    width: 100%;
    cursor: pointer;
  }
  .nav-item:hover { background: var(--surface-2); }
  .nav-item.active {
    background: var(--accent-soft);
    border-color: var(--accent);
    color: var(--accent);
  }
  .nav-badge {
    font-size: 10px;
    padding: 1px 6px;
    border-radius: 999px;
    background: var(--surface-2);
    color: var(--muted);
    border: 1px solid var(--border);
  }
  .left-nav-footer {
    margin-top: auto;
    padding: 10px;
    border-top: 1px solid var(--border);
    font-size: 11px;
    color: var(--muted);
  }

  /* CENTER MODULE STAGE */
  .center-stage {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    background: var(--bg);
  }
  .module-panel {
    display: none;
    flex-direction: column;
    flex: 1;
    min-height: 0;
  }
  .module-panel.active { display: flex; }
  .module-topbar {
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    padding: 8px 16px 0;
    display: flex;
    align-items: center;
    gap: 6px;
    flex-shrink: 0;
    min-height: 44px;
  }
  .tool-tab {
    padding: 8px 14px;
    border-radius: 8px 8px 0 0;
    border: 1px solid transparent;
    border-bottom: none;
    background: transparent;
    color: var(--muted);
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
  }
  .tool-tab:hover { color: var(--ink); }
  .tool-tab.active {
    background: var(--bg);
    color: var(--ink);
    border-color: var(--border);
  }
  .module-frame {
    flex: 1;
    width: 100%;
    height: 100%;
    border: none;
    background: var(--bg);
  }
  .review-bar {
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    padding: 8px 14px;
    display: flex;
    align-items: center;
    gap: 8px;
    flex-shrink: 0;
  }
  .review-bar select, .review-bar input {
    background: var(--input-bg);
    color: var(--ink);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 5px 8px;
    font-size: 12px;
  }
  .placeholder-wrap {
    flex: 1;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 32px;
  }
  .placeholder-card {
    max-width: 520px;
    text-align: center;
    background: var(--surface);
    border: 1px dashed var(--border-strong);
    border-radius: 12px;
    padding: 32px 28px;
  }
  .placeholder-card h2 { margin: 0 0 8px; font-size: 16px; }
  .placeholder-card p { margin: 0; color: var(--muted); line-height: 1.55; }

  /* RIGHT PERSISTENT ASSISTANT SIDEBAR */
  .right-assistant {
    width: 340px;
    background: var(--surface);
    border-left: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    flex-shrink: 0;
  }
  .right-assistant.collapsed { display: none; }
  .assistant-head {
    padding: 12px 14px;
    border-bottom: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .assistant-head-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
  }
  .assistant-head strong { font-size: 13px; }
  .assistant-context {
    font-size: 11px;
    color: var(--muted);
    background: var(--input-bg);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 5px 8px;
  }
  .assistant-messages {
    flex: 1;
    overflow-y: auto;
    padding: 12px;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .msg {
    padding: 9px 11px;
    border-radius: 8px;
    font-size: 12px;
    line-height: 1.45;
    white-space: pre-wrap;
    word-break: break-word;
  }
  .msg.assistant {
    background: var(--surface-2);
    border: 1px solid var(--border);
  }
  .msg.error {
    background: rgba(239, 68, 68, 0.12);
    border: 1px solid rgba(239, 68, 68, 0.45);
    color: var(--ink);
  }
  .auth-panel {
    display: none;
    padding: 10px 12px;
    border-bottom: 1px solid var(--border);
    background: var(--bg);
    font-size: 11px;
  }
  .auth-panel.open { display: flex; flex-direction: column; gap: 7px; }
  .auth-panel label { display: block; font-weight: 600; color: var(--muted); margin-bottom: 2px; }
  .auth-panel input, .auth-panel select {
    width: 100%;
    background: var(--input-bg);
    color: var(--ink);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 5px 7px;
    font-size: 11px;
  }
  .auth-row { display: flex; gap: 6px; align-items: center; }
  .auth-status {
    padding: 6px 8px;
    border-radius: 6px;
    font-size: 11px;
    line-height: 1.4;
    border: 1px solid var(--border);
    background: var(--surface);
  }
  .auth-status.ok { border-color: #22c55e; background: rgba(34, 197, 94, 0.12); }
  .auth-status.bad { border-color: #ef4444; background: rgba(239, 68, 68, 0.12); }
  .auth-status.warn { border-color: #f59e0b; background: rgba(245, 158, 11, 0.12); }
  .trace-box {
    margin-top: 8px;
    border-top: 1px solid var(--border);
    padding-top: 6px;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .trace-item {
    font-size: 11px;
    background: var(--input-bg);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 4px 7px;
  }
  .trace-item summary { cursor: pointer; font-weight: 600; }
  .trace-item pre {
    margin: 5px 0 0;
    max-height: 140px;
    overflow: auto;
    font-size: 10px;
    color: var(--muted);
  }
  .mini-btn {
    padding: 3px 7px;
    font-size: 11px;
    border-radius: 6px;
  }
  .msg.user {
    background: var(--accent-soft);
    border: 1px solid var(--accent);
    align-self: flex-end;
  }
  .assistant-input {
    padding: 10px 12px;
    border-top: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .assistant-input textarea {
    width: 100%;
    min-height: 62px;
    max-height: 140px;
    resize: vertical;
    background: var(--input-bg);
    color: var(--ink);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 8px;
    font-family: inherit;
    font-size: 12px;
    outline: none;
  }
  .assistant-input textarea:focus { border-color: var(--accent); }
  .assistant-input-foot {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .assistant-input select {
    background: var(--input-bg);
    color: var(--ink);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 4px 6px;
    font-size: 11px;
    flex: 1;
  }
</style>
</head>
<body>
<div class="app-shell">

  <!-- TOP HEADER WITH PROJECT NAME -->
  <header class="topbar">
    <div class="topbar-left">
      <div class="brand"><span class="brand-dot"></span> geo-tools</div>
      <div class="project-box">
        <label for="projectNameInput">Project</label>
        <input id="projectNameInput" type="text" value="Untitled Project" placeholder="Enter project name..." onchange="saveProjectName()" />
      </div>
    </div>
    <div class="topbar-right">
      <span class="ws-pill" id="workspacePill" title="">Workspace</span>
      <button onclick="toggleTheme()">Theme</button>
      <button id="assistantToggleBtn" class="active" onclick="toggleAssistant()">AI Assistant</button>
    </div>
  </header>

  <div class="workspace-body">
    <!-- LEFT MODULE NAVIGATION -->
    <aside class="left-nav">
      <div class="nav-section-title">Pipeline Modules</div>
      <button class="nav-item active" data-module="inventory" onclick="selectModule('inventory')">
        <span>1. Inventory</span>
        <span class="nav-badge">AOIs</span>
      </button>
      <button class="nav-item" data-module="acquisition" onclick="selectModule('acquisition')">
        <span>2. Acquisition</span>
        <span class="nav-badge">STAC/XYZ</span>
      </button>
      <button class="nav-item" data-module="review" onclick="selectModule('review')">
        <span>3. Review</span>
        <span class="nav-badge">QGIS</span>
      </button>
      <button class="nav-item" data-module="consolidation" onclick="selectModule('consolidation')">
        <span>4. Consolidation</span>
        <span class="nav-badge">ML</span>
      </button>

      <div class="left-nav-footer">
        Unified geo-tools Studio<br/>
        All module state stays active while switching panels.
      </div>
    </aside>

    <!-- CENTER MODULE PANELS -->
    <main class="center-stage">

      <!-- MODULE 1: INVENTORY -->
      <section id="panel-inventory" class="module-panel active">
        <div class="module-topbar">
          <button class="tool-tab active" data-inv-group="builder" onclick="selectInventoryGroup('builder')">Inventory Builder</button>
          <button class="tool-tab" data-inv-group="mapbiomas" onclick="selectInventoryGroup('mapbiomas')">MapBiomas Connectors</button>
          <button class="tool-tab" data-inv-group="stats" onclick="selectInventoryGroup('stats')">Statistics &amp; Metadata</button>
        </div>
        <iframe id="frame-inventory" class="module-frame" src="/modules/inventory/?embed=1&group=builder"></iframe>
      </section>

      <!-- MODULE 2: ACQUISITION -->
      <section id="panel-acquisition" class="module-panel">
        <div class="module-topbar">
          <button class="tool-tab active" data-acq-group="main" onclick="selectAcquisitionGroup('main')">Acquisition Setup</button>
          <button class="tool-tab" data-acq-group="downloads" onclick="selectAcquisitionGroup('downloads')">Live Downloads</button>
          <button class="tool-tab" data-acq-group="previews" onclick="selectAcquisitionGroup('previews')">Previews &amp; Reports</button>
        </div>
        <iframe id="frame-acquisition" class="module-frame" src="/modules/acquisition/?embed=1&group=main"></iframe>
      </section>

      <!-- MODULE 3: REVIEW (UNMODIFIED REVIEW HUB) -->
      <section id="panel-review" class="module-panel">
        <div class="review-bar">
          <strong style="font-size:12px;">Review Workspace:</strong>
          <select id="reviewWsSelect" style="flex:1; max-width:340px;" onchange="applySelectedReviewWs()"></select>
          <input id="reviewWsManual" style="flex:1;" placeholder="Or enter path to review_workspace directory..." />
          <button onclick="applyManualReviewWs()">Load</button>
          <button onclick="reloadReviewFrame()">Reload</button>
        </div>
        <iframe id="frame-review" class="module-frame" src="/modules/review/review_app.html"></iframe>
      </section>

      <!-- MODULE 4: CONSOLIDATION -->
      <section id="panel-consolidation" class="module-panel">
        <div class="module-topbar">
          <button class="tool-tab active" data-cons-group="setup" onclick="selectConsolidationGroup('setup')">Setup &amp; Packaging</button>
          <button class="tool-tab" data-cons-group="audit" onclick="selectConsolidationGroup('audit')">Audit &amp; Verification</button>
          <button class="tool-tab" data-cons-group="export" onclick="selectConsolidationGroup('export')">ML Export &amp; Reports</button>
        </div>
        <iframe id="frame-consolidation" class="module-frame" src="/modules/consolidation/?embed=1&group=setup"></iframe>
      </section>

    </main>

    <!-- RIGHT PERSISTENT AI ASSISTANT SIDEBAR -->
    <aside id="assistantSidebar" class="right-assistant">
      <div class="assistant-head">
        <div class="assistant-head-row">
          <strong>AI Assistant</strong>
          <div style="display:flex; gap:4px; align-items:center;">
            <span class="nav-badge" id="assistantStatusBadge">Checking...</span>
            <button class="mini-btn" onclick="toggleAuthPanel()" title="Configure API Key & Audit Login">⚙ Auth</button>
            <button class="mini-btn" onclick="resetAssistantChat()" title="Clear conversation">Clear</button>
          </div>
        </div>
        <div class="assistant-context" id="assistantContext">
          Context: Untitled Project · Inventory / Builder
        </div>
      </div>

      <div id="assistantAuthPanel" class="auth-panel">
        <div style="display:flex; justify-content:space-between; align-items:center;">
          <strong>External Provider &amp; Login Audit (BYOK)</strong>
          <a id="authDocsLink" href="#" target="_blank" rel="noopener" style="color:var(--accent); display:none;">Get API Key ↗</a>
        </div>
        <div class="muted" id="authProviderNote" style="line-height:1.35;"></div>
        <div>
          <label>Model</label>
          <select id="authModelSelect" onchange="onAuthModelSelect()"></select>
        </div>
        <div>
          <label>Custom Model ID (optional override)</label>
          <input id="authModelCustom" type="text" placeholder="Leave blank to use selected model" />
        </div>
        <div id="authBaseUrlWrap" style="display:none;">
          <label>Base URL (OpenAI-compatible)</label>
          <input id="authBaseUrlInput" type="text" placeholder="https://..." />
        </div>
        <div>
          <label>API Key <span id="authKeyHint" class="muted"></span></label>
          <input id="authApiKeyInput" type="password" placeholder="Paste API key (stored locally with chmod 600)" />
        </div>
        <div class="auth-row">
          <button class="mini-btn primary" onclick="saveProviderAuth()">Save Key</button>
          <button class="mini-btn" onclick="auditProviderAuth()">Audit Login</button>
          <button class="mini-btn" onclick="clearProviderKey()" style="margin-left:auto;">Clear Key</button>
        </div>
        <div id="authAuditResult" class="auth-status">Click "Audit Login" to verify live API authentication.</div>
      </div>

      <div class="assistant-messages" id="assistantMessages">
        <div class="msg assistant">Hello! I have direct tool-calling access to MapBiomas Connectors, Inventory Builder, STAC/XYZ Acquisition, and Review Hub.

Configure your API key under "⚙ Auth" and run "Audit Login", then try prompts like:
• "Procure processos com MEND no MapBiomas e baixe AOIs em 512px"
• "Mostre as estatísticas atuais do meu inventário e progresso de anotação"</div>
      </div>

      <div class="assistant-input">
        <textarea id="assistantPrompt" placeholder="Ask to search MapBiomas, build inventories, download 512px AOIs, check review progress..." onkeydown="if(event.key==='Enter' && !event.shiftKey){event.preventDefault(); sendAssistantMsg();}"></textarea>
        <div class="assistant-input-foot">
          <select id="assistantBackendSelect" title="Select AI provider" onchange="onAssistantProviderChange()">
            <option value="gemini">Google Gemini</option>
            <option value="openai">OpenAI (ChatGPT API)</option>
            <option value="claude">Anthropic Claude</option>
            <option value="deepseek">DeepSeek</option>
            <option value="perplexity">Perplexity (Sonar)</option>
            <option value="openrouter">OpenRouter</option>
            <option value="groq">Groq</option>
            <option value="custom">Custom OpenAI-Compatible</option>
            <option value="ollama" disabled>Local Ollama (RX 7600 — Next)</option>
          </select>
          <button class="primary" id="assistantSendBtn" onclick="sendAssistantMsg()">Send</button>
        </div>
      </div>
    </aside>
  </div>
</div>

<script>
let ACTIVE_MODULE = 'inventory';
let ACTIVE_INV_GROUP = 'builder';
let ACTIVE_ACQ_GROUP = 'main';
let ACTIVE_CONS_GROUP = 'setup';
let STUDIO_STATE = { project_name: 'Untitled Project', workspace_dir: '', review_workspace_dir: '', discovered_review_workspaces: [] };

async function apiGet(url) {
  const r = await fetch(url);
  return await r.json();
}
async function apiPost(url, body) {
  const r = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  return await r.json();
}

function activeSubTab() {
  if (ACTIVE_MODULE === 'inventory') return ACTIVE_INV_GROUP;
  if (ACTIVE_MODULE === 'acquisition') return ACTIVE_ACQ_GROUP;
  if (ACTIVE_MODULE === 'consolidation') return ACTIVE_CONS_GROUP;
  return '';
}

function updateContextBadge() {
  const name = document.getElementById('projectNameInput').value.trim() || 'Untitled Project';
  const sub = activeSubTab();
  document.getElementById('assistantContext').textContent =
    `Context: ${name} · ${ACTIVE_MODULE}${sub ? ' / ' + sub : ''}`;
  document.title = `${name} — geo-tools Studio`;
}

function broadcastToFrames(msg) {
  ['frame-inventory', 'frame-acquisition', 'frame-review', 'frame-consolidation'].forEach(id => {
    const f = document.getElementById(id);
    if (f && f.contentWindow) {
      try { f.contentWindow.postMessage(msg, '*'); } catch {}
    }
  });
}

function selectModule(mod) {
  ACTIVE_MODULE = mod;
  document.querySelectorAll('.nav-item').forEach(b => b.classList.toggle('active', b.dataset.module === mod));
  document.querySelectorAll('.module-panel').forEach(p => p.classList.toggle('active', p.id === 'panel-' + mod));
  updateContextBadge();
}

function selectInventoryGroup(group) {
  ACTIVE_INV_GROUP = group;
  document.querySelectorAll('[data-inv-group]').forEach(b => b.classList.toggle('active', b.dataset.invGroup === group));
  const f = document.getElementById('frame-inventory');
  if (f && f.contentWindow) f.contentWindow.postMessage({ type: 'geotools:inventoryGroup', group }, '*');
  updateContextBadge();
}

function selectAcquisitionGroup(group) {
  ACTIVE_ACQ_GROUP = group;
  document.querySelectorAll('[data-acq-group]').forEach(b => b.classList.toggle('active', b.dataset.acqGroup === group));
  const f = document.getElementById('frame-acquisition');
  if (f && f.contentWindow) f.contentWindow.postMessage({ type: 'geotools:acquisitionGroup', group }, '*');
  updateContextBadge();
}

function selectConsolidationGroup(group) {
  ACTIVE_CONS_GROUP = group;
  document.querySelectorAll('[data-cons-group]').forEach(b => b.classList.toggle('active', b.dataset.consGroup === group));
  const f = document.getElementById('frame-consolidation');
  if (f && f.contentWindow) f.contentWindow.postMessage({ type: 'geotools:consolidationGroup', group }, '*');
  updateContextBadge();
}

function toggleTheme() {
  const html = document.documentElement;
  const next = html.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
  html.setAttribute('data-theme', next);
  broadcastToFrames({ type: 'geotools:theme', theme: next });
}

function toggleAssistant() {
  const el = document.getElementById('assistantSidebar');
  const btn = document.getElementById('assistantToggleBtn');
  const collapsed = el.classList.toggle('collapsed');
  btn.classList.toggle('active', !collapsed);
}

async function saveProjectName() {
  const name = document.getElementById('projectNameInput').value.trim() || 'Untitled Project';
  const res = await apiPost('/api/studio/state', { project_name: name });
  if (res.ok) {
    STUDIO_STATE.project_name = res.project_name;
    broadcastToFrames({ type: 'geotools:projectName', name: res.project_name });
    updateContextBadge();
  }
}

function renderReviewWorkspaceOptions() {
  const sel = document.getElementById('reviewWsSelect');
  const list = STUDIO_STATE.discovered_review_workspaces || [];
  const cur = STUDIO_STATE.review_workspace_dir || '';
  const opts = ['<option value="">-- Select discovered review_workspace --</option>'];
  list.forEach(p => {
    opts.push(`<option value="${escapeHtml(p)}" ${p === cur ? 'selected' : ''}>${escapeHtml(p)}</option>`);
  });
  sel.innerHTML = opts.join('');
  document.getElementById('reviewWsManual').value = cur;
}

async function setReviewWorkspace(path) {
  const res = await apiPost('/api/studio/state', { review_workspace_dir: path });
  if (res.ok) {
    STUDIO_STATE.review_workspace_dir = res.review_workspace_dir;
    STUDIO_STATE.discovered_review_workspaces = res.discovered_review_workspaces || [];
    renderReviewWorkspaceOptions();
    reloadReviewFrame();
    const cf = document.getElementById('frame-consolidation');
    if (cf && cf.contentWindow) {
      cf.contentWindow.postMessage({ type: 'geotools:reviewWorkspace', workspace: res.review_workspace_dir }, '*');
    }
  } else {
    alert(res.error || 'Could not load review workspace.');
  }
}

function applySelectedReviewWs() {
  const val = document.getElementById('reviewWsSelect').value;
  if (val) setReviewWorkspace(val);
}

function applyManualReviewWs() {
  const val = document.getElementById('reviewWsManual').value.trim();
  if (val) setReviewWorkspace(val);
}

function reloadReviewFrame() {
  const f = document.getElementById('frame-review');
  if (f) f.src = '/modules/review/review_app.html?t=' + Date.now();
}

let ASSISTANT_PROVIDERS = {};
let ASSISTANT_RUNTIME = 'local_fallback';

function toggleAuthPanel() {
  document.getElementById('assistantAuthPanel').classList.toggle('open');
}

async function initAssistantProviders() {
  try {
    const res = await apiGet('/api/assistant/providers');
    if (!res.ok) return;
    ASSISTANT_RUNTIME = res.runtime || 'local_fallback';
    updateAssistantRuntimeBadge();
    ASSISTANT_PROVIDERS = {};
    const sel = document.getElementById('assistantBackendSelect');
    const opts = (res.providers || []).map(p => {
      ASSISTANT_PROVIDERS[p.provider_id] = p;
      const mark = p.configured ? ' ✓' : '';
      return `<option value="${escapeHtml(p.provider_id)}">${escapeHtml(p.display_name)}${mark}</option>`;
    });
    opts.push('<option value="ollama" disabled>Local Ollama (RX 7600 — Next)</option>');
    sel.innerHTML = opts.join('');
    if (res.active_provider && ASSISTANT_PROVIDERS[res.active_provider]) {
      sel.value = res.active_provider;
    }
    syncAuthPanelFields();
  } catch (err) {
    document.getElementById('assistantStatusBadge').textContent = 'Offline';
  }
}

function updateAssistantRuntimeBadge() {
  const badge = document.getElementById('assistantStatusBadge');
  const pid = document.getElementById('assistantBackendSelect').value;
  const prov = ASSISTANT_PROVIDERS[pid];
  const rtLabel = ASSISTANT_RUNTIME === 'docker' ? 'Docker' : 'Local';
  const authLabel = prov && prov.configured ? 'Key OK' : 'No Key';
  badge.textContent = `${rtLabel} · ${authLabel}`;
}

function onAssistantProviderChange() {
  syncAuthPanelFields();
  updateAssistantRuntimeBadge();
}

function syncAuthPanelFields() {
  const pid = document.getElementById('assistantBackendSelect').value;
  const p = ASSISTANT_PROVIDERS[pid];
  if (!p) return;
  document.getElementById('authProviderNote').textContent = p.notes || '';
  const docs = document.getElementById('authDocsLink');
  if (p.docs_url) {
    docs.href = p.docs_url;
    docs.style.display = 'inline';
  } else {
    docs.style.display = 'none';
  }
  const mSel = document.getElementById('authModelSelect');
  const models = Array.from(new Set([p.active_model || p.default_model, ...(p.models || [])].filter(Boolean)));
  mSel.innerHTML = models.map(m => `<option value="${escapeHtml(m)}">${escapeHtml(m)}</option>`).join('');
  mSel.value = p.active_model || p.default_model;
  document.getElementById('authModelCustom').value = '';
  document.getElementById('authApiKeyInput').value = '';
  document.getElementById('authKeyHint').textContent = p.configured
    ? `(saved: ${p.api_key_masked} via ${p.key_source})`
    : `(env: ${(p.env_vars || []).join(' / ') || 'none'})`;
  const urlWrap = document.getElementById('authBaseUrlWrap');
  urlWrap.style.display = pid === 'custom' ? 'block' : 'none';
  document.getElementById('authBaseUrlInput').value = p.active_base_url || p.base_url || '';
}

function onAuthModelSelect() {
  document.getElementById('authModelCustom').value = '';
}

async function saveProviderAuth() {
  const pid = document.getElementById('assistantBackendSelect').value;
  const apiKey = document.getElementById('authApiKeyInput').value.trim();
  const model = document.getElementById('authModelCustom').value.trim() || document.getElementById('authModelSelect').value;
  const baseUrl = document.getElementById('authBaseUrlInput').value.trim();
  const body = { provider_id: pid, model, set_active: true };
  if (apiKey) body.api_key = apiKey;
  if (pid === 'custom' && baseUrl) body.base_url = baseUrl;
  const res = await apiPost('/api/assistant/auth/save', body);
  if (res.ok && res.provider) {
    ASSISTANT_PROVIDERS[pid] = res.provider;
    if (res.runtime) ASSISTANT_RUNTIME = res.runtime;
    syncAuthPanelFields();
    updateAssistantRuntimeBadge();
    await initAssistantProviders();
    document.getElementById('assistantBackendSelect').value = pid;
    syncAuthPanelFields();
    await auditProviderAuth();
  } else {
    renderAuthAuditBox({ authenticated: false, status: 'error', message: res.error || 'Save failed.' });
  }
}

async function clearProviderKey() {
  const pid = document.getElementById('assistantBackendSelect').value;
  const res = await apiPost('/api/assistant/auth/save', { provider_id: pid, clear_key: true, set_active: false });
  if (res.ok && res.provider) {
    ASSISTANT_PROVIDERS[pid] = res.provider;
    await initAssistantProviders();
    document.getElementById('assistantBackendSelect').value = pid;
    syncAuthPanelFields();
    renderAuthAuditBox({ authenticated: false, status: 'missing_key', message: 'Stored API key cleared.' });
  }
}

async function auditProviderAuth() {
  const pid = document.getElementById('assistantBackendSelect').value;
  const apiKey = document.getElementById('authApiKeyInput').value.trim();
  const model = document.getElementById('authModelCustom').value.trim() || document.getElementById('authModelSelect').value;
  const baseUrl = pid === 'custom' ? document.getElementById('authBaseUrlInput').value.trim() : '';
  const box = document.getElementById('authAuditResult');
  box.className = 'auth-status';
  box.textContent = `Auditing live login with ${pid}...`;
  const res = await apiPost('/api/assistant/auth/audit', {
    provider_id: pid,
    api_key: apiKey || null,
    model: model || null,
    base_url: baseUrl || null,
  });
  if (res.runtime) {
    ASSISTANT_RUNTIME = res.runtime;
    updateAssistantRuntimeBadge();
  }
  if (Array.isArray(res.available_models) && res.available_models.length) {
    const modelSel = document.getElementById('authModelSelect');
    const existing = new Set(Array.from(modelSel.options).map(o => o.value));
    const filtered = pid === 'gemini'
      ? res.available_models.filter(m => m.startsWith('gemini-') && !m.includes('embedding'))
      : res.available_models;
    filtered.forEach(m => {
      if (!existing.has(m)) {
        const opt = document.createElement('option');
        opt.value = m;
        opt.textContent = m;
        modelSel.appendChild(opt);
      }
    });
  }
  renderAuthAuditBox(res);
}

function renderAuthAuditBox(res) {
  const box = document.getElementById('authAuditResult');
  let cls = 'auth-status ';
  if (res.authenticated) cls += 'ok';
  else if (res.status === 'quota_or_billing' || res.status === 'missing_key') cls += 'warn';
  else cls += 'bad';
  box.className = cls;
  const warns = (res.warnings || []).length ? `\nWarning: ${res.warnings.join(' ')}` : '';
  box.textContent = (res.message || res.error || 'Audit complete.') + warns;
}

async function resetAssistantChat() {
  await apiPost('/api/assistant/reset', { session_id: 'default' });
  document.getElementById('assistantMessages').innerHTML =
    '<div class="msg assistant">Conversation cleared. Ready for your next geo-tools workflow!</div>';
}

async function sendAssistantMsg() {
  const ta = document.getElementById('assistantPrompt');
  const btn = document.getElementById('assistantSendBtn');
  const text = ta.value.trim();
  if (!text || btn.disabled) return;
  ta.value = '';
  appendChat('user', text);

  const pid = document.getElementById('assistantBackendSelect').value;
  const model = document.getElementById('authModelCustom').value.trim() || document.getElementById('authModelSelect').value || null;
  const pendingEl = appendChat('assistant', `Thinking & running tools via ${pid}...`);
  btn.disabled = true;
  try {
    const res = await apiPost('/api/assistant/chat', {
      message: text,
      provider_id: pid,
      model,
      session_id: 'default',
      active_module: ACTIVE_MODULE,
      active_tab: activeSubTab(),
    });
    if (res.runtime) {
      ASSISTANT_RUNTIME = res.runtime;
      updateAssistantRuntimeBadge();
    }
    pendingEl.remove();
    if (!res.ok) {
      appendChat('error', res.error || 'Assistant request failed.', res.tool_trace || []);
      if (res.needs_auth) {
        document.getElementById('assistantAuthPanel').classList.add('open');
      }
      return;
    }
    appendChat('assistant', res.reply || 'Done.', res.tool_trace || []);
    for (const ev of (res.ui_events || [])) {
      if ((ev.type === 'open_review' || ev.type === 'review_workspace_ready') && ev.workspace) {
        await setReviewWorkspace(ev.workspace);
        if (ev.type === 'open_review') selectModule('review');
      } else if (ev.type === 'inventory_built') {
        const invF = document.getElementById('frame-inventory');
        if (invF && invF.contentWindow) invF.contentWindow.postMessage({ type: 'geotools:refreshInventoryStats' }, '*');
      } else if (ev.type === 'consolidation_completed') {
        selectModule('consolidation');
        selectConsolidationGroup('audit');
      }
    }
  } catch (err) {
    pendingEl.remove();
    appendChat('error', 'Connection error: ' + err.message);
  } finally {
    btn.disabled = false;
  }
}

function appendChat(role, text, toolTrace = []) {
  const box = document.getElementById('assistantMessages');
  const div = document.createElement('div');
  div.className = 'msg ' + role;
  const body = document.createElement('div');
  body.textContent = text;
  div.appendChild(body);
  if (Array.isArray(toolTrace) && toolTrace.length) {
    const trace = document.createElement('div');
    trace.className = 'trace-box';
    trace.innerHTML = toolTrace.map(t => `
      <details class="trace-item">
        <summary>${t.ok ? '✓' : '✗'} ${escapeHtml(t.tool)} — <span class="muted">${escapeHtml(t.summary || '')}</span></summary>
        <pre>${escapeHtml(JSON.stringify({ arguments: t.arguments, result: t.result }, null, 2))}</pre>
      </details>
    `).join('');
    div.appendChild(trace);
  }
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
  return div;
}

window.addEventListener('message', async ev => {
  const msg = ev.data || {};
  if (msg.type === 'geotools:openReview' && msg.workspace) {
    await setReviewWorkspace(msg.workspace);
    selectModule('review');
  } else if (msg.type === 'geotools:inventoryBuilt' && msg.report) {
    const manifest = msg.report.manifest_parquet_path || msg.report.manifest_csv_path || msg.report.output_gpkg_path;
    if (manifest) {
      const f = document.getElementById('frame-acquisition');
      if (f && f.contentWindow) f.contentWindow.postMessage({ type: 'geotools:setInventoryManifest', path: manifest }, '*');
    }
  } else if (msg.type === 'geotools:acquisitionGroupSync' && msg.group) {
    ACTIVE_ACQ_GROUP = msg.group;
    document.querySelectorAll('[data-acq-group]').forEach(b => b.classList.toggle('active', b.dataset.acqGroup === msg.group));
    updateContextBadge();
  } else if (msg.type === 'geotools:consolidationGroupSync' && msg.group) {
    ACTIVE_CONS_GROUP = msg.group;
    document.querySelectorAll('[data-cons-group]').forEach(b => b.classList.toggle('active', b.dataset.consGroup === msg.group));
    updateContextBadge();
  } else if (msg.type === 'geotools:reviewUpdated') {
    const invF = document.getElementById('frame-inventory');
    if (invF && invF.contentWindow) invF.contentWindow.postMessage({ type: 'geotools:refreshInventoryStats' }, '*');
  }
});

function escapeHtml(s) {
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}

async function initStudio() {
  const st = await apiGet('/api/studio/state');
  if (st.ok) {
    STUDIO_STATE = st;
    document.getElementById('projectNameInput').value = st.project_name || 'Untitled Project';
    const wsEl = document.getElementById('workspacePill');
    wsEl.textContent = st.workspace_dir || 'Workspace';
    wsEl.title = st.workspace_dir || '';
    renderReviewWorkspaceOptions();
    updateContextBadge();
  }
  await initAssistantProviders();
}

initStudio();
</script>
</body>
</html>
"""
