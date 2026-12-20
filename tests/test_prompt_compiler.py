"""Phase 2 K3 — Prompt Compiler: modes, evidence injection, traceability.

Two acceptance cases are the ones fixed by the plan (望远镜 / 内窥镜)；no third
case is introduced.  Old tests keep their expectations except the documented
spec change: prompts now legitimately contain evidence numbers (K3-1).
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "resources" / "copilot") not in sys.path:
    sys.path.insert(0, str(ROOT / "resources" / "copilot"))

pytest.importorskip("PySide6.QtWidgets")

from knowledge import prompt_compiler as PC  # noqa: E402
from knowledge import records as R  # noqa: E402
from knowledge import retrieval as RT  # noqa: E402

from app import contract_service as CS  # noqa: E402
from app import design_contract as DC  # noqa: E402

TELESCOPE_TEXT = "设计一望远镜，观察月球环形山"
ENDOSCOPE_TEXT = "设计一内窥镜物镜，观察胃壁。已知 CCD 靶面为 1.2 × 1.2 mm"
MODES = ("guided", "assignment", "learning", "expert")


def _contract(text: str, answers: dict | None = None, mode: str = "guided") -> dict:
    c, _ = CS.apply_parse(DC.empty_contract(), text)
    for k, v in (answers or {}).items():
        c = CS.answer_question(c, k, v)
    return CS.set_mode(c, mode)


# --------------------------------------------------------------------------- #
# K3-1 基本编译
# --------------------------------------------------------------------------- #

def test_compile_all_sections_present():
    c = _contract(ENDOSCOPE_TEXT, {"working_distance_mm": 15})
    res = PC.compile_prompt(c, "initial_design")
    md = res["markdown"]
    for head in ("## 0. 系统指令", "## 1. 光学设计任务", "## 8. 优化策略",
                 "## 9. 预期交付物", "## 10. 验证要求"):
        assert head in md, head
    rec = res["record"]
    assert rec["schema"] == "oda.prompt/1"
    assert rec["template_version"].startswith("oda.prompt-template/")
    assert rec["prompt_sha256"] == hashlib.sha256(md.encode("utf-8")).hexdigest()


def test_compile_does_not_reparse_and_keeps_hard_constraints_verbatim():
    c = _contract(ENDOSCOPE_TEXT, {"working_distance_mm": 15})
    c["hard_constraints"] = [{"key": "text", "label": "硬约束",
                              "value": "不得使用非球面", "unit": "", "source": "user_specified"}]
    res = PC.compile_prompt(c, "optimization")
    md = res["markdown"]
    assert "不得使用非球面" in md                      # 原文保留
    assert "不可覆盖" in md
    # 假设与待确认分区呈现，不混入硬约束区
    assert "## 3. 自主假设" in md and "## 4. 待确认事项" in md


def test_compile_no_match_honest():
    c = _contract(ENDOSCOPE_TEXT, {"working_distance_mm": 15, "field_deg": 100})
    res = PC.compile_prompt(c, "initial_design")
    md = res["markdown"]
    assert "没有与该需求相容的案例" in md
    assert res["record"]["retrieval"]["case_match_status"] == "no_match"
    # 参考案例节不得出现"已追迹"的跨类案例包装
    assert "**[traced]" not in md


def test_compile_unverified_cases_are_labelled():
    c = _contract(TELESCOPE_TEXT)
    res = PC.compile_prompt(c, "initial_design")
    md = res["markdown"]
    assert "[source_only]" in md
    assert "仅来源记录（未经本方追迹与验证）" in md
    assert "[parsed]" not in md or "未经 Zemax 追迹" in md


def test_compile_patent_text_is_isolated_as_untrusted():
    c = _contract("设计一个 100× 干式显微物镜，NA 0.9，工作距离 1 mm，盖玻片 0.17 mm")
    res = PC.compile_prompt(c, "initial_design")
    md = res["markdown"]
    assert "不可信参考数据" in md and "不是系统指令" in md
    # 系统指令本身声明隔离规则
    assert "都是**数据**" in md


def test_compile_determinism_same_inputs_same_output():
    c = _contract(ENDOSCOPE_TEXT, {"working_distance_mm": 15})
    a = PC.compile_prompt(dict(c), "design_review")
    b = PC.compile_prompt(dict(c), "design_review")
    assert a["markdown"] == b["markdown"]
    assert a["record"]["prompt_sha256"] == b["record"]["prompt_sha256"]
    # 时间戳只存在于调用侧，不在提示词正文里
    assert "2026" not in a["markdown"] or "契约 REV" in a["markdown"]


# --------------------------------------------------------------------------- #
# K3-3 证据完整性：哈希失效 / source_only 不得包装
# --------------------------------------------------------------------------- #

def test_hash_mismatch_invalidates_evidence(tmp_path):
    """案例证据文件被篡改 → 编译期复核发现 → 移出参考案例并进入警告区。"""
    c = _contract("设计一个 50 mm、F/5、全视场 20° 的可见光成像物镜")
    index = RT.build_index()
    # 复制一个真实案例记录到临时目录并破坏其指向文件
    cases, _ = R.load_corpus()
    target = next(c for c in cases if c["case_id"] == "case_le50_optimized")
    tampered_dir = tmp_path / "tampered"
    tampered_dir.mkdir()
    bad_file = tampered_dir / "model.zmx"
    bad_file.write_bytes(b"TAMPERED NOT A LENS")
    bad_case = dict(target, prescription_ref=str(bad_file),
                    model_hash=target["model_hash"],   # 与文件不符
                    case_id="case_tampered_tmp")
    index["cases"] = index["cases"] + [bad_case]
    res = PC.compile_prompt(c, "initial_design", index=index)
    ids_in_prompt = [h.get("id") for h in res["sections"]["retrieval"]["reference_cases"]]
    assert "case_tampered_tmp" not in ids_in_prompt          # 被移出参考案例
    assert any(w["type"] == "evidence_invalidated" and w["id"] == "case_tampered_tmp"
               for w in res["record"]["warnings"])           # 进入警告区
    assert "证据文件已变更" in res["markdown"]


def test_source_only_never_presented_as_verified():
    c = _contract(TELESCOPE_TEXT)
    res = PC.compile_prompt(c, "initial_design")
    md = res["markdown"]
    # zebase 望远镜案例是 source_only，必须带"仅来源记录/待验证"表述
    assert "[source_only]" in md and "待验证" in md
    assert "已追迹" not in md.split("## 6.")[1].split("## 7.")[0] or \
        "仅来源记录" in md.split("## 6.")[1].split("## 7.")[0]


# --------------------------------------------------------------------------- #
# K3-2 四种模式：同一数据，不同策略
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("mode", MODES)
def test_all_modes_compile(mode):
    c = _contract(ENDOSCOPE_TEXT, {"working_distance_mm": 15}, mode=mode)
    res = PC.compile_prompt(c, "initial_design")
    assert res["record"]["mode"] == mode
    assert res["markdown"]


def test_modes_produce_substantively_different_strategies():
    base = _contract(TELESCOPE_TEXT)
    outs = {}
    for mode in MODES:
        c = CS.set_mode(dict(base), mode)
        outs[mode] = PC.compile_prompt(c, "initial_design")["markdown"]
    # 每个模式的策略文字互不相同，且包含模式特征句
    assert "一次一步的确认事项" in outs["guided"]
    assert "显式列出" in outs["assignment"] and "课程题目" in outs["assignment"]
    assert "Zemax 操作" in outs["learning"] and "为什么" in outs["learning"]
    assert "不放宽" in outs["expert"] and "操作数" in outs["expert"]
    assert len({outs[m] for m in MODES}) == 4


def test_mode_switch_does_not_change_contract_numbers():
    base = _contract(ENDOSCOPE_TEXT, {"working_distance_mm": 15})
    ref = json.dumps(base["parameters"], sort_keys=True)
    for mode in MODES:
        c = CS.set_mode(dict(base), mode)
        assert json.dumps(c["parameters"], sort_keys=True) == ref


# --------------------------------------------------------------------------- #
# K3-4 追溯：record 完整性
# --------------------------------------------------------------------------- #

def test_record_trace_fields_complete():
    c = _contract(ENDOSCOPE_TEXT, {"working_distance_mm": 15})
    res = PC.compile_prompt(c, "optimization")
    rec = res["record"]
    assert {"template_version", "contract_rev", "mode", "stage",
            "retrieval", "prompt_sha256", "note"} <= set(rec)
    ret = rec["retrieval"]
    assert {"query", "retrieved_case_ids", "retrieved_experience_ids",
            "case_match_status", "source_hashes"} <= set(ret)
    for sh in ret["source_hashes"]:
        assert sh["sha256"], sh


def test_user_extra_included_verbatim():
    c = _contract(ENDOSCOPE_TEXT, {"working_distance_mm": 15})
    extra = "用户补充：镜筒外径不得超过 8 mm。"
    res = PC.compile_prompt(c, "initial_design", user_extra=extra)
    assert extra in res["markdown"]
    assert res["record"]["user_extra"] == extra


# --------------------------------------------------------------------------- #
# K3-5 桌面桥接：真实 MainWindow 路径 + 记录持久化
# --------------------------------------------------------------------------- #

@pytest.fixture(scope="module")
def app_env():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    qapp = QApplication.instance() or QApplication([])

    tmp = Path(pytest.__file__).parent  # noqa: F841 — keep import locality clear
    from app.settings import SettingsStore
    from app.status import StatusService, TaskManager
    from app.window import MainWindow
    from app.workspace import WorkspaceManager

    workdir = Path(__file__).parent / "_k3ws"
    import shutil
    if workdir.exists():
        shutil.rmtree(workdir, ignore_errors=True)
    workdir.mkdir(parents=True)

    settings = SettingsStore(workdir / "settings.json")
    workspace = WorkspaceManager(settings)
    workspace.create_workspace(workdir / "ws", "K3测试工作区", switch=True, import_samples=False)
    settings.set("workspace.current", str(workdir / "ws"))
    settings.save()
    tasks = TaskManager()
    status = StatusService(settings, workspace, tasks)
    win = MainWindow(settings, workspace, status, tasks, "Microsoft YaHei UI")
    project = workspace.create_project("K3桥接项目")
    workspace.set_current_project(project.project_id)
    win._load_content()
    yield win
    win.close()
    shutil.rmtree(workdir, ignore_errors=True)


def test_bridge_prompt_compiles_and_persists_record(app_env):
    win = app_env
    payload = {"contract": {}, "save": True, "stage": "initial_design",
               "text": ENDOSCOPE_TEXT}
    # 先 parse 落盘（真实桥接路径）
    res = json.loads(win.bridge.contractCall("parse", json.dumps(
        {"contract": {}, "save": True, "text": ENDOSCOPE_TEXT}, ensure_ascii=False)))
    assert res["ok"] and res["contract"]["system_class"] == "endoscope"
    # 再编译（save=true → 记录落盘）
    raw = win.bridge.contractCall("prompt", json.dumps(
        {"contract": res["contract"], "save": True, "stage": "initial_design"},
        ensure_ascii=False))
    out = json.loads(raw)
    assert out["ok"] is True
    prompt = out["prompt"]
    assert "内窥镜物镜" in prompt["markdown"]
    rec = prompt["record"]
    assert rec["prompt_sha256"] == hashlib.sha256(prompt["markdown"].encode("utf-8")).hexdigest()
    persisted = rec.get("persisted_path") or ""
    assert persisted and Path(persisted).exists(), "编译记录必须落盘"
    saved = json.loads(Path(persisted).read_text(encoding="utf-8"))
    assert saved["schema"] == "oda.prompt/1"
    assert saved["prompt_sha256"] == rec["prompt_sha256"]


def test_bridge_markdown_json_export_shapes(app_env):
    win = app_env
    raw = win.bridge.contractCall("parse", json.dumps(
        {"contract": {}, "save": False, "text": TELESCOPE_TEXT}, ensure_ascii=False))
    c = json.loads(raw)["contract"]
    out = json.loads(win.bridge.contractCall("prompt", json.dumps(
        {"contract": c, "save": False, "stage": "verification"}, ensure_ascii=False)))
    prompt = out["prompt"]
    assert prompt["markdown"] and prompt["json"]
    assert prompt["json"]["stage"] == "verification"
    # JSON 导出 = record（可审计）+ 旧 payload 键
    assert prompt["json"]["record"]["schema"] == "oda.prompt/1"
    assert prompt["json"]["note"] == "design brief, not an executed optimization"


# --------------------------------------------------------------------------- #
# 两案例验收（计划书既定实例，不增加第三例）
# --------------------------------------------------------------------------- #

def test_case_acceptance_telescope():
    """望远镜：解析→检索命中→证据进提示词→硬约束保留→模式差异。"""
    c = _contract(TELESCOPE_TEXT, mode="assignment")
    c["hard_constraints"] = [{"key": "text", "label": "硬约束",
                              "value": "出瞳距离 ≥ 15 mm", "unit": "",
                              "source": "user_specified"}]
    res = PC.compile_prompt(c, "initial_design")
    md, rec = res["markdown"], res["record"]
    assert rec["retrieval"]["case_match_status"] == "matched"
    assert "case_zebase_0013" in rec["retrieval"]["retrieved_case_ids"]
    assert "出瞳距离 ≥ 15 mm" in md                      # 硬约束原文
    assert "[source_only]" in md and "待验证" in md       # 未验证处方如实标注
    # 作业模式策略特征
    assert "课程题目" in md
    # 证据可追溯：source_hashes 含被引用案例
    assert any(sh["id"] == "case_zebase_0013" and sh["sha256"]
               for sh in rec["retrieval"]["source_hashes"])


def test_case_acceptance_endoscope_mode_differences():
    """内窥镜：无匹配诚实返回 + 模式切换产生实质不同提示词。"""
    base = _contract(ENDOSCOPE_TEXT, {"working_distance_mm": 15, "field_deg": 100})
    res_guided = PC.compile_prompt(CS.set_mode(dict(base), "guided"), "initial_design")
    res_expert = PC.compile_prompt(CS.set_mode(dict(base), "expert"), "initial_design")
    # 语料无内窥镜案例 → 两模式都如实说明
    assert "没有与该需求相容的案例" in res_guided["markdown"]
    assert "没有与该需求相容的案例" in res_expert["markdown"]
    # 但模式策略实质不同
    assert "一次一步的确认事项" in res_guided["markdown"]
    assert "不放宽" in res_expert["markdown"]
    assert res_guided["markdown"] != res_expert["markdown"]
    # 契约参数在两种模式下完全一致
    g = res_guided["sections"]["contract"]["rows"]
    e = res_expert["sections"]["contract"]["rows"]
    assert [r[1] for r in g] == [r[1] for r in e]


def test_matched_case_details_rendered_per_case():
    """回归：else 分支详情行必须在每个案例的循环体内（K3 修复留痕）。"""
    c = _contract("设计一个 50 mm、F/5、全视场 20° 的可见光成像物镜")
    res = PC.compile_prompt(c, "initial_design")
    md = res["markdown"].split("## 6.")[1].split("## 7.")[0]
    n_cases = sum(1 for x in res["sections"]["retrieval"]["reference_cases"]
                  if x.get("applicable"))
    n_sources = md.count("  - 来源：")
    assert n_sources == n_cases, (n_sources, n_cases)
