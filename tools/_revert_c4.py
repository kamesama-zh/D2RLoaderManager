# -*- coding: utf-8 -*-
"""需求 4 重做 —— 第一步：撤掉「做错位置」的实现。

2026-10-11 复盘：原文说的是「配置编辑侧边栏 + 插件管理侧边栏合并为统一入口」，
而插件管理页**本来就没有侧边栏**（它是工具条 + 通栏列表）——
真正该合并的是**配置编辑页那一侧**。
我上一版把配置清单做成插件页里的折叠面板，宿主搞反了，
而且点击仍要跨页跳转，层级反而多了一层。

所以这里把 plugins.js 里的 cfg-panel、工具条开关、相关 CSS 与 E2E 断言
一并撤掉，改到 editor.js 里按原文重做。
"""
import io
import re

# ---------------- plugins.js ----------------
P = "web/static/js/plugins.js"
s = io.open(P, encoding="utf-8").read()

# ① 工具条上那个开关按钮
m = re.search(r'\n *<!-- ★ 2026-10-11（需求 4「侧边栏合并」）.*?'
              r'<button class="btn" id="btn-toggle-configs"[^>]*>[^<]*</button>',
              s, re.S)
assert m, "工具条开关定位失败"
s = s[:m.start()] + s[m.end():]

# ② 面板容器
a = '        <div class="cfg-panel" id="cfg-panel" hidden></div>\n'
assert a in s, "面板容器定位失败"
s = s.replace(a, "", 1)

# ③ 三个方法 + 绑定
start = s.find("  /**\n   * 配置文件面板（2026-10-11，需求 4）。")
end = s.find("  bindEvents() {")
assert 0 < start < end, "面板逻辑定位失败"
s = s[:start] + s[end:]

b = '''    document.getElementById("btn-toggle-configs")
      ?.addEventListener("click", () => this.toggleConfigPanel());'''
assert b in s, "开关绑定定位失败"
s = s.replace(b, "", 1)

io.open(P, "w", encoding="utf-8", newline="").write(s)
print("plugins.js 已撤回")

# ---------------- style.css ----------------
P = "web/static/css/style.css"
s = io.open(P, encoding="utf-8").read()
i = s.find("/* ===== 插件页内嵌「配置文件」面板")
j = s.find("/* ===== 未归类区块")
assert 0 < i < j, "CSS 段落定位失败"
s = s[:i] + s[j:]
io.open(P, "w", encoding="utf-8", newline="").write(s)
print("style.css 已撤回")

# ---------------- E2E ----------------
P = "web/static/_e2e.html"
s = io.open(P, encoding="utf-8").read()
a = "    // ---- 需求 4（2026-10-11）：插件页内嵌配置面板 + 库页未归类区块 ----"
i = s.find(a)
j = s.find("    // ---- H7：亮/暗主题切换 + 重载保持", i)
assert 0 < i < j, "E2E 段落定位失败"
s = s[:i] + s[j:]
io.open(P, "w", encoding="utf-8", newline="").write(s)
print("_e2e.html 已撤回")

# ---------------- MUST 表 ----------------
P = "tests/e2e_ui.py"
s = io.open(P, encoding="utf-8").read()
for k in ("c4_cfg_toggle_exists", "c4_cfg_panel_open", "c4_cfg_items_gt0",
          "c4_cfg_click_opens", "c4_cfg_panel_collapse", "c4_unc_box_exists",
          "c4_unc_hidden_when_empty"):
    s = re.sub(r'^ *"%s":.*\n' % k, "", s, flags=re.M)
s = s.replace("    # ---- 需求 4：插件页内嵌配置面板 + 库页未归类区块 ----\n", "")
io.open(P, "w", encoding="utf-8", newline="").write(s)
print("e2e_ui.py MUST 表已撤回")
