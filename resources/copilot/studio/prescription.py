"""Compact sequential observations. Original bytes remain authoritative."""

import hashlib
import json
import math
import re
from pathlib import Path


def digest(b):
    return hashlib.sha256(b).hexdigest()


def decode(b):
    if b.startswith((b"\xff\xfe", b"\xfe\xff")):
        return b.decode("utf-16")
    return b.decode("utf-16-le" if b[1:2] == b"\0" else "utf-8-sig", "replace")


def number(s):
    try:
        x = float(str(s).replace("D", "E"))
        if math.isfinite(x):
            return x
    except (ValueError, TypeError):
        return None


def write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    with path.open("x", encoding="utf8") as f:
        f.write(body)


def parse_zmx(b):
    heads, surfaces, active = {}, [], None
    attrs = {"CURV": "c", "DISZ": "t", "DIAM": "semi", "MEMA": "mechanical", "CONI": "k"}
    for line in decode(b).splitlines():
        bits = line.split()
        if not bits:
            continue
        k, a = bits[0].upper(), bits[1:]
        if k == "SURF":
            active = dict(
                index=int(a[0]),
                type="STANDARD",
                c=0.0,
                k=0.0,
                t=None,
                glass="",
                semi=None,
                stop=False,
                even={},
            )
            surfaces.append(active)
        elif active is None:
            if k == "WAVM" and len(a) >= 2:
                heads.setdefault("waves", []).append(float(a[1]))
            else:
                heads[k] = a
        elif k == "STOP":
            active["stop"] = True
        elif k == "PARM" and len(a) >= 2 and number(a[1]):
            active["even"][int(a[0])] = float(a[1])
        elif a:
            if k in attrs:
                active[attrs[k]] = number(a[0])
            if k in ("GLAS", "TYPE"):
                active["glass" if k == "GLAS" else "type"] = a[0].upper()
            if k in ("SQAP", "OBDC", "CLAP", "FLAP", "COAT", "SPLU", "NSMA", "FIMP"):
                if k != "FLAP" or float(a[0]) != 0:
                    active.setdefault("extra", []).append(k)
    if len(surfaces) < 3:
        raise ValueError("Incomplete sequential prescription")
    unit = heads.get("UNIT", ["MM"])[0].upper()
    factor = {"MM": 1.0, "CM": 10.0, "IN": 25.4, "INCH": 25.4, "M": 1000.0, "METER": 1000.0}.get(
        unit
    )
    if not factor:
        raise ValueError("Unknown lens unit " + unit)
    for s in surfaces:
        for key in ("t", "semi", "mechanical"):
            if s.get(key) is not None:
                s[key] *= factor
        if s["c"] is None or s["k"] is None:
            raise ValueError("Nonfinite sag")
        s["c"] /= factor
        s["even"] = {i: v * factor ** (1 - 2 * i) for i, v in s["even"].items()}
    ft = heads.get("FTYP") or ["-1", "0", "0", "0"]
    if len(ft) < 4 or "FTYP" not in heads:
        ft = [ft[0], 0, len(heads.get("YFLN", [])), len(heads.get("waves", []))]
        heads.setdefault("waves", [float(y) for y in heads.get("WAVL", []) if number(y)])
        ft[3] = len(heads["waves"])
    typ, nf, nw = int(ft[0]), int(ft[2]), int(ft[3])
    fld = [float(h) * (1 if typ == 0 else factor) for h in heads.get("YFLN", [])[:nf]]
    ep = number((heads.get("ENPD") or [None])[0])
    return dict(
        surfaces=surfaces,
        source_unit=unit,
        units="mm",
        fields_y=fld,
        field_type={
            0: "angle_deg",
            1: "object_height_mm",
            2: "paraxial_image_height_mm",
            3: "real_image_height_mm",
        }.get(typ, "other"),
        wavelengths_um=heads.get("waves", [])[:nw],
        epd_mm=ep * factor if ep else None,
        configurations=int((heads.get("CONF") or ["1"])[0]),
        sha256=digest(b),
    )


def read_seq(b):
    """Limited CODE V radius-mode subset. Never execute macros."""
    rows, epd, fields, waves = [], None, [], []
    obj, image = False, False
    for line in decode(b).splitlines():
        parts = line.split("!", 1)[0].split()
        if not parts:
            continue
        key, *v = parts
        key = key.upper()
        if key == "SO":
            obj = float(v[1]) >= 1e6
        elif key == "SI":
            image = True
        elif key == "S" and len(v) in (2, 3):
            g = v[2].split("_")[0] if len(v) == 3 else ""
            radius = float(v[0])
            rows.append(dict(c=1 / radius if radius else 0.0, t=float(v[1]), glass=g, stop=False))
        elif key == "STO":
            rows[-1]["stop"] = True
        elif key == "EPD":
            epd = float(v[0])
        elif key == "WL":
            waves = [float(x) / 1000 for x in v]
        elif key == "YAN":
            fields = list(map(float, v))
        elif key not in ("TITLE", "REF", "WTW", "LEN", "RDM", "GO") and not (
            key == "DIM" and v == ["M"]
        ):
            raise ValueError("Unsupported SEQ instruction " + key)
    if not obj or not image or not epd or not rows or sum(r["stop"] for r in rows) != 1:
        raise ValueError("Incomplete or finite sequential CODE V source")
    return dict(rows=rows, fields_deg=fields, waves_um=waves, epd_mm=epd, source_sha256=digest(b))


def spherical(b):
    d = parse_zmx(b)
    items = d["surfaces"][1:-1]
    if d["configurations"] > 1 or any(
        s["type"] != "STANDARD"
        or s["k"]
        or s["even"]
        or s["glass"] == "MIRROR"
        or set(s.get("extra", [])) - {"COAT"}
        for s in items
    ):
        raise ValueError("Use full optical engine for this structure, reduction refused")
    if any(s["t"] is None or s["t"] <= 0 for s in items):
        raise ValueError("Unsupported distance")
    return dict(
        rows=[{k: s[k] for k in ("c", "t", "glass", "stop")} for s in items],
        source_sha256=d["sha256"],
        source_conjugate=d["field_type"],
        source_object_distance_mm=d["surfaces"][0]["t"],
    )


def zmx(lens):
    w, f = lens["waves_um"], lens["fields_deg"]
    lines = [
        "VERS 190513 100 123457 123457",
        "MODE SEQ",
        "NAME ODA sequential study",
        "UNIT MM X W X CM MR CPMM",
        "ENPD %.15g" % lens["epd_mm"],
        "GCAT SCHOTT",
        f"FTYP 0 0 {len(f)} {len(w)} 0 0 0 1",
        "XFLN " + " ".join("0" for _ in f),
        "YFLN " + " ".join(map(str, f)),
        "FWGN " + " ".join("1" for _ in f),
    ]
    for i, x in enumerate(w, 1):
        lines.append(f"WAVM {i} {x:.14g} 1")
    lines += [
        f"PWAV {lens.get('primary', len(w) // 2) + 1}",
        "SURF 0",
        "  TYPE STANDARD",
        "  CURV 0",
        "  DISZ INFINITY",
    ]
    for i, s in enumerate(lens["rows"], 1):
        lines.append(f"SURF {i}")
        if s["stop"]:
            lines.append("  STOP")
        lines.extend(["  TYPE STANDARD", f"  CURV {s['c']:.17g}", f"  DISZ {s['t']:.17g}"])
        if s["glass"]:
            if not re.fullmatch("[A-Za-z0-9_.+-]+", s["glass"]):
                raise ValueError("Invalid glass")
            lines.append("  GLAS " + s["glass"] + " 0 0 1.5 40 0 0 0 0 0 0")
        if s.get("semi"):
            lines.append(f'  DIAM {s["semi"]:.14g} 1 0 0 1 ""')
    lines += [f"SURF {len(lens['rows']) + 1}", "  TYPE STANDARD", "  CURV 0", "  DISZ 0"]
    return ("\r\n".join(lines) + "\r\n").encode("utf-16")
