# -*- coding: utf-8 -*-
"""Knowledge record models (``oda.knowledge/1``).

Implements the plan's two knowledge objects with the honesty contract:

* **KnowledgeCase** (优秀处方库): case_id, system_class, optical_conditions,
  prescription_ref, source_uri, rights, validation, model_hash, plus a
  verification ladder ``source_only < parsed < traced < engineering_reviewed``.
  Only ``traced``+ records may enter default recommendation (plan §6.1).
* **ExperienceRecord** (优化/失败经验库): baseline_model_hash, problem, evidence,
  change, outcome_metrics, tradeoffs, conditions, failed_reason, evidence_level
  ∈ {measured, documented, inferred} (plan §6.2 / §9.5).

Honesty rules enforced here (not by convention):
* ``prescription_ref`` must point at an existing file;
* ``model_hash`` must equal the actual file's SHA256 when provided — a record
  whose hash does not match its file is rejected, not silently accepted;
* ``source_ref`` must resolve to a ``sources.yaml`` entry when given;
* a single observation never becomes a universal law — ``conditions`` is
  mandatory and ``scope_note`` keeps the applicability explicit.

No database: records are JSON files (``kb/cases/*.json`` / ``kb/experiences/*.json``),
indexed by :mod:`knowledge.retrieval`.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

SCHEMA = "oda.knowledge/1"

VERIFICATION_LADDER = ("source_only", "parsed", "traced", "engineering_reviewed")
VERIFICATION_CN = {
    "source_only": "仅来源记录", "parsed": "已解析",
    "traced": "已追迹", "engineering_reviewed": "已工程审查",
}
EVIDENCE_LEVELS = ("measured", "documented", "inferred")
EVIDENCE_CN = {"measured": "实测", "documented": "文献/文档", "inferred": "推断"}

_CASE_REQUIRED = ("case_id", "system_class", "optical_conditions",
                  "prescription_ref", "source_uri", "rights", "validation",
                  "verification", "model_hash", "created_at")
_EXP_REQUIRED = ("experience_id", "baseline_model_hash", "problem", "evidence",
                 "change", "outcome_metrics", "tradeoffs", "conditions",
                 "failed_reason", "evidence_level", "created_at")

_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_\-]{2,63}$")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_source_index(kb_dir: Path | None = None) -> dict[str, dict]:
    """{source_id: entry} from sources.yaml (for provenance resolution)."""
    kb_dir = kb_dir or Path(__file__).resolve().parent / "kb"
    try:
        import yaml  # type: ignore
    except ImportError:
        yaml = None
    path = kb_dir / "sources.yaml"
    if yaml is not None:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    else:  # PyYAML ships with the copilot env; keep a clear failure otherwise
        raise RuntimeError("PyYAML 不可用，无法解析 sources.yaml")
    return {s["id"]: s for s in doc.get("sources", [])}


def new_case(*, case_id: str, system_class: str, optical_conditions: dict,
             prescription_ref: str | Path, source_uri: str, rights: str,
             validation: str, verification: str, created_at: str,
             model_hash: str | None = None, title: str = "",
             source_ref: str = "", scope_note: str = "",
             notes: str = "", evidence_refs: list[str] | None = None) -> dict:
    """Build + validate a KnowledgeCase.  Raises ValueError on any honesty violation."""
    rec = {
        "schema": SCHEMA, "kind": "case",
        "case_id": str(case_id), "title": str(title or case_id),
        "system_class": str(system_class),
        "optical_conditions": dict(optical_conditions or {}),
        "prescription_ref": str(prescription_ref),
        "source_uri": str(source_uri),
        "rights": str(rights),
        "validation": str(validation),
        "verification": str(verification),
        "model_hash": str(model_hash or ""),
        "source_ref": str(source_ref),
        "scope_note": str(scope_note),
        "notes": str(notes),
        "evidence_refs": [str(x) for x in (evidence_refs or [])],
        "created_at": str(created_at),
    }
    validate_case(rec)
    return rec


def validate_case(rec: dict) -> dict:
    if rec.get("kind") != "case":
        raise ValueError("kind 必须为 case")
    for key in _CASE_REQUIRED:
        if key == "model_hash":
            continue
        if key == "validation" and rec.get("verification") == "source_only":
            continue  # 仅来源记录尚无本方验收依据
        if not str(rec.get(key) or "").strip():
            raise ValueError(f"缺少必填字段 {key}")
    if not _ID_RE.match(str(rec.get("case_id") or "")):
        raise ValueError(f"case_id 非法：{rec.get('case_id')!r}")
    if rec.get("verification") not in VERIFICATION_LADDER:
        raise ValueError(f"verification 必须是 {VERIFICATION_LADDER}，收到 {rec.get('verification')!r}")
    ref = Path(rec.get("prescription_ref") or "")
    if not ref.is_absolute():
        raise ValueError(f"prescription_ref 必须是绝对路径（可审计）：{ref}")
    if not ref.is_file():
        raise ValueError(f"prescription_ref 指向的文件不存在：{ref}")
    if rec.get("model_hash"):
        actual = sha256_file(ref)
        if actual != rec["model_hash"]:
            raise ValueError(
                f"model_hash 与文件不符：记录 {rec['model_hash'][:12]}… vs 实际 {actual[:12]}…（拒绝伪造）")
    else:
        rec["model_hash"] = sha256_file(ref)
    if rec.get("source_ref"):
        src = load_source_index().get(rec["source_ref"])
        if src is None:
            raise ValueError(f"source_ref 无法在 sources.yaml 解析：{rec['source_ref']}")
    if rec["verification"] not in ("source_only",) and not rec.get("validation"):
        raise ValueError("非 source_only 记录必须给出 validation（验收依据）")
    if rec["verification"] == "traced":
        refs = rec.get("evidence_refs") or []
        if not refs:
            raise ValueError("traced 记录必须给 evidence_refs（真实追迹证据文件），否则降级为 parsed")
        for r in refs:
            if not Path(r).is_file():
                raise ValueError(f"traced 证据文件不存在：{r}")
            if rec.get("evidence_hashes") and evidence_digest(Path(r)) != rec["evidence_hashes"].get(r):
                raise ValueError("traced 证据文件哈希不符")
    if not rec.get("optical_conditions"):
        raise ValueError("optical_conditions 不能为空（无条件的案例不可检索）")
    return rec


def new_experience(*, experience_id: str, baseline_model_hash: str, problem: str,
                   evidence: dict, change: str, outcome_metrics: dict,
                   tradeoffs: str, conditions: dict, failed_reason: str,
                   evidence_level: str, created_at: str,
                   case_ref: str = "", scope_note: str = "",
                   related_files: list[str] | None = None) -> dict:
    rec = {
        "schema": SCHEMA, "kind": "experience",
        "experience_id": str(experience_id),
        "baseline_model_hash": str(baseline_model_hash),
        "problem": str(problem),
        "evidence": dict(evidence or {}),
        "change": str(change),
        "outcome_metrics": dict(outcome_metrics or {}),
        "tradeoffs": str(tradeoffs),
        "conditions": dict(conditions or {}),
        "failed_reason": str(failed_reason),
        "evidence_level": str(evidence_level),
        "case_ref": str(case_ref),
        "scope_note": str(scope_note),
        "related_files": [str(x) for x in (related_files or [])],
        "created_at": str(created_at),
    }
    validate_experience(rec)
    return rec


def validate_experience(rec: dict) -> dict:
    if rec.get("kind") != "experience":
        raise ValueError("kind 必须为 experience")
    for key in _EXP_REQUIRED:
        if not str(rec.get(key) or "").strip() and key != "baseline_model_hash":
            raise ValueError(f"缺少必填字段 {key}")
    if not _ID_RE.match(str(rec.get("experience_id") or "")):
        raise ValueError(f"experience_id 非法：{rec.get('experience_id')!r}")
    if rec.get("evidence_level") not in EVIDENCE_LEVELS:
        raise ValueError(f"evidence_level 必须是 {EVIDENCE_LEVELS}，收到 {rec.get('evidence_level')!r}")
    if not rec.get("conditions"):
        raise ValueError("conditions 不能为空——单次观察不得表述为普遍规律")
    if rec.get("evidence_level") == "measured":
        ev = rec.get("evidence") or {}
        files = [f for f in ([ev.get("before_file"), ev.get("after_file")] + list(rec.get("related_files") or [])) if f]
        if not files:
            raise ValueError("evidence_level=measured 必须引用至少一个真实数据文件")
        for f in files:
            if not Path(f).exists():
                raise ValueError(f"measured 证据文件不存在：{f}")
    return rec


# --------------------------------------------------------------------------- #
# corpus I/O (kb/cases, kb/experiences) + inventory conversion
# --------------------------------------------------------------------------- #

def corpus_dirs(kb_dir: Path | None = None) -> tuple[Path, Path]:
    kb = kb_dir or Path(__file__).resolve().parent / "kb"
    return kb / "cases", kb / "experiences"


def save_record(rec: dict, kb_dir: Path | None = None) -> Path:
    if rec.get("asset_status"):
        raise ValueError("请使用原始可移植记录，避免保存当前机器的路径")
    cases_dir, exp_dir = corpus_dirs(kb_dir)
    if rec["kind"] == "case":
        validate_case(rec)
        target = cases_dir / f"{rec['case_id']}.json"
    else:
        validate_experience(rec)
        target = exp_dir / f"{rec['experience_id']}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return target


def evidence_digest(path: Path) -> str:
    """Git normalizes the line endings of bundled JSON. Keep ZMX bytes exact."""
    samples = Path(__file__).resolve().parents[2] / "sample_data"
    if path.is_relative_to(samples) and path.suffix == ".json":
        return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    return sha256_file(path)


def resolve_asset(reference: str, expected: str) -> Path:
    """Read only a registered asset in its explicit root. Never consult the cwd."""
    namespace, _, relative = reference.partition("/")
    parts = relative.split("/")
    if any(part in ("", ".", "..") or ":" in part or "\\" in part for part in parts):
        raise ValueError("无效的资料引用")
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ValueError("缺少 SHA-256")
    if namespace == "sample-data":
        root = Path(__file__).resolve().parents[2] / "sample_data"
    elif namespace == "local-research":
        setting = os.environ.get("LIGHTEYE_RESEARCH_ROOT", "").strip()
        if not setting:
            raise FileNotFoundError("未配置研究资料目录")
        root = Path(setting)
    else:
        raise ValueError("未知资料来源")
    if not root.is_absolute() or ".." in root.parts:
        raise ValueError("资料目录必须是绝对路径")
    path = root.joinpath(*parts)
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError("资料引用包含重定向或非文件条目")
    if evidence_digest(path) != expected:
        raise ValueError("资料哈希不符")
    return path


def _resolve_record(rec: dict) -> None:
    """Hydrate a complete set of verified files, or keep only the catalogue entry."""
    hashes = rec.get("evidence_hashes", {})
    evidence = rec.get("evidence", {})
    keys = ("file", "before_file", "after_file", "baseline_model", "final_model")
    refs = [evidence[key] for key in keys if evidence.get(key)]
    refs.extend(evidence.get("files", []))
    refs.extend(rec.get("related_files", []))
    refs.extend(rec.get("evidence_refs", []))
    model = rec.get("prescription_ref")
    if model:
        refs.append(model)
    if not any(str(ref).startswith(("local-research/", "sample-data/")) for ref in refs):
        return  # user-authored local records have their own absolute paths
    try:
        paths = {ref: str(resolve_asset(ref, rec["model_hash"] if ref == model
                                       else hashes.get(ref, ""))) for ref in set(refs)}
    except (OSError, ValueError) as exc:
        if not all(ref.startswith("local-research/") for ref in refs):
            raise
        rec["asset_status"] = "metadata_only" if isinstance(exc, FileNotFoundError) else "invalid"
        if model:
            rec["historical_verification"] = rec["verification"]
            rec["verification"] = "source_only"
        if rec.get("evidence_level") == "measured":
            rec["historical_evidence_level"] = "measured"
            rec["evidence_level"] = "documented"
        return
    if model:
        rec["prescription_ref"] = paths[model]
    for field, key in ((rec, "related_files"), (rec, "evidence_refs"), (evidence, "files")):
        if key in field:
            field[key] = [paths[ref] for ref in field[key]]
    for key in keys:
        if evidence.get(key):
            evidence[key] = paths[evidence[key]]
    rec["asset_status"] = "verified"
    rec["evidence_hashes"] = {paths[ref]: hashes[ref] for ref in refs if ref != model}


def load_corpus(kb_dir: Path | None = None) -> tuple[list[dict], list[dict]]:
    cases_dir, exp_dir = corpus_dirs(kb_dir)
    cases, exps = [], []
    for d, out, kind in ((cases_dir, cases, "case"), (exp_dir, exps, "experience")):
        if not d.exists():
            continue
        for f in sorted(d.glob("*.json")):
            try:
                rec = json.loads(f.read_text(encoding="utf-8"))
                if not isinstance(rec, dict) or rec.get("kind") != kind:
                    raise ValueError("未知的知识库条目")
                _resolve_record(rec)
                rec["_record_hash"] = sha256_file(f)
            except (OSError, ValueError, TypeError, AttributeError, KeyError):
                out.append({"kind": kind, "corrupt": True, "file": str(f)})
                continue
            rec["_file"] = str(f)
            out.append(rec)
    return cases, exps


def records_from_inventory(inventory_path: str | Path, now: str,
                           kb_dir: Path | None = None) -> tuple[list[dict], list[dict]]:
    """Convert *real* inventory model assets into candidate records.

    Honest defaults:
    * a version directory with model + metrics.json + osd.json → ``traced``
      (real Zemax data exists; validation references the metrics file);
    * a bare .zmx/.ZDA from a library/origin dir (zebase, patents, samples)
      → ``source_only`` (仅来源记录);
    * nothing is ever upgraded without an acceptance artifact.
    """
    inv = json.loads(Path(inventory_path).read_text(encoding="utf-8"))
    cases: list[dict] = []
    seen_hashes: set[str] = set()
    for root_key in ("copilot_data_projects", "user_workspace_default",
                     "repo_sample_data", "course_microscope_100x"):
        root_info = inv["roots"].get(root_key)
        if not root_info:
            continue
        root = Path(root_info["root"])
        for f in root_info["files"]:
            if f["ext"].lower() not in ("zmx", "zda") or not f.get("sha256"):
                continue
            if f["sha256"] in seen_hashes:
                continue                      # dedup by content hash
            seen_hashes.add(f["sha256"])
            p = Path(f["path"])
            rel = f["rel"]
            metrics = p.parent / "metrics.json"
            osd = p.parent / "osd.json"
            rel_posix = rel.replace("\\", "/")
            conditions: dict[str, Any] = {}
            verification = "source_only"
            validation = ""
            if metrics.exists() and osd.exists():
                try:
                    m = json.loads(metrics.read_text(encoding="utf-8"))
                    fo = m.get("first_order") or {}
                    ap = m.get("aperture") or {}
                    conditions = {
                        k: v for k, v in {
                            "efl_mm": fo.get("efl"),
                            "working_fno": fo.get("working_fno"),
                            "na": ap.get("value") if ap.get("type") in
                                  ("ObjectSpaceNA", "ImageSpaceNA", "FloatByStopSize") else None,
                            "n_elements": m.get("n_elements"),
                            "n_surfaces": m.get("n_surfaces"),
                            "total_track_mm": m.get("total_track_mm"),
                            "wavelengths_nm": m.get("wavelengths_nm"),
                            "field_heights": m.get("field_heights"),
                            "spot_worst_rms_um": m.get("spot_worst_rms_um"),
                            "max_distortion_pct": m.get("max_distortion_pct"),
                        }.items() if v is not None
                    }
                    if conditions:
                        verification = "traced"
                        validation = f"真实采集 metrics.json（{metrics.name}）· 哈希记录于资产清单"
                except (OSError, ValueError):
                    conditions = {}
            if verification == "source_only":
                conditions.setdefault("file", rel_posix)
                conditions.setdefault("origin", "zebase/课程库" if
                                      ("zebase" in rel_posix or "lenses" in rel_posix)
                                      else "来源文件（未见可读实测指标）")
            case_id = "case_" + f["sha256"][:12]
            cases.append(new_case(
                case_id=case_id,
                system_class=_guess_class(root_key, rel_posix, conditions),
                optical_conditions=conditions,
                prescription_ref=p,
                source_uri=str(root) + "/" + rel_posix,
                rights="内部课程数据 · 仅用于本项目" if root_key != "repo_sample_data"
                else "随应用分发的示例工程",
                validation=validation,
                verification=verification,
                created_at=now,
                model_hash=f["sha256"],
                title=rel_posix.replace("/", " / "),
                scope_note="K1 候选记录：由资产清单自动生成，未经人工策展",
                evidence_refs=([str(metrics), str(osd)]
                                if verification == "traced" else []),
            ))
    return cases, []


def _guess_class(root_key: str, rel: str, conditions: dict) -> str:
    text = (root_key + " " + rel).lower()
    if "microscope" in text:
        return "microscope_objective"
    if "cooke" in text:
        return "imaging_objective"
    if "telescope" in text:
        return "telescope"
    if "endoscope" in text:
        return "endoscope"
    return "unknown"
