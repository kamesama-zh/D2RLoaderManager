# -*- coding: utf-8 -*-
"""D2RLoader Hub 客户端 —— **本项目唯一的联网下载点**（Hub 融合 P1，2026-10-15）。

设计约束（见 `docs/Hub融合可行性分析-2026-10-13.md` §4.1 / §5 / §6）：

1. **网络代码只在这一个文件里**，且 `_urlopen` 可注入 —— 单测全程打桩、**不联网**
   （照 `configview/translator.py` 的范式：模块级 `_urlopen` 覆盖即可打桩）。
2. **基址不写死**：优先取设置里的 `hub_base_url`，缺省用 `DEFAULT_BASE`，
   便于自建镜像与测试。
3. **全部失败都转成类型化错误**（`HubError` 家族），上层据此给中文文案；
   绝不把 urllib 的原始异常抛到 UI 层。
4. **`pageSize` 服务端上限 50**（实测 >50 返回 400）→ 客户端**先夹到上限**，
   不把 400 抛给用户；同时仍把服务端返回的 4xx 映射成类型化错误。
5. **更新判定用 `latestRelease.sha256`**，不用版本号字符串
   （实测 hub 的 `version` 有 `beta` / `Release` / `0.9.36-release`，不是规范 semver）。
6. **slug / releaseId 进 URL 之前先做白名单校验** —— 它们是外部输入，
   不校验就能被拼出 `../` 之类的路径。校验不过直接报错，**不发请求**。

本轮（P1）只做「拿到东西」：`meta / list / detail / download`（含 sha256 校验）。
下载之后的「解压 → 复用既有导入流水线 → 入库」属于 P3，更新判定属于 P2。
"""
import hashlib
import json
import os
import re
import socket
import urllib.error
import urllib.parse
import urllib.request

#: 缺省基址（可在设置里用 `hub_base_url` 覆盖，便于自建镜像与测试）
DEFAULT_BASE = "https://d2rloader.net/api/v1/hub"

#: 服务端实测上限：`pageSize` 超过它返回 400（见可行性分析 §1.2）
MAX_PAGE_SIZE = 50

#: 连接超时 / 下载超时（秒）。下载单独给更长的时间（实测有 10MB 级包、上限 100MB）
DEFAULT_TIMEOUT = 10
DEFAULT_DOWNLOAD_TIMEOUT = 60

#: UA —— 有些服务端对 urllib 默认 UA 不友好；固定一个可辨识的。
USER_AGENT = "D2RLoaderManager-hub-client/1.0"

#: 下载分块大小（2026-10-15，P4c）。**必须分块**：一次性 read() 期间无法报进度、
#: 也无法响应取消 —— 用户点「取消」得等整包读完。
CHUNK_SIZE = 64 * 1024

#: slug / releaseId 白名单。**外部输入直接拼进 URL 路径**，必须先校验。
#: 拦的是「注入」而不是「长度」：不许 `/`（路径穿越）、不许 `?`/`#`（查询注入）、
#: 不许空白；再单独禁掉 `..`（`/plugins/..` 会被服务端解析成上一级）。
_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_RELEASE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,63}$")


# --------------------------------------------------------------------------
# 错误体系：上层只需要认这几个名字，就能给出人话文案
# --------------------------------------------------------------------------
class HubError(RuntimeError):
    """Hub 客户端所有错误的基类。"""


#: `_request` 里不该被二次映射的错误类型（已是 HubError 家族，直接放行）
hub_error_types = (HubError,)


class HubOfflineError(HubError):
    """连不上 / 超时 / DNS 失败 —— 上层显示「无法连接 Hub」，而不是崩。"""


class HubNotFoundError(HubError):
    """404：slug 或 releaseId 在服务端不存在。"""


class HubBadRequestError(HubError):
    """4xx（非 404）：请求本身不合法，或本地校验没过。"""


class HubServerError(HubError):
    """5xx 或响应不是合法 JSON。"""


class HubHashMismatchError(HubError):
    """下载内容的 sha256 与期望不符 —— **拒绝入库**（防传输损坏/被替换）。"""


class HubCancelledError(HubError):
    """用户主动取消了下载。

    ⚠️ 这**不是故障**：上层应如实提示「已取消」，而不是报错、更不该重试。
    """


def _urlopen(req, timeout):
    """模块级联网入口（测试直接替换它即可打桩，照 translator.py 范式）。"""
    return urllib.request.urlopen(req, timeout=timeout)


def sha256_hex(data):
    """`bytes` 的 sha256（十六进制小写）。"""
    return hashlib.sha256(data).hexdigest()


class HubClient(object):
    """D2RLoader Hub 的只读客户端（meta / list / detail / download）。

    典型用法::

        c = HubClient(settings=api.state.settings)
        meta = c.meta()                       # 筛选项字典
        page = c.list_plugins(q="damage")     # 一页列表
        allp = c.list_all_plugins()           # 自动翻页（59 条 = 2 页）
        det  = c.plugin_detail("floating-damage")
        rep  = c.download_release(rid, dest, expect_sha256=det["latestRelease"]["sha256"])
    """

    def __init__(self, base_url=None, settings=None, timeout=DEFAULT_TIMEOUT,
                 download_timeout=DEFAULT_DOWNLOAD_TIMEOUT, urlopen=None):
        s = settings or {}
        base = base_url or s.get("hub_base_url") or DEFAULT_BASE
        self.base = str(base).rstrip("/")
        self.timeout = timeout
        self.download_timeout = download_timeout
        # 实例级注入优先；否则用模块级 _urlopen（运行时可被测试替换）
        self._urlopen = urlopen

    # ------------------------------------------------------------------
    # 内部：统一请求 / 错误映射
    # ------------------------------------------------------------------
    def _open(self, req, timeout):
        opener = self._urlopen or _urlopen
        try:
            return opener(req, timeout)
        except urllib.error.HTTPError as e:
            # ⚠ HTTPError 是 URLError 的子类，**必须先捕获**，否则永远走不到这里
            code = getattr(e, "code", 0)
            if code == 404:
                raise HubNotFoundError("Hub 上找不到该资源（404）：%s"
                                       % getattr(e, "url", ""))
            if 400 <= code < 500:
                raise HubBadRequestError("Hub 拒绝了请求（%s）：%s"
                                         % (code, getattr(e, "url", "")))
            raise HubServerError("Hub 服务端错误（%s）：%s"
                                 % (code, getattr(e, "url", "")))
        except (urllib.error.URLError, socket.timeout, OSError) as e:
            # 连接被拒 / DNS 失败 / 超时 / 断网都落这里
            raise HubOfflineError("无法连接 Hub：%s" % (getattr(e, "reason", e) or e))

    def _request(self, path, params=None, timeout=None):
        url = self.base + path
        if params:
            url = url + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        })
        # ★ 2026-12-13（UI 评审时抓到）：`_open` 只包了**建连**阶段；
        #   `resp.read()` 读正文时的超时 / 断流是裸 TimeoutError / OSError，
        #   不会被映射成 HubError → 上层 `except HubError` 接不住，
        #   落到 `except Exception` 的兜底分支。插件库页因此整页 500，
        #   而不是按设计降级成「在线侧不可用，本地照常」。
        try:
            with self._open(req, timeout or self.timeout) as resp:
                return resp.read()
        except hub_error_types:
            raise
        except (TimeoutError, socket.timeout, OSError, urllib.error.URLError) as e:
            raise HubOfflineError("Hub 响应中断（读取正文时）：%s"
                                  % (getattr(e, "reason", e) or e))

    def _json(self, path, params=None, timeout=None):
        raw = self._request(path, params, timeout)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception as e:
            raise HubServerError("Hub 返回的不是合法 JSON：%s" % e)
        if not isinstance(data, (dict, list)):
            raise HubServerError("Hub 返回的 JSON 结构异常：%s" % type(data).__name__)
        return data

    # ------------------------------------------------------------------
    # 只读接口
    # ------------------------------------------------------------------
    def meta(self):
        """筛选项字典：`loaderVersions[]` / `tags[]` / `uploads{}`。

        ⚠ UI 的筛选项**直接用这里的字典**，绝不硬编码（hub 加标签时界面自动跟上）。
        """
        return self._json("/meta")

    def list_plugins(self, q="", type="", tag="", sort="newest",
                     loader_version_id="", page=1, page_size=MAX_PAGE_SIZE):
        """一页列表：`{items[], page, pageSize, total}`。

        `page_size` 会被**夹到 [1, MAX_PAGE_SIZE]** —— 服务端超过 50 直接 400，
        与其把错误抛给用户，不如按它的上限取（用户要更多就翻页）。
        """
        try:
            ps = int(page_size)
        except (TypeError, ValueError):
            ps = MAX_PAGE_SIZE
        try:
            pg = int(page)
        except (TypeError, ValueError):
            pg = 1
        ps = max(1, min(ps, MAX_PAGE_SIZE))
        pg = max(1, pg)

        params = {"page": pg, "pageSize": ps, "sort": sort or "newest"}
        if q:
            params["q"] = q
        if type:
            params["type"] = type
        if tag:
            params["tag"] = tag
        if loader_version_id:
            params["loaderVersionId"] = loader_version_id

        data = self._json("/plugins", params)
        if isinstance(data, list):                 # 容错：万一返回裸数组
            data = {"items": data}
        items = data.get("items")
        data["items"] = items if isinstance(items, list) else []
        data.setdefault("page", pg)
        data.setdefault("pageSize", ps)
        if not isinstance(data.get("total"), int):
            data["total"] = len(data["items"])
        return data

    def list_all_plugins(self, page_size=MAX_PAGE_SIZE, max_pages=20, **kw):
        """自动翻页拿全量（实测 59 条 = 2 页）。`max_pages` 是防跑飞的硬上限。"""
        out = []
        page = 1
        total = None
        while page <= max_pages:
            d = self.list_plugins(page=page, page_size=page_size, **kw)
            out.extend(d.get("items") or [])
            total = d.get("total")
            if not d.get("items"):
                break
            if isinstance(total, int) and len(out) >= total:
                break
            page += 1
        return out

    def check_updates(self, entries):
        """拉全量远端列表 → 与本地索引比对 → 可更新清单（联网 + 纯逻辑各一半）。"""
        remote = build_sha_index(self.list_all_plugins())
        return diff_updates(entries, remote)

    def plugin_detail(self, slug):
        """详情：列表字段 + `releases[]`（版本历史）+ `comments[]` + `author{}`。"""
        s = self._check_slug(slug)
        return self._json("/plugins/" + urllib.parse.quote(s, safe=""))

    # ------------------------------------------------------------------
    # 下载
    # ------------------------------------------------------------------
    def fetch_release_stream(self, release_id):
        """打开 release 的下载流，返回 `(resp, total_bytes_or_None)`。**调用方负责 close**。

        为什么不自带读取：调用方要**边读边报进度、并随时取消** ——
        一次性 read() 期间既看不到进度，也没机会响应取消。
        `total` 可能为 None（服务端没给 `Content-Length`）：这时只能报「已下多少」。
        """
        rid = self._check_release_id(release_id)
        req = urllib.request.Request(
            self.base + "/releases/%s/download" % urllib.parse.quote(rid, safe=""),
            headers={"User-Agent": USER_AGENT,
                     "Accept": "application/octet-stream"})
        resp = self._open(req, self.download_timeout)
        total = None
        try:
            hdrs = getattr(resp, "headers", None)
            raw = hdrs.get("Content-Length") if hdrs is not None else None
            if raw is not None:
                total = int(raw)
                if total < 0:
                    total = None
        except Exception:                      # noqa: BLE001 —— 拿不到总长不是错误
            total = None
        return resp, total

    def fetch_release_bytes(self, release_id):
        """一次性取全部字节（**无进度、不可取消**）。

        需要进度/取消请用 `fetch_release_stream()`。
        """
        resp, _ = self.fetch_release_stream(release_id)
        try:
            return resp.read()
        finally:
            try:
                resp.close()
            except Exception:                  # noqa: BLE001
                pass

    def download_release(self, release_id, dest_path, expect_sha256=None,
                         on_progress=None, cancel=None):
        """**流式**下载 release 到 `dest_path`，边下边报进度、随时可取消。

        返回 `{"path", "sha256", "sizeBytes"}`。

        · `on_progress(done, total)`：每读一块调一次；`total` 可能是 None。
          回调里抛的异常**被吞掉** —— 进度上报不该把下载搞崩。
        · `cancel`：无参可调用对象，返回真值即中止 → 抛 `HubCancelledError`。

        ⚠️ **先写 `.part` 再原子改名**：取消 / 校验不过 / 出任何错都删掉 `.part`，
        绝不把半截或损坏的包留在库里（后续入库流水线会把它当成好东西）。
        """
        dest_path = os.path.abspath(dest_path)
        parent = os.path.dirname(dest_path)
        if parent:
            try:
                os.makedirs(parent, exist_ok=True)
            except OSError as e:
                raise HubError("无法创建目标目录：%s" % e)

        tmp = dest_path + ".part"
        resp = None
        try:
            resp, total = self.fetch_release_stream(release_id)
            if on_progress:
                try:
                    on_progress(0, total)
                except Exception:              # noqa: BLE001
                    pass
            h = hashlib.sha256()
            got = 0
            with open(tmp, "wb") as f:
                while True:
                    # ★ 每块之前查一次取消：分块读才有机会中断（一次性 read 没有）
                    if cancel is not None and cancel():
                        raise HubCancelledError("下载已取消。")
                    chunk = resp.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    f.write(chunk)
                    h.update(chunk)
                    got += len(chunk)
                    if on_progress:
                        try:
                            on_progress(got, total)
                        except Exception:      # noqa: BLE001
                            pass
            digest = h.hexdigest()
            if expect_sha256 and digest.lower() != str(expect_sha256).strip().lower():
                raise HubHashMismatchError(
                    "下载内容校验失败（sha256 不符）：期望 %s，实际 %s。已丢弃，未写入。"
                    % (expect_sha256, digest))
            os.replace(tmp, dest_path)
            return {"path": dest_path, "sha256": digest, "sizeBytes": got}
        except BaseException:
            # 取消 / 哈希不符 / IO 错误 —— 一律不留半截文件
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            raise
        finally:
            try:
                if resp is not None:
                    resp.close()
            except Exception:                  # noqa: BLE001
                pass

    # ------------------------------------------------------------------
    # 输入校验（外部输入进 URL 之前的白名单）
    # ------------------------------------------------------------------
    @staticmethod
    def _check_slug(slug):
        s = str(slug or "").strip()
        if not _SLUG_RE.match(s) or ".." in s:
            raise HubBadRequestError("非法的插件标识（slug）：%r" % slug)
        return s

    @staticmethod
    def _check_release_id(release_id):
        r = str(release_id or "").strip()
        if not _RELEASE_ID_RE.match(r) or ".." in r:
            raise HubBadRequestError("非法的版本标识（releaseId）：%r" % release_id)
        return r

# ==========================================================================
# 纯逻辑：更新判定与「已入库 / 可更新」标注（不联网 —— 联网只在 HubClient 里）
# ==========================================================================
def latest_release(plugin):
    """取条目的 `latestRelease`。结构异常时返回空 dict，**绝不抛**（远端数据不可信）。"""
    r = (plugin or {}).get("latestRelease")
    return r if isinstance(r, dict) else {}


def latest_release_sha(plugin):
    return str(latest_release(plugin).get("sha256") or "")


def build_sha_index(plugins):
    """`{slug: {sha256, version, releaseId, fileName, sizeBytes, updatedAt, ...}}`。

    **更新判定只认 `sha256`**：实测 hub 的 `version` 有 `beta` / `Release` /
    `0.9.36-release`，不是规范 semver，拿它比大小会得出荒唐结论（§1.3 的坑）。
    """
    out = {}
    for p in (plugins or []):
        # ⚠ 远端数据**不可信**：非 dict 的条目要跳过，不能让一个坏元素把整页打崩
        if not isinstance(p, dict):
            continue
        slug = str(p.get("slug") or "").strip()
        if not slug:
            continue
        lr = latest_release(p)
        out[slug] = {
            "slug": slug,
            "sha256": str(lr.get("sha256") or ""),
            "version": str(lr.get("version") or ""),
            "releaseId": lr.get("id"),
            "fileName": lr.get("fileName"),
            "sizeBytes": lr.get("sizeBytes"),
            "updatedAt": p.get("updatedAt"),
            "sourceUrl": p.get("sourceUrl"),
            "name": p.get("name"),
            "loaderVersion": ((p.get("loaderVersion") or {}).get("version")
                              if isinstance(p.get("loaderVersion"), dict) else None),
        }
    return out


def local_hub_index(entries):
    """本地索引里「带 hub 痕迹」的条目 → `{slug: {lib_name, stem, sha256, version}}`。

    ⚠️ **旧索引完全没有 `hub` 字段** —— 这些条目直接跳过（不参与更新判定）。
    但它们照常出现在库里、照常可用：向后兼容是硬要求，不是可选项。
    """
    out = {}
    for e in (entries or []):
        if not isinstance(e, dict):
            continue
        h = e.get("hub")
        if not isinstance(h, dict):
            continue
        slug = str(h.get("slug") or "").strip()
        if not slug:
            continue
        out[slug] = {
            "lib_name": e.get("lib_name"),
            # ★ 同名不同版本（同 lib_name、不同 pkg_dir）时**用它消歧** ——
            #   `set_installed()` 只按 lib_name 找会命中第一条（P3 实测踩到）。
            "pkg_dir": e.get("pkg_dir"),
            "stem": e.get("stem"),
            "sha256": str(h.get("sha256") or ""),
            "version": h.get("version"),
        }
    return out


def diff_updates(entries, remote_by_slug):
    """本地条目 vs 远端 → 「可更新」清单。

    判定：远端 `latestRelease.sha256` != 本地 `hub.sha256` → 有更新。
    两侧任一缺 sha256（旧索引 / 非 hub 来源 / 远端没给哈希）→ **不算更新**：
    无从比较时不打扰用户，比凭版本号猜要诚实。
    """
    local = local_hub_index(entries)
    out = []
    for slug, loc in sorted(local.items()):
        rem = (remote_by_slug or {}).get(slug)
        if not rem:
            continue
        rsha = str(rem.get("sha256") or "")
        lsha = str(loc.get("sha256") or "")
        if not rsha or not lsha or rsha == lsha:
            continue
        out.append({
            "slug": slug,
            "lib_name": loc.get("lib_name"),
            "pkg_dir": loc.get("pkg_dir"),
            "stem": loc.get("stem"),
            "localSha256": lsha,
            "remoteSha256": rsha,
            "localVersion": loc.get("version"),
            "remoteVersion": rem.get("version"),
            "releaseId": rem.get("releaseId"),
            "fileName": rem.get("fileName"),
            "sizeBytes": rem.get("sizeBytes"),
            "updatedAt": rem.get("updatedAt"),
            "sourceUrl": rem.get("sourceUrl"),
            "name": rem.get("name"),
        })
    return out


def annotate_local(items, entries):
    """给 hub 列表项补本地标记：`installed` / `lib_name` / `updateAvailable`。

    只读不写 —— hub 页永远不替用户做决定，只把「库里有没有、要不要更新」摆出来。
    """
    local = local_hub_index(entries)
    out = []
    for it in (items or []):
        d = dict(it) if isinstance(it, dict) else {}
        loc = local.get(str(d.get("slug") or ""))
        rsha = latest_release_sha(d)
        d["installed"] = bool(loc)
        d["lib_name"] = loc.get("lib_name") if loc else None
        d["updateAvailable"] = bool(loc and rsha and loc.get("sha256")
                                   and rsha != loc["sha256"])
        out.append(d)
    return out
