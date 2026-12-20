# -*- coding: utf-8 -*-
"""Asset protection: immutable seed copies, writable candidate directories.

This is *file-level* asset protection (read-only attribute + hash), not an OS
sandbox.  The two claims are kept separate:
    ASSET_PROTECTION_VERIFIED   -> protected copy cannot be overwritten by the workflow
    OS_SANDBOX_VERIFIED         -> always False
"""
from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path


class AssetError(RuntimeError):
    pass


def sha256(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def protect_readonly(path: str | Path) -> dict:
    p = Path(path)
    if not p.exists():
        raise AssetError(f"资产不存在：{p}")
    digest = sha256(p)
    os.chmod(p, stat.S_IREAD)
    return {"path": str(p), "sha256": digest,
            "claim": "ASSET_PROTECTION_VERIFIED",
            "os_sandbox_verified": False,
            "mechanism": "read-only file attribute + SHA256"}


def verify_readonly(path: str | Path, expected_sha: str) -> dict:
    p = Path(path)
    if not p.exists():
        raise AssetError(f"资产缺失：{p}")
    actual = sha256(p)
    if actual != expected_sha:
        raise AssetError(f"资产哈希变化：{actual} != {expected_sha}")
    writable = os.access(p, os.W_OK)
    return {"path": str(p), "sha256": actual, "writable": writable,
            "asset_protection_verified": not writable,
            "os_sandbox_verified": False}


def ensure_writable_dir(path: str | Path) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    if not os.access(p, os.W_OK):
        raise AssetError(f"候选目录不可写：{p}")
    return p
