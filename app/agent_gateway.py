"""Agent Gateway (Phase 3 P3-1) — reliable process/task infrastructure.

职责（与任务书 §2 对应，单模块实现避免过早抽象）:

  CliResolver      定位 Z Code CLI，核验版本与入口哈希
  TaskWorkspace    独立任务目录（Projects/<pid>/AgentRuns/<task_id>/）
  GatewayTask      统一任务数据结构 + 终态锁定的状态机
  ProcessRunner    QProcess 启动（参数数组，无 shell）、输出落盘、超时、取消、
                   进程树终止（Job Object + psutil 树杀 + taskkill /T 回退）与残留核验
  ArtifactCollector 产物扫描（路径穿越/符号链接检查）、SHA256、manifest.json
  TaskRecorder     task.json + 状态流转历史（终态不可覆盖）
  GatewayAgent     编排入口（Qt 信号驱动，供对话框/测试消费）

安全声明（诚实边界）:
  * ``--cwd`` 只是工作目录，不是文件系统安全沙箱——本模块从不把它当隔离机制宣传；
  * 不读取/复制/传递 API Key、OAuth Token 或 credentials.json；
  * 密钥不进命令行（提示词经 argv 传入的是任务文本，不是凭据）、不进日志。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, QProcess, Signal

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None

from .process_tree import kill_process_tree

# --------------------------------------------------------------------------- #
# constants
# --------------------------------------------------------------------------- #

STATUS_QUEUED = "QUEUED"
STATUS_RUNNING = "RUNNING"
STATUS_CANCEL_REQUESTED = "CANCEL_REQUESTED"
STATUS_CANCELLED = "CANCELLED"
STATUS_SUCCEEDED = "SUCCEEDED"
STATUS_FAILED = "FAILED"
STATUS_TIMED_OUT = "TIMED_OUT"
STATUS_INTERRUPTED = "INTERRUPTED"

TERMINAL_STATUSES = {STATUS_CANCELLED, STATUS_SUCCEEDED, STATUS_FAILED,
                     STATUS_TIMED_OUT, STATUS_INTERRUPTED}

EXECUTION_MODES = ("plan", "edit", "build", "yolo", "guarded")

# --------------------------------------------------------------------------- #
# 执行等级（P3-2 §六）。当前只有 L0 启用；L1/L2 需 OS 级隔离验证后开启。
# --------------------------------------------------------------------------- #
LEVEL_L0_READ_ONLY = "L0_READ_ONLY"
LEVEL_L1_ISOLATED_WRITE = "L1_ISOLATED_WRITE"
LEVEL_L2_PROJECT_WRITE = "L2_PROJECT_WRITE"
# P3-9：资产保护级写入——真实 NTFS ACL 保护只读资产，允许 Edit/Write，
# 强制禁用 Bash（防止通过命令行篡改 ACL）。不是 OS 沙箱，不等于 L1 全面开放。
LEVEL_L1_ASSET_PROTECTED = "L1_ASSET_PROTECTED"
EXECUTION_LEVELS = (LEVEL_L0_READ_ONLY, LEVEL_L1_ISOLATED_WRITE,
                    LEVEL_L2_PROJECT_WRITE, LEVEL_L1_ASSET_PROTECTED)

# P3-8 模型锁定三态（与 zcode_profiles 保持一致）
MODEL_MATCH = "MODEL_MATCH"
MODEL_MISMATCH = "MODEL_MISMATCH"
MODEL_UNVERIFIABLE = "MODEL_UNVERIFIABLE"

# P3-2 Phase B 实测结论：Read 单独被禁会被 Bash 绕过；写入必须禁全部文件类工具。
# 工具名来自真实模型 I/O 记录（非猜测）。
L0_DISALLOWED_TOOLS = ["Bash", "Edit", "Write", "NotebookEdit", "Agent"]

# L1/L2 启用开关：默认关闭；开启需要配置项 + OS 隔离验证记录（风险 #24）
ISOLATION_VERIFIED = False

TASK_SCHEMA = "oda.agenttask/1"

# --------------------------------------------------------------------------- #
# P3-8：子进程环境白名单（消除风险 #39）
#
# 宿主 Z Code 进程会注入 ZCODE_SESSION_ID / ZCODE_PROJECT_DIR / endpoint token
# 等状态；若整份 systemEnvironment() 继承，CLI 子进程会带上宿主会话上下文。
# 这里只保留操作系统必需项，其余全部由 Profile 显式注入（provider 双配置、
# 独立 HOME/APPDATA/TEMP、独立 ZCODE_DATA_BASE_DIR）。
# --------------------------------------------------------------------------- #
CHILD_ENV_ALLOWLIST = (
    "PATH", "SystemRoot", "SYSTEMROOT", "SystemDrive", "windir", "COMSPEC",
    "PATHEXT", "ProgramData", "ProgramFiles", "ProgramFiles(x86)",
    "CommonProgramFiles", "CommonProgramFiles(x86)", "CommonProgramW6432",
    "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "PROCESSOR_IDENTIFIER",
    "OS", "ZEMAX_DIR", "ODA_DISABLE_ZEMAX", "ODA_OPTILAND_PYTHON",
)

# Profile 必须注入的键（manifest/证据可核对；顺序稳定）
PROFILE_ENV_KEYS = (
    "USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP",
    "ZCODE_DATA_BASE_DIR", "ZCODE_BUILTIN_PROVIDER_CONFIG_FILE",
    "ZCODE_PERSONAL_PROVIDER_CONFIG_FILE",
)


def build_child_environment(profile_env: dict | None = None) -> dict[str, str]:
    """白名单基础环境 + Profile 专属变量（不继承任何宿主 ZCODE_* 状态）。"""
    env: dict[str, str] = {}
    for key in CHILD_ENV_ALLOWLIST:
        val = os.environ.get(key)
        if val:
            env[key] = val
    for key, val in (profile_env or {}).items():
        env[str(key)] = str(val)
    return env


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _tree_sha256(root: Path) -> str:
    """目录内容哈希（相对路径 + 文件字节，排序；不跟随符号链接）。"""
    h = hashlib.sha256()
    for f in sorted(p for p in root.rglob("*") if p.is_file() and not p.is_symlink()):
        h.update(str(f.relative_to(root)).replace("\\", "/").encode("utf-8"))
        h.update(b"\0")
        h.update(f.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def stage_skills(src_dir: Path, dest_dir: Path) -> list[dict]:
    """把 Arena Skill 目录复制进任务 cwd 的 .agents/skills（不跟随链接）。"""
    src_dir, dest_dir = Path(src_dir), Path(dest_dir)
    staged: list[dict] = []
    if not src_dir.exists():
        return staged
    dest_dir.mkdir(parents=True, exist_ok=True)
    for skill in sorted(p for p in src_dir.iterdir() if p.is_dir()):
        if skill.is_symlink():
            continue
        dest = dest_dir / skill.name
        shutil.copytree(skill, dest, symlinks=False,
                        ignore=shutil.ignore_patterns(".git", "__pycache__"))
        skill_md = dest / "SKILL.md"
        staged.append({
            "name": skill.name,
            "source": str(skill),
            "dest": str(dest),
            "skill_md_sha256": sha256_file(skill_md) if skill_md.exists() else "",
            "tree_sha256": _tree_sha256(dest),
            "has_license": any((dest / n).exists()
                               for n in ("LICENSE", "LICENSE.md", "LICENSE.txt")),
        })
    return staged


# --------------------------------------------------------------------------- #
# CliResolver
# --------------------------------------------------------------------------- #

@dataclass
class CliSpec:
    """Everything needed to launch a CLI.  Tests inject a fake spec."""
    exe: str
    base_args: list[str] = field(default_factory=list)
    version: str = ""
    entry_sha256: str = ""
    resolved_from: str = ""
    # Real Z Code CLI 0.18+ exposes the resident app-server protocol used for
    # native session resume and immediate interruption.  Test fake CLI specs
    # keep the legacy one-shot mode unless explicitly opted in.
    supports_protocol: bool = False

    def argv(self, prompt: str, cwd: Path, mode: str,
             disallowed_tools: list[str] | None = None,
             extra: list[str] | None = None) -> list[str]:
        # 参数数组启动，绝不 shell 拼接；执行模式显式指定（禁止默认 yolo）
        # exe 由 QProcess.setProgram 携带，这里不再重复（bugfix: 双 exe 导致
        # Python 把 python.exe 当脚本解析）
        args = [*self.base_args,
                "-p", prompt, "--cwd", str(cwd), "--mode", mode, "--json"]
        if disallowed_tools:
            # P3-2 实测：格式为空格/逗号分隔工具名；**单禁 Read 会被 Bash 绕过**，
            # 必须使用完整拒绝清单（见 docs/evidence/PHASE_3_P3_2_EVIDENCE.md）
            args += ["--disallowed-tools", *disallowed_tools]
        return args + (extra or [])


class CliResolver:
    NODE_CANDIDATES = [*([Path(node)] if (node := shutil.which("node")) else []),
                       Path(r"C:\Program Files\nodejs\node.exe")]
    CJS_CANDIDATES = [Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "ZCode"
                      / "resources" / "glm" / "zcode.cjs",
                      Path(r"C:\Program Files\ZCode\resources\glm\zcode.cjs")]
    _CACHE: dict[tuple, "CliSpec"] = {}

    @classmethod
    def resolve(cls, settings=None) -> CliSpec | None:
        configured_node = (settings or {}).get("gateway.node", "") if isinstance(settings, dict) else ""
        configured_cjs = (settings or {}).get("gateway.zcode_cjs", "") if isinstance(settings, dict) else ""
        node = next((Path(p) for p in ([configured_node] if configured_node else []) + cls.NODE_CANDIDATES
                     if p and Path(p).exists()), None)
        cjs = next((Path(p) for p in ([configured_cjs] if configured_cjs else []) + cls.CJS_CANDIDATES
                    if p and Path(p).exists()), None)
        if not node or not cjs:
            return None
        try:
            st = cjs.stat()
            cache_key = (str(node), str(cjs), st.st_size, st.st_mtime_ns)
        except OSError:
            cache_key = (str(node), str(cjs), 0, 0)
        cached = cls._CACHE.get(cache_key)
        if cached is not None:
            return cached
        spec = CliSpec(exe=str(node), base_args=[str(cjs)],
                       version="", entry_sha256=sha256_file(cjs),
                       resolved_from=str(cjs), supports_protocol=True)
        try:
            out = subprocess.run([node, str(cjs), "--version"], capture_output=True,
                                 text=True, timeout=30)
            spec.version = (out.stdout or out.stderr).strip().splitlines()[-1] if \
                (out.stdout or out.stderr) else ""
        except Exception:
            spec.version = ""
        cls._CACHE[cache_key] = spec
        return spec


# --------------------------------------------------------------------------- #
# TaskWorkspace
# --------------------------------------------------------------------------- #

class TaskWorkspace:
    """Projects/<pid>/AgentRuns/<task_id>/ — 独立目录，绝不覆盖历史任务。"""

    def __init__(self, project_dir: Path, task_id: str):
        self.project_dir = Path(project_dir)
        self.task_id = task_id
        self.root = self.project_dir / "AgentRuns" / task_id
        if self.root.exists():
            raise FileExistsError(f"任务目录已存在（不允许覆盖）：{self.root}")
        self.input_dir = self.root / "input"
        self.logs_dir = self.root / "logs"
        self.output_dir = self.root / "output"
        for d in (self.input_dir, self.logs_dir, self.output_dir):
            d.mkdir(parents=True, exist_ok=True)

    def write_prompt(self, prompt: str) -> Path:
        p = self.input_dir / "prompt.md"
        # Keep the staged prompt byte-identical to the compiled prompt string
        # passed on CLI argv (no Windows CRLF translation).
        p.write_text(prompt, encoding="utf-8", newline="\n")
        return p

    @property
    def stdout_log(self) -> Path:
        return self.logs_dir / "stdout.log"

    @property
    def stderr_log(self) -> Path:
        return self.logs_dir / "stderr.log"


# --------------------------------------------------------------------------- #
# GatewayTask + TaskRecorder
# --------------------------------------------------------------------------- #

class GatewayTask:
    def __init__(self, task_id: str, project_id: str, workspace: TaskWorkspace,
                 prompt: str, mode: str, timeout_seconds: int, backend: str = "zcode_cli",
                 cli_version: str = "", cli_entry_sha256: str = "",
                 contract_revision: int | None = None,
                 prompt_compilation_id: str = "", retry_limit: int = 0,
                 level: str = LEVEL_L0_READ_ONLY,
                 disallowed_tools: list[str] | None = None,
                 provider=None, profile=None,
                 require_model_lock: bool = False):
        self.task_id = task_id
        self.project_id = project_id
        self.workspace = workspace
        self.prompt = prompt
        self.prompt_sha256 = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        self.mode = mode
        self.timeout_seconds = int(timeout_seconds)
        self.retry_limit = int(retry_limit)
        self.executions = 0
        self.backend = backend
        self.cli_version = cli_version
        self.cli_entry_sha256 = cli_entry_sha256
        self.contract_revision = contract_revision
        self.prompt_compilation_id = prompt_compilation_id
        self.level = level
        self.disallowed_tools = list(disallowed_tools or [])
        # P3-6：Provider/Profile 绑定（provider 仅逻辑字段，无密钥）
        self.provider = provider
        self.profile = profile
        self.profile_group = getattr(profile, "group", "") if profile else ""
        self.model_check: dict = {}
        self.profile_cleanup: dict = {}
        self.require_model_lock = bool(require_model_lock)
        self.isolation_attestation: dict = {}
        self.security_level = "READ_ONLY"
        self.child_env_keys: list[str] = []
        self.skills_staged: list[dict] = []
        self.protected_inputs: list[dict] = []
        self._profile_finalized = False
        self.created_at = _now()
        self.started_at = ""
        self.finished_at = ""
        self.exit_code: int | None = None
        self.final_status = STATUS_QUEUED
        self.history: list[dict] = [{"time": _now(), "status": STATUS_QUEUED,
                                     "detail": "task created"}]
        self.token_usage: dict = {"status": "unavailable"}
        self.summary: dict = {}
        self.job_handle = None       # ctypes handle (Windows Job Object)
        self.proc: QProcess | None = None
        self.pid: int = 0

    def transition(self, status: str, detail: str = "") -> None:
        if status == self.final_status:
            return
        if self.final_status in TERMINAL_STATUSES and status != self.final_status:
            raise RuntimeError(f"终态不可覆盖：{self.final_status} → {status}")
        self.final_status = status
        self.history.append({"time": _now(), "status": status, "detail": detail[:400]})

    def to_json(self) -> dict:
        return {
            "schema": TASK_SCHEMA,
            "task_id": self.task_id, "project_id": self.project_id,
            "contract_revision": self.contract_revision,
            "prompt_compilation_id": self.prompt_compilation_id,
            "backend": self.backend, "cli_version": self.cli_version,
            "cli_entry_sha256": self.cli_entry_sha256,
            "working_directory": str(self.workspace.root),
            "execution_mode": self.mode,
            "execution_level": self.level,
            "disallowed_tools": self.disallowed_tools,
            "provider": self.provider.to_json() if self.provider else None,
            "profile_group": self.profile_group,
            "profile_home": str(self.profile.home) if self.profile else "",
            "model_check": self.model_check,
            "require_model_lock": self.require_model_lock,
            "security_level": self.security_level,
            "isolation_attestation": self.isolation_attestation,
            "profile_cleanup": self.profile_cleanup,
            "child_env_keys": self.child_env_keys,
            "skills_staged": self.skills_staged,
            "protected_inputs": self.protected_inputs,
            "timeout_seconds": self.timeout_seconds,
            "retry_limit": self.retry_limit,
            "executions": self.executions,
            "prompt_sha256": self.prompt_sha256,
            "created_at": self.created_at, "started_at": self.started_at,
            "finished_at": self.finished_at,
            "exit_code": self.exit_code, "final_status": self.final_status,
            "token_usage": self.token_usage,
            "summary": self.summary,
            "history": self.history,
            "sandbox_note": "--cwd 只是工作目录，不是文件系统安全沙箱",
        }


class TaskRecorder:
    """task.json 落盘（终态后写入最终快照；过程快照按状态变化写入）。"""

    def __init__(self, task: GatewayTask):
        self.task = task
        self.path = task.workspace.root / "task.json"

    def save(self) -> Path:
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.task.to_json(), ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(self.path)
        return self.path

    @staticmethod
    def load(root: Path) -> dict | None:
        p = Path(root) / "task.json"
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None


# --------------------------------------------------------------------------- #
# process tree termination (Job Object + psutil + taskkill fallback)
# --------------------------------------------------------------------------- #

def _assign_job_object(pid: int):
    """Windows Job Object with KILL_ON_JOB_CLOSE；返回可关闭的句柄（关闭即杀树）。"""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [(n, wintypes.DWORD) for n in
                        ("ReadOperationCount", "WriteOperationCount",
                         "OtherOperationCount", "ReadTransferCount",
                         "WriteTransferCount", "OtherTransferCount")]

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
                        ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
                        ("LimitFlags", wintypes.DWORD),
                        ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t),
                        ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", wintypes.PVOID),
                        ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                        ("IoInfo", IO_COUNTERS),
                        ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
        JobObjectExtendedLimitInformation = 9
        hjob = k32.CreateJobObjectW(None, None)
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(hjob, JobObjectExtendedLimitInformation,
                                           ctypes.byref(info),
                                           ctypes.sizeof(info)):
            k32.CloseHandle(hjob)
            return None
        PROCESS_ALL_ACCESS = 0x1F0FFF
        hproc = k32.OpenProcess(PROCESS_ALL_ACCESS, False, wintypes.DWORD(pid))
        if not hproc:
            k32.CloseHandle(hjob)
            return None
        if not k32.AssignProcessToJobObject(hjob, hproc):
            k32.CloseHandle(hproc)
            k32.CloseHandle(hjob)
            return None
        k32.CloseHandle(hproc)
        return hjob
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# ArtifactCollector
# --------------------------------------------------------------------------- #

class ArtifactCollector:
    """扫描 output/：路径穿越/符号链接检查 → SHA256/大小/mtime → manifest.json。"""

    def __init__(self, workspace: TaskWorkspace):
        self.workspace = workspace

    def _safe_files(self) -> list[Path]:
        root = self.workspace.output_dir.resolve()
        out = []
        for cur, dirs, files in os.walk(root, followlinks=False):
            curp = Path(cur)
            for d in list(dirs):
                dp = curp / d
                if dp.is_symlink():
                    dirs.remove(d)          # 不跟随符号链接
            for f in files:
                fp = curp / f
                if fp.is_symlink():
                    continue
                try:
                    fp.resolve().relative_to(root)
                except ValueError:
                    continue                # 越界产物拒绝
                out.append(fp)
        return sorted(out)

    def collect(self) -> dict:
        files = []
        for fp in self._safe_files():
            st = fp.stat()
            files.append({
                "path": fp.relative_to(self.workspace.root).as_posix(),
                "bytes": st.st_size,
                "mtime": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                "sha256": sha256_file(fp),
            })
        manifest = {
            "schema": "oda.artifactmanifest/1",
            "task_id": self.workspace.task_id,
            "generated_at": _now(),
            "n_files": len(files),
            "files": files,
            "note": "仅收集 output/ 内产物；符号链接与越界路径被拒绝；"
                    "manifest 不等于验收成功",
        }
        (self.workspace.root / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
        return manifest


# --------------------------------------------------------------------------- #
# GatewayAgent (orchestrator)
# --------------------------------------------------------------------------- #

class GatewayAgent(QObject):
    statusChanged = Signal(str, str)        # task_id, status
    logLine = Signal(str, str, str)         # task_id, stream, line
    taskFinished = Signal(str)              # task_id

    def __init__(self, cli_spec: CliSpec | None = None, parent=None,
                 max_prompt_chars: int = 20000):
        super().__init__(parent)
        self._cli_spec = cli_spec
        self.max_prompt_chars = max_prompt_chars
        self.tasks: dict[str, GatewayTask] = {}

    @property
    def cli_spec(self) -> CliSpec | None:
        """惰性解析：MainWindow 构造不再阻塞（--version 探测有秒级开销）。"""
        if self._cli_spec is None:
            self._cli_spec = CliResolver.resolve()
        return self._cli_spec

    # ---- lifecycle ------------------------------------------------------- #
    def start_task(self, project_dir: Path, project_id: str, prompt: str, *,
                   mode: str = "plan", timeout_seconds: int = 600,
                   retry_limit: int = 0, contract_revision: int | None = None,
                   prompt_compilation_id: str = "", task_id: str | None = None,
                   level: str = LEVEL_L0_READ_ONLY,
                   disallowed_tools: list[str] | None = None,
                   input_files: list[Path] | None = None,
                   provider=None, profile=None, profile_manager=None,
                   require_model_lock: bool = False,
                   skills_dir: Path | None = None,
                   protected_input_names: list[str] | None = None,
                   isolation_attestation: dict | None = None) -> GatewayTask:
        if not self.cli_spec:
            raise RuntimeError("Z Code CLI 不可用（未找到 node/zcode.cjs）")
        if mode not in EXECUTION_MODES:
            raise ValueError(f"执行模式必须显式指定且合法：{EXECUTION_MODES}")
        # ---- 安全门禁（P3-2 §六）----
        if level not in EXECUTION_LEVELS:
            raise ValueError(f"未知执行等级：{level}")
        if level == LEVEL_L0_READ_ONLY:
            if mode != "plan":
                raise ValueError("L0 只读等级仅允许 plan 模式（写入需要 L1/L2 + OS 隔离验证）")
            disallowed_tools = list(L0_DISALLOWED_TOOLS)   # 清单固定，防部分禁用绕过
        elif level == LEVEL_L1_ASSET_PROTECTED:
            # P3-9：资产保护级。必须显式提供已验证的隔离证明与固定拒绝清单；
            # Bash 必须被禁（否则可通过命令行改 ACL/越界写入）。
            if mode != "edit":
                raise ValueError("L1_ASSET_PROTECTED 仅允许 edit 模式")
            if not disallowed_tools:
                raise ValueError("L1_ASSET_PROTECTED 必须显式提供 disallowed_tools")
            missing = [t for t in ("Bash", "NotebookEdit", "Agent")
                       if t not in disallowed_tools]
            if missing:
                raise ValueError(f"L1_ASSET_PROTECTED 必须禁用工具：{missing}")
            att = isolation_attestation or {}
            if not att.get("asset_protection_verified"):
                raise RuntimeError(
                    "L1_ASSET_PROTECTED 已禁用：缺少已验证的资产保护证明"
                    "（不得把普通 ACL 声明为 OS 沙箱）")
            if not att.get("protected_roots"):
                raise ValueError("隔离证明必须包含 protected_roots")
        else:
            if not ISOLATION_VERIFIED:
                raise RuntimeError(
                    f"{level} 已禁用：OS 级隔离尚未验证（风险 #24）。"
                    "启用前必须完成 P3-2 Phase D 推荐方案的落地与验证。")
            if not disallowed_tools:
                raise ValueError(f"{level} 必须显式提供 disallowed_tools 清单")
        if len(prompt) > self.max_prompt_chars:
            raise ValueError(f"提示词超长（{len(prompt)} > {self.max_prompt_chars}）")
        task_id = task_id or f"run_{datetime.now().strftime('%Y%m%d_%H%M%S')}_" \
                             f"{hashlib.sha256(prompt.encode()).hexdigest()[:8]}"
        # 相对路径会让 --cwd 变相对、产物落进嵌套目录——入口一律解析为绝对路径
        project_dir = Path(project_dir).resolve()
        ws = TaskWorkspace(project_dir, task_id)
        self._profile_manager = profile_manager
        task = GatewayTask(task_id, project_id, ws, prompt, mode, timeout_seconds,
                           cli_version=self.cli_spec.version,
                           cli_entry_sha256=self.cli_spec.entry_sha256,
                           contract_revision=contract_revision,
                           prompt_compilation_id=prompt_compilation_id,
                           retry_limit=retry_limit, level=level,
                           disallowed_tools=disallowed_tools,
                           provider=provider, profile=profile,
                           require_model_lock=require_model_lock)
        task.isolation_attestation = isolation_attestation or {}
        task.security_level = ("ASSET_PROTECTION"
                               if level == LEVEL_L1_ASSET_PROTECTED
                               else ("READ_ONLY" if level == LEVEL_L0_READ_ONLY
                                     else "UNVERIFIED"))
        ws.write_prompt(prompt)
        # P3-3：只把本次实验所需输入放入任务目录（脱敏、哈希可复核）
        protected: list[dict] = []
        for src_file in (input_files or []):
            src_file = Path(src_file)
            if src_file.exists():
                dst = ws.input_dir / src_file.name
                shutil.copy2(src_file, dst)
                if src_file.name in (protected_input_names or []):
                    protected.append({"name": src_file.name,
                                      "sha256": sha256_file(dst)})
        task.protected_inputs = protected
        # P3-8：Arena Skill 显式暂存到任务 cwd（项目级 Skill 严格 cwd 作用域，
        # 不能依赖祖先继承）。只复制目录，不跟随符号链接，记录哈希供核对。
        if skills_dir is not None:
            task.skills_staged = stage_skills(Path(skills_dir),
                                              ws.root / ".agents" / "skills")
        self.tasks[task_id] = task
        TaskRecorder(task).save()

        proc = QProcess(self)
        task.proc = proc
        proc.setProgram(self.cli_spec.exe)
        proc.setArguments(self.cli_spec.argv(prompt, ws.root, task.mode,
                                             disallowed_tools=task.disallowed_tools))
        proc.setWorkingDirectory(str(ws.root))
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        # P3-6/P3-8：Provider/Profile 环境只注入子进程，绝不改 os.environ；
        # 白名单构造（不含宿主 ZCODE_SESSION_ID 等状态）。
        if profile is not None:
            from PySide6.QtCore import QProcessEnvironment
            env = QProcessEnvironment()
            child_env = build_child_environment(profile.env_vars())
            for key, val in child_env.items():
                env.insert(key, val)
            task.child_env_keys = sorted(child_env)
            proc.setProcessEnvironment(env)

        out_log = open(ws.stdout_log, "ab")
        err_log = open(ws.stderr_log, "ab")

        def _out():
            data = bytes(proc.readAllStandardOutput())
            out_log.write(data)
            out_log.flush()
            for line in data.decode("utf-8", "replace").splitlines():
                self.logLine.emit(task_id, "stdout", line)

        def _err():
            data = bytes(proc.readAllStandardError())
            err_log.write(data)
            err_log.flush()
            for line in data.decode("utf-8", "replace").splitlines():
                self.logLine.emit(task_id, "stderr", line)

        proc.readyReadStandardOutput.connect(_out)
        proc.readyReadStandardError.connect(_err)

        def _finish(code, _status):
            out_log.close()
            err_log.close()
            self._on_finished(task, int(code))

        proc.finished.connect(_finish)
        def _on_proc_error(err):
            err_log.write((chr(10) + '[QProcess error] ' + str(err) + chr(10)).encode('utf-8'))
            err_log.flush()
            # P3-6: 启动失败必须立即终态 FAILED 并清理（finished 不会到来）
            if err == QProcess.ProcessError.FailedToStart and \
                    task.final_status not in TERMINAL_STATUSES:
                task.transition(STATUS_FAILED, '启动失败：' + proc.errorString())
                task.finished_at = _now()
                self._finalize_profile(task)
                TaskRecorder(task).save()
                self.statusChanged.emit(task.task_id, STATUS_FAILED)
                self.taskFinished.emit(task.task_id)

        proc.errorOccurred.connect(_on_proc_error)

        # Job Object：句柄保存在任务上，取消/超时时 CloseHandle 即杀树
        task.job_handle = _assign_job_object(proc.processId()) if \
            proc.processId() else None

        task.transition(STATUS_RUNNING, f"started pid={proc.processId()} mode={mode}")
        task.started_at = _now()
        task.executions += 1
        TaskRecorder(task).save()
        self.statusChanged.emit(task_id, STATUS_RUNNING)

        # 超时检测（不自动重试）
        QTimer.singleShot(task.timeout_seconds * 1000, lambda: self._on_timeout(task))
        proc.start()
        task.pid = int(proc.processId() or 0)
        return task

    # ---- cancel ---------------------------------------------------------- #
    def cancel_task(self, task_id: str) -> dict:
        task = self.tasks.get(task_id)
        if not task:
            raise KeyError(task_id)
        if task.final_status in TERMINAL_STATUSES:
            return {"ok": False, "reason": f"任务已是终态 {task.final_status}"}
        task.transition(STATUS_CANCEL_REQUESTED, "cancel requested")
        self.statusChanged.emit(task_id, STATUS_CANCEL_REQUESTED)
        info = {"pid": None, "job_object_closed": False, "tree": {}}
        pid = task.proc.processId() if task.proc else 0
        info["pid"] = pid
        # 1) Job Object 句柄关闭 → 内核级杀树
        if task.job_handle:
            try:
                import ctypes
                ctypes.WinDLL("kernel32").CloseHandle(task.job_handle)
                info["job_object_closed"] = True
            except Exception:
                pass
            task.job_handle = None
        # 2) psutil 树杀 + taskkill /T 回退
        if pid:
            info["tree"] = kill_process_tree(pid)
        # 3) 核验：主进程退出、无残留 CLI 工作进程
        time.sleep(0.4)
        info["residue_verified_gone"] = not info.get("tree", {}).get("residue") \
            if info.get("tree") else True
        if task.proc:
            task.proc.kill()
            task.proc.waitForFinished(3000)
        if task.final_status in (STATUS_RUNNING, STATUS_CANCEL_REQUESTED):
            task.transition(STATUS_CANCELLED,
                            f"cancelled; tree={info.get('tree', {}).get('killed', [])}; "
                            f"residue={info.get('tree', {}).get('residue', [])}")
            self.statusChanged.emit(task_id, STATUS_CANCELLED)
        task.finished_at = _now()
        self._finalize_profile(task)
        TaskRecorder(task).save()
        self.taskFinished.emit(task_id)
        return info

    # ---- internal -------------------------------------------------------- #
    def _on_timeout(self, task: GatewayTask):
        if task.final_status in TERMINAL_STATUSES:
            return
        task.transition(STATUS_CANCEL_REQUESTED, f"timeout after {task.timeout_seconds}s")
        pid = task.proc.processId() if task.proc else 0
        if task.job_handle:
            try:
                import ctypes
                ctypes.WinDLL("kernel32").CloseHandle(task.job_handle)
            except Exception:
                pass
            task.job_handle = None
        if pid:
            kill_process_tree(pid)
        if task.proc:
            task.proc.kill()
            task.proc.waitForFinished(3000)
        if task.final_status != STATUS_TIMED_OUT:
            task.transition(STATUS_TIMED_OUT, f"killed after {task.timeout_seconds}s")
        task.finished_at = _now()
        self._finalize_profile(task)
        TaskRecorder(task).save()
        self.statusChanged.emit(task.task_id, STATUS_TIMED_OUT)
        self.taskFinished.emit(task.task_id)

    def _finalize_profile(self, task: GatewayTask):
        """P3-6：回读实际模型 → 清理临时 provider 配置（幂等）。"""
        if getattr(task, "_profile_finalized", False):
            return
        task._profile_finalized = True
        profile = getattr(task, "profile", None)
        manager = getattr(self, "_profile_manager", None)
        provider = getattr(task, "provider", None)
        if profile is None:
            return
        if manager is not None and provider is not None:
            try:
                actual = manager.read_model_from_rollout(profile.group)
                task.model_check = manager.check_model(
                    provider.provider_id, provider.model_id, actual)
            except Exception as exc:  # noqa: BLE001
                task.model_check = {"match": None, "status": "UNAVAILABLE",
                                    "detail": str(exc)[:200]}
        if manager is not None:
            try:
                task.profile_cleanup = manager.cleanup(profile.group)
            except Exception as exc:  # noqa: BLE001
                task.profile_cleanup = {"removed": False, "error": str(exc)[:200]}

    def _on_finished(self, task: GatewayTask, code: int):
        if task.final_status in TERMINAL_STATUSES or \
                task.final_status == STATUS_CANCEL_REQUESTED:
            return                      # 取消/超时路径负责收尾，这里不覆盖
        task.exit_code = code
        # 解析 --json 汇总（stdout 最后一行 JSON 优先）
        summary = {}
        usage = {"status": "unavailable"}
        try:
            raw = task.workspace.stdout_log.read_text(encoding="utf-8", errors="replace")
            candidates = [raw]
            # 真实 CLI 的 --json 是多行美化输出；也兼容单行与带前缀日志的形态
            for i, line in enumerate(raw.splitlines()):
                if line.strip().startswith("{"):
                    candidates.append("\n".join(raw.splitlines()[i:]))
            for cand in reversed(candidates):
                cand = cand.strip()
                if not cand.startswith("{"):
                    continue
                try:
                    data = json.loads(cand)
                except ValueError:
                    continue
                if isinstance(data, dict) and ("sessionId" in data or "usage" in data
                                               or "response" in data):
                    summary = data
                    u = data.get("usage") or {}
                    if u:
                        usage = {"status": "reported", **u}
                    break
        except OSError:
            pass
        task.summary = summary
        task.token_usage = usage
        task.finished_at = _now()
        # P3-8：先回读实际模型并清理临时配置，再做终态判定（模型门可阻断成功）
        self._finalize_profile(task)
        gate = (task.model_check or {}).get("status", MODEL_UNVERIFIABLE)
        if code == 0 and task.require_model_lock and gate != MODEL_MATCH:
            task.transition(STATUS_FAILED,
                            f"model gate blocked: {gate} "
                            f"({(task.model_check or {}).get('detail', '')})")
        elif code == 0:
            task.transition(STATUS_SUCCEEDED, f"exit=0 usage={usage.get('status')}")
        else:
            task.transition(STATUS_FAILED, f"exit={code}")
        try:
            ArtifactCollector(task.workspace).collect()
        except Exception as exc:  # noqa: BLE001 — 收集失败不影响状态
            task.history.append({"time": _now(), "status": "manifest_error",
                                 "detail": str(exc)[:200]})
        TaskRecorder(task).save()
        self.statusChanged.emit(task.task_id, task.final_status)
        self.taskFinished.emit(task.task_id)

    # ---- crash recovery --------------------------------------------------- #
    def recover_orphans(self, project_dir: Path) -> list[str]:
        """启动时扫描：RUNNING 但进程已死 → INTERRUPTED（终态，不自动续跑）。"""
        recovered = []
        runs = Path(project_dir) / "AgentRuns"
        if not runs.exists():
            return recovered
        for d in sorted(runs.iterdir()):
            if not d.is_dir():
                continue
            data = TaskRecorder.load(d)
            if not data or data.get("final_status") != STATUS_RUNNING:
                continue
            pid = None
            for h in reversed(data.get("history") or []):
                if "pid=" in str(h.get("detail", "")):
                    pid = int(str(h["detail"]).split("pid=")[1].split(" ")[0])
                    break
            alive = False
            if pid and psutil is not None:
                try:
                    psutil.Process(pid)
                    alive = True
                except psutil.NoSuchProcess:
                    alive = False
            if alive:
                continue                # 真还在跑（不属于本进程管理，不动它）
            data["final_status"] = STATUS_INTERRUPTED
            data["finished_at"] = _now()
            data["history"].append({"time": _now(), "status": STATUS_INTERRUPTED,
                                    "detail": "process died before completion (recovered)"})
            (d / "task.json").write_text(json.dumps(data, ensure_ascii=False, indent=1),
                                         encoding="utf-8")
            recovered.append(data["task_id"])
        return recovered
