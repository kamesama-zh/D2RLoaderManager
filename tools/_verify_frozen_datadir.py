# -*- coding: utf-8 -*-
"""验证「打包态（exe）」能不能找到迁移后的新数据目录。

## 为什么不能只信源码态的结果

`configview/paths.py` 的解析分两条路：

    源码态  default_data_dir() = bundle_dir() = 项目根
    打包态  default_data_dir() = %APPDATA%\\D2RLoader管理器   ← exe 真实行为

迁移时我打桩成「打包态」写指针，那么**只有打包态能读到它**。
如果这里验证成源码态，读到的路径完全不一样（项目根），验证就没意义。

## 怎么精确模拟打包态

PyInstaller onefile 运行时给 `sys` 挂两个属性：
  `sys.frozen = True`
  `sys._MEIPASS = <解包临时目录>`

`paths.is_frozen()` / `bundle_dir()` 就是读这两个。所以设好它们，
`paths` 的整条解析逻辑与真实 exe **完全一致**，而且不起 GUI、不写任何文件。

## 验证的链条（这是「程序重启后仍能找到」的实质）

    ① %APPDATA%\\D2RLoader管理器\\data_dir.txt 存在
    ② 内容 = H:\\D2RLoader管理器
    ③ 该目录真实存在
    ④ read_pointer() 返回它（不是 None —— 否则退回默认目录）
    ⑤ data_dir() 返回它
    ⑥ 该目录里的关键文件（settings.json / versions / plugin-library）都在
    ⑦ 反向：把指针指回默认目录时，read_pointer() 应返回 None（取消语义）
"""
import io
import json
import os
import sys

ROOT = r"F:\AI\wkbud\ConifigStingX"
EXPECT = r"H:\D2RLoader管理器"

# ★ 在 import paths **之前**挂上打包态属性（paths 模块级不缓存它们，
#   但先设好更接近真实：exe 里这两个属性在解释器起来时就有了）。
sys.frozen = True
sys._MEIPASS = ROOT

sys.path.insert(0, ROOT)
from configview import paths as P     # noqa: E402

OK, FAIL = [], []


def check(cond, msg, detail=""):
    (OK if cond else FAIL).append(msg)
    print("  %s %s%s" % ("ok  " if cond else "FAIL", msg,
                         ("  -> " + detail) if detail else ""))


print("== 打包态模拟验证 ==")
print("  sys.frozen   =", getattr(sys, "frozen", None))
print("  sys._MEIPASS =", getattr(sys, "_MEIPASS", None))
check(P.is_frozen(), "is_frozen() 为 True（确实是打包态分支）")

default_dir = P.default_data_dir()
pointer = P.pointer_path()
print("\n  default_data_dir() =", default_dir)
print("  pointer_path()     =", pointer)
check(os.path.normcase(default_dir).startswith(
        os.path.normcase(os.environ["APPDATA"])),
      "默认目录在 %APPDATA% 下（与真实 exe 一致）",
      default_dir)

# ① 指针文件存在
check(os.path.isfile(pointer), "① 指针文件存在")

# ② 内容
content = ""
if os.path.isfile(pointer):
    with io.open(pointer, encoding="utf-8") as f:
        content = f.read().strip()
print("  指针内容 =", content)
check(content == EXPECT, "② 指针内容 = 新数据目录", content)

# ③ 目录存在
check(os.path.isdir(content) if content else False,
      "③ 指针指向的目录真实存在", content)

# ④ read_pointer()
got = P.read_pointer()
print("  read_pointer() =", got)
check(got is not None, "④ read_pointer() 不是 None（没有退回默认目录）")
check(bool(got) and os.path.normcase(os.path.abspath(got))
      == os.path.normcase(EXPECT), "④ read_pointer() = 新数据目录")

# ⑤ data_dir()
d = P.data_dir()
print("  data_dir() =", d)
check(os.path.normcase(os.path.abspath(d)) == os.path.normcase(EXPECT),
      "⑤ data_dir() = 新数据目录")

# ⑥ 关键文件在
for name in ("settings.json", "versions", "plugin-library", "state",
             "mods-src", "backups"):
    p = os.path.join(d, name)
    check(os.path.exists(p), "⑥ 新位置有 %s" % name)

# ⑦ 取消语义：指针指回默认目录时应该返回 None
save = None
if os.path.isfile(pointer):
    with io.open(pointer, encoding="utf-8") as f:
        save = f.read()
try:
    P.write_pointer(default_dir)
    check(P.read_pointer() is None, "⑦ 指针指回默认目录时 read_pointer() 返回 None")
finally:
    if save is not None:
        with io.open(pointer, "w", encoding="utf-8") as f:
            f.write(save)

# 收尾：确认指针已恢复
with io.open(pointer, encoding="utf-8") as f:
    check(f.read().strip() == EXPECT, "收尾：指针已恢复为新数据目录")

print("\n== 通过 %d，失败 %d ==" % (len(OK), len(FAIL)))
for m in FAIL:
    print("  - " + m)
sys.exit(0 if not FAIL else 1)
