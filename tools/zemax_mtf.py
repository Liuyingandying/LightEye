# -*- coding: utf-8 -*-
"""Phase 4-R3：Zemax FFT MTF 单色/多色曲线导出（ZOS-API，只读副本）。

用法（conda python，cwd=resources/copilot）：
  python <path>/zemax_mtf.py --zmx <seed> --out <json> --mode mono --sample S_256x256
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "resources" / "copilot"))
from core import zos_session as Z  # noqa: E402
from core.analyses import _mat as zmx_mat, _vec as zmx_vec  # noqa: E402


def vec(x):
    return zmx_vec(x)


def mat(m):
    return zmx_mat(m)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zmx", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--mode", choices=["mono", "poly"], default="mono")
    ap.add_argument("--sample", default="S_256x256")
    ap.add_argument("--maxfreq", type=float, default=100.0)
    args = ap.parse_args()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    with Z.ModelWorkspace(args.zmx, mode="standalone") as ws:
        import clr
        from System import Enum
        system = ws.system
        wls = system.SystemData.Wavelengths
        n_wl = int(wls.NumberOfWavelengths)
        original = [float(wls.GetWavelength(i).Weight)
                    for i in range(1, n_wl + 1)]
        if args.mode == "mono":
            for i in range(1, n_wl + 1):
                wls.GetWavelength(i).Weight = 1.0 if i == 2 else 0.0
        ana = system.Analyses.New_Analysis(
            Z.enum("ZOSAPI.Analysis.AnalysisIDM.FftMtf"))
        st = ana.GetSettings()
        p = st.GetType().GetProperty("SampleSize")
        p.SetValue(st, Enum.Parse(p.PropertyType, args.sample))
        st.GetType().GetProperty("MaximumFrequency").SetValue(st, args.maxfreq)
        st.GetType().GetProperty("UsePolarization").SetValue(st, False)
        ana.ApplyAndWaitForCompletion()
        res = ana.GetResults()
        fields = []
        for i in range(int(res.NumberOfDataSeries)):
            ds = res.GetDataSeries(i)
            cols = mat(ds.YData)
            fields.append({
                "series_index": i,
                "description": str(ds.Description),
                "labels": [str(s) for s in ds.SeriesLabels],
                "freq_lpmm": vec(ds.XData),
                "T": cols[0] if len(cols) > 0 else [],
                "S": cols[1] if len(cols) > 1 else [],
            })
        ana.Close()
        # 恢复权重（内存副本；原始 ZMX 从未被保存）
        for i, w in enumerate(original, start=1):
            wls.GetWavelength(i).Weight = w
        doc = {
            "schema": "oda.p4r3.zemax_mtf/1",
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "source_zmx": str(Path(args.zmx).resolve()),
            "mode": args.mode,
            "sample_size": args.sample,
            "max_freq_lpmm": args.maxfreq,
            "wavelengths": [
                {"index": i, "um": float(wls.GetWavelength(i).Wavelength),
                 "weight_run": (1.0 if (args.mode == "mono" and i == 2) else
                                (0.0 if args.mode == "mono" else original[i - 1]))}
                for i in range(1, n_wl + 1)],
            "fields": fields,
            "original_unchanged": ws.original_unchanged(),
        }
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"mode": args.mode, "sample": args.sample,
                      "fields": [(f["description"], len(f["freq_lpmm"]))
                                 for f in doc["fields"]],
                      "unchanged": doc["original_unchanged"]},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
