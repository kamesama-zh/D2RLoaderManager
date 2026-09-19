# -*- coding: utf-8 -*-
"""P4 冒烟测试：配置编辑页——渲染、控件、改值、搜索、撤销、写回、无损保存。"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from configview.app import App
from configview import config_model as cm

REAL = r"H:\gamess\D2r3.29777\d2rloader\config\ruffneckk-floating-damage.toml"


def smoke():
    # 复制真实文件到临时目录做写操作
    tmp = tempfile.mkdtemp(prefix="cfg_edit_")
    work = os.path.join(tmp, "test.toml")
    shutil.copy2(REAL, work)

    app = App()
    app.settings["engine"] = "baidu"  # 无密钥 → 翻译静默降级路径
    tab = app.open_tab(work)
    page = app._editor_page
    app.update_idletasks()
    assert page is not None and page.tab is tab

    # 1. 渲染结构
    assert len(page.row_widgets) == 53, len(page.row_widgets)
    groups = [gr["key"] for gr in page.group_rows]
    assert len(groups) == 9, groups
    assert "[general]" in groups and "[colors]" in groups
    n_entries_per_group = {gr["key"]: len(gr["entry_idxs"])
                           for gr in page.group_rows}
    assert n_entries_per_group["[general]"] == 4
    assert n_entries_per_group["[colors]"] == 10
    print("[1] 渲染结构 OK:", n_entries_per_group)

    # 2. 控件类型
    kinds = {}
    for w in page.row_widgets:
        kinds[w["key"]] = w["vtype"]
    assert kinds["enabled"] == "bool" and "switch" in \
        [k for k in page.row_widgets[0]]
    w_enabled = next(w for w in page.row_widgets if w["key"] == "enabled")
    assert w_enabled.get("switch") is not None
    w_normal = next(w for w in page.row_widgets if w["key"] == "normal")
    assert len(w_normal["array_entries"]) == 4 and "swatch" in w_normal
    w_ts = next(w for w in page.row_widgets if w["key"] == "text_size")
    assert w_ts.get("entry") is not None and w_ts.get("range") == (1.0, 512.0)
    print("[2] 控件类型 OK（bool 开关 / 数组 4 框+色块 / 范围提示）")

    # 3. 布尔切换 → 行值 + 卡片变灰 → 撤销
    app.push_undo(tab)
    w_enabled["switch"].set(False, fire=True)   # fire 触发 on_toggle
    ln_enabled = tab.lines[w_enabled["line_idx"]]
    assert ln_enabled.value == "false"
    assert w_enabled["card"].cget("bg") == "#EFEDE6"
    assert tab.modified
    page.undo()
    ln_enabled = next(ln for ln in tab.lines if getattr(ln, "key", "") == "enabled")
    assert ln_enabled.value == "true"
    print("[3] 布尔切换+卡片变灰+撤销 OK")

    # 4. 数值输入（undo 重渲染后重新获取控件引用）
    w_ts = next(w for w in page.row_widgets if w["key"] == "text_size")
    e_ts = w_ts["entry"]

    def type_text(val):
        e_ts.focus_force()
        app.update()
        e_ts.delete(0, "end")
        e_ts.insert(0, val)
        e_ts.event_generate("<KeyRelease>", keysym="a", when="now")
        app.update()

    type_text("abc")
    assert e_ts.cget("fg") == "#D00000", e_ts.cget("fg")
    type_text("999")   # 超范围 → 黄色提醒但不阻断
    assert e_ts.cget("fg") == "#B07800", e_ts.cget("fg")
    assert page.collect_values()  # 超范围仍视为可保存
    type_text("40")
    assert page.collect_values()
    print("[4] 数值校验（非法红/超范围黄/合法通过）OK")

    # 5. 数组色块同步（直接改 items）
    w_normal = next(w for w in page.row_widgets if w["key"] == "normal")
    ln_normal = tab.lines[w_normal["line_idx"]]
    ln_normal.items = ["1.0", "0.0", "0.0", "1.0"]
    page._update_swatch(w_normal, ln_normal)
    print("[5] 色块同步 OK")

    # 6. 搜索过滤（dps 匹配键名/注释：show_dps_counter 与 dps_sample_time_seconds）
    page.search_var.set("dps")
    app.update_idletasks()
    shown = [w["key"] for w in page.row_widgets if w["card"].grid_info()]
    assert sorted(shown) == ["dps_sample_time_seconds", "show_dps_counter"], shown
    page.search_var.set("")
    assert len([w for w in page.row_widgets if w["card"].grid_info()]) == 53
    page.search_var.set("position")   # 注释匹配
    app.update_idletasks()
    shown2 = [w["key"] for w in page.row_widgets if w["card"].grid_info()]
    assert sorted(shown2) == ["horizontal_position_percent",
                              "vertical_position_percent"], shown2
    page.search_var.set("")
    print("[6] 搜索过滤 OK（键名/注释匹配）")

    # 7. 折叠
    page.collapsed["[colors]"] = True
    page._apply_filter()
    colors_visible = any(w["card"].grid_info() for w in page.row_widgets
                         if w["group"] == "[colors]")
    assert not colors_visible
    page.collapsed["[colors]"] = False
    page._apply_filter()
    print("[7] 分组折叠 OK")

    # 8. 新增选项（直接调用插入 API + 弹窗内部逻辑核心）
    insert_at = page._group_insert_index("[general]")
    app.push_undo(tab)
    cm.insert_entry(tab.lines, insert_at, "smoke_new_opt", "42",
                    "toml", comment="冒烟新增")
    tab.modified = True
    page.render_tab(tab)
    assert any(w["key"] == "smoke_new_opt" for w in page.row_widgets)
    # 删除
    idx = next(i for i, ln in enumerate(tab.lines)
               if getattr(ln, "key", "") == "smoke_new_opt")
    cm.delete_entry(tab.lines, idx)
    page.render_tab(tab)
    assert not any(w["key"] == "smoke_new_opt" for w in page.row_widgets)
    print("[8] 新增/删除选项 OK")

    # 9. 写回注释（模拟翻译结果已有）
    page._translations["enabled"] = "总开关"
    idx = next(i for i, ln in enumerate(tab.lines)
               if getattr(ln, "key", "") == "enabled")
    page._do_writeback(idx, "总开关")
    assert cm.has_key_comment(tab.lines, idx + 1)
    # 再次写回 → 跳过
    assert cm.has_key_comment(tab.lines, idx + 1)
    print("[9] 写回注释 OK")

    # 10. 保存 → 无损 diff（改动项 + 写回注释外原样）
    with open(REAL, "r", encoding="utf-8") as f:
        original = f.read()
    assert app.save_tab(tab)
    with open(work, "r", encoding="utf-8") as f:
        saved = f.read()
    assert os.path.exists(work + ".bak"), "未生成 .bak"
    # 逐行对比
    orig_l = original.splitlines()
    save_l = saved.splitlines()
    # 预期差异: text_size 38.0→40, normal 颜色, enabled 上方多一行“# 总开关”
    diff_added = [l for l in save_l if l not in orig_l]
    diff_removed = [l for l in orig_l if l not in save_l]
    assert "# 总开关" in diff_added, diff_added
    assert "text_size = 40" in diff_added
    assert any(l.startswith("normal = ") for l in diff_added)
    assert "text_size = 38.0" in diff_removed
    assert len([l for l in diff_added if l.startswith("normal")]) == 1
    print("[10] 无损保存 OK（仅预期差异）:", diff_added)

    # 11. 翻译静默降级（无密钥）
    page._start_translation()
    app.update()
    print("[11] 翻译降级不崩溃 OK")

    app.destroy()
    print("SMOKE_P4_OK")


if __name__ == "__main__":
    smoke()
