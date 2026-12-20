"""Engineering checks for rotationally symmetric sequential systems."""

import math
import os
from functools import lru_cache
from pathlib import Path
from .prescription import decode


@lru_cache(maxsize=8)
def catalog(path=None):
    f = (
        Path(path)
        if path
        else Path(os.environ.get("ODA_REAL_USERPROFILE") or Path.home())
        / "Documents/Zemax/Glasscat/SCHOTT.AGF"
    )
    records = {}
    if not f.exists():
        return records
    entry = None
    for line in decode(f.read_bytes()).splitlines():
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "NM" and len(parts) >= 6:
            try:
                entry = dict(
                    formula=int(float(parts[2])),
                    nd=float(parts[4]),
                    vd=float(parts[5]),
                    status=parts[7] if len(parts) > 7 else None,
                )
            except ValueError:
                entry = None
                continue
            records[parts[1].upper()] = entry
        elif entry is not None and parts[0] in ("CD", "ED", "LD"):
            try:
                count = {"CD": 6, "ED": 1, "LD": 2}[parts[0]]
                if len(parts) > count:
                    entry[parts[0]] = [float(x) for x in parts[1 : count + 1]]
            except ValueError:
                continue
    return records


def sag(s, r):
    c = s["c"]
    radical = 1 - (1 + s.get("k", 0)) * (c * r) ** 2
    if radical < -1e-12:
        raise ValueError("non-real sag")
    return c * r * r / (1 + math.sqrt(max(0, radical))) + sum(
        v * r ** (2 * int(i)) for i, v in s.get("even", {}).items()
    )


def audit(rows, process=None, throughput=None, glass_path=None):
    """A zero gap at a shared vertex can be intentional. Do not generalize shop limits."""
    findings = []
    thickness = []
    gcat = catalog(glass_path)
    process = process or {}

    def note(rule, level, i, detail, value=None):
        findings.append(dict(rule=rule, level=level, surface=i, detail=detail, value=value))

    special = any(
        x.get("type", "STANDARD") not in ("STANDARD", "EVENASPH")
        or x.get("glass") == "MIRROR"
        or set(x.get("extra", [])) - {"COAT"}
        for x in rows
    )
    if special:
        note("frame", "unknown", None, "折转、特殊面或偏心须用原引擎统一坐标检查")
    if not any(s.get("stop") for s in rows):
        note("mount", "unknown", None, "缺少光阑位置")
    for i, s in enumerate(rows, 1):
        g = s.get("glass")
        if g and g != "MIRROR":
            if g not in gcat:
                note("glass", "unknown", i, "本机指定 AGF 未确认 " + g)
            elif gcat[g].get("status") not in (None, "0", "1"):
                note(
                    "glass", "process", i, "检查目录状态、牌号、交期及批次 " + g, gcat[g]["status"]
                )
        if s.get("stop"):
            note("mount", "advice", i, "确认光阑可定位、镜筒通光及压圈净空")
        if s.get("type") == "EVENASPH" or s.get("k") or s.get("even"):
            note(
                "asphere", "process", i, "抽样检查矢高。另核查最佳拟合球偏差、斜率、刀具与检测能力"
            )
        if special:
            continue
        if (s.get("t") or 0) < 0:
            note("overlap", "hard", i, "普通前向折射系统轴向负间隔", s["t"])
        radius = s.get("semi")
        if not radius or radius <= 0:
            note("aperture", "unknown", i, "缺少有效半口径")
            continue
        try:
            edge = sag(s, radius)
        except (ValueError, OverflowError):
            note("domain", "hard", i, "有效口径超过实数矢高定义域", radius)
            continue
        if s.get("mechanical") and s["mechanical"] < radius - 1e-7:
            note("aperture", "process", i, "机械口径小于所需通光口径", radius)
        if i == len(rows):
            continue
        nxt = rows[i]
        if g and nxt.get("glass"):
            a, b = [gcat.get(k, {}).get("ED", [None])[0] for k in (g, nxt["glass"])]
            note(
                "bond",
                "process",
                i + 1,
                "共面胶合需核查胶层、CTE 差和温度范围；差值单位 ppm/K",
                abs(a - b) if a is not None and b is not None else None,
            )
        if s.get("t") is None or not nxt.get("semi"):
            note("aperture", "unknown", i, "相邻面厚度或半口径缺失")
            continue
        # Common clear radius. Full mechanical envelope must be reviewed separately.
        r = min(radius, nxt["semi"])
        steps = 128 if s.get("even") or nxt.get("even") or s.get("k") or nxt.get("k") else 1
        try:
            vals = [
                s["t"] + sag(nxt, r * j / steps) - sag(s, r * j / steps) for j in range(steps + 1)
            ]
        except (ValueError, OverflowError):
            note("domain", "hard", i + 1, "相邻面的有效口径超出矢高定义域")
            continue
        minimum = min(vals)
        thickness.append(
            dict(
                surface=i,
                material=g or "air",
                common_radius_mm=r,
                center_mm=vals[0],
                edge_mm=vals[-1],
                sag_mm=edge,
                min_mm=minimum,
                samples=len(vals),
            )
        )
        if minimum < -1e-8 or (g and s["t"] <= 0):
            note("overlap", "hard", i, "相邻面相交或透镜中心无实体厚度", minimum)
        elif minimum <= 1e-8:
            note("contact", "process", i, "零间隔或薄刃，核实虚拟面、接触与装配方式", minimum)
        for key, v in (
            [("center_mm", vals[0]), ("edge_mm", minimum)] if g else [("air_mm", minimum)]
        ):
            if key in process and v < process[key]:
                note("shop", "process", i, f"{key} 低于本项目工艺输入 {process[key]} mm", v)
    if throughput is None:
        note("trace", "unknown", None, "未提供全视场追迹有效率")
    elif throughput < 1:
        note(
            "trace",
            "hard" if throughput <= 0 else "process",
            None,
            "检查失追、全反射、遮挡与有意渐晕",
            throughput,
        )
    note("glass", "advice", None, "AGF 仅确认光学模型，采购可得性需询价")
    note("tolerance", "advice", None, "量产前进行公差分配、补偿器与装调 Monte Carlo 分析")
    levels = {f["level"] for f in findings}
    return dict(
        scope="common clear aperture (mm), no barrel CAD or supplier sign-off",
        process=process,
        state="blocked"
        if "hard" in levels
        else "incomplete"
        if "unknown" in levels
        else "review"
        if "process" in levels
        else "screened",
        thickness=thickness,
        findings=findings,
    )
