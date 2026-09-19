# -*- coding: utf-8 -*-
"""P6 测试：撤销四类操作（改值/新增/删除/写回）+ .bak 备份 + 栈上限。"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from configview.app import App
from configview import config_model as cm

REAL = r"H:\gamess\D2r3.29777\d2rloader\config\ruffneckk-floating-damage.toml"


def entry_map(tab):
    return {getattr(ln, "key", ""): ln for ln in tab.lines
            if ln.kind == "entry"}


def smoke():
    tmp = tempfile.mkdtemp(prefix="undo_")
    work = os.path.join(tmp, "undo.toml")
    shutil.copy2(REAL, work)
    app = App()
    tab = app.open_tab(work)
    page = app._editor_page

    # --- 1. 改值撤销 ---
    w = next(x for x in page.row_widgets if x["key"] == "text_size")
    app.push_undo(tab)
    tab.lines[w["line_idx"]].value = "99.0"
    assert entry_map(tab)["text_size"].value == "99.0"
    page.undo()
    assert entry_map(tab)["text_size"].value == "38.0"
    print("[1] 改值撤销 OK")

    # --- 2. 新增撤销 ---
    before_keys = set(entry_map(tab))
    insert_at = page._group_insert_index("[general]")
    app.push_undo(tab)
    cm.insert_entry(tab.lines, insert_at, "temp_opt", "5", "toml")
    page.render_tab(tab)
    assert "temp_opt" in entry_map(tab)
    page.undo()
    assert set(entry_map(tab)) == before_keys, "新增撤销后键集合不一致"
    print("[2] 新增撤销 OK")

    # --- 3. 删除撤销 ---
    app.push_undo(tab)
    idx = next(i for i, ln in enumerate(tab.lines)
               if getattr(ln, "key", "") == "font_index")
    cm.delete_entry(tab.lines, idx)
    page.render_tab(tab)
    assert "font_index" not in entry_map(tab)
    page.undo()
    assert entry_map(tab)["font_index"].value == "0"
    print("[3] 删除撤销 OK")

    # --- 4. 写回撤销 ---
    idx = next(i for i, ln in enumerate(tab.lines)
               if getattr(ln, "key", "") == "enabled")
    page._translations["enabled"] = "总开关"
    page._do_writeback(idx, "总开关")
    idx2 = next(i for i, ln in enumerate(tab.lines)
                if getattr(ln, "key", "") == "enabled")
    assert cm.has_key_comment(tab.lines, idx2)
    page.undo()
    idx3 = next(i for i, ln in enumerate(tab.lines)
                if getattr(ln, "key", "") == "enabled")
    assert not cm.has_key_comment(tab.lines, idx3), "写回撤销后注释未移除"
    print("[4] 写回撤销 OK")

    # --- 5. 连续撤销（多步栈）---
    app.push_undo(tab)
    entry_map(tab)["enabled"].value = "false"
    app.push_undo(tab)
    cm.insert_key_comment(tab.lines,
                          next(i for i, ln in enumerate(tab.lines)
                               if getattr(ln, "key", "") == "enabled"), "测试")
    page.undo()
    page.undo()
    with open(REAL, encoding="utf-8") as f:
        original = f.read()
    out = cm.serialize(tab.lines, tab.meta["newline"],
                       tab.meta["trailing_newline"])
    assert out == original, "连续撤销后应与原文件一致"
    print("[5] 连续撤销还原 OK")

    # --- 6. .bak：首次保存生成，二次保存不覆盖 ---
    app.push_undo(tab)
    entry_map(tab)["max_numbers_on_screen"].value = "200"
    tab.modified = True
    assert app.save_tab(tab)
    bak = work + ".bak"
    assert os.path.exists(bak), "首次保存未生成 .bak"
    with open(bak, encoding="utf-8") as f:
        bak_text = f.read()
    assert "max_numbers_on_screen = 160" in bak_text  # 原始内容
    # 修改 .bak 内容做标记，再保存一次，验证不覆盖
    with open(bak, "a", encoding="utf-8") as f:
        f.write("# MARKER\n")
    entry_map(tab)["max_numbers_on_screen"].value = "300"
    tab.modified = True
    assert app.save_tab(tab)
    with open(bak, encoding="utf-8") as f:
        assert "# MARKER" in f.read(), ".bak 被覆盖了"
    print("[6] .bak 首次生成且不覆盖 OK")

    # --- 7. 撤销栈上限 50 ---
    tab.undo_stack.clear()
    for _ in range(60):
        app.push_undo(tab)
    assert len(tab.undo_stack) == 50, len(tab.undo_stack)
    print("[7] 撤销栈上限 50 OK")

    # 恢复设置并清理
    app.settings["d2r_root"] = ""
    app.destroy()
    print("SMOKE_P6_OK")


if __name__ == "__main__":
    smoke()
