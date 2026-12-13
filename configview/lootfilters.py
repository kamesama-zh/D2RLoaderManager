# -*- coding: utf-8 -*-
"""掉落过滤器（ESR「选择过滤器」页）的读取与选择持久化（2026-12-10）。

移植自 ESR 启动器（`ESRLauncher.exe` / `ESR.Core.dll`，已反编译），
行为**逐条对齐**，不重新发明语义。

## 这个功能到底做什么

它**不解析过滤规则**。规则由游戏侧插件
`d2rl-celestialrayone-loot-filter.dll` 执行；本模块只做三件事：

1. 扫描三个来源的过滤器文件，读它们的**只读元数据**；
2. 把「当前用哪个过滤器 / 用第几档 / 要不要音效」写进一个状态文件；
3. 让游戏侧插件能实时读到那个状态文件。

## 三源合并与 Id 前缀（★ 不能改）

| 来源 | 目录 | Id 前缀 | 徽章 |
|---|---|---|---|
| 随 mod 发布 | `<游戏目录>\\Mods\\<mod>\\LootFilters\\` | `shipped:` | ESR |
| 远程仓库（LIVE） | `<用户目录>\\<仓库文件夹>\\` | `repo:<文件夹>/` | LIVE |
| 玩家自建 | `<用户目录>\\` | `user:` | YOURS |

Id 前缀必须逐字沿用：`selection.json` 里的 `levels` 是**按 Id 索引**的，
前缀一变就与 ESR 启动器互相覆盖（两边各写各的，玩家在两边切换后选择丢失）。

## 状态文件：`selection.json`

路径：`<Saved Games>\\Diablo II Resurrected\\mods\\<savepath>\\LootFilters\\selection.json`

格式与 ESR **1:1 照抄，不增不减**：

```json
{
  "formatVersion": 1,
  "activeFilter": "user:sully.json",
  "levels": {"user:sully.json": 2},
  "playSounds": true,
  "chatNotifications": true
}
```

写入是**原子写**（先写 `.tmp` 再替换），UTF-8 无 BOM、缩进 1、末尾补 `\\n`
（与 `LootFilterSelection.Save` 一致）。

读取**全字段容错**：文件不存在 → 默认值；解析失败 → 默认值；
单字段类型不对 → 只跳过该字段。**永远不会让整页崩掉**。

## ⚠️ 写盘不套 `_running_guard`

游戏侧插件的设计就是「游戏运行中改 `selection.json` **立即生效**」
（插件 TOML 注释原文）。我们的写盘守卫会在游戏运行时返回 403，
套上去就等于「看着改成功、游戏里毫无变化」。

## ⚠️ 路径必须按 `modinfo.savepath` 推导

ESR 原版把 mod 名写死成 `Eastern_Sun_Resurrected`。我们**不写死**：
读 `<Mods>\\<mod>\\<任意>.mpq\\modinfo.json` 的 `savepath` 字段
（`configview/env_probe.py:mod_save_path` 已有这套推导，直接复用），
这样装了 4 个 ESR 版本、或换别的带过滤器的 mod 都能对得上。

`modwall` 的叠加层只认 `data` / `*.mpq\\data` 两个 data 根，
`LootFilters` 在 mod 根目录下 —— **从 mod 叠加不会污染它**。
"""
import json
import os
import re
import shutil

#: 过滤器目录名（ESR 的 `LootFilterLibrary.FolderName`）
FOLDER_NAME = "LootFilters"

#: 状态文件名
SELECTION_FILE = "selection.json"

#: 仓库清单文件名（随 mod 发布，声明 LIVE 来源）
SOURCES_FILE = "sources.json"

#: 仓库同步状态文件名（一个目录里有它 = 这是个 LIVE 仓库目录）
REPO_STATE_FILE = ".esr-repo.json"

#: Id 前缀（★ 与 ESR 逐字一致，改了会与 ESR 启动器互相覆盖）
ID_SHIPPED = "shipped:"
ID_USER = "user:"
ID_REPO = "repo:"

#: 这些文件名不是过滤器，扫描时要跳过
RESERVED_NAMES = (SELECTION_FILE, SOURCES_FILE, REPO_STATE_FILE)

#: `sources.json` 的 GitHub 地址白名单（照抄 `LootFilterRepos.GitHubUrl`）
_GITHUB_URL_RE = re.compile(
    r"^https://github\.com/([A-Za-z0-9][A-Za-z0-9-]{0,38})/([A-Za-z0-9._-]{1,100})/?$",
    re.IGNORECASE)

#: Saved Games 根目录的**改写环境变量名**（测试沙盒专用）。
#:
#: 为什么需要它：玩家目录在 `%USERPROFILE%\Saved Games\...` 下，**在沙盒之外**。
#: E2E 若不指走，就会在玩家真实存档目录里建 `LootFilters\` 与 `selection.json`。
#: 生产环境永远不设这个变量，行为与原来一字不差。
SAVED_GAMES_ROOT_ENV = "D2RL_SAVED_GAMES_ROOT"

#: Windows 保留设备名（`sources.json` 的 folder 名校验用）
_DEVICE_NAMES = frozenset([
    "CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "COM5", "COM6",
    "COM7", "COM8", "COM9", "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6",
    "LPT7", "LPT8", "LPT9",
])


# ---------------------------------------------------------------------------
# 路径解析
# ---------------------------------------------------------------------------
def shipped_folder(game_dir, mod_name):
    """随 mod 发布的过滤器目录：``<游戏目录>\\Mods\\<mod>\\LootFilters``。

    没有游戏目录或没定 mod 名时返回 ""。
    """
    if not game_dir or not mod_name:
        return ""
    return os.path.join(game_dir, "Mods", mod_name, FOLDER_NAME)


def _saved_games_root():
    """Saved Games 根目录（可被 `D2RL_SAVED_GAMES_ROOT` 改写）。

    生产环境永远是 `%USERPROFILE%\\Saved Games\\Diablo II Resurrected`；
    改写口只给单测 / E2E 用（沙盒里把「玩家过滤器目录」指到临时目录）。
    """
    env = (os.environ.get(SAVED_GAMES_ROOT_ENV) or "").strip()
    if env:
        return os.path.normpath(env)
    return os.path.join(os.path.expanduser("~"), "Saved Games",
                        "Diablo II Resurrected")


def _retarget_saved_games(path):
    """把按真实 home 算出来的 Saved Games 路径改指到改写口。

    没设环境变量时**原样返回**（生产路径一字不变）。
    """
    if not path:
        return path
    root = _saved_games_root()
    real = os.path.join(os.path.expanduser("~"), "Saved Games",
                        "Diablo II Resurrected")
    try:
        if os.path.normcase(os.path.abspath(root)) == os.path.normcase(os.path.abspath(real)):
            return path
        rel = os.path.relpath(os.path.abspath(path), os.path.abspath(real))
    except (ValueError, OSError):
        return path
    if rel.startswith(".."):
        return path
    return os.path.normpath(os.path.join(root, rel))


def user_folder(game_dir, mod_name, save_path_fn=None):
    """玩家自己的过滤器目录（也是状态文件所在处）。

    ``save_path_fn(game_dir, mod_name)`` 是「mod 名 → Saved Games 存档目录」
    的推导函数。默认用 `configview.env_probe.mod_save_path` —— 它读
    `modinfo.json` 的 `savepath` 并做了越界防护。

    拿不到 `savepath`（mod 没有 modinfo.json）时**退回 mod 名本身**：
    D2R 的默认存档目录名就是 mod 名，这样至少还能用。
    """
    if not mod_name:
        return ""
    base = ""
    if save_path_fn is not None:
        try:
            base = save_path_fn(game_dir, mod_name) or ""
        except Exception:                        # noqa: BLE001  推导失败不该炸整页
            base = ""
    if base:
        base = _retarget_saved_games(base)
    if not base:
        base = os.path.join(_saved_games_root(), "mods", mod_name)
    return os.path.join(base, FOLDER_NAME)


def selection_path(user_dir):
    """状态文件绝对路径。"""
    if not user_dir:
        return ""
    return os.path.join(user_dir, SELECTION_FILE)


# ---------------------------------------------------------------------------
# 元数据读取
# ---------------------------------------------------------------------------
def _text(node):
    """只取字符串；其它类型一律视为「没有」。

    照抄 ESR 的 `Text()`：非字符串返回 null（不是空串），这样调用方
    能区分「没这个键」和「这个键是空串」。
    """
    if isinstance(node, str):
        return node
    return None


def _level_name(node):
    """档位名：字符串直接用；对象则取 `enUS`，否则取第一个字符串值。

    照抄 ESR 的 `LevelName()`。
    """
    if node is None:
        return None
    if isinstance(node, str):
        return node
    if isinstance(node, dict):
        v = _text(node.get("enUS"))
        if v is not None:
            return v
        for k in node:
            v = _text(node.get(k))
            if v is not None:
                return v
    return None


def parse_filter_json(text):
    """解析过滤器文件 → (元数据 dict | None, 错误信息 str)。

    规则（照抄 ESR 的 `ParseJson`）：
      - 必须是**一个** `{...}` 对象；数组、标量都算错；
      - 文件末尾不许有多余文本（ESR 报 "Unexpected text after the end of the filter."）；
      - 注释按 JSONC 处理（`//` 与 `/* */`）——ESR 的 `JsonTextReader`
        默认 `CommentHandling.Ignore`，而实测 `sources.json` 就带 `//` 注释。

    返回 (None, "") 表示解析成功但没有元数据字段；
    返回 (None, 错误信息) 表示文件有问题。
    """
    try:
        data = json.loads(_strip_jsonc(text))
    except ValueError as e:
        return None, str(e)
    if not isinstance(data, dict):
        return None, "the file is not one { ... } object"
    meta = {
        "title": _text(data.get("title")),
        "author": _text(data.get("author")) or "",
        "version": _text(data.get("version")) or "",
        "description": _text(data.get("description")) or "",
        "levels": [],
        "default_level": 0,
    }
    raw_levels = data.get("filterLevels")
    if isinstance(raw_levels, list):
        seen = set()
        for item in raw_levels:
            if not isinstance(item, dict):
                continue
            lid = item.get("id")
            # 只认整数（bool 是 int 的子类，要排除掉）
            if not isinstance(lid, int) or isinstance(lid, bool):
                continue
            if lid in seen:
                continue
            seen.add(lid)
            name = _level_name(item.get("name"))
            meta["levels"].append({"id": lid, "name": name or ("Level %d" % lid)})
    dl = data.get("defaultLevel")
    if (isinstance(dl, int) and not isinstance(dl, bool)
            and any(l["id"] == dl for l in meta["levels"])):
        meta["default_level"] = dl
    elif meta["levels"]:
        meta["default_level"] = meta["levels"][0]["id"]
    return meta, ""


def _strip_jsonc(text):
    """去掉 JSONC 注释（字符串里的 `//` 不动）。"""
    out = []
    i = 0
    n = len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] not in "\r\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def read_filter(path, shipped=False, repo_folder=""):
    """读一个过滤器文件 → 元数据 dict（照抄 ESR 的 `LootFilterInfo`）。

    字段：
      ``id`` / ``file_name`` / ``full_path`` / ``kind`` / ``repo_folder`` /
      ``title`` / ``author`` / ``version`` / ``description`` /
      ``levels`` / ``default_level`` / ``load_error``
    """
    file_name = os.path.basename(path)
    if repo_folder:
        fid = ID_REPO + repo_folder + "/" + file_name
        kind = "repo"
    elif shipped:
        fid = ID_SHIPPED + file_name
        kind = "shipped"
    else:
        fid = ID_USER + file_name
        kind = "user"
    info = {
        "id": fid,
        "file_name": file_name,
        "full_path": path,
        "kind": kind,
        "repo_folder": repo_folder or "",
        "title": os.path.splitext(file_name)[0],
        "author": "",
        "version": "",
        "description": "",
        "levels": [],
        "default_level": 0,
        "load_error": "",
    }
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            text = f.read()
    except OSError as e:
        info["load_error"] = str(e)
        return info
    meta, err = parse_filter_json(text)
    if err:
        info["load_error"] = err
        return info
    if meta.get("title"):
        info["title"] = meta["title"]
    info["author"] = meta["author"]
    info["version"] = meta["version"]
    info["description"] = meta["description"]
    info["levels"] = meta["levels"]
    info["default_level"] = meta["default_level"]
    return info


# ---------------------------------------------------------------------------
# 扫描
# ---------------------------------------------------------------------------
def _scan_folder(folder, shipped=False, repo_folder=""):
    """扫一个目录里的 `*.json`（跳过保留名），按标题排序。"""
    out = []
    if not folder or not os.path.isdir(folder):
        return out
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    for name in names:
        if not name.lower().endswith(".json"):
            continue
        if name.lower() in RESERVED_NAMES:
            continue
        p = os.path.join(folder, name)
        if not os.path.isfile(p):
            continue
        out.append(read_filter(p, shipped=shipped, repo_folder=repo_folder))
    out.sort(key=lambda x: (x["title"] or "").lower())
    return out


def _file_sha(path):
    """文件内容 sha256；读不了返回空串（调用方据此跳过去重，不当作相等）。"""
    import hashlib
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""):
                h.update(b)
    except OSError:
        return ""
    return h.hexdigest()


def scan(game_dir, mod_name, user_dir=""):
    """三源合并 → 过滤器列表（照抄 ESR 的 `Scan` 顺序）。

    顺序：**随 mod 发布 → LIVE 仓库 → 玩家自建**。

    ★ 2026-12-13 去重：随包发布的那份与 LIVE 仓库里的同名同内容文件
      会各出现一行（截图实测：两条一模一样的「Sully 东日…」，一条 ESR、
      一条 LIVE）。这不是两个过滤器，而是同一份内容的两个来源。
      规则：**内容完全相同（sha256 相等）时，把「随包」那行藏掉，保留 LIVE**
      —— LIVE 会跟着仓库更新，是更"活"的那一份；玩家离线/没同步过时
      LIVE 不存在，随包那份照常出现，不会变成空列表。
      只做 shipped↔repo 之间：玩家自己复制的（kind=user）不动，
      那是他自己的过滤器，藏掉会让人以为丢了东西。
    """
    if not user_dir:
        user_dir = user_folder(game_dir, mod_name)
    shipped = _scan_folder(shipped_folder(game_dir, mod_name), shipped=True)
    repos = _scan_repos(user_dir)
    users = _scan_folder(user_dir, shipped=False)

    repo_shas = set()
    for info in repos:
        digest = _file_sha(info.get("full_path") or "")
        if digest:
            repo_shas.add(digest)
    if repo_shas:
        kept = []
        for info in shipped:
            digest = _file_sha(info.get("full_path") or "")
            if digest and digest in repo_shas:
                continue        # 与 LIVE 同内容：让 LIVE 那行代表它
            kept.append(info)
        shipped = kept

    return shipped + repos + users


def _scan_repos(user_dir):
    """扫 LIVE 仓库目录：子目录里有 `.esr-repo.json` 才算仓库。

    照抄 ESR 的 `ScanRepositories`：按文件夹名排序，仓库内按标题排序。
    """
    out = []
    if not user_dir or not os.path.isdir(user_dir):
        return out
    try:
        names = sorted(os.listdir(user_dir))
    except OSError:
        return out
    for name in names:
        d = os.path.join(user_dir, name)
        if not os.path.isdir(d):
            continue
        if not os.path.isfile(os.path.join(d, REPO_STATE_FILE)):
            continue
        out.extend(_scan_folder(d, shipped=False, repo_folder=name))
    return out


# ---------------------------------------------------------------------------
# 状态文件（selection.json）
# ---------------------------------------------------------------------------
def default_selection():
    """默认状态（照抄 `LootFilterSelection` 的字段默认值）。"""
    return {
        "formatVersion": 1,
        "activeFilter": "",
        "levels": {},
        "playSounds": True,
        "chatNotifications": True,
    }


def load_selection(path):
    """读状态文件 → dict。**全字段容错**，任何异常都不外泄。

    照抄 ESR 的 `LootFilterSelection.Load`：文件不存在 / 解析失败 /
    顶层不是对象 → 返回默认值；单字段类型不对 → 只跳过该字段。
    """
    sel = default_selection()
    if not path or not os.path.isfile(path):
        return sel
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            text = f.read()
    except OSError:
        return sel
    try:
        data = json.loads(_strip_jsonc(text))
    except ValueError:
        return sel
    if not isinstance(data, dict):
        return sel
    v = _text(data.get("activeFilter"))
    if v is not None:
        sel["activeFilter"] = v
    levels = data.get("levels")
    if isinstance(levels, dict):
        for k, lv in levels.items():
            if isinstance(lv, int) and not isinstance(lv, bool):
                sel["levels"][str(k)] = lv
    if isinstance(data.get("playSounds"), bool):
        sel["playSounds"] = data["playSounds"]
    if isinstance(data.get("chatNotifications"), bool):
        sel["chatNotifications"] = data["chatNotifications"]
    return sel


def save_selection(path, sel):
    """原子写状态文件（照抄 ESR 的 `Save`：`.tmp` → 替换）。

    键序固定为 `formatVersion / activeFilter / levels / playSounds /
    chatNotifications`（ESR 的 `JObject` 构造顺序），`levels` 的键按
    **序数序**排序（ESR 用 `StringComparer.Ordinal`）。

    缩进 1、末尾补 `\\n`、UTF-8 无 BOM —— 与 ESR 写出来的字节形态一致。
    """
    if not path:
        raise ValueError("状态文件路径为空")
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    out = {
        "formatVersion": 1,
        "activeFilter": sel.get("activeFilter") or "",
        "levels": {},
        "playSounds": bool(sel.get("playSounds", True)),
        "chatNotifications": bool(sel.get("chatNotifications", True)),
    }
    levels = sel.get("levels") or {}
    for k in sorted(levels.keys()):
        out["levels"][str(k)] = int(levels[k])
    text = json.dumps(out, ensure_ascii=False, indent=1) + "\n"
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    # os.replace 在 Windows 上是原子的（MoveFileEx + REPLACE_EXISTING）
    os.replace(tmp, path)
    return out


def effective_level(sel, info):
    """某个过滤器当前该用第几档。

    照抄 ESR 的 `ShowFilterDetails` 逻辑：状态里记的档位不在这个
    过滤器的档位列表里 → 用它的 `defaultLevel`（再兜底第一档）。
    """
    levels = (info or {}).get("levels") or []
    if not levels:
        return 0
    want = (sel.get("levels") or {}).get((info or {}).get("id"))
    ids = [l["id"] for l in levels]
    if isinstance(want, int) and want in ids:
        return want
    dl = info.get("default_level")
    if isinstance(dl, int) and dl in ids:
        return dl
    return ids[0]


# ---------------------------------------------------------------------------
# 导入 / 复制 / 移除（照抄 ESR 的 `LootFilterLibrary`）
# ---------------------------------------------------------------------------
#: 声音资源的扩展名（照抄 ESR 的 `SoundExtensions`）
SOUND_EXTENSIONS = (".wav", ".mp3", ".flac")

#: 图标资源的扩展名（照抄 ESR 的 `CopyAssets` 里的 `.sprite`）
ICON_EXTENSIONS = (".sprite",)


def free_path(folder, base_name):
    """找一个**没被占用**的目标文件名（照抄 ESR 的 `FreePath`）。

    先试 ``<base>.json``；被占了（文件已存在，**或**是保留名）就依次试
    ``<base> (2).json``、``<base> (3).json``……

    ★ ESR 用的是**带空格的** ``" (2)"``（不是 ``"(2)"``）——照抄，
      否则和 ESR 启动器互相导入同一个文件时会得到两个名字。
    """
    path = os.path.join(folder, base_name + ".json")
    n = 2
    while os.path.exists(path) or os.path.basename(path).lower() in RESERVED_NAMES:
        path = os.path.join(folder, "%s (%d).json" % (base_name, n))
        n += 1
    return path


def _copy_files(from_dir, to_dir, wanted, recursive=True):
    """把 `from_dir` 下符合条件的文件复制到 `to_dir`（**保留子目录结构**）。

    照抄 ESR 的 `CopyFiles`：目标已存在就**跳过**（不覆盖），
    中间目录会自动建。

    `recursive=False` 时只看**顶层**（照抄 ESR 对 `icons/` 用
    `SearchOption.TopDirectoryOnly`）。
    """
    if not from_dir or not os.path.isdir(from_dir):
        return []
    copied = []
    if recursive:
        walk = [(from_dir, [], os.listdir(from_dir))]
        while walk:
            cur, rels, names = walk.pop(0)
            for name in names:
                src = os.path.join(cur, name)
                if os.path.isdir(src):
                    walk.append((src, rels + [name], os.listdir(src)))
                    continue
                _rel = os.path.join(*(rels + [name])) if rels else name
                if not wanted(src):
                    continue
                dst = os.path.join(to_dir, _rel)
                if os.path.exists(dst):
                    continue
                try:
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copy2(src, dst)
                    copied.append(dst)
                except OSError:
                    continue
        return copied
    try:
        names = os.listdir(from_dir)
    except OSError:
        return []
    for name in names:
        src = os.path.join(from_dir, name)
        if not os.path.isfile(src) or not wanted(src):
            continue
        dst = os.path.join(to_dir, name)
        if os.path.exists(dst):
            continue
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            copied.append(dst)
        except OSError:
            continue
    return copied


def copy_assets(from_folder, to_folder):
    """把过滤器旁边的**资源**（音效 / 图标）一并搬到玩家目录。

    照抄 ESR 的 `CopyAssets`：
      - `sounds/` 下的 `.wav` / `.mp3` / `.flac`（**递归**子目录）；
      - `icons/` 下的 `.sprite`（**只看顶层**）；
      - 目标已存在的文件**不覆盖**。

    为什么重要：过滤器的 json 里引用的是相对路径的声音文件，
    只搬 json 不搬资源 → 装了过滤器但游戏里没声音。
    """
    if not from_folder or not to_folder:
        return []
    out = []
    out += _copy_files(
        os.path.join(from_folder, "sounds"), os.path.join(to_folder, "sounds"),
        lambda p: os.path.splitext(p)[1].lower() in SOUND_EXTENSIONS,
        recursive=True)
    out += _copy_files(
        os.path.join(from_folder, "icons"), os.path.join(to_folder, "icons"),
        lambda p: os.path.splitext(p)[1].lower() in ICON_EXTENSIONS,
        recursive=False)
    return out


def import_filter(source_path, user_dir):
    """导入一个外部过滤器文件（照抄 ESR 的 `LootFilterLibrary.Import`）。

    步骤（**顺序与 ESR 一致**）：
      1. 先解析一遍 —— 坏 JSON 直接报错，不落任何文件；
      2. 目标名用 `free_path()` 找空闲名（重名自动加 `` (2)``）；
      3. 复制 json；
      4. 把源文件**旁边的** `sounds/` / `icons/` 资源一并搬过来；
      5. 读回新条目（`user:` 前缀）。

    返回 (info, "")；出错返回 (None, 错误信息)。
    """
    if not source_path or not os.path.isfile(source_path):
        return None, "找不到这个文件：%s" % source_path
    try:
        with open(source_path, "r", encoding="utf-8-sig") as f:
            text = f.read()
    except OSError as e:
        return None, "读不了这个文件：%s" % e
    _meta, err = parse_filter_json(text)
    if err:
        return None, "这个文件不是合法的过滤器：%s" % err
    if not user_dir:
        return None, "没有玩家过滤器目录（先确认游戏目录已配置）"
    try:
        os.makedirs(user_dir, exist_ok=True)
    except OSError as e:
        return None, "建不了玩家过滤器目录：%s" % e
    base = os.path.splitext(os.path.basename(source_path))[0]
    target = free_path(user_dir, base)
    try:
        shutil.copy2(source_path, target)
    except OSError as e:
        return None, "复制失败：%s" % e
    # 资源随迁（源文件所在目录旁边的 sounds/ 与 icons/）
    copy_assets(os.path.dirname(os.path.abspath(source_path)), user_dir)
    return read_filter(target, shipped=False), ""


def copy_to_user(info, user_dir):
    """把一份过滤器复制到玩家目录（照抄 ESR 的 `CopyToUser`）。

    ★ ESR 的命名规则：复制**自己已有的**过滤器时，名字后面加 ``" copy"``；
      复制 `shipped:` / `repo:` 的**不加**后缀（它们本来就有个好名字）。
      照抄这条，否则玩家会看到自己文件莫名其妙多出「 copy」。
    """
    if not info or not info.get("full_path"):
        return None, "没有可复制的过滤器"
    if not os.path.isfile(info["full_path"]):
        return None, "源文件已经不在了：%s" % info.get("file_name")
    if not user_dir:
        return None, "没有玩家过滤器目录（先确认游戏目录已配置）"
    try:
        os.makedirs(user_dir, exist_ok=True)
    except OSError as e:
        return None, "建不了玩家过滤器目录：%s" % e
    base = os.path.splitext(info.get("file_name") or "")[0]
    if info.get("kind") == "user":
        base = base + " copy"
    target = free_path(user_dir, base)
    try:
        shutil.copy2(info["full_path"], target)
    except OSError as e:
        return None, "复制失败：%s" % e
    copy_assets(os.path.dirname(os.path.abspath(info["full_path"])), user_dir)
    return read_filter(target, shipped=False), ""


def remove_filter(info):
    """删除一份过滤器（照抄 ESR 的 `LootFilterLibrary.Remove`）。

    ★ ESR 的硬约束：
      - `shipped:`（随 mod 发布的）**不能删** —— 删了下次启动 mod 又回来了；
      - `repo:`（LIVE 仓库的）**不能删** —— 它跟着仓库清单来去。

    ★ 只删 json 文件本身，**不删** `sounds/` / `icons/` 资源
      （资源可能是多份过滤器共用的，删了会连累别人）。

    返回 (True, "")；拒绝删除返回 (False, 原因)。
    """
    if not info or not info.get("full_path"):
        return False, "没有可删除的过滤器"
    if info.get("kind") == "shipped":
        return False, "随 mod 发布的过滤器不能删（删了下次启动模组还会带回来）"
    if info.get("kind") == "repo":
        return False, "远程仓库（LIVE）的过滤器不能删（它跟着仓库清单来去）"
    path = info["full_path"]
    if not os.path.isfile(path):
        return False, "文件已经不在了：%s" % (info.get("file_name") or path)
    try:
        os.remove(path)
    except OSError as e:
        return False, "删除失败：%s" % e
    return True, ""


# ---------------------------------------------------------------------------
# sources.json（仓库清单）
# ---------------------------------------------------------------------------
def _is_plain_name(name):
    """合法单层目录名（照抄 ESR 的 `IsPlainName`）。"""
    if not name or len(name) > 100:
        return False
    if name[0] in (".", " ") or name[-1] in (".", " "):
        return False
    if any(c in name for c in "\\/:*?\"<>|"):
        return False
    if any(ord(c) < 32 for c in name):
        return False
    return name.split(".")[0].strip().lower() not in _DEVICE_NAMES


def is_folder_name(name):
    """仓库目录名合法（不能是 `sounds` / `icons`）。"""
    return (_is_plain_name(name) and len(name) <= 64
            and name.lower() not in ("sounds", "icons"))


def load_sources(path):
    """读 `sources.json` → (仓库列表, 问题列表)。

    照抄 ESR 的 `LootFilterRepos.LoadSources`：
      - `formatVersion` 必须是 1，否则**整份不读**；
      - `repositories` 必须是数组；
      - 每项可以是字符串简写，或 `{url, branch?, folder?}`；
      - 未知键只警告不报错；
      - `folder` 默认取仓库名，重名后者丢弃并记问题。
    """
    problems = []
    if not path or not os.path.isfile(path):
        return [], problems
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            text = f.read()
    except OSError as e:
        problems.append("sources.json cannot be read: %s" % e)
        return [], problems
    try:
        data = json.loads(_strip_jsonc(text))
    except ValueError as e:
        problems.append("sources.json cannot be read: %s" % e)
        return [], problems
    if not isinstance(data, dict):
        problems.append("sources.json is not one { ... } object")
        return [], problems
    fv = data.get("formatVersion")
    if fv is not None and (not isinstance(fv, int) or isinstance(fv, bool) or fv != 1):
        problems.append("sources.json: formatVersion %s is not one this launcher reads" % fv)
        return [], problems
    for k in data:
        if k not in ("formatVersion", "repositories"):
            problems.append('sources.json: unknown key "%s" ignored' % k)
    repos_raw = data.get("repositories")
    if not isinstance(repos_raw, list):
        problems.append('sources.json has no "repositories": [ ... ] list')
        return [], problems
    out = []
    used = set()
    for i, entry in enumerate(repos_raw):
        where = "sources.json, repository %d" % (i + 1)
        if isinstance(entry, str):
            url = entry
            extra = {}
        elif isinstance(entry, dict):
            url = _text(entry.get("url"))
            extra = entry
        else:
            url = None
        if url is None:
            problems.append('%s: expected { "url": "https://github.com/<owner>/<repository>" }' % where)
            continue
        url = url.strip()
        m = _GITHUB_URL_RE.match(url)
        repo = m.group(2) if m else None
        if repo and repo.lower().endswith(".git"):
            repo = repo[:-4]
        if not repo or repo in (".", ".."):
            problems.append('%s: "%s" is not https://github.com/<owner>/<repository>' % (where, url))
            continue
        item = {"url": url, "owner": m.group(1), "repository": repo,
                "folder": repo, "branch": "", "path": ""}
        bad = False
        for k, v in extra.items():
            if k == "url":
                continue
            if k == "branch":
                sv = _text(v)
                if not sv:
                    problems.append('%s: "branch" must be the name of a branch' % where)
                    bad = True
                    continue
                item["branch"] = sv
            elif k == "folder":
                sv = _text(v)
                if sv is None:
                    problems.append('%s: "folder" must be a text' % where)
                    bad = True
                    continue
                item["folder"] = sv
            elif k == "path":
                # ★ 2026-12-13：仓库里的**子目录**。ESR 原版只认仓库根，
                #   但我们把 mod 与过滤器放在同一个仓库里（根目录是 mod 内容），
                #   没有这个字段就只能再开一个仓库。约定：
                #   `path` 指向「顶层是过滤器 json、下面有 icons/ sounds/」的那个目录。
                sv = _text(v)
                if sv is None:
                    problems.append('%s: "path" must be a text' % where)
                    bad = True
                    continue
                sv = sv.replace("\\", "/").strip().strip("/")
                if ".." in sv.split("/") or sv.startswith("/"):
                    problems.append('%s: "path" must be a plain sub-directory '
                                    '(no .., no leading /)' % where)
                    bad = True
                    continue
                item["path"] = sv
            else:
                problems.append('%s: unknown key "%s" ignored' % (where, k))
        if bad:
            continue
        if not is_folder_name(item["folder"]):
            problems.append('%s: "%s" cannot be its folder name '
                            '(no \\ / : * ? " < > |, no dot first, not sounds or icons); '
                            'give it a "folder"' % (where, item["folder"]))
            continue
        key = item["folder"].lower()
        if key in used:
            problems.append('%s: the folder "%s" is taken by an earlier repository; '
                            'give this one a "folder"' % (where, item["folder"]))
            continue
        used.add(key)
        out.append(item)
    return out, problems
