"""Common-budget pilot for centered, spherical, infinity-conjugate refractors.

Meridional fields, 3D ray fans, Sellmeier indices and paraxial entrance pupil.
It is an optional optimizer, not a replacement for full ZOS-API acceptance.
"""

from copy import deepcopy
from math import isfinite
import numpy as np
from scipy.optimize import least_squares
from .engineering import catalog, audit, sag
from .prescription import digest, zmx


def glass(g, waves, path=None):
    if not g:
        return np.ones(len(waves))
    a = catalog(path).get(g)
    if not a or a["formula"] != 2:
        raise ValueError(
            f"{g} needs verified Sellmeier 1 data, use another engine or explicit substitution"
        )
    if "LD" in a and (min(waves) < a["LD"][0] or max(waves) > a["LD"][1]):
        raise ValueError("Wavelength outside glass catalog")
    cd = a["CD"]
    x = np.asarray(waves) ** 2
    return np.sqrt(1 + sum(cd[i] * x / (x - cd[i + 1]) for i in (0, 2, 4)))


def cardinal(rows, index):
    a, b, c, d, n = 1.0, 0.0, 0.0, 1.0, 1.0
    pupil = None
    for j, s in enumerate(rows):
        if s["stop"]:
            pupil = b / a if abs(a) > 1e-10 else None
        power = (index[j] - n) * s["c"]
        c -= a * power
        d -= b * power
        n = index[j]
        if j < len(rows) - 1:
            a += s["t"] * c / n
            b += s["t"] * d / n
    if pupil is None or abs(c) < 1e-10:
        raise ValueError("Afocal or ill-conditioned entrance pupil")
    return -1 / c, -a / c, pupil


def model(spec, target):
    lens = deepcopy(spec)
    rows = lens["rows"]
    if not 2 <= len(rows) <= 64 or sum(bool(s.get("stop")) for s in rows) != 1 or rows[-1]["glass"]:
        raise ValueError("Expected a single stop and air image space")
    if any(
        s.get("type", "STANDARD") != "STANDARD"
        or s.get("k")
        or s.get("even")
        or not isfinite(s["c"])
        or not isfinite(s["t"])
        or s["t"] <= 0
        for s in rows
    ):
        raise ValueError("Only centered positive-space spherical structures supported by pilot")
    for s in rows:
        s["glass"] = spec.get("substitute", {}).get(s["glass"], s["glass"])
        s.setdefault("stop", False)
    f = target["efl_mm"]
    waves = target["waves_um"]
    fields = target["fields_deg"]
    if not (
        0 < f
        and target["f_number"] > 0
        and 1 <= len(waves) <= 24
        and fields[0] == 0
        and 0 < max(fields) < 75
        and all(abs(x) < 75 for x in fields)
    ):
        raise ValueError("Check positive EFL/F#, on-axis and field sampling")
    lens.update(
        epd_mm=f / target["f_number"],
        fields_deg=fields,
        waves_um=waves,
        primary=target.get("primary", len(waves) // 2),
    )
    indices = np.stack([glass(s["glass"], waves, target.get("glass_path")) for s in rows])
    efl, bfl, _ = cardinal(rows, indices[:, lens["primary"]])
    if spec.get("adapt", True):
        if min(efl, bfl) <= 0:
            raise ValueError("Use a positive-conjugate starting point")
        scale = f / efl
        for s in rows:
            s["c"] /= scale
            s["t"] *= scale
            s.pop("semi", None)
        rows[-1]["t"] = bfl * scale
        lens["scale"] = scale
    lens["adapt"] = False
    return lens, indices


def pupil_grid(rings):
    points = [[0.0, 0.0]]
    for i in range(1, rings + 1):
        a = np.arange(6 * i) * (np.pi / (3 * i)) + np.pi / 2
        points.extend(np.stack([i / rings * np.cos(a), i / rings * np.sin(a)], axis=1))
    return np.array(points)


def trace(lens, indices, rings=3):
    rows = lens["rows"]
    field = np.radians(lens["fields_deg"])
    ef, bf, pup = cardinal(rows, indices[:, lens["primary"]])
    grid = pupil_grid(rings)
    dims = (len(field), indices.shape[1], len(grid))
    ux = np.zeros(dims)
    uy = ux + np.sin(field)[:, None, None]
    uz = ux + np.cos(field)[:, None, None]
    x = ux + grid[:, 0] * lens["epd_mm"] / 2
    y = ux + grid[:, 1] * lens["epd_mm"] / 2 - pup * uy / uz
    valid = np.ones(dims, dtype=bool)
    n = 1.0
    aperture = []
    for j, s in enumerate(rows):
        c = s["c"]
        rr = x * x + y * y
        p = uz - c * (ux * x + uy * y)
        disc = p * p - c * c * rr
        valid &= (disc >= 0) & (p > 0)
        dist = c * rr / np.maximum(1e-12, p + np.sqrt(np.maximum(0.0, disc)))
        x = x + dist * ux
        y = y + dist * uy
        z = dist * uz
        height = np.hypot(x, y)
        aperture.append(float(np.max(height)))
        if s.get("semi"):
            valid &= height <= s["semi"] + 1e-7
        nx, ny, nz = -c * x, -c * y, 1 - c * z
        eta = n / indices[j, :, None]
        n = indices[j, :, None]
        cosi = ux * nx + uy * ny + uz * nz
        trans = 1 - eta * eta * (1 - cosi * cosi)
        valid &= (trans >= 0) & (cosi > 0)
        add = np.sqrt(np.maximum(0.0, trans)) - eta * cosi
        ux, uy, uz = eta * ux + add * nx, eta * uy + add * ny, eta * uz + add * nz
        valid &= uz > 0
        hop = (s["t"] - z) / np.maximum(uz, 1e-12)
        x = x + hop * ux
        y = y + hop * uy
        if not np.isfinite(x + y).all() or np.max(np.abs(x) + np.abs(y)) > 1e6:
            raise ValueError("Divergent rays")
    xy = np.stack([x, y], axis=-1)
    centroid = xy.mean(axis=(1, 2))
    delta = xy - centroid[:, None, None, :]
    rms = 1000 * np.sqrt(np.mean(np.sum(delta * delta, axis=3), axis=(1, 2)))
    ideal = ef * np.tan(field)
    distortion = 100 * np.divide(
        xy[:, lens["primary"], 0, 1] - ideal,
        ideal,
        out=np.zeros_like(ideal),
        where=abs(ideal) > 1e-8,
    )
    return dict(
        efl_mm=float(ef),
        bfl_mm=float(bf),
        pupil_z_mm=float(pup),
        f_number=float(ef / lens["epd_mm"]),
        track_mm=float(sum(s["t"] for s in rows)),
        rms_um=rms.tolist(),
        distortion_pct=distortion.tolist(),
        valid_fraction=float(valid.mean()),
        valid_by_field=valid.mean(axis=(1, 2)).tolist(),
        rays=int(valid.size),
        max_heights_mm=aperture,
    ), delta


def envelope(rows, hs, margin):
    radii = [h + margin for h in hs]
    for i, s in enumerate(rows[:-1]):
        if s["glass"]:
            radii[i] = radii[i + 1] = max(radii[i], radii[i + 1])
    return radii


def analyze(lens, indices, target, sensitivity=True):
    m, _ = trace(lens, indices, 5)
    rows = deepcopy(lens["rows"])
    radii = envelope(rows, m["max_heights_mm"], target.get("clear_margin_mm", 0.25))
    for i, s in enumerate(rows):
        s["semi"] = s.get("semi") or radii[i]
    m["engineering"] = audit(
        rows, target.get("process"), m["valid_fraction"], target.get("glass_path")
    )
    m["envelope_mm"] = [s["semi"] for s in rows]

    def margins(k):
        return [v["min_mm"] for v in m["engineering"]["thickness"] if (v["material"] == "air") == k]

    m["min_glass_mm"] = min(margins(False), default=None)
    m["min_air_mm"] = min(margins(True), default=None)
    if sensitivity:
        samples = []
        for i, s in enumerate(rows):
            for k in ["c", "t"]:
                if k == "c" and not s["c"]:
                    continue
                amount = (
                    s["c"] * target.get("fractional_curvature", 0.001)
                    if k == "c"
                    else target.get("spacing_error_mm", 0.02)
                )
                for sign in (-1, 1):
                    test = deepcopy(rows)
                    test[i][k] += sign * amount
                    try:
                        v, _ = trace({**lens, "rows": test}, indices, 5)
                        change = (
                            max(v["rms_um"]) - max(m["rms_um"])
                            if v["valid_fraction"] == 1
                            else None
                        )
                    except ValueError:
                        change = None
                    samples.append((change, i + 1, k, sign * amount))
        vals = [v for v in samples if v[0] is not None]
        worst = max(vals, default=None)
        m["sensitivity"] = dict(
            method="one-at-a-time, fixed image plane, no compensation",
            count=len(samples),
            invalid=len(samples) - len(vals),
            peak_delta_um=worst[0] if worst else None,
            worst=worst,
            spacing_error_mm=target.get("spacing_error_mm", 0.02),
            fractional_curvature=target.get("fractional_curvature", 0.001),
        )
    return m


def optimize(spec, target, budget=12, weights=None):
    weights = weights or {}
    lens, indices = model(spec, target)
    before = analyze(lens, indices, target, False)
    rows = lens["rows"]
    active = [
        (i, k)
        for i, s in enumerate(rows)
        for k in ("c", "t")
        if (k == "t" or s["c"]) and k not in s.get("lock", [])
    ]
    x0 = np.array([rows[i][k] for i, k in active], dtype=float)
    rng = np.array(
        [
            max(abs(v) * 0.6, 0.005) if k == "c" else v * (0.25 if i == len(rows) - 1 else 0.7)
            for v, (i, k) in zip(x0, active)
        ]
    )
    shop = target.get("process", {})
    f = target["efl_mm"]
    n = len(target["fields_deg"])
    count = (
        2 * n * len(target["waves_um"]) * len(pupil_grid(2))
        + n
        + 3
        + len(rows) * 2
        - 2
        + len(active)
    )

    def setvars(x):
        for (i, k), v in zip(active, x):
            rows[i][k] = float(v)

    def residual(x):
        setvars(x)
        try:
            m, delta = trace(lens, indices, 2)
            if m["valid_fraction"] < 1:
                raise ValueError("ray loss")
            delta = delta * 1000 / np.sqrt(delta.shape[1] * delta.shape[2])
            delta[-1] *= weights.get("edge", 1)
            res = [
                (m["efl_mm"] - f) * 300 / f * 10,
                max(0, m["track_mm"] - target.get("max_track_mm", 1e6)) * 80,
                m["track_mm"] * weights.get("compact", 0),
            ]
            res.extend(np.asarray(m["distortion_pct"]) * weights.get("distortion", 4))
            radii = envelope(rows, m["max_heights_mm"], target.get("clear_margin_mm", 0.25))
            for i, s in enumerate(rows[:-1]):
                r = min(radii[i : i + 2])
                edge = s["t"] + sag(rows[i + 1], r) - sag(s, r)
                for key, v in [("center_mm", s["t"]), ("edge_mm", min(edge, s["t"]))]:
                    minimum = shop.get(key if s["glass"] else "air_mm", 0.0)
                    res.append(max(0, minimum + 0.04 - v) * weights.get("manufacture", 300))
            return np.r_[delta.ravel(), res, (x - x0) / rng * weights.get("regularize", 0.5)]
        except (ValueError, OverflowError, FloatingPointError):
            return np.full(count, 1e6)

    if budget and active:
        opt = least_squares(
            residual, x0, bounds=(x0 - rng, x0 + rng), max_nfev=int(budget), x_scale=rng
        )
        setvars(opt.x)
    after = analyze(lens, indices, target)
    for s, r in zip(rows, after["envelope_mm"]):
        s["semi"] = r
    return dict(
        id=spec["id"],
        source=spec.get("source", "agent"),
        lens=lens,
        before=before,
        after=after,
        free_parameters=len(active),
        budget=budget,
        nfev=opt.nfev if budget and active else 0,
        weights=weights,
        model_sha256=digest(zmx(lens)),
    )
