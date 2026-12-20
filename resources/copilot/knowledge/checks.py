# -*- coding: utf-8 -*-
"""Rule check implementations.

Every function registered in :data:`CHECKS` has the signature::

    check_xxx(osd: dict, analyses: dict, metrics: dict, params: dict) -> dict

and returns::

    {
      "value": <float|None>,      # the measured number
      "threshold": <float|None>,  # the number it was compared against
      "unit": str,
      "passed": bool|None,        # None = could not be evaluated
      "evidence": str,            # Chinese, names the data source and the numbers
      "detail": dict,             # optional structured extras (per-element rows etc.)
      "severity_override": str,   # optional
    }

``passed=None`` means "the data does not support this check" — the review
engine counts it as *skipped*, never as *passed*.  This is the mechanism that
keeps the tool honest: it cannot silently claim to have verified something it
did not measure.
"""
from __future__ import annotations

import math

from . import measure as M

# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #


def _res(value, threshold, unit, passed, evidence, detail=None, severity_override=None):
    out = {"value": value, "threshold": threshold, "unit": unit,
           "passed": passed, "evidence": evidence}
    if detail:
        out["detail"] = detail
    if severity_override:
        out["severity_override"] = severity_override
    return out


def _skip(evidence, unit="", value=None, threshold=None):
    return _res(value, threshold, unit, None, evidence)


def _table_lookup(table, d, pick="max"):
    """Piecewise table lookup: ``[[dmin, dmax, value], ...]``.

    ``pick='max'`` returns the largest value of all bands that contain ``d``
    (conservative: the stricter limit wins when bands overlap at a boundary).
    ``pick='min'`` returns the smallest.
    """
    vals = [row[2] for row in table if row[0] <= d <= row[1]]
    if not vals:
        # outside the tabulated range -> use the nearest band
        if d < table[0][0]:
            return table[0][2]
        return table[-1][2]
    return max(vals) if pick == "max" else min(vals)


def _element_rows(osd, skip_plates=True):
    rows = []
    for el in M.elements(osd):
        if skip_plates and el["is_plate"]:
            continue
        g = M.element_geometry(el)
        rows.append({"el": el, "g": g})
    return rows


# --------------------------------------------------------------------------- #
# A. manufacturability -- thickness
# --------------------------------------------------------------------------- #


def center_thickness(osd, analyses, metrics, params):
    rows = _element_rows(osd, params.get("skip_plates", True))
    if not rows:
        return _skip("处方中没有可评估的玻璃元件。", "mm")
    floor = params.get("absolute_floor", 0.30)
    table = params.get("table", [])
    worst = None
    per = []
    for r in rows:
        el, g = r["el"], r["g"]
        need = _table_lookup(table, g["diameter"]) if table else floor
        need = max(need, floor)
        ratio = el["ct"] / need if need else None
        per.append({"element": el["comment"] or el["material"],
                    "surfaces": [el["first_surface"], el["last_surface"]],
                    "ct": round(el["ct"], 4), "diameter": round(g["diameter"], 3),
                    "required": need, "ratio": None if ratio is None else round(ratio, 3)})
        if worst is None or ratio < worst["ratio"]:
            worst = per[-1]
    passed = worst["ratio"] >= 1.0
    sev = None
    if worst["ct"] < floor:
        sev = "critical"
    return _res(
        worst["ct"], worst["required"], "mm", passed,
        f"最薄的元件是 {worst['element']}（面 {worst['surfaces'][0]}–{worst['surfaces'][1]}），"
        f"中心厚度 {worst['ct']:.4f} mm，口径 {worst['diameter']:.3f} mm，"
        f"按表 2—22 该口径要求 ≥ {worst['required']:.2f} mm（比值 {worst['ratio']:.2f}）。",
        {"per_element": per}, sev)


def edge_thickness(osd, analyses, metrics, params):
    rows = _element_rows(osd, params.get("skip_plates", True))
    if not rows:
        return _skip("处方中没有可评估的玻璃元件。", "mm")
    floor = params.get("absolute_floor", 0.20)
    table = params.get("table", [])
    per = []
    worst = None
    for r in rows:
        el, g = r["el"], r["g"]
        if g["et"] is None:
            per.append({"element": el["comment"] or el["material"],
                        "surfaces": [el["first_surface"], el["last_surface"]],
                        "et": None, "note": "口径跑出球面，矢高无实数解"})
            continue
        need = _table_lookup(table, g["diameter"]) if table else floor
        need = max(need, floor)
        per.append({"element": el["comment"] or el["material"],
                    "surfaces": [el["first_surface"], el["last_surface"]],
                    "et": round(g["et"], 4), "diameter": round(g["diameter"], 3),
                    "required": need})
        if worst is None or g["et"] < worst["et"]:
            worst = per[-1]
    if worst is None:
        return _skip("所有元件口径均跑出球面，无法计算边缘厚度。", "mm")
    passed = worst["et"] >= worst["required"]
    sev = "critical" if worst["et"] <= 0 else None
    return _res(
        worst["et"], worst["required"], "mm", passed,
        f"边缘厚度最小的元件是 {worst['element']}（面 {worst['surfaces'][0]}–{worst['surfaces'][1]}），"
        f"ET = {worst['et']:.4f} mm，口径 {worst['diameter']:.3f} mm，"
        f"按表 2—22 要求 ≥ {worst['required']:.2f} mm。"
        f"ET 由 ET = CT + sag(R2,sd2) − sag(R1,sd1) 在处方标注半口径上算出。",
        {"per_element": per}, sev)


def edge_thickness_negative(osd, analyses, metrics, params):
    rows = _element_rows(osd, params.get("skip_plates", True))
    bad = []
    for r in rows:
        el, g = r["el"], r["g"]
        if g["et"] is not None and g["et"] <= 0:
            bad.append({"element": el["comment"] or el["material"],
                        "surfaces": [el["first_surface"], el["last_surface"]],
                        "et": round(g["et"], 4), "ct": round(el["ct"], 4),
                        "sd1": round(el["sd1"], 4), "sd2": round(el["sd2"], 4),
                        "r1": round(el["r1"], 4), "r2": round(el["r2"], 4)})
    if not rows:
        return _skip("处方中没有可评估的玻璃元件。", "mm")
    if not bad:
        return _res(0.0, 0.0, "mm", True,
                    f"全部 {len(rows)} 个玻璃元件的边缘厚度均为正。", {"per_element": []})
    worst = min(bad, key=lambda b: b["et"])
    names = "、".join(f"{b['element']}({b['et']:.3f} mm)" for b in bad)
    return _res(
        worst["et"], 0.0, "mm", False,
        f"{len(bad)} 个元件的边缘厚度为负或零：{names}。"
        f"最严重的是 {worst['element']}（面 {worst['surfaces'][0]}–{worst['surfaces'][1]}），"
        f"CT={worst['ct']:.4f} mm，R1={worst['r1']:.4f}，R2={worst['r2']:.4f}，"
        f"标注半口径 {worst['sd1']:.4f}/{worst['sd2']:.4f} mm。"
        f"负边缘厚度意味着标注半口径已超出该面型的几何极限，处方在加工图上不成立。",
        {"offending": bad})


def aspect_ratio(osd, analyses, metrics, params):
    rows = _element_rows(osd, True)
    if not rows:
        return _skip("处方中没有可评估的玻璃元件。", "1")
    cemented = _cemented_surface_pairs(osd)
    per = []
    worst = None
    for r in rows:
        el, g = r["el"], r["g"]
        if not g["D_over_CT"]:
            continue
        is_cem = el["first_surface"] in cemented
        limit = params["max_D_over_CT_cemented"] if is_cem else params["max_D_over_CT"]
        per.append({"element": el["comment"] or el["material"],
                    "D_over_CT": round(g["D_over_CT"], 2), "limit": limit,
                    "cemented": is_cem})
        if worst is None or g["D_over_CT"] / limit > worst["D_over_CT"] / worst["limit"]:
            worst = per[-1]
    if worst is None:
        return _skip("无法计算径厚比。", "1")
    passed = worst["D_over_CT"] <= worst["limit"]
    return _res(
        worst["D_over_CT"], worst["limit"], "1", passed,
        f"径厚比最大的元件是 {worst['element']}，D/CT = {worst['D_over_CT']:.2f}"
        f"（{'胶合件' if worst['cemented'] else '单件'}，限值 {worst['limit']:.0f}）。",
        {"per_element": per})


def _cemented_surface_pairs(osd):
    """Surface indices whose *next* surface is glass (i.e. a cemented interface)."""
    out = set()
    surfs = {s["index"]: s for s in osd.get("surfaces", [])}
    for idx, s in surfs.items():
        nxt = surfs.get(idx + 1)
        if nxt is None:
            continue
        if (s.get("material") or "") and (nxt.get("material") or ""):
            out.add(idx)
    return out


# --------------------------------------------------------------------------- #
# B. manufacturability -- surface geometry
# --------------------------------------------------------------------------- #


def _optical_surfaces(osd):
    """Real polished optical surfaces: excludes OBJECT/IMAGE/paraxial/mechanical."""
    mech = M.mechanical_surfaces(osd)
    return [s for s in M.real_surfaces(osd) if s["index"] not in mech]


def surface_off_sphere(osd, analyses, metrics, params):
    bad = []
    worst_ratio = None
    worst_s = None
    for s in _optical_surfaces(osd):
        R = M.radius_of(s)
        sd = M._f(s.get("semi_diameter"), 0.0)
        if abs(R) > 1e9 or sd <= 0:
            continue
        ratio = abs(R) / sd
        if worst_ratio is None or ratio < worst_ratio:
            worst_ratio, worst_s = ratio, s
        if sd > abs(R):
            bad.append({"surface": s["index"], "R": round(R, 4), "sd": round(sd, 4),
                        "ratio": round(ratio, 4)})
    if worst_ratio is None:
        return _skip("没有球面可评估。", "1")
    if not bad:
        return _res(worst_ratio, 1.0, "1", True,
                    f"全部 {len(_optical_surfaces(osd))} 个球面的 |R| ≥ sd；最小比值 "
                    f"{worst_ratio:.3f} 出现在面 {worst_s['index']}"
                    f"（R={worst_s['radius']:.4f}，sd={worst_s['semi_diameter']:.4f}）。",
                    {"min_ratio_surface": worst_s["index"]})
    w = min(bad, key=lambda b: b["ratio"])
    return _res(w["ratio"], 1.0, "1", False,
                f"{len(bad)} 个面的半口径超过曲率半径，矢高无实数解："
                + "、".join(f"面 {b['surface']}(sd={b['sd']:.3f} > |R|={abs(b['R']):.3f})" for b in bad),
                {"offending": bad})


def radius_over_diameter(osd, analyses, metrics, params):
    hard = params.get("hard_min", 1.20)
    per = []
    worst = None
    for s in _optical_surfaces(osd):
        R = M.radius_of(s)
        sd = M._f(s.get("semi_diameter"), 0.0)
        if abs(R) > 1e9 or sd <= 0:
            continue
        rd = abs(R) / (2.0 * sd)
        per.append({"surface": s["index"], "R_over_D": round(rd, 3),
                    "R": round(R, 4), "sd": round(sd, 4)})
        if worst is None or rd < worst["R_over_D"]:
            worst = per[-1]
    if worst is None:
        return _skip("没有球面可评估。", "1")
    passed = worst["R_over_D"] >= hard
    return _res(
        worst["R_over_D"], hard, "1", passed,
        f"|R|/D 最小的是面 {worst['surface']}：|R|={abs(worst['R']):.4f} mm，"
        f"口径 {2*worst['sd']:.4f} mm，|R|/D = {worst['R_over_D']:.3f}"
        f"（常规研磨抛光要求 ≥ {hard:.2f}，优选 ≥ {params.get('prefer', 1.6):.2f}）。",
        {"per_surface": sorted(per, key=lambda p: p["R_over_D"])[:8]})


def radius_range(osd, analyses, metrics, params):
    lo, hi = params.get("min_radius", 0.30), params.get("max_radius", 5000.0)
    bad = []
    n = 0
    for s in _optical_surfaces(osd):
        R = M.radius_of(s)
        if abs(R) > 1e9:
            continue
        n += 1
        if abs(R) < lo or abs(R) > hi:
            bad.append({"surface": s["index"], "R": round(R, 4)})
    if not bad:
        return _res(0.0, hi, "mm", True,
                    f"全部 {n} 个球面半径落在 {lo:.2f}–{hi:.0f} mm 的可加工范围内。")
    w = bad[0]
    return _res(abs(w["R"]), hi, "mm", False,
                f"{len(bad)} 个面的半径超出可加工范围："
                + "、".join(f"面 {b['surface']}(R={b['R']:.3f})" for b in bad),
                {"offending": bad})


def face_slope(osd, analyses, metrics, params):
    hard = params.get("hard_deg", 55.0)
    worst = None
    per = []
    for s in _optical_surfaces(osd):
        R = M.radius_of(s)
        sd = M._f(s.get("semi_diameter"), 0.0)
        if abs(R) > 1e9 or sd <= 0:
            continue
        ang = M.face_slope_deg(R, sd)
        if ang is None:
            per.append({"surface": s["index"], "slope_deg": None})
            continue
        per.append({"surface": s["index"], "slope_deg": round(ang, 2)})
        if worst is None or ang > worst["slope_deg"]:
            worst = per[-1]
    if worst is None:
        return _skip("没有球面可评估。", "deg")
    passed = worst["slope_deg"] <= hard
    return _res(
        worst["slope_deg"], hard, "deg", passed,
        f"通光口径处面倾角最大的是面 {worst['surface']}：{worst['slope_deg']:.2f}°"
        f"（常规抛光舒适区 ≤{params.get('comfort_deg', 45):.0f}°，硬限 {hard:.0f}°）。",
        {"per_surface": sorted([p for p in per if p.get("slope_deg") is not None],
                               key=lambda p: -p["slope_deg"])[:8]})


# --------------------------------------------------------------------------- #
# C. manufacturability -- gaps and cementing
# --------------------------------------------------------------------------- #


def air_gap(osd, analyses, metrics, params):
    amin = params.get("min", 0.05)
    absmin = params.get("absolute_min", 0.03)
    steep = params.get("steep_min", 0.15)
    steep_deg = params.get("steep_slope_deg", 40.0)
    surfs = {s["index"]: s for s in osd.get("surfaces", [])}
    gaps = []
    for s in M.real_surfaces(osd):
        nxt = surfs.get(s["index"] + 1)
        if nxt is None:
            continue
        # an air gap is a non-glass thickness followed by a non-glass surface
        if (s.get("material") or "") or (nxt.get("material") or ""):
            nxt2 = surfs.get(s["index"] + 2)
            if nxt2 is None or (nxt.get("material") or ""):
                continue
        t = M._f(s.get("thickness"), 0.0)
        if t <= 0:
            continue
        # only count gaps between two glass elements (i.e. after a glass surface)
        prev = surfs.get(s["index"] - 1)
        if prev is None or not (prev.get("material") or ""):
            continue
        if (nxt.get("material") or ""):
            continue
        slope = M.face_slope_deg(M.radius_of(s), M._f(s.get("semi_diameter"), 0.0)) or 0.0
        need = steep if slope >= steep_deg else amin
        gaps.append({"surface": s["index"], "gap_mm": round(t, 5),
                     "required": need, "slope_deg": round(slope, 1)})
    if not gaps:
        return _skip("未识别出元件之间的空气间隔。", "mm")
    worst = min(gaps, key=lambda g: g["gap_mm"] / g["required"] if g["required"] else 1e9)
    passed = worst["gap_mm"] >= worst["required"]
    sev = "critical" if worst["gap_mm"] < absmin else None
    return _res(
        worst["gap_mm"], worst["required"], "mm", passed,
        f"最小空气间隔出现在面 {worst['surface']} 之后：{worst['gap_mm']:.5f} mm"
        f"（该面倾角 {worst['slope_deg']:.1f}°，要求 ≥ {worst['required']:.2f} mm；"
        f"绝对下限 {absmin:.2f} mm）。共识别 {len(gaps)} 个元件间空气间隔。",
        {"per_gap": sorted(gaps, key=lambda g: g["gap_mm"])[:8]}, sev)


def cemented_pair(osd, analyses, metrics, params):
    min_ct = params.get("min_ct", 0.80)
    max_mis = params.get("max_sd_mismatch", 0.30)
    cem = _cemented_surface_pairs(osd)
    if not cem:
        return _skip("处方中没有胶合面（相邻两面的材料均非空气）。", "mm")
    surfs = {s["index"]: s for s in osd.get("surfaces", [])}
    per = []
    bad = []
    for idx in sorted(cem):
        a, b = surfs[idx], surfs[idx + 1]
        sd1 = M._f(a.get("semi_diameter"), 0.0)
        sd2 = M._f(b.get("semi_diameter"), 0.0)
        mis = abs(sd1 - sd2)
        row = {"interface_surface": idx, "materials": [a.get("material"), b.get("material")],
               "sd_mismatch": round(mis, 4), "ct_first": round(M._f(a.get("thickness"), 0.0), 4)}
        per.append(row)
        if mis > max_mis:
            bad.append(row)
    if not bad:
        return _res(max(p["sd_mismatch"] for p in per), max_mis, "mm", True,
                    f"{len(per)} 个胶合面的配对口径差均 ≤ {max_mis:.2f} mm"
                    f"（最大 {max(p['sd_mismatch'] for p in per):.4f} mm）。",
                    {"per_interface": per})
    w = max(bad, key=lambda b: b["sd_mismatch"])
    return _res(w["sd_mismatch"], max_mis, "mm", False,
                f"{len(bad)} 个胶合面的配对口径差超过 {max_mis:.2f} mm，"
                f"最大在面 {w['interface_surface']}（{w['materials'][0]}/{w['materials'][1]}）："
                f"{w['sd_mismatch']:.4f} mm。胶层弯月面过厚会使定心基准含糊。",
                {"offending": bad})


def cemented_cte(osd, analyses, metrics, params):
    table = params.get("cte_table", {})
    cem = _cemented_surface_pairs(osd)
    surfs = {s["index"]: s for s in osd.get("surfaces", [])}
    per = []
    unknown = []
    for idx in sorted(cem):
        a, b = surfs[idx], surfs[idx + 1]
        ma, mb = a.get("material") or "", b.get("material") or ""
        ca, cb = table.get(ma), table.get(mb)
        if ca is None or cb is None:
            unknown.append({"interface_surface": idx, "materials": [ma, mb]})
            continue
        per.append({"interface_surface": idx, "materials": [ma, mb],
                    "cte": [ca, cb], "delta": round(abs(ca - cb), 3)})
    if not per:
        return _skip(
            f"胶合面 {len(unknown)} 个，但其玻璃 CTE 不在本地表中"
            f"（{', '.join('/'.join(u['materials']) for u in unknown[:4])}），无法评估。",
            "1/K")
    worst = max(per, key=lambda p: p["delta"])
    review = params.get("review", 3.0e-6)
    passed = worst["delta"] * 1e-6 <= params.get("max_ok", 1.5e-6)
    sev = "major" if worst["delta"] * 1e-6 > review else None
    return _res(
        round(worst["delta"] * 1e-6, 9), params.get("max_ok", 1.5e-6), "1/K", passed,
        f"CTE 失配最大的胶合面是面 {worst['interface_surface']}"
        f"（{worst['materials'][0]} {worst['cte'][0]:.2f} / {worst['materials'][1]} {worst['cte'][1]:.2f}，"
        f"ΔCTE = {worst['delta']:.2f}×10⁻⁶/K）。判据：≤1.0 稳健，1.0–1.5 可接受，"
        f">3.0 需设计评审。",
        {"per_interface": per, "unknown": unknown}, sev)


# --------------------------------------------------------------------------- #
# D. spec / modelling correctness
# --------------------------------------------------------------------------- #


def duplicate_fields(osd, analyses, metrics, params):
    dups = M.field_duplicates(osd)
    n_decl = len(osd.get("system", {}).get("fields", []))
    n_eff = M.effective_field_count(osd)
    if not dups:
        return _res(0.0, 0.0, "1", True,
                    f"{n_decl} 个视场坐标互不相同（有效视场 {n_eff} 个）。")
    desc = "；".join(f"视场 {'、'.join(str(i) for i in d['indices'])} 坐标完全相同 "
                     f"(x={d['x']}, y={d['y']})" for d in dups)
    return _res(
        float(len(dups)), 0.0, "1", False,
        f"共声明 {n_decl} 个视场，但只有 {n_eff} 个有效视场：{desc}。"
        f"重复视场会让 Zemax 对同一物点重复采样——点列图/MTF/场曲出现完全重合的曲线，"
        f"评价函数中该视场权重被重复计入，而真正的中间视场没有被评价。",
        {"duplicates": dups, "n_declared": n_decl, "n_effective": n_eff})


def wavelength_setup(osd, analyses, metrics, params):
    ws = osd.get("system", {}).get("wavelengths", [])
    n = len(ws)
    prim = [w for w in ws if w.get("primary")]
    need = params.get("min_wavelengths", 3)
    if n == 0:
        return _skip("处方中没有波长定义。", "1")
    passed = n >= need and len(prim) == 1
    nms = "、".join(f"{w['nm']:.4f}" for w in ws)
    detail = {"n": n, "primary": [w["nm"] for w in prim], "wavelengths_nm": [w["nm"] for w in ws]}
    if len(prim) != 1:
        return _res(n, need, "1", False,
                    f"共 {n} 个波长（{nms} nm），但主波长数量为 {len(prim)}（应为 1）。"
                    f"没有唯一主波长时 Zemax 取第一个波长为参考，近轴量与焦距会随之漂移。",
                    detail)
    return _res(n, need, "1", passed,
                f"共 {n} 个波长（{nms} nm），主波长 {prim[0]['nm']:.4f} nm。", detail)


def stop_aperture(osd, analyses, metrics, params):
    st = M.stop_audit(osd)
    if not st.get("found"):
        return _skip(f"光阑面 {st.get('stop_surface')} 不在面列表中。", "1")
    surfs = {s["index"]: s for s in osd.get("surfaces", [])}
    optical = []
    for k in (st["stop_surface"] - 1, st["stop_surface"] + 1):
        s = surfs.get(k)
        if s is None:
            continue
        if (s.get("type") or "") in M.NON_MANUFACTURED_TYPES:
            continue
        sd = M._f(s.get("semi_diameter"), 0.0)
        if sd > 0:
            optical.append({"index": k, "semi_diameter": sd})
    if not optical:
        return _skip("光阑两侧没有可比的光学面。", "1")
    med = sorted(o["semi_diameter"] for o in optical)[len(optical) // 2]
    ratio = st["semi_diameter"] / med if med else None
    maxr = params.get("max_ratio", 5.0)
    passed = ratio is not None and ratio <= maxr
    paraxial_note = ""
    if st.get("is_paraxial_neighbour"):
        paraxial_note = "（另一侧是 Paraxial 面，非实体光学面，已排除）"
    return _res(
        round(ratio, 3) if ratio else None, maxr, "1", passed,
        f"光阑在第 {st['stop_surface']} 面，半口径 {st['semi_diameter']:.4f} mm；"
        f"相邻实体光学面半口径为 "
        + "、".join(f"面 {o['index']}={o['semi_diameter']:.4f}" for o in optical)
        + f"{paraxial_note}，中位数 {med:.4f} mm，比值 {ratio:.2f}。"
        f"光阑半口径远大于相邻光学面时，它实际上没有限制光束锥，"
        f"系统孔径由别处决定，光阑位置作为设计变量是失效的。",
        {"stop": st, "optical_neighbours": optical, "median": med})


def microscope_magnification(osd, analyses, metrics, params):
    mc = M.microscope_convention(osd, metrics)
    if mc.get("magnification_from_efl") is None:
        return _skip("模型中没有 Paraxial 管镜面，无法按 M = f_tube/f_obj 校验倍率。", "%")
    dev = mc["deviation_pct"]
    tol = params.get("tolerance_pct", 5.0)
    passed = abs(dev) <= tol
    return _res(
        round(dev, 3), tol, "%", passed,
        f"管镜焦距 {mc['tube_lens']['thickness']:.3f} mm（面 {mc['tube_lens']['surface']}），"
        f"物镜 EFL = {mc['efl_objective']:.6f} mm，按 M = f_tube/f_obj 得 "
        f"{mc['magnification_from_efl']:.3f}×；模型近轴放大率 PMAG = {mc['pmag']:.4f}×，"
        f"偏差 {dev:+.2f}%（国标倍率偏差允许 ±{tol:.0f}%）。",
        mc)


def cover_glass(osd, analyses, metrics, params):
    """Check the cover glass only when its role is explicit.

    A plate can be a cover glass, a filter or a protection window.  Plane
    surfaces / 0.17 mm / N-BK7 are not sufficient; the role must come from an
    explicit prescription comment or a contract surface mapping.
    """
    nominal = params.get("nominal_thickness", 0.17)
    info = M.cover_glass_element(osd)
    if info.get("status") != "VERIFIED" or info.get("role") != "cover_glass":
        return _skip(
            "未能从处方注释确认盖玻片角色；平板可能是滤光片/保护玻璃，"
            f"不按厚度或材料猜测。证据：{info.get('evidence', '')}", "mm")
    found = info["element"]
    t = found["ct"]
    passed = abs(t - nominal) <= params.get("tol_g", 0.04)
    return _res(
        round(t, 4), nominal, "mm", passed,
        f"处方注释确认盖玻片（面 {found['first_surface']}–{found['last_surface']}，"
        f"{found['material'] or '未指定材料'}），厚度 {t:.4f} mm；{info['evidence']}；"
        f"国标 0.17 mm（G 型 0/−0.04，P 型 0/−0.02）。",
        {"element": found, "role_evidence": info["evidence"]})


# --------------------------------------------------------------------------- #
# E. geometric aberration budgets
# --------------------------------------------------------------------------- #


def astigmatism_budget(osd, analyses, metrics, params):
    """Astigmatism measured against the image-space blur it actually causes.

    Getting the normalisation right took two attempts; both failure modes are
    recorded here because they are easy to repeat.

    1. **Dividing by image height** (10.7 mm / 11 mm ~ 0.98) is meaningless: the
       image height is set by the tube lens, not by the aberration.

    2. **Dividing by the image-space depth of focus** ``lambda/(2*NA'^2)`` is
       also wrong for a high-magnification reducer.  With NA' = NA/|M| =
       0.9/100 = 0.009, the image-space DOF is ``0.5876 um / (2*0.009^2)``
       ~ 3.6 m -- so a 10.7 mm focus shift "passes" trivially.  The DOF formula
       assumes the aberration is measured in the *same* space as the NA, which
       is not the case here: Zemax reports the field-curvature focus shift in
       image space, but the resolving power of a microscope is set by the
       *object-side* NA.

    The physically meaningful comparison is: **how large is the T/S focal split
    compared with the image-space diffraction-limited spot (Airy radius)?**
    A split of one Airy radius is the threshold at which the tangential and
    sagittal images are clearly separated; the per-class budgets below are in
    units of Airy radii.

        Airy radius  r = 1.22 * lambda * F/#_image
        F/#_image    = 1 / (2 * NA')
        ratio        = |T - S| / r
    """
    fcd = M.fcd_summary(analyses)
    if not fcd.get("available"):
        return _skip("analyses.json 中没有场曲/像散数据。", "1")
    cls = M.system_class(osd, metrics)
    budget = params.get("budget_airy", {}).get(cls, 150.0)
    fo = M.first_order(osd, metrics)
    na_img = _image_na(osd, fo)
    if not na_img:
        return _skip("无法确定像方 NA，无法计算艾里斑半径。", "1")
    wl_nm = _primary_wavelength_um(osd)
    fno_img = 1.0 / (2.0 * na_img)
    airy_mm = 1.22 * (wl_nm * 1e-6) * fno_img     # nm -> mm
    astig = abs(fcd["max_astig"])
    ratio = astig / airy_mm if airy_mm > 1e-12 else float("inf")
    passed = ratio <= budget
    return _res(
        round(ratio, 3), budget, "×Airy", passed,
        f"最大像散 {astig:.4f} mm（{fcd['max_astig_series']}，"
        f"物方视场高度 {fcd['max_astig_at_h']:.4f} mm）；像方 NA' = {na_img:.5f}，"
        f"主波长 {wl_nm:.4f} nm，像方 F/# = {fno_img:.3f}，"
        f"艾里斑半径 r = 1.22·λ·F/# = {airy_mm*1000:.4f} µm；"
        f"像散 = {ratio:.1f} × r（{cls} 预算 ≤ {budget:.0f} × r）。",
        {"max_astig_mm": astig, "airy_radius_um": round(airy_mm * 1000, 4),
         "image_na": round(na_img, 6), "image_fno": round(fno_img, 4),
         "system_class": cls})


def field_curvature(osd, analyses, metrics, params):
    """Field curvature measured in image-space Airy radii.

    Same normalisation as :func:`astigmatism_budget` (see its docstring for why
    DOF is *not* the right scale here): the focus shift reported by Zemax is in
    image space, so it must be compared with the image-space diffraction spot

        Airy radius r = 1.22 · λ · F/#_image,   F/#_image = 1 / (2·NA')

    and the per-class budgets are in units of ``r``.
    """
    fcd = M.fcd_summary(analyses)
    if not fcd.get("available"):
        return _skip("analyses.json 中没有场曲数据。", "1")
    fo = M.first_order(osd, metrics)
    na_img = _image_na(osd, fo)
    if not na_img:
        return _skip("无法确定像方 NA。", "1")
    wl_nm = _primary_wavelength_um(osd)          # nm
    fno_img = 1.0 / (2.0 * na_img)
    airy_mm = 1.22 * (wl_nm * 1e-6) * fno_img    # nm -> mm
    cls = M.system_class(osd, metrics)
    budget = params.get("budget_airy", {}).get(cls, 60.0)
    t = fcd["max_field_curvature_t"]
    s = fcd["max_field_curvature_s"]
    ratio = max(abs(t), abs(s)) / airy_mm if airy_mm > 1e-12 else float("inf")
    passed = ratio <= budget
    split = abs(t - s)
    return _res(
        round(ratio, 3), budget, "×Airy", passed,
        f"边缘视场 T 焦移 {t:.4f} mm、S 焦移 {s:.4f} mm；像方 NA' = {na_img:.5f}，"
        f"像方 F/# = {fno_img:.3f}，主波长 {wl_nm:.4f} nm，"
        f"艾里斑半径 r = 1.22·λ·F/# = {airy_mm*1000:.4f} µm；"
        f"最大焦移 = {ratio:.1f} × r（{cls} 预算 ≤ {budget:.0f} × r）。"
        f"T/S 分离 {split:.4f} mm —— T 与 S 同时偏移是场曲，只有分裂才是像散。",
        {"t_edge_mm": t, "s_edge_mm": s, "airy_radius_um": round(airy_mm * 1000, 4),
         "ts_split_mm": round(split, 6), "system_class": cls})


def _primary_wavelength_um(osd) -> float:
    """Primary wavelength in **nm** (the name is historical; keep the unit explicit)."""
    wl = osd.get("system", {}).get("wavelengths", [])
    prim = next((w for w in wl if w.get("primary")), wl[0] if wl else None)
    return prim["nm"] if prim else 550.0


def _image_na(osd, fo) -> float | None:
    """Image-space NA.

    * microscope (ObjectSpaceNA): NA' = NA / |PMAG|
    * otherwise: NA' = 1 / (2·F#)
    """
    na = fo.get("na_object")
    pmag = fo.get("pmag")
    if na and pmag and abs(pmag) > 1e-9:
        return na / abs(pmag)
    fno = fo.get("fno")
    if fno and fno > 0:
        return 1.0 / (2.0 * fno)
    return None


def distortion(osd, analyses, metrics, params):
    fcd = M.fcd_summary(analyses)
    if not fcd.get("available"):
        return _skip("analyses.json 中没有畸变数据。", "%")
    cls = M.system_class(osd, metrics)
    lim = params.get("limit_pct", {}).get(cls, 3.0)
    val = fcd["max_distortion_pct"]
    passed = val <= lim
    return _res(val, lim, "%", passed,
                f"全视场最大相对畸变 {val:.4f}%（{cls} 预算 ≤{lim:.1f}%）。"
                f"畸变不改变清晰度，只改变像的几何位置。",
                {"system_class": cls})


# --------------------------------------------------------------------------- #
# F. chromatic
# --------------------------------------------------------------------------- #


#: Glass catalog (nd, vd) used when the OSD does not carry index data.
#: Values are the nominal catalog entries recorded in
#: ``microscope_100x/materials/glass_match_report.md`` §1–§3 and
#: ``manufacturability_limits.md`` §8 (both derived from the local AGF files).
GLASS_CATALOG = {
    "S-FPL53": [1.438750, 94.9460],
    "S-FPL51": [1.496999, 81.5459],
    "H-FK95N": [1.437800, 94.5234],
    "H-FK61": [1.497000, 81.6128],
    "FCD1B": [1.497100, 81.6100],
    "FCD10A": [1.458600, 90.1949],
    "K-GFK70": [1.569070, 71.3043],
    "H-ZPK7": [1.569070, 71.3043],
    "K-LAFK58": [1.695600, 59.0574],
    "N-KZFS11": [1.637750, 42.4102],
    "D-LAF50": [1.774000, 49.5904],
    "H-LAF50B": [1.772500, 49.5990],
    "BPH50": [1.740000, 31.7100],
    "S-NBH53": [1.737999, 32.2613],
    "N-BK7": [1.516800, 64.1700],
    "SK16": [1.620410, 60.3200],
    "F2": [1.620040, 36.3700],
}


def _glass_props(osd, params):
    """Return [(surface_index, material, nd, vd)] for every glass surface.

    ``osd.surfaces[i].glass`` only carries ``{"name": ...}`` in the current
    pipeline (the catalog lookup in ``core.osd`` never populates nd/vd), so the
    shared :data:`GLASS_CATALOG` is the primary source; ``params["catalog"]``
    (when a rule carries one) overrides it, and the glass record is the last
    fallback.
    """
    cat = dict(GLASS_CATALOG)
    cat.update(params.get("catalog") or {})
    out = []
    for s in osd.get("surfaces", []):
        mat = s.get("material") or ""
        if not mat:
            continue
        gl = s.get("glass") or {}
        nd = gl.get("nd")
        vd = gl.get("vd")
        if (not nd or not vd) and mat in cat:
            nd, vd = cat[mat]
        if nd and vd:
            out.append({"surface": s["index"], "material": mat, "nd": nd, "vd": vd})
    return out


def glass_resolution(osd, analyses, metrics, params):
    """Detect placeholder/corrupt glass names (B4).

    A name outside the local catalog but with normal syntax is *unknown*
    (UNVERIFIED), not a pass.  A name containing ``_``/``NOT`` is a corrupted
    placeholder and fails: no nd/vd-based rule or cross-engine check can be
    trusted after such an edit.
    """
    surfs = [s for s in osd.get("surfaces", []) if (s.get("material") or "")
             and s.get("material") not in ("", "MIRROR")]
    if not surfs:
        return _skip("处方中没有玻璃材料。", "1")
    unresolved, bad = [], []
    for s in surfs:
        mat = str(s.get("material") or "")
        gl = s.get("glass") or {}
        known = (mat in GLASS_CATALOG or
                 (gl.get("nd") is not None and gl.get("vd") is not None) or
                 mat.upper() in ("AIR",))
        if not known:
            unresolved.append(mat)
            if "_" in mat or "NOT" in mat.upper() or len(mat.strip()) < 2:
                bad.append(mat)
    if bad:
        return _res(0.0, 0.0, "1", False,
                    "发现损坏/占位的玻璃牌号：" + "、".join(sorted(set(bad))) +
                    "。材料身份不成立，基于 nd/vd 的审查与评价不可信。",
                    {"unresolved": sorted(set(unresolved)), "bad": sorted(set(bad))})
    if unresolved:
        return _skip("以下玻璃不在本地目录，且 OSD 未带 nd/vd：" +
                     "、".join(sorted(set(unresolved))) +
                     "；需真实目录核验，不能当作已通过。", "1",
                     value=float(len(set(unresolved))), threshold=0.0)
    return _res(0.0, 0.0, "1", True,
                f"全部 {len(surfs)} 个玻璃面材料均可解析。",
                {"materials": sorted({s.get("material") for s in surfs})})


def glass_pair_abbe(osd, analyses, metrics, params):
    cem = _cemented_surface_pairs(osd)
    if not cem:
        return _skip("处方中没有胶合面，无法评估胶合对阿贝数差。", "1")
    surfs = {s["index"]: s for s in osd.get("surfaces", [])}
    props = {p["surface"]: p for p in _glass_props(osd, params)}
    min_diff = params.get("min_abbe_diff", 15.0)
    per = []
    for idx in sorted(cem):
        a, b = props.get(idx), props.get(idx + 1)
        if not a or not b:
            continue
        diff = abs(a["vd"] - b["vd"])
        per.append({"interface_surface": idx,
                    "materials": [a["material"], b["material"]],
                    "vd": [round(a["vd"], 2), round(b["vd"], 2)],
                    "delta_vd": round(diff, 2)})
    if not per:
        return _skip("胶合面两侧玻璃的 nd/vd 无法确定（目录中无此玻璃）。", "1")
    worst = max(per, key=lambda p: p["delta_vd"])
    passed = worst["delta_vd"] >= min_diff
    return _res(
        worst["delta_vd"], min_diff, "1", passed,
        f"阿贝数差最大的胶合面是面 {worst['interface_surface']}"
        f"（{worst['materials'][0]} vd={worst['vd'][0]:.2f} / "
        f"{worst['materials'][1]} vd={worst['vd'][1]:.2f}，Δvd = {worst['delta_vd']:.2f}）。"
        f"消色差条件 φ1/v1 + φ2/v2 = 0；Δvd 太小则需极大光焦度才能抵消色差。",
        {"per_interface": per})


def partial_dispersion(osd, analyses, metrics, params):
    """Does the prescription contain a glass pair that can correct secondary spectrum?

    The check is a *prescription-level prior*: if no pair of glasses in the
    design has both a large Abbe difference and a large partial-dispersion
    anomaly, secondary spectrum cannot be corrected no matter how the radii are
    optimised.  It therefore needs only the glass list, not the analysis data.
    """
    pgf = params.get("pgf", {})
    a0, a1 = params.get("normal_line", [0.648480, -0.00173467])
    props = _glass_props(osd, params)
    if not props:
        return _skip("无法确定玻璃的 nd/vd。", "1")
    rows = []
    missing = []
    for p in props:
        if p["material"] not in pgf:
            missing.append(p["material"])
            continue
        normal = a0 + a1 * p["vd"]
        rows.append({"material": p["material"], "vd": round(p["vd"], 2),
                     "pgf": pgf[p["material"]],
                     "delta_pgf": round(pgf[p["material"]] - normal, 4)})
    if not rows:
        return _skip(
            "处方中的玻璃（" + "、".join(sorted(set(missing))[:6]) +
            "）没有 PgF 数据，无法评估部分色散异常。", "1")
    need = params.get("min_pgf_anomaly", 0.005)
    need_vd = params.get("min_abbe_diff", 20.0)
    best = None
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            a, b = rows[i], rows[j]
            dv = abs(a["vd"] - b["vd"])
            dp = abs(a["delta_pgf"] - b["delta_pgf"])
            if dv >= need_vd and (best is None or dp > best["delta_pgf_span"]):
                best = {"pair": [a["material"], b["material"]],
                        "vd_span": round(dv, 2), "delta_pgf_span": round(dp, 4)}
    if best is None:
        return _res(0.0, need, "1", False,
                    f"处方中没有任何一对玻璃同时满足 Δvd ≥ {need_vd:.0f} 与可用的 PgF 异常，"
                    f"二级光谱在物理上无法校正。",
                    {"glasses": rows})
    passed = best["delta_pgf_span"] >= need
    return _res(
        best["delta_pgf_span"], need, "1", passed,
        f"部分色散异常最强的一对是 {best['pair'][0]} / {best['pair'][1]}，"
        f"Δvd = {best['vd_span']:.2f}，ΔPgF 跨度 = {best['delta_pgf_span']:.4f}"
        f"（复消色差建议 ≥ {need:.3f}）。",
        {"best_pair": best, "glasses": rows})


# --------------------------------------------------------------------------- #
# G. performance
# --------------------------------------------------------------------------- #


def mtf_mid_worst(osd, analyses, metrics, params):
    mt = M.mtf_summary(analyses)
    if not mt.get("available"):
        return _skip("analyses.json 中没有 MTF 数据。", "1")
    cls = M.system_class(osd, metrics)
    target = params.get("target", {}).get(cls, 0.25)
    worst = mt.get("worst_T_mid")
    if not worst or worst.get("T") is None:
        return _skip("无法在中频处插值出 MTF。", "1")
    val = worst["T"]
    passed = val >= target
    f = mt["probes"]["mid"]["freq_lpmm"]
    return _res(
        val, target, "1", passed,
        f"中频 {f:.2f} lp/mm（= 0.5 × 分析带宽上限 {mt['fmax_lpmm']:.1f} lp/mm）处，"
        f"子午 MTF 最差视场为 {worst['description']}：T = {val:.4f}，S = {worst['S']:.4f}"
        f"（{cls} 目标 ≥ {target:.2f}）。",
        {"probe": mt["probes"]["mid"], "worst": worst, "system_class": cls})


def mtf_high_freq(osd, analyses, metrics, params):
    mt = M.mtf_summary(analyses)
    if not mt.get("available"):
        return _skip("analyses.json 中没有 MTF 数据。", "1")
    probe = mt["probes"]["hi"]
    vals = [r["T"] for r in probe["fields"] if r["T"] is not None]
    if not vals:
        return _skip("高频处无法插值。", "1")
    val = min(vals)
    lim = params.get("min_value", 0.01)
    passed = val > lim
    return _res(val, lim, "1", passed,
                f"{probe['freq_lpmm']:.2f} lp/mm（0.8 × 带宽上限）处最差子午 MTF = {val:.5f}"
                f"（判据 > {lim:.3f}）。注意：若分析带宽本身远超衍射截止频率，本条会误报。",
                {"probe": probe})


def spot_vs_airy(osd, analyses, metrics, params):
    sp = M.spot_summary(analyses)
    if not sp.get("available"):
        return _skip("analyses.json 中没有点列图数据。", "1")
    fo = M.first_order(osd, metrics)
    fno = fo.get("fno")
    wl = osd.get("system", {}).get("wavelengths", [])
    prim = next((w for w in wl if w.get("primary")), wl[0] if wl else None)
    if not fno or not prim:
        return _skip("无法确定 F 数或主波长，无法计算艾里斑半径。", "1")
    lam_um = prim["nm"] / 1000.0
    r_airy = 1.22 * lam_um * fno
    worst = sp["worst_rms"]
    ratio = worst / r_airy
    lim = params.get("max_ratio", 2.0)
    passed = ratio <= lim
    return _res(
        round(ratio, 3), lim, "1", passed,
        f"最差视场（{sp['worst_field']}）RMS 光斑 {worst:.4f} µm；"
        f"艾里斑半径 r = 1.22·λ·F# = 1.22×{lam_um:.4f} µm×{fno:.4f} = {r_airy:.3f} µm；"
        f"比值 {ratio:.2f}（判据 ≤ {lim:.1f}）。",
        {"rms_um": worst, "airy_um": round(r_airy, 4), "fno": fno,
         "primary_nm": prim["nm"]})


def wavefront_rms(osd, analyses, metrics, params):
    wf = M.wavefront_summary(analyses)
    if wf.get("rms_waves") is None:
        return _skip("analyses.json 中没有可解析的波前 RMS。", "waves")
    val = wf["rms_waves"]
    lim = params.get("marechal", 0.071)
    passed = val <= lim
    return _res(val, lim, "waves", passed,
                f"轴上波前 RMS = {val:.4f} λ，PV = {wf.get('pv_waves')} λ"
                f"（Marechal 判据 RMS ≤ {lim:.3f} λ ⇒ Strehl ≥ 0.8）。"
                f"注意该判据只对轴上/小视场成立。",
                {"pv_waves": wf.get("pv_waves"), "header": wf.get("header")})


def encircled_energy(osd, analyses, metrics, params):
    ee = M.encircled_energy_summary(analyses)
    if not ee.get("available"):
        return _skip("analyses.json 中没有圈入能量数据。", "1")
    lim_row = next((r for r in ee["series"] if "衍射极限" in (r["description"] or "")), None)
    fields = [r for r in ee["series"] if r is not lim_row and r["ee80_um"]]
    if not lim_row or not lim_row["ee80_um"] or not fields:
        return _skip("缺少衍射极限参考或视场 EE80 数据。", "1")
    worst = max(fields, key=lambda r: r["ee80_um"])
    ratio = worst["ee80_um"] / lim_row["ee80_um"]
    maxr = params.get("max_ratio", 2.0)
    passed = ratio <= maxr
    return _res(
        round(ratio, 3), maxr, "1", passed,
        f"EE80 半径最大的是视场 {worst['description']}：{worst['ee80_um']:.2f} µm；"
        f"衍射极限 {lim_row['ee80_um']:.2f} µm，比值 {ratio:.2f}（判据 ≤ {maxr:.1f}）。",
        {"series": ee["series"]})


# --------------------------------------------------------------------------- #
# H. structural sanity
# --------------------------------------------------------------------------- #


def asphere_usage(osd, analyses, metrics, params):
    na = M.first_order(osd, metrics).get("na_object")
    thr = params.get("na_threshold", 0.8)
    if na is None:
        return _skip("无法确定物方 NA。", "1")
    if na < thr:
        return _res(na, thr, "1", True, f"物方 NA = {na:.3f} < {thr:.2f}，不要求非球面。")
    asp = [s["index"] for s in osd.get("surfaces", []) if s.get("asphere")]
    passed = len(asp) > 0
    return _res(float(len(asp)), 1.0, "1", passed,
                f"物方 NA = {na:.3f} ≥ {thr:.2f}，处方中非球面数量 = {len(asp)}"
                f"{'（面 ' + '、'.join(map(str, asp)) + '）' if asp else '（全球面方案）'}。"
                f"全球面并非错误，但需在设计说明中明确取舍。",
                {"asphere_surfaces": asp, "na": na})


def working_distance(osd, analyses, metrics, params):
    surfs = osd.get("surfaces", [])
    if not surfs:
        return _skip("处方为空。", "mm")
    # 工作距：物面到首个实体光学面的轴向距离（含盖玻片厚度）
    wd = 0.0
    for s in surfs:
        if s.get("index") == 0:
            wd += M._f(s.get("thickness"), 0.0)
            continue
        if (s.get("type") or "") in M.NON_MANUFACTURED_TYPES:
            break
        wd += M._f(s.get("thickness"), 0.0)
        if (s.get("material") or "") and not M.is_plate(s):
            break
    fo = M.first_order(osd, metrics)
    efl = fo.get("efl")
    if not efl:
        return _skip("无法确定 EFL。", "mm")
    ratio = wd / efl
    lim = params.get("min_wd_over_efl", 0.02)
    passed = ratio >= lim
    return _res(
        round(ratio, 4), lim, "1", passed,
        f"物面到首个实体透镜面的轴向距离 {wd:.4f} mm（含盖玻片），EFL = {efl:.4f} mm，"
        f"WD/EFL = {ratio:.4f}（经验下限 {lim:.3f}）。"
        f"高 NA 干式物镜因前组深弯月而工作距极短，但短到与盖玻片同量级时装配不可用。",
        {"wd_mm": round(wd, 4), "efl_mm": efl})


# --------------------------------------------------------------------------- #
# registry
# --------------------------------------------------------------------------- #

CHECKS = {
    # A. thickness
    "center_thickness": center_thickness,
    "edge_thickness": edge_thickness,
    "edge_thickness_negative": edge_thickness_negative,
    "aspect_ratio": aspect_ratio,
    # B. surface geometry
    "surface_off_sphere": surface_off_sphere,
    "radius_over_diameter": radius_over_diameter,
    "radius_range": radius_range,
    "face_slope": face_slope,
    # C. gaps / cementing
    "air_gap": air_gap,
    "cemented_pair": cemented_pair,
    "cemented_cte": cemented_cte,
    # D. spec
    "duplicate_fields": duplicate_fields,
    "wavelength_setup": wavelength_setup,
    "stop_aperture": stop_aperture,
    "microscope_magnification": microscope_magnification,
    "cover_glass": cover_glass,
    # E. geometric
    "astigmatism_budget": astigmatism_budget,
    "field_curvature": field_curvature,
    "distortion": distortion,
    # F. chromatic / material identity
    "glass_resolution": glass_resolution,
    "glass_pair_abbe": glass_pair_abbe,
    "partial_dispersion": partial_dispersion,
    # G. performance
    "mtf_mid_worst": mtf_mid_worst,
    "mtf_high_freq": mtf_high_freq,
    "spot_vs_airy": spot_vs_airy,
    "wavefront_rms": wavefront_rms,
    "encircled_energy": encircled_energy,
    # H. structural
    "asphere_usage": asphere_usage,
    "working_distance": working_distance,
}


def run_check(name: str, osd, analyses, metrics, params: dict) -> dict:
    fn = CHECKS.get(name)
    if fn is None:
        return _skip(f"检查函数 {name} 未实现。")
    try:
        return fn(osd, analyses, metrics, params or {})
    except Exception as exc:  # a broken check must never break the review
        return _skip(f"检查 {name} 执行失败：{type(exc).__name__}: {exc}")


def verify_sources() -> dict:
    """Cross-check that every ``source.ref`` resolves to a bibliography entry."""
    from .kb import load_rules, load_aberrations

    import yaml
    import os
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kb", "sources.yaml")
    with open(path, "r", encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    known = {s["id"]: s for s in doc.get("sources", [])}
    shorts = {s["short"] for s in doc.get("sources", [])}

    unresolved = []
    for r in load_rules():
        ref = (r.get("source") or {}).get("ref") or ""
        if (r.get("source") or {}).get("kind") == "inference":
            continue
        if not _ref_resolves(ref, known, shorts):
            unresolved.append({"rule": r["id"], "ref": ref})
    for a in load_aberrations():
        ref = (a.get("source") or {}).get("ref") or ""
        if (a.get("source") or {}).get("kind") == "inference":
            continue
        if not _ref_resolves(ref, known, shorts):
            unresolved.append({"aberration": a["id"], "ref": ref})
    return {"n_sources": len(known), "unresolved": unresolved,
            "ok": not unresolved}


def _ref_resolves(ref: str, known: dict, shorts: set) -> bool:
    """A ref resolves if it *names* a bibliography entry.

    Accepted forms (all used in the KB):
      * ``"<source id>"``
      * ``"<short>：<topic>"``   e.g. ``"三级像差理论（经典教材结论）：球差…"``
      * ``"<file path> §n …"``   e.g. ``"microscope_100x/materials/manufacturability_limits.md §4"``
      * ``"<short>；<extra>"``   e.g. ``"…glass_match_report.md §5；EP3557302A1 …"``
    """
    if not ref:
        return False
    if ref in known:
        return True
    for s in shorts:
        if s and s in ref:
            return True
    return False
