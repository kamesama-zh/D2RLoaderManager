# -*- coding: utf-8 -*-
"""应用版本号生成与递增工具（单一事实来源：assets/VERSION）。

格式：**年.月.当月第几周.当周第几版**，如 ``26.10.2.00``。

各段规则（2026-10-11 定，与产品确认）：
  1. 年    = 年份后两位（2026 → 26）
  2. 月    = 自然月（10）
  3. 周    = 当月第几周：**从 1 号起每 7 天一周**（1-7 号第 1 周、8-14 第 2 周
     ……即 ceil(日/7)）。选这个定义是因为它与「1 号是星期几」无关，确定、
     可复算；真按星期一对齐会出现第 1 周横跨上个月，反而说不清。
  4. 序号  = 当周第几个版本，两位数 00-99：
     - 当前 VERSION 的**前三段 == 今天的前三段** → 序号 +1（同周发新版）
     - 前三段不同（新的一周 / 新的一月 / 跨年）→ 序号归 00
     - 99 再 +1 会**溢出两位** → 归 00 并打印警告（同一周内发 100 个版本
       属于异常节奏，归零重新计，不静默进位到第五段破坏格式）

用法：
    python tools/bump_version.py               # 递增并写回 assets/VERSION
    python tools/bump_version.py --show        # 只显示计算结果，不写盘
    python tools/bump_version.py --file PATH   # 指定版本文件（默认 assets/VERSION）
    python tools/bump_version.py --today 2026-10-11  # 指定今天（测试用，确定性）

版本号在**打包时**随 assets/VERSION 收进 exe，运行期经 /api/meta 的
``app_version`` 字段暴露给界面（「文件」菜单底部显示）。改了版本号必须
重新打包才生效 —— 这是刻意的：版本号属于「构建产物」，不该运行期漂移。
"""
import argparse
import datetime
import io
import os
import sys

DEFAULT_FILE = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "assets", "VERSION")


def week_of_month(day):
    """当月第几周：1-7 号第 1 周、8-14 第 2 周……（ceil(日/7)）。"""
    return (day + 6) // 7


def expected_prefix(d):
    """按规则算出今天的「年.月.周」前三段。"""
    return "%02d.%d.%d" % (d.year % 100, d.month, week_of_month(d.day))


def parse_version(text):
    """解析版本字符串 → (前三段, 序号 int)。格式非法抛 ValueError。"""
    parts = str(text).strip().split(".")
    if len(parts) != 4:
        raise ValueError("版本必须是 4 段：年.月.周.序号，实际 %r" % text)
    y, m, w, seq = parts
    if not (y.isdigit() and m.isdigit() and w.isdigit() and seq.isdigit()):
        raise ValueError("版本四段都必须是数字，实际 %r" % text)
    if not 1 <= int(m) <= 12:
        raise ValueError("月份段必须在 1-12，实际 %r" % text)
    if not 1 <= int(w) <= 5:
        raise ValueError("周段必须在 1-5（一个月最多 5 个 7 天周），实际 %r" % text)
    if not 0 <= int(seq) <= 99:
        raise ValueError("序号段必须在 00-99，实际 %r" % text)
    return "%s.%s.%s" % (y, m, w), int(seq)


def next_version(cur_text, today):
    """按规则算下一个版本。返回 (新版本串, 说明)。"""
    prefix, seq = parse_version(cur_text)
    today_prefix = expected_prefix(today)
    if prefix == today_prefix:
        new_seq = seq + 1
        note = "同一周内递增：%02d -> %02d" % (seq, new_seq)
        if new_seq > 99:
            new_seq = 0
            note += "（溢出两位，归 00 重新计——同一周 100 个版本属异常节奏）"
    else:
        new_seq = 0
        note = "进入新周期（%s -> %s），序号归 00" % (prefix, today_prefix)
    return "%s.%02d" % (today_prefix, new_seq), note


def main():
    ap = argparse.ArgumentParser(description="应用版本号递增工具")
    ap.add_argument("--file", default=DEFAULT_FILE, help="版本文件路径")
    ap.add_argument("--show", action="store_true", help="只显示，不写盘")
    ap.add_argument("--today", default=None, metavar="YYYY-MM-DD",
                    help="指定今天（默认取系统日期；测试用）")
    args = ap.parse_args()

    today = (datetime.date.fromisoformat(args.today) if args.today
             else datetime.date.today())
    with io.open(args.file, "r", encoding="utf-8") as f:
        cur = f.read().strip()
    new, note = next_version(cur, today)
    print("当前: %s" % cur)
    print("计算: %s（%s）" % (new, note))
    if args.show:
        return 0
    with io.open(args.file, "w", encoding="utf-8") as f:
        f.write(new + "\n")
    print("已写回 %s" % args.file)
    return 0


if __name__ == "__main__":
    sys.exit(main())
