# Build, install and deploy LightEye

## Windows prerequisites

- Windows 10 or 11, x64.
- CPython 3.13 x64 and the standard Windows Python Launcher.
- .NET Framework 4.x compiler and Inno Setup 6 for a release package.
- Ansys Zemax OpticStudio and its licensed ZOS-API only when a Zemax calculation is requested.
- Node.js and Z Code CLI only when Harness is used.
- An independently maintained Python environment with compatible Optiland packages for Optiland execution.

The public source installer does not bundle private profiles, commercial software, licenses, glass libraries, Python/Qt binaries or provider credentials.

## Download the Windows release

Obtain LightEye-Setup-3.0.0.exe and SHA256SUMS.txt from the versioned GitHub release. Recompute SHA-256 locally before execution. This release uses the source-bootstrapper design. Setup copies app source and reviewed runtime files, then starts a lightweight first-run bootstrap. If a Python environment is missing dependencies, the bootstrap explicitly requests permission before creating its isolated environment and downloading the packages from PyPI. Use the virtual environment only for LightEye.

The default install is per-user under LocalAppData. The application stores ongoing projects and histories separately. Upgrades must preserve ODA_ROOT, credential identities and session state. Uninstall removes registered application files, not user data. Do not install into or overwrite an existing user data folder, Zemax folder or public course data directory.

## Source launch

~~~powershell
py -3.13 -m venv .venv
$python = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $python -m pip install --only-binary=:all: -r installer/requirements.txt
& $python -m pip check
& $python -X utf8 main.py
~~~

A first-run workspace is stored under the Windows user's Documents folder unless ODA_ROOT is set. If LightEye detects an existing ODA workspace tree with Workspaces and Runtime folders, it stays under that ODA_ROOT. To test migration or clean start, use an isolated ODA_ROOT and APPDATA. Set process-local environment values in a separate shell and never change Windows user or machine environment globally.

## Build the public source-based installer

Install the documented Python dependencies from an authorized package source. Install Inno Setup 6 separately and ensure a 64-bit .NET Framework compiler is available. In a developer PowerShell terminal at repository root:

~~~powershell
& $python -X utf8 tools/check_release_consistency.py --source-only
& $python -X utf8 build.py --check-sources
& $python -X utf8 build.py --installer-only
& $python -X utf8 tools/check_release_consistency.py
Get-FileHash .\dist\installer\LightEye-Setup-3.0.0.exe -Algorithm SHA256
~~~

The source ZIP includes its original LICENSE, README and source, but excludes .git, credentials, installed engines, build and transient tasks. The installer file allowlist is installer/runtime-files.txt and the additional explicit inputs in installer/package.py. Review all paths. The application build tool uses app/config.py as the single version source and checks the Windows installer version.

The first-run installer contains an application-owned C# launcher, open-source app source, documentation and the Open Font Licensed font. It does not bundle a frozen Python runtime. Publishing it does not redistribute commercial optical products or dynamically fetched Python packages.

## Local frozen application (additional distribution review)

A local directory build can be generated for convenience using PyInstaller and build.py --skip-installer. Unlike the public source installer it embeds the current build environment's third-party runtime binaries and needs a separate license/source/notice audit before any distribution. No local frozen runtime is part of the initial public release.

## Isolated smoke launch

Use an empty data root and a temporary APPDATA. The app's smoke JSON checks Qt WebEngine readiness and a read-only bridge round trip.

~~~powershell
$env:ODA_ROOT = Join-Path $env:TEMP "LightEye-Run-001"
$env:APPDATA = Join-Path $env:TEMP "LightEye-Profile-001"
& $python -X utf8 main.py --smoke-test --no-splash --screenshot "$env:TEMP\LightEye-Smoke.png"
Get-Content "$env:TEMP\LightEye-Smoke.json" -Raw -Encoding UTF8 | ConvertFrom-Json
~~~

This tests a local UI and bridge. It is not a successful model task, a licensed Zemax run or an interaction acceptance test. Verify paths and engine outputs independently.

## Installation and upgrade

Install to a new empty folder. Register a desktop shortcut only when using that distribution. Launch and verify LightEye version. Check that workspaces, task logs and credentials remain on their original user-data root. For in-tree deployments use tools/release_deploy.cmd from the active repository and read its argument defaults before executing. Do not publish a deployment with private inputs, an unreviewed build or user-specific installation directory.
