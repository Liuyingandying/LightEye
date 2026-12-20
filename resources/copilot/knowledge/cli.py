# -*- coding: utf-8 -*-
"""Command line entry point for the knowledge layer.

    python -m knowledge.cli review   <project_id> [version_id]
    python -m knowledge.cli diagnose <project_id> [version_id]
    python -m knowledge.cli prompt   <project_id> [version_id] [--round N]
    python -m knowledge.cli requirements "<text>"
    python -m knowledge.cli full     <project_id> [version_id]

Every command writes its JSON result next to the version data
(``review.json`` / ``diagnosis.json`` / ``prompt.json``) so the workbench and
the MCP server can pick it up, and prints a readable Chinese rendering.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import pipeline
from knowledge import review as R
from knowledge import diagnose as D
from knowledge import promptgen as P
from knowledge import requirements as Q


def _load(pid, vid):
    rec = pipeline.load_version(pid, vid)
    return rec["osd"], rec["analyses"], rec["metrics"], rec


def _write(rec, name, obj):
    path = os.path.join(rec["dir"], name)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=1, ensure_ascii=False, default=str)
    return path


def cmd_review(a):
    osd, ana, met, rec = _load(a.project_id, a.version_id)
    rv = R.review(osd, ana, met)
    p = _write(rec, "review.json", rv)
    print(R.format_text(rv))
    print(f"\nJSON -> {p}")
    return 0 if rv["overall"]["verdict"] != "不通过" else 1


def cmd_diagnose(a):
    osd, ana, met, rec = _load(a.project_id, a.version_id)
    dg = D.diagnose(osd, ana, met)
    p = _write(rec, "diagnosis.json", dg)
    print(D.format_text(dg))
    print(f"\nJSON -> {p}")
    return 0


def cmd_prompt(a):
    osd, ana, met, rec = _load(a.project_id, a.version_id)
    rv = R.review(osd, ana, met)
    dg = D.diagnose(osd, ana, met)
    pr = P.next_round_prompt(osd, ana, met, rv, dg, round_no=a.round)
    p = _write(rec, "prompt.json", pr)
    print(pr["prompt_markdown"])
    print(f"\nJSON -> {p}")
    return 0


def cmd_requirements(a):
    spec = Q.parse_requirements(a.text)
    print(Q.design_prompt(spec))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(spec, fh, indent=1, ensure_ascii=False)
        print(f"\nJSON -> {a.json}")
    return 0


def cmd_full(a):
    osd, ana, met, rec = _load(a.project_id, a.version_id)
    rv = R.review(osd, ana, met)
    dg = D.diagnose(osd, ana, met)
    pr = P.next_round_prompt(osd, ana, met, rv, dg, round_no=a.round)
    _write(rec, "review.json", rv)
    _write(rec, "diagnosis.json", dg)
    _write(rec, "prompt.json", pr)
    print(R.format_text(rv))
    print()
    print(D.format_text(dg))
    print()
    print("#" * 72)
    print(pr["prompt_markdown"])
    print(f"\n全部 JSON 已写入 {rec['dir']}")
    return 0


def cmd_kb(a):
    """Knowledge-base self-check: rule count, implementation status, sources."""
    from knowledge import kb as KB
    from knowledge.checks import verify_sources

    st = KB.stats()
    print("=" * 72)
    print("知识库自检")
    print("=" * 72)
    print(f"  规则总数        {st['n_rules']}")
    print(f"  已实现检查      {st['n_implemented']}")
    print(f"  像差条目        {st['n_aberrations']}")
    print(f"  按类别          {json.dumps(st['by_category'], ensure_ascii=False)}")
    print(f"  按来源类型      {json.dumps(st['by_source_kind'], ensure_ascii=False)}")
    v = verify_sources()
    print(f"  书目条目        {v['n_sources']}")
    print(f"  来源引用可解析  {'是' if v['ok'] else '否'}")
    if not v["ok"]:
        print("\n无法解析的来源引用：")
        for u in v["unresolved"]:
            print(f"  - {u}")
    print("\n" + "-" * 72)
    print("规则清单")
    print("-" * 72)
    for r in KB.load_rules():
        flag = "OK" if r["implemented"] else "!!"
        print(f"  [{flag}] {r['id']:<18} {r['severity']:<8} {r['source']['kind']:<10} {r['title']}")
    return 0 if v["ok"] else 1


def cmd_projects(a):
    """List projects and their versions, newest first."""
    from core.pipeline import PROJECTS_DIR
    root = PROJECTS_DIR
    print("=" * 72)
    print("项目与版本")
    print("=" * 72)
    if not os.path.isdir(root):
        print(f"  （尚无项目目录 {root}）")
        return 0
    for pid in sorted(os.listdir(root)):
        pj = os.path.join(root, pid, "project.json")
        if not os.path.exists(pj):
            continue
        with open(pj, "r", encoding="utf-8") as fh:
            proj = json.load(fh)
        print(f"\n{pid}   （latest = {proj.get('latest')}）")
        for v in proj.get("versions", []):
            mark = "*" if v["version_id"] == proj.get("latest") else " "
            print(f"  {mark} {v['version_id']:<32} "
                  f"spot={v.get('spot_worst_rms_um')} um  "
                  f"MTF@mid={v.get('mtf_mid_worst_T')}  "
                  f"astig={v.get('max_astigmatism_mm')} mm")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="knowledge", description="光学设计知识层 CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    for name, fn, help_ in [
        ("review", cmd_review, "设计审查"),
        ("diagnose", cmd_diagnose, "像差诊断"),
        ("prompt", cmd_prompt, "生成下一轮优化提示词"),
        ("full", cmd_full, "审查 + 诊断 + 提示词"),
    ]:
        s = sub.add_parser(name, help=help_)
        s.add_argument("project_id")
        s.add_argument("version_id", nargs="?",
                       help="可省略（默认 latest）；也接受唯一前缀，如 stage5")
        if name in ("prompt", "full"):
            s.add_argument("--round", type=int, default=1)
        s.set_defaults(func=fn)

    s = sub.add_parser("requirements", help="解析自然语言需求并生成设计提示词")
    s.add_argument("text")
    s.add_argument("--json", default=None)
    s.set_defaults(func=cmd_requirements)

    s = sub.add_parser("kb", help="知识库自检（规则数 / 实现状态 / 来源可解析性）")
    s.set_defaults(func=cmd_kb)

    s = sub.add_parser("projects", help="列出项目与版本")
    s.set_defaults(func=cmd_projects)

    a = p.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
