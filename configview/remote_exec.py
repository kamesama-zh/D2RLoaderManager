# -*- coding: utf-8 -*-
"""对齐执行（T7）：staging → 就地落盘 → 失败按记录逆序回滚。

## 这一层要解决的问题

`remote_plan` 只回答「要做什么」。真正动手时有三个绕不开的危险：

1. **包还没下**。要写的文件来自压缩包（`pack-modpack-<v>.zip`，实测 623 MB），
   原位解压会在游戏目录里留下半截文件；写一半崩掉，下次扫描把它们当「已就位」。
2. **写到一半失败**。8,079 个文件里第 3,000 个被占用/磁盘满，前 2,999 个已经改了 ——
   如果没有回滚，玩家面对的是一个「一半旧、一半新」的目录，且无法解释。
3. **删除会带走玩家的东西**。D4 的双轨候选里，「清单外」那组**可能**是玩家自己装的插件；
   直接 `os.remove` 是不可逆的。

## 因此的四条硬约束

| 约束 | 做法 |
|---|---|
| 成品只在完整后出现 | 先从包里解到 `state/staging/<txid>/`，逐字节校验 size + sha256，**全部就绪才开始落盘** |
| 落盘可撤销 | 每个覆盖/删除动作先 `os.replace()` 把原件搬进 `state/quarantine/<txid>/<n>/`，**不删**，报告里记下原路径与 sha256 |
| 失败必还原 | 任何一步抛错 → 按已完成记录**逆序** undo（新写入的删掉、搬走的搬回），还原完再抛 |
| 配置只按键改 | `ensure` 用「按表定位 → 只改那一行」的文本级写入，不改动玩家的其它键与注释 |

## 落盘顺序 = 计划的三段顺序

`baseline` → `delta` → `disabled`，理由见 `remote_plan` 的模块 docstring：
禁用段必须最后，否则「基线补回 `x`」会把「刚改名的禁用态」覆盖回启用态。

## 报告与审计

`state/reports/<txid>.json` 记每个动作的 before/after（路径、大小、sha256）
与最终结论（`ok` / `rolled-back`），`state/txn.log` 追加一行摘要。
这是「玩家问『上次对齐到底改了什么』」时唯一能拿出的东西。

## 边界

- 本层**不下载**（T6 负责）、**不算计划**（T5 负责）、**不做 UI 决策**（D4 的勾选由上层传入）。
- 删除只接受**显式传入的候选路径**，并在执行前重新校验「它仍在候选集合里」——
  前端传一个任意路径过来不能就删掉游戏目录里的东西。
"""
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import zipfile

from . import remote_plan as rp

#: 报告格式版本
REPORT_FORMAT = 1

#: 状态目录下的子目录名
REPORT_SUBDIR = "reports"
STAGING_SUBDIR = "staging"
QUARANTINE_SUBDIR = "quarantine"

#: 事务日志（一行一次执行，追加式）
TXN_LOG_NAME = "txn.log"

#: 打包时塞进 zip 的「包关于自己」的条目 —— 解压时必须跳过（不是游戏文件）
PACK_SELF_ENTRIES = ("pack.json",)

#: 包内条目上限（防御：畸形 zip 声称有 100 万个成员时不要开始解）
MAX_PACK_ENTRIES = 200000

#: 报告里逐条动作的上限。超了只留摘要 —— 报告是给人看的，8,000 条没人读
MAX_REPORTED_ACTIONS = 20000


class ExecError(RuntimeError):
    """执行层错误。中文原因，可直接给玩家看。"""


class PlanStaleError(ExecError):
    """计划与磁盘现状不符（生成计划后有人动过游戏目录）。"""


class GameRunningError(ExecError):
    """游戏进程在跑：dll/exe 被占用，写会写坏文件。"""


class ExecCancelled(ExecError):
    """执行被取消。已完成的动作**未被撤销**（取消 = 停在当前已完成处）。

    与「失败」区分开：失败必须全还原，取消允许停在中间 —— 但报告会写明
    `partial: true`，下一次对齐会把剩下的补齐（三段式天然幂等）。
    """


# --------------------------------------------------------------------------
# 小工具
# --------------------------------------------------------------------------
def _utc_now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _new_txid():
    """事务号：`YYYYmmdd-HHMMSS-<6位随机>`。

    ★ 必须有随机尾巴。只用秒级时间戳时，同一秒内跑两次（玩家连点两下、
    或 E2E 连续调用）会算出**同一个 txid** → 第二份报告覆盖第一份，
    隔离目录也共用 —— 第一次那份「改了什么」的记录就永久丢了。
    这正是「报告」这个功能存在的唯一理由，所以宁可多 6 个字符。
    """
    import binascii
    return "%s-%s" % (time.strftime("%Y%m%d-%H%M%S", time.localtime()),
                      binascii.hexlify(os.urandom(3)).decode("ascii"))


def _sha256_file(path):
    """流式 sha256；读不出返回 None（**不当作「内容不对」**）。"""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            while True:
                b = f.read(1 << 20)
                if not b:
                    break
                h.update(b)
    except OSError:
        return None
    return h.hexdigest()


def _size_of(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return None


def _abs_join(game_dir, rel):
    """把清单里的相对路径落到绝对路径，并**再确认一次**没跑出游戏目录。

    清单在 `remote_plan` 里已经 validate 过，但执行层是「真的要动手」的地方，
    多校验一次的成本是零，收益是「清单被篡改时不会写到 C:\\Windows」。
    """
    rel = rp.rm.validate_rel(rel)
    base = os.path.abspath(game_dir)
    target = os.path.normpath(os.path.join(base, rel.replace("/", os.sep)))
    if target != base and not target.startswith(base + os.sep):
        raise ExecError("路径越界（会写到游戏目录之外）：%s" % rel)
    return target


def _ensure_parent(path):
    parent = os.path.dirname(path)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)


def _is_xdev(e):
    """这个 OSError 是不是「跨卷」？"""
    return getattr(e, "winerror", None) == 17 or e.errno == 18   # EXDEV


def _move(src, dst):
    """把 src 搬到 dst，**跨卷也能用**。返回 True 表示走了复制兜底。

    ## 为什么必须封这一层

    `os.replace` 在 Windows 上跨卷直接失败：

        OSError: [WinError 17] 系统无法将文件移到不同的磁盘驱动器

    而 D3 决策的默认布局是「数据目录在 C:（APPDATA）、游戏目录在 D:/H:」——
    **staging 与游戏目录天然跨卷**。所以主链上最常走的那一步必然撞上它。

    症状不是「慢一点」，而是**整个对齐功能不可用**：`_commit_file` 抛
    `ExecError("写入 X 失败：系统无法将文件移到不同的磁盘驱动器")`。
    2026-12-12 体检用 `tools/_e2e_cross_volume.py` 真机复现。
    在此之前所有测试与演练都跑在「同盘」环境，一次都没暴露 —— 因为本机
    数据目录被指到了 `H:\\gamess\\Diablo3.3\\D2RLoader管理器`，与游戏同盘。

    ## 只兜跨卷

    文件被占用 / 权限不足 / 目标是目录，都不该用复制来"绕过" —— 那会把
    真实错误掩盖成"成功"。所以这里只认 WinError 17 / errno 18，其余原样抛。

    ## 删源失败必须抛

    留着两份会让人以为搬成功了，实际目标目录多出一个影子文件，
    下次对齐又被当成「清单外多余文件」列出来。
    """
    try:
        os.replace(src, dst)
        return False
    except OSError as e:
        if not _is_xdev(e):
            raise
        if os.path.isdir(src):
            shutil.copytree(src, dst, dirs_exist_ok=True)
            shutil.rmtree(src)
        else:
            _ensure_parent(dst)
            shutil.copy2(src, dst)
            os.remove(src)
        return True


# --------------------------------------------------------------------------
# 包索引：从 zip 里只取计划需要的条目
# --------------------------------------------------------------------------
def _norm_member(name):
    """zip 成员名 → 与清单 path 可比的键。"""
    n = (name or "").replace("\\", "/").lstrip("/")
    try:
        return rp.rm.norm_key(n)
    except Exception:                      # noqa: BLE001  畸形成员名当不存在
        return ""


def _is_unsafe_member(name):
    """成员名可疑（`..` / 绝对路径 / 盘符）→ 一律不碰。防 zip-slip。"""
    n = (name or "").replace("\\", "/")
    if n.startswith("/"):
        return True
    if len(n) > 1 and n[1] == ":":
        return True
    return any(p == ".." for p in n.split("/") if p not in ("", "."))


def index_parts(part_paths):
    """把多个分包索引成 `{norm_key: (part_path, member_name, size)}`。

    一个文件只应出现在一个分包里。**重复出现直接报错**而不是「后来者覆盖」：
    重复意味着打包时归属算错（两个包都声明了同一路径），谁覆盖谁都说不清，
    而后果是「按 A 包的字节写，却按 B 包的 hash 校验」→ 每个文件都校验失败。
    """
    index = {}
    dups = []
    for part in part_paths:
        part = os.path.abspath(part)
        if not os.path.isfile(part):
            raise ExecError("分包不存在：%s" % part)
        try:
            with zipfile.ZipFile(part) as zf:
                infos = zf.infolist()
                if len(infos) > MAX_PACK_ENTRIES:
                    raise ExecError(
                        "分包里有 %d 个条目，超过上限 %d，拒绝解压（包可能损坏）：%s"
                        % (len(infos), MAX_PACK_ENTRIES, part))
                for info in infos:
                    if info.is_dir():
                        continue
                    name = info.filename
                    low = name.replace("\\", "/").casefold()
                    if low in [x.casefold() for x in PACK_SELF_ENTRIES]:
                        continue
                    if _is_unsafe_member(name):
                        raise ExecError("分包里有路径穿越条目，拒绝执行：%s" % name)
                    key = _norm_member(name)
                    if not key:
                        continue
                    if key in index:
                        dups.append((name, index[key][1]))
                        continue
                    index[key] = (part, name, info.file_size)
        except zipfile.BadZipFile as e:
            raise ExecError("分包不是有效的 zip：%s（%s）" % (part, e))
    if dups:
        raise ExecError(
            "分包里有 %d 个路径被重复收录（打包归属算错），首例：%s 与 %s"
            % (len(dups), dups[0][0], dups[0][1]))
    return index


# --------------------------------------------------------------------------
# 报告
# --------------------------------------------------------------------------
def report_path(data_dir, txid):
    return os.path.join(os.path.abspath(data_dir), rp.STATE_SUBDIR,
                        REPORT_SUBDIR, "%s.json" % txid)


def log_path(data_dir):
    return os.path.join(os.path.abspath(data_dir), rp.STATE_SUBDIR, TXN_LOG_NAME)


def quarantine_root(data_dir, txid=None):
    base = os.path.join(os.path.abspath(data_dir), rp.STATE_SUBDIR,
                        QUARANTINE_SUBDIR)
    return os.path.join(base, txid) if txid else base


def staging_root(data_dir, txid):
    return os.path.join(os.path.abspath(data_dir), rp.STATE_SUBDIR,
                        STAGING_SUBDIR, txid)


def _write_json_atomic(path, doc):
    path = os.path.abspath(path)
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    text = json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=False) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=".report-", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return path


def load_report(data_dir, txid):
    """读一份执行报告。不存在返回 None（不是错误：可能是别的机器/已被清理）。"""
    path = report_path(data_dir, txid)
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _append_log(data_dir, line):
    path = log_path(data_dir)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write(line.rstrip("\n") + "\n")
    except OSError:
        pass          # 审计日志写不进去不该让对齐失败


# --------------------------------------------------------------------------
# 配置写入（只按键改一行）
# --------------------------------------------------------------------------
def _read_text(path):
    """读文本并保留原始换行风格。返回 `(text, crlf)`；读不出返回 `(None, False)`。"""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return None, False
    crlf = b"\r\n" in raw
    return raw.decode("utf-8", "replace"), crlf


def _write_text_keep_eol(path, text, crlf):
    """按原换行风格写回。**不统一行尾** —— 一次对齐把玩家的 CRLF 全翻成 LF，
    git/编辑器里会显示成整文件改动，且部分 toml 解析器对混合行尾敏感。"""
    data = text.replace("\r\n", "\n")
    if crlf:
        data = data.replace("\n", "\r\n")
    _ensure_parent(path)
    tmp = path + ".d2rl-tmp"
    with open(tmp, "wb") as f:
        f.write(data.encode("utf-8"))
    os.replace(tmp, path)


def _toml_quote(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    s = str(v)
    return '"%s"' % s.replace("\\", "\\\\").replace('"', '\\"')


def _trailing_comment(line):
    """取 toml 一行里**值之后**的注释（含前面的空格，便于直接拼回去）。

    只在「不在字符串里」时才认 `#`：`x = "a#b"  # 注释` 里第一个 `#` 在引号内，
    不是注释。简单状态机足够 —— 三引号多行字符串不会出现在 `key = 值` 这一行。
    """
    in_str = None
    esc = False
    for i, ch in enumerate(line):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\" and in_str == '"':
                esc = True
            elif ch == in_str:
                in_str = None
            continue
        if ch in ("'", '"'):
            in_str = ch
        elif ch == "#":
            return line[i:].rstrip(" \t")
    return ""


def plan_ensure_edit(text, table, key, value):
    """算出「把某个键改成某值」后的文本。纯函数，便于单测。

    三条规则（都不许破坏玩家的文件）：

    1. **只改那一行**：其余行、注释、顺序、缩进原样保留；
    2. **表段内定位**：`[table]` 找不到就在文件末尾追加该段；
    3. 同段内**已存在**的键（含 `key = ...` 的变体写法）改值；不存在就插在该段最后一行非空行后。
    """
    want = _toml_quote(value)
    lines = text.split("\n")
    head = "[%s]" % table if table else None

    start = None
    if head is not None:
        for i, ln in enumerate(lines):
            if ln.strip() == head:
                start = i
                break
    else:
        start = -1                       # 根级：从第 0 行起

    if start is None:
        # 没有这一段 → 末尾追加（先补一个空行，避免与上一段黏在一起）
        while lines and lines[-1].strip() == "":
            lines.pop()
        if head is not None:
            lines.append("")
            lines.append(head)
        lines.append("%s = %s" % (key, want))
        lines.append("")
        return "\n".join(lines)

    # 段的范围：到下一个 `[...]` 或文件尾
    end = len(lines)
    for j in range(start + 1, len(lines)):
        s = lines[j].strip()
        if s.startswith("[") and s.endswith("]"):
            end = j
            break

    key_re = re.compile(r"^\s*%s\s*=" % re.escape(key))
    last_kv = start
    for j in range(start + 1, end):
        s = lines[j]
        if not s.strip() or s.strip().startswith("#"):
            continue
        if key_re.match(s):
            # ★ 保留这一行**行尾的注释**：`default_mod = "X"  # 我用的是改版`
            #   玩家的注释是他自己写的，改值不该顺手删掉。
            comment = _trailing_comment(s)
            glued = "%s = %s" % (key, want)
            lines[j] = glued + comment if not comment or comment.startswith(" ") \
                else glued + "  " + comment
            return "\n".join(lines)
        last_kv = j

    lines.insert(last_kv + 1, "%s = %s" % (key, want))
    return "\n".join(lines)


# --------------------------------------------------------------------------
# 执行器
# --------------------------------------------------------------------------
class Executor(object):
    """一次对齐事务。

    用法：

        ex = Executor(game_dir, plan, pack_paths=[...], data_dir=DATA, on_progress=cb)
        report = ex.run(selected_candidates=[...])

    `run()` 内部顺序：预检 → 解包落 staging（校验）→ 逐动作落盘 → 删候选 → 配置 → 收尾。
    任何一步失败都会先 `_rollback()` 再抛错。
    """

    def __init__(self, game_dir, plan, *, pack_paths=(), data_dir,
                 on_progress=None, txid=None, keep_staging=False,
                 manifest_sha=""):
        self.game_dir = os.path.abspath(game_dir)
        self.plan = plan or {}
        self.pack_paths = [os.path.abspath(p) for p in (pack_paths or [])]
        self.data_dir = os.path.abspath(data_dir)
        self.on_progress = on_progress or (lambda **kw: None)
        self.txid = txid or _new_txid()
        self.keep_staging = keep_staging
        #: 当前磁盘上那份清单的指纹。传了就必须与计划里的一致（防止跨清单版本执行）
        self.manifest_sha = str(manifest_sha or "")

        self.undo = []            # 逆序回放的 undo 记录
        self.actions = []         # 报告里的逐条记录
        self.warnings = []
        self._cancelled = False
        self.staging = staging_root(self.data_dir, self.txid)
        self.quarantine = quarantine_root(self.data_dir, self.txid)

    # ---- 对外：取消 ----
    def cancel(self):
        """置取消标志。真正的停下发生在下一个检查点（动作之间 / 解包成员之间）。"""
        self._cancelled = True

    def _check_cancel(self):
        if self._cancelled:
            raise ExecCancelled("执行已取消（已完成的动作保留；下次对齐会补齐）")

    # ---- 报告 ----
    def _note(self, **kw):
        item = {"at": _utc_now()}
        item.update(kw)
        if len(self.actions) < MAX_REPORTED_ACTIONS:
            self.actions.append(item)
        return item

    def _progress(self, phase, done, total, **extra):
        try:
            self.on_progress(phase=phase, done=done, total=total, **extra)
        except Exception:                  # noqa: BLE001  进度回调不该打断执行
            pass

    # ---- 预检 ----
    def _preflight(self):
        """执行前四条检查。宁可在动手前失败，也不要在写到一半才发现。"""
        if not os.path.isdir(self.game_dir):
            raise ExecError("游戏目录不存在：%s" % self.game_dir)

        manifest_sha = ((self.plan.get("manifest") or {}).get("sha256") or "")
        if not manifest_sha:
            raise ExecError("计划里没有清单指纹，拒绝执行（回滚与保留记忆都要靠它）")

        # ★ 计划与当前清单必须是同一份。
        #   `plan` 是「某个清单版本」的快照；执行时包里装的、磁盘上要比的，
        #   必须还是同一份清单。跨版本执行最坏的形态：新清单要求删 A 写 B，
        #   旧计划却要写 A —— 两边都对不上，报告也解释不清。
        if self.manifest_sha and str(manifest_sha) != str(self.manifest_sha):
            raise PlanStaleError(
                "计划对应的清单（%s…）与当前清单（%s…）不是同一份，"
                "请刷新对齐计划后重试。"
                % (str(manifest_sha)[:12], str(self.manifest_sha)[:12]))

        # ① 磁盘现状与计划一致吗？计划 30 秒内可以复用，但玩家可能在这 30 秒里
        #    手动删/加了文件。只校验「计划说要写的文件」的当前状态，
        #    因为写动作的依据正是它（have 为 null 表示生成计划时不存在）。
        drifted = []
        for seg in (rp.SEG_BASELINE, rp.SEG_DELTA):
            for act in (self.plan.get("segments") or {}).get(seg) or []:
                if act.get("op") != "write":
                    continue
                abs_path = _abs_join(self.game_dir, act["path"])
                have = act.get("have") or None
                now_size = _size_of(abs_path)
                if have is None and now_size is not None:
                    drifted.append((act["path"], "生成计划时不存在，现在有了"))
                elif have is not None and now_size is None:
                    drifted.append((act["path"], "生成计划时存在，现在没了"))
                elif have is not None and now_size != have.get("size"):
                    drifted.append((act["path"], "大小变了（%s → %s）"
                                    % (have.get("size"), now_size)))
        if drifted:
            raise PlanStaleError(
                "计划已过期：有 %d 个文件和生成计划时不一样了（首例：%s —— %s）。"
                "请刷新对齐计划后重试。" % (len(drifted), drifted[0][0], drifted[0][1]))

        # ② 包够不够：计划里每个写动作都必须在某个分包里找得到
        self._want = self._wanted_writes()
        if self._want:
            if not self.pack_paths:
                raise ExecError(
                    "要写 %d 个文件，但没有提供安装包。请先把整合包下载/放到本地"
                    "（或确认它已存在于数据目录）。" % len(self._want))
            self._index = index_parts(self.pack_paths)
            missing = [p for p in self._want if rp.rm.norm_key(p) not in self._index]
            if missing:
                raise ExecError(
                    "安装包里找不到 %d 个需要的文件（首例：%s）。"
                    "包可能不完整，或与当前清单不是同一版本。"
                    % (len(missing), missing[0]))
        else:
            self._index = {}

    def _wanted_writes(self):
        out = []
        for seg in (rp.SEG_BASELINE, rp.SEG_DELTA):
            for act in (self.plan.get("segments") or {}).get(seg) or []:
                if act.get("op") == "write":
                    out.append(act["path"])
        return out

    # ---- 解包到 staging 并校验 ----
    def _extract(self):
        """把计划要写的文件解到 staging，逐个校验 size + sha256。

        先全部校验再落盘：这样「包坏了」在第 0 个文件写进游戏目录之前就发现。
        """
        total = len(self._want)
        if not total:
            return {}
        os.makedirs(self.staging, exist_ok=True)
        by_part = {}
        for path in self._want:
            part, member, _size = self._index[rp.rm.norm_key(path)]
            by_part.setdefault(part, []).append((path, member))

        staged = {}
        done = 0
        for part, items in by_part.items():
            self._progress("extract", done, total, part=os.path.basename(part))
            with zipfile.ZipFile(part) as zf:
                for path, member in items:
                    self._check_cancel()
                    done += 1
                    dest = os.path.join(self.staging, path.replace("/", os.sep))
                    _ensure_parent(dest)
                    try:
                        with zf.open(member) as src, open(dest, "wb") as out:
                            shutil.copyfileobj(src, out, 1 << 20)
                    except (OSError, zipfile.BadZipFile) as e:
                        raise ExecError("解出 %s 失败：%s" % (path, e))
                    staged[rp.rm.norm_key(path)] = dest
                    if done % 200 == 0:
                        self._progress("extract", done, total)

        # 校验：size 一定比，sha256 计划里有就比
        want_by_key = {}
        for seg in (rp.SEG_BASELINE, rp.SEG_DELTA):
            for act in (self.plan.get("segments") or {}).get(seg) or []:
                if act.get("op") == "write":
                    want_by_key[rp.rm.norm_key(act["path"])] = act
        bad = []
        for key, dest in staged.items():
            act = want_by_key[key]
            size = _size_of(dest)
            if size is None or size != act.get("size"):
                bad.append((act["path"], "大小不符（包内 %s，清单 %s）"
                            % (size, act.get("size"))))
                continue
            expect = (act.get("sha256") or "").lower()
            if expect:
                got = _sha256_file(dest)
                if got is None:
                    bad.append((act["path"], "校验时读不出文件（磁盘错误？）"))
                elif got != expect:
                    bad.append((act["path"], "sha256 不符（包内 %s…，清单 %s…）"
                                % (got[:12], expect[:12])))
        if bad:
            raise ExecError(
                "安装包校验失败：%d 个文件内容不对，**没有写入任何文件**。首例：%s —— %s"
                % (len(bad), bad[0][0], bad[0][1]))
        return staged

    # ---- 单个文件落盘（可撤销）----
    def _commit_file(self, rel, src, *, require_absent=False):
        """把 staging 里的 src 落到游戏目录的 rel。返回本动作的 undo 记录。"""
        target = _abs_join(self.game_dir, rel)
        _ensure_parent(target)

        before = None
        if os.path.isfile(target):
            if require_absent:
                # 计划说「这里不该有」，但落盘前又出现了 → 不覆盖，报出来
                raise PlanStaleError("%s 在落盘时又出现了，计划已过期" % rel)
            before = {"path": rel, "size": _size_of(target),
                      "sha256": _sha256_file(target)}
            q = self._quarantine_move(target, rel)
            before["quarantine"] = q
        try:
            _move(src, target)
        except OSError as e:
            # 搬走的原件必须搬回来（否则玩家丢了这个文件还没写新的）
            if before and before.get("quarantine"):
                try:
                    _move(before["quarantine"], target)
                except OSError:
                    pass
            raise ExecError("写入 %s 失败：%s" % (rel, e))
        return {"op": "write", "path": rel, "target": target,
                "before": before,
                "after": {"path": rel, "size": _size_of(target),
                          "sha256": _sha256_file(target)}}

    def _quarantine_move(self, abs_path, rel):
        """把磁盘上的原件搬进隔离目录（**不删**）。返回搬去的绝对路径。

        ★ 目录结构是 `state/quarantine/<txid>/<原相对路径>`，**不带序号**。
        最初的设计是 `<txid>/00001/<路径>`，但那个序号依赖「本次事务里第几次搬移」——
        同一个文件在报告里是 `00002`、换一次执行顺序就变 `00001`，
        玩家拿着报告去隔离区找文件时对不上号。按原路径摆，一眼就能找到，
        也让「两份同名原件」这件事不可能发生（同一路径在一次事务里只会被搬一次）。
        """
        dest = os.path.join(self.quarantine, rel.replace("/", os.sep))
        _ensure_parent(dest)
        if os.path.exists(dest):
            # 同一路径被搬两次（基线写 → 禁用段再动）：先到的才是「更早的原件」，
            # 后到的加后缀保留，绝不能覆盖掉前一份
            n = 2
            while os.path.exists("%s.%d" % (dest, n)):
                n += 1
            dest = "%s.%d" % (dest, n)
        try:
            _move(abs_path, dest)
        except OSError as e:
            raise ExecError("隔离 %s 失败（无法搬移原件）：%s" % (rel, e))
        return dest

    # ---- rollback ----
    def _rollback(self):
        """按**逆序**撤销已完成动作。返回 (撤销成功数, 失败清单)。

        逆序是唯一正确的顺序：同一路径可能被多次改写（基线写 → 禁用段改名），
        正序撤销会把中间态留下来。
        """
        ok, failed = 0, []
        for rec in reversed(self.undo):
            try:
                self._undo_one(rec)
                ok += 1
            except Exception as e:         # noqa: BLE001  单个失败不阻断其余撤销
                failed.append((rec.get("path") or rec.get("op"), str(e)))
        self.undo = []
        return ok, failed

    def _undo_one(self, rec):
        op = rec.get("op")
        if op == "write":
            target = rec["target"]
            before = rec.get("before")
            # 新写入的删掉；原来的搬回来
            if os.path.isfile(target):
                os.remove(target)
            if before and before.get("quarantine"):
                _ensure_parent(target)
                _move(before["quarantine"], target)
            return
        if op == "rename":
            target = rec["target"]
            src = rec["source"]
            if os.path.isfile(target) and not os.path.isfile(src):
                _move(target, src)
            return
        if op == "delete":
            q = rec.get("quarantine")
            target = rec["target"]
            # ★ 2026-12-12（D4 验证）：这里原来只写 `os.path.isfile(q)`，
            #   于是**目录类候选**（日志目录被折叠成一条 kind=dir，实测 121 个
            #   文件 / 75.7 MB）搬走之后永远撤不回来：isfile(目录) 是 False，
            #   分支直接 return，而 _rollback 把它算成「撤销成功」。
            #   玩家丢了日志目录、报告却显示已撤回 —— 比直接报错更糟。
            #   两条修正：①按「存在」判、目录走整棵树搬回；②搬不回来必须抛，
            #   让 _rollback 记进 failed，报告不许说「撤销成功」。
            if not q or not os.path.exists(q):
                raise ExecError("隔离区里找不到 %s 的原件（%s），无法撤回"
                                % (rec.get("path"), q or "未记录路径"))
            _ensure_parent(target)
            try:
                # 文件与目录走同一个 _move：跨卷时都退回「复制 + 删源」。
                # 原来这里是手写的 isdir 分支，且**只有目录那支有兜底**，
                # 文件那支直接 os.replace —— 跨卷撤销单个文件必失败。
                _move(q, target)
            except OSError as e:
                raise ExecError("撤回 %s 失败（原件仍在隔离区 %s）：%s"
                                % (rec.get("path"), q, e))
            return
        if op == "config":
            path = rec["target"]
            if rec.get("before_text") is None:
                try:
                    os.remove(path)
                except OSError:
                    pass
            else:
                _write_text_keep_eol(path, rec["before_text"], rec.get("crlf", False))
            return
        # 未知记录：宁可报出来，也不装作撤掉了
        raise ExecError("未知的 undo 记录：%r" % (op,))

    # ---- 三段 ----
    def _run_writes(self, staged):
        seg_actions = []
        for seg in (rp.SEG_BASELINE, rp.SEG_DELTA):
            for act in (self.plan.get("segments") or {}).get(seg) or []:
                if act.get("op") == "write":
                    seg_actions.append((seg, act))
        total = len(seg_actions)
        for i, (seg, act) in enumerate(seg_actions, 1):
            self._check_cancel()
            src = staged.get(rp.rm.norm_key(act["path"]))
            if not src:
                raise ExecError("内部错误：%s 没有解到 staging" % act["path"])
            rec = self._commit_file(act["path"], src)
            rec["segment"] = seg
            self.undo.append(rec)
            self._note(op="write", path=act["path"], segment=seg,
                       reason=act.get("reason") or "",
                       bytes=(rec["after"] or {}).get("size"),
                       before=rec["before"], after=rec["after"])
            if i % 25 == 0 or i == total:
                self._progress("write", i, total, path=act["path"])
        return total

    def _run_disabled(self):
        n = 0
        for act in (self.plan.get("segments") or {}).get(rp.SEG_DISABLED) or []:
            self._check_cancel()
            op = act.get("op")
            if op == "rename":
                src = _abs_join(self.game_dir, act["target"])   # .dll
                dst = _abs_join(self.game_dir, act["path"])     # 无扩展名
                if not os.path.isfile(src):
                    # 已不是启用态了（别的进程改过）→ 幂等跳过
                    self.warnings.append({"code": "rename-skipped",
                                          "path": act["target"],
                                          "message": "落盘时 .dll 已不在，跳过改名"})
                    continue
                if os.path.isfile(dst):
                    # 两份都在：禁用态已存在，把 .dll 隔离掉（不然插件仍生效）
                    q = self._quarantine_move(src, act["target"])
                    rec = {"op": "delete", "path": act["target"],
                           "target": src, "quarantine": q}
                else:
                    _ensure_parent(dst)
                    try:
                        _move(src, dst)
                    except OSError as e:
                        raise ExecError("改名 %s → %s 失败：%s"
                                        % (act["target"], act["path"], e))
                    rec = {"op": "rename", "path": act["path"],
                           "source": src, "target": dst}
                self.undo.append(rec)
                self._note(op="rename", path=act["path"], segment=rp.SEG_DISABLED,
                           target=act["target"], reason=act.get("reason") or "")
                n += 1
            elif op == "quarantine":
                src = _abs_join(self.game_dir, act["path"])
                if not os.path.isfile(src):
                    continue
                q = self._quarantine_move(src, act["path"])
                rec = {"op": "delete", "path": act["path"], "target": src,
                       "quarantine": q}
                self.undo.append(rec)
                self._note(op="quarantine", path=act["path"],
                           segment=rp.SEG_DISABLED,
                           reason=act.get("reason") or "")
                n += 1
        return n

    def _run_deletes(self, selected, purge=()):
        """删候选（**默认搬到隔离区**，不是 `os.remove`）。

        `purge`：T8 第三选「彻底删除」的路径集合（必须是 `selected` 的子集）。
        对命中的候选，**先隔离、成功后再删隔离区那份** —— 顺序不能反：
        直接 `os.remove(原件)` 一旦中途失败就是不可逆的数据丢失，而
        「先搬走再删拷贝」失败时原件仍在隔离区，报告能如实说「已隔离、未删」。
        """
        allowed = {}
        for c in self.plan.get("deleteCandidates") or []:
            allowed[rp.rm.norm_key(c["path"])] = c
        purge_keys = set()
        for raw in purge or []:
            try:
                purge_keys.add(rp.rm.norm_key(rp.rm.validate_rel(raw)))
            except rp.rm.ManifestPathError:
                continue                     # 非法路径不进 purge，按普通隔离处理
        n, skipped = 0, []
        purged, purge_failed = 0, []
        for raw in selected or []:
            self._check_cancel()
            try:
                key = rp.rm.norm_key(rp.rm.validate_rel(raw))
            except rp.rm.ManifestPathError as e:
                raise ExecError("要删除的路径不合法：%s（%s）" % (raw, e))
            cand = allowed.get(key)
            if cand is None:
                # 前端传来的路径不在当前候选里 → **绝不删**。
                # 这条防线的作用：一个坏掉的请求/被改过的界面，不能删掉游戏目录里任意的文件。
                skipped.append(str(raw))
                continue
            want_purge = key in purge_keys
            target = _abs_join(self.game_dir, cand["path"])
            if cand.get("kind") == "dir":
                if not os.path.isdir(target):
                    skipped.append(cand["path"])
                    continue
                q = os.path.join(self.quarantine, cand["path"].replace("/", os.sep))
                _ensure_parent(q)
                if os.path.exists(q):
                    n2 = 2
                    while os.path.exists("%s.%d" % (q, n2)):
                        n2 += 1
                    q = "%s.%d" % (q, n2)
                try:
                    _move(target, q)
                except OSError as e:
                    raise ExecError("隔离目录 %s 失败：%s" % (cand["path"], e))
                self.undo.append({"op": "delete", "path": cand["path"],
                                  "target": target, "quarantine": q})
                self._note(op="delete", path=cand["path"], kind="dir",
                           group=cand.get("group"), bytes=cand.get("bytes"),
                           files=cand.get("files"), quarantine=q)
                n += 1
                # ★ 隔离成功后才是「彻底删」这一步；失败只影响这一步
                if want_purge:
                    ok, why = self._purge_quarantined(q)
                    if ok:
                        purged += 1
                        self._note(op="purge", path=cand["path"], kind="dir",
                                   quarantine=q)
                    else:
                        purge_failed.append({"path": cand["path"], "error": why})
                continue
            if not os.path.isfile(target):
                skipped.append(cand["path"])
                continue
            q = self._quarantine_move(target, cand["path"])
            self.undo.append({"op": "delete", "path": cand["path"],
                              "target": target, "quarantine": q})
            self._note(op="delete", path=cand["path"], kind="file",
                       group=cand.get("group"), bytes=cand.get("bytes"),
                       quarantine=q)
            n += 1
            if want_purge:
                ok, why = self._purge_quarantined(q)
                if ok:
                    purged += 1
                    self._note(op="purge", path=cand["path"], kind="file",
                               quarantine=q)
                else:
                    purge_failed.append({"path": cand["path"], "error": why})
        if skipped:
            self.warnings.append({
                "code": "delete-skipped",
                "message": "%d 个要删的路径不在当前候选里或已不存在，已跳过（不删未核对的路径）"
                           % len(skipped),
                "paths": skipped[:20],
            })
        if purged:
            # ★ 彻底删掉的那几条**撤不回来了** —— 报告必须说清，别让玩家
            #   以为「点过对齐就一定能回滚」。
            self.warnings.append({
                "code": "purged-not-recoverable",
                "message": "%d 项已按要求**彻底删除**（隔离区里的那份也删了），"
                           "这几项无法通过撤销找回" % purged,
            })
        if purge_failed:
            self.warnings.append({
                "code": "purge-failed",
                "message": "%d 项未能彻底删除（原件仍在隔离区，可以照常找回）：%s"
                           % (len(purge_failed),
                              "；".join("%s（%s）" % (x["path"], x["error"])
                                       for x in purge_failed[:5])),
            })
        self.purged_count = purged
        return n

    def _purge_quarantined(self, q):
        """删掉隔离区里那份（T8 第三选）。返回 `(是否成功, 失败原因)`。

        **只允许删隔离区内的路径**：这是最后一道防线 —— 万一上游传进来的
        不是隔离区路径（bug / 被改过的请求），这里拒绝执行，绝不误删游戏目录。
        """
        try:
            qa = os.path.abspath(q)
            qroot = os.path.abspath(self.quarantine)
            if os.path.commonpath([qa, qroot]) != qroot:
                return False, "路径不在隔离区内，拒绝删除"
            if os.path.isdir(qa):
                shutil.rmtree(qa, ignore_errors=False)
            elif os.path.isfile(qa):
                os.remove(qa)
            else:
                return False, "隔离区里已经没有这份（可能已被清理）"
            return True, ""
        except OSError as e:
            return False, str(e)

    def _run_config(self, staged):
        """按 `ensure` 校准键 + 补齐缺失的 `ifMissing` 文件。"""
        n = 0
        cfg = self.plan.get("config") or {}
        for item in cfg.get("ifMissing") or []:
            if item.get("op") != "write":
                continue
            rel = item["path"]
            src = staged.get(rp.rm.norm_key(rel))
            if not src or not os.path.isfile(src):
                # ★ 2026-12-12 全新机演练挖出的坑：清单把同一个配置同时列进了
                #   `files` 与 `configPolicy.ifMissing`。基线段用 `os.replace`
                #   把解包出来的源文件**搬走**了，这里再去 staging 取就是空的。
                #   判据层（remote_plan._config_section）已把这种条目降级成 keep，
                #   正常走不到这里；但清单可能是别处生成的旧/坏版本，执行器不能崩：
                #   目标已在磁盘上 = 这条已经由基线段落好了，如实记一句就跳过。
                target = _abs_join(self.game_dir, rel)
                if os.path.isfile(target):
                    self.warnings.append({
                        "code": "config-skipped-covered",
                        "path": rel,
                        "message": "该配置与清单 files 同路径，已由基线段落盘，跳过补写",
                    })
                    continue
                raise ExecError("内部错误：缺失的配置 %s 没有解到 staging" % rel)
            rec = self._commit_file(rel, src, require_absent=False)
            rec["segment"] = "config"
            self.undo.append(rec)
            self._note(op="write", path=rel, segment="config",
                       reason="配置缺失，写入默认值", before=rec["before"],
                       after=rec["after"])
            n += 1
        for item in cfg.get("ensure") or []:
            if item.get("op") != "set":
                continue
            self._check_cancel()
            rel = item["path"]
            target = _abs_join(self.game_dir, rel)
            text, crlf = _read_text(target)
            created = text is None
            if created:
                text = ""
            new_text = plan_ensure_edit(text, item.get("table") or "",
                                        item.get("key") or "", item.get("value"))
            if new_text == text and not created:
                continue
            self.undo.append({"op": "config", "path": rel, "target": target,
                              "before_text": text if not created else None,
                              "crlf": crlf})
            try:
                _write_text_keep_eol(target, new_text, crlf)
            except OSError as e:
                raise ExecError("校准配置 %s 失败：%s" % (rel, e))
            self._note(op="config", path=rel, key=item.get("key"),
                       table=item.get("table"), before=item.get("current"),
                       after=item.get("value"),
                       reason=item.get("reason") or "")
            n += 1
        return n

    # ---- 主流程 ----
    def run(self, selected_candidates=(), purge=()):
        started = time.time()
        report = {
            "reportFormatVersion": REPORT_FORMAT,
            "txid": self.txid,
            "at": _utc_now(),
            "gameDir": self.game_dir,
            "manifest": self.plan.get("manifest") or {},
            "planGeneratedUtc": self.plan.get("generatedUtc") or "",
            # ★ T14：强制恢复在报告里必须能一眼认出来（它写的东西比普通
            #   对齐多得多 —— 运行时产物、玩家配置都回清单值）。恢复的报告
            #   还带逐条清单：resetRuntime / resetConfigs（plan 层生成）。
            "mode": self.plan.get("mode") or "",
            "isRestore": bool(self.plan.get("isRestore")),
            "resetRuntime": self.plan.get("resetRuntime") or [],
            "resetConfigs": self.plan.get("resetConfigs") or [],
            "result": "running",
            "counts": {"write": 0, "rename": 0, "quarantine": 0,
                       "delete": 0, "config": 0,
                       "bytesWritten": 0, "bytesDeleted": 0},
            "actions": self.actions,
            "warnings": self.warnings,
            "staging": self.staging,
            "quarantine": self.quarantine,
        }
        staged = {}
        try:
            self._preflight()
            self._progress("preflight", 1, 1)
            staged = self._extract()
            report["counts"]["write"] = self._run_writes(staged)
            n_dis = self._run_disabled()
            report["counts"]["rename"] = n_dis
            # 禁用段的两形态（改名 / 隔离）合计成同一栏：报告里逐条 `op` 已能区分，
            # 汇总层不必再拆一列出来让人对不上账
            report["counts"]["quarantine"] = n_dis
            report["counts"]["delete"] = self._run_deletes(
                selected_candidates, purge=purge)
            report["counts"]["purged"] = getattr(
                self, "purged_count", 0)
            report["counts"]["config"] = self._run_config(staged)
            for a in self.actions:
                if a.get("op") == "write":
                    report["counts"]["bytesWritten"] += (a.get("bytes") or 0)
                if a.get("op") == "delete":
                    report["counts"]["bytesDeleted"] += (a.get("bytes") or 0)
            report["result"] = "ok"
        except ExecCancelled as e:
            # 取消：**不还原**，停在已完成处（三段式幂等，下次补齐）
            report["result"] = "partial"
            report["error"] = str(e)
            raise
        except BaseException as e:
            undone, failed = self._rollback()
            report["result"] = "rolled-back"
            report["error"] = str(e)
            report["rollback"] = {"undone": undone, "failed": failed}
            if failed:
                report["error"] += ("；回滚时还有 %d 个动作没能还原（首例：%s —— %s），"
                                    "原文件都在隔离区 %s"
                                    % (len(failed), failed[0][0], failed[0][1],
                                       self.quarantine))
            raise
        finally:
            report["elapsedSec"] = round(time.time() - started, 2)
            if not self.keep_staging:
                shutil.rmtree(self.staging, ignore_errors=True)
            try:
                _write_json_atomic(report_path(self.data_dir, self.txid), report)
            except OSError:
                pass
            _append_log(self.data_dir, "%s txid=%s result=%s write=%d del=%d elapsed=%.1fs%s"
                        % (_utc_now(), self.txid, report["result"],
                           report["counts"]["write"], report["counts"]["delete"],
                           report["elapsedSec"],
                           (" err=" + str(report.get("error") or "")[:160])
                           if report.get("error") else ""))
        return report


# --------------------------------------------------------------------------
# 便捷入口（供 CLI 与 API 共用）
# --------------------------------------------------------------------------
def execute(game_dir, plan, *, pack_paths, data_dir, selected_candidates=(),
            on_progress=None, txid=None, manifest_sha=""):
    """跑一次对齐并返回报告。失败时抛出（报告已落盘，可查 `state/reports/`）。"""
    return Executor(game_dir, plan, pack_paths=pack_paths, data_dir=data_dir,
                    on_progress=on_progress, txid=txid,
                    manifest_sha=manifest_sha).run(selected_candidates)


def find_pack_parts(manifest_path=""):
    """找本地安装包：返回 `(parts, pack_doc, why)`。

    三条来源，谁先找到用谁（`why` 说明找到的是哪一种）：

    1. 清单同目录的 `pack.json` + 它列出的分包 —— **发布方视角**，
       与我们发出去的 release 完全一致；
    2. 数据目录下的 `release/`：下载器（T6）把包落在这里；
    3. 数据目录下的 `packs/`：玩家手动放包的地方（手动路径）。

    找不到时返回 `([], None, 原因)` —— 调用方据此给「先把包放进来」的提示，
    而不是抛错（没有包也可能「什么都不用写」，那种情况不需要包）。
    """
    cands = []
    if manifest_path:
        mdir = os.path.dirname(os.path.abspath(manifest_path))
        cands.append(os.path.join(mdir, "pack.json"))
    cands.append(os.path.join(app_data_dir(), "release", "pack.json"))
    cands.append(os.path.join(app_data_dir(), "packs", "pack.json"))

    for pack_json in cands:
        if not os.path.isfile(pack_json):
            continue
        try:
            with open(pack_json, "r", encoding="utf-8") as f:
                doc = json.load(f)
        except (OSError, ValueError) as e:
            raise ExecError("安装包清单读不出来：%s（%s）" % (pack_json, e))
        if not isinstance(doc, dict) or not isinstance(doc.get("parts"), list):
            raise ExecError("安装包清单格式不对（缺少 parts 数组）：%s" % pack_json)
        base = os.path.dirname(pack_json)
        parts = []
        for item in doc["parts"]:
            name = str((item or {}).get("file") or "")
            if not name:
                raise ExecError("安装包清单里有分包缺 file：%s" % pack_json)
            full = os.path.join(base, name.replace("/", os.sep))
            if os.path.isfile(full):
                parts.append(full)
        if parts and len(parts) == len(doc["parts"]):
            return parts, doc, "found"
    return [], None, "没找到本地安装包（找过：%s）。请先把整合包下载或放到这些位置" \
                     % "；".join(cands)


def app_data_dir():
    """数据目录（延迟导入，避免本模块被测试单独 import 时拉进太多东西）。"""
    from . import paths as _p
    return os.path.abspath(_p.data_dir())


def list_reports(data_dir, limit=20):
    """最近的执行报告（新的在前）。给界面「上次对齐改了什么」用。"""
    base = os.path.join(os.path.abspath(data_dir), rp.STATE_SUBDIR, REPORT_SUBDIR)
    if not os.path.isdir(base):
        return []
    out = []
    for name in sorted(os.listdir(base), reverse=True):
        if not name.endswith(".json"):
            continue
        doc = load_report(data_dir, name[:-5])
        if not doc:
            continue
        out.append({
            "txid": doc.get("txid") or name[:-5],
            "at": doc.get("at") or "",
            "result": doc.get("result") or "",
            "counts": doc.get("counts") or {},
            "error": doc.get("error") or "",
            "elapsedSec": doc.get("elapsedSec"),
        })
    # 按时间**倒序**再排一次：文件名里带随机尾巴，字典序的先后与时间先后
    # 在同一秒内不再等价（同一秒的两次执行谁在前由随机串决定）
    out.sort(key=lambda x: (x["at"], x["txid"]), reverse=True)
    return out[:limit]
