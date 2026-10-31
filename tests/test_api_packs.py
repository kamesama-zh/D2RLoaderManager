# -*- coding: utf-8 -*-
"""合并端点 `/api/packs/*` 的**等价性**测试（2026-10-31）。

## 这组测试要证明什么

「版本档案」与「快照」合并成一个页面时，最大的风险不是写不出来，而是
**合并过程中悄悄丢了某个能力**（比如"切换前自动存档"、"改名会改目录"这类
只在特定 kind 上成立的语义）。

所以这里的判据全部是**新旧对照**，不是"看起来对不对"：

  1. **列表等价**：`GET /api/packs` 的条目集合 == 旧 `GET /api/statepacks`
     （packs + auto）∪ 旧 `GET /api/snapshots` 的并集（按路径逐项比）；
  2. **详情等价**：对同一份档案，新旧端点返回的 manifest 必须一致；
  3. **分派正确**：`create` 的 mode=full/scope 各自落到正确的目录、正确的 kind；
  4. ★ **安全网没丢**：`apply` 之后 `auto` 存档必须 **+1**（这是"切坏能救回来"的
     唯一保障，最容易在重构中丢失）；
  5. ★ **改名语义按 kind 分开**：完整档案改名**连目录一起改**（目录名即名字），
     快照改名**只改 manifest.label、目录名不动**（目录名是时间戳，动了就乱序）；
  6. **旧端点仍然可用**（绞杀者模式：新版上线期间旧版不能坏）。

全部在临时沙盒里跑，不碰真实数据目录与游戏目录。
运行：`.venv/Scripts/python.exe tests/test_api_packs.py`
"""
import json
import os
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from fastapi.testclient import TestClient      # noqa: E402
from web import api                            # noqa: E402
from configview import statepack               # noqa: E402

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(("  PASS  " if cond else "  FAIL  ") + name
          + (("   " + str(detail)) if detail else ""))


def w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def wb(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def build_game(root):
    """假游戏目录：三件套 + 全局范围 + 一个模组范围（够建两类档案）。"""
    game = os.path.join(root, "game")
    wb(os.path.join(game, "D2RLoader.exe"), b"MZ fake loader")
    wb(os.path.join(game, "D2RCore.dll"), b"MZ fake core")
    wb(os.path.join(game, "d2rloader.mpq"), b"MPQ fake")

    g = os.path.join(game, "d2rloader")
    w(os.path.join(g, "metadata.json"), json.dumps({"metadata": {"name": "global"}}))
    w(os.path.join(g, "config", "d2rloader.toml"),
      "# D2RLoader 设置\n[general]\nlanguage = \"zhCN\"\n")
    w(os.path.join(g, "config", "charm-inv.toml"), "# 护身符背包\nenabled = true\n")
    wb(os.path.join(g, "plugins", "d2rl-charm-inv.dll"), b"MZ charm")
    w(os.path.join(g, "patches", "level100.json"), '{"version": 1, "patches": []}\n')

    m = os.path.join(game, "Mods", "NewWang", "d2rloader")
    w(os.path.join(m, "config", "d2rloader.toml"), "# 模组覆盖\n[general]\nlanguage = \"enUS\"\n")
    w(os.path.join(m, "config", "xinwang.toml"), "# 新王工具箱\nenabled = true\n")
    wb(os.path.join(m, "plugins", "d2rl-xinwang.dll"), b"MZ toolbox")
    w(os.path.join(m, "metadata.json"), json.dumps(
        {"schemaVersion": 1,
         "metadata": {"name": "NewWang", "modVersion": "0.5.11", "author": "隔壁大王"},
         "d2rloader": {"version": "1.2.0"}}, ensure_ascii=False))
    return game


def main():
    tmp = tempfile.mkdtemp(prefix="d2rl_packs_")
    api.DATA_DIR = os.path.join(tmp, "data")
    api.SETTINGS_PATH = os.path.join(api.DATA_DIR, "settings.json")
    os.makedirs(api.DATA_DIR, exist_ok=True)
    # 翻译缓存隔离（它是 import 时用真实 CACHE_PATH 构造的）
    api.state.translator.cache_path = os.path.join(tmp, "translate_cache.json")
    api.state.translator.cache = {}
    # 免得好巧不巧游戏/loader 在跑 → 写操作全被 409 拦下
    api.gameproc.is_game_running = lambda *a, **k: False
    api.gameproc.which_game_process = lambda *a, **k: ""
    client = TestClient(api.app)

    try:
        game = build_game(tmp)
        api.state.settings = {**api.DEFAULT_SETTINGS, "game_dir": game}
        api.state._pm_cache.clear()
        client.post("/api/scopes/discover", json={"game_dir": game})

        print("\n=== 1. 用新端点建两类档案（mode 分派）===")
        r = client.post("/api/packs/create", json={"mode": "full", "label": "9.9.9-packs"})
        check("[create] mode=full 成功", r.status_code == 200 and r.json().get("ok"),
              r.text[:160])
        full_item = next((p for p in (r.json().get("packs") or [])
                          if p.get("label") == "9.9.9-packs"), None)
        check("[create] mode=full 落在 versions/ 下",
              bool(full_item) and os.path.abspath(full_item["path"]).startswith(
                  os.path.abspath(statepack.versions_dir(api.DATA_DIR))),
              (full_item or {}).get("path"))
        check("[create] mode=full 的 kind 是 state（非 snapshot）",
              (full_item or {}).get("kind") == "state", (full_item or {}).get("kind"))

        r2 = client.post("/api/packs/create", json={"mode": "scope", "scope": "global",
                                                    "label": "全局快照-A"})
        check("[create] mode=scope 成功", r2.status_code == 200 and r2.json().get("ok"),
              r2.text[:160])
        snap_item = next((p for p in (r2.json().get("packs") or [])
                          if p.get("label") == "全局快照-A"), None)
        check("[create] mode=scope 落在 snapshots/ 下",
              bool(snap_item) and os.path.abspath(snap_item["path"]).startswith(
                  os.path.abspath(statepack.snapshots_dir(api.DATA_DIR))),
              (snap_item or {}).get("path"))
        check("[create] mode=scope 的 kind 是 snapshot",
              (snap_item or {}).get("kind") == "snapshot", (snap_item or {}).get("kind"))

        r3 = client.post("/api/packs/create", json={"mode": "bogus"})
        check("[create] 非法 mode → 400", r3.status_code == 400, r3.text[:120])

        print("\n=== 2. ★ 列表等价：新端点 == 旧两个端点的并集 ===")
        new = client.get("/api/packs").json()
        oldp = client.get("/api/statepacks").json()
        olds = client.get("/api/snapshots").json()
        new_paths = {os.path.abspath(p["path"]) for p in new["packs"]}
        old_paths = ({os.path.abspath(p["path"]) for p in oldp["packs"]}
                     | {os.path.abspath(p["path"]) for p in oldp["auto"]}
                     | {os.path.abspath(p["path"]) for p in olds["snapshots"]})
        check("[等价] 条目路径集合完全一致",
              new_paths == old_paths,
              "只在新=%s 只在旧=%s" % (sorted(new_paths - old_paths),
                                       sorted(old_paths - new_paths)))
        check("[等价] 条目数量一致",
              len(new["packs"]) == len(old_paths),
              "%d vs %d" % (len(new["packs"]), len(old_paths)))
        # auto 可能落在**两个**目录（单范围还原→snapshots/、成套切换→versions/），
        # 所以按 kind 统计，而不是按目录数
        old_auto = (len(oldp["auto"])
                    + len([p for p in olds["snapshots"] if p.get("kind") == "auto"]))
        old_snap = len([p for p in olds["snapshots"] if p.get("kind") == "snapshot"])
        check("[等价] 分类计数按 kind 正确（full/auto/snapshot）",
              new["counts"]["full"] == len([p for p in oldp["packs"]
                                            if p.get("kind") in ("state", "loader")])
              and new["counts"]["auto"] == old_auto
              and new["counts"]["snapshot"] == old_snap,
              "%s（对照 auto=%d snap=%d）" % (new["counts"], old_auto, old_snap))
        # 字段级抽查：同一路径的 label / totals / plugin_total 必须一致
        old_by_path = {os.path.abspath(p["path"]): p
                       for p in (oldp["packs"] + oldp["auto"] + olds["snapshots"])}
        mism = []
        for p in new["packs"]:
            o = old_by_path.get(os.path.abspath(p["path"])) or {}
            for k in ("kind", "label", "note", "created_at",
                      "plugin_total", "plugin_enabled", "scope_count"):
                if p.get(k) != o.get(k):
                    mism.append("%s.%s: %r != %r" % (os.path.basename(p["path"]), k,
                                                     p.get(k), o.get(k)))
        check("[等价] ★ 字段逐项一致（kind/label/note/totals/插件数）", not mism,
              "；".join(mism[:4]))
        check("[等价] 目录信息齐全", bool(new["dirs"].get("versions"))
              and bool(new["dirs"].get("snapshots")), str(new["dirs"]))

        print("\n=== 3. 详情等价 ===")
        rf = client.post("/api/packs/detail", json={"path": full_item["path"]})
        ro = client.post("/api/statepacks/detail", json={"path": full_item["path"]})
        check("[detail] 完整档案：新旧 manifest 完全一致",
              rf.status_code == 200 and rf.json().get("manifest") == ro.json().get("manifest"),
              rf.text[:120])
        check("[detail] 带完整性校验结果", "verify" in (rf.json() or {}),
              str(list((rf.json() or {}).keys())))
        rs = client.post("/api/packs/detail", json={"path": snap_item["path"]})
        check("[detail] 快照也能看", rs.status_code == 200 and rs.json().get("ok"),
              rs.text[:120])

        print("\n=== 4. plan-apply 按 kind 分派 ===")
        pf = client.post("/api/packs/plan-apply", json={"path": full_item["path"]})
        df = pf.json() or {}
        check("[plan] 完整档案 → mode=full 且带 diff",
              pf.status_code == 200 and df.get("mode") == "full" and "diff" in df,
              str(list(df.keys())[:8]))
        check("[plan] 完整档案 → 带悬空引用预警字段", "dangling" in df, str(list(df.keys())))
        ps = client.post("/api/packs/plan-apply", json={"path": snap_item["path"]})
        ds = ps.json() or {}
        check("[plan] 快照 → mode=scope 且带失效预警",
              ps.status_code == 200 and ds.get("mode") == "scope"
              and "warnings" in ds and "absent_now" in ds,
              str(list(ds.keys())[:8]))
        check("[plan] 快照 → 带版本比对字段", "version_status" in ds, str(list(ds.keys())))

        print("\n=== 5. ★ apply：安全网（还原前自动存档）没丢 ===")
        before = client.get("/api/packs").json()["counts"]
        ra = client.post("/api/packs/apply", json={"path": snap_item["path"]})
        check("[apply] 快照还原成功", ra.status_code == 200 and ra.json().get("ok"),
              ra.text[:200])
        after = client.get("/api/packs").json()["counts"]
        check("[apply] ★ 还原前自动存档 +1（kind=auto 落在 snapshots/）",
              after["auto"] == before["auto"] + 1,
              "before=%s after=%s" % (before, after))
        check("[apply] 返回里带 mode=scope", (ra.json() or {}).get("mode") == "scope",
              (ra.json() or {}).get("mode"))

        before2 = client.get("/api/packs").json()["counts"]
        ra2 = client.post("/api/packs/apply", json={"path": full_item["path"]})
        check("[apply] 完整档案切换成功",
              ra2.status_code == 200 and ra2.json().get("ok"), ra2.text[:200])
        after2 = client.get("/api/packs").json()["counts"]
        check("[apply] ★ 切换前自动存档 +1",
              after2["auto"] == before2["auto"] + 1,
              "before=%s after=%s" % (before2, after2))

        print("\n=== 6. ★ meta：改名语义按 kind 分开 ===")
        # 6a 快照：只改 label，目录名（时间戳）必须不动
        snap_dir_before = os.path.basename(snap_item["path"])
        rm = client.post("/api/packs/meta", json={"path": snap_item["path"],
                                                  "label": "全局快照-B",
                                                  "note": "换字体之前"})
        mj = rm.json() or {}
        check("[meta] 快照改名 + 改备注都成功", rm.status_code == 200 and mj.get("ok"),
              rm.text[:160])
        check("[meta] ★ 快照目录名没变（仍是时间戳）",
              os.path.basename(mj.get("path") or "") == snap_dir_before,
              "%r → %r" % (snap_dir_before, os.path.basename(mj.get("path") or "")))
        man = mj.get("manifest") or {}
        check("[meta] 快照 manifest.label 已更新",
              man.get("label") == "全局快照-B", man.get("label"))
        check("[meta] 快照 manifest.note 已更新",
              man.get("note") == "换字体之前", man.get("note"))

        # 6b 完整档案：改名要连目录一起改（目录名即名字）
        full_dir_before = os.path.basename(full_item["path"])
        rm2 = client.post("/api/packs/meta", json={"path": full_item["path"],
                                                   "label": "9.9.9-renamed"})
        mj2 = rm2.json() or {}
        check("[meta] ★ 完整档案改名连目录一起改",
              os.path.basename(mj2.get("path") or "") != full_dir_before
              and os.path.isdir(mj2.get("path") or ""),
              "%r → %r" % (full_dir_before, os.path.basename(mj2.get("path") or "")))
        check("[meta] 新目录存在、旧目录已消失",
              not os.path.isdir(full_item["path"]), full_item["path"])
        new_full_path = mj2.get("path")

        # 6c 只改备注（不动 label、不动目录）
        rm3 = client.post("/api/packs/meta", json={"path": new_full_path, "note": "只改备注"})
        mj3 = rm3.json() or {}
        check("[meta] 只改备注时路径不变", mj3.get("path") == new_full_path, mj3.get("path"))
        check("[meta] 备注写入成功",
              (mj3.get("manifest") or {}).get("note") == "只改备注",
              (mj3.get("manifest") or {}).get("note"))

        # 6d 越界路径
        outside = os.path.join(tmp, "not-a-pack")
        os.makedirs(outside, exist_ok=True)
        rm4 = client.post("/api/packs/meta", json={"path": outside, "label": "x"})
        check("[meta] ★ 越界路径被拒（400）", rm4.status_code == 400, rm4.text[:120])

        print("\n=== 7. delete 两类都能删 + 越界被拒 ===")
        # 先造一份新快照来删（保留 snap_item 供后面的旧端点等价检查）
        rn = client.post("/api/packs/create", json={"mode": "scope", "scope": "global",
                                                   "label": "待删快照"})
        victim = next((p for p in (rn.json().get("packs") or [])
                       if p.get("label") == "待删快照"), None)
        check("[delete] 造出待删快照", bool(victim), rn.text[:120])
        rd = client.post("/api/packs/delete", json={"path": victim["path"]})
        check("[delete] 删快照成功", rd.status_code == 200 and rd.json().get("ok") is True,
              rd.text[:120])
        check("[delete] ★ ok 是布尔值（不是旧端点那样的 [true,bytes] 数组）",
              isinstance((rd.json() or {}).get("ok"), bool)
              and isinstance((rd.json() or {}).get("freed"), int),
              str((rd.json() or {}).get("ok")))
        check("[delete] 删完后目录真的没了", not os.path.isdir(victim["path"]))
        rd2 = client.post("/api/packs/delete", json={"path": outside})
        check("[delete] 越界路径被拒（400）", rd2.status_code == 400, rd2.text[:120])
        rd3 = client.post("/api/packs/delete", json={"path": os.path.join(tmp, "nope")})
        check("[delete] 不存在的目录 → 404", rd3.status_code == 404, rd3.text[:120])

        print("\n=== 8. 旧端点仍然可用（绞杀者模式）===")
        check("[旧] GET /api/statepacks 正常",
              client.get("/api/statepacks").status_code == 200)
        check("[旧] GET /api/snapshots 正常",
              client.get("/api/snapshots").status_code == 200)
        check("[旧] POST /api/snapshots/create 仍能建",
              client.post("/api/snapshots/create",
                          json={"scope": "global", "label": "旧端点建的"}).status_code == 200)
        check("[旧] POST /api/statepacks/rename 仍能改名",
              client.post("/api/statepacks/rename",
                          json={"path": new_full_path, "label": "9.9.9-old-api"}
                          ).status_code == 200)

        print("\n=== 9. 合并后列表仍能正确分类（不含刚删掉的）===")
        fin = client.get("/api/packs").json()
        labels = [p.get("label") for p in fin["packs"]]
        check("[收尾] 已删的快照不在列表里", "待删快照" not in labels, str(labels))
        check("[收尾] 改名后的完整档案在列表里", "9.9.9-old-api" in labels, str(labels))
        check("[收尾] auto 存档也在列表里（可被界面看到）",
              any(p.get("kind") == "auto" for p in fin["packs"]),
              str([p.get("kind") for p in fin["packs"]]))

    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n" + "=" * 66)
    bad = 0
    for name, ok, detail in RESULTS:
        if not ok:
            bad += 1
    print("共 %d 项：通过 %d，失败 %d" % (len(RESULTS), len(RESULTS) - bad, bad))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
