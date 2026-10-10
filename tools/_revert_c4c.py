# -*- coding: utf-8 -*-
"""需求 4 重做 —— 第一步：撤回（修正定位串）。"""
import io
import re

P = "web/static/js/plugins.js"
s = io.open(P, encoding="utf-8").read()
orig = s

# ① 工具条开关
i = s.find("<!-- ★ 2026-10-11（需求 4「侧边栏合并」）")
j = s.find("</button>", i)
assert 0 < i < j, "① 工具条开关定位失败"
s = s[:i] + s[j + len("</button>"):]

# ② 面板容器
a = '        <div class="cfg-panel" id="cfg-panel" hidden></div>\n'
assert a in s, "② 容器定位失败"
s = s.replace(a, "", 1)

# ③ 方法块：从「配置文件面板」那段文档注释到 bindEvents 之前
start = s.rfind("  /**", 0, s.find("配置文件面板"))
end = s.find("  bindEvents() {")
assert 0 < start < end, "③ 方法定位失败 (%d, %d)" % (start, end)
s = s[:start] + s[end:]

# ④ 开关绑定
b = ('    document.getElementById("btn-toggle-configs")\n'
     '      ?.addEventListener("click", () => this.toggleConfigPanel());')
assert b in s, "④ 绑定定位失败"
s = s.replace(b, "", 1)

assert "cfg-panel" not in s and "btn-toggle-configs" not in s, "plugins.js 撤回不干净"
io.open(P, "w", encoding="utf-8", newline="").write(s)
print("plugins.js 已撤回（净变化 %+d 字符）" % (len(s) - len(orig)))

# ---- CSS ----
P = "web/static/css/style.css"
s = io.open(P, encoding="utf-8").read()
i = s.find("/* ===== 插件页内嵌「配置文件」面板")
j = s.find("/* ===== 未归类区块")
assert 0 < i < j, "CSS 段落定位失败"
s = s[:i] + s[j:]
assert ".cfg-panel" not in s and ".cfg-name" not in s, "CSS 撤回不干净"
io.open(P, "w", encoding="utf-8", newline="").write(s)
print("style.css 已撤回")

# ---- _e2e.html ----
P = "web/static/_e2e.html"
s = io.open(P, encoding="utf-8").read()
i = s.find("    // ---- 需求 4（2026-10-11）：插件页内嵌配置面板 + 库页未归类区块 ----")
j = s.find("    // ---- H7：亮/暗主题切换 + 重载保持", i)
assert 0 < i < j, "E2E 段落定位失败"
s = s[:i] + s[j:]
assert "c4_cfg" not in s, "E2E 撤回不干净"
io.open(P, "w", encoding="utf-8", newline="").write(s)
print("_e2e.html 已撤回")

# ---- MUST 表 ----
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
