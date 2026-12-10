# -*- coding: utf-8 -*-
"""T6 下载层：GitHub 资产端点 + `.part` 断点续传。

## 为什么必须换端点

GitHub 的 `browser_download_url`（`github.com/.../releases/download/...`）在本机是
`000` 超时 —— 连 302 都发不出去，0 字节。可用通道只有 API 资产端点：

    GET https://api.github.com/repos/{owner}/{repo}/releases/assets/{id}
    Accept: application/octet-stream

跟随一次 302 到 `objects.githubusercontent.com`；实测该端点**支持 Range（206）**。
`github.com` 域不能出现在任何下载路径上（含 `releases/latest/download/...` 这种短链）。

跳转会不会把 `Range` 洗掉？不会：CPython 的 `HTTPRedirectHandler.redirect_request()`
只剔除 `content-length` / `content-type`，其余头原样带到新地址 —— 所以续传在跳转后
仍然生效（本机核对了 `urllib/request.py` 源码，2026-12-11）。

## 三条续传分支（对应方案 H4）

`.part` 是半成品，`.partmeta.json` 记「这份 `.part` 属于哪个 asset」。

| 服务端回应 | 含义 | 动作 |
|---|---|---|
| `206` + `Content-Range: bytes N-M/T` | 支持续传且起点正确 | 追加写 |
| `200`（无视 Range） | 不支持续传，或中转把 Range 洗掉了 | 截断重写（不拼接） |
| `416` + `bytes */T` | 起点 ≥ 总长：本地已下完，或 `.part` 是别的版本 | 清 meta：能校验通过就改名完成，否则删掉从 0 重下 |

## 五条不变式（单测逐条钉住）

1. **成品只在 sha256 相符后出现。** `.part` 校验通过才 `os.replace()` 到最终名 ——
   半截文件、错内容永远不会以最终文件名躺在磁盘上（后续对齐会把它当成「已就位」）。
2. **sha256 对整份 `.part` 从磁盘重算。** 续传时前缀不是本进程写的，累加式 hash
   接不上；重算 600 MB 约 1 秒，换掉「续传后 hash 静默错位」这一类最难查的故障。
3. **续传起点以 `.part` 实际字节数为准，meta 只做身份校验。** 反过来的做法（信 meta
   里的数字）在崩溃丢页缓存时会往文件里补一段空洞：长度对、内容错。
4. **身份不符就丢弃，不「尽力续上」。** 期望 sha256 / 字节数与 meta 不一致 → 删
   `.part`：拿别的文件的前缀去拼，是必然失败的浪费。
5. **失败保留 `.part`。** 中断/取消只抛类型化错误，`.part` + meta 留在原地，
   下一次调用直接续上；`FetchInterrupted` 带 `bytes_kept` 供 UI 显示进度。

## 与其它模块的边界

- 本层只负责「把字节搬下来并就位」，不决定「下到哪」也不解压 —— 那是 T7 事务层。
- `plan_parts()` 读 T2 产出的 `release/pack.json`（`formatVersion: 1`）。
  `done` 只按字节数判定（便宜）；sha256 在真正下载时校验，不符会重下。
- 网络访问只在 `_urlopen` 一处，且模块级可替换 —— 单测全程打桩、**不联网**。
"""
import json
import os
import re
import socket
import time
import urllib.error
import urllib.request

from . import fsutil

#: API 基址（可在调用侧改成镜像；本机 `api.github.com` 实测 200 可达）
DEFAULT_API_BASE = "https://api.github.com"

#: pack.json 的格式版本（T2 产出的当前版本）
PACK_FORMAT = 1

#: 半成品与续传元数据的后缀
PART_SUFFIX = ".part"
META_SUFFIX = ".partmeta.json"

#: 分块大小。256 KiB 是「进度够细」与「syscall 不太密」的折中
CHUNK_SIZE = 256 * 1024

#: 连接/读超时（秒）。600 MB 单包在 3 Mbps 下每块约 0.7 s，30 s 足够宽松
DEFAULT_TIMEOUT = 30

#: 尝试次数（含首次）。一次「失败」= 一次可续传的中断，不是失败退出
DEFAULT_MAX_ATTEMPTS = 3

#: 退避基数（秒）：0.6 / 1.2 / 2.4 …
DEFAULT_BACKOFF = 0.6

#: UA —— GitHub 对无 UA 的请求会拒；固定一个可辨识的
USER_AGENT = "D2RLoaderManager-remote-fetch/1.0"

#: owner / repo / tag 进 URL 之前必须过白名单：它们是外部输入，
#: 不校验就能被拼出 `../repos/other` 之类的路径（发出不该发的请求）
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")

#: 分包文件名：只允许 basename，不许目录分隔符与 Windows 保留字符
_FILE_RE = re.compile(r"^[^/\\:*?\"<>|\x00-\x1f]{1,180}$")

#: `Content-Range: bytes 100-499/1234` / `bytes */1234`
_CR_RE = re.compile(r"^bytes\s+(\d+)-(\d+)/(\d+|\*)\s*$", re.I)
_CR_UNSAT_RE = re.compile(r"^bytes\s+\*/(\d+)\s*$", re.I)

_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


# --------------------------------------------------------------------------
# 错误体系：上层只需要认名字就能给中文文案，不用碰 urllib 的原始异常
# --------------------------------------------------------------------------
class FetchError(RuntimeError):
    """下载层所有错误的基类。

    `retryable` 决定重试循环要不要再试一次 —— 从类上声明而不是在循环里
    逐个 `isinstance` 判断：新增一个可重试错误时，只需覆盖这个属性。
    """

    retryable = False


class FetchOfflineError(FetchError):
    """连不上 / 超时 / 连接被重置 —— 可重试（`.part` 已保留，下次续上）。"""

    retryable = True


class FetchServerError(FetchError):
    """5xx 或响应不是合法 JSON —— 可重试（服务端抖动）。"""

    retryable = True


class FetchForbiddenError(FetchError):
    """401 / 403：要凭据，或匿名配额打满（60 次/小时）。不可重试。"""


class FetchNotFoundError(FetchError):
    """404：asset id / release tag 不存在。不可重试。"""


class FetchHashMismatchError(FetchError):
    """内容 sha256 与期望不符 —— **已丢弃，不写入**。不可重试。"""


class FetchSizeMismatchError(FetchError):
    """字节数与期望不符（多半是 asset id 指到了别的文件）。不可重试。"""


class FetchCancelled(FetchError):
    """调用方主动取消 —— `.part` 保留，下次可续。不可重试。"""


class FetchInterrupted(FetchError):
    """重试用尽仍中断。`.part` + meta 保留，下次调用直接续上。"""

    def __init__(self, message, bytes_kept=0, part_path=""):
        FetchError.__init__(self, message)
        self.bytes_kept = int(bytes_kept or 0)
        self.part_path = part_path


class _Retry(FetchError):
    """内部信号：需要「清 meta / 清 .part 后从 0 重来」。

    不暴露给上层：重试循环会把它转成 `FetchInterrupted`（若尝试次数用尽）。
    """

    retryable = True


# --------------------------------------------------------------------------
# 可替换的网络与时间原语（单测打桩点）
# --------------------------------------------------------------------------
def _urlopen(req, timeout=None):
    return urllib.request.urlopen(req, timeout=timeout)


def _sleep(seconds):
    time.sleep(seconds)


# --------------------------------------------------------------------------
# 小工具：路径、大小、哈希、meta
# --------------------------------------------------------------------------
def part_paths(dest_path):
    """返回 `{final, part, meta}` 三个绝对路径。"""
    final = os.path.abspath(dest_path)
    return {"final": final,
            "part": final + PART_SUFFIX,
            "meta": final + META_SUFFIX}


def _file_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _unlink(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _close(resp):
    if resp is None:
        return
    try:
        resp.close()
    except Exception:                      # noqa: BLE001 —— 关不掉不影响结论
        pass


def _norm_sha(value):
    s = str(value or "").strip().lower()
    return s or ""


def _sha_ok(digest, expect_sha256):
    """期望为空视为「不校验」（调用方没给 sha 时只能信大小）。"""
    if not expect_sha256:
        return bool(digest)
    return _norm_sha(digest) == expect_sha256


def _utc_now():
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_meta(path):
    """读 `.partmeta.json`。任何问题（缺失/坏 JSON/不是对象）都返回 None。"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def _write_meta(path, doc):
    """原子写 meta（临时文件 + replace）：读到半截 JSON 等于没有 meta。"""
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1, sort_keys=True)
        os.replace(tmp, path)
    except OSError as e:
        _unlink(tmp)
        raise FetchError("无法写入续传元数据（%s）：%s" % (path, e))


def _meta_matches(doc, *, url, asset_id, expect_sha256, expect_bytes):
    """这份 `.part` 是不是「这次要下的那个文件」。

    四项能比就比；调用方没给期望值的项不参与判定（否则永远不匹配）。
    """
    try:
        if int(doc.get("assetId") or 0) != int(asset_id):
            return False
    except (TypeError, ValueError):
        return False
    if doc.get("url") and doc.get("url") != url:
        return False
    m_sha = _norm_sha(doc.get("expectedSha256"))
    if expect_sha256 and m_sha and m_sha != expect_sha256:
        return False
    m_bytes = doc.get("expectedBytes")
    if expect_bytes is not None and m_bytes is not None:
        try:
            if int(m_bytes) != expect_bytes:
                return False
        except (TypeError, ValueError):
            return False
    return True


def _cr_start(text):
    """从 `Content-Range` 里取本次响应的起始偏移；解析不出返回 None。"""
    m = _CR_RE.match((text or "").strip())
    return int(m.group(1)) if m else None


def _cr_total(text):
    m = _CR_RE.match((text or "").strip())
    if not m:
        return None
    return None if m.group(3) == "*" else int(m.group(3))


def _cr_unsat_total(text):
    """`Content-Range: bytes */1234` —— 416 响应里唯一有用的信息。"""
    m = _CR_UNSAT_RE.match((text or "").strip())
    return int(m.group(1)) if m else None


def _advertised_total(cr_text, headers, start):
    """远端声明的完整文件大小（`start + Content-Length` 或 `Content-Range` 的 total）。"""
    total = _cr_total(cr_text)
    if total is not None:
        return total
    raw = None
    try:
        raw = headers.get("Content-Length") if headers is not None else None
    except Exception:                      # noqa: BLE001 —— 取不到就当没有
        raw = None
    if raw is None:
        return None
    try:
        return start + int(raw)
    except (TypeError, ValueError):
        return None


def _map_http_error(err):
    """把 `urllib.error.HTTPError` 映射成类型化错误（带中文原因与可操作提示）。"""
    code = int(getattr(err, "code", 0) or 0)
    hint = ""
    try:
        left = err.headers.get("X-RateLimit-Remaining") if err.headers is not None else None
        if left is not None and str(left).strip() == "0":
            hint = "（匿名 API 配额已用尽：每小时 60 次；配置 token 可提到 5000 次）"
    except Exception:                      # noqa: BLE001
        hint = ""
    msg = "GitHub 返回 HTTP %d：%s%s" % (code, getattr(err, "reason", ""), hint)
    if code == 401:
        return FetchForbiddenError("需要凭据（401）：token 无效或已过期%s" % hint)
    if code == 403:
        return FetchForbiddenError("拒绝访问（403）：可能触发了限流或权限不足%s" % hint)
    if code == 404:
        return FetchNotFoundError("资源不存在（404）：asset id 或 release tag 写错了？")
    if 500 <= code < 600:
        return FetchServerError(msg)
    return FetchError(msg)


def _check_name(value, label):
    s = str(value or "").strip()
    if not _NAME_RE.match(s) or ".." in s:
        raise FetchError("非法的 %s：%r" % (label, value))
    return s


def _check_asset_id(value):
    """asset id 是外部输入，必须先是正整数才能拼进 URL 路径。"""
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError):
        raise FetchError("非法的 asset id：%r" % (value,))
    if n <= 0:
        raise FetchError("非法的 asset id：%r" % (value,))
    return n


def _progress(on_progress, done, total):
    """上报进度。回调里抛的异常**被吞掉** —— 进度不该把下载搞崩。"""
    if not on_progress:
        return
    try:
        on_progress(done, total)
    except Exception:                      # noqa: BLE001
        pass


# --------------------------------------------------------------------------
# pack.json → 下载计划
# --------------------------------------------------------------------------
def plan_parts(pack_doc, out_dir):
    """把 `release/pack.json` 变成一份可执行的下载计划。

    校验的每一项都是「不校验就会写错位置或下错文件」的：
    文件名必须是 basename（否则 `..\\x.zip` 会写到目录外）、sha256 必须是 64 位
    十六进制（否则「校验」形同虚设）、bytes 必须是非负整数（否则进度与判定失真）。

    `done` **只按字节数判定**：算 8 个包的 sha256 要好几个 GB 的读，
    展示进度时不该付这个代价；真校验在 `download()` 里做，不符会重下。
    """
    if not isinstance(pack_doc, dict):
        raise FetchError("pack.json 不是 JSON 对象")
    fv = pack_doc.get("formatVersion")
    if fv != PACK_FORMAT:
        raise FetchError("不认识的 pack.json 版本：%r（本客户端支持 %d）" % (fv, PACK_FORMAT))
    raw = pack_doc.get("parts")
    if not isinstance(raw, list) or not raw:
        raise FetchError("pack.json 里没有 parts，无法规划下载")

    out_abs = os.path.abspath(out_dir)
    parts = []
    ordered = list(raw)
    if all(isinstance(p, dict) and p.get("index") is not None for p in ordered):
        try:
            ordered.sort(key=lambda p: int(p["index"]))
        except (TypeError, ValueError):
            pass

    for i, item in enumerate(ordered, 1):
        if not isinstance(item, dict):
            raise FetchError("parts[%d] 不是对象" % i)
        name = str(item.get("file") or "").strip()
        if not name or "/" in name or "\\" in name or name in (".", "..") \
                or not _FILE_RE.match(name):
            raise FetchError("分包文件名不合法（必须是纯文件名）：%r" % (name,))
        sha = _norm_sha(item.get("sha256"))
        if not _HEX_RE.match(sha):
            raise FetchError("分包 %s 的 sha256 不合法：%r" % (name, item.get("sha256")))
        try:
            size = int(item.get("bytes"))
        except (TypeError, ValueError):
            raise FetchError("分包 %s 的 bytes 不是整数：%r" % (name, item.get("bytes")))
        if size < 0:
            raise FetchError("分包 %s 的 bytes 为负：%d" % (name, size))
        dest = os.path.join(out_abs, name)
        have = _file_size(dest)
        parts.append({
            "index": i,
            "file": name,
            "sha256": sha,
            "bytes": size,
            "path": dest,
            "partPath": dest + PART_SUFFIX,
            "metaPath": dest + META_SUFFIX,
            "haveBytes": have,
            "done": have == size,
        })

    return {
        "parts": parts,
        "totalParts": len(parts),
        "totalBytes": sum(p["bytes"] for p in parts),
        "pendingBytes": sum(p["bytes"] for p in parts if not p["done"]),
        "note": "done 只按字节数判定；sha256 在下载时校验，不符会重下",
    }


# --------------------------------------------------------------------------
# 下载器
# --------------------------------------------------------------------------
class Fetcher(object):
    """GitHub 资产端点客户端。`urlopen` / `sleep` 可注入 → 单测不联网。"""

    def __init__(self, *, token=None, api_base=DEFAULT_API_BASE,
                 timeout=DEFAULT_TIMEOUT, chunk_size=CHUNK_SIZE,
                 max_attempts=DEFAULT_MAX_ATTEMPTS, backoff=DEFAULT_BACKOFF,
                 user_agent=USER_AGENT, urlopen=None, sleep=None):
        self.token = str(token or "").strip()
        self.api_base = str(api_base or DEFAULT_API_BASE).rstrip("/")
        self.timeout = timeout
        self.chunk_size = int(chunk_size)
        self.max_attempts = max(1, int(max_attempts))
        self.backoff = float(backoff)
        self.user_agent = user_agent
        self._urlopen = urlopen                 # None → 用模块级（运行时可替换）
        self._sleep = sleep

    # -- 打桩点 ------------------------------------------------------------
    def _open(self, req, timeout=None):
        opener = self._urlopen or _urlopen
        return opener(req, timeout or self.timeout)

    def _wait(self, seconds):
        fn = self._sleep or _sleep
        try:
            fn(seconds)
        except Exception:                   # noqa: BLE001 —— 等不了就继续
            pass

    # -- URL ---------------------------------------------------------------
    def asset_url(self, owner, repo, asset_id):
        """资产下载 URL。**不走** `browser_download_url`（在 `github.com` 上，本机不通）。"""
        o = _check_name(owner, "owner")
        r = _check_name(repo, "repo")
        aid = _check_asset_id(asset_id)
        return "%s/repos/%s/%s/releases/assets/%d" % (self.api_base, o, r, aid)

    def release_url(self, owner, repo, tag=None):
        o = _check_name(owner, "owner")
        r = _check_name(repo, "repo")
        if tag:
            t = _check_name(tag, "release tag")
            return "%s/repos/%s/%s/releases/tags/%s" % (self.api_base, o, r, t)
        return "%s/repos/%s/%s/releases/latest" % (self.api_base, o, r)

    def _api_headers(self, accept="application/vnd.github+json"):
        h = {"User-Agent": self.user_agent, "Accept": accept}
        if self.token:
            h["Authorization"] = "Bearer " + self.token
        return h

    # -- release 资产列表 ---------------------------------------------------
    def list_release_assets(self, owner, repo, tag=None):
        """列出 release 的资产，返回 `{tag, assets, byName, count}`。

        这层存在的唯一理由：拿 `assets[].id`。`browser_download_url` 不能用。
        """
        url = self.release_url(owner, repo, tag)
        req = urllib.request.Request(url, headers=self._api_headers())
        resp = None
        try:
            try:
                resp = self._open(req, self.timeout)
            except urllib.error.HTTPError as e:
                raise _map_http_error(e)
            except (urllib.error.URLError, socket.timeout, OSError) as e:
                raise FetchOfflineError("连不上 GitHub API：%s" % e)
            try:
                raw = resp.read()
            except (socket.timeout, OSError) as e:
                raise FetchOfflineError("读取 release 信息时连接中断：%s" % e)
        finally:
            _close(resp)

        try:
            doc = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            raise FetchServerError("release 信息不是合法 JSON（可能被网关拦截）")
        if not isinstance(doc, dict):
            raise FetchServerError("release 信息结构异常（不是对象）")

        assets = []
        for a in doc.get("assets") or []:
            if not isinstance(a, dict) or a.get("id") is None:
                continue
            name = str(a.get("name") or "").strip()
            if not name:
                continue
            try:
                aid = int(a["id"])
                size = int(a.get("size") or 0)
            except (TypeError, ValueError):
                # 镜像/网关返回结构异常时，宁可整条拒绝，也不要带着假 id 去下载
                raise FetchServerError(
                    "release 资产条目结构异常（id/size 不是整数）：%r" % (a.get("id"),))
            assets.append({
                "id": aid,
                "name": name,
                "size": size,
                "contentType": a.get("content_type") or "",
                "state": a.get("state") or "",
            })
        by_name = {}
        for a in assets:
            by_name[a["name"].casefold()] = a
        return {"tag": tag or "", "assets": assets, "byName": by_name,
                "count": len(assets)}

    # -- 单个资产下载 -------------------------------------------------------
    def download(self, owner, repo, asset_id, dest_path, *, expect_sha256=None,
                 expect_bytes=None, on_progress=None, cancel=None,
                 max_attempts=None):
        """下载一个资产到 `dest_path`，支持续传。

        返回 `{path, sha256, bytes, status, attempts, resumedFrom, restarted, replaced}`。
        `status` 取值：`skipped`（已有成品且校验通过）/ `downloaded`（全新下载）/
        `resumed`（206 续写）/ `restarted`（200 无视 Range 或起点不符，截断重写）/
        `promoted`（416 但本地 `.part` 已完整，直接改名）。

        ⚠️ 校验通过才 `os.replace()` 成最终名 —— 任何失败路径都不留「看起来完整」的包。
        """
        url = self.asset_url(owner, repo, asset_id)
        asset_id = _check_asset_id(asset_id)
        paths = part_paths(dest_path)
        final, part, meta = paths["final"], paths["part"], paths["meta"]
        parent = os.path.dirname(final)
        if parent:
            try:
                os.makedirs(parent, exist_ok=True)
            except OSError as e:
                raise FetchError("无法创建下载目录：%s" % e)

        expect_sha256 = _norm_sha(expect_sha256)
        if expect_bytes is not None:
            try:
                expect_bytes = int(expect_bytes)
            except (TypeError, ValueError):
                raise FetchError("expect_bytes 不是整数：%r" % (expect_bytes,))
            if expect_bytes < 0:
                raise FetchError("expect_bytes 为负：%d" % expect_bytes)

        limit = max(1, int(max_attempts or self.max_attempts))

        # ① 已有成品：校验通过就**零网络**返回（重复执行不该再下一遍 600 MB）
        replaced = False
        if os.path.isfile(final):
            digest = fsutil.sha256_file(final)
            if digest is None:
                # 读不出来（权限/被占用/磁盘错）**不能当「内容不对」删掉重下** ——
                # 那会把一个可能完好的 600 MB 文件因一次读失败而毁掉
                raise FetchError("无法读取已存在的文件（权限或被占用？）：%s" % final)
            if _sha_ok(digest, expect_sha256) and \
                    (expect_bytes is None or _file_size(final) == expect_bytes):
                return _result(final, digest, "skipped", 0, 0, False, False)
            _unlink(final)              # 内容不可信 → 不能留着被后续当成「已就位」
            replaced = True

        # ② 复原续传起点（身份不符则丢弃）
        offset = self._resume_offset(paths, url=url, asset_id=asset_id,
                                     expect_sha256=expect_sha256,
                                     expect_bytes=expect_bytes)

        # ③ 重试循环：一次「失败」只是一次可续传的中断
        attempts = 0
        last_err = None
        while attempts < limit:
            attempts += 1
            try:
                return self._attempt(url, paths, offset=offset,
                                     asset_id=asset_id,
                                     expect_sha256=expect_sha256,
                                     expect_bytes=expect_bytes,
                                     on_progress=on_progress, cancel=cancel,
                                     attempts=attempts, replaced=replaced)
            except FetchError as e:
                if not e.retryable:
                    raise
                last_err = e
                offset = _file_size(part)       # 已写下的就是可续传的起点
                if attempts >= limit:
                    break
                self._wait(self.backoff * (2 ** (attempts - 1)))

        raise FetchInterrupted(
            "下载中断（尝试 %d 次）：%s。已保留 %d 字节，下次可续传。"
            % (attempts, last_err, _file_size(part)),
            bytes_kept=_file_size(part), part_path=part)

    # -- 内部：续传起点 -----------------------------------------------------
    def _resume_offset(self, paths, *, url, asset_id, expect_sha256, expect_bytes):
        """返回可续传的字节数；身份不能确认时删掉 `.part` 返回 0。"""
        part, meta = paths["part"], paths["meta"]
        size = _file_size(part)
        if size <= 0:
            _unlink(part)
            _unlink(meta)
            return 0
        doc = _read_meta(meta)
        if not doc:
            # 没有 meta 就无法证明这份 .part 属于哪个文件 —— 宁可重下
            _unlink(part)
            _unlink(meta)
            return 0
        if not _meta_matches(doc, url=url, asset_id=asset_id,
                             expect_sha256=expect_sha256,
                             expect_bytes=expect_bytes):
            _unlink(part)
            _unlink(meta)
            return 0
        return size

    # -- 内部：单次尝试 -----------------------------------------------------
    def _attempt(self, url, paths, *, offset, asset_id, expect_sha256,
                 expect_bytes, on_progress, cancel, attempts, replaced):
        final, part, meta = paths["final"], paths["part"], paths["meta"]
        headers = {"User-Agent": self.user_agent,
                   "Accept": "application/octet-stream"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if offset > 0:
            headers["Range"] = "bytes=%d-" % offset
        req = urllib.request.Request(url, headers=headers)

        resp = None
        try:
            try:
                resp = self._open(req, self.timeout)
            except urllib.error.HTTPError as e:
                if int(getattr(e, "code", 0) or 0) == 416:
                    cr = None
                    try:
                        cr = e.headers.get("Content-Range") if e.headers is not None else None
                    except Exception:      # noqa: BLE001
                        cr = None
                    _close(e)
                    return self._promote_or_restart(
                        paths, cr_text=cr, asset_id=asset_id, url=url,
                        expect_sha256=expect_sha256, expect_bytes=expect_bytes,
                        offset=offset, attempts=attempts, replaced=replaced)
                raise _map_http_error(e)
            except (urllib.error.URLError, socket.timeout, OSError) as e:
                raise FetchOfflineError("网络中断：%s" % e)

            status = int(getattr(resp, "status", None) or getattr(resp, "code", 0) or 0)
            hdrs = getattr(resp, "headers", None)
            cr_text = None
            try:
                cr_text = hdrs.get("Content-Range") if hdrs is not None else None
            except Exception:              # noqa: BLE001
                cr_text = None

            # --- 三分支里的前两支：200 重下 / 206 续写 ---
            restarted = False
            if offset > 0 and status == 200:
                mode, start, restarted = "wb", 0, True      # 服务端无视 Range → 截断重写
            elif status == 206:
                got_start = _cr_start(cr_text)
                if offset > 0 and got_start is not None and got_start != offset:
                    # 起点与我们手里的字节对不上：拼接必然错位
                    _unlink(part)
                    _unlink(meta)
                    raise _Retry("206 起点 %d 与本地 %d 不一致，已清 .part 从 0 重下"
                                 % (got_start, offset))
                mode, start = ("ab" if offset > 0 else "wb"), offset
            else:
                mode, start = ("ab" if offset > 0 else "wb"), offset

            advertised = _advertised_total(cr_text, hdrs, start)
            if expect_bytes is not None and advertised is not None \
                    and advertised != expect_bytes:
                # asset id 指到了别的文件（或 pack.json 过期）—— 早失败，别白下 600 MB
                raise FetchSizeMismatchError(
                    "远端大小 %d 与 pack.json 的 %d 不符（asset id 是否指错了文件？）"
                    % (advertised, expect_bytes))

            _write_meta(meta, {
                "formatVersion": 1,
                "assetId": int(asset_id),
                "url": url,
                "expectedSha256": expect_sha256,
                "expectedBytes": expect_bytes,
                "bytesOnDisk": start,
                "updatedUtc": _utc_now(),
            })

            total_hint = expect_bytes if expect_bytes is not None else advertised
            got = start
            with open(part, mode) as f:
                try:
                    _progress(on_progress, got, total_hint)
                    while True:
                        if cancel is not None and cancel():
                            raise FetchCancelled(
                                "下载已取消（已保留 %d 字节，下次可续传）" % got)
                        try:
                            chunk = resp.read(self.chunk_size)
                        except (socket.timeout, OSError) as e:
                            raise FetchOfflineError("读取数据时连接中断：%s" % e)
                        if not chunk:
                            break
                        f.write(chunk)
                        got += len(chunk)
                        _progress(on_progress, got, total_hint)
                finally:
                    try:
                        f.flush()
                        os.fsync(f.fileno())        # 让「文件长度」与内容一致
                    except OSError:
                        pass
        finally:
            _close(resp)

        # --- 收尾：大小 / sha256 / 改名 ---
        total = _file_size(part)
        if expect_bytes is not None and total != expect_bytes:
            if total < expect_bytes:
                # 服务端「正常结束」但字节不够：可续传（下轮带 Range 继续）
                raise _Retry("连接提前结束：%d/%d 字节" % (total, expect_bytes))
            _unlink(part)
            _unlink(meta)
            raise FetchSizeMismatchError(
                "下载后大小 %d 超过期望 %d，已丢弃" % (total, expect_bytes))

        digest = fsutil.sha256_file(part)           # 整份重算（续传前缀也覆盖）
        if digest is None:
            # 读不出来 ≠ 内容不对：保留现场（.part + meta），别把可续的东西删了
            raise FetchError("无法读取 .part 做校验（磁盘错误或被占用？）：%s" % part)
        if not _sha_ok(digest, expect_sha256):
            _unlink(part)
            _unlink(meta)
            raise FetchHashMismatchError(
                "校验失败（sha256）：期望 %s，实际 %s。已丢弃，未写入。"
                % (expect_sha256 or "(未提供)", digest))

        try:
            os.replace(part, final)
        except OSError as e:
            raise FetchError("改名落盘失败：%s" % e)
        _unlink(meta)
        if restarted:
            state = "restarted"
        elif start > 0:
            state = "resumed"
        else:
            state = "downloaded"
        return _result(final, digest, state, attempts, start, restarted, replaced)

    # -- 内部：416（起点 ≥ 总长） -------------------------------------------
    def _promote_or_restart(self, paths, *, cr_text, asset_id, url,
                            expect_sha256, expect_bytes, offset, attempts,
                            replaced):
        """416 的两条出路：本地 `.part` 已完整 → 改名完成；否则清 meta 从 0 重下。"""
        final, part, meta = paths["final"], paths["part"], paths["meta"]
        total = _cr_unsat_total(cr_text)
        size = _file_size(part)
        if total is not None and size == total:
            digest = fsutil.sha256_file(part)
            if digest is None:
                raise FetchError("无法读取 .part 做校验（磁盘错误或被占用？）：%s" % part)
            if _sha_ok(digest, expect_sha256):
                try:
                    os.replace(part, final)
                except OSError as e:
                    raise FetchError("改名落盘失败：%s" % e)
                _unlink(meta)
                return _result(final, digest, "promoted", attempts, offset, False,
                               replaced)
        _unlink(part)
        _unlink(meta)
        raise _Retry(
            "416（%s）：本地 .part 与远端不一致（现有 %d 字节），已清 meta 从 0 重下"
            % (cr_text or "无 Content-Range", size))

    # -- 批量：按计划下载 ---------------------------------------------------
    def download_plan(self, plan, assets, *, owner, repo, on_progress=None,
                      on_part=None, cancel=None):
        """按 `plan_parts()` 的计划逐个下载。

        `assets` 取 `list_release_assets()` 的返回值 —— 由它把「文件名」映射到
        「asset id」。**只用文件名匹配**，因为 pack.json 里没有 asset id
        （asset id 只有上传后才存在，写进 pack.json 会让产物不可复算）。
        """
        by_name = (assets or {}).get("byName") or {}
        results = []
        for p in plan["parts"]:
            if p["done"]:
                item = {"file": p["file"], "status": "skipped", "bytes": p["bytes"]}
                results.append(item)
                if on_part:
                    on_part(p["file"], "skipped", item)
                continue
            meta = by_name.get(p["file"].casefold())
            if meta is None:
                raise FetchNotFoundError(
                    "release 里没有名为 %s 的资产（请确认已上传，且文件名与 pack.json 一致）"
                    % p["file"])
            item = self.download(owner, repo, meta["id"], p["path"],
                                 expect_sha256=p["sha256"],
                                 expect_bytes=p["bytes"],
                                 on_progress=on_progress, cancel=cancel)
            item["file"] = p["file"]
            item["assetId"] = meta["id"]
            results.append(item)
            if on_part:
                on_part(p["file"], item["status"], item)
        return {"results": results, "totalParts": len(results)}


def _result(path, digest, status, attempts, resumed_from, restarted, replaced):
    return {
        "path": path,
        "sha256": digest,
        "bytes": _file_size(path),
        "status": status,
        "attempts": int(attempts),
        "resumedFrom": int(resumed_from or 0),
        "restarted": bool(restarted),
        "replaced": bool(replaced),
    }
