# -*- coding: utf-8 -*-
"""守卫：CSS 里「页面专属的类」必须带页面作用域（2026-10-31）。

## 为什么要有这条（两次真实事故，不是洁癖）

1. **2026-10-16**：`.group-entries` 没带作用域，把插件库的「卡片网格」串到了
   配置编辑页 —— 编辑页的条目突然变成网格排列。
2. **2026-10-25**：给模组页写 `#page-mods { display:flex }` 用了 **id 选择器**，
   优先级压过 `.page { display:none }` → 模组页**永远可见**，和当前页上下叠成
   一片（用户截图里「上下分割、互相遮挡」）。

两次的根因相同：**样式没被限制在自己那一页**。

## 判据

扫 `style.css` 的**顶层**规则（不含 `@media` 内部）：把每个选择器按逗号拆开，
每一段如果**不是**以 `#page-` 开头，则它开头的那个类名必须在 `WHITELIST` 里。

白名单收了两类，都**只减不增**：

  · **通用组件**（约 135 个）：按钮、弹窗、提示、空态、开关、菜单…… 本来就该
    跨页用，加作用域反而错（例如 `.lib-row` 被模组页复用，加 `#page-library`
    会让模组页的行丢样式）；
  · **待收存量**（约 155 个）：明显是某页专属但暂时裸着（`lib-*` / `tab-*` /
    `file-*` / `pg-*` / `diff-*` …）。冻结在此，**新代码不许再往里加**。

已在 2026-10-31 实际收口的 4 个（并用 `tools/_probe_css_scope.py` 量计算样式
验证过「归属页命中 + 其它页不命中」）：`plugin-row` / `editor-side` /
`launch-seed-row` / `mini-table`。

## 改法

页面专属类 → 写成 `#page-xxx .your-class { … }`，**并且记得把 `.your-class.修饰`
那些变体一起加**（否则优先级倒挂：`#page-x .cls`(1,1,0) 会压过 `.cls.on`(0,2,0)）。
"""
import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CSS = os.path.join(ROOT, "web", "static", "css", "style.css")

#: 允许不带页面作用域的类名（冻结存量，只减不增）。
WHITELIST = {
    "btn", "chk", "dim", "ico", "src", "card",
    "chip", "dt-h", "dt-k", "dt-v", "menu", "mono",
    "page", "toast", "dt-row", "hub-zh", "notice", "pg-tag",
    "switch", "adv-box", "dt-hint", "dt-text", "dt-vlog", "dt-vrow",
    "dt-vsrc", "dt-vver", "dz-hint", "dz-icon", "json-ro", "laf-txt",
    "lib-dim", "lib-row", "lib-sel", "lib-tag", "nav-btn", "palette",
    "pg-item", "pg-pair", "spinner", "src-row", "stat-on", "tag-add",
    "tag-btn", "tag-del", "tag-txt", "tb-more", "toolbar", "unc-box",
    "unc-err", "unc-sel", "unc-src", "unc-sub", "btn-icon", "chk-list",
    "chk-note", "dropzone", "dt-vsize", "dt-vtime", "dz-title", "file-row",
    "lib-chip", "lib-dims", "lib-link", "lib-meta", "lib-tags", "lib-warn",
    "menu-btn", "menu-sep", "modal-hr", "notice-x", "num-hint", "num-wrap",
    "plan-msg", "side-sep", "side-unc", "stat-mod", "stat-off", "tab-item",
    "tab-list", "tag-chip", "tag-list", "unc-card", "unc-head", "unc-item",
    "unc-kind", "unc-name", "assoc-opt", "badge-run", "card-head", "card-note",
    "card-side", "cell-note", "chip-warn", "diff-list", "diff-part", "diff-same",
    "entry-key", "entry-row", "field-row", "file-list", "input-num", "input-str",
    "kbd-table", "lib-chips", "lib-group", "lib-state", "menu-drop", "menu-hint",
    "modal-box", "nav-items", "pack-card", "pack-head", "pack-meta", "pack-note",
    "path-cell", "plan-hint", "scope-row", "scope-tag", "side-hint", "side-item",
    "side-list", "side-name", "side-open", "side-plug", "stem-hint", "toast-box",
    # ★ 2026-10-31：toast 的动作按钮（#41「去启动游戏」）。
    #   刻意**不加页面作用域** —— 提示条是全局组件，哪个页都可能弹出，
    #   加 `#page-xxx` 前缀会让别的页上的按钮丢样式。
    #   这一条是显式决策（守卫白名单的意义就是逼你做这个决策），不是漏加。
    # ★ 2026-10-31（待办 #45）：侧栏底部「导入到库 + 设置」并排那一行。
    #   它属于**全站侧栏**（每个页面都在），加 `#page-xxx` 作用域会直接让按钮丢样式，
    #   所以这里显式白名单，而不是漏加。
    "side-foot-row",
    "toast-act", "toast-msg",
    # ★ 2026-10-31：玩家选项声明编辑对话框（modal 内组件，见 editor.js openPlayerDecl）。
    #   对话框挂在 body 层、不在任何 #page-* 容器内，加页面作用域会直接失效；
    #   命名刻意用 decl- 前缀，与玩家页 player.css 的 pd-* 体系区分（防两套 UI 撞名）。
    "decl-src", "decl-head", "decl-cols", "decl-list", "decl-sec",
    "decl-row", "decl-full", "decl-on", "decl-label", "decl-type",
    "decl-adv-l", "decl-adv", "decl-desc", "decl-locked",
    "unc-title", "assoc-list", "card-title", "chk-inline", "detail-bar", "detail-sec",
    "diff-scope", "diff-total", "dz-actions", "entry-card", "health-row", "lib-avatar",
    "lib-config", "lib-status", "menu-brand", "modal-body", "modal-hint", "notice-dot",
    "notice-idx", "notice-row", "notice-sum", "notice-txt", "pack-scope", "pack-title",
    "plan-block", "plan-group", "plan-title", "preset-chk", "range-hint", "scope-chip",
    "scope-help", "scope-note", "search-box", "side-block", "side-count", "side-empty",
    "side-files", "side-sep-v", "side-title", "snap-group", "snap-scope", "stat-extra",
    "swatch-btn", "tag-editor", "toml-input", "assoc-empty", "confirm-msg", "detail-card",
    "detail-head", "detail-wrap", "diff-scroll", "editor-main", "empty-state", "health-name",
    "health-note", "health-path", "health-type", "lib-cfgname", "lib-changed", "lib-selects",
    "lib-summary", "lib-tag-add", "menu-appver", "menu-spacer", "modal-field", "modal-title",
    "nav-divider", "notice-body", "notice-head", "notice-hint", "notice-rows", "plugin-list",
    "scope-guide", "scroll-area", "version-big", "array-inputs", "assoc-search", "chip-changed",
    "color-swatch", "detail-title", "editor-split", "group-header", "health-empty", "lib-active-x",
    "lib-progress", "modal-footer", "notice-title", "pack-actions", "pick-preview", "plug-notices",
    "plugin-stats", "readonly-bar", "root-display", "scope-picker", "settings-btn", "side-loading",
    "side-plugins", "tb-more-list", "theme-toggle", "unc-src-name", "version-card", "entry-actions",
    "entry-comment", "entry-key-row", "global-launch", "group-entries", "group-section", "health-locked",
    "health-reason", "lib-cfg-label", "lib-filterbar", "lib-hub-state", "lib-rule-card",
    "lib-rule-desc", "lib-rule-file", "lib-rule-head", "lib-rule-item", "lib-rule-kind", "lib-rule-list",
    "lib-rule-name", "lib-rule-note", "lib-rule-prio", "loading-state", "modal-overlay", "scope-preview",
    "side-plug-sub", "side-vresizer", "add-entry-hint", "editor-resizer", "entry-controls", "launch-mod-row",
    "launch-presets", "lib-rule-match", "lib-rule-shape", "lib-tag-scroll", "notice-act-txt", "plugin-notices",
    "side-plug-info", "sidebar-footer", "sidebar-header", "tag-edit-input", "toolbar-editor", "unc-kind-label",
    "diff-scope-head", "file-list-title", "launch-args-row", "lib-rule-target", "snap-group-head", "snap-scope-path",
    "lib-filter-label", "notice-collapsed", "readonly-in-game", "side-plug-search", "entry-translation", "global-mod-select",
    "launch-args-input", "lib-active-filter", "lib-rule-evidence", "nav-section-label", "readonly-bar-warn", "side-vresizer-unc",
    "translate-progress", "scope-preview-title", "global-launch-status", "entry-key-translation",
}


def scan(css):
    """返回不带作用域的类名清单（`[(类名, 行号)]`）。"""
    out = []
    for m in re.finditer(r'(?m)^([^@{}/\s][^{]*)\{', css):
        sel = m.group(1).strip()
        if sel.startswith("#page-"):
            continue                       # 已带页面作用域，跳过整条
        ln = css[:m.start()].count(chr(10)) + 1
        for seg in sel.split(","):
            seg = seg.strip()
            if seg.startswith("#page-"):
                continue
            cm = re.match(r'\.([a-zA-Z][\w-]*)', seg)
            if cm:
                out.append((cm.group(1), ln))
    return out


css = io.open(CSS, encoding="utf-8", newline="").read()
found = scan(css)

_res = []
new_bad = sorted({c for c, _ in found if c not in WHITELIST})
_res.append(("[守卫] 新增的页面专属类都带了 #page- 作用域", not new_bad,
             "、".join(new_bad[:8])))

# 反向对照：合成的「新裸类名」必须被抓到 —— 证明这条守卫有牙齿
_fake = scan(".totally-new-thing { color: red; }" + chr(10)
             + "#page-mods .ok-one { color: red; }" + chr(10))
_res.append(("[守卫] ★反向对照：虚构的新裸类名会被抓到",
             _fake == [("totally-new-thing", 1)], str(_fake)))

# 已收口的那 4 个不应再出现在裸类名里
_settled = ["plugin-row", "editor-side", "launch-seed-row", "mini-table"]
_leak = [c for c in _settled if any(c == f for f, _ in found)]
_res.append(("[守卫] 已收口的 4 个类确实不再裸着", not _leak, "、".join(_leak)))

# 作用域总量（信息项，帮助看趋势）
_scoped = len(re.findall(r'(?m)^#page-[a-z-]+ .*\{', css))
print("")
print("  ── 信息 ──")
print("     顶层规则里带 #page- 作用域的：%d 条" % _scoped)
print("     仍裸着的类名：%d 个（白名单内，只减不增）" % len({c for c, _ in found}))
print("")

bad = 0
for name, ok, detail in _res:
    if not ok:
        bad += 1
    print("  %s %s%s" % ("PASS" if ok else "FAIL", name,
                         ("  -> " + str(detail)) if (detail and not ok) else ""))
print("=" * 66)
print("CSS 作用域守卫：%d 项通过，%d 项失败" % (len(_res) - bad, bad))
sys.exit(1 if bad else 0)
