# Optical data and case catalogue

This catalogue is the boundary between a software release and data redistribution. A public source repository, book transcription, ZMX file or literature diagram is not covered by the LightEye source license. Review every file record and its link/version before copying or redistributing a design.

## Complete prescription audit

The initial legacy catalogue audit enumerated **2,257 third-party and archival records**. The two independently authored LightEye LE50 models are listed separately in resources/sample_data/manifest.csv. **299 third-party files** carry individualized source/license evidence sufficient for this release and are listed in prescriptions.csv as released data. Each has an in-bundle attribution record and retains available source copyright and conditions. The remaining **1,958** have metadata and file hashes only, with public source links or bibliographic details wherever available. They are excluded from the open bundle when the original source did not grant redistribution or permissions were not sufficiently clear. A downstream repository MIT license does not create a license for third-party copies inside that repository.

No offline Git blob of a restricted design is included solely to improve the search experience. An index hit is not a candidate lens until a user provides an authorized file. The catalog contains source references and fingerprints, not a copy of the withheld lens library.

## Bundle contents and verification

- prescriptions.csv identifies record ID, original filename, SHA-256, source and public rights status. Records with direct publication rights are distinguished from records available by index only.
- The reviewed file allowlist and human-readable data terms are provided inside examples/prescriptions/OpenDesigns.zip. Preserve each original license, copyright, attribution and disclaimer intact.
- No Zemax commercial software, local prescription from a textbook transcription, licensed model catalog, API credential or user session is required for the public demonstration.
- Original stable hashes identify prescription bytes. Never refresh a hash after modification as though it represented the source.

## Build a local searchable catalogue

Obtain and extract the source ZIP. The library importer is not shipped in the Windows GUI setup. Read each source term, then use the source-only importer with a **new** output directory. It does not overwrite the application, the active workspace or an existing database.

~~~powershell
$python = (Resolve-Path ".\.venv\Scripts\python.exe").Path
& $python -X utf8 tools/import_prescriptions.py --output "$env:USERPROFILE\Documents\LightEyeResearch\Run-001"
~~~

By default this builds the permitted public subset and its searchable index. To import user-supplied paths, first confirm that their owner grants the contemplated use and redistribution. The option takes a file list. Imported paths and contents stay in that user-selected local folder. A user must separately verify access rights and citation.

## Released cases

| ID | Description | Engine/source |
| --- | --- | --- |
| LE50 Cooke baseline | Independently authored three-element spherical objective baseline | LightEye author / Optiland 0.6.3 |
| LE50 Cooke trial | Independently authored locally optimized design candidate, not a commercial prescription | LightEye author / Optiland 0.6.3 |
| 80 mm MV | Historical research performance summary in report | Source prescription retained privately; arithmetic check only |
| Endoscope | Historical candidate thickness review in report | Original legacy run retained privately; raw samples not redistributed |

Only LE50 includes model and standalone analysis data for full local independent reuse. The report is not an additional authorization grant for its historical studies.

## Open-engine environment reference

[Optiland environment](../evidence/P4_R2_OSS/requirements-lock-optiland.txt) gives primary observed package versions, not a full hash-locked platform matrix. The Optiland release, direct and indirect dependency licenses and underlying scientific model restrictions should be reviewed before another binary redistribution.

## Source selection and publication changes

To propose a prescription for publication, preserve original media without editing it, identify owner, accession/version, exact grant or license, derivative rights, territory/term if relevant, material file, applicable source notices and stable hashes. Projects are accepted for release only with evidence of redistribution permission. If the evidence covers code but not bundled data, distribute the software only.

## Reuse and attribution

| Included ZMX files | Evidence | Conditions |
| ---: | --- | --- |
| 259 | Daniel J. Reiley, MIT grant in each file | Retain copyright, permission notice and warranty disclaimer. [Site policy](https://www.lens-designs.com/note-on-ip) |
| 27 | Imaging Optics, Cambridge University Press, explicit terms inside each prescription | Preserve the whole grant, conditions and disclaimer with the design |
| 13 | Ten Figshare files and three Zenodo files under CC BY 4.0 | Credit each author, link the original work and [license](https://creativecommons.org/licenses/by/4.0/), state any changes. File digests checked against repository records |

[Catalogue](prescriptions.csv) · [Rights notices](DATA_NOTICES.txt) · [Reviewed archive](../../examples/prescriptions/OpenDesigns.zip) · [LE50](../../resources/sample_data/manifest.csv)

The archive includes ATTRIBUTION.csv and DATA_NOTICES.txt. No blanket rights are inferred from mirror terms. Publication does not imply clearance to practice patented designs. Some references have bibliographic information only.

To add an authorised local model, pass `--local "C:\Optics\example.zmx"` and optionally `--local-only` with a fresh output directory. For a new installation the index can be made available to Harness by copying `library-v1.sqlite` to `<data root>\Runtime\optics` if there is no existing index. Keep the import directory at its original path. The index refers to source files there. For an existing library, select an independent test data root first.
