# -*- coding: utf-8 -*-
"""需求 3：停用时回收到库 + 「修改配置版」。

跑：.venv/Scripts/python.exe tests/test_library_variant.py

用户 2026-10-11 拍板走**双轨**：
  ① 原有的归档/备份**保留**（回退能力不动）
  ② 额外把停用当时的 dll 存进库当变体（`used` / `modified`）
  ③ 启用时可以选「用修改过的」还是「用默认原版」
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configview.plugin_library import PluginLibrary     # noqa: E402

PASS, FAIL = [], []


def check(cond, msg, detail=""):
    (PASS if cond else FAIL).append(msg)
    print(("PASS " if cond else "FAIL ") + msg + (("  -> " + detail) if detail else ""))


DLL_ORIG = b"MZ" + b"\x00" * 64
DLL_MODIFIED = b"MZ" + b"\x11" * 64


def build(tmp):
    lib_dir = os.path.join(tmp, "lib")
    os.makedirs(lib_dir)
    usage = os.path.join(tmp, "usage")
    os.makedirs(os.path.join(usage, "plugins"))
    os.makedirs(os.path.join(usage, "config"))

    # 造一个只含 dll 的包放进库
    src = os.path.join(tmp, "t.dll")
    with open(src, "wb") as f:
        f.write(DLL_ORIG)
    lib = PluginLibrary(lib_dir)
    lib.ensure_dirs()
    entry = lib.import_file(src)
    lib.save_index(lib.load_index())

    # 启用 → 使用目录里应有一份
    r = lib.set_installed(entry["lib_name"], True,
                          os.path.join(usage, "plugins"),
                          config_dir=os.path.join(usage, "config"))
    return lib, entry, usage, r


def main():
    tmp = tempfile.mkdtemp(prefix="lib_var_")
    try:
        lib, entry, usage, r = build(tmp)
        name = entry["lib_name"]
        plugins = os.path.join(usage, "plugins")
        check(r.get("ok") and os.path.isfile(os.path.join(plugins, name)),
              "启用后使用目录里有 dll", str(r)[:110])

        # ---------- 场景 A：没改过 → 变体是 used ----------
        r_off = lib.set_installed(name, False, plugins,
                                  config_dir=os.path.join(usage, "config"))
        check(r_off.get("ok"), "停用成功", str(r_off)[:110])
        e = lib.find_entry(lib.load_index(), name) or {}
        vs = lib.list_variants(e)
        kinds = [v.get("kind") for v in vs]
        check("used" in kinds, "★ 停用后存下变体（未改过 → used）", str(kinds))
        check(os.path.isfile(lib.lib_path(name, e)),
              "库本体还在（双轨：归档没动、库没被掏空）")

        # ---------- 场景 B：启用可选择用哪个版本 ----------
        r_on = lib.set_installed(name, True, plugins,
                                 config_dir=os.path.join(usage, "config"),
                                 variant="used")
        check(r_on.get("ok"), "★ 能用变体启用", str(r_on)[:110])
        with open(os.path.join(plugins, name), "rb") as f:
            check(f.read() == DLL_ORIG, "启用的是 used 变体的内容")

        r_def = lib.set_installed(name, False, plugins,
                                  config_dir=os.path.join(usage, "config"))
        r_on2 = lib.set_installed(name, True, plugins,
                                  config_dir=os.path.join(usage, "config"))
        check(r_on2.get("ok"), "不传 variant 时启用=用库中原版（老行为不变）")

        # ---------- 场景 C：改过 dll → 变体是 modified，且能选回来 ----------
        lib.set_installed(name, False, plugins,
                          config_dir=os.path.join(usage, "config"))
        lib.set_installed(name, True, plugins,
                          config_dir=os.path.join(usage, "config"))
        with open(os.path.join(plugins, name), "wb") as f:
            f.write(DLL_MODIFIED)          # 模拟用户改过
        r_off2 = lib.set_installed(name, False, plugins,
                                   config_dir=os.path.join(usage, "config"))
        e2 = lib.find_entry(lib.load_index(), name) or {}
        kinds2 = [v.get("kind") for v in lib.list_variants(e2)]
        check("modified" in kinds2,
              "★ 改过的 dll 停用后被标成 modified（不是 used）", str(kinds2))
        vp = lib.variant_path(e2, "modified")
        check(bool(vp) and os.path.isfile(vp), "modified 变体文件真实存在", str(vp))
        if vp and os.path.isfile(vp):
            with open(vp, "rb") as f:
                check(f.read() == DLL_MODIFIED, "modified 变体里存的是改过的内容")

        # 用 modified 启用 → 拿回改过的版本
        r_mod = lib.set_installed(name, True, plugins,
                                  config_dir=os.path.join(usage, "config"),
                                  variant="modified")
        with open(os.path.join(plugins, name), "rb") as f:
            got = f.read()
        check(r_mod.get("ok") and got == DLL_MODIFIED,
              "★ 能用「修改配置版」启用，拿回的就是改过的内容")

        # 再切回默认 → 拿回原版
        lib.set_installed(name, False, plugins,
                          config_dir=os.path.join(usage, "config"))
        lib.set_installed(name, True, plugins,
                          config_dir=os.path.join(usage, "config"))
        with open(os.path.join(plugins, name), "rb") as f:
            check(f.read() == DLL_ORIG, "切回默认版就是原始内容（两个版本都在）")

        # ---------- 风险点：选一个不存在的变体 ----------
        r_bad = lib.set_installed(name, True, plugins,
                                  config_dir=os.path.join(usage, "config"),
                                  variant="does-not-exist")
        check(not r_bad.get("ok"),
              "★ 选不存在的变体会被拒（不会静默回落到默认版）", str(r_bad)[:110])

        # ---------- 删变体 ----------
        ok_drop = lib.drop_variant(name, "modified", e2)
        e3 = lib.find_entry(lib.load_index(), name) or {}
        check(ok_drop and "modified" not in [v.get("kind")
                                             for v in lib.list_variants(e3)],
              "能删掉「修改配置版」", str(lib.list_variants(e3)))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n通过 %d，失败 %d" % (len(PASS), len(FAIL)))
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
