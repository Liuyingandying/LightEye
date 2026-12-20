# LightEye 3.0.0 publication record

The public Git repository starts from the reviewed ODA 2.3.1 source archive (application commit `2c8980f`, documentation `ea49193`). The original internal repository retains its branches, tags and evidence. The review covered 134 reachable commits and inventoried 2,203 distinct blobs. Its original local paths, session artifacts, unreviewed data and historical binary dependencies are outside the public Git history.

The public file review covers source, tests, prompts, packages, embedded metadata, article links, release graphics and application data. It includes test credentials that are synthetic strings used to verify redaction. No live provider profiles, licensing configuration, installer backup or user workspaces are included. The original distribution is subject to [Apache-2.0](../LICENSE), [third-party exceptions](../THIRD_PARTY_NOTICES.md) and [data terms](data/README.md). The app-only installer uses an explicit payload manifest. External research data is opt-in.

## Local verification on Windows x64

- 622 offline tests passed on the development host in a separate Python 3.13 virtual environment. Two checks skipped for symbolic-link privileges and missing legacy task records. Three live tests excluded. A checkout without the legacy workspace can skip further historical checks.
- Optiland 0.6.3 independently recomputed both LE50 models. The optimized EFL was 50.00950223 mm. OpticStudio 2024 R1 via ZOS-API loaded a scratch copy and returned 50.00950223 mm from EFFL for the same optimized model. The original file hash was unchanged. This checks focal length only. MTF, RMS and the released analysis bundles are Optiland results.
- Z Code CLI 0.18.4 App Server created an isolated session with a local test provider configuration. No paid provider request or new end-to-end autonomous design was used for this test.
- Qt WebEngine captured the public sample without a private profile. The [report](report/LightEye_Research_Report.pdf) separates historical data from current release tests. Independent report arithmetic uses [the recorded samples](report/research_metrics.json).

## Maintaining the project

Both [co-creators](../AUTHORS.md) can review design and software changes. Use pull requests for integration, invite the other maintainer to review changes to data rights, model handling and optical definitions, and keep tagged releases immutable. Record the exact version, repeatable steps and measured result. Keep contact details and unpublished prescriptions out of issues.
