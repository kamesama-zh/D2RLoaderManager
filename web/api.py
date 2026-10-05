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
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from typing import Optional

from fastapi import (
    FastAPI, WebSocket, UploadFile, File, HTTPException, Request,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

# 支持包内相对导入与直接运行两种模式
_HERE = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.dirname(_HERE)
if _PARENT not in __import__("sys").path:
    __import__("sys").path.insert(0, _PARENT)

from configview import config_model as cm  # noqa: E402
from configview import gameproc  # noqa: E402
from configview import importer  # noqa: E402
from configview import jsonconf  # noqa: E402
from configview import paths as app_paths  # noqa: E402
from configview import plugin_manager  # noqa: E402
from configview import scopes as scope_mod  # noqa: E402
from configview import statepack  # noqa: E402
from configview import versioning  # noqa: E402
from configview.plugin_manager import (  # noqa: E402
    PluginConflictError, PluginLockedError, PluginManager, author_split,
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
    # 向后兼容：旧设置里直接填的范围目录（...\d2rloader）
    "d2r_root": "",
    # 当前选中的作用范围 key
    "current_scope": "",
    # 插件 ↔ 配置手工关联表，按范围隔离：{scope_key: {stem: config_name}}
    "plugin_config_map": {},
    "use_browser": False,
    # 主题（H7）：dark | light | system；老 settings.json 无该键时用此默认值
    "theme": "dark",
}


# 打开文件夹的测试缝：单测里设成可调用对象即可避免真的弹资源管理器。
# 生产（打包/源码运行）始终为 None，走 os.startfile。
OPEN_STUB = None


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
    """「打开文件夹」允许的目录根：数据目录 + 游戏目录（哪个为空就跳过）。"""
    roots = []
    try:
        dd = app_paths.data_dir()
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
    return roots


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


def _cleanup_tmp(days=1):
    """清掉超过 `days` 天的上传/导入临时文件（避免数据目录里越积越多）。"""
    cut = time.time() - days * 86400
    for d in (TMP_UPLOAD_DIR, TMP_IMPORT_DIR):
        if not os.path.isdir(d):
            continue
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for n in names:
            p = os.path.join(d, n)
            try:
                if os.path.getmtime(p) < cut:
                    shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) \
                        else os.remove(p)
            except OSError:
                pass


# ---- 会话状态 ----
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
        _cleanup_tmp()

    # ---------- 作用范围 ----------

    def scope_list(self):
        """返回 (scopes, game_dir)。全局永远排第一。

        `d2r_root` 是改名前的旧设置（填的是 `...\\d2rloader`），必须继续可用：
        `normalize_game_dir` 会把它上溯成游戏目录，于是各模组一起被发现。
        **不能只看 `game_dir`** —— 老用户升级上来只有 `d2r_root`，
        那样界面上就只剩「全局」一个范围，模组、A6 版本表、模组层快照全都不见了
        （真实 DOM 的 UI E2E 实测踩到）。
        """
        raw = self.settings.get("game_dir") or self.settings.get("d2r_root") or ""
        game = scope_mod.normalize_game_dir(raw)
        out = list(scope_mod.discover(game)) if game else []
        legacy = _legacy_scope(self.settings.get("d2r_root") or "")
        if legacy and not any(
                os.path.abspath(s.path) == os.path.abspath(legacy.path) for s in out):
            out.insert(0, legacy)
        return out, game

    def find_scope(self, key=None):
        """按 key 找范围；key 为空时用当前选中范围（再退回第一个）。"""
        lst, game = self.scope_list()
        if not lst:
            return None, lst, game
        want = key or self.settings.get("current_scope") or ""
        for s in lst:
            if s.key == want:
                return s, lst, game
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

    def open_tab(self, path, scope_key=None):
        """按扩展名分派：`.json` → JsonTab（定点改写），其余 → TOML 行模型。"""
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
        tab.scope_key = scope_key
        tab.baseline = statepack.baseline_values(
            DATA_DIR, scope_key, os.path.basename(path)) if scope_key else None
        tab_id = uuid.uuid4().hex[:12]
        with self._lock:
            self.tabs[tab_id] = tab
        return tab_id, tab

    def close_tab(self, tab_id):
        with self._lock:
            return self.tabs.pop(tab_id, None) is not None

    def tab(self, tab_id):
        t = self.tabs.get(tab_id)
        if t is None:
            raise HTTPException(404, "标签页不存在")
        return t


state = AppState()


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


class NameOverrideReq(BaseModel):
    stem: str
    text: str = ""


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


def _running_guard(action="此操作"):
    """E7 游戏运行保护：游戏在跑时不许改文件（dll 被占用会写坏）。"""
    if gameproc.is_game_running():
        raise HTTPException(
            409, f"检测到游戏正在运行，{action}已阻止。请先退出游戏再试。")


# ==================== 配置文件编辑 ====================

@app.post("/api/open")
async def open_file(path: str, scope: Optional[str] = None):
    if not os.path.isfile(path):
        raise HTTPException(404, f"文件不存在: {path}")
    try:
        tab_id, tab = state.open_tab(path, scope)
    except jsonconf.JsonParseError as e:
        raise HTTPException(400, f"JSON 语法错误：{e}")
    except Exception as e:
        raise HTTPException(500, f"{type(e).__name__}: {e}")
    return {"tab_id": tab_id, "path": path, "name": os.path.basename(path),
            "fmt": tab.fmt, "kind": tab.kind, "data": tab.data()}


@app.get("/api/tab/{tab_id}")
async def get_tab(tab_id: str):
    tab = state.tab(tab_id)
    return {"path": tab.path, "name": os.path.basename(tab.path),
            "fmt": tab.fmt, "kind": tab.kind, "modified": tab.modified,
            "data": tab.data()}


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
        try:
            new_val = jsonconf.coerce(req.value, jsonconf.vtype_of(cur))
        except ValueError as e:
            raise HTTPException(400, str(e))
        push_undo(tab)
        try:
            tab.text = jsonconf.set_scalar(tab.doc, span_path, new_val)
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
        ln.value = req.value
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


@app.post("/api/tab/{tab_id}/save")
async def save_tab(tab_id: str):
    tab = state.tab(tab_id)
    _running_guard("保存配置")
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
    tab.undo_stack.clear()
    return {"ok": True, "bak": bak if os.path.exists(bak) else None,
            "data": tab.data()}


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


@app.post("/api/cache/clear")
async def clear_cache():
    """工具菜单 / 设置页：清空翻译缓存（下轮翻译重新请求引擎）。

    `cleared` 取**内存缓存的条数**（也就是界面显示的那个数），磁盘文件只作兜底 ——
    曾经数的是磁盘文件，于是界面上写着「缓存 2 条」、点清空却提示「删掉 0 条」，
    用户会以为没清掉。
    """
    cleared = 0
    try:
        cleared = len(state.translator.cache or {})
        if not cleared:
            cache = _load_json(CACHE_PATH, {})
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
async def list_scopes():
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
async def validate_scope_path(path: str):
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
async def get_version():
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
async def installed_packs():
    """把当前安装态与全部档案做哈希比对，供档案列表标出「当前使用中」。"""
    game = state.game_root()
    if not game:
        return {"matched": [], "current": {}}
    return statepack.identify_installed(DATA_DIR, game)


# ==================== 完整状态包（A2/A3/A4/A11/A12/A13） ====================

@app.get("/api/statepacks")
async def list_state_packs():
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
async def get_history(limit: int = 50):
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
async def list_mods():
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
                 and not n.startswith(".")),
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
    _running_guard("修改默认模组")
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
        if not os.path.isdir(os.path.join(game, scope_mod.MODS_DIRNAME, mod)):
            raise HTTPException(400, f"Mods\\ 下没有模组：{mod}")
    try:
        r = plugin_manager.set_default_mod(toml, mod)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(500, f"写入失败：{e}")
    return {"ok": True, **r}


# ==================== 单范围快照（E 节） ====================

@app.get("/api/snapshots")
async def list_snapshots(scope: Optional[str] = None):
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


# ==================== 出厂基线（A4/A5） ====================

@app.get("/api/baseline")
async def get_baseline(scope: Optional[str] = None):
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
async def list_plugins(scope: Optional[str] = None):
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
            "size": p.size, "mtime": p.mtime,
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
async def get_name_overrides():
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


async def _save_uploads(files):
    """把上传文件落到临时目录，返回 (本地路径列表, 临时目录)。"""
    os.makedirs(TMP_UPLOAD_DIR, exist_ok=True)
    saved = []
    for uf in files:
        name = os.path.basename(uf.filename or "upload.bin")   # 防路径穿越
        dest = os.path.join(TMP_UPLOAD_DIR, name)
        with open(dest, "wb") as f:
            f.write(await uf.read())
        saved.append(dest)
    return saved, TMP_UPLOAD_DIR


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
    saved, _ = await _save_uploads(files)
    try:
        result, conflicts, candidates = _add_with_mode(pm, saved, mode)
    finally:
        _cleanup(saved)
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
async def plugin_summaries(scope: Optional[str] = None):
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
async def list_configs(scope: Optional[str] = None):
    pm = state.get_pm(scope)
    if pm is None:
        return {"configs": [], "patches": [], "files": []}
    return {"configs": pm.available_configs(),
            "patches": pm.available_patches(),
            "files": pm.available_files()}


@app.post("/api/plugins/associate")
async def associate_config(req: AssociateReq):
    """手动关联插件与配置文件（按范围存）。"""
    s, _, _ = state.find_scope(req.scope)
    if s is None:
        raise HTTPException(400, "尚未配置游戏目录")
    state.set_config_map(s.key, req.stem, req.config_name)
    state.save()
    return {"ok": True, "scope": s.key}


@app.get("/api/files")
async def list_scope_files(scope: Optional[str] = None):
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
        out.append(d)
    return {"configured": True, "scope": s.to_dict(), "files": out}


# ==================== 设置 ====================

@app.get("/api/settings")
async def get_settings():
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


@app.post("/api/import/upload")
async def import_upload(scope: Optional[str] = None,
                        files: list[UploadFile] = File(...)):
    """B2 包内容解析（上传版）：把拖进窗口的文件存到临时目录后解析。

    返回的 `source` 是临时文件的绝对路径，可直接拿去调 `/api/import/install`。
    """
    saved, _ = await _save_uploads(files)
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
                             inherit_config=req.inherit_config)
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


# ==================== 环境与进程 ====================

@app.get("/api/game/running")
async def game_running():
    """E7：游戏是否在运行（在跑时所有写操作都会被阻止）。"""
    return {"running": gameproc.is_game_running()}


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


def _launch_env():
    """启动页环境：exe 路径、是否存在、loader/游戏是否已在运行、当前参数。"""
    game = state.game_root()
    exe = os.path.join(game, "D2RLoader.exe") if game else ""
    return {
        "configured": bool(game),
        "game_dir": game or "",
        "exe_path": exe,
        "exe_exists": bool(exe) and os.path.isfile(exe),
        "loader_running": gameproc.is_game_running("D2RLoader.exe"),
        "game_running": gameproc.is_game_running("D2R.exe"),
        "launch_arguments": _read_launch_arguments(game),
    }


@app.get("/api/launch")
async def get_launch():
    """H6：启动页环境信息。"""
    return _launch_env()


@app.post("/api/launch")
async def launch_game():
    """H6：以游戏目录为 cwd 启动 D2RLoader.exe。

    - 找不到 exe → {ok:false, reason:"找不到 D2RLoader.exe"}；
    - 游戏或 loader 已在运行 → 只提示、**不启动**；
    - 否则 subprocess.Popen（DETACHED_PROCESS：打包态无控制台不弹黑窗）。
    """
    game = state.game_root()
    if not game:
        return {"ok": False, "launched": False, "reason": "尚未配置游戏目录"}
    exe = os.path.join(game, "D2RLoader.exe")
    if not os.path.isfile(exe):
        return {"ok": False, "launched": False, "reason": "找不到 D2RLoader.exe"}
    if gameproc.is_game_running("D2R.exe") or \
            gameproc.is_game_running("D2RLoader.exe"):
        return {"ok": False, "launched": False, "running": True,
                "reason": "游戏或 loader 已在运行，未重复启动"}
    flags = 0
    if sys.platform.startswith("win"):
        DETACHED_PROCESS = 0x00000008
        CREATE_NEW_PROCESS_GROUP = 0x00000200
        flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    try:
        proc = subprocess.Popen([exe], cwd=game, creationflags=flags)
    except OSError as e:
        return {"ok": False, "launched": False, "reason": f"启动失败：{e}"}
    return {"ok": True, "launched": True, "pid": proc.pid, "exe": exe,
            "loader_running": gameproc.is_game_running("D2RLoader.exe"),
            "game_running": gameproc.is_game_running("D2R.exe")}


@app.get("/api/meta")
async def meta():
    """运行环境元信息，供界面显示数据目录、缓存条数，排查配置丢失问题。"""
    try:
        cache_count = len(state.translator.cache or {})
    except Exception:
        cache_count = 0
    return {
        "data_dir": DATA_DIR,
        "frozen": app_paths.is_frozen(),
        "app_name": app_paths.APP_NAME,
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
    }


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


# ---- 静态前端 ----
if os.path.isdir(STATIC_DIR):
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
