# -*- coding: utf-8 -*-
"""玩家模式「启动参数重组」规则测试（2026-10-31，用户实测反馈后固化）。

## 为什么要有这条

首版 `rebuildArgs` 把「所有预置 flag 剥掉再按 PRESETS 顺序拼回」——
用户实测发现：只是打开一个「无声音」，整个 launch_arguments 的**顺序全变了**
（`-w -skiplogovideo -seed 446413409 -enablerespec -txt` →
`-w -txt -skiplogovideo -enablerespec -seed 446413409`）。语义等价但会改动
用户配置的既有写法，属不可接受的副作用。

现行规则（本测试钉住）：
  ① 原串顺序原样保留；② 关掉的预置 flag 原地删除（-seed 连值删）；
  ③ 新勾选的 flag 追加到末尾；④ 手填的未知参数一律原样保留。

## 怎么跑

从 `web/static/js/player.js` **程序化截取** PRESETS 与 rebuildArgs 的源码文本，
拼成最小 node 程序执行 —— 测的是真实源码，不是手抄副本。
"""
import io
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "web", "static", "js", "player.js")

src = io.open(SRC, encoding="utf-8").read()
mp = re.search(r"var PRESETS = \[[\s\S]*?\];", src)
if not mp:
    print("FAIL  PRESETS 截取失败（player.js 结构变了？）")
    sys.exit(1)
start = src.find("    rebuildArgs: function (changes) {")
end = src.find("    togglePreset: function (id) {")
if start < 0 or end <= start:
    print("FAIL  rebuildArgs 截取失败（player.js 结构变了？）")
    sys.exit(1)
body = src[start:end].rstrip()

js = mp.group(0) + r"""
var PRESET_FLAGS = PRESETS.map(function(p){return p.flag;});
const PD = {
  _args: '',
  argsTokens: function(){ return this._args.split(/\s+/).filter(Boolean); },
  presetOn: function(p){ return this.argsTokens().indexOf(p.flag) >= 0; },
  seedValue: function(){ var t = this.argsTokens(); var i = t.indexOf('-seed'); return i>=0 ? (t[i+1]||'') : ''; },
""" + body + r"""
};
function run(args, changes){ PD._args = args; return PD.rebuildArgs(changes); }
const cases = [
  ["-w -skiplogovideo -seed 446413409 -enablerespec -txt", {noSound:true},
   "-w -skiplogovideo -seed 446413409 -enablerespec -txt -ns"],
  ["-w -skiplogovideo -seed 446413409 -enablerespec -txt", {window:false},
   "-skiplogovideo -seed 446413409 -enablerespec -txt"],
  ["-w -skiplogovideo -seed 446413409 -enablerespec -txt", {seedValue:"123"},
   "-w -skiplogovideo -seed 123 -enablerespec -txt"],
  ["-foo bar -w", {noSound:true},
   "-foo bar -w -ns"],
  ["-w -seed 446413409 -txt", {seed:false},
   "-w -txt"],
  ["-w -txt", {}, "-w -txt"],
  ["", {window:true}, "-w"],
  // ---- 2026-11-01：加 -locale ENUS（固定值参数）后不能影响上面的既有规则 ----
  // 开：追加 flag + 它的固定值
  ["-w -txt", {locale:true}, "-w -txt -locale ENUS"],
  // 关：flag 和值一起删，别留个裸 -locale 去吃后面的参数
  ["-w -locale ENUS -txt", {locale:false}, "-w -txt"],
  // 原位保留：开别的参数不能把 locale 挪到末尾
  ["-locale ENUS -w", {noSound:true}, "-locale ENUS -w -ns"],
  // 文件里是别的语言时**不许**被改回 ENUS（玩家自己选的 zhCN 得留着）
  ["-locale zhCN -w", {window:false}, "-locale zhCN"],
  // 两个带值参数互不串味：改种子不能碰 locale，反之亦然
  ["-locale ENUS -seed 446413409 -w", {seedValue:"123"},
   "-locale ENUS -seed 123 -w"],
  ["-locale ENUS -seed 446413409 -w", {locale:false},
   "-seed 446413409 -w"],
  // 裸 -locale（值丢了）和裸 -seed 一样处理：不凭空造值，直接清掉这个坏参数
  ["-w -locale", {noSound:true}, "-w -ns"]
];
let bad = 0;
for (const c of cases){
  const got = run(c[0], c[1]);
  const ok = got === c[2];
  if (!ok) bad++;
  console.log((ok ? "PASS  " : "FAIL  ") + (c[0] || "(空)") + "  " + JSON.stringify(c[1]) +
              (ok ? "" : "   期望[" + c[2] + "] 实得[" + got + "]"));
}
console.log("共 " + cases.length + " 项：" + (cases.length - bad) + " 通过，" + bad + " 失败（含顺序保持）");
process.exit(bad ? 1 : 0);
"""

fd, tmp = tempfile.mkstemp(suffix=".mjs", prefix="pd_args_")
os.close(fd)
try:
    io.open(tmp, "w", encoding="utf-8").write(js)
    r = subprocess.run(["node", tmp], capture_output=True, text=True)
    print(r.stdout.rstrip())
    if r.returncode:
        sys.exit(1)
finally:
    try:
        os.remove(tmp)
    except OSError:
        pass
