# -*- mode: python ; coding: utf-8 -*-
# PyInstaller 打包配置
#   macOS → dist/ESP32电子相册.app
#   Windows → dist/ESP32PhotoAlbum.exe

import sys
from pathlib import Path

spec_dir = Path(SPECPATH)
project_dir = spec_dir.parent
tools_dir = project_dir / "tools"

block_cipher = None

a = Analysis(
    [str(tools_dir / "photo_manager.py")],
    pathex=[str(tools_dir)],
    binaries=[],
    datas=[
        (str(tools_dir / "upload_littlefs.sh"), "tools"),
    ],
    hiddenimports=[
        "PIL",
        "PIL.Image",
        "PIL.ImageTk",
        "PIL._tkinter_finder",
        "prepare_photos",
        "app_paths",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

if sys.platform == "darwin":
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="ESP32PhotoAlbum",
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.zipfiles,
        a.datas,
        strip=False,
        upx=True,
        upx_exclude=[],
        name="ESP32PhotoAlbum",
    )
    app = BUNDLE(
        coll,
        name="ESP32电子相册.app",
        icon=None,
        bundle_identifier="com.sketchjun4a.photomanager",
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.zipfiles,
        a.datas,
        [],
        name="ESP32PhotoAlbum",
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
    )
