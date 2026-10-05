# -*- coding: utf-8 -*-
"""复现「启动」页开关点击报 [object Object]（第 7 轮）。

假设：launch.js 的开关把 JS 布尔塞进 value，而 UpdateReq.value 是 Optional[str]
→ Pydantic 422 → 前端 errText 拿到 detail 数组 → 拼成 "[object Object]"。

本脚本对真实 d2rloader.toml 的**副本**操作，绝不写用户真实文件。
"""
import os
import sys
import json
import shutil
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PARENT = os.path.dirname(HERE)
sys.path.insert(0, PARENT)

from fastapi.testclient import TestClient
from web import api as api_mod

REAL_TOML = r"H:\gamess\D2r3.29777\d2rloader\config\d2rloader.toml"

client = TestClient(api_mod.app)


def main():
    if not os.path.isfile(REAL_TOML):
        print("真实 toml 不存在，退出"); return 1
    tmp = tempfile.mkdtemp(prefix="repro_launch_")
    copy = os.path.join(tmp, "d2rloader.toml")
    shutil.copy2(REAL_TOML, copy)
    print(f"副本: {copy}")
    before = open(copy, "rb").read()

    r = client.post("/api/open", params={"path": copy, "scope": "global"})
    assert r.status_code == 200, r.text
    d = r.json()
    tab_id = d["tab_id"]

    # 找一个 bool 项（模拟截图里的 show_game_version）
    target = None
    for g in d["data"]["groups"]:
        for e in g["entries"]:
            if e["vtype"] == "bool":
                target = (g["section"], e); break
        if target: break
    sec, ent = target
    print(f"目标: {sec}.{ent['key']} idx={ent['idx']} value={ent['value']!r}")

    print("\n=== A) 传 JS 布尔（launch.js 现状）===")
    r = client.post(f"/api/tab/{tab_id}/update", json={"idx": ent["idx"], "value": True})
    print("  status:", r.status_code)
    print("  body  :", json.dumps(r.json(), ensure_ascii=False)[:400])

    print("\n=== B) 传字符串（editor.js 的做法）===")
    r2 = client.post(f"/api/tab/{tab_id}/update",
                     json={"idx": ent["idx"], "value": "true"})
    print("  status:", r2.status_code)
    print("  body  :", json.dumps(r2.json(), ensure_ascii=False)[:200])

    print("\n=== C) 前端 errText 对 A 的结果会渲染成什么 ===")
    if r.status_code != 200:
        e = {"detail": r.json().get("detail")}
        dd = e["detail"].get("detail") if isinstance(e.get("detail"), dict) else e["detail"]
        out = dd or e.get("message") or json.dumps(e, ensure_ascii=False)
        print("  errText 返回:", repr(out))
        print("  界面显示  :", "保存失败：" + str(out))

    after = open(copy, "rb").read()
    print("\n副本字节是否被改动:", before != after)
    shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
