# -*- coding: utf-8 -*-
"""插件库导入端点单测（对应需求确认稿第 8 节 A12）。

**A12 的根因**：旧 `library_import` 只接受单个 dll 文件
（`os.path.isfile(p)` 过滤 + 完全没有解压逻辑），所以
「导入的插件没有实际进入插件库」。

包形态按**实测样本**（`for d2rloader`）构造，全部在临时沙盒里跑。
"""
import asyncio
import atexit
import io
import os
import shutil
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from web import api  # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


ROOT = tempfile.mkdtemp(prefix="cv_imp_")
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)

DLL = b"MZ" + b"\x00" * 100
# 测试隔离：数据目录、设置、翻译缓存全部指到沙盒（规则 2）
api.DATA_DIR = os.path.join(ROOT, "data")
api.SETTINGS_PATH = os.path.join(api.DATA_DIR, "settings.json")
api.state.translator.cache_path = os.path.join(ROOT, "cache.json")
api.state.translator.cache = {}


def mkpkg(name, files):
    p = os.path.join(ROOT, name)
    os.makedirs(p, exist_ok=True)
    for rel, data in files:
        fp = os.path.join(p, rel)
        d = os.path.dirname(fp)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(fp, "wb") as f:
            f.write(data.encode("utf-8") if isinstance(data, str) else data)
    return p


def mkzip(name, src_dir):
    zp = os.path.join(ROOT, name)
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for dp, dn, fn in os.walk(src_dir):
            for f in fn:
                full = os.path.join(dp, f)
                z.write(full, os.path.relpath(full, src_dir))
    return zp


def do_import(paths, tags=""):
    """端点是 `async def`，这里同步驱动它。

    （踩过：直接调用拿到的是 coroutine，下标访问报
    `'coroutine' object is not subscriptable`，看不出真实问题。）
    """
    api.state._pm_cache.clear()
    api.state.tabs.clear()
    return asyncio.run(api.library_import(api.LibImportReq(paths=paths, tags=tags)))


def lib_entries():
    lib = api._library()
    return lib.load_index()["entries"]


# =============== 1. 导入文件夹（A12 核心）===================
p1 = mkpkg("bg", [
    ("d2rl-item-quality-backgrounds.dll", DLL),
    ("d2rl-item-quality-backgrounds.mpq/quality-backgrounds.json", '{"a":1}'),
    ("README.txt", "plugins\nd2rloader\\plugins\\d2rl-item-quality-backgrounds.dll\n"),
])
# ★ 2026-10-15：先给解压临时目录拍个快照 —— 只断「**本次**有没有新增残留」。
#   原来的判据是「目录必须为空」，于是**别人**（上一次崩溃的运行、变异测试）留下的
#   垃圾会让这条假红。真实缺陷（本次导入漏清理）照样会被抓到。
_added_before = set(os.listdir(api.TMP_EXTRACT_DIR))     if os.path.isdir(api.TMP_EXTRACT_DIR) else set()

r1 = do_import([p1])
check("★A12 导入文件夹不再报 400",
      r1["ok"] or not r1["failed"], str(r1.get("failed")))
check("★A12 文件夹导入真的进了库（库里多 1 条）",
      len(r1["added"]) == 1, str(r1["added"]))
check("★A12 进库后条目确实存在于 index",
      len(lib_entries()) == 1, str(len(lib_entries())))
if r1["added"]:
    e = lib_entries()[0]
    check("★mpq 附属物跟着入库了（A4）",
          bool(e.get("extras")), "extras=%s" % e.get("extras"))
    check("★附属物清单记了目标目录",
          e.get("extras") and e["extras"][0].get("target") == "plugins",
          str(e.get("extras")))
    check("★README 原文存下来了（A8）",
          "plugins" in (e.get("readme_text") or ""), str(e.get("readme")))
check("★README 单独存进库",
      os.path.isfile(os.path.join(api._library().pkg_dir(e["stem"]),
                                  "README.txt")),
      "插件文件夹（pkgs/%s）里没有 README" % e["stem"])
# ★ D2（2026-10-07）：附属物（含 README）现在与本体**同目录**，
#   不再落独立的 `extras/<stem>/` —— 一个插件一个文件夹（B1 的约定）。
check("★README 与本体同在一个文件夹（不再是独立 extras/）",
      not os.path.isfile(os.path.join(api._library().extras_dir,
                                      e["stem"], "README.txt")))

# =============== 2. 导入 zip（A12 核心）===================
# ⚠️ 源目录放在 `ROOT` 下但**不能直接当包扫**：导入只传 zip 路径，
# 源目录本身不在paths 里（实测踩过：把源目录也传进去 → 多导出一条 pkg）。
p2 = mkpkg("zipsrc", [("d2rl-foo.dll", DLL), ("d2rl-foo.mpq/x.json", "{}")])
z2 = mkzip("pkg.zip", p2)
r2 = do_import([z2])
check("★A12 导入 zip 不再被当无效路径",
      len(r2["added"]) == 1, str(r2.get("failed")))
check("★zip 里的 dll 进了库",
      r2["added"] and r2["added"][0]["stem"] == "d2rl-foo"
      and r2["added"][0].get("pkg_dir") == "d2rl-foo",
      str(r2["added"]))

# =============== 3. patches 类（A6）===================
p3 = mkpkg("patchpkg", [
    ("Disable Blood Censorship.json", "{}"),
    ("readme.txt", "patches\nd2rloader\\patches\\Disable Blood Censorship.json\n"),
])
r3 = do_import([p3])
check("★patches 类能导入", len(r3["added"]) == 1, str(r3.get("failed")))
check("★patches 类的 target 记成 patches",
      r3["added"] and r3["added"][0]["target"] == "patches",
      str(r3["added"]))

# =============== 4. 配置名独立（A7）===================
p4 = mkpkg("cfg", [("AutoGoldPickup.dll", DLL), ("gold-pickup-range.toml", "r=1\n")])
r4 = do_import([p4])
e4 = [e for e in lib_entries() if "autogold" in e["stem"].lower()]
check("★A7 配置名与插件名不同也能进库", len(r4["added"]) == 1,
      str(r4.get("failed")))
check("★A7 条目里记了配置文件名", bool(e4 and e4[0].get("config_name")),
      str(e4[0].get("config_name")) if e4 else "无条目")

# =============== 5. 不识别的东西如实报出（不猜）===================
p5 = mkpkg("weird", [("mystery.dat", b"\x01\x02\x03")])
r5 = do_import([p5])
check("★认不出的包不硬塞进库", not r5["added"], str(r5["added"]))
check("★如实报「未识别」及原因", bool(r5.get("notes")),
      str(r5.get("notes")))

# =============== 6. 单个 dll 仍走原路径（回归）===================
p6 = mkpkg("single", [("solo.dll", DLL)])
r6 = do_import([p6])
check("★单个 dll 导入仍可用", len(r6["added"]) == 1, str(r6.get("failed")))

# =============== 7. 空选择有明确报错 ===============
try:
    do_import([])
    check("空选择应报错", False, "竟然没报错")
except Exception as e:
    check("★空选择报明确错误", "没有选择" in str(e), str(e)[:80])

# =============== 8. 规则表为空时拒绝盲导入 ===============
old_rules = api.PLUGIN_RULES_DIR
api.PLUGIN_RULES_DIR = os.path.join(ROOT, "no_such_rules")
try:
    do_import([p1])
    check("规则表为空应拒绝", False, "竟然放行了")
except Exception as e:
    check("★规则表为空时拒绝盲导入（不瞎搬文件）",
          "规则表是空的" in str(e), str(e)[:80])
api.PLUGIN_RULES_DIR = old_rules

# =============== 9. zip Slip 防护 ===============
zp = os.path.join(ROOT, "evil.zip")
with zipfile.ZipFile(zp, "w") as z:
    z.writestr("../escaped.dll", b"MZ" + b"\x00" * 40)
r9 = do_import([zp])
check("★zip 里的 ../ 越界成员被拒绝",
      not os.path.isfile(os.path.join(ROOT, "escaped.dll")),
      "越界文件被写出来了！")
check("★越界 zip 不会崩，如实报失败或空",
      isinstance(r9, dict) and "ok" in r9, str(r9)[:80])

# =============== 10. 临时解压目录不残留 ===============
_now = set(os.listdir(api.TMP_EXTRACT_DIR)) if os.path.isdir(api.TMP_EXTRACT_DIR) else set()
left = sorted(_now - _added_before)          # 只关心本次新增的残留
check("★解压临时目录已清理（本次不留垃圾）", not left,
      "残留：%s" % left)


# =============== 汇总 ===============
ok = sum(1 for _, c, _ in _results if c)
bad = [r for r in _results if not r[1]]
for name, cond, detail in _results:
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  -> " + detail) if (detail and not cond) else ""))
print("\n共 %d 项：通过 %d，失败 %d" % (len(_results), ok, len(bad)))
sys.exit(1 if bad else 0)