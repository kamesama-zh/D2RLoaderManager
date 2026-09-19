# -*- coding: utf-8 -*-
"""P5 冒烟测试：插件管理页——沙盒目录扫描/启停/关联跳转/添加/统计/未配置引导。"""
import os
import shutil
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from configview.app import App
from configview.plugin_manager import PluginManager


def make_sandbox():
    root = tempfile.mkdtemp(prefix="d2rl_ui_")
    for d in ("plugins", "config"):
        os.makedirs(os.path.join(root, d))
    data = {
        "d2rl-ruffneckk-floating-damage.dll": "ruffneckk-floating-damage.toml",
        "BindAndSummon.dll": "bindandsummon.toml",
        "monsterdisplay.dll": "monsterdisplay.toml",
        "d2rl-xinwang-toolbox.dll": None,
    }
    for dll, toml in data.items():
        with open(os.path.join(root, "plugins", dll), "wb") as f:
            f.write(b"FAKE_" + dll.encode())
        if toml:
            with open(os.path.join(root, "config", toml), "w") as f:
                f.write("# t\nenabled = true\n")
    return root


def smoke():
    app = App()

    # 1. 未配置目录 → 引导提示
    app.settings["d2r_root"] = ""
    app._plugin_manager = None
    app.show_page("plugins")
    app.update_idletasks()
    page = app._plugin_page
    assert page is not None
    page.refresh()
    # 引导界面：统计为空
    assert page.stats_var.get() == ""
    print("[1] 未配置引导 OK")

    # 2. 配置沙盒目录 → 扫描
    root = make_sandbox()
    app.settings["d2r_root"] = root
    app._plugin_manager = None
    page.refresh()
    app.update_idletasks()
    assert len(page.rows) == 4, len(page.rows)
    assert page.stats_var.get() == "共 4 个插件 · 已启用 4 · 已禁用 0"
    by_name = {r["plugin"].name: r for r in page.rows}
    assert "switch" in by_name["d2rl-ruffneckk-floating-damage.dll"]
    assert by_name["d2rl-ruffneckk-floating-damage.dll"]["plugin"].config_path \
        .endswith("ruffneckk-floating-damage.toml")
    print("[2] 扫描与自动关联 OK")

    # 3. 启停点即生效（开关翻转 → 文件移动 → 刷新）
    r = by_name["monsterdisplay.dll"]
    r["switch"].set(False, fire=True)   # 触发 _toggle
    app.update_idletasks()
    assert not os.path.exists(os.path.join(root, "plugins", "monsterdisplay.dll"))
    assert os.path.exists(
        os.path.join(root, "plugins", "disabled", "monsterdisplay.dll"))
    # 刷新后行状态
    by_name = {x["plugin"].name: x for x in page.rows}
    assert not by_name["monsterdisplay.dll"]["plugin"].enabled
    assert page.stats_var.get() == "共 4 个插件 · 已启用 3 · 已禁用 1"
    # 再启用
    by_name["monsterdisplay.dll"]["switch"].set(True, fire=True)
    app.update_idletasks()
    assert os.path.exists(os.path.join(root, "plugins", "monsterdisplay.dll"))
    print("[3] 启停点即生效 OK")

    # 4. 搜索过滤
    page.search_var.set("toolbox")
    app.update_idletasks()
    shown = [r["plugin"].name for r in page.rows if r["row"].grid_info()]
    assert shown == ["d2rl-xinwang-toolbox.dll"], shown
    page.search_var.set("")
    print("[4] 插件搜索 OK")

    # 5. 配置按钮 → 打开标签页
    tab = app.open_tab(os.path.join(root, "config",
                                    "ruffneckk-floating-damage.toml"))
    assert tab is not None and app.current_tab
    assert len([l for l in tab.lines if l.kind == "entry"]) == 1
    app.close_tab(app.current_tab)
    print("[5] 配置跳转 OK")

    # 6. 手动关联逻辑（设置 map 后 scan 能找到）
    app.settings.setdefault("plugin_config_map", {})["d2rl-xinwang-toolbox"] = \
        "bindandsummon.toml"
    app._plugin_manager = None
    page.refresh()
    by_name = {x["plugin"].name: x for x in page.rows}
    assert by_name["d2rl-xinwang-toolbox.dll"]["plugin"].config_path \
        .endswith("bindandsummon.toml")
    print("[6] 手动关联 OK")

    # 7. 添加插件（zip）
    tmp = tempfile.mkdtemp()
    zpath = os.path.join(tmp, "newpack.zip")
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("newmod.dll", b"ZIPDLL")
    res = app.plugin_manager.add_files([zpath],
                                       conflict_resolver=lambda n: "skip")
    assert res["added"] == ["newmod.dll"], res
    page.refresh()
    assert any(r["plugin"].name == "newmod.dll" for r in page.rows)
    print("[7] zip 添加 OK")

    # 8. 全部启用（先禁一个）
    app.plugin_manager.toggle("monsterdisplay.dll", False)
    app.plugin_manager.enable_all()
    page.refresh()
    assert page.stats_var.get().startswith("共 5 个插件 · 已启用 5")
    print("[8] 全部启用 OK")

    # 恢复设置
    app.settings["d2r_root"] = ""
    app.settings["plugin_config_map"] = {}
    app.destroy()
    print("SMOKE_P5_OK")


if __name__ == "__main__":
    smoke()
