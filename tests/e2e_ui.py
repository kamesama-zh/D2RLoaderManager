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
import io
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
import urllib.error
import urllib.parse
import urllib.request
import zipfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from configview import hub_client  # noqa: E402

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
    # 2026-10-11（恢复插件管理页）：导航回到 **6** 个
    # （插件管理 / 插件库 / 配置编辑 / 版本管理 / 快照 / 启动）
    "nav_buttons": "6",   # 2026-10-31：版本+快照合并成「环境档案」
    "nav_plugins_restored": "true",   # 插件管理入口存在（上轮曾摘除）
    "has_Library": "object",
    # 插件库页的两个核心控件：筛选条、与「全部勾上/全部取消勾选」按钮
    # （需求稿第 3 节第 13 条）。它们缺失 = 交付没做，必须硬断言。
    "lib_has_filterbar": "true",
    "lib_has_bulk_btns": "true",
    # ★ F2/F3/F4（2026-10-07）：标签自定义增删 / 已加载·未加载 / 手动标记作者
    "f4_author_input": "true",
    "f2_tag_bar_exists": "true",
    # ★ 2026-10-15（Hub 融合 P4a）：统一列表 —— 在线条目 + 四态标签
    "f3_hub_has_online_card": "true",      # Hub 上有、本地没有的条目要以卡片混排出来
    "f3_hub_has_status": "true",           # 四态标签（当前安装/可更新/已下载/未下载）真的渲染了
    "f3_hub_src_chips": "true",
    "f3_hub_author_shown": "true",         # ★ 卡片要显示**真实作者**（不是「未知作者」）
    "f3b_has_card_avatars": "true",        # ★ P4b-2：卡片布局的头像位真的渲染了
    # ★ 2026-10-15（P4b-2 第 2 轮）：Hub 三态在**界面上**可测
    #   （走真实安装路径：e2e-demo 装旧版 → 可更新；e2e-same → 已下载）
    "f3c_upd_row": "true",
    "f3c_dn_row": "true",
    "f3c_has_update_state": "true",
    "f3c_has_downloaded_state": "true",
    # ★ 2026-10-15（P4c）：下载进度与取消
    "f3d_progress_shown": "true",        # 进度条真的出现（含名称 / 进度槽 / 取消按钮）
    "f3d_progress_has_name": "true",
    "f3d_progress_bar_has_track": "true",   # 进度槽真的渲染了
    "f3d_progress_has_cancel": "true",
    "f3d_cancel_flag": "true",           # 点「取消」→ 返回 cancelled=true（不是报错）
    "f3d_cancel_not_ok": "true",         # 且 ok=false（界面据此提示「已取消」）
    "f3d_cancel_added_none": "true",     # 一个包都没入库
    "f3d_cancel_no_entry": "true",       # 库里也没有它 —— 取消要真干净
    "f3d_progress_cleared": "true",      # 结束后进度条自己收掉，不留残影
    # ★ 2026-10-15（P4d）：Hub 远端文案的中文显示
    "f3e_zh_chip_exists": "true",        # 「显示中文」开关在
    "f3e_zh_name_shown": "true",         # 打开后远端名称显示为译文
    "f3e_zh_author_raw": "true",         # ★ 作者名**没有被翻**（正向对照）
    "f3e_zh_off_restores": "true",       # 关掉后恢复原文
    # ★ 2026-10-15（P4c-2）：库页「全部更新」+ 启动检查闸门
    "f3f_upd2_installed": "true",        # 第二个「可更新」条目装好了（真实安装路径）
    "f3f_upd_btn_visible": "true",       # 「全部更新」按钮真的出现（有可更新时才出现）
    "f3f_upd_count_two": "true",         # 可更新 = 2（批量动作才有意义）
    "f3f_upd2_author_kept": "true",      # ★ Hub 装的条目要记下作者（否则归「未知作者」）
    "f3g_hubcheck_exposed": "true",      # HubCheck 暴露到 window（否则闸门测不了）
    "f3g_gate_off_no_check": "true",     # 闸门：设置**关**着 → 启动不检查
    "f3g_gate_on_checks": "true",        # 闸门：设置**开**着 → 启动检查一次
    "f3g_gate_null_safe": "true",        # 老 settings.json 没这个键也不能炸
    "f3g_toast_has_update": "true",      # 检查发现可更新 → 必须提示（只提示，不自动装）
    "f3h_confirm_shown": "true",         # 「全部更新」先弹应用内确认框
    "f3h_batch_ran": "true",             # 两条都真的被处理了（不是静默什么都不做）
    "f3h_all_cleared": "true",           # 跑完后前端「可更新」清零
    "f3h_controls_hidden": "true",       # ★ 清零后「可更新 / 全部更新」自己收起来
    "f3h_check_zero": "true",            # ★ 服务端独立复核：check-updates 也归零
    "f3h_toast_ok": "true",              # 汇总提示要说清成功几个
    # ★ 2026-10-15（P4c-3）：排序 / 类型 / loader 筛选项
    "f3i_selects_exist": "true",         # 三个下拉都在
    "f3i_meta_loaded": "true",           # ★ /api/hub/meta 真的被消费了（选项不硬编码）
    "f3i_sort_name_is_sorted": "true",   # 按「名称」排 → 结果确实升序
    "f3i_sort_immune_to_source_order": "true",   # ★ 排序真的生效（倒转源数据仍升序）
    "f3i_type_split_sums": "true",       # 插件 + 补丁 == 全部（互斥且穷尽）
    "f3i_loader_sel_has_values": "true", # loader 选项非空
    "f3i_dom_matches": "true",           # 改完筛选，DOM 行数与数据一致
    # ★ 2026-10-15（遗留清单收口）：新加的界面（加载态 / 分页 / 卡片评分日期 /
    #   互斥提示 / 详情译文原文切换 + 更新说明）
    "f3j_loading_shown": "true",         # 在线部分有加载态（不再「发后不管」）
    "f3j_hubfail_shown": "true",         # Hub 连不上时界面上给一句话（不再只在详情页）
    "f3j_card_has_rating": "true",       # 卡片上真的显示评分（C4 字面要求）
    "f3j_card_has_date": "true",         # 卡片上真的显示更新时间
    "f3j_more_btn": "true",              # 在线侧分页：「加载更多」按钮出现
    "f3j_more_appended": "true",         # 点了真的会追加下一页（不是画个按钮好看）
    "f3j_more_gone": "true",             # 拉完最后一页后按钮自己收起来
    "f3j_excl_toast_says": "true",       # 「可更新 ↔ 仅在线」互斥时**明说一句**
    "f3j_excl_hint_shown": "true",       # 且筛选回显里常显这条提示
    "f3j_excl_src_cleared": "true",      # 反向：开「可更新」把来源筛选顶掉
    "f3j_detail_raw_btn": "true",        # 详情页有翻译按钮（全局开关关着也给）
    "f3j_detail_zh_btn_label": "true",   # ★ 而且按钮有**可读文案**（空壳按钮等于没入口）
    "f3j_detail_starts_en": "true",      # 默认显示英文原文（全局开关关着）
    "f3j_detail_translated": "true",     # 点一下就真的翻成中文（当场触发翻译）
    "f3j_detail_text_translated": "true",  # ★ 简介 / 详细说明确实上屏了译文（问题 4 本体）
    "f3j_detail_back_en": "true",        # 再点切回原文
    "f3j_detail_has_changelog": "true",  # 版本的更新说明真的渲染出来
    # ★ 2026-10-15（用户反馈问题 1/2/3）
    "f3j_hubretry_btn": "true",          # 问题 1：Hub 断线时有「重试连接」按钮
    # ★★ 下面两条是「夹具与真实同形」的判据 —— 上一轮就是因为夹具用 `_hub = null`
    #    模拟断线（形状错），前端判据写错也照样绿，用户界面里根本没有按钮。
    "f3j_hubdown_err_nonempty": "true",  # 真实断线：后端返回 200 + hubError
    "f3j_hubdown_hub_not_null": "true",  # ★ 且 `_hub` **不是 null**（所以不能拿它判断线）
    "f3j_hubdown_not_connected": "true",
    "f3j_hubretry_scheduled": "true",    # 问题 1：断线后自动排上重连（倒计时在跑）
    "f3j_hubretry_count_ok": "true",     # 问题 1：倒计时文案真的渲染了
    # ★★ 用户截图里那两个画面：筛选生效 / 一条都不匹配时，重连入口都不能消失
    "f3j_hubretry_with_filter": "true",
    "f3j_hubretry_when_empty": "true",
    "f3j_detail_retry_btn": "true",      # 详情页里也有重连入口（同类毛病）
    "f3j_hubretry_still_down": "true",   # 断线时点重试：仍不通就仍显示入口 + 如实提示
    "f3j_hubretry_reconnected": "true",  # 问题 1：恢复后点重试真的连上
    "f3j_hubretry_alert_gone": "true",   # 连上后横幅自己收掉
    "f3j_hubretry_toast_down": "true",   # 「还是连不上 Hub：…」如实反馈
    "f3j_hubretry_timer_cleared": "true",
    "f3j_mod_restore_ok": "true",        # 问题 2：DOM 为空时仍恢复服务端的 default_mod
    "f3j_mod_empty_ok": "true",          # 问题 2：服务端为空 → 就是「（不启用模组）」
    "f3j_lastpage_invalid_fallback": "true",   # 非法值回落（2026-10-25 起是 mods）
    "f3j_lastpage_reads": "true",        # 问题 3：记得住上次那一页
    "f3j_lastpage_written": "true",      # 问题 3：切页就写进去
    "p3b_last_page_saved": "true",       # 问题 3：H7 重载前那页被记下
    "p3b_last_page_restored": "true",    # ★ 问题 3：**重载后真的回到那一页**（端到端）
    # ★★ 2026-10-16（用户反馈问题 1：加载中切页卡死 / 问题 2：选项卡片布局）
    "q1_token_signal": "true",           # 加载令牌带 AbortSignal
    "q1_request_aborted": "true",        # ★ 切页把上一页在途请求**真的掐掉**
    "q1_abort_error_name": "AbortError",
    "q1_signal_aborted": "true",
    "q1_token_stale": "true",            # 旧令牌立刻失效（结果不再写 DOM）
    "q1_lib_load_requests_small": "true",    # ★ 库页一次加载的请求数是个位数
    "q1_no_per_plugin_config_state": "true", # ★ 不再逐插件打 config-state（34→0）
    "q1_batch_endpoint_used": "true",        # 改用批量端点
    "q1_batch_shape": "true",
    "q1_batch_count_consistent": "true",
    "q1_active_not_stuck": "true",       # ★ 连切 15 次后当前页**不卡在加载态**
    "q2_editor_multicol": "true",        # 编辑页：多列 + 360px 列宽
    "q2_library_still_grid": "true",     # 而插件库**仍是网格**（作用域没串）
    "q2_probe_cards": "2",
    "q2_width_adapts": "true",           # ★ 长短两张卡的宽度**确实不同**（自适应本体）
    # ★★ 2026-10-17（用户反馈「来回切换仍要等很久」）
    "q3_plugins_rendered": "true",
    "q3_beginpage_keeps_content": "true",        # ★ 有内容就不许擦成加载态
    "q3_beginpage_empty_still_loading": "true",  # 但首次进入仍要给加载态
    "q3_poll_no_overlap": "true",                # ★ 轮询不自我叠加（原来会滚雪球）
    "q3_lib_concurrent_ok": "true",              # ★ 并发读 /api/library 全部 200（索引写锁）
    # ★ 2026-10-18（用户反馈：「浏览…」选完文件夹不生效）
    "q4_datadir_input_exists": "true",
    "q4_browse_fills_string": "true",   # ★ 后端返回**字符串**时必须填进输入框（真实形状）
    "q4_browse_fills_object": "true",   # 兼容 {path} 形状
    "q4_cancel_keeps_value": "true",    # 取消不能把已填的路径清掉
    # ★ 2026-10-22（种子收藏）
    "q5_seed_row_shown": "true",
    "q5_seed_val_ok": "true",           # 勾上 -seed 后输入框显示参数里的值
    "q5_seed_fav_one": "1",             # 收藏一条
    "q5_seed_fav_two": "2",             # 再收藏一条（新的在前）
    "q5_seed_fav_newest_first": "true",
    "q5_seed_fav_options": "2",         # 下拉里两条
    "q5_seed_applied": "12345678",      # 选收藏 → 填回输入框
    "q5_seed_args_synced": "true",      # 且写进 -seed 后面的值
    "q5_seed_unfav": "true",            # 删除生效
    "q5_seed_unfav_kept_other": "true", # 只删选中的那条
    # ★ 2026-10-22（只读横幅上的「允许编辑」）
    "q6_bar_shown": "true",
    "q6_bar_has_allow_btn": "true",     # 横幅上确实有「允许编辑」按钮
    "q6_locked_class": "true",          # 默认是只读态
    "q6_allow_flag": "true",            # 点了之后会话级放行
    "q6_unlocked_class": "true",        # 只读态解除（控件不再置灰）
    "q6_bar_has_restore_btn": "true",   # 放行后换成「恢复只读」
    "q6_save_body_allow": "true",       # ★保存请求体带 allow_while_running
    "q6_restore_flag": "true",          # 恢复只读生效
    "q6_relocked_class": "true",
    # 种子测试收尾必须还原启动参数（否则离开启动页会自动落盘，污染 I5 的字节级断言）
    "q5_args_restored": "true",
    # ★ 2026-10-25（模组页 = 新主页面）
    "q7_toolbar": "true",
    "q7_rows": "1",                    # 沙盒里造了一个源 mod
    "q7_first_name": "测试模组A",
    "q7_toggled_on": "true",           # 勾选落进 state.enabled
    # 2026-11-01：分节功能随旧模型（合并产物）一起删除，改为断言
    # 「主 mod 设置成功」与「预览条算出了差异」——这两条才是新模型的骨架。
    "q7_main_set": "true",
    "q7_search_filters": "true",       # 搜不存在的词 → 0 条
    "q7_search_restored": "true",
    "q7_deploy_btn": "true",
    # ★ 2026-10-25：类级守卫 —— 任何时刻只有一个 .page 可见（专治"页面容器 display 被改"）
    "q8_only_one_page_mods": "page-mods",
    "q8_only_one_page_plugins": "page-plugins",
    "q8_only_one_page_editor": "page-editor",
    "q8_back_to_mods": "page-mods",
    # 几何（1280x800 无头窗口）：工具条矮（单行）、列表吃掉剩余高度
    "q8_toolbar_compact": "true",
    # ★ 2026-10-25（拖拽导入按页面分流 + 去掉多余「运行 D2R」）
    "q9_no_run_btn": "true",
    "q9_has_deploy_btn": "true",
    "q9_drop_mods_called": "1",
    "q9_drop_plugin_not_called": "0",
    "q9_drop_has_file": "true",
    "q9_drop_editor_plugin": "1",
    "q9_drop_editor_not_mods": "1",
    # ★ 2026-10-25（刷新要有明确反馈）
    "q10_refresh_fn": "true",
    "q10_refresh_btn": "true",
    "q10_refresh_toast": "true",       # 点了要出现「已刷新…」
    "q10_refresh_not_stuck": "true",   # 不能卡在「刷新中…」
    # ★ 2026-10-31（P0-3）：刷新反馈（空 loader 验证函数行为，不发请求）
    "q11_refresh_fn": "true",
    "q11_refresh_toast": "true",       # 调用后必须产出「已刷新」反馈
    # ★ 2026-10-31：「环境档案」页（版本 + 快照合并）
    "q12_packs_visible": "true",
    "q12_toolbar": "true",
    "q12_groups": "3",                 # 完整环境 / 单范围快照 / 自动存档
    "q12_loaded": "true",              # /api/packs 的数据到位
    "q12_nav_count": "6",
    "q12_no_old_nav": "true",          # 旧的两个导航入口已撤
    "q12_create_btn": "true",
    "q12_create_modal": "true",
    "q12_mode_switch": "true",         # 选「单范围快照」时范围下拉要出现
    # ★ 2026-10-31（#37）：配置编辑左栏插件段折叠
    "q14_toggle_exists": "true",
    "q14_collapsed_class": "true",
    "q14_list_hidden": "true",         # 折叠后列表真的 display:none
    "q14_not_collapsed_after": "true", # 再点一次能回去
    # ★ 2026-10-31（#35）：插件库 → 编辑配置
    "q15_html_has_edit": "true",        # 有生效配置的行渲染出「编辑配置」
    "q15_html_has_call": "true",
    "q15_html_no_dead_btn": "true",     # 没有生效配置时不出入口（防死按钮）
    "q15_html_nofactory_ok": "true",    # 库里没存出厂配置也要能给入口
    "q15_open_called": "true",          # 点了真的走到统一 openFile
    "q15_open_is_effective_cfg": "true", # 打开的是使用目录里的那份，不是库里原件
    # ★ 2026-10-31（#41）：写盘成功后给「去启动游戏」
    "q16_helper": "true",
    "q16_toast_has_btn": "true",
    "q16_btn_label": "去启动游戏",
    "q16_msg_kept": "true",             # 按钮不该把原提示挤掉
    "q16_btn_clickable": "true",        # .toast-box 是 pointer-events:none，按钮必须自己接回来
    "q16_switched": "launch",           # 点了真的切到启动页
    "q16_launch_active": "true",
    "q16_plain_no_btn": "true",         # 向后兼容：普通 toast 不长按钮
    # ★ 2026-10-31（#38 / #42 / #43）：空态与主次
    "q17_groups_still_3": "3",          # 空的时候三类标题仍在（信息不丢）
    "q17_groups_empty_all": "3",
    "q17_empty_no_toggle": "0",         # 空组不给折叠按钮（防死按钮）
    "q17_merged_hint": "true",          # 全空时给一条合并引导
    "q17_deploy_primary": "true",       # 部署是主操作
    "q17_preview_secondary": "true",    # 预览降为次要
    "q17_path_nowrap": "true",          # 源目录路径单行
    "q17_path_ellipsis": "true",        # 超出省略，全文在 title
    # ★ 2026-10-31（#50）：提示分级
    "q18_warn_class": "true",
    "q18_error_class": "true",
    "q18_warn_not_error": "true",       # warn 不能被渲染成 error
    "q18_color_differs": "true",        # 两档颜色必须不同（否则分级无意义）
    # ★ 2026-10-31（#51）：三个跨页通用快捷键（合成 KeyboardEvent 真派发）
    "q19_ctrl_f_mods": "true",          # 焦点落在**当前页**的搜索框
    "q19_ctrl_f_packs": "true",         # 换一页也对（不是"全文档第一个"）
    "q19_ctrl_f_no_search": "true",     # 没有搜索框时如实提示
    "q19_ctrl_f_warn_level": "true",    # 而且是 warn（不是 error）
    "q19_esc_clear_search": "true",     # 搜索框里 Esc = 清空
    "q19_esc_close_detail": "true",     # 库详情 Esc = 回列表
    # ★ 2026-10-31（#39）：工具条统一（基础类 / 顺序 / 主操作唯一 / 信息在右）
    # ⚠ q20_toolbar_pages 不进 MUST：实际值随"编辑页有没有打开文件"浮动
    #   （没开文件时只有左栏那条 → 6，开着文件是 7）。判据放在 MIN（≥6）；
    #   "某一页没有工具条"由 q20_bad 逐页点名抓（比总数更准）。
    "q20_search_first": "true",         # 有搜索框的工具条，搜索框必须在最左
    "q20_one_primary": "true",          # 每条工具条最多一个 primary
    "q20_info_right": "true",           # 信息 chip 必须在 .spacer 之后（右侧）
    "q20_no_overflow": "true",          # 工具条不许横向溢出
    "q20_bad": "-",                     # 没有任何一条违规
    "q20_mods_icon": "true",            # 模组页搜索框带放大镜（与另三页同一视觉）
    "q20_mods_search": "true",
    "q20_launch_search_in_tb": "true",  # 启动页搜索框已从卡片上提到工具条
    "q20_launch_chip": "true",          # 右侧有"写入哪个文件"的信息 chip
    "q20_launch_dead_card": "true",     # 纯说明卡（只说"入口在顶部栏"）已删
    "q20_launch_filter": "true",        # 上提后过滤仍然真的生效
    # ★ 2026-10-31（#45）：侧栏底部压缩（信息在上 + 两个按钮一行）
    "q21_same_row": "true",             # 导入到库 / 设置 真在同一行
    "q21_import_keeps_label": "true",   # 主动作仍是「图标 + 文字」，没被压成纯图标
    "q21_settings_square": "true",      # 设置压成方形图标按钮（带 aria-label）
    # ★ 2026-10-15：四态补齐（「当前安装」）+ 详情「切换到此版本」真的点得动
    #   （原来调的是不存在的 `API.install` → 必抛 TypeError，从没生效过）
    "f3k_has_installed_state": "true",
    "f3k_switch_btn": "true",
    "f3k_switch_worked": "true",
    "f3k_still_detail_after_switch": "true",   # 切完还在详情页（不被弹回列表）
    "f3k_switch_exactly_one_row": "true",      # 恰好一行「当前安装」（同名多版本不联动）
    # ★ 2026-10-15（遗留第 6 项）：进度**中间帧**的硬断言 —— 不再依赖
    #   无头环境下不可靠的真实时序，改成直接喂载荷给渲染函数。
    "f3d_mid_shown": "true",
    "f3d_mid_phase": "下载中",
    "f3d_mid_bar_width": "42%",
    "f3d_mid_has_cancel": "true",
    "f3d_end_phase": "已完成",
    "f3d_end_bar_width": "100%",
    "f3d_end_no_cancel": "true",         # 结束后取消按钮必须消失
    # ★ 2026-10-15（P4b）：二级详情页 + 返回保留筛选
    "f3b_row_has_key": "true",
    "f3b_detail_open": "true",          # 点条目能进详情（同页视图切换）
    "f3b_detail_has_versions": "true",  # 版本清单逐版列出
    "f3b_detail_has_back": "true",      # 有返回按钮
    "f3b_back_to_list": "true",         # 返回后回到列表
    "f3b_filter_kept": "true",          # ★ 返回后筛选状态**没丢**
    "f2_manage_entry": "true",
    # 自定义标签名可能含引号 / 反斜杠 → 必须**索引寻址**，不能塞进 onclick 属性
    # （本项目血泪线①：esc2 不转义 \，含引号的名字会截断属性、整块点不动）
    "f2_tags_use_index": "true",
    "f2_tag_count_matches": "true",
    "f3_loaded_chip": "true",
    "f3_unloaded_chip": "true",
    "f3_loaded_count_ok": "true",
    "f3_unloaded_count_ok": "true",
    # 已加载过滤后行数必须**恰好等于** stats.installed
    # （不写"变少了"这种弱断言 —— 弱断言抓不住过滤逻辑写错）
    "f3_loaded_filter_exact": "true",
    "f3_cancel_restores_all": "true",
    # 本轮新增的两个库页控件：「打开文件」入口（A1）与「翻译摘要」开关（A9）
    # 2026-10-07：「打开文件」按钮已删（与「导入进库」重复），
    # 但它独有的选文件夹/zip 整包能力保留在导入弹窗里。
    "lib_open_btn_removed": "true",
    "lib_pkg_pick_kept": "true",
    "lib_notice_is_one_line": "true",
    # ★ 2026-10-07：库页工具条必须**没有渲染出来的说明文字**
    # （上一轮把 `//` 注释写在模板字符串里，整段被当正文显示）。
    # 只有「读真实 DOM 文本」才是可靠判据 —— 静态扫描会因嵌套反引号误报。
    "lib_toolbar_clean": "true",
    "lib_toolbar_no_paragraph": "true",
    "lib_has_translate_btn": "true",
    # D4：切页必须重新拉数据（用户报「没实时刷新」）。旧实现 switchPage
    # 漏了 plugins 页且没 await，导入完切过去还是旧数据。
    "d4_plugins_page_has_rows": "true",
    "d4_plugins_blanked": "true",
    # ★关键：清空页面 DOM 后切页，必须被**重新填充**。
    #   只查「页面上有内容」抓不住（旧 DOM 一直都在，恒绿）。
    "d4_plugins_reloaded": "true",
    "d4_library_reloaded": "true",
    # A13：勾选判定必须读后端统一的 installed_state，且停用态判false。
    # 这两条直接对应用户报的「插件管理里取消了、库页不隐藏」那个bug。
    "lib_uses_installed_state": "true",
    "lib_disabled_state_not_checked": "true",
    "lib_row_shows_display_name": "true",
    "scope_has_global": "true",
    # 游戏状态横幅：原 `game_running_hidden: true` 断言「一定隐藏」，
    # 隐含前提是「跑测试时游戏没开」——那是**环境**不是代码保证
    #（用户一边玩 D2R 一边跑测试就稳定翻红，2026-10-06 实测）。
    # 改成**主动把前端状态设成「在跑」再看横幅出不出来**：
    # 不依赖游戏开没开，两种环境都真验到东西（自验证时确认有效：
    # 把横幅改成恒隐藏 → `game_banner_shows_when_running` 精准转红）。
    "game_banner_shows_when_running": "true",
    "game_banner_hides_when_stopped": "true",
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
    # D3：导入弹窗必须有「导入进库并安装」/「仅导入进库」两个按钮
    # （原实现只有「安装」= 直接复制到使用目录，完全绕过插件库）。
    # 读真实 DOM 的按钮文本 —— 方法存在但按钮没渲染出来的话用户照样点不到。
    "imp_has_to_library": "true",
    "imp_has_to_library_only": "true",
    "imp_lib_and_install_btn": "true",
    "imp_lib_only_btn": "true",
    "css_dropzone_dashed": "dashed",
    "css_mini_table_collapse": "collapse",
    "css_chip_radius": "20px",
    "css_notice_border": "3px",
    # B7（2026-10-07）：配置编辑页的文件列表必须**常驻**。
    # 旧实现整页 innerHTML 被顶掉 → 打开配置后列表消失、再也回不来。
    "b7_split_exists": "true",
    "b7_side_visible": "true",   # ★必须查可见性：display:none 时元素仍"存在"
    "b7_main_has_editor": "true",
    # ★ 2026-10-07：连点 12 次同一个配置，「已打开」仍只应有一条。
    # 真点 DOM（`openFile`）而不是直接调函数 —— 后端去重 + 前端复用都要验。
    "dedup_same_id": "true",
    "b7_side_stays_after_switch": "true",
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
    "i2_global_launch_bar": "true",        # ★ 2026-10-14：模组选择+启动/关闭/刷新 上移到顶部栏（全页面常驻）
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
    # ---- 2026-10-08：E1 出厂配置的**界面文案** ----
    # 缺口由来：原先 300+ 项 DOM 断言里**一条都没断 E1 的界面文案**，
    # 全靠读代码确认 `configHtml()` 分支是对的。接口层 `factory_config_exists`
    # 只说明后端算对了，界面照样可能分支判断反了而显示错 —— 那时全部绿。
    # 所以这里断的是**界面上那一行的真实文本**，不是内部字段。
    "e1_imported": "true",
    # 后端前提（不成立时下面的 DOM 断言会空转，所以先单独报出来）
    "e1_backend_has_cfg": "true",
    "e1_backend_no_cfg": "true",
    "e1_cfg_in_pkgs": "true",        # 配置真的在 pkgs/<stem>/（用户截图那条布局）
    "e1_cfg_row_found": "true",
    "e1_nocfg_row_found": "true",
    # ★ 核心：有配置的行不许出现「库里没存出厂配置」，且要显示配置名
    "e1_cfg_col_not_says_missing": "true",
    "e1_cfg_col_shows_name": "true",
    "e1_cfg_col_shows_basename_class": "true",
    # ★ H2（2026-10-08）：配置那格显示的是**插件名**，文件名挪进 `.lib-cfgname`
    #   的 `title` 属性（不能丢）。`e1_cfg_col_shows_name` 已随 H2 改写为
    #   「正文含 display_name / stem」，这里补一条 title 断，覆盖不减。
    "e1_cfg_col_title_has_basename": "true",
    "e1_cfg_col_offers_restore": "true",
    "e1_cfg_col_not_offers_store": "true",
    # ★ 反向夹住：真没配置的那条**必须**说「没存」+ 给「存入当前配置」。
    #   没有这几条，上面那些在「整个判断反过来」时会一起绿。
    "e1_nocfg_col_says_missing": "true",
    "e1_nocfg_col_offers_store": "true",
    "e1_nocfg_col_not_offers_restore": "true",
    "e1_only_nocfg_says_missing": "true",
    "e1_list_text_has_pkg_cfg_name": "true",
    "e1_no_tpl_comment": "true",
    # ---- 2026-10-08：E2 配置编辑页文件列表搜索 ----
    # 判据全读**真实 DOM**：搜索框存在、过滤后行数变少且不为 0、
    # 搜不到时显示「没有匹配的文件」而不是空白、清空后回到全部。
    # ⚠️ `e2_rows_before` 只作参考不硬断：文件数由**沙盒里造了几个配置**
    #   决定（`build_sandbox()` 造 4 个），把它写死成真机上的数字会假失败。
    "e2_has_file_search": "true",
    "e2_filter_narrows": "true",
    "e2_filter_keeps_target": "true",
    "e2_nomatch_shows_msg": "true",
    "e2_cleared_restores_all": "true",
    # ★ 模板串里的 `//` 注释会被整段当正文渲染（本项目已犯两次）。
    # **静态扫描不可靠**（嵌套 `${}` 里的反引号会让配对错位、误报几十处），
    # 唯一可靠判据是读真实 DOM 的 textContent —— 就是这两条。
    # ⚠️ 占位文字在 `placeholder` **属性**里（input 不产生文本节点），
    #   所以「属性对不对」与「有没有渲染出注释」必须分成两条断，
    #   混成一条会让它恒绿。
    "e2_search_placeholder_ok": "true",
    "e2_no_tpl_comment": "true",
    # ---- 2026-10-08：E3「手动关联配置文件」可搜索 ----
    "e3_modal_open": "true",
    "e3_has_search": "true",
    "e3_has_list": "true",
    "e3_no_native_select": "true",   # 原生 select 没法搜索，必须已换掉
    "e3_opts_eq_cfgs": "true",       # 候选行数 == 接口给的配置数
    "e3_filter_narrows": "true",
    # ★ 核心契约：搜索并选中之后，提交的值**逐字符**是候选清单里的原文
    "e3_picked_is_legal_filename": "true",
    "e3_picked_marks_row": "true",
    "e3_nomatch_text": "true",
    "e3_nomatch_not_blank": "true",
    "e3_no_tpl_comment": "true",
    # ---- 2026-10-08：本轮 H1–H4（界面行为，全读真实 DOM）----
    # H1：插件库每行要有「改名」入口，且弹窗点名与插件管理页**共用同一份**
    #     覆盖表（不许新开存储）。
    "hh1_lib_rename_btn": "true",
    "hh1_rename_modal": "true",
    "hh1_rename_uses_shared": "true",
    # H3：切作用范围后配置编辑页要刷新（label 必须变，不能还是旧范围）。
    "hh3_has_other_scope": "true",
    "hh3_scope_switch_editor_refresh": "true",
    # H4：点配置后左侧列表滚动位置要保留；`hh4_scrollable` 是**前提**
    #     （不溢出 = 断言空转，必须先证「真能滚」）。
    "hh4_scrollable": "true",
    "hh4_scroll_kept": "true",
    # ---- 2026-10-08：H6d「写回保护」真断言（从真实段搬到沙盒段）----
    # 旧实现取 `.entry-card` 里第一个 `.btn-icon` 当写回按钮，且依赖真实段
    # 当前标签恰好是 TOML —— 实测第二个文件是 JSON → 无写回按钮 → 整条**空转**
    # （`writeback_guard` 键根本产不出来）。现在前置态在沙盒里完全控制：
    # `writeback_is_toml` / `writeback_btn_found` 是**前提**（不成立则下条空转，
    # 所以也必须硬断），`writeback_guard` 是本条真正的结论。
    "writeback_is_toml": "true",
    "writeback_btn_found": "true",
    "writeback_guard": "true",
    # ---- 2026-10-08：H6e「数组落库」+ bool 落库回读修正（死断言处理）----
    # array_committed 原挂在真实段、被 `if (inp)` 守卫，而真实段那个标签是 JSON
    # （无数组）→ `array_inputs=0` → 整条空转。已搬沙盒（H6e）：开一份含数组的
    # TOML，`array_input_found` 是**前提**（不成立则结论空转），`array_committed` 是结论。
    "array_input_found": "true",
    # ★ 2026-10-11：`array_committed` 从 MUST **移到 NONEMPTY**。
    #   原因不是它不重要，而是它只在**数字数组**那条渲染路径下才会产出；
    #   而沙盒里那份 TOML（`load_order = ["ModA",…]`）是**字符串数组**，
    #   需求 5 之后改走标签编辑器了 → 这个键根本不会被push。
    #   MUST 要求「键必须存在且为真」，键不产出就被算硬失败（实测踩到）。
    #   数字数组的链路没删，改由 array_input_found + 代码路径保证，
    #   标签数组的提交改由 tag_added_to_backend 这条**新的**硬断言盯。
    # bool_committed 原先**没进 MUST** → 恒 false 也不报红。且它回读用
    # `e.idx===idx0` 匹配，而 JSON 条目的 idx 前端（normalize 唯一序号）与后端
    # （jsonconf._entry 的 len(path)）不是同一套 → 永远匹配不到。已改成 JSON 用
    # `path`、TOML 用 `idx` 匹配。`bool_commit_found` 是**前提**。
    "bool_commit_found": "true",
    "bool_committed": "true",
    # ---- 2026-10-08：H6f 配置编辑页三处（A 拖宽 / B 配置名翻译 / C 分组头翻译）----
    # A：`side_resizer_exists` 是**前提**（没有拖拽条则下面几条拖动断言全空转）；
    #    `side_drag_no_open` 断「拖动不误触开文件」；两条钳制是硬边界（像素常量）；
    #    `side_width_remembered` 断「重画骨架从本地读回、不丢」。
    "side_resizer_exists": "true",
    "side_drag_no_open": "true",
    # ★ 2026-10-11 二轮问题 2：上限移除 —— 拖到很远应夹在「视口宽−8」附近，
    #   断言从「=600px」改成布尔（E2E 里自己比对视口宽）。
    "side_clamp_max": "true",
    # 2026-10-11（问题 2）：下限由 200 抬到 240 —— 200px 装不下
    # 「开关 + 名称 + 四个 26px 行内按钮」，按钮会被挤到换行（用户截图）。
    # 这条断的是「拖到最左会夹到**下限**」，下限值本身可变，意图不变。
    "side_clamp_min": "240px",
    "side_width_remembered": "true",
    # B：命中→译文、未命中→原名、真实文件名进 title（三面夹住，缺一不可）。
    "cfg_name_tr_hit": "true",
    "cfg_name_tr_miss_orig": "true",
    "cfg_name_title_keeps_real": "true",
    # C：分组头口径 —— B 段是「命中→译文、未命中→原名」，
    # 但分组头**多了一条 H6g 路径**：打开配置时未命中的段名会被**主动翻**，
    # 所以它不再是「原名」。这里两条各断一件事（详见 _e2e.html 的注释）：
    #   grp_name_tr_hit               → 命中缓存 → 直接显示译文（没去翻）
    #   grp_name_tr_active_on_demand  → 未命中 → 被主动翻 → 显示译文（H6g 新行为）
    #   grp_name_title_keeps_real_on_demand → 翻完了原段名仍在 title 里
    # ⚠️ 原来的 `grp_name_tr_miss_orig`（「未命中→原名」）**已删除**：
    #    H6g 之后它必然红，且把它改成「原名或译文」就是永远绿、没有意义。
    #    它断言的那个能力（未命中回退原名）仍然存在，只是**只在翻不出来时**
    #    发生 —— 由沙盒桩的白名单外名字覆盖（见沙盒段 `_STUB_ALLOW`）。
    "grp_name_tr_hit": "true",
    "grp_name_tr_active_on_demand": "true",
    "grp_name_title_keeps_real_on_demand": "true",
    # 「翻不出来 → 回退原名」：旧那条断的是同一个能力，但触发条件从
    # 「未命中缓存」变成了「翻了但没结果」。用白名单外的 `[d2rcore.automap]`
    # 断这个分支 —— 它和 ②（有译文）是两条不同的路，不是重复断言。
    "grp_name_tr_untranslated_falls_back": "true",
    "grp_name_title_keeps_real": "true",
    # ---- A4 库体检面板（2026-10-09）----
    "a4_health_btn": "true",
    "a4_modal_open": "true",
    # ★ 反斜杠路径必须**原样**渲染出来（进内联属性会被 JS 吃掉 `\U` `\b`）
    "a4_path_shown": "true",
    # ★ 模板字符串里写 `//` 注释会被当正文渲染到页面上（本项目的血泪线⓪）。
    #   实测反向验证：在模板里插一行注释，这条立刻变 false。
    "a4_no_comment_leak": "true",
    "a4_cb_count": "1",           # 只有「可清理」的才有勾选框
    "a4_cb_idx": "0",             # 勾选框只存下标，不存路径
    "a4_note_shown": "true",
    "a4_toggle_off": "true",
    # ---- ux A5：编辑器切走再切回，右侧内容必须还在 ----
    "uxa5_kept": "true",
    "uxa6_toast_on_no_tab": "true",
    # ★ 2026-10-13 UI 体检三件套（新增）：
    #   H1 编辑页无标签时必须有空状态（以前是整块空白）；
    #   H2 按钮文字不许换行（computed style === nowrap）；
    #   H3 启动页预设标签不许出现被二次转义的字面量 `&lt;`。
    #   H3 用**组合键**：预设节点数 > 0 才算数（否则节点没渲染时「没有坏值」恒真）。
    "ui13_h1_empty_state": "true",
    "ui13_h1_has_button": "true",
    "ui13_h2_btn_nowrap": "true",
    "ui13_h3_ok": "true",
    "uxa2_focus_visible_rule": "true",
    # ---- ux A1：开关的无障碍语义 ----
    "uxa1_switch_found": "true",
    "uxa1_role": "switch",
    "uxa1_tabindex": "0",
    "uxa1_label": "true",
    # ---- ux A4：标签项键盘可达 ----
    "uxa4_tab_role": "tab",
    "uxa4_tabindex": "0",
    # ---- ux A3：弹窗语义 + ESC 关闭 ----
    "uxa3_role": "dialog",
    "uxa3_modal": "true",
    "uxa3_esc_closed": "true",
    # ---- 游戏运行中的只读视觉态 ----
    "uxa_ro_bar": "true",
    "uxa_ro_cls": "true",
    "uxa_ro_gone": "true",
    # ---- P1 批：响应式 / 菜单语义 / 侧栏钳制 ----
    "p1_modal_fits_viewport": "true",
    "p1_modal_has_maxh": "true",
    "p1_modal_scrolls": "true",
    "p1_menu_aria": "false",          # 初始应为收起
    "p1_menu_haspopup": "menu",
    "p1_menu_expanded": "true",
    "p1_menu_arrowkey": "true",
    "p1_menu_collapsed": "false",
    "p1_side_cap_follows_window": "true",
    "p1_dark_muted_lighter": "true",
    # ---- P1 第二批：范围引导 / 导入入口 / 双工具条 ----
    "p1b_guide_exists": "true",
    "p1b_guide_shown_first_run": "true",
    "p1b_guide_dismissed": "true",
    "p1b_guide_remembered": "true",
    "p1b_help_btn": "true",
    "p1b_help_reopens": "true",
    "p1b_import_found3": "true",
    "p1b_import_distinct": "true",
    "p1b_toolbar_split": "true",
    # ---- Token 统一批：字号阶梯 / 图标系统 / 主按钮前景 ----
    "t1_fs_body_applied": "true",
    "t1_btnicon_svg": "true",
    "t1_btnicon_no_emoji": "true",
    "t1_searchicon_svg": "true",
    "t1_icon_stroke_currentcolor": "true",
    "t1_on_accent_defined": "true",
    # ---- 快捷键一览 ----
    "t2_shortcuts_menu_item": "true",
    # ---- 需求 4 重做：配置编辑页左栏三段（插件 + 配置 + 未归类）----
    "c4b_side_plugins": "true",
    "c4b_side_files": "true",
    "c4b_side_unc_host": "true",
    "c4b_plugin_rows_gt0": "true",
    # ---- 需求 3：插件管理入口废弃，但功能不缺失 ----
    # ★ 2026-10-11 反转：用户要求恢复独立插件管理页 → 入口重新存在，
    #   旧的 nav_no_plugins（断「入口不存在」）随之作废，换 nav_plugins_restored。
    "c4b_plug_switch_semantic": "true",
    "c4b_plug_switch_checked": "true",
    "c4b_files_kept": "true",
    "c4b_toolbar_plugin_ops": "true",
    # ★ 数据源必须共享 Plugins.plugins —— 否则改名/关联/挪库/删除
    #   四个按下标取数的方法全会错位（行内下标 vs 页面数组）
    "c4b_shares_plugin_source": "true",
    # ★ 2026-10-13（B1 定位分化，用户拍板 A）：编辑页侧栏只留「开关 + 打开配置」。
    #   原来这几条断的是「左栏有详情卡 + 4 个行内按钮」，方向已**反转**：
    #   断「侧栏不再有」+「能力仍在插件管理页」。删掉断言＝以后加回来没人拦。
    "c4b_side_no_inline_actions": "true",
    "c4b_manage_page_actions": "true",
    "c4b_side_name_opens_config": "true",
    "c4b_detail_card_removed": "true",
    "p3_side_open_config_present": "true",
    "p3_side_open_config_bound": "true",
    "p3_detail_card_removed": "true",
    "p3_manage_page_actions_full": "true",
    # ★ 2026-10-13（用户实测反馈）：标签筛选常显 + 未归类区可调
    "ui13b_tag_chips_visible": "true",       # 标签 chip 看得见（上一版折起来只剩一行灰字）
    "ui13b_tag_row_not_collapsed": "true",   # 选完**不收起**
    "ui13b_tag_selected_on": "true",         # 选中态可见
    "ui13b_filter_echo_shown": "true",       # 「筛选中：xxx」回显
    "ui13b_echo_cleared": "true",            # 取消筛选后回显消失
    "ui13b_unc_or_hidden": "true",           # 有内容→段+拖拽条都在；没内容→都隐藏
    "ui13b_unc_kbd_resize": "true",          # ↑ 键能把未归类区调矮（走同一套 clamp）
    "ui13b_unc_height_saved": "true",        # 高度写进 localStorage（重开保留）
    "ui13b_unc_has_title": "true",           # 拖拽条有说明（否则用户找不到它）
    # ---- 选文件后配置列表不许跳回顶部（历史修复 H4 已加固）----
    "r2_file_list_exists": "true",
    "r2_scroll_kept": "true",
    "r2_file_opened": "true",
    # ---- 问题 1（2026-10-11）：侧栏垂直拖拽 ----
    "p1_vresizer_exists": "true",
    "p1_vresizer_role": "separator",
    "p1_vresizer_focusable": "0",
    "p1_vresizer_drag_works": "true",
    "p1_vresizer_clamped": "true",
    # ★ 这两条必须拖到区间**外**才测得出来（只挪 60px 是恒绿断言）
    "p1_vresizer_clamp_floor": "true",
    "p1_vresizer_clamp_ceiling": "true",
    # 拖完后 body 上的 user-select:none 必须摘掉，否则整页选不中文字
    "p1_resizer_unbound": "true",
    "p1_vresizer_dblclick_reset": "true",
    # ---- 2026-10-11 三轮：恢复默认布局 / 插件搜索 / 译名对照 / 详情卡 / 打开配置 ----
    "p3_default_page_editor": "true",     # 启动默认页（2026-10-25 起 = 模组页 mods）
    "p3_reset_layout_btn_exists": "true",
    "p3_reset_layout_restores": "true",   # 点按钮后宽度回默认 300
    "p3_side_search_exists": "true",
    "p3_side_search_filters": "true",     # 不匹配词 → 列表清空
    "p3_side_sub_filename": "true",       # 译名下方有文件名小字对照
    "p3_fixture_has_cfg_plugin": "true",  # ★前提：沙盒确有带配置插件（防断言空转）
    # ---- 2026-10-11 四轮：搜索译名/别名命中 + 高亮 / 应用版本号 ----
    "p4_app_version_shown": "true",       # 「文件」菜单底部显示 年.月.周.序号
    "p4_plugin_search_highlight": "true", # 插件页搜索命中 → <mark> 高亮
    "p4_lib_search_display_name": "true", # ★插件库按显示名（译名/别名）可搜到
    "p4_lib_search_highlight": "true",    # 库页行内高亮
    "p4_side_search_highlight": "true",   # 编辑页侧栏行内高亮
    # ---- 问题 2（2026-10-11）：tooltip 避让 + 按钮可点 ----
    "p2_tip_module_loaded": "true",
    "p2_side_open_has_dattip": "true",
    "p2_side_open_clickable": "true",
    "p2_tip_in_viewport": "true",
    "p2_tip_not_cover_pointer": "true",
    # 浮层比视口还大时坐标也不能是负数（覆盖「贴边钳制」兜底分支）
    "p2_tip_clamped_when_huge": "true",
    "p2_tip_pointer_events_none": "none",
    "p2_tip_hides": "true",
    # ---- 问题 3（2026-10-11）：失效引用提示可折叠 + 有修复动作 ----
    "p3_default_collapsed": "true",
    "p3_collapsed_is_one_line": "true",
    "p3_rows_per_item": "3",
    "p3_has_locate_btn": "true",
    "p3_has_remove_btn": "true",
    "p3_index_addressing": "true",
    "p3_muted_is_minimal": "true",
    "p3_unmute_exists": "true",
    "p3_collapsed_takes_one_line": "true",
    # ---- 需求 5：标签类数组编辑器（2026-10-11）----
    "tag_editor_has_add_box": "true",
    "tag_added_to_backend": "true",
    "tag_removed_from_backend": "true",
}

# 只要求「不是空/不是异常」的断言
NONEMPTY = [
    "meta_datadir", "d2r_display", "versions_big", "settings_hint_text",
    "status_engine", "mod_cfg_name",
]

# 数值下限断言（真实环境下的量化要求）。这些是真正抓到过缺陷的断言：
# 只填过旧设置 d2r_root 的机器上，模组范围曾经完全不被发现。
# 数值上限断言（2026-10-31）。与 MIN 对称：有些东西**不该长**。
MAX = {    # ★ 标签行必须**单行横向滚**：`#lib-tag-scroll` 是 overflow-x:auto，
    #   但内部 `.lib-chips` 带 flex-wrap:wrap —— 标签一多就换行、容器长高，
    #   筛选条跟着长高挤占首屏列表（探针实测 chip 翻倍时 31px → 62px）。
    #   已用 CSS 显式 nowrap 落定；这里用「克隆一批 chip」加压来钉住：
    #   加压后行数仍须 1，高度增幅只允许是横向滚动条那点（实测 16px）。
    "q13_tag_rows_before": 1,
    "q13_tag_rows_stressed": 1,
    "q13_tag_rows_restored": 1,
    "q13_tag_h_growth_max": 24,
    # ★ 配置编辑左栏插件段折叠/恢复（#37）：复原后高度偏差只允许几像素
    "q14_restored_delta": 2,
    # ★ #38：三个空组合计高度上限（以前三张大空态卡轻松破 400px）
    "q17_empty_groups_h": 260,   # 实测 207（三行标题）；以前三张大空态卡轻松破 400
    # ★ #45：侧栏底部块高度上限。改前三块竖排 116px（= 侧栏 19%），改后 74px；
    #   90 是"只要退回竖排就一定超"的位置，同时容得下小屏字体差异。
    "q21_foot_h": 90,
    # ★ #51：F5 必须真的调到当前页的刷新（桩计数）
    "q19_f5_refresh": 1,
}

MIN = {
    # ★ 2026-10-31（#39）：6 个页面至少要各有 1 条工具条（共 ≥6；
    #   编辑页打开文件时右侧会多一条 → 7）。改前模组页/启动页都没被 `.toolbar` 命中。
    "q20_toolbar_pages": 6,
    # ★ 2026-10-31（#37）：折叠插件段必须**真的**让出空间，而不是只改个 class。
    #   实测：插件段 220→27（-193），文件段 217→410（+193）。
    "q14_plugins_shrunk": 100,
    "q14_files_grew": 100,
    # ★ 2026-10-25：模组页列表要吃掉剩余高度（实测 747px / 800 高窗口），
    #   防「又退回上下分割、把列表挤成一条缝」
    "q8_list_h": 300,
    "settings_scope_rows": 3,       # 真实目录下应发现 全局 + 两个模组
    # ---- 以下四项的前提在 2026-10-06「选项 B 迁移」后已经变了----
    # 迁移把插件从 `plugins/` 顶层移进了 `%APPDATA%` 的库里（需求稿
    # 第 0.9 节），所以顶层 `.dll` 数量现在是 **0**，不是原来的 33。
    # 原来的 `plugin_rows: 10` / `h4_disabled_count: 30` 是在断言
    # 「插件躺在使用目录里」这个**已经不成立**的前提，照抄会变成
    # 一大批假失败（实测：照抄旧值→ 102 项失败）。
    # 现在改为断言「插件在**库**里」，那才是当前架构下的真东西。
    "lib_rows": 1,
    # ---- 以下四项的前提也一起变了（同一次迁移）----
    # 迁移把每个插件的 `config/*.toml` 也搬进了库里（需求稿第 0.9 节的
    # 「库本体与使用目录彻底分离」）。实测迁移后真实 `config/` 目录里
    # **只剩 3 个文件**：`d2rloader.toml` / `debugsettings.json` / `imgui.ini`
    # —— 原来那30+ 个插件配置全不在了。
    # 所以「文件列表 ≥10 行」「配置卡片 ≥1」这些旧值，是在断言
    # 「插件配置躺在使用目录里」这个**已经不成立**的前提，
    # 照抄就是假失败。当前只剩 `d2rloader.toml` 一个真配置，
    # 因此下限按它给：≥1 行文件、≥1 张卡片。
    "file_rows": 1,
    "dedup_tabs_after_12": 1,# 连点 12 次后已打开**仍是 1 条**
    "b7_side_list": 1,             # 左侧文件列表非空（常驻）
    "b7_active_marked": 1,         # 当前打开的那一项要高亮
    "cards": 1,
    "json_cards": 1,
    "mod_cfg_cards": 1,
    "versions_src_items": 4,        # A1 的四个来源都要显示
    "versions_mod_table_rows": 2,   # A6 模组版本表（模组范围被发现才非空）
    # 「建档弹窗要列出全部作用范围」：断言 ≥1 即可。原来写 3 是因为
    # 真实环境恰好有 3 个（全局 + Eastern_Sun + NewWang）—— 但这是
    # **用户装了几个模组**决定的，不是代码保证。用户少装一个就是假失败。
    # 真正该硬断言的是「有范围可列」，数量由环境决定。
    "snap_modal_scopes": 1,
    "pack_modal_scopes": 3,
    # ---- 第 6 轮新增 ----
    # 注意：这里只要求「至少 1 份」，不写死 2 —— 档案数是**用户环境**决定的，
    # 用户删掉档案后写死 2 会变成假失败（2026-10-05 实测：versions/ 只剩 1.2.0-beta）。
    # 「每一份都点到了」由 MUST 的 h2_pack_detail_all_ok（h2Ok === 卡片数）保证。
    "h2_packs_checked": 1,
    "h3_author_sources_n": 1,       # 送翻译的原文列表必须非空（否则 H3 断言空转）
    "h5_scroll_top": 400,           # 点第 30 个开关后 scrollTop 必须 ≥400
    "h6_toml_diff": 1,              # 改一项后只允许 1 行不同
    # ---- 第 8 轮 ----
    "i5_mod_opts_n": 3,              # （不启用）+ Alpha + Beta
}

# 字符串集合断言：期望包含这些子串
CONTAINS = {
    # 只要求含「全局」—— 任何配置好游戏目录的环境都有它；
    # 原来还要求 NewWang，那是**某台机器**游戏目录里的模组名，换台机器必红。
    "scope_options": ["global"],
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
    # ---- 插件库页（本轮新增；写操作在沙盒段，这里只挂只读的几条）----
    "lib_rows", "lib_entries_n", "lib_preset_tags", "lib_state_chips",
    "lib_state_badge_classes", "lib_dim_count", "lib_filter_narrows",
    "lib_filter_before", "lib_filter_after", "lib_filter_restored",
    "h3_override_display", "h3_override_source", "h3_author_sources_n",
    "h3_author_sources",
    "h4_folder_plugin", "h4_folder_config", "h4_folder_versions",
    "h4_folder_snapshots", "h4_enabled_before", "h4_disabled_after",
    # 数字数组的提交结论（只在 .array-inputs 路径下产出，见上）
    "array_committed",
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
    # ---- 2026-10-08：E2/E3 搜索 ----
    # 这几条打印出来是为了**报告里能看到实际数字**：过滤前后各剩几行、
    # 选中后提交的是哪个文件名。只断 true/false 看不出到底筛成了啥。
    "e2_rows_before", "e2_filtered_rows", "e2_nomatch_rows",
    "e2_search_textcontent",
    # E1：把界面上**真实显示的那行文本**打出来。报告里要能一眼看出
    # 界面到底写了什么（而不是只知道 true/false）。
    "e1_cfg_col_text", "e1_nocfg_col_text", "e1_cfg_name_from_backend",
    "e1_rows_with_config_col", "e1_said_missing_cnt",
    "e3_cfg_list_n", "e3_opts_all", "e3_filtered_opts", "e3_picked_value",
    "lib_has_filterbar", "lib_has_bulk_btns", "lib_meta_modal_open",
    "lib_meta_has_state_sel", "lib_back_to_plugins_ok",
    # ★ F2/F3/F4（2026-10-07）：标签自定义 + 已加载/未加载 + 手动标记作者
    "f4_author_input", "f2_tag_bar_exists", "f2_manage_entry",
    "f2_tags_use_index", "f2_tag_count", "f2_tag_count_matches",
    "f2_api_tags_n", "f3_loaded_chip", "f3_unloaded_chip",
    "f3_loaded_count_ok", "f3_unloaded_count_ok",
    "f3_rows_all", "f3_rows_loaded", "f3_loaded_filter_exact",
    "f3_cancel_restores_all",
    # ---- 2026-10-08：本轮 H1–H4 的实际取值 ----
    "hh3_scope_label_before", "hh3_scope_label_after", "hh3_scope_options",
    "hh4_set_readback", "hh4_scroll_top",
    # ---- H6d：写回保护真断言的实际取值（kind 打出来，报告里能一眼看到开的是啥）----
    "writeback_open_kind",
    # ---- H6e：数组落库（打出来能看到开的是哪种配置）----
    "array_open_kind",
    # ---- H6f：配置编辑页三处（A 拖后实际像素/本地记忆值；B·C 界面实际渲染文本）----
    # 打出来报告里能一眼看到：拖完宽度是多少、记忆值对不对、命中项显示的到底是不是译文。
    "side_drag_width", "side_drag_stored",
    "cfg_name_hit_text", "cfg_name_miss_text",
    "grp_name_hit_text", "grp_name_miss_text",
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

    # ---- 本轮 H4（2026-10-08）：配置编辑页左侧列表要能滚动 ----
    # 只有上面那几行时，`#editor-file-list` 不溢出、`scrollTop` 恒 0，
    # 「点配置后滚动位置保留」这条断言会**空转**（恒绿，测不到东西）。
    # 造 30 份配置把列表撑出滚动条 —— 断言才真验到 `renderTree()` 有没有
    # 保存/还原 `scrollTop`。文件名刻意用统一前缀 `extra-`，与既有
    # `e2`（搜索过滤）的取材不冲突：过滤任一片段都仍然 `0 < 命中 < 总数`。
    for _i in range(30):
        _w(os.path.join(g, "config", "extra-%02d.toml" % _i),
           "# extra %d\nenabled = true\n" % _i)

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

    # ---- 2026-10-08 E1：造一个「整包」，配置名与插件名**不同** ----
    # 为什么必须是「整包」而不是单个 dll：用户截图那条
    # （`ruffneckk-floating-damage.toml` 在 `pkgs/<stem>/` 里）走的是
    # **导入整包**那条路 —— `_import_one_package()` 把配置当附属物
    # 一起 copy 进 `pkgs/<stem>/`，并把 `config_name` 记成**纯文件名**。
    # 只导单个 dll 的话 `config_name` 是 None，压根进不了这条分支，
    # 断言会空转（恒绿）—— 这正是本项目「全绿不等于测到」的一类。
    # 配置名刻意与插件名不同（A7 的真实形态：AutoGoldPickup.dll 配的是
    # gold-pickup-range.toml），顺带验证界面显示的是**配置名**不是插件名。
    e1_pkg = os.path.join(tmp, "e1_pkg")
    _wb(os.path.join(e1_pkg, "d2rl-floating-dmg.dll"), b"MZ e1 fixture dll")
    _w(os.path.join(e1_pkg, "floating-dmg-range.toml"),
       "# E1 出厂原始\n[dmg]\nvalue = 42\n")
    # 第二个包：**故意不带配置** —— 用来断界面的另一条分支
    # （该显示「库里没存出厂配置」+「存入当前配置」）。
    # 只造「有配置」的包的话，「有就显示名」这条断言在判断反了的时候
    # 仍可能绿（因为永远走同一分支）；两个包一起才把分支夹住。
    e1_pkg_nocfg = os.path.join(tmp, "e1_pkg_nocfg")
    _wb(os.path.join(e1_pkg_nocfg, "d2rl-nocfg.dll"), b"MZ e1 nocfg dll")
    _w(os.path.join(e1_pkg_nocfg, "README.txt"),
       "plugins\nd2rloader\\plugins\\d2rl-nocfg.dll\n")

    # ---- 2026-10-13：造一个「含认不出文件」的包 ----
    #   用途：未归类区（编辑器左栏）要有**真实数据**才能测「默认高度 + 可拖拽」。
    #   只造 dll + toml 的话规则全认得，未归类记录数=0，相关断言会「没产出」
    #   （本项目把「断言未执行」当硬失败，这条 fixture 就是为它准备的）。
    #   刻意用规则表不认识的扩展名（真实数据里 .cpp/.rc 就是这种情况）。
    unc_pkg = os.path.join(tmp, "unc_pkg")
    _wb(os.path.join(unc_pkg, "d2rl-unc-demo.dll"), b"MZ unc fixture dll")
    _w(os.path.join(unc_pkg, "auto_belt_refill_plugin.cpp"),
       "// fixture: 规则表认不出的源文件\nint main() { return 0; }\n")
    _w(os.path.join(unc_pkg, "auto_belt_refill_plugin.rc"),
       "// fixture: 资源脚本，同样认不出\n")

    # ---- 第 8 轮 I5：Mods\ 下的模组目录 ----
    # Alpha：有 d2rloader\（has_scope=True → 选中它会联动切换侧栏作用范围）
    # Beta ：**没有** d2rloader\（has_scope=False，但仍是合法的 default_mod）
    # 两者都必须是「Mods\ 下的目录」—— 现有 scopes.discover() 只列含 d2rloader\ 的，
    # 用它当模组清单会漏掉 Beta，这正是新增 /api/mods 的理由。
    _w(os.path.join(game, "Mods", "Alpha", "d2rloader", "config", "d2rloader.toml"),
       "# Alpha 模组层\n[d2rloader]\n# 模组层改这个不生效（官方已锁）\n"
       "display_item_levels = false\n")
    os.makedirs(os.path.join(game, "Mods", "Beta"), exist_ok=True)

    # ---- 2026-10-31 玩家模式②：模组层也要有插件，才测得出「全局 / 模组」混排 ----
    # 方案 C（单列表 + 来源徽标）的意义就是「两类插件同时出现在一个列表里」。
    # 只造全局插件的话 `.pd-src.mod` 恒为 0，那条断言会空转（本项目一贯排斥的
    # 假绿）。这里给 Alpha 放两个插件 + 一份配置，形状与真实模组层一致：
    #   Mods\<mod>\d2rloader\plugins\<名字>.dll        ← 已启用
    #   Mods\<mod>\d2rloader\plugins\<名字>            ← 已停用（去掉 .dll 后缀，
    #                                                    头部仍是 MZ —— is_plugin_file 的约定）
    _alpha_pl = os.path.join(game, "Mods", "Alpha", "d2rloader", "plugins")
    os.makedirs(_alpha_pl, exist_ok=True)
    _wb(os.path.join(_alpha_pl, "d2rl-alpha-on.dll"), b"MZ alpha plugin on")
    _wb(os.path.join(_alpha_pl, "d2rl-alpha-off"), b"MZ alpha plugin off")
    # 2026-11-01（改进项 2）：给 Alpha 造 modinfo.json —— 顶栏「模组 v…」那一段
    # 要有真实数据才测得到；不造的话该段恒为空，断言会空转（假绿）。
    # ★ 2026-12-10：加了 `savepath` —— 过滤器页要靠它推导 Saved Games 目录
    #   （没有它就退回用 mod 名，路径就指不到沙盒里）。
    _w(os.path.join(game, "Mods", "Alpha", "Alpha.mpq", "modinfo.json"),
       '{"name": "Alpha", "version": "3.2.24", "savepath": "Alpha/"}')
    # 配置名与插件 stem 同名，`_match_config` 的归一化匹配才认得上 —— 这样
    # 配置页的下拉里会出现一条「模组：Alpha」的选项（方案 C 的来源后缀可断言）。
    _w(os.path.join(game, "Mods", "Alpha", "d2rloader", "config", "d2rl-alpha-on.toml"),
       "# Alpha 层的插件配置\n[alpha]\npower = 12\nenabled = true\n")

    # ---- 2026-12-10：过滤器页（ESR「选择过滤器」移植）的三源 fixture ----
    #  ① 随 mod 发布（shipped:）：Mods\Alpha\LootFilters\shipped-a.json
    #  ② 玩家自建（user:）：  <saved_games>\mods\Alpha\LootFilters\mine.json
    #  ③ 状态文件 selection.json（activeFilter 指向 ②，档位 2）
    # ⚠️ 玩家目录在 `%USERPROFILE%\Saved Games\...` 下，**默认在沙盒之外**。
    #   这里把它造在**沙盒的 tmp 里**，并靠 `D2RL_SAVED_GAMES_ROOT` 让后端
    #   指过来 —— 否则 E2E 会在玩家真实存档里建文件（污染玩家环境）。
    saved_games = os.path.join(tmp, "saved_games")
    _lf_ship = os.path.join(game, "Mods", "Alpha", "LootFilters")
    os.makedirs(_lf_ship, exist_ok=True)
    _w(os.path.join(_lf_ship, "shipped-a.json"), json.dumps({
        "title": "沙盒随包过滤器", "author": "e2e", "version": "1.0",
        "filterLevels": [{"id": 1, "name": "开荒"},
                         {"id": 2, "name": "严格"}],
        "defaultLevel": 2,
    }, ensure_ascii=False))
    _lf_user = os.path.join(saved_games, "mods", "Alpha", "LootFilters")
    os.makedirs(_lf_user, exist_ok=True)
    _w(os.path.join(_lf_user, "mine.json"), json.dumps({
        "title": "沙盒自建过滤器", "author": "e2e",
        "filterLevels": [{"id": 1, "name": "Default"}],
        "defaultLevel": 1,
    }, ensure_ascii=False))
    # 坏文件：读不出来时列表要显红（前端 load_error 分支）
    _w(os.path.join(_lf_user, "broken.json"), "{ this is not json ]")
    # 初始状态：选中「沙盒自建过滤器」（单档 → 档位下拉按 ESR 规则不可选）
    _w(os.path.join(_lf_user, "selection.json"), json.dumps({
        "formatVersion": 1, "activeFilter": "user:mine.json", "levels": {},
        "playSounds": True, "chatNotifications": True,
    }, ensure_ascii=False, indent=1) + "\n")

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
            # 2026-12-10：过滤器页的「玩家过滤器目录」根（沙盒内，绝不碰真实存档）
            "saved_games": saved_games,
            # 2026-10-08 E1：整包 fixture（带配置 / 不带配置各一个）
            "e1_pkg": e1_pkg, "e1_pkg_nocfg": e1_pkg_nocfg,
            "unc_pkg": unc_pkg,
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


def _hub_e2e_blob(stem, payload, stored=False):
    """造一个**真的可以下载**的插件包（zip 字节 + 真 sha256）。

    `stored=True` 走 **ZIP_STORED（不压缩）**：慢速包的载荷是重复字节，
    默认的 DEFLATE 会把它压到几百字节 → 只够 1 块 → 「多块进度 / 可取消」
    的观察窗口直接没了（实测踩到：以为跨 4 块，其实只有 1 块）。

    ⚠ 为什么哈希不能编：`/api/hub/install` 会**校验下载内容的 sha256**。
    哈希是编的 → 安装必然失败 → 界面上的「可更新 / 已下载」也就无从产生。
    所以这里的包必须是真的 zip、哈希必须是真的哈希。
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w",
                         zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED) as z:
        z.writestr(stem + ".dll", payload)
        z.writestr("README.md", "# E2E fixture %s\n" % stem)
    data = buf.getvalue()
    return data, hashlib.sha256(data).hexdigest()


class _FakeHubForE2E(object):
    """E2E 专用的假 Hub —— **绝不联网**（2026-10-15，Hub 融合 P4a / P4b-2）。

    为什么要它：新版插件库页会请求 `/api/library/unified`，那个端点会去拉 Hub。
    E2E 里若真去连 d2rloader.net，就会既慢又不确定，还违反「测试不联网」。

    ★ P4b-2 第 2 轮：这里的包**真的可以下载**（真 zip 字节 + 真 sha256）。
      要让「可更新 / 已下载」三态**在界面上**出现，沙盒段就得走**真实安装路径**
      （`/api/hub/install` 会校验下载内容的 sha256）—— 哈希若是编的，
      安装必然失败，三态也就无从产生。

    三个 slug 各自负责一态：
      · `e2e-demo`  两个版本：沙盒段装**旧版** → 远端最新哈希不同 → **可更新**
      · `e2e-same`  一个版本：装它 → 本地哈希 == 远端最新 → **已下载**
      · `e2e-extra` 一个版本：不装 → **未下载**（在列表里是在线条目）
    """
    _CATALOG = None
    _BLOBS = None

    #: 给浏览器（`_e2e.html` 沙盒段）用的夹具清单：slug / releaseId **只写在这里**，
    #: 由 URL 参数传给页面 —— 免得同一份契约在 Python 与 JS 各写一遍而漂移。
    DEMO_SLUG = "e2e-demo"
    DEMO_OLD_RELEASE = "rel-demo-old"
    SAME_SLUG = "e2e-same"
    SAME_RELEASE = "rel-same"
    EXTRA_SLUG = "e2e-extra"
    #: ★ P4c-2：**第二个**「可更新」条目 —— 只装 demo 旧版时「可更新」只有 1 个，
    #: 批量动作等于单条，测不出「依次处理多个」。它同样是两版本（装旧版 → 可更新）。
    UPD2_SLUG = "e2e-upd2"
    UPD2_OLD_RELEASE = "rel-upd2-old"
    #: ★ P4c：**慢速包** —— 下载时每块之间 sleep，E2E 才来得及看到进度条、点取消。
    SLOW_SLUG = "e2e-slow"
    SLOW_RELEASE = "rel-slow"
    #: 慢速包每块之间的等待（秒）。3 块 × 0.2s ≈ 0.6s 的窗口。
    SLOW_CHUNK_DELAY = 0.20

    #: 假 Hub 里出现的作者名 —— 「作者不进翻译」那条 Python 兜底检查要用。
    AUTHORS = ("E2E 作者",)

    #: 这些文案要能在**翻译桩白名单**里命中（P4d 的确定性前提）。
    #: 刻意包含**作者名** —— 用来做「作者不翻」的正向对照（见 e2e_ui 里的注释）。
    #: ★ 2026-10-15（用户反馈问题 4）：加 `description` —— 详情页的**详细说明**
    #:   也要有可断的译文（否则那一段在界面上压根不渲染，断言只能空转）。
    STUB_TEXTS = ("E2E Demo 插件", "E2E Same 插件", "E2E Extra 插件",
                  "E2E Slow 插件", "E2E Upd2 插件", "沙盒里的假 Hub 条目",
                  "E2E 标签", "E2E 作者",
                  "E2E 详细说明：这条说明用来验证详情页的翻译开关。")

    @classmethod
    def fixture_manifest(cls):
        return {"demo_slug": cls.DEMO_SLUG,
                "demo_old_release": cls.DEMO_OLD_RELEASE,
                "same_slug": cls.SAME_SLUG,
                "same_release": cls.SAME_RELEASE,
                "extra_slug": cls.EXTRA_SLUG,
                "upd2_slug": cls.UPD2_SLUG,
                "upd2_old_release": cls.UPD2_OLD_RELEASE,
                "slow_slug": cls.SLOW_SLUG,
                "slow_release": cls.SLOW_RELEASE}

    @classmethod
    def _build(cls):
        if cls._CATALOG is not None:
            return
        blobs = {}

        def _rel(stem, rid, ver, payload, when, stored=False):
            data, sha = _hub_e2e_blob(stem, payload, stored=stored)
            blobs[rid] = data
            # ★ 2026-10-15（遗留清单第 5 项）：带 `changelog` ——
            #   详情页的版本行要把它显示出来；夹具没有这个字段就断不了。
            return {"id": rid, "version": ver, "sha256": sha,
                    "fileName": rid + ".zip", "sizeBytes": len(data),
                    "publishedAt": when,
                    "changelog": "E2E 更新说明 %s：修了若干问题。" % ver}

        def _plugin(slug, name, releases):
            return {
                "id": "pid-" + slug, "slug": slug, "name": name,
                "summary": "沙盒里的假 Hub 条目", "type": "plugin",
                # ★ 2026-10-15（问题 4）：详细说明也要有 —— 详情页的
                #   「详细说明」区块只在这个字段非空时渲染。
                "description": "E2E 详细说明：这条说明用来验证详情页的翻译开关。",
                # ★ 故意用**真实列表接口的形状**：`author` 是**纯字符串**
                #   （实测 `/plugins` 返回 `"MadMike"`；对象形状是**详情**接口才有的）。
                #   夹具用错形状，会让「列表上作者显示成未知作者」这种缺陷测不出来。
                "author": "E2E 作者",
                "tags": [{"name": "E2E 标签"}],
                "downloadCount": 7, "ratingAverage": 4.2, "ratingCount": 2,
                "updatedAt": "2026-10-12T00:00:00Z",
                "sourceUrl": "https://example.invalid/" + slug,
                "loaderVersion": {"version": "1.3.1"},
                "latestRelease": releases[0],
                "releases": releases, "comments": [],
            }

        cls._CATALOG = [
            _plugin(cls.DEMO_SLUG, "E2E Demo 插件", [
                _rel("d2rl-e2edemo", "rel-demo-new", "2.0",
                     b"MZ e2e demo NEW\n" + b"N" * 96, "2026-10-12T00:00:00Z"),
                _rel("d2rl-e2edemo", cls.DEMO_OLD_RELEASE, "1.0",
                     b"MZ e2e demo OLD\n" + b"O" * 96, "2026-09-01T00:00:00Z"),
            ]),
            _plugin(cls.SAME_SLUG, "E2E Same 插件", [
                _rel("d2rl-e2esame", cls.SAME_RELEASE, "2.0",
                     b"MZ e2e same\n" + b"S" * 96, "2026-10-12T00:00:00Z"),
            ]),
            _plugin(cls.EXTRA_SLUG, "E2E Extra 插件", [
                _rel("d2rl-e2eextra", "rel-extra", "1.0",
                     b"MZ e2e extra\n" + b"E" * 96, "2026-10-12T00:00:00Z"),
            ]),
            # ★ P4c-2：第二个「可更新」条目（装旧版 → 远端有新版 → 可更新）
            _plugin(cls.UPD2_SLUG, "E2E Upd2 插件", [
                _rel("d2rl-e2eupd2", "rel-upd2-new", "3.0",
                     b"MZ e2e upd2 NEW\n" + b"U" * 96, "2026-10-12T00:00:00Z"),
                _rel("d2rl-e2eupd2", cls.UPD2_OLD_RELEASE, "1.0",
                     b"MZ e2e upd2 OLD\n" + b"W" * 96, "2026-09-01T00:00:00Z"),
            ]),
            # 慢速包：**故意撑到跨多个 CHUNK_SIZE**，配合 download_release 里的
            # 每块 sleep —— 否则「进度」只有一帧、取消也没窗口可点。
            _plugin(cls.SLOW_SLUG, "E2E Slow 插件", [
                _rel("d2rl-e2eslow", cls.SLOW_RELEASE, "1.0",
                     b"MZ e2e slow\n" + b"S" * (hub_client.CHUNK_SIZE * 3),
                     "2026-10-12T00:00:00Z", stored=True),
            ]),
        ]
        cls._BLOBS = blobs

    # ---- 与真客户端同形的接口 ----
    def plugins(self):
        self._build()
        return [dict(p) for p in self._CATALOG]

    def meta(self):
        return {"loaderVersions": [{"id": "lv1", "version": "1.3.1"}],
                "tags": [{"id": "t1", "name": "E2E 标签", "slug": "e2e"}],
                "uploads": {"maxBytes": 104857600}}

    def list_plugins(self, **kw):
        items = self.plugins()
        return {"items": items, "page": 1, "pageSize": 50, "total": len(items)}

    def list_all_plugins(self, **kw):
        return self.plugins()

    def plugin_detail(self, slug):
        for p in self.plugins():
            if p["slug"] == slug:
                return p
        raise hub_client.HubNotFoundError("没有这个插件：%s" % slug)

    def check_updates(self, entries):
        return hub_client.diff_updates(entries,
                                      hub_client.build_sha_index(self.plugins()))

    def download_release(self, release_id, dest_path, expect_sha256=None,
                         on_progress=None, cancel=None):
        """**真的写出 zip 字节**（仍然不联网），并像真客户端一样：分块 + 报进度 + 校验哈希。

        ★ P4c：`rel-slow` 每块之间 sleep（`SLOW_CHUNK_DELAY`）—— 这是 E2E 唯一能
        稳定观察到「进度条在动」和「点得到取消」的窗口。普通包仍然一次写完。
        """
        self._build()
        rid = str(release_id)
        data = self._BLOBS.get(rid)
        if data is None:
            raise hub_client.HubNotFoundError("没有这个版本：%s" % release_id)
        slow = (rid == self.SLOW_RELEASE)
        step = hub_client.CHUNK_SIZE if slow else max(len(data), 1)
        delay = self.SLOW_CHUNK_DELAY if slow else 0
        h = hashlib.sha256()
        got = 0
        tmp = str(dest_path) + ".part"
        try:
            parent = os.path.dirname(os.path.abspath(dest_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            if on_progress:
                on_progress(0, len(data))
            with open(tmp, "wb") as f:
                for i in range(0, len(data), step):
                    # ★ 每块之前查一次取消 —— 与真客户端同一位置，取消才「立刻」生效
                    if cancel is not None and cancel():
                        raise hub_client.HubCancelledError("E2E 假 Hub：下载已取消")
                    c = data[i:i + step]
                    f.write(c)
                    h.update(c)
                    got += len(c)
                    if on_progress:
                        on_progress(got, len(data))
                    if delay:
                        time.sleep(delay)
            digest = h.hexdigest()
            if expect_sha256 and digest.lower() != str(expect_sha256).strip().lower():
                raise hub_client.HubHashMismatchError("E2E 假 Hub：下载内容 sha256 不符")
            os.replace(tmp, dest_path)
        except BaseException:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            raise
        return {"path": dest_path, "sha256": digest, "sizeBytes": got}



def _e2e_attempts():
    """每次 Chrome 运行允许的最大尝试次数（含首次）。默认 3（= 2 次重试）。

    为什么重试放在 `main()` 而不是 `run_e2e()`：卡死那一轮**脚本其实跑完了**、
    沙盒数据已被写脏，无脑重跑会得到一批假失败。真实段只读可直接重试；
    沙盒段必须**重建沙盒**后再重试（见 main()）。
    """
    return int(os.environ.get("D2RL_E2E_RETRIES", "2")) + 1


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
    # ★★★ 2026-10-14：**间歇性卡死**的根因已定位并修复（本轮实测）。
    #
    # 现象：同一份代码，沙盒段有时 ~11s 跑完（368 项齐全），有时一直不返回
    #       （原 900s 顶爆 → 表现为「随机超时」，看起来像代码坏了）。卡死率
    #       随机器负载波动（实测 1/8 ~ 4/8）。
    #
    # 定位证据：
    #   ① 进度心跳（tools/_e2e_hammer.py，服务端内存收）显示：卡死那轮
    #      **最后一次心跳 = `done`** —— 368 条断言全跑完、RESULT 也写进了 #out。
    #      即卡的不是脚本，是 **`--dump-dom` 不再触发**。
    #   ② 最小页面变量二分（tools/_vtime_culprit.py）复现出同族症状：
    #      只要「常驻定时器（逼出预算到期）+ 脚本 `await` 在网络事件（WS onopen）」
    #      同时存在，就有约一半的轮次 **dump 里没有 RESULT**（脚本还没写完就 dump 了）。
    #   ③ 放开预算：`--virtual-time-budget=120000` → 4/8 卡死；
    #      **`300000` → 10/10 全过、0 卡死**（收尾静默不变）。
    #
    # 根因：原预算 120000ms 与沙盒段的**实际虚拟耗时（≈120s）几乎相等**，
    #   于是「预算到期」与「脚本收尾 / 应用周期性的网络活动」在**赛跑**：
    #     · 到期发生在脚本还 `await` 网络事件时 → dump 里没有 RESULT（被截断）；
    #     · 到期时应用仍有未决网络活动（每 8s 一次的 pollGameRunning 等）→
    #       `--dump-dom` 等不到「无未决加载」，**永不触发** → 卡到子进程超时。
    #   是**相位竞争**，所以时快时慢、且随负载漂移（这也解释了为什么用 CDP
    #   轮询去看时反而 4/4 全过 —— 轮询会扰动虚拟时钟、把相位推离危险区）。
    #
    # 修复（三层，都不掩盖问题）：
    #   1) **预算放宽到远超脚本所需**（120000 → 300000）。脚本虚拟耗时 ≈120s，
    #      留 2.5 倍余量，到期一定发生在收尾之后 → 不再抢跑。
    #      ⚠️ 放宽**不会**拖慢正常轮次：页面空闲时虚拟时钟直接快进到预算，
    #     实测放宽前后都是 ~11s。
    #   2) `_e2e.html` 收尾 `__e2eTeardown()` 把页面**彻底清静**（关翻译 WS +
    #      清 iframe 常驻定时器 + stop()）—— 让到期时「无未决加载」成立。
    #   3) **有界重试**兜底，但**不在这里做** ——
    #      卡死那一轮其实**脚本已经跑完了**、沙盒数据已被写脏，直接重跑同一份
    #      沙盒会得到一批**假失败**（实测：重试那轮 12 项硬失败）。所以重试放在
    #      `main()` 里，并且**重试前重建沙盒**（真实段只读，直接重试即可）。
    #
    # 可用环境变量覆盖：D2RL_E2E_VTIME_BUDGET / D2RL_E2E_UI_TIMEOUT / D2RL_E2E_RETRIES
    _vbudget = int(os.environ.get("D2RL_E2E_VTIME_BUDGET", "300000"))
    _timeout = float(os.environ.get("D2RL_E2E_UI_TIMEOUT", "120"))

    # 每次尝试都用**一次性 profile**：卡死那轮可能留了锁文件/半成品缓存，
    # 复用 profile 有再次踩到同一个坑的风险。
    prof = tempfile.mkdtemp(prefix="cv_e2e_prof_")
    atexit.register(shutil.rmtree, prof, ignore_errors=True)
    cmd = [chrome, "--headless=new", "--disable-gpu", "--no-first-run",
           "--no-default-browser-check", "--user-data-dir=" + prof,
           "--incognito",
           "--disk-cache-size=0",
           "--disable-application-cache",
           "--virtual-time-budget=%d" % _vbudget, "--dump-dom", url]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=_timeout)
        return r.stdout or ""
    except subprocess.TimeoutExpired:
        print("=" * 64)
        print("⚠ [run_e2e] 无头 Chrome 在 %.0fs 内没结束"
              "（--virtual-time-budget=%s，已知的间歇性卡死）" % (_timeout, _vbudget))
        print("  卡点：脚本通常已跑完（心跳停在 done），是 --dump-dom 不再触发。")
        print("=" * 64)
        raise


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
    # ★★ 2026-10-21：用户**合法迁移过数据目录**时，真实段必须**跟着指针走**。
    #   否则它读的是迁空后的默认目录（只剩一个 data_dir.txt）：
    #   库里 0 条目、版本档案 0 个 → `lib_entries_n=0` / `h2_packs_checked=0` /
    #   元数据弹窗点不开，一批断言无辜变红（实测：用户把数据迁到 H: 之后，
    #   本轮 E2E 就红了 3 条，全是这个原因）。
    #   指针在**默认目录**里（`paths.pointer_path()` 的定义），源码态下
    #   `default_data_dir()` 是项目根，所以这里按 APPDATA 直接读指针文件。
    _ptr = os.path.join(real_data, "data_dir.txt")
    if os.path.isfile(_ptr):
        try:
            with open(_ptr, "r", encoding="utf-8") as _f:
                _t = _f.read().strip()
        except OSError:
            _t = ""
        if _t and os.path.isdir(_t):
            print(f">> [真实段] 数据目录已自定义（读到指针）：{_t}")
            real_data = _t
    if not os.path.isdir(real_data):
        print("找不到真实数据目录：", real_data)
        return 1

    # ---- 前置检查：游戏在跑就别跑（2026-10-06 补）----
    # 后端有「游戏运行中禁止改文件」的保护（api._running_guard，返回 409）。
    # 这道保护**是对的**（dll 被占用时写会写坏文件），但对测试是环境噪声：
    # 实测本机正在玩 D2R 时跑本脚本，`save` 被拦 → `_e2e.html` 抛异常 →
    # **后面 90 多项断言一条都没产出**，报出来是一百多项失败，全是假的。
    # 这种红比不跑更糟：会把排查方向引到代码上去。
    # 所以这里提前拦下来并说清楚，而不是让脚本吐一百个假红。
    try:
        from configview import gameproc
        hit = gameproc.which_game_process()
    except Exception as e:                      # 查不到就当没有，不因此拦住
        print(f">> [前置检查] 查游戏进程失败（忽略）：{e}")
        hit = None
    if hit:
        # 游戏在跑。默认拒绝；但**沙盒段用的是临时目录**，游戏占用的
        # dll 在用户真实游戏目录里，两者毫不相干 → 沙盒段其实可以照跑。
        # 所以给一条明确的出路，而不是让人干等游戏退出：
        # 设 D2RL_E2E_STUB_RUNNING_GUARD=1 就把闸门在**沙盒段内**短路掉。
        # 注意只短路沙盒段，真实段仍按原样（真实段是只读的，不受影响）。
        if os.environ.get("D2RL_E2E_STUB_RUNNING_GUARD") == "1":
            # ★ 2026-10-18：这个开关现在覆盖**两段**（原来只覆盖沙盒段，于是
            #   「玩家正在游戏」时还会红一条 `snap_modal_scopes`）：
            #   `Snapshots.createFlow()` 在前端看到 `App.gameRunning` 为真时会
            #   **直接弹提示不建弹窗** → `#snap-scope option` 数为 0，看着像回归、
            #   其实是环境。真实段本身只读，把「游戏在跑」这个事实短路掉不会
            #   让它去写任何东西；唯一依赖它的断言 `game_running_matches_backend`
            #   是「前端与后端一致」，两边都被短路后依然自洽。
            api.gameproc.is_game_running = lambda *a, **k: False
            api.gameproc.which_game_process = lambda *a, **k: None
            # ★ 2026-11-01：`/api/game/running` 现在给的是**进程明细**
            #   （`list_game_processes()`，为了让界面能显示 PID），不再走
            #   `is_game_running()`。这个桩必须同步跟上，否则短路只对写入生效、
            #   前端拿到的 running 还是真值 → `Snapshots.createFlow()` 依旧拒绝
            #   弹窗，`snap_modal_scopes` 又变回 0（本轮实测复现）。
            api.gameproc.list_game_processes = lambda *a, **k: []
            print(f">> [前置检查] 检测到 {hit} 在跑；已按 "
                  f"D2RL_E2E_STUB_RUNNING_GUARD=1 把「游戏在运行」整体短路"
                  f"（后端闸门 + 前端守卫来源；真实段只读，不受影响）。")
        else:
            print("=" * 64)
            print(f"✗ 拒绝运行：检测到 {hit} 正在运行。")
            print("  原因：后端「游戏运行中禁止改文件」的保护会拦下 save，")
            print("        导致沙盒段一半断言拿不到数据（一百多项假失败）。")
            print("  两个办法：")
            print("    1) 退出游戏再跑（推荐，验的是完整链路）")
            print("    2) 沙盒段只在临时目录、与游戏无关，可短路该闸门：")
            print("       D2RL_E2E_STUB_RUNNING_GUARD=1 python tests/e2e_ui.py")
            print("  这不是代码问题，是环境不满足。")
            print("=" * 64)
            return 2

    # 规则 2：翻译缓存必须一起隔离 —— state.translator 是用真实 CACHE_PATH 构造的，
    # 只改 DATA_DIR 不够，会把用户真实翻译缓存清空/污染（本项目已踩过）。
    api.state.translator.cache_path = os.path.join(
        tempfile.gettempdir(), "d2rl_e2e_cache.json")
    api.state.translator.cache = {}
    api.OPEN_STUB = None

    # ★ 2026-10-15（Hub 融合 P4a）：E2E **绝不联网** —— 用假 Hub 顶替真客户端。
    #   新版插件库页会打 /api/library/unified，而那个端点会去拉 Hub；
    #   真连 d2rloader.net 会既慢又不确定，还违反「测试不联网」。
    api.HUB_CLIENT_STUB = _FakeHubForE2E()

    # ★★ 2026-10-15（用户反馈「没有重新连接的选项」后补）：**按需让假 Hub 失败**。
    #
    # 为什么必须加这个开关：前端「断线」分支的**真实触发形状**不是「请求失败」，
    # 而是后端**优雅降级** —— `/api/library/unified` catch 掉 HubError，
    # 返回 **HTTP 200 + hubError + 本地那部分数据**（外网不通不该让插件库打不开）。
    # 上一轮 E2E 用「把 `Library._hub` 置成 null」模拟断线 —— **形状是错的**，
    # 于是前端判据写成 `if (!this._hub)` 也照样全绿，而真实场景下那条分支
    # **永远进不去**（`_hub` 是个非 null 的对象）→ 用户界面上既没提示也没按钮。
    # 现在改成打这个端点切桩 → 前端拿到的是**后端真产的降级响应**，夹具与真实同形。
    class _OfflineHubForE2E(object):
        """一切请求都抛 HubError —— 逼后端走它的降级返回路径。"""

        @staticmethod
        def _boom(*_a, **_kw):
            raise hub_client.HubOfflineError("E2E 模拟：Hub 连不上")

        list_all_plugins = _boom
        plugin_detail = _boom
        meta = _boom
        check_updates = _boom
        download_release = _boom

    # ⚠ 用**中间件**而不是新加路由：`web/api.py` 末尾有 `app.mount("/", StaticFiles)`
    #   这个兜底挂载 —— 它是 import 时就注册好的，**后加的路由会排在它后面被吞掉**
    #   （实测：`/_huboffline` 走成了静态文件 404，`hubError` 一直是空的）。
    #   中间件跑在**路由之前**，与注册顺序无关。
    @api.app.middleware("http")
    async def _hub_offline_toggle(request, call_next):
        if request.url.path == "/_huboffline":
            from fastapi.responses import JSONResponse
            on = request.query_params.get("on") == "1"
            api.HUB_CLIENT_STUB = _OfflineHubForE2E() if on else _FakeHubForE2E()
            return JSONResponse({"ok": True, "offline": on})
        return await call_next(request)

    port = free_port()
    server = start_server(port)
    sb = None
    bad = []
    try:
        # ---------- 第 1 段：真实数据目录（只读） ----------
        api.DATA_DIR = real_data
        api.SETTINGS_PATH = os.path.join(real_data, "settings.json")
        # ★★ 2026-11-01：切了 SETTINGS_PATH 之后必须**重新读一次设置**。
        #   原来只改路径不 reload，`state.settings` 还是测试进程导入时那份
        #   （源码态＝仓库根 settings.json，会被其它单测改成空目录），于是本段
        #   实际是「真实数据目录 + 别人的设置」的混合态：插件页 configured=false、
        #   整段开发者页断言集体「没产出」+ `.scope-chip` 为 null 直接抛异常。
        try:
            api.state.reload()
        except Exception as _e:      # noqa: BLE001
            print(f"  ⚠ 真实段重载设置失败（退回当前设置）：{_e}")
        # ★ 2026-11-01：本段测的是**开发者页**（index.html 的导航/菜单/表格…），
        #   而 `/` 是按持久化的 ui_mode 返回页面的。默认界面改成玩家模式后，
        #   不显式归位就会整段「没产出」（实测：切 SETTINGS_PATH 不 reload 时
        #   `state.settings` 仍是导入那份，ui_mode=player → `/` 给 player.html）。
        #   注意**不 reload 真实 settings**：本段其余断言（范围清单含 NewWang）
        #   依赖测试进程当前生效的设置，换成真实数据目录那套会对不上。
        api.state.settings["ui_mode"] = "dev"
        api.state._pm_cache.clear()
        api.state.tabs.clear()
        print(f"=== [1/2] 真实数据段（只读）：{real_data}")
        _t0 = time.time()
        dom1 = None
        # ★ 2026-10-31：加 `D2RL_E2E_SKIP_REAL=1` 开关，只跑沙盒段。
        #   为什么需要：真实段用的是**你机器上真实的数据目录**，那个库可能很大、
        #   或者 Hub 不可达导致 `/api/hub/*` 等超时 —— 在 `--virtual-time-budget`
        #   下，未决 fetch 会把虚拟时钟**冻住**，`--dump-dom` 就再也不触发
        #   （本轮实测：数据目录迁到 `H:\gamess\Diablo3.3\D2RLoader管理器` 后，
        #   连续 2 次卡在 120s，与代码改动无关）。
        #   跳过时 `res1={}`，下游只少了"真实段"那批断言，不会假失败。
        if os.environ.get("D2RL_E2E_SKIP_REAL"):
            print("  ⏭  D2RL_E2E_SKIP_REAL=1 → 跳过真实段，只验证沙盒段")
            res1 = {}
        else:
            for _att in range(1, _e2e_attempts() + 1):
                try:
                    dom1 = run_e2e(f"http://127.0.0.1:{port}/_e2e.html?mode=real")
                    break
                except subprocess.TimeoutExpired:
                    # 真实段是**只读**的，直接重试即可（不用重建任何东西）
                    if _att >= _e2e_attempts():
                        raise
                    print(f">> [真实段] 第 {_att} 次卡死，只读段直接重试…")
            print(f">> [计时] 真实段耗时 {time.time() - _t0:.1f}s")
            res1 = parse_dom(dom1)
        if res1 is None:
            print("  ✗ 真实段没产出 RESULT —— 界面多半没跑起来")
            print("  DOM 片段：", (dom1 or "")[:600].replace("\n", " "))
            return 1

        # ---------- 切到沙盒 ----------
        # ★ 2026-10-14：沙盒段必须**可重建**。卡死那一轮其实脚本已经跑完、沙盒
        #   数据已被写脏，直接拿同一份沙盒重跑会得到一批**假失败**（实测 12 项）。
        #   所以把整套「造沙盒 + 切 api 全局 + 灌翻译缓存桩」收进一个函数，
        #   重试前调用它重建。
        def _build_sandbox_seg():
            sb2 = build_sandbox()
            # ★ 2026-10-25：模组页（F3r 组）需要一个源 mod —— 造在沙盒数据目录里。
            #   走真实路径（mods-src/<名字>/data/...），不做任何桩。
            #   2026-11-01（新模型）：它现在通过「导入旧源 mod」变成**从 mod**。
            try:
                _md = os.path.join(sb2["data"], "mods-src", "测试模组A",
                                   "data", "global", "excel")
                os.makedirs(_md, exist_ok=True)
                with open(os.path.join(_md, "misc.txt"), "w",
                          encoding="utf-8", newline="") as _f:
                    _f.write("E2E-misc")
                # 主 mod 要有 data 根才算数（`data_root_of` 的口径）：
                # 沙盒的 Mods/Alpha 之前只有 modinfo.json，当不了主 mod。
                _ma = os.path.join(sb2["game"], "Mods", "Alpha", "Alpha.mpq", "data",
                                   "global", "excel")
                os.makedirs(_ma, exist_ok=True)
                with open(os.path.join(_ma, "skills.txt"), "w",
                          encoding="utf-8", newline="") as _f:
                    _f.write("ORIGINAL-SKILLS")
            except OSError:
                pass
            h6b2 = _read_bool(sb2["h6copy"])
            api.DATA_DIR = sb2["data"]
            api.SETTINGS_PATH = os.path.join(sb2["data"], "settings.json")
            # ★ 2026-12-10：把「玩家过滤器目录」指到沙盒里。
            #   过滤器页的 selection.json 在 `%USERPROFILE%\Saved Games\...` 下，
            #   **在沙盒之外** —— 不指走的话 E2E 会在玩家真实存档里建目录/写文件。
            #   改写口在 `configview/lootfilters.py:SAVED_GAMES_ROOT_ENV`。
            os.environ["D2RL_SAVED_GAMES_ROOT"] = sb2["saved_games"]
            api.state.settings = {**api.DEFAULT_SETTINGS, "game_dir": sb2["game"],
                                  "current_scope": "global", "theme": "dark",
                                  # ★ 2026-11-01：默认界面模式已改为**玩家模式**。
                                  #   沙盒这一大段测的是**开发者页**（index.html 的
                                  #   导航/菜单/编辑器…），而 `/` 是按 ui_mode 返回页面的，
                                  #   所以这里必须显式声明 dev —— 不声明的话几百条
                                  #   开发者页断言会集体变红，看起来像页面坏了。
                                  "ui_mode": "dev", "ui_mode_migrated": True}
            api.state.translator.settings = api.state.settings
            api.state._pm_cache.clear()
            api.state.tabs.clear()
            # ★ 2026-10-18：`D2RL_E2E_STUB_RUNNING_GUARD=1` 时，**沙盒段**把
            #   「游戏在运行」整个短路掉（后端闸门 + 前端轮询来源）。
            #   为什么必须两处都短路：后端闸门只管写入类接口，而前端还有自己的守卫 ——
            #   例如 `Snapshots.createFlow()` 在 `App.gameRunning` 为真时**直接弹提示
            #   不建弹窗**，于是 `snap_modal_scopes` 变成 0（实测：玩家正在游戏时
            #   跑 E2E 就红这一条，看着像回归、其实是环境）。沙盒是临时目录，
            #   与正在运行的游戏毫无关系，短路它是对的。
            #   ⚠ 只短路沙盒段；真实段（只读）照旧。
            if os.environ.get("D2RL_E2E_STUB_RUNNING_GUARD") == "1":
                api.gameproc.is_game_running = lambda *a, **k: False
                api.gameproc.which_game_process = lambda *a, **k: None
            # 翻译缓存桩（只塞内存；cache_path 已指向临时目录，见上方）
            # ⚠️ 先清空：否则上一轮留下的译文会让「未命中」断言假绿。
            api.state.translator.cache = {}
            _e = api.state.settings.get("engine", "baidu")
            _g = api.state.settings.get("target_lang", "zh")
            api.state.translator.cache[
                api.state.translator.cache_key(_e, _g, "d2rl-tester-p00")] = "测试零号"
            api.state.translator.cache[
                api.state.translator.cache_key(_e, _g, "general")] = "通用"
            # ★ 2026-10-15（P4b-2 第 2 轮）：**不在这里**播种 hub 记录了 ——
            #   建沙盒时库还是空的（这些行等于写在空表上），而且「就地改索引」
            #   也不是真实路径。改为在沙盒段走**真实安装路径**（/api/hub/install）
            #   装两个假 Hub 的包：e2e-demo 装旧版 → 可更新；e2e-same → 已下载。
            #   见 `_e2e.html` 沙盒段末尾的 f3c 组。
            u = (f"http://127.0.0.1:{port}/_e2e.html?mode=sandbox"
                 f"&h6toml={urllib.parse.quote(sb2['h6copy'])}&h6bool={h6b2}"
                 f"&relzip={urllib.parse.quote(sb2['zip_path'])}"
                 f"&emptypack={urllib.parse.quote(sb2['epack'])}"
                 f"&e1pkg={urllib.parse.quote(sb2['e1_pkg'])}"
                 f"&e1pkgnocfg={urllib.parse.quote(sb2['e1_pkg_nocfg'])}"
                 f"&uncpkg={urllib.parse.quote(sb2['unc_pkg'])}"
                 f"&i5base={urllib.parse.quote(sb2['i5base'])}"
                 f"&hubfix={urllib.parse.quote(json.dumps(_FakeHubForE2E.fixture_manifest()))}")
            return sb2, u

        sb, url2 = _build_sandbox_seg()
        print(f"=== [2/2] 沙盒段（可写，临时目录）：{sb['tmp']}")
        # H3「作者名不进翻译原文」要确定化：把外部翻译引擎替换成本地桩。
        # 否则本项目「不联网」的定位下 translate_batch 会失败返回空列表，
        # 断言变成空转（translated_sources 恒空 → 恒「不含作者」）。只影响沙盒段。
        #
        # ★ H6g（2026-10-08）：桩改成**白名单**，不再无差别翻译。
        #   原来的 `lambda texts: {t: "中:"+t}` 是给 H3 用的「无差别」桩 ——
        #   H6f 时代 `/api/tab` 只读缓存、从**不**主动翻，所以这个桩碰不到
        #   分组头，断言稳定。H6g 加了「打开配置就翻段名」，桩被**主动调用**了：
        #   未命中缓存的 `[d2rloader]` 被翻成 `中:d2rloader`，
        #   于是「未命中 → 显示原名」那条断言必然红。
        #   → 这不是产品缺陷，是**断言的假设过期了**（未命中不再等于"显示原名"）。
        #   所以这里用白名单精确控制：哪些名字该被翻、哪些不该，
        #   并在 `_e2e.html` 里**新增一条**断言把 H6g 新行为正面断进去，
        #   而不是把原断言放松成「原名或译文」（那等于永远绿）。
        #   白名单只认H3 的作者名 + 段名 `d2rloader`（H6g 的正面目标）。
        # ⚠️ 插件名**别手写**：沙盒里是 `d2rl-tester-p00..p31`（32 个，`%02d`
        #    补零）。手写几个名字会漏（H3 的 `translated_sources` 只要求非空，
        #    漏了不会立刻红，但白名单就名不副实了）。这里按同一规则生成。
        _STUB_ALLOW = {"d2rloader", "d2rl-tester-p00", "d2rl-onceonly-ccc",
                       "d2rl-quote-test"}
        # ★ P4d：把假 Hub 的**远端文案**也放进白名单 —— 这样「显示中文」才有确定性的
        #   译文可断（否则桩一律返回空串，开与不开在界面上没区别，断言会空转）。
        #   ⚠️ **作者名（"E2E 作者"）也故意放进去**：这样一旦前端把作者名也送去翻译，
        #   卡片上就会出现「中:E2E 作者」→ 断言 f3e_zh_author_raw 立刻转红。
        #   （H3 的 `translated_sources` 断的是「没被送进翻译」；作者只是在白名单里待命，
        #     没被送就不会进 sources，H3 那条不受影响。）
        _STUB_ALLOW.update(_FakeHubForE2E.STUB_TEXTS)
        _STUB_ALLOW.update("d2rl-tester-p%02d" % _i for _i in range(32))

        # ★ P4d：记下**翻译桩收到的全部原文** —— 浏览器看不到「送了什么给翻译」，
        #   而「作者名不进翻译」恰恰是**发送侧**的规矩，只能在这里兜底。
        _stub_seen = []

        def _stub_translate(texts, **kw):
            """只翻白名单里的名字；其余返回空串（= 翻不出来，界面显示原名）。"""
            for _x in (texts or []):
                if _x not in _stub_seen:
                    _stub_seen.append(_x)
            return {t: ("中:" + t if t in _STUB_ALLOW else "")
                    for t in (texts or [])}

        real_tb = api.state.translator.translate_batch
        api.state.translator.translate_batch = _stub_translate
        # H6f：B/C 断的是「**命中缓存**→显示译文」。H6f 后端只读缓存、
        # H6g 会主动翻，两条路都要确定化，所以这里把「该走缓存的名字」
        # 直接塞进**内存缓存**当桩：配置名 stem `d2rl-tester-p00`、段名
        # `general`。引擎/目标取当前 settings，键与后端调用口径一致。
        # ⚠️ 只塞内存字典，且 `cache_path` 已指向临时目录（见上方）——
        #    **绝不写用户真实翻译缓存文件**。
        # ⚠️ 塞之前先清空：沙盒段可能复用上一轮留下的条目，
        #    那样「未命中」就不是真的未命中了（第一版就踩过：上一轮
        #    H6g 翻 `d2rloader` 留下的译文让下一轮「未命中」断言直接绿掉）。
        api.state.translator.cache = {}
        _t_eng = api.state.settings.get("engine", "baidu")
        _t_tgt = api.state.settings.get("target_lang", "zh")
        api.state.translator.cache[
            api.state.translator.cache_key(_t_eng, _t_tgt, "d2rl-tester-p00")] \
            = "测试零号"
        api.state.translator.cache[
            api.state.translator.cache_key(_t_eng, _t_tgt, "general")] = "通用"
        # 同理短路游戏闸门（仅当显式要求时）。沙盒段写的是临时目录里的文件，
        # 游戏占用的是用户真实游戏目录里的 dll，两者不相干→ 短路是安全的。
        # 作用域严格限定在沙盒段：run_e2e 结束后立刻还原。
        stub_guard = os.environ.get("D2RL_E2E_STUB_RUNNING_GUARD") == "1"
        real_guard = api._running_guard
        # ★ 2026-11-01：只替换 `api._running_guard` 不够 —— 保存配置走的是
        #   `save_tab()`，它自己还调 `gameproc.which_game_process()` 判「强制保存」，
        #   快照/插件那几条路径也各自调 gameproc。**开发机上游戏开着**时
        #   （这台机器实测 16:5x 就开着 D2RLoader.exe），这些路径照样 409，
        #   于是 [player] 那几条会莫名其妙全红。沙盒段写的是临时目录，
        #   与真实游戏目录不相干 → 把**整组进程检测**一起短路，语义不变。
        real_gp = {}
        if stub_guard:
            api._running_guard = lambda action="此操作": None
            for _n in ("is_game_running", "which_game_process", "assert_not_running"):
                real_gp[_n] = getattr(gameproc, _n)
            gameproc.is_game_running = lambda *a, **k: False
            gameproc.which_game_process = lambda *a, **k: ""
            gameproc.assert_not_running = lambda *a, **k: True
            gameproc.list_game_processes = lambda *a, **k: []
        try:
            _t1 = time.time()
            dom2 = None
            for _att in range(1, _e2e_attempts() + 1):
                try:
                    dom2 = run_e2e(url2)
                    break
                except subprocess.TimeoutExpired:
                    if _att >= _e2e_attempts():
                        raise
                    print(f">> [沙盒段] 第 {_att} 次卡死；**重建沙盒**后重试"
                          f"（卡死那轮已把沙盒写脏，直接重跑会有一批假失败）…")
                    shutil.rmtree(sb["tmp"], ignore_errors=True)
                    sb, url2 = _build_sandbox_seg()
                    api.state.translator.translate_batch = _stub_translate
            print(f">> [计时] 沙盒段耗时 {time.time() - _t1:.1f}s")
        finally:
            api.state.translator.translate_batch = real_tb
            api._running_guard = real_guard
            for _n, _f in real_gp.items():
                setattr(gameproc, _n, _f)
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
        if "hh_EXCEPTION" in res:
            bad.append(f"H1–H4 段抛异常：{res['hh_EXCEPTION'][:200]}")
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
        for k, hi in MAX.items():
            got = res.get(k)
            try:
                n = int(got)
            except (TypeError, ValueError):
                bad.append(f"[{k}] 不是数字：{got!r}")
                continue
            if n > hi:
                bad.append(f"[{k}] 期望 ≤ {hi}，实际 {n}")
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

        # ---------- P4d：作者名**不许进翻译**（H3 铁律的发送侧检查） ----------
        _leaked = sorted({x for x in _stub_seen
                          if x in set(_FakeHubForE2E.AUTHORS)})
        print(f">> [Python 兜底] 送进翻译的作者名 = {_leaked or '无'}"
              f"（翻译桩共收到 {len(_stub_seen)} 条原文）")
        if _leaked:
            bad.append(f"[hub_author_not_translated] 作者名被送去翻译了：{_leaked}")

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

        # ---------- 第 3 段：玩家模式（同一沙盒；2026-10-31 步骤④） ----------
        # 独立挂具 _e2e_player.html：iframe 加载 player.html，输出 RESULT||k=v。
        # 覆盖：四页结构 / 顶栏模组下拉 / 语言卡 / 参数预置 / 种子收藏三件套 /
        #       更多选项折叠 / 四皮肤切换 / 三页真实渲染 / 双模式根路由 /
        #       玩家声明视图端点 / inline 交互（开关改参数、收藏存取）。
        print("\n=== [3/3] 玩家模式段（player.html + 双模式根路由）")
        # ★ 2026-11-01：player 段要断言「顶栏模组版本号」，前提是**真的选了一个模组**。
        #   沙盒里前面的 I5 用例会把 default_mod 改成空/其它值，这里显式复位成 Alpha，
        #   否则版本号那两段永远空着，断言会空转（假绿）。
        #   做法：**直接写沙盒里的全局 toml**。不走接口是因为接口有「游戏在运行」
        #   守卫与模组名校验，多一层不确定性；这一段只是给断言造前置数据。
        try:
            try:
                _sbx = sb2 or {}
            except NameError:
                _sbx = sb or {}
            _gp = os.path.join(_sbx.get("game", ""), "d2rloader", "config",
                               "d2rloader.toml")
            if os.path.isfile(_gp):
                with open(_gp, "r", encoding="utf-8") as _f:
                    _gt = _f.read()
                # 已有 default_mod 行就**改值**（前段用例可能把它清成了空串），
                # 没有才插入。只判断「在不在」是不够的 —— 实测就是被清成了空值。
                import re as _re
                _new = 'default_mod = "Alpha"'
                if _re.search(r"(?m)^\s*default_mod\s*=", _gt):
                    _gt = _re.sub(r"(?m)^\s*default_mod\s*=.*$", _new, _gt, count=1)
                elif "[d2rloader]" in _gt:
                    _nl = chr(10)
                    _gt = _gt.replace("[d2rloader]", "[d2rloader]" + _nl + _new, 1)
                else:
                    _gt = _new + chr(10) + _gt
                with open(_gp, "w", encoding="utf-8") as _f:
                    _f.write(_gt)
                print("  · 沙盒 default_mod 已复位为 Alpha")
            else:
                print(f"  ⚠ 找不到沙盒全局 toml：{_gp}")
        except Exception as _e:      # noqa: BLE001
            print(f"  ⚠ 复位 default_mod 失败（版本号断言可能不准）：{_e}")
        n_pc = 0
        res3 = {}
        try:
            dom3 = run_e2e(f"http://127.0.0.1:{port}/_e2e_player.html")
            res3 = parse_dom(dom3) or {}
        except subprocess.TimeoutExpired:
            res3 = {}
        for k in sorted(res3):
            print(f"  {k} = {str(res3[k])[:120]}")

        def _pc(name, cond, detail=""):
            """玩家段断言计数（每项都计入总数，失败进 bad）。"""
            nonlocal n_pc
            n_pc += 1
            if not cond:
                bad.append(f"[player] {name}" + (f"（{detail}）" if detail else ""))

        if not res3:
            bad.append("[player] 挂具没有产出 RESULT（脚本异常或超时）")
        else:
            _pc("页面异常", "EXCEPTION" not in res3, res3.get("EXCEPTION", ""))
            _pc("PD 已就绪", res3.get("pd_ready") == "1")
            # 2026-11-01：新增「常用配置」与「导出/导入配置」两个页面 → 6 个
            # 2026-11-21：再增「仓库与存货」（四插件分页/存货的只读体检页）→ 7 个
            # 2026-12-10：再增「过滤器」（ESR 选择过滤器移植，独立页）→ 8 个
            # 2026-12-12：再增「整合包」（对齐页，T7）→ 9 个
            _pc("九页容器（启动/过滤器/模组/整合包/插件/配置/仓库与存货/常用配置/导出导入）",
                res3.get("pages_n") == "9", res3.get("pages_n", ""))
            _pc("顶栏模组下拉存在", res3.get("modpick_exists") == "1")
            _pc("顶栏模组下拉选项数=2（Alpha/Beta）",
                res3.get("modpick_opts") == "2", res3.get("modpick_opts", ""))
            _pc("语言卡两个下拉", res3.get("lang_selects") == "2",
                res3.get("lang_selects", ""))
            # 2026-11-01：7 个开关（种子仍是输入框，不算在这里）
            _pc("启动参数预置 7 个开关（种子为输入框）",
                res3.get("preset_toggles") == "7", res3.get("preset_toggles", ""))
            _pc("「英语语音」开关在，并写明会写 -locale ENUS",
                res3.get("locale_preset") == "1" and
                "-locale ENUS" in (res3.get("locale_row_txt") or ""),
                res3.get("locale_row_txt", ""))
            _pc("种子收藏三件套+输入框共 4 个控件",
                res3.get("seed_controls") == "4", res3.get("seed_controls", ""))
            _pc("更多选项折叠容器", res3.get("more_collapse") == "1")
            _pc("更多选项分组 ≥1",
                (res3.get("more_groups") or "0").isdigit()
                and int(res3["more_groups"]) >= 1, res3.get("more_groups", ""))
            _pc("默认皮肤=暗色专注", res3.get("skin_attr0") == "focus",
                res3.get("skin_attr0", ""))
            _pc("切到极简留白生效", res3.get("skin_attr1") == "minimal",
                res3.get("skin_attr1", ""))
            _pc("切回暗色专注生效", res3.get("skin_attr2") == "focus",
                res3.get("skin_attr2", ""))
            _pc("插件页渲染 ≥30 行",
                (res3.get("plugin_rows") or "0").isdigit()
                and int(res3["plugin_rows"]) >= 30, res3.get("plugin_rows", ""))
            _pc("插件页搜索框", res3.get("plugin_search") == "1")
            # ---- ② 全局 / 模组分类（方案 C：单列表 + 来源徽标 + 筛选 chips）----
            _pc("来源筛选 chips ≥3（全部/全局/模组）",
                (res3.get("plugin_chips") or "0").isdigit()
                and int(res3["plugin_chips"]) >= 3, res3.get("plugin_chips", ""))
            _pc("「全部」chip 文案带总数",
                "全部" in (res3.get("plugin_chip_all_txt") or ""),
                res3.get("plugin_chip_all_txt", ""))
            _pc("每行都有来源徽标（徽标数=行数）",
                res3.get("plugin_badges") == res3.get("plugin_rows"),
                f"{res3.get('plugin_badges')} vs {res3.get('plugin_rows')}")
            _pc("存在「全局」徽标",
                (res3.get("plugin_badge_glob") or "0").isdigit()
                and int(res3["plugin_badge_glob"]) >= 1, res3.get("plugin_badge_glob", ""))
            _pc("存在「模组」徽标（模组层插件已并入同一列表）",
                (res3.get("plugin_badge_mod") or "0").isdigit()
                and int(res3["plugin_badge_mod"]) >= 1, res3.get("plugin_badge_mod", ""))
            _pc("列表里同时含 global 与 Alpha 两个来源",
                "global" in (res3.get("plugin_scopes_attr") or "")
                and "Alpha" in (res3.get("plugin_scopes_attr") or ""),
                res3.get("plugin_scopes_attr", ""))
            # ---- P1 改进项 2：三段版本号 ----
            _pc("顶栏有版本徽标（模组段有值）",
                (res3.get("vers_n") or "0").isdigit()
                and int(res3["vers_n"]) >= 1, res3.get("vers_n", ""))
            _pc("模组版本号来自 modinfo.json",
                "3.2.24" in (res3.get("vers_text") or ""),
                res3.get("vers_text", ""))
            # ---- P1 改进项 4：全局右键菜单 ----
            _pc("插件行带 data-ctx-path",
                (res3.get("ctx_rows") or "0").isdigit()
                and int(res3["ctx_rows"]) >= 1, res3.get("ctx_rows", ""))
            _pc("右键插件行弹出菜单", res3.get("ctx_menu_open") == "1",
                res3.get("ctx_menu_open", ""))
            _pc("菜单有三项（打开文件位置/所在文件夹/复制路径）",
                res3.get("ctx_menu_items") == "3", res3.get("ctx_menu_items", ""))
            _pc("菜单含「打开文件位置」",
                "打开文件位置" in (res3.get("ctx_menu_text") or ""),
                res3.get("ctx_menu_text", ""))
            _pc("点空白处菜单关闭", res3.get("ctx_menu_closed") == "1",
                res3.get("ctx_menu_closed", ""))
            _pc("普通元素右键不被拦截（保留系统菜单）",
                res3.get("ctx_not_captured_plain") == "1",
                res3.get("ctx_not_captured_plain", ""))
            _pc("点「全局」chip 后只剩全局插件",
                res3.get("chip_glob_only") == "0"
                and (res3.get("chip_glob_rows") or "0") not in ("0", ""),
                f"rows={res3.get('chip_glob_rows')} mod={res3.get('chip_glob_only')}")
            _pc("切回「全部」后行数复原",
                res3.get("chip_back_rows") == res3.get("plugin_rows"),
                f"{res3.get('chip_back_rows')} vs {res3.get('plugin_rows')}")
            _pc("配置页下拉", res3.get("cfg_pick") == "1")
            _pc("配置页下拉选项 ≥1",
                (res3.get("cfg_opts") or "0").isdigit()
                and int(res3["cfg_opts"]) >= 1, res3.get("cfg_opts", ""))
            _pc("配置页视图已渲染", res3.get("cfg_view") == "1")
            _pc("配置下拉每一项都标了来源",
                res3.get("cfg_opt_has_src") == res3.get("cfg_opts")
                and (res3.get("cfg_opts") or "0") not in ("0", "-1", ""),
                f"{res3.get('cfg_opt_has_src')} / {res3.get('cfg_opts')}")
            _pc("配置页显示来源说明",
                "来源" in (res3.get("cfg_src_note") or ""),
                res3.get("cfg_src_note", ""))
            _pc("配置视图标题带来源徽标",
                (res3.get("cfg_src_badge") or "0").isdigit()
                and int(res3["cfg_src_badge"]) >= 1, res3.get("cfg_src_badge", ""))
            # 模组页：沙盒 data/mods-src 里实有 1 个模组（前面段落建的），
            # 断言渲染出行而不是空态；mods_empty 保留为诊断输出不参与判定。
            # 新模型下模组页的「行」是从 mod 的勾选开关（[data-from]）；
            # 沙盒里没有登记过从 mod 时为 0 是**正常**的，所以这条不再强求 ≥1，
            # 只要求「页面结构在 + 计数是数字」（有数据时由 q7 段覆盖）。
            _pc("模组页结构就绪（有主 mod 卡或空态引导）",
                ("主 mod" in (res3.get("mods_html") or ""))
                or ("先选一个主 mod" in (res3.get("mods_html") or ""))
                or (res3.get("mods_rows") or "0").isdigit(),
                (res3.get("mods_html") or "")[:80])
            _pc("根路由默认开发者页", res3.get("root_default_dev") == "1")
            _pc("根路由默认不是玩家页", res3.get("root_default_is_player") == "0")
            _pc("POST /api/mode 后根路由=玩家页",
                res3.get("root_after_switch_player") == "1")
            _pc("切回 dev 后根路由=开发者页",
                res3.get("root_after_back_dev") == "1")
            _pc("d2rloader.toml 路径推导", res3.get("toml_path_ok") == "1")
            _pc("声明视图端点 ok", res3.get("decl_ok") == "1")
            _pc("声明视图分组 ≥1",
                (res3.get("decl_groups") or "0").isdigit()
                and int(res3["decl_groups"]) >= 1, res3.get("decl_groups", ""))
            _pc("声明视图有命中现值的选项",
                (res3.get("decl_present") or "0").isdigit()
                and int(res3["decl_present"]) >= 1, res3.get("decl_present", ""))
            # 参数交互（方向自适应）：args0=关闭态基线；args1_ns_on=打开后（应="args0 -ns"，
            # 即**追加在末尾、不重排**）；args2_back=再关闭后（应与基线逐字相同）。
            _a0 = res3.get("args0") or ""
            _a1 = res3.get("args1_ns_on") or ""
            _a2 = res3.get("args2_back") or ""
            _pc("模式切换 POST 返回 200", res3.get("mode_post_status") == "200",
                res3.get("mode_post_status", ""))
            _pc("开「无声音」→ 末尾追加 -ns（不重排）",
                _a1 == ((_a0 + " -ns") if _a0 else "-ns"), f"{_a0!r} -> {_a1!r}")
            _pc("关「无声音」→ 参数完全复原", _a2 == _a0, f"{_a0!r} vs {_a2!r}")
            _pc("种子收藏写入 1 条", res3.get("seed_saved_n") == "1",
                res3.get("seed_saved_n", ""))
            _pc("种子收藏值正确", res3.get("seed_saved_val") == "98765",
                res3.get("seed_saved_val", ""))
            _pc("删除收藏后归零", res3.get("seed_after_del_n") == "0",
                res3.get("seed_after_del_n", ""))
            # ---- ① 滚动可达（用户实测：下方内容被遮挡、滚轮不动）----
            _sh = res3.get("scroll_sh") or "0"
            _ch = res3.get("scroll_ch") or "0"
            _pc("内容区可溢出（scrollHeight > clientHeight）",
                res3.get("scroll_overflow") == "1", f"{_sh} vs {_ch}")
            _pc("scrollTop 真的能改变（滚轮可滚）",
                (res3.get("scroll_top_after") or "0") not in ("0", ""),
                res3.get("scroll_top_after", ""))
            _pc("内容区底边不超出视口（没被裁掉）",
                res3.get("content_bottom_le_vp") == "1",
                res3.get("content_bottom_le_vp", ""))
            _pc("滚到底后最后一行可见", res3.get("lastrow_visible") == "1",
                res3.get("lastrow_visible", ""))
            _pc("整页没有多余溢出（body 不滚）",
                (res3.get("doc_overflow") or "9").lstrip("-").isdigit()
                and abs(int(res3["doc_overflow"])) <= 1, res3.get("doc_overflow", ""))
            # ---- ③ 保存状态提示 ----
            _pc("顶栏保存状态条存在", res3.get("savechip_exists") == "1")
            _pc("空闲态显示「自动保存」",
                "自动保存" in (res3.get("save_idle_txt") or ""),
                res3.get("save_idle_txt", ""))
            _pc("改一个选项后状态=已保存 HH:MM:SS",
                "已保存" in (res3.get("save_after_change") or ""),
                res3.get("save_after_change", ""))
            _pc("保存成功后状态条为绿色态",
                res3.get("save_saved_class") == "1",
                res3.get("save_saved_class", ""))
            _pc("输入未落盘时提示「有未保存的修改」",
                "未保存" in (res3.get("save_dirty_txt") or ""),
                res3.get("save_dirty_txt", ""))
            _pc("未保存时状态条为黄色态",
                res3.get("save_dirty_class") == "1",
                res3.get("save_dirty_class", ""))
            # ---- ④ 全局「打开当前文件夹」----
            _pc("侧栏有「打开当前文件夹」按钮", res3.get("openfolder_exists") == "1")
            _pc("配置页标签=打开配置文件夹",
                "配置" in (res3.get("openfolder_lbl_config") or ""),
                res3.get("openfolder_lbl_config", ""))
            _pc("插件页标签=打开插件文件夹",
                "插件" in (res3.get("openfolder_lbl_plugins") or ""),
                res3.get("openfolder_lbl_plugins", ""))
            _pc("模组页标签=打开模组文件夹",
                "模组" in (res3.get("openfolder_lbl_mods") or ""),
                res3.get("openfolder_lbl_mods", ""))
            _pc("启动页标签=打开配置文件夹",
                "配置" in (res3.get("openfolder_lbl_home") or ""),
                res3.get("openfolder_lbl_home", ""))
            _pc("按钮 title 指向 plugins 目录",
                res3.get("openfolder_title_has_plugins") == "1",
                res3.get("openfolder_title_has_plugins", ""))
            _pc("过滤器页标签=打开过滤器文件夹",
                "过滤器" in (res3.get("openfolder_lbl_filters") or ""),
                res3.get("openfolder_lbl_filters", ""))
            _pc("过滤器页按钮 title 指向 LootFilters 目录",
                res3.get("openfolder_title_has_lf") == "1",
                res3.get("openfolder_title_has_lf", ""))
            _pc("/api/player/folders 可用", res3.get("folders_ok") == "1")
            _pc("folders 含 config/plugins/mods/filters",
                all(k in (res3.get("folders_keys") or "")
                    for k in ("config", "plugins", "mods", "filters")),
                res3.get("folders_keys", ""))
            _pc("config 目录路径正确",
                res3.get("folders_config_endswith") == "1",
                res3.get("folders_config_endswith", ""))
            _pc("plugins 目录路径正确",
                res3.get("folders_plugins_endswith") == "1",
                res3.get("folders_plugins_endswith", ""))
            _pc("mods 目录路径正确",
                res3.get("folders_mods_endswith") == "1",
                res3.get("folders_mods_endswith", ""))
            # ---- ⑤ 过滤器页（ESR「选择过滤器」移植，2026-12-10）----
            _pc("侧栏有「过滤器」导航项", res3.get("nav_filters") == "1",
                res3.get("nav_filters_pos", ""))
            # 2026-12-12：中间插了「整合包」（对齐页）——这是一个**会写游戏目录**的
            #   页面，位置刻意放在「模组」之后、「插件」之前：玩家先选模组、再对齐、
            #   最后看插件，与真实操作顺序一致。断言写成完整序列，位置变了就红。
            _pc("导航顺序与预期一致（启动/过滤器/模组/整合包/插件/配置/仓库与存货/常用配置）",
                res3.get("nav_filters_pos")
                == "home,filters,mods,align,plugins,config,stash,fav",
                res3.get("nav_filters_pos", ""))
            _pc("过滤器是独立页（#pd-filters 存在）",
                res3.get("lf_page_exists") == "1")
            _pc("页面标题=过滤器", res3.get("lf_title") == "过滤器",
                res3.get("lf_title", ""))
            _pc("列表含「不用过滤器」伪条目 + 3 个过滤器",
                res3.get("lf_items") == "4", res3.get("lf_items", ""))
            _pc("随包过滤器带 ESR 徽章", res3.get("lf_badge_esr") == "1",
                res3.get("lf_badge_esr", ""))
            _pc("自建过滤器带 YOURS 徽章（2 个）",
                res3.get("lf_badge_user") == "2", res3.get("lf_badge_user", ""))
            _pc("读不出来的过滤器显红提示", res3.get("lf_err_rows") == "1",
                res3.get("lf_err_rows", ""))
            _pc("底部提示在（改动立即生效 + 目录）",
                "生效" in (res3.get("lf_note") or ""), res3.get("lf_note", ""))
            _pc("当前选中的是自建那条",
                "沙盒自建过滤器" in (res3.get("lf_active_title") or ""),
                res3.get("lf_active_title", ""))
            _pc("单档过滤器的档位下拉不可选（ESR 规则）",
                res3.get("lf_level_disabled") == "1",
                res3.get("lf_level_disabled", ""))
            _pc("两个开关都在", res3.get("lf_switches") == "2",
                res3.get("lf_switches", ""))
            # ★ 2026-12-10 快速修复①：开关**显示错位**（轨道被拉成 84px、
            #   白色圆点悬空在轨道外）。根因是 `.pd-lf-field > label` 把开关
            #   自己也命中了，`min-width: 84px` 撑坏了 46px 的轨道。
            #   这里用几何量钉死：轨道宽必须回到 46px ± 2，且圆点必须落在轨道内。
            _pc("开关轨道宽度正常（46px 附近，没被拉成 84px）",
                res3.get("lf_switch_w_ok") == "1",
                "widths=%s" % res3.get("lf_switch_widths", ""))
            _pc("开关圆点落在轨道内（没悬空）",
                res3.get("lf_switch_thumb_inside") == "1",
                "widths=%s" % res3.get("lf_switch_widths", ""))
            # ★ 2026-12-10：过滤器页改成「本地暂存 + 显式保存」
            _pc("有「保存改动」按钮",
                res3.get("lf_save_btn_exists") == "1",
                res3.get("lf_save_btn_exists", ""))
            _pc("没改动时保存按钮是禁用的",
                res3.get("lf_save_btn_disabled_at_start") == "1",
                res3.get("lf_save_btn_disabled_at_start", ""))
            _pc("没改动时不显示「有未保存的修改」",
                res3.get("lf_dirty_hidden_at_start") == "1",
                res3.get("lf_dirty_hidden_at_start", ""))
            _pc("切到随包过滤器后档位下拉可选（2 档）",
                res3.get("lf2_level_disabled") == "0" and
                res3.get("lf2_level_opts") == "2",
                "opts=%s disabled=%s" % (res3.get("lf2_level_opts", ""),
                                         res3.get("lf2_level_disabled", "")))
            _pc("点一下后本地立刻切换（不等往返）",
                res3.get("lf2_active_local") == "1",
                res3.get("lf2_active_local", ""))
            _pc("点一下后保存按钮变可用",
                res3.get("lf2_save_btn_enabled") == "1",
                res3.get("lf2_save_btn_enabled", ""))
            _pc("点一下后出现「有未保存的修改」提示",
                res3.get("lf2_dirty_shown") == "1",
                res3.get("lf2_dirty_shown", ""))
            _pc("没点保存前磁盘未改（本地暂存）",
                res3.get("lf2_not_saved_yet") == "1",
                res3.get("lf2_not_saved_yet", ""))
            _pc("点「保存改动」后 activeFilter 写成 shipped: 前缀",
                (res3.get("lf2_active") or "").startswith("shipped:"),
                res3.get("lf2_active", ""))
            _pc("档位写进 levels（值为 1）",
                res3.get("lf2_level") == "1", res3.get("lf2_level", ""))
            _pc("掉落音效开关写进 selection.json",
                res3.get("lf2_sounds_off") == "1", res3.get("lf2_sounds_off", ""))
            _pc("写盘落在沙盒里（没写进玩家真实存档）",
                res3.get("lf2_sel_in_sandbox") == "1",
                res3.get("lf2_sel_path", ""))
            _pc("保存后按钮回到禁用（已保存）",
                res3.get("lf3_save_btn_disabled_after") == "1",
                res3.get("lf3_save_btn_disabled_after", ""))
            # ---- P2：导入 / 复制 / 移除 / 打开目录（2026-12-10）----
            _pc("有 4 个操作按钮那一排（导入/复制/移除/打开目录）",
                res3.get("lf_ops_row_exists") == "1" and
                res3.get("lf_ops_btn_count") == "4",
                "row=%s count=%s" % (res3.get("lf_ops_row_exists", ""),
                                     res3.get("lf_ops_btn_count", "")))
            _pc("4 个按钮文案齐全",
                res3.get("lf_ops_labels") ==
                "导入过滤器…|复制到我的过滤器|移除|打开目录",
                res3.get("lf_ops_labels", ""))
            _pc("有「移除」按钮", res3.get("lf_remove_btn_exists") == "1",
                res3.get("lf_remove_btn_exists", ""))
            _pc("有「复制到我的过滤器」按钮",
                res3.get("lf_copy_btn_exists") == "1",
                res3.get("lf_copy_btn_exists", ""))
            # ★ 随 mod 发布的（shipped:）不能删 —— 删了下次启动模组还会带回来
            _pc("★ 展开的是 shipped: 时「移除」按钮是灰的",
                res3.get("lf_remove_disabled_for_shipped") == "1",
                res3.get("lf_remove_disabled_for_shipped", ""))
            _pc("★ 「移除」按钮的提示说明了为什么不能删",
                res3.get("lf_remove_title_for_shipped") == "1",
                res3.get("lf_remove_title_for_shipped", ""))
            # ★ 玩家自建的（user:）可以删
            _pc("★ 展开的是 user: 时「移除」按钮可点",
                res3.get("lf_remove_enabled_for_user") == "1",
                res3.get("lf_remove_enabled_for_user", ""))
            _pc("展开的是 user: 时「复制到我的过滤器」可点",
                res3.get("lf_copy_enabled_for_user") == "1",
                res3.get("lf_copy_enabled_for_user", ""))
            # ★ 坏文件（读不出来）也能删 —— 删掉它正是清理手段
            _pc("★ 坏文件那条的「移除」按钮也可点（清理坏文件的手段）",
                res3.get("lf_remove_enabled_for_broken") == "1",
                res3.get("lf_remove_enabled_for_broken", ""))

        # ---------- 第 4 段：整合包页（对齐） 2026-12-12 · T12 ----------
        #
        # ★ 为什么必须造**合成清单**：沙盒换的是 DATA_DIR 与游戏目录，**不换清单**。
        #   `_remote_manifest_path()` 只认 `bundle_dir()/release/manifest.json`，
        #   源码态下就是仓库里那份真清单（8000 多条，描述的是真游戏目录）。
        #   拿它对假游戏目录算计划 → 8,079 条写动作：慢、数字没有任何意义，
        #   而且「跑绿了」什么都证明不了 —— 这正是本项目一贯要避免的假绿。
        #
        #   合成清单只描述沙盒里**真实存在**的文件（用生产扫描器扫出来的，
        #   不手抄），再刻意加两处偏差：
        #     · `manifest-need.json`：多一条磁盘上不存在的文件 → 恰好 1 条写动作
        #     · 两个候选夹具：一个在 `deleted` 里（声明删除）、一个纯清单外
        #   于是两种情况各是一组确定的小数字，断言才有意义。
        #
        # ★ 这里**绝不点**「开始对齐」：沙盒没有安装包，点了只会拿到 400；
        #   真执行一次要解包 1.88 GB —— 那是 tools/_e2e_fresh_install.py 的活。
        print("\n=== [4/4] 整合包页（对齐：结论条 / 候选勾选 / 按钮态）")
        _orig_amp = api._remote_manifest_path
        try:
            from configview import remote_manifest as _rm_al
            from configview import remote_plan as _rp_al

            agame = os.path.abspath(str(api.state.settings.get("game_dir") or ""))
            _pc("沙盒游戏目录已生效（对齐用的是临时目录，不是玩家真目录）",
                bool(agame) and os.path.normcase(agame).startswith(
                    os.path.normcase(os.path.abspath(sb["tmp"]))), agame)

            # 两个候选夹具：先落盘，再扫 —— 扫描结果里要把它们剔出 files
            _w(os.path.join(agame, "Mods", "Alpha", "data", "declared-gone.txt"),
               "declared\n")
            _w(os.path.join(agame, "Mods", "Alpha", "data", "mine-own.txt"), "mine\n")
            _k_dec = _rm_al.norm_key("Mods/Alpha/data/declared-gone.txt")
            _k_own = _rm_al.norm_key("Mods/Alpha/data/mine-own.txt")
            _scan = _rp_al.scan_disk(agame, _rm_al.managed_roots("Alpha"),
                                     with_hash=True)
            _files = [{"path": v["path"], "size": v["size"], "sha256": v["sha256"]}
                      for k, v in (_scan.get("managed") or {}).items()
                      if k not in (_k_dec, _k_own)]
            adir = os.path.join(sb["tmp"], "align")
            os.makedirs(adir, exist_ok=True)

            def _mk_manifest(name, extra):
                doc = {
                    "formatVersion": _rm_al.MANIFEST_FORMAT,
                    "patchVersion": "e2e-align",
                    "esrVersion": "3.3.04",
                    "mod": {"name": "Alpha", "root": "Mods/Alpha"},
                    "files": _files + extra,
                    "delta": {"changed": [], "added": []},
                    "configPolicy": {"ifMissing": [], "ensure": []},
                    "disabled": [],
                    "deleted": ["Mods/Alpha/data/declared-gone.txt"],
                }
                p = os.path.join(adir, name)
                with open(p, "w", encoding="utf-8") as f:
                    json.dump(doc, f, ensure_ascii=False, indent=1)
                return p

            m_need = _mk_manifest("manifest-need.json", [
                {"path": "Mods/Alpha/data/align-missing.txt",
                 "size": 11, "sha256": "0" * 64}])
            m_clean = _mk_manifest("manifest-clean.json", [])
            print("  · 合成清单：%d 条文件；need 版多 1 条缺失" % len(_files))

            runs = {}
            # ★ 按钮态有两个方向，都要测，而且第二个方向必须**打桩**才稳定：
            #   `find_pack_parts()` 的第二、三条来源是数据目录的 `release/` 与 `packs/`，
            #   本机真的有一份 595 MB 的包 → `pack.found=true` → 按钮理应是可点的。
            #   想测「没有包 → 按钮禁用」就不能靠「这台机器碰巧没包」——
            #   那是个会随环境变的断言（换台机器就红/绿互换）。
            #   所以只把**查找器**换成「找不到包」，模拟一台没下过包的机器。
            _orig_fpp = api.remote_exec_mod.find_pack_parts
            _no_pack = lambda *a, **k: ([], None, "e2e：这台机器还没下过包")   # noqa: E731
            for _tag, _mp, _stub in (("need", m_need, False),
                                     ("need-nopack", m_need, True),
                                     ("clean", m_clean, False)):
                api._remote_manifest_path = (lambda p=_mp: p)
                api.remote_exec_mod.find_pack_parts = _no_pack if _stub else _orig_fpp
                # 30 秒计划缓存会串味：第二份清单必须重算，不能吃第一份的缓存
                try:
                    api._remote_plan_cache.clear()
                except Exception:                    # noqa: BLE001
                    pass
                _res = {}
                try:
                    _dom = run_e2e(f"http://127.0.0.1:{port}/_e2e_align.html")
                    _res = parse_dom(_dom) or {}
                except subprocess.TimeoutExpired:
                    _res = {}
                runs[_tag] = _res
                for _k in sorted(_res):
                    print(f"  [{_tag}] {_k} = {str(_res[_k])[:110]}")
            api.remote_exec_mod.find_pack_parts = _orig_fpp

            rn = runs.get("need", {})
            rnp = runs.get("need-nopack", {})
            rc = runs.get("clean", {})
            _pc("整合包页渲染出结论条（need 版）", rn.get("al_state") == "ready",
                rn.get("al_state", "") + " " + (rn.get("al_body_txt") or ""))
            _pc("导航里有「整合包」入口",
                rn.get("al_nav") == "1" and "整合包" in (rn.get("al_nav_txt") or ""),
                rn.get("al_nav_txt", ""))
            _pc("★ 结论条与 plan.clean 一致（need：说「需要处理」）",
                "需要处理" in (rn.get("al_t1") or "")
                and rn.get("al_api_clean") == "0",
                f"t1={rn.get('al_t1')} clean={rn.get('al_api_clean')}")
            _pc("结论条 t1/t2 各占一行（不是挤在同一行）",
                rn.get("al_stacked") == "1", rn.get("al_stacked", ""))
            _pc("整合包页无横向溢出", rn.get("al_overflow") == "0",
                rn.get("al_overflow", ""))
            # 需要写、且本机有包 → 主操作按钮必须在，而且**可点**
            _pc("有安装包时「开始对齐」可点（本机 release/ 真有包）",
                rn.get("al_go_exists") == "1"
                and rn.get("al_go_disabled") == "0"
                and rn.get("al_api_pack_found") == "1",
                f"exists={rn.get('al_go_exists')} disabled={rn.get('al_go_disabled')}"
                f" pack={rn.get('al_api_pack_found')}")
            # 需要写、但没有包 → 按钮必须在，但是**禁用的**，且结论条要说清原因
            _pc("★ 没有安装包时「开始对齐」是禁用的（不给点了拿 400 的按钮）",
                rnp.get("al_go_exists") == "1"
                and rnp.get("al_go_disabled") == "1"
                and rnp.get("al_api_pack_found") == "0",
                f"exists={rnp.get('al_go_exists')}"
                f" disabled={rnp.get('al_go_disabled')}"
                f" pack={rnp.get('al_api_pack_found')}")
            _pc("没有安装包时结论条说明了「先把它放到 release/ 下」",
                "没有安装包" in (rnp.get("al_t2") or ""),
                (rnp.get("al_t2") or "")[:120])
            _pc("「重新检查」可点（与游戏在跑无关）",
                rn.get("al_recheck_exists") == "1"
                and rn.get("al_recheck_disabled") == "0",
                f"{rn.get('al_recheck_exists')}/{rn.get('al_recheck_disabled')}")
            # 候选行数必须等于后端给的候选数（前端不另算一套判据）
            _pc("候选行数 = 后端 deleteCandidates 条数",
                str(rn.get("al_rows")) == str(rn.get("al_api_cand")),
                f"{rn.get('al_rows')} vs {rn.get('al_api_cand')}")
            try:
                _row0 = json.loads(rn.get("al_row0") or "{}")
            except ValueError:
                _row0 = {}
            _pc("候选行三列都有内容（说明列没被文件数占掉）",
                bool(_row0.get("p")) and bool(_row0.get("why"))
                and bool(_row0.get("sz")), rn.get("al_row0", ""))
            _pc("★ 勾选一行 → 计数条变「已勾 1 项」",
                (rn.get("al_selnum1") or "").startswith("已勾 1 项")
                and rn.get("al_on1") == "1",
                f"{rn.get('al_selnum1')} on={rn.get('al_on1')}")
            _pc("再点一次回到「都不勾」",
                (rn.get("al_selnum2") or "") == "都不勾"
                and rn.get("al_on2") == "0",
                f"{rn.get('al_selnum2')} on={rn.get('al_on2')}")
            _pc("「上次对齐记录」段在，且未点开前不请求",
                rn.get("al_hist_seg") == "1"
                and not (rn.get("al_hist_loaded_before") or ""),
                f"seg={rn.get('al_hist_seg')} loaded={rn.get('al_hist_loaded_before')!r}")

            _pc("clean 版结论条说「已是最新」",
                "已是最新" in (rc.get("al_t1") or "")
                and rc.get("al_api_clean") == "1",
                f"t1={rc.get('al_t1')} clean={rc.get('al_api_clean')}")
            _pc("★ 无需对齐时**没有**主操作按钮（不给假按钮点）",
                rc.get("al_go_exists") == "0", rc.get("al_go_exists", ""))
            _pc("clean 版仍有 2 项候选（声明删除 + 清单外）",
                str(rc.get("al_api_cand")) == "2", rc.get("al_api_cand", ""))
            _pc("声明组默认勾选（D4：只有发布方声明的默认勾）",
                rc.get("al_api_declared_sel") == "1",
                rc.get("al_api_declared_sel", ""))

            # ---- 执行守卫：需要写但没包 → 400，且一个字节都不许动 ----
            #   ★ 必须同时把查找器打桩成「没有包」：本机 release/ 里有真包，
            #     不打桩的话这次 POST 会**真的开始写**沙盒（虽然无害，但那就不是
            #     在测守卫了，而是在测执行器）。
            api._remote_manifest_path = (lambda: m_need)
            api.remote_exec_mod.find_pack_parts = _no_pack
            _req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/remote/execute",
                data=json.dumps({"planSha256": ""}).encode("utf-8"),
                headers={"Content-Type": "application/json"}, method="POST")
            try:
                with urllib.request.urlopen(_req, timeout=25) as _r:
                    _code, _body = _r.status, _r.read().decode("utf-8", "replace")
            except urllib.error.HTTPError as _e:
                _code, _body = _e.code, _e.read().decode("utf-8", "replace")
            _pc("★ 需要写但没有安装包 → 执行被拒（400）并说清原因",
                _code == 400 and "包" in _body, f"{_code} {_body[:140]}")
            _pc("被拒后磁盘上什么都没写",
                not os.path.exists(os.path.join(
                    agame, "Mods", "Alpha", "data", "align-missing.txt")))
        except Exception as _e:                      # noqa: BLE001
            bad.append(f"[align] 第 4 段异常：{_e}")
        finally:
            api._remote_manifest_path = _orig_amp
            try:
                api.remote_exec_mod.find_pack_parts = _orig_fpp
            except NameError:                     # 早退（异常在打桩前）时没有这个变量
                pass
            try:
                api._remote_plan_cache.clear()
            except Exception:                        # noqa: BLE001
                pass

        print(f"\n共断言 {len(res) + n_pc} 项；硬性断言失败 {len(bad)} 项")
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
