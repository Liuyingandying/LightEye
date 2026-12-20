# -*- coding: utf-8 -*-
"""P4-R1 归档：证据/报告/manifest 哈希。"""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
R1 = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_R1"
EV = ROOT / "docs" / "evidence" / "P4_R1"


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main() -> int:
    for d in ("evidence", "final_report"):
        (R1 / d).mkdir(parents=True, exist_ok=True)
    for f in EV.glob("*.json"):
        shutil.copy2(f, R1 / "evidence" / f.name)
    for f in EV.glob("*.md"):
        shutil.copy2(f, R1 / "final_report" / f.name)
    for name in ("optimize_A.json", "optimize_B.json"):
        shutil.copy2(EV / name, R1 / "evidence" / name)

    pareto = json.loads((EV / "pareto.json").read_text(encoding="utf-8"))
    mp = R1 / "manifest.json"
    m = json.loads(mp.read_text(encoding="utf-8"))
    m["optimization"] = pareto["optimizer"]
    m["measurements"] = {
        "seed": pareto["rows"][0], "A": pareto["rows"][1], "B": pareto["rows"][2]}
    m["merit_vs_independent"] = pareto["merit_vs_independent"]
    m["verdict"] = pareto["verdict"]
    m["archived_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    m["hashes"] = {str(p.relative_to(R1)): sha(p) for p in R1.rglob("*")
                   if p.is_file() and p.name != "manifest.json"}
    mp.write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    print("archived; hashes:", len(m["hashes"]), "verdict:", m["verdict"]["status"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
