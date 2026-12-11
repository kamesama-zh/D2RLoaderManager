# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（单文件 exe）。**这是打包的唯一事实来源** —— build.bat
只负责装依赖并调用本文件，不再另写一份 --hidden-import 参数（两份必然漂移）。

改名（D2）：exe 名 = 「D2RLoader管理器」；图标 assets/icon.ico（由 tools/make_icon.py 生成）。

必须显式收进来的东西，缺一个打出来的 exe 就会在实机上出问题：
- uvicorn 的 WebSocket 实现（websockets）—— 缺了则翻译 WS 必然失效；
- py7zr 及其运行期依赖 —— 缺了则 .7z 导入在打包态直接报错，
  而源码运行察觉不到（PyInstaller 追踪不到 py7zr 的动态导入）；
- configview/rules/*.json —— 插件导入规则模块是**数据文件**，
  缺了则打包态规则表为空、「导入进库」直接报错，源码态却一切正常。
"""
from PyInstaller.utils.hooks import collect_all, collect_submodules

import os

APP_NAME = "D2RLoader管理器"
# ★ 2026-10-11：图标路径**锚定 spec 所在目录**（SPECPATH 是 PyInstaller 注入的）。
#   旧写法 "assets/icon.ico" 是相对路径、按**当前工作目录**解析 —— 从别处
#   调 PyInstaller（工作目录不是项目根）时 exists() 为 False，下面那个
#   `if os.path.exists(...) else None` 就**静默**打出无图标 exe（实测翻过车：
#   exe 里 PNG 魔数 0 张、ico 里 7 张）。两处一起修：路径锚死 + 找不到就报错。 
ICON = os.path.join(SPECPATH, "assets", "icon.ico")
if not os.path.exists(ICON):
    raise SystemExit("[spec] 图标不存在：%s —— 先跑 tools/make_icon.py 再打包"
                     % ICON)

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

# ---- 插件导入规则模块（数据文件，必须显式收）----
# `configview/rules/*.json` 是**数据**，不是代码 —— PyInstaller 的静态分析
# 看不见 `load_modules()` 用 `os.listdir` 去读它。不显式收的话打包态
# 规则表是空的，而 `api.py` 里「规则表为空就拒绝盲导入」会让打包版的
# 「打开文件 / 导入进库」**一直报错**（源码态却完全正常）——
# 这就是「漏收依赖只在打包态炸」的标准案例（见文件头）。
extra_datas.append(("configview/rules", "configview/rules"))
# 2026-10-31：玩家选项内置声明（player_options_builtin/*.json）同为**数据文件**，
# 由 player_options.builtin_dir() 用 os.path.join(bundle_dir(), ...) 读取 ——
# 不显式收的话打包态声明为空，玩家模式「全部未适配」，源码态却一切正常。
extra_datas.append(("configview/player_options_builtin",
                    "configview/player_options_builtin"))
# 2026-11-01：物品类型标签定义（界面层的「中文标签 → 物品代码」映射）。
# 同样是数据文件，漏收的后果是打包态标签面板空白、源码态正常。
extra_datas.append(("configview/item_tags_builtin.json", "configview"))
# 2026-10-11：应用版本号随包收录（/api/meta 的 app_version 从这里读）。
# 递增规则见 tools/bump_version.py 文件头；改完版本号要重新打包才生效。
extra_datas.append(("assets/VERSION", "assets"))
# 2026-11-01：托盘图标（网页模式常驻）。spec 的 icon= 只把它塞进 exe 资源，
# 运行期 web/tray.py 还要 LoadImageW 读这个文件 —— 不随包就只剩系统默认图标。
extra_datas.append(("assets/icon.ico", "assets"))
# 2026-12-11（T5 对齐计划）：改版清单是**数据**，由
# `remote_plan.manifest_fingerprint()` 打开读 —— 静态分析看不见，必须显式收。
# 不收的后果：打包态 `/api/remote/plan` 一律 400「找不到改版清单」，
# 源码态却完全正常（又一次「只在打包态炸」的经典形态）。
extra_datas.append(("release/manifest.json", "release"))

# 2026-10-15（Hub 融合 P1）：Hub 客户端是**新模块**，且 P1 阶段还没被 api.py
# 导入（P2 才接线）。显式收进来，别踩「spec 漏收 → 源码态全绿、打包态全废」那个坑
# （本文件头已经记过 `configview/rules` 的先例）。
extra_hidden = list(globals().get("extra_hidden", [])) + ["configview.hub_client"]

hidden = [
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
    # 图标必带（上面已 raise 校验存在）；这里不再静默降级为 None
    icon=ICON,
)
