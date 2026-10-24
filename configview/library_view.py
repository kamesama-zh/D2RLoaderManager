# -*- coding: utf-8 -*-
"""「插件库」统一视图的**纯逻辑**（Hub 融合 P4a，2026-10-15）。

背景：用户要求把「插件库」页换成 Hub 风格的新版，并且**本地条目与在线 Hub 条目
混排在同一个列表**里，每条带状态（当前安装 / 可更新 / 已下载 / 未下载）。

这里只做**纯计算**（不联网、不读盘），所以可以脱离环境单测：
    · `status_of()`  —— 单个条目的状态判定
    · `merge_items()`—— 本地条目 + 远端条目 → 统一列表
    · `query()`      —— 搜索 / 筛选 / 排序 / 分页

⚠️ 状态命名与前端一一对应（前端只读 `status` 与 booleans，不自己再猜）：
    `installed`        当前安装（= 已启用）
    `update_available` 可更新（本地 hub 哈希 ≠ 远端最新哈希）
    `downloaded`       已下载（库里有，但没启用）
    `not_downloaded`   未下载（只在 Hub 上）
"""
import os

#: 状态优先级（越大越"靠前"，作为主状态的选取依据）
STATUS_RANK = {
    "installed": 3,
    "update_available": 2,
    "downloaded": 1,
    "not_downloaded": 0,
}

#: 排序键白名单（与 Hub 接口一致，另加一个本地也能用的 `name`）
SORTS = ("newest", "updated", "downloads", "rating", "name")
#: 类型白名单
TYPES = ("", "plugin", "patch", "both")
#: 来源白名单（混排列表需要能只看本地/只看在线）
SOURCES = ("", "all", "local", "hub")


def _s(v):
    return str(v or "").strip()


def _author_name(v):
    """把「作者」字段归一成字符串。

    ⚠️ **两个端点给的形状不一样**（2026-10-15 直接打真实 hub 实测）：
      · 列表接口 `GET /plugins`   → `author` 是**纯字符串**（`"MadMike"`）
      · 详情接口 `GET /plugins/x` → `author` 是**对象** `{id, name, image}`
        （可行性分析 §1.3 记的就是这个形状）
    只认 dict 的话，列表与卡片上会**永远显示「未知作者」**（用户实测反馈的就是这条）。
    所以两种都认；对象里再兜几个常见别名，最后落到空串（界面自己显示「未知作者」）。
    """
    if isinstance(v, dict):
        for k in ("name", "username", "nickname", "displayName", "display_name"):
            got = _s(v.get(k))
            if got:
                return got
        return ""
    return _s(v)


def _local_state(entry):
    """本地条目的启用态：enabled / disabled / none（口径与 api._lib_installed_state 一致）。"""
    ins = (entry or {}).get("installed")
    if isinstance(ins, dict):
        if _s(ins.get("state")) == "enabled":
            return "enabled"
        if _s(ins.get("state")) == "disabled":
            return "disabled"
        # 旧形态：{scope: 文件名}
        if any(_s(k) != "state" for k in ins.keys()):
            return "enabled"
    return "none"


def local_type(entry):
    """本地条目的类型：patches 目标 → patch，其余当 plugin。

    ★ 公开入口（2026-10-15，P4c-3）：`/api/library` 也用它给每条条目补 `lib_type`，
    这样前端做「类型」筛选时**只读字段、不复制规则**（单一事实来源）。
    """
    t = _s((entry or {}).get("target"))
    if not t:
        # 库里旧条目没有 target 字段：退一步看 pkg 目标后缀
        t = "patches" if _s((entry or {}).get("stem", "")).endswith("-patch") else ""
    return "patch" if t == "patches" else "plugin"


def _remote_type(item):
    t = _s((item or {}).get("type"))
    return "patch" if t == "patch" else "plugin"


def status_of(local_entry, remote_item):
    """状态判定（纯函数）。

    优先级：当前安装 > 可更新 > 已下载 > 未下载。
    两个「副标记」另给 boolean（`enabled` / `updateAvailable` / `downloaded`），
    因为界面上「已装且有新版」需要同时显示 —— 一个字段装不下。
    """
    downloaded = bool(local_entry)
    enabled = _local_state(local_entry) == "enabled" if downloaded else False
    local_sha = _s(((local_entry or {}).get("hub") or {}).get("sha256"))
    remote_sha = _s((((remote_item or {}).get("latestRelease")) or {}).get("sha256"))
    update = bool(downloaded and remote_sha and local_sha and remote_sha != local_sha)
    if enabled:
        primary = "installed"
    elif update:
        primary = "update_available"
    elif downloaded:
        primary = "downloaded"
    else:
        primary = "not_downloaded"
    return {
        "status": primary,
        "downloaded": downloaded,
        "enabled": enabled,
        "updateAvailable": update,
    }


def merge_items(local_entries, remote_items):
    """本地条目 + 远端条目 → 统一列表。

    配对规则：**按 `hub.slug` 配对**（本地条目记录了来源时才配得上）；
    没有 hub 记录的本地条目（手工导入 / 旧索引）自成一条，`source="local"`。
    """
    local = list(local_entries or [])
    remote = [r for r in (remote_items or []) if isinstance(r, dict)]

    # 本地按 slug 归堆：同一 slug 可能有多个版本（同 lib_name、不同 pkg_dir）
    by_slug = {}
    standalone = []
    for e in local:
        if not isinstance(e, dict):
            continue
        slug = _s(((e.get("hub") or {}) if isinstance(e.get("hub"), dict) else {}).get("slug"))
        if slug:
            by_slug.setdefault(slug, []).append(e)
        else:
            standalone.append(e)

    def _fetched(e):
        h = e.get("hub") if isinstance(e.get("hub"), dict) else {}
        return _s(h.get("fetchedAt"))

    def _sha(e):
        h = e.get("hub") if isinstance(e.get("hub"), dict) else {}
        return _s(h.get("sha256"))

    def _pick_representative(cands, remote_sha):
        """同一 slug 有多个本地版本时，选**代表条目**（判定状态用哪一条）。

        优先级（`reverse=True` 后取第一个）：
          ① `hub.fetchedAt` 降序 —— 最近入库的；
          ② **sha256 与远端最新一致者优先** —— 「已经是最新版的那一份」，
             只有它能让状态落到「已下载 / 当前安装」；
          ③ 索引位次降序 —— `import_file` 是**追加**写入的（`save_index` 不排序），
             所以「靠后」= 「后入库」= 更新的那一版。

        ★★ 为什么必须有 ②③：`fetchedAt` **只精确到秒**（`%Y-%m-%dT%H:%M:%SZ`）。
        「装旧版 → 立刻更新」在同一秒内完成时两条时间戳**完全相同**，
        `sorted` 是稳定排序 → 保持索引顺序 → 会取到**旧的那条** →
        界面永远显示「可更新」，而 `/api/hub/check-updates` 已经是 0
        —— **两条代码路径打架**（2026-10-15 实测踩到，测试里时红时绿）。
        """
        scored = []
        for i, e in enumerate(cands):
            scored.append((
                _fetched(e),                                  # ①
                1 if (remote_sha and _sha(e) == remote_sha) else 0,   # ②
                i,                                            # ③
                e,
            ))
        scored.sort(key=lambda s: s[:3], reverse=True)
        return [s[3] for s in scored]

    out = []
    # ---- 远端每一条：可能配上若干本地版本 ----
    for r in remote:
        slug = _s(r.get("slug"))
        _rel = r.get("latestRelease") if isinstance(r.get("latestRelease"), dict) else {}
        locals_here = _pick_representative(by_slug.pop(slug, []),
                                           _s(_rel.get("sha256")))
        newest = locals_here[0] if locals_here else None
        st = status_of(newest, r)
        rel = r.get("latestRelease") if isinstance(r.get("latestRelease"), dict) else {}
        # ★ 标签要**合并本地那一份**：库里的标签是用户自己维护的，
        #   配对了就丢掉，会让「按本地标签筛选」整条失效（实测踩到）。
        remote_tags = [t.get("name") or t.get("slug") or ""
                       for t in (r.get("tags") or []) if isinstance(t, dict)]
        local_tags = []
        for e in locals_here:
            for t in (e.get("tags") or []):
                if t not in local_tags:
                    local_tags.append(t)
        tags = [t for t in remote_tags if t] + \
               [t for t in local_tags if t and t not in remote_tags]
        out.append({
            "key": "hub:" + slug,
            "source": "both" if locals_here else "hub",
            "slug": slug,
            "name": _s(r.get("name")) or slug,
            "author": _author_name(r.get("author")),
            "summary": _s(r.get("summary")),
            "tags": tags,
            "type": _remote_type(r),
            "loaderVersion": _s((rel or {}).get("loaderVersion")
                                or ((r.get("loaderVersion") or {}).get("version")
                                    if isinstance(r.get("loaderVersion"), dict) else "")),
            # ★ 2026-10-21：本地版本优先取**条目的 `version`**（本地导入的插件
            #   没有 hub 记录，以前只能显示「—」），hub 版本作为补充。
            "version": {"local": _s((newest or {}).get("version"))
                                 or _s((((newest or {}).get("hub") or {}) or {}).get("version")),
                        "remote": _s(rel.get("version"))},
            "sizeBytes": rel.get("sizeBytes"),
            "downloads": r.get("downloadCount"),
            "rating": r.get("ratingAverage"),
            "updatedAt": _s(r.get("updatedAt") or rel.get("publishedAt")),
            "sourceUrl": _s(r.get("sourceUrl")),
            "releaseId": _s(rel.get("id")),
            "remoteSha256": _s(rel.get("sha256")),
            "libName": _s((newest or {}).get("lib_name")),
            "pkgDir": _s((newest or {}).get("pkg_dir")),
            "stem": _s((newest or {}).get("stem")),
            "localVersions": [{
                "libName": _s(e.get("lib_name")),
                "pkgDir": _s(e.get("pkg_dir")),
                "version": _s(e.get("version"))
                           or _s(((e.get("hub") or {}) or {}).get("version")),
                "versionSource": _s(e.get("version_source")),
                "sha256": _s(((e.get("hub") or {}) or {}).get("sha256")),
                "fetchedAt": _s(((e.get("hub") or {}) or {}).get("fetchedAt")),
                "enabled": _local_state(e) == "enabled",
                "sizeBytes": e.get("size"),
            } for e in locals_here],
            **st,
        })

    # ---- 本地有、远端已经找不到的 slug（插件被下架 / 拼错）：照常列出来 ----
    for slug, entries in sorted(by_slug.items()):
        for e in entries:
            out.append(_local_only_item(e, slug=slug, remote_gone=True))

    # ---- 完全没有 hub 记录的本地条目 ----
    for e in standalone:
        out.append(_local_only_item(e, slug="", remote_gone=False))

    return out


def _local_only_item(e, slug="", remote_gone=False):
    hub = e.get("hub") if isinstance(e.get("hub"), dict) else {}
    st = status_of(e, None)
    return {
        "key": "local:" + _s(e.get("pkg_dir")) + "/" + _s(e.get("lib_name")),
        "source": "local",
        "slug": slug,
        "name": _s(e.get("display_name")) or _s(e.get("stem")) or _s(e.get("lib_name")),
        "author": _author_name(e.get("author")),
        "summary": "",
        "tags": list(e.get("tags") or []),
        "type": local_type(e),
        "loaderVersion": _s(e.get("loader_version")),
        "version": {"local": _s(e.get("version")) or _s(hub.get("version")),
                    "remote": ""},
        "versionSource": _s(e.get("version_source")),
        "sizeBytes": e.get("size"),
        "downloads": None,
        "rating": None,
        "updatedAt": "",
        "sourceUrl": _s(hub.get("sourceUrl")),
        "releaseId": _s(hub.get("releaseId")),
        "remoteSha256": "",
        "libName": _s(e.get("lib_name")),
        "pkgDir": _s(e.get("pkg_dir")),
        "stem": _s(e.get("stem")),
        "localVersions": [{
            "libName": _s(e.get("lib_name")),
            "pkgDir": _s(e.get("pkg_dir")),
            "version": _s(e.get("version")) or _s(hub.get("version")),
            "versionSource": _s(e.get("version_source")),
            "sha256": _s(hub.get("sha256")),
            "fetchedAt": _s(hub.get("fetchedAt")),
            "enabled": _local_state(e) == "enabled",
            "sizeBytes": e.get("size"),
        }],
        "remoteGone": bool(remote_gone),   # 有 hub 记录但远端查不到 → 界面要如实标
        **st,
    }


def query(items, q="", type="", tag="", source="", sort="newest",
          page=1, page_size=50):
    """搜索 / 筛选 / 排序 / 分页（纯函数）。

    返回 `{items, total, page, pageSize, filtered}`；**排序键在本地条目上缺数据时
    排到后面**（本地条目没有下载数/评分，硬塞 0 会把它顶到前面，是骗人的）。
    """
    ql = _s(q).lower()
    want_type = _s(type)
    want_tag = _s(tag)
    want_src = _s(source)

    def keep(it):
        if want_src and want_src != "all":
            if want_src == "local" and it["source"] == "hub":
                return False
            if want_src == "hub" and it["source"] == "local":
                return False
        if want_type and want_type != "both" and it["type"] != want_type:
            return False
        if want_tag and want_tag not in (it.get("tags") or []):
            return False
        if ql:
            hay = " ".join([it.get("name", ""), it.get("summary", ""),
                            it.get("slug", ""), it.get("stem", ""),
                            " ".join(it.get("tags") or [])]).lower()
            if ql not in hay:
                return False
        return True

    kept = [it for it in items if keep(it)]
    srt = _s(sort) or "newest"

    def _num(v):
        return v if isinstance(v, (int, float)) else None

    if srt == "name":
        kept.sort(key=lambda it: (it.get("name") or "").lower())
    elif srt == "downloads":
        kept.sort(key=lambda it: (_num(it.get("downloads")) is None,
                                  -(_num(it.get("downloads")) or 0),
                                  (it.get("name") or "").lower()))
    elif srt == "rating":
        kept.sort(key=lambda it: (_num(it.get("rating")) is None,
                                  -(_num(it.get("rating")) or 0),
                                  (it.get("name") or "").lower()))
    else:  # newest / updated：都按「远端更新时间」倒序，**缺的排最后**
        # ⚠ 不能写成 `sort(..., reverse=False)` 再 `reverse()` —— 那样会把
        #   「有没有时间」这个标志位一起翻转，空值反而跑到最前面（实测踩到）。
        #   直接按字符串降序：空串最小，自然落在末尾。
        kept.sort(key=lambda it: (it.get("updatedAt") or ""), reverse=True)

    try:
        pg = max(1, int(page))
    except (TypeError, ValueError):
        pg = 1
    try:
        ps = max(1, int(page_size))
    except (TypeError, ValueError):
        ps = 50
    lo = (pg - 1) * ps
    return {"items": kept[lo:lo + ps], "total": len(kept), "page": pg,
            "pageSize": ps}


def summarize(items):
    """给界面用的计数（顶部的「全部 / 已装 / 可更新 / 未下载」标签）。"""
    out = {"total": len(items), "installed": 0, "update_available": 0,
           "downloaded": 0, "not_downloaded": 0}
    for it in items:
        k = it.get("status")
        if k in out:
            out[k] += 1
    return out


def version_rows(local_versions, remote_releases, latest_sha=""):
    """把「本地各版本」与「远端版本历史」合成一张**逐版带状态**的清单（纯函数）。

    用户要的四态在**版本级别**的含义：
      · 当前安装  —— 这一版已启用（本地有、且 installed=state enabled）
      · 已下载    —— 这一版在库里，但没启用
      · 可更新    —— 这一版**不是最新的**（远端有更新的版本）→ 给「更新到 vX」的入口
      · 未下载    —— 远端有这一版，本地没有

    一条版本可以同时是「当前安装 + 可更新」——所以 `status` 给主状态，
    `updateAvailable` 另给 boolean（与列表口径一致，一个字段装不下两件事）。
    排序：当前安装 → 本地其余（新的在前）→ 远端未下载（新的在前）。
    """
    latest_sha = _s(latest_sha)
    rows = []
    seen_sha = set()
    for v in (local_versions or []):
        if not isinstance(v, dict):
            continue
        sha = _s(v.get("sha256"))
        seen_sha.add(sha)
        enabled = bool(v.get("enabled"))
        rows.append({
            "kind": "local",
            "version": _s(v.get("version")),
            "sha256": sha,
            "libName": _s(v.get("libName")),
            "pkgDir": _s(v.get("pkgDir")),
            "fetchedAt": _s(v.get("fetchedAt")),
            "sizeBytes": v.get("sizeBytes"),
            "status": "installed" if enabled else "downloaded",
            "enabled": enabled,
            "isLatest": bool(latest_sha and sha == latest_sha),
            # 「可更新」= 这一版不是远端最新的那一版
            "updateAvailable": bool(latest_sha and sha and sha != latest_sha),
        })
    for r in (remote_releases or []):
        if not isinstance(r, dict):
            continue
        sha = _s(r.get("sha256"))
        if sha and sha in seen_sha:
            continue                      # 本地已有这一版（上面列过了）
        rows.append({
            "kind": "remote",
            "version": _s(r.get("version")),
            "sha256": sha,
            "releaseId": _s(r.get("id")),
            "fileName": _s(r.get("fileName")),
            "sizeBytes": r.get("sizeBytes"),
            "publishedAt": _s(r.get("publishedAt") or r.get("createdAt")),
            "changelog": _s(r.get("changelog")),
            "status": "not_downloaded",
            "enabled": False,
            "isLatest": bool(latest_sha and sha == latest_sha),
            "updateAvailable": False,
        })

    order = {"installed": 0, "downloaded": 1, "not_downloaded": 2}
    rows.sort(key=lambda r: (order.get(r["status"], 9),
                             not r.get("isLatest"),
                             r.get("fetchedAt") or r.get("publishedAt") or "",
                             r.get("version") or ""))
    return rows
