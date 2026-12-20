# LightEye optical engines

Choose a backend for each task. Record the actual engine, version, materials, wavelength weights, conjugates, stop, units, field convention and sampling with the lens hash. A green environment check can only confirm prerequisites.

## Optiland

Create a separate Python environment as shown in [the replication guide](../REPRODUCIBILITY.md). Set `ODA_OPTILAND_PYTHON` before launching the app. Set `ODA_DISABLE_ZEMAX=1` for an open-engine session. The backend can trace rays, compute spot sizes and run local optimization for supported systems. Check available outputs and limitations on each bundle. Results carry `zemax_verified=false`. Different material catalogs, pupil sampling and FFT definitions can change reported values substantially.

## Ansys Zemax OpticStudio

Use a licensed local installation and the Python environment configured under Settings → OpticStudio. Set `ZEMAX_DIR` to the directory containing `OpticStudio.exe` and `ZOSAPI.dll` if detection fails. Check the API-compatible .NET runtime, pythonnet, glass files and license availability separately. A real calculation can check out a license. Do not copy vendor binaries or license files into the project.

LightEye reuses its own standalone session where possible. Starting an optical tool from an isolated agent profile used to disrupt the local licensing client. The bridge restores the required host paths in the child process. When diagnosing a failed checkout, try a normal licensed launch, then a fresh read-only acquisition in a new project. Keep licensing and user configuration intact. A failed calculation needs review even when a second engine is available.

## Verification

Open [the evaluation logic](../app/evaluation_contract.py) and check the status of each requested metric. Only compare bundles with equivalent definitions. Preserve missing values, failed rays, treatment of vignetting and the original ZMX. See [third-party terms](../THIRD_PARTY_NOTICES.md).
