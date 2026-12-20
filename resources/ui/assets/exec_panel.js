/*
 * Z Code execution record panel: interactive, draggable/resizable/expandable,
 * live-updating timeline parsed from real native app-server protocol logs.
 */
(function () {
  "use strict";
  const $ = (s, r) => (r || document).querySelector(s);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[c]));
  const STATUS = {
    RUNNING: ["运行中", "run"], PAUSING: ["正在暂停", "warn"], PAUSED: ["已暂停", "warn"],
    QUEUED: ["排队", "muted"], SUCCEEDED: ["已完成", "ok"], FAILED: ["失败", "err"],
    STOPPED: ["已停止", "muted"], INTERRUPTED: ["已中断", "warn"],
    success: ["成功", "ok"], error: ["错误", "err"], cancelled: ["已取消", "muted"],
    running: ["运行中", "run"], scheduled: ["已调度", "muted"],
    interrupted: ["已中断", "warn"], incomplete: ["未收到结果", "warn"],
    failed: ["失败", "err"],
  };
  function badge(status, text) {
    const st = STATUS[status] || [status || "—", "muted"];
    return `<span class="exec-badge ${st[1]}">${esc(text || st[0])}</span>`;
  }
  function fmtTime(ms) {
    if (!ms) return "";
    try {
      const d = new Date(Number(ms));
      return d.toLocaleTimeString("zh-CN", { hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" });
    } catch (e) { return ""; }
  }
  function fmtDur(ms) {
    if (ms == null || !Number.isFinite(Number(ms))) return "";
    const v = Number(ms);
    if (v < 1000) return `${Math.round(v)} ms`;
    if (v < 60000) return `${(v / 1000).toFixed(1)} s`;
    const m = Math.floor(v / 60000), s = Math.round((v % 60000) / 1000);
    return `${m}m ${s}s`;
  }
  function inputSummary(e) {
    const inp = e.input;
    if (inp && typeof inp === "object") {
      if (typeof inp.command === "string") return inp.command.split("\n")[0].slice(0, 130);
      const fp = inp.file_path || inp.path || inp.pattern || inp.query;
      if (fp) return String(fp);
      try { return JSON.stringify(inp).slice(0, 130); } catch (err) {}
    }
    return String(inp || "").replace(/\s+/g, " ").slice(0, 130);
  }
  function prettyInput(e) {
    const inp = e.input;
    if (inp == null || inp === "") return "（未记录输入）";
    if (typeof inp === "string") {
      try { return JSON.stringify(JSON.parse(inp), null, 2); } catch (err) { return inp; }
    }
    try { return JSON.stringify(inp, null, 2); } catch (err) { return String(inp); }
  }

  const panel = {
    el: null, taskId: "", data: null, timer: null, details: new Map(),
    expanded: false, follow: true, filter: "all", search: "",
    pendingNew: 0, _drag: null, _resize: null, _open: false,
    _pending: null, _queued: false, _lastRenderedCount: 0, _paused: false,
    _build() {
      if (this.el) return;
      const el = document.createElement("div");
      el.className = "exec-panel";
      el.id = "exec-panel";
      el.setAttribute("role", "region");
      el.setAttribute("aria-label", "Z Code 执行记录");
      el.hidden = true;
      el.innerHTML = `
        <div class="exec-head" id="exec-drag-handle">
          <div class="exec-head-left">
            <span class="exec-grip" aria-hidden="true">⋮⋮</span>
            <div><div class="exev-title">Z Code 执行记录</div>
            <div class="exec-sub" id="exec-sub">—</div></div>
          </div>
          <div class="exec-head-right">
            <span id="exec-status"></span>
            <button type="button" class="viz-btn" id="exec-refresh" title="重新读取执行记录">刷新</button>
            <button type="button" class="viz-btn" id="exec-expand" title="展开为独立全屏视图">展开</button>
            <button type="button" class="viz-btn" id="exec-close" title="关闭面板">×</button>
          </div>
        </div>
        <div class="exec-tools">
          <div class="exec-filters" role="group" aria-label="执行记录筛选">
            <button type="button" class="chip active" data-exec-filter="all">全部</button>
            <button type="button" class="chip" data-exec-filter="model">模型</button>
            <button type="button" class="chip" data-exec-filter="tools">工具调用</button>
            <button type="button" class="chip" data-exec-filter="errors">错误</button>
          </div>
          <input type="search" class="exec-search" id="exec-search" placeholder="搜索命令 / 文件 / 输出…">
          <button type="button" class="btn btn-ghost btn-sm" id="exec-follow" title="实时跟随最新记录">跟随最新 ✓</button>
        </div>
        <div class="exec-body" id="exec-body" tabindex="0"></div>
        <button type="button" class="exec-jump" id="exec-jump" hidden>有新记录 · 跳到最新 ↓</button>
        <div class="exec-foot" id="exec-foot"></div>
        <div class="exec-resize" id="exec-resize" title="拖动调整面板大小"></div>`;
      document.body.appendChild(el);
      this.el = el;
      this.body = $("#exec-body", el);
      // restore geometry
      try {
        const g = JSON.parse(localStorage.getItem("oda.execPanel.geo") || "null");
        if (g && Number.isFinite(g.w) && Number.isFinite(g.h)) {
          el.style.width = Math.max(360, Math.min(window.innerWidth - 20, g.w)) + "px";
          el.style.height = Math.max(260, Math.min(window.innerHeight - 20, g.h)) + "px";
          if (Number.isFinite(g.left) && Number.isFinite(g.top)) {
            el.style.left = Math.max(0, Math.min(window.innerWidth - 100, g.left)) + "px";
            el.style.top = Math.max(0, Math.min(window.innerHeight - 60, g.top)) + "px";
            el.style.right = "auto"; el.style.bottom = "auto";
          }
        }
      } catch (err) {}
      // events
      $("#exec-close", el).addEventListener("click", () => this.close());
      $("#exec-expand", el).addEventListener("click", () => this.toggleExpand());
      $("#exec-refresh", el).addEventListener("click", () => this.fetch());
      $("#exec-follow", el).addEventListener("click", () => {
        this._paused = this.follow;
        this.follow = !this._paused;
        if (this.follow) { this.pendingNew = 0; this.scrollBottom(); }
        this._syncFollow();
      });
      $("#exec-jump", el).addEventListener("click", () => {
        this._paused = false; this.follow = true; this.pendingNew = 0;
        this.scrollBottom(); this._syncFollow();
      });
      this.body.addEventListener("scroll", () => {
        const near = this.body.scrollHeight - this.body.scrollTop - this.body.clientHeight < 56;
        this.follow = near && !this._paused;
        if (this.follow) this.pendingNew = 0;
        this._syncFollow();
      });
      this.body.addEventListener("toggle", (e) => {
        const d = e.target;
        if (!d || !d.dataset || !d.dataset.execDetail) return;
        this.details.set(d.dataset.execDetail, d.open);
      }, true);
      el.querySelectorAll("[data-exec-filter]").forEach((b) => {
        b.addEventListener("click", () => {
          this.filter = b.dataset.execFilter;
          el.querySelectorAll("[data-exec-filter]").forEach((x) => x.classList.toggle("active", x === b));
          this.render();
        });
      });
      $("#exec-search", el).addEventListener("input", (e) => { this.search = String(e.target.value || "").trim().toLowerCase(); this.render(); });
      // drag by header
      const head = $("#exec-drag-handle", el);
      head.addEventListener("pointerdown", (e) => {
        if (e.button !== 0 || e.target.closest("button")) return;
        if (this.expanded) return;
        const r = el.getBoundingClientRect();
        this._drag = { x0: e.clientX, y0: e.clientY, left: r.left, top: r.top, w: r.width, h: r.height };
        el.style.left = r.left + "px"; el.style.top = r.top + "px"; el.style.right = "auto"; el.style.bottom = "auto";
        head.setPointerCapture?.(e.pointerId);
        el.classList.add("dragging");
        e.preventDefault();
      });
      head.addEventListener("pointermove", (e) => {
        if (!this._drag) return;
        const d = this._drag;
        let left = d.left + (e.clientX - d.x0), top = d.top + (e.clientY - d.y0);
        left = Math.max(2, Math.min(window.innerWidth - d.w - 2, left));
        top = Math.max(2, Math.min(window.innerHeight - d.h - 2, top));
        el.style.left = left + "px"; el.style.top = top + "px";
      });
      const endDrag = () => { if (this._drag) { this._drag = null; el.classList.remove("dragging"); this._saveGeo(); } };
      head.addEventListener("pointerup", endDrag);
      head.addEventListener("pointercancel", endDrag);
      // resize handle
      const rz = $("#exec-resize", el);
      rz.addEventListener("pointerdown", (e) => {
        if (this.expanded || e.button !== 0) return;
        const r = el.getBoundingClientRect();
        this._resize = { x0: e.clientX, y0: e.clientY, w: r.width, h: r.height, x: r.left, y: r.top };
        el.style.left = r.left + "px"; el.style.top = r.top + "px";
        el.style.right = "auto"; el.style.bottom = "auto";
        rz.setPointerCapture?.(e.pointerId);
        e.preventDefault(); e.stopPropagation();
      });
      rz.addEventListener("pointermove", (e) => {
        if (!this._resize) return;
        const d = this._resize;
        const w = Math.max(380, Math.min(window.innerWidth - d.x - 2, d.w + e.clientX - d.x0));
        const h = Math.max(260, Math.min(window.innerHeight - d.y - 2, d.h + e.clientY - d.y0));
        el.style.width = w + "px"; el.style.height = h + "px";
        if (this.follow) this.scrollBottom();
      });
      const endResize = () => { if (this._resize) { this._resize = null; this._saveGeo(); } };
      rz.addEventListener("pointerup", endResize);
      rz.addEventListener("pointercancel", endResize);
      window.addEventListener("resize", () => { if (this._open) this._fitWindow(); });
    },

    _fitWindow() {
      if (!this.expanded) {
        const r = this.el.getBoundingClientRect();
        const w = Math.min(r.width, window.innerWidth - 4);
        const h = Math.min(r.height, window.innerHeight - 4);
        Object.assign(this.el.style, {
          width: w + "px", height: h + "px", right: "auto", bottom: "auto",
          left: Math.max(2, Math.min(r.left, window.innerWidth - w - 2)) + "px",
          top: Math.max(2, Math.min(r.top, window.innerHeight - h - 2)) + "px",
        });
      }
      if (this.follow) this.scrollBottom();
    },

    _saveGeo() {
      if (!this.el) return;
      try {
        const r = this.el.getBoundingClientRect();
        localStorage.setItem("oda.execPanel.geo", JSON.stringify({
          left: r.left, top: r.top, w: r.width, h: r.height,
        }));
      } catch (e) {}
    },

    toggleExpand() {
      if (!this.el) return;
      this.expanded = !this.expanded;
      this.el.classList.toggle("expanded", this.expanded);
      const btn = $("#exec-expand", this.el);
      if (btn) btn.textContent = this.expanded ? "还原" : "展开";
      this._fitWindow();
    },

    _syncFollow() {
      const f = $("#exec-follow", this.el);
      if (f) {
        f.textContent = this.follow ? "跟随最新 ✓" : "跟随已暂停";
        f.classList.toggle("active", this.follow);
        f.setAttribute("aria-pressed", String(this.follow));
      }
      const j = $("#exec-jump", this.el);
      if (j) j.hidden = this.follow;
    },

    scrollBottom() {
      if (!this.body) return;
      this.body.scrollTop = this.body.scrollHeight;
    },

    open(taskId) {
      this._build();
      if (!taskId) {
        if (window.odaToast) window.odaToast("当前没有可查看的 Z Code 执行任务");
        return;
      }
      if (this.taskId !== taskId) {
        this.close(); this.taskId = taskId;
        this.follow = true; this._paused = false; this.pendingNew = 0;
        this.filter = "all"; this.search = "";
        if (this.el) {
          this.el.querySelectorAll("[data-exec-filter]").forEach((x) => x.classList.toggle("active", x.dataset.execFilter === "all"));
          const si = $("#exec-search", this.el); if (si) si.value = "";
        }
      }
      this._open = true;
      this.el.hidden = false;
      this.el.classList.add("show");
      this._fitWindow();
      this._syncFollow();
      this.fetch();
    },

    close() {
      this._open = false;
      clearTimeout(this.timer);
      // Drop the token as well as the timer. A late callback must not populate
      // another project, even if an imported project reused this same task ID.
      this.timer = this._pending = null;
      this._queued = false;
      this.taskId = "";
      this.data = null;
      this.details.clear();
      this._lastRenderedCount = 0;
      if (this.el) {
        this.el.hidden = true;
        this.el.classList.remove("show");
        this.body.replaceChildren();
        ["#exec-status", "#exec-sub", "#exec-foot"].forEach(s => { $(s, this.el).textContent = ""; });
        $("#exec-search", this.el).value = "";
      }
    },

    _schedule(delay) {
      clearTimeout(this.timer);
      this.timer = setTimeout(() => { this.timer = null; this.fetch(); }, delay);
    },

    refresh(tid) {
      if (!this._open || (tid && tid !== this.taskId)) return;
      if (this._pending) { this._queued = true; return; }
      // Coalesce rapid tool notifications. A terminal event always gets a
      // final read, even when the polling timer has already stopped.
      if (this._scheduledSoon && this.timer) return;
      this._scheduledSoon = true;
      this._schedule(150);
    },

    fetch() {
      if (!this._open || !this.taskId) return;
      if (this._pending) { this._queued = true; return; }
      clearTimeout(this.timer);
      this.timer = null;
      this._scheduledSoon = false;
      const tid = this.taskId;
      const bridge = window.odaDesktop;
      if (!bridge || typeof bridge.getHarnessExecution !== "function") {
        this._renderError("桌面桥接不可用，无法读取执行记录");
        return;
      }
      const token = this._pending = {};
      const finish = r => {
        if (this._pending !== token) return;
        this._pending = null;
        if (r && r.ok && r.task_id === tid && Array.isArray(r.entries)) {
          this.data = r;
          this.render();
        } else {
          this._renderError(r?.error || "执行记录响应不完整，请刷新后重试");
        }
        if (this._queued) { this._queued = false; this.refresh(tid); }
        else if (this.data && ["QUEUED", "RUNNING", "PAUSING"].includes(this.data.status)) {
          this._schedule(1100);
        }
      };
      try {
        bridge.getHarnessExecution(tid, raw => {
          let r;
          try { r = JSON.parse(raw); } catch (e) { r = { error: "响应解析失败" }; }
          finish(r);
        });
      } catch (e) {
        finish({ error: String(e && e.message || e) });
      }
    },

    _renderError(msg) {
      if (this.data) { $("#exec-sub", this.el).textContent = "更新失败 · " + msg; return; }
      if (this.body) this.body.innerHTML = `<div class="empty-block" style="margin:16px"><div class="empty-title">执行记录不可用</div><div class="empty-text">${esc(msg)}</div></div>`;
      const sub = this.el && $("#exec-sub", this.el);
      if (sub) sub.textContent = this.taskId || "";
    },

    _entryMatches(e) {
      const f = this.filter;
      if (f === "model" && e.kind !== "assistant") return false;
      if (f === "tools" && e.kind !== "tool") return false;
      if (f === "errors" && !(e.kind === "error" || ["error", "failed"].includes(e.status))) return false;
      const q = this.search;
      if (!q) return true;
      const hay = [e.label, e.name, e.text, e.message, e.result, e.progress, e.prompt_full, e.input && (typeof e.input === "string" ? e.input : JSON.stringify(e.input)),
        e.error && JSON.stringify(e.error), e.response].join("\n").toLowerCase();
      return hay.includes(q);
    },

    render() {
      if (!this.el || !this.body) return;
      const data = this.data;
      const el = this.el;
      const sub = $("#exec-sub", el), statusEl = $("#exec-status", el), foot = $("#exec-foot", el);
      if (!data) {
        if (sub) sub.textContent = this.taskId || "加载中…";
        return;
      }
      const summary = data.summary || {};
      if (sub) sub.textContent = `${data.task_id || this.taskId} · 工具调用 ${summary.n_tools || 0} 次 · 模型回复 ${summary.n_assistant || 0} 条${data.log_available === false ? " · 旧式任务日志" : " · 原生 App Server 记录"}`;
      if (sub) sub.title = sub.textContent;
      if (statusEl) statusEl.innerHTML = badge(data.status, STATUS[data.status] ? STATUS[data.status][0] : data.status);
      if (foot) foot.innerHTML = `<span>${esc(data.title || "")}</span><span class="exec-foot-meta">${summary.n_errors ? `<b class="exec-err-text">${summary.n_errors} 个错误</b> · ` : ""}${summary.n_tools_running ? `<b>${summary.n_tools_running} 个工具运行中</b> · ` : ""}更新 ${fmtTime(Date.now())}</span>`;
      const entries = (data.entries || []).filter((e) => this._entryMatches(e));
      if (!this.follow) this.pendingNew += Math.max(0, data.entries.length - this._lastRenderedCount);
      this._lastRenderedCount = data.entries.length;

      // Match by stable turn/entry ID. Unchanged entries keep their DOM nodes,
      // including text selections, keyboard focus and nested output scrolling.
      const body = this.body;
      const top = body.getBoundingClientRect().top;
      const oldTop = body.scrollTop;
      const nodes = Array.from(body.children);
      const anchor = !this.follow && nodes.find(n => n.getBoundingClientRect().bottom > top);
      const anchorY = anchor && anchor.getBoundingClientRect().top;
      const old = new Map(nodes.map(n => [n.dataset.entryId, n]));
      const tpl = document.createElement("template");
      for (const [idx, entry] of entries.entries()) {
        let node = old.get(entry.id);
        old.delete(entry.id);
        // Compare values, not lengths: stdout tails, error details and tool
        // inputs can change with the same number of characters.
        const sig = JSON.stringify(entry);
        if (!node || node._signature !== sig) {
          const previous = node;
          tpl.innerHTML = this._entryHTML(entry);
          node = tpl.content.firstElementChild;
          if (!node) continue;
          node.dataset.entryId = entry.id;
          node._signature = sig;
          if (previous) {
            const positions = Array.from(previous.querySelectorAll(".exec-pre, .exec-text"),
              el => [el.className, el.scrollTop]);
            previous.replaceWith(node);
            positions.forEach(([cls, scroll]) => {
              const next = node.getElementsByClassName(cls)[0];
              if (next) next.scrollTop = scroll;
            });
          }
        }
        if (body.children[idx] !== node) body.insertBefore(node, body.children[idx] || null);
      }
      old.forEach(node => node.remove());
      if (!entries.length) {
        body.innerHTML = `<div class="empty-block" style="margin:16px"><div class="empty-title">没有匹配的执行记录</div><div class="empty-text">调整筛选或搜索条件。</div></div>`;
      }
      if (this.follow) this.scrollBottom();
      else if (anchor && anchor.isConnected) body.scrollTop += anchor.getBoundingClientRect().top - anchorY;
      else body.scrollTop = oldTop;
      const j = $("#exec-jump", el);
      if (j) {
        j.hidden = this.follow;
        j.textContent = this.pendingNew > 0 ? `有 ${this.pendingNew} 条新记录 · 跳到最新 ↓` : "跳到最新 ↓";
      }
      this._syncFollow();
    },

    _entryHTML(e) {
      const time = fmtTime(e.ts);
      const turn = e.turn ? `<span class="exec-turn">T${e.turn}</span>` : "";
      if (e.kind === "user") {
        const detail = e.prompt_full ? `<details class="exec-detail" data-exec-detail="user-full:${esc(e.id)}" ${this.details.get("user-full:" + e.id) ? "open" : ""}>
          <summary>查看完整任务上下文（Harness 提示 / 项目上下文）</summary>
          <pre class="exec-pre">${esc(e.prompt_full)}</pre></details>` : "";
        return `<div class="exec-item exec-user" data-kind="user">
          <div class="exec-item-head"><span class="exec-ico">▸</span><b>用户指令</b>${turn}<span class="exec-time">${time}</span></div>
          <div class="exec-text">${esc(e.text || "")}</div>${detail}
        </div>`;
      }
      if (e.kind === "assistant") {
        return `<div class="exec-item exec-assistant" data-kind="assistant">
          <div class="exec-item-head"><span class="exec-ico">✦</span><b>模型回复</b>${e.streaming ? '<span class="exec-badge run">流式输出中</span>' : ""}${turn}<span class="exec-time">${time}</span></div>
          <div class="exec-text">${esc(e.text || "")}</div>
        </div>`;
      }
      if (e.kind === "tool") {
        const st = e.status || "scheduled";
        const stBadge = st === "success" ? `<span class="exec-badge ok">完成</span>` :
          st === "error" ? `<span class="exec-badge err">错误</span>` :
          st === "running" ? `<span class="exec-badge run">运行中</span>` :
          badge(st);
        const dur = st === "running" && e.elapsed_ms != null ? fmtDur(e.elapsed_ms) : fmtDur(e.duration_ms);
        const open = this.details.get("tool:" + e.id) ?? (st === "error");
        const inp = prettyInput(e);
        const err = e.error ? (typeof e.error === "string" ? e.error : JSON.stringify(e.error, null, 2)) : "";
        return `<div class="exec-item exec-tool-item ${st === "error" ? "is-error" : ""}" data-kind="tool">
          <details class="exec-detail exec-tool" data-exec-detail="tool:${esc(e.id)}" ${open ? "open" : ""}>
            <summary class="exec-tool-summary">
              <span class="exec-ico ${e.status === "error" ? "err" : e.status === "running" ? "run" : "ok"}">●</span>
              <b class="exec-tool-name">${esc(e.name || "tool")}</b>
              <span class="exec-tool-desc">${esc(inputSummary(e))}</span>
              ${stBadge}${dur ? `<span class="exec-dur">${dur}</span>` : ""}<span class="exec-time">${time}</span>
            </summary>
            <div class="exec-tool-body">
              <div class="exec-sec-title">输入</div>
              <pre class="exec-pre exec-input">${esc(inp)}</pre>
              ${e.progress ? `<div class="exec-sec-title">实时输出</div><pre class="exec-pre exec-progress">${esc(e.progress)}</pre>` : ""}
              ${e.result ? `<div class="exec-sec-title">执行结果${e.result_success === false ? "（失败）" : ""}</div><pre class="exec-pre exec-result">${esc(e.result)}</pre>` : ""}
              ${e.result_truncated ? `<div class="exec-sec-title">原始日志已截断输出 · 返回 ${esc(e.returned_bytes)} / ${esc(e.original_bytes)} 字节</div>` : ""}
              ${err ? `<div class="exec-sec-title">错误</div><pre class="exec-pre exec-error-pre">${esc(err)}</pre>` : ""}
            </div>
          </details>
        </div>`;
      }
      if (e.kind === "turn_end") {
        const rt = e.status || e.result_type || "";
        const resp = e.response && !e.response_duplicate ? `<details class="exec-detail" data-exec-detail="turnend:${esc(e.id)}" ${this.details.get("turnend:" + e.id) ? "open" : ""}>
          <summary>查看本轮最终回复</summary><pre class="exec-pre">${esc(e.response)}</pre></details>` : "";
        const usage = e.usage && typeof e.usage === "object" && Object.keys(e.usage).length ? `<span class="exec-usage">tokens: ${esc(String(e.usage.totalTokens || e.usage.outputTokens || ""))}</span>` : "";
        return `<div class="exec-item exec-tend" data-kind="turn_end">
          <div class="exec-item-head">${rt === "success" ? '<span class="exec-ico ok">✓</span>' : ""}<b>本轮结束</b>${badge(rt)}${turn}<span class="exec-time">${time}</span></div>
          <div class="exec-tend-sub">${e.duration_ms ? `耗时 ${fmtDur(e.duration_ms)} · ` : ""}${e.response_duplicate ? "最终回复与上一条模型消息一致" : (e.response ? "最终回复见下方详情" : "无附加文本")} ${usage}</div>${resp}
        </div>`;
      }
      if (e.kind === "error") {
        const det = e.detail && typeof e.detail === "object" ? JSON.stringify(e.detail, null, 2) : (e.detail || "");
        return `<div class="exec-item exec-error-item" data-kind="error">
          <div class="exec-item-head"><span class="exec-ico err">!</span><b>${esc(e.label || "执行错误")}</b>${turn}<span class="exec-time">${time}</span></div>
          <pre class="exec-pre exec-error-pre">${esc(e.message || "")}</pre>
          ${det && det !== e.message ? `<details class="exec-detail" data-exec-detail="error:${esc(e.id)}" ${this.details.get("error:" + e.id) ? "open" : ""}><summary>错误详情</summary><pre class="exec-pre">${esc(det)}</pre></details>` : ""}
        </div>`;
      }
      return "";
    },
  };

  window.ODAExecPanel = {
    open: (tid) => panel.open(tid),
    close: () => panel.close(),
    refresh: (tid) => panel.refresh(tid),
    isOpen: () => !!panel._open,
  };
})();
