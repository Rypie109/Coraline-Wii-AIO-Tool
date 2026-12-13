"""Builds dist/CoralineViewer.exe (one file, no console) with PyInstaller.

usage: build/venv/Scripts/python.exe build/build_exe.py
(the venv is created with --system-site-packages and has PyInstaller installed; numpy and Pillow
come from the system Python)
"""
import os, sys, subprocess, shutil

BUILD = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BUILD)
TOOLS = os.path.join(ROOT, 'tools')
sys.path.insert(0, TOOLS)
from coraline_app import APP_VERSION  # noqa: E402

ver = tuple(int(x) for x in APP_VERSION.split('.')) + (0,)
VERSION_FILE = os.path.join(BUILD, 'version_info.txt')
open(VERSION_FILE, 'w', encoding='utf-8').write(f'''VSVersionInfo(
  ffi=FixedFileInfo(filevers={ver}, prodvers={ver}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Fan project'),
      StringStruct('FileDescription', 'Coraline Viewer'),
      StringStruct('FileVersion', '{APP_VERSION}'),
      StringStruct('InternalName', 'CoralineViewer'),
      StringStruct('LegalCopyright', 'Fan-made tool. No game data included.'),
      StringStruct('OriginalFilename', 'CoralineViewer.exe'),
      StringStruct('ProductName', 'Coraline Viewer'),
      StringStruct('ProductVersion', '{APP_VERSION}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
''')

subprocess.check_call([sys.executable, '-I', os.path.join(BUILD, 'make_icon.py')])
sep = os.pathsep
args = [
    sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--onefile', '--windowed',
    '--name', 'CoralineViewer',
    '--icon', os.path.join(ROOT, 'viewer', 'icon.ico'),
    '--version-file', VERSION_FILE,
    '--paths', TOOLS,
    '--add-data', f'{os.path.join(ROOT, "viewer")}{sep}viewer',
    '--add-data', f'{os.path.join(TOOLS, "hashdb.json")}{sep}.',
    '--add-data', f'{os.path.join(TOOLS, "schemas.json")}{sep}.',
    '--hidden-import', 'convert_assets', '--hidden-import', 'convert_media',
    '--collect-submodules', 'coraline',
    # not used by the app; keeps the exe small
    '--exclude-module', 'matplotlib', '--exclude-module', 'scipy', '--exclude-module', 'pandas',
    '--exclude-module', 'IPython', '--exclude-module', 'pytest', '--exclude-module', 'PyQt5',
    '--exclude-module', 'PyQt6', '--exclude-module', 'PySide6',
    '--distpath', os.path.join(BUILD, 'dist'), '--workpath', os.path.join(BUILD, 'work'), '--specpath', BUILD,
    os.path.join(TOOLS, 'coraline_app.py'),
]
subprocess.check_call(args, cwd=BUILD)
exe = os.path.join(BUILD, 'dist', 'CoralineViewer.exe')
print(f'\nbuilt {exe} ({os.path.getsize(exe) / 1e6:.1f} MB)')
