# -*- coding: utf-8 -*-
"""P3-4 采集编排服务：UI → 可信本地 Zemax 采集 → Bundle 自动生成。

职责边界（任务书 §C1）:
  * Agent 不参与采集；采集只走既有 ``core.cli ingest`` 管线；
  * 不修改原始 ZMX（只读 + 哈希复核）；不覆盖旧 Bundle；
  * 状态机：CHECKING → RUNNING → COLLECTING → VALIDATING → SUCCEEDED
             （FAILED / CANCELLED / TIMED_OUT）。
  * 进度只报告"真实阶段 + 已运行时间"，不编造百分比。
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from . import analysis_bundle as AB
from . import optical_engines
from .copilot import (CopilotEnvironment, CopilotIngestRunner,
                      OpenSourceIngestRunner, copy_ingest_output)

STATES = ("READY", "CHECKING", "RUNNING", "COLLECTING", "VALIDATING",
          "SUCCEEDED", "FAILED", "CANCELLED", "TIMED_OUT")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class ZemaxAcquisition(QObject):
    stateChanged = Signal(str, str)     # state, detail
    progress = Signal(str)              # real log line
    bundleCreated = Signal(str)         # bundle path
    finished = Signal(bool, str)        # ok, message

    def __init__(self, settings, env: CopilotEnvironment, parent=None,
                 timeout_seconds: int = 900):
        super().__init__(parent)
        self.settings = settings
        self.env = env
        self.timeout_seconds = timeout_seconds
        self.runner: CopilotIngestRunner | None = None
        self.state = "READY"
        self.context: dict = {}
        self.started_at = 0.0
        self._agent_override = None

    # ------------------------------------------------------------------ #
    def _set(self, state: str, detail: str = ""):
        self.state = state
        self.stateChanged.emit(state, detail)

    def is_running(self) -> bool:
        return self.state in ("CHECKING", "RUNNING", "COLLECTING", "VALIDATING")

    # ------------------------------------------------------------------ #
    def start(self, project, agent_record_override: dict | None = None) -> bool:
        """启动一次采集。project 需带 .path/.project_id。"""
        if self.is_running():
            self._set(self.state, "已有采集任务在运行，拒绝重复启动")
            self.finished.emit(False, "已有采集任务在运行")
            return False
        self._set("CHECKING", "检查项目与环境")
        try:
            ctx = self._check(project)
        except Exception as exc:  # noqa: BLE001 — 失败如实报告
            self._set("FAILED", str(exc))
            self.finished.emit(False, str(exc))
            return False
        self.context = ctx
        self._agent_override = agent_record_override
        self.started_at = time.time()
        avail = self.env.availability()
        # The Optiland probe starts a Python process. Only run it for fallback.
        use_zemax = bool(self.settings is not None and avail.get("ready")
                         and optical_engines.zemax_engine(self.settings).get("available"))
        optiland = (optical_engines.optiland_engine(self.settings)
                    if self.settings is not None and not use_zemax else {})
        if use_zemax:
            self.runner = CopilotIngestRunner(self.settings, self.env, self)
            self.context["engine"] = "zemax"
        elif optiland.get("available"):
            self.runner = OpenSourceIngestRunner(self.settings, self.env, self)
            self.context["engine"] = "optiland"
            self._set("CHECKING", "使用 Optiland 开源引擎（无需 Zemax 许可）")
        else:
            reason = avail.get("reason") or optiland.get("reason") or ""
            self._set("FAILED", f"采集环境不可用：{reason}")
            self.finished.emit(False, f"采集环境不可用：{reason}")
            return False
        self.runner.progress.connect(self._on_progress)
        self.runner.finished.connect(self._on_runner_finished)
        if use_zemax:
            ok = self.runner.start(str(ctx["zmx"]), ctx["project_id"], ctx["label"])
        else:
            ok = self.runner.start(str(ctx["zmx"]), ctx["project_id"], ctx["label"],
                                   contract_path=ctx.get("contract_path") or None)
        if not ok:
            self._set("FAILED", "采集进程启动失败")
            self.finished.emit(False, "采集进程启动失败")
            return False
        if use_zemax:
            self._set("RUNNING", f"已启动 Zemax 采集（{ctx['zmx'].name}）")
        else:
            self._set("RUNNING", f"已启动 Optiland 开源引擎分析（{ctx['zmx'].name}）")
        QTimer.singleShot(self.timeout_seconds * 1000, self._on_timeout)
        return True

    # ------------------------------------------------------------------ #
    def _check(self, project) -> dict:
        if not project:
            raise RuntimeError("没有当前项目")
        pdir = Path(project.path)
        if not pdir.exists():
            raise RuntimeError(f"项目目录不存在：{pdir}")
        zmx = None
        if getattr(project, "source_zmx", "") and Path(project.source_zmx).exists():
            zmx = Path(project.source_zmx)
        else:
            designs = pdir / "Designs"
            if designs.exists():
                cand = sorted(designs.glob("*.zmx"))
                if cand:
                    zmx = cand[-1]
        if not zmx:
            raise RuntimeError("当前项目没有 ZMX 模型（请先导入或放置 Designs/*.zmx）")
        sha = sha256_file(zmx)
        self._set("CHECKING", f"源文件 SHA256 {sha[:16]}…")
        label = "p34-" + time.strftime("%Y%m%d_%H%M%S")
        req = pdir / "requirement.json"
        return {"zmx": zmx, "sha256": sha, "project_id": project.project_id,
                "label": label, "project_dir": pdir,
                "contract_path": str(req) if req.exists() else ""}

    # ------------------------------------------------------------------ #
    def _on_progress(self, line: str):
        self.context.setdefault("log", []).append(str(line)[:500])
        self.progress.emit(line)

    def cancel(self) -> bool:
        if not self.runner or not self.runner.running:
            return False
        ok = self.runner.cancel()
        if ok:
            self._set("CANCELLED", "用户取消：进程树已终止")
            self.finished.emit(False, "已取消")
        return ok

    def _on_timeout(self):
        if not self.is_running():
            return
        if self.runner and self.runner.running:
            self.runner.cancel()
        self._set("TIMED_OUT", f"超过 {self.timeout_seconds}s 未完成，已终止")
        self.finished.emit(False, "采集超时")

    # ------------------------------------------------------------------ #
    def _on_runner_finished(self, ok: bool, message: str):
        if not self.is_running():
            return                        # 取消/超时路径已收尾
        if not ok:
            self._set("FAILED", message)
            self.finished.emit(False, message)
            return
        self._set("COLLECTING", "采集完成，导入结果")
        try:
            pid, vid = self.runner.latest_version()
            if not pid or not vid:
                raise RuntimeError("采集完成但未找到输出版本目录")
            project_dir = self.context["project_dir"]
            dst = copy_ingest_output(Path(self.runner.projects_dir), pid, vid,
                                     project_dir)
        except Exception as exc:  # noqa: BLE001
            self._set("FAILED", f"结果导入失败：{exc}")
            self.finished.emit(False, f"结果导入失败：{exc}")
            return
        self._set("VALIDATING", "校验模型身份与数据一致性")
        if getattr(self.runner, "engine_id", "") == "optiland":
            ctx = self.context
            if sha256_file(Path(ctx["zmx"])) != ctx["sha256"]:
                self._set("FAILED", "原始 ZMX 哈希在 Optiland 分析期间发生变化——停止并保留现场")
                self.finished.emit(False, "原始 ZMX 哈希发生变化")
                return
            elapsed = time.time() - self.started_at
            self._set("SUCCEEDED",
                      f"完成（{elapsed:.0f}s）· Optiland 开源引擎结果 {dst.name}")
            self.bundleCreated.emit(str(dst))
            self.finished.emit(True, f"Optiland 开源引擎分析完成 · {dst.name}（非 Zemax 验证）")
            return
        try:
            bundle_path = self._build_bundle(dst)
        except Exception as exc:  # noqa: BLE001
            self._set("FAILED", f"Bundle 生成失败：{exc}")
            self.finished.emit(False, f"Bundle 生成失败：{exc}")
            return
        elapsed = time.time() - self.started_at
        self._set("SUCCEEDED",
                  f"完成（{elapsed:.0f}s）· Bundle {Path(bundle_path).name}")
        self.bundleCreated.emit(str(bundle_path))
        self.finished.emit(True, f"采集完成 · {Path(bundle_path).name}")

    def _build_bundle(self, version_dir: Path) -> Path:
        ctx = self.context
        project_dir = ctx["project_dir"]
        zmx = Path(ctx["zmx"])
        # 源哈希必须未变（任务书停止条件）
        if sha256_file(zmx) != ctx["sha256"]:
            raise RuntimeError("原始 ZMX 哈希在采集期间发生变化——停止并保留现场")
        agent_path = AB.find_agent_analysis(project_dir, ctx["sha256"])
        agent_record = None
        if self._agent_override is not None:
            agent_record = dict(self._agent_override)
        elif agent_path is not None:
            agent_record = json.loads(Path(agent_path).read_text(encoding="utf-8"))
        if agent_record is not None:
            agent_record.setdefault("source_zmx_sha256", ctx["sha256"])
        bundle = AB.build_bundle(
            case_id=f"{ctx['project_id']}_{version_dir.name}",
            source_zmx=zmx, fixture_zmx=zmx,      # 采集就地使用项目内文件（只读）
            agent_record=agent_record,
            zemax_version_dir=version_dir,
            acquisition_timestamp=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        )
        bundle["provenance"]["acquisition_service"] = "oda.zemax_acquisition/1"
        return AB.save_bundle(bundle, project_dir)
