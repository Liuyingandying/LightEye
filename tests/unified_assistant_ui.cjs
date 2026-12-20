"use strict";

// Run the real production IIFE, replacing only its final boot call in memory.
// This is an offline function/event harness, not a browser or a backend emulator.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const [appPath, selectedCase] = process.argv.slice(2);
assert.ok(appPath, "Pass the production app.js path as the first argument");
const source = fs.readFileSync(appPath, "utf8");
const bootTail = /\b(?:init|start)\s*\(\s*\)\s*;\s*\}\)\(\);\s*$/;
assert.match(source, bootTail, "Expected the production IIFE's final init/start call");
const instrumented = source.replace(bootTail, `
  syncContractView();
  window.__uiTest = {
    state, render, viewHome, viewAssistant, threadHTML, clarifyCardHTML,
    contractCall, refreshQuestion, answerCurrentQuestion, saveAssistantDraft,
    syncContractView, renderReqPanel, updateRevBadges,
    analysisFcdSeries, analysisSelectedFcd, fcdFieldAxis, fcdSpec
  };
})();`);

const copy = (value) => JSON.parse(JSON.stringify(value));
const decode = (text) => String(text).replace(/&(amp|lt|gt|quot|#39);/g,
  (_, entity) => ({ amp: "&", lt: "<", gt: ">", quot: '"', "#39": "'" }[entity]));

class MemoryStorage {
  constructor() { this.values = new Map(); }
  getItem(key) { return this.values.has(String(key)) ? this.values.get(String(key)) : null; }
  setItem(key, value) { this.values.set(String(key), String(value)); }
  removeItem(key) { this.values.delete(String(key)); }
  clear() { this.values.clear(); }
}

// Only the DOM surface touched by the exercised production functions is present.
// HTML parsing here provides element lookup/value/event bubbling, never layout.
class ElementStub {
  constructor(doc, tag = "div", attrs = {}) {
    this.ownerDocument = doc;
    this.tagName = tag.toUpperCase();
    this.attributes = { ...attrs };
    this.id = attrs.id || "";
    this.dataset = {};
    for (const [key, value] of Object.entries(attrs)) {
      if (key.startsWith("data-")) this.dataset[key.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = value;
    }
    this.classes = new Set((attrs.class || "").split(/\s+/).filter(Boolean));
    this.classList = {
      add: (...names) => names.forEach((name) => this.classes.add(name)),
      remove: (...names) => names.forEach((name) => this.classes.delete(name)),
      toggle: (name, force) => {
        const on = force === undefined ? !this.classes.has(name) : force;
        if (on) this.classes.add(name); else this.classes.delete(name);
        return on;
      },
      contains: (name) => this.classes.has(name),
    };
    this.value = attrs.value || "";
    this.disabled = Object.hasOwn(attrs, "disabled");
    this.hidden = Object.hasOwn(attrs, "hidden");
    this.open = Object.hasOwn(attrs, "open");
    this.children = [];
    this.parentElement = null;
    this.listeners = new Map();
    this.style = {};
    this._html = "";
    this._text = "";
  }
  get innerHTML() { return this._html; }
  set innerHTML(html) { this._html = String(html); this.ownerDocument.mount(this, this._html); }
  get textContent() { return this._text; }
  set textContent(text) { this.ownerDocument.mount(this, ""); this._text = String(text); }
  set className(text) { this.classes = new Set(String(text).split(/\s+/).filter(Boolean)); }
  get className() { return [...this.classes].join(" "); }
  addEventListener(type, handler) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(handler);
  }
  setAttribute(key, value) { this.attributes[key] = String(value); }
  removeAttribute(key) { delete this.attributes[key]; }
  getAttribute(key) { return this.attributes[key] ?? null; }
  matches(selector) {
    if (selector.startsWith("#")) return this.id === selector.slice(1);
    if (selector.startsWith(".")) return this.classes.has(selector.slice(1));
    const attr = selector.match(/^\[([^=\]]+)(?:=["']?([^"'\]]+)["']?)?\]$/);
    if (attr) return Object.hasOwn(this.attributes, attr[1]) && (attr[2] === undefined || this.attributes[attr[1]] === attr[2]);
    return this.tagName.toLowerCase() === selector;
  }
  closest(selector) {
    for (let element = this; element; element = element.parentElement) if (element.matches(selector)) return element;
    return null;
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  querySelectorAll(selector) {
    return this.ownerDocument.querySelectorAll(selector).filter((element) => {
      for (let parent = element.parentElement; parent; parent = parent.parentElement) if (parent === this) return true;
      return false;
    });
  }
  focus() { this.ownerDocument.activeElement = this; }
  emit(type) {
    const event = { type, target: this, preventDefault() {} };
    for (let element = this; element; element = element.parentElement) {
      for (const handler of element.listeners.get(type) || []) handler(event);
      if (typeof element[`on${type}`] === "function") element[`on${type}`](event);
    }
  }
}

class DocumentStub {
  constructor() {
    this.elements = new Set();
    this.body = this.createElement("body");
    for (const id of ["view", "toast"]) {
      const element = new ElementStub(this, "div", { id });
      element.parentElement = this.body;
      this.body.children.push(element);
      this.elements.add(element);
    }
  }
  createElement(tag) { const element = new ElementStub(this, tag); this.elements.add(element); return element; }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  querySelectorAll(selector) { return [...this.elements].filter((element) => element.matches(selector)); }
  mount(root, html) {
    const remove = (element) => { element.children.forEach(remove); this.elements.delete(element); };
    root.children.forEach(remove);
    root.children = [];
    root._text = "";
    const stack = [root];
    const voidTags = new Set(["input", "br", "hr", "img", "meta", "link", "area", "source", "wbr"]);
    for (const token of html.match(/<[^>]*>|[^<]+/g) || []) {
      const close = token.match(/^<\/([\w:-]+)/);
      if (close) {
        const index = stack.findLastIndex((element) => element.tagName.toLowerCase() === close[1].toLowerCase());
        if (index > 0) stack.length = index;
        continue;
      }
      const open = token.match(/^<([\w:-]+)\b([^>]*)>/);
      if (open) {
        const attrs = {};
        for (const match of open[2].matchAll(/([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g)) {
          attrs[match[1]] = decode(match[2] ?? match[3] ?? match[4] ?? "");
        }
        const element = new ElementStub(this, open[1], attrs);
        element.parentElement = stack.at(-1);
        element.parentElement.children.push(element);
        this.elements.add(element);
        if (!voidTags.has(open[1].toLowerCase()) && !token.endsWith("/>")) stack.push(element);
      } else if (!token.startsWith("<")) {
        const text = decode(token);
        for (const element of stack) element._text += text;
        if (stack.at(-1).tagName === "TEXTAREA") stack.at(-1).value += text;
      }
    }
  }
}

function contract(overrides = {}) {
  return {
    schema: "oda.requirement/2", version: 7, mode: "guided",
    raw_inputs: [{ text: "设计一个 50 mm 的可见光物镜" }],
    parameters: {
      efl_mm: { value: 50, unit: "mm", source: "user_specified", confirmed: true, evidence: "用户原文" },
      f_number: { value: 5, source: "derived", confirmed: false, evidence: "从口径推算" },
      wavelengths_nm: { value: [486, 588, 656], unit: "nm", source: "assumed", confirmed: false, evidence: "常见可见光波长" },
    },
    hard_constraints: [{ key: "efl_mm", value: 50 }],
    assumptions: [{ key: "wavelengths_nm", label: "可见光采样", value: "486 / 588 / 656 nm，待验证" }],
    pending: [{ key: "working_distance_mm", question: "工作距离是多少？" }],
    conversation: [{ role: "assistant", content: "HISTORICAL_CONVERSATION_SENTINEL 已切换到专家模式" }],
    history: [{ action: "mode", summary: "HISTORICAL_AUDIT_SENTINEL 旧作业模式记录" }],
    provenance: { parse_source: "rules" },
    ...overrides,
  };
}

const numberQuestion = () => ({ key: "working_distance_mm", type: "number", question: "工作距离是多少？", unit: "mm" });
const settle = async () => { for (let index = 0; index < 4; index++) await new Promise(setImmediate); };

function harness(options = {}) {
  const storage = options.storage || new MemoryStorage();
  const document = new DocumentStub();
  const location = { hash: "#/home" };
  const calls = [];
  const window = {
    ODA_PAYLOAD: {
      project: { id: options.projectId || "project-a", name: "离线 UI 回归项目" },
      requirement: copy(options.requirement || contract()),
      availability: {}, data: null, knowledge_cases: [], versions: [],
    },
    ODA_CONTEXT: { workspace: { path: options.workspacePath || "E:/offline/workspace-a" }, ai: { state: "unconfigured", provider: "none" } },
    matchMedia: () => ({ matches: true }), scrollTo() {},
  };
  let responder = options.responder || ((method, payload) => ({
    ok: true, saved: payload.save === true, contract: copy(payload.contract), question: null, deferred: [], errors: [],
  }));
  window.odaDesktop = {
    contractCall(method, serialized, reply) {
      const payload = JSON.parse(serialized);
      const call = { method, payload, reply: (response) => reply(typeof response === "string" ? response : JSON.stringify(response)) };
      calls.push(call);
      const response = responder(method, payload, call);
      if (response !== undefined) call.reply(response);
    },
  };
  vm.runInNewContext(instrumented, {
    window, document, location, sessionStorage: storage, console,
    ODAViz: { palette: ["#64748B", "#93C5FD", "#C2413A", "#77736B"], css: () => "#C2413A" },
    setTimeout: () => 1, clearTimeout() {}, setInterval: () => 1, clearInterval() {},
  }, { filename: appPath, timeout: 5000 });
  const api = window.__uiTest;
  assert.ok(api, "The production IIFE should export the test API in memory");
  return {
    api, storage, document, calls,
    respondWith(handler) { responder = handler; },
    async go(page) { location.hash = `#/${page}`; api.render(); await settle(); },
    async followHash() { api.render(); await settle(); },
    input(selector, value) {
      const element = document.querySelector(selector);
      assert.ok(element, `Expected input ${selector}`);
      element.value = value;
      element.emit("input");
    },
    async click(selector) {
      const element = document.querySelector(selector);
      assert.ok(element, `Expected button ${selector}`);
      assert.equal(element.disabled, false, `Button ${selector} should be enabled`);
      element.emit("click");
      await settle();
    },
    async showQuestion(question) { api.state.assistant.question = copy(question); api.state.assistant.questionLoading = false; await this.go("assistant"); api.state.assistant.question = copy(question); api.renderReqPanel(); document.querySelector("#thread").innerHTML = api.threadHTML(); },
  };
}

async function seedDrafts(h) {
  await h.showQuestion(numberQuestion());
  h.input("#assistant-input", "修改后尚未提交的需求草稿");
  h.input("#q-answer", "15.5");
  h.input("#mf-efl_mm", "63");
}

function draftSnapshot(h) {
  const assistant = h.api.state.assistant;
  return copy({ text: assistant.draft, manualEdits: assistant.manualEdits, answerDraft: assistant.answerDraft });
}

function assertDraftsPreserved(h, expected) {
  assert.deepEqual(draftSnapshot(h), expected, "All unsubmitted drafts must remain available");
  const reloaded = harness({ storage: h.storage });
  assert.deepEqual(draftSnapshot(reloaded), expected, "A reload must recover the retained drafts");
}

function exposeResume(h) {
  h.api.state.assistant.question = null;
  h.api.state.assistant.deferred = ["working_distance_mm"];
  h.document.querySelector("#thread").innerHTML = h.api.threadHTML();
  assert.ok(h.document.querySelector("#resume-questions"));
}

const tests = {};
for (const mode of ["guided", "assignment", "learning", "expert"]) {
  tests[`historical_mode_${mode}`] = async () => {
    const original = contract({ mode });
    const h = harness({ requirement: original });
    await h.go("assistant");
    const html = h.api.viewAssistant();
    assert.match(html, /光眼 · LightEye/);
    assert.match(html, /id="assistant-input"/);
    assert.match(html, /id="manual-save"/);
    assert.doesNotMatch(html, /<button\b[^>]*(?:data-(?:assistant-)?mode=|id=["'][^"']*mode-|class=["'][^"']*\bmode-)/i);
    assert.doesNotMatch(html, /<button\b[^>]*>\s*(?:引导(?:（小白）)?|小白|作业|学习|专家)\s*<\/button>/);
    assert.doesNotMatch(h.api.threadHTML(), /HISTORICAL_|切换.*模式|专家模式|作业模式/);
    assert.deepEqual(copy(h.api.state.assistant.contract), original, "Rendering a legacy mode must retain the stored audit data");
    const baseline = harness({ requirement: contract({ mode: "guided" }) }).api.viewAssistant();
    assert.equal(html, baseline, "Historical mode metadata must not select a different assistant interface");
  };
}

tests.thread_keeps_original_brief_without_audit_messages = async () => {
  const h = harness();
  h.api.saveAssistantDraft("改为有限共轭的显微物镜");
  const html = h.api.threadHTML();
  assert.match(html, /最初的设计需求/);
  assert.match(html, /设计一个 50 mm 的可见光物镜/);
  assert.doesNotMatch(html, /HISTORICAL_|已切换|旧作业模式记录/);
};

tests.draft_survives_page_changes = async () => {
  const h = harness();
  const text = '保留我的草稿\n<em id="draft-injection">NA < 0.8 & 工作距离</em>';
  await h.go("home");
  h.input("#home-requirement", text);
  await h.click("#home-start");
  await h.go("assistant");
  assert.equal(h.document.querySelector("#assistant-input").value, text);
  assert.equal(h.document.querySelector("#draft-injection"), null, "Draft text must be escaped");
  h.input("#assistant-input", `${text}\n修改后尚未提交`);
  await h.go("home");
  assert.equal(h.document.querySelector("#home-requirement").value, `${text}\n修改后尚未提交`);
  await h.go("assistant");
  assert.equal(h.document.querySelector("#assistant-input").value, `${text}\n修改后尚未提交`);
  assert.equal(h.calls.filter((call) => call.payload.save).length, 0, "Typing and navigation must not modify the contract");
};

for (const [name, draft] of [
  ["unparsed", `${contract().raw_inputs[0].text}（未解析草稿验收）`],
  ["empty", ""],
]) {
  tests[`home_start_retains_${name}_draft_with_existing_contract`] = async () => {
    const original = contract();
    const h = harness({ requirement: original });
    const assertDraft = (selector) => {
      assert.equal(h.document.querySelector(selector).value, draft, "The live textarea value must retain the unparsed draft");
      assert.equal(h.api.state.assistant.draft, draft);
      assert.equal(harness({ storage: h.storage, requirement: original }).api.state.assistant.draft, draft, "Session storage must retain the exact draft, including an empty string");
      assert.deepEqual(copy(h.api.state.assistant.contract), original, "Navigation must not change the saved requirement or audit history");
      assert.equal(h.calls.filter((call) => call.payload.save).length, 0, "Home-start must not parse or save the draft");
    };
    await h.go("assistant");
    const textarea = h.document.querySelector("#assistant-input");
    assert.equal(textarea.value, original.raw_inputs[0].text);
    h.input("#assistant-input", draft);
    assertDraft("#assistant-input");
    for (let round = 0; round < 2; round++) {
      await h.go("home");
      assertDraft("#home-requirement");
      await h.click("#home-start");
      await h.followHash(); // Render the hash set by the production click handler.
      assert.equal(h.api.state.page, "assistant", "Home-start must select the assistant page");
      assertDraft("#assistant-input");
      const questionReads = h.calls.filter((call) => call.method === "nextQuestion");
      assert.equal(questionReads.at(-1).payload.assistant_context.text, draft);
      assert.equal(questionReads.at(-1).payload.contract.raw_inputs[0].text, original.raw_inputs[0].text);
    }
    const reloaded = harness({ storage: h.storage, requirement: original });
    await reloaded.go("home");
    assert.equal(reloaded.document.querySelector("#home-requirement").value, draft);
    await reloaded.click("#home-start");
    await reloaded.followHash();
    assert.equal(reloaded.api.state.page, "assistant");
    assert.equal(reloaded.document.querySelector("#assistant-input").value, draft, "Home-start after a reload must not restore the saved raw brief");
    assert.equal(reloaded.api.state.assistant.draft, draft);
    assert.deepEqual(copy(reloaded.api.state.assistant.contract), original);
    assert.equal(reloaded.calls.filter((call) => call.payload.save).length, 0);
  };
}

tests.empty_draft_survives_reload = async () => {
  const storage = new MemoryStorage();
  const h = harness({ storage });
  await h.go("assistant");
  h.input("#assistant-input", "");
  await h.go("home");
  assert.equal(h.document.querySelector("#home-requirement").value, "");
  const reloaded = harness({ storage });
  await reloaded.go("assistant");
  assert.equal(reloaded.document.querySelector("#assistant-input").value, "", "Saved empty text must not fall back to the old raw brief");
  assert.equal(reloaded.api.state.assistant.contract.raw_inputs[0].text, contract().raw_inputs[0].text);
};

tests.drafts_are_project_and_workspace_scoped = async () => {
  const storage = new MemoryStorage();
  const a = harness({ storage });
  a.api.saveAssistantDraft("项目 A 未提交文本");
  const b = harness({ storage, projectId: "project-b" });
  assert.equal(b.api.state.assistant.draft, contract().raw_inputs[0].text);
  b.api.saveAssistantDraft("项目 B 未提交文本");
  const otherWorkspace = harness({ storage, workspacePath: "E:/offline/workspace-b" });
  assert.equal(otherWorkspace.api.state.assistant.draft, contract().raw_inputs[0].text);
  otherWorkspace.api.saveAssistantDraft("另一个工作区");
  assert.equal(harness({ storage }).api.state.assistant.draft, "项目 A 未提交文本");
  assert.equal(harness({ storage, projectId: "project-b" }).api.state.assistant.draft, "项目 B 未提交文本");
};

tests.draft_storage_failure_is_nonfatal = async () => {
  const h = harness({ storage: { getItem() { throw Error("storage disabled"); }, setItem() { throw Error("quota"); } } });
  await h.go("assistant");
  h.input("#assistant-input", "存储不可用时保留页面内的输入");
  await h.go("home");
  assert.equal(h.document.querySelector("#home-requirement").value, "存储不可用时保留页面内的输入");
};

tests.answer_and_manual_drafts_survive_reload = async () => {
  const storage = new MemoryStorage();
  const h = harness({ storage });
  await h.showQuestion(numberQuestion());
  h.input("#q-answer", "0");
  h.input("#mf-efl_mm", "63");
  h.input("#mf-working_distance_mm", "");
  await h.go("home");
  const reloaded = harness({ storage });
  await reloaded.showQuestion(numberQuestion());
  assert.equal(reloaded.document.querySelector("#q-answer").value, "0");
  assert.equal(reloaded.document.querySelector("#mf-efl_mm").value, "63");
  assert.equal(reloaded.document.querySelector("#mf-working_distance_mm").value, "");
  assert.equal(reloaded.api.state.assistant.structured.efl_mm.value, 50, "Unsubmitted edits must not change the contract");
  const otherProject = harness({ storage, projectId: "project-b" });
  assert.deepEqual(copy(otherProject.api.state.assistant.answerDraft), {});
  assert.deepEqual(copy(otherProject.api.state.assistant.manualEdits), {});
};

tests.canonical_save_refreshes_parameters_sources_assumptions_and_revision = async () => {
  const canonical = contract({ version: 23, provenance: { parse_source: "manual" } });
  canonical.parameters.efl_mm.value = 63;
  canonical.parameters.empty_value = { value: "", source: "unknown" };
  assert.equal(Object.hasOwn(canonical, "structured"), false);
  const h = harness();
  await h.go("assistant");
  h.input("#assistant-input", "仍未提交的另一段草稿");
  h.respondWith((method) => method === "validate" ? { ok: true, errors: [] }
    : method === "save" ? { ok: true, saved: true, contract: canonical }
      : { ok: true, question: null });
  await h.click("#generate-contract");
  assert.equal(h.api.state.assistant.rev, 23);
  assert.equal(h.api.state.assistant.structured.efl_mm.value, 63);
  assert.equal(Object.hasOwn(h.api.state.assistant.structured, "empty_value"), false);
  const panel = h.document.querySelector("#req-panel").innerHTML;
  for (const text of ["63", "mm", "用户指定", "推算", "假设", "待验证", "可见光采样", "486 / 588 / 656"]) assert.ok(panel.includes(text), `Contract panel should display ${text}`);
  assert.ok(h.document.querySelectorAll(".js-rev-badge").length >= 2);
  for (const badge of h.document.querySelectorAll(".js-rev-badge")) assert.equal(badge.textContent, "REV 23");
  assert.match(h.document.querySelector(".js-source-label").textContent, /用户手动填写/);
  assert.equal(h.document.querySelector("#assistant-input").value, "仍未提交的另一段草稿");
  const saved = h.calls.find((call) => call.method === "save");
  assert.equal(saved.payload.save, true);
  assert.equal(saved.payload.assistant_context.unified, true);
  assert.equal(saved.payload.assistant_context.text, "仍未提交的另一段草稿");
};

for (const method of ["parse", "applyAi", "answer", "setCells", "resumeQuestions", "save"]) {
  tests[`mutation_${method}_requires_saved_confirmation`] = async () => {
    const h = harness();
    const original = copy(h.api.state.assistant.contract);
    const changed = contract({ version: 99 });
    for (const saved of [undefined, false, 1, "true"]) {
      h.respondWith(() => ({ ok: true, saved, contract: changed }));
      const response = await h.api.contractCall(method);
      assert.equal(response.ok, false, `${method} requires boolean saved:true, got ${JSON.stringify(saved)}`);
      assert.deepEqual(copy(h.api.state.assistant.contract), original, "A response without confirmed persistence must not be adopted");
    }
    h.respondWith(() => ({ ok: true, saved: true, contract: changed }));
    const response = await h.api.contractCall(method);
    assert.equal(response.ok, true);
    assert.equal(h.api.state.assistant.rev, 99);
    h.respondWith(() => ({ ok: true, contract: original }));
    const read = await h.api.contractCall(method, {}, { save: false });
    assert.equal(read.ok, true, "Explicit readonly calls do not require saved:true");
    assert.equal(h.api.state.assistant.rev, 99, "Readonly responses must not be adopted");
  };
}

tests.readonly_old_response_cannot_roll_back_contract = async () => {
  const h = harness();
  let oldRead;
  const newer = contract({ version: 31 });
  newer.parameters.efl_mm.value = 72;
  h.respondWith((method, _payload, call) => {
    if (method === "review") { oldRead = call; return undefined; }
    return { ok: true, saved: true, contract: newer };
  });
  const pending = h.api.contractCall("review", {}, { save: false });
  await h.api.contractCall("save");
  oldRead.reply({ ok: true, contract: contract({ version: 2 }), review: {} });
  const response = await pending;
  assert.equal(response.ok, true);
  assert.equal(oldRead.payload.save, false);
  assert.equal(h.api.state.assistant.rev, 31);
  assert.equal(h.api.state.assistant.structured.efl_mm.value, 72);
  assert.deepEqual(copy(h.api.state.assistant.contract), newer);
};

tests.latest_question_response_wins = async () => {
  const h = harness();
  const pending = [];
  h.respondWith((_method, _payload, call) => { pending.push(call); });
  const first = h.api.refreshQuestion();
  const second = h.api.refreshQuestion();
  const latest = { key: "usage_purpose", type: "text", question: "当前用途？" };
  pending[1].reply({ ok: true, contract: contract({ version: 1 }), question: latest });
  await second;
  pending[0].reply({ ok: true, contract: contract({ version: 1 }), question: numberQuestion() });
  await first;
  assert.deepEqual(copy(h.api.state.assistant.question), latest);
  assert.equal(h.api.state.assistant.questionLoading, false);
  assert.equal(h.api.state.assistant.rev, 7);
};

tests.question_refresh_retries_after_revision_changes = async () => {
  const h = harness();
  const pending = [];
  const newer = contract({ version: 8 });
  newer.parameters.efl_mm.value = 63;
  h.respondWith((method, _payload, call) => {
    if (method === "nextQuestion") { pending.push(call); return undefined; }
    return { ok: true, saved: true, contract: newer };
  });
  const refresh = h.api.refreshQuestion();
  await h.api.contractCall("setCells", { cells: [{ key: "efl_mm", value: 63 }] });
  pending[0].reply({ ok: true, question: { ...numberQuestion(), question: "STALE_QUESTION_MUST_NOT_APPEAR" }, contract: contract() });
  await settle();
  assert.equal(pending.length, 2, "A revision change must trigger a fresh nextQuestion request");
  assert.equal(pending[1].payload.contract.version, 8);
  assert.equal(pending[1].payload.contract.parameters.efl_mm.value, 63);
  assert.equal(pending[1].payload.save, false);
  assert.equal(h.api.state.assistant.questionLoading, true);
  assert.doesNotMatch(h.api.threadHTML(), /STALE_QUESTION_MUST_NOT_APPEAR/);
  assert.deepEqual(copy(h.api.state.assistant.contract), newer);
  const current = { key: "usage_purpose", type: "text", question: "更新契约后的当前问题？" };
  pending[1].reply({ ok: true, question: current, contract: contract({ version: 2 }) });
  await refresh;
  assert.deepEqual(copy(h.api.state.assistant.question), current);
  assert.equal(h.api.state.assistant.questionLoading, false);
  assert.equal(h.api.state.assistant.rev, 8, "Even the retry's readonly response cannot replace the live contract");
  assert.match(h.api.threadHTML(), /更新契约后的当前问题/);
};

tests.question_refresh_retry_failure_stops_loading = async () => {
  const h = harness();
  const pending = [];
  h.respondWith((method, _payload, call) => {
    if (method === "nextQuestion") { pending.push(call); return undefined; }
    return { ok: true, saved: true, contract: contract({ version: 8 }) };
  });
  const refresh = h.api.refreshQuestion();
  await h.api.contractCall("save");
  pending[0].reply({ ok: true, question: numberQuestion(), contract: contract() });
  await settle();
  assert.equal(pending.length, 2);
  pending[1].reply({ ok: false, error: "离线 stub: 检查失败", contract: contract({ version: 1 }) });
  await refresh;
  assert.equal(h.api.state.assistant.questionLoading, false);
  assert.equal(h.api.state.assistant.question, null);
  assert.equal(h.api.state.assistant.rev, 8);
  assert.equal(h.api.state.assistant.parseError, true);
  assert.match(h.api.state.assistant.parseMessage, /检查缺失条件失败/);
};

tests.generate_contract_serializes_validation_and_save = async () => {
  const h = harness();
  await seedDrafts(h);
  const drafts = draftSnapshot(h);
  const pending = [];
  h.respondWith((_method, _payload, call) => { pending.push(call); });
  const assertBusy = async (expectedCalls) => {
    assert.equal(h.api.state.assistant.saving, true);
    for (const selector of ["#generate-contract", "#manual-save", "#parse-btn"]) {
      h.document.querySelector(selector).emit("click");
    }
    await h.api.answerCurrentQuestion("user", "18");
    await settle();
    assert.equal(pending.length, expectedCalls, "An in-flight contract generation must block other writes");
    assertDraftsPreserved(h, drafts);
  };
  await h.click("#generate-contract");
  assert.equal(pending[0].method, "validate");
  assert.equal(pending[0].payload.save, false);
  await assertBusy(1);
  pending[0].reply({ ok: true, errors: [], contract: contract({ version: 1 }) });
  await settle();
  assert.equal(pending.length, 2);
  assert.equal(pending[1].method, "save");
  assert.equal(pending[1].payload.save, true);
  assert.equal(pending[1].payload.contract.version, 7, "Readonly validation must not replace the contract");
  await assertBusy(2);
  pending[1].reply({ ok: true, saved: true, contract: contract({ version: 8 }) });
  await settle();
  assert.equal(h.api.state.assistant.saving, false);
  assert.equal(h.api.state.assistant.rev, 8);
  assertDraftsPreserved(h, drafts);
  assert.match(h.document.querySelector("#parse-status").textContent, /Design Contract 已保存/);
  await h.click("#generate-contract");
  assert.equal(pending.length, 3, "Completion must release the lock for a later operation");
  pending[2].reply({ ok: false, error: "结束测试中的第二次校验" });
  await settle();
  assert.equal(h.api.state.assistant.saving, false);
};

tests.resume_questions_serializes_save_and_refresh = async () => {
  const h = harness();
  await seedDrafts(h);
  const drafts = draftSnapshot(h);
  exposeResume(h);
  const pending = [];
  h.respondWith((_method, _payload, call) => { pending.push(call); });
  await h.click("#resume-questions");
  assert.equal(h.api.state.assistant.saving, true);
  assert.equal(pending[0].method, "resumeQuestions");
  assert.equal(pending[0].payload.save, true);
  for (const selector of ["#resume-questions", "#generate-contract", "#manual-save", "#parse-btn"]) {
    h.document.querySelector(selector).emit("click");
  }
  await settle();
  assert.equal(pending.length, 1, "Repeated resume or competing writes must be ignored while saving");
  pending[0].reply({ ok: true, saved: true, contract: contract({ version: 8 }) });
  await settle();
  assert.equal(h.api.state.assistant.saving, true, "The lock must cover the follow-up question request");
  assert.equal(pending.length, 2);
  assert.equal(pending[1].method, "nextQuestion");
  assert.equal(pending[1].payload.save, false);
  assert.equal(pending[1].payload.contract.version, 8);
  h.document.querySelector("#generate-contract").emit("click");
  h.document.querySelector("#manual-save").emit("click");
  await settle();
  assert.equal(pending.length, 2);
  pending[1].reply({ ok: true, question: numberQuestion(), deferred: [], contract: contract({ version: 1 }) });
  await settle();
  assert.equal(h.api.state.assistant.saving, false);
  assert.equal(h.api.state.assistant.questionLoading, false);
  assert.equal(h.api.state.assistant.rev, 8);
  assert.equal(h.document.querySelector("#q-answer").value, "15.5");
  assert.equal(h.document.querySelector("#q-submit").disabled, false);
  assertDraftsPreserved(h, drafts);
};

tests.generate_contract_failures_preserve_drafts_and_unlock = async () => {
  const scenarios = [
    { validate: { ok: false, error: "校验服务不可用" } },
    { validate: { ok: true, errors: ["焦距约束冲突"] } },
    { save: { ok: false, error: "磁盘写入失败" } },
    { save: { ok: true, saved: false, contract: contract({ version: 99 }) } },
  ];
  for (const scenario of scenarios) {
    const h = harness();
    await seedDrafts(h);
    const drafts = draftSnapshot(h);
    const original = copy(h.api.state.assistant.contract);
    const before = h.calls.length;
    h.respondWith((method) => method === "validate" ? scenario.validate || { ok: true, errors: [] }
      : scenario.save);
    await h.click("#generate-contract");
    assert.deepEqual(h.calls.slice(before).map((call) => call.method), scenario.validate ? ["validate"] : ["validate", "save"]);
    assert.equal(h.api.state.assistant.saving, false, "Validation/save failure must release the lock");
    assert.deepEqual(copy(h.api.state.assistant.contract), original);
    assertDraftsPreserved(h, drafts);
    assert.match(h.document.querySelector("#parse-status").textContent, /未通过|保存失败/);
    h.respondWith((method, payload) => method === "validate" ? { ok: true, errors: [] }
      : { ok: true, saved: true, contract: payload.contract });
    await h.click("#generate-contract");
    assert.equal(h.api.state.assistant.saving, false);
    assert.match(h.document.querySelector("#parse-status").textContent, /Design Contract 已保存/);
  }
};

tests.resume_questions_failures_preserve_drafts_and_unlock = async () => {
  for (const failure of [{ ok: false, error: "恢复服务不可用" }, { ok: true, saved: false, contract: contract({ version: 99 }) }]) {
    const h = harness();
    await seedDrafts(h);
    const drafts = draftSnapshot(h);
    const original = copy(h.api.state.assistant.contract);
    exposeResume(h);
    h.respondWith(() => failure);
    const before = h.calls.length;
    await h.click("#resume-questions");
    assert.deepEqual(h.calls.slice(before).map((call) => call.method), ["resumeQuestions"]);
    assert.equal(h.api.state.assistant.saving, false);
    assert.deepEqual(copy(h.api.state.assistant.contract), original);
    assertDraftsPreserved(h, drafts);
    assert.match(h.document.querySelector("#parse-status").textContent, /恢复失败/);
    h.respondWith((method, payload) => method === "resumeQuestions" ? { ok: true, saved: true, contract: payload.contract }
      : { ok: true, question: numberQuestion(), deferred: [] });
    await h.click("#resume-questions");
    assert.equal(h.api.state.assistant.saving, false);
    assert.equal(h.api.state.assistant.questionLoading, false);
    assert.match(h.api.threadHTML(), /工作距离是多少/);
  }
};

tests.failed_answer_save_preserves_drafts_and_unlocks = async () => {
  for (const failure of [{ ok: false, error: "保存服务不可用" }, { ok: true, saved: false, contract: contract({ version: 99 }) }]) {
    const h = harness();
    await seedDrafts(h);
    const drafts = draftSnapshot(h);
    const original = copy(h.api.state.assistant.contract);
    const before = h.calls.length;
    h.respondWith(() => failure);
    await h.click("#q-submit");
    assert.deepEqual(h.calls.slice(before).map((call) => call.method), ["answer"]);
    assert.equal(h.api.state.assistant.saving, false);
    assert.equal(h.document.querySelector("#q-answer").value, "15.5");
    assert.equal(h.document.querySelector("#q-submit").disabled, false);
    assert.deepEqual(copy(h.api.state.assistant.contract), original);
    assertDraftsPreserved(h, drafts);
    assert.match(h.document.querySelector("#parse-status").textContent, /保存失败/);
  }
};

tests.suggestion_button_requires_an_actual_suggestion_value = async () => {
  const h = harness();
  const missing = [undefined, null, {}, { value: undefined }, { value: null }, { value: "" }];
  for (const suggestion of missing) {
    h.api.state.assistant.question = { ...numberQuestion(), value: 999, suggestion };
    assert.doesNotMatch(h.api.clarifyCardHTML(), /id="q-assume"|suggestion-note/, "Legacy q.value is not a suggestion");
  }
  for (const value of [0, 0.17, 15, "目视观察"]) {
    h.api.state.assistant.question = { ...numberQuestion(), suggestion: { value, unit: "mm", reason: "可验证的建议依据" } };
    const html = h.api.clarifyCardHTML();
    assert.match(html, /id="q-assume"/);
    assert.match(html, /采用后将标记为假设/);
    assert.ok(html.includes(String(value)));
  }
};

tests.question_explanation_precedes_legacy_why = async () => {
  const h = harness();
  h.api.state.assistant.question = {
    ...numberQuestion(), explanation: "当前工作距离决定共轭和机械空间", why: "LEGACY_WHY_SHOULD_NOT_WIN",
    route_note: "说明路线仍待验证",
  };
  let html = h.api.clarifyCardHTML();
  assert.match(html, /当前工作距离决定共轭和机械空间/);
  assert.match(html, /说明路线仍待验证/);
  assert.doesNotMatch(html, /LEGACY_WHY_SHOULD_NOT_WIN/);
  delete h.api.state.assistant.question.explanation;
  html = h.api.clarifyCardHTML();
  assert.match(html, /LEGACY_WHY_SHOULD_NOT_WIN/);
};

for (const [name, question, input, expected, as, button] of [
  ["number", numberQuestion(), " \t15.5 ", 15.5, "user", "#q-submit"],
  ["zero", numberQuestion(), "0", 0, "user", "#q-submit"],
  ["choice", { key: "usage_purpose", type: "choice", question: "用途？", choices: ["目视观察", "摄影测量"] }, null, "摄影测量", "user", '[data-qchoice="摄影测量"]'],
  ["text", { key: "usage_purpose", type: "text", question: "用途？" }, "  观察胃壁 & 记录图像\t ", "观察胃壁 & 记录图像", "user", "#q-submit"],
  ["assumed", { ...numberQuestion(), suggestion: { value: 0.17, unit: "mm", reason: "给定盖玻片" } }, null, 0.17, "assumed", "#q-assume"],
  ["skip", numberQuestion(), "", "", "skip", "#q-skip"],
]) {
  tests[`answer_${name}`] = async () => {
    const h = harness();
    await h.showQuestion(question);
    if (input !== null) h.input("#q-answer", input);
    h.respondWith((method, payload) => method === "answer"
      ? { ok: true, saved: true, contract: contract({ version: 8 }) }
      : { ok: true, question: { key: "next_unique_question", type: "text", question: "下一个问题？" }, contract: payload.contract });
    await h.click(button);
    const writes = h.calls.filter((call) => call.method === "answer");
    assert.equal(writes.length, 1);
    assert.equal(writes[0].payload.key, question.key);
    assert.equal(writes[0].payload.value, expected);
    assert.equal(writes[0].payload.as, as);
    assert.equal(writes[0].payload.save, true);
    assert.equal(h.api.state.assistant.rev, 8);
    assert.equal(h.api.state.assistant.saving, false);
    assert.deepEqual(copy(h.api.state.assistant.answerDraft), {});
    assert.match(h.api.threadHTML(), /下一个问题？/);
    assert.equal((h.api.threadHTML().match(/id="current-question-title"/g) || []).length, 1);
  };
}

tests.empty_or_invalid_answer_does_not_submit_zero = async () => {
  const h = harness();
  await h.showQuestion(numberQuestion());
  for (const value of ["", null, undefined, "not-a-number", "Infinity", " \t\n "]) {
    const before = h.calls.length;
    await h.api.answerCurrentQuestion("user", value);
    assert.equal(h.calls.length, before, `Invalid number ${JSON.stringify(value)} must not be saved as zero`);
    assert.equal(h.api.state.assistant.saving, false);
  }
  await h.showQuestion({ key: "usage_purpose", type: "text", question: "用途？" });
  const before = h.calls.length;
  h.input("#q-answer", " \t ");
  await h.click("#q-submit");
  assert.equal(h.calls.length, before, "Whitespace-only text is not an answer");
  assert.equal(h.api.state.assistant.saving, false);
};

tests.manual_save_submits_only_edited_fields = async () => {
  const h = harness();
  await h.go("assistant");
  h.input("#mf-efl_mm", "63");
  h.input("#mf-working_distance_mm", "0");
  h.input("#mf-sensor", "");
  h.respondWith((method, payload) => method === "setCells" ? { ok: true, saved: true, contract: contract({ version: 8 }) }
    : { ok: true, question: null, contract: payload.contract });
  await h.click("#manual-save");
  const writes = h.calls.filter((call) => call.method === "setCells");
  assert.equal(writes.length, 1);
  const cells = writes[0].payload.cells;
  assert.deepEqual(cells.map((cell) => cell.key).sort(), ["efl_mm", "working_distance_mm"]);
  assert.equal(cells.find((cell) => cell.key === "efl_mm").value, 63);
  assert.equal(cells.find((cell) => cell.key === "working_distance_mm").value, 0);
  for (const cell of cells) { assert.equal(cell.source, "user_specified"); assert.equal(cell.confirmed, true); }
  assert.deepEqual(copy(h.api.state.assistant.manualEdits), {});
  assert.equal(h.api.state.assistant.saving, false);
};

tests.manual_save_without_edits_does_not_write = async () => {
  const h = harness();
  await h.go("assistant");
  await h.click("#manual-save");
  assert.equal(h.calls.filter((call) => call.payload.save).length, 0, "Prefilled form values are not manual changes");
};

tests.manual_reverted_field_keeps_its_original_provenance = async () => {
  const h = harness();
  await h.go("assistant");
  h.input("#mf-f_number", "6");
  h.input("#mf-f_number", " 5 ");
  assert.equal(Object.hasOwn(h.api.state.assistant.manualEdits, "f_number"), false);
  assert.equal(Object.hasOwn(harness({ storage: h.storage }).api.state.assistant.manualEdits, "f_number"), false, "Restored values must also be removed from the persisted draft");
  h.input("#mf-efl_mm", "63");
  await h.click("#manual-save");
  const writes = h.calls.filter((call) => call.method === "setCells");
  assert.equal(writes.length, 1);
  assert.deepEqual(writes[0].payload.cells.map((cell) => cell.key), ["efl_mm"], "Returning a derived field to its original value must not relabel it user-specified");
};

tests.failed_manual_save_keeps_the_draft = async () => {
  for (const failure of [{ ok: false, error: "离线 stub: 保存失败" }, { ok: true, saved: false, contract: contract({ version: 99 }) }]) {
    const h = harness();
    await seedDrafts(h);
    const drafts = draftSnapshot(h);
    const original = copy(h.api.state.assistant.contract);
    h.respondWith(() => failure);
    await h.click("#manual-save");
    assert.equal(h.api.state.assistant.manualEdits.efl_mm, "63");
    assert.equal(h.api.state.assistant.saving, false);
    assert.deepEqual(copy(h.api.state.assistant.contract), original);
    assertDraftsPreserved(h, drafts);
    assert.match(h.document.querySelector("#parse-status").textContent, /保存失败/);
  }
};

tests.completion_summary_shows_assumptions_without_opening_manual = async () => {
  const h = harness();
  h.respondWith((method, payload) => ({ ok: true, question: null, deferred: [], pending: [], contract: payload.contract }));
  await h.go("assistant");
  const thread = h.document.querySelector("#thread").innerHTML;
  assert.match(thread, /关键条件已收齐/);
  assert.match(thread, /待验证的工程假设/);
  assert.match(thread, /波段/);
  assert.match(thread, /采用工程假设/);
  assert.match(thread, /保留未确认假设/);
  assert.match(thread, /返回继续确认/);
  assert.match(thread, /生成 Design Contract/);
  assert.equal(h.document.querySelector("#current-question-title"), null, "No phantom current question after completion");
  assert.equal(h.document.querySelector("#manual-editor").open, false, "Manual form must stay collapsed by default");
  assert.equal(h.api.state.assistant.manual, false);
  assert.deepEqual(copy(h.api.state.assistant.pending), []);
};

tests.stale_pending_replaced_by_service_projection = async () => {
  const h = harness();
  assert.equal(h.api.state.assistant.pending.length, 1, "Legacy contract starts with a stale parser pending item");
  h.respondWith((method, payload) => method === "nextQuestion"
    ? { ok: true, question: { key: "mtf_min", type: "number", question: "像质目标？" }, deferred: [], pending: [{ key: "mtf_min" }], contract: payload.contract }
    : { ok: true, question: null, deferred: [], pending: [], contract: payload.contract });
  await h.go("assistant");
  assert.deepEqual(copy(h.api.state.assistant.pending), ["mtf_min"]);
  assert.match(h.document.querySelector("#thread").innerHTML, /像质目标/);
  assert.ok(h.document.querySelector("#current-question-title"));

  const empty = harness();
  empty.respondWith((method, payload) => ({ ok: true, question: null, deferred: [], pending: [], contract: payload.contract }));
  await empty.go("assistant");
  assert.deepEqual(copy(empty.api.state.assistant.pending), [], "The service projection must replace the stale pending list");
  assert.match(empty.document.querySelector("#req-panel").innerHTML, /req-stat-num">0</);
  assert.match(empty.document.querySelector("#thread").innerHTML, /关键条件已收齐/);
  assert.doesNotMatch(empty.document.querySelector("#thread").innerHTML, /仍有 \d+ 项待确认/);
};

tests.answer_refreshes_next_question_and_pending = async () => {
  const h = harness();
  const nextQuestion = { key: "tube_lens_focal_mm", type: "number", question: "管镜焦距？", unit: "mm" };
  h.respondWith((method, payload) => {
    if (method === "answer") return { ok: true, saved: true, contract: contract({ version: 8 }) };
    if (method === "nextQuestion") return { ok: true, question: nextQuestion, deferred: [], pending: [{ key: "tube_lens_focal_mm" }], contract: payload.contract };
    return { ok: true, contract: payload.contract };
  });
  await h.showQuestion(numberQuestion());
  h.input("#q-answer", "100");
  await h.click("#q-submit");
  assert.match(h.document.querySelector("#thread").innerHTML, /管镜焦距/);
  assert.equal(h.document.querySelector("#current-question-title").textContent, "管镜焦距？");
  assert.deepEqual(copy(h.api.state.assistant.pending), ["tube_lens_focal_mm"]);
  assert.equal(h.api.state.assistant.pending.length, 1);
};

tests.answer_final_question_shows_completion_not_phantom_pending = async () => {
  const h = harness();
  const finished = contract({ version: 8, pending: [] });
  h.respondWith((method, payload) => {
    if (method === "answer") return { ok: true, saved: true, contract: copy(finished) };
    if (method === "nextQuestion") return { ok: true, question: null, deferred: [], pending: [], contract: payload.contract };
    return { ok: true, contract: payload.contract };
  });
  await h.showQuestion(numberQuestion());
  h.input("#q-answer", "100");
  await h.click("#q-submit");
  const thread = h.document.querySelector("#thread").innerHTML;
  assert.match(thread, /关键条件已收齐/);
  assert.equal(h.document.querySelector("#current-question-title"), null, "Finished guided flow must not leave a phantom question");
  assert.equal(h.document.querySelector("#req-panel").innerHTML.includes("req-stat-num\">0<"), true);
  assert.doesNotMatch(thread, /仍有 \d+ 项待确认/);
  assert.equal(h.document.querySelector("#manual-editor").open, false);
};

tests.completion_adopt_assumptions_keeps_assumed_origin = async () => {
  const h = harness();
  const updated = contract({ version: 8 });
  updated.parameters.wavelengths_nm.confirmed = true;
  updated.parameters.wavelengths_nm.evidence += "；用户确认采用（来源仍为假设）";
  h.respondWith((method, payload) => {
    if (method === "setCells") return { ok: true, saved: true, contract: copy(updated) };
    if (method === "nextQuestion") return { ok: true, question: null, deferred: [], pending: [], contract: payload.contract };
    return { ok: true, contract: payload.contract };
  });
  await h.go("assistant");
  await h.click("#adopt-assumptions");
  const writes = h.calls.filter((call) => call.method === "setCells");
  assert.equal(writes.length, 1);
  const cells = writes[0].payload.cells;
  assert.deepEqual(cells.map((cell) => cell.key), ["wavelengths_nm"]);
  assert.equal(cells[0].source, "assumed", "Adopting an engineering assumption must keep its origin");
  assert.equal(cells[0].confirmed, true);
  assert.deepEqual(copy(cells[0].value), [486, 588, 656]);
  assert.equal(writes[0].payload.save, true);
  assert.equal(h.api.state.assistant.saving, false);
  assert.equal(h.api.state.assistant.rev, 8);
  assert.doesNotMatch(h.document.querySelector("#thread").innerHTML, /id="adopt-assumptions"/, "Adopted assumptions no longer need adoption");
  assert.match(h.document.querySelector("#parse-status").textContent, /已采用 1 项工程假设/);
};

tests.completion_keep_assumptions_needs_no_write = async () => {
  const h = harness();
  h.respondWith((method, payload) => ({ ok: true, question: null, deferred: [], pending: [], contract: payload.contract }));
  await h.go("assistant");
  const before = h.calls.filter((call) => call.payload.save).length;
  await h.click("#keep-assumptions");
  assert.equal(h.calls.filter((call) => call.payload.save).length, before, "Keeping an assumption must not rewrite the contract");
  assert.match(h.document.querySelector("#parse-status").textContent, /保留未确认假设/);
  assert.ok(h.document.querySelector("#adopt-assumptions"), "The assumption remains available for later adoption");
};

tests.completion_return_confirms_resumes_deferred = async () => {
  const h = harness();
  let resumed = false;
  h.respondWith((method, payload) => {
    if (method === "resumeQuestions") { resumed = true; return { ok: true, saved: true, contract: contract({ version: 8 }) }; }
    if (method === "nextQuestion") return resumed
      ? { ok: true, question: numberQuestion(), deferred: [], pending: [{ key: "working_distance_mm" }], contract: payload.contract }
      : { ok: true, question: null, deferred: [{ key: "working_distance_mm", label: "工作距离" }], pending: [{ key: "working_distance_mm" }], contract: payload.contract };
    return { ok: true, contract: payload.contract };
  });
  await h.go("assistant");
  assert.ok(h.document.querySelector("#resume-questions"));
  await h.click("#resume-questions");
  assert.equal(h.calls.filter((call) => call.method === "resumeQuestions").length, 1);
  assert.equal(h.calls.find((call) => call.method === "resumeQuestions").payload.save, true);
  assert.match(h.document.querySelector("#thread").innerHTML, /工作距离是多少/);
};

tests.completion_return_confirm_focuses_brief_when_finished = async () => {
  const h = harness();
  h.respondWith((method, payload) => ({ ok: true, question: null, deferred: [], pending: [], contract: payload.contract }));
  await h.go("assistant");
  const before = h.calls.length;
  await h.click("#return-confirm");
  assert.equal(h.document.activeElement, h.document.querySelector("#assistant-input"));
  assert.equal(h.calls.length, before, "Returning to the brief after completion must not rewrite the contract");
  assert.match(h.document.querySelector("#parse-status").textContent, /可在上方补充或修改需求/);
};

tests.analysis_distinguishes_measured_distortion_from_missing_field_curvature = async () => {
  const h = harness();
  const legacyNormalized = {
    engine: { id: "optiland", name: "Optiland" },
    fcd: { series: [{
      height_mm: [0, 0.5, 1], distortion_pct: [0, 0.2, 0.6],
      tangential_shift_mm: [], sagittal_shift_mm: [],
    }] },
  };
  assert.equal(h.api.analysisFcdSeries(legacyNormalized, "distortion").length, 1);
  assert.equal(h.api.analysisFcdSeries(legacyNormalized, "field").length, 0);
  assert.equal(h.api.analysisSelectedFcd(legacyNormalized, "field"), null);
  assert.equal(h.api.fcdFieldAxis(legacyNormalized,
    h.api.analysisSelectedFcd(legacyNormalized, "distortion")).label, "归一化视场");
  const physical = {
    engine: { id: "optiland", name: "Optiland" },
    field_axis: { label: "视场角", unit: "°" },
    fcd: { series: [{
      field_coordinate: "physical", field_unit: "deg",
      height_mm: [0, 14, 20], distortion_pct: [0, 0.1, 0.6],
      tangential_shift_mm: [], sagittal_shift_mm: [],
    }] },
  };
  const series = h.api.analysisSelectedFcd(physical, "distortion");
  assert.deepEqual(copy(h.api.fcdFieldAxis(physical, series)),
    { label: "视场角", unit: "°", title: "视场角 / °", csv: "field_angle_deg" });
  const spec = h.api.fcdSpec(physical, { kind: "distortion" });
  assert.equal(spec.yLabel, "视场角 / °");
  assert.match(spec.csvText(), /^field_angle_deg,/);
};

(async () => {
  const names = selectedCase ? [selectedCase] : Object.keys(tests);
  let failures = 0;
  for (const name of names) {
    assert.equal(typeof tests[name], "function", `Unknown test case: ${name}`);
    try { await tests[name](); process.stdout.write(`PASS ${name}\n`); }
    catch (error) { failures++; process.stderr.write(`FAIL ${name}\n${error.stack}\n`); }
  }
  process.exitCode = failures ? 1 : 0;
})().catch((error) => { console.error(error); process.exitCode = 1; });
