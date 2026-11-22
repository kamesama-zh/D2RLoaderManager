# -*- coding: utf-8 -*-
"""守卫：配置包 = 「本体 exe + 一个 zip」，zip 拖进启动器即可导入（2026-11-01 用户报）。

## 用户报的现象

在「导出配置包」里勾了「程序本体」，生成出来的文件夹里**没有 exe**
（34 个文件 / 223 KB，全是配置）。

## 根因

`export_pack` 里写的是：

.. code-block:: python

    from configview.paths import app_dir      # ← paths 里没有这个函数

`configview/paths.py` 只有 `bundle_dir` / `exe_dir`。ImportError 被外层
`except Exception: pass` 吞掉 → **永远静默跳过**，界面上还是「已生成」。
这类「except 吞掉 ImportError」是典型的假成功，所以本轮顺带把
「没打进包的每一项」都列出来（返回 `notes`，界面和说明.txt 都会写）。

## 本守卫盯的东西

1. `_find_exe()` 真能找到 exe（源码态退到 dist/）
2. 导出 = 一个 zip（结构 = 数据目录）+ 可选 exe，且 notes 会说清楚少了什么
3. zip 能解包导入，导入前自动备份、覆盖后内容正确
4. 上传端点（拖拽用）只认 .zip，且预览阶段**不写任何真实文件**
5. 前端：拖拽绑定、/api/pack/flash、导出结果里显示 zip 名与 notes
"""
import io
import json
import os
import shutil
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

JS = os.path.join(ROOT, "web", "static", "js", "player.js")
API = os.path.join(ROOT, "web", "api.py")

# ★ 2026-11-01：这些用例要**真的写配置文件**，而写操作会被「游戏正在运行」的
#   闸门拦成 409 —— 开发机上游戏开着时它们会集体假红（看起来像代码坏了）。
#   这里只在本测试进程内旁路闸门；检测逻辑本身由 test_gameproc.py 负责。
import configview.gameproc as _gp                      # noqa: E402
_gp.is_game_running = lambda *a, **k: False
_gp.list_game_processes = lambda *a, **k: []
_gp.assert_not_running = lambda *a, **k: True
_gp.which_game_process = lambda *a, **k: ""   # save_tab 用的是这个
APP = os.path.join(ROOT, "web", "app.py")
js_src = io.open(JS, encoding="utf-8").read()
api_src = io.open(API, encoding="utf-8").read()
app_src = io.open(APP, encoding="utf-8").read()

_ok = _fail = 0


def check(name, cond, extra=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print("  PASS", name)
    else:
        _fail += 1
        print("  FAIL", name, ("| " + str(extra)[:220]) if extra else "")


try:
    print("\n=== 1. exe 定位（原缺陷：找不到就静默跳过）===")
    # 旧的错法是对不存在的 app_dir() 求值；注释里提到它没关系，只要没人调用
    check("不再调用不存在的 app_dir()", "app_dir()" not in api_src)
    check("有 _find_exe()", "def _find_exe()" in api_src)


    import web.api as api
    from fastapi.testclient import TestClient
    client = TestClient(api.app)

    tmp = tempfile.mkdtemp(prefix="packzip_")
    game = os.path.join(tmp, "game")
    g = os.path.join(game, "d2rloader")
    os.makedirs(os.path.join(g, "config"), exist_ok=True)
    io.open(os.path.join(g, "config", "a.toml"), "w", encoding="utf-8").write(
        'enabled = true\nname = "sandbox"\n')
    api.state.settings["game_dir"] = game
    try:
        api.state._pm_cache.clear()
    except Exception:                                  # noqa: BLE001
        pass

    found = api._find_exe()
    check("能定位到 exe（源码态走 dist/）", bool(found) and os.path.isfile(found), found)

    print("\n=== 2. 导出：一个 zip + 可选本体 ===")
    outdir = os.path.join(tmp, "pack")
    r = client.post("/api/export-pack",
                    json={"include": ["config", "exe"], "out_dir": outdir})
    check("导出 200", r.status_code == 200, r.text[:160])
    d = r.json() if r.status_code == 200 else {}
    zpath = d.get("zip") or ""
    check("返回了 zip 路径", bool(zpath) and os.path.isfile(zpath), zpath)
    check("zip 名形如 配置包-*.zip", os.path.basename(zpath).startswith("配置包-"),
          os.path.basename(zpath))
    names = zipfile.ZipFile(zpath).namelist() if os.path.isfile(zpath) else []
    check("zip 里是数据目录结构（d2rloader/config/...）",
          any(n.startswith("d2rloader/config/") for n in names), names[:6])
    check("勾了本体 → 文件夹里有 exe（用户报的那个缺陷）",
          any(x.lower().endswith(".exe") for x in os.listdir(outdir)),
          os.listdir(outdir))
    check("说明.txt 提到「拖到启动器」",
          "拖到" in io.open(os.path.join(outdir, "说明.txt"), encoding="utf-8").read())
    check("notes 字段存在（没打进包的会说清楚）", "notes" in d, list(d.keys()))

    # 2026-11-03 改：不带本体时「中文名与优化界面」要带**生效全集**（内置那 10 份），
    # 否则对方用自己的旧程序就还是英文键名 —— 以前这里只带用户目录，
    # 用户目录空着就一个文件都没有，界面上还喊「目录是空的」。
    r2 = client.post("/api/export-pack",
                     json={"include": ["config", "decls"],
                           "out_dir": os.path.join(tmp, "pack2")})
    d2 = r2.json() if r2.status_code == 200 else {}
    n2 = d2.get("notes") or []
    p2 = d2.get("parts") or []
    names2 = zipfile.ZipFile(d2["zip"]).namelist() if d2.get("zip") else []
    decls2 = [n for n in names2 if n.startswith("player-options/")]
    check("不带本体 → zip 里有内置中文声明", len(decls2) >= 10, len(decls2))
    check("不再喊「目录是空的」",
          not any("目录是空的" in x for x in n2), n2)
    check("parts 里写明「程序自带 X + 你自定义 Y」",
          any("程序自带" in x for x in p2), p2)
    check("备份文件没被带进包", not any(".bak" in n for n in decls2),
          [n for n in decls2 if ".bak" in n])

    print("\n=== 3. 导入 zip：解包 → 覆盖 → 备份 ===")
    cfg = os.path.join(g, "config", "a.toml")
    io.open(cfg, "w", encoding="utf-8").write("enabled = false  # 被本地改坏了\n")
    res = api.import_pack_from_zip(zpath)
    check("zip 导入成功", res.get("ok") is True, res)
    check("覆盖了 1 个文件", (res.get("counts") or {}).get("overwrite") == 1, res)
    check("a.toml 内容恢复成包里的", "sandbox" in io.open(cfg, encoding="utf-8").read()
          and "被本地改坏" not in io.open(cfg, encoding="utf-8").read())
    # ★ 2026-11-22（用户要求）：导入不再自动生成 backups/import-* 备份目录
    check("不再自动生成 import-* 备份目录",
          not res.get("backup_dir"), res.get("backup_dir"))

    print("\n=== 4. 上传端点（拖拽用）===")
    data = io.open(zpath, "rb").read()
    r = client.post("/api/import-pack/upload",
                    files={"file": ("我的配置包.zip", data, "application/zip")})
    check("上传 zip 200", r.status_code == 200, r.text[:160])
    up = r.json() if r.status_code == 200 else {}
    check("返回解包目录 + 预览计数",
          bool(up.get("extract_dir")) and "counts" in up, list(up.keys()))
    check("预览阶段不解成「全部新增」（文件已存在应是覆盖/跳过）",
          (up.get("counts") or {}).get("create", 0) == 0, up.get("counts"))
    ex = up.get("extract_dir") or ""
    check("解包目录里有 d2rloader/config", os.path.isdir(os.path.join(ex, "d2rloader", "config")))

    r = client.post("/api/import-pack/upload",
                    files={"file": ("x.txt", b"hello", "text/plain")})
    check("非 zip 被拒（400）", r.status_code == 400, r.text[:120])

    r = client.post("/api/import-pack",
                    json={"path": ex, "dry_run": False})
    check("确认导入（用解包目录）200", r.status_code == 200, r.text[:160])

    # 恶意 zip：带 ../ 的成员不能写到外面
    bad = os.path.join(tmp, "bad.zip")
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("../evil.txt", "pwn")
        z.writestr("d2rloader/config/ok.toml", "x = 1\n")
    res2 = api.import_pack_from_zip(bad)
    check("越界成员被过滤，只导正常那个", res2.get("ok") is True and
          (res2.get("counts") or {}).get("create") == 1, res2)
    check("没有写到上级目录", not os.path.exists(os.path.join(tmp, "evil.txt")))

    print("\n=== 5. 启动参数 / 前端 ===")
    check("拖到 exe 上：启动时解析 .zip", ".zip\") and os.path.isfile(a)" in app_src)
    check("结果存进 _pack_flash", "_pack_flash" in app_src and "_pack_flash" in api_src)
    check("有 /api/pack/flash 端点", '"/api/pack/flash"' in api_src)
    check("前端绑定窗口拖拽", "bindPackDrop: function" in js_src and
          "bindPackDrop()" in js_src)
    check("前端会上传 zip", "/api/import-pack/upload" in js_src)
    check("拖拽后自动识别 + 一次确认", "dropPack: async function" in js_src and
          "识别到配置包" in js_src)
    check("导出结果显示 zip 名", "r.zip_name" in js_src)
    check("导出结果显示 notes", "r.notes" in js_src)
    check("启动时读 flash", "checkPackFlash" in js_src)

    print("\n=== 6. 临时目录清理（别看这条不起眼，它差点删掉 %TEMP%）===")
    # 第一版 `pack_zip_to_dir` 只返回 (root, err)，调用方用 dirname(root) 反推临时根。
    # 包内**没有**顶层文件夹时 root == 临时根，dirname 就是 %TEMP% 本身 ——
    # 收尾时会去删整个 Temp 目录（被 safe-delete 拦下才没出事）。
    check("解包函数返回临时根", "return root, None, tmp" in api_src)
    check("清理用返回的临时根，不用 dirname 反推",
          "shutil.rmtree(os.path.dirname(root)" not in api_src)
    check("上传的解包目录会被记住并轮换清理", "_remember_pack_tmp" in api_src)

    print("\n共 %d 项：通过 %d，失败 %d" % (_ok + _fail, _ok, _fail))
finally:
    try:
        shutil.rmtree(tmp, ignore_errors=True)
    except Exception:                                  # noqa: BLE001
        pass
    try:
        api.state.reload()
    except Exception:                                  # noqa: BLE001
        pass

sys.exit(0 if _fail == 0 else 1)
