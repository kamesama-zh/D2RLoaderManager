# -*- coding: utf-8 -*-
"""P2 测试：翻译层（打桩网络）+ 插件层（沙盒目录）。"""
import atexit
import io
import json
import os
import shutil
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from configview import translator as tr
from configview import plugin_manager as pm


# ---------------------------------------------------------------- 翻译层

class FakeResp:
    def __init__(self, payload):
        self._payload = payload

    def read(self):
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_baidu_sign_and_result():
    captured = {}

    def fake_urlopen(req, timeout):
        captured["url"] = req.full_url
        return FakeResp({"trans_result": [{"src": "hello", "dst": "你好"}]})

    orig = tr._urlopen
    tr._urlopen = fake_urlopen
    try:
        cfg = {"engine": "baidu", "baidu_appid": "appid1", "baidu_secret": "sec1"}
        out = tr.baidu_translate("hello", "zh", "appid1", "sec1")
        assert out == "你好", out
        from urllib.parse import urlparse, parse_qs
        q = parse_qs(urlparse(captured["url"]).query)
        assert q["q"] == ["hello"] and q["appid"] == ["appid1"]
        import hashlib
        expect = hashlib.md5(("appid1" + "hello" + q["salt"][0] + "sec1").encode()).hexdigest()
        assert q["sign"] == [expect], "签名不匹配"
    finally:
        tr._urlopen = orig


def test_baidu_error():
    orig = tr._urlopen
    tr._urlopen = lambda req, timeout: FakeResp({"error_code": "54001", "error_msg": "sign"})
    try:
        try:
            tr.baidu_translate("x", "zh", "a", "b")
            raise AssertionError("应当抛 EngineError")
        except tr.EngineError:
            pass
    finally:
        tr._urlopen = orig


def test_ai_batch_numbered():
    def fake_urlopen(req, timeout):
        body = json.loads(req.data.decode("utf-8"))
        assert "chat/completions" in req.full_url
        user = body["messages"][1]["content"]
        n = len(user.strip().splitlines())
        reply = "\n".join(f"{i+1}. 译{i+1}" for i in range(n))
        return FakeResp({"choices": [{"message": {"content": reply}}]})

    orig = tr._urlopen
    tr._urlopen = fake_urlopen
    try:
        cfg = {"ai_base_url": "https://api.example.com/v1",
               "ai_api_key": "k", "ai_model": "m"}
        out = tr.ai_translate(["alpha", "beta"], "zh", cfg)
        assert out == ["译1", "译2"], out
    finally:
        tr._urlopen = orig


def test_translator_cache_and_batch():
    calls = {"n": 0}

    def fake_urlopen(req, timeout):
        calls["n"] += 1
        return FakeResp({"trans_result": [{"src": "x", "dst": "译x"}]})

    orig = tr._urlopen
    tr._urlopen = fake_urlopen
    tmp = tempfile.mkdtemp()
    atexit.register(shutil.rmtree, tmp, ignore_errors=True)
    cache = os.path.join(tmp, "cache.json")
    try:
        t = tr.Translator({"engine": "baidu", "baidu_appid": "a",
                           "baidu_secret": "b"}, cache)
        # 批量首次：2 次请求
        r1 = t.translate_batch(["x", "x"])  # 同文本只算一次
        r2 = t.translate_batch(["x"])
        assert r2["x"] == r1["x"] == "译x"
        assert calls["n"] == 1, f"缓存未生效: {calls['n']}"
        assert t.cached("baidu", "zh", "x") == "译x"
        # 未配置密钥
        t2 = tr.Translator({"engine": "baidu"}, os.path.join(tmp, "c2.json"))
        try:
            t2.translate_one("y")
            raise AssertionError("应抛 EngineError")
        except tr.EngineError:
            pass
        # 进度回调
        seen = []
        t.translate_batch(["x"], on_progress=lambda d, tot: seen.append((d, tot)))
        assert seen and seen[-1][1] == 1
    finally:
        tr._urlopen = orig


# ---------------------------------------------------------------- 插件层

def make_sandbox():
    root = tempfile.mkdtemp(prefix="d2rl_test_")
    # 退出时无条件清理（实测一天能堆到 145 个空壳目录在 %TEMP%）
    atexit.register(shutil.rmtree, root, ignore_errors=True)
    for d in ("plugins", "config"):
        os.makedirs(os.path.join(root, d), exist_ok=True)
    dlls = {
        "d2rl-ruffneckk-floating-damage.dll": "ruffneckk-floating-damage.toml",
        "BindAndSummon.dll": "bindandsummon.toml",
        "d2rl-charm-inv.dll": "charm-inv.toml",
        "monsterdisplay.dll": "monsterdisplay.toml",
        "d2rl-xinwang-toolbox.dll": None,
    }
    for dll, toml in dlls.items():
        with open(os.path.join(root, "plugins", dll), "wb") as f:
            # 真实 dll 以 MZ 开头。禁用=去 .dll 后缀后，靠 MZ 头才认得出来，
            # 所以沙盒必须写 MZ，否则测出来的行为与实机不符。
            f.write(b"MZ" + b"FAKE_DLL_" + dll.encode())
        if toml:
            with open(os.path.join(root, "config", toml), "w") as f:
                f.write("# test\n")
    # 同名资源
    with open(os.path.join(root, "plugins", "d2rl-charm-inv.mpq"), "wb") as f:
        f.write(b"FAKE_MPQ")
    return root


def test_scan_and_match():
    root = make_sandbox()
    mgr = pm.PluginManager(root)
    plugins = mgr.scan()
    names = {p.name: p for p in plugins}
    assert len(plugins) == 5, [p.name for p in plugins]
    fd = names["d2rl-ruffneckk-floating-damage.dll"]
    assert fd.enabled and fd.config_path.endswith("ruffneckk-floating-damage.toml")
    bs = names["BindAndSummon.dll"]
    assert bs.config_path.endswith("bindandsummon.toml")
    tb = names["d2rl-xinwang-toolbox.dll"]
    assert tb.config_path is None
    assert fd.size == len(b"MZ" + b"FAKE_DLL_d2rl-ruffneckk-floating-damage.dll")


def test_manual_map():
    root = make_sandbox()
    mgr = pm.PluginManager(root, {"d2rl-xinwang-toolbox": "input-bindings.toml"})
    with open(os.path.join(root, "config", "input-bindings.toml"), "w") as f:
        f.write("# x\n")
    plugins = {p.name: p for p in mgr.scan()}
    assert plugins["d2rl-xinwang-toolbox.dll"].config_path \
        .endswith("input-bindings.toml")


def test_toggle_by_rename():
    """启停的真实机制：**去掉 / 加回 `.dll` 后缀**。

    实测证据：全 37 个插件里，被禁用的 13 个就是「无扩展名 + MZ 文件头」，
    且 `plugins/disabled/` 目录是空的 —— 所以不是「移到 disabled 目录」。
    同名 `.mpq` 资源不是插件本体，启停时不动它。
    """
    root = make_sandbox()
    mgr = pm.PluginManager(root)
    pdir = os.path.join(root, "plugins")

    r = mgr.toggle("d2rl-charm-inv.dll", False)
    assert r["action"] == "toggle", r
    assert r["to"] == "d2rl-charm-inv", r
    assert not os.path.exists(os.path.join(pdir, "d2rl-charm-inv.dll"))
    assert os.path.isfile(os.path.join(pdir, "d2rl-charm-inv"))          # 去后缀
    assert os.path.isfile(os.path.join(pdir, "d2rl-charm-inv.mpq"))      # 资源不动
    assert not os.path.isdir(os.path.join(pdir, "disabled"))             # 不再用 disabled 目录

    # 禁用后仍能被 scan 认出（靠 MZ 头），且状态是「未启用」
    plugins = {p.name: p for p in mgr.scan()}
    assert "d2rl-charm-inv" in plugins, list(plugins)
    assert plugins["d2rl-charm-inv"].enabled is False

    # 再启用 → 后缀加回来
    r2 = mgr.toggle("d2rl-charm-inv", True)
    assert r2["to"] == "d2rl-charm-inv.dll", r2
    assert os.path.isfile(os.path.join(pdir, "d2rl-charm-inv.dll"))
    plugins2 = {p.name: p for p in mgr.scan()}
    assert plugins2["d2rl-charm-inv.dll"].enabled is True


def test_toggle_conflict_three_ways():
    """`X` 与 `X.dll` 同时存在：内容相同去重 / 内容不同必须让用户选。

    这个场景下「该动哪一份」不能靠 `os.listdir` 的顺序（不稳定）——
    引擎用 `_pair()` 把两份都取出来，再按目标状态决定，结果可复现。
    """
    root = make_sandbox()
    mgr = pm.PluginManager(root)
    pdir = os.path.join(root, "plugins")
    bak = os.path.join(root, "_bak")

    # 场景一：两份内容相同 → dedup：多余那份移入备份（不删），目标态达成
    with open(os.path.join(pdir, "d2rl-charm-inv.dll"), "rb") as f:
        same = f.read()
    with open(os.path.join(pdir, "d2rl-charm-inv"), "wb") as f:
        f.write(same)
    r = mgr.toggle("d2rl-charm-inv.dll", True, backup_dir=bak)
    assert r["action"] == "dedup", r
    assert r["removed_duplicate"], r
    assert os.path.isfile(os.path.join(bak, r["removed_duplicate"]))
    assert os.path.isfile(os.path.join(pdir, "d2rl-charm-inv.dll"))
    assert not os.path.exists(os.path.join(pdir, "d2rl-charm-inv"))

    # 场景二：两份内容不同 → 默认 ask，抛错而不是擅自覆盖
    os.remove(os.path.join(pdir, "d2rl-charm-inv.dll"))
    with open(os.path.join(pdir, "d2rl-charm-inv"), "wb") as f:
        f.write(b"MZ DISABLED_VER")
    with open(os.path.join(pdir, "d2rl-charm-inv.dll"), "wb") as f:
        f.write(b"MZ ENABLED_VER")
    try:
        mgr.toggle("d2rl-charm-inv.dll", True, backup_dir=bak)
        raise AssertionError("内容不同时应当抛 PluginConflictError")
    except pm.PluginConflictError:
        pass
    # 抛错后什么都没动
    assert os.path.isfile(os.path.join(pdir, "d2rl-charm-inv"))
    with open(os.path.join(pdir, "d2rl-charm-inv.dll"), "rb") as f:
        assert f.read() == b"MZ ENABLED_VER"

    # 选择「保留两者」→ 被切换的那份落到带序号的新名字，原有那份不动
    r = mgr.toggle("d2rl-charm-inv.dll", True, backup_dir=bak, on_conflict="rename")
    assert r["action"] == "toggle" and r["to"] == "d2rl-charm-inv (1).dll", r
    assert os.path.isfile(os.path.join(pdir, "d2rl-charm-inv (1).dll"))
    with open(os.path.join(pdir, "d2rl-charm-inv.dll"), "rb") as f:
        assert f.read() == b"MZ ENABLED_VER"

    # 选择「覆盖」→ 原有那份归档留痕，被切换的那份顶上
    os.remove(os.path.join(pdir, "d2rl-charm-inv (1).dll"))
    with open(os.path.join(pdir, "d2rl-charm-inv"), "wb") as f:
        f.write(b"MZ DISABLED_VER")
    r = mgr.toggle("d2rl-charm-inv.dll", True, backup_dir=bak, on_conflict="overwrite")
    assert r["action"] == "toggle", r
    with open(os.path.join(pdir, "d2rl-charm-inv.dll"), "rb") as f:
        assert f.read() == b"MZ DISABLED_VER"
    archived = [fn for fn in os.listdir(bak)] if os.path.isdir(bak) else []
    assert archived, archived
    assert any("(1)" in fn or "d2rl-charm-inv" in fn for fn in archived), archived


def test_add_files_and_zip():
    root = make_sandbox()
    mgr = pm.PluginManager(root)
    tmp = tempfile.mkdtemp()
    atexit.register(shutil.rmtree, tmp, ignore_errors=True)
    # 新 dll + zip（嵌套目录，含应忽略的 txt）
    new_dll = os.path.join(tmp, "brand-new.dll")
    with open(new_dll, "wb") as f:
        f.write(b"NEW")
    zpath = os.path.join(tmp, "pack.zip")
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("sub/dir/zipped.dll", b"ZIPPED")
        zf.writestr("res.mpq", b"MPQZ")
        zf.writestr("readme.txt", b"IGNORED")
    res = mgr.add_files([new_dll, zpath], conflict_resolver=lambda n: "skip")
    assert sorted(res["added"]) == ["brand-new.dll", "res.mpq", "zipped.dll"], res
    assert os.path.isfile(os.path.join(root, "plugins", "zipped.dll"))
    assert not os.path.exists(os.path.join(root, "plugins", "readme.txt"))
    # 冲突三选
    again = os.path.join(tmp, "again.dll")
    with open(again, "wb") as f:
        f.write(b"NEW2")
    res_skip = mgr.add_files([again.replace("again", "brand-new")],  # 同名 brand-new
                             conflict_resolver=lambda n: "skip")
    assert res_skip["skipped"] == ["brand-new.dll"] and not res_skip["added"]
    res_ren = mgr.add_files([again.replace("again", "brand-new")],
                            conflict_resolver=lambda n: "rename")
    assert res_ren["added"] == ["brand-new (1).dll"]
    res_ovw = mgr.add_files([again.replace("again", "brand-new")],
                            conflict_resolver=lambda n: "overwrite")
    assert res_ovw["added"] == ["brand-new.dll"]


def test_validate_root():
    root = make_sandbox()
    ok, missing = pm.PluginManager.validate_root(root)
    assert ok and not missing
    ok2, missing2 = pm.PluginManager.validate_root(os.path.join(root, "plugins"))
    assert not ok2 and "config" in missing2


def test_normalize_name():
    assert pm.normalize_name("d2rl-ruffneckk-floating-damage") == "ruffneckkfloatingdamage"
    assert pm.normalize_name("ruffneckk-floating-damage") == "ruffneckkfloatingdamage"
    assert pm.normalize_name("BindAndSummon") == "bindandsummon"


def test_enable_all():
    root = make_sandbox()
    mgr = pm.PluginManager(root)
    mgr.toggle("monsterdisplay.dll", False)
    mgr.toggle("BindAndSummon.dll", False)
    moved = mgr.enable_all()
    assert any("monsterdisplay" in m for m in moved)
    assert all(p.enabled for p in mgr.scan())


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for fn in fns:
        try:
            fn()
            print(f"PASS {fn.__name__}")
        except AssertionError as e:
            failed += 1
            print(f"FAIL {fn.__name__}: {e}")
        except Exception as e:
            failed += 1
            print(f"ERROR {fn.__name__}: {type(e).__name__}: {e}")
    print(f"\n{len(fns) - failed}/{len(fns)} passed")
    sys.exit(1 if failed else 0)
