# -*- coding: utf-8 -*-
"""离屏预览：用**真 player.js 的 optionRow** 渲染 mapsense 配置页，截图看布局。

只为视觉核对（不进打包、不进单测）：
  1. 后端 build_view 拿真实配置的界面层数据
  2. node 里抠出 optionRow / colorInfo / numDecimals / PD_PALETTE 跑一遍
  3. 拼成与 renderConfigView 相同的 DOM 结构，套真 player.css，无头 Chrome 截图

用法：python tools/_preview_mapsense.py [out.png] [宽,高]
"""
import io
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from configview import player_options as po      # noqa: E402

CFG = os.path.join(r"H:\gamess\Diablo3.3\d2rloader\config",
                   "ruffneckk-mapsense.toml")
GAME = r"H:\gamess\Diablo3.3"
OUT = sys.argv[1] if len(sys.argv) > 1 else \
    r"F:\AI\wkbud\2026-10-31-20-31-50\实装-地图标记配置页.png"
WINSZ = sys.argv[2] if len(sys.argv) > 2 else "1000,1200"
# part=adv 时只渲染「更多选项（高级）」那一段（页面太长，分两张看）
PART = sys.argv[3] if len(sys.argv) > 3 else "all"
# 第 4 个参数 = 向上偏移多少像素（长页面分段截图用）
OFF = int(sys.argv[4]) if len(sys.argv) > 4 else 0

decl, _src, err = po.load_decl("ruffneckk-mapsense.toml.json", ROOT)
assert decl is not None, err
view = po.build_view(io.open(CFG, encoding="utf-8").read(), decl,
                     game_root=GAME, data_dir=ROOT)

js_src = io.open(os.path.join(ROOT, "web/static/js/player.js"), encoding="utf-8").read()


def cut(start_mark, end_mark):
    """抠出一段函数体源码；末尾的注释/逗号要削掉（否则拼进对象字面量会语法错）。"""
    i = js_src.index(start_mark)
    j = js_src.index(end_mark, i)
    lines = js_src[i:j].rstrip().splitlines()
    while lines and (lines[-1].strip().startswith(("//", "/*", "*"))
                     or not lines[-1].strip()):
        lines.pop()
    return "\n".join(lines).rstrip().rstrip(",").strip()


pal = js_src[js_src.index("var PD_PALETTE = ["):]
pal = pal[:pal.index("];") + 2]

body = cut("    optionRow: function", "    /** 规则表加一条")
color = cut("    colorInfo: function", "    openColor: function")
decs = cut("    numDecimals: function", "    // ==================== 模组页")

tmp = tempfile.mkdtemp(prefix="prevmaps_")
vp = os.path.join(tmp, "view.json")
io.open(vp, "w", encoding="utf-8").write(json.dumps(view, ensure_ascii=False))

harness = """
var fs = require("fs");
function esc(s){ return String(s == null ? "" : s)
  .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
  .replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
""" + pal + """
var F = {
""" + body + """,
""" + color + """,
""" + decs + """
};
F.tableRow = function () { return ""; };
var v = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
var path = process.argv[3];
var out = [];
v.groups.forEach(function (g) {
  if (g.advanced) return;
  var keep = g.options.filter(function (o) { return !o.advanced; });
  if (!keep.length) return;
  out.push('<div class="pd-sub">' + esc(g.name) + '</div>');
  keep.forEach(function (o) { out.push(F.optionRow.call(F, o, false, path)); });
});
var adv = [];
v.groups.forEach(function (g) {
  var moved = g.advanced ? g.options
            : g.options.filter(function (o) { return o.advanced; });
  if (!moved.length) return;
  var nm = g.advanced ? g.name : (g.name + " · 高级");
  adv.push('<div class="pd-grp"><b>' + esc(nm) + '</b><span class="cnt">' +
           moved.length + ' 项</span><span class="go">›</span></div>' +
           '<div class="pd-grp-inner">' +
           moved.map(function (o) { return F.optionRow.call(F, o, true, path); })
                .join("") + '</div>');
});
process.stdout.write(JSON.stringify({main: out.join(""), adv: adv.join("")}));
"""
hp = os.path.join(tmp, "render.js")
io.open(hp, "w", encoding="utf-8", newline="\n").write(harness)
frag = json.loads(subprocess.run(["node", hp, vp, CFG.replace("\\", "/")],
                                 capture_output=True, text=True,
                                 encoding="utf-8", check=True).stdout)

css = io.open(os.path.join(ROOT, "web/static/css/player.css"), encoding="utf-8").read()
page = ("""<!doctype html><html><head><meta charset="utf-8"><style>""" + css + """
body { padding: 22px; background: #0D1117; margin-top: -""" + str(OFF) + """px; }
.pd-card { background: var(--card); border: 1px solid var(--line);
  border-radius: var(--radius); }
.pd-card-head { padding: 12px 16px 10px; border-bottom: 1px solid var(--line); }
.pd-card-body { padding: 6px 16px 12px; }
.pd-collapse { margin-top: 14px; }
.pd-grp-inner { display: none; }
.pd-collapse.open .pd-grp-inner { display: block; }
</style></head><body data-skin="focus">
<div class="pd-card"><div class="pd-card-head">
  <div class="pd-card-title">地图标记与开图（MapSense） · 常用选项</div>
  <div class="pd-card-desc">这些是经过挑选、对玩家有用的选项；改完立即保存</div>
</div><div class="pd-card-body">""" + ("" if PART == "adv" else frag["main"]) + """</div></div>
<div class="pd-collapse open"><button class="pd-collapse-btn">更多选项（高级）</button>
<div class="pd-collapse-body">""" + frag["adv"] + """</div></div>
</body></html>""")
pp = os.path.join(tmp, "preview.html")
io.open(pp, "w", encoding="utf-8", newline="\n").write(page)

chrome = None
for c in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
          r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
          r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"):
    if os.path.isfile(c):
        chrome = c
        break
if not chrome:
    print("找不到 Chrome；HTML 在", pp)
    sys.exit(0)
prof = tempfile.mkdtemp(prefix="prevprof_")
subprocess.run([chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                "--user-data-dir=" + prof, "--window-size=" + WINSZ,
                "--screenshot=" + OUT, "file:///" + pp.replace("\\", "/")],
               capture_output=True, timeout=90)
print("截图:", OUT, os.path.getsize(OUT) if os.path.isfile(OUT) else "失败")
