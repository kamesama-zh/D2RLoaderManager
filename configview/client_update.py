# -*- coding: utf-8 -*-
"""客户端自身版本与升级（2026-12-13）。

## 为什么单独一个模块

版本号的**唯一事实来源**是 `assets/VERSION`（打包时随包收录，见
`D2RLoaderManager.spec` 与 `tools/bump_version.py`）。这个模块把它与
「远端最新版本」做成一对可比较的东西，并负责「下载 → 暂存 → 下次启动替换」。

放进 `web/api.py` 会让那个已经 1 万行的文件再长 300 行，而且升级逻辑
（尤其替换自身 exe）需要单独测，不适合混在端点里。

## 远端从哪拿

`https://api.github.com/repos/<owner>/<repo>/releases/latest` 里找名为
**`client.json`** 的资产，内容：

    { "version": "26.12.2.03",
      "minVersion": "26.12.0.00",      // 低于它的版本必须整包换，不做增量
      "url": "https://.../D2RLoader管理器-26.12.2.03.exe",
      "sha256": "<64 hex>",
      "notes": "修了 X；新增 Y" }

为什么用资产而不是 release body：body 是给人读的富文本，解析它等于把
发版文案当协议；资产里的 JSON 可以机器校验、可以带 sha256。

## 只能走 api.github.com

本机实测 `https://github.com/...` 返回 000（连接被重置），而
`api.github.com` 与资产直链（`objects.githubusercontent.com`）都是通的。
所以**版本探测走 api**，下载走资产直链，全程不碰 `github.com`。

## 替换自身 exe：为什么分「暂存」和「下次启动」

Windows 不允许覆盖一个正在运行的 exe。本模块因此分成两段：

1. `download()` 把新 exe 下到 `<数据目录>/update/`，写 `pending.json`；
2. `apply_pending()` 在**下次启动**的最早时机执行替换 —— 此时当前进程
   还没被映射，替换可以成功。

⚠ 明确标注：**exe 自替换无法在本开发环境验证**（要真正重启进程才看得到）。
代码里对每一步失败都有兜底与可读错误，最坏情况是「下载好了但没换成」，
不会把程序弄坏（旧 exe 始终保留到替换成功之后才删）。
"""
import hashlib
import json
import os
import re
import shutil
import socket
import time
import urllib.error
import urllib.request

#: 默认仓库（启动器自身的发布仓）。可用 settings["update_repo"] 覆盖。
#: ★ 必须与 `tools/_publish_release.py` 的 OWNER/REPO 一致 —— 那边把 exe 传哪儿，
#:   这边就要去哪儿查。之前这里写的是 mod 包仓库（CelestialRayOne/...），
#:   而发布脚本传到 kamesama-zh/D2RLoaderManager，两边不一致的话
#:   客户端永远查不到新版（表现为「远端没有 client.json」）。有单测钉住这一致性。
DEFAULT_REPO = "kamesama-zh/D2RLoaderManager"
#: 版本探测端点（只走 api，不用 github.com）
API_LATEST = "https://api.github.com/repos/%s/releases/latest"
USER_AGENT = "D2RLoaderManager-ClientUpdater"
#: 资产名（发布时上传这一份）
ASSET_NAME = "client.json"
#: 暂存目录名（相对数据目录）
UPDATE_DIR = "update"
#: 待应用记录
PENDING = "pending.json"
#: 下载超时（单个读操作，不是总时长）
TIMEOUT = 30
#: 版本号形如 26.12.2.02（年.月.周.序号）
_VER_RE = re.compile(r"^\d{1,2}\.\d{1,2}\.\d{1,2}\.\d{1,3}$")


class UpdateError(RuntimeError):
    """升级相关错误的基类。"""


class UpdateOffline(UpdateError):
    """连不上 / 超时 / DNS。上层据此显示「暂时查不到」而不是「已是最新」。"""


def parse_version(text):
    """把 `26.12.2.02` 变成可比较的元组；不合法返回 `None`（不猜）。"""
    s = str(text or "").strip()
    if not _VER_RE.match(s):
        return None
    try:
        return tuple(int(x) for x in s.split("."))
    except ValueError:
        return None


def is_newer(candidate, current):
    """candidate 是否比 current 新。任一方解析失败 → False（宁可不升级）。"""
    a, b = parse_version(candidate), parse_version(current)
    if a is None or b is None:
        return False
    return a > b


def current_version(bundle_dir):
    """当前客户端版本（读 `assets/VERSION`）。缺失返回空串，不猜。"""
    path = os.path.join(bundle_dir, "assets", "VERSION")
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read().strip()
    except OSError:
        return ""
    return text if parse_version(text) else ""


def _urlopen(req, timeout=TIMEOUT):
    """模块级联网入口（测试直接替换它，照 translator.py 的范式）。"""
    return urllib.request.urlopen(req, timeout=timeout)


def _get(url, timeout=TIMEOUT):
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/vnd.github+json, application/json",
    })
    try:
        with _urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        # 404 = 还没有任何 release（首次发布前）。这是**正常状态**，不是故障。
        if getattr(e, "code", 0) == 404:
            raise UpdateError("远端还没有发布任何版本（404）")
        raise UpdateError("远端返回 HTTP %s" % getattr(e, "code", "?"))
    except (urllib.error.URLError, socket.timeout, OSError) as e:
        raise UpdateOffline("连不上更新服务器：%s" % (getattr(e, "reason", e) or e))


def _host_ok(url):
    """下载直链的 host 白名单。防着「远端 client.json 被人改成任意地址」。"""
    try:
        host = urllib.request.urlparse(url).hostname or ""
    except Exception:                                   # noqa: BLE001
        return False
    host = host.lower()
    return host in (
        "objects.githubusercontent.com",
        "github-releases.githubusercontent.com",
        "release-assets.githubusercontent.com",
        "codeload.github.com",
        # ★ 2026-12-13：github.com 本身也要放行。发布资产可以用
        # `https://github.com/<owner>/<repo>/releases/latest/download/<固定资产名>`
        # 这个**永久直链**，它 302 跳到 objects.githubusercontent.com。
        # 好处是发版不用再回填 URL：资产名固定（D2RLoaderManager.exe），
        # 每个新 Release 自动就是最新链接，少一步人工、也少一处写错的机会。
        "github.com",
    )


def _get_retry(url, timeout=TIMEOUT, tries=3):
    """带重试的 `_get`。

    ★ 2026-12-13 实测：本机到 `api.github.com` / `objects.githubusercontent.com`
      的连接**大约每 3 次就有 1～2 次被重置**（`WinError 10054/10060`）。
      单发一次的话，玩家点「检查更新」有一半概率看到「连不上」——
      功能其实好的，只是网不稳。所以这里重试 2 次（共 3 次），
      退避 0.4s / 0.8s，总代价不到 1.5 秒。

    只在**传输层失败**时重试；HTTP 404/403 这类确定性结果不重试
    （重试也不会变，只是白等）。
    """
    last = None
    tries = max(1, int(tries))
    for i in range(tries):
        try:
            return _get(url, timeout=timeout)
        except UpdateOffline as e:
            # 只有传输层失败值得重试
            last = e
        # UpdateError（404 / HTTP 非 200 / 非法 JSON）是确定性结果：
        # 直接往上抛，不在这里捕获，免得白等三次
        if i + 1 < tries:
            time.sleep(0.4 * (i + 1))
    raise last


def check(repo=None, timeout=TIMEOUT):
    """查远端最新客户端版本。

    返回 `{ok, current_source, remote, newer, url, sha256, notes, error}`；
    **永不抛异常** —— 升级检查失败绝不能挡住启动器（它只是个锦上添花的功能）。
    """
    repo = (repo or DEFAULT_REPO).strip() or DEFAULT_REPO
    url = API_LATEST % repo
    out = {"ok": False, "repo": repo, "remote": "", "url": "", "sha256": "",
           "notes": "", "error": "", "checkedUtc": _utc_now()}
    try:
        raw = _get_retry(url, timeout=timeout)
    except UpdateOffline as e:
        out["error"] = str(e)
        out["offline"] = True
        return out
    except UpdateError as e:
        out["error"] = str(e)
        return out
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        out["error"] = "远端版本信息不是合法 JSON：%s" % e
        return out
    if not isinstance(doc, dict):
        out["error"] = "远端版本信息格式不对"
        return out
    # 优先读 `client.json` 资产；没有就退回 tag_name（只给版本号，不给下载）
    asset_url = ""
    for a in doc.get("assets") or []:
        if isinstance(a, dict) and str(a.get("name") or "").lower() == ASSET_NAME:
            asset_url = str(a.get("browser_download_url") or "")
            break
    if asset_url:
        try:
            client = doc and json.loads(_get_retry(asset_url, timeout=timeout)
                                        .decode("utf-8"))
        except (UpdateError, ValueError, UnicodeDecodeError) as e:
            out["error"] = "读不到 client.json：%s" % e
            return out
        if isinstance(client, dict):
            out["remote"] = str(client.get("version") or "").strip()
            out["minVersion"] = str(client.get("minVersion") or "").strip()
            out["url"] = str(client.get("url") or "").strip()
            out["sha256"] = str(client.get("sha256") or "").strip().lower()
            out["notes"] = str(client.get("notes") or "").strip()
    if not out["remote"]:
        # 退回 tag：tag 形如 `client-26.12.2.03` 或纯版本号
        tag = str(doc.get("tag_name") or "").strip()
        m = re.search(r"(\d{1,2}\.\d{1,2}\.\d{1,2}\.\d{1,3})", tag)
        if m:
            out["remote"] = m.group(1)
            out["notes"] = str(doc.get("name") or tag)
    if not out["remote"]:
        out["error"] = "远端没有 client.json，tag 里也没有版本号"
        return out
    if out["url"] and not _host_ok(out["url"]):
        out["error"] = "下载地址不是受信任的发布域，已拒绝"
        out["url"] = ""
    out["ok"] = True
    return out


def _sha256_file(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def download(url, sha256, dest_dir, on_progress=None, timeout=TIMEOUT,
             cancel=None):
    """下载新 exe 到 `dest_dir`，边下边算 sha256。

    返回 `{path, bytes, sha256, verified}`。**校验不过就删掉半成品并抛错** ——
    留一个坏 exe 在暂存目录里，下次启动会去替换它，那才是最坏的形态。
    """
    if not _host_ok(url):
        raise UpdateError("下载地址不是受信任的发布域：%s" % url)
    expect = str(sha256 or "").strip().lower()
    if expect and not re.fullmatch(r"[0-9a-f]{64}", expect):
        raise UpdateError("client.json 里的 sha256 不合法")
    os.makedirs(dest_dir, exist_ok=True)
    name = os.path.basename(urllib.request.urlparse(url).path) or "client.exe"
    dest = os.path.join(dest_dir, name)
    tmp = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    h = hashlib.sha256()
    done = 0
    try:
        with _urlopen(req, timeout=timeout) as resp, open(tmp, "wb") as f:
            total = 0
            try:
                total = int(resp.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                total = 0
            while True:
                if cancel is not None and cancel():
                    raise UpdateError("已取消")
                b = resp.read(1 << 20)
                if not b:
                    break
                f.write(b)
                h.update(b)
                done += len(b)
                if on_progress:
                    on_progress(done, total)
    except (urllib.error.URLError, socket.timeout, OSError) as e:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise UpdateOffline("下载中断：%s" % (getattr(e, "reason", e) or e))
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    digest = h.hexdigest()
    if expect and digest != expect:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise UpdateError("下载的文件校验不过（期望 %s…，实际 %s…）"
                          % (expect[:12], digest[:12]))
    os.replace(tmp, dest)
    return {"path": dest, "bytes": done, "sha256": digest,
            "verified": bool(expect)}


def write_pending(data_dir, info):
    """记下「下次启动要替换成这个」。原子写。"""
    d = os.path.join(data_dir, UPDATE_DIR)
    os.makedirs(d, exist_ok=True)
    doc = {
        "version": str(info.get("version") or ""),
        "exe": os.path.abspath(info.get("path") or ""),
        "sha256": str(info.get("sha256") or ""),
        "bytes": int(info.get("bytes") or 0),
        "notes": str(info.get("notes") or ""),
        "stagedUtc": _utc_now(),
    }
    p = os.path.join(d, PENDING)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)
    return p


def read_pending(data_dir):
    p = os.path.join(data_dir, UPDATE_DIR, PENDING)
    try:
        with open(p, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    exe = str(doc.get("exe") or "")
    if not exe or not os.path.isfile(exe):
        return None
    return doc


def clear_pending(data_dir):
    d = os.path.join(data_dir, UPDATE_DIR)
    for n in (PENDING,):
        try:
            os.unlink(os.path.join(d, n))
        except OSError:
            pass


def apply_pending(data_dir, current_exe, log=None):
    """把暂存的新 exe 换成当前 exe。**只在启动早期调用**。

    返回 `{applied, reason, backup}`。三种结局：
      - `applied=True`：已替换，调用方应重启（或提示用户重启）
      - `applied=False, reason=...`：没替换（版本不新 / 校验不过 / 被占用），
        **旧的还能用**，不会把程序弄坏
    """
    say = log or (lambda m: None)
    doc = read_pending(data_dir)
    if not doc:
        return {"applied": False, "reason": "没有待应用的更新"}
    staged = str(doc.get("exe") or "")
    # 校验：文件还在、大小一致、sha256 一致（防下载后被别的东西改过）
    try:
        if os.path.getsize(staged) != int(doc.get("bytes") or 0):
            clear_pending(data_dir)
            return {"applied": False, "reason": "暂存文件大小不符，已丢弃"}
        if _sha256_file(staged) != str(doc.get("sha256") or ""):
            clear_pending(data_dir)
            return {"applied": False, "reason": "暂存文件校验不过，已丢弃"}
    except OSError as e:
        return {"applied": False, "reason": "读不到暂存文件：%s" % e}
    if not current_exe or not os.path.isfile(current_exe):
        return {"applied": False, "reason": "当前不是打包态（源码运行），跳过替换"}
    backup = ""
    try:
        # ① 先把当前 exe 改名备份（运行中的 exe 通常允许 rename；
        #    若被占用会抛 OSError，此时**什么都不改**直接放弃）
        backup = current_exe + ".old-" + time.strftime("%Y%m%d-%H%M%S")
        os.rename(current_exe, backup)
        say("已把旧 exe 改名为 %s" % os.path.basename(backup))
        try:
            # ② 新 exe 就位（同盘 rename；跨盘退回复制）
            try:
                os.rename(staged, current_exe)
            except OSError:
                shutil.copy2(staged, current_exe)
                try:
                    os.unlink(staged)
                except OSError:
                    pass
        except OSError as e:
            # ③ 回滚：把旧 exe 放回去，绝不留下「没有 exe」的状态
            try:
                os.rename(backup, current_exe)
            except OSError:
                pass
            return {"applied": False,
                    "reason": "替换失败（已回滚旧 exe）：%s" % e}
    except OSError as e:
        return {"applied": False, "reason": "旧 exe 改名失败（可能被占用）：%s" % e}
    clear_pending(data_dir)
    say("客户端已升级到 %s，旧版留在 %s" % (doc.get("version"), backup))
    return {"applied": True, "version": doc.get("version"), "backup": backup}


def _utc_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
