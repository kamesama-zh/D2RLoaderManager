# -*- coding: utf-8 -*-
"""未归类：类型分组 + 人工分配（需求 4）。

跑：.venv/Scripts/python.exe tests/test_unclassified.py
"""
import os
import shutil
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configview.plugin_library import PluginLibrary      # noqa: E402

PASS, FAIL = [], []


def check(cond, msg, detail=""):
    (PASS if cond else FAIL).append(msg)
    print(("PASS " if cond else "FAIL ") + msg + (("  -> " + detail) if detail else ""))


DLL = b"MZ" + b"\x00" * 32


def main():
    tmp = tempfile.mkdtemp(prefix="unc_")
    try:
        # ---- 造一个含 dll + 各种未识别文件的包 ----
        pkg = os.path.join(tmp, "auto-belt.zip")
        with zipfile.ZipFile(pkg, "w") as zf:
            zf.writestr("auto/t.dll", DLL)
            zf.writestr("auto/CMakeLists.txt", b"cmake")
            zf.writestr("auto/plugin.cpp", b"code")
            zf.writestr("auto/plugin.rc", b"res")
            zf.writestr("auto/README.md", b"doc")
            zf.writestr("auto/logo.png", b"img")

        lib_dir = os.path.join(tmp, "lib")
        os.makedirs(lib_dir)
        lib = PluginLibrary(lib_dir)
        lib.ensure_dirs()
        dll_src = os.path.join(tmp, "t.dll")
        with open(dll_src, "wb") as f:
            f.write(DLL)
        entry = lib.import_file(dll_src)

        # ---- 记录未识别文件（模拟导入时的那一步）----
        n = lib.add_unclassified(pkg, [
            {"name": "CMakeLists.txt", "reason": "构建脚本"},
            {"name": "plugin.cpp", "reason": "源码"},
            {"name": "plugin.rc", "reason": "资源"},
            {"name": "README.md", "reason": "文档"},
            {"name": "logo.png", "reason": "图片"},
        ])
        check(n == 5, "记录 5 个未识别文件", "实际 %d" % n)

        # ---- 按类型小分类 ----
        gs = lib.unclassified_grouped()
        check(len(gs) == 1, "按来源包分成 1 组", str(len(gs)))
        kinds = {g["kind"]: g for g in gs[0]["groups"]}
        check(set(kinds) == {"source", "build", "doc", "image"},
              "★ 四类都在：源码/构建/文档/图片", str(sorted(kinds)))
        check(len(kinds["source"]["items"]) == 2,
              "★ 源码类含 plugin.cpp + plugin.rc",
              str([i["name"] for i in kinds["source"]["items"]]))
        check(kinds["build"]["kind_label"] == "构建",
              "构建类的中文标签正确", kinds["build"]["kind_label"])
        # 顺序固定，不跳
        order = [g["kind"] for g in gs[0]["groups"]]
        check(order == ["source", "build", "doc", "image"],
              "分组顺序固定（不会每次渲染乱跳）", str(order))

        # ---- 人工分配：复制进插件包目录 ----
        pkg_dir = lib.entry_dir(entry)
        r = lib.assign_unclassified(pkg, "plugin.cpp", entry["lib_name"])
        check(r.get("ok"), "★ 分配成功", str(r)[:120])
        copied = os.path.join(pkg_dir, "plugin.cpp")
        check(os.path.isfile(copied), "★ 文件真的复制到插件包目录", copied)
        with open(copied, "rb") as f:
            check(f.read() == b"code", "复制的是正确内容")
        left = lib.unclassified_grouped()[0]["total"]
        check(left == 4, "★ 分配后从未归类里移除了这一条", "剩 %d" % left)

        # ---- 分配不存在的文件：必须如实报错 ----
        r2 = lib.assign_unclassified(pkg, "不存在的.cpp", entry["lib_name"])
        check(not r2.get("ok") and "没有这一项" in (r2.get("error") or ""),
              "★ 分配不存在的项会报错（不假装成功）", str(r2)[:100])

        # ---- 分配给不存在的插件 ----
        r3 = lib.assign_unclassified(pkg, "plugin.rc", "no-such.dll")
        check(not r3.get("ok") and "库里没有" in (r3.get("error") or ""),
              "★ 分配给不存在的插件会报错", str(r3)[:100])

        # ---- 源包被删了：如实说，不假装成功 ----
        os.remove(pkg)
        r4 = lib.assign_unclassified(pkg, "plugin.rc", entry["lib_name"])
        check(not r4.get("ok") and "找不到" in (r4.get("error") or ""),
              "★ 原包没了会如实报错（而不是「分配成功」什么都没发生）",
              str(r4)[:110])

        # ---- 清空 ----
        n2 = lib.clear_unclassified()
        check(n2 == 4 and lib.unclassified_grouped() == [],
              "全部忽略：清掉 4 条", "清掉 %d" % n2)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n通过 %d，失败 %d" % (len(PASS), len(FAIL)))
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
