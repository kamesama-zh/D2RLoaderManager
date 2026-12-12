# -*- coding: utf-8 -*-
"""对齐计划（T5）：三段式动作 + 两组删除候选。**只读，不写游戏目录。**

## 为什么要有「计划」这一层

对齐要动 1.88 GB / 8,079 个文件，其中既有「必须写」也有「可能要删」。
把这两类混在一个执行器里，一旦判断错就是玩家的存档环境被改坏、且无法解释改了什么。
所以先产出**可核对、可序列化、可复算**的计划：

1. 计划是**纯函数产物**（清单 + 磁盘扫描 → 动作列表），不发请求、不读全局状态；
2. 计划是**人可以看的**：每个动作带原因（缺失 / 内容不符 / 双份 .dll 会让插件生效……）；
3. 计划是**没有副作用的**：执行（staging → rename → 回滚）属于 T7，
   本模块只回答「要做什么」，不回答「怎么做才安全」。

## 三段式（顺序即执行顺序）

| 段 | 内容 | 为什么在这一段 |
|---|---|---|
| `baseline` 基线补齐 | 官方基线里的文件，磁盘缺失或内容不符 | 先把「本就该有的」补齐；缺这一步，后面的增量会落在残缺环境上 |
| `delta` 增量写入 | 改版新增 / 改动的文件（清单 `delta`） | 与基线分开，是为了让报告能说「其中 757 个是改动、1,314 个是新增」，也让 T2b 增量包能只取这一段 |
| `disabled` 禁用表强制 | 该插件必须是禁用态 | **必须最后**：基线补齐会把 `x` 写进来，若先强制禁用、后写文件，会把刚写的 `x` 覆盖回 `x.dll` |

`disabled` 段**幂等**：已经是禁用态（无扩展名文件在、`.dll` 不在）时产出 0 个动作，
重复执行不会产生任何写操作。

## 两组删除候选（D4 决策）

| 组 | 来源 | 默认勾选 | 为什么 |
|---|---|---|---|
| `declared` 声明删除 | 清单 `deleted`（发布方显式声明「改版不要」） | **是** | 不删就会留下「官方有、改版不该有」的文件，且下次对齐还会被当成多余 |
| `residue` 残留 | 受管目录里的备份/副本/运行时日志 | 否 | 删了不影响游戏，但属于玩家自己的东西，默认不动 |
| `extra` 清单外 | 受管目录里既不在清单、也不是残留的文件 | 否 | **可能是玩家自装的插件**，误删等于删玩家的东西 |

「疑似多余」判据里有一处必须显式扣掉：**禁用态文件本身**。
禁用态的 `x`（无扩展名）不在清单 `files` 里（清单里是 `x.dll` 那条的兄弟形态），
若只按「清单外 = 多余」判定，这 4 个禁用态文件会直接进候选项并被删掉 ——
于是「插件被禁用」这件事被抹掉，下次对齐又把 `.dll` 装回来，玩家会看到
「我明明关掉的插件又开了」。这是可行性评审里列为 P0 的那条，本模块按
`disabled[].path` 显式排除。

## 保留记忆（`state/remoteignore.json`）

玩家选「全部保留」后，该路径记进这份文件，**下一次不再出现在候选里**。
记忆按 `manifestSha256` 绑定：清单换了（发布新版本）→ 旧记忆不再生效，
被保留的文件重新出现让人复核一遍。理由是「清单换了，这些文件与新清单的关系
可能已经不同」，不问就沿用旧决定等于让一次过时的判断永久生效。
"""
import hashlib
import json
import os
import tempfile

from . import paths as app_paths
from . import remote_manifest as rm

#: 计划格式版本。字段变更（增删键）时递增，前端据此判断要不要提示刷新
PLAN_FORMAT = 1

#: 状态目录名（数据目录下）：`state/remoteignore.json`；T7 的执行报告也在 `state/`
STATE_SUBDIR = "state"
IGNORE_NAME = "remoteignore.json"

#: 三段名（顺序即执行顺序）
SEG_BASELINE = "baseline"
SEG_DELTA = "delta"
SEG_DISABLED = "disabled"

#: 候选组名
GROUP_DECLARED = "declared"
GROUP_RESIDUE = "residue"
GROUP_EXTRA = "extra"

#: 组的中文标签与默认勾选（D4：只有「声明删除」默认勾）
GROUP_META = {
    GROUP_DECLARED: {"label": "发布方声明删除", "defaultSelected": True,
                     "hint": "改版明确不要的官方文件，勾选后会删除；不勾则保留"},
    GROUP_RESIDUE: {"label": "备份 / 副本 / 日志", "defaultSelected": False,
                    "hint": "历史残留，删了不影响游戏；保留不影响对齐"},
    GROUP_EXTRA: {"label": "清单外的文件", "defaultSelected": False,
                  "hint": "可能是你自己装的插件，默认不动；确认无用再勾"},
}

#: 残留候选上限。超过就只报数量 —— 一个有几万个残留文件的目录，
#: 把所有路径塞进响应体只会让界面卡死，也说明该先整理目录
MAX_RESIDUE_CANDIDATES = 5000

#: 扫描错误在计划里最多列多少条（全列出来前端也没法逐条处理）
MAX_REPORTED_ERRORS = 50


class PlanError(RuntimeError):
    """计划层错误。带中文原因，调用方可直接展示。"""


# --------------------------------------------------------------------------
# 清单指纹
# --------------------------------------------------------------------------
def manifest_fingerprint(path):
    """读清单并算**文件字节**的 sha256。

    用文件字节而不是「解析后重新序列化」的字节：发布出去的 `pack.json`
    记的就是文件本身的 sha256，两处必须能对上，否则「下载的清单」与
    「保留记忆绑定的清单」会指向不同的东西。
    """
    path = os.path.abspath(path)
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        raise PlanError("读不到清单：%s（%s）" % (path, e))
    sha = hashlib.sha256(raw).hexdigest()
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise PlanError("清单不是合法 JSON：%s（%s）" % (path, e))
    return doc, sha


# --------------------------------------------------------------------------
# 磁盘扫描（含残留）
# --------------------------------------------------------------------------
def scan_disk(game_dir, roots, *, with_hash=True, on_progress=None,
              max_residue=MAX_RESIDUE_CANDIDATES, include_runtime=False):
    """扫受管子树，返回 `{managed, residue, errors, scanned, residueTruncated}`。

    `managed` 直接复用 `remote_manifest.scan_roots` —— **不另写一套扫法**：
    清单生成与对齐计划如果各有一套「哪些算受管文件」的判据，迟早会分叉，
    表现为「清单里有 8,079 条，计划报 8,100 个文件」，玩家无从判断谁对。

    `include_runtime=True`（T14 强制恢复专用）：运行时产物（`*.meta`）也扫进来，
    否则 restore 计划会把 840 个原样 `.meta` 判成「缺失」全量重写 ——
    磁盘扫描根本看不到它们，计划层的「内容一致则跳过」永远不命中。

    残留（备份/副本/日志）单独再走一遍：`scan_roots` 刻意不收它们，
    但它们正是「疑似多余」候选的主要来源，不能看不见。
    """
    managed = rm.scan_roots(game_dir, roots, with_hash=with_hash,
                            on_progress=on_progress,
                            include_runtime=include_runtime)
    residue, truncated = _scan_residue(game_dir, roots, max_residue)
    return {
        "managed": managed["files"],
        "residue": residue,
        "errors": managed["errors"],
        "scanned": managed["scanned"],
        "residueTruncated": truncated,
    }


def _scan_residue(game_dir, roots, cap):
    """只收残留文件（备份 / 副本 / 运行时日志）。不算 hash —— 只看大小。"""
    game_dir = os.path.abspath(game_dir)
    out = {}
    truncated = False

    def _add(abs_path):
        nonlocal truncated
        if len(out) >= cap:
            truncated = True
            return
        rel = os.path.relpath(abs_path, game_dir).replace(os.sep, "/")
        try:
            st = os.stat(abs_path)
        except OSError:
            return
        out[rm.norm_key(rel)] = {"path": rel, "size": st.st_size, "sha256": ""}

    for rel_root in roots:
        rel_root = rm.validate_rel(rel_root)
        ap_root = os.path.join(game_dir, rel_root.replace("/", os.sep))
        if os.path.isfile(ap_root):
            if rm.is_excluded(rel_root):
                _add(ap_root)
            continue
        if not os.path.isdir(ap_root):
            continue
        for dirpath, _dirnames, filenames in os.walk(ap_root):
            # ★ 不剪枝：`plugins - 副本/` 整枝都是候选，剪掉就看不见了
            for fn in sorted(filenames):
                rel = os.path.relpath(os.path.join(dirpath, fn),
                                      game_dir).replace(os.sep, "/")
                if not rm.is_excluded(rel):
                    continue
                # ★ 2026-12-13：全局配置目录里的非 toml 是**插件运行期状态**
                #   （imgui.ini / cheatsettings.json / *.learned.txt /
                #   d2rl-auto-organize.json …）。它们不越积越大，删了等于把
                #   玩家的窗口布局、作弊开关、已学词条一起重置 —— 绝不能当
                #   "可选清理"列出来（实测它们出现在候选里，还带「彻底删」）。
                if rm.is_global_config_non_toml(rel):
                    continue
                # ★ 运行时产物里只有**日志**进候选。`*.meta`（Unity 缓存元数据）
                #   不进：它们是插件正常工作的缓存，删了下次进游戏整批重下，
                #   而且 46 条逐个列出来全是噪音（2026-12-12 真机踩过：
                #   全列出来 50 项候选，玩家根本没法分辨哪个能删）。
                #   日志则是「越积越大、删了也无所谓」的真候选。
                if rm.is_runtime_output(rel) and not rm.is_runtime_log(rel):
                    continue
                _add(os.path.join(dirpath, fn))
    return out, truncated


# --------------------------------------------------------------------------
# 计划构建
# --------------------------------------------------------------------------
def _action(op, path, *, reason, **extra):
    item = {"op": op, "path": path, "reason": reason}
    item.update(extra)
    return item


def _disabled_specs(doc):
    """校验并规整 `disabled` 段。返回 `[{path, dll, bothPresent}]`。"""
    raw = doc.get("disabled") or []
    if not isinstance(raw, list):
        raise PlanError("清单的 disabled 不是数组")
    out = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict) or not item.get("path") or not item.get("dll"):
            raise PlanError("disabled[%d] 缺少 path/dll" % i)
        out.append({
            "path": rm.validate_rel(item["path"]),
            "dll": rm.validate_rel(item["dll"]),
            "bothPresent": bool(item.get("bothPresent")),
        })
    return out


def _deleted_specs(doc):
    raw = doc.get("deleted") or []
    if not isinstance(raw, list):
        raise PlanError("清单的 deleted 不是数组")
    out = []
    for i, item in enumerate(raw):
        if isinstance(item, str):
            out.append({"path": rm.validate_rel(item), "reason": ""})
            continue
        if not isinstance(item, dict) or not item.get("path"):
            raise PlanError("deleted[%d] 缺少 path" % i)
        out.append({"path": rm.validate_rel(item["path"]),
                    "reason": str(item.get("reason") or "")})
    return out


def _config_section(doc, disk_files, game_dir, file_keys=None):
    """配置段：哪些「只在缺失时写」，哪个键必须校准。

    `ifMissing` 存在的文件**不动** —— 那是玩家调过的参数，覆盖等于每次对齐都重置。
    `ensure` 只报告「当前值 vs 期望值」，不在这里改（改属 T7）。

    `file_keys`：清单 `files` 的归一化路径集合。同一条路径若**也在 files 里**，
    这里一律降级成 `keep`（不发写动作）——原因是一个只在全新机出现的死锁：

        `_run_writes` 用 `os.replace(staging/x, game/x)` 把解包出来的文件**搬走**，
        staging 里就没有它了；配置段再去 staging 取同一个 key，源文件已不存在，
        `os.replace` 抛 FileNotFoundError → 整次安装回滚。

    旧机永远踩不到（文件已在，`op` 是 `keep`），所以这条 bug 从 T7 上线到
    2026-12-12 的全新机演练才第一次暴露。发布清单里 116 条 `ifMissing`
    与 `files` **100% 重叠**，即「第一次装的人一定装不上」。
    """
    policy = doc.get("configPolicy") or {}
    if not isinstance(policy, dict):
        raise PlanError("清单的 configPolicy 不是对象")

    file_keys = file_keys or set()
    if_missing = []
    for p in policy.get("ifMissing") or []:
        rel = rm.validate_rel(p)
        key = rm.norm_key(rel)
        exists = key in disk_files
        if key in file_keys:
            if_missing.append({
                "path": rel,
                "exists": exists,
                # ★ 不发写动作：这条路径由基线段按文件规则负责（缺失就写、
                #   玩家改过就保留）。这里再发一次就是同一个文件写两遍。
                "op": "keep",
                "reason": ("随包发布（与清单 files 同路径）；已存在，玩家可能改过，不覆盖"
                           if exists else
                           "随包发布（与清单 files 同路径）；缺失时由基线段写入，不单独补"),
            })
            continue
        if_missing.append({
            "path": rel,
            "exists": exists,
            "op": "keep" if exists else "write",
            "reason": "已存在（玩家可能改过，不覆盖）" if exists else "缺失（写默认值）",
        })
    if_missing.sort(key=lambda x: x["path"].casefold())

    ensure = []
    for item in policy.get("ensure") or []:
        if not isinstance(item, dict) or not item.get("path"):
            raise PlanError("configPolicy.ensure 条目缺少 path")
        rel = rm.validate_rel(item["path"])
        table = str(item.get("table") or "")
        key = str(item.get("key") or "")
        want = item.get("value")
        current, readable = _read_key(game_dir, rel, table, key)
        same = _same_value(current, want)
        ensure.append({
            "path": rel, "table": table, "key": key, "value": want,
            "current": current,
            "readable": readable,
            "op": "ok" if same else "set",
            "reason": "已符合" if same else
                      ("需要校准（当前 %r，应为 %r）" % (current, want))
                      if readable else "配置文件读不出来，按「需要校准」处理",
        })
    return {"ifMissing": if_missing, "ensure": ensure}


def _read_key(game_dir, rel, table, key):
    """读 toml 里的一个键，返回 `(值, 是否读成功)`。

    用 `tomllib`（3.11+ 标准库）：读失败一律返回 `(None, False)`，
    让调用方判「需要校准」而不是「已符合」——**读不出内容时假定不符合**，
    因为「假定符合」会让改版根本不加载，而这是最难自查的一种失败。
    """
    path = os.path.join(game_dir, rel.replace("/", os.sep))
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return None, False
    try:
        import tomllib
        doc = tomllib.loads(raw.decode("utf-8", "replace"))
    except Exception:                      # noqa: BLE001 —— 坏 toml 也算读不出
        return None, False
    node = doc
    for part in [table] if table else []:
        if not isinstance(node, dict) or part not in node:
            return None, True
        node = node[part]
    if not isinstance(node, dict):
        return None, True
    return node.get(key), True


def _same_value(current, want):
    if isinstance(want, str):
        return isinstance(current, str) and current.strip() == want.strip()
    return current == want


def _residue_candidates(residue_files):
    """把残留文件变成候选：运行时日志**按目录折叠**成一条。

    单个日志目录实测 121 个文件 / 75.7 MB。逐个列出来既没法看，
    也会让「全选」变成一次删掉上百个文件的批量操作 —— 折叠成一条，
    玩家看到的是「这个目录 121 个日志共 75.7 MB」，判断成本低得多。
    """
    dirs = {}      # 运行时产物目录 rel -> {files, bytes}
    files = []
    for item in residue_files:
        path = item["path"]
        if rm.is_runtime_output(path):
            # ★ `.meta`（Unity HTTP 缓存元数据）不进候选：删了下次进游戏
            #   整批重下，是插件正常工作的一部分。这里再挡一次是最后一道
            #   防线 —— _scan_residue 已经不收它们，但旧快照 / 保留记忆 /
            #   未来改动仍可能把 .meta 塞进 residue。
            if not rm.is_runtime_log(path):
                continue
            # 日志折叠成一条目录（121 个日志 / 75.7 MB 逐条列没法看）
            parts = path.split("/")
            for i in range(1, len(parts)):
                if parts[i].casefold() in rm._RUNTIME_DIRS \
                        and parts[i - 1].casefold() == rm._RUNTIME_PARENT:
                    key = "/".join(parts[:i + 1])
                    slot = dirs.setdefault(key, {"files": 0, "bytes": 0})
                    slot["files"] += 1
                    slot["bytes"] += item["size"]
                    break
            continue
        files.append(item)

    out = []
    for key in sorted(dirs, key=str.casefold):
        slot = dirs[key]
        out.append({
            "path": key, "kind": "dir", "group": GROUP_RESIDUE,
            "bytes": slot["bytes"], "files": slot["files"],
            # 说明列不再重复「N 个文件 / M MB」——那两样界面在大小列里自己拼，
            # 说明列只回答「这是什么、为什么在候选里」。
            "reason": "运行时日志，每跑一次游戏就变；清单刻意不收",
        })
    out.sort(key=lambda x: x["path"].casefold())
    for item in files:
        out.append({
            "path": item["path"], "kind": "file", "group": GROUP_RESIDUE,
            "bytes": item["size"], "files": 1,
            "reason": "历史备份 / 手工副本，清单刻意不收",
        })
    return out


def build_plan(doc, disk, *, manifest_sha, game_dir, ignore=None, mode="hash",
               manifest_file=""):
    """由「清单 + 磁盘扫描结果」算出对齐计划。纯函数：可复算、可单测。

    `disk` 是 `scan_disk()` 的返回值（或同构字典），`ignore` 是
    `load_ignore()` 的返回值（None 表示没有保留记忆）。

    ## `mode` 取值

    - `"hash"`（默认）/ `"size"`：普通对齐（T5）。存在即保留（configPolicy）、
      运行时产物（日志 / `*.meta`）不碰。
    - `"restore"`（T14 强制恢复）：**反向操作** —— 无视「存在即保留」、无视
      运行时产物口径，把全部受管文件按清单逐字节重写（相当于「重装但不重新
      下载」）。`.meta` **要**写回清单值（这正是"恢复原状"的语义）。
      执行层完全复用 T7 的 staging→校验→落盘→回滚链路 —— 强制恢复比普通
      对齐**更**需要可回滚。
    """
    if not isinstance(doc, dict):
        raise PlanError("清单顶层不是对象")
    if mode not in ("hash", "size", "restore"):
        raise PlanError("mode 只能是 hash / size / restore，收到 %r" % mode)
    fv = doc.get("formatVersion")
    if fv != rm.MANIFEST_FORMAT:
        raise PlanError(
            "清单格式版本 %r 不对：对齐计划只认改版清单（formatVersion=%d）；"
            "官方清单（1）不能直接用来对齐，它不知道改版关了哪些插件"
            % (fv, rm.MANIFEST_FORMAT))
    if not manifest_sha:
        raise PlanError("缺少清单指纹（manifest_sha）：保留记忆要按它绑定")

    parsed = rm.parse_official(doc)
    files = parsed["files"]
    delta = doc.get("delta") or {}
    if not isinstance(delta, dict):
        raise PlanError("清单的 delta 不是对象")
    delta_keys = set()
    for name in ("changed", "added"):
        for p in delta.get(name) or []:
            delta_keys.add(rm.norm_key(rm.validate_rel(p)))

    disk_files = disk.get("managed") or {}
    game_dir = os.path.abspath(game_dir)
    with_hash = (mode != "size")

    warnings = []

    # ---- 基线 / 增量：写哪些文件 ----
    #
    # ★ 两类配置文件：**存在就一个字节都不写**。
    #
    #  ① `configPolicy.ifMissing`：玩家可编辑的插件配置，存在即保留；
    #  ② `configPolicy.ensure` 的 path：根级 `d2rloader/config/d2rloader.toml`。
    #     它不在 `ifMissing` 里（那边是「整文件缺失才写」的语义），但同样**属于玩家**：
    #     9,329 字节里装着全部 `[d2rcore.*]` 规则，而启动器切模组只改其中
    #     `default_mod` 一个键 —— 玩家一点「切换模组」，这份文件的 sha256 就与清单
    #     不符，若按「内容不符 → 写」处理，下次对齐会**把整份文件换成包里的默认值**，
    #     玩家调过的核心规则全部归零。这类文件只能由 `ensure` 按键校准，不能整文件覆盖。
    #
    # 判据必须锚在「文件是否存在」，不能锚在「内容是否相符」：逐字节比对对被改过的
    # 配置**必然**判「内容不符」→ 产出写动作 → 执行层照做 → 每次对齐都重置玩家参数，
    # 而清单里写的是「存在即保留」。T5 只出计划时看不出来（不写盘），T7 一执行就是真事故。
    preserve_keys = set()
    _policy = doc.get("configPolicy") or {}
    if isinstance(_policy, dict):
        for x in _policy.get("ifMissing") or []:
            try:
                preserve_keys.add(rm.norm_key(rm.validate_rel(x)))
            except (rm.ManifestPathError, TypeError):
                continue          # 非法项由 _config_section 抛错，这里不重复报
        for item in _policy.get("ensure") or []:
            if not isinstance(item, dict) or not item.get("path"):
                continue          # 同上，交给 _config_section 报
            try:
                preserve_keys.add(rm.norm_key(rm.validate_rel(item["path"])))
            except (rm.ManifestPathError, TypeError):
                continue

    pending_write = {}          # key -> action（供 disabled 段改写）
    baseline, delta_seg = [], []
    up_to_date = 0
    bytes_to_write = 0
    edits_preserved = []        # 被保留的玩家改动（配置类）
    managed_count = 0           # 受管比对范围（清单条目 − 运行时产物）
    reset_runtime = []          # T14 restore：被重置的运行时产物（报告里单列）
    reset_configs = []          # T14 restore：被重置的玩家配置（报告里单列）
    is_restore = (mode == "restore")

    for key, f in files.items():
        # ★ 运行时产物（日志 / Unity `*.meta` HTTP 缓存元数据）不参与比对。
        #   它们在清单里（首次安装要有初值），但**运行时必然被重写**：
        #   玩家每跑一次游戏日志就变；Unity 在远端 ETag 变化时自动重写
        #   `.meta`（2026-12-12 真机实测 15/46 被重写、840 个主体文件原样）。
        #   不跳过的话两条死路：磁盘扫描不含它们（is_excluded）→ 判「缺失」
        #   → 重写全部；或者判「内容不符」→ 每次对齐都打架。
        #   注意**不计入 up_to_date**：这 46 条本来就不是「已就位」，是「不归对齐管」。
        if rm.is_runtime_output(f["path"]):
            # 日志即使在 restore 下也不恢复：那不是"被改坏的原件"，
            # 是每次运行必然产生的输出，恢复它没有意义还白算几千个 hash
            if not is_restore or rm.is_runtime_log(f["path"]):
                continue
            # T14 restore：恢复原状 = 运行时产物也回清单值。**只比内容**，
            # 一致的跳过（不值得为 840 个原样 `.meta` 全量重写）；
            # 不一致的记成 write，报告里单列「运行时产物已重置」。
            managed_count += 1
            d = disk_files.get(key)
            if d is not None and (not with_hash or not f["sha256"]
                                  or d.get("sha256") == f["sha256"]):
                up_to_date += 1
                continue
            action = _action("write", f["path"], reason=(
                "运行时产物被游戏/插件改过，重置为发布时的值" if d is not None
                else "缺失（恢复原状）"), size=f["size"], sha256=f["sha256"],
                have=(None if d is None else
                      {"size": d["size"], "sha256": d.get("sha256")}),
                bucket=SEG_BASELINE)
            baseline.append(action)
            pending_write[key] = action
            bytes_to_write += f["size"]
            reset_runtime.append(f["path"])
            continue
        managed_count += 1
        d = disk_files.get(key)
        reason = None
        if is_restore and key in preserve_keys:
            # T14 restore：玩家配置也要回清单默认值。内容一致 → 跳过
            # 但仍要在报告里记一笔「已重置为发布值」——规格里明确要求
            # 这类文件即使一致也要能查到（内容一致的静默跳过不算数）。
            if d is None:
                reason = "缺失（恢复原状）"
            elif (with_hash and f["sha256"] and d["sha256"]
                  and d["sha256"] != f["sha256"]):
                reason = "内容不符（你改过，恢复为发布时的版本）"
            else:
                up_to_date += 1
                reset_configs.append(f["path"])
                continue
        elif key in preserve_keys and d is not None:
            # 玩家自己的配置：内容与清单不同正是常态，不是「需要对齐」
            up_to_date += 1
            if (with_hash and f["sha256"] and d["sha256"]
                    and d["sha256"] != f["sha256"]):
                edits_preserved.append(f["path"])
            continue
        if d is None:
            reason = "缺失"
        elif reason is None and d["size"] != f["size"]:
            reason = "大小不符（磁盘 %d，应为 %d）" % (d["size"], f["size"])
        elif reason is None and with_hash and f["sha256"] and d["sha256"] \
                and d["sha256"] != f["sha256"]:
            reason = "内容不符（大小相同，内容被改过）"
        if reason is None:
            up_to_date += 1
            continue
        action = _action("write", f["path"], reason=reason, size=f["size"],
                         sha256=f["sha256"],
                         have=(None if d is None else
                               {"size": d["size"], "sha256": d["sha256"]}),
                         bucket=(SEG_DELTA if key in delta_keys else SEG_BASELINE))
        bytes_to_write += f["size"]
        pending_write[key] = action
        (delta_seg if key in delta_keys else baseline).append(action)

    # ---- 禁用表强制（最后一段，幂等）----
    disabled_seg = []
    avoided = 0
    for spec in _disabled_specs(doc):
        pkey, dkey = rm.norm_key(spec["path"]), rm.norm_key(spec["dll"])
        have_p, have_d = disk_files.get(pkey), disk_files.get(dkey)
        want = files.get(pkey)

        if have_p is not None and have_d is None:
            continue                        # 已是禁用态：零动作（幂等）
        if have_d is None and have_p is None:
            # 两份都没有：`path` 属于 files，基线段已经会写它；这里只提示
            warnings.append({
                "code": "disabled-missing", "audience": "author",
                "path": spec["path"],
                "message": "该插件应有的禁用态文件与 .dll 都不在磁盘上；"
                           "基线段会补回禁用态文件，不需要额外动作",
            })
            continue
        if have_d is not None and have_p is None and want is not None \
                and have_d["size"] == want["size"] \
                and (not with_hash or not want["sha256"]
                     or have_d["sha256"] == want["sha256"]):
            # `.dll` 的内容与「禁用态应有内容」逐字节一致 → **改名即可**，
            # 不必再从包里下一份同样的字节（4 个插件各几 MB，省下来也省一次失败机会）
            action = pending_write.pop(pkey, None)
            if action is not None:
                (delta_seg if pkey in delta_keys else baseline).remove(action)
                bytes_to_write -= action["size"]
                avoided += action["size"]
            disabled_seg.append(_action(
                "rename", spec["path"], target=spec["dll"],
                reason="把启用态 .dll 改名为禁用态文件（内容与清单一致，无需重下）"))
            continue

        # 剩下的两种情况都涉及「磁盘上的 .dll 必须消失」：
        # ① 只有 .dll（内容与清单不一致）→ 基线会写入正确的 path，.dll 另需隔离
        # ② 两份都在（bothPresent）→ .dll 会让插件生效，必须隔离
        disabled_seg.append(_action(
            "quarantine", spec["dll"],
            reason=("两份都在：加载器会用 .dll，插件实际是启用的"
                    if have_p is not None else
                    "启用态 .dll 存在但内容与清单不符，先隔离再用清单里的正确文件"),
            keep=spec["path"]))
        if have_p is None and pkey not in pending_write and want is not None:
            # 兜底：清单里若没这条 path（不该发生），至少别让它悄悄少一个文件
            warnings.append({
                "code": "disabled-write-missing", "audience": "author",
                "path": spec["path"],
                "message": "清单 files 里没有该禁用态文件，无法自动补齐",
            })

    # ---- 删除候选：声明组 ----
    declared = []
    for spec in _deleted_specs(doc):
        key = rm.norm_key(spec["path"])
        d = disk_files.get(key)
        if d is None:
            continue                        # 已经不在，不需要候选
        declared.append({
            "path": d["path"], "kind": "file", "group": GROUP_DECLARED,
            "bytes": d["size"], "files": 1,
            "reason": spec["reason"] or "发布方声明该文件在改版中不存在",
        })
    declared.sort(key=lambda x: x["path"].casefold())

    # ---- 删除候选：疑似多余（残留 + 清单外）----
    residue = _residue_candidates((disk.get("residue") or {}).values())

    known = set(files)
    for spec in _disabled_specs(doc):
        known.add(rm.norm_key(spec["path"]))
        known.add(rm.norm_key(spec["dll"]))
    for spec in _deleted_specs(doc):
        known.add(rm.norm_key(spec["path"]))

    extra = []
    for key, d in disk_files.items():
        if key in known:
            continue
        # ★ 2026-12-13：全局配置目录里的非 toml 是插件运行期状态
        #   （imgui.ini / cheatsettings.json / *.learned.txt / d2rl-auto-organize.json…）。
        #   它们不进清单是对的，但**不能进「可选清理」** —— 删了等于重置玩家的
        #   窗口布局、作弊开关、已学词条（实测截图里就出现了，还带「彻底删」）。
        if rm.is_global_config_non_toml(d["path"]):
            continue
        extra.append({
            "path": d["path"], "kind": "file", "group": GROUP_EXTRA,
            "bytes": d["size"], "files": 1,
            "reason": "在受管目录内但不在清单里（可能是你自装的插件或旧版残留）",
        })
    extra.sort(key=lambda x: x["path"].casefold())

    candidates = declared + residue + extra

    # ---- 保留记忆：命中的不再出现在候选里 ----
    ignored = _ignored_keys(ignore, manifest_sha)
    kept, dropped = [], 0
    for c in candidates:
        if rm.norm_key(c["path"]) in ignored:
            dropped += 1
            continue
        c = dict(c)
        c["defaultSelected"] = GROUP_META[c["group"]]["defaultSelected"]
        kept.append(c)

    groups = _summarize_groups(kept)

    # ---- 配置 ----
    # 传 `files` 的 key 集合：与 files 重叠的 ifMissing 条目降级为 keep（见 _config_section）
    config = _config_section(doc, disk_files, game_dir, set(files))
    # 被「存在即保留」放过的玩家改动：界面要能说清「这些我没动」，
    # 否则玩家改完配置再对齐，看到「配置 116 项全部已就位」会以为是覆盖了旧值
    config["preservedEdits"] = sorted(edits_preserved, key=str.casefold)
    if is_restore:
        # T14：restore 下配置段不再降级 —— 「恢复原状」要把玩家改过的
        # ensure 键也校准回发布值。ifMissing 与 files 100% 重叠、已由
        # 上面的文件循环按「内容一致跳过 / 不符重写」处理完（reset_configs
        # 里记的是"原本就一致"的），这里把 ensure 的 op 改写成语义正确的值。
        for item in config.get("ensure") or []:
            item["restore"] = True
            if item.get("op") == "ok":
                item["reason"] = "与发布值一致（已重置校验，无需改动）"
            else:
                item["reason"] = "你改过这个设置，恢复为发布时的值"
        if reset_configs:
            config["resetToDefault"] = sorted(reset_configs, key=str.casefold)

    # ---- 警告 ----
    errors = list(disk.get("errors") or [])
    for rel, why in errors[:MAX_REPORTED_ERRORS]:
        warnings.append({"code": "scan", "audience": "player",
                         "path": rel, "message": why})
    if len(errors) > MAX_REPORTED_ERRORS:
        warnings.append({
            "code": "scan-truncated", "audience": "player",
            "message": "另有 %d 个文件扫描失败未列出" % (len(errors) - MAX_REPORTED_ERRORS),
        })
    if disk.get("residueTruncated"):
        warnings.append({
            "code": "residue-truncated", "audience": "player",
            "message": "残留文件超过 %d 个，候选只列出前 %d 个；建议先整理目录"
                       % (MAX_RESIDUE_CANDIDATES, MAX_RESIDUE_CANDIDATES),
        })
    for spec in _disabled_specs(doc):
        if spec["bothPresent"]:
            warnings.append({
                "code": "both-present", "audience": "player",
                "path": spec["dll"],
                "message": "同一插件的启用态与禁用态文件同时存在，插件实际是启用的",
            })
    # 清单把同一个配置既列进 files 又列进 configPolicy.ifMissing：按 files 处理。
    # 这不是「提示一下」的小事 —— 不听这条就会在全新机装到一半 FileNotFoundError
    # （2026-12-12 实测：116 条 100% 重叠）。所以放进警告，让发布方看得见。
    _overlap_n = 0
    for _p in (doc.get("configPolicy") or {}).get("ifMissing") or []:
        try:
            if rm.norm_key(rm.validate_rel(_p)) in files:
                _overlap_n += 1
        except Exception:                  # noqa: BLE001  非法路径另有校验报错
            continue
    if _overlap_n:
        warnings.append({
            "code": "config-also-in-files",
            # ★ 2026-12-12（玩家截图反馈）：这条只对**发布方**有意义 ——
            #   它讲的是"清单怎么写才不自伤"（全新机装不上），与玩家这台机器
            #   的现状无关。以前直接摊在「提醒」区，玩家看到一堆 FileNotFoundError
            #   之类的技术话，既看不懂也不知道要不要处理。
            "audience": "author",
            "message": "清单里有 %d 个配置同时出现在 files 与 configPolicy.ifMissing 中"
                       "（这是清单的正常形态：配置必须有文件条目，包里才收得到源）。"
                       "计划按 files 处理、不再单独补写，否则全新安装会把同一个文件写"
                       "两遍：基线段用 os.replace 把解包源文件搬走后，配置段再去取就会"
                       "FileNotFoundError。" % _overlap_n,
        })
    if mode == "size":
        warnings.append({
            "code": "size-only",
            # 同样是发布方诊断口径：玩家在「快速结果」提示里已经看到更好的说法
            "audience": "author",
            "message": "本次只比大小、没算哈希：大小相同但内容被改过的文件会被判为「已就位」",
        })

    write_actions = baseline + delta_seg
    # `clean` 只看「必须做的事」：写文件、禁用强制、配置校准。
    # 删除候选**不算**必须——它们默认全不勾，玩家全保留也是合法终态；
    # 若把候选算进去，一台完全对齐的机器会永远显示「需要对齐」。
    clean = (not write_actions and not disabled_seg
             and not [x for x in config["ifMissing"] if x["op"] == "write"]
             and not [x for x in config["ensure"] if x["op"] == "set"])

    return {
        "planFormatVersion": PLAN_FORMAT,
        "generatedUtc": rm._utc_now(),
        "mode": mode,
        "gameDir": game_dir,
        "manifest": {
            "file": os.path.basename(manifest_file) if manifest_file else "",
            "sha256": manifest_sha,
            "patchVersion": doc.get("patchVersion") or "",
            "esrVersion": doc.get("esrVersion") or "",
            "createdUtc": doc.get("createdUtc") or "",
            "entries": len(files),
        },
        "mod": {"name": (doc.get("mod") or {}).get("name") or "",
                "root": (doc.get("mod") or {}).get("root") or ""},
        "segments": {
            SEG_BASELINE: sorted(baseline, key=lambda x: x["path"].casefold()),
            SEG_DELTA: sorted(delta_seg, key=lambda x: x["path"].casefold()),
            SEG_DISABLED: sorted(disabled_seg, key=lambda x: x["path"].casefold()),
        },
        "counts": {
            "files": managed_count,
            "filesInManifest": len(files),
            "runtimeOutputs": len(files) - managed_count,
            "upToDate": up_to_date,
            "baseline": len(baseline),
            "delta": len(delta_seg),
            "write": len(write_actions),
            "disabled": len(disabled_seg),
            "bytesToWrite": bytes_to_write,
            "avoidedDownloadBytes": avoided,
            "editsPreserved": len(edits_preserved),
            "candidates": len(kept),
            "declared": len([c for c in kept if c["group"] == GROUP_DECLARED]),
            "residue": len([c for c in kept if c["group"] == GROUP_RESIDUE]),
            "extra": len([c for c in kept if c["group"] == GROUP_EXTRA]),
            "ignoredByMemory": dropped,
            "candidateBytes": sum(c.get("bytes") or 0 for c in kept),
            "scanned": int(disk.get("scanned") or 0),
            # T14 restore 专报：让玩家在报告里能查到「哪些被重置了」——
            # 内容一致的静默跳过不算数（规格明确要求）
            "runtimeReset": len(reset_runtime),
            "configsReset": len(reset_configs),
        },
        "config": config,
        "deleteCandidates": kept,
        "deleteGroups": groups,
        "warnings": warnings,
        "clean": clean,
        # T14：restore 计划给前端三样东西——
        # isRestore（界面换文案/换确认流程）、resetRuntime / resetConfigs
        # （逐条路径，报告页直接可查）。
        "isRestore": is_restore,
        "resetRuntime": sorted(reset_runtime, key=str.casefold),
        "resetConfigs": sorted(reset_configs, key=str.casefold),
    }


def _summarize_groups(candidates):
    """按组汇总（前端折叠面板直接用这个，不必自己数）。"""
    out = []
    for name in (GROUP_DECLARED, GROUP_RESIDUE, GROUP_EXTRA):
        items = [c for c in candidates if c["group"] == name]
        meta = GROUP_META[name]
        out.append({
            "key": name,
            "label": meta["label"],
            "hint": meta["hint"],
            "defaultSelected": meta["defaultSelected"],
            "count": len(items),
            "bytes": sum(c.get("bytes") or 0 for c in items),
        })
    return out


# --------------------------------------------------------------------------
# 保留记忆（state/remoteignore.json）
# --------------------------------------------------------------------------
def ignore_path(data_dir=None):
    base = os.path.abspath(data_dir or app_paths.data_dir())
    return os.path.join(base, STATE_SUBDIR, IGNORE_NAME)


def load_ignore(path=None):
    """读保留记忆。文件不存在 / 坏 JSON 一律返回空记忆（不抛错）。

    这条是刻意「失败即空」：记忆只影响候选展示，读不出来最多让玩家多看几条，
    而抛错会让整个对齐计划打不开 —— 用「打不开」来保护「少看几条」不划算。
    """
    path = path or ignore_path()
    try:
        with open(path, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return {"formatVersion": 1, "entries": {}}
    if not isinstance(doc, dict) or not isinstance(doc.get("entries"), dict):
        return {"formatVersion": 1, "entries": {}}
    return doc


def _ignored_keys(ignore, manifest_sha):
    """当前清单下**生效**的保留项。

    绑定清单指纹：清单换了，旧决定不再套用 —— 文件与新清单的关系可能已经变了。
    """
    keys = set()
    if not isinstance(ignore, dict) or not manifest_sha:
        return keys
    entries = ignore.get("entries") or {}
    if not isinstance(entries, dict):
        return keys
    for key, item in entries.items():
        if not isinstance(item, dict):
            continue
        if str(item.get("manifestSha256") or "") != manifest_sha:
            continue
        if item.get("decision") not in (None, "keep"):
            continue
        keys.add(str(key))
    return keys


def remember_keep(paths, *, manifest_sha, data_dir=None, store_path=None,
                  why="keep"):
    """把一批路径记为「保留」。返回写后的记忆文档。

    `paths` 是候选里的相对路径（或绝对路径，会按 game_dir 换算 —— 由调用方
    保证传的是相对路径；这里只做 validate 与归一）。
    """
    if not manifest_sha:
        raise PlanError("缺少清单指纹，无法记录保留决定")
    path = store_path or ignore_path(data_dir)
    doc = load_ignore(path)
    entries = doc.get("entries")
    if not isinstance(entries, dict):
        entries = {}
    at = rm._utc_now()
    for p in paths or []:
        rel = rm.validate_rel(p)
        entries[rm.norm_key(rel)] = {
            "path": rel,
            "decision": "keep",
            "manifestSha256": manifest_sha,
            "at": at,
            "why": why,
        }
    doc["formatVersion"] = 1
    doc["entries"] = entries
    doc["updatedUtc"] = at
    _write_json(path, doc)
    return doc


def clear_ignore(data_dir=None, store_path=None):
    """清空保留记忆（设置里「清除记住的保留项」）。返回 `{removed: n}`。"""
    path = store_path or ignore_path(data_dir)
    doc = load_ignore(path)
    n = len(doc.get("entries") or {})
    doc["entries"] = {}
    doc["updatedUtc"] = rm._utc_now()
    _write_json(path, doc)
    return {"removed": n, "path": path}


def forget(paths, *, data_dir=None, store_path=None):
    """撤销个别路径的保留记录（玩家勾回「要删」时用）。"""
    path = store_path or ignore_path(data_dir)
    doc = load_ignore(path)
    entries = doc.get("entries") if isinstance(doc.get("entries"), dict) else {}
    n = 0
    for p in paths or []:
        key = rm.norm_key(rm.validate_rel(p))
        if key in entries:
            entries.pop(key, None)
            n += 1
    doc["entries"] = entries
    doc["updatedUtc"] = rm._utc_now()
    _write_json(path, doc)
    return {"removed": n}


def _write_json(path, doc):
    """原子写（临时文件 + replace）：读到半份 JSON 等于把记忆丢了。"""
    path = os.path.abspath(path)
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    text = json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=".remoteignore-", suffix=".tmp",
                               dir=parent or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return path

