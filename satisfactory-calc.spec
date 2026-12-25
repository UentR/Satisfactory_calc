# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['src/satisfactory_calc/ui.py'],
    pathex=[],
    binaries=[],
    datas=[('/home/uent/Programmation/Python/Satisfactory_calc/.venv/lib/python3.14/site-packages/nicegui', 'nicegui'), ('data/clean', 'data/clean')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='satisfactory-calc',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='satisfactory-calc',
)
