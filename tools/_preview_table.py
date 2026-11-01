# -*- coding: utf-8 -*-
"""离屏预览：用**真 player.js 的表格函数**渲染真实配置，截图看效果。

只为做视觉核对（不进打包、不进单测链路）：
  1. 后端 build_view 拿真实配置的界面层数据 → 临时 json
  2. node 里抠出 tableRow/plainCell/pageCell/chipsCell 跑一遍 → HTML
  3. 拼进带 player.css 的空壳页，无头 Chrome 截图

用法：python tools/_preview_table.py [dep|org]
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

OUTDIR = r"F:\AI\wkbud\2026-10-31-20-31-50"

TARGETS = {
    "dep": dict(
        cfg=os.path.join(r"H:\gamess\Diablo3.3\d2rloader\config",
                         "ruffneckk-bulk-currency-deposit.toml"),
        decl="ruffneckk-bulk-currency-deposit.toml",
        out=os.path.join(OUTDIR, "实装-表格界面层.png"),
        title="一键存入材料 · 常用选项",
        winsz="980,420",
    ),
    "org": dict(
        cfg=os.path.join(r"H:\gamess\Diablo3.3\d2rloader\config",
                         "d2rl-auto-organize.json"),
        decl="d2rl-auto-organize.json",
        out=os.path.join(OUTDIR, "实装-分类对应的页.png"),
        title="自动整理背包 · 常用选项",
        winsz="980,800",
    ),
}

WHICH = sys.argv[1] if len(sys.argv) > 1 else "dep"
T = TARGETS[WHICH]
GAME = r"H:\gamess\Diablo3.3"

decl, _src, err = po.load_decl(T["decl"], ROOT)
assert decl is not None, err
view = po.build_view(io.open(T["cfg"], encoding="utf-8").read(), decl,
                     game_root=GAME, data_dir=ROOT)
ti = [o for g in view["groups"] for o in g["options"] if o["type"] == "table"][0]

js_src = io.open(os.path.join(ROOT, "web/static/js/player.js"), encoding="utf-8").read()
i = js_src.index("    tableRow: function")
j = js_src.index("    /** 打开「物品类型」选择面板")
body = js_src[i:j].rstrip().rstrip(",").strip()

tmp = tempfile.mkdtemp(prefix="preview_")
item_p = os.path.join(tmp, "item.json")
io.open(item_p, "w", encoding="utf-8").write(json.dumps(ti, ensure_ascii=False))

harness = """
var fs = require("fs");
function esc(s){ return String(s == null ? "" : s)
  .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
  .replace(/"/g, "&quot;").replace(/'/g, "&#39;"); }
var F = {
""" + body + """
};
var o = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
process.stdout.write(F.tableRow.call(F, o, process.argv[3]));
"""
hp = os.path.join(tmp, "render.js")
io.open(hp, "w", encoding="utf-8", newline="\n").write(harness)
display = T["cfg"].replace("\\", "/")
html_frag = subprocess.run(["node", hp, item_p, display], capture_output=True,
                           text=True, encoding="utf-8", check=True).stdout

css = io.open(os.path.join(ROOT, "web/static/css/player.css"), encoding="utf-8").read()
page = ("""<!doctype html><html><head><meta charset="utf-8"><style>""" + css + """
body { padding: 26px; background: #0D1117; }
.pd-card { background: var(--card); border: 1px solid var(--line);
  border-radius: var(--radius); }
.pd-card-body { padding: 14px 16px; }
.pd-card-title { font-size: 13px; font-weight: 600; color: var(--text);
  padding: 12px 16px 0; }
</style></head><body data-skin="focus">
<div class="pd-card"><div class="pd-card-title">""" + T["title"] + """</div>
<div class="pd-card-body">""" + html_frag + """</div></div></body></html>""")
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
    print("找不到 Chrome，跳过截图；HTML 在", pp)
    sys.exit(0)
prof = tempfile.mkdtemp(prefix="prevprof_")
subprocess.run([chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                "--user-data-dir=" + prof, "--window-size=" + T["winsz"],
                "--screenshot=" + T["out"], "file:///" + pp.replace("\\", "/")],
               capture_output=True, timeout=90)
print("截图:", T["out"], os.path.getsize(T["out"]) if os.path.isfile(T["out"]) else "失败")
