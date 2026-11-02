"""守卫：导出配置包时「中文名与优化界面」带的是**生效全集**，不是空目录。

背景（2026-11-03 用户报）：界面提示「player-options：目录是空的，跳过了」。
真实原因是中文名全在程序自带的 10 份声明里（随 exe 打包），数据目录里那份
player-options 只剩一个 .bak —— 导出时被过滤 → 命中「目录是空的」通用分支。
那条文案既让人以为中文名丢了，也掩盖了真正的洞：勾了这一项、但对方不拿
你的 exe 时，内置声明根本没进包。

本守卫钉住四件事：
1. ``_decl_plan(with_exe=True)`` 只给用户那层（内置已在本体里，不再塞一份）；
2. ``_decl_plan(with_exe=False)`` 给「内置 ∪ 用户」，同名以用户为准；
3. .bak / .tmp 既不算声明、也不会被打进包，但要在 info 里计个数；
4. 导出端不再输出「目录是空的」这句话。

用法：python tests/test_decl_pack.py
"""
import io
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import web.api as api                                     # noqa: E402
from configview import player_options                     # noqa: E402

_OK = _FAIL = 0


def check(name, cond, extra=""):
    global _OK, _FAIL
    if cond:
        _OK += 1
        print("  PASS", name)
    else:
        _FAIL += 1
        print("  FAIL", name, "|", extra)


def _decl(name, title):
    return {"version": 1, "target": name, "title": title,
            "groups": [{"id": "g", "name": "组", "options": [
                {"key": "text_locale", "label": "语言", "type": "text"}]}]}


def main():
    rd = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    api_src = io.open(os.path.join(rd, "web", "api.py"), encoding="utf-8").read()

    print("=== 1. 源码：误导文案已删、新计划函数在 ===")
    # 只在注释里还能出现（讲清来龙去脉），**不能再出现在要输出的字符串里**
    bad = [ln.strip() for ln in api_src.splitlines()
           if "目录是空的" in ln and ("append(" in ln or "readme +=" in ln)]
    check("不再有「目录是空的」这句（注释除外）", not bad, bad)
    check("有 _decl_plan()", "def _decl_plan(" in api_src)
    check("有 _copy_decls()", "def _copy_decls(" in api_src)
    check("exe 在打包循环之前就算好了（决定带不带内置那层）",
          api_src.index("exe = _find_exe() if include_exe else")
          < api_src.index("for part in want:"))
    check("_copy_decls 拿到的是 bool(exe)，不是勾选状态",
          "_copy_decls(stage, rel, bool(exe))" in api_src)

    builtin_n = len([f for f in os.listdir(player_options.builtin_dir())
                     if f.endswith(".json") and ".bak" not in f])
    check("内置声明目录有声明（这守卫才有意义）", builtin_n >= 5, builtin_n)

    tmp = tempfile.mkdtemp(prefix="declguard_")
    try:
        data = os.path.join(tmp, "data")
        udir = os.path.join(data, "player-options")
        os.makedirs(udir)
        # 现场：只剩一个备份文件
        io.open(os.path.join(udir, "x.toml.json.bak-20261101-025420"), "w",
                encoding="utf-8").write("{}")
        io.open(os.path.join(udir, "half.json.tmp"), "w",
                encoding="utf-8").write("{}")

        print("\n=== 2. 只有备份文件：算「没有自定义」，且备份会被记数 ===")
        files, info = api._decl_plan(True, data)
        check("带本体 → 0 个文件", files == [], files)
        check("备份数 = 2（.bak 与 .tmp 都算）", info["backup"] == 2, info)
        check("仍报出内置份数（文案要用）",
              info["builtin_total"] == builtin_n, info)

        print("\n=== 3. 不带本体 → 生效全集（内置那层必须进包）===")
        files2, info2 = api._decl_plan(False, data)
        check("份数 = 内置份数", len(files2) == builtin_n, len(files2))
        check("mode = full", info2["mode"] == "full", info2)
        check("builtin_added = 内置份数", info2["builtin_added"] == builtin_n, info2)
        check("全是内置来的",
              all("player_options_builtin" in p for _fn, p in files2), files2[:3])
        check("备份文件没混进来",
              not any(".bak" in fn or fn.endswith(".tmp") for fn, _ in files2),
              [fn for fn, _ in files2 if ".bak" in fn])

        print("\n=== 4. 用户声明覆盖同名内置（不是各算一份）===")
        io.open(os.path.join(udir, "d2rloader.toml.json"), "w",
                encoding="utf-8").write(json.dumps(_decl("d2rloader.toml",
                                                         "我的标题"),
                                                   ensure_ascii=False))
        files3, info3 = api._decl_plan(False, data)
        check("总量仍是内置份数（没变成 +1）", len(files3) == builtin_n, len(files3))
        hit = dict(files3).get("d2rloader.toml.json") or ""
        check("同名那份指向**用户**目录", udir.replace("\\", "/") in hit.replace("\\", "/"), hit)
        check("info: user=1", info3["user"] == 1, info3)
        check("info: builtin_added = 内置份数-1",
              info3["builtin_added"] == builtin_n - 1, info3)
        files4, info4 = api._decl_plan(True, data)
        check("带本体 → 只给用户那 1 份", len(files4) == 1, files4)

        print("\n=== 5. _copy_decls：按计划落盘并回字节数 ===")
        stage = os.path.join(tmp, "stage")
        n, nbytes, info5 = api._copy_decls(stage, "player-options", False, data)
        out_dir = os.path.join(stage, "player-options")
        on_disk = sorted(os.listdir(out_dir))
        check("落盘数量与计划一致", n == builtin_n and len(on_disk) == n,
              (n, len(on_disk)))
        check("字节数 > 0", nbytes > 0, nbytes)
        check("落盘的全是 .json", all(x.endswith(".json") for x in on_disk), on_disk[:3])
        check("没有 .bak / .tmp 落地",
              not any(".bak" in x or x.endswith(".tmp") for x in on_disk), on_disk)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n共 %d 项：通过 %d，失败 %d" % (_OK + _FAIL, _OK, _FAIL))
    return 1 if _FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
