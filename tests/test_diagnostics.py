# -*- coding: utf-8 -*-
"""玩家诊断包（configview/diagnostics.py）测试。

## 这条链最不能错的是「脱敏」与「体积」

诊断包的用途是把玩家机器上的日志发给我们。一旦脱敏漏了，玩家的
Windows 用户名、游戏路径、甚至密钥就随着 zip 流出去了 —— 这是**不可撤回**的。

所以本文件的核心是**反向对照**：造一份**确定含** `C:\\Users\\张三`、
游戏绝对路径、`token=xxx` 的假日志，打包后**逐条目搜**，断言一个都不在包里。
只断言「函数返回 ok」是没有意义的 —— 那种断言在脱敏完全失效时也会通过。

体积侧钉三件事：单文件尾部截断、组预算、总预算。实测备份区存在 76 MB 的
`*.hits.log`，不设上限时诊断包会大到发不出去。
"""

import io
import os
import shutil
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from configview import diagnostics as dg  # noqa: E402

ok, bad = [], []


def check(cond, label, detail=""):
    (ok if cond else bad).append(
        label + (("  | " + str(detail)) if detail and not cond else ""))


TMP = tempfile.mkdtemp(prefix="diagtest-")
GAME = os.path.join(TMP, "D2R 游戏")
MOD = "TestMod"


def _w(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


# 造一份「必然含敏感信息」的日志：用户名、游戏路径、密钥、UNC 路径
SECRET_LOG = (
    "2026-12-13 05:00:00 INFO open C:\\Users\\张三\\Documents\\d2r\\a.txt\n"
    "2026-12-13 05:00:01 INFO game dir = " + GAME + "\\Mods\\TestMod\n"
    # ★ 正斜杠形态：Unity / 插件大量这么打，第一版脱敏漏了它（验收时抓到的真实漏网）
    "2026-12-13 05:00:01 INFO fwd " + GAME.replace("\\", "/") + "/Mods/TestMod\n"
    "2026-12-13 05:00:02 INFO token=abcd1234efgh\n"
    '2026-12-13 05:00:03 CONFIG {"baidu_secret": "sk-real-secret-value"}\n'
    "2026-12-13 05:00:04 INFO \\\\SERVER\\share\\d2r\\b.txt\n"
    # 旧安装目录（同层兄弟）：实测日志里确有 H:\gamess\D2r3.29777 这种历史路径
    "2026-12-13 05:00:05 INFO old " + os.path.dirname(GAME) + "\\OldInstall\\x.txt\n"
)


def build_fixture():
    _w(os.path.join(GAME, "d2rloader", "logs", "d2rloader.log"), SECRET_LOG)
    _w(os.path.join(GAME, "d2rloader", "logs", "small.log"), "hello\n")
    # 大文件：300 KB，用来验证尾部截断（默认 200 KB）
    _w(os.path.join(GAME, "d2rloader", "logs", "big.log"),
       ("x" * 99 + "\n") * 3000)
    _w(os.path.join(GAME, "Mods", MOD, "d2rloader", "logs", "p1.log"), "plugin\n")
    _w(os.path.join(GAME, "Mods", MOD, "d2rloader", "logs", "p2.log"), "plugin2\n")
    _w(os.path.join(GAME, "d2rloader", "crashes",
                    "d2r-lastresort-crash-report (2026_12_12).log"), SECRET_LOG)
    _w(os.path.join(GAME, "log", "client.log"), "game side\n")
    # 不该被收的
    _w(os.path.join(GAME, "d2rloader", "logs", "skip.dll"), "binary")


build_fixture()

# ---------------------------------------------------------------- 1. 扫描
s = dg.scan(GAME, MOD)
groups = {it["group"]: it for it in s["items"]}
check(groups["launcher"]["count"] == 3,
      "启动器日志数到 3 个（.dll 不在收集后缀里）", groups["launcher"]["count"])
check(groups["plugins"]["count"] == 2, "插件日志数到 2 个", groups["plugins"]["count"])
check(groups["crashes"]["count"] == 1, "崩溃报告 1 个", groups["crashes"]["count"])
check(groups["game"]["count"] == 1, "游戏侧日志 1 个", groups["game"]["count"])
check(all(it["group"] == "env" for it in s["items"] if it["label"].startswith("环境")),
      "环境信息作为一个独立分组出现")
check(s["totalBytes"] > 0 and s["budgetBytes"] == dg.TOTAL_BUDGET,
      "总量与预算字段都在", (s["totalBytes"], s["budgetBytes"]))
big = [f for f in groups["launcher"]["files"] if f["name"] == "big.log"][0]
check(big["truncated"] is True, "300 KB 的日志标记为已截断", big)
check(big["keep"] <= 200 * 1024 + 1024,
      "截断后保留量 ≈ 200 KB", big["keep"])

# ---------------------------------------------------------------- 2. 脱敏（核心）
out = os.path.join(TMP, "out")
res = dg.export(GAME, MOD, out, app_version="26.12.2.03",
                save_dir=r"C:\Users\张三\Saved Games\Diablo II Resurrected",
                data_dir=r"C:\Users\张三\AppData\Roaming\D2RLoaderManager")
check(res["ok"] and os.path.isfile(res["zipPath"]), "zip 已生成", res.get("zipPath"))

z = zipfile.ZipFile(res["zipPath"])
texts = {n: z.read(n).decode("utf-8", errors="replace") for n in z.namelist()}
blob = "\n".join(texts.values())

check("张三" not in blob, "包内搜不到真实用户名「张三」")
check("C:\\Users\\张三" not in blob, "包内搜不到带用户名的绝对路径")
check(GAME not in blob, "包内搜不到游戏目录绝对路径（反斜杠形态）")
check(GAME.replace("\\", "/") not in blob,
      "包内搜不到游戏目录绝对路径（正斜杠形态）")
check(os.path.dirname(GAME) not in blob, "包内搜不到旧安装目录所在的上一层")
check("\\Users\\<user>" in blob or "<user>" in blob, "用户名被替换成 <user>")
check("<游戏目录>" in blob, "游戏路径被替换成 <游戏目录>")
check("abcd1234efgh" not in blob, "token 的值不进包")
check("sk-real-secret-value" not in blob, "baidu_secret 的值不进包")
check("***" in blob, "密钥位显示为 ***")
check(any(n.startswith("logs/") for n in z.namelist()), "日志按 logs/<组>/ 归档")
check("manifest.txt" in z.namelist(), "包内有 manifest.txt（截断说明）")
check("环境.txt" in z.namelist(), "包内有 环境.txt")
check(res["redacted"] >= 2, "至少两个文件发生了替换", res["redacted"])

envtxt = texts.get("环境.txt", "")
check("26.12.2.03" in envtxt, "环境.txt 里有启动器版本")
check("TestMod" in envtxt, "环境.txt 里有整合包名")
check("C:\\" not in envtxt and "D:\\" not in envtxt and "H:\\" not in envtxt,
      "环境.txt 里没有任何盘符路径")
check("已配置" in envtxt or "未配置" in envtxt, "密钥类只报是否已配置")

# manifest 里必须写明截断，不能静默丢内容
man = texts.get("manifest.txt", "")
check("只保留尾部" in man, "manifest.txt 写明哪个文件被截断")

# ---------------------------------------------------------------- 3. 只勾 env
out2 = os.path.join(TMP, "out2")
r2 = dg.export(GAME, MOD, out2, include=["env"], app_version="26.12.2.03")
z2 = zipfile.ZipFile(r2["zipPath"])
names2 = z2.namelist()
check("环境.txt" in names2, "只勾环境信息时也产出 环境.txt")
check(not any(n.startswith("logs/") for n in names2),
      "只勾环境信息时不带任何日志", names2[:4])

# ---------------------------------------------------------------- 4. 组预算
# 每个文件都小于 200 KB 尾部截断线，但数量多到超过 8 MB 组预算
# （上一版这里是 12 个 1 MB 文件 —— 它们全被尾部截断成 200 KB，
#   预算压根没触发，测试"通过"得毫无意义）
for i in range(60):
    _w(os.path.join(GAME, "Mods", MOD, "d2rloader", "logs", "bulk%02d.log" % i),
       ("y" * 189 + "\n") * 1024)
s2 = dg.scan(GAME, MOD)
plug = [it for it in s2["items"] if it["group"] == "plugins"][0]
check(plug["found"] >= 60, "60 个 190 KB 的插件日志都发现了", plug["found"])
check(plug["bytes"] <= 8 * 1024 * 1024 + 4096,
      "插件日志未超出 8 MB 组预算", plug["bytes"])
check(len([x for x in s2["skipped"] if x.get("group") == "plugins"]) >= 1,
      "超出预算的文件进 skipped 而不是静默丢")
check(any("超出" in x["why"] for x in s2["skipped"]),
      "skipped 原因写清楚是超预算")

def _wb(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


# ------------------------------------------------- 4b. .dmp：要么整份，要么不收
_wb(os.path.join(GAME, "d2rloader", "crashes", "huge.dmp"),
    b"\x00" * (dg.DMP_MAX + 1024))
s2b = dg.scan(GAME, MOD)
crash = [it for it in s2b["items"] if it["group"] == "crashes"][0]
check(all(f["name"] != "huge.dmp" for f in crash["files"]),
      "超 5 MB 的 .dmp 不进包（砍头的 dmp 打不开）", crash["files"])
check(any("转储太大" in x["why"] for x in s2b["skipped"]),
      "超大 .dmp 在 skipped 里说明原因")

# ---------------------------------------------------------------- 5. 空目录
EMPTY = os.path.join(TMP, "empty")
os.makedirs(EMPTY, exist_ok=True)
s3 = dg.scan(EMPTY, "")
check(s3["ok"] is True, "没有任何日志时扫描不报错")
check(all(it["count"] == 0 for it in s3["items"] if it["group"] != "env"),
      "空目录下各组计数为 0")
r3 = dg.export(EMPTY, "", os.path.join(TMP, "out3"), app_version="")
check(r3["ok"] and r3["entries"] >= 2, "空目录也能产出含 环境.txt + manifest.txt 的包")

shutil.rmtree(TMP, ignore_errors=True)

print()
for line in ok:
    print("  PASS " + line)
for line in bad:
    print("  FAIL " + line)
print("\n诊断包：%d 项通过，%d 项失败" % (len(ok), len(bad)))
sys.exit(1 if bad else 0)
