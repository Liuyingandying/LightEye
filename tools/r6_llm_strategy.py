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
    r5 = ROOT.parent.parent / "ODA_Workspace" / "Experiments" / "Phase4_R5" / "run_02"
    u = json.loads((r5 / "evaluations/iter3_balanced/unified.json").read_text(encoding="utf-8"))
    m = {k: u["metrics"][k]["value"] for k in (
        "rms_worst_um", "mtf50_T_worst", "distortion_pct", "opd_rms_waves",
        "efl_mm", "f_number")}
    osd = json.loads((r5 / "evaluations/iter3_balanced/bundle/osd.json").read_text(encoding="utf-8"))
    surf_lines = []
    for sfc in osd.get("surfaces", []):
        surf_lines.append(
            f"S{sfc['index']}: R={sfc.get('radius')} t={sfc.get('thickness')} "
            f"mat={sfc.get('material') or '-'} sd={sfc.get('semi_diameter')} "
            f"stop={sfc.get('is_stop')}")
    history = """1 Seed/mtf_priority(未缩放约束) -> ROLLBACK: 边厚 0.449
2 Seed/mtf_priority+强约束 -> ACCEPT mtf_seed_c: MTF 0.0725->0.2727(+276%), 畸变-80%, RMS 15.53->17.70(+14%)
3 Seed/balance -> ROLLBACK: 边厚越界
4 Seed/balance(LLM) -> REJECT: MTF +86%, 但 RMS +27.4% 超政策
5 mtf_seed_c/balance(迭代2) -> ROLLBACK: EFL 51.53/F# 5.13
6 mtf_seed_c/balance+EFL缩放 -> ACCEPT iter3: RMS 15.3555(-1.1%), MTF 0.0977(+34.8%), 畸变 0.0140%(-89.7%), OPD 0.9003"""
    return f"""你是光学设计策略模块。只输出一个 JSON 对象，不要 Markdown、不要解释、不要工具调用。

当前最佳基线 = iter3_balanced（P4-R5，已 Pareto 支配 Seed）：
- Zemax RMS worst: {m['rms_worst_um']} µm；Optiland RMS: 16.2359 µm
- Zemax MTF@50 lp/mm worst T: {m['mtf50_T_worst']}；Optiland: 0.0957
- 畸变: {m['distortion_pct']}%；OPD RMS: {m['opd_rms_waves']} waves
- EFL {m['efl_mm']} mm，F/# {m['f_number']}，最小边厚 >=0.5 mm
处方（iter3，只读）：
{chr(10).join(surf_lines)}

历史 6 次真实优化：
{history}

Design Contract 硬约束：EFL 50±0.5 mm、F/# 5±0.1、8 面/3 元件、SK16/F2、畸变 ≤1%、边厚 ≥0.5 mm。
变量白名单（可子集）：{list(ALLOWED_VARS)}
允许的 merit_profile：{list(ALLOWED_PROFILES)}
MTF 口径：单色 0.55 µm、50 lp/mm 处的 MTF 值（不是 MTF=0.5 的频率）。

请独立判断：
- 当前最值得改善的指标是什么？为什么？
- 哪些变量有合理潜力？
- 上一轮 iter3 为什么成功？
- 哪些失败策略不应重复？
- 是否存在 MTF 提升且维持 RMS/畸变的机会？
- 是否值得继续优化（若认为不值得，输出 STOP）？

输出严格符合以下两种之一：
1) 继续优化：
{{
  "schema": "{SCHEMA}",
  "strategy_type": "local_optimization",
  "objective": one of {list(ALLOWED_OBJECTIVES)},
  "merit_profile": one of {list(ALLOWED_PROFILES)},
  "variable_set": [subset of allowed variables],
  "reason": "基于上述真实反馈的独立判断（<=500字）",
  "expected_tradeoff": "预期权衡",
  "stop_condition": "停止条件"
}}
2) 停止：
{{"schema": "{SCHEMA}", "strategy_type": "stop", "reason": "为什么停止", "stop_condition": "已满足"}}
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
    mgr = ZCodeProfileManager(ROOT / "_work" / "p4r6_profiles")
    prof = mgr.prepare_for_run("P4R6_strategy", provider, key,
                              provider_display_name=provider.provider_id)
    app = QApplication.instance() or QApplication([])
    gw = GatewayAgent(CliResolver.resolve(settings.data))
    evidence = {"schema": "oda.p4r4.llm_strategy_request/1",
                "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "attempts": []}
    prompt_text = prompt()
    last_error = ""
    for attempt in range(1, 2):     # P4-R6：最多 1 次请求
        task_id = f"{args.task_prefix}_a{attempt}"
        task = gw.start_task(ROOT / "_work" / "p4r6_llm", "P4R6_Strategy",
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
