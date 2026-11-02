# -*- coding: utf-8 -*-
"""「排序依据」芯片编辑器守卫（2026-11-03 用户要求：不能只是一个截断的文本框）。

钉住的六件事：
  1. 声明：sortKeys 是 keylist，带非空 choices（value/label/desc）
  2. 校验：keylist 缺 choices 要被 validate_decl 拒绝
  3. 视图：JSON 数组**不会被「值是什么类型」覆盖回 list**（本轮踩到的真坑）
  4. 前端：optionRow 把 keylist 路由到整行渲染；keyBody 给序号/换位/删除
  5. 写盘：keySet 走 writeOption，失败回滚到上一次成功的值
  6. 解析：keyItems / keyToken 在 node 里真跑（JSON 与 TOML 两种字面量）
"""
import io
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

_ok = _fail = 0


def _fn_body(js, name):
    """按大括号配平抠出 `name: function (...) {...}` 的完整正文。"""
    import re as _re
    m = _re.search(r"\n    " + _re.escape(name) + r": (?:async )?function[^\n]*\{", js)
    if not m:
        return ""
    i = m.end() - 1
    depth = 0
    for j in range(i, min(len(js), i + 20000)):
        if js[j] == "{":
            depth += 1
        elif js[j] == "}":
            depth -= 1
            if depth == 0:
                # 从 "keyItems: function (...)" 的头一起返回，拼进对象字面量才合法
                return js[m.start() + 5:j + 1]
    return ""


def check(name, cond, extra=""):
    global _ok, _fail
    if cond:
        _ok += 1
        print("  PASS " + name)
    else:
        _fail += 1
        print("  FAIL " + name + (("  | " + str(extra)[:220]) if extra else ""))


def main():
    from configview import player_options as po

    print("\n=== 1. 声明 ===")
    decl, src, err = po.load_decl("d2rl-auto-organize.json", r"C:\__n__")
    check("声明能加载", decl is not None, err)
    opt = None
    for g in decl["groups"]:
        for o in g["options"]:
            if o.get("key") == "sortKeys":
                opt = o
    check("找到 sortKeys", opt is not None)
    check("类型是 keylist", (opt or {}).get("type") == "keylist",
          (opt or {}).get("type"))
    ch = (opt or {}).get("choices") or []
    check("给了非空 choices", len(ch) >= 5, len(ch))
    check("每条 choice 都有 value/label",
          all(c.get("value") and c.get("label") for c in ch), ch)
    check("每条 choice 都有说明（鼠标停上去能看懂）",
          all(c.get("desc") for c in ch), [c.get("value") for c in ch if not c.get("desc")])
    check("默认那几个键都在（type/name/sprite/size/code）",
          {"type", "name", "sprite", "size", "code"} <=
          {c["value"] for c in ch}, [c["value"] for c in ch])

    print("\n=== 2. 校验：keylist 缺 choices 要报错 ===")
    bad = {"target": "x.json", "title": "x", "groups": [
        {"name": "常用", "options": [{"key": "k", "label": "K", "type": "keylist"}]}]}
    errs = po.validate_decl(bad)
    check("缺 choices 被拒绝", any("keylist" in e for e in errs), errs)
    bad["groups"][0]["options"][0]["choices"] = [{"value": "a"}]
    errs2 = po.validate_decl(bad)
    check("choice 缺 label 被拒绝", any("choices[0]" in e for e in errs2), errs2)
    bad["groups"][0]["options"][0]["choices"] = [{"value": "a", "label": "A"}]
    check("补齐后通过", po.validate_decl(bad) == [], po.validate_decl(bad))

    print("\n=== 3. 视图：keylist 不许被值的类型覆盖 ===")
    api = io.open(os.path.join(ROOT, "web", "api.py"), encoding="utf-8").read()
    src_py = io.open(os.path.join(ROOT, "configview", "player_options.py"),
                     encoding="utf-8").read()
    check("保留声明类型的补丁在（JSON 分支）",
          'if o.get("type") == "keylist" and isinstance(val, list)' in src_py, "")
    txt = io.open(os.path.join(ROOT, "configview", "player_options_builtin",
                               "d2rl-auto-organize.json"), encoding="utf-8").read()
    # 用内置声明 + 一份最小 JSON 配置跑一遍 build_view，确认类型不被改回 list
    cfg = json.dumps({"sortKeys": ["type", "name", "size"], "enabled": True})
    view = po.build_view(cfg, decl, game_root="", data_dir="")
    got = None
    for g in view["groups"]:
        for o in g["options"]:
            if o["key"] == "sortKeys":
                got = o
    check("视图里仍是 keylist", (got or {}).get("type") == "keylist",
          (got or {}).get("type"))
    check("带上 choices", len((got or {}).get("choices") or []) >= 5, "")
    check("带上 jpath（写盘要按路径定位）",
          bool((got or {}).get("jpath")), (got or {}).get("jpath"))

    print("\n=== 4. 前端结构 ===")
    js = io.open(os.path.join(ROOT, "web", "static", "js", "player.js"),
                 encoding="utf-8").read()
    check("optionRow 把 keylist 路由到整行",
          'if (o.type === "keylist") return this.keylistRow' in js, "")
    for m in ("keylistRow", "keyBody", "keyDraw", "keySet", "keyMove", "keyDel",
              "keyMenu", "keyAdd", "keyCustom", "keyDragStart", "keyDrop"):
        check("有 %s" % m, ("    %s: function" % m) in js or
              ("    %s:" % m) in js)
    body = js[js.index("    keyBody: function"):js.index("    keyHintHtml: function")]
    check("芯片带序号", 'class="kn"' in body, "")
    check("芯片带换位按钮", 'PD.keyMove(this,-1)' in body and 'PD.keyMove(this,1)' in body, "")
    check("芯片带删除按钮", "PD.keyDel(this)" in body, "")
    check("整行可拖动", "draggable" in js and "PD.keyDragStart" in js, "")
    check("行内校验提示（未知键/重复/空列表）",
          "不是插件自带的口径" in js and "重复了" in js and "列表是空的" in js, "")
    check("写失败要回滚（不许界面骗人）",
          "box.dataset.items = prev" in js, "")
    check("写盘走 writeOption（复用现有链路）",
          "this.writeOption(box.dataset.path" in js, "")

    print("\n=== 5. node 真跑解析函数 ===")
    node = None
    for c in ("node", r"C:\Program Files\nodejs\node.exe"):
        try:
            subprocess.run([c, "--version"], capture_output=True, check=True)
            node = c
            break
        except Exception:                          # noqa: BLE001
            pass
    if not node:
        check("node 可用（跳过 5）", True, "node 不可用")
    else:
        code = ("var PD = {\n  %s,\n  %s,\n  %s\n};\n" %
                (_fn_body(js, "keyItems"), _fn_body(js, "keyToken"),
                 _fn_body(js, "keyChoice")))
        probe = code + """
var out = [];
function t(name, got, want) {
  out.push((JSON.stringify(got) === JSON.stringify(want) ? "PASS " : "FAIL ")
    + name + " | " + JSON.stringify(got));
}
t("JSON 字面量", PD.keyItems('["type", "name"]'), ["type", "name"]);
t("TOML 字面量（单引号）", PD.keyItems("['type', 'footprint']"),
  ["type", "footprint"]);
t("逗号串（视图给的就是这种）", PD.keyItems("type, footprint, sprite"),
  ["type", "footprint", "sprite"]);
t("空数组", PD.keyItems("[]"), []);
t("空字符串", PD.keyItems(""), []);
t("带空格", PD.keyItems('[ "a" , "b" ]'), ["a", "b"]);
t("组装 token", PD.keyToken(["a", "b"]), '["a", "b"]');
t("组装空", PD.keyToken([]), "[]");
t("找得到", (PD.keyChoice([{value: "type", label: "T"}], "TYPE") || {}).label, "T");
t("找不到返回 null", PD.keyChoice([{value: "type", label: "T"}], "nope"), null);
console.log(out.join("\\n"));
"""
        tmp = os.path.join(ROOT, "tools", "_keylist_probe.js")
        io.open(tmp, "w", encoding="utf-8", newline="\n").write(probe)
        try:
            r = subprocess.run([node, tmp], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=60)
            lines = [x for x in (r.stdout or "").splitlines() if x.strip()]
            for x in lines:
                check("node: " + x.split(" ", 1)[1], x.startswith("PASS"),
                      "" if x.startswith("PASS") else x)
            if not lines:
                check("node 探针有输出", False, (r.stderr or "")[:200])
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass

    print("\n结果：%d 项通过，%d 项失败" % (_ok, _fail))
    return 0 if _fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
