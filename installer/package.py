"""Build the per-user source installer without collecting a Python runtime."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

FIXED = [
    "LICENSE", "THIRD_PARTY_NOTICES.md", "main.py",
    "installer/bootstrap.py", "installer/FirstRun.txt", "installer/requirements.txt",
    "tools/agent_candidate_worker.py", "tools/r7_merit_export.py",
    "tools/r4_optimize_worker.py", "tools/optiland_eval.py",
    "tools/optiland_backend.py", "tools/optiland_bundle.py", "tools/zos_broker.py",
    "tools/harness_optical_ops.py", "tools/sequential_opt_worker.py",
]
RESOURCE_TYPES = {
    ".py", ".md", ".txt", ".js", ".html", ".css", ".ico", ".png", ".svg",
    ".json", ".yaml", ".ttf", ".woff2", ".zmx", ".csv",
}
PRIVATE_NAMES = {"settings.json", "providers.json", "credentials.json",
                 "provider_config.json", "secure.dat", "log.txt"}


def source_files(root: Path) -> list[Path]:
    """Enumerate reviewed inputs only. Reject junctions and accidental private files."""
    files = [root / rel for rel in FIXED]
    if (root / "NOTICE").is_file():
        files.append(root / "NOTICE")
    listing = root / "installer/runtime-files.txt"
    items = listing.read_text(encoding="utf-8-sig").splitlines()
    if len(items) != len(set(items)):
        raise ValueError("Duplicate installer payload path.")
    for item in items:
        rel = Path(item)
        if (len(rel.parts) < 2 or rel.parts[0] not in ("app", "resources")
                or rel.drive or ".." in rel.parts or ":" in item or rel.as_posix() != item):
            raise ValueError(f"Unsafe installer input: {item}")
        if rel.name.lower() in PRIVATE_NAMES:
            raise ValueError(f"Unexpected private file: {item}")
        allowed = {".py"} if rel.parts[0] == "app" else RESOURCE_TYPES
        if rel.suffix.lower() not in allowed:
            raise ValueError(f"Review unexpected installer input: {item}")
        files.append(root / rel)
    if "resources/sample_data/README.md" not in items:
        raise ValueError("Include the provenance of public teaching examples.")
    for p in files:
        if p.resolve() != p or not p.is_file():
            raise ValueError(f"Missing or redirected installer input: {p}")
    if (root / ".git").exists():
        tracked = subprocess.check_output(
            ["git", "-C", str(root), "ls-files", "-z"], encoding="utf-8").split("\0")
        missing = {p.relative_to(root).as_posix() for p in files + [listing]} - set(tracked)
        if missing:
            raise ValueError(f"Review and stage the following installer inputs: {sorted(missing)}")
    return sorted(files)


def stage_sources(root: Path, payload: Path) -> None:
    for src in source_files(root):
        dest = payload / src.relative_to(root)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if src.name == "FirstRun.txt":
            # Inno Setup's plain text reader detects UTF-8 using the BOM.
            dest.write_bytes(src.read_text("utf-8-sig").encode("utf-8-sig"))
        else:
            shutil.copyfile(src, dest)


def build_launcher(root: Path, stage: Path, version: str) -> None:
    csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    if not csc.is_file():
        raise SystemExit("Install the Microsoft .NET Framework 4.x C# compiler.")
    source = (root / "installer/LightEye.cs").read_text("utf8")
    (stage / "LightEye.cs").write_text(source.replace("APP_QUAD_VERSION", version + ".0"),
                                       encoding="utf-8-sig")
    subprocess.run([str(csc), "/nologo", "/target:winexe", "/platform:x64",
                    "/optimize+", "/debug-", "/win32icon:payload/resources/icon.ico",
                    "/out:payload/LightEye.exe", "LightEye.cs"], cwd=stage, check=True)


def inventory(payload: Path) -> dict[str, str]:
    return {p.relative_to(payload).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(payload.rglob("*")) if p.is_file()}


def compile_installer(root: Path, dist: Path, temp: Path, iscc: Path,
                      version: str, compiler_path) -> Path:
    name = f"LightEye-Setup-{version}"
    out = dist / "installer"
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="setup-", dir=temp) as work:
        stage = Path(work)
        payload = stage / "payload"
        stage_sources(root, payload)
        build_launcher(root, stage, version)
        entries = inventory(payload)
        record = json.dumps({"version": version, "files": entries}, indent=2) + "\n"
        (payload / "Payload.json").write_text(record, "utf-8", newline="\n")
        script = (root / "installer/LightEye.iss").read_text("utf-8-sig")
        (stage / "LightEye.iss").write_text(script, "utf-8-sig")
        subprocess.run([str(iscc), "LightEye.iss"], cwd=compiler_path(stage), check=True)
        setup = out / f"{name}.exe"
        shutil.copyfile(stage / "out" / setup.name, setup)
        shutil.copyfile(payload / "Payload.json", out / f"{name}.payload.json")
        return setup
