# -*- coding: utf-8 -*-
"""规则模块加载器单测（对应需求确认稿第 8 节 A11）。

全部在临时沙盒里跑，**不碰用户真实目录、不碰 configview/rules/**。
"""
import atexit
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from configview.plugin_rules import (  # noqa: E402
    KIND_ATTACHED, KIND_CONFIG, KIND_DOC, KIND_PRIMARY, MAX_DEPTH, RuleError,
    TARGET_DATA,
    TARGET_PLUGINS, classify_file, load_modules, normalize_stem, rule_for,
    validate_module,
)

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


ROOT = tempfile.mkdtemp(prefix="cv_rules_")
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)


def write_module(name, data, into=None):
    """写一个模块文件。`into` 给定时写进那个目录（用于同目录拼接测试）。"""
    d = into or os.path.join(ROOT, name)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, name + ".json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return d


def mod(module, rules, priority=100, **kw):
    d = {"module": module, "version": 1, "priority": priority,
         "description": kw.get("desc", "测试用"),
         "evidence": kw.get("ev", "测试用依据"), "rules": rules}
    return d


GOOD = mod("m-good", [
    {"kind": KIND_PRIMARY, "match": {"ext": ".dll"}, "target": TARGET_PLUGINS,
     "evidence": "README: d2rloader\\plugins\\x.dll"},
])

# =============== 1. 基本加载 ===============
d = write_module("m-good.json", GOOD)
res = load_modules(d)
check("模块能加载", len(res["modules"]) == 1, str(res))
check("规则条数正确", len(res["rules"]) == 1, str(res["rules"]))
check("无跳过", res["skipped"] == [], str(res["skipped"]))

# =============== 2. 硬约束：没evidence 必须拒收 ===============
noev = mod("m-noev", [
    {"kind": KIND_PRIMARY, "match": {"ext": ".dll"}, "target": TARGET_PLUGINS},
])
try:
    validate_module(noev, "m-noev")
    check("★缺 evidence 的模块被拒收", False, "竟然通过了")
except RuleError as e:
    check("★缺 evidence 的模块被拒收", "evidence" in str(e), str(e))
d2 = write_module("m-noev.json", noev)
res2 = load_modules(d2)
check("★坏模块被跳过且如实报出原因",
      len(res2["modules"]) == 0 and len(res2["skipped"]) == 1
      and "evidence" in res2["skipped"][0]["error"], str(res2["skipped"]))

# =============== 3. 硬约束：非法 kind / target ===============
for bad, why in (
    ({"kind": "不存在的角色", "match": {}, "target": TARGET_PLUGINS,
      "evidence": "x"}, "kind"),
    ({"kind": KIND_PRIMARY, "match": {}, "target": "不存在的目录",
      "evidence": "x"}, "target"),
):
    m = mod("m-bad", [bad])
    try:
        validate_module(m, "m-bad")
        check("★非法 %s 被拒收" % why, False, "竟然通过了")
    except RuleError as e:
        check("★非法 %s 被拒收" % why, why in str(e), str(e))

# =============== 4. 拼接：多模块共存不互相覆盖 ===============
dm = write_module("m-a.json", mod("m-a", [
    {"kind": KIND_PRIMARY, "match": {"ext": ".dll"}, "target": TARGET_PLUGINS,
     "evidence": "A"}], priority=10))
write_module("m-b.json", mod("m-b", [
    {"kind": KIND_CONFIG, "match": {"ext": ".toml"}, "target": "config",
     "evidence": "B"}], priority=20), into=dm)
resm = load_modules(dm)
check("★两个模块都加载", len(resm["modules"]) == 2, str(len(resm["modules"])))
check("★按 priority 升序", [m["module"] for m in resm["modules"]] == ["m-a", "m-b"],
      str([m["module"] for m in resm["modules"]]))
check("★规则都还在（没被覆盖）", len(resm["rules"]) == 2, str(len(resm["rules"])))

# =============== 5. 拼接：同名 module 取priority 大的 ===============
dsame = write_module("m-same", mod("m-x", [
    {"kind": KIND_PRIMARY, "match": {"ext": ".dll"}, "target": TARGET_PLUGINS,
     "evidence": "旧"}], priority=10))
write_module("m-new.json", mod("m-x", [
    {"kind": KIND_PRIMARY, "match": {"ext": ".dll"}, "target": TARGET_PLUGINS,
     "evidence": "新"},
    {"kind": KIND_ATTACHED, "match": {"ext": ".mpq"}, "target": TARGET_PLUGINS,
     "evidence": "新"}], priority=99), into=dsame)
rss = load_modules(dsame)
check("★同名 module 只保留一个", len(rss["modules"]) == 1,
      str(len(rss["modules"])))
check("★取 priority 大的那条（规则数 2 = 新版）",
      len(rss["rules"]) == 2, str(len(rss["rules"])))
check("★被覆盖的来源有记录",
      "m-same.json" in rss["modules"][0].get("merged_from", []),
      str(rss["modules"][0].get("merged_from")))

# =============== 6. 一个坏文件不让整体不可用 ===============
dall = write_module("m-ok.json", GOOD)
with open(os.path.join(dall, "broken.json"), "w", encoding="utf-8") as f:
    f.write("{ 这不是合法 JSON")
resb = load_modules(dall)
check("★坏 JSON 被跳过且好模块照常生效",
      len(resb["modules"]) == 1 and len(resb["skipped"]) == 1,
      str(resb["skipped"]))

# =============== 7. 归组词干（实测39/43 覆盖）===============
for f, dnm in [("AutoGoldPickup.dll", "autogoldpickup"),
               ("d2rl-chronicle-ground-flag.dll", "chronicle ground flag"),
               ("d2rl-item-quality-backgrounds.mpq", "item-quality-backgrounds"),
               ("d2rl-stash-search.dll", "StashSearch"),
               ("d2rl-mercenary-drop-on-hire.dll", "mercenary drop on hire")]:
    check("★词干归一 %s ↔ %s" % (f, dnm),
          normalize_stem(f) == normalize_stem(dnm),
          "%s ≠ %s" % (normalize_stem(f), normalize_stem(dnm)))

# =============== 8. 形态分类 ===============
check("dll 认成本体",
      classify_file("x.dll")["kind"] == KIND_PRIMARY)
check("mpq 目录形态认成附属物",
      classify_file("x.mpq", True)["kind"] == KIND_ATTACHED
      and classify_file("x.mpq", True)["shape"] == "dir")
check("mpq 文件形态认成附属物",
      classify_file("x.mpq")["kind"] == KIND_ATTACHED
      and classify_file("x.mpq")["shape"] == "file")
check("toml 认成配置",
      classify_file("x.toml")["kind"] == KIND_CONFIG)
check("README 认成说明文档",
      classify_file("README.txt")["kind"] == "doc")
check("无后缀文件**不猜**（交调用方按 MZ 头判）",
      classify_file("x")["kind"] == "noext")
check("json 不猜（归plugins 还是 patches 由规则表定）",
      classify_file("x.json")["kind"] == "json")
check("config 目录认成容器",
      classify_file("config", True)["kind"] == "container")
check("data 目录认成容器",
      classify_file("data", True)["kind"] == "container")

# =============== 9. 查不到就返回 None，绝不猜 ===============
check("★匹配不到返回 None 而不是猜",
      rule_for([{"kind": KIND_PRIMARY, "match": {}, "target": "plugins"}],
               KIND_CONFIG, ".toml") is None)

# =============== 10. 递归深度上限 ===============
check("★递归上限是两层（用户拍板）", MAX_DEPTH == 2, str(MAX_DEPTH))

# =============== 11. 内置规则目录能加载 ===============
builtin = os.path.join(os.path.dirname(HERE), "configview", "rules")
rb = load_modules(builtin)
check("内置规则目录存在", os.path.isdir(builtin), builtin)
check("★内置模块全部加载无跳过",
      len(rb["modules"]) >= 3 and rb["skipped"] == [],
      "跳过：%s" % rb["skipped"])
check("★内置规则覆盖 dll→plugins",
      (rule_for(rb["rules"], KIND_PRIMARY, ".dll") or {}).get("target")
      == TARGET_PLUGINS)
check("★内置规则覆盖 json→patches",
      (rule_for(rb["rules"], KIND_PRIMARY, ".json") or {}).get("target")
      == "patches")
check("★内置规则覆盖 mpq→plugins",
      (rule_for(rb["rules"], KIND_ATTACHED, ".mpq") or {}).get("target")
      == TARGET_PLUGINS)
check("★内置规则覆盖 txt→data",
      (rule_for(rb["rules"], KIND_ATTACHED, ".txt") or {}).get("target")
      == TARGET_DATA)
# 每条规则都必须有出处
noev_rules = [r for r in rb["rules"] if not (r.get("evidence") or "").strip()]
check("★内置每条规则都带 README 出处", not noev_rules,
      str(noev_rules[:2]))


# =============== A5：说明文档的中文名（2026-10-10）===============
# 起因：`自动拾取入库插件.zip` 里的 `使用说明.md` 被判成 unmatched、
#   `readme` 为 null → **文件根本没进库**，用户在库里看不到这个包的中文说明。
check("★ 英文 readme 仍是说明", classify_file("readme.txt")["kind"] == KIND_DOC)
check("★ README-中文.md 仍是说明（前缀 readme）",
      classify_file("README-中文.md")["kind"] == KIND_DOC)
check("★ 使用说明.md 认成说明（A5 要修的正主）",
      classify_file("使用说明.md")["kind"] == KIND_DOC,
      str(classify_file("使用说明.md")))
check("★ 使用说明.txt 认成说明",
      classify_file("使用说明.txt")["kind"] == KIND_DOC)
check("★ 说明.txt 认成说明", classify_file("说明.txt")["kind"] == KIND_DOC)
# 反例：一刀切把 md/txt 都当说明会误吞这两类（实测样本里真有）
check("★ CMakeLists.txt **不是**说明（构建脚本，实测样本里有）",
      classify_file("CMakeLists.txt")["kind"] != KIND_DOC,
      str(classify_file("CMakeLists.txt")))
check("★ lvlprest.txt **不是**说明（是游戏数据表）",
      classify_file("lvlprest.txt")["kind"] != KIND_DOC)
check("★ 正常 dll / toml 没被说明规则误伤",
      classify_file("x.dll")["kind"] == KIND_PRIMARY
      and classify_file("gold-pet.toml")["kind"] == KIND_CONFIG)

# 端到端：中文说明现在真的能成为 readme（= 会被复制进库）
_zip_src = os.path.join(ROOT, "pkg-a5")
os.makedirs(_zip_src, exist_ok=True)
for _n, _b in (("d2rl-a5.dll", b"MZ" + b"\x00" * 30),
               ("使用说明.md", "# 说明\n".encode("utf-8"))):
    with open(os.path.join(_zip_src, _n), "wb") as _f:
        _f.write(_b)
try:
    from configview import plugin_package  # noqa: E402

    _rules = load_modules(os.path.join(HERE, "..", "configview", "rules"))["rules"]
    _res = plugin_package.scan_package(_zip_src, _rules)
    _p = (_res.get("packages") or [{}])[0]
    check("★ 端到端：中文说明成了 readme（会进库）",
          _p.get("readme") == "使用说明.md", str(_p.get("readme")))
    check("★ 端到端：它不再出现在 unmatched 里",
          not [u for u in (_p.get("unmatched") or [])
               if u.get("name") == "使用说明.md"],
          str([u.get("name") for u in (_p.get("unmatched") or [])]))
except Exception as _ex:                      # 取样失败要报红，不能静默
    check("★ 端到端：中文说明成了 readme（会进库）", False, str(_ex))

# =============== 汇总 ===============
ok = sum(1 for _, c, _ in _results if c)
bad = [r for r in _results if not r[1]]
for name, cond, detail in _results:
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  -> " + detail) if (detail and not cond) else ""))
print("\n共 %d 项：通过 %d，失败 %d" % (len(_results), ok, len(bad)))
sys.exit(1 if bad else 0)