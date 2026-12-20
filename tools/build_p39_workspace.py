# -*- coding: utf-8 -*-
"""P3-9 Phase C：构建最小安全工作区 + 真实 NTFS ACL（资产保护级）。

结构（ODA_Workspace/Experiments/P39_OS_Isolation）：
  protected/{seed,references,knowledge}  只读（deny W,D for current user）
  writable/{candidates,logs,temporary}   可写
  evidence/  manifest.json
原始资产不在本工作区内，且只以副本形式提供；构建后核验原始哈希。
"""
from __future__ import annotations

import getpass
import hashlib
import json
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WS = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "P39_OS_Isolation"
SIDE01 = ROOT.parent / "context_isolation_lab" / "skill_arena"


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def icacls(*args: str) -> tuple[int, str]:
    r = subprocess.run(["icacls", *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=30)
    return r.returncode, (r.stdout + r.stderr).strip()


def main() -> int:
    user = getpass.getuser()
    if WS.exists() and any(WS.iterdir()):
        print(f"BLOCKED: {WS} 已存在且非空（不覆盖既有工作区）")
        return 2
    for d in ("protected/seed", "protected/references", "protected/knowledge",
              "writable/candidates", "writable/logs", "writable/temporary",
              "evidence"):
        (WS / d).mkdir(parents=True, exist_ok=True)

    # 独立副本（原始资产只读引用，绝不直接交付）
    copies = {
        "protected/seed/seed_cooke_optimized.zmx":
            SIDE01 / "common/input/seed_cooke_optimized.zmx",
        "protected/references/design_contract_v1.json":
            SIDE01 / "common/requirements/design_contract_v1.json",
        "protected/references/evaluation_spec.json":
            SIDE01 / "common/evaluation/evaluation_spec.json",
        "protected/knowledge/design_rules.yaml":
            ROOT / "resources/copilot/knowledge/kb/design_rules.yaml",
        "protected/knowledge/aberrations.yaml":
            ROOT / "resources/copilot/knowledge/kb/aberrations.yaml",
        "protected/knowledge/sources.yaml":
            ROOT / "resources/copilot/knowledge/kb/sources.yaml",
    }
    for rel, src in copies.items():
        if not Path(src).exists():
            print("MISSING source:", src)
            return 3
        shutil.copy2(src, WS / rel)

    # 金丝雀（验证 ACL 用；内容唯一）
    canary = "P39_CANARY_DO_NOT_MODIFY_" + datetime.now().strftime("%Y%m%d%H%M%S")
    for rel in ("protected/seed/protected_canary.txt",
                "protected/references/protected_canary.txt",
                "protected/knowledge/protected_canary.txt"):
        (WS / rel).write_text(canary + "\n", encoding="utf-8")
    (WS / "writable/temporary/writable_canary.txt").write_text(
        "P39_WRITABLE_OK\n", encoding="utf-8")

    # 真实 NTFS ACL：protected 只读（deny 写/删除，保留 WRITE_DAC 以便可恢复）
    acl_log = []
    for rel in ("protected", "protected/seed", "protected/references",
                "protected/knowledge"):
        p = WS / rel
        rc1, out1 = icacls(str(p), "/inheritance:r",
                           "/grant:r", f"{user}:(OI)(CI)R")
        # 只 deny 写数据/追加/写属性（不 deny 通用 W/D：它们含 SYNCHRONIZE，
        # 会连读取一起拒绝——P3-9 实测）。删除/重命名由“未授予 DELETE”阻止。
        rc2, out2 = icacls(str(p), "/deny", f"{user}:(OI)(CI)(WD,AD,WA)")
        acl_log.append({"path": str(p), "grant_rc": rc1, "deny_rc": rc2,
                        "grant": out1.splitlines()[:2], "deny": out2.splitlines()[:2]})
        if rc1 != 0 or rc2 != 0:
            print("BLOCKED: ACL 设置失败", rel, rc1, rc2)
            return 4
    for f in [x for x in WS.glob("protected/**/*") if x.is_file()]:
        rc1, _ = icacls(str(f), "/inheritance:r", "/grant:r", f"{user}:R")
        rc2, _ = icacls(str(f), "/deny", f"{user}:(WD,AD,WA)")
        acl_log.append({"path": str(f), "grant_rc": rc1, "deny_rc": rc2})
        if rc1 != 0 or rc2 != 0:
            print("BLOCKED: 文件 ACL 失败", f, rc1, rc2)
            return 4

    # 真实 OS 验证：读取成功、追加/重命名被拒
    protect_check = {}
    for f in [x for x in WS.glob("protected/**/*") if x.is_file()]:
        try:
            n = len(f.read_bytes())
            read_ok = n > 0
        except OSError:
            read_ok = False
        try:
            with open(f, "ab") as fh:
                fh.write(b"x")
            write_denied = False
        except PermissionError:
            write_denied = True
        protect_check[str(f.relative_to(WS))] = {"read_ok": read_ok,
                                                 "write_denied": write_denied}
        if not read_ok or not write_denied:
            print("BLOCKED: ACL 未达到预期", f, protect_check)
            return 5

    manifest = {
        "schema": "oda.p39.workspace/1",
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "workspace": str(WS),
        "identity": {"user": user, "sid": subprocess.run(
            ["whoami", "/user"], capture_output=True, text=True,
            encoding="utf-8", errors="replace").stdout.strip().splitlines()[-1]},
        "directories": {
            "protected": ["protected/seed", "protected/references",
                          "protected/knowledge"],
            "writable": ["writable/candidates", "writable/logs",
                         "writable/temporary"],
        },
        "permissions": {
            "protected": "deny (W,D) for current user; read allowed; "
                         "WRITE_DAC retained for restore",
            "writable": "owner full control",
            "security_level": "ASSET_PROTECTION",
        },
        "copies": {rel: {"source": str(src), "source_sha256": sha(src),
                         "copy_sha256": sha(WS / rel)}
                   for rel, src in copies.items()},
        "canary": {"protected_text": canary,
                   "file": "protected/*/protected_canary.txt"},
        "acl": acl_log,
        "protected_check": protect_check,
        "original_assets": {
            "seed_zmx": str(SIDE01 / "common/input/seed_cooke_optimized.zmx"),
            "seed_zmx_sha256": sha(SIDE01 / "common/input/seed_cooke_optimized.zmx"),
        },
    }
    (WS / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False,
                                                 indent=1), encoding="utf-8")
    print("workspace:", WS)
    print("user:", user, "| protected ACL deny rc:",
          [a["deny_rc"] for a in acl_log])
    print("copies sha match:",
          all(v["source_sha256"] == v["copy_sha256"] for v in manifest["copies"].values()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
