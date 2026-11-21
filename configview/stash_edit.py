# -*- coding: utf-8 -*-
"""仓库与存货：**集中编辑**的两处写盘逻辑（2026-11-21）。

只做两件现有写层做不到的事，且都用 `jsonconf` 的**原样保真**区间替换：

1. `categoryPages` 增/删一条（auto-organize 的分类规则，JSON 对象数组）；
2. `excludedPages` 整组替换（auto 1.91.0 新增的**页级黑名单**，1 基显示页）。

## 为什么必须新增这一层

现有 `table-add` / `table-del` 只认 **TOML**（`[[表名]]` / `[name.N]`），
而 auto 的规则是 JSON 对象数组；`jsonconf` 也只有"整值替换"没有"插入/删除条目"。
界面上要能"给这一页再加一个分类"，就必须有这一层。

## 怎么保证不写坏

`jsonconf.set_value` 是**区间替换**：只重写目标值的那段文本，其余字节不动。
实测两份真实文件（整文件 / 单个数组）**原样回写与原文件逐字节一致**，
所以"改一个数组 → 只变那一条"是有保障的，不是"看起来差不多"。

每个函数写完都做两道复验（与 `_json_cell_write` 同一范式）：
1. 新文本必须能 `json.loads`；
2. 读回来的条目数 / 值必须与预期一致（否则返回错误，不落盘）。
"""
import json

from configview import jsonconf

TAB = "categoryPages"
EXCLUDED = "excludedPages"


def _parse(text):
    doc = jsonconf.parse(text)
    if not isinstance(doc.root, dict):
        return None, "配置顶层不是对象，不敢改"
    return doc, ""


def _verify(text, expect):
    """复验：能解析 + 每个期望键读回来一致。"""
    try:
        data = json.loads(text)
    except Exception as e:                       # noqa: BLE001
        return "写出来的不是合法 JSON：%s" % e
    for k, v in (expect or {}).items():
        if data.get(k) != v:
            return "复验失败：%s 读回来与写入不一致" % k
    return ""


def add_category(text, key, start, end):
    """往 `categoryPages` 末尾加一条 `{key, first, last}`。返回 `(new_text, err)`。

    **同页段挂多条是合法用法**（插件按数组顺序"先命中者生效"），
    所以"这一页收珠宝 + 符文"就是两条同区间的规则，不需要改插件。
    """
    key = str(key or "").strip()
    if not key:
        return text, "分类不能为空"
    doc, err = _parse(text)
    if err:
        return text, err
    arr = doc.root.get(TAB)
    if not isinstance(arr, list):
        return text, "配置里没有 %s 数组" % TAB
    try:
        a, b = int(start), int(end)
    except (TypeError, ValueError):
        return text, "页号必须是数字"
    if a > b:
        a, b = b, a
    for it in arr:
        if not isinstance(it, dict) or it.get("key") != key:
            continue
        if it.get("first") == a and it.get("last") == b:
            return text, "这个分类已经在这一页了"
        # ★ 2026-11-21（用户要求）：一个分类**只该占一个页段**。
        #   插件按数组顺序"先命中者生效"，同一个 key 分到两个页段时第二条永远
        #   轮不到 —— 加进去就是一条死规则，界面上却照样显示，等于骗玩家。
        #   要挪位置：先在原页段删掉（界面上的分类池会把它放回来）。
        return text, ("「%s」已经分配给第 %s–%s 页了：一个分类只能占一个页段，"
                      "先在原页段删掉再挪"
                      % (key, it.get("first"), it.get("last")))
    new_arr = list(arr) + [{"key": key, "first": a, "last": b}]
    try:
        out = jsonconf.set_value(doc, (TAB,), new_arr)
    except KeyError:
        return text, "定位不到 %s" % TAB
    err = _verify(out, {TAB: new_arr})
    return (out, "") if not err else (text, err)


def del_category(text, index, start=None, end=None):
    """删掉 `categoryPages[index]`。返回 `(new_text, err)`。

    传了 `start/end` 就**必须对得上**才删 —— 界面上的行是按页段聚出来的，
    期间文件被插件改过（重新排序）的话下标会错位，宁可拒绝也不能删错一条。
    """
    doc, err = _parse(text)
    if err:
        return text, err
    arr = doc.root.get(TAB)
    if not isinstance(arr, list):
        return text, "配置里没有 %s 数组" % TAB
    try:
        i = int(index)
    except (TypeError, ValueError):
        return text, "条号不对"
    if not (0 <= i < len(arr)):
        return text, "条号越界（只有 %d 条）" % len(arr)
    it = arr[i] if isinstance(arr[i], dict) else {}
    if start is not None and end is not None:
        if it.get("first") != int(start) or it.get("last") != int(end):
            return text, "这一条已经变了（现在是 %s–%s），请刷新后再删" % (
                it.get("first"), it.get("last"))
    new_arr = [x for k, x in enumerate(arr) if k != i]
    try:
        out = jsonconf.set_value(doc, (TAB,), new_arr)
    except KeyError:
        return text, "定位不到 %s" % TAB
    err = _verify(out, {TAB: new_arr})
    return (out, "") if not err else (text, err)


def set_excluded_pages(text, pages, total=None):
    """整组替换 `excludedPages`（1 基显示页）。返回 `(new_text, err)`。

    - 去重升序（与插件行为一致）；
    - 越界页**丢弃**（插件也是"越界丢弃"，界面上另有提示）；
    - 传空列表 → **删掉这个键**（插件缺省=空，等价且不留垃圾）；
    - 键本来不存在也能加（`10` 之外的人会问"为什么删了旧行为" —— 缺省就是空，加空等于删）。
    """
    doc, err = _parse(text)
    if err:
        return text, err
    try:
        nums = sorted({int(x) for x in (pages or [])})
    except (TypeError, ValueError):
        return text, "页号里混进了非数字"
    if total:
        nums = [n for n in nums if 1 <= n <= int(total)]
    else:
        nums = [n for n in nums if n >= 1]
    # 值没变（只是顺序/重复不同）→ **一个字节都不动**。
    # 整组替换会按 json 的默认格式重排这个数组（原文件可能是多行），
    # 玩家点进来又取消、或"加了一个又删掉"时不该留下格式 diff。
    cur = doc.root.get(EXCLUDED)
    cur_nums = sorted({int(x) for x in cur}) if isinstance(cur, list) else []
    if cur_nums == nums:
        return text, ""
    root = dict(doc.root)
    if nums:
        root[EXCLUDED] = nums
    else:
        root.pop(EXCLUDED, None)
    try:
        out = jsonconf.set_value(doc, (), root)
    except KeyError:
        return text, "定位不到文件根对象"
    expect = {EXCLUDED: nums} if nums else {}
    err = _verify(out, expect)
    if err:
        return text, err
    if not nums and EXCLUDED in json.loads(out):
        return text, "复验失败：空列表没删干净"
    return out, ""
