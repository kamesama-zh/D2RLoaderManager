# -*- coding: utf-8 -*-
"""真实 DOM 的 UI E2E 驱动（无头 Chrome + --dump-dom）。

为什么需要它：后端单测只能证明「接口返回对了」，证明不了「界面真的渲染出来了、
CSS 真的生效了、点下去真的会调接口」。本项目已经出现过「文件写进去了但界面空白」
这类只有真实 DOM 才能发现的问题。

## 两段式（第 6 轮新增）

同一台后端，跑两次 Chrome：

- **真实段 `?mode=real`**：`DATA_DIR` 指向**真实数据目录** `%APPDATA%\\D2RLoader管理器`
  （只读；H2 要覆盖那份名字带 U+FFFD 的真实档案）。跑既有 A–L 回归 + H2。
- **沙盒段 `?mode=sandbox`**：`DATA_DIR`/游戏目录都切到**临时目录**，
  跑所有「写 / 启停 / 改名 / 建档 / 改 toml / 改主题」的断言（H1/H3/H4/H5/H6/H7/H8）。
  两次 Chrome 运行之间由本脚本直接改 `web.api` 的全局（`DATA_DIR` / `state.settings`）。

**绝不修改用户真实数据**：真实段只读；写操作全部落在临时沙盒里。

跑法：`.venv/Scripts/python.exe tests/e2e_ui.py`
"""
import atexit
import difflib
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import zipfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]

# run_e2e 的源码。用来把「E2E 不许复用固定 profile」这条基础设施约束钉成断言
# （见 main() 末尾）—— 靠人记住「别改回固定目录」是不可靠的。
# 用 inspect 取**函数本身**的源码：不能用 `text.find("def run_e2e(")` 截全文，
# 那个字符串会先匹配到本函数体内的字面量，截出的一大段里反而不含真正的实现。
# 也因此下面守卫的报错文案里可以放心出现 "cv_e2e_profile" 字样。
# 做成函数（不是模块级常量）：本模块顶部的 run_e2e 还没定义，求值会 NameError。
def run_e2e_source():
    """返回 run_e2e 的源码文本；取不到时返回空串（守卫会据此报错而不是静默放过）。"""
    try:
        import inspect
        return inspect.getsource(run_e2e)
    except (OSError, TypeError, NameError):
        return ""


def _code_only(src):
    """从源码文本里剥掉注释与文档字符串，只留真正的代码行。

    守卫要在**代码**里查「有没有退回固定 profile 路径」，而 run_e2e 的文档字符串
    必然要写明「旧实现就是固定 cv_e2e_profile」这段来龙去脉——那是说明，不是代码。
    不剥掉的话守卫会把自己文档里的历史说明当成违规，恒假红。
    """
    out, in_doc = [], False
    for line in src.splitlines():
        st = line.strip()
        if in_doc:
            if st.endswith('"""') or st.endswith("'''"):
                in_doc = False
            continue
        if st.startswith('"""') or st.startswith("'''"):
            # 单行文档字符串
            if not (st.endswith('"""') and len(st) > 3) and \
               not (st.endswith("'''") and len(st) > 3):
                in_doc = True
            continue
        if st.startswith("#"):
            continue
        out.append(line.split("  #")[0])
    return "\n".join(out)

# 与数据无关、任何情况下都必须成立的断言。带数据的断言只打印不判定。
MUST = {
    "has_App": "true", "has_Plugins": "true", "has_Editor": "true",
    "has_Versions": "true", "has_Snapshots": "true", "has_Import": "true",
    "has_Settings": "true",
    "nav_buttons": "5",
    "scope_has_global": "true",
    "game_running_hidden": "true",
    "sidebar_import_btn": "true",
    "menu_version_actions": "1",
    "settings_open": "flex",
    "field_game": "true",
    "legacy_root_field_gone": "true",
    "settings_invalid_warn": "true",
    "settings_cache_btn": "true",
    "snap_toolbar": "true",
    "snap_page_text_has_e4": "true",
    "snap_dir_shown": "true",
    "snap_api_keys": "1",
    "snap_api_scope_plugins": "true",
    "dropzone": "true",
    "css_dropzone_dashed": "dashed",
    "css_mini_table_collapse": "collapse",
    "css_chip_radius": "20px",
    "css_notice_border": "3px",
    "tab_id_present": "true",
    "done": "1",
    # ---- 第 6 轮新增（H1–H8）----
    "h1_config_path_equal": "true",
    "h1_editor_tree_open": "true",
    "h1_tree_has_quote": "true",
    "h1_quote_in_path": "true",
    "h1_weird_path_open": "true",
    "h1_tree_has_weird": "true",
    "h1_search_toggle_index": "true",
    "h1_search_config_index": "true",
    "h2_pack_detail_all_ok": "true",
    "h3_override_applied": "true",
    "h3_author_not_translated": "true",
    "h4_folder_paths": "true",
    "h4_disable_all": "true",
    "h5_scroll_kept": "true",
    "h6_nav_and_page": "true",
    "h6_structured_matches_file": "true",
    "h6_toml_no_loss": "true",
    "h6_args_roundtrip": "true",
    # ---- 第 7 轮新增：真实点击开关（不绕开 onclick）+ errText 可读性 ----
    "h6b_switch_found": "true",
    "h6b_switch_ok": "true",
    "h6b_err_toasts": "0",
    "h6b_no_object_object": "true",
    # ---- 第 8 轮：-txt 勾选项 ----
    "h6c_txt_preset_found": "true",
    "h6c_txt_has_hint": "true",
    "h6c_start_unchecked": "true",
    "h6c_txt_added": "true",
    "h6c_kept_w": "true",
    "h6c_sync_back": "true",
    "et_plain": "true",
    "et_422_cn": "true",
    "et_422_arr": "true",
    "et_no_object_object": "true",
    "et_error_obj": "true",
    "et_null": "true",
    "h7_theme_bg_changed": "true",
    "h7_theme_persisted": "true",
    "h8_bad_label_rejected": "true",
    "h8_rename_entry": "true",
    # ---- 第 8 轮新增（I1–I5）----
    "i1_scroll_class": "true",
    "i1_body_overflow": "auto",
    "i1_body_scrollable": "true",
    "i1_footer_in_view": "true",
    "i1_last_field": "true",
    "i1_confirm_btn": "true",
    "i1_dirty_after_fill": "false",
    "i1_dirty_after_edit": "true",
    "i1_confirm_asked": "1",
    "i1_cancel_keeps_open": "true",
    "i1_cancel_closes": "true",
    "i2_theme_btn": "true",
    "i2_theme_btn_pos": "true",
    "i2_svg_count": "2",
    "i2_icon_matches": "true",
    "i2_click_toggle": "true",
    "i2_persisted_ok": "true",
    "i2_no_dup_select": "true",
    "i3_note_btn": "true",
    "i3_note_written": "东日",
    "i3_card_shows_note": "true",
    "i3_detail_note_btn": "true",
    "i3_note_cleared": "true",
    "i3_card_note_gone": "true",
    "i4_kind": "loader",
    "i4_scopes_empty": "EMPTY",
    "i4_pack_found": "true",
    "i4_loader_badge": "true",
    "i4_switch_ok": "true",
    "i4_no_restore_scope": "true",
    "i4_empty_ok": "false",        # 空 loader/ 档案必须被拒绝
    "i5_mod_select": "true",
    "i5_has_none": "true",
    "i5_lists_all_dirs": "true",
    "i5_default_mod": "Alpha",
    "i5_scope_linked": "true",
    "i5_after_none": "EMPTY",
    "i5_none_selected": "true",
    "i5_baseline_saved": "true",
    # ---- 第 9 轮新增（I6）：关闭「有未保存修改」的标签页必须弹应用内确认框 ----
    # 窗口关闭那条走 WebView2 原生 confirm（自动测不了），但**标签页关闭**走
    # confirmDialog() → showModal() 的纯 DOM 弹窗，可以自动测。
    # i6_close_409 是前端弹框的触发信号：服务端 /close 对 modified 标签返回 409。
    "i6_tab_open": "true",
    "i6_close_btn": "true",
    "i6_close_409": "409",
    "i6_mod_before": "true",
    "i6_confirm_shown": "true",
    "i6_has_two_btns": "true",
    "i6_cancel_keeps_open": "true",       # 答「取消」→ 标签仍在
    "i6_cancel_keeps_modified": "true",   # 且未保存状态不丢
    "i6_ok_btn2": "true",
    "i6_confirm_closes": "true",          # 答「确定」→ 标签真被关掉
    "i6_backend_closed": "true",          # 后端侧也真关了（不是只删前端 Map）
}

# 只要求「不是空/不是异常」的断言
NONEMPTY = [
    "meta_datadir", "d2r_display", "versions_big", "settings_hint_text",
    "status_engine", "mod_cfg_name",
]

# 数值下限断言（真实环境下的量化要求）。这些是真正抓到过缺陷的断言：
# 只填过旧设置 d2r_root 的机器上，模组范围曾经完全不被发现。
MIN = {
    "settings_scope_rows": 3,       # 真实目录下应发现 全局 + 两个模组
    "plugin_rows": 10,
    "file_rows": 10,
    "cards": 1,
    "json_cards": 1,
    "mod_cfg_cards": 1,
    "versions_src_items": 4,        # A1 的四个来源都要显示
    "versions_mod_table_rows": 2,   # A6 模组版本表（模组范围被发现才非空）
    "snap_modal_scopes": 3,
    "pack_modal_scopes": 3,
    # ---- 第 6 轮新增 ----
    # 注意：这里只要求「至少 1 份」，不写死 2 —— 档案数是**用户环境**决定的，
    # 用户删掉档案后写死 2 会变成假失败（2026-10-05 实测：versions/ 只剩 1.2.0-beta）。
    # 「每一份都点到了」由 MUST 的 h2_pack_detail_all_ok（h2Ok === 卡片数）保证。
    "h2_packs_checked": 1,
    "h3_author_sources_n": 1,       # 送翻译的原文列表必须非空（否则 H3 断言空转）
    "h4_disabled_count": 30,        # 沙盒全关后 disabled 计数（沙盒有 34 个）
    "h5_scroll_top": 400,           # 点第 30 个开关后 scrollTop 必须 ≥400
    "h6_toml_diff": 1,              # 改一项后只允许 1 行不同
    # ---- 第 8 轮 ----
    "i5_mod_opts_n": 3,              # （不启用）+ Alpha + Beta
}

# 字符串集合断言：期望包含这些子串
CONTAINS = {
    "scope_options": ["global", "NewWang"],
    # ---- 第 6 轮新增 ----
    "h1_quote_actual": ["'"],                 # 含单引号的路径必须逐字符原样打开
    "h1_weird_actual": ["#", "%"],            # 含空格/CJK/#/% 的路径也要原样打开
    "h4_folder_versions": ["versions"],
    "h4_folder_snapshots": ["snapshots"],
    "h7_bg_light": ["245, 246, 250"],         # #f5f6fa
    "h8_bad_label_detail": ["U+FFFD"],        # 可读中文原因
    # ---- 第 8 轮 ----
    "i1_confirm_msg": ["未保存"],             # 脏检查的提问必须是中文且说清后果
    "i4_switch_steps": ["restore-loader"],    # 只换三件套那一档必须有这一步
    "i4_empty_errors": ["三件套"],            # 空档案的报错要点名三件套
    "i5_mod_opts": ["Alpha", "Beta"],         # Beta 无 d2rloader\ 也必须列出
    "i6_confirm_msg": ["未保存"],             # 确认框必须说清「有未保存的修改」
}

# 需要打印实际取值的「新断言键」（报告用）
NEW_KEYS = [
    "h1_config_path_actual", "h1_tree_actual", "h1_quote_actual",
    "h1_weird_actual",
    "h1_search_toggle_got", "h1_search_config_got",
    "h2_packs_checked", "h2_packs_detailed_ok", "h2_bad_pack_found",
    "h3_override_display", "h3_override_source", "h3_author_sources_n",
    "h3_author_sources",
    "h4_folder_plugin", "h4_folder_config", "h4_folder_versions",
    "h4_folder_snapshots", "h4_enabled_before", "h4_disabled_after",
    "h4_disabled_count",
    "h5_set_readback", "h5_rows", "h5_scroll_top",
    "h6_nav_count", "h6_structured_value", "h6_toml_diff", "h6_args_text",
    "h6b_switch_idx", "h6b_err_text", "h6b_ok_text", "h6b_switch_value",
    "h6c_args_actual",
    "h7_bg_dark", "h7_bg_light", "h7_system_resolve", "h7_attr_after_reload",
    "h7_bg_after_reload",
    "h8_bad_label_detail", "h8_rename_btn", "h8_bad_pack_path",
    # ---- 第 8 轮 ----
    "i1_box_maxh", "i1_win_h", "i1_body_overflow", "i1_confirm_msg",
    "i2_theme_now", "i2_click_after", "i2_persisted",
    "i3_target", "i3_card_note",
    "i4_switch_steps", "i4_empty_errors",
    "i5_mod_opts", "i5_mod_opts_n", "i5_cur_default", "i5_default_mod",
    "i5_after_none", "i5_baseline_saved",
    # ---- 第 9 轮 ----
    "i6_confirm_msg",
]


# --------------------------------------------------------------------------
# 沙盒构造
# --------------------------------------------------------------------------
def _w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def _wb(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def _head2(path):
    try:
        with open(path, "rb") as f:
            return f.read(2)
    except OSError:
        return b""


def _read_bool(path):
    """直接从文件读 display_item_levels 的值（供「结构化视图 === 文件值」比对）。"""
    from configview import config_model as cm
    with open(path, "r", encoding="utf-8") as f:
        lines, _ = cm.parse(f.read(), "toml")
    for ln in lines:
        if ln.kind == "entry" and ln.key == "display_item_levels":
            return str(ln.value)
    return ""


def build_sandbox():
    """造一个临时沙盒：临时游戏目录 + 临时数据目录。返回各路径。"""
    tmp = tempfile.mkdtemp(prefix="d2rl_e2e_sbx_")
    game = os.path.join(tmp, "game")
    data = os.path.join(tmp, "data")
    g = os.path.join(game, "d2rloader")

    # 三件套（/api/launch 要 exe_exists=True）
    # 初始内容记成常量：I4 要证明「档案里的三件套 ≠ 这份初始安装」，所以不能事后重抄一遍。
    init_loader = {"D2RLoader.exe": b"MZ sandbox loader",
                   "D2RCore.dll": b"MZ sandbox core",
                   "d2rloader.mpq": b"MPQ sandbox"}
    for _n, _b in init_loader.items():
        _wb(os.path.join(game, _n), _b)
    init_sha = {n: hashlib.sha256(b).hexdigest() for n, b in init_loader.items()}

    # 全局 d2rloader.toml（启动页读/写它）
    # ⚠️ 必须含**至少一个布尔项**：启动页的开关（H6b 真实点击断言）只对
    #    vtype == "bool" 的项渲染 .switch。首版 fixture 全是字符串/数组，
    #    导致「找不到开关」把整条断言空转过去。
    toml_text = (
        "# 沙盒 D2RLoader 全局设置\n"
        "[general]\n"
        "# 语言\n"
        'language = "zhCN"\n'
        "\n"
        "[d2rloader]\n"
        "# 启动参数\n"
        'launch_arguments = ""\n'
        "# 默认模组（第 8 轮 I5：启动页下拉改的就是这一行）\n"
        'default_mod = "NewWang"\n'
        "\n"
        "[d2rloader.plugins]\n"
        "# 加载顺序\n"
        'load_order = ["*"]\n'
        "\n"
        "[d2rcore.automap]\n"
        "# 在小地图上显示当前区域名\n"
        "show_area_name = true\n")
    _w(os.path.join(g, "config", "d2rloader.toml"), toml_text)

    # 普通插件配置（H1 基本断言）
    _w(os.path.join(g, "config", "d2rl-tester-p00.toml"), "# p00\nenabled = true\n")
    # 边界：文件名里含单引号 ' 的配置（H1 反向验证）。
    # 注意：normalize_name 把非 [a-z0-9] 一律删掉，所以单引号必须放在「不引入额外字符」
    # 的位置（放中间），否则配置名与插件 stem 归一化后对不上、压根不会被匹配到。
    _w(os.path.join(g, "config", "d2rl-quote'test.toml"), "# quote\nenabled = true\n")
    # 另一个边界：含空格 / CJK / # / % 的配置名
    _w(os.path.join(g, "config", "zzz 空格#1%.toml"), "# weird\nenabled = true\n")

    # plugins/：>=30 个插件（H5 需要点第 30 行）
    for i in range(32):
        _wb(os.path.join(g, "plugins", "d2rl-tester-p%02d.dll" % i), b"MZ tester")
    _wb(os.path.join(g, "plugins", "d2rl-onceonly-ccc.dll"), b"MZ once")
    _wb(os.path.join(g, "plugins", "d2rl-quote-test.dll"), b"MZ quote")

    # 数据目录：settings + versions（含一份名字带 U+FFFD 的档案）+ snapshots
    _w(os.path.join(data, "settings.json"),
       json.dumps({"game_dir": game, "current_scope": "global", "theme": "dark"},
                  ensure_ascii=False, indent=1))
    vdir = os.path.join(data, "versions")
    for name in ("2.0.0-sbx", "2.0.0-bad\ufffd"):
        _w(os.path.join(vdir, name, "manifest.json"), json.dumps(
            {"label": name, "dir_name": name, "kind": "state", "totals": {}},
            ensure_ascii=False))
    os.makedirs(os.path.join(data, "snapshots"), exist_ok=True)

    # H6 无损：单独一份「临时副本」，改一项后做字节级 diff
    h6_text = (
        "# 顶部注释：必须一字不动\n"
        "[general]\n"
        "# 语言设置\n"
        'language = "zhCN"\n'
        "\n"
        "[d2rloader]\n"
        "# 启动参数\n"
        'launch_arguments = "-w"\n'
        "# 显示物品等级（布尔项）\n"
        "display_item_levels = false\n")
    h6copy = os.path.join(tmp, "h6_copy.toml")
    _w(h6copy, h6_text)

    # ---- 第 8 轮 I5：Mods\ 下的模组目录 ----
    # Alpha：有 d2rloader\（has_scope=True → 选中它会联动切换侧栏作用范围）
    # Beta ：**没有** d2rloader\（has_scope=False，但仍是合法的 default_mod）
    # 两者都必须是「Mods\ 下的目录」—— 现有 scopes.discover() 只列含 d2rloader\ 的，
    # 用它当模组清单会漏掉 Beta，这正是新增 /api/mods 的理由。
    _w(os.path.join(game, "Mods", "Alpha", "d2rloader", "config", "d2rloader.toml"),
       "# Alpha 模组层\n[d2rloader]\n# 模组层改这个不生效（官方已锁）\n"
       "display_item_levels = false\n")
    os.makedirs(os.path.join(game, "Mods", "Beta"), exist_ok=True)

    # ---- 第 8 轮 I4：假官方包（三件套内容**刻意**与上面已装的不同）----
    # 用来反证「档案里的三件套来自包内，而不是建档那一刻游戏目录里的现成品」。
    # 官方包的判定只看三个文件名在不在包里（importer.analyze → is_release），
    # 所以内容随便填也能被识别。
    zip_path = os.path.join(tmp, "fake_release.zip")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("D2RLoader.exe", b"MZ PACK loader v9")
        z.writestr("D2RCore.dll", b"MZ PACK core v9")
        z.writestr("d2rloader.mpq", b"MPQ PACK v9")
        # 官方包里的默认 d2rloader.toml（导入后会被存为「出厂基线」）
        z.writestr("d2rloader/config/d2rloader.toml",
                   "# 官方包默认\n[d2rloader]\nmax_level = \"99\"\n")

    # ---- 第 8 轮 I4②：空 loader/ 的档案（切换必须报错，不许静默假成功）----
    # 三件套名单从引擎取，避免测试里再抄一份常量（抄一份就会漂移）。
    from configview.importer import RELEASE_FILES
    epack = os.path.join(data, "versions", "empty-loader-sbx")
    os.makedirs(os.path.join(epack, "loader"), exist_ok=True)
    _w(os.path.join(epack, "manifest.json"), json.dumps(
        {"schema": 1, "kind": "loader", "label": "empty-loader-sbx",
         "dir_name": "empty-loader-sbx", "note": "", "created_at": "2026-01-01T00:00:00",
         "loader": {"files": {}, "missing": list(RELEASE_FILES)},
         "scopes": {}, "totals": {"files": 0, "bytes": 0}},
        ensure_ascii=False))

    return {"tmp": tmp, "game": game, "data": data,
            "h6copy": h6copy, "h6_orig": h6_text,
            "zip_path": zip_path, "toml_orig": toml_text, "epack": epack,
            "init_sha": init_sha,
            # I5 的 diff 基线：由浏览器在改写**之前**另存到此路径（见 _e2e.html）。
            # 不能用 toml_orig —— H6b 早就改过同一份文件的另外两行了。
            "i5base": os.path.join(tmp, "i5_baseline.toml")}


# --------------------------------------------------------------------------
# 服务与浏览器
# --------------------------------------------------------------------------
def free_port(start=17400, end=17460):
    for p in range(start, end):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    raise RuntimeError("没有可用端口")


def start_server(port):
    import uvicorn
    from web.api import app as api_app
    cfg = uvicorn.Config(api_app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(cfg)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(60):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return server
        time.sleep(0.25)
    raise RuntimeError("服务未在 15s 内就绪")


def find_chrome():
    for p in CHROME_CANDIDATES:
        if os.path.isfile(p):
            return p
    raise RuntimeError("找不到 Chrome / Edge")


def run_e2e(url):
    """跑一次无头 Chrome，把 dump 出来的 DOM 返回。

    ## 为什么每次都用**一次性 profile**（2026-10-05 修，根因见下）

    旧实现复用固定目录 `%TEMP%\\cv_e2e_profile`。Chrome 会把 `app.js` 之类的
    静态资源缓存进那个 profile（实测长到 14MB），于是**改了前端 JS 再跑 E2E，
    测的可能是上一次的旧代码**。实测把 `confirmDialog` 改成不弹后重跑，
    222 项断言**依然全绿**——因为跑的是缓存里的旧 JS；把 profile 移走才转红。

    这跟本项目一直在清理的虚假绿灯是同一类问题，只是藏在测试基础设施里。
    第 6/7/8 轮的 E2E 数字都建立在「跑的应该是最新代码」这个**没有保证**的前提上。

    修法（三层，从根到辅）：
      1. `mkdtemp` 一次性 profile —— 根本措施，跨次运行不可能命中缓存
      2. `--incognito` —— 同一次运行内的两段（real / sandbox）也不共享缓存
      3. `--disk-cache-size=0` —— 兜底，禁止落盘缓存
    另加 `--disable-application-cache` 挡 HTTP 层缓存（实测 StaticFiles 未设
    Cache-Control，Etag/Last-Modified 仍可能让 Chrome 自行决定复用）。

    **为什么用 `atexit` 而不是 `try/finally`**：中途抛异常时 `finally` 虽也会执行，
    但 `sys.exit` / 被 kill 等路径不保证；而 `atexit` 覆盖面更广
    （与 `tests/test_statepack.py:90` 记的教训一致）。
    """
    chrome = find_chrome()
    prof = tempfile.mkdtemp(prefix="cv_e2e_prof_")
    atexit.register(shutil.rmtree, prof, ignore_errors=True)
    cmd = [chrome, "--headless=new", "--disable-gpu", "--no-first-run",
           "--no-default-browser-check", "--user-data-dir=" + prof,
           "--incognito",
           "--disk-cache-size=0",
           "--disable-application-cache",
           "--virtual-time-budget=120000", "--dump-dom", url]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=300)
    return r.stdout or ""


def parse_dom(dom):
    m = re.search(r"RESULT\|\|(.*?)</div>", dom, re.S)
    if not m:
        return None
    raw = m.group(1).replace("<br>", "\n")
    res = {}
    for it in raw.split("||"):
        if "=" not in it:
            continue
        k, _, v = it.partition("=")
        res[k.strip()] = v.strip()
    return res


# --------------------------------------------------------------------------
def main():
    from web import api

    real_data = os.path.join(os.environ.get("APPDATA", ""), "D2RLoader管理器")
    if not os.path.isdir(real_data):
        print("找不到真实数据目录：", real_data)
        return 1

    # 规则 2：翻译缓存必须一起隔离 —— state.translator 是用真实 CACHE_PATH 构造的，
    # 只改 DATA_DIR 不够，会把用户真实翻译缓存清空/污染（本项目已踩过）。
    api.state.translator.cache_path = os.path.join(
        tempfile.gettempdir(), "d2rl_e2e_cache.json")
    api.state.translator.cache = {}
    api.OPEN_STUB = None

    port = free_port()
    server = start_server(port)
    sb = None
    bad = []
    try:
        # ---------- 第 1 段：真实数据目录（只读） ----------
        api.DATA_DIR = real_data
        api.SETTINGS_PATH = os.path.join(real_data, "settings.json")
        api.state._pm_cache.clear()
        api.state.tabs.clear()
        print(f"=== [1/2] 真实数据段（只读）：{real_data}")
        dom1 = run_e2e(f"http://127.0.0.1:{port}/_e2e.html?mode=real")
        res1 = parse_dom(dom1)
        if res1 is None:
            print("  ✗ 真实段没产出 RESULT —— 界面多半没跑起来")
            print("  DOM 片段：", dom1[:600].replace("\n", " "))
            return 1

        # ---------- 切到沙盒 ----------
        sb = build_sandbox()
        h6bool = _read_bool(sb["h6copy"])
        api.DATA_DIR = sb["data"]
        api.SETTINGS_PATH = os.path.join(sb["data"], "settings.json")
        api.state.settings = {**api.DEFAULT_SETTINGS, "game_dir": sb["game"],
                              "current_scope": "global", "theme": "dark"}
        api.state.translator.settings = api.state.settings
        api.state._pm_cache.clear()
        api.state.tabs.clear()
        print(f"=== [2/2] 沙盒段（可写，临时目录）：{sb['tmp']}")
        url2 = (f"http://127.0.0.1:{port}/_e2e.html?mode=sandbox"
                f"&h6toml={urllib.parse.quote(sb['h6copy'])}&h6bool={h6bool}"
                f"&relzip={urllib.parse.quote(sb['zip_path'])}"
                f"&emptypack={urllib.parse.quote(sb['epack'])}"
                f"&i5base={urllib.parse.quote(sb['i5base'])}")
        # H3「作者名不进翻译原文」要确定化：把外部翻译引擎替换成本地桩。
        # 否则本项目「不联网」的定位下 translate_batch 会失败返回空列表，
        # 断言变成空转（translated_sources 恒空 → 恒「不含作者」）。只影响沙盒段。
        real_tb = api.state.translator.translate_batch
        api.state.translator.translate_batch = \
            lambda texts, **kw: {t: "中:" + t for t in texts}
        try:
            dom2 = run_e2e(url2)
        finally:
            api.state.translator.translate_batch = real_tb
        res2 = parse_dom(dom2)
        if res2 is None:
            print("  ✗ 沙盒段没产出 RESULT —— 界面多半没跑起来")
            print("  DOM 片段：", dom2[:600].replace("\n", " "))
            return 1

        # 合并两段结果（键基本不重叠；同名键以沙盒段为准）
        res = dict(res1)
        res.update(res2)

        print("-" * 64)
        for k in sorted(res):
            print(f"  {k} = {res[k][:170]}")
        print("-" * 64)
        print(">> 第 6 轮新断言的实际取值：")
        for k in NEW_KEYS:
            if k in res:
                print(f"   {k} = {res[k][:120]}")
        print("-" * 64)

        if "EXCEPTION" in res:
            bad.append(f"页面抛异常：{res['EXCEPTION'][:200]}")
        for k, want in MUST.items():
            got = res.get(k)
            if got is None:
                bad.append(f"[{k}] 没产出（断言未执行到）")
            elif got != want and not got.startswith(want):
                bad.append(f"[{k}] 期望 {want}，实际 {got[:80]}")
        for k in NONEMPTY:
            if not res.get(k):
                bad.append(f"[{k}] 为空")
        for k, lo in MIN.items():
            got = res.get(k)
            try:
                n = int(got)
            except (TypeError, ValueError):
                bad.append(f"[{k}] 不是数字：{got!r}")
                continue
            if n < lo:
                bad.append(f"[{k}] 期望 ≥ {lo}，实际 {n}")
        for k, subs in CONTAINS.items():
            got = res.get(k) or ""
            for sub in subs:
                if sub not in got:
                    bad.append(f"[{k}] 缺少 {sub!r}：{got[:80]}")

        # ---------- 浏览器读不到文件字节，这两项用 Python 兜底 ----------
        pdir = os.path.join(sb["game"], "d2rloader", "plugins")
        names = os.listdir(pdir)
        no_dll = not any(n.lower().endswith(".dll") for n in names)
        mz_ok = all(_head2(os.path.join(pdir, n)) == b"MZ"
                    for n in names
                    if "." not in n and os.path.isfile(os.path.join(pdir, n)))
        print(f">> [Python 兜底] 全部关闭后 plugins/ 无 .dll = {no_dll}；"
              f"每个插件头两字节 MZ = {mz_ok}")
        if not (no_dll and mz_ok):
            bad.append(f"[h4_disable_all/字节] 无.dll={no_dll} MZ={mz_ok}")

        cur = open(sb["h6copy"], "r", encoding="utf-8").read()
        olines = sb["h6_orig"].splitlines()
        clines = cur.splitlines()
        diffs = [(i, a, b) for i, (a, b) in enumerate(zip(olines, clines))
                 if a != b]
        only_target = (len(olines) == len(clines) and len(diffs) == 1
                       and "display_item_levels" in diffs[0][1])
        print(f">> [Python 兜底] h6 副本改动行数 = {len(diffs)}（应=1 且是 "
              f"display_item_levels 行）-> only_target={only_target}")
        for i, a, b in diffs:
            print(f"     L{i + 1}: {a!r} -> {b!r}")
        if not only_target:
            bad.append(f"[h6_toml_no_loss/字节] 字节级 diff 不符（改了 {len(diffs)} 行）")

        # ---------- 第 8 轮：浏览器读不到文件字节，这几项用 Python 兜底 ----------
        # ① I4 核心反证：档案里的三件套必须来自**包内**，而不是建档那一刻游戏目录里的
        #    现成品。旧实现正是这里取错了源 —— 每份档案都存成同一份，「切换」＝换成它
        #    自己，所以点多少次版本都不变。
        def _sha_file(p):
            if not os.path.isfile(p):
                return None
            h = hashlib.sha256()
            with open(p, "rb") as f:
                for b in iter(lambda: f.read(1 << 20), b""):
                    h.update(b)
            return h.hexdigest()

        with zipfile.ZipFile(sb["zip_path"]) as z:
            pkg_sha = {n: hashlib.sha256(z.read(n)).hexdigest()
                       for n in ("D2RLoader.exe", "D2RCore.dll", "d2rloader.mpq")}

        lpack = lman = None
        vroot = os.path.join(sb["data"], "versions")
        for name in (sorted(os.listdir(vroot)) if os.path.isdir(vroot) else []):
            mp = os.path.join(vroot, name, "manifest.json")
            if not os.path.isfile(mp):
                continue
            try:
                with open(mp, "r", encoding="utf-8") as f:
                    mm = json.load(f)
            except Exception:
                continue
            if mm.get("label") == "9.9.9-sbx":
                lpack, lman = os.path.join(vroot, name), mm
                break

        if not lpack:
            bad.append("[i4] 沙盒里没找到 9.9.9-sbx 档案（导入没成功）")
        else:
            same_as_pkg = True
            diff_installed = True
            for n, want in pkg_sha.items():
                got = _sha_file(os.path.join(lpack, "loader", n))
                if got != want:
                    same_as_pkg = False
                # 与**沙盒初始安装**比，而不是与"此刻游戏目录里的"比 ——
                # 浏览器侧已经把这份档案切上去了，此刻两者本来就该相同，拿它当基准是自证。
                if got == sb["init_sha"][n]:
                    diff_installed = False
            print(f">> [Python 兜底] I4 档案三件套 SHA-256 == 包内成员 = {same_as_pkg}"
                  f"；!= 沙盒初始安装 = {diff_installed}")
            print(f">> [Python 兜底] I4 包内 D2RLoader.exe = {pkg_sha['D2RLoader.exe'][:16]}"
                  f"；档案里 = {str(_sha_file(os.path.join(lpack, 'loader', 'D2RLoader.exe')))[:16]}"
                  f"；已装 = {str(_sha_file(os.path.join(sb['game'], 'D2RLoader.exe')))[:16]}")
            if not same_as_pkg:
                bad.append("[i4_sha_matches_pack] 档案里的三件套不来自包内（取源仍然错）")
            if not diff_installed:
                bad.append("[i4_sha_differs_installed] 档案三件套与已装的相同（切换会等于没换）")
            no_scopes = (not os.path.isdir(os.path.join(lpack, "scopes"))
                         and lman.get("scopes") == {})
            print(f">> [Python 兜底] I4 档案无 scopes/ 且 manifest.scopes 为空 = {no_scopes}")
            if not no_scopes:
                bad.append("[i4_no_scopes] 「仅三件套」档案里仍有配置层")
            # 切换之后，已装 exe 的指纹必须变成档案里那份 —— 这才是「版本真的变了」
            now_exe = _sha_file(os.path.join(sb["game"], "D2RLoader.exe"))
            pack_exe = _sha_file(os.path.join(lpack, "loader", "D2RLoader.exe"))
            changed = now_exe == pack_exe == pkg_sha["D2RLoader.exe"]
            print(f">> [Python 兜底] I4 切换后已装 exe 指纹 == 档案里的 = {changed}")
            if not changed:
                bad.append("[i4_switch_changed_exe] 切换后 exe 指纹没变成档案里的（版本没真变）")

        # ② I5：全局 toml 的 default_mod 必须「只改那一行」地改。
        #    基线用浏览器在**动手前另存**的副本（sb["i5base"]），不用建档时的原文 ——
        #    H6b 早就改过同一份文件的另外两行，拿旧原文比就分不清是谁动的了。
        gtoml = os.path.join(sb["game"], "d2rloader", "config", "d2rloader.toml")
        with open(gtoml, "r", encoding="utf-8") as f:
            cur_txt = f.read()
        if os.path.isfile(sb["i5base"]):
            with open(sb["i5base"], "r", encoding="utf-8") as f:
                base_txt = f.read()
        else:
            base_txt = sb["toml_orig"]
            print(">> [Python 兜底] ⚠ 浏览器没另存到基线文件，退回建档原文做 diff")
        o5 = base_txt.splitlines()
        c5 = cur_txt.splitlines()
        d5 = [(i, a, b) for i, (a, b) in enumerate(zip(o5, c5)) if a != b]
        only_mod = (len(o5) == len(c5) and len(d5) == 1
                    and "default_mod" in d5[0][1] and "default_mod" in d5[0][2])
        c_o = sum(1 for x in o5 if x.strip().startswith("#"))
        c_c = sum(1 for x in c5 if x.strip().startswith("#"))
        print(f">> [Python 兜底] I5 相对「动手前基线」改动 {len(d5)} 行"
              f"（应=1 且是 default_mod 行）；注释行 {c_o} -> {c_c}；"
              f"总行数 {len(o5)} -> {len(c5)}")
        for i, a, b in d5:
            print(f"     L{i + 1}: {a!r} -> {b!r}")
        if not only_mod:
            bad.append(f"[i5_default_mod_byte_diff] 字节级 diff 不符（改了 {len(d5)} 行，"
                       f"应只改 default_mod 一行）")
        if c_o != c_c:
            bad.append("[i5] 改 default_mod 时把注释行也动了")

        # ---------- 守卫：E2E 绝不能复用固定 profile（否则测到缓存里的旧 JS）----------
        # 回归自 2026-10-05 修的缓存缺陷：旧实现用固定 %TEMP%\cv_e2e_profile，
        # Chrome 把 app.js / style.css 缓存进去（实测长到 14MB），于是改了前端再跑
        # E2E，测的可能是上一次的旧代码 —— 实测把 confirmDialog 改坏后 222 项仍全绿。
        # 修法是 run_e2e() 每次 mkdtemp 一次性 profile。这里把「不许退回固定路径」
        # 钉成断言，否则将来有人图省事改回固定目录，缓存缺陷会静默复发。
        _src = run_e2e_source()
        if not _src:
            bad.append("[e2e_profile] 取不到 run_e2e 源码，缓存守卫无法生效")
        else:
            if "cv_e2e_profile" in _code_only(_src):
                bad.append("[e2e_profile] run_e2e 里又出现了固定 profile 路径 "
                           "cv_e2e_profile —— 会重新引入「测到旧 JS」的缓存缺陷")
            if "mkdtemp" not in _src:
                bad.append("[e2e_profile] run_e2e 没用 mkdtemp 建一次性 profile")
            for flag in ("--incognito", "--disk-cache-size=0"):
                if flag not in _src:
                    bad.append(f"[e2e_profile] run_e2e 缺少兜底参数 {flag}")
            if "atexit.register(shutil.rmtree" not in _src:
                bad.append("[e2e_profile] 一次性 profile 没用 atexit 清理"
                           "（中途抛异常会在 %TEMP% 堆残留）")
        fixed_prof = os.path.join(tempfile.gettempdir(), "cv_e2e_profile")
        if os.path.isdir(fixed_prof):
            bad.append(f"[e2e_profile] 旧固定 profile 仍存在：{fixed_prof}"
                       "（说明还有别处在用它）")

        print(f"\n共断言 {len(res)} 项；硬性断言失败 {len(bad)} 项")
        for b in bad:
            print("  ✗ " + b)
        if bad:
            print("\n================= UI E2E 失败 =================")
            return 1
        print("\n================= UI E2E 全部通过 =================")
        return 0
    finally:
        server.should_exit = True
        # 收尾：恢复本进程内的真实 CACHE_PATH 指向（避免影响同进程后续测试），并删沙盒
        try:
            api.state.translator.cache_path = os.path.join(
                _ROOT, "translate_cache.json")
        except Exception:
            pass
        if sb:
            shutil.rmtree(sb["tmp"], ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
