# -*- coding: utf-8 -*-
"""Phase 4-R1 环境：R1 目录 + Seed 独立副本（原始 Seed 只读）。"""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ARENA = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_Optical_Arena"
R1 = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_R1"
SEED = ARENA / "seed/seed_cooke_optimized.zmx"


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main() -> int:
    if (R1 / "seed/seed_copy.zmx").exists():
        print("BLOCKED: R1 已初始化（不覆盖）")
        return 2
    for d in ("seed", "optimization_A", "optimization_B", "measurements",
              "evidence"):
        (R1 / d).mkdir(parents=True, exist_ok=True)
    shutil.copy2(SEED, R1 / "seed/seed_copy.zmx")
    (R1 / "seed/seed_copy_utf8.zmx").write_text(
        SEED.read_bytes().decode("utf-16"), encoding="utf-8")
    man = {
        "schema": "oda.p4r1.setup/1",
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "root": str(R1),
        "source_seed": str(SEED),
        "source_seed_sha256": sha(SEED),
        "seed_copy_sha256": sha(R1 / "seed/seed_copy.zmx"),
        "seed_copy_utf8_sha256": sha(R1 / "seed/seed_copy_utf8.zmx"),
    }
    (R1 / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1),
                                      encoding="utf-8")
    print(json.dumps(man, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
