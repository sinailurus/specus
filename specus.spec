# -*- mode: python ; coding: utf-8 -*-
# Specus 桌面端打包配置（PyInstaller 6.x，结构照抄 SubDeck subdeck.spec 定稿）
# 产物：dist/Specus（单文件，控制台窗口版）
# CI 中由 .github/workflows/desktop-release.yml 调用：
#   - windows-latest → Specus.exe（win-x64）
#   - macos-15 → Specus（Apple Silicon arm64）
#   - macos-15-intel → Specus（Intel x86_64）
# icon：Windows 用 ico；macOS 用 icns（Dock 图标）。

import sys

EXE_ICON = ('packaging/specus.ico' if sys.platform == 'win32'
            else 'packaging/specus.icns' if sys.platform == 'darwin' else None)

a = Analysis(
    ['desktop/run_specus.py'],
    pathex=['.'],  # 仓库根加入模块搜索：入口在 desktop/ 子目录，app 包在根目录
    binaries=[],
    datas=[('static', 'static')],
    # uvicorn 启动时按 loop/protocol 动态导入子模块，显式声明防漏；app 包整体随入口收集
    hiddenimports=[
        'app.main',
        'app.auth',
        'app.backup',
        'app.cloudflared',
        'app.cfapi',
        'app.db',
        'app.secrets',
        'uvicorn.loops.auto',
        'uvicorn.loops.asyncio',
        'uvicorn.protocols.http.auto',
        'uvicorn.protocols.http.h11_impl',
        'uvicorn.protocols.websockets.auto',
        'uvicorn.protocols.websockets.none_impl',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'pytest', 'PIL', 'numpy', 'matplotlib'],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='Specus',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,          # 保留控制台窗口：看得见日志，关窗即停止
)
