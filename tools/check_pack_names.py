"""检查 %APPDATA%\\D2RLoader管理器\\versions 下档案目录名的真实字符，定位编码异常。"""
import os
import sys

d = os.path.join(os.environ["APPDATA"], "D2RLoader管理器", "versions")
print("目录:", d)
for n in os.listdir(d):
    print("-" * 60)
    print("repr      :", repr(n))
    print("len       :", len(n))
    print("码点      :", [hex(ord(c)) for c in n])
    weird = [(i, c, hex(ord(c))) for i, c in enumerate(n) if ord(c) > 0x7E or ord(c) < 0x20]
    print("非 ASCII  :", weird)
    try:
        print("按 cp936 还原:", n.encode("utf-8", "surrogateescape").decode("cp936", "replace"))
    except Exception as e:
        print("cp936 还原失败:", e)
    try:
        print("按 latin1 还原:", n.encode("utf-8", "surrogateescape").decode("latin1", "replace"))
    except Exception as e:
        print("latin1 还原失败:", e)
