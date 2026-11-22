# -*- coding: utf-8 -*-
"""四项修复：次节数据 bug / empty ＋ 降级 / 回弹夹住 / 混页体检不提示。"""
import io

# ---------- ① player.js ----------
p = 'web/static/js/player.js'
s = io.open(p, encoding='utf-8').read()
n = 0


def rep(a, b):
    global s, n
    assert a in s, "MISS: " + a[:80]
    s = s.replace(a, b, 1)
    n += 1


# 1a. 次节数据 bug：patterns ＋ 打开时"物品类型节"错拿 pattern 列表
rep('''      var isBulk = (btn.dataset.table || "") === "page_rules";
      var patAll = isBulk ? (node.tags || []).filter(function (t) {
        return (t.kind || "codes") === "pattern";
      }) : [];''',
'''      var isBulk = (btn.dataset.table || "") === "page_rules";
      // ★ 2026-11-22（用户反馈）：patterns ＋ 打开时"物品类型节"错拿 pattern
      //   列表（只剩"古代兑换券"一项）。次节 = **另一种 kind** 的完整列表。
      var otherKind = kind === "codes" ? "pattern" : "codes";
      var otherAll = isBulk ? (node.tags || []).filter(function (t) {
        return (t.kind || "codes") === otherKind;
      }) : [];''')

rep('''      var patCur = { tags: [], extra: [] };
      if (patAll.length) {''',
'''      var patCur = { tags: [], extra: [] };
      if (otherAll.length) {''')

rep('''      this._tagDual = patAll.length
        ? { kind: kind, patCur: patCur } : null;''',
'''      this._tagDual = otherAll.length
        ? { kind: kind, patCur: patCur } : null;''')

rep('''      var listHtml;
      if (this._tagDual) {
        // 合并面板：主节 + 另一节（互为上下）
        var other = patAll;
        var otherInit = patCur.tags;
        listHtml =
          (kind === "codes"
            ? secT("物品类型", "勾了写进「收集物品类型」") +
              all.map(function (t) { return opt(t, cur); }).join("") +
              (other.length ? secT("名称规则", "按物品名匹配（如古代兑换券）") +
                other.map(function (t) { return opt(t, otherInit); }).join("") : "")
            : secT("名称规则", "按物品名匹配") +
              all.map(function (t) { return opt(t, cur); }).join("") +
              (other.length ? secT("物品类型", "勾了写进「收集物品类型」") +
                other.map(function (t) { return opt(t, otherInit); }).join("") : ""));
      } else {
        listHtml = all.map(function (t) { return opt(t, cur); }).join("");
      }''',
'''      var listHtml;
      if (this._tagDual) {
        // 合并面板：主节（本列）+ 次节（另一列的**完整**选项列表）
        listHtml =
          (kind === "codes"
            ? secT("物品类型", "勾了写进「收集物品类型」") +
              all.map(function (t) { return opt(t, cur); }).join("") +
              (otherAll.length ? secT("名称规则", "按物品名匹配（如古代兑换券）") +
                otherAll.map(function (t) { return opt(t, patCur.tags); }).join("") : "")
            : secT("名称规则", "按物品名匹配") +
              all.map(function (t) { return opt(t, cur); }).join("") +
              (otherAll.length ? secT("物品类型", "勾了写进「收集物品类型」") +
                otherAll.map(function (t) { return opt(t, patCur.tags); }).join("") : ""));
      } else {
        listHtml = all.map(function (t) { return opt(t, cur); }).join("");
      }''')

# 1b. empty ＋ 降级：chipsCell 加 compact 第 7 参
rep('''        '>' + (isEmpty ? '＋ 添加标签' : '＋') + '</button>';
      return '<div class="pd-chips">' + html + '</div>';''',
'''        '>' + (isEmpty ? (compact ? '＋' : '＋ 添加标签') : '＋') + '</button>';
      return '<div class="pd-chips">' + html + '</div>';''')
rep('''    chipsCell: function (cell, cd, o, path, ri, deletable) {''',
'''    chipsCell: function (cell, cd, o, path, ri, deletable, compact) {''')

# bulk 组装处：行任一列有内容 → 空列 compact
rep('''            bulkCell += PD.chipsCell(r.tagsCell || {chips: [], extras: []},
                                     r.tagsCd || {key: "codes", type: "item_tags"},
                                     r.o, r.path, r.index, true);
            // patterns（名称规则）列：**空格不显示 ＋** —— 普通玩家用不到
            // （古代兑换券那种 ##[a-k] 按名称规则收的才有），多一个「＋ 添加
            // 标签」只会让人困惑哪个是哪个。有内容才显示 chips（带 × 可删）。
            var patHas = ((r.patCell || {}).chips || []).length +
                         ((r.patCell || {}).extras || []).length;
            if (patHas) {
              bulkCell += PD.chipsCell(r.patCell || {chips: [], extras: []},
                                       r.patCd || {key: "patterns", type: "pattern_tags"},
                                       r.o, r.path, r.index, true);
            }''',
'''            // ★ 2026-11-22（用户反馈）：行里**任一列有内容**时，另一列的
            //   空态「＋ 添加标签」降级成紧凑小「＋」—— 添加了古代兑换券后
            //   前面还杵一个"添加标签"按钮，看起来就像没加上。
            var rowHas = ((r.tagsCell || {}).chips || []).length +
                         ((r.tagsCell || {}).extras || []).length +
                         ((r.patCell || {}).chips || []).length +
                         ((r.patCell || {}).extras || []).length;
            bulkCell += PD.chipsCell(r.tagsCell || {chips: [], extras: []},
                                     r.tagsCd || {key: "codes", type: "item_tags"},
                                     r.o, r.path, r.index, true, rowHas > 0);
            var patHas = ((r.patCell || {}).chips || []).length +
                         ((r.patCell || {}).extras || []).length;
            if (patHas || rowHas > 0) {
              bulkCell += PD.chipsCell(r.patCell || {chips: [], extras: []},
                                       r.patCd || {key: "patterns", type: "pattern_tags"},
                                       r.o, r.path, r.index, true, rowHas > 0);
            }''')

# 2. 回弹夹住：合并双列路径
rep('''        this._chain = this._chain.then(async function () {
          try {
            var post = function (col, value) {''',
'''        // ★ 2026-11-22（用户反馈"点击添加标签后又回弹到顶部"）：写盘前抓
        //   一次滚动位置，loadStash 后**双保险恢复**（rAF 一帧 + 300ms 再补
        //   一次）—— 骨架屏骤减再骤增、或后渲染高度变化，恢复都不落空。
        var top0 = (document.querySelector(".pd-content") || {}).scrollTop || 0;
        var rePin = function () {
          var b = document.querySelector(".pd-content");
          if (b && top0) b.scrollTop = top0;
        };
        this._chain = this._chain.then(async function () {
          try {
            var post = function (col, value) {''')

rep('''            PD.setSave("saved", "已保存");
            await PD.keepScroll(function () { return PD.loadStash(); });
            return true;
          } catch (e) {
            PD.setSaveFailed(e);
            PD.toast("保存失败：" + errText(e), "err");
            return false;
          }
        });
        return;
      }
      if (onStash) {''',
'''            PD.setSave("saved", "已保存");
            await PD.keepScroll(function () { return PD.loadStash(); });
            rePin();
            setTimeout(rePin, 300);
            return true;
          } catch (e) {
            PD.setSaveFailed(e);
            PD.toast("保存失败：" + errText(e), "err");
            return false;
          }
        });
        return;
      }
      if (onStash) {''')

# 2b. 快捷页增删同样夹住
rep('''    addQuickBtn: async function () {
      var self = this;
      this.setSave("busy", "保存中…", "新增快捷页按钮");''',
'''    addQuickBtn: async function () {
      var self = this;
      var top0 = (document.querySelector(".pd-content") || {}).scrollTop || 0;
      this.setSave("busy", "保存中…", "新增快捷页按钮");''')
rep('''    delQuickBtn: function (btn) {
      var n = Number(btn.dataset.row);
      if (!n) return;
      var self = this;''',
'''    delQuickBtn: function (btn) {
      var n = Number(btn.dataset.row);
      if (!n) return;
      var self = this;
      var top0 = (document.querySelector(".pd-content") || {}).scrollTop || 0;''')
s2 = s
# 两个 loadStash 后补恢复（只在这两个函数内：定位各自的 loadStash 调用）
rep('''          await Api.post("/api/player/stash/quick-btn", {op: "add"});
          self.setSave("saved", "已保存");
          await self.loadStash();
          return true;''',
'''          await Api.post("/api/player/stash/quick-btn", {op: "add"});
          self.setSave("saved", "已保存");
          await self.loadStash();
          setTimeout(function () {
            var b = document.querySelector(".pd-content");
            if (b && top0) b.scrollTop = top0;
          }, 300);
          return true;''')
rep('''          await Api.post("/api/player/stash/quick-btn",
                         {op: "del", index: n});
          self.setSave("saved", "已保存");
          await self.loadStash();
          return true;''',
'''          await Api.post("/api/player/stash/quick-btn",
                         {op: "del", index: n});
          self.setSave("saved", "已保存");
          await self.loadStash();
          setTimeout(function () {
            var b = document.querySelector(".pd-content");
            if (b && top0) b.scrollTop = top0;
          }, 300);
          return true;''')

io.open(p, 'w', encoding='utf-8', newline='\n').write(s)
print('player.js 替换 %d 处' % n)

# ---------- ③ 体检：混页开启时 auto_overlap 不再出现 ----------
p = 'configview/stash_overview.py'
s = io.open(p, encoding='utf-8').read()
a = s.index('    # ---- ① auto 自身区间重叠（插件只 WARN，先命中者生效）----')
b = s.index('    # ---- ①b 混页模式状态说明（开启才提示，info 级）----')
new = '''    # ---- ① auto 自身区间重叠（插件只 WARN，先命中者生效）----
    # ★ 2026-11-22（用户反馈）：**混页模式开启时整组不再出现** —— 1.93 起区间
    #   组互斥被旁路，重叠区间是有意共存，任何提示都是噪音；mixed_mode 的
    #   状态说明项（下面）讲清语义。1.94.0 未开混页时降为 info（页允许集合
    #   判定下多分类同页是合法共存）。1.94 之前的老版本维持 warn。
    pages = auto["pages"]
    for i in range(len(pages)):
        for j in range(i + 1, len(pages)):
            p, q = pages[i], pages[j]
            if _overlap(p["start"], p["end"], q["start"], q["end"]):
                shared_lo = max(p["start"], q["start"])
                shared_hi = min(p["end"], q["end"])
                if mixed_on:
                    continue              # 混页下共存是有意的：整组不出
                if auto_194:
                    _err("auto_overlap", LEVEL_INFO,
                         "自动整理：多分类共用同一页段（1.94 支持）",
                         "%s（第 %d–%d 页）与 %s（第 %d–%d 页）共用第 %d–%d 页。"
                         "1.94.0 起一页可以共存多个分类（页允许集合判定：物品的目标"
                         "区间覆盖该页就保留，不覆盖才驱逐），不再是旧版的"
                         "「先命中者生效」。想明确声明这个行为，可在配置页打开"
                         "「混页模式」。"
                         % (p["key"], p["start"], p["end"], q["key"], q["start"], q["end"],
                            shared_lo, shared_hi),
                         refs=[{"plugin": "auto", "i": p["i"]},
                               {"plugin": "auto", "i": q["i"]}])
                else:
                    _err("auto_overlap", LEVEL_WARN, "自动整理：分类页区间重叠",
                         "%s（第 %d–%d 页）与 %s（第 %d–%d 页）共用第 %d–%d 页，"
                         "排序时**先命中者生效**，后面那条等于白配。"
                         % (p["key"], p["start"], p["end"], q["key"], q["start"], q["end"],
                            shared_lo, shared_hi),
                         refs=[{"plugin": "auto", "i": p["i"]},
                               {"plugin": "auto", "i": q["i"]}])

'''
s = s[:a] + new + s[b:]
io.open(p, 'w', encoding='utf-8', newline='\n').write(s)
print('stash_overview 体检已改')
