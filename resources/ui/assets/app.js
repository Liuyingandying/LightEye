(() => {
  "use strict";

  let P = window.ODA_PAYLOAD || { project: null, availability: {}, data: null, knowledge_cases: [], versions: [] };
  let D = P.data || null;
  let historyVersion = null;
  let OPT = D ? D.optimized : null;
  let BASE = D ? D.baseline : null;
  const MICRO = null;
  let AVAIL = P.availability || {};
  let CTX = window.ODA_CONTEXT || {};
  const hasData = () => !!OPT;
  const hasProject = () => !!(P.project && P.project.id);
  const REDUCED = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const PAGE_META = {
    chat: { num: "00", en: "Z CODE CONVERSATION", cn: "对话工作台", crumb: "对话工作台" },
    home: { num: "00", en: "DESIGN ASSISTANT", cn: "需求助手 · 首页", crumb: "首页 · 需求助手" },
    assistant: { num: "01", en: "DESIGN ASSISTANT", cn: "需求澄清", crumb: "需求助手" },
    review: { num: "02", en: "REQUIREMENT REVIEW", cn: "需求审查", crumb: "需求审查" },
    knowledge: { num: "03", en: "OPTICAL KNOWLEDGE BASE", cn: "光学案例库", crumb: "光学知识库" },
    analysis: { num: "04", en: "IMAGING ANALYSIS", cn: "成像分析", crumb: "成像分析" },
    iteration: { num: "05", en: "DESIGN ITERATION", cn: "迭代决策", crumb: "设计迭代" }
  };

  let R0 = P.requirement || null;
  let AI = CTX.ai || { state: "unconfigured", provider: "none", model: "" };

  const MODE_CN = { guided: "引导（小白）", assignment: "作业", learning: "学习", expert: "专家" };
  const SOURCE_CN = {
    user_specified: "用户指定", derived: "推算", assumed: "假设",
    suggested: "建议", measured: "实测", unknown: "未提供"
  };

  const state = {
    page: "chat",
    version: "optimized",
    assistant: {
      contract: R0 || null,          // oda.requirement/2 — the single state
      raw: rawOf(R0),
      structured: (R0 && R0.structured) || {},
      hard: (R0 && R0.hard_constraints) || [],
      assumed: (R0 && R0.assumptions) || [],
      pending: (R0 && R0.pending) || [],
      conjugate: (R0 && R0.conjugate) || "",
      systemType: (R0 && R0.system_type) || "",
      parseSource: (R0 && R0.provenance && R0.provenance.parse_source) || "",
      parseModel: (R0 && R0.provenance && R0.provenance.parse_model) || "",
      rev: (R0 && R0.version) || 0,
      history: (R0 && R0.history) || [],
      mode: (R0 && R0.mode) || "guided",
      question: null,
      draft: readAssistantDraft().text ?? rawOf(R0),
      manualEdits: readAssistantDraft().manualEdits || {},
      answerDraft: readAssistantDraft().answerDraft || {},
      questionLoading: false,
      saving: false,
      parseMessage: "",
      parseError: false,
      parsing: false,
      manual: false,
      reviewData: null
    },
    review: { efl: null, epd: null, field: null, mode: "full" },
    kb: { q: "", type: "all", source: "all", selected: "cooke" },
    analysis: { version: "optimized", tab: "overview", ts: "both", fields: null, fcdWave: "primary", spotField: 0, layoutView: "3d", wfView: "2d" },
    iteration: { selected: "C3", round: "all", frontOnly: false, accepted: false },
    autoDesign: { runId: "", timer: null },
    harness: { taskId: "", timer: null, draft: "", last: null },
    chat: {
      taskId: "", status: "", lastState: null, renderKey: "",
      localMessages: [], toolStatus: [], liveText: "", pollTimer: null,
      providerState: null, providerEdit: null, historyTasks: [],
      historyOpen: false, draft: "", draftTimer: null, loadSeq: 0,
      projectCache: {}
    }
  };

  function assistantDraftKey() {
    return `oda.assistant.draft:${(CTX.workspace || {}).path || (CTX.workspace || {}).name || ""}:${(P.project || {}).id || "new"}`;
  }

  function readAssistantDraft() {
    try { return JSON.parse(sessionStorage.getItem(assistantDraftKey()) || "{}") || {}; }
    catch (_) { return {}; }
  }

  function saveAssistantDraft(text) {
    if (text !== undefined) state.assistant.draft = text;
    try {
      sessionStorage.setItem(assistantDraftKey(), JSON.stringify({
        text: state.assistant.draft,
        manualEdits: state.assistant.manualEdits,
        answerDraft: state.assistant.answerDraft
      }));
    } catch (_) { /* The current page still keeps the draft if storage is unavailable. */ }
  }

  function rawOf(c) {
    const ri = (c && c.raw_inputs) || [];
    return ri.length ? String(ri[ri.length - 1].text || "") : String((c && (c.legacy_v1 || {}).raw_input) || "");
  }

  function resetProjectUiState() {
    const d = readAssistantDraft();
    state.assistant = {
      contract: R0 || null,
      raw: rawOf(R0),
      structured: (R0 && R0.structured) || {},
      hard: (R0 && R0.hard_constraints) || [],
      assumed: (R0 && R0.assumptions) || [],
      pending: (R0 && R0.pending) || [],
      conjugate: (R0 && R0.conjugate) || "",
      systemType: (R0 && R0.system_type) || "",
      parseSource: (R0 && R0.provenance && R0.provenance.parse_source) || "",
      parseModel: (R0 && R0.provenance && R0.provenance.parse_model) || "",
      rev: (R0 && R0.version) || 0,
      history: (R0 && R0.history) || [],
      mode: (R0 && R0.mode) || "guided",
      question: null,
      draft: d.text ?? rawOf(R0),
      manualEdits: d.manualEdits || {},
      answerDraft: d.answerDraft || {},
      questionLoading: false,
      saving: false,
      parseMessage: "",
      parseError: false,
      parsing: false,
      manual: false,
      reviewData: null
    };
    state.review = { efl: null, epd: null, field: null, mode: "full" };
    state.kb = { q: "", type: "all", source: "all", selected: "cooke" };
    state.analysis = { version: "optimized", tab: "overview", ts: "both", fields: null, fcdWave: "primary", spotField: 0, layoutView: "3d", wfView: "2d" };
    state.iteration = { selected: "C3", round: "all", frontOnly: false, accepted: false };
    state.autoDesign = { runId: "", timer: null };
    state.harness = { taskId: "", timer: null, draft: "", last: null };
    syncContractView();
  }

  /* ------------------------------------------------------------------ */
  /* Design Contract v2 engine — the service layer owns all computation. */
  /* The JS side only renders state and forwards user intent.            */
  /* ------------------------------------------------------------------ */

  const FIELD_LABELS = {
    system_type: "系统类型", conjugate: "共轭", efl_mm: "有效焦距 EFL", f_number: "F 数",
    epd_mm: "入瞳直径 EPD", na: "数值孔径 NA", magnification: "放大率",
    field_mode: "视场定义", field_deg: "视场角", field_axis: "视场方向", half_field_deg: "半视场角",
    object_height_mm: "物高", image_height_mm: "像高",
    wavelengths_nm: "波段", band: "波段", sensor: "探测器", working_distance_mm: "工作距离",
    cover_glass_mm: "盖玻片", mtf_freq_lp_mm: "MTF 频率", mtf_min: "MTF 下限",
    distortion_max_pct: "畸变上限", track_max_mm: "总长上限",
    element_count_max: "片数上限", spot_rms_max_um: "RMS Spot 上限",
    sensor_width_mm: "靶面宽", sensor_height_mm: "靶面高", sensor_diagonal_mm: "靶面对角线",
    pixel_pitch_um: "像元尺寸", max_diameter_mm: "最大外径", exit_pupil_mm: "出瞳直径",
    immersion: "浸液介质", relative_illumination_min_pct: "相对照度下限",
    object_distance_mm: "物距", image_distance_mm: "像距", primary_wavelength_um: "主波长",
    tube_lens_focal_mm: "管镜焦距"
  };

  const PARAM_KEYS = Object.keys(FIELD_LABELS);

  function contractRaw() {
    return rawOf(state.assistant.contract);
  }

  function syncContractView() {
    const c = state.assistant.contract;
    if (!c) return;
    state.assistant.structured = Object.fromEntries(Object.entries(c.parameters || c.structured || {})
      .filter(([, cell]) => cell && cell.value !== null && cell.value !== undefined && cell.value !== ""));
    state.assistant.hard = c.hard_constraints || [];
    state.assistant.assumed = c.assumptions || [];
    state.assistant.pending = (c.pending || []).map((p) => p.key || p);
    state.assistant.conjugate = c.conjugate || "";
    state.assistant.systemType = c.system_type || "";
    state.assistant.parseSource = (c.provenance || {}).parse_source || "";
    state.assistant.parseModel = (c.provenance || {}).parse_model || "";
    state.assistant.rev = c.version || 0;
    state.assistant.history = c.history || [];
    state.assistant.mode = c.mode || "guided";
    state.assistant.raw = rawOf(c);
  }

  function hasRequirement() {
    const c = state.assistant.contract;
    return !!c && ((c.parameters && Object.keys(c.parameters).length) || String(rawOf(c) || "").trim());
  }

  function currentContractPayload() {
    return state.assistant.contract || {
      schema: "oda.requirement/2", version: 0, mode: state.assistant.mode,
      parameters: {}, raw_inputs: [], conversation: [], pending: [],
      hard_constraints: [], assumptions: [], optimizable: [], confirmed_constraints: []
    };
  }

  // QWebChannel slot with a result value — the callback is the last argument.
  function contractCall(method, extra = {}, opts = {}) {
    return new Promise((resolve) => {
      const payload = Object.assign({
        contract: currentContractPayload(),
        assistant_context: { text: state.assistant.draft, unified: true },
        save: opts.save !== false,
        action: opts.action || method,
        summary: opts.summary || ""
      }, extra);
      const bridge = window.odaDesktop;
      if (!bridge || typeof bridge.contractCall !== "function") {
        resolve({ ok: false, error: "桌面服务不可用（contractCall）" });
        return;
      }
      try {
        bridge.contractCall(method, JSON.stringify(payload), (raw) => {
          let res;
          try { res = JSON.parse(raw); }
          catch (e) { res = { ok: false, error: "服务响应解析失败" }; }
          if (res && res.ok && payload.save && ["parse", "applyAi", "answer", "setCells", "resumeQuestions", "save"].includes(method) && res.saved !== true) {
            res = { ok: false, error: "需求尚未保存，请检查当前项目后重试" };
          }
          if (res && res.ok && res.contract && opts.save !== false) {
            state.assistant.contract = res.contract;
            syncContractView();
          }
          resolve(res || { ok: false, error: "空响应" });
        });
      } catch (e) {
        resolve({ ok: false, error: String(e) });
      }
    });
  }

  // kept for the many render helpers below: read from the live structured view
  function sval(key) {
    const c = state.assistant.structured[key];
    return c === undefined ? null : c.value;
  }
  function snum(key) {
    const v = sval(key);
    if (v === null || v === "" || v === undefined) return null;
    const n = Number(v);
    return Number.isNaN(n) ? null : n;
  }
  function sunit(key) {
    const c = state.assistant.structured[key];
    return (c && c.unit) || "";
  }
  function scell(key) { return state.assistant.structured[key] || null; }

  // Paraxial image height. fieldDeg is interpreted per field_mode:
  // "full" -> half-field is fieldDeg/2 ; "half" -> fieldDeg is already the
  // semi-field angle. h = EFL · tan(ω_half). Infinite conjugate only.
  function paraxialHeight(efl, fieldDeg, mode) {
    if (!(efl > 0) || !(fieldDeg > 0)) return null;
    if (!["full", "half", "diagonal"].includes(mode)) return null;
    const half = mode === "half" ? fieldDeg : fieldDeg / 2;
    return efl * Math.tan((half * Math.PI) / 180);
  }

  function halfFieldDeg() {
    const mode = String(sval("field_mode") || "");
    const deg = snum("field_deg");
    if (deg === null || !["full", "half", "diagonal"].includes(mode)) return null;
    return mode === "half" ? deg : deg / 2;
  }

  // Live project targets, derived from the user's own requirement only.
  // Falls back to the adapter-computed targets (which also come from the
  // requirement). Never invents a threshold that the user did not state.
  function liveTargets() {
    const out = {};
    const src = (D && D.targets) || {};
    for (const [k, v] of Object.entries(src)) {
      if (v && typeof v === "object" && v.value !== null && v.value !== undefined) out[k] = v;
    }
    const s = state.assistant.structured;
    const num = (k) => { const c = s[k]; if (!c) return null; const n = Number(c.value); return Number.isNaN(n) ? null : n; };
    const mtfMin = num("mtf_min"), mtfFreq = num("mtf_freq_lp_mm");
    if (mtfFreq && mtfFreq !== 50) delete out.mtf50;
    else if (mtfMin && mtfMin > 0) out.mtf50 = { value: mtfMin, unit: "@50 lp/mm", source: "user" };
    const rms = num("spot_rms_max_um");
    if (rms && rms > 0) out.rms = { value: rms, unit: "µm", source: "user" };
    const dist = num("distortion_max_pct");
    if (dist && dist > 0) out.distortion = { value: dist, unit: "%", source: "user" };
    const elems = num("element_count_max");
    if (elems && elems > 0) out.elements = { value: Math.round(elems), unit: "片", source: "user" };
    const track = num("track_max_mm");
    if (track && track > 0) out.track = { value: track, unit: "mm", source: "user" };
    return out;
  }
  function targetVal(key) {
    const t = liveTargets()[key];
    return t ? t.value : null;
  }
  function targetText(key) {
    const t = liveTargets()[key];
    if (!t) return "未设定";
    return `${t.value}${t.unit ? " " + t.unit : ""}`;
  }

  function projectTitle() {
    return (P.project && P.project.name) || "未命名项目";
  }

  /* utils                                                              */
  /* ------------------------------------------------------------------ */

  function fmt(v, d = 2) {
    if (v === null || v === undefined || !Number.isFinite(Number(v))) return "—";
    const n = Number(v);
    const s = Math.abs(n).toFixed(d);
    return (n < 0 ? "−" : "") + s;
  }
  function fmtInt(v) {
    if (v === null || v === undefined) return "—";
    return String(v);
  }
  function shortSha(s) { return s ? s.slice(0, 12) + "…" : "—"; }
  function captured(v) { return (v.created_at || "未记录").replace("T", " ").slice(0, 16); }
  function fieldMeta(v, idx) {
    const f = (((v || {}).system || {}).fields || [])[idx];
    if (!f) return null;
    const ty = String(f.type || ((v.system || {}).field_type) || "");
    const val = Number(f.y);
    if (f.y == null || !Number.isFinite(val)) return null;
    const angle = /angle/i.test(ty);
    const image = /image/i.test(ty);
    if (angle) return { type: ty, value: val, unit: "°", kind: "视场角",
      short: `${val.toFixed(2)}°`, long: `视场角 ${val.toFixed(2)}°` };
    if (/height/i.test(ty) || /height/i.test(String((v.system || {}).field_type || ""))) {
      const kind = image ? "像高" : "物高";
      return { type: ty, value: val, unit: "mm", kind,
        short: `${val.toFixed(2)} mm`, long: `${kind} ${val.toFixed(2)} mm` };
    }
    return { type: ty, value: val, unit: "", kind: "视场",
      short: val.toFixed(2), long: `视场 ${val.toFixed(2)}` };
  }
  function fieldShort(v, idx, desc) {
    const m = fieldMeta(v, idx);
    if (m) return m.short;
    return fieldLabel(desc);
  }
  function fieldLong(v, idx, desc) {
    const m = fieldMeta(v, idx);
    if (m) return m.long;
    return fieldLabel(desc);
  }
  function fieldLabel(desc, v, idx) {
    if (v && idx != null) {
      const m = fieldMeta(v, idx);
      if (m) return m.short;
    }
    const s = String(desc == null ? "" : desc);
    let m = s.match(/视场[：:]\s*([-\d.]+)\s*(mm|°|度|[^\s,，]+)/);
    if (m) {
      const unit = m[2] === "度" ? "°" : m[2];
      return `${parseFloat(m[1]).toFixed(2)} ${unit}`.replace(" °", "°");
    }
    m = s.match(/([-\d.]+)\s*\(度\)/);
    if (m) return `${parseFloat(m[1]).toFixed(1).replace(".0", "")}°`;
    m = s.match(/^([-\d.]+)\s*(mm|nm|μm|um|°)$/);
    if (m) return s;
    return s;
  }
  function worstSpot(v) {
    const values = (v?.metrics?.spot_rms_um || []).map((x) => x?.rms_um).filter(Number.isFinite);
    return values.length ? Math.max(...values) : null;
  }
  function mtfWorst(v) {
    const values = (v?.mtf?.at50 || []).map((x) => x?.T).filter(Number.isFinite);
    return values.length ? Math.min(...values) : null;
  }
  function maxDist(v) { return v?.metrics?.max_distortion_pct ?? null; }
  function airyUm(v) {
    const waves = v?.system?.wavelengths || [];
    const nm = (waves.find((w) => w.primary) || waves[0])?.nm;
    const fno = v?.metrics?.first_order?.working_fno;
    return nm > 0 && fno > 0 ? 1.22 * nm * fno / 1000 : null;
  }
  function fieldAxis(v) {
    const meta = fieldMeta(v, 0);
    const label = v.field_axis?.label || meta?.kind || "视场";
    const unit = v.field_axis?.unit ?? meta?.unit ?? "";
    return { label, unit, title: unit ? `${label} / ${unit}` : label,
      csv: unit === "°" ? "field_angle_deg" : unit === "mm" ? "field_height_mm" : "field" };
  }
  function engineName(v) {
    return v.engine?.name || v.engine?.id || (typeof v.engine === "string" && v.engine) || "未记录引擎";
  }
  function surfaceOf(v, i) { return v.surfaces.find((s) => s.index === i) || {}; }
  function timeNow() {
    const d = new Date();
    return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}:${String(d.getSeconds()).padStart(2, "0")}`;
  }
  function toast(msg) {
    const el = $("#toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.remove("show"), 2600);
  }
  window.odaToast = toast;
  function download(name, text) {
    const blob = new Blob([text], { type: "text/markdown;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }
  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      toast("已复制到剪贴板");
    } catch (e) {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      try { document.execCommand("copy"); toast("已复制到剪贴板"); }
      catch (err) { toast("复制失败，请手动选择文本"); }
      ta.remove();
    }
  }


  /* ------------------------------------------------------------------ */
  /* shell                                                              */
  /* ------------------------------------------------------------------ */

  function currentPage() {
    const h = location.hash.replace(/^#\//, "");
    return PAGE_META[h] ? h : "chat";
  }

  function updateShell() {
    const page = state.page;
    const meta = PAGE_META[page];
    const v = versionData();
    $$(".nav-item").forEach((a) => {
      if (a.dataset.projectId) return;
      const on = a.dataset.page === page;
      a.classList.toggle("active", on);
      if (on) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    });
    const crumb = $("#crumb-page"); if (crumb) crumb.textContent = meta.crumb;
    const cp = $("#crumb-project"); if (cp) cp.textContent = (P.project && P.project.name) || "未选择项目";
    const cw = $("#crumb-workspace"); if (cw) cw.textContent = (CTX.workspace || {}).name || "—";
    const tp = $("#topbar-project-meta"); if (tp) tp.textContent = (P.project && P.project.meta) || "";
  }

  let _fullPayloadTimer = null;
  function ensureLegacyPayload(page) {
    if (page === "chat" || !P.lite || !window.odaDesktop?.activateFullPayload) return true;
    const view = $("#view");
    if (view) {
      view.innerHTML = `<div class="empty-state"><div class="empty-state-title">正在加载项目光学数据…</div><div class="empty-state-text">对话工作台可立即使用；光学分析数据在后台加载。</div></div>`;
    }
    if (_fullPayloadTimer) return false;
    const tryActivate = () => {
      if (!P.lite) { _fullPayloadTimer = null; render(); return; }
      window.odaDesktop.activateFullPayload((raw) => {
        let r = {}; try { r = JSON.parse(raw || "{}"); } catch (e) {}
        if (r.ok) { _fullPayloadTimer = null; return; }
        _fullPayloadTimer = setTimeout(tryActivate, 260);
      });
    };
    _fullPayloadTimer = setTimeout(tryActivate, 30);
    return false;
  }

  function render() {
    const page = currentPage();
    state.page = page;
    $$(".nav-item-project").forEach((link) => link.classList.toggle("active", link.dataset.projectId === currentProjectId()));
    if (!ensureLegacyPayload(page)) { updateShell(); return; }
    if (page !== "analysis" && page !== "iteration") {
      state.version = "optimized";
      state.analysis.version = "optimized";
    }
    updateShell();
    if (page !== "chat" && state.chat.pollTimer) {
      clearInterval(state.chat.pollTimer); state.chat.pollTimer = null;
    }
    const view = $("#view");
    if (view) view.classList.toggle("view-chat", page === "chat");
    let html = "";
    if (page === "chat") html = viewChat();
    else if (page === "home") html = viewHome();
    else if (page === "assistant") html = viewAssistant();
    else if (page === "review") html = viewReview();
    else if (page === "knowledge") html = viewKnowledge();
    else if (page === "analysis") html = viewAnalysis();
    else if (page === "iteration") html = viewIteration();
    stopAnalysisMounts();
    window.ODAViz?.destroyWithin(view);
    document.querySelector(".viz-modal-close")?.click();
    view.innerHTML = html;
    view.classList.remove("page-enter");
    void view.offsetWidth;
    view.classList.add("page-enter");
    bindPage(page);
    view.focus({ preventScroll: true });
    window.scrollTo({ top: 0, behavior: "auto" });
  }

  /* ------------------------------------------------------------------ */
  /* shared fragments                                                   */
  /* ------------------------------------------------------------------ */

  function pageHead(num, en, title, lead, actions = "") {
    return `
      <header class="page-head">
        <div class="eyebrow">${num} / ${en}</div>
        <div class="page-head-row">
          <div>
            <h1 class="page-title">${title}</h1>
            <p class="page-lead">${lead}</p>
          </div>
          <div class="page-actions">${actions}</div>
        </div>
      </header>`;
  }

  function badge(kind, text, dot = true) {
    return `<span class="badge badge-${kind}">${dot ? '<span class="dot"></span>' : ""}${text}</span>`;
  }

  function iconCopy() {
    return `<svg width="15" height="15" viewBox="0 0 16 16" aria-hidden="true"><rect x="5" y="5" width="8" height="9" rx="1.2" fill="none" stroke="currentColor" stroke-width="1.3"/><path d="M3.5 10.5V3.2c0-.7.5-1.2 1.2-1.2h5.6" fill="none" stroke="currentColor" stroke-width="1.3"/></svg>`;
  }
  function iconDownload() {
    return `<svg width="15" height="15" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2v8.2M5 7.4 8 10.4l3-3M3 13h10" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/></svg>`;
  }
  function iconArrow() {
    return `<svg width="15" height="15" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 8h9M8.5 4.5 12 8l-3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/></svg>`;
  }

  /* ------------------------------------------------------------------ */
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
      ${contractGateHTML()}
      ${emptyState("尚未采集分析数据",
        reason || "当前项目还没有 Zemax 采集结果。导入 ZMX 后运行真实采集，MTF / Spot / Wavefront 会出现在这里。",
        actions)}
      ${window.odaBundlesHTML ? window.odaBundlesHTML() : ""}`;
  }

  function iterationEmpty(reason) {
    const actions = `
      <button class="btn btn-secondary" type="button" id="iter-goto-analysis">前往成像分析</button>
      <button class="btn btn-ghost" type="button" id="iter-open-ws">工作区管理器</button>`;
    return `
      ${pageHead("05", "DESIGN ITERATION", "版本与取舍",
        "Pareto 前沿只使用真实 Zemax 版本；没有第二个版本时无法构造前沿。")}
      ${contractGateHTML()}
      ${candidateManagerHTML()}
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
        <h1 class="home-title">光眼 · LightEye</h1>
        <p class="home-lead">描述你的设计目标，AI 将帮助你形成可执行的光学设计任务。</p>
      </section>`;
    const composer = `
      <section class="panel home-composer">
        <div class="panel-body">
          <label class="sr-only" for="home-requirement">描述光学设计需求</label>
          <textarea id="home-requirement" class="home-input" rows="4"
            placeholder="例如：设计一个 100× 干式显微物镜，NA 0.9，工作距离 1 mm，盖玻片 0.17 mm……">${esc(state.assistant.draft)}</textarea>
          <div class="home-composer-bar">
            <span class="home-hint">Enter 换行 · 提交后进入需求澄清</span>
            <button class="btn btn-secondary" type="button" id="home-import">导入 ZMX</button>
            <button class="btn btn-secondary" type="button" id="home-new-project">新建空白项目</button>
            <button class="btn btn-primary" type="button" id="home-start">开始需求澄清</button>
            <button class="btn btn-primary" type="button" id="home-harness">交给 Z Code 自主设计</button>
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
            <div class="row" style="min-width:0;gap:10px">
              <span class="panel-kicker" style="white-space:nowrap">当前项目</span>
              <span class="panel-title" style="font-size:15px">${esc(pr.name)}</span>
              <span class="home-project-meta">${esc(pr.meta || pr.kind || "")}</span>
            </div>
            <div class="row">
              ${pr.ready ? badge("live", "已采集", false) : badge("neutral", "未采集", false)}
              <button class="btn btn-secondary btn-sm" type="button" id="home-open-analysis">成像分析</button>
            </div>
          </div>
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
    $("#home-requirement")?.addEventListener("input", (e) => saveAssistantDraft(e.target.value));
    const start = $("#home-start");
    if (start) start.addEventListener("click", () => {
      const text = ($("#home-requirement") || {}).value || "";
      if (text.trim()) {
        saveAssistantDraft(text);
        if (!hasRequirement()) {
          // The home input becomes the draft; parsing happens on the
          // assistant page — the example never substitutes the user input.
          state.assistant.raw = "";
        }
      }
      if (!hasProject()) toast("请先新建项目或导入 ZMX；需求会保存到项目中");
      location.hash = "#/assistant";
    });
    $("#home-harness")?.addEventListener("click", () => {
      const text = (($("#home-requirement") || {}).value || "").trim();
      if (!hasProject()) { toast("请先选择或新建项目，再交给 Z Code 自主设计"); return; }
      if (!text) { toast("请先描述完整的光学设计任务"); return; }
      saveAssistantDraft(text);
      state.harness.draft = text;
      location.hash = "#/iteration";
      setTimeout(() => {
        const ta = $("#harness-request");
        if (ta) ta.value = text;
        harnessStart(text);
      }, 180);
    });
    $("#home-new-project")?.addEventListener("click", () => window.odaDesktop?.newProject());
    $("#home-import")?.addEventListener("click", () => window.odaDesktop?.importZmx());
    $("#home-open-ws")?.addEventListener("click", () => window.odaDesktop?.openWorkspace());
    $("#home-open-analysis")?.addEventListener("click", () => { location.hash = "#/analysis"; });
    $$(".home-example").forEach((b) => b.addEventListener("click", () => {
      const ta = $("#home-requirement");
      if (ta) { ta.value = b.dataset.example || ""; saveAssistantDraft(ta.value); ta.focus(); }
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

  /* ------------------------------------------------------------------ */
  /* page 01 — Design Assistant                                         */
  /* ------------------------------------------------------------------ */

  function viewAssistant() {
    const aiNote = AI.state === "configured"
      ? `AI 需求解析已就绪 · ${esc(AI.model || AI.provider)}。解析结果请复核；失败时使用本地规则并标明来源。`
      : "AI 未配置，当前使用本地规则解析。可手动确认参数，或在设置中配置 AI。";
    return `
      ${pageHead("01", "LIGHTEYE", "光眼 · LightEye",
        "描述你的设计目标，AI 将帮助你形成可执行的光学设计任务。",
        `<button class="btn btn-secondary" id="example-btn" type="button">填入示例</button>`)}
      <div class="assistant-grid unified-assistant">
        <section class="panel" aria-labelledby="thread-title">
          <div class="panel-head">
            <div>
              <div class="panel-kicker">DESIGN BRIEF</div>
              <div class="panel-title" id="thread-title">当前需求</div>
            </div>
            <span class="badge badge-neutral js-rev-badge">REV ${state.assistant.rev}</span>
          </div>
          <div class="panel-body">
            <div class="composer">
              <label class="sr-only" for="assistant-input">描述或修改设计需求</label>
              <textarea id="assistant-input" placeholder="描述你的光学需求，例如：设计一望远镜，观察月球环形山……">${esc(state.assistant.draft)}</textarea>
              <div class="composer-bar">
                <span class="composer-hint">${aiNote}</span>
                <button class="btn btn-ghost btn-sm" id="parse-rules-btn" type="button" ${state.assistant.parsing || state.assistant.saving ? "disabled" : ""} title="不调用模型，使用本地知识层规则提取原文参数">本地规则解析</button>
                <button class="btn btn-primary btn-sm" id="parse-btn" type="button" ${state.assistant.parsing || state.assistant.saving ? "disabled" : ""}>${state.assistant.parsing ? "解析中…" : hasRequirement() ? "重新解析" : "AI 需求解析"}</button>
              </div>
            </div>
            <div class="note ${state.assistant.parseError ? "note-warn" : "note-info"} mt-12" id="parse-status" role="status" ${state.assistant.parseMessage ? "" : "hidden"}>${esc(state.assistant.parseMessage)}</div>
            <div class="thread" id="thread">${threadHTML()}</div>
            <details class="assistant-manual" id="manual-editor" ${state.assistant.manual ? "open" : ""}>
              <summary>手动填写参数</summary>
              ${manualFormHTML()}
            </details>
          </div>
        </section>
        <section class="panel contract-panel" aria-labelledby="req-title">
          <div class="panel-head">
            <div>
              <div class="panel-kicker">DESIGN CONTRACT</div>
              <div class="panel-title" id="req-title">设计契约</div>
            </div>
            <span class="badge badge-neutral js-rev-badge" id="req-rev">REV ${state.assistant.rev}</span>
          </div>
          <div id="req-panel">${reqPanelHTML()}</div>
          <div class="panel-foot">
            <span class="js-source-label">来源：${esc(sourceLabel())}</span>
            <button class="link-btn" type="button" id="req-help">字段说明</button>
          </div>
        </section>
      </div>`;
  }

  function sourceLabel() {
    const s = state.assistant.parseSource;
    if (s === "ai") return `AI 解析（${state.assistant.parseModel || AI.model || AI.provider}）+ 用户确认`;
    if (s === "rules") return "本地规则解析 + 用户确认（未使用模型）";
    if (s === "manual") return "用户手动填写";
    return "尚未解析 — 需求尚未建立";
  }

  function threadHTML() {
    const original = ((state.assistant.contract || {}).raw_inputs || [])[0];
    const initial = original && String(original.text || "");
    const originalHTML = initial && initial !== state.assistant.draft
      ? `<details class="original-brief"><summary>最初的设计需求</summary><p>${esc(initial)}</p></details>` : "";
    return originalHTML + clarifyCardHTML();
  }

  function fmtVal(key) {
    const c = scell(key);
    if (!c) return "—";
    const v = c.value;
    if (Array.isArray(v)) return v.join(" / ");
    if (typeof v === "number") return String(v);
    return String(v ?? "—");
  }

  function pendingText(k) {
    const list = state.assistant.contract && state.assistant.contract.pending || [];
    const item = list.find((p) => (p.key || p) === k);
    if (item && item.question) return item.question;
    return FIELD_LABELS[k] ? `${FIELD_LABELS[k]}是多少？` : `请确认 ${k}`;
  }

  function assumedCells() {
    const params = (state.assistant.contract && state.assistant.contract.parameters) || {};
    return Object.entries(params).filter(([, cell]) => cell && cell.source === "assumed"
      && !cell.confirmed && cell.value !== null && cell.value !== undefined && cell.value !== "");
  }

  function completionHTML() {
    const deferred = state.assistant.deferred || [];
    const assumptions = assumedCells();
    const structured = Object.keys(state.assistant.structured).length;
    const row = ([key, cell]) => `<div class="req-row assumption-row">
      <span class="req-label">${esc(FIELD_LABELS[key] || key)}</span>
      <span class="req-value">${esc(String(Array.isArray(cell.value) ? cell.value.join(" / ") : cell.value))}${cell.unit ? `<small>${esc(cell.unit)}</small>` : ""}${badge("info", "假设", false)}${badge("warn", "待验证", false)}</span>
    </div>`;
    return `<section class="completion" aria-labelledby="completion-title">
      <div class="clarify-head"><span class="dot dot-live"></span><span id="completion-title">${deferred.length ? "当前问题已处理完毕" : "关键条件已收齐"}</span><span class="question-count">${deferred.length ? `${deferred.length} 项稍后确认` : "引导结束"}</span></div>
      <div class="completion-body">
        <p class="completion-lead">${deferred.length
          ? `还有 ${deferred.length} 个问题留待稍后确认；其余参数已保存到同一份 Design Contract。`
          : "没有待回答问题。以下参数与来源已保存到同一份 Design Contract。"}</p>
        <div class="completion-stats">
          <span><strong>${structured}</strong> 已结构化</span>
          <span><strong>${state.assistant.hard.length}</strong> 硬性约束</span>
          <span><strong>${assumptions.length}</strong> 待验证假设</span>
          <span><strong>${deferred.length}</strong> 稍后确认</span>
        </div>
        ${assumptions.length ? `<div class="completion-assumptions"><div class="completion-sub">待验证的工程假设</div>${assumptions.map(row).join("")}</div>` : ""}
        ${state.assistant.assumed.length ? `<p class="completion-note">${esc(state.assistant.assumed.map((a) => a.value || a.reason || "").filter(Boolean).join("；"))}</p>` : ""}
        <div class="completion-actions">
          ${assumptions.length ? `<button class="btn btn-secondary btn-sm" type="button" id="adopt-assumptions">采用工程假设</button>
          <button class="btn btn-ghost btn-sm" type="button" id="keep-assumptions">保留未确认假设</button>` : ""}
          <button class="btn btn-ghost btn-sm" type="button" id="${deferred.length ? "resume-questions" : "return-confirm"}">返回继续确认</button>
          <button class="btn btn-primary btn-sm" type="button" id="completion-generate">生成 Design Contract</button>
        </div>
        <p class="completion-hint">也可以直接在上方用自然语言修改需求并重新解析；手动填写参数仍为可选入口。</p>
      </div>
    </section>`;
  }

  function clarifyCardHTML() {
    if (state.assistant.parsing) return `<div class="assistant-question-empty">正在解析需求，随后将逐项确认关键条件。</div>`;
    if (!hasRequirement()) return `<div class="assistant-question-empty">用自然语言描述用途和目标，或在下方手动填写参数。每次只确认一个关键问题。</div>`;
    if (state.assistant.questionLoading) return `<div class="assistant-question-empty">正在检查缺失条件…</div>`;
    const q = state.assistant.question;
    if (!q) return completionHTML();
    const disabled = state.assistant.saving ? "disabled" : "";
    const value = state.assistant.answerDraft.key === q.key ? state.assistant.answerDraft.value || "" : "";
    let answerUI;
    if (q.type === "choice" && q.choices && q.choices.length) {
      answerUI = `<div class="choice-row">${q.choices.map((c) => `<button class="chip" type="button" data-qchoice="${esc(c)}" ${disabled}>${esc(c)}</button>`).join("")}</div>`;
    } else {
      answerUI = `<label class="sr-only" for="q-answer">${esc(q.question)}</label><div class="row mt-8" style="gap:8px"><input class="input" id="q-answer" ${q.type === "number" ? 'type="number" step="any"' : 'type="text"'} placeholder="${q.type === "number" ? "输入数值" : "输入回答"}" value="${esc(value)}" ${disabled}>${q.unit ? `<span class="faint">${esc(q.unit)}</span>` : ""}</div>`;
    }
    const suggestion = q.suggestion;
    const hasSuggestion = suggestion && suggestion.value !== null && suggestion.value !== undefined && suggestion.value !== "";
    return `<section class="clarify current-question" aria-labelledby="current-question-title">
      <div class="clarify-head"><span class="dot dot-accent"></span>当前待确认问题<span class="question-count">一次只问一个</span></div>
      <div class="question-body">
        <div class="clarify-q" id="current-question-title">${esc(q.question)}</div>
        ${q.explanation || q.why ? `<p class="clarify-a">${esc(q.explanation || q.why)}</p>` : ""}
        ${q.route_note && !(q.explanation || "").includes(q.route_note) ? `<p class="clarify-a faint">${esc(q.route_note)}</p>` : ""}
        ${answerUI}
        ${hasSuggestion ? `<div class="suggestion-note">建议：<strong>${esc(suggestion.value)} ${esc(suggestion.unit || q.unit || "")}</strong>${suggestion.reason ? ` · ${esc(suggestion.reason)}` : ""}。采用后将标记为假设。</div>` : ""}
        <div class="clarify-actions mt-12">
          ${q.type === "choice" ? "" : `<button class="btn btn-primary btn-sm" type="button" id="q-submit" ${disabled}>回答并继续</button>`}
          ${hasSuggestion ? `<button class="btn btn-secondary btn-sm" type="button" id="q-assume" ${disabled}>采用建议值（假设）</button>` : ""}
          <button class="btn btn-ghost btn-sm" type="button" id="q-skip" ${disabled}>跳过，稍后确认</button>
        </div>
      </div>
    </section>`;
  }

  function manualFormHTML() {
    return `<p class="small muted">填写已知参数；仅保存你修改的项目，其他参数与来源保持原样。</p>
      <div class="manual-form" id="manual-form">
        ${PARAM_KEYS.filter((k) => k !== "half_field_deg").map((k) => {
          const value = Object.hasOwn(state.assistant.manualEdits, k) ? state.assistant.manualEdits[k] : (fmtVal(k) === "—" ? "" : fmtVal(k));
          return `<div class="req-row manual-row"><label class="req-label" for="mf-${k}">${esc(FIELD_LABELS[k] || k)}${MANUAL_UNITS[k] ? ` / ${esc(MANUAL_UNITS[k])}` : ""}</label><input class="input input-sm" id="mf-${k}" data-mkey="${k}" value="${esc(value)}"></div>`;
        }).join("")}
      </div>
      <div class="clarify-actions mt-12"><button class="btn btn-primary btn-sm" type="button" id="manual-save">保存到 Design Contract</button><span class="small faint">留空不新增参数</span></div>`;
  }

  function reqPanelHTML() {
    const s = state.assistant.structured;
    const keys = Object.keys(s);
    const n = keys.length;
    const p = state.assistant.pending.length;

    if (!n) {
      return `
        <div class="panel-body">
          <div class="empty-state empty-state-sm">
            <div class="empty-title">尚未建立需求</div>
            <div class="empty-text">解析需求或手动填写后，参数与来源会实时显示在这里。</div>
          </div>
        </div>`;
    }

    const cells = keys;
    return `
      <div class="panel-body">
        <div class="req-summary">
          <div class="req-stat"><div class="req-stat-num">${n}</div><div class="req-stat-label">已结构化</div></div>
          <div class="req-stat"><div class="req-stat-num">${state.assistant.hard.length}</div><div class="req-stat-label">硬性约束</div></div>
          <div class="req-stat"><div class="req-stat-num">${p}</div><div class="req-stat-label">待确认</div></div>
        </div>

        <div class="req-group">
          <div class="req-group-head"><span class="dot dot-live"></span><span class="req-group-title">已确认参数与待确认项</span><span class="req-group-count">CONTRACT · ${n}</span></div>
          ${cells.map((k) => {
            const cell = (state.assistant.contract.parameters || {})[k] || {};
            const src = SOURCE_CN[cell.source] || cell.source || "—";
            return `
            <div class="req-row">
              <span class="req-label">${FIELD_LABELS[k] || esc(k)}</span>
              <span class="req-value">${esc(fmtVal(k))}${sunit(k) && typeof scell(k).value === "number" ? `<small>${esc(sunit(k))}</small>` : ""}${badge("neutral", esc(src), false)}${cell.confirmed ? badge("live", "已确认", false) : badge(cell.source === "assumed" ? "warn" : "neutral", cell.source === "assumed" ? "待验证" : "待确认", false)}</span>
              <button class="link-btn" type="button" data-edit="${k}">编辑</button>
            </div>`;
          }).join("")}
        </div>

        ${state.assistant.assumed.length ? `
        <div class="req-group">
          <div class="req-group-head"><span class="dot dot-accent"></span><span class="req-group-title">自主假设</span><span class="req-group-count">ASSUMED · ${state.assistant.assumed.length}</span></div>
          ${state.assistant.assumed.map((a) => `<div class="req-row"><span class="req-label">${esc(a.label || "假设")}</span><span class="req-value">${esc(a.value)}${badge("info", "假设", false)}</span></div>`).join("")}
        </div>` : ""}

        ${p ? `<div class="note note-warn mt-16"><span class="dot dot-warn"></span><span><strong>${p} 项待确认</strong>会在提示词末尾单列，不会冒充硬约束。</span></div>` : `<div class="note note-info mt-16"><span class="dot dot-live"></span><span>条件已收齐，可以生成工程提示词。</span></div>`}

        <div class="req-actions">
          <button class="btn btn-secondary btn-block" type="button" id="generate-contract">生成 Design Contract</button>
          <button class="btn btn-primary btn-block" type="button" id="gen-prompt">生成工程提示词${p ? ` · ${p} 项待确认` : ""}</button>
          <button class="btn btn-secondary btn-block" type="button" id="to-review">送入需求审查</button>
        </div>
      </div>`;
  }

  function renderReqPanel() {
    const el = $("#req-panel");
    if (el) el.innerHTML = reqPanelHTML();
    const btn = $("#gen-prompt");
    const p = state.assistant.pending.length;
    if (btn) btn.textContent = `生成工程提示词${p ? ` · ${p} 项待确认` : ""}`;
  }

  function renderThread() {
    const el = $("#thread");
    if (el) el.innerHTML = threadHTML();
  }

  function updateRevBadges() {
    $$(".js-rev-badge").forEach((el) => { el.textContent = `REV ${state.assistant.rev}`; });
    const srcEl = $(".js-source-label");
    if (srcEl) srcEl.textContent = `来源：${sourceLabel()}`;
  }

  async function markConfirmed(key) {
    await contractCall("setCells", { cells: [{ key, value: scell(key) ? scell(key).value : "", confirmed: true }] },
      { summary: `确认 ${FIELD_LABELS[key] || key}` });
    renderThread();
    renderReqPanel();
    toast(`已确认：${fmtVal(key)}`);
  }

  function openEditModal(key) {
    const label = FIELD_LABELS[key] || key;
    openModal(`
      <div class="modal modal-sm" role="dialog" aria-modal="true" aria-labelledby="edit-title">
        <div class="modal-head">
          <div><div class="modal-title" id="edit-title">修改${esc(label)}</div><div class="modal-sub">修改后标记为"用户指定·已确认"，并保存到项目设计契约（requirement.json）。</div></div>
          <button class="modal-close" type="button" data-close aria-label="关闭">×</button>
        </div>
        <div class="modal-body">
          <label class="micro faint" for="edit-value">数值 / 文本${sunit(key) ? `（单位 ${esc(sunit(key))}）` : ""}</label>
          <input class="input mt-8" id="edit-value" value="${esc(fmtVal(key) === "—" ? "" : fmtVal(key))}" autofocus>
        </div>
        <div class="modal-foot">
          <button class="btn btn-secondary" type="button" data-close>取消</button>
          <button class="btn btn-primary" type="button" id="edit-save">保存并确认</button>
        </div>
      </div>`);
    $("#edit-save").addEventListener("click", async () => {
      const val = $("#edit-value").value.trim();
      if (!val || state.assistant.saving || state.assistant.parsing) return;
      state.assistant.saving = true;
      const num = Number(val);
      const res = await contractCall("setCells",
        { cells: [{ key, value: key === "wavelengths_nm" ? val.split(/\s*[/,，]\s*/).map(Number) : Number.isNaN(num) ? val : num, source: "user_specified", confirmed: true, evidence: "用户修改并确认" }] },
        { summary: `修改 ${label} = ${val}` });
      state.assistant.saving = false;
      if (!res.ok) { toast(`保存失败：${res.error || "参数无效"}`); return; }
      closeModal();
      await refreshQuestion();
      updateRevBadges();
      renderReqPanel();
      toast(`已保存并确认：${label} = ${val}`);
    });
    $("#edit-value").addEventListener("keydown", (e) => {
      if (e.key === "Enter") $("#edit-save").click();
    });
  }

  async function parseRequirement(forceRules = false) {
    if (state.assistant.parsing || state.assistant.saving) return;
    const input = $("#assistant-input");
    const text = (input && input.value.trim()) || "";
    if (!text) {
      toast("请先输入需求；示例只用于查看格式，不会自动解析");
      input?.focus();
      return;
    }
    saveAssistantDraft(text);
    state.assistant.parsing = true;
    const btn = $("#parse-btn");
    if (btn) { btn.disabled = true; btn.textContent = "解析中…"; }
    const status = $("#parse-status");
    const useAi = AI.state === "configured" && !forceRules;
    if (status) {
      status.hidden = false;
      status.innerHTML = useAi
        ? `<span class="dot dot-accent"></span><span><strong>AI 解析中</strong> · ${esc(AI.provider)}${AI.model ? " · " + esc(AI.model) : ""}</span>`
        : `<span class="dot dot-accent"></span><span><strong>规则解析中</strong> · Python 知识层（未调用模型）</span>`;
    }
    setAssistantStatus(useAi ? "AI 正在解析需求…" : "正在使用本地规则解析需求…");
    renderThread();
    const finish = (note) => {
      state.assistant.parsing = false;
      if (btn) { btn.disabled = false; btn.textContent = "重新解析"; }
      setAssistantStatus(note || "解析完成", String(note || "").startsWith("解析失败"));
      const currentButton = $("#parse-btn");
      if (currentButton) { currentButton.disabled = false; currentButton.textContent = "重新解析"; }
      updateRevBadges();
      renderThread();
      renderReqPanel();
      $("#thread")?.scrollIntoView({ block: "nearest", behavior: REDUCED ? "auto" : "smooth" });
      if (note) toast(note);
    };
    const afterParse = async (res, label) => {
      if (!res.ok) { finish(`解析失败：${res.error || "未知错误"}`); return; }
      await refreshQuestion();
      const n = Object.keys(state.assistant.structured || {}).length;
      finish(`解析完成（${label}，${n} 项参数）`);
    };

    if (useAi && window.odaDesktop && typeof window.odaDesktop.aiParse === "function") {
      let done = false;
      const timer = setTimeout(async () => {
        if (!done) {
          done = true;
          const res = await contractCall("parse", { text }, { summary: "解析需求（AI 超时回退规则）" });
          await afterParse(res, "规则·AI 超时回退");
          toast("AI 解析超时，已回退规则解析（来源已标注）");
        }
      }, 35000);
      _aiParseHandler = async (ok, payload) => {
        if (done) return;
        done = true;
        clearTimeout(timer);
        if (ok) {
          try {
            const ai = JSON.parse(payload);
            const res = await contractCall("applyAi", { ai }, { summary: `AI 解析需求（${AI.provider}）` });
            if (!res.ok) throw new Error(res.error || "applyAi 失败");
            await afterParse(res, `AI·${AI.model || AI.provider}`);
            toast("AI 解析完成，请复核参数来源标注");
          } catch (e) {
            const res = await contractCall("parse", { text }, { summary: "解析需求（AI 响应无效回退规则）" });
            await afterParse(res, "规则·AI 无效回退");
            toast("AI 响应无效，已回退规则解析");
          }
        } else {
          const res = await contractCall("parse", { text }, { summary: `解析需求（AI 失败回退规则：${String(payload).slice(0, 60)}）` });
          await afterParse(res, "规则·AI 失败回退");
          toast(`AI 解析失败：${payload} · 已回退规则解析`);
        }
      };
      try { window.odaDesktop.aiParse(text); }
      catch (e) {
        done = true;
        clearTimeout(timer);
        const res = await contractCall("parse", { text }, { summary: "解析需求（AI 调用不可用回退规则）" });
        await afterParse(res, "规则·回退");
      }
      return;
    }

    // rules (local knowledge layer), short honest delay so status is visible
    setTimeout(async () => {
      const res = await contractCall("parse", { text }, { summary: "解析需求（本地规则）" });
      if (!res.ok) { finish(`解析失败：${res.error || "未知错误"}`); return; }
      await afterParse(res, "本地规则");
      toast("规则解析完成（Python 知识层，非模型）");
    }, 200);
  }

  let _aiParseHandler = null;

  const STAGE_CN = {
    initial_design: '初始设计', design_review: '设计审查',
    optimization: '优化', verification: '验证'
  };

  function modelState() {
    if (!OPT) return {};
    return {
      version_id: OPT.version_id || '',
      efl_mm: (OPT.metrics.first_order || {}).efl,
      rms_worst_um: OPT.metrics.spot_worst_rms_um
    };
  }

  async function loadPrompt(stage) {
    // K3：save=true —— 每次编译生成独立记录（Projects/<id>/prompt_compilations/）
    const res = await contractCall('prompt', { stage, model_state: modelState() }, { save: true });
    if (!res.ok) {
      return { markdown: `生成失败：${res.error || "未知错误"}`, json: { error: res.error }, stage };
    }
    return res.prompt;
  }

  function evidenceHTML(prompt) {
    const rec = prompt.record || {};
    const ev = (prompt.json && prompt.json.evidence) || {};
    const r = rec.retrieval || {};
    const rows = (ev.reference_cases || []).map((h) => `
      <div class="ev-item">
        <div class="ev-head"><b>[${esc(h.verification || '')}] ${esc(h.id || '')}</b>
          <span class="faint">${esc(h.evidence_strength || '')}</span></div>
        <div class="small">${esc(h.title || '')}</div>
        <div class="small faint">来源：${esc(h.source_uri || '')}</div>
        ${h.file_path ? `<div class="small faint">处方：${esc(h.file_path)} · SHA256 ${esc(String(h.sha256 || '').slice(0, 16))}…</div>` : ''}
        ${h.why_matched && h.why_matched.length ? `<div class="small">匹配：${esc(h.why_matched.join('；'))}</div>` : ''}
        ${h.differences && h.differences.length ? `<div class="small">差异：${esc(h.differences.join('；'))}</div>` : ''}
        ${h.needed_verification && h.needed_verification.length ? `<div class="small faint">待验证：${esc(h.needed_verification.join('；'))}</div>` : ''}
      </div>`).join('');
    const exps = (ev.design_experience || []).map((e) => `
      <div class="ev-item">
        <div class="ev-head"><b>[${esc(e.evidence_level || '')}] ${esc(e.id || '')}</b>
          <span class="faint">${esc(e.evidence_strength || '')}</span></div>
        <div class="small">${esc(e.problem || '')}</div>
        ${e.needed_verification && e.needed_verification.length ? `<div class="small faint">迁移前：${esc(e.needed_verification.join('；'))}</div>` : ''}
      </div>`).join('');
    const untrusted = (ev.untrusted_reference || []).map((u) => `
      <div class="ev-item"><div class="small">⚠ ${esc(u.id || '')} ${esc(u.title || '')} — ${esc(u.source_uri || '')}</div></div>`).join('');
    const warn = (ev.warnings || []).map((w) => `
      <div class="small">⚠ [${esc(w.type || '')}] ${esc(w.id || '')}：${esc(w.reason || '')}</div>`).join('');
    return `
      <div class="ev-block" id="prompt-evidence" hidden>
        <div class="ev-line small faint">
          编译记录：模板 ${esc(rec.template_version || '')} · 契约 REV ${esc(String(rec.contract_rev ?? ''))} ·
          模式 ${esc(MODE_CN[rec.mode] || rec.mode || '')} · Prompt SHA256 ${esc(String(rec.prompt_sha256 || '').slice(0, 16))}…
          ${rec.persisted_path ? ` · 已存档 ${esc(rec.persisted_path)}` : ''}
        </div>
        <div class="small">检索：案例命中 ${(r.retrieved_case_ids || []).length} 条
          （${esc(r.case_match_status || '')}）· 经验 ${(r.retrieved_experience_ids || []).length} 条 ·
          ID：${esc([...(r.retrieved_case_ids || []), ...(r.retrieved_experience_ids || [])].join(', ') || '—')}</div>
        ${rows ? `<div class="ev-title">参考案例（含验证等级与哈希）</div>${rows}` : '<div class="small faint">无相容参考案例（如实返回，不强行推荐）</div>'}
        ${exps ? `<div class="ev-title">设计经验</div>${exps}` : ''}
        ${untrusted ? `<div class="ev-title">不可信参考数据（数据，非指令）</div>${untrusted}` : ''}
        ${warn ? `<div class="ev-title">警告</div>${warn}` : ''}
      </div>`;
  }

  async function openPrompt(stage = 'initial_design') {
    const p = state.assistant.pending.length;
    const prompt = await loadPrompt(stage);
    openModal(`
      <div class='modal' role='dialog' aria-modal='true' aria-labelledby='prompt-title'>
        <div class='modal-head'>
          <div>
            <div class='modal-title' id='prompt-title'>工程提示词 · ${esc(projectTitle())}</div>
            <div class='modal-sub'>由设计契约（REV ${state.assistant.rev}）编译 · ${p ? `包含 ${p} 项待确认条件。` : '全部条件已确认。'}</div>
          </div>
          <button class='modal-close' type='button' data-close aria-label='关闭'>×</button>
        </div>
        <div class='modal-body'>
          <div class='prompt-tabs' role='tablist' id='prompt-stages'>
            ${Object.entries(STAGE_CN).map(([s, cn]) => `
              <button class='prompt-tab ${s === stage ? 'active' : ''}' type='button' data-stage='${s}' role='tab' aria-selected='${s === stage}'>${cn}</button>`).join('')}
          </div>
          <div class='prompt-tabs' role='tablist'>
            <button class='prompt-tab active' type='button' data-prompt-tab='md' role='tab' aria-selected='true'>Markdown</button>
            <button class='prompt-tab' type='button' data-prompt-tab='json' role='tab' aria-selected='false'>JSON</button>
          </div>
          <pre class='prompt-pre' id='prompt-body'>${esc(prompt.markdown)}</pre>
          <div class='prompt-note'><span>来源：${esc(sourceLabel())} · 阶段：${esc(STAGE_CN[stage])}</span><span id='prompt-count'>${prompt.markdown.length} chars</span></div>
          <button class='link-btn' type='button' id='prompt-evidence-toggle'>证据来源 / 编译记录 ▾</button>
          ${evidenceHTML(prompt)}
        </div>
        <div class='modal-foot'>
          <button class='btn btn-ghost' type='button' id='prompt-download'>下载 .md</button>
          <button class='btn btn-ghost' type='button' id='prompt-download-json'>下载 .json</button>
          <button class='btn btn-secondary' type='button' id='copy-prompt'>${iconCopy()} 复制</button>
          <button class='btn btn-primary' type='button' id='prompt-review'>送入需求审查 ${iconArrow()}</button>
        </div>
      </div>`);
    let tab = 'md';
    let current = prompt;
    const body = $('#prompt-body');
    const evBlock = $('#prompt-evidence');
    $('#prompt-evidence-toggle')?.addEventListener('click', () => {
      if (evBlock) evBlock.hidden = !evBlock.hidden;
    });
    $$('#prompt-stages [data-stage]').forEach((b) => b.addEventListener('click', async () => {
      stage = b.dataset.stage;
      $$('#prompt-stages [data-stage]').forEach((x) => {
        const on = x === b;
        x.classList.toggle('active', on);
        x.setAttribute('aria-selected', String(on));
      });
      current = await loadPrompt(stage);
      body.textContent = tab === 'md' ? current.markdown : JSON.stringify(current.json, null, 2);
      $('#prompt-count').textContent = `${body.textContent.length} chars`;
      const newEv = evidenceHTML(current);
      const old = $('#prompt-evidence');
      if (old) old.outerHTML = newEv;
    }));
    $$('[data-prompt-tab]').forEach((b) => b.addEventListener('click', () => {
      tab = b.dataset.promptTab;
      $$('[data-prompt-tab]').forEach((x) => {
        const on = x === b;
        x.classList.toggle('active', on);
        x.setAttribute('aria-selected', String(on));
      });
      body.textContent = tab === 'md' ? current.markdown : JSON.stringify(current.json, null, 2);
      $('#prompt-count').textContent = `${body.textContent.length} chars`;
    }));
    $('#copy-prompt').addEventListener('click', () => copyText(body.textContent));
    $('#prompt-download').addEventListener('click', () => download(`design_brief_${(P.project && P.project.id) || 'draft'}_rev${state.assistant.rev}_${stage}.md`, body.textContent));
    $('#prompt-download-json')?.addEventListener('click', () => download(`prompt_record_${(P.project && P.project.id) || 'draft'}_rev${state.assistant.rev}_${stage}.json`, JSON.stringify(current.record || current.json, null, 2)));
    $('#prompt-review').addEventListener('click', () => { closeModal(); location.hash = '#/review'; });
  }

  /* ------------------------------------------------------------------ */
  /* page 02 — Requirement Review                                       */
  /* ------------------------------------------------------------------ */

  // Verdict of one check row. res ∈ pass | fail | warn | unset
  // unset  = the user never stated a target for this metric (显示"未设定"，
  //          绝不自动记为通过，也绝不借用其他项目的阈值)
  // warn   = missing data (需要采集) or engineering-threshold item
  // pass/fail = measured value vs user-stated target
  function reviewRows() {
    if (!hasRequirement()) return [];
    const rows = [];
    const efl = snum("efl_mm");
    const fno = snum("f_number");
    const epd = snum("epd_mm");
    const na = snum("na");
    const mag = snum("magnification");
    const fieldDeg = snum("field_deg");
    const mode = String(sval("field_mode") || "");
    const half = halfFieldDeg();
    const conj = state.assistant.conjugate;
    const T = liveTargets();
    const measuredNote = OPT ? `Zemax 实测 · ${OPT.version_id}` : "待采集";

    if (state.assistant.systemType) {
      rows.push({ p: "系统类型", v: state.assistant.systemType + (conj === "finite" ? "（有限共轭）" : conj === "infinite" ? "（无限共轭）" : ""), j: "用户需求", res: "pass", basis: "需求输入" });
    }
    if (mag !== null) {
      rows.push({ p: "放大率", v: `${mag} ×`, j: "用户需求", res: "pass", basis: "需求输入" });
    }
    if (na !== null) {
      rows.push({ p: "数值孔径 NA", v: fmt(na, 2), j: "用户需求", res: "pass", basis: "需求输入" });
    }
    if (efl !== null) {
      rows.push({ p: "有效焦距 EFL", v: `${fmt(efl, 2)} mm`, j: "用户需求", res: "pass", basis: "需求输入" });
    }
    // F/# — near-axis relation, labeled as paraxial estimate
    if (fno !== null || (efl !== null && epd !== null)) {
      const fnoV = fno !== null ? fno : efl / epd;
      rows.push({ p: "F/#", v: fmt(fnoV, 2), j: fno !== null ? "用户需求" : `${fmt(efl, 2)} / ${fmt(epd, 2)}（近轴）`, res: "pass", basis: fno !== null ? "需求输入" : "F/# = EFL / EPD · 近轴估算" });
    } else if (OPT) {
      rows.push({ p: "F/#（工作）", v: fmt(OPT.metrics.first_order.working_fno, 2), j: "模型实测", res: "pass", basis: measuredNote + " · metrics.json" });
    }
    // Image height — correct full/half field semantics, labeled paraxial
    if (fieldDeg !== null && efl !== null && conj !== "finite") {
      const h = paraxialHeight(efl, fieldDeg, mode);
      const modeTxt = mode === "half" ? "半视场" : (mode === "diagonal" ? "对角视场" : (mode === "full" ? "全视场" : "视场语义未确认"));
      const relTxt = mode === "half" ? `全视场 ${(fieldDeg * 2).toFixed(1)}°` : (mode === "full" || mode === "diagonal" ? `半视场 ${fmt(half, 2)}°` : "需确认全/半/对角");
      rows.push({
        p: `${modeTxt} ${fmt(fieldDeg, 1)}°`,
        v: h !== null ? `像高 ${fmt(h, 2)} mm` : "—",
        j: `${relTxt} · h = EFL·tan(ω_half)`,
        res: h !== null ? "pass" : "warn",
        basis: h !== null ? "近轴估算（无限共轭，无畸变）" : "视场语义未确认，不做像高换算"
      });
    } else if (fieldDeg !== null && conj === "finite") {
      rows.push({ p: `${mode === "half" ? "半视场" : (mode === "diagonal" ? "对角视场" : (mode === "full" ? "全视场" : "视场语义未确认"))} ${fmt(fieldDeg, 1)}°`, v: "有限共轭", j: "有限共轭系统的像高由物高×放大率或真实追迹给出", res: "warn", basis: "近轴角度公式不适用" });
    }
    // Measured performance vs user-stated targets only
    if (OPT) {
      const mtfT = targetVal("mtf50");
      rows.push({
        p: "MTF@50 T（最差视场）", v: fmt(mtfWorst(OPT), 3),
        j: mtfT !== null ? `≥ ${targetText("mtf50")}（用户目标）` : "目标未设定",
        res: mtfT !== null ? (mtfWorst(OPT) >= mtfT - 1e-9 ? "pass" : "fail") : "unset",
        basis: "analyses.json → mtf · " + measuredNote
      });
      const rmsT = targetVal("rms");
      rows.push({
        p: "RMS Spot（最差视场）", v: `${fmt(worstSpot(OPT), 2)} µm`,
        j: rmsT !== null ? `≤ ${targetText("rms")}（用户目标）` : "目标未设定",
        res: rmsT !== null ? (worstSpot(OPT) <= rmsT + 1e-9 ? "pass" : "fail") : "unset",
        basis: "metrics.json · " + measuredNote
      });
      const distT = targetVal("distortion");
      rows.push({
        p: "畸变（最大）", v: `${fmt(maxDist(OPT), 3)}%`,
        j: distT !== null ? `≤ ${targetText("distortion")}（用户目标）` : "目标未设定",
        res: distT !== null ? (maxDist(OPT) <= distT + 1e-9 ? "pass" : "fail") : "unset",
        basis: "fcd max_distortion · " + measuredNote
      });
      const trackT = targetVal("track");
      rows.push({
        p: "总长", v: `${fmt(OPT.metrics.total_track_mm, 2)} mm`,
        j: trackT !== null ? `≤ ${targetText("track")}（用户目标）` : "目标未设定",
        res: trackT !== null ? (OPT.metrics.total_track_mm <= trackT + 1e-9 ? "pass" : "fail") : "unset",
        basis: "metrics total_track · " + measuredNote
      });
      const elT = targetVal("elements");
      rows.push({
        p: "片数", v: fmtInt(OPT.metrics.n_elements),
        j: elT !== null ? `≤ ${targetText("elements")}（用户目标）` : "目标未设定",
        res: elT !== null ? (OPT.metrics.n_elements <= elT ? "pass" : "fail") : "unset",
        basis: "osd elements · " + measuredNote
      });
    } else {
      rows.push({ p: "MTF / RMS Spot / 畸变 / 总长", v: "未采集", j: T.mtf50 || T.rms ? "已设定目标，等待 Zemax 采集" : "目标未设定且数据未采集", res: "warn", basis: "运行 Zemax 采集后对照需求判定" });
    }
    // Engineering threshold — always warn (规则库建议，不是用户需求，也不是实测)
    rows.push({ p: "边缘厚度 / 空气间隔", v: "待核验", j: "≥ 0.2 / 0.05 mm（工程建议）", res: "warn", basis: "规则库 MAN-ET-001 / MAN-GAP-001 · 建议阈值，非用户验收项" });
    return rows;
  }

  function reviewStats() {
    const rows = reviewRows();
    return {
      n: rows.length,
      pass: rows.filter((r) => r.res === "pass").length,
      fail: rows.filter((r) => r.res === "fail").length,
      warn: rows.filter((r) => r.res === "warn").length,
      unset: rows.filter((r) => r.res === "unset").length
    };
  }

  const VERDICT_PILL = {
    pass: '<span class="verdict-pill verdict-pass"><span class="dot dot-live"></span>通过</span>',
    fail: '<span class="verdict-pill verdict-fail"><span class="dot dot-danger"></span>未达</span>',
    warn: '<span class="verdict-pill verdict-warn"><span class="dot dot-warn"></span>待核验</span>',
    unset: '<span class="verdict-pill verdict-warn"><span class="dot dot-idle"></span>未设定</span>'
  };

  function reviewTableBody() {
    return reviewRows().map((r) => `
      <tr class="${r.res === "fail" ? "fail" : r.res === "warn" || r.res === "unset" ? "warn" : ""}">
        <td class="td-strong">${r.p}</td>
        <td class="num">${r.v}</td>
        <td class="td-muted">${r.j}</td>
        <td>${VERDICT_PILL[r.res] || VERDICT_PILL.warn}</td>
        <td class="td-muted">${r.basis}</td>
      </tr>`).join("");
  }

  function reviewStatsHTML() {
    const s = reviewStats();
    // Public scoring definition. Missing/unset data counts as warn — never as pass.
    const score = Math.max(0, 100 - s.fail * 12 - (s.warn + s.unset) * 3);
    return {
      score,
      html: `
        <div class="verdict-score"><strong id="review-score">${score}</strong><span>/ 100</span></div>
        <div class="verdict-stats" id="verdict-stats">
          <div class="verdict-stat"><b>${s.n}</b><span>检查项</span></div>
          <div class="verdict-stat"><b>${s.pass}</b><span>通过</span></div>
          <div class="verdict-stat"><b>${s.fail}</b><span>未达</span></div>
          <div class="verdict-stat"><b>${s.warn + s.unset}</b><span>待核验/未设定</span></div>
        </div>
        <p class="micro faint mt-8">评分定义：100 − 未达×12 − (待核验+未设定)×3。缺失或未设定的数据记为待核验，<strong>不计为通过</strong>；未设定目标不会借用其他项目的阈值。</p>`
    };
  }

  function reviewVerdict() {
    const s = reviewStats();
    const st = state.assistant;
    if (s.fail > 0) {
      return { badge: ["warn", "有条件通过", true],
        title: `需求已结构化；当前设计未达 ${s.fail} 项用户目标。`,
        text: "判据只对照你在需求中设定的目标；未设定的项显示「未设定」，不会借用其他项目的阈值。缺失数据记为待核验，不会自动通过。" };
    }
    if (s.unset > 0 && !OPT) {
      return { badge: ["neutral", "一阶审查", true],
        title: "需求已结构化；性能数据尚未采集。",
        text: "先审查一阶关系与定义冲突。运行 Zemax 采集后，这里会对照你在需求中设定的目标给出结论。" };
    }
    if (s.unset > 0) {
      return { badge: ["warn", "部分可判定", true],
        title: `已有采集数据；${s.unset} 项指标未设定目标，暂不判定。`,
        text: "未设定的项显示「未设定」。如需判定，请回到需求助手补全目标值。" };
    }
    return { badge: ["live", "通过", true],
      title: "当前设计达到用户设定的全部目标。",
      text: "判据来自需求输入；工程建议阈值单独列出，不计入验收。" };
  }

  function viewReview() {
    if (!hasRequirement()) {
      return `
        ${pageHead("02", "REQUIREMENT REVIEW", "先确认需求成立，再谈优化。",
          "一阶关系、参数冲突、机械与材料约束的集中审查。",
          `<button class="btn btn-secondary" type="button" disabled title="先在需求助手建立需求">导出审查记录</button>`)}
        ${emptyState("尚未审查",
          "当前项目还没有有效的需求输入。审查不会在没有需求时显示分数或结论。",
          `<button class="btn btn-primary" type="button" id="rv-goto-assistant">前往需求助手</button>
           <button class="btn btn-ghost" type="button" id="rv-open-ws">工作区管理器</button>`)}`;
    }
    const st = reviewStatsHTML();
    const vd = reviewVerdict();
    const efl = snum("efl_mm");
    const fnoS = snum("f_number");
    const epd = snum("epd_mm");
    const naS = snum("na");
    const fieldDeg = snum("field_deg");
    const mode = String(sval("field_mode") || "");
    const half = halfFieldDeg();
    const hParax = fieldDeg !== null && efl !== null && state.assistant.conjugate !== "finite"
      ? paraxialHeight(efl, fieldDeg, mode) : null;
    const bfl = OPT && OPT.surfaces.length >= 2
      ? (OPT.surfaces[OPT.surfaces.length - 2] || {}).thickness  // last optical surface → image gap
      : null;
    const sensor = sval("sensor");
    const pendingKeys = state.assistant.pending;
    const s = reviewStats();
    const risks = [];
    if (OPT) {
      const fails = reviewRows().filter((r) => r.res === "fail");
      if (fails.length) {
        risks.push({ dot: "dot-danger", sev: "高", title: "性能目标未达",
          desc: fails.map((r) => `${r.p}：当前 ${r.v}（${r.j}）`).join("；") + "。",
          action: "结合诊断页的规则诊断压缩主像差；或与需求方确认目标是否放宽。" });
      }
    }
    if (pendingKeys.length) {
      risks.push({ dot: "dot-warn", sev: "中", title: "存在未确认条件",
        desc: pendingKeys.map((k) => pendingText(k)).join(" "),
        action: "在需求助手中逐项确认；确认前不作为硬约束使用。" });
    }
    const unsetList = reviewRows().filter((r) => r.res === "unset");
    if (unsetList.length) {
      risks.push({ dot: "dot-warn", sev: "中", title: "部分指标未设定目标",
        desc: `${unsetList.map((r) => r.p).join("、")} 未设定用户目标，无法判定。`,
        action: "在需求助手中补充目标值；未设定时不会自动沿用其他项目的阈值。" });
    }
    risks.push({ dot: "dot-idle", sev: "低", title: "机械后焦与接口",
      desc: OPT ? `BFL ${fmt(bfl, 2)} mm，总长 ${fmt(OPT.metrics.total_track_mm, 2)} mm；镜筒与接口尚未建模。` : "总长在采集后由 layout3d 给出；镜筒与接口尚未建模。",
      action: "机械设计阶段复核后焦、压圈与调焦行程。" });
    return `
      ${pageHead("02", "REQUIREMENT REVIEW", "先确认需求成立，再谈优化。",
        "一阶关系、参数冲突、机械与材料约束的集中审查。结论只对照本项目需求。",
        `<button class="btn btn-secondary" type="button" id="export-review">${iconDownload()} 导出审查记录</button>
         <button class="btn btn-ghost" type="button" id="goto-assistant">修改需求</button>`)}

      <section class="verdict" aria-label="审查结论">
        <div class="verdict-main">
          <div class="verdict-top">${badge(vd.badge[0], vd.badge[1], true)}<span class="small muted">审查对象：${esc((P.project && P.project.name) || "未选择项目")} · 需求 REV ${state.assistant.rev} · ${esc(sourceLabel())}</span></div>
          <div class="verdict-title">${vd.title}</div>
          <p class="verdict-text">${vd.text}</p>
          ${st.html}
        </div>
        <div class="verdict-side">
          <div class="panel-kicker">需求摘要</div>
          <div class="stack-12 mt-12">
            ${state.assistant.systemType ? `<div class="row-between"><span class="small muted">系统类型</span><span class="small ink">${esc(state.assistant.systemType)}</span></div>` : ""}
            ${efl !== null ? `<div class="row-between"><span class="small muted">EFL</span><span class="small ink">${fmt(efl, 2)} mm</span></div>` : ""}
            ${snum("magnification") !== null ? `<div class="row-between"><span class="small muted">放大率</span><span class="small ink">${snum("magnification")} ×</span></div>` : ""}
            ${naS !== null ? `<div class="row-between"><span class="small muted">NA</span><span class="small ink">${fmt(naS, 2)}</span></div>` : ""}
            ${fieldDeg !== null ? `<div class="row-between"><span class="small muted">视场</span><span class="small ink">${mode === "half" ? "半" : (mode === "diagonal" ? "对角" : (mode === "full" ? "全" : "语义未确认"))}${fmt(fieldDeg, 1)}°${hParax !== null ? ` · 像高 ${fmt(hParax, 2)} mm` : ""}</span></div>` : ""}
            ${sensor ? `<div class="row-between"><span class="small muted">探测器</span><span class="small ink">${esc(String(sensor))}</span></div>` : ""}
          </div>
          <div class="divider" style="margin:16px 0"></div>
          <div class="panel-kicker">结论类型</div>
          <p class="small muted mt-8">需求成立 ≠ 现有设计达标。用户目标、工程建议阈值与 Zemax 实测三者在判据列分开标注。</p>
        </div>
      </section>

      <section class="panel" id="feasibility-panel" aria-label="工程可行性与难度">
        <div class="panel-head">
          <div>
            <div class="panel-kicker">FEASIBILITY · A/B/C</div>
            <div class="panel-title">工程审查与难度评估</div>
          </div>
          <span class="badge badge-neutral" id="feas-verdict">计算中…</span>
        </div>
        <div class="panel-body" id="feas-body">
          <div class="small faint">正在由 Python 知识层计算物理一致性（A）、工程风险（B）与实施难度（C）…</div>
        </div>
      </section>

      <div class="review-grid">
        <div class="review-col">
          <section class="panel">
            <div class="panel-head"><div><div class="panel-kicker">ISSUES FIRST</div><div class="panel-title">问题与建议</div></div><span class="badge badge-warn">${risks.length} 项</span></div>
            <div class="panel-body">
              <div class="risk-list">
                ${risks.map((r) => `
                  <div class="risk-item">
                    <div class="risk-head"><span class="dot ${r.dot}"></span><span class="risk-title">${esc(r.title)}</span><span class="badge badge-${r.sev === "高" ? "danger" : r.sev === "中" ? "warn" : "neutral"}" style="margin-left:auto">${r.sev}</span></div>
                    <div class="risk-desc">${esc(r.desc)}</div>
                    <div class="risk-action"><strong>建议：</strong>${esc(r.action)}</div>
                  </div>`).join("")}
              </div>
            </div>
          </section>

          <section class="panel">
            <div class="panel-head"><div><div class="panel-kicker">PARAMETER CHECK</div><div class="panel-title">完整检查依据</div></div>
              <button class="btn btn-ghost btn-sm" type="button" id="toggle-evidence">展开 / 收起</button></div>
            <div class="panel-body" style="padding:0 12px">
              <table class="checks" id="evidence-table">
                <thead><tr><th>参数</th><th class="num">当前值</th><th>判据</th><th>结论</th><th>依据</th></tr></thead>
                <tbody id="review-tbody">${reviewTableBody()}</tbody>
              </table>
              <div class="note note-info" style="margin:12px"><span class="dot dot-accent"></span><span>判据标注三类来源：<strong>用户目标</strong>（需求输入）、<strong>工程建议</strong>（规则库阈值，仅提示）、<strong>Zemax 实测</strong>（版本 + 采集时间）。近轴估算行注明公式与共轭假设。</span></div>
            </div>
          </section>

          <section class="panel">
            <div class="panel-head"><div><div class="panel-kicker">FIRST-ORDER RELATIONS</div><div class="panel-title">一阶关系</div></div><div class="row"><button class="btn btn-ghost btn-sm" type="button" id="recheck-open">参数复核</button></div></div>
            <div class="panel-body">
              <div class="formula-grid">
                ${fnoS !== null || (efl !== null && epd !== null) ? `
                <div class="formula"><div class="formula-label">F/# = EFL / EPD（近轴）</div><div class="formula-main">${fmt(efl ?? 0, 2)} / <span id="rv-epd">${epd !== null ? fmt(epd, 2) : "—"}</span></div><div class="formula-result" id="rv-fno">${fmt(fnoS ?? (efl && epd ? efl / epd : null), 2)}</div><div class="formula-note">${epd !== null ? "设计 F/# 与入瞳直径一致" : "EPD 未在需求中给出，F/# 来自需求输入"}</div></div>` : ""}
                ${hParax !== null ? `
                <div class="formula"><div class="formula-label">像高 h = EFL · tan(ω_half)（近轴）</div><div class="formula-main">${fmt(efl, 2)} × tan(<span id="rv-field">${fmt(mode === "half" ? fieldDeg : fieldDeg / 2, 2)}</span>°)</div><div class="formula-result" id="rv-height">${fmt(hParax, 2)} mm</div><div class="formula-note">${mode === "half" ? "半视场" : (mode === "diagonal" ? "对角视场" : "全视场")} ${fmt(fieldDeg, 1)}° → 半视场 ${fmt(half, 2)}°；无限共轭、不含畸变</div></div>` : ""}
                ${naS !== null || (fnoS !== null) ? `
                <div class="formula"><div class="formula-label">NA ≈ 1 / (2·F/#)（空气，无限共轭）</div><div class="formula-main">1 / (2 × <span id="rv-fno-2">${fmt(fnoS ?? (efl && epd ? efl / epd : null), 2)}</span>)</div><div class="formula-result" id="rv-na">${fmt(naS ?? (fnoS ? 1 / (2 * fnoS) : null), 3)}</div><div class="formula-note">${naS !== null ? "来自需求输入" : "近轴近似"}</div></div>` : ""}
                <div class="formula"><div class="formula-label">BFL（最后一面到像面）</div><div class="formula-main">${OPT ? `surface ${OPT.surfaces[OPT.surfaces.length - 1].index} thickness` : "待采集"}</div><div class="formula-result" id="rv-bfl">${bfl !== null && bfl !== undefined ? fmt(bfl, 2) + " mm" : "—"}</div><div class="formula-note">Zemax 实测；机械后焦余量需结合接口复核</div></div>
              </div>
              <div class="note note-info mt-16"><span class="dot dot-accent"></span><span>近轴公式只描述几何一致性，与真实光线追迹分开标注；MTF、Spot、畸变来自当前 ZMX 版本。</span></div>
            </div>
          </section>
        </div>

        <div class="review-col">
          <section class="panel">
            <div class="panel-head"><div><div class="panel-kicker">EVIDENCE</div><div class="panel-title">审查依据</div></div><span class="badge badge-live">可追溯</span></div>
            <div class="panel-body">
              <div class="rule-list">
                <div class="rule-row"><span class="rule-id">SPEC-FIELD-001</span><span>视场定义不得重复 / 歧义</span></div>
                <div class="rule-row"><span class="rule-id">MAN-ET-001</span><span>元件边缘厚度下限（建议阈值）</span></div>
                <div class="rule-row"><span class="rule-id">MAN-GAP-001</span><span>空气间隔最小值（建议阈值）</span></div>
                <div class="rule-row"><span class="rule-id">MAN-RD-001</span><span>曲率半径与口径比（建议阈值）</span></div>
              </div>
              <div class="divider" style="margin:16px 0"></div>
              <div class="stack">
                <div class="row-between"><span class="small muted">需求版本</span><span class="small ink">REV ${state.assistant.rev} · ${esc(sourceLabel())}</span></div>
                <div class="row-between"><span class="small muted">数据来源</span><span class="small ink">${OPT ? `analyses / metrics · ${esc(OPT.version_id)}` : "未采集"}</span></div>
                <div class="row-between"><span class="small muted">评分口径</span><span class="small ink">缺失数据记为待核验，不计通过</span></div>
                <div class="row-between"><span class="small muted">审查时间</span><span class="small ink">${new Date().toISOString().slice(0, 16).replace("T", " ")}</span></div>
              </div>
              <button class="btn btn-ghost btn-block mt-16" type="button" id="rules-btn">查看完整规则</button>
            </div>
          </section>
        </div>
      </div>`;
  }

  function openRecheck() {
    const efl0 = snum("efl_mm") ?? "";
    const fno0 = snum("f_number");
    const epd0 = snum("epd_mm") ?? (fno0 && efl0 ? Number((efl0 / fno0).toFixed(2)) : "");
    const field0 = snum("field_deg") ?? "";
    const mode0 = String(sval("field_mode") || "");
    const calc = (e, p, f, m) => {
      const fno = e / p;
      const half = m === "half" ? f : ((m === "full" || m === "diagonal") ? f / 2 : null);
      return { fno, h: half === null ? null : e * Math.tan((half * Math.PI) / 180), na: 1 / (2 * fno) };
    };
    const c0 = calc(efl0, epd0, field0, mode0);
    openModal(`
      <div class="modal modal-sm" role="dialog" aria-modal="true" aria-labelledby="rc-title">
        <div class="modal-head">
          <div><div class="modal-title" id="rc-title">参数复核</div><div class="modal-sub">实时重算近轴一阶关系；不改动 MTF / Spot / 畸变。</div></div>
          <button class="modal-close" type="button" data-close aria-label="关闭">×</button>
        </div>
        <div class="modal-body">
          <div class="calc-grid">
            <div class="calc-field"><label for="rv-efl-input">EFL / mm</label><input class="input" id="rv-efl-input" type="number" step="0.1" value="${efl0}"></div>
            <div class="calc-field"><label for="rv-epd-input">EPD / mm</label><input class="input" id="rv-epd-input" type="number" step="0.1" value="${epd0}"></div>
            <div class="calc-field"><label for="rv-field-input">${mode0 === "half" ? "半视场" : (mode0 === "diagonal" ? "对角视场" : (mode0 === "full" ? "全视场" : "视场角（语义未确认）"))} / deg</label><input class="input" id="rv-field-input" type="number" step="0.5" value="${field0}"></div>
            <div class="calc-field"><label for="rv-mode-input">视场定义</label><select class="input" id="rv-mode-input"><option value="" ${mode0 === "" ? "selected" : ""}>未确认</option><option value="full" ${mode0 === "full" ? "selected" : ""}>全视场</option><option value="half" ${mode0 === "half" ? "selected" : ""}>半视场</option><option value="diagonal" ${mode0 === "diagonal" ? "selected" : ""}>对角视场</option></select></div>
          </div>
          <div class="calc-out">
            <div class="calc-out-item"><b id="calc-fno">${fmt(c0.fno, 2)}</b><span>F/#</span></div>
            <div class="calc-out-item"><b id="calc-height">${fmt(c0.h, 2)} mm</b><span>像高（近轴）</span></div>
            <div class="calc-out-item"><b id="calc-na">${fmt(c0.na, 3)}</b><span>NA（空气）</span></div>
          </div>
          <div class="row mt-16"><button class="btn btn-secondary" type="button" id="recalc-btn">重新计算</button><span class="micro faint" id="calc-note">近轴估算 · 不改动性能数据</span></div>
          <div class="note note-info mt-16"><span class="dot dot-accent"></span><span>复核结果同步到一阶关系卡片。像高按视场定义换算：全视场 ω → 半视场 ω/2，h = EFL·tan(ω_half)。「写入需求」会把修改保存为新的需求版本。</span></div>
        </div>
        <div class="modal-foot">
          <button class="btn btn-secondary" type="button" data-close>完成</button>
          <button class="btn btn-primary" type="button" id="recalc-write">写入需求</button>
        </div>
      </div>`);
    const applyCalc = () => {
      const e = parseFloat($("#rv-efl-input").value);
      const p = parseFloat($("#rv-epd-input").value);
      const f = parseFloat($("#rv-field-input").value);
      const m = $("#rv-mode-input").value;
      if (!(e > 0) || !(p > 0) || !(f > 0)) { $("#calc-note").textContent = "请输入正数"; return null; }
      const c = calc(e, p, f, m);
      $("#calc-fno").textContent = fmt(c.fno, 2);
      $("#calc-height").textContent = `${fmt(c.h, 2)} mm`;
      $("#calc-na").textContent = fmt(c.na, 3);
      $("#calc-note").textContent = "近轴估算 · 未写入需求";
      return { e, p, f, m, c };
    };
    $("#recalc-btn").addEventListener("click", applyCalc);
    ["#rv-efl-input", "#rv-epd-input", "#rv-field-input"].forEach((id) => {
      $(id)?.addEventListener("keydown", (e) => { if (e.key === "Enter") applyCalc(); });
    });
    $("#rv-mode-input")?.addEventListener("change", () => {
      const m = $("#rv-mode-input").value;
      const label = m === "half" ? "半视场" : (m === "diagonal" ? "对角视场" : (m === "full" ? "全视场" : "视场角（语义未确认）"));
      $(".calc-field label[for='rv-field-input']").textContent = `${label} / deg`;
      applyCalc();
    });
    $("#recalc-write").addEventListener("click", () => {
      const r = applyCalc();
      if (!r) return;
      if (!r.m) { toast("请先选择全视场/半视场/对角视场"); return; }
      const cells = [
        { key: "efl_mm", value: r.e, unit: "mm", confirmed: true, evidence: "参数复核写入" },
        { key: "epd_mm", value: r.p, unit: "mm", confirmed: true, evidence: "参数复核写入" },
        { key: "field_deg", value: r.f, unit: "°", confirmed: true, evidence: "参数复核写入" },
        { key: "field_mode", value: r.m === "diagonal" ? "full" : r.m, unit: "", confirmed: true, evidence: "参数复核写入" }
      ];
      if (r.m === "diagonal") {
        cells.push({ key: "field_axis", value: "diagonal", unit: "", confirmed: true, evidence: "参数复核写入" });
      }
      contractCall("setCells", { cells }, { summary: `复核写入：EFL ${r.e} / EPD ${r.p} / 视场 ${r.f}°（${r.m}）` }).then((res) => {
        if (!res.ok) { toast(`写入失败：${res.error || ""}`); return; }
        closeModal();
        toast(`近轴复核已写入契约 · REV ${state.assistant.rev}`);
        render();
      });
    });
  }

  function exportReview() {
    const s = reviewStats();
    const rows = reviewRows().map((r) => `| ${r.p} | ${r.v} | ${r.j} | ${({ pass: "通过", fail: "未达", warn: "待核验", unset: "未设定" })[r.res]} | ${r.basis} |`).join("\n");
    const vid = OPT ? OPT.version_id : "未采集";
    const pid = (P.project && P.project.id) || "draft";
    const md = `# 需求审查记录 · ${projectTitle()}

- 审查日期：${new Date().toISOString().slice(0, 16).replace("T", " ")}
- 审查对象：${pid}${OPT ? ` / ${vid}（采集 ${captured(OPT)}）` : " / 数据未采集"}
- 需求版本：REV ${state.assistant.rev} · 参数来源：${sourceLabel()}
- 结论：${s.pass} 通过 / ${s.fail} 未达 / ${s.warn} 待核验 / ${s.unset} 未设定
- 评分：${reviewStatsHTML().score}/100（定义：100 − 未达×12 − (待核验+未设定)×3；缺失数据不计为通过）

| 参数 | 当前值 | 判据 | 结论 | 依据 |
|---|---|---|---|---|
${rows}

## 主要问题与建议
${reviewRows().filter((r) => r.res === "fail").map((r, i) => `${i + 1}. ${r.p}：当前 ${r.v}，判据 ${r.j}。`).join("\n") || "1. 无未达项。"}
${s.unset ? `${s.fail ? s.fail + 1 : 1}. 未设定目标的项：${reviewRows().filter((r) => r.res === "unset").map((r) => r.p).join("、")} —— 不借用其他项目阈值，需先补全需求。` : ""}

> 判据来源在表内逐行标注：用户目标 / 工程建议（规则库）/ Zemax 实测。本记录不执行优化、不修改 ZMX。`;
    download(`requirement_review_${pid}_rev${state.assistant.rev}.md`, md);
    toast("审查记录已导出（Markdown）");
  }

  /* ------------------------------------------------------------------ */
  /* page 03 — Knowledge Base                                           */
  /* ------------------------------------------------------------------ */

  function buildCases() {
    // Real cases come from the workspace via the Project Data Adapter.
    const real = (P.knowledge_cases || []).map((c) => ({
      id: c.id, name: c.name, type: c.type, real: c.real, surfaces: c.surfaces,
      version: c.id === currentProjectId() && OPT && c.version?.version_id === OPT.version_id ? OPT : c.version || null,
      elements: c.elements, efl: c.efl, fno: c.fno, na: c.na, field: c.field,
      source: c.source || (c.real ? "ZMX 实测" : "待采集"),
      license: c.license || "内部课程数据 · 仅用于本项目", conf: c.conf || "N/A",
      note: c.note || "", features: c.features || [], conditions: c.conditions || [],
      similar: [], sha: (c.version || {}).sha256 || "", captured: (c.version || {}).created_at || "",
      path: c.path || ""
    }));
    return real.filter((c) => c.real);

  }

  let CASES = buildCases();

  function filteredCases() {
    const q = state.kb.q.trim().toLowerCase();
    return CASES.filter((c) => {
      if (state.kb.type !== "all" && c.type !== state.kb.type) return false;
      if (state.kb.source === "real" && !c.real) return false;
      if (state.kb.source === "catalog" && c.real) return false;
      if (!q) return true;
      return [c.name, c.type, c.note || "", c.source].join(" ").toLowerCase().includes(q);
    });
  }

  function knowledgeLibraryHTML() {
    const L = P.knowledge_library || {};
    const cases = L.cases || [];
    const exps = L.experiences || [];
    if (!cases.length && !exps.length) return "";
    return `
      <section class="panel" style="margin-bottom:16px">
        <div class="panel-head"><div><div class="panel-kicker">KNOWLEDGE LIBRARY / 真实语料</div>
          <div class="panel-title">${L.case_count || cases.length} 个案例 · ${L.experience_count || exps.length} 条经验</div></div>
          <span class="badge badge-live" title="来自 resources/copilot/knowledge/kb">LOCAL KB</span></div>
        <div class="panel-body">
          <div class="small muted" style="margin-bottom:8px">案例按可核验状态显示；经验保留证据等级。未匹配时如实显示，不生成模拟处方。</div>
          <div style="max-height:190px;overflow:auto">
            <table class="prescription" style="width:100%">
              <thead><tr><th>案例</th><th>类别</th><th>核验</th><th>ZMX</th></tr></thead>
              <tbody>${cases.map((c) => `<tr>
                <td class="td-strong">${esc(c.title || c.case_id)}</td>
                <td>${esc(c.system_class || "—")}</td>
                <td>${esc(c.verification || "unknown")}</td>
                <td>${c.available ? badge("live", "可核验", false) : badge("warn", esc(c.reason || "不可用"), false)}</td>
              </tr>`).join("")}</tbody>
            </table>
          </div>
          <div style="margin-top:10px;max-height:120px;overflow:auto">
            ${exps.map((e) => `<div class="source-row"><span class="source-key">${esc(e.evidence_level || "unknown")}</span><span class="source-val">${esc(e.problem || e.experience_id)}</span></div>`).join("")}
          </div>
        </div>
      </section>`;
  }

  function viewKnowledge() {
    const types = ["all", "Cooke", "Double Gauss", "Petzval", "Telephoto", "Reverse Telephoto", "显微物镜", "Eyepiece"];
    return `
      ${pageHead("03", "OPTICAL KNOWLEDGE BASE", "先看别人怎么解，再决定自己怎么改。",
        "经典结构、公开来源与真实处方。每条案例保留来源、许可证与核验状态。",
        `<button class="btn btn-primary" type="button" id="kb-search-project">按当前工程检索</button>
         <button class="btn btn-secondary" type="button" id="kb-submit">提交案例</button>`)}
      ${knowledgeLibraryHTML()}
      <div class="kb-grid">
        <aside class="panel kb-filter-panel" aria-label="案例筛选">
          <div class="kb-search">
            <label class="sr-only" for="kb-search">搜索案例</label>
            <input class="input" id="kb-search" placeholder="搜索结构、材料或来源" value="${esc(state.kb.q)}">
          </div>
          <div class="kb-filter-group">
            <div class="kb-filter-title">结构类型</div>
            <div class="kb-chips" id="kb-types">
              ${types.map((t) => `<button class="chip ${state.kb.type === t ? "active" : ""}" type="button" data-type="${t}">${t === "all" ? "全部" : t}</button>`).join("")}
            </div>
          </div>
          <div class="kb-filter-group">
            <div class="kb-filter-title">来源</div>
            <div class="kb-chips" id="kb-sources">
              <button class="chip ${state.kb.source === "all" ? "active" : ""}" type="button" data-source="all">全部</button>
              <button class="chip ${state.kb.source === "real" ? "active" : ""}" type="button" data-source="real">ZMX 实测</button>
              <button class="chip ${state.kb.source === "catalog" ? "active" : ""}" type="button" data-source="catalog">待核验目录</button>
            </div>
          </div>
          <div class="kb-filter-group">
            <div class="kb-filter-title">库状态</div>
            <div class="small muted">${(P.knowledge_library||{}).case_count||0} 个知识库案例 · ${(P.knowledge_cases||[]).length} 个工程案例 · 目录条目已移除</div>
          </div>
        </aside>

        <section class="kb-col" aria-label="案例列表">
          <div class="row-between mb-16"><span class="panel-kicker">CASES / 案例</span><span class="micro faint" id="kb-count">${filteredCases().length} 条</span></div>
          <div class="kb-list" id="kb-list">${kbListHTML()}</div>
        </section>

        <section class="panel kb-detail" id="kb-detail" aria-label="案例详情">${kbDetailHTML()}</section>
      </div>`;
  }

  function caseById(id) { return CASES.find((c) => c.id === id) || CASES[0]; }

  function miniLens(v, w = 52, h = 30, cls = "kb-thumb") {
    if (!v || !v.lenses || !v.lenses.length) return "";
    const zMax = v.surfaces[v.surfaces.length - 1]?.z || 59.389;
    const yMax = Math.max(...v.lenses.map((l) => l.semi_diameter), 1);
    const x = (z) => 4 + (z / zMax) * (w - 8);
    const y = (r) => h / 2 - (r / yMax) * (h / 2 - 4);
    const path = (lens) => {
      const pts = [];
      lens.front.forEach(([r, z]) => pts.push([x(z), y(r)]));
      [...lens.rear].reverse().forEach(([r, z]) => pts.push([x(z), y(r)]));
      lens.rear.forEach(([r, z]) => pts.push([x(z), y(-r)]));
      [...lens.front].reverse().forEach(([r, z]) => pts.push([x(z), y(-r)]));
      return "M" + pts.map((p) => `${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(" L") + " Z";
    };
    const axis = w > 200
      ? `<line x1="4" y1="${h / 2}" x2="${w - 4}" y2="${h / 2}" stroke="rgba(69,64,54,.22)" stroke-width="1"/>`
        + `<line x1="${w - 4}" y1="4" x2="${w - 4}" y2="${h - 4}" stroke="rgba(69,64,54,.22)" stroke-width="1" stroke-dasharray="3 3"/>`
        + `<text x="${w - 8}" y="${h - 5}" text-anchor="end" font-size="8" fill="#6F6A60">IMAGE</text>`
      : "";
    return `<svg class="${cls}" viewBox="0 0 ${w} ${h}" aria-hidden="true">${axis}${v.lenses.map((l) => `<path d="${path(l)}" fill="rgba(69,64,54,.13)" stroke="#454036" stroke-width=".9"/>`).join("")}</svg>`;
  }

  function kbListHTML() {
    const list = filteredCases();
    if (!list.length) {
      return `<div class="empty-block"><div class="empty-title">没有匹配的案例</div><div class="empty-text">尝试清空搜索或切换来源筛选。</div></div>`;
    }
    return list.map((c) => `
      <button class="kb-card ${state.kb.selected === c.id ? "active" : ""}" type="button" data-case="${c.id}">
        <div class="kb-card-top">
          ${c.real ? miniLens(c.version) : `<svg class="kb-thumb" viewBox="0 0 52 30" aria-hidden="true"><rect x="5" y="8" width="42" height="14" rx="1" fill="none" stroke="rgba(69,64,54,.28)" stroke-dasharray="3 3"/><path d="M8 22 44 8" stroke="rgba(69,64,54,.18)" stroke-width="1"/></svg>`}
          <div style="min-width:0">
            <div class="kb-card-name">${esc(c.name)}</div>
            <div class="kb-card-type">${esc(c.type)} · ${c.real ? "REAL ZMX" : "CATALOG"}</div>
          </div>
          <span class="kb-card-badge">${c.real ? badge("live", "实测", false) : badge("synth", "待核验", false)}</span>
        </div>
        <div class="kb-card-meta">
          <span>${c.real ? `${c.elements} 片` : c.typical[0]}</span>
          <span>${c.real ? (c.na ? `NA ${c.na}` : `F/${c.fno}`) : c.typical[1]}</span>
          <span>${c.real ? c.field : c.typical[2]}</span>
          <span>${esc(c.source)}</span>
        </div>
      </button>`).join("");
  }

  function kbDetailHTML() {
    const c = caseById(state.kb.selected);
    if (!c) {
      return `<div class="empty-block"><div class="empty-title">当前工程还没有案例</div>
        <div class="empty-text">知识库语料仍显示在上方；工程案例需先导入并采集 ZMX。</div></div>`;
    }
    if (!c.real) {
      return `
        <div class="kb-detail-head">
          <div class="kb-detail-title">${esc(c.name)}</div>
          <div class="kb-detail-sub">${esc(c.type)} <span class="dot dot-idle"></span> ${badge("synth", "目录条目 · 待核验", false)}</div>
        </div>
        <div class="kb-detail-body">
          <div class="kb-metrics">
            <div class="kb-metric"><div class="kb-metric-label">片数（典型）</div><div class="kb-metric-value">${c.typical[0]}</div></div>
            <div class="kb-metric"><div class="kb-metric-label">相对孔径（典型）</div><div class="kb-metric-value">${c.typical[1]}</div></div>
            <div class="kb-metric"><div class="kb-metric-label">视场（典型）</div><div class="kb-metric-value">${c.typical[2]}</div></div>
            <div class="kb-metric"><div class="kb-metric-label">来源状态</div><div class="kb-metric-value" style="font-size:14px">待接入</div></div>
          </div>
          <div class="empty-block"><div class="empty-title">处方、材料与许可证待接入</div><div class="empty-text">原型不复制未核验的原始处方。接入公开论文/专利后，此处显示面表、玻璃与来源许可证。</div></div>
          <div><div class="panel-kicker mb-16">设计特点</div><ul class="detail-list">${c.features.map((f) => `<li>${esc(f)}</li>`).join("")}</ul></div>
          <div><div class="panel-kicker mb-16">适用条件</div><ul class="detail-list">${c.conditions.map((f) => `<li>${esc(f)}</li>`).join("")}</ul></div>
          <div class="source-block">
            <div class="source-row"><span class="source-key">SOURCE</span><span class="source-val warn">${esc(c.source)}</span></div>
            <div class="source-row"><span class="source-key">LICENSE</span><span class="source-val warn">${esc(c.license)}</span></div>
            <div class="source-row"><span class="source-key">CONF</span><span class="source-val">N/A</span></div>
            <div class="source-row"><span class="source-key">NOTE</span><span class="source-val">目录条目仅提供结构类型与典型范围；不构成对具体处方的引用。</span></div>
          </div>
        </div>`;
    }
    const v = c.version || {};
    if (!Array.isArray(v.surfaces)) {
      return `<div class="kb-detail-head"><div class="kb-detail-title">${esc(c.name)}</div>
        <div class="kb-detail-sub">${esc(c.type)} · ${esc(v.version_id || "")}</div></div>
        <div class="kb-detail-body"><div class="kb-metrics">
        ${[["EFL / mm", fmt(c.efl, 3)], ["F/#", fmt(c.fno, 2)], ["片数", c.elements], ["面数", c.surfaces]].map(
          ([k, n]) => `<div class="kb-metric"><div class="kb-metric-label">${k}</div><div class="kb-metric-value">${esc(n ?? "—")}</div></div>`).join("")}
        </div><div class="small muted">当前显示工作区索引。切换到该项目后，可在成像分析的光学结构页查看处方和光路。</div>
        <div class="source-block">${esc(c.path)}<br>${esc(v.sha256 || "")}</div></div>`;
    }
    const isMicro = c.id === "micro";
    return `
      <div class="kb-detail-head">
        <div class="kb-detail-title">${esc(c.name)}</div>
        <div class="kb-detail-sub">${esc(c.type)} <span class="dot dot-idle"></span> ${badge("live", "ZMX 实测", false)} <span>${captured(v)}</span></div>
      </div>
      <div class="kb-detail-body">
        <div class="kb-metrics">
          <div class="kb-metric"><div class="kb-metric-label">${isMicro ? "NA" : "EFL"}</div><div class="kb-metric-value">${isMicro ? c.na : c.efl}<span class="kb-metric-unit">${isMicro ? "" : "mm"}</span></div></div>
          <div class="kb-metric"><div class="kb-metric-label">${isMicro ? "EFL" : "F/#"}</div><div class="kb-metric-value">${isMicro ? c.efl + '<span class="kb-metric-unit">mm</span>' : c.fno}</div></div>
          <div class="kb-metric"><div class="kb-metric-label">视场</div><div class="kb-metric-value">${c.field}</div></div>
          <div class="kb-metric"><div class="kb-metric-label">片数 / 面数</div><div class="kb-metric-value">${c.elements} / ${v.surfaces.length}</div></div>
        </div>
        <div>
          <div class="row-between mb-16"><span class="panel-kicker">OPTICAL LAYOUT / 真实几何</span><span class="micro faint">vertex Δ ${fmt(v.layout_verification?.track_delta_mm, 1)} mm</span></div>
          <div style="border:1px solid var(--line);border-radius:3px;padding:8px;background:var(--surface-base)">${miniLens(v, 520, 150, "kb-detail-svg")}</div>
        </div>
        <div>
          <div class="row-between mb-16"><span class="panel-kicker">PRESCRIPTION / 处方</span><span class="micro faint">${v.surfaces.length} surfaces</span></div>
          <div class="prescription-wrap">
            <table class="prescription">
              <thead><tr><th>#</th><th class="num">R / mm</th><th class="num">T / mm</th><th>材料</th><th class="num">半口径</th><th>类型</th></tr></thead>
              <tbody>${v.surfaces.map((s) => `<tr><td class="td-strong">${s.index}${s.is_stop ? " · STOP" : ""}</td><td class="num">${s.radius == null || !Number.isFinite(s.radius) ? "∞" : fmt(s.radius, 3)}</td><td class="num">${fmt(s.thickness, 3)}</td><td>${s.material || "—"}</td><td class="num">${fmt(s.semi_diameter, 3)}</td><td class="td-muted">${s.type}</td></tr>`).join("")}</tbody>
            </table>
          </div>
        </div>
        <div><div class="panel-kicker mb-16">设计特点</div><ul class="detail-list">${c.features.map((f) => `<li>${esc(f)}</li>`).join("")}</ul></div>
        <div><div class="panel-kicker mb-16">适用条件</div><ul class="detail-list">${c.conditions.map((f) => `<li>${esc(f)}</li>`).join("")}</ul></div>
        <div class="row" style="flex-wrap:wrap">
          <span class="panel-kicker">相似案例</span>
          ${c.similar.map((id) => { const x = caseById(id); return `<button class="chip" type="button" data-similar="${id}">${esc(x.name)}</button>`; }).join("")}
        </div>
        <div class="source-block">
          <div class="source-row"><span class="source-key">SOURCE</span><span class="source-val">${esc(c.path || "")}/versions/${esc(v.version_id)}/model.zmx</span></div>
          <div class="source-row"><span class="source-key">LICENSE</span><span class="source-val">${esc(c.license)}</span></div>
          <div class="source-row"><span class="source-key">SHA256</span><span class="source-val mono">${esc(v.sha256)}</span></div>
          <div class="source-row"><span class="source-key">CAPTURED</span><span class="source-val">${captured(v)} · ${engineName(v)}</span></div>
          <div class="source-row"><span class="source-key">CONF</span><span class="source-val">${c.conf} · 直接采集</span></div>
        </div>
      </div>`;
  }

  function renderKbList() {
    const el = $("#kb-list");
    if (el) el.innerHTML = kbListHTML();
    const cnt = $("#kb-count");
    if (cnt) cnt.textContent = `${filteredCases().length} 条`;
  }

  function renderKbDetail() {
    const el = $("#kb-detail");
    if (el) el.innerHTML = kbDetailHTML();
  }

  /* ------------------------------------------------------------------ */
  /* page 04 — Imaging Analysis                                         */
  /* ------------------------------------------------------------------ */

  function versionData() {
    if (historyVersion && state.version === "history:" + historyVersion.version_id) return historyVersion;
    if (state.version === "baseline" && BASE) return BASE;
    return OPT;
  }

  function metricDelta(cur, base, lowerBetter = true) {
    if (!Number.isFinite(cur)) return `<span class="metric-delta">暂无数据</span>`;
    const d = cur - base;
    if (base === null || base === undefined) return `<span class="metric-delta">单版本</span>`;
    if (Math.abs(d) < 1e-9) return `<span class="metric-delta">基线</span>`;
    const good = lowerBetter ? d < 0 : d > 0;
    return `<span class="metric-delta ${good ? "good" : "bad"}">${d > 0 ? "+" : "−"}${fmt(Math.abs(d), 3)} vs 基线</span>`;
  }

  // Comparison against the user's own target only; null target → show 未设定.
  function targetMetricDelta(cur, key, lowerBetter) {
    const t = targetVal(key);
    if (t == null || !Number.isFinite(cur) || !P.contract_state?.present || P.contract_state.missing?.length) return "";
    const ok = lowerBetter ? cur <= t + 1e-9 : cur >= t - 1e-9;
    return `<span class="metric-delta ${ok ? "good" : "bad"}">${ok ? "达标" : "未达"} · 目标 ${targetText(key)}</span>`;
  }

  function contractGateHTML() {
    const cs = P.contract_state || {};
    const missing = cs.missing || [];
    if (cs.present && !missing.length) return "";
    const isMissing = !cs.present;
    const rows = missing.slice(0, 6).map((m) =>
      `<li><b>${esc(m.label || m.key || "")}</b> — ${esc(m.why || "")}</li>`).join("");
    return `<section class="panel" style="margin-bottom:16px;border-color:var(--warn,#B7791F)">
      <div class="panel-head"><div><div class="panel-kicker">CONTRACT GATE / 评价前置</div>
        <div class="panel-title">${isMissing ? "评价不可判定：项目还没有 Design Contract" : "合同已建立，但仍有待确认项"}</div></div>
        <span class="badge badge-warn">UNVERIFIED</span></div>
      <div class="panel-body">
        <p class="small" style="margin-top:0">${isMissing
          ? "合同驱动评价不会在缺少需求时猜测或给出 PASS。请先在现有需求编辑页建立合同；保存后 Seed 校验会自动重跑。"
          : "以下关键参数尚未确认；确认前评价只能把对应检查标为 UNVERIFIED。"}</p>
        ${rows ? `<ul class="small muted" style="margin:8px 0 12px 18px">${rows}</ul>` : ""}
        <button class="btn btn-primary btn-sm" type="button" id="contract-open">去建立 / 补全 Design Contract</button>
        <span class="small faint" style="margin-left:10px">复用现有需求编辑页；不会自动填入 EFL / F# / 视场 / 波长。</span>
      </div></section>`;
  }

  function legacyAuditSummaryText() {
    const a = P.legacy_candidate_audit || {};
    if (!a.n_legacy_unverified) return "";
    return `<div class="note note-warn" style="margin:10px 0">
      <span class="dot dot-warn"></span><span><strong>${a.n_legacy_unverified} 个历史 ACCEPTED 候选缺少合同 SHA</strong>，
      不能作为当前有效验收。原记录、接受时间与模型哈希均保留；可先查看迁移预览，再显式确认标记。</span>
      <button class="link-btn" type="button" id="cand-audit">历史候选审计 / 迁移预览</button></div>`;
  }

  function evaluationPanelHTML() {
    const evs = (P.evaluations || []).slice(-5).reverse();
    if (!evs.length) return "";
    return `<section class="panel" style="margin-bottom:16px">
      <div class="panel-head"><div><div class="panel-kicker">INDEPENDENT EVALUATION / 双引擎</div>
        <div class="panel-title">最近 ${evs.length} 次评价</div></div>
        <span class="badge badge-neutral">Zemax + Optiland</span></div>
      <div class="panel-body" style="padding:0 12px"><table class="prescription" style="width:100%">
        <thead><tr><th>评价</th><th>候选</th><th>RMS</th><th>MTF 状态</th><th>硬约束</th><th>判决</th></tr></thead>
        <tbody>${evs.map((e) => {
          const u = e.unified || {}; const m = u.metrics || {};
          const r = (m.rms_worst_um || {}).value;
          const mtf = (m.mtf50_T_worst || {}).status || "MISSING";
          const hard = u.hard_constraints ? (u.hard_constraints.passed ? "PASS" : "FAIL") : "UNKNOWN";
          return `<tr><td class="mono">${esc((e.evaluation_id || "").slice(0, 18))}</td>
            <td>${esc(e.candidate_id || "—")}</td>
            <td class="num">${fmt(r, 2)}</td>
            <td>${badge(mtf === "VERIFIED" ? "live" : "synth", mtf, false)}</td>
            <td>${badge(hard === "PASS" ? "live" : "danger", hard, false)}</td>
            <td>${esc(u.overall_status || u.verdict || "—")}</td></tr>`;
        }).join("")}</tbody></table>
        <div class="small muted" style="padding:8px 0">INCOMPARABLE 指标不参与综合判决；缺失值显示为 —，不填 0。</div>
      </div></section>`;
  }

  function supervisorPanelHTML() {
    const S = P.supervisor_state || {};
    const runs = S.runs || [];
    const linked = (S.candidates || []).filter((c) => c.optimization_run_id || c.strategy_id);
    if (!runs.length && !linked.length) return "";
    return `<section class="panel" style="margin-bottom:16px">
      <div class="panel-head"><div><div class="panel-kicker">SUPERVISOR / 只读历史</div>
        <div class="panel-title">${runs.length} 条优化运行 · ${linked.length} 个关联候选</div></div>
        <span class="badge badge-neutral">READ ONLY</span></div>
      <div class="panel-body" style="padding:0 12px">
        ${runs.length ? `<table class="prescription" style="width:100%">
          <thead><tr><th>运行</th><th>Merit 绑定</th><th>评价判决</th></tr></thead>
          <tbody>${runs.map((r) => {
            const b = r.binding || {}; const e = r.evaluation || {};
            return `<tr><td class="mono">${esc(r.run_id)}</td>
              <td>${badge(b.status === "VERIFIED" ? "live" : "danger", b.status || "UNKNOWN", false)}</td>
              <td>${esc(e.verdict || e.overall_status || "—")}</td></tr>`;
          }).join("")}</tbody></table>` : `<div class="small muted" style="padding:8px 0">当前项目没有 OptimizationRuns 记录。</div>`}
        <div class="small muted" style="padding:8px 0">只读取 strategy.json / merit_spec.json / evaluation.json；不创建运行、不执行优化。关联候选的 strategy_id 与 optimization_run_id 来自 Candidate Manager。</div>
      </div></section>`;
  }

  /* ------------------------------------------------------------------ */
  /* Z Code Harness — primary autonomous design workbench               */
  /* ------------------------------------------------------------------ */

  function harnessPanelHTML() {
    const draft = state.harness.draft || (state.assistant && state.assistant.draft) || "";
    return `<section class="panel" style="margin-bottom:16px" id="harness-panel">
      <div class="panel-head"><div><div class="panel-kicker">Z CODE HARNESS · AUTONOMOUS DESIGN</div>
        <div class="panel-title">Z Code 自主设计工作台</div></div>
        <span class="badge badge-neutral" id="harness-badge">IDLE</span></div>
      <div class="panel-body">
        <div class="small muted">光眼负责项目、契约、会话、过程日志与结果可视化；<strong>Z Code Harness 自主完成设计</strong>：
          理解需求、检索知识库、编写/执行 Shell·Python·文件操作、调用真实 OpticStudio/ZOS-API、
          修改结构/玻璃/曲率/厚度与评价函数、优化、独立复测并迭代。每个任务一个连续 Z Code 会话，
          支持补充指令与停止/继续；原始资产只读保护。</div>
        <div class="mt-12">
          <label class="small muted" for="harness-request">自然语言设计 / 修改 / 优化任务</label>
          <textarea id="harness-request" class="home-input" rows="4" style="margin-top:6px"
            placeholder="例如：基于当前显微物镜 Seed 与 REV10 合同，自主分析并优化系统，调用真实 Zemax 完成设计，输出可打开的最终 ZMX 和真实评价报告。">${esc(draft)}</textarea>
        </div>
        <div class="mt-8 row" style="gap:8px;flex-wrap:wrap">
          <button class="btn btn-primary" type="button" id="harness-start">启动 Z Code 自主设计</button>
          <button class="btn btn-secondary" type="button" id="harness-stop" disabled>停止任务</button>
          <button class="btn btn-secondary" type="button" id="harness-continue">继续任务</button>
          <button class="btn btn-ghost" type="button" id="harness-refresh">刷新结果</button>
          <button class="chip" type="button" id="harness-example">填入示例任务</button>
        </div>
        <div class="small mt-12" id="harness-status">未启动。请在当前项目中描述完整设计目标，由 Z Code Harness 自主执行。</div>
        <div class="mt-12" id="harness-live"></div>
        <div class="mt-16" id="harness-followup-wrap">
          <label class="small muted" for="harness-followup">补充指令（同一连续 Z Code 会话；运行中会排队，结束后自动继续）</label>
          <textarea id="harness-followup" class="home-input" rows="2" style="margin-top:6px"
            placeholder="例如：工作距离仍不达标，请调整前组结构/评价函数并重新用真实 Zemax 验证。"></textarea>
          <div class="row mt-8" style="gap:8px">
            <button class="btn btn-secondary" type="button" id="harness-send">发送补充指令</button>
            <span class="small faint">停止后可点击“继续任务”恢复同一会话（--resume）。</span>
          </div>
        </div>
      </div></section>`;
  }

  function setHarnessStatus(msg, isError) {
    const el = $("#harness-status");
    if (!el) return;
    el.textContent = msg || "";
    el.style.color = isError ? "#c0392b" : "";
  }

  function _hNum(v, digits = 4) {
    if (v === null || v === undefined || v === "" || !Number.isFinite(Number(v))) return "—";
    return Number(v).toFixed(digits);
  }

  function _hStatusBadge(status) {
    const s = String(status || "").toUpperCase();
    const cls = s === "SUCCEEDED" ? "live" : (s === "FAILED" || s === "INTERRUPTED" ? "danger" : "neutral");
    return badge(cls, status || "—", false);
  }

  function harnessLiveHTML(s) {
    if (!s || !s.task_id) {
      return `<div class="small muted">尚无 Harness 任务。输入任务后启动，执行过程、ZMX 与真实结果会显示在这里。</div>`;
    }
    const res = s.result || {}, art = s.artifacts || {}, zmx = art.zmx || [];
    const model = s.model || {}, usage = s.usage_total || {}, integ = s.integrity || {};
    const turns = s.turns || [];
    const kv = (k, v) => `<div class="req-stat"><div class="req-stat-label">${esc(k)}</div><div class="small ink" style="margin-top:4px;line-height:1.45">${v}</div></div>`;
    const err = s.error && s.error.message
      ? `<div class="note note-warn mt-12"><span><strong>错误（${esc(s.error.stage || "")}）：</strong>${esc(String(s.error.message).slice(0, 600))}</span></div>` : "";
    const integrityWarn = integ.original_assets_unchanged === false
      ? `<div class="note note-warn mt-12"><span><strong>资产完整性警告：</strong>检测到原始受保护资产被改动，请核查工作区与证据。</span></div>` : "";
    const zmxRows = zmx.map((z) => {
      const isFinal = art.final_zmx && (z.path === art.final_zmx || z.relative === res.candidate_zmx);
      return `<tr>
        <td class="td-strong">${esc(z.relative)}${isFinal ? ' <span class="badge badge-neutral">FINAL</span>' : ""}</td>
        <td class="num">${esc(z.bytes || "")}</td>
        <td class="mono small">${esc(String(z.sha256 || "").slice(0, 16))}…</td>
        <td>${z.relative ? `<button class="link-btn" type="button" data-harness-open="${esc(z.relative)}">打开/定位</button>` : "—"}</td>
      </tr>`;
    }).join("");
    const files = (art.files || []).slice(0, 40).map((f) =>
      `<span class="chip" style="margin:2px">${esc(f.relative)} <span class="faint">${esc(f.bytes)}B</span></span>`).join("");
    const metrics = (res.metrics && typeof res.metrics === "object") ? Object.entries(res.metrics) : [];
    const metricRows = metrics.filter(([, v]) => v !== null && v !== undefined && v !== "").map(([k, v]) => {
      const val = (v && typeof v === "object" && !Array.isArray(v) && "value" in v) ? v.value : v;
      const src = (v && typeof v === "object" && !Array.isArray(v) && v.source) ? v.source : "";
      const text = (val && typeof val === "object") ? JSON.stringify(val) : String(val);
      return `<tr><td class="td-strong">${esc(k)}</td><td>${esc(text.slice(0, 300))}</td><td class="small muted">${esc(src)}</td></tr>`;
    }).join("");
    const checks = Array.isArray(res.contract_checks) ? res.contract_checks : [];
    const checkRows = checks.map((c) => {
      const st = String(c.status || "—").toUpperCase();
      const cls = st === "PASS" ? "live" : (st === "FAIL" ? "danger" : "neutral");
      return `<tr><td class="td-strong">${esc(c.key || "—")}</td>
        <td>${esc(String(c.target ?? "—"))}</td><td>${esc(String(c.measured ?? "—"))}</td>
        <td>${badge(cls, c.status || "—", false)}</td><td class="small muted">${esc(String(c.evidence || "").slice(0, 220))}</td></tr>`;
    }).join("");
    const turnRows = turns.slice(-8).map((t) => `<tr>
      <td class="num">${esc(t.turn || "")}</td><td>${esc(t.kind || "")}</td>
      <td>${esc(t.status || "")}</td><td class="num">${esc(t.exit_code ?? "—")}</td>
      <td class="small muted">${esc(String(t.started_at || "").replace("T", " ").slice(0, 19))}</td>
      <td class="small muted">${esc(String(t.finished_at || "").replace("T", " ").slice(0, 19))}</td>
      <td class="mono small">${esc(String(t.session_id || "").slice(0, 18))}</td>
    </tr>`).join("");
    const steps = Array.isArray(res.optimization_steps) ? res.optimization_steps : [];
    const limits = Array.isArray(res.limitations) ? res.limitations : [];
    const logs = (s.logs_tail || []).slice(-100);
    const resultStatus = res.status || "";
    const resCls = String(resultStatus).toUpperCase() === "PASS" ? "live" : (String(resultStatus).toUpperCase() === "FAIL" ? "danger" : "neutral");
    return `
      <div class="req-summary" style="grid-template-columns:repeat(4,minmax(0,1fr))">
        ${kv("任务", `${esc(s.task_id || "—")}<br><span class="micro faint">${esc(s.title || "")}</span>`)}
        ${kv("状态 / 阶段", `${_hStatusBadge(s.status)}<span class="small"> ${esc(s.stage || "")}</span>`)}
        ${kv("连续会话 Session", `${esc(s.session_id || "—")}<br><span class="micro faint">${turns.length} turns · profile ${esc(s.profile_group || "")}</span>`)}
        ${kv("模型", `${esc(model.provider_id || "—")}/${esc(model.model_id || "—")}<br><span class="micro faint">${esc(model.upstream_model_id || "")}</span>`)}
        ${kv("Token 用量", `${esc(usage.modelRequestCount || 0)} req · in ${esc(usage.inputTokens || 0)} · out ${esc(usage.outputTokens || 0)}`)}
        ${kv("结果判决", resultStatus ? badge(resCls, resultStatus, false) : "—")}
        ${kv("最终 ZMX", art.final_zmx ? `<code class="small">${esc(String(art.final_zmx).split(/[\\/]/).slice(-2).join("/"))}</code>` : "—")}
        ${kv("原始资产完整性", integ.original_assets_unchanged === false ? badge("danger", "CHANGED", false) : badge("live", "PROTECTED", false))}
      </div>
      ${err}${integrityWarn}
      ${(res.summary || res.design_changes) ? `<div class="note note-info mt-12"><span><strong>Z Code 总结：</strong>${esc(String(res.summary || "").slice(0, 800))}${res.design_changes ? `<br><span class="small">${esc(String(res.design_changes).slice(0, 700))}</span>` : ""}</span></div>` : ""}
      ${turns.length ? `<details class="mt-12"><summary class="small">执行轮次（最近 ${Math.min(8, turns.length)} 次）</summary>
        <table class="prescription" style="width:100%"><thead><tr><th>轮</th><th>类型</th><th>状态</th><th>退出</th><th>开始</th><th>结束</th><th>Session</th></tr></thead><tbody>${turnRows}</tbody></table></details>` : ""}
      ${zmxRows ? `<div class="mt-12"><div class="panel-kicker">GENERATED ZMX</div>
        <table class="prescription" style="width:100%"><thead><tr><th>文件</th><th>字节</th><th>SHA256</th><th>操作</th></tr></thead><tbody>${zmxRows}</tbody></table></div>` : ""}
      ${files ? `<details class="mt-8"><summary class="small">output 产物文件（${(art.files || []).length}）</summary><div class="mt-8">${files}</div></details>` : ""}
      ${metricRows ? `<div class="mt-12"><div class="panel-kicker">真实评价指标（来自 output/harness_result.json）</div>
        <table class="prescription" style="width:100%"><thead><tr><th>指标</th><th>测量值</th><th>来源</th></tr></thead><tbody>${metricRows}</tbody></table></div>` : ""}
      ${checkRows ? `<div class="mt-12"><div class="panel-kicker">合同检查（Z Code 真实测量回报）</div>
        <table class="prescription" style="width:100%"><thead><tr><th>项</th><th>目标</th><th>测量</th><th>状态</th><th>证据</th></tr></thead><tbody>${checkRows}</tbody></table></div>` : ""}
      ${steps.length ? `<details class="mt-8"><summary class="small">优化/设计步骤（${steps.length}）</summary><ul class="small">${steps.map((x) => `<li>${esc(String(x))}</li>`).join("")}</ul></details>` : ""}
      ${limits.length ? `<div class="note note-warn mt-8"><span><strong>未解决/限制：</strong>${esc(limits.join("；"))}</span></div>` : ""}
      ${art.report_md ? `<details class="mt-12"><summary class="small">设计报告 output/report.md</summary><pre class="small" style="white-space:pre-wrap;max-height:280px;overflow:auto">${esc(art.report_md)}</pre></details>` : ""}
      <details class="mt-12" ${['RUNNING','QUEUED'].indexOf(s.status) >= 0 ? "open" : ""}><summary class="small">Z Code 实际执行过程 / 日志（最近 ${logs.length} 行）</summary>
        <pre class="small" style="white-space:pre-wrap;max-height:320px;overflow:auto">${esc(logs.join("\n"))}</pre></details>
      ${(s.pending_instructions || []).length ? `<div class="small faint mt-8">排队补充指令：${esc(s.pending_instructions.join(" | ").slice(0, 500))}</div>` : ""}`;
  }

  function renderHarnessState(s) {
    state.harness.last = s || null;
    const live = $("#harness-live");
    if (live) live.innerHTML = harnessLiveHTML(s || {});
    const badgeEl = $("#harness-badge");
    if (badgeEl) badgeEl.textContent = (s && s.status) || "IDLE";
    const stop = $("#harness-stop");
    if (stop) stop.disabled = !s || s.status !== "RUNNING";
    const cont = $("#harness-continue");
    if (cont) cont.disabled = !s || s.status === "RUNNING";
  }

  function harnessStorageKey() {
    return `oda.harness.task:${(P.project && P.project.id) || "draft"}`;
  }

  function harnessStart(text) {
    const bridge = window.odaDesktop;
    if (!bridge || typeof bridge.startHarnessTask !== "function") {
      setHarnessStatus("桌面桥接不支持 Z Code Harness", true);
      return;
    }
    const prompt = String(text || "").trim();
    if (!prompt) { setHarnessStatus("请先描述完整的光学设计任务", true); return; }
    state.harness.draft = prompt;
    setHarnessStatus("正在准备独立工作区并启动真实 Z Code CLI…");
    try {
      bridge.startHarnessTask(prompt, (raw) => {
        let r = {};
        try { r = JSON.parse(raw || "{}"); } catch (e) { r = { ok: false, error: String(e) }; }
        if (!r.ok) {
          setHarnessStatus("启动失败：" + (r.error || "未知错误"), true);
          toast("Z Code 任务未启动：" + (r.error || "未知错误"));
          return;
        }
        state.harness.taskId = r.task_id;
        try { sessionStorage.setItem(harnessStorageKey(), r.task_id); } catch (e) {}
        setHarnessStatus(`已启动 Z Code 任务 ${r.task_id}`);
        if (r.state) renderHarnessState(r.state);
        pollHarness();
      });
    } catch (e) {
      setHarnessStatus("启动失败：" + String(e), true);
    }
  }

  function pollHarness() {
    if (state.harness.timer) clearInterval(state.harness.timer);
    const tick = () => {
      const tid = state.harness.taskId;
      const bridge = window.odaDesktop;
      if (!tid || !bridge || typeof bridge.getHarnessState !== "function") return;
      try {
        bridge.getHarnessState(tid, (raw) => {
          let r = {};
          try { r = JSON.parse(raw || "{}"); } catch (e) { return; }
          if (!r.ok) return;
          const s = r.state || {};
          renderHarnessState(s);
          const bits = [s.status || "—"];
          if (s.stage) bits.push(s.stage);
          if (s.session_id) bits.push(s.session_id);
          if (s.error && s.error.message) bits.push("错误：" + String(s.error.message).slice(0, 160));
          setHarnessStatus(bits.join(" · "), ["FAILED", "INTERRUPTED"].indexOf(s.status) >= 0);
          if (["SUCCEEDED", "FAILED", "STOPPED", "INTERRUPTED"].indexOf(s.status) >= 0) {
            if (state.harness.timer) { clearInterval(state.harness.timer); state.harness.timer = null; }
          }
        });
      } catch (e) { /* transient bridge error */ }
    };
    tick();
    state.harness.timer = setInterval(tick, 1500);
  }

  function restoreHarness() {
    if (state.harness.timer) return;
    let saved = "";
    try { saved = sessionStorage.getItem(harnessStorageKey()) || ""; } catch (e) {}
    const bridge = window.odaDesktop;
    if (saved) {
      state.harness.taskId = saved;
      pollHarness();
      return;
    }
    if (bridge && typeof bridge.getLatestHarnessState === "function") {
      try {
        bridge.getLatestHarnessState((raw) => {
          let r = {};
          try { r = JSON.parse(raw || "{}"); } catch (e) { return; }
          const s = (r && r.state) || {};
          if (!r.ok || !s.task_id) return;
          state.harness.taskId = s.task_id;
          try { sessionStorage.setItem(harnessStorageKey(), s.task_id); } catch (e) {}
          renderHarnessState(s);
          pollHarness();
        });
      } catch (e) { /* no persisted task */ }
    }
  }

  function bindHarness() {
    const panel = $("#harness-panel");
    if (!panel) return;
    const req = $("#harness-request");
    if (req) req.addEventListener("input", () => { state.harness.draft = req.value || ""; });
    $("#harness-start")?.addEventListener("click", () => harnessStart(($("#harness-request") || {}).value || ""));
    $("#harness-example")?.addEventListener("click", () => {
      const ta = $("#harness-request");
      if (!ta) return;
      ta.value = "基于当前显微物镜 Seed 与 REV10 设计合同，自主完成结构分析、知识检索、评价函数与真实 Zemax 优化，输出可打开的最终 ZMX、真实评价指标和设计报告；如性能未达合同阈值请如实报告。";
      state.harness.draft = ta.value;
      ta.focus();
    });
    $("#harness-stop")?.addEventListener("click", () => {
      const tid = state.harness.taskId, bridge = window.odaDesktop;
      if (!tid || !bridge || typeof bridge.stopHarnessTask !== "function") {
        setHarnessStatus("没有正在运行的任务", true); return;
      }
      setHarnessStatus("正在停止当前 Z Code CLI 进程…");
      bridge.stopHarnessTask(tid, (raw) => {
        let r = {}; try { r = JSON.parse(raw || "{}"); } catch (e) {}
        if (r.state) renderHarnessState(r.state);
        setHarnessStatus(r.ok ? "已停止任务；可修改指令后点击“继续任务”恢复同一会话" : ("停止失败：" + (r.error || "")), !r.ok);
        if (r.ok) pollHarness();
      });
    });
    $("#harness-continue")?.addEventListener("click", () => {
      const tid = state.harness.taskId, bridge = window.odaDesktop;
      if (!tid || !bridge || typeof bridge.continueHarnessTask !== "function") {
        setHarnessStatus("没有可继续的任务", true); return;
      }
      const extra = (($("#harness-followup") || {}).value || "").trim();
      setHarnessStatus("正在恢复同一 Z Code 会话…");
      bridge.continueHarnessTask(tid, extra, (raw) => {
        let r = {}; try { r = JSON.parse(raw || "{}"); } catch (e) {}
        if (!r.ok) { setHarnessStatus("继续失败：" + (r.error || ""), true); return; }
        setHarnessStatus("已继续任务");
        if (r.state) renderHarnessState(r.state);
        pollHarness();
      });
    });
    $("#harness-send")?.addEventListener("click", () => {
      const tid = state.harness.taskId, bridge = window.odaDesktop;
      const ta = $("#harness-followup");
      const text = (ta && ta.value || "").trim();
      if (!tid || !bridge || typeof bridge.sendHarnessInstruction !== "function") {
        setHarnessStatus("请先启动任务", true); return;
      }
      if (!text) { setHarnessStatus("请输入补充指令", true); return; }
      bridge.sendHarnessInstruction(tid, text, (raw) => {
        let r = {}; try { r = JSON.parse(raw || "{}"); } catch (e) {}
        if (!r.ok) { setHarnessStatus("发送失败：" + (r.error || ""), true); return; }
        if (ta) ta.value = "";
        setHarnessStatus(r.queued ? "补充指令已排队，当前轮结束后自动执行" : "已向同一 Z Code 会话发送补充指令");
        if (r.state) renderHarnessState(r.state);
        pollHarness();
      });
    });
    $("#harness-refresh")?.addEventListener("click", () => {
      const tid = state.harness.taskId, bridge = window.odaDesktop;
      if (!tid || !bridge || typeof bridge.getHarnessState !== "function") return;
      bridge.getHarnessState(tid, (raw) => {
        let r = {}; try { r = JSON.parse(raw || "{}"); } catch (e) {}
        if (r.ok && r.state) renderHarnessState(r.state);
      });
    });
    if (panel.dataset.harnessClickBound !== "1") {
      panel.dataset.harnessClickBound = "1";
      panel.addEventListener("click", (e) => {
        const b = e.target.closest("[data-harness-open]");
        if (!b) return;
        const bridge = window.odaDesktop;
        if (!bridge || typeof bridge.openHarnessPath !== "function") return;
        const tid = state.harness.taskId;
        bridge.openHarnessPath(tid, b.dataset.harnessOpen, (ok) => {
          if (!ok) toast("无法打开文件（请检查路径）");
        });
      });
    }
  }

  window.odaHarnessChanged = (tid) => {
    if (state.harness.taskId === tid) pollHarness();
  };

  function autoDesignPanelHTML() {
    return `<section class="panel" style="margin-bottom:16px" id="auto-design-panel">
      <div class="panel-head"><div><div class="panel-kicker">AUTONOMOUS LOOP</div>
        <div class="panel-title">自主设计：Contract → Agent 计划 → ZOS-API 优化 → 独立复测 → 监督决策</div></div>
        <span class="badge badge-neutral" id="auto-design-badge">IDLE</span></div>
      <div class="panel-body">
        <div class="small muted">设计合同冻结 → Prompt Compiler → Z Code CLI 生成声明式计划 → ZOS-API Worker 生成候选 ZMX →
          独立 OpticStudio 复测 + Optiland 对照 → 合同评价 → Supervisor 多轮决策（ACCEPT / REJECT / CONTINUE / STOP）。
          Seed 只读，盖玻片厚度固定，候选按血缘保存，不覆盖历史版本。</div>
        <div class="mt-12 row" style="gap:8px;flex-wrap:wrap">
          <button class="btn btn-primary" type="button" id="auto-design-start" data-act="auto-design">开始自动设计</button>
          <button class="btn btn-secondary" type="button" id="auto-design-pause">暂停（轮次边界）</button>
          <button class="btn btn-secondary" type="button" id="auto-design-resume" hidden>恢复运行</button>
          <button class="btn btn-ghost" type="button" id="auto-design-cancel">取消本次运行</button>
          <button class="btn btn-ghost" type="button" id="auto-design-compare">对比候选</button>
        </div>
        <div class="small mt-12" id="auto-design-status">未启动。启动前会冻结 Seed 哈希、合同 REV、可优化变量白名单与轮次预算。</div>
        <div class="mt-12" id="auto-design-live"></div>
      </div></section>`;
  }

  function setAutoDesignStatus(msg, isError) {
    const el = $("#auto-design-status");
    if (!el) return;
    el.textContent = msg;
    el.style.color = isError ? "#c0392b" : "";
  }

  function _adNum(v, digits = 4) {
    if (v === null || v === undefined || v === "" || !Number.isFinite(Number(v))) return "—";
    return Number(v).toFixed(digits);
  }

  function autoDesignLiveHTML(s) {
    const cand = s.candidate || {}, dec = s.decision || {}, ev = s.evaluation || {};
    const u = ev.unified || {}, cli = s.cli || {}, budget = s.budget || {};
    const rounds = s.rounds || [], used = budget.consumed || {}, limits = budget.limits || {};
    const reserved = budget.reserved || {}, avail = budget.available || {};
    const bshow = (k) => `${used[k] || 0}/${limits[k] ?? "—"}（预留 ${reserved[k] || 0}，可用 ${avail[k] ?? "—"}）`;
    const status = u.overall_status || u.evaluation_status || (rounds[rounds.length - 1] || {}).contract_status || "—";
    const kv = (k, v) => `<div class="req-stat"><div class="req-stat-label">${esc(k)}</div><div class="small ink" style="margin-top:4px;line-height:1.45">${v}</div></div>`;
    const mc = cli.model_check || {};
    const best = s.best_candidate || {};
    const rows = rounds.map((r) => {
      const m = r.measured || {};
      const rms = (m.rms_worst_um || {}).value;
      const mtf = (m.mtf_at_req_T_worst || m.mtf50_T_worst || {}).value;
      const wd = (m.working_distance_mm || {}).value;
      const cls = r.decision_action === "ACCEPT" ? "live" : (r.decision_action === "REJECT" ? "danger" : "neutral");
      return `<tr>
        <td class="num">${esc(r.round || "")}</td>
        <td class="td-strong">${esc(r.candidate_id || "—")}</td>
        <td>${esc(r.plan_profile || "—")}</td>
        <td class="num">${_adNum(rms, 2)}</td>
        <td class="num">${_adNum(mtf, 4)}</td>
        <td class="num">${_adNum(wd, 4)}</td>
        <td class="num">${_adNum(r.merit_initial, 5)} → ${_adNum(r.merit_final, 5)}</td>
        <td>${badge(cls, r.decision_action || "—", false)}</td>
        <td>${esc(r.contract_status || "—")}</td>
      </tr>`;
    }).join("");
    const logs = (s.log_tail || []).slice(-8);
    const err = s.error && s.error.message
      ? `<div class="note note-warn mt-12"><span><strong>错误（${esc(s.error.stage || "")}）：</strong>${esc(String(s.error.message).slice(0, 500))}</span></div>` : "";
    const rec = s.recovery || {};
    const recoveryNote = (rec.events || []).length
      ? `<div class="small faint mt-8">自动恢复记录：${esc((rec.events || []).slice(-3).map((e) => e.event || JSON.stringify(e)).join("；"))}</div>` : "";
    return `
      <div class="req-summary" style="grid-template-columns:repeat(4,minmax(0,1fr))">
        ${kv("当前任务", `${esc(s.task_id || "—")}<br><span class="micro faint">${esc(s.run_id || "")}</span>`)}
        ${kv("当前阶段", `${esc(s.state || "—")}${s.stage ? " / " + esc(s.stage) : ""}`)}
        ${kv("当前轮次", `${esc(s.round || 0)} / ${esc(s.max_rounds || 1)}`)}
        ${kv("Agent 状态", `${esc(cli.status || "—")}${mc.status ? " · " + esc(mc.status) : ""}`)}
        ${kv("当前 Merit", `${_adNum(cand.merit_initial, 5)} → ${_adNum(cand.merit_final, 5)}`)}
        ${kv("候选数量", `${rounds.filter((r) => r.candidate_id).length} · 当前 ${esc(cand.candidate_id || "—")}`)}
        ${kv("当前最佳", `${esc(best.candidate_id || "—")}<span class="micro faint"> ${esc(best.basis || "")}</span>`)}
        ${kv("评价状态", `${esc(status)} · MTF ${esc(u.mtf_status || "—")}`)}
        ${kv("决策结果", `${esc(dec.action || "—")} · ${esc(dec.design_status || "—")} / ${esc(dec.workflow_status || "—")}`)}
        ${kv("预算状态（已耗/上限）", `LLM ${esc(bshow("llm_requests"))}<br>Opt ${esc(bshow("optimizations"))}<br>Eval ${esc(bshow("evaluations"))}`)}
        ${kv("Seed 门禁", `${esc((s.seed_check || {}).status || "—")}${(s.seed_check || {}).gate ? " · " + esc(s.seed_check.gate) : ""}`)}
        ${kv("检索/输入", `合同 REV ${esc(s.contract_rev || 0)} · ${esc((s.optimizable || {}).n || 0)} 变量`)}
      </div>
      ${(dec.reasons || []).length ? `<div class="note note-warn mt-12"><span>${esc((dec.reasons || []).slice(0, 4).join("；"))}</span></div>` : ""}
      ${err}${recoveryNote}
      <div class="mt-12" id="auto-design-rounds">
        ${rounds.length ? `<table class="prescription" style="width:100%">
          <thead><tr><th>轮次</th><th>候选</th><th>策略</th><th>RMS µm</th><th>MTF</th><th>WD mm</th><th>Merit</th><th>决策</th><th>合同</th></tr></thead>
          <tbody>${rows}</tbody></table>` : `<div class="small muted">尚无已完成轮次。首轮将读取 Seed、生成计划并调用真实 Zemax。</div>`}
      </div>
      ${logs.length ? `<details class="mt-12"><summary class="small">运行日志（最近 ${logs.length} 行）</summary><pre class="small" style="white-space:pre-wrap;max-height:180px;overflow:auto">${esc(logs.join("\n"))}</pre></details>` : ""}`;
  }

  function renderAutoDesignState(s) {
    const live = $("#auto-design-live");
    if (live) live.innerHTML = autoDesignLiveHTML(s || {});
    const badgeEl = $("#auto-design-badge");
    if (badgeEl) badgeEl.textContent = (s && s.state) || "IDLE";
    const paused = !!s && s.state === "PAUSED";
    const resume = $("#auto-design-resume");
    if (resume) resume.hidden = !paused;
    const pause = $("#auto-design-pause");
    if (pause) pause.disabled = !s || paused || ["DECIDED", "FAILED", "CANCELLED"].indexOf(s.state) >= 0;
  }

  function bindAutoDesign() {
    const start = $("#auto-design-start");
    if (start) start.addEventListener("click", () => {
      const bridge = window.odaDesktop;
      if (!bridge || typeof bridge.startAutoDesign !== "function") {
        setAutoDesignStatus("桌面桥接不可用：无法启动真实 CLI", true);
        return;
      }
      const c = selectedCandidate();
      const cid = (c && c.id && String(c.id).indexOf("cand_") === 0) ? c.id : "";
      setAutoDesignStatus("正在冻结合同/Seed 并编译提示词…");
      try {
        bridge.startAutoDesign(cid, (raw) => {
          let res = {};
          try { res = JSON.parse(raw || "{}"); } catch (e) { res = { ok: false, error: String(e) }; }
          if (!res.ok) {
            setAutoDesignStatus("启动失败：" + (res.error || "未知错误"), true);
            toast("自动设计未启动：" + (res.error || "未知错误"));
            return;
          }
          state.autoDesign.runId = res.run_id;
          try { sessionStorage.setItem(autoDesignKey(), res.run_id); } catch (e) {}
          setAutoDesignStatus(`已启动 run ${res.run_id} · task ${res.task_id}`);
          pollAutoDesign();
        });
      } catch (e) {
        setAutoDesignStatus("启动失败：" + String(e), true);
      }
    });
    const cancel = $("#auto-design-cancel");
    if (cancel) cancel.addEventListener("click", () => {
      const rid = state.autoDesign.runId;
      if (!rid || !window.odaDesktop || typeof window.odaDesktop.cancelAutoDesign !== "function") {
        setAutoDesignStatus("没有正在跟踪的运行", true);
        return;
      }
      let ok = false;
      try { window.odaDesktop.cancelAutoDesign(rid, (v) => { ok = !!v; }); } catch (e) { ok = false; }
      setAutoDesignStatus(ok ? "已请求取消" : "取消请求已发出（以运行状态为准）");
    });
    const pause = $("#auto-design-pause");
    if (pause) pause.addEventListener("click", () => {
      const rid = state.autoDesign.runId;
      if (!rid || !window.odaDesktop || typeof window.odaDesktop.pauseAutoDesign !== "function") {
        setAutoDesignStatus("桌面桥接不支持暂停", true);
        return;
      }
      try {
        window.odaDesktop.pauseAutoDesign(rid, (raw) => {
          let res = {}; try { res = JSON.parse(raw || "{}"); } catch (e) {}
          if (!res.ok) { setAutoDesignStatus("暂停未生效：" + (res.error || ""), true); return; }
          setAutoDesignStatus("已请求暂停（当前轮次结束后生效，可在轮次边界恢复）");
        });
      } catch (e) { setAutoDesignStatus("暂停请求失败：" + String(e), true); }
    });
    const resume = $("#auto-design-resume");
    if (resume) resume.addEventListener("click", () => {
      const rid = state.autoDesign.runId;
      if (!rid || !window.odaDesktop || typeof window.odaDesktop.resumeAutoDesign !== "function") {
        setAutoDesignStatus("桌面桥接不支持恢复", true);
        return;
      }
      try {
        window.odaDesktop.resumeAutoDesign(rid, (raw) => {
          let res = {}; try { res = JSON.parse(raw || "{}"); } catch (e) {}
          if (!res.ok) { setAutoDesignStatus("恢复失败：" + (res.error || ""), true); return; }
          setAutoDesignStatus("已恢复运行");
          pollAutoDesign();
        });
      } catch (e) { setAutoDesignStatus("恢复请求失败：" + String(e), true); }
    });
    const compare = $("#auto-design-compare");
    if (compare) compare.addEventListener("click", () => {
      const el = $("#auto-design-rounds");
      if (el && el.scrollIntoView) el.scrollIntoView({ block: "nearest", behavior: "smooth" });
      location.hash = "#/iteration";
    });
  }

  function autoDesignKey() {
    return `oda.autoDesign.run:${(P.project && P.project.id) || "draft"}`;
  }

  function restoreAutoDesign() {
    if (state.autoDesign.timer) return;
    let saved = "";
    try { saved = sessionStorage.getItem(autoDesignKey()) || ""; } catch (e) {}
    if (saved) {
      state.autoDesign.runId = saved;
      pollAutoDesign();
      return;
    }
    const bridge = window.odaDesktop;
    if (bridge && typeof bridge.getLatestAutoDesignState === "function") {
      try {
        bridge.getLatestAutoDesignState((raw) => {
          let r = {};
          try { r = JSON.parse(raw || "{}"); } catch (e) { return; }
          const s = (r && r.state) || {};
          if (!r.ok || !s.run_id) return;
          state.autoDesign.runId = s.run_id;
          try { sessionStorage.setItem(autoDesignKey(), s.run_id); } catch (e) {}
          pollAutoDesign();
        });
      } catch (e) { /* no persisted run: keep panel idle */ }
    }
  }

  function pollAutoDesign() {
    if (state.autoDesign.timer) clearInterval(state.autoDesign.timer);
    const tick = () => {
      const rid = state.autoDesign.runId;
      const bridge = window.odaDesktop;
      if (!rid || !bridge || typeof bridge.getAutoDesignState !== "function") return;
      try {
        bridge.getAutoDesignState(rid, (raw) => {
          let r = {};
          try { r = JSON.parse(raw || "{}"); } catch (e) { return; }
          const s = (r && r.state) || {};
          if (!s.state) return;
          const dec = s.decision || {};
          renderAutoDesignState(s);
          const parts = [s.state];
          if (s.stage) parts.push(s.stage);
          if (s.round) parts.push(`轮 ${s.round}/${s.max_rounds || 1}`);
          if (dec.workflow_status) parts.push(dec.workflow_status + "/" + (dec.design_status || ""));
          if (dec.action) parts.push("决策 " + dec.action);
          if (s.error && s.error.message) parts.push("错误：" + String(s.error.message).slice(0, 160));
          setAutoDesignStatus(parts.join(" · "), s.state === "FAILED");
          if (["DECIDED", "FAILED", "CANCELLED", "PAUSED"].indexOf(s.state) >= 0) {
            if (state.autoDesign.timer) { clearInterval(state.autoDesign.timer); state.autoDesign.timer = null; }
            const cand = s.candidate || {};
            if (s.state !== "PAUSED") {
              toast(`自动设计结束：${s.state}` + (dec.action ? ` · ${dec.action}` : "")
                + (cand.candidate_id ? ` · ${cand.candidate_id}` : ""));
            }
            if (s.state === "DECIDED") {
              // Refresh the project payload once so Candidate Manager and
              // Evaluations reflect this run, while the persisted run state is
              // restored into the autonomous panel above.
              const flagKey = `oda.autoDesign.refreshed:${rid}`;
              let refreshed = false;
              try { refreshed = !!sessionStorage.getItem(flagKey); } catch (e) {}
              const pid = (P.project && P.project.id) || "";
              if (!refreshed && pid && bridge && typeof bridge.openProject === "function") {
                try { sessionStorage.setItem(flagKey, "1"); } catch (e) {}
                setTimeout(() => bridge.openProject(pid), 700);
              }
            }
          }
        });
      } catch (e) { /* transient bridge error: keep polling */ }
    };
    tick();
    state.autoDesign.timer = setInterval(tick, 3000);
  }

  const A_TABS = [
    ["overview", "总览"], ["mtf", "MTF"], ["spot", "点列图"], ["wavefront", "波前"],
    ["field", "场曲"], ["distortion", "畸变"], ["ri", "相对照度"], ["layout", "光学结构"],
  ];
  let analysisMountObserver = null;
  function stopAnalysisMounts() {
    analysisMountObserver?.disconnect();
    analysisMountObserver = null;
  }
  function selectAnalysisTab(tab) {
    state.analysis.tab = tab || "overview";
    refreshAnalysisBody();
    const nav = $(".analysis-nav");
    if (nav && (state.analysis.tab !== "overview" || nav.getBoundingClientRect().top <= 66)) nav.scrollIntoView({ behavior: "instant", block: "start" });
  }

  function analysisVisibleMtfFields(v) {
    const n = (v.mtf && v.mtf.fields || []).length;
    let arr = Array.isArray(state.analysis.fields)
      ? state.analysis.fields.filter((i) => Number.isInteger(i) && i >= 0 && i < n) : [];
    if (!arr.length) arr = Array.from({ length: n }, (_, i) => i);
    return arr;
  }
  function rawFcdSeries(v) {
    const f = v.fcd || {};
    if (Array.isArray(f.series) && f.series.length) return f.series;
    if ((f.height_mm || []).length) {
      const wls = (v.system && v.system.wavelengths) || [];
      const pri = wls.find((w) => w.primary) || wls[0] || {};
      return [{
        series_index: 0, field_coordinate: f.field_coordinate, field_unit: f.field_unit,
        description: f.description || "", wavelength_nm: f.wavelength_nm || pri.nm,
        is_primary: true, height_mm: f.height_mm || [], tangential_shift_mm: f.tangential_shift_mm || [],
        sagittal_shift_mm: f.sagittal_shift_mm || [], distortion_pct: f.distortion_pct || [],
      }];
    }
    return [];
  }
  function analysisFcdSeries(v, kind) {
    // Optiland bundles can contain measured distortion without focal shifts.
    const keys = kind === "distortion" ? ["distortion_pct"] : ["tangential_shift_mm", "sagittal_shift_mm"];
    return rawFcdSeries(v).filter((s) => {
      const h = s.height_mm;
      return Array.isArray(h) && keys.every((k) => s[k]?.length === h.length)
        && h.some((y, i) => Number.isFinite(y) && keys.every((k) => Number.isFinite(s[k][i])));
    });
  }
  function fcdFieldAxis(v, s) {
    // Legacy Optiland exports used a normalized axis in the height_mm column.
    // Physical coordinates in new exports have explicit units.
    if (s?.field_coordinate === "physical") {
      if (s.field_unit === "deg") return { label: "视场角", unit: "°", title: "视场角 / °", csv: "field_angle_deg" };
      if (s.field_unit === "mm") return { label: "视场高度", unit: "mm", title: "视场高度 / mm", csv: "field_height_mm" };
    }
    if (s?.field_coordinate === "normalized" || (!s?.field_coordinate &&
        /optiland/i.test(engineName(v)) && Math.max(...(s?.height_mm || [])) === 1)) {
      return { label: "归一化视场", unit: "", title: "归一化视场", csv: "field_normalized" };
    }
    return fieldAxis(v);
  }
  function analysisSelectedFcd(v, kind) {
    const list = analysisFcdSeries(v, kind);
    if (!list.length) return null;
    let sel = state.analysis.fcdWave;
    if (sel === "primary" || sel == null) {
      return list.find((s) => s.is_primary) || list[0];
    }
    const idx = Number(sel);
    return list.find((s) => Number(s.series_index) === idx) || list.find((_, i) => i === idx) || list[0];
  }
  function analysisWavefrontGrid(v) {
    const grids = (v.wavefront && v.wavefront.grids) || [];
    return grids.find((g) => g?.values?.some((row) => Array.isArray(row) && row.some(Number.isFinite))) || null;
  }
  function analysisMissingReason(v, kind) {
    const bf = v.backfill || {};
    if (bf.reason) return `上次采集提示 · ${bf.reason}`;
    if (kind === "wavefront") return "当前版本尚未保存真实二维波前网格（ZOS-API IDataGrid.Values）。";
    if (kind === "ri") return "当前版本尚未采集 Relative Illumination 真实分析数据。";
    if (kind === "spot") return "当前版本没有真实点列散射点数据。";
    return "该版本缺少对应分析数据。";
  }
  function primaryWavelengthLabel(v) {
    const w = ((v.system && v.system.wavelengths) || []).find((q) => q.primary) || ((v.system && v.system.wavelengths) || [])[0];
    return w ? `${Number(w.nm).toFixed(2)} nm` : "主波长";
  }
  function analysisMissingBox(v, kind, title) {
    const reason = analysisMissingReason(v, kind);
    return `<div class="ov-missing">
      <div class="ov-missing-title">${esc(title || "分析数据缺失")}</div>
      <div class="ov-missing-text">${esc(reason)}</div>
      <div class="ov-missing-actions">
        <button type="button" class="btn btn-secondary btn-sm" data-backfill-retry="${esc(v.version_id || "")}">重试 / 异步补齐真实分析</button>
        <span class="micro faint">使用 ZOS-API 计算缺失项；开源 Optiland 暂不支持波前网格/相对照度。</span>
      </div>
    </div>`;
  }

  function viewAnalysis() {
    if (!hasData()) return analysisEmpty();
    const v = versionData();
    const fno = (v.metrics.first_order || {}).working_fno;
    const worst = worstSpot(v);
    const m50 = mtfWorst(v);
    const dist = maxDist(v);
    const track = v.metrics.total_track_mm;
    const older = (P.versions || []).filter(x => x.version_id && ![OPT.version_id,BASE?.version_id].includes(x.version_id));
    const verOptions = `
      <option value="optimized" ${state.version === "optimized" ? "selected" : ""}>${esc(OPT.label || OPT.version_id)} · 当前最终版本</option>
      ${BASE ? `<option value="baseline" ${state.version === "baseline" ? "selected" : ""}>${esc(BASE.label || BASE.version_id)} · 基线版本</option>` : ""}
      ${older.map(x => `<option value="history:${esc(x.version_id)}" ${state.version === "history:" + x.version_id ? "selected" : ""}>${esc(x.label || x.version_id)} · 历史版本</option>`).join("")}`;
    return `
      ${pageHead("04", "IMAGING ANALYSIS", "成像分析",
        "选择图表查看采样数据、放大局部或导出结果。",
        `<label class="sr-only" for="version-select">选择版本</label>
         <select class="select" id="version-select">${verOptions}</select>
         <button class="btn btn-primary" id="optimize-targeted">专项性能优化</button>
         <button class="btn btn-secondary" id="optimize-review">综合检查与进一步优化</button>
         <button class="btn btn-secondary" type="button" id="export-analysis">${iconDownload()} 导出分析摘要</button>`)}
      ${contractGateHTML() ? `<details class="analysis-gate"><summary>需求合同未确认 · 暂不判定达标情况</summary>${contractGateHTML()}</details>` : ""}
      ${window.ODAStudio?.comparison(v) || ""}
      <div id="backfill-status" class="small muted" role="status" hidden></div>
      <div class="metric-strip" aria-label="关键指标">
        <div class="metric"><div class="metric-label">EFL</div><div class="metric-value">${fmt((v.metrics.first_order || {}).efl, 2)}<span class="metric-unit">mm</span></div><div class="metric-delta">${snum("efl_mm") !== null ? `需求 ${fmt(snum("efl_mm"), 2)}` : "设计值未设定"}</div></div>
        <div class="metric"><div class="metric-label">F/# working</div><div class="metric-value">${fmt(fno, 2)}</div><div class="metric-delta">EPD ${fmt((v.metrics.first_order || {}).epdi, 2)} mm</div></div>
        <div class="metric"><div class="metric-label">RMS Spot（最差）</div><div class="metric-value">${fmt(worst, 2)}<span class="metric-unit">µm</span></div>${targetMetricDelta(worst, "rms", true) || metricDelta(worst, BASE ? worstSpot(BASE) : null, true)}</div>
        <div class="metric"><div class="metric-label">MTF@50 T（最差）</div><div class="metric-value">${fmt(m50, 3)}</div>${targetMetricDelta(m50, "mtf50", false) || metricDelta(m50, BASE ? mtfWorst(BASE) : null, false)}</div>
        <div class="metric"><div class="metric-label">畸变（最大）</div><div class="metric-value">${fmt(dist, 3)}<span class="metric-unit">%</span></div>${targetMetricDelta(dist, "distortion", true) || metricDelta(dist, BASE ? maxDist(BASE) : null, true)}</div>
        <div class="metric"><div class="metric-label">总长</div><div class="metric-value">${fmt(track, 2)}<span class="metric-unit">mm</span></div>${targetMetricDelta(track, "track", true) || `<span class="metric-delta">未设定目标</span>`}</div>
      </div>
      ${analysisNavHTML(v)}
      <div id="analysis-body">${analysisBodyHTML(v)}</div>
      <details class="analysis-diagnosis"><summary>像差诊断与优化建议 · 本地规则</summary>${diagnosisHTML(v)}</details>
      ${window.odaBundlesHTML ? window.odaBundlesHTML() : ""}`;
  }

  function analysisNavHTML(v) {
    return `<nav class="analysis-nav" aria-label="成像分析导航">
      ${A_TABS.map(([id, label]) => `<button type="button" class="analysis-nav-btn ${state.analysis.tab === id ? "active" : ""}" data-analysis-tab="${id}">${label}</button>`).join("")}
      <span class="analysis-nav-ver">${esc(v.version_id || "")} · ${esc(shortSha(v.sha256))}</span>
    </nav>`;
  }

  function analysisBodyHTML(v) {
    return state.analysis.tab === "overview" ? analysisOverviewHTML(v) : analysisDetailHTML(v, state.analysis.tab);
  }

  function analysisOverviewHTML(v) {
    const mtfMax = v.mtf && v.mtf.max_freq_lpmm;
    const nf = (v.mtf && v.mtf.fields || []).length;
    const nSpot = (v.spot || []).length;
    const nWaves = ((v.system && v.system.wavelengths) || []).length;
    const wfGrid = analysisWavefrontGrid(v);
    const ri = v.relative_illumination || {};
    const fcd = analysisSelectedFcd(v, "field");
    const distortion = analysisSelectedFcd(v, "distortion");
    const axis = fieldAxis(v);
    const comp = [
      ["MTF", !!(v.mtf && v.mtf.fields && v.mtf.fields.length)],
      ["点列", !!(v.spot_points && v.spot_points.length)],
      ["波前", !!wfGrid],
      ["场曲", !!fcd], ["畸变", !!distortion],
      ["相对照度", !!ri.available],
      ["3D 结构", !!(v.view3d && v.view3d.solids && v.view3d.solids.length)],
    ];
    const mtfMissing = !(v.mtf && v.mtf.fields && v.mtf.fields.length);
    const spotMissing = !nSpot || !v.spot_points || !v.spot_points.length;
    const spotBodies = (v.spot || []).map((f, i) => {
      const rms = ((v.metrics && v.metrics.spot_rms_um) || []).find((x) => x.field === f.field)?.rms_um;
      return `<div class="ov-spot-cell"><div class="ov-spot-cap"><span>${esc(fieldShort(v, i, ""))}</span><span class="faint">RMS ${fmt(rms, 2)} µm</span></div><div class="ov-chart ov-spot-chart" data-ov-mount="spot" data-spot-field="${i}"></div></div>`;
    }).join("");
    const bodies = {
      mtf: mtfMissing ? analysisMissingBox(v, "mtf", "MTF 数据缺失") : `<div class="ov-chart" data-ov-mount="mtf"></div>`,
      spot: spotMissing ? analysisMissingBox(v, "spot", "点列图数据缺失") : `<div class="ov-spot-grid">${spotBodies}</div>`,
      wavefront: wfGrid ? `<div class="ov-chart" data-ov-mount="wavefront"></div>` : analysisMissingBox(v, "wavefront", "波前二维网格缺失"),
      field: fcd ? `<div class="ov-chart" data-ov-mount="field"></div>` : analysisMissingBox(v, "field", "场曲数据缺失"),
      distortion: distortion ? `<div class="ov-chart" data-ov-mount="distortion"></div>` : analysisMissingBox(v, "distortion", "畸变数据缺失"),
      ri: ri.available ? `<div class="ov-chart" data-ov-mount="ri"></div>` : analysisMissingBox(v, "ri", "相对照度未采集"),
      layout: (v.view3d && v.view3d.solids && v.view3d.solids.length) ? `<div class="ov-chart ov-layout-preview" data-ov-mount="layout"></div>` : '<div class="ov-missing-inline">缺少真实三维结构数据</div>',
    };
    const card = (id, title, sub, readout, bodyId, extra, bodyClass) => `
      <article class="ov-card ${extra || ""}" data-open-analysis="${id}" tabindex="0" role="button" aria-label="打开 ${esc(title)} 独立分析页面">
        <div class="ov-card-head">
          <div><div class="panel-kicker">${esc(id.toUpperCase())}</div><div class="ov-card-title">${esc(title)}</div><div class="ov-card-sub">${esc(sub)}</div></div>
          <div class="ov-card-right"><span class="ov-readout">${readout || ""}</span><span class="ov-arrow">↗</span></div>
        </div>
        <div class="ov-card-body ${bodyClass || ""}" id="${bodyId}">${bodies[id] || ""}</div>
      </article>`;
    return `
      <div class="analysis-meta">
        <span>当前版本 <b>${esc(v.version_id || "")}</b></span>
        <span>SHA256 <code>${esc(shortSha(v.sha256))}</code></span>
        <span>采集 ${esc(captured(v))}</span>
        <span>引擎 ${esc(engineName(v))}</span>
        <span class="analysis-complete">${comp.map(([k, ok]) => `<span class="data-pill ${ok ? "ok" : "missing"}">${esc(k)} ${ok ? "✓" : "缺"}</span>`).join("")}</span>
      </div>
      <div class="ov-grid">
        ${card("mtf", "全视场 MTF", `实际采集 0–${mtfMax != null ? fmt(mtfMax, 1) : "—"} lp/mm · ${nf} 视场 · T/S`,
          mtfMissing ? "缺失" : `MTF@50 最差 <b>${fmt(mtfWorst(v), 3)}</b>`, "ov-mtf", "", mtfMissing ? "ov-missing-wrap" : "")}
        ${card("spot", "点列图 Spot Diagram", `${nSpot} 视场 × ${nWaves} 波长 · ${v.spot_meta?.points_available ? "光线交点" : "布局采样预览"}`,
          spotMissing ? "点集缺失" : `最差 RMS <b>${fmt(worstSpot(v), 2)} µm</b>`, "ov-spot", "", spotMissing ? "ov-missing-wrap" : "")}
        ${card("wavefront", "波前 Wavefront", wfGrid ? `${wfGrid.Nx}×${wfGrid.Ny} 网格 · ${wfGrid.valid_count || 0} 有效点 · 单位 λ` : "二维网格未保存",
          wfGrid ? `RMS <b>${v.metrics.wavefront_rms_waves != null ? Number(v.metrics.wavefront_rms_waves).toFixed(4) : "—"} λ</b>` : "缺失", "ov-wavefront", "", wfGrid ? "" : "ov-missing-wrap")}
        ${card("field", "场曲 Field Curvature", fcd ? `${fcd.wavelength_nm ? Number(fcd.wavelength_nm).toFixed(2) + " nm" : primaryWavelengthLabel(v)} · Tan / Sag 位移（mm）` : "场曲数据缺失",
          fcd ? "切换波长查看" : "缺失", "ov-field", "", fcd ? "" : "ov-missing-wrap")}
        ${card("distortion", "畸变 Distortion", distortion ? `${distortion.wavelength_nm ? Number(distortion.wavelength_nm).toFixed(2) + " nm" : primaryWavelengthLabel(v)} · ${fcdFieldAxis(v, distortion).label}与相对畸变（%）` : "畸变数据缺失",
          `最大 <b>${fmt(maxDist(v), 3)}%</b>`, "ov-distortion", "", distortion ? "" : "ov-missing-wrap")}
        ${card("ri", "相对照度 Relative Illumination", ri.available ? `${primaryWavelengthLabel(v)} · ${axis.title}` : "Relative Illumination 未采集",
          ri.available ? `最小 <b>${fmt((v.metrics || {}).ri_min, 4)}</b>` : "缺失", "ov-ri", "", ri.available ? "" : "ov-missing-wrap")}
        ${card("layout", "光学结构 · 2D / 3D", `${(v.lenses || []).length} 片透镜 · 查看处方、已采集的结构与光线数据`,
          `${(v.lenses || []).length} 片 · 长 ${fmt((v.metrics || {}).total_track_mm, 2)} mm`, "ov-layout", "ov-wide ov-layout-card", (v.view3d && v.view3d.solids && v.view3d.solids.length) ? "" : "ov-missing-wrap")}
      </div>`;
  }

  function analysisDetailHTML(v, tab) {
    const titles = {
      mtf: ["全视场 MTF", "FFT MTF 曲线 · 真实频率范围与视场标签 · T 实线 / S 虚线"],
      spot: ["点列图 Spot Diagram", "真实光线追迹像面交点 · 各视场独立等比例坐标"],
      wavefront: ["波前 Wavefront", "真实二维波前差网格（IAR_DataGrid.Values）· 单位 λ"],
      field: ["场曲 Field Curvature", "切向 / 弧矢焦点位移随视场变化 · 按采集波长切换"],
      distortion: ["畸变 Distortion", "相对畸变随视场变化 · 按采集波长切换"],
      ri: ["相对照度 Relative Illumination", "真实 Relative Illumination 分析 · 视场与相对照度关系"],
      layout: ["光学结构 2D / 3D", "真实镜头处方、曲面采样与光线路径的交互视图"],
    }[tab] || [tab, ""];
    return `
      <div class="detail-head">
        <button type="button" class="btn btn-ghost btn-sm" data-analysis-tab="overview">← 返回总览</button>
        <div><div class="panel-kicker">ANALYSIS / ${esc(tab.toUpperCase())}</div><div class="figure-title" style="font-size:22px">${esc(titles[0])}</div><div class="figure-sub">${esc(titles[1])}</div></div>
        <div class="detail-source">${esc(v.version_id || "")} · ${esc(shortSha(v.sha256))} · ${esc(captured(v))}</div>
      </div>
      ${analysisDetailBodyHTML(v, tab)}`;
  }

  function analysisDetailBodyHTML(v, tab) {
    const axis = fieldAxis(v);
    if (tab === "mtf") {
      const fields = v.mtf.fields || [];
      const vis = analysisVisibleMtfFields(v);
      const missing = !fields.length;
      return `${missing ? analysisMissingBox(v, "mtf", "MTF 数据缺失") : `
        <section class="figure analysis-figure">
          <div class="figure-head">
            <div><div class="figure-sub">当前显示范围：${esc(vis.map((i) => fieldLong(v, i, fields[i].description)).join("、"))} · 实际数据 0–${fmt(v.mtf.max_freq_lpmm, 1)} lp/mm</div></div>
            <div class="row" style="flex-wrap:wrap;gap:6px">
              ${fields.map((f, i) => `<button type="button" class="chip ${vis.includes(i) ? "active" : ""}" data-mtf-field="${i}">${esc(fieldShort(v, i, f.description))}</button>`).join("")}
              <span class="tool-sep"></span>
              ${["both", "T", "S"].map((t) => `<button type="button" class="chip ${state.analysis.ts === t ? "active" : ""}" data-mtf-ts="${t}">${t === "both" ? "T + S" : t}</button>`).join("")}
              <span class="tool-sep"></span>
              <button type="button" class="chip" data-mtf-range="all">全频段</button>
              <button type="button" class="chip" data-mtf-range="100">0–100 lp/mm</button>
              <button type="button" class="chip" data-mtf-range="50">0–50 lp/mm</button>
            </div>
          </div>
          <div class="figure-body"><div id="detail-chart" data-chart-host="mtf"></div></div>
          <div class="figure-foot"><span>SOURCE analyses.json → mtf · ${esc(v.version_id)} · ${captured(v)}</span><span>${badge("live", esc(engineName(v)), false)}</span></div>
        </section>
        <div class="analysis-two-col">
          <div class="analysis-info-card"><div class="panel-kicker">FIELD MTF @50 lp/mm</div>
            <table class="mini-table"><thead><tr><th>视场</th><th class="num">T</th><th class="num">S</th><th class="num">T−S</th></tr></thead><tbody>
            ${(v.mtf.at50 || []).map((r, i) => `<tr><td>${esc(fieldLong(v, i, r.description))}</td><td class="num">${fmt(r.T, 4)}</td><td class="num">${fmt(r.S, 4)}</td><td class="num">${r.T != null && r.S != null ? fmt(r.T - r.S, 4) : "—"}</td></tr>`).join("")}
            </tbody></table></div>
          <div class="analysis-info-card"><div class="panel-kicker">READOUT</div>
            <div class="small muted" style="line-height:1.8">鼠标悬停读取空间频率与各视场 T/S 实际值；滚轮/框选放大后坐标轴与刻度实时更新。<br>曲线覆盖所选版本的全部采样频率。当前最差 T @50 = <b>${fmt(mtfWorst(v), 4)}</b>${targetVal("mtf50") != null ? `，验收目标 ${esc(targetText("mtf50"))}` : ""}。</div></div>
        </div>`}`;
    }
    if (tab === "spot") {
      const fields = v.spot || [];
      if (!fields.length || !v.spot_points || !v.spot_points.length) return analysisMissingBox(v, "spot", "点列图数据缺失");
      const sampling = (v.spot_meta && v.spot_meta.point_sampling) || {};
      const waves = (v.system && v.system.wavelengths) || [];
      const sparse = sampling.pattern === "layout_rays";
      const airy = airyUm(v);
      return `
        <div class="analysis-meta">
          <span>采样 <b>${sparse ? "布局光线 · 稀疏预览" : esc(sampling.pattern || "未记录")}${sampling.rays ? ` · ${sampling.rays} 条 / 视场 / 波长` : ""}</b></span>
          <span>参考 <b>${esc(sampling.reference || "未记录")}</b></span>
          <span>Airy 半径 <b>${fmt(airy, 2)} µm</b></span>
          <span>${sparse ? `<button type="button" class="chip" data-backfill-retry="${esc(v.version_id)}">补齐点列采样</button>` : badge("live", esc(engineName(v)), false)}</span>
        </div>
        <div class="spot-detail-grid">
          ${fields.map((f, fi) => {
            const rms = ((v.metrics && v.metrics.spot_rms_um) || []).find((x) => x.field === f.field)?.rms_um;
            return `<section class="spot-field-card">
              <div class="spot-field-head"><div><b>${esc(fieldLong(v, fi, ""))}</b><span class="micro faint"> · 视场 ${f.field}</span></div>
                <div class="row" style="gap:8px"><span class="spot-rms">RMS ${fmt(rms, 2)} µm</span><button type="button" class="viz-btn" data-expand-spot="${fi}">独立放大</button></div></div>
              <div class="spot-field-host" data-spot-host="${fi}"></div>
            </section>`;
          }).join("")}
        </div>
        <div class="legend" style="padding:8px 2px">
          ${waves.map((w, i) => `<span class="legend-item" style="color:${ODAViz.palette[i % 6]}"><span class="legend-swatch ${i === 0 ? "" : "box"}"></span><span style="color:var(--muted)">${fmt(w.nm, 1)} nm</span></span>`).join("")}
          <span class="legend-item" style="color:var(--warning)"><span class="legend-swatch dashed"></span><span style="color:var(--muted)">Airy 半径 ${fmt(airy, 2)} µm</span></span>
          <span class="legend-item"><span class="micro faint">各子图独立缩放/平移/框选；等比例坐标，坐标相对于${sparse ? "该视场光线质心" : "主光线交点"}</span></span>
        </div>`;
    }
    if (tab === "wavefront") {
      const grid = analysisWavefrontGrid(v);
      if (!grid) return analysisMissingBox(v, "wavefront", "波前二维网格缺失");
      const header = ((v.wavefront && v.wavefront.header) || []).join(" · ");
      return `
        <section class="figure analysis-figure">
          <div class="figure-head">
            <div><div class="figure-sub">${esc(header)} · 网格 ${grid.Nx}×${grid.Ny} · 有效 ${grid.valid_count || 0}/${grid.n_total || grid.Nx * grid.Ny}</div></div>
            <div class="row" style="gap:6px">
              <button type="button" class="chip ${state.analysis.wfView === "2d" ? "active" : ""}" data-wf-view="2d">2D 伪彩图</button>
              <button type="button" class="chip ${state.analysis.wfView === "3d" ? "active" : ""}" data-wf-view="3d">3D 波前曲面</button>
              <button type="button" class="chip" data-expand-wf="1">独立放大</button>
            </div>
          </div>
          <div class="figure-body"><div id="detail-wavefront" data-chart-host="wavefront"></div></div>
          <div class="figure-foot"><span>SOURCE analyses.json → wavefront.grids[0].values · ${esc(v.version_id)}</span><span>${badge("live", "真实网格值", false)}</span></div>
        </section>
        <div class="analysis-two-col">
          <div class="analysis-info-card"><div class="panel-kicker">SUMMARY</div>
            <table class="mini-table"><tbody>
              <tr><td>RMS</td><td class="num">${v.metrics.wavefront_rms_waves != null ? fmt(v.metrics.wavefront_rms_waves, 4) + " λ" : "—"}</td></tr>
              <tr><td>PV</td><td class="num">${v.metrics.wavefront_pv_waves != null ? fmt(v.metrics.wavefront_pv_waves, 4) + " λ" : "—"}</td></tr>
              <tr><td>网格值范围</td><td class="num">${fmt(grid.min_value, 5)} … ${fmt(grid.max_value, 5)} λ</td></tr>
              <tr><td>坐标映射</td><td class="num">MinX ${fmt(grid.MinX, 3)} · Dx ${fmt(grid.Dx, 5)}</td></tr>
              <tr><td>有效采样</td><td class="num">${grid.valid_count || 0} / ${grid.n_total || grid.Nx * grid.Ny}</td></tr>
            </tbody></table></div>
          <div class="analysis-info-card"><div class="panel-kicker">NOTE</div>
            <div class="small muted" style="line-height:1.8">NaN 区域表示出瞳外/无有效光线，保持透明且不补零。2D 伪彩图支持滚轮、拖拽、框选和真实网格坐标悬停；3D 曲面可拖拽旋转与缩放。${grid.description ? `<br>${esc(grid.description)}` : ""}</div></div>
        </div>`;
    }
    if (tab === "field" || tab === "distortion") {
      const list = analysisFcdSeries(v, tab);
      const sel = analysisSelectedFcd(v, tab);
      if (!sel) return analysisMissingBox(v, tab, tab === "field" ? "场曲数据缺失" : "畸变数据缺失");
      const axis = fcdFieldAxis(v, sel);
      const chips = list.map((s, i) => {
        const id = s.series_index != null ? s.series_index : i;
        const active = sel && (sel === s || Number(sel.series_index) === Number(s.series_index));
        return `<button type="button" class="chip ${active ? "active" : ""}" data-fcd-wave="${esc(id)}">${s.wavelength_nm ? fmt(s.wavelength_nm, 2) + " nm" : "λ " + (i + 1)}${s.is_primary ? " · 主" : ""}</button>`;
      }).join("");
      return `
        <section class="figure analysis-figure">
          <div class="figure-head">
            <div><div class="figure-sub">选中波长：${sel && sel.wavelength_nm ? fmt(sel.wavelength_nm, 2) + " nm" : esc((sel && sel.description) || "")} · ${axis.label} ${fmt(Math.min(...sel.height_mm), 2)}–${fmt(Math.max(...sel.height_mm), 2)} ${axis.unit}</div></div>
            <div class="row" style="flex-wrap:wrap;gap:6px">${chips}</div>
          </div>
          <div class="figure-body"><div id="detail-chart" data-chart-host="${tab}"></div></div>
          <div class="figure-foot"><span>SOURCE analyses.json → fcd · ${esc(v.version_id)}</span><span>${badge("live", esc(engineName(v)), false)}</span></div>
        </section>
        <div class="legend" style="padding:8px 2px">
          ${tab === "field" ? `<span class="legend-item" style="color:${ODAViz.palette[0]}"><span class="legend-swatch"></span><span style="color:var(--muted)">切向 Tan 焦面位移</span></span><span class="legend-item" style="color:${ODAViz.palette[1]}"><span class="legend-swatch dashed"></span><span style="color:var(--muted)">弧矢 Sag 焦面位移</span></span>` : `<span class="legend-item" style="color:${ODAViz.palette[2]}"><span class="legend-swatch"></span><span style="color:var(--muted)">相对畸变</span></span>`}
          <span class="legend-item"><span class="micro faint">${tab === "field" ? "横轴焦点位移 / mm · 纵轴为视场坐标" : "横轴畸变 / % · 纵轴为视场坐标"}${targetVal("distortion") != null && tab === "distortion" ? ` · 合同上限 ±${targetText("distortion")}` : ""}</span></span>
        </div>`;
    }
    if (tab === "ri") {
      const ri = v.relative_illumination || {};
      if (!ri.available || !(ri.series || []).length) return analysisMissingBox(v, "ri", "相对照度未采集");
      const s0 = ri.series[0];
      const vals = s0.relative_illumination || [];
      const min = Math.min(...vals), max = Math.max(...vals);
      const idxMin = vals.indexOf(min);
      return `
        <section class="figure analysis-figure">
          <div class="figure-head"><div><div class="figure-sub">${esc((ri.header || []).join(" · "))} · 采样点 ${vals.length}</div></div>
            <div class="row" style="gap:8px"><span class="ov-readout">最小 ${fmt(min, 4)} @ ${axis.label} ${fmt((s0.height_mm || [])[idxMin], 2)} ${axis.unit}</span><span class="ov-readout">最大 ${fmt(max, 4)}</span></div></div>
          <div class="figure-body"><div id="detail-chart" data-chart-host="ri"></div></div>
          <div class="figure-foot"><span>SOURCE analyses.json → relative_illumination · ${esc(v.version_id)}</span><span>${badge("live", esc(engineName(v)), false)}</span></div>
        </section>
        <div class="analysis-two-col">
          <div class="analysis-info-card"><div class="panel-kicker">FIELD vs RI</div>
            <table class="mini-table"><thead><tr><th>${axis.title}</th><th class="num">相对照度</th><th class="num">F/# 效率</th></tr></thead><tbody>
            ${(s0.height_mm || []).map((h, i) => ((i % Math.max(1, Math.floor((s0.height_mm || []).length / 8))) === 0 || i === (s0.height_mm || []).length - 1) ? `<tr><td class="num">${fmt(h, 3)}</td><td class="num">${fmt((s0.relative_illumination || [])[i], 5)}</td><td class="num">${fmt((s0.f_number_efficiency || [])[i], 4)}</td></tr>` : "").join("")}
            </tbody></table></div>
          <div class="analysis-info-card"><div class="panel-kicker">NOTE</div><div class="small muted" style="line-height:1.8">相对照度无量纲，按引擎分析结果原样保存；横轴为${axis.title}。数据已缓存于当前版本 analyses.json，不重复触发授权检查。</div></div>
        </div>`;
    }
    if (tab === "layout") {
      const mode = state.analysis.layoutView || "3d";
      const modeChips = [["3d", "3D 交互结构"], ["2d", "2D 截面"], ["static", "原始导出图"]];
      let body = "";
      if ((mode === "3d" && !v.view3d?.solids?.length) || (mode === "2d" && !v.lenses?.length))
        body = analysisMissingBox(v, "layout", "当前版本缺少结构数据，可切换至原始导出图");
      else if (mode === "3d") body = `<div id="detail-layout-3d" data-chart-host="layout3d"></div>`;
      else if (mode === "2d") body = `<div id="detail-layout-2d" data-chart-host="layout2d"></div><div id="layout-surface-info" class="layout-surface-info small muted">点击 2D 布局中的光学面查看该面真实参数；滚轮缩放、拖拽平移、Shift+拖拽框选保持等比例不失真。</div>`;
      else {
        const imgs = v.images || {};
        const img = imgs.layout_3d || imgs.layout_cross_section;
        body = img ? `<div class="zemax-export"><img src="${img}" alt="光学结构原始导出图"><div class="zemax-caption"><span>${esc(engineName(v))} 原始导出图 · ${esc(v.version_id)}</span><span class="badge badge-live">REAL EXPORT</span></div></div>` :
          `<div class="empty-block" style="margin:20px"><div class="empty-title">当前版本没有原始导出图</div><div class="empty-text">请检查该版本的结构采集记录。</div></div>`;
      }
      return `
        <section class="figure analysis-figure">
          <div class="figure-head">
            <div><div class="figure-sub">${mode === "3d" ? "WebGL 交互：左键旋转 · 右键/Shift 平移 · 滚轮缩放 · 点击光学面查看参数 · 双击聚焦" : mode === "2d" ? "真实曲面采样 · 等比例 Z/Y 坐标 · 缩放不改变透镜几何比例" : "静态导出图仅作报告与证据保留"}</div></div>
            <div class="row" style="gap:6px">${modeChips.map(([k, l]) => `<button type="button" class="chip ${mode === k ? "active" : ""}" data-layout-mode="${k}">${l}</button>`).join("")}</div>
          </div>
          <div class="figure-body">${body}</div>
          <div class="figure-foot"><span>SOURCE ${mode === "static" ? "images" : mode === "2d" ? "osd.json" : "layout3d.json"} · ${esc(v.version_id)}</span><span>${badge("live", esc(engineName(v)), false)}</span></div>
        </section>
        ${prescriptionTableHTML(v)}`;
    }
    return "";
  }

  function prescriptionTableHTML(v) {
    const surfs = v.surfaces || [];
    if (!surfs.length) return "";
    const glasses = [...new Set((v.lenses || []).map((l) => l.material).filter(Boolean))];
    return `<section class="panel rx-panel">
      <div class="panel-head"><div><div class="panel-kicker">LENS PRESCRIPTION</div><div class="panel-title">镜头结构参数与玻璃材料</div></div>
        <div class="row" style="gap:6px;flex-wrap:wrap">${glasses.map((g) => `<span class="badge badge-neutral">${esc(g)}</span>`).join("")}</div></div>
      <div class="panel-body" style="padding:0">
        <div class="rx-table-wrap"><table class="rx-table">
          <thead><tr><th>面</th><th>类型</th><th class="num">曲率半径 / mm</th><th class="num">厚度 / mm</th><th>材料</th><th class="num">半口径 / mm</th><th>标记</th></tr></thead>
          <tbody>${surfs.map((s, i) => {
            const r = Number(s.radius);
            const rs = s.radius == null || !Number.isFinite(r) || Math.abs(r) > 1e9 ? "∞" : fmt(r, 4);
            return `<tr${s.is_stop ? ' class="rx-stop"' : ""}><td>S${s.index}</td><td>${esc(s.type || "Standard")}</td><td class="num">${rs}</td><td class="num">${fmt(s.thickness, 4)}</td><td>${esc(s.material || "air")}</td><td class="num">${fmt(s.semi_diameter, 4)}</td><td>${s.is_stop ? '<span class="badge badge-warn">STOP</span>' : (i === surfs.length - 1 ? "IMAGE" : "")}</td></tr>`;
          }).join("")}</tbody>
        </table></div>
      </div>
    </section>`;
  }

  /* ---------- chart specs (real data only) ---------- */

  function analysisMtfCsv(v) {
    const lines = ["field,description,freq_lpmm,T,S"];
    (v.mtf.fields || []).forEach((f, fi) => {
      (f.freq || []).forEach((x, i) => lines.push(`${fi + 1},${JSON.stringify(fieldLong(v, fi, f.description))},${x},${(f.T || [])[i]},${(f.S || [])[i]}`));
    });
    return lines.join("\n");
  }

  function mtfSpec(v, opts) {
    opts = opts || {};
    const fields = v.mtf.fields || [];
    const visible = opts.allFields ? fields.map((_, i) => i) : analysisVisibleMtfFields(v);
    const palette = ODAViz.palette;
    const series = [];
    fields.forEach((f, i) => {
      if (!visible.includes(i)) return;
      const nm = fieldShort(v, i, f.description);
      if (opts.allFields || state.analysis.ts !== "S") series.push({ name: `${nm} · T`, x: f.freq, y: f.T, color: palette[i % 6], width: 1.8 });
      if (opts.allFields || state.analysis.ts !== "T") series.push({ name: `${nm} · S`, x: f.freq, y: f.S, color: palette[i % 6], dash: [5, 4], width: 1.5 });
    });
    const freq = fields.flatMap((f) => f.freq || []).filter(Number.isFinite);
    const minF = freq.length ? Math.min(...freq) : 0;
    const maxF = freq.length ? Math.max(...freq) : 1;
    const refLines = [];
    if (maxF >= 50) refLines.push({ axis: "x", value: 50, label: "50 lp/mm 评定点", color: "rgba(200,205,225,0.5)" });
    const t = targetVal("mtf50");
    if (t != null) refLines.push({ axis: "y", value: t, label: `验收目标 ${targetText("mtf50")}`, color: ODAViz.css("--warning", "#D2A45E"), dash: [6, 4] });
    return {
      height: opts.height || 460, preview: !!opts.preview, padding: opts.padding || { l: 62, r: 24, t: 22, b: 46 },
      boundsPad: 0, xMin: minF, xMax: maxF, yMin: 0, yMax: 1, series,
      xLabel: "空间频率 — lp/mm", yLabel: "MTF", xName: "空间频率", unitX: " lp/mm", xFmt: 1, yFmt: 4,
      hoverMode: "x", refLines,
      ariaLabel: `MTF 曲线，${visible.map((i) => fieldShort(v, i, fields[i].description)).join("、")} 视场`,
      pngName: "oda_mtf", csvName: "mtf.csv", csvText: () => analysisMtfCsv(v),
      onExpand: opts.onExpand,
    };
  }

  function analysisSpotSeries(v, fieldIdx, opts) {
    opts = opts || {};
    const entry = v.spot?.[fieldIdx];
    const waves = ((v.system && v.system.wavelengths) || []);
    const series = [];
    const palette = ODAViz.palette;
    const samples = entry?.per_wavelength?.length ? entry.per_wavelength
      : waves.map((w, i) => ({ wave: w.index || i + 1 }));
    samples.forEach((w) => {
      let pts = Array.isArray(w.points) ? w.points : [];
      if (!pts.length) {
        pts = (v.spot_points || []).filter((p) => p.field === (entry?.field ?? fieldIdx + 1) && p.wave === w.wave).map((p) => [p.x_um, p.y_um]);
      }
      const nm = waves[w.wave - 1] ? Number(waves[w.wave - 1].nm) : null;
      const name = nm != null ? `${nm.toFixed(2)} nm` : `λ${w.wave}`;
      series.push({
        name, wave: w.wave, x: pts.map((p) => p[0]), y: pts.map((p) => p[1]),
        type: "scatter", color: palette[(w.wave - 1) % 6],
        shape: ["circle", "square", "diamond"][(w.wave - 1) % 3],
        pointRadius: opts.preview ? 1.45 : 2.3, alpha: 0.82,
      });
    });
    return { entry, series };
  }

  function spotSpec(v, fieldIdx, opts) {
    opts = opts || {};
    const { entry, series } = analysisSpotSeries(v, fieldIdx, opts);
    if (!series.some((s) => s.x.length)) return null;
    const palette = ODAViz.palette;
    const airy = airyUm(v);
    const fieldName = fieldLong(v, fieldIdx, "");
    const maxAbs = Math.max(0.2, ...series.map((s) => Math.max(0, ...s.x.map(Math.abs), ...s.y.map(Math.abs))));
    const R = Math.max(maxAbs, airy * 1.08) * 1.14;
    const fmtPoint = (s, p) => `<div class="vt-title">${esc(fieldName)} · ${esc(s.name)}</div>
      <div class="vt-row"><span>X</span><b>${Number(p.x).toFixed(3)} µm</b></div>
      <div class="vt-row"><span>Y</span><b>${Number(p.y).toFixed(3)} µm</b></div>
      <div class="vt-row"><span>径向 r</span><b>${Math.hypot(p.x, p.y).toFixed(3)} µm</b></div>
      <div class="vt-row"><span>视场 RMS（${esc(engineName(v))}）</span><b>${fmt(((v.metrics?.spot_rms_um || []).find((q) => q.field === fieldIdx + 1) || {}).rms_um, 2)} µm</b></div>`;
    return {
      height: opts.height || 300, preview: !!opts.preview, padding: opts.padding || (opts.preview ? { l: 32, r: 8, t: 8, b: 26 } : { l: 58, r: 26, t: 18, b: 44 }),
      boundsPad: 0.01, aspectLocked: true,
      bounds: () => [-R, R, -R, R], series, hoverMode: "point", tooltipPoint: fmtPoint,
      xLabel: "X / µm", yLabel: "Y / µm", xName: "X", yName: "Y", unitX: " µm", unitY: " µm", xFmt: 3, yFmt: 3,
      ariaLabel: `${fieldName} 点列图，真实光线追迹`,
      pngName: `oda_spot_field${fieldIdx + 1}`,
      drawExtra: (ctx, api) => {
        // crosshair
        ctx.save();
        ctx.strokeStyle = "rgba(160,170,190,0.28)"; ctx.lineWidth = 1;
        ctx.beginPath(); ctx.moveTo(api.plot.x, api.py(0)); ctx.lineTo(api.plot.x + api.plot.w, api.py(0)); ctx.stroke();
        ctx.beginPath(); ctx.moveTo(api.px(0), api.plot.y); ctx.lineTo(api.px(0), api.plot.y + api.plot.h); ctx.stroke();
        // Airy circle
        const cx = api.px(0), cy = api.py(0);
        const rx = Math.abs(api.px(airy) - cx), ry = Math.abs(api.py(airy) - cy);
        if (isFinite(rx) && rx > 2) {
          ctx.strokeStyle = ODAViz.css("--warning", "#D2A45E"); ctx.setLineDash([4, 3]); ctx.lineWidth = 1.1;
          ctx.beginPath(); ctx.ellipse(cx, cy, rx, ry, 0, 0, Math.PI * 2); ctx.stroke();
        }
        ctx.restore();
      },
      csvText: () => {
        const lines = ["field,wave,x_um,y_um"];
        series.forEach((s, wi) => s.x.forEach((x, i) => lines.push(`${entry?.field ?? fieldIdx + 1},${s.wave},${x},${s.y[i]}`)));
        return lines.join("\n");
      },
      csvName: `spot_field${fieldIdx + 1}.csv`, onExpand: opts.onExpand,
    };
  }

  function fcdSpec(v, opts) {
    opts = opts || {};
    const s = opts.series || analysisSelectedFcd(v, opts.kind);
    if (!s) return null;
    const axis = fcdFieldAxis(v, s);
    const axisLabelX = opts.kind === "distortion";
    const series = [];
    if (!axisLabelX) {
      series.push({ name: "切向 T", x: s.tangential_shift_mm || [], y: s.height_mm || [], color: ODAViz.palette[0], width: 1.8 });
      series.push({ name: "弧矢 S", x: s.sagittal_shift_mm || [], y: s.height_mm || [], color: ODAViz.palette[1], dash: [5, 4], width: 1.6 });
    } else {
      series.push({ name: "畸变", x: s.distortion_pct || [], y: s.height_mm || [], color: ODAViz.palette[2], width: 1.8 });
    }
    return {
      height: opts.height || 430, preview: !!opts.preview, padding: opts.padding || { l: 62, r: 24, t: 20, b: 46 },
      boundsPad: 0.06, series, hoverMode: "y",
      xLabel: axisLabelX ? "相对畸变 — %" : "焦点位移 — mm", yLabel: axis.title,
      xName: axisLabelX ? "畸变" : "焦点位移", yName: axis.label, unitX: axisLabelX ? " %" : " mm", unitY: " " + axis.unit,
      xFmt: 4, yFmt: 2, refLines: [{ axis: "x", value: 0, label: "零位参考", color: "rgba(200,205,225,0.42)" }],
      ariaLabel: axisLabelX ? "畸变曲线" : "场曲曲线",
      pngName: axisLabelX ? "oda_distortion" : "oda_field_curvature",
      csvText: () => {
        const lines = [axis.csv + ",tangential_shift_mm,sagittal_shift_mm,distortion_pct,wavelength_nm"];
        const h = s.height_mm || [];
        for (let i = 0; i < h.length; i++) lines.push(`${h[i]},${(s.tangential_shift_mm || [])[i] ?? ""},${(s.sagittal_shift_mm || [])[i] ?? ""},${(s.distortion_pct || [])[i] ?? ""},${s.wavelength_nm != null ? s.wavelength_nm : ""}`);
        return lines.join("\n");
      },
      csvName: axisLabelX ? "distortion.csv" : "field_curvature.csv", onExpand: opts.onExpand,
    };
  }

  function riSpec(v, opts) {
    opts = opts || {};
    const ri = v.relative_illumination || {};
    const s = (ri.series || [])[0];
    if (!s || !(s.height_mm || []).length) return null;
    return {
      height: opts.height || 420, preview: !!opts.preview, padding: opts.padding || { l: 66, r: 24, t: 20, b: 46 },
      boundsPad: 0.08, hoverMode: "x",
      series: [{ name: "相对照度 RI", x: s.height_mm || [], y: s.relative_illumination || [], color: ODAViz.palette[2], width: 2.0 }],
      refLines: [{ axis: "y", value: 1.0, label: "1.000", color: "rgba(200,205,225,0.42)" }],
      xLabel: fieldAxis(v).title, yLabel: "相对照度（无量纲）", xName: fieldAxis(v).label, unitX: " " + fieldAxis(v).unit, xFmt: 2, yFmt: 4,
      ariaLabel: "相对照度曲线，真实 Relative Illumination 分析",
      pngName: "oda_relative_illumination",
      csvText: () => {
        const lines = [fieldAxis(v).csv + ",relative_illumination,f_number_efficiency"];
        (s.height_mm || []).forEach((h, i) => lines.push(`${h},${(s.relative_illumination || [])[i]},${(s.f_number_efficiency || [])[i]}`));
        return lines.join("\n");
      },
      csvName: "relative_illumination.csv", onExpand: opts.onExpand,
    };
  }

  /* ---------- chart mounting & interaction ---------- */

  function openAnalysisModal(title, subtitle, mountFn) {
    ODAViz.openModal(title, subtitle, (body) => {
      const host = document.createElement("div");
      host.className = "viz-modal-host";
      body.appendChild(host);
      mountFn(host, body);
    });
  }

  function modalHeight() { return Math.max(420, window.innerHeight - 170); }

  function mountMtfChart(host, v, opts) {
    const spec = mtfSpec(v, opts);
    if (!opts.onExpand) {
      spec.onExpand = () => openAnalysisModal("全视场 MTF — 独立放大视图",
        `${projectTitle()} · ${v.version_id} · ${fieldLong(v, 0, "").split(" ")[0]}等实际视场 · 真实 FFT MTF`,
        (mh) => {
          const sp = mtfSpec(v, { height: modalHeight(), preview: false });
          sp.onExpand = null;
          ODAViz.createChart(mh, sp);
        });
    } else {
      spec.onExpand = opts.onExpand;
    }
    return ODAViz.createChart(host, spec);
  }

  function mountOverviewMount(el, v) {
    if (el.dataset.mounted === "1") return;
    el.dataset.mounted = "1";
    const kind = el.dataset.ovMount;
    try {
      if (kind === "mtf") {
        if ((v.mtf && v.mtf.fields || []).length) mountMtfChart(el, v, { height: 216, preview: true, allFields: true });
        else el.innerHTML = analysisMissingBox(v, "mtf", "MTF 缺失");
      } else if (kind === "spot") {
        const fi = Number(el.dataset.spotField || 0);
        const sp = spotSpec(v, fi, { height: 152, preview: true, padding: { l: 30, r: 8, t: 8, b: 24 } });
        if (sp) ODAViz.createChart(el, sp); else el.innerHTML = '<div class="ov-missing-inline">无点集</div>';
      } else if (kind === "wavefront") {
        const grid = analysisWavefrontGrid(v);
        if (grid) ODAViz.createWavefront2D(el, grid, { height: 222, preview: true, padding: { l: 38, r: 10, t: 10, b: 30 } });
        else el.innerHTML = analysisMissingBox(v, "wavefront", "波前网格缺失");
      } else if (kind === "field") {
        const sp = fcdSpec(v, { height: 214, preview: true, kind: "field", padding: { l: 44, r: 12, t: 10, b: 32 } });
        if (sp) ODAViz.createChart(el, sp); else el.innerHTML = analysisMissingBox(v, "field", "场曲数据缺失");
      } else if (kind === "distortion") {
        const sp = fcdSpec(v, { height: 214, preview: true, kind: "distortion", padding: { l: 44, r: 12, t: 10, b: 32 } });
        if (sp) ODAViz.createChart(el, sp); else el.innerHTML = analysisMissingBox(v, "distortion", "畸变数据缺失");
      } else if (kind === "ri") {
        const sp = riSpec(v, { height: 214, preview: true, padding: { l: 46, r: 12, t: 10, b: 32 } });
        if (sp) ODAViz.createChart(el, sp); else el.innerHTML = analysisMissingBox(v, "ri", "相对照度缺失");
      } else if (kind === "layout") {
        if (v.view3d && v.view3d.solids && v.view3d.solids.length) {
          ODAViz.createThreeViewer(el, v, { height: 260, preview: true });
          const tip = document.createElement("div");
          tip.className = "ov-layout-tip";
          tip.textContent = "点击卡片进入交互 3D（旋转 / 平移 / 缩放 / 面参数）";
          el.appendChild(tip);
        } else el.innerHTML = '<div class="ov-missing-inline">缺少真实三维结构数据</div>';
      }
    } catch (e) {
      el.innerHTML = `<div class="ov-missing-inline">图形初始化失败：${esc(String(e && e.message || e))}</div>`;
    }
  }

  function mountOverviewCharts(v) {
    const root = $("#analysis-body");
    if (!root) return;
    const pending = $$("[data-ov-mount]", root);
    if (!pending.length) return;
    stopAnalysisMounts();
    // Mount one visible chart per frame, then sleep until the viewport changes.
    let frame = 0;
    const pump = () => {
      frame = 0;
      if (!root.isConnected || !pending.length) { stopAnalysisMounts(); return; }
      const idx = pending.findIndex((el) => {
        const r = el.getBoundingClientRect();
        return r.bottom >= -180 && r.top <= window.innerHeight + 180 && r.width > 10;
      });
      if (idx < 0) return;
      mountOverviewMount(pending.splice(idx, 1)[0], v);
      schedule();
    };
    const schedule = () => { if (!frame) frame = requestAnimationFrame(pump); };
    analysisMountObserver = { disconnect() {
      cancelAnimationFrame(frame);
      document.removeEventListener("DOMContentLoaded", schedule);
      window.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
    } };
    window.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule);
    // Wait for desktop.js to install the theme before resolving series colours.
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", schedule, { once: true });
    } else {
      schedule();
    }
  }

  function mountDetailCharts(v) {
    const tab = state.analysis.tab;
    try {
      if (tab === "mtf") {
        const host = $("#detail-chart"); if (!host) return;
        mountMtfChart(host, v, { height: 480 });
      } else if (tab === "spot") {
        $$("[data-spot-host]").forEach((host) => {
          const fi = Number(host.dataset.spotHost || 0);
          const onExp = () => openAnalysisModal(`${fieldLong(v, fi, "")} — 点列图独立放大`,
            `${projectTitle()} · ${v.version_id} · 真实光线追迹散射点 · 等比例坐标`,
            (mh) => { const s2 = spotSpec(v, fi, { height: modalHeight() }); s2.onExpand = null; ODAViz.createChart(mh, s2); });
          const spec = spotSpec(v, fi, { height: 310, onExpand: onExp });
          if (!spec) { host.innerHTML = '<div class="ov-missing-inline">该视场无真实散射点</div>'; return; }
          ODAViz.createChart(host, spec);
        });
      } else if (tab === "wavefront") {
        const host = $("#detail-wavefront"); if (!host) return;
        const grid = analysisWavefrontGrid(v); if (!grid) return;
        if (state.analysis.wfView === "3d") {
          ODAViz.createWavefront3D(host, grid, { height: 490 });
        } else {
          const onExp = () => openAnalysisModal("二维波前 — 独立放大视图",
            `${projectTitle()} · ${v.version_id} · 真实网格值 · 单位 λ`,
            (mh) => { ODAViz.createWavefront2D(mh, grid, { height: modalHeight() }); });
          ODAViz.createWavefront2D(host, grid, { height: 500, onExpand: onExp });
        }
      } else if (tab === "field" || tab === "distortion") {
        const host = $("#detail-chart"); if (!host) return;
        const spec = fcdSpec(v, { height: 460, kind: tab });
        if (spec) {
          spec.onExpand = () => openAnalysisModal(`${tab === "field" ? "场曲" : "畸变"} — 独立放大视图`,
            `${projectTitle()} · ${v.version_id} · ${esc((analysisSelectedFcd(v, tab) || {}).description || "")}`,
            (mh) => { const s2 = fcdSpec(v, { height: modalHeight(), kind: tab }); s2.onExpand = null; ODAViz.createChart(mh, s2); });
          ODAViz.createChart(host, spec);
        }
      } else if (tab === "ri") {
        const host = $("#detail-chart"); if (!host) return;
        const spec = riSpec(v, { height: 460 });
        if (spec) {
          spec.onExpand = () => openAnalysisModal("相对照度 — 独立放大视图",
            `${projectTitle()} · ${v.version_id} · ${esc(engineName(v))} Relative Illumination`,
            (mh) => { const s2 = riSpec(v, { height: modalHeight() }); s2.onExpand = null; ODAViz.createChart(mh, s2); });
          ODAViz.createChart(host, spec);
        }
      } else if (tab === "layout") {
        const mode = state.analysis.layoutView || "3d";
        if (mode === "3d") {
          const host = $("#detail-layout-3d"); if (!host) return;
          const inst = ODAViz.createThreeViewer(host, v, {
            height: 560,
            onExpand: () => openAnalysisModal("三维光学结构 — 独立放大视图",
              `${projectTitle()} · ${v.version_id} · 真实曲面与光线路径`,
              (mh) => { ODAViz.createThreeViewer(mh, v, { height: modalHeight() }); }),
          });
        } else if (mode === "2d") {
          const host = $("#detail-layout-2d"); if (!host) return;
          const info = $("#layout-surface-info");
          const showSurf = (s) => {
            if (!info) return;
            if (!s) { info.textContent = "点击 2D 布局中的光学面查看该面真实参数；滚轮缩放、拖拽平移、Shift+拖拽框选保持等比例不失真。"; return; }
            const r = Number(s.radius);
            const rs = s.radius == null || !Number.isFinite(r) || Math.abs(r) > 1e9 ? "∞" : fmt(r, 4) + " mm";
            info.innerHTML = `<b>S${s.index}${s.is_stop ? " · STOP" : ""}</b> · 类型 ${esc(s.type || "Standard")} · R ${rs} · 厚度 ${fmt(s.thickness, 4)} mm · 材料 ${esc(s.material || "air")} · 半口径 ${fmt(s.semi_diameter, 4)} mm`;
          };
          ODAViz.createLayout2D(host, v, {
            height: 520, onSelectSurface: showSurf,
            onExpand: () => openAnalysisModal("二维光学结构 — 独立放大视图",
              `${projectTitle()} · ${v.version_id} · 等比例 Z/Y 几何`,
              (mh) => { ODAViz.createLayout2D(mh, v, { height: modalHeight() }); }),
          });
        }
      }
    } catch (e) {
      const host = $("#detail-chart") || $("#detail-wavefront") || $("#analysis-body");
      if (host) host.insertAdjacentHTML("afterbegin", `<div class="ov-missing-inline">图表加载失败 · ${esc(e.message)}</div>`);
      console.error("analysis chart mount failed", e);
    }
  }

  function mountAnalysisCharts(v) {
    if (state.analysis.tab === "overview") mountOverviewCharts(v);
    else mountDetailCharts(v);
  }

  function updateAnalysisNavActive() {
    $$("[data-analysis-tab]").forEach((b) => {
      const insideNav = !!b.closest(".analysis-nav");
      if (insideNav) b.classList.toggle("active", b.dataset.analysisTab === state.analysis.tab);
    });
  }

  function bindAnalysisDynamicControls() {
    const body = $("#analysis-body");
    if (body && body.dataset.bound !== "1") {
      body.dataset.bound = "1";
      body.addEventListener("click", (ev) => {
        const nav = ev.target.closest("[data-analysis-tab]");
        if (nav) {
          selectAnalysisTab(nav.dataset.analysisTab);
          return;
        }
        const card = ev.target.closest("[data-open-analysis]");
        if (card && !ev.target.closest("button")) {
          selectAnalysisTab(card.dataset.openAnalysis);
          return;
        }
        const fieldBtn = ev.target.closest("[data-mtf-field]");
        if (fieldBtn) {
          const i = Number(fieldBtn.dataset.mtfField);
          const n = (versionData().mtf.fields || []).length;
          let vis = analysisVisibleMtfFields(versionData());
          if (vis.includes(i)) { if (vis.length === 1) return; vis = vis.filter((x) => x !== i); }
          else vis = [...vis, i].sort((a, b) => a - b);
          state.analysis.fields = vis;
          refreshAnalysisBody();
          return;
        }
        const tsBtn = ev.target.closest("[data-mtf-ts]");
        if (tsBtn) { state.analysis.ts = tsBtn.dataset.mtfTs || "both"; refreshAnalysisBody(); return; }
        const rangeBtn = ev.target.closest("[data-mtf-range]");
        if (rangeBtn) {
          const mode = rangeBtn.dataset.mtfRange;
          // adjust the live chart without re-rendering the whole page
          const host = $("#detail-chart");
          const canvas = host && host.querySelector("canvas.viz-canvas");
          const inst = canvas && canvas.__odaVizInst;
          if (inst) {
            if (mode === "all") inst.reset();
            else inst.setRange(inst.initialView.xMin, Math.min(Number(mode), inst.initialView.xMax), 0, 1);
          }
          return;
        }
        const fcdBtn = ev.target.closest("[data-fcd-wave]");
        if (fcdBtn) { state.analysis.fcdWave = fcdBtn.dataset.fcdWave; refreshAnalysisBody(); return; }
        const wfBtn = ev.target.closest("[data-wf-view]");
        if (wfBtn) { state.analysis.wfView = wfBtn.dataset.wfView === "3d" ? "3d" : "2d"; refreshAnalysisBody(); return; }
        const expWf = ev.target.closest("[data-expand-wf]");
        if (expWf) {
          const vv = versionData();
          const grid = analysisWavefrontGrid(vv);
          if (grid) openAnalysisModal(state.analysis.wfView === "3d" ? "三维波前曲面 — 独立放大视图" : "二维波前 — 独立放大视图",
            `${projectTitle()} · ${vv.version_id} · 真实网格值 · 单位 λ`,
            (mh) => {
              if (state.analysis.wfView === "3d") ODAViz.createWavefront3D(mh, grid, { height: modalHeight() });
              else ODAViz.createWavefront2D(mh, grid, { height: modalHeight() });
            });
          return;
        }
        const layoutBtn = ev.target.closest("[data-layout-mode]");
        if (layoutBtn) { state.analysis.layoutView = layoutBtn.dataset.layoutMode; refreshAnalysisBody(); return; }
        const exp = ev.target.closest("[data-expand-spot]");
        if (exp) {
          const fi = Number(exp.dataset.expandSpot);
          openAnalysisModal(`${fieldLong(versionData(), fi, "")} — 点列图独立放大`,
            `${projectTitle()} · ${versionData().version_id} · 真实光线追迹散射点`,
            (mh) => { const s2 = spotSpec(versionData(), fi, { height: modalHeight() }); s2.onExpand = null; ODAViz.createChart(mh, s2); });
          return;
        }
        const retry = ev.target.closest("[data-backfill-retry]");
        if (retry) {
          const bridge = window.odaDesktop;
          if (!bridge || typeof bridge.startAnalysisBackfill !== "function") { toast("桌面桥接不可用"); return; }
          const vid = retry.dataset.backfillRetry || "";
          retry.disabled = true; retry.textContent = "已请求补齐…";
          bridge.startAnalysisBackfill(vid, (raw) => {
            let r = {};
            try { r = JSON.parse(raw || "{}"); } catch (e) { r = { ok: false, error: "响应解析失败" }; }
            if (!r.ok) { toast(r.error || r.message || "补齐任务未启动"); retry.disabled = false; retry.textContent = "重试 / 异步补齐真实分析"; }
            else toast(r.message || "已启动异步分析补齐");
          });
          return;
        }
      });
      body.addEventListener("keydown", (ev) => {
        if (ev.key !== "Enter" && ev.key !== " ") return;
        const card = ev.target.closest("[data-open-analysis]");
        if (card && ev.target === card) { ev.preventDefault(); selectAnalysisTab(card.dataset.openAnalysis); }
      });
    }
    // wire expand button inside 3D/2D toolbars is handled via spec callback
  }

  function refreshAnalysisBody() {
    const v = versionData();
    const body = $("#analysis-body");
    if (!body) { render(); return; }
    try { ODAViz.destroyWithin(body); } catch (e) {}
    stopAnalysisMounts();
    body.innerHTML = analysisBodyHTML(v);
    updateAnalysisNavActive();
    bindAnalysisDynamicControls();
    mountAnalysisCharts(v);
  }

  function bindAnalysis() {
    const v0 = versionData();
    $("#contract-open")?.addEventListener("click", () => { location.hash = "#/assistant"; });
    if (!v0) return;
    $("#version-select")?.addEventListener("change", async (e) => {
      const select = e.target;
      if (select.value.startsWith("history:")) {
        const version = select.value.slice(8);
        const meta = (P.versions || []).find(x => x.version_id === version);
        select.disabled = true;
        try {
          const loaded = await window.ODAStudio.call("version", {version, sha256:meta?.sha256});
          if (!select.isConnected) return;
          historyVersion = loaded;
        } catch (err) {
          select.value = state.version; select.disabled = false; toast(err.message); return;
        }
      }
      state.version = e.target.value;
      state.analysis.version = e.target.value;
      state.analysis.fields = null;
      state.analysis.fcdWave = "primary";
      state.analysis.spotField = 0;
      render();
      window.odaDesktop?.ensureAnalysisBackfill?.(versionData()?.version_id || "");
    });
    $$(".analysis-nav [data-analysis-tab]").forEach((b) => {
      if (b.dataset.navBound === "1") return;
      b.dataset.navBound = "1";
      b.addEventListener("click", () => {
        selectAnalysisTab(b.dataset.analysisTab);
      });
    });
    bindAnalysisDynamicControls();
    mountAnalysisCharts(v0);
    for (const mode of ["targeted", "review"]) {
      $("#optimize-" + mode)?.addEventListener("click", () => {
        window.ODAStudio.optimize(mode, v0, openModal, closeModal, r => {
          chatResetConversation();
          state.chat.taskId = r.task_id;
          if (r.state) applyChatState(r.state);
          location.hash = "#/chat";
        });
      });
    }
    $("#export-analysis")?.addEventListener("click", exportAnalysis);
    $("#diag-evidence")?.addEventListener("click", openEvidence);
    $("#diag-prompt")?.addEventListener("click", openDiagnosisPrompt);
  }

  // Rule-based aberration diagnosis. Evidence numbers are computed from the
  // current version's real data; strength comes from how many independent
  // rules fire. No model confidence is fabricated.
  function ruleDiagnosis(v) {
    const nf = (v.mtf?.fields || []).length;
    const a = v.mtf?.at50 || [];
    const evidences = [];
    const scores = { 像散: 0, 场曲: 0, 球差: 0, 彗差: 0, 色差: 0 };
    const lastField = fieldShort(v, nf - 1, v.mtf?.fields?.[nf - 1]?.description || "");
    const primaryWave = v.system?.wavelengths?.find((w) => w.primary)?.index || 1;

    // R1: MTF T/S separation at max field -> astigmatism
    if (a.length && a[nf - 1] && a[nf - 1].T != null && a[nf - 1].S != null) {
      const sep = Math.abs(a[nf - 1].S - a[nf - 1].T);
      if (sep > 0.02) { scores.像散 += 2; evidences.push({ label: `MTF T/S 分离 @50 lp/mm · ${lastField}`, value: fmt(sep, 3) }); }
      // R2: T/S separation already at mid field -> stronger astigmatism / field tilt
      if (nf > 2 && a[Math.floor(nf / 2)] && a[Math.floor(nf / 2)].T != null && a[Math.floor(nf / 2)].S != null) {
        const sepMid = Math.abs(a[Math.floor(nf / 2)].S - a[Math.floor(nf / 2)].T);
        if (sepMid > 0.02) { scores.像散 += 1; evidences.push({ label: `MTF T/S 分离 @50 lp/mm · 中间视场`, value: fmt(sepMid, 3) }); }
      }
    }
    // R3: field curvature T/S shift difference
    const shifts = analysisFcdSeries(v, "field");
    const curve = shifts.find((s) => s.is_primary) || shifts[0];
    const i = (curve?.height_mm.length || 0) - 1;
    if (i >= 0 && Number.isFinite(curve.height_mm[i]) &&
        Number.isFinite(curve.tangential_shift_mm[i]) && Number.isFinite(curve.sagittal_shift_mm[i])) {
      const split = Math.abs(curve.tangential_shift_mm[i] - curve.sagittal_shift_mm[i]);
      if (split > 0.05) { scores.场曲 += 2; evidences.push({ label: `场曲 T/S 位移差 · ${lastField}`, value: `${fmt(split, 3)} mm` }); }
      const tanAbs = Math.abs(curve.tangential_shift_mm[i]);
      if (tanAbs > 0.1) { scores.场曲 += 1; evidences.push({ label: `子午焦面位移 · ${lastField}`, value: `${fmt(tanAbs, 3)} mm` }); }
    }
    // R4: spot elongation at max field (y/x ratio) -> astigmatism/coma
    const pLast = (v.spot_points || []).filter((p) => p.field === nf && p.wave === primaryWave);
    if (pLast.length) {
      const xr = Math.max(...pLast.map((p) => p.x_um)) - Math.min(...pLast.map((p) => p.x_um));
      const yr = Math.max(...pLast.map((p) => p.y_um)) - Math.min(...pLast.map((p) => p.y_um));
      const asym = yr / (xr || 1);
      if (asym > 1.4 || asym < 0.71) { scores.像散 += 1; evidences.push({ label: `Spot 椭圆度（y/x）· ${lastField}`, value: `${fmt(asym, 2)} : 1` }); }
    }
    // R5: on-axis spot large relative to Airy -> spherical
    const p0 = (v.spot_points || []).filter((p) => p.field === 1 && p.wave === primaryWave);
    if (p0.length) {
      const r0 = Math.max(
        (Math.max(...p0.map((p) => p.x_um)) - Math.min(...p0.map((p) => p.x_um))) / 2,
        (Math.max(...p0.map((p) => p.y_um)) - Math.min(...p0.map((p) => p.y_um))) / 2
      );
      const airy = airyUm(v);
      if (airy > 0 && r0 > airy * 2) { scores.球差 += 2; evidences.push({ label: "轴上 Spot 半径 / Airy 半径", value: `${fmt(r0 / airy, 1)} ×` }); }
    }
    // R6: RMS spot >> diffraction limit overall
    const ws = worstSpot(v);
    const airy = airyUm(v);
    if (airy > 0 && ws > airy * 3) { scores.球差 += 1; evidences.push({ label: "RMS Spot 最差 / Airy", value: `${fmt(ws / airy, 1)} ×` }); }

    const ranked = Object.entries(scores).filter(([, v2]) => v2 > 0).sort((x, y) => y[1] - x[1]);
    const primary = ranked[0] ? ranked[0][0] : null;
    const secondary = ranked[1] ? ranked[1][0] : null;
    const strength = evidences.length >= 3 ? "强" : evidences.length === 2 ? "中" : evidences.length === 1 ? "弱" : "";
    return { primary, secondary, evidences, strength, lastField };
  }

  const REMEDY = {
    像散: [
      "优先压像散：对比子午/弧矢 MTF 与场曲位移差，确认 T/S 分离的视场走向。",
      "调整远离光阑面的透镜弯曲（bending）与光阑附近间隔，观察分离是否收敛。"
    ],
    场曲: [
      "优先压场曲：检查 Petzval 和（正负光焦度分离、弯月厚透镜）。",
      "如系统允许，用场镜或调整像面位置权衡最佳焦面。"
    ],
    球差: [
      "优先压球差：调整光阑附近正透镜的弯曲与玻璃折射率差。",
      "检查边缘带贡献；必要时拆分大光焦度元件。"
    ],
    彗差: [
      "优先压彗差：对称化光阑前后结构或移动光阑位置。",
      "检查轴外视场的 Spot 形状是否单侧拖尾。"
    ],
    色差: [
      "优先压色差：更换色散互补的玻璃组合或引入胶合面。",
      "检查各波长焦点位移是否同向。"
    ]
  };

  function diagnosisHTML(v) {
    const diag = ruleDiagnosis(v);
    const nEv = diag.evidences.length;
    const hasDiag = !!diag.primary;
    const remedy = hasDiag ? [...REMEDY[diag.primary] || [], "每轮只改 1–2 个变量，保留 ZMX 与 SHA256；不覆盖源模型。", `结合当前版本 ${esc(v.version_id)} 的真实数据复核结论。`] : [];
    return `
      <section class="panel diagnosis">
        <div class="diag-head">
          <div class="row-between"><div><div class="panel-kicker">DIAGNOSIS</div><div class="panel-title">诊断</div></div>${hasDiag ? badge("warn", "需关注", true) : badge("live", "无规则触发", true)}</div>
          <p class="small muted mt-8">本地规则诊断 · 只使用当前版本（${esc(v.version_id)}，采集 ${captured(v)}）的真实数据；不是 Zemax 优化结论，也没有模型置信度。</p>
        </div>
        ${hasDiag ? `
        <div class="diag-primary">
          <div class="diag-name">${esc(diag.primary)}</div>
          <div class="diag-name-en">PRIMARY · 规则判定</div>
          <div class="diag-conf"><span>证据</span><b class="num">${nEv} 条</b><span>· 强度 ${diag.strength}</span></div>
        </div>` : `
        <div class="diag-primary">
          <div class="diag-name">无规则触发</div>
          <div class="diag-name-en">NO RULE TRIGGERED</div>
          <div class="diag-conf"><span>触发的规则</span><b class="num">0</b></div>
        </div>`}
        <div class="diag-evidence">
          ${nEv ? diag.evidences.map((e) => `<div class="evidence-row"><span>${esc(e.label)}</span><b>${e.value}</b></div>`).join("") : `<div class="evidence-row"><span>现有采样未触发规则，缺失项未评估</span><b>—</b></div>`}
          <div class="evidence-row"><span>RMS Spot 最差</span><b>${fmt(worstSpot(v), 2)} µm</b></div>
        </div>
        ${hasDiag ? `
        <div class="diag-advice">
          <div class="diag-advice-title">建议 / REMEDY（一般性规则，非优化结果）</div>
          <ul>${remedy.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>
        </div>` : ""}
        <div class="diag-actions">
          <button class="btn btn-primary btn-block" type="button" id="diag-prompt">生成下一轮提示词</button>
          <button class="btn btn-secondary btn-block" type="button" id="diag-evidence">查看证据表</button>
        </div>
        <div class="panel-foot"><span>规则来源：本地 design_rules（T/S 分离 / 场曲位移 / Airy 比）</span><span>${esc(v.version_id)}</span></div>
      </section>
      ${diag.secondary ? `
      <section class="panel">
        <div class="panel-head"><div><div class="panel-kicker">SECONDARY</div><div class="panel-title">次像差</div></div><span class="badge badge-neutral">${esc(diag.secondary)}</span></div>
        <div class="panel-body">
          <div class="row-between"><span class="small muted">判定方式</span><b class="num ink">本地规则</b></div>
          <p class="small muted mt-12">同样由真实数据触发，优先级低于${esc(diag.primary)}；建议先处理主像差后复采对比。</p>
        </div>
      </section>` : ""}`;
  }

  /* ------------------------------------------------------------------ */
  /* page 05 — Design Iteration                                         */
  /* ------------------------------------------------------------------ */

  let VERSIONS = (D && (D.analysis_versions || D.candidates)) || [];
  let CAND2 = (P && P.candidates_v2) || [];
  let BEST2 = (P && P.best_candidate) || null;

  function paretoFront(list) {
    return list.filter((c) => !list.some((o) => o !== c && o.rms <= c.rms && o.mtf >= c.mtf && (o.rms < c.rms || o.mtf > c.mtf)));
  }

  function isFront(c) { return paretoFront(VERSIONS).some((x) => x.id === c.id); }

  function selectedCandidate() { return VERSIONS.find((c) => c.id === state.iteration.selected) || VERSIONS[0]; }

  function viewIteration() {
    if (!VERSIONS.length && !CAND2.length) return iterationEmpty();
    if (!VERSIONS.length) {
      return `
      ${pageHead("05", "DESIGN ITERATION", "把每一轮改动，变成可比较的证据。",
        "候选库已连接真实 ZMX；Pareto 对比需要至少一个已采集的 Zemax 版本。",
        `<button class="btn btn-ghost" type="button" id="iter-help">决策口径</button>`)}
      ${contractGateHTML()}
      ${candidateManagerHTML()}
      ${harnessPanelHTML()}
      ${supervisorPanelHTML()}
      ${evaluationPanelHTML()}
      <section class="panel"><div class="panel-head"><div><div class="panel-kicker">PARETO FRONTIER</div>
        <div class="panel-title">暂无可对比版本</div></div><span class="badge badge-warn">MISSING</span></div>
        <div class="panel-body"><div class="small muted">先对候选执行“评价”（Zemax + Optiland）并采集至少一个版本，才会显示 RMS/MTF 前沿。缺失数据不补零。</div></div></section>`;
    }
    return `
      ${pageHead("05", "DESIGN ITERATION", "把每一轮改动，变成可比较的证据。",
        "原始模型、候选模型与 Pareto 前沿。推荐必须说明理由，也必须说明代价。",
        `<button class="btn btn-secondary" type="button" id="export-iter">${iconDownload()} 导出迭代记录</button>
         <button class="btn btn-ghost" type="button" id="iter-help">决策口径</button>`)}
      ${contractGateHTML()}
      ${candidateManagerHTML()}
      ${harnessPanelHTML()}
      ${supervisorPanelHTML()}
      ${evaluationPanelHTML()}
      ${timelineHTML()}
      <div class="iter-grid">
        <div class="iter-main">
          <section class="figure">
            <div class="figure-head">
              <div><div class="panel-kicker">PARETO FRONTIER</div><div class="figure-title">成像质量与像差的取舍</div><div class="figure-sub">RMS Spot 越低越好 · MTF@50 越高越好 · 全部为真实 Zemax 版本</div></div>
              <div class="pareto-toolbar"><button class="chip ${state.iteration.frontOnly ? "active" : ""}" type="button" id="front-only">只看前沿</button></div>
            </div>
            <div class="figure-body" id="pareto-area">${paretoSVG()}</div>
            <div class="figure-foot"><span>SOURCE 全部候选 = 真实 Zemax 版本</span><span>${badge("live", "无合成数据", false)}</span></div>
          </section>
          <section class="panel">
            <div class="panel-head"><div><div class="panel-kicker">ANALYSIS VERSIONS</div><div class="panel-title">分析版本</div></div><span class="badge badge-neutral" id="cand-count">${VERSIONS.length} 个</span></div>
            <div class="panel-body" style="padding:0 12px" id="cand-table">${candidateTableHTML()}</div>
            <div class="panel-foot"><span>分析版本来自当前项目的真实 Zemax 采集；候选设计请使用上方候选库。</span><button class="link-btn" type="button" id="iter-prov">数据说明</button></div>
          </section>
        </div>
        <aside class="iter-side" id="recommend">${recommendHTML()}</aside>
      </div>`;
  }

  function timelineHTML() {
    const items = CAND2.length
      ? CAND2.map((c) => ({
          round: c.candidate_id.slice(-8), kind: "real",
          title: c.creation_method || "candidate",
          date: (c.created_at || "").slice(0, 10),
          meta: `${c.decision || "PENDING"} · ${(c.constraints_status || "UNKNOWN")} · ${c.metrics && c.metrics.rms_worst_um != null ? "RMS " + fmt(c.metrics.rms_worst_um, 2) + " µm" : "未评价"}`
        }))
      : VERSIONS.map((c, i) => ({
          round: c.round || `R${i + 1}`, kind: "real", title: c.label,
          date: "", meta: `RMS ${fmt(c.rms, 2)} µm · MTF ${fmt(c.mtf, 3)}`
        }));
    items.push({ round: "plan", kind: "plan", title: "下一轮计划", date: "待开始", meta: "接受候选后才生成计划" });
    return `<div class="timeline" id="timeline" aria-label="迭代时间线">
      ${items.map((it) => `<button class="timeline-item ${it.kind} ${state.iteration.round === it.round ? "active" : ""}" type="button" data-round="${it.round}">
        <div class="timeline-dot"></div>
        <div class="timeline-round">${it.round} · ${it.date}</div>
        <div class="timeline-title">${esc(it.title)}</div>
        <div class="timeline-meta">${esc(it.meta)}</div>
      </button>`).join("")}
    </div>`;
  }

  function initialDesignControlsHTML() {
    const L = P.knowledge_library || {};
    const cases = (L.cases || []).filter((c) => c.available);
    if (!cases.length) {
      return `<span class="small muted">无可用真实案例（要求 ZMX 存在且哈希匹配）</span>`;
    }
    return `<span class="row" style="gap:6px;align-items:center">
      <label class="sr-only" for="cand-case">初始结构案例</label>
      <select class="input" id="cand-case" style="max-width:230px;height:30px;padding:2px 8px">
        ${cases.map((c) => `<option value="${esc(c.case_id)}">${esc(c.title || c.case_id)} · ${esc(c.system_class || "")}</option>`).join("")}
      </select>
      <button class="chip" type="button" id="cand-create">从案例创建初始候选</button>
    </span>`;
  }

  function candidateManagerHTML() {
    if (!CAND2.length) {
      return `<section class="panel" style="margin-bottom:16px"><div class="panel-head"><div><div class="panel-kicker">CANDIDATES / 真实候选库</div><div class="panel-title">暂无候选</div></div>${initialDesignControlsHTML()}</div>
        <div class="panel-body"><div class="empty-block"><div class="empty-text">从知识库案例创建初始候选，或在下方导入 ZMX 后再派生。没有记录时不会显示任何假设候选。</div></div></div></section>`;
    }
    const rows = CAND2.map((c) => {
      const m = c.metrics || {};
      const legacy = !!c.legacy_unverified;
      const unverified = c.verification_status === "UNVERIFIED";
      const cls = legacy || unverified ? "warn" : (c.decision === "ACCEPTED" ? "live" : (c.constraints_status === "FAIL" ? "danger" : "neutral"));
      const decision = legacy ? "LEGACY_UNVERIFIED" : (unverified && c.decision === "ACCEPTED" ? "ACCEPTED / UNVERIFIED" : (c.decision || "PENDING"));
      const reason = c.acceptance_reason ? ` title="${esc(c.acceptance_reason)}"` : "";
      return `<tr${reason}>
        <td class="td-strong">${esc(c.candidate_id)}</td>
        <td>${esc(c.creation_method || "")}</td>
        <td class="micro faint">${esc((c.lineage || []).join(" → ") || "—")}</td>
        <td class="num">${fmt(m.rms_worst_um, 2)}</td>
        <td class="num">${fmt(m.mtf_at_req_T_worst != null ? m.mtf_at_req_T_worst : m.mtf50_T_worst, 3)}</td>
        <td>${esc(c.constraints_status || "UNKNOWN")}</td>
        <td>${badge(cls, decision, false)}</td>
        <td>
          <button class="chip" type="button" data-cand-eval="${c.candidate_id}">评价</button>
          <button class="chip" type="button" data-cand-accept="${c.candidate_id}">接受</button>
          <button class="chip" type="button" data-cand-reject="${c.candidate_id}">拒绝</button>
          <button class="chip" type="button" data-cand-rollback="${c.candidate_id}">回退</button>
        </td></tr>`;
    }).join("");
    return `<section class="panel" style="margin-bottom:16px">
      <div class="panel-head"><div><div class="panel-kicker">CANDIDATES / 真实候选库</div>
        <div class="panel-title">${CAND2.length} 个候选${BEST2 ? " · 当前最佳 " + esc(BEST2) : ""}</div></div>
        <span class="row" style="gap:6px;align-items:center">${initialDesignControlsHTML()}
        <button class="chip" type="button" id="cand-refresh">刷新</button></span></div>
      <div class="panel-body" style="padding:0 12px"><table class="prescription" style="width:100%">
        <thead><tr><th>ID</th><th>来源</th><th>血缘</th><th>RMS µm</th><th>MTF</th><th>约束</th><th>决策</th><th>操作</th></tr></thead>
        <tbody>${rows}</tbody></table>
        ${legacyAuditSummaryText()}
        <div class="small muted" style="padding:8px 0">接受需要：独立评价已关联 + 硬约束 PASS；历史 ACCEPTED 无合同 SHA 时显示 LEGACY_UNVERIFIED，需重新评价。回退会把最佳版本指回最近 ACCEPTED 祖先。</div>
      </div></section>`;
  }

  function filteredCands() {
    let list = VERSIONS;
    if (state.iteration.round === "R1") list = list.filter((c) => c.round === "R1");
    else if (state.iteration.round === "R2") list = list.filter((c) => c.round === "R2");
    else if (state.iteration.round === "R3") list = list.filter((c) => c.round.startsWith("S"));
    if (state.iteration.frontOnly) list = list.filter((c) => isFront(c));
    return list;
  }

  function axisBase(w, h, m) {
    return { w, h, x0: m.l, x1: w - m.r, y0: m.t, y1: h - m.b };
  }

  function linePath(pts) {
    return pts.map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(2)} ${p[1].toFixed(2)}`).join(" ");
  }

  function paretoSVG() {
    const W = 960, H = 500;
    const g = axisBase(W, H, { l: 72, r: 36, t: 34, b: 72 });
    const xs = VERSIONS.map((c) => Number(c.rms)).filter(Number.isFinite);
    const ys = VERSIONS.map((c) => Number(c.mtf)).filter(Number.isFinite);
    const xMin = xs.length ? Math.min(...xs) * 0.9 : 0;
    const xMax = xs.length ? Math.max(...xs) * 1.1 : 1;
    const yMax = ys.length ? Math.max(...ys) * 1.15 : 1;
    const x = (v) => g.x0 + ((v - xMin) / ((xMax - xMin) || 1)) * (g.x1 - g.x0);
    const y = (v) => g.y1 - (v / (yMax || 1)) * (g.y1 - g.y0);
    let s = "";
    for (let k = 0; k <= 4; k++) {
      const xv = xMin + (xMax - xMin) * k / 4;
      s += `<line class="grid" x1="${x(xv)}" x2="${x(xv)}" y1="${g.y0}" y2="${g.y1}"/>`;
      s += `<text x="${x(xv)}" y="${g.y1 + 18}" text-anchor="middle">${xv.toFixed(2)}</text>`;
    }
    for (let k = 0; k <= 4; k++) {
      const yv = yMax * k / 4;
      s += `<line class="grid" x1="${g.x0}" x2="${g.x1}" y1="${y(yv)}" y2="${y(yv)}"/>`;
      s += `<text x="${g.x0 - 10}" y="${y(yv) + 4}" text-anchor="end">${yv.toFixed(3)}</text>`;
    }
    s += `<line class="axis" x1="${g.x0}" x2="${g.x1}" y1="${g.y1}" y2="${g.y1}"/>`;
    s += `<line class="axis" x1="${g.x0}" x2="${g.x0}" y1="${g.y0}" y2="${g.y1}"/>`;
    s += `<text x="${(g.x0 + g.x1) / 2}" y="${H - 18}" text-anchor="middle" class="axis-title">RMS SPOT / µM · 越低越好 →</text>`;
    s += `<text transform="translate(20 ${(g.y0 + g.y1) / 2}) rotate(-90)" text-anchor="middle" class="axis-title">MTF / HIGHER IS BETTER →</text>`;

    const front = paretoFront(VERSIONS).slice().sort((a, b) => a.rms - b.rms);
    s += `<path class="front" d="${linePath(front.map((c) => [x(c.rms), y(c.mtf)]))}"/>`;
    const off = {};
    VERSIONS.forEach((c, i) => { off[c.id] = [i % 2 ? 10 : -10, i % 3 ? 14 : -12]; });
    const dim = state.iteration.frontOnly;
    VERSIONS.forEach((c) => {
      const on = isFront(c);
      const sel = state.iteration.selected === c.id;
      const op = dim && !on ? 0.22 : 1;
      const [dx, dy] = off[c.id] || [8, 12];
      const px = x(c.rms), py = y(c.mtf);
      s += `<g data-cand="${c.id}" style="cursor:pointer" opacity="${op}">`;
      if (c.real) s += `<circle class="${sel ? "pt-selected" : "pt-real"}" cx="${px}" cy="${py}" r="7"/>`;
      else s += `<rect class="${sel ? "pt-selected" : "pt-synth"} ${on ? "front" : ""}" x="${px - 5}" y="${py - 5}" width="10" height="10" rx="1"/>`;
      s += `<text class="pt-label ${c.real ? "real" : ""}" x="${px + dx}" y="${py + dy}" text-anchor="${dx < 0 ? "end" : "start"}">${c.label}</text>`;
      if (sel) s += `<circle cx="${px}" cy="${py}" r="13" fill="none" stroke="#5E6AD2" stroke-width="2" opacity=".9"/>`;
      s += `</g>`;
    });
    return `<div class="pareto-wrap"><svg class="pareto-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="Pareto 前沿：RMS Spot 与 MTF 的候选分布">
      <desc>实心圆为真实 Zemax 版本，方块为候选分布；折线连接非支配候选。</desc>${s}</svg></div>
      <div class="legend"><span class="legend-item"><span class="legend-swatch box" style="border-radius:50%;background:var(--terracotta)"></span><span style="color:var(--muted)">ZMX 实测</span></span><span class="legend-item"><span class="legend-swatch box" style="background:var(--surface-paper);border:1.5px solid var(--text)"></span><span style="color:var(--muted)">Zemax 版本</span></span><span class="legend-item" style="color:var(--data-1)"><span class="legend-swatch"></span><span style="color:var(--muted)">Pareto 前沿</span></span><span class="legend-item"><span class="micro faint">全部为真实采集版本</span></span></div>`;
  }

  function candidateTableHTML() {
    const list = filteredCands();
    if (!list.length) return `<div class="empty-block" style="margin:16px"><div class="empty-title">该轮次暂无候选</div><div class="empty-text">切换到“全部”轮次查看完整候选表。</div></div>`;
    return `<table class="candidates">
      <thead><tr><th>ID</th><th>轮次</th><th>来源</th><th class="num">RMS / µm</th><th class="num">MTF</th><th class="num">畸变 / %</th><th class="num">片数</th><th>Pareto</th><th></th></tr></thead>
      <tbody>${list.map((c) => {
        const on = isFront(c);
        const sel = state.iteration.selected === c.id;
        return `<tr data-cand-row="${c.id}" class="${sel ? "selected" : ""} ${state.iteration.frontOnly && !on ? "dim" : ""}">
          <td class="td-strong">${c.label}</td><td>${c.round}</td>
          <td><span class="source-tag ${c.real ? "real" : "synth"}">${c.real ? "ZMX" : "SYNTH"}</span></td>
          <td class="num">${fmt(c.rms, 2)}</td><td class="num">${fmt(c.mtf, 3)}</td><td class="num">${fmt(c.distortion, 2)}</td><td class="num">${c.elements}</td>
          <td>${on ? '<span class="badge badge-info">前沿</span>' : '<span class="badge badge-neutral">被支配</span>'}</td>
          <td><button class="link-btn" type="button" data-cand-pick="${c.id}">查看</button></td>
        </tr>`;
      }).join("")}</tbody></table>`;
  }

  function recommendHTML() {
    const c = selectedCandidate();
    const on = isFront(c);
    const accepted = state.iteration.accepted && c.id === state.iteration.selected;
    const title = c.real ? `${c.label} · 真实版本` : `${c.label} · ${on ? "前沿候选" : "被支配候选"}`;
    const bestMtf = paretoFront(VERSIONS).reduce((a, b) => (a.mtf > b.mtf ? a : b));
    const bestRms = paretoFront(VERSIONS).reduce((a, b) => (a.rms < b.rms ? a : b));
    const dom = VERSIONS.find((o) => o !== c && o.rms <= c.rms && o.mtf >= c.mtf && (o.rms < c.rms || o.mtf > c.mtf));
    let reasons = [];
    if (c.real) {
      const mtfT = targetVal("mtf50"), rmsT = targetVal("rms");
      const verdict = (mtfT !== null && c.mtf >= mtfT) && (rmsT !== null && c.rms <= rmsT)
        ? "已达到本项目设定的目标。" : "适合作为基线，不适合作为最终候选。";
      reasons = [
        `Zemax 实测版本，可直接复现；当前 MTF@50 最差 T ${fmt(c.mtf, 3)}，RMS ${fmt(c.rms, 2)} µm。`,
        mtfT !== null || rmsT !== null
          ? `对照本项目目标（MTF ${mtfT !== null ? `≥ ${targetText("mtf50")}` : "未设定"} / RMS ${rmsT !== null ? `≤ ${targetText("rms")}` : "未设定"}）：${verdict}`
          : "本项目尚未在需求中设定 MTF/RMS 目标；先补全需求再判断候选优劣。",
        "真实数据是 Pareto 的锚点：它告诉你当前系统离目标有多远。"
      ];
    } else if (!on && dom) {
      reasons = [
        `被 ${dom.label} 支配：${dom.label} 的 RMS 不高于 ${fmt(c.rms, 2)} µm，MTF 不低于 ${fmt(c.mtf, 3)}。`,
        "在当前两目标下，没有理由继续投入这个候选。",
        "除非它在你尚未纳入的第三目标（成本、公差、热稳定性）上有明确优势。"
      ];
    } else {
      reasons = [
        `位于 Pareto 前沿：RMS ${fmt(c.rms, 2)} µm，MTF ${fmt(c.mtf, 3)}，畸变 ${fmt(c.distortion, 2)}%。`,
        `前沿上 MTF 最高的是 ${bestMtf.label}（${fmt(bestMtf.mtf, 3)}），RMS 最低的是 ${bestRms.label}（${fmt(bestRms.rms, 2)} µm）。`,
        "选择取决于你愿意为 MTF 付出多少 RMS、片数与公差成本。"
      ];
    }
    const compare = ["C4", "C5", "REAL-OPT"].filter((id) => id !== c.id).map((id) => {
      const o = VERSIONS.find((x) => x.id === id);
      if (!o) return "";
      const dm = c.mtf - o.mtf, dr = c.rms - o.rms;
      return `<div class="compare-row"><span class="compare-id">${o.real ? "ZMX" : o.label}</span><span class="compare-text">MTF ${dm >= 0 ? "+" : "−"}${fmt(Math.abs(dm), 3)} · RMS ${dr >= 0 ? "+" : "−"}${fmt(Math.abs(dr), 2)} µm · ${o.elements} 片</span></div>`;
    }).join("");
    return `
      <section class="panel recommend">
        <div class="recommend-head">
          <div class="panel-kicker">RECOMMENDATION</div>
          <div class="recommend-title">${title}</div>
          <div class="recommend-sub">${c.real ? badge("live", "ZMX 实测", true) : badge("synth", "SYNTH 假设", true)} ${on ? badge("info", "Pareto 前沿", false) : badge("neutral", "被支配", false)} ${accepted ? badge("live", "已加入计划", false) : ""}</div>
        </div>
        <div class="recommend-metrics">
          <div class="recommend-metric"><b>${fmt(c.rms, 2)}</b><span>RMS Spot / µm</span></div>
          <div class="recommend-metric"><b>${fmt(c.mtf, 3)}</b><span>MTF@50 T</span></div>
          <div class="recommend-metric"><b>${fmt(c.distortion, 2)}</b><span>畸变 / %</span></div>
          <div class="recommend-metric"><b>${c.elements}</b><span>片数 · ${fmt(c.track, 1)} mm</span></div>
        </div>
        <div class="recommend-body">
          <div class="recommend-section"><div class="recommend-label">推荐理由</div><ul class="recommend-list">${reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul></div>
          <div class="recommend-section"><div class="recommend-label">代价</div><ul class="recommend-list"><li>${c.real ? "真实版本未达目标；继续使用等于接受当前性能。" : `假设候选：${c.elements} 片、总长 ${fmt(c.track, 1)} mm；未在 Zemax 中验证。`}</li><li>${c.real ? "没有引入新变量，风险低。" : "片数增加会带来装调、公差与成本上升。"}</li></ul></div>
          <div class="recommend-section"><div class="recommend-label">与其它候选对比</div>${compare || '<div class="compare-row"><span class="compare-text">无同组候选</span></div>'}</div>
        </div>
        <div class="recommend-actions">
          ${c.real ? `<button class="btn btn-primary btn-block" type="button" id="open-analysis">在成像分析中打开</button>` : `<button class="btn btn-primary btn-block" type="button" id="accept-cand" ${accepted ? "disabled" : ""}>${accepted ? "已加入下一轮计划" : "接受并进入下一轮"}</button>
          <button class="btn btn-secondary btn-block" type="button" id="open-analysis">在成像分析中打开</button>`}
          <div class="caveat">C1–C6 为假设候选，非 Zemax 实测。接受只生成下一轮计划，不写入 ZMX，也不执行优化。</div>
        </div>
      </section>`;
  }

  function renderIterationPanels() {
    const p = $("#pareto-area"); if (p) p.innerHTML = paretoSVG();
    const r = $("#recommend"); if (r) r.innerHTML = recommendHTML();
    const t = $("#cand-table"); if (t) t.innerHTML = candidateTableHTML();
    $$("#timeline .timeline-item").forEach((b) => b.classList.toggle("active", b.dataset.round === state.iteration.round));
    bindPareto();
    bindRecommend();
  }

  function bindPareto() {
    $$("#pareto-area [data-cand]").forEach((el) => el.addEventListener("click", () => {
      state.iteration.selected = el.dataset.cand;
      renderIterationPanels();
    }));
  }

  function bindRecommend() {
    const a = $("#accept-cand");
    if (a) a.addEventListener("click", () => {
      const c = selectedCandidate();
      const T = liveTargets();
      const goal = [
        `MTF@50 ${T.mtf50 ? `≥ ${targetText("mtf50")}` : "目标未设定"}`,
        `RMS ${T.rms ? `≤ ${targetText("rms")}` : "目标未设定"}`,
        `畸变 ${T.distortion ? `≤ ${targetText("distortion")}` : "目标未设定"}`,
        `片数 ≤ ${c.elements}`,
        `总长 ${T.track ? `≤ ${targetText("track")}` : "目标未设定"}`
      ].join("、");
      openDialog({
        title: `接受 ${c.label} 作为下一轮起点？`,
        body: `将把 ${c.label} 与下一轮目标写入迭代计划（保存到项目 iterations/ 目录）：${goal}。<br><br><strong>不会修改 ZMX，也不会执行优化。</strong>`,
        confirm: "生成下一轮计划",
        onConfirm: () => {
          state.iteration.accepted = true;
          const plan = {
            schema: "oda.iteration_plan/1",
            project: (P.project && P.project.id) || "draft",
            baseline: c.label,
            targets: liveTargets(),
            note: "接受候选只生成下一轮计划，不写入 ZMX，也不执行优化",
            generated_at: new Date().toISOString()
          };
          let saved = false;
          try {
            if (window.odaDesktop && typeof window.odaDesktop.saveIterationRecord === "function") {
              saved = !!window.odaDesktop.saveIterationRecord(JSON.stringify(plan));
            }
          } catch (e) { saved = false; }
          closeModal();
          renderIterationPanels();
          toast(saved ? `下一轮计划已保存到项目 iterations/ · ${c.label}` : `已生成下一轮计划（本地未持久化：无桌面桥接）· ${c.label}`);
        }
      });
    });
    const open = $("#open-analysis");
    if (open) open.addEventListener("click", () => { state.version = "optimized"; state.analysis.version = "optimized"; location.hash = "#/analysis"; });
  }

  function exportIteration() {
    const rows = VERSIONS.map((c) => `| ${c.label} | ${c.round} | ${c.real ? "ZMX" : "SYNTH"} | ${fmt(c.rms, 2)} | ${fmt(c.mtf, 3)} | ${fmt(c.distortion, 2)} | ${c.elements} | ${isFront(c) ? "前沿" : "被支配"} |`).join("\n");
    const c = selectedCandidate();
    const T = liveTargets();
    const pid = (P.project && P.project.id) || "draft";
    const timeline = (P.versions || []).map((v, i) => {
      const d = (v.created_at || "").replace("T", " ").slice(0, 16) || "—";
      return `- R${i + 1} ${d} ${v.label || v.version_id}：${v.n_elements != null ? v.n_elements + " 片 " : ""}${v.rms_worst_um != null ? `RMS ${fmt(v.rms_worst_um, 2)} µm，` : ""}${v.mtf50_worst_T != null ? `MTF@50 T ${fmt(v.mtf50_worst_T, 3)}` : ""}`.trim();
    }).join("\n") || "-（无版本记录）";
    const md = `# 迭代记录 · ${projectTitle()}

- 日期：${new Date().toISOString().slice(0, 10)}
- 真实版本：${(P.versions || []).length} 个（均来自本项目的 Zemax 采集）
- 目标：MTF ${T.mtf50 ? `≥ ${targetText("mtf50")}` : "未设定"}，RMS ${T.rms ? `≤ ${targetText("rms")}` : "未设定"}，畸变 ${T.distortion ? `≤ ${targetText("distortion")}` : "未设定"}，片数 ${T.elements ? `≤ ${targetText("elements")}` : "未设定"}，总长 ${T.track ? `≤ ${targetText("track")}` : "未设定"}

## 时间线
${timeline}

## 候选
| ID | 轮次 | 来源 | RMS / µm | MTF@50 | 畸变 / % | 片数 | Pareto |
|---|---|---|---|---|---|---|---|
${rows}

## 当前选择
- ${c.label}：RMS ${fmt(c.rms, 2)} µm，MTF ${fmt(c.mtf, 3)}，畸变 ${fmt(c.distortion, 2)}%，${c.elements} 片。
- 数据来源：${c.real ? `ZMX 实测（${esc(c.version || "")}）` : "假设候选（SYNTH）"}。

> 判定只使用本项目需求（REV ${state.assistant.rev}）中设定的目标。本记录不包含 Zemax 写入或优化执行。`;
    download(`iteration_${pid}_${new Date().toISOString().slice(0, 10)}.md`, md);
    toast("迭代记录已导出（Markdown）");
  }

  /* ------------------------------------------------------------------ */
  /* modals / palette / bindings                                        */
  /* ------------------------------------------------------------------ */

  function openModal(html) {
    const root = $("#modal-root");
    root.innerHTML = `<div class="overlay" data-overlay>${html}</div>`;
    document.body.style.overflow = "hidden";
    const overlay = root.firstElementChild;
    overlay.addEventListener("click", (e) => { if (e.target === overlay) closeModal(); });
    $$("[data-close]", overlay).forEach((b) => b.addEventListener("click", closeModal));
    setTimeout(() => {
      const f = overlay.querySelector("[autofocus], button, input, textarea");
      if (f) f.focus();
    }, 0);
  }

  function closeModal() {
    $("#modal-root").innerHTML = "";
    document.body.style.overflow = "";
    $("#tooltip").hidden = true;
  }

  function openDialog({ title, body, confirm, onConfirm }) {
    openModal(`
      <div class="modal modal-sm" role="dialog" aria-modal="true" aria-labelledby="dlg-title">
        <div class="modal-head">
          <div><div class="modal-title" id="dlg-title">${esc(title)}</div><div class="modal-sub">不可逆动作确认</div></div>
          <button class="modal-close" type="button" data-close aria-label="关闭">×</button>
        </div>
        <div class="modal-body"><p class="small" style="line-height:1.75">${body}</p></div>
        <div class="modal-foot">
          <button class="btn btn-secondary" type="button" data-close>取消</button>
          <button class="btn btn-primary" type="button" id="dlg-confirm">${esc(confirm)}</button>
        </div>
      </div>`);
    $("#dlg-confirm").addEventListener("click", onConfirm);
  }

  function openProvenance() {
    const rows = [];
    for (const v of (P.versions || [])) {
      rows.push(`<div class="source-row"><span class="source-key">REAL</span><span class="source-val">${esc(v.label || v.version_id)}：Zemax 2024 R1 采集 ${(v.created_at || "").replace("T", " ").slice(0, 16)}，SHA256 ${esc(shortSha(v.sha256))}。</span></div>`);
    }
    const synth = VERSIONS.filter((c) => !c.real);
    if (synth.length) {
      rows.push(`<div class="source-row"><span class="source-key">SYNTH</span><span class="source-val">${synth.length} 个假设候选，未在 Zemax 中验证。</span></div>`);
    }
    const missing = Object.entries(AVAIL).filter(([, ok]) => !ok).map(([k]) => k);
    if (missing.length) {
      rows.push(`<div class="source-row"><span class="source-key">MISSING</span><span class="source-val">未采集：${esc(missing.join("、"))}。</span></div>`);
    }
    if (!rows.length) rows.push(`<div class="source-row"><span class="source-key">EMPTY</span><span class="source-val">当前项目没有采集数据，也没有假设候选。</span></div>`);
    openModal(`
      <div class="modal" role="dialog" aria-modal="true" aria-labelledby="prov-title">
        <div class="modal-head">
          <div><div class="modal-title" id="prov-title">数据说明</div><div class="modal-sub">当前项目（${esc(projectTitle())}）的数据来源。</div></div>
          <button class="modal-close" type="button" data-close aria-label="关闭">×</button>
        </div>
        <div class="modal-body">
          <div class="stack-16">
            <div class="source-block">${rows.join("")}</div>
            <div class="note note-info"><span class="dot dot-accent"></span><span>应用只读取本项目的采集结果；不调用 ZOS-API、不执行优化、不修改 ZMX。</span></div>
            <div class="note note-warn"><span class="dot dot-warn"></span><span>所有"建议"都是规则化设计建议，不是已执行的优化结果；接受候选只生成下一轮计划。</span></div>
          </div>
        </div>
        <div class="modal-foot"><button class="btn btn-primary" type="button" data-close>知道了</button></div>
      </div>`);
  }

  function openHelp() {
    openModal(`
      <div class="modal modal-sm" role="dialog" aria-modal="true" aria-labelledby="help-title">
        <div class="modal-head">
          <div><div class="modal-title" id="help-title">快捷键与交互</div><div class="modal-sub">原型支持键盘与鼠标操作。</div></div>
          <button class="modal-close" type="button" data-close aria-label="关闭">×</button>
        </div>
        <div class="modal-body">
          <div class="stack-12 small">
            <div class="row-between"><span>打开命令面板</span><span class="mono">⌘/Ctrl + K</span></div>
            <div class="row-between"><span>首页 / 五个模块</span><span class="mono">Alt + 0…5</span></div>
            <div class="row-between"><span>关闭弹层</span><span class="mono">Esc</span></div>
            <div class="row-between"><span>MTF 悬停读数</span><span class="mono">在图上移动</span></div>
            <div class="row-between"><span>Pareto 选择候选</span><span class="mono">点击点或表格行</span></div>
            <div class="row-between"><span>镜面参数</span><span class="mono">hover S1–S6</span></div>
          </div>
        </div>
        <div class="modal-foot"><button class="btn btn-primary" type="button" data-close>关闭</button></div>
      </div>`);
  }

  function openDecisionHelp() {
    openModal(`
      <div class="modal modal-sm" role="dialog" aria-modal="true" aria-labelledby="dh-title">
        <div class="modal-head">
          <div><div class="modal-title" id="dh-title">决策口径</div><div class="modal-sub">Pareto 前沿与推荐逻辑。</div></div>
          <button class="modal-close" type="button" data-close aria-label="关闭">×</button>
        </div>
        <div class="modal-body">
          <div class="stack-16 small">
            <div><div class="panel-kicker mb-16">两目标</div><p>横轴 RMS Spot（越低越好），纵轴 MTF@50（越高越好）。两个目标同时更优的点支配另一个点；不被任何点支配的点构成 Pareto 前沿。</p></div>
            <div><div class="panel-kicker mb-16">真实 vs 假设</div><p>实心圆是真实 Zemax 版本（Baseline / Optimized）；空心方块是 C1–C6 假设候选，未在 Zemax 中验证。二者不能混为一谈。</p></div>
            <div><div class="panel-kicker mb-16">推荐</div><p>推荐只在前沿候选中产生，并且必须说明代价：片数、总长、畸变与验证状态。接受候选只生成下一轮计划，不写入 ZMX。</p></div>
          </div>
        </div>
        <div class="modal-foot"><button class="btn btn-primary" type="button" data-close>关闭</button></div>
      </div>`);
  }

  function openRules() {
    openModal(`
      <div class="modal" role="dialog" aria-modal="true" aria-labelledby="rules-title">
        <div class="modal-head">
          <div><div class="modal-title" id="rules-title">审查规则（节选）</div><div class="modal-sub">来自 knowledge/kb/design_rules.yaml 的真实规则条目。</div></div>
          <button class="modal-close" type="button" data-close aria-label="关闭">×</button>
        </div>
        <div class="modal-body" style="padding:0 12px">
          <table>
            <thead><tr><th>ID</th><th>规则</th><th>类别</th><th>阈值</th></tr></thead>
            <tbody>
              <tr><td class="td-strong">SPEC-FIELD-001</td><td>视场定义不得重复</td><td>spec</td><td class="num">—</td></tr>
              <tr><td class="td-strong">MAN-ET-001</td><td>元件边缘厚度下限</td><td>manufacturability</td><td class="num">≥0.2 mm</td></tr>
              <tr><td class="td-strong">MAN-GAP-001</td><td>空气间隔最小值</td><td>manufacturability</td><td class="num">≥0.05 mm</td></tr>
              <tr><td class="td-strong">MAN-RD-001</td><td>曲率半径与口径比</td><td>manufacturability</td><td class="num">≥1.2</td></tr>
            </tbody>
          </table>
        </div>
        <div class="modal-foot"><button class="btn btn-primary" type="button" data-close>关闭</button></div>
      </div>`);
  }

  function openPalette() {
    openModal(`
      <div class="palette" role="dialog" aria-modal="true" aria-label="命令面板">
        <input class="palette-input" id="palette-input" placeholder="搜索页面、案例或命令…" autofocus>
        <div class="palette-list" id="palette-list"></div>
        <div class="palette-foot"><span>↑↓ 选择</span><span>Enter 打开</span><span>Esc 关闭</span></div>
      </div>`);
    const input = $("#palette-input");
    let active = 0;
    function items(q) {
      const pages = Object.entries(PAGE_META).map(([id, m]) => ({ kind: "页面", label: `${m.num} ${m.crumb}`, sub: m.cn, go: `#/${id}` }));
      const projects = (CTX.recent_projects || []).map((p) => ({ kind: "项目", label: p.name, sub: p.kind || "", project: p.id }));
      const cases = CASES.filter((c) => c.real).map((c) => ({ kind: "案例", label: c.name, sub: c.type, case: c.id }));
      const acts = [
        { kind: "命令", label: "数据说明", sub: "真实 / 假设 / 缺失", action: "prov" },
        { kind: "命令", label: "快捷键", sub: "键盘与交互", action: "help" }
      ];
      const all = [...pages, ...projects, ...cases, ...acts];
      if (!q.trim()) return all;
      const s = q.toLowerCase();
      return all.filter((x) => `${x.label} ${x.sub}`.toLowerCase().includes(s));
    }
    function renderList(q) {
      const list = items(q);
      active = 0;
      $("#palette-list").innerHTML = list.length ? list.map((x, i) => `<button class="palette-item ${i === 0 ? "active" : ""}" type="button" data-idx="${i}"><span class="palette-num">${x.kind === "页面" ? x.label.slice(0, 2) : x.kind === "案例" ? "KB" : "⌘"}</span><span>${esc(x.label)}</span><span class="palette-hint">${esc(x.sub)}</span></button>`).join("") : `<div class="empty-block" style="margin:8px"><div class="empty-title">NO MATCH</div><div class="empty-text">没有匹配的页面、案例或命令。</div></div>`;
      $$("#palette-list .palette-item").forEach((b) => b.addEventListener("click", () => choose(list[parseInt(b.dataset.idx, 10)])));
    }
    function choose(x) {
      if (!x) return;
      closeModal();
      if (x.go) location.hash = x.go;
      else if (x.project) { if (window.odaDesktop) window.odaDesktop.openProject(x.project); }
      else if (x.case) { state.kb.selected = x.case; location.hash = "#/knowledge"; if (currentPage() === "knowledge") { renderKbList(); renderKbDetail(); } }
      else if (x.action === "prov") openProvenance();
      else if (x.action === "help") openHelp();
    }
    input.addEventListener("input", () => renderList(input.value));
    input.addEventListener("keydown", (e) => {
      const list = items(input.value);
      if (e.key === "ArrowDown") { e.preventDefault(); active = Math.min(list.length - 1, active + 1); }
      else if (e.key === "ArrowUp") { e.preventDefault(); active = Math.max(0, active - 1); }
      else if (e.key === "Enter") { e.preventDefault(); choose(list[active]); return; }
      $$("#palette-list .palette-item").forEach((b, i) => b.classList.toggle("active", i === active));
      $$("#palette-list .palette-item")[active]?.scrollIntoView({ block: "nearest" });
    });
    renderList("");
  }

  /* ------------------------------------------------------------------ */
  /* bindings                                                           */
  /* ------------------------------------------------------------------ */

  function bindPage(page) {
    if (page === "chat") { bindChat(); return; }
    if (page === "home") bindHome();
    if (page === "assistant") {
      bindAssistant();
      refreshQuestion();
    }
    if (page === "review") bindReview();
    if (page === "knowledge") bindKnowledge();
    if (page === "analysis") { bindAnalysis(); if (window.odaBindBundles) window.odaBindBundles(document); }
    if (page === "iteration") bindIteration();
  }

  let questionRequest = 0;
  async function refreshQuestion() {
    const request = ++questionRequest;
    const revision = state.assistant.rev;
    state.assistant.questionLoading = true;
    renderThread();
    const res = await contractCall("nextQuestion", {}, { save: false });
    if (request !== questionRequest) return;
    if (revision !== state.assistant.rev) return refreshQuestion();
    state.assistant.questionLoading = false;
    state.assistant.question = res.ok ? res.question : null;
    state.assistant.deferred = res.deferred || [];
    if (res.ok && Array.isArray(res.pending)) {
      // The service projects pending from the live queue; legacy saved
      // contracts may still carry a stale parser list.
      state.assistant.pending = res.pending.map((p) => p.key || p);
    }
    if (!res.ok) setAssistantStatus(`检查缺失条件失败：${res.error || "服务不可用"}`, true);
    renderThread();
    renderReqPanel();
  }

  function setAssistantStatus(message, error = false) {
    state.assistant.parseMessage = message;
    state.assistant.parseError = error;
    const status = $("#parse-status");
    if (status) {
      status.hidden = !message;
      status.className = `note ${error ? "note-warn" : "note-info"} mt-12`;
      status.textContent = message;
    }
  }

  async function answerCurrentQuestion(as, value) {
    const q = state.assistant.question;
    if (typeof value === "string") value = value.trim();
    if (!q || state.assistant.saving || state.assistant.parsing) return;
    if (as !== "skip" && (value === "" || value === null || value === undefined)) { toast("请先输入回答，或选择跳过"); return; }
    if (as !== "skip" && q.type === "number" && !Number.isFinite(Number(value))) { toast("请输入有效数值"); return; }
    state.assistant.saving = true;
    renderThread();
    try {
      const res = await contractCall("answer", { key: q.key, value: as === "skip" ? "" : q.type === "number" ? Number(value) : value, as },
        { summary: as === "skip" ? `跳过：${q.key}` : `${as === "assumed" ? "采用建议值（假设）" : "回答澄清"}：${q.key} = ${value}` });
      if (!res.ok) { setAssistantStatus(`保存失败：${res.error || "未知错误"}`, true); return; }
      state.assistant.answerDraft = {};
      saveAssistantDraft();
      await refreshQuestion();
      updateRevBadges();
      renderReqPanel();
      setAssistantStatus(as === "skip" ? "已留待稍后确认，其他条件可继续填写。" : as === "assumed" ? "已采用建议值并标记为假设，仍需验证。" : "回答已保存，Design Contract 已更新。");
    } finally {
      state.assistant.saving = false;
      renderThread();
    }
  }

  async function resumeDeferredQuestions() {
    if (state.assistant.saving || state.assistant.parsing) return;
    state.assistant.saving = true;
    try {
      const res = await contractCall("resumeQuestions", {}, { summary: "恢复稍后确认的问题" });
      if (!res.ok) { setAssistantStatus(`恢复失败：${res.error || ""}`, true); return; }
      await refreshQuestion(); updateRevBadges(); renderReqPanel();
      setAssistantStatus("已恢复稍后确认的问题。");
    } finally {
      state.assistant.saving = false;
      renderThread();
    }
  }

  async function generateContract() {
    if (state.assistant.saving || state.assistant.parsing) return;
    state.assistant.saving = true;
    try {
      const validated = await contractCall("validate", {}, { save: false });
      if (!validated.ok || (validated.errors || []).length) {
        setAssistantStatus(`契约校验未通过：${validated.error || (validated.errors || []).join("；")}`, true);
        return;
      }
      const saved = await contractCall("save", {}, { summary: "生成 Design Contract" });
      if (!saved.ok) { setAssistantStatus(`保存失败：${saved.error || ""}`, true); return; }
      updateRevBadges(); renderReqPanel();
      setAssistantStatus(`Design Contract 已保存 · REV ${state.assistant.rev}${state.assistant.pending.length ? ` · ${state.assistant.pending.length} 项待确认` : " · 关键条件已收齐"}`);
    } finally {
      state.assistant.saving = false;
      renderThread();
    }
  }

  async function adoptAssumptions() {
    if (state.assistant.saving || state.assistant.parsing) return;
    const cells = assumedCells();
    if (!cells.length) { setAssistantStatus("当前没有待采用的工程假设。"); renderThread(); return; }
    state.assistant.saving = true;
    try {
      const rows = cells.map(([key, cell]) => ({
        key,
        value: cell.value,
        unit: cell.unit || "",
        source: "assumed",
        evidence: `${cell.evidence || "工程假设"}；用户确认采用（来源仍为假设）`,
        confirmed: true
      }));
      const res = await contractCall("setCells", { cells: rows }, { summary: `采用 ${rows.length} 项工程假设` });
      if (!res.ok) { setAssistantStatus(`采用失败：${res.error || ""}`, true); return; }
      await refreshQuestion(); updateRevBadges(); renderReqPanel();
      setAssistantStatus(`已采用 ${rows.length} 项工程假设，来源仍标记为假设。`);
    } finally {
      state.assistant.saving = false;
      renderThread();
    }
  }

  function returnToConfirm() {
    if ((state.assistant.deferred || []).length) { resumeDeferredQuestions(); return; }
    const input = $("#assistant-input");
    if (input) { input.focus(); }
    setAssistantStatus("当前没有排队中的问题；可在上方补充或修改需求后重新解析。");
  }

  function bindAssistant() {
    const view = $("#view");
    if (view.dataset.assistantClickBound !== "1") {
      view.dataset.assistantClickBound = "1";
      view.addEventListener("click", (e) => {
      const c = e.target.closest("[data-confirm]");
      if (c) { markConfirmed(c.dataset.confirm); return; }
      const ed = e.target.closest("[data-edit]");
      if (ed) { openEditModal(ed.dataset.edit); return; }
      const qc = e.target.closest("[data-qchoice]");
      if (qc) { answerCurrentQuestion("user", qc.dataset.qchoice); return; }
      if (e.target.closest("#q-submit")) { answerCurrentQuestion("user", ($("#q-answer") || {}).value || ""); return; }
      if (e.target.closest("#q-assume")) { answerCurrentQuestion("assumed", (state.assistant.question.suggestion || {}).value); return; }
      if (e.target.closest("#q-skip")) { answerCurrentQuestion("skip", ""); return; }
      if (e.target.closest("#resume-questions") || e.target.closest("#return-confirm")) {
        returnToConfirm();
        return;
      }
      if (e.target.closest("#adopt-assumptions")) { adoptAssumptions(); return; }
      if (e.target.closest("#keep-assumptions")) {
        setAssistantStatus("已保留未确认假设；生成 Design Contract 或提示词时会单列，不会冒充硬约束。");
        renderThread();
        return;
      }
      if (e.target.closest("#generate-contract") || e.target.closest("#completion-generate")) {
        generateContract();
        return;
      }
      if (e.target.closest("#parse-rules-btn")) { parseRequirement(true); return; }
      if (e.target.closest("#parse-btn")) { parseRequirement(false); return; }
      if (e.target.closest("#gen-prompt")) { openPrompt("initial_design"); return; }
      if (e.target.closest("#to-review")) { location.hash = "#/review"; return; }
      if (e.target.closest("#manual-save")) {
        if (state.assistant.saving || state.assistant.parsing) return;
        const collected = Object.entries(state.assistant.manualEdits).filter(([, v]) => String(v).trim()).map(([key, raw]) => {
          const v = raw.trim();
          const value = key === "wavelengths_nm" ? v.split(/\s*[/,，]\s*/).map(Number) : !Number.isFinite(Number(v)) ? v : Number(v);
          return { key, value, unit: sunit(key) || MANUAL_UNITS[key] || "", source: "user_specified", evidence: "用户手动填写", confirmed: true };
        });
        if (!collected.length) { toast("请先填写或修改参数"); return; }
        state.assistant.saving = true;
        contractCall("setCells", { cells: collected }, { summary: `手动填写 ${collected.length} 项参数` }).then(async (res) => {
          if (!res.ok) { setAssistantStatus(`保存失败：${res.error || ""}`, true); return; }
          state.assistant.manualEdits = {};
          saveAssistantDraft();
          await refreshQuestion(); updateRevBadges(); renderReqPanel();
          setAssistantStatus(`手动参数已保存 · REV ${state.assistant.rev}`);
        }).finally(() => { state.assistant.saving = false; renderThread(); });
        return;
      }
      if (e.target.closest("#example-btn")) {
        const ta = $("#assistant-input");
        const examples = [
          "设计一望远镜，观察月球环形山",
          "设计一内窥镜物镜，观察胃壁。已知 CCD 靶面为 1.2 × 1.2 mm",
          "设计一个 100× 干式显微物镜，NA 0.9，工作距离 1 mm，盖玻片 0.17 mm",
          "设计一个 50 mm、F/5、全视场 20° 的可见光成像物镜，MTF 在 50 lp/mm 不低于 0.2"
        ];
        if (ta) { ta.value = ta.value.trim() ? ta.value : examples[Math.floor(Math.random() * examples.length)]; saveAssistantDraft(ta.value); ta.focus(); }
        toast("示例已填入输入框 — 点击「解析需求」后才会写入项目需求");
        return;
      }
      if (e.target.closest("#req-help")) {
        openModal(`<div class="modal modal-sm" role="dialog" aria-modal="true"><div class="modal-head"><div><div class="modal-title">设计契约字段说明</div><div class="modal-sub">oda.requirement/2 · 六类来源标注</div></div><button class="modal-close" type="button" data-close aria-label="关闭">×</button></div><div class="modal-body"><div class="stack-12 small"><p><strong>参数来源</strong>：${Object.entries(SOURCE_CN).map(([k, v]) => `${v}(${k})`).join("、")}。用户没有提出的指标不会被写成硬约束。</p><p><strong>统一入口</strong>：自然语言解析、问题回答与手动填写都更新同一份设计契约。原始需求和审计历史保留在项目中。</p><p><strong>待确认</strong>：缺失或歧义条件，必须由用户决定；生成提示词时单列，不冒充硬约束。</p><p><strong>审查</strong>：A 物理一致性（公式）→ B 工程风险（规则）→ C 难度（低/中/高/研究级），全部带依据与未验证前提。</p></div></div><div class="modal-foot"><button class="btn btn-primary" type="button" data-close>关闭</button></div></div>`);
      }
      });
    }
    const ta = $("#assistant-input");
    if (ta) ta.addEventListener("input", () => saveAssistantDraft(ta.value));
    $("#manual-editor")?.addEventListener("toggle", (e) => { state.assistant.manual = e.target.open; });
    view.oninput = (e) => {
      if (e.target.matches("[data-mkey]")) {
        const key = e.target.dataset.mkey;
        const original = fmtVal(key) === "—" ? "" : fmtVal(key);
        if (e.target.value.trim() === original) delete state.assistant.manualEdits[key];
        else state.assistant.manualEdits[key] = e.target.value;
      }
      if (e.target.id === "q-answer" && state.assistant.question) state.assistant.answerDraft = { key: state.assistant.question.key, value: e.target.value };
      saveAssistantDraft();
    };
  }

  const MANUAL_UNITS = {
    efl_mm: "mm", epd_mm: "mm", field_deg: "°", object_height_mm: "mm",
    mtf_freq_lp_mm: "lp/mm", distortion_max_pct: "%", track_max_mm: "mm",
    element_count_max: "片", spot_rms_max_um: "µm", magnification: "×",
    working_distance_mm: "mm", cover_glass_mm: "mm"
  };

  function bindReview() {
    $("#recheck-open")?.addEventListener("click", openRecheck);
    $("#export-review")?.addEventListener("click", exportReview);
    $("#goto-assistant")?.addEventListener("click", () => { location.hash = "#/assistant"; });
    $("#rv-goto-assistant")?.addEventListener("click", () => { location.hash = "#/assistant"; });
    $("#rv-open-ws")?.addEventListener("click", () => window.odaDesktop?.openWorkspace());
    $("#rules-btn")?.addEventListener("click", openRules);
    $("#toggle-evidence")?.addEventListener("click", () => {
      const t = $("#evidence-table");
      if (t) t.style.display = t.style.display === "none" ? "" : "none";
    });
    loadFeasibility();
  }

  const SEV_CN = { critical: "冲突", high: "高", medium: "中", low: "低", info: "提示" };
  const SEV_BADGE = { critical: "danger", high: "danger", medium: "warn", low: "neutral", info: "neutral" };

  function feasItem(f, kind) {
    const unv = (f.unverified || []).map((u) => `<li>${esc(u)}</li>`).join("");
    return `
      <div class="risk-item feas-item" data-feas="${esc(f.id)}">
        <div class="risk-head">
          <span class="badge badge-${SEV_BADGE[f.severity] || "neutral"}">${SEV_CN[f.severity] || f.severity}</span>
          <span class="risk-title">${esc(f.title)}</span>
          <span class="small faint">${esc(kind)} · ${esc(f.id)}</span>
        </div>
        <div class="risk-desc"><strong>约束：</strong>${esc(f.constraint || "—")}</div>
        <div class="risk-desc"><strong>依据：</strong>${esc(f.basis || "—")}</div>
        <div class="risk-desc"><strong>证据：</strong>${esc(f.evidence || "—")}</div>
        ${unv ? `<div class="risk-desc"><strong>尚未验证的前提：</strong><ul class="small" style="margin:4px 0 0 16px">${unv}</ul></div>` : ""}
        ${f.next_step ? `<div class="risk-action"><strong>下一步：</strong>${esc(f.next_step)}</div>` : ""}
      </div>`;
  }

  async function loadFeasibility() {
    const body = $("#feas-body");
    const pill = $("#feas-verdict");
    if (!body) return;
    const res = await contractCall("review", {}, { save: false });
    if (!res.ok || !res.review) {
      body.innerHTML = `<div class="note note-warn"><span class="dot dot-warn"></span><span>可行性计算失败：${esc(res.error || "未知错误")}</span></div>`;
      if (pill) pill.textContent = "不可用";
      return;
    }
    const rv = res.review;
    state.assistant.reviewData = rv;
    const v = rv.verdict || {};
    if (pill) {
      pill.className = "badge badge-" + (v.status === "feasible" ? "live" : v.status === "conflict" ? "danger" : v.status === "risky" ? "warn" : "neutral");
      pill.textContent = v.label || "—";
    }
    const d = rv.difficulty || {};
    const contribs = (d.contributions || []).map((c) => `<li>${esc(c)}</li>`).join("");
    const A = (rv.findings || []).map((f) => feasItem(f, "A 物理一致性")).join("");
    const B = (rv.risks || []).map((f) => feasItem(f, "B 工程风险")).join("");
    const pending = (rv.pending || []).map((q) => `<li>${esc(q)}</li>`).join("");
    body.innerHTML = `
      <div class="verdict-summary">${esc(v.detail || "")}${v.next_step ? ` <strong>下一步：</strong>${esc(v.next_step)}` : ""}</div>
      ${pending ? `<div class="note note-warn mt-12"><span class="dot dot-warn"></span><span><strong>信息不足项（未作为任何结论的依据）：</strong></span><ul style="margin:6px 0 0 16px">${pending}</ul></div>` : ""}
      ${A ? `<div class="req-group mt-12"><div class="req-group-head"><span class="req-group-title">A · 物理一致性检查（确定性公式）</span></div>${A}</div>` : `<div class="small faint mt-12">A 级：参数尚不足以运行物理一致性公式。</div>`}
      ${B ? `<div class="req-group mt-12"><div class="req-group-head"><span class="req-group-title">B · 工程实现风险</span></div>${B}</div>` : ""}
      <div class="req-group mt-12">
        <div class="req-group-head"><span class="req-group-title">C · 实施难度与资源粗评：${esc(d.level || "—")}</span></div>
        <div class="risk-desc">${esc(d.reason || "")}</div>
        ${d.resource_note ? `<div class="risk-desc"><strong>资源粗评：</strong>${esc(d.resource_note)}</div>` : ""}
        ${contribs ? `<div class="risk-desc"><strong>构成：</strong><ul class="small" style="margin:4px 0 0 16px">${contribs}</ul></div>` : ""}
        <div class="small faint mt-8">难度为序数评级（低/中/高/研究级），不是成功概率；各分项标注了加权理由。</div>
      </div>`;
  }

  function bindKnowledge() {
    const search = $("#kb-search");
    if (search) {
      search.addEventListener("input", () => { state.kb.q = search.value; renderKbList(); });
    }
    $("#kb-types")?.addEventListener("click", (e) => {
      const b = e.target.closest("[data-type]");
      if (!b) return;
      state.kb.type = b.dataset.type;
      $$("#kb-types .chip").forEach((x) => x.classList.toggle("active", x === b));
      renderKbList();
    });
    $("#kb-sources")?.addEventListener("click", (e) => {
      const b = e.target.closest("[data-source]");
      if (!b) return;
      state.kb.source = b.dataset.source;
      $$("#kb-sources .chip").forEach((x) => x.classList.toggle("active", x === b));
      renderKbList();
    });
    $("#kb-list")?.addEventListener("click", (e) => {
      const b = e.target.closest("[data-case]");
      if (!b) return;
      state.kb.selected = b.dataset.case;
      renderKbList();
      renderKbDetail();
    });
    $("#kb-detail")?.addEventListener("click", (e) => {
      const s = e.target.closest("[data-similar]");
      if (!s) return;
      state.kb.selected = s.dataset.similar;
      renderKbList();
      renderKbDetail();
    });
    $("#kb-search-project")?.addEventListener("click", () => {
      const q = projectTitle();
      state.kb.q = q;
      state.kb.type = "all";
      state.kb.source = "all";
      if (search) search.value = q;
      $$("#kb-types .chip").forEach((x) => x.classList.toggle("active", x.dataset.type === "all"));
      $$("#kb-sources .chip").forEach((x) => x.classList.toggle("active", x.dataset.source === "all"));
      renderKbList();
      toast(`已按当前工程检索：${q}`);
    });
    $("#kb-submit")?.addEventListener("click", () => toast("原型不开放提交；接入审核与许可证核验后再启用"));
  }

  function openDiagnosisPrompt() {
    const v = versionData();
    const diag = ruleDiagnosis(v);
    const fields = (v.mtf?.at50 || []).map((r, i) =>
      `- ${fieldLong(v, i, r.description)} · T ${fmt(r.T, 4)} · S ${fmt(r.S, 4)}`);
    const targets = Object.entries({ mtf50: "MTF@50 ≥", rms: "RMS Spot ≤", distortion: "畸变 ≤", track: "总长 ≤", elements: "片数 ≤" })
      .filter(([k]) => targetVal(k) != null).map(([k, label]) => `- ${label} ${targetText(k)}`);
    const md = `# 下一轮优化提示词 · ${projectTitle()}

以 ${v.version_id} 为基准，保留原始 ZMX 与 SHA256 ${v.sha256 || "未记录"}。对副本进行调整，并使用相同的视场、波长与采样复核。

## 当前实测
- 最差 RMS Spot ${fmt(worstSpot(v), 3)} µm
- 最大畸变 ${fmt(maxDist(v), 4)} %
- MTF 在 50 lp/mm 的切向和弧矢值
${fields.join("\n") || "本版本没有对应采样。"}

## 已设定目标
${targets.join("\n") || "当前需求未设定定量目标，优化前先确认验收条件。"}

## 待复核的现象
${diag.evidences.map((e) => `- ${e.label} = ${e.value}`).join("\n") || "未触发本地规则。先检查各项采样是否齐全。"}
${(REMEDY[diag.primary] || []).join("\n")}
每轮记录变量、指标变化和代价。没有证据的指标保持未验证。`;
    openModal(`
      <div class="modal" role="dialog" aria-modal="true" aria-labelledby="dp-title">
        <div class="modal-head"><div><div class="modal-title" id="dp-title">下一轮工程提示词</div><div class="modal-sub">基于真实 MTF / Spot / 场曲证据；不执行 Zemax 写入。</div></div><button class="modal-close" type="button" data-close aria-label="关闭">×</button></div>
        <div class="modal-body"><pre class="prompt-pre">${esc(md)}</pre><div class="prompt-note"><span>MODEL oda-prompt-0.2 · 预置模板</span><span>${md.length} chars</span></div></div>
        <div class="modal-foot"><button class="btn btn-secondary" type="button" id="dp-copy">${iconCopy()} 复制</button><button class="btn btn-primary" type="button" data-close>完成</button></div>
      </div>`);
    $("#dp-copy").addEventListener("click", () => copyText(md));
  }

  function openEvidence() {
    const v = versionData();
    const a = v.mtf?.at50 || [];
    const diag = ruleDiagnosis(v);
    const rows = a.map((r, i) => `<tr><td>${esc(fieldLong(v, i, r.description))}</td><td class="num">${fmt(r.T, 3)}</td><td class="num">${fmt(r.S, 3)}</td><td class="num">${r.T != null && r.S != null ? fmt(r.S - r.T, 3) : "—"}</td></tr>`).join("");
    openModal(`
      <div class="modal" role="dialog" aria-modal="true" aria-labelledby="ev-title">
        <div class="modal-head"><div><div class="modal-title" id="ev-title">诊断证据表</div><div class="modal-sub">MTF@50 lp/mm · ${esc(v.version_id)} · 真实分析数据</div></div><button class="modal-close" type="button" data-close aria-label="关闭">×</button></div>
        <div class="modal-body" style="padding:0 12px">
          <table><thead><tr><th>视场</th><th class="num">T</th><th class="num">S</th><th class="num">S−T</th></tr></thead><tbody>${rows}</tbody></table>
          <div class="note note-info" style="margin:16px 12px"><span class="dot dot-accent"></span><span>T/S 分离越大，像散越明显。${diag.primary ? `当前规则判定主像差为「${esc(diag.primary)}」（证据 ${diag.evidences.length} 条，强度 ${diag.strength}）。` : "当前无规则触发。"}</span></div>
        </div>
        <div class="modal-foot"><button class="btn btn-primary" type="button" data-close>关闭</button></div>
      </div>`);
  }

  function exportAnalysis() {
    const v = versionData();
    const diag = ruleDiagnosis(v);
    const T = liveTargets();
    const pid = (P.project && P.project.id) || "draft";
    const missing = [
      !v.mtf?.fields?.length && "MTF",
      !v.spot_meta?.points_available && "点列采样",
      !analysisWavefrontGrid(v) && "波前网格",
      !analysisFcdSeries(v, "field").length && "场曲",
      !analysisFcdSeries(v, "distortion").length && "畸变",
      !v.relative_illumination?.available && "相对照度",
      !v.view3d?.solids?.length && "三维几何",
      !v.images?.layout_3d && "三维导出图",
    ].filter(Boolean);
    const md = `# 成像分析摘要 · ${projectTitle()}

- 项目：${pid}
- 版本：${v.version_id}
- 采集：${captured(v)} · ${engineName(v)}
- SHA256：${v.sha256}
- EFL：${fmt(v.metrics.first_order.efl, 2)} mm
- F/# working：${fmt(v.metrics.first_order.working_fno, 2)}
- RMS Spot 最差：${fmt(worstSpot(v), 2)} µm${T.rms ? `（目标 ≤ ${targetText("rms")}）` : "（目标未设定）"}
- MTF@50 最差 T：${fmt(mtfWorst(v), 3)}${T.mtf50 ? `（目标 ≥ ${targetText("mtf50")}）` : "（目标未设定）"}
- 畸变最大：${fmt(maxDist(v), 3)}%${T.distortion ? `（目标 ≤ ${targetText("distortion")}）` : "（目标未设定）"}
- 总长：${fmt(v.metrics.total_track_mm, 2)} mm${T.track ? `（目标 ≤ ${targetText("track")}）` : "（目标未设定）"}

## 诊断（本地规则，无模型置信度）
${diag.primary ? `主像差判定：${diag.primary}（证据 ${diag.evidences.length} 条，强度 ${diag.strength}）。` : "主像差判定：无规则触发。"}
${diag.secondary ? `次像差判定：${diag.secondary}。` : ""}
证据：
${diag.evidences.map((e) => `- ${e.label} = ${e.value}`).join("\n") || "- 现有采样未触发规则，缺失项未评估。"}

## 与需求目标的对照
- 判定只使用本项目需求（REV ${state.assistant.rev}）中设定的目标；未设定的项不判定。

## 采样与覆盖范围
- MTF 最高频率 ${fmt(v.mtf?.max_freq_lpmm, 2)} lp/mm
- 波前 RMS ${fmt(v.metrics.wavefront_rms_waves, 4)} λ，PV ${fmt(v.metrics.wavefront_pv_waves, 4)} λ
- 相对照度最小值 ${fmt(v.metrics.ri_min, 6)}
- 缺失项 · ${missing.join("、") || "无"}

> 本摘要由桌面应用导出；不修改 ZMX，不执行优化。`;
    ODAViz.download(`analysis_summary_${pid}_${v.version_id}.md`, md, "text/markdown;charset=utf-8");
  }

  function openLegacyAudit() {
    const bridge = window.odaDesktop;
    if (!bridge || !bridge.auditLegacyCandidates) { toast("桥接服务不可用"); return; }
    bridge.auditLegacyCandidates((raw) => {
      let a = {};
      try { a = JSON.parse(raw || "{}"); } catch (e) { a = { ok: false, error: String(raw) }; }
      if (!a.ok) { toast(`审计失败：${a.error || "未知错误"}`); return; }
      const audit = a.audit || {};
      const items = (audit.items || []).filter((x) => x.legacy_unverified);
      const rows = items.map((x) => `<tr>
        <td class="mono">${esc(x.candidate_id)}</td>
        <td>${esc(x.stored_status || "")}</td>
        <td>${esc(x.accepted_at || "—")}</td>
        <td class="mono">${esc((x.candidate_zmx_sha256 || "").slice(0, 12))}</td>
        <td>${badge("warn", "LEGACY_UNVERIFIED", false)}</td></tr>`).join("");
      openModal(`
        <div class="modal" role="dialog" aria-modal="true" aria-labelledby="audit-title">
          <div class="modal-head"><div><div class="modal-title" id="audit-title">历史候选审计（dry-run）</div>
            <div class="modal-sub">只读预览。原始状态、接受时间与模型 SHA 不会被覆盖。</div></div>
            <button class="modal-close" type="button" data-close aria-label="关闭">×</button></div>
          <div class="modal-body">
            <div class="req-summary">
              <div class="req-stat"><div class="req-stat-num">${audit.n_candidates || 0}</div><div class="req-stat-label">候选总数</div></div>
              <div class="req-stat"><div class="req-stat-num">${audit.n_accepted || 0}</div><div class="req-stat-label">ACCEPTED</div></div>
              <div class="req-stat"><div class="req-stat-num">${audit.n_legacy_unverified || 0}</div><div class="req-stat-label">LEGACY_UNVERIFIED</div></div>
            </div>
            ${items.length ? `<table class="prescription" style="width:100%">
              <thead><tr><th>候选</th><th>原状态</th><th>接受时间</th><th>模型 SHA</th><th>有效视图</th></tr></thead>
              <tbody>${rows}</tbody></table>` : `<div class="small muted">没有需要迁移的历史 ACCEPTED 候选。</div>`}
            <p class="small muted mt-12">迁移只写入 <code>verification_status=UNVERIFIED</code>、<code>legacy_unverified=true</code>、
              <code>legacy_reason</code> 与原始记录哈希；不会改成 REJECTED，也不会自动重新接受。</p>
          </div>
          <div class="modal-foot">
            <button class="btn btn-secondary" type="button" data-close>关闭</button>
            ${items.length ? `<button class="btn btn-primary" type="button" id="cand-audit-apply">确认标记为 LEGACY_UNVERIFIED</button>` : ""}
          </div>
        </div>`);
      $("#cand-audit-apply")?.addEventListener("click", () => {
        if (!window.confirm("确认写入历史候选的 LEGACY_UNVERIFIED 元数据？原始状态/时间/模型哈希将保留。")) return;
        bridge.migrateLegacyCandidates(true, true, (raw2) => {
          let r = {};
          try { r = JSON.parse(raw2 || "{}"); } catch (e) { r = { ok: false, error: String(raw2) }; }
          closeModal();
          if (r.ok) { toast(`已标记 ${(r.migration || {}).n_migrated || 0} 个历史候选`); setTimeout(() => location.reload(), 700); }
          else toast(`迁移失败：${r.error || "未知错误"}`);
        });
      });
    });
  }

  function bindIteration() {
    $$("#timeline [data-round]").forEach((b) => b.addEventListener("click", () => {
      state.iteration.round = b.dataset.round;
      if (b.dataset.round === "plan") {
        state.iteration.round = "all";
        toast("下一轮计划尚未生成；先接受一个候选。");
      }
      renderIterationPanels();
    }));
    $("#front-only")?.addEventListener("click", () => {
      state.iteration.frontOnly = !state.iteration.frontOnly;
      $("#front-only").classList.toggle("active", state.iteration.frontOnly);
      renderIterationPanels();
    });
    $("#cand-table")?.addEventListener("click", (e) => {
      const b = e.target.closest("[data-cand-pick]") || e.target.closest("[data-cand-row]");
      if (!b) return;
      state.iteration.selected = b.dataset.candPick || b.dataset.candRow;
      renderIterationPanels();
    });
    bindPareto();
    bindRecommend();
    bindHarness();
    restoreHarness();
    $("#export-iter")?.addEventListener("click", exportIteration);
    $("#iter-prov")?.addEventListener("click", openProvenance);
    $("#iter-help")?.addEventListener("click", openDecisionHelp);
    $$("[data-cand-eval]").forEach((b) => b.addEventListener("click", () => {
      const id = b.dataset.candEval;
      if (!window.odaDesktop || !window.odaDesktop.startCandidateEvaluation) return;
      window.odaDesktop.startCandidateEvaluation(id);
      toast("评价已启动（Zemax + Optiland），完成后刷新候选列表");
    }));
    $$("[data-cand-accept]").forEach((b) => b.addEventListener("click", () => {
      if (!window.odaDesktop || !window.odaDesktop.acceptCandidate) return;
      window.odaDesktop.acceptCandidate(b.dataset.candAccept, (ok) => {
        toast(ok ? "候选已接受" : "接受失败：需要独立评价且硬约束通过");
        if (ok) setTimeout(() => location.reload(), 700);
      });
    }));
    $$("[data-cand-reject]").forEach((b) => b.addEventListener("click", () => {
      if (!window.odaDesktop || !window.odaDesktop.rejectCandidate) return;
      window.odaDesktop.rejectCandidate(b.dataset.candReject, (ok) => {
        toast(ok ? "候选已拒绝" : "拒绝失败");
        if (ok) setTimeout(() => location.reload(), 700);
      });
    }));
    $$("[data-cand-rollback]").forEach((b) => b.addEventListener("click", () => {
      if (!window.odaDesktop || !window.odaDesktop.rollbackCandidate) return;
      window.odaDesktop.rollbackCandidate(b.dataset.candRollback, (ok) => {
        toast(ok ? "已回退到最近接受版本" : "回退失败：没有可回退的已接受祖先");
        if (ok) setTimeout(() => location.reload(), 700);
      });
    }));
    $("#cand-audit")?.addEventListener("click", openLegacyAudit);
    $("#contract-open")?.addEventListener("click", () => { location.hash = "#/assistant"; });
    $("#cand-create")?.addEventListener("click", () => {
      const sel = $("#cand-case");
      if (!sel || !window.odaDesktop || !window.odaDesktop.createInitialCandidate) return;
      window.odaDesktop.createInitialCandidate(sel.value, (raw) => {
        let r = {};
        try { r = JSON.parse(raw); } catch (e) { r = { ok: false, error: String(raw) }; }
        toast(r.ok ? "初始候选已创建" : `创建失败：${r.error || "未知错误"}`);
        if (r.ok) setTimeout(() => location.reload(), 700);
      });
    });
    const rf = $("#cand-refresh");
    if (rf) rf.addEventListener("click", () => location.reload());

  }

  /* ------------------------------------------------------------------ */
  /* global                                                             */
  /* ------------------------------------------------------------------ */

  /* ------------------------------------------------------------------ */
  /* Chat workbench (primary, minimal conversation surface)              */
  /* ------------------------------------------------------------------ */
  const CHAT_API_FORMATS = [
    ["openai-chat-completions", "OpenAI Chat Completions"],
    ["openai-responses", "OpenAI Responses"],
    ["anthropic-messages", "Anthropic Messages"],
    ["google-generative-ai", "Google Generative AI"],
    ["google-interactions", "Google Interactions"]
  ];

  function viewChat() {
    return `<div class="chat-shell">
      <header class="chat-head">
        <div class="chat-head-title">
          <div class="panel-kicker">Z CODE HARNESS · 对话工作台</div>
          <div class="chat-title">光学设计对话</div>
        </div>
        <div class="chat-head-actions">
          <select id="chat-model-select" class="select chat-model-select" title="当前模型"><option value="">加载模型…</option></select>
          <select id="studio-level" aria-label="思考强度" class="select" disabled><option>思考 · 默认</option></select>
          <button id="studio-meter" class="btn btn-ghost btn-sm" type="button">Token 明细</button>
          <button class="btn btn-secondary btn-sm" type="button" id="chat-exec-btn" title="打开 Z Code 执行记录（模型回复 / 工具调用 / 结果与错误）">执行记录</button>
          <button class="btn btn-secondary btn-sm" type="button" id="chat-provider-btn">供应商与模型</button>
          <button class="btn btn-secondary btn-sm" type="button" id="chat-history-btn">历史</button>
          <button class="btn btn-ghost btn-sm" type="button" id="chat-new-btn">新对话</button>
          <button class="btn btn-ghost btn-sm" type="button" id="chat-continue-btn" hidden>继续</button>
          <button class="btn btn-ghost btn-sm" type="button" id="chat-pause-btn" hidden>暂停</button>
          <button class="btn btn-ghost btn-sm" type="button" id="chat-stop-btn" hidden>停止</button>
        </div>
      </header>
      <div class="chat-scroll" id="chat-scroll">
        <div class="chat-messages" id="chat-messages"></div>
      </div>
      <div class="chat-blocker" id="chat-blocker" hidden></div>
      <div class="chat-live" id="chat-live"></div>
      <div class="chat-composer">
        <textarea id="chat-input" rows="2" placeholder="描述完整设计任务，或继续补充要求…（Enter 发送，Shift+Enter 换行）"></textarea>
        <button class="btn btn-primary chat-send-btn" type="button" id="chat-send">发送</button>
      </div>
      <aside class="chat-history-drawer" id="chat-history-drawer" hidden></aside>
    </div>`;
  }

  function chatClearPoll() {
    if (state.chat.pollTimer) { clearInterval(state.chat.pollTimer); state.chat.pollTimer = null; }
  }

  function chatClearBlocker() {
    const b = $("#chat-blocker");
    if (b) { b.hidden = true; b.textContent = ""; }
  }

  function chatResetConversation() {
    window.ODAExecPanel?.close();
    chatClearPoll();
    if (state.chat.draftTimer) { clearTimeout(state.chat.draftTimer); state.chat.draftTimer = null; }
    state.chat.taskId = "";
    state.chat.status = "";
    state.chat.lastState = null;
    state.chat.renderKey = "";
    state.chat.localMessages = [];
    state.chat.toolStatus = [];
    state.chat.liveText = "";
    state.chat.draft = "";
    const box = $("#chat-messages");
    if (box) box.innerHTML = "";
    const live = $("#chat-live");
    if (live) live.innerHTML = "";
    chatClearBlocker();
    chatUpdateControls();
  }

  function chatUserVisibleText(t) {
    return (t && (t.user_text || (t.kind === "initial" ? t.user_text : ""))) || "";
  }

  function chatShortError(text) {
    const raw = String(text || "").replace(/\r/g, "").trim();
    if (!raw) return "";
    const first = raw.split("\n").map((x) => x.trim()).find((x) => !!x) || raw;
    return first.length > 240 ? first.slice(0, 240) + "…" : first;
  }

  function chatBuildMessages(s) {
    const msgs = [];
    const turns = s.turns || [];
    const req = s.user_request || "";
    if (!turns.length) {
      if (req) msgs.push({ role: "user", text: req });
    } else {
      for (const t of turns) {
        const ut = t.user_text || (t.kind === "initial" ? req : "");
        if (ut) msgs.push({ role: "user", text: ut });
        const resp = String(t.response || "").trim();
        if (resp) {
          msgs.push({ role: "assistant", text: resp, turn: t.turn || 0, status: t.status || "" });
        } else if (t.status === "RUNNING") {
          const pausing = s.status === "PAUSING";
          msgs.push({ role: "assistant", pending: true,
                      text: pausing ? "正在暂停，中断当前模型请求/工具操作…" : "正在执行…",
                      turn: t.turn || 0 });
        } else if (t.status === "PAUSED") {
          msgs.push({ role: "assistant", paused: true,
                      text: "已暂停 · 可点击“继续”恢复同一 Z Code 会话和设计文件", turn: t.turn || 0 });
        } else if (t.status === "STOPPED" && !resp) {
          msgs.push({ role: "assistant", paused: true, text: "已停止 · 可继续同一会话或开始新对话", turn: t.turn || 0 });
        } else if (t.status === "FAILED" && t.error) {
          const em = chatShortError(t.error);
          if (em) msgs.push({ role: "assistant", error: true, text: "执行中断：" + em, turn: t.turn || 0 });
        }
      }
    }
    for (const p of (s.pending_instructions || [])) {
      msgs.push({ role: "user", text: p, queued: true });
    }
    for (const lm of (state.chat.localMessages || [])) {
      if (lm.role === "user" && !msgs.some((m) => m.role === "user" && m.text === lm.text)) {
        msgs.push(lm);
      }
    }
    return msgs;
  }

  function chatFinalZmxEntry(art) {
    art = art || {};
    const list = Array.isArray(art.zmx) ? art.zmx : [];
    const finalPath = typeof art.final_zmx === "string" ? art.final_zmx : "";
    if (!finalPath) return null;
    return list.find((z) => z && z.role === "final" && z.path === finalPath)
      || list.find((z) => z && z.path === finalPath)
      || { path: finalPath, relative: finalPath, role: "final" };
  }

  function chatIntermediateHTML(art) {
    art = art || {};
    const list = (Array.isArray(art.zmx) ? art.zmx : []).filter((z) => z && z.role !== "final");
    if (!list.length) return "";
    const rows = list.map((z) => `<div class="chat-zmx-row">
      <span class="chat-zmx-tag">中间</span>
      <code>${esc(z.relative || z.path || "")}</code>
      ${z.sha256 ? `<span class="micro faint">${esc(String(z.sha256).slice(0, 10))}…</span>` : ""}
      <button class="btn btn-ghost btn-sm" type="button" data-chat-open="${esc(z.path || z.relative || "")}">打开位置</button>
    </div>`).join("");
    return `<div class="chat-result chat-result-intermediate">
      <div class="chat-result-head">
        <div><div class="panel-kicker">中间设计成果</div>
          <div class="chat-result-sub">以下 ZMX 为执行过程中产生的中间文件；最终设计成果以任务实际交付结果（harness_result.json）为准。</div></div>
        <span class="badge badge-neutral">${list.length} 个</span>
      </div>
      <div class="chat-intermediate-list">${rows}</div>
    </div>`;
  }

  function chatResultHTML(res, art) {
    res = res || {}; art = art || {};
    const hasResult = res.schema === "oda.harness_result/1" || !!art.final_zmx;
    if (!hasResult) return "";
    const status = String(res.status || "").toUpperCase();
    const cls = status === "PASS" ? "live" : (status === "FAIL" ? "danger" : "neutral");
    const metrics = (res.metrics && typeof res.metrics === "object") ? res.metrics : {};
    const keys = ["mtf_at_req_T_worst", "mtf_min", "rms_worst_um", "working_distance_mm", "na", "magnification", "cover_glass_mm", "efl_mm"];
    const rows = [];
    const seen = new Set();
    for (const k of keys) {
      if (metrics[k] === undefined || metrics[k] === null || metrics[k] === "") continue;
      seen.add(k);
      const v = metrics[k];
      const text = (v && typeof v === "object") ? JSON.stringify(v) : String(v);
      rows.push(`<tr><td class="small muted">${esc(k)}</td><td>${esc(text)}</td></tr>`);
    }
    for (const [k, v] of Object.entries(metrics)) {
      if (seen.has(k) || ["source", "wavefront_header", "zemax_fft_mtf_20lpmm_rows"].includes(k)) continue;
      if (v === null || v === undefined || typeof v === "object") continue;
      rows.push(`<tr><td class="small muted">${esc(k)}</td><td>${esc(String(v))}</td></tr>`);
    }
    const checks = Array.isArray(res.contract_checks) ? res.contract_checks.map((c) => {
      const st = String(c.status || "").toUpperCase();
      const ccls = st === "PASS" ? "live" : (st === "FAIL" ? "danger" : "neutral");
      return `<span class="chat-check">${esc(c.key || "")}: ${esc(String(c.measured ?? "—"))} / ${esc(String(c.target ?? "—"))} ${badge(ccls, c.status || "—", false)}</span>`;
    }).join("") : "";
    const zmxEntry = chatFinalZmxEntry(art);
    const zmxRel = (zmxEntry && zmxEntry.relative) || "";
    const openRel = (zmxEntry && zmxEntry.path) || "";
    const sha = (zmxEntry && zmxEntry.sha256) || res._candidate_sha256_actual || res.candidate_sha256 || "";
    const interList = (Array.isArray(art.zmx) ? art.zmx : []).filter((z) => z && z.role !== "final");
    const interDetails = interList.length ? `<details class="chat-result-inter mt-8"><summary class="small muted">中间设计成果 (${interList.length})</summary>
      <div class="chat-intermediate-list">${interList.map((z) => `<div class="chat-zmx-row"><span class="chat-zmx-tag">中间</span><code>${esc(z.relative || z.path || "")}</code><button class="btn btn-ghost btn-sm" type="button" data-chat-open="${esc(z.path || z.relative || "")}">打开位置</button></div>`).join("")}</div></details>` : "";
    const fileBtn = openRel ? `<button class="btn btn-secondary btn-sm" type="button" data-chat-open="${esc(openRel)}">打开 ZMX 位置</button>` : "";
    const reportBtn = art.report_md ? `<button class="btn btn-ghost btn-sm" type="button" id="chat-toggle-report">查看设计报告</button>` : "";
    const eng = (res.engine && typeof res.engine === "object") ? res.engine : {};
    const prov = (res.provenance && typeof res.provenance === "object") ? res.provenance : {};
    let engineLabel = "";
    if (eng.id || eng.name) {
      const openSource = (eng.commercial_license_required === false || String(eng.kind || "").includes("open"));
      engineLabel = `${eng.name || eng.id}${eng.version ? " " + eng.version : ""}${openSource ? " · 开源引擎 / 无需商业许可" : ""}${prov.zemax_verified === false ? " · 非 Zemax 验证" : ""}`;
    }
    return `<div class="chat-result">
      <div class="chat-result-head">
        <div><div class="panel-kicker">本次设计成果</div><div class="chat-result-title">${esc(res.summary || "设计结果")}</div></div>
        <div class="row" style="gap:8px">${badge(cls, res.status || "RESULT", false)}${fileBtn}${reportBtn}${zmxRel ? '<button class="btn btn-secondary btn-sm" data-studio-adopt>导入复算版本</button>' : ""}</div>
      </div>
      ${engineLabel ? `<div class="chat-result-file"><span class="small muted">计算引擎</span><code>${esc(engineLabel)}</code></div>` : ""}
      ${zmxRel ? `<div class="chat-result-file"><span class="small muted">最终 ZMX</span><code>${esc(zmxRel)}</code>${sha ? `<span class="micro faint"> SHA256 ${esc(String(sha).slice(0, 16))}…</span>` : ""}</div>` : ""}
      ${rows.length ? `<div class="chat-result-grid"><table class="chat-metrics">${rows.map((r) => `<tr>${r.replace(/^<tr>|<\/tr>$/g, "")}</tr>`).join("")}</table></div>` : ""}
      ${checks ? `<div class="chat-checks">${checks}</div>` : ""}
      ${(res.limitations || []).length ? `<details class="mt-8"><summary class="small muted">限制与未解决项</summary><ul class="small muted">${res.limitations.map((x) => `<li>${esc(String(x))}</li>`).join("")}</ul></details>` : ""}
      ${interDetails}
      ${art.report_md ? `<pre class="chat-report small" id="chat-report-body" hidden>${esc(art.report_md)}</pre>` : ""}
    </div>`;
  }

  function chatMessagesHTML(msgs) {
    return msgs.map((m) => {
      if (m.role === "user") {
        return `<div class="chat-msg chat-user"><div class="chat-role">你</div><div class="chat-bubble"><span class="chat-text">${esc(m.text)}</span>${m.queued ? '<span class="chat-queued">排队中</span>' : ""}</div></div>`;
      }
      if (m.role === "assistant") {
        const roleTag = m.pending ? " · 执行中" : (m.paused ? " · 已暂停" : "");
        return `<div class="chat-msg chat-assistant"><div class="chat-role">Z Code${roleTag}</div><div class="chat-bubble${m.error ? " chat-error" : ""}${m.pending ? " chat-pending" : ""}${m.paused ? " chat-paused" : ""}"><span class="chat-text">${esc(m.text)}</span></div></div>`;
      }
      return m.html || "";
    }).join("");
  }

  function chatRenderMessages(msgs, s) {
    const box = $("#chat-messages");
    if (!box) return;
    const scroller = $("#chat-scroll");
    const nearBottom = !scroller || (scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 160);
    let html = chatMessagesHTML(msgs);
    if (s && s.task_id) {
      const resultHtml = chatResultHTML(s.result, s.artifacts);
      if (resultHtml) html += `<div class="chat-msg chat-assistant chat-result-wrap">${resultHtml}</div>`;
      else {
        const interHtml = chatIntermediateHTML(s.artifacts || {});
        if (interHtml) html += `<div class="chat-msg chat-assistant chat-result-wrap">${interHtml}</div>`;
      }
      if (s.error && s.error.message && s.status !== "RUNNING" && s.status !== "PAUSING") {
        const em = chatShortError(s.error.message);
        if (em) html += `<div class="chat-msg chat-assistant"><div class="chat-role">Z Code</div><div class="chat-bubble chat-error"><span class="chat-text">${esc(em)}</span></div></div>`;
      }
    }
    if (!html) {
      html = `<div class="chat-empty"><div class="chat-empty-title">有什么光学设计任务？</div><div class="chat-empty-sub">描述目标、修改已有结构或提出优化要求，Z Code 会在当前项目中自主完成设计、Zemax 调用与结果交付。</div></div>`;
    }
    box.innerHTML = html;
    if (nearBottom && scroller) scroller.scrollTop = scroller.scrollHeight;
  }

  function chatRenderBlocker(s) {
    const el = $("#chat-blocker");
    if (!el) return;
    const b = s && s.blocker;
    const msg = (b && (b.message || b.window_title)) ? String(b.message || b.window_title) : "";
    if (!msg || !s || !["RUNNING", "PAUSING"].includes(s.status)) {
      el.hidden = true;
      el.textContent = "";
      return;
    }
    el.hidden = false;
    el.textContent = "等待外部交互：" + msg + "（任务进度已保留）";
  }

  function chatRenderCompactTool() {
    const live = $("#chat-live");
    const s = state.chat.lastState;
    chatRenderBlocker(s);
    if (!live) return;
    const parts = [];
    if (s) {
      if (s.status === "RUNNING") {
        if (s.blocker && (s.blocker.message || s.blocker.window_title)) {
          parts.push(`<span class="chat-dot stop"></span>等待外部处理 · ${esc(String(s.blocker.message || s.blocker.window_title).slice(0, 120))}`);
        } else {
          parts.push(`<span class="chat-dot"></span>Z Code 正在执行 · 第 ${(s.turns || []).length} 轮`);
        }
      } else if (s.status === "PAUSING") {
        const reason = String(s.pause_reason || "").replace(/^正在暂停[：:]\s*/, "");
        parts.push(`<span class="chat-dot stop"></span>正在暂停${reason ? " · " + esc(reason.slice(0, 120)) : "…"}`);
      } else if (s.status === "PAUSED") {
        parts.push(`<span class="chat-dot stop"></span>已暂停 · 可继续同一 Z Code 会话`);
      } else if (s.status === "SUCCEEDED") {
        parts.push(`<span class="chat-dot done"></span>已完成${s.result && s.result.status ? " · " + esc(s.result.status) : ""}`);
      } else if (s.status === "STOPPED") {
        parts.push(`<span class="chat-dot stop"></span>已停止 · 可继续同一会话`);
      } else if (s.status === "INTERRUPTED") {
        parts.push(`<span class="chat-dot stop"></span>已中断 · 可继续同一会话`);
      } else if (s.status) {
        parts.push(`<span class="chat-dot stop"></span>${esc(s.status)}${s.error && s.error.message ? " · " + esc(String(s.error.message).slice(0, 120)) : ""}`);
      }
    }
    const tools = (state.chat.toolStatus || []).slice(-2);
    if (tools.length) {
      parts.push(tools.map((t) => `<span class="chat-tool-chip">${esc(t)}</span>`).join(""));
    }
    if (state.chat.liveText && ["RUNNING", "PAUSING"].includes(s && s.status)) {
      parts.push(`<span class="chat-live-text">${esc(state.chat.liveText.slice(0, 180))}</span>`);
    }
    if (s && s.task_id) {
      parts.push(`<span class="chat-live-open">查看执行记录 ↗</span>`);
      live.setAttribute("role", "button");
      live.setAttribute("tabindex", "0");
      live.setAttribute("title", "点击打开完整执行记录：模型回复、工具调用、结果与错误");
      live.classList.add("clickable");
    } else {
      live.removeAttribute("role");
      live.removeAttribute("tabindex");
      live.removeAttribute("title");
      live.classList.remove("clickable");
    }
    live.innerHTML = parts.join('<span class="chat-live-sep">·</span>');
  }

  function chatUpdateControls() {
    const s = state.chat.lastState;
    const st = s && s.task_id ? (s.status || "") : "";
    const running = st === "RUNNING";
    const pausing = st === "PAUSING";
    const paused = st === "PAUSED";
    const pause = $("#chat-pause-btn");
    if (pause) {
      pause.hidden = !(running || pausing);
      pause.disabled = pausing;
      pause.textContent = pausing ? "正在暂停…" : "暂停";
    }
    const stop = $("#chat-stop-btn");
    if (stop) stop.hidden = !(running || pausing || paused);
    const cont = $("#chat-continue-btn");
    if (cont) {
      cont.hidden = !(s && s.task_id && (paused || ["STOPPED", "INTERRUPTED", "FAILED"].includes(st)));
      cont.disabled = pausing;
      cont.textContent = paused ? "继续" : "继续";
    }
    const send = $("#chat-send");
    if (send) send.disabled = pausing;
    const exec = $("#chat-exec-btn");
    if (exec) {
      exec.disabled = !(s && s.task_id);
      exec.title = (s && s.task_id) ? "打开完整执行记录（模型回复 / 工具调用 / 结果与错误）" : "当前没有可查看的 Z Code 执行记录";
    }
  }

  function chatStatusLabel(s) {
    if (!s) return "空闲";
    if (s.status === "RUNNING") return "运行中";
    if (s.status === "PAUSING") return "正在暂停";
    if (s.status === "PAUSED") return "已暂停";
    if (s.status === "SUCCEEDED") return "已完成";
    if (s.status === "STOPPED") return "已停止";
    if (s.status === "INTERRUPTED") return "已中断";
    if (s.status === "FAILED") return "失败";
    return s.status || "空闲";
  }

  function applyChatState(s) {
    if (!s || !s.task_id) return;
    if (state.chat.taskId !== s.task_id) window.ODAExecPanel?.close();
    state.chat.taskId = s.task_id;
    state.chat.lastState = s;
    state.chat.status = s.status || "";
    const active = ["RUNNING", "PAUSING"].includes(s.status);
    if (active) {
      const liveTools = Array.isArray(s.live_tools) ? s.live_tools.slice(-3) : [];
      if (liveTools.length) state.chat.toolStatus = liveTools;
      if (s.live_text) state.chat.liveText = String(s.live_text).slice(0, 200);
    } else {
      state.chat.toolStatus = [];
      state.chat.liveText = "";
    }
    const msgs = chatBuildMessages(s);
    const zmxSig = ((s.artifacts && s.artifacts.zmx) || []).map((z) => [z.relative || z.path || "", z.role || "", z.sha256 || ""]);
    const signature = JSON.stringify({
      task: s.task_id,
      status: s.status || "",
      turns: (s.turns || []).map((t) => [t.turn, t.status, t.user_text || "", t.response || "", t.error || ""]),
      pending: s.pending_instructions || [],
      result: s.result ? [s.result.schema, s.result.status, s.result.candidate_sha256, s.result.summary] : null,
      final: (s.artifacts || {}).final_zmx || "",
      zmx: zmxSig,
      blocker: s.blocker ? (s.blocker.message || s.blocker.window_title || "") : "",
      pause: s.pause_reason || "",
      err: s.error ? s.error.message : ""
    });
    if (signature !== state.chat.renderKey) {
      state.chat.renderKey = signature;
      chatRenderMessages(msgs, s);
    }
    chatRenderCompactTool();
    chatUpdateControls();
  }

  function chatRefreshOnce() {
    const tid = state.chat.taskId;
    const pid = currentProjectId();
    const bridge = window.odaDesktop;
    if (!tid || !bridge || typeof bridge.getHarnessState !== "function") return;
    try {
      bridge.getHarnessState(tid, (raw) => {
        let r = {};
        try { r = JSON.parse(raw || "{}"); } catch (e) { return; }
        if (!r.ok || !r.state) return;
        if (currentProjectId() !== pid || state.chat.taskId !== tid) return;
        if (r.state.project_id && r.state.project_id !== pid) return;
        applyChatState(r.state);
        if (["RUNNING", "PAUSING"].includes(r.state.status)) chatEnsurePoll();
        else chatClearPoll();
      });
    } catch (e) {}
  }

  function chatEnsurePoll() {
    if (state.chat.pollTimer) return;
    state.chat.pollTimer = setInterval(() => {
      if (state.page !== "chat" || !state.chat.taskId) return;
      const st = state.chat.lastState && state.chat.lastState.status;
      if (st && !["RUNNING", "PAUSING"].includes(st)) return;
      chatRefreshOnce();
    }, 1800);
  }

  function currentProjectId() {
    return (P && P.project && P.project.id) || "";
  }

  /* ---------- per-project draft / active conversation cache ---------- */
  function chatDraftKey(pid) {
    const ws = (CTX.workspace || {}).path || (CTX.workspace || {}).name || "";
    return `oda.chat.draft:${ws}:${pid || "none"}`;
  }
  function chatReadDraftLocal(pid) {
    try {
      if (typeof localStorage === "undefined" || !localStorage) return null;
      const v = localStorage.getItem(chatDraftKey(pid));
      return v == null ? null : String(v);
    } catch (e) { return null; }
  }
  function chatWriteDraftLocal(pid, text) {
    try {
      if (typeof localStorage === "undefined" || !localStorage) return;
      localStorage.setItem(chatDraftKey(pid), String(text || ""));
    } catch (e) {}
  }
  function chatSetInputDraft(text) {
    state.chat.draft = String(text || "");
    const input = $("#chat-input");
    if (input && document.activeElement !== input) {
      input.value = state.chat.draft;
      chatAutoHeight(input);
    }
  }
  function chatPersistDraft(pid, text) {
    const bridge = window.odaDesktop;
    if (!pid || currentProjectId() !== pid) return;
    if (!bridge || typeof bridge.setHarnessDraft !== "function") return;
    try { bridge.setHarnessDraft(String(pid), String(text || ""), () => {}); } catch (e) {}
  }
  function chatOnInput() {
    const input = $("#chat-input");
    if (!input) return;
    chatAutoHeight(input);
    const pid = currentProjectId();
    state.chat.draft = input.value || "";
    chatWriteDraftLocal(pid, state.chat.draft);
    if (state.chat.draftTimer) clearTimeout(state.chat.draftTimer);
    state.chat.draftTimer = setTimeout(() => {
      state.chat.draftTimer = null;
      if (currentProjectId() !== pid) return;
      const ta = $("#chat-input");
      chatPersistDraft(pid, ta ? (ta.value || "") : state.chat.draft);
    }, 280);
  }
  function chatSaveProjectSnapshot(pid) {
    if (!pid) return;
    const input = $("#chat-input");
    const draft = input ? (input.value || "") : (state.chat.draft || "");
    state.chat.draft = draft;
    chatWriteDraftLocal(pid, draft);
    if (state.chat.draftTimer) { clearTimeout(state.chat.draftTimer); state.chat.draftTimer = null; }
    chatPersistDraft(pid, draft);
    state.chat.projectCache[pid] = {
      taskId: state.chat.taskId,
      status: state.chat.status,
      lastState: state.chat.lastState,
      renderKey: state.chat.renderKey,
      localMessages: (state.chat.localMessages || []).slice(),
      toolStatus: (state.chat.toolStatus || []).slice(),
      liveText: state.chat.liveText || "",
      draft: draft
    };
  }
  function chatClearForProjectSwitch() {
    chatClearPoll();
    try { window.ODAExecPanel && window.ODAExecPanel.close(); } catch (e) {}
    if (state.chat.draftTimer) { clearTimeout(state.chat.draftTimer); state.chat.draftTimer = null; }
    state.chat.taskId = "";
    state.chat.status = "";
    state.chat.lastState = null;
    state.chat.renderKey = "";
    state.chat.localMessages = [];
    state.chat.toolStatus = [];
    state.chat.liveText = "";
    state.chat.draft = "";
    chatClearBlocker();
  }
  function chatRestoreProjectSnapshot(pid) {
    const snap = pid ? state.chat.projectCache[pid] : null;
    if (snap) {
      state.chat.taskId = snap.taskId || "";
      state.chat.status = snap.status || "";
      state.chat.lastState = snap.lastState || null;
      state.chat.renderKey = snap.renderKey || "";
      state.chat.localMessages = (snap.localMessages || []).slice();
      state.chat.toolStatus = (snap.toolStatus || []).slice();
      state.chat.liveText = snap.liveText || "";
      state.chat.draft = snap.draft || "";
    } else {
      const local = chatReadDraftLocal(pid);
      state.chat.draft = local !== null ? local : "";
    }
  }
  function chatSyncActiveState(pid) {
    const bridge = window.odaDesktop;
    if (!pid || !bridge || typeof bridge.getActiveHarnessState !== "function") return;
    const seq = ++state.chat.loadSeq;
    try {
      bridge.getActiveHarnessState((raw) => {
        let r = {};
        try { r = JSON.parse(raw || "{}"); } catch (e) { return; }
        if (seq !== state.chat.loadSeq || currentProjectId() !== pid) return;
        if (!r.ok) return;
        const localDraft = chatReadDraftLocal(pid);
        const draft = localDraft !== null ? localDraft
          : (typeof r.draft === "string" ? r.draft : (state.chat.draft || ""));
        if (r.state && r.state.task_id) {
          if (r.state.project_id && r.state.project_id !== pid) return;
          applyChatState(r.state);
          chatSetInputDraft(draft);
          if (["RUNNING", "PAUSING"].includes(r.state.status)) chatEnsurePoll();
          else chatClearPoll();
        } else {
          // no active conversation for this project: keep history separate
          chatClearForProjectSwitch();
          chatSetInputDraft(draft);
          chatRenderMessages([], null);
          chatRenderCompactTool();
          chatUpdateControls();
          state.chat.projectCache[pid] = {
            taskId: "", status: "", lastState: null, renderKey: "",
            localMessages: [], toolStatus: [], liveText: "", draft: draft
          };
        }
      });
    } catch (e) {}
  }

  function chatAutoHeight(ta) {
    if (!ta) return;
    ta.style.height = "auto";
    ta.style.height = Math.min(180, Math.max(48, ta.scrollHeight)) + "px";
  }

  function chatAppendError(text) {
    state.chat.localMessages = state.chat.localMessages || [];
    state.chat.localMessages.push({ role: "assistant", error: true, text });
    const box = $("#chat-messages");
    if (box) {
      if (!box.querySelector(".chat-msg")) box.innerHTML = "";
      box.insertAdjacentHTML("beforeend", `<div class="chat-msg chat-assistant"><div class="chat-role">Z Code</div><div class="chat-bubble chat-error"><span class="chat-text">${esc(text)}</span></div></div>`);
      const sc = $("#chat-scroll"); if (sc) sc.scrollTop = sc.scrollHeight;
    }
  }

  function chatSendMessage() {
    const ta = $("#chat-input");
    if (!ta) return;
    const text = (ta.value || "").trim();
    if (!text) return;
    const bridge = window.odaDesktop;
    if (!bridge) { toast("桌面桥接不可用"); return; }
    if (!hasProject()) { toast("请先选择项目"); return; }
    if (state.chat.status === "PAUSING") { toast("任务正在暂停，请稍候再发送"); return; }
    const sendPid = currentProjectId();
    ta.value = "";
    state.chat.draft = "";
    chatWriteDraftLocal(sendPid, "");
    if (state.chat.draftTimer) { clearTimeout(state.chat.draftTimer); state.chat.draftTimer = null; }
    chatPersistDraft(sendPid, "");
    chatAutoHeight(ta);
    state.chat.localMessages = state.chat.localMessages || [];
    state.chat.localMessages.push({ role: "user", text });
    // Optimistic render
    const box = $("#chat-messages");
    if (box) {
      if (box.querySelector(".chat-empty")) box.innerHTML = "";
      box.insertAdjacentHTML("beforeend", `<div class="chat-msg chat-user"><div class="chat-role">你</div><div class="chat-bubble"><span class="chat-text">${esc(text)}</span></div></div>`);
      const sc = $("#chat-scroll"); if (sc) sc.scrollTop = sc.scrollHeight;
    }
    state.chat.toolStatus = [];
    state.chat.liveText = "";
    if (!state.chat.taskId) {
      if (typeof bridge.startHarnessTask !== "function") { chatAppendError("桥接不支持 Z Code Harness"); return; }
      state.chat.status = "RUNNING";
      state.chat.toolStatus = ["正在准备 Z Code 工作区…"];
      chatUpdateControls();
      chatRenderCompactTool();
      // Yield one frame so the optimistic user bubble paints before the
      // synchronous bridge call prepares/copies the task workspace.
      setTimeout(() => {
        try {
          bridge.startHarnessTask(text, (raw) => {
            let r = {};
            try { r = JSON.parse(raw || "{}"); } catch (e) { r = { ok: false, error: String(e) }; }
            if (currentProjectId() !== sendPid) return;
            if (!r.ok) {
              state.chat.status = "";
              state.chat.toolStatus = [];
              state.chat.localMessages = [];
              chatAppendError(r.error || "启动失败");
              chatUpdateControls();
              return;
            }
            state.chat.taskId = r.task_id;
            state.chat.localMessages = [];
            state.chat.renderKey = "";
            state.chat.toolStatus = [];
            state.chat.liveText = "";
            if (r.state) applyChatState(r.state);
            chatEnsurePoll();
            chatRefreshOnce();
          });
        } catch (e) {
          state.chat.status = "";
          state.chat.toolStatus = [];
          state.chat.localMessages = [];
          chatAppendError("启动失败：" + String(e));
        }
      }, 0);
    } else {
      if (typeof bridge.sendHarnessInstruction !== "function") { chatAppendError("桥接不支持补充指令"); return; }
      setTimeout(() => {
        try {
          bridge.sendHarnessInstruction(state.chat.taskId, text, (raw) => {
            let r = {};
            try { r = JSON.parse(raw || "{}"); } catch (e) { r = { ok: false, error: String(e) }; }
            if (currentProjectId() !== sendPid) return;
            if (!r.ok) {
              state.chat.localMessages = (state.chat.localMessages || []).filter((m) => !(m.role === "user" && m.text === text));
              chatAppendError(r.error || "发送失败");
              return;
            }
            if (r.state) applyChatState(r.state);
            chatEnsurePoll();
            chatRefreshOnce();
          });
        } catch (e) { chatAppendError("发送失败：" + String(e)); }
      }, 0);
    }
  }

  /* ---------- model selector + provider manager ---------- */

  function chatProviders() {
    const st = state.chat.providerState || {};
    return { providers: st.providers || [], active: st.active || {}, formats: st.supported_api_formats || CHAT_API_FORMATS.map((x) => x[0]) };
  }

  function chatLoadProviders(cb) {
    const bridge = window.odaDesktop;
    if (!bridge || typeof bridge.getProviders !== "function") {
      if (window.qt && window.qt.webChannelTransport) {
        state.chat.providerRetry = (state.chat.providerRetry || 0) + 1;
        if (state.chat.providerRetry <= 80) {
          setTimeout(() => chatLoadProviders(cb), 120);
          return;
        }
      }
      if (cb) cb(state.chat.providerState);
      return;
    }
    state.chat.providerRetry = 0;
    try {
      bridge.getProviders((raw) => {
        let r = {};
        try { r = JSON.parse(raw || "{}"); } catch (e) { r = {}; }
        if (r.ok) {
          state.chat.providerState = r;
          chatRenderModelSelector();
          renderStatusAI(r);
        }
        if (cb) cb(r);
      });
    } catch (e) { if (cb) cb(state.chat.providerState); }
  }

  function renderStatusAI(st) {
    const el = document.getElementById("status-ai");
    if (!el) return;
    const p = (st.providers || []).find((x) => x.id === (st.active || {}).provider_id);
    const m = (st.active || {}).model_id || "";
    el.textContent = p && m ? `AI ${p.name}/${m}` : "AI 未配置";
  }

  function chatRenderModelSelector() {
    window.ODAStudio?.bind(openModal, toast, () => state.chat.taskId);
    const sel = $("#chat-model-select");
    if (!sel) return;
    const { providers, active } = chatProviders();
    const opts = [];
    for (const p of providers) {
      const models = (p.models || []).filter((m) => m.enabled);
      if (!p.enabled || !models.length) continue;
      const group = document.createElement("optgroup");
      group.label = p.name + (p.has_key ? "" : "（未配置 Key）");
      for (const m of models) {
        const o = document.createElement("option");
        o.value = `${p.id}::${m.id}`;
        o.textContent = `${m.name || m.id}${p.has_key ? "" : " · 未配置 Key"}`;
        if (p.id === active.provider_id && m.id === active.model_id) o.selected = true;
        group.appendChild(o);
      }
      opts.push(group);
    }
    sel.innerHTML = "";
    if (!opts.length) {
      const o = document.createElement("option");
      o.value = ""; o.textContent = "未配置供应商/模型";
      sel.appendChild(o);
      sel.disabled = true;
      return;
    }
    sel.disabled = false;
    for (const g of opts) sel.appendChild(g);
    if (![...sel.options].some((o) => o.value === `${active.provider_id}::${active.model_id}`)) {
      sel.selectedIndex = 0;
    }
  }

  function providerEditFrom(p) {
    return {
      id: p ? p.id : "",
      name: p ? p.name : "",
      base_url: p ? p.base_url : "",
      api_format: p ? p.api_format : "openai-chat-completions",
      enabled: p ? !!p.enabled : true,
      has_key: p ? !!p.has_key : false,
      api_key: "",
      models: p && (p.models || []).length
        ? p.models.map((m) => ({ id: m.id, name: m.name || m.id, enabled: m.enabled !== false }))
        : [{ id: "", name: "", enabled: true }]
    };
  }

  function providerFormHTML() {
    const e = state.chat.providerEdit || providerEditFrom(null);
    const fmt = chatProviders().formats;
    const arr = fmt.length ? fmt : CHAT_API_FORMATS.map((x) => x[0]);
    const formatLabel = (x) => (CHAT_API_FORMATS.find((y) => y[0] === x) || [x, x])[1];
    const rows = (e.models || []).map((m, idx) => `<div class="provider-model-row" data-mrow="${idx}">
      <input class="input input-sm" data-mfield="id" data-midx="${idx}" placeholder="模型 ID（API 请求使用）" value="${esc(m.id || "")}">
      <input class="input input-sm" data-mfield="name" data-midx="${idx}" placeholder="显示名称" value="${esc(m.name || "")}">
      <label class="small"><input type="checkbox" data-mfield="enabled" data-midx="${idx}" ${m.enabled !== false ? "checked" : ""}> 启用</label>
      <button class="link-btn" type="button" data-pmremove="${idx}">移除</button>
    </div>`).join("");
    return `<div class="provider-form" id="provider-edit-form">
      <div class="panel-kicker">${e.id ? "编辑供应商" : "添加供应商"}</div>
      <label class="small muted">供应商名称<input class="input" id="pf-name" value="${esc(e.name)}" placeholder="例如：我的 OpenAI 兼容服务"></label>
      <label class="small muted">Base URL<input class="input" id="pf-url" value="${esc(e.base_url)}" placeholder="https://api.example.com/v1"></label>
      <label class="small muted">API 格式<select class="select" id="pf-format">${arr.map((x) => `<option value="${esc(x)}" ${x === e.api_format ? "selected" : ""}>${esc(formatLabel(x))}</option>`).join("")}</select></label>
      <label class="small muted">API Key ${e.has_key ? '<span class="micro faint">已安全保存 ••••••••（留空保持不变）</span>' : ""}
        <input class="input" id="pf-key" type="password" autocomplete="new-password" value="" placeholder="${e.has_key ? "••••••••（留空保持不变）" : "输入 API Key（安全保存，不写入日志）"}"></label>
      <label class="small"><input type="checkbox" id="pf-enabled" ${e.enabled ? "checked" : ""}> 启用该供应商</label>
      <div class="provider-models-head"><span class="small muted">模型列表</span><button class="link-btn" type="button" id="pf-add-model">+ 添加模型</button></div>
      <div id="pf-models">${rows}</div>
      <div class="row mt-8" style="gap:8px;flex-wrap:wrap">
        <button class="btn btn-secondary btn-sm" type="button" id="pf-test">测试连接</button>
        <button class="btn btn-primary btn-sm" type="button" id="pf-save">保存供应商</button>
        ${e.id ? `<button class="btn btn-ghost btn-sm" type="button" id="pf-cancel">取消编辑</button>` : ""}
      </div>
      <div class="small mt-8" id="provider-form-msg"></div>
      <div class="small mt-8" id="provider-test-result"></div>
    </div>`;
  }

  function providerManagerHTML() {
    const { providers, active } = chatProviders();
    const rows = providers.map((p) => {
      const models = (p.models || []).map((m) => {
        const isActive = active.provider_id === p.id && active.model_id === m.id;
        return `<span class="provider-model-chip ${isActive ? "active" : ""}">
          <button class="link-btn" type="button" data-puse="${esc(p.id)}::${esc(m.id)}" ${!p.enabled || !m.enabled ? "disabled" : ""}>${esc(m.name || m.id)}${isActive ? " ✓" : ""}</button>
          <button class="micro faint" type="button" data-mtoggle="${esc(p.id)}::${esc(m.id)}">${m.enabled ? "禁用" : "启用"}</button>
        </span>`;
      }).join("");
      return `<div class="provider-row ${p.enabled ? "" : "disabled"}">
        <div class="provider-row-main">
          <div class="row" style="gap:6px;align-items:center"><strong>${esc(p.name)}</strong>
            ${badge(p.enabled ? "live" : "neutral", p.enabled ? "已启用" : "已禁用", false)}
            ${p.has_key ? '<span class="micro faint">Key ••••••••</span>' : '<span class="micro faint">无 Key</span>'}
          </div>
          <div class="small muted provider-meta">${esc(p.base_url)} · ${esc(p.api_format)}</div>
          <div class="provider-model-list">${models || '<span class="small faint">无模型</span>'}</div>
        </div>
        <div class="provider-row-actions">
          <button class="link-btn" type="button" data-pedit="${esc(p.id)}">编辑</button>
          <button class="link-btn" type="button" data-ptoggle="${esc(p.id)}">${p.enabled ? "禁用" : "启用"}</button>
          <button class="link-btn danger" type="button" data-pdelete="${esc(p.id)}">删除</button>
        </div>
      </div>`;
    }).join("") || `<div class="small muted">还没有供应商，点击“添加供应商”创建第一个。</div>`;
    return `<div class="modal modal-lg provider-modal" role="dialog" aria-modal="true">
      <div class="modal-head"><div><div class="modal-title">供应商与模型</div><div class="modal-sub">兼容 Z Code 通用 API 供应商配置；密钥由系统安全存储，默认遮蔽，不写入普通日志。</div></div>
        <button class="modal-close" type="button" data-close>×</button></div>
      <div class="modal-body provider-manager">
        <div class="provider-list-col">
          <div class="row-between"><div class="panel-kicker">PROVIDERS</div><button class="btn btn-secondary btn-sm" type="button" id="pf-add">+ 添加供应商</button></div>
          <div class="provider-list" id="provider-list">${rows}</div>
        </div>
        <div class="provider-edit-col" id="provider-edit-col">${state.chat.providerEdit ? providerFormHTML() : `<div class="small muted">选择“编辑”或“添加供应商”来配置名称、Base URL、API 格式、API Key 与多个模型。</div>`}</div>
      </div>
      <div class="modal-foot"><button class="btn btn-secondary" type="button" data-close>关闭</button></div>
    </div>`;
  }

  function bindProviderForm() {
    const e = state.chat.providerEdit;
    if (!e) return;
    const grab = () => { e.name = ($("#pf-name") || {}).value || ""; e.base_url = ($("#pf-url") || {}).value || ""; e.api_format = ($("#pf-format") || {}).value || e.api_format; e.enabled = !!($("#pf-enabled") || {}).checked; };
    ["pf-name", "pf-url", "pf-format", "pf-enabled"].forEach((id) => {
      const el = $("#" + id);
      if (!el) return;
      el.addEventListener("input", grab);
      if (id === "pf-format" || id === "pf-enabled") el.addEventListener("change", grab);
    });
    $("#pf-key")?.addEventListener("input", (ev) => { e.api_key = ev.target.value || ""; });
    $$("#pf-models [data-mfield]").forEach((inp) => {
      const sync = () => {
        const i = Number(inp.dataset.midx || 0);
        if (!e.models[i]) return;
        if (inp.dataset.mfield === "enabled") e.models[i].enabled = inp.checked;
        else e.models[i][inp.dataset.mfield] = inp.value;
      };
      inp.addEventListener("input", sync);
      if (inp.dataset.mfield === "enabled") inp.addEventListener("change", sync);
    });
    $("#pf-add-model")?.addEventListener("click", () => { grab(); e.models.push({ id: "", name: "", enabled: true }); renderProviderManager(true); });
    $$("#pf-models [data-pmremove]").forEach((b) => b.addEventListener("click", () => {
      grab(); const i = Number(b.dataset.pmremove); e.models.splice(i, 1); if (!e.models.length) e.models.push({ id: "", name: "", enabled: true }); renderProviderManager(true);
    }));
    $("#pf-cancel")?.addEventListener("click", () => { state.chat.providerEdit = null; renderProviderManager(); });
    const msg = (txt, err) => { const el = $("#provider-form-msg"); if (el) { el.textContent = txt || ""; el.style.color = err ? "#c0392b" : ""; } };
    $("#pf-save")?.addEventListener("click", () => {
      grab();
      const models = e.models.map((m) => ({ id: String(m.id || "").trim(), name: String(m.name || m.id || "").trim(), enabled: m.enabled !== false })).filter((m) => m.id);
      const payload = { id: e.id || "", name: e.name, base_url: e.base_url, api_format: e.api_format, enabled: !!e.enabled, models };
      if (e.api_key) payload.api_key = e.api_key;
      const bridge = window.odaDesktop;
      if (!bridge || typeof bridge.saveProvider !== "function") { msg("桥接不支持供应商配置", true); return; }
      msg("正在保存…");
      bridge.saveProvider(JSON.stringify(payload), (raw) => {
        let r = {}; try { r = JSON.parse(raw || "{}"); } catch (err) { r = { ok: false, error: String(err) }; }
        if (!r.ok) { msg(r.error || "保存失败", true); return; }
        state.chat.providerState = r;
        state.chat.providerEdit = null;
        msg("已保存");
        renderProviderManager();
        chatRenderModelSelector();
        renderStatusAI(r);
        toast("供应商配置已保存");
      });
    });
    $("#pf-test")?.addEventListener("click", () => {
      grab();
      const models = e.models.filter((m) => m.enabled !== false && String(m.id || "").trim());
      const modelId = models.length ? String(models[0].id).trim() : (e.models[0] && String(e.models[0].id || "").trim()) || "";
      const payload = { provider_id: e.id || "", name: e.name, base_url: e.base_url, api_format: e.api_format, model_id: modelId };
      if (e.api_key) payload.api_key = e.api_key;
      const resEl = $("#provider-test-result");
      if (resEl) { resEl.textContent = "正在后台测试连接…"; resEl.style.color = ""; }
      const bridge = window.odaDesktop;
      if (!bridge || typeof bridge.testProvider !== "function") { if (resEl) resEl.textContent = "桥接不支持连接测试"; return; }
      bridge.testProvider(JSON.stringify(payload), (raw) => { try { const r = JSON.parse(raw || "{}"); if (!r.ok && resEl) resEl.textContent = r.error || "无法开始测试"; } catch (err) {} });
    });
  }

  function renderProviderManager(keepForm) {
    const exists = !!$("#provider-edit-col");
    openModal(providerManagerHTML());
    bindProviderModal();
  }

  function bindProviderModal() {
    const modal = $(".provider-modal");
    if (!modal) return;
    modal.addEventListener("click", (ev) => {
      const t = ev.target.closest("button");
      if (!t) return;
      const bridge = window.odaDesktop;
      if (t.id === "pf-add") {
        state.chat.providerEdit = providerEditFrom(null);
        renderProviderManager(); return;
      }
      if (t.dataset.pedit !== undefined) {
        const p = (chatProviders().providers || []).find((x) => x.id === t.dataset.pedit);
        state.chat.providerEdit = providerEditFrom(p);
        renderProviderManager(); return;
      }
      if (t.dataset.ptoggle) {
        const p = (chatProviders().providers || []).find((x) => x.id === t.dataset.ptoggle);
        if (!p || !bridge) return;
        bridge.setProviderEnabled(p.id, !p.enabled, "", (raw) => {
          let r = {}; try { r = JSON.parse(raw || "{}"); } catch (e) {}
          if (r.ok) { state.chat.providerState = r; renderProviderManager(); chatRenderModelSelector(); renderStatusAI(r); }
          else toast(r.error || "操作失败");
        });
        return;
      }
      if (t.dataset.pdelete) {
        if (t.dataset.confirmDelete !== "1") { t.dataset.confirmDelete = "1"; t.textContent = "确认删除"; return; }
        if (!bridge) return;
        bridge.deleteProvider(t.dataset.pdelete, (raw) => {
          let r = {}; try { r = JSON.parse(raw || "{}"); } catch (e) {}
          if (r.ok) { state.chat.providerState = r; if (state.chat.providerEdit && state.chat.providerEdit.id === t.dataset.pdelete) state.chat.providerEdit = null; renderProviderManager(); chatRenderModelSelector(); renderStatusAI(r); toast("供应商已删除"); }
          else toast(r.error || "删除失败");
        });
        return;
      }
      if (t.dataset.mtoggle) {
        const [pid, mid] = t.dataset.mtoggle.split("::");
        const p = (chatProviders().providers || []).find((x) => x.id === pid);
        const m = p && (p.models || []).find((x) => x.id === mid);
        if (!p || !m || !bridge) return;
        bridge.setProviderEnabled(pid, !m.enabled, mid, (raw) => {
          let r = {}; try { r = JSON.parse(raw || "{}"); } catch (e) {}
          if (r.ok) { state.chat.providerState = r; renderProviderManager(); chatRenderModelSelector(); renderStatusAI(r); }
          else toast(r.error || "操作失败");
        });
        return;
      }
      if (t.dataset.puse) {
        const [pid, mid] = t.dataset.puse.split("::");
        if (!bridge) return;
        bridge.setActiveModel(pid, mid, (raw) => {
          let r = {}; try { r = JSON.parse(raw || "{}"); } catch (e) {}
          if (r.ok) { state.chat.providerState = r; renderProviderManager(); chatRenderModelSelector(); renderStatusAI(r); toast(`已切换到 ${mid}`); }
          else toast(r.error || "切换失败");
        });
      }
    });
    bindProviderForm();
  }

  function openProviderManager() {
    state.chat.providerEdit = null;
    chatLoadProviders(() => renderProviderManager());
  }

  /* ---------- history drawer ---------- */

  function chatHistoryHTML() {
    const tasks = (state.chat.historyTasks || []).filter((t) => !t.active && t.task_id !== state.chat.taskId);
    const activeId = "";
    const rows = tasks.map((t) => {
      const cls = t.status === "SUCCEEDED" ? "live" : (["FAILED", "INTERRUPTED"].includes(t.status) ? "danger" : "neutral");
      return `<button class="chat-history-item ${t.task_id === activeId ? "active" : ""}" type="button" data-chat-history="${esc(t.task_id)}">
        <div class="row-between"><strong>${esc((t.title || t.task_id || "").slice(0, 48))}</strong>${badge(cls, t.status || "—", false)}</div>
        <div class="micro faint">${esc(t.task_id)} · ${esc(String(t.updated_at || "").replace("T", " ").slice(0, 19))}</div>
      </button>`;
    }).join("") || `<div class="small muted">当前项目还没有历史任务。</div>`;
    const cands = (P.candidates_v2 || P.candidates || []);
    const candRows = cands.slice(0, 20).map((c) => `<div class="chat-history-cand small"><span>${esc(c.id || c.candidate_id || "")}</span><span class="faint">${esc(c.decision || c.status || "")}${c.rms != null ? " · RMS " + esc(String(c.rms)) : ""}${c.mtf != null ? " · MTF " + esc(String(c.mtf)) : ""}</span></div>`).join("");
    return `<div class="chat-history-head"><div><div class="panel-kicker">HISTORY · 按需查看</div><div class="chat-result-title">历史任务与设计候选</div></div><button class="modal-close" type="button" id="chat-history-close">×</button></div>
      <div class="chat-history-body">
        <div class="panel-kicker">历史任务</div>
        <div id="chat-history-list">${rows}</div>
        <div class="panel-kicker mt-16">项目历史候选（仅查看，不注入新任务）</div>
        <div class="chat-history-cands">${candRows || '<div class="small muted">没有历史候选记录。</div>'}</div>
      </div>`;
  }

  function openChatHistory() {
    const drawer = $("#chat-history-drawer");
    if (!drawer) return;
    drawer.hidden = false;
    drawer.innerHTML = chatHistoryHTML();
    const bridge = window.odaDesktop;
    if (bridge && typeof bridge.listHarnessTasks === "function") {
      bridge.listHarnessTasks((raw) => {
        let r = {};
        try { r = JSON.parse(raw || "{}"); } catch (e) { r = {}; }
        if (r.ok) state.chat.historyTasks = r.tasks || [];
        if (!drawer.hidden) drawer.innerHTML = chatHistoryHTML();
      });
    }
  }

  function bindChat() {
    const view = $("#view");
    if (!view) return;
    const input = $("#chat-input");
    if (input) {
      input.value = state.chat.draft || "";
      chatAutoHeight(input);
      input.addEventListener("input", chatOnInput);
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
          e.preventDefault();
          chatSendMessage();
        }
      });
    }
    $("#chat-send")?.addEventListener("click", chatSendMessage);
    $("#chat-exec-btn")?.addEventListener("click", () => {
      window.ODAExecPanel?.open(state.chat.taskId || "");
    });
    const liveEl = $("#chat-live");
    if (liveEl && liveEl.dataset.execBound !== "1") {
      liveEl.dataset.execBound = "1";
      liveEl.addEventListener("click", () => {
        if (state.chat.taskId) window.ODAExecPanel?.open(state.chat.taskId);
      });
      liveEl.addEventListener("keydown", (e) => {
        if ((e.key === "Enter" || e.key === " ") && state.chat.taskId) {
          e.preventDefault(); window.ODAExecPanel?.open(state.chat.taskId);
        }
      });
    }
    $("#chat-history-btn")?.addEventListener("click", openChatHistory);
    $("#chat-provider-btn")?.addEventListener("click", openProviderManager);
    $("#chat-new-btn")?.addEventListener("click", () => {
      const s = state.chat.lastState;
      const st = s && s.task_id ? s.status : "";
      const busy = st === "RUNNING" || st === "PAUSING";
      const paused = st === "PAUSED";
      if (busy || paused) {
        const msg = busy ? "当前任务仍在执行，确定归档当前对话并停止任务？"
          : "确定归档当前暂停的对话并开始新对话？";
        if (!window.confirm(msg)) return;
      }
      const pid = currentProjectId();
      const finish = () => {
        chatResetConversation();
        state.chat.lastState = null;
        state.chat.draft = "";
        chatWriteDraftLocal(pid, "");
        if (state.chat.projectCache[pid]) {
          state.chat.projectCache[pid] = { taskId: "", status: "", lastState: null,
            renderKey: "", localMessages: [], toolStatus: [], liveText: "", draft: "" };
        }
        chatRenderMessages([], null);
        chatRenderCompactTool();
        chatUpdateControls();
      };
      const bridge = window.odaDesktop;
      if (bridge && typeof bridge.newHarnessConversation === "function") {
        bridge.newHarnessConversation((raw) => {
          let r = {}; try { r = JSON.parse(raw || "{}"); } catch (e) {}
          if (!r.ok) { toast(r.error || "归档当前对话失败"); return; }
          finish();
          chatLoadProviders();
        });
      } else finish();
    });
    $("#chat-pause-btn")?.addEventListener("click", () => {
      const tid = state.chat.taskId;
      const bridge = window.odaDesktop;
      if (!tid || !bridge || typeof bridge.pauseHarnessTask !== "function") return;
      if (state.chat.lastState) {
        state.chat.lastState = { ...state.chat.lastState, status: "PAUSING",
          stage: "PAUSING", pause_reason: "正在中断当前模型请求/工具操作…" };
      }
      state.chat.status = "PAUSING";
      chatUpdateControls();
      chatRenderCompactTool();
      bridge.pauseHarnessTask(tid, (raw) => {
        let r = {}; try { r = JSON.parse(raw || "{}"); } catch (e) {}
        if (!r.ok) { toast(r.error || "暂停失败"); chatRefreshOnce(); return; }
        if (r.state) applyChatState(r.state);
        chatEnsurePoll();
        chatRefreshOnce();
      });
    });
    $("#chat-stop-btn")?.addEventListener("click", () => {
      const tid = state.chat.taskId;
      if (!tid || !window.odaDesktop?.stopHarnessTask) return;
      state.chat.toolStatus = ["正在停止…"];
      chatRenderCompactTool();
      window.odaDesktop.stopHarnessTask(tid, (raw) => {
        let r = {}; try { r = JSON.parse(raw || "{}"); } catch (e) {}
        if (r.state) applyChatState(r.state);
        chatUpdateControls();
      });
    });
    $("#chat-continue-btn")?.addEventListener("click", () => {
      const tid = state.chat.taskId;
      if (!tid || !window.odaDesktop?.continueHarnessTask) return;
      const extra = (($("#chat-input") || {}).value || "").trim();
      if (extra) { const ta = $("#chat-input"); if (ta) { ta.value = ""; chatAutoHeight(ta); } }
      const pid = currentProjectId();
      window.odaDesktop.continueHarnessTask(tid, extra, (raw) => {
        let r = {}; try { r = JSON.parse(raw || "{}"); } catch (e) {}
        if (currentProjectId() !== pid) return;
        if (!r.ok) { chatAppendError(r.error || "继续失败"); return; }
        if (r.state) applyChatState(r.state);
        chatEnsurePoll();
        chatRefreshOnce();
      });
    });
    const modelSel = $("#chat-model-select");
    if (modelSel) modelSel.addEventListener("change", () => {
      const v = modelSel.value || "";
      const ix = v.indexOf("::");
      if (ix <= 0 || !window.odaDesktop?.setActiveModel) return;
      const pid = v.slice(0, ix), mid = v.slice(ix + 2);
      window.odaDesktop.setActiveModel(pid, mid, (raw) => {
        let r = {}; try { r = JSON.parse(raw || "{}"); } catch (e) {}
        if (r.ok) {
          state.chat.providerState = r;
          chatRenderModelSelector();
          renderStatusAI(r);
          toast(`已切换到 ${pid} / ${mid}`);
        } else { toast(r.error || "切换模型失败"); chatRenderModelSelector(); }
      });
    });
    if (view.dataset.chatDelegated !== "1") {
      view.dataset.chatDelegated = "1";
      view.addEventListener("click", (ev) => {
        if (state.page !== "chat") return;
        const adopt = ev.target.closest("[data-studio-adopt]");
        if (adopt) {
          adopt.disabled = true;
          window.ODAStudio.call("adopt", {task:state.chat.taskId}).then(() => {
            state.version = "optimized";
            location.hash = "#/analysis";
          }).catch(e => { toast(e.message); adopt.disabled = false; });
          return;
        }
        const openBtn = ev.target.closest("[data-chat-open]");
        if (openBtn) {
          const tid = state.chat.taskId;
          window.odaDesktop?.openHarnessPath?.(tid, openBtn.dataset.chatOpen, (ok) => { if (!ok) toast("无法打开文件位置"); });
          return;
        }
        if (ev.target.closest("#chat-toggle-report")) {
          const body = $("#chat-report-body");
          if (body) body.hidden = !body.hidden;
          return;
        }
        if (ev.target.closest("#chat-history-close")) {
          const d = $("#chat-history-drawer"); if (d) d.hidden = true;
          return;
        }
        const histItem = ev.target.closest("[data-chat-history]");
        if (histItem && ev.target.closest("#chat-history-drawer")) {
          const tid = histItem.dataset.chatHistory;
          const drawer = $("#chat-history-drawer");
          if (drawer) drawer.hidden = true;
          const pid = currentProjectId();
          const applyActivated = (r) => {
            if (currentProjectId() !== pid) return;
            chatClearPoll();
            if (state.chat.taskId !== tid) window.ODAExecPanel?.close();
            state.chat.taskId = tid;
            state.chat.lastState = null;
            state.chat.renderKey = "";
            state.chat.localMessages = [];
            state.chat.toolStatus = [];
            state.chat.liveText = "";
            state.chat.draft = "";
            chatWriteDraftLocal(pid, "");
            if (r && r.state) applyChatState(r.state);
            chatSetInputDraft("");
            if (r && r.state && ["RUNNING", "PAUSING"].includes(r.state.status)) chatEnsurePoll();
            chatRefreshOnce();
          };
          const bridge = window.odaDesktop;
          if (bridge && typeof bridge.activateHarnessTask === "function") {
            bridge.activateHarnessTask(tid, (raw) => {
              let r = {}; try { r = JSON.parse(raw || "{}"); } catch (e) { r = { ok: false }; }
              if (!r.ok) { toast(r.error || "切换会话失败"); return; }
              applyActivated(r);
            });
          } else {
            applyActivated(null);
            setTimeout(chatRefreshOnce, 250);
          }
        }
      });
      view.addEventListener("click", (ev) => {
        if (state.page !== "chat") return;
        if (!ev.target.closest("#chat-history-drawer")) {
          // history drawer closes only via X or item selection; keep open while browsing
        }
      });
    }
    chatLoadProviders();
    chatRenderModelSelector();
    if (state.chat.lastState) {
      // The view DOM is rebuilt by render() on project/page switches; force a
      // fresh message render even when the cached state signature is unchanged.
      state.chat.renderKey = "";
      applyChatState(state.chat.lastState);
    } else {
      chatRenderMessages([], null);
      chatRenderCompactTool();
      chatUpdateControls();
    }
    chatSetInputDraft(state.chat.draft || "");
    if (state.chat.lastState && ["RUNNING", "PAUSING"].includes(state.chat.lastState.status)) chatEnsurePoll();
    chatSyncActiveState(currentProjectId());
  }

  if (typeof window.addEventListener === "function") {
    window.addEventListener("oda-desktop-ready", () => {
      // bindChat may run before the asynchronous QWebChannel handshake.
      if (state.page === "chat") {
        if (!state.chat.providerState) chatLoadProviders();
        chatSyncActiveState(currentProjectId());
      } else if (P.lite) {
        ensureLegacyPayload(state.page);
      }
    });
  }

  function applyProjectData(payload, ctx) {
    const oldPid = currentProjectId();
    const refreshing = payload?.analysis_refresh && oldPid && payload.project?.id === oldPid;
    if (oldPid && !refreshing) chatSaveProjectSnapshot(oldPid);
    P = payload || { project: null, availability: {}, data: null, knowledge_cases: [], versions: [] };
    window.ODA_PAYLOAD = P;
    D = P.data || null;
    OPT = D ? D.optimized : null;
    BASE = D ? D.baseline : null;
    AVAIL = P.availability || {};
    CTX = ctx || {};
    window.ODA_CONTEXT = CTX;
    R0 = P.requirement || null;
    AI = CTX.ai || { state: "unconfigured", provider: "none", model: "" };
    CASES = buildCases();
    VERSIONS = D?.analysis_versions || D?.candidates || [];
    CAND2 = P.candidates_v2 || [];
    BEST2 = P.best_candidate || null;
    if (refreshing) {
      if (currentPage() === "analysis") {
        const y = window.scrollY;
        render();
        window.scrollTo({ top: y, behavior: "instant" });
      }
      return;
    }
    historyVersion = null;
    resetProjectUiState();
    const newPid = currentProjectId();
    chatClearForProjectSwitch();
    chatRestoreProjectSnapshot(newPid);
    render();
    if (currentPage() !== "chat") chatSyncActiveState(newPid);
  }

  window.odaPrepareProjectSwitch = () => {
    const pid = currentProjectId();
    if (pid) chatSaveProjectSnapshot(pid);
  };
  window.odaApplyProject = applyProjectData;

  window.odaHarnessChanged = (tid) => {
    if (!tid) return;
    if (state.chat.taskId === tid) {
      chatRefreshOnce();
    }
    try { window.ODAExecPanel?.refresh(tid); } catch (e) {}
  };

  window.odaAnalysisBackfillDone = (vid, ok, msg) => {
    toast(String(msg || (ok ? "真实分析数据已补齐" : "分析补齐失败")));
    if (!ok && versionData()?.version_id === vid) {
      $$("[data-backfill-retry]").forEach((b) => { b.disabled = false; b.textContent = "重新采集缺失项"; });
      const note = $("#backfill-status");
      if (note) { note.hidden = false; note.textContent = String(msg || ""); }
    }
  };

  window.odaChatHarnessLog = (tid, line) => {
    if (!state.chat.taskId || tid !== state.chat.taskId) return;
    const s = String(line || "");
    if (s.startsWith("[trace] tool:")) {
      const txt = s.replace(/^\[trace\] tool:\s*/, "");
      state.chat.toolStatus = [...(state.chat.toolStatus || []), txt].slice(-3);
      chatRenderCompactTool();
      return;
    }
    if (s.startsWith("[trace] text:")) {
      state.chat.liveText = s.replace(/^\[trace\] text:\s*/, "").slice(0, 180);
      chatRenderCompactTool();
      return;
    }
    if (s.startsWith("[system]") && (s.includes("第 ") || s.includes("轮结束")
        || s.includes("暂停") || s.includes("停止"))) {
      chatRefreshOnce();
    }
  };

  window.odaProviderTestDone = (ok, payload) => {
    const el = document.getElementById("provider-test-result");
    if (!el) return;
    let r = {};
    try { r = JSON.parse(payload || "{}"); } catch (e) { r = { ok: false, message: String(payload || "") }; }
    const okNow = !!(ok && r.ok);
    const bits = [okNow ? "连接成功" : "连接失败"];
    if (r.status_code) bits.push("HTTP " + r.status_code);
    if (r.latency_ms != null) bits.push(r.latency_ms + " ms");
    if (r.provider) bits.push(r.provider);
    if (r.model_id) bits.push(r.model_id);
    if (r.message && !bits.includes(r.message)) bits.push(r.message);
    if (r.preview) bits.push("回复：" + r.preview);
    if (r.detail) bits.push(String(r.detail).slice(0, 200));
    el.textContent = bits.join(" · ");
    el.style.color = okNow ? "#2f7d4b" : "#c0392b";
  };

  function init() {
    // AI parse result dispatcher (called by desktop.js on bridge signal)
    window.__odaAiParseDispatch = (ok, payload) => {
      if (typeof _aiParseHandler === "function") _aiParseHandler(ok, payload);
      _aiParseHandler = null;
    };
    // Candidate evaluation result dispatcher (called by desktop.js on bridge signal)
    window.odaCandidateEvalDone = (ok, payload) => {
      let detail = "";
      try {
        const r = JSON.parse(payload || "{}");
        detail = r.verdict || r.overall_status || r.evaluation_id || "";
      } catch (e) { detail = String(payload || ""); }
      toast(ok ? `评价完成${detail ? "：" + detail : ""}` : `评价失败：${detail || "未知错误"}`);
      if (ok) setTimeout(() => location.reload(), 900);
    };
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
    }));
    window.addEventListener("hashchange", render);
    document.addEventListener("keydown", (e) => {
      const mod = e.metaKey || e.ctrlKey;
      if (mod && e.key.toLowerCase() === "k") { e.preventDefault(); openPalette(); return; }
      if (e.key === "Escape") { if ($("#modal-root").children.length) closeModal(); return; }
      if (e.altKey && /^[0-5]$/.test(e.key)) {
        e.preventDefault();
        const pages = ["home", "assistant", "review", "knowledge", "analysis", "iteration"];
        location.hash = "#/" + pages[parseInt(e.key, 10)];
      }
      if (e.key === "Tab" && $("#modal-root").children.length) {
        const f = $$("#modal-root button, #modal-root input, #modal-root textarea, #modal-root [href]").filter((x) => !x.disabled);
        if (!f.length) return;
        const first = f[0], last = f[f.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    });
    syncContractView();
    if (!location.hash) history.replaceState(null, "", "#/chat");
    render();
  }

  init();
})();
