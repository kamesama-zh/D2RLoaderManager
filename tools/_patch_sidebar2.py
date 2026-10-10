# -*- coding: utf-8 -*-
"""一次性补丁：插件页内嵌「配置文件」面板（需求 4 的侧边栏合并）。

做法选择（与前一次不同）：
最初想把插件列表改成「列表 + 侧栏」两列，但那要求给 scroll-area
配对闭合标签 —— 结构一改就容易连带打坏后面的模板。改成**内联面板**：
工具条上加一个开关，点开后在列表上方展开配置文件清单。

效果一样（不用切页就能找到并打开配置），但不碰 DOM 结构，风险低得多。

数据源与配置编辑页**完全一致**：同一个 `/api/files` + `scopeQuery()`，
不新增第二套口径；点击走全局 `openFile(path, scope)`，与编辑器同一条链路。
"""
import io

P = "web/static/js/plugins.js"
s = io.open(P, encoding="utf-8").read()

# ---------- 1) 工具条加开关 + 面板容器 ----------
a = '''<button class="btn" id="btn-open-folder">打开当前文件夹</button>'''
b = '''<button class="btn" id="btn-open-folder">打开当前文件夹</button>
          <!-- ★ 2026-10-11（需求 4「侧边栏合并」）：把配置编辑页那份文件
               清单搬到这里来 —— 以前插件与配置分属两页、各有各的列表，
               想确认「这个插件配了什么文件」得来回切页。现在同屏可达。
               数据源与配置编辑页完全一致（同一个 /api/files）。-->
          <button class="btn" id="btn-toggle-configs"
                  title="在本页展开当前范围的配置文件">▤ 配置文件</button>'''
assert a in s, "工具条定位失败"
s = s.replace(a, b, 1)

a2 = '<div class="scroll-area" id="plugin-scroll">'
b2 = '''<div class="cfg-panel" id="cfg-panel" hidden></div>
      <div class="scroll-area" id="plugin-scroll">'''
assert a2 in s, "scroll-area 定位失败"
s = s.replace(a2, b2, 1)

# ---------- 2) 面板逻辑 ----------
a3 = "  bindEvents() {"
b3 = '''  /**
   * 配置文件面板（2026-10-11，需求 4）。
   *
   * 列表来自 `/api/files`（与配置编辑页**同一个接口、同一个范围口径**），
   * 点击走全局 `openFile()` —— 和在配置编辑页里点左侧列表是同一条链路。
   * 读取失败只在这块里提示，不影响插件列表本身。
   */
  async toggleConfigPanel(force) {
    const box = document.getElementById("cfg-panel");
    if (!box) return;
    const show = force === undefined ? box.hidden : !!force;
    box.hidden = !show;
    if (!show) return;
    box.innerHTML = `<div class="cfg-loading">正在读取配置清单…</div>`;
    try {
      const d = await API.files(scopeQuery());
      this._cfgFiles = d.files || [];
      this._cfgScope = d.scope || {};
      this.renderConfigPanel();
    } catch (e) {
      box.innerHTML = `<div class="cfg-err">配置清单读取失败：${
        esc2(errText(e))}</div>`;
    }
  },

  renderConfigPanel() {
    const box = document.getElementById("cfg-panel");
    if (!box) return;
    const files = this._cfgFiles || [];
    if (!files.length) {
      box.innerHTML = `<div class="cfg-empty">当前范围没有可编辑的配置文件。
        ${
          this._cfgScope && this._cfgScope.label
            ? "（范围：" + esc2(this._cfgScope.label) + "）" : ""}</div>`;
      return;
    }
    box.innerHTML = `
      <div class="cfg-head">
        <span class="cfg-title">${esc2(this._cfgScope.label || "-")} 下的配置文件</span>
        <span class="cfg-sub">点一下直接打开编辑（与配置编辑页同一套）</span>
        <div class="spacer"></div>
        <button class="btn sm" onclick="Plugins.toggleConfigPanel(false)">收起</button>
      </div>
      <div class="cfg-list">
        ${files.map((f, i) => `
          <span class="cfg-item">
            <span class="kind ${f.kind === "patch" ? "patch" : "config"}">${
              f.kind === "patch" ? "补丁" : "配置"}</span>
            <button class="cfg-name" title="${esc2(f.path)}"
              onclick="Plugins.openConfigByIndex(${i})">${esc2(f.name)}</button>
          </span>`).join("")}
      </div>`;
  },

  /** 按下标取回文件对象（下标失效返回 null，不抛）。 */
  _cfgAt(i) { return (this._cfgFiles || [])[i] || null; },

  async openConfigByIndex(i) {
    const f = this._cfgAt(i);
    if (!f) return;
    await openFile(f.path, scopeQuery());
  },

  bindEvents() {'''
assert a3 in s, "bindEvents 定位失败"
s = s.replace(a3, b3, 1)

# ---------- 3) 绑定开关 ----------
a4 = '''    document.getElementById("btn-refresh")?.addEventListener("click", () => this.load());'''
b4 = '''    document.getElementById("btn-refresh")?.addEventListener("click", () => this.load());
    document.getElementById("btn-toggle-configs")
      ?.addEventListener("click", () => this.toggleConfigPanel());'''
assert a4 in s, "btn-refresh 绑定定位失败"
s = s.replace(a4, b4, 1)

io.open(P, "w", encoding="utf-8", newline="").write(s)
print("配置面板已接入 plugins.js")
