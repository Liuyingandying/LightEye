"""Legacy project requirement state (oda.requirement/1) — compatibility only.

Design Contract v2 (``app.design_contract``) is the only requirement model for
new work.  This module is kept for reading/migrating historical files and for
the v1 bridge shape; ``Window.save_requirement`` routes new saves through v2.
Do not add new product writes here.

诚实性约束：
- 没有 requirement.json 的项目就是"没有需求输入"，适配器返回 None，
  前端不得把任何示例需求当成用户需求。
- targets 只来自用户需求（或用户确认的假设），适配器不会注入其他项目的阈值。
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

SCHEMA = "oda.requirement/1"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def empty_requirement() -> dict:
    return {
        "schema": SCHEMA,
        "version": 0,
        "raw_input": "",
        "parse_source": "",          # "" | "ai" | "rules" | "manual"
        "parse_model": "",
        "conjugate": "",             # "" | "infinite" | "finite"
        "system_type": "",           # "" | "成像物镜" | "显微物镜" | ...
        "structured": {},            # key -> {"value":..., "unit":..., "state":"extracted|confirmed|assumed|manual"}
        "hard_constraints": [],      # [{key,label,value,unit,source}]
        "assumptions": [],           # [{key,label,value,unit}]
        "pending": [],               # [key,...]
        "targets": {},               # key -> {"value": num|str, "unit": str, "source": "user"|"assumed"}
        "history": [],               # [{time, action, summary}]
        "updated_at": "",
    }


def load_requirement(pdir: Path | str | None) -> dict | None:
    """Return the project's requirement state, or None when absent/empty."""
    if not pdir:
        return None
    path = Path(pdir) / "requirement.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if not str(data.get("raw_input", "")).strip() and not data.get("structured"):
        return None  # saved but effectively empty -> treat as no requirement
    base = empty_requirement()
    base.update({k: v for k, v in data.items() if k in base})
    base.setdefault("schema", SCHEMA)
    return base


def save_requirement(pdir: Path | str, payload: dict) -> dict:
    """Merge-and-persist a requirement payload. Bumps version and appends history.

    Never overwrites user files other than requirement.json itself.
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

    incoming = empty_requirement()
    incoming.update({k: v for k, v in (payload or {}).items() if k in incoming})

    # Server-side version authority: always +1 over what is on disk.
    try:
        version = int(existing.get("version", 0)) + 1
    except (TypeError, ValueError):
        version = 1
    incoming["version"] = version

    entry = {
        "time": _now(),
        "action": str((payload or {}).get("history_action") or "update"),
        "summary": str((payload or {}).get("history_summary") or "")[:300],
    }
    history = list(incoming.get("history") or [])
    if entry["summary"]:
        history.append(entry)
        history = history[-50:]
    incoming["history"] = history
    incoming["history_action"] = None
    incoming["history_summary"] = None
    incoming["updated_at"] = entry["time"]

    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(incoming, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return incoming



def structured_to_targets(structured: dict) -> dict:
    """Compatibility shim: authority lives in design_contract."""
    from .design_contract import structured_to_targets as _targets
    return _targets(structured)
ID_RE = re.compile(r"[^0-9A-Za-z_\-]+")


def requirement_summary(req: dict | None) -> str:
    """One-line summary used in logs/status."""
    if not req:
        return "无需求输入"
    n = len(req.get("structured") or {})
    src = req.get("parse_source") or "manual"
    return f"REV {req.get('version', 0)} · {n} 项 · 来源 {src}"
