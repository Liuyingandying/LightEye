# -*- coding: utf-8 -*-
"""K1 asset inventory — read-only scan of real optical knowledge/model assets.

Produces:
  docs/evidence/phase2_asset_inventory.json   machine index (sha256 for models)
  stdout human summary (piped into the curated evidence doc)

Boundaries (hard):
  * READ-ONLY — never writes outside docs/evidence/, never touches scanned files;
  * ``third_party/`` (HappyLens H0) is EXCLUDED entirely — not hashed, not listed,
    only recorded as an exclusion (independent task, Phase 2 boundary #1);
  * desktop_app dist/build/.git and caches are skipped.

Dedup checks included:
  * in-repo knowledge/kb vs external optical_design_copilot mirror (byte compare);
  * rule/aberration/source id uniqueness inside each kb;
  * duplicate model files across locations (equal sha256).

Usage (from desktop_app/):
  python tools/knowledge_inventory.py [--out docs/evidence/phase2_asset_inventory.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from app import config
COURSE = config.COURSE_ROOT
EXCLUDED_ROOTS = ("third_party",)      # HappyLens H0 — do not scan
MODEL_EXTS = {".zmx", ".ZDA", ".zda"}
SCAN_EXTS = {".zmx", ".zda", ".ZDA", ".json", ".yaml", ".yml", ".txt", ".md"}
SCAN_NAME_HINTS = ("metrics", "analyses", "osd", "prescription", "project",
                   "requirement", "review", "diagnosis", "prompt", "before", "after")
MAX_DEPTH = {"default": 5, str(COURSE / "microscope_100x"): 4}
SKIP_DIRS = {"__pycache__", ".git", "node_modules", "build", "dist", "_internal",
             ".pytest_cache", "Cache", "logs", "logs_old"}
MAX_FILE_BYTES = 40_000_000          # skip monsters; models are KB-scale


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def is_relevant(path: Path) -> bool:
    if path.suffix in MODEL_EXTS:
        return True
    if path.suffix not in SCAN_EXTS:
        return False
    stem = path.stem.lower()
    return any(h in stem for h in SCAN_NAME_HINTS)


def walk(root: Path, limit: int, include_all: bool = False) -> list[Path]:
    out = []
    root_str = str(root)
    base_depth = root_str.count(os.sep)
    if not root.exists():
        return out
    for cur, dirs, files in os.walk(root):
        cur_path = Path(cur)
        depth = str(cur_path).count(os.sep) - base_depth
        dirs[:] = [d for d in sorted(dirs)
                   if d not in SKIP_DIRS
                   and d not in EXCLUDED_ROOTS
                   and not d.startswith(("analyze_output",))]
        if depth >= limit:
            dirs[:] = []
        for name in sorted(files):
            p = cur_path / name
            if EXCLUDED_ROOTS and any(x in p.parts for x in EXCLUDED_ROOTS):
                continue
            if p.stat().st_size > MAX_FILE_BYTES:
                continue
            if include_all or is_relevant(p):
                out.append(p)
    return out


def summarize_json(path: Path) -> dict:
    """Pull the optics-relevant summary out of a metrics/analyses/project JSON."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    if isinstance(data, dict):
        fo = data.get("first_order") or {}
        for k in ("efl", "working_fno", "n_surfaces", "n_elements",
                  "spot_worst_rms_um", "max_distortion_pct", "total_track_mm"):
            if data.get(k) is not None:
                out[k] = data[k]
        if fo:
            out["first_order"] = {k: fo.get(k) for k in ("efl", "working_fno") if fo.get(k) is not None}
        if data.get("system_class") or data.get("name") == "workspace":
            out["meta_kind"] = "project/workspace meta"
    return out


def scan_roots() -> dict[str, dict]:
    return {
        "repo_knowledge": {
            "root": REPO / "resources" / "copilot" / "knowledge",
            "limit": 4, "kind": "reference_kb", "include_all": True,
            "note": "仓库内唯一真相源（Phase 1 修复后）",
        },
        "mirror_knowledge": {
            "root": COURSE / "optical_design_copilot" / "knowledge",
            "limit": 4, "kind": "reference_kb_mirror", "include_all": True,
            "note": "外部镜像，仅用于去重对照（build.py 已不再回灌）",
        },
        "copilot_data_projects": {
            "root": COURSE / "optical_design_copilot" / "data" / "projects",
            "limit": 5, "kind": "model_versions", "note": "真实采集版本（baseline/optimized/stage5）",
        },
        "user_workspace_default": {
            "root": config.DEFAULT_WORKSPACE,
            "limit": 6, "kind": "model_versions", "note": "用户工作区真实版本（只读扫描）",
        },
        "course_microscope_100x": {
            "root": COURSE / "microscope_100x",
            "limit": MAX_DEPTH[str(COURSE / "microscope_100x")], "kind": "course_project",
            "note": "课程复现项目：处方/分析/报告/专利处方/zebase",
        },
        "repo_sample_data": {
            "root": REPO / "resources" / "sample_data",
            "limit": 5, "kind": "model_versions", "note": "安装包示例工程",
        },
        "phase1_dev_shim_ws": {
            "root": REPO / "_work" / "dev_shim_ws",
            "limit": 3, "kind": "requirement_records", "note": "Phase 1 两案例契约记录（8 路验收）",
        },
    }


def dedup_report(inventory: dict) -> dict:
    report: dict = {"knowledge_mirror": {}, "id_uniqueness": {}, "duplicate_models": []}

    # 1) mirror comparison: in-repo kb vs external mirror
    repo_kb = inventory["roots"]["repo_knowledge"]["files"]
    mir_kb = inventory["roots"]["mirror_knowledge"]["files"]
    repo_by_rel = {f["rel"]: f["sha256"] for f in repo_kb}
    mir_by_rel = {f["rel"]: f["sha256"] for f in mir_kb}
    same, diff, only_repo, only_mirror = [], [], [], []
    for rel, h in repo_by_rel.items():
        if rel in mir_by_rel:
            (same if mir_by_rel[rel] == h else diff).append(rel)
        else:
            only_repo.append(rel)
    only_mirror = sorted(set(mir_by_rel) - set(repo_by_rel))
    report["knowledge_mirror"] = {
        "authoritative": "desktop_app/resources/copilot/knowledge（Phase 1 起仓库内为唯一真相源）",
        "identical": len(same), "differs": diff, "only_in_repo": only_repo,
        "only_in_mirror": only_mirror[:20],
    }

    # 2) id uniqueness inside each kb yaml
    try:
        sys.path.insert(0, str(REPO / "resources" / "copilot"))
        from knowledge import kb as KB
        rules = list(KB.load_rules())
        ids = [r["id"] for r in rules]
        report["id_uniqueness"]["rules"] = {
            "n": len(ids), "unique": len(set(ids)) == len(ids),
            "duplicates": sorted({i for i in ids if ids.count(i) > 1}),
        }
        ab = list(KB.load_aberrations())
        ids_ab = [x.get("id") or x.get("key") for x in ab]
        report["id_uniqueness"]["aberrations"] = {
            "n": len(ids_ab), "unique": len(set(ids_ab)) == len(ids_ab),
            "duplicates": sorted({i for i in ids_ab if i and ids_ab.count(i) > 1}),
        }
        try:
            src_doc = KB._load_yaml("sources.yaml")
            items = src_doc.get("sources", [])
            ids_s = [x.get("id") or x.get("key") for x in items]
            report["id_uniqueness"]["sources"] = {
                "n": len(ids_s), "unique": len(set(ids_s)) == len(ids_s),
                "duplicates": sorted({i for i in ids_s if i and ids_s.count(i) > 1}),
            }
        except Exception as exc:  # noqa: BLE001
            report["id_uniqueness"]["sources"] = {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001 — dedup must fail honestly
        report["id_uniqueness"]["error"] = str(exc)

    # 3) duplicate model files across locations (equal sha256, different paths)
    by_hash: dict[str, list[str]] = {}
    for root_key, root_info in inventory["roots"].items():
        for f in root_info["files"]:
            if f["ext"] in ("zmx", "ZDA", "zda") and f.get("sha256"):
                by_hash.setdefault(f["sha256"], []).append(f["path"])
    report["duplicate_models"] = [
        {"sha256": h[:16] + "…", "copies": paths} for h, paths in by_hash.items() if len(paths) > 1]
    return report


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(REPO / "docs" / "evidence" / "phase2_asset_inventory.json"))
    args = ap.parse_args()

    inventory = {
        "schema": "oda.knowledge.inventory/1",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "mode": "read-only; sha256 for model files; third_party excluded (HappyLens H0 boundary)",
        "excluded": [{"root": str(COURSE / "third_party"),
                      "reason": "HappyLens H0 独立任务（Phase 2 边界 #1）—— 不扫描、不哈希、不登记内容"}],
        "roots": {},
    }
    for key, info in scan_roots().items():
        root: Path = info["root"]
        files = []
        for p in walk(root, info["limit"], include_all=info.get("include_all", False)):
            entry = {
                "path": str(p),
                "rel": str(p.relative_to(root)) if p.is_relative_to(root) else p.name,
                "ext": p.suffix.lstrip("."),
                "bytes": p.stat().st_size,
            }
            if p.suffix.lstrip(".").lower() in ("zmx", "zda") or info.get("include_all"):
                entry["sha256"] = sha256(p)
            if p.suffix == ".json" and p.name in ("metrics.json", "project.json", "workspace.json"):
                entry["summary"] = summarize_json(p)
            files.append(entry)
        inventory["roots"][key] = {
            "root": str(root), "kind": info["kind"], "note": info["note"],
            "n_files": len(files), "files": files,
        }

    inventory["dedup"] = dedup_report(inventory)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(inventory, ensure_ascii=False, indent=1), encoding="utf-8")

    # human summary
    print(f"inventory -> {out}")
    for key, info in inventory["roots"].items():
        models = sum(1 for f in info["files"] if f["ext"].lower() in ("zmx", "zda"))
        print(f"[{key}] {info['n_files']} files ({models} models) — {info['root']}")
    d = inventory["dedup"]
    km = d["knowledge_mirror"]
    print(f"mirror: identical={km['identical']} differs={len(km['differs'])} "
          f"only_repo={len(km['only_in_repo'])} only_mirror={len(km['only_in_mirror'])}")
    print("id uniqueness:", {k: v.get("n") for k, v in d["id_uniqueness"].items()
                             if isinstance(v, dict)})
    print(f"duplicate model files: {len(d['duplicate_models'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
