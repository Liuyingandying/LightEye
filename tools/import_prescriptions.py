"""Import legally cleared and user-authorised ZMX data into an isolated library."""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "resources/copilot"))
from studio import library

PACKAGE = ROOT / "examples/prescriptions/OpenDesigns.zip"
INDEX = ROOT / "docs/data/prescriptions.csv"


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def bundled(index, package=PACKAGE):
    expected = package.with_suffix(".sha256").read_text("ascii").split()[0]
    data = package.read_bytes()
    if checksum(data) != expected:
        raise ValueError("Unexpected public archive checksum")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        included = {q["id"] + ".zmx": q for q in index.values() if q["decision"] == "included"}
        allowed = set(included) | {"DATA_NOTICES.txt", "ATTRIBUTION.csv"}
        if set(archive.namelist()) != allowed or len(archive.namelist()) != len(allowed):
            raise ValueError("Unexpected ZIP entries")
        for name, row in included.items():
            blob = archive.read(name)
            if checksum(blob) != row["sha256"]:
                raise ValueError(f"Unexpected file checksum for {name}")
            yield row, blob


def local(index, paths):
    for path in paths:
        if not path.is_file() or path.suffix.lower() != ".zmx":
            raise ValueError(f"Expected an individual .zmx file, got {path.name}")
        blob = path.read_bytes()
        h = checksum(blob)
        row = index.get(h, dict(id="LOCAL-" + h[:16], sha256=h, reference=path.stem,
                                source="User-supplied", source_url="", category="",
                                rights="Local use only, verify redistribution rights"))
        yield row, blob


def populate(output, paths=(), include_public=True, package=PACKAGE, index_path=INDEX):
    """Use a new empty output and explicit imports. Never touch the active DB."""
    with Path(index_path).open(encoding="utf-8", newline="") as stream:
        index = {r["sha256"]: r for r in csv.DictReader(stream)}
    output = Path(output).absolute()
    output.mkdir(parents=True, exist_ok=False)
    dataset = output / "Optical_Design_Dataset"
    dataset.mkdir()
    manifest = output / "ODC_Retrieval_POC_001/dataset_index/records.jsonl"
    manifest.parent.mkdir(parents=True)
    groups = [local(index, paths)]
    if include_public:
        groups.insert(0, bundled(index, package))
    seen = set()
    with manifest.open("x", encoding="utf-8") as out:
        for source in groups:
            for row, blob in source:
                if row["sha256"] in seen:
                    continue
                seen.add(row["sha256"])
                if row["id"] not in ("LE-" + row["sha256"][:16],
                                     "LOCAL-" + row["sha256"][:16]):
                    raise ValueError("Invalid catalogue identifier")
                target = dataset / f"{row['id']}.zmx"
                with target.open("xb") as stream:
                    stream.write(blob)
                record = dict(case_id=row["id"], source_file=str(target), sha256=row["sha256"],
                              source=row["source"], source_url=row["source_url"],
                              license=row["rights"], category=row["category"],
                              design_name=row["reference"] or row["id"])
                out.write(json.dumps(record, ensure_ascii=False) + "\n")
    if include_public:
        with zipfile.ZipFile(package) as archive:
            for name in ("ATTRIBUTION.csv", "DATA_NOTICES.txt"):
                (output / name).write_bytes(archive.read(name))
    audit = library.build(output, output / "library-v1.sqlite")
    (output / "import.json").write_text(json.dumps(audit, indent=2), encoding="utf-8")
    return audit


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="New local library directory")
    parser.add_argument("--local", nargs="+", type=Path, default=[], help="Authorised ZMX files")
    parser.add_argument("--local-only", action="store_true", help="Omit the public library")
    args = parser.parse_args()
    if args.local_only and not args.local:
        parser.error("--local-only requires --local")
    report = populate(args.output, args.local, not args.local_only)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
