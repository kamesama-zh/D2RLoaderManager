# -*- coding: utf-8 -*-
"""W1 后端 API 冒烟测试：用 TestClient 逐路由验证 REST + 真实 TOML 往返。"""
import atexit
import os
import sys
import shutil
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PARENT = os.path.dirname(HERE)
sys.path.insert(0, PARENT)

from fastapi.testclient import TestClient
from web import api as api_mod

# 真实 TOML 语料：放在**仓库内**的固定样本。
# ⚠️ 2026-10-06：原先硬编码 `H:\gamess\D2r3.29777\d2rloader\config\`，那是用户
# 真实游戏目录，用户已清空该目录 → 冒烟测试第一个用例就AssertionError，
# 而且**别人机器上根本跑不了**。测试不得依赖任何用户目录。
REAL_TOML = os.path.join(HERE, "samples", "ruffneckk-floating-damage.toml")
assert os.path.isfile(REAL_TOML), (
    f"缺少真实 TOML 样本：{REAL_TOML}\n"
    "该文件是解析器往返保真的基准语料，必须随仓库一起提供。")
# 沙盒游戏根由Sandbox 提供（见 __main__），这里只留名字占位
REAL_D2R_ROOT = ""

# ★ 免得环境里游戏/loader 恰好在跑导致写操作全被 409 拦下
#   （实测 2026-10-07：保存被拦 → save 断言失败）。打桩要打在
#   `which_game_process()` 上 —— 那是 `_running_guard` 真正调的函数。
api_mod.gameproc.is_game_running = lambda *a, **k: False
api_mod.gameproc.which_game_process = lambda *a, **k: ""

client = TestClient(api_mod.app)
passed = 0


class Sandbox:
    """临时沙盒：把 api 的三处全局指到临时目录，退出时无条件还原 + 删目录。

    **三重隔离缺一不可**：
      1. ``api.DATA_DIR``            —— 名字覆盖表 / 档案 / 快照都落在这里
      2. ``api.SETTINGS_PATH``       —— 设置读写的真实文件
      3. ``api.state.translator.cache_path`` + ``.cache`` —— 翻译缓存。
         只改前两项的话，第 3 项仍指向用户真实的 ``translate_cache.json``，
         一条翻译断言就会**清空用户真实的翻译缓存**（2026-10-05 实测踩过）。
    """

    def __enter__(self):
        self.tmp = tempfile.mkdtemp(prefix="d2rl_smoke_")
        atexit.register(shutil.rmtree, self.tmp, ignore_errors=True)
        self._old = (api_mod.DATA_DIR, api_mod.SETTINGS_PATH,
                     api_mod.state.translator.cache,
                     api_mod.state.translator.cache_path)
        api_mod.DATA_DIR = os.path.join(self.tmp, "data")
        api_mod.SETTINGS_PATH = os.path.join(api_mod.DATA_DIR, "settings.json")
        api_mod.state.translator.cache_path = os.path.join(
            self.tmp, "translate_cache.json")
        api_mod.state.translator.cache = {}
        os.makedirs(api_mod.DATA_DIR, exist_ok=True)
        return self.tmp

    def __exit__(self, *exc):
        (api_mod.DATA_DIR, api_mod.SETTINGS_PATH,
         api_mod.state.translator.cache,
         api_mod.state.translator.cache_path) = self._old
        api_mod.state.tabs.clear()
        return False


def ok(label):
    global passed
    passed += 1
    print(f"  [{passed}] {label} OK")


def test_open_and_parse():
    r = client.post("/api/open", params={"path": REAL_TOML})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["fmt"] == "toml", data["fmt"]
    assert data["data"]["entry_count"] == 53, data["data"]["entry_count"]
    groups = data["data"]["groups"]
    assert len(groups) == 9, f"分组数: {len(groups)}"
    first = groups[0]["entries"][0]
    assert first["key"] == "enabled", first
    assert first["vtype"] == "bool", first
    ok(f"打开真实 TOML：9 组 53 项，首项 enabled(bool)")
    return data["tab_id"]


def test_update_value(tab_id):
    tab = client.get(f"/api/tab/{tab_id}").json()
    # 找一个数值项改值
    target = None
    for g in tab["data"]["groups"]:
        for e in g["entries"]:
            if e["key"] == "text_size":
                target = e
                break
    assert target, "未找到 text_size"
    r = client.post(f"/api/tab/{tab_id}/update", json={"idx": target["idx"], "value": "42.0"})
    assert r.status_code == 200, r.text
    ok(f"更新数值 text_size -> 42.0")


def test_undo(tab_id):
    r = client.post(f"/api/tab/{tab_id}/undo")
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True
    ok("撤销操作")


def test_add_delete(tab_id):
    tab = client.get(f"/api/tab/{tab_id}").json()
    at = tab["data"]["groups"][0]["entries"][-1]["idx"] + 1
    r = client.post(f"/api/tab/{tab_id}/add",
                    json={"at_idx": at, "key": "test_new_option", "value": "true",
                          "comment": "test entry"})
    assert r.status_code == 200, r.text
    new_idx = r.json()["new_idx"]
    ok("新增选项 test_new_option=true")
    r = client.post(f"/api/tab/{tab_id}/delete", json={"idx": new_idx})
    assert r.status_code == 200, r.text
    ok("删除刚新增的选项")


def test_writeback(tab_id):
    tab = client.get(f"/api/tab/{tab_id}").json()
    first_idx = tab["data"]["groups"][0]["entries"][0]["idx"]
    r = client.post(f"/api/tab/{tab_id}/writeback",
                    json={"idx": first_idx, "text": "总开关测试"})
    assert r.status_code == 200, r.text
    ok("写回翻译注释「总开关测试」")


def test_save_and_bak():
    # 拷贝到临时目录测保存
    tmp = tempfile.mkdtemp()
    tmp_file = os.path.join(tmp, "test_save.toml")
    shutil.copy2(REAL_TOML, tmp_file)
    r = client.post("/api/open", params={"path": tmp_file})
    tid = r.json()["tab_id"]
    # 找第一个 entry 的 idx 并改值
    tab = client.get(f"/api/tab/{tid}").json()
    first_idx = tab["data"]["groups"][0]["entries"][0]["idx"]
    orig_val = tab["data"]["groups"][0]["entries"][0]["value"]
    new_val = "false" if orig_val == "true" else "true"
    r = client.post(f"/api/tab/{tid}/update", json={"idx": first_idx, "value": new_val})
    assert r.status_code == 200, r.text
    # 保存
    r = client.post(f"/api/tab/{tid}/save")
    assert r.status_code == 200, r.text
    assert os.path.isfile(tmp_file + ".bak"), ".bak 未生成"
    # 验证无损：原文件被改动的只有那一行
    with open(REAL_TOML, encoding="utf-8") as f:
        orig = f.read().splitlines()
    with open(tmp_file, encoding="utf-8") as f:
        saved = f.read().splitlines()
    diffs = [i for i in range(min(len(orig), len(saved)))
             if orig[i] != saved[i]]
    assert len(diffs) == 1, f"应该只有1行差异，实际{len(diffs)}: {diffs[:5]}"
    ok(f"保存无损 + .bak 生成（仅 {len(diffs)} 行差异）")
    shutil.rmtree(tmp, ignore_errors=True)


def test_bak_not_overwritten():
    """`.bak` **已存在则不覆盖** —— 首次保存留原始内容，之后再存也不许改它。

    为什么这条必须单独立一条：它是 `.bak` 语义的**全部意义所在**。
    旧实现是「首次备份、已存在不覆盖」，改成「每次保存都覆盖」语法上照样跑通，
    但每次保存都会把上一次的编辑内容盖掉「原始版本」，`.bak` 就废了 ——
    而**没有任何其他测试做过「保存两次、比对 .bak 内容不变」**（2026-10-05 实测：
    把条件改成 `if os.path.isfile(tab.path):` 后，全仓 481 项依然全绿 = 虚假绿灯）。

    全程在临时沙盒里跑，**绝不碰用户真实文件**（含三重隔离，见 Sandbox）。
    """
    with Sandbox() as tmp:
        work = os.path.join(tmp, "bak_twice.toml")
        shutil.copy2(REAL_TOML, work)
        with open(work, encoding="utf-8") as f:
            original = f.read()          # 原始内容（保存前的文件）

        r = client.post("/api/open", params={"path": work})
        assert r.status_code == 200, r.text
        tid = r.json()["tab_id"]

        def _set_first_entry(val):
            tab = client.get(f"/api/tab/{tid}").json()
            e = tab["data"]["groups"][0]["entries"][0]
            rr = client.post(f"/api/tab/{tid}/update",
                             json={"idx": e["idx"], "value": val})
            assert rr.status_code == 200, rr.text
            return e["idx"]

        # ---- 第一次保存：此时才生成 .bak，内容应等于**原始内容** ----
        v0 = client.get(f"/api/tab/{tid}").json()["data"]["groups"][0]["entries"][0]["value"]
        _set_first_entry("false" if str(v0) == "true" else "true")
        r = client.post(f"/api/tab/{tid}/save")
        assert r.status_code == 200, r.text
        bak = work + ".bak"
        assert os.path.isfile(bak), "第一次保存未生成 .bak"
        with open(bak, encoding="utf-8") as f:
            bak_after_first = f.read()
        assert bak_after_first == original, (
            "第一次保存的 .bak 应等于原始内容"
            f"（原始 {len(original)} 字节 / bak {len(bak_after_first)} 字节）")

        # ---- 第二次保存：改另一个值，.bak 必须**原封不动** ----
        _set_first_entry("111")
        r = client.post(f"/api/tab/{tid}/save")
        assert r.status_code == 200, r.text
        with open(bak, encoding="utf-8") as f:
            bak_after_second = f.read()
        assert bak_after_second == bak_after_first, (
            "第二次保存**覆盖了既有 .bak** —— 这正是要防的语义破坏"
            f"（第一次 {len(bak_after_first)} 字节 → 第二次 {len(bak_after_second)} 字节）")
        assert bak_after_second == original, (
            "第二次保存后 .bak 仍应等于原始内容")
        # 确认第二次保存**确实写进去了**（否则上面两条可能是空转：
        # 压根没改成新值，两次内容当然一样）
        with open(work, encoding="utf-8") as f:
            saved_second = f.read()
        assert saved_second != original, "第二次保存没有写入新内容（断言会空转）"
        client.post(f"/api/tab/{tid}/force-close")
        ok("`.bak` 已存在则不覆盖（连续保存两次，.bak 始终等于原始内容）")


def test_close_tab_409():
    """`/api/tab/{id}/close` 对**有未保存修改**的标签返回 409。

    这条 409 正是前端 `requestCloseTab()` 弹确认框的**触发信号**
    （`app.js` 捕获 409 且文案含「未保存」→ 走 confirmDialog）。
    此前**全仓没有任何测试碰过这个路由**（409 只在 api.py 里出现过），
    意味着「关掉这个拦截」或「改掉 409 的文案」都不会被任何测试发现。
    """
    with Sandbox() as tmp:
        work = os.path.join(tmp, "close409.toml")
        with open(work, "w", encoding="utf-8") as f:
            f.write("[general]\nenabled = true\ncount = 1\n")

        r = client.post("/api/open", params={"path": work})
        assert r.status_code == 200, r.text
        tid = r.json()["tab_id"]

        # 无未保存修改 → 正常关闭
        r = client.post(f"/api/tab/{tid}/close")
        assert r.status_code == 200, f"无改动时应 200，实际 {r.status_code}: {r.text}"
        assert r.json()["ok"] is True
        ok("无未保存修改时 /close 返回 200")

        # 重新打开 + 改动 → 必须 409，且标签仍在（没被关掉）
        r = client.post("/api/open", params={"path": work})
        assert r.status_code == 200, r.text
        tid2 = r.json()["tab_id"]
        tab = client.get(f"/api/tab/{tid2}").json()
        e = tab["data"]["groups"][0]["entries"][0]
        r = client.post(f"/api/tab/{tid2}/update",
                        json={"idx": e["idx"], "value": "false"})
        assert r.status_code == 200, r.text
        assert client.get(f"/api/tab/{tid2}").json()["modified"] is True

        r = client.post(f"/api/tab/{tid2}/close")
        assert r.status_code == 409, (
            f"有未保存修改时 /close 必须 409，实际 {r.status_code}: {r.text}")
        # 409 的文案含「未保存」——前端靠这个子串决定要不要弹确认框
        assert "未保存" in r.text, f"409 文案须含「未保存」（前端据此弹框）：{r.text[:200]}"
        assert tid2 in api_mod.state.tabs, "409 之后标签页不应被关掉"
        # 改动状态必须完好（弹框答「取消」时用户还在编辑现场）
        assert client.get(f"/api/tab/{tid2}").json()["modified"] is True, \
            "409 之后未保存标记丢了"
        ok("有未保存修改时 /close 返回 409（标签保留、改动不丢、文案含「未保存」）")

        # 存档后即可正常关闭（证明 409 的判定依据确实是 modified）
        r = client.post(f"/api/tab/{tid2}/save")
        assert r.status_code == 200, r.text
        r = client.post(f"/api/tab/{tid2}/close")
        assert r.status_code == 200, f"存档后 /close 应 200，实际 {r.status_code}: {r.text}"
        ok("存档后 /close 恢复 200（409 的判定依据确实是 modified）")


def build_sandbox_game(root):
    """在沙盒里造一个可用的游戏目录（供 test_plugins / test_validate_root 用）。

    ⚠️ 2026-10-06：原先这两个用例把 `d2r_root` 设成用户真实游戏目录
    `H:\\gamess\\D2r3.29777\\d2rloader`。用户已清空该目录 →
    「插件数为 0」断言失败；而在别人机器上该路径根本不存在，同样失败。
    **测试必须自建游戏目录**，不依赖任何用户路径。
    """
    game = os.path.join(root, "game")
    os.makedirs(os.path.join(game, "d2rloader", "config"), exist_ok=True)
    os.makedirs(os.path.join(game, "d2rloader", "plugins"), exist_ok=True)
    for name, data in (("D2RLoader.exe", b"MZ loader"),
                       ("D2RCore.dll", b"MZ core"),
                       ("d2rloader.mpq", b"MPQ core")):
        with open(os.path.join(game, name), "wb") as f:
            f.write(data)
    with open(os.path.join(game, "d2rloader", "config", "d2rloader.toml"),
              "w", encoding="utf-8") as f:
        f.write("# D2RLoader 设置\n[general]\nlanguage = \"zhCN\"\n")
    for nm, blob in (("d2rl-charm-inv.dll", b"MZ charm"),
                     ("d2rl-charm-inv.mpq", b"MPQ charm"),
                     ("d2rl-mapsense", b"MZ mapsense-disabled")):
        with open(os.path.join(game, "d2rloader", "plugins", nm), "wb") as f:
            f.write(blob)
    return game


def test_plugins(game_dir):
    # 设D2R 根目录（沙盒自建，非用户目录）
    client.post("/api/settings", json={"settings": {"game_dir": game_dir}})
    r = client.get("/api/plugins")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["configured"] is True, data
    assert data["stats"]["total"] > 0, "插件数为0"
    assert data["stats"]["enabled"] + data["stats"]["disabled"] == data["stats"]["total"]
    ok(f"插件扫描：共 {data['stats']['total']} 个，已启用 {data['stats']['enabled']} 个")
    # 2026-10-11（恢复插件管理页）：载荷必须带 **version** 字段（PE FileVersion）。
    # 沙盒里是假 dll（无版本资源）→ 值应为 None，但**键必须存在** ——
    # 不然前端「版本」列永远空白且无线索（键缺失时 JS 读 undefined 也是空白）。
    assert all("version" in p for p in data["plugins"]), \
        f"插件载荷缺 version 字段：{data['plugins'][:2]}"
    assert all(p["version"] is None for p in data["plugins"]), \
        "假 dll 不该读出版本（读出来了说明测试串了真文件）"
    ok(f"插件载荷带 version 字段（{len(data['plugins'])} 个假 dll 均为 None，符合预期）")
    # 真实 PE 正例：python.exe 自带 FileVersion 资源 → 必须读得出来。
    # 这条防 read_file_version 整个坏掉（坏掉了上面那条 None 也恒过）。
    import sys
    from configview.versioning import read_file_version
    v = read_file_version(sys.executable)
    assert v, f"read_file_version 连自带版本资源的 {sys.executable} 都读不出"
    ok(f"read_file_version 真实 PE 正例：python.exe → {v}")


def test_settings():
    r = client.get("/api/settings")
    assert r.status_code == 200, r.text
    s = r.json()
    assert "engine" in s
    assert "baidu_appid" in s
    ok(f"设置获取（engine={s['engine']}）")


def test_validate_root(game_dir):
    r = client.post("/api/settings/validate-root",
                    params={"root": game_dir})
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True, r.text
    r = client.post("/api/settings/validate-root",
                    params={"root": "C:/nonexistent"})
    assert r.json()["ok"] is False
    ok("根目录校验（有效/无效）")


def test_static_index():
    r = client.get("/")
    assert r.status_code == 200, r.status_code
    assert "<html" in r.text.lower(), "首页不是 HTML"
    for path in ("/css/style.css", "/js/app.js", "/js/plugins.js", "/js/editor.js"):
        rr = client.get(path)
        assert rr.status_code == 200, f"{path} -> {rr.status_code}"
        assert len(rr.text) > 500, f"{path} 内容过短（{len(rr.text)} 字节）"
    ok("静态资源可访问（index.html + css + 3 个 js 均 200）")


if __name__ == "__main__":
    print("=== W1 后端 API 冒烟测试 ===")
    with Sandbox() as tmp:
        # 沙盒自建游戏目录：不依赖任何用户路径（2026-10-06 起）
        game_dir = build_sandbox_game(tmp)
        tab_id = test_open_and_parse()
        test_update_value(tab_id)
        test_undo(tab_id)          # 必须紧跟 update_value：undo 撤销的是上一步编辑
        test_add_delete(tab_id)
        test_writeback(tab_id)
        test_save_and_bak()
        test_bak_not_overwritten()
        test_close_tab_409()
        test_plugins(game_dir)
        test_settings()
        test_validate_root(game_dir)
        test_static_index()
    # 17 = ok() 的调用次数（不是测试函数个数）：
    # 11（原有）+ 1（.bak 不覆盖）+ 3（/close 的 200/409/存档后 200）
    # + 2（2026-10-11：插件载荷 version 字段 + read_file_version 真 PE 正例）
    print(f"\n{passed}/17 passed")
    sys.exit(0 if passed == 17 else 1)
