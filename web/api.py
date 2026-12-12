# -*- coding: utf-8 -*-
"""FastAPI 后端：把 configview 各引擎层封装成 REST + WebSocket。

零 UI 依赖，本模块只做 HTTP 薄封装。分五大块：

1. **配置文件编辑**（TOML 行模型 / JSON 原文定点改写）—— tab 会话
2. **插件管理**（按作用范围隔离）
3. **作用范围**（全局 / 各模组，G 节）
4. **版本联动**（双源版本、完整状态包、一键成套切换，A 节）
5. **快照与导入**（E 节 / B 节）

## 作用范围（Scope）是这一版的核心概念

同一份安装里 `d2rloader` 配置有两层（官方 README）：

- 全局 `<游戏目录>\\d2rloader\\`
- 模组层 `<游戏目录>\\Mods\\<模组>\\d2rloader\\`（该模组激活时覆盖全局）

所以插件列表、配置列表、快照、关联表**全部按范围隔离**，
设置页只需填一个「游戏目录」，其余自动发现（G5）。

## 向后兼容

旧设置里的 `d2r_root` 直接填的是**范围目录**（`...\\d2rloader`）。
`_legacy_scope()` 会把它包成一个范围继续可用，不会因为改名而丢配置。
"""
import asyncio
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
import zipfile
from typing import Optional

from fastapi import (
    FastAPI, WebSocket, UploadFile, File, HTTPException, Request,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.formparsers import MultiPartException

# 支持包内相对导入与直接运行两种模式
_HERE = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.dirname(_HERE)
if _PARENT not in __import__("sys").path:
    __import__("sys").path.insert(0, _PARENT)

from configview import config_model as cm  # noqa: E402
from configview import fsutil  # noqa: E402
from configview import datadir_migrate  # noqa: E402
from configview import env_probe  # noqa: E402
from configview import gameproc  # noqa: E402
from configview import hub_client  # noqa: E402
from configview import importer  # noqa: E402
from configview import jsonconf  # noqa: E402
from configview import pack_purpose  # noqa: E402  T3 包级用途分类器
from configview import hub_batch  # noqa: E402  T10 批量勾选闭包/冲突预检
from configview import manifest_signature  # noqa: E402  T11 清单签名验签
from configview import filter_repos  # noqa: E402  T9 过滤器仓库同步

# ★ `type` / `str` 被若干端点用作**参数名**（query 过滤），遮蔽内置。
#   在这些函数里写 `type(e).__name__` 会变成调字符串 → TypeError。
#   统一用这两个别名写「取异常类名 / 类型名」的代码。
#   （2026-12-13 实测：library_unified 的 Hub 超时降级分支炸了，
#   插件库页整页 500 —— /api/library/unified 报
#   “TypeError: 'str' object is not callable”，就是它。）
from builtins import type as _builtin_type  # noqa: E402
from configview import library_view  # noqa: E402
from configview import library_health  # noqa: E402
from configview import lootfilters  # noqa: E402
from configview import mods_page  # noqa: E402
from configview import modwall  # noqa: E402
from configview import paths as app_paths  # noqa: E402
from configview import plugin_library as lib_mod  # noqa: E402
from configview import plugin_package  # noqa: E402
from configview import plugin_manager  # noqa: E402
from configview import plugin_observe as observe  # noqa: E402
from configview import player_options  # noqa: E402
from configview import plugin_rules  # noqa: E402
from configview import remote_manifest as remote_manifest_mod  # noqa: E402
from configview import remote_plan as remote_plan_mod  # noqa: E402
from configview import remote_exec as remote_exec_mod  # noqa: E402
from configview import scopes as scope_mod  # noqa: E402
from configview import stash_edit  # noqa: E402
from configview import stash_overview  # noqa: E402
from configview import statepack  # noqa: E402
from configview import versioning  # noqa: E402
from configview import client_update as client_upd  # noqa: E402  客户端自身升级
from configview import diagnostics  # noqa: E402  玩家诊断包（日志+崩溃，脱敏）
from configview.plugin_manager import (  # noqa: E402
    DEFAULT_BACKUP_DIRNAME, PluginConflictError, PluginLockedError,
    PluginManager, author_split,
    detect_authors, load_overrides, normalize_name, save_overrides,
)
from configview.translator import EngineError, Translator  # noqa: E402

# ---- 路径与默认设置 ----
# 数据文件必须放持久目录（打包态 %APPDATA%\D2RLoader管理器），
# 不能放 _MEIPASS 临时目录（onefile 退出即删 → 配置全丢）
app_paths.migrate_legacy()
DATA_DIR = app_paths.data_dir()
SETTINGS_PATH = app_paths.data_path("settings.json")
CACHE_PATH = app_paths.data_path("translate_cache.json")
CLIENT_LOG = app_paths.data_path("client.log")
TMP_UPLOAD_DIR = os.path.join(DATA_DIR, ".tmp_upload")
TMP_IMPORT_DIR = os.path.join(DATA_DIR, ".tmp_import")
STATIC_DIR = os.path.join(_HERE, "static")

#: 导入规则模块目录（需求确认稿第 8 节 A11）。**同目录即自动加载**，
#: 所以「支持新的导入方式」= 往这里丢一个 JSON，不需要改代码。
#: 用 `__file__` 反推而不是写死绝对路径 —— 打包成 onefile 后源码在
#: `_MEIPASS` 里，写死路径会找不到（项目铁律：不许写死 `_MEIPASS`）。
PLUGIN_RULES_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "configview", "rules")

#: zip 解压的临时根目录（导入完立即清理，不留垃圾）
TMP_EXTRACT_DIR = os.path.join(tempfile.gettempdir(), "d2rl_lib_extract")

#: 临时目录的展示标签（顺序与 `_tmp_clean_dirs()` 一一对应）。
TMP_CLEAN_LABELS = ("upload", "import", "extract")


def _tmp_clean_dirs():
    """全部需要清理/统计的临时目录 —— **单一来源**。

    清理（`_cleanup_tmp` / 启动自检 / `/api/tmp/clean`）与统计
    （`/api/tmp/usage`）都必须遍历这里，避免「清单各写一份」而漏目录。

    曾漏 `TMP_EXTRACT_DIR`（zip 解压残留）：启动自检只清 `.tmp_upload`
    / `.tmp_import`，解压残留不在清理范围 → 长期累积（QA 实测残留 59 分钟）。

    ⚠️ 必须是**函数**而不是模块级元组：测试会在运行时改写
    `api.TMP_UPLOAD_DIR` 等全局做隔离，元组会把旧值**冻住** → 隔离失效。
    """
    return (TMP_UPLOAD_DIR, TMP_IMPORT_DIR, TMP_EXTRACT_DIR)


DEFAULT_SETTINGS = {
    "engine": "baidu",
    "target_lang": "zh",
    "baidu_appid": "",
    "baidu_secret": "",
    "ai_base_url": "",
    "ai_api_key": "",
    "ai_model": "",
    # 游戏根目录（G5：设置项简化为这一个）
    "game_dir": "",
    # 游戏目录的来源："" | "auto"（首次启动自动探测）| "user"（手动选/填）。
    # 用途：`auto` 时每次启动都会复核目录还在不在，不在就退回「未配置」引导，
    # 而不是一直指着一个不存在的路径（用户换盘/删包后很常见）。
    "game_dir_source": "",
    # 向后兼容：旧设置里直接填的范围目录（...\d2rloader）
    "d2r_root": "",
    # 当前选中的作用范围 key
    "current_scope": "",
    # 插件 ↔ 配置手工关联表，按范围隔离：{scope_key: {stem: config_name}}
    "plugin_config_map": {},
    "use_browser": False,
    # 主题（H7）：dark | light | system；老 settings.json 无该键时用此默认值
    "theme": "dark",
    # Hub 基址（2026-10-15，Hub 融合 P2）：**不写死在代码里**，便于自建镜像与测试。
    # 空串 = 用 hub_client.DEFAULT_BASE。
    "hub_base_url": "",
    # 「启动时检查更新」开关：默认**关**（只提示、绝不自动装 —— 见可行性分析 §4.4）
    "hub_check_on_start": False,
    # ★ 2026-10-22（用户要求：种子加个可保存收藏）：收藏的固定种子列表，
    #   形如 `[{"value": "446413409", "at": "2026-10-22T00:20:00"}]`，**新的在前**。
    #   存在设置里（而不是 d2rloader.toml）—— 它是管理器的便利清单，不进游戏配置，
    #   免得被「版本档案 / 快照」一起打包还原。
    "seed_favorites": [],
    # ★ 2026-11-01（改进项 1）：**玩家模式为默认界面**。
    #   老配置的迁移由 `AppState.bootstrap()` 里的 `ui_mode_migrated` 一次性标记完成
    #   （用户已拍板 Q3-B：升级后首次一律进玩家模式，之后按用户选择走）。
    "ui_mode": "player",
    "ui_mode_migrated": False,
}


# 打开文件夹的测试缝：单测里设成可调用对象即可避免真的弹资源管理器。
# 生产（打包/源码运行）始终为 None，走 os.startfile。
OPEN_STUB = None

# 2026-11-01（改进项 4）：「打开文件位置」的测试缝 —— 单测注入后不真的起 explorer。
FILE_OPEN_STUB = None


# Hub 客户端的测试缝（2026-10-15，Hub 融合 P2）：单测 / E2E 里设成假客户端
# 即可**不联网**。生产始终为 None，走真实 HubClient（唯一联网点）。
HUB_CLIENT_STUB = None


def _name_overrides_path():
    """插件名人工覆盖表路径（全局一份，不按范围分）。"""
    return os.path.join(DATA_DIR, "name_overrides.json")


def _in_whitelist(path, roots):
    """`path` 是否落在某个白名单根（或其子目录）内。

    用 `os.path.abspath(os.path.normcase(p))` 归一化后按子树判定
    （`os.path.commonpath([root, p]) == root`）。跨盘符等情况一律视为不在白名单。
    """
    try:
        p = os.path.abspath(os.path.normcase(path))
    except Exception:
        return False
    for root in roots:
        if not root:
            continue
        try:
            r = os.path.abspath(os.path.normcase(root))
            if os.path.commonpath([r, p]) == r:
                return True
        except (ValueError, OSError):
            continue
    return False


def _reveal_roots():
    """「打开文件夹」允许的目录根：数据目录 + 游戏目录 + **所有在用范围目录**。

    ⚠️ 早期版本只放行 `game_root()` 一个根（B3 修复）。这在
    `game_dir` 与 `d2r_root` 指向不同游戏目录时会漏：
    旧 `d2r_root` 那个范围虽然出现在列表里，但它的目录不在白名单，
    点「打开当前文件夹」就会被自己的接口拒绝
    （实测报「路径不在允许的目录范围内」）。

    现在把 `scope_list()` 里的**每一个**范围目录都纳入 ——
    界面上能选的范围就应该能打开，这两者必须一致。
    """
    roots = []
    try:
        # 用模块常量 DATA_DIR 而不是 `app_paths.data_dir()`：
        # 本模块其余 20 处调用点（快照/版本/档案/缓存清理）全部以 DATA_DIR 为准，
        # 这里另起一个来源会出现「白名单放行的是 A 目录、实际操作的是 B 目录」。
        # 打包态两者值相同；源码态 / 单测里 DATA_DIR 可被重定向到沙盒，
        # 用常量才能保证隔离生效（否则测试会碰真实 %APPDATA%）。
        dd = DATA_DIR
        if dd:
            roots.append(dd)
    except Exception:
        pass
    try:
        g = state.game_root()
        if g:
            roots.append(g)
    except Exception:
        pass
    try:
        lst, _ = state.scope_list()
        for s in lst:
            if s.path:
                roots.append(s.path)
    except Exception:
        pass
    # ★ 2026-12-10：过滤器页的「打开当前文件夹」要能打开 Saved Games 里的
    #   `LootFilters\`（玩家自建过滤器的存放处，也是 selection.json 所在处）。
    #   它既不在游戏目录也不在数据目录里 —— 不单独加进白名单，点了会报
    #   「路径不在允许的目录范围内」。
    #
    #   ★ 2026-12-10（P2）：这里放行**所有**候选 mod 的玩家目录，
    #   不只第一个 —— 过滤器页可以切换 mod，每套 mod 的 `savepath` 不同，
    #   玩家目录也就不同；只放行第一个的话，换了 mod 点「打开目录」
    #   就会被自己的白名单拦下来。
    #   安全性不变：这些路径全部由「游戏目录 + modinfo.savepath」推导，
    #   落在 Saved Games 下，不是任意路径。
    try:
        g2 = state.game_root()
        if g2:
            for _n in _lf_mod_candidates(g2):
                _sh, _ud, _sp = _lf_paths(g2, _n)
                if _ud:
                    roots.append(_ud)
    except Exception:
        pass
    # 归一化去重，避免同一个目录重复进白名单
    out, seen = [], set()
    for r in roots:
        try:
            k = os.path.normcase(os.path.abspath(r))
        except (ValueError, OSError):
            k = str(r).lower()
        if k in seen:
            continue
        seen.add(k)
        out.append(r)
    return out


def _global_d2rloader_toml(game_dir):
    """全局 `d2rloader.toml` 路径（不存在返回 None）。"""
    if not game_dir:
        return None
    p = os.path.join(game_dir, "d2rloader", "config", "d2rloader.toml")
    return p if os.path.isfile(p) else None


def _read_launch_arguments(game_dir):
    """从全局 `d2rloader.toml` 的 `[d2rloader]` 段读 `launch_arguments`。

    **必须**精确匹配 `section === "[d2rloader]"`（`[d2rloader.plugins]` 是另一个段）。
    走 `config_model` 行模型解析（不整体解析 TOML，保持无损）。
    """
    p = _global_d2rloader_toml(game_dir)
    if not p:
        return ""
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
        lines, _ = cm.parse(text, "toml")
    except Exception:
        return ""
    section = ""
    for ln in lines:
        if ln.kind == "section":
            section = ln.raw.strip()
        elif ln.kind == "entry" and section == "[d2rloader]" \
                and ln.key == "launch_arguments":
            return ln.value
    return ""


def _load_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return dict(default) if default is not None else {}


def _save_json(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        return True
    except Exception:
        return False


def _tmp_age_days(p):
    """这个临时项「有多旧」（天）。文件看自己的 mtime；**目录看里面最新的文件**。

    ⚠️ 两个坑（2026-10-07 实测踩的）：
    1. 不能直接用目录自己的 mtime：往目录里写文件会**刷新目录 mtime**。
       一个「9 天前就下载完、之后没人动过」的目录，只要之后往里放过东西
       又删掉，目录 mtime 就变成「刚刚」—— 结果是**整个目录永远清不掉**。
    2. 也不能拿 `max(目录 mtime, 内层 mtime)`：目录 mtime 本身就是「刚刚」，
       max 永远等于它，等于没修。要**只用内层**，目录为空时才回退目录自己。

    ★ 定义在 `_cleanup_tmp` **之前**：`_cleanup_tmp` 在 `AppState()` 实例化
    （模块导入期）就会被调用，届时本函数必须已存在（否则 NameError）。
    """
    try:
        if not os.path.isdir(p):
            return (time.time() - os.stat(p).st_mtime) / 86400.0
        newest = None
        for base, _d, files in os.walk(p):
            for fn in files:
                try:
                    m = os.stat(os.path.join(base, fn)).st_mtime
                except OSError:
                    continue
                if newest is None or m > newest:
                    newest = m
        # 空目录：没有内层可参考，就用自己的 mtime
        if newest is None:
            newest = os.stat(p).st_mtime
        return (time.time() - newest) / 86400.0
    except OSError:
        return 0.0


def _cleanup_tmp(days=1):
    """清掉超过 `days` 天的上传/导入/解压临时文件（避免越积越多）。

    遍历 `_tmp_clean_dirs()`（单一来源）—— 与启动自检、`/api/tmp/clean`
    **同一份清单、同一过期口径**：都用 `_tmp_age_days`（目录看**内层最新
    文件**）。原实现用裸 `os.path.getmtime`：目录 mtime 会被「往里写过东西」
    刷新 → 旧目录永远清不掉（本项目已把这条教训写在 `_tmp_age_days` 的注释里）。
    """
    for d in _tmp_clean_dirs():
        if not os.path.isdir(d):
            continue
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for n in names:
            p = os.path.join(d, n)
            try:
                if _tmp_age_days(p) <= days:
                    continue
                if os.path.isdir(p) and not os.path.islink(p):
                    shutil.rmtree(p, ignore_errors=True)
                else:
                    os.remove(p)
            except OSError:
                pass


# ---- 会话状态 ----
def _file_sig(path):
    """文件的「指纹」：mtime(ns) + 字节数。用来发现「磁盘在别处被改过」。

    为什么需要：tab 是内存里的一份快照。新增/删除行、改表格格、导入配置包
    这些入口都**绕过 tab** 直接写文件；只要 tab 还拿着旧快照，
    按行号改就会越界，保存还会把别人刚写的改动整份盖掉。
    """
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


class Tab:
    """一个打开的 **TOML** 配置文件会话（行模型，可撤销）。"""

    kind = "toml"

    def __init__(self, path):
        self.path = path
        self.lines = []
        self.meta = {}
        self.fmt = "kv"
        self.modified = False
        self.undo_stack = []       # 快照式撤销栈
        self.translations = {}     # (kind, idx) -> 译文
        self.scope_key = None
        self.baseline = None       # {key: 值} 基线，用于 A5 改动标记
        self.disk_sig = None       # 读入时的文件指纹（见 _file_sig）

    def snapshot(self):
        return [ln.copy() for ln in self.lines]

    def data(self):
        out = _serialize_for_frontend(self.lines, self.meta, self.translations)
        out["kind"] = "toml"
        out["baseline"] = self.baseline
        return out


class JsonTab:
    """一个打开的 **JSON / JSONC** 文件会话（原文定点改写，F2）。

    保存时只替换被改动值的字符区间，注释 / 缩进 / 键序一个都不动。
    """

    kind = "json"

    def __init__(self, path):
        self.path = path
        self.text = ""
        self.doc = None
        self.modified = False
        self.undo_stack = []       # 文本快照
        self.translations = {}
        self.fmt = "json"
        self.lines = []
        self.meta = {}
        self.scope_key = None
        self.baseline = None
        self.disk_sig = None       # 读入时的文件指纹（见 _file_sig）

    def snapshot(self):
        return self.text

    def data(self):
        out = jsonconf.to_editor(self.doc, "config")
        out["kind"] = "json"
        out["baseline"] = self.baseline
        # 原文里每个值当前的文本，供前端标出改动
        return out


def _serialize_for_frontend(lines, meta, translations=None):
    """把 lines 转成分组化 JSON 结构，供前端直接渲染。"""
    translations = translations or {}
    groups = []
    current = {"section": "", "start_idx": 0, "entries": []}
    for i, ln in enumerate(lines):
        if ln.kind == "section":
            if current["entries"]:
                groups.append(current)
            current = {"section": ln.raw.strip(), "start_idx": i, "entries": []}
        elif ln.kind == "entry":
            comment = cm.entry_comment(lines, i)
            rng = cm.extract_range(comment)
            has_kc = cm.has_key_comment(lines, i)
            entry = {
                "idx": i,
                "key": ln.key,
                "value": ln.value,
                "vtype": ln.vtype,
                "comment": comment,
                "inline": ln.inline,
                "inline_pad": ln.inline_pad,
                "range": [rng[0], rng[1]] if rng else None,
                "items": list(ln.items) if ln.vtype == "array" else [],
                "arr_sep": ln.arr_sep,
                "quote": ln.quote,
                "has_key_comment": has_kc,
                "tr_comment": translations.get(("comment", i), ""),
                "tr_key": translations.get(("key", i), ""),
            }
            current["entries"].append(entry)
    if current["entries"]:
        groups.append(current)
    return {
        "fmt": meta.get("fmt", "kv"),
        "newline": meta.get("newline", "\n"),
        "trailing_newline": meta.get("trailing_newline", True),
        "groups": groups,
        "entry_count": sum(len(g["entries"]) for g in groups),
    }


def _fingerprint(lines):
    """给一组行做内容指纹，用于判断「状态是否真的变了」。"""
    return tuple(
        (ln.kind, ln.indent, ln.key, ln.value, tuple(ln.items), ln.raw)
        for ln in lines
    )


def push_undo(tab):
    """把当前状态压入撤销栈；若栈顶与当前内容一致（无实际变更）则跳过。

    旧实现 `if not tab.undo_stack or tab.undo_stack[-1] is not tab.lines` 恒为真：
    snapshot() 每次都返回新 list → 每个改动都压栈，50 上限被重复快照占满。
    """
    if isinstance(tab, JsonTab):
        if tab.undo_stack and tab.undo_stack[-1] == tab.text:
            return False
        tab.undo_stack.append(tab.text)
    else:
        fp = _fingerprint(tab.lines)
        if tab.undo_stack and _fingerprint(tab.undo_stack[-1]) == fp:
            return False
        tab.undo_stack.append(tab.snapshot())
    if len(tab.undo_stack) > 50:
        tab.undo_stack.pop(0)
    return True


def _same_path(a, b):
    """两个路径是否指向同一目录（Windows 下大小写不敏感）。

    纯函数，可单测。`normcase` 在 Windows 上会lower + 斜杠归一。
    """
    if not a or not b:
        return False
    try:
        return os.path.normcase(os.path.abspath(a)) == \
            os.path.normcase(os.path.abspath(b))
    except (ValueError, OSError):
        return str(a).lower() == str(b).lower()


def _unique_key(legacy, taken):
    """给 legacy 范围换一个不与 `taken` 冲突的 key（B1 修复用）。

    同名但不同目录的范围共存在列表里会让「按 key 查找」歧义
    （前端 `currentScopeObj()` 与后端 `find_scope()` 都是第一个命中就返回）。
    所以给跨游戏目录的 legacy 加后缀区分，让 key 在列表内唯一。
    """
    used = {s.key for s in taken}
    if legacy.key not in used:
        return legacy.key
    base = "%s@%s" % (legacy.key, os.path.basename(
        os.path.dirname(os.path.abspath(legacy.path))) or "other")
    if base not in used:
        return base
    i = 2
    while "%s#%d" % (base, i) in used:
        i += 1
    return "%s#%d" % (base, i)


def _legacy_scope(path):
    """把旧设置里直接填的「范围目录」包成一个 Scope（向后兼容）。

    - `...\\d2rloader`              → 全局范围
    - `...\\Mods\\<模组>\\d2rloader` → 该模组范围
    - 其它目录（含 plugins/ config/）→ 「自定义目录」范围
    """
    if not path:
        return None
    try:
        p = os.path.abspath(os.path.expandvars(
            os.path.expanduser(str(path).strip().strip('"'))))
    except Exception:
        return None
    if not os.path.isdir(p):
        return None
    p = p.rstrip("\\/")
    base = os.path.basename(p)
    parent = os.path.basename(os.path.dirname(p))
    if base.lower() == scope_mod.SCOPE_DIRNAME:
        if parent.lower() == scope_mod.MODS_DIRNAME:
            mod = os.path.basename(os.path.dirname(os.path.dirname(p)))
            return scope_mod.Scope(mod, mod, p, mod, False)
        return scope_mod.Scope(scope_mod.GLOBAL_KEY, scope_mod.GLOBAL_LABEL,
                               p, None, True)
    return scope_mod.Scope("custom", "自定义目录", p, None, True)


class AppState:
    def __init__(self):
        loaded = _load_json(SETTINGS_PATH, {})
        self.settings = {**DEFAULT_SETTINGS, **loaded}
        self.translator = Translator(self.settings, CACHE_PATH)
        self.tabs = {}
        self._lock = threading.Lock()
        self._pm_cache = {}
        # ★ 2026-11-04（用户反馈）：**本次运行**切到哪个界面，和**启动默认界面**
        #   是两件事。这里只存内存，绝不落盘 —— 以前 `POST /api/mode` 直接写
        #   `settings.ui_mode`，导致「点一下切换到开发者模式」把用户设好的
        #   「启动时默认进入 = 玩家模式」也改掉了，下次启动就落在开发者页。
        self._session_mode = None
        # 最近一次 find_scope 遇到的同名 key 歧义（B2 诊断；正常恒为 None）
        self.last_scope_ambiguity = None
        _cleanup_tmp()

    # ---------- 界面模式 ----------

    def default_mode(self):
        """**启动时**默认进哪个界面（`settings.ui_mode`，只有设置页能改）。"""
        return "player" if (self.settings or {}).get("ui_mode") == "player" \
            else "dev"

    def current_mode(self):
        """**本次运行**当前在哪个界面：这次切过就用切换值，否则跟默认走。"""
        return self._session_mode or self.default_mode()

    def set_session_mode(self, mode):
        """只切本次运行，不写 settings —— 「切过去」不等于「改默认」。"""
        self._session_mode = mode if mode in ("player", "dev") else None
        return self.current_mode()

    # ---------- 作用范围 ----------

    def bootstrap(self):
        """启动时的一次性迁移（2026-11-01，改进项 1 / 2）。

        1. **默认玩家模式**：老配置没有 `ui_mode_migrated` 标记 → 一次性切到
           `player` 并打标（用户拍板 Q3-B）。之后用户怎么切都按他的选择走，
           不会每次启动都被劫持回玩家模式。
        2. **游戏目录自动探测**：完全没有目录线索时探测一次（写
           `game_dir_source="auto"`）；若来源是 auto 但目录已不存在
           （换盘/删包），清空退回「未配置」引导，而不是指着一个空路径。

        返回本次实际做了什么（供日志与单测断言；正常启动第二次起返回空列表）。
        """
        done = []
        st = self.settings
        if not st.get("ui_mode_migrated"):
            st["ui_mode"] = "player"
            st["ui_mode_migrated"] = True
            done.append("ui_mode=player")
        if not (st.get("game_dir") or st.get("d2r_root")):
            hit = env_probe.detect()
            if hit.get("ok"):
                st["game_dir"] = hit["path"]
                st["game_dir_source"] = "auto"
                done.append("game_dir=auto")
        elif st.get("game_dir_source") == "auto" and st.get("game_dir") \
                and not os.path.isdir(st["game_dir"]):
            st["game_dir"] = ""
            st["game_dir_source"] = ""
            done.append("game_dir=cleared")
        if done:
            self.save()
            self._pm_cache.clear()
            self.translator.settings = st
        return done

    def scope_list(self):
        """返回 (scopes, game_dir)。全局永远排第一。

        `d2r_root` 是改名前的旧设置（填的是 `...\\d2rloader`），必须继续可用：
        `normalize_game_dir` 会把它上溯成游戏目录，于是各模组一起被发现。
        **不能只看 `game_dir`** —— 老用户升级上来只有 `d2r_root`，
        那样界面上就只剩「全局」一个范围，模组、A6 版本表、模组层快照全都不见了
        （真实 DOM 的 UI E2E 实测踩到）。

        ⚠️ **但 legacy 范围只在「归一化后与 game_dir 同源」时才允许插入**
        （B1修复）。`game_dir` 与 `d2r_root` 可以指向**两个不同的游戏目录**
        （实测：game_dir=Diablo3.3、d2r_root=D2r3.29777）。此时若仍把 legacy
        插进来，会造出**两个 key='global' 的范围**，而 `find_scope()`、
        前端 `currentScopeObj()` 都是「按 key 第一个命中就返回」→
        全部操作打到旧目录上：插件列表空、「打开文件夹」被白名单拒绝
        （白名单只放行 game_root()=game_dir 那一个）。
        """
        raw = self.settings.get("game_dir") or self.settings.get("d2r_root") or ""
        game = scope_mod.normalize_game_dir(raw)
        out = list(scope_mod.discover(game)) if game else []
        legacy = _legacy_scope(self.settings.get("d2r_root") or "")
        if legacy and not any(
                _same_path(s.path, legacy.path) for s in out):
            # 与 game_dir 不同源 → 这是一个**另一个游戏目录**的范围。
            # 仍然保留（用户可能确实想看它），但不能挤在前面抢走
            # 同名 key 的查找结果：插到末尾并改key，避免与全局层撞车。
            legacy.key = _unique_key(legacy, out)
            out.append(legacy)
        out = scope_mod.dedupe_scopes(out)
        return out, game

    def find_scope(self, key=None):
        """按 key 找范围；key 为空时用当前选中范围（再退回第一个）。

        ⚠️ **同名 key 必须唯一**（B2 修复）。`scope_list()` 已保证列表内
        key 唯一（跨游戏目录的 legacy 会被 `_unique_key` 改名 + 去重）。
        这里仍做一次防御性检查：万一将来新增代码路径破坏了唯一性，
        **宁可回退到第一个范围，也不要静默返回一个用户没选中的目录** ——
        实测正是「静默取第一个」导致插件列表空、「打开文件夹」被白名单拒绝，
        而界面完全看不出选错了。
        """
        lst, game = self.scope_list()
        if not lst:
            self.last_scope_ambiguity = None
            return None, lst, game
        want = key or self.settings.get("current_scope") or ""
        hits = [s for s in lst if s.key == want]
        if len(hits) == 1:
            self.last_scope_ambiguity = None
            return hits[0], lst, game
        if len(hits) > 1:
            # 消歧失败：只可能来自同一 key 指向不同目录。
            # 记一笔到诊断字段，让前端能提示「设置里有重复范围」而不是
            # 默默展示一个错误的目录。
            self.last_scope_ambiguity = {
                "key": want,
                "paths": [s.path for s in hits],
            }
        return lst[0], lst, game

    def game_root(self):
        """游戏根目录：优先设置里的 `game_dir`，否则从旧设置/当前范围反推。"""
        raw = self.settings.get("game_dir") or self.settings.get("d2r_root") or ""
        g = scope_mod.normalize_game_dir(raw)
        if g and os.path.isdir(g):
            return g
        s, _, _ = self.find_scope(None)
        if s and os.path.basename(s.path).lower() == scope_mod.SCOPE_DIRNAME:
            return os.path.dirname(os.path.abspath(s.path))
        return g or ""

    def config_map_for(self, scope_key):
        """取该范围的手工关联表，兼容旧的平铺结构。"""
        pcm = self.settings.get("plugin_config_map") or {}
        sub = pcm.get(scope_key)
        if isinstance(sub, dict):
            return dict(sub)
        # 旧结构 {stem: config_name} 平铺 —— 只在全局/自定义范围生效，
        # 避免把同一份关联误套到每个模组上
        if scope_key in (scope_mod.GLOBAL_KEY, "custom"):
            return {k: v for k, v in pcm.items() if isinstance(v, str)}
        return {}

    def set_config_map(self, scope_key, stem, config_name):
        pcm = self.settings.setdefault("plugin_config_map", {})
        # 顺手把旧平铺结构迁移到 global 键下（只迁一次）
        if pcm and not isinstance(next(iter(pcm.values()), None), dict):
            pcm = {scope_mod.GLOBAL_KEY: {k: v for k, v in pcm.items()
                                          if isinstance(v, str)}}
            self.settings["plugin_config_map"] = pcm
        pcm.setdefault(scope_key, {})[stem] = config_name
        self._pm_cache.clear()

    def get_pm(self, scope_key=None):
        s, _, _ = self.find_scope(scope_key)
        if s is None:
            return None
        pm = self._pm_cache.get(s.path)
        if pm is None:
            pm = PluginManager(s.path, self.config_map_for(s.key))
            self._pm_cache[s.path] = pm
        return pm

    def get_scope(self, scope_key=None):
        return self.find_scope(scope_key)[0]

    def reload(self):
        loaded = _load_json(SETTINGS_PATH, {})
        self.settings = {**DEFAULT_SETTINGS, **loaded}
        self.translator.settings = self.settings
        self._pm_cache.clear()

    def save(self):
        return _save_json(SETTINGS_PATH, self.settings)

    # ---------- 标签页 ----------

    def find_tab_by_path(self, path, scope_key=None):
        """找出已经打开的、指向**同一文件**的标签页。

        2026-10-07 修的缺陷：原来每次打开都 `uuid.uuid4()` 新建一个 tab，
        于是**重复点同一个配置文件会不断增加「已打开」条目**
        （用户实测：连点 4 次出现 4 条一模一样的）。
        编辑器是「一个文件一个编辑缓冲」的东西，同一个文件开两个窗口
        只会让「保存到底存哪份」变得没有答案。

        比较用 `os.path.normcase` + `normpath`：Windows 上路径大小写与
        斜杠写法都可能不同，`C:\\A\\B.toml` 与 `c:/a/b.toml` 指的是同一个文件。
        """
        try:
            want = os.path.normcase(os.path.normpath(os.path.abspath(path)))
        except (OSError, ValueError):
            want = ""
        with self._lock:
            for tid, t in self.tabs.items():
                tp = getattr(t, "path", "") or ""
                try:
                    same = os.path.normcase(
                        os.path.normpath(os.path.abspath(tp))) == want
                except (OSError, ValueError):
                    same = False
                if same and (scope_key is None
                             or getattr(t, "scope_key", None) == scope_key):
                    return tid, t
        return None, None

    def open_tab(self, path, scope_key=None, reuse=True):
        """按扩展名分派：`.json` → JsonTab（定点改写），其余 → TOML 行模型。

        `reuse=True`（默认）：若这个文件**已经打开着**，直接返回那个 tab
        而不是新建 —— 修掉「重复点同一个文件产生多条已打开」。
        前端拿到 `reused=true` 后会切过去，不会覆盖你正在编辑的内容。
        """
        if reuse:
            tid, existing = self.find_tab_by_path(path, scope_key)
            if tid is not None:
                # ★ 自动自愈：这个 tab 没被改过、但磁盘已经变了（新增/删除行、
                #   改表格格、导入配置包都绕过 tab 直接写文件）→ 从磁盘重读。
                #   不重读的话，界面拿到的还是旧行号，改一格就「行索引越界」。
                if not existing.modified and existing.disk_sig != _file_sig(path):
                    self._reload_tab(existing, path)
                return tid, existing, True
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
        if path.lower().endswith(".json"):
            tab = JsonTab(path)
            tab.text = text
            tab.doc = jsonconf.parse(text, path)
        else:
            lines, meta = cm.parse(text)
            tab = Tab(path)
            tab.lines = lines
            tab.meta = meta
            tab.fmt = meta.get("fmt", "kv")
        tab.disk_sig = _file_sig(path)
        tab.scope_key = scope_key
        tab.baseline = statepack.baseline_values(
            DATA_DIR, scope_key, os.path.basename(path)) if scope_key else None
        tab_id = uuid.uuid4().hex[:12]
        with self._lock:
            self.tabs[tab_id] = tab
        return tab_id, tab, False

    def _reload_tab(self, tab, path=None):
        """把 tab 的内容重读成磁盘上的最新版本（tab_id 不变）。"""
        path = path or tab.path
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            return False
        if isinstance(tab, JsonTab):
            try:
                doc = jsonconf.parse(text, path)
            except Exception:                  # noqa: BLE001  半截文件就别动
                return False
            tab.text = text
            tab.doc = doc
        else:
            lines, meta = cm.parse(text)
            tab.lines = lines
            tab.meta = meta
            tab.fmt = meta.get("fmt", "kv")
        tab.disk_sig = _file_sig(path)
        tab.modified = False
        tab.undo_stack.clear()
        return True

    def reload_tabs_for(self, path):
        """磁盘被**绕过 tab** 改过之后调用：把这个文件开着的 tab 全部重读。

        返回重读的个数。前端手里的 tab_id 继续有效（不换 id），
        所以下一次 /update /save 用的就是新行号。
        """
        if not path:
            return 0
        norm = os.path.normcase(os.path.abspath(path))
        with self._lock:
            targets = [t for t in self.tabs.values()
                       if os.path.normcase(os.path.abspath(t.path)) == norm]
        return sum(1 for t in targets if self._reload_tab(t))

    def close_tab(self, tab_id):
        with self._lock:
            return self.tabs.pop(tab_id, None) is not None

    def tab(self, tab_id):
        t = self.tabs.get(tab_id)
        if t is None:
            raise HTTPException(404, "标签页不存在")
        return t


state = AppState()
# 2026-11-01：一次性迁移（默认玩家模式 / 首次自动探测游戏目录）。
# 放在模块导入时做，是因为**根路由 `/` 就要按 ui_mode 返回页面**，
# 迁移晚了会出现「第一次启动还进开发者页、第二次才变玩家页」的诡异时序。
BOOTSTRAP_DONE = state.bootstrap()


# ---- Pydantic 请求模型 ----
class UpdateReq(BaseModel):
    idx: Optional[int] = None
    path: Optional[list] = None      # JSON 用：值的路径
    value: Optional[str] = None
    items: Optional[list] = None


class AddEntryReq(BaseModel):
    at_idx: int
    key: str
    value: str
    comment: str = ""


class DeleteReq(BaseModel):
    idx: int


class WritebackReq(BaseModel):
    idx: int
    text: str


class WritebackAllReq(BaseModel):
    items: list  # [{idx, text}]


class EditEntryReq(BaseModel):
    idx: int
    key: str
    comment: str = ""


class ToggleReq(BaseModel):
    name: str
    enable: bool
    scope: Optional[str] = None
    on_conflict: str = "ask"      # ask | overwrite | rename


class RemoteIgnoreReq(BaseModel):
    """保留记忆的写请求（T5）。

    `action`：`keep` 记保留 / `forget` 撤销 / `clear` 全清；
    `paths` 是**相对游戏根**的路径（与清单同构），不是绝对路径。
    """
    action: str = "keep"
    paths: list = []


class RemoteExecReq(BaseModel):
    """执行对齐（T7）的请求。

    `planSha256`：**必传**，是生成计划时那份清单的指纹（`plan.manifest.sha256`）。
    执行端会拿它与磁盘上当前清单比对 —— 不等说明计划过期（发布方换了清单），
    必须刷新后重来，否则会用旧计划去写新版本的文件。

    `delete`：勾选的删除候选（相对游戏根的路径）。执行端会**再次核对**
    每个路径是否仍在当前计划的候选集合里，不在就跳过并报出来。

    `token`：进度查询用的标识（与 hub 下载同款）。前端生成，轮询
    `/api/remote/execute/progress?token=`。

    `restore`（T14 强制恢复）：True 时按 restore 口径重算计划（无视存在即
    保留、运行时产物也回清单值）。执行层与普通对齐共用同一套
    staging→校验→落盘→回滚；**前端必须先过二级确认**才允许带这个标志。

    `purge`（T8 第三选「彻底删除」）：勾选的候选**删完不留**（默认只是搬进
    隔离区）。语义上仍是**先隔离再删** —— 搬进隔离区成功之后才删除隔离区
    里那份。中途失败时原件还在隔离区，报告如实说「已隔离、未删」，不会
    出现「删到一半什么都没了」。必须是 `delete` 的子集才生效。
    """
    planSha256: str = ""
    delete: list = []
    token: str = ""
    restore: bool = False
    purge: list = []


class RemoteCancelReq(BaseModel):
    """取消一个正在进行的对齐（与 `HubCancelReq` 同款，分开定义是为了不改既有契约）。"""
    token: str = ""


class SettingsReq(BaseModel):
    settings: dict


class SaveAsReq(BaseModel):
    path: str


class ScopeKeyReq(BaseModel):
    key: str


class DiscoverReq(BaseModel):
    game_dir: str


class CreatePackReq(BaseModel):
    label: Optional[str] = None
    note: Optional[str] = None
    scope_keys: Optional[list] = None


class PackPathReq(BaseModel):
    path: str
    on_progress: bool = False


class PlanSwitchReq(BaseModel):
    path: str
    scope_keys: Optional[list] = None
    restore_loader: bool = True


class SwitchReq(BaseModel):
    path: str
    scope_keys: Optional[list] = None
    restore_loader: bool = True


class SnapshotCreateReq(BaseModel):
    scope: Optional[str] = None
    label: Optional[str] = None
    note: Optional[str] = None


class BaselineReq(BaseModel):
    scope: Optional[str] = None
    force: bool = False


class ImportReq(BaseModel):
    source: str
    scope: Optional[str] = None
    mode: str = "skip"            # skip | overwrite | rename
    inherit_config: bool = True
    #: **只安装勾选的文件**（2026-10-11，导入勾选）。
    #: None = 全选（默认，行为与以前一致）。元素是包内成员名或目标文件名。
    only: Optional[list] = None


class AnalyzeReq(BaseModel):
    """拖入本地路径时的解析请求（拖入文件用 `/api/import/upload`）。"""

    source: Optional[str] = None
    sources: Optional[list] = None
    scope: Optional[str] = None


class ReleaseImportReq(BaseModel):
    source: str
    label: Optional[str] = None
    scope: Optional[str] = None


class AddPathsReq(BaseModel):
    paths: list
    mode: str = "probe"
    scope: Optional[str] = None


class AssociateReq(BaseModel):
    stem: str
    config_name: str
    scope: Optional[str] = None


class RevealReq(BaseModel):
    path: str


class EnvDetectReq(BaseModel):
    """重新探测游戏目录。`adopt=True` 时把探测结果写成 game_dir。"""
    adopt: bool = False


class ModwallPathReq(BaseModel):
    path: str = ""
    name: str = ""
    #: "main"（当主 mod 用）| "from"（当从 mod 登记）
    role: str = "from"


class ModwallNameReq(BaseModel):
    name: str


class ModwallStateReq(BaseModel):
    order: Optional[list] = None
    enabled: Optional[dict] = None
    main: Optional[str] = None


class QuickConfigsReq(BaseModel):
    """整体替换「常用配置」书签列表。"""
    items: list = []


class NameOverrideReq(BaseModel):
    stem: str
    text: str = ""


# ---------- 插件库 ----------

class LibInstallReq(BaseModel):
    """勾选/取消勾选一个插件。

    `value` 是 **str**（`"1"` / `"0"` / `"true"` / `"on"`），不是bool。

    这么定是因为本项目的 pydantic 开了**严格模式**（实测 `v: str` 收到
    `1` / `True` 一律拒绝，不会强转）。这正是项目血泪线第②条要的效果：
    **前端传错类型时立刻 422失败，而不是悄悄转成`"True"` 再去猜**。
    真要判定的各种写法交给 `_as_bool()`，它认得 `1/0`、`true/false`、
    `on/off`、`yes/no`、`是/否`。

    ★ 2026-10-11（需求 3）：`variant` 让启用时选版本 ——
    `None`/"default" = 库里的默认原版（老行为）；`"modified"` = 用改过的那份。
    """
    variant: Optional[str] = None
    lib_name: str
    # ★ 2026-10-15（Hub 融合 P3）：**同名不同版本**（同 lib_name、不同 pkg_dir）
    #   时必须靠它定位到具体哪一份 —— 不给就只能命中第一条（旧的行为）。
    pkg_dir: Optional[str] = None
    value: str = ""            # "1" / "0" / "true" / "false" / "on"
    scope: Optional[str] = None


class LibBulkReq(BaseModel):
    """全部勾上 / 全部取消勾上。"""
    enable: bool
    scope: Optional[str] = None


class LibMetaReq(BaseModel):
    """改一个条目的元数据（标签 / 状态 / 三个版本维度）。

    字段一律用 str：前端传布尔或数字会被 pydantic 强转或报 422，
    而内联事件最容易犯这个错（踩过：`/api/tab/{id}/update` 传 JS 布尔 → 全失败）。
    """
    lib_name: str
    # ★ 2026-10-21：同名多版本靠 `pkg_dir` 消歧（`lib_name` 是文件名，不唯一）
    pkg_dir: Optional[str] = None
    # ★ 2026-10-21（用户反馈问题 2）：本地插件的**版本**（空串 = 未标注）
    version: Optional[str] = None
    tags: Optional[str] = None            # 逗号分隔的标签串
    manual_state: Optional[str] = None    # works | broken | unknown | ""（清空）
    game_build: Optional[str] = None
    loader_version: Optional[str] = None
    mod_scope: Optional[str] = None
    # ★ F4（2026-10-07）：手动标记作者。自动识别（`detect_authors`）认不出来时，
    #   条目会归到「未知作者」（用户截图里是 30 个）。空串 = 清空回自动识别。
    author: Optional[str] = None


class LibImportReq(BaseModel):
    paths: list
    tags: Optional[str] = None
    # ★ D3（2026-10-07）：「导入进库**并启用**」——
    #   入库后把刚进来的那几份从库复制到使用目录（库是唯一本体）。
    #   不传或false = 只入库、不启用（与原行为一致）。
    enable: bool = False
    scope: Optional[str] = None


class HubInstallReq(BaseModel):
    """从 Hub 下载并入库（2026-10-15，Hub 融合 P3）。

    `slug` 是**必需**的：要校验 sha256 就必须先知道这个 release 的哈希，
    而它只在插件详情里。`release_id` 可选 —— 给了就装那个历史版本（回滚用），
    不给就装 `latestRelease`。
    """
    slug: Optional[str] = None
    release_id: Optional[str] = None
    #: `new` = 并存为新条目（默认，零风险）；`replace` = 装新版并**把启用状态切过去**，
    #: 旧条目**原样保留**（回滚 = 把它重新启用）。
    mode: str = "new"
    enable: bool = False
    scope: Optional[str] = None
    tags: Optional[str] = None
    #: 下载令牌（2026-10-15，P4c）。给了它就能用 `/api/hub/progress` 查进度、
    #: 用 `/api/hub/cancel` 取消。不给 = 与 P3 行为完全一致（无进度、不可取消）。
    token: Optional[str] = None


class HubCancelReq(BaseModel):
    """取消一个正在进行的 Hub 下载（2026-10-15，P4c）。"""
    token: str = ""


class HubTranslateReq(BaseModel):
    """把 Hub 上的**远端文案**翻成中文（2026-10-15，P4d）。

    ⚠️ 刻意收「一组原文」而不是收 slug、由后端自己去拉去翻：
    后端替用户决定翻多少最容易失控（一次翻两百条 × 0.7s/条 = 几分钟），
    而用户往往只想翻当前搜索/筛选出来的那几条。翻哪些由**前端点名**。

    ⚠️ **作者名不要放进来** —— 沿用 H3 的既定铁律：翻译输入不掺人名。
    （后端看不出哪条是人名，这条靠前端遵守；E2E 用「正向对照」钉住，见 P4d 文档。）
    """
    texts: list = []


class LibNameReq(BaseModel):
    """按 stem 指名一个插件（B4 的「挪到插件库」/「删除」用）。

    传 **stem** 而不是文件名 —— 使用目录里同 stem 可能有 `.dll` 与
    无后缀两份，按 stem 才能一次指全（这是 B3 实测踩过的形态）。

    `scope` 从请求体收（前端 POST 的 JSON 里带），不放 query ——
    保持与其它 `/api/plugins/*` 端点一致。
    """
    stem: str
    scope: Optional[str] = None




class RenamePackReq(BaseModel):
    path: str
    label: str


class PackNoteReq(BaseModel):
    """I3：改档案备注（`note` 空串 = 清除）。"""

    path: str
    note: str = ""


class ModReq(BaseModel):
    """I5：写全局 default_mod（`mod` 空串 = 不启用 / 清空该行值）。"""

    mod: str = ""


# ---- 应用 ----
app = FastAPI(title="D2RLoader管理器 API")


@app.on_event("startup")
async def _startup_autoclean_tmp():
    """启动时自动清 7 天前的临时残留（C4）。

    实测 `.tmp_upload` 曾堆到 56 MB —— 导入早就完成，副本没人删。
    **只清 7 天前的**：正在导入的文件刚落下不到 7 天，不能碰。

    遍历 `_tmp_clean_dirs()`（单一来源）：与 `_cleanup_tmp` **同一份清单**。
    ★ 2026-10-08 修复：原清单漏了 `TMP_EXTRACT_DIR`（zip 解压残留）→
    长期累积（QA 实测 59 分钟前的残留目录）。现三处清理同源，不再漂移。

    失败只记 `client.log`，绝不阻断启动。
    """
    try:
        removed = freed = 0
        for root in _tmp_clean_dirs():
            if not os.path.isdir(root):
                continue
            for name in os.listdir(root):
                p = os.path.join(root, name)
                try:
                    if _tmp_age_days(p) < 7:
                        continue
                    sz = _dir_size(p)
                    if os.path.isdir(p) and not os.path.islink(p):
                        shutil.rmtree(p)
                    else:
                        os.remove(p)
                    removed += 1
                    freed += sz
                except OSError:
                    pass
        if removed:
            with open(CLIENT_LOG, "a", encoding="utf-8") as f:
                f.write("[%s] 启动自检：清理导入临时残留 %d 项，释放 %d 字节\n"
                        % (time.strftime("%Y-%m-%d %H:%M:%S"), removed, freed))
    except Exception as e:
        # ⚠️ 别静默 `pass` —— 那会让「自检没生效」变成一个查不出原因的问题
        #   （实测踩过：`io` 没导入导致 NameError，被 pass 吃掉，
        #   表现是「启动自检悄悄不清理」，没有任何线索）。
        #   自检失败不影响启动，但必须留下痕迹。
        try:
            with open(CLIENT_LOG, "a", encoding="utf-8") as f:
                f.write("[%s] 启动自检失败（不影响启动）：%r\n"
                        % (time.strftime("%Y-%m-%d %H:%M:%S"), e))
        except OSError:
            pass


# ---- 请求体校验失败：转成可读中文 ----
# FastAPI 默认返回 {"detail":[{"type","loc","msg","input"}]}，前端拿到的是一串对象，
# 直接拼接只会显示 "[object Object]"，真实原因整个被吞掉（第 7 轮实测：
# 「启动」页开关传了布尔值 → string_type 校验失败 → 用户只看到 [object Object]）。
# 这里把 detail 换成一句话中文（前端可直接显示），结构化明细留在 errors 里备查。
_FIELD_LABELS = {
    "value": "值", "items": "数组项", "idx": "行号", "at_idx": "插入位置",
    "path": "路径", "pack_dir": "档案目录", "dir": "目录", "label": "名称",
    "new_label": "新名称", "scope_keys": "作用范围", "scope": "作用范围",
    "stem": "插件标识", "text": "文本", "name": "名称", "key": "键名",
    "comment": "注释", "mode": "模式", "source": "来源", "sources": "来源",
    "config_name": "配置文件名", "url": "地址", "fmt": "格式",
    "names": "名字清单", "texts": "文本清单",
}
_VALIDATION_MSG = {
    "missing": "缺少必填项",
    "string_type": "应为文本，收到的是其他类型",
    "int_type": "应为整数", "int_parsing": "应为整数",
    "float_type": "应为数字", "float_parsing": "应为数字",
    "bool_type": "应为布尔值", "bool_parsing": "应为布尔值",
    "list_type": "应为数组", "tuple_type": "应为数组",
    "dict_type": "应为对象",
    "json_invalid": "不是合法 JSON",
}


# ---- 未预期异常：不要让用户只看到 "Internal Server Error"（2026-10-18）----
#
# 实测踩到：`/api/datadir/migrate` 里一个裸 NameError → FastAPI 返回纯文本
# `Internal Server Error` → 前端 `errText()` 只能把这句话原样显示给用户
# （截图里就是「迁移失败：Internal Server Error」），既看不出是哪一步、也无从下手。
#
# 这里统一兜底：**返回一句可读的中文摘要**（异常类型 + 消息），同时把完整信息
# 记进 `client.log` 备查。⚠ 不返回堆栈（对用户没意义，也避免把内部路径铺到界面上）。
@app.exception_handler(Exception)
async def _on_unhandled(request: Request, exc: Exception):
    summary = "%s：%s" % (type(exc).__name__, exc)
    try:
        with open(CLIENT_LOG, "a", encoding="utf-8") as f:
            f.write("[%s] 未处理异常 %s %s → %s\n"
                    % (time.strftime("%Y-%m-%d %H:%M:%S"),
                       request.method, request.url.path, summary))
            f.write(traceback.format_exc())
    except OSError:
        pass
    return JSONResponse(status_code=500,
                        content={"detail": "内部错误（%s）。详情已记进 client.log。"
                                           % summary})


@app.exception_handler(RequestValidationError)
async def _on_validation_error(request: Request, exc: RequestValidationError):
    items = []
    for err in exc.errors():
        loc = [str(x) for x in err.get("loc", ()) if x not in ("body", "query", "path")]
        field = ".".join(loc) or "请求参数"
        etype = str(err.get("type", ""))
        msg = _VALIDATION_MSG.get(etype, err.get("msg", "")) or "格式不正确"
        items.append({"field": field,
                      "label": _FIELD_LABELS.get(field, field),
                      "msg": msg, "type": etype})
    if items:
        detail = f"{items[0]['label']}不合法：{items[0]['msg']}"
        if len(items) > 1:
            detail += f"（另有 {len(items) - 1} 处同类问题）"
    else:
        detail = "请求参数不合法"
    return JSONResponse(status_code=422, content={"detail": detail, "errors": items})


def _game_on():
    """游戏/加载器是否在跑（纯布尔）。

    ★ 别用 `game_running()` —— 那是 `GET /api/game/running` 的**端点函数**，
      返回 `{"running": bool}` 这个**非空 dict**，在 `if game_running():`
      里恒为真。2026-11-01 因此让「新增一条」在没有游戏运行时也报
      「游戏正在运行」，玩家完全无法操作（实测踩到）。
    """
    return bool(gameproc.is_game_running())


def _running_guard(action="此操作"):
    """E7 游戏运行保护：游戏在跑时不许改文件（dll 被占用会写坏）。

    默认查 D2R.exe + D2RLoader.exe 两个名字 —— 实测游戏在跑时进程是
    D2RLoader.exe，只查 D2R 会漏掉，这道闸门等于形同虚设。
    """
    hit = gameproc.which_game_process()
    if hit:
        raise HTTPException(
            409, f"检测到 {hit} 正在运行，{action}已阻止。请先退出游戏再试。")


def _as_bool(v, default=False):
    """把前端传来的字符串判定成bool。

    接受 `1/0`、`true/false`、`on/off`、`yes/no`、中文`是/否`。
    认不出来时返回 `default` 而不是抛错 —— 界面上的勾选框只有两种状态，
    解析不出来说明前端传了别的东西，不该让整个操作 500。
    """
    if v is None:
        return default
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s in ("1", "true", "on", "yes", "是", "y"):
        return True
    if s in ("0", "false", "off", "no", "否", "n", ""):
        return False
    return default


def _library():
    """取当前数据目录下的库实例（不创建目录，列表接口不该有副作用）。"""
    return lib_mod.PluginLibrary(lib_mod.library_dir(DATA_DIR))


def _lib_scope_paths(scope):
    """取某个 scope 的 (plugins_dir, logs_dir)。

    没有配置游戏目录时返回 (None, None) —— 调用方据此回 400，
    不在这里抛，避免每个端点各写一遍。
    """
    pm = state.get_pm(scope)
    if pm is None:
        return None, None
    plugins_dir = pm.plugins_dir
    logs_dir = os.path.join(pm.root, "logs")
    return plugins_dir, logs_dir


def _lib_scope_targets(scope):
    """取某个 scope 的各安装目标目录（A1/A3）。

    没配置游戏目录时返回 `None`（调用方据此走「只有 plugins」的旧路径）。
    """
    pm = state.get_pm(scope)
    if pm is None:
        return None
    return pm.target_dirs()


def _lib_installed_state(installed):
    """`installed` 字段有两种形态，都要认（实测踩过：形态不一致导致
    「文件真落盘了、界面却显示未勾选」）。

    - `sync_scope()` 写的是 `{enabled: 文件名}` / `{disabled: 文件名}`
      —— 描述的是**使用目录里的实际形态**（同 stem 可能有多个文件形态）
    - `set_installed()` 写的是 `{state: "enabled"|"disabled"}`
      —— 描述的是**本次操作的结果**

    `{"enabled": ...}` 优先于 `state`：它来自实际扫描，更可信。
    """
    if not isinstance(installed, dict) or not installed:
        return "none"
    if installed.get("enabled"):
        return "enabled"
    if installed.get("state") in ("enabled", "disabled"):
        return installed["state"]
    if installed.get("disabled"):
        return "disabled"
    return "none"


#: D2RLoader 插件的 dll 常用 `d2rl-` 前缀，但**写日志时往往不带**
#: （实测：`d2rl-item-quality-backgrounds.dll` 的日志叫
#:  `item-quality-backgrounds.log`，少了前缀）。所以匹配要去掉前缀再试。
_LOG_PREFIX_CANDIDATES = ("d2rl-", "d2r-")


def _resolve_log_name(logs_dir, entry):
    """找出这个插件在 `logs/` 里真实对应的日志文件名。

    2026-10-07 修的缺陷：原来直接拼 `stem + ".log"`，**找不到就读 0 条记录**
    → 三态恒为「还不知道」。实测 `d2rl-item-quality-backgrounds` 的日志
    叫 `item-quality-backgrounds.log`（少了 `d2rl-` 前缀），而它的日志里
    明明有一条 `[ERROR] safety-check patch failed` 可以判出「不能用」。

    依次尝试（命中即返回，顺序即优先级）：
      1. `plugin_id.log`      —— 日志名与插件 id 一致（最常见）
      2. `stem.log`           —— 与 dll 同名
      3. 去前缀的 `<stem>.log` —— `d2rl-x` → `x.log`（实测的真实情况）
      4. 模糊匹配 `*<stem 去前缀>*.log` —— 兜底，但**必须唯一命中**才认

    找不到就返回第 1 条的猜测值（保持旧行为，让界面显示「暂无该插件的运行日志」）。
    """
    stem = (entry.get("stem") or "").strip()
    pid = (entry.get("plugin_id") or "").strip()
    if not logs_dir or not os.path.isdir(logs_dir):
        return "%s.log" % (pid or stem)
    guess = "%s.log" % (pid or stem)
    if not stem and not pid:
        return guess

    cands = []
    if pid:
        cands.append("%s.log" % pid)
    cands.append("%s.log" % stem)
    bare = stem
    for pre in _LOG_PREFIX_CANDIDATES:
        if bare.lower().startswith(pre):
            bare = bare[len(pre):]
            break
    if bare and bare != stem:
        cands.append("%s.log" % bare)
    for c in cands:
        if os.path.isfile(os.path.join(logs_dir, c)):
            return c

    # 模糊兜底：只认**唯一**命中 —— 多个候选时宁可不猜（猜错会张冠李戴）
    if bare:
        try:
            hits = [f for f in os.listdir(logs_dir)
                    if f.lower().endswith(".log") and bare.lower() in f.lower()]
        except OSError:
            hits = []
        if len(hits) == 1:
            return hits[0]
    return guess


def _dir_size(path):
    """目录递归占用的字节数。文件不存在或读不到时返回 0（不抛）。"""
    total = 0
    if not path or not os.path.exists(path):
        return 0
    if os.path.isfile(path):
        try:
            return os.path.getsize(path)
        except OSError:
            return 0
    for base, _dirs, files in os.walk(path):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(base, fn))
            except OSError:
                pass
    return total


def _lib_view(entries, logs_dir):
    """把库条目 + 日志观测合成界面要的形状。

    三维度与状态的取值规则全在 `observe.merge_manual()` 里：
    **手动填的优先于日志读出来的**，且每一项都带 `_source` 标明来源。

    `installed_state` 是**后端统一判定**的装入态（`enabled` / `disabled` /
    `none`）。前端只准读这个字段，**不许自己再去猜 `installed` 的两种形态**
    —— 那是 2026-10-07 修掉的缺陷（`sync_scope` 写 `{enabled: 文件名}`、
    `set_installed` 写 `{state: "enabled"}`，前端只认后者 → 文件真落盘了
    界面却显示未勾选）。
    """
    out = []
    for e in entries:
        item = dict(e)
        log_name = _resolve_log_name(logs_dir, e)
        obs = observe.observed_dimensions(logs_dir, log_name)
        merged = observe.merge_manual(e, obs)
        item.update(merged)
        item["log_name"] = log_name
        item["has_log"] = bool(obs.get("runs"))
        item["last_records"] = obs.get("records", [])[-4:]
        # ★ 统一的装入态：后端说了算，前端只读它（A13 的关键字段）
        item["installed_state"] = _lib_installed_state(item.get("installed"))
        # ★ 2026-10-15（Hub 融合 P4c-3）：条目的**类型**（plugin / patch）。
        #   界面的「类型」筛选只读这个字段 —— 判定规则留在 library_view 一处，
        #   不在前端复制一份（复制必然漂移）。
        item["lib_type"] = library_view.local_type(e)
        # ★ 2026-10-21：老索引没有 `version` / `version_source` 这两个键 ——
        #   归一成空串，让**接口形状统一**（前端 `e.version || "未标注"` 照常工作，
        #   但外部消费者/断言不必区分「键不存在」和「值为空」）。
        item.setdefault("version", "")
        item.setdefault("version_source", "")
        out.append(item)
    return out


# ⚠ 2026-10-17（用户反馈「反复切换页面仍要等很久」）：本文件里**只读的 GET 端点
#   一律声明成 `def`（同步）而不是 `async def`** —— FastAPI 会把同步端点丢到
#   **anyio 线程池**（默认 40 线程）执行；而 `async def` 端点跑在事件循环上，
#   里面做阻塞式文件 I/O（读 toml / 扫目录 / 读 exe 版本资源…）会把**整个循环占住**，
#   于是所有请求**串行排队**（探针实测：8 并发 = 8 × 单次耗时，逐条递增）。
#   ⇒ 新增只读端点时请照此办理：**同步读用 `def`，只有真正 await I/O 的才用 `async def`**。
#   （会改 state / 落盘 / 开标签的端点、以及所有 POST 保持原样，别混。）
@app.get("/api/library/summaries")
def library_summaries(scope: Optional[str] = None):
    """库条目的中文摘要（A9）。

    **不复用 `/api/plugins/summaries`**：那个端点扫的是使用目录
    （`pm.scan()`），库里没装进使用目录的条目根本扫不到 ——
    复用它会让「库里有但没装的插件」永远拿不到摘要。

    沿用同样的口径与缓存：只送「名字部分」进翻译、作者名不进
    （H3 的要求），命中缓存即时返回。
    """
    lib = _library()
    entries = lib.list_entries(None)
    overrides = load_overrides(_name_overrides_path())
    items = []
    for e in entries:
        stem = e.get("stem") or ""
        # override 命中的直接用自己的名字，不进翻译
        items.append((stem, None if stem in overrides else stem))
    texts = [src for _, src in items if src]
    out = {}
    if texts:
        try:
            results = state.translator.translate_batch(texts)
        except EngineError:
            results = {}
        for stem, src in items:
            out[stem] = stem if src is None else (results.get(src) or "")
    return {"summaries": out}


@app.get("/api/library/rules")
def library_rules():
    """导入规则模块列表（B6 的卡片 UI 数据源）。

    每个模块一张卡、每条规则一条，**并带上 README 原文出处** ——
    出处是必填项（`validate_module` 会拒收没有出处的模块），
    所以界面上一眼能看到「这条规则凭什么这么判」，而不是凭空生效。
    """
    res = plugin_rules.load_modules(PLUGIN_RULES_DIR)
    modules = []
    for m in res["modules"]:
        modules.append({
            "module": m["module"],
            "version": m["version"],
            "priority": m["priority"],
            "description": m.get("description", ""),
            "evidence": m.get("evidence", ""),
            "file": m.get("file"),
            "merged_from": m.get("merged_from", []),
            "rules": [{"kind": r.get("kind"), "target": r.get("target"),
                       "role": r.get("role", ""),
                       "match": r.get("match") or {},
                       "shape": r.get("shape"),
                       "note": r.get("note", ""),
                       "evidence": r.get("evidence", "")}
                      for r in m["rules"]],
        })
    return {"ok": True, "modules": modules,
            "skipped": res["skipped"],
            "dir": PLUGIN_RULES_DIR,
            "target_names": {
                "plugins": "使用目录的 plugins\\（dll 放这儿）",
                "config": "使用目录的 config\\（配置放这儿）",
                "patches": "使用目录的 patches\\（补丁 json 放这儿）",
                "data": "游戏根目录的 data\\（游戏数据表，不在 d2rloader 里）",
            }}


@app.post("/api/library/open-folder")
async def library_open_folder():
    """在资源管理器里打开库的目录（B5）。

    只允许打开**库自己的目录**（白名单），不接受任意路径 ——
    这是个"打开目录"的入口，让它能打开任意路径等于开了个文件浏览器。
    """
    lib = _library()
    target = lib.dir
    if not os.path.isdir(target):
        raise HTTPException(404, "库目录还不存在：%s" % target)
    _reveal_whitelist_check(target)
    try:
        if sys.platform == "win32":
            os.startfile(target)  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", target])
        else:
            subprocess.Popen(["xdg-open", target])
    except OSError as e:
        raise HTTPException(500, "打开目录失败：%s" % e)
    return {"ok": True, "path": target}


def _reveal_whitelist_check(target):
    """只放行工具自己的数据目录（与 `/api/reveal` 同一口径的安全约束）。

    ⚠️ 基线用**本模块的 `DATA_DIR`**，不另调 `app_paths.data_dir()` 重算 ——
    两者在正常运行下一致，但一旦 `DATA_DIR` 被改（测试沙盒 / 便携模式 /
    打包后的路径重定向），拿另一个来源去比就会**误拦合法的库目录**。
    实测踩过：测试里把 `api.DATA_DIR` 指到临时目录后，这里直接报
    「只允许打开工具自己的数据目录」，打不开库了。
    """
    base = os.path.normcase(os.path.abspath(DATA_DIR))
    tgt = os.path.normcase(os.path.abspath(target))
    if tgt != base and not tgt.startswith(base + os.sep):
        raise HTTPException(403, "只允许打开工具自己的数据目录")


@app.get("/api/library")
def library_list(scope: Optional[str] = None):
    """插件库列表：条目 + 三维度 + 三态 + 按作者分组。"""
    lib = _library()
    plugins_dir, logs_dir = _lib_scope_paths(scope)
    # 有使用目录时先对齐现状（用户可能手工改过目录），只观察不移动。
    # A3：补丁/数据表类插件不在 plugins\ 里，要把各目标目录一起传进去，
    #     否则它们装好了界面也显示「没启用」。
    entries = lib.list_entries(plugins_dir if plugins_dir else None,
                               target_dirs=_lib_scope_targets(scope)
                               if plugins_dir else None)
    items = _lib_view(entries, logs_dir)
    # A9：把**插件管理页那套展示名**补上，两页才显示同一个名字。
    # `display_name` 与 `name_source` 的口径完全沿用 `/api/plugins`：
    #   overrides 里手工改过的优先（name_source=override），
    #   否则用 `作者_去前缀后的名字`（name_source=auto）。
    # 不另发明一套命名逻辑 —— 否则两页永远对不上。
    overrides = load_overrides(_name_overrides_path())
    for it in items:
        stem = it.get("stem") or ""
        if stem in overrides:
            it["display_name"] = overrides[stem]
            it["name_source"] = "override"
        else:
            it["display_name"] = stem or it.get("lib_name") or ""
            it["name_source"] = "auto"
    groups = lib.group_by_author(items)
    idx = lib.load_index()
    return {
        "ok": True,
        "lib_dir": lib.dir,
        "configured": plugins_dir is not None,
        "scope": state.get_scope(scope).to_dict() if state.get_scope(scope) else None,
        "entries": items,
        "groups": groups,
        # ★ F2（2026-10-07）：标签改为**用户可增删** → 以索引里的为准。
        #   `tags` 是权威字段；`preset_tags` 保留为**兼容别名**（旧前端/旧断言在用），
        #   两者同值。新代码一律用 `tags`。
        "tags": lib.get_tags(),
        "preset_tags": lib.get_tags(),
        # F2：内置默认值，「恢复默认标签」按钮用（不写盘，只是给界面一个参照）
        "default_tags": list(lib_mod.PRESET_TAGS),
        "scope_summary": observe.summarize_scope_log(logs_dir) if logs_dir else None,
        "stats": {
            "total": len(items),
            "works": sum(1 for x in items if x["state"] == lib_mod.ST_WORKS),
            "broken": sum(1 for x in items if x["state"] == lib_mod.ST_BROKEN),
            "unknown": sum(1 for x in items if x["state"] == lib_mod.ST_UNKNOWN),
            "installed": sum(1 for x in items
                             if _lib_installed_state(x.get("installed"))
                             == "enabled"),
            # ★ F3：未加载 = 没装到使用目录（disabled 或 none 都算）
            "not_installed": sum(1 for x in items
                                 if _lib_installed_state(x.get("installed"))
                                 != "enabled"),
        },
        "index_version": idx.get("version"),
    }


class LibTagsReq(BaseModel):
    """整表替换标签列表。空列表是合法值（用户可以故意清空）。"""
    tags: list = []


@app.post("/api/library/install")
async def library_install(req: LibInstallReq):
    """勾选 = 复制到使用目录；取消勾选 = 移到 `plugins/disabled/`。

    **库本体永远不动**（`set_installed` 内部保证）。

    勾选时顺带做第 11 条：`config/` 里没这份配置就从库恢复一份出厂原始版
    （`set_installed` 只在**缺失**时恢复，已有配置绝不覆盖）。
    """
    _running_guard("切换插件启停")
    pm = state.get_pm(req.scope)
    if pm is None:
        raise HTTPException(400, "未配置 D2RLoader 目录")
    lib = _library()
    want = _as_bool(req.value, default=True)
    # A1：把各安装目标的真实目录传进去，让 mpq / 配置 / 补丁 / data 表
    # 各自去该去的地方（不传就只有 plugins + config，其余会如实报「未放置」）。
    # 变体只在**启用**时有意义；停用时那半边由 set_installed 自动存档。
    use_variant = (req.variant or "").strip()
    if use_variant in ("", "default", "none"):
        use_variant = None
    elif not want:
        use_variant = None
    r = lib.set_installed(req.lib_name, want, pm.plugins_dir,
                          config_dir=pm.config_dir,
                          pkg_dir=req.pkg_dir,
                          target_dirs=pm.target_dirs(),
                          variant=use_variant)
    if not r.get("ok"):
        raise HTTPException(404, r.get("error") or "操作失败")
    # 回报当前有哪些变体 —— 前端要靠它显示「有修改配置版可用」
    _e = lib.find_entry(lib.load_index(), req.lib_name) or {}
    return {"ok": True, "enabled": want, "actions": r.get("actions", []),
            "variants": lib.list_variants(_e),
            "lib_intact": os.path.isfile(lib.lib_path(req.lib_name, _e))}


@app.post("/api/library/bulk")
async def library_bulk(req: LibBulkReq):
    """全部勾上 / 全部取消勾上（第 3 节第 13 条）。

    逐个走 `set_installed`，**任何一个失败都不吞掉** —— 汇总返回，
    界面上要能看出「哪几个没成功、为什么」。
    """
    _running_guard("批量切换插件启停")
    pm = state.get_pm(req.scope)
    if pm is None:
        raise HTTPException(400, "未配置 D2RLoader 目录")
    lib = _library()
    idx = lib.load_index()
    done, failed = [], []
    for e in idx["entries"]:
        name = e.get("lib_name")
        if not name:
            continue
        try:
            r = lib.set_installed(name, req.enable, pm.plugins_dir,
                                  config_dir=pm.config_dir,
                                  target_dirs=pm.target_dirs())
        except Exception as ex:            # 单个失败不能中断整批
            failed.append({"lib_name": name, "error": "%s: %s"
                           % (type(ex).__name__, ex)})
            continue
        if r.get("ok"):
            done.append(name)
        else:
            failed.append({"lib_name": name,
                           "error": r.get("error") or "未知原因"})
    return {"ok": not failed, "enabled": req.enable,
            "done": done, "done_count": len(done), "failed": failed,
            "total": len(idx["entries"])}


@app.post("/api/library/meta")
async def library_meta(req: LibMetaReq):
    """改标签 / 状态 / 三个版本维度 / **作者**。传空串 = 清空该项。"""
    lib = _library()
    idx = lib.load_index()
    e = lib.find_entry(idx, req.lib_name, req.pkg_dir)
    if e is None:
        raise HTTPException(404, "库里没有这个插件：%s（pkg=%s）"
                            % (req.lib_name, req.pkg_dir or "-"))
    if req.tags is not None:
        raw = req.tags.replace("，", ",")
        e["tags"] = [t.strip() for t in raw.split(",") if t.strip()]
    if req.manual_state is not None:
        v = (req.manual_state or "").strip()
        if v and v not in (lib_mod.ST_WORKS, lib_mod.ST_BROKEN, lib_mod.ST_UNKNOWN):
            raise HTTPException(400, "状态只能是能用 / 不能用 / 还不知道")
        e["manual_state"] = v or None
    for field in ("game_build", "loader_version", "mod_scope", "author"):
        val = getattr(req, field)
        if val is not None:
            e[field] = val.strip()
    # ★ 2026-10-21：版本。手填的标 source=manual（界面要能看出这条是读出来的还是填的）
    if req.version is not None:
        e["version"] = req.version.strip()
        e["version_source"] = "manual" if req.version.strip() else ""
    lib.save_index(idx)
    e2 = lib.find_entry(lib.load_index(), req.lib_name, req.pkg_dir)
    return {"ok": True, "entry": e2}


@app.get("/api/library/tags")
def library_tags_get():
    """读标签列表（没设置过时返回内置默认）。"""
    lib = _library()
    return {"ok": True, "tags": lib.get_tags()}


@app.post("/api/library/tags")
async def library_tags_set(req: LibTagsReq):
    """整表替换标签列表。**空列表是合法值**（用户可以故意全删光）。

    只存标签本身，**不校验标签是否被使用** —— 删掉一个正在用的标签时，
    条目上那份标签仍留着（只是筛选栏里不再列它）。
    这是有意的：改筛选栏不该顺手改用户条目的数据。
    """
    lib = _library()
    tags = lib.set_tags(req.tags)
    return {"ok": True, "tags": tags}


@app.post("/api/library/import")
async def library_import(req: LibImportReq):
    """把文件 / 文件夹 / zip 收进库。**默认不启用**（第 3 节第 12 条）。

    ## A12（2026-10-07 修的真实 bug）

    旧实现只接受**单个 dll 文件**：

    - `valid = [p for p in paths if os.path.isfile(p)]` ——
      **文件夹直接被判无效** → 报 400「没有有效的插件文件」，用户看到的就是
      「导入的插件没有实际进入插件库」；
    - 接口**从头到尾没有解压逻辑** → zip 也不支持；
    - `import_file()` 只 `copy2` 一个 dll → mpq / README / 配置文件全丢在原地。

    现在按 `plugin_package.scan_package()` 的归组结果入库：
    文件夹与 zip 都支持，附属物跟着本体一起进库，README 作为说明存下。

    同名不同版本并存：撞名时自动加 ` (2)` 后缀，不覆盖。
    """
    paths = [p for p in (req.paths or []) if p]
    if not paths:
        raise HTTPException(400, "没有选择任何文件")
    lib = _library()
    lib.ensure_dirs()
    tags = [t.strip() for t in (req.tags or "").split(",") if t.strip()]

    # ★★ 规则表是导入的**前置条件**，必须**先验**它（2026-10-07 自验证发现）。
    #   顺序错了的后果：规则表为空时，路径校验会先抛「路径不存在」，
    #   于是打包态规则表缺失这个缺陷**完全被掩盖** —— 实测把 spec 里的
    #   `configview/rules` 去掉重新打包，打包态导入照样「正常」返回 400，
    #   验收脚本 78 项全绿，**一条都没抓到**。
    #   现在先查规则表，缺它就直接报错，且报的是**真实原因**。
    _rules = plugin_rules.load_modules(PLUGIN_RULES_DIR)
    rules = _rules["rules"]
    if not rules:
        raise HTTPException(
            500, "导入规则表是空的 —— 没有任何规则可匹配，拒绝盲导入。"
                 "这是打包漏收数据文件造成的，请重新打包"
                 "（spec 里要带 configview/rules）。"
                 "已加载模块：%s；被跳过：%s"
                 % ([m["module"] for m in _rules["modules"]],
                    _rules["skipped"][:3]))

    # ★ 路径不存在要**如实报错**，不能静默跳过（静默跳过会让用户以为导入成功
    #   但库里什么都没有 —— 这正是 A12「导入没实际进库」那种现象的翻版）。
    missing = [p for p in paths if not os.path.exists(p)]
    if missing and len(missing) == len(paths):
        raise HTTPException(
            400, "这些路径不存在：%s" % "、".join(os.path.basename(m)
                                                 for m in missing[:5]))
    if missing:
        # 一部分存在一部分不存在：只导入存在的，如实报出哪些没找到
        paths = [p for p in paths if os.path.exists(p)]

    # ---- zip 先解到临时目录（zip 不是文件夹，原逻辑会当无效路径）----
    tmp_dirs = []
    added, failed, notes = [], [], []
    try:
        # ★ 2026-10-13：解压目录 → **原始包名** 的映射。
        #   以前「未归类」记录的 source 直接存解压临时目录
        #   （%TEMP%\d2rl_lib_extract\<hash>），导入一结束就被清理 ——
        #   用户界面上看到一条早已不存在的路径，像是界面坏了。
        #   现在记原始 zip 文件名；找不到映射时退回目录名（老行为）。
        zip_label = {}
        for src in paths:
            if os.path.isfile(src) and src.lower().endswith(".zip"):
                try:
                    _tmp = _extract_zip(src)
                    tmp_dirs.append(_tmp)
                    zip_label[os.path.normcase(os.path.abspath(_tmp))] = \
                        os.path.basename(src)
                except Exception as ex:
                    failed.append({"path": os.path.basename(src),
                                   "error": "解压失败：%s: %s"
                                            % (type(ex).__name__, ex)})

        # ★ zip 已解压到 tmp_dirs，**原 zip 文件必须从扫描目标里排除**。
        #   否则 zip 自己会走「单文件」分支被当成插件导入 ——
        #   实测踩过：导入一个包得到 2 条，多出来那条是 zip 本身（`pkg.dll`）。
        zip_paths = {os.path.normcase(os.path.abspath(p)) for p in paths
                     if p.lower().endswith(".zip")}
        scan_targets = [(p, p) for p in paths
                        if (os.path.isdir(p)
                            or (os.path.isfile(p)
                                and os.path.normcase(os.path.abspath(p))
                                not in zip_paths))]
        scan_targets += [(d, zip_label.get(os.path.normcase(os.path.abspath(d)),
                                           os.path.basename(d.rstrip(os.sep))))
                         for d in tmp_dirs]

        for target, label in scan_targets:
            if os.path.isdir(target):
                res = plugin_package.scan_package(target, rules)
                for pkg in res["packages"]:
                    if pkg["kind"] != plugin_rules.KIND_PRIMARY:
                        continue
                    try:
                        e = _import_one_package(lib, target, pkg, tags)
                        added.append({"lib_name": e["lib_name"],
                                      "pkg_dir": e.get("pkg_dir"),
                                      "stem": e["stem"],
                                      "sha256": e["sha256"],
                                      "size": e["size"],
                                      "target": pkg["target"],
                                      "extras": len(pkg["items"]) - 1,
                                      "readme": pkg["readme"]})
                    except Exception as ex:
                        failed.append({"path": label,
                                       "error": "%s: %s"
                                                % (type(ex).__name__, ex)})
                # ★ 2026-10-11（用户点名要的「未归类」条目）：
                #   未识别的文件以前只在 notes 里闪一下就没了 —— 用户事后
                #   想查「这个包里到底有什么没装」无从查起。现在**落成记录**，
                #   按来源包分组存进库里，界面上单列一个「未归类」条目。
                _unmatched = list(res["unmatched"])
                for pkg in res["packages"]:
                    _unmatched += list(pkg["unmatched"])
                for u in _unmatched:
                    notes.append("未识别：%s（%s）" % (u["name"], u["reason"]))
                if _unmatched:
                    # ★ 2026-10-13：记 **label（原始包名）** 而不是 target（解压临时目录）——
                    #   临时目录随即被清理，记下来只会让用户看到一条失效路径。
                    _n = lib.add_unclassified(label, _unmatched)
                    if _n > 0:
                        notes.append("已记入「未归类」%d 条" % _n)
                    elif _n < 0:
                        # 写盘失败要说出来，不能闷掉（否则用户以为记上了）
                        notes.append("「未归类」记录**写入失败**，本次未记录")
            else:
                # 单个 dll / json 文件：走原有单文件路径
                try:
                    e = lib.import_file(target, tags=tags)
                    added.append({"lib_name": e["lib_name"],
                                  "pkg_dir": e.get("pkg_dir"),
                                  "sha256": e["sha256"],
                                  "size": e["size"], "stem": pkg_stem(target),
                                  "target": "plugins", "extras": 0,
                                  "readme": None})
                except Exception as ex:
                    failed.append({"path": os.path.basename(target),
                                   "error": "%s: %s" % (type(ex).__name__, ex)})
    finally:
        for d in tmp_dirs:
            shutil.rmtree(d, ignore_errors=True)

    # ---- D3：入库后启用（把库里那份复制到使用目录）----
    # 库里是唯一本体，所以启用走 `set_installed` —— 它负责把整个
    # `pkgs/<stem>/` 的内容（dll + mpq 目录）一起复制到使用目录。
    # ★ 只对**入库成功**的条目做；失败项不启用（否则库里没有却被标记启用）。
    enabled = []
    if req.enable and added:
        pm = state.get_pm(req.scope)
        if pm is None:
            notes.append("入库成功，但未启用：未配置 D2RLoader 目录")
        else:
            lib = _library()
            for a in added:
                try:
                    r = lib.set_installed(a["lib_name"], True, pm.plugins_dir,
                                          config_dir=pm.config_dir,
                                          target_dirs=pm.target_dirs(),
                                          pkg_dir=a.get("pkg_dir"))
                    if r.get("ok"):
                        enabled.append({"lib_name": a["lib_name"],
                                        "actions": r.get("actions") or []})
                    else:
                        failed.append({"path": a["lib_name"],
                                       "error": "入库成功但启用失败：%s"
                                                % (r.get("error") or "未知原因")})
                except Exception as ex:
                    failed.append({"path": a["lib_name"],
                                   "error": "启用失败：%s: %s"
                                            % (type(ex).__name__, ex)})

    return {"ok": not failed, "added": added, "failed": failed,
            "notes": notes, "enabled": enabled}


def pkg_stem(path):
    """单文件入库时用的词干（去扩展名）。"""
    return os.path.splitext(os.path.basename(path))[0]


def _safe_extract_dir(base, member):
    """算出成员在 `base` 下的安全落盘路径，**拒绝越界的成员**。

    防Zip Slip：包里可能有 `../../evil.dll` 这种成员名，直接拼路径会写到
    目标目录外面去。复用 `importer.is_suspicious_member()` 的判定口径。
    """
    parts = [p for p in member.replace("\\", "/").split("/") if p]
    if not parts:
        return None
    if any(p == ".." for p in parts) or member.startswith("/") \
            or (len(member) > 1 and member[1] == ":"):
        return None
    fp = os.path.normpath(os.path.join(base, *parts))
    if not fp.startswith(os.path.normpath(base) + os.sep):
        return None
    return fp


def _extract_zip(zip_path):
    """把 zip 解到临时目录，返回解压后的根目录。调用方负责清理。"""
    tag = uuid.uuid4().hex[:8]
    dest = os.path.join(TMP_EXTRACT_DIR, tag)
    os.makedirs(dest, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        for member in z.namelist():
            if member.endswith("/"):
                continue
            if importer.is_suspicious_member(member):
                continue
            fp = _safe_extract_dir(dest, member)
            if fp is None:
                continue
            os.makedirs(os.path.dirname(fp), exist_ok=True)
            try:
                with z.open(member) as src, open(fp, "wb") as out:
                    shutil.copyfileobj(src, out)
            except (OSError, zipfile.BadZipFile):
                # 单个成员解不出来就跳过，不要整包失败
                continue
    return dest


def _import_one_package(lib, pkg_dir, pkg, tags, hub=None, author=None):
    """把一个归组好的包收进库：本体入库 + 附属物跟着入库。

    本体按 `import_file()` 的既有做法存成 `lib_name`；
    **附属物存进 `payload/<stem>/` 旁边的 `extras/`，并把清单记进条目**，
    勾选时 `_move_extras()` 才知道要搬哪些。

    `hub`（2026-10-15，Hub 融合 P3）是从 Hub 下载时的溯源信息，原样落到条目上；
    手工导入不传 → 条目的 `hub` 为 None。

    `author`（2026-10-15，P4c-2）：从 Hub 装时把**作者**一起记进库条目。
    ⚠️ 不记的话，库里那些插件的作者是空的 → 界面按作者分组时全归到
    「未知作者」；而 Hub 明明给了作者（这与用户反馈的「界面上作者显示成
    未知作者」是同一类症状，只是发生在**入库之后**）。
    ⚠️ 这里用 `library_view._author_name()` 归一 —— Hub 的 `author` 在
    **列表/详情两个端点形状不同**（str / dict），别只认一种。
    """
    # 先按单文件方式收本体（复用既有逻辑：撞名加后缀、算 sha256）
    primary = None
    for it in pkg["items"]:
        if it.get("kind") == plugin_rules.KIND_PRIMARY or \
                (pkg["kind"] == plugin_rules.KIND_PRIMARY
                 and primary is None and it["target"] == pkg["target"]):
            primary = it
            break
    if primary is None:
        raise ValueError("包里没有本体文件")
    entry = lib.import_file(primary["path"],
                            name_hint=os.path.splitext(primary["name"])[0],
                            tags=tags, hub=hub, author=author)
    stem = entry["stem"]

    # 附属物（mpq / txt / 额外 dll / README）跟着入库
    extras = [it for it in pkg["items"] if it is not primary]
    readme_src = pkg.get("readme_path")
    if readme_src and os.path.isfile(readme_src):
        extras = extras + [{"name": os.path.basename(readme_src),
                            "path": readme_src, "shape": "file",
                            "target": "_doc", "role": "说明文档",
                            "size": _safe_size(readme_src)}]
    if extras:
        # ★★ 2026-10-07 修的缺陷：附属物原来存进**独立的 `extras/<stem>/`**，
        #   而本体在 `pkgs/<stem>/` —— 于是「一个插件的文件」被拆到**两个目录**，
        #   用户在库里只能看到 dll，看不到 mpq（实测 `BUFF显示.zip`：
        #   `extras/d2rl-buff-panel/d2rl-buff-panel.mpq` + `pkgs/d2rl-buff-panel/*.dll`）。
        #   这违背了 B1「一个插件一个文件夹，打开就能看清它有哪些文件」的约定。
        #   改成：**附属物落到 `pkgs/<stem>/` 里，与本体同放**。
        pkg_dir = lib.pkg_dir(stem)
        os.makedirs(pkg_dir, exist_ok=True)
        manifest = []
        for it in extras:
            dst = os.path.join(pkg_dir, it["name"])
            try:
                if os.path.isdir(it["path"]):
                    if os.path.isdir(dst):
                        shutil.rmtree(dst, ignore_errors=True)
                    shutil.copytree(it["path"], dst)
                else:
                    shutil.copy2(it["path"], dst)
                manifest.append({"name": it["name"], "shape": it["shape"],
                                 "target": it["target"], "role": it["role"],
                                 "size": it["size"]})
            except OSError as ex:
                manifest.append({"name": it["name"], "shape": it["shape"],
                                 "target": it["target"], "role": it["role"],
                                 "error": str(ex)})
        idx = lib.load_index()
        ent = lib.find_entry(idx, entry["lib_name"])
        if ent is not None:
            ent["extras"] = manifest
            ent["target"] = pkg["target"]
            ent["readme"] = pkg["readme"]
            ent["readme_text"] = pkg["readme_text"]
            ent["config_name"] = _pick_config_name(pkg)
            lib.save_index(idx)
    else:
        idx = lib.load_index()
        ent = lib.find_entry(idx, entry["lib_name"])
        if ent is not None:
            ent["extras"] = []
            ent["target"] = pkg["target"]
            ent["readme"] = pkg["readme"]
            ent["readme_text"] = pkg["readme_text"]
            ent["config_name"] = _pick_config_name(pkg)
            lib.save_index(idx)
    return entry


def _safe_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def _pick_config_name(pkg):
    """包里那个配置文件叫什么（**独立命名，不假设与插件同名**）。

    实测：`AutoGoldPickup.dll` 配的是 `gold-pickup-range.toml`（A7）。
    """
    for it in pkg["items"]:
        if it.get("target") == "config":
            return it["name"]
    return None


@app.post("/api/library/store-config")
async def library_store_config(req: LibMetaReq, scope: Optional[str] = None):
    """把使用目录里的配置存成「出厂原始版」进库（第 3 节第 10 条）。"""
    lib = _library()
    _, logs_dir = _lib_scope_paths(scope)
    pm = state.get_pm(scope)
    if pm is None:
        raise HTTPException(400, "未配置 D2RLoader 目录")
    idx = lib.load_index()
    e = lib.find_entry(idx, req.lib_name, req.pkg_dir)
    if e is None:
        raise HTTPException(404, "库里没有这个插件：%s（pkg=%s）"
                            % (req.lib_name, req.pkg_dir or "-"))
    # 找该 stem 对应的配置文件。**必须用 `pm.match_config(stem)` 而不是自己遍历
    # `available_configs()`** —— 后者返回的是**文件名**（不是完整路径），
    # 当成路径用会永远找不到；而且 `match_config` 已经处理了手动关联、
    # `normalize_name` 归一、多个匹配取最短名、跳过 d2rloader.toml 这些规则。
    src = pm.match_config(e.get("stem") or "")
    if not src or not os.path.isfile(src):
        raise HTTPException(404, "使用目录里找不到这个插件的配置文件")
    rel = lib.store_factory_config(req.lib_name, src)
    if not rel:
        raise HTTPException(400, "存不进库（源文件不存在）")
    return {"ok": True, "config_name": rel, "source": os.path.basename(src)}


def _config_state_one(pm, scope, config_name):
    """「这份配置被用户改过没有」的**单个**判定（第 3 节第 10 条）。

    用现成的 `statepack.baseline_values()`：拿基线与当前那份逐键比对。
    比不出来（没基线 / 解析失败）返回 `changed=None` 而不是「未改动」——
    「不知道有没有改」和「确认没改」不是一回事。

    ★ 2026-10-16（用户反馈问题 1）：这段从端点里抽出来，**批量端点复用同一份逻辑**
      —— 逐插件一个请求正是「切页请求风暴」的最大来源（34 个插件 = 34 个请求）。
    """
    if pm is None:
        return {"ok": True, "changed": None, "reason": "未配置 D2RLoader 目录",
                "keys_total": 0, "keys_changed": 0}
    cur = os.path.join(pm.config_dir, config_name) \
        if hasattr(pm, "config_dir") else None
    cur = cur or os.path.join(pm.root, "config", config_name)
    if not os.path.isfile(cur):
        return {"ok": True, "changed": None, "reason": "使用目录里没有这份配置",
                "keys_total": 0, "keys_changed": 0}
    sc = state.get_scope(scope)
    scope_key = sc.key if sc else "global"
    base = statepack.baseline_values(DATA_DIR, scope_key, config_name)
    if base is None:
        return {"ok": True, "changed": None, "reason": "没有可比对的出厂基线",
                "keys_total": 0, "keys_changed": 0}
    from configview import config_model as _cm
    from configview import jsonconf as _jc
    try:
        text = open(cur, "r", encoding="utf-8").read()
        if cur.lower().endswith(".json"):
            doc = _jc.parse(text, cur)
            vals = {}
            for g in _jc.to_editor(doc)["groups"]:
                for en in g["entries"]:
                    vals[".".join(str(x) for x in en["path"])] = en["value"]
        else:
            lines, _ = _cm.parse(text)
            vals = {ln.key: ln.value for ln in lines if ln.kind == "entry"}
    except Exception as ex:                       # noqa: BLE001
        return {"ok": True, "changed": None,
                "reason": "当前配置解析失败：%s" % ex,
                "keys_total": 0, "keys_changed": 0}
    keys = set(base) | set(vals)
    diff = [k for k in keys if str(base.get(k, "")) != str(vals.get(k, ""))]
    return {"ok": True, "changed": bool(diff),
            "keys_total": len(keys), "keys_changed": len(diff),
            "changed_keys": sorted(diff)[:20]}


@app.get("/api/library/config-state")
def library_config_state(lib_name: str, config_name: str,
                               scope: Optional[str] = None):
    """判断「这份配置被用户改过没有」（第 3 节第 10 条）。单个条目版。"""
    lib = _library()
    idx = lib.load_index()
    e = lib.find_entry(idx, lib_name)
    if e is None:
        raise HTTPException(404, "库里没有这个插件：%s" % lib_name)
    return _config_state_one(state.get_pm(scope), scope, config_name)


@app.get("/api/library/config-states")
def library_config_states(scope: Optional[str] = None):
    """★ 2026-10-16（用户反馈问题 1）：**批量**取所有条目的配置改动状态。

    为什么加它：库页原来对**每个**「有出厂配置」的条目各打一次
    `/api/library/config-state`（本机实测 34 个 → 34 个并发请求）。而本机实测
    后端的 8 并发是**串行排队**的（干净基线：单请求 ~150ms，8 并发 ≈ 8×），
    叠加「切页不取消」→ 快速切页时请求堆积几十条、落地的页面一直转圈。

    改成一次请求后：**请求数 34 → 1**，而且索引只读一遍。
    返回 `{"ok": True, "states": {lib_name: {...}}}`（形状与单个端点一致）。
    """
    lib = _library()
    idx = lib.load_index()
    pm = state.get_pm(scope)
    # ★ 2026-10-31（UI 审核 #35）：库里记的 `config_basename` 是**出厂配置**的
    #   文件名（用户"存入当前配置"时才有），它不等于"这个插件在当前范围生效的
    #   那份配置" —— 实测这台机器的库里 39 条**一条出厂配置都没有**，
    #   但游戏那边 15 个插件都有生效配置。真正权威的是**扫描出来的 `config_path`**
    #   （与 `/api/plugins` 同源、同一次 `pm.scan()`）。
    #   ⇒ 先按 lib 文件名（= 插件名）建一张「生效配置路径」表，再逐条目挂上去。
    eff_cfg = {}
    if pm is not None:
        try:
            for p in pm.scan():
                if getattr(p, "config_path", None):
                    eff_cfg[p.name] = p.config_path
        except Exception:                        # noqa: BLE001  扫描失败不该让整页挂掉
            eff_cfg = {}
    out = {}
    for e in (idx.get("entries") or []):
        if not isinstance(e, dict):
            continue
        name = e.get("lib_name") or ""
        cfg = e.get("config_basename") or ""
        if not name:
            continue
        rec = {}
        if cfg and e.get("factory_config_exists"):
            rec.update(_config_state_one(pm, scope, cfg))
        # 「生效配置」：优先用扫描出来的路径；老条目退回到库记的出厂配置名
        path = eff_cfg.get(name)
        if not path and cfg and pm is not None:
            base = getattr(pm, "config_dir", None) or os.path.join(pm.root, "config")
            path = os.path.join(base, cfg)
        if path:
            rec["config"] = {"name": os.path.basename(path), "path": path,
                             "exists": os.path.isfile(path)}
        if rec:
            out[name] = rec
    return {"ok": True, "states": out, "count": len(out)}


@app.post("/api/library/restore-config")
async def library_restore_config(req: LibMetaReq, scope: Optional[str] = None):
    """从库的出厂原始版恢复一份配置到使用目录（第 3 节第 11 条）。"""
    _running_guard("恢复出厂配置")
    lib = _library()
    idx = lib.load_index()
    e = lib.find_entry(idx, req.lib_name, req.pkg_dir)
    if e is None:
        raise HTTPException(404, "库里没有这个插件：%s（pkg=%s）"
                            % (req.lib_name, req.pkg_dir or "-"))
    src = lib.factory_config_path(e)
    if not src:
        raise HTTPException(404, "库里没有这个插件的出厂配置")
    pm = state.get_pm(scope)
    if pm is None:
        raise HTTPException(400, "未配置 D2RLoader 目录")
    # 用 `factory_config_name()`（源配置真实名）而不是 `basename(src)`：
    # 库里那份可能因同名被加过 ` (2)` 后缀，恢复成 `xxx (2).toml`
    # D2RLoader 认不出来，等于没恢复。
    name = lib.factory_config_name(e) or os.path.basename(src)
    dst_dir = os.path.join(pm.root, "config")
    os.makedirs(dst_dir, exist_ok=True)
    dst = os.path.join(dst_dir, name)
    shutil.copy2(src, dst)
    return {"ok": True, "restored": name, "path": dst}


@app.post("/api/library/remove")
async def library_remove(req: LibMetaReq):
    """从库里移除一个插件。**唯一不可逆的操作** —— 先备份再删。"""
    _running_guard("从库里移除插件")
    lib = _library()
    bak = os.path.join(DATA_DIR, "backups", "library-removed")
    r = lib.remove(req.lib_name, to_backup_dir=bak)
    if not r.get("ok"):
        raise HTTPException(404, r.get("error") or "移除失败")
    return {"ok": True, "removed": r.get("removed"), "backup": r.get("backup")}


class LibHealthCleanReq(BaseModel):
    """A4：清理**选中的**问题项。

    `picks` 形如 `[{"type": "empty_dir", "key": "foo"}]`。
    ⚠️ 后端**不信任**这份清单 —— `library_health.clean()` 会先重新扫一遍，
    只认当前确实存在且可清理的项（界面显示的是旧的也不会误伤）。
    """
    picks: list = []


class LibAssignReq(BaseModel):
    """把一个未归类文件分配给某个插件。"""

    source: str
    name: str
    lib_name: str


@app.get("/api/library/unclassified")
def library_unclassified():
    """未归类记录（按来源包 → 类型分组）。

    需求 4：导入时认不出来的文件以前只在弹窗里闪一下就没了，
    现在落成记录、并在库页单列一块，让用户能人工分配到某个插件。
    """
    lib = _library()
    return {"ok": True, "groups": lib.unclassified_grouped()}


@app.post("/api/library/unclassified/assign")
async def library_unclassified_assign(req: LibAssignReq):
    """把未归类的某个文件分配给库里的一个插件（复制进该插件的包目录）。"""
    _running_guard("分配未归类文件")
    lib = _library()
    r = lib.assign_unclassified(req.source, req.name, req.lib_name)
    if not r.get("ok"):
        raise HTTPException(400, r.get("error") or "分配失败")
    return r


@app.post("/api/library/unclassified/clear")
async def library_unclassified_clear(source: Optional[str] = None):
    """清掉未归类记录（不带 source = 全清）。"""
    _running_guard("清空未归类记录")
    lib = _library()
    n = lib.clear_unclassified(source)
    if n < 0:
        raise HTTPException(500, "写记录文件失败")
    return {"ok": True, "cleared": n}


# ★★ 纪律（2026-10-31）：**只读端点一律写同步 `def`，不写 `async def`**。
#   FastAPI 把 `async def` 跑在事件循环上 —— 里面只要有一处阻塞 I/O（扫磁盘、
#   urllib 请求），**所有请求**都会被串起来排队。`def` 会被丢到线程池，天然并行。
#   2026-10-17 改过 27 个，后来新加的又写回了 async（本轮修掉 6 个：health /
#   get_tab / name-overrides / hub 的三个）。守卫：`tests/test_api_async.py`。
#   ⚠ 写端点可以 async，但里面做阻塞 I/O 同样要 `run_in_threadpool`；
#   另注意 `GET /api/library` 是「读端点写索引」，已靠模块级 RLock 兜住（见 test_index_lock）。
@app.get("/api/library/health")
def library_health_scan():
    """A4：扫一遍库，**只读**，把问题列出来（带路径与判据）。"""
    lib = _library()
    return library_health.scan(lib)


@app.post("/api/library/health/clean")
async def library_health_clean(req: LibHealthCleanReq):
    """A4：把选中的问题项**移到备份目录**（不删除）。"""
    _running_guard("清理插件库")
    lib = _library()
    r = library_health.clean(lib, req.picks,
                             os.path.join(DATA_DIR, "backups"))
    return r



# ==================== 玩家模式：选项声明视图 ====================

@app.get("/api/player/options")
def player_options_view(path: str):
    """玩家模式：按「玩家选项声明」渲染一个配置文件（**只读**，同步 def）。

    声明 = 开发者维护的「母」：哪些键给玩家看、中文名、控件类型、
    是否折叠进「更多选项」（详见 configview/player_options.py 文件头）。
    声明按**配置文件名**匹配（用户目录 player-options/ 优先，内置兜底）。

    返回：
    - 命中声明：``{ok:true, source, title, target, groups:[...]}``，
      每个选项带 value/vtype/idx/present —— idx 供写值时复用现有
      ``/api/open + /api/tab/{id}/update + save`` 无损链路；
    - 未命中：``{ok:false, reason:"no_decl"}`` —— 前端走机翻兼容显示；
    - 声明存在但非法：400（开发者的声明坏了必须立刻看见，不静默）。
    """
    if not path or not os.path.isfile(path):
        raise HTTPException(404, f"文件不存在: {path}")
    decl, source, err = player_options.load_decl(
        os.path.basename(path), DATA_DIR)
    if err:
        raise HTTPException(400, err)
    if decl is None:
        return {"ok": False, "reason": "no_decl",
                "targets": player_options.list_targets(DATA_DIR)}
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        raise HTTPException(500, f"读取配置失败: {e}")
    # ★ 2026-11-21：箱子页列的上限要用**本机真实页数**（d2rloader.toml 的
    #   5+add_shared_tabs），不能写死 999 —— 共享仓库实际 1000 页，第 1000 页会被误拒。
    #   读不到总数时传 None，由声明/前端兜底（不假报越界）。
    try:
        _total, _src = stash_overview.shared_page_total(
            os.path.join(os.path.dirname(path), "d2rloader.toml"))
    except Exception:                      # noqa: BLE001  读不到就当未知
        _total = None
    view = player_options.build_view(text, decl,
                                    game_root=state.game_root(),
                                    data_dir=DATA_DIR, page_total=_total)
    view["source"] = source
    return view


def _scope_config_dir(scope):
    """作用范围 key → 该范围的 `config/` 目录（找不到就退回全局）。

    `Scope` 是 `__slots__` 的轻量对象（`config_dir` 只在 to_dict 里算），
    所以这里按 `path` 自己拼，别去读 `.config_dir`（会 AttributeError）。
    """
    game = state.game_root()
    if not game:
        raise HTTPException(400, "尚未配置游戏目录")
    sc = None
    try:
        sc = scope_mod.find_scope(game, scope or scope_mod.GLOBAL_KEY)
    except Exception:                    # noqa: BLE001  范围发现失败不该挡读取
        sc = None
    return os.path.join(sc.path, "config") if sc else os.path.join(
        game, scope_mod.SCOPE_DIRNAME, "config")


def _stash_write(path, new_text):
    """集中编辑的落盘口：白名单 → 游戏守卫 → **先备份** → 临时文件原子替换。

    备份目录按秒命名但**带唯一化后缀**（同一秒连点两次不共用），
    与模组部署那次踩到的坑同一个处理方式。
    """
    if not _cfg_write_allowed(path):
        raise HTTPException(403, "不允许写这个文件（只支持游戏/数据目录下的 .toml / .json）")
    if not os.path.isfile(path):
        raise HTTPException(404, "配置文件不存在：%s" % os.path.basename(path))
    if _game_on():
        raise HTTPException(409, "游戏正在运行，先关掉游戏再改配置")
    base = os.path.join(DATA_DIR, "backups", "stash-" + time.strftime("%Y%m%d-%H%M%S"))
    bdir, n = base, 2
    while os.path.exists(bdir):
        bdir = "%s-%d" % (base, n)
        n += 1
    try:
        os.makedirs(bdir, exist_ok=True)
        shutil.copy2(path, os.path.join(bdir, os.path.basename(path)))
    except OSError as e:
        raise HTTPException(500, "备份失败（为安全起见没有写入）：%s" % e)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(new_text)
        os.replace(tmp, path)
    except OSError as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise HTTPException(500, "写入失败：%s" % e)
    _stash_backup_prune()
    return bdir


# ==================== stash-* 备份：清理 + 恢复（2026-12-12） ====================
#
# `_stash_write` 每次保存都会在 backups/ 下留一个 `stash-<时间戳>/` 目录
# （里面是**改之前**的旧文件）。三周攒了 127 个 / 1.4 MB，且**没有任何清理
# 逻辑**，会无限涨。
#
# 查证还发现一个更根本的问题：备份**只有写没有读** —— 启动器里没有恢复
# 入口，改坏配置只能手工去文件管理器翻目录。备份写了三周，一次都没被用上。
# 所以这一步做了两件事：① 按玩家拍板的策略清理（保最近 20 份）；
# ② 补上「历史版本」端点，让备份真正可用。

#: 保留多少个 stash-* 备份目录（玩家 2026-12-12 拍板：20）
STASH_BACKUP_KEEP = 20


def _stash_backup_dirs():
    """按时间排序的 stash-* 备份目录（**新 → 旧**）。"""
    base = os.path.join(DATA_DIR, "backups")
    out = []
    try:
        names = os.listdir(base)
    except OSError:
        return out
    for n in names:
        if n.startswith("stash-") and os.path.isdir(os.path.join(base, n)):
            out.append(os.path.join(base, n))
    # 目录名就是时间戳（stash-YYYYmmdd-HHMMSS[-N]），按名字倒序 = 新的在前
    out.sort(key=lambda p: os.path.basename(p), reverse=True)
    return out


def _stash_backup_prune(keep=STASH_BACKUP_KEEP):
    """清掉超出保留数的旧备份。返回删除的目录数。

    只删 `stash-*` 且**只删目录里全是配置文件备份**的（防误删）：
    目录里若出现任何非备份形态的内容（比如玩家自己放的东西），这一轮跳过、
    下次再处理 —— 宁可慢一点清理，也不误删玩家的文件。
    """
    dirs = _stash_backup_dirs()
    removed = 0
    for d in dirs[keep:]:
        # 防误删：目录里的内容必须都是"备份形态"（配置文件，无子目录）
        try:
            entries = os.listdir(d)
        except OSError:
            continue
        if not entries:
            shutil.rmtree(d, ignore_errors=True)
            removed += 1
            continue
        bad = False
        for e in entries:
            if os.path.isdir(os.path.join(d, e)):
                bad = True
                break
            if not e.lower().endswith((".toml", ".json")):
                bad = True
                break
        if bad:
            continue
        shutil.rmtree(d, ignore_errors=True)
        removed += 1
    return removed


def _stash_backup_list():
    """历史版本列表（给前端选）。返回 [{dir, at, files:[{name,size,sha256}]}]。"""
    out = []
    for d in _stash_backup_dirs()[:STASH_BACKUP_KEEP]:
        try:
            entries = sorted(os.listdir(d))
        except OSError:
            continue
        files = []
        for e in entries:
            p = os.path.join(d, e)
            if not os.path.isfile(p):
                continue
            try:
                sha = fsutil.sha256_file(p)
                sz = os.path.getsize(p)
            except OSError:
                continue
            files.append({"name": e, "size": sz, "sha256": sha})
        if not files:
            continue
        # stash-20261122-205855(-2) → "2026-11-22 20:58:55"
        stamp = os.path.basename(d)[len("stash-"):]
        pretty = stamp.split("-")
        at = ("%s-%s-%s %s:%s:%s" % (pretty[0][:4], pretty[0][4:6],
                                     pretty[0][6:8], pretty[1][:2],
                                     pretty[1][2:4], pretty[1][4:6])) \
            if len(pretty) >= 2 else stamp
        out.append({"dir": os.path.basename(d), "at": at, "files": files})
    return out


def _stash_backup_restore(backup_dir, name=None):
    """把备份里的文件恢复回原位。

    `name` 给定只恢复那一个；None = 恢复该备份目录里的全部文件。
    返回 {restored: [...], skipped: [...]}。

    安全线：
    - 只恢复 `_cfg_write_allowed` 认可的路径（备份的文件名不能伪造白名单）
    - 恢复前**当前文件也先备份**（恢复本身也是一次"修改"，同样要有后悔药）
    - 目标不存在时不擅自创建路径（备份目录名不包含原始路径 —— 这是这个
      备份形态的已知限制：恢复要求"现在文件还在原地"，好在触发备份的
      写入口本来就要求文件存在）
    """
    base = os.path.join(DATA_DIR, "backups", os.path.basename(backup_dir))
    if not os.path.isdir(base):
        raise HTTPException(404, "备份不存在：%s" % os.path.basename(backup_dir))
    entries = [e for e in sorted(os.listdir(base))
               if os.path.isfile(os.path.join(base, e))]
    if name:
        if name not in entries:
            # ★ 不是 404：文件名对不上是**可预期的失败**（列表是几秒前拿的，
            #   其间备份可能被清理）—— 返回 skipped 让前端toast一句即可，
            #   不必当成异常路径。
            return {"restored": [],
                    "skipped": [{"name": name,
                                 "why": "备份里没有这个文件（可能已被清理）"}]}
        entries = [name]
    restored, skipped = [], []
    for e in entries:
        src = os.path.join(base, e)
        # 找原位：按文件名在允许写的配置目录里找
        target = _stash_find_target(e)
        if not target:
            skipped.append({"name": e, "why": "找不到它的原位（可能已删除）"})
            continue
        if not _cfg_write_allowed(target):
            skipped.append({"name": e, "why": "目标路径不允许写"})
            continue
        if _game_on():
            raise HTTPException(409, "游戏正在运行，先关掉游戏再恢复")
        try:
            with open(src, "r", encoding="utf-8") as f:
                text = f.read()
        except (OSError, UnicodeDecodeError) as ex:
            skipped.append({"name": e, "why": "备份读不出来：%s" % ex})
            continue
        try:
            _stash_write(target, text)      # ★ 恢复前把当前版也备份一份
        except HTTPException as ex:
            skipped.append({"name": e, "why": str(ex.detail)})
            continue
        restored.append(e)
    return {"restored": restored, "skipped": skipped}


def _stash_find_target(name):
    """按文件名在允许写的配置目录里找原位。

    目录形态与 `_scope_config_dir` 一致：`<game>/d2rloader/config/`
    （全局）+ 各 mod 的 `<game>/Mods/<mod>/d2rloader/config/`。
    第一版拼成了 `<game>/_loader_data/config` —— 那是我猜的形态，
    与真实作用范围目录对不上，恢复永远报「找不到原位」。
    """
    game = state.game_root() or ""
    bases = []
    if game:
        bases.append(os.path.join(game, scope_mod.SCOPE_DIRNAME, "config"))
        mods_dir = os.path.join(game, "Mods")
        if os.path.isdir(mods_dir):
            try:
                for m in sorted(os.listdir(mods_dir)):
                    mp = os.path.join(mods_dir, m, scope_mod.SCOPE_DIRNAME,
                                      "config")
                    if os.path.isdir(mp):
                        bases.append(mp)
            except OSError:
                pass
    for b in bases:
        p = os.path.join(b, name)
        if os.path.isfile(p):
            return p
    return None


class StashCategoryReq(BaseModel):
    scope: str = "global"
    op: str = "add"            # add | del
    key: str = ""              # add 用：分类 key（auto 的 key 语法，如 material:ore）
    start: int = 0
    end: int = 0
    index: int = -1            # del 用：条目下标


class StashExcludedReq(BaseModel):
    scope: str = "global"
    pages: list = []           # 1 基显示页；空 = 删掉这个键


class StashRuleReq(BaseModel):
    """整条规则的新增/删除（2026-11-21，规则矩阵补的「＋ 新增页段 / 删这一行」）。

    为什么单独一个端点而不是复用 `table-add`：两个插件的存储形态不一样，
    界面不该知道 auto 是 JSON 数组、bulk 是 `[[page_rules]]`。
      - auto：`categoryPages`（JSON 对象数组）→ `stash_edit` 的保真数组替换
      - bulk：`[[page_rules]]`（TOML 数组表）→ `player_options.append_row` /
        `delete_table_row`（自带「删完复验条数 -1」）
    """
    scope: str = "global"
    op: str = "add"            # add | del
    plugin: str = "bulk"       # auto | bulk
    key: str = ""              # add + auto 必填：分类 key（如 material:ore）
    start: int = 0
    end: int = 0
    index: int = -1            # del 用：条目下标（0 起）


@app.get("/api/player/stash-overview")
def player_stash_overview(scope: str = "global"):
    """玩家模式：四插件「仓库分页与存货」**只读体检**（2026-11-21）。

    为什么由启动器自己算（而不是读插件的 `deposit-check`）：
      - `deposit-check` 是**游戏内控制台命令**，启动器没有通道去调；
      - 插件的 `page-space` 只写日志，而且实测在本机打出 `pages=unknown`。

    这里把四份配置归一化到「共享仓库第 N 页」再比，**绝不写任何文件**：
    前端拿到的是"看到什么 + 冲突在哪 + 点哪去改"，写回仍走原文件的既有端点。

    `scope`：作用范围 key（默认 `global`）；找不到就退回 `<游戏目录>\\d2rloader\\config`。
    """
    cfg_dir = _scope_config_dir(scope)
    try:
        res = stash_overview.overview(
            cfg_dir, os.path.join(cfg_dir, "d2rloader.toml"))
    except OSError as e:
        raise HTTPException(500, "读取配置失败：%s" % e)
    # 规则矩阵里"加分类"要一份**全量分类词典**（auto 声明里的 109 条中文映射），
    # 不能只从当前 33 条里凑 —— 玩家要能加一个现在还没用到的分类。
    try:
        decl, _src, _err = player_options.load_decl(
            stash_overview.PLUGIN_FILES["auto"], DATA_DIR)
        labels = {}
        for g in (decl or {}).get("groups") or []:
            for o in g.get("options") or []:
                if o.get("key") == "categoryPages":
                    labels = o.get("value_labels") or {}
        # ★ 2026-11-21（用户要求）：品级变体（「咒符·套装」charm:set 这类
        #   类型:品级）不再进矩阵的分类池 —— 78 条全是噪音，玩家按大类收。
        #   只过滤**展示**：已配置的规则不受影响，配置页的完整词典也不动。
        _quality = {"set", "normal", "unique", "rare", "superior", "magic"}
        labels = {k: v for k, v in labels.items()
                  if ":" not in k or k.split(":", 1)[1] not in _quality}
        res["auto_categories"] = [{"key": k, "label": v}
                                  for k, v in sorted(labels.items(),
                                                     key=lambda kv: kv[1])]
    except Exception:                    # noqa: BLE001  词典拿不到就少个下拉，不挡体检
        res["auto_categories"] = []
    return res


@app.post("/api/player/stash/category")
def player_stash_category(req: StashCategoryReq):
    """规则矩阵里给 auto 的某个页段**加/删一个分类**（2026-11-21）。

    auto 的 `categoryPages` 是 JSON 对象数组，而现有 `table-add/table-del` 只认 TOML —— 
    所以这里用 `stash_edit` 的**整数组保真替换**（实测原样回写逐字节一致）。
    同页段挂多条是插件原生支持的用法（先命中者生效），因此"一页收多类"不需要改插件。
    """
    cfg_dir = _scope_config_dir(req.scope)
    path = os.path.join(cfg_dir, stash_overview.PLUGIN_FILES["auto"])
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        raise HTTPException(500, "读取失败：%s" % e)
    if req.op == "add":
        new_text, err = stash_edit.add_category(text, req.key, req.start, req.end)
    elif req.op == "del":
        new_text, err = stash_edit.del_category(text, req.index, req.start, req.end)
    else:
        raise HTTPException(400, "op 只能是 add 或 del")
    if err:
        raise HTTPException(400, err)
    if new_text == text:
        return {"ok": True, "changed": False}
    bdir = _stash_write(path, new_text)
    return {"ok": True, "changed": True, "backup": bdir}


@app.post("/api/player/stash/excluded-pages")
def player_stash_excluded(req: StashExcludedReq):
    """整组替换 auto 的**页级黑名单** `excludedPages`（1 基显示页，2026-11-21）。

    语义（插件 1.91.0 起）：这些页整页退出整理 —— 物品不动，页不被认领/驱逐/
    当目标/页内紧凑，吸额也不会往里搬。传空列表 = 删掉这个键（缺省即空）。
    """
    cfg_dir = _scope_config_dir(req.scope)
    path = os.path.join(cfg_dir, stash_overview.PLUGIN_FILES["auto"])
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        raise HTTPException(500, "读取失败：%s" % e)
    total, _src = stash_overview.shared_page_total(
        os.path.join(cfg_dir, "d2rloader.toml"))
    new_text, err = stash_edit.set_excluded_pages(text, req.pages, total=total)
    if err:
        raise HTTPException(400, err)
    if new_text == text:
        return {"ok": True, "changed": False}
    bdir = _stash_write(path, new_text)
    return {"ok": True, "changed": True, "backup": bdir}


def _bulk_add_rule(text, start, end):
    """给「一键存入」新增一条 `[[page_rules]]` → ``(new_text, error, new_index)``。

    与 ``player_options.append_row`` 的区别：那个是通用表格加行，不知道
    「页段该填多少」；这里补上**把页段改成界面指定的值**，并且复验两件事：

    1. 条数正好 +1（不能顺手多/少一条）；
    2. **新增这条的物品清单必须是空的** —— 万一 `blank` 没生效、把上一条的
       `codes` 复制过来了，那就是"玩家只想加个空页段，结果悄悄多收一批物品"，
       属于静默改行为，必须直接放弃写入。
    """
    import tomllib as _toml
    try:
        n_before = len(_toml.loads(text).get("page_rules") or [])
    except Exception as e:               # noqa: BLE001
        return None, "配置文件现在就读不出来（先修好它再加）：%s" % e, None
    new_text, err = player_options.append_row(
        text, "page_rules", blank=["codes", "patterns"], bump="page")
    if err:
        return None, err, None
    tok = player_options.page_token(start, end)
    new_text, err = player_options.set_table_cell(
        new_text, "page_rules", n_before, "page", tok, insert=True)
    if err:
        return None, err, None
    try:
        rows = _toml.loads(new_text).get("page_rules") or []
    except Exception as e:               # noqa: BLE001
        return None, "写出来的 TOML 读不回来，已放弃：%s" % e, None
    if len(rows) != n_before + 1:
        return None, "新增后条数不对（%d → %d），已放弃" % (n_before, len(rows)), None
    row = rows[n_before] or {}
    if row.get("codes") or row.get("patterns"):
        return None, ("新增这条把上一条的物品清单也复制过来了，已放弃"
                      "（否则会静默多收一批物品）"), None
    return new_text, None, n_before


@app.post("/api/player/stash/rule")
def player_stash_rule(req: StashRuleReq):
    """规则矩阵：**整条规则**的新增 / 删除（2026-11-21）。

    界面不该知道两个插件的存储形态不同（auto 是 JSON 数组、bulk 是 TOML 数组表），
    所以这里按 `plugin` 分派，对外只暴露「给哪个插件的哪个页段加/删一条」。

    删 auto 的那条仍要求**下标与页段都对得上**（文件被插件改过时宁可拒绝，
    也不删错一条）；删 bulk 的复用 `delete_table_row`（自带"删完条数 -1"复验）。
    """
    if req.plugin not in ("auto", "bulk"):
        raise HTTPException(400, "plugin 只能是 auto 或 bulk")
    if req.op not in ("add", "del"):
        raise HTTPException(400, "op 只能是 add 或 del")
    cfg_dir = _scope_config_dir(req.scope)
    path = os.path.join(cfg_dir, stash_overview.PLUGIN_FILES[req.plugin])
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        raise HTTPException(500, "读取失败：%s" % e)

    index = None
    if req.op == "add":
        if req.start <= 0 or req.end <= 0:
            raise HTTPException(400, "起止页都要填（页号 1 起算）")
        if req.start > req.end:
            req.start, req.end = req.end, req.start
        if req.plugin == "auto":
            if not (req.key or "").strip():
                raise HTTPException(400, "给自动整理加规则要选一个分类")
            new_text, err = stash_edit.add_category(
                text, req.key.strip(), req.start, req.end)
        else:
            new_text, err, index = _bulk_add_rule(text, req.start, req.end)
    else:
        if req.index < 0:
            raise HTTPException(400, "删除要给出条号")
        if req.plugin == "auto":
            new_text, err = stash_edit.del_category(
                text, req.index, req.start, req.end)
        else:
            new_text, err = player_options.delete_table_row(
                text, "page_rules", req.index)
    if err:
        raise HTTPException(400, err)
    if new_text == text:
        return {"ok": True, "changed": False, "index": index}
    bdir = _stash_write(path, new_text)
    return {"ok": True, "changed": True, "backup": bdir, "index": index}


@app.get("/api/player/stash-backups")
def player_stash_backups():
    """stash 配置的**历史版本**列表（T-清理 的消费端）。

    每次在仓库页保存配置，改之前的旧文件就存进 `backups/stash-<时间戳>/`。
    这个端点把它变成**可选的历史**：列出最近 20 份，前端给「恢复」按钮。
    """
    return {"ok": True, "keep": STASH_BACKUP_KEEP,
            "backups": _stash_backup_list()}


class StashRestoreReq(BaseModel):
    backup: str = ""           # stash-20261122-205855
    name: str = ""             # 只恢复这一个文件；空 = 恢复全部


@app.post("/api/player/stash-backups/restore")
def player_stash_backup_restore(req: StashRestoreReq):
    """把某个历史版本恢复回原位。

    安全线：恢复前当前文件**也会先备份**（恢复也是一次修改，同样要能撤销）；
    只恢复白名单认可的路径；游戏运行中拒绝。
    """
    if not (req.backup or "").strip():
        raise HTTPException(400, "缺少 backup（stash-时间戳 目录名）")
    try:
        got = _stash_backup_restore(req.backup, (req.name or "").strip() or None)
    except HTTPException:
        raise
    return {"ok": True, **got}


class ExportPackReq(BaseModel):
    """导出哪些内容。默认只带「必发」的三样（约 100 KB）。"""
    include: list = ["config", "decls", "modwall",
                     "overrides", "mods_src", "exe"]
    out_dir: str = ""          # 留空 = 数据目录\分享\配置包-<时间戳>


class ImportPackReq(BaseModel):
    path: str = ""             # 配置包目录
    dry_run: bool = True       # True 只预览，不写任何文件


# 包里各段 → 真实落点。注册在这里，导出和导入共用同一张表，
# 避免两边各写一套路径规则然后对不上。
#: 配置包里的「常用配置与收藏」文件名（数据目录根下，与 modwall.json 同级）。
#: 它没有对应的磁盘源文件 —— 内容是从 settings.json 现算的，导出/导入各走专门分支。
FAV_PACK_NAME = "favorites.json"

_PACK_PARTS = {
    "config":   ("d2rloader/config",   "game"),   # 全局插件配置
    "decls":    ("player-options",     "data"),   # 中文名与优化界面声明
    "modwall":  ("modwall.json",       "data"),   # 叠加账本
    "overrides": ("name_overrides.json", "data"),  # 插件中文名
    "mods_src": ("mods-src",           "data"),   # 从 mod 原件（暂存区）
    "plugins":  ("d2rloader/plugins",  "game"),   # ★ 已启用的全局插件（导出时按 MD5 去重收集）
    # ★ 2026-11-04（用户反馈）：侧栏「常用配置」书签 + 收藏的种子。
    #   它们存在 settings.json 里，而包里**故意不带** settings.json（本机绝对路径），
    #   于是配置全过去了、常用配置却是空的。这里导出一份可移植的
    #   favorites.json（书签路径转成相对路径），导入时按本机目录还原。
    "favorites": (FAV_PACK_NAME, "data"),
}


def _decl_plan(with_exe, data_dir=None):
    """「中文名与优化界面」该带哪些声明 → ``(files, info)``。

    中文声明分两层（见 ``configview/player_options.py`` 顶部的文档）：

    * 内置 ``configview/player_options_builtin/*.json`` —— **随 exe 打包**；
    * 用户 ``<数据目录>/player-options/*.json`` —— 同名整体覆盖内置。

    玩家的中文名基本都是内置那 10 份，数据目录里那份往往是空的，所以：

    * **带本体**：只带用户那层。内置的已经在本体里，再往对方数据目录塞一份
      反而会把它钉在旧文案上（用户声明优先级更高，以后升级程序界面还是老的）。
    * **不带本体**：带**生效全集**（内置 ∪ 用户）。否则对方用自己那份旧程序
      就没有中文名 —— 勾了这一项等于白勾。

    ``info``：user / builtin_total / builtin_added / backup / mode。
    """
    data_dir = data_dir or DATA_DIR
    udir = player_options.user_dir(data_dir)
    user, backup = [], 0
    if os.path.isdir(udir):
        for fn in sorted(os.listdir(udir)):
            full = os.path.join(udir, fn)
            if not os.path.isfile(full):
                continue
            if not fn.endswith(".json") or ".bak" in fn or fn.endswith(".tmp"):
                backup += 1          # 备份/半截文件：不算「声明」，但要说一声
                continue
            user.append((fn, full))

    builtin = []
    bdir = player_options.builtin_dir()
    if os.path.isdir(bdir):
        for fn in sorted(os.listdir(bdir)):
            full = os.path.join(bdir, fn)
            if (os.path.isfile(full) and fn.endswith(".json")
                    and ".bak" not in fn and not fn.endswith(".tmp")):
                builtin.append((fn, full))

    if with_exe:
        return user, {"user": len(user), "builtin_total": len(builtin),
                      "builtin_added": 0, "backup": backup, "mode": "user"}

    merged = {fn: full for fn, full in builtin}
    merged.update({fn: full for fn, full in user})     # 同名以用户为准
    ukeys = {fn for fn, _ in user}
    return sorted(merged.items()), {
        "user": len(user), "builtin_total": len(builtin),
        "builtin_added": sum(1 for fn in merged if fn not in ukeys),
        "backup": backup, "mode": "full"}


def _copy_decls(stage, rel, with_exe, data_dir=None):
    """把声明按 :func:`_decl_plan` 拷进暂存区 → ``(个数, 字节, info)``。"""
    files, info = _decl_plan(with_exe, data_dir)
    n_bytes = 0
    for fn, full in files:
        out = os.path.join(stage, rel, fn)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        shutil.copy2(full, out)
        n_bytes += os.path.getsize(out)
    return len(files), n_bytes, info


def _pack_src(part):
    """(源路径, 目标相对路径) —— 源按当前环境解析。"""
    rel, where = _PACK_PARTS[part]
    root = DATA_DIR
    if where == "game":
        g = state.game_root()
        if not g:
            return None, rel
        root = g
    return os.path.join(root, rel), rel


def _pack_rel(path, game):
    """绝对路径 → ``(相对路径, 根名)``；两个根都不在下面时返回 ``("", "")``。

    根名 ``game`` / ``data`` 会被写进包里，导入方按**自己的**对应目录还原 ——
    这样对方的游戏装在 D 盘也能对上，而不是照抄你的 H 盘路径。
    """
    if not path:
        return "", ""
    try:
        p = os.path.abspath(path)
    except (OSError, ValueError):
        return "", ""
    for root, name in ((game, "game"), (DATA_DIR, "data")):
        if not root:
            continue
        try:
            r = os.path.abspath(root)
            if os.path.commonpath([os.path.normcase(r), os.path.normcase(p)]) \
                    == os.path.normcase(r):
                return os.path.relpath(p, r).replace(os.sep, "/"), name
        except (OSError, ValueError):
            continue                     # 跨盘符等：commonpath 会抛，视为不在
    return "", ""


def _favorites_payload():
    """本机的「常用配置 + 收藏种子」→ 可跨机器携带的结构。"""
    game = state.game_root()
    qc, dropped = [], []
    for it in (state.settings.get("player_quick_configs") or []):
        if not isinstance(it, dict):
            continue
        p = (it.get("path") or "").strip()
        if not p:
            continue
        rel, root = _pack_rel(p, game)
        if not rel:
            dropped.append({"path": p,
                            "why": "不在游戏目录/启动器数据目录下，换台机器定位不到"})
            continue
        qc.append({"rel": rel, "root": root,
                   "label": it.get("label") or os.path.basename(p)})
    seeds = []
    for it in (state.settings.get("seed_favorites") or []):
        if not isinstance(it, dict) or not it.get("value"):
            continue
        seeds.append({"value": str(it.get("value")), "at": it.get("at") or ""})
    return {"version": 1, "quick_configs": qc, "seed_favorites": seeds,
            "dropped": dropped}


def _merge_favorites(pack_file):
    """把包里的 ``favorites.json`` 合并进本机设置。返回计数。

    规则（宁可少加，也不要加一条点开是空的）：
    * 路径按**本机**的游戏目录/数据目录重拼，绝不照抄对方的绝对路径；
    * 已经在列表里的书签跳过（按归一化路径去重），已有顺序不动，新的追加在后；
    * 目标文件不存在、扩展名不是 .toml/.json、路径不在白名单内的，一律跳过并计数；
    * 种子收藏按值去重，新的追加在后，最后截到 20 条（与界面上的上限一致）。
    """
    try:
        with open(pack_file, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        return {"ok": False, "error": "favorites.json 解析失败：%s" % e,
                "added": 0, "skipped": 0, "seeds_added": 0}
    if not isinstance(data, dict):
        return {"ok": False, "error": "favorites.json 结构不对",
                "added": 0, "skipped": 0, "seeds_added": 0}

    roots = {"game": state.game_root(), "data": DATA_DIR}
    allow = _reveal_roots()
    cur = [x for x in (state.settings.get("player_quick_configs") or [])
           if isinstance(x, dict)]
    have = {os.path.normcase(os.path.abspath(x.get("path") or ""))
            for x in cur if x.get("path")}
    added = skipped = 0
    for it in (data.get("quick_configs") or []):
        if not isinstance(it, dict):
            continue
        rel = (it.get("rel") or "").replace("/", os.sep)
        root = roots.get(it.get("root") or "game") or ""
        if not rel or not root:
            skipped += 1
            continue
        p = os.path.normpath(os.path.join(root, rel))
        k = os.path.normcase(os.path.abspath(p))
        if k in have:
            continue                      # 已经有了，不动它的位置
        if os.path.splitext(p)[1].lower() not in (".toml", ".json") \
                or not os.path.isfile(p) or not _in_whitelist(os.path.dirname(p), allow):
            skipped += 1
            continue
        have.add(k)
        cur.append({"path": p,
                    "label": (it.get("label") or os.path.basename(p))[:60]})
        added += 1
    state.settings["player_quick_configs"] = cur

    seeds = [x for x in (state.settings.get("seed_favorites") or [])
             if isinstance(x, dict) and x.get("value")]
    seen = {str(x["value"]) for x in seeds}
    s_added = 0
    for it in (data.get("seed_favorites") or []):
        if not isinstance(it, dict):
            continue
        v = str(it.get("value") or "").strip()
        if not v or v in seen:
            continue
        seen.add(v)
        seeds.append({"value": v, "at": it.get("at") or ""})
        s_added += 1
    state.settings["seed_favorites"] = seeds[:20]

    if added or s_added:
        state.save()
    return {"ok": True, "added": added, "skipped": skipped,
            "seeds_added": s_added}


def _iter_files(base):
    """遍历目录下所有文件（相对路径用 / 统一），单文件直接返回自己。"""
    if os.path.isfile(base):
        yield "", base
        return
    for dirpath, _dirs, files in os.walk(base):
        for fn in files:
            full = os.path.join(dirpath, fn)
            yield os.path.relpath(full, base).replace(os.sep, "/"), full


def _find_exe():
    """找到「程序本体」exe 的绝对路径（找不到返回 ""）。

    ★ 2026-11-01 用户报「勾了本体，包里却没有 exe」。根因是这里原来写的是
      `from configview.paths import app_dir` —— **paths 里根本没有这个函数**
      （只有 bundle_dir / exe_dir），ImportError 被外层 `except: pass` 吞掉，
      于是永远静默跳过。现在显式列候选路径，找不到就由调用方明说。
    """
    name = "D2RLoader管理器.exe"
    cands = []
    try:
        from configview.paths import bundle_dir, exe_dir
        cands += [os.path.join(exe_dir(), name),
                  os.path.join(bundle_dir(), name),
                  os.path.join(bundle_dir(), "dist", name)]
    except Exception:                      # noqa: BLE001
        pass
    cands.append(os.path.join(os.getcwd(), name))
    for c in cands:
        try:
            if c and os.path.isfile(c):
                return os.path.abspath(c)
        except OSError:
            continue
    return ""


# ==================== 玩家诊断包（2026-12-13） ====================
# 与 `export-pack`（配置包，双向）刻意分开：诊断包是**单向证据包**，
# 结构、脱敏规则、体积上限完全不同，混在一起任一侧调策略都会污染另一侧。
# 逻辑全在 `configview/diagnostics.py`（纯函数、可单测），这里只做路径拼装。

class DiagReq(BaseModel):
    """两个端点共用：勾选哪些分组 + 单文件保留尾部多少 KB。"""
    include: list = []          # 留空 = 全选
    tail_kb: int = 200


def _diag_paths():
    """(游戏目录, 主 mod 名, 存档目录, 数据目录) —— 脱敏要用前三个做替换源。"""
    game = state.game_root() or ""
    mod = ""
    saves = ""
    try:
        mod = plugin_manager.read_default_mod(_global_d2rloader_toml(game)) or ""
    except Exception:                       # noqa: BLE001
        mod = ""
    try:
        cands = _lf_mod_candidates(game) if game else []
        if cands:
            _shipped, lf_dir, _sel = _lf_paths(game, cands[0])
            # 存档目录 = 玩家过滤器目录的上两级（Saved Games\...\mods\<mod>）
            saves = os.path.dirname(os.path.dirname(lf_dir)) if lf_dir else ""
    except Exception:                       # noqa: BLE001
        saves = ""
    return game, mod, saves, DATA_DIR


@app.post("/api/player/diagnostics/scan")
def diagnostics_scan(req: Optional[DiagReq] = None):
    """只扫描，不打包：界面据此显示「将包含什么、多大」。"""
    game, mod, _saves, _data = _diag_paths()
    if not game or not os.path.isdir(game):
        return {"ok": False, "reason": "还没有配置游戏目录",
                "items": [], "totalBytes": 0, "skipped": []}
    kb = max(32, min(2048, int(getattr(req, "tail_kb", 200) or 200)))
    return diagnostics.scan(game, mod, tail_kb=kb)


@app.post("/api/player/diagnostics/export")
def diagnostics_export(req: Optional[DiagReq] = None):
    """生成诊断包 zip（<数据目录>\\诊断\\诊断包-<时间戳>.zip）。"""
    game, mod, saves, data = _diag_paths()
    if not game or not os.path.isdir(game):
        raise HTTPException(400, "还没有配置游戏目录，无法收集日志")
    kb = max(32, min(2048, int(getattr(req, "tail_kb", 200) or 200)))
    include = list(getattr(req, "include", None) or [])
    out_dir = os.path.join(data, "诊断")
    try:
        res = diagnostics.export(
            game, mod, out_dir, include=include, tail_kb=kb,
            app_version=_read_app_version() or "",
            save_dir=saves, data_dir=data)
    except OSError as e:
        raise HTTPException(500, "打包失败：%s" % e)
    return res


@app.post("/api/export-pack")
def export_pack(req: ExportPackReq):
    """把调好的配置打成一个文件夹：**本体 exe + 一个 zip + 说明.txt**。

    ★ 2026-11-01 用户要求「一个本体加一个压缩包，压缩包直接往启动器一丢
      自动识别并加载」。所以配置数据不再散成一堆文件夹，而是打成一个
      `配置包-<时间戳>.zip`（结构 = 数据目录），拖到启动器窗口或 exe 上即可导入。
    """
    if _game_on():
        raise HTTPException(409, "游戏正在运行，先关掉游戏再导出")
    want = [x for x in (req.include or []) if x in _PACK_PARTS]
    include_exe = "exe" in (req.include or [])
    if not want and not include_exe:
        raise HTTPException(400, "至少要勾一样内容")

    stamp = time.strftime("%Y%m%d-%H%M")
    dst = (req.out_dir or "").strip() or os.path.join(
        DATA_DIR, "分享", "配置包-" + stamp)
    dst = os.path.abspath(dst)
    if os.path.isdir(dst) and os.listdir(dst):
        raise HTTPException(400, "目标文件夹里已经有东西了，换一个空文件夹")
    os.makedirs(dst, exist_ok=True)

    # exe 先算出来：中文声明「要不要连内置那层一起带」取决于包里有没有本体
    # （源码态跑 run.py 时 _find_exe() 可能是空 → 也算「没带本体」）
    exe = _find_exe() if include_exe else ""

    stage = os.path.join(dst, "_stage")
    os.makedirs(stage, exist_ok=True)
    n_files = 0
    n_bytes = 0
    written = []
    notes = []                              # 没打进去的东西要说清楚，不能静默跳过
    try:
        for part in want:
            # ★ 2026-11-04：常用配置与收藏没有磁盘源文件（存在 settings.json 里），
            #   单独生成一份可移植的 favorites.json。
            if part == "favorites":
                fav = _favorites_payload()
                if not fav["quick_configs"] and not fav["seed_favorites"]:
                    notes.append("常用配置与收藏：你还没把插件配置放进常用、"
                                 "也没收藏过种子，没什么可带")
                    continue
                fav_path = os.path.join(stage, FAV_PACK_NAME)
                os.makedirs(stage, exist_ok=True)
                with open(fav_path, "w", encoding="utf-8") as f:
                    json.dump(fav, f, ensure_ascii=False, indent=1)
                n_bytes += os.path.getsize(fav_path)
                bits = []
                if fav["quick_configs"]:
                    bits.append("%d 条常用配置" % len(fav["quick_configs"]))
                if fav["seed_favorites"]:
                    bits.append("%d 个收藏种子" % len(fav["seed_favorites"]))
                written.append("常用配置与收藏（%s）" % " + ".join(bits))
                if fav["dropped"]:
                    notes.append("常用配置与收藏：%d 条不在游戏目录/数据目录下，"
                                 "换台机器定位不到，没带上" % len(fav["dropped"]))
                continue

            src, rel = _pack_src(part)

            # ★ 2026-11-03（用户看到「player-options：目录是空的，跳过了」）：
            #   decls 不能按「数据目录里那个文件夹有没有文件」来判 —— 中文名
            #   主体在**程序自带**的 10 份声明里，用户目录空着是常态，以前会
            #   掉进下面那条通用提示，看着像「你的中文名没打进去」。这里单独
            #   走 _copy_decls：带本体就只带自定义那层并把内置算进「包含内容」，
            #   不带本体就把生效全集（内置 ∪ 用户）一起带上。
            if part == "decls":
                n_part, nb, dinfo = _copy_decls(stage, rel, bool(exe))
                n_bytes += nb
                if dinfo["mode"] == "full":
                    written.append(
                        "中文名与优化界面（%d 份：程序自带 %d + 你自定义 %d）"
                        % (n_part, dinfo["builtin_added"], dinfo["user"]))
                else:
                    # 内置那层随 exe 一起进了包 → 这是「包含内容」，不是缺失
                    line = "中文名与优化界面：随「程序本体」携带"
                    if dinfo["builtin_total"]:
                        line += "（程序自带 %d 份）" % dinfo["builtin_total"]
                    if dinfo["user"]:
                        line += "；另带你自定义的 %d 份" % dinfo["user"]
                    written.append(line)
                if dinfo["backup"]:
                    notes.append("player-options：跳过了 %d 个备份文件"
                                 "（.bak / .tmp，不是生效的声明）" % dinfo["backup"])
                continue

            if part == "plugins":
                # ★ 2026-11-22（用户要求）：把**运行时已启用的全局插件**（DLL
                #   本体）打进包 —— 以前只带 config，对方拿到配置没有插件，
                #   插件根本不加载。收集规则：
                #   - 只收**全局**范围（d2rloader/plugins）**已启用**（.dll）的；
                #     禁用态（无扩展名 MZ 文件）是用户故意关的，不收集；
                #   - **按 MD5 去重**：同一份 DLL 常以两个名字各存一份
                #     （plugin_manager 注释里的实测：不同文件名 MD5 相同），
                #     只收先出现的一份（名字按字母序更稳），重复的记进 notes；
                #   - **同名不同内容 = 不同插件**，照常都收（不能按名字误去重）。
                g = state.game_root()
                if not g:
                    notes.append("已启用插件：还没设置游戏目录，跳过")
                    continue
                pm_dir = os.path.join(g, "d2rloader", "plugins")
                if not os.path.isdir(pm_dir):
                    notes.append("已启用插件：全局 plugins 目录不存在，跳过")
                    continue
                os.makedirs(os.path.join(stage, "d2rloader", "plugins"),
                            exist_ok=True)
                seen_md5, kept, dup = set(), 0, []
                for fn in sorted(os.listdir(pm_dir), key=lambda s: s.lower()):
                    fp = os.path.join(pm_dir, fn)
                    if not os.path.isfile(fp) or not fn.lower().endswith(".dll"):
                        continue        # 禁用态/资源文件不收
                    try:
                        digest = fsutil.sha256_file(fp)[:16]
                    except OSError:
                        notes.append("已启用插件：%s 读取失败（可能被占用），跳过" % fn)
                        continue
                    if digest in seen_md5:
                        dup.append(fn)
                        continue        # 同一份 DLL 的另一个名字，去重
                    seen_md5.add(digest)
                    out = os.path.join(stage, "d2rloader", "plugins", fn)
                    shutil.copy2(fp, out)
                    n_bytes += os.path.getsize(out)
                    kept += 1
                n_part = kept
                if kept:
                    line = "已启用的全局插件（%d 个）" % kept
                    if dup:
                        line += "；去重掉 %d 个同内容副本（%s）" % (
                            len(dup), "、".join(dup[:3]) +
                            ("…" if len(dup) > 3 else ""))
                    written.append(line)
                else:
                    notes.append("已启用插件：全局范围没有已启用的 DLL，跳过")
                continue

            if part == "modwall":
                # ★ 2026-11-22（用户要求：导入按部署状态同步从 mod）：导出
                #   **净版账本** —— 只带 from 的 name/enabled/order（部署意图），
                #   **不带**：绝对路径（换机器必然失效）、files 部署记录
                #   （接收者自己部署生成）、main/last_deploy（本机状态）。
                #   接收者导入时会先取消自己的已部署项，再按这份清单重建
                #   从 mod（path 用接收者自己的 mods-src），最后只部署包里
                #   标记已部署的项。
                if not src or not os.path.exists(src):
                    notes.append("叠加账本：本机还没有任何从 mod，跳过")
                    continue
                import json as _json, io as _io_mod
                try:
                    _st = _json.load(_io_mod.open(src, encoding="utf-8"))
                except Exception:
                    notes.append("叠加账本：本机账本读取失败，跳过")
                    continue
                _clean = {"schema": 1, "kind": "share",
                          "from": [{"name": x.get("name", ""),
                                    "enabled": bool(x.get("enabled")),
                                    "order": int(x.get("order", 0) or 0)}
                                   for x in (_st.get("from") or [])
                                   if x.get("name")]}
                out = os.path.join(stage, rel.replace("/", os.sep))
                os.makedirs(os.path.dirname(out), exist_ok=True)
                _io_mod.open(out, "w", encoding="utf-8").write(
                    _json.dumps(_clean, ensure_ascii=False, indent=1))
                n_part = 1
                n_bytes += os.path.getsize(out)
                _dep = sum(1 for x in _clean["from"] if x["enabled"])
                written.append("叠加账本（%d 个从 mod，其中 %d 个标记已部署）"
                               % (len(_clean["from"]), _dep))
                continue

            if not src or not os.path.exists(src):
                # 以前这里默默 `continue`，勾了某个部件却一个文件都没有，
                # 界面上只看到「已生成」，没人知道少了什么。
                notes.append("%s：%s 不存在，跳过了" % (part, rel))
                continue
            n_part = 0
            for sub, full in _iter_files(src):
                # 跳过备份/临时文件，别把 .bak 一起发出去
                if ".bak" in os.path.basename(full) or full.endswith(".tmp"):
                    continue
                out = os.path.join(stage, ((rel + "/" + sub) if sub else rel)
                                   .replace("/", os.sep))
                os.makedirs(os.path.dirname(out), exist_ok=True)
                shutil.copy2(full, out)
                n_part += 1
                n_bytes += os.path.getsize(out)
            if n_part:
                written.append("%s（%d 个文件）" % (rel, n_part))
            else:
                notes.append("%s：目录里没有可打包的文件（只有备份/临时文件？），"
                             "跳过了" % rel)

        zip_name = "配置包-%s.zip" % stamp
        zip_path = os.path.join(dst, zip_name)
        # mods-src 可能有几个 GB：太大的包别压缩，省得导出一等等半天
        comp = zipfile.ZIP_STORED if n_bytes > 300 * 1024 * 1024 \
            else zipfile.ZIP_DEFLATED
        with zipfile.ZipFile(zip_path, "w", comp, compresslevel=6) as z:
            for sub, full in _iter_files(stage):
                arc = sub.replace(os.sep, "/")
                z.write(full, arc)
        n_files = len(written)
        zip_size = os.path.getsize(zip_path)
    finally:
        shutil.rmtree(stage, ignore_errors=True)

    if include_exe:
        if exe:
            base = os.path.basename(exe)
            shutil.copy2(exe, os.path.join(dst, base))
            written.append("%s（%d MB）" % (base, max(1, os.path.getsize(exe) // (1024 * 1024))))
        else:
            notes.append("程序本体：没找到 D2RLoader管理器.exe —— "
                         "用源码跑的（python run.py）导不出本体，"
                         "请用打包后的 exe 导出，或手动把 dist 里那个 exe 放进去")

    # 一页纸说明：对方照着做就行，不用你解释
    readme = (
        "D2R 启动器 · 配置包\n"
        "====================\n\n"
        "怎么用（已经装过启动器的人）：\n"
        "1. 完全退出 D2R 和启动器；\n"
        "2. 把「%s」直接拖到启动器窗口里（或拖到 exe 图标上），\n"
        "   程序会自动识别并问你一句，点「导入」即可；\n"
        "   也可以在「配置」页「导入配置包」里选它。\n\n"
        "怎么用（对方还没有启动器）：\n"
        "1. 先运行本文件夹里的「D2RLoader管理器.exe」（没有的话让对方自己下载）；\n"
        "2. 再把「%s」拖进启动器窗口。\n\n"
        "这个包里**没有** settings.json（那里面是本机的绝对路径），\n"
        "所以你的游戏目录不会被改掉，第一次启动会自动认。\n"
        "（侧栏「常用配置」和收藏的种子单独放在 %s 里，导入时会按你本机的\n"
        " 目录重新定位，不会写进你的其他设置。）\n\n"
        "包含内容：\n"
    ) % (zip_name, zip_name, FAV_PACK_NAME)
    for w in written:
        readme += "  - " + w + "\n"
    if any(x.startswith("中文名与优化界面（") for x in written):
        readme += ("\n关于中文名：这些声明会写进你的 player-options 目录，\n"
                   "优先级高于程序自带的版本；以后升级启动器发现界面文案没更新，\n"
                   "删掉该目录下对应文件即可回到程序自带版本。\n")
    if notes:
        readme += "\n没放进去的：\n"
        for w in notes:
            readme += "  - " + w + "\n"
    with open(os.path.join(dst, "说明.txt"), "w", encoding="utf-8") as f:
        f.write(readme)

    return {"ok": True, "path": dst, "files": n_files, "bytes": zip_size,
            "zip": zip_path, "zip_name": zip_name,
            "parts": written, "notes": notes}


def _pack_scan(src):
    """配置包目录 → [(相对路径, 真实目标, 动作)]。只读，不写任何东西。"""
    if not os.path.isdir(src):
        raise HTTPException(400, "配置包文件夹不存在：%s" % src)
    actions = []
    for sub, full in _iter_files(src):
        if not sub:
            continue                     # 顶层的「说明.txt」不用导
        # ★ 2026-11-22（用户要求评估副作用）：**叠加账本一律不落地**。
        #   modwall.json 记的是导出者机器上的部署状态：main 主 mod 名、
        #   from 从 mod 清单（指向导出者的 Mods 路径）、files 部署账本
        #   （哪些主 mod 文件被替换过、原件备份在哪）。导入方拿到的是一份
        #   指向不存在文件的假账本 —— 界面会显示"已叠加 N 个文件"的假状态，
        #   还原动作会试图从不存在的备份恢复，部署会把不存在的从 mod 往
        #   主 mod 叠。**从 mod 的修改文件本身不在包里**（它们在使用目录，
        #   不在 config/），所以这份账本对共享没有任何正向价值。
        #   接收者要复刻叠加，应在自己的模组页重新勾选从 mod 并部署。
        if sub == "modwall.json":
            # ★ 2026-11-22：受控同步 —— 不是原样覆盖账本（那会带进导出者的
            #   绝对路径假条目），而是：先取消本机全部已部署 → 按包内清单
            #   重建从 mod（path 用接收者自己的 mods-src）→ 只重新部署包里
            #   标记已部署的项。真正执行在 _pack_apply（要在 mods-src 原件
            #   落地之后跑）。
            actions.append({"rel": sub, "dst": "", "action": "sync_modwall",
                            "summary": "同步从 mod：取消本机已部署 → 按包内清单"
                                       "重建 → 部署包内标记的项"})
            continue
        if sub == FAV_PACK_NAME:
            # 不是「覆盖某个文件」，而是并进本机设置（见 _merge_favorites）。
            # dst 指 settings.json：合并前会把它整份备份，导错了能退回去。
            actions.append({"rel": sub, "dst": SETTINGS_PATH, "action": "merge",
                            "kind": "favorites",
                            "summary": "合并常用配置与收藏"})
            continue
        head = sub.split("/")[0]
        if head == "d2rloader":
            g = state.game_root()
            if not g:
                raise HTTPException(400, "还没设置游戏目录，导入前先设置一下")
            dst = os.path.join(g, sub.replace("/", os.sep))
            # ★ 2026-11-22（用户要求：导入/加载阶段按唯一标识去重）：包里的
            #   **插件 DLL** 与目标目录里的文件按 **SHA256**（内容指纹）比对：
            #   - 同一插件"全局已加载 + 包里显式带" → 内容相同 → **跳过**，
            #     避免重复落盘/重复注册/重复执行；
            #   - **同名不同内容 = 不同插件（或新版本）** → 覆盖（预览里
            #     显示 overwrite，不会按名字误去重）；
            #   - 指纹读不出来（文件被占用等）→ 保守跳过并提示。
            if sub.startswith("d2rloader/plugins/") and sub.lower().endswith(".dll"):
                if os.path.isfile(dst):
                    try:
                        same = (fsutil.sha256_file(dst) ==
                                fsutil.sha256_file(os.path.join(src, sub.replace("/", os.sep))))
                    except OSError:
                        actions.append({"rel": sub, "dst": dst, "action": "skip",
                                        "summary": "插件指纹读不出来（可能被占用），保守跳过"})
                        continue
                    if same:
                        actions.append({"rel": sub, "dst": dst, "action": "skip",
                                        "summary": "插件与已加载的同一插件内容相同，跳过（避免重复注册）"})
                        continue
        else:
            dst = os.path.join(DATA_DIR, sub.replace("/", os.sep))
        if os.path.exists(dst):
            same = False
            try:
                with open(full, "rb") as f1, open(dst, "rb") as f2:
                    same = f1.read() == f2.read()
            except OSError:
                same = False
            actions.append({"rel": sub, "dst": dst,
                            "action": "skip" if same else "overwrite"})
        else:
            actions.append({"rel": sub, "dst": dst, "action": "create"})
    return actions


def _sync_modwall_from_pack(pack_modwall_path):
    """★ 2026-11-22（用户要求）：按包内净版账本受控同步从 mod。

    流程（结果可预测，不产生假条目）：
      1. **取消本机全部已部署项**：本机 from 里 enabled=True 的全部关闭，
         再执行一次部署（plan 会把之前部署的文件还原/删除，账本同步更新）；
      2. **按包内清单重建从 mod**：包里有的名字 → path 重写为**本机**
         mods-src/<名字>（原件来自包内 mods-src，不存在则跳过并计数），
         enabled/order 按包内；本机**独有**的从 mod 保留但保持未部署；
      3. **只重新部署包里标记已部署的项**：再执行一次部署（只含包内
         enabled=True 且原件存在的从 mod）。
    返回 {"ok", "undeployed", "rebuilt", "deployed", "skipped_no_src", ...}。
    """
    import json as _json, io as _io_mod
    out = {"ok": False, "undeployed": 0, "rebuilt": 0, "deployed": 0,
           "skipped_no_src": 0, "error": ""}
    try:
        want = _json.load(_io_mod.open(pack_modwall_path, encoding="utf-8"))
    except Exception as e:
        out["error"] = "包内叠加账本读取失败：%s" % e
        return out
    if (want or {}).get("kind") != "share":
        out["error"] = "包内叠加账本不是可移植格式（旧版整份账本），已跳过"
        return out
    game_dir = state.game_root()
    if not game_dir:
        out["error"] = "还没设置游戏目录，无法同步从 mod"
        return out
    st = modwall.load_state(DATA_DIR)

    # ---- 1. 取消本机全部已部署项（关开关 + 部署一次 = 还原/删除）----
    for f in st.get("from") or []:
        if f.get("enabled"):
            f["enabled"] = False
            out["undeployed"] += 1
    modwall.save_state(DATA_DIR, st)
    if out["undeployed"]:
        modwall.deploy(DATA_DIR, game_dir)

    # ---- 2. 按包内清单重建（path 用本机 mods-src）----
    my_src = os.path.join(DATA_DIR, "mods-src")
    by_name = {x.get("name"): x for x in st.get("from") or []}
    rebuilt, keep, seen = 0, [], set()
    for w in sorted(want.get("from") or [], key=lambda x: x.get("order", 0)):
        nm = w.get("name") or ""
        if not nm or nm in seen:
            continue
        seen.add(nm)
        src_dir = os.path.join(my_src, nm)
        has_src = os.path.isdir(src_dir) and os.listdir(src_dir)
        rec = by_name.get(nm)
        if rec is None:
            if not has_src:
                out["skipped_no_src"] += 1
                continue
            modwall.add_from(st, src_dir, name=nm)
            rec = [x for x in st["from"] if x.get("name") == nm][0]
        else:
            rec["path"] = src_dir          # path 统一改写为本机 mods-src
        rec["enabled"] = bool(w.get("enabled")) and bool(has_src)
        if not has_src:
            out["skipped_no_src"] += 1
        rec["order"] = int(w.get("order", 0) or 0)
        rebuilt += 1
        keep.append(nm)
    # 本机独有：保留条目但保持未部署（不破坏用户自己的登记）
    for x in st.get("from") or []:
        if x.get("name") not in keep:
            x["enabled"] = False
    modwall.save_state(DATA_DIR, st)

    # ---- 3. 只部署包内标记已部署的项 ----
    rep = modwall.deploy(DATA_DIR, game_dir)
    out["deployed"] = sum(1 for x in st.get("from") or [] if x.get("enabled"))
    out["deploy_report"] = {"counts": rep.get("counts"),
                            "warnings": (rep.get("warnings") or [])[:6],
                            "error": rep.get("error")}
    out["ok"] = not out["error"]
    return out


def _pack_apply(src, actions):
    """按扫描结果真的写盘。

    ★ 2026-11-22（用户要求）：
    - **不再自动备份**到 backups/import-*：导入有预览确认、内容相同的文件
      自动跳过，每次导入都生成一份整份备份只会堆废文件（用户实测：反复
      导入几次就攒出一堆 import-* 目录，UI 里也没法恢复/删除它们）；
    - `sync_modwall` **最后执行**（在 mods-src 原件落地之后）：
      先取消本机全部已部署 → 按包内净版清单重建从 mod（path 用本机
      mods-src）→ 只重新部署包里标记已部署的项。
    """
    if _game_on():
        raise HTTPException(409, "游戏正在运行，先关掉游戏再导入")
    done = {"overwrite": 0, "create": 0, "skip": 0, "merge": 0,
            "sync_modwall": 0, "skip_modwall": 0}
    bak = ""
    for a in actions:
        if a["action"] == "sync_modwall":
            continue                    # 收尾统一执行（见函数末尾）
        if a["action"] == "skip":
            done["skip"] += 1
            continue
        if a["action"] == "merge":
            # 合并「常用配置与收藏」：只增不改，合并失败原 settings 不受影响
            r = _merge_favorites(os.path.join(src, a["rel"].replace("/", os.sep)))
            done["merge"] += 1
            if r.get("ok"):
                done["fav_quick"] = done.get("fav_quick", 0) + r["added"]
                done["fav_seeds"] = done.get("fav_seeds", 0) + r["seeds_added"]
                done["fav_skipped"] = done.get("fav_skipped", 0) + r["skipped"]
            else:
                done.setdefault("errors", []).append(r.get("error") or "合并失败")
            continue
        os.makedirs(os.path.dirname(a["dst"]), exist_ok=True)
        shutil.copy2(os.path.join(src, a["rel"].replace("/", os.sep)), a["dst"])
        done[a["action"]] += 1
    # ---- 收尾：受控同步从 mod（mods-src 原件已落地，可以部署了）----
    _syncs = [a for a in actions if a["action"] == "sync_modwall"]
    for a in _syncs:
        r = _sync_modwall_from_pack(os.path.join(src, a["rel"].replace("/", os.sep)))
        done["sync_modwall"] += 1
        for k in ("undeployed", "rebuilt", "deployed", "skipped_no_src"):
            if r.get(k):
                done["sync_" + k] = r[k]
        if r.get("error"):
            done.setdefault("errors", []).append(r["error"])
    return {"ok": True, "dry_run": False, "counts": done,
            "sync_report": r if _syncs else None}


@app.post("/api/import-pack")
def import_pack(req: ImportPackReq):
    """读取配置包：先预览（覆盖/新增/跳过），确认后再真的写；写前先备份。"""
    src = os.path.abspath((req.path or "").strip())
    if not os.path.isdir(src):
        raise HTTPException(400, "配置包文件夹不存在：%s" % req.path)
    if not any(os.listdir(src)):
        raise HTTPException(400, "这个文件夹是空的")
    actions = _pack_scan(src)
    if req.dry_run:
        counts = {"overwrite": 0, "create": 0, "skip": 0, "merge": 0, "sync_modwall": 0}
        for a in actions:
            counts[a["action"]] = counts.get(a["action"], 0) + 1
        return {"ok": True, "dry_run": True, "counts": counts,
                "items": actions[:200], "total": len(actions),
                "backup_hint": ""}   # ★ 2026-11-22：导入不再自动备份
    return _pack_apply(src, actions)


# ---------------------------------------------------------------- zip 配置包
def _safe_extract(zip_path, dst):
    """解压到 dst，挡掉「../」这类越界成员（zip slip）。"""
    os.makedirs(dst, exist_ok=True)
    root = os.path.abspath(dst)
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or ".." in name.split("/"):
                continue
            out = os.path.abspath(os.path.join(root, name))
            if not out.startswith(root + os.sep) and out != root:
                continue
            if info.is_dir():
                os.makedirs(out, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with z.open(info) as fsrc, open(out, "wb") as fdst:
                shutil.copyfileobj(fsrc, fdst)
    return root


def _pack_root(extracted):
    """zip 里可能套了一层文件夹 → 找到真正放着 d2rloader/ 或 说明.txt 的那层。"""
    entries = [e for e in os.listdir(extracted) if not e.startswith(".")]
    if len(entries) == 1 and os.path.isdir(os.path.join(extracted, entries[0])):
        inner = os.path.join(extracted, entries[0])
        if any(os.path.exists(os.path.join(inner, n))
               for n in ("d2rloader", "说明.txt", "modwall.json",
                         "name_overrides.json", "player-options", "mods-src")):
            return inner
    return extracted


def pack_zip_to_dir(zip_path):
    """zip → 临时解包目录。返回 ``(包根, 错误, 临时根)``。

    ★ 清理必须用**返回的临时根**，不能用 `dirname(包根)` 反推 —— 包里有顶层
      文件夹时 包根 = 临时根/子目录，dirname 才是临时根；没有顶层文件夹时
      包根 == 临时根，`dirname(包根)` 就是 **%TEMP% 本身**。第一版就是这么写的，
      收尾时去删整个 Temp 目录（被 safe-delete 拦下才没出事）。
    """
    tmp = tempfile.mkdtemp(prefix="d2rpack_")
    try:
        _safe_extract(zip_path, tmp)
    except (zipfile.BadZipFile, OSError) as e:
        shutil.rmtree(tmp, ignore_errors=True)
        return None, "这个 zip 解不开：%s" % e, ""
    root = _pack_root(tmp)
    if not any(os.listdir(root)):
        shutil.rmtree(tmp, ignore_errors=True)
        return None, "zip 里是空的", ""
    return root, None, tmp


def _remember_pack_tmp(path):
    """记住这次上传的解包目录，下次上传时把旧的清掉（别在 %TEMP% 里堆）。"""
    try:
        olds = getattr(state, "_pack_tmp", []) or []
        olds.append(path)
        while len(olds) > 2:
            shutil.rmtree(olds.pop(0), ignore_errors=True)
        state._pack_tmp = olds
    except Exception:                      # noqa: BLE001
        pass


@app.post("/api/import-pack/upload")
async def import_pack_upload(file: UploadFile = File(...)):
    """把拖进来的 zip 存成临时文件 → 解包 → 返回预览（**不写任何真实配置**）。

    异步 def：读上传体是 IO，不能占着同步线程（与项目既有 async 纪律一致）。
    """
    name = (file.filename or "pack.zip").lower()
    if not name.endswith(".zip"):
        raise HTTPException(400, "只认 .zip 配置包（拖动整个文件夹不行，先压成 zip）")
    tmp_zip = os.path.join(tempfile.mkdtemp(prefix="d2rzip_"), "pack.zip")
    try:
        with open(tmp_zip, "wb") as f:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                f.write(chunk)
        root, err, keep = pack_zip_to_dir(tmp_zip)
        if err:
            raise HTTPException(400, err)
        _remember_pack_tmp(keep)
        actions = _pack_scan(root)
        counts = {"overwrite": 0, "create": 0, "skip": 0, "merge": 0, "sync_modwall": 0}
        for a in actions:
            counts[a["action"]] = counts.get(a["action"], 0) + 1
        return {"ok": True, "dry_run": True, "counts": counts,
                "items": actions[:200], "total": len(actions),
                "extract_dir": root, "zip_name": file.filename,
                "backup_hint": ""}   # ★ 2026-11-22：导入不再自动备份
    finally:
        try:
            os.remove(tmp_zip)
        except OSError:
            pass
        shutil.rmtree(os.path.dirname(tmp_zip), ignore_errors=True)


def import_pack_from_zip(zip_path, dry_run=False):
    """给「把 zip 拖到 exe 上」用的：解包 → 扫描 →（直接）应用。

    返回 ``{ok, counts, backup_dir, total, error}``；失败不抛，交给调用方提示。
    """
    root, err, tmp = pack_zip_to_dir(zip_path)
    if err:
        return {"ok": False, "error": err}
    try:
        actions = _pack_scan(root)
        counts = {"overwrite": 0, "create": 0, "skip": 0, "merge": 0, "sync_modwall": 0}
        for a in actions:
            counts[a["action"]] = counts.get(a["action"], 0) + 1
        if dry_run:
            return {"ok": True, "dry_run": True, "counts": counts,
                    "total": len(actions)}
        res = _pack_apply(root, actions)
        res["total"] = len(actions)
        return res
    except HTTPException as e:
        return {"ok": False, "error": str(e.detail)}
    finally:
        # 只删自己建的临时根（见 pack_zip_to_dir 的注释：别用 dirname 反推）
        shutil.rmtree(tmp, ignore_errors=True)


@app.get("/api/pack/flash")
def pack_flash():
    """启动时自动导入的结果（拖到 exe 上那种），页面加载时取一次并清掉。"""
    msg = getattr(state, "_pack_flash", None)
    state._pack_flash = None
    return {"ok": True, "flash": msg or {}}


class TableRowAddReq(BaseModel):
    path: str            # 目标配置文件绝对路径
    table: str           # 表名（如 page_rules）


class TableRowDelReq(BaseModel):
    path: str
    table: str
    index: int           # 第几条（0 起，与表格里的显示顺序一致）


def _cfg_write_allowed(path):
    """写配置的白名单：只允许**游戏目录或数据目录下**的 .toml / .json。

    写操作比读操作危险得多（一次写坏就是玩家的配置没了），所以这里
    不只看扩展名，还要求落在已知根目录内 —— 防止任何拼接出来的路径
    把文件写到别处去。

    ★ 2026-11-01：加 `.json`。`categoryPages`（自动整理背包）这类 JSON
      对象数组现在也有表格界面层，写入走 `jsonconf` 的区间替换（注释、
      缩进、键序一律不动），与编辑器里的 JSON 写入是同一条链路。
    """
    p = os.path.abspath(path or "")
    if not p.lower().endswith((".toml", ".json")):
        return False
    roots = [DATA_DIR]
    try:
        g = state.game_root()
    except Exception:                        # noqa: BLE001
        g = None
    if g:
        roots.append(g)
    for r in roots:
        if not r:
            continue
        r = os.path.abspath(r)
        try:
            if os.path.commonpath([p, r]) == r:
                return True
        except ValueError:                   # 不同盘符
            continue
    return False


@app.post("/api/player/options/table-add")
def player_options_table_add(req: TableRowAddReq):
    """给 `[[表名]]` 这类数组表**加一条**（复制上一条的字段，保证格式合法）。

    用途：插件以后新增「分类 → 箱子」规则时，玩家在界面上点一下就能加，
    不用手工抠 toml。插入是纯文本级局部插入，不改任何已有行。
    """
    if not _cfg_write_allowed(req.path):
        raise HTTPException(403, "不允许写这个文件（只支持游戏/数据目录下的 .toml / .json）")
    if not os.path.isfile(req.path):
        raise HTTPException(404, "配置文件不存在")
    if _game_on():
        raise HTTPException(409, "游戏正在运行，先关掉游戏再改配置")
    try:
        with open(req.path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        raise HTTPException(500, "读取失败：%s" % e)
    # 先按数组表 [[name]] 试，再按编号子表 [name.N] 试（buttons.9 这种）
    # 列的「新增时清空/页号顺延」口径来自声明（玩家不会把上一页的物品也复制过来）
    blank, bump = [], ""
    try:
        decl, _src, _err = player_options.load_decl(
            os.path.basename(req.path), DATA_DIR)
        blank, bump = player_options.table_hints(decl, req.table)
    except Exception:                        # noqa: BLE001  声明坏了不该挡住新增
        pass
    new_text, err = player_options.append_row(text, req.table,
                                              blank=blank, bump=bump)
    if err:
        raise HTTPException(400, err)
    tmp = req.path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(new_text)
        os.replace(tmp, req.path)
    except OSError as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise HTTPException(500, "写入失败：%s" % e)
    # 文件已经变了：开着的 tab 必须跟着重读，否则界面按旧行号改 → 行索引越界
    state.reload_tabs_for(req.path)
    return {"ok": True, "table": req.table}


@app.post("/api/player/options/table-del")
def player_options_table_del(req: TableRowDelReq):
    """删掉 `[[表名]]` 里的第 N 条（和「新增一条」配套）。

    删除比新增危险（删错就是玩家自己写的规则没了），所以：
    - 白名单同新增（只许游戏/数据目录下的 .toml）
    - 删完**复验条数正好 -1**，不符就放弃写入
    - 顺手把这条规则头顶的说明注释一起带走（否则留下孤儿注释）
    """
    if not _cfg_write_allowed(req.path):
        raise HTTPException(403, "不允许写这个文件（只支持游戏/数据目录下的 .toml / .json）")
    if not os.path.isfile(req.path):
        raise HTTPException(404, "配置文件不存在")
    if _game_on():
        raise HTTPException(409, "游戏正在运行，先关掉游戏再改配置")
    try:
        with open(req.path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        raise HTTPException(500, "读取失败：%s" % e)
    new_text, err = player_options.delete_table_row(text, req.table, req.index)
    if err:
        raise HTTPException(400, err)
    tmp = req.path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline=chr(10)) as f:
            f.write(new_text)
        os.replace(tmp, req.path)
    except OSError as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise HTTPException(500, "写入失败：%s" % e)
    return {"ok": True, "table": req.table, "index": req.index}


class TableCellReq(BaseModel):
    """改规则表里的一格。**结构化输入**：页号区间 / 标签 id，不收裸 token。"""
    path: str
    table: str
    index: int
    column: str
    value: dict          # page_range: {start,end}；item_tags: {tags:[],extra:[]}


def _table_cell_token(col, cur, want, game_root):
    """列类型 + 旧值 + 界面给的结构化值 → TOML token（唯一的构造入口）。

    界面永远不产生 token，只产生「第几页」「选了哪些标签」。这样玩家
    最坏也只能写出**合法**的 TOML —— 而不是 `page = ""5133-515""`。
    返回 ``(token, error)``。
    """
    from configview import item_tags
    ct = col.get("type") or "text"
    if ct == "page_range":
        try:
            start = int(want.get("start"))
            end = int(want.get("end", start))
        except (TypeError, ValueError):
            return None, "页号必须是数字"
        mn = col.get("min", 0)
        mx = col.get("max", 999)
        if not (mn <= start <= mx and mn <= end <= mx):
            return None, "页号需在 %s – %s 之间" % (mn, mx)
        # 起 > 止 直接拒，**不要**悄悄对调：玩家看到的是自己填的值，
        # 后端偷偷换过就等于「界面显示的和文件里的不一样」
        if start > end:
            return None, "起始页不能大于结束页"
        return player_options.page_token(
            start, end, like_vtype=(cur or {}).get("vtype", "string"),
            like_raw=(cur or {}).get("token", "")), None

    if ct in ("item_tags", "pattern_tags"):
        set_name = col.get("tag_set") or ""
        table_ = item_tags.tag_table(set_name, DATA_DIR, game_root)
        tags = table_.get("tags") or []
        if not tags:
            return None, "物品标签库不可用：%s" % (table_.get("error") or "没有这个标签集")
        by_id = {t["id"]: t for t in tags}
        ids = [str(x) for x in (want.get("tags") or [])]
        bad = [x for x in ids if x not in by_id]
        if bad:
            return None, "不认识的物品类型：%s" % "、".join(bad)
        codes, pats = item_tags.expand(ids, tags)
        if ct == "item_tags":
            # 零散项（从文件里读出来的、不属于任何标签的 code）原样保留，
            # 但必须是物品库里真实存在的 —— 界面不允许玩家凭空敲代码
            known = item_tags.load_items(game_root)[0]
            for x in (want.get("extra") or []):
                s = str(x)
                if s not in known:
                    return None, "物品库里没有 %r，不能写进配置" % s
                if s not in codes:
                    codes.append(s)
            vals = codes
        else:
            allowed = set()
            for t in tags:
                allowed.update(t.get("patterns") or [])
            for x in (want.get("extra") or []):
                s = str(x)
                if s not in allowed:
                    return None, "不是预设规则，不能写进配置：%r" % s
                if s not in pats:
                    pats.append(s)
            vals = pats
        if ids and not vals:
            return None, ("这些类型在物品库里一件都没匹配到，写进去等于空规则 ——"
                          " 先确认插件自带的物品数据（sizes.json / names.json）在不在")
        return player_options.list_token(vals), None

    s = str(want.get("text") or "")
    if not s.strip():
        return None, "内容不能为空"
    quote = ((cur or {}).get("token", "")[:1] or "")
    if quote in ("\"", "'"):
        return quote + s.replace(quote, "") + quote, None
    return s, None


def _json_cell_write(text, req, col):
    """JSON 配置里的表格格 → ``(new_text, error)``。

    只认两种列：``page_range``（`fields: ["first","last"]` 两个整数字段，一次
    改一对）与只读列（拒绝）。写入走 `jsonconf.set_scalar` 的区间替换，
    写完由 `set_json_cell` 复验「仍是合法 JSON + 每个字段读回来等于写进去」。
    """
    import json as _json
    from configview import jsonconf
    ct = col.get("type") or "text"
    if ct != "page_range":
        return None, "这一列在 JSON 配置里还没适配成可编辑项"
    fields = list(col.get("fields") or [])
    if len(fields) != 2:
        return None, "页号列缺少 fields 声明（应为 [\"first\",\"last\"] 这种）"
    try:
        data = _json.loads(text)
    except Exception as e:                       # noqa: BLE001
        return None, "JSON 解析失败：%s" % e
    arr = data.get(req.table) if isinstance(data, dict) else None
    if not isinstance(arr, list):
        return None, "配置文件里没有「%s」这个列表" % req.table
    if not (0 <= req.index < len(arr)) or not isinstance(arr[req.index], dict):
        return None, "条号越界：只有 %d 条" % len(arr)
    want = req.value or {}
    try:
        start = int(want.get("start"))
        end = int(want.get("end", start))
    except (TypeError, ValueError):
        return None, "页号必须是数字"
    mn = col.get("min", 0)
    mx = col.get("max", 999)
    if not (mn <= start <= mx and mn <= end <= mx):
        return None, "页号需在 %s – %s 之间" % (mn, mx)
    if start > end:
        start, end = end, start
    _vals, paths = player_options._flatten_json_paths(text)   # noqa: SLF001
    base = tuple(paths.get(req.table) or ())
    if not base:
        return None, "定位不到「%s」在文件里的位置" % req.table
    edits = [(base + (req.index, fields[0]), start),
             (base + (req.index, fields[1]), end)]
    return player_options.set_json_cell(text, edits)


@app.post("/api/player/options/table-cell")
def player_options_table_cell(req: TableCellReq):
    """改规则表的一格（页号 / 物品类型标签）—— 界面层的唯一写盘口。

    三道闸，一道都不能少：
    1. 路径白名单（只许游戏/数据目录下的 .toml / .json）+ 游戏运行守卫；
    2. **列必须是声明过的列**：没有声明 → 403，玩家改不了没适配的格子；
    3. 写前定位原格（判断原来是不是字符串/数字），写后 `set_table_cell`
       复验「仍能解析 + 条数不变 + 读回来等于写进去」。
    """
    if not _cfg_write_allowed(req.path):
        raise HTTPException(403, "不允许写这个文件（只支持游戏/数据目录下的 .toml / .json）")
    if not os.path.isfile(req.path):
        raise HTTPException(404, "配置文件不存在")
    decl, _src, derr = player_options.load_decl(
        os.path.basename(req.path), DATA_DIR)
    if derr:
        raise HTTPException(400, derr)
    if decl is None:
        raise HTTPException(400, "这个配置文件还没有玩家界面声明，不能从界面改")
    col = player_options.table_column(decl, req.table, req.column)
    if col is None:
        raise HTTPException(403, "这个格子没有声明成可编辑项，不能从界面改")
    if _game_on():
        raise HTTPException(409, "游戏正在运行，先关掉游戏再改配置")
    try:
        with open(req.path, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        raise HTTPException(500, "读取失败：%s" % e)
    if req.path.lower().endswith(".json"):
        # JSON 配置（对象数组）：走 jsonconf 区间替换，字段路径由声明决定
        new_text, err = _json_cell_write(text, req, col)
        if err:
            raise HTTPException(400, err)
        token = ""
    else:
        cur = player_options.cell_meta(text, req.table, req.index, req.column)
        insert = False
        if cur is None:
            # ★ 2026-11-01（用户反馈）：这一条还没有任何物品类型时，文件里
            #   没有 codes/patterns 这个键 —— 以前直接 400，等于「空行加不了
            #   第一个标签」。标签列允许补一行，并且原值按「空数组」对待
            #   （token 由标签 id 现算，不依赖旧值）。页号列不补：没有页号的
            #   规则本来就不成立，那种情况该走「新增一条」。
            if (col.get("type") or "") in ("item_tags", "pattern_tags"):
                cur, insert = {"vtype": "array", "token": "", "py": []}, True
            else:
                raise HTTPException(400, "第 %d 条里没有「%s」这一项"
                                    % (req.index + 1, req.column))
        try:
            token, err = _table_cell_token(col, cur, req.value or {},
                                           state.game_root())
        except Exception as e:                       # noqa: BLE001
            raise HTTPException(400, "构造新值失败：%s" % e)
        if err:
            raise HTTPException(400, err)
        if insert and token.strip() in ("[]", ""):
            # 空格子 + 一个标签都没选 = 本来就没内容。别为了「补一行」往文件里
            # 塞一句 `codes = []`（玩家会看到「我什么都没选，文件却变了」）。
            new_text = text
        else:
            new_text, err = player_options.set_table_cell(
                text, req.table, req.index, req.column, token, insert=insert)
            if err:
                raise HTTPException(400, err)
            # ★ 2026-11-22（bulk 1.25.3 页号统一规则）：共享页号统一为 1..N
            #   （N = 启动器/loader 配置的共享仓库总页数，N 读取失败按 1000）。
            #   插件会裁剪越界页号，但 UI 侧先拦住并提示更友好。
            if req.table == "page_rules" and req.column == "page":
                import re as _re_pg
                _nums = [int(x) for x in _re_pg.findall(r"\d+", token)]
                if _nums:
                    try:
                        _ov = stash_overview.overview(
                            _scope_config_dir(None),
                            os.path.join(_scope_config_dir(None), "d2rloader.toml"))
                        _n = (((_ov.get("page_space") or {}).get("total")))
                    except Exception:
                        _n = None
                    _n = int(_n) if _n else 1000
                    _bad = [x for x in _nums if x < 1 or x > _n]
                    if _bad:
                        raise HTTPException(
                            400, "共享页号 %s 超出范围（应为 1..%d，共 %d 页）——"
                                 "越界的页号插件会直接裁剪，请改成 1..%d 以内的页号。"
                                 % ("、".join(str(x) for x in _bad[:4]), _n, _n, _n))
            # ★ 2026-11-22（昨晚 bulk 整份被拒的教训）：bulk 1.25.1 的配置校验
            #   遇到一条 codes/patterns **全空**的 page_rules 就整份拒绝
            #   （插件禁用、按钮不注入）。界面上这种空规则来自「空格 ＋ 添加
            #   标签」建行后没选任何物品。写盘前拦下，引导玩家选类型或删行。
            if req.table == "page_rules":
                try:
                    import tomllib as _tl
                    _rows = _tl.loads(new_text).get("page_rules") or []
                    _row = _rows[req.index] if req.index < len(_rows) else {}
                    if not (_row.get("codes") or _row.get("patterns")):
                        raise HTTPException(
                            400, "一键存入的规则不能什么都不收（第 %d 条现在 "
                                 "codes/patterns 全是空的，插件会拒绝整份配置）——"
                                 "先选至少一个物品类型；不要这条规则就点它旁边的「删」"
                                 % (req.index + 1))
                except HTTPException:
                    raise
                except Exception:
                    pass      # TOML 解析问题由 set_table_cell 自己的复验兜底
    tmp = req.path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(new_text)
        os.replace(tmp, req.path)
    except OSError as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise HTTPException(500, "写入失败：%s" % e)
    # 同上：表格格是直接写文件的，开着的 tab 要跟着重读
    state.reload_tabs_for(req.path)
    return {"ok": True, "table": req.table, "index": req.index,
            "column": req.column, "token": token}


class PlayerDeclReq(BaseModel):
    name: str            # 目标配置文件名（如 gold-pet.toml），不是声明文件路径
    decl: dict


def _decl_name_guard(name: str) -> str:
    """声明名守卫：只收纯文件名，防路径穿越。"""
    n = (name or "").strip()
    if not n or n in (".", "..") or "/" in n or "\\" in n or ":" in n \
            or n != os.path.basename(n):
        raise HTTPException(400, f"非法的配置文件名: {name!r}")
    return n


@app.get("/api/player/decl")
def player_decl_get(name: str):
    """开发者侧：读一份声明用于编辑（用户版优先，其次内置，都没有 → ok:false）。

    **只读**，同步 def（async 纪律）。返回原始 decl 而不是渲染视图 ——
    编辑器要的是「声明本身」，视图合成是玩家端点的事。
    """
    n = _decl_name_guard(name)
    decl, source, err = player_options.load_decl(n, DATA_DIR)
    if err:
        # 坏声明也要能进编辑器改好 —— 把错误带回去，decl 给 None
        return {"ok": False, "source": source, "error": err}
    return {"ok": decl is not None, "source": source, "decl": decl}


@app.post("/api/player/decl")
async def player_decl_save(req: PlayerDeclReq):
    """开发者侧：保存一份用户声明（写 `<数据目录>/player-options/<name>.json`）。

    保存前过 :func:`validate_decl` —— 非法直接 400 并带回错误清单，
    **绝不落盘**（声明直接决定玩家看到什么，宁可不保存也不能存一份坏的
    把内置版顶掉）。写法 = 临时文件 + os.replace 原子替换，写一半断电
    也不会留半截 JSON。
    """
    n = _decl_name_guard(req.name)
    errs = player_options.validate_decl(req.decl)
    if errs:
        raise HTTPException(400, "；".join(errs))
    udir = player_options.user_dir(DATA_DIR)
    os.makedirs(udir, exist_ok=True)
    final = os.path.join(udir, n + ".json")
    tmp = final + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(req.decl, f, ensure_ascii=False, indent=1)
        os.replace(tmp, final)
    except OSError as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise HTTPException(500, f"写声明失败: {e}")
    return {"ok": True, "path": final, "source": "user"}


@app.post("/api/player/decl/delete")
async def player_decl_delete(req: PlayerDeclReq):
    """开发者侧：删用户声明（恢复到内置版）。decl 字段忽略，只看 name。

    文件不存在不算错（幂等）；内置声明不受影响 —— 玩家端点会自动
    落回内置版本。
    """
    n = _decl_name_guard(req.name)
    final = os.path.join(player_options.user_dir(DATA_DIR), n + ".json")
    existed = os.path.isfile(final)
    if existed:
        try:
            os.remove(final)
        except OSError as e:
            raise HTTPException(500, f"删除声明失败: {e}")
    return {"ok": True, "removed": existed}


@app.get("/api/player/scopes")
def player_scopes():
    """玩家模式：一次给出**全部作用范围**的插件清单（全局 + 各模组）。

    为什么不让前端逐范围调 `/api/plugins`：那是开发者页面的完整载荷
    （逐个 DLL 读 PE 版本、扫 extra_files / patches / load_order），
    玩家页只要「名字 / 启停 / 有没有配置文件」三样。这里按最小载荷聚合，
    **不读 PE 版本**（实测三个范围 173 个文件，省下来的正是这步）。
    """
    lst, game = state.scope_list()
    if not lst:
        return {"ok": False, "configured": False, "scopes": [],
                "reason": "未配置游戏目录"}
    overrides = load_overrides(_name_overrides_path())
    scopes, default_mod = [], None
    for s in lst:
        pm = state.get_pm(s.key)
        if pm is None:
            continue
        plugins = pm.scan()
        authors = detect_authors([p.stem for p in plugins])
        rows = []
        for p in plugins:
            _author, rest = author_split(p.stem, authors)
            rows.append({
                "name": p.name,
                "stem": p.stem,
                "display_name": overrides.get(p.stem) or rest,
                "enabled": bool(p.enabled),
                "config_path": p.config_path,
                "config_name": os.path.basename(p.config_path) if p.config_path else None,
            })
        if s.is_global:
            try:
                default_mod = pm.read_default_mod()
            except Exception:
                default_mod = None
        scopes.append({
            "key": s.key,
            "label": s.label,
            "is_global": bool(s.is_global),
            "mod_name": s.mod_name,
            # 2026-11-01（改进项 4）：带上三个真实目录 —— 右键「打开文件位置」
            # 与「打开所在文件夹」都要用，前端不该自己拼 `scopes.py` 的目录约定。
            "path": pm.root,
            "plugins_dir": pm.plugins_dir,
            "config_dir": pm.config_dir,
            "plugins": rows,
            "stats": {"total": len(rows),
                      "enabled": sum(1 for r in rows if r["enabled"]),
                      "configurable": sum(1 for r in rows if r["config_path"])},
        })
    total = sum(x["stats"]["total"] for x in scopes)
    return {"ok": True, "configured": True, "game_dir": game,
            "default_mod": default_mod, "scopes": scopes,
            "stats": {"total": total,
                      "enabled": sum(x["stats"]["enabled"] for x in scopes)}}


@app.get("/api/player/env")
def player_env():
    """玩家模式顶栏用：游戏目录 + **三段版本号**（游戏 / Loader / 当前模组）。

    改进项 2 的落点：玩家不需要知道 `settings.json`，一眼就能确认
    「我现在连的是哪个游戏、什么版本、哪个 mod 什么版本」。
    读不到的项**如实留空**（界面据此隐藏或显示「未标注」），不编造。
    """
    game = state.game_root() or ""
    # default_mod 存在**全局** `d2rloader/config/d2rloader.toml` 里，不能跟着当前范围走
    # （当前范围可能是某个模组，那份配置里的 default_mod 不代表实际加载项）。
    # 口径必须与 `/api/mods` **完全一致**，所以直接复用同一个 helper + 同一个读取函数
    # （自己拼一条 scope 查找链曾在沙盒里读到空值 —— 两处口径分叉就是这样来的）。
    mod_name = plugin_manager.read_default_mod(
        _global_d2rloader_toml(game)) or ""
    info = env_probe.env_summary(game, mod_name)
    info["game_dir_source"] = state.settings.get("game_dir_source") or ""
    info["ui_mode"] = (state.settings or {}).get("ui_mode") or "player"
    # 2026-12-13：顶栏第四段「客户端」版本。玩家的诉求是「一眼看出
    # 我装的这个启动器是不是最新」——它跟游戏/Loader/模组那三段是同级的
    # 事实，所以放在同一个响应里，不为它多开一次请求。
    info["client_version"] = _read_app_version() or ""
    return info


@app.post("/api/player/env/detect")
async def player_env_detect(req: Optional[EnvDetectReq] = None):
    """重新探测游戏目录（`adopt=True` 时写入设置）。

    界面上的「重新自动探测」按钮用它。**不 adopt 时只回报候选清单**，
    让用户先看到「找到了哪些、为什么选它」，再决定要不要采用 ——
    自动写设置最容易把用户的既有配置覆盖掉，必须留这一步。
    """
    adopt = bool(req and req.adopt)
    hit = env_probe.detect()
    if adopt and hit.get("ok"):
        state.settings["game_dir"] = hit["path"]
        state.settings["game_dir_source"] = "auto"
        state.save()
        state._pm_cache.clear()
    lst, game = state.scope_list()
    return {"ok": bool(hit.get("ok")), "adopted": bool(adopt and hit.get("ok")),
            "path": hit.get("path") or "", "score": hit.get("score") or 0,
            "candidates": (hit.get("candidates") or [])[:12],
            "scopes": [{"key": s.key, "label": s.label, "is_global": s.is_global}
                       for s in lst],
            "game_dir": game or ""}


@app.post("/api/reveal-file")
async def reveal_file(req: RevealReq):
    """改进项 4：在资源管理器里**打开文件所在目录并选中该文件**。

    与 `/api/reveal`（只开目录）分开：`os.startfile` 无法选中文件，
    必须走 `explorer /select,<path>`。白名单口径与 `/api/reveal` 完全一致
    （判的是文件所在目录），否则玩家点右键就会撞上「路径不在允许范围」。
    """
    p = (req.path or "").strip()
    if not p:
        raise HTTPException(400, "路径不能为空")
    if not os.path.isfile(p):
        # 目录也允许（右键「打开所在文件夹」在目录上时）
        if os.path.isdir(p):
            return await reveal_path(RevealReq(path=p))
        raise HTTPException(400, "文件不存在")
    parent = os.path.dirname(p)
    if not _in_whitelist(parent, _reveal_roots()):
        raise HTTPException(400, "路径不在允许的目录范围内")
    if FILE_OPEN_STUB is not None:
        FILE_OPEN_STUB(p)
        return {"ok": True, "selected": p, "error": None}
    if not sys.platform.startswith("win"):
        return {"ok": False, "selected": None, "error": "当前平台不支持打开文件位置"}
    try:
        # explorer 的 /select 必须用逗号紧跟路径，且整体作为一个参数传；
        # 用列表形式能避免中文/空格被 shell 拆开（本机路径全是中文）。
        subprocess.Popen(["explorer", "/select,", os.path.normpath(p)])
    except Exception as e:
        return {"ok": False, "selected": None, "error": str(e)}
    return {"ok": True, "selected": p, "error": None}


# ==================== 模组叠加（主 mod + 从 mod，2026-11-01）====================
# 逻辑全在 configview/modwall.py（纯函数、可单测），这里只做 HTTP 适配：
# 校验路径 → 调模块 → 把报告原样返回（界面要显示 counts/warnings/failed）。

def _modwall_game():
    game = state.game_root()
    if not game:
        raise HTTPException(400, "尚未配置游戏目录")
    return game


def _modwall_default_mod(game):
    """当前 default_mod（与 /api/mods 同一口径）。"""
    return plugin_manager.read_default_mod(_global_d2rloader_toml(game)) or ""


def _modwall_view():
    game = _modwall_game()
    st = modwall.load_state(DATA_DIR)
    # ★ 2026-11-22（用户要求"识别到的 mod 直接当做主 mod"）：主 mod 还没认
    #   过时**自动认** —— 优先顶部「切换模组」的 default_mod（就是玩家正在
    #   玩的那套），没有再取任一含 data 的 Mods 目录。不需要玩家再手动选。
    if not (st.get("main") or ""):
        try:
            if modwall.auto_main(st, game, _modwall_default_mod(game)):
                modwall.save_state(DATA_DIR, st)
        except OSError:
            pass
    main = st.get("main") or ""
    mods = modwall.list_mods_in(game)
    main_info = None
    if main:
        mdir = modwall.main_mod_dir(game, main)
        dr, shape = modwall.data_root_of(mdir)
        main_info = {"name": main, "path": mdir, "data_root": dr, "shape": shape,
                     "exists": os.path.isdir(mdir), "ok": bool(dr),
                     "version": env_probe.mod_version(game, main)}
    # ★ 2026-11-08：账本按主 mod 分开存（`mains`），这里只呈现**当前主 mod** 的那份。
    #   `files_missing` = 账本说有、磁盘上已经没有的文件数 —— 换过主 mod 新版本时
    #   界面必须显示出来，不能再让玩家看到「已叠加 N 个文件」然后点部署什么都不发生。
    led = modwall.ledger_status(st, game, main)
    others = [{"name": k, "files": len(v.get("files") or {}),
               "last_deploy": (v or {}).get("last_deploy") or ""}
              for k, v in (st.get(modwall.MAINS_KEY) or {}).items()
              if k and k != main and (v.get("files") or {})]

    # ★ 2026-12-12（T17）：「源包」候选 —— `mods-src` 下**还没登记**的包，
    #   让玩家在模组页直接勾。带 `kind` 标明形态（data / direct），
    #   直写包（顶层 Mods/<某mod>/）以前在这里根本出不来，只能手动拷贝。
    registered = {modwall._norm(x.get("path")) for x in modwall.ordered_from(st)}
    from_src = []
    try:
        src_root = os.path.join(DATA_DIR, "mods-src")
        if os.path.isdir(src_root):
            for nm in sorted(os.listdir(src_root), key=str.lower):
                p = os.path.join(src_root, nm)
                if not os.path.isdir(p) or modwall._norm(p) in registered:
                    continue
                dr, _shape = modwall.data_root_of(p)
                _r, d_target = (None, "") if dr else modwall.direct_root_of(p)
                if not dr and not d_target:
                    continue          # 两种形态都不是 → 不当候选
                from_src.append({
                    "name": nm, "path": p,
                    "kind": "data" if dr else "direct",
                    "direct_target": d_target,
                    "file_count": (modwall.count_files(dr) if dr
                                   else len(modwall.direct_files(p))),
                })
    except OSError:
        from_src = []

    return {
        "ok": True, "game_dir": game,
        "mods_dir": modwall.mods_root(game),
        "backup_dir": modwall.backup_root(game, main) if main else "",
        "main": main, "main_info": main_info,
        "from": [modwall.enrich(x) for x in modwall.ordered_from(st)],
        "available": [m for m in mods if m["name"] != main],
        "from_src": from_src,
        "files_tracked": led["tracked"],
        "files_missing": led["missing"],
        "last_deploy": st.get("last_deploy") or "",
        "default_mod": _modwall_default_mod(game),
        # 其它主 mod 上还留着的叠加（换过去之后它们仍然是叠加状态）
        "other_mains": others,
        # 从 mod 之间的重名文件（勾选前就能看到会撞什么）
        "conflicts": modwall.conflicts(st),
    }


@app.get("/api/modwall")
def modwall_view():
    """模组页首屏：主 mod + 从 mod + 已部署文件数 + Mods 下可添加的 mod。"""
    return _modwall_view()


@app.post("/api/modwall/main")
async def modwall_set_main(req: ModwallPathReq):
    """设定主 mod（必须是 `<Mods>\\<名字>` 里的真实 mod，且里面有 data 根）。

    为什么强制在 Mods 下：D2RLoader 启动时只认 `Mods\\<名字>`，
    主 mod 放在别处的路径**永远加载不到**，允许设置只会给玩家一个假选项。

    ★ 2026-11-08：不再拦「旧主 mod 还有已部署内容」——账本与备份本来就按主 mod
      分目录（`mains.<名字>` / `_launcher_backups\\<名字>`），换过去各用各的，
      拦着反而让玩家只能看到一句报错。但会返回一条 `notice` 说明旧主 mod 的现状。
    """
    game = _modwall_game()
    p = os.path.abspath((req.path or "").strip())
    if not os.path.isdir(p):
        raise HTTPException(400, "目录不存在：%s" % req.path)
    if not modwall.is_under(p, modwall.mods_root(game)):
        raise HTTPException(400, "主 mod 必须放在游戏目录的 Mods\\ 下"
                                 "（否则 D2RLoader 加载不到它）")
    dr, _shape = modwall.data_root_of(p)
    if not dr:
        raise HTTPException(400, "这个目录里没有 data\\（也不是 <名字>.mpq\\data\\ 形态）")
    st = modwall.load_state(DATA_DIR)
    name = os.path.basename(p)
    old = st.get("main") or ""
    notice = ""
    if old and old != name:
        old_n = len(modwall.peek_ledger(st, old)["files"])
        if old_n:
            notice = ("旧主 mod「%s」还留着 %d 个叠加文件，它仍然是叠加状态；"
                      "要把它清干净就切回它点「全部还原」" % (old, old_n))
    modwall.set_main(st, name)
    modwall.save_state(DATA_DIR, st)
    view = _modwall_view()
    view["notice"] = notice
    return view


@app.post("/api/modwall/auto")
async def modwall_auto_main():
    """自动认主 mod：优先 default_mod，其次任意一个含 data 的 Mods 目录。"""
    game = _modwall_game()
    st = modwall.load_state(DATA_DIR)
    got = modwall.auto_main(st, game, _modwall_default_mod(game))
    if not got:
        raise HTTPException(400, "Mods\\ 下没有可用的 mod（都没有 data\\）")
    modwall.save_state(DATA_DIR, st)
    return _modwall_view()


@app.post("/api/modwall/from")
async def modwall_add_from(req: ModwallPathReq):
    """登记一个从 mod（按路径引用，不复制文件）。"""
    game = _modwall_game()
    st = modwall.load_state(DATA_DIR)
    ok, info = modwall.add_from(st, (req.path or "").strip(), req.name or None)
    if not ok:
        raise HTTPException(400, str(info))
    modwall.save_state(DATA_DIR, st)
    return _modwall_view()


@app.post("/api/modwall/from/remove")
async def modwall_remove_from(req: ModwallNameReq):
    """移除登记的从 mod（**不动文件**）。

    已部署的必须先「取消勾选 + 部署」或「全部还原」，否则账本里会留着
    一个已经没人认领的来源 —— 那种状态最难排查，所以直接拦住。
    """
    st = modwall.load_state(DATA_DIR)
    rec = next((x for x in (st.get("from") or []) if x.get("name") == req.name), None)
    if rec is None:
        raise HTTPException(404, "没有这个从 mod：%s" % req.name)

    # ★ 2026-12-13（P0-4）：分档判断，先解开「记录清不掉」的死结。
    #
    # 原来的两道锁是「enabled 为真就拒」+「账本里任何 chain 提到它就拒」，
    # 实测会把玩家卡死：
    #   · 目录已经被删/移走时，「去部署」对它没有任何可做的事 ——
    #     点完部署回来照样被拦，是纯死路（截图里「训练场」就是这样）；
    #   · 而「全部还原」会把这台主 mod 的**所有**部署一起撤掉，
    #     代价远大于「删一条没用的登记」。
    #
    # 现在按「它到底还在不在起作用」分三档：
    #   ① 目录不存在        → 直接允许（它再也产不出文件），并清掉悬挂引用
    #   ② 目录在、但账本零引用 → 允许（勾了没部署过，等于空登记）
    #   ③ 账本里真有引用     → 仍然拦，但把「几个文件、首个是哪个」说清楚
    info = {}
    try:
        info = modwall.enrich(rec) or {}
    except Exception:                       # noqa: BLE001
        info = {}
    exists = bool(info.get("exists"))

    users = []
    for ent in (st.get(modwall.MAINS_KEY) or {}).values():
        for rel, v in ((ent or {}).get("files") or {}).items():
            if req.name in ((v or {}).get("chain") or []):
                users.append(rel)

    if users:
        first = sorted(users, key=lambda x: x.casefold())[0]
        raise HTTPException(
            400,
            "它正在被 %d 个文件使用（例如 %s）—— 直接移除登记会让这些文件停在"
            "「来源已删」的状态。请先在下方点「全部还原」再移除。"
            % (len(users), first))

    tier = "missing" if not exists else ("never-deployed" if rec.get("enabled")
                                         else "plain")
    modwall.remove_from(st, req.name)
    modwall.save_state(DATA_DIR, st)
    out = _modwall_view()
    out["removedTier"] = tier          # 界面据此说人话（目录已不存在 / 未部署过 / 普通）
    return out


@app.post("/api/modwall/state")
async def modwall_save_state(req: ModwallStateReq):
    """保存勾选 / 顺序（只改状态，不碰文件）。"""
    game = _modwall_game()
    st = modwall.load_state(DATA_DIR)
    if req.main is not None and req.main.strip():
        p = os.path.join(modwall.mods_root(game), req.main.strip())
        if not os.path.isdir(p):
            raise HTTPException(400, "Mods\\ 下没有这个目录：%s" % req.main)
        modwall.set_main(st, req.main.strip())
    if isinstance(req.enabled, dict):
        for rec in st.get("from") or []:
            if rec.get("name") in req.enabled:
                rec["enabled"] = bool(req.enabled[rec["name"]])
    if isinstance(req.order, list):
        idx = {str(n): i for i, n in enumerate(req.order)}
        for rec in st.get("from") or []:
            if rec.get("name") in idx:
                rec["order"] = idx[rec["name"]]
    modwall.save_state(DATA_DIR, st)
    return _modwall_view()


@app.post("/api/modwall/plan")
async def modwall_plan():
    """预览：这次部署会替换/新增/删除多少个文件（**不写盘**）。"""
    game = _modwall_game()
    st = modwall.load_state(DATA_DIR)
    p = modwall.plan(st, game)
    p["ok"] = True
    p["dry_run"] = True
    p["backup_dir"] = modwall.backup_root(game, p.get("main") or "")
    return p


@app.post("/api/modwall/deploy")
async def modwall_deploy():
    """执行部署（写游戏目录 → 游戏在跑一律拦）。"""
    game = _modwall_game()
    _running_guard("部署模组")
    r = modwall.deploy(DATA_DIR, game)
    if not r.get("ok") and r.get("error"):
        raise HTTPException(400, r["error"])
    return r


@app.post("/api/modwall/restore")
async def modwall_restore():
    """全部还原到基线（所有被覆盖的原文件搬回、新增的删掉）。"""
    game = _modwall_game()
    _running_guard("还原模组")
    r = modwall.restore_all(DATA_DIR, game)
    if not r.get("ok") and r.get("error"):
        raise HTTPException(400, r["error"])
    return r


@app.post("/api/modwall/from/import")
async def modwall_import(request: Request, name: Optional[str] = None,
                         role: str = "from"):
    """拖入文件夹/压缩包的**复制通道**（用户拍板 Q2-A：拖入就复制）。

    复用既有上传链路（`_read_upload_form` + `_save_uploads`，后者按请求
    建独立临时目录并按天清理），落地后**整体 rename** 到 `Mods\\<名字>`
    ——同盘 rename 是瞬时的，不会把几 GB 数据再拷一遍。
    """
    game = _modwall_game()
    files, rel_raw = await _read_upload_form(request)
    if not files:
        raise HTTPException(400, "没有收到文件")
    rel = _parse_rel_paths(rel_raw, len(files))
    saved, base = await _save_uploads(files, rel)
    # 拖的是**压缩包** → 先解开再当目录树处理（旧模组页支持 zip/7z/rar，
    # 换模型不能把这个能力弄丢：玩家最常拖的就是 .zip）。
    if len(saved) == 1 and os.path.isfile(saved[0]) and \
            saved[0].lower().endswith((".zip", ".7z", ".rar")):
        dest = os.path.join(base, "_unpacked")
        os.makedirs(dest, exist_ok=True)
        okz, note = mods_page._extract(saved[0], dest)
        if not okz:
            raise HTTPException(400, "解压失败：%s" % (note or "未知原因"))
        kids = [k for k in sorted(os.listdir(dest))
                if os.path.isdir(os.path.join(dest, k))]
        if len(kids) == 1:
            base = os.path.join(dest, kids[0])
        else:
            base = dest
        if not name:
            stem = os.path.splitext(os.path.basename(saved[0]))[0]
            name = stem
    # 上传树里挑一个「像 mod 的根」：优先含 data 根的子目录
    cand, cand_name = base, ""
    try:
        kids = sorted(os.listdir(base))
    except OSError:
        kids = []
    for k in kids:
        d = os.path.join(base, k)
        if os.path.isdir(d) and modwall.data_root_of(d)[0]:
            cand, cand_name = d, k
            break
    if not cand_name:
        nm = name or os.path.basename(base.rstrip("\\/")) or ""
        cand_name = nm
        if not modwall.data_root_of(cand)[0] and len(kids) == 1:
            d = os.path.join(base, kids[0])
            if os.path.isdir(d):
                cand, cand_name = d, name or kids[0]
    cand_name = (name or cand_name or "导入的mod").strip()
    if not modwall.data_root_of(cand)[0]:
        raise HTTPException(400, "拖入的内容里没有 data\\（既不是 data 目录形态，"
                                 "也不是 <名字>.mpq\\data\\ 形态）")
    mods_dir = modwall.mods_root(game)
    os.makedirs(mods_dir, exist_ok=True)
    target = os.path.join(mods_dir, cand_name)
    n = 2
    while os.path.exists(target):
        target = os.path.join(mods_dir, "%s (%d)" % (cand_name, n))
        n += 1
    try:
        shutil.move(cand, target)          # 同盘 rename；跨盘时 shutil 自己退回 copy
    except OSError as e:
        raise HTTPException(500, "落地失败：%s" % e)
    st = modwall.load_state(DATA_DIR)
    if (role or "from") == "main":
        modwall.set_main(st, os.path.basename(target))
        modwall.save_state(DATA_DIR, st)
    else:
        ok, info = modwall.add_from(st, target, os.path.basename(target))
        if not ok:
            raise HTTPException(400, str(info))
        modwall.save_state(DATA_DIR, st)
    return _modwall_view()


@app.post("/api/modwall/migrate-legacy")
async def modwall_migrate_legacy():
    """把**旧模型**的 `mods-src\\*` 登记成从 mod（路径引用，不复制文件）。

    用户拍板 Q1=B（全面替换）后，旧的「源 mod」目录还在数据目录里。
    与其让他手动一个个添加，不如给一个一次性的导入按钮：
    登记的是**原路径**，文件一个都不动，之后不想用直接移除即可。
    """
    src = mods_page.src_root(DATA_DIR)
    st = modwall.load_state(DATA_DIR)
    added, skipped = [], []
    if os.path.isdir(src):
        for name in sorted(os.listdir(src), key=lambda s: s.lower()):
            d = os.path.join(src, name)
            if not os.path.isdir(d):
                continue
            ok, info = modwall.add_from(st, d, name)
            (added if ok else skipped).append(name)
    if added:
        modwall.save_state(DATA_DIR, st)
    view = _modwall_view()
    view["added"] = added
    view["skipped"] = skipped
    view["src_dir"] = src
    return view


@app.get("/api/player/quick-configs")
def player_quick_configs():
    """侧栏「常用配置」：已加的书签 + 可添加的候选（已装插件的配置文件）。

    改进项 5（用户拍板 Q4-C：**列表选 + 任选文件**）：
    - `items`：书签列表（路径 + 显示名，缺失的文件如实标 exists=false）
    - `available`：当前各范围里有配置文件的插件，带中文插件名 —— 玩家从列表里挑，
      不会像裸文件对话框那样选到奇怪的文件
    """
    items = []
    for it in (state.settings.get("player_quick_configs") or []):
        if not isinstance(it, dict):
            continue
        p = it.get("path") or ""
        items.append({
            "path": p,
            "label": it.get("label") or os.path.basename(p),
            "exists": os.path.isfile(p),
        })
    available = []
    lst, _game = state.scope_list()
    for s in lst:
        pm = state.get_pm(s.key)
        if pm is None:
            continue
        try:
            plugins = pm.scan()
        except Exception:
            continue
        overrides = load_overrides(_name_overrides_path())
        authors = detect_authors([p.stem for p in plugins])
        for p in plugins:
            if not p.config_path:
                continue
            _author, rest = author_split(p.stem, authors)
            cname = os.path.basename(p.config_path)
            # 中文名优先用「玩家选项声明」的 title（那就是给玩家看的名字），
            # 没有声明才退回插件名 —— 保证列表里尽量都是中文
            title = ""
            try:
                _d, _src, _err = player_options.load_decl(cname, DATA_DIR)
                if _d:
                    title = str(_d.get("title") or "")
            except Exception:                     # noqa: BLE001
                title = ""
            available.append({
                "path": p.config_path,
                "config_name": cname,
                "plugin": overrides.get(p.stem) or rest,
                "title": title,
                "has_decl": bool(title),
                "scope": s.label,
            })
    return {"ok": True, "items": items, "available": available,
            "writable": True}


@app.post("/api/player/quick-configs")
async def player_quick_configs_save(req: QuickConfigsReq):
    """保存书签列表（整体替换）。

    每个条目都校验：文件存在、扩展名是 toml/json、路径落在允许的根里
    （与 `/api/reveal` 同一白名单口径）—— 书签会被玩家点开直接编辑，
    留一条指向任意系统文件的记录等于给自己开后门。
    """
    roots = _reveal_roots()
    out, seen = [], set()
    for it in (req.items or []):
        if not isinstance(it, dict):
            continue
        p = (it.get("path") or "").strip()
        if not p:
            continue
        if os.path.splitext(p)[1].lower() not in (".toml", ".json"):
            raise HTTPException(400, "只支持 .toml / .json：%s" % p)
        if not _in_whitelist(os.path.dirname(p), roots):
            raise HTTPException(400, "路径不在允许的目录范围内：%s" % p)
        k = os.path.normcase(os.path.abspath(p))
        if k in seen:
            continue
        seen.add(k)
        out.append({"path": p,
                    "label": (it.get("label") or os.path.basename(p))[:60]})
    state.settings["player_quick_configs"] = out
    state.save()
    return {"ok": True, "items": out}


@app.get("/api/player/folders")
def player_folders(scope: Optional[str] = None):
    """玩家模式「打开当前文件夹」的目录解析（只读）。

    为什么要后端算：玩家模式的四个页面各自对应不同目录
    （启动/配置 → 当前范围的 `config`；插件 → `plugins`；模组 → `Mods`），
    这些路径全由「作用范围」推导。前端自己拼路径会把 `scopes.py` 的
    目录约定复制一份，改一处漏一处；而且 `/api/reveal` 的白名单也
    以后端算出的范围目录为准，两边必须同源。

    返回的每个目录都带 `exists` —— 界面上「目录还没建」要如实标出来，
    不能让玩家点了没反应（`plugins/` 官方 README 允许缺失）。
    """
    pm = state.get_pm(scope)
    sc = state.get_scope(scope)
    if pm is None or sc is None:
        return {"ok": False, "configured": False, "reason": "未配置游戏目录",
                "folders": {}}
    mods_dir = os.path.join(state.game_root(), scope_mod.MODS_DIRNAME) \
        if state.game_root() else ""
    # ★ 2026-12-10：过滤器页（`filters`）的目录在 Saved Games 里，
    #   和其余页面「当前范围目录」不是一回事，单独算。
    lf_dir = ""
    try:
        g = state.game_root()
        if g:
            _cands = _lf_mod_candidates(g)
            if _cands:
                _sh, lf_dir, _sp = _lf_paths(g, _cands[0])
    except Exception:
        lf_dir = ""
    raw = {
        "home": pm.config_dir,      # 启动页：本次启动读的那份配置
        "config": pm.config_dir,
        "plugins": pm.plugins_dir,
        "patches": pm.patches_dir,
        "mods": mods_dir,
        "scope": pm.root,
        "filters": lf_dir,          # 过滤器页：玩家自己的过滤器目录
    }
    folders = {}
    for k, p in raw.items():
        if not p:
            continue
        folders[k] = {
            "path": p,
            "exists": os.path.isdir(p),
            "name": os.path.basename(os.path.normpath(p)),
        }
    return {
        "ok": True,
        "configured": True,
        "scope": {"key": sc.key, "label": sc.label, "is_global": sc.is_global,
                  "path": sc.path},
        "folders": folders,
    }


# ==================== 掉落过滤器（ESR「选择过滤器」页移植，2026-12-10）====================
# 业务逻辑全在 `configview/lootfilters.py`（照抄 ESR 语义），这里只做 HTTP 适配。
#
# ★ 写盘**故意不套 `_running_guard`**：游戏侧插件
#   `d2rl-celestialrayone-loot-filter.dll` 的设计就是「游戏运行中改
#   `selection.json` **立即生效**」，套上守卫就等于「看着改成功、游戏里毫无变化」。
#
# ★ 写盘路径**不接受客户端传入**：`selection.json` 的位置由服务端按
#   「主 mod → modinfo.savepath → Saved Games」解析，客户端只提交
#   `filter_id` / `level` / 两个开关 —— 不存在「往任意路径写文件」的口子。
#
# ★ Id 前缀（`shipped:` / `user:` / `repo:<folder>/`）一字不改，
#   否则与 ESRLauncher 各写各的，玩家在两边切换后选择会互相覆盖。


class LootFilterSelectReq(BaseModel):
    mod: str = ""                 # 空 = 自动选当前 mod
    filter_id: str = ""           # 空串 = 「不用过滤器」（ESR 的 "No filter"）


class LootFilterLevelReq(BaseModel):
    mod: str = ""
    filter_id: str = ""
    level: int = 0


class LootFilterPrefsReq(BaseModel):
    mod: str = ""
    play_sounds: Optional[bool] = None
    chat_notifications: Optional[bool] = None


class LootFilterSaveReq(BaseModel):
    """页面「保存」按钮的一次性提交（**只提交与基线的差异**）。

    ★ 2026-12-10：每一项都可以「不提交」，语义是：
      - `active_filter is None` → 不改 activeFilter（`""` = 显式「不用过滤器」）
      - `levels is None` → 不改 levels
      - `play_sounds is None` → 不改

    为什么改成「可省略」：磁盘上可能留着**已经被删掉的过滤器**的条目
    （ESRLauncher 允许这种陈旧条目存在，它自己也是原样保留）。
    如果每次都整份提交 + 逐项严格校验，一个陈旧条目就会让**整次保存**
    400 —— 保存按钮等于永久废了（实测：真实机器的 `selection.json` 里
    就有 `user:sullys-qol-zhCN.json` 这条，而那个过滤器文件已经不在了）。

    ⇒ 提交方只报差异；本模型也接受「省略」，从两头避免误伤。
    """

    mod: str = ""
    active_filter: Optional[str] = None       # 空串 = 「不用过滤器」
    levels: Optional[dict] = None             # {filterId: levelId}
    play_sounds: Optional[bool] = None
    chat_notifications: Optional[bool] = None


def _lf_mod_candidates(game, all_mods=None):
    """候选 mod（按优先级排序）。

    优先级：**顶栏「切换模组」的 default_mod** → modwall 账本里的主 mod
    → `Mods` 下任何带 `LootFilters` 目录的 mod（按名字排）。

    为什么这么排：玩家正在玩的那套 mod 才是要配过滤器的对象，
    所以先把「他明确选过的」放前面。

    `all_mods`：已经列好的 `Mods` 目录清单（`list_mods_in(count=False)`）。
    传进来可以避免重复遍历（`list_mods_in` 会数每个 mod 的文件总数，
    ESR 一个 mod 就 6000+ 文件 → 一次 0.9 秒）。
    """
    out = []

    def push(name):
        name = (name or "").strip()
        if not name or name in out:
            return
        # ★ 必须在**当前游戏目录**的 `Mods` 下真实存在：
        #   账本里的主 mod / 顶栏的 default_mod 都可能指向已经删掉或
        #   换过游戏目录的旧模组 —— 选它会得到一个空页面。
        if not os.path.isdir(modwall.main_mod_dir(game, name)):
            return
        out.append(name)

    try:
        push(_modwall_default_mod(game))
    except Exception:                            # noqa: BLE001
        pass
    try:
        push((modwall.load_state(DATA_DIR) or {}).get("main") or "")
    except Exception:                            # noqa: BLE001
        pass
    try:
        # ★ `count=False`：过滤器页只要「有哪些 mod」，不需要文件数。
        mods = (all_mods if all_mods is not None
                else modwall.list_mods_in(game, count=False))
        for m in mods:
            if os.path.isdir(lootfilters.shipped_folder(game, m["name"])):
                push(m["name"])
    except Exception:                            # noqa: BLE001
        pass
    return out


def _lf_paths(game, mod_name):
    """(随mod发布的目录, 玩家目录, selection.json 路径)。

    玩家目录按 `modinfo.json` 的 `savepath` 推导 —— **不写死 ESR 的 mod 名**，
    这样装了多个版本 / 换别的带过滤器的 mod 都能对得上。
    """
    if not game or not mod_name:
        return "", "", ""
    shipped = lootfilters.shipped_folder(game, mod_name)
    user = lootfilters.user_folder(game, mod_name, env_probe.mod_save_path)
    return shipped, user, lootfilters.selection_path(user)


def _lf_scan(mod=""):
    """过滤器页的**磁盘部分**（扫目录、读文件）。

    这一步会读盘（过滤器的 JSON、sources.json），比较贵 ——
    所以拆出来单独一份，让「读一次 → 改 → 写 → 用同一份结果回前端」
    的写盘路径**只扫一次盘**（以前每个写操作要扫两遍）。
    """
    game = state.game_root()
    if not game:
        raise HTTPException(400, "尚未配置游戏目录")
    name = (mod or "").strip()
    if name:
        if not os.path.isdir(modwall.main_mod_dir(game, name)):
            raise HTTPException(400, "游戏目录的 Mods 下没有这个模组：%s" % name)
    else:
        cands = _lf_mod_candidates(game)
        name = cands[0] if cands else ""
    shipped, user, sel_path = _lf_paths(game, name)
    filters = lootfilters.scan(game, name, user) if name else []
    sel = lootfilters.load_selection(sel_path)

    # 候选 mod 列表（供页面顶部的下拉切换）
    names = []

    def push(n):
        n = (n or "").strip()
        if n and n not in names:
            names.append(n)

    # ★ 只列一次 `Mods` 目录，整段复用。
    #   之前这里调了 3 次 `list_mods_in`，每次都把 4 个 ESR mod 的
    #   2.6 万个文件数一遍（0.9 秒 × 3）—— 这就是「点一下要等一秒多」
    #   的真正原因，跟写盘没关系。
    try:
        all_mods = modwall.list_mods_in(game, count=False)
    except Exception:                            # noqa: BLE001
        all_mods = []
    for c in _lf_mod_candidates(game, all_mods):
        push(c)
    push(name)
    try:
        for m in all_mods:
            _sh, _ud, _sp = _lf_paths(game, m["name"])
            if os.path.isdir(_sh) or os.path.isdir(_ud):
                push(m["name"])
    except Exception:                            # noqa: BLE001
        pass
    mods = []
    for n in names:
        _sh, _ud, _sp = _lf_paths(game, n)
        mods.append({"name": n, "selected": n == name,
                     "has_filters": bool(os.path.isdir(_sh) or os.path.isdir(_ud))})

    repos, problems = lootfilters.load_sources(
        os.path.join(shipped, lootfilters.SOURCES_FILE) if shipped else "")
    return {
        "ok": True,
        "game_dir": game,
        "mod": name,
        "mods": mods,
        "shipped_dir": shipped,
        "user_dir": user,
        "selection_path": sel_path,
        "has_selection_file": bool(sel_path) and os.path.isfile(sel_path),
        "filters": filters,
        "selection": sel,
        "repos": repos,
        "problems": problems,
    }


def _lf_view(ctx, sel=None):
    """过滤器页的**展示部分**（由状态推导选中项、档位、底注）。

    不碰磁盘 —— 所以「扫一次盘 → 改状态 → 写盘 → 再算一次展示」
    中间那一步是零成本的。
    """
    sel = sel if sel is not None else (ctx.get("selection") or {})
    filters = ctx.get("filters") or []
    active = (sel.get("activeFilter") or "").strip()
    active_info = next((f for f in filters if f["id"] == active), None)
    # 状态里记的过滤器不见了（被删/被改名）→ 回退「不用过滤器」，并如实提示
    missing = bool(active) and active_info is None
    level = lootfilters.effective_level(sel, active_info) if active_info else 0
    # 底部提示（照抄 ESR 的两段文案，换成中文）
    note = "改完点「保存」，立即在游戏内生效。你的过滤器目录：%s" % (
        ctx.get("user_dir") or "（未找到）")
    if missing:
        note = "选中的过滤器「%s」已不存在，当前没有使用任何过滤器。%s" % (active, note)
    out = dict(ctx)
    out["selection"] = sel
    out["active_id"] = (active_info or {}).get("id") or ""
    out["active_missing"] = missing
    out["effective_level"] = level
    out["note"] = note
    return out


def _lf_resolve(mod=""):
    """过滤器页的全部上下文（**只读**，不碰磁盘）。

    返回：mod / 三个目录 / 过滤器列表 / 当前选择 / 当前档位 /
    LIVE 仓库清单 / 候选 mod 列表 / 底部提示文案。
    """
    return _lf_view(_lf_scan(mod))


def _lf_save(ctx, sel):
    """写 `selection.json`（原子写；**不套运行守卫**）。"""
    path = ctx.get("selection_path") or ""
    if not path:
        raise HTTPException(400, "没有可写入的过滤器目录（先确认游戏目录已配置）")
    try:
        lootfilters.save_selection(path, sel)
    except OSError as e:
        raise HTTPException(500, "写入 selection.json 失败：%s" % e)
    return sel


@app.get("/api/player/lootfilters")
def player_lootfilters(mod: str = ""):
    """过滤器页首屏：三源合并后的过滤器列表 + 当前选择 + 底注（**只读**）。

    三源（顺序照抄 ESR）：
      1. `shipped:` 随 mod 发布 —— `<游戏目录>\\Mods\\<mod>\\LootFilters\\`
      2. `repo:<文件夹>/` LIVE 仓库 —— `<玩家目录>\\<仓库文件夹>\\`
      3. `user:` 玩家自建 —— `<玩家目录>\\`

    列表项的 `load_error` 有值时前端要显红（那个过滤器读不出来）。
    """
    return _lf_resolve(mod)


@app.post("/api/player/lootfilters/select")
async def player_lootfilters_select(req: LootFilterSelectReq):
    """选定当前生效的过滤器（只写 `activeFilter`，**不动 levels**）。

    空 `filter_id` = 「不用过滤器」（ESR 的伪条目 "No filter"）。
    """
    ctx = _lf_scan(req.mod)
    fid = (req.filter_id or "").strip()
    if fid and not any(f["id"] == fid for f in ctx["filters"]):
        raise HTTPException(400, "没有这个过滤器：%s" % fid)
    sel = ctx["selection"]
    sel["activeFilter"] = fid
    _lf_save(ctx, sel)
    return _lf_view(ctx, sel)


@app.post("/api/player/lootfilters/level")
async def player_lootfilters_level(req: LootFilterLevelReq):
    """设置某个过滤器的档位（只写 `levels[filterId]`，**不动文件**）。

    档位必须属于该过滤器自己的档位表 —— 否则游戏侧拿到一个不存在的
    档位 id 会静默不生效。
    """
    ctx = _lf_scan(req.mod)
    fid = (req.filter_id or "").strip()
    info = next((f for f in ctx["filters"] if f["id"] == fid), None)
    if info is None:
        raise HTTPException(400, "没有这个过滤器：%s" % fid)
    ids = [l["id"] for l in (info.get("levels") or [])]
    if req.level not in ids:
        raise HTTPException(400, "档位 %s 不存在（可选：%s）" % (req.level, ids))
    sel = ctx["selection"]
    sel["levels"][fid] = int(req.level)
    _lf_save(ctx, sel)
    return _lf_view(ctx, sel)


@app.post("/api/player/lootfilters/prefs")
async def player_lootfilters_prefs(req: LootFilterPrefsReq):
    """写两个开关：掉落音效 / 聊天通知。"""
    ctx = _lf_scan(req.mod)
    sel = ctx["selection"]
    if req.play_sounds is not None:
        sel["playSounds"] = bool(req.play_sounds)
    if req.chat_notifications is not None:
        sel["chatNotifications"] = bool(req.chat_notifications)
    _lf_save(ctx, sel)
    return _lf_view(ctx, sel)


@app.post("/api/player/lootfilters/save")
async def player_lootfilters_save(req: LootFilterSaveReq):
    """一次写完整个选择状态（**页面上的「保存」按钮走这里**）。

    前端把「选中的过滤器 / 档位 / 两个开关」攒成一份，一次提交、
    一次落盘 —— 避免每点一下就写一次盘（用户反馈「点击切换过滤器
    反应非常慢」）。

    语义与 ESR 一致：
      - `active_filter` 只写 `activeFilter`，**不动 levels**；
      - `levels` 只写 `levels[filterId]`，**不动文件本身**；
      - 两个开关写 `playSounds` / `chatNotifications`；
      - 选了「不用过滤器」时，档位与两个开关**不可用**（照抄 ESR 的
        IsEnabled 规则，前端负责禁用，后端照单全收）。
    """
    ctx = _lf_scan(req.mod)
    sel = ctx["selection"]

    # activeFilter：**只在本次真的提交了才写**。
    #   提交了一个当前不存在的 id → **保持原值**（多半是从磁盘继承来的
    #   陈旧条目，或者是外部 API 乱传）。不写 = 不破坏别人的状态。
    if req.active_filter is not None:
        fid = (req.active_filter or "").strip()
        if not fid or any(f["id"] == fid for f in ctx["filters"]):
            sel["activeFilter"] = fid

    # levels：只写**本次提交且当前确实存在**的过滤器。
    #   未知 key → **跳过**（原样保留磁盘上的陈旧条目，ESR 语义）。
    #   已知 key 但档位不在它的档位表里 → 真错误，400。
    for key, lv in (req.levels or {}).items():
        key = str(key).strip()
        info = next((f for f in ctx["filters"] if f["id"] == key), None)
        if info is None:
            continue
        ids = [l["id"] for l in (info.get("levels") or [])]
        try:
            lv = int(lv)
        except (TypeError, ValueError):
            raise HTTPException(400, "档位不是数字：%s" % lv)
        if lv not in ids:
            raise HTTPException(400, "档位 %s 不存在（可选：%s）" % (lv, ids))
        sel["levels"][key] = lv

    if req.play_sounds is not None:
        sel["playSounds"] = bool(req.play_sounds)
    if req.chat_notifications is not None:
        sel["chatNotifications"] = bool(req.chat_notifications)

    _lf_save(ctx, sel)
    return _lf_view(ctx, sel)


# ---------------------------------------------------------------------------
# P2：导入 / 复制 / 移除（照抄 ESR 的 `MainWindow.xaml.cs:339-416`）
# ---------------------------------------------------------------------------
class LootFilterImportReq(BaseModel):
    """导入一个外部过滤器文件。

    `path` 由**原生文件对话框**给出（`NativeApi.pick_filter_file()`），
    或在浏览器模式下由玩家手填绝对路径。

    ⚠️ 这个路径是玩家自己挑的文件，服务端**只读它**、把它复制进玩家目录；
      不接受上传的字节流 —— 因为资源（`sounds/` / `icons/`）在**源文件旁边**，
      只有拿到路径才能把资源一起搬过来。
    """

    mod: str = ""
    path: str = ""


class LootFilterCopyReq(BaseModel):
    """把一份过滤器复制到玩家目录（`user:`）。"""

    mod: str = ""
    filter_id: str = ""


class LootFilterRemoveReq(BaseModel):
    """删除一份玩家自建的过滤器（**只允许 `user:` 类**）。"""

    mod: str = ""
    filter_id: str = ""


def _lf_find(ctx, fid):
    """在当前列表里找一条过滤器（找不到返回 None）。"""
    fid = (fid or "").strip()
    if not fid:
        return None
    return next((f for f in (ctx.get("filters") or []) if f["id"] == fid), None)


@app.post("/api/player/lootfilters/import")
async def player_lootfilters_import(req: LootFilterImportReq):
    """导入一个外部过滤器文件（照抄 ESR 的 `BtnImportFilter_Click`）。

    ESR 的原步骤：解析校验 → 找空闲文件名 → 复制 → 搬资源 →
    然后**把它设为当前生效的过滤器**（`s.ActiveFilter = copy.Id`）。

    这里照抄，包括「导入完自动切过去」这一条 —— 玩家导入就是想用。
    """
    src = (req.path or "").strip()
    if not src:
        raise HTTPException(400, "没有选文件")
    ctx = _lf_scan(req.mod)
    info, err = lootfilters.import_filter(src, ctx["user_dir"])
    if info is None:
        raise HTTPException(400, err or "导入失败")
    # ★ 照抄 ESR：导入完立刻把它设为当前生效的过滤器。
    sel = ctx["selection"]
    sel["activeFilter"] = info["id"]
    _lf_save(ctx, sel)
    ctx["filters"] = lootfilters.scan(
        ctx["game_dir"], ctx["mod"], ctx["user_dir"])
    return _lf_view(ctx, sel)


class LootFilterSyncReq(BaseModel):
    """T9 同步过滤器仓库。`force=True` 时即使 commit 没变也重下。"""
    mod: str = ""
    force: bool = False


@app.post("/api/player/lootfilters/sync-repos")
def player_lootfilters_sync(req: LootFilterSyncReq):
    """按 `sources.json` 去 GitHub 拉 LIVE 过滤器仓库（T9）。

    **只走 api.github.com + codeload.github.com** —— 本机 `github.com` 实测
    000 超时（与 T6 下载层同一结论）。这条约束由 `filter_repos._urlopen`
    的 host 断言兜底，不靠人记。

    行为要点：
    - **坏 JSON 不覆盖好的那份**：整次更新放弃、保留上一版（验收②）
    - 单个仓库失败不影响其余；失败的那个本地目录**不删**
    - `sources.json` 读不出来时**不清理任何目录**（防误删，实测踩过）
    - 同步只是往玩家的 LootFilters 目录放文件、不写游戏目录 —— 因此
      **不需要运行守卫**（游戏跑着也能更新，下次开游戏生效）
    """
    ctx = _lf_scan(req.mod)
    user_dir = ctx.get("user_dir") or ""
    if not user_dir:
        raise HTTPException(400, "找不到玩家过滤器目录（游戏目录 / savepath 没配好）")
    src_path = os.path.join(ctx["shipped_dir"], lootfilters.SOURCES_FILE) \
        if ctx.get("shipped_dir") else ""
    if not src_path or not os.path.isfile(src_path):
        raise HTTPException(400, "随 mod 发布的 sources.json 不存在（%s）—— "
                                 "这个整合包没有配置 LIVE 过滤器仓库"
                            % (src_path or "?"))
    try:
        got = filter_repos.sync_all(src_path, user_dir, force=req.force)
    except filter_repos.RepoError as e:
        raise HTTPException(502, "同步失败：%s" % e)
    # 同步完重新扫一遍，直接把最新列表回给前端
    ctx["filters"] = lootfilters.scan(ctx["game_dir"], ctx["mod"], user_dir)
    view = _lf_view(ctx, ctx["selection"])
    view["sync"] = got
    return view


@app.post("/api/player/lootfilters/copy")
async def player_lootfilters_copy(req: LootFilterCopyReq):
    """复制一份过滤器到玩家目录（照抄 ESR 的 `BtnCopyFilter_Click`）。

    ESR 会把**原档位一并带过去**（`s.Levels[copy.Id] = 原档位`），
    然后切到副本 —— 照抄。
    """
    ctx = _lf_scan(req.mod)
    src = _lf_find(ctx, req.filter_id)
    if src is None:
        raise HTTPException(400, "没有这个过滤器：%s" % (req.filter_id or ""))
    info, err = lootfilters.copy_to_user(src, ctx["user_dir"])
    if info is None:
        raise HTTPException(400, err or "复制失败")
    sel = ctx["selection"]
    # ★ 照抄 ESR：原过滤器记过档位的话，副本继承同一个档位。
    old_lv = (sel.get("levels") or {}).get(src["id"])
    if isinstance(old_lv, int) and not isinstance(old_lv, bool):
        sel["levels"][info["id"]] = old_lv
    sel["activeFilter"] = info["id"]
    _lf_save(ctx, sel)
    ctx["filters"] = lootfilters.scan(
        ctx["game_dir"], ctx["mod"], ctx["user_dir"])
    return _lf_view(ctx, sel)


@app.post("/api/player/lootfilters/remove")
async def player_lootfilters_remove(req: LootFilterRemoveReq):
    """删除一份过滤器（照抄 ESR 的 `BtnRemoveFilter_Click`）。

    ★ 硬约束：**只允许删 `user:` 类**。`shipped:` 删了下次启动 mod 又带回来，
      `repo:` 跟着仓库清单来去 —— 两种都拒绝（ESR 原版也是抛异常拒绝）。
      前端把这两类的「移除」按钮灰掉，服务端**再挡一次**。

    ★ 删完之后要清理 `selection.json` 里指向它的记录
      （照抄 ESR：`s.Levels.Remove(id)`；它是当前过滤器则 `ActiveFilter = ""`）。
    """
    ctx = _lf_scan(req.mod)
    info = _lf_find(ctx, req.filter_id)
    if info is None:
        raise HTTPException(400, "没有这个过滤器：%s" % (req.filter_id or ""))
    ok, err = lootfilters.remove_filter(info)
    if not ok:
        raise HTTPException(400, err or "删除失败")
    sel = ctx["selection"]
    sel["levels"].pop(info["id"], None)
    if (sel.get("activeFilter") or "") == info["id"]:
        sel["activeFilter"] = ""
    _lf_save(ctx, sel)
    ctx["filters"] = lootfilters.scan(
        ctx["game_dir"], ctx["mod"], ctx["user_dir"])
    return _lf_view(ctx, sel)


@app.get("/api/player/lootfilters/folder")
def player_lootfilters_folder(mod: str = ""):
    """过滤器页「打开目录」用的目录信息（玩家自建过滤器的存放处）。"""
    ctx = _lf_scan(mod)
    d = ctx.get("user_dir") or ""
    return {"ok": True, "path": d, "exists": bool(d) and os.path.isdir(d),
            "mod": ctx.get("mod") or ""}


# ==================== 配置文件编辑 ====================

@app.post("/api/open")
async def open_file(path: str, scope: Optional[str] = None, fresh: int = 0):
    """打开一个文件。

    ``fresh=1``：**别复用**已打开的同路径 tab，从磁盘重读一份新内容。
    前端在「新增/删除行、改表格格」这类会绕过 tab 的写盘之后用它，
    免得拿着旧行号去改 → 行索引越界。
    """
    if not os.path.isfile(path):
        raise HTTPException(404, f"文件不存在: {path}")
    try:
        tab_id, tab, reused = state.open_tab(path, scope, reuse=not fresh)
    except jsonconf.JsonParseError as e:
        raise HTTPException(400, f"JSON 语法错误：{e}")
    except Exception as e:
        raise HTTPException(500, f"{type(e).__name__}: {e}")
    # ★ `reused=true` = 这个文件本来就开着，直接切过去而不是新建。
    #   带着 `modified` 一起返回，前端才知道「你有未保存的编辑」并提示，
    #   **不覆盖**你正在编辑的内容。
    return {"tab_id": tab_id, "path": path, "name": os.path.basename(path),
            "fmt": tab.fmt, "kind": tab.kind, "data": tab.data(),
            "reused": reused, "modified": tab.modified}


@app.get("/api/tab/{tab_id}")
def get_tab(tab_id: str):
    tab = state.tab(tab_id)
    data = tab.data()
    # H6f：分组头（插件名/段名）译文（缓存内）。TOML 段名形如 `[a.b]`，
    # 翻译输入取**去掉方括号**的内层名字；JSON 分组名原样（多半未命中→原名）。
    for g in (data.get("groups") or []):
        sec = (g.get("section") or "").strip()
        inner = (sec[1:-1]
                 if len(sec) >= 2 and sec[0] == "[" and sec[-1] == "]" else sec)
        g["section_tr"] = _cached_name_tr(inner)
    return {"path": tab.path, "name": os.path.basename(tab.path),
            "fmt": tab.fmt, "kind": tab.kind, "modified": tab.modified,
            "data": data}


@app.post("/api/tab/{tab_id}/update")
async def update_entry(tab_id: str, req: UpdateReq):
    tab = state.tab(tab_id)

    # ---- JSON：按路径定点改写（F2：注释/缩进/键序全保留）----
    if isinstance(tab, JsonTab):
        if not req.path:
            raise HTTPException(400, "缺少值的路径")
        path = tuple(req.path)
        span_path = _resolve_json_path(tab.doc, path)
        if span_path is None:
            raise HTTPException(400, f"路径不存在：{path}")
        if req.value is None:
            raise HTTPException(400, "缺少新值")
        cur = _json_value_at(tab.doc, span_path)
        vt = jsonconf.vtype_of(cur)
        try:
            if vt in ("array", "object"):
                # 数组/对象：前端传的是 JSON 字面量文本（`["a", "b"]`）。
                # 原来这里一律走 coerce（只懂标量），数组会被当普通字符串塞回去，
                # 文件立刻变成非法 JSON —— 所以 JSON 配置以前干脆整篇标只读。
                new_val = json.loads(req.value) if isinstance(req.value, str) else req.value
            else:
                new_val = jsonconf.coerce(req.value, vt)
        except ValueError as e:
            raise HTTPException(400, "值格式不对：%s" % e)
        push_undo(tab)
        try:
            # set_value 支持任意值；set_scalar 只懂标量（数组会被渲染成 Python repr）
            tab.text = jsonconf.set_value(tab.doc, span_path, new_val)
        except KeyError as e:
            raise HTTPException(400, str(e))
        try:
            tab.doc = jsonconf.parse(tab.text, tab.path)
        except jsonconf.JsonParseError as e:
            tab.text = tab.undo_stack.pop()          # 回滚，别把文件写坏
            tab.doc = jsonconf.parse(tab.text, tab.path)
            raise HTTPException(400, f"改动后 JSON 非法，已回滚：{e}")
        tab.modified = True
        return {"ok": True, "data": tab.data()}

    # ---- TOML：行模型 ----
    if req.idx is None:
        raise HTTPException(400, "缺少行索引")
    if req.idx < 0 or req.idx >= len(tab.lines):
        raise HTTPException(400, "行索引越界")
    ln = tab.lines[req.idx]
    if ln.kind != "entry":
        raise HTTPException(400, "非选项行")
    push_undo(tab)
    if req.value is not None:
        raw = str(req.value)
        if ln.vtype == "array":
            # 数组渲染靠 `items`，只改 value 会被序列化丢弃（实测改动无效）
            if not cm.set_array(ln, raw):
                raise HTTPException(400, "数组格式不对：需要写成 [\"a\", \"b\"] 这样")
        else:
            # 字符串行：格子给玩家看的是**带引号的原文**，玩家照着连引号一起输
            # 进来很常见；这里已经知道该行是 string，再存一层引号就会被渲染成
            # `""5133-515""` —— 文件直接坏掉（2026-11-01 用户实测就是这么坏的）。
            if ln.vtype == "string":
                q = raw[:1]
                if len(raw) >= 2 and q in ("\"", "'") and raw[-1] == q:
                    raw = raw[1:-1]
            ln.value = raw
    if req.items is not None and ln.vtype == "array":
        ln.items = list(req.items)
    tab.modified = True
    return {"ok": True, "data": tab.data()}


def _resolve_json_path(doc, path):
    """把前端传来的路径对齐到文档里真实存在的 span 路径。

    数字段允许「字符串形式」（前端 JSON 里都变成字符串），这里归一化。
    """
    if path in doc.spans:
        return path
    alt = tuple(int(x) if isinstance(x, str) and x.isdigit() else x for x in path)
    return alt if alt in doc.spans else None


def _json_value_at(doc, path):
    node = doc.root
    for k in path:
        try:
            node = node[k]
        except (KeyError, IndexError, TypeError):
            return None
    return node


@app.post("/api/tab/{tab_id}/add")
async def add_entry(tab_id: str, req: AddEntryReq):
    tab = state.tab(tab_id)
    if isinstance(tab, JsonTab):
        raise HTTPException(400, "JSON 配置暂不支持新增键（避免破坏原文格式）")
    push_undo(tab)
    new_idx = cm.insert_entry(tab.lines, req.at_idx, req.key, req.value,
                              tab.fmt, req.comment or None)
    tab.modified = True
    return {"ok": True, "new_idx": new_idx, "data": tab.data()}


@app.post("/api/tab/{tab_id}/delete")
async def delete_entry(tab_id: str, req: DeleteReq):
    tab = state.tab(tab_id)
    if isinstance(tab, JsonTab):
        raise HTTPException(400, "JSON 配置暂不支持删除键")
    if req.idx < 0 or req.idx >= len(tab.lines):
        raise HTTPException(400, "行索引越界")
    push_undo(tab)
    cm.delete_entry(tab.lines, req.idx)
    tab.modified = True
    return {"ok": True, "data": tab.data()}


@app.post("/api/tab/{tab_id}/undo")
async def undo(tab_id: str):
    tab = state.tab(tab_id)
    if not tab.undo_stack:
        return {"ok": False, "msg": "无可撤销操作"}
    if isinstance(tab, JsonTab):
        tab.text = tab.undo_stack.pop()
        tab.doc = jsonconf.parse(tab.text, tab.path)
    else:
        tab.lines = tab.undo_stack.pop()
    tab.modified = True
    return {"ok": True, "data": tab.data()}


class TabSaveReq(BaseModel):
    """保存配置的请求。

    `allow_while_running=True` = 用户**在界面上显式点了「允许编辑」**。
    默认 False → 游戏在跑时照旧 409（老调用方零影响）。
    """

    allow_while_running: bool = False


@app.post("/api/tab/{tab_id}/save")
async def save_tab(tab_id: str, req: Optional[TabSaveReq] = None):
    tab = state.tab(tab_id)
    # ★ 2026-11-01（用户反馈「新增的条目一保存就没了」）：保存前先确认磁盘
    #   还是我们读进来的那一份。别的入口（新增/删除行、改表格格、导入配置包）
    #   会**绕过 tab** 直接写文件 —— 这时 tab 里的内容已经过时，拿它整份写回
    #   会把那些改动原样抹掉（实测：新增的 [buttons.9] 被整段删掉）。
    #   发现不一致就拒绝，并把这个 tab 重读成最新内容，让他再改一次。
    if tab.disk_sig is not None and _file_sig(tab.path) != tab.disk_sig:
        state.reload_tabs_for(tab.path)
        raise HTTPException(409, "文件在别处被改过（新增/删除行，或导入了配置包），"
                                 "继续保存会覆盖掉那些改动。已重新载入最新内容，请再改一次。")
    # ★ 2026-10-22（用户要求：只读横幅加「允许编辑」）：
    #   只放开**配置保存**这一条路径（dll/插件/快照那些写操作仍然一律拦住 ——
    #   那些写坏了是"插件不加载"，配置写坏了还能从备份找回来，风险等级不同）。
    allow = bool(getattr(req, "allow_while_running", False))
    # ⚠ 判断"游戏在跑"必须与 `_running_guard` **用同一个来源**（它用的是
    #   `gameproc.which_game_process()`）。用 `is_game_running()` 会在两者口径
    #   不一致时出现「用户点了允许、却仍被 409」—— 实测踩到（单测里直接复现）。
    running_hit = gameproc.which_game_process()
    forced = bool(allow and running_hit)
    if not forced:
        _running_guard("保存配置")
    note = ""
    if forced:
        # 先留一份**时间戳备份**：游戏占用下写盘可能失败，甚至写出半截文件。
        try:
            _d = os.path.join(DATA_DIR, "backups", "running-save")
            os.makedirs(_d, exist_ok=True)
            _base, _ext = os.path.splitext(os.path.basename(tab.path))
            _nm = "%s.%s%s" % (_base, time.strftime("%Y%m%d-%H%M%S"), _ext)
            shutil.copy2(tab.path, os.path.join(_d, _nm))
            note = ("游戏运行中写入：已先备份到 backups/running-save/%s" % _nm)
        except OSError as e:
            note = "游戏运行中写入：备份失败（%s）—— 已照常保存" % e
        # 审计：谁在什么时间强写了哪个文件
        try:
            with open(CLIENT_LOG, "a", encoding="utf-8") as f:
                f.write("[%s] 游戏运行中强制保存：%s\n"
                        % (time.strftime("%Y-%m-%d %H:%M:%S"), tab.path))
        except OSError:
            pass
    # .bak 首次备份（不覆盖已有）
    bak = tab.path + ".bak"
    if not os.path.exists(bak) and os.path.isfile(tab.path):
        try:
            shutil.copy2(tab.path, bak)
        except Exception:
            pass
    if isinstance(tab, JsonTab):
        text = tab.text
    else:
        text = cm.serialize(tab.lines, tab.meta.get("newline", "\n"),
                            tab.meta.get("trailing_newline", True))
    with open(tab.path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    tab.modified = False
    tab.disk_sig = _file_sig(tab.path)      # 刚写完，指纹跟上，免得下次误判
    tab.undo_stack.clear()
    out = {"ok": True, "bak": bak if os.path.exists(bak) else None,
           "data": tab.data()}
    if forced:
        # 让界面能如实告诉用户「这次是游戏运行中写的，备份在哪」
        out["forced_while_running"] = True
        out["note"] = note
    return out


@app.post("/api/tab/{tab_id}/save-as")
async def save_tab_as(tab_id: str, req: SaveAsReq):
    """另存为：把当前编辑内容写到新路径，并把标签页切换到新文件。"""
    tab = state.tab(tab_id)
    dst = (req.path or "").strip().strip('"')
    if not dst:
        raise HTTPException(400, "目标路径不能为空")
    parent = os.path.dirname(os.path.abspath(dst))
    if not os.path.isdir(parent):
        raise HTTPException(400, f"目标目录不存在：{parent}")

    bak = None
    if os.path.isfile(dst) and os.path.abspath(dst) != os.path.abspath(tab.path):
        bak = dst + ".bak"
        if not os.path.exists(bak):
            try:
                shutil.copy2(dst, bak)
            except Exception:
                bak = None

    if isinstance(tab, JsonTab):
        text = tab.text
    else:
        text = cm.serialize(tab.lines, tab.meta.get("newline", "\n"),
                            tab.meta.get("trailing_newline", True))
    try:
        with open(dst, "w", encoding="utf-8", newline="") as f:
            f.write(text)
    except OSError as e:
        raise HTTPException(500, f"写入失败：{e}")

    tab.path = dst
    tab.modified = False
    tab.disk_sig = _file_sig(dst)
    tab.undo_stack.clear()
    return {"ok": True, "path": dst, "name": os.path.basename(dst),
            "fmt": tab.fmt, "kind": tab.kind, "modified": False, "bak": bak,
            "data": tab.data()}


@app.post("/api/tab/{tab_id}/edit")
async def edit_entry(tab_id: str, req: EditEntryReq):
    """编辑选项名与注释（整块替换注释，可撤销）。"""
    tab = state.tab(tab_id)
    if isinstance(tab, JsonTab):
        raise HTTPException(400, "JSON 配置不支持改键名")
    if req.idx < 0 or req.idx >= len(tab.lines):
        raise HTTPException(400, "行索引越界")
    if tab.lines[req.idx].kind != "entry":
        raise HTTPException(400, "非选项行")
    new_key = req.key.strip()
    if not new_key:
        raise HTTPException(400, "选项名不能为空")

    push_undo(tab)
    cm.set_key(tab.lines, req.idx, new_key)
    _, removed, inserted = cm.set_entry_comment(tab.lines, req.idx, req.comment)
    new_idx = req.idx - removed + inserted
    tab.modified = True
    return {"ok": True, "new_idx": new_idx, "data": tab.data()}


@app.post("/api/tab/{tab_id}/writeback")
async def writeback_one(tab_id: str, req: WritebackReq):
    tab = state.tab(tab_id)
    if isinstance(tab, JsonTab):
        raise HTTPException(400, "JSON 配置不支持写回注释")
    if req.idx < 0 or req.idx >= len(tab.lines):
        raise HTTPException(400, "行索引越界")
    if tab.lines[req.idx].kind != "entry":
        raise HTTPException(400, "非选项行")
    if not cm.has_key_comment(tab.lines, req.idx):
        if push_undo(tab):
            cm.insert_key_comment(tab.lines, req.idx, req.text)
            tab.modified = True
    return {"ok": True, "data": tab.data()}


@app.post("/api/tab/{tab_id}/writeback-all")
async def writeback_all(tab_id: str, req: WritebackAllReq):
    tab = state.tab(tab_id)
    if isinstance(tab, JsonTab):
        raise HTTPException(400, "JSON 配置不支持写回注释")
    pushed = push_undo(tab)
    inserted = 0
    for item in req.items:
        idx = item["idx"]
        text = item.get("text", "")
        if 0 <= idx < len(tab.lines) and tab.lines[idx].kind == "entry":
            if not cm.has_key_comment(tab.lines, idx) and text.strip():
                cm.insert_key_comment(tab.lines, idx, text)
                inserted += 1
    if inserted:
        tab.modified = True
    elif pushed:
        tab.undo_stack.pop()      # 什么都没插入 → 撤掉这次无意义的快照
    return {"ok": True, "inserted": inserted, "data": tab.data()}


@app.post("/api/tab/{tab_id}/close")
async def close_tab(tab_id: str):
    tab = state.tabs.get(tab_id)
    if tab is not None and tab.modified:
        raise HTTPException(409, "有未保存修改")
    state.close_tab(tab_id)
    return {"ok": True}


@app.post("/api/tab/{tab_id}/force-close")
async def force_close_tab(tab_id: str):
    state.close_tab(tab_id)
    return {"ok": True}


@app.post("/api/tmp/clean")
async def clean_tmp(older_than_days: int = 0):
    """清理临时目录（`.tmp_upload` / `.tmp_import` / zip 解压残留）。

    2026-10-07 用户反馈：数据目录已经 1.1 GB，其中 `.tmp_upload` 堆了
    56 MB —— 那是历次「上传 dll / zip 导入」留下的**副本**，导入早就完成了，
    文件却没人删。`versions` 561 MB + `backups` 447 MB 之外，这是纯垃圾。

    `older_than_days=0` 表示**全清**（设置页按钮走这条）；大于 0 时只删
    超过该天数的（启动自检走这条，避免删掉正在导入的文件）。

    遍历 `_tmp_clean_dirs()`（单一来源）：三处清理**同一份清单**，
    与 `/api/tmp/usage` 的统计口径也一致。目录名写死在 `_tmp_clean_dirs()`
    里，**不接受任何外部传入的路径** —— 绝不碰库本体与档案。
    """
    days = max(0, int(older_than_days or 0))
    removed, freed, kept = 0, 0, 0
    for root in _tmp_clean_dirs():
        if not os.path.isdir(root):
            continue
        for name in os.listdir(root):
            p = os.path.join(root, name)
            # 用 `_tmp_age_days`（目录取内层最新文件）而不是 `st.st_mtime` ——
            # 目录 mtime 会被写入刷新，会导致旧目录永远清不掉。
            if days and _tmp_age_days(p) < days:
                kept += 1
                continue
            try:
                if os.path.isdir(p) and not os.path.islink(p):
                    freed += _dir_size(p)
                    shutil.rmtree(p)
                else:
                    freed += os.path.getsize(p)
                    os.remove(p)
                removed += 1
            except OSError:
                # 删不掉就跳过，不让一次清理失败整个接口报错
                kept += 1
    return {"ok": True, "removed": removed, "kept": kept,
            "freed_bytes": freed,
            "freed_mb": round(freed / 1048576.0, 1)}


@app.post("/api/tmp/usage")
async def tmp_usage():
    """每个临时目录各占多少（设置页显示「可清理」多少）。

    遍历 `_tmp_clean_dirs()`（单一来源）—— 统计口径与三处清理口径一致，
    不会再出现「清得掉但统计里看不见」或反过来的错位。
    """
    out = {}
    for label, root in zip(TMP_CLEAN_LABELS, _tmp_clean_dirs()):
        out[label] = {
            "path": root,
            "files": len(os.listdir(root)) if os.path.isdir(root) else 0,
            "bytes": _dir_size(root) if os.path.isdir(root) else 0,
        }
    out["total_bytes"] = sum(v["bytes"] for v in out.values())
    out["total_mb"] = round(out["total_bytes"] / 1048576.0, 1)
    return out


@app.post("/api/cache/clear")
async def clear_cache():
    """工具菜单 / 设置页：清空翻译缓存（下轮翻译重新请求引擎）。

    `cleared` 取**内存缓存的条数**（也就是界面显示的那个数），磁盘文件只作兜底 ——
    曾经数的是磁盘文件，于是界面上写着「缓存 2 条」、点清空却提示「删掉 0 条」，
    用户会以为没清掉。

    ⚠️ 兜底那次读盘必须走 `state.translator.cache_path`，**不能读模块级
    `CACHE_PATH` 常量**：写盘走的是 translator 实例的 `cache_path`，读盘却读常量
    → **读写不同源**。平时看不出问题（两者同值），但测试为了隔离会把
    `translator.cache_path` 指向临时目录、而常量还指着**用户真实缓存**，
    于是「清空」会去数（读）用户真实数据并把它当"清掉 N 条"报出来 ——
    断言数字随用户数据飘，且属于「本项目不该有的读用户真实数据」那一类。
    （2026-10-08 定位；当天同一条线上还发生过一次"拿测试里的假数据
    当成用户真实数据"的误判，两者是同一类问题。）
    """
    cleared = 0
    try:
        cleared = len(state.translator.cache or {})
        if not cleared:
            cache = _load_json(state.translator.cache_path, {})
            cleared = len(cache) if isinstance(cache, dict) else 0
        state.translator.clear_cache()
        return {"ok": True, "cleared": cleared,
                "cache_count": len(state.translator.cache or {})}
    except Exception as e:
        return {"ok": False, "cleared": 0, "error": str(e)}


# ==================== 作用范围（G 节） ====================

def _scope_brief(s):
    """范围摘要（插件数 / 是否有独立配置 / 模组元信息）—— 含 A6 模组层标记。"""
    d = s.to_dict()
    pm = PluginManager(s.path)
    try:
        pl = pm.scan()
        d["plugin_total"] = len(pl)
        d["plugin_enabled"] = sum(1 for p in pl if p.enabled)
        d["plugin_disabled"] = len(pl) - d["plugin_enabled"]
    except Exception:
        d["plugin_total"] = d["plugin_enabled"] = d["plugin_disabled"] = 0
    cfg = os.path.join(s.path, "config", "d2rloader.toml")
    d["has_own_config"] = os.path.isfile(cfg)
    d["config_count"] = len(pm.available_configs())
    d["patch_count"] = len(pm.available_patches())
    meta = os.path.join(s.path, "metadata.json")
    d["metadata"] = _load_json(meta, None) if os.path.isfile(meta) else None
    d["valid"], d["missing"], d["warnings"] = scope_mod.validate_scope(s.path)
    return d


@app.get("/api/scopes")
def list_scopes():
    lst, game = state.scope_list()
    s, _, _ = state.find_scope(None)
    return {
        "configured": bool(lst),
        "game_dir": game,
        "current": s.key if s else None,
        "scopes": [_scope_brief(x) for x in lst],
    }


@app.post("/api/scopes/current")
async def set_current_scope(req: ScopeKeyReq):
    lst, _ = state.scope_list()
    if not any(x.key == req.key for x in lst):
        raise HTTPException(404, f"作用范围不存在：{req.key}")
    state.settings["current_scope"] = req.key
    state.save()
    s, _, _ = state.find_scope(req.key)
    return {"ok": True, "current": s.key}


@app.post("/api/scopes/discover")
async def discover_scopes(req: DiscoverReq):
    """探测任意游戏目录下的全部范围（不改设置，供用户先看再确认）。"""
    game = scope_mod.normalize_game_dir(req.game_dir or "")
    if not game or not os.path.isdir(game):
        return {"ok": False, "game_dir": game,
                "msg": "目录不存在", "scopes": []}
    lst = scope_mod.discover(game)
    return {"ok": True, "game_dir": game,
            "loader_files": {f: os.path.isfile(os.path.join(game, f))
                             for f in versioning.LOADER_FILES},
            "scopes": [_scope_brief(x) for x in lst]}


@app.get("/api/scopes/validate")
def validate_scope_path(path: str):
    """校验任意目录是不是一个可用的作用范围（兼容「填游戏目录」的旧习惯）。"""
    sc = _legacy_scope(path)
    if sc is None:
        return {"ok": False, "missing": ["目录不存在"], "warnings": [],
                "scope": None}
    ok, missing, warns = scope_mod.validate_scope(sc.path)
    return {"ok": ok, "missing": missing, "warnings": warns,
            "scope": sc.to_dict()}


# ==================== 版本联动（A 节） ====================

def _runtime_all(scopes):
    """扫描**全部范围**的 `logs/`，收集各层自报的运行时版本，按日志时间倒序。

    为什么不能只看当前范围：实测 loader 在模组激活时会把日志写进
    `Mods\\<模组>\\d2rloader\\logs\\`，全局那份主日志**不更新**。
    只看当前范围就会出现「切到模组后版本显示为未知」。
    """
    out = []
    for s in scopes:
        try:
            rt = versioning.read_runtime_version(s.path)
        except Exception:
            continue
        if rt.get("version") or rt.get("core_version"):
            out.append({"scope_key": s.key, "scope_label": s.label,
                        "version": rt.get("version"),
                        "core_version": rt.get("core_version"),
                        "source": rt.get("source"), "at": rt.get("mtime"),
                        "evidence": rt.get("evidence")})
    out.sort(key=lambda x: x.get("at") or 0, reverse=True)
    return out


def _mod_version_entry(s, running):
    """A6：把模组声明的所需 loader 版本与实际运行版本比对。

    数据源：`<范围>\\metadata.json` 的 `d2rloader.version`。
    实测（2026-10-05）：NewWang 0.5.11 声明 `1.2.0`，而实际运行 `1.3.1-beta`
    → **数字段不一致，真的对不上**（不是「构建时忘了改版本号」那种假警报）。
    Eastern_Sun_Resurrected 没有 metadata.json → 「未声明」，不当作错误。
    """
    meta = _load_json(os.path.join(s.path, "metadata.json"), None) or {}
    base = {"scope_key": s.key, "scope_label": s.label, "mod_name": s.mod_name,
            "mod_version": (meta.get("metadata") or {}).get("modVersion"),
            "has_metadata": bool(meta)}
    d2 = meta.get("d2rloader")
    declared = d2.get("version") if isinstance(d2, dict) else None
    if not declared:
        base.update({"declared": None, "running": running, "status": "undeclared",
                     "msg": "未声明所需版本（不当作错误）"})
        return base
    if not running:
        base.update({"declared": declared, "running": None, "status": "unknown",
                     "msg": "运行版本未识别，暂时无法比对"})
        return base
    ok, msg = versioning.versions_match(declared, running)
    base.update({"declared": declared, "running": running,
                 "status": "match" if ok else "mismatch", "msg": msg})
    return base


def _detect_version():
    """A1 双源版本识别。返回 `(v, s, lst, game, rts)`。

    抽成函数是为了让「预演还原」（E6）与版本页共用同一套识别逻辑 ——
    两处各写一遍必然分叉，实测已经被这类分叉咬过一次。
    """
    game = state.game_root()
    s, lst, _ = state.find_scope(None)
    if s is None and not game:
        return None, None, [], None, []

    # 运行时证据取自「日志最新」的那个范围，而不是当前选中的范围
    rts = _runtime_all(lst)
    scope_root = s.path if s else os.path.join(game, scope_mod.SCOPE_DIRNAME)
    if rts:
        newest = next((x for x in lst if x.key == rts[0]["scope_key"]), None)
        if newest is not None:
            scope_root = newest.path

    v = versioning.detect_version(game or os.path.dirname(s.path),
                                  scope_root=scope_root,
                                  loader_dir=game or None)
    return v, s, lst, game, rts


@app.get("/api/version")
def get_version():
    """A1 双源版本识别 + A6 各模组版本标记 + 「当前装的是哪份档案」。"""
    v, s, lst, game, rts = _detect_version()
    if v is None:
        return {"configured": False}

    ident = statepack.identify_installed(DATA_DIR, game) if game else \
        {"matched": [], "current": {}}
    base_ok = bool(os.path.isdir(statepack.baselines_dir(
        DATA_DIR, statepack._safe(s.key)))) if s else False
    running = v.get("effective")
    mods = [_mod_version_entry(x, running) for x in lst if not x.is_global]
    return {
        "configured": True,
        "game_dir": game,
        "scope": s.to_dict() if s else None,
        "version": v,
        "runtime_sources": rts,
        "mod_versions": mods,
        "mismatched_mods": [m for m in mods if m["status"] == "mismatch"],
        "installed_pack": (ident.get("matched") or [None])[0],
        "current_files": ident.get("current"),
        "has_baseline": base_ok,
        "game_running": gameproc.is_game_running(),
        "scopes": [_scope_brief(x) for x in lst],
    }


@app.get("/api/version/installed")
def installed_packs():
    """把当前安装态与全部档案做哈希比对，供档案列表标出「当前使用中」。"""
    game = state.game_root()
    if not game:
        return {"matched": [], "current": {}}
    return statepack.identify_installed(DATA_DIR, game)


# ==================== 完整状态包（A2/A3/A4/A11/A12/A13） ====================

@app.get("/api/statepacks")
def list_state_packs():
    packs = statepack.list_state_packs(DATA_DIR)
    autos = [p for p in packs if p.get("kind") == statepack.KIND_AUTO]
    states = [p for p in packs if p.get("kind") != statepack.KIND_AUTO]
    game = state.game_root()
    ident = statepack.identify_installed(DATA_DIR, game) if game else {"matched": []}
    cur_paths = {os.path.abspath(p["path"]) for p in ident.get("matched", [])}
    # H8：每份档案带上名称是否可用（label 坏掉的档案在界面上给「改名」入口）
    for p in states + autos:
        ok, issue = statepack.validate_label(p.get("label") or p.get("dir_name"))
        p["label_ok"] = ok
        p["label_issue"] = None if ok else issue
    for p in states:
        p["in_use"] = os.path.abspath(p["path"]) in cur_paths
    return {"packs": states, "auto": autos, "data_dir": DATA_DIR,
            "versions_dir": statepack.versions_dir(DATA_DIR)}


@app.post("/api/statepacks/create")
async def create_state_pack(req: CreatePackReq):
    """A2 建一份**完整状态包**：三件套 ＋ 全部范围内的配置层与插件。"""
    _running_guard("建立版本档案")
    game = state.game_root()
    lst, _ = state.scope_list()
    if not game or not lst:
        raise HTTPException(400, "尚未配置游戏目录，或没有发现任何作用范围")
    s, _, _ = state.find_scope(None)
    # scope_keys 语义：None = 全部范围（默认成套建档）；[] = 一个都不选
    scopes = list(lst) if req.scope_keys is None else \
        [x for x in lst if x.key in set(req.scope_keys)]
    if not scopes:
        raise HTTPException(400, "选中的作用范围为空")
    # H8：建档前校验 label（不合法 → 400 可读原因，而不是静默造目录）
    if req.label:
        ok, reason = statepack.validate_label(req.label)
        if not ok:
            raise HTTPException(400, reason)
    try:
        m = statepack.create_state_pack(
            DATA_DIR, game, scopes, label=req.label, note=req.note,
            loader_dir=game)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(500, f"建档失败：{e}")
    return {"ok": True, "manifest": m,
            "packs": statepack.list_state_packs(DATA_DIR)}


@app.post("/api/statepacks/detail")
async def state_pack_detail(req: PackPathReq):
    """看一份档案的清单，并**校验内容是否被篡改/缺失**。"""
    p = req.path
    if not os.path.isdir(p):
        raise HTTPException(404, "档案目录不存在")
    m = statepack.read_manifest(p)
    if not m:
        raise HTTPException(400, "不是有效的档案（缺少 manifest.json）")
    return {"ok": True, "manifest": m, "verify": statepack.verify_pack(p)}


@app.post("/api/statepacks/plan-switch")
async def plan_switch(req: PlanSwitchReq):
    """A11 切换前差异清单 + A12 悬空引用预警（**只看不动**）。"""
    game = state.game_root()
    lst, _ = state.scope_list()
    if not game:
        raise HTTPException(400, "尚未配置游戏目录")
    if not os.path.isdir(req.path):
        raise HTTPException(404, "档案目录不存在")

    diff = statepack.diff_pack(game, lst, req.path)
    m = statepack.read_manifest(req.path) or {}
    keys = req.scope_keys
    if keys is not None:
        diff["scopes"] = {k: v for k, v in diff.get("scopes", {}).items()
                          if k in set(keys)}

    # A12：切换后会不会出现「引用了不存在的插件」。
    # 必须拿**档案里那份**配置来判（档案内 `scopes/<key>/` 就是一个真实范围目录），
    # 用当前目录判就答非所问了。
    dangling = {}
    for key in (diff.get("scopes") or {}):
        pack_scope = _pack_scope_dir(req.path, key)
        if not os.path.isdir(pack_scope):
            continue
        try:
            d = statepack.dangling_refs(pack_scope, _present_ids(pack_scope))
        except Exception as e:
            dangling[key] = {"error": f"{type(e).__name__}: {e}"}
            continue
        if d["load_order"]["dangling"] or d["bindings"]["dangling"]:
            dangling[key] = d

    return {
        "ok": True,
        "manifest": {k: m.get(k) for k in
                     ("kind", "label", "note", "created_at", "totals", "version")},
        "diff": diff,
        "dangling": dangling,
        "game_running": gameproc.is_game_running(),
        "will_auto_backup": True,        # A13
        "restore_loader": req.restore_loader,
    }


def _pack_scope_dir(pack_dir, scope_key):
    """档案里某个范围的目录。

    完整状态包：`<pack>/scopes/<key>/`；单范围快照：`<pack>/content/`。
    """
    p = os.path.join(pack_dir, "scopes", statepack._safe(scope_key))
    if os.path.isdir(p):
        return p
    return os.path.join(pack_dir, "content")


def _present_ids(scope_dir):
    """一个范围目录里「存在的插件 id」全集。

    取 `scan()` 得到的 plugin_id / stem，再补上去 `d2rl-` 前缀的归一化名
    （`load_order` 与 `bindings` 里两种写法都出现过），另把配置文件名也当候选
    —— 这与 `PluginManager.infer_plugin_id()` 的可信来源保持一致。
    """
    ids = set()
    try:
        pm = PluginManager(scope_dir)
        for p in pm.scan():
            for v in (p.plugin_id, p.stem, normalize_name(p.stem)):
                if v:
                    ids.add(v)
        for fn in pm.available_configs() + pm.available_patches():
            stem = os.path.splitext(fn)[0]
            ids.add(stem)
            ids.add(normalize_name(stem))
    except Exception:
        pass
    return ids


@app.post("/api/statepacks/switch")
async def switch_state_pack(req: SwitchReq):
    """A3 一键成套切换（默认＝三件套 ＋ 全部范围一起切，含插件）。

    A13 安全网在引擎里：**动任何文件之前**先自动存档一份当前完整状态，
    存档失败就中止，不会出现「切到一半」。
    """
    _running_guard("切换版本")
    game = state.game_root()
    lst, _ = state.scope_list()
    if not game or not lst:
        raise HTTPException(400, "尚未配置游戏目录，或没有发现任何作用范围")
    if not os.path.isdir(req.path):
        raise HTTPException(404, "档案目录不存在")

    try:
        r = statepack.restore_pack(
            DATA_DIR, req.path, game, lst,
            restore_loader_files=req.restore_loader,
            scope_keys=req.scope_keys)
    except OSError as e:
        raise HTTPException(500, f"切换失败：{e}")
    state._pm_cache.clear()
    r["ok"] = bool(r.get("ok"))
    r["packs"] = statepack.list_state_packs(DATA_DIR)
    return r


@app.post("/api/statepacks/delete")
async def delete_state_pack(req: PackPathReq):
    p = req.path
    if not os.path.isdir(p):
        raise HTTPException(404, "档案目录不存在")
    try:
        base = os.path.abspath(statepack.versions_dir(DATA_DIR))
        if not os.path.abspath(p).startswith(base):
            raise HTTPException(400, "只能删除版本档案目录下的内容")
    except HTTPException:
        raise
    ok = statepack.delete_pack(p)
    return {"ok": ok, "packs": statepack.list_state_packs(DATA_DIR)}


@app.post("/api/statepacks/rename")
async def rename_state_pack(req: RenamePackReq):
    """H8：给一份档案改名（目录 + manifest）。守卫对齐 delete 端点。"""
    _running_guard("重命名版本档案")
    p = req.path
    if not os.path.isdir(p):
        raise HTTPException(404, "档案目录不存在")
    try:
        base = os.path.abspath(statepack.versions_dir(DATA_DIR))
        if not os.path.abspath(p).startswith(base):
            raise HTTPException(400, "只能改版本档案目录下的内容")
    except HTTPException:
        raise
    try:
        r = statepack.rename_pack(p, req.label)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(500, f"改名失败：{e}")
    r["packs"] = statepack.list_state_packs(DATA_DIR)
    return r


@app.get("/api/history")
def get_history(limit: int = 50):
    return {"history": statepack.read_history(DATA_DIR, limit)}


@app.post("/api/statepacks/note")
async def set_pack_note(req: PackNoteReq):
    """I3：改一份档案的备注（独立于 label）。`note` 为空串 = 清除。

    守卫对齐既有 `rename`/`delete`（路径必须以 `versions/` 为前缀）；
    写操作先过 `_running_guard`；`ValueError → 400` 可读中文。
    成功后回带 `packs`（前端可少一次请求）。
    """
    _running_guard("修改档案备注")
    p = req.path
    if not os.path.isdir(p):
        raise HTTPException(404, "档案目录不存在")
    base = os.path.abspath(statepack.versions_dir(DATA_DIR))
    if not os.path.abspath(p).startswith(base):
        raise HTTPException(400, "只能改版本档案目录下的内容")
    try:
        r = statepack.set_note(p, req.note)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(500, f"写备注失败：{e}")
    r["packs"] = statepack.list_state_packs(DATA_DIR)
    return r


@app.get("/api/mods")
def list_mods():
    """I5：列 `Mods\\` 下**全部目录**（不论有没有 `d2rloader\\`）+ 当前 `default_mod`。

    与 `scopes.discover()` 的区别：这里**不按 `d2rloader\\` 过滤** —— 没有独立配置的
    模组也是合法的 `default_mod`；`has_scope` 只作为前端联动线索。
    """
    game = state.game_root()
    out = {"configured": bool(game), "game_dir": game or "", "mods_dir": "",
           "mods": [], "default_mod": None}
    if not game:
        return out
    mods_dir = os.path.join(game, scope_mod.MODS_DIRNAME)
    out["mods_dir"] = mods_dir
    out["default_mod"] = plugin_manager.read_default_mod(
        _global_d2rloader_toml(game))
    if os.path.isdir(mods_dir):
        try:
            names = sorted(
                (n for n in os.listdir(mods_dir)
                 if os.path.isdir(os.path.join(mods_dir, n))
                 and not n.startswith(".")
                 and n != modwall.BACKUP_DIRNAME),   # ★ 备份根不是 mod
                key=lambda s: s.lower())
        except OSError:
            names = []
        for n in names:
            has_scope = os.path.isdir(
                os.path.join(mods_dir, n, scope_mod.SCOPE_DIRNAME))
            out["mods"].append({"name": n, "path": os.path.join(mods_dir, n),
                                "has_scope": has_scope,      # 供联动用
                                "scope_key": n if has_scope else None})
    return out


@app.post("/api/mods/default")
async def set_mod_default(req: ModReq):
    """I5：写全局 `d2rloader.toml` 的 `[d2rloader]` 段 `default_mod`（行级改值）。

    `mod=""` = 不启用（只把该行值清空，行与注释保留）。
    """
    # ★ 2026-10-22：**先校验输入，再查游戏状态**。
    #   下面这些都是纯读取（找 game_root / toml / 目录是否存在），不碰文件 ——
    #   顺序反了会出现「名字填错了，却被告知『请先退出游戏』」：
    #   用户按提示退了游戏再试，还是「模组名不合法」（实测：exe 验收里
    #   游戏在跑时，两条「非法模组名被拒」直接变成 409，看着像回归）。
    game = state.game_root()
    if not game:
        raise HTTPException(400, "尚未配置游戏目录")
    toml = _global_d2rloader_toml(game)
    if not toml:
        raise HTTPException(400, "找不到全局 d2rloader.toml")
    mod = (req.mod or "").strip()
    if mod:
        if any(c in mod for c in ("/", "\\")) or mod in (".", ".."):
            raise HTTPException(400, "模组名不合法")
        if mod == modwall.BACKUP_DIRNAME:
            raise HTTPException(400, "_launcher_backups 是备份目录，不是模组")
        if not os.path.isdir(os.path.join(game, scope_mod.MODS_DIRNAME, mod)):
            raise HTTPException(400, f"Mods\\ 下没有模组：{mod}")
    _running_guard("修改默认模组")     # ← 只有真要写盘时才查游戏
    try:
        r = plugin_manager.set_default_mod(toml, mod)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(500, f"写入失败：{e}")
    # ★ 2026-11-08：`default_mod` 才是 D2RLoader **真正加载**的 mod，模组页的
    #   「主 mod」（`modwall.main`）必须是同一个。以前两者各改各的：玩家在顶部栏
    #   换了主 mod，模组页还在往旧主 mod 里叠加 —— 状态显示「已部署」、点部署什么
    #   也不写、游戏里当然也看不到变化（用户 2026-11-08 报的坑）。
    #   这里跟着切；新 mod 没有 data 根（纯 LootFilter 之类）就不同步，免得选不上。
    mw = None
    if mod:
        try:
            st = modwall.load_state(DATA_DIR)
            old = st.get("main") or ""
            if old != mod and modwall.data_root_of(
                    modwall.main_mod_dir(game, mod))[0]:
                old_n = len(modwall.peek_ledger(st, old)["files"]) if old else 0
                modwall.set_main(st, mod)
                modwall.save_state(DATA_DIR, st)
                mw = {"main": mod, "switched_from": old, "from_files": old_n}
        except OSError:
            mw = None
    return {"ok": True, "modwall": mw, **r}


# ==================== 单范围快照（E 节） ====================

@app.get("/api/snapshots")
def list_snapshots(scope: Optional[str] = None):
    lst, _ = state.scope_list()
    s, _, _ = state.find_scope(scope)
    out = statepack.list_snapshots(DATA_DIR, None)
    return {"snapshots": out,
            "current": s.key if s else None,
            # 必须与 /api/scopes 同构：裸 to_dict() 没有 plugin_total/enabled，
            # 前端按同一套字段渲染会显示成 0/0（已实测踩到）。
            "scopes": [_scope_brief(x) for x in lst],
            "snapshots_dir": statepack.snapshots_dir(DATA_DIR)}


@app.post("/api/snapshots/create")
async def create_snapshot(req: SnapshotCreateReq):
    """E1/E2 建一份**单范围**快照（只含该模组自带的 d2rloader 配置层）。

    E4：启停状态随快照走 —— 插件启停是靠文件名后缀体现的，归档时天然带上。
    """
    _running_guard("建立快照")
    s, _, _ = state.find_scope(req.scope)
    if s is None:
        raise HTTPException(400, "尚未配置游戏目录 / 没有可用的作用范围")
    m = statepack.create_snapshot(DATA_DIR, s, label=req.label, note=req.note)
    return {"ok": True, "manifest": m,
            "snapshots": statepack.list_snapshots(DATA_DIR, None)}


@app.post("/api/snapshots/plan-restore")
async def plan_restore_snapshot(req: PackPathReq):
    """E6 失效预警：快照里的插件/配置在当前环境下还能不能用（只看不动）。"""
    if not os.path.isdir(req.path):
        raise HTTPException(404, "快照目录不存在")
    m = statepack.read_manifest(req.path)
    if not m:
        raise HTTPException(400, "不是有效的快照")
    key = m.get("scope_key")
    s, lst, _ = state.find_scope(key)
    warns = []
    if s is None:
        warns.append(f"快照所属范围「{key}」当前不存在"
                     "（模组可能已删除或改名），还原会重建该目录。")
    content = os.path.join(req.path, "content")
    missing = []
    if os.path.isdir(content):
        for root, _dirs, files in os.walk(content):
            for fn in files:
                rel = os.path.relpath(os.path.join(root, fn), content)
                if s is not None and not os.path.isfile(
                        os.path.join(s.path, rel.replace("/", os.sep))):
                    missing.append(rel.replace("\\", "/"))
    return {"ok": True, "manifest": m, "scope": s.to_dict() if s else None,
            "warnings": warns, "absent_now": sorted(missing)[:200],
            "absent_total": len(missing),
            **_snapshot_version_check(s),
            "game_running": gameproc.is_game_running(),
            "will_auto_backup": True}


def _snapshot_version_check(s):
    """E6 失效预警：该快照所属模组**声明的** loader 版本 vs 当前**实际**版本。

    快照还原不碰三件套（`restore_loader_files=False`），所以「即将实装的运行版本」
    就是当前已装版本 —— 但插件的 API 分代际，声明与实际不一致仍会被拒绝加载。
    未声明版本的模组跳过此项检查并明确注明（不是当作通过）。
    """
    v, _cs, _lst, _game, _rts = _detect_version()
    running = (v or {}).get("effective")
    if s is None:
        return {"declared": None, "running": running, "version_status": "unknown",
                "version_msg": "快照所属范围当前不存在，无法比对版本"}
    e = _mod_version_entry(s, running)
    st, dec = e.get("status"), e.get("declared")
    if st == "match":
        msg = f"模组声明需要 {dec}，当前实际 {running} —— 一致"
    elif st == "mismatch":
        msg = (f"⚠️ 此快照所属模组声明需要 {dec}，当前实际是 {running} —— 不一致，"
               "模组插件可能被拒绝加载（日志里会有 plugin refused）")
    elif st == "undeclared":
        msg = "该模组未声明所需 loader 版本 —— 跳过此项检查（不代表兼容）"
    else:
        msg = "运行版本未识别，暂时无法比对"
    return {"declared": dec, "running": running, "version_status": st,
            "version_msg": msg}


@app.post("/api/snapshots/restore")
async def restore_snapshot(req: PackPathReq):
    """E3 一键还原（还原前**自动另存**一份当前状态，失败即中止）。"""
    _running_guard("还原快照")
    if not os.path.isdir(req.path):
        raise HTTPException(404, "快照目录不存在")
    m = statepack.read_manifest(req.path)
    if not m:
        raise HTTPException(400, "不是有效的快照")
    game = state.game_root()
    lst, _ = state.scope_list()
    r = statepack.restore_pack(DATA_DIR, req.path, game, lst,
                               restore_loader_files=False)
    state._pm_cache.clear()
    r["ok"] = bool(r.get("ok"))
    return r


@app.post("/api/snapshots/delete")
async def delete_snapshot(req: PackPathReq):
    if not os.path.isdir(req.path):
        raise HTTPException(404, "快照目录不存在")
    base = os.path.abspath(statepack.snapshots_dir(DATA_DIR))
    if not os.path.abspath(req.path).startswith(base):
        raise HTTPException(400, "只能删除快照目录下的内容")
    ok = statepack.delete_pack(req.path)
    return {"ok": ok, "snapshots": statepack.list_snapshots(DATA_DIR, None)}


# ==================== M 节：合并端点 /api/packs/*（2026-10-31） ====================
#
# ## 为什么是「分派器」而不是新写一套
#
# 「完整状态包」与「单范围快照」的**存储逻辑早就同一套**（`statepack.py`：
# 共用 `_copy_scope` / `_write_manifest` / `verify_pack` / 同一个 manifest schema，
# 只是 `kind` 不同）。重复只发生在**端点命名**与前端两个页面：
#   · 切换 vs 还原 —— 同一个 `restore_pack()`，只是 `restore_loader_files` 不同；
#   · 改名 vs 备注 —— 都是写 manifest，只是字段不同。
#
# 所以这里的每个 `/api/packs/*` 都只是**按 kind 分派**给已有端点函数，
# 一行业务逻辑都不复制 —— 「新旧等价」是**结构性保证**，不是靠人工对齐维持。
# 旧 13 个端点**全部保留**（绞杀者模式）：前端切过去、三链全绿后才删。

class PacksCreateReq(BaseModel):
    mode: str = "full"                  # full＝完整环境 / scope＝单范围快照
    label: Optional[str] = None
    note: Optional[str] = None
    scope: Optional[str] = None         # mode=scope 时用（None = 当前范围）
    scope_keys: Optional[list] = None   # mode=full 时用（None = 全部范围）


class PacksApplyReq(BaseModel):
    path: str
    scope_keys: Optional[list] = None
    restore_loader: bool = True


class PacksMetaReq(BaseModel):
    path: str
    label: Optional[str] = None         # None = 不改
    note: Optional[str] = None          # None = 不改（空串 = 清除）


def _packs_roots():
    """两个合法根目录：`versions/`（完整档案）与 `snapshots/`（单范围快照）。"""
    return [os.path.abspath(statepack.versions_dir(DATA_DIR)),
            os.path.abspath(statepack.snapshots_dir(DATA_DIR))]


def _is_snapshot_path(path):
    """在 `snapshots/` 下 = 单范围快照；否则按完整档案处理。

    ⚠ 判据必须用**路径**，不能只看 manifest 的 `kind`：还原/切换前的自动存档
    （`KIND_AUTO`）也落在 `snapshots/` 下，它属于"快照"这一类的行为。
    """
    base = os.path.abspath(statepack.snapshots_dir(DATA_DIR))
    ap = os.path.abspath(path)
    return ap == base or ap.startswith(base + os.sep)


def _packs_guard(path):
    """写操作前校验：路径必须落在 versions/ 或 snapshots/ 之内。

    旧端点是分开守的（delete/rename/note 只认 versions/，delete_snapshot 只认
    snapshots/）；合并端点必须同时认两处，否则改不了快照。
    """
    ap = os.path.abspath(path)
    for base in _packs_roots():
        if ap == base or ap.startswith(base + os.sep):
            return
    raise HTTPException(400, "只能操作版本档案或快照目录下的内容")


def _packs_all(scope=None):
    """合并列表：**直接复用两个旧列表端点的输出**，字段因此天然一致。

    顺序按 `created_at` 倒序（两类混排），前端按 `kind` 分组显示即可。
    """
    full = list_state_packs()
    snap = list_snapshots(scope)
    items = (list(full.get("packs") or [])
             + list(full.get("auto") or [])
             + list(snap.get("snapshots") or []))
    items.sort(key=lambda x: x.get("created_at") or "", reverse=True)
    # 分类计数按 **kind**，不按目录 —— 因为"还原/切换前的自动存档"（kind=auto）
    # **两个目录都可能落**：单范围还原落在 snapshots/ 下、成套切换落在 versions/ 下。
    # 按目录数会让"换了快照"时 auto 数不变、snapshot 数 +1（2026-10-31 测试实测踩到）。
    kinds = [p.get("kind") for p in items]
    return {
        "packs": items,
        "current": snap.get("current"),
        "scopes": snap.get("scopes") or [],
        "dirs": {"versions": full.get("versions_dir"),
                 "snapshots": snap.get("snapshots_dir")},
        "counts": {"full": sum(1 for k in kinds if k in ("state", "loader")),
                   "auto": sum(1 for k in kinds if k == "auto"),
                   "snapshot": sum(1 for k in kinds if k == "snapshot")},
    }


@app.get("/api/packs")
def packs_list(scope: Optional[str] = None):
    """列全部档案（完整环境 + 单范围快照），每项带 `kind` 供前端分组。"""
    return _packs_all(scope)


@app.post("/api/packs/create")
async def packs_create(req: PacksCreateReq):
    """建档案：`mode=full` → 完整环境（全部/选定范围）；`mode=scope` → 单范围快照。"""
    mode = (req.mode or "full").strip().lower()
    if mode == "scope":
        r = await create_snapshot(SnapshotCreateReq(
            scope=req.scope, label=req.label, note=req.note))
    elif mode == "full":
        r = await create_state_pack(CreatePackReq(
            label=req.label, note=req.note, scope_keys=req.scope_keys))
    else:
        raise HTTPException(400, "mode 只能是 full 或 scope")
    r.pop("snapshots", None)          # 两个旧端点各自回带的列表，统一成 packs
    r.pop("packs", None)
    r["packs"] = _packs_all()["packs"]
    return r


@app.post("/api/packs/detail")
async def packs_detail(req: PackPathReq):
    """看清单 + 校验内容完整性（两类档案同一实现）。"""
    return await state_pack_detail(req)


@app.post("/api/packs/plan-apply")
async def packs_plan_apply(req: PacksApplyReq):
    """应用前的差异/失效预警（**只看不动**）。按 kind 分派到旧的两个 plan 端点。"""
    if _is_snapshot_path(req.path):
        r = await plan_restore_snapshot(PackPathReq(path=req.path))
        r["mode"] = "scope"
    else:
        r = await plan_switch(PlanSwitchReq(
            path=req.path, scope_keys=req.scope_keys,
            restore_loader=req.restore_loader))
        r["mode"] = "full"
    return r


@app.post("/api/packs/apply")
async def packs_apply(req: PacksApplyReq):
    """应用（切换/还原）。两类的差别只在 `restore_loader_files`，由被调用的端点决定。

    安全网不变：**动文件之前先自动存档一份当前状态**（`KIND_AUTO` 落在 snapshots/ 下）。
    """
    if _is_snapshot_path(req.path):
        r = await restore_snapshot(PackPathReq(path=req.path))
        r["mode"] = "scope"
    else:
        r = await switch_state_pack(SwitchReq(
            path=req.path, scope_keys=req.scope_keys,
            restore_loader=req.restore_loader))
        r["mode"] = "full"
    r.pop("packs", None)
    r["packs"] = _packs_all()["packs"]
    return r


@app.post("/api/packs/meta")
async def packs_meta(req: PacksMetaReq):
    """改显示名 / 备注（可只改一个）。

    ★ 关键差异：**完整档案的目录名就是 label**，改名连目录一起改（`rename_pack`）；
      **快照的目录名是时间戳**，改名只改 `manifest.label`（`set_label_only`）——
      否则会破坏按时间戳唯一/可排序，也会让 `list_snapshots()` 的遍历失效。
    """
    _running_guard("修改档案信息")
    p = req.path
    if not os.path.isdir(p):
        raise HTTPException(404, "档案目录不存在")
    _packs_guard(p)
    out = {"ok": True}
    try:
        if req.label is not None:
            if _is_snapshot_path(p):
                r = statepack.set_label_only(p, req.label)
            else:
                r = statepack.rename_pack(p, req.label)
            p = r.get("path") or p
            out["label"] = r.get("label") or req.label
            out["manifest"] = r.get("manifest")
        if req.note is not None:
            r2 = statepack.set_note(p, req.note)
            out["note"] = r2.get("note")
            out["manifest"] = r2.get("manifest")
    except ValueError as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(500, f"写入失败：{e}")
    out["path"] = p
    out["packs"] = _packs_all()["packs"]
    return out


@app.post("/api/packs/delete")
async def packs_delete(req: PackPathReq):
    """删档案（完整档案与快照同一实现，只校验根目录）。

    注意两点：
      · 与旧的两个 delete 一样**不过 `_running_guard`** —— 档案在数据目录，
        删除不影响正在运行的游戏；保持与旧端点一致，避免"同一操作新旧行为不同"。
      · `statepack.delete_pack()` 返回的是 **`(ok, freed_bytes)` 元组**。旧端点直接
        塞进 `"ok"` 字段 → JSON 里变成 `[true, 1712]`，前端 `if (r.ok)` 恒真（潜藏缺陷）。
        这里规范化成布尔，并把释放的字节数单独给出。
    """
    p = req.path
    if not os.path.isdir(p):
        raise HTTPException(404, "档案目录不存在")
    _packs_guard(p)
    r = statepack.delete_pack(p)
    if isinstance(r, tuple):
        ok, freed = bool(r[0]), (r[1] if len(r) > 1 else 0)
    else:
        ok, freed = bool(r), 0
    return {"ok": ok, "freed": freed, "packs": _packs_all()["packs"]}


# ==================== 出厂基线（A4/A5） ====================

@app.get("/api/baseline")
def get_baseline(scope: Optional[str] = None):
    s, _, _ = state.find_scope(scope)
    if s is None:
        return {"configured": False}
    d = statepack.baselines_dir(DATA_DIR, statepack._safe(s.key))
    files = []
    for sub in ("config", "patches"):
        p = os.path.join(d, sub)
        if os.path.isdir(p):
            for n in sorted(os.listdir(p)):
                fp = os.path.join(p, n)
                if os.path.isfile(fp):
                    files.append({"name": n, "sub": sub,
                                  "size": os.path.getsize(fp)})
    return {"configured": True, "scope": s.to_dict(),
            "exists": os.path.isdir(d), "path": d, "files": files,
            "meta": _load_json(os.path.join(d, "baseline.json"), None)}


@app.post("/api/baseline/save")
async def save_baseline(req: BaselineReq):
    """把当前范围的 config/ ＋ patches/ 存为基线（默认不覆盖已有）。"""
    s, _, _ = state.find_scope(req.scope)
    if s is None:
        raise HTTPException(400, "尚未配置游戏目录")
    created, path = statepack.save_baseline(DATA_DIR, s, force=req.force)
    return {"ok": True, "created": created, "path": path}


# ==================== 插件管理（按范围隔离） ====================

@app.get("/api/plugins")
def list_plugins(scope: Optional[str] = None):
    pm = state.get_pm(scope)
    if pm is None:
        return {"configured": False, "plugins": [], "stats": {}}
    ok, missing, warns = scope_mod.validate_scope(pm.root)
    if not ok:
        return {"configured": False, "missing": missing,
                "plugins": [], "stats": {}}
    s = state.get_scope(scope)
    plugins = pm.scan()
    # H3：先在本范围全部 stem 上识别作者，再逐条决定展示名
    authors = detect_authors([p.stem for p in plugins])
    overrides = load_overrides(_name_overrides_path())
    result = []
    for p in plugins:
        author, rest = author_split(p.stem, authors)
        if p.stem in overrides:
            display_name = overrides[p.stem]
            name_source = "override"
        else:
            display_name = rest
            name_source = "auto"
        result.append({
            "name": p.name, "stem": p.stem, "enabled": p.enabled,
            # 2026-11-01（改进项 4）：补真实文件路径 —— 右键「打开文件位置」要用，
            # 前端不该自己拼目录（作用范围有好几层，拼错就是打开一个不存在的路径）。
            "path": p.path,
            "size": p.size, "mtime": p.mtime,
            # 2026-10-11（恢复插件管理页）：补 **version** —— 读 PE 的
            # FileVersion 资源（versioning.read_file_version，毫秒级）。
            # 注意口径：这是**插件自身的版本号**，与「适配哪个 loader 版本」
            # 无关（插件从不声明适配版本）。fake/无版本资源的文件返回 None。
            "version": versioning.read_file_version(p.path),
            "config_path": p.config_path,
            "config_name": os.path.basename(p.config_path) if p.config_path else None,
            "plugin_id": p.plugin_id,
            "plugin_id_source": p.plugin_id_source,
            "display_name": display_name,
            "author": author,
            "name_source": name_source,
        })
    enabled = sum(1 for p in result if p["enabled"])
    order, order_comment, order_set = pm.read_load_order()
    bindings = pm.read_bindings()
    present = {p["plugin_id"] for p in result if p.get("plugin_id")}
    dangling = statepack.dangling_refs(pm.root, present) if present else \
        {"load_order": {"set": None, "dangling": []},
         "bindings": {"total": 0, "dangling": [], "plugin_ids": []}}
    return {
        "configured": True,
        "scope": s.to_dict() if s else None,
        "plugins": result,
        "extra_files": pm.scan_extra_files(),
        "configs": pm.available_configs(),
        "patches": pm.available_patches(),
        "default_mod": pm.read_default_mod(),
        "load_order": {"set": order, "comment": order_comment,
                       "enabled": order_set},
        "dangling": dangling,
        "stats": {"total": len(result), "enabled": enabled,
                  "disabled": len(result) - enabled,
                  "extra": len(pm.scan_extra_files())},
    }


@app.post("/api/plugins/toggle")
async def toggle_plugin(req: ToggleReq):
    pm = state.get_pm(req.scope)
    if pm is None:
        raise HTTPException(400, "未配置 D2RLoader 目录")
    _running_guard("切换插件启停")
    bak = os.path.join(DATA_DIR, "backups", "plugins")
    try:
        r = pm.toggle(req.name, req.enable, backup_dir=bak,
                      on_conflict=req.on_conflict)
    except PluginConflictError as e:
        raise HTTPException(409, str(e))
    except PluginLockedError as e:
        raise HTTPException(423, str(e))
    except FileNotFoundError:
        raise HTTPException(404, f"插件不存在: {req.name}")
    return {"ok": True, "result": r}


class DanglingFixReq(BaseModel):
    """移除一条失效引用（问题 3，2026-10-11）。

    `kind`: "order"（load_order 里的一项）| "binding"（input-bindings 里的键）
    ⚠️ **只处理点名的那一条**，不提供「一键全清」——
       批量不可逆操作一旦名单算错，用户没法挽回。
    """
    kind: str
    name: str
    scope: Optional[str] = None


@app.post("/api/plugins/dangling/fix")
async def fix_dangling_ref(req: DanglingFixReq):
    """把一条失效引用从配置里去掉（改前自动备份）。

    失败一律**如实回报原因**（不假装成功）：找不到、没这一行、
    备份失败（此时**不碰原文件**）、写入失败。
    """
    pm = state.get_pm(req.scope)
    if pm is None:
        raise HTTPException(400, "未配置 D2RLoader 目录")
    _running_guard("修改配置")
    bak = os.path.join(DATA_DIR, "backups", "dangling")
    r = pm.remove_dangling(req.kind, req.name, backup_dir=bak)
    if not r.get("ok"):
        raise HTTPException(400, r.get("error") or "处理失败")
    return r


@app.post("/api/plugins/enable-all")
async def enable_all_plugins(scope: Optional[str] = None):
    pm = state.get_pm(scope)
    if pm is None:
        raise HTTPException(400, "未配置 D2RLoader 目录")
    _running_guard("批量启用插件")
    bak = os.path.join(DATA_DIR, "backups", "plugins")
    enabled = pm.enable_all(backup_dir=bak)
    return {"ok": True, "enabled": enabled}


@app.post("/api/plugins/disable-all")
async def disable_all_plugins(scope: Optional[str] = None):
    """H4：全部关闭（与「全部启用」对称，原文件先归档到 backups/plugins）。"""
    pm = state.get_pm(scope)
    if pm is None:
        raise HTTPException(400, "未配置 D2RLoader 目录")
    _running_guard("批量关闭插件")
    bak = os.path.join(DATA_DIR, "backups", "plugins")
    disabled = pm.disable_all(backup_dir=bak)
    return {"ok": True, "disabled": disabled, "backup_dir": bak}


@app.get("/api/plugins/name-overrides")
def get_name_overrides():
    """H3：读插件名人工覆盖表。"""
    return {"overrides": load_overrides(_name_overrides_path())}


@app.post("/api/plugins/name-override")
async def set_name_override(req: NameOverrideReq):
    """H3：写/删一条插件名覆盖。`text` 为空 = 删除该键（回退自动名）。"""
    stem = (req.stem or "").strip()
    if not stem:
        raise HTTPException(400, "插件 stem 不能为空")
    mapping = load_overrides(_name_overrides_path())
    text = req.text or ""
    if text.strip():
        mapping[stem] = text
    else:
        mapping.pop(stem, None)
    if not save_overrides(_name_overrides_path(), mapping):
        raise HTTPException(500, "保存插件名覆盖表失败")
    return {"ok": True, "overrides": mapping}


def _add_with_mode(pm, paths, mode):
    """按模式添加插件文件。mode: probe | skip | overwrite | rename。"""
    staged = pm.stage_files(paths)
    conflicts = sorted(n for n in staged
                       if os.path.exists(os.path.join(pm.plugins_dir, n)))
    candidates = sorted(staged)
    if mode == "probe":
        return ({"added": [], "skipped": [], "renamed": {}, "errors": []},
                conflicts, candidates)
    result = pm.add_files(paths, conflict_resolver=lambda name: mode)
    return result, conflicts, candidates


#: 上传上限（**服务端也要守**）：前端 `import.js` 的 MAX_DROP_FILES/BYTES
#: 只是「浏览器里提前拦」，服务端不能信任客户端 —— 直接 POST 也一样要拒。
#: 与前端取同一口径（10000 文件 / 1 GB），超限**说清数值**，不静默失败。
MAX_UPLOAD_FILES = 10000
MAX_UPLOAD_BYTES = 1024 * 1024 * 1024

#: ★ 关键：Starlette 的 `MultiPartParser` 默认 `max_files=1000`、`max_fields=1000`、
#: `max_part_size=1MB`。也就是说**框架本身**会在 1000 个文件处先抛
#: `MultiPartException`，我们的 `MAX_UPLOAD_FILES=10000` 根本**到不了**
#: （`File(...)` 走的就是这条路）。于是 `/api/import/upload` 必须**自己解析表单**
#: 并显式抬这两个闸门：
#:   - `max_files`：抬到上限 + 余量（`MAX_UPLOAD_FILES+100`），让「第 10001 个」
#:     能进到我们的计数逻辑里，被**我们自己**用中文说明清楚数值后拒绝 ——
#:     而不是让框架用英文 "Maximum number of files is 1000" 拦下（用户看不懂、
#:     也与前端上限不一致）。
#:   - `max_part_size`：只作用于**非文件 part**（看 `on_part_data`：`file is None`
#:     才校验）。`rel_paths` 是**一个**非文件字段，值为「与 files 同序的相对路径
#:     JSON」，10000 条路径 JSON 会**远超 1 MB**，不清就抛
#:     "Part exceeded maximum size of 1024KB."。所以把它抬到能装下最坏情况。
#: 注意：文件本身会 spool 到磁盘 (`SpooledTemporaryFile`)，其**大小不受**
#: `max_part_size` 约束；我们的字节闸门在 `_save_uploads` 里（1 GB）。
MAX_UPLOAD_RELPART_BYTES = 16 * 1024 * 1024   # rel_paths JSON 的 part 上限


def _safe_upload_relpath(raw):
    """把上传成员名规范成**限定在临时目录内**的相对路径（用 `/` 分隔）。

    返回 `None` 表示非法 —— 调用方**必须拒绝整个请求**，不能静默改成
    basename（静默兜底会让「拖一个带 `..` 的目录」看起来成功，实际落点
    与用户预期不符）。

    拒绝：绝对路径（`/` 开头）、盘符（`C:`）、UNC（`\\\\server`）、
    任何一段是 `..`、含 NUL 字符。

    与 `_safe_extract_dir`（zip Slip 防护）口径一致 —— 拖文件夹与解压 zip
    是同一种「不可信成员名」，不能用两套标准。
    """
    s = str(raw if raw is not None else "").replace("\\", "/").strip()
    if not s:
        return None
    if s.startswith("/") or (len(s) >= 2 and s[1] == ":"):
        return None
    parts = [p for p in s.split("/") if p not in ("", ".")]
    if not parts:
        return None
    for p in parts:
        if p == ".." or "\x00" in p:
            return None
    return "/".join(parts)


async def _save_uploads(files, rel_paths=None):
    """把上传文件落到**本次请求专属**的临时子目录，返回 (本地路径列表, 本次目录)。

    `rel_paths` 与 `files` 同序，是每个文件要落的**相对路径**；不传时退回
    「用文件名」。传了相对路径时按它**重建目录结构**（拖文件夹用）。

    ## 为什么每次请求一个唯一子目录（2026-10-08）

    `TMP_UPLOAD_DIR` 是按**天**清理的。如果所有请求都直接落在它下面，
    真实场景会出错：用户拖文件夹 → 解析失败 → **改了文件夹内容**（删了几个文件）
    → 再拖一次 —— 第二次解析时**上一次多出来的文件还在**，会被打进同一个包，
    静默给出与当前输入不符的结果（与 G3「导入 0 个」同一类：静默错）。

    每次请求一个 `<TMP_UPLOAD_DIR>/upload_<uuid>/` 后，解析结果**一定**对应
    这一次的输入。子目录仍按天整体清理（`_cleanup_tmp` / 启动自清都按目录 rmtree）。

    先整体校验再落盘：任何一个成员名非法 → 整个请求 400，不写半个文件，
    并清掉刚建的空目录。
    """
    tag = uuid.uuid4().hex[:12]
    base = os.path.join(TMP_UPLOAD_DIR, "upload_%s" % tag)
    os.makedirs(base, exist_ok=True)
    if rel_paths is not None and len(rel_paths) != len(files):
        rel_paths = None      # 数量对不上 → 退回文件名，不用错位的数据
    # ★ 服务端上限（前端也有一份，但服务端不能信任客户端）：超了直接拒，说清数值。
    if len(files) > MAX_UPLOAD_FILES:
        shutil.rmtree(base, ignore_errors=True)
        raise HTTPException(
            400, "上传文件太多：本次 %d 个，超过上限 %d 个。请把文件夹压缩成 .zip 再传。"
                 % (len(files), MAX_UPLOAD_FILES))
    plans = []
    for i, uf in enumerate(files):
        raw = (rel_paths[i] if rel_paths else None) or uf.filename or "upload.bin"
        safe = _safe_upload_relpath(raw)
        if safe is None:
            shutil.rmtree(base, ignore_errors=True)
            raise HTTPException(
                400, "上传的文件名非法（疑似路径穿越，已拒绝）：%s" % raw)
        plans.append((uf, safe))
    saved = []
    total = 0
    for uf, safe in plans:
        dest = os.path.join(base, *safe.split("/"))
        parent = os.path.dirname(dest)
        if parent:
            os.makedirs(parent, exist_ok=True)
        # 分块写：单个大文件（比如一个几百 MB 的 .mpq）也不整个读进内存，
        # 峰值内存 = 1 MB 一块，与总大小无关 —— 于是 1 GB 上限不受内存拖累。
        with open(dest, "wb") as f:
            while True:
                chunk = await uf.read(1 << 20)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    shutil.rmtree(base, ignore_errors=True)
                    raise HTTPException(
                        400, "上传内容太大：已超过上限 %d MB。请压缩成 .zip 再传。"
                             % (MAX_UPLOAD_BYTES >> 20))
                f.write(chunk)
        saved.append(dest)
    return saved, base


def _parse_rel_paths(raw, count):
    """解析前端 `rel_paths` 字段（JSON 数组）。非法 / 数量对不上 → None。"""
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, list) or len(data) != count:
        return None
    return ["" if x is None else str(x) for x in data]


def _zip_tree(src_dir, out_dir=None):
    """把一个目录**临时打成 zip**（保留相对结构），返回 zip 路径。

    用途：拖文件夹时，把它整棵树当成一个包解析。走 zip 是为了与「拖 zip」
    复用**完全同一条**解析链路（`importer.analyze`），避免出现
    「同一个包，拖 zip 认得、拖文件夹认不得」的两套行为。

    `out_dir` 默认落在 `TMP_UPLOAD_DIR`；传入本次请求目录时，zip 与输入同处
    一个目录，随它一起被按天清理。
    """
    dest_dir = out_dir or TMP_UPLOAD_DIR
    os.makedirs(dest_dir, exist_ok=True)
    zp = os.path.join(dest_dir, "_tree_%s.zip" % uuid.uuid4().hex[:8])
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
        for dp, _dn, fns in os.walk(src_dir):
            for fn in fns:
                full = os.path.join(dp, fn)
                z.write(full, os.path.relpath(full, src_dir))
    return zp


def _import_upload_tree(saved, scope_key, base_dir):
    """把上传的**文件夹树**当成整包解析，返回 `{ok, scope, plans}`。

    原实现把上传的每个文件各当一包解析，于是拖一个文件夹会得到一堆
    「单文件」碎片 plan。这里按上传的**顶层条目**（相对 `base_dir`）分组：
    目录 → 临时打包成 zip 再解析；文件 → 直接解析。
    """
    s = state.get_scope(scope_key)
    roots = []
    seen = set()
    for p in saved:
        try:
            rel = os.path.relpath(p, base_dir)
        except ValueError:
            rel = os.path.basename(p)
        top = rel.replace("\\", "/").split("/")[0]
        if top and top not in seen:
            seen.add(top)
            roots.append(os.path.join(base_dir, top))
    results = []
    for root in roots:
        try:
            target = _zip_tree(root, base_dir) if os.path.isdir(root) else root
        except OSError as e:
            results.append({"source": root, "kind": "dir",
                            "error": "打包文件夹失败：%s" % e})
            continue
        try:
            results.append(_enrich_plan(importer.analyze(target, s), s))
        except importer.PackageError as e:
            results.append({"source": target, "error": str(e)})
        except Exception as e:
            results.append({"source": target,
                            "error": "%s: %s" % (type(e).__name__, e)})
    return {"ok": True, "scope": s.to_dict() if s else None, "plans": results}



def _cleanup(paths):
    for p in paths:
        try:
            os.remove(p)
        except Exception:
            pass


@app.post("/api/plugins/add")
async def add_plugins(scope: Optional[str] = None, mode: str = "probe",
                      files: list[UploadFile] = File(...)):
    """mode=probe 只返回冲突清单（不改动任何文件）。"""
    pm = state.get_pm(scope)
    if pm is None:
        raise HTTPException(400, "未配置 D2RLoader 目录")
    if mode != "probe":
        _running_guard("添加插件")
    saved, base = await _save_uploads(files)
    try:
        result, conflicts, candidates = _add_with_mode(pm, saved, mode)
    finally:
        # 本次请求目录整目录清掉（`_save_uploads` 现在是每请求一个唯一子目录）
        _cleanup(saved)
        shutil.rmtree(base, ignore_errors=True)
    return {"ok": True, "mode": mode, "result": result,
            "conflicts": conflicts, "candidates": candidates}


@app.post("/api/plugins/add-paths")
async def add_plugins_paths(req: AddPathsReq):
    """原生文件对话框拿到真实路径后直接添加（无需上传）。"""
    pm = state.get_pm(req.scope)
    if pm is None:
        raise HTTPException(400, "未配置 D2RLoader 目录")
    valid = [p for p in req.paths if p and os.path.isfile(p)]
    if not valid:
        raise HTTPException(400, "没有有效的插件文件")
    if req.mode != "probe":
        _running_guard("添加插件")
    result, conflicts, candidates = _add_with_mode(pm, valid, req.mode)
    return {"ok": True, "mode": req.mode, "result": result,
            "conflicts": conflicts, "candidates": candidates}


@app.get("/api/plugins/summaries")
def plugin_summaries(scope: Optional[str] = None):
    """插件名的中文摘要。

    H3：**只把「名字部分（rest）」送翻译**，作者名绝不进 `texts`；
    override 命中的插件直接返回自定义文本、不进翻译。
    响应额外给出 `author_names` 与 `translated_sources`（真实送翻译的原文列表）。
    """
    pm = state.get_pm(scope)
    if pm is None:
        return {"summaries": {}, "author_names": {}, "translated_sources": []}
    plugins = pm.scan()
    authors = detect_authors([p.stem for p in plugins])
    overrides = load_overrides(_name_overrides_path())
    items = []            # [(name, stem, src|None)]
    author_names = {}
    for p in plugins:
        author, rest = author_split(p.stem, authors)
        if author:
            author_names[p.name] = author
        items.append((p.name, p.stem, None if p.stem in overrides else rest))
    texts = [src for _, _, src in items if src]
    try:
        results = state.translator.translate_batch(texts)
    except EngineError as e:
        return {"summaries": {}, "author_names": author_names,
                "translated_sources": [], "error": str(e)}
    except Exception as e:
        return {"summaries": {}, "author_names": author_names,
                "translated_sources": [], "error": f"{type(e).__name__}: {e}"}
    summaries = {}
    for name, stem, src in items:
        summaries[name] = overrides[stem] if src is None else results.get(src, "")
    return {"summaries": summaries, "author_names": author_names,
            "translated_sources": texts}


@app.get("/api/plugins/configs")
def list_configs(scope: Optional[str] = None):
    pm = state.get_pm(scope)
    if pm is None:
        return {"configs": [], "patches": [], "files": []}
    return {"configs": pm.available_configs(),
            "patches": pm.available_patches(),
            "files": pm.available_files()}


@app.post("/api/plugins/associate")
async def associate_config(req: AssociateReq):
    """手动关联插件与配置文件（按范围存）。

    ⚠️ **`config_name` 必须逐字符等于该范围 `config/` 下的真实文件名**
    （2026-10-08 补校验）。改前这里对 `req.config_name` 不做任何检查，
    写进关联表的可以是任意字符串 —— 包括 `../../evil.toml` 这种
    带路径分隔符的。`PluginManager._match_config()` 会拿它
    `os.path.join(config_dir, manual)` 去开文件，于是「关联」变成了
    「读config/ 之外的任意路径」。

    界面侧（`Plugins.resolveAssocValue()`）已经保证只提交候选清单里的
    原名，但**前端校验不是防线** —— 后端必须自己再拒一次。
    报错说清是哪一层不匹配，用户才知道该改什么。
    """
    s, _, _ = state.find_scope(req.scope)
    if s is None:
        raise HTTPException(400, "尚未配置游戏目录")
    name = (req.config_name or "").strip()
    if not name:
        raise HTTPException(400, "还没选配置文件")
    if name != os.path.basename(name) or os.path.isabs(name):
        # 纯文件名就是 `basename` 自己。含分隔符 / 是绝对路径 → 一律拒绝。
        raise HTTPException(
            400, "配置名必须是纯文件名（不能带目录），收到的是：%s" % name)
    pm = state.get_pm(req.scope)
    if pm is not None:
        try:
            available = pm.available_configs()
        except OSError:
            available = []
        if name not in available:
            raise HTTPException(
                404, "该范围下没有这份配置文件：%s（现有 %d 个）"
                      % (name, len(available)))
    state.set_config_map(s.key, req.stem, name)
    state.save()
    return {"ok": True, "scope": s.key}


@app.post("/api/plugins/to-library")
async def plugin_to_library(req: LibNameReq, scope: Optional[str] = None):
    """把使用目录里的某个插件**收进库**（B4 的「挪到插件库」）。

    与「删除」的区别，这也是用户 2026-10-07 要求分清的两个操作：

    - **挪回库 = 安全**：先在库里存一份（含 mpq / README 等附属物），
      再从使用目录移除。库里有原件，随时能再启用。
    - **删除 = 不可逆**：只从使用目录删掉这个插件，库里**没有**的话
      就等于彻底没了（所以要先查库里有没有）。

    返回 `{ok, lib_name, existed_in_lib}`，`existed_in_lib=False` 时
    界面应提示"这个插件库里本来没有，收进去的是使用目录这份"。
    """
    _running_guard("挪到插件库")
    pm = state.get_pm(req.scope)
    if pm is None:
        raise HTTPException(400, "未配置 D2RLoader 目录")
    lib = _library()
    lib.ensure_dirs()

    # ★★ 2026-10-21（用户反馈问题 1「没把相关文件全搬走」）：
    #   旧实现只扫 `plugins\` **顶层**、按 stem 猜文件名 —— 于是放在
    #   `patches\` / `data\` 的附属物、名字与 stem 不同的文件全漏掉，
    #   挪完库再装回去就"乱放"（mpq 留在原地、dll 变成唯一副本）。
    #   现在按 **各目标目录** 逐个数，并记下每个文件属于哪个 target，
    #   装回去时能原样归位。
    target_dirs = dict(pm.target_dirs() or {})
    target_dirs.setdefault(lib_mod.TARGET_PLUGINS, pm.plugins_dir)
    found = []          # [(target, name, path)]
    for _tgt, _d in target_dirs.items():
        if _tgt == lib_mod.TARGET_CONFIG:
            continue          # 配置不搬（用户的调参成果，关闭/挪库都留着）
        for _fn in lib._all_scope_files(_d, req.stem):
            found.append((_tgt, _fn, os.path.join(_d, _fn)))
    if not found:
        raise HTTPException(404, "使用目录里没有这个插件：%s" % req.stem)

    dll = None
    for _tgt, fn, p in found:
        if fn.lower().endswith(".dll"):
            dll = p
            break
    if dll is None:
        raise HTTPException(
            400, "使用目录里只找到停用态的副本（没有 .dll），"
                 "先启用它再挪回库：%s" % req.stem)

    # 库里已有？那就是重复收，如实报告而不是悄悄再加一条
    idx0 = lib.load_index()
    existed = any(
        os.path.splitext(e.get("lib_name") or "")[0] == req.stem
        for e in idx0["entries"])

    extras = []
    for _tgt, fn, p in found:
        if p == dll:
            continue
        extras.append({"name": fn, "path": p,
                       "shape": "dir" if os.path.isdir(p) else "file",
                       "target": _tgt, "role": "附属物"})

    # ★ 2026-10-21：**同一份字节只留一条记录**。旧实现无条件 append，
    #   所以「hub 下载的那份」与「挪库收的同一份」变成两条 —— hub 溯源
    #   只挂在其中一条上，在线卡片状态就看运气（实测三条 buff 记录里两条 sha 相同）。
    try:
        _h = lib_mod.sha256_of(dll)
    except Exception:                            # noqa: BLE001
        _h = ""
    same = lib.find_by_sha(lib.load_index(), _h) if _h else None
    if same is not None:
        entry = dict(same)
        lib.merge_extras(same, extras)
        existed = True
    else:
        entry = lib.import_file(dll, name_hint=req.stem, extras=extras)

    # 从使用目录移除（先备份）—— 入库成功后才做，避免"库没存上、用的也没了"
    bkp = os.path.join(pm.plugins_dir, DEFAULT_BACKUP_DIRNAME)
    acts = lib._remove_from_scope(entry, pm.plugins_dir, bkp,
                                  target_dirs=target_dirs)

    # 同名多版本共用一个 stem：把**所有**同名条目的清单都摘掉（文件已不在盘上，
    # 留着旧清单只会让以后「停用」照一张过期的账去动别的版本的文件）。
    for _cand in lib.load_index().get("entries") or []:
        if (_cand.get("stem") or "") == req.stem:
            lib._manifest_drop(pm.plugins_dir, _cand)
    return {"ok": True, "lib_name": entry["lib_name"],
            "pkg_dir": entry.get("pkg_dir"),
            "existed_in_lib": existed, "actions": acts}


@app.post("/api/plugins/delete")
async def plugin_delete(req: LibNameReq, scope: Optional[str] = None):
    """从使用目录**删除**某个插件（B4 的「删除」，不可逆）。

    ⚠️ 与「挪到插件库」的区别就在这里：**这个操作不保证库里有原件**。
    所以先查库：库里没有时要如实说"库里没有原件，删了就找不回来了"，
    让用户自己决定，而不是替他判断。

    删除前一定备份到 `plugins/backup/`。
    """
    _running_guard("删除插件")
    pm = state.get_pm(req.scope)
    if pm is None:
        raise HTTPException(400, "未配置 D2RLoader 目录")
    lib = _library()
    idx = lib.load_index()
    in_lib = None
    for e in idx["entries"]:
        if os.path.splitext(e.get("lib_name") or "")[0] == req.stem:
            in_lib = e
            break
    bkp = os.path.join(pm.plugins_dir, DEFAULT_BACKUP_DIRNAME)
    acts = lib._remove_from_scope(
        {"stem": req.stem, "lib_name": req.stem + ".dll"}, pm.plugins_dir, bkp)
    if not acts:
        raise HTTPException(404, "使用目录里没有这个插件：%s" % req.stem)
    return {"ok": True, "actions": acts,
            "in_library": bool(in_lib),
            "warning": "" if in_lib else
                       "库里没有这个插件的原件 —— 删了就找不回来了"
                       "（已备份到 plugins\\backup\\%s）" % DEFAULT_BACKUP_DIRNAME}


def _cached_name_tr(text):
    """名字的**缓存内**中文翻译（只看缓存，绝不触发网络翻译）。

    用途（H6f）：配置编辑页左侧「配置名」与右侧分组头「插件名」要显示译文，
    但列表可能上百项 —— 逐项联网翻会卡住界面（团队要求「有缓存直接显示、
    未命中显示原名、不要转圈等待」）。所以这里只读 `Translator.cached()`
    （命中即返回、未命中返回空串），由调用方回退成原名。缓存由既有的
    「翻译摘要」/ 编辑器翻译流程填充，**不新增翻译通道**。
    """
    if not text:
        return ""
    eng = state.settings.get("engine", "baidu")
    tgt = state.settings.get("target_lang", "zh")
    try:
        return state.translator.cached(eng, tgt, text) or ""
    except Exception:
        return ""


@app.get("/api/files")
def list_scope_files(scope: Optional[str] = None):
    """配置页的文件树：列出该范围内全部可编辑文件（G3 会标出所属范围）。"""
    pm = state.get_pm(scope)
    s = state.get_scope(scope)
    if pm is None or s is None:
        return {"configured": False, "files": []}
    out = []
    for f in pm.available_files():
        d = dict(f)
        d.setdefault("scope_key", s.key)
        d.setdefault("scope_label", s.label)
        d["exists"] = os.path.isfile(d.get("path") or "")
        # H6f：配置名译文（缓存内）。输入取**去扩展名的名字** —— 扩展名是结构
        # 信息不是名字，且插件名的缓存键也不带扩展名，去掉扩展名才可能命中。
        d["name_tr"] = _cached_name_tr(
            os.path.splitext(d.get("name") or "")[0])
        out.append(d)
    return {"configured": True, "scope": s.to_dict(), "files": out}


# ==================== 按需翻译（名字 / 段名） ====================
# 用户要的是「**想翻的时候点一下**」，所以这里补上"主动翻译"的入口。
# 前面 H6f 的两处（`name_tr` / `section_tr`）都**只读缓存**、不主动翻，
# 未翻过的仍显示英文名 —— 这两个端点负责把它们真正翻出来。

# 单次最多翻多少个名字。百来条配置一次翻完会让用户等很久（百度引擎还有
# 0.7s/条的QPS 限制），翻到一半失败等于白等。上限明确写出来，
# 前端据此提示"请先用搜索框缩小范围"，而不是静默截断。
MAX_TRANSLATE_NAMES = 200


class TranslateNamesReq(BaseModel):
    """按需翻译的入参：**前端点名要翻哪几个**。

    ⚠️ 刻意**不接受"把整个范围都翻一遍"**，也不收 `scope`：
    后端自己去遍历文件等于替用户决定翻多少（可能 101 个文件 = 几分钟），
    而用户往往只想翻当前搜索框筛出来的那几项。
    翻哪些、翻的是哪个范围的文件，都由前端说了算 ——
    所以这里**没有 `scope`**：收到也是白收（缓存键是 md5(引擎|目标|原文)，
    与范围无关），留个用不上的参数只会让人以为它有用。
    """
    names: list = []


def _normalize_translate_names(raw):
    """清洗待翻名单：去空白、丢空项、**丢非字符串**、去重（保序）。

    返回 (干净名单, 被丢掉的条数)。去重是因为同名文件可能在多个范围里
    各出现一次（列表里就是重复行），重复翻只是白等引擎。

    ⚠️ **非字符串一律丢**，不做 `str()` 强转：前端 `names` 传进来
    `[123]` 时，`str(123)`会造出一个「名字叫123」的缓存键 —— 用户清单里
    根本没这个文件，译文回写到 `names_tr` 也永远没人读，是纯脏数据。
    丢掉并计入 `dropped`，让前端能如实报「合并/忽略了 N 个」。
    """
    out, seen = [], set()
    dropped = 0
    for item in (raw or []):
        if not isinstance(item, str):
            dropped += 1
            continue
        s = item.strip()
        if not s or s in seen:
            dropped += 1
            continue
        seen.add(s)
        out.append(s)
    return out, dropped


def _persist_translations(translator, engine, target, results):
    """把翻译结果**逐条写回缓存**（`put_cache`）。

    ★ 这一步不能省，也不能只靠 `translate_batch` 内部那一次：
      ① 引擎中途报错时它抛异常，调用方拿不到返回值 → 已经翻好的那几条
         会留在缓存里却没人记，统计与展示对不上；
      ② 「调了翻译就等于存了」是个假设 —— 换引擎实现后这假设随时不成立，
         届时这次翻的结果下次就没了，等于白翻。
    这里显式再写一遍，**幂等**：命中缓存就跳过，不重复写盘。
    """
    for text, res in (results or {}).items():
        if not text or not str(res or "").strip():
            continue
        if translator.cached(engine, target, text) is None:
            translator.put_cache(engine, target, text, res)


def _collect_cached(translator, engine, target, names):
    """从缓存里取这些名字的译文，返回 {名字: 译文}（未命中的不出现）。"""
    out = {}
    for n in names:
        hit = translator.cached(engine, target, n)
        if hit is not None:
            out[n] = hit
    return out


@app.post("/api/files/translate-names")
async def translate_file_names(req: TranslateNamesReq):
    """把「配置文件名 / 段名」翻成中文并**写回缓存**（H6g 的按需翻译入口）。

    与两个 summaries 端点的区别：那两个只翻**插件名**、且由后端自己遍历；
    这个**由前端点名**（用户只想翻当前筛选出的那几项），且覆盖配置名与段名。

    ⚠️ 翻译输入的口径必须与 `_cached_name_tr` **完全一致**：
    文件名传**去扩展名**的名字、段名传**去掉方括号**的内层名字 ——
    否则翻完写进缓存的键与 `/api/files`、`/api/tab` 读的键对不上，
    界面上还是英文名（看着像"翻了但没反应"）。

    失败**不阻断**（团队定的默认）：引擎不可用时如实返回 `error`，
    界面照常显示原名，不弹一个挡路的红框。
    """
    names, dropped = _normalize_translate_names(req.names)
    if not names:
        raise HTTPException(400, "没有要翻译的名字（names 为空或全是空白）")
    if len(names) > MAX_TRANSLATE_NAMES:
        raise HTTPException(
            400,"一次最多翻译 %d 个名字，收到 %d 个 —— "
                "请先用搜索框筛出要翻的那几项" % (MAX_TRANSLATE_NAMES, len(names)))

    eng = state.settings.get("engine", "baidu")
    tgt = state.settings.get("target_lang", "zh")
    tr = state.translator

    # 已有缓存的直接算 skipped，不送引擎（省时间也省额度）
    pending, skipped, cached = [], 0, {}
    for n in names:
        hit = tr.cached(eng, tgt, n)
        if hit is not None:
            skipped += 1
            cached[n] = hit
        else:
            pending.append(n)

    translated = 0
    error = ""
    if pending:
        try:
            # 网络 IO 阻塞 → 丢线程池，别卡住事件循环（与/ws/translate 同做法）
            results = await asyncio.to_thread(tr.translate_batch, pending)
        except EngineError as e:
            # 引擎故障：translate_batch 会抛，但**已完成的条目已入缓存**。
            # 下面统一按缓存报数 —— 不谎报"翻好了几个"，也不漏掉已成的。
            results = {}
            error = str(e) or "翻译引擎未配置或不可达"
        except Exception as e:
            results = {}
            error = "%s: %s" % (type(e).__name__, e)
        _persist_translations(tr, eng, tgt, results)
        # 真实译文一律**从缓存读**（引擎中途失败时 results 里可能有键缺值，
        # 而已完成的条目已经在缓存里了 —— 读缓存才是既成事实）
        cached.update(_collect_cached(tr, eng, tgt, pending))
        translated = sum(1 for n in pending if n in cached)

    return {"ok": not error, "translated": translated, "skipped": skipped,
            "dropped": dropped, "error": error, "names_tr": cached}


# ==================== 设置 ====================

@app.get("/api/settings")
def get_settings():
    s = dict(state.settings)
    if s.get("baidu_secret"):
        s["baidu_secret_masked"] = "*" * len(s["baidu_secret"])
        s["baidu_secret"] = ""
    if s.get("ai_api_key"):
        s["ai_api_key_masked"] = "*" * len(s["ai_api_key"])
        s["ai_api_key"] = ""
    s["data_dir"] = DATA_DIR
    return s


@app.post("/api/settings")
async def save_settings(req: SettingsReq):
    new = req.settings
    # 密钥为空时保留旧值（打码返回时前端会传空）
    if not new.get("baidu_secret"):
        new["baidu_secret"] = state.settings.get("baidu_secret", "")
    if not new.get("ai_api_key"):
        new["ai_api_key"] = state.settings.get("ai_api_key", "")
    # 保存前就把旧填法归一化，避免后面到处判分支
    if new.get("game_dir"):
        new["game_dir"] = scope_mod.normalize_game_dir(new["game_dir"])
    # 启动默认界面只认这两个值 —— 别的值会让根路由落到意料之外的页面
    if "ui_mode" in new:
        if new["ui_mode"] not in ("player", "dev"):
            new.pop("ui_mode")
        else:
            new["ui_mode"] = new["ui_mode"]
    state.settings.update(new)
    saved = state.save()
    state.translator.settings = state.settings
    state._pm_cache.clear()
    lst, game = state.scope_list()
    st, _, _ = state.find_scope(None)
    return {"ok": True, "saved": saved, "game_dir": game,
            "current": st.key if st else None,
            "scopes": [_scope_brief(x) for x in lst]}


@app.post("/api/settings/validate-root")
async def validate_root(root: str):
    """校验用户填的目录。

    兼容三种填法：游戏目录 / `...\\d2rloader` / `...\\Mods\\X\\d2rloader`。
    返回游戏目录本身是否像一份安装，以及发现了哪些范围。
    """
    game = scope_mod.normalize_game_dir(root)
    if not game or not os.path.isdir(game):
        return {"ok": False, "missing": ["目录不存在"], "warnings": [],
                "game_dir": game, "scopes": []}
    sc = _legacy_scope(root)
    if sc is not None and os.path.basename(sc.path).lower() == \
            scope_mod.SCOPE_DIRNAME:
        # 用户填的是范围目录，顺带把父级也当游戏目录探测
        ok, missing, warns = scope_mod.validate_scope(sc.path)
        g2 = scope_mod.normalize_game_dir(sc.path)
        found = scope_mod.discover(g2) if os.path.isdir(g2) else []
        return {"ok": ok, "missing": missing, "warnings": warns,
                "game_dir": g2, "filled_as_scope": True,
                "scopes": [_scope_brief(x) for x in found]}
    lst = scope_mod.discover(game)
    return {"ok": bool(lst), "missing": [] if lst else ["d2rloader"],
            "warnings": [], "game_dir": game,
            "loader_files": {f: os.path.isfile(os.path.join(game, f))
                             for f in versioning.LOADER_FILES},
            "scopes": [_scope_brief(x) for x in lst]}


# ==================== 导入与升级（B 节） ====================

def _enrich_plan(plan, s):
    """给 plan 补上后端算出来的派生字段（避免两个入口各写一份、漏字段）。"""
    plan["installable"] = bool(plan["plugins"] or plan["configs"]
                               or plan["patches"])
    plan["target_scope"] = s.key if s else None
    # ★ T3：包级用途判定（D2 双轨：标记优先，其次内容）。
    #   source 可能是临时 zip（文件夹拖入时 _zip_tree 打出来的）或单文件 ——
    #   单文件（dll/toml/json）不是"包"，不判用途。
    try:
        src = plan.get("source") or ""
        if src.lower().endswith((".zip", ".7z")):
            page = getattr(s, "key", None) or None
            if src.lower().endswith(".zip"):
                r = pack_purpose.classify_from_zip(src, drag_page=page)
            else:
                r = None          # 7z 走不了 zipfile；analyze 没解包前判不了
            if r is not None:
                plan["purpose"] = r["purpose"]
                plan["purposeHow"] = r["how"]
                plan["purposeEvidence"] = r["evidence"]
                if r.get("conflict"):
                    plan["purposeConflict"] = r["conflict"]
                    plan.setdefault("warnings", []).append(r["conflict"])
    except Exception:                    # noqa: BLE001  用途判定失败不影响导入
        pass
    return plan


def _analyze_or_400(source, scope_key):
    """解析单个包；失败给出 400 而不是 500。"""
    s = state.get_scope(scope_key)
    try:
        plan = importer.analyze(source, s)
    except importer.PackageError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"{type(e).__name__}: {e}")
    return _enrich_plan(plan, s), s


def _analyze_many(paths, scope_key):
    """把一批路径解析成 plan 列表（每个失败项都带可读的 error）。"""
    s = state.get_scope(scope_key)
    results = []
    for p in paths:
        if os.path.isdir(p):
            results.append({"source": p, "kind": "dir",
                            "error": "暂不支持直接拖入文件夹，请打包成 zip / 7z 再拖"})
            continue
        try:
            results.append(_enrich_plan(importer.analyze(p, s), s))
        except importer.PackageError as e:
            results.append({"source": p, "error": str(e)})
        except Exception as e:
            results.append({"source": p, "error": f"{type(e).__name__}: {e}"})
    return s, results


@app.post("/api/import/analyze")
async def import_analyze(req: AnalyzeReq):
    """B2 包内容解析（本地路径版）：多层文件夹下钻、多插件、dll↔toml 配对、冲突预判。"""
    paths = [p for p in ([req.source] if req.source else []) + list(req.sources or [])
             if p]
    if not paths:
        raise HTTPException(400, "没有收到文件路径")
    s, results = _analyze_many(paths, req.scope)
    return {"ok": True, "scope": s.to_dict() if s else None, "plans": results}


async def _read_upload_form(request):
    """手动解析 multipart 表单，绕过 Starlette 默认的 1000 文件闸门。

    返回 `(files, rel_paths)`：
      - `files`：只保留**真正的文件 part**（有 filename 的）；
      - `rel_paths`：前端那份「与 files 同序的相对路径 JSON」原文（可能为 None）。

    ## 为什么必须手动解析（2026-10-08 实测）

    `files: list[UploadFile] = File(...)` 底层是 Starlette `MultiPartParser`，
    其 `max_files` 默认 **1000**。做 10000 边界验证时命中过：
        `10000 -> 400 "Too many files. Maximum number of files is 1000."`
    也就是说**上限根本到不了**，用户看到的是英文、且与前端 10000 口径不符。
    这里抬 `max_files` + `max_part_size`（见上方常量注释），把「超限判断」的
    主动权拿回 `_save_uploads`。框架自身若仍抛 `MultiPartException`（比如
    传了 10101 个），翻成人话 400，不把英文原文漏给用户。
    """
    try:
        form = await request.form(
            max_files=MAX_UPLOAD_FILES + 100,
            max_part_size=MAX_UPLOAD_RELPART_BYTES,
        )
    except MultiPartException as e:
        raise HTTPException(
            400, "上传内容无法解析（文件过多或格式异常）：%s" % e.message)
    except HTTPException:
        # Starlette `Request._get_form` 会把自身的 `MultiPartException`
        # 就地翻成 `HTTPException(400, <英文原文>)`（scope 里有 "app" 时），
        # 于是拦不到上面那条 —— 这里再兜一层，统一成中文口径，
        # 不漏英文给用户、也不与前端 10000 的说法打架。
        raise HTTPException(
            400, "上传内容无法解析（文件过多或格式异常），已拒绝。"
                 "若为文件夹请压缩成 .zip 再传。")
    raw = form.getlist("files")
    files = [f for f in raw if getattr(f, "filename", None)]
    rel_paths = form.get("rel_paths")
    return files, (rel_paths if isinstance(rel_paths, str) else None)


@app.post("/api/import/upload")
async def import_upload(request: Request, scope: Optional[str] = None):
    """B2 包内容解析（上传版）：把拖进窗口的文件存到临时目录后解析。

    返回的 `source` 是临时文件的绝对路径，可直接拿去调 `/api/import/install`。

    拖**文件夹**时前端会带上 `rel_paths`（与 `files` 同序的相对路径），
    含目录分隔符时按「整棵树 = 一个包」解析（详见 `_import_upload_tree`）。

    ⚠️ **不用** `files: list[UploadFile] = File(...)`：那条路被 Starlette 的
    `max_files=1000` 死死卡住，我们 10000 的上限永远到不了。改为手动解析表单
    并抬闸门（见 `_read_upload_form`），这样「第 10001 个」才会落到**我们**的
    计数逻辑里、用中文说清数值后拒绝。
    """
    files, rel_paths = await _read_upload_form(request)
    if not files:
        raise HTTPException(400, "没有收到文件")
    rel = _parse_rel_paths(rel_paths, len(files))
    saved, base = await _save_uploads(files, rel)
    if rel and any("/" in p for p in rel):
        # ★ 拖入文件夹：整棵树当一个包（否则会得到一堆「单文件」碎片 plan）
        return _import_upload_tree(saved, scope, base)
    s, results = _analyze_many(saved, scope)
    return {"ok": True, "scope": s.to_dict() if s else None, "plans": results}


@app.post("/api/import/install")
async def import_install(req: ImportReq):
    """B3 冲突三选后落地：覆盖 / 跳过 / 改名保留。

    B5：覆盖已有配置文件时按键名**继承你改过的值**（默认开启）。
    """
    _running_guard("导入插件")
    if not os.path.isfile(req.source):
        raise HTTPException(404, f"文件不存在（临时文件可能已被清理）：{req.source}")
    plan, s = _analyze_or_400(req.source, req.scope)
    if s is None:
        raise HTTPException(400, "尚未配置游戏目录")
    if req.mode not in ("skip", "overwrite", "rename"):
        raise HTTPException(400, f"未知的冲突处理方式：{req.mode}")
    if not plan.get("installable"):
        raise HTTPException(400, "这个包里没有可安装的插件或配置")

    if plan.get("is_release"):
        raise HTTPException(
            400, "这是 D2RLoader 官方发行包，请用「导入为新版本」而不是导入插件")

    try:
        r = importer.install(plan, s, DATA_DIR, mode=req.mode,
                             inherit_config=req.inherit_config,
                             only=req.only)
    except OSError as e:
        raise HTTPException(500, f"安装失败：{e}")
    state._pm_cache.clear()

    # 首次导入 → 把当前 config/patches 存为出厂基线（A4）
    if not os.path.isdir(statepack.baselines_dir(DATA_DIR, statepack._safe(s.key))):
        statepack.save_baseline(DATA_DIR, s)

    return {"ok": bool(r.get("ok")), "result": r,
            "scope": s.to_dict(), "plan": {
                "is_release": plan.get("is_release"),
                "plugins": [p["name"] for p in plan["plugins"]],
                "configs": [c["name"] for c in plan["configs"]],
                "patches": [p["name"] for p in plan["patches"]],
                "warnings": plan.get("warnings", []),
            }}


@app.post("/api/import/release")
async def import_release(req: ReleaseImportReq):
    """把官方发行包导入为一份新版本档案（A2），并存出厂基线（A4）。"""
    _running_guard("导入版本")
    if not os.path.isfile(req.source):
        raise HTTPException(404, f"文件不存在：{req.source}")
    lst, _ = state.scope_list()
    game = state.game_root()
    s, _, _ = state.find_scope(req.scope)
    if s is None:
        raise HTTPException(400, "尚未配置游戏目录")
    try:
        r = importer.import_release(DATA_DIR, req.source, s, lst or [s],
                                    game_dir=game, label=req.label)
    except importer.PackageError as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(500, f"建档失败：{e}")
    return {"ok": True, "result": r,
            "packs": statepack.list_state_packs(DATA_DIR)}


# ==================== Hub（插件分发中心，只读代理） ====================
# 2026-10-15（Hub 融合 P2）。设计见 docs/Hub融合可行性分析-2026-10-13.md §4.3：
#   · **服务端代理**：前端绝不直连外网 —— 统一超时与 UA、避开 WebView 的跨域与
#     代理问题，并且可以用 `HUB_CLIENT_STUB` 打桩
#   · 本轮三个端点都**不改任何文件**（list / meta 纯读；check-updates 只比对，
#     「安装与更新」属于 P3）。唯一写的是 `hub.lastCheckedAt` 这个时间戳
#   · Hub 不可用时降级成**明确的中文错误**（503 / 404 / 400 / 502），绝不让界面崩

#: `sort` / `type` 会原样传给远端，收成白名单，不把远端接口的取值开放给任意输入
HUB_SORTS = ("newest", "updated", "downloads", "rating")
HUB_TYPES = ("plugin", "patch", "both")


def _hub_client():
    """取 Hub 客户端。`HUB_CLIENT_STUB` 非空时用它（单测 / E2E 打桩，不联网）。"""
    if HUB_CLIENT_STUB is not None:
        return HUB_CLIENT_STUB
    return hub_client.HubClient(settings=state.settings)


# ==================== Hub 下载进度与取消（P4c） ====================
# 2026-10-15。为什么是「注册表 + 轮询」而不是 SSE / 后台队列：
#   · 插件包只有几 MB，下载在**一次请求内**完成 —— 引入任务队列会带来
#     幂等 / 重试 / 死信一整套新失败模式，收益为零；
#   · 前端本来就在轮询（`pollGameRunning` 每 8s），同一套心智，不多一个概念；
#   · 取消要能**打断正在读的字节**，所以客户端是分块读、每块检查一次取消标志。
#     ⚠ 因此 `/api/hub/install` 必须是**同步 `def`**（FastAPI 会把它丢进线程池）——
#       写成 `async def` 会占住事件循环，进度轮询根本得不到响应。
#
# 注册表只留最近 `HUB_PROGRESS_MAX` 条，长跑会话里不会无限增长。
HUB_PROGRESS = {}
HUB_PROGRESS_MAX = 20
_HUB_CANCEL = {}
#: 早到的取消请求：`token -> 时间戳`。
#: ⚠ 为什么需要它：安装端点跑在线程池、取消端点在事件循环上 —— 取消可能**先**被处理，
#: 那时任务还没登记，直接丢弃就等于「点了取消没用」（E2E 实测踩到）。记下来，
#: 等任务登记时立刻把它置位。有 TTL 与上限，不会无限增长。
_HUB_CANCEL_EARLY = {}
_HUB_CANCEL_EARLY_TTL = 120.0
_HUB_CANCEL_EARLY_MAX = 50
_HUB_PROGRESS_LOCK = threading.Lock()


def _hub_progress_new(token, slug):
    """登记一次下载。返回该记录（可变 dict，后续就地更新）。"""
    with _HUB_PROGRESS_LOCK:
        now = time.time()
        for k in [k for k, t in _HUB_CANCEL_EARLY.items()
                  if now - t > _HUB_CANCEL_EARLY_TTL]:
            _HUB_CANCEL_EARLY.pop(k, None)
        ev = threading.Event()
        # ★ 任务还没登记时用户就点了取消 → **立刻置位**，下载的第一个取消检查就命中
        if token in _HUB_CANCEL_EARLY:
            _HUB_CANCEL_EARLY.pop(token, None)
            ev.set()
        _HUB_CANCEL[token] = ev
        rec = {"token": token, "slug": str(slug or ""), "phase": "starting",
               "done": 0, "total": None, "percent": None,
               "cancelled": False, "error": "", "ok": None,
               "startedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        HUB_PROGRESS[token] = rec
        # 只留最近 N 条（插入序即时间序）
        while len(HUB_PROGRESS) > HUB_PROGRESS_MAX:
            old_key = next(iter(HUB_PROGRESS))
            if old_key == token:
                break
            HUB_PROGRESS.pop(old_key, None)
            _HUB_CANCEL.pop(old_key, None)
    return rec


def _hub_progress_update(token, **kw):
    if not token:
        return
    with _HUB_PROGRESS_LOCK:
        rec = HUB_PROGRESS.get(token)
        if rec is not None:
            rec.update(kw)


def _hub_progress_finish(token, ok, error=""):
    if not token:
        return
    with _HUB_PROGRESS_LOCK:
        rec = HUB_PROGRESS.get(token)
        if rec is not None:
            rec.update({"ok": bool(ok), "error": str(error or "")[:300],
                        "phase": "done"})
        _HUB_CANCEL.pop(token, None)


def _hub_cancel_flag(token):
    """给 `download_release(cancel=...)` 用的无参可调用对象。"""
    with _HUB_PROGRESS_LOCK:
        ev = _HUB_CANCEL.get(token)
    return ev.is_set if ev is not None else None


def _hub_http_error(e):
    """把 Hub 的类型化错误映射成 HTTP 状态 + **界面可直接显示**的中文文案。"""
    if isinstance(e, hub_client.HubCancelledError):
        return HTTPException(409, "下载已取消。")
    if isinstance(e, hub_client.HubOfflineError):
        return HTTPException(503, "无法连接 Hub（网络不可用或超时），请稍后再试。")
    if isinstance(e, hub_client.HubNotFoundError):
        return HTTPException(404, "Hub 上找不到该插件。")
    if isinstance(e, hub_client.HubHashMismatchError):
        return HTTPException(502, "下载内容校验失败，已丢弃。")
    if isinstance(e, hub_client.HubBadRequestError):
        return HTTPException(400, "Hub 拒绝了这次请求：%s" % e)
    return HTTPException(502, "Hub 返回异常：%s" % e)


@app.get("/api/hub/meta")
def hub_meta():
    """筛选字典（loader 版本 / 标签 / 上传上限）。

    ⚠️ UI 的筛选项**直接用这里的字典**，不许硬编码 —— hub 加标签时界面自动跟上
    （可行性分析 §4.5）。把 meta 一并代理过来也是同一个理由：前端不直连外网。
    """
    try:
        return {"ok": True, "meta": _hub_client().meta()}
    except hub_client.HubError as e:
        raise _hub_http_error(e)


@app.get("/api/hub/list")
def hub_list(q: str = "", type: str = "", tag: str = "",
                   sort: str = "newest", loader_version_id: str = "",
                   page: int = 1, page_size: int = 50):
    """Hub 列表（服务端代理转发）+ 标注「已入库 / 可更新」。

    `sort` / `type` 走**白名单**（理由见上面 HUB_SORTS 的注释）；
    其余参数只是搜索词，`urlencode` 已保证不会把 URL 拼坏。
    """
    if sort not in HUB_SORTS:
        raise HTTPException(400, "不支持的排序方式：%s（可用：%s）"
                            % (sort, "、".join(HUB_SORTS)))
    if type and type not in HUB_TYPES:
        raise HTTPException(400, "不支持的插件类型：%s（可用：%s）"
                            % (type, "、".join(HUB_TYPES)))
    if page < 1 or page_size < 1:
        raise HTTPException(400, "page / page_size 必须是正整数")
    try:
        data = _hub_client().list_plugins(
            q=q, type=type, tag=tag, sort=sort,
            loader_version_id=loader_version_id, page=page, page_size=page_size)
    except hub_client.HubError as e:
        raise _hub_http_error(e)
    # 「已入库 / 可更新」按**本地索引**对照；与 hub 的返回只做只读拼接
    entries = _library().load_index().get("entries") or []
    items = hub_client.annotate_local(data.get("items") or [], entries)
    return {"ok": True, "items": items, "page": data.get("page"),
            "pageSize": data.get("pageSize"), "total": data.get("total")}


@app.post("/api/hub/check-updates")
async def hub_check_updates():
    """检查库内「hub 来源」的条目有没有新版本。

    **只比对、不安装**：默认只提示（与项目「不静默改用户环境」的原则一致）。
    判定用 `latestRelease.sha256`，**不用版本号字符串** —— hub 的 `version`
    实测有 `beta` / `Release` / `0.9.36-release`，拿它比大小会得出荒唐结论。
    旧索引里没有 `hub` 字段的条目**不参与**比对（无从比较），但它们照常可用。
    """
    lib = _library()
    idx = lib.load_index()
    entries = idx.get("entries") or []
    try:
        updates = _hub_client().check_updates(entries)
    except hub_client.HubError as e:
        raise _hub_http_error(e)
    # 记一次「上次检查时间」：**只动本来就带 hub 的条目**，旧条目一个字节都不碰。
    # 写失败不影响结果（库目录只读等）——检查本身已经完成了。
    try:
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        touched = 0
        for e in entries:
            if isinstance(e.get("hub"), dict):
                e["hub"]["lastCheckedAt"] = now
                touched += 1
        if touched:
            lib.save_index(idx)
    except OSError:
        pass
    return {"ok": True, "updates": updates, "count": len(updates),
            "tracked": len(hub_client.local_hub_index(entries))}


# ==================== T10：批量勾选 ====================
# 远端没有 requires[]（实测 list/detail 都没有，P3 设计稿里的依赖声明未上线），
# 闭包按 slug 近缘关系推（同一作者/同前缀），解包后再按真实文件名精修；
# 同名冲突预检只列**启用态**，主键一律 pkg_dir。

class HubBatchReq(BaseModel):
    slugs: list = []
    scope: Optional[str] = None
    mode: str = "new"
    enable: bool = False
    token: str = ""


def _hub_batch_states(lib):
    """{pkg_dir: state}：预检用的当前启用态（两种 installed 形态都认）。"""
    out = {}
    for e in (lib.load_index().get("entries") or []):
        if isinstance(e, dict) and e.get("pkg_dir"):
            out[str(e.get("pkg_dir"))] = _lib_installed_state(e.get("installed"))
    return out


@app.post("/api/hub/batch-plan")
def hub_batch_plan(req: HubBatchReq):
    """批量勾选的**预检**（T10）：闭包顺序 + 同名冲突，只算不装。

    返回给前端确认弹窗：
    - `order`：建议安装顺序（被依赖者在前）
    - `autoAdded`：闭包自动补上的 slug（非玩家直接勾）
    - `missingDeps`：本批满足不了的依赖（照实给，不静默）
    - `conflicts`：同名 stem 且**启用中**的条目（装上会顶掉谁，先说清楚）
    - `alreadyInstalled`：勾了但库里已有同版本 → 提示跳过
    """
    slugs = [str(x or "").strip() for x in (req.slugs or []) if str(x or "").strip()]
    if not slugs:
        raise HTTPException(400, "没有勾选任何插件")
    lib = _library()
    entries = lib.load_index().get("entries") or []
    local = hub_client.local_hub_index(entries)

    # 近缘闭包候选：slug → {stem, provides, needs}（远端无依赖字段，
    # 用 slug 相互关系做保守推断：同名前缀家族互相视为可满足）
    cands = {}
    for slug in set(slugs) | set(local.keys()):
        stem = _hub_slug_stem(slug)
        cands[slug] = {"stem": stem, "provides": [stem], "needs": []}
    for slug, info in cands.items():
        # 家族推断：slug 的去掉尾部变体（-controller / -core / -patch）
        base = _hub_slug_family(slug)
        for other in cands:
            if other != slug and _hub_slug_family(other) == base:
                cands[slug]["needs"].append(_hub_slug_stem(other))

    order, auto, missing = hub_batch.collect_requires_closures(slugs, cands)

    already = []
    for slug in slugs:
        loc = local.get(slug)
        if loc:
            already.append({"slug": slug, "lib_name": loc.get("lib_name"),
                            "pkg_dir": loc.get("pkg_dir")})

    batch_stems = {_hub_slug_stem(s) for s in order}
    conflicts = hub_batch.find_stem_conflicts(
        entries, _hub_batch_states(lib), batch_stems)

    return {"ok": True, "order": order, "autoAdded": auto,
            "missingDeps": missing, "conflicts": conflicts,
            "alreadyInstalled": already,
            "note": ("按声明顺序安装；自动补上 %d 个依赖包" % len(auto))
                    if auto else ""}


def _hub_slug_stem(slug):
    return str(slug or "").rsplit("/", 1)[-1].lower()


def _hub_slug_family(slug):
    """slug 的家族名：去掉尾部变体段（-controller / -core / -hd 等）。"""
    parts = _hub_slug_stem(slug).split("-")
    return "-".join(parts[:2]) if len(parts) > 2 else _hub_slug_stem(slug)


@app.get("/api/hub/progress")
def hub_progress(token: str = ""):
    """查下载进度（前端每 ~400ms 轮询一次）。

    `token` 为空时返回全部任务 —— 便于界面一次看到「正在下的有哪些」。
    任务不存在时 `task` 为 None（不是错误：可能刚开始、也可能已被清理）。
    """
    with _HUB_PROGRESS_LOCK:
        def _view(rec):
            d = dict(rec)
            # `cancelable`：**还有取消句柄**才为真。界面据此决定「取消」按钮有没有意义
            # （任务已结束时句柄会被收掉 —— 再点也只是幂等的空操作）。
            d["cancelable"] = d.get("token") in _HUB_CANCEL
            return d
        if token:
            rec = HUB_PROGRESS.get(token)
            return {"ok": True, "task": _view(rec) if rec is not None else None}
        return {"ok": True, "tasks": [_view(v) for v in HUB_PROGRESS.values()]}


@app.post("/api/hub/cancel")
async def hub_cancel(req: HubCancelReq):
    """取消下载。**幂等**，且**记得住**刚刚到达的取消。

    · 任务已登记 → 置位标志（下载循环的下一块就中断），返回 cancelled=True
    · 任务**还没**登记（请求正在路上）→ 记下来，登记时立刻置位，返回
      cancelled=True + early=True。**绝不允许静默丢一次取消**（实测竞态）。
    · token 为空 → cancelled=False（无可取消的东西）
    

    只是**置一个标志位** —— 真正中断发生在下载循环的下一块之前（见 hub_client），
    所以这个端点瞬间返回，不会等下载收尾。
    """
    token = (req.token or "").strip()
    if not token:
        return {"ok": True, "cancelled": False}
    with _HUB_PROGRESS_LOCK:
        ev = _HUB_CANCEL.get(token)
        rec = HUB_PROGRESS.get(token)
        if rec is not None:
            rec["cancelled"] = True
        if ev is not None:
            ev.set()
            return {"ok": True, "cancelled": True}
        # 任务还没登记（请求正在路上）→ **记下来**，登记时立刻生效。
        # 不这么做就等于「点了取消但被静默丢掉」——实测竞态，见 _HUB_CANCEL_EARLY 注释。
        _HUB_CANCEL_EARLY[token] = time.time()
        while len(_HUB_CANCEL_EARLY) > _HUB_CANCEL_EARLY_MAX:
            k = min(_HUB_CANCEL_EARLY, key=_HUB_CANCEL_EARLY.get)
            _HUB_CANCEL_EARLY.pop(k, None)
    return {"ok": True, "cancelled": True, "early": True}


#: 单次最多翻多少条（前端按 20 条一批分次调用；这里是服务端兜底闸）
HUB_TRANSLATE_MAX = 200
#: 单条原文长度上限：超长的（多半是整篇说明）直接丢弃并计入 `dropped`，
#: 不做静默截断 —— 截断会把译文翻成半句，比不翻更糟。
HUB_TRANSLATE_MAXLEN = 5000


@app.post("/api/hub/translate")
async def hub_translate(req: HubTranslateReq):
    """把 Hub 的远端文案（名称 / 简介 / 详细说明 / 标签）翻成中文。

    与 `/api/files/translate-names` 的区别：那个会按「文件名 / 段名」的规则做归一
    （去掉扩展名、去掉方括号），**不能拿来翻任意句子** —— 键会对不上、内容也会被改坏。
    这里只做「去空白 + 丢空/丢非字符串 + 去重 + 长度闸」，**键就是用户看到的原文**。

    失败**不阻断**（与两个 summaries 端点同口径）：引擎未配置 / 不可达时，
    如实返回 `error`，界面照常显示英文，不弹一个挡路的红框。
    """
    texts, dropped = [], 0
    seen = set()
    for item in (req.texts or []):
        if not isinstance(item, str):
            dropped += 1
            continue
        t = item.strip()
        if not t or t in seen or len(t) > HUB_TRANSLATE_MAXLEN:
            dropped += 1
            continue
        seen.add(t)
        texts.append(t)
    if len(texts) > HUB_TRANSLATE_MAX:
        texts = texts[:HUB_TRANSLATE_MAX]
    if not texts:
        return {"ok": True, "map": {}, "count": 0, "skipped": 0,
                "dropped": dropped, "error": ""}

    eng = state.settings.get("engine", "baidu")
    tgt = state.settings.get("target_lang", "zh")
    tr = state.translator
    skipped = sum(1 for t in texts if tr.cached(eng, tgt, t) is not None)
    try:
        # 网络 IO 阻塞 → 丢线程池，别卡住事件循环（与 /api/files/translate-names 同做法）
        results = await asyncio.to_thread(tr.translate_batch, texts)
    except EngineError as e:
        return {"ok": True, "map": {}, "count": 0, "skipped": skipped,
                "dropped": dropped, "error": str(e)}
    except Exception as e:                          # noqa: BLE001
        return {"ok": True, "map": {}, "count": 0, "skipped": skipped,
                "dropped": dropped, "error": "%s: %s" % (type(e).__name__, e)}

    out = {t: results.get(t, "") for t in texts if results.get(t)}
    return {"ok": True, "map": out, "count": len(out), "skipped": skipped,
            "dropped": dropped, "error": ""}


def _hub_release_of(client, slug, release_id=None):
    """从插件详情里取出要装的那个 release（**必须带 sha256**）。

    ⚠️ **拿不到 sha256 就拒绝安装** —— 不能校验哈希，等于把「传坏了 / 被换了」
    的东西一起装进用户机器。这是硬规则，不是可选项。
    """
    detail = client.plugin_detail(slug)
    rel = None
    if release_id:
        for r in (detail.get("releases") or []):
            if isinstance(r, dict) and str(r.get("id")) == str(release_id):
                rel = r
                break
        if rel is None:
            raise HTTPException(404, "该插件没有这个版本（releaseId=%s）" % release_id)
    else:
        rel = hub_client.latest_release(detail)
    if not isinstance(rel, dict) or not rel.get("id"):
        raise HTTPException(502, "Hub 没给出可安装的版本信息。")
    if not str(rel.get("sha256") or "").strip():
        raise HTTPException(502, "Hub 没给出该版本的 sha256，无法校验，已拒绝安装。")
    return detail, rel


@app.post("/api/hub/install")
def hub_install(req: HubInstallReq):
    """从 Hub 下载 → 校验 sha256 → 解压 → 复用既有导入流水线入库。

    ⚠️ **同步 `def`（不是 `async def`）**：下载要能报进度、能被取消，
    所以客户端是分块读 + 每块查一次取消标志。写成 `async def` 会占住事件循环，
    `/api/hub/progress` 根本得不到响应（P4c 实测踩到才改过来的）。
    

    三条设计约束（可行性分析 §4.1 / §4.4）：
    · **下载页 ≠ 安装页**：默认只入库、不启用（与 `/api/library/import` 一致）。
    · `mode="new"`（默认）：**并存为新条目**（撞名自动加 ` (2)`），零原地改写。
    · `mode="replace"`：装新版 + **把启用状态切过去**，而**旧条目原样保留** ——
      旧版文件一个字节都不动，所以「回滚」就是把它重新启用。比库内原地覆盖安全得多，
      也不会丢掉用户在旧版本上改过的配置。

    下载到的东西只落在**库**里；只有 `enable` 或「原本就是启用状态」才会写使用目录，
    这时才走 `_running_guard`（游戏跑着时 dll 被占用，写会写坏文件）。
    """
    slug = (req.slug or "").strip()
    if not slug:
        raise HTTPException(400, "缺少 slug —— 要校验 sha256 必须先拿到插件详情。")
    if req.mode not in ("new", "replace"):
        raise HTTPException(400, "不支持的 mode：%s（可用：new、replace）" % req.mode)

    client = _hub_client()
    lib = _library()
    lib.ensure_dirs()
    tags = [t.strip() for t in (req.tags or "").split(",") if t.strip()]
    token = (req.token or "").strip()
    if token:
        _hub_progress_new(token, slug)

    # ★ 规则表**先行**校验：与 `/api/library/import` 同一个理由 ——
    #   缺规则表时若先走到解压/扫描，打包漏收数据文件的缺陷会被「正常报错」掩盖。
    _rules = plugin_rules.load_modules(PLUGIN_RULES_DIR)
    rules = _rules["rules"]
    if not rules:
        raise HTTPException(
            500, "导入规则表是空的 —— 没有任何规则可匹配，拒绝盲导入。"
                 "这是打包漏收数据文件造成的，请重新打包（spec 要带 configview/rules）。")

    idx = lib.load_index()
    entries = idx.get("entries") or []
    local = hub_client.local_hub_index(entries)
    old = local.get(slug) if req.mode == "replace" else None
    if req.mode == "replace" and not old:
        raise HTTPException(400, "库里没有 hub 来源的「%s」，无法替换；请用 mode=new。"
                            % slug)

    # 旧条目原本是不是「启用中」——决定了 replace 之后要不要把启用状态切过去
    old_enabled = False
    if old:
        oe = lib.find_entry(idx, old.get("lib_name"), old.get("pkg_dir"))
        if oe is not None:
            old_enabled = _lib_installed_state(oe.get("installed")) == "enabled"

    pm = state.get_pm(req.scope)
    will_touch_usage = bool(req.enable or old_enabled)
    if will_touch_usage:
        # 游戏在跑 → 一律拦下（写使用目录就是写游戏目录）
        _running_guard("从 Hub 安装插件")

    # ① 取版本信息（含 sha256）；Hub 不可用时给中文降级文案
    try:
        detail, rel = _hub_release_of(client, slug, req.release_id)
    except hub_client.HubError as e:
        raise _hub_http_error(e)

    tmp_root = tempfile.mkdtemp(prefix="d2rl_hub_install_")
    # atexit 兜底：中途抛异常时 finally 仍会跑，但被 kill 的路径只有 atexit 管得住
    atexit.register(shutil.rmtree, tmp_root, ignore_errors=True)
    added, failed, notes, tmp_dirs = [], [], [], []
    got = {}
    zip_path = os.path.join(tmp_root, str(rel.get("fileName") or (slug + ".zip")))
    try:
        # ② 下载 + 校验（哈希不符会抛 HubHashMismatchError，且不留半截文件）
        #    有 token 时边下边报进度，并允许取消。
        def _on_prog(done, total):
            _hub_progress_update(
                token, phase="downloading", done=done, total=total,
                percent=(int(done * 100 / total) if total else None))

        _hub_progress_update(token, phase="downloading")
        try:
            got = client.download_release(
                rel["id"], zip_path, expect_sha256=rel.get("sha256"),
                on_progress=(_on_prog if token else None),
                cancel=_hub_cancel_flag(token) if token else None)
        except hub_client.HubCancelledError as e:
            # ★ 取消**不是故障**：返回 200 + cancelled=true，让界面如实说「已取消」，
            #   而不是弹一个红色的「失败」。必须排在 `except HubError` 之前 ——
            #   HubCancelledError 是 HubError 的子类。
            _hub_progress_finish(token, ok=False, error="已取消")
            for d in tmp_dirs:
                shutil.rmtree(d, ignore_errors=True)
            shutil.rmtree(tmp_root, ignore_errors=True)
            return {"ok": False, "cancelled": True, "added": [], "failed": [],
                    "notes": ["下载已取消，未写入任何文件。"], "switched": None,
                    "enabled": [], "error": str(e)}
        except hub_client.HubError as e:
            _hub_progress_finish(token, ok=False, error=str(e)[:200])
            raise _hub_http_error(e)
        notes.append("已校验 sha256（%s…）" % got["sha256"][:16])

        # ③ 解压（复用既有的 zip-slip 防护 + TMP_EXTRACT_DIR + finally 清理）
        _hub_progress_update(token, phase="extracting")
        try:
            tmp_dirs.append(_extract_zip(zip_path))
        except Exception as ex:
            raise HTTPException(400, "解压失败：%s: %s" % (type(ex).__name__, ex))

        hub_meta = {
            "slug": slug,
            "pluginId": detail.get("id"),
            "releaseId": rel.get("id"),
            "version": rel.get("version"),
            "sha256": got["sha256"],
            "fileName": rel.get("fileName"),
            "sizeBytes": got["sizeBytes"],
            "updatedAt": rel.get("publishedAt") or detail.get("updatedAt"),
            "sourceUrl": detail.get("sourceUrl"),
            "fetchedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "lastCheckedAt": None,
        }
        if old:
            # 记下「从哪个版本更新来的」——回滚时用户能对上号
            hub_meta["updatedFrom"] = {"libName": old.get("lib_name"),
                                       "sha256": old.get("sha256"),
                                       "version": old.get("version")}

        # ④ 扫描 + 入库（完全复用既有流水线）
        _hub_progress_update(token, phase="importing")
        for d in tmp_dirs:
            res = plugin_package.scan_package(d, rules)
            for pkg in res["packages"]:
                if pkg["kind"] != plugin_rules.KIND_PRIMARY:
                    notes.append("跳过非本体包（%s）—— 只入库插件本体" % pkg.get("kind"))
                    continue
                try:
                    e = _import_one_package(
            lib, d, pkg, tags, hub=hub_meta,
            # 详情端点的 author 是对象，列表端点是字符串 —— 归一后再落库
            author=library_view._author_name(detail.get("author")))
                    added.append({"lib_name": e["lib_name"],
                                  "pkg_dir": e.get("pkg_dir"), "stem": e["stem"],
                                  "sha256": e["sha256"], "size": e["size"],
                                  "target": pkg["target"],
                                  "extras": len(pkg["items"]) - 1,
                                  "readme": pkg.get("readme")})
                except Exception as ex:
                    failed.append({"path": os.path.basename(d),
                                   "error": "%s: %s" % (type(ex).__name__, ex)})
            for u in list(res["unmatched"]):
                notes.append("未识别：%s（%s）" % (u["name"], u["reason"]))
    finally:
        for d in tmp_dirs:
            shutil.rmtree(d, ignore_errors=True)
        shutil.rmtree(tmp_root, ignore_errors=True)

    # ⑤ 启用状态：默认不启用；replace 且旧版原本启用时，把状态切到新条目
    enabled, switched = [], None
    if added and (req.enable or old_enabled):
        if pm is None:
            notes.append("已入库，但未启用：未配置 D2RLoader 目录")
        else:
            # ★ 顺序：**先停用旧的，再启用新的**。
            #   反过来（先启新、后停旧）一旦停用失败，使用目录里会同时存在两个版本
            #   —— 游戏可能两个都加载。先停后启最坏情况是「暂时一个都没启用」，
            #   无害且可重试。
            if old_enabled and old:
                try:
                    lib.set_installed(old["lib_name"], False, pm.plugins_dir,
                                      config_dir=pm.config_dir,
                                      target_dirs=pm.target_dirs(),
                                      pkg_dir=old.get("pkg_dir"))
                    switched = {"disabled": old["lib_name"]}
                except Exception as ex:
                    notes.append("停用旧版本失败（%s）：%s"
                                 % (old.get("lib_name"), ex))
            ok_new = []
            for a in added:
                try:
                    # ★ 传 pkg_dir 消歧：新旧版本**同名**（同 lib_name、不同 pkg_dir），
                    #   只按 lib_name 会命中旧条目 → 明明启用了新版，使用目录里还是旧版。
                    r = lib.set_installed(a["lib_name"], True, pm.plugins_dir,
                                          config_dir=pm.config_dir,
                                          target_dirs=pm.target_dirs(),
                                          pkg_dir=a.get("pkg_dir"))
                    if r.get("ok"):
                        ok_new.append({"lib_name": a["lib_name"],
                                       "actions": r.get("actions") or []})
                    else:
                        failed.append({"path": a["lib_name"],
                                       "error": "入库成功但启用失败：%s"
                                                % (r.get("error") or "未知原因")})
                except Exception as ex:
                    failed.append({"path": a["lib_name"],
                                   "error": "启用失败：%s: %s"
                                            % (type(ex).__name__, ex)})
            enabled = ok_new
            if switched and not ok_new and old:
                # 新版没启用成功 → 把旧的启回来（不留「一个都没启用」的状态）
                try:
                    lib.set_installed(old["lib_name"], True, pm.plugins_dir,
                                      config_dir=pm.config_dir,
                                      target_dirs=pm.target_dirs(),
                                      pkg_dir=old.get("pkg_dir"))
                    notes.append("新版启用失败，已把旧版本重新启用（回滚完成）")
                except Exception as ex:
                    notes.append("★ 新版启用失败，且旧版回滚也失败：%s —— 请手动处理" % ex)

    if old:
        notes.append("旧版本条目仍完整保留在库里（%s）—— 想回滚就把它重新启用。"
                     % old.get("lib_name"))
    # ★ 进度收尾：**成功路径也必须收**。第一版只在「取消 / HubError」两处收了进度，
    #   结果包装完了、进度记录还停在 importing（`tests/test_hub_p4c.py` 抓到）。
    _hub_progress_finish(token, ok=not failed)
    return {"ok": not failed, "mode": req.mode, "slug": slug,
            "release": {"releaseId": rel.get("id"), "version": rel.get("version"),
                        "fileName": rel.get("fileName"),
                        "sha256": got.get("sha256"),
                        "sizeBytes": rel.get("sizeBytes")},
            "added": added, "failed": failed, "notes": notes,
            "enabled": enabled, "switched": switched}


@app.post("/api/hub/batch-install")
def hub_batch_install(req: HubBatchReq):
    """批量勾选安装（T10）：按预检给出的顺序逐个调 `hub_install`。

    ★ **部分成功要如实报**：中间某个失败不让前面已入库的白装 ——
    成功/失败各自成列表返回；某个 slug 抛 HubError 只记进 `failed`，
    后面的照常继续。跳过策略：`alreadyInstalled`（库里已有同 slug）
    默认跳过 —— 批量勾选常见于「把缺的补齐」，重装已有的既慢又无意义。

    冲突与闭包是**装之前** `batch-plan` 的职责：这里只执行，不做二次弹窗
    （前端确认后才会带着 slugs 进来）。
    """
    slugs = [str(x or "").strip() for x in (req.slugs or []) if str(x or "").strip()]
    if not slugs:
        raise HTTPException(400, "没有勾选任何插件")

    lib = _library()
    entries = lib.load_index().get("entries") or []
    local = hub_client.local_hub_index(entries)

    done, skipped, failed = [], [], []
    for slug in slugs:
        if slug in local and req.mode == "new":
            skipped.append({"slug": slug,
                            "why": "库里已有（同 slug），默认跳过；要重装请单装并选替换"})
            continue
        try:
            sub = HubInstallReq(slug=slug, release_id=None, mode=req.mode,
                                enable=req.enable, scope=req.scope,
                                token=req.token)
            r = hub_install(sub)
            if r.get("ok"):
                done.append({"slug": slug,
                             "added": [a.get("lib_name")
                                       for a in (r.get("added") or [])],
                             "version": (r.get("release") or {}).get("version")})
            else:
                failed.append({"slug": slug, "error":
                               ((r.get("failed") or [{}])[0].get("error")
                                or "未知原因")})
        except hub_client.HubError as e:
            failed.append({"slug": slug, "error": str(e)})
        except HTTPException as e:
            failed.append({"slug": slug, "error": str(e.detail)})
        except Exception as e:                  # noqa: BLE001
            failed.append({"slug": slug,
                           "error": "%s: %s" % (type(e).__name__, e)})

    return {"ok": not failed and bool(done or skipped),
            "done": done, "skipped": skipped, "failed": failed,
            "total": len(slugs)}


# ==================== 插件库：统一列表（Hub 融合 P4a） ====================
# 2026-10-15。用户要求：把「插件库」页换成 Hub 风格的新版，**本地条目与在线 Hub
# 条目混排在同一个列表**，每条带状态（当前安装 / 可更新 / 已下载 / 未下载）。
#
# 分工（与项目三层一致）：
#   · 合并 / 状态判定 / 筛选排序分页 —— 全在 `configview/library_view.py`（**纯函数**，可单测）
#   · 本端点只做「取数 + 编排」：读本地索引、拉 Hub 列表、调用纯函数、组装响应
#   · 前端只渲染，不自己再猜状态
#
# ⚠️ Hub 拉不到时**降级**：照常返回本地那部分，并把原因放进 `hubError` 给界面显示。
#    绝不因为外网不通就让整个插件库页打不开。

LIB_SORTS = library_view.SORTS
LIB_TYPES = library_view.TYPES
LIB_SOURCES = library_view.SOURCES

#: 「不分页」的哨兵值：本地侧条目有界（= 库里条目数），一次给全。
#: 用它而不是 `0`（`query()` 里 `0` 会被 `max(1, ...)` 夹成 1，反而只剩一条）。
_NO_PAGE_LIMIT = 10 ** 9


@app.get("/api/library/unified")
def library_unified(q: str = "", type: str = "", tag: str = "",
                          source: str = "", sort: str = "newest",
                          page: int = 1, page_size: int = 50,
                          with_hub: bool = True, scope: Optional[str] = None):
    """插件库的统一列表：本地条目 + 在线 Hub 条目（混排）。

    ⚠ 本函数参数名 `type` 遮蔽了内置 `type()` —— 下面所有「取异常类名」
      都必须用 `_builtin_type(e)`（模块顶部从 builtins 取的别名）。
      2026-12-13 实测踩雷：Hub 超时降级分支 `% (type(e).__name__, e)`
      直接 TypeError，插件库页整页 500。

    **分页语义（2026-10-15 调整）**：`page` / `page_size` 只作用于**在线侧**；
    本地侧始终全量返回（有界）。理由见函数体里的长注释 —— 对合并表整体分页会把
    没有更新时间的本地条目整体截到最后几页，导致本地行的状态标签消失。
    响应里 `hubTotal` 是过滤后的在线总数，`pageSize` 是每页在线条数。
    """
    if sort not in LIB_SORTS:
        raise HTTPException(400, "不支持的排序方式：%s（可用：%s）"
                            % (sort, "、".join(LIB_SORTS)))
    if type not in LIB_TYPES:
        raise HTTPException(400, "不支持的插件类型：%s" % type)
    if source not in LIB_SOURCES:
        raise HTTPException(400, "不支持的来源筛选：%s" % source)
    if page < 1 or page_size < 1:
        raise HTTPException(400, "page / page_size 必须是正整数")

    lib = _library()
    entries = [e for e in (lib.load_index().get("entries") or [])
               if isinstance(e, dict)]

    # 把「展示名」补上 —— 与 /api/plugins、/api/library 用同一份 override 口径，
    # 否则同一个插件在三个页面显示三个名字（项目踩过这个坑）。
    overrides = load_overrides(_name_overrides_path())
    for e in entries:
        stem = e.get("stem") or ""
        e["display_name"] = overrides.get(stem) or stem or e.get("lib_name") or ""

    hub_items, hub_error = [], ""
    if with_hub:
        try:
            hub_items = _hub_client().list_all_plugins()
        except hub_client.HubError as e:
            # 降级而不是报错：离线/超时不该让本地库打不开
            hub_error = str(e)
        except Exception as e:                     # noqa: BLE001
            hub_error = "%s: %s" % (_builtin_type(e).__name__, e)

    merged = library_view.merge_items(entries, hub_items)

    # ★ 2026-10-15（遗留清单第 1 项）：**分页只作用于在线侧**。
    #
    # 为什么不能像原来那样对「合并后的整张表」分页：合并表按更新时间倒序，
    # 而**本地条目大多没有更新时间**（纯本地条目 updatedAt 为空 → 排最后）。
    # 一旦 page_size 小于总数，本地条目就全被截到最后一页 —— 前端拿不到它们
    # 对应的统一条目 → `_hubFor()` 落空 → 本地行的「当前安装 / 可更新 / 已下载」
    # 标签**集体消失**（这是把 page_size 调小后立刻能复现的坑）。
    #
    # 分开就干净了：本地侧条目数 = 库里条目数（有界，几十条），一次给全；
    # 在线侧才是会长到几千条的那一边，由 page / page_size 按页取。
    # ⚠ 注意这里**不减少**对 Hub 的请求量（配对要拿全量远端列表才能算状态），
    #   减少的是**发给浏览器的体积与渲染量**。
    local_side = [x for x in merged if x.get("source") != "hub"]
    hub_side = [x for x in merged if x.get("source") == "hub"]
    if source == "hub":
        local_side = []                    # 只看在线
    elif source == "local":
        hub_side = []                      # 只看本地（"both" 归本地侧：它本地有副本）
    lp = library_view.query(local_side, q=q, type=type, tag=tag, source="",
                            sort=sort, page=1, page_size=_NO_PAGE_LIMIT)
    hp = library_view.query(hub_side, q=q, type=type, tag=tag, source="",
                            sort=sort, page=page, page_size=page_size)
    tags = sorted({t for it in merged for t in (it.get("tags") or []) if t})
    return {
        "ok": True,
        "hubError": hub_error,
        "hubCount": len(hub_items),
        "summary": library_view.summarize(merged),
        "tags": tags,                              # 远端 + 本地标签合并后的筛选项
        "libTags": lib.get_tags(),                 # 本地自己维护的标签（增删用）
        "libDir": lib.dir,
        "items": lp["items"] + hp["items"],
        "total": lp["total"] + hp["total"],
        "page": page,
        "pageSize": page_size,
        # 在线侧（过滤后）的总数 —— 前端据此判断「还有没有下一页」
        "hubTotal": hp["total"],
        "hubPage": page,
        "hubPageSize": page_size,
        "localCount": lp["total"],
    }


@app.get("/api/library/detail")
def library_detail(key: str = "", scope: Optional[str] = None):
    """单个条目的完整信息（库页二级详情用，2026-10-15 Hub 融合 P4b）。

    `key` 就是统一列表里那条的 `key`（`hub:<slug>` 或 `local:<pkgDir>/<libName>`），
    前端不需要自己拼装身份。

    组装三块：
      · `item`     —— 统一列表里那一条（状态/来源/版本/作者…）
      · `local`    —— 本地条目的**完整视图**（三态 / 三维度 / 配置 / 日志，复用 `/api/library` 那套）
      · `hub`      —— Hub 详情（简介/详细说明/标签/releases 版本历史）
      · `versions` —— **逐版带状态**的清单（当前安装 / 可更新 / 已下载 / 未下载）
    Hub 拉不到时照常返回本地那两块，并把原因放进 `hubError`（详情页不该打不开）。
    """
    key = (key or "").strip()
    if not key:
        raise HTTPException(400, "缺少 key")
    lib = _library()
    idx = lib.load_index()
    entries = [e for e in (idx.get("entries") or []) if isinstance(e, dict)]
    overrides = load_overrides(_name_overrides_path())
    for e in entries:
        stem = e.get("stem") or ""
        e["display_name"] = overrides.get(stem) or stem or e.get("lib_name") or ""

    hub_items, hub_error = [], ""
    try:
        hub_items = _hub_client().list_all_plugins()
    except hub_client.HubError as e:
        hub_error = str(e)
    except Exception as e:                              # noqa: BLE001
        hub_error = "%s: %s" % (type(e).__name__, e)

    merged = library_view.merge_items(entries, hub_items)
    item = None
    for it in merged:
        if it.get("key") == key:
            item = it
            break
    if item is None:
        raise HTTPException(404, "找不到这个条目：%s" % key)

    # 本地完整视图：复用 /api/library 那一套（三态/三维度/配置/日志都在里面）
    local = None
    if item.get("libName"):
        try:
            plugins_dir, logs_dir = _lib_scope_paths(scope)
            if plugins_dir:
                rows = lib.list_entries(plugins_dir,
                                        target_dirs=_lib_scope_targets(scope))
            else:
                rows = idx.get("entries") or []
            for v in _lib_view(rows, logs_dir):
                if v.get("lib_name") == item["libName"] and \
                        (v.get("pkg_dir") or "") == (item.get("pkgDir") or ""):
                    local = v
                    break
        except Exception as e:                          # noqa: BLE001
            hub_error = hub_error or ("读取本地详情失败：%s" % e)

    # Hub 详情（含版本历史）。⚠️ 不带 comments —— 明确不做评分/评论（可行性分析 §8）
    hub, releases = None, []
    if item.get("slug"):
        try:
            hub = _hub_client().plugin_detail(item["slug"])
            releases = hub.get("releases") or []
            if not releases and isinstance(hub.get("latestRelease"), dict):
                releases = [hub["latestRelease"]]
            hub = dict(hub)
            hub.pop("comments", None)
        except hub_client.HubError as e:
            hub_error = hub_error or str(e)

    versions = library_view.version_rows(
        item.get("localVersions") or [], releases,
        latest_sha=item.get("remoteSha256") or "")
    return {"ok": True, "key": key, "item": item, "local": local,
            "hub": hub, "versions": versions, "hubError": hub_error}


# ==================== 环境与进程 ====================

@app.get("/api/game/running")
def game_running():
    """E7：游戏是否在运行（在跑时所有写操作都会被阻止）。

    ★ 2026-11-01（用户报「进程没了但界面还显示正在运行」）：
      这个响应以前只有 ``{"running": bool}`` —— 界面说不出「到底是谁在跑」，
      用户拿任务管理器一对就发现对不上，也没法自助排查。现在多给两项：

      - ``processes``：命中的进程明细 ``[{"pid","name"}]``（界面显示 PID，
        用户能直接用任务管理器核对，不用猜）
      - ``error``：本次快照失败的原因（成功时是空串）。**跑不跑得准要看它** ——
        `gameproc.is_game_running`` 在快照失败时故意返回 False（放行），
        光看 running=False 分不清「真没跑」还是「没测出来」。

    每次调用都是**现开一次 toolhelp32 快照**，没有任何缓存 —— 这点很关键：
    界面卡在「正在运行」时，先看这个接口的返回，就能分清是**后端认为还在跑**
    还是**前端没刷新**。
    """
    _reap_children()
    procs = gameproc.list_game_processes()
    return {"running": bool(procs), "processes": procs,
            # ★ 2026-11-02：已退出但残留的同名进程（线程 0）单独报，**不算运行中**。
            #   以前它们会被当成「还在跑」，界面就永远显示「已在运行」。
            "ghosts": gameproc.ghost_processes(),
            "error": gameproc.last_error() or ""}


class QuickBtnReq(BaseModel):
    op: str                      # add | del
    index: int = 0               # del：要删的按钮号（buttons.N 的 N）


def _relabel_last_button(text, label):
    """把最后一个 [buttons.N] 块的 label 行换成指定文字（追加新按钮用）。"""
    import re as _re
    lines = text.splitlines(keepends=True)
    last = None
    pat = _re.compile(r"^\[buttons\.(\d+)\]$")
    for i, l in enumerate(lines):
        if pat.match(l.strip()):
            last = i
    if last is None:
        return text
    end = len(lines)
    for i in range(last + 1, len(lines)):
        t = lines[i].strip()
        if t.startswith("[") and t.endswith("]"):
            end = i
            break
    for i in range(last + 1, end):
        if lines[i].strip().startswith("label"):
            lines[i] = 'label = "%s"\n' % label
            break
    return "".join(lines)


@app.post("/api/player/stash/quick-btn")
def player_quick_btn(req: QuickBtnReq):
    """快捷页按钮的**增 / 删**（S3 改版补，2026-11-22）。

    add：append_subtable_row 复制最后一条（序号自动 +1），label 改「新按钮」；
    del：remove_subtable_row 删块并把后续编号**前移**（不留洞 —— 插件按
    连续编号遍历按钮）。
    """
    if _game_on():
        raise HTTPException(409, "游戏正在运行，先关掉游戏再改配置")
    cfg_dir = _scope_config_dir(None)
    qname = stash_overview.PLUGIN_FILES.get("quick") or "d2rl-stash-quick-pages.toml"
    qpath = os.path.join(cfg_dir, qname)
    try:
        with open(qpath, "r", encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        raise HTTPException(500, "读取失败：%s" % e)
    op = (req.op or "").strip()
    if op == "add":
        new_text, err = player_options.append_subtable_row(text, "buttons")
        if err:
            raise HTTPException(400, err)
        new_text = _relabel_last_button(new_text, "新按钮")
    elif op == "del":
        if req.index < 1:
            raise HTTPException(400, "按钮号从 1 开始")
        new_text, err = player_options.remove_subtable_row(
            text, "buttons", req.index)
        if err:
            raise HTTPException(400, err)
    else:
        raise HTTPException(400, "op 只支持 add / del")
    tmp = qpath + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(new_text)
        os.replace(tmp, qpath)
    except OSError as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise HTTPException(500, "写入失败：%s" % e)
    state.reload_tabs_for(qpath)
    return {"ok": True, "op": op}


@app.get("/api/player/quick-edit")
def player_quick_edit():
    """启动页快捷按钮的**编辑数据**（S3 改版，2026-11-22）。

    用户反馈：不要"跟随匹配"，直接「名字 / 页数 / 颜色」一排方便编辑。
    返回每个按钮三个键（label/page/color）的 idx 与当前值 —— 前端渲染成
    一行三控件，改动走**现有单键写口**（tab update + save，即改即存）。
    """
    cfg_dir = _scope_config_dir(None)
    qname = stash_overview.PLUGIN_FILES.get("quick") or "d2rl-stash-quick-pages.toml"
    qpath = os.path.join(cfg_dir, qname)
    out = {"ok": True, "path": qpath, "rows": []}
    try:
        with open(qpath, "r", encoding="utf-8") as f:
            qtext = f.read()
    except OSError as e:
        out["error"] = str(e)
        return out
    qdecl, _s2, derr = player_options.load_decl(qname, DATA_DIR)
    if derr or not qdecl:
        out["error"] = derr or "声明缺失"
        return out
    qv = player_options.build_view(qtext, qdecl, game_root=state.game_root())
    # buttons.N.{label,page,color} → 按钮号归组
    rows = {}
    for g in (qv.get("groups") or []):
        for o in (g.get("options") or []):
            parts = str(o.get("key") or "").split(".")
            if len(parts) != 3 or parts[0] != "buttons":
                continue
            try:
                n = int(parts[1])
            except ValueError:
                continue
            row = rows.setdefault(n, {"i": n})
            field = parts[2]
            row[field] = {"idx": o.get("idx"), "value": o.get("value"),
                          "min": o.get("min"), "max": o.get("max")}
    out["rows"] = [rows[k] for k in sorted(rows)]
    return out


@app.get("/api/player/mod-save-folder")
def player_mod_save_folder_info():
    r"""启动页「存档位置」卡：**当前主 mod** 的存档目录（只读信息）。

    路径规则（D2R 官方）：存档在
    `%USERPROFILE%\Saved Games\Diablo II Resurrected\mods\<savepath>\`，
    savepath 来自 modinfo.json（和版本号同一个文件）。modinfo 没有 savepath
    字段时 `found=False`（旧版 mod，界面显示「未标注」）。
    """
    game = state.game_root()
    st = modwall.load_state(DATA_DIR)
    main = (st.get("main") or "").strip()
    out = {"main": main, "found": False, "path": "", "exists": False,
           "parent": "", "source": ""}
    if not (game and main):
        return out
    target = env_probe.mod_save_path(game, main)
    if not target:
        p = env_probe.mod_info_path(game, main)
        out["source"] = ("modinfo.json（无 savepath 字段）"
                         if p else "modinfo.json 未找到")
        return out
    parent = os.path.dirname(target)
    out.update({"found": True, "path": target, "exists": os.path.isdir(target),
                "parent": parent, "source": "modinfo.json"})
    return out


@app.post("/api/player/mod-save-folder/open")
def player_mod_save_folder_open():
    r"""打开当前主 mod 的存档目录。

    目录不存在时**先创建**再打开 —— 空目录无副作用（游戏存档本来就写这里），
    玩家点按钮就是要去那个位置。存档路径来自 modinfo.json 的 savepath，
    `mod_save_path` 已做过越界防御（规范化后必须仍在 ...\mods 内）。
    """
    info = player_mod_save_folder_info()
    if not info.get("found"):
        raise HTTPException(400, info.get("source") or
                            "没有可打开的存档位置（先在模组页选主 mod）")
    p = info["path"]
    created = False
    if not os.path.isdir(p):
        try:
            os.makedirs(p, exist_ok=True)
            created = True
        except OSError as e:
            raise HTTPException(500, "创建存档目录失败：%s" % e)
    if OPEN_STUB is not None:
        OPEN_STUB(p)
        return {"ok": True, "opened": p, "created": created, "error": None}
    if not sys.platform.startswith("win"):
        return {"ok": False, "opened": None, "created": created,
                "error": "当前平台不支持打开文件夹"}
    try:
        os.startfile(p)                      # noqa: S606  (仅 Windows)
    except Exception as e:
        return {"ok": False, "opened": None, "created": created, "error": str(e)}
    return {"ok": True, "opened": p, "created": created, "error": None}


@app.post("/api/reveal")
async def reveal_path(req: RevealReq):
    """H4：在资源管理器里打开某个目录（只允许白名单目录及其子目录）。"""
    p = (req.path or "").strip()
    if not p:
        raise HTTPException(400, "路径不能为空")
    if not _in_whitelist(p, _reveal_roots()):
        raise HTTPException(400, "路径不在允许的目录范围内")
    if not os.path.isdir(p):
        raise HTTPException(400, "目录不存在")
    # 测试缝：单测注入 OPEN_STUB 避免真的弹资源管理器
    if OPEN_STUB is not None:
        OPEN_STUB(p)
        return {"ok": True, "opened": p, "path": p, "error": None}
    if not sys.platform.startswith("win"):
        return {"ok": False, "opened": None, "path": p,
                "error": "当前平台不支持打开文件夹"}
    try:
        os.startfile(p)                      # noqa: S606  (仅 Windows)
    except Exception as e:
        return {"ok": False, "opened": None, "path": p, "error": str(e)}
    return {"ok": True, "opened": p, "path": p, "error": None}


#: 本进程亲手起过的子进程（Popen）。用来**回收句柄**。
#:
#: 为什么必须回收（2026-11-02 实测）：Windows 上只要还有句柄指向一个进程，
#: 即使它已经退出，它的内核对象也不会销毁 —— toolhelp32 快照里会留一条
#: 「线程 0、句柄 0」的记录。Task Manager 不显示它，于是用户看到的是
#: 「任务管理器里没有，启动器却说在运行」。启动器自己起的进程最容易踩这个坑：
#: 起完就把 Popen 丢了，谁也没去 wait()。
_CHILDREN = []


def _reap_children():
    """收掉已经退出的子进程（`wait()` 会把我们持有的句柄关掉）。

    每次轮询（`/api/game/running`、`/api/launch`）都顺手跑一次，开销可以忽略。
    """
    alive = []
    for pr in list(_CHILDREN):
        try:
            if pr.poll() is None:
                alive.append(pr)
            else:
                pr.wait()               # 已退出 → 立刻返回，并关闭句柄
        except Exception:               # noqa: BLE001  子进程状态读不到就算了
            pass
    _CHILDREN[:] = alive


def _launch_env():
    """启动页环境：exe 路径、是否存在、loader/游戏是否已在运行、当前参数。

    ★ 2026-11-01：`loader_running` / `game_running` 现在来自**同一次**进程快照
      （以前各查一次，中间那一瞬进程退出会出现「loader 没了但 game 还在」
      这种自相矛盾的组合）。同时把命中进程的 pid/name 一起给出去 —— 界面要显示
      「谁在跑、PID 多少」，用户才能拿任务管理器对得上。
    """
    _reap_children()
    game = state.game_root()
    exe = os.path.join(game, "D2RLoader.exe") if game else ""
    procs = gameproc.list_game_processes()
    out = {
        "configured": bool(game),
        "game_dir": game or "",
        "exe_path": exe,
        "exe_exists": bool(exe) and os.path.isfile(exe),
        "loader_running": any((p.get("name") or "").lower() == "d2rloader.exe"
                              for p in procs),
        "game_running": any((p.get("name") or "").lower() == "d2r.exe"
                            for p in procs),
        "processes": procs,
        # 已退出但还留在进程快照里的同名条目（线程 0）。不参与判断，只给排查用
        "ghosts": gameproc.ghost_processes(),
        "detect_error": gameproc.last_error() or "",
        "launch_arguments": _read_launch_arguments(game),
    }
    # T4：loader 三要素判定 + default_mod 交叉验证（2026-12-12）。
    # 游戏目录未配置/不存在时 loader_readiness 返回全 False，不会崩。
    try:
        out["loader"] = env_probe.loader_readiness(game)
    except Exception:                      # noqa: BLE001 探测失败不拖累启动页
        out["loader"] = None
    # T4：数据目录在游戏树内 → 首屏给迁移引导（兄弟目录建议）。
    # 只**建议**不自动搬：搬 2.9 GB 是大事，必须玩家自己确认（T14 同款原则）。
    try:
        inside = datadir_migrate.inside_game_tree(DATA_DIR, game)
        out["data_dir_inside_tree"] = bool(inside and game)
        out["data_dir_suggest"] = (
            datadir_migrate.suggest_migration_target(DATA_DIR, game)
            if inside and game else "")
        out["data_dir"] = DATA_DIR
    except Exception:                      # noqa: BLE001
        out["data_dir_inside_tree"] = False
        out["data_dir_suggest"] = ""
    return out


@app.get("/api/launch")
def get_launch():
    """H6：启动页环境信息。"""
    return _launch_env()


class CloseGameReq(BaseModel):
    """关闭游戏进程（2026-10-11）。

    `confirm` 必须为真 —— 这是**二次确认的后端兜底**：
    前端已经弹过确认框，但接口层不能只靠界面自觉（将来若有人直接调接口，
    或脚本误触发，没有 confirm 就会变成「一点就杀」）。
    """
    confirm: bool = False


@app.post("/api/launch/close")
async def close_game(req: CloseGameReq):
    """结束在跑的 D2R / D2RLoader 进程（「启动游戏」的反向操作）。

    ⚠️ **不可逆**：未保存的存档会丢，所以没有 `confirm=true` 就拒绝执行。
    """
    if not req.confirm:
        return {"ok": False, "killed": [], "failed": [],
                "reason": "未确认，已拒绝执行（关闭进程会丢失未保存的进度）"}
    rep = gameproc.terminate_game_processes()
    # 顺带刷新一下进程检测的失败原因 —— 快照失败时用户该知道为什么没关掉
    err = gameproc.last_error()
    if err and not rep.get("failed"):
        rep.setdefault("reason", "")
        rep["reason"] = (rep["reason"] + "（进程检测异常：%s）" % err).strip()
    return rep


class LaunchReq(BaseModel):
    """启动请求。`force=True` = 已确认「再开一个实例」。"""

    # ★ 2026-10-22（用户要求「允许启动第二个游戏」）：显式确认后才放行。
    #   默认 False → 已有实例时仍按老行为拒绝（老调用方零影响）。
    force: bool = False


@app.post("/api/launch")
async def launch_game(req: Optional[LaunchReq] = None):
    """H6：以游戏目录为 cwd 启动 D2RLoader.exe。

    - 找不到 exe → {ok:false, reason:"找不到 D2RLoader.exe"}；
    - 游戏或 loader 已在运行 → 默认**不启动**（只提示）；带 `force=true` 时才再开一个
      （用户 2026-10-22 要求：双开时要用这个按钮，而不是干看着被拒）；
    - 否则 subprocess.Popen（DETACHED_PROCESS：打包态无控制台不弹黑窗）。
    """
    game = state.game_root()
    if not game:
        return {"ok": False, "launched": False, "reason": "尚未配置游戏目录"}
    exe = os.path.join(game, "D2RLoader.exe")
    if not os.path.isfile(exe):
        return {"ok": False, "launched": False, "reason": "找不到 D2RLoader.exe"}
    force = bool(getattr(req, "force", False))
    if not force and (gameproc.is_game_running("D2R.exe")
                      or gameproc.is_game_running("D2RLoader.exe")):
        # 默认仍然挡住（避免误点开一堆实例）；前端会拿 `running:true` 弹确认，
        # 用户确认后带 force=true 再来一次。
        return {"ok": False, "launched": False, "running": True,
                "can_force": True,
                "reason": "游戏或 loader 已在运行，未重复启动"}
    flags = 0
    if sys.platform.startswith("win"):
        DETACHED_PROCESS = 0x00000008
        CREATE_NEW_PROCESS_GROUP = 0x00000200
        flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    _reap_children()
    try:
        proc = subprocess.Popen([exe], cwd=game, creationflags=flags)
    except OSError as e:
        return {"ok": False, "launched": False, "reason": f"启动失败：{e}"}
    _CHILDREN.append(proc)                 # 记下来，退出后好收句柄
    # ★ 2026-11-02：起完立刻看它还在不在。
    #   实测 D2RLoader.exe 有「一起来就崩」的情况（0xc0000409 / ucrtbase.dll，
    #   事件查看器 Application Error）。旧代码照样回 ok:true，用户以为在跑；
    #   而崩溃残留的那条记录又会被当成「已在运行」，两边一起把人绕晕。
    await asyncio.sleep(1.2)
    code = proc.poll()
    if code is not None:
        _reap_children()
        if not gameproc.list_game_processes():
            return {
                "ok": False, "launched": False, "pid": proc.pid,
                "exited": True, "exit_code": code,
                "reason": "D2RLoader.exe 启动后立刻退出了（退出码 %s / 0x%08X）。"
                          "多半是它自己崩了：打开「事件查看器 → Windows 日志 → "
                          "应用程序」，找同一时间点的 Application Error 能看到"
                          "出错的模块；也可能是启动参数或模组有问题。"
                          % (code, code & 0xFFFFFFFF)}
    return {"ok": True, "launched": True, "pid": proc.pid, "exe": exe,
            # ★ 标明这次是「已有实例的情况下又开了一个」，界面提示要区别开
            "second": force,
            "loader_running": gameproc.is_game_running("D2RLoader.exe"),
            "game_running": gameproc.is_game_running("D2R.exe")}


def _read_app_version():
    """读应用版本号（assets/VERSION，打包时随包收录）。缺失返回 None，不猜。"""
    path = os.path.join(app_paths.bundle_dir(), "assets", "VERSION")
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read().strip()
    except OSError:
        return None
    return text or None


# ==================== 客户端自身版本与升级（2026-12-13） ====================
# 与「整合包对齐」是两条独立的线：
#   · 整合包/增量包 = 游戏目录里的 mod 内容（manifest + pack）
#   · 客户端升级   = 启动器自己的 exe（本段）
# 两者共用同一条发布通道（GitHub Release），但版本号、校验与落地方式完全不同，
# 所以端点前缀分开（/api/client/* vs /api/remote/*），别混。
#
# ⚠ 下载必须是**同步 def**：FastAPI 会把它丢进线程池，事件循环还能响应
#   进度轮询。写成 async def 会占住循环，进度条永远停在 0（与 /api/hub/install
#   同一个坑，那边注释里记过）。
CLIENT_UPDATE = {
    "phase": "idle",        # idle | downloading | done | error | cancelled
    "done": 0, "total": 0,
    "error": "", "version": "", "path": "", "startedUtc": "",
}
_CLIENT_UPDATE_LOCK = threading.Lock()
_CLIENT_UPDATE_CANCEL = threading.Event()


def _client_repo():
    """发布仓坐标。settings.update_repo 可覆盖（自建/换仓不必改代码）。"""
    s = state.settings or {}
    return str(s.get("update_repo") or "").strip() or client_upd.DEFAULT_REPO


@app.get("/api/client/version")
def client_version_info():
    """当前客户端版本（顶栏显示用）。读不到就空串，界面据此隐藏，不猜。"""
    return {
        "client_version": _read_app_version() or "",
        "frozen": app_paths.is_frozen(),
        "repo": _client_repo(),
    }


@app.get("/api/client/update-check")
def client_update_check(force: bool = False):
    """查远端最新客户端版本。

    **永不 500**：升级检查失败不该让界面红一片。失败时 `ok=false` +
    `error` 说原因，界面显示「暂时查不到」而不是「已是最新」——
    这两者混淆会让玩家以为更新过了。
    """
    cur = _read_app_version() or ""
    info = client_upd.check(_client_repo())
    newer = bool(info.get("ok")) and client_upd.is_newer(
        info.get("remote"), cur)
    # minVersion：低于它必须整包换（本轮客户端还没有增量自身的概念，
    # 但字段先回给前端，将来加"热更新补丁"时不用改接口）
    out = dict(info)
    out.update({
        "current": cur,
        "newer": newer,
        "canAutoDownload": bool(newer and out.get("url")
                                and out.get("sha256")),
    })
    return out


# ---------------- 整合包版本：本地对齐到哪一版 / GitHub 上最新是哪一版 ----------------
# 玩家看到的两句话（2026-12-13 用户要求，对齐 ESR 原版启动器的体验）：
#   ① 顶栏「模组」版本号旁标出「↑ 新版本」，有新版时 1 秒间闪；点过后只留标记不再闪
#   ② 整合包页写明「当前对齐 3.3.04 · GitHub 最新 3.3.04.1」
# 网络失败一律静默（`ok=false` + 空 remote），界面就不显示这一行 ——
# 离线时玩家不该看到「未知版本」这种噪音。

_PACK_LATEST = {"at": 0.0, "doc": None}
_PACK_LATEST_TTL = 300          # 5 分钟：整包版本不会一分钟一变，别把 API 打爆


def _local_pack_version():
    """随包清单的 patchVersion（= 这台机器对齐到的版本）。读不到返回空串。"""
    try:
        with open(_remote_manifest_path(), "r", encoding="utf-8") as f:
            doc = json.load(f)
        return str((doc or {}).get("patchVersion") or "")
    except Exception:                       # noqa: BLE001
        return ""


def _remote_pack_version():
    """GitHub 最新 release 的整合包版本。

    先看 `pack-inc.json`（补丁发布只挂它，里面的 `patchVersion` 才是那次发布的版本），
    再看 `pack.json`（整包发布）。两个都没有 → 空串（老发布流程的 release）。
    """
    repo = _client_repo()
    api = "https://api.github.com/repos/%s/releases/latest" % repo
    raw = client_upd._get_retry(api, timeout=20)
    doc = json.loads(raw.decode("utf-8"))
    if not isinstance(doc, dict):
        return ""
    by_name = {}
    for a in doc.get("assets") or []:
        if isinstance(a, dict) and a.get("name"):
            by_name[str(a["name"]).casefold()] = a
    for name in ("pack-inc.json", "pack.json"):
        a = by_name.get(name)
        if not a:
            continue
        url = str(a.get("browser_download_url") or "")
        if not url or not client_upd._host_ok(url):
            continue
        try:
            pack = json.loads(client_upd._get_retry(url, timeout=20)
                              .decode("utf-8"))
        except Exception:                   # noqa: BLE001
            continue
        ver = str((pack or {}).get("patchVersion") or "").strip()
        if ver:
            return ver
    return ""


@app.get("/api/remote/pack-latest")
def remote_pack_latest(force: bool = False):
    """本地清单版本 + GitHub 最新整合包版本。

    `hasUpdate` 用客户端同一套 `is_newer` 判定（四段式 年.月.周.序号），
    避免两处各写一份比较逻辑出现「顶栏说有新版、对齐页说已最新」。
    """
    now = time.time()
    cached = _PACK_LATEST["doc"]
    if (not force and cached and now - _PACK_LATEST["at"] < _PACK_LATEST_TTL):
        return cached
    local = _local_pack_version()
    remote, err = "", ""
    try:
        remote = _remote_pack_version()
    except Exception as e:                  # noqa: BLE001 离线/限流都算"查不到"
        err = str(e)
    ok = bool(remote)
    doc = {
        "ok": ok,
        "local": local,
        "remote": remote,
        "hasUpdate": bool(ok and client_upd.is_newer(remote, local)),
        "error": err,
        "checkedUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    _PACK_LATEST["at"] = now
    _PACK_LATEST["doc"] = doc
    return doc


@app.post("/api/client/update-download")
def client_update_download():
    """下载新客户端 exe 到 `<数据目录>/update/`，写 pending 供下次启动替换。

    同步 def（见本节顶部说明）。同一时刻只允许一个下载，重复调用直接返回
    当前进度而不是再开一个线程（否则两个线程写同一个 .part 文件）。
    """
    with _CLIENT_UPDATE_LOCK:
        if CLIENT_UPDATE.get("phase") == "downloading":
            return {"ok": True, "already": True, **CLIENT_UPDATE}
        info = client_upd.check(_client_repo())
        if not info.get("ok"):
            return {"ok": False, "error": info.get("error") or "查不到远端版本"}
        url, sha = info.get("url") or "", info.get("sha256") or ""
        if not url or not sha:
            return {"ok": False, "error": "远端没有提供下载地址或校验值"}
        cur = _read_app_version() or ""
        if not client_upd.is_newer(info.get("remote"), cur):
            return {"ok": False, "error": "当前已是最新版本（%s）" % (cur or "未知")}
        _CLIENT_UPDATE_CANCEL.clear()
        CLIENT_UPDATE.update({"phase": "downloading", "done": 0, "total": 0,
                              "error": "", "version": info.get("remote") or "",
                              "path": "", "startedUtc": _utc_now_str()})
    dest = os.path.join(DATA_DIR, client_upd.UPDATE_DIR)

    def _progress(done, total):
        with _CLIENT_UPDATE_LOCK:
            CLIENT_UPDATE["done"] = done
            CLIENT_UPDATE["total"] = total

    try:
        got = client_upd.download(url, sha, dest, on_progress=_progress,
                                  cancel=_CLIENT_UPDATE_CANCEL.is_set)
        client_upd.write_pending(DATA_DIR, {
            "version": info.get("remote"), "path": got["path"],
            "sha256": got["sha256"], "bytes": got["bytes"],
            "notes": info.get("notes") or "",
        })
        with _CLIENT_UPDATE_LOCK:
            CLIENT_UPDATE.update({"phase": "done", "path": got["path"],
                                  "done": got["bytes"], "total": got["bytes"]})
        return {"ok": True, **CLIENT_UPDATE,
                "needRestart": True,
                "howTo": "关闭启动器再打开，新版本会自动就位"}
    except Exception as e:                             # noqa: BLE001
        cancelled = "已取消" in str(e)
        with _CLIENT_UPDATE_LOCK:
            CLIENT_UPDATE.update({"phase": "cancelled" if cancelled else "error",
                                  "error": str(e)})
        return {"ok": False, "error": str(e), "cancelled": cancelled}


@app.get("/api/client/update-progress")
def client_update_progress():
    with _CLIENT_UPDATE_LOCK:
        return {"ok": True, **CLIENT_UPDATE,
                "pending": bool(client_upd.read_pending(DATA_DIR))}


@app.post("/api/client/update-cancel")
def client_update_cancel():
    _CLIENT_UPDATE_CANCEL.set()
    with _CLIENT_UPDATE_LOCK:
        if CLIENT_UPDATE.get("phase") == "downloading":
            CLIENT_UPDATE["phase"] = "cancelling"
    return {"ok": True}


def _utc_now_str():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


@app.get("/api/meta")
def meta():
    """运行环境元信息，供界面显示数据目录、缓存条数，排查配置丢失问题。"""
    try:
        cache_count = len(state.translator.cache or {})
    except Exception:
        cache_count = 0
    return {
        "data_dir": DATA_DIR,
        "frozen": app_paths.is_frozen(),
        "app_name": app_paths.APP_NAME,
        # 2026-10-11：应用版本号（格式 年.月.周.序号，规则见 tools/bump_version.py）。
        # 打包时 assets/VERSION 随包收录；缺失返回 None（菜单不显示），**不猜**。
        "app_version": _read_app_version(),
        "settings_path": SETTINGS_PATH,
        "settings_exists": os.path.isfile(SETTINGS_PATH),
        "cache_path": CACHE_PATH,
        "cache_count": cache_count,
        "db": {
            "versions": statepack.versions_dir(DATA_DIR),
            "snapshots": statepack.snapshots_dir(DATA_DIR),
            "backups": statepack.backups_dir(DATA_DIR),
            "baselines": statepack.baselines_dir(DATA_DIR),
        },
        # ★ C5：数据目录可改可迁移 —— 界面靠这两个字段显示当前用的是哪个。
        "data_dir_custom": bool(app_paths.read_pointer()),
        "data_dir_default": app_paths.default_data_dir(),
        "data_dir_pointer": app_paths.pointer_path(),
    }


# ==================== 数据目录迁移（C5）====================


class DataDirReq(BaseModel):
    path: str = ""
    move: bool = False


@app.get("/api/datadir/usage")
def datadir_usage():
    """当前数据目录里每样东西各占多少 —— 设置页显示给用户看。"""
    items = []
    total = 0
    try:
        names = sorted(os.listdir(DATA_DIR))
    except OSError:
        names = []
    for name in names:
        p = os.path.join(DATA_DIR, name)
        sz = _dir_size(p)
        cnt = len(os.listdir(p)) if os.path.isdir(p) else 1
        items.append({"name": name, "bytes": sz, "entries": cnt,
                      "is_dir": os.path.isdir(p)})
        total += sz
    items.sort(key=lambda x: x["bytes"], reverse=True)
    return {"ok": True, "data_dir": DATA_DIR, "items": items,
            "total_bytes": total, "total_mb": round(total / 1048576.0, 1),
            "total_human": datadir_migrate._human_size(total),
            "is_custom": bool(app_paths.read_pointer())}


@app.post("/api/datadir/check")
async def datadir_check(req: DataDirReq):
    """只检查可行性，一个字节都不动（用户点「检查」时走这条）。"""
    ok, problems = datadir_migrate.check_target(DATA_DIR, req.path)
    if not ok:
        return {"ok": False, "error": "；".join(problems), "problems": problems}
    plan = datadir_migrate.migrate_data_dir(DATA_DIR, req.path, dry_run=True)
    return {"ok": True, "plan": plan.get("plan", []),
            "total_files": plan.get("total_files", 0),
            "total_bytes": plan.get("total_bytes", 0),
            "total_human": plan.get("total_human", ""),
            # ★ 2026-10-18：「检查」阶段就把**目标盘剩余空间**带出去 ——
            #   不然要等真搬（复制到一半）才知道放不下。
            "free_bytes": plan.get("free_bytes", -1),
            "free_human": plan.get("free_human", ""),
            "space_ok": plan.get("space_ok", True)}


@app.post("/api/datadir/migrate")
async def datadir_migrate_endpoint(req: DataDirReq):
    """把数据目录搬到新位置。**需要重启才生效**（路径在进程启动时就定死了）。

    搬完旧目录是**改名保留**成 `*.migrated-<时间戳>`，不删。
    """
    # ★ 2026-10-18：这里原来是**裸调用** `which_game_process()`，而 api.py 里
    #   只有 `gameproc.which_game_process()`（见 `_running_guard`）——
    #   于是每次点「迁移到新位置」都抛 NameError → 500 "Internal Server Error"
    #   （前端只能显示这句话，用户完全无从下手）。已改为模块限定调用。
    if gameproc.which_game_process():
        raise HTTPException(409, "游戏正在运行：请先退出游戏再迁移数据目录")
    r = datadir_migrate.migrate_data_dir(DATA_DIR, req.path, move=req.move)
    if not r.get("ok"):
        raise HTTPException(400, r.get("error") or "迁移失败")
    r["need_restart"] = True
    r["current_still"] = DATA_DIR
    return r


@app.post("/api/datadir/reset")
async def datadir_reset():
    """取消自定义路径，回到默认位置（**不搬文件**，只是清指针）。

    搬回去请用「迁移」把默认位置填成新路径 —— 那样才有校验和回滚。
    """
    app_paths.write_pointer(None)
    return {"ok": True, "data_dir": app_paths.data_dir(),
            "note": "已切回默认位置。本次运行仍用旧目录，**重启后生效**。"}


# ==================== 远程对齐：只读计划（T5）====================
#
# 这一层只回答「要做什么」，**不写游戏目录** —— 执行（staging / rename / 回滚）
# 属 T7，那一步要能整体撤销，不能和「算计划」混在一起。
#
# 计划本身是纯函数产物（`configview/remote_plan.py`），端点只做三件事：
# ① 找到清单与游戏目录；② 扫盘（最慢的一步）；③ 叠上保留记忆。
#
# ⚠️ 为什么要缓存：8,033 个文件逐个算 sha256，本机实测 6.4 秒。
#   每次进页面都等一次，用户会以为卡死（2026-12-12 玩家实测：整合包页
#   点开长时间空白，就是这个）。给 5 分钟缓存 + `refresh=1` 强制重算；
#   T7 执行完会调 `_remote_plan_cache.clear()`，避免拿执行前的计划当现状。
#
#   TTL 从 30 秒放宽到 5 分钟的理由：计划描述的是「游戏目录 vs 清单」的
#   一致性状态，**执行/游戏运行之外没有东西会改它**（我们自己的写路径
#   全部走 clear()）；玩家切页回来 30 秒前扫过的结果仍然可信。
#   30 秒 TTL 下，玩家每次回页面几乎必然重扫 6 秒 —— 缓存等于没有。

REMOTE_PLAN_TTL = 300.0
_remote_plan_cache = {}


def _remote_manifest_path():
    """找改版清单：打包态随包（spec 里显式收了 `release/manifest.json`），
    源码态用 `release/manifest.json`。

    找不到就报 400 并列出找过的路径 —— 只说「生成失败」的话，
    排查要从头猜是不是清单没随包。
    """
    cands = [
        os.path.join(app_paths.bundle_dir(), "release", "manifest.json"),
        os.path.join(app_paths.bundle_dir(), "manifest.json"),
        os.path.join(app_paths.exe_dir(), "release", "manifest.json"),
    ]
    for cand in cands:
        if os.path.isfile(cand):
            return os.path.abspath(cand)
    raise HTTPException(
        400, "找不到改版清单 manifest.json。找过：" + "；".join(cands)
             + "。它应由 tools/build_manifest.py 生成并随包发布")


def _remote_game_dir():
    gd = str(state.settings.get("game_dir") or "").strip()
    if not gd:
        raise HTTPException(400, "还没有配置游戏目录：先在设置里选游戏根目录")
    gd = scope_mod.normalize_game_dir(gd)
    if not os.path.isdir(gd):
        raise HTTPException(400, "游戏目录不存在：%s" % gd)
    return os.path.abspath(gd)


@app.get("/api/remote/plan")
def remote_plan_get(mode: str = "auto", refresh: int = 0):
    """生成对齐计划（只读）。

    `mode`：
    - `auto`（默认）：**先 size 后 hash**。缓存里没有就先用 size 模式
      （只比大小，<1 秒）立刻返回，同时后台起线程算 hash 精确版 ——
      算完写进缓存，玩家下次进页面（或点「重新检查」）就是精确结果。
      响应带 `degraded: true` 与 `degradedReason`，界面提示「正在精确校验」。
      6 秒的空白 → 不到 1 秒出结果，精度差一分钟内补齐。
    - `hash`：逐文件比对 sha256（6.4 秒）。玩家点「重新检查」用这个。
    - `size`：只比大小。显式请求时直接用（不触发后台刷新）。
    - `restore`（T14 强制恢复）：**反向操作** —— 无视「存在即保留」与运行时
      产物口径，把全部受管文件按清单逐字节重写。**必须 hash 模式**（执行要
      逐文件确认），不进缓存（恢复是对齐的反向操作，缓存里混着两种口径的
      计划只会让「执行时重新算计划」出乱子），不触发后台刷新。

    `refresh=1`：跳过缓存。
    """
    mode = str(mode).lower()
    if mode not in ("auto", "hash", "size", "restore"):
        mode = "auto"
    game = _remote_game_dir()
    manifest_path = _remote_manifest_path()

    try:
        doc, sha = remote_plan_mod.manifest_fingerprint(manifest_path)
    except remote_plan_mod.PlanError as e:
        raise HTTPException(400, str(e))

    if mode == "restore":
        # 强制恢复：现场现算，每次都精确 hash。不走缓存 —— 计划里的
        # isRestore / resetRuntime / resetConfigs 是恢复专有口径，
        # 与普通对齐缓存互不能混用。
        plan = _build_plan_now(game, manifest_path, doc, sha, "restore",
                               include_runtime=True)
        return plan

    key = (game.casefold(), "hash", sha)          # 缓存按最终精度（hash）存
    now = time.time()
    if not refresh:
        hit = _remote_plan_cache.get(key)
        if hit and now - hit["at"] < REMOTE_PLAN_TTL:
            out = dict(hit["plan"])
            out["cached"] = True
            out["cachedAgeSec"] = round(now - hit["at"], 1)
            return out

    if mode == "size":
        plan = _build_plan_now(game, manifest_path, doc, sha, "size")
        return plan

    if mode == "auto":
        # hash 精确版还没有（或已过期）→ 先给 size 快速版，同时后台补 hash。
        # ★ 快速版**也写缓存**（独立键）：不写的话玩家每次进页面都重扫 size
        #   （实测 0.8-1.3 秒）—— 上一版就栽在这，第二次请求 cached=False。
        qkey = (game.casefold(), "size", sha)
        qhit = _remote_plan_cache.get(qkey)
        if qhit and now - qhit["at"] < REMOTE_PLAN_TTL and not refresh:
            out = dict(qhit["plan"])
            out["cached"] = True
            out["cachedAgeSec"] = round(now - qhit["at"], 1)
            # 缓存命中的快速版：后台 hash 多半还在算/还没被触发过 ——
            # 再补一次后台刷新（幂等，算完会覆盖 hash 缓存）。
            threading.Thread(
                target=_refresh_plan_hash_bg, daemon=True,
                args=(game, manifest_path, doc, sha)).start()
            return out
        quick = _build_plan_now(game, manifest_path, doc, sha, "size")
        _remote_plan_cache[qkey] = {"at": time.time(), "plan": quick}
        threading.Thread(
            target=_refresh_plan_hash_bg, daemon=True,
            args=(game, manifest_path, doc, sha)).start()
        return quick

    plan = _build_plan_now(game, manifest_path, doc, sha, "hash")
    return plan


def _build_plan_now(game, manifest_path, doc, sha, mode,
                    include_runtime=False):
    """扫盘 + 建计划 + 填端点级字段 + 写缓存。plan 端点与后台刷新共用。"""
    mod_name = (doc.get("mod") or {}).get("name") or ""
    if not mod_name:
        raise HTTPException(400, "清单里没有 mod.name，无法确定受管子树")

    try:
        disk = remote_plan_mod.scan_disk(
            game, remote_manifest_mod.managed_roots(mod_name),
            with_hash=(mode in ("hash", "restore")),
            include_runtime=include_runtime)
        plan = remote_plan_mod.build_plan(
            doc, disk, manifest_sha=sha, game_dir=game,
            # ★ 必须传「文件路径」而不是数据目录：load_ignore 收的是
            #   `state/remoteignore.json` 的完整路径，传目录会读不到 → 静默退化成
            #   空记忆（保留项永不生效），而调用处看不出错。
            ignore=remote_plan_mod.load_ignore(
                remote_plan_mod.ignore_path(DATA_DIR)),
            mode=mode, manifest_file=manifest_path)
    except remote_manifest_mod.ManifestPathError as e:
        raise HTTPException(400, "清单里的路径不合法：%s" % e)
    except remote_plan_mod.PlanError as e:
        raise HTTPException(400, str(e))

    plan["cached"] = False
    plan["running"] = bool(gameproc.which_game_process())
    plan["manifestPath"] = manifest_path
    plan["ignorePath"] = remote_plan_mod.ignore_path(DATA_DIR)
    # ★ T11：清单签名状态随计划带出（ok / invalid / unsigned / no-key）。
    #   invalid 由**执行端点**硬拒 —— 计划只展示，不在这里拦（size 快速版
    #   没必要因为签名问题整页报错；但执行是唯一会写盘的路径，必须在那拦）。
    try:
        plan["signature"] = manifest_signature.check_manifest_signature(
            manifest_path, data_dir=DATA_DIR)
    except Exception:                    # noqa: BLE001  签名状态不算致命路径
        plan["signature"] = {"state": "unsigned", "sigFile": "",
                             "note": "验签组件异常（按未签名处理）"}
    if mode == "size":
        plan["degraded"] = True
        plan["degradedReason"] = "快速模式：只比了文件大小，还没逐文件校验内容"
    # 本地安装包：界面据此决定「对齐」按钮能不能点（不需要写文件时不必有包）
    try:
        parts, pack_doc, _why = remote_exec_mod.find_pack_parts(manifest_path)
    except remote_exec_mod.ExecError as e:
        parts, pack_doc = [], None
        plan["packError"] = str(e)
    plan["pack"] = {
        "found": bool(parts),
        "parts": [os.path.basename(p) for p in parts],
        "partCount": (pack_doc or {}).get("partCount"),
        "patchVersion": (pack_doc or {}).get("patchVersion") or "",
        "totalPackedBytes": (pack_doc or {}).get("totalPackedBytes"),
    }
    # ★ 找不到包时，**告诉玩家该放到哪**（绝对路径）。
    #   原来界面只说「先把它放到 release/ 下」—— 那是**发布方视角**的工作目录，
    #   玩家照做放对了自己的 release/ 也不会生效（find_pack_parts 先看清单同目录、
    #   再看数据目录的 release/、最后 packs/）。手册里已经吐槽过这句是"给作者看的"，
    #   现在把真实落点直接给出来，玩家不用猜、也不用翻手册。
    if not plan["pack"]["found"]:
        cands = []
        try:
            mdir = os.path.dirname(os.path.abspath(manifest_path))
            cands.append(mdir)
        except (OSError, ValueError):
            pass
        for sub in ("release", "packs"):
            cands.append(os.path.join(DATA_DIR, sub))
        plan["pack"]["whereToPut"] = cands[0] if cands else ""
        plan["pack"]["whereCandidates"] = cands
    if mode == "hash":
        _remote_plan_cache[(game.casefold(), "hash", sha)] = {
            "at": time.time(), "plan": plan}
    return plan


def _refresh_plan_hash_bg(game, manifest_path, doc, sha):
    """后台把 hash 精确版算出来写进缓存。任何失败都静默 ——
    玩家最多下次手动「重新检查」，不该因为后台线程崩掉而受影响。"""
    try:
        _build_plan_now(game, manifest_path, doc, sha, "hash")
    except Exception:                       # noqa: BLE001  后台任务不许冒泡
        pass


@app.get("/api/remote/ignore")
def remote_ignore_get():
    """当前保留记忆（含条目明细，供设置页展示与清除）。"""
    path = remote_plan_mod.ignore_path(DATA_DIR)
    doc = remote_plan_mod.load_ignore(path)
    entries = doc.get("entries") or {}
    return {"ok": True, "path": path, "count": len(entries), "entries": entries,
            "updatedUtc": doc.get("updatedUtc") or ""}


@app.post("/api/remote/ignore")
def remote_ignore_post(req: RemoteIgnoreReq):
    """记录「保留」/ 撤销单条 / 清空。

    `action`：`keep`（把 paths 记为保留）| `forget`（撤销这些路径）| `clear`（全清）。
    `keep` 绑定当前清单指纹 —— 清单换了之后旧记录自动失效，
    与 `remote_plan._ignored_keys` 是同一口径。
    """
    action = str(req.action or "").strip().lower()
    try:
        if action == "clear":
            got = remote_plan_mod.clear_ignore(DATA_DIR)
            _remote_plan_cache.clear()
            return {"ok": True, "action": "clear", "removed": got["removed"],
                    "path": got["path"]}
        if action in ("keep", "forget"):
            if not req.paths:
                raise HTTPException(400, "缺少 paths：要保留/撤销哪些路径")
            if action == "forget":
                got = remote_plan_mod.forget(req.paths, data_dir=DATA_DIR)
                _remote_plan_cache.clear()
                return {"ok": True, "action": "forget", "removed": got["removed"]}
            _doc, sha = remote_plan_mod.manifest_fingerprint(_remote_manifest_path())
            got = remote_plan_mod.remember_keep(req.paths, manifest_sha=sha,
                                                data_dir=DATA_DIR)
            _remote_plan_cache.clear()
            return {"ok": True, "action": "keep",
                    "count": len(got.get("entries") or {}),
                    "manifestSha256": sha}
        raise HTTPException(400, "action 只能是 keep / forget / clear")
    except remote_manifest_mod.ManifestPathError as e:
        raise HTTPException(400, "路径不合法：%s" % e)
    except remote_plan_mod.PlanError as e:
        raise HTTPException(400, str(e))


# ==================== 远程对齐：执行（T7）====================
#
# 执行是**唯一会改游戏目录**的一步，所以端点的职责被压到最小：
# ① 三道闸门（游戏在跑 / 计划过期 / 计划格式）→ ② 调 `remote_exec` 跑事务
# → ③ 清计划缓存（执行后现状已变）。
#
# ⚠️ 进度上报：执行要写 8,000 个文件、本机实测解包 + 落盘约 1-2 分钟。
#   端点用**同步 `def`**（FastAPI 丢线程池），进度记录放模块级字典，
#   前端每 500ms 轮询一次 —— 与 hub 下载完全是同一套机制（见 `HUB_PROGRESS`）。
#   写成 `async def` 会占住事件循环，进度端点根本得不到响应（P4c 实测踩到过）。

REMOTE_PROGRESS_MAX = 10
_REMOTE_PROGRESS = {}
_REMOTE_CANCEL = {}
_REMOTE_PROGRESS_LOCK = threading.Lock()
# 同一时刻只允许一个对齐在执行。游戏目录只有一个，两个 Executor 同时写
# 会让 staging / 隔离区 / 报告全部交错，回滚互相覆盖 —— 见 execute 端点注释。
_REMOTE_RUN_LOCK = threading.Lock()


def _remote_progress_new(token, plan):
    with _REMOTE_PROGRESS_LOCK:
        rec = {
            "token": token, "phase": "starting", "done": 0,
            "total": int(((plan.get("counts") or {}).get("write") or 0)
                         + len((plan.get("config") or {}).get("ifMissing") or [])),
            "writeTotal": int((plan.get("counts") or {}).get("write") or 0),
            "path": "", "ok": None, "error": "", "txid": "",
            "startedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "cancelRequested": False,
        }
        _REMOTE_PROGRESS[token] = rec
        _REMOTE_CANCEL[token] = threading.Event()
        while len(_REMOTE_PROGRESS) > REMOTE_PROGRESS_MAX:
            old = next(iter(_REMOTE_PROGRESS))
            if old == token:
                break
            _REMOTE_PROGRESS.pop(old, None)
            _REMOTE_CANCEL.pop(old, None)
    return rec


def _remote_progress_update(token, **kw):
    if not token:
        return
    with _REMOTE_PROGRESS_LOCK:
        rec = _REMOTE_PROGRESS.get(token)
        if rec is not None:
            rec.update(kw)


@app.get("/api/remote/execute/progress")
def remote_execute_progress(token: str = ""):
    """查执行进度（前端每 ~500ms 一次）。`token` 空 → 返回全部。"""
    with _REMOTE_PROGRESS_LOCK:
        if token:
            rec = _REMOTE_PROGRESS.get(token)
            return {"ok": True, "task": dict(rec) if rec else None}
        return {"ok": True, "tasks": [dict(v) for v in _REMOTE_PROGRESS.values()]}


@app.post("/api/remote/execute/cancel")
def remote_execute_cancel(req: RemoteCancelReq):
    """请求取消正在进行的对齐。

    只是**置一个标志位** —— 真正停下发生在执行器的下一个检查点
    （动作之间 / 解包成员之间），所以这个端点瞬间返回。
    取消后已完成的动作**不撤销**（报告里 `result=partial`），下次对齐会把剩下的补齐
    —— 三段式是幂等的，这比「取消时再花两分钟回滚」对玩家更可接受。
    """
    token = (req.token or "").strip()
    if not token:
        return {"ok": True, "cancelled": False}
    with _REMOTE_PROGRESS_LOCK:
        rec = _REMOTE_PROGRESS.get(token)
        ev = _REMOTE_CANCEL.get(token)
        if rec is not None:
            rec["cancelRequested"] = True
        if ev is not None:
            ev.set()
            return {"ok": True, "cancelled": True}
    return {"ok": True, "cancelled": False,
            "message": "任务已结束或还没开始，没有可取消的动作"}


@app.post("/api/remote/execute")
def remote_execute(req: RemoteExecReq):
    """按当前计划执行对齐。**这是唯一会改游戏目录的端点。**

    三道闸门（顺序即「先拦代价小的」）：

    1. **游戏在跑** → 409。dll/exe 被占用时写会写坏文件，这是本项目一贯的闸门；
    2. **计划过期** → 409。`planSha256` 与磁盘上当前清单不一致 = 发布方换了清单，
       用旧计划写新文件是「版本混装」，比不写更糟；
    3. **计划里没有清单指纹** → 400（内部不一致，宁可拒绝）。
    """
    _running_guard("对齐游戏文件")

    # ★ 同一时刻只允许一个对齐在跑（2026-12-12 体检补）。
    #   不加这把锁时，双击「开始对齐」或两个标签页同时点，就会有两个
    #   Executor 同时写同一个游戏目录 —— 两个 staging、两个隔离区、
    #   两份报告，写同一个文件的顺序无法预料，回滚也会互相踩。
    #   用**非阻塞**获取：后来者立刻收到 409，而不是排队等（排队会让玩家
    #   以为没反应又点一次）。锁在 finally 释放，任何异常路径都放。
    if not _REMOTE_RUN_LOCK.acquire(blocking=False):
        with _REMOTE_PROGRESS_LOCK:
            cur = next((r for r in _REMOTE_PROGRESS.values()
                        if r.get("phase") not in (None, "done")), None)
        raise HTTPException(
            409, "已经有一个对齐在跑（%s）。等它跑完再点，或先点「停下」。" %
                 ((cur or {}).get("txid") or "进行中"))
    try:
        return _remote_execute_body(req)
    finally:
        # ★ 必须在这里放：body 里有 7 个 raise 出口（清单坏、计划过期、
        #   没包、游戏在跑……），漏放一个就把对齐入口永久卡死。
        try:
            _REMOTE_RUN_LOCK.release()
        except RuntimeError:
            pass


def _remote_execute_body(req):
    """`/api/remote/execute` 的主体。拆出来只为了「加锁 / 放锁」能写干净。"""
    token = (req.token or "").strip()
    want_sha = (req.planSha256 or "").strip()

    game = _remote_game_dir()
    manifest_path = _remote_manifest_path()
    try:
        doc, sha = remote_plan_mod.manifest_fingerprint(manifest_path)
    except remote_plan_mod.PlanError as e:
        raise HTTPException(400, str(e))

    if want_sha and want_sha != sha:
        raise HTTPException(
            409, "对齐计划已过期：计划对应的清单（%s…）与当前清单（%s…）不是同一份。"
                 "请刷新后重试。" % (want_sha[:12], sha[:12]))

    # ★ T11：清单带签名但验签失败 → **拒绝执行**（验收 ①：篡改清单被拒并
    #   拒绝应用）。没有 .sig 或没配公钥不拦 —— 那是"未签名"，规格明确
    #   要求照常可用；只有「签名对不上内容」才走到这里。
    sig = manifest_signature.check_manifest_signature(manifest_path,
                                                      data_dir=DATA_DIR)
    if sig.get("state") == "invalid":
        raise HTTPException(
            409, "清单签名验证失败：%s —— 拒绝应用。"
                 "清单可能被改动过；如果你是作者，请重新签名后再发布。"
                 % (sig.get("note") or ""))

    # 重新算一次计划（不读缓存）。理由：执行必须基于**此刻**的磁盘现状，
    # 30 秒缓存里的计划可能已经把玩家刚放进去的文件当成「不存在」。
    mod_name = (doc.get("mod") or {}).get("name") or ""
    if not mod_name:
        raise HTTPException(400, "清单里没有 mod.name，无法确定受管子树")
    # T14：restore 请求 → restore 口径 + 把运行时产物扫进来（否则 840 个
    # .meta 会被判「缺失」全量重写）。执行层（staging/隔离区/回滚/报告）完全复用。
    restore_mode = bool(req.restore)
    try:
        disk = remote_plan_mod.scan_disk(
            game, remote_manifest_mod.managed_roots(mod_name), with_hash=True,
            include_runtime=restore_mode)
        plan = remote_plan_mod.build_plan(
            doc, disk, manifest_sha=sha, game_dir=game,
            ignore=remote_plan_mod.load_ignore(
                remote_plan_mod.ignore_path(DATA_DIR)),
            mode="restore" if restore_mode else "hash",
            manifest_file=manifest_path)
    except remote_manifest_mod.ManifestPathError as e:
        raise HTTPException(400, "清单里的路径不合法：%s" % e)
    except remote_plan_mod.PlanError as e:
        raise HTTPException(400, str(e))

    try:
        parts, _pack_doc, why = remote_exec_mod.find_pack_parts(manifest_path)
    except remote_exec_mod.ExecError as e:
        raise HTTPException(400, str(e))

    need_write = bool((plan.get("counts") or {}).get("write")) \
        or bool([x for x in (plan.get("config") or {}).get("ifMissing") or []
                 if x.get("op") == "write"])
    if need_write and not parts:
        raise HTTPException(400, why)

    rec = _remote_progress_new(token, plan)
    cancel_ev = _REMOTE_CANCEL.get(token)

    def _on_progress(**kw):
        # 只上报能直接显示的字段：phase / done / total / path
        _remote_progress_update(token, phase=kw.get("phase") or "working",
                                done=int(kw.get("done") or 0),
                                total=kw.get("total"), path=kw.get("path") or "")

    ex = remote_exec_mod.Executor(
        game, plan, pack_paths=parts, data_dir=DATA_DIR,
        on_progress=_on_progress, manifest_sha=sha)

    # 取消：把 UI 的取消请求接到执行器的检查点上
    def _watch_cancel():
        if cancel_ev is not None and cancel_ev.wait():
            ex.cancel()

    _remote_progress_update(token, txid=ex.txid, phase="preflight")
    watcher = threading.Thread(target=_watch_cancel, name="remote-cancel", daemon=True)
    watcher.start()
    try:
        report = ex.run(selected_candidates=req.delete or [],
                        purge=req.purge or [])
    except remote_exec_mod.GameRunningError as e:
        _remote_progress_update(token, ok=False, error=str(e), phase="done")
        raise HTTPException(409, str(e))
    except remote_exec_mod.PlanStaleError as e:
        _remote_progress_update(token, ok=False, error=str(e), phase="done")
        raise HTTPException(409, str(e))
    except remote_exec_mod.ExecCancelled as e:
        _remote_progress_update(token, ok=True, error=str(e), phase="done",
                                cancelled=True)
        _remote_plan_cache.clear()
        return {"ok": True, "cancelled": True, "txid": ex.txid,
                "message": str(e)}
    except remote_exec_mod.ExecError as e:
        _remote_progress_update(token, ok=False, error=str(e), phase="done")
        raise HTTPException(400, str(e))
    except OSError as e:
        _remote_progress_update(token, ok=False, error=str(e), phase="done")
        raise HTTPException(500, "对齐失败（已回滚）：%s" % e)
    finally:
        _remote_plan_cache.clear()      # 执行后现状已变，旧计划不能再用
        with _REMOTE_PROGRESS_LOCK:
            _REMOTE_CANCEL.pop(token, None)

    _remote_progress_update(token, ok=True, phase="done", done=rec.get("total") or 0)
    return {"ok": True, "txid": report["txid"], "result": report["result"],
            "counts": report.get("counts") or {},
            "warnings": report.get("warnings") or [],
            "quarantine": report.get("quarantine") or "",
            "elapsedSec": report.get("elapsedSec")}


@app.get("/api/remote/reports")
def remote_reports(limit: int = 20):
    """最近几次对齐的记录（新的在前）。「上次对齐到底改了什么」。"""
    limit = max(1, min(int(limit or 20), 100))
    return {"ok": True, "items": remote_exec_mod.list_reports(DATA_DIR, limit)}


@app.get("/api/remote/report/{txid}")
def remote_report_get(txid: str):
    """一份完整报告（逐条动作的 before/after）。"""
    if not txid or "/" in txid or "\\" in txid or ".." in txid:
        raise HTTPException(400, "txid 不合法")
    doc = remote_exec_mod.load_report(DATA_DIR, txid)
    if doc is None:
        raise HTTPException(404, "找不到这份对齐记录：%s" % txid)
    return {"ok": True, "report": doc}


# ==================== 翻译 WebSocket ====================

@app.websocket("/ws/translate")
async def ws_translate(ws: WebSocket):
    await ws.accept()
    loop = asyncio.get_running_loop()

    async def send(payload):
        try:
            await ws.send_json(payload)
        except Exception:
            pass

    try:
        while True:
            msg = await ws.receive_json()
            texts = msg.get("texts", [])
            tab_id = msg.get("tab_id")
            engine = msg.get("engine")
            target = msg.get("target_lang")
            if not texts:
                await send({"type": "done", "results": {}})
                continue

            # 进度回调在翻译线程中触发，必须用主循环投递回 WebSocket
            def on_progress(done, total):
                asyncio.run_coroutine_threadsafe(
                    send({"type": "progress", "done": done, "total": total}), loop)

            try:
                # 网络 IO 阻塞，放线程池执行，避免卡住事件循环
                results = await asyncio.to_thread(
                    lambda: state.translator.translate_batch(
                        texts, engine=engine, target=target,
                        on_progress=on_progress))
            except EngineError as e:
                await send({"type": "error", "kind": "engine", "msg": str(e)})
                continue
            except Exception as e:
                await send({"type": "error", "kind": "unknown",
                            "msg": f"{type(e).__name__}: {e}"})
                continue

            # 把翻译结果存到 tab，重新取页面数据时仍可命中
            if tab_id and tab_id in state.tabs:
                tab = state.tabs[tab_id]
                for item in msg.get("entries", []):
                    kind = item.get("kind", "comment")
                    idx = item.get("idx")
                    src = item.get("text")
                    if src and src in results:
                        tab.translations[(kind, idx)] = results[src]

            await send({"type": "done", "results": results})
    except Exception:
        pass


# ---- 客户端诊断日志 ----
@app.post("/api/client-log")
async def client_log(req: dict):
    """接收前端上报的 JS 错误/加载状态。--noconsole 包体里没有控制台，
    这是唯一能看到前端异常的通道。"""
    try:
        with open(CLIENT_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(req, ensure_ascii=False) + "\n")
    except Exception:
        pass
    return {"ok": True}


# ==================== 模组页（2026-10-25）====================
# 数据覆盖型 mod 的源包管理与导入：见 configview/mods_page.py 顶部的长注释。
# ★ 2026-12-12（T16）：合并部署（deploy/build_plan/restore_last）已下线 ——
#   那套能力零引用，玩家真正需要的是 modwall 的「从 mod 就地叠加」。
# ⚠ 必须写在末尾 `app.mount("/")` **之前** —— 那个兜底挂载会把后加的路由吞掉
#   （项目血泪线里记过：给 app 加测试路由踩过同一坑）。
class ModsPageStateReq(BaseModel):
    state: dict


@app.get("/api/mods-page")
def mods_page_list():
    """模组页首屏：源清单 + 页面状态 + 上一次部署记录（历史，只读）。"""
    mods_page.ensure_src(DATA_DIR)
    st = mods_page.load_state(DATA_DIR)
    mods = mods_page.scan_mods(DATA_DIR)
    # 上一次部署记录：那套部署已下线，这里只读展示历史（文件仍在，供界面说明
    # 「以前合并部署过，备份在 backups/mods-deploy/」）。读不到就给空 dict。
    last = {}
    try:
        mp_ = os.path.join(DATA_DIR, mods_page.DEPLOY_NAME)
        if os.path.isfile(mp_):
            with open(mp_, "r", encoding="utf-8") as f:
                last = json.load(f) or {}
    except (OSError, ValueError):
        last = {}
    return {
        "src_dir": mods_page.src_root(DATA_DIR),
        "mods": mods,
        "state": st,
        "last": last,
        "game_dir": state.game_root() or "",
        # ★ T16-a：指向已不存在源的残留记录（真机实测 9 项全是这种）
        "stale": mods_page.stale_keys(st, mods),
    }


@app.post("/api/mods-page/prune-stale")
async def mods_page_prune_stale():
    """清掉 `enabled` / `order` 里指向**已不存在**源的残留记录（T16-a）。

    只改状态，**不碰任何文件** —— 这些名字在 `mods-src` 里已经没有对应目录，
    根本没有文件可动。真实场景：旧包整套换新（名字全变）后，`enabled` 里
    还留着 9 个旧名字，界面上一直显示「目录不存在」的噪音。
    """
    mods_page.ensure_src(DATA_DIR)
    st = mods_page.load_state(DATA_DIR)
    mods = mods_page.scan_mods(DATA_DIR)
    before = mods_page.stale_keys(st, mods)
    n = mods_page.prune_stale(st, mods)
    if n:
        mods_page.save_state(DATA_DIR, st)
    return {"ok": True, "removed": n, "before": before,
            "state": mods_page.load_state(DATA_DIR)}


@app.post("/api/mods-page/import")
async def mods_page_import(request: Request, name: Optional[str] = None):
    """拖拽导入**模组**（模组页专用的一条入口）。

    ★ 2026-10-25（用户反馈）：以前在模组页拖文件走的是 `/api/import/upload`
    —— 那是**导入插件**的解析链路（会弹插件导入弹窗、按插件规则分类），
    与"这一页管的是数据 mod"完全对不上。现在模组页的拖拽走这里：
    只做"把这次上传落地成 `mods-src/<名字>/`"，不解析插件、不弹插件弹窗。

    三种形态都接（目录树 / 单个 .zip|.7z / 散文件），同名**不覆盖**（自动 ` (2)`）。
    """
    files, rel_paths = await _read_upload_form(request)
    if not files:
        raise HTTPException(400, "没有收到文件")
    rel = _parse_rel_paths(rel_paths, len(files))
    saved, base = await _save_uploads(files, rel)
    r = mods_page.import_upload(DATA_DIR, base, saved, rel, name_hint=name or "")
    if not r.get("ok"):
        raise HTTPException(400, r.get("error") or "导入失败")
    return r


# ==================== 双模式入口（玩家 / 开发者）====================
# ★ 2026-10-31（需求确认 Q1）：同一程序双模式。模式存 settings.ui_mode，
#   **根路由按模式返回对应页**（不重定向）：
#   - "dev"（默认，与改造前行为完全一致）：返回 index.html —— E2E 与
#     老用户零感知；
#   - "player"：返回 player.html（玩家模式，只有启动/模组/插件/配置四页）。
#   两条路由必须在下面的 StaticFiles 兜底挂载**之前**定义，
#   否则会被 mount("/") 吞掉（项目既有教训）。

class ModeReq(BaseModel):
    mode: str              # "dev" | "player"


@app.get("/api/mode")
def get_mode():
    """当前界面 + 启动默认界面，分开报。

    `mode` 仍是「现在在哪个界面」（前端既有代码只看它）；
    新增 `default` / `session` 让界面能说清「这是切换的临时状态，还是你的默认」。
    """
    return {"mode": state.current_mode(),
            "default": state.default_mode(),
            "session": state._session_mode is not None}


@app.post("/api/mode")
async def set_mode(req: ModeReq):
    """切换界面：**只影响本次运行**。

    ★ 2026-11-04：以前这里写 `state.settings["ui_mode"]` 再 `save()`，
      等于「切一次 = 改默认」。用户设好「启动时默认进入 = 玩家模式」，
      点一下「切换到开发者模式」就被永久改成开发者模式 —— 下次启动也进错页。
      现在只记在内存里；要改默认请走设置页（写 ui_mode）。
    """
    if req.mode not in ("dev", "player"):
        raise HTTPException(400, "mode 只能是 dev / player")
    cur = state.set_session_mode(req.mode)
    return {"ok": True, "mode": cur, "default": state.default_mode(),
            "session": True}


@app.get("/", include_in_schema=False)
def root_page():
    """根路径：按 ui_mode 返回玩家页或开发者页（FileResponse，无重定向）。"""
    # 当前模式 = 本次切过的优先，否则用启动默认（切换不再改写默认设置）
    name = "player.html" if state.current_mode() == "player" else "index.html"
    p = os.path.join(STATIC_DIR, name)
    if not os.path.isfile(p):
        raise HTTPException(404, f"前端页缺失: {name}")
    return FileResponse(p)


@app.middleware("http")
async def _no_store_middleware(request, call_next):
    # ★ 2026-11-22：所有响应禁缓存。player.html 里 player.js 的 ?v= 参数停在
    #   2026-11-01，用户浏览器一直吃旧 JS —— 一周的界面改动（矩阵/池子/皮肤/
    #   滚动修复）都可能没真正拿到，「改了没生效」「配置不保存」多半是它。
    #   本地服务无带宽顾虑，no-store 一劳永逸。
    resp = await call_next(request)
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ---- 静态前端 ----
if os.path.isdir(STATIC_DIR):
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
