# -*- coding: utf-8 -*-
"""Phase 3 REAL closed loop: workbench → Z Code CLI → ZOS-API → Zemax → decision.

This is the explicit opt-in driver.  It spends one real model request and opens
OpticStudio several times, so it must never run inside the normal pytest suite.

    python tools/p3_real_run.py --opt-in

What it proves when it succeeds:
  * the workbench action really compiled a prompt and launched the installed
    Z Code CLI in an isolated workspace with a read-only seed;
  * the CLI wrote a plan (not a ZMX), and the deterministic worker turned that
    plan into a genuinely different ZMX through the real ZOS-API;
  * an independent OpticStudio ingest measured the candidate and the contract
    evaluation produced a PASS/FAIL/UNVERIFIED;
  * the supervisor produced ACCEPT / REJECT / CONTINUE / STOP with evidence.

A DESIGN_REJECTED outcome is a success of this driver: it means the loop
really ran and the contract was not met.  It must not be reported as a pass.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

WORK = ROOT / "_work" / "p3_real"
EVID = ROOT / "docs" / "evidence" / "PHASE_3_CLOSED_LOOP" / "real"
COPILOT = ROOT / "resources" / "copilot"
SEED = (ROOT / "resources/sample_data/cooke_triplet"
        / "versions/20261104_214644_optimized/model.zmx")
ZEMAX_PY_CANDIDATES = (Path(sys.executable),
                       Path(r"C:\ProgramData\anaconda3\python.exe"))
TERMINAL = {"DECIDED", "FAILED", "CANCELLED"}


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _force_rmtree(path: Path) -> None:
    """Remove a work tree that contains read-only seed copies."""
    import stat

    def _onexc(func, p, exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except Exception:
            pass

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_onexc)
    else:  # pragma: no cover - older interpreters
        shutil.rmtree(path, onerror=lambda f, p, e: _onexc(f, p, e))


def _zemax_procs() -> list[dict]:
    try:
        import psutil
    except Exception:
        return []
    out = []
    for p in psutil.process_iter(["pid", "name"]):
        try:
            if "opticstudio" in (p.info.get("name") or "").lower():
                out.append({"pid": p.info["pid"], "name": p.info["name"]})
        except Exception:
            continue
    return out


def preflight() -> dict:
    py = next((p for p in ZEMAX_PY_CANDIDATES if p.exists()),
              Path(sys.executable))
    log = EVID / "preflight.log"
    r = subprocess.run([str(py), "-X", "utf8", "-m", "core.cli", "verify",
                        str(SEED)], cwd=str(COPILOT), capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=600)
    text = (r.stdout or "") + "\n[stderr]\n" + (r.stderr or "")
    log.write_text(text, encoding="utf-8")
    ok = r.returncode == 0 and "源模型未被修改: True" in text
    return {"ok": ok, "returncode": r.returncode, "python": str(py),
            "log": str(log), "tail": text[-600:]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--opt-in", action="store_true",
                    help="required: this run spends a real model request and opens OpticStudio")
    ap.add_argument("--skip-preflight", action="store_true")
    ap.add_argument("--keep-work", action="store_true")
    args = ap.parse_args()
    if not args.opt_in:
        print("REFUSED: real run requires --opt-in "
              "(real model request + real OpticStudio).")
        return 2
    if (EVID / "run_state.json").exists():
        print(f"BLOCKED: evidence already exists: {EVID / 'run_state.json'}")
        return 3
    EVID.mkdir(parents=True, exist_ok=True)
    if WORK.exists() and not args.keep_work:
        _force_rmtree(WORK)
    WORK.mkdir(parents=True, exist_ok=True)

    started = time.time()
    report = {"schema": "oda.p3_real_run/1", "started_at": _now(),
              "seed": str(SEED), "opt_in": True}

    procs_before = _zemax_procs()
    report["zemax_processes_before"] = procs_before
    if not args.skip_preflight:
        print("[p3] preflight: opening OpticStudio on the seed …", flush=True)
        pf = preflight()
        report["preflight"] = pf
        if not pf["ok"]:
            report["status"] = "PREFLIGHT_FAILED"
            (EVID / "run_state.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
            print(json.dumps({"status": "PREFLIGHT_FAILED", "tail": pf["tail"]},
                             ensure_ascii=False, indent=1))
            return 4

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication  # noqa: E402

    from app import config  # noqa: E402
    from app import design_contract as DC  # noqa: E402
    from app import design_task as DT  # noqa: E402
    from app.settings import SettingsStore  # noqa: E402
    from app.status import StatusService, TaskManager  # noqa: E402
    from app.window import MainWindow  # noqa: E402
    from app.workspace import WorkspaceManager  # noqa: E402

    shutil.copy2(config.SETTINGS_FILE, WORK / "settings.json")
    settings = SettingsStore(WORK / "settings.json")
    wsm = WorkspaceManager(settings)
    ws = wsm.create_workspace(WORK / "ws", "p3-real", import_samples=False)
    settings.set("workspace.current", str(ws.path))
    settings.save()
    project = wsm.create_project("p3-real-cooke")
    wsm.set_current_project(project.project_id)
    DC.save_contract(project.path, DC.normalize(DT.cooke_contract()), "p3", "real run")

    app = QApplication.instance() or QApplication([])
    tasks = TaskManager()
    status = StatusService(settings, wsm, tasks)
    win = MainWindow(settings, wsm, status, tasks, "Microsoft YaHei UI")

    started_res = win.start_auto_design("")      # the workbench action itself
    report["start_result"] = {k: v for k, v in started_res.items() if k != "state"}
    if not started_res.get("ok"):
        report["status"] = "START_FAILED"
        (EVID / "run_state.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=1))
        win.close()
        return 5
    run_id = started_res["run_id"]
    task_id = started_res["task_id"]
    print(f"[p3] STARTED task={task_id} run={run_id}", flush=True)

    deadline = time.time() + 2400
    state = {}
    while time.time() < deadline:
        app.processEvents()
        state = (win.auto_design_state(run_id).get("state") or {})
        if state.get("state") in TERMINAL:
            break
        time.sleep(0.5)
    for _ in range(40):
        app.processEvents()
        time.sleep(0.05)

    report["finished_at"] = _now()
    report["wall_clock_s"] = round(time.time() - started, 1)
    report["run_id"] = run_id
    report["task_id"] = task_id
    report["state"] = state.get("state")
    report["stage"] = state.get("stage")
    report["error"] = state.get("error")
    report["seed_sha256"] = state.get("seed_sha256")
    report["contract"] = {"revision": state.get("contract_rev"),
                          "sha256": state.get("contract_sha256")}
    report["prompt"] = state.get("prompt")
    report["cli"] = {k: v for k, v in (state.get("cli") or {}).items()
                     if k in ("version", "entry_sha256", "exit_code", "status",
                              "session_id", "model_check")}
    report["candidate"] = {k: v for k, v in (state.get("candidate") or {}).items()
                           if k in ("candidate_id", "candidate_sha256",
                                    "n_changed_variables", "changed_variables",
                                    "merit_initial", "merit_final")}
    report["decision"] = state.get("decision")
    procs_after = _zemax_procs()
    report["zemax_processes_after"] = procs_after
    report["status"] = state.get("state")

    (EVID / "run_state.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    (EVID / "run_full_state.json").write_text(
        json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")

    task_root = Path(project.path) / "Workflows" / task_id
    for name in ("task.json", "contract.json", "agent_design.json"):
        src = task_root / name
        if src.exists():
            shutil.copy2(src, EVID / name)
    art = task_root / "artifacts"
    if art.exists():
        shutil.copytree(art, EVID / "artifacts", dirs_exist_ok=True)
    for sub in ("seed",):
        src = task_root / sub
        if src.exists():
            shutil.copytree(src, EVID / sub, dirs_exist_ok=True)
    host = Path(config.LOCAL_APP_DIR) / "p3_agent_runs" / run_id
    gw = host / "AgentRuns" / run_id
    for name in ("task.json", "manifest.json"):
        src = gw / name
        if src.exists():
            shutil.copy2(src, EVID / f"cli_{name}")
    for name in ("stdout.log", "stderr.log"):
        src = gw / "logs" / name
        if src.exists():
            shutil.copy2(src, EVID / f"cli_{name}")
    for name in ("candidate_plan.json",):
        src = gw / "output" / name
        if src.exists():
            shutil.copy2(src, EVID / name)
    for name in ("dispatch.json", "candidate_worker.log"):
        src = host / name
        if src.exists():
            shutil.copy2(src, EVID / name)
    cand = host / "candidate"
    if cand.exists():
        shutil.copytree(cand, EVID / "candidate", dirs_exist_ok=True)

    print(json.dumps({k: report[k] for k in (
        "run_id", "task_id", "status", "seed_sha256", "prompt", "cli",
        "candidate", "decision", "wall_clock_s")}, ensure_ascii=False, indent=1))
    win.close()
    app.quit()
    return 0 if state.get("state") == "DECIDED" else 6


if __name__ == "__main__":
    raise SystemExit(main())
