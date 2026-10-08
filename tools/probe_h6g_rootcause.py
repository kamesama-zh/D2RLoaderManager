# -*- coding: utf-8 -*-
"""自查：`grp_name_tr_miss_orig` 变红的**真正**原因是什么。

team-lead 给的根因是「用户真实 `translate_cache.json` 里 `d2rloader` 有一条
译文 "中"」。本脚本**只读**地核对这一点，并复现沙盒段的真实调用序列。

结论先说：真实缓存是**空的**（0条），那条根因不成立。真正的原因是
**我的 H6g 改动**：沙盒段把 `translate_batch` 桩成 `lambda t: "中:" + t`，
而我新加的「段名按需翻译」会**主动调用**它 → `[d2rloader]` 被翻成
`中:d2rloader` → 断言 `=== "[d2rloader]"` 失配。

⚠️ 本脚本**不写**任何真实缓存（只读 + 临时目录）。
"""
import io
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from web import api                                       # noqa: E402

print("=== 1) 核对 team-lead 给的根因：真实缓存里有 d2rloader→中 吗 ===")
real = api.CACHE_PATH
print("   真实缓存路径 = %s" % real)
print("   存在 = %s" % os.path.isfile(real))
if os.path.isfile(real):
    d = json.load(io.open(real, encoding="utf-8"))
    print("   条数 = %d" % len(d))
    key_d2rl = api.state.translator.cache_key("baidu", "zh", "d2rloader")
    print("   d2rloader 的缓存值 = %r" % d.get(key_d2rl))
    print("   值为「中」的条数 = %d"
          % len([1 for v in d.values() if str(v).strip() == "中"]))
    if not d:
        print("   → ★真实缓存是空的，那条根因不成立（已复现不了）")

print()
print("=== 2) 复现沙盒段的真实序列（桩 + 我的 H6g 主动翻译）===")
TMP = tempfile.mkdtemp(prefix="cv_rootcause_")
api.DATA_DIR = os.path.join(TMP, "data")
api.SETTINGS_PATH = os.path.join(api.DATA_DIR, "settings.json")
api.state.translator.cache_path = os.path.join(TMP, "cache.json")   # 隔离
api.state.translator.cache = {}
api.state.settings = {**api.DEFAULT_SETTINGS, "game_dir": "",
                      "current_scope": "global",
                      "engine": "baidu", "target_lang": "zh"}
api.state.translator.settings = api.state.settings

# 沙盒 e2e_ui.py:908 用的那个桩
api.state.translator.translate_batch = lambda texts, **kw: {
    t: "中:" + t for t in texts}

from fastapi.testclient import TestClient                 # noqa: E402
client = TestClient(api.app, raise_server_exceptions=False)

G = os.path.join(TMP, "game", "d2rloader", "config")
os.makedirs(G, exist_ok=True)
CFG = os.path.join(G, "d2rloader.toml")
io.open(CFG, "w", encoding="utf-8", newline="").write(
    "# 沙盒 D2RLoader 全局设置\n[general]\nlanguage = \"zhCN\"\n\n"
    "[d2rloader]\nlaunch_arguments = \"\"\n")

# e2e_ui.py 预置的两条之一：general → 通用
api.state.translator.cache[
    api.state.translator.cache_key("baidu", "zh", "general")] = "通用"

r = client.post("/api/open", params={"path": CFG, "scope": "global"})
tab = r.json()
print("   open -> %s" % r.status_code)

td = client.get("/api/tab/%s" % tab["tab_id"]).json()
print("   首次 /api/tab 的 section_tr（H6g 还没跑）：")
for g in (td.get("data") or {}).get("groups") or []:
    print("      %-14s -> %r" % (g.get("section"), g.get("section_tr")))

print()
print("   → 现在模拟前端：打开配置时 H6g 会拿「未缓存的段名」去翻")
_to_tr = [api.state.translator.cache_key("baidu", "zh", "d2rloader")]
r2 = client.post("/api/files/translate-names", json={"names": ["d2rloader"]})
print("   /api/files/translate-names -> %s %s"
      % (r2.status_code, json.dumps(r2.json(), ensure_ascii=False)))

td2 = client.get("/api/tab/%s" % tab["tab_id"]).json()
print("   翻完后再取 section_tr：")
for g in (td2.get("data") or {}).get("groups") or []:
    print("      %-14s -> %r" % (g.get("section"), g.get("section_tr")))

g_miss = [g for g in (td2.get("data") or {}).get("groups") or []
          if g.get("section") == "[d2rloader]"]
shown = (g_miss[0].get("section_tr") if g_miss else "") or "[d2rloader]"
print()
print("   界面会显示 = %r" % shown)
print("   e2e 断言要求 = %r" % "[d2rloader]")
print("   ★断言 %s" % ("通过" if shown == "[d2rloader]" else "红（显示的不是原名）"))

shutil.rmtree(TMP, ignore_errors=True)
print()
print("结论：真实缓存为空（根因1 不成立）；")
print("      红字来自沙盒翻译桩 %s + 我的 H6g 段名按需翻译主动调用它。" % '"中:"+t')