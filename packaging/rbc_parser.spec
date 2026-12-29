# -*- mode: python ; coding: utf-8 -*-
import sysconfig
from pathlib import Path

# Mint requests this optional module even when GTK runs from a PyInstaller bundle.
gtk_modules = Path(sysconfig.get_config_var('LIBDIR')) / 'gtk-3.0' / 'modules'
xapp = gtk_modules / 'libxapp-gtk3-module.so'

a = Analysis(
    ['../src/extract_rbc_activity.py'],
    pathex=[],
    binaries=[(str(xapp), 'modules')] if xapp.is_file() else [],
    datas=[('../src/assets', 'assets'), ('../config/config.example.ini', 'config')],
    # GTK's draw signal loads these Python bindings dynamically.
    hiddenimports=['cairo', 'gi._gi_cairo'],
    hookspath=[],
    hooksconfig={'gi': {'icons': ['Adwaita'], 'themes': [], 'languages': ['en'],
                        'module-versions': {'Gtk': '3.0', 'Gdk': '3.0'}}},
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
    name='rbc_parser',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
