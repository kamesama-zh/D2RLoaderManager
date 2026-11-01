# -*- coding: utf-8 -*-
"""「行索引越界」守卫（2026-11-01 用户反馈：新增的条目改不动，一保存还把新增的行抹掉）。

根因：新增/删除行、改表格格这些端点**绕过 tab** 直接写文件，而 `/api/open`
默认复用已打开的同路径 tab —— tab 里的 lines 还是旧行数。视图（直读磁盘）
给出的 idx 落在旧 lines 之外 → 400「行索引越界」；更糟的是随后的 save 会用
旧内容整份写回，把新增的行整段抹掉。

钉住五件事：
  1. 绕过 tab 的写盘端点（table-add / table-del / table-cell）写完要
     `state.reload_tabs_for(path)`，把开着 tab 重读成最新内容
  2. `/api/open` 复用 tab 时，若该 tab 没被改过而磁盘已变 → 自动重读（自愈）
  3. `/api/open?fresh=1` 强制不复用
  4. `save` 发现磁盘被别处改过 → 409 拒绝（而不是把改动盖掉），并重读
  5. 正常流程（update → save）不受影响，新增的行留下来
"""
import io
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_ok = _fail = 0


def check(name, cond, extra=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print("  PASS " + name)
    else:
        _fail += 1
        print("  FAIL " + name + (("  | " + str(extra)[:200]) if extra else ""))


def _sections(text):
    return sum(1 for l in text.splitlines()
               if l.strip().startswith("[buttons."))


CFG = """# 测试用配置
[stash-quick-pages]
enabled = true

[buttons.1]
label = "one"
page = 10
color = "#FFFFFF"

[buttons.2]
label = "two"
page = 20
color = "#FFA733"
"""


def main():
    import web.api as api
    from fastapi.testclient import TestClient
    import configview.gameproc as gp

    tmp = tempfile.mkdtemp(prefix="rowadd_")
    try:
        game = os.path.join(tmp, "game")
        cfgdir = os.path.join(game, "d2rloader", "config")
        os.makedirs(cfgdir)
        for n in ("D2RLoader.exe", "d2rloader.mpq"):
            io.open(os.path.join(game, n), "w").write("MZ")
        cfg = os.path.join(cfgdir, "zz-rowadd.toml")
        io.open(cfg, "w", encoding="utf-8", newline="\n").write(CFG)

        old_game = api.state.settings.get("game_dir")
        api.state.settings["game_dir"] = game
        gp.is_game_running = lambda *a, **k: False
        gp.which_game_process = lambda *a, **k: ""
        gp.assert_not_running = lambda *a, **k: True
        try:
            c = TestClient(api.app)
            before = _sections(io.open(cfg, encoding="utf-8").read())

            print("\n=== 1. 先开 tab，再「新增」一条 ===")
            tid = c.post("/api/open", params={"path": cfg}).json()["tab_id"]
            n0 = len(api.state.tab(tid).lines)
            r = c.post("/api/player/options/table-add",
                       json={"path": cfg, "table": "buttons"})
            check("新增成功", r.status_code == 200, r.text[:120])
            text = io.open(cfg, encoding="utf-8").read()
            check("文件里多了一段", _sections(text) == before + 1, _sections(text))
            check("开着的 tab 被重读（行数跟上）",
                  len(api.state.tab(tid).lines) > n0,
                  "%d -> %d" % (n0, len(api.state.tab(tid).lines)))

            print("\n=== 2. 改新增那一行的文字，不许越界 ===")
            # 新加那一段的 label 行号：直接找含 `label = "one"` 的那一行的副本
            lines = api.state.tab(tid).lines
            hit_idx = None
            seen_third = 0
            for i, ln in enumerate(lines):
                if ln.kind == "section" and (ln.raw or "").strip() == "[buttons.3]":
                    seen_third = i
                if seen_third and ln.kind == "entry" and ln.key == "label":
                    hit_idx = i
                    break
            check("在新段里找到 label 行", hit_idx is not None, hit_idx)
            r = c.post("/api/tab/%s/update" % tid,
                       json={"idx": hit_idx, "value": "three"})
            check("改文字返回 200（不再「行索引越界」）", r.status_code == 200,
                  r.text[:140])

            print("\n=== 3. 保存：新增的段不许被抹掉 ===")
            r = c.post("/api/tab/%s/save" % tid,
                       json={"allow_while_running": False})
            check("保存成功", r.status_code == 200, r.text[:140])
            text = io.open(cfg, encoding="utf-8").read()
            check("文件里仍是 %d 段" % (before + 1),
                  _sections(text) == before + 1, _sections(text))
            check("新段的值写进去了", 'label = "three"' in text,
                  [l for l in text.splitlines() if "three" in l][:2])

            print("\n=== 4. 磁盘被别处改过：保存要拒绝，不许覆盖 ===")
            io.open(cfg, "a", encoding="utf-8").write("\n# 外部改的一笔\n")
            r = c.post("/api/tab/%s/save" % tid,
                       json={"allow_while_running": False})
            check("返回 409 并说明原因", r.status_code == 409, r.text[:160])
            check("外部那笔还在（没被盖掉）",
                  "外部改的一笔" in io.open(cfg, encoding="utf-8").read())
            check("拒绝后 tab 已重读成最新内容",
                  api.state.tab(tid).disk_sig == api._file_sig(cfg))

            print("\n=== 5. /api/open 的自愈与 fresh ===")
            # tab 未修改 + 磁盘变了 → 复用时应自动重读
            io.open(cfg, "a", encoding="utf-8").write("# 又改一笔\n")
            sig0 = api.state.tab(tid).disk_sig
            j = c.post("/api/open", params={"path": cfg}).json()
            check("复用同一个 tab（前端手里 id 不失效）", j["tab_id"] == tid,
                  j["tab_id"])
            check("复用时就地自愈（指纹已更新）",
                  api.state.tab(tid).disk_sig != sig0)
            j2 = c.post("/api/open", params={"path": cfg, "fresh": 1}).json()
            check("fresh=1 不复用（另起一个 tab）", j2["tab_id"] != tid,
                  j2["tab_id"])
        finally:
            api.state.settings["game_dir"] = old_game
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n结果：%d 项通过，%d 项失败" % (_ok, _fail))
    return 0 if _fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
