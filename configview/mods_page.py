# -*- coding: utf-8 -*-
"""模组页（2026-10-25）：**数据覆盖型 mod** 的管理 + 「合并部署」。

## 为什么要有这一层（与插件线的分工）

- **插件线**（`plugin_library`）管 D2RLoader 插件：DLL / patch / toml —— 改游戏**运行时行为**，
  装进**当前作用范围**的 `d2rloader/` 下。
- **模组线**（本模块）管**数据 mod**：`data/` 或 `<名字>.mpq/data/` 里的 txt/json/贴图 ——
  改游戏**内容**。

关键约束（实测我们自己的启动链路）：D2RLoader 一次只加载**一个** mod（`-mod <名字>`，
启动页那个模组下拉是单选框）。所以「多个 mod 同时生效」必须靠**先合并成一个产物 mod**，
再由现有启动链路用 `-mod <产物名>` 加载它 —— 这就是 D2RMM 的模型，也是本模块存在的理由。

## 产物形态

```
<游戏目录>/Mods/<产物名>/
├── <产物名>.mpq/data/…    ← 各源 mod 的 data 树按**顺序叠加**（越靠后覆盖越强）
└── d2rloader/…            ← 各源 mod 自带的 d2rloader 树（config / patches / plugins）
```

**不写 MPQ 二进制**：D2R 原生支持"目录形式的 mpq"（`xxx.mpq/data/...` 就是普通文件夹），
所以这里只做文件叠加，不碰 MPQ 编码 —— 这也是唯一不会把用户的包写坏的做法。

## 状态与源文件分离

`<数据目录>/mods-page.json` 存：顺序 / 启用 / 分节 / 各 mod 参数 / 产物名。
**参数与状态都不写进 mod 源目录** —— 升级 mod（覆盖文件）不会丢用户的调参与启用状态。

## 部署可回滚

每次部署前把**将被覆盖/删除**的文件复制到 `<数据目录>/backups/mods-deploy/<时间戳>/`，
并写一份清单（`mods-deploy.json`：每个文件来自哪个 mod、哪些是本次新建的）。
`restore()` 据此把上一次部署撤掉。
"""
import json
import os
import shutil
import time

SRC_DIRNAME = "mods-src"
STATE_NAME = "mods-page.json"
DEPLOY_NAME = "mods-deploy.json"
BACKUP_SUBDIR = os.path.join("backups", "mods-deploy")
DEFAULT_OUTPUT = "管理器合并mod"

# 产物里的两个根
ROOT_MPQ = "mpq"            # <产物>.mpq/data/…
ROOT_D2RL = "d2rloader"     # d2rloader/{config,patches,plugins}
D2RL_SUBS = ("config", "patches", "plugins")   # logs 不合并（各 mod 自己的运行日志）


# ---------------------------------------------------------------------------
# 路径与状态
# ---------------------------------------------------------------------------
def src_root(data_dir):
    return os.path.join(data_dir, SRC_DIRNAME)


def ensure_src(data_dir):
    p = src_root(data_dir)
    os.makedirs(p, exist_ok=True)
    return p


def state_path(data_dir):
    return os.path.join(data_dir, STATE_NAME)


def load_state(data_dir):
    """读页面状态。**任何损坏都退回默认值**，不让一个坏 json 把整页干掉。"""
    st = {}
    p = state_path(data_dir)
    if os.path.isfile(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                st = json.load(f) or {}
        except (OSError, ValueError):
            st = {}
    if not isinstance(st, dict):
        st = {}
    st.setdefault("order", [])
    st.setdefault("enabled", {})
    st.setdefault("sections", [])      # [{"id","title","before"}]（before = 插在哪个 mod 之前）
    st.setdefault("config", {})        # {mod 名: 源目录里的参数值}（C 阶段用）
    st.setdefault("output", DEFAULT_OUTPUT)
    st.setdefault("collapse", {})      # {section id: bool}
    return st


def save_state(data_dir, st):
    p = state_path(data_dir)
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)
    return True


# ---------------------------------------------------------------------------
# 扫描源 mod
# ---------------------------------------------------------------------------
def _dir_usage(path):
    n = 0
    size = 0
    for base, _d, files in os.walk(path):
        for fn in files:
            n += 1
            try:
                size += os.path.getsize(os.path.join(base, fn))
            except OSError:
                pass
    return n, size


def _find_data_root(mod_dir):
    """源 mod 的 data 树在哪。返回 (data_root 或 None, 形态说明)。

    两种合法布局（与 D2RMM 一致）：
      `<mod>/data/…`               ← 松散
      `<mod>/<任意名字>.mpq/data/…` ← 目录形式的 mpq
    """
    cand = os.path.join(mod_dir, "data")
    if os.path.isdir(cand):
        return cand, "data"
    try:
        names = sorted(os.listdir(mod_dir))
    except OSError:
        names = []
    for fn in names:
        d = os.path.join(mod_dir, fn)
        if fn.lower().endswith(".mpq") and os.path.isdir(d):
            sub = os.path.join(d, "data")
            if os.path.isdir(sub):
                return sub, fn
    return None, ""


def scan_mods(data_dir):
    """扫 `<数据目录>/mods-src/` 下的每个子文件夹 = 一个 mod。"""
    root = src_root(data_dir)
    out = []
    if not os.path.isdir(root):
        return out
    for name in sorted(os.listdir(root), key=lambda s: s.lower()):
        d = os.path.join(root, name)
        if not os.path.isdir(d):
            continue
        data_root, shape = _find_data_root(d)
        has_d2rl = os.path.isdir(os.path.join(d, "d2rloader"))
        mod_json = os.path.join(d, "mod.json")
        try:
            packed = [fn for fn in os.listdir(d)
                      if fn.lower().endswith(".mpq")
                      and os.path.isfile(os.path.join(d, fn))]
        except OSError:
            packed = []
        n, size = _dir_usage(d)
        kinds = []
        if data_root:
            kinds.append("data")
        if has_d2rl:
            kinds.append("d2rloader")
        if packed:
            kinds.append("packed")
        if os.path.isfile(mod_json):
            kinds.append("d2rmm")
        out.append({
            "name": name,
            "path": d,
            "kinds": kinds,
            "shape": shape,                  # "data" 或 "<x>.mpq"
            "data_root": data_root or "",
            "has_d2rloader": has_d2rl,
            "has_mod_json": os.path.isfile(mod_json),
            "packed": packed,                # 打包的 .mpq（v1 不解包，如实报告）
            "file_count": n,
            "size": size,
            # 版本：D2RMM 的 mod.json 里有，读不到就空（界面显示「未标注」）
            "version": _mod_json_field(mod_json, "version"),
            "author": _mod_json_field(mod_json, "author"),
        })
    return out


def _mod_json_field(path, field):
    if not os.path.isfile(path):
        return ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        return str(d.get(field) or "")
    except (OSError, ValueError):
        return ""


# ---------------------------------------------------------------------------
# 合并计划（部署的**纯计算**部分，可单测、也用于「预览」）
# ---------------------------------------------------------------------------
def _iter_tree(root):
    for base, _dirs, files in os.walk(root):
        for fn in files:
            full = os.path.join(base, fn)
            yield os.path.relpath(full, root).replace("\\", "/"), full


def order_of(state, mods):
    """有效顺序：状态里的顺序 → 补上新出现的（放最后）→ 去掉已不存在的。"""
    names = [m["name"] for m in mods]
    order = [n for n in (state.get("order") or []) if n in names]
    order += [n for n in names if n not in order]
    return order


def stale_keys(state, mods):
    """状态里指向**已不存在**的源的键（T16-a）。

    真实数据（2026-12-12）：`mods-page.json` 的 `enabled` 有 9 项，
    **没有一个**还在 `mods-src` 里 —— 旧包整套换成了新的 11 个，名字全不同。
    这类残留记录本身不致命（`order_of` 会把它们过滤掉，部署不会崩），但：

    1. 界面上会一直显示一堆「目录不存在」的噪音，玩家以为坏了；
    2. 其中若有一条恰好叫**主 mod 名**（如 `Eastern_Sun_Resurrected`），
       一旦该名字真的出现在 `mods-src`，链路 B 会把它当源包叠进产物 ——
       产物里会多一份主 mod 的完整数据（几千文件、几 GB）；
    3. 玩家勾了也部署不出东西，只能靠手动改 json 清掉。

    返回 `{"enabled": [...], "order": [...]}`（各自里的事已不存在的名字）。
    """
    names = {m["name"] for m in mods}
    return {
        "enabled": sorted(n for n in (state.get("enabled") or {})
                          if n not in names),
        "order": [n for n in (state.get("order") or []) if n not in names],
    }


def prune_stale(state, mods):
    """把 `stale_keys` 指出的残留记录清掉（只改状态，不碰磁盘）。返回清掉的条数。"""
    sk = stale_keys(state, mods)
    n = 0
    for name in sk["enabled"]:
        (state.get("enabled") or {}).pop(name, None)
        n += 1
    if sk["order"]:
        state["order"] = [x for x in (state.get("order") or [])
                          if x not in sk["order"]]
        n += len(sk["order"])
    # sections / collapse 里也可能留着同名 key（界面分节），一并清
    for key in ("collapse",):
        d = state.get(key)
        if isinstance(d, dict):
            for name in sk["enabled"]:
                d.pop(name, None)
    return n


def build_plan(data_dir, state=None):
    """算出「这次部署会写哪些文件、谁覆盖谁」。**不碰磁盘**。

    返回 `{files:[{root,rel,mod,src}], conflicts:[{root,rel,winner,losers}], skipped:[…], order:[…]}`。
    """
    st = state if state is not None else load_state(data_dir)
    mods = scan_mods(data_dir)
    by_name = {m["name"]: m for m in mods}
    order = order_of(st, mods)
    enabled = st.get("enabled") or {}

    # ★ T16-a：主 mod 名出现在源包集合里 → **硬拒**，不参与合并。
    #   真实风险：产物里会多一份主 mod 的完整数据（7000+ 文件、几 GB），
    #   而且两边的同名文件会互相覆盖，玩家完全看不出发生了什么。
    #
    #   `main` 优先取本页状态的（老版本会写），否则从 `modwall.json` 借 ——
    #   实测 `mods-page.json` 里**没有** `main` 字段，而真正的主 mod 在
    #   `modwall.json` 里。不借的话这条防护永远不会触发。
    main_name = (st.get("main") or "").strip()
    if not main_name:
        try:
            mw_path = os.path.join(data_dir, "modwall.json")
            if os.path.isfile(mw_path):
                with open(mw_path, "r", encoding="utf-8") as f:
                    main_name = str((json.load(f) or {}).get("main") or "").strip()
        except (OSError, ValueError):
            main_name = ""
    main_blocked = bool(main_name and main_name in by_name)

    winners = {}
    chain = {}
    skipped = []
    for name in order:
        if not enabled.get(name):
            continue
        # ★ T16-a：主 mod 自己不许当源包（见上面 main_blocked 的说明）
        if main_blocked and name == main_name:
            skipped.append({"mod": name,
                            "why": "这是**主 mod 自己**，不能当源包合并 —— "
                                   "否则产物里会多一份主 mod 的完整数据"})
            continue
        m = by_name[name]
        if m["packed"] and not m["data_root"]:
            # 只有一个打包好的 .mpq 文件：解包要 MPQ 写入能力，v1 明确不做
            skipped.append({"mod": name,
                            "why": "包内是打包的 .mpq 文件（不是目录），"
                                   "当前版本不解包；请解压成 data/ 目录形式"})
            continue
        if m["data_root"]:
            for rel, full in _iter_tree(m["data_root"]):
                k = (ROOT_MPQ, rel)
                chain.setdefault(k, []).append(name)
                winners[k] = {"root": ROOT_MPQ, "rel": rel, "mod": name, "src": full}
        if m["has_d2rloader"]:
            for sub in D2RL_SUBS:
                d = os.path.join(m["path"], "d2rloader", sub)
                if not os.path.isdir(d):
                    continue
                for rel, full in _iter_tree(d):
                    k = (ROOT_D2RL, "%s/%s" % (sub, rel))
                    chain.setdefault(k, []).append(name)
                    winners[k] = {"root": ROOT_D2RL, "rel": "%s/%s" % (sub, rel),
                                  "mod": name, "src": full}
        if not m["kinds"]:
            skipped.append({"mod": name,
                            "why": "目录里既没有 data/，也没有 d2rloader/"})

    conflicts = []
    for k, who in chain.items():
        if len(who) > 1:
            conflicts.append({
                "root": k[0], "rel": k[1],
                "winner": who[-1],          # 越靠后越晚写 → 覆盖前面的
                "losers": who[:-1],
                # 数据类（txt/json）覆盖会丢别的 mod 的改动 → 界面标红
                "mergable": not _looks_resource(k[1]),
            })
    return {"files": list(winners.values()), "conflicts": conflicts,
            "skipped": skipped, "order": order, "enabled": enabled}


def _looks_resource(rel):
    """是不是"不可合并的资源"（贴图/音频/视频）。

    判据只用于**提示分级**（资源覆盖是正常的：D2RMM 里 `copyFile` 就是干这个的），
    绝不会因此拒绝部署。
    """
    low = rel.lower()
    return low.endswith((".dc6", ".dcc", ".cof", ".wav", ".mp3", ".webm", ".bik",
                         ".png", ".jpg", ".jpeg", ".tga", ".pal", ".pl2"))


# ---------------------------------------------------------------------------
# 部署 / 还原
# ---------------------------------------------------------------------------
def out_dir(game_dir, output):
    return os.path.join(game_dir, "Mods", output)


def _dest_of(game_dir, output, root, rel):
    """产物的落点。

    - `ROOT_MPQ`：`<产物>/<产物>.mpq/data/<rel>` —— `rel` 是相对**源 data 根**的，
      所以这里必须补回 `data/` 这一层（第一次实现漏了，产物落到了 `<产物>.mpq/global/…`）。
    - `ROOT_D2RL`：`<产物>/d2rloader/<rel>`（rel 已带 config|patches|plugins 前缀）。
    """
    base = out_dir(game_dir, output)
    if root == ROOT_MPQ:
        base = os.path.join(base, output + ".mpq", "data")
    else:
        base = os.path.join(base, "d2rloader")
    return os.path.join(base, *rel.split("/"))


def _manifest_path(data_dir):
    return os.path.join(data_dir, DEPLOY_NAME)


def read_manifest(data_dir):
    p = _manifest_path(data_dir)
    if not os.path.isfile(p):
        return {}
    try:
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def deploy(data_dir, game_dir, dry_run=False):
    """按「启用 + 顺序」把源 mod 叠加进 `<游戏>/Mods/<产物名>/`。

    - `dry_run=True` 只算不写（页面上的「预览」）。
    - 覆盖前把旧文件备份到 `backups/mods-deploy/<时间戳>/`；
    - 上次部署写过、这次不再需要的文件 → 移进备份并删除（**只动自己写过的**，
      清单外的东西一律不碰）。
    """
    st = load_state(data_dir)
    output = (st.get("output") or DEFAULT_OUTPUT).strip() or DEFAULT_OUTPUT
    plan = build_plan(data_dir, st)
    if not game_dir:
        return {"ok": False, "error": "尚未配置游戏目录"}
    if not plan["files"]:
        return {"ok": False, "error": "没有可部署的 mod（先在左侧勾选一个）",
                "conflicts": plan["conflicts"], "skipped": plan["skipped"]}

    prev = read_manifest(data_dir)
    prev_files = {(x.get("root"), x.get("rel")) for x in (prev.get("files") or [])
                  if isinstance(x, dict)}
    new_files = {(f["root"], f["rel"]) for f in plan["files"]}
    stale = sorted(prev_files - new_files)

    if dry_run:
        will_write = 0
        for f in plan["files"]:
            if not _same_file(f["src"], _dest_of(game_dir, output, f["root"], f["rel"])):
                will_write += 1
        return {"ok": True, "dry_run": True, "output": output,
                "target": out_dir(game_dir, output),
                "total": len(plan["files"]), "will_write": will_write,
                "will_remove": len(stale),
                "conflicts": plan["conflicts"], "skipped": plan["skipped"],
                "order": plan["order"]}

    ts = time.strftime("%Y%m%d-%H%M%S")
    bdir = _unique_backup_dir(data_dir, ts)
    written = 0
    backed = 0
    removed = 0
    errors = []
    removed_items = []

    def _backup(dest, root, rel):
        nonlocal backed
        if not os.path.isfile(dest):
            return
        d = os.path.join(bdir, root, *rel.split("/"))
        os.makedirs(os.path.dirname(d), exist_ok=True)
        shutil.copy2(dest, d)
        backed += 1

    try:
        for f in plan["files"]:
            dest = _dest_of(game_dir, output, f["root"], f["rel"])
            if _same_file(f["src"], dest):
                continue
            try:
                _backup(dest, f["root"], f["rel"])
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                shutil.copy2(f["src"], dest)
                written += 1
            except OSError as ex:
                errors.append("%s：%s" % (f["rel"], ex))
        # 上次写过、这次不再需要的 → 备份后删掉（清单外的文件一律不碰）
        for root, rel in stale:
            dest = _dest_of(game_dir, output, root, rel)
            if not os.path.isfile(dest):
                continue
            try:
                _backup(dest, root, rel)
                os.remove(dest)
                removed += 1
                # 记下来：还原时要把它搬回来（原来只备份不记，备份等于白留）
                removed_items.append({"root": root, "rel": rel})
            except OSError as ex:
                errors.append("清理 %s：%s" % (rel, ex))
    except OSError as ex:
        return {"ok": False, "error": "写产物失败：%s" % ex, "errors": errors}

    manifest = {
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "output": output,
        "target": out_dir(game_dir, output),
        "backup": bdir if backed else "",
        "mods": [m for m in plan["order"] if (st.get("enabled") or {}).get(m)],
        "files": [{"root": f["root"], "rel": f["rel"], "mod": f["mod"]}
                  for f in plan["files"]],
        # 本次清理掉（已备份）的文件 —— 还原时也要搬回来
        "removed": removed_items,
        # 本次新建的文件（还原时要删掉它们）
        "created": [x["rel"] for x in (plan["files"]) if x["root"] == ROOT_MPQ
                    and (ROOT_MPQ, x["rel"]) not in prev_files],
    }
    # ★★ 2026-10-25（写完才发现）：`scopes.discover()` 只把
    #   `<游戏>/Mods/<名字>/d2rloader` 存在的目录当成一个作用范围 ——
    #   产物如果只有 `<名字>.mpq/data`（源 mod 都没有 d2rloader 树），
    #   部署会"成功但启动页的模组下拉里选不到它"。所以这里**总是**建一个
    #   空的 `d2rloader/`（D2RLoader 侧无副作用，我们这边才认得出）。
    try:
        os.makedirs(os.path.join(out_dir(game_dir, output), "d2rloader"),
                    exist_ok=True)
    except OSError as ex:
        errors.append("建 d2rloader 目录失败：%s" % ex)
    try:
        with open(_manifest_path(data_dir), "w", encoding="utf-8") as fp:
            json.dump(manifest, fp, ensure_ascii=False, indent=1)
    except OSError as ex:
        errors.append("清单写不进去：%s" % ex)

    return {"ok": True, "output": output, "target": manifest["target"],
            "written": written, "removed": removed, "backed_up": backed,
            "total": len(plan["files"]), "errors": errors,
            "conflicts": plan["conflicts"], "skipped": plan["skipped"],
            "at": manifest["at"], "backup": manifest["backup"]}


def _unique_backup_dir(data_dir, ts):
    """`backups/mods-deploy/<时间戳>`，**同一秒内多次部署也不共用**。

    原来直接用秒级时间戳当目录名：同一秒内连点两次部署（或"部署→改一下→再部署"
    很快）会落到同一个目录，两份报告指向同一处，还原时还会把**更早那次**的备份
    当成这次的搬回去。实测在单测里表现为"还原偶发拿到旧内容"。
    """
    base = os.path.join(data_dir, BACKUP_SUBDIR)
    d = os.path.join(base, ts)
    n = 2
    while os.path.exists(d):
        d = os.path.join(base, "%s-%d" % (ts, n))
        n += 1
    return d


def restore_last(data_dir, game_dir):
    """撤掉上一次部署：把备份的文件搬回去，删掉那次新建的文件。

    ★ 2026-11-21（单测抓到）：原来只遍历 `files`（这次**写**过的），
      备份里"这次**删掉**的文件"永远没人搬回来 —— 备份白留，玩家点「还原」
      会得到残缺结果。现在 `files ∪ removed` 一起还原。
    """
    man = read_manifest(data_dir)
    if not man:
        return {"ok": False, "error": "没有可还原的部署记录"}
    output = man.get("output") or DEFAULT_OUTPUT
    bdir = man.get("backup") or ""
    restored = 0
    deleted = 0
    errors = []
    items = [x for x in (man.get("files") or []) if isinstance(x, dict)]
    seen = {(x.get("root"), x.get("rel")) for x in items}
    for x in (man.get("removed") or []):
        if not isinstance(x, dict):
            continue
        k = (x.get("root"), x.get("rel"))
        if k in seen:
            continue
        seen.add(k)
        items.append(x)
    for f in items:
        root, rel = f.get("root"), f.get("rel")
        if not root or not rel:
            continue
        dest = _dest_of(game_dir, output, root, rel)
        src = os.path.join(bdir, root, *rel.split("/")) if bdir else ""
        try:
            if src and os.path.isfile(src):
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                shutil.copy2(src, dest)
                restored += 1
            elif rel in (man.get("created") or []) and os.path.isfile(dest):
                os.remove(dest)         # 那次新建的，备份里没有 → 删掉
                deleted += 1
        except OSError as ex:
            errors.append("%s：%s" % (rel, ex))
    # 还原后把清单作废，避免重复还原
    try:
        os.remove(_manifest_path(data_dir))
    except OSError:
        pass
    return {"ok": True, "restored": restored, "deleted": deleted,
            "errors": errors, "output": output}


def _same_file(a, b):
    """判"内容没变"。

    ★ 2026-10-25（单测抓到的真 bug）：第一版用「大小相同 + mtime 差 < 2s」，
    于是两个**等长且同一秒写入**的不同文件被判成没变 —— 部署**静默不更新**
    （实测：换顺序后产物内容停在旧的那个 mod 上）。
    现在：大小不同 → 立刻不同；大小相同 → 逐字节比（等长的歧义情况才付出 I/O）。
    """
    try:
        sa, sb = os.stat(a), os.stat(b)
    except OSError:
        return False
    if sa.st_size != sb.st_size:
        return False
    try:
        with open(a, "rb") as fa, open(b, "rb") as fb:
            while True:
                ca = fa.read(262144)
                cb = fb.read(262144)
                if ca != cb:
                    return False
                if not ca:
                    return True
    except OSError:
        return False


# ---------------------------------------------------------------------------
# 拖拽导入（2026-10-25）
# ---------------------------------------------------------------------------
#: 我们能解的压缩包。`.rar` 靠**外部** 7-Zip / WinRAR（纯 Python 没有可靠实现）。
ARCHIVE_EXT = (".zip", ".7z", ".rar")
#: 「看起来是压缩包」的扩展名（含我们不支持的）—— 这种单文件要**明确说解不开**，
#: 而不是当散文件塞进一个叫「导入的模组」的目录里（那会让人以为导成功了）。
ARCHIVE_LIKE = (".zip", ".7z", ".rar", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".cab")
#: 顶层就叫这些名字时，说明用户拖的是「mod 的**内容**」而不是「mod 文件夹」
_CONTENT_TOP = ("data", "d2rloader", "mod.json", "mod.js", "mod.ts")


def _unique_dir(root, name):
    """在 `root` 下要一个不冲突的目录名（同名已存在就加 ` (2)`）。

    **绝不覆盖**已有的源 mod —— 用户可能是拖了个新版本，覆盖会把旧的吃掉
    （我们又没有"源 mod 备份"这一层）。宁可他看到两条、自己删一条。
    """
    name = (name or "导入的模组").strip().strip(".")
    safe = "".join(c for c in name if c not in r'\/:*?"<>|').strip() or "导入的模组"
    p = os.path.join(root, safe)
    if not os.path.exists(p):
        return p, safe
    i = 2
    while True:
        cand = "%s (%d)" % (safe, i)
        p = os.path.join(root, cand)
        if not os.path.exists(p):
            return p, cand
        i += 1


_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def find_extractor():
    """找能解 .rar 的外壳工具。返回 `(kind, exe_path)`；找不到返回 `(None, "")`。

    为什么必须用外部程序：`.rar` 没有可用的纯 Python 实现（`rarfile` 底下也要
    `unrar` 二进制；RAR5 更是如此）。本机实测 **7-Zip 解中文名的 rar 是正确的**
    （Windows 自带的 bsdtar 也能读、但中文名会变成乱码，所以只把它当最后手段之外的说明）。
    """
    names = ("7z.exe",)
    cands = []
    for env in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(env)
        if base:
            cands += [os.path.join(base, "7-Zip", n) for n in names]
    cands += [r"C:\Program Files-Zipz.exe",
              r"C:\Program Files (x86)-Zipz.exe"]
    for p in cands:
        if os.path.isfile(p):
            return "7z", p
    for n in ("7z", "7za"):
        p = shutil.which(n)
        if p:
            return "7z", p
    for env in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(env)
        if not base:
            continue
        q = os.path.join(base, "WinRAR", "UnRAR.exe")
        if os.path.isfile(q):
            return "unrar", q
        q = os.path.join(base, "WinRAR", "WinRAR.exe")
        if os.path.isfile(q):
            return "winrar", q
    return None, ""


def find_bsdtar():
    """Windows 自带的 `tar.exe`（bsdtar/libarchive）。**能读 rar**，但中文名会乱码。

    2026-10-25 实测：本机 `C:/Windows/System32/tar.exe` 能列出并解开 rar，
    只是文件名按 UTF-8 解释 cp936 的字节 → 变成 `U+FFFD` 乱码（**内容完好**，
    D2R 的那些 `data/global/...` 路径都是 ASCII，所以功能不受影响）。
    因此把它当**没装 7-Zip 时的兜底**，并在导入时用压缩包名兜住乱码的顶层目录名。
    """
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    p = os.path.join(root, "System32", "tar.exe")
    return p if os.path.isfile(p) else ""


def _extract_bsdtar(path, dest):
    import subprocess
    exe = find_bsdtar()
    if not exe:
        return False, "系统没有 tar.exe"
    try:
        r = subprocess.run([exe, "-xf", path, "-C", dest],
                           capture_output=True, timeout=300,
                           creationflags=_NO_WINDOW)
    except OSError as ex:
        return False, "调用 tar.exe 失败：%s" % ex
    except subprocess.TimeoutExpired:
        return False, "解压超时（超过 5 分钟）"
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or b"").decode("utf-8", "replace").strip()
        tail = tail.splitlines()[-1] if tail else ("退出码 %d" % r.returncode)
        return False, "解压失败：%s" % tail
    return True, ""


def _extract_external(path, dest):
    """用外部工具解到 dest。返回 `(ok, note)`。"""
    import subprocess
    kind, exe = find_extractor()
    if not kind:
        # ★ 兜底：Windows 自带 bsdtar（能解 rar，中文名会乱 → 由调用方用包名兜住）
        ok, why = _extract_bsdtar(path, dest)
        if ok:
            return True, ""
        return False, ("没找到 7-Zip / WinRAR，系统自带 tar.exe 也没解开（%s）。"
                       "装一个 7-Zip（免费）后重试，或先解压成文件夹再拖" % why)
    if kind == "7z":
        cmd = [exe, "x", "-y", "-o" + dest, "--", path]
    elif kind == "unrar":
        cmd = [exe, "x", "-y", path, dest + os.sep]
    else:
        cmd = [exe, "x", "-ibck", "-y", path, dest + os.sep]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=300,
                           creationflags=_NO_WINDOW)
    except OSError as ex:
        return False, "调用 %s 失败：%s" % (os.path.basename(exe), ex)
    except subprocess.TimeoutExpired:
        return False, "解压超时（超过 5 分钟）"
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or b"").decode("utf-8", "replace").strip()
        tail = tail.splitlines()[-1] if tail else ("退出码 %d" % r.returncode)
        return False, "解压失败：%s" % tail
    return True, ""


def _extract(path, dest):
    """解 .zip / .7z / .rar 到 dest。返回 True=成功；不支持的类型返回 False。"""
    low = path.lower()
    if low.endswith(".zip"):
        try:
            import zipfile
            with zipfile.ZipFile(path) as zf:
                base = os.path.realpath(dest)
                for m in zf.infolist():
                    # ★ zip-slip 防护：任何成员落点必须仍在 dest 里
                    tgt = os.path.realpath(os.path.join(dest, m.filename))
                    if not (tgt == base or tgt.startswith(base + os.sep)):
                        raise ValueError("压缩包里有非法路径：%s" % m.filename)
                zf.extractall(dest)
            return True, ""
        except ValueError as ex:
            return False, str(ex)
        except Exception:                 # noqa: BLE001  坏包/加密 → 交给外部工具再试
            return _extract_external(path, dest)
    if low.endswith(".7z"):
        try:
            import py7zr
            with py7zr.SevenZipFile(path, "r") as zf:
                zf.extractall(dest)
            return True, ""
        except Exception:                 # noqa: BLE001  py7zr 版本差异/坏包 → 外部工具
            return _extract_external(path, dest)
    if low.endswith(".rar"):
        return _extract_external(path, dest)
    return False, "不支持的压缩格式（当前支持 .zip / .7z / .rar）"


def import_upload(data_dir, base, saved, rel, name_hint=""):
    """把**一次拖拽上传**落地成 `mods-src/<名字>/`。

    `base` / `saved` / `rel` 来自 `api._save_uploads()` + `_parse_rel_paths()`：
    `base` 是本次请求专属的临时目录，`rel` 是每个文件要落的相对路径。

    三种形态都接：
      ① 拖**文件夹**（rel 带 `/`）→ 顶层目录名当 mod 名，整棵树搬进 `mods-src/<名>/`；
      ② 拖**单个压缩包**（.zip/.7z）→ 解开后若只有一个顶层目录就用它，否则用包名；
      ③ 拖**若干散文件** → 用 `name_hint`（或「导入的模组」）建一个目录收进去。

    **同名不覆盖**：已存在就叫 `<名> (2)`，并在返回值里如实说明。
    """
    import tempfile
    rel = rel or []
    norm = [str(p).replace("\\", "/") for p in rel if p]
    name_hint = (name_hint or "").strip()
    tmp = ""
    note = ""
    try:
        tops = [p.split("/")[0] for p in norm if "/" in p]
        tree = bool(tops) and tops[0].lower() not in _CONTENT_TOP
        if tree:
            # ① 目录树：顶层目录 = mod 名
            root = os.path.join(base, tops[0])
            name = name_hint or tops[0]
        elif norm and tops and tops[0].lower() in _CONTENT_TOP:
            # 用户拖的是 mod 的**内容**（data/… 直接在顶层）→ 包一层新目录
            root = base
            name = name_hint or "导入的模组"
            note = "拖入的是 mod 的内容（顶层就是 data/ 等），已新建目录收进去"
        elif len(saved) == 1 and saved[0].lower().endswith(ARCHIVE_EXT):
            # ② 压缩包
            tmp = tempfile.mkdtemp(prefix="modimp-")
            try:
                ok, why = _extract(saved[0], tmp)
            except Exception as ex:              # noqa: BLE001
                return {"ok": False,
                        "error": "解压失败：%s: %s" % (type(ex).__name__, ex)}
            if not ok:
                return {"ok": False,
                        "error": "这个压缩包解不开：%s" % (why or "未知原因")}
            ents = [x for x in os.listdir(tmp) if not x.startswith(".")]
            if len(ents) == 1 and os.path.isdir(os.path.join(tmp, ents[0])):
                root = os.path.join(tmp, ents[0])
                top = ents[0]
                if "�" in top:
                    # ★ 没装 7-Zip、用系统 tar.exe 解的：中文名会变成 U+FFFD。
                    #   内容没坏（游戏路径都是 ASCII），但目录名难看且不可预测 →
                    #   用**压缩包名**给它命名（这个我们手上是准确的）。
                    name = name_hint or os.path.splitext(
                        os.path.basename(saved[0]))[0]
                    note = ("系统自带解压器会把中文名解成乱码，已按压缩包名命名为「%s」"
                            "（内容不受影响）" % name)
                else:
                    name = name_hint or top
            else:
                root = tmp
                name = name_hint or os.path.splitext(
                    os.path.basename(saved[0]))[0]
        elif len(saved) == 1 and saved[0].lower().endswith(ARCHIVE_LIKE):
            # ②b 看起来是压缩包但我们解不开（.rar/.tar/…）→ 明确拒绝
            return {"ok": False,
                    "error": "这个压缩包解不开（当前支持 .zip / .7z；"
                             "%s 请先解压成文件夹再拖）"
                             % os.path.splitext(saved[0])[1].lower()}
        else:
            # ③ 散文件
            root = base
            name = name_hint or "导入的模组"
            note = "拖入的是散文件，已新建目录收进去"

        if not os.path.isdir(root):
            return {"ok": False, "error": "没读到可导入的内容"}
        src = ensure_src(data_dir)
        dest, final_name = _unique_dir(src, name)
        if os.path.realpath(root) == os.path.realpath(dest):
            return {"ok": False, "error": "源与目标同一个目录，已取消"}
        shutil.copytree(root, dest)
        if final_name != name:
            note = ((note + "；") if note else "") + \
                "同名已存在，本次存为「%s」" % final_name
        data_root, shape = _find_data_root(dest)
        kinds = []
        if data_root:
            kinds.append("data")
        if os.path.isdir(os.path.join(dest, "d2rloader")):
            kinds.append("d2rloader")
        if os.path.isfile(os.path.join(dest, "mod.json")):
            kinds.append("d2rmm")
        n, size = _dir_usage(dest)
        return {"ok": True, "name": final_name, "path": dest,
                "files": n, "size": size, "kinds": kinds, "note": note,
                "shape": shape}
    except OSError as ex:
        return {"ok": False, "error": "写入失败：%s" % ex}
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
