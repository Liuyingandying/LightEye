# Optical example reproduction

## LE50 public models and permission

LightEye's independent teaching example is a three-element Cooke-type objective. Its exact baseline and optimized source ZMX files live in resources/sample_data/cooke_triplet/versions. The geometry model and analysis files were independently produced by the LightEye team under the license recorded in resources/sample_data/manifest.csv. To regenerate a new candidate, the script optionally reads a lawful SCHOTT.AGF containing N-BK7 and F2. No glass catalogue is redistributed. Stored Optiland measurements were calculated on the exact released ZMX.

These are simulation examples rather than a sourced or production prescription. Neither model has been optically or physically fabricated. The included imported-compatible measurements were first calculated with Optiland 0.6.3. They have no Zemax origin. Finite-conjugate, aspheric and production-tolerance performance are outside this example.

## Declared setup

- Object at infinity.
- Entrance pupil diameter 10 mm and design F/5.
- Meridional half-field angles: 0°, 14°, 20°.
- Wavelengths: 480, 550 and 650 nm. MTF uses 550 nm.
- Glass: the model labels use N-BK7 and F2. The stored Optiland run uses Optiland material data. The separate SciPy reproduction script uses the actual coefficients in a user-provided glass catalogue. Its labels do not constitute a material certificate or prove grade availability.
- Unit: millimetres. Surface prescription, field and wavelength definitions follow each ZMX and analysis bundle.
- Evaluation: independent Optiland 0.6.3 ray tracing under the packaged sampling and optimizer setup.
- The screening and analysis results are non-sequential-hardware- and non-tolerance-qualified. Do not treat the simulation as actual glass procurement, production validation or performance acceptance.

## Verify the published inputs

Use PowerShell and Python 3.13 with repository test dependencies:

~~~powershell
$python = ".\.venv\Scripts\python.exe"
& $python -X utf8 -c "import hashlib,pathlib; root=pathlib.Path('resources/sample_data/cooke_triplet/versions'); [(print(p,hashlib.sha256(p.read_bytes()).hexdigest())) for p in sorted(root.glob('*/model.zmx'))]"
~~~

The public model manifest is authoritative for exact ZMX hashes. The JSON records are normalized to Git LF. ZMX data is tracked byte-for-byte.

## Recompute both models with Optiland

In Windows PowerShell, from the repository root, create an environment separate from the desktop. Use [the historical version list](docs/evidence/P4_R2_OSS/requirements-lock-optiland.txt) to compare package versions.

~~~powershell
py -3.13 -m venv .venv-opt
$opt = (Resolve-Path ".\.venv-opt\Scripts\python.exe").Path
& $opt -m pip install "optiland==0.6.3"
& $opt -m pip check
$env:ODA_OPTILAND_PYTHON = $opt
$env:ODA_DISABLE_ZEMAX = "1"
$case = Resolve-Path ".\resources\sample_data\cooke_triplet"
$project = Get-Content -Raw -Encoding UTF8 "$case\project.json" | ConvertFrom-Json
$out = Join-Path $env:TEMP ("LE50-" + [guid]::NewGuid().ToString("N"))
foreach ($v in $project.versions) {
    $source = Join-Path $case $v.source_file
    if ((Get-FileHash $source).Hash -ne $v.sha256) { throw "Input hash mismatch" }
    $dest = Join-Path $out $v.label
    & $opt -X utf8 tools/optiland_bundle.py --zmx $source --out-dir $dest
    if ($LASTEXITCODE) { throw "Optiland calculation failed" }
    $m = Get-Content "$dest\metrics.json" -Raw -Encoding UTF8 | ConvertFrom-Json
    if ([Math]::Abs($m.rms_worst_um - $v.spot_worst_rms_um) -gt 0.01) {
        throw "Investigate ray sampling and model differences"
    }
}
~~~

The 0.01 µm check is a reproduction tolerance for this recorded computation. To regenerate the geometry with SciPy use [the generator instructions](examples/README.md) and a licensed SCHOTT.AGF. The baseline and candidate use 0 and 60 trial evaluations. Rerunning only the two stored designs requires no AGF file. Set `ODA_DISABLE_ZEMAX` only in your open-engine shell. For the commercial path, start a fresh shell, configure OpticStudio and its API as described in the [engine guide](docs/OPTICAL_ENGINES_AND_LICENSING.md), open a scratch copy and verify the exact lens and measurement definitions.

## Result interpretation

Initial and optimized ZMX are model candidates. Published worst-field RMS radii are 442.19309 µm and 26.54673 µm respectively for the declared run. This compares initial with optimized under the selected output definition and design. It does not establish full Image Quality, f-theta conformity, vendor-independent MTF equivalence, field correction to another image surface or a manufacturing-ready drawing.

Check trace and ray-loss counts, normalization method, field coordinates, point image reference and frequencies against the metric definition. If a local engine reports a different pupil, field or MTF definition, record and explain the difference before making any comparison. Save all new output outside the repository. Record SHA-256 for source, engine, packages and any user-provided materials.

## Historical research

The report separately summarizes the retained internal ODA 80 mm machine-vision and endoscope records. Those datasets contained commercial/restricted optical inputs or insufficient independent evidence. The public repository keeps neither the complete underlying history nor the original opaque prescriptions. It keeps the documented measurements and limitations that have explicit release clearance. That report-arithmetic check does not retrace an unavailable original design.

## 复核历史研究

运行 `python docs/report/verify_results.py`，复核 [MV80](examples/mv80.csv) 的 50 lp/mm 插值与三轮性能变化，以及[内窥镜](examples/endoscope.csv) S4–S5 的边缘间距。计算只使用[公开的历史数据](docs/report/research_metrics.json)。原始设计受再分发权限制，无法从这些汇总数值重建处方。LE50 的 14° 视场多色 RMS 为 26.54673 μm，单波长点列的最大值为 29.99635 μm。界面使用前者作为综合指标。
