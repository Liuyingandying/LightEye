# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

block_cipher = None

a = Analysis(
    ['main.py'],
    pathex=[str(Path.cwd())],
    binaries=[],
    datas=[
        *[(str(p), str(p.parent)) for p in (
            Path(name) for name in Path("installer/runtime-files.txt").read_text(
                encoding="utf-8-sig").splitlines()
        ) if p.parts[0] == "resources"],
        ('tools/agent_candidate_worker.py', 'tools'),
        ('tools/r7_merit_export.py', 'tools'),
        ('tools/r4_optimize_worker.py', 'tools'),
        ('tools/optiland_eval.py', 'tools'),
        ('tools/optiland_backend.py', 'tools'),
        ('tools/optiland_bundle.py', 'tools'),
        ('tools/zos_broker.py', 'tools'),
        ('tools/harness_optical_ops.py', 'tools'),
        ('tools/sequential_opt_worker.py', 'tools'),
    ],
    hiddenimports=[
        'PySide6.QtWebChannel',
        'PySide6.QtWebEngineCore',
        'PySide6.QtWebEngineWidgets',
        'PySide6.QtNetwork',
        'PySide6.QtPrintSupport',
        'win32crypt',
        'keyring.backends.Windows',
        'psutil',
        'clr',
        'pythonnet',
        'yaml',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='LightEye',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='resources/icon.ico',
    version='version_info.txt',
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='LightEye',
)
