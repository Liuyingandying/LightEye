"""Release consistency gate: one version everywhere, verified before release.

Single source of truth: app/config.py APP_VERSION.

Checked artifacts:
  - installer/LightEye.iss  (#define MyAppVersion, VersionInfoVersion)
  - version_info.txt                        (FileVersion, ProductVersion)
  - resources/ui/index.html                 (rail-version badge)
  - dist/installer/LightEye-Setup-<v>.exe  (built artifact, unless --source-only)
  - CHANGELOG.md                            (## [v] entry exists)

Usage:
    python tools/check_release_consistency.py               # gate: exit 1 on drift
    python tools/check_release_consistency.py --json        # machine-readable report
    python tools/check_release_consistency.py --source-only # skip built installer check
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import config  # noqa: E402


def check(source_only: bool = False) -> dict:
    v = config.APP_VERSION
    quad = f"{v}.0"
    results: list[dict] = []

    def add(name: str, path: Path, ok: bool, detail: str) -> None:
        results.append({"check": name, "file": str(path), "ok": ok, "detail": detail})

    # .iss
    iss = ROOT / "installer" / "LightEye.iss"
    if iss.exists():
        text = iss.read_text(encoding="utf-8")
        add("iss MyAppVersion", iss, f'#define MyAppVersion "{v}"' in text,
            f'expect #define MyAppVersion "{v}"')
        add("iss VersionInfoVersion", iss, f"VersionInfoVersion={quad}" in text,
            f"expect VersionInfoVersion={quad}")
        location = r"{localappdata}\Programs\LightEye"
        add("iss default install directory", iss,
            f"DefaultDirName={location}" in text.splitlines() and "UsePreviousAppDir=yes" in text.splitlines(),
            f"expect {location} by default (updates reuse the last directory)")
    else:
        add("iss exists", iss, False, "missing")

    # version_info.txt
    vi = ROOT / "version_info.txt"
    if vi.exists():
        text = vi.read_text(encoding="utf-8")
        n = len(re.findall(rf"u'(?:File|Product)Version', u'{re.escape(quad)}'", text))
        add("version_info File/ProductVersion", vi, n == 2,
            f"found {n}/2 occurrences of {quad}")
    else:
        add("version_info exists", vi, False, "missing")

    # UI badge
    html = ROOT / "resources" / "ui" / "index.html"
    if html.exists():
        text = html.read_text(encoding="utf-8")
        add("ui rail-version", html, f'id="rail-version">v{v}<' in text,
            f'expect rail-version v{v}')
    else:
        add("ui exists", html, False, "missing")

    # built installer artifact (only when checking a built release)
    setup = ROOT / "dist" / "installer" / f"LightEye-Setup-{v}.exe"
    if not source_only:
        add("dist installer name", setup, setup.exists(),
            f"expect {setup.name}" + ("" if setup.exists() else " (not built)"))

    # changelog
    chlog = ROOT / "CHANGELOG.md"
    if chlog.exists():
        text = chlog.read_text(encoding="utf-8")
        add("changelog entry", chlog, f"## [{v}]" in text, f"expect ## [{v}]")

    else:
        add("changelog entry", chlog, False, "missing")
    ok = all(r["ok"] for r in results)
    return {"version": v, "ok": ok, "results": results}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--source-only", action="store_true",
                    help="skip the built installer artifact check (pre-build gate)")
    args = ap.parse_args()
    report = check(source_only=args.source_only)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"release version source: app/config.py APP_VERSION = {report['version']}")
        for r in report["results"]:
            print(f"  [{'PASS' if r['ok'] else 'FAIL'}] {r['check']}: {r['detail']}")
        print("RELEASE-CONSISTENCY:", "OK" if report["ok"] else "DRIFT")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
