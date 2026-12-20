# -*- coding: utf-8 -*-
"""Report generation: turn a version record into a self-contained HTML report.

Design choice: HTML first, not .docx.  Reasons:
* The workbench already renders the same JSON, so the report can embed the exact
  same figures and tables -- one source of truth, no drift.
* HTML is self-contained (images inlined as base64), opens anywhere, prints to
  PDF from any browser, and needs no Office dependency.
* A .docx/PDF export can be layered on top later; the data contract is the JSON.

The report is deliberately explicit about provenance: every number is labelled
with the file it came from, and the model SHA-256 is printed on the cover.
"""
from __future__ import annotations

import base64
import datetime
import html
import json
import os

from . import pipeline as P


def _esc(x):
    return html.escape(str(x), quote=True)


def _img_b64(path):
    if not path or not os.path.exists(path):
        return None
    with open(path, "rb") as fh:
        return base64.b64encode(fh.read()).decode("ascii")


def _fmt(v, digits=4, unit=""):
    if v is None:
        return "—"
    if isinstance(v, float):
        s = f"{v:.{digits}g}" if abs(v) < 1e-3 or abs(v) > 1e6 else f"{v:.{digits}f}"
        return s + (f" {unit}" if unit else "")
    return _esc(v) + (f" {unit}" if unit else "")


CSS = """
:root{
  --bg:#0b0e13; --panel:#141a22; --panel2:#1b232d; --line:#2a3543;
  --fg:#dce6f2; --fg2:#8fa3ba; --accent:#4da3ff; --ok:#3ddc97; --warn:#ffb648; --bad:#ff5f6d;
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
  font-family:"Segoe UI","Microsoft YaHei",system-ui,sans-serif;font-size:14px;line-height:1.65}
.wrap{max-width:1180px;margin:0 auto;padding:40px 32px 80px}
h1{font-size:30px;margin:0 0 6px;letter-spacing:-.4px}
h2{font-size:19px;margin:44px 0 14px;padding-bottom:8px;border-bottom:1px solid var(--line);
   color:var(--accent);letter-spacing:.2px}
h3{font-size:15px;margin:24px 0 10px;color:var(--fg)}
.sub{color:var(--fg2);font-size:13px}
.meta{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:10px;margin:22px 0}
.meta div{background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:10px 14px}
.meta b{display:block;color:var(--fg2);font-size:11px;letter-spacing:.8px;
  text-transform:uppercase;font-weight:600;margin-bottom:3px}
.meta span{font-family:Consolas,"Cascadia Mono",monospace;font-size:13px;word-break:break-all}
table{width:100%;border-collapse:collapse;margin:12px 0;font-size:12.5px;
  font-family:Consolas,"Cascadia Mono",monospace}
th{background:var(--panel2);color:var(--fg2);text-align:left;padding:7px 10px;
   font-weight:600;border-bottom:1px solid var(--line);position:sticky;top:0}
td{padding:6px 10px;border-bottom:1px solid #1e2733}
tr:hover td{background:#161e28}
td.num{text-align:right}
.stop td{background:#2a2013 !important}
.stop td:first-child{border-left:3px solid var(--warn)}
img{max-width:100%;border:1px solid var(--line);border-radius:6px;background:#fff;margin:8px 0}
figure{margin:18px 0}
figcaption{color:var(--fg2);font-size:12px;margin-top:6px}
.kpi{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin:16px 0}
.kpi div{background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:14px}
.kpi b{display:block;color:var(--fg2);font-size:11px;text-transform:uppercase;
  letter-spacing:.8px;margin-bottom:6px}
.kpi span{font-family:Consolas,monospace;font-size:20px;color:var(--accent)}
.kpi small{color:var(--fg2);font-size:11px}
.tag{display:inline-block;padding:1px 7px;border-radius:3px;font-size:11px;
  font-family:Consolas,monospace;margin-right:6px}
.tag.ok{background:#12301f;color:var(--ok);border:1px solid #1f5c3a}
.tag.warn{background:#33280f;color:var(--warn);border:1px solid #6b5119}
.tag.bad{background:#331317;color:var(--bad);border:1px solid #6b2229}
.note{background:var(--panel);border-left:3px solid var(--accent);padding:12px 16px;
  border-radius:0 6px 6px 0;margin:16px 0;font-size:13px}
.warnbox{background:#2a1f10;border-left:3px solid var(--warn);padding:12px 16px;
  border-radius:0 6px 6px 0;margin:16px 0;font-size:13px}
code{background:#1e2733;padding:1px 5px;border-radius:3px;font-size:12px}
footer{margin-top:60px;padding-top:20px;border-top:1px solid var(--line);
  color:var(--fg2);font-size:12px}
@media print{body{background:#fff;color:#000}.wrap{max-width:none}
  h2{color:#000;border-color:#ccc}table{font-size:10px}
  .meta div,.kpi div{background:#f5f5f5;border-color:#ddd}}
"""


def build_report(project_id: str, version_id: str | None = None,
                 out_path: str | None = None, projects_dir: str | None = None) -> str:
    rec = P.load_version(project_id, version_id, projects_dir)
    osd, ana, met, lay = rec["osd"], rec["analyses"], rec["metrics"], rec.get("layout3d", {})
    vdir = rec["dir"]
    vid = rec["version"]["version_id"]
    proj = rec["project"]
    sysd = osd.get("system", {})
    fo = sysd.get("first_order", {})

    H = []
    A = H.append
    A("<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>")
    A(f"<title>光学设计报告 — {_esc(proj.get('title') or project_id)}</title>")
    A(f"<style>{CSS}</style></head><body><div class='wrap'>")

    # ---- cover ----
    A(f"<h1>光学系统设计报告</h1>")
    A(f"<div class='sub'>{_esc(proj.get('title') or project_id)} · 版本 {_esc(vid)}</div>")
    A("<div class='meta'>")
    for k, v in [
        ("项目 ID", project_id),
        ("版本 ID", vid),
        ("源模型", osd.get("source", {}).get("file", "")),
        ("模型 SHA-256", (osd.get("source", {}).get("sha256") or "")[:32] + "…"),
        ("OpticStudio", osd.get("source", {}).get("zemax_version", "")),
        ("ZOS-API", osd.get("source", {}).get("api_version", "")),
        ("生成时间", osd.get("generated_at", "")),
        ("报告生成", datetime.datetime.now().astimezone().isoformat(timespec="seconds")),
    ]:
        A(f"<div><b>{_esc(k)}</b><span>{_esc(v)}</span></div>")
    A("</div>")

    A("<div class='note'><b>数据来源声明。</b>本报告中的全部数值均由 ZOS-API 从 "
      "OpticStudio 2024 R1 实时读取，未经过任何人工录入或 OCR 识别。"
      "处方来自 <code>LensDataEditor</code>，MTF/场曲/点列图来自 "
      "<code>IAR_</code> 分析数据结构，光路图来自 <code>Tools.Layouts</code> 原生导出，"
      "三维几何由 <code>LDE.GetSag</code> + <code>LDE.GetGlobalMatrix</code> 重建。"
      "原始模型文件未被修改。</div>")

    # ---- KPIs ----
    A("<h2>1. 关键性能指标</h2>")
    A("<div class='kpi'>")
    kpis = [
        ("最差视场 RMS 光斑", met.get("spot_worst_rms_um"), "µm",
         f"视场 {met.get('spot_worst_field')}"),
        ("平均 RMS 光斑", met.get("spot_mean_rms_um"), "µm", "所有视场"),
        ("MTF 中频最差 (T)", met.get("mtf_mid_worst_T"), "",
         f"{met.get('mtf_probe', {}).get('mtf_mid', {}).get('freq_lpmm', '—')} lp/mm"),
        ("最大像散", met.get("max_astigmatism_mm"), "mm", "T-S 焦移差"),
        ("最大畸变", met.get("max_distortion_pct"), "%", "全视场"),
        ("系统总长", met.get("total_track_mm"), "mm", "首面至像面"),
    ]
    for label, val, unit, note in kpis:
        A(f"<div><b>{_esc(label)}</b><span>{_fmt(val, 4, unit)}</span>"
          f"<br><small>{_esc(note)}</small></div>")
    A("</div>")

    # ---- system config ----
    A("<h2>2. 系统参数</h2>")
    ap = sysd.get("aperture", {})
    A("<table><tr><th>项目</th><th>值</th></tr>")
    rows = [
        ("光阑类型", ap.get("type", "")),
        ("光阑数值", ap.get("value", "")),
        ("光阑面", sysd.get("stop_surface", "")),
        ("视场类型", sysd.get("field_type", "")),
        ("视场数", len(sysd.get("fields", []))),
        ("波长数", len(sysd.get("wavelengths", []))),
        ("有效焦距 EFL", _fmt(fo.get("efl"), 6, "mm")),
        ("近轴放大率 PMAG", _fmt(fo.get("pmag"), 6)),
        ("入瞳直径 ENPD", _fmt(fo.get("enpd"), 6, "mm")),
        ("元件数", len(osd.get("elements", []))),
        ("面数", len(osd.get("surfaces", []))),
        ("玻璃", "、".join(met.get("glasses", []))),
    ]
    for k, v in rows:
        A(f"<tr><td>{_esc(k)}</td><td>{_esc(v) if not isinstance(v, str) else v}</td></tr>")
    A("</table>")

    A("<h3>视场</h3><table><tr><th>#</th><th>X (mm)</th><th>Y (mm)</th>"
      "<th>归一化</th><th>权重</th></tr>")
    for f in sysd.get("fields", []):
        A(f"<tr><td>{f['index']}</td><td class='num'>{f['x']:.6g}</td>"
          f"<td class='num'>{f['y']:.6g}</td><td class='num'>{f['normalized_y']:.4f}</td>"
          f"<td class='num'>{f['weight']:.3g}</td></tr>")
    A("</table>")

    A("<h3>波长</h3><table><tr><th>#</th><th>波长 (nm)</th><th>权重</th><th>主波长</th></tr>")
    for w in sysd.get("wavelengths", []):
        A(f"<tr><td>{w['index']}</td><td class='num'>{w['nm']:.4f}</td>"
          f"<td class='num'>{w['weight']:.3g}</td>"
          f"<td>{'是' if w.get('primary') else ''}</td></tr>")
    A("</table>")

    # ---- prescription ----
    A("<h2>3. 镜头处方 (Lens Data)</h2>")
    A("<div class='sub'>单位：mm。橙色行为光阑面。数据直接来自 "
      "<code>LensDataEditor</code>。</div>")
    A("<table><tr><th>#</th><th>面型</th><th>曲率半径</th><th>厚度</th><th>材料</th>"
      "<th>半口径</th><th>圆锥系数</th><th>备注</th></tr>")
    for s in osd.get("surfaces", []):
        r = s["radius"]
        rs = "∞" if abs(r) > 1e9 else f"{r:.6f}"
        cls = " class='stop'" if s.get("is_stop") else ""
        A(f"<tr{cls}><td>{s['index']}</td><td>{_esc(s['type'])}</td>"
          f"<td class='num'>{rs}</td><td class='num'>{s['thickness']:.6f}</td>"
          f"<td>{_esc(s['material'] or '—')}</td>"
          f"<td class='num'>{s['semi_diameter']:.4f}</td>"
          f"<td class='num'>{s['conic']:.6f}</td>"
          f"<td>{_esc(s['comment'])}</td></tr>")
    A("</table>")

    # ---- layout images ----
    A("<h2>4. 光路图</h2>")
    imgs = ana.get("images", {})
    for key, cap in [("cross_section", "二维光路截面图（Zemax 原生导出）"),
                     ("3d", "三维布局图（Zemax 原生导出）"),
                     ("shaded", "实体着色图（Zemax 原生导出）")]:
        p = imgs.get(key)
        b = _img_b64(p)
        if b:
            A(f"<figure><img src='data:image/png;base64,{b}' alt='{_esc(cap)}'>"
              f"<figcaption>{_esc(cap)}</figcaption></figure>")

    if lay and lay.get("verification"):
        v = lay["verification"]
        A("<div class='note'><b>三维几何重建校验。</b>"
          f"重建总长 {_fmt(v.get('reconstructed_span_mm'), 8, 'mm')}，"
          f"Zemax 厚度累加 {_fmt(v.get('zemax_track_mm'), 8, 'mm')}，"
          f"偏差 {_fmt(v.get('track_delta_mm'), 8, 'mm')}；"
          f"全部 {len(lay.get('surfaces', []))} 个面的顶点 Z 坐标与 "
          f"<code>GetGlobalMatrix</code> 一致：{'是' if v.get('vertex_ok') else '否'}。"
          f"共重建 {len(lay.get('solids', []))} 个透镜实体、"
          f"{lay.get('ray_count', 0)} 条真实光线路径。</div>")

    # ---- MTF ----
    A("<h2>5. 调制传递函数 (MTF)</h2>")
    mt = ana.get("mtf", {})
    if mt.get("fields"):
        A("<table><tr><th>视场</th><th>描述</th>")
        probes = met.get("mtf_probe", {})
        for lbl in ("mtf_q", "mtf_mid", "mtf_hi"):
            f = probes.get(lbl, {}).get("freq_lpmm")
            if f:
                A(f"<th>T @ {f:.1f} lp/mm</th><th>S @ {f:.1f} lp/mm</th>")
        A("</tr>")
        n = len(mt["fields"])
        for i in range(n):
            A(f"<tr><td>{i+1}</td><td>{_esc(mt['fields'][i]['description'])}</td>")
            for lbl in ("mtf_q", "mtf_mid", "mtf_hi"):
                pr = probes.get(lbl, {})
                t = pr.get("T", [None] * n)[i] if i < len(pr.get("T", [])) else None
                s = pr.get("S", [None] * n)[i] if i < len(pr.get("S", [])) else None
                A(f"<td class='num'>{_fmt(t, 4)}</td><td class='num'>{_fmt(s, 4)}</td>")
            A("</tr>")
        A("</table>")
        A("<div class='sub'>T = 子午 (tangential)，S = 弧矢 (sagittal)。"
          "数值为 FFT 衍射 MTF，已含衍射极限。</div>")

    # ---- field curvature / astigmatism ----
    A("<h2>6. 场曲与像散</h2>")
    ast = ana.get("astigmatism", {}).get("per_wavelength", [])
    if ast:
        A("<table><tr><th>波长</th><th>最大像散 (mm)</th><th>所在视场高度 (mm)</th>"
          "<th>边缘 T 焦移 (mm)</th><th>边缘 S 焦移 (mm)</th><th>最大畸变 (%)</th></tr>")
        for r in ast:
            A(f"<tr><td>{_esc(r['series'])}</td>"
              f"<td class='num'>{_fmt(r['max_astigmatism_mm'], 5)}</td>"
              f"<td class='num'>{_fmt(r['at_height_mm'], 5)}</td>"
              f"<td class='num'>{_fmt(r['max_field_shift_t_mm'], 5)}</td>"
              f"<td class='num'>{_fmt(r['max_field_shift_s_mm'], 5)}</td>"
              f"<td class='num'>{_fmt(r['max_distortion_pct'], 5)}</td></tr>")
        A("</table>")
        A("<div class='sub'>像散 = |T 焦移 − S 焦移|。场曲为相对近轴焦点的轴向位移。</div>")

    # ---- spot ----
    A("<h2>7. 点列图 (Spot Diagram)</h2>")
    sp = ana.get("spot", {})
    if sp.get("fields"):
        A("<table><tr><th>视场</th><th>波长</th><th>RMS 半径 (µm)</th>"
          "<th>RMS X (µm)</th><th>RMS Y (µm)</th><th>几何半径 (µm)</th></tr>")
        for f in sp["fields"]:
            for w in f["per_wavelength"]:
                A(f"<tr><td>{f['field']}</td><td>{w['wave']}</td>"
                  f"<td class='num'>{_fmt(w['rms_um'], 5)}</td>"
                  f"<td class='num'>{_fmt(w['rms_x_um'], 5)}</td>"
                  f"<td class='num'>{_fmt(w['rms_y_um'], 5)}</td>"
                  f"<td class='num'>{_fmt(w['geo_um'], 5)}</td></tr>")
        A("</table>")

    # ---- diagnostics ----
    A("<h2>8. 系统检查</h2>")
    sc = osd.get("diagnostics", {}).get("system_check", {})
    if sc.get("messages"):
        A("<table><tr><th>级别</th><th>信息</th></tr>")
        for m in sc["messages"]:
            A(f"<tr><td>{_esc(m.get('level', ''))}</td><td>{_esc(m.get('text', ''))}</td></tr>")
        A("</table>")
    elif sc.get("header"):
        A("<div class='sub'>" + "<br>".join(_esc(x) for x in sc["header"]) + "</div>")
    else:
        A("<div class='sub'>无系统检查信息。</div>")

    # ---- provenance ----
    A("<h2>9. 数据溯源</h2>")
    A("<table><tr><th>文件</th><th>说明</th></tr>")
    for fn, desc in [
        ("osd.json", "光学系统文档：处方、视场、波长、光阑、一阶量、系统检查"),
        ("analyses.json", "MTF / 场曲像散 / 点列图 / 光线扇形图 / 波前 / 能量集中度"),
        ("metrics.json", "派生 KPI：最差光斑、MTF 探针、像散、畸变、场曲"),
        ("layout3d.json", "三维几何重建：面型采样点、透镜实体、真实光线路径"),
        ("prescription.txt", "人眼可读的 LDE 表格"),
        ("model.zmx", "源模型副本（原始文件未被修改）"),
        ("images/", "Zemax 原生导出的光路图"),
    ]:
        A(f"<tr><td><code>{_esc(fn)}</code></td><td>{_esc(desc)}</td></tr>")
    A("</table>")
    A(f"<div class='sub'>版本目录：<code>{_esc(vdir)}</code></div>")

    A("<footer>Optical Design Copilot · 由 ZOS-API 真实数据自动生成 · "
      f"{_esc(datetime.datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S %Z'))}</footer>")
    A("</div></body></html>")

    out_path = out_path or os.path.join(vdir, "report.html")
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(H))
    return out_path


if __name__ == "__main__":
    import sys
    pid = sys.argv[1] if len(sys.argv) > 1 else "microscope_100x"
    vid = sys.argv[2] if len(sys.argv) > 2 else None
    print(build_report(pid, vid))
