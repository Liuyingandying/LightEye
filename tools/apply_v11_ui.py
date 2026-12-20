#!/usr/bin/env python3
"""One-shot migration: turn the 1.0 web UI into the 1.1 Assistant-first UI.

Idempotent-ish: every patch asserts its anchor; re-running on an already
migrated tree will fail at the first anchor, which is the intended guard.
Run from desktop_app/:  python tools/apply_v11_ui.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "resources" / "ui"


def sub(s: str, old: str, new: str, tag: str, count: int = 1) -> str:
    if old not in s:
        print(f"FAIL {tag}: anchor missing")
        sys.exit(1)
    print(f"ok   {tag}")
    return s.replace(old, new, count)


# --------------------------------------------------------------------------- #
# index.html
# --------------------------------------------------------------------------- #
INDEX = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#ECE9E0">
<title>LightEye · 光学设计助手</title>
<link rel="stylesheet" href="assets/styles.css">
</head>
<body>
<div class="app">
  <aside class="rail" aria-label="工作台导航">
    <a class="brand" href="#/home" aria-label="LightEye 首页">
      <svg class="brand-mark" viewBox="0 0 24 24" aria-hidden="true">
        <circle cx="12" cy="12" r="8.5" fill="none" stroke="currentColor" stroke-width="1.4"/>
        <path d="M12 3.5v17M3.5 12h17" stroke="currentColor" stroke-width="1" opacity=".28"/>
        <path d="M8.2 6.6c3.1 2.2 3.1 8.6 0 10.8M15.8 6.6c-3.1 2.2-3.1 8.6 0 10.8" fill="none" stroke="currentColor" stroke-width="1.4"/>
      </svg>
      <span class="brand-text">
        <span class="brand-name">LightEye</span>
        <span class="brand-cn">光学设计助手</span>
      </span>
    </a>

    <nav class="nav" id="nav" aria-label="工作区导航">
      <div class="rail-label">设计</div>
      <a class="nav-item" href="#/home" data-page="home">
        <span class="nav-num">00</span><span class="nav-text"><span class="nav-cn">新建设计</span><span class="nav-sub">需求助手 · 首页</span></span>
      </a>

      <div class="rail-label mt-16" id="rail-projects-label">项目</div>
      <div class="rail-projects" id="rail-projects" aria-label="最近项目"></div>
      <a class="nav-item nav-item-small" href="#" id="nav-workspace">
        <span class="nav-num">WS</span><span class="nav-text"><span class="nav-cn">工作区</span><span class="nav-sub" id="rail-workspace">—</span></span>
      </a>

      <div class="rail-label mt-16">光学模块</div>
      <a class="nav-item" href="#/assistant" data-page="assistant">
        <span class="nav-num">01</span><span class="nav-text"><span class="nav-cn">需求助手</span><span class="nav-sub">澄清 · 设计契约</span></span>
      </a>
      <a class="nav-item" href="#/review" data-page="review">
        <span class="nav-num">02</span><span class="nav-text"><span class="nav-cn">设计审查</span><span class="nav-sub">一阶关系 · 风险</span></span>
      </a>
      <a class="nav-item" href="#/knowledge" data-page="knowledge">
        <span class="nav-num">03</span><span class="nav-text"><span class="nav-cn">光学知识库</span><span class="nav-sub">案例 · 处方</span></span>
      </a>
      <a class="nav-item" href="#/analysis" data-page="analysis">
        <span class="nav-num">04</span><span class="nav-text"><span class="nav-cn">成像分析</span><span class="nav-sub">MTF · Spot · 3D</span></span>
      </a>
      <a class="nav-item" href="#/iteration" data-page="iteration">
        <span class="nav-num">05</span><span class="nav-text"><span class="nav-cn">设计迭代</span><span class="nav-sub">Pareto · 决策</span></span>
      </a>
    </nav>

    <div class="rail-bottom">
      <div class="rail-actions">
        <button class="chip" id="rail-settings" type="button">设置</button>
        <button class="chip" id="rail-help" type="button">帮助</button>
        <button class="chip" id="rail-about" type="button">关于</button>
      </div>
      <div class="rail-foot">
        <span id="rail-version">v1.1.0</span>
        <span id="rail-build">LightEye</span>
      </div>
    </div>
  </aside>

  <div class="main">
    <header class="topbar">
      <div class="crumbs" id="crumbs">
        <span class="crumb-strong" id="crumb-workspace">—</span>
        <span class="crumb-sep">/</span>
        <span id="crumb-project">未选择项目</span>
        <span class="crumb-sep">/</span>
        <span class="crumb-current" id="crumb-page">首页</span>
      </div>
      <button class="command-trigger" id="command-trigger" type="button" aria-label="打开命令面板">
        <svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="7" cy="7" r="4.2" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M10.2 10.2 14 14" stroke="currentColor" stroke-width="1.4"/></svg>
        <span>搜索项目、页面或命令</span>
        <kbd id="kbd-hint">⌘K</kbd>
      </button>
      <div class="topbar-right">
        <span class="topbar-meta" id="topbar-project-meta"></span>
        <button class="icon-btn" id="top-help" type="button" aria-label="帮助">?</button>
      </div>
    </header>

    <main id="view" tabindex="-1"></main>

    <footer class="statusbar" id="statusbar">
      <div class="statusbar-left">
        <span id="status-workspace">—</span>
        <span class="statusbar-sep">·</span>
        <span id="status-project">未选择项目</span>
      </div>
      <div class="statusbar-right">
        <span id="status-zemax">Zemax —</span>
        <span class="statusbar-sep">·</span>
        <span id="status-ai">AI —</span>
        <span class="statusbar-sep">·</span>
        <span id="status-task">任务 空闲</span>
      </div>
    </footer>
  </div>
</div>

<div id="modal-root"></div>
<div id="toast" class="toast" role="status" aria-live="polite"></div>
<div id="tooltip" class="tooltip" role="tooltip" hidden></div>

<script src="assets/data.js"></script>
<script src="assets/app.js"></script>
<script src="assets/desktop.js"></script>
</body>
</html>
"""

DESKTOP_JS = r'''/*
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
    if (old) old.remove();
    document.documentElement.dataset.theme = theme || "light";
    if (theme !== "dark") return;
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
    if (pr.name) document.title = `${pr.name} — LightEye`;
    renderRecent(ctx.recent_projects || []);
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
      a.innerHTML = `
        <span class="nav-num">${p.ready ? "●" : "○"}</span>
        <span class="nav-text"><span class="nav-cn">${p.name}</span>
        <span class="nav-sub">${p.kind || ""}${p.version_label ? " · " + p.version_label : ""}</span></span>`;
      a.addEventListener("click", (e) => {
        e.preventDefault();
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
      if (bridge.contextChanged) bridge.contextChanged.connect((raw) => {
        try { const ctx = JSON.parse(raw); syncChrome(ctx); if (ctx.theme) applyTheme(ctx.theme); } catch (e) {}
      });
      if (bridge.ingestProgress) bridge.ingestProgress.connect((msg) => {
        const el = document.getElementById("status-task");
        if (el) el.textContent = "采集 " + msg;
      });
      try { bridge.getContext((raw) => { try { syncChrome(JSON.parse(raw)); } catch (e) {} }); } catch (e) {}
    });
  }

  window.odaNavigate = (page) => {
    const p = String(page || "").replace(/^#?\/*/, "");
    location.hash = "#/" + p;
  };
  window.odaSetTheme = applyTheme;
  window.odaDesktopReady = isDesktop();

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => { applyTheme(window.ODA_CONTEXT?.theme); syncChrome(window.ODA_CONTEXT); });
  } else {
    applyTheme(window.ODA_CONTEXT?.theme);
    syncChrome(window.ODA_CONTEXT);
  }
  connect();
})();
'''

HOME_BLOCK = r'''  /* ------------------------------------------------------------------ */
  /* page 00 — Home / requirement assistant entry                       */
  /* ------------------------------------------------------------------ */

  function emptyState(title, text, actions = "") {
    return `
      <div class="empty-state">
        <div class="empty-state-icon" aria-hidden="true">
          <svg width="28" height="28" viewBox="0 0 28 28"><circle cx="14" cy="14" r="10" fill="none" stroke="currentColor" stroke-width="1.3" stroke-dasharray="3 3"/><path d="M9 18c1.6-6 8.4-6 10 0" fill="none" stroke="currentColor" stroke-width="1.3"/></svg>
        </div>
        <div class="empty-state-title">${title}</div>
        <div class="empty-state-text">${text}</div>
        ${actions ? `<div class="empty-state-actions">${actions}</div>` : ""}
      </div>`;
  }

  function analysisEmpty(reason) {
    const actions = `
      <button class="btn btn-primary" type="button" id="empty-run-ingest">运行 Zemax 采集</button>
      <button class="btn btn-secondary" type="button" id="empty-import-zmx">导入 ZMX 工程</button>
      <button class="btn btn-ghost" type="button" id="empty-open-ws">工作区管理器</button>`;
    return `
      ${pageHead("04", "IMAGING ANALYSIS", "成像质量数据",
        "此页面只显示真实 Zemax 采集结果；没有采集数据时不展示任何替代图形。")}
      ${emptyState("尚未采集分析数据",
        reason || "当前项目还没有 Zemax 采集结果。导入 ZMX 后运行真实采集，MTF / Spot / Wavefront 会出现在这里。",
        actions)}`;
  }

  function iterationEmpty(reason) {
    const actions = `
      <button class="btn btn-secondary" type="button" id="iter-goto-analysis">前往成像分析</button>
      <button class="btn btn-ghost" type="button" id="iter-open-ws">工作区管理器</button>`;
    return `
      ${pageHead("05", "DESIGN ITERATION", "版本与取舍",
        "Pareto 前沿只使用真实 Zemax 版本；没有第二个版本时无法构造前沿。")}
      ${emptyState("还没有可比较的版本",
        reason || "采集第二个 Zemax 版本后，这里会出现真实版本的 Pareto 前沿与推荐。",
        actions)}`;
  }

  function viewHome() {
    const pr = P.project;
    const recentList = CTX.recent_projects || [];
    const examples = [
      "设计一个 100× 干式显微物镜，NA 0.9，工作距离 1 mm，盖玻片 0.17 mm",
      "设计一个 50 mm、F/5、全视场 20° 的可见光成像物镜",
      "做一个 F/2.8、全画幅、总长小于 90 mm 的广角物镜"
    ];
    const hero = `
      <section class="home-hero">
        <div class="home-eyebrow">OPTICAL DESIGN ASSISTANT · 需求助手</div>
        <h1 class="home-title">从一个想法，<br>到一份可执行的光学设计任务。</h1>
        <p class="home-lead">描述你的光学需求。助手会先澄清缺失条件，生成设计契约，再进入审查、分析、采集与迭代。</p>
      </section>`;
    const composer = `
      <section class="panel home-composer">
        <div class="panel-body">
          <label class="sr-only" for="home-requirement">描述光学设计需求</label>
          <textarea id="home-requirement" class="home-input" rows="4"
            placeholder="例如：设计一个 100× 干式显微物镜，NA 0.9，工作距离 1 mm，盖玻片 0.17 mm……"></textarea>
          <div class="home-composer-bar">
            <span class="home-hint">Enter 换行 · 提交后进入需求澄清</span>
            <button class="btn btn-secondary" type="button" id="home-import">导入 ZMX</button>
            <button class="btn btn-secondary" type="button" id="home-new-project">新建空白项目</button>
            <button class="btn btn-primary" type="button" id="home-start">开始需求澄清</button>
          </div>
        </div>
      </section>
      <div class="home-examples">
        ${examples.map((e) => `<button class="chip home-example" type="button" data-example="${esc(e)}">${esc(e)}</button>`).join("")}
      </div>`;
    const projectCard = pr ? `
      <section class="panel home-project">
        <div class="panel-body">
          <div class="row-between">
            <div>
              <div class="panel-kicker">当前项目 / PROJECT</div>
              <div class="panel-title">${esc(pr.name)}</div>
              <div class="home-project-meta">${esc(pr.meta || pr.kind || "")}</div>
            </div>
            <div class="row">
              ${pr.ready ? badge("live", "已采集", false) : badge("neutral", "未采集", false)}
              <button class="btn btn-secondary btn-sm" type="button" id="home-open-analysis">成像分析</button>
            </div>
          </div>
          <div class="home-project-path">${esc(pr.path || "")}</div>
        </div>
      </section>` : "";
    const recent = recentList.length ? `
      <section class="home-recent">
        <div class="row-between mb-16">
          <div class="panel-kicker">最近项目 / RECENT</div>
          <button class="link-btn" type="button" id="home-open-ws">工作区管理器</button>
        </div>
        <div class="home-recent-grid">
          ${recentList.map((p) => `
            <button class="kb-card home-recent-card" type="button" data-project-id="${esc(p.id)}">
              <div class="kb-card-top">
                <div style="min-width:0">
                  <div class="kb-card-name">${esc(p.name)}</div>
                  <div class="kb-card-type">${esc(p.kind || "")}${p.version_label ? " · " + esc(p.version_label) : ""}</div>
                </div>
                <span class="kb-card-badge">${p.ready ? badge("live", "已采集", false) : badge("neutral", "未采集", false)}</span>
              </div>
              <div class="kb-card-meta"><span>${esc(p.updated_at ? p.updated_at.replace("T", " ").slice(0, 16) : "—")}</span></div>
            </button>`).join("")}
        </div>
      </section>` : "";
    return `
      ${hero}
      ${projectCard}
      ${composer}
      ${recent}
      <div class="home-footnote">
        本页面不展示任何未经采集的光学数据。分析结果只会来自真实 Zemax 采集或明确标注的示例工程。
      </div>`;
  }

  function bindHome() {
    const start = $("#home-start");
    if (start) start.addEventListener("click", () => {
      const text = ($("#home-requirement") || {}).value || "";
      if (text.trim()) state.assistant.input = text.trim();
      if (!hasProject()) toast("请先新建项目或导入 ZMX；澄清结果会保存在项目里");
      location.hash = "#/assistant";
    });
    $("#home-new-project")?.addEventListener("click", () => window.odaDesktop?.newProject());
    $("#home-import")?.addEventListener("click", () => window.odaDesktop?.importZmx());
    $("#home-open-ws")?.addEventListener("click", () => window.odaDesktop?.openWorkspace());
    $("#home-open-analysis")?.addEventListener("click", () => { location.hash = "#/analysis"; });
    $$(".home-example").forEach((b) => b.addEventListener("click", () => {
      const ta = $("#home-requirement");
      if (ta) { ta.value = b.dataset.example || ""; ta.focus(); }
    }));
    $$(".home-recent-card").forEach((b) => b.addEventListener("click", () => {
      const id = b.dataset.projectId;
      if (id && window.odaDesktop) window.odaDesktop.openProject(id);
    }));
    $("#empty-run-ingest")?.addEventListener("click", () => window.odaDesktop?.runIngest());
    $("#empty-import-zmx")?.addEventListener("click", () => window.odaDesktop?.importZmx());
    $("#empty-open-ws")?.addEventListener("click", () => window.odaDesktop?.openWorkspace());
    $("#iter-goto-analysis")?.addEventListener("click", () => { location.hash = "#/analysis"; });
    $("#iter-open-ws")?.addEventListener("click", () => window.odaDesktop?.openWorkspace());
  }

'''


def patch_appjs(s: str) -> str:
    s = sub(s, '''  const D = window.ODA_DATA;
  const OPT = D.cooke.optimized;
  const BASE = D.cooke.baseline;
  const MICRO = D.microscope;''',
'''  const P = window.ODA_PAYLOAD || { project: null, availability: {}, data: null, knowledge_cases: [], versions: [] };
  const D = P.data || null;
  const OPT = D ? D.optimized : null;
  const BASE = D ? D.baseline : null;
  const MICRO = null;
  const AVAIL = P.availability || {};
  const CTX = window.ODA_CONTEXT || {};
  const hasData = () => !!OPT;
  const hasProject = () => !!(P.project && P.project.id);''', 'A-top')

    s = sub(s, '''  const PAGE_META = {
    assistant: { num: "01", en: "DESIGN ASSISTANT", cn: "需求澄清", crumb: "Design Assistant" },''',
'''  const PAGE_META = {
    home: { num: "00", en: "DESIGN ASSISTANT", cn: "需求助手 · 首页", crumb: "Home" },
    assistant: { num: "01", en: "DESIGN ASSISTANT", cn: "需求澄清", crumb: "Design Assistant" },''', 'B-meta')

    s = sub(s, '''  const state = {
    page: "assistant",''', '''  const state = {
    page: "home",''', 'C-state')

    s = sub(s, '''    $("#crumb-page").textContent = meta.crumb;
    $("#crumb-version").textContent = state.version;
    $("#rail-version").textContent = state.version;
    $("#rail-sha").textContent = "SHA256 " + shortSha(v.sha256);
    $("#status-sha").textContent = "SHA256 " + shortSha(v.sha256);
    const src = $("#statusbar .statusbar-left span");
    if (src) src.textContent = `SRC cooke_triplet/${state.version}`;
  }''',
'''    const crumb = $("#crumb-page"); if (crumb) crumb.textContent = meta.crumb;
    const cp = $("#crumb-project"); if (cp) cp.textContent = (P.project && P.project.name) || "未选择项目";
    const cw = $("#crumb-workspace"); if (cw) cw.textContent = (CTX.workspace || {}).name || "—";
    const tp = $("#topbar-project-meta"); if (tp) tp.textContent = (P.project && P.project.meta) || "";
  }''', 'D-shell')

    s = sub(s, '''    return PAGE_META[h] ? h : "assistant";''', '''    return PAGE_META[h] ? h : "home";''', 'E-curpage')
    s = sub(s, '''    if (page === "assistant") html = viewAssistant();''',
'''    if (page === "home") html = viewHome();
    else if (page === "assistant") html = viewAssistant();''', 'E-render')
    s = sub(s, '''  function bindPage(page) {
    if (page === "assistant") bindAssistant();''',
'''  function bindPage(page) {
    if (page === "home") bindHome();
    if (page === "assistant") bindAssistant();''', 'F-bind')

    marker = '''  /* ------------------------------------------------------------------ */
  /* page 01 — Design Assistant                                         */
  /* ------------------------------------------------------------------ */'''
    if marker not in s:
        print("FAIL home-marker"); sys.exit(1)
    s = s.replace(marker, HOME_BLOCK + marker, 1)
    print("ok   home-insert")

    s = sub(s, '''  function versionData() { return state.version === "baseline" ? BASE : OPT; }''',
'''  function versionData() {
    if (state.version === "baseline" && BASE) return BASE;
    return OPT;
  }''', 'vd')
    s = sub(s, '''    if (Math.abs(d) < 1e-9) return `<span class="metric-delta">基线</span>`;''',
'''    if (base === null || base === undefined) return `<span class="metric-delta">单版本</span>`;
    if (Math.abs(d) < 1e-9) return `<span class="metric-delta">基线</span>`;''', 'md')

    s = sub(s, '''  function reviewRows() {
    const r = state.review;
    const fno = r.efl / r.epd;''',
'''  function reviewRows() {
    const r = state.review;
    if (!OPT) {
      const fno0 = r.efl / r.epd;
      const na0 = 1 / (2 * fno0);
      const h0 = r.efl * Math.tan((r.field * Math.PI) / 180);
      return [
        { p: "EFL", v: `${fmt(r.efl, 2)} mm`, j: "设计输入", res: "pass", basis: "设计输入" },
        { p: "EPD", v: `${fmt(r.epd, 2)} mm`, j: "EFL / F/#", res: "pass", basis: "一阶关系" },
        { p: "F/#", v: fmt(fno0, 2), j: `${fmt(r.efl, 2)} / ${fmt(r.epd, 2)}`, res: "pass", basis: "F/# = EFL / EPD" },
        { p: "NA（空气）", v: fmt(na0, 3), j: "≈ 1 / (2·F/#)", res: "pass", basis: "无限共轭近似" },
        { p: "全视场", v: `${fmt(r.field, 1)}°`, j: `像高 ${fmt(h0, 2)} mm`, res: "pass", basis: "h = EFL·tan(ω)" },
        { p: "MTF / RMS / 畸变", v: "未采集", j: "需要 Zemax 采集", res: "warn", basis: "analyses.json" }
      ];
    }
    const fno = r.efl / r.epd;''', 'rr-guard')

    s = sub(s, '''  function viewAnalysis() {
    const v = versionData();''',
'''  function viewAnalysis() {
    if (!hasData()) return analysisEmpty();
    const v = versionData();''', 'va-guard')

    s = sub(s, '''           <option value="optimized" ${state.version === "optimized" ? "selected" : ""}>optimized / 当前</option>
           <option value="baseline" ${state.version === "baseline" ? "selected" : ""}>baseline / 基线</option>''',
'''           <option value="optimized" ${state.version === "optimized" ? "selected" : ""}>${esc(OPT.label || OPT.version_id)} / 当前</option>
           ${BASE ? `<option value="baseline" ${state.version === "baseline" ? "selected" : ""}>${esc(BASE.label || BASE.version_id)} / 基线</option>` : ""}''', 'va-select')

    s = sub(s, '''  const CANDS = D.candidates;''', '''  const CANDS = (D && D.candidates) || [];''', 'cands')
    s = sub(s, '''  function viewIteration() {
    return `''', '''  function viewIteration() {
    if (!CANDS.length) return iterationEmpty();
    return `''', 'vi-guard')
    s = sub(s, '实心为 ZMX 实测，空心为假设候选', '全部为真实 Zemax 版本', 'fig-sub')
    s = sub(s, '<span>SOURCE baseline/optimized = ZMX · C1–C6 = SYNTH 假设候选</span><span>${badge("synth", "含假设候选", true)}</span>',
            '<span>SOURCE 全部候选 = 真实 Zemax 版本</span><span>${badge("live", "无合成数据", false)}</span>', 'fig-foot')
    s = sub(s, '<span>C1–C6 未在 Zemax 中验证；真实两版来自 cooke_triplet。</span>',
            '<span>候选全部来自当前项目的真实 Zemax 版本。</span>', 'cand-foot')
    s = sub(s, '<span style="color:var(--muted)">假设候选 SYNTH</span>', '<span style="color:var(--muted)">Zemax 版本</span>', 'legend')
    s = sub(s, '<span class="micro faint">C1–C6 未在 Zemax 中验证</span>', '<span class="micro faint">全部为真实采集版本</span>', 'legend-note')

    old_off = '    const off = { "REAL-BASE": [-10, 20], "REAL-OPT": [-10, -12], C1: [8, 14], C2: [8, -10], C3: [-8, -14], C4: [10, 12], C5: [8, 16], C6: [-10, -12] };'
    s = sub(s, old_off,
'''    const off = {};
    CANDS.forEach((c, i) => { off[c.id] = [i % 2 ? 10 : -10, i % 3 ? 14 : -12]; });''', 'off')
    s = sub(s, '''${c.real ? (c.id === "REAL-BASE" ? "Baseline" : "Optimized") : c.label}</text>`;''',
            '''${c.label}</text>`;''', 'pt-label')

    start = s.find('  function buildCases() {')
    end = s.find('  const CASES = buildCases();')
    if start < 0 or end < start:
        print("FAIL cases"); sys.exit(1)
    new_cases = '''  function buildCases() {
    // Real cases come from the workspace via the Project Data Adapter.
    const real = (P.knowledge_cases || []).map((c) => ({
      id: c.id, name: c.name, type: c.type, real: c.real, version: c.version || null,
      elements: c.elements, efl: c.efl, fno: c.fno, na: c.na, field: c.field,
      source: c.source || (c.real ? "ZMX 实测" : "待采集"),
      license: c.license || "内部课程数据 · 仅用于本项目", conf: c.conf || "N/A",
      note: c.note || "", features: c.features || [], conditions: c.conditions || [],
      similar: [], sha: (c.version || {}).sha256 || "", captured: (c.version || {}).created_at || "",
      path: c.path || ""
    }));
    const catalog = [
      { id: "double-gauss", name: "Double Gauss", type: "Double Gauss", real: false, typical: ["6 片", "F/1.8–2.8", "24–40°"], source: "公开教材 / 专利（待接入）", license: "待核验", features: ["对称式双高斯，轴上与轴外平衡", "大孔径常见起点", "片数与公差敏感度较高"], conditions: ["可见光", "中等视场", "大相对孔径"] },
      { id: "petzval", name: "Petzval", type: "Petzval", real: false, typical: ["4 片", "F/3.5–5.6", "12–20°"], source: "公开教材 / 专利（待接入）", license: "待核验", features: ["正组 + 负组分离，场曲较小", "结构简单、透过率高", "色差与二级光谱需控制"], conditions: ["小视场", "中等孔径", "长焦 / 投影"] },
      { id: "telephoto", name: "Telephoto", type: "Telephoto", real: false, typical: ["5–7 片", "F/4–5.6", "8–16°"], source: "公开教材 / 专利（待接入）", license: "待核验", features: ["正组 + 负组，缩短总长", "后焦较长", "负组引入场曲与色差"], conditions: ["长焦", "总长受限", "小视场"] },
      { id: "reverse-tele", name: "Reverse Telephoto", type: "Reverse Telephoto", real: false, typical: ["7–9 片", "F/2.8–4", "40–60°"], source: "公开教材 / 专利（待接入）", license: "待核验", features: ["负组在前，获得长后焦", "大视场", "畸变与场曲控制难度高"], conditions: ["广角", "单反短后焦", "大像面"] },
      { id: "eyepiece", name: "Eyepiece", type: "Eyepiece", real: false, typical: ["5–7 片", "F/5–8", "40–50°"], source: "公开教材 / 专利（待接入）", license: "待核验", features: ["目镜结构，出瞳在外", "大视场、短焦距", "场曲与畸变是主要像差"], conditions: ["目视系统", "大视场", "低孔径"] },
      { id: "apochromat", name: "Apochromat", type: "显微物镜", real: false, typical: ["10–14 片", "NA 0.9–1.4", "0.1–0.3 mm"], source: "公开教材 / 专利（待接入）", license: "待核验", features: ["复消色差，三波长校正", "高 NA、短工作距离", "结构与装调复杂"], conditions: ["显微成像", "高分辨率", "色差敏感"] }
    ];
    return [...real, ...catalog];
  }

'''
    s = s[:start] + new_cases + s[end:]
    print("ok   cases")

    s = sub(s, '''          <div class="source-row"><span class="source-key">SOURCE</span><span class="source-val">optical_design_copilot/${esc(c.id === "micro" ? "data/projects/microscope_100x" : "data/projects/cooke_triplet")}/versions/${esc(v.version_id)}/model.zmx</span></div>''',
'''          <div class="source-row"><span class="source-key">SOURCE</span><span class="source-val">${esc(c.path || "")}/versions/${esc(v.version_id)}/model.zmx</span></div>''', 'kb-path')

    s = sub(s, '''      provenance: { source: "cooke_triplet/optimized", sha256: OPT.sha256, note: "design brief, not an executed optimization" }''',
'''      provenance: {
        source: (P.project && P.project.id) ? P.project.id + "/" + (P.project.version_label || "draft") : "draft",
        sha256: OPT ? OPT.sha256 : "",
        note: "design brief, not an executed optimization"
      }''', 'prov-json')
    s = sub(s, '''# 光学设计任务书 · Cooke Triplet 50 mm''', '''# 光学设计任务书 · ${projectTitle()}''', 'prov-md')

    s = sub(s, '''  function init() {
    $("#rail-sha").textContent = "SHA256 " + shortSha(OPT.sha256);
    $("#status-sha").textContent = "SHA256 " + shortSha(OPT.sha256);
    $("#command-trigger").addEventListener("click", openPalette);
    $("#top-help").addEventListener("click", openHelp);
    $("#help-btn").addEventListener("click", openHelp);
    $("#prov-btn").addEventListener("click", openProvenance);
    $$(".nav-item").forEach((a) => a.addEventListener("click", (e) => {
      e.preventDefault();
      location.hash = a.getAttribute("href");
    }));''',
'''  function projectTitle() {
    return (P.project && P.project.name) || "未命名光学设计";
  }

  function init() {
    $("#command-trigger").addEventListener("click", openPalette);
    $("#top-help").addEventListener("click", openHelp);
    $("#rail-settings")?.addEventListener("click", () => window.odaDesktop?.openSettings());
    $("#rail-help")?.addEventListener("click", () => window.odaDesktop?.openLogs());
    $("#rail-about")?.addEventListener("click", () => window.odaDesktop?.openAbout());
    $("#nav-workspace")?.addEventListener("click", (e) => { e.preventDefault(); window.odaDesktop?.openWorkspace(); });
    $$(".nav-item").forEach((a) => a.addEventListener("click", (e) => {
      if (a.id === "nav-workspace") return;
      const href = a.getAttribute("href") || "";
      if (href.startsWith("#/")) { e.preventDefault(); location.hash = href; }
      else e.preventDefault();
    }));''', 'init')

    s = sub(s, '''      if (e.altKey && /^[1-5]$/.test(e.key)) {
        e.preventDefault();
        const pages = ["assistant", "review", "knowledge", "analysis", "iteration"];
        location.hash = "#/" + pages[parseInt(e.key, 10) - 1];
      }''',
'''      if (e.altKey && /^[0-5]$/.test(e.key)) {
        e.preventDefault();
        const pages = ["home", "assistant", "review", "knowledge", "analysis", "iteration"];
        location.hash = "#/" + pages[parseInt(e.key, 10)];
      }''', 'altkeys')
    s = sub(s, '''    if (!location.hash) history.replaceState(null, "", "#/assistant");''',
            '''    if (!location.hash) history.replaceState(null, "", "#/home");''', 'init-hash')
    s = sub(s, '''- 审查对象：cooke_triplet / optimized''',
            '''- 审查对象：${(P.project && P.project.id) || "未选择项目"} / ${(P.project && P.project.version_label) || "draft"}''', 'exp-review')
    s = sub(s, '''            <div class="row-between"><span>切换五个页面</span><span class="mono">Alt + 1…5</span></div>''',
            '''            <div class="row-between"><span>首页 / 五个模块</span><span class="mono">Alt + 0…5</span></div>''', 'help-alt')
    s = sub(s, '''      const pages = Object.entries(PAGE_META).map(([id, m]) => ({ kind: "页面", label: `${m.num} ${m.crumb}`, sub: m.cn, go: `#/${id}` }));''',
'''      const pages = Object.entries(PAGE_META).map(([id, m]) => ({ kind: "页面", label: `${m.num} ${m.crumb}`, sub: m.cn, go: `#/${id}` }));
      const projects = (CTX.recent_projects || []).map((p) => ({ kind: "项目", label: p.name, sub: p.kind || "", project: p.id }));''', 'palette-projects')
    s = sub(s, '''      const all = [...pages, ...cases, ...acts];''', '''      const all = [...pages, ...projects, ...cases, ...acts];''', 'palette-all')
    s = sub(s, '''      else if (x.case) { state.kb.selected = x.case; location.hash = "#/knowledge"; if (currentPage() === "knowledge") { renderKbList(); renderKbDetail(); } }''',
'''      else if (x.project) { if (window.odaDesktop) window.odaDesktop.openProject(x.project); }
      else if (x.case) { state.kb.selected = x.case; location.hash = "#/knowledge"; if (currentPage() === "knowledge") { renderKbList(); renderKbDetail(); } }''', 'palette-choose')

    # review page genericization
    s = sub(s, '''          <div class="verdict-top">${badge("warn", "有条件通过", true)}<span class="small muted">审查对象：Cooke Triplet / optimized</span></div>
          <div class="verdict-title">需求物理可行，但当前 3 片 Cooke 未达 2 项性能目标。</div>
          <p class="verdict-text">EFL、F/#、像高与总长的一阶关系一致；机械后焦与材料选择没有硬冲突。MTF@50 与 RMS Spot 未达验收目标，视场与探测器定义仍需确认。建议先修场曲/像散，再决定是否增加片数。</p>''',
'''          <div class="verdict-top">${OPT ? badge("warn", "有条件通过", true) : badge("neutral", "一阶审查", true)}<span class="small muted">审查对象：${esc((P.project && P.project.name) || "未选择项目")} / ${(P.project && P.project.version_label) || "draft"}</span></div>
          <div class="verdict-title">${OPT ? "需求物理可行，但当前设计未达 2 项性能目标。" : "一阶关系审查完成；性能数据尚未采集。"}</div>
          <p class="verdict-text">${OPT ? "EFL、F/#、像高与总长的一阶关系一致；机械后焦与材料选择没有硬冲突。MTF@50 与 RMS Spot 未达验收目标，视场与探测器定义仍需确认。" : "当前项目还没有 Zemax 采集结果。这里先审查一阶关系与定义冲突；采集完成后再回来看 MTF / RMS / 畸变。"}</p>''', 'review-head')
    s = sub(s, '''              <div class="note note-warn"><span class="dot dot-warn"></span><span><strong>性能目标 vs 当前设计：</strong>MTF@50 目标 0.200，当前最差 T 为 ${fmt(mtfWorst(OPT), 3)}；RMS 目标 12.0 µm，当前 ${fmt(worstSpot(OPT), 2)} µm。两项均未达，不是需求矛盾，而是设计余量不足。</span></div>''',
'''              ${OPT ? `<div class="note note-warn"><span class="dot dot-warn"></span><span><strong>性能目标 vs 当前设计：</strong>MTF@50 目标 0.200，当前最差 T 为 ${fmt(mtfWorst(OPT), 3)}；RMS 目标 12.0 µm，当前 ${fmt(worstSpot(OPT), 2)} µm。两项均未达，不是需求矛盾，而是设计余量不足。</span></div>`
                    : `<div class="note note-info"><span class="dot dot-accent"></span><span><strong>性能目标 vs 当前设计：</strong>尚未采集。运行 Zemax 采集后，这里会对照 MTF@50 ≥ 0.20 与 RMS ≤ 12 µm 给出结论。</span></div>`}''', 'conflict-note')
    s = sub(s, '''              <div class="note note-warn"><span class="dot dot-warn"></span><span><strong>视场定义：</strong>20.0° 对应像高 ${fmt(50 * Math.tan(20 * Math.PI / 180), 1)} mm；若探测器为 2/3″（11 mm 对角线），需要确认是传感器裁剪还是更大像面。</span></div>''',
'''              <div class="note note-warn"><span class="dot dot-warn"></span><span><strong>视场定义：</strong>${fmt(state.review.field, 1)}° 对应像高 ${fmt(state.review.efl * Math.tan(state.review.field * Math.PI / 180), 1)} mm；若探测器为 2/3″（11 mm 对角线），需要确认是传感器裁剪还是更大像面。</span></div>''', 'field-note')
    s = sub(s, '''              <div class="note"><span class="dot dot-idle"></span><span><strong>机械后焦：</strong>最后一面到像面 42.33 mm，总长 59.39 mm。总长 ≤65 mm 成立，但镜筒、接口与调焦行程需在机械设计阶段复核。</span></div>''',
'''              <div class="note"><span class="dot dot-idle"></span><span><strong>机械后焦：</strong>${OPT ? `最后一面到像面 ${fmt(surfaceOf(OPT, 6).thickness, 2)} mm，总长 ${fmt(OPT.metrics.total_track_mm, 2)} mm。` : "总长在采集后由 layout3d 给出。"}镜筒、接口与调焦行程需在机械设计阶段复核。</span></div>''', 'bfl-note')
    s = sub(s, '''                <div class="risk-item">
                  <div class="risk-head"><span class="dot dot-danger"></span><span class="risk-title">性能目标未达</span><span class="badge badge-danger" style="margin-left:auto">高</span></div>
                  <div class="risk-desc">MTF@50 最差 T ${fmt(mtfWorst(OPT), 3)}（目标 0.200）；RMS Spot ${fmt(worstSpot(OPT), 2)} µm（目标 12.0）。</div>
                  <div class="risk-action"><strong>建议：</strong>先压场曲与像散；若无余量，增加 1 片或把 MTF 目标放宽到 0.12。</div>
                </div>''',
'''                ${OPT ? `<div class="risk-item">
                  <div class="risk-head"><span class="dot dot-danger"></span><span class="risk-title">性能目标未达</span><span class="badge badge-danger" style="margin-left:auto">高</span></div>
                  <div class="risk-desc">MTF@50 最差 T ${fmt(mtfWorst(OPT), 3)}（目标 0.200）；RMS Spot ${fmt(worstSpot(OPT), 2)} µm（目标 12.0）。</div>
                  <div class="risk-action"><strong>建议：</strong>先压场曲与像散；若无余量，增加 1 片或把 MTF 目标放宽到 0.12。</div>
                </div>` : ""}''', 'risk-1')
    s = sub(s, '''                  <div class="risk-desc">20° 对应 18.20 mm 像高；2/3″ 探测器对角线 11 mm。</div>''',
'''                  <div class="risk-desc">${fmt(state.review.field, 1)}° 对应 ${fmt(state.review.efl * Math.tan(state.review.field * Math.PI / 180), 2)} mm 像高；2/3″ 探测器对角线 11 mm。</div>''', 'risk-2')
    s = sub(s, '''                  <div class="risk-desc">BFL 42.33 mm，总长 59.39 mm；镜筒与接口尚未建模。</div>''',
'''                  <div class="risk-desc">${OPT ? `BFL ${fmt(surfaceOf(OPT, 6).thickness, 2)} mm，总长 ${fmt(OPT.metrics.total_track_mm, 2)} mm；` : ""}镜筒与接口尚未建模。</div>''', 'risk-3')
    s = sub(s, '''1. MTF@50 最差 T ${fmt(mtfWorst(OPT), 3)}，目标 0.200；RMS ${fmt(worstSpot(OPT), 2)} µm，目标 12.0 µm。''',
'''1. ${OPT ? `MTF@50 最差 T ${fmt(mtfWorst(OPT), 3)}，目标 0.200；RMS ${fmt(worstSpot(OPT), 2)} µm，目标 12.0 µm。` : "性能数据尚未采集。"}''', 'exp-review-2')

    # BASE-safe metric strips
    s = sub(s, '''${metricDelta(worst, worstSpot(BASE), true)}''',
            '''${metricDelta(worst, BASE ? worstSpot(BASE) : null, true)}''', 'strip-rms')
    s = sub(s, '''${metricDelta(m50, mtfWorst(BASE), false)}''',
            '''${metricDelta(m50, BASE ? mtfWorst(BASE) : null, false)}''', 'strip-mtf')
    s = sub(s, '''${metricDelta(dist, maxDist(BASE), true)}''',
            '''${metricDelta(dist, BASE ? maxDist(BASE) : null, true)}''', 'strip-dist')
    return s


STYLES_TAIL = r'''

/* ---------- 1.1 Assistant-first shell ---------- */

.rail-projects { display: flex; flex-direction: column; gap: 2px; }
.rail-empty { font-size: 11px; color: var(--faint); padding: 4px 10px; }
.nav-item-project .nav-num { color: var(--success); }
.nav-item-small { min-height: 36px; }
.nav-item-small .nav-cn { font-size: 12px; }
.rail-actions { display: flex; gap: 6px; padding: 0 6px 12px; }
.rail-actions .chip { flex: 1; justify-content: center; }
.rail-foot { display: flex; justify-content: space-between; gap: 8px; border-top: 1px solid var(--line); padding-top: 10px; font-size: 10px; color: var(--faint); }
.topbar-meta { font-size: 11px; color: var(--muted); white-space: nowrap; }

.home-hero { padding: 8px 0 24px; }
.home-eyebrow { font-size: 10px; font-weight: 500; text-transform: uppercase; color: var(--accent-ink); margin-bottom: 14px; }
.home-title { font-size: 40px; line-height: 1.18; font-weight: 700; color: var(--ink); margin: 0 0 16px; text-wrap: balance; }
.home-lead { font-size: 17px; line-height: 1.6; color: var(--muted); max-width: 720px; margin: 0; }

.home-composer { margin-top: 8px; }
.home-input { width: 100%; min-height: 110px; resize: vertical; border: 0; background: transparent; color: var(--ink); font-size: 15px; line-height: 1.7; padding: 4px; outline: none; font-family: inherit; }
.home-input::placeholder { color: var(--faint); }
.home-composer-bar { display: flex; align-items: center; gap: 8px; margin-top: 10px; padding-top: 12px; border-top: 1px solid var(--line); }
.home-hint { font-size: 11px; color: var(--faint); margin-right: auto; }
.home-examples { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 14px; }
.home-example { max-width: 100%; white-space: normal; height: auto; padding: 7px 12px; text-align: left; line-height: 1.5; }

.home-project { margin-top: 24px; }
.home-project-meta { font-size: 12px; color: var(--muted); margin-top: 4px; }
.home-project-path { font-size: 10px; color: var(--faint); margin-top: 10px; word-break: break-all; }

.home-recent { margin-top: 28px; }
.home-recent-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 12px; }
.home-recent-card { text-align: left; width: 100%; }
.home-footnote { margin-top: 32px; padding-top: 16px; border-top: 1px solid var(--line); font-size: 11px; color: var(--faint); line-height: 1.7; }

.empty-state { border: 1px dashed var(--line-strong); border-radius: 15px; background: var(--surface-paper); padding: 48px 32px; text-align: center; }
.empty-state-icon { color: var(--faint); margin-bottom: 14px; }
.empty-state-title { font-size: 23px; font-weight: 600; color: var(--ink); }
.empty-state-text { font-size: 13px; color: var(--muted); margin-top: 8px; max-width: 560px; margin-left: auto; margin-right: auto; line-height: 1.7; }
.empty-state-actions { display: flex; justify-content: center; gap: 10px; margin-top: 22px; flex-wrap: wrap; }
'''


def patch_styles(s: str) -> str:
    if "1.1 Assistant-first shell" in s:
        print("skip styles (already migrated)")
        return s
    # ensure rail-workspace hidden by default in browser
    if ".rail-workspace { display: none;" not in s:
        s = sub(s, '''/* ---------- desktop shell integration ---------- */''',
'''/* ---------- desktop shell integration ---------- */
.rail-workspace { display: none; font-size: 10px; color: var(--faint); margin-top: 4px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }''', 'rail-ws-hide')
    return s + STYLES_TAIL


def main():
    (UI / "index.html").write_text(INDEX, encoding="utf-8")
    print("ok   index.html")
    (UI / "assets" / "desktop.js").write_text(DESKTOP_JS, encoding="utf-8")
    print("ok   desktop.js")

    appjs = (UI / "assets" / "app.js").read_text(encoding="utf-8")
    appjs = patch_appjs(appjs)
    (UI / "assets" / "app.js").write_text(appjs, encoding="utf-8")
    print("ok   app.js")

    styles = (UI / "assets" / "styles.css").read_text(encoding="utf-8")
    styles = patch_styles(styles)
    (UI / "assets" / "styles.css").write_text(styles, encoding="utf-8")
    print("ok   styles.css")
    print("migration done")


if __name__ == "__main__":
    main()
