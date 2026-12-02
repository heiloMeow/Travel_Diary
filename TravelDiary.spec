# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['diary_app.py'],
    pathex=['.'],
    binaries=[],
    datas=[('image', 'image')],
    hiddenimports=['markdown', 'sqlcipher3', 'sqlcipher3.dbapi2', 'werkzeug.security'],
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
    a.binaries,
    a.datas,
    [],
    name='TravelDiary',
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
    icon=['image\\app.ico'],
)
