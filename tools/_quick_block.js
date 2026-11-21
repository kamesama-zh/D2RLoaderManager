    // ---------- ③ 仓库快捷页（S3，2026-11-22）----------
    /** ③ 仓库快捷页：11 个跳页按钮各自「跟随哪条自动整理规则」。
     *  跟随 = 按钮文字与分类互相匹配（品质词强信号 + 双字重叠，评分取最高）；
     *  匹配到的分类页段起点 = 重算后的页号。**重算先出 diff、确认才写**，
     *  应用只写变化的 buttons.N.page（现有单键写口，其它字节不动）。 */
    quickFollowHtml: function () {
      var qf = this._quickFollow;
      if (!qf || !(qf.buttons || []).length) return "";
      var changes = qf.changes || 0;
      var body = qf.buttons.map(function (x) {
        var cat = x.cat || {};
        var follow;
        if (cat.label) {
          follow = '跟随「' + esc(cat.label) + '」（第 ' + cat.start + ' 页起）' +
            (x.new_page === x.page
              ? ' <span class="pd-src">✓ 已对齐</span>'
              : ' <span class="pd-src warn">待重算 → 第 ' + x.new_page + ' 页</span>');
        } else {
          follow = '<span class="pd-src">未匹配到规则（保持第 ' + x.page + ' 页）</span>';
        }
        return '<div class="pd-row"><div class="r-main">' +
          '<div class="r-name"><span class="pd-quickdot" style="background:' +
          esc(x.color || "#888") + '"></span>' + esc(x.label) +
          ' <i class="pd-mono" style="font-size:11.5px;opacity:.7">跳到第 ' +
          x.page + ' 页</i></div>' +
          '<div class="r-sub">' + follow + '</div></div></div>';
      }).join("");
      return '<div class="pd-card"><div class="pd-card-head">' +
        '<div class="pd-card-title">仓库快捷页</div>' +
        '<div class="pd-card-desc">仓库里那排跳页按钮，各自跟随哪条自动整理规则 · ' +
        (changes ? '<span class="pd-src warn">' + changes + ' 个待重算</span>'
                 : '<span class="pd-src">全部对齐</span>') +
        '</div></div><div class="pd-card-body">' + body +
        '<div style="padding:8px 10px"><button class="pd-btn sm" onclick="PD.quickRecalcDiff()">' +
        '按规则重算页号…</button></div>' +
        '<div id="pd-quickdiff-slot"></div></div></div>';
    },

    /** 重算第一步：展开 diff（勾选变化项）。**不写任何东西**。 */
    quickRecalcDiff: function () {
      var slot = D().getElementById("pd-quickdiff-slot");
      if (!slot) return;
      if (slot.innerHTML) { slot.innerHTML = ""; return; }   // 再点一次收起
      var rows = (this._quickFollow || {}).buttons || [];
      var diffs = rows.filter(function (x) {
        return x.new_page != null && x.new_page !== x.page && x.idx != null;
      });
      if (!diffs.length) {
        this.toast("按钮和规则已经全部对齐，没有需要重算的", "ok");
        return;
      }
      slot.innerHTML = '<div class="pd-quickdiff">' +
        '<div class="pd-hint-line">下面这些按钮的页号和规则对不上，勾选要重算的' +
        '（只改勾选的 buttons.N.page，其它字节不动）：</div>' +
        diffs.map(function (x) {
          return '<label class="pd-ns-opt"><input type="checkbox" class="pd-qd-item"' +
            ' data-idx="' + x.idx + '" data-new="' + x.new_page + '" checked> ' +
            esc(x.label) + '：第 ' + x.page + ' 页 → 第 ' + x.new_page + ' 页' +
            '（跟随「' + esc((x.cat || {}).label) + '」）</label>';
        }).join("") +
        '<div style="margin-top:8px"><button class="pd-btn sm primary" ' +
        'onclick="PD.applyQuickRecalc()">应用</button></div></div>';
    },

    /** 重算第二步：应用勾选的变化（循环 tab update + 最后一次 save）。 */
    applyQuickRecalc: async function () {
      var items = [];
      D().querySelectorAll("#pd-quickdiff-slot .pd-qd-item:checked")
        .forEach(function (el) {
          items.push({idx: Number(el.dataset.idx),
                      new_page: Number(el.dataset.new)});
        });
      if (!items.length) { this.toast("没有勾选任何变化", "warn"); return; }
      var path = (this._quickFollow || {}).path;
      if (!path) { this.toast("找不到快捷页配置文件", "err"); return; }
      var self = this;
      this.setSave("busy", "保存中…", "按规则重算快捷页页号");
      this._chain = this._chain.then(async function () {
        try {
          var t = await self.ensureTab(path);
          for (var i = 0; i < items.length; i++) {
            t = await Api.post("/api/tab/" + t.id + "/update",
                               {idx: items[i].idx,
                                value: String(items[i].new_page)});
          }
          await Api.post("/api/tab/" + t.id + "/save",
                         {allow_while_running: false});
          self.setSave("saved", "已保存");
          self.toast("已按规则重算 " + items.length + " 个按钮的页号", "ok");
          await self.loadStash();
          return true;
        } catch (e) {
          self.setSaveFailed(e);
          self.toast("保存失败：" + errText(e), "err");
          return false;
        }
      });
      return this._chain;
    },

