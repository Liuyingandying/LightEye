"""Offline fixtures for ZOS result conversion and selective cache updates."""
import hashlib
import json
from contextlib import nullcontext
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from app import config

config.ensure_copilot_path()
from core import analyses as an, geometry3d, pipeline


def _result(monkeypatch, **kwargs):
    analysis = NS(GetResults=lambda: NS(**kwargs), Close=Mock())
    monkeypatch.setattr(an, "_open", Mock(return_value=analysis))
    return analysis


def _complete():
    return {
        "mtf": {"fields": [{"freq_lpmm": [0, 100], "T": [1, .4], "S": [1, .5]}]},
        "spot": {"fields": [{"field": 1, "per_wavelength": [
            {"wave": 1, "rms_um": 2, "points": [[1, 0]]}]}]},
        "wavefront": {"grids": [{"values": [[0]], "valid_count": 1}]},
        "relative_illumination": {"series": [
            {"height_mm": [0, 12], "relative_illumination": [1, .9]}]},
        "ray_fan": {"series": [{}]}, "encircled_energy": {"series": [{}]},
        "fcd": {"series": [{}]},
    }


def _osd():
    return {
        "source": {"file": "model.zmx", "sha256": hashlib.sha256(b"model").hexdigest()},
        "surfaces": [], "elements": [],
        "geometry": {"total_track_mm": 1, "max_semi_diameter": 2},
        "system": {"fields": [{"type": "ObjectHeight", "y": 12}],
                   "wavelengths": [{"nm": 546}], "aperture": {}, "stop_surface": 1},
    }


def test_wavefront_normalizes_rectangular_array_and_preserves_invalid_pupil(monkeypatch):
    class Matrix:
        rows = [[float("nan"), 0], [1e21, -.124], [float("inf"), .051]]

        def GetLength(self, axis):
            return (3, 2)[axis]

        def __getitem__(self, pos):
            return self.rows[pos[0]][pos[1]]

    grid = NS(Values=Matrix(), Nx=2, Ny=3, MinX=-1, MinY=-1, Dx=2, Dy=1,
              Description="wavefront", XLabel="x", YLabel="y", ValueLabel="waves")
    res = _result(monkeypatch, NumberOfDataGrids=1, GetDataGrid=lambda _: grid,
                  HeaderData=NS(Lines=["波峰到波谷 = 0.0145 波, RMS = 0.0040波."]))
    doc = an.wavefront(None)
    res.Close.assert_called_once()
    g = doc["grids"][0]
    assert g["values"] == [[None] * 3, [0, -.124, .051]]
    assert (g["valid_count"], g["n_total"], g["units"]) == (3, 6, "waves")
    assert (g["min_value"], g["max_value"]) == (-.124, .051)
    json.dumps(doc, allow_nan=False)
    metrics = pipeline.derive_metrics(_osd(), {"wavefront": doc})
    assert metrics["wavefront_rms_waves"] == .004
    assert metrics["wavefront_pv_waves"] == .0145
    assert metrics["wavefront_valid_points"] == 3


@pytest.mark.parametrize("field_type,metric", [
    ("ObjectHeight", "ri_max_field_height_mm"), ("Angle", "ri_max_field_deg")])
def test_illumination_keeps_efficiency_and_field_units(monkeypatch, field_type, metric):
    ds = NS(XData=NS(Length=2, GetValueAt=[0, 12].__getitem__),
            YData=NS(Rows=2, Cols=2, GetValueAt=lambda r, c: [[1, 1], [.91, .97]][r][c]),
            SeriesLabels=["RI", "F/#"], Description="primary")
    res = _result(monkeypatch, NumberOfDataSeries=1, GetDataSeries=lambda _: ds,
                  HeaderData=NS(Lines=["0.546 µm"]))
    doc = an.relative_illumination(None)
    an._open.assert_called_once_with(None, "RelativeIllumination")
    res.Close.assert_called_once()
    assert doc["series"][0]["relative_illumination"] == [1, .91]
    assert doc["series"][0]["f_number_efficiency"] == [1, .97]
    osd = _osd()
    osd["system"]["fields"][0]["type"] = field_type
    m = pipeline.derive_metrics(osd, {"relative_illumination": doc})
    assert (m[metric], m["ri_min"], m["ri_max"], m["ri_at_max_field"]) == (12, .91, 1, .91)


def test_spot_batch_one_based_waves_reference_and_rejected_rays(monkeypatch):
    calls = []

    def batch(n, real, image):
        assert (n, image) == (7, 5)
        rows = iter([(True, 1, 0, 0, 1.003, 2.004), (True, 2, 1, 0, 1, 2),
                     (True, 3, 0, 1, 1, 2), (True, 4, 0, 0, float("nan"), 2)]
                    + [(False, 0, 0, 0, 0, 0)] * 3)
        return NS(AddRay=lambda wave, *args: calls.append(wave),
                  StartReadingResults=lambda: None, ReadNextResult=lambda: next(rows))

    rt = NS(CreateNormUnpol=batch, RunAndWaitForCompletion=Mock(), Close=Mock())
    sys = NS(LDE=NS(NumberOfSurfaces=6), Tools=NS(OpenBatchRayTrace=lambda: rt),
             SystemData=NS(Fields=NS(NumberOfFields=1), Wavelengths=NS(NumberOfWavelengths=2)))
    monkeypatch.setattr(an.Z, "enum", lambda name: name)
    monkeypatch.setattr(geometry3d, "normalized_fields", lambda system: [(0, 0)])
    sd = NS(NumberOfFields=1, NumberOfWavelengths=2,
            GetReferenceCoordinate_X_For=lambda f, w: 1,
            GetReferenceCoordinate_Y_For=lambda f, w: 2,
            GetRMSSpotSizeFor=lambda f, w: 5, GetRMSSpot_X_For=lambda f, w: 3,
            GetRMSSpot_Y_For=lambda f, w: 4, GetGeoSpotSizeFor=lambda f, w: 5)
    _result(monkeypatch, SpotData=sd)
    doc = an.spot(sys, ray_density=1)
    rt.Close.assert_called_once()
    assert len(an._hexapolar_pupil(6)) == 127
    assert calls == [1] * 7 + [2] * 7
    assert doc["point_sampling"]["wave_index_base"] == 1
    assert doc["point_sampling"]["reference"] == "chief_ray"
    for wave in doc["fields"][0]["per_wavelength"]:
        assert wave["points"] == [[3, 4]]
        assert wave["point_rms_um"] == 5
        assert (wave["ref_x_um"], wave["ref_y_um"]) == (1000, 2000)


def test_selective_refresh_invalidates_old_wave_numbering(monkeypatch, tmp_path):
    cache = _complete()
    cache["spot"]["point_sampling"] = {"engine": "ZOS-API batch ray trace"}
    cache["spot"]["fields"][0]["per_wavelength"][0]["custom"] = 123
    cache["wavefront"]["grids"] = [{"data_available": True, "values": [[None]]}]
    assert an.missing_analyses(cache) == ["spot.points", "wavefront"]
    assert an.missing_structure({"rays": [{"wave": 0}], "surfaces": [{}]})
    monkeypatch.setattr(an, "spot", Mock(return_value=_complete()["spot"]))
    monkeypatch.setattr(an, "wavefront", Mock(side_effect=RuntimeError("engine offline")))
    monkeypatch.setattr(an, "mtf", Mock(side_effect=AssertionError("cached")))
    updated, added = an.collect_missing(None, cache, str(tmp_path))
    assert added == ["spot"]
    assert updated["spot"]["fields"][0]["per_wavelength"][0]["custom"] == 123
    assert updated["backfill"]["status"] == "partial"
    assert "engine offline" in updated["backfill"]["reason"]
    assert updated["wavefront"] == cache["wavefront"]
    assert "backfill" not in cache
    assert an.collect_missing(None, _complete(), str(tmp_path)) == (_complete(), [])
    an.mtf.assert_not_called()
    an.spot.assert_called_once()
    an.wavefront.assert_called_once()


@pytest.fixture
def version(tmp_path, monkeypatch):
    (tmp_path / "model.zmx").write_bytes(b"model")
    cache = _complete()
    del cache["relative_illumination"]
    pipeline._write_json(tmp_path / "analyses.json", cache)
    pipeline._write_json(tmp_path / "osd.json", _osd())
    pipeline._write_json(tmp_path / "metrics.json", {"saved": 123})
    pipeline._write_json(tmp_path / "layout3d.json", {"surfaces": [{}], "rays": [{"wave": 1}]})
    ws = NS(system=object(), original_unchanged=lambda: True)
    monkeypatch.setattr(pipeline.Z, "ModelWorkspace", Mock(return_value=nullcontext(ws)))
    monkeypatch.setattr(an, "relative_illumination", Mock(return_value=_complete()["relative_illumination"]))
    return tmp_path


def test_backfill_updates_metrics_and_skips_repeat(version):
    result = pipeline.backfill_version(str(version))
    assert result["source_unchanged"] and result["ok"]
    assert result["added"] == ["relative_illumination"]
    metrics = pipeline._read_json(version / "metrics.json")
    assert metrics["saved"] == 123 and metrics["ri_min"] == .9
    assert pipeline._read_json(version / "analyses.json")["backfill"]["status"] == "ok"
    assert not pipeline.backfill_version(str(version))["changed"]
    pipeline.Z.ModelWorkspace.assert_called_once()
    assert not list(version.glob("*.tmp.*"))


@pytest.mark.parametrize("when", ["before", "during"])
def test_source_hash_change_never_publishes_new_results(version, when):
    if when == "before":
        (version / "model.zmx").write_bytes(b"different")
    else:
        pipeline.Z.ModelWorkspace.return_value.enter_result.original_unchanged = lambda: False
    with pytest.raises(ValueError, match="model.zmx"):
        pipeline.backfill_version(str(version))
    doc = pipeline._read_json(version / "analyses.json")
    assert "relative_illumination" not in doc
    assert doc["backfill"]["status"] == "error"
    assert pipeline._read_json(version / "metrics.json") == {"saved": 123}
    if when == "before":
        pipeline.Z.ModelWorkspace.assert_not_called()


def test_write_json_cleans_temporary_file_if_replace_fails(tmp_path, monkeypatch):
    dst = tmp_path / "metrics.json"
    dst.write_bytes(b"original")
    with monkeypatch.context() as m:
        m.setattr(pipeline.os, "replace", Mock(side_effect=PermissionError("busy")))
        with pytest.raises(PermissionError):
            pipeline._write_json(dst, {"new": True})
    assert dst.read_bytes() == b"original"
    assert list(tmp_path.iterdir()) == [dst]
