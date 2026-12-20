/*
 * ODA interactive 3-D optical structure viewer (WebGL, no external deps).
 * Scene geometry comes from layout3d.json + real ZOS-API ray paths stored in
 * the version payload; nothing is a static export image.
 */
(function () {
  "use strict";
  const V = window.ODAViz || {};
  V.escape = V.escape || function (s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    }[c]));
  };
  const esc = V.escape;
  const PAL = ["#9AA6F2", "#D98270", "#8FB59A", "#D2A45E", "#9AA6B2", "#C98FA8"];

  /* ---------------- small matrix library (column-major) ------------- */
  function mat4Mul(a, b) {
    const o = new Float32Array(16);
    for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) {
      o[c * 4 + r] = a[0 * 4 + r] * b[c * 4 + 0] + a[1 * 4 + r] * b[c * 4 + 1] +
                     a[2 * 4 + r] * b[c * 4 + 2] + a[3 * 4 + r] * b[c * 4 + 3];
    }
    return o;
  }
  function mat4Perspective(fovy, aspect, near, far) {
    const f = 1 / Math.tan(fovy / 2), nf = 1 / (near - far);
    return new Float32Array([f / aspect, 0, 0, 0, 0, f, 0, 0, 0, 0, (far + near) * nf, -1, 0, 0, 2 * far * near * nf, 0]);
  }
  function mat4Ortho(l, r, b, t, n, f) {
    return new Float32Array([
      2 / (r - l), 0, 0, 0, 0, 2 / (t - b), 0, 0, 0, 0, -2 / (f - n), 0,
      -(r + l) / (r - l), -(t + b) / (t - b), -(f + n) / (f - n), 1,
    ]);
  }
  function sub(a, b) { return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]; }
  function add(a, b) { return [a[0] + b[0], a[1] + b[1], a[2] + b[2]]; }
  function scale(a, k) { return [a[0] * k, a[1] * k, a[2] * k]; }
  function dot(a, b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }
  function cross(a, b) { return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]; }
  function norm(a) { const l = Math.hypot(a[0], a[1], a[2]) || 1; return [a[0] / l, a[1] / l, a[2] / l]; }
  function mat4LookAt(eye, target, up) {
    const f = norm(sub(target, eye));
    let s = cross(f, up);
    if (Math.hypot(s[0], s[1], s[2]) < 1e-6) s = cross(f, [0, 0, 1]);
    s = norm(s);
    const u = cross(s, f);
    return new Float32Array([
      s[0], u[0], -f[0], 0,
      s[1], u[1], -f[1], 0,
      s[2], u[2], -f[2], 0,
      -dot(s, eye), -dot(u, eye), dot(f, eye), 1,
    ]);
  }

  // model Zemax global (x,y,z=optical axis, mm) -> viewer world (z, y, -x), preserving handedness
  function W(p) { return [Number(p[2]) || 0, Number(p[1]) || 0, -Number(p[0]) || 0]; }

  function vec4Color(hex, alpha) {
    hex = String(hex || "#9AA6F2").replace("#", "");
    if (hex.length === 3) hex = hex.split("").map((c) => c + c).join("");
    const r = parseInt(hex.slice(0, 2), 16) / 255, g = parseInt(hex.slice(2, 4), 16) / 255, b = parseInt(hex.slice(4, 6), 16) / 255;
    return [r, g, b, alpha == null ? 1 : alpha];
  }
  function materialColor(mat) {
    const key = String(mat || "").toUpperCase();
    if (key.includes("ZF") || key.includes("F2") || key.includes("F5")) return [0.86, 0.59, 0.38];
    if (key.includes("ZK") || key.includes("K9")) return [0.45, 0.68, 0.86];
    if (key.includes("ZLAF") || key.includes("LAF")) return [0.62, 0.55, 0.88];
    if (key.includes("ZBAF") || key.includes("BAF")) return [0.45, 0.78, 0.72];
    return [0.58, 0.67, 0.88];
  }

  /* ---------------- WebGL helpers ----------------------------------- */
  function compile(gl, type, src) {
    const sh = gl.createShader(type);
    gl.shaderSource(sh, src); gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(sh) || "shader compile failed");
    return sh;
  }
  function program(gl, vs, fs) {
    const p = gl.createProgram();
    for (const sh of [compile(gl, gl.VERTEX_SHADER, vs), compile(gl, gl.FRAGMENT_SHADER, fs)]) {
      gl.attachShader(p, sh);
      gl.deleteShader(sh);
    }
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p) || "program link failed");
    return p;
  }
  const MESH_VS = `
    attribute vec3 aPos; attribute vec3 aNormal; attribute vec4 aColor;
    uniform mat4 uMVP; varying vec4 vColor; varying float vShade;
    void main() {
      vec4 wp = vec4(aPos, 1.0);
      gl_Position = uMVP * wp; vColor = aColor;
      vec3 n = normalize(aNormal);
      vShade = 0.52 + 0.48 * abs(dot(n, normalize(vec3(0.35, 0.85, 0.45))));
    }`;
  const MESH_FS = `
    precision mediump float; varying vec4 vColor; varying float vShade;
    void main() { gl_FragColor = vec4(vColor.rgb * vShade, vColor.a); }`;
  const LINE_VS = `
    attribute vec3 aPos; attribute vec4 aColor; uniform mat4 uMVP; varying vec4 vColor;
    void main() { gl_Position = uMVP * vec4(aPos, 1.0); vColor = aColor; }`;
  const LINE_FS = `
    precision mediump float; varying vec4 vColor;
    void main() { gl_FragColor = vColor; }`;

  /* ---------------- scene mesh builders ----------------------------- */
  function surfaceTriangles(rings, out, col) {
    if (!rings || rings.length < 2) return;
    const push = (a, b, c) => {
      const n = norm(cross(sub(b, a), sub(c, a)));
      [a, b, c].forEach((p) => {
        out.pos.push(p[0], p[1], p[2]);
        out.nor.push(n[0], n[1], n[2]);
        out.col.push(col[0], col[1], col[2], col[3]);
      });
    };
    const p0 = rings[0] && rings[0][0];
    if (p0 && rings[1] && rings[1].length) {
      const r1 = rings[1];
      for (let k = 0; k < r1.length; k++) push(p0, r1[k], r1[(k + 1) % r1.length]);
    }
    for (let r = 1; r < rings.length - 1; r++) {
      const a = rings[r], b = rings[r + 1];
      if (!a || !b || !a.length || !b.length) continue;
      const n = Math.min(a.length, b.length);
      for (let k = 0; k < n; k++) {
        const k2 = (k + 1) % n;
        push(a[k], a[k2], b[k2]);
        push(a[k], b[k2], b[k]);
      }
    }
  }
  function buildSolidMesh(solid) {
    const col = materialColor(solid.material).concat([0.19]);
    const front = (solid.front && solid.front.rings || []).map((ring) => (ring || []).map(W));
    const rear = (solid.rear && solid.rear.rings || []).map((ring) => (ring || []).map(W));
    const out = { pos: [], nor: [], col: [] };
    surfaceTriangles(front, out, col);
    surfaceTriangles(rear, out, col);
    // rim
    if (front.length && rear.length && front[front.length - 1] && rear[rear.length - 1]) {
      const a = front[front.length - 1], b = rear[rear.length - 1];
      const n = Math.min(a.length, b.length);
      for (let k = 0; k < n; k++) {
        const k2 = (k + 1) % n;
        const tri = (p, q, r) => {
          const nr = norm(cross(sub(q, p), sub(r, p)));
          [p, q, r].forEach((v) => { out.pos.push(v[0], v[1], v[2]); out.nor.push(nr[0], nr[1], nr[2]); out.col.push(col[0], col[1], col[2], col[3]); });
        };
        tri(a[k], a[k2], b[k2]); tri(a[k], b[k2], b[k]);
      }
    }
    return out;
  }
  function addLineSeg(outPos, outCol, a, b, col) {
    outPos.push(a[0], a[1], a[2], b[0], b[1], b[2]);
    outCol.push(col[0], col[1], col[2], col[3], col[0], col[1], col[2], col[3]);
  }
  function addPolyline(out, pts, col, closed) {
    for (let i = 0; i < pts.length - 1; i++) addLineSeg(out.pos, out.col, pts[i], pts[i + 1], col);
    if (closed && pts.length > 2) addLineSeg(out.pos, out.col, pts[pts.length - 1], pts[0], col);
  }
  function diskMesh(centerW, radius, col, seg) {
    const pos = [], nor = [], colors = [], linePos = [], lineCol = [];
    const n = seg || 48;
    const ring = [];
    for (let k = 0; k < n; k++) {
      const a = k / n * Math.PI * 2;
      ring.push([centerW[0], centerW[1] + Math.sin(a) * radius, centerW[2] + Math.cos(a) * radius]);
    }
    for (let k = 0; k < n; k++) {
      const p = ring[k], q = ring[(k + 1) % n];
      pos.push(centerW[0], centerW[1], centerW[2], p[0], p[1], p[2], q[0], q[1], q[2]);
      for (let m = 0; m < 3; m++) { nor.push(1, 0, 0); colors.push(col[0], col[1], col[2], col[3]); }
    }
    addPolyline({ pos: linePos, col: lineCol }, ring, [col[0], col[1], col[2], 0.9], true);
    return { mesh: { pos, nor, col: colors }, line: { pos: linePos, col: lineCol } };
  }

  /* ---------------- main viewer ------------------------------------- */
  V.createThreeViewer = function (host, v, opts) {
    opts = opts || {};
    const scene = (v && v.view3d) || {};
    const root = document.createElement("div");
    root.className = "v3d-root" + (opts.preview ? " v3d-preview" : "");
    root.style.height = (opts.height || 480) + "px";
    const surfaces = (scene.surfaces || []).filter((s) => s.index !== 0);
    const waves = v.system?.wavelengths || [];
    const primaryIndex = Math.max(0, waves.findIndex((w) => w.primary));
    const primaryWave = Number(waves[primaryIndex]?.index) || primaryIndex + 1;
    const primaryNm = waves[primaryIndex]?.nm;
    let destroyed = false;
    if (!scene.solids || !scene.solids.length) {
      root.innerHTML = `<div class="empty-block" style="margin:16px"><div class="empty-title">缺少真实三维结构数据</div><div class="empty-text">当前版本没有 layout3d.json 的曲面与光线重建数据。请重新执行真实 Zemax 采集。</div></div>`;
      host.appendChild(root);
      return { destroy() { root.remove(); } };
    }
    // --- toolbar ---
    const bar = document.createElement("div");
    bar.className = "v3d-toolbar";
    bar.innerHTML = `
      <div class="v3d-group" role="group" aria-label="标准观察方向">
        <button type="button" class="viz-btn" data-view="iso">等轴</button>
        <button type="button" class="viz-btn" data-view="axial">轴向</button>
        <button type="button" class="viz-btn" data-view="side">侧视</button>
        <button type="button" class="viz-btn" data-view="top">俯视</button>
      </div>
      <div class="v3d-group">
        <button type="button" class="viz-btn" data-act="proj">透视</button>
        <button type="button" class="viz-btn" data-act="focus-lens">聚焦镜组</button>
        <button type="button" class="viz-btn" data-act="fit">适应全部</button>
        <button type="button" class="viz-btn" data-act="reset">重置视角</button>
        ${opts.onExpand ? `<button type="button" class="viz-btn" data-act="expand">独立放大</button>` : ""}
      </div>
      <div class="v3d-group v3d-toggles">
        <label><input type="checkbox" data-toggle="rays" checked> 光线</label>
        <label><input type="checkbox" data-toggle="surfaces" checked> 透镜面</label>
        <label><input type="checkbox" data-toggle="planes" checked> 光阑/像面</label>
        <label><input type="checkbox" data-toggle="labels" checked> 标注</label>
        <select class="v3d-select" data-wave-mode title="光线波长">
          <option value="primary">主波长${primaryNm > 0 ? ` ${Number(primaryNm).toFixed(2)} nm` : ""}</option>
          <option value="all">全部波长</option>
        </select>
      </div>`;
    const stage = document.createElement("div");
    stage.className = "v3d-stage";
    const canvas = document.createElement("canvas");
    canvas.className = "v3d-canvas";
    canvas.setAttribute("aria-label", opts.ariaLabel || "交互式三维光学结构");
    const labelsEl = document.createElement("div");
    labelsEl.className = "v3d-labels";
    const hintEl = document.createElement("div");
    hintEl.className = "v3d-hint";
    hintEl.textContent = "左键拖拽旋转 · 右键/Shift 拖拽平移 · 滚轮缩放 · 点击面查看参数 · 双击聚焦";
    const infoEl = document.createElement("div");
    infoEl.className = "v3d-info";
    infoEl.hidden = true;
    const legendEl = document.createElement("div");
    legendEl.className = "v3d-legend";
    stage.append(canvas, labelsEl, hintEl, infoEl, legendEl);
    root.append(bar, stage);
    host.appendChild(root);

    // legend: field labels & stop/glass notes
    const fieldsInfo = (v.system && v.system.fields) || [];
    function fieldText(idx) {
      const f = fieldsInfo[idx - 1];
      if (!f) return `视场 ${idx}`;
      const ty = String(f.type || v.system.field_type || "Field");
      const val = Number(f.y);
      if (/Angle/i.test(ty)) return `视场 ${val.toFixed(2)}°`;
      if (/Height/i.test(ty)) return `${v.field_axis?.label || (/image/i.test(ty) ? "像高" : "物高")} ${val.toFixed(2)} mm`;
      return `视场 ${val.toFixed(2)}`;
    }
    legendEl.innerHTML = fieldsInfo.map((f, i) => `<span class="v3d-lg"><i style="background:${PAL[i % PAL.length]}"></i>${esc(fieldText(i + 1))}</span>`).join("") +
      `<span class="v3d-lg"><i class="stop"></i>STOP</span><span class="v3d-lg"><i class="img"></i>IMAGE</span>`;

    const gl = canvas.getContext("webgl", { antialias: true, alpha: false, preserveDrawingBuffer: true }) ||
               canvas.getContext("experimental-webgl");
    if (!gl) {
      stage.innerHTML = `<div class="empty-block"><div class="empty-title">WebGL 不可用</div><div class="empty-text">当前图形环境无法创建 WebGL 画布，可切换至“2D 截面”查看同一真实二维布局。</div></div>`;
      return { root, destroy() { root.remove(); }, reset() {} };
    }
    let meshProg, lineProg;
    try {
      meshProg = program(gl, MESH_VS, MESH_FS);
      lineProg = program(gl, LINE_VS, LINE_FS);
    } catch (err) {
      stage.innerHTML = `<div class="empty-block"><div class="empty-title">WebGL 初始化失败</div><div class="empty-text">${esc(String(err))}</div></div>`;
      return { root, destroy() { root.remove(); }, reset() {} };
    }
    const meshLoc = { pos: gl.getAttribLocation(meshProg, "aPos"), nor: gl.getAttribLocation(meshProg, "aNormal"), col: gl.getAttribLocation(meshProg, "aColor"), mvp: gl.getUniformLocation(meshProg, "uMVP") };
    const lineLoc = { pos: gl.getAttribLocation(lineProg, "aPos"), col: gl.getAttribLocation(lineProg, "aColor"), mvp: gl.getUniformLocation(lineProg, "uMVP") };

    const buffers = [];
    function makeBuffer(data) {
      const buffer = gl.createBuffer();
      buffers.push(buffer);
      gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(data), gl.STATIC_DRAW);
      return buffer;
    }

    // --- upload meshes ---
    const solidMeshes = (scene.solids || []).map((sol) => {
      const m = buildSolidMesh(sol);
      if (!m.pos.length) return null;
      return { first: sol.first_surface, last: sol.last_surface, material: sol.material,
               pos: makeBuffer(m.pos), nor: makeBuffer(m.nor), col: makeBuffer(m.col), count: m.pos.length / 3 };
    }).filter(Boolean);

    // surface outlines
    const surfLines = { pos: [], col: [] };
    const outlines = new Map();
    const highlights = new Map();
    // stronger solid outlines
    const solidLines = { pos: [], col: [] };
    (scene.solids || []).forEach((sol) => {
      const col = materialColor(sol.material);
      const lineCol = [Math.min(1, col[0] + 0.25), Math.min(1, col[1] + 0.25), Math.min(1, col[2] + 0.25), 0.9];
      ["front", "rear"].forEach((side) => {
        (sol[side]?.rings || []).slice(-1).forEach((ring) => {
          if (!ring || ring.length < 2) return;
          addPolyline(solidLines, ring.map(W), lineCol, true);
        });
      });
    });
    surfaces.forEach((s) => {
      const rings = (s.rings || []).map((ring) => ring.map(W));
      if (s.index === scene.image_surface?.index || s.is_stop) {
        const radius = s.semi_diameter;
        const center = W(s.center);
        if (radius > 0 && rings.length < 2) {
          rings.push([center], Array.from({ length: 48 }, (_, i) => {
            const a = 2 * Math.PI * i / 48;
            return [center[0], center[1] + Math.sin(a) * radius, center[2] + Math.cos(a) * radius];
          }));
        }
      }
      if (rings.length < 2) return;
      outlines.set(s.index, rings);
      const outline = { pos: [], col: [] };
      rings.forEach((ring, i) => {
        if (ring.length < 2) return;
        if (!s.is_stop && s.index !== scene.image_surface?.index && (i % 3 === 0 || i === rings.length - 1))
          addPolyline(surfLines, ring, [0.55, 0.68, 0.90, 0.28], true);
        addPolyline(outline, ring, [1, 0.80, 0.44, 0.92], true);
      });
      highlights.set(s.index, { pos: makeBuffer(outline.pos), col: makeBuffer(outline.col), count: outline.pos.length / 3 });
    });
    const surfLineBuf = { pos: makeBuffer(surfLines.pos), col: makeBuffer(surfLines.col), count: surfLines.pos.length / 3 };
    const solidLineBuf = { pos: makeBuffer(solidLines.pos), col: makeBuffer(solidLines.col), count: solidLines.pos.length / 3 };

    // rays -> primary wave VBO + all waves VBO
    function rayBatch(mode) {
      const pos = [], col = [];
      (scene.rays || []).forEach((group) => {
        if (mode === "primary" && Number(group.wave) !== primaryWave) return;
        const c = vec4Color(PAL[((Number(group.field) - 1) % PAL.length + PAL.length) % PAL.length], mode === "primary" ? 0.72 : 0.32);
        (group.rays || []).forEach((ray) => {
          if (ray.valid === false) return;
          const pts = (ray.points || []).map(W);
          for (let i = 0; i < pts.length - 1; i++) addLineSeg(pos, col, pts[i], pts[i + 1], c);
        });
      });
      return { pos: makeBuffer(pos), col: makeBuffer(col), count: pos.length / 3 };
    }
    const rayPrimary = rayBatch("primary"), rayAll = rayBatch("all");

    const stopS = scene.stop_surface, imgS = scene.image_surface;
    const plane = (surface, color) => surface?.semi_diameter > 0
      ? diskMesh(W(surface.center || [0, 0, surface.z]), surface.semi_diameter, color) : null;
    const stopObj = plane(stopS, [0.95, 0.76, 0.38, 0.14]);
    const imgObj = plane(imgS, [0.75, 0.85, 1.0, 0.12]);
    function uploadDisk(obj) {
      if (!obj) return null;
      return { mesh: { pos: makeBuffer(obj.mesh.pos), nor: makeBuffer(obj.mesh.nor), col: makeBuffer(obj.mesh.col), count: obj.mesh.pos.length / 3 },
               line: { pos: makeBuffer(obj.line.pos), col: makeBuffer(obj.line.col), count: obj.line.pos.length / 3 } };
    }
    const stopGpu = uploadDisk(stopObj), imgGpu = uploadDisk(imgObj);

    // optical axis
    const b = scene.bounds || {};
    const zmin = b.z?.[0] ?? -10, zmax = b.z?.[1] ?? 20;
    const axis = { pos: [], col: [] };
    addLineSeg(axis.pos, axis.col, [zmin, 0, 0], [zmax, 0, 0], [0.55, 0.6, 0.7, 0.5]);
    const axisBuf = { pos: makeBuffer(axis.pos), col: makeBuffer(axis.col), count: axis.pos.length / 3 };

    // --- scene bounds & camera ---
    function boundsFrom(includeRays) {
      let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity, z0 = Infinity, z1 = -Infinity;
      const add = (w) => {
        if (!isFinite(w[0]) || !isFinite(w[1]) || !isFinite(w[2])) return;
        if (Math.abs(w[0]) > 1e6 || Math.abs(w[1]) > 1e6 || Math.abs(w[2]) > 1e6) return;
        x0 = Math.min(x0, w[0]); x1 = Math.max(x1, w[0]);
        y0 = Math.min(y0, w[1]); y1 = Math.max(y1, w[1]);
        z0 = Math.min(z0, w[2]); z1 = Math.max(z1, w[2]);
      };
      (scene.solids || []).forEach((sol) => ["front", "rear"].forEach((side) => ((sol[side] && sol[side].rings) || []).forEach((ring) => (ring || []).forEach((p) => add(W(p))))));
      surfaces.forEach((s) => (s.rings || []).forEach((ring) => (ring || []).forEach((p) => add(W(p)))));
      [stopS, imgS].forEach((plane) => {
        if (!plane?.center) return;
        const [x, y, z] = W(plane.center), r = plane.semi_diameter || 0;
        add([x, y - r, z - r]); add([x, y + r, z + r]);
      });
      if (includeRays) (scene.rays || []).forEach((g) => (g.rays || []).forEach((r) => (r.points || []).forEach((p) => add(W(p)))));
      if (!isFinite(x0)) { x0 = -5; x1 = 15; y0 = -3; y1 = 3; z0 = -3; z1 = 3; }
      return { min: [x0, y0, z0], max: [x1, y1, z1], center: [(x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2], diag: Math.hypot(x1 - x0, y1 - y0, z1 - z0) };
    }
    const allBounds = boundsFrom(true);
    const lensBounds = boundsFrom(false);
    const fov = 32 * Math.PI / 180;
    const cam = {
      target: [0, 0, 0], yaw: 0.72, pitch: 0.36, dist: 100, ortho: false,
      selected: null, hover: null,
      show: { rays: true, surfaces: true, planes: true, labels: true }, waveMode: "primary",
    };
    function applyFit(box, keepAngles) {
      cam.fitBox = box;
      cam.target = box.center.slice();
      if (!keepAngles) {
        cam.yaw = 0.48; cam.pitch = 0.32; cam.ortho = false;
        const proj = bar.querySelector('[data-act="proj"]');
        proj.textContent = "透视";
        proj.classList.remove("active");
      }
      // Fit every corner in camera coordinates, allowing more horizontal
      // space in widescreen windows without clipping in the axial view.
      const { right, up, f } = cameraMats();
      const scaleY = Math.tan(fov / 2);
      const scaleX = scaleY * (stage.clientWidth || 800) / (stage.clientHeight || 480);
      let distance = 0.01;
      for (let mask = 0; mask < 8; mask++) {
        const corner = box.min.map((x, i) => mask & (1 << i) ? box.max[i] : x);
        const d = sub(corner, box.center);
        const required = Math.max(Math.abs(dot(d, right)) / scaleX, Math.abs(dot(d, up)) / scaleY);
        distance = Math.max(distance, required * 1.17 - (cam.ortho ? 0 : dot(d, f)));
      }
      cam.dist = distance;
    }
    function cameraMats() {
      const cp = Math.cos(cam.pitch), sp = Math.sin(cam.pitch), cy = Math.cos(cam.yaw), sy = Math.sin(cam.yaw);
      const dir = [cp * sy, sp, cp * cy]; // target -> camera
      const eye = add(cam.target, scale(dir, cam.dist));
      const view = mat4LookAt(eye, cam.target, [0, 1, 0]);
      const Wc = stage.clientWidth || 800, Hc = stage.clientHeight || 480, aspect = Math.max(0.1, Wc / Math.max(1, Hc));
      let proj;
      const near = Math.max(0.00001, cam.dist * 0.005), far = cam.dist * 30 + allBounds.diag;
      if (cam.ortho) {
        const halfH = cam.dist * Math.tan(fov / 2);
        proj = mat4Ortho(-halfH * aspect, halfH * aspect, -halfH, halfH, -far, far);
      } else {
        proj = mat4Perspective(fov, aspect, near, far);
      }
      const mvp = mat4Mul(proj, view);
      const f = norm(sub(cam.target, eye));
      const right = norm(cross(f, [0, 1, 0]));
      const up = cross(right, f);
      return { eye, view, proj, mvp, right, up, f };
    }
    function project(mvp, p, Wc, Hc) {
      const x = mvp[0] * p[0] + mvp[4] * p[1] + mvp[8] * p[2] + mvp[12];
      const y = mvp[1] * p[0] + mvp[5] * p[1] + mvp[9] * p[2] + mvp[13];
      const z = mvp[2] * p[0] + mvp[6] * p[1] + mvp[10] * p[2] + mvp[14];
      const w = mvp[3] * p[0] + mvp[7] * p[1] + mvp[11] * p[2] + mvp[15];
      if (w <= 1e-6 || Math.abs(z) > w) return { x: NaN, y: NaN, z: NaN, behind: true };
      return { x: (x / w * 0.5 + 0.5) * Wc, y: (1 - (y / w * 0.5 + 0.5)) * Hc, z: z / w, w };
    }

    // surface labels DOM
    const labelEls = new Map();
    surfaces.forEach((s) => {
      if (!s.is_stop && s.index !== 0 && s.index !== (imgS && imgS.index)) {
        if (!(Number(s.semi_diameter) > 0)) return;
      }
      const el = document.createElement("span");
      el.className = "v3d-label";
      el.dataset.surf = String(s.index);
      el.textContent = s.is_stop ? `STOP S${s.index}` : (imgS && s.index === imgS.index ? "IMAGE" : `S${s.index}`);
      if (s.is_stop) el.classList.add("stop");
      if (imgS && s.index === imgS.index) el.classList.add("image");
      labelsEl.appendChild(el);
      labelEls.set(s.index, el);
    });

    // --- resize ---
    let Wc = 800, Hc = 480, dpr = 1, ro = null;
    function resize() {
      if (destroyed) return;
      const r = stage.getBoundingClientRect();
      Wc = Math.max(200, Math.round(r.width || host.clientWidth || 800));
      Hc = Math.max(160, Math.round(r.height || parseInt(root.style.height, 10) || 480));
      dpr = Math.min(2, window.devicePixelRatio || 1);
      canvas.width = Math.round(Wc * dpr); canvas.height = Math.round(Hc * dpr);
      canvas.style.width = Wc + "px"; canvas.style.height = Hc + "px";
      if (cam.fitBox) applyFit(cam.fitBox, true);
      render();
    }

    // --- picking cache ---
    const enabled = (s) => (s.is_stop || s.index === imgS?.index) ? cam.show.planes : cam.show.surfaces;
    let pickSegments = [];
    let lastMats = null;
    function buildPickPoints(mvp) {
      pickSegments = [];
      surfaces.forEach((s) => {
        if (!enabled(s)) return;
        const add = (a, b) => {
          if (!a.behind && !b.behind) pickSegments.push({ a, b, s });
        };
        const rings = outlines.get(s.index) || [];
        let previous;
        for (const ring of rings) {
          const points = ring.map((p) => project(mvp, p, Wc, Hc));
          points.forEach((a, i) => {
            add(a, points[(i + 1) % points.length]);
            if (previous?.length) add(a, previous[i % previous.length]);
          });
          previous = points;
        }
      });
    }
    function pickSurface(px, py) {
      let best = null, bd = 10 * 10, depth = Infinity;
      for (const {a, b, s} of pickSegments) {
        if (px < Math.min(a.x, b.x) - 10 || px > Math.max(a.x, b.x) + 10 ||
            py < Math.min(a.y, b.y) - 10 || py > Math.max(a.y, b.y) + 10) continue;
        const dx = b.x - a.x, dy = b.y - a.y;
        const t = Math.min(1, Math.max(0, ((px - a.x) * dx + (py - a.y) * dy) / (dx * dx + dy * dy || 1)));
        const d = (a.x + t * dx - px) ** 2 + (a.y + t * dy - py) ** 2;
        const z = a.z + t * (b.z - a.z);
        if (d < bd - 0.01 || (Math.abs(d - bd) <= 0.01 && z < depth)) {
          best = s; bd = d; depth = z;
        }
      }
      return best;
    }
    function surfInfoHTML(s) {
      const r = Number(s.radius);
      const radius = s.radius == null || !isFinite(r) || Math.abs(r) > 1e9 ? "∞" : `${r.toFixed(4)} mm`;
      return `<div class="v3d-info-head"><b>S${s.index}${s.is_stop ? " · STOP" : ""}${imgS && s.index === imgS.index ? " · IMAGE" : ""}</b>
        <button type="button" class="v3d-info-close" aria-label="关闭">×</button></div>
        <div class="v3d-info-grid">
          <span>面型</span><b>${esc(s.type || "—")}${s.approximate ? "（近似）" : ""}</b>
          <span>曲率半径 R</span><b>${radius}</b>
          <span>厚度 T</span><b>${s.thickness == null ? "—" : Number(s.thickness).toFixed(4) + " mm"}</b>
          <span>材料</span><b>${esc(s.material || "air")}</b>
          <span>半口径${s.estimated_aperture ? "（估计）" : ""}</span><b>${s.semi_diameter == null ? "—" : Number(s.semi_diameter).toFixed(4) + " mm"}</b>
          <span>圆锥系数</span><b>${s.conic == null ? "—" : Number(s.conic).toFixed(4)}</b>
          <span>顶点 Z</span><b>${Number((s.center || [0, 0, 0])[2] || 0).toFixed(4)} mm</b>
          ${s.comment ? `<span>注释</span><b>${esc(s.comment)}</b>` : ""}
        </div>
        <div class="v3d-info-actions">
          <button type="button" class="viz-btn" data-focus-surface="${s.index}">聚焦该面</button>
        </div>`;
    }
    function showInfo(s, clientX, clientY) {
      if (!s) { infoEl.hidden = true; return; }
      infoEl.innerHTML = surfInfoHTML(s);
      infoEl.hidden = false;
      infoEl.querySelector(".v3d-info-close").addEventListener("click", (e) => { e.stopPropagation(); infoEl.hidden = true; cam.selected = null; render(); });
      infoEl.querySelector("[data-focus-surface]")?.addEventListener("click", (e) => { e.stopPropagation(); focusSurface(s); });
    }
    function focusSurface(s) {
      const c = W(s.center || [0, 0, s.z || 0]);
      cam.fitBox = null;
      cam.target = c.slice();
      cam.dist = Math.max(0.01, (Number(s.semi_diameter) || lensBounds.diag / 10) * 5);
      cam.selected = s.index;
      render();
    }

    // --- rendering ---
    function drawMesh(buf) {
      if (!buf || !buf.count) return;
      gl.useProgram(meshProg);
      gl.uniformMatrix4fv(meshLoc.mvp, false, lastMats.mvp);
      gl.bindBuffer(gl.ARRAY_BUFFER, buf.pos); gl.enableVertexAttribArray(meshLoc.pos); gl.vertexAttribPointer(meshLoc.pos, 3, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, buf.nor); gl.enableVertexAttribArray(meshLoc.nor); gl.vertexAttribPointer(meshLoc.nor, 3, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, buf.col); gl.enableVertexAttribArray(meshLoc.col); gl.vertexAttribPointer(meshLoc.col, 4, gl.FLOAT, false, 0, 0);
      gl.drawArrays(gl.TRIANGLES, 0, buf.count);
    }
    function drawLines(buf) {
      if (!buf || !buf.count) return;
      gl.useProgram(lineProg);
      gl.uniformMatrix4fv(lineLoc.mvp, false, lastMats.mvp);
      gl.bindBuffer(gl.ARRAY_BUFFER, buf.pos); gl.enableVertexAttribArray(lineLoc.pos); gl.vertexAttribPointer(lineLoc.pos, 3, gl.FLOAT, false, 0, 0);
      gl.bindBuffer(gl.ARRAY_BUFFER, buf.col); gl.enableVertexAttribArray(lineLoc.col); gl.vertexAttribPointer(lineLoc.col, 4, gl.FLOAT, false, 0, 0);
      gl.drawArrays(gl.LINES, 0, buf.count);
    }
    function render() {
      if (destroyed || !Wc || !Hc) return;
      lastMats = cameraMats();
      gl.viewport(0, 0, canvas.width, canvas.height);
      gl.clearColor(0.078, 0.086, 0.11, 1);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
      gl.disable(gl.DEPTH_TEST);
      gl.depthMask(false);
      if (cam.show.surfaces) solidMeshes.forEach(drawMesh);
      if (cam.show.surfaces) { drawLines(solidLineBuf); drawLines(surfLineBuf); }
      if (cam.show.planes) {
        if (stopGpu) { drawMesh(stopGpu.mesh); drawLines(stopGpu.line); }
        if (imgGpu) { drawMesh(imgGpu.mesh); drawLines(imgGpu.line); }
      }
      if (cam.show.rays) drawLines(cam.waveMode === "primary" ? rayPrimary : rayAll);
      drawLines(axisBuf);
      if (opts.preview) return;
      const active = surfaces.find((s) => s.index === (cam.hover ?? cam.selected));
      if (active && enabled(active)) drawLines(highlights.get(active.index));
      buildPickPoints(lastMats.mvp);
      labelsEl.hidden = !cam.show.labels;
      if (cam.show.labels) {
        const priority = (s) => s.index === cam.hover ? 3 : s.index === cam.selected ? 2 :
          s.is_stop || s.index === imgS?.index ? 1 : 0;
        const taken = [];
        for (const s of [...surfaces].sort((a, b) => priority(b) - priority(a))) {
          const el = labelEls.get(s.index);
          if (!el) continue;
          el.hidden = true;
          if (!enabled(s)) continue;
          // Anchor above the highest visible point of the sampled surface.
          const ring = outlines.get(s.index)?.at(-1);
          if (!ring?.length) continue;
          const top = ring.map((p) => project(lastMats.mvp, p, Wc, Hc))
            .filter((p) => !p.behind).reduce((a, b) => !a || b.y < a.y ? b : a, null);
          if (!top || top.x < 0 || top.x > Wc || top.y > Hc) continue;
          const half = el.textContent.length * 3 + 7;
          const x = Math.max(half, Math.min(Wc - half, top.x));
          let y = Math.max(18, top.y - 5);
          if (priority(s) === 0 && top.y < 0) continue;
          while (y > 16 && taken.some((p) => Math.abs(p.x - x) < p.half + half && Math.abs(p.y - y) < 17)) y -= 18;
          if (y <= 16 || y < top.y - 42) continue;
          taken.push({x, y, half});
          el.style.left = x.toFixed(1) + "px";
          el.style.top = y.toFixed(1) + "px";
          el.classList.toggle("selected", cam.selected === s.index);
          el.classList.toggle("hover", cam.hover === s.index);
          el.hidden = false;
        }
      }
    }

    // --- interaction ---
    let drag = null;
    canvas.addEventListener("contextmenu", (e) => e.preventDefault());
    canvas.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 && e.button !== 1 && e.button !== 2) return;
      canvas.setPointerCapture?.(e.pointerId);
      cam.hover = null;
      drag = { button: e.button, x: e.clientX, y: e.clientY, sx: e.clientX, sy: e.clientY, moved: false,
               pan: e.button === 1 || e.button === 2 || e.shiftKey, yaw: cam.yaw, pitch: cam.pitch,
               target: cam.target.slice() };
      canvas.style.cursor = drag.pan ? "move" : "grabbing";
      ODAViz.showTip(null);
      e.preventDefault();
    });
    canvas.addEventListener("pointermove", (e) => {
      if (drag) {
        const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
        if (Math.abs(e.clientX - drag.sx) > 3 || Math.abs(e.clientY - drag.sy) > 3) drag.moved = true;
        cam.fitBox = null;
        if (drag.pan) {
          const k = 2 * cam.dist * Math.tan(fov / 2) / Math.max(1, Hc);
          const right = lastMats ? lastMats.right : [1, 0, 0], up = lastMats ? lastMats.up : [0, 1, 0];
          cam.target = add(drag.target, add(scale(right, -dx * k), scale(up, dy * k)));
        } else {
          cam.yaw = drag.yaw - dx * 0.008;
          cam.pitch = Math.max(-1.48, Math.min(1.48, drag.pitch + dy * 0.008));
        }
        render();
        return;
      }
      const r = canvas.getBoundingClientRect();
      const s = pickSurface(e.clientX - r.left, e.clientY - r.top);
      const newIdx = s ? s.index : null;
      if (newIdx !== cam.hover) {
        cam.hover = newIdx;
        canvas.style.cursor = s ? "pointer" : "grab";
        render();
      }
      if (!s) { ODAViz.hideTip(); return; }
      const mm = (value) => Number.isFinite(value) ? value.toFixed(3) + " mm" : "—";
      ODAViz.showTip(`<div class="vt-title">S${s.index} · ${esc(s.material || "air")}${s.is_stop ? " · STOP" : ""}</div>
        <div class="vt-row"><span>R</span><b>${s.radius == null || Math.abs(s.radius) > 1e9 ? "∞" : mm(s.radius)}</b></div>
        <div class="vt-row"><span>T</span><b>${mm(s.thickness)}</b></div>
        <div class="vt-row"><span>半口径${s.estimated_aperture ? "（估计）" : ""}</span><b>${mm(s.semi_diameter)}</b></div>`, e.clientX, e.clientY);
    });
    canvas.addEventListener("pointerup", (e) => {
      if (!drag) return;
      const d = drag; drag = null;
      canvas.style.cursor = "grab";
      if (!d.moved && d.button === 0) {
        const r = canvas.getBoundingClientRect();
        const s = pickSurface(d.sx - r.left, d.sy - r.top);
        cam.selected = s ? s.index : null;
        if (s) { showInfo(s); } else { infoEl.hidden = true; }
        render();
      }
    });
    canvas.addEventListener("pointercancel", () => { drag = null; });
    canvas.addEventListener("dblclick", (e) => {
      const r = canvas.getBoundingClientRect();
      const s = pickSurface(e.clientX - r.left, e.clientY - r.top);
      if (s) { focusSurface(s); showInfo(s); } else resetView();
    });
    canvas.addEventListener("pointerleave", () => { if (!drag && cam.hover != null) { cam.hover = null; ODAViz.showTip(null); render(); } });
    canvas.addEventListener("wheel", (e) => {
      e.preventDefault();
      const next = Math.max(lensBounds.diag * 0.002, Math.min(allBounds.diag * 120, cam.dist * Math.exp(e.deltaY * 0.0011)));
      const rect = canvas.getBoundingClientRect();
      const dx = e.clientX - rect.left - Wc / 2, dy = e.clientY - rect.top - Hc / 2;
      const step = 2 * (cam.dist - next) * Math.tan(fov / 2) / Hc;
      cam.target = add(cam.target, add(scale(lastMats.right, dx * step), scale(lastMats.up, -dy * step)));
      cam.fitBox = null;
      cam.dist = next;
      cam.hover = null;
      ODAViz.hideTip();
      render();
    }, { passive: false });
    canvas.style.cursor = "grab";

    function resetView() {
      applyFit(lensBounds, false); cam.selected = null; cam.hover = null; infoEl.hidden = true; render();
    }
    function setView(name) {
      if (name === "iso") { cam.yaw = Math.PI / 4; cam.pitch = Math.atan(1 / Math.sqrt(2)); }
      else if (name === "axial") { cam.yaw = Math.PI / 2; cam.pitch = 0; }
      else if (name === "side") { cam.yaw = 0; cam.pitch = 0; }
      else if (name === "top") { cam.yaw = 0; cam.pitch = Math.PI / 2 - 0.00001; }
      applyFit(lensBounds, true);
      render();
    }
    bar.addEventListener("click", (e) => {
      const vbtn = e.target.closest("[data-view]");
      if (vbtn) { setView(vbtn.dataset.view); return; }
      const act = e.target.closest("[data-act]");
      if (!act) return;
      if (act.dataset.act === "proj") {
        cam.ortho = !cam.ortho;
        act.textContent = cam.ortho ? "正交" : "透视";
        act.classList.toggle("active", cam.ortho);
        if (cam.fitBox) applyFit(cam.fitBox, true);
        render();
      } else if (act.dataset.act === "focus-lens") {
        applyFit(lensBounds, true); render();
      } else if (act.dataset.act === "fit") {
        applyFit(allBounds, true); render();
      } else if (act.dataset.act === "reset") {
        resetView();
      } else if (act.dataset.act === "expand" && opts.onExpand) opts.onExpand();
    });
    bar.addEventListener("change", (e) => {
      const t = e.target.closest("[data-toggle]");
      if (t) {
        cam.show[t.dataset.toggle] = t.checked;
        const selected = surfaces.find((s) => s.index === cam.selected);
        if (selected && !enabled(selected)) { infoEl.hidden = true; cam.selected = null; }
        render();
        return;
      }
      const sel = e.target.closest("[data-wave-mode]");
      if (sel) { cam.waveMode = sel.value === "all" ? "all" : "primary"; render(); }
    });
    infoEl.addEventListener("click", (e) => e.stopPropagation());

    applyFit(lensBounds, false);
    if (window.ResizeObserver) { ro = new ResizeObserver(resize); ro.observe(stage); }
    resize();

    const instance = {
      root, _root: root,
      reset: resetView,
      focusLens() { applyFit(lensBounds, true); render(); },
      render,
      destroy() {
        if (destroyed) return;
        destroyed = true;
        ro?.disconnect();
        for (const buffer of buffers) gl.deleteBuffer(buffer);
        gl.deleteProgram(meshProg);
        gl.deleteProgram(lineProg);
        gl.getExtension("WEBGL_lose_context")?.loseContext();
        try { ODAViz.hideTip(); } catch (e) {}
        try { root.remove(); } catch (e) {}
      },
    };
    V.register(instance);
    return instance;
  };

  window.ODAViz = V;
})();
