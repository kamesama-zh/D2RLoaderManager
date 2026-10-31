# -*- coding: utf-8 -*-
"""从 mod 冲突统计（模组页冲突标记的数据层）。"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configview import modwall  # noqa: E402

_ok = _fail = 0


def check(name, cond, extra=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print("  PASS", name)
    else:
        _fail += 1
        print("  FAIL", name, ("→ " + str(extra)[:200]) if extra else "")


def mkmod(root, name, files):
    """造一个从 mod：<root>/<name>/data/<相对路径>"""
    base = os.path.join(root, name, "data")
    for rel in files:
        p = os.path.join(base, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(name + ":" + rel)


tmp = tempfile.mkdtemp(prefix="cf_")
data = os.path.join(tmp, "dd")
os.makedirs(data)
src = os.path.join(tmp, "mods-src")
os.makedirs(src)

# 汉化：3 个文件；字体放大：与汉化撞 2 个；隐藏头盔：完全不撞
mkmod(src, "汉化", ["ui/a.json", "ui/b.json", "lng/c.json"])
mkmod(src, "字体放大", ["ui/a.json", "ui/b.json", "ui/d.json"])
mkmod(src, "隐藏头盔", ["hd/helm.model"])

st = modwall.load_state(data)
for n in ("汉化", "字体放大", "隐藏头盔"):
    modwall.add_from(st, os.path.join(src, n), n)
modwall.save_state(data, st)

print("\n=== 1. 全部未勾选：只报「潜在重叠」 ===")
c = modwall.conflicts(st)
check("重名文件数 = 2", c["total"] == 2, c["total"])
check("没有一个是「双方都勾着」", c["active"] == 0, c["active"])
check("汉化 涉及 2 个", c["by_mod"].get("汉化") == 2, c["by_mod"])
check("字体放大 涉及 2 个", c["by_mod"].get("字体放大") == 2, c["by_mod"])
check("隐藏头盔 不涉及", "隐藏头盔" not in c["by_mod"], c["by_mod"])

print("\n=== 2. 都勾上：变成真冲突 ===")
for r in st["from"]:
    if r["name"] in ("汉化", "字体放大"):
        r["enabled"] = True
modwall.save_state(data, st)
c2 = modwall.conflicts(modwall.load_state(data))
check("真冲突数 = 2", c2["active"] == 2, c2["active"])

print("\n=== 3. 赢家 = 列表顺序后一个 ===")
it = {x["rel"]: x for x in c2["items"]}
check("ui/a.json 的赢家是 字体放大",
      it.get("ui/a.json", {}).get("winner") == "字体放大", it.get("ui/a.json"))
check("还是 active", it.get("ui/a.json", {}).get("active") is True, it.get("ui/a.json"))

print("\n=== 4. 路径统一用正斜杠（前端展示/比对都方便） ===")
check("不含反斜杠", all("\\" not in x["rel"] for x in c2["items"]),
      [x["rel"] for x in c2["items"]])

print("\n=== 5. 只勾一个：退回「潜在重叠」 ===")
st3 = modwall.load_state(data)
for r in st3["from"]:
    r["enabled"] = (r["name"] == "汉化")
modwall.save_state(data, st3)
c3 = modwall.conflicts(modwall.load_state(data))
check("total 仍算出 2（勾选前就该看见）", c3["total"] == 2, c3["total"])
check("但 active 归零", c3["active"] == 0, c3["active"])

print("\n=== 6. 从 mod 目录不可用时不炸 ===")
os.rename(os.path.join(src, "汉化"), os.path.join(src, "汉化_gone"))
c4 = modwall.conflicts(modwall.load_state(data))
check("跳过硬缺失的目录而不是抛异常", isinstance(c4, dict), c4)

print("\n共 %d 项：通过 %d，失败 %d" % (_ok + _fail, _ok, _fail))
sys.exit(0 if _fail == 0 else 1)
