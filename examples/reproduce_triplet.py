"""Regenerate LightEye LE50 ZMX files using SciPy and a local glass catalogue."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "resources/copilot"))
from studio.prescription import zmx
from studio.trial import optimize


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="New directory")
    parser.add_argument("--glass", type=Path, help="SCHOTT.AGF with N-BK7 and F2")
    args = parser.parse_args()
    # Signed radii, center thicknesses or air spaces (mm), following medium.
    geometry = [(23, 3.8, "N-BK7"), (-60, 3.8, ""), (-28, 1.6, "F2"),
                (28, 3.8, ""), (60, 3.8, "N-BK7"), (-23, 40, "")]
    seed = {"id": "LE50", "rows": [
        {"c": 1 / r, "t": t, "glass": g, "stop": i == 2}
        for i, (r, t, g) in enumerate(geometry)
    ]}
    target = {
        "efl_mm": 50, "f_number": 5, "fields_deg": [0, 14, 20],
        "waves_um": [0.48, 0.55, 0.65], "primary": 1, "max_track_mm": 59,
        "process": {"center_mm": 1.0, "edge_mm": 0.85, "air_mm": 0.55},
    }
    if args.glass:
        target["glass_path"] = str(args.glass)
    args.output.mkdir(parents=True, exist_ok=False)
    for budget in (0, 60):
        record = optimize(seed, target, budget, weights={"distortion": 7})
        model = zmx(record["lens"]).decode("utf-16")
        model = model.replace("ODA sequential study", "LightEye LE50")
        base = args.output / f"LE50_{budget}"
        base.with_suffix(".zmx").write_bytes(model.encode("utf-16"))
        # The optimizer's original model hash predates the NAME change.
        record.pop("model_sha256", None)
        base.with_suffix(".json").write_text(
            json.dumps(record, ensure_ascii=False, allow_nan=False, indent=2),
            encoding="utf-8",
        )
        print(base.name, "geometrical field RMS [um]", record["after"]["rms_um"])


if __name__ == "__main__":
    main()
