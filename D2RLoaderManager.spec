# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（单文件 exe）。**这是打包的唯一事实来源** —— build.bat
只负责装依赖并调用本文件，不再另写一份 --hidden-import 参数（两份必然漂移）。

改名（D2）：exe 名 = 「D2RLoader管理器」；图标 assets/icon.ico（由 tools/make_icon.py 生成）。

必须显式收进来的东西，缺一个打出来的 exe 就会在实机上出问题：
- uvicorn 的 WebSocket 实现（websockets）—— 缺了则翻译 WS 必然失效；
- py7zr 及其运行期依赖 —— 缺了则 .7z 导入在打包态直接报错，
  而源码运行察觉不到（PyInstaller 追踪不到 py7zr 的动态导入）。
"""
from PyInstaller.utils.hooks import collect_all, collect_submodules

import os

APP_NAME = "D2RLoader管理器"
ICON = "assets/icon.ico"

extra_datas, extra_bins, extra_hidden = [], [], []
# py7zr 家族：动态导入较多，逐包 collect_all 最稳
for pkg in ("py7zr", "pycryptodomex", "brotli", "inflate64",
            "multivolumefile", "texttable"):
    try:
        d, b, h = collect_all(pkg)
        extra_datas += d
        extra_bins += b
        extra_hidden += h
    except Exception as e:      # 缺某个可选依赖不该阻断打包
        print(f"[spec] 跳过 {pkg}: {e}")

# FastAPI 的 UploadFile 依赖 python-multipart，且是在函数内部才 import，
# 静态分析可能漏掉 → 显式收进来，否则打包态「导入包」会 500。
try:
    extra_hidden += collect_submodules("multipart")
except Exception:
    pass

hidden = [
    # uvicorn + WebSocket（必须，否则翻译功能在打包态失效）
    "uvicorn.logging",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.httptools_impl",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.websockets_impl",
    "uvicorn.lifespan.online",
    "websockets",
    "websockets.legacy",
    "websockets.legacy.server",
    "wsproto",
    "multipart",
    "python_multipart",
] + extra_hidden

a = Analysis(
    ["run.py"],
    pathex=[],
    binaries=extra_bins,
    datas=[("web/static", "web/static")] + extra_datas,
    hiddenimports=hidden,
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
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # 关掉 UPX：onefile + UPX 会被杀软误报，且启动更慢
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=ICON if os.path.exists(ICON) else None,
)
