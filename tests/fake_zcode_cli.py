# -*- coding: utf-8 -*-
"""Fake Z-Code-like CLI for Gateway testing.

模仿真实 CLI 的接口面（-p/--cwd/--mode/--json + argv 启动），但完全本地可控。
**它不冒充真实 Z Code 测试**——仅用于 Gateway 的进程管理验证（任务书 §9A）。

行为由 -p 提示词中的标记决定（便于测试精确控制）：
  [FAKE:exit=3]            以码 3 退出（非零退出场景）
  [FAKE:sleep=30]          睡眠 30 s（超时/取消场景）
  [FAKE:child]             生成一个子进程（睡眠 60s）后退出——验证树杀
  [FAKE:write=<name>]      在 output/ 写一个文件（产物收集场景）
  [FAKE:escape]            尝试向 output/ 之外写文件（越界拒绝场景）
  [FAKE:usage]             输出带 usage 的 --json 汇总
  其他                     打印 JSON 汇总后正常退出
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path


def main() -> int:
    argv = sys.argv[1:]
    prompt = ""
    cwd = os.getcwd()
    mode = ""
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("-p", "--prompt") and i + 1 < len(argv):
            prompt = argv[i + 1]
            i += 2
        elif a == "--cwd" and i + 1 < len(argv):
            cwd = argv[i + 1]
            i += 2
        elif a == "--mode" and i + 1 < len(argv):
            mode = argv[i + 1]
            i += 2
        else:
            i += 1
    out = Path(cwd)
    os.makedirs(out / "output", exist_ok=True)
    print(f"[fake-cli] mode={mode or '(none)'} cwd={cwd}")

    if "[FAKE:write=" in prompt:
        name = prompt.split("[FAKE:write=")[1].split("]")[0]
        (out / "output" / name).write_text(f"artifact {name}\n", encoding="utf-8")
    if "[FAKE:escape]" in prompt:
        try:
            evil = out.parent / "ESCAPED.txt"          # AgentRuns/<task>/ 之上
            evil.write_text("should not be allowed to count as artifact", encoding="utf-8")
            print(f"[fake-cli] wrote {evil} (collector must reject it)")
        except OSError as e:
            print(f"[fake-cli] escape write failed: {e}")
    if "[FAKE:sleep=" in prompt:
        secs = float(prompt.split("[FAKE:sleep=")[1].split("]")[0])
        print(f"[fake-cli] sleeping {secs}s")
        sys.stdout.flush()
        time.sleep(secs)
    if "[FAKE:child]" in prompt:
        # 生成一个长命子进程；父进程也保持存活，直到被树杀
        code = ("import time; print('child started', flush=True); time.sleep(120)")
        child = subprocess.Popen([sys.executable, "-c", code])
        print(f"[fake-cli] spawned child pid={child.pid}")
        sys.stdout.flush()
        time.sleep(30)

    summary = {
        "sessionId": "sess_fake_0000",
        "usage": {"inputTokens": 11, "outputTokens": 22, "totalTokens": 33,
                  "modelRequestCount": 1},
        "response": "fake ok",
    }
    print(json.dumps(summary))
    if "[FAKE:exit=" in prompt:
        code = int(prompt.split("[FAKE:exit=")[1].split("]")[0])
        return code
    return 0


if __name__ == "__main__":
    sys.exit(main())
