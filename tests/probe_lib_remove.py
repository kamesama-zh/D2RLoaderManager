# -*- coding: utf-8 -*-
"""沙盒实测：库里删除一个插件后，pkg 文件夹会不会留下？

只测「只有 dll」与「dll + 附属物」两种形态，看 remove() 之后的磁盘实况。
不碰用户的真实库 —— 全部在临时目录里做。
"""
import atexit
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from configview.plugin_library import PluginLibrary  # noqa: E402

sandbox = tempfile.mkdtemp(prefix="probe_librm_")
atexit.register(shutil.rmtree, sandbox, ignore_errors=True)


def mk_lib(name):
    d = os.path.join(sandbox, name)
    os.makedirs(d, exist_ok=True)
    return PluginLibrary(d)


def show(label, lib, stem):
    """把某个 pkg 文件夹的实况打出来。"""
    pkg = lib.pkg_dir(stem)
    if not os.path.isdir(pkg):
        print("  %-22s 文件夹【不存在】(已整目录删除)" % label)
        return
    files = []
    for dp, dn, fn in os.walk(pkg):
        for f in fn:
            files.append(os.path.relpath(os.path.join(dp, f), pkg))
    print("  %-22s 文件夹【仍在】文件数=%d %s"
          % (label, len(files), files if files else "(空文件夹)"))


# ---- 场景 1：只有 dll 的包 ----
lib1 = mk_lib("only_dll")
dll1 = os.path.join(sandbox, "alpha.dll")
with open(dll1, "wb") as f:
    f.write(b"MZ" + b"\0" * 100)
lib1.import_file(dll1, name_hint="alpha")
print("场景1 入库后:")
show("alpha", lib1, "alpha")
res = lib1.remove("alpha.dll")
print("  remove -> ok=%s" % res.get("ok"))
print("场景1 删除后:")
show("alpha", lib1, "alpha")

# ---- 场景 2：dll + mpq 目录 + README ----
lib2 = mk_lib("with_extras")
pkgsrc = os.path.join(sandbox, "src_beta")
os.makedirs(os.path.join(pkgsrc, "beta.mpq"), exist_ok=True)
with open(os.path.join(pkgsrc, "beta.mpq", "sprite.bin"), "wb") as f:
    f.write(b"\x01\x02\x03")
with open(os.path.join(pkgsrc, "beta.dll"), "wb") as f:
    f.write(b"MZ" + b"\0" * 100)
with open(os.path.join(pkgsrc, "README.txt"), "w", encoding="utf-8") as f:
    f.write("hello")
with open(os.path.join(pkgsrc, "beta.toml"), "w", encoding="utf-8") as f:
    f.write("[cfg]\nx = 1\n")

lib2.import_file(os.path.join(pkgsrc, "beta.dll"), name_hint="beta",
                 extras=[
                     {"name": "beta.mpq", "path": os.path.join(pkgsrc, "beta.mpq"),
                      "shape": "dir", "target": "plugins", "role": "附属物"},
                     {"name": "README.txt", "path": os.path.join(pkgsrc, "README.txt"),
                      "shape": "file", "target": "_doc", "role": "说明文档"}])
# 模拟「存入当前配置」落在 configs/
lib2.store_factory_config("beta.dll", os.path.join(pkgsrc, "beta.toml"))
print("\n场景2 入库后:")
show("beta", lib2, "beta")
res = lib2.remove("beta.dll")
print("  remove -> ok=%s backup=%s" % (res.get("ok"), res.get("backup")))
print("场景2 删除后:")
show("beta", lib2, "beta")
print("  configs/ 残留:", os.listdir(lib2.configs_dir))
print("  索引条目数:", len(lib2.load_index()["entries"]))
