# -*- mode: python ; coding: utf-8 -*-
import os

# 图标：Mac 使用 .icns 格式，没有则不设置（用系统默认图标）
icon_path = None
for _candidate in ['image/app.icns', 'image/icon.icns']:
    if os.path.exists(_candidate):
        icon_path = _candidate
        break

datas = []
if os.path.exists('image'):
    datas.append(('image', 'image'))
if os.path.exists('travel_diary/assets/icons/spin_up.svg'):
    datas.append(('travel_diary/assets/icons/spin_up.svg', 'image'))
if os.path.exists('travel_diary/assets/icons/spin_down.svg'):
    datas.append(('travel_diary/assets/icons/spin_down.svg', 'image'))

a = Analysis(
    ['diary_app.py'],
    pathex=['.'],
    binaries=[],
    datas=datas,
    hiddenimports=['LocalAuthentication', 'objc', 'markdown', 'sqlcipher3', 'sqlcipher3.dbapi2', 'werkzeug.security', 'cryptography', 'cryptography.hazmat.bindings._rust'],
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
    name='TravelDiary',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon_path,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='TravelDiary',
)

app = BUNDLE(
    coll,
    name='TravelDiary.app',
    icon=icon_path,
    bundle_identifier='com.user.traveldiary',
    info_plist={
        'NSPrincipalClass': 'NSApplication',
        'NSHighResolutionCapable': True,
        'CFBundleName': 'TravelDiary',
        'CFBundleDisplayName': '旅行日记',
        'CFBundleShortVersionString': '1.1',
        'CFBundleVersion': '1.1',
    },
)
