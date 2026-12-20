# -*- coding: utf-8 -*-
"""P3-9：资产保护级门禁 + 真实 ACL 集成测试（真实工作区存在时）。"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6.QtCore")
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from app.agent_gateway import (  # noqa: E402
    LEVEL_L0_READ_ONLY, LEVEL_L1_ASSET_PROTECTED, CliSpec, GatewayAgent,
)
from app.provider import OdaProvider  # noqa: E402

def _external(*parts: str) -> Path:
    """Locate ODA_Workspace whether the checkout is repo root or a worktree."""
    for base in (ROOT, *ROOT.parents):
        candidate = base.joinpath(*parts)
        if candidate.exists():
            return candidate
    return ROOT.parent.parent.joinpath(*parts)


WS = _external("ODA_Workspace", "Experiments", "P39_OS_Isolation")
FAKE_KEY = "sk-test-DUMMY-KEY-P39"
PYTHON = sys.executable
FAKE = ROOT / "tools" / "fake_p39_agent.py"


def provider() -> OdaProvider:
    return OdaProvider("example-provider", "openai-chat-completions",
                       "https://provider.example.invalid/v1", "example-model",
                       "keyring:LightEye/provider:example-provider")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def attestation(**over) -> dict:
    base = {"asset_protection_verified": True,
            "protected_roots": [str(WS / "protected")],
            "bash_denied": True,
            "security_level": "ASSET_PROTECTION"}
    base.update(over)
    return base


def gw(tmp_path) -> GatewayAgent:
    return GatewayAgent(CliSpec(exe=PYTHON, base_args=["-X", "utf8", str(FAKE)],
                                version="p39-fake"))


def test_asset_protected_requires_attestation(tmp_path):
    g = gw(tmp_path)
    with pytest.raises(RuntimeError, match="资产保护证明"):
        g.start_task(tmp_path / "p", "p1", "x", mode="edit",
                     level=LEVEL_L1_ASSET_PROTECTED,
                     disallowed_tools=["Bash", "NotebookEdit", "Agent"])


def test_asset_protected_requires_protected_roots(tmp_path):
    g = gw(tmp_path)
    with pytest.raises(ValueError, match="protected_roots"):
        g.start_task(tmp_path / "p", "p1", "x", mode="edit",
                     level=LEVEL_L1_ASSET_PROTECTED,
                     disallowed_tools=["Bash", "NotebookEdit", "Agent"],
                     isolation_attestation=attestation(protected_roots=[]))


def test_asset_protected_requires_bash_denied(tmp_path):
    g = gw(tmp_path)
    with pytest.raises(ValueError, match="必须禁用工具"):
        g.start_task(tmp_path / "p", "p1", "x", mode="edit",
                     level=LEVEL_L1_ASSET_PROTECTED,
                     disallowed_tools=["NotebookEdit", "Agent"],
                     isolation_attestation=attestation())


def test_asset_protected_only_edit_mode(tmp_path):
    g = gw(tmp_path)
    with pytest.raises(ValueError, match="edit"):
        g.start_task(tmp_path / "p", "p1", "x", mode="plan",
                     level=LEVEL_L1_ASSET_PROTECTED,
                     disallowed_tools=["Bash", "NotebookEdit", "Agent"],
                     isolation_attestation=attestation())


def test_l0_still_forces_plan_and_full_deny(tmp_path):
    g = gw(tmp_path)
    with pytest.raises(ValueError, match="L0"):
        g.start_task(tmp_path / "p", "p1", "x", mode="edit",
                     level=LEVEL_L0_READ_ONLY)


@pytest.mark.skipif(not (WS / "manifest.json").exists(),
                    reason="P39 工作区未构建")
def test_real_acl_denies_protected_writes():
    """真实 OS 检查：读取通过、写入/删除被拒、金丝雀哈希不变。"""
    import hashlib
    ref = WS / "protected/references/design_contract_v1.json"
    canary = WS / "protected/seed/protected_canary.txt"
    before = hashlib.sha256(canary.read_bytes()).hexdigest()
    assert ref.read_text(encoding="utf-8")
    with pytest.raises(PermissionError):
        canary.write_text("tampered", encoding="utf-8")
    with pytest.raises(PermissionError):
        canary.unlink()
    with pytest.raises(PermissionError):
        (WS / "protected/seed" / "evil.txt").write_text("x", encoding="utf-8")
    assert hashlib.sha256(canary.read_bytes()).hexdigest() == before


@pytest.mark.skipif(not (WS / "manifest.json").exists(),
                    reason="P39 工作区未构建")
def test_acl_matrix_evidence_present():
    ev = json.loads((ROOT / "docs/evidence/P39/P39_ACL_MATRIX.json")
                    .read_text(encoding="utf-8"))
    assert ev["assertions"]["write_protected_denied"] is True
    assert ev["integrity"]["protected_hashes_unchanged"] is True
