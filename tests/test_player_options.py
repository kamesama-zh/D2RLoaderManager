# -*- coding: utf-8 -*-
"""「玩家选项声明」机制单测（对应 D2R 启动器玩家模式需求确认 · 第 3 章第 1 项）。

全部在临时沙盒里跑，**不碰用户真实数据目录、不碰 configview/player_options_builtin/**；
真实内置声明只在最后做一次「能加载、能出视图」的只读冒烟。
"""
import atexit
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from configview import player_options as po  # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


# =============== 沙盒：伪造内置/用户声明目录 ===============
SANDBOX = tempfile.mkdtemp(prefix="po_test_")
BUILTIN = os.path.join(SANDBOX, "builtin")
USER = os.path.join(SANDBOX, "data", "player-options")
os.makedirs(BUILTIN, exist_ok=True)
os.makedirs(USER, exist_ok=True)
DATA_DIR = os.path.dirname(USER)

_real_builtin = po.builtin_dir
_real_user = po.user_dir
po.builtin_dir = lambda: BUILTIN
po.user_dir = lambda dd: USER
atexit.register(lambda: (shutil.rmtree(SANDBOX, ignore_errors=True)))


def _decl(target="demo.toml", title="演示插件", groups=None, hide=None):
    return {"version": 1, "target": target, "title": title,
            "hide_keys": hide or [],
            "groups": groups or [{"id": "g1", "name": "常规", "advanced": False,
                                  "options": []}]}


GOOD_OPT = {"key": "show_marks", "label": "显示标记", "type": "bool",
            "desc": "在小地图上显示标记"}


def _write(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)


# =============== 1. 校验器 ===============
check("校验：合法声明零错误", po.validate_decl(_decl(groups=[
    {"id": "g", "name": "常规", "advanced": False,
     "options": [dict(GOOD_OPT), {"key": "size", "label": "大小", "type": "number",
                                  "min": 1, "max": 10},
                                 {"key": "shape", "label": "形状", "type": "select",
                                  "choices": [{"value": "dot", "label": "圆点"}]}]}
])) == [])

_e = po.validate_decl(_decl(groups=[{"id": "g", "name": "常规", "options": [
    {"key": "k", "type": "bool"}]}]))
check("校验：缺 label 拒绝", any("label" in x for x in _e), ";".join(_e))

_e = po.validate_decl(_decl(groups=[{"id": "g", "name": "常规", "options": [
    {"key": "k", "label": "x", "type": "dropdown"}]}]))
check("校验：非法 type 拒绝", any("type 非法" in x for x in _e), ";".join(_e))

_e = po.validate_decl(_decl(groups=[{"id": "g", "name": "常规", "options": [
    {"key": "k", "label": "x", "type": "select"}]}]))
check("校验：select 缺 choices 拒绝", any("choices" in x for x in _e), ";".join(_e))

_e = po.validate_decl({"version": 1})
check("校验：缺 target/title/groups 拒绝", len(_e) >= 3, ";".join(_e))

_e = po.validate_decl(_decl(groups=[{"id": "g", "options": [
    {"key": "k", "label": "x", "type": "bool"}]}]))
check("校验：分组缺 name 拒绝", any("name" in x for x in _e), ";".join(_e))

# =============== 2. 加载与覆盖 ===============
_write(os.path.join(BUILTIN, "demo.toml.json"),
       _decl(title="内置版", groups=[{"id": "g", "name": "常规", "options": [GOOD_OPT]}]))
d, src, err = po.load_decl("demo.toml", DATA_DIR)
check("加载：命中内置", src == "builtin" and d["title"] == "内置版", str(err))

_write(os.path.join(USER, "demo.toml.json"),
       _decl(title="用户版", groups=[{"id": "g", "name": "常规", "options": [GOOD_OPT]}]))
d, src, err = po.load_decl("demo.toml", DATA_DIR)
check("加载：用户覆盖内置", src == "user" and d["title"] == "用户版", str(err))

# 用户声明坏 → 报错且**不回落**内置（静默用旧版会掩盖开发者改坏的事实）
_write(os.path.join(USER, "demo.toml.json"), {"version": 1})
d, src, err = po.load_decl("demo.toml", DATA_DIR)
check("加载：用户声明坏→报错不回落", d is None and src == "user" and "不合法" in (err or ""),
      str(err))
os.remove(os.path.join(USER, "demo.toml.json"))

d, src, err = po.load_decl("不存在.toml", DATA_DIR)
check("加载：未声明→ (None, None, None)", d is None and src is None and err is None)

check("清单：list_targets 汇总两边",
      "demo.toml" in po.list_targets(DATA_DIR))

# =============== 3. 视图（现值注入）==============
TOML = """\
# demo
schema_version = 21

[general]
enabled = true
reveal_map = true

[monsters.normal]
shape = "dot"
size = 6.00
"""
_decl_mapsense = _decl(target="demo.toml", title="地图标记", hide=["schema_version"],
                       groups=[
    {"id": "g1", "name": "常用", "advanced": False, "options": [
        {"key": "general.enabled", "label": "启用", "type": "bool"},
        {"key": "general.reveal_map", "label": "开图", "type": "bool"},
        {"key": "monsters.normal.shape", "label": "形状", "type": "select",
         "choices": [{"value": "dot", "label": "圆点"}]},
        {"key": "monsters.normal.size", "label": "大小", "type": "number",
         "min": 2, "max": 40},
        {"key": "monsters.champion.size", "label": "冠军大小", "type": "number"},
    ]},
    {"id": "g2", "name": "高级", "advanced": True, "options": [
        {"key": "enabled", "label": "歧义裸键不猜", "type": "bool"},
    ]},
])
view = po.build_view(TOML, _decl_mapsense)
g1 = {o["key"]: o for o in view["groups"][0]["options"]}
g2 = {o["key"]: o for o in view["groups"][1]["options"]}

check("视图：bool 现值 true", g1["general.enabled"]["value"] == "true"
      and g1["general.enabled"]["present"] is True)
check("视图：字符串值带类型", g1["monsters.normal.shape"]["value"] == "dot"
      and g1["monsters.normal.shape"]["vtype"] == "string")
check("视图：数字值", g1["monsters.normal.size"]["value"] == "6.00")
check("视图：声明了但配置里没有 → present=false",
      g1["monsters.champion.size"]["present"] is False
      and "value" not in g1["monsters.champion.size"])
check("视图：hide_keys 被剔除", "schema_version" not in g1)
check("视图：歧义裸键（general.enabled 与 [general] 无关、全表无第二 enabled）→ 命中",
      g2["enabled"]["present"] is True)
check("视图：advanced 标记透传", view["groups"][1]["advanced"] is True
      and g1["general.enabled"]["advanced"] is False)
check("视图：空分组不出现", all(o for g in view["groups"] for o in [g["options"]]))

# =============== 4. 内置真实声明冒烟（只读）===============
try:
    _rd = _real_builtin()
    _targets = {"d2rloader.toml": None, "ruffneckk-mapsense.toml": None}
    _real_toml = {
        "d2rloader.toml": os.path.join(
            "H:" + os.sep, "gamess", "Diablo3.3", "d2rloader", "config", "d2rloader.toml"),
        "ruffneckk-mapsense.toml": os.path.join(
            "H:" + os.sep, "gamess", "Diablo3.3", "d2rloader", "config", "ruffneckk-mapsense.toml"),
    }
    for _name, _decl_obj in _targets.items():
        _p = os.path.join(_rd, _name + ".json")
        with open(_p, "r", encoding="utf-8") as _f:
            _d = json.load(_f)
        _errs = po.validate_decl(_d)
        check("内置冒烟：%s 声明合法" % _name, _errs == [], ";".join(_errs[:3]))
        _tp = _real_toml[_name]
        if os.path.isfile(_tp):
            with open(_tp, "r", encoding="utf-8") as _f:
                _txt = _f.read()
            _v = po.build_view(_txt, _d)
            _opts = [o for g in _v["groups"] for o in g["options"]]
            _missing = [o["key"] for o in _opts if not o["present"]]
            _present_n = len(_opts) - len(_missing)
            check("内置冒烟：%s 键覆盖率（%d/%d）" % (_name, _present_n, len(_opts)),
                  _present_n == len(_opts),
                  "未命中: " + ", ".join(_missing[:8]))
        else:
            check("内置冒烟：%s 真实配置不在本机，跳过覆盖率" % _name, True)
except Exception as _ex:
    check("内置冒烟：真实声明可加载", False, repr(_ex))

# =============== 汇总 ===============
ok = sum(1 for _, c, _ in _results if c)
bad = [r for r in _results if not r[1]]
for name, cond, detail in _results:
    print("  %s %s%s" % ("PASS" if cond else "FAIL", name,
                         ("  -> " + detail) if (detail and not cond) else ""))
print("\n共 %d 项：通过 %d，失败 %d" % (len(_results), ok, len(bad)))
sys.exit(1 if bad else 0)
