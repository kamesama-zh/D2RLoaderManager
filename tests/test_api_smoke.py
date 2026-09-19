# -*- coding: utf-8 -*-
"""W1 后端 API 冒烟测试：用 TestClient 逐路由验证 REST + 真实 TOML 往返。"""
import os
import sys
import shutil
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PARENT = os.path.dirname(HERE)
sys.path.insert(0, PARENT)

from fastapi.testclient import TestClient
from web import api as api_mod

REAL_TOML = r"H:\gamess\D2r3.29777\d2rloader\config\ruffneckk-floating-damage.toml"
REAL_D2R_ROOT = r"H:\gamess\D2r3.29777\d2rloader"

client = TestClient(api_mod.app)
passed = 0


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


def test_plugins():
    # 先设 D2R 根目录
    client.post("/api/settings", json={"settings": {"d2r_root": REAL_D2R_ROOT}})
    r = client.get("/api/plugins")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["configured"] is True, data
    assert data["stats"]["total"] > 0, "插件数为0"
    assert data["stats"]["enabled"] + data["stats"]["disabled"] == data["stats"]["total"]
    ok(f"插件扫描：共 {data['stats']['total']} 个，已启用 {data['stats']['enabled']} 个")


def test_settings():
    r = client.get("/api/settings")
    assert r.status_code == 200, r.text
    s = r.json()
    assert "engine" in s
    assert "baidu_appid" in s
    ok(f"设置获取（engine={s['engine']}）")


def test_validate_root():
    r = client.post("/api/settings/validate-root",
                    params={"root": REAL_D2R_ROOT})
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
    tab_id = test_open_and_parse()
    test_update_value(tab_id)
    test_undo(tab_id)
    test_add_delete(tab_id)
    test_writeback(tab_id)
    test_save_and_bak()
    test_plugins()
    test_settings()
    test_validate_root()
    test_static_index()
    print(f"\n{passed}/11 passed")
    sys.exit(0 if passed == 11 else 1)
