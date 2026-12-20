# -*- coding: utf-8 -*-
"""Offline regression tests for ODA 2.1.0 endoscope workflow fixes."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent


def test_osd_geometry_excludes_object_plane():
    sys.path.insert(0, str(ROOT / "resources" / "copilot"))
    from core import osd
    surfaces = [
        {"index": 0, "global": {"offset": [0, 0, -30.0]}, "semi_diameter": 35.75},
        {"index": 1, "global": {"offset": [0, 0, 0.0]}, "semi_diameter": 0.0},
        {"index": 2, "global": {"offset": [0, 0, 0.825]}, "semi_diameter": 2.1},
        {"index": 3, "global": {"offset": [0, 0, 14.0]}, "semi_diameter": 0.87},
    ]
    g = osd.read_geometry(surfaces)
    assert abs(g["total_track_mm"] - 14.0) < 1e-6
    assert abs(g["max_semi_diameter"] - 2.1) < 1e-6
    assert g["z_positions"][0] == -30.0


def test_osd_glass_catalog_metadata_uses_material_catalog(monkeypatch):
    sys.path.insert(0, str(ROOT / "resources" / "copilot"))
    from core import osd

    class Cell:
        Value = "x"

        class Solve:
            Type = "Fixed"

        def GetSolveData(self):
            return self.Solve

    class Surf:
        Type = "Standard"
        Comment = ""
        IsStop = False
        Radius = -15.2
        Thickness = 0.4
        Material = "H-ZK6"
        MaterialCatalog = "CDGM.AGF"
        SemiDiameter = 2.0
        Conic = 0.0
        RadiusCell = Cell()
        ThicknessCell = Cell()
        SemiDiameterCell = Cell()
        FocalLength = 10.0
        Power = 0.1

        class ApertureData:
            CurrentType = "Circular"

            class CurrentAperture:
                ApertureValue = 1.0

        ApertureData = ApertureData()

    class FakeLDE:
        NumberOfSurfaces = 1

        def GetSurfaceAt(self, i):
            return Surf()

    class FakeSystem:
        LDE = FakeLDE()

        def GetGlobalMatrix(self, *a):
            return (True, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0)

    monkeypatch.setattr(osd, "_glass_catalog_map",
                        lambda cat: {"H-ZK6": (1.61272, 58.5771)} if "CDGM" in cat else {})
    rows = osd.read_surfaces(FakeSystem())
    gl = rows[0]["glass"]
    assert gl["name"] == "H-ZK6"
    assert gl["catalog"] == "CDGM.AGF"
    assert gl["nd"] == 1.61272
    assert gl["vd"] == 58.5771


def test_harness_contract_brief_includes_acceptance_and_glass():
    sys.path.insert(0, str(ROOT))
    from app import harness_prompt
    brief = harness_prompt._contract_brief({
        "system_class": "endoscope", "conjugate": "finite",
        "parameters": {},
        "glass": {"domestic_only": True, "notes": "CDGM only"},
        "acceptance": {"criteria": [{"key": "mtf_50_lpmm", "target": 0.30}],
                       "method": "real ZOS-API"},
        "assumptions": [{"key": "working_distance_mm", "value": 30}],
    })
    assert "acceptance.criteria" in brief
    assert "mtf_50_lpmm" in brief
    assert "domestic_only=True" in brief
    assert "endoscope" in brief
    assert "working_distance_mm" in brief


def test_sequential_opt_worker_help_and_bundle_manifest():
    tool = ROOT / "tools" / "sequential_opt_worker.py"
    assert tool.exists()
    spec = (ROOT / "LightEye.spec").read_text(encoding="utf-8")
    assert "tools/sequential_opt_worker.py" in spec
    r = subprocess.run([sys.executable, "-X", "utf8", str(tool), "--help"],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=30)
    assert r.returncode == 0, r.stderr[-500:]
    assert "--stages" in (r.stdout or "")
    service = (ROOT / "app" / "harness_service.py").read_text(encoding="utf-8")
    assert "sequential_opt_worker" in service


def test_apply_full_payload_reloads_when_not_lite():
    """Regression: full payload activation must not return early after lite=False."""
    sys.path.insert(0, str(ROOT))
    from app.window import MainWindow
    from types import SimpleNamespace

    class FakeBridge:
        def __init__(self):
            self.calls = []
        def set_context(self, ctx):
            self.calls.append(("ctx", ctx))
        def set_project(self, pid):
            self.calls.append(("project", pid))
        def set_context(self, *a): pass

    class FakeWeb:
        def __init__(self):
            self.reloaded = 0
        def reload(self):
            self.reloaded += 1

    calls = []
    fake = SimpleNamespace(
        _payload={"project": {"id": "Endoscope-Objective-120deg"}},
        _payload_is_lite=False,
        _web_ready=True,
        _web=FakeWeb(),
        _reload_keep_hash=False,
        bridge=SimpleNamespace(set_context=lambda c: calls.append("ctx"),
                               set_project=lambda p: calls.append("project")),
        _inject_page_scripts=lambda: calls.append("inject"),
        _context=lambda: {"ok": True},
    )
    MainWindow._apply_full_payload(fake)
    assert "inject" in calls and "ctx" in calls and "project" in calls
    assert fake._reload_keep_hash is True
    assert fake._web.reloaded == 1
