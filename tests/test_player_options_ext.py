# -*- coding: utf-8 -*-
"""玩家选项声明扩展（2026-11-01）：动态兜底 / 数组表 / 表格加一条。

这一组测的都是「插件升级后界面要自动兼容」所依赖的机制，
所以断言集中在**结构**而不是某份具体配置的内容。
"""
import os
import sys
import tempfile
import tomllib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configview import player_options as po  # noqa: E402

_ok = _fail = 0


def check(name, cond, extra=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print("  PASS", name)
    else:
        _fail += 1
        print("  FAIL", name, ("→ " + str(extra)[:200]) if extra else "")


def decl_of(target, options, **kw):
    d = {"version": 1, "target": target, "title": "测试插件",
         "groups": [{"id": "common", "name": "常用", "options": options}]}
    d.update(kw)
    return d


print("\n=== 1. auto_append：未声明的键自动出现 ===")
text = """[general]
enabled = true
speed = 12
new_thing = "abc"

[extra]
deep = 1.5
"""
d = decl_of("t.toml", [{"key": "general.enabled", "label": "是否开启", "type": "bool"}],
            auto_append=True)
v = po.build_view(text, d)
opts = v["groups"][0]["options"]
keys = [o["key"] for o in opts]
check("声明项在前", keys[0] == "general.enabled", keys)
check("未声明键被追加（general.speed）", "general.speed" in keys, keys)
check("未声明键被追加（general.new_thing）", "general.new_thing" in keys, keys)
check("跨 section 的键也被追加（extra.deep）", "extra.deep" in keys, keys)
check("自动项标了 label_source=auto",
      all(o.get("label_source") == "auto" for o in opts[1:]), opts[1:])
check("类型按运行期推断（number）",
      [o for o in opts if o["key"] == "general.speed"][0]["type"] == "number")
check("类型按运行期推断（text）",
      [o for o in opts if o["key"] == "general.new_thing"][0]["type"] == "text")

print("\n=== 2. auto_append 关闭时不追加 ===")
d2 = decl_of("t.toml", [{"key": "general.enabled", "label": "是否开启", "type": "bool"}])
v2 = po.build_view(text, d2)
check("只渲染声明过的键", len(v2["groups"][0]["options"]) == 1,
      len(v2["groups"][0]["options"]))

print("\n=== 3. label_map 通配 + 序号占位 ===")
d3 = decl_of("t.toml", [{"key": "general.enabled", "label": "是否开启", "type": "bool"}],
             auto_append=True,
             label_map={"buttons.*.page": "第 {*} 个按钮跳到第几页"})
t3 = "[general]\nenabled = true\n\n[buttons.1]\npage = 1\n\n[buttons.2]\npage = 2\n"
v3 = po.build_view(t3, d3)
names = {o["key"]: o["label"] for o in v3["groups"][0]["options"]}
check("通配命中并填了序号", names.get("buttons.1.page") == "第 1 个按钮跳到第几页", names)
check("第二条也带自己的序号", names.get("buttons.2.page") == "第 2 个按钮跳到第几页", names)

print("\n=== 4. 数组表 → table 类型 ===")
t4 = """[top]
a = 1

[[rules]]
page = "1-2"
codes = ["x", "y"]

[[rules]]
page = "3-4"
patterns = ["##[a-k]"]
"""
d4 = decl_of("t4.toml", [{"key": "rules", "label": "规则", "type": "table"}])
v4 = po.build_view(t4, d4)
item = [o for o in v4["groups"][0]["options"] if o["key"] == "rules"][0]
check("识别为 table", item["type"] == "table", item["type"])
check("条数正确", item["rowcount"] == 2, item["rowcount"])
check("第一行字段（值已去掉引号）", item["rows"][0].get("page") == "1-2", item["rows"][0])
check("第二行用 patterns 也收进来", "patterns" in item["rows"][1], item["rows"][1])
check("表格标只读（格子不在行级控件里改）", item.get("readonly") is True)

print("\n=== 5. 表内字段不再被当成独立选项 ===")
d5 = decl_of("t4.toml", [{"key": "top.a", "label": "甲", "type": "number"}],
             auto_append=True)
v5 = po.build_view(t4, d5)
keys5 = [o["key"] for o in v5["groups"][0]["options"]]
check("不出现 [rules].page 这种噪音",
      not any(k.startswith("[") for k in keys5), keys5)

print("\n=== 6. 顶层裸键优先 ===")
t6 = """enabled = true

[diagnostics]
enabled = false
"""
d6 = decl_of("t6.toml", [{"key": "enabled", "label": "是否开启", "type": "bool"},
                         {"key": "diagnostics.enabled", "label": "诊断", "type": "bool"}])
v6 = po.build_view(t6, d6)
o6 = {o["key"]: o for o in v6["groups"][0]["options"]}
check("裸 enabled 命中顶层而不是歧义未命中",
      o6["enabled"]["present"] and str(o6["enabled"]["value"]).lower() == "true",
      o6["enabled"])
check("全名 diagnostics.enabled 仍能命中",
      o6["diagnostics.enabled"]["present"] and
      str(o6["diagnostics.enabled"]["value"]).lower() == "false",
      o6["diagnostics.enabled"])

print("\n=== 7. append_table_row：加一条且不破坏原文 ===")
before = tomllib.loads(t4)
new_text, err = po.append_table_row(t4, "rules")
check("无错误", err is None, err)
if new_text:
    after = tomllib.loads(new_text)
    check("条数 +1", len(after["rules"]) == len(before["rules"]) + 1,
          "%d → %d" % (len(before["rules"]), len(after["rules"])))
    check("原有内容一字未改（前缀一致）",
          new_text.startswith('[top]\na = 1'), new_text[:30])
    check("原有段落全部保留", after["top"] == before["top"], after.get("top"))
    check("新块抄的是最后一条的字段",
          set(after["rules"][-1].keys()) == set(before["rules"][-1].keys()),
          after["rules"][-1])

print("\n=== 8. append_table_row：异常输入 ===")
_, e1 = po.append_table_row(t4, "no_such_table")
check("表不存在 → 报错而不是瞎加", e1 is not None, e1)
_, e2 = po.append_table_row(t4, "../evil")
check("非法表名被拒", e2 is not None, e2)

print("\n=== 9. append_table_row：插在表中间也不毁后续段 ===")
t9 = """[[rules]]
page = "1"

[tail]
keep = 1
"""
new9, err9 = po.append_table_row(t9, "rules")
check("无错误", err9 is None, err9)
if new9:
    a9 = tomllib.loads(new9)
    check("rules +1", len(a9["rules"]) == 2, a9.get("rules"))
    check("后面的 [tail] 还在且值不变", a9.get("tail") == {"keep": 1}, a9.get("tail"))

print("\n=== 10. 表格带单元格元信息（逐格编辑用）===")
item10 = [o for o in po.build_view(t4, d4)["groups"][0]["options"] if o["key"] == "rules"][0]
cells = item10.get("cells") or []
check("cells 与 rows 对齐", len(cells) == len(item10["rows"]),
      (len(cells), len(item10["rows"])))
check("每格带原始 token / 行号 / 类型",
      all({"k", "raw", "t", "i"} <= set(c) for c in cells[0]), cells[0])
check("字符串格子带引号", cells[0][0]["raw"] == '"1-2"', cells[0][0])
check("行号是真实行索引", isinstance(cells[0][0]["i"], int), cells[0][0]["i"])

print("\n=== 11. 编号子表加一条（[buttons.N]）===")
t11 = """[top]
a = 1

[buttons.1]
label = "1"
page = 1

[buttons.2]
label = "2"
page = 2
"""
new11, err11 = po.append_row(t11, "buttons")
check("无错误", err11 is None, err11)
if new11:
    a11 = tomllib.loads(new11)
    check("按钮数 +1", len(a11["buttons"]) == 3, a11.get("buttons"))
    check("新按钮序号自动跟上", a11["buttons"]["3"]["page"] == 3, a11["buttons"].get("3"))
    check("新按钮文字也带序号", a11["buttons"]["3"]["label"] == "3", a11["buttons"].get("3"))
    check("原有按钮不变", a11["buttons"]["1"] == {"label": "1", "page": 1},
          a11["buttons"]["1"])

print("\n=== 12. append_row 自动识别两种结构 ===")
_a, _e = po.append_row(t4, "rules")
check("数组表走 [[rules]]", _a is not None and _e is None, _e)
_b, _e2 = po.append_row(t11, "buttons")
check("编号子表走 [buttons.N]", _b is not None and _e2 is None, _e2)
_c, _e3 = po.append_row(t4, "nothing_here")
check("都不匹配 → 报错", _c is None and _e3, _e3)

print("\n=== 13. 子表加行：值不等于序号时保持原样 ===")
t13 = """[buttons.1]
label = "首页"
page = 1
code = "abc"
"""
new13, _ = po.append_row(t13, "buttons")
a13 = tomllib.loads(new13)
check("label 不因序号被改（首页 ≠ 1）", a13["buttons"]["2"]["label"] == "首页",
      a13["buttons"]["2"])
check("page 等于旧序号 → 变 2", a13["buttons"]["2"]["page"] == 2, a13["buttons"]["2"])
check("其他字段原样复制", a13["buttons"]["2"]["code"] == "abc", a13["buttons"]["2"])

print("\n=== 14. 声明可透传 subtable_add ===")
d14 = decl_of("t11.toml", [{"key": "top.a", "label": "甲", "type": "number"}],
              subtable_add=[{"prefix": "buttons", "label": "加按钮"}])
v14 = po.build_view(t11, d14)
check("subtable_add 出现在视图里",
      v14.get("subtable_add") and v14["subtable_add"][0]["prefix"] == "buttons",
      v14.get("subtable_add"))

print("\n共 %d 项：通过 %d，失败 %d" % (_ok + _fail, _ok, _fail))
sys.exit(0 if _fail == 0 else 1)
