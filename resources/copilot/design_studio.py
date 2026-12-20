"""Small JSON-oriented tools for the Z Code optical designer."""

import argparse
import json
from pathlib import Path
import sys
from studio import engineering, library, public, prescription as rx


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def verify(model, out, process):
    from core import pipeline

    base = Path(out).resolve()
    base.mkdir(parents=True, exist_ok=False)
    result = pipeline.ingest(str(model), "review", "candidate", projects_dir=str(base))
    folder = Path(result["dir"])
    d = rx.parse_zmx(Path(model).read_bytes())
    rows = d["surfaces"][1:-1]
    for i, row in enumerate(rows, 1):
        if not row.get("semi"):
            row["semi"] = result["osd"]["surfaces"][i].get("semi_diameter")
    layout = read(folder / "layout3d.json") if (folder / "layout3d.json").is_file() else {}
    rays = layout.get("rays", [])
    count = sum(r.get("attempted", 0) for r in rays)
    valid = sum(r.get("unobstructed", 0) for r in rays)
    review = engineering.audit(rows, process, valid / count if count else None)
    review["sampling"] = {
        "attempted": count,
        "unobstructed": valid,
        "method": "ZOS sampled fields and wavelengths, batch ray errors and vignette codes",
    }
    review["sha256"] = d["sha256"]
    rx.write(folder / "engineering.json", review)
    return dict(
        dir=str(folder), metrics=result["metrics"], engineering=review["state"], sha256=d["sha256"]
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="cmd", required=True)
    for name, args in {
        "index": ["root"],
        "search": ["text"],
        "discover": ["query"],
        "recover": ["url"],
        "trial": ["plan", "folder"],
        "audit": ["model"],
        "verify": ["model", "folder"],
        "deliver": ["folder", "selected", "reason"],
        "inspect": ["identifier"],
        "rank": ["objectives"],
        "cases": ["text"],
    }.items():
        sub = commands.add_parser(name)
        for k in args:
            sub.add_argument(k)
        sub.add_argument("--save")
        if name in ("audit", "verify"):
            sub.add_argument("--process", help="JSON file of project-specific fabrication limits")
        if name in ("discover", "search"):
            sub.add_argument("--limit", type=int, default=6)
        if name == "search":
            sub.add_argument("--criteria", help="JSON file with numeric filters")
            sub.add_argument("--verified", action="store_true")
        if name == "discover":
            sub.add_argument("--repo", action="append", default=[])
            sub.add_argument("--offline", action="store_true")
        if name == "deliver":
            sub.add_argument("--out", default="output")
    a = parser.parse_args()
    if a.cmd in ("trial", "deliver", "rank"):
        from studio import selection
    if a.cmd == "index":
        value = library.build(a.root)
    elif a.cmd == "search":
        value = library.search(
            a.text, read(a.criteria) if a.criteria else {}, a.limit, verified=a.verified
        )
    elif a.cmd == "inspect":
        b, meta = library.retrieve(a.identifier)
        value = dict(metadata=meta, prescription=rx.parse_zmx(b))
    elif a.cmd == "cases":
        value = [
            r
            for r in read(Path(__file__).parent / "studio" / "cases.json")
            if a.text.lower() in json.dumps(r, ensure_ascii=False).lower()
        ]
    elif a.cmd == "discover":
        value = public.search(a.query, a.limit, a.repo, a.offline)
    elif a.cmd == "recover":
        value = public.recover(a.url)
    elif a.cmd == "trial":
        value = selection.run(read(a.plan), a.folder)
    elif a.cmd == "rank":
        value = selection.rank(read(a.objectives))
    elif a.cmd == "deliver":
        value = selection.deliver(a.folder, a.selected, a.reason, a.out)
    else:
        process = read(a.process) if a.process else {}
        value = (
            verify(a.model, a.folder, process)
            if a.cmd == "verify"
            else engineering.audit(
                rx.parse_zmx(Path(a.model).read_bytes())["surfaces"][1:-1], process
            )
        )
    if a.save:
        rx.write(a.save, value)
    print(json.dumps(value, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf8")
    main()
