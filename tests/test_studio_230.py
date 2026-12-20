"""Offline coverage for design tools, project lineage and App Server accounting."""

import pytest
from app import model_meter as meter, studio
from resources.copilot.studio import (
    engineering as eng,
    prescription as rx,
    library,
    public,
    selection,
    trial,
)


def row(c=0.0, t=2.0, g="", stop=False, r=1.0):
    return dict(c=c, t=t, glass=g, stop=stop, semi=r)


def sample():
    return {
        "fields_deg": [0, 5],
        "waves_um": [0.486, 0.587, 0.656],
        "epd_mm": 6,
        "rows": [row(0.01, 4, "CROWN", True, 6.0), row(-0.01, 99, r=6.0)],
    }


def target(tmp_path):
    agf = tmp_path / "test.agf"
    agf.write_text(
        "NM CROWN 2 0 1.5 60 0 0\nCD 1.25 0 0 0 0 0\nLD .4 .8\nED 8.3\n", encoding="utf8"
    )
    return dict(
        efl_mm=100.0,
        f_number=16.0,
        waves_um=sample()["waves_um"],
        fields_deg=[0, 5],
        glass_path=str(agf),
        max_distortion_pct=2,
        max_track_mm=130,
        max_rms_um=80,
        process={"center_mm": 1.0, "edge_mm": 0.8},
    )


def test_zmx_units_roundtrip_and_special_refusal():
    b = rx.zmx(sample())
    s = rx.parse_zmx(b)
    assert (
        s["epd_mm"] == 6
        and s["fields_y"] == [0.0, 5.0]
        and s["wavelengths_um"] == sample()["waves_um"]
    )
    assert rx.spherical(b)["rows"][0]["stop"]
    mm = rx.parse_zmx(rx.decode(b).replace("UNIT MM", "UNIT IN").encode())
    assert mm["surfaces"][1]["c"] == pytest.approx(0.01 / 25.4)
    assert mm["epd_mm"] == pytest.approx(152.4)
    with pytest.raises(ValueError):
        rx.spherical(rx.decode(b).replace("TYPE STANDARD", "TYPE COORDBRK").encode())
    assert rx.parse_zmx(rx.decode(b).replace("FTYP", "OLD").encode())["field_type"] == "other"


def test_library_hash_filters_and_dedup(tmp_path):
    lib = tmp_path / "third_party"
    lib.mkdir()
    for name in ["a", "b"]:
        (lib / (name + ".zmx")).write_bytes(rx.zmx(sample()))
    db = tmp_path / "index.db"
    info = library.build(tmp_path, db)
    assert info["indexed"] == 1 and info["duplicates"] == 1
    result = library.search(
        "singlet crown", {"half_angle_deg": [4.0, 6.0], "band_um": [0.49, 0.65]}, db=db
    )
    assert len(result) == 1
    uid = result[0]["id"]
    assert library.retrieve(uid, db)[0] == rx.zmx(sample())
    assert not library.search("", {"na": [0.1, 0.5]}, db=db)
    for f in lib.glob("*.zmx"):
        f.write_bytes(b"changed")
    with pytest.raises(ValueError):
        library.retrieve(uid, db)


def test_public_no_network_no_execution(monkeypatch):
    assert public.search("macro lens", offline=True)["status"] == "offline"
    with pytest.raises(ValueError):
        public.get("https://api.github.com@localhost/example")
    with pytest.raises(ValueError):
        public.search("C:/private/model.zmx")
    seq = b"DIM M\nSO 0 1e10\nEPD 4\nWL 550\nS 40 3 CROWN\nSTO\nS -40 40\nSI 0 0\nGO"
    monkeypatch.setattr(public, "get", lambda url: seq)
    got = public.recover("https://raw.githubusercontent.com/a.seq")
    assert got["prescription"]["waves_um"] == [0.55] and got["sha256"] == rx.digest(seq)
    with pytest.raises(ValueError):
        rx.read_seq(seq + b"\nRUN macro")


def test_audit_geometry_process_special_and_bond(tmp_path):
    cfg = target(tmp_path)

    def audit(rows, **kwargs):
        return eng.audit(rows, glass_path=cfg["glass_path"], **kwargs)

    glass = row(0.3, 0.1, "CROWN", True, 2.0)
    assert audit([glass, row(-0.3, r=2.0)])["state"] == "blocked"
    assert audit([row(t=-1), row()])["state"] == "blocked"
    assert audit([row(c=2), row()])["state"] == "blocked"
    assert audit([dict(glass, type="COORDBRK"), row()])["state"] == "incomplete"
    assert audit([row(stop=True), row()], throughput=1, process={"air_mm": 3})["state"] == "review"
    assert audit([row(stop=True), row()], throughput=1)["state"] == "screened"
    assert audit([row(stop=True), row()], throughput=0)["state"] == "blocked"
    bonded = audit([row(g="CROWN", stop=True), row(g="CROWN"), row()])
    assert any(f["rule"] == "bond" and f["value"] == 0 for f in bonded["findings"])
    asphere = dict(row(stop=True, t=0.1), even={1: 1.0, 2: -1.0})
    assert audit([asphere, row()])["state"] == "blocked"


def test_real_synthetic_trace_optimization_and_selection(tmp_path):
    cfg = target(tmp_path)
    e = [dict(glass="CROWN", power=1.0, center=4.0, stop="front")]
    design = selection.synthesize(e, cfg)
    assert design["thin_power_per_mm"] == pytest.approx(0.01)
    lens, index = trial.model(design, cfg)
    f, b, p = trial.cardinal(lens["rows"], index[:, 1])
    assert f == pytest.approx(100) and p == 0 and b > 0
    folder = tmp_path / "pilot"
    plan = dict(
        target=cfg, budget=3, candidates=[dict(id="one", elements=e), dict(id="bad", rows=[])]
    )
    summary = selection.run(plan, folder)
    assert len(summary["failures"]) == 1 and summary["records"][0]["eligible"]
    assert summary["records"][0]["pareto"]
    result = meter.read(folder / "one.json")
    assert result["after"]["sensitivity"]["count"] == 8 and result["nfev"] <= 3
    assert result["after"]["rays"] == 2 * 3 * 91
    before = (folder / "one.zmx").read_bytes()
    assert selection.deliver(folder, "one", "reason", tmp_path / "out")["sha256"] == rx.digest(
        before
    )
    with pytest.raises(FileExistsError):
        selection.deliver(folder, "one", "reason", tmp_path / "out")
    (folder / "one.zmx").write_bytes(b"changed")
    with pytest.raises(ValueError):
        selection.deliver(folder, "one", "reason", tmp_path / "tamper")


def test_pareto_keeps_tradeoffs_and_blocks_invalid():
    def rec(x, y, ok=True):
        return dict(eligible=ok, objectives=dict(error=x, complexity=y))

    a, b, c, d = selection.rank([rec(1, 2), rec(2, 1), rec(2, 3), rec(0, 0, False)])
    assert a["pareto"] and b["pareto"] and not c["pareto"] and "pareto" not in d


def test_preferences_native_capabilities_are_model_scoped(tmp_path, monkeypatch):
    monkeypatch.setattr(meter, "levels", lambda cfg: [])
    cfg = dict(provider_id="test", model_id="m", api_format="chat")
    native = dict(available=[dict(value="low"), dict(value="high")], current="low", enabled=True)
    assert meter.preferences(tmp_path, cfg, native=native)["default"] == "low"
    assert meter.preferences(tmp_path, cfg, "high")["choice"] == "high"
    assert not meter.preferences(tmp_path, dict(cfg, api_format="other"))["available"]
    with pytest.raises(ValueError):
        meter.preferences(tmp_path, cfg, "medium")
    assert meter.preferences(tmp_path, cfg, "")["choice"] == ""


def test_usage_retries_resume_and_turn_totals(tmp_path):
    t = {"turn_id": "t1", "session_id": "s"}
    p = {
        "requestId": "r1",
        "totalTokens": 26,
        "inputTokens": 20,
        "outputTokens": 6,
        "reasoningTokens": 5,
        "cacheReadTokens": 12,
    }
    assert meter.record(t, p) and meter.record(t, dict(p, eventId="second"))
    assert not meter.record(t, dict(p, turnId="other")) and not meter.record(t, {"totalTokens": 1})
    a = {"task_id": "a", "turns": [t]}
    assert meter.total(a)["totalTokens"] == 26
    meter.record(t, dict(p, requestId="r2"))
    assert meter.total(a)["totalTokens"] == 52
    t.update(
        usage=dict(totalTokens=50, modelRequestCount=2, inputTokens=38, outputTokens=12),
        finished=True,
    )
    a["turns"].append(dict(t))
    assert meter.total(a)["totalTokens"] == 50 and meter.total(a)["reasoningTokens"] == 10
    assert meter.total(a)["cacheWriteTokens"] is None
    a["turns"].append({"turn_id": "t2", "session_id": "s", "usage": {}})
    assert "totalTokens" in meter.total(a)["partial"]
    for k in ["a", "b"]:
        meter.save(tmp_path / "Projects" / "p" / "Harness" / k / "task.json", a)
    report = meter.report(tmp_path)
    assert report["total"]["totalTokens"] == 50 and len(report["projects"][0]["tasks"]) == 2


def test_version_snapshot_and_adopt_are_content_bound(tmp_path):
    root = tmp_path.resolve()
    task = "h_20261219_000000_abc123"
    t = root / "Harness" / task
    out = t / "workspace" / "output"
    folder = out / "verification" / "review" / "versions" / "test"
    folder.mkdir(parents=True)
    b = rx.zmx(sample())
    h = rx.digest(b)
    (folder / "model.zmx").write_bytes(b)
    (out / "final_design.zmx").write_bytes(b)
    meter.save(t / "task.json", dict(task_id=task, status="SUCCEEDED"))
    meter.save(out / "harness_result.json", dict(candidate_sha256=h))
    meter.save(folder / "metrics.json", dict(sha256=h))
    meter.save(folder / "osd.json", dict(source=dict(sha256=h)))
    meter.save(folder / "analyses.json", dict(spot={}))
    added = studio.adopt(root, task)
    assert studio.adopt(root, task)["version_id"] == added["version_id"]
    assert len(meter.read(root / "project.json")["versions"]) == 1
    for vid in ("../output", "..", ""):
        with pytest.raises(ValueError):
            studio.version(root, vid)
    with pytest.raises(ValueError):
        studio.version(root, added["version_id"], "bad")
    (out / "final_design.zmx").write_bytes(b"bad")
    with pytest.raises(ValueError):
        studio.adopt(root, task)
    assert (root / added["dir"] / "model.zmx").read_bytes() == b
