# Contributing to LightEye

We welcome optical engineering, physics, education, design, software and AI contributions.

## Start with evidence and provenance

- Keep the Z Code Harness in charge of optical-design reasoning and candidate progression.
- Verify every data file's licensing and permission to redistribute before proposing it. The Apache-2.0 software license does not cover externally owned design data.
- Never submit a credential, settings file, provider configuration, private model session, local filesystem path, licensing binary, proprietary glass catalogue, client lens or restricted research report.
- Do not fabricate optical results, historical attribution, Git commits or test status.
- State units, prescription assumptions, sources, reference wavelength and target image surface.

## Change proposal

Open a GitHub issue if a behavioral, architecture, workflow or data-rights decision needs discussion. For small fixes, send a pull request with one focused change. Preserve unrelated changes and established project history. Describe affected modules, risks and compatibility changes.

Optical changes should identify the source ZMX and SHA-256, object conjugate, surface types, stop, entrance pupil or NA, full/half field, wavelengths and weights, glass catalog hashes, image-space convention, ray sampling, engine/version, failed rays and all compared metrics. Describe performance as an open-engine simulation, measured OpticStudio output, independent reproduction, or a hypothesis. Do not use a screenshot or merit scalar as a substitute for the evidence.

## Local checks

Install development dependencies as described in [DEVELOPMENT.md](DEVELOPMENT.md), then run:

~~~powershell
& $python -m pytest -q -rs
& $python -X utf8 tools/check_release_consistency.py --source-only
~~~

Tests tagged real_cli or real_zemax are excluded by default. Without local models or licensed tools, mark them not verified. They can consume external API credits or an OpticStudio license.

## Review

Check the final staged diff and all new paths for secrets, personal data, binaries, unapproved source material and generated output. Reviews cover implementation, provenance, privacy, test scope and permission. No CLA or signed contributor certificate is currently required. Contributions are subject to the repository license and the rights contributors hold in their work.
