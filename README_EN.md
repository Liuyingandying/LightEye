# LightEye · 光眼

### An open-source AI optical design platform

> ## LightEye
>
> We believe optical design should not be kept out of reach by expensive software, complex tools or barriers to specialist knowledge.
>
> With artificial intelligence and open science, more people can explore optics, understand it and create optical systems of their own.
>
> We will continue to open our own research and development and invite curious people to advance intelligent optical design together.
>
> **For everyone who dreams in light.**
>
> **献给每一位追逐光的人。**

| Project | LightEye · 光眼 |
| --- | --- |
| Co-creators | [Liuyingandying](https://github.com/Liuyingandying) · [HyuN-wwy](https://github.com/HyuN-wwy) |
| Software license | [Apache License 2.0](LICENSE) |
| Version | 3.0.0 · 2026-12-20 |

Start with an imaging requirement and follow each candidate through its prescription, traced rays, performance and manufacturing risks. Z Code Harness leads the design. LightEye keeps the inputs, decisions and results together for inspection. The project grew out of Optical Design Assistant (ODA) and retains its workspace, settings and protocol identifiers.

[中文](README.md) · [Windows release](https://github.com/Liuyingandying/LightEye/releases/tag/v3.0.0) · [Install](BUILD.md) · [Research report](docs/report/LightEye_Research_Report.pdf) · [Word](docs/report/LightEye_Research_Report.docx) · [Reproduce](REPRODUCIBILITY.md)

![Optiland results for the public LE50 triplet in LightEye](docs/media/workbench.png)

Read MTF at a chosen spatial frequency, zoom into the response, and inspect three-color spot diagrams and distortion in the running workbench.

![Interactive Qt desktop demonstration](docs/media/demo.gif)

## What LightEye provides

- **Agent-led design.** Design Contracts retain units, data provenance, assumptions and unresolved questions. Each task gets isolated data, session events, pause/resume, independent candidate states and traceable outputs.
- **Three complementary initial-structure routes.** Use a licensed local design index, search public literature and repositories, or generate a candidate from optical first principles. Both selected sources and missing data are explicit.
- **Equal-condition candidate review.** Compare ray failures, target deviation, trial improvement, degrees of freedom, complexity, fabrication risks and sensitivity. Initial scores alone do not decide whether a promising structure advances.
- **Targeted and comprehensive optimization.** Launch an independent Z Code Harness task from a selected design, preserve it and review the before/after analysis.
- **Two optical engines.** An existing, separately installed licensed Ansys Zemax OpticStudio / ZOS-API and an independent user-managed Optiland environment are different sources of evidence.
- **Imaging visualization.** Review optical layouts, MTF, spot diagrams, ray fans, wavefront, field curvature, distortion and illumination from saved analysis data.
- **Model capability and usage.** Observe real Z Code App Server capability signals and returned usage records. Keep credentials, projects and sessions on the user's computer.
- **Scalable local project history.** Separate designs, analysis bundles, task workspaces and model records.

## Reproducible public example

**LE50**, an independently constructed three-element Cooke-type lens, is shipped with baseline and optimized ZMX models. It uses no third-party commercial prescription or bundled SCHOTT glass library. Real Optiland 0.6.3 calculations cover 480, 550 and 650 nm, object at infinity, 10 mm entrance pupil and meridional half-fields 0°, 14° and 20°. Its worst-field RMS spot radius decreases from **442.193 μm** to **26.547 μm**. Results compare the same definitions on the open-source engine. They are not Zemax measurements, validated product performance or manufacturability acceptance. Input, provenance, hashes, limitations and commands are recorded in [REPRODUCIBILITY.md](REPRODUCIBILITY.md).

![LE50 meridional ray trace at 550 nm](resources/sample_data/cooke_triplet/versions/20261104_214644_optimized/images/layout_cross_section.png)

The [machine vision study](examples/mv80.csv) reduced the worst-field RMS radius from 13.4133 to 7.2200 μm. Its final review added 3.06 mm of track relative to the preceding design. The [endoscope study](examples/endoscope.csv) found crossing surfaces in three successive candidates. These historical measurements support independent arithmetic checks. Their original prescriptions remain restricted.

Of 2,257 historical entries, [299 designs](docs/data/README.md) have file-level or record-level redistribution evidence. The remaining 1,958 entries have searchable metadata and digests. A [local importer](tools/import_prescriptions.py) supports additional authorized files.

## Start using the software

Install 64-bit CPython 3.13, retrieve the [LightEye 3.0.0 release installer](https://github.com/Liuyingandying/LightEye/releases), and verify its SHA-256. If dependencies are missing, the installer asks before creating an isolated Python environment or downloading packages. Optical engines, Z Code CLI, model-provider service, materials and licenses must be configured independently.

For source on Windows PowerShell:

~~~powershell
py -3.13 -m venv .venv
$python = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $python -m pip install --only-binary=:all: -r installer/requirements.txt
& $python -X utf8 main.py
~~~

Without a configured AI service, users can still review the included analysis example. A real Zemax design requires an independently licensed OpticStudio installation. Recompute LE50 with a separate Optiland environment by following [the reproduction instructions](REPRODUCIBILITY.md).

Open **Cooke Triplet 50 mm · Demo** and select **高级光学视图 → 成像分析** to view the sample. For agent tasks, install Node.js and Z Code separately. Choose **对话 → 供应商与模型** to configure the approved provider, endpoint, protocol and model. Review costs and data policy before sending a task.

## Architecture

~~~mermaid
flowchart LR
  S[Requirement and Design Contract] --> W[LightEye desktop]
  W <-->|Local Qt WebChannel| D[Projects, sessions and analysis]
  W --> H[Z Code Harness service]
  H <-->|Z Code App Server · stdio| A[Z Code agent leads design]
  A --> T[Isolated task directory and optical tools]
  T --> Z[User-installed Zemax and ZOS-API]
  T --> O[User-managed Optiland environment]
  Z --> C[Candidate review and engineering constraints]
  O --> C
  C --> D
~~~

See the full [architecture](ARCHITECTURE.md), [engineering criteria and limits](resources/copilot/studio/ENGINEERING.md), and [agent workflow](resources/copilot/STUDIO.md).

## Project documentation

| Guide | Covers |
| --- | --- |
| [Chinese homepage](README.md) | Project introduction and manifesto |
| [USER_GUIDE.md](USER_GUIDE.md) | Use, analysis and token reporting |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Harness, project data and engines |
| [DEVELOPMENT.md](DEVELOPMENT.md) | Development environment and tests |
| [BUILD.md](BUILD.md) | Windows installation, build and deployment |
| [REPRODUCIBILITY.md](REPRODUCIBILITY.md) | Independent optical engine reruns |
| [Data catalogue](docs/data/README.md) | Released prescriptions, indexes and import |
| [Research report PDF](https://github.com/Liuyingandying/LightEye/releases/download/v3.0.0/LightEye-Research-Report-3.0.0.pdf) · [Word](https://github.com/Liuyingandying/LightEye/releases/download/v3.0.0/LightEye-Research-Report-3.0.0.docx) | Formal Chinese report and editable DOCX |

## Co-creators and contributors

LightEye was co-created by [**Liuyingandying**](https://github.com/Liuyingandying) and [**HyuN-wwy**](https://github.com/HyuN-wwy). See [authors](AUTHORS.md) and [citation](CITATION.cff).

Optical designers, students, researchers, software engineers and AI researchers are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) before contributing. Check data rights before sharing optical prescriptions, photos, catalogues or analysis.

---

See the [Chinese project page](README.md).
