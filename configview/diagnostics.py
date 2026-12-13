# -*- coding: utf-8 -*-
"""玩家诊断包：把日志 + 崩溃报告 + 环境信息打成一个能发给作者的 zip。

## 为什么要单独一个模块（不复用 `/api/export-pack`）

`export-pack` 产的是**配置包**（结构 = 数据目录，双向，供 import 还原）。
诊断包是**单向的证据包**：结构、脱敏规则、体积策略完全不同。
混进同一个端点，将来任一侧调整策略都会污染另一侧。

## 三条硬规则（每一条都有实测依据）

1. **体积必须设上限**：备份区里实测存在 76 MB 的 `*.hits.log`，
   107 个插件日志加起来也能上百 MB。三层上限：单文件尾部截断 200 KB、
   每组预算（插件 8 MB / 崩溃 10 MB / 启动器 4 MB / 游戏 4 MB）、
   总预算 20 MB。截断了什么，包内 `manifest.txt` 逐条写明 —— 不能静默丢。
2. **脱敏在写 zip 之前逐文件做**：日志里必然有完整路径
   （实测 `archive_file_opens.log` 记的就是文件打开路径），事后扫等于漏。
3. **只读尾部、容忍半行**：日志正在被游戏写，读到半行是常态；
   `OSError` 记进 `skipped` 继续，绝不中断整包。
"""

import datetime
import io
import os
import platform
import re
import time
import zipfile

#: 分组：key -> (显示名, 组预算字节)
GROUPS = (
    ("launcher", "启动器日志", 4 * 1024 * 1024),
    ("plugins", "插件日志", 8 * 1024 * 1024),
    ("crashes", "崩溃报告", 10 * 1024 * 1024),
    ("game", "游戏侧日志", 4 * 1024 * 1024),
)

#: 单文件默认保留尾部多少 KB（可调）
DEFAULT_TAIL_KB = 200
#: 二进制转储（.dmp）的整份上限：超过就**不截断而是不收** ——
#: 被砍掉头的 minidump 打不开，收进来只是让包变大且误导我们
DMP_MAX = 5 * 1024 * 1024
#: 整包总预算
TOTAL_BUDGET = 20 * 1024 * 1024
#: 只收这些后缀（`.dmp` 收，但受 DMP_MAX 限制）
_KEEP_EXT = (".log", ".txt", ".dmp", ".ini", ".json")
#: 崩溃目录里可能有的垃圾
_CRASH_SKIP = ("thumbs.db", "desktop.ini")


def _stamp():
    return time.strftime("%Y%m%d-%H%M%S")


def _norm(path):
    return os.path.normpath(path or "")


def log_roots(game_dir, mod_name):
    """四类日志的实际目录（只返回存在的，缺的直接不出现）。"""
    g = _norm(game_dir)
    out = {
        "launcher": [os.path.join(g, "d2rloader", "logs")],
        "game": [os.path.join(g, "log")],
        "crashes": [os.path.join(g, "d2rloader", "crashes")],
        "plugins": [],
    }
    if mod_name:
        out["plugins"].append(
            os.path.join(g, "Mods", mod_name, "d2rloader", "logs"))
    # 插件也可能把日志写到全局层
    out["plugins"].append(os.path.join(g, "d2rloader", "plugin-logs"))
    return {k: [p for p in v if os.path.isdir(p)] for k, v in out.items()}


def _iter_files(dirs):
    """(绝对路径, 字节, mtime)。不递归过深：日志目录都是一层。"""
    seen = set()
    for d in dirs:
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for n in names:
            low = n.lower()
            if low in _CRASH_SKIP:
                continue
            p = os.path.join(d, n)
            if not os.path.isfile(p):
                continue
            if os.path.splitext(low)[1] not in _KEEP_EXT:
                continue
            if p in seen:
                continue
            seen.add(p)
            try:
                st = os.stat(p)
            except OSError:
                continue
            yield p, st.st_size, st.st_mtime


def _pick(files, budget, tail_kb):
    """按 mtime 倒序取到预算为止。返回 `(选中, 跳过)`。

    选中的每项带 `keep`: 实际会写进包的字节数。

    ★ 文本日志与二进制转储走**两套**规则（这点实测踩过）：
      文本日志要的是"最后发生了什么"，所以留尾部 tail_kb；
      `.dmp` 是结构化二进制，**砍掉头部就再也打不开**，所以要么整份收，
      要么干脆不收（记进 skipped 说明"太大只记文件名"）。
      上一版把两者都按 tail 截断，等于把 dmp 变成垃圾。
    """
    picked, skipped = [], []
    used = 0
    cap = max(1024, int(tail_kb) * 1024)
    for p, size, mtime in sorted(files, key=lambda x: -x[2]):
        ext = os.path.splitext(p.lower())[1]
        if ext == ".dmp":
            if size > DMP_MAX:
                skipped.append({"path": p, "bytes": size,
                                "why": "转储太大（%.1f MB），只记文件名"
                                       % (size / 1048576.0)})
                continue
            keep, truncated = size, False
        elif size > cap:
            keep, truncated = cap, True
        else:
            keep, truncated = size, False
        if used + keep > budget:
            skipped.append({"path": p, "bytes": size, "why": "超出本组体积预算"})
            continue
        used += keep
        picked.append({"path": p, "bytes": size, "keep": keep,
                       "mtime": mtime, "truncated": truncated})
    return picked, skipped


# --------------------------------------------------------------------------
# 脱敏
# --------------------------------------------------------------------------

#: 一定不能出现在诊断包里的键名（值一律替换成 ***）
_SECRET_KEYS = ("baidu_secret", "ai_api_key", "api_key", "secret", "token",
                "password", "passwd", "access_key", "client_secret")


def _user_name():
    for k in ("USERNAME", "USER"):
        v = (os.environ.get(k) or "").strip()
        if v:
            return v
    try:
        import getpass
        return (getpass.getuser() or "").strip()
    except Exception:                                   # noqa: BLE001
        return ""


def redact_context(game_dir=None, data_dir=None, save_dir=None):
    """建一份脱敏上下文：`[(正则, 替换)]`。

    顺序有意义：**先替换长路径、再替换用户名**。反过来的话
    `C:\\Users\\张三\\AppData` 会先被用户名的规则改成 `C:\\Users\\<user>\\AppData`，
    后面的整路径规则就匹配不上了（实测踩过）。
    """
    rules = []
    targets = [("游戏目录", game_dir), ("数据目录", data_dir), ("存档目录", save_dir)]
    # ★ 旧安装目录：日志里会留下历史路径（实测 goldpet-toggle.log 里有
    #   `H:\gamess\D2r3.29777\…`，而当前游戏目录是 `H:\gamess\Diablo3.3`）。
    #   同一层安装目录属于同一个用户的目录结构，一起盖掉；只取父目录，
    #   再往上一层（盘符根）就太宽了，会把正常信息也糊掉。
    if game_dir:
        parent = os.path.dirname(_norm(game_dir))
        if parent and len(parent) > 3 and parent.count(os.sep) >= 1 \
                and not parent.endswith(":"):
            targets.append(("游戏目录", parent))
    for label, val in targets:
        if val and len(_norm(val)) > 3:
            v = _norm(val)
            # 同一个目录在日志里有三种写法，都必须盖住（第一版只写了前两种，
            # 于是 `ultrawide.log` / `goldpet-toggle.log` 里的正斜杠路径
            # 原样进了诊断包 —— 验收逐条目搜出来的真实漏网）：
            #   ① 反斜杠    H:\gamess\Diablo3.3
            #   ② 双反斜杠  H:\\gamess\\Diablo3.3   （被二次转义打出来的）
            #   ③ 正斜杠    H:/gamess/Diablo3.3     （Unity / 插件常用）
            variants = {v, v.replace("\\", "\\\\"), v.replace("\\", "/")}
            for vv in sorted(variants, key=len, reverse=True):
                rules.append((re.compile(re.escape(vv), re.I), "<%s>" % label))
    user = _user_name()
    if user and len(user) >= 2:
        rules.append((re.compile(r"([\\/]Users[\\/])" + re.escape(user), re.I),
                      r"\1<user>"))
        rules.append((re.compile(r"([\\/]Documents and Settings[\\/])"
                                 + re.escape(user), re.I), r"\1<user>"))
    # 兜底：任何 C:\Users\<某段> 都替换（用户可能有多台机器/多个账户的日志）
    rules.append((re.compile(r"([\\/]Users[\\/])[^\\/\s\"'<>]+", re.I),
                  r"\1<user>"))
    return rules


def _redact_text(text, rules):
    for rx, repl in rules:
        text = rx.sub(repl, text)
    return text


def _redact_secrets(text):
    """`"baidu_secret": "xxx"` / `token=abc` 这类，值整体换成 ***。"""
    keys = "|".join(re.escape(k) for k in _SECRET_KEYS)
    text = re.sub(r'(?i)("?(?:%s)"?\s*[:=]\s*)("?)([^\s",}]+)' % keys,
                  lambda m: m.group(1) + m.group(2) + "***", text)
    return text


# --------------------------------------------------------------------------
# 扫描 / 导出
# --------------------------------------------------------------------------

def scan(game_dir, mod_name, tail_kb=DEFAULT_TAIL_KB):
    """只扫描不打包，供界面显示「将包含什么」。"""
    roots = log_roots(game_dir, mod_name)
    items, skipped = [], []
    for key, label, budget in GROUPS:
        dirs = roots.get(key) or []
        files = list(_iter_files(dirs))
        picked, skip = _pick(files, budget, tail_kb)
        skipped.extend(dict(s, group=key) for s in skip)
        items.append({
            "group": key, "label": label,
            "dirs": dirs,
            "count": len(picked),
            "found": len(files),
            "bytes": sum(x["keep"] for x in picked),
            "rawBytes": sum(x["bytes"] for x in picked),
            "files": [{"name": os.path.basename(x["path"]), "bytes": x["bytes"],
                       "keep": x["keep"], "truncated": x["truncated"]} for x in picked],
        })
    # 环境信息：现算，不含任何绝对路径
    items.append({"group": "env", "label": "环境信息（不含路径）",
                  "dirs": [], "count": 1, "found": 1,
                  "bytes": 2048, "rawBytes": 2048, "files": []})
    return {
        "ok": True,
        "totalBytes": sum(i["bytes"] for i in items),
        "budgetBytes": TOTAL_BUDGET,
        "items": items,
        "skipped": skipped,
        "tailKb": tail_kb,
    }


def env_report(game_dir, mod_name, app_version="", extra=None):
    """`环境.txt` 的内容：只写"是什么版本/什么系统/装了什么"，不写路径。

    ★ 密钥类只写**是否已配置**，绝不写值。
    """
    from . import env_probe            # 延迟导入：本模块要能被单测单独 import

    g = game_dir or ""
    try:
        info = env_probe.env_summary(g, mod_name or "")
    except Exception:                                   # noqa: BLE001
        info = {}
    mod = info.get("mod") or {}
    lines = [
        "D2R 启动器 · 诊断包环境信息",
        "生成时间：%s" % datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "",
        "启动器版本：%s" % (app_version or "未标注"),
        "D2R 版本：%s" % (info.get("d2r_version") or "未探测到"),
        "Loader 版本：%s" % (info.get("loader_version") or "未探测到"),
        "当前整合包：%s" % (mod.get("name") or mod_name or "未选择"),
        "整合包版本：%s" % (mod.get("version") or "未标注"),
        "游戏目录：%s" % ("已配置" if info.get("configured") else "未配置"),
        "",
        "操作系统：%s %s（%s）" % (platform.system(), platform.release(),
                                  platform.machine()),
        "Python：%s" % platform.python_version(),
    ]
    try:
        import sys
        lines.append("打包形态：%s" % ("单文件 exe" if getattr(sys, "frozen", False)
                                     else "源码运行"))
    except Exception:                                   # noqa: BLE001
        pass
    if extra:
        for k, v in extra.items():
            # 密钥类只报「有没有配」
            if any(s in k.lower() for s in _SECRET_KEYS):
                lines.append("%s：%s" % (k, "已配置" if v else "未配置"))
            else:
                lines.append("%s：%s" % (k, v))
    lines += [
        "",
        "说明：本文件由启动器自动生成，已替换用户名与绝对路径；",
        "      其余日志同样经过替换，可直接发给我们。",
    ]
    return "\n".join(lines) + "\n"


def export(game_dir, mod_name, out_dir, include=None, tail_kb=DEFAULT_TAIL_KB,
           app_version="", extra_env=None, save_dir=None, data_dir=None):
    """生成诊断包 zip。返回结果 dict（含路径、条目数、脱敏条数、截断说明）。"""
    include = [x for x in (include or []) if x in dict(
        (k, 1) for k, _l, _b in GROUPS) or x == "env"]
    if not include:
        include = [k for k, _l, _b in GROUPS] + ["env"]

    rules = redact_context(game_dir, data_dir or out_dir, save_dir)
    roots = log_roots(game_dir, mod_name)
    budget_item = dict((k, b) for k, _l, b in GROUPS)

    os.makedirs(out_dir, exist_ok=True)
    name = "诊断包-%s.zip" % _stamp()
    dest = os.path.join(out_dir, name)
    entries, notes, skipped = 0, [], []
    redacted_hits = 0
    total = 0

    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for key in [k for k, _l, _b in GROUPS if k in include]:
            dirs = roots.get(key) or []
            files = list(_iter_files(dirs))
            picked, skip = _pick(files, budget_item.get(key, 4 << 20), tail_kb)
            skipped.extend(skip)
            for it in picked:
                if total + it["keep"] > TOTAL_BUDGET:
                    skipped.append({"path": it["path"], "bytes": it["bytes"],
                                    "why": "超出整包总预算"})
                    continue
                arc = "logs/%s/%s" % (key, os.path.basename(it["path"]))
                try:
                    with open(it["path"], "rb") as f:
                        if it["keep"] < it["bytes"]:
                            f.seek(it["bytes"] - it["keep"])
                        data = f.read(it["keep"])
                except OSError as e:
                    skipped.append({"path": it["path"], "bytes": it["bytes"],
                                    "why": "读失败：%s" % e})
                    continue
                text = data.decode("utf-8", errors="replace")
                # 截断从中间开始时，第一行多半是半条 → 丢掉
                if it["truncated"] and "\n" in text:
                    text = text.split("\n", 1)[1]
                before = text
                text = _redact_secrets(_redact_text(text, rules))
                if text != before:
                    redacted_hits += 1
                raw = text.encode("utf-8")
                z.writestr(arc, raw)
                total += len(raw)
                entries += 1
                if it["truncated"]:
                    notes.append("%s 只保留尾部 %d KB（原 %d KB）"
                                 % (arc, it["keep"] // 1024, it["bytes"] // 1024))

        if "env" in include:
            txt = env_report(game_dir, mod_name, app_version, extra_env)
            txt = _redact_secrets(_redact_text(txt, rules))
            z.writestr("环境.txt", txt.encode("utf-8"))
            entries += 1
            total += len(txt.encode("utf-8"))

        for s in skipped:
            notes.append("未包含：%s（%s）" % (os.path.basename(s["path"]), s["why"]))
        manifest = ["诊断包内容清单", "=" * 40, ""]
        manifest.append("生成时间：%s" % datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        manifest.append("条目数：%d    合计：%.1f KB" % (entries, total / 1024.0))
        manifest.append("")
        if notes:
            manifest.append("截断 / 未包含：")
            manifest += ["  · " + n for n in notes]
        else:
            manifest.append("没有截断，全部内容都在包里。")
        manifest += ["", "所有文本已替换用户名与绝对路径；密钥类只写「是否已配置」。"]
        z.writestr("manifest.txt", ("\n".join(manifest) + "\n").encode("utf-8"))
        entries += 1

    return {
        "ok": True,
        "zipPath": dest,
        "zipName": name,
        "bytes": os.path.getsize(dest),
        "entries": entries,
        "redacted": redacted_hits,
        "notes": notes,
        "skipped": skipped,
    }
