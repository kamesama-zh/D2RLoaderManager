# -*- coding: utf-8 -*-
"""A5 取证：真实样本里到底出现过哪些**说明文件名**（只读统计）。

不猜，先把 `实验用插件包\\for d2rloader\\` 所有包顶层（深度 2）的
`.md` / `.txt` 名字列出来，看中文名说明到底长什么样。
"""
import collections
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = os.path.join(ROOT, "实验用插件包", "for d2rloader")

if not os.path.isdir(BASE):
    print("样本目录不存在：%s" % BASE)
    sys.exit(1)

depth0 = BASE.count(os.sep)
names = collections.Counter()
for dp, dn, fn in os.walk(BASE):
    if dp.count(os.sep) - depth0 > 1:
        continue          # 只看包顶层与一层子目录
    for f in fn:
        low = f.lower()
        if low.endswith((".md", ".txt")):
            names[f] += 1

print("=== 包顶层/一层的 .md .txt 文件名（按出现次数）===")
for n, c in names.most_common(60):
    print("%3d  %s" % (c, n))

# ⚠️ 只扫解压开的文件夹会漏：`使用说明.md` 是在 **zip 包里**，
#    磁盘上没有解压版。所以必须再把 zip 的成员列一遍。
print("\n=== 各 zip 包里的 .md / .txt 成员 ===")
import zipfile
zip_docs = collections.Counter()
zip_root = os.path.join(ROOT, "实验用插件包")
for fn in sorted(os.listdir(zip_root)):
    if not fn.lower().endswith(".zip"):
        continue
    p = os.path.join(zip_root, fn)
    try:
        with zipfile.ZipFile(p) as z:
            for m in z.namelist():
                low = m.lower()
                if low.endswith((".md", ".txt")):
                    zip_docs[m] += 1
                    print("   %s  ->  %s" % (fn, m))
    except (OSError, zipfile.BadZipFile) as ex:
        print("   %s  读不了：%s" % (fn, ex))

print("\n=== 汇总 ===")
print("不同文件名总数：%d" % len(names))
en = [n for n in names if n.lower().startswith("readme")]
zh = [n for n in names if not n.lower().startswith("readme")
      and any("\u4e00" <= ch <= "\u9fff" for ch in n)]
print("以 readme 开头（现有规则能认）：%d 种 -> %s" % (len(en), sorted(en)[:10]))
print("含中文且非 readme（现有规则**认不出**）：%d 种 -> %s" % (len(zh), sorted(zh)[:20]))
