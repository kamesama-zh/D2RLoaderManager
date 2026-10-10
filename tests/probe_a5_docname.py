# -*- coding: utf-8 -*-
"""A5 端到端取证：中文名说明文件现在能不能真的进库（沙盒，只读样本）。"""
import atexit
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from configview import plugin_package, plugin_rules  # noqa: E402

TMP = tempfile.mkdtemp(prefix="a5doc-")
atexit.register(shutil.rmtree, TMP, True)

rules = plugin_rules.load_modules(os.path.join(ROOT, "configview", "rules"))["rules"]

src = os.path.join(TMP, "pkg")
os.makedirs(src)
payload = {
    "d2rl-gold-pet.dll": b"MZ" + b"\x00" * 50,
    "gold-pet.toml": b"a = 1\n",
    "使用说明.md": "# 说明\n".encode("utf-8"),
    "CMakeLists.txt": b"cmake_minimum_required(VERSION 3.20)\n",
    "lvlprest.txt": b"Level\tPrest\n",
}
for n, b in payload.items():
    with open(os.path.join(src, n), "wb") as f:
        f.write(b)

res = plugin_package.scan_package(src, rules)
pkg = (res.get("packages") or [{}])[0]
print("readme       =", pkg.get("readme"))
print("readme_text  =", repr((pkg.get("readme_text") or "")[:30]))
print("unmatched    =", [u.get("name") for u in (pkg.get("unmatched") or [])])
print("各文件角色：")
for it in pkg.get("items") or []:
    print("   %-22s %-10s -> %s" % (it.get("name"), it.get("kind"), it.get("target")))
print()
print("★ 中文说明被认成 readme：", pkg.get("readme") == "使用说明.md")
print("★ CMakeLists 没被当说明：",
      not any(it.get("name") == "CMakeLists.txt" and it.get("kind") == "doc"
              for it in pkg.get("items") or []))
