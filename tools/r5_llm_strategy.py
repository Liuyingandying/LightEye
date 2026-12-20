# -*- coding: utf-8 -*-
"""P4-R4 真实 LLM 策略请求（1 次 CLI 调用，失败最多重试 1 次）。

L0 plan + 固定拒绝清单；仅要求模型输出结构化 JSON；不执行任何工具写操作。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import app.config as cfg  # noqa: E402
from app.agent_gateway import (  # noqa: E402
    CliResolver, GatewayAgent, LEVEL_L0_READ_ONLY, STATUS_SUCCEEDED,
)
from app.optimization_strategy import (  # noqa: E402
    ALLOWED_OBJECTIVES, ALLOWED_PROFILES, ALLOWED_VARS, SCHEMA, StrategyError,
    validate_strategy,
)
from app.provider import provider_from_settings, resolve_api_key  # noqa: E402
from app.settings import SettingsStore  # noqa: E402
from app.zcode_profiles import ZCodeProfileManager  # noqa: E402

R1 = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_R1"
R3 = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_R3"
R5 = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_R5"


def prompt() -> str:
    seed = json.loads((R3 / "evaluations/seed.json").read_text(encoding="utf-8"))
    m = seed["metrics"]
    vars_init = {}
    try:
        opt = json.loads((R1 / "evidence/optimize_A.json").read_text(encoding="utf-8"))
        vars_init = {k: v["before"] for k, v in opt["result"]["variable_delta"].items()}
    except Exception:
        pass
    return f"""你是光学设计策略模块。只输出一个 JSON 对象，不要 Markdown、不要解释、不要工具调用。

当前 Seed 独立测量（单色 0.55 µm、同采样）：
- RMS worst: {m['rms_worst_um']['value']} µm
- MTF@50 lp/mm worst T: {m['mtf50_T_worst']['value']}（指定频率处的 MTF，不是 MTF=0.5 的频率）
- 畸变: {m['distortion_pct']['value']} %
- EFL 50 mm，F/# 5，半视场 20°
变量白名单（可全选或子集）：{list(ALLOWED_VARS)}
变量初值（mm）：{json.dumps(vars_init, ensure_ascii=False)}

Phase C 已验证（跨候选实测）：
- MTF operand 误差与独立最差 MTF 的 Spearman = -0.93（operand 布局 sampling/wave/field/freq 已校准）
- TRAC 误差与独立 RMS 的 Spearman = +0.94（除 R1-B 替换过 MF 的候选）
- 已实测：MTF 优先（profile=mtf_priority）可把 MTF@50 worst T 从 0.0725 提到 0.273，
  但 RMS 恶化约 14%；balance 曾因边厚越界失败。
允许的 merit_profile：{list(ALLOWED_PROFILES)}
已失败：R1 的错误 MTF operand 布局导致独立评价严重退化；R4 的纯 RMS 优化回到 Seed 局部最优。

输出严格符合：
{{
  "schema": "{SCHEMA}",
  "strategy_type": "local_optimization",
  "objective": one of {list(ALLOWED_OBJECTIVES)},
  "merit_profile": one of {list(ALLOWED_PROFILES)},
  "variable_set": [subset of allowed variables],
  "reason": "依据实测数据（<=500字）",
  "expected_tradeoff": "RMS 与 MTF/畸变的权衡",
  "stop_condition": "何时停止"
}}
只输出 JSON，第一个字符必须是 {{，最后一个字符必须是 }}。"""


def extract_json(text: str):
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"\n?```$", "", text).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("响应中没有 JSON 对象")
    return json.loads(text[start:end + 1])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--task-prefix", default="p4r4_strategy")
    args = ap.parse_args()
    out = Path(args.out)
    if out.exists():
        print("BLOCKED: 策略文件已存在（不覆盖）")
        return 2
    settings = SettingsStore(Path(cfg.SETTINGS_FILE))
    provider = provider_from_settings(settings)
    key = resolve_api_key(settings)
    if provider is None or not key:
        print("BLOCKED: Provider/凭据未配置")
        return 3
    mgr = ZCodeProfileManager(ROOT / "_work" / "p4r5_profiles")
    prof = mgr.prepare_for_run("P4R5_strategy", provider, key,
                              provider_display_name=provider.provider_id)
    app = QApplication.instance() or QApplication([])
    gw = GatewayAgent(CliResolver.resolve(settings.data))
    evidence = {"schema": "oda.p4r4.llm_strategy_request/1",
                "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "attempts": []}
    prompt_text = prompt()
    last_error = ""
    for attempt in range(1, 3):     # 预算：最多 2 次请求
        task_id = f"{args.task_prefix}_a{attempt}"
        task = gw.start_task(ROOT / "_work" / "p4r5_llm", "P4R5_Strategy",
                             prompt_text + (f"\n\n上次输出无效：{last_error}\n请重新只输出 JSON。"
                                            if last_error else ""),
                             mode="plan", timeout_seconds=180,
                             level=LEVEL_L0_READ_ONLY, task_id=task_id,
                             provider=provider, profile=prof,
                             profile_manager=mgr, require_model_lock=True)
        loop = QEventLoop()
        gw.taskFinished.connect(lambda _tid: loop.quit())
        QTimer.singleShot(200 * 1000, loop.quit)
        loop.exec()
        task_json = json.loads((task.workspace.root / "task.json").read_text(encoding="utf-8"))
        response = (task_json.get("summary") or {}).get("response", "")
        entry = {"attempt": attempt, "status": task_json.get("final_status"),
                 "model_check": task_json.get("model_check"),
                 "usage": task_json.get("token_usage"), "response": response,
                 "task": str(task.workspace.root)}
        evidence["attempts"].append(entry)
        if task_json.get("final_status") != STATUS_SUCCEEDED:
            last_error = f"CLI 状态 {task_json.get('final_status')}"
            continue
        if (task_json.get("model_check") or {}).get("status") != "MODEL_MATCH":
            print("BLOCKED: 模型门未通过，停止")
            break
        try:
            raw = extract_json(response)
            strategy = validate_strategy(raw)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(strategy, ensure_ascii=False, indent=1),
                           encoding="utf-8")
            evidence["validated"] = True
            evidence["strategy"] = strategy
            break
        except (ValueError, StrategyError) as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            evidence["validated"] = False
            evidence["last_error"] = last_error
    evidence["finished_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text(json.dumps(evidence, ensure_ascii=False, indent=1),
                                 encoding="utf-8")
    print(json.dumps({"validated": evidence.get("validated"),
                      "attempts": len(evidence["attempts"]),
                      "strategy": evidence.get("strategy"),
                      "last_error": evidence.get("last_error", "")},
                     ensure_ascii=False, indent=1))
    return 0 if evidence.get("validated") else 1


if __name__ == "__main__":
    sys.exit(main())
