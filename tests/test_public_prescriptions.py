"""Public catalogue, local reproducibility and numerical reference checks."""
import csv
import hashlib
import io
import json
import math
from pathlib import Path
from zipfile import ZipFile

import pytest

from tools import import_prescriptions as data


SAMPLES = data.ROOT / "resources/sample_data/cooke_triplet"
VERSIONS = sorted((SAMPLES / "versions").iterdir())


def test_reference_traces_and_field_units():
    assert len(VERSIONS) == 2
    for sample, rms in zip(VERSIONS, (442.19309, 26.54673)):
        metrics = json.loads((sample / "metrics.json").read_text("utf-8"))
        assert metrics["engine"]["id"] == "optiland"
        assert not metrics["provenance"]["zemax_verified"]
        assert data.checksum((sample / "model.zmx").read_bytes()) == metrics["sha256"]
        assert metrics["field_heights"] == [0, 14, 20]
        ana = json.loads((sample / "analyses.json").read_text("utf-8"))
        assert all(s["field_unit"] == "deg" and s["height_mm"][-1] == 20
                   for s in ana["fcd"]["series"])
        fields = ana["spot"]["fields"]
        assert len(fields) == 3
        for field in fields:
            assert len(field["per_wavelength"]) == 3
            distances = []
            for band in field["per_wavelength"]:
                r2 = [x*x + y*y for x, y in band["points"]]
                assert math.sqrt(sum(r2) / len(r2)) == pytest.approx(band["rms_um"], abs=1e-5)
                distances.extend(r2)
            assert math.sqrt(sum(distances) / len(distances)) == pytest.approx(field["rms_um"], abs=1e-5)
        assert max(f["rms_um"] for f in fields) == rms == metrics["rms_worst_um"]


def test_provenance_and_import(tmp_path):
    with data.INDEX.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == len({r["sha256"] for r in rows}) == 2257
    public = [r for r in rows if r["decision"] == "included"]
    assert len(public) == 299
    assert all(r["author"] and r["source_url"].startswith("https://") for r in public)
    assert all(r["reason"] for r in rows if r["decision"] == "index-only")
    with ZipFile(data.PACKAGE) as archive:
        notices = archive.read("DATA_NOTICES.txt").decode("utf-8")
        assert notices == (data.INDEX.parent / "DATA_NOTICES.txt").read_text("utf-8")
        assert list(csv.DictReader(io.StringIO(archive.read("ATTRIBUTION.csv").decode()))) == public
    out = tmp_path / "library"
    result = data.populate(out)
    assert result["indexed"] == len(public)
    assert not result["rejected"]
    db = out / "library-v1.sqlite"
    first = data.library.search(db=db, limit=1)[0]
    raw, meta = data.library.retrieve(first["id"], db=db)
    assert not meta["verified_load"]
    assert hashlib.sha256(raw).hexdigest() == meta["sha256"]
    with pytest.raises(FileExistsError):
        data.populate(out)


def test_local_only_deduplicates_and_preserves_originals(tmp_path):
    source = VERSIONS[-1] / "model.zmx"
    raw = source.read_bytes()
    output = tmp_path / "local"
    result = data.populate(output, [source, source], include_public=False)
    assert result["indexed"] == 1
    assert source.read_bytes() == raw
    assert len(list(output.rglob("*.zmx"))) == 1


def test_corrupted_package_rejected(tmp_path):
    copy = tmp_path / "Broken.zip"
    copy.write_bytes(data.PACKAGE.read_bytes()[:-1])
    copy.with_suffix(".sha256").write_bytes(data.PACKAGE.with_suffix(".sha256").read_bytes())
    with pytest.raises(ValueError, match="checksum"):
        list(data.bundled({}, package=copy))
