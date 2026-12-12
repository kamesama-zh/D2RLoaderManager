# -*- coding: utf-8 -*-
"""T9 过滤器仓库拉取：`sources.json` → GitHub 仓库 → 本地 LIVE 目录。

## 为什么不用 `github.com`

本机实测（2026-12-12）：

    https://api.github.com/...              → 200
    https://codeload.github.com/.../zip/... → 200
    https://github.com/...                  → 000（超时，连 302 都发不出）

和 T6 下载层完全同一个结论。所以本模块**只用 api + codeload**，
`github.com` 不出现在任何请求里（`_assert_no_github_dot_com()` 兜底断言）。

## 为什么用 codeload 整包 zip，而不是逐文件 Contents API

| 方案 | 请求数 | 评价 |
|---|---|---|
| Contents API 逐文件 | 每仓库 = 文件数 | 一个仓库几十个请求，易撞 60/小时限流 |
| **codeload 整包 zip** | **1 次** | 与仓库文件数无关；2.7 MB 的仓库 ≈2 秒 |
| git clone | 1 次 | 需要 git 依赖，打包态多一个外部程序 |

选 codeload：零依赖、单请求、天然拿到完整文件树。

## 仓库里只认三类内容（照抄 `sources.json` 自带的说明）

    <name>.json  顶层的过滤器（可以有多个）
    sounds/      .wav / .mp3 / .flac（允许子目录）
    icons/       .sprite 小地图图标

其余一律忽略 —— 仓库里常常有 README、截图、构建脚本，收进来只是噪音。
这条规则**与 ESR 一致**（`sources.json` 注释原文就是这么写的）。

## 三条不变式

1. **坏 JSON 不覆盖好的那份**（T9 验收原文）。新过滤器解析失败 → 整次更新
   放弃、保留上一版，并把原因报出来。绝不能出现「拉到一半的版本」。
2. **`.esr-repo.json` 记录来源**（commit sha + 拉取时间 + 文件夹名）。
   它是本地扫描认出「这是个 LIVE 仓库目录」的唯一依据（`_scan_repos` 已按
   此实现），也是判断"有没有更新"的基线。
3. **写入走临时目录 + 整体替换**。先解到 `<folder>.tmp-<rand>`，全部校验
   通过后才替换旧目录 —— 中途失败旧目录一个字节都没动。
"""
import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import urllib.error
import urllib.request
import zipfile

from . import lootfilters as lf

#: 可用通道（**不允许 github.com**）
API_BASE = "https://api.github.com"
CODELOAD_BASE = "https://codeload.github.com"

#: 只认这三类内容（与 sources.json 自带的说明逐字对应）
FILTER_EXT = ".json"
ASSET_DIRS = ("sounds", "icons")
AUDIO_EXTS = (".wav", ".mp3", ".flac")
ICON_EXTS = (".sprite",)

#: 单个仓库的 zip 上限。2.7 MB 的实测仓库远低于此；上限是为了挡住
#: 误配置成巨型仓库（比如整包游戏）时把磁盘写满。
MAX_ZIP_BYTES = 64 * 1024 * 1024

USER_AGENT = "D2RLoader-Manager/1.0 (+lootfilter-sync)"

_GITHUB_URL_RE = re.compile(
    r"^https?://(?:www\.)?github\.com/([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+?)(?:\.git)?/?$",
    re.IGNORECASE)


class RepoError(RuntimeError):
    """拉取失败（网络 / 格式 / 校验）。调用方据此保留上一版。"""


def _source_url(owner, repo):
    """拼「来源页」地址，**只写进 `.esr-repo.json` 供人看**，不参与请求。

    刻意收在一个函数里：全模块只有这一处会产出 `github.com` 字符串，
    审计时 grep 这个函数名就够了（测试用 AST 查"参与代码的字符串里有没有
    裸 github.com"，白名单只放这一处）。
    """
    return "https://%s/%s/%s" % ("github.com", owner, repo)


def _assert_no_github_dot_com(url):
    """防线：任何请求 URL 都不许命中 `github.com`（本机必超时）。
    写成断言而不是注释，是因为「某天有人加了个 browser_download_url」这种
    回归一旦发生，症状是"卡住 30 秒然后超时"，很难联想到是这一条。
    """
    host = re.sub(r"^https?://", "", str(url)).split("/")[0].lower()
    if host == "github.com" or host == "www.github.com":
        raise RepoError("拒绝访问 github.com（本机不可达）：%s" % url)


def _urlopen(req, timeout):
    _assert_no_github_dot_com(req.full_url)
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise RepoError("仓库或分支不存在（404）：%s" % req.full_url)
        if e.code in (403, 429):
            raise RepoError("被 GitHub 限流（%d）—— 稍后再试" % e.code)
        raise RepoError("GitHub 返回 %d：%s" % (e.code, req.full_url))
    except urllib.error.URLError as e:
        raise RepoError("连不上 GitHub：%s" % (getattr(e, "reason", e) or e))


def latest_commit(owner, repo, branch="", timeout=20):
    """取分支最新 commit sha（判断要不要更新用）。

    `branch` 为空 → 用仓库默认分支（先问一次 /repos，省得猜 main/master）。
    返回 `(sha, 有效分支名)`。
    """
    b = str(branch or "").strip()
    if not b:
        url = "%s/repos/%s/%s" % (API_BASE, owner, repo)
        req = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
        with _urlopen(req, timeout) as resp:
            try:
                doc = json.loads(resp.read().decode("utf-8", "replace"))
            except ValueError as e:
                raise RepoError("仓库元信息不是合法 JSON：%s" % e)
        b = str((doc or {}).get("default_branch") or "main")
    url = "%s/repos/%s/%s/commits?per_page=1&sha=%s" % (
        API_BASE, owner, repo, urllib.request.quote(b, safe=""))
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    with _urlopen(req, timeout) as resp:
        try:
            arr = json.loads(resp.read().decode("utf-8", "replace"))
        except ValueError as e:
            raise RepoError("commit 列表不是合法 JSON：%s" % e)
    if not isinstance(arr, list) or not arr:
        raise RepoError("仓库 %s/%s 的分支 %s 上没有 commit" % (owner, repo, b))
    sha = str((arr[0] or {}).get("sha") or "")
    if not sha:
        raise RepoError("commit 记录里没有 sha")
    return sha, b


def download_zip(owner, repo, ref, dest_path, *, timeout=120,
                 on_progress=None):
    """用 codeload 下整包 zip 到 `dest_path`。返回字节数。

    只有 codeload 一条路 —— `github.com/<o>/<r>/archive/...` 在本机是 000。
    """
    url = "%s/%s/%s/zip/%s" % (CODELOAD_BASE, owner, repo,
                               urllib.request.quote(str(ref), safe=""))
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    total = 0
    try:
        with _urlopen(req, timeout) as resp:
            hdr = resp.headers.get("Content-Length") if resp.headers else None
            expect = int(hdr) if hdr and hdr.isdigit() else None
            if expect and expect > MAX_ZIP_BYTES:
                raise RepoError("仓库压缩包 %d 字节，超过上限 %d —— "
                                "检查是否配错了仓库" % (expect, MAX_ZIP_BYTES))
            os.makedirs(os.path.dirname(dest_path) or ".", exist_ok=True)
            with open(dest_path, "wb") as f:
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_ZIP_BYTES:
                        raise RepoError("仓库压缩包超过上限 %d 字节" % MAX_ZIP_BYTES)
                    f.write(chunk)
                    if on_progress:
                        on_progress(total, expect)
    except RepoError:
        raise
    except OSError as e:
        raise RepoError("写临时文件失败：%s" % e)
    if total == 0:
        raise RepoError("下载到 0 字节（codeload 无响应）")
    return total


def _member_kind(name, prefix):
    """包内成员归到哪一类。返回 `(kind, rel)`；不认的返回 `(None, None)`。

    `prefix` = codeload zip 里的顶层目录（`<repo>-<sha>/`），先剥掉。
    """
    n = str(name or "").replace("\\", "/")
    if not n.startswith(prefix):
        return None, None
    rel = n[len(prefix):].strip("/")
    if not rel:
        return None, None
    parts = rel.split("/")
    low = rel.lower()
    if len(parts) == 1 and low.endswith(FILTER_EXT):
        if low.startswith("."):                 # 隐藏文件不算
            return None, None
        return "filter", rel
    if parts[0].lower() in ASSET_DIRS:
        ext = os.path.splitext(low)[1]
        if parts[0].lower() == "sounds" and ext in AUDIO_EXTS:
            return "asset", rel
        if parts[0].lower() == "icons" and ext in ICON_EXTS:
            return "asset", rel
    return None, None


def extract_repo(zip_path, dest_dir, subdir=""):
    """把 zip 解到 `dest_dir`，**只解三类内容**。返回 `(filters, assets)`。

    `subdir` 非空时只在仓库的该子目录里找（2026-12-13：mod 与过滤器同仓，
    根目录是 mod 内容，过滤器在 `LootFilters/` 下）。

    解完立刻用 `lootfilters.parse_filter_json` 逐个校验 —— 坏 JSON 直接抛
    `RepoError`（调用方据此保留上一版，符合 T9 验收②）。
    """
    filters, assets = [], []
    bad = []
    os.makedirs(dest_dir, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        names = [i.filename for i in z.infolist() if not i.is_dir()]
        if not names:
            raise RepoError("仓库压缩包是空的")
        # 顶层目录名 = 所有成员的公共首段（codeload 一定是 `<repo>-<sha>/`）
        prefix = names[0].split("/")[0] + "/"
        if subdir:
            # 先确认这个子目录真存在，否则给出「路径写错了」而不是
            # 「仓库里没有过滤器」——后者会让人去翻过滤器 json。
            want = (prefix + subdir.strip("/") + "/").replace("//", "/")
            if not any(n.replace("\\", "/").startswith(want) for n in names):
                raise RepoError("仓库里没有子目录 %s —— 检查 sources.json 的 path" % subdir)
            prefix = want
        for info in z.infolist():
            if info.is_dir():
                continue
            kind, rel = _member_kind(info.filename, prefix)
            if kind is None:
                continue
            if rel.startswith("..") or "/../" in rel:
                raise RepoError("包内路径不安全（含 ..）：%s" % info.filename)
            out = os.path.join(dest_dir, *rel.split("/"))
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with z.open(info) as src, open(out, "wb") as f:
                shutil.copyfileobj(src, f)
            (filters if kind == "filter" else assets).append(rel)
    if not filters:
        raise RepoError("仓库里没有顶层的 .json 过滤器 —— "
                        "检查仓库结构是否变了")
    # ★ 逐个校验：坏 JSON 不许覆盖玩家上一版可用的过滤器（T9 验收②）
    #
    # ⚠ `lootfilters.parse_filter_json()` **不抛异常** —— 它返回
    #   `(结果, 错误字符串)`：解析失败时第一项是 None、第二项是原因。
    #   第一版只写了 `try/except`，于是坏 JSON 一路通过（实测 38 项里
    #   3 项红）。必须按返回值判。
    for rel in filters:
        p = os.path.join(dest_dir, *rel.split("/"))
        try:
            with open(p, "r", encoding="utf-8-sig") as f:
                text = f.read()
        except OSError as e:
            bad.append("%s（读不出：%s）" % (rel, e))
            continue
        try:
            parsed, problem = lf.parse_filter_json(text)
        except Exception as e:                  # noqa: BLE001  兜底：真抛了也算坏
            parsed, problem = None, "%s: %s" % (type(e).__name__, e)
        if parsed is None:
            bad.append("%s（%s）" % (rel, problem or "不是有效的过滤器"))
    if bad:
        raise RepoError("过滤器 JSON 无效，已放弃本次更新（保留上一版）：%s"
                        % "；".join(bad[:5]))
    return filters, assets


def sync_repository(item, user_dir, *, data_dir=None, on_progress=None,
                    force=False, timeout=120, fetch=download_zip,
                    commit_fn=latest_commit):
    """拉一个仓库并落到 `user_dir/<folder>/`。返回结果 dict。

    流程：探 commit → 与本地 `.esr-repo.json` 比 → 不同才下载 → 解到临时
    目录 → 校验 → **整体替换**旧目录。

    `fetch` / `commit_fn` 可注入（单测全程打桩，**不联网**）。
    """
    if not isinstance(item, dict):
        raise RepoError("仓库条目不是对象")
    owner = str(item.get("owner") or "")
    repo = str(item.get("repository") or "")
    folder = str(item.get("folder") or repo)
    branch = str(item.get("branch") or "")
    if not owner or not repo:
        raise RepoError("仓库条目缺 owner/repository：%r" % (item,))

    target = os.path.join(user_dir, folder)
    state_path = os.path.join(target, lf.REPO_STATE_FILE)
    old_state = {}
    if os.path.isfile(state_path):
        try:
            with open(state_path, "r", encoding="utf-8") as f:
                old_state = json.load(f) or {}
        except (OSError, ValueError):
            old_state = {}

    sha, branch_used = commit_fn(owner, repo, branch, timeout=timeout)
    if (not force and old_state.get("commit") == sha
            and os.path.isdir(target)):
        return {"folder": folder, "action": "up-to-date", "commit": sha,
                "branch": branch_used, "filters": old_state.get("filters") or [],
                "assets": old_state.get("assets") or []}

    # 下载 + 解包都落在**同级**临时目录，成功后整体替换
    parent = os.path.dirname(target) or "."
    os.makedirs(parent, exist_ok=True)
    tmp_zip = os.path.join(parent, ".%s.zip.part" % folder)
    tmp_dir = os.path.join(parent, ".%s.tmp-%s"
                           % (folder, hashlib.sha256(
                               os.urandom(8)).hexdigest()[:8]))
    try:
        fetch(owner, repo, sha, tmp_zip, timeout=timeout,
              on_progress=on_progress)
        filters, assets = extract_repo(tmp_zip, tmp_dir,
                                       subdir=str(item.get("path") or ""))

        # 来源标记：写进临时目录，跟内容一起整体替换过去
        # ⚠ `url` 只用于**展示**（`.esr-repo.json` 给人看来源），不参与任何请求。
        #   但也不在这里硬拼 `github.com` 字符串 —— 拼接点在 `_source_url()`
        #   一处，方便测试与审计"到底哪些地方会产出 github.com"。
        state = {
            "url": item.get("url") or _source_url(owner, repo),
            "owner": owner, "repository": repo, "folder": folder,
            "path": str(item.get("path") or ""),
            "branch": branch_used,
            "commit": sha,
            "fetchedUtc": _utc_now(),
            "filters": sorted(filters),
            "assets": sorted(assets),
        }
        with open(os.path.join(tmp_dir, lf.REPO_STATE_FILE), "w",
                  encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)

        # ---- 整体替换（旧目录先改名，失败可回退）----
        old_dir = None
        if os.path.isdir(target):
            old_dir = target + ".old-" + state["fetchedUtc"].replace(":", "")
            os.replace(target, old_dir)
        try:
            os.replace(tmp_dir, target)
        except OSError:
            if old_dir:
                os.replace(old_dir, target)     # 换不上 → 旧的原样放回
            raise
        if old_dir:
            shutil.rmtree(old_dir, ignore_errors=True)
        return {"folder": folder, "action": "updated", "commit": sha,
                "branch": branch_used, "filters": sorted(filters),
                "assets": sorted(assets)}
    finally:
        for p in (tmp_zip,):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass
        if os.path.isdir(tmp_dir):
            shutil.rmtree(tmp_dir, ignore_errors=True)


def _utc_now():
    import time
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def sync_all(sources_path, user_dir, *, on_progress=None, force=False,
             timeout=120, fetch=download_zip, commit_fn=latest_commit):
    """按 `sources.json` 同步全部仓库。返回 `{repos, problems, removed}`。

    **单个仓库失败不影响其余**：坏的那个记进 `problems` 并保留它本地已有
    的目录（不删），其余照常更新。
    """
    repos, problems = lf.load_sources(sources_path)

    # ★★ 关键闸门：`sources.json` **读不出来 / 格式坏掉**时，`repos` 是空列表。
    #   如果不拦，下面那段"清理不在列表里的仓库"会把**所有 LIVE 目录全删光**
    #   —— 玩家下次开游戏过滤器全没了，而问题只是 sources.json 多了一个逗号。
    #   实测：测试里写 `{ 坏 json` 立刻把 RepoA 删了（这是数据丢失级 bug）。
    #   判据不是"repos 为空"（合法情况下也可以为空：玩家自己清空了列表），
    #   而是"**读取本身失败**"——那是我们解析不了，绝不能据此推断"玩家想删"。
    unreadable = (not os.path.isfile(sources_path)) or bool(
        [p for p in problems if "cannot be read" in str(p)
         or "is not one {" in str(p)
         or "formatVersion" in str(p)
         or 'no "repositories"' in str(p)])

    results, errors = [], []
    for item in repos:
        try:
            r = sync_repository(item, user_dir, on_progress=on_progress,
                                force=force, timeout=timeout,
                                fetch=fetch, commit_fn=commit_fn)
            results.append(r)
        except RepoError as e:
            errors.append({"folder": item.get("folder") or item.get("repository"),
                           "error": str(e)})
        except Exception as e:                  # noqa: BLE001  单仓库失败不终止
            errors.append({"folder": item.get("folder") or "?",
                           "error": "%s: %s" % (type(e).__name__, e)})

    # `sources.json` 里移除了的仓库 → 按说明删掉它的文件夹
    removed = []
    if unreadable:
        problems.append({"folder": "", "error":
                         "sources.json 读不出来或格式不对 —— 本次**不清理**任何"
                         "已有仓库目录（避免误删），请先修好这个文件"})
    elif user_dir and os.path.isdir(user_dir):
        keep = {(r.get("folder") or "").lower() for r in repos}
        for name in sorted(os.listdir(user_dir)):
            d = os.path.join(user_dir, name)
            if not os.path.isdir(d) or name.lower() in keep:
                continue
            if not os.path.isfile(os.path.join(d, lf.REPO_STATE_FILE)):
                continue                        # 不是 LIVE 仓库目录，不碰
            try:
                shutil.rmtree(d)
                removed.append(name)
            except OSError as e:
                errors.append({"folder": name, "error": "删除失败：%s" % e})
    return {"repos": results, "problems": problems + errors,
            "removed": removed}
