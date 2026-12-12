# -*- coding: utf-8 -*-
"""T3 包级用途分类器（configview/pack_purpose.py）。

D2 决策「双轨：标记优先，其次内容」的实现验收：
- 6 类样本包全部识别正确（规格验收 ①）
- marker 优先：pack.json 说什么就是什么，拖错页不冲突（按声明执行）
- 内容判定：4 类特征锚点各自命中、任意深度的 modinfo 也算、
  别的证据更强时尊重强证据
- 失败兜底：都认不出 → unknown（第 3 层弹窗由前端做，这里只给状态）
- 冲突提示：仅内容判定且与拖入页不一致时给一句话
- zip / 目录两态 + 真实发布包（release/pack-modpack-1.0.0.zip，只读）
"""
import io
import json
import os
import shutil
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configview import pack_purpose as pp   # noqa: E402

_res = []


def check(name, cond, detail=""):
    _res.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name +
          (("  -> " + str(detail)) if (detail and not cond) else ""))


tmp = tempfile.mkdtemp(prefix="purpose_")
try:
    # ---- 1. 内容判定：4 类特征锚点 ----
    check("[内容] manifest.json → modpack",
          pp.classify_from_names(["manifest.json", "mods/E/a.txt"])["purpose"]
          == "modpack")
    check("[内容] loader 三件套 → esr-body",
          pp.classify_from_names(["D2RLoader.exe", "D2RCore.dll",
                                  "d2rloader.mpq"])["purpose"] == "esr-body")
    check("[内容] plugins 目录 → plugins",
          pp.classify_from_names(["d2rloader/plugins/x.dll",
                                  "config/x.toml"])["purpose"] == "plugins")
    check("[内容] LootFilters → filters",
          pp.classify_from_names(["LootFilters/sources.json",
                                  "LootFilters/a.filter"])["purpose"]
          == "filters")
    check("[内容] 证据可解释（最强锚点带回）",
          pp.classify_from_names(["LootFilters/sources.json"])["evidence"]
          == "LootFilters/sources.json")

    # ---- 2. modinfo.json：任意深度、弱于强证据 ----
    check("[modinfo] mods/X/modinfo.json 也算（任意深度）",
          pp.classify_from_names(["mods/X/modinfo.json",
                                  "mods/X/data/a.txt"])["purpose"] == "modpack")
    check("[modinfo] plugins 证据更强时不抢",
          pp.classify_from_names(["d2rloader/plugins/a.dll", "config/b.toml",
                                  "c/modinfo.json"])["purpose"] == "plugins")

    # ---- 3. 兜底 ----
    r = pp.classify_from_names(["readme.txt", "a.png"])
    check("[兜底] 全都认不出 → unknown + how=none",
          r["purpose"] == "unknown" and r["how"] == "none", str(r))
    check("[兜底] unknown 不挂冲突提示",
          pp.classify_from_names(["a.png"], drag_page="plugins")["conflict"]
          == "")

    # ---- 4. marker 优先（D2 第 1 层语义：按声明执行）----
    r = pp.classify_from_names(["pack.json", "LootFilters/sources.json"],
                               marker_doc={"purpose": "plugins"},
                               drag_page="filters")
    check("[marker] 说什么就是什么（拖错页也不冲突）",
          r["purpose"] == "plugins" and r["how"] == "marker"
          and r["conflict"] == "", str(r))
    r = pp.classify_from_names(["LootFilters/sources.json"],
                               marker_doc={"purpose": "垃圾值"})
    check("[marker] 非法 purpose 不拦路 → 落回内容判定并记录原值",
          r["purpose"] == "filters" and r["markerPurpose"] == "垃圾值",
          str(r))

    # ---- 5. 冲突提示（仅内容判定）----
    r = pp.classify_from_names(["LootFilters/sources.json"],
                               drag_page="plugins")
    check("[冲突] 拖错页给一句话",
          r["purpose"] == "filters" and "插件页" in r["conflict"], r["conflict"])
    r = pp.classify_from_names(["LootFilters/sources.json"], drag_page="filters")
    check("[冲突] 拖对页零提示", r["conflict"] == "")
    r = pp.classify_from_names(["mods/X/modinfo.json"], drag_page="mods")
    check("[冲突] 模组页不判冲突（它收多种包）", r["conflict"] == "")
    # scope key 真实形态：`plugin:<mod>` / `global` / `mod:<name>`
    r = pp.classify_from_names(["LootFilters/sources.json"],
                               drag_page="plugin:global")
    check("[冲突] scope key 取冒号前缀（plugin:global 算插件页）",
          "插件页" in r["conflict"], r["conflict"][:60])
    r = pp.classify_from_names(["d2rloader/plugins/a.dll"],
                               drag_page="global")
    check("[冲突] global 是插件页（拖对零提示）", r["conflict"] == "")
    r = pp.classify_from_names(["d2rloader/plugins/a.dll"],
                               drag_page="mod:Eastern_Sun_Resurrected")
    check("[冲突] mod: 前缀算模组页（不判冲突）", r["conflict"] == "")

    # ---- 6. zip 态 + 目录态 ----
    zp = os.path.join(tmp, "plug.zip")
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("d2rloader/plugins/x.dll", b"dll")
        z.writestr("config/x.toml", b"toml")
    r = pp.classify_from_zip(zp)
    check("[zip] 从压缩包判定", r["purpose"] == "plugins", str(r))

    zp2 = os.path.join(tmp, "marked.zip")
    with zipfile.ZipFile(zp2, "w") as z:
        z.writestr("pack.json",
                   json.dumps({"purpose": "filters"}, ensure_ascii=False))
        z.writestr("whatever.txt", b"x")
    r = pp.classify_from_zip(zp2)
    check("[zip] 包内 pack.json 被读到并优先",
          r["purpose"] == "filters" and r["how"] == "marker", str(r))

    d = os.path.join(tmp, "pkgdir")
    os.makedirs(os.path.join(d, "LootFilters"), exist_ok=True)
    io.open(os.path.join(d, "LootFilters", "sources.json"), "w").write("{}")
    r = pp.classify_from_dir(d)
    check("[目录] 从解包目录判定", r["purpose"] == "filters", str(r))

    # 坏 pack.json：不能让整个判定崩掉
    zp3 = os.path.join(tmp, "broken.zip")
    with zipfile.ZipFile(zp3, "w") as z:
        z.writestr("pack.json", "{ 不是 json")
        z.writestr("manifest.json", b"x")
    r = pp.classify_from_zip(zp3)
    check("[zip] 坏 marker 静默跳过（不崩、走内容判定）",
          r["purpose"] == "modpack" and r["how"] == "content", str(r))

    # ---- 7. 真实发布包（只读 zip 目录）----
    real = os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "release", "pack-modpack-1.0.0.zip")
    if os.path.isfile(real):
        r = pp.classify_from_zip(real)
        check("[真包] release 整合包 → modpack（marker 优先）",
              r["purpose"] == "modpack" and r["how"] == "marker", str(r))
        r2 = pp.classify_from_zip(real, drag_page="plugins")
        check("[真包] 拖到插件页也不冲突（按声明执行）",
              r2["purpose"] == "modpack" and r2["conflict"] == "")
    else:
        check("[真包] release 包不存在，跳过", True)

    # ---- 8. purpose 词表与 build_pack 对齐 ----
    sys.path.insert(0, os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))
    try:
        from tools.build_pack import PURPOSES as BP
        check("[词表] 与 build_pack.PURPOSES 完全一致",
              set(pp.PURPOSES) == set(BP) and len(pp.PURPOSES) == len(BP),
              "%s vs %s" % (pp.PURPOSES, BP))
    except Exception as _e:                     # noqa: BLE001
        check("[词表] build_pack 可导入", False, str(_e))

finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("=" * 62)
bad = [x for x in _res if not x[1]]
print("共 %d 项：通过 %d，失败 %d" % (len(_res), len(_res) - len(bad), len(bad)))
sys.exit(0 if not bad else 1)
