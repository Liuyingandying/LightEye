# -*- coding: utf-8 -*-
"""Offline tests for ODA 2.1.3 engine compatibility / licensing-env guards."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "resources" / "copilot"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from app import optical_engines  # noqa: E402

OPTILAND_PY = optical_engines.find_optiland_python(None)
HAS_OPTILAND = bool(OPTILAND_PY and Path(OPTILAND_PY).exists()
                    and (ROOT / "tools" / "optiland_backend.py").exists())


def test_engine_status_open_source_fallback_when_zemax_disabled(monkeypatch):
    monkeypatch.setenv("ODA_DISABLE_ZEMAX", "1")
    st = optical_engines.engine_status(None, force=True)
    assert st["zemax"]["available"] is False
    assert "禁用" in st["zemax"]["reason"]
    assert st["optiland"]["available"] is True
    assert st["optiland"]["commercial_license_required"] is False
    assert st["recommended"] == "optiland"
    assert st["open_source_available"] is True
    assert "Optiland" in st["engine_label"]
    # Status-bar rendering must show the open-source engine label when selected.
    pytest.importorskip("PySide6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from app.widgets.status_bar import AppStatusBar
    bar = AppStatusBar("2.3.0")
    bar.update_snapshot({"workspace": {}, "project": {}, "zemax": {"installed": True},
                         "engines": st, "ai": {}, "task": None})
    assert "Optiland" in bar.zemax.value.text()
    assert "无需商业许可" in bar.zemax.toolTip()


def test_harness_engine_guidance_prompts_open_source_without_zemax():
    from app import harness_prompt
    env = {
        "zemax_available": False, "optiland_available": True,
        "optiland_python": "PY", "optiland_backend": "BACKEND.py",
        "engines": {"recommended": "optiland",
                    "zemax": {"available": False, "reason": "未检测到 OpticStudio 安装"},
                    "optiland": {"available": True, "version": "0.6.3"}},
    }
    text = harness_prompt._engine_guidance(env)
    assert "不可用" in text and "不要尝试启动 OpticStudio" in text
    assert "Optiland 开源后端可用" in text and "zimax" not in text
    assert "不得声称为 Zemax" in text
    prompt = harness_prompt.build_initial_prompt(
        project_name="P", project_id="p", project_path="p", workspace="w",
        user_request="design a lens", contract={"parameters": {}},
        environment=env, seed_info={})
    assert "Optiland 开源后端可用" in prompt
    assert '"engine"' in prompt
    assert "zemax_verified=false" in prompt
    # Backup/resume prompts must not force ZOS-API when unavailable.
    assert "Optiland 开源后端" in harness_prompt.build_resume_prompt(
        instruction="", workspace="w")


def test_harness_env_reports_engines_and_real_profile_markers(tmp_path, monkeypatch):
    monkeypatch.setenv("ODA_DISABLE_ZEMAX", "1")
    for k, v in (("USERPROFILE", tmp_path / "hp"), ("APPDATA", tmp_path / "ap"),
                 ("LOCALAPPDATA", tmp_path / "la"), ("TEMP", tmp_path / "t"),
                 ("TMP", tmp_path / "t"), ("HOME", tmp_path / "hp")):
        Path(v).mkdir(parents=True, exist_ok=True)
        monkeypatch.setenv(k, str(v))
    pytest.importorskip("PySide6.QtCore")
    from PySide6.QtWidgets import QApplication
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    from app.agent_gateway import CliSpec
    from app.harness_service import HarnessService

    class Env:
        def python_exe(self):
            return Path(sys.executable)

        def copilot_root(self):
            return ROOT / "resources" / "copilot"

    class Settings:
        data = {"ai.provider": "example-provider", "ai.model": "x",
                "ai.endpoint": "https://example.invalid/v1"}

        def get(self, k, d=None):
            return self.data.get(k, d)

    svc = HarnessService(Settings(), Env(),
                         cli_spec=CliSpec(exe=sys.executable,
                                          base_args=[str(ROOT / "tests/fake_harness_cli.py")],
                                          supports_protocol=False),
                         profile_root=tmp_path / "profiles")
    try:
        project = SimpleNamespace(path=tmp_path / "proj", project_id="p",
                                  name="P", kind="x")
        (tmp_path / "proj").mkdir()
        env = svc._env_dict(project, tmp_path / "ws")
        assert env["zemax_available"] is False
        assert env["optiland_available"] is True
        assert env["engine_recommended"] == "optiland"
        assert env["optiland_backend"].endswith("optiland_backend.py")
        assert env["engines"]["optiland"]["commercial_license_required"] is False
    finally:
        svc.shutdown()
    # The child environment builder must include ODA_REAL_* markers.
    src = (ROOT / "app" / "harness_service.py").read_text(encoding="utf-8")
    assert "ODA_REAL_USERPROFILE" in src or 'f"ODA_REAL_{_k}"' in src
    assert "restore_native_licensing_env" in (
        ROOT / "resources/copilot/core/zos_session.py").read_text(encoding="utf-8")


def test_zos_session_restores_native_ansys_env(monkeypatch, tmp_path):
    from core import zos_session as Z
    real_home = tmp_path / "real_home"
    real_appdata = tmp_path / "real_appdata"
    real_local = tmp_path / "real_local"
    real_temp = tmp_path / "real_temp"
    for p in (real_home, real_appdata, real_local, real_temp):
        p.mkdir()
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "isolated_home"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "isolated_appdata"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "isolated_local"))
    monkeypatch.setenv("TEMP", str(tmp_path / "isolated_temp"))
    monkeypatch.setenv("TMP", str(tmp_path / "isolated_temp"))
    monkeypatch.setenv("HOME", str(tmp_path / "isolated_home"))
    monkeypatch.setenv("ODA_REAL_USERPROFILE", str(real_home))
    monkeypatch.setenv("ODA_REAL_APPDATA", str(real_appdata))
    monkeypatch.setenv("ODA_REAL_LOCALAPPDATA", str(real_local))
    monkeypatch.setenv("ODA_REAL_TEMP", str(real_temp))
    monkeypatch.setenv("ODA_REAL_TMP", str(real_temp))
    monkeypatch.setenv("ODA_REAL_HOME", str(real_home))
    changed = Z.restore_native_licensing_env()
    assert changed["APPDATA"] == str(real_appdata)
    assert os.environ["USERPROFILE"] == str(real_home)
    assert os.environ["TEMP"] == str(real_temp)
    assert os.environ["LOCALAPPDATA"] == str(real_local)
    # Without markers nothing is changed.
    monkeypatch.delenv("ODA_REAL_APPDATA")
    before = os.environ["APPDATA"]
    Z.restore_native_licensing_env()
    assert os.environ["APPDATA"] == before


def test_zos_broker_ingest_client_sends_token_and_parses_response(monkeypatch):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from core import cli as core_cli
    seen = {}

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            seen["path"] = self.path
            seen["token"] = self.headers.get("X-ODA-Token")
            seen["body"] = json.loads(self.rfile.read(n).decode("utf-8"))
            body = json.dumps({"ok": True, "result": {
                "project_id": "p", "version_id": "v",
                "dir": "D", "metrics": {"n_surfaces": 4}}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("ODA_ZOS_BROKER_URL",
                           f"http://127.0.0.1:{srv.server_address[1]}")
        monkeypatch.setenv("ODA_ZOS_BROKER_TOKEN", "tok-test")
        args = SimpleNamespace(zmx="x.zmx", project="p", label="v",
                               mtf_max=None, mtf_sample=None, no_3d=False,
                               no_layout=False, projects_dir="out")
        res = core_cli._broker_ingest(args)
        assert res["project_id"] == "p"
        assert seen["path"] == "/ingest"
        assert seen["token"] == "tok-test"
        assert seen["body"]["zmx_path"].endswith("x.zmx")
        monkeypatch.delenv("ODA_ZOS_BROKER_URL", raising=False)
        assert core_cli._broker_ingest(args) is None
    finally:
        srv.shutdown()


def test_open_source_evaluation_record_labels_provenance(tmp_path):
    from app.evaluation_service import EvaluationService

    def fake_runner(zmx, out_dir, contract=None):
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        return {
            "bundle": str(out_dir),
            "engine": {"id": "optiland", "name": "Optiland", "version": "0.6.3",
                       "kind": "open_source", "commercial_license_required": False},
            "provenance": {"computed_by": "Optiland (open-source)",
                           "commercial_license_required": False,
                           "zemax_verified": False},
            "metrics": {"efl_mm": 50.0, "working_fno": 5.0, "rms_worst_um": 12.3,
                        "distortion_pct": 0.2, "contract_checks_status": "PASS"},
            "contract_checks": [
                {"key": "mtf_min", "target": "0.3@50", "measured": 0.55,
                 "status": "PASS", "evidence": "Optiland FFTMTF"}],
        }

    zmx = tmp_path / "cand.zmx"
    zmx.write_text("FAKE\n", encoding="utf-8")
    svc = EvaluationService(tmp_path / "proj", open_source_runner=fake_runner)
    contract = {"parameters": {"mtf_min": {"value": 0.3, "source": "user"},
                               "mtf_freq_lp_mm": {"value": 50, "source": "user"}}}
    rec = svc.evaluate_open_source(zmx, candidate_id="c1", contract=contract)
    assert rec["engine"]["id"] == "optiland"
    assert rec["provenance"]["zemax_verified"] is False
    assert rec["engine"]["commercial_license_required"] is False
    u = rec["unified"]
    assert u["hard_constraints"]["passed"] is True
    assert u["mtf_status"] == "PASS"
    assert u["metrics"]["efl_mm"]["status"] == "OPEN_SOURCE_ONLY"
    assert "NOT Zemax" in u["policy"]["note"]
    assert (Path(rec["bundle"]) / "contract_snapshot.json").exists() is False


def test_optiland_backend_real_create_analyze_edit_optimize(tmp_path):
    if not HAS_OPTILAND:
        pytest.skip("Optiland venv not installed on this machine")
    spec = {
        "schema": "oda.optiland_lens/1", "name": "Test Singlet",
        "aperture": {"type": "imageFNO", "value": 4.0},
        "field_type": "angle",
        "fields": [{"x": 0, "y": 0, "weight": 1},
                   {"x": 0, "y": 5, "weight": 1}],
        "wavelengths": [{"um": 0.5875618, "weight": 1, "is_primary": True}],
        "surfaces": [
            {"radius": None, "thickness": 1000.0, "material": "air"},
            {"radius": 40.0, "thickness": 5.0, "material": "H-ZK6",
             "catalog": "CDGM", "is_stop": True, "semi_diameter": 12.0},
            {"radius": -40.0, "thickness": 95.0, "material": "air",
             "semi_diameter": 12.0},
            {"radius": None, "thickness": 0.0, "material": "air",
             "semi_diameter": 10.0}],
    }
    sp = tmp_path / "spec.json"
    sp.write_text(json.dumps(spec), encoding="utf-8")
    py = str(OPTILAND_PY)
    backend = str(ROOT / "tools" / "optiland_backend.py")

    def run(*args, timeout=90):
        r = subprocess.run([py, "-X", "utf8", backend, *args],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
        assert r.returncode == 0, (r.stdout[-1000:], r.stderr[-1000:])
        return json.loads((r.stdout or "{}").strip())

    zmx = tmp_path / "created.zmx"
    out = run("create", "--spec", str(sp), "--out", str(zmx))
    assert out["ok"] and zmx.exists()
    assert out["engine"]["commercial_license_required"] is False
    ana = tmp_path / "metrics.json"
    out = run("analyze", "--input", str(zmx), "--out", str(ana),
              "--mtf-freq", "20", "--num-rays", "64")
    assert out["ok"] and out["engine"] == "optiland"
    data = json.loads(ana.read_text(encoding="utf-8"))
    assert data["engine"]["id"] == "optiland"
    assert data["provenance"]["commercial_license_required"] is False
    assert data["provenance"]["zemax_verified"] is False
    assert 25.0 < data["efl_mm"] < 50.0
    assert data["rms_worst_um"] is not None and data["mtf"]["available"] is True
    # edit
    ops = tmp_path / "ops.json"
    ops.write_text(json.dumps({"ops": [{"surface": 1, "radius": 42.0},
                                        {"surface": 2, "thickness": 93.0}]}),
                   encoding="utf-8")
    edited = tmp_path / "edited.zmx"
    out = run("edit", "--input", str(zmx), "--ops", str(ops), "--out", str(edited))
    assert out["ok"] and edited.exists()
    # optimize
    opt = tmp_path / "opt.zmx"
    opt_metrics = tmp_path / "opt_metrics.json"
    out = run("optimize", "--input", str(zmx), "--out", str(opt),
              "--metrics", str(opt_metrics), "--maxiter", "10",
              "--mtf-freq", "20", "--num-rays", "16",
              "--variables", "r:1,r:2,t:1,t:2", timeout=90)
    assert out["ok"] and opt.exists() and opt_metrics.exists()
    m = json.loads(opt_metrics.read_text(encoding="utf-8"))
    assert m["engine"]["id"] == "optiland"
    assert m["optimization"]["n_variables"] == 4
    assert m["optimization"]["final_merit_rss"] < m["optimization"]["initial_merit_rss"]
    # deliver -> harness_result with provenance
    out_dir = tmp_path / "deliver"
    out = run("deliver", "--metrics", str(opt_metrics), "--candidate", str(opt),
              "--out-dir", str(out_dir))
    assert out["ok"]
    res = json.loads((out_dir / "harness_result.json").read_text(encoding="utf-8"))
    assert res["schema"] == "oda.harness_result/1"
    assert res["engine"]["id"] == "optiland"
    assert res["provenance"]["zemax_verified"] is False
    assert res["provenance"]["commercial_license_required"] is False
    assert (out_dir / "report.md").exists()
    assert "不是 Zemax" in (out_dir / "report.md").read_text(encoding="utf-8")
