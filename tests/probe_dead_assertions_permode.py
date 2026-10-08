# -*- coding: utf-8 -*-
"""★ 死断言筛查 #2：分包捕获（real / sandbox 各存一份 DOM），把候选按段归属。

## 为什么需要它（#1 的局限）

`e2e_ui.py` 把两段结果**合并**（`res1|res2`，见 `e2e_ui.py:882-883`）。
所以用「静态键 − 合并输出」只能得到**候选**，**分不清**：
  (a) 这条只在 real 段跑过； (b) 只在 sandbox 段跑过； (c) 两段都没跑过。
本脚本**分段**跑：分别访问 `/_e2e.html?mode=real` 与 `?mode=sandbox`，各存一份 DOM，
各自解析 `<div id="out">`，得到 `K_real`、`K_sandbox`，再算
`K_static − (K_real ∪ K_sandbox)`，并**逐条给出归属**。

## 怎么跑

    .venv/Scripts/python.exe tests/probe_dead_assertions_permode.py

复用 `tests/e2e_ui.py` 的 `build_sandbox / start_server / run_e2e`（不重造轮子）。
真实段**只读**；写操作全在临时沙盒。

## 期望 / 输出

- 每个候选键标 `real` / `sandbox` / `neither`；`neither` = 真正两段都没执行。
- 顺带做 `||` 护栏：`<div id="out">` 里以 `||` 分隔、却**不含 `=`** 的碎片
  = 某个值里含 `||`（会吞键），正常应为 0。各段分别报。

## 实现约束

本项目测试纪律要求**探针里不许用正则**（正则转义在写文件时极易被 shell / Python
吃掉，已踩过一次）。所以 `static_push_keys` 与 `parse_out` 全部用 `str.find` 手写，
不 import re。

放 tests/ 下（非 test_ 前缀，不被全量单测扫到）。
"""
import os
import sys
import tempfile
import urllib.parse

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import e2e_ui as E  # noqa: E402

PROBE = os.path.join(_ROOT, "web", "static", "_e2e.html")


def _is_ident_char(ch):
    """近似 re 的 `\\w`（含 CJK）+ 点号 —— 用于负向后顾 `(?<![\\w.])`。"""
    return ch.isalnum() or ch == "_" or ch == "."


def static_push_keys():
    """抽出所有 `push("<字面量>")` 的键。零正则（同 probe_dead_assertions.py）。"""
    src = open(PROBE, encoding="utf-8").read()
    keys = []
    i = 0
    while True:
        j = src.find("push(", i)
        if j < 0:
            break
        i = j + 5
        if j > 0 and _is_ident_char(src[j - 1]):
            continue
        k = j + 5
        while k < len(src) and src[k] in " \t\n\r":
            k += 1
        if k >= len(src):
            break
        q = src[k]
        if q != '"' and q != "'":
            continue
        e = src.find(q, k + 1)
        if e < 0:
            continue
        keys.append(src[k + 1:e])
    return set(keys)


def parse_out(dom):
    """锚 <div id="out">，别用 RESULT||（<script> 源码里也有该字面量）。零正则。"""
    anchor = '<div id="out">RESULT||'
    j = dom.find(anchor)
    if j < 0:
        return None, None
    k = dom.find("</div>", j)
    if k < 0:
        return None, None
    raw = dom[j + len(anchor):k].replace("<br>", "\n")
    res, bad = {}, []
    for it in raw.split("||"):
        if it == "":
            continue
        if "=" not in it:
            bad.append(it)     # 值里含 "||" 会到这（吞键迹象）
            continue
        key, _, v = it.partition("=")
        res[key.strip()] = v.strip()
    return res, bad


def main():
    from web import api

    real_data = os.path.join(os.environ.get("APPDATA", ""), "D2RLoader管理器")
    if not os.path.isdir(real_data):
        print("找不到真实数据目录：", real_data)
        return 1

    api.state.translator.cache_path = os.path.join(
        tempfile.gettempdir(), "d2rl_e2e_cache.json")
    api.state.translator.cache = {}
    api.OPEN_STUB = None

    port = E.free_port()
    E.start_server(port)

    # ---------- 段 1：real（只读） ----------
    api.DATA_DIR = real_data
    api.SETTINGS_PATH = os.path.join(real_data, "settings.json")
    api.state._pm_cache.clear()
    api.state.tabs.clear()
    print("=== [1/2] real 段 ===")
    dom1 = E.run_e2e(f"http://127.0.0.1:{port}/_e2e.html?mode=real")
    open(os.path.join(_ROOT, "_after_e2eui_real.dom"), "w",
         encoding="utf-8", errors="replace").write(dom1)
    k_real, bad1 = parse_out(dom1)
    if k_real is None:
        print("real 段没产出 RESULT")
        return 1

    # ---------- 段 2：sandbox ----------
    sb = E.build_sandbox()
    h6bool = E._read_bool(sb["h6copy"])
    api.DATA_DIR = sb["data"]
    api.SETTINGS_PATH = os.path.join(sb["data"], "settings.json")
    api.state.settings = {**api.DEFAULT_SETTINGS, "game_dir": sb["game"],
                          "current_scope": "global", "theme": "dark"}
    api.state.translator.settings = api.state.settings
    api.state._pm_cache.clear()
    api.state.tabs.clear()
    url2 = (f"http://127.0.0.1:{port}/_e2e.html?mode=sandbox"
            f"&h6toml={urllib.parse.quote(sb['h6copy'])}&h6bool={h6bool}"
            f"&relzip={urllib.parse.quote(sb['zip_path'])}"
            f"&emptypack={urllib.parse.quote(sb['epack'])}"
            f"&e1pkg={urllib.parse.quote(sb['e1_pkg'])}"
            f"&e1pkgnocfg={urllib.parse.quote(sb['e1_pkg_nocfg'])}"
            f"&i5base={urllib.parse.quote(sb['i5base'])}")
    real_tb = api.state.translator.translate_batch
    api.state.translator.translate_batch = \
        lambda texts, **kw: {t: "中:" + t for t in texts}
    print("=== [2/2] sandbox 段 ===")
    try:
        dom2 = E.run_e2e(url2)
    finally:
        api.state.translator.translate_batch = real_tb
    open(os.path.join(_ROOT, "_after_e2eui_sandbox.dom"), "w",
         encoding="utf-8", errors="replace").write(dom2)
    k_sb, bad2 = parse_out(dom2)
    if k_sb is None:
        print("sandbox 段没产出 RESULT")
        return 1

    stat = static_push_keys()
    union = set(k_real) | set(k_sb)
    never = sorted(stat - union)

    print("\n== 键数 ==")
    print("  K_static            :", len(stat))
    print("  K_real              :", len(k_real))
    print("  K_sandbox           :", len(k_sb))
    print("  K_real ∪ K_sandbox  :", len(union))
    print("  K_real ∩ K_sandbox  :", len(set(k_real) & set(k_sb)))

    print("\n== 静态有 / 两段都无（真正两段都没执行）==")
    if never:
        for k in never:
            print("   %-26s real=%s sandbox=%s"
                  % (k, k in k_real, k in k_sb))
    else:
        print("   无")

    print("\n== 只在某段执行（静态有、另一段无）==")
    only_real = sorted(set(k_real) - set(k_sb))
    only_sb = sorted(set(k_sb) - set(k_real))
    print("   只在 real :", only_real)
    print("   只在 sandbox:", only_sb)

    print("\n== `||` 护栏（值里含 '||' 会吞键；正常应各为 0）==")
    print("   real 段无'='碎片   :", len(bad1), bad1[:5])
    print("   sandbox 段无'='碎片:", len(bad2), bad2[:5])
    return 0


if __name__ == "__main__":
    sys.exit(main())
