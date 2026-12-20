# -*- coding: utf-8 -*-
"""Process-tree termination shared by ingest and Agent execution.

Kept outside ``agent_gateway`` so the desktop ingest path does not import the
Agent gateway just to stop a child process (no reverse dependency).
"""
from __future__ import annotations

import subprocess

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None


def kill_process_tree(pid: int) -> dict:
    """psutil 树杀（子→父），taskkill /F /T 作为回退；返回核验信息。"""
    info = {"pid": pid, "psutil": psutil is not None, "killed": [], "residue": []}
    if psutil is not None:
        try:
            parent = psutil.Process(pid)
            children = parent.children(recursive=True)
            for ch in children:
                try:
                    ch.kill()
                    info["killed"].append(ch.pid)
                except psutil.NoSuchProcess:
                    pass
            try:
                parent.kill()
                info["killed"].append(pid)
            except psutil.NoSuchProcess:
                pass
            _, alive = psutil.wait_procs(children + [parent], timeout=8)
            info["residue"] = [p.pid for p in alive]
        except psutil.NoSuchProcess:
            info["residue"] = []
            return info
        except Exception as exc:  # noqa: BLE001
            info["error"] = str(exc)
    # 回退/兜底：taskkill /F /T（Phase 0 已验证）
    try:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                       capture_output=True, timeout=20)
    except Exception as exc:  # noqa: BLE001
        info["taskkill_error"] = str(exc)
    # 残留核验（psutil 终判）
    if psutil is not None:
        residue = []
        try:
            for p in psutil.process_iter(["pid", "name"]):
                if p.info["pid"] == pid:
                    residue.append(pid)
        except Exception:
            pass
        info["residue"] = sorted(set(info.get("residue", [])) | set(residue))
    return info
