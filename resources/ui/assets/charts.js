/*
 * ODA interactive 2-D chart / optical layout / wavefront visualization engine.
 * Pure browser canvas, no external dependencies.  Every chart is driven by the
 * real numbers in the current version payload; no synthetic data is created.
 */
(function () {
  "use strict";

  const ODAViz = {};
  const registry = new Set();

  function css(name, fallback) {
    try {
      const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
      return v || fallback;
    } catch (e) { return fallback; }
  }
  const defaults = ["#9AA6F2", "#D98270", "#8FB59A", "#D2A45E", "#9AA6B2", "#C98FA8"];
  ODAViz.colors = () => defaults.map((color, i) => css(`--data-${i + 1}`, color));
  Object.defineProperty(ODAViz, "palette", { get: ODAViz.colors });
  ODAViz.color = function (i) {
    const p = ODAViz.palette;
    return p[((i % p.length) + p.length) % p.length];
  };
  ODAViz.css = css;

  ODAViz.register = function (inst) { registry.add(inst); return inst; };
  // Canvas pixels do not follow CSS variables after a desktop theme change.
  ODAViz.redrawTheme = function () {
    for (const inst of registry) {
      if (typeof inst.render === "function" && !inst._destroyed) inst.render();
    }
  };
  ODAViz.destroyWithin = function (root) {
    const el = root && root.nodeType === 1 ? root : document;
    Array.from(registry).forEach((inst) => {
      try {
        const root = inst._root || inst.root;
        if (root && (el === document || el.contains(root))) {
          inst.destroy(); registry.delete(inst);
        }
      } catch (e) { registry.delete(inst); }
    });
  };
  ODAViz.destroyAll = function () {
    Array.from(registry).forEach((inst) => { try { inst.destroy(); } catch (e) {} });
    registry.clear();
  };

  function escapeHtml(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    }[c]));
  }
  ODAViz.escape = escapeHtml;

  function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }
  function isNum(v) { return typeof v === "number" && Number.isFinite(v); }

  function niceStep(span, target) {
    if (!isNum(span) || span <= 0) return 1;
    const raw = span / Math.max(2, target || 6);
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const norm = raw / mag;
    let step;
    if (norm <= 1) step = 1;
    else if (norm <= 2) step = 2;
    else if (norm <= 2.5) step = 2.5;
    else if (norm <= 5) step = 5;
    else step = 10;
    return step * mag;
  }
  function ticksFor(min, max, target) {
    if (!isNum(min) || !isNum(max) || max <= min) return [min || 0];
    const span = max - min;
    const step = niceStep(span, target || 6);
    const out = [];
    const start = Math.ceil((min - step * 1e-9) / step) * step;
    for (let v = start, n = 0; v <= max + step * 1e-7 && n < 80; v += step, n++) {
      const clean = Math.abs(v) < step * 1e-9 ? 0 : v;
      out.push(clean);
    }
    if (out.length < 2) out.push(min, max);
    return out;
  }
  function fmtTick(v, step) {
    if (!isNum(v)) return "";
    let dec = 0;
    if (step && step < 1) dec = Math.min(7, Math.max(0, Math.ceil(-Math.log10(step) - 1e-9)));
    while (dec < 8 && Math.abs(step * 10 ** dec - Math.round(step * 10 ** dec)) > 1e-7) dec++;
    let s = Number(v).toFixed(dec);
    if (dec > 0) s = s.replace(/\.?0+$/, "");
    if (s === "-0") s = "0";
    return s;
  }
  ODAViz.fmtTick = fmtTick;

  let _tip = null;
  function tipEl() {
    if (!_tip) {
      _tip = document.createElement("div");
      _tip.className = "viz-tooltip";
      _tip.hidden = true;
      document.body.appendChild(_tip);
    }
    return _tip;
  }
  ODAViz.showTip = function (html, clientX, clientY) {
    const t = tipEl();
    if (!html) { t.hidden = true; return; }
    t.innerHTML = html;
    t.hidden = false;
    const w = t.offsetWidth || 200, h = t.offsetHeight || 80;
    let x = clientX + 14, y = clientY + 14;
    if (x + w > window.innerWidth - 8) x = clientX - w - 14;
    if (y + h > window.innerHeight - 8) y = clientY - h - 14;
    t.style.left = Math.max(4, x) + "px";
    t.style.top = Math.max(4, y) + "px";
  };
  ODAViz.hideTip = function () { if (_tip) _tip.hidden = true; };

  ODAViz.download = function (filename, data, mime) {
    try {
      if (window.odaDesktop?.exportAnalysisFile && typeof data === "string") {
        window.odaDesktop.exportAnalysisFile(filename, data, (raw) => {
          const result = JSON.parse(raw || "{}");
          window.odaToast?.(result.ok ? `已导出至 ${result.path}` : `导出失败 · ${result.error || "请检查导出目录"}`);
        });
        return true;
      }
      const png = mime === "image/png" && typeof data === "string";
      const bytes = png ? Uint8Array.from(atob(data.split(",")[1]), (c) => c.charCodeAt(0)) : data;
      const blob = (data instanceof Blob) ? data : new Blob([bytes], { type: mime || "text/plain;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url; a.download = filename;
      document.body.appendChild(a); a.click();
      setTimeout(() => { try { a.remove(); URL.revokeObjectURL(url); } catch (e) {} }, 400);
      return true;
    } catch (e) { return false; }
  };

  function icon(s) { return s; }

  /* ================================================================== */
  /* ViewCore: shared interactive viewport with axes, zoom/pan/box/hover */
  /* ================================================================== */
  class ViewCore {
    constructor(host, opts) {
      this.host = host;
      this.opts = opts || {};
      this.root = document.createElement("div");
      this.root.className = "viz-root" + (this.opts.preview ? " viz-preview" : "");
      this.root.style.height = (this.opts.height || 380) + "px";
      this.toolbar = document.createElement("div");
      this.toolbar.className = "viz-toolbar";
      this.stage = document.createElement("div");
      this.stage.className = "viz-stage";
      this.canvas = document.createElement("canvas");
      this.canvas.className = "viz-canvas";
      this.canvas.setAttribute("role", "img");
      if (this.opts.ariaLabel) this.canvas.setAttribute("aria-label", this.opts.ariaLabel);
      this.stage.appendChild(this.canvas);
      this.root.appendChild(this.toolbar);
      this.root.appendChild(this.stage);
      host.appendChild(this.root);
      this.ctx = this.canvas.getContext("2d");
      this.canvas.__odaVizInst = this;
      this.boxMode = false;
      this.drag = null;
      this.dragBox = null;
      this.hoverPx = null;
      this.hoverResult = null;
      this.view = null;
      this.initialView = null;
      this.userChanged = false;
      this.cssW = 0; this.cssH = 0;
      this._destroyed = false;
      this._buildToolbar();
      if (!this.opts.preview) this._bind();
      this._ro = new ResizeObserver(() => this._resize());
      this._ro.observe(this.stage);
      ODAViz.register(this);
      this._resize();
    }

    _buildToolbar() {
      if (this.opts.preview || this.opts.toolbar === false) {
        this.toolbar.style.display = "none";
        return;
      }
      const btns = [];
      const add = (act, label, title) => {
        const b = document.createElement("button");
        b.type = "button"; b.className = "viz-btn"; b.dataset.act = act;
        b.title = title || label; b.textContent = label;
        b.addEventListener("click", (e) => { e.stopPropagation(); this._act(act); });
        this.toolbar.appendChild(b); btns.push(b);
      };
      add("zoom-in", "＋", "放大（滚轮也可缩放）");
      add("zoom-out", "－", "缩小");
      add("box", "▣ 框选", "框选区域放大（也可按 Shift 拖拽）");
      add("fit", "适应", "自动适应数据范围");
      add("reset", "重置", "恢复初始视图比例");
      if (typeof this.opts.onExpand === "function") add("expand", "独立放大", "在独立大窗口中打开");
      add("png", "PNG", "导出当前视图 PNG");
      if (this.opts.csvText) add("csv", "CSV", "导出当前分析数据 CSV");
      const hint = document.createElement("span");
      hint.className = "viz-hint";
      hint.textContent = "滚轮缩放 · 拖拽平移 · Shift+拖拽框选 · 双击重置";
      this.toolbar.appendChild(hint);
      this._boxBtn = btns.find((b) => b.dataset.act === "box");
    }

    _act(act) {
      if (act === "zoom-in") this.zoomAt(this._plot().x + this._plot().w / 2, this._plot().y + this._plot().h / 2, 1.35);
      else if (act === "zoom-out") this.zoomAt(this._plot().x + this._plot().w / 2, this._plot().y + this._plot().h / 2, 1 / 1.35);
      else if (act === "box") {
        this.boxMode = !this.boxMode;
        if (this._boxBtn) this._boxBtn.classList.toggle("active", this.boxMode);
        this.canvas.style.cursor = this.boxMode ? "crosshair" : "grab";
      }
      else if (act === "fit") { this.userChanged = false; this.fit(true); }
      else if (act === "reset") { this.reset(); }
      else if (act === "expand") { if (this.opts.onExpand) this.opts.onExpand(); }
      else if (act === "png") this.exportPNG();
      else if (act === "csv") {
        const txt = typeof this.opts.csvText === "function" ? this.opts.csvText() : this.opts.csvText;
        ODAViz.download(this.opts.csvName || "analysis.csv", txt, "text/csv;charset=utf-8");
      }
    }

    _bind() {
      const c = this.canvas;
      c.addEventListener("wheel", (e) => {
        e.preventDefault();
        const r = c.getBoundingClientRect();
        const px = e.clientX - r.left, py = e.clientY - r.top;
        if (px < this._plot().x || px > this._plot().x + this._plot().w ||
            py < this._plot().y || py > this._plot().y + this._plot().h) return;
        const factor = Math.exp(-e.deltaY * 0.0011);
        this.zoomAt(px, py, factor);
      }, { passive: false });
      c.addEventListener("pointerdown", (e) => {
        if (e.button !== 0 && e.button !== 1 && e.button !== 2) return;
        c.setPointerCapture?.(e.pointerId);
        const r = c.getBoundingClientRect();
        const px = e.clientX - r.left, py = e.clientY - r.top;
        const box = (e.button === 0 && (this.boxMode || e.shiftKey));
        const pan = !box && (e.button === 0 || e.button === 1 || e.button === 2);
        this.drag = { px, py, startPx: px, startPy: py, box, pan, moved: false, button: e.button };
        if (box) { this.dragBox = { x0: px, y0: py, x1: px, y1: py }; }
        c.style.cursor = box ? "crosshair" : "grabbing";
        ODAViz.showTip(null);
        e.preventDefault();
      });
      c.addEventListener("pointermove", (e) => {
        const r = c.getBoundingClientRect();
        const px = e.clientX - r.left, py = e.clientY - r.top;
        if (this.drag) {
          const dx = px - this.drag.px, dy = py - this.drag.py;
          if (Math.abs(px - this.drag.startPx) > 3 || Math.abs(py - this.drag.startPy) > 3) this.drag.moved = true;
          if (this.drag.box) {
            this.dragBox = { x0: this.drag.startPx, y0: this.drag.startPy, x1: px, y1: py };
            this.render();
          } else if (this.drag.pan) {
            this.panPx(dx, dy);
          }
          this.drag.px = px; this.drag.py = py;
          return;
        }
        const inPlot = px >= this._plot().x - 2 && px <= this._plot().x + this._plot().w + 2 &&
                       py >= this._plot().y - 2 && py <= this._plot().y + this._plot().h + 2;
        if (!inPlot || !this.view) {
          if (this.hoverResult) { this.hoverResult = null; this.hoverPx = null; this.render(); }
          ODAViz.showTip(null);
          return;
        }
        this.hoverPx = { x: px, y: py };
        const w = this.toWorld(px, py);
        this.hoverResult = this.opts.hover ? this.opts.hover(w, px, py, this.api()) : null;
        if (this.hoverResult && this.hoverResult.html) ODAViz.showTip(this.hoverResult.html, e.clientX, e.clientY);
        else ODAViz.showTip(null);
        this.render();
      });
      const endDrag = (e) => {
        if (!this.drag) return;
        const d = this.drag;
        this.drag = null;
        c.style.cursor = this.boxMode ? "crosshair" : "grab";
        if (d.box && this.dragBox) {
          const b = this.dragBox;
          this.dragBox = null;
          const x0 = Math.min(b.x0, b.x1), x1 = Math.max(b.x0, b.x1);
          const y0 = Math.min(b.y0, b.y1), y1 = Math.max(b.y0, b.y1);
          if (x1 - x0 > 6 && y1 - y0 > 6) this.zoomRectPx(x0, y0, x1, y1);
          else this.render();
        } else {
          if (!d.moved && d.button === 0 && this.opts.onClick) {
            const r = c.getBoundingClientRect();
            this.opts.onClick(this.toWorld(d.startPx, d.startPy), d.startPx, d.startPy, this.api());
            this.render();
          } else this.render();
        }
      };
      c.addEventListener("pointerup", endDrag);
      c.addEventListener("pointercancel", () => { this.drag = null; this.dragBox = null; this.render(); });
      c.addEventListener("pointerleave", () => {
        if (!this.drag) {
          this.hoverPx = null; this.hoverResult = null; ODAViz.showTip(null); this.render();
        }
      });
      c.addEventListener("dblclick", (e) => { e.preventDefault(); this.reset(); });
      c.addEventListener("contextmenu", (e) => e.preventDefault());
    }

    _resize() {
      if (this._destroyed) return;
      const r = this.stage.getBoundingClientRect();
      const w = Math.max(160, Math.round(r.width || this.host.clientWidth || 600));
      const h = Math.max(140, Math.round(r.height || parseInt(this.root.style.height, 10) || 360));
      const dpr = Math.min(2.5, window.devicePixelRatio || 1);
      this.cssW = w; this.cssH = h;
      if (this.canvas.width !== Math.round(w * dpr) || this.canvas.height !== Math.round(h * dpr)) {
        this.canvas.width = Math.round(w * dpr);
        this.canvas.height = Math.round(h * dpr);
        this.canvas.style.width = w + "px";
        this.canvas.style.height = h + "px";
      }
      this.dpr = dpr;
      if (!this.view) this.fit(false);
      else if (!this.userChanged) this.fit(false);
      else if (this.opts.aspectLocked) this._enforceAspect();
      this.render();
    }

    _plot() {
      const p = Object.assign({ l: 62, r: 22, t: 16, b: 46 }, this.opts.padding || {});
      if (this.opts.preview) Object.assign(p, { l: 42, r: 12, t: 10, b: 32 }, (this.opts.previewPadding || {}));
      const w = Math.max(60, this.cssW - p.l - p.r);
      const h = Math.max(50, this.cssH - p.t - p.b);
      return { x: p.l, y: p.t, w, h };
    }

    _bounds() {
      let b = this.opts.bounds ? this.opts.bounds() : [0, 1, 0, 1];
      if (!b || b.length !== 4) b = [0, 1, 0, 1];
      let [x0, x1, y0, y1] = b.map(Number);
      if (x1 === x0) { x1 += 0.5; x0 -= 0.5; }
      if (y1 === y0) { y1 += 0.5; y0 -= 0.5; }
      if (!isNum(x0) || !isNum(x1) || x1 <= x0) { x0 = 0; x1 = 1; }
      if (!isNum(y0) || !isNum(y1) || y1 <= y0) { y0 = 0; y1 = 1; }
      const pad = this.opts.boundsPad == null ? 0.045 : this.opts.boundsPad;
      const dx = (x1 - x0) * pad, dy = (y1 - y0) * pad;
      return [x0 - dx, x1 + dx, y0 - dy, y1 + dy];
    }

    fit(mark) {
      let [x0, x1, y0, y1] = this._bounds();
      const p = this._plot();
      if (this.opts.aspectLocked) {
        const wx = x1 - x0, wy = y1 - y0;
        const targetRatio = p.w / p.h;
        const curRatio = wx / wy;
        if (curRatio > targetRatio) {
          const ny = wx / targetRatio, cy = (y0 + y1) / 2;
          y0 = cy - ny / 2; y1 = cy + ny / 2;
        } else if (curRatio < targetRatio) {
          const nx = wy * targetRatio, cx = (x0 + x1) / 2;
          x0 = cx - nx / 2; x1 = cx + nx / 2;
        }
      }
      this.view = { xMin: x0, xMax: x1, yMin: y0, yMax: y1 };
      this.initialView = { ...this.view };
      this.render();
    }

    reset() {
      this.userChanged = false;
      this.hoverResult = this.hoverPx = null;
      ODAViz.hideTip();
      this.fit(true);
    }

    _enforceAspect() {
      if (!this.view) return;
      const p = this._plot();
      const cx = (this.view.xMin + this.view.xMax) / 2;
      const cy = (this.view.yMin + this.view.yMax) / 2;
      let sx = this.view.xMax - this.view.xMin, sy = this.view.yMax - this.view.yMin;
      if (!this.opts.aspectLocked) return;
      if (Math.abs(sx / sy - p.w / p.h) > 1e-6) {
        // use x span as reference, expand/shrink y around center
        sy = sx * p.h / p.w;
        this.view = { xMin: cx - sx / 2, xMax: cx + sx / 2, yMin: cy - sy / 2, yMax: cy + sy / 2 };
      }
    }

    api() {
      const p = this._plot(), v = this.view;
      const sx = (v.xMax - v.xMin) / p.w, sy = (v.yMax - v.yMin) / p.h;
      return {
        plot: p, view: v, sxSpan: sx, sySpan: sy,
        px: (x) => p.x + (x - v.xMin) / (v.xMax - v.xMin) * p.w,
        py: (y) => p.y + p.h - (y - v.yMin) / (v.yMax - v.yMin) * p.h,
        scaleX: p.w / (v.xMax - v.xMin), scaleY: p.h / (v.yMax - v.yMin),
        cssW: this.cssW, cssH: this.cssH,
      };
    }

    toWorld(px, py) {
      const p = this._plot(), v = this.view;
      return {
        x: v.xMin + clamp((px - p.x) / p.w, 0, 1) * (v.xMax - v.xMin),
        y: v.yMin + clamp((p.y + p.h - py) / p.h, 0, 1) * (v.yMax - v.yMin),
        inside: px >= p.x && px <= p.x + p.w && py >= p.y && py <= p.y + p.h,
      };
    }

    zoomAt(px, py, factor) {
      if (!this.view) return;
      const p = this._plot(), v = this.view;
      const f = clamp(factor, 0.05, 20);
      const wx = v.xMin + (px - p.x) / p.w * (v.xMax - v.xMin);
      const wy = v.yMin + (p.y + p.h - py) / p.h * (v.yMax - v.yMin);
      let sx = (v.xMax - v.xMin) / f, sy = (v.yMax - v.yMin) / f;
      const init = this.initialView || v;
      const minX = (init.xMax - init.xMin) * 1e-4, maxX = (init.xMax - init.xMin) * 200;
      const minY = (init.yMax - init.yMin) * 1e-4, maxY = (init.yMax - init.yMin) * 200;
      sx = clamp(sx, minX, maxX); sy = clamp(sy, minY, maxY);
      if (this.opts.aspectLocked) {
        const ratio = sy / sx;
        // keep the established unit-per-pixel ratio: derive sy from sx
        sy = sx * (init.yMax - init.yMin) / (init.xMax - init.xMin);
      }
      if (!this.opts.aspectLocked) {
        this.view = {
          xMin: wx - (px - p.x) / p.w * sx, xMax: wx + (p.x + p.w - px) / p.w * sx,
          yMin: wy - (p.y + p.h - py) / p.h * sy, yMax: wy + (py - p.y) / p.h * sy,
        };
      } else {
        // for locked aspect use the same pixel scale in both directions
        const scale = p.w / sx; // px per world unit
        const newX = p.w / scale, newY = p.h / scale;
        this.view = {
          xMin: wx - (px - p.x) / scale, xMax: wx + (p.x + p.w - px) / scale,
          yMin: wy - (p.y + p.h - py) / scale, yMax: wy + (py - p.y) / scale,
        };
      }
      this.userChanged = true;
      this.hoverResult = this.opts.hover && this.hoverPx ? this.opts.hover(this.toWorld(this.hoverPx.x, this.hoverPx.y), this.hoverPx.x, this.hoverPx.y, this.api()) : null;
      this.render();
    }

    panPx(dx, dy) {
      if (!this.view) return;
      const p = this._plot(), v = this.view;
      const wx = (v.xMax - v.xMin) / p.w * dx;
      const wy = (v.yMax - v.yMin) / p.h * dy;
      this.view = { xMin: v.xMin - wx, xMax: v.xMax - wx, yMin: v.yMin + wy, yMax: v.yMax + wy };
      this.userChanged = true;
      this.hoverResult = this.opts.hover && this.hoverPx ? this.opts.hover(this.toWorld(this.hoverPx.x, this.hoverPx.y), this.hoverPx.x, this.hoverPx.y, this.api()) : null;
      this.render();
    }

    zoomRectPx(x0, y0, x1, y1) {
      if (!this.view) return;
      const p = this._plot(), v = this.view;
      x0 = clamp(x0, p.x, p.x + p.w); x1 = clamp(x1, p.x, p.x + p.w);
      y0 = clamp(y0, p.y, p.y + p.h); y1 = clamp(y1, p.y, p.y + p.h);
      const bw = x1 - x0, bh = y1 - y0;
      if (bw < 5 || bh < 5) { this.render(); return; }
      if (this.opts.aspectLocked) {
        const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
        const factor = Math.min(p.w / bw, p.h / bh);
        const curSpan = v.xMax - v.xMin;
        const newSpan = curSpan / factor;
        const scale = p.w / newSpan; // px per world unit
        const wcx = v.xMin + (cx - p.x) / p.w * curSpan;
        const wcy = v.yMin + (p.y + p.h - cy) / p.h * (v.yMax - v.yMin);
        this.view = {
          xMin: wcx - p.w / (2 * scale), xMax: wcx + p.w / (2 * scale),
          yMin: wcy - p.h / (2 * scale), yMax: wcy + p.h / (2 * scale),
        };
      } else {
        this.view = {
          xMin: v.xMin + (x0 - p.x) / p.w * (v.xMax - v.xMin),
          xMax: v.xMin + (x1 - p.x) / p.w * (v.xMax - v.xMin),
          yMin: v.yMin + (p.y + p.h - y1) / p.h * (v.yMax - v.yMin),
          yMax: v.yMin + (p.y + p.h - y0) / p.h * (v.yMax - v.yMin),
        };
      }
      this.userChanged = true;
      this.render();
    }

    setRange(x0, x1, y0, y1) {
      if (!this.view) return;
      const v = this.view;
      this.view = {
        xMin: Number.isFinite(x0) ? x0 : v.xMin,
        xMax: Number.isFinite(x1) ? x1 : v.xMax,
        yMin: Number.isFinite(y0) ? y0 : v.yMin,
        yMax: Number.isFinite(y1) ? y1 : v.yMax,
      };
      if (this.opts.aspectLocked) this._enforceAspect();
      this.userChanged = true;
      this.hoverResult = null;
      this.render();
    }

    zoomToRange(x0, x1, y0, y1) { this.setRange(x0, x1, y0, y1); }

    exportPNG() {
      try {
        this.render();
        const url = this.canvas.toDataURL("image/png");
        ODAViz.download((this.opts.pngName || "oda_chart") + ".png", url, "image/png");
      } catch (e) {}
    }

    render() {
      if (this._destroyed || !this.ctx || !this.view) return;
      const ctx = this.ctx, dpr = this.dpr || 1;
      if (!this.cssW || !this.cssH) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      const W = this.cssW, H = this.cssH, p = this._plot(), v = this.view;
      const bg = this.opts.bg || css("--surface-paper", "#202227");
      const ink = this.opts.ink || css("--text", "#D6CFC2");
      const muted = css("--muted", "#A8A093");
      const line = css("--line", "rgba(247,245,239,0.14)");
      const lineStrong = css("--line-strong", "rgba(247,245,239,0.28)");
      ctx.clearRect(0, 0, W, H);
      ctx.fillStyle = bg;
      ctx.fillRect(0, 0, W, H);
      const api = this.api();
      // grid + ticks (drawn before data)
      const xt = ticksFor(v.xMin, v.xMax, this.opts.preview ? 4 : Math.max(3, Math.round(p.w / 95)));
      const yt = ticksFor(v.yMin, v.yMax, this.opts.preview ? 4 : Math.max(3, Math.round(p.h / 55)));
      ctx.save();
      ctx.strokeStyle = line;
      ctx.lineWidth = 1;
      ctx.font = "11px Inter, system-ui, sans-serif";
      ctx.fillStyle = muted;
      xt.forEach((x) => {
        const px = api.px(x);
        if (px < p.x - 1 || px > p.x + p.w + 1) return;
        ctx.beginPath(); ctx.moveTo(Math.round(px) + 0.5, p.y); ctx.lineTo(Math.round(px) + 0.5, p.y + p.h); ctx.stroke();
        ctx.textAlign = "center"; ctx.textBaseline = "top";
        ctx.fillText(fmtTick(x, xt.length > 1 ? xt[1] - xt[0] : 1), px, p.y + p.h + 6);
      });
      yt.forEach((y) => {
        const py = api.py(y);
        if (py < p.y - 1 || py > p.y + p.h + 1) return;
        ctx.beginPath(); ctx.moveTo(p.x, Math.round(py) + 0.5); ctx.lineTo(p.x + p.w, Math.round(py) + 0.5); ctx.stroke();
        ctx.textAlign = "right"; ctx.textBaseline = "middle";
        ctx.fillText(fmtTick(y, yt.length > 1 ? yt[1] - yt[0] : 1), p.x - 7, py);
      });
      ctx.strokeStyle = lineStrong;
      ctx.strokeRect(Math.round(p.x) + 0.5, Math.round(p.y) + 0.5, Math.round(p.w), Math.round(p.h));
      if (!this.opts.preview && this.opts.xLabel) {
        ctx.fillStyle = muted; ctx.font = "600 11px Inter, system-ui, sans-serif";
        ctx.textAlign = "center"; ctx.textBaseline = "bottom";
        ctx.fillText(this.opts.xLabel, p.x + p.w / 2, H - 7);
      }
      if (!this.opts.preview && this.opts.yLabel) {
        ctx.save();
        ctx.translate(14, p.y + p.h / 2);
        ctx.rotate(-Math.PI / 2);
        ctx.fillStyle = muted; ctx.font = "600 11px Inter, system-ui, sans-serif";
        ctx.textAlign = "center"; ctx.textBaseline = "top";
        ctx.fillText(this.opts.yLabel, 0, 0);
        ctx.restore();
      }
      ctx.restore();

      // clipped data area
      ctx.save();
      ctx.beginPath(); ctx.rect(p.x, p.y, p.w, p.h); ctx.clip();
      try { if (this.opts.draw) this.opts.draw(ctx, api, {
        hoverPx: this.hoverPx, hoverResult: this.hoverResult, hoverWorld: this.hoverWorld,
      }); } catch (e) { /* keep view alive */ }
      ctx.restore();

      // hover guides + marker from generic hover()
      if (this.hoverResult) {
        ctx.save();
        ctx.beginPath(); ctx.rect(p.x, p.y, p.w, p.h); ctx.clip();
        if (this.hoverResult.guideX != null) {
          const gx = api.px(this.hoverResult.guideX);
          ctx.strokeStyle = "rgba(167,174,245,0.55)"; ctx.setLineDash([4, 4]); ctx.lineWidth = 1;
          ctx.beginPath(); ctx.moveTo(gx, p.y); ctx.lineTo(gx, p.y + p.h); ctx.stroke();
        }
        if (this.hoverResult.guideY != null) {
          const gy = api.py(this.hoverResult.guideY);
          ctx.strokeStyle = "rgba(167,174,245,0.55)"; ctx.setLineDash([4, 4]); ctx.lineWidth = 1;
          ctx.beginPath(); ctx.moveTo(p.x, gy); ctx.lineTo(p.x + p.w, gy); ctx.stroke();
        }
        ctx.setLineDash([]);
        (this.hoverResult.markers || []).forEach((m) => {
          const mx = api.px(m.x), my = api.py(m.y);
          ctx.beginPath(); ctx.arc(mx, my, 4, 0, Math.PI * 2);
          ctx.fillStyle = m.color || "#fff"; ctx.fill();
          ctx.strokeStyle = bg; ctx.lineWidth = 1.5; ctx.stroke();
        });
        ctx.restore();
      }
      if (this.isDraggingBox && this.dragBox) {
        const b = this.dragBox;
        ctx.save();
        ctx.fillStyle = "rgba(154,166,242,0.14)";
        ctx.strokeStyle = "rgba(167,174,245,0.9)";
        ctx.setLineDash([4, 3]);
        ctx.fillRect(Math.min(b.x0, b.x1), Math.min(b.y0, b.y1), Math.abs(b.x1 - b.x0), Math.abs(b.y1 - b.y0));
        ctx.strokeRect(Math.min(b.x0, b.x1) + 0.5, Math.min(b.y0, b.y1) + 0.5, Math.abs(b.x1 - b.x0), Math.abs(b.y1 - b.y0));
        ctx.restore();
      }
    }

    destroy() {
      registry.delete(this);
      this._destroyed = true;
      try { this._ro && this._ro.disconnect(); } catch (e) {}
      try { this.root.remove(); } catch (e) {}
      ODAViz.hideTip();
    }
  }

  // patch dragBox rendering condition (isDraggingBox derived from drag.box)
  const _origRender = ViewCore.prototype.render;
  ViewCore.prototype.render = function () {
    this.isDraggingBox = !!(this.drag && this.drag.box);
    _origRender.call(this);
  };

  /* ================================================================== */
  /* Generic XY / scatter scientific chart                               */
  /* ================================================================== */
  ODAViz.createChart = function (host, spec) {
    spec = spec || {};
    const series = (spec.series || []).filter((s) => s && Array.isArray(s.x));
    const colors = ODAViz.palette;
    const hoverMode = spec.hoverMode || "x";
    const unitX = spec.unitX || "", unitY = spec.unitY || "";

    function validPoints(s) {
      const out = [];
      for (let i = 0; i < s.x.length; i++) {
        const x = s.x[i], y = s.y?.[i];
        if (isNum(x) && isNum(y)) out.push({ x, y, i });
      }
      return out;
    }
    function visibleSeries() { return series.filter((s) => s.visible !== false); }

    function bounds() {
      let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
      visibleSeries().forEach((s) => {
        validPoints(s).forEach((p) => {
          if (p.x < x0) x0 = p.x; if (p.x > x1) x1 = p.x;
          if (p.y < y0) y0 = p.y; if (p.y > y1) y1 = p.y;
        });
      });
      if (!isFinite(x0)) { x0 = 0; x1 = 1; y0 = 0; y1 = 1; }
      if (spec.yMin != null) y0 = spec.yMin;
      if (spec.yMax != null) y1 = spec.yMax;
      if (spec.xMin != null) x0 = spec.xMin;
      if (spec.xMax != null) x1 = spec.xMax;
      return [x0, x1, y0, y1];
    }

    function sampleAtX(s, targetX) {
      const pts = validPoints(s);
      if (!pts.length) return null;
      let best = pts[0];
      for (const p of pts) if (Math.abs(p.x - targetX) < Math.abs(best.x - targetX)) best = p;
      // linear interpolation if bracket exists
      for (let i = 1; i < pts.length; i++) {
        const a = pts[i - 1], b = pts[i];
        if ((a.x <= targetX && b.x >= targetX) || (b.x <= targetX && a.x >= targetX)) {
          if (b.i !== a.i + 1) return null;
          if (a.x !== b.x) {
            const t = (targetX - a.x) / (b.x - a.x);
            return { x: targetX, y: a.y + t * (b.y - a.y), i: a.i };
          }
        }
      }
      return best.x === targetX ? best : null;
    }
    function sampleAtY(s, targetY) {
      const pts = validPoints(s);
      if (!pts.length) return null;
      let best = pts[0];
      for (const p of pts) if (Math.abs(p.y - targetY) < Math.abs(best.y - targetY)) best = p;
      return { x: best.x, y: best.y, i: best.i };
    }

    function draw(ctx, api, state) {
      // reference lines / targets
      (spec.refLines || []).forEach((r) => {
        ctx.save();
        ctx.strokeStyle = r.color || "rgba(200,200,210,0.45)";
        ctx.setLineDash(r.dash || [5, 4]); ctx.lineWidth = 1;
        if (r.axis === "x") {
          const px = api.px(r.value);
          if (px >= api.plot.x && px <= api.plot.x + api.plot.w) {
            ctx.beginPath(); ctx.moveTo(px, api.plot.y); ctx.lineTo(px, api.plot.y + api.plot.h); ctx.stroke();
            if (r.label && !spec.preview) {
              ctx.setLineDash([]); ctx.fillStyle = r.color || css("--muted", "#aaa");
              ctx.font = "10px Inter, sans-serif"; ctx.textAlign = "left"; ctx.textBaseline = "top";
              ctx.fillText(r.label, Math.min(px + 4, api.plot.x + api.plot.w - 70), api.plot.y + 4);
            }
          }
        } else {
          const py = api.py(r.value);
          if (py >= api.plot.y && py <= api.plot.y + api.plot.h) {
            ctx.beginPath(); ctx.moveTo(api.plot.x, py); ctx.lineTo(api.plot.x + api.plot.w, py); ctx.stroke();
            if (r.label && !spec.preview) {
              ctx.setLineDash([]); ctx.fillStyle = r.color || css("--muted", "#aaa");
              ctx.font = "10px Inter, sans-serif"; ctx.textAlign = "left"; ctx.textBaseline = "bottom";
              ctx.fillText(r.label, api.plot.x + 5, py - 3);
            }
          }
        }
        ctx.restore();
      });
      // series
      visibleSeries().forEach((s, si) => {
        const col = s.color || colors[si % colors.length];
        if (s.type === "scatter") {
          const pts = validPoints(s);
          const r = s.pointRadius || 2.2;
          ctx.fillStyle = col;
          ctx.globalAlpha = s.alpha == null ? 0.82 : s.alpha;
          const shape = s.shape || "circle";
          for (const p of pts) {
            const px = api.px(p.x), py = api.py(p.y);
            if (px < api.plot.x - 8 || px > api.plot.x + api.plot.w + 8 || py < api.plot.y - 8 || py > api.plot.y + api.plot.h + 8) continue;
            if (shape === "square") ctx.fillRect(px - r, py - r, r * 2, r * 2);
            else if (shape === "diamond") {
              ctx.beginPath(); ctx.moveTo(px, py - r * 1.25); ctx.lineTo(px + r * 1.25, py);
              ctx.lineTo(px, py + r * 1.25); ctx.lineTo(px - r * 1.25, py); ctx.closePath(); ctx.fill();
            } else { ctx.beginPath(); ctx.arc(px, py, r, 0, Math.PI * 2); ctx.fill(); }
          }
          ctx.globalAlpha = 1;
        } else {
          const pts = validPoints(s);
          if (!pts.length) return;
          ctx.save();
          ctx.strokeStyle = col; ctx.lineWidth = s.width || 1.8;
          ctx.setLineDash(s.dash || []);
          ctx.beginPath();
          let previous = -2;
          for (const p of pts) {
            const px = api.px(p.x), py = api.py(p.y);
            if (p.i === previous + 1) ctx.lineTo(px, py); else ctx.moveTo(px, py);
            previous = p.i;
          }
          ctx.stroke();
          ctx.restore();
        }
      });
      // extra annotations supplied by spec.drawExtra
      if (spec.drawExtra) {
        try { spec.drawExtra(ctx, api, state); } catch (e) {}
      }
    }

    function hover(world, px, py, api) {
      if (!world.inside) return null;
      const vis = visibleSeries();
      if (!vis.length) return null;
      const markers = [], rows = [];
      if (hoverMode === "x") {
        const s0 = vis[0];
        const p0 = validPoints(s0);
        if (!p0.length) return null;
        let best = p0[0];
        for (const p of p0) if (Math.abs(p.x - world.x) < Math.abs(best.x - world.x)) best = p;
        const snapX = best.x;
        vis.forEach((s, si) => {
          const v = sampleAtX(s, snapX);
          if (!v) return;
          markers.push({ x: v.x, y: v.y, color: s.color || colors[si % colors.length] });
          if (spec.tooltipRows) rows.push(...spec.tooltipRows(s, v, si));
          else rows.push(`<div class="vt-row"><span class="vt-dot" style="background:${s.color || colors[si % colors.length]}"></span><span>${escapeHtml(s.name || ("系列 " + (si + 1)))}</span><b>${formatVal(v.y, spec.yFmt)}${escapeHtml(s.unit || unitY)}</b></div>`);
        });
        const html = spec.tooltip ? spec.tooltip(snapX, rows, vis) :
          `<div class="vt-title">${escapeHtml(spec.xName || "X")} ${formatVal(snapX, spec.xFmt)}${escapeHtml(unitX)}</div>${rows.join("")}`;
        return { html, guideX: snapX, markers };
      }
      if (hoverMode === "y") {
        const s0 = vis[0];
        const p0 = validPoints(s0);
        if (!p0.length) return null;
        let best = p0[0];
        for (const p of p0) if (Math.abs(p.y - world.y) < Math.abs(best.y - world.y)) best = p;
        const snapY = best.y;
        vis.forEach((s, si) => {
          const v = sampleAtY(s, snapY);
          if (!v) return;
          markers.push({ x: v.x, y: v.y, color: s.color || colors[si % colors.length] });
          if (spec.tooltipRows) rows.push(...spec.tooltipRows(s, v, si));
          else rows.push(`<div class="vt-row"><span class="vt-dot" style="background:${s.color || colors[si % colors.length]}"></span><span>${escapeHtml(s.name || ("系列 " + (si + 1)))}</span><b>${formatVal(v.x, spec.xFmt)}${escapeHtml(s.unit || unitX)}</b></div>`);
        });
        const html = spec.tooltip ? spec.tooltip(snapY, rows, vis) :
          `<div class="vt-title">${escapeHtml(spec.yName || "Y")} ${formatVal(snapY, spec.yFmt)}${escapeHtml(unitY)}</div>${rows.join("")}`;
        return { html, guideY: snapY, markers };
      }
      // nearest point
      let best = null, bestD = Infinity, bestSi = 0;
      vis.forEach((s, si) => {
        validPoints(s).forEach((p) => {
          const dx = api.px(p.x) - px, dy = api.py(p.y) - py;
          const d = dx * dx + dy * dy;
          if (d < bestD) { bestD = d; best = { s, p, si }; }
        });
      });
      if (!best || bestD > 34 * 34) return null;
      const { s, p, si } = best;
      if (spec.tooltipPoint) return { html: spec.tooltipPoint(s, p, si, world), guideX: p.x, guideY: p.y, markers: [{ x: p.x, y: p.y, color: s.color || colors[si % colors.length] }] };
      const html = `<div class="vt-title">${escapeHtml(s.name || ("系列 " + (si + 1)))}</div>
        <div class="vt-row"><span>${escapeHtml(spec.xName || "X")}</span><b>${formatVal(p.x, spec.xFmt)}${escapeHtml(unitX)}</b></div>
        <div class="vt-row"><span>${escapeHtml(spec.yName || "Y")}</span><b>${formatVal(p.y, spec.yFmt)}${escapeHtml(unitY)}</b></div>`;
      return { html, guideX: p.x, guideY: p.y, markers: [{ x: p.x, y: p.y, color: s.color || colors[si % colors.length] }] };
    }

    function formatVal(v, fmt) {
      if (!isNum(v)) return "—";
      if (fmt === "int") return String(Math.round(v));
      if (typeof fmt === "number") return v.toFixed(fmt);
      if (typeof fmt === "function") return fmt(v);
      const a = Math.abs(v);
      if (a !== 0 && a < 0.001) return v.toExponential(2);
      return a >= 100 ? v.toFixed(1) : (a >= 10 ? v.toFixed(2) : v.toFixed(4));
    }

    let core = null;
    let csvText = spec.csvText || spec.csv;
    if (!csvText) {
      const lines = ["series,x,y"];
      series.forEach((s) => validPoints(s).forEach((p) => lines.push(`${JSON.stringify(s.name || "")},${p.x},${p.y}`)));
      csvText = lines.join("\n");
    }
    const opts = {
      height: spec.height, preview: spec.preview, previewPadding: spec.previewPadding,
      padding: spec.padding, boundsPad: spec.boundsPad, aspectLocked: !!spec.aspectLocked,
      xLabel: spec.xLabel, yLabel: spec.yLabel, bg: spec.bg,
      ariaLabel: spec.ariaLabel, pngName: spec.pngName, csvText,
      csvName: spec.csvName, bounds: spec.bounds || bounds, draw, hover, onExpand: spec.onExpand,
    };
    core = new ViewCore(host, opts);
    if (spec.xRange) {
      const [x0, x1] = spec.xRange;
      const v = core.view; core.view = { xMin: x0, xMax: x1, yMin: spec.yRange ? spec.yRange[0] : v.yMin, yMax: spec.yRange ? spec.yRange[1] : v.yMax };
      core.initialView = Object.assign({}, core.view);
      if (opts.aspectLocked) core._enforceAspect();
      core.render();
    }
    return core;
  };

  /* ================================================================== */
  /* 2-D optical layout (real lens geometry, isotropic scaling)          */
  /* ================================================================== */
  ODAViz.layoutBounds = function (v) {
    let z0 = Infinity, z1 = -Infinity, y0 = Infinity, y1 = -Infinity;
    const add = (z, y) => {
      if (!isNum(z) || !isNum(y)) return;
      if (z < z0) z0 = z; if (z > z1) z1 = z; if (y < y0) y0 = y; if (y > y1) y1 = y;
    };
    (v.lenses || []).forEach((l) => {
      (l.front || []).forEach((p) => { add(p[1], p[0]); add(p[1], -p[0]); });
      (l.rear || []).forEach((p) => { add(p[1], p[0]); add(p[1], -p[0]); });
    });
    // Exclude the remote object plane only from the initial fit.
    const object = v.surfaces?.find((s) => s.index === 0);
    (v.rays || []).forEach((r) => (r.points || []).forEach(([y, z]) => {
      if (!object || z !== object.z || z >= z0) add(z, y);
    }));
    (v.surfaces || []).forEach((s) => { if (s.index !== 0) add(s.z, 0); });
    if (!isFinite(z0)) { z0 = 0; z1 = 1; y0 = -1; y1 = 1; }
    return [z0, z1, y0, y1];
  };

  ODAViz.createLayout2D = function (host, v, opts) {
    opts = opts || {};
    const lensList = v.lenses || [];
    const rays = v.rays || [];
    const surfaces = v.surfaces || [];
    const colors = ODAViz.palette;
    let selectedSurface = null;
    let core = null;
    const surfByZ = () => surfaces.map((s) => ({ s, z: Number(s.z) }));

    function lensPath(ctx, lens, api) {
      if (!lens.front || !lens.rear) return;
      const pts = [];
      lens.front.forEach(([r, z]) => pts.push([api.px(z), api.py(r)]));
      [...lens.rear].reverse().forEach(([r, z]) => pts.push([api.px(z), api.py(r)]));
      lens.rear.forEach(([r, z]) => pts.push([api.px(z), api.py(-r)]));
      [...lens.front].reverse().forEach(([r, z]) => pts.push([api.px(z), api.py(-r)]));
      ctx.beginPath();
      pts.forEach((p, i) => i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]));
      ctx.closePath();
    }

    function draw(ctx, api, state) {
      const bg = css("--surface-paper", "#202227");
      const glassFill = css("--lens-fill", "rgba(143,181,154,0.16)");
      const glassStroke = css("--lens-stroke", "#B9C7D9");
      const rayCols = colors.slice();
      // optical axis
      ctx.save();
      ctx.strokeStyle = "rgba(160,170,190,0.35)"; ctx.setLineDash([6, 5]); ctx.lineWidth = 1;
      const yZero = api.py(0);
      ctx.beginPath(); ctx.moveTo(api.plot.x, yZero); ctx.lineTo(api.plot.x + api.plot.w, yZero); ctx.stroke();
      ctx.restore();
      // lenses fill
      lensList.forEach((lens) => {
        ctx.save();
        lensPath(ctx, lens, api);
        ctx.fillStyle = glassFill; ctx.fill();
        ctx.strokeStyle = glassStroke; ctx.lineWidth = 1.25; ctx.stroke();
        ctx.restore();
      });
      // rays
      rays.forEach((ray, ri) => {
        const col = rayCols[(Number(ray.field) - 1) % rayCols.length];
        ctx.save();
        ctx.strokeStyle = col; ctx.globalAlpha = 0.68; ctx.lineWidth = 0.9;
        const pts = ray.points || [];
        if (pts.length >= 2) {
          ctx.beginPath();
          pts.forEach(([y, z], i) => {
            const px = api.px(z), py = api.py(y);
            if (i) ctx.lineTo(px, py); else ctx.moveTo(px, py);
          });
          ctx.stroke();
        }
        ctx.restore();
      });
      // lens outlines again for crispness
      lensList.forEach((lens) => {
        ctx.save(); lensPath(ctx, lens, api);
        ctx.strokeStyle = glassStroke; ctx.lineWidth = 1.35; ctx.stroke();
        ctx.restore();
      });
      // stop & image plane
      const stop = surfaces.find((s) => s.is_stop);
      const last = surfaces[surfaces.length - 1];
      const drawnSurfs = [];
      if (stop && Number.isFinite(Number(stop.z))) {
        const semi = Number(stop.semi_diameter) || 0.5;
        const px = api.px(stop.z);
        ctx.save();
        ctx.strokeStyle = css("--warning", "#D2A45E"); ctx.lineWidth = 1.6;
        ctx.beginPath(); ctx.moveTo(px, api.py(semi)); ctx.lineTo(px, api.py(-semi)); ctx.stroke();
        ctx.restore();
        drawnSurfs.push({ s: stop, px });
      }
      if (last && Number.isFinite(Number(last.z))) {
        const semi = Math.max(0.1, Number(last.semi_diameter) || 0.5);
        const px = api.px(last.z);
        ctx.save();
        ctx.strokeStyle = "rgba(160,170,190,0.7)"; ctx.lineWidth = 2;
        ctx.beginPath(); ctx.moveTo(px, api.py(semi)); ctx.lineTo(px, api.py(-semi)); ctx.stroke();
        ctx.restore();
        drawnSurfs.push({ s: last, px });
      }
      // edge surfaces (air surfaces / lens surfaces) markers for picking
      surfaces.forEach((s) => {
        if (!Number.isFinite(Number(s.z))) return;
        drawnSurfs.push({ s, px: api.px(s.z) });
      });
      // glass labels when enough horizontal space
      const zSpan = api.view.xMax - api.view.xMin;
      const pxPerMmX = api.scaleX;
      const labelMinPx = 34;
      lensList.forEach((lens) => {
        const zMid = ((lens.front[0]?.[1] || 0) + (lens.rear[0]?.[1] || 0)) / 2;
        const pxA = api.px((lens.front[0]?.[1] || 0)), pxB = api.px((lens.rear[0]?.[1] || 0));
        if (Math.abs(pxB - pxA) < 16 && !opts.preview) return;
        if (opts.preview && lensList.length > 6) return;
        const semi = Number(lens.semi_diameter) || 1;
        const py = api.py(semi) - 5;
        if (py < api.plot.y - 2) return;
        ctx.save();
        ctx.fillStyle = css("--muted", "#A8A093"); ctx.font = "9px Inter, sans-serif";
        ctx.textAlign = "center"; ctx.textBaseline = "bottom";
        ctx.fillText(String(lens.material || ""), api.px(zMid), api.py(semi) - 3);
        ctx.restore();
      });
      // selected / hovered surface highlight
      const hl = (state.hoverResult && state.hoverResult.surface) || selectedSurface;
      if (hl) {
        const px = api.px(hl.z);
        const semi = Math.max(0.15, Number(hl.semi_diameter) || 0.5);
        ctx.save();
        ctx.strokeStyle = hl === selectedSurface ? css("--accent-ink", "#A7AEF5") : "rgba(167,174,245,0.75)";
        ctx.lineWidth = hl === selectedSurface ? 2 : 1.2; ctx.setLineDash([4, 3]);
        ctx.beginPath(); ctx.moveTo(px, api.py(semi)); ctx.lineTo(px, api.py(-semi)); ctx.stroke();
        ctx.restore();
      }
      // Zemax-like cursor readout (top-left inside plot)
      if (state.hoverPx && state.hoverWorld && state.hoverWorld.inside && !specPreview()) {
        ctx.save();
        const txt = `Z = ${state.hoverWorld.x.toFixed(3)} mm   Y = ${state.hoverWorld.y.toFixed(3)} mm`;
        ctx.font = "11px ui-monospace, Consolas, monospace";
        const tw = ctx.measureText(txt).width + 14;
        ctx.fillStyle = "rgba(12,14,20,0.78)";
        ctx.fillRect(api.plot.x + 6, api.plot.y + 6, tw, 22);
        ctx.fillStyle = "#E8ECF8"; ctx.textAlign = "left"; ctx.textBaseline = "middle";
        ctx.fillText(txt, api.plot.x + 13, api.plot.y + 18);
        ctx.restore();
      }
    }

    function specPreview() { return !!opts.preview; }

    const profiles = new Map();
    for (const lens of lensList) {
      profiles.set(lens.first_surface, lens.front);
      profiles.set(lens.last_surface, lens.rear);
    }
    function nearestSurface(px, py, api) {
      let best = null, bestD = 9;
      const height = Math.abs((py - api.py(0)) / api.scaleY);
      for (const s of surfaces) {
        if (!Number.isFinite(s.z) || s.index === 0) continue;
        const profile = profiles.get(s.index);
        const limit = profile?.at(-1)?.[0] ?? s.semi_diameter;
        if (height > limit + 5 / api.scaleY) continue;
        let z = s.z;
        if (profile?.length) {
          const i = profile.findIndex(([r]) => r >= height);
          if (i <= 0) z = (i < 0 ? profile.at(-1) : profile[0])[1];
          else {
            const [r0, z0] = profile[i - 1], [r1, z1] = profile[i];
            z = z0 + (z1 - z0) * (height - r0) / (r1 - r0 || 1);
          }
        }
        const distance = Math.abs(px - api.px(z));
        if (distance < bestD) { bestD = distance; best = s; }
      }
      return best;
    }

    function hover(world, px, py, api) {
      if (!world.inside) return null;
      const s = nearestSurface(px, py, api);
      let html = `<div class="vt-title">坐标</div><div class="vt-row"><span>Z</span><b>${world.x.toFixed(3)} mm</b></div><div class="vt-row"><span>Y</span><b>${world.y.toFixed(3)} mm</b></div>`;
      if (s) {
        html = `<div class="vt-title">S${s.index}${s.is_stop ? " · STOP" : ""}${s.index === surfaces[surfaces.length - 1].index ? " · IMAGE" : ""}</div>
          <div class="vt-row"><span>半径 R</span><b>${s.radius == null || !Number.isFinite(Number(s.radius)) || Math.abs(Number(s.radius)) > 1e9 ? "∞" : Number(s.radius).toFixed(3) + " mm"}</b></div>
          <div class="vt-row"><span>厚度 T</span><b>${Number(s.thickness).toFixed(3)} mm</b></div>
          <div class="vt-row"><span>材料</span><b>${escapeHtml(s.material || "air")}</b></div>
          <div class="vt-row"><span>半口径</span><b>${Number(s.semi_diameter || 0).toFixed(3)} mm</b></div>
          <div class="vt-row"><span>面型</span><b>${escapeHtml(s.type || "")}</b></div>
          <div class="vt-row"><span>Z / Y</span><b>${world.x.toFixed(3)} / ${world.y.toFixed(3)} mm</b></div>`;
      }
      return { html, surface: s };
    }

    function bounds() { return ODAViz.layoutBounds(v); }

    const spec = {
      height: opts.height || 380, preview: !!opts.preview,
      padding: opts.padding || { l: 58, r: 20, t: 26, b: 46 },
      boundsPad: 0.06, aspectLocked: true,
      xLabel: "Z — 光轴 (mm)", yLabel: "Y (mm)",
      pngName: opts.pngName || "oda_layout_2d",
      csvName: "layout_rays.csv",
      csvText: () => ["ray,field,wave,point,z_mm,y_mm", ...rays.flatMap((r, i) =>
        (r.points || []).map(([y, z], j) => [i + 1, r.field, r.wave, j, z, y].join(",")))].join("\n"),
      onExpand: opts.onExpand,
      bounds, draw, hover, ariaLabel: opts.ariaLabel || "光学系统二维布局",
    };
    // set hoverWorld through wrapper
    const finalOpts = Object.assign({}, spec, {
      bounds,
      draw: (ctx, api, state) => {
        state.hoverWorld = core ? core.hoverWorld : null;
        draw(ctx, api, state);
      },
      hover: (world, px, py, api) => {
        const r = hover(world, px, py, api);
        if (core) core.hoverWorld = world;
        return r;
      },
      onClick: (world, px, py, api) => {
        const s = nearestSurface(px, py, api);
        selectedSurface = s || null;
        if (opts.onSelectSurface) opts.onSelectSurface(selectedSurface);
      },
    });
    core = new ViewCore(host, finalOpts);
    core.getSelectedSurface = () => selectedSurface;
    return core;
  };

  /* ================================================================== */
  /* Wavefront 2-D heat map with real IAR_DataGrid values               */
  /* ================================================================== */
  function colormap(t) {
    t = clamp(t, 0, 1);
    const stops = [
      [0.00, [24, 30, 86]], [0.22, [26, 94, 168]], [0.45, [38, 166, 180]],
      [0.62, [82, 190, 116]], [0.78, [228, 196, 64]], [0.91, [236, 120, 54]], [1.0, [176, 24, 40]],
    ];
    for (let i = 1; i < stops.length; i++) {
      if (t <= stops[i][0]) {
        const a = stops[i - 1], b = stops[i];
        const u = (t - a[0]) / (b[0] - a[0] || 1);
        return [Math.round(a[1][0] + (b[1][0] - a[1][0]) * u), Math.round(a[1][1] + (b[1][1] - a[1][1]) * u), Math.round(a[1][2] + (b[1][2] - a[1][2]) * u)];
      }
    }
    return stops[stops.length - 1][1];
  }
  ODAViz.colormap = colormap;

  ODAViz.createWavefront2D = function (host, grid, opts) {
    opts = opts || {};
    const values = grid && Array.isArray(grid.values) ? grid.values : null;
    const nx = values ? values.length : Number(grid && grid.Nx) || 0;
    const ny = values && values[0] ? values[0].length : Number(grid && grid.Ny) || 0;
    const dx = Number(grid && grid.Dx) || 0, dy = Number(grid && grid.Dy) || 0;
    const minX = Number(grid?.MinX ?? -1), minY = Number(grid?.MinY ?? -1);
    // pixel-center coordinates: MinX + i*Dx spans minX..minX+(nx-1)*Dx
    const x0 = minX - dx / 2, x1 = minX + (nx - 0.5) * dx;
    const y0 = minY - dy / 2, y1 = minY + (ny - 0.5) * dy;
    let vmin = Infinity, vmax = -Infinity;
    if (values) values.forEach((row) => row.forEach((v) => {
      if (isNum(v)) { if (v < vmin) vmin = v; if (v > vmax) vmax = v; }
    }));
    if (!isFinite(vmin)) { vmin = -1; vmax = 1; }
    if (opts.symmetric) {
      // Keep actual bounds; colour scale is shown in lambda.
    }
    if (grid && isNum(grid.min_value)) vmin = grid.min_value;
    if (grid && isNum(grid.max_value)) vmax = grid.max_value;
    if (vmax <= vmin) vmax = vmin + 1e-12;
    let off = null;
    if (values) {
      off = document.createElement("canvas");
      off.width = nx; off.height = ny;
      const ictx = off.getContext("2d");
      const img = ictx.createImageData(nx, ny);
      for (let i = 0; i < nx; i++) {
        for (let j = 0; j < ny; j++) {
          const v = values[i] && values[i][j];
          const row = ny - 1 - j;
          const idx = (row * nx + i) * 4;
          if (isNum(v)) {
            const c = colormap((v - vmin) / (vmax - vmin));
            img.data[idx] = c[0]; img.data[idx + 1] = c[1]; img.data[idx + 2] = c[2];
            img.data[idx + 3] = 255;
          } else {
            img.data[idx] = 0; img.data[idx + 1] = 0; img.data[idx + 2] = 0; img.data[idx + 3] = 0;
          }
        }
      }
      ictx.putImageData(img, 0, 0);
    }

    function draw(ctx, api, state) {
      const p = api.plot;
      ctx.save();
      // invalid background pattern
      ctx.fillStyle = css("--surface-base", "#1B1A18");
      ctx.fillRect(p.x, p.y, p.w, p.h);
      ctx.strokeStyle = "rgba(247,245,239,0.05)"; ctx.lineWidth = 1;
      for (let k = -p.h; k < p.w; k += 12) {
        ctx.beginPath(); ctx.moveTo(p.x + k, p.y); ctx.lineTo(p.x + k + p.h, p.y + p.h); ctx.stroke();
      }
      if (off) {
        const X0 = api.px(x0), X1 = api.px(x1);
        const Y1 = api.py(y0), Y0 = api.py(y1);
        ctx.imageSmoothingEnabled = true;
        ctx.drawImage(off, X0, Y0, X1 - X0, Y1 - Y0);
      }
      ctx.restore();
      // aperture reference circle r=1 if in view
      const cx = api.px(0), cy = api.py(0), rr = Math.abs(api.px(1) - cx);
      if ((minX <= -1 && x1 >= 1) || Math.abs(x0) < 1 && Math.abs(x1) < 1.1) {
        ctx.save();
        ctx.strokeStyle = "rgba(255,255,255,0.20)"; ctx.setLineDash([3, 4]); ctx.lineWidth = 1;
        ctx.beginPath();
        for (let k = 0; k <= 96; k++) {
          const a = k / 96 * Math.PI * 2;
          const px = api.px(Math.cos(a)), py = api.py(Math.sin(a));
          if (k === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
        }
        ctx.stroke(); ctx.restore();
      }
      // color bar (after clip -> draw on top of plot area edge)
      if (!opts.preview) {
        const bw = 12, bh = Math.min(170, p.h * 0.52);
        const bx = p.x + p.w - bw - 16, by = p.y + 16;
        const grad = ctx.createLinearGradient(0, by + bh, 0, by);
        for (let k = 0; k <= 10; k++) {
          const c = colormap(k / 10);
          grad.addColorStop(k / 10, `rgb(${c[0]},${c[1]},${c[2]})`);
        }
        ctx.save();
        ctx.fillStyle = grad; ctx.fillRect(bx, by, bw, bh);
        ctx.strokeStyle = "rgba(255,255,255,0.35)"; ctx.lineWidth = 1; ctx.strokeRect(bx + 0.5, by + 0.5, bw, bh);
        ctx.fillStyle = "#F2F4FA"; ctx.font = "10px ui-monospace, Consolas, monospace";
        ctx.textAlign = "right"; ctx.textBaseline = "middle";
        ctx.fillText(vmax.toFixed(4) + " λ", bx - 5, by + 5);
        ctx.fillText(vmin.toFixed(4) + " λ", bx - 5, by + bh - 5);
        ctx.textAlign = "center"; ctx.textBaseline = "bottom";
        ctx.fillText("波前差 / λ", bx + bw / 2, by - 5);
        ctx.restore();
      }
    }

    function hover(world, px, py, api) {
      if (!world.inside || !values) return null;
      const ix = Math.round((world.x - minX) / (dx || 1));
      const iy = Math.round((world.y - minY) / (dy || 1));
      if (ix < 0 || ix >= nx || iy < 0 || iy >= ny) {
        return { html: `<div class="vt-title">出瞳外侧</div><div class="vt-row"><span>X</span><b>${world.x.toFixed(4)}</b></div><div class="vt-row"><span>Y</span><b>${world.y.toFixed(4)}</b></div>`, markers: [] };
      }
      const v = values[ix] && values[ix][iy];
      const gx = minX + ix * dx, gy = minY + iy * dy;
      if (!isNum(v)) {
        return { html: `<div class="vt-title">无效区域（无光线）</div><div class="vt-row"><span>归一化瞳孔 X / Y</span><b>${gx.toFixed(3)} / ${gy.toFixed(3)}</b></div><div class="vt-row"><span>采样</span><b>[${ix}, ${iy}]</b></div>`, guideX: gx, guideY: gy, markers: [] };
      }
      return {
        html: `<div class="vt-title">波前采样 [${ix}, ${iy}]</div>
          <div class="vt-row"><span>归一化瞳孔 X</span><b>${gx.toFixed(4)}</b></div>
          <div class="vt-row"><span>归一化瞳孔 Y</span><b>${gy.toFixed(4)}</b></div>
          <div class="vt-row"><span>波前差</span><b>${v.toFixed(6)} λ</b></div>
          <div class="vt-row"><span>网格</span><b>${nx} × ${ny} · 有效 ${grid.valid_count || 0}</b></div>`,
        guideX: gx, guideY: gy, markers: [{ x: gx, y: gy, color: "#ffffff" }],
      };
    }

    function bounds() {
      return [Number.isFinite(x0) ? x0 : -1, Number.isFinite(x1) ? x1 : 1,
              Number.isFinite(y0) ? y0 : -1, Number.isFinite(y1) ? y1 : 1];
    }
    let csvText = () => {
      const lines = ["ix,iy,pupil_x,pupil_y,wavefront_waves"];
      for (let i = 0; i < nx; i++) for (let j = 0; j < ny; j++) {
        const v = values && values[i] && values[i][j];
        lines.push(`${i},${j},${(minX + i * dx).toFixed(6)},${(minY + j * dy).toFixed(6)},${isNum(v) ? v : ""}`);
      }
      return lines.join("\n");
    };
    const core = new ViewCore(host, {
      height: opts.height || 420, preview: !!opts.preview, padding: opts.padding || { l: 58, r: 22, t: 22, b: 46 },
      boundsPad: 0.015, aspectLocked: true,
      xLabel: "出瞳归一化 X", yLabel: "出瞳归一化 Y",
      pngName: "oda_wavefront_2d", csvText, csvName: "wavefront_grid.csv",
      onExpand: opts.onExpand,
      bounds, draw, hover, ariaLabel: "二维波前伪彩图",
    });
    return core;
  };

  /* ================================================================== */
  /* Wavefront 3-D surface (Canvas 2D painter, real grid)                */
  /* ================================================================== */
  ODAViz.createWavefront3D = function (host, grid, opts) {
    opts = opts || {};
    const values = grid && Array.isArray(grid.values) ? grid.values : null;
    const nx = values ? values.length : 0, ny = values && values[0] ? values[0].length : 0;
    const dx = Number(grid.Dx) || 1, dy = Number(grid.Dy) || 1;
    const minX = Number(grid?.MinX ?? -1), minY = Number(grid?.MinY ?? -1);
    let vmin = isNum(grid.min_value) ? grid.min_value : -1, vmax = isNum(grid.max_value) ? grid.max_value : 1;
    if (vmax <= vmin) vmax = vmin + 1e-12;
    const root = document.createElement("div");
    root.className = "viz-root";
    root.style.height = (opts.height || 420) + "px";
    const toolbar = document.createElement("div");
    toolbar.className = "viz-toolbar";
    const btnReset = document.createElement("button"); btnReset.className = "viz-btn"; btnReset.textContent = "重置视角";
    const btnPersp = document.createElement("button"); btnPersp.className = "viz-btn"; btnPersp.textContent = "透视 / 正交";
    const hint = document.createElement("span"); hint.className = "viz-hint"; hint.textContent = "拖拽旋转 · 滚轮缩放 · 双击重置";
    toolbar.append(btnReset, btnPersp, hint);
    const stage = document.createElement("div"); stage.className = "viz-stage";
    const canvas = document.createElement("canvas"); canvas.className = "viz-canvas";
    stage.appendChild(canvas); root.append(toolbar, stage); host.appendChild(root);
    const ctx = canvas.getContext("2d");
    let W = 600, H = 380, dpr = 1;
    let yaw = -0.7, pitch = 0.55, zoom = 1, ortho = false;
    let drag = null;
    const stride = Math.max(1, Math.ceil(Math.max(nx, ny) / 92));
    function reset() { yaw = -0.7; pitch = 0.55; zoom = 1; ortho = false; btnPersp.classList.remove("active"); render(); }
    btnReset.addEventListener("click", reset);
    btnPersp.addEventListener("click", () => { ortho = !ortho; btnPersp.classList.toggle("active", ortho); render(); });
    canvas.addEventListener("pointerdown", (e) => {
      canvas.setPointerCapture?.(e.pointerId);
      drag = { x: e.clientX, y: e.clientY, yaw, pitch };
      e.preventDefault();
    });
    canvas.addEventListener("pointermove", (e) => {
      if (!drag) return;
      yaw = drag.yaw + (e.clientX - drag.x) * 0.008;
      pitch = clamp(drag.pitch + (e.clientY - drag.y) * 0.008, 0.08, 1.45);
      render();
    });
    canvas.addEventListener("pointerup", () => { drag = null; });
    canvas.addEventListener("pointercancel", () => { drag = null; });
    canvas.addEventListener("wheel", (e) => { e.preventDefault(); zoom = clamp(zoom * Math.exp(-e.deltaY * 0.001), 0.45, 3.5); render(); }, { passive: false });
    canvas.addEventListener("dblclick", reset);

    let ro = null;
    function resize() {
      const r = stage.getBoundingClientRect();
      W = Math.max(180, Math.round(r.width || host.clientWidth || 600));
      H = Math.max(150, Math.round(r.height || parseInt(root.style.height, 10) || 380));
      dpr = Math.min(2.5, window.devicePixelRatio || 1);
      canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
      canvas.style.width = W + "px"; canvas.style.height = H + "px";
      render();
    }
    function render() {
      if (!ctx || !W || !H) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, W, H);
      ctx.fillStyle = css("--surface-paper", "#202227"); ctx.fillRect(0, 0, W, H);
      if (!values) {
        ctx.fillStyle = css("--muted", "#aaa"); ctx.font = "13px sans-serif";
        ctx.textAlign = "center"; ctx.fillText("波前网格数据不可用", W / 2, H / 2);
        return;
      }
      const cy = Math.cos(yaw), sy = Math.sin(yaw), cp = Math.cos(pitch), sp = Math.sin(pitch);
      // project normalized grid x,y in [-1,1], z normalized to 0..0.55 for visibility
      const zScale = 0.55;
      function proj(gx, gy, gz) {
        const x = gx * cy - gy * sy;
        const y = gx * sy + gy * cy;
        const up = gz * cp + y * sp;
        const depth = y * cp - gz * sp;
        const scale = Math.min(W * 0.39, H * 0.42) * zoom / (ortho ? 1 : 1 + depth * 0.16);
        return { x: W * 0.5 + x * scale, y: H * 0.50 - up * scale, z: depth };
      }
      // collect quads (downsampled)
      const quads = [];
      const halfSpan = ((nx - 1) * dx) / 2;
      for (let i = 0; i < nx - stride; i += stride) {
        for (let j = 0; j < ny - stride; j += stride) {
          const vals = [values[i][j], values[i + stride][j], values[i + stride][j + stride], values[i][j + stride]];
          if (!vals.every(isNum)) continue;
          const gx = [i, i + stride, i + stride, i].map((ii) => ((minX + ii * dx)) / (halfSpan || 1) * 0.92);
          const gy = [j, j, j + stride, j + stride].map((jj) => ((minY + jj * dy)) / (halfSpan || 1) * 0.92);
          const nv = vals.map((v) => (v - vmin) / (vmax - vmin));
          const pts = gx.map((x, k) => proj(x, gy[k], (nv[k] - 0.5) * zScale));
          const zAvg = pts.reduce((a, p) => a + p.z, 0) / 4;
          const c = colormap((nv[0] + nv[1] + nv[2] + nv[3]) / 4);
          quads.push({ pts, z: zAvg, c, minv: Math.min(...vals) });
        }
      }
      quads.sort((a, b) => b.z - a.z);
      // axes box
      const baseAxis = [
        [proj(-1, -1, -0.5 * zScale), proj(1, -1, -0.5 * zScale)],
        [proj(-1, -1, -0.5 * zScale), proj(-1, 1, -0.5 * zScale)],
        [proj(-1, -1, -0.5 * zScale), proj(-1, -1, 0.5 * zScale)],
      ];
      ctx.save();
      ctx.strokeStyle = "rgba(150,160,180,0.35)"; ctx.lineWidth = 1;
      baseAxis.forEach(([a, b]) => { ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke(); });
      ctx.restore();
      quads.forEach((q) => {
        ctx.beginPath();
        ctx.moveTo(q.pts[0].x, q.pts[0].y);
        for (let k = 1; k < 4; k++) ctx.lineTo(q.pts[k].x, q.pts[k].y);
        ctx.closePath();
        const shade = 0.72 + 0.28 * clamp((q.pts[0].y - H * 0.2) / (H * 0.6), 0, 1);
        ctx.fillStyle = `rgb(${Math.round(q.c[0] * shade)},${Math.round(q.c[1] * shade)},${Math.round(q.c[2] * shade)})`;
        ctx.fill();
        ctx.strokeStyle = "rgba(0,0,0,0.16)"; ctx.lineWidth = 0.5; ctx.stroke();
      });
      // labels
      ctx.save();
      ctx.fillStyle = css("--ink", "#E8ECF8"); ctx.font = "11px ui-monospace, Consolas, monospace";
      ctx.textAlign = "left"; ctx.textBaseline = "middle";
      const maxP = proj(-1, -1, 0.5 * zScale), minP = proj(-1, -1, -0.5 * zScale);
      ctx.fillText(`${vmax.toFixed(5)} λ`, maxP.x + 10, maxP.y);
      ctx.fillText(`${vmin.toFixed(5)} λ`, minP.x + 10, minP.y);
      ctx.fillStyle = css("--muted", "#aaa"); ctx.font = "11px sans-serif";
      ctx.fillText(`真实波前网格 ${nx}×${ny} · 有效 ${grid.valid_count || 0} 点 · 高度显示放大`, 12, H - 12);
      ctx.restore();
    }
    if (window.ResizeObserver) { ro = new ResizeObserver(resize); ro.observe(stage); }
    ODAViz.register({ _root: root, render, destroy: () => { try { ro && ro.disconnect(); } catch (e) {} root.remove(); } });
    resize();
    return { root, reset, render };
  };

  /* ================================================================== */
  /* Independent expanded view overlay                                   */
  /* ================================================================== */
  ODAViz.openModal = function (title, subtitle, build) {
    const overlay = document.createElement("div");
    overlay.className = "viz-modal-overlay";
    overlay.innerHTML = `<div class="viz-modal" role="dialog" aria-modal="true">
      <div class="viz-modal-head">
        <div><div class="viz-modal-title">${escapeHtml(title || "")}</div>
        <div class="viz-modal-sub">${escapeHtml(subtitle || "")}</div></div>
        <button type="button" class="viz-modal-close" aria-label="关闭独立视图">×</button>
      </div>
      <div class="viz-modal-body"></div>
    </div>`;
    const previousFocus = document.activeElement;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    document.body.appendChild(overlay);
    overlay.querySelector(".viz-modal-close").focus();
    const body = overlay.querySelector(".viz-modal-body");
    const close = () => {
      try { ODAViz.destroyWithin(overlay); } catch (e) {}
      try { overlay.remove(); } catch (e) {}
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = previousOverflow;
      previousFocus?.focus({ preventScroll: true });
      ODAViz.hideTip();
    };
    const onKey = (e) => { if (e.key === "Escape") close(); };
    document.addEventListener("keydown", onKey);
    overlay.querySelector(".viz-modal-close").addEventListener("click", close);
    overlay.addEventListener("pointerdown", (e) => { if (e.target === overlay) close(); });
    try { build(body, close); } catch (e) {
      body.innerHTML = `<div class="empty-block"><div class="empty-title">独立视图初始化失败</div><div class="empty-text">${escapeHtml(String(e && e.message || e))}</div></div>`;
    }
    return { overlay, body, close };
  };

  ODAViz.Chart2D = ViewCore;
  window.ODAViz = ODAViz;
})();
