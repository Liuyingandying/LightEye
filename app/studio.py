"""Local version snapshots and workbench actions. Design choices stay with Z Code."""

import hashlib
import re
import shutil
from datetime import datetime
from pathlib import Path
from . import model_meter as meter


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def version(root, vid, expected=""):
    if not vid or Path(vid).name != vid or vid in (".", "..") or ":" in vid:
        raise ValueError("版本标识无效")
    for area in ("analyses", "versions"):
        folder = root / area / vid
        model = folder / "model.zmx"
        if not model.is_file():
            continue
        if model.resolve() != root.resolve() / area / vid / "model.zmx":
            raise ValueError("版本路径越界")
        actual = sha(model)
        metrics = meter.read(folder / "metrics.json")
        if any(x and actual != x for x in (expected, metrics.get("sha256"))):
            raise ValueError("分析与当前处方散列不一致，请重新采集")
        return dict(version_id=vid, dir=str(folder.relative_to(root)), sha256=actual, label=vid)
    raise ValueError("指定版本不存在或缺少 ZMX")


def comparison(base, new):
    from .project_data import _mtf_at

    def values(folder):
        m = meter.read(folder / "metrics.json")
        mtf = (meter.read(folder / "analyses.json").get("mtf") or {}).get("fields", [])
        valid = [
            s
            for s in mtf
            if s.get("freq_lpmm") and min(s["freq_lpmm"]) <= 50 <= max(s["freq_lpmm"])
        ]
        probes = _mtf_at(valid, 50) if len(valid) == len(mtf) else []
        return {
            **m,
            "efl": m.get("first_order", {}).get("efl"),
            "fno": m.get("first_order", {}).get("working_fno"),
            "edge_t": probes[-1]["T"] if probes else None,
            "edge_s": probes[-1]["S"] if probes else None,
        }

    a, b = values(base), values(new)
    same = all(a.get(k) == b.get(k) for k in ("field_heights", "wavelengths_nm", "aperture"))
    rows = []
    for name, k, direction in [
        ("EFL / mm", "efl", 0),
        ("工作 F/#", "fno", 0),
        ("最差 RMS / µm", "spot_worst_rms_um", -1),
        ("末视场 T @50 lp/mm", "edge_t", 1),
        ("末视场 S @50 lp/mm", "edge_s", 1),
        ("最大畸变 / %", "max_distortion_pct", -1),
        ("最大像散 / mm", "max_astigmatism_mm", -1),
        ("最低相对照度", "ri_min", 1),
        ("总长 / mm", "total_track_mm", -1),
        ("镜片数", "n_elements", -1),
    ]:
        u, v = a.get(k), b.get(k)
        delta = (
            v - u if same and isinstance(u, (float, int)) and isinstance(v, (float, int)) else None
        )
        rows.append(
            dict(
                name=name,
                before=u,
                after=v,
                delta=delta,
                regression=delta is not None and delta * direction < 0,
            )
        )
    return dict(base=base.name, comparable=same, rows=rows)


def adopt(root, task_id):
    """Import only a matching analysis bundle. Never replace an existing version."""
    root = Path(root).resolve()
    if not re.fullmatch(r"h_[0-9]{8}_[0-9]{6}_[a-f0-9]{6}", task_id):
        raise ValueError("任务标识无效")
    task = root / "Harness" / task_id
    output = task / "workspace" / "output"
    state = meter.read(task / "task.json")
    if state.get("status") != "SUCCEEDED" or state.get("task_id") != task_id:
        raise ValueError("请等待任务完成并检查结果")
    result = meter.read(output / "harness_result.json")
    final = output / "final_design.zmx"
    if (
        final.resolve() != final
        or not final.is_file()
        or sha(final) != result.get("candidate_sha256")
    ):
        raise ValueError("最终模型与结果文件的 SHA256 不匹配")
    h = sha(final)
    folder = None
    for p in sorted((output / "verification" / "review" / "versions").glob("*"), reverse=True):
        if p.resolve() != p or not (p / "model.zmx").is_file() or sha(p / "model.zmx") != h:
            continue
        if (
            meter.read(p / "metrics.json").get("sha256") == h
            and meter.read(p / "osd.json").get("source", {}).get("sha256") == h
            and meter.read(p / "analyses.json")
        ):
            folder = p
            break
    if folder is None:
        raise ValueError("缺少匹配的分析包。请让 Z Code 对最终模型运行 verify 或使用常规采集")
    pj = meter.read(root / "project.json")
    key = task_id + "_" + h[:12]
    for v in pj.get("versions", []):
        if v.get("studio_id") == key:
            return version(root, v["version_id"], h)
    seed = state.get("seed_info") or {}
    parent = seed.get("seed_version_id")
    now = datetime.now()
    vid = now.strftime("%Y%m%d_%H%M%S_") + key[-12:]
    label = state.get("title") or vid
    entry = dict(
        version_id=vid,
        label=label,
        sha256=h,
        dir="analyses/" + vid,
        studio_id=key,
        parent=parent,
        source_file=str(final),
        created_at=now.isoformat(timespec="seconds"),
    )
    dest = root / entry["dir"]
    if dest.resolve() != dest:
        raise ValueError("分析目录越界")
    stage = dest.with_name(".import-" + key)
    if parent:
        ref = version(root, parent, seed.get("seed_sha256"))
        entry["comparison"] = comparison(root / ref["dir"], folder)
    stage.mkdir(parents=True, exist_ok=False)
    for file in folder.rglob("*"):
        if (
            not file.is_file()
            or file.resolve() != file
            or file.suffix.lower() not in (".zmx", ".json", ".png", ".jpg", ".txt")
        ):
            continue
        destfile = stage / file.relative_to(folder)
        destfile.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, destfile)
    if sha(stage / "model.zmx") != h:
        raise ValueError("复制时模型发生变化")
    if (output / "decision.json").is_file():
        decision = meter.read(output / "decision.json")
        if (decision.get("selected") or {}).get("sha256") == h:
            meter.save(stage / "decision.json", decision)
    stage.rename(dest)
    pj.setdefault("versions", []).append(entry)
    pj.update(latest=vid, updated_at=entry["created_at"], status="ready")
    meter.save(root / "project.json", pj)
    desktop = meter.read(root / "desktop.json")
    desktop.update(
        status="ready",
        version_label=label,
        data_bundle="copilot:" + vid,
        sha256=h,
        updated_at=entry["created_at"],
    )
    meter.save(root / "desktop.json", desktop)
    return entry


def service(window, action, args):
    project = window._current_project()
    ws = window.workspace.workspace
    if not ws or args.get("workspace", str(ws.path)) != str(ws.path):
        raise ValueError("工作区已变更")
    if action == "reasoning":
        cfg = window.harness_service._active_provider() or {}
        return meter.preferences(ws.path, cfg, args.get("choice"))
    if action == "usage":
        return meter.report(ws.path)
    if action == "projects":
        path = ws.path / ".oda" / "project-view.json"
        data = meter.read(path)
        if "settings" in args:
            data = args["settings"]
            if not isinstance(data, dict):
                raise ValueError("项目视图格式错误")
            meter.save(path, data)
        return data
    if not project or project.project_id != args.get("project"):
        raise ValueError("当前项目已切换")
    if action == "version":
        from .project_data import _version_payload

        ref = version(project.path, args["version"], args.get("sha256"))
        payload = _version_payload(project.path / ref["dir"])
        if not payload:
            raise ValueError("历史分析包不完整")
        return payload
    if action == "adopt":
        result = adopt(project.path, args["task"])
        window.workspace.refresh()
        window._full_payload_cache.pop(project.project_id, None)
        window._load_content()
        return result
    if action == "optimize":
        mode = args["mode"]
        title = {"targeted": "专项性能优化", "review": "综合检查与进一步优化"}[mode]
        text = str(args.get("goal", "")).strip()
        if mode == "targeted" and not text:
            raise ValueError("请说明专项改进目标")
        prompt = (
            title
            + "。"
            + (text or "自主诊断主要瓶颈，选择可落实的改进目标。")
            + " 以 input/seed/model.zmx、metrics.json、analyses.json 与现有需求为基线。查结构、像差、工艺及扰动，按适用范围使用 input/STUDIO.md 中的工具。"
            "允许调整玻璃与结构，保留原设计，交付独立候选。必须比较前后焦距、F 数、点列、边场 MTF@50、畸变、像散、照度、总长及几何余量，标记退化和不确定项。"
            "如可用 Zemax，务必运行 verify output/final_design.zmx output/verification，保留分析包、工程评审及规定报告。"
        )
        result = window.harness_service.start_task(
            project, prompt, title, version_id=args["version"], expected_sha=args["sha256"]
        )
        if not result.get("ok"):
            raise ValueError(result.get("error"))
        return result
    raise ValueError("未知工作台动作")
