# -*- coding: utf-8 -*-
"""Hub 融合 P3 测试：`/api/hub/install`（下载 → 校验 → 解压 → 入库）+ 三条红线。

**全程不联网**：`api.HUB_CLIENT_STUB` 注入假客户端；假客户端自己写 zip 字节，
并像真客户端一样校验 sha256。

三条红线（可行性分析 §4.4）各有断言：
  ① **旧版可回滚**：`mode=replace` 之后旧条目**仍在库里、文件逐字节不变**；
  ② **不覆盖用户改过的配置**：用户改过的 config 文件在替换后内容不变；
  ③ **不越界写**：不启用时，库里之外（游戏目录）**一个文件都不许新增**。

运行：.venv/Scripts/python.exe tests/test_hub_p3.py
"""
import atexit
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import zipfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from fastapi.testclient import TestClient  # noqa: E402

from web import api  # noqa: E402
from configview import hub_client as H  # noqa: E402
from configview import plugin_library as lib_mod  # noqa: E402

ROOT = tempfile.mkdtemp(prefix="d2rl_hub_p3_")
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)
client = TestClient(api.app, raise_server_exceptions=False)


def w(path, text, mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if mode == "wb":
        with open(path, "wb") as f:
            f.write(text if isinstance(text, bytes) else text.encode("utf-8"))
    else:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    return path


def snap(d):
    """目录里的文件名（不存在 → 空列表；不抛）。"""
    if not os.path.isdir(d):
        return []
    return sorted(f for f in os.listdir(d)
                  if os.path.isfile(os.path.join(d, f)))


def build_game():
    game = os.path.join(ROOT, "game")
    dl = os.path.join(game, "d2rloader")
    for sub in ("plugins", "config", "patches", "logs"):
        os.makedirs(os.path.join(dl, sub), exist_ok=True)
    for n in ("D2RLoader.exe", "D2RCore.dll", "d2rloader.mpq"):
        w(os.path.join(game, n), "MZ fake loader")
    w(os.path.join(dl, "d2rloader.toml"), "[general]\n")
    return game, dl


def make_zip(dll_payload, with_config=True):
    """造一个「本体 + 配置 + README」的插件包（与真包结构一致）。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("d2rl-hubdemo.dll", dll_payload)
        if with_config:
            z.writestr("d2rl-hubdemo.toml", "[opt]\nvalue = 1\n")
        z.writestr("README.md", "# hub demo\n")
    data = buf.getvalue()
    return data, hashlib.sha256(data).hexdigest()


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        h.update(f.read())
    return h.hexdigest()


class FakeHub(object):
    """假 hub 客户端：`plugin_detail` 给出版本信息，`download_release` 写 zip 字节。

    `download_release` 与真实现一样**校验 sha256**，不吃 expect 就不给过 ——
    这样「哈希不符必须拒绝」那条才是在测安装端点，而不是在测假客户端。
    """

    def __init__(self, zip_bytes, sha, mode="ok"):
        self.zip_bytes = zip_bytes
        self.sha = sha
        self.mode = mode
        self.downloads = []

    def plugin_detail(self, slug):
        if self.mode == "offline":
            raise H.HubOfflineError("连不上")
        rel = {"id": "rel-1", "version": "1.0.0", "fileName": "hubdemo.zip",
               "sizeBytes": len(self.zip_bytes), "sha256": self.sha,
               "publishedAt": "2026-10-12T19:29:08Z"}
        if self.mode == "nohash":
            rel = dict(rel, sha256="")
        return {"id": "pid-1", "slug": slug, "name": "HubDemo",
                # 详情端点的 author 是**对象**（列表端点才是字符串）——
                # 这里刻意用对象形状，顺带覆盖 _author_name 的归一
                "author": {"id": "a1", "name": "Hub 作者"},
                "sourceUrl": "https://github.com/x/y",
                "updatedAt": "2026-10-12T19:29:08Z",
                "latestRelease": rel, "releases": [rel], "comments": []}

    def download_release(self, release_id, dest_path, expect_sha256=None,
                         on_progress=None, cancel=None):
        """与真客户端**同形**：进度/取消这两个参数必须收下 —— 端点现在会传它们，
        签名不同就会 TypeError（接口一改测试就崩，等于没测）。"""
        if self.mode == "offline":
            raise H.HubOfflineError("连不上")
        data = (b"corrupted-not-the-real-zip" if self.mode == "hashbad"
                else self.zip_bytes)
        got = hashlib.sha256(data).hexdigest()
        if expect_sha256 and got != str(expect_sha256).strip().lower():
            raise H.HubHashMismatchError("校验失败：期望 %s，实际 %s"
                                         % (expect_sha256, got))
        if on_progress:
            on_progress(0, len(data))
            on_progress(len(data), len(data))
        if cancel is not None and cancel():
            raise H.HubCancelledError("下载已取消。")
        w(dest_path, data, mode="wb")
        self.downloads.append((release_id, dest_path))
        return {"path": dest_path, "sha256": got, "sizeBytes": len(data)}


# --------------------------------------------------------------------------
def _fresh(hub, enable_running_guard=False):
    """把库与游戏目录恢复成干净状态，并装上指定的假 hub。"""
    shutil.rmtree(api.DATA_DIR, ignore_errors=True)
    game = api.state.settings["game_dir"]
    dl = os.path.join(game, "d2rloader")
    for sub in ("plugins", "config"):
        shutil.rmtree(os.path.join(dl, sub), ignore_errors=True)
        os.makedirs(os.path.join(dl, sub), exist_ok=True)
    lib = lib_mod.PluginLibrary(lib_mod.library_dir(api.DATA_DIR))
    lib.ensure_dirs()
    api.HUB_CLIENT_STUB = hub
    api.gameproc.is_game_running = lambda *a, **k: enable_running_guard
    api.gameproc.which_game_process = \
        (lambda *a, **k: "d2rloader.exe") if enable_running_guard else \
        (lambda *a, **k: "")
    return lib, dl


def _init_env():
    api.DATA_DIR = os.path.join(ROOT, "data")
    api.SETTINGS_PATH = os.path.join(api.DATA_DIR, "settings.json")
    os.makedirs(api.DATA_DIR, exist_ok=True)
    api.state.translator.cache_path = os.path.join(ROOT, "translate_cache.json")
    api.state.translator.cache = {}
    api.OPEN_STUB = None
    game, _dl = build_game()
    api.state.settings = {**api.DEFAULT_SETTINGS, "game_dir": game}
    api.state.translator.settings = api.state.settings
    api.state._pm_cache.clear()


_init_env()
ZIP1, SHA1 = make_zip(b"MZ" + b"A" * 300)
ZIP2, SHA2 = make_zip(b"MZ" + b"B" * 300 + b"v2")


# ==========================================================================
# 基本：下载 → 校验 → 入库
# ==========================================================================
def test_install_new_entry_and_no_usage_write():
    lib, dl = _fresh(FakeHub(ZIP1, SHA1))
    before = (snap(os.path.join(dl, "plugins")), snap(os.path.join(dl, "config")))
    r = client.post("/api/hub/install", json={"slug": "hubdemo"})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["ok"] and len(d["added"]) == 1, d
    assert d["enabled"] == [], "默认**不启用**（下载页 ≠ 安装页）"
    # 条目带上完整 hub 溯源
    e = [x for x in lib.load_index()["entries"] if x["lib_name"] == "d2rl-hubdemo.dll"][0]
    hub = e["hub"]
    assert hub["slug"] == "hubdemo" and hub["sha256"] == SHA1, hub
    assert hub["releaseId"] == "rel-1" and hub["version"] == "1.0.0", hub
    assert hub["sourceUrl"] == "https://github.com/x/y"
    assert hub["fetchedAt"] and hub["lastCheckedAt"] is None, hub
    assert "updatedFrom" not in hub, "首次安装不该有 updatedFrom"
    # ★ 红线③：库里之外一个文件都没新增
    after = (snap(os.path.join(dl, "plugins")), snap(os.path.join(dl, "config")))
    assert before == after, "不启用却动了使用目录：%s → %s" % (before, after)


def test_install_then_enable_writes_usage_dir():
    lib, dl = _fresh(FakeHub(ZIP1, SHA1))
    r = client.post("/api/hub/install", json={"slug": "hubdemo", "enable": True})
    assert r.status_code == 200, r.text
    assert r.json()["enabled"], r.json()
    assert "d2rl-hubdemo.dll" in snap(os.path.join(dl, "plugins")), \
        snap(os.path.join(dl, "plugins"))


def test_install_verifies_sha_and_rejects_corrupt():
    """★ 哈希不符 → 502，且**库里什么都不该多出来**（半截包绝不入库）。"""
    lib, _dl = _fresh(FakeHub(ZIP1, SHA1, mode="hashbad"))
    r = client.post("/api/hub/install", json={"slug": "hubdemo"})
    assert r.status_code == 502, r.text
    assert "校验失败" in r.json()["detail"], r.json()
    assert lib.load_index()["entries"] == [], "校验失败却入库了"


def test_install_records_author():
    """★ P4c-2：从 Hub 装进来的条目要**记下作者**。

    不记的话界面按作者分组时全归「未知作者」—— Hub 明明给了作者。
    （详情端点的 author 是对象，这里顺带覆盖 `_author_name` 的归一。）
    """
    lib, dl = _fresh(FakeHub(ZIP1, SHA1))
    r = client.post("/api/hub/install", json={"slug": "hubdemo"})
    assert r.status_code == 200 and r.json()["ok"], r.text
    added = r.json()["added"][0]["lib_name"]
    e = [x for x in lib.load_index()["entries"]
         if x.get("lib_name") == added][0]
    assert e.get("author") == "Hub 作者", e.get("author")


def test_install_refuses_when_no_sha_available():
    lib, _dl = _fresh(FakeHub(ZIP1, SHA1, mode="nohash"))
    r = client.post("/api/hub/install", json={"slug": "hubdemo"})
    assert r.status_code == 502, r.text
    assert "sha256" in r.json()["detail"], r.json()
    assert lib.load_index()["entries"] == []


def test_install_offline_degrades_with_chinese():
    _fresh(FakeHub(ZIP1, SHA1, mode="offline"))
    r = client.post("/api/hub/install", json={"slug": "hubdemo"})
    assert r.status_code == 503 and "无法连接 Hub" in r.json()["detail"], r.json()


def test_install_requires_slug_and_valid_mode():
    _fresh(FakeHub(ZIP1, SHA1))
    assert client.post("/api/hub/install", json={}).status_code == 400
    r = client.post("/api/hub/install", json={"slug": "hubdemo", "mode": "overwrite"})
    assert r.status_code == 400 and "mode" in r.json()["detail"], r.text


def test_install_leaves_no_temp_extract_dir():
    """解压目录必须清理干净（本项目踩过「导入残留长期累积」）。"""
    lib, _dl = _fresh(FakeHub(ZIP1, SHA1))
    base = api.TMP_EXTRACT_DIR
    before = set(os.listdir(base)) if os.path.isdir(base) else set()
    assert client.post("/api/hub/install", json={"slug": "hubdemo"}).status_code == 200
    after = set(os.listdir(base)) if os.path.isdir(base) else set()
    assert after == before, "解压临时目录有残留：%s" % (after - before)


# ==========================================================================
# 红线①：旧版可回滚（replace 不动旧条目）
# ==========================================================================
def test_replace_keeps_old_entry_byte_identical():
    lib, dl = _fresh(FakeHub(ZIP1, SHA1))
    r1 = client.post("/api/hub/install", json={"slug": "hubdemo", "enable": True})
    assert r1.status_code == 200, r1.text
    old_entry = [e for e in lib.load_index()["entries"]
                 if e["lib_name"] == "d2rl-hubdemo.dll"][0]
    old_path = lib.lib_path(old_entry["lib_name"], old_entry)
    old_sha = sha256_file(old_path)

    # 换成新版本（不同 sha）后再 replace
    api.HUB_CLIENT_STUB = FakeHub(ZIP2, SHA2)
    r2 = client.post("/api/hub/install",
                     json={"slug": "hubdemo", "mode": "replace"})
    assert r2.status_code == 200, r2.text
    d2 = r2.json()
    assert len(d2["added"]) == 1, d2

    entries = lib.load_index()["entries"]
    olds = [e for e in entries if (e.get("hub") or {}).get("sha256") == SHA1]
    news = [e for e in entries if (e.get("hub") or {}).get("sha256") == SHA2]
    assert len(olds) == 1 and len(news) == 1, \
        "replace 应当**并存**：旧版留一条、新版加一条（%d 旧 / %d 新）" % (len(olds), len(news))
    # ★★ 旧条目的**库里文件**逐字节不变 —— 这就是「可回滚」
    assert sha256_file(lib.lib_path(olds[0]["lib_name"], olds[0])) == old_sha
    assert news[0]["hub"]["updatedFrom"]["sha256"] == SHA1
    assert news[0]["hub"]["updatedFrom"]["libName"] == olds[0]["lib_name"]
    # 启用状态切到新版。注意：本项目的「同名不同版本」是**同一个 lib_name、
    # 不同 pkg_dir**，所以使用目录里始终只有一份 `d2rl-hubdemo.dll`，
    # 要断的是「那一份是新版的字节」而不是「两个文件名并存」。
    tops = snap(os.path.join(dl, "plugins"))
    assert tops == ["d2rl-hubdemo.dll"], tops
    with open(os.path.join(dl, "plugins", "d2rl-hubdemo.dll"), "rb") as f:
        assert b"v2" in f.read(), "使用目录里那份不是新版内容"
    assert api._lib_installed_state(olds[0]["installed"]) != "enabled", \
        "旧条目应当已被停用：%s" % olds[0].get("installed")


def test_replace_requires_existing_hub_entry():
    _fresh(FakeHub(ZIP2, SHA2))
    r = client.post("/api/hub/install",
                    json={"slug": "hubdemo", "mode": "replace"})
    assert r.status_code == 400, r.text
    assert "mode=new" in r.json()["detail"], r.json()


def test_rollback_by_reenabling_old_version():
    """★ 红线①的**正面证明**：更新完之后，把**旧条目**重新启用，使用目录回到旧版字节。

    这条把「可回滚」从一句声明变成可执行的路径（也是 P4 界面「切回旧版」要用的接口）。
    """
    lib, dl = _fresh(FakeHub(ZIP1, SHA1))
    assert client.post("/api/hub/install",
                       json={"slug": "hubdemo", "enable": True}).status_code == 200
    api.HUB_CLIENT_STUB = FakeHub(ZIP2, SHA2)
    assert client.post("/api/hub/install",
                       json={"slug": "hubdemo", "mode": "replace"}).status_code == 200
    dllp = os.path.join(dl, "plugins", "d2rl-hubdemo.dll")
    with open(dllp, "rb") as f:
        assert b"v2" in f.read(), "前置：此刻使用目录里应当是新版"

    # 回滚：**先停用当前版本、再启用目标版本**（两步 —— `set_installed` 在
    # 同名文件已存在时不会覆盖，这是为了不冲掉用户手改过的文件；所以版本切换
    # 必须「先撤下、再放上」。P4 的界面会把这两步合成一个「切回旧版」按钮。）
    # 同名不同版本必须靠 pkg_dir 定位，否则只会命中第一条。
    ents = lib.load_index()["entries"]
    old = [e for e in ents if e["pkg_dir"] == "d2rl-hubdemo"][0]
    new = [e for e in ents if e["pkg_dir"] != "d2rl-hubdemo"][0]
    r0 = client.post("/api/library/install",
                     json={"lib_name": new["lib_name"], "value": "0",
                           "pkg_dir": new["pkg_dir"]})
    assert r0.status_code == 200, r0.text
    r1 = client.post("/api/library/install",
                     json={"lib_name": old["lib_name"], "value": "1",
                           "pkg_dir": old["pkg_dir"]})
    assert r1.status_code == 200, r1.text
    with open(dllp, "rb") as f:
        assert b"v2" not in f.read(), "回滚后使用目录里应当回到旧版字节"
    ents = {e["pkg_dir"]: e for e in lib.load_index()["entries"]}
    assert api._lib_installed_state(ents[old["pkg_dir"]]["installed"]) == "enabled"
    assert api._lib_installed_state(ents[new["pkg_dir"]]["installed"]) != "enabled"


# ==========================================================================
# 红线②：不覆盖用户改过的配置
# ==========================================================================
def test_replace_does_not_overwrite_user_edited_config():
    lib, dl = _fresh(FakeHub(ZIP1, SHA1))
    r1 = client.post("/api/hub/install", json={"slug": "hubdemo", "enable": True})
    assert r1.status_code == 200, r1.text
    cfg = os.path.join(dl, "config")
    names = snap(cfg)
    assert names, "启用后使用目录里应当有工厂配置：%s" % names
    target = os.path.join(cfg, names[0])
    user_text = "[opt]\nvalue = 999   # 用户亲手调过\n"
    w(target, user_text)

    api.HUB_CLIENT_STUB = FakeHub(ZIP2, SHA2)
    r2 = client.post("/api/hub/install",
                     json={"slug": "hubdemo", "mode": "replace"})
    assert r2.status_code == 200, r2.text
    # ★★ 用户改过的配置必须原样还在
    assert os.path.isfile(target), "用户配置被删了：%s" % target
    with open(target, encoding="utf-8") as f:
        assert f.read() == user_text, "用户改过的配置被覆盖了"


# ==========================================================================
# 游戏运行中的闸门
# ==========================================================================
def test_install_blocked_while_game_running():
    lib, _dl = _fresh(FakeHub(ZIP1, SHA1), enable_running_guard=True)
    r = client.post("/api/hub/install", json={"slug": "hubdemo", "enable": True})
    assert r.status_code == 409, r.text
    assert lib.load_index()["entries"] == [], "被拦下却入库了"
    # 不启用（只入自己的库）不该被拦
    r2 = client.post("/api/hub/install", json={"slug": "hubdemo"})
    assert r2.status_code == 200, r2.text


def test_manual_import_has_no_hub_source():
    """手工导入的条目 `hub` 必须是 None —— 不能把来源标错。"""
    lib, _dl = _fresh(FakeHub(ZIP1, SHA1))
    src = w(os.path.join(ROOT, "src", "d2rl-manual.dll"), "MZ" + "M" * 50)
    r = client.post("/api/library/import", json={"paths": [src]})
    assert r.status_code == 200, r.text
    e = [x for x in lib.load_index()["entries"]
         if x["lib_name"] == "d2rl-manual.dll"][0]
    assert e["hub"] is None, e.get("hub")


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for fn in fns:
        try:
            fn()
            print("PASS %s" % fn.__name__)
        except AssertionError as e:
            failed += 1
            print("FAIL %s: %s" % (fn.__name__, e))
        except Exception as e:
            failed += 1
            print("ERROR %s: %s: %s" % (fn.__name__, type(e).__name__, e))
    api.HUB_CLIENT_STUB = None
    print("\n%d/%d passed" % (len(fns) - failed, len(fns)))
    sys.exit(1 if failed else 0)
