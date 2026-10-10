# -*- coding: utf-8 -*-
"""需求 4 重做 —— 第一步：把「做错位置」的实现干净撤回。

原文说的是「配置编辑侧边栏 + 插件管理侧边栏合并」。查证后：
**插件管理页本来就没有侧边栏**（工具条 + 通栏列表），该合并的是
**配置编辑页那一侧**。上一版把配置清单做成插件页里的折叠面板，
宿主搞反了，而且点击仍要跨页跳转，层级反而多了一层。

这里逐处撤回 plugins.js 的 cfg-panel / 工具条开关 / 三个方法 / 绑定，
以及配套 CSS 与 E2E 断言，然后由 editor.js 按原文重做。

（上一版的撤回脚本在断言处中断、整体没落盘 —— 教训：多步清理脚本
  必须每步独立容错，否则一处定位失败就等于什么都没撤。）
"""
import io
import re

# ============================ plugins.js ============================
P = "web/static/js/plugins.js"
s = io.open(P, encoding="utf-8").read()
orig = s

# ① 工具条开关（注释 + 按钮整块）
i = s.find('<!-- ★ 2026-10-11（需求 4「侧边栏合并」）')
j = s.find('</button>', i)
assert 0 < i < j, "① 工具条开关定位失败"
s = s[:i] + s[j + len('</button>'):]
s = s.replace('\n          \n', '\n', 1)

# ② 面板容器
a = '        <div class="cfg-panel" id="cfg-panel" hidden></div>\n'
assert a in s, "② 容器定位失败"
s = s.replace(a, "", 1)

# ③ 三个方法（renderConfigPanel / toggleConfigPanel / openConfigByIndex 等）
start = s.find("  /**\n   * 配置文件面板（2026-10-11，需求 4）。")
end = s.find("  bindEvents() {")
assert 0 < start < end, "③ 方法定位失败"
s = s[:start] + s[end:]

# ④ 开关绑定
b = '''    document.getElementById("btn-toggle-configs")
      ?.addEventListener("click", () => this.toggleConfigPanel());'''
assert b in s, "④ 绑定定位失败"
s = s.replace(b, "", 1)

assert "cfg-panel" not in s and "btn-toggle-configs" not in s, "撤回不干净"
io.open(P, "w", encoding="utf-8", newline="").write(s)
print("①~④ plugins.js 已撤回（净变化 %+d 字符）" % (len(s) - len(orig)))

# ============================ style.css ============================
P = "web/static/css/style.css"
s = io.open(P, encoding="utf-8").read()
i = s.find("/* ===== 插件页内嵌「配置文件」面板")
j = s.find("/* ===== 未归类区块")
assert 0 < i < j, "CSS 段落定位失败"
s = s[:i] + s[j:]
assert ".cfg-panel" not in s and ".cfg-name" not in s, "CSS 撤回不干净"
io.open(P, "w", encoding="utf-8", newline="").write(s)
print("style.css 已撤回")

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

# ============================ e2e_ui.py MUST ============================
P = "tests/e2e_ui.py"
s = io.open(P, encoding="utf-8").read()
for k in ("c4_cfg_toggle_exists", "c4_cfg_panel_open", "c4_cfg_items_gt0",
          "c4_cfg_click_opens", "c4_cfg_panel_collapse",
          "c4_unc_box_exists", "c4_unc_hidden_when_empty"):
    s = re.sub(r'^ *"%s":.*\n' % k, "", s, flags=re.M)
s = s.replace("    # ---- 需求 4：插件页内嵌配置面板 + 库页未归类区块 ----\n", "")
assert "c4_cfg" not in s and "c4_unc" not in s, "MUST 表撤回不干净"
io.open(P, "w", encoding="utf-8", newline="").write(s)
print("e2e_ui.py MUST 表已撤回")
