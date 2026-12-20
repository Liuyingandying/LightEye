"""Design Contract v2 (``oda.requirement/2``) — the single project-level contract.

Phase 1 upgrade of ``oda.requirement/1`` (see docs/specs/DESIGN_CONTRACT_V2.md).

What v2 adds over v1:

* every parameter carries **provenance**: ``source`` ∈
  ``user_specified | derived | assumed | suggested | measured | unknown``
  plus ``evidence`` (where it came from) and ``confirmed`` flag;
* an explicit **conversation** (clarification thread) and **raw_inputs** list —
  the user's words are never overwritten by later parsing;
* **acceptance** criteria separated from hard constraints;
* **mode** (guided / assignment / learning / expert) travels with the contract;
* v1 files are migrated losslessly (original dict kept under ``legacy_v1``).

Honesty constraints carried over from v1 (unchanged):

* a missing project has no requirement — nothing invents one;
* targets only ever come from the user's own statements;
* the file ``Projects/<id>/requirement.json`` remains the single store, so the
  existing adapter / analysis pipeline keeps working: v2 always derives the
  v1-shaped ``structured`` view for backward compatibility.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

SCHEMA = "oda.requirement/2"
LEGACY_SCHEMA = "oda.requirement/1"

MODES = ("guided", "assignment", "learning", "expert")
SOURCES = ("user_specified", "derived", "assumed", "suggested", "measured", "unknown")

# Canonical parameter keys and their display units.  Units are advisory only;
# validation warns, it never silently converts.
PARAM_UNITS = {
    "efl_mm": "mm", "f_number": "", "epd_mm": "mm", "na": "",
    "magnification": "×", "field_deg": "°", "object_height_mm": "mm",
    "image_height_mm": "mm", "working_distance_mm": "mm",
    "object_distance_mm": "mm", "image_distance_mm": "mm",
    "sensor_width_mm": "mm", "sensor_height_mm": "mm", "sensor_diagonal_mm": "mm",
    "pixel_pitch_um": "µm", "mtf_freq_lp_mm": "lp/mm", "mtf_min": "",
    "distortion_max_pct": "%", "spot_rms_max_um": "µm",
    "track_max_mm": "mm", "element_count_max": "片", "max_diameter_mm": "mm",
    "relative_illumination_min_pct": "%", "exit_pupil_mm": "mm",
    "cover_glass_mm": "mm", "primary_wavelength_um": "µm",
    "tube_lens_focal_mm": "mm",
}

_TEXT_KEYS = ("sensor", "immersion", "band", "field_mode", "field_axis",
              "glass_constraint", "stop_position")

SYSTEM_CLASS_CN = {
    "telescope": "望远镜",
    "microscope_objective": "显微物镜",
    "endoscope": "内窥镜物镜",
    "camera_lens": "照相物镜",
    "imaging_objective": "成像物镜",
    "scan_lens": "扫描物镜",
    "spectrograph": "光谱仪镜头",
    "other": "其他",
}
CN_TO_CLASS = {v: k for k, v in SYSTEM_CLASS_CN.items()}

NUMERIC_KEYS = tuple(PARAM_UNITS.keys())


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def contract_sha256(contract: dict | None) -> str:
    """Canonical content hash used by candidates/evaluations.

    ``structured`` is a derived v1-compat view and must not change identity.
    """
    if not isinstance(contract, dict):
        return ""
    c = normalize(contract)
    c.pop("structured", None)
    return hashlib.sha256(json.dumps(c, ensure_ascii=False, sort_keys=True,
                                     default=str).encode("utf-8")).hexdigest()


def empty_contract() -> dict:
    return {
        "schema": SCHEMA,
        "version": 0,               # REV — server-side authority on save
        "mode": "guided",           # guided | assignment | learning | expert
        "raw_inputs": [],           # every user description, never overwritten
        "conversation": [],         # [{role, time, text}] clarification thread
        "system_class": "",         # canonical key (telescope / endoscope / ...)
        "system_type": "",          # display name (望远镜 / 内窥镜物镜 / ...)
        "application": "",          # free-text application scenario
        "usage_purpose": "",        # visual | photographic | both | other | ""
        "conjugate": "",            # infinite | finite | afocal | ""
        "parameters": {},           # key -> cell (see new_cell)
        "hard_constraints": [],     # [{key,label,value,unit,source,evidence}]
        "optimizable": [],          # [{key,label,value,unit}]
        "confirmed_constraints": [],  # project-history constraints, origin-tagged
        "assumptions": [],          # [{key,label,value,unit,reason}]
        "pending": [],              # [{key,question,why,priority}]
        "acceptance": {"criteria": [], "method": ""},
        "glass": {"domestic_only": False, "notes": "", "source": "unknown"},
        "stop": {"position": "", "notes": ""},
        "history": [],              # [{time,action,summary}]
        "provenance": {"parse_source": "", "parse_model": "", "ai_used": False},
        "created_at": "",
        "updated_at": "",
    }


def new_cell(value: Any, unit: str = "", source: str = "user_specified",
             evidence: str = "", confirmed: bool = False) -> dict:
    if source not in SOURCES:
        source = "unknown"
    return {
        "value": value,
        "unit": unit or PARAM_UNITS.get("", ""),
        "source": source,
        "evidence": str(evidence or ""),
        "confirmed": bool(confirmed),
        "set_rev": 0,
    }


def normalize_cell(cell: Any) -> dict | None:
    """Coerce arbitrary input into a canonical cell, or None for unusable."""
    if isinstance(cell, dict) and "value" in cell:
        src = str(cell.get("source") or "unknown")
        c = new_cell(cell.get("value"), str(cell.get("unit") or ""), src,
                     str(cell.get("evidence") or ""), bool(cell.get("confirmed")))
        c["set_rev"] = int(cell.get("set_rev") or 0) if str(cell.get("set_rev") or "").isdigit() else 0
        return c
    if cell is None:
        return None
    return new_cell(cell)


def normalize(contract: Any) -> dict:
    """Full normalizer: accepts partial/foreign dicts, returns canonical v2."""
    base = empty_contract()
    out = dict(base)
    if not isinstance(contract, dict):
        return out
    for key in ("mode",):
        v = str(contract.get(key) or "")
        out[key] = v if v in MODES else "guided"
    for key in ("raw_inputs", "conversation", "hard_constraints", "optimizable",
                "confirmed_constraints", "assumptions", "history"):
        v = contract.get(key)
        out[key] = list(v) if isinstance(v, list) else []
    for key in ("system_class", "system_type", "application", "usage_purpose", "conjugate"):
        out[key] = str(contract.get(key) or "")
    if out["system_type"] and not out["system_class"]:
        out["system_class"] = CN_TO_CLASS.get(out["system_type"], "")
    if out["system_class"] and not out["system_type"]:
        out["system_type"] = SYSTEM_CLASS_CN.get(out["system_class"], out["system_class"])
    acc = contract.get("acceptance")
    out["acceptance"] = {
        "criteria": list(acc.get("criteria")) if isinstance(acc, dict) and isinstance(acc.get("criteria"), list) else [],
        "method": str(acc.get("method")) if isinstance(acc, dict) else "",
    }
    glass = contract.get("glass")
    out["glass"] = {
        "domestic_only": bool(glass.get("domestic_only")) if isinstance(glass, dict) else False,
        "notes": str(glass.get("notes")) if isinstance(glass, dict) else "",
        "source": str(glass.get("source") or "unknown") if isinstance(glass, dict) else "unknown",
    }
    stop = contract.get("stop")
    out["stop"] = {
        "position": str(stop.get("position")) if isinstance(stop, dict) else "",
        "notes": str(stop.get("notes")) if isinstance(stop, dict) else "",
    }
    prov = contract.get("provenance")
    out["provenance"] = {
        "parse_source": str((prov or {}).get("parse_source") or ""),
        "parse_model": str((prov or {}).get("parse_model") or ""),
        "ai_used": bool((prov or {}).get("ai_used")),
    }
    params = contract.get("parameters")
    cells: dict = {}
    if isinstance(params, dict):
        for k, v in params.items():
            k = str(k)[:64]
            c = normalize_cell(v)
            if c is not None:
                cells[k] = c
    out["parameters"] = cells
    out["pending"] = _normalize_pending(contract.get("pending"))
    try:
        out["version"] = max(0, int(contract.get("version") or 0))
    except (TypeError, ValueError):
        out["version"] = 0
    out["created_at"] = str(contract.get("created_at") or "")
    out["updated_at"] = str(contract.get("updated_at") or "")
    if contract.get("schema") == LEGACY_SCHEMA and isinstance(contract.get("legacy_v1"), dict) is False:
        out["legacy_v1"] = contract  # preserve everything on migration
    elif isinstance(contract.get("legacy_v1"), dict):
        out["legacy_v1"] = contract["legacy_v1"]
    return out


def _normalize_pending(pending: Any) -> list:
    out = []
    if isinstance(pending, list):
        for item in pending:
            if isinstance(item, dict):
                out.append({
                    "key": str(item.get("key") or ""),
                    "question": str(item.get("question") or ""),
                    "why": str(item.get("why") or ""),
                    "priority": float(item.get("priority") or 0),
                })
            elif isinstance(item, str):
                out.append({"key": item, "question": "", "why": "", "priority": 0})
    return out


# --------------------------------------------------------------------------- #
# persistence (same file as v1: Projects/<id>/requirement.json)
# --------------------------------------------------------------------------- #

def _mark_unknown_field_mode(contract: dict) -> dict:
    """Historical files may have field_deg without full/half/diagonal semantics.

    We keep the number but add a pending question; never guess 2× either way.
    """
    if cell_number(contract, "field_deg") is not None and \
            not str(cell_value(contract, "field_mode") or ""):
        contract.setdefault("pending", [])
        if not any(p.get("key") == "field_mode" for p in contract["pending"]):
            contract["pending"].append({
                "key": "field_mode",
                "question": "历史需求只记录了视场角数值，未说明全视场/半视场/对角视场；请确认",
                "why": "无法从旧数据可靠推断；默认假设会让视场/像高相差 2 倍",
                "priority": 90,
            })
    return contract


def load_contract(pdir: Path | str | None) -> dict | None:
    """Load the project contract; migrate v1 in memory if needed.

    Returns None when there is no requirement file or it is effectively empty —
    same honest semantics as v1 (no requirement is *no requirement*).
    """
    if not pdir:
        return None
    path = Path(pdir) / "requirement.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("schema") == SCHEMA:
        contract = normalize(data)
    else:
        contract = migrate_v1(data)
        if contract is None:
            return None
    if not contract.get("raw_inputs") and not contract.get("parameters") \
            and not contract.get("hard_constraints"):
        return None
    contract = _mark_unknown_field_mode(contract)
    contract["structured"] = v2_to_structured(contract)  # derived v1-compat view
    return contract


def save_contract(pdir: Path | str, payload: dict, action: str = "update",
                  summary: str = "") -> dict:
    """Merge-and-persist a contract payload; bumps REV, appends history.

    The REV is server-authoritative: always +1 over what is on disk.  Writes
    are atomic (tmp + replace).  A v1 file being overwritten by the first v2
    save is preserved as ``requirement.v1.bak.json`` (never deleted).
    """
    pdir = Path(pdir)
    pdir.mkdir(parents=True, exist_ok=True)
    path = pdir / "requirement.json"

    existing: dict = {}
    try:
        existing = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(existing, dict):
            existing = {}
    except (OSError, ValueError):
        existing = {}

    if existing and existing.get("schema") != SCHEMA and not existing.get("legacy_v1"):
        bak = path.with_name("requirement.v1.bak.json")
        if not bak.exists():
            bak.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")

    incoming = normalize(payload)
    incoming.pop("legacy_v1", None)
    if isinstance(existing.get("legacy_v1"), dict):
        incoming["legacy_v1"] = existing["legacy_v1"]

    try:
        version = int(existing.get("version", 0)) + 1
    except (TypeError, ValueError):
        version = 1
    incoming["version"] = version

    entry = {
        "time": _now(),
        "action": str(action or "update")[:40],
        "summary": str(summary or "")[:300],
    }
    history = list(incoming.get("history") or [])
    if entry["summary"]:
        history.append(entry)
        history = history[-80:]
    incoming["history"] = history
    incoming["updated_at"] = entry["time"]
    if not incoming.get("created_at"):
        incoming["created_at"] = entry["time"]

    # set_rev stamping: mark which REV last set each cell
    for cell in incoming["parameters"].values():
        if not cell.get("set_rev"):
            cell["set_rev"] = version

    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(incoming, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return incoming


# --------------------------------------------------------------------------- #
# v1 -> v2 migration (lossless)
# --------------------------------------------------------------------------- #

_STATE_TO_SOURCE = {
    "extracted": "user_specified",   # extracted *from the user's own text*
    "confirmed": "user_specified",
    "manual": "user_specified",
    "assumed": "assumed",
}


def migrate_v1(v1: dict) -> dict | None:
    """Convert an ``oda.requirement/1`` dict into canonical v2.

    Never loses: raw input, history, hard constraints, assumptions, pending,
    parse provenance, REV.  The original dict is embedded under ``legacy_v1``.
    Returns None when v1 is not a dict or is effectively empty.
    """
    if not isinstance(v1, dict) or v1.get("schema", LEGACY_SCHEMA) != LEGACY_SCHEMA:
        return None
    raw = str(v1.get("raw_input") or "")
    structured = v1.get("structured") if isinstance(v1.get("structured"), dict) else {}
    if not raw.strip() and not structured:
        return None

    out = empty_contract()
    out["schema"] = SCHEMA
    out["version"] = int(v1.get("version") or 0)
    out["raw_inputs"] = [{"text": raw, "time": str(v1.get("updated_at") or ""), "origin": "v1"}]
    out["system_type"] = str(v1.get("system_type") or "")
    out["system_class"] = CN_TO_CLASS.get(out["system_type"], "")
    conj = str(v1.get("conjugate") or "")
    out["conjugate"] = conj if conj in ("infinite", "finite", "afocal") else ""
    out["hard_constraints"] = list(v1.get("hard_constraints") or [])
    out["assumptions"] = [
        (a if isinstance(a, dict) else {"label": "假设", "value": str(a)})
        for a in (v1.get("assumptions") or [])
    ]
    out["pending"] = _normalize_pending(v1.get("pending") or [])
    out["history"] = list(v1.get("history") or [])
    out["provenance"] = {
        "parse_source": str(v1.get("parse_source") or ""),
        "parse_model": str(v1.get("parse_model") or ""),
        "ai_used": str(v1.get("parse_source") or "") == "ai",
    }
    out["created_at"] = str(v1.get("updated_at") or "")
    out["updated_at"] = str(v1.get("updated_at") or "")
    out["legacy_v1"] = copy.deepcopy(v1)

    for key, cell in structured.items():
        if isinstance(cell, dict):
            src = _STATE_TO_SOURCE.get(str(cell.get("state") or "extracted"), "user_specified")
            out["parameters"][str(key)[:64]] = new_cell(
                cell.get("value"), str(cell.get("unit") or ""), src,
                evidence="迁移自 v1 structured", confirmed=str(cell.get("state")) == "confirmed")
        else:
            out["parameters"][str(key)[:64]] = new_cell(cell, evidence="迁移自 v1 structured")
    if out["conjugate"] == "finite":
        out["parameters"].setdefault("field_mode", new_cell("", "", "unknown"))
    return _mark_unknown_field_mode(normalize(out))


# --------------------------------------------------------------------------- #
# derived views (backward compatibility with the 1.2 pipeline)
# --------------------------------------------------------------------------- #

def v2_to_structured(contract: dict) -> dict:
    """Derive the v1-shaped ``structured`` map from v2 cells.

    Only cells that actually carry a value are emitted.  ``state`` mirrors the
    v1 semantics so the adapter's target derivation keeps working unchanged.
    """
    out: dict = {}
    for key, cell in (contract.get("parameters") or {}).items():
        v = cell.get("value")
        if v is None or v == "" or v == []:
            continue
        src = cell.get("source")
        state = "confirmed" if cell.get("confirmed") else (
            "assumed" if src in ("assumed", "suggested") else "extracted")
        out[key] = {"value": v, "unit": str(cell.get("unit") or ""), "state": state}
    return out


def structured_to_targets(structured: dict) -> dict:
    """Derive per-metric targets from structured requirement values.

    This is the single implementation; legacy ``app.requirement`` only keeps
    the v1 read/migration shape and delegates here when needed.
    """
    targets: dict = {}
    if not isinstance(structured, dict):
        return targets

    def _num(key: str) -> float | None:
        cell = structured.get(key)
        if not isinstance(cell, dict):
            return None
        try:
            v = float(cell.get("value"))
        except (TypeError, ValueError):
            return None
        return v

    mtf_min = _num("mtf_min")
    mtf_freq = _num("mtf_freq_lp_mm")
    if mtf_min is not None and mtf_min > 0:
        targets["mtf50"] = {"value": mtf_min,
                            "unit": f"@{mtf_freq or 50:g} lp/mm",
                            "source": "user"}
    spot = _num("spot_rms_max_um")
    if spot is not None and spot > 0:
        targets["rms"] = {"value": spot, "unit": "µm", "source": "user"}
    dist = _num("distortion_max_pct")
    if dist is not None and dist > 0:
        targets["distortion"] = {"value": dist, "unit": "%", "source": "user"}
    elems = _num("element_count_max")
    if elems is not None and elems > 0:
        targets["elements"] = {"value": int(elems), "unit": "片", "source": "user"}
    track = _num("track_max_mm")
    if track is not None and track > 0:
        targets["track"] = {"value": track, "unit": "mm", "source": "user"}
    return targets


def cell_value(contract: dict | None, key: str, default: Any = None) -> Any:
    if not contract:
        return default
    cell = (contract.get("parameters") or {}).get(key)
    if not isinstance(cell, dict):
        return default
    v = cell.get("value")
    return default if v is None or v == "" else v


def cell_number(contract: dict | None, key: str) -> float | None:
    v = cell_value(contract, key)
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v))
    except (TypeError, ValueError):
        return None


def params_view(contract: dict) -> dict:
    """Flat {key: {value, unit, source}} view consumed by knowledge.feasibility."""
    out = {}
    for key, cell in (contract.get("parameters") or {}).items():
        v = cell.get("value")
        if v is None or v == "" or v == []:
            continue
        out[key] = {"value": v, "unit": str(cell.get("unit") or ""), "source": cell.get("source")}
    return out


def contract_summary(contract: dict | None) -> str:
    if not contract:
        return "无需求输入"
    n = len(contract.get("parameters") or {})
    src = (contract.get("provenance") or {}).get("parse_source") or "manual"
    mode = contract.get("mode") or "guided"
    return f"REV {contract.get('version', 0)} · {n} 项 · {mode} · 来源 {src}"


def requirement_summary(contract: dict | None) -> str:
    """Alias kept for status-bar compatibility."""
    return contract_summary(contract)
