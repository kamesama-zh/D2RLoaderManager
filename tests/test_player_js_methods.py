# -*- coding: utf-8 -*-
"""守卫：玩家模式 player.js 里「调用了的 PD 方法必须有定义」（2026-10-31）。

## 为什么（真实缺陷，不是洁癖）

本轮用脚本重写 `rebuildArgs` 时，批量替换的区间取到了下一个方法
（togglePreset）为止 —— 把夹在中间的 **`writeArgs` 整个函数吞掉了**。
症状极隐蔽：点开关毫无反应、连 toast 都没有（inline onchange 里的
TypeError 被浏览器吞掉），`node --check` 通过、其余单测全绿。
只有 E2E 玩家段（args0 → args1 → args2）才能抓到。

本守卫做静态检查：扫描 player.js 里所有 `this.X(` / `PD.X(` / `self.X(`
调用，减去对象内 `X: [async] function` 定义与常见浏览器 API，剩余即缺失。

反向对照：在「被删函数」形态的合成源码上必须报红（证明有牙齿）。
"""
import io
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "web", "static", "js", "player.js")

#: 调用的「宿主」不是 PD 的常见浏览器/DOM API（按名字排除）
BROWSER = {
    "focus", "click", "value", "checked", "options", "then", "catch", "map",
    "filter", "forEach", "join", "slice", "trim", "push", "test", "replace",
    "split", "includes", "indexOf", "getAttribute", "setAttribute", "remove",
    "querySelector", "querySelectorAll", "getElementById", "addEventListener",
    "insertBefore", "classList", "toggle", "children", "cloneNode",
    "appendChild", "textContent", "dataset", "add", "removeProperty",
    "setProperty", "toISOString", "keys", "assign", "toLowerCase", "length",
    "fill", "startsWith", "endsWith", "locate", "setTimeout", "clearInterval",
    "setInterval", "confirm", "href",
}


def scan(src):
    """返回 (定义集合, 缺失列表)。"""
    defined = set(re.findall(r"^\s{4}([a-zA-Z_][\w]*): (?:async )?function", src, re.M))
    called = set(re.findall(r"(?:this|PD|self)\.([a-zA-Z_][\w]*)\(", src))
    missing = sorted(called - defined - BROWSER)
    return defined, missing


src = io.open(SRC, encoding="utf-8").read()
defined, missing = scan(src)
print(f"  PD 方法定义数：{len(defined)}；调用名（可识别）：{len(defined | BROWSER)}")
print("  PASS 无「调用了但未定义」的方法" if not missing
      else "  FAIL 缺失方法：" + ", ".join(missing))

# 反向对照：把某个方法定义抠掉，扫描必须报红
mut = src.replace("    writeArgs: function (next) {", "    writeArgsGone: function (next) {")
if mut == src:
    print("  FAIL 反向对照失效（找不到 writeArgs 定义）")
    sys.exit(1)
_md, _mm = scan(mut)
reverse_ok = "writeArgs" in _mm
print("  " + ("PASS" if reverse_ok else "FAIL") + " 反向对照：删掉定义后能抓到缺失")

bad = bool(missing) or not reverse_ok
print("\n共 2 项：%s" % ("0 失败" if not bad else "有失败"))
sys.exit(1 if bad else 0)
