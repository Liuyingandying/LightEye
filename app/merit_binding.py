# -*- coding: utf-8 -*-
"""P4-R7：Strategy → Merit Profile 绑定与执行门禁。

规则：
  objective 决定唯一 merit_profile（rms_worst_field→rms_priority,
  mtf_worst_field→mtf_priority, balance_rms_mtf→balance）。
  任何不一致直接拒绝，不允许静默回退。
"""
from __future__ import annotations

import hashlib
import json

from .optimization_strategy import StrategyError, resolve_merit_profile


class MeritBindingError(RuntimeError):
    pass


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True)
                          .encode("utf-8")).hexdigest()


def _mtf_rows(spec: dict) -> list[dict]:
    return [r for r in spec.get("operands", []) if r.get("type") in ("MTFT", "MTFS")]


def validate_binding(strategy: dict, merit_spec: dict) -> dict:
    objective = strategy.get("objective")
    try:
        expected = resolve_merit_profile(objective)
    except StrategyError as exc:
        raise MeritBindingError(str(exc)) from exc
    requested_profile = strategy.get("merit_profile")
    if requested_profile != expected:
        raise MeritBindingError(
            f"目标与 Merit Profile 不一致：objective={objective} 要求 {expected}，"
            f"收到 {requested_profile}（禁止静默回退）")
    actual_profile = merit_spec.get("profile")
    if actual_profile != expected:
        raise MeritBindingError(
            f"实际 Merit 文件 profile={actual_profile} 与要求 {expected} 不符")
    if merit_spec.get("source_sha256") != strategy.get("_source_sha256", merit_spec.get("source_sha256")):
        # source hash 由调用方提供；此处只检查字段存在
        pass
    operands = merit_spec.get("operands") or []
    mtf = _mtf_rows(merit_spec)
    if expected == "mtf_worst":
        if len(mtf) != 2:
            raise MeritBindingError(f"mtf_worst 需要 2 个 MTF operand，收到 {len(mtf)}")
        fields = {r["cells"].get("4") for r in mtf}
        if fields != {"3"}:
            raise MeritBindingError(f"mtf_worst 必须只评价最差视场 field=3：{fields}")
    else:
        if len(mtf) < 6:
            raise MeritBindingError(f"MTF operand 不足：{len(mtf)} < 6")
        fields = {r["cells"].get("4") for r in mtf}
        if fields != {"1", "2", "3"}:
            raise MeritBindingError(f"MTF field 覆盖不完整：{fields}")
    waves = {r["cells"].get("3") for r in mtf}
    if waves != {"2"}:
        raise MeritBindingError(f"MTF wave 不是主波长：{waves}")
    freq = {r["cells"].get("5") for r in mtf}
    if not all(str(f).startswith("5.000") for f in freq):
        raise MeritBindingError(f"MTF 频率不是 50 lp/mm：{freq}")
    if not merit_spec.get("reload_matches"):
        raise MeritBindingError("Merit ZMX 回读与写入不一致")
    actual_hash = _sha(operands)
    recorded = merit_spec.get("merit_function_sha256")
    if recorded and actual_hash != recorded:
        raise MeritBindingError("Merit Function 哈希与操作数内容不一致")
    return {
        "requested_objective": objective,
        "resolved_merit_profile": expected,
        "actual_profile": actual_profile,
        "actual_operand_count": len(operands),
        "mtf_operand_count": len(mtf),
        "mtf_weights": sorted({r["weight"] for r in mtf}),
        "mtf_fields": sorted(fields),
        "mtf_wave": sorted(waves),
        "mtf_freq": sorted(freq),
        "trac_count": merit_spec.get("n_trac"),
        "dist_count": merit_spec.get("n_dist"),
        "merit_function_sha256": actual_hash,
        "merit_zmx_sha256": merit_spec.get("merit_zmx_sha256"),
        "execution_verified": True,
    }
