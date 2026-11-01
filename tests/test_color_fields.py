# -*- coding: utf-8 -*-
"""颜色类配置项的守卫（2026-11-01，d2rl-stash-quick-pages 按钮颜色）。

用户反馈：插件配置新增了 `[buttons.N] color`，界面里显示不出来也用不了。
根因有三层，这个测试各钉一条：

1. **类型判不出颜色**：auto_append 只按 vtype 映射（string → text），
   `"#RRGGBB"` 就成了十六进制文本框。现在值长得像颜色就给色盘。
2. **写回位数不对**：`hexToHash` 一律拼 `"FF"` → 6 位配置被写成 8 位，
   那个插件只认 `#RRGGBB`，等于白改。现在按原值位数写回。
3. **模板占位不是颜色**：`"#RRGGBB"` 里的 R/G 不是十六进制，以前会被当成
   灰块 + 「自定义」，看着像已经设过色。现在显示「未设置（用默认色）」+ 虚线空块。

另外钉住：`auto_append_target` 指向一个「只靠自动补行填充」的组时，
视图里要能建出这个组（[buttons.1..8] 才不会被塞回「常用」）。
"""
import io
import json
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from configview import player_options as po                    # noqa: E402

import configview.gameproc as _gp                              # noqa: E402
_gp.is_game_running = lambda *a, **k: False
_gp.list_game_processes = lambda *a, **k: []
_gp.assert_not_running = lambda *a, **k: True
_gp.which_game_process = lambda *a, **k: ""

_ok = _fail = 0


def check(name, cond, extra=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print("  PASS " + name)
    else:
        _fail += 1
        print("  FAIL " + name + (("  | " + str(extra)[:200]) if extra else ""))


CFG = '''[stash-quick-pages]
enabled = true

[buttons.1]
label = "1"
page = 1
color = "#RRGGBB"

[buttons.2]
label = "2"
page = 2
color = "#FF8800"
'''

DECL = {
    "version": 1,
    "target": "zz-color.toml",
    "title": "颜色测试",
    "auto_append": True,
    "auto_append_target": "buttons",
    "groups": [
        {"id": "common", "name": "常用", "options": [
            {"key": "stash-quick-pages.enabled", "label": "是否开启", "type": "bool"},
        ]},
        {"id": "buttons", "name": "每个按钮", "options": []},
    ],
    "label_map": {
        "buttons.*.label": "第 {*} 个按钮 · 文字",
        "buttons.*.page": "第 {*} 个按钮 · 跳到第几页",
        "buttons.*.color": "第 {*} 个按钮 · 文字颜色",
    },
}


def main():
    print("=== 1. 声明校验：目标组允许没有自己的选项，别的空组仍报错 ===")
    errs = po.validate_decl(DECL)
    check("auto_append_target 指到的空组可以过校验", not errs, errs)
    bad = json.loads(json.dumps(DECL))
    bad["auto_append_target"] = "common"
    errs2 = po.validate_decl(bad)
    check("不是目标组的空组仍然报错",
          any("缺少 options" in e for e in errs2), errs2)

    print("\n=== 2. 视图：按钮行单独成组 + 颜色判成色盘 + 中文标签 ===")
    view = po.build_view(CFG, DECL, game_root=r"C:\__none__", data_dir=ROOT)
    names = [g["name"] for g in view["groups"]]
    check("布局项在「常用」、按钮项在「每个按钮」",
          names[:2] == ["常用", "每个按钮"], names)
    btn = [o for g in view["groups"] if g["name"] == "每个按钮" for o in g["options"]]
    check("按钮项正好 6 条（2 个按钮 × 3 项）", len(btn) == 6,
          [o["key"] for o in btn])
    colors = [o for o in btn if o["key"].endswith(".color")]
    check("color 判成 color 类型（给色盘，不是文本框）",
          len(colors) == 2 and all(o["type"] == "color" for o in colors),
          [(o["key"], o["type"]) for o in colors])
    check("标签是中文且带按钮序号",
          all(re.match(r"^第 \d 个按钮 · 文字颜色$", o["label"]) for o in colors),
          [o["label"] for o in colors])
    pages = [o for o in btn if o["key"].endswith(".page")]
    check("页号仍是 number（不会因为值是数字被误判）",
          all(o["type"] == "number" for o in pages), [o["type"] for o in pages])
    check("真颜色值原样保留（#FF8800）",
          any(o["value"] == "#FF8800" for o in colors), [o["value"] for o in colors])

    print("\n=== 3. 颜色判定：占位算「颜色槽」，但前端要说它未设置 ===")
    check("模板占位 #RRGGBB 也判成颜色槽", po._COLORISH_RE.match("#RRGGBB") is not None)
    check("8 位半透明也算颜色槽", po._COLORISH_RE.match("#FF00007F") is not None)
    check("普通字符串不会被误判", po._COLORISH_RE.match("hello") is None and
          po._COLORISH_RE.match("#12345") is None)

    print("\n=== 4. 前端：写回位数 / 未设置显示（用真源码跑）===")
    js = io.open(os.path.join(ROOT, "web", "static", "js", "player.js"),
                 encoding="utf-8").read()
    check("hexToHash 按原值位数写回（6 位→6、8 位→8、占位→8 但不透明）",
          '/^#[0-9a-fA-F]{8}$/.test(t)) return hex.toUpperCase() + t.slice(7).toUpperCase();' in js
          and '/^#[0-9A-Za-z]{6}[0-9A-Za-z]{2}$/.test(t)) return hex.toUpperCase() + "FF";' in js,
          "")
    check("colorInfo 对占位返回「未设置」", 'name: "未设置（用默认色）"' in js, "")
    check("未设置时画虚线空块", 'class="chip empty"' in js and
          ".pd-colorpick .chip.empty" in io.open(
              os.path.join(ROOT, "web", "static", "css", "player.css"),
              encoding="utf-8").read(), "")

    start = js.index("    hexToHash: function")
    end = js.index("    // ---- inline 事件处理器（选项行）----")
    body = js[start:end].rstrip().rstrip(",")
    harness = "var PD = {\n" + body + "\n};\n" + R"""
const cases = [
  ["#C8C8BE", "#RRGGBB",   "#C8C8BE"],   // 6 位配置 → 写 6 位
  ["#FF0000", "#FF00007F", "#FF00007F"],  // 8 位配置 → 保留原 alpha
  ["#00FF00", "#RRGGBBAA", "#00FF00FF"],  // 8 位占位 → 8 位，透明度给不透明
  ["#123456", "#RRGGBB",   "#123456"],    // 占位 6 位 → 写 6 位
];
let bad = 0;
for (const [hex, raw, want] of cases) {
  const got = PD.hexToHash(hex, raw);
  const ok = got === want;
  if (!ok) bad++;
  console.log((ok ? "PASS  " : "FAIL  ") + raw + " + " + hex + " → " + got +
              (ok ? "" : "（期望 " + want + "）"));
}
console.log("共 " + cases.length + " 项：" + (cases.length - bad) + " 通过");
process.exit(bad ? 1 : 0);
"""
    fd, tmp = tempfile.mkstemp(suffix=".mjs", prefix="hex_hash_")
    os.close(fd)
    try:
        io.open(tmp, "w", encoding="utf-8").write(harness)
        r = subprocess.run(["node", tmp], capture_output=True, text=True)
        out = r.stdout or ""
        check("hexToHash 四种位数组合都对（node 跑真源码）", r.returncode == 0,
              out.strip().splitlines()[-2:] if out else r.stderr[-300:])
        for line in out.strip().splitlines():
            print("      " + line)
    finally:
        os.remove(tmp)

    print("\n=== 5. 真声明：仓库快捷页的按钮颜色都在 ===")
    decl, _src, err = po.load_decl("d2rl-stash-quick-pages.toml", ROOT)
    check("声明能加载", decl is not None and not err, err)
    if decl:
        check("auto_append 落到 buttons 组", decl.get("auto_append_target") == "buttons",
              decl.get("auto_append_target"))
        lm = decl.get("label_map") or {}
        check("label_map 有 buttons.*.color 的中文名",
              "buttons.*.color" in lm and "颜色" in lm["buttons.*.color"], lm)

    print("\n共 %d 项：通过 %d，失败 %d" % (_ok + _fail, _ok, _fail))
    return 0 if _fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
