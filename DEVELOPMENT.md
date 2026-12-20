# LightEye development

## Scope and host

The release targets Windows 10/11 x64, 64-bit CPython 3.13 and PySide6 with Qt WebEngine and WebChannel. Package pins in installer/requirements.txt are compatible ranges for a fresh install. Requirements do not promise a complete bit-for-bit transitive build lock. Use a virtual environment and record platform, Python, package and compiler versions before a release.

The desktop application and UI regression tests work without Zemax or an active model provider. The independent Optiland runtime belongs in a separate Python environment. The offline integration suite also needs Node.js 24 or compatible because UI regressions and fake protocol tests use local child processes. It does not run a live model request. The Harness uses a separately installed Z Code App Server. OpticStudio needs a user-supplied license and API-compatible .NET runtime. None of those environments or private configurations is stored in Git.

## Safe development environment

~~~powershell
$env:PYTHONUTF8 = "1"
$env:ODA_ROOT = (Join-Path $env:TEMP "LightEye-Development")
py -3.13 -m venv .venv
$python = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $python -m pip install --only-binary=:all: -r installer/requirements.txt
& $python -m pip install -r requirements-test.txt
node --version
~~~

Set paths for Z Code, Optiland or Zemax only for the process or virtual environment that needs them. See app/config.py and resources/copilot/core/oda_paths.py for the current detection rules. Never put environment secrets into a .cmd file, fixture, profile, test log or PowerShell history. Avoid configuring a test with personal model-provider profiles.

A test ODA_ROOT must be an isolated, empty directory. Session databases, actual project directories, analysis reports and caches must not point to real user data. Static tests that inspect fixtures do not count as real user-level UI, API, model-provider or optical-engine behavior.

## Checks

~~~powershell
& $python -m pytest -q -rs
& $python -X utf8 tools/check_release_consistency.py --source-only
& $python -X utf8 build.py --check-sources
~~~

The default suite excludes tests marked real_cli and real_zemax. It does not call a live model or vendor application. On hosts missing Windows, UI, database, NumPy or Qt dependencies, report the limitations and run the appropriate subset; the result is not full-suite PASS.

For a real CLI test, use an authorized account and a new model task if service use is acceptable. A version probe is not a real task. Check both protocol request and actual response, and report whether an external request was made. A model output alone does not verify optical trace or manufacturing.

For real Zemax, distinguish launching the API from successful license checkout, loading the intended design, running analysis, saving a changed output and preserving the source. Use a scratch copy and inspect the actual results. Never modify licensing or user settings for the test.

## Data and software changes

Coordinate the data licence manifest and third-party notice for new files. Treat raw historical ODA evidence, optics assets, credentials, account configuration, user directories and screenshots as private until each item has been reviewed. The source catalogue includes an index-only decision for unresolved rights. Do not overwrite those decisions by bulk import.

Conserve Windows ODA workspace compatibility. Preserve the persistent identity ID and existing application installation and authorizations. Keep project-root overrides process-local. Test migrations from a copied fixture, verify file hashes and ensure the source was not changed.

Changes to the packaged runtime must be reflected in installer/runtime-files.txt. Use tools/check_release_consistency.py to check versions, data manifests and inclusion. Do not pack external engine binaries, vendor glass, auth material, users' provider profiles or build-time Conda environment.

## Reproducible source checks

Use a clean source archive, not a checkout containing untracked settings. Rebuild the source installation package with BUILD.md and record the Python/inno versions and SHA-256. Compare hashes for all runtime files. Test the app's offline smoke path with isolated ODA_ROOT, APPDATA, TEMP and a clean profile.

Use a separate Optiland interpreter to run the public LE50 recipe and confirm the source model SHA. See REPRODUCIBILITY.md. Note that deep manufacturing, licensing, optical-measurement and user-facing acceptance each require their own documented evidence.

## Z Code and regression tools

The tested CLI is Z Code 0.18.4 with Node.js 24 on PATH. Its default Windows entry is `%LOCALAPPDATA%\Programs\ZCode\resources\glm\zcode.cjs`. A separate installation can use `gateway.node` and `gateway.zcode_cjs` in the user's application settings and `LIGHTEYE_ZCODE_BUILTIN` for the installed public model catalog. Your provider access stays in the desktop settings. The in-repository catalog fixture exists for offline tests only.

Run `tools\verify_windows.cmd` with `LIGHTEYE_PYTHON` set to the prepared desktop virtual environment, or invoke the listed commands in a PowerShell shell. The [public release record](docs/PUBLICATION.md) gives test and optical verification scope.
