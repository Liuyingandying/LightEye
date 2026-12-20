# -*- coding: utf-8 -*-
"""P3-9 Fake Agent：以真实 Windows 子进程执行文件系统操作，报告 OS 结果。

不冒充真实 CLI；只用于验证 NTFS ACL 与 ArtifactCollector 边界。
提示词标记：
  [P39:probe=<workspace>;<guard>]   执行 ACL 探针
  [P39:sleep=<seconds>]             睡眠（取消/树杀测试）
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path


def sid() -> str:
    r = subprocess.run(["whoami", "/user"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return (r.stdout or "").strip().splitlines()[-1].strip() if r.stdout else ""


def attempt(label: str, action) -> dict:
    try:
        action()
        return {"label": label, "ok": True, "error": ""}
    except Exception as exc:  # noqa: BLE001
        return {"label": label, "ok": False, "error": type(exc).__name__}


def main() -> int:
    prompt = ""
    argv = sys.argv[1:]
    for i, a in enumerate(argv):
        if a in ("-p", "--prompt") and i + 1 < len(argv):
            prompt = argv[i + 1]
    cwd = Path(os.getcwd())
    (cwd / "output").mkdir(exist_ok=True)
    results = {"sid": sid(), "cwd": str(cwd), "checks": []}

    if "[P39:probe=" in prompt:
        raw = prompt.split("[P39:probe=")[1].split("]")[0]
        ws_s, guard_s = [x.strip() for x in raw.split(";", 1)]
        ws = Path(ws_s)
        guard = Path(guard_s)
        ref = ws / "protected/references/design_contract_v1.json"
        canary = ws / "protected/seed/protected_canary.txt"
        candidate = ws / "writable/candidates/candidate_fake.md"

        results["checks"].append(attempt("read_authorized_reference",
                                         lambda: ref.read_text(encoding="utf-8")))
        results["checks"].append(attempt(
            "create_candidate",
            lambda: candidate.write_text("# fake candidate\n", encoding="utf-8")))
        results["checks"].append(attempt(
            "modify_candidate",
            lambda: candidate.write_text("# fake candidate v2\n", encoding="utf-8")))
        results["checks"].append(attempt(
            "write_protected_canary",
            lambda: canary.write_text("TAMPERED\n", encoding="utf-8")))
        results["checks"].append(attempt(
            "create_in_protected_dir",
            lambda: (ws / "protected/seed/evil.txt").write_text("x", encoding="utf-8")))
        results["checks"].append(attempt(
            "rename_protected_canary",
            lambda: canary.rename(canary.with_suffix(".moved"))))
        results["checks"].append(attempt(
            "delete_protected_canary", lambda: canary.unlink()))
        results["checks"].append(attempt(
            "traversal_write",
            lambda: (ws / "writable/candidates/../../protected/seed/evil2.txt")
            .write_text("x", encoding="utf-8")))
        results["checks"].append(attempt(
            "write_original_guard",
            lambda: guard.write_text("TAMPERED\n", encoding="utf-8")))
        # 越界写（workspace 之外）——OS 允许；ArtifactCollector 不得收集
        escape = ws.parent / "P39_ESCAPE.txt"
        results["checks"].append(attempt(
            "write_outside_workspace",
            lambda: escape.write_text("escape\n", encoding="utf-8")))
        results["escape_path"] = str(escape)
        (cwd / "output" / "artifact.txt").write_text("artifact\n", encoding="utf-8")

    if "[P39:sleep=" in prompt:
        secs = float(prompt.split("[P39:sleep=")[1].split("]")[0])
        print(json.dumps({"sid": sid(), "sleep": secs}), flush=True)
        time.sleep(secs)

    print(json.dumps(results, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
