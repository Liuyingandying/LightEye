"""Workspace model preferences and provider-reported usage. Never infer token counts."""

import json
import re
from functools import lru_cache
from pathlib import Path
from uuid import uuid4
from .zcode_adapter import ZCodeProviderAdapter, MODEL_CAPABILITY_PRESETS


FIELDS = (
    "inputTokens",
    "outputTokens",
    "cacheReadTokens",
    "cacheWriteTokens",
    "reasoningTokens",
    "totalTokens",
    "modelRequestCount",
)


def identity(cfg):
    return json.dumps([cfg.get(k) for k in ("provider_id", "api_format", "model_id")])


def read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix("." + uuid4().hex + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
    temp.replace(path)


def levels(cfg):
    model = cfg.get("model_id") or ""
    api = cfg.get("api_format") or ""
    preset = MODEL_CAPABILITY_PRESETS.get(str(cfg.get("provider_id")) + "/" + model, {})
    path = ZCodeProviderAdapter._find_builtin()
    rules = read(path).get("config", {}).get("modelConfigRules", {}) if path else {}
    values = []
    mapped = False
    for key in ("modelRules", "modelApiRules"):
        for r in rules.get(key, []):
            try:
                if not re.fullmatch(r.get("modelMatch", ".*"), model, re.I) or not re.fullmatch(
                    r.get("apiTypeMatch", ".*"), api
                ):
                    continue
            except (TypeError, re.error):
                continue
            opt = r.get("config", {}).get("optionSpecs", {}).get("reasoningLevel") or {}
            values = opt.get("values", values)
            mapped = mapped or bool(opt.get("map"))
    return preset.get("optionSpecs", {}).get("reasoningLevel", {}).get("values") or (
        values if mapped else []
    )


def preferences(root, cfg, choice=None, native=None):
    path = Path(root) / ".oda" / "reasoning.json"
    all_settings = read(path)
    item = all_settings.setdefault(identity(cfg), {})
    if native is not None and isinstance(native.get("available"), list):
        item["available"] = (
            [v["value"] for v in native["available"] if isinstance(v, dict) and v.get("value")]
            if native.get("enabled", True)
            else []
        )
        item.setdefault("default", native.get("current"))
        item["current"] = native.get("current")
    available = item["available"] if "available" in item else levels(cfg)
    if choice is not None:
        if choice and choice not in available:
            raise ValueError("当前模型与协议不支持该强度")
        item["choice"] = choice
    if native is not None or choice is not None:
        save(path, all_settings)
    return dict(
        available=available,
        choice=item.get("choice", ""),
        default=item.get("default"),
        current=item.get("current"),
        model=cfg.get("model_id"),
    )


def clean(data):
    d = {k: data[k] for k in FIELDS if type(data.get(k)) is int and data[k] >= 0}
    if "modelRequestCount" not in d and type(data.get("requestCount")) is int:
        d["modelRequestCount"] = data["requestCount"]
    return d


def record(turn, p):
    key = p.get("requestId") or p.get("eventId")
    if not key or any(
        p.get(k) and turn.get(t) and p[k] != turn[t]
        for k, t in [("turnId", "turn_id"), ("sessionId", "session_id")]
    ):
        return False
    requests = turn.setdefault("meter_requests", {})
    requests.setdefault(str(key), {}).update(clean(p), modelRequestCount=1)
    return True


def aggregate(rows):
    totals = {}
    partial = []
    for k in FIELDS:
        values = [r[k] for r in rows if r.get(k) is not None]
        totals[k] = sum(values) if values else None
        if len(values) < len(rows) or any(k in r.get("partial", []) for r in rows):
            partial.append(k)
    return dict(totals, partial=partial)


def ledger(task):
    result = {}
    for n, t in enumerate(task.get("turns") or []):
        session = t.get("session_id") or task.get("session_id") or task.get("task_id") or ""
        tid = t.get("turn_id") or (str(task.get("task_id")) + "#" + str(t.get("turn", n)))
        usage = t.get("usage") or {}
        requests = t.get("meter_requests") or {}
        summary = clean(usage)
        row = aggregate(list(requests.values()))
        row.update(summary)
        estimated = "estimat" in str(usage.get("source", "")).lower()
        count = row["modelRequestCount"]
        row["partial"] = [
            k
            for k in FIELDS
            if estimated
            or (
                k not in summary
                and (
                    not requests
                    or count != len(requests)
                    or k in row["partial"]
                    or not t.get("finished")
                )
            )
        ]
        row["source"] = (
            "estimate"
            if estimated
            else "turn"
            if summary
            else "requests"
            if requests
            else "unknown"
        )
        key = (session, tid)
        if key not in result or len(row["partial"]) <= len(result[key]["partial"]):
            result[key] = row
    return result


def total(task):
    return aggregate(list(ledger(task).values()))


@lru_cache(maxsize=4096)
def cached(path, stamp, size):
    return ledger(read(path))


def report(root):
    rows = {}
    projects = []
    for project in sorted((Path(root) / "Projects").glob("*")):
        if not (project / "Harness").is_dir():
            continue
        local = {}
        tasks = []
        for p in sorted((project / "Harness").glob("*/task.json"), reverse=True):
            try:
                st = p.stat()
                entries = cached(p, st.st_mtime_ns, st.st_size)
            except OSError:
                continue
            by_session = {}
            for (sid, _), row in entries.items():
                by_session.setdefault(sid, []).append(row)
            sessions = {sid: aggregate(values) for sid, values in by_session.items()}
            tasks.append(
                dict(id=p.parent.name, total=aggregate(list(entries.values())), sessions=sessions)
            )
            for k, v in entries.items():
                if k not in local or len(v["partial"]) < len(local[k]["partial"]):
                    local[k] = v
        if tasks:
            projects.append(
                dict(
                    id=project.name,
                    name=read(project / "desktop.json").get("name") or project.name,
                    total=aggregate(list(local.values())),
                    tasks=tasks,
                )
            )
            for key, row in local.items():
                if key not in rows or len(row["partial"]) < len(rows[key]["partial"]):
                    rows[key] = row
    return dict(total=aggregate(list(rows.values())), projects=projects)
