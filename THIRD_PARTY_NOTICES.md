# Third-party, optical-data and licensing notices

## LightEye source

Independent, LightEye-authored software is released under [Apache License 2.0](LICENSE). Read [NOTICE](NOTICE) for attributions and project origin. Neither the LightEye name nor another trademark may be used to imply endorsement.

Apache-2.0 covers only LightEye contributions and work for which the team can grant those rights. It does not extend to commercial OpticStudio, glass catalogs, paid provider API, scientific reference data, material representations, third-party binaries or other owners' designs.

## Direct application and build dependencies

| Component | Use | Terms and distribution boundary |
| --- | --- | --- |
| CPython 3.13 | Application runtime installed by the user before launch | Python Software Foundation License and separate bundled components |
| PySide6 and Qt 6 | Desktop, Qt WebEngine and WebChannel | PySide6 distributions offer LGPL/GPL/commercial licensing choices. Check the exact selected wheel, dynamic-linking conditions, Qt module and corresponding source. |
| NumPy and SciPy | Numerical and local image tools | BSD-family or component licenses. Consult installed distribution metadata and bundled native-component notices. |
| Requests | Public source retrieval | Apache-2.0, subject to its source notice. |
| Optiland 0.6.3 and dependencies | Independent optical engine used to analyse the bundled samples | Optiland is MIT licensed. Check the exact source release and every installed transitive dependency. The GUI Setup does not include the separate environment. |
| PyYAML, PyInstaller, pytest and helpers | Runtime parsing, build and tests | Their exact distribution metadata and LICENSE files control. Some are not needed at runtime. |
| Inno Setup 6.7.3 | Windows Setup construction | Compiled Windows installer contains setup runtime and English messages. The compiler is a separate tool. [Inno Setup license](https://jrsoftware.org/files/is/license.txt). |
| Inter | UI font (TTF and CSS web font) | SIL Open Font License 1.1. Keep resources/fonts/Inter-OFL.txt and resources/ui/assets/Inter-OFL.txt with the font. |
| .NET Framework compiler | Launcher build | OS toolchain, not a license to redistribute arbitrary Microsoft runtimes. |

The application installation requires PySide6, PyYAML, keyring, pywin32, pythonnet, psutil, NumPy, SciPy and Requests. installer/requirements.txt constrains the supported direct versions, not every transitive binary. A fresh installer downloads only after user consent. The Setup does not claim that dynamically resolved package versions constitute a complete release-level SBOM. Inspect exact package licenses and accompanying Qt notices for the environment actually used.

Before redistributing a local frozen build, audit each included wheel, DLL, native library, Qt plugin, WebEngine content, certificate authority store and transitive component, including notice and source-code provision obligations. Do not assume the public source-installer audit covers a PyInstaller directory.

## Optical programs and services

Ansys Zemax OpticStudio and ZOS-API are third-party commercial products. Installation, license files, glass catalogs, credentials and vendor binaries are the user's responsibility. LightEye has no Ansys or Zemax endorsement. Use remains subject to each current license.

Optiland and its individual releases have their own open-source license and transitive dependencies. Set up a separate environment and inspect the exact release's license. No dependency environment in this software replaces the user's independent check.

Z Code CLI, model suppliers and search or hosting services are third-party services. Use requires separately installed software, an account, network access and terms appropriate for the data. LightEye does not distribute an API key, model provider profile or Z Code account. Never transmit restricted lens data to an unapproved provider or public search endpoint.

## Optical files and data

The separate file-level ledger at docs/data/prescriptions.csv is the authority for shipped prescription provenance, hashes, source and license disposition. Do not assume source-repository licensing applies to an indexed upstream file. See [the per-file terms](docs/data/README.md), [notices](docs/data/DATA_NOTICES.txt) and ATTRIBUTION.csv in [the original data package](examples/prescriptions/OpenDesigns.zip).

The two LE50 Cooke-type ZMX files are independently authored by the LightEye team, released under Apache-2.0, and listed with their exact hashes in resources/sample_data/manifest.csv. They have only independent Optiland 0.6.3 simulation evidence under the declared conditions. There is no real Zemax acquisition or commercial material catalog included. Historical machine-vision and endoscope source systems are not distributed by this release.

No optical prescription or retrieved patent/article text becomes LightEye source merely because an index or search result includes its URL. External source terms, citations and access restrictions continue to apply.

## Package references

[PSF](https://docs.python.org/3/license.html) · [Qt for Python](https://doc.qt.io/qtforpython-6/licenses.html) · [Qt WebEngine / Chromium](https://doc.qt.io/qt-6/qtwebengine-licensing.html) · [Inter OFL](resources/fonts/Inter-OFL.txt) · [Optiland](https://github.com/optiland/optiland)

[psutil](https://github.com/giampaolo/psutil) uses BSD-3-Clause. [keyring](https://github.com/jaraco/keyring), [pythonnet](https://github.com/pythonnet/pythonnet), [PyYAML](https://github.com/yaml/pyyaml) and [pytest](https://docs.pytest.org/en/stable/license.html) use MIT. [pywin32](https://github.com/mhammond/pywin32) has its own PSF-style terms. [Node.js](https://github.com/nodejs/node/blob/main/LICENSE) includes MIT and third-party licenses. [PyInstaller](https://pyinstaller.org/en/stable/license.html) uses GPL with a distribution exception. The frozen build remains local. [Historical references](docs/references/SOURCE_REGISTRY.md) list external design influences and experiments separately from shipped dependencies.

See the [tested desktop package versions](docs/DEPENDENCIES.md) and [publication record](docs/PUBLICATION.md) in the full source distribution.
