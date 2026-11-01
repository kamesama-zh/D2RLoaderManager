# -*- coding: utf-8 -*-
"""守卫：固定随机种子清空逻辑 + 「常用配置」切入的优先级（2026-11-01 用户报）。

## 问题一：删掉种子数字后，参数值「泄露」成别的参数

玩家在「固定随机种子」输入框删掉数字，输入框里冒出 `-enablerespec`。

根因是**裸 `-seed`**：清空时只跳过「值」不跳过「flag」，参数串变成
`-seed -enablerespec ...`，而 `seedValue()` 天真地把 `-seed` 后面那个 token
当值读 → 读到别的参数。

同一个洞还有第二处：`rebuildArgs` 判「原值」用的是
`PRESET_FLAGS.indexOf(next) < 0`（不在预置表里就算值），
用户自己加的参数（`-enablerespec`）也不在预置表 → 被当成种子值吞掉，
清空种子后它从参数串里整个消失。

## 问题二：从「常用配置」点条目，页面根本不切换

`loadConfig` 末尾按 `keepPath`（上次选中的配置）恢复，优先级高于刚点的那条书签
→ 点哪个都停在原来那份。玩家看到的是一个永远不变、还可能是只读 JSON 的页面，
就以为「所有选项都不可编辑」。

本守卫抓的是**机制**，不是文案。
"""
import io
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

JS = os.path.join(ROOT, "web", "static", "js", "player.js")
src = io.open(JS, encoding="utf-8").read()

_ok = _fail = 0


def check(name, cond, extra=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print("  PASS", name)
    else:
        _fail += 1
        print("  FAIL", name, ("| " + str(extra)[:220]) if extra else "")


def grab(name):
    """从 player.js 抠出 `name: function (...) { ... }`（按括号配平）。"""
    i = src.find("    " + name + ": function (")
    assert i > 0, name
    j = src.find("{", i)
    depth, k = 0, j
    while k < len(src):
        ch = src[k]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[i:k + 1]
        k += 1
    raise AssertionError(name)


try:
    subprocess.run(["node", "-e", "1"], capture_output=True)
    has_node = True
except FileNotFoundError:
    has_node = False

JS_HEAD = """var PRESETS = [{id:"seed",flag:"-seed",hasValue:true},
               {id:"ns",flag:"-ns",hasValue:false},
               {id:"w",flag:"-w",hasValue:false}];
var PRESET_FLAGS = PRESETS.map(function(p){return p.flag;});
var PD = {
  _argsRaw: "",
"""

JS_TAIL = """
};
function caseOf(raw, changes) {
  PD._argsRaw = raw;
  var before = { seed: PD.seedValue(), on: PD.presetOn(PRESETS[0]) };
  var out = PD.rebuildArgs(changes || {});
  PD._argsRaw = out;
  var after = { seed: PD.seedValue(), on: PD.presetOn(PRESETS[0]) };
  return { out: out, before: before, after: after };
}
var o = {};
o.clear   = caseOf("-seed 446413409 -enablerespec", {seedValue: ""});
o.set     = caseOf("-seed 446413409 -enablerespec", {seedValue: "777"});
o.reorder = caseOf("-enablerespec -seed 446413409", {seedValue: ""});
o.broken  = caseOf("-seed -enablerespec", {seedValue: ""});
o.neg     = caseOf("-seed -12345 -ns", {});
o.empty   = caseOf("", {seedValue: ""});
o.keep    = caseOf("-seed 123 -ns", {ns: true});
o.off     = caseOf("-seed 123 -ns", {ns: false});
console.log(JSON.stringify(o));
"""

try:
    print("\n=== 1. 种子参数：清空后不残留、不吞别的参数 ===")
    if not has_node:
        print("  （跳过：本机没有 node）")
    else:
        script = (JS_HEAD
                  + ",\n".join(grab(n) for n in ("argsTokens", "presetOn",
                                                 "valueAfter", "seedValue",
                                                 "rebuildArgs"))
                  + JS_TAIL)
        r = subprocess.run(["node", "-e", script], capture_output=True,
                           text=True, encoding="utf-8")
        if r.returncode != 0:
            check("node 能跑通 rebuildArgs", False, (r.stderr or "")[:300])
            o = {}
        else:
            o = json.loads(r.stdout.strip())

        if o:
            c = o["clear"]
            check("清空种子：-seed 整个消失（不留裸 flag）",
                  c["out"] == "-enablerespec", c["out"])
            check("清空种子后输入框为空", c["after"]["seed"] == "",
                  c["after"]["seed"])
            check("清空后开关视为关闭", c["after"]["on"] is False, c["after"]["on"])
            check("清空种子：别的参数原位保留",
                  c["out"].split() == ["-enablerespec"], c["out"])

            check("填种子：原位替换值",
                  o["set"]["out"] == "-seed 777 -enablerespec", o["set"]["out"])
            check("顺序反过来（参数在前）：也能清干净",
                  o["reorder"]["out"] == "-enablerespec", o["reorder"]["out"])
            check("历史残缺串 -seed -enablerespec：不把参数当值",
                  o["broken"]["before"]["seed"] == "", o["broken"]["before"])
            check("残缺串重新拼接后不丢参数",
                  o["broken"]["out"] == "-enablerespec", o["broken"]["out"])
            check("负数种子仍认作值",
                  o["neg"]["before"]["seed"] == "-12345"
                  and o["neg"]["before"]["on"] is True, o["neg"]["before"])
            check("空参数串不出错", o["empty"]["out"] == "", o["empty"]["out"])
            check("没动种子时保持原样（不误删）",
                  o["keep"]["out"] == "-seed 123 -ns", o["keep"]["out"])
            check("关掉别的开关：种子值不受影响",
                  o["off"]["out"] == "-seed 123", o["off"]["out"])

    print("\n=== 1b. 种子收藏：套用后界面要能看到变化 ===")
    # 收藏本身写得进去，但「其它启动参数」框不刷新 → 玩家以为点了没用
    _ap = src.find("applySeed: function (input)")
    _ap_end = src.find("applySeedFav: function", _ap) if _ap > 0 else -1
    check("applySeed 写完会刷新「其它启动参数」框",
          _ap > 0 and "syncArgsBox" in src[_ap:_ap_end], _ap)
    check("存在 syncArgsBox 方法", "syncArgsBox: function" in src)
    check("选中收藏后有明确提示（toast）", "已应用种子" in src)
    check("没有收藏时下拉标为不可用并给说明",
          "还没有收藏：先在左边填种子值" in src)

    print("\n=== 2. 常用配置点进去要真的切过去 ===")
    _lc = src.find("loadConfig: async function")
    i_keep = src.find("} else if (keepPath) {", _lc)
    # 同一函数里有**两处** `if (inject && inject.path)`：前面那处负责把书签项
    # 插到列表首位，后面那处才是「优先级」分支。要取紧挨着 keepPath 的那个。
    i_inject = src.rfind("if (inject && inject.path) {", _lc, i_keep)
    check("loadConfig 里有「刚点的书签优先」分支", i_inject > 0)
    check("该分支排在 keepPath 之前", i_inject > 0 and i_keep > i_inject,
          "inject=%s keep=%s" % (i_inject, i_keep))
    # 「选注入项」= startIdx 初值就是 0，且 inject 分支体内不再改动它
    # （keepPath 分支才会改）。按整段代码判断，别依赖注释长度。
    _body = src[i_inject:i_keep] if (i_inject > 0 and i_keep > i_inject) else ""
    check("书签进入时直接选注入项（startIdx 保持 0）",
          "var startIdx = 0;" in src[_lc:_lc + 6000] and "startIdx =" not in _body,
          _body[:160])

    print("\n=== 3. 只读只该发生在「按行改进不去」的格式上 ===")
    _po = io.open(os.path.join(ROOT, "configview", "player_options.py"),
                  encoding="utf-8").read()
    check("JSON 配置在后端被标成只读", "readonly" in _po)
    check("TOML 的 list 类型可编辑（不是只读 span）", "data-opt-list=" in src)
    check("TOML 的表格走逐格编辑（cells 元信息）", "tableRow: function (o, path)" in src)

    print("\n共 %d 项：通过 %d，失败 %d" % (_ok + _fail, _ok, _fail))
finally:
    pass

sys.exit(0 if _fail == 0 else 1)
