"""Local-only, reproducible catalog. No redistribution of books or design files."""

import csv
import json
import os
import sqlite3
import tempfile
from pathlib import Path
from .prescription import digest, number, parse_zmx

if __package__ == "studio":  # standalone design_studio.py in an isolated CLI
    from core.oda_paths import oda_root
else:
    from ..core.oda_paths import oda_root


def default_db():
    return oda_root() / "Runtime" / "optics" / "library-v1.sqlite"


def csv_rows(path):
    if path.exists():
        with path.open(encoding="utf-8-sig", newline="") as f:
            yield from csv.DictReader(f)


def sources(root):
    data = root / "Optical_Design_Dataset"
    for f in sorted(data.glob("11_Incremental_Phase3/*/metadata.json")):
        for m in json.loads(f.read_text("utf-8-sig"))["designs"]:
            yield f.parent / m["zemax_path"], m, "book"
    five = root / "Optical_Design_Dataset_Phase3" / "Round5_Production"
    files = {p.stem: p for p in five.rglob("*.zmx")}
    for m in csv_rows(five / "round5_results.csv"):
        if m.get("validation") == "PASS" and m["case_id"] in files:
            yield files[m["case_id"]], m, "book"
    extra = {x["design_id"]: x for x in csv_rows(data / "05_Metadata" / "global_index.csv")}
    poc = root / "ODC_Retrieval_POC_001/dataset_index/records.jsonl"
    if poc.exists():
        with poc.open(encoding="utf-8-sig") as f:
            for line in f:
                m = json.loads(line)
                p = Path(m["source_file"])
                if p.suffix.lower() == ".zmx":
                    meta = extra.get(m["case_id"], {})
                    yield p, {**meta, **m}, "archive"
    for folder in (
        data,
        root / "Optical_Design_Dataset_Phase2",
        root / "Book_Reconstruction_Phase1",
        root / "Book_Reconstruction_Phase1_20261124",
        root / "optical_skill_lab",
        root / "third_party",
    ):
        for p in sorted(folder.rglob("*.zmx")):
            if not set(part.lower() for part in p.parts) & {
                "_work",
                "reference_solution_sealed",
                "blind_reproduction_pack",
                ".git",
                "zmx_proxies",
                "logs",
            }:
                yield p, {"case_id": p.stem, "source": folder.name}, "inventory"


def describe(p, data, m, origin):
    d = parse_zmx(data)
    rows = d["surfaces"][1:-1]

    def first(*keys):
        return next((m[k] for k in keys if m.get(k) not in (None, "", "-")), None)

    def val(*keys):
        return next((number(m.get(k)) for k in keys if number(m.get(k)) is not None), None)

    glass = [s["glass"] for s in rows if s["glass"] and s["glass"] != "MIRROR"]
    field = max(map(abs, d["fields_y"]), default=None)
    wd = d["surfaces"][0]["t"]
    air = not d["surfaces"][0]["glass"]
    status = str(first("validation", "verification_status") or "not_verified")
    valid = status.startswith("PASS") or m.get("zos_loadable") is True or status == "traced"
    quality = first("reproduction_grade", "quality_grade") or "unverified"
    name = first("design_name", "notes", "source_ref") or p.stem
    form = (
        ["singlet", "doublet", "triplet"][len(glass) - 1]
        if 1 <= len(glass) <= 3
        else "multi-element"
    )
    if any(s["type"] != "STANDARD" or s["k"] for s in rows):
        form += " special/aspheric"
    if any(s["glass"] == "MIRROR" for s in rows):
        form += " mirror"
    uid = str(m.get("case_id") or p.stem)
    efl = val("efl_measured_mm", "efl_mm", "efl_source_mm")
    return dict(
        id=uid,
        title=str(name)[:180],
        origin=origin,
        source=first("source_book", "source_ref", "source", "source_url") or p.stem,
        url=m.get("source_url"),
        page=first("printed_page", "source_pages"),
        license=first("license_status", "license") or "internal reference only, verify rights",
        status=status[:140],
        grade=quality,
        verified_load=valid,
        sha256=d["sha256"],
        category=first("category", "system_type"),
        system=m.get("system_type"),
        application=first("subcategory", "notes"),
        form=form,
        glass=list(dict.fromkeys(glass)),
        elements=len(glass),
        surfaces=len(rows),
        efl_mm=efl,
        f_number=val("fno_measured", "f_number", "fno_source"),
        na=val("na_measured", "na", "na_source"),
        wd_mm=wd if air and wd and 0 < wd < 1e6 else None,
        wd_definition="object to S1 vertex in air, finite only",
        field_type=d["field_type"],
        max_abs_y=field,
        half_angle_deg=field if d["field_type"] == "angle_deg" else None,
        spectral_um=d["wavelengths_um"],
        catalog_fov_deg=m.get("fov_deg"),
        evidence="measured"
        if number(m.get("efl_measured_mm")) is not None
        else "catalog or unknown",
        warnings=[
            k
            for k, c in [
                ("multiple configurations", d["configurations"] > 1),
                ("missing coordinates", not d["fields_y"]),
                ("retrace before use", not valid),
                ("engineering approximation", "ENGINEER" in str(quality)),
            ]
            if c
        ],
    )


def build(root, target=None):
    root = Path(root).resolve(strict=True)
    db = Path(target or default_db())
    db.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=db.parent, delete=False) as f:
        tmp = Path(f.name)
    con = sqlite3.connect(tmp)
    seen, paths, audit = (
        set(),
        set(),
        dict(files=0, duplicates=0, rejected=[], indexed=0, by_origin={}),
    )
    try:
        con.execute(
            "CREATE TABLE rx (id TEXT PRIMARY KEY, sha TEXT UNIQUE, path TEXT, tags TEXT, meta TEXT)"
        )
        for path, m, origin in sources(root):
            try:
                path = path.resolve(strict=True)
                if path in paths or not path.is_relative_to(root):
                    continue
                paths.add(path)
                audit["files"] += 1
                data = path.read_bytes()
                h = digest(data)
                expected = m.get("source_sha256") or m.get("sha256")
                if expected and h != expected:
                    raise ValueError("source hash changed")
                if h in seen:
                    audit["duplicates"] += 1
                    continue
                record = describe(path, data, m, origin)
                if con.execute("select 1 from rx where id=?", (record["id"],)).fetchone():
                    record["id"] += "-" + h[:10]
                tags = " ".join(
                    str(record.get(k) or "")
                    for k in (
                        "id",
                        "title",
                        "source",
                        "category",
                        "form",
                        "system",
                        "glass",
                        "application",
                        "origin",
                    )
                ).lower()
                meta = json.dumps(
                    record, ensure_ascii=False, separators=(",", ":"), allow_nan=False
                )
                con.execute(
                    "insert into rx values (?,?,?,?,?)", (record["id"], h, str(path), tags, meta)
                )
                seen.add(h)
                audit["indexed"] += 1
                audit["by_origin"][origin] = audit["by_origin"].get(origin, 0) + 1
            except (ValueError, OSError, KeyError, IndexError, TypeError, OverflowError) as e:
                audit["rejected"].append([path.name, str(e)[:90]])
        if not seen:
            raise ValueError("No supported optical designs found. Current library preserved.")
        con.commit()
        con.close()
        os.replace(tmp, db)
    finally:
        con.close()
        tmp.unlink(missing_ok=True)
    audit["bytes"] = db.stat().st_size
    return audit


def search(text="", target=None, limit=10, *, db=None, verified=False):
    """Numeric scalar = soft preference, [lo,hi] = hard interval, band = coverage."""
    target = target or {}
    keys = {
        "efl_mm",
        "f_number",
        "na",
        "wd_mm",
        "half_angle_deg",
        "elements",
        "surfaces",
        "band_um",
    }
    if set(target) - keys:
        raise ValueError("Supported criteria " + str(sorted(keys)))
    tokens = (
        text.lower()
        .replace("三片式", "triplet")
        .replace("望远镜", "telescope")
        .replace("显微", "microscope")
        .replace("内窥镜", "endoscope")
        .split()
    )
    args = ["%" + x.replace("%", "!%").replace("_", "!_") + "%" for x in tokens]
    sql = "SELECT meta FROM rx" + (
        " WHERE " + " AND ".join(["tags LIKE ? ESCAPE '!'"] * len(tokens)) if tokens else ""
    )
    results = []
    conn = sqlite3.connect(Path(db or default_db()).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        for (raw,) in conn.execute(sql, args):
            r = json.loads(raw)
            if verified and not r["verified_load"]:
                continue
            loss = 0 if r["verified_load"] else 0.35
            for key, want in target.items():
                x = r.get(key)
                if key == "band_um":
                    band = r["spectral_um"]
                    if not band or min(band) > want[0] or max(band) < want[1]:
                        break
                elif isinstance(want, list):
                    if x is None or not want[0] <= x <= want[1]:
                        break
                elif x is None:
                    loss += 1.2
                else:
                    loss += abs(x - want) / max(0.01, abs(want), abs(x))
            else:
                results.append((loss, r["id"], r))
    finally:
        conn.close()
    return [
        dict(r, metadata_distance=round(loss, 5))
        for loss, _, r in sorted(results)[: max(1, min(int(limit), 100))]
    ]


def retrieve(uid, db=None):
    con = sqlite3.connect(Path(db or default_db()).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        row = con.execute("select path,sha,meta from rx where id=?", (uid,)).fetchone()
    finally:
        con.close()
    if not row or Path(row[0]).suffix.lower() != ".zmx":
        raise ValueError("Unknown ID")
    b = Path(row[0]).read_bytes()
    if digest(b) != row[1]:
        raise ValueError("Changed source. Reindex and verify before use.")
    return b, json.loads(row[2])
