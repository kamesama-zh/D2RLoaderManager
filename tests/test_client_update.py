# -*- coding: utf-8 -*-
"""客户端自身升级（configview/client_update.py）的单元测试。

全部打桩，**不联网**（照 translator.py / hub_client.py 的范式：
替换模块级 `_urlopen`）。

重点覆盖三件事 —— 这三件错任何一件都会伤到玩家：
  1. 版本比较：不能把「旧版」当新版去覆盖（自毁式 bug）
  2. 下载校验：sha256 不符必须删掉半成品（否则下次启动会拿坏 exe 去替换）
  3. 替换自身：任何一步失败都要能回滚，绝不留下「没有 exe」的状态
"""
import io
import json
import os
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from configview import client_update as cu  # noqa: E402
from configview import filter_repos as fr  # noqa: E402

ok, bad = [], []


def check(cond, label, detail=""):
    (ok if cond else bad).append(label + (("  | " + str(detail)) if detail and not cond else ""))


# ---------------------------------------------------------------- 1. 版本比较
check(cu.parse_version("26.12.2.02") == (26, 12, 2, 2), "解析 26.12.2.02")
check(cu.parse_version("") is None, "空串解析成 None")
check(cu.parse_version("v1.2.3") is None, "非标准格式解析成 None（不猜）")
check(cu.parse_version("26.12.2") is None, "三段式不算合法（本程序是四段）")
check(cu.is_newer("26.12.2.03", "26.12.2.02") is True, "更高的版本判定为新")
check(cu.is_newer("26.12.2.02", "26.12.2.03") is False, "更低的版本**不**算新（防自降级）")
check(cu.is_newer("26.12.2.02", "26.12.2.02") is False, "同版本不算新")
check(cu.is_newer("26.13.0.00", "26.12.9.99") is True, "跨月比较（13 > 12）")
check(cu.is_newer("bad", "26.12.2.02") is False, "远端版本坏 → 不升级")

# ---------------------------------------------------------------- 2. 当前版本
tmp = tempfile.mkdtemp()
os.makedirs(os.path.join(tmp, "assets"), exist_ok=True)
with io.open(os.path.join(tmp, "assets", "VERSION"), "w", encoding="utf-8") as f:
    f.write("26.12.2.02\n")
check(cu.current_version(tmp) == "26.12.2.02", "读 assets/VERSION（带换行）")
check(cu.current_version(os.path.join(tmp, "nope")) == "", "目录不存在 → 空串，不抛")


# ---------------------------------------------------------------- 3. 下载域白名单
check(cu._host_ok("https://objects.githubusercontent.com/a/b.exe") is True,
      "GitHub 资产域放行")
check(cu._host_ok("https://evil.example.com/b.exe") is False,
      "未知域拒绝（防远端 client.json 被改成任意地址）")
check(cu._host_ok("http://objects.githubusercontent.com/a.exe") is True,
      "同域 http 也认（GitHub 会 302 到 https，先放行再靠 sha 校验）")
check(cu._host_ok(
    "https://github.com/CelestialRayOne/Eastern_Sun_Resurrected"
    "/releases/latest/download/D2RLoaderManager.exe") is True,
      "releases/latest/download 永久直链放行（发版后不用回填 URL）")
check(cu._host_ok("https://github.com.evil.example.com/x.exe") is False,
      "伪装成 github.com 的子域仍拒绝（按 hostname 全等比对，不做后缀匹配）")

# ------------------------------------------------- 3b. 发布仓一致性（真踩过的坑）
# `tools/_publish_release.py` 把 exe 传到哪个仓，升级检查就必须查哪个仓。
# 之前前者是 kamesama-zh/D2RLoaderManager、后者写成 CelestialRayOne/...（mod 包仓），
# 表现是「发版了但所有人永远看不到新版」，而且没有任何报错——最难查的那种。
_pub = io.open(os.path.join(ROOT, "tools", "_publish_release.py"),
               encoding="utf-8").read()
import re as _re  # noqa: E402
_m = _re.search(r'OWNER,\s*REPO\s*=\s*"([^"]+)",\s*"([^"]+)"', _pub)
check(_m is not None, "能从发布脚本解析出目标仓库")
check(_m is not None and cu.DEFAULT_REPO == "%s/%s" % _m.groups(),
      "升级检查的仓库 == 发布脚本的目标仓库",
      "升级查 %s，发布传到 %s" % (cu.DEFAULT_REPO,
                                "%s/%s" % _m.groups() if _m else "?"))
check(cu.DEFAULT_REPO == "kamesama-zh/D2RLoaderManager",
      "默认发布仓是启动器自己的仓（不是 mod 包仓）", cu.DEFAULT_REPO)


# ---------------------------------------------------------------- 4. 下载与校验
class _Resp(object):
    def __init__(self, payload):
        self._p = payload
        self.headers = {"Content-Length": str(len(payload))}

    def read(self, n=-1):
        if n is None or n < 0:
            n = len(self._p)
        out, self._p = self._p[:n], self._p[n:]
        return out

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


PAYLOAD = b"MZ" + b"\x00" * 100
import hashlib as _h
GOOD_SHA = _h.sha256(PAYLOAD).hexdigest()


def _patch_open(payload):
    def _fake(req, timeout=None):
        return _Resp(payload)
    cu._urlopen = _fake


dl_dir = os.path.join(tmp, "update")
_patch_open(PAYLOAD)
got = cu.download("https://objects.githubusercontent.com/a/D2RLoaderManager.exe",
                  GOOD_SHA, dl_dir)
check(os.path.isfile(got["path"]), "下载落盘")
check(got["sha256"] == GOOD_SHA, "下载后 sha 一致")
check(got["verified"] is True, "做了校验并标记 verified")

# 坏 sha：必须删掉半成品
dl_dir2 = os.path.join(tmp, "update2")
_patch_open(PAYLOAD)
try:
    cu.download("https://objects.githubusercontent.com/a/x.exe",
                "0" * 64, dl_dir2)
    check(False, "sha 不符应抛错")
except cu.UpdateError as e:
    left = [n for n in os.listdir(dl_dir2) if not n.endswith(".part")] \
        if os.path.isdir(dl_dir2) else []
    check(not left, "sha 不符时不留成品（防下次启动拿坏 exe 去替换）", left)
    check("校验不过" in str(e), "错误文案说清是校验问题", e)

# 非白名单域：连下都不下
try:
    cu.download("https://evil.example.com/x.exe", GOOD_SHA, dl_dir2)
    check(False, "非白名单域应拒绝")
except cu.UpdateError as e:
    check("受信任" in str(e), "非白名单域给出可读原因", e)


# ---------------------------------------------------------------- 5. pending 与替换
data_dir = os.path.join(tmp, "data")
staged = os.path.join(data_dir, cu.UPDATE_DIR)
os.makedirs(staged, exist_ok=True)
staged_exe = os.path.join(staged, "D2RLoaderManager.exe")
with open(staged_exe, "wb") as f:
    f.write(PAYLOAD)
sha = _h.sha256(PAYLOAD).hexdigest()
cu.write_pending(data_dir, {"version": "26.12.2.03", "path": staged_exe,
                           "sha256": sha, "bytes": len(PAYLOAD), "notes": "x"})
check(cu.read_pending(data_dir) is not None, "pending 写入后可读")

# 源码态（current_exe 为空）→ 不替换，但也不报错
res = cu.apply_pending(data_dir, "")
check(res["applied"] is False and "源码" in res.get("reason", ""),
      "源码运行时不替换 exe（只提示）", res)
check(cu.read_pending(data_dir) is not None, "跳过替换时 pending 保留（下次打包态还能用）")

# 打包态：造一个假「当前 exe」，替换后原文件应变成备份
cur_exe = os.path.join(tmp, "dist", "D2RLoaderManager.exe")
os.makedirs(os.path.dirname(cur_exe), exist_ok=True)
with open(cur_exe, "wb") as f:
    f.write(b"OLD-BUILD")
res = cu.apply_pending(data_dir, cur_exe)
check(res.get("applied") is True, "打包态替换成功", res)
with open(cur_exe, "rb") as f:
    check(f.read() == PAYLOAD, "替换后当前 exe 是新版本内容")
check(os.path.isfile(res.get("backup") or ""), "旧 exe 留有备份（可回滚）")
check(cu.read_pending(data_dir) is None, "替换成功后 pending 清掉")

# 坏 sha 的暂存：必须丢弃且不替换
with open(staged_exe, "wb") as f:
    f.write(b"TAMPERED")
cu.write_pending(data_dir, {"version": "26.12.2.09", "path": staged_exe,
                           "sha256": "0" * 64, "bytes": 8})
res = cu.apply_pending(data_dir, cur_exe)
check(res["applied"] is False and "校验" in res.get("reason", ""),
      "暂存文件被改过 → 拒绝替换并丢弃", res)
with open(cur_exe, "rb") as f:
    check(f.read() == PAYLOAD, "拒绝替换后当前 exe 未被破坏")


# ---------------------------------------------------------------- 6. sources.json 的 path
# 2026-12-13 的新扩展：过滤器放在仓库的子目录里（mod 与过滤器同仓）
src_doc = """{
  "formatVersion": 1,
  "repositories": [
    {"url": "https://github.com/CelestialRayOne/Eastern_Sun_Resurrected",
     "path": "LootFilters", "folder": "ESR-Official"}
  ]
}"""
sp = os.path.join(tmp, "sources.json")
with io.open(sp, "w", encoding="utf-8") as f:
    f.write(src_doc)
from configview import lootfilters as lf  # noqa: E402
repos, problems = lf.load_sources(sp)
check(not problems, "带 path 的 sources.json 解析无问题", problems)
check(repos and repos[0].get("path") == "LootFilters", "path 字段被保留")

bad_doc = """{"formatVersion":1,"repositories":[
  {"url":"https://github.com/a/b","path":"../etc"}]}"""
sp2 = os.path.join(tmp, "sources2.json")
with io.open(sp2, "w", encoding="utf-8") as f:
    f.write(bad_doc)
_r2, p2 = lf.load_sources(sp2)
check(any("plain sub-directory" in x for x in p2), "path 含 .. 被拒绝", p2)

# extract_repo 的 subdir：只在子目录里找过滤器
valid = json.dumps({"formatVersion": 1, "title": "t",
                    "filterLevels": [{"id": 1, "name": "a"}], "rules": []})
zpath = os.path.join(tmp, "r.zip")
with zipfile.ZipFile(zpath, "w") as zf:
    zf.writestr("repo-sha/README.md", "x")
    zf.writestr("repo-sha/LootFilters/my.json", valid)
    zf.writestr("repo-sha/LootFilters/icons/a.sprite", b"\x00")
    zf.writestr("repo-sha/LootFilters/sounds/b.mp3", b"\x00")
out = os.path.join(tmp, "ext")
filters, assets = fr.extract_repo(zpath, out, subdir="LootFilters")
check(filters == ["my.json"], "子目录里识别出过滤器", filters)
check(sorted(assets) == ["icons/a.sprite", "sounds/b.mp3"],
      "子目录里识别出 icons/ 与 sounds/", assets)
try:
    fr.extract_repo(zpath, os.path.join(tmp, "ext2"), subdir="Nope")
    check(False, "不存在的子目录应报错")
except fr.RepoError as e:
    check("没有子目录" in str(e), "子目录写错时给出可读原因（不是「没有过滤器」）", e)

# ------------------------------------------------- 3c. 重试（实测网络会重置）
# 实测：本机到 api.github.com / objects.githubusercontent.com 大约每 3 次
# 就有 1～2 次被重置（WinError 10054）。单发一次 = 玩家有一半概率看到"连不上"。
_calls = {"n": 0}
_real_get = cu._get


def _flaky(url, timeout=None):
    _calls["n"] += 1
    if _calls["n"] <= 2:
        raise cu.UpdateOffline("连不上更新服务器：模拟连接被重置")
    if "releases/latest" in url:
        return json.dumps({
            "tag_name": "v1",
            "assets": [{"name": "client.json",
                        "browser_download_url": "https://github.com/a/b/client.json"}],
        }).encode("utf-8")
    return json.dumps({
        "version": "26.12.3.00",
        "url": "https://github.com/a/b/D2RLoaderManager.exe",
        "sha256": "b" * 64,
    }).encode("utf-8")


cu._get = _flaky
_r = cu.check()
check(_r["ok"] is True and _r["remote"] == "26.12.3.00",
      "传输失败两次后重试成功（不再是「连不上」）", _r.get("error"))
check(_calls["n"] == 4,
      "API 试了 3 次（2 失败 + 1 成功）后再取 client.json 1 次", _calls["n"])

# 404 这类确定性结果不重试：只应请求 1 次
_calls2 = {"n": 0}


def _always_404(url, timeout=None):
    _calls2["n"] += 1
    raise cu.UpdateError("远端还没有发布任何版本（404）")


cu._get = _always_404
_r2 = cu.check()
check(_r2["ok"] is False, "404 仍是失败")
check(_calls2["n"] == 1, "404 不重试（重试也不会变，只是白等）", _calls2["n"])
cu._get = _real_get

for line in ok:
    print("  PASS " + line)
for line in bad:
    print("  FAIL " + line)
print("\n客户端升级与过滤器 path：%d 项通过，%d 项失败" % (len(ok), len(bad)))
sys.exit(1 if bad else 0)
