# -*- coding: utf-8 -*-
"""P4-R4 结构化 OptimizationStrategy schema 与校验。"""
from __future__ import annotations

SCHEMA = "oda.optimization_strategy/2"
ALLOWED_VARS = ("S1_R", "S2_R", "S3_R", "S4_R", "S5_R", "S6_R", "S6_T")
ALLOWED_OBJECTIVES = ("rms_worst_field", "balance_rms_mtf", "mtf_worst_field")
ALLOWED_PROFILES = ("mtf_priority", "mtf_worst", "balance", "rms_priority")
# P4-R7：objective 与 merit profile 的唯一映射（不允许静默降级）
OBJECTIVE_PROFILE = {
    "rms_worst_field": "rms_priority",
    "mtf_worst_field": "mtf_worst",
    "balance_rms_mtf": "balance",
}
REQUIRED = ("schema", "strategy_type", "objective", "merit_profile",
            "variable_set", "reason", "expected_tradeoff", "stop_condition")
FORBIDDEN_KEYS = ("command", "script", "path", "shell", "code", "acl")


class StrategyError(ValueError):
    pass


def validate_strategy(obj: dict) -> dict:
    if not isinstance(obj, dict):
        raise StrategyError("策略必须是 JSON 对象")
    bad = [k for k in obj if k in FORBIDDEN_KEYS]
    if bad:
        raise StrategyError(f"策略包含禁止字段：{bad}")
    if obj.get("schema") != SCHEMA:
        raise StrategyError(f"schema 必须是 {SCHEMA}")
    if obj.get("strategy_type") == "stop":
        for k in ("reason", "stop_condition"):
            if not isinstance(obj.get(k), str) or not obj[k].strip():
                raise StrategyError(f"stop 策略缺少 {k}")
        return {k: obj[k] for k in ("schema", "strategy_type", "reason",
                                     "stop_condition")}
    missing = [k for k in REQUIRED if k not in obj]
    if missing:
        raise StrategyError(f"缺少字段：{missing}")
    if obj["strategy_type"] != "local_optimization":
        raise StrategyError("strategy_type 仅支持 local_optimization 或 stop")
    if obj["objective"] not in ALLOWED_OBJECTIVES:
        raise StrategyError(f"objective 必须是 {ALLOWED_OBJECTIVES}")
    if obj["merit_profile"] not in ALLOWED_PROFILES:
        raise StrategyError(f"merit_profile 必须是 {ALLOWED_PROFILES}")
    expected = OBJECTIVE_PROFILE[obj["objective"]]
    if obj["merit_profile"] != expected:
        raise StrategyError(
            f"目标与 Merit Profile 不一致：objective={obj['objective']} "
            f"要求 {expected}，收到 {obj['merit_profile']}")
    vs = obj["variable_set"]
    if not isinstance(vs, list) or not vs:
        raise StrategyError("variable_set 必须是非空数组")
    badv = [v for v in vs if v not in ALLOWED_VARS]
    if badv:
        raise StrategyError(f"变量不在白名单：{badv}")
    if len(set(vs)) != len(vs):
        raise StrategyError("variable_set 不能重复")
    for key in ("reason", "expected_tradeoff", "stop_condition"):
        if not isinstance(obj[key], str) or not obj[key].strip():
            raise StrategyError(f"{key} 必须是非空字符串")
        if len(obj[key]) > 1000:
            raise StrategyError(f"{key} 过长（>1000）")
    return {k: obj[k] for k in REQUIRED}


def resolve_merit_profile(objective: str) -> str:
    if objective not in OBJECTIVE_PROFILE:
        raise StrategyError(f"未知优化目标：{objective}")
    return OBJECTIVE_PROFILE[objective]


def offline_strategy(objective="rms_worst_field") -> dict:
    """无 LLM 闭环使用的固定策略（明确标注来源）。"""
    return validate_strategy({
        "schema": SCHEMA, "strategy_type": "local_optimization",
        "objective": objective,
        "merit_profile": resolve_merit_profile(objective),
        "variable_set": list(ALLOWED_VARS),
        "reason": "非 LLM 控制实验：使用经 P4-R1 验证的曲率+后截距变量集",
        "expected_tradeoff": "RMS 可能改善而 MTF/畸变变化；以独立评价为准",
        "stop_condition": "无有效增益或预算耗尽",
    })
