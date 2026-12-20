/*
 * Desktop bridge for the Assistant-first shell.
 * Native injects window.ODA_CONTEXT / window.ODA_PAYLOAD before page scripts;
 * this file only syncs chrome, theme and wires native actions.
 */
(() => {
  "use strict";

  const $ = (sel) => document.querySelector(sel);

  function isDesktop() {
    return !!(window.qt && window.qt.webChannelTransport);
  }

  function applyTheme(theme) {
    const old = document.getElementById("oda-theme");
    const next = theme === "dark" ? "dark" : "light";
    if (document.documentElement.dataset.theme === next && !!old === (next === "dark")) return;
    if (old) old.remove();
    document.documentElement.dataset.theme = next;
    if (next === "dark") installDarkTheme();
    window.ODAViz?.redrawTheme?.();
  }

  function installDarkTheme() {
    const style = document.createElement("style");
    style.id = "oda-theme";
    style.textContent = `
      :root {
        --surface-base: #1B1A18;
        --surface-raised: #2A2621;
        --surface-paper: #22201D;
        --surface-overlay: #0F0F10;
        --ink: #F4F1EA;
        --text: #D6CFC2;
        --muted: #A8A093;
        --faint: #928A7E;
        --accent: #8B95F0;
        --accent-ink: #A7AEF5;
        --line: rgba(247,245,239,0.14);
        --line-strong: rgba(247,245,239,0.28);
        --terracotta: #D98270;
        --sage: #8FB59A;
        --ochre: #D2A45E;
        --slate: #9AA6B2;
        --plum: #C98FA8;
        --success: #A9D3B2;
        --warning: #E2BC7E;
        --danger: #E8A090;
        --info: #B3BAF7;
        --success-text: #A9D3B2;
        --warning-text: #E2BC7E;
        --danger-text: #E8A090;
        --info-text: #B3BAF7;
        --data-1: #9AA6F2;
        --data-2: #D98270;
        --data-3: #8FB59A;
        --data-4: #D2A45E;
        --data-5: #9AA6B2;
        --data-6: #C98FA8;
      }
      body { background: var(--surface-base); color: var(--text); }
      .rail, .topbar, .statusbar { background: var(--surface-base); }
      .panel, .figure, .metric-strip, .verdict, .kb-detail, .timeline,
      .recommend, .kb-card, .spot-panel, .prescription-wrap { background: var(--surface-paper); }
      .panel-raised, .verdict-side, .kb-card:hover, .nav-item:hover, .chip:hover { background: var(--surface-raised); }
      .chart .data-point { stroke: var(--surface-paper); }
      .lens-svg .lens-body { fill: rgba(247,245,239,.08); }
      .lens-svg .ray { opacity: .62; }
      .wf-gap-box { background: repeating-linear-gradient(135deg, transparent 0 7px, rgba(247,245,239,.05) 7px 8px); }
      .zemax-export img { background: #fff; }
    `;
    document.head.appendChild(style);
  }

  function syncChrome(ctx) {
    if (!ctx) return;
    const ws = ctx.workspace || {};
    const pr = ctx.project || {};
    const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v || ""; };
    set("crumb-workspace", ws.name || "—");
    set("crumb-project", pr.name || "未选择项目");
    set("topbar-project-meta", pr.meta || "");
    set("rail-workspace", ws.name || "—");
    set("rail-version", `v${(ctx.app || {}).version || ""}`);
    if (pr.name) document.title = `${pr.name} — 光眼 · LightEye`;
    if (window.odaDesktop?.studioCall && window.ODAStudio) {
      window.ODAStudio.projects(ctx, id => {
        window.odaPrepareProjectSwitch?.();
        window.odaDesktop.openProject(id);
      }).catch(() => renderRecent(ctx.recent_projects || []));
    } else renderRecent(ctx.recent_projects || []);
  }

  function renderRecent(list) {
    const host = document.getElementById("rail-projects");
    if (!host) return;
    host.innerHTML = "";
    (list || []).slice(0, 5).forEach((p) => {
      const a = document.createElement("a");
      a.className = "nav-item nav-item-project" + (p.id === (window.ODA_CONTEXT?.project || {}).id ? " active" : "");
      a.href = "#";
      a.dataset.projectId = p.id;
      a.innerHTML = `<span class="nav-num">${p.ready ? "●" : "○"}</span>
        <span class="nav-text"><span class="nav-cn"></span><span class="nav-sub"></span></span>`;
      a.querySelector(".nav-cn").textContent = p.name;
      a.querySelector(".nav-sub").textContent = (p.kind || "") + (p.version_label ? " · " + p.version_label : "");
      a.title = p.name + " · " + (p.version_label || p.kind || "");
      a.addEventListener("click", (e) => {
        e.preventDefault();
        if (typeof window.odaPrepareProjectSwitch === "function") {
          try { window.odaPrepareProjectSwitch(); } catch (err) {}
        }
        if (window.odaDesktop) window.odaDesktop.openProject(p.id);
      });
      host.appendChild(a);
    });
    if (!(list || []).length) {
      const empty = document.createElement("div");
      empty.className = "rail-empty";
      empty.textContent = "暂无项目";
      host.appendChild(empty);
    }
  }

  function connect() {
    if (!isDesktop()) return;
    document.documentElement.classList.add("desktop");
    const kbd = document.getElementById("kbd-hint");
    if (kbd) kbd.textContent = "Ctrl K";
    new QWebChannel(window.qt.webChannelTransport, (channel) => {
      const bridge = channel.objects.bridge;
      window.odaDesktop = bridge;
      window.odaDesktopReady = true;
      try { window.dispatchEvent(new Event("oda-desktop-ready")); } catch (e) {}
      if (bridge.contextChanged) bridge.contextChanged.connect((raw) => {
        try { const ctx = JSON.parse(raw); syncChrome(ctx); if (ctx.theme) applyTheme(ctx.theme); } catch (e) {}
      });
      if (bridge.projectPayloadChanged) bridge.projectPayloadChanged.connect((raw) => {
        try {
          const d = JSON.parse(raw || "{}");
          const payload = d.payload || {};
          const ctx = d.context || {};
          window.ODA_PAYLOAD = payload;
          window.ODA_CONTEXT = ctx;
          syncChrome(ctx);
          if (ctx.theme) applyTheme(ctx.theme);
          if (typeof window.odaApplyProject === "function") window.odaApplyProject(payload, ctx);
        } catch (e) {}
      });
      if (bridge.ingestProgress) bridge.ingestProgress.connect((msg) => {
        const el = document.getElementById("status-task");
        if (el) el.textContent = "采集 " + msg;
      });
      try { bridge.getContext((raw) => { try { syncChrome(JSON.parse(raw)); } catch (e) {} }); } catch (e) {}
      // 1.2.0 signals: requirement persistence / AI parse / iteration records
      if (bridge.requirementSaved) bridge.requirementSaved.connect((ok, msg) => {
        const el = document.getElementById("toast");
        if (el && window.odaToast) window.odaToast(msg || (ok ? "需求已保存" : "需求保存失败"));
      });
      if (bridge.iterationSaved) bridge.iterationSaved.connect((ok, msg) => {
        if (window.odaToast) window.odaToast(msg || (ok ? "迭代计划已保存" : "迭代计划保存失败"));
      });
      if (bridge.aiParseFinished) bridge.aiParseFinished.connect((ok, payload) => {
        if (typeof window.__odaAiParseDispatch === "function") window.__odaAiParseDispatch(ok, payload);
      });
      if (bridge.candidateEvaluationFinished) bridge.candidateEvaluationFinished.connect((ok, payload) => {
        if (typeof window.odaCandidateEvalDone === "function") window.odaCandidateEvalDone(ok, payload);
      });
      if (bridge.acquisitionState) bridge.acquisitionState.connect((state, detail) => {
        if (typeof window.odaAcquisitionState === "function") window.odaAcquisitionState(state, detail);
      });
      if (bridge.bundleCreated) bridge.bundleCreated.connect((path) => {
        if (window.odaToast) window.odaToast("Analysis Bundle 已生成");
      });
      if (bridge.harnessChanged) bridge.harnessChanged.connect((tid) => {
        if (typeof window.odaHarnessChanged === "function") window.odaHarnessChanged(tid);
      });
      if (bridge.harnessLog) bridge.harnessLog.connect((tid, line) => {
        if (typeof window.odaChatHarnessLog === "function") window.odaChatHarnessLog(tid, line);
      });
      if (bridge.analysisBackfill) bridge.analysisBackfill.connect((vid, ok, msg) => {
        if (typeof window.odaAnalysisBackfillDone === "function") window.odaAnalysisBackfillDone(vid, ok, msg);
      });
      if (bridge.providerTestFinished) bridge.providerTestFinished.connect((ok, payload) => {
        if (typeof window.odaProviderTestDone === "function") window.odaProviderTestDone(ok, payload);
      });
    });
  }

  window.odaNavigate = (page) => {
    const p = String(page || "").replace(/^#?\/*/, "");
    location.hash = "#/" + p;
  };
  window.odaSetTheme = applyTheme;
  // Safe toast export (app.js owns #toast styling)
  window.odaToast = (msg) => {
    const el = document.getElementById("toast");
    if (!el) return;
    el.textContent = String(msg || "");
    el.classList.add("show");
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.remove("show"), 2600);
  };
  window.odaDesktopReady = isDesktop();

  // The host injects its theme at DocumentCreation, before the first chart.
  applyTheme(window.ODA_CONTEXT?.theme);
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => syncChrome(window.ODA_CONTEXT));
  } else {
    syncChrome(window.ODA_CONTEXT);
  }
  connect();
})();
