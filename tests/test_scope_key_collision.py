# -*- coding: utf-8 -*-
"""B1/B2/B3 回归测试：跨游戏目录时「同名范围」把操作打到错误目录。

**背景（2026-10-06 实测复现的三个 bug，同一根因）**

`settings.json` 里 `game_dir` 与旧设置 `d2r_root` 可以指向**两个不同的游戏目录**。
修复前：旧 `d2r_root` 被包成 legacy 范围并**插到列表最前**，于是列表里出现
**两个 `key='global'`**。而 `find_scope()` 与前端 `currentScopeObj()` 都是
「按 key 第一个命中就返回」→ 全部操作打到旧目录：

1. 插件页调不出来（主区扫旧目录 → 0 个）
2. 模组页计数与主区不一致（计数走 `_scope_brief`逐个扫，主区走 `find_scope`）
3. 「打开文件夹」报「路径不在允许的目录范围内」（白名单只放行 `game_dir`）

全部在临时沙盒里跑，**绝不触碰真实 %APPDATA% 与任何真实游戏目录**。
测试隔离连翻译缓存一起做（否则 /api/cache/clear 会清掉用户真实缓存 —— 已踩到）。

运行：.venv/Scripts/python.exe tests/test_scope_key_collision.py
"""
import atexit
import json
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from fastapi.testclient import TestClient  # noqa: E402
from web import api  # noqa: E402
from configview import scopes as scope_mod  # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("  PASS  " if cond else "  FAIL  ") + name + (f"   {detail}" if detail else ""))


def w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def wb(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def build_game(root, name, plugin_stem):
    """造一个可用的范围目录：`<root>/<name>/d2rloader`。"""
    game = os.path.join(root, name)
    wb(os.path.join(game, "D2RLoader.exe"), b"MZ fake loader")
    wb(os.path.join(game, "D2RCore.dll"), b"MZ fake core")
    wb(os.path.join(game, "d2rloader.mpq"), b"MPQ fake")
    g = os.path.join(game, "d2rloader")
    w(os.path.join(g, "config", "d2rloader.toml"), "# 设置\n[general]\nlanguage = \"zhCN\"\n")
    wb(os.path.join(g, "plugins", plugin_stem + ".dll"), b"MZ " + plugin_stem.encode())
    return game


def build_mod(game, mod):
    """给某个游戏目录加一个模组层（模组里放一个可识别名字的插件）。"""
    m = os.path.join(game, "Mods", mod, "d2rloader")
    w(os.path.join(m, "config", "d2rloader.toml"), "# 模组\n[general]\nlanguage = \"enUS\"\n")
    wb(os.path.join(m, "plugins", "d2rl-mod-only-%s.dll" % mod.lower()), b"MZ mod")
    return m


def main():
    tmp = tempfile.mkdtemp(prefix="d2rl_scope_")
    # try/finally 在抛异常/提前 return 时不执行 → 用 atexit 保证清理
    atexit.register(shutil.rmtree, tmp, True)

    # 测试隔离：数据目录、设置文件、翻译缓存全部搬进沙盒
    api.DATA_DIR = os.path.join(tmp, "data")
    api.SETTINGS_PATH = os.path.join(api.DATA_DIR, "settings.json")
    os.makedirs(api.DATA_DIR, exist_ok=True)
    api.state.translator.cache_path = os.path.join(tmp, "translate_cache.json")
    api.state.translator.cache = {}
    client = TestClient(api.app)

    try:
        # 新游戏（当前 game_dir，插件层有内容）+ 旧游戏（d2r_root 指向，插件层空）
        new_game = build_game(tmp, "Diablo3.3", "d2rl-auto-organize")
        old_game = build_game(tmp, "D2r3.29777", "d2rl-old-only")
        # 把旧游戏的插件层掏空，模拟「用户已把那边删干净」
        old_pl = os.path.join(old_game, "d2rloader", "plugins", "d2rl-old-only.dll")
        os.remove(old_pl)
        build_mod(new_game, "Eastern_Sun_Resurrected")

        api.state.settings = {
            **api.DEFAULT_SETTINGS,
            "game_dir": new_game,              # 新游戏
            "d2r_root": os.path.join(old_game, "d2rloader"),  # 旧设置，另一个游戏
            "current_scope": "global",
        }
        api.state._pm_cache.clear()
        api.state.last_scope_ambiguity = None

        # ---------- B1：列表内 key 必须唯一 ----------
        print("=== B1：scope_list() 不得产出重复 key ===")
        lst, game = api.state.scope_list()
        keys = [s.key for s in lst]
        check("B1：key 列表无重复", len(keys) == len(set(keys)), str(keys))
        check("B1：duplicate_keys() 为空集",
              not scope_mod.duplicate_keys(lst), str(scope_mod.duplicate_keys(lst)))
        check("B1：game_dir 那个全局层排在第一且 key 就是 global",
              lst[0].key == "global"
              and os.path.normcase(os.path.abspath(lst[0].path))
              == os.path.normcase(os.path.abspath(os.path.join(new_game, "d2rloader"))),
              f"{lst[0].key} -> {lst[0].path}")
        old_abs = os.path.normcase(os.path.abspath(os.path.join(old_game, "d2rloader")))
        check("B1：旧游戏目录不再抢占 global（改名成唯一 key）",
              all(os.path.normcase(os.path.abspath(s.path)) != old_abs
                  for s in lst if s.key == "global"),
              str([(s.key, s.path) for s in lst]))
        # 旧目录仍在列表里（不丢用户配置），但key 唯一
        old_scopes = [s for s in lst
                      if os.path.normcase(os.path.abspath(s.path)) == old_abs]
        check("B1：旧目录仍保留为可选范围（向后兼容不丢配置）",
              len(old_scopes) == 1, str([(s.key, s.path) for s in old_scopes]))

        # API 层同样成立（前端就是吃这个）
        d = client.get("/api/scopes").json()
        api_keys = [s["key"] for s in d["scopes"]]
        check("B1：/api/scopes 返回的 key 也无重复",
              len(api_keys) == len(set(api_keys)), str(api_keys))

        # dedupe_scopes 纯函数：同 path 只留一个，保留首次出现
        a = scope_mod.Scope("x", "x", os.path.join(tmp, "same"), None, True)
        b = scope_mod.Scope("x", "x", os.path.join(tmp, "same"), None, True)
        dd = scope_mod.dedupe_scopes([a, b])
        check("B1：dedupe_scopes 同路径只留 1 个", len(dd) == 1, str(len(dd)))
        check("B1：dedupe_scopes 保留首次出现的那个", dd[0] is a)
        check("B1：dedupe_scopes 入参 None 安全",
              scope_mod.dedupe_scopes(None) == [])
        check("B1：dedupe_scopes 不改入参", len([a, b]) == 2)

        # ---------- B2：find_scope 不得静默选错目录 ----------
        print("\n=== B2：find_scope() 必须选中当前 game_dir 的范围 ===")
        api.state.last_scope_ambiguity = None
        s, _, _ = api.state.find_scope("global")
        want = os.path.join(new_game, "d2rloader")
        check("B2：find_scope('global') 指向新游戏目录",
              os.path.normcase(os.path.abspath(s.path)) == os.path.normcase(os.path.abspath(want)),
              f"{s.path} (期望 {want})")
        check("B2：无同名歧义被记录", api.state.last_scope_ambiguity is None,
              str(api.state.last_scope_ambiguity))
        pm = api.state.get_pm("global")
        check("B2：get_pm('global').root 指向新游戏目录",
              os.path.normcase(os.path.abspath(pm.root)) == os.path.normcase(os.path.abspath(want)),
              pm.root)
        scanned = pm.scan()
        check("B2：主区能扫到插件（修复前是 0）", len(scanned) == 1,
              str([p.name for p in scanned]))
        d = client.get("/api/plugins", params={"scope": "global"}).json()
        check("B2：/api/plugins?scope=global 返回 1 个插件",
              d.get("configured") and len(d.get("plugins", [])) == 1,
              json.dumps(d.get("stats", {}), ensure_ascii=False))
        check("B2：统计里的 enabled=1", (d.get("stats") or {}).get("enabled") == 1,
              json.dumps(d.get("stats", {}), ensure_ascii=False))

        # 防御分支：人为造一个同名 key 列表 → 不得静默返回，且要记歧义
        dup = [scope_mod.Scope("global", "A", os.path.join(tmp, "dupA"), None, True),
               scope_mod.Scope("global", "B", os.path.join(tmp, "dupB"), None, True)]
        api.state.scope_list = lambda: (dup, tmp)   # 临时替换发现层
        try:
            api.state.last_scope_ambiguity = None
            s2, lst2, _ = api.state.find_scope("global")
            check("B2：同名 key 时记录歧义（不静默吞掉）",
                  isinstance(api.state.last_scope_ambiguity, dict)
                  and len(api.state.last_scope_ambiguity.get("paths", [])) == 2,
                  str(api.state.last_scope_ambiguity))
            check("B2：同名 key 时返回列表首项（确定性，可预期）",
                  s2 is not None and s2.path == dup[0].path,
                  getattr(s2, "path", None))
        finally:
            del api.state.scope_list

        # ---------- B3：所有在用范围都要能打开 ----------
        print("\n=== B3：「打开文件夹」白名单须覆盖所有在用范围 ===")
        roots = api._reveal_roots()
        check("B3：白名单含数据目录",
              any(os.path.normcase(os.path.abspath(r)) ==
                  os.path.normcase(os.path.abspath(api.DATA_DIR)) for r in roots),
              str(roots))
        check("B3：白名单含新游戏目录",
              any(os.path.normcase(os.path.abspath(r)) ==
                  os.path.normcase(os.path.abspath(new_game)) for r in roots),
              str(roots))
        check("B3：白名单含旧游戏的范围目录（B3 修复点）",
              any(os.path.normcase(os.path.abspath(r)) == old_abs for r in roots),
              str(roots))
        all_ok = True
        detail = []
        for sc in lst:
            p = os.path.join(sc.path, "plugins")
            os.makedirs(p, exist_ok=True)     # 旧目录已被掏空，补一个空层便于验证白名单
            ok = api._in_whitelist(p, roots)
            all_ok = all_ok and ok
            detail.append(f"{sc.key}={ok}")
        check("B3：每个范围的 plugins 目录都在白名单内", all_ok, " ".join(detail))
        check("B3：白名单已去重（无重复项）", len(roots) == len(set(map(str, roots))),
              str(roots))

        # 走真实 API：POST /api/reveal 不再报「路径不在允许的目录范围内」
        api.OPEN_STUB = lambda p: None     # 测试缝：不真弹资源管理器
        try:
            for sc in lst:
                p = os.path.join(sc.path, "plugins")
                os.makedirs(p, exist_ok=True)
                r = client.post("/api/reveal", json={"path": p})
                body = r.json()
                check(f"B3：/api/reveal 接受 {sc.key} 的 plugins",
                      r.status_code == 200 and body.get("ok") is True,
                      f"{r.status_code} {json.dumps(body, ensure_ascii=False)[:120]}")
            # 越界路径仍必须被拒（不能为了修 bug 把白名单放开）
            outside = tmp
            r = client.post("/api/reveal", json={"path": outside})
            check("B3：白名单外的路径仍被拒（安全边界未放松）",
                  r.status_code == 400 and "允许" in r.text,
                  f"{r.status_code} {r.text[:120]}")
        finally:
            api.OPEN_STUB = None

        # ---------- 同源场景不能被误伤（B1 的回归防护）----------
        print("\n===回归：game_dir 与 d2r_root 同源时行为不变 ===")
        api.state.settings = {
            **api.DEFAULT_SETTINGS,
            "game_dir": new_game,
            "d2r_root": os.path.join(new_game, "d2rloader"),  # 同一个游戏
            "current_scope": "global",
        }
        api.state._pm_cache.clear()
        lst_same, _ = api.state.scope_list()
        check("同源：范围数= 2（全局 + 1 模组），不因兼容逻辑多出条目",
              len(lst_same) == 2, str([(s.key, s.path) for s in lst_same]))
        check("同源：key 无重复", len({s.key for s in lst_same}) == len(lst_same),
              str([s.key for s in lst_same]))
        check("同源：旧设置仍可用（全局层被认出来，不是被丢掉）",
              any(s.key == "global" for s in lst_same), str([s.key for s in lst_same]))
        # 只填 d2r_root（老用户升级场景）也必须能发现全部模组
        api.state.settings = {
            **api.DEFAULT_SETTINGS,
            "game_dir": "",
            "d2r_root": os.path.join(new_game, "d2rloader"),
            "current_scope": "global",
        }
        api.state._pm_cache.clear()
        lst_legacy, g_legacy = api.state.scope_list()
        check("只填 d2r_root：仍能发现模组（老用户不回退）",
              len(lst_legacy) == 2, f"{[s.key for s in lst_legacy]} game={g_legacy}")
        check("只填 d2r_root：key 无重复",
              len({s.key for s in lst_legacy}) == len(lst_legacy),
              str([s.key for s in lst_legacy]))

        # ---------- 范围切换仍可用 ----------
        print("\n=== 回归：范围切换与模组页不受影响 ===")
        api.state.settings = {
            **api.DEFAULT_SETTINGS,
            "game_dir": new_game,
            "d2r_root": os.path.join(old_game, "d2rloader"),
            "current_scope": "global",
        }
        api.state._pm_cache.clear()
        r = client.post("/api/scopes/current", json={"key": "Eastern_Sun_Resurrected"})
        check("切换到模组范围成功", r.json().get("current") == "Eastern_Sun_Resurrected",
              r.text[:120])
        d = client.get("/api/plugins",
                       params={"scope": "Eastern_Sun_Resurrected"}).json()
        check("模组页能扫到 1 个插件", len(d.get("plugins", [])) == 1,
              json.dumps(d.get("stats", {}), ensure_ascii=False))
        # 侧边栏计数与主区列表必须一致（同 key 不得指向不同目录）
        dsc = client.get("/api/scopes").json()
        mod_brief = [s for s in dsc["scopes"]
                     if s["key"] == "Eastern_Sun_Resurrected"][0]
        check("侧边栏计数与主区列表一致（B2 症状不再出现）",
              mod_brief["plugin_total"] == len(d.get("plugins", [])),
              f"侧边栏={mod_brief['plugin_total']} 主区={len(d.get('plugins', []))}")

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    ok = sum(1 for _, c, _ in RESULTS if c)
    bad = [n for n, c, _ in RESULTS if not c]
    print("\n" + "=" * 60)
    print(f"共 {len(RESULTS)} 项：通过 {ok}，失败 {len(RESULTS) - ok}")
    for n in bad:
        print("  失败 -", n)
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
