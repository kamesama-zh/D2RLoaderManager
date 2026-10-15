# -*- coding: utf-8 -*-
"""Hub 融合 P4d 测试：`POST /api/hub/translate`（远端文案翻中文）。

**全程不联网**：把 `state.translator.translate_batch` 换成桩；缓存路径指向临时目录，
绝不碰用户真实翻译缓存。

覆盖：入参清洗（丢非字符串 / 空 / 重复 / 超长）、条数上限、空输入、
**引擎故障返回 200 + error（不是 5xx）**、译文映射回写、已缓存计入 skipped。

运行：.venv/Scripts/python.exe tests/test_hub_translate.py
"""
import atexit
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
from configview.translator import EngineError  # noqa: E402

ROOT = tempfile.mkdtemp(prefix="d2rl_hub_tr_")
atexit.register(shutil.rmtree, ROOT, ignore_errors=True)
client = TestClient(api.app, raise_server_exceptions=False)

_real_tb = api.state.translator.translate_batch


def _setup():
    api.state.settings = {**api.DEFAULT_SETTINGS, "engine": "baidu",
                          "target_lang": "zh", "game_dir": ROOT}
    api.state.translator.settings = api.state.settings
    api.state.translator.cache_path = os.path.join(ROOT, "tr_cache.json")
    api.state.translator.cache = {}
    api.state.translator.translate_batch = _real_tb


def _stub(mapping=None, boom=None, seen=None):
    def fn(texts, **kw):
        if seen is not None:
            seen.extend(texts)
        if boom is not None:
            raise boom
        out = {}
        for t in texts:
            v = (mapping or {}).get(t, "中:" + t)
            if v:
                out[t] = v
        return out
    return fn


# ==========================================================================
def test_translate_normalizes_and_caps():
    """★ 入参清洗：丢非字符串 / 空白 / 重复 / 超长，并夹到上限。"""
    _setup()
    seen = []
    api.state.translator.translate_batch = _stub(seen=seen)
    texts = ["  MapSense  ", "MapSense", "", "   ", 123, None,
             "x" * (api.HUB_TRANSLATE_MAXLEN + 1), "Ultimate Scrapper"]
    r = client.post("/api/hub/translate", json={"texts": texts})
    assert r.status_code == 200, r.text
    d = r.json()
    # 只送了两条干净且不重复的进去（重复的 MapSense、空白、数字、超长都被丢）
    assert seen == ["MapSense", "Ultimate Scrapper"], seen
    assert d["count"] == 2 and not d["error"], d
    # 被丢的计入 dropped（界面可如实报「忽略了 N 个」）
    assert d["dropped"] == 6, d
    assert d["map"]["MapSense"] == "中:MapSense", d["map"]


def test_translate_respects_max_count():
    """条数上限：超了只翻前 HUB_TRANSLATE_MAX 条（服务端兜底闸）。"""
    _setup()
    seen = []
    api.state.translator.translate_batch = _stub(seen=seen)
    texts = ["t%03d" % i for i in range(api.HUB_TRANSLATE_MAX + 30)]
    r = client.post("/api/hub/translate", json={"texts": texts})
    d = r.json()
    assert len(seen) == api.HUB_TRANSLATE_MAX, len(seen)
    assert d["count"] == api.HUB_TRANSLATE_MAX, d["count"]


def test_translate_empty_input_is_ok():
    """空输入不是错误：返回空 map（界面据此什么都不做）。"""
    _setup()
    api.state.translator.translate_batch = _stub()
    for body in ({}, {"texts": []}, {"texts": ["", "   ", 7]}):
        r = client.post("/api/hub/translate", json=body)
        assert r.status_code == 200, r.text
        d = r.json()
        assert d["ok"] is True and d["map"] == {} and not d["error"], d


def test_engine_error_is_not_a_5xx():
    """★ 引擎没配 / 不可达 → **200 + error**，不是 5xx。

    与两个 summaries 端点同口径：翻译失败不该让界面弹一个挡路的红框，
    照常显示英文即可。
    """
    _setup()
    api.state.translator.translate_batch = _stub(boom=EngineError("未配置百度翻译"))
    r = client.post("/api/hub/translate", json={"texts": ["MapSense"]})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["ok"] is True and d["map"] == {}
    assert "未配置百度翻译" in d["error"], d


def test_unexpected_engine_crash_is_still_not_5xx():
    """连意外异常也要兜住（不然界面拿到 500，连「为什么没翻」都不知道）。"""
    _setup()
    api.state.translator.translate_batch = _stub(boom=RuntimeError("boom"))
    r = client.post("/api/hub/translate", json={"texts": ["MapSense"]})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["map"] == {} and "RuntimeError" in d["error"], d


def test_translate_reports_skipped_from_cache():
    """已缓存的条目计入 skipped（不送引擎、省额度）。"""
    _setup()
    api.state.translator.put_cache("baidu", "zh", "MapSense", "地图感知")
    seen = []
    api.state.translator.translate_batch = _stub(seen=seen)
    r = client.post("/api/hub/translate",
                    json={"texts": ["MapSense", "Ultimate Scrapper"]})
    d = r.json()
    assert d["skipped"] == 1, d
    # 缓存命中由 translate_batch 自己回填；这里桩是"全都会翻"，所以两条都在
    assert set(d["map"].keys()) == {"MapSense", "Ultimate Scrapper"}, d["map"]


def test_translate_drops_empty_results():
    """引擎返回空串的条目**不进 map** —— 前端据此回退到原文（不留空白）。"""
    _setup()
    api.state.translator.translate_batch = _stub(mapping={"MapSense": ""})
    r = client.post("/api/hub/translate",
                    json={"texts": ["MapSense", "Ultimate Scrapper"]})
    d = r.json()
    assert "MapSense" not in d["map"], d["map"]
    assert d["map"]["Ultimate Scrapper"] == "中:Ultimate Scrapper", d["map"]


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
    api.state.translator.translate_batch = _real_tb
    print("\n%d/%d passed" % (len(fns) - failed, len(fns)))
    sys.exit(1 if failed else 0)
