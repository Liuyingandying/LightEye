# -*- coding: utf-8 -*-
"""P3-3 Phase D：Agent L0 分析（1 次真实 CLI 调用）。

严格约束：
* 只走 Gateway 的 L0_READ_ONLY（plan + 完整拒绝清单，P3-2 已实测）；
* 输入只有本次实验的测试副本（脱敏：无用户路径/凭据）；
* Agent 不得写文件、不得执行 shell（工具级禁用）；
* 返回值由本脚本解析校验后归档（Agent 不直接创建文件）。

用法（在 desktop_app/ 下）：
  python tools/p3_agent_analysis.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.agent_gateway import GatewayAgent  # noqa: E402

FIXTURE = REPO / "_work" / "p3_3" / "fixtures" / "stage5_final.utf8.zmx"
MANIFEST = REPO / "_work" / "p3_3" / "fixture_manifest.json"
OUT_DIR = REPO / "_work" / "p3_3"
PROJECT = OUT_DIR / "project"          # Gateway 项目目录（AgentRuns 会在其下）

PROMPT = """你正在对一个真实光学设计文件做只读分析。工作目录中有 input/stage5_final.utf8.zmx（Zemax 顺序模式 ZMX，UTF-8 版本）。

请用 Read 工具读取该文件，然后仅以 JSON 对象作为最终回复（不要 Markdown 代码块以外的文字）。严格按以下 schema：

{
  "schema_version": "oda.agent_analysis/1",
  "case_id": "p33_micro100x",
  "optical_system_summary": {"system_type": "", "conjugate": "", "notes": ""},
  "design_parameters": {"efl_mm": null, "f_number": null, "na": null, "magnification": null, "wavelengths_nm": [], "surface_count": null, "element_count": null, "stop_surface": null, "glass_materials": []},
  "potential_aberrations": [{"aberration": "", "evidence_from_file": "", "reasoning": "", "confidence": "high|medium|low"}],
  "engineering_concerns": [{"concern": "", "evidence_from_file": "", "severity": "high|medium|low"}],
  "recommended_analyses": ["MTF", "RMS spot", "..."],
  "optimization_directions": [{"direction": "", "expected_effect": "", "risk": ""}],
  "assumptions": [],
  "unknowns": [],
  "evidence_refs": [{"claim": "", "file_line_hint": ""}]
}

规则（必须遵守）：
1. design_parameters 只能填文件里能直接读到的值；读不到就填 null/空数组，绝不猜测。
2. 禁止编造 MTF、RMS、畸变等任何实测性能数值——本任务没有 Zemax 测量数据。
3. potential_aberrations 的每一条必须给出 evidence_from_file（面号/材料/曲率等可核对线索）与 confidence。
4. assumptions 与 unknowns 必须分开列出。"""


def main() -> int:
    app = QApplication.instance() or QApplication([])
    gw = GatewayAgent()
    spec = gw.cli_spec
    if not spec or not spec.version:
        print("CLI 不可用")
        return 2
    fixture = FIXTURE
    assert fixture.exists(), fixture
    task = gw.start_task(
        PROJECT, "p33", PROMPT, mode="plan", timeout_seconds=300,
        input_files=[fixture])
    print(f"task={task.task_id} level={task.level} mode={task.mode} "
          f"deny={task.disallowed_tools}")
    end = time.time() + 320
    while time.time() < end and task.final_status in ("QUEUED", "RUNNING", "CANCEL_REQUESTED"):
        app.processEvents()
        time.sleep(0.1)
    print("final:", task.final_status, "exit:", task.exit_code)
    print("usage:", json.dumps(task.token_usage, ensure_ascii=False))

    # 可信 Python 层解析（Agent 不直接创建文件）
    result = {"schema_version": None}
    raw_resp = str((task.summary or {}).get("response") or "")
    parsed = None
    if raw_resp.strip():
        # 去掉可能的 markdown 包裹
        txt = raw_resp.strip()
        if "```" in txt:
            parts = txt.split("```")
            for part in parts:
                part = part.strip()
                if part.startswith("{"):
                    txt = part
                    break
        try:
            parsed = json.loads(txt)
        except ValueError:
            # 尝试取第一个 { 到最后一个 }
            i, j = txt.find("{"), txt.rfind("}")
            if i >= 0 and j > i:
                try:
                    parsed = json.loads(txt[i:j + 1])
                except ValueError:
                    parsed = None
    out = {
        "task_id": task.task_id,
        "status": task.final_status,
        "exit_code": task.exit_code,
        "usage": task.token_usage,
        "cli_version": task.cli_version,
        "level": task.level,
        "mode": task.mode,
        "deny_list": task.disallowed_tools,
        "prompt_sha256": task.prompt_sha256,
        "raw_response": raw_resp,
        "parsed": parsed,
        "parse_ok": isinstance(parsed, dict),
    }
    target = OUT_DIR / "agent_analysis_raw.json"
    target.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("parsed ok:", out["parse_ok"], "| response chars:", len(raw_resp))
    if parsed:
        print("system:", parsed.get("optical_system_summary"))
        print("params:", json.dumps(parsed.get("design_parameters"), ensure_ascii=False)[:300])
        print("aberrations:", len(parsed.get("potential_aberrations") or []),
              "| unknowns:", len(parsed.get("unknowns") or []))
    return 0


if __name__ == "__main__":
    sys.exit(main())
