# -*- coding: utf-8 -*-
"""地图标记（MapSense）配置页的守卫：汉化完整性 + 几处显示/写入口径。

起因（2026-11-01 用户反馈）：这一页 106 个选项里有 70 个走 auto_append，
label 直接是英文键名（`shape（monsters.minion）`、`thickness`），
下拉里显示的是 `player_cross` / `high_contrast` 这种原始值，
多行数组还漏出 `{ level id` 这种假选项。

这个测试锁三件事：
  1. 真实配置的每个键都有中文名（新增键漏了中文会在这里红）
  2. 下拉的选项值与文件里的取值对得上（选了存不进去就是假的）
  3. 几个写盘口径不再回退：小数按原位数写、颜色保留透明度

★ 这个文件要读 H 盘的真实配置（README 里写明测试依赖本机游戏目录）；
  没有那份文件时用内置样例跑，保证 CI/别的机器不整片红。
"""
import io
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from configview import player_options as po                    # noqa: E402

# ★ 这些用例会走 build_view（只读），但仍显式旁路「游戏运行中」的闸门：
#   这台机器上游戏常常开着，别让守卫因为环境变色。
import configview.gameproc as _gp                              # noqa: E402
_gp.is_game_running = lambda *a, **k: False
_gp.list_game_processes = lambda *a, **k: []
_gp.assert_not_running = lambda *a, **k: True
_gp.which_game_process = lambda *a, **k: ""

DECL = "ruffneckk-mapsense.toml.json"
REAL_CFG = os.path.join(r"H:\gamess\Diablo3.3\d2rloader\config",
                        "ruffneckk-mapsense.toml")

SAMPLE = '''# RuffnecKk MapSense configuration.
schema_version = 21

[general]
enabled = true
reveal_map = true

[monsters]
enabled = true

[monsters.normal]
shape = "dot"
color = "#FE9494FF"
size = 6.00

[monsters.minion]
shape = "player_cross"
color = "#F0D572FF"
size = 11.00
thickness = 2.00

[immunities]
enabled = true
style = "split_halo"
indicator_size = 14.00

[missiles]
enabled = true

[missiles.fire]
color = "#FF00007F"
size = 7.00

[navigation.custom_levels]
enabled = false
line_mode = "direct"
color = "#C75CFFFF"
targets = [
  { level_id = 12 },
  { level_name = "Mausoleum" },
]

[menu]
visible = false
theme = "high_contrast"
interface_scale = "automatic"
'''

_ok = _fail = 0


def check(name, cond, extra=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print("  PASS " + name)
    else:
        _fail += 1
        print("  FAIL " + name + (("  | " + str(extra)[:200]) if extra else ""))


def main():
    print("=== 1. 声明整体 ===")
    decl, src, err = po.load_decl(DECL, ROOT)
    check("声明能加载", decl is not None and not err, err)
    if decl is None:
        return 1
    check("目标文件正确", decl.get("target") == "ruffneckk-mapsense.toml", decl.get("target"))
    check("标题是中文", bool(re.search(r"[\u4e00-\u9fa5]", decl.get("title", ""))),
          decl.get("title"))
    groups = decl.get("groups") or []
    check("分了多组（不再是一坨 106 项）", len(groups) >= 6, len(groups))
    check("有整组高级（游戏内面板 / 诊断 等在「更多选项」里）",
          sum(1 for g in groups if g.get("advanced")) >= 2,
          [g.get("id") for g in groups if g.get("advanced")])

    print("\n=== 2. 真实配置：每个键都有中文名（用户报的核心问题）===")
    real = os.path.isfile(REAL_CFG)
    txt = io.open(REAL_CFG, encoding="utf-8").read() if real else SAMPLE
    print("  来源：%s" % ("H 盘真实配置" if real else "内置样例（没找到真实配置）"))
    view = po.build_view(txt, decl, game_root=r"H:\gamess\Diablo3.3",
                         data_dir=ROOT)
    opts = [o for g in view["groups"] for o in g["options"]]
    auto = [o for o in opts if o.get("label_source") == "auto"]
    check("没有走自动补的英文键名", not auto,
          " / ".join("%s=%s" % (o["key"], o["label"]) for o in auto[:6]))
    bad = [o for o in opts if not re.search(r"[\u4e00-\u9fa5]", o.get("label") or "")]
    check("每行标签都含中文", not bad, " / ".join(o["key"] for o in bad[:6]))
    brace = [o for o in opts if "{" in o["key"] or "{" in (o.get("label") or "")]
    check("没有「{ level id」这种假选项", not brace, [o["key"] for o in brace][:5])
    check("标签里没有「键名（section.key）」的括号后缀",
          not [o for o in opts if re.search(r"（[a-z_.]+\.[a-z_.]+）", o.get("label") or "")],
          [o["label"] for o in opts if "（" in (o.get("label") or "")]
          and [o for o in opts if "." in (o.get("label") or "")][:3])
    miss = [o for o in opts if not o.get("present")]
    check("声明的键在文件里全都能找到", not miss, [o["key"] for o in miss][:6])

    print("\n=== 3. 下拉 / 颜色 / 小数的类型判对了 ===")
    sels = [o for o in opts if o["type"] == "select"]
    check("下拉项存在（形状、样式、画法、主题）", len(sels) >= 8, len(sels))
    mism = []
    for o in sels:
        vals = [str(c["value"]) for c in o.get("choices") or []]
        if str(o.get("value")) not in vals:
            mism.append((o["key"], o.get("value")))
    check("每个下拉的当前值都在选项里（选不中就说明选项表是错的）",
          not mism, mism[:5])
    check("下拉文案都不长（170px 宽放得下，不出现半截字）",
          all(len(c["label"]) <= 12 for o in sels for c in o.get("choices") or []),
          [c["label"] for o in sels for c in o.get("choices") or []
           if len(c["label"]) > 12][:5])
    theme = [o for o in sels if o["key"] == "menu.theme"]
    if theme and real:
        check("主题是插件真认的 10 套（以前只有 3 个且其中两个插件不认）",
              len(theme[0]["choices"]) == 10,
              [c["value"] for c in theme[0]["choices"]])
    colors = [o for o in opts if str(o.get("value", "")).startswith("#")]
    check("所有 #RRGGBB(AA) 的颜色都判成色盘（不是让玩家看十六进制）",
          all(o["type"] == "color" for o in colors),
          [o["key"] for o in colors if o["type"] != "color"][:6])
    nums = [o for o in opts if o["type"] == "number"]
    check("数字项有上下限（越界当场拦，不写坏文件）",
          all(o.get("min") is not None and o.get("max") is not None for o in nums),
          [o["key"] for o in nums if o.get("min") is None][:6])

    print("\n=== 4. 多行数组不再漏出假键 ===")
    from configview import config_model
    lines, _m = config_model.parse(SAMPLE)
    flat = po._flatten_lines(lines)
    keys = [(s + "." + k) if s else k for (s, k) in flat]
    check("行内表 { level_id } 不算独立键",
          not [k for k in keys if "{" in k], [k for k in keys if "{" in k][:5])
    check("targets 本身还在（后续可能要判它有没有内容）",
          any(k.endswith("custom_levels.targets") for k in keys), keys[-6:])

    print("\n=== 5. 前端口径（静态守卫）===")
    js = io.open(os.path.join(ROOT, "web", "static", "js", "player.js"),
                 encoding="utf-8").read()
    check("小数按原位数写回（numDecimals + data-decimals）",
          "numDecimals: function" in js and 'data-decimals="' in js and
          "n.toFixed(dec)" in js, "")
    check("写回后输入框同步显示规范化后的值", "el.value = v;" in js, "")
    check("颜色写回保留原透明度（hexToHash 接收 raw）",
          "hexToHash: function (hex, raw)" in js and
          "self.hexToHash(hex, btn.dataset.raw)" in js, "")
    check("全透明颜色说人话（透明（不显示））", 'name: "透明（不显示）"' in js, "")
    check("逐项 advanced 会被挪进「更多选项」",
          "o.advanced ? moved : keep" in js and "g.name + \" · 高级\"" in js, "")
    # 2026-11-01 改成条件表达式：真颜色给「当前 #RRGGBB · 透明度 xx」，
    # 模板占位给「还没设置颜色（配置里是占位 …）」
    check("颜色按钮 title 带真实色值（自定义色也能认出来）",
          '"当前 " + info.hex' in js and "还没设置颜色" in js, "")

    print("\n=== 6. 顶栏窄窗口不折成竖排（CSS）===")
    css = io.open(os.path.join(ROOT, "web", "static", "css", "player.css"),
                  encoding="utf-8").read()
    check("顶栏按钮 nowrap + 不收缩",
          ".pd-top-actions .pd-btn { white-space: nowrap; flex: 0 0 auto; }" in css, "")
    check("顶栏允许换行（挤不下时整条换行，不压扁文字）",
          re.search(r"\.pd-top \{[^}]*flex-wrap: wrap;", css, re.S) is not None, "")
    check("模组标签不折行", re.search(r"\.pd-modname \{[^}]*white-space: nowrap;",
                                   css, re.S) is not None, "")

    print("\n共 %d 项：通过 %d，失败 %d" % (_ok + _fail, _ok, _fail))
    return 0 if _fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
