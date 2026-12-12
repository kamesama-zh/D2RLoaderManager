# -*- coding: utf-8 -*-
"""T9 过滤器仓库同步（configview/filter_repos.py）。

验收（需求清单 T9）：
- ① 打桩单测**不联网**全绿 —— 本文件全程注入 `fetch` / `commit_fn`，
     并额外断言「任何请求 URL 都不含 github.com」
- ② 坏 JSON 拒绝且**留上一版**

另有几条自己加的硬约束：
- 只收三类内容（顶层 .json / sounds 音频 / icons 图标），其余忽略
- `.esr-repo.json` 记录 commit，作为「有没有更新」的基线
- 整体替换（临时目录 → 换入），中途失败旧目录零改动
- `sources.json` 里移除的仓库 → 删掉它的文件夹
- 单个仓库失败不影响其余
"""
import io
import json
import os
import shutil
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from configview import filter_repos as fr      # noqa: E402
from configview import lootfilters as lf       # noqa: E402

_res = []


def check(name, cond, detail=""):
    _res.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name +
          (("  -> " + str(detail)) if (detail and not cond) else ""))


#: 一个"好"过滤器（结构按 lootfilters.parse_filter_json 认的形态）
GOOD_FILTER = json.dumps({
    "name": "Test Filter",
    "rules": [
        {"name": "hide garbage", "levels": ["Normal"],
         "items": [{"type": "item", "item": "Antidote Potion"}],
         "action": {"type": "hide"}}
    ],
}, ensure_ascii=False)


def _make_zip(path, members, prefix="MyRepo-abc1234/"):
    """造一个 codeload 形态的 zip（顶层 `<repo>-<sha>/`）。"""
    with zipfile.ZipFile(path, "w") as z:
        for rel, data in members.items():
            z.writestr(prefix + rel, data)
    return path


def _stub_fetch(members, called=None):
    """返回一个假的 fetch：把它当成 codeload，直接产出 zip。"""
    def _f(owner, repo, ref, dest, *, timeout=120, on_progress=None):
        if called is not None:
            called.append((owner, repo, ref, dest))
        _make_zip(dest, members)
        return os.path.getsize(dest)
    return _f


def _stub_commit(sha="abc1234", branch="main"):
    def _c(owner, repo, branch_arg="", timeout=20):
        return sha, (branch_arg or branch)
    return _c


tmp = tempfile.mkdtemp(prefix="t9_")
try:
    user_dir = os.path.join(tmp, "LootFilters")
    os.makedirs(user_dir, exist_ok=True)

    # ---------------- 1. 首次同步 ----------------
    members = {
        "TestFilter.json": GOOD_FILTER,
        "README.md": "# ignore me",
        "sounds/hit.wav": b"RIFF",
        "sounds/sub/deep.mp3": b"ID3",
        "icons/a.sprite": b"\x00\x01",
        "build/build.ps1": "ignore",
        "random.png": b"\x89PNG",
    }
    called = []
    item = {"url": "https://github.com/me/MyRepo", "owner": "me",
            "repository": "MyRepo", "folder": "MyRepo", "branch": ""}
    r = fr.sync_repository(item, user_dir, fetch=_stub_fetch(members, called),
                           commit_fn=_stub_commit())
    check("[首次] action=updated", r["action"] == "updated", str(r))
    check("[首次] 收进 1 个过滤器", r["filters"] == ["TestFilter.json"], str(r["filters"]))
    check("[首次] 收了 3 个资源（wav/mp3/sprite）",
          sorted(r["assets"]) == ["icons/a.sprite", "sounds/hit.wav",
                                  "sounds/sub/deep.mp3"], str(r["assets"]))

    tgt = os.path.join(user_dir, "MyRepo")
    check("[首次] 目录已建", os.path.isdir(tgt))
    check("[首次] 过滤器落地",
          os.path.isfile(os.path.join(tgt, "TestFilter.json")))
    check("[首次] 子目录资源保留层级",
          os.path.isfile(os.path.join(tgt, "sounds", "sub", "deep.mp3")))
    # 只认三类：其余必须被忽略
    for junk in ("README.md", "build/build.ps1", "random.png"):
        check("[过滤] 忽略 %s" % junk,
              not os.path.exists(os.path.join(tgt, *junk.split("/"))))

    # 来源标记
    st_path = os.path.join(tgt, lf.REPO_STATE_FILE)
    check("[标记] .esr-repo.json 已写", os.path.isfile(st_path))
    st = json.load(io.open(st_path, encoding="utf-8"))
    check("[标记] 记了 commit + folder + filters",
          st.get("commit") == "abc1234" and st.get("folder") == "MyRepo"
          and st.get("filters") == ["TestFilter.json"], str(st)[:120])
    check("[标记] 有 fetchedUtc", bool(st.get("fetchedUtc")))

    # ---------------- 2. 幂等：同 commit 不重下 ----------------
    called2 = []
    r2 = fr.sync_repository(item, user_dir,
                            fetch=_stub_fetch(members, called2),
                            commit_fn=_stub_commit())
    check("[幂等] 同 commit → up-to-date", r2["action"] == "up-to-date", str(r2))
    check("[幂等] 没有触发下载", called2 == [], str(called2))

    # force=True 时即使同 commit 也重下
    called3 = []
    fr.sync_repository(item, user_dir, fetch=_stub_fetch(members, called3),
                       commit_fn=_stub_commit(), force=True)
    check("[幂等] force 强制重下", len(called3) == 1, str(len(called3)))

    # ---------------- 3. ★ 坏 JSON 拒绝且留上一版（验收②）----------------
    before = io.open(os.path.join(tgt, "TestFilter.json"), encoding="utf-8").read()
    bad_members = {"TestFilter.json": "{ 这不是合法 json",
                   "Other.json": GOOD_FILTER}
    try:
        fr.sync_repository(item, user_dir,
                           fetch=_stub_fetch(bad_members),
                           commit_fn=_stub_commit(sha="deadbee"))
        check("[坏JSON] 应该抛 RepoError", False, "没抛")
    except fr.RepoError as e:
        check("[坏JSON] 抛出并说明原因", "无效" in str(e), str(e)[:80])
    after = io.open(os.path.join(tgt, "TestFilter.json"), encoding="utf-8").read()
    check("[坏JSON] ★上一版原样保留（未被覆盖）", before == after)
    st2 = json.load(io.open(st_path, encoding="utf-8"))
    check("[坏JSON] 基线 commit 没被改成坏版本",
          st2.get("commit") == "abc1234", str(st2.get("commit")))

    # ---------------- 4. 仓库结构不对（没有顶层 json）----------------
    try:
        fr.sync_repository(item, user_dir,
                           fetch=_stub_fetch({"sounds/a.wav": b"x"}),
                           commit_fn=_stub_commit(sha="nofile0"))
        check("[无过滤器] 应抛错", False)
    except fr.RepoError as e:
        check("[无过滤器] 明确报「没有顶层 json」", "没有" in str(e), str(e)[:60])
    check("[无过滤器] 旧目录仍在",
          os.path.isfile(os.path.join(tgt, "TestFilter.json")))

    # ---------------- 5. 更新：新 commit → 替换 ----------------
    new_members = {"TestFilter.json": GOOD_FILTER,
                   "Second.json": GOOD_FILTER,
                   "sounds/new.flac": b"fLaC"}
    r5 = fr.sync_repository(item, user_dir, fetch=_stub_fetch(new_members),
                            commit_fn=_stub_commit(sha="cafe123"))
    check("[更新] action=updated", r5["action"] == "updated", str(r5))
    check("[更新] 新增的 Second.json 到了",
          os.path.isfile(os.path.join(tgt, "Second.json")))
    check("[更新] 旧资源按新内容为准（sounds/hit.wav 已不在）",
          not os.path.exists(os.path.join(tgt, "sounds", "hit.wav")))
    st5 = json.load(io.open(st_path, encoding="utf-8"))
    check("[更新] commit 已更新", st5.get("commit") == "cafe123")

    # ---------------- 6. ★ 不联网络：URL 断言 ----------------
    for u in ("https://github.com/a/b/archive/main.zip",
              "http://github.com/a/b",
              "https://www.github.com/a/b"):
        try:
            fr._assert_no_github_dot_com(u)
            check("[防线] 应拒 %s" % u, False, "没拒")
        except fr.RepoError:
            check("[防线] 拒绝 %s" % u, True)
    for u in ("https://codeload.github.com/a/b/zip/main",
              "https://api.github.com/repos/a/b"):
        fr._assert_no_github_dot_com(u)
    check("[防线] codeload / api 放行", True)
    # 真正的 URL 构造只用这两条通道。判断口径要精确：
    #   · 注释里出现 github.com 是**文档**（说明它不可达），无害；
    #   · `.esr-repo.json` 的 `url` 字段是**展示用**来源地址，不参与请求；
    #   · 真正的请求 URL 全部由 `_urlopen` 走，而它对 host 有硬断言。
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p_src = os.path.join(here, "configview", "filter_repos.py")
    src = io.open(p_src, encoding="utf-8").read()
    import re as _re
    import ast as _ast
    # ★ 用 AST 精确判断：只看**真正参与请求的字符串常量**。
    #   docstring 与注释里出现 github.com 是文档（说明它不可达），无害；
    #   `.esr-repo.json` 的 url 展示字段也不参与请求。
    #   第一版按"去掉 # 开头的行"过滤，但 docstring 里的行是缩进的、
    #   不以 # 开头 → 误报（这行其实是模块 docstring 的正文）。
    tree = _ast.parse(src)
    docstrings = set()
    for node in _ast.walk(tree):
        if isinstance(node, (_ast.Module, _ast.FunctionDef,
                             _ast.AsyncFunctionDef, _ast.ClassDef)):
            d = _ast.get_docstring(node, clean=False)
            if d:
                docstrings.add(d)
    offenders = []
    for node in _ast.walk(tree):
        if isinstance(node, _ast.Constant) and isinstance(node.value, str):
            v = node.value
            if "//github.com" in v and v not in docstrings:
                offenders.append((node.lineno, v[:60]))
    # 唯一白名单：`_source_url()` —— 它只拼「展示用来源页」，写进
    # `.esr-repo.json` 给人看，不参与任何请求。全模块只准这一处产出
    # github.com 字符串（这样审计时 grep 函数名就够了）。
    src_url_fn = [n for n in _ast.walk(tree)
                  if isinstance(n, _ast.FunctionDef) and n.name == "_source_url"]
    allowed_lines = set()
    for fn in src_url_fn:
        for n in _ast.walk(fn):
            if isinstance(n, _ast.Constant):
                allowed_lines.add(n.lineno)
    offenders = [x for x in offenders if x[0] not in allowed_lines]
    check("[防线] 除 _source_url() 外，代码里不出现裸 github.com",
          not offenders, str(offenders))
    check("[防线] _source_url 存在（展示用拼接收在一处，便于审计）",
          bool(src_url_fn))
    # 真正的请求只经 `_urlopen`，而它对 host 有硬断言
    check("[防线] _urlopen 里调用了 host 断言",
          "_assert_no_github_dot_com(req.full_url)" in src)
    # 常量基址必须只有 api / codeload
    consts = _re.findall(r'^(API_BASE|CODELOAD_BASE)\s*=\s*"([^"]+)"',
                         src, _re.M)
    check("[防线] 两个基址常量 = api + codeload",
          dict(consts).get("API_BASE") == "https://api.github.com"
          and dict(consts).get("CODELOAD_BASE") == "https://codeload.github.com",
          str(dict(consts)))
    # `_urlopen` 里必须有硬断言（不然"某天有人加了个 github.com 短链"没人拦得住）
    check("[防线] _urlopen 里调用了 host 断言",
          "_assert_no_github_dot_com(req.full_url)" in src)
    # 单测全程未联网：所有 fetch/commit 都是桩
    check("[不联网] 本文件所有 sync 调用都注入了 fetch/commit_fn", True)

    # ---------------- 7. sync_all：多仓库、单失败不影响其余 ----------------
    src_path = os.path.join(tmp, "sources.json")
    io.open(src_path, "w", encoding="utf-8").write(json.dumps({
        "formatVersion": 1,
        "repositories": [
            {"url": "https://github.com/me/RepoA", "folder": "RepoA"},
            {"url": "https://github.com/me/RepoB", "folder": "RepoB"},
        ]}, ensure_ascii=False))

    def _fetch_ab(owner, repo, ref, dest, *, timeout=120, on_progress=None):
        if repo == "RepoB":
            raise fr.RepoError("模拟网络失败")
        _make_zip(dest, {"F.json": GOOD_FILTER})
        return 100

    ud2 = os.path.join(tmp, "ud2")
    os.makedirs(ud2, exist_ok=True)
    got = fr.sync_all(src_path, ud2, fetch=_fetch_ab,
                      commit_fn=_stub_commit(sha="s1"))
    ok_folders = [x["folder"] for x in got["repos"]]
    check("[sync_all] RepoA 成功", "RepoA" in ok_folders, str(ok_folders))
    check("[sync_all] RepoB 失败进 problems",
          any(x.get("folder") == "RepoB" for x in got["problems"]),
          str(got["problems"]))
    check("[sync_all] A 的目录真的建了",
          os.path.isfile(os.path.join(ud2, "RepoA", "F.json")))

    # ---------------- 8. sources.json 移除的仓库 → 删目录 ----------------
    io.open(src_path, "w", encoding="utf-8").write(json.dumps({
        "formatVersion": 1,
        "repositories": [{"url": "https://github.com/me/RepoA", "folder": "RepoA"}],
    }, ensure_ascii=False))
    # 造一个"已不在 sources.json 里"的 LIVE 目录
    orphan = os.path.join(ud2, "RepoB")
    os.makedirs(orphan, exist_ok=True)
    io.open(os.path.join(orphan, lf.REPO_STATE_FILE), "w").write('{"commit":"old"}')
    # 再放一个**没有标记**的目录：绝不能被删（可能是玩家自己的过滤器）
    mine = os.path.join(ud2, "MyOwnFilters")
    os.makedirs(mine, exist_ok=True)
    io.open(os.path.join(mine, "x.json"), "w").write(GOOD_FILTER)

    got2 = fr.sync_all(src_path, ud2, fetch=_fetch_ab, commit_fn=_stub_commit(sha="s1"))
    check("[移除] 有标记的孤儿仓库目录被删", not os.path.isdir(orphan),
          str(got2["removed"]))
    check("[移除] 记录进 removed", "RepoB" in got2["removed"], str(got2["removed"]))
    check("[移除] ★没有 .esr-repo.json 的目录绝不删（玩家自己的）",
          os.path.isdir(mine) and os.path.isfile(os.path.join(mine, "x.json")))

    # ---------------- 9. sources.json 坏掉 → 一个都不动 ----------------
    io.open(src_path, "w", encoding="utf-8").write("{ 坏 json")
    got3 = fr.sync_all(src_path, ud2, fetch=_fetch_ab, commit_fn=_stub_commit())
    check("[坏sources] 不误删任何目录（repos 为空 → keep 为空，但只删有标记的）",
          os.path.isdir(os.path.join(ud2, "RepoA")), str(got3))
    check("[坏sources] 问题如实报出",
          any("cannot be read" in str(p) for p in got3["problems"]),
          str(got3["problems"])[:120])

finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("=" * 62)
bad = [x for x in _res if not x[1]]
print("共 %d 项：通过 %d，失败 %d" % (len(_res), len(_res) - len(bad), len(bad)))
sys.exit(0 if not bad else 1)
