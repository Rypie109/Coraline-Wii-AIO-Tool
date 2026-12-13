# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules

hiddenimports = ['convert_assets', 'make_test_level']
hiddenimports += collect_submodules('coraline')


a = Analysis(
    ['C:/DDRIVE/Claude/Coraline/tools/level_editor.py'],
    pathex=['C:/DDRIVE/Claude/Coraline/tools'],
    binaries=[],
    datas=[('C:/DDRIVE/Claude/Coraline/viewer/editor', 'viewer/editor'), ('C:/DDRIVE/Claude/Coraline/viewer/lib', 'viewer/lib'), ('C:/DDRIVE/Claude/Coraline/viewer/icon.ico', 'viewer'), ('C:/DDRIVE/Claude/Coraline/viewer/icon-64.png', 'viewer'), ('C:/DDRIVE/Claude/Coraline/tools/hashdb.json', '.'), ('C:/DDRIVE/Claude/Coraline/tools/schemas.json', '.')],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['matplotlib', 'scipy', 'pandas', 'IPython', 'pytest', 'PyQt5', 'PyQt6', 'PySide6'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='CoralineLevelEditor',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version='C:/DDRIVE/Claude/Coraline/build/version_info_editor.txt',
    icon=['C:/DDRIVE/Claude/Coraline/viewer/icon.ico'],
)
