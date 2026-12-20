# LightEye LE50 · public demonstration

LightEye contributors generated the two Cooke-type triplets independently for
this release. The prescriptions, simulation results and rendered layouts here
are available under Apache-2.0. No commercial lens examples or glass catalogues
are included. Version directory names are legacy test identifiers. Actual
generation timestamps are in project.json.

The object lies at infinity. The 10 mm entrance pupil gives nominal f/5.
Meridional half-field angles are 0°, 14°, 20°. The three wavelengths are 480,
550 and 650 nm. An independent Optiland 0.6.3 run on each stored ZMX gave
worst-field RMS spot radii of 442.19309 and 26.54673 µm. MTF uses the primary
550 nm only. The layouts show spherical surfaces and meridional Snell traces
at 550 nm, with oblique projection for the 3D view. These numerical examples
have no measured, Zemax or manufacturing acceptance.

Source users can regenerate the ZMX files with examples/reproduce_triplet.py
and a lawfully obtained SCHOTT.AGF. Both checked-in models can also be
analysed directly with tools/optiland_bundle.py, without that external file.

See [model checksums and attribution](manifest.csv). Optical materials are N-BK7 and F2. SciPy performs the short optimization. Optiland independently evaluates its output.
