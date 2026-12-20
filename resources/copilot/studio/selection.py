"""Shared trial conditions, provenance and diagnostic Pareto fronts."""

import json
import re
from pathlib import Path
from . import prescription as rx, library, trial, engineering, public


def synthesize(elements, target):
    """Dimensionless signed thin-lens power shares. Bend = (c1+c2)/(c1-c2)."""
    rows = []
    color = power = 0.0
    for e in elements:
        name = e["glass"].upper()
        agf = engineering.catalog(target.get("glass_path"))[name]
        p = e["power"] / target["efl_mm"]
        power += p
        color += p / agf["vd"]
        h = p / (2 * (agf["nd"] - 1))
        q = e.get("bend", 0)
        rows.extend(
            [
                dict(c=h * (q + 1), t=e["center"], glass=name, stop=e.get("stop") == "front"),
                dict(
                    c=h * (q - 1),
                    t=e.get("gap", target["efl_mm"]),
                    glass="",
                    stop=e.get("stop") == "back",
                ),
            ]
        )
    return dict(rows=rows, thin_power_per_mm=power, thin_color_per_mm=color)


def resolve(c, target):
    if "library" in c:
        b, meta = library.retrieve(c["library"])
        lens = rx.spherical(b)
        origin = dict(kind="library", record=meta)
    elif "url" in c:
        data = public.recover(c["url"])
        lens = data.pop("pilot", None) or data.pop("prescription", {})
        if "rows" not in lens:
            raise ValueError(
                "Unsupported reduction. Reconstruct and validate explicitly in native engine"
            )
        origin = dict(kind="internet", **{k: v for k, v in data.items() if k != "prescription"})
    elif "seed" in c:
        lens = rx.spherical(Path(c["seed"]).read_bytes())
        origin = dict(kind="seed", sha256=lens["source_sha256"])
    elif "elements" in c:
        lens = synthesize(c["elements"], target)
        origin = dict(kind="paraxial", elements=c["elements"])
    else:
        lens = dict(rows=c["rows"])
        origin = dict(kind="explicit", reference=c.get("reference"))
    if "stop_surface" in c:
        for i, row in enumerate(lens["rows"], 1):
            row["stop"] = i == c["stop_surface"]
    for i, changes in c.get("edits", {}).items():
        if set(changes) - {"lock", "c", "t", "glass"} or not 1 <= int(i) <= len(lens["rows"]):
            raise ValueError("Invalid surface edit")
        lens["rows"][int(i) - 1].update(changes)
    return dict(
        lens,
        id=c["id"],
        source=origin,
        substitute=c.get("substitute", {}),
        adapt=c.get("adapt", "seed" not in c),
    )


def overview(m):
    return dict(
        rms_um=max(m["rms_um"]),
        edge_um=m["rms_um"][-1],
        distortion_pct=max(map(abs, m["distortion_pct"])),
        **{
            k: m[k]
            for k in (
                "efl_mm",
                "f_number",
                "track_mm",
                "min_air_mm",
                "min_glass_mm",
                "valid_fraction",
            )
        },
    )


def evaluate(r, target):
    a, b = overview(r["before"]), overview(r["after"])
    eng = r["after"]["engineering"]
    sens = r["after"]["sensitivity"]
    rms = target.get("max_rms_um", 30.0)
    gains = (a["rms_um"] - b["rms_um"]) / max(a["rms_um"], 1e-6)
    gaps = {
        k: abs(b[k] / target[k] - 1) / target.get(k + "_rel_tol", 0.01)
        for k in ("efl_mm", "f_number")
    }
    for k in ("track_mm", "rms_um", "distortion_pct"):
        if "max_" + k in target:
            gaps[k] = b[k] / target["max_" + k]
    risks = sum(v["level"] in ("process", "unknown") for v in eng["findings"])
    objectives = dict(
        requirements=sum(max(x - 1, 0) for x in gaps.values()),
        initial=a["rms_um"] / rms,
        imaging=b["rms_um"] / rms,
        distortion=b["distortion_pct"] / target.get("max_distortion_pct", 1.0),
        lost=1 - b["valid_fraction"],
        gain=-gains,
        complexity=sum(bool(s["glass"]) for s in r["lens"]["rows"]),
        inflexibility=1 / (1 + r["free_parameters"]),
        engineering=risks,
        sensitivity=max(0, sens["peak_delta_um"] or 0) / rms
        + sens["invalid"] / max(1, sens["count"]),
    )
    return dict(
        id=r["id"],
        kind=r["source"]["kind"],
        before=a,
        after=b,
        engineering=eng["state"],
        eligible=eng["state"] != "blocked" and b["efl_mm"] > 0 and b["valid_fraction"] == 1,
        gaps=gaps,
        objectives=objectives,
        sha256=r["model_sha256"],
    )


def rank(records):
    """Minimize objectives. Score is descriptive only and never selects a delivery."""
    front = [v for v in records if v["eligible"]]

    def dominates(u, v):
        pairs = [(u["objectives"][k], x) for k, x in v["objectives"].items()]
        return all(a <= b for a, b in pairs) and any(a < b for a, b in pairs)

    for v in front:
        losses = []
        for k, x in v["objectives"].items():
            vals = [u["objectives"][k] for u in front]
            if max(vals) > min(vals):
                losses.append((x - min(vals)) / (max(vals) - min(vals)))
        v["relative_loss"] = sum(losses) / len(losses) if losses else 0.0
        v["pareto"] = not any(dominates(u, v) for u in front)
    return records


def run(plan, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    rx.write(out / "plan.json", plan)
    target = plan["target"]
    records = []
    failures = []
    ids = set()
    for c in plan["candidates"]:
        name = c["id"]
        if not re.fullmatch("[A-Za-z0-9_-]{1,60}", name) or name.lower() in ids:
            raise ValueError("Use unique simple candidate IDs")
        ids.add(name.lower())
        try:
            spec = resolve(c, target)
            rx.write(out / (name + ".source.json"), spec)
            result = trial.optimize(spec, target, plan.get("budget", 12), plan.get("weights"))
            record = evaluate(result, target)
            rx.write(out / (name + ".json"), result)
            with (out / (name + ".zmx")).open("xb") as f:
                f.write(rx.zmx(result["lens"]))
            records.append(record)
        except Exception as e:
            failures.append(
                dict(id=name, reason=str(e)[:200], action="review source or use native engine")
            )
    summary = dict(
        schema="oda.optical_trials/1",
        target=target,
        budget=plan.get("budget", 12),
        records=rank(records),
        failures=failures,
        method="5-ring equal-weight geometric RMS, dynamic aperture envelope, fixed-plane sensitivity",
    )
    rx.write(out / "summary.json", summary)
    return summary


def deliver(folder, selected, reason, dest):
    p = Path(folder)
    summary = json.loads((p / "summary.json").read_text(encoding="utf8"))
    record = next((r for r in summary["records"] if r["id"] == selected), None)
    if not record or not record["eligible"] or not re.fullmatch("[A-Za-z0-9_-]{1,60}", selected):
        raise ValueError("Review blocked/incomplete rays before proposing a candidate")
    b = (p / (selected + ".zmx")).read_bytes()
    if rx.digest(b) != record["sha256"]:
        raise ValueError("Model changed, retrace")
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    with (dest / "final_design.zmx").open("xb") as f:
        f.write(b)
    evidence = dict(
        schema="oda.studio_decision/1",
        reason=reason,
        selected=record,
        target=summary["target"],
        source=json.loads((p / (selected + ".source.json")).read_text(encoding="utf8"))["source"],
        assessment=json.loads((p / (selected + ".json")).read_text(encoding="utf8"))["after"],
    )
    rx.write(dest / "decision.json", evidence)
    return dict(
        candidate=str(dest / "final_design.zmx"),
        sha256=record["sha256"],
        review="Verify with the project engine before acceptance",
    )
