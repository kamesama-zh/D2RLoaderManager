# -*- coding: utf-8 -*-
"""需求 4 重做 —— 撤回剩余三处（CSS / _e2e.html / MUST 表）。

上一轮 plugins.js 已撤回成功；这里接着撤 CSS、E2E 断言与 MUST 表。
⚠️ 上一版 CSS 定位失败的原因：「未归类区块」那段写在「插件页内嵌面板」
**之前**（追加顺序决定的），所以 end 标记落在 start 前面。
正确做法：以 start 标记为锚，往后找**下一个** `/* =====`。
"""
import io
import re

# ============================ CSS ============================
P = "web/static/css/style.css"
s = io.open(P, encoding="utf-8").read()
start = s.find("/* ===== 插件页内嵌「配置文件」面板")
assert start > 0, "CSS start 定位失败"
nxt = s.find("/* =====", start + 10)
assert nxt > start, "CSS 段尾定位失败"
s = s[:start] + s[nxt:]
assert ".cfg-panel" not in s and ".cfg-name" not in s, "CSS 撤回不干净"
io.open(P, "w", encoding="utf-8", newline="").write(s)
print("style.css 已撤回（删掉 %d 字符）" % (nxt - start))

# ============================ _e2e.html ============================
P = "web/static/_e2e.html"
s = io.open(P, encoding="utf-8").read()
i = s.find("    // ---- 需求 4（2026-10-11）：插件页内嵌配置面板 + 库页未归类区块 ----")
j = s.find("    // ---- H7：亮/暗主题切换 + 重载保持", i)
assert 0 < i < j, "E2E 段落定位失败"
s = s[:i] + s[j:]
assert "c4_cfg" not in s, "E2E 撤回不干净"
io.open(P, "w", encoding="utf-8", newline="").write(s)
print("_e2e.html 已撤回")

# ============================ MUST 表 ============================
P = "tests/e2e_ui.py"
s = io.open(P, encoding="utf-8").read()
for k in ("c4_cfg_toggle_exists", "c4_cfg_panel_open", "c4_cfg_items_gt0",
          "c4_cfg_click_opens", "c4_cfg_panel_collapse",
          "c4_unc_box_exists", "c4_unc_hidden_when_empty"):
    s = re.sub(r'^ *"%s":.*\n' % k, "", s, flags=re.M)
s = re.sub(r'^ *# ---- 需求 4：插件页内嵌配置面板.*\n', "", s, flags=re.M)
assert "c4_cfg" not in s and "c4_unc" not in s, "MUST 表撤回不干净"
io.open(P, "w", encoding="utf-8", newline="").write(s)
print("e2e_ui.py MUST 表已撤回")
