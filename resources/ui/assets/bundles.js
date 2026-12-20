(() => {
  // P3-4 Bundle 工作台展示（Analysis 页面注入段）——极简、数据优先。
  // 只读取 P.analysis_bundles（payload 已由 ProjectDataAdapter 注入，真实文件）。
  "use strict";

  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmtNum = (v, d = 3) => (v === null || v === undefined || Number.isNaN(Number(v))) ? "UNKNOWN" : Number(v).toFixed(d).replace(/\.?0+$/, "");

  const VERDICT = {
    match: ["pass", "MATCH"], differs: ["warn", "DIFFERS"],
    agent_null: ["neutral", "AGENT_NULL"], agent_abstained: ["info", "AGENT_ABSTAINED"],
    recorded: ["neutral", "RECORDED"],
    // 扩展状态（bundle.status 层）
    SOURCE_MISMATCH: ["danger", "SOURCE_MISMATCH"],
    AGENT_MISSING: ["warn", "AGENT_MISSING"],
    ZEMAX_MISSING: ["warn", "ZEMAX_MISSING"],
  };

  function bundleStatus(b) {
    const st = b.status || (b.valid ? "VALID" : "UNKNOWN");
    const map = { VALID: ["pass", "VALID"], SOURCE_MISMATCH: ["danger", "SOURCE_MISMATCH"],
      AGENT_MISSING: ["warn", "AGENT_MISSING"], ZEMAX_MISSING: ["warn", "ZEMAX_MISSING"] };
    return map[st] || ["neutral", st];
  }

  function rowsAgent(b) {
    const p = (b.agent_analysis && b.agent_analysis.parsed) || {};
    const dp = p.design_parameters || {};
    const sys = p.optical_system_summary || {};
    const missing = b.agent_analysis && b.agent_analysis.status === "MISSING";
    if (missing) return `<div class="small faint">无 Agent 分析记录（未伪造任何结论）。</div>`;
    const li = (k, v) => `<div class="req-row"><span class="req-label">${k}</span><span class="req-value">${esc(v)}</span></div>`;
    const aberr = (p.potential_aberrations || []).map((a) =>
      `<div class="ev-item"><div class="small"><b>${esc(a.aberration || "")}</b> · 置信度 ${esc(a.confidence || "—")}</div>
       <div class="small faint">文件证据：${esc(a.evidence_from_file || "—")}</div>
       <div class="small faint">推理：${esc(a.reasoning || "—")}</div></div>`).join("");
    return `
      <div class="req-group">
        <div class="req-group-head"><span class="req-group-title">结构识别</span></div>
        ${li("系统类型", sys.system_type || "UNKNOWN")}
        ${li("共轭", sys.conjugate || "UNKNOWN")}
        ${li("面数", fmtNum(dp.surface_count, 0))}
        ${li("光阑面", fmtNum(dp.stop_surface, 0))}
        ${li("NA", fmtNum(dp.na))}
        ${li("放大率", fmtNum(dp.magnification))}
        ${li("EFL", fmtNum(dp.efl_mm) === "UNKNOWN" ? "UNKNOWN（Agent 未从文件读到）" : fmtNum(dp.efl_mm) + " mm")}
        ${li("F/#", fmtNum(dp.f_number) === "UNKNOWN" ? "UNKNOWN（Agent 未从文件读到）" : fmtNum(dp.f_number))}
      </div>
      ${aberr.length ? `<div class="req-group"><div class="req-group-head"><span class="req-group-title">像差识别（带文件证据）</span></div>${aberr}</div>` : ""}
      <div class="small faint">未知项 ${(p.unknowns || []).length} 项 · 假设 ${(p.assumptions || []).length} 项 ·
      性能指标：Agent 拒绝提供实测数值（无 Zemax 数据时不编造）</div>`;
  }

  function rowsZemax(b) {
    const z = b.zemax_measurements || {};
    if (!z.metrics || !Object.keys(z.metrics).length) {
      return `<div class="small faint">无 Zemax 实测数据（ZEMAX_MISSING）——不以估算替代。</div>`;
    }
    const fo = z.first_order || {};
    const li = (k, v) => `<div class="req-row"><span class="req-label">${k}</span><span class="req-value">${esc(v)}</span></div>`;
    const mtf = (z.mtf_summary || []).map((m) => {
      const pts = (m.points || []).map((p) =>
        `<span class="chip chip-sm">${p.freq_lpmm} lp/mm · T ${fmtNum(p.T)} / S ${fmtNum(p.S)}</span>`).join(" ");
      return `<div class="ev-item"><div class="small"><b>${esc(m.field)}</b></div><div class="small">${pts}</div></div>`;
    }).join("");
    return `
      <div class="req-group">
        <div class="req-group-head"><span class="req-group-title">实测指标（Zemax 采集）</span></div>
        ${li("EFL", `${fmtNum(fo.efl_mm, 4)} mm`)}
        ${li("F/# working", `${fmtNum(fo.working_fno, 3)}（ZOS 报告口径）`)}
        ${li("RMS Spot（最差）", `${fmtNum(z.spot_worst_rms_um, 3)} µm`)}
        ${li("畸变（最大）", `${fmtNum(z.max_distortion_pct, 4)} %`)}
        ${li("像散（最大）", `${fmtNum(z.max_astigmatism_mm, 3)} mm`)}
        ${li("视场（像高）", (z.field_heights || []).map((x) => fmtNum(x) + " mm").join(" / ") || "N/A")}
        ${li("波长", (z.wavelengths_nm || []).map((x) => fmtNum(x, 2) + " nm").join(" / ") || "N/A")}
        ${li("Zemax 版本", z.zemax_version || "—")}
        ${li("采集时间", z.acquired_at || "—")}
      </div>
      ${mtf ? `<div class="req-group"><div class="req-group-head"><span class="req-group-title">MTF（频率 / 视场 / T·S，单位 lp/mm）</span></div>${mtf}</div>` : `<div class="small faint">MTF：本次采集未包含（N/A）</div>`}`;
  }

  function rowsComparison(b) {
    const cmp = b.comparison || {};
    const table = cmp.table || [];
    if (!table.length) {
      return `<div class="small faint">${esc(cmp.note || "无配对结论（Bundle 状态不允许比较）")}</div>`;
    }
    const trs = table.map((r, i) => {
      const [cls, label] = VERDICT[r.verdict] || ["neutral", r.verdict];
      return `<tr class="bundle-cmp-row" data-bundle-row="${i}">
        <td class="td-strong">${esc(r.item)}</td>
        <td>${esc(String(r.agent ?? "—"))}</td>
        <td>${esc(String(r.zemax ?? "—"))}</td>
        <td><span class="badge badge-${cls}">${label}</span></td>
        <td class="td-muted">${esc(r.note || "")}</td>
      </tr>`;
    }).join("");
    return `<table class="checks"><thead><tr><th>项目</th><th>Agent</th><th>Zemax</th><th>判定</th><th>说明</th></tr></thead><tbody>${trs}</tbody></table>`;
  }

  function evidenceBlock(b) {
    const z = b.zemax_measurements || {};
    const a = b.agent_analysis || {};
    const files = (z.metrics_files || []).slice(0, 6).map((f) =>
      `<div class="small mono faint">${esc(f.path)} · ${f.bytes} B · ${esc(String(f.sha256).slice(0, 16))}…</div>`).join("");
    return `<div class="ev-block" hidden>
      <div class="small faint">Bundle SHA256 · ${esc(b.bundle_sha256 || "—")}</div>
      <div class="small faint">源 ZMX SHA256 · ${esc(b.source_zmx_sha256 || "—")}</div>
      <div class="small faint">采集时间 · ${esc(b.acquisition_timestamp || "—")} · CLI ${esc((b.cli_metadata || {}).version || "—")} · ZOS ${esc((b.zemax_metadata || {}).version || "—")}</div>
      <div class="small faint">Agent 任务 · ${esc(a.task_id || "—")} · 提示词 SHA256 ${esc(String(a.prompt_sha256 || "").slice(0, 16))}…</div>
      ${files}
    </div>`;
  }

  function bundleCard(b, idx) {
    const [cls, label] = bundleStatus(b);
    const ts = (b.acquisition_timestamp || "").replace("T", " ").slice(0, 19);
    return `
      <section class="panel bundle-card" data-bundle="${idx}">
        <div class="panel-head">
          <div>
            <div class="panel-kicker">ANALYSIS BUNDLE · ${esc(ts || "时间未知")}</div>
            <div class="panel-title" style="font-size:15px">${esc(b.case_id || "")}</div>
          </div>
          <div class="row">
            <span class="badge badge-${cls}">${label}</span>
            <button class="link-btn" type="button" data-bundle-evidence="${idx}">证据 ▾</button>
          </div>
        </div>
        <div class="panel-body">
          <div class="bundle-grid">
            <div><div class="panel-kicker">A · Agent 分析</div>${rowsAgent(b)}</div>
            <div><div class="panel-kicker">B · Zemax 实测</div>${rowsZemax(b)}</div>
            <div><div class="panel-kicker">C · 对照</div>${rowsComparison(b)}</div>
          </div>
          ${evidenceBlock(b)}
        </div>
      </section>`;
  }

  window.odaBundlesHTML = function bundlesHTML() {
    const list = (window.ODA_PAYLOAD && window.ODA_PAYLOAD.analysis_bundles) || [];
    if (!list.length) {
      return `<section class="panel">
        <div class="panel-head"><div><div class="panel-kicker">ANALYSIS BUNDLE</div>
        <div class="panel-title">Agent × Zemax 对照</div></div></div>
        <div class="panel-body"><div class="small faint">当前项目还没有 Analysis Bundle。
        先完成一次「执行 Zemax 分析」；Agent 分析记录按源模型哈希自动配对，未配对时不伪造结论。</div></div>
      </section>`;
    }
    const sorted = list.slice().sort((a, b2) =>
      String(b2.acquisition_timestamp || "").localeCompare(String(a.acquisition_timestamp || "")));
    return `
      <div class="row-between" style="margin:8px 0 6px">
        <div class="panel-kicker">ANALYSIS BUNDLES · ${sorted.length}</div>
        <button class="btn btn-secondary btn-sm" type="button" id="run-zemax">执行 Zemax 分析</button>
      </div>
      <div id="acq-status" class="note note-info" hidden></div>
      ${sorted.map((b, i) => bundleCard(b, i)).join("")}`;
  };

  window.odaBindBundles = function bindBundles(root) {
    const r = root || document;
    r.querySelectorAll("[data-bundle-evidence]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const card = btn.closest(".bundle-card");
        const block = card && card.querySelector(".ev-block");
        if (block) block.hidden = !block.hidden;
      });
    });
    const run = r.querySelector("#run-zemax");
    if (run) {
      run.addEventListener("click", () => {
        if (!window.odaDesktop || !window.odaDesktop.startZemaxAnalysis) {
          if (window.odaToast) window.odaToast("桌面采集服务不可用");
          return;
        }
        try { window.odaDesktop.startZemaxAnalysis(); } catch (e) {
          if (window.odaToast) window.odaToast("启动采集失败：" + String(e));
        }
      });
    }
  };

  window.odaAcquisitionState = function acquisitionState(state, detail) {
    const el = document.querySelector("#acq-status");
    const btn = document.querySelector("#run-zemax");
    const running = ["CHECKING", "RUNNING", "COLLECTING", "VALIDATING"].includes(state);
    if (btn) {
      btn.disabled = running;
      btn.textContent = running ? `${state}…` : "执行 Zemax 分析";
    }
    if (el) {
      el.hidden = false;
      el.innerHTML = `<span class="dot ${state === "FAILED" || state === "TIMED_OUT" ? "dot-danger" : state === "SUCCEEDED" ? "dot-live" : "dot-accent"}"></span>
        <span><strong>${esc(state)}</strong> ${esc(detail || "")}</span>`;
    }
  };
})();
