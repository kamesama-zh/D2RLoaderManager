# -*- coding: utf-8 -*-
"""导入勾选（需求 1）+ DLL 覆盖选项（需求 2）。

跑：.venv/Scripts/python.exe tests/test_import_pick.py

需求 1：包里列出文件让用户勾选，**只安装勾了的**。
需求 2：装 dll 遇到同名时，默认**不覆盖**（skip），用户确认后才替换。
         —— 这条机制本来就有（install 的 mode 参数），这里钉住「默认值别被改」。
"""
import os
import shutil
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configview import importer            # noqa: E402

PASS, FAIL = [], []


def check(cond, msg, detail=""):
    (PASS if cond else FAIL).append(msg)
    print(("PASS " if cond else "FAIL ") + msg + (("  -> " + detail) if detail else ""))


def build_pkg(tmp, name="pkg.zip", files=None):
    path = os.path.join(tmp, name)
    with zipfile.ZipFile(path, "w") as zf:
        for rel, blob in (files or {}).items():
            zf.writestr(rel, blob)
    return path


DLL = b"MZ" + b"\x00" * 60
TOML = b"[General]\nx = 1\n"


class _Scope:
    key = "test"


def main():
    tmp = tempfile.mkdtemp(prefix="imp_pick_")
    try:
        pkg = build_pkg(tmp, files={
            "auto/a.dll": DLL, "auto/b.dll": DLL, "auto/c.dll": DLL,
            "auto/a.toml": TOML,
        })
        scope_path = os.path.join(tmp, "scope")
        os.makedirs(scope_path)
        scope = _Scope()
        scope.path = scope_path
        data_dir = os.path.join(tmp, "data")
        os.makedirs(data_dir)

        def wipe(*subs):
            for s in subs:
                shutil.rmtree(os.path.join(scope_path, s), ignore_errors=True)

        def installed(sub):
            d = os.path.join(scope_path, sub)
            return sorted(os.listdir(d)) if os.path.isdir(d) else []

        # ---------- 需求 1 ----------
        plan = importer.analyze(pkg, scope)
        check(len(plan["plugins"]) >= 3, "包被解析出至少 3 个 dll",
              "plugins=%d" % len(plan["plugins"]))

        importer.install(plan, scope, data_dir, mode="skip")
        check(len(installed("plugins")) == len(plan["plugins"]),
              "不传 only 时全量安装（保持旧行为）", str(installed("plugins")))

        wipe("plugins")
        plan2 = importer.analyze(pkg, scope)
        picked = [(x.get("member") or x.get("name")) for x in plan2["plugins"]][:1]
        importer.install(plan2, scope, data_dir, mode="skip", only=picked)
        got = installed("plugins")
        check(len(got) == 1, "★ 需求1：只安装勾选的 1 个（不是全量）", str(got))
        check(bool(got) and os.path.basename(picked[0]) == got[0],
              "★ 需求1：装的就是勾的那个", "勾=%s 装=%s" % (picked, got))

        wipe("plugins", "config")
        plan3 = importer.analyze(pkg, scope)
        cfg_keys = [(x.get("member") or x.get("name")) for x in plan3["configs"]]
        check(bool(cfg_keys), "包里有配置项可选", "configs=%s" % cfg_keys)
        if cfg_keys:
            importer.install(plan3, scope, data_dir, mode="skip", only=cfg_keys)
            check(not installed("plugins") and bool(installed("config")),
                  "★ 需求1：只勾配置时，插件目录不会被建出来",
                  "plugins=%s config=%s" % (installed("plugins"),
                                            installed("config")))

        plan4 = importer.analyze(pkg, scope)
        r_none = importer.install(plan4, scope, data_dir, mode="skip", only=[])
        check(not r_none.get("plugins") and not r_none.get("configs"),
              "only=[]（一个都不勾）不抛异常、也不装东西", str(r_none)[:110])

        # ---------- 需求 2 ----------
        wipe("plugins")
        os.makedirs(os.path.join(scope_path, "plugins"), exist_ok=True)
        plan5 = importer.analyze(pkg, scope)
        exist_name = plan5["plugins"][0]["name"]
        with open(os.path.join(scope_path, "plugins", exist_name), "wb") as f:
            f.write(b"OLD-CONTENT-KEEP-ME")

        r_skip = importer.install(plan5, scope, data_dir, mode="skip")
        with open(os.path.join(scope_path, "plugins", exist_name), "rb") as f:
            still_old = f.read()
        check(still_old == b"OLD-CONTENT-KEEP-ME" and exist_name in r_skip["skipped"],
              "★ 需求2：mode=skip（默认）不覆盖同名文件",
              "skipped=%s" % r_skip["skipped"][:3])

        plan6 = importer.analyze(pkg, scope)
        r_ow = importer.install(plan6, scope, data_dir, mode="overwrite")
        with open(os.path.join(scope_path, "plugins", exist_name), "rb") as f:
            now_new = f.read()
        check(now_new != b"OLD-CONTENT-KEEP-ME",
              "★ 需求2：mode=overwrite 才替换", "archived=%s" % (r_ow.get("archived") or [])[:2])
        # 覆盖必须**留得下退路**：归档路径要回报给界面，且文件真实存在。
        # （旧实现把 _archive 的返回值丢了、失败还 except:pass ——
        #   用户以为有备份，其实可能没有。）
        arch = r_ow.get("archived") or []
        check(bool(arch), "★ 需求2：覆盖后回报了归档路径（界面能告诉用户存哪了）",
              str(arch)[:120])
        check(all(os.path.isfile(x) for x in arch if isinstance(x, str)),
              "★ 需求2：归档文件真实存在", str(arch)[:120])
        old_backed = [x for x in arch
                      if isinstance(x, str) and os.path.basename(x) == exist_name]
        if old_backed:
            with open(old_backed[0], "rb") as f:
                check(f.read() == b"OLD-CONTENT-KEEP-ME",
                      "★ 需求2：归档里存的是**覆盖前**的旧内容")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n通过 %d，失败 %d" % (len(PASS), len(FAIL)))
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
