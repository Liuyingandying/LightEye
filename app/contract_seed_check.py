# -*- coding: utf-8 -*-
"""Design Contract ↔ Seed basic consistency (Phase 1 Task 7).

The seed is a real ZMX; this check only compares a small set of contract
targets that are available in the KB case record (EFL, F/#/NA, field,
wavelength, system class, element count).  It is not a substitute for an OSD
comparison; it is the minimum guard before a seed is accepted into a project.

Status:
  PASS       every available check matches;
  FAIL       at least one available check mismatches (blocking);
  UNVERIFIED no check could be made (or some are missing); not a pass.
"""
from __future__ import annotations

import math

from . import design_contract as DC

TOL = {"efl_rel": 0.05, "fno_rel": 0.05, "na_abs": 0.02,
       "field_rel": 0.05, "wl_nm": 1.0}


def _num(value):
    try:
        v = float(value)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def _check(key, label, measured, target, unit, status, detail):
    return {"key": key, "label": label, "measured": measured, "target": target,
            "unit": unit, "status": status, "detail": detail}


def check_contract_seed(contract: dict | None, conditions: dict | None,
                        case_class: str = "") -> dict:
    cond = conditions if isinstance(conditions, dict) else {}
    checks = []
    if not isinstance(contract, dict) or not contract:
        return {"status": "UNVERIFIED", "ok": False, "checks": [],
                "reason": "没有 Design Contract，不能校验 Seed"}
    params = contract.get("parameters") or {}
    if not isinstance(params, dict):
        params = {}

    def cell(key):
        c = params.get(key)
        return c if isinstance(c, dict) and c.get("value") not in (None, "", []) else None

    wanted_class = str(contract.get("system_class") or "")
    got_class = str(case_class or cond.get("system_class") or "")
    if wanted_class and got_class:
        st = "PASS" if wanted_class == got_class else "FAIL"
        checks.append(_check("system_class", "系统类型", got_class, wanted_class, "",
                             st, "案例类型与合同一致" if st == "PASS" else
                             f"案例 {got_class} 与合同 {wanted_class} 不同"))
    else:
        checks.append(_check("system_class", "系统类型", got_class, wanted_class, "",
                             "UNVERIFIED", "合同或案例缺少系统类型"))

    efl = cell("efl_mm")
    rec_efl = _num(cond.get("efl_mm"))
    if efl is not None and rec_efl is not None:
        target = _num(efl.get("value"))
        rel = abs(rec_efl - target) / abs(target) if target else None
        st = "PASS" if rel is not None and rel <= TOL["efl_rel"] else "FAIL"
        checks.append(_check("efl_mm", "EFL", rec_efl, target, "mm", st,
                             f"相对差 {rel*100:.2f}%" if rel is not None else "目标无效"))
    else:
        checks.append(_check("efl_mm", "EFL", rec_efl, _num(efl.get("value")) if efl else None,
                             "mm", "UNVERIFIED", "合同或案例缺少 EFL"))

    fno = cell("f_number")
    rec_fno = _num(cond.get("working_fno"))
    if fno is not None and rec_fno is not None:
        target = _num(fno.get("value"))
        rel = abs(rec_fno - target) / abs(target) if target else None
        st = "PASS" if rel is not None and rel <= TOL["fno_rel"] else "FAIL"
        checks.append(_check("f_number", "F/#", rec_fno, target, "", st,
                             f"相对差 {rel*100:.2f}%" if rel is not None else "目标无效"))
    else:
        na = cell("na")
        rec_na = _num(cond.get("na"))
        if na is not None and rec_na is not None:
            target = _num(na.get("value"))
            st = "PASS" if target is not None and abs(rec_na - target) <= TOL["na_abs"] else "FAIL"
            checks.append(_check("na", "NA", rec_na, target, "", st,
                                 f"绝对差 {abs(rec_na-target):.3f}" if target is not None else "目标无效"))
        else:
            checks.append(_check("f_number", "F/# / NA", rec_fno, None, "",
                                 "UNVERIFIED", "合同或案例缺少 F#/NA"))

    # Field: compare a contract image/object height with the max case field
    # height.  A contract field angle is converted to a paraxial image height
    # only for an infinite conjugate with a known EFL; comparing degrees with
    # millimetres would produce a meaningless PASS/FAIL.
    heights = cond.get("field_heights") or []
    rec_h = max((abs(_num(h)) for h in heights if _num(h) is not None), default=None)
    if not heights or rec_h is None:
        checks.append(_check("field_deg", "视场", None, None, "",
                             "UNVERIFIED", "案例没有可比的视场数据"))
    elif cell("image_height_mm") is not None:
        target = _num(cell("image_height_mm").get("value"))
        if target is None:
            checks.append(_check("image_height_mm", "像高", rec_h, target, "mm",
                                 "UNVERIFIED", "合同像高不可解析"))
        else:
            rel = abs(rec_h - target) / abs(target) if target else None
            st = "PASS" if rel is not None and rel <= TOL["field_rel"] else "FAIL"
            checks.append(_check("image_height_mm", "像高", rec_h, target, "mm", st,
                                 f"相对差 {rel*100:.2f}%" if rel is not None else "目标无效"))
    elif cell("object_height_mm") is not None:
        target = _num(cell("object_height_mm").get("value"))
        if target is None:
            checks.append(_check("object_height_mm", "物高", rec_h, target, "mm",
                                 "UNVERIFIED", "合同物高不可解析"))
        else:
            rel = abs(rec_h - target) / abs(target) if target else None
            st = "PASS" if rel is not None and rel <= TOL["field_rel"] else "FAIL"
            checks.append(_check("object_height_mm", "物高", rec_h, target, "mm", st,
                                 f"相对差 {rel*100:.2f}%" if rel is not None else "目标无效"))
    elif cell("field_deg") is not None:
        fdeg = _num(cell("field_deg").get("value"))
        mode = str(DC.cell_value(contract, "field_mode") or "").lower()
        efl_cell = cell("efl_mm")
        efl = _num(efl_cell.get("value")) if efl_cell else None
        conj = str(contract.get("conjugate") or "").lower()
        if mode not in ("full", "half", "diagonal"):
            checks.append(_check("field_deg", "视场", rec_h, None, "mm",
                                 "UNVERIFIED", "合同视场语义未确认，不能换算像高"))
        elif conj == "finite":
            checks.append(_check("field_deg", "视场", rec_h, None, "mm",
                                 "UNVERIFIED",
                                 "有限共轭视场角不能仅由 EFL 换算像高；请给出像高/物高"))
        elif fdeg is None or efl is None or efl <= 0:
            checks.append(_check("field_deg", "视场", rec_h, None, "mm",
                                 "UNVERIFIED", "合同缺少可换算的视场角或 EFL"))
        else:
            half = fdeg if mode == "half" else fdeg / 2.0
            target = efl * math.tan(math.radians(half))
            rel = abs(rec_h - target) / abs(target) if target else None
            st = "PASS" if rel is not None and rel <= TOL["field_rel"] else "FAIL"
            checks.append(_check(
                "field_deg", "半视场换算像高", rec_h, target, "mm", st,
                (f"由 {half:g}°、EFL {efl:g} mm 推得 {target:.6g} mm；"
                 f"相对差 {rel*100:.2f}%") if rel is not None else "目标无效"))
    else:
        checks.append(_check("field_deg", "视场", rec_h, None, "mm",
                             "UNVERIFIED", "合同没有可比的像高/物高/视场角"))

    wl = cell("wavelengths_nm")
    rec_wl = [float(x) for x in (cond.get("wavelengths_nm") or []) if _num(x) is not None]
    if wl is not None and isinstance(wl.get("value"), list) and rec_wl:
        wanted = [float(x) for x in wl["value"] if _num(x) is not None]
        missing = [x for x in wanted if not any(abs(x - y) <= TOL["wl_nm"] for y in rec_wl)]
        checks.append(_check("wavelengths_nm", "波长", rec_wl, wanted, "nm",
                             "PASS" if not missing else "FAIL",
                             "合同波长均存在" if not missing else f"缺少 {missing}"))
    else:
        checks.append(_check("wavelengths_nm", "波长", rec_wl, None, "nm",
                             "UNVERIFIED", "合同或案例缺少波长"))

    failed = [c for c in checks if c["status"] == "FAIL"]
    unverified = [c for c in checks if c["status"] == "UNVERIFIED"]
    status = "FAIL" if failed else ("UNVERIFIED" if unverified or not checks else "PASS")
    return {
        "status": status,
        "ok": status != "FAIL",
        "checks": checks,
        "reason": ("存在硬性不一致：" + "；".join(c["detail"] for c in failed))
                  if failed else ("部分条件无法核验" if unverified else ""),
    }
