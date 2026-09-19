# -*- coding: utf-8 -*-
"""P2 测试：翻译层（打桩网络）+ 插件层（沙盒目录）。"""
import io
import json
import os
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
            f.write(b"FAKE_DLL_" + dll.encode())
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
    assert fd.size == len(b"FAKE_DLL_d2rl-ruffneckk-floating-damage.dll")


def test_manual_map():
    root = make_sandbox()
    mgr = pm.PluginManager(root, {"d2rl-xinwang-toolbox": "input-bindings.toml"})
    with open(os.path.join(root, "config", "input-bindings.toml"), "w") as f:
        f.write("# x\n")
    plugins = {p.name: p for p in mgr.scan()}
    assert plugins["d2rl-xinwang-toolbox.dll"].config_path \
        .endswith("input-bindings.toml")


def test_toggle_moves_resource():
    root = make_sandbox()
    mgr = pm.PluginManager(root)
    moved = mgr.toggle("d2rl-charm-inv.dll", False)
    assert set(moved) == {"d2rl-charm-inv.dll", "d2rl-charm-inv.mpq"}, moved
    assert not os.path.exists(os.path.join(root, "plugins", "d2rl-charm-inv.dll"))
    assert not os.path.exists(os.path.join(root, "plugins", "d2rl-charm-inv.mpq"))
    assert os.path.exists(os.path.join(root, "plugins", "disabled", "d2rl-charm-inv.dll"))
    assert os.path.exists(os.path.join(root, "plugins", "disabled", "d2rl-charm-inv.mpq"))
    # 再启用
    moved2 = mgr.toggle("d2rl-charm-inv.dll", True)
    assert set(moved2) == {"d2rl-charm-inv.dll", "d2rl-charm-inv.mpq"}
    assert os.path.exists(os.path.join(root, "plugins", "d2rl-charm-inv.dll"))
    assert not os.path.isdir(os.path.join(root, "plugins", "disabled")) or \
        not os.listdir(os.path.join(root, "plugins", "disabled"))
    # scan 状态
    plugins = {p.name: p for p in mgr.scan()}
    assert plugins["d2rl-charm-inv.dll"].enabled


def test_add_files_and_zip():
    root = make_sandbox()
    mgr = pm.PluginManager(root)
    tmp = tempfile.mkdtemp()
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
