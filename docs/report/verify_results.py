"""Recompute the numerical comparisons in sections 11.2–11.4 of the LightEye report.

Run with Python 3.9+ (standard library only). Inputs are selected historical
simulation samples and surface measurements. This does not run an optical
engine or certify the manufacturability of a design.
"""

import json
from pathlib import Path


def at_50_lpmm(field, direction):
    """Linearly interpolate a single field and orientation."""
    low, high = field["frequency_lp_per_mm"]
    left, right = field[direction]
    if not low <= 50 <= high or low == high:
        raise ValueError("Expected a nonzero interval bracketing 50 lp/mm")
    return left + (right - left) * (50 - low) / (high - low)


def check(value, expected, decimals):
    if round(value, decimals) != expected:
        raise ValueError(f"expected {expected}, got {value}")


def main():
    data = json.loads(Path(__file__).with_name("research_metrics.json").read_text("utf-8"))
    if data["schema"] != "lighteye.report.v1":
        raise ValueError("Unknown report data format")

    versions = data["MV80"]
    expected = [
        ("01_first", 13.4133, 0.26610, 0.07531),
        ("02_target", 7.8600, 0.52475, 0.51402),
        ("03_review", 7.2200, 0.51227, 0.60537),
    ]
    if len(versions) != len(expected):
        raise ValueError("Unexpected MV80 version count")
    for row, (name, rms, minimum, edge) in zip(versions, expected):
        fields = row["fft_mtf"]
        if row["version"] != name or [f["half_field_deg"] for f in fields] != [0, 7, 10]:
            raise ValueError("Unexpected MV80 version or field order")
        worst_rms = max(row["rms_by_field_um"])
        min_t = min(at_50_lpmm(f, "T") for f in fields)
        edge_s = at_50_lpmm(fields[-1], "S")
        check(worst_rms, rms, 4)
        check(min_t, minimum, 5)
        check(edge_s, edge, 5)
        print(f"MV80 {name}: worst RMS {worst_rms:.4f} um, "
              f"min T {min_t:.5f}, S at 10 deg {edge_s:.5f}")

    first, target, review = versions
    reduction = 100 * (1 - max(review["rms_by_field_um"]) / max(first["rms_by_field_um"]))
    track_change = review["track_mm"] - target["track_mm"]
    distortion_change = review["max_distortion_percent"] - target["max_distortion_percent"]
    astigmatism_change = review["max_astigmatism_mm"] - target["max_astigmatism_mm"]
    sagittal_change = (at_50_lpmm(review["fft_mtf"][-1], "S")
                       - at_50_lpmm(target["fft_mtf"][-1], "S"))
    tangential_change = (min(at_50_lpmm(f, "T") for f in review["fft_mtf"])
                         - min(at_50_lpmm(f, "T") for f in target["fft_mtf"]))
    check(sagittal_change, 0.09135, 5)
    check(tangential_change, -0.01248, 5)
    check(astigmatism_change, -0.03968, 5)
    check(reduction, 46.2, 1)
    check(track_change, 3.06, 2)
    check(distortion_change, 0.0976, 4)
    print(f"MV80 first to review: worst RMS reduction {reduction:.1f}%")
    print(f"MV80 target to review: track {track_change:+.2f} mm, "
          f"distortion {distortion_change:+.4f} percentage points")
    print(f"MV80 target to review: astigmatism {astigmatism_change:+.5f} mm, "
          f"min T {tangential_change:+.5f}, S at 10 deg {sagittal_change:+.5f}")

    expected_edges = {"seed": 385.15, "iter1": -43.68, "iter2": -61.43, "iter3": -61.19}
    for row in data["V213"]["measurements"]:
        name = row["version"]
        edge_um = 1000 * (row["center_mm"] + row["sag_rear_mm"] - row["sag_front_mm"])
        check(edge_um, expected_edges.pop(name), 2)
        print(f"V213 {name} S4-S5: {edge_um:+.2f} um"
              + (" (surface crossing)" if edge_um < 0 else ""))
    if expected_edges:
        raise ValueError("V213 measurements incomplete")
    print("Report arithmetic matches. All three V213 iterations have negative edge thickness.")


if __name__ == "__main__":
    main()
