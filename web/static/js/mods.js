// 模组页（2026-11-01 改版）：**主 mod + 从 mod 就地叠加**。
//
// 旧模型（mods-src → Mods\管理器合并mod 合并产物）已按用户决定（Q1=B）整体替换：
//   - 主 mod = `<Mods>\<名字>` 的真实 mod（路径引用，不复制）
//   - 从 mod 勾选后「部署修改」→ 按 data 文件树就地叠加进主 mod
//   - 被替换的原文件进 `<Mods>\_launcher_backups\<主mod>\<时间戳>\`，可精确还原
//
// 判定与写盘全在后端 `configview/modwall.py`（纯函数、有单测），这里只画与调用。
// `Mods.*` 的方法名保持与旧版一致（`load/refresh/toggle/preview/deploy/restore/
// handleDrop/openMod/openSrc`），E2E 与本页内联 onclick 都不用改称呼。

window.Mods = {
  main: "",
  mainInfo: null,
  from: [],
  available: [],
  filesTracked: 0,
  filesMissing: 0,
  otherMains: [],
  defaultMod: "",
  modsDir: "",
  lastDeploy: "",
  plan: null,
  _q: "",
  _busy: false,

  async load() {
    const page = document.getElementById("page-mods");
    if (!page) return;
    const tok = App.beginLoad("mods");
    App.beginPage(page, "正在读取模组…");
    try {
      const d = await API.get("/api/modwall");
      if (!App.loadAlive(tok)) return;
      this._apply(d);
      this.render();
    } catch (e) {
      if (!App.loadAlive(tok)) return;
      if (App.isAbort(e)) return;
      page.innerHTML = `<div class="empty-state"><div class="icon">⚠</div>
        <div class="title">读不到模组列表</div>
        <div class="desc">${esc2(errText(e))}</div></div>`;
    }
  },

  _apply(d) {
    this.main = d.main || "";
    this.mainInfo = d.main_info || null;
    this.from = d.from || [];
    this.available = d.available || [];
    this.filesTracked = d.files_tracked || 0;
    this.filesMissing = d.files_missing || 0;
    this.otherMains = d.other_mains || [];
    this.defaultMod = d.default_mod || "";
    this.modsDir = d.mods_dir || "";
    this.lastDeploy = d.last_deploy || "";
  },

  /** 兼容旧接口：勾选状态（E2E 与旧内联都用 `Mods.state.enabled`）。 */
  get state() {
    const en = {};
    this.from.forEach(f => { en[f.name] = !!f.enabled; });
    return { enabled: en, order: this.from.map(f => f.name), sections: [], output: this.main };
  },
  get mods() { return this.from; },

  items() {
    const q = (this._q || "").toLowerCase();
    return this.from.filter(f => !q || (f.name || "").toLowerCase().indexOf(q) >= 0);
  },
  isOn(name) {
    const f = this.from.find(x => x.name === name);
    return !!(f && f.enabled);
  },
  sections() { return []; },

  async refresh() {
    const before = this.from.length;
    const btn = document.getElementById("btn-mods-refresh");
    if (btn) { btn.disabled = true; btn.textContent = "↻ 刷新中…"; }
    try {
      const d = await API.get("/api/modwall");
      this._apply(d);
      this.render();
    } catch (e) { toast("刷新失败：" + errText(e), "error"); }
    finally {
      const b = document.getElementById("btn-mods-refresh");
      if (b) { b.disabled = false; b.textContent = "↻ 刷新"; }
    }
    if (!document.getElementById("mods-list")) return;
    toast(this.from.length === before
          ? `已刷新：${this.from.length} 个从 mod（没有变化）`
          : `已刷新：${before} → ${this.from.length} 个从 mod`, "ok");
  },

  render() {
    const page = document.getElementById("page-mods");
    if (!page) return;
    const mi = this.mainInfo || {};
    const ver = mi.version || {};
    const miBits = [];
    if (ver.found) miBits.push("v" + esc2(ver.version));
    else if (ver.path) miBits.push("版本未标注");
    if (mi.shape) miBits.push(mi.shape + " 形态");
    miBits.push(this.filesTracked ? `已叠加 ${this.filesTracked} 个文件` : "还没叠加任何从 mod");
    // 账本里有、磁盘上已经没有（换了主 mod 新版本 / 文件被删）→ 必须让玩家看见，
    // 否则界面显示「已叠加」而部署时什么都不做，最难排查（2026-11-08 报的坑）。
    const missWarn = this.filesMissing
      ? `<div class="mods-hint" style="color:var(--yellow)">有 ${this.filesMissing} 个叠加文件
         已经不在这个主 mod 里了（多半是换过主 mod 版本）。点「部署修改」会把它们重新写进去。</div>`
      : "";

    // 主 mod 候选按钮：在模板外拼好（模板里再套反引号会被静态守卫误判）
    let quickMain = "";
    (this.available || []).forEach((m) => {
      if (!m.has_data) return;
      quickMain += '<button class="btn" data-main="' + esc2(m.path) +
        '" onclick="Mods.setMain(this.dataset.main)">用 ' + esc2(m.name) +
        ' 当主 mod</button> ';
    });

    // 启动时加载的 mod（default_mod）跟叠加目标不是同一个 → 叠加等于白做，必须提醒
    const dm = this.defaultMod || "";
    const misLine = (dm && this.main && dm !== this.main)
      ? `<div class="mods-hint" style="color:var(--yellow)">启动时加载的是
          <b>${esc2(dm)}</b>，但叠加目标还是 <b>${esc2(this.main)}</b> ——
          游戏里看不到叠加内容。
          <button class="btn" style="margin-left:8px"
                  onclick="Mods.followDefault()">把叠加目标切到「${esc2(dm)}」</button></div>`
      : "";

    // 其它主 mod 上还留着叠加（换主 mod 之后它们仍然是叠加状态，别让玩家以为是干净的）
    const otherLine = (this.otherMains || []).length
      ? `<div class="mods-hint">另外这些主 mod 上也还留着叠加：
          ${this.otherMains.map(o => `${esc2(o.name)}（${o.files} 个文件）`).join("、")}
          —— 要清干净就切回它点「全部还原」</div>`
      : "";

    const mainCard = this.main ? `
      <div class="mod-main-card">
        <div class="mm-title">主 mod：<b>${esc2(this.main)}</b>
          ${ver.found ? `<span class="scope-chip">v${esc2(ver.version)}</span>` : ""}</div>
        <div class="mm-path" title="${esc2(mi.path || "")}"
             data-ctx-path="${esc2(mi.path || "")}" data-ctx-kind="dir">${esc2(mi.path || "")}</div>
        <div class="mm-meta">${esc2(miBits.join(" · "))}</div>
        ${missWarn}${misLine}${otherLine}
      </div>` : `
      <div class="mod-main-card empty">
        <div class="mm-title">还没有选择主 mod</div>
        <div class="mm-meta">主 mod 是你要玩的那套内容（如 Eastern_Sun_Resurrected），
          它必须是 <code>Mods\\</code> 下的一个真实 mod。</div>
        <div class="toolbar" style="margin-top:10px">
          ${quickMain}
          <button class="btn" onclick="Mods.setMain()">输入路径…</button>
        </div>
      </div>`;

    const list = this.items();
    const rows = list.map(f => {
      const bad = !f.ok;
      const i = this.from.indexOf(f);
      return `<div class="mod-row${f.enabled ? " on" : ""}${bad ? " broken" : ""}"
        draggable="false" data-name="${esc2(f.name)}"
        data-ctx-path="${esc2(f.path || "")}" data-ctx-kind="dir">
        <div class="switch ${f.enabled ? "on" : ""}"
             title="${bad ? "该 mod 目录不可用" : (f.enabled ? "点击取消勾选" : "点击勾选")}"
             data-name="${esc2(f.name)}"
             onclick="${bad ? "" : "Mods.toggle(this.dataset.name)"}">
          <div class="knob"></div>
        </div>
        <div class="mi-name">${esc2(f.name)}
          ${bad ? `<span class="scope-chip">不可用</span>` : ""}</div>
        <div class="mi-path" title="${esc2(f.path || "")}">${esc2(f.path || "")}</div>
        <div class="mi-count">${bad ? "—" : (f.file_count + " 个文件")}</div>
        <div class="mi-ops">
          <button class="btn-icon" title="上移" ${i <= 0 ? "disabled" : ""}
                  onclick="Mods.move(${i}, -1)">${icon("up")}</button>
          <button class="btn-icon" title="下移" ${i >= this.from.length - 1 ? "disabled" : ""}
                  onclick="Mods.move(${i}, 1)">${icon("down")}</button>
          <button class="btn-icon" title="打开所在文件夹"
                  data-dir="${esc2(f.path || "")}"
                  onclick="Mods.openMod(this.dataset.dir)">${icon("folder")}</button>
          <button class="btn-icon" title="移除（不动文件）"
                  data-name="${esc2(f.name)}"
                  onclick="Mods.removeFrom(this.dataset.name)">${icon("close")}</button>
        </div>
      </div>`;
    }).join("");

    const plan = this.plan || {};
    const c = plan.counts || {};
    const parts = [];
    if (c.replace) parts.push(`替换 ${c.replace}`);
    if (c.create) parts.push(`新增 ${c.create}`);
    if (c.switch) parts.push(`换来源 ${c.switch}`);
    if (c.restore) parts.push(`还原 ${c.restore}`);
    if (c.delete) parts.push(`删除 ${c.delete}`);
    if (c.clean) parts.push(`清账 ${c.clean}`);
    const warns = (plan.warnings || [])
      .map(w => (w.mod ? `${esc2(w.mod)}：` : "") + esc2(w.why)).join("；");

    page.innerHTML = `
      <div class="toolbar">
        <div class="search-box">
          ${icon("search")}
          <input type="text" id="mods-search" placeholder="搜索从 mod…"
                 oninput="Mods.onSearch(this.value)">
        </div>
        <button class="btn" id="btn-mods-refresh" onclick="Mods.refresh()">↻ 刷新</button>
        <button class="btn" onclick="Mods.addFrom()">＋ 添加 mod</button>
        <button class="btn" onclick="Mods.migrateLegacy()">导入旧源 mod</button>
        <button class="btn" onclick="Mods.openSrc()">打开 Mods 文件夹</button>
        <div class="spacer"></div>
        <span class="scope-chip" title="${esc2(this.modsDir)}">从 mod：${this.from.length} 个</span>
      </div>
      <div class="scroll-area">
        ${mainCard}
        <div class="mods-sub-title">可加载的附加内容（从 mod）· 后面的覆盖前面的</div>
        <div id="mods-list" class="mods-list">${rows || `<div class="empty-state" style="padding:28px">
          <div class="title">还没有从 mod</div>
          <div class="desc">点「＋ 添加 mod」从 Mods 里挑一个，或把文件夹拖进来</div></div>`}</div>
        <div class="mods-actionbar">
          <span class="note-txt">
            ${plan.total ? ("本次将：" + parts.join("、") + `（共 ${plan.total} 个文件）`)
                         : "已经是最新状态，没有需要变更的文件"}
            ${warns ? `<br><span style="color:var(--yellow)">注意：${warns}</span>` : ""}
          </span>
          ${plan.total ? `<button class="btn" onclick="Mods.preview()">看清单</button>` : ""}
          <button class="btn primary" id="btn-mods-deploy" onclick="Mods.deploy()"
                  ${plan.total ? "" : "disabled"}>部署修改</button>
          <button class="btn" style="color:var(--red)" onclick="Mods.restore()">全部还原</button>
        </div>
        ${this.lastDeploy ? `<div class="mods-hint">上次部署：${esc2(this.lastDeploy)}
          · 备份在 <code>Mods\\_launcher_backups\\${esc2(this.main)}</code></div>` : ""}
      </div>`;

    const si = document.getElementById("mods-search");
    if (si && this._q) si.value = this._q;
    this.refreshPlan();
  },

  async refreshPlan() {
    try {
      this.plan = await API.post("/api/modwall/plan", {});
    } catch (e) {
      this.plan = null;
      return;
    }
    // 只更新底部条与部署按钮，不整页重画（否则输入框会失焦）
    const bar = document.querySelector("#page-mods .mods-actionbar .note-txt");
    const deployBtn = document.getElementById("btn-mods-deploy");
    const p = this.plan || {};
    if (!bar) { this.render(); return; }
    const c = p.counts || {};
    const parts = [];
    if (c.replace) parts.push(`替换 ${c.replace}`);
    if (c.create) parts.push(`新增 ${c.create}`);
    if (c.switch) parts.push(`换来源 ${c.switch}`);
    if (c.restore) parts.push(`还原 ${c.restore}`);
    if (c.delete) parts.push(`删除 ${c.delete}`);
    if (c.clean) parts.push(`清账 ${c.clean}`);
    const head = p.total
      ? `本次将：${parts.join("、")}（共 ${p.total} 个文件）`
      : "已经是最新状态，没有需要变更的文件";
    // 警告（源 mod 目录不可用 / 主 mod 换过版本导致文件对不上）必须跟着刷新出来，
    // 老代码只用 textContent 写主文案，plan 里的 warnings 永远显示不出来。
    const warns = (p.warnings || [])
      .map(w => (w.mod ? `${esc2(w.mod)}：` : "") + esc2(w.why || "")).join("；");
    bar.innerHTML = esc2(head) + (warns
      ? `<br><span style="color:var(--yellow)">注意：${warns}</span>` : "");
    if (deployBtn) deployBtn.disabled = !p.total;
  },

  // ---------------- 交互 ----------------
  onSearch(v) { this._q = v || ""; this.render(); },

  async setMain(path) {
    let p = path;
    if (!p) {
      p = prompt("主 mod 的完整路径（Mods\\ 下的一个目录）", this.main || "");
      if (!p) return;
    }
    try {
      const d = await API.post("/api/modwall/main", { path: p });
      this._apply(d);
      this.render();
      // 换主 mod 不再被拦，但旧主 mod 上还留着叠加 → 如实说一句
      toast("主 mod 已设为：" + this.main + (d.notice ? "；" + d.notice : ""),
            d.notice ? "warn" : "ok");
    } catch (e) { toast("设置主 mod 失败：" + errText(e), "error"); }
  },

  /** 把叠加目标跟默认模组（default_mod = 真正加载的 mod）对齐。 */
  followDefault() {
    const dm = this.defaultMod || "";
    if (!dm) return;
    // Windows 路径：去掉尾部斜杠后用反斜杠拼（Mods\ 下的一级目录）
    this.setMain(String(this.modsDir || "").replace(/[\\/]+$/, "") + "\\" + dm);
  },

  async addFrom() {
    const avail = (this.available || []).filter(m => m.has_data);
    if (!avail.length) {
      toast("Mods\\ 里没有其它可用 mod（都没有 data\\）；可以把文件夹拖进来", "warn");
      return;
    }
    const names = avail.map((m, i) => `${i + 1}. ${m.name}（${m.file_count} 个文件）`).join("\n");
    const v = prompt("添加哪个 mod？（输入序号）\n\n" + names, "1");
    if (v == null) return;
    const m = avail[parseInt(v, 10) - 1];
    if (!m) { toast("序号不对", "warn"); return; }
    try {
      const d = await API.post("/api/modwall/from", { path: m.path });
      this._apply(d);
      this.render();
      toast("已添加：" + m.name, "ok");
    } catch (e) { toast("添加失败：" + errText(e), "error"); }
  },

  async removeFrom(name) {
    if (!confirm(`从列表移除「${name}」？（只取消登记，不删文件）`)) return;
    try {
      const d = await API.post("/api/modwall/from/remove", { name });
      this._apply(d);
      this.render();
      toast("已移除：" + name, "ok");
    } catch (e) { toast("移除失败：" + errText(e), "error"); }
  },

  async toggle(name) {
    const cur = this.isOn(name);
    try {
      const d = await API.post("/api/modwall/state", { enabled: { [name]: !cur } });
      this._apply(d);
      this.render();
    } catch (e) { toast("保存勾选失败：" + errText(e), "error"); }
  },

  async move(i, delta) {
    const arr = this.from.map(f => f.name);
    const j = i + delta;
    if (j < 0 || j >= arr.length) return;
    const t = arr[i]; arr[i] = arr[j]; arr[j] = t;
    try {
      const d = await API.post("/api/modwall/state", { order: arr });
      this._apply(d);
      this.render();
    } catch (e) { toast("调整顺序失败：" + errText(e), "error"); }
  },

  async migrateLegacy() {
    try {
      const d = await API.post("/api/modwall/migrate-legacy", {});
      this._apply(d);
      this.render();
      toast((d.added || []).length
        ? `已导入 ${d.added.length} 个旧源 mod（原路径登记，文件没动）`
        : "没有可导入的旧源 mod", "ok");
    } catch (e) { toast("导入失败：" + errText(e), "error"); }
  },

  preview() {
    const p = this.plan || {};
    const acts = (p.actions || []).slice(0, 200)
      .map(a => `[${a.type}] ${a.rel}${a.mod ? "  <- " + a.mod : ""}`).join("\n");
    const more = (p.total || 0) > 200 ? `\n…还有 ${p.total - 200} 个` : "";
    alert(`本次部署清单（前 200 条）：\n\n${acts}${more}`);
  },

  async deploy() {
    if (this._busy) return;
    this._busy = true;
    const btn = document.getElementById("btn-mods-deploy");
    if (btn) { btn.disabled = true; btn.textContent = "部署中…"; }
    try {
      const r = await API.post("/api/modwall/deploy", {});
      const c = r.counts || {};
      toast(r.ok
        ? `部署完成：替换 ${c.replace || 0}、新增 ${c.create || 0}${c.switch ? `、换来源 ${c.switch}` : ""} 个文件`
        : `部署有失败项：${(r.failed || []).length} 个`, r.ok ? "ok" : "error");
      await this.load();
    } catch (e) {
      toast("部署失败：" + errText(e), "error");
      if (btn) { btn.disabled = false; btn.textContent = "部署修改"; }
    } finally { this._busy = false; }
  },

  async restore() {
    if (!confirm("把主 mod 恢复成「没有任何从 mod」的原始状态？\n（被覆盖的原文件从备份搬回，新增的删掉）")) return;
    try {
      const r = await API.post("/api/modwall/restore", {});
      toast(`已还原：搬回 ${r.restored || 0} 个、删除 ${r.deleted || 0} 个文件`,
            r.ok ? "ok" : "warn");
      await this.load();
    } catch (e) { toast("还原失败：" + errText(e), "error"); }
  },

  openMod(dir) {
    if (!dir) return;
    API.post("/api/reveal", { path: dir })
      .catch(e => toast("打不开文件夹：" + errText(e), "error"));
  },
  openSrc() {
    if (!this.modsDir) return;
    API.post("/api/reveal", { path: this.modsDir })
      .catch(e => toast("打不开文件夹：" + errText(e), "error"));
  },

  /** 拖入：复用 import.js 的目录树收集，落地走 `/api/modwall/from/import`。 */
  async handleDrop(snap) {
    let items = [];
    try { items = await Import.collectItems(snap); } catch (e) { items = []; }
    if (!items.length) {
      toast("没读到内容。文件夹拖拽需要桌面版；也可以先压成 .zip 再拖。", "warn");
      return;
    }
    const role = this.main ? "from" : "main";
    toast(`正在复制 ${items.length} 个文件…`, "ok");
    try {
      const fd = new FormData();
      const rel = [];
      items.forEach(it => {
        if (it && it.file) { fd.append("files", it.file, it.file.name); rel.push(it.path || it.file.name); }
        else { fd.append("files", it); rel.push(it.name); }
      });
      fd.append("rel_paths", JSON.stringify(rel));
      const r = await API.post(`/api/modwall/from/import?role=${role}`, fd, true);
      if (r && r.main) toast("主 mod 已设为：" + r.main, "ok");
      else toast("已添加进 Mods 并登记为从 mod", "ok");
      await this.load();
    } catch (e) { toast("复制失败：" + errText(e), "error"); }
  },
};
