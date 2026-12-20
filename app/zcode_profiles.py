# -*- coding: utf-8 -*-
"""ZCode Profile Manager（P3-6 Phase D/E）。

目录：
  <root>/profiles/<G>/{home,database,config,workspace,logs}
  <root>/templates/  <root>/manifests/  <root>/logs/

每个 Profile 拥有独立 HOME / .zcode/cli / provider 配置 / rollout / session / 工作区；
四组共享同一 ODA Provider 配置来源（同一 provider/model），但不共享运行状态。

密钥生命周期（Phase E）：
  prepare_for_run() 写 personal 配置（ACL 限当前用户）→ 运行 → cleanup() 删除并核验；
  启动时 cleanup_stale() 只清理本 root 下超龄的临时配置，绝不触碰其他任务/Profile。
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import config
from .provider import OdaProvider
from .zcode_adapter import ZCodeProviderAdapter

GROUPS = ("G0", "G1", "G2", "G3")
# P3-8 模型锁定三态（统一状态，不再使用 MATCH/UNAVAILABLE 旧字符串）
MODEL_MATCH = "MODEL_MATCH"
MODEL_MISMATCH = "MODEL_MISMATCH"
MODEL_UNVERIFIABLE = "MODEL_UNVERIFIABLE"
# P3-7：允许 Arena 之外的单次验证 Profile（如 P37_live_probe），仍需安全命名。
CUSTOM_GROUP_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_\-]{1,31}$")


@dataclass
class ZCodeProfile:
    group: str
    root: Path
    home: Path
    database: Path
    config: Path
    workspace: Path
    logs: Path
    adapter: ZCodeProviderAdapter | None = None
    personal_config: Path | None = None
    env: dict | None = None

    def env_vars(self) -> dict[str, str]:
        """CLI 子进程环境（仅这些键；调用方负责与白名单基础环境合并）。"""
        env = {
            # The CLI has its own HOME and LOCALAPPDATA, but its design tools
            # must still resolve the shared prescription index and ZOS scratch.
            "ODA_ROOT": str(config.ODA_ROOT),
            "USERPROFILE": str(self.home),
            "HOME": str(self.home),
            "APPDATA": str(self.home / "AppData" / "Roaming"),
            "LOCALAPPDATA": str(self.home / "AppData" / "Local"),
            "TEMP": str(self.home / "AppData" / "Local" / "Temp"),
            "TMP": str(self.home / "AppData" / "Local" / "Temp"),
            "ZCODE_DATA_BASE_DIR": str(self.database),
        }
        env.update(self.env or {})
        return env

    def to_json(self) -> dict:
        return {
            "group": self.group,
            "home": str(self.home),
            "database": str(self.database),
            "config": str(self.config),
            "workspace": str(self.workspace),
            "logs": str(self.logs),
            "provider_config_present": bool(self.personal_config and
                                            Path(self.personal_config).exists()),
        }


class ZCodeProfileManager:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.profiles_dir = self.root / "profiles"
        self.manifests_dir = self.root / "manifests"

    # ------------------------------------------------------------------ #
    def profile(self, group: str) -> ZCodeProfile:
        if group not in GROUPS and not CUSTOM_GROUP_RE.match(group or ""):
            raise ValueError(f"未知实验组：{group}（允许 {GROUPS} 或安全自定义名）")
        base = self.profiles_dir / group
        prof = ZCodeProfile(
            group=group, root=base,
            home=base / "home", database=base / "database",
            config=base / "config", workspace=base / "workspace",
            logs=base / "logs",
        )
        return prof

    def ensure(self, group: str) -> ZCodeProfile:
        prof = self.profile(group)
        for d in (prof.home, prof.database, prof.config, prof.workspace, prof.logs,
                  prof.home / "AppData" / "Local" / "Temp"):
            d.mkdir(parents=True, exist_ok=True)
        (prof.home / ".zcode" / "cli").mkdir(parents=True, exist_ok=True)
        return prof

    def prepare_for_run(self, group: str, provider: OdaProvider,
                        api_key: str, preset: str | None = None,
                        provider_display_name: str | None = None,
                        api_format: str = "openai-chat-completions") -> ZCodeProfile:
        """为一次运行准备 profile + 临时 provider 配置。"""
        prof = self.ensure(group)
        adapter = ZCodeProviderAdapter.for_preset(
            provider, api_key, preset=preset,
            provider_display_name=provider_display_name,
            api_format=api_format)
        result = adapter.write(prof.config)
        prof.adapter = adapter
        prof.personal_config = result.personal_path
        prof.env = result.env
        self._write_manifest(prof, result, provider)
        return prof

    def _write_manifest(self, prof: ZCodeProfile, result, provider: OdaProvider):
        self.manifests_dir.mkdir(parents=True, exist_ok=True)
        manifest = {
            "schema": "oda.zcode_profile/1",
            "group": prof.group,
            "prepared_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "provider": provider.to_json(),          # 不含密钥
            "config_sha256": result.config_sha256,
            "builtin_sha256": result.builtin_sha256,
            "warnings": result.warnings,
            "paths": prof.to_json(),
        }
        path = self.manifests_dir / f"profile_{prof.group}.json"
        path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1),
                        encoding="utf-8")

    # ------------------------------------------------------------------ #
    def cleanup(self, group: str) -> dict:
        """删除本 Profile 的临时 provider 配置并核验（绝不触碰他人）。"""
        prof = self.profile(group)
        target = prof.personal_config or (prof.config / "provider_config.json")
        existed = Path(target).exists()
        removed = False
        error = ""
        if existed:
            try:
                Path(target).unlink()
                removed = True
            except OSError as exc:
                error = str(exc)
        exists_after = Path(target).exists()
        return {"group": group, "target": str(target), "existed": existed,
                "removed": removed, "exists_after": exists_after, "error": error}

    def cleanup_stale(self, max_age_seconds: int = 3600) -> list[dict]:
        """启动时清理本 root 下超龄的临时 provider 配置（只针对我们的 profiles）。"""
        removed = []
        if not self.profiles_dir.exists():
            return removed
        now = time.time()
        for prof_dir in self.profiles_dir.iterdir():
            if not prof_dir.is_dir():
                continue
            for cfg in (prof_dir / "config").glob("provider_config.json"):
                try:
                    age = now - cfg.stat().st_mtime
                except OSError:
                    continue
                if age >= max_age_seconds:
                    try:
                        cfg.unlink()
                        removed.append({"path": str(cfg), "age_s": round(age)})
                    except OSError:
                        pass
        return removed

    # ------------------------------------------------------------------ #
    def read_model_from_rollout(self, group: str) -> dict:
        """回读最近一次会话的**全部**模型证据（P3-8）。

        两条通道分开记录，不互相冒充：
        * envelope：rollout 行首 `model.providerId/modelId` = 请求路由/会话模型；
        * upstream：`response.modelId` = 上游服务实际返回的模型身份。
        模型可能使用路由别名，上游返回不同模型名称时，别名映射必须显式
        记录（alias_mapped），不得把 envelope 当成上游身份。
        """
        prof = self.profile(group)
        rollout = prof.home / ".zcode" / "cli" / "rollout"
        if not rollout.exists():
            return {"available": False, "reason": "该 Profile 无 rollout（未运行或 CLI 未写入）"}
        files = sorted(rollout.glob("model-io-*.jsonl"), key=lambda p: p.stat().st_mtime)
        if not files:
            return {"available": False, "reason": "rollout 目录为空"}
        envelopes: list[dict] = []
        upstreams: list[str] = []
        usage_totals = {"inputTokens": 0, "outputTokens": 0, "modelRequestCount": 0}
        try:
            lines = files[-1].read_text(encoding="utf-8", errors="replace").splitlines()
            for line in lines:
                if not line.strip():
                    continue
                rec = json.loads(line)
                model = rec.get("model") or {}
                envelopes.append({"provider_id": model.get("providerId"),
                                  "model_id": model.get("modelId")})
                resp = rec.get("response") or {}
                if resp.get("modelId"):
                    upstreams.append(str(resp["modelId"]))
                usage = resp.get("usage") or {}
                for key in usage_totals:
                    usage_totals[key] += int(usage.get(key) or 0)
        except (OSError, ValueError):
            return {"available": False, "reason": "rollout 不可解析"}
        if not envelopes:
            return {"available": False, "reason": "rollout 无有效记录"}
        return {"available": True, "session": files[-1].name,
                "provider_id": envelopes[0]["provider_id"],
                "model_id": envelopes[0]["model_id"],
                "envelopes": envelopes,
                "upstream_models": upstreams,
                "upstream_model_id": upstreams[0] if upstreams else None,
                "request_count": len(envelopes),
                "usage": usage_totals}

    @staticmethod
    def check_model(expected_provider: str, expected_model: str,
                    actual: dict) -> dict:
        """P3-8 统一三态门：MODEL_MATCH / MODEL_MISMATCH / MODEL_UNVERIFIABLE。

        MODEL_MATCH 的完整条件（缺一不可）：
          1. 每条 rollout 的 envelope provider/model 都等于预期；
          2. 上游 response.modelId 可回读且整个会话唯一；
          3. 上游与预期别名不同时如实标记 alias_mapped=true（不冒充为预期模型）。
        UNVERIFIABLE = 无法回读（Fake CLI/rollout 缺失/上游未返回身份），不得当成功。
        """
        if not actual.get("available"):
            return {"match": None, "status": MODEL_UNVERIFIABLE,
                    "detail": actual.get("reason", "")}
        envelopes = actual.get("envelopes") or [{
            "provider_id": actual.get("provider_id"),
            "model_id": actual.get("model_id")}]
        wrong = [e for e in envelopes if (e.get("provider_id") != expected_provider
                                          or e.get("model_id") != expected_model)]
        if wrong:
            return {"match": False, "status": MODEL_MISMATCH,
                    "expected": f"{expected_provider}/{expected_model}",
                    "detail": f"envelope 不一致 {len(wrong)}/{len(envelopes)}：{wrong[0]}"}
        upstreams = actual.get("upstream_models") or []
        if not upstreams:
            return {"match": None, "status": MODEL_UNVERIFIABLE,
                    "expected": f"{expected_provider}/{expected_model}",
                    "detail": "上游未返回 modelId（无法验证实际模型身份）"}
        unique = sorted(set(upstreams))
        if len(unique) > 1:
            return {"match": False, "status": MODEL_MISMATCH,
                    "expected": f"{expected_provider}/{expected_model}",
                    "detail": f"同一会话出现多个上游模型：{unique}"}
        upstream = unique[0]
        return {"match": True, "status": MODEL_MATCH,
                "expected": f"{expected_provider}/{expected_model}",
                "upstream_model_id": upstream,
                "alias_mapped": upstream != expected_model,
                "detail": f"envelope {expected_provider}/{expected_model}，"
                          f"上游 {upstream}"
                          + ("（别名映射）" if upstream != expected_model else "")}

    @staticmethod
    def cross_group_consistency(checks: dict[str, dict]) -> dict:
        """四组一致性：全部 MODEL_MATCH 且上游模型唯一。"""
        statuses = {g: (c or {}).get("status") for g, c in checks.items()}
        upstreams = {g: (c or {}).get("upstream_model_id") for g, c in checks.items()}
        ok = bool(checks) and all(s == MODEL_MATCH for s in statuses.values()) \
            and len(set(upstreams.values())) == 1
        return {"consistent": ok, "statuses": statuses, "upstream_models": upstreams,
                "upstream_model_id": (list(set(upstreams.values()))[0]
                                      if ok else None)}
