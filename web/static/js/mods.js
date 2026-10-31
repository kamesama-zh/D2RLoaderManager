// 模组页（2026-10-25）：数据覆盖型 mod 的「清单 + 合并部署」。
//
// 与插件库页的分工：这一页管**数据 mod**（data/ 里的 txt/json/贴图），
// 勾选 + 排序后点「部署 Mods」把它们叠加成**一个**产物 mod
// （`<游戏>/Mods/<产物名>/`），再由现有启动链路用 `-mod <产物名>` 加载。
//
// 后端全在 `configview/mods_page.py`（纯计算 + 落盘），这里只负责画与调用。
// 加载规范与其它页一致：`App.beginLoad/loadAlive`（切页会 abort 在途请求）。

window.Mods = {
  mods: [],
  state: {},
  last: null,
  srcDir: "",
  gameDir: "",
  _q: "",

  async load() {
    const page = document.getElementById("page-mods");
    if (!page) return;
    const tok = App.beginLoad("mods");
    App.beginPage(page, "正在读取模组…");
    try {
      const d = await API.get("/api/mods-page");
      if (!App.loadAlive(tok)) return;
      this.mods = d.mods || [];
      this.state = d.state || {};
      this.last = d.last || null;
      this.srcDir = d.src_dir || "";
      this.gameDir = d.game_dir || "";
      this.render();
    } catch (e) {
      if (!App.loadAlive(tok)) return;
      if (App.isAbort(e)) return;
      page.innerHTML = `<div class="empty-state"><div class="icon">⚠</div>
        <div class="title">读不到模组列表</div>
        <div class="desc">${esc2(errText(e))}</div></div>`;
    }
  },

  // ---------------- 渲染 ----------------
  items() {
    // 有效顺序：state.order → 补上新的 → 去掉消失的（与后端 order_of 同口径）
    const names = this.mods.map(m => m.name);
    const order = (this.state.order || []).filter(n => names.indexOf(n) >= 0);
    names.forEach(n => { if (order.indexOf(n) < 0) order.push(n); });
    const byName = {};
    this.mods.forEach(m => { byName[m.name] = m; });
    return order.map(n => byName[n]).filter(Boolean);
  },

  isOn(name) { return !!(this.state.enabled || {})[name]; },

  /**
   * 「刷新」：重新扫源目录，并**明确回报发生了什么**。
   *
   * ★ 2026-10-25（用户反馈"点刷新感觉没有用"）：以前直接调 `load()`，
   * 内容没变时界面**一点动静都没有** —— 用户无法区分"刷新了但没新东西"
   * 和"按钮没生效"。现在：按钮变「刷新中…」→ 结束后 toast 报**数量与变化**
   * （新增/消失），并在真有新增时把它们点出来。
   */
  async refresh() {
    const before = this.items().map(m => m.name);
    const btn = document.getElementById("btn-mods-refresh");
    if (btn) { btn.disabled = true; btn.textContent = "↻ 刷新中…"; }
    try {
      await this.load();
    } finally {
      const b = document.getElementById("btn-mods-refresh");
      if (b) { b.disabled = false; b.textContent = "↻ 刷新"; }
    }
    if (!document.getElementById("mods-list")) return;   // 已切页
    const after = this.items().map(m => m.name);
    const added = after.filter(n => before.indexOf(n) < 0);
    const gone = before.filter(n => after.indexOf(n) < 0);
    if (!after.length) {
      toast(`已刷新：源目录里没有模组（${this.srcDir}）`, "warn");
    } else if (added.length || gone.length) {
      toast(`已刷新：${after.length} 个模组`
            + (added.length ? `，新增 ${added.join("、")}` : "")
            + (gone.length ? `，消失 ${gone.join("、")}` : ""), "ok");
    } else {
      toast(`已刷新：${after.length} 个模组（没有变化）`, "ok");
    }
  },

  sections() { return (this.state.sections || []).slice(); },

  render() {
    const page = document.getElementById("page-mods");
    if (!page) return;
    const list = this.items();
    const out = this.state.output || "管理器合并mod";
    const onCount = list.filter(m => this.isOn(m.name)).length;
    const collapse = this.state.collapse || {};

    // 把「分节标题 + mod 行」拍平成一维序列：分节是**锚点**（插在某个 mod 之前），
    // 它管辖的范围 = 从自己开始、到下一个分节为止。折叠时把这段里的 mod 行藏起来。
    const anchors = {};
    this.sections().forEach(s => {
      const k = s.before || "__end__";
      (anchors[k] = anchors[k] || []).push(s);
    });
    const seq = [];
    const countBySec = {};
    let cur = null;
    list.forEach(m => {
      (anchors[m.name] || []).forEach(s => { cur = s; seq.push({type: "sec", sec: s}); });
      seq.push({type: "mod", m, sec: cur});
      if (cur) countBySec[cur.id] = (countBySec[cur.id] || 0) + 1;
    });
    (anchors["__end__"] || []).forEach(s => seq.push({type: "sec", sec: s}));

    const secHtml = (s) => {
      const col = !!collapse[s.id];
      const n = countBySec[s.id] || 0;
      return `
        <div class="mods-section${col ? " collapsed" : ""}" data-sec="${esc2(s.id)}">
          <button class="mods-sec-toggle" type="button"
                  title="${col ? "展开" : "折叠"}「${esc2(s.title || "分组")}」"
                  onclick="Mods.toggleSection('${esc2(s.id)}')">${col ? "▸" : "▾"}</button>
          <span class="mods-sec-title">${esc2(s.title || "分组")}</span>
          <span class="mods-sec-count">${n} 个</span>
          <button class="btn-icon" title="重命名分组"
                  onclick="Mods.renameSection('${esc2(s.id)}')">${icon("pencil")}</button>
          <button class="btn-icon" title="删除分组（不影响 mod）"
                  onclick="Mods.delSection('${esc2(s.id)}')">${icon("trash")}</button>
        </div>`;
    };

    const rowHtml = (m, i, hidden) => {
      const on = this.isOn(m.name);
      const badges = [];
      if (m.kinds.indexOf("data") >= 0) {
        badges.push(`<span class="lib-meta src" title="有 data/ 树：会被叠加进产物">数据</span>`);
      }
      if (m.has_d2rloader) {
        badges.push(`<span class="lib-meta src" title="自带 d2rloader/ 树（config / patches / plugins），部署时一起铺进去">含 d2rloader</span>`);
      }
      if (m.kinds.indexOf("packed") >= 0) {
        badges.push(`<span class="lib-warn" title="是打包好的 .mpq 文件，当前版本不解包 —— 请解压成 data/ 目录">打包 .mpq（不解包）</span>`);
      }
      if (!m.kinds.length) {
        badges.push(`<span class="lib-warn" title="既没有 data/ 也没有 d2rloader/，部署时会被跳过">空目录</span>`);
      }
      const meta = [];
      if (m.version) meta.push(`v${esc2(m.version)}`);
      if (m.author) meta.push(esc2(m.author));
      meta.push(`${m.file_count} 个文件`);
      meta.push(this.kb(m.size));
      return `
        <div class="lib-row${on ? "" : " off"}${hidden ? " mods-hidden" : ""}"
             draggable="true" data-mod="${esc2(m.name)}" data-i="${i}"
             ondragstart="Mods.dragStart(event)" ondragover="Mods.dragOver(event)"
             ondrop="Mods.drop(event)" ondragend="Mods.dragEnd(event)">
          <div class="switch ${on ? "on" : ""}"
               title="${on ? "点击取消启用" : "点击启用（部署时生效）"}"
               onclick="Mods.toggle('${esc2(m.name)}')"><div class="knob"></div></div>
          <span class="lib-avatar">${esc2((m.name || "?").trim()[0] || "?").toUpperCase()}</span>
          <div class="info">
            <div class="name">
              ${esc2(m.name)}
              ${badges.join("")}
              <button class="btn-icon" title="在资源管理器里打开"
                      onclick="Mods.openMod('${esc2(m.name)}')">${icon("folder")}</button>
            </div>
            <div class="lib-dims">${meta.map(t => `<span class="lib-dim">${t}</span>`).join("")}</div>
          </div>
          <span class="mods-grip" title="拖动调整加载顺序：从上到下依次应用，越靠下越晚写、覆盖越强">⋮⋮</span>
        </div>`;
    };

    let rowsHtml = "";
    let i = -1;
    seq.forEach((it) => {
      if (it.type === "sec") { rowsHtml += secHtml(it.sec); return; }
      i += 1;
      const hidden = !!(it.sec && collapse[it.sec.id]);
      rowsHtml += rowHtml(it.m, i, hidden);
    });

    // 「上次部署」压成工具条里的一枚小徽标（原来是单独一条，白占一行高度）
    const lastBit = (this.last && this.last.at) ? `
      <span class="mods-last" title="上次部署到 ${esc2(this.last.target || "")}（${(this.last.files || []).length} 个文件、启用 ${(this.last.mods || []).length} 个 mod）">
        <span class="lib-meta src">上次 ${esc2(String(this.last.at).slice(5, 16))}</span>
        <button class="btn sm" onclick="Mods.restore()" title="还原上一次部署">还原</button>
      </span>` : "";

    // ★ 2026-10-31（UI 审核 #39）：工具条统一到全站契约（见 style.css `.toolbar` 注释）：
    //   ① 基础类必须是 `.toolbar`（本页再挂 `.mods-toolbar` 做差异化），
    //      自建类名会让"全站同一位置长得一样"这条失效 —— 也害得几何探针量不到（tbH=0）；
    //   ② 搜索放最左、用 `.search-box` + 放大镜（和插件页/插件库/配置编辑一致）；
    //   ③ `.spacer` 之后按「信息 → 设置 → 动作」排：已启用计数 → 产物名 → 预览/部署，
    //      主操作（部署）在最右；全页只有一个 primary。
    page.innerHTML = `
      <div class="toolbar mods-toolbar">
        <div class="search-box">
          ${icon("search")}
          <input type="search" id="mods-search" placeholder="搜索模组…"
                 value="${esc2(this._q)}" oninput="Mods.onSearch(this.value)">
        </div>
        <button class="btn" onclick="Mods.addSection()"
                title="插入分组标题（纯分组，不影响加载顺序）">＋ 分节</button>
        <button class="btn" id="btn-mods-refresh" onclick="Mods.refresh()"
                title="重新扫描 mods-src 目录">↻ 刷新</button>
        <button class="btn" onclick="Mods.help()"
                title="加载顺序与产物说明">?</button>
        <div class="spacer"></div>
        <span class="lib-meta">已启用 <b>${onCount}</b>/${list.length}</span>
        ${lastBit}
        <!-- 分隔线：右边这三类东西语义不同（信息 / 设置 / 动作），
             不加线时「已启用 0/3 产物名 [xxx]」会串成一句话。 -->
        <span class="tb-sep" aria-hidden="true"></span>
        <label class="mods-out-label" for="mods-out">产物名</label>
        <input type="text" id="mods-out" class="mods-out-input" value="${esc2(out)}"
               title="部署到 &lt;游戏&gt;/Mods/&lt;产物名&gt;，启动时用 -mod &lt;产物名&gt;"
               onchange="Mods.setOutput(this.value)">
        <!-- ★ 2026-10-31（UI 审核 #43）：这一页的**终点动作**只有「部署 Mods」，
             以前和「预览」同为 .btn，一眼看不出该点哪个。
             现在：预览降为 btn sm（次要），部署加图标 + primary（主操作）。 -->
        <button class="btn sm" onclick="Mods.preview()"
                title="只算不写：看看会写哪些文件、谁覆盖谁">预览</button>
        <button class="btn primary" id="mods-btn-deploy" onclick="Mods.deploy()"
                title="按顺序把已启用的 mod 叠加进产物目录（会先备份被覆盖的文件）">${icon("box")} 部署 Mods</button>
      </div>
      <div class="mods-list" id="mods-list">
        ${rowsHtml || `<div class="empty-state mods-empty">
           <div class="icon">📦</div><div class="title">还没有模组</div>
           <div class="desc">把 mod 文件夹（或 .zip / .7z）<b>直接拖到本页</b>，<br>
             或者放进下面这个目录后点「刷新」：</div>
           <!-- ★ 2026-10-31（UI 审核 #42）：完整路径在居中窄栏里会折成 3 行，
                把"该往哪放"这个关键信息拆散了。改成单独一行 + 省略号，
                全文留在 title（悬停可看），这才是路径该有的显示方式。 -->
           <code class="mods-path" title="${esc2(this.srcDir)}">${esc2(this.srcDir)}</code>
           <button class="btn" onclick="Mods.openSrc()">打开源目录</button></div>`}
      </div>`;
    this.applySearch();
  },

  /** 折叠 / 展开一个分组（状态存进 state.collapse，刷新后保持）。 */
  toggleSection(id) {
    const col = Object.assign({}, this.state.collapse || {});
    col[id] = !col[id];
    this.state.collapse = col;
    this.save({collapse: col});
    this.render();
  },

  /** 工具条上那个「?」：把加载顺序与产物的说明讲清楚（原来是一整行常驻文字）。 */
  help() {
    confirmDialog("模组页怎么用",
      esc2("1）把 mod 文件夹放进源目录（点「打开源目录」），点「刷新」。") + "<br>" +
      esc2("2）勾选要生效的 mod；拖动 ⋮⋮ 调顺序。") + "<br>" +
      "<b>" + esc2("顺序 = 优先级：从上到下依次应用，越靠下越晚写、覆盖越强。") + "</b><br>" +
      esc2("   零散的数据 mod 建议放最上面，让专门的 mod 压过它。") + "<br>" +
      esc2("3）点「预览」看会写哪些文件、谁覆盖谁（不写盘）。") + "<br>" +
      esc2("4）点「部署 Mods」合成产物：<游戏>/Mods/<产物名>/ ，") +
      esc2("启动页的模组下拉里就能选到它。") + "<br>" +
      esc2("5）覆盖前会自动备份，随时可「还原」。") + "<br><br>" +
      "<span class='lib-meta src'>" + esc2("源目录：") + esc2(this.srcDir) + "</span>");
  },

  kb(n) {
    if (!n) return "0 KB";
    if (n < 1024 * 1024) return Math.round(n / 1024) + " KB";
    return (n / 1048576).toFixed(1) + " MB";
  },

  // ---------------- 状态保存 ----------------
  async save(part) {
    Object.keys(part || {}).forEach(k => { this.state[k] = part[k]; });
    try {
      await API.post("/api/mods-page/state", {state: part || {}});
    } catch (e) { toast("保存状态失败：" + errText(e), "error"); }
  },

  toggle(name) {
    const en = Object.assign({}, this.state.enabled || {});
    en[name] = !en[name];
    this.state.enabled = en;
    this.save({enabled: en});
    this.render();
  },

  setOutput(v) {
    const out = (v || "").trim() || "管理器合并mod";
    this.state.output = out;
    this.save({output: out});
    toast(`产物名改为「${out}」（下次部署生效）`, "ok");
  },

  // ---------------- 排序（拖拽） ----------------
  _dragI: null,
  dragStart(e) {
    const el = e.currentTarget || e.target.closest(".lib-row");
    this._dragI = el ? Number(el.dataset.i) : null;
    if (e.dataTransfer) {
      e.dataTransfer.effectAllowed = "move";
      // Firefox 不设 data 就不触发 drop
      try { e.dataTransfer.setData("text/plain", String(this._dragI)); } catch (err) {}
    }
  },
  dragOver(e) { e.preventDefault(); },
  dragEnd() { this._dragI = null; },
  drop(e) {
    e.preventDefault();
    const el = e.currentTarget || e.target.closest(".lib-row");
    if (!el || this._dragI == null) return;
    const to = Number(el.dataset.i);
    if (isNaN(to) || to === this._dragI) return;
    const order = this.items().map(m => m.name);
    const [moved] = order.splice(this._dragI, 1);
    order.splice(to, 0, moved);
    this.state.order = order;
    this._dragI = null;
    this.save({order});
    this.render();
  },

  // ---------------- 分节标题 ----------------
  addSection() {
    const title = prompt("分组标题（例如：界面 / 数据表 / 音效）", "新分组");
    if (title == null) return;
    const id = "s" + Date.now().toString(36);
    const list = this.items();
    // 插在「当前第一个未分组 mod」之前；没有就放末尾
    const secs = this.sections();
    const used = {};
    secs.forEach(s => { used[s.before || "__end__"] = true; });
    const anchor = (list.find(m => !used[m.name]) || {}).name || "__end__";
    const next = secs.concat([{id, title: title.trim() || "分组", before: anchor}]);
    this.state.sections = next;
    this.save({sections: next});
    this.render();
  },

  renameSection(id) {
    const secs = this.sections();
    const s = secs.find(x => x.id === id);
    if (!s) return;
    const t = prompt("分组标题", s.title || "分组");
    if (t == null) return;
    s.title = (t || "").trim() || "分组";
    this.state.sections = secs;
    this.save({sections: secs});
    this.render();
  },

  delSection(id) {
    const next = this.sections().filter(x => x.id !== id);
    this.state.sections = next;
    this.save({sections: next});
    this.render();
  },

  // ---------------- 搜索 / 打开 ----------------
  onSearch(v) { this._q = v || ""; this.applySearch(); },

  applySearch() {
    const q = (this._q || "").trim().toLowerCase();
    document.querySelectorAll("#mods-list .lib-row").forEach(el => {
      const hit = !q || (el.dataset.mod || "").toLowerCase().indexOf(q) >= 0;
      el.style.display = hit ? "" : "none";
    });
  },

  openSrc() {
    if (!this.srcDir) return;
    API.post("/api/reveal", {path: this.srcDir}).then(r => {
      if (r && r.ok === false) toast(r.error || "打不开目录", "error");
    }).catch(e => toast("打不开目录：" + errText(e), "error"));
  },

  openMod(name) {
    const m = this.mods.find(x => x.name === name);
    if (!m) return;
    API.post("/api/reveal", {path: m.path}).then(r => {
      if (r && r.ok === false) toast(r.error || "打不开目录", "error");
    }).catch(e => toast("打不开目录：" + errText(e), "error"));
  },

  // ---------------- 预览 / 部署 / 还原 ----------------
  async preview() {
    try {
      const r = await API.post("/api/mods-page/deploy", {dry_run: true});
      if (!r || r.ok === false) { toast(r.error || "预览失败", "error"); return; }
      const c = r.conflicts || [];
      const lines = [
        `产物：${r.target}`,
        `共 ${r.total} 个文件，其中 ${r.will_write} 个需要写、${r.will_remove} 个会被清理`,
        c.length ? `\n覆盖冲突 ${c.length} 处（越靠下的赢）：` : "\n没有覆盖冲突。",
      ];
      c.slice(0, 12).forEach(x => {
        lines.push(`· ${x.rel} → ${x.winner} 盖掉 ${x.losers.join("、")}${x.mergable ? "" : "（资源类，覆盖正常）"}`);
      });
      if (c.length > 12) lines.push(`…还有 ${c.length - 12} 处`);
      if ((r.skipped || []).length) {
        lines.push("\n被跳过：");
        r.skipped.forEach(s => lines.push(`· ${s.mod}：${s.why}`));
      }
      await confirmDialog("部署预览（还没写盘）",
        lines.map(l => esc2(l).replace(/\n/g, "<br>")).join("<br>"));
    } catch (e) { toast("预览失败：" + errText(e), "error"); }
  },

  async deploy() {
    const n = this.items().filter(m => this.isOn(m.name)).length;
    if (!n) { toast("先在左侧勾选要部署的 mod", "warn"); return; }
    if (!await confirmDialog("部署 Mods",
        `将把已启用的 <b>${n}</b> 个 mod 按当前顺序叠加进产物目录：<br>` +
        `<code>${esc2((this.gameDir || "") + "\\Mods\\" + (this.state.output || ""))}</code><br><br>` +
        `被覆盖的文件会先备份到数据目录的 <code>backups/mods-deploy/</code>。确定？`)) return;
    try {
      const r = await API.post("/api/mods-page/deploy", {dry_run: false});
      if (!r || r.ok === false) {
        toast((r && r.error) || "部署失败", "error");
        return;
      }
      const bad = (r.errors || []).length;
      const msg = `部署完成：写 ${r.written} 个文件，清理 ${r.removed} 个` +
            (bad ? `，${bad} 个出错（见日志）` : "") +
            ((r.conflicts || []).length ? `，覆盖 ${r.conflicts.length} 处` : "");
      // ★ 2026-10-31（UI 审核 #41）：干净部署完就直接给「去启动游戏」——
      //   这一步是用户紧接着要做的；有错误时不挂动作（先看日志更要紧）。
      if (bad) toast(msg, "error");
      else toastDone(msg);
      if (bad) console.warn("部署错误：", r.errors);
      await this.load();
    } catch (e) { toast("部署失败：" + errText(e), "error"); }
  },

  async restore() {
    if (!await confirmDialog("还原上一次部署",
        "会把上次部署覆盖/删除的文件搬回去，并删掉那次新建的文件。<br>" +
        "之后产物目录回到那次部署<b>之前</b>的样子。确定？")) return;
    try {
      const r = await API.post("/api/mods-page/restore", {});
      if (!r || r.ok === false) { toast((r && r.error) || "还原失败", "error"); return; }
      toast(`已还原：搬回 ${r.restored} 个文件，删掉 ${r.deleted} 个`, "ok");
      await this.load();
    } catch (e) { toast("还原失败：" + errText(e), "error"); }
  },

  /**
   * 在**模组页**拖入文件 / 文件夹 / 压缩包 → 导入成源 mod。
   *
   * ★ 2026-10-25（用户反馈）：以前全局 drop 无条件走 `Import.handleDrop`，
   * 于是模组页拖一个 mod 会弹出「导入插件」弹窗、按插件规则分类 ——
   * 入口判断与页面分类不一致。现在 `import.js` 的全局 drop 按 `App.currentPage`
   * 分流到这里：**只做"落地成 mods-src/<名字>/"，不做插件解析、不弹插件弹窗**。
   */
  async handleDrop(snap) {
    let items = [];
    try {
      items = await Import.collectItems(snap);
    } catch (e) {
      toast("读取拖入内容失败：" + errText(e), "error");
      return;
    }
    if (!items.length) {
      toast("没读到内容。文件夹拖拽需要桌面版；也可以先压成 .zip 再拖。", "warn");
      return;
    }
    // 名字：单个压缩包 → 去扩展名；目录树 → 顶层目录名；都不是就问一次
    let name = "";
    const first = (items[0] && items[0].path) || "";
    const arch = items.length === 1 && /\.(zip|7z)$/i.test(first);
    if (arch) {
      name = first.replace(/\.(zip|7z)$/i, "").split("/").pop();
    } else {
      const p0 = first.replace(/\\/g, "/");
      if (p0.indexOf("/") > 0) {
        const top = p0.split("/")[0];
        // 拖的是 mod 的**内容**（顶层就是 data/ 等）→ 让它去问名字
        if (["data", "d2rloader", "mod.json", "mod.js"].indexOf(top.toLowerCase()) < 0) {
          name = top;
        }
      }
    }
    if (!name) {
      const v = prompt("导入为模组（会放进源目录）", "导入的模组");
      if (v == null) return;
      name = (v || "").trim();
    }
    toast(`正在导入 ${items.length} 个文件…`, "ok");
    try {
      const r = await API.modsImport(items, name || "");
      if (!r || r.ok === false) { toast((r && r.error) || "导入失败", "error"); return; }
      const kinds = (r.kinds || []).join(" + ") || "未识别内容（既无 data/ 也无 d2rloader/）";
      toast(`已导入「${r.name}」：${r.files} 个文件（${kinds}）`
            + (r.note ? "；" + r.note : ""), "ok");
      await this.load();
    } catch (e) { toast("导入失败：" + errText(e), "error"); }
  },

};
