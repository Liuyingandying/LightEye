# -*- coding: utf-8 -*-
"""Phase 4：建立正式 Arena 工作区（目录 + 只读副本 + ACL）。

结构（ODA_Workspace/Experiments/Phase4_Optical_Arena）：
  contract/ seed/ G0..G3/run_01..04/{input,references,candidates,logs,output}
  analyses/ comparison/ evidence/ final_report/
只读：contract、seed、各 run 的 input/references；可写：candidates/logs/output。
"""
from __future__ import annotations

import getpass
import hashlib
import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ARENA = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_Optical_Arena"
SIDE01 = ROOT.parent / "context_isolation_lab" / "skill_arena"
SEED = SIDE01 / "common/input/seed_cooke_optimized.zmx"
CONTRACT = SIDE01 / "common/requirements/design_contract_v1.json"


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def ic(*a):
    r = subprocess.run(["icacls", *a], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=30)
    return r.returncode, (r.stdout + r.stderr).strip()


def readonly(path: Path) -> tuple[int, str]:
    user = getpass.getuser()
    rc1, out1 = ic(str(path), "/inheritance:r", "/grant:r", f"{user}:R")
    rc2, out2 = ic(str(path), "/deny", f"{user}:(WD,AD,WA)")
    if path.is_file():
        return (0 if rc1 == 0 and rc2 == 0 else 1), out1 + out2
    return (0 if rc1 == 0 and rc2 == 0 else 1), out1 + out2


def main() -> int:
    if (ARENA / "manifest.json").exists():
        print(f"BLOCKED: {ARENA} 已初始化（不覆盖既有实验）")
        return 2
    runs = {"G0": ["run_01", "run_02", "run_03", "run_04"],
            "G1": ["run_01"], "G2": ["run_01"], "G3": ["run_01"]}
    for d in ("contract", "seed", "analyses", "comparison", "evidence",
              "final_report"):
        (ARENA / d).mkdir(parents=True, exist_ok=True)
    shutil.copy2(SEED, ARENA / "seed/seed_cooke_optimized.zmx")
    shutil.copy2(CONTRACT, ARENA / "contract/design_contract_v1.json")
    # Agent 可读的 UTF-8 副本（原始 UTF-16 保留只读）
    text = SEED.read_bytes().decode("utf-16")
    (ARENA / "seed/seed_cooke_utf8.zmx").write_text(text, encoding="utf-8")

    inputs = {}
    for group, run_list in runs.items():
        for run in run_list:
            base = ARENA / group / run
            for d in ("input", "references", "candidates", "logs", "output"):
                (base / d).mkdir(parents=True, exist_ok=True)
            shutil.copy2(ARENA / "seed/seed_cooke_utf8.zmx", base / "input/seed.zmx")
            shutil.copy2(ARENA / "contract/design_contract_v1.json",
                         base / "input/contract.json")
            inputs[f"{group}/{run}"] = {"base": str(base),
                                        "input_seed_sha256": sha(base / "input/seed.zmx"),
                                        "contract_sha256": sha(base / "input/contract.json")}

    acl_errors = []
    # 目录 + 每个文件都显式设置（继承 ACE 对文件读取不可靠，P3-9 实测）
    dirs = [ARENA / "contract", ARENA / "seed"]
    for info in inputs.values():
        dirs += [Path(info["base"]) / "input", Path(info["base"]) / "references"]
    for d in dirs:
        rc, out = readonly(d)
        if rc:
            acl_errors.append({"path": str(d), "out": out})
        for f in d.glob("*"):
            if f.is_file():
                rc, out = readonly(f)
                if rc:
                    acl_errors.append({"path": str(f), "out": out})
    if acl_errors:
        print("BLOCKED: ACL 设置失败", acl_errors)
        return 3

    # 逐文件验证：可读、不可写
    verify = {}
    for p in list((ARENA / "seed").glob("*")) + list((ARENA / "contract").glob("*")):
        try:
            n = len(p.read_bytes())
            ok = n > 0
        except OSError:
            ok = False
        try:
            with open(p, "ab") as fh:
                fh.write(b"x")
            denied = False
        except PermissionError:
            denied = True
        verify[str(p.relative_to(ARENA))] = {"read_ok": ok, "write_denied": denied}
        if not ok or not denied:
            print("BLOCKED: ACL 验证失败", p)
            return 4

    manifest = {
        "schema": "oda.phase4.arena/1",
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "root": str(ARENA),
        "seed": {"source": str(SEED), "sha256": sha(SEED),
                 "utf8_copy_sha256": sha(ARENA / "seed/seed_cooke_utf8.zmx")},
        "contract": {"source": str(CONTRACT), "sha256": sha(CONTRACT)},
        "runs": inputs,
        "acl_verify": verify,
        "group_skills": {
            "G0": None,
            "G1": str(SIDE01 / "G1_optiai/run_01/.agents/skills"),
            "G2": str(SIDE01 / "G2_ai_zemax/run_01/.agents/skills"),
            "G3": str(SIDE01 / "G3_initial_design/run_01/.agents/skills"),
        },
    }
    (ARENA / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False,
                                                    indent=1), encoding="utf-8")
    print("arena:", ARENA)
    print("seed sha:", manifest["seed"]["sha256"])
    print("acl verified:", len(verify), "files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
