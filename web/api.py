# -*- coding: utf-8 -*-
"""FastAPI 后端：封装 config_model / translator / plugin_manager 三层逻辑。
REST 处理配置编辑与插件管理，WebSocket 推送翻译进度。
纯逻辑层零 UI 依赖，本模块只做 HTTP 薄封装。"""
import asyncio
import json
import os
import shutil
import threading
import uuid
from typing import Optional

from fastapi import FastAPI, WebSocket, UploadFile, File, HTTPException
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

# 支持包内相对导入与直接运行两种模式
_HERE = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.dirname(_HERE)
if _PARENT not in __import__("sys").path:
    __import__("sys").path.insert(0, _PARENT)

from configview import config_model as cm  # noqa: E402
from configview import paths as app_paths  # noqa: E402
from configview.translator import Translator, EngineError  # noqa: E402
from configview.plugin_manager import (  # noqa: E402
    PluginManager, PluginLockedError, RESOURCE_EXTS,
)

# ---- 路径与默认设置 ----
# 数据文件必须放持久目录（打包态 %APPDATA%\ConfigView），不能放 _MEIPASS 临时目录
app_paths.migrate_legacy()
SETTINGS_PATH = app_paths.data_path("settings.json")
CACHE_PATH = app_paths.data_path("translate_cache.json")
CLIENT_LOG = app_paths.data_path("client.log")
STATIC_DIR = os.path.join(_HERE, "static")

DEFAULT_SETTINGS = {
    "engine": "baidu",
    "target_lang": "zh",
    "baidu_appid": "",
    "baidu_secret": "",
    "ai_base_url": "",
    "ai_api_key": "",
    "ai_model": "",
    "d2r_root": "",
    "plugin_config_map": {},
    "use_browser": False,
}


def _load_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return dict(default) if default is not None else {}


def _save_json(path, data):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


# ---- 会话状态 ----
class Tab:
    """一个打开的配置文件会话。"""

    def __init__(self, path):
        self.path = path
        self.lines = []
        self.meta = {}
        self.fmt = "kv"
        self.modified = False
        self.undo_stack = []      # 快照式撤销栈
        self.translations = {}     # key/comment 的翻译结果（前端传入或批量翻译产出）

    def snapshot(self):
        return [ln.copy() for ln in self.lines]

    def data(self):
        return _serialize_for_frontend(self.lines, self.meta, self.translations)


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
    snapshot() 每次都返回新 list，`is not` 永远成立 → 每个改动都压栈，
    50 上限被无意义的重复快照占满，撤销粒度退化。改为按内容指纹判重。
    """
    fp = _fingerprint(tab.lines)
    if tab.undo_stack and _fingerprint(tab.undo_stack[-1]) == fp:
        return False
    tab.undo_stack.append(tab.snapshot())
    if len(tab.undo_stack) > 50:
        tab.undo_stack.pop(0)
    return True


class AppState:
    def __init__(self):
        loaded = _load_json(SETTINGS_PATH, {})
        self.settings = {**DEFAULT_SETTINGS, **loaded}
        self.translator = Translator(self.settings, CACHE_PATH)
        self.tabs = {}
        self._lock = threading.Lock()
        self._pm_cache = {}

    def get_pm(self):
        root = self.settings.get("d2r_root", "")
        if not root:
            return None
        pm = self._pm_cache.get(root)
        if pm is None:
            pm = PluginManager(root, self.settings.get("plugin_config_map"))
            self._pm_cache[root] = pm
        return pm

    def reload(self):
        loaded = _load_json(SETTINGS_PATH, {})
        self.settings = {**DEFAULT_SETTINGS, **loaded}
        self.translator.settings = self.settings
        self._pm_cache.clear()

    def open_tab(self, path):
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
        lines, meta = cm.parse(text)
        tab = Tab(path)
        tab.lines = lines
        tab.meta = meta
        tab.fmt = meta.get("fmt", "kv")
        tab_id = uuid.uuid4().hex[:12]
        with self._lock:
            self.tabs[tab_id] = tab
        return tab_id, tab

    def close_tab(self, tab_id):
        with self._lock:
            return self.tabs.pop(tab_id, None) is not None


state = AppState()


# ---- Pydantic 请求模型 ----
class UpdateReq(BaseModel):
    idx: int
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


class SettingsReq(BaseModel):
    settings: dict


class SaveAsReq(BaseModel):
    path: str


class ConflictResolveReq(BaseModel):
    # 占位，冲突解决走 WebSocket 交互
    pass


# ---- 配置编辑 API ----
app = FastAPI(title="ConfigView API")


@app.post("/api/open")
async def open_file(path: str):
    if not os.path.isfile(path):
        raise HTTPException(404, f"文件不存在: {path}")
    try:
        tab_id, tab = state.open_tab(path)
    except Exception as e:
        raise HTTPException(500, str(e))
    return {"tab_id": tab_id, "path": path, "name": os.path.basename(path),
            "fmt": tab.fmt, "data": tab.data()}


@app.get("/api/tab/{tab_id}")
async def get_tab(tab_id: str):
    tab = state.tabs.get(tab_id)
    if tab is None:
        raise HTTPException(404, "标签页不存在")
    return {"path": tab.path, "name": os.path.basename(tab.path),
            "fmt": tab.fmt, "modified": tab.modified, "data": tab.data()}


@app.post("/api/tab/{tab_id}/update")
async def update_entry(tab_id: str, req: UpdateReq):
    tab = state.tabs.get(tab_id)
    if tab is None:
        raise HTTPException(404, "标签页不存在")
    if req.idx < 0 or req.idx >= len(tab.lines):
        raise HTTPException(400, "行索引越界")
    ln = tab.lines[req.idx]
    if ln.kind != "entry":
        raise HTTPException(400, "非选项行")
    push_undo(tab)
    if req.value is not None:
        if ln.vtype == "string" and ln.quote:
            ln.value = req.value
        else:
            ln.value = req.value
    if req.items is not None and ln.vtype == "array":
        ln.items = list(req.items)
    tab.modified = True
    return {"ok": True}


@app.post("/api/tab/{tab_id}/add")
async def add_entry(tab_id: str, req: AddEntryReq):
    tab = state.tabs.get(tab_id)
    if tab is None:
        raise HTTPException(404, "标签页不存在")
    push_undo(tab)
    new_idx = cm.insert_entry(tab.lines, req.at_idx, req.key, req.value,
                              tab.fmt, req.comment or None)
    tab.modified = True
    return {"ok": True, "new_idx": new_idx, "data": tab.data()}


@app.post("/api/tab/{tab_id}/delete")
async def delete_entry(tab_id: str, req: DeleteReq):
    tab = state.tabs.get(tab_id)
    if tab is None:
        raise HTTPException(404, "标签页不存在")
    if req.idx < 0 or req.idx >= len(tab.lines):
        raise HTTPException(400, "行索引越界")
    push_undo(tab)
    cm.delete_entry(tab.lines, req.idx)
    tab.modified = True
    return {"ok": True, "data": tab.data()}


@app.post("/api/tab/{tab_id}/undo")
async def undo(tab_id: str):
    tab = state.tabs.get(tab_id)
    if tab is None:
        raise HTTPException(404, "标签页不存在")
    if not tab.undo_stack:
        return {"ok": False, "msg": "无可撤销操作"}
    tab.lines = tab.undo_stack.pop()
    tab.modified = True
    return {"ok": True, "data": tab.data()}


@app.post("/api/tab/{tab_id}/save")
async def save_tab(tab_id: str):
    tab = state.tabs.get(tab_id)
    if tab is None:
        raise HTTPException(404, "标签页不存在")
    # .bak 首次备份（不覆盖已有）
    bak = tab.path + ".bak"
    if not os.path.exists(bak) and os.path.isfile(tab.path):
        try:
            shutil.copy2(tab.path, bak)
        except Exception:
            pass
    text = cm.serialize(tab.lines, tab.meta.get("newline", "\n"),
                        tab.meta.get("trailing_newline", True))
    with open(tab.path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    tab.modified = False
    tab.undo_stack.clear()
    return {"ok": True, "bak": bak if os.path.exists(bak) else None}


@app.post("/api/tab/{tab_id}/save-as")
async def save_tab_as(tab_id: str, req: SaveAsReq):
    """另存为：把当前编辑内容写到新路径，并把标签页切换到新文件。

    与「保存」不同：目标可以是任意路径，不生成 .bak（覆写已有文件除外）。
    """
    tab = state.tabs.get(tab_id)
    if tab is None:
        raise HTTPException(404, "标签页不存在")
    dst = (req.path or "").strip().strip('"')
    if not dst:
        raise HTTPException(400, "目标路径不能为空")
    parent = os.path.dirname(os.path.abspath(dst))
    if not os.path.isdir(parent):
        raise HTTPException(400, f"目标目录不存在：{parent}")

    # 覆写已有文件时先备份，避免误覆盖不可逆
    bak = None
    if os.path.isfile(dst) and os.path.abspath(dst) != os.path.abspath(tab.path):
        bak = dst + ".bak"
        if not os.path.exists(bak):
            try:
                shutil.copy2(dst, bak)
            except Exception:
                bak = None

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
            "fmt": tab.fmt, "modified": False, "bak": bak, "data": tab.data()}


@app.post("/api/cache/clear")
async def clear_cache():
    """工具菜单：清空翻译缓存（下轮翻译重新请求引擎）。"""
    cleared = 0
    try:
        cache = _load_json(CACHE_PATH, {})
        cleared = len(cache) if isinstance(cache, dict) else 0
        state.translator.clear_cache()      # 同时清内存缓存并落盘
    except Exception:
        pass
    return {"ok": True, "cleared": cleared}


@app.post("/api/tab/{tab_id}/edit")
async def edit_entry(tab_id: str, req: EditEntryReq):
    """编辑选项名与注释（整块替换注释，可撤销）。"""
    tab = state.tabs.get(tab_id)
    if tab is None:
        raise HTTPException(404, "标签页不存在")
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
    # 注释块删除/插入会移动条目行，重新定位
    new_idx = req.idx - removed + inserted
    tab.modified = True
    return {"ok": True, "new_idx": new_idx, "data": tab.data()}


@app.post("/api/tab/{tab_id}/writeback")
async def writeback_one(tab_id: str, req: WritebackReq):
    tab = state.tabs.get(tab_id)
    if tab is None:
        raise HTTPException(404, "标签页不存在")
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
    tab = state.tabs.get(tab_id)
    if tab is None:
        raise HTTPException(404, "标签页不存在")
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


# ---- 插件管理 API ----
@app.get("/api/plugins")
async def list_plugins():
    pm = state.get_pm()
    if pm is None:
        return {"configured": False, "plugins": [], "stats": {}}
    ok, missing = PluginManager.validate_root(pm.root)
    if not ok:
        return {"configured": False, "missing": missing,
                "plugins": [], "stats": {}}
    plugins = pm.scan()
    result = []
    for p in plugins:
        result.append({
            "name": p.name, "stem": p.stem, "enabled": p.enabled,
            "size": p.size, "mtime": p.mtime,
            "config_path": p.config_path,
            "config_name": os.path.basename(p.config_path) if p.config_path else None,
        })
    enabled = sum(1 for p in result if p["enabled"])
    return {
        "configured": True, "plugins": result,
        "stats": {"total": len(result), "enabled": enabled,
                  "disabled": len(result) - enabled},
    }


@app.post("/api/plugins/toggle")
async def toggle_plugin(req: ToggleReq):
    pm = state.get_pm()
    if pm is None:
        raise HTTPException(400, "未配置 D2RLoader 目录")
    try:
        moved = pm.toggle(req.name, req.enable)
    except PluginLockedError as e:
        raise HTTPException(409, str(e))
    except FileNotFoundError:
        raise HTTPException(404, f"插件不存在: {req.name}")
    return {"ok": True, "moved": moved}


@app.post("/api/plugins/enable-all")
async def enable_all_plugins():
    pm = state.get_pm()
    if pm is None:
        raise HTTPException(400, "未配置 D2RLoader 目录")
    moved = pm.enable_all()
    return {"ok": True, "moved": moved}


def _add_with_mode(pm, paths, mode):
    """按模式添加插件文件。mode: probe（只探测冲突，不改动）| skip | overwrite | rename。
    返回 (result, conflicts, candidates)。"""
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
    tmp_dir = app_paths.data_path(".tmp_upload")
    os.makedirs(tmp_dir, exist_ok=True)
    saved = []
    for uf in files:
        name = os.path.basename(uf.filename or "upload.bin")   # 防路径穿越
        dest = os.path.join(tmp_dir, name)
        with open(dest, "wb") as f:
            f.write(await uf.read())
        saved.append(dest)
    return saved, tmp_dir


def _cleanup(paths):
    for p in paths:
        try:
            os.remove(p)
        except Exception:
            pass


@app.post("/api/plugins/add")
async def add_plugins(mode: str = "probe", files: list[UploadFile] = File(...)):
    """mode=probe 只返回冲突清单（不改动任何文件），避免"先加一遍再重传"导致重复副本。"""
    pm = state.get_pm()
    if pm is None:
        raise HTTPException(400, "未配置 D2RLoader 目录")
    saved, _ = await _save_uploads(files)
    try:
        result, conflicts, candidates = _add_with_mode(pm, saved, mode)
    finally:
        _cleanup(saved)
    return {"ok": True, "mode": mode, "result": result,
            "conflicts": conflicts, "candidates": candidates}


class AddPathsReq(BaseModel):
    paths: list
    mode: str = "probe"


@app.post("/api/plugins/add-paths")
async def add_plugins_paths(req: AddPathsReq):
    """原生文件对话框拿到真实路径后直接添加（无需上传）。"""
    pm = state.get_pm()
    if pm is None:
        raise HTTPException(400, "未配置 D2RLoader 目录")
    valid = [p for p in req.paths if p and os.path.isfile(p)]
    if not valid:
        raise HTTPException(400, "没有有效的插件文件")
    result, conflicts, candidates = _add_with_mode(pm, valid, req.mode)
    return {"ok": True, "mode": req.mode, "result": result,
            "conflicts": conflicts, "candidates": candidates}


@app.get("/api/plugins/summaries")
async def plugin_summaries():
    """插件名的中文摘要（走当前翻译引擎，命中缓存即时返回）。"""
    pm = state.get_pm()
    if pm is None:
        return {"summaries": {}}
    names = []
    for p in pm.scan():
        stem = p.stem
        for pre in ("d2rl-", "d2rl_"):
            if stem.lower().startswith(pre):
                stem = stem[len(pre):]
                break
        names.append((p.name, stem.replace("_", " ").replace("-", " ")))
    texts = [t for _, t in names]
    try:
        results = state.translator.translate_batch(texts)
    except EngineError as e:
        return {"summaries": {}, "error": str(e)}
    except Exception as e:
        return {"summaries": {}, "error": f"{type(e).__name__}: {e}"}
    out = {}
    for name, src in names:
        out[name] = results.get(src, "")
    return {"summaries": out}


@app.get("/api/plugins/configs")
async def list_configs():
    pm = state.get_pm()
    if pm is None:
        return {"configs": []}
    return {"configs": pm.available_configs()}


@app.post("/api/plugins/associate")
async def associate_config(stem: str, config_name: str):
    """手动关联插件与配置文件。"""
    pcm = state.settings.setdefault("plugin_config_map", {})
    pcm[stem] = config_name
    _save_json(SETTINGS_PATH, state.settings)
    state._pm_cache.clear()
    return {"ok": True}


# ---- 设置 API ----
@app.get("/api/settings")
async def get_settings():
    s = dict(state.settings)
    # 密钥打码返回
    if s.get("baidu_secret"):
        s["baidu_secret_masked"] = "*" * len(s["baidu_secret"])
        s["baidu_secret"] = ""
    if s.get("ai_api_key"):
        s["ai_api_key_masked"] = "*" * len(s["ai_api_key"])
        s["ai_api_key"] = ""
    return s


@app.post("/api/settings")
async def save_settings(req: SettingsReq):
    new = req.settings
    # 密钥为空时保留旧值（打码返回时前端会传空）
    if not new.get("baidu_secret"):
        new["baidu_secret"] = state.settings.get("baidu_secret", "")
    if not new.get("ai_api_key"):
        new["ai_api_key"] = state.settings.get("ai_api_key", "")
    state.settings.update(new)
    _save_json(SETTINGS_PATH, state.settings)
    state.translator.settings = state.settings
    state._pm_cache.clear()
    return {"ok": True}


@app.post("/api/settings/validate-root")
async def validate_root(root: str):
    ok, missing = PluginManager.validate_root(root)
    return {"ok": ok, "missing": missing}


# ---- 翻译 WebSocket ----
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


@app.get("/api/meta")
async def meta():
    """运行环境元信息，供界面显示数据目录、排查配置丢失问题。"""
    return {
        "data_dir": app_paths.data_dir(),
        "frozen": app_paths.is_frozen(),
        "settings_path": SETTINGS_PATH,
        "settings_exists": os.path.isfile(SETTINGS_PATH),
        "cache_path": CACHE_PATH,
    }


# ---- 静态前端 ----
if os.path.isdir(STATIC_DIR):
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
