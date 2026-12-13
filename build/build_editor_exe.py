"""Builds dist/CoralineLevelEditor.exe (one file, no console) with PyInstaller.

usage: build/venv/Scripts/python.exe build/build_editor_exe.py
(same venv as build_exe.py: --system-site-packages with PyInstaller; numpy and Pillow from the system Python)
"""
import os, sys, subprocess

BUILD = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BUILD)
TOOLS = os.path.join(ROOT, 'tools')
sys.path.insert(0, TOOLS)
from level_editor import APP_VERSION, APP_NAME  # noqa: E402

ver = tuple(int(x) for x in APP_VERSION.split('.')) + (0,)
VERSION_FILE = os.path.join(BUILD, 'version_info_editor.txt')
open(VERSION_FILE, 'w', encoding='utf-8').write(f'''VSVersionInfo(
  ffi=FixedFileInfo(filevers={ver}, prodvers={ver}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Fan project'),
      StringStruct('FileDescription', '{APP_NAME}'),
      StringStruct('FileVersion', '{APP_VERSION}'),
      StringStruct('InternalName', 'CoralineLevelEditor'),
      StringStruct('LegalCopyright', 'Fan-made tool. No game data included.'),
      StringStruct('OriginalFilename', 'CoralineLevelEditor.exe'),
      StringStruct('ProductName', '{APP_NAME}'),
      StringStruct('ProductVersion', '{APP_VERSION}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
''')

sep = os.pathsep
web = os.path.join(ROOT, 'viewer')
args = [
    sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--onefile', '--windowed',
    '--name', 'CoralineLevelEditor',
    '--icon', os.path.join(web, 'icon.ico'),
    '--version-file', VERSION_FILE,
    '--paths', TOOLS,
    # the editor page, three.js and the icons (not the viewer's own app)
    '--add-data', f'{os.path.join(web, "editor")}{sep}viewer/editor',
    '--add-data', f'{os.path.join(web, "lib")}{sep}viewer/lib',
    '--add-data', f'{os.path.join(web, "icon.ico")}{sep}viewer',
    '--add-data', f'{os.path.join(web, "icon-64.png")}{sep}viewer',
    '--add-data', f'{os.path.join(TOOLS, "hashdb.json")}{sep}.',
    '--add-data', f'{os.path.join(TOOLS, "schemas.json")}{sep}.',
    '--hidden-import', 'convert_assets', '--hidden-import', 'make_test_level',
    '--collect-submodules', 'coraline',
    '--exclude-module', 'matplotlib', '--exclude-module', 'scipy', '--exclude-module', 'pandas',
    '--exclude-module', 'IPython', '--exclude-module', 'pytest', '--exclude-module', 'PyQt5',
    '--exclude-module', 'PyQt6', '--exclude-module', 'PySide6',
    '--distpath', os.path.join(BUILD, 'dist'), '--workpath', os.path.join(BUILD, 'work_editor'), '--specpath', BUILD,
    os.path.join(TOOLS, 'level_editor.py'),
]
subprocess.check_call(args, cwd=BUILD)
exe = os.path.join(BUILD, 'dist', 'CoralineLevelEditor.exe')
print(f'\nbuilt {exe} ({os.path.getsize(exe) / 1e6:.1f} MB)')
