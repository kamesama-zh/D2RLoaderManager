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

  sections() { return (this.state.sections || []).slice(); },

  render() {
    const page = document.getElementById("page-mods");
    if (!page) return;
    const list = this.items();
    const out = this.state.output || "管理器合并mod";
    const onCount = list.filter(m => this.isOn(m.name)).length;

    const rows = [];
    const secBefore = {};
    this.sections().forEach(s => {
      const k = s.before || "__end__";
      (secBefore[k] = secBefore[k] || []).push(s);
    });
    const secHtml = (s) => `
      <div class="mods-section" data-sec="${esc2(s.id)}">
        <span class="mods-sec-title">${esc2(s.title || "分组")}</span>
        <button class="btn-icon" title="重命名分组"
                onclick="Mods.renameSection('${esc2(s.id)}')">${icon("pencil")}</button>
        <button class="btn-icon" title="删除分组（不影响 mod）"
                onclick="Mods.delSection('${esc2(s.id)}')">${icon("trash")}</button>
      </div>`;

    list.forEach((m, i) => {
      (secBefore[m.name] || []).forEach(s => rows.push(secHtml(s)));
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
      rows.push(`
        <div class="lib-row${on ? "" : " off"}" draggable="true"
             data-mod="${esc2(m.name)}" data-i="${i}"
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
          <span class="mods-grip" title="拖动调整加载顺序（越靠下覆盖越强）">⋮⋮</span>
        </div>`);
    });
    (secBefore["__end__"] || []).forEach(s => rows.push(secHtml(s)));

    const last = this.last && this.last.at ? `
      <div class="mods-last">
        上次部署：${esc2(this.last.at)} → <code>${esc2(this.last.target || "")}</code>
        （${(this.last.files || []).length} 个文件；启用 ${(this.last.mods || []).length} 个 mod）
        ${this.last.backup ? `<span class="lib-meta src">已备份</span>` : ""}
        <button class="btn sm" onclick="Mods.restore()"
                title="把上一次部署撤掉（备份搬回去、删掉那次新建的文件）">还原上次部署</button>
      </div>` : "";

    page.innerHTML = `
      <div class="card mods-toolbar">
        <div class="mods-row">
          <input type="search" id="mods-search" class="search-input" placeholder="搜索模组…"
                 value="${esc2(this._q)}" oninput="Mods.onSearch(this.value)">
          <button class="btn" onclick="Mods.addSection()" title="插入一个分组标题（纯分组，不影响加载顺序）">＋ 添加分节标题</button>
          <button class="btn" onclick="Mods.load()" title="重新扫描 mods-src 目录">↻ 刷新</button>
          <span class="mods-gap"></span>
          <label class="mods-out-label" for="mods-out">产物名</label>
          <input type="text" id="mods-out" class="mods-out-input" value="${esc2(out)}"
                 title="部署到 <游戏>/Mods/<产物名>，启动时用 -mod <产物名>"
                 onchange="Mods.setOutput(this.value)">
        </div>
        <div class="mods-row">
          <span class="lib-meta src">源目录：<code>${esc2(this.srcDir)}</code></span>
          <button class="btn sm" onclick="Mods.openSrc()">打开源目录</button>
          <span class="mods-gap"></span>
          <span class="lib-meta">已启用 <b>${onCount}</b> / ${list.length}</span>
          <button class="btn" onclick="Mods.preview()" title="只算不写：看看会写哪些文件、谁覆盖谁">预览</button>
          <button class="btn primary" onclick="Mods.deploy()"
                  title="按顺序把已启用的 mod 叠加进产物目录（会先备份被覆盖的文件）">部署 Mods</button>
          <button class="btn" onclick="Mods.runGame()" title="用 D2RLoader 启动游戏">▶ 运行 D2R</button>
        </div>
      </div>
      <div class="mods-hint">
        加载顺序：<b>从上到下依次应用，越靠下越晚写、覆盖越强</b>。
        零散的数据 mod 建议放在最上面，让专门的 mod 压过它。
      </div>
      <div class="mods-list" id="mods-list">
        ${rows.length ? rows.join("") : `<div class="empty-state">
           <div class="icon">📦</div><div class="title">还没有模组</div>
           <div class="desc">把 mod 文件夹放进 <code>${esc2(this.srcDir)}</code> 后点「刷新」。</div>
           <button class="btn" onclick="Mods.openSrc()">打开源目录</button></div>`}
      </div>
      ${last}`;
    this.applySearch();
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
    if (!n) { toast("先在左侧勾选要部署的 mod", "error"); return; }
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
      toast(`部署完成：写 ${r.written} 个文件，清理 ${r.removed} 个` +
            (bad ? `，${bad} 个出错（见日志）` : "") +
            ((r.conflicts || []).length ? `，覆盖 ${r.conflicts.length} 处` : ""),
            bad ? "error" : "ok");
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

  runGame() {
    // 复用启动页那套（含「已有实例时确认再开一个」）
    if (window.Launch) Launch.launchFlow();
    else toast("启动模块未加载", "error");
  },
};
