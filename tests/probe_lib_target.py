# -*- coding: utf-8 -*-
"""沙盒实测：启用时，extras 里 target=config / _doc 的文件**到底落到哪个目录**。

按导入规则：config -> <范围>/d2rloader/config/，plugins -> plugins/。
实测答案是唯一可信的判据，不读代码下结论。
"""
import atexit
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from configview.plugin_library import PluginLibrary  # noqa: E402

sandbox = tempfile.mkdtemp(prefix="probe_libtgt_")
atexit.register(shutil.rmtree, sandbox, ignore_errors=True)

# ---- 造一个「库」和一个「使用目录(scope)」 ----
lib = PluginLibrary(os.path.join(sandbox, "plugin-library"))
scope = os.path.join(sandbox, "game", "d2rloader")
plugins_dir = os.path.join(scope, "plugins")
config_dir = os.path.join(scope, "config")
os.makedirs(plugins_dir, exist_ok=True)
os.makedirs(config_dir, exist_ok=True)

# ---- 造一个插件包：dll + toml(target=config) + README(target=_doc) ----
src = os.path.join(sandbox, "src")
os.makedirs(src, exist_ok=True)
dll = os.path.join(src, "gamma.dll")
with open(dll, "wb") as f:
    f.write(b"MZ" + b"\0" * 200)
toml = os.path.join(src, "gamma-range.toml")
with open(toml, "w", encoding="utf-8") as f:
    f.write("[cfg]\nrange = 30\n")
readme = os.path.join(src, "README.txt")
with open(readme, "w", encoding="utf-8") as f:
    f.write("install notes")

lib.import_file(dll, name_hint="gamma", extras=[
    {"name": "gamma-range.toml", "path": toml, "shape": "file",
     "target": "config", "role": "配置"},
    {"name": "README.txt", "path": readme, "shape": "file",
     "target": "_doc", "role": "说明文档"},
])

print("== 库里 pkg 文件夹内容 ==")
for fn in sorted(os.listdir(lib.pkg_dir("gamma"))):
    print("   pkgs/gamma/", fn)

r = lib.set_installed("gamma.dll", True, plugins_dir, config_dir=config_dir)
print("\n== 启用返回 ok=%s ==" % r.get("ok"))
for a in r.get("actions", []):
    print("   action:", a.get("file"), "->", a.get("action"))

print("\n== 启用后磁盘实况 ==")
print(" plugins/ :", sorted(os.listdir(plugins_dir)))
print(" config/  :", sorted(os.listdir(config_dir)))

toml_in_plugins = os.path.isfile(os.path.join(plugins_dir, "gamma-range.toml"))
toml_in_config = os.path.isfile(os.path.join(config_dir, "gamma-range.toml"))
readme_in_plugins = os.path.isfile(os.path.join(plugins_dir, "README.txt"))

print("\n== 判定 ==")
print(" 配置应在 config/  -> 实际在 config/? %s" % toml_in_config)
print(" 配置错落 plugins/ -> 实际在 plugins/? %s" % toml_in_plugins)
print(" README 错落 plugins/ -> %s" % readme_in_plugins)

# ---- 停用后这些错落的文件会被清掉吗 ----
r2 = lib.set_installed("gamma.dll", False, plugins_dir, config_dir=config_dir)
print("\n== 停用后 ==")
print(" plugins/ :", sorted(os.listdir(plugins_dir)))
print(" config/  :", sorted(os.listdir(config_dir)))
