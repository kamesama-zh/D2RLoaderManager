# -*- coding: utf-8 -*-
"""lootfilters（ESR「选择过滤器」移植）测试（2026-12-10）。

## 为什么这些断言必须存在

这一页会**写玩家真实存档目录**里的 `selection.json`，而那个文件是
**游戏侧插件实时读的**（游戏运行中改立刻生效）。写坏了有两个后果：
玩家在游戏里看不到任何掉落变化，或者 ESRLauncher 与我们互相覆盖选择。

所以这里逐条钉住：

1. 路径推导：随 mod 发布的目录 / 玩家目录（按 `savepath`）——**不能写死 mod 名**；
2. 三源合并与 Id 前缀（`shipped:` / `user:` / `repo:<folder>/`）——**一字不能改**，
   改了就会与 ESRLauncher 各写各的；
3. 元数据只读 6 个字段；坏 JSON 不炸整页（只标红那一条）；
4. `selection.json` 读：文件不存在 / 解析失败 / 字段类型不对 → 回落默认值；
5. `selection.json` 写：**字节形态**要与 ESR 一致（无 BOM / LF / 缩进 1 /
   末尾 `\\n` / 键序固定 / `levels` 按序数序排序）；
6. 档位回落：状态里记的档位不在这个过滤器的档位表里 → 用 `defaultLevel`；
7. 仓库清单：`sources.json` 的格式校验（版本号、URL 白名单、目录名、重名）。

全程用临时目录造夹具，**不碰玩家真实的 Saved Games**。
"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from configview import lootfilters as lf  # noqa: E402

_results = []


def check(name, cond, detail=""):
    _results.append((name, bool(cond), detail))


def _w(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _filter_json(title, levels=None, default=None, author="", version=""):
    return json.dumps({
        "title": title,
        "author": author,
        "version": version,
        "filterLevels": levels or [{"id": 1, "name": "Default"}],
        "defaultLevel": default if default is not None else 1,
    }, ensure_ascii=False)


# ---------------------------------------------------------------------------
tmp = tempfile.mkdtemp(prefix="d2rl_lf_test_")
try:
    game = os.path.join(tmp, "game")
    mod = "TestMod"
    shipped = lf.shipped_folder(game, mod)
    user = os.path.join(tmp, "saved", "mods", mod, lf.FOLDER_NAME)
    os.makedirs(shipped)
    os.makedirs(user)

    # ---------- 1. 路径推导 ----------
    check("随 mod 发布的目录 = <游戏目录>\\Mods\\<mod>\\LootFilters",
          shipped == os.path.join(game, "Mods", mod, "LootFilters"), shipped)
    check("玩家目录按 savepath 推导（不是写死 mod 名）",
          lf.user_folder(game, mod, lambda g, m: os.path.join(tmp, "saved", "mods", "SBP"))
          == os.path.join(tmp, "saved", "mods", "SBP", lf.FOLDER_NAME),
          lf.user_folder(game, mod, lambda g, m: os.path.join(tmp, "saved", "mods", "SBP")))
    check("拿不到 savepath 时退回 mod 名本身",
          lf.user_folder(game, mod, lambda g, m: "") ==
          os.path.join(os.path.expanduser("~"), "Saved Games",
                       "Diablo II Resurrected", "mods", mod, lf.FOLDER_NAME),
          lf.user_folder(game, mod, lambda g, m: ""))
    check("selection.json 路径在玩家目录下",
          lf.selection_path(user) == os.path.join(user, "selection.json"))
    check("没有 mod 名时玩家目录为空", lf.user_folder(game, "") == "")

    # ---------- 2. 元数据解析 ----------
    meta, err = lf.parse_filter_json(_filter_json(
        "测试过滤器", [{"id": 1, "name": "开荒"}, {"id": 2, "name": {"enUS": "Strict"}}],
        default=2, author="kahaik", version="1.2"))
    check("元数据解析无错", err == "", err)
    check("读到 title/author/version",
          meta["title"] == "测试过滤器" and meta["author"] == "kahaik"
          and meta["version"] == "1.2", str(meta))
    check("档位名：对象取 enUS",
          [l["name"] for l in meta["levels"]] == ["开荒", "Strict"], str(meta["levels"]))
    check("defaultLevel 读到", meta["default_level"] == 2, str(meta["default_level"]))
    meta2, err2 = lf.parse_filter_json('{"title":"有注释"} // 尾注释')
    check("JSONC 注释能解析（sources.json 就带注释）",
          err2 == "" and meta2 and meta2["title"] == "有注释", "%s / %s" % (err2, meta2))
    _, err3 = lf.parse_filter_json("{ not json ]")
    check("坏 JSON 返回错误信息而不是抛异常", err3 != "", err3)
    _, err4 = lf.parse_filter_json('{"a":1} 多余文本')
    check("末尾多余文本算错（照抄 ESR）", err4 != "", err4)
    _, err5 = lf.parse_filter_json('[1,2]')
    check("不是 { } 对象算错（照抄 ESR）", err5 != "", err5)
    meta6, err6 = lf.parse_filter_json('{"title":"没有档位"}')
    check("没有 filterLevels 不算错", err6 == "" and meta6["levels"] == [], str(meta6))

    # ---------- 3. 三源扫描与 Id 前缀 ----------
    _w(os.path.join(shipped, "shipped-a.json"), _filter_json("随包过滤器"))
    _w(os.path.join(shipped, "sources.json"),
       '// 注释\n{"formatVersion":1,"repositories":'
       '[{"url":"https://github.com/Thisisnotsully/QoL-Filter"}]}\n')
    _w(os.path.join(user, "mine.json"), _filter_json("我的过滤器"))
    # 仓库目录：里面有 .esr-repo.json 才算 LIVE 仓库
    repo_dir = os.path.join(user, "QoL-Filter")
    os.makedirs(repo_dir)
    _w(os.path.join(repo_dir, ".esr-repo.json"), '{"formatVersion":1}')
    _w(os.path.join(repo_dir, "live-a.json"), _filter_json("仓库过滤器"))
    # 不是仓库的普通子目录要被跳过
    os.makedirs(os.path.join(user, "icons"))
    _w(os.path.join(user, "icons", "x.json"), _filter_json("不该被扫到"))
    # 保留名不能被当成过滤器
    _w(os.path.join(user, lf.SELECTION_FILE), "{}")

    items = lf.scan(game, mod, user)
    ids = [f["id"] for f in items]
    check("扫描到 3 条（随包 / 仓库 / 自建）", len(items) == 3, str(ids))
    check("Id 前缀一字不差（shipped: / repo:<文件夹>/ / user:）",
          ids == ["shipped:shipped-a.json", "repo:QoL-Filter/live-a.json",
                  "user:mine.json"], str(ids))
    check("顺序 = 随包 → 仓库 → 自建（照抄 ESR）",
          ids[0].startswith("shipped:") and ids[1].startswith("repo:")
          and ids[2].startswith("user:"), str(ids))
    check("kind 分别是 shipped/repo/user",
          [f["kind"] for f in items] == ["shipped", "repo", "user"],
          str([f["kind"] for f in items]))
    check("仓库项带 repo_folder",
          items[1]["repo_folder"] == "QoL-Filter", items[1]["repo_folder"])
    check("非仓库子目录不被扫（icons/）",
          not any("icons" in f["id"] for f in items), str(ids))
    check("保留名 selection.json 不被当成过滤器",
          not any(f["file_name"] == lf.SELECTION_FILE for f in items), str(ids))

    # 坏文件：只标红那一条，不炸整页
    _w(os.path.join(user, "broken.json"), "{ 这不是 json ]")
    items2 = lf.scan(game, mod, user)
    bad = [f for f in items2 if f["load_error"]]
    check("坏文件只标 load_error，整页照常扫出",
          len(items2) == 4 and len(bad) == 1
          and bad[0]["id"] == "user:broken.json", str([f["id"] for f in items2]))

    # ---------- 4. selection.json 读取容错 ----------
    sel_path = lf.selection_path(user)
    d0 = lf.load_selection(sel_path)
    check("文件不存在 → 默认值",
          d0 == {"formatVersion": 1, "activeFilter": "", "levels": {},
                 "playSounds": True, "chatNotifications": True}, str(d0))
    _w(sel_path, "{ 坏 json ]")
    check("解析失败 → 默认值（不抛）", lf.load_selection(sel_path)["activeFilter"] == "")
    _w(sel_path, '{"activeFilter": 123, "levels": "不是对象", '
                 '"playSounds": "不是布尔", "chatNotifications": false}')
    d1 = lf.load_selection(sel_path)
    check("字段类型不对 → 只跳过该字段",
          d1["activeFilter"] == "" and d1["levels"] == {}
          and d1["playSounds"] is True and d1["chatNotifications"] is False, str(d1))
    _w(sel_path, '{"activeFilter": "user:mine.json", '
                 '"levels": {"user:mine.json": 2, "user:x.json": "不是整数"}, '
                 '"playSounds": false, "chatNotifications": true}')
    d2 = lf.load_selection(sel_path)
    check("正常读取 + levels 只收整数",
          d2["activeFilter"] == "user:mine.json"
          and d2["levels"] == {"user:mine.json": 2}
          and d2["playSounds"] is False, str(d2))

    # ---------- 5. selection.json 写盘：字节形态 ----------
    out = lf.save_selection(sel_path, {
        "activeFilter": "user:mine.json",
        "levels": {"user:zz.json": 1, "user:aa.json": 2},
        "playSounds": False, "chatNotifications": True})
    with open(sel_path, "rb") as f:
        raw = f.read()
    check("写盘后无 BOM", not raw.startswith(b"\xef\xbb\xbf"), repr(raw[:6]))
    check("写盘用 LF（不是 CRLF）", b"\r\n" not in raw)
    check("写盘末尾补 \\n", raw.endswith(b"\n"))
    check("缩进为 1（ESR 的 Formatting.Indented）",
          raw.decode("utf-8").splitlines()[1].startswith(' "formatVersion"'),
          repr(raw.decode("utf-8").splitlines()[1]))
    data = json.loads(raw.decode("utf-8"))
    check("键序固定 = formatVersion/activeFilter/levels/playSounds/chatNotifications",
          list(data.keys()) == ["formatVersion", "activeFilter", "levels",
                                "playSounds", "chatNotifications"], str(list(data.keys())))
    check("levels 键按序数序排序（ESR 用 StringComparer.Ordinal）",
          list(data["levels"].keys()) == ["user:aa.json", "user:zz.json"],
          str(list(data["levels"].keys())))
    check("formatVersion 恒为 1", data["formatVersion"] == 1)
    check("写盘返回值与落盘一致", out == data, "%s vs %s" % (out, data))
    check("写盘后能原样读回", lf.load_selection(sel_path)["levels"] == data["levels"])
    check("写盘不留 .tmp 残file",
          not os.path.isfile(sel_path + ".tmp"), sel_path + ".tmp")

    # ---------- 6. 档位回落 ----------
    info = {"id": "user:x.json", "levels": [{"id": 1, "name": "a"},
                                            {"id": 2, "name": "b"}],
            "default_level": 2}
    sel_a = {"levels": {"user:x.json": 2}}
    check("状态里记的档位有效 → 用它", lf.effective_level(sel_a, info) == 2)
    sel_b = {"levels": {"user:x.json": 9}}
    check("记的档位不在档位表里 → 回落 defaultLevel",
          lf.effective_level(sel_b, info) == 2)
    sel_c = {"levels": {}}
    check("没记档位 → 用 defaultLevel", lf.effective_level(sel_c, info) == 2)
    info2 = {"id": "u", "levels": [], "default_level": 0}
    check("没有档位 → 0", lf.effective_level(sel_c, info2) == 0)
    check("info 为 None → 0", lf.effective_level(sel_c, None) == 0)

    # ---------- 7. sources.json（仓库清单）----------
    src_path = os.path.join(shipped, lf.SOURCES_FILE)
    repos, problems = lf.load_sources(src_path)
    check("sources.json 读出 1 个仓库", len(repos) == 1, str(repos))
    check("仓库名取自 URL", repos and repos[0]["repository"] == "QoL-Filter",
          str(repos))
    check("folder 默认取仓库名", repos and repos[0]["folder"] == "QoL-Filter",
          str(repos))
    check("带注释的 sources.json 不报错", not problems, str(problems))
    _w(src_path, '{"formatVersion": 2, "repositories": []}')
    repos2, prob2 = lf.load_sources(src_path)
    check("formatVersion != 1 → 整份不读", repos2 == [] and prob2, str(prob2))
    _w(src_path, '{"formatVersion": 1, "repositories": ['
                 '{"url": "https://github.com/a/b"},'
                 '{"url": "https://github.com/a/b", "folder": "b"}]}')
    repos3, prob3 = lf.load_sources(src_path)
    check("仓库目录重名 → 后者丢弃并记问题",
          len(repos3) == 1 and any("taken by an earlier" in p for p in prob3),
          str(prob3))
    _w(src_path, '{"formatVersion": 1, "repositories": '
                 '[{"url": "https://example.com/a/b"}]}')
    repos4, prob4 = lf.load_sources(src_path)
    check("非 GitHub 地址被拒", repos4 == [] and prob4, str(prob4))
    _w(src_path, '{"formatVersion": 1, "repositories": '
                 '[{"url": "https://github.com/a/b", "folder": "sounds"}]}')
    repos5, prob5 = lf.load_sources(src_path)
    check("目录名不能是 sounds/icons", repos5 == [] and prob5, str(prob5))
    _w(src_path, '{"formatVersion": 1, "repositories": [{"url": "x"}]}')
    repos6, prob6 = lf.load_sources(src_path)
    check("URL 缺失被拒", repos6 == [] and prob6, str(prob6))

    # ---------- 8. 沙盒改写口：Saved Games 根可改指 ----------
    # E2E / 单测用它把「玩家过滤器目录」指到临时目录，避免写进玩家真实存档。
    old_env = os.environ.get(lf.SAVED_GAMES_ROOT_ENV)
    try:
        os.environ[lf.SAVED_GAMES_ROOT_ENV] = os.path.join(tmp, "sg2")
        got = lf.user_folder(game, mod, lambda g, m: os.path.join(
            os.path.expanduser("~"), "Saved Games", "Diablo II Resurrected",
            "mods", "TestMod"))
        check("设了改写口后，玩家目录被指到沙盒",
              got == os.path.join(tmp, "sg2", "mods", "TestMod", lf.FOLDER_NAME), got)
    finally:
        if old_env is None:
            os.environ.pop(lf.SAVED_GAMES_ROOT_ENV, None)
        else:
            os.environ[lf.SAVED_GAMES_ROOT_ENV] = old_env

    # ---------- 9. 「保存改动」一次性写盘（2026-12-10 新增）----------
    # 前端改成「本地暂存 + 显式保存」后，一次提交要写全四项：
    # activeFilter / levels / playSounds / chatNotifications。
    # 这里模拟前端提交 → 服务端校验 → 落盘 → 回读，逐项核对。
    sel_path2 = os.path.join(tmp, "sg3", "LootFilters", lf.SELECTION_FILE)
    os.makedirs(os.path.dirname(sel_path2), exist_ok=True)
    lf.save_selection(sel_path2, {
        "activeFilter": "user:a.json", "levels": {},
        "playSounds": True, "chatNotifications": True})
    sel2 = lf.load_selection(sel_path2)
    check("初始状态读回：activeFilter", sel2["activeFilter"] == "user:a.json",
          sel2["activeFilter"])
    check("初始状态读回：两个开关都是开",
          sel2["playSounds"] is True and sel2["chatNotifications"] is True)

    # 模拟前端「保存改动」提交：换过滤器 + 定档位 + 关音效
    draft = {"activeFilter": "user:b.json",
             "levels": {"user:b.json": 3},
             "playSounds": False, "chatNotifications": True}
    lf.save_selection(sel_path2, draft)
    sel3 = lf.load_selection(sel_path2)
    check("保存后 activeFilter 变了", sel3["activeFilter"] == "user:b.json",
          sel3["activeFilter"])
    check("保存后 levels 写进去了", sel3["levels"].get("user:b.json") == 3,
          str(sel3["levels"]))
    check("保存后 音效关了", sel3["playSounds"] is False)
    check("保存后 聊天提示仍开着", sel3["chatNotifications"] is True)

    # ★ 关键：选过滤器**不动 levels**，换档位**不动 activeFilter**
    #   （照抄 ESR 的语义 —— 档位是「每个过滤器各记一份」的）
    sel3["activeFilter"] = "user:a.json"        # 只换选中项
    lf.save_selection(sel_path2, sel3)
    sel4 = lf.load_selection(sel_path2)
    check("只换选中项时 levels 不被动（ESR 语义）",
          sel4["levels"].get("user:b.json") == 3, str(sel4["levels"]))
    check("只换选中项时 activeFilter 变了",
          sel4["activeFilter"] == "user:a.json", sel4["activeFilter"])

    # 一次写盘后字节形态仍然合规（ESR 逐字对照）
    raw = open(sel_path2, "rb").read()
    check("一次写盘后仍无 BOM", not raw.startswith(b"\xef\xbb\xbf"))
    check("一次写盘后仍以 LF 结尾", raw.endswith(b"\n") and b"\r\n" not in raw)
    txt = raw.decode("utf-8")
    check("一次写盘后键序仍是 ESR 那套",
          txt.index('"formatVersion"') < txt.index('"activeFilter"') <
          txt.index('"levels"') < txt.index('"playSounds"') <
          txt.index('"chatNotifications"'), txt[:120])

    # 多次保存（模拟连点）不会把文件写坏
    for _i in range(5):
        lf.save_selection(sel_path2, draft)
    sel5 = lf.load_selection(sel_path2)
    check("连点 5 次保存后状态仍正确",
          sel5["activeFilter"] == "user:b.json" and
          sel5["levels"].get("user:b.json") == 3 and
          sel5["playSounds"] is False, str(sel5))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

bad = [r for r in _results if not r[1]]
for name, ok, detail in _results:
    print(("  PASS " if ok else "  FAIL ") + name +
          (("：" + detail) if (detail and not ok) else ""))
print("\n共 %d 项断言：%d 通过，%d 失败"
      % (len(_results), len(_results) - len(bad), len(bad)))
sys.exit(1 if bad else 0)
