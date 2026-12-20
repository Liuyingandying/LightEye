# -*- coding: utf-8 -*-
"""P4-R2 测试：离线适配器（fake engine）+ 已有证据一致性。"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.open_source_eval import (  # noqa: E402
    EvaluationFailed, EvaluationUnavailable, OpenSourceEvaluationAdapter,
)

EVID = ROOT / "docs/evidence/P4_R2_OSS"


def _fake_engine(tmp_path: Path, wrong_sha: bool = False) -> Path:
    script = tmp_path / "fake_engine.py"
    script.write_text(
        "import argparse, hashlib, json\n"
        "ap=argparse.ArgumentParser()\n"
        "for a in ('--zmx','--osd','--out','--name'): ap.add_argument(a)\n"
        "a=ap.parse_args()\n"
        "sha=hashlib.sha256(open(a.zmx,'rb').read()).hexdigest()\n"
        f"if {wrong_sha}: sha='0'*64\n"
        "r={'schema':'oda.evaluation_result/1','engine':'FakeOptiland',\n"
        "   'engine_version':'0','source_zmx_sha256':sha,\n"
        "   'import_status':'VERIFIED_WITH_REMAP',\n"
        "   'mtf_metrics':{'fft_mtf':{'worst_T':0.07}},\n"
        "   'spot_metrics':{'per_field':[]}}\n"
        "open(a.out,'w',encoding='utf-8').write(json.dumps(r))\n"
        "print(json.dumps({'ok':True}))\n",
        encoding="utf-8")
    return script


def _inputs(tmp_path: Path):
    zmx = tmp_path / "seed.zmx"
    zmx.write_text("VERS 231205\n", encoding="utf-8")
    osd = tmp_path / "osd.json"
    osd.write_text('{"surfaces": []}', encoding="utf-8")
    return zmx, osd


def test_adapter_accepts_valid_result(tmp_path):
    zmx, osd = _inputs(tmp_path)
    adapter = OpenSourceEvaluationAdapter(sys.executable, _fake_engine(tmp_path))
    r = adapter.evaluate(zmx, osd, "seed", tmp_path / "out.json")
    assert r["schema"] == "oda.evaluation_result/1"
    assert r["source_zmx_sha256"] == hashlib.sha256(zmx.read_bytes()).hexdigest()
    assert r["adapter"]["result_path"].endswith("out.json")


def test_adapter_rejects_sha_mismatch(tmp_path):
    zmx, osd = _inputs(tmp_path)
    adapter = OpenSourceEvaluationAdapter(
        sys.executable, _fake_engine(tmp_path, wrong_sha=True))
    with pytest.raises(EvaluationFailed, match="SHA256"):
        adapter.evaluate(zmx, osd, "seed", tmp_path / "out.json")


def test_adapter_rejects_missing_runtime(tmp_path):
    zmx, osd = _inputs(tmp_path)
    adapter = OpenSourceEvaluationAdapter(tmp_path / "no-such-python.exe",
                                          _fake_engine(tmp_path))
    with pytest.raises(EvaluationUnavailable):
        adapter.evaluate(zmx, osd, "seed", tmp_path / "out.json")


@pytest.mark.skipif(not (EVID / "optiland_results_all.json").exists(),
                    reason="P4-R2 证据缺失")
def test_evidence_results_consistent():
    data = json.loads((EVID / "optiland_results_all.json").read_text(encoding="utf-8"))
    assert set(data) == {"seed", "A", "B"}
    for case in ("seed", "A", "B"):
        r = data[case]
        assert r["schema"] == "oda.evaluation_result/1"
        assert r["import_status"] == "VERIFIED_WITH_REMAP"
        assert r["engine"] == "Optiland"
        assert r["convergence_status"] in ("CONVERGED_WITHIN_5PCT",
                                           "PARTIALLY_CONVERGED")
    cross = json.loads((EVID / "cross_engine.json").read_text(encoding="utf-8"))
    assert cross["identification"]["B_identified_as_severely_degraded"] is True


@pytest.mark.skipif(not (EVID / "optiland_results_all.json").exists(),
                    reason="P4-R2 证据缺失")
def test_unknown_never_zeroed():
    data = json.loads((EVID / "optiland_results_all.json").read_text(encoding="utf-8"))
    # Zemax 未测 OPD/PSF；Optiland 结果中这些字段有值，但 cross_engine 明确标 UNKNOWN
    cross = json.loads((EVID / "cross_engine.json").read_text(encoding="utf-8"))
    for row in cross["rows"]:
        assert row["zemax"]["opd_rms_waves"] is None
        assert row["zemax"]["psf_strehl"] is None
        assert "UNKNOWN" in " ".join(row["zemax"]["unknown"])
