# -*- coding: utf-8 -*-
"""P3 冒烟测试：UI 骨架——导航切换、标签页打开/关闭、撤销栈、设置持久化、滑块控件。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from configview.app import App, app_dir, load_json, save_json
from configview.widgets import ToggleSwitch

REAL = r"H:\gamess\D2r3.29777\d2rloader\config\ruffneckk-floating-damage.toml"
SETTINGS = os.path.join(app_dir(), "settings.json")


def smoke():
    app = App()
    # 导航切换
    app.show_page("plugins")
    app.update_idletasks()
    assert app.active_page == "plugins"
    app.show_page("editor")
    app.update_idletasks()
    assert app.active_page == "editor"
    print("导航切换 OK")

    # 打开真实 TOML 标签页
    tab = app.open_tab(REAL)
    assert tab is not None
    assert app.current_tab == REAL
    assert len([l for l in tab.lines if l.kind == "entry"]) == 53
    assert tab.meta["fmt"] == "toml"
    print("打开标签页 OK (53 项, toml)")

    # 占位编辑页收到 render_tab
    assert app._editor_page.tab is tab
    print("编辑页挂载 OK")

    # 撤销栈
    app.push_undo(tab)
    app.push_undo(tab)
    assert len(tab.undo_stack) == 2
    snap = tab.undo_stack[-1][0]
    assert snap[6].key == "enabled" and snap is not tab.lines
    print("撤销栈快照 OK")

    # 关闭未修改标签（无弹窗路径）
    app.close_tab(REAL)
    assert REAL not in app.tabs and app.current_tab is None
    print("关闭标签页 OK")

    # 设置持久化（保存后能读回，结束前恢复原值）
    original = load_json(SETTINGS, {})
    app.settings["engine"] = "ai"
    app.settings["d2r_root"] = r"H:\gamess\D2r3.29777\d2rloader"
    app.save_settings()
    with open(SETTINGS, "r", encoding="utf-8") as f:
        on_disk = json.load(f)
    assert on_disk["engine"] == "ai"
    assert on_disk["d2r_root"] == r"H:\gamess\D2r3.29777\d2rloader"
    print("设置持久化 OK")

    # plugin_manager 属性（根目录有效时可用）
    mgr = app.plugin_manager
    assert mgr is not None and mgr.root == r"H:\gamess\D2r3.29777\d2rloader"
    print("插件管理器可用 OK")

    # 恢复原设置
    save_json(SETTINGS, original)

    app.destroy()
    print("SMOKE_P3_OK")


if __name__ == "__main__":
    smoke()
