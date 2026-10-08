# -*- coding: utf-8 -*-
"""实跑：起真后端，看端点在**真实引擎未配置**时到底怎么降级。

前面的单测把 `translate_batch` 打了桩，验的是「调用了它、写回了缓存」。
这个脚本**不打桩** —— 起一个真后端（配置里没有百度 APPID/密钥），
打真端点，看用户实际会看到什么。

问的是QA 关心的问题：翻译器不可用时，界面是不是就"没中文、但照常能用"。
"""
import io
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from fastapi.testclient import TestClient                 # noqa: E402
from web import api                                       # noqa: E402

TMP = tempfile.mkdtemp(prefix="cv_h6g_live_")
CFG_DIR = os.path.join(TMP, "game", "d2rloader", "config")
os.makedirs(CFG_DIR, exist_ok=True)


def w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return path


for n in ("d2rloader.exe", "D2RCore.dll", "d2rloader.mpq"):
    w(os.path.join(TMP, "game", n), "MZ")
for n in ("alpha", "beta"):
    w(os.path.join(CFG_DIR, n + ".toml"), "# %s\nk = 1\n" % n)

api.DATA_DIR = os.path.join(TMP, "data")
api.SETTINGS_PATH = os.path.join(api.DATA_DIR, "settings.json")
api.state.translator.cache_path = os.path.join(TMP, "cache.json")
api.state.translator.cache = {}
api.state.settings = {
    **api.DEFAULT_SETTINGS,
    "game_dir": os.path.join(TMP, "game"),
    "current_scope": "global",
    # ★ 故意**不配**百度 APPID/密钥、也不配 AI 接口 ——
    #   这正是"翻译引擎未配置"的真实状态。
    "engine": "baidu", "baidu_appid": "", "baidu_secret": "",
    "ai_base_url": "", "ai_api_key": "", "ai_model": "",
}
api.state.translator.settings = api.state.settings
api.state._pm_cache.clear()

client = TestClient(api.app, raise_server_exceptions=False)

print("=== 1) 翻译器不可用时打真端点（不打桩）===")
r = client.post("/api/files/translate-names", json={"names": ["alpha", "beta"]})
print("   HTTP %s" % r.status_code)
body = r.json()
print("   body = %s" % json.dumps(body, ensure_ascii=False))
assert r.status_code == 200, "不该500"
assert body["ok"] is False, "该报失败"
assert body["translated"] == 0, "不该谎报翻好了"
assert "APPID" in body["error"] or "密钥" in body["error"], "原因不可读"
print("   ✓ 不抛 500、translated=0、原因可读")

print()
print("=== 2) 降级后界面还能不能用（/api/files 仍列得出文件）===")
d = client.get("/api/files", params={"scope": "global"}).json()
names = sorted(f["name"] for f in d.get("files") or [])
print("   /api/files -> %d 个文件，name_tr 全为空：%s"
      % (len(names),
         all(not (f.get("name_tr") or "").strip() for f in d["files"])))
assert names, "降级后文件列表空了那界面就坏了"
assert all(not (f.get("name_tr") or "").strip() for f in d["files"]), \
    "没翻成功却显示译文才是真bug"
print("   ✓ 照常显示原名（前端回退英文名），列表没坏")

print()
print("=== 3) 打开配置也不受影响（段名显示原名）===")
p = client.post("/api/open",
                params={"path": os.path.join(CFG_DIR, "alpha.toml"),
                        "scope": "global"}).json()
td = client.get("/api/tab/%s" % p["tab_id"]).json()
secs = [(g.get("section"), g.get("section_tr"))
        for g in (td.get("data") or {}).get("groups") or []]
print("   段名 =%s" % secs)
assert all(not (tr or "").strip() for _s, tr in secs), "没翻成功却显示译文"
print("   ✓ 段名显示原名，界面可用")

print()
print("=== 4) 没有污染真实缓存 ===")
real = os.path.join(ROOT, "translate_cache.json")
before = (os.path.getsize(real), os.path.getmtime(real)) \
    if os.path.isfile(real) else None
client.post("/api/files/translate-names", json={"names": ["alpha"]})
after = (os.path.getsize(real), os.path.getmtime(real)) \
    if os.path.isfile(real) else None
print("   translate_cache.json: %s -> %s" % (before, after))
assert before == after, "碰了用户真实缓存"
print("   ✓ 用户真实缓存未被改动")

shutil.rmtree(TMP, ignore_errors=True)
print()
print("实跑结论：引擎不可用时端点降级为 ok=false + 可读原因，")
print("        界面照常显示原名，不阻断任何操作。")