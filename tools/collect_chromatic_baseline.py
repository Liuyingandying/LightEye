# -*- coding: utf-8 -*-
"""Collect baseline chromatic-aberration curves from OpticStudio.

Runs two native ZOS-API analyses on a read-only copy from ModelWorkspace:
  * LongitudinalAberration (axial chromatic focal shift vs wavelength)
  * LateralColor           (lateral chromatic shift vs wavelength)
and writes their raw data series + settings summary to a JSON file.

This is a baseline measurement helper; it never modifies the source ZMX.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "resources" / "copilot"))
from core import zos_session as Z  # noqa: E402


def _num(x):
    try:
        v = float(x)
        if v != v or v in (float("inf"), float("-inf")):
            return None
        return round(v, 10)
    except Exception:
        return None


def _vec(vd):
    try:
        n = int(vd.Length)
    except Exception:
        return []
    return [_num(vd.GetValueAt(i)) for i in range(n)]


def _mat(md):
    try:
        rows, cols = int(md.Rows), int(md.Cols)
    except Exception:
        return []
    return [[_num(md.GetValueAt(r, c)) for r in range(rows)] for c in range(cols)]


def collect(system, analysis_name: str) -> dict:
    ZOSAPI = Z.zemax_api()
    aid = getattr(ZOSAPI.Analysis.AnalysisIDM, analysis_name)
    ana = system.Analyses.New_Analysis(aid)
    if ana is None:
        return {"analysis": analysis_name, "available": False,
                "error": "New_Analysis returned None"}
    try:
        st = ana.GetSettings()
        settings = {}
        for key in ("Field", "Wavelength", "PlotScale", "ShowAiryDisk",
                    "UseDashes", "Reference", "IgnoreVignetting"):
            try:
                settings[key] = str(getattr(st, key))
            except Exception:
                pass
        ana.ApplyAndWaitForCompletion()
        res = ana.GetResults()
        series = []
        for i in range(int(res.NumberOfDataSeries)):
            ds = res.GetDataSeries(i)
            labels = []
            try:
                labels = [str(s) for s in ds.SeriesLabels]
            except Exception:
                pass
            series.append({
                "series_index": i,
                "description": str(getattr(ds, "Description", "") or ""),
                "labels": labels,
                "x_data": _vec(ds.XData),
                "y_columns": _mat(ds.YData),
            })
        return {"analysis": analysis_name, "available": True,
                "settings": settings, "n_series": len(series),
                "series": series}
    finally:
        try:
            ana.Close()
        except Exception:
            pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zmx", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    src = Path(args.zmx).resolve()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(src.read_bytes()).hexdigest()
    doc = {
        "schema": "oda.baseline_chromatic/1",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source_zmx": str(src),
        "source_sha256": digest,
        "definition": {
            "LongitudinalAberration": "Zemax native longitudinal aberration: "
                                     "axial ray intercept/focal shift vs pupil, "
                                     "one series per wavelength",
            "LateralColor": "Zemax native lateral color: image height shift "
                            "vs wavelength for each field",
        },
        "analyses": [],
    }
    with Z.ModelWorkspace(str(src), mode="standalone") as ws:
        for name in ("LongitudinalAberration", "LateralColor"):
            try:
                doc["analyses"].append(collect(ws.system, name))
            except Exception as exc:  # noqa: BLE001
                doc["analyses"].append({"analysis": name, "available": False,
                                        "error": f"{type(exc).__name__}: {exc}"})
        doc["original_unchanged"] = ws.original_unchanged()
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({
        "out": str(out),
        "source_sha256": digest,
        "original_unchanged": doc["original_unchanged"],
        "analyses": [{k: a.get(k) for k in ("analysis", "available", "n_series",
                                            "error")}
                     for a in doc["analyses"]],
    }, ensure_ascii=False))
    # Deterministic exit: avoid pythonnet RCW shutdown hang after outputs are on disk.
    try:
        sys.stdout.flush()
    except Exception:
        pass
    os._exit(0)


if __name__ == "__main__":
    raise SystemExit(main())
