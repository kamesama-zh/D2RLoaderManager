# -*- coding: utf-8 -*-
"""插件包识别单测（对应需求确认稿第 8 节 A3 / A6 / A7）。

包形态按**实测样本**构造（`for d2rloader` 43 个包），全部在临时沙盒里跑，
**不碰用户真实目录、不碰 configview/rules/**。
"""
import atexit
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from configview.plugin_package import scan_package  # noqa: E402
from configview.plugin_rules import load_modules  # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


ROOT = tempfile.mkdtemp(prefix="cv_pkg_")
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)
RULES = load_modules(os.path.join(os.path.dirname(HERE), "configview", "rules"))
rules = RULES["rules"]


def mkpkg(name, files, dirs=()):
    """造一个包。`files` 里 `(相对路径, 内容)`；**str 自动按 utf-8 编码**。

    （踩过：统一用二进制写，但传字符串进去直接 TypeError。）
    """
    p = os.path.join(ROOT, name)
    os.makedirs(p, exist_ok=True)
    for rel, data in files:
        fp = os.path.join(p, rel)
        d = os.path.dirname(fp)
        if d:
            os.makedirs(d, exist_ok=True)
        if isinstance(data, str):
            data = data.encode("utf-8")
        with open(fp, "wb") as f:
            f.write(data)
    for d in dirs:
        os.makedirs(os.path.join(p, d), exist_ok=True)
    return p


DLL = b"MZ" + b"\x00" * 100
# ============================================================
# 1. 平铺包（实测多数）：dll + 同名 mpq 目录 + README
# ============================================================
p1 = mkpkg("flat", [
    ("d2rl-item-quality-backgrounds.dll", DLL),
    ("d2rl-item-quality-backgrounds.mpq/data/x.sprite", b"SPR"),
    ("README.txt", "plugins\nd2rloader\\plugins\\d2rl-item-quality-backgrounds.dll\n"
                   "d2rloader\\plugins\\d2rl-item-quality-backgrounds.mpq\n"
                   "中文编码测试：各稀有度不同背景色"),
])
r1 = scan_package(p1, rules)
check("★平铺包归成 1 条", len(r1["packages"]) == 1, str(len(r1["packages"])))
e1 = r1["packages"][0]
check("★本体是 dll", e1["display_stem"] == "d2rl-item-quality-backgrounds.dll",
      str(e1["display_stem"]))
check("★本体去 plugins/", e1["target"] == "plugins", str(e1["target"]))
mpq = [i for i in e1["items"] if i["ext"] == ".mpq"]
check("★mpq 目录形态被认成附属物且跟随本体",
      len(mpq) == 1 and mpq[0]["shape"] == "dir" and mpq[0]["target"] == "plugins",
      str(mpq))
check("★README 被认出来（不是插件本体）",
      e1["readme"] == "README.txt", str(e1["readme"]))
check("★README 摘要保留中文",
      "各稀有度不同背景色" in e1["readme_text"], repr(e1["readme_text"][:40]))

# ============================================================
# 2. 自带目录树（实测 Regression）：顶层是 plugins/ 与 config/
# ============================================================
p2 = mkpkg("tree", [
    ("plugins/d2rl-regression.dll", DLL),
    ("plugins/d2rl-regression.mpq/data/local/lng/x.json", b"{}"),
    ("config/regression.toml", "k = 1\n"),
])
r2 = scan_package(p2, rules)
check("★自带目录树的包也能识别", len(r2["packages"]) == 1,
      str(len(r2["packages"])))
e2 = r2["packages"][0]
check("★目录树包本体也是 dll", e2["display_stem"] == "d2rl-regression.dll",
      str(e2["display_stem"]))
tg = {i["name"]: i["target"] for i in e2["items"]}
check("★toml 进 config/", tg.get("regression.toml") == "config", str(tg))
check("★dll 进 plugins/", tg.get("d2rl-regression.dll") == "plugins", str(tg))

# ============================================================
# 3. patches 类（实测 12 个）：单个 json 进 patches/
# ============================================================
p3 = mkpkg("patchy", [
    ("Disable Legacy Local Blood Censorship.json", b"{}"),
    ("readme.txt", "patches\nd2rloader\\patches\\Disable Legacy Local Blood Censorship.json\n"),
])
r3 = scan_package(p3, rules)
check("★patches 类归成 1 条", len(r3["packages"]) == 1, str(len(r3["packages"])))
e3 = r3["packages"][0]
check("★patches 类 json 认成**本体**",
      e3["kind"] == "primary" and e3["display_stem"].endswith(".json"),
      "%s / %s" % (e3["kind"], e3["display_stem"]))
check("★patches 类目标目录是 patches/", e3["target"] == "patches",
      str(e3["target"]))

# ============================================================
# 4. 配置名与插件名不同名（A7，实测 AutoGoldPickup）
# ============================================================
p4 = mkpkg("diffname", [
    ("AutoGoldPickup.dll", DLL),
    ("gold-pickup-range.toml", "r = 3\n"),
])
r4 = scan_package(p4, rules)
check("★A7：配置名不同名时仍归成**1 条**", len(r4["packages"]) == 1,
      "归成了 %d 条：%s" % (len(r4["packages"]),
                       [x["display_stem"] for x in r4["packages"]]))
# ⚠️ 下面几处一律用 `r4["packages"][0] if ... else {}` 取，
# **不要直接下标** —— 实现出问题时测试会带着 IndexError 崩掉，
# 跑不到汇总，失败形态完全不可读（本项目已踩过：`tests/test_statepack.py`
# 记的同一个教训）。
tg4 = ({i["name"]: i["target"] for i in r4["packages"][0]["items"]}
       if r4["packages"] else {})
check("★A7：toml 与 dll 在同一条里且各自目标正确",
      tg4.get("gold-pickup-range.toml") == "config"
      and tg4.get("AutoGoldPickup.dll") == "plugins", str(tg4))

# ============================================================
# 5. txt 附属物（实测 InventoryRule / whirlwindctcchance）
# ============================================================
p5 = mkpkg("withtxt", [
    ("InventoryRule.dll", DLL),
    ("inventoryrule.txt", "col\n"),
])
r5 = scan_package(p5, rules)
tg5 = {i["name"]: i["target"] for i in r5["packages"][0]["items"]} \
    if r5["packages"] else {}
check("★txt 附属物进 data/（游戏数据表，不是 d2rloader 配置）",
      tg5.get("inventoryrule.txt") == "data", str(tg5))

# ============================================================
# 6. 无扩展名 dll（实测 AttackSpeedUncap，靠 MZ 头认）
# ============================================================
p6 = mkpkg("noext", [
    ("AttackSpeedUncap", DLL),
    ("attack-speed-uncap.toml", "x = 1\n"),
])
r6 = scan_package(p6, rules)
check("★无扩展名的 MZ 文件认成 dll 本体",
      bool(r6["packages"])
      and r6["packages"][0]["display_stem"] == "AttackSpeedUncap",
      str(r6["packages"][0]["display_stem"]) if r6["packages"] else "无条目")
# 反向：同样无扩展名但不是 MZ，就不能认成 dll
p6b = mkpkg("noext_notm", [("randomfile", b"NOTMZ" + b"\x00" * 50)])
r6b = scan_package(p6b, rules)
check("★无扩展名且非 MZ 的**不认成 dll**（不猜）",
      not r6b["packages"] or not r6b["packages"][0]["display_stem"],
      str(r6b["packages"]))

# ============================================================
# 7. mpq 文件形态（实测存在两种形态）
# ============================================================
p7 = mkpkg("mpqfile", [("x.dll", DLL), ("x.mpq", b"MPQ\x1a")])
r7 = scan_package(p7, rules)
mp7 = [i for i in r7["packages"][0]["items"] if i["ext"] == ".mpq"] \
    if r7["packages"] else []
check("★mpq 文件形态也认成附属物",
      len(mp7) == 1 and mp7[0]["shape"] == "file", str(mp7))

# ============================================================
# 8. 递归上限两层（用户拍板）
# ============================================================
# 注意 `x.mpq` 是 mpq 目录形态，**绝不下钻**（里面的 sprite 不是插件文件）。
# 所以这里用 `sub/` 当第二层载体，验证「第二层能抓、第三层不抓」。
p8 = mkpkg("deep", [
    ("x.dll", DLL),
    ("config/x.toml", "k=1\n"),          # 第二层：该抓（实测自带目录树的形态）
    ("a/b/c/leaf.txt", b"L"),            # 第四层：不该抓
])
r8 = scan_package(p8, rules)
names8 = {i["name"] for i in r8["packages"][0]["items"]} if r8["packages"] else set()
check("★递归到第二层能抓到配置", "x.toml" in names8, str(names8))
check("★超过两层的文件**不被抓进来**（不无限递归）",
      "leaf.txt" not in names8, str(names8))

# 另测：mpq 目录形态绝不下钻（否则上百个 sprite 全被当插件文件）
p8b = mkpkg("mpqdeep", [
    ("y.dll", DLL),
    ("y.mpq/a/b/c/sprite.sprite", b"S"),
])
r8b = scan_package(p8b, rules)
names8b = {i["name"] for i in r8b["packages"][0]["items"]} if r8b["packages"] else set()
check("★mpq 目录绝不下钻（sprite 不会被当成插件文件）",
      "y.mpq" in names8b and "sprite.sprite" not in names8b, str(names8b))

# ============================================================
# 9. 不猜：认不出的条目如实报出
# ============================================================
p9 = mkpkg("weird", [("x.dll", DLL), ("unknown.bin", b"\x00\x01")])
r9 = scan_package(p9, rules)
check("★认不出的条目进 unmatched 而不是被瞎归类",
      r9["packages"] and r9["packages"][0]["unmatched"], str(r9["packages"]))
check("★不猜：unmatched 里写明原因",
      r9["packages"] and r9["packages"][0]["unmatched"][0].get("reason"),
      str(r9["packages"][0]["unmatched"] if r9["packages"] else []))

# ============================================================
# 10. 空包 / 非文件夹
# ============================================================
p10 = os.path.join(ROOT, "empty")
os.makedirs(p10, exist_ok=True)
check("★空包如实报「没有可识别的文件」",
      scan_package(p10, rules)["unmatched"], "应报未识别")
check("★非文件夹如实报「不是文件夹」",
      scan_package(os.path.join(ROOT, "nope"), rules)["unmatched"], "应报未识别")

# ============================================================
# 11. 多个本体时不乱并（不猜该归谁）
# ============================================================
p11 = mkpkg("two", [
    ("a.dll", DLL), ("a.mpq", b"MPQ"),
    ("b.dll", DLL),
    ("c.toml", "k=1\n"),
])
r11 = scan_package(p11, rules)
hosts11 = [p for p in r11["packages"] if p["kind"] == "primary"]
check("★多个本体时各自成条、不乱合并", len(hosts11) == 2,
      "本体数=%d" % len(hosts11))
check("★多本体时无主配置保持独立列出（不猜归谁）",
      any(p["kind"] == "auxiliary" for p in r11["packages"]),
      str([p["kind"] for p in r11["packages"]]))


# =============== 汇总 ===============
ok = sum(1 for _, c, _ in _results if c)
bad = [r for r in _results if not r[1]]
for name, cond, detail in _results:
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  -> " + detail) if (detail and not cond) else ""))
print("\n共 %d 项：通过 %d，失败 %d" % (len(_results), ok, len(bad)))
sys.exit(1 if bad else 0)