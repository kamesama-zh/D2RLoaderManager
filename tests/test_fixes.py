# -*- coding: utf-8 -*-
"""修复批次测试（2026-09-19 / P0 批次）。

覆盖：
1. paths 数据目录：打包态落 %APPDATA%\ConfigView，不再写进 _MEIPASS
2. 设置写入错误会 400，而不是静默吞掉
3. WebSocket 翻译链路可跑通（asyncio 缺失曾是致命 bug）——无密钥时正确回 engine 错误
4. 编辑器改选项名 / 改注释 / 撤销
5. 数组值改动能入库（此前只改内存不提交）
6. 添加插件 probe → 应用，不再产生重复副本
7. 前端契约：selectTab 必须注入 tab_id（P0-6 回归守卫）
8. 另存为 / 撤销栈按内容指纹去重 / 清空翻译缓存
运行：.venv/Scripts/python.exe tests/test_fixes.py
"""
import json
import os
import re
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient  # noqa: E402
from web import api  # noqa: E402
from configview import paths as app_paths  # noqa: E402

PASS = []
FAIL = []


def ok(msg):
    PASS.append(msg)
    print("PASS", msg)


def fail(msg):
    FAIL.append(msg)
    print("FAIL", msg)


def check(cond, msg):
    (ok if cond else fail)(msg)


# ★ 免得环境里游戏/loader 恰好在跑导致写操作全被 409 拦下
#   （实测 2026-10-07：改名保留那项因 409 拿不到文件而崩）。
#   `_running_guard` 调 `which_game_process()`，打桩要打在它上面。
api.gameproc.is_game_running = lambda *a, **k: False
api.gameproc.which_game_process = lambda *a, **k: ""
client = TestClient(api.app)
TMP = tempfile.mkdtemp(prefix="cvfix_")


def _w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def sandbox_game():
    """假游戏根目录（`<TMP>/game`）——配合 sandbox_root() 一起用。"""
    return os.path.join(TMP, "game")


def sandbox_root():
    """造一个假的 **游戏目录** 下的 D2RLoader 目录：`game/d2rloader/{plugins,config}`。

    ★ 为什么要带外层 `game`：`state.game_root()` 的取值顺序是
      `game_dir → d2r_root`，而 scope 是由 `discover(game)` 生成的。
      只造一个孤立的 `plugins/config` 目录并把 `d2r_root` 指过去时，
      一旦开发机的 `game_dir` 指向真实游戏目录，这两个设置就都不起作用 ——
      测试会直接写进**玩家的真实插件目录**（2026-11-01 实测：本机 plugins/
      里躺了 20 个 `alpha/gamma (1..9).dll` 假 DLL，全是本文件造的）。
      所以：结构做全，且调用方必须把 `game_dir` 指到这里。
    """
    root = os.path.join(sandbox_game(), "d2rloader")
    pdir = os.path.join(root, "plugins")
    cdir = os.path.join(root, "config")
    os.makedirs(pdir, exist_ok=True)
    os.makedirs(cdir, exist_ok=True)
    for name in ("alpha.dll", "beta.dll"):
        with open(os.path.join(pdir, name), "wb") as f:
            f.write(b"MZ" + name.encode())
    with open(os.path.join(pdir, "alpha.mpq"), "wb") as f:
        f.write(b"MPQ")
    with open(os.path.join(cdir, "alpha.toml"), "w", encoding="utf-8") as f:
        f.write("[general]\nenabled = true\n")
    return root


# ---------- 1. 数据目录 ----------
def test_paths():
    real_data = app_paths.data_dir()
    check(os.path.isabs(real_data), f"[1] data_dir 是绝对路径：{real_data}")
    check(app_paths.data_path("settings.json").endswith("settings.json"),
          "[1] data_path 拼接正确")

    # 模拟打包态：frozen + _MEIPASS 指向临时目录，数据目录必须离开该临时目录
    # 同时把 %APPDATA% 也指向临时目录 —— 否则这个测试会去动真实用户数据
    old = (getattr(sys, "frozen", None), getattr(sys, "_MEIPASS", None),
           os.environ.get("APPDATA"))
    sys.frozen = True
    sys._MEIPASS = os.path.join(TMP, "_MEI_fake")
    os.makedirs(sys._MEIPASS, exist_ok=True)
    fake_appdata = os.path.join(TMP, "appdata")
    os.makedirs(fake_appdata, exist_ok=True)
    os.environ["APPDATA"] = fake_appdata
    try:
        d = app_paths.data_dir()
        check(sys._MEIPASS not in d,
              f"[1] 打包态数据目录不在 _MEIPASS 内：{d}")
        check(app_paths.APP_NAME in d, f"[1] 打包态数据目录含应用名：{d}")
        check(os.path.dirname(os.path.abspath(d)) == os.path.abspath(fake_appdata),
              f"[1] 数据目录就在 %APPDATA% 下：{d}")

        # 迁移 A：改名前的旧数据目录 %APPDATA%\ConfigView → 新目录（D2）
        legacy_dir = os.path.join(fake_appdata, "ConfigView")
        os.makedirs(os.path.join(legacy_dir, "versions", "1.3.1-beta"), exist_ok=True)
        _w(os.path.join(legacy_dir, "settings.json"), '{"d2r_root": "H:/old"}')
        _w(os.path.join(legacy_dir, "versions", "1.3.1-beta", "manifest.json"), "{}")
        os.makedirs(os.path.join(legacy_dir, "snapshots", "global"), exist_ok=True)
        moved = app_paths.migrate_legacy()
        check("settings.json" in moved, f"[1] 改名迁移带走 settings.json：{moved}")
        check("versions/" in moved, f"[1] 改名迁移带走档案目录：{moved}")
        check("snapshots/" in moved, f"[1] 改名迁移带走快照目录：{moved}")
        check(os.path.isfile(os.path.join(d, "settings.json")),
              "[1] 迁移后设置落在新目录")
        check(os.path.isfile(os.path.join(d, "versions", "1.3.1-beta", "manifest.json")),
              "[1] 迁移后档案目录内容完整")
        check(os.path.isfile(os.path.join(legacy_dir, "settings.json")),
              "[1] 迁移是复制，旧目录未被破坏")

        # 迁移 B：旧数据文件散落在 exe 旁边（v1 bug 遗留）→ 搬到数据目录
        legacy = os.path.join(app_paths.exe_dir(), "translate_cache.json")
        marker = '{"migrated": true}'
        _w(legacy, marker)
        target = app_paths.data_path("translate_cache.json")
        existed = os.path.isfile(target)
        if not existed:
            moved2 = app_paths.migrate_legacy()
            check("translate_cache.json" in moved2, f"[1] 旧数据文件被迁移：{moved2}")
            check(json.load(open(target, encoding="utf-8")).get("migrated") is True,
                  "[1] 迁移内容正确")
            os.remove(target)
        else:
            ok("[1] 目标已存在，跳过散落文件迁移断言")
        os.remove(legacy)
    finally:
        if old[0] is None:
            del sys.frozen
        else:
            sys.frozen = old[0]
        if old[1] is None:
            del sys._MEIPASS
        else:
            sys._MEIPASS = old[1]
        if old[2] is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = old[2]


# ---------- 2. 设置持久化 ----------
def test_settings_persist():
    saved_path = api.SETTINGS_PATH
    tmp_settings = os.path.join(TMP, "settings.json")
    api.SETTINGS_PATH = tmp_settings
    try:
        r = client.post("/api/settings", json={"settings": {"d2r_root": "X:\\fake\\d2rloader",
                                                            "engine": "ai"}})
        check(r.status_code == 200, "[2] 保存设置返回 200")
        check(os.path.isfile(tmp_settings), "[2] 设置写入到指定数据文件")
        data = json.load(open(tmp_settings, encoding="utf-8"))
        check(data.get("d2r_root") == "X:\\fake\\d2rloader", "[2] 目录已落盘")
        # 密钥留空时必须保留旧值，不能被清空
        api.state.settings["baidu_secret"] = "SECRET123"
        client.post("/api/settings", json={"settings": {"baidu_appid": "APP"}})
        data = json.load(open(tmp_settings, encoding="utf-8"))
        check(data.get("baidu_secret") == "SECRET123", "[2] 密钥留空时保留原值")
    finally:
        api.SETTINGS_PATH = saved_path


# ---------- 3. WebSocket 翻译 ----------
def test_ws_translate():
    # asyncio 必须可用（此前 api.py 漏 import，翻译链路必崩）
    check(hasattr(api, "asyncio"), "[3] api 模块已导入 asyncio")

    api.state.settings["engine"] = "baidu"
    api.state.settings["baidu_appid"] = ""
    api.state.settings["baidu_secret"] = ""
    api.state.translator.settings = api.state.settings

    uniq = "zzz-fix-test-%d" % os.getpid()
    with client.websocket_connect("/ws/translate") as ws:
        ws.send_json({"tab_id": None, "texts": [uniq], "entries": []})
        msg = ws.receive_json()
    check(msg.get("type") == "error", f"[3] 无密钥时返回 error（实际 {msg.get('type')}）")
    check(msg.get("kind") == "engine",
          f"[3] 错误分类为 engine（实际 {msg.get('kind')}）→ 说明不是 NameError")
    check("未配置" in (msg.get("msg") or ""), f"[3] 错误文案可读：{msg.get('msg')}")


# ---------- 4. 编辑选项名 / 注释 ----------
def test_edit_and_undo():
    src = r"H:\gamess\D2r3.29777\d2rloader\config\ruffneckk-floating-damage.toml"
    if not os.path.isfile(src):
        ok("[4] 真实样例不存在，跳过编辑测试")
        return
    work = os.path.join(TMP, "edit.toml")
    shutil.copy2(src, work)
    r = client.post("/api/open", params={"path": work})
    tid = r.json()["tab_id"]
    data = r.json()["data"]

    entry = None
    for g in data["groups"]:
        for e in g["entries"]:
            if e["key"] == "text_size":
                entry = e
    check(entry is not None, "[4] 找到 text_size 选项")
    if entry is None:
        return
    idx = entry["idx"]
    old_comment = entry["comment"]

    r = client.post(f"/api/tab/{tid}/edit",
                    json={"idx": idx, "key": "text_size_renamed",
                          "comment": "字号（测试改写）\n第二行说明"})
    check(r.status_code == 200, "[4] edit 接口 200")
    new_data = r.json()["data"]
    keys = [e["key"] for g in new_data["groups"] for e in g["entries"]]
    check("text_size_renamed" in keys, "[4] 选项名已改写")
    got = None
    for g in new_data["groups"]:
        for e in g["entries"]:
            if e["key"] == "text_size_renamed":
                got = e
    check(got and got["comment"].startswith("字号（测试改写）"), "[4] 注释已改写")
    check(got and "第二行说明" in got["comment"], "[4] 多行注释写入")

    # 撤销应完整还原
    r = client.post(f"/api/tab/{tid}/undo")
    check(r.status_code == 200 and r.json()["ok"], "[4] 撤销成功")
    back = r.json()["data"]
    got2 = None
    for g in back["groups"]:
        for e in g["entries"]:
            if e["key"] == "text_size":
                got2 = e
    check(got2 is not None, "[4] 撤销后选项名还原")
    check(got2 and got2["comment"] == old_comment, "[4] 撤销后注释还原")

    # 落盘无损：除改动外无差异
    r = client.post(f"/api/tab/{tid}/save")
    check(r.status_code == 200, "[4] 保存成功")
    orig_lines = open(src, encoding="utf-8").read().splitlines()
    now_lines = open(work, encoding="utf-8").read().splitlines()
    check(len(orig_lines) == len(now_lines),
          f"[4] 行数不变（{len(orig_lines)} vs {len(now_lines)}）")


# ---------- 5. 数组值入库 ----------
def test_array_commit():
    work = os.path.join(TMP, "arr.toml")
    with open(work, "w", encoding="utf-8") as f:
        f.write("[colors]\nnormal = [0.92, 0.92, 0.88, 1.0]\n")
    r = client.post("/api/open", params={"path": work})
    tid = r.json()["tab_id"]
    entry = r.json()["data"]["groups"][0]["entries"][0]
    check(entry["vtype"] == "array", "[5] 识别为数组")
    r = client.post(f"/api/tab/{tid}/update",
                    json={"idx": entry["idx"], "items": ["1.0", "0.0", "0.0", "1.0"]})
    check(r.status_code == 200, "[5] 数组更新 200")
    client.post(f"/api/tab/{tid}/save")
    text = open(work, encoding="utf-8").read()
    check("normal = [1.0, 0.0, 0.0, 1.0]" in text, f"[5] 数组改动已落盘：{text.strip()}")


# ---------- 6. 添加插件：probe 不落盘、应用后无重复副本 ----------
def test_plugin_add_flow():
    root = sandbox_root()
    # game_dir 必须指向假游戏根：只设 d2r_root 会被真实 game_dir 盖掉
    _gd_before = api.state.settings.get("game_dir")
    api.state.settings["game_dir"] = sandbox_game()
    api.state.settings["d2r_root"] = ""
    # ★ `/api/plugins/add-paths` 用 `state.get_pm(scope)` 定位目录，scope 取
    #   `settings["current_scope"]`。前面的用例可能把它切到某个模组，那样
    #   插件就被写进 `Mods/<名>/d2rloader/plugins` 而不是本用例的沙盒 ——
    #   表现为「冲突清单不对 / 文件没新增」（单独跑通过、全量跑必红，2026-11-01 实测）。
    _scope_before = api.state.settings.get("current_scope")
    api.state.settings["current_scope"] = "global"
    # ★★ 必须同时把 game_dir 清空。`game_root()` 的取值顺序是
    #    game_dir → d2r_root，只要 game_dir 指向真实游戏目录（开发机上就是），
    #    这里设的 d2r_root 一点用都没有 —— 插件会被写进**玩家的真实插件目录**。
    #    2026-11-01 实测：本机 plugins/ 里躺了 20 个假 DLL（alpha/gamma (1..9)），
    #    全是这个用例造的。测试必须只碰沙盒。
    api.state._pm_cache.clear()

    incoming = os.path.join(TMP, "incoming")
    os.makedirs(incoming, exist_ok=True)
    newname = os.path.join(incoming, "gamma.dll")     # 不冲突
    dupname = os.path.join(incoming, "alpha.dll")     # 与已有同名
    with open(newname, "wb") as f:
        f.write(b"MZ-gamma")
    with open(dupname, "wb") as f:
        f.write(b"MZ-alpha-new")

    pdir = os.path.join(root, "plugins")
    before = set(os.listdir(pdir))

    # probe：只报冲突，不得改动任何文件
    r = client.post("/api/plugins/add-paths",
                    json={"paths": [newname, dupname], "mode": "probe"})
    check(r.status_code == 200, "[6] probe 返回 200")
    body = r.json()
    check(body["conflicts"] == ["alpha.dll"],
          f"[6] 冲突清单正确：{body['conflicts']}")
    check(set(os.listdir(pdir)) == before, "[6] probe 未改动 plugins/ 目录")

    # 应用 rename：冲突改名保留，非冲突项正常加入，且不得产生额外副本
    r = client.post("/api/plugins/add-paths",
                    json={"paths": [newname, dupname], "mode": "rename"})
    after = set(os.listdir(pdir))
    check("gamma.dll" in after, "[6] 非冲突插件已加入")
    check("alpha (1).dll" in after, "[6] 冲突插件改名保留")
    check("gamma (1).dll" not in after, "[6] 非冲突项未被复制出多余副本")
    check(len(after) == len(before) + 2,
          f"[6] 净增文件数正确：{len(before)} → {len(after)}")
    check(open(os.path.join(pdir, "alpha (1).dll"), "rb").read() == b"MZ-alpha-new",
          "[6] 改名文件内容为新文件")

    # 再跑一次 probe，冲突应包含新加入的两个
    r = client.post("/api/plugins/add-paths",
                    json={"paths": [newname], "mode": "probe"})
    check(r.json()["conflicts"] == ["gamma.dll"], "[6] 二次 probe 反映最新目录状态")

    # skip 模式：不覆盖已有
    content_before = open(os.path.join(pdir, "gamma.dll"), "rb").read()
    r = client.post("/api/plugins/add-paths",
                    json={"paths": [newname], "mode": "skip"})
    check(open(os.path.join(pdir, "gamma.dll"), "rb").read() == content_before,
          "[6] skip 模式未覆盖")

    # ★ 归位放在**函数最末尾**：本函数有 4 次插件写入（probe / rename / probe /
    #   skip），归位一旦夹在中间，后面的步骤就会用回真实 game_dir ——
    #   断言看起来还会「通过」，但假 DLL 已经落进玩家的 plugins 目录
    #   （2026-11-01 实测：本机 plugins 里出现过 alpha/gamma 各 10 个）。
    if _scope_before is None:
        api.state.settings.pop("current_scope", None)
    else:
        api.state.settings["current_scope"] = _scope_before
    api.state.settings["game_dir"] = _gd_before or ""
    api.state._pm_cache.clear()


# ---------- 7. 插件摘要接口在无密钥时静默降级 ----------
def test_summaries_graceful():
    root = sandbox_root()
    _gd2 = api.state.settings.get("game_dir")
    api.state.settings["game_dir"] = sandbox_game()
    api.state.settings["d2r_root"] = ""
    api.state.settings["baidu_appid"] = ""
    api.state.settings["baidu_secret"] = ""
    api.state._pm_cache.clear()
    r = client.get("/api/plugins/summaries")
    check(r.status_code == 200, "[7] 摘要接口 200")
    body = r.json()
    check("error" in body, "[7] 无密钥时返回 error 字段而非 500")
    check(body["summaries"] == {}, "[7] 无翻译结果时返回空字典")
    api.state.settings["game_dir"] = _gd2 or ""


# ---------- 8. 真实 uvicorn 上的 WebSocket 端到端 ----------
def test_ws_real_server():
    """TestClient 走的是内存传输，测不出 uvicorn 是否具备 WS 实现。
    这里起真实服务器 + 真实 WS 客户端，确保打包后翻译链路可用。"""
    import socket
    import threading
    import time

    try:
        import websockets
        from websockets.sync.client import connect as ws_connect
    except Exception as e:
        fail(f"[8] 缺少 websockets 库，无法端到端验证：{e}")
        return

    import uvicorn

    port = 17311
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", port)) == 0:
            ok("[8] 端口被占用，跳过真实服务器测试")
            return

    server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=port,
                                           log_level="error", access_log=False,
                                           log_config=None))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(60):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                break
        time.sleep(0.1)

    uniq = "ws-e2e-%d" % os.getpid()
    try:
        with ws_connect(f"ws://127.0.0.1:{port}/ws/translate",
                        open_timeout=10) as ws:
            ws.send(json.dumps({"tab_id": None, "texts": [uniq], "entries": []}))
            msg = json.loads(ws.recv(timeout=15))
        check(msg.get("type") == "error" and msg.get("kind") == "engine",
              f"[8] 真实服务器 WS 可用，返回 engine 错误：{msg.get('msg')}")
    except Exception as e:
        fail(f"[8] 真实服务器 WS 连接失败：{type(e).__name__}: {e}")
    finally:
        server.should_exit = True


def test_save_as_undo_dedup_cache():
    """另存为 / 撤销栈去重 / 清空翻译缓存。"""
    work = os.path.join(TMP, "sa_src.toml")
    with open(work, "w", encoding="utf-8") as f:
        f.write("[general]\nenabled = true\ncount = 1\n")
    r = client.post("/api/open", params={"path": work})
    tid = r.json()["tab_id"]
    entries = {e["key"]: e for g in r.json()["data"]["groups"] for e in g["entries"]}
    idx = entries["count"]["idx"]

    def cur_val():
        tab = client.get(f"/api/tab/{tid}").json()
        for g in tab["data"]["groups"]:
            for e in g["entries"]:
                if e["key"] == "count":
                    return str(e["value"])
        return None

    # --- A) 同值重复提交不应膨胀撤销栈 ---
    client.post(f"/api/tab/{tid}/update", json={"idx": idx, "value": "1"})
    base = len(api.state.tabs[tid].undo_stack)
    check(base == 1, f"[10] 首次改动产生 1 个撤销快照（实际 {base}）")
    for _ in range(3):
        client.post(f"/api/tab/{tid}/update", json={"idx": idx, "value": "1"})
    check(len(api.state.tabs[tid].undo_stack) == base,
          "[10] 同值重复提交不再新增撤销快照")

    # --- B) 真实改动可逐步撤销 ---
    client.post(f"/api/tab/{tid}/update", json={"idx": idx, "value": "2"})
    check(len(api.state.tabs[tid].undo_stack) == base,
          "[10] 由同值状态改到新值不产生冗余快照（撤销目标已存在）")
    client.post(f"/api/tab/{tid}/update", json={"idx": idx, "value": "3"})
    check(len(api.state.tabs[tid].undo_stack) == base + 1,
          "[10] 再次真实改动产生新撤销快照")
    check(cur_val() == "3", f"[10] 当前值已更新为 3（实际 {cur_val()}）")
    client.post(f"/api/tab/{tid}/undo")
    check(cur_val() == "2", f"[10] 撤销一步回到 2（实际 {cur_val()}）")
    client.post(f"/api/tab/{tid}/undo")
    check(cur_val() == "1", f"[10] 再撤销回到 1（实际 {cur_val()}）")

    # --- 另存为 ---
    client.post(f"/api/tab/{tid}/update", json={"idx": idx, "value": "42"})
    dst = os.path.join(TMP, "sa_dst.toml")
    r = client.post(f"/api/tab/{tid}/save-as", json={"path": dst})
    check(r.status_code == 200 and r.json()["ok"], "[10] 另存为 200")
    check(os.path.isfile(dst), "[10] 另存为目标文件已生成")
    check("count = 42" in open(dst, encoding="utf-8").read(), "[10] 另存内容含最新改动")
    check(r.json()["name"] == "sa_dst.toml", "[10] 标签页名称切换为新文件")
    check(api.state.tabs[tid].path == dst, "[10] 标签页路径切换为新文件")
    check(api.state.tabs[tid].modified is False, "[10] 另存后未保存标记清空")
    check(not os.path.exists(dst + ".bak"), "[10] 新文件不产生 .bak")

    r = client.post(f"/api/tab/{tid}/save-as",
                    json={"path": os.path.join(TMP, "no_such_dir", "x.toml")})
    check(r.status_code == 400, "[10] 目标目录不存在返回 400")

    r = client.post(f"/api/tab/{tid}/save-as", json={"path": "   "})
    check(r.status_code == 400, "[10] 空路径返回 400")

    other = os.path.join(TMP, "sa_over.toml")
    with open(other, "w", encoding="utf-8") as f:
        f.write("old content\n")
    r = client.post(f"/api/tab/{tid}/save-as", json={"path": other})
    check(r.status_code == 200, "[10] 覆写已有文件 200")
    check(os.path.isfile(other + ".bak"), "[10] 覆写前生成 .bak 备份")

    # --- 清空翻译缓存（重定向到临时文件，不碰真实缓存）---
    real_cache, real_path = api.state.translator.cache, api.state.translator.cache_path
    api.state.translator.cache = {"k": "v"}
    api.state.translator.cache_path = os.path.join(TMP, "tcache.json")
    try:
        r = client.post("/api/cache/clear")
        check(r.status_code == 200 and r.json()["ok"], "[10] 清空翻译缓存 200")
        check(api.state.translator.cache == {}, "[10] 内存翻译缓存已清空")
    finally:
        api.state.translator.cache, api.state.translator.cache_path = real_cache, real_path


def test_has_unsaved_guard():
    """窗口关闭前的未保存拦截：其判定数据源必须准确（P1-14）。"""
    from web import app as webapp

    for tid in list(api.state.tabs):
        api.state.close_tab(tid)
    na = webapp.NativeApi()
    check(na.has_unsaved() is False, "[11] 无标签时 has_unsaved=False")

    work = os.path.join(TMP, "unsaved.toml")
    with open(work, "w", encoding="utf-8") as f:
        f.write("[general]\nenabled = true\n")
    # open_tab 返回三元组 (tab_id, tab, reused) —— 第三个是 2026-10-07 新增的
    # 「这个文件是不是本来就开着」。这里显式传 reuse=False，因为这条断言
    # 要的就是**新建**一个干净 tab 来测 has_unsaved。
    tid, tab, _reused = api.state.open_tab(work, reuse=False)
    tab.modified = False
    check(na.has_unsaved() is False, "[11] 无未保存修改时 has_unsaved=False")
    tab.modified = True
    check(na.has_unsaved() is True,
          "[11] 有未保存修改时 has_unsaved=True（窗口关闭拦截生效）")
    api.state.close_tab(tid)
    check(na.has_unsaved() is False, "[11] 关闭后恢复 has_unsaved=False")


def test_frontend_contract():
    """前端契约：编辑器写操作全部依赖 Editor.currentData.tab_id。

    P0-6 复盘：selectTab 曾用 getTab 的返回体直接 render，缺 tab_id，
    导致编辑器 9 处写操作全打到 /api/tab/undefined/* → 404 被吞。
    这里做静态守卫，防止回归。
    """
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    js_dir = os.path.join(root, "web", "static", "js")
    app_js = open(os.path.join(js_dir, "app.js"), encoding="utf-8").read()
    editor_js = open(os.path.join(js_dir, "editor.js"), encoding="utf-8").read()

    m = re.search(r"async function selectTab\((\w+)\)\s*\{(.*?)\n\}", app_js, re.S)
    check(bool(m) and "tab_id" in m.group(2),
          "[9] selectTab 向 Editor.render 注入 tab_id")

    calls = re.findall(r"Editor\.render\(([^;]*?)\);", app_js, re.S)
    bad = [c.strip() for c in calls if "tab_id" not in c]
    check(bool(calls) and not bad,
          f"[9] 所有 Editor.render 调用点均带 tab_id（共 {len(calls)} 处，缺: {bad}）")

    check('onblur="Editor.commitArray(' in editor_js and "dirtyArrays" in editor_js,
          "[9] 数组输入框挂 onblur 提交 + dirtyArrays 标记")

    # 静态资源必须与 index.html 引用一致（打包时容易漏）
    static = os.path.join(root, "web", "static")
    html = open(os.path.join(static, "index.html"), encoding="utf-8").read()
    refs = re.findall(r'(?:src|href)="(/[^"]+)"', html)
    missing = [r for r in refs if not os.path.isfile(os.path.join(static, r.lstrip("/")))]
    check(not missing, f"[9] index.html 引用的静态资源均存在（缺: {missing}）")


def test_no_bare_module_calls():
    """静态守卫：`api.py` 里对 `gameproc` 那几个函数的调用**必须带模块前缀**。

    ★ 2026-10-18 实测事故：`if which_game_process():` 少写了 `gameproc.` ——
      于是每次点「迁移到新位置」都抛 `NameError` → FastAPI 返回纯文本 500
      （用户截图：`迁移失败：Internal Server Error`），
      而**没有任何测试覆盖过那个端点**，缺陷一直活着。
      pyflakes/pylint 这类工具项目里没跑；那就用一条 10 行的正则守卫补上。
    """
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(root, "web", "api.py"), encoding="utf-8").read()
    # ★ 先**去掉注释**再扫 —— 否则注释里提到 `which_game_process()` 就会假红
    #   （本项目老坑：静态守卫被注释里的代码字样骗到，见经验第 31 节同一类）。
    #   用 tokenize 把注释字符替换成空格：长度与行号都不变，报告位置仍然准。
    import io as _io
    import tokenize as _tk
    lines = src.splitlines(keepends=True)
    starts = [0]
    for _ln in lines:
        starts.append(starts[-1] + len(_ln))
    buf = list(src)
    try:
        for tok in _tk.generate_tokens(_io.StringIO(src).readline):
            if tok.type != _tk.COMMENT:
                continue
            (sr, sc), (er, ec) = tok.start, tok.end
            for r in range(sr, er + 1):
                b = starts[r - 1]
                c0 = sc if r == sr else 0
                c1 = ec if r == er else len(lines[r - 1].rstrip("\r\n"))
                for i in range(b + c0, b + c1):
                    buf[i] = " "
    except Exception:                       # noqa: BLE001  tokenize 失败就别拦着
        pass
    code = "".join(buf)

    names = ("which_game_process", "is_game_running", "assert_not_running",
             "list_game_processes", "terminate_game_processes",
             "last_error")
    bare = []
    for m in re.finditer(r"(?<![\w.])(%s)\s*\(" % "|".join(names), code):
        start = max(0, m.start() - 9)
        if code[start:m.start()].endswith("gameproc."):
            continue                        # 正确写法：gameproc.xxx(
        line = code[:m.start()].count("\n") + 1
        bare.append("%s（第 %d 行）" % (m.group(1), line))
    check(not bare,
          "[9] api.py 里对 gameproc 函数的调用都带 `gameproc.` 前缀（裸调用会 NameError→500）：%s"
          % (bare or "无"))


def main():
    test_paths()
    test_no_bare_module_calls()
    test_settings_persist()
    test_ws_translate()
    test_edit_and_undo()
    test_array_commit()
    test_plugin_add_flow()
    test_summaries_graceful()
    test_ws_real_server()
    test_save_as_undo_dedup_cache()
    test_has_unsaved_guard()
    test_frontend_contract()
    total = len(PASS) + len(FAIL)
    print(f"\n{len(PASS)}/{total} passed")
    if FAIL:
        print("失败项：")
        for f in FAIL:
            print("  -", f)
        return 1
    return 0


if __name__ == "__main__":
    code = main()
    shutil.rmtree(TMP, ignore_errors=True)
    # 还原测试改动，避免污染真实设置
    api.state.reload()
    sys.exit(code)
