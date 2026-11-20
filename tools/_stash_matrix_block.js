    /** 规则矩阵：**行 = 页段，列 = 插件**（2026-11-21 按用户要求改版）。

    行按"精确区间"切 —— 208-225 与 216-223 各占一行、互相标重叠。
    合并成不重叠小段会让"一条规则"看起来像三条，误读成本更高。

    格子里：
    - auto：一个 chip = `categoryPages` 里的一条（同页段多条是插件原生用法）；
    - bulk：chip 来自这条规则的 codes/patterns，沿用配置页那套 chips 编辑器。
    */
    stashRulesHtml: function (rows) {
      if (!rows.length) return "";
      // 按页段分组
      var segs = {}, order = [];
      rows.forEach(function (r) {
        var k = r.start + "-" + r.end;
        if (!segs[k]) {
          segs[k] = {start: r.start, end: r.end, auto: [], bulk: []};
          order.push(k);
        }
        (r.plugin === "auto" ? segs[k].auto : segs[k].bulk).push(r);
      });
      order.sort(function (x, y) { return segs[x].start - segs[y].start; });

      // 跨插件/跨行重叠：行尾给个 ⚠
      order.forEach(function (k) {
        var a = segs[k];
        a.notes = [];
        order.forEach(function (k2) {
          if (k2 === k) return;
          var b = segs[k2];
          if (Math.max(a.start, b.start) > Math.min(a.end, b.end)) return;
          if ((a.auto.length && b.auto.length) || (a.bulk.length && b.bulk.length)) {
            a.notes.push("与 " + b.start + "–" + b.end + " 行同插件重叠");
          } else if (a.auto.length && b.bulk.length) {
            a.notes.push("与 " + b.start + "–" + b.end + " 行跨插件共用");
          }
        });
      });

      var bulkView = this._stashViews && this._stashViews.bulk;
      var tagSets = "{}";
      if (bulkView) {
        (bulkView.groups || []).forEach(function (g) {
          (g.options || []).forEach(function (op) {
            if (op.key === "page_rules") tagSets = JSON.stringify(op.tag_sets || {});
          });
        });
      }

      var body = order.map(function (k) {
        var seg = segs[k];
        // —— 自动整理格：chip + × ，外加一个 ＋ ——
        var autoCell = seg.auto.map(function (r) {
          var nm = (r.keyCell && r.keyCell.shown) || r.keyCell && r.keyCell.raw || "";
          return '<span class="pd-chip" title="' + esc(r.keyCell && r.keyCell.raw || "") +
            '">' + esc(nm) +
            '<button class="pd-chip-x" data-i="' + r.index + '" data-s="' + r.start +
            '" data-e="' + r.end + '" onclick="PD.delAutoCat(this)" title="删掉这条分类">×' +
            '</button></span>';
        }).join("");
        autoCell += '<button class="pd-chip-add" data-s="' + seg.start +
          '" data-e="' + seg.end + '" onclick="PD.openCatPick(this)"' +
          ' title="给这一页加一个分类">' +
          (autoCell ? "＋" : "＋ 添加分类") + '</button>';

        // —— 一键存入格：沿用 chipsCell（codes + patterns 两行）——
        var bulkCell = "";
        if (seg.bulk.length) {
          seg.bulk.forEach(function (r) {
            bulkCell += PD.chipsCell(r.tagsCell || {chips: [], extras: []},
                                     r.tagsCd || {key: "codes", type: "item_tags"},
                                     r.o, r.path, r.index);
            bulkCell += PD.chipsCell(r.patCell || {chips: [], extras: []},
                                     r.patCd || {key: "patterns", type: "pattern_tags"},
                                     r.o, r.path, r.index);
          });
        } else {
          bulkCell = '<span class="pd-cell-na">—</span>';
        }

        var flag = seg.notes.length
          ? ' <span class="pd-src warn" title="' + esc(seg.notes.join("；")) +
            '">重叠</span>' : "";
        return '<tr><td>' + PD.pageCell(
                    {page: {start: seg.start, end: seg.end}},
                    {key: "page", type: "page_range", min: 1,
                     max: PD._stashPageMax()},
                    {key: seg.auto.length ? seg.auto[0].table : (seg.bulk[0] || {}).table},
                    seg.auto.length ? seg.auto[0].path : (seg.bulk[0] || {}).path,
                    seg.auto.length ? seg.auto[0].index : (seg.bulk[0] || {}).index) +
          '</td><td><div class="pd-chips">' + autoCell + '</div></td>' +
          '<td><div class="pd-chips">' + bulkCell + '</div></td>' +
          '<td>' + flag + '</td></tr>';
      }).join("");

      var head = '<tr><th style="width:160px">页段</th>' +
        '<th>自动整理<span class="pd-th-sub">一格一类，多点几条</span></th>' +
        '<th>一键存入<span class="pd-th-sub">一格可多选</span></th>' +
        '<th style="width:66px"></th></tr>';
      return '<div class="pd-card"><div class="pd-card-head">' +
        '<div class="pd-card-title">规则矩阵</div>' +
        '<div class="pd-card-desc">共 ' + order.length + ' 个页段 · 改页段/点分类即时保存 · ' +
        '同一页段两个插件都有内容时会标「重叠」</div></div>' +
        '<div class="pd-card-body">' +
        '<div class="pd-tablescroll tall" data-table="stash-matrix">' +
        '<table class="pd-table" data-tagsets="' + esc(tagSets) + '"><thead>' + head +
        '</thead><tbody>' + body + '</tbody></table></div>' +
        this.stashExcludedHtml() + '</div></div>';
    },

    /** 页级黑名单（auto 1.91.0 的 `excludedPages`）：整页退出整理，物品纹丝不动。 */
    stashExcludedHtml: function () {
      var auto = (this._stash && this._stash.plugins && this._stash.plugins.auto) || {};
      var pages = auto.excluded_pages || [];
      var chips = pages.map(function (p) {
        return '<span class="pd-chip" title="第 ' + p + ' 页整页退出整理">第 ' + p +
          ' 页<button class="pd-chip-x" data-p="' + p +
          '" onclick="PD.delExcluded(this)" title="不再排除">×</button></span>';
      }).join("");
      return '<div class="pd-subsep"><b>页级黑名单</b>' +
        '<span class="pd-hint-inline">整页退出整理：物品不动、页不被认领/驱逐/当目标/页内紧凑，吸额也不会往里搬</span>' +
        '</div><div class="pd-chips" style="margin-top:6px">' + chips +
        '<input class="pd-input pd-pageadd" id="pd-excl-in" placeholder="页号，如 50 或 50~52"' +
        ' style="max-width:170px" onkeydown="if(event.key===\\'Enter\\')PD.addExcluded()">' +
        '<button class="pd-btn sm ghost" onclick="PD.addExcluded()">添加</button>' +
        '<button class="pd-btn sm ghost" onclick="PD.goPage(\\'config\\')">去配置页看全部</button>' +
        '</div>';
    },

    _stashPageMax: function () {
      var ps = (this._stash && this._stash.page_space) || {};
      return ps.total_known ? ps.total : 999;
    },

    /** 给某个页段加一个 auto 分类：弹出全量分类词典（109 条，可过滤）。 */
    openCatPick: function (btn) {
      if (window.PD && PD.closeCatPick) PD.closeCatPick();
      var cats = (this._stash && this._stash.auto_categories) || [];
      if (!cats.length) {
        this.toast("分类词典没读到（插件声明缺失），暂时不能加分类", "warn");
        return;
      }
      var pop = document.createElement("div");
      pop.className = "pd-colorpop pd-tagpop";
      pop.id = "pd-catpop";
      pop.innerHTML = '<div class="cp-h">给第 ' + btn.dataset.s + '–' + btn.dataset.e +
        ' 页加一个分类</div>' +
        '<div style="padding:6px 10px"><input class="pd-input" id="pd-cat-filter"' +
        ' placeholder="输入中文或代码过滤…" style="width:100%"' +
        ' oninput="PD.filterCats(this.value)"></div>' +
        '<div class="pd-taglist" id="pd-catlist">' + cats.map(function (c) {
          return '<div class="pd-tagopt" data-key="' + esc(c.key) + '"' +
            ' data-s="' + esc(btn.dataset.s) + '" data-e="' + esc(btn.dataset.e) + '"' +
            ' onclick="PD.pickCat(this)">' +
            '<span class="nm">' + esc(c.label) + '</span>' +
            '<span class="cnt">' + esc(c.key) + '</span></div>';
        }).join("") + '</div>' +
        '<div class="pd-tagfoot"><button class="pd-btn sm ghost"' +
        ' onclick="PD.closeCatPick()">取消</button></div>';
      document.body.appendChild(pop);
      var r = btn.getBoundingClientRect();
      var pw = 340, ph = Math.min(420, window.innerHeight - 40);
      var left = Math.max(10, Math.min(r.left, window.innerWidth - pw - 10));
      var top = r.bottom + 6;
      if (top + ph > window.innerHeight - 10) top = Math.max(10, r.top - ph - 6);
      pop.style.cssText += 'position:fixed;left:' + left + 'px;top:' + top +
        'px;width:' + pw + 'px;max-height:' + ph + 'px;overflow:auto;z-index:9999';
      this._catOpenedAt = Date.now();
    },

    closeCatPick: function () {
      var el = document.getElementById("pd-catpop");
      if (el) el.remove();
    },

    filterCats: function (q) {
      q = String(q || "").trim().toLowerCase();
      document.querySelectorAll("#pd-catlist .pd-tagopt").forEach(function (el) {
        var t = (el.textContent || "").toLowerCase();
        el.style.display = (!q || t.indexOf(q) >= 0) ? "" : "none";
      });
    },

    pickCat: async function (el) {
      var s = Number(el.dataset.s), e = Number(el.dataset.e), key = el.dataset.key;
      this.closeCatPick();
      try {
        await Api.post("/api/player/stash/category",
                       {op: "add", key: key, start: s, end: e});
        this.toast("已加分类：" + (el.textContent || "").split(key)[0], "ok");
        await this.loadStash();
      } catch (err) {
        this.toast("加分类失败：" + errText(err), "err");
      }
    },

    delAutoCat: async function (btn) {
      var nm = (btn.parentNode && btn.parentNode.textContent || "").replace("×", "").trim();
      if (!window.confirm("删掉「" + nm + "」这条分类？\n它会从自动整理的规则里移除。")) return;
      try {
        await Api.post("/api/player/stash/category",
                       {op: "del", index: Number(btn.dataset.i),
                        start: Number(btn.dataset.s), end: Number(btn.dataset.e)});
        this.toast("已删除", "ok");
        await this.loadStash();
      } catch (err) {
        this.toast("删除失败：" + errText(err), "err");
      }
    },

    addExcluded: async function () {
      var inp = document.getElementById("pd-excl-in");
      var raw = String(inp && inp.value || "").trim();
      if (!raw) return;
      var auto = (this._stash && this._stash.plugins && this._stash.plugins.auto) || {};
      var pages = (auto.excluded_pages || []).slice();
      raw.split(/[,，\\s]+/).forEach(function (tok) {
        var m = String(tok).match(/^(\\d+)\\s*[~\\-–]\\s*(\\d+)$/);
        if (m) {
          var a = Number(m[1]), b = Number(m[2]);
          if (a > b) { var t = a; a = b; b = t; }
          if (b - a > 200) { b = a + 200; }      // 防止手滑写 1~1000
          for (var i = a; i <= b; i++) pages.push(i);
        } else if (/^\\d+$/.test(tok)) {
          pages.push(Number(tok));
        }
      });
      try {
        var r = await Api.post("/api/player/stash/excluded-pages", {pages: pages});
        this.toast(r && r.changed ? "已加入页级黑名单" : "没有变化", "ok");
        await this.loadStash();
      } catch (err) {
        this.toast("保存失败：" + errText(err), "err");
      }
    },

    delExcluded: async function (btn) {
      var auto = (this._stash && this._stash.plugins && this._stash.plugins.auto) || {};
      var p = Number(btn.dataset.p);
      var pages = (auto.excluded_pages || []).filter(function (x) { return x !== p; });
      try {
        await Api.post("/api/player/stash/excluded-pages", {pages: pages});
        this.toast("已移出黑名单", "ok");
        await this.loadStash();
      } catch (err) {
        this.toast("保存失败：" + errText(err), "err");
      }
    },

