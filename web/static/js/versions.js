// ===== 版本管理页（A 节）=====
// A1 双源版本识别 / A2 完整状态包 / A3 一键成套切换 / A4 出厂基线
// A6 模组层版本标记 / A11 切换差异清单 / A12 悬空引用 / A13 切换前自动存档
const Versions = {
  async load() {
    const page = document.getElementById("page-versions");
    if (!page) return;
    const tok = App.beginLoad("versions");    // 取消上一次 + 本次令牌（问题 1）
    App.beginPage(page, "正在读取版本信息…");   // 有内容就留着，别擦（见 App.beginPage）
    let v = null, packs = null;
    try { v = await API.version(tok.signal); } catch (e) { if (!App.loadAlive(tok)) return; }
    if (!App.loadAlive(tok)) return;
    if (!v || !v.configured) {
      page.innerHTML = `
        <div class="empty-state">
          <div class="icon">🧩</div>
          <div class="title">未配置游戏目录</div>
          <div class="desc">在设置里填「游戏目录」后，这里会显示当前版本、各模组所需版本，并可建档/切换</div>
          <button class="btn primary" onclick="Settings.open()">打开设置</button>
        </div>`;
      return;
    }
    try { packs = await API.statePacks(tok.signal); } catch (e) {}
    if (!App.loadAlive(tok)) return;
    this.version = v;
    this._packsResponse = packs;
    this._versionsDir = packs && packs.versions_dir;
    page.innerHTML = `
      <div class="toolbar">
        <button class="btn primary" id="btn-create-pack">＋ 建立当前版本档案</button>
        <button class="btn" id="btn-switch-pack">⟳ 切换版本档案…</button>
        <button class="btn" id="btn-import-release">📦 导入版本包…</button>
        <div class="spacer"></div>
        <button class="btn" id="btn-open-folder-versions">打开当前文件夹</button>
        <button class="btn" id="btn-refresh-versions">刷新</button>
      </div>
      <div class="scroll-area">
        ${this.renderVersionCard(v)}
        ${this.renderModTable(v)}
        ${this.renderPacks(packs)}
        ${this.renderHistoryPlaceholder()}
      </div>`;
    this.bind();
    this.loadHistory();
  },

  /** A1：双源版本。两个来源不一致时**必须**说明哪个为准、为什么。 */
  renderVersionCard(v) {
    const ver = v.version || {};
    const eff = ver.effective || "未知";
    const stale = ver.runtime_stale;
    const both = ver.runtime && ver.file;
    const conflict = both && ver.consistent === false;
    let sourceNote = "";
    if (stale) {
      sourceNote = `文件版本资源为 ${esc2(ver.file)}；日志里的 ${esc2(ver.runtime)} 是<b>过期记录</b>
        （日志时间早于三件套落地时间），因此以文件版本资源为准。`;
    } else if (conflict) {
      sourceNote = `两个来源<b>不一致</b>：文件版本资源 ${esc2(ver.file)} / 运行时自报 ${esc2(ver.runtime)}。
        以运行时自报为准（日志晚于文件落地）。`;
    } else if (ver.file && !ver.runtime) {
      sourceNote = "只有文件版本资源可读（还没有运行时日志）。";
    } else if (ver.runtime && !ver.file) {
      sourceNote = "只有运行时日志可读（读不到文件版本资源）。";
    } else if (!ver.file && !ver.runtime) {
      sourceNote = "两个来源都读不出 —— 请确认 D2RLoader.exe 与 logs/ 是否就位。";
    }
    const inUse = v.installed_pack;
    const placed = ver.loader_placed_at
      ? new Date(ver.loader_placed_at * 1000).toLocaleString("zh-CN") : "未知";
    const logAt = ver.runtime_log_at
      ? new Date(ver.runtime_log_at * 1000).toLocaleString("zh-CN") : "无日志";
    return `
      <div class="card version-card${stale || conflict ? " warn" : ""}">
        <div class="card-head">
          <div>
            <div class="card-title">当前安装的 loader 版本</div>
            <div class="version-big">${esc2(eff)}</div>
          </div>
          <div class="card-side">
            ${inUse ? `<span class="chip ok">已匹配到档案：${esc2(inUse.label || "")}</span>`
                    : `<span class="chip">当前状态未建档</span>`}
            ${v.game_running ? '<span class="chip warn">游戏运行中</span>' : ""}
          </div>
        </div>
        <div class="src-row">
          <div class="src"><span class="k">文件版本资源</span>
            <span class="v">${esc2(ver.file || "读不到")}</span></div>
          <div class="src"><span class="k">运行时日志自报</span>
            <span class="v">${esc2(ver.runtime || "读不到")}
              ${stale ? '<span class="chip-warn">已过期</span>' : ""}</span></div>
          <div class="src"><span class="k">三件套落地时间</span>
            <span class="v">${esc2(placed)}</span></div>
          <div class="src"><span class="k">最新日志时间</span>
            <span class="v">${esc2(logAt)}</span></div>
        </div>
        ${sourceNote ? `<div class="card-note">${sourceNote}</div>` : ""}
        ${(v.runtime_sources || []).length > 1 ? `<div class="card-note">
          运行时日志来自多个范围，取最新一条：
          ${v.runtime_sources.map(s => `${esc2(s.scope_label)}（${esc2(s.version || "-")}）`).join("、")}
        </div>` : ""}
        <div class="card-note dim">游戏目录：${esc2(v.game_dir || "-")}</div>
      </div>`;
  },

  /** A6：各模组声明的 loader 版本 vs 实际运行版本。 */
  renderModTable(v) {
    const mods = v.mod_versions || [];
    if (!mods.length) return "";
    const badge = (m) => {
      if (m.status === "match") return '<span class="chip ok">版本匹配</span>';
      if (m.status === "mismatch") return '<span class="chip bad">版本不一致</span>';
      if (m.status === "undeclared") return '<span class="chip">未声明所需版本</span>';
      return '<span class="chip">无法比对</span>';
    };
    const rows = mods.map(m => `<tr class="${m.status === "mismatch" ? "row-bad" : ""}">
        <td>${esc2(m.scope_label)}</td>
        <td>${esc2(m.mod_version || "-")}</td>
        <td>${m.declared ? esc2(m.declared) : "—"}</td>
        <td>${esc2(m.running || "-")}</td>
        <td>${badge(m)}<div class="cell-note">${esc2(m.msg || "")}</div></td>
      </tr>`).join("");
    const bad = v.mismatched_mods || [];
    return `
      <div class="card">
        <div class="card-head">
          <div class="card-title">各模组所需的 loader 版本（A6）</div>
          ${bad.length ? `<span class="chip bad">${bad.length} 个模组与实际版本不一致</span>` : ""}
        </div>
        <table class="mini-table">
          <thead><tr><th>模组</th><th>模组版本</th><th>声明所需</th><th>实际运行</th><th>判定</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
        ${bad.length ? `<div class="card-note">
          ⚠ 这些模组的插件 API 与实际 loader 版本不匹配，仍可能被拒绝加载
          （日志里会有 <code>plugin refused</code>）。切换版本时建议连插件一起成套切换。
        </div>` : ""}
      </div>`;
  },

  renderPacks(d) {
    if (!d) { this._all = []; return ""; }
    const packs = d.packs || [];
    const autos = d.auto || [];
    // H2：统一下标空间 —— 手动档案 idx = i，自动存档 idx = packs.length + i
    this._all = [...packs, ...autos];
    this._versionsDir = d.versions_dir || this._versionsDir;
    const card = (p, idx, isAuto) => {
      const t = p.totals || {};
      const mb = t.bytes ? (t.bytes / 1048576).toFixed(1) : "?";
      const ver = (p.version || {}).effective || p.label || "未知";
      const badLabel = p.label_ok === false;
      return `<div class="pack-card${p.in_use ? " in-use" : ""}">
        <div class="pack-head">
          <div>
            <div class="pack-title">${esc2(ver)}
              ${p.in_use ? '<span class="chip ok">当前使用中</span>' : ""}
              ${p.kind === "loader" ? '<span class="chip">仅三件套</span>' : ""}
              ${isAuto ? '<span class="chip">自动存档</span>' : ""}
              ${badLabel ? '<span class="chip bad">名称异常</span>' : ""}
            </div>
            <div class="pack-meta">
              ${mb} MB · ${t.files || 0} 文件 · 插件 ${p.plugin_enabled || 0}/${p.plugin_total || 0}
              · ${p.scope_count || 0} 个范围 · ${esc2(p.created_at || "")}
            </div>
            ${p.note ? `<div class="pack-note">${esc2(p.note)}</div>` : ""}
            ${badLabel ? `<div class="pack-note warn">
              名称问题：${esc2(p.label_issue || "")}（可点「改名」修复）</div>` : ""}
            ${(p.errors || []).length ? `<div class="pack-note warn">
              ${p.errors.length} 个文件复制时出错</div>` : ""}
          </div>
          <div class="pack-actions">
            <button class="btn" onclick="Versions.detail(${idx})">详情/校验</button>
            <button class="btn" onclick="Versions.noteFlow(${idx})">改备注</button>
            ${badLabel ? `<button class="btn" onclick="Versions.renameFlow(${idx})">改名</button>` : ""}
            ${isAuto ? "" : `<button class="btn primary"
              onclick="Versions.switchFlowByIndex(${idx})">切换到此版本</button>`}
            <button class="btn danger" onclick="Versions.remove(${idx})">删除</button>
          </div>
        </div>
      </div>`;
    };
    return `
      <div class="card">
        <div class="card-head">
          <div class="card-title">版本档案（${packs.length}）</div>
          <span class="card-note dim">一份档案 ＝ 三件套 ＋ 各范围配置层（含插件），成套切换</span>
        </div>
        ${packs.length ? packs.map((p, i) => card(p, i, false)).join("")
          : '<div class="empty-state sm"><div class="title">还没有版本档案</div><div class="desc">点「建立当前版本档案」把现在这套完整存下来</div></div>'}
      </div>
      ${autos.length ? `
      <div class="card">
        <div class="card-head"><div class="card-title">切换前自动存档（A13，${autos.length}）</div></div>
        <div class="card-note dim">每次切换/还原前都会自动存一份当时状态，出问题可回退。</div>
        ${autos.slice(0, 5).map((p, i) => card(p, packs.length + i, true)).join("")}
      </div>` : ""}`;
  },

  renderHistoryPlaceholder() {
    return `<div class="card" id="history-card">
      <div class="card-head"><div class="card-title">操作历史</div></div>
      <div class="loading-state sm"><div class="spinner"></div></div>
    </div>`;
  },

  async loadHistory() {
    const el = document.getElementById("history-card");
    if (!el) return;
    let h = [];
    try { h = (await API.history(30)).history || []; } catch (e) {}
    const name = { "switch-version": "切换版本", "restore-snapshot": "还原快照" };
    el.innerHTML = `
      <div class="card-head"><div class="card-title">操作历史（最近 ${h.length} 条）</div></div>
      ${h.length ? `<table class="mini-table">
        <thead><tr><th>时间</th><th>动作</th><th>对象</th><th>结果</th></tr></thead>
        <tbody>${h.map(x => `<tr>
          <td>${esc2(x.at || "")}</td>
          <td>${esc2(name[x.action] || x.action || "")}</td>
          <td>${esc2(x.label || x.scope || x.pack || "")}</td>
          <td>${x.ok ? '<span class="chip ok">成功</span>' : '<span class="chip bad">有错误</span>'}</td>
        </tr>`).join("")}</tbody></table>`
      : '<div class="card-note dim">还没有操作记录。</div>'}`;
  },

  bind() {
    document.getElementById("btn-refresh-versions")?.addEventListener("click",
      () => App.refreshWithFeedback({btnId: "btn-refresh-versions", loader: () => this.load(), listSel: "#page-versions .pack-card", unit: "个档案"}));
    document.getElementById("btn-create-pack")?.addEventListener("click", () => this.createFlow());
    document.getElementById("btn-switch-pack")?.addEventListener("click", () => this.switchFlow());
    document.getElementById("btn-import-release")?.addEventListener("click", () => Import.open());
    document.getElementById("btn-open-folder-versions")?.addEventListener("click", () => this.openFolder());
  },

  /** H4：打开版本档案目录（数据目录下的 versions/）。 */
  async openFolder() {
    let dir = this._versionsDir;
    if (!dir) {
      try { const d = await API.statePacks(); dir = d.versions_dir; } catch (e) {}
    }
    if (!dir) { toast("无法确定版本档案目录", "error"); return; }
    await OpenFolder.open(dir);
  },

  /** H8 薄封装：按下标取真实路径与类型再切换（路径不进内联事件属性；kind 供 I4 用）。 */
  async switchFlowByIndex(idx) {
    const p = (this._all || [])[idx];
    if (!p) { toast("档案不存在（列表可能已刷新）", "error"); return; }
    await this.switchFlow(p.path, p.kind);
  },

  /** H8：坏名字档案的改名入口。 */
  renameFlow(idx) {
    const p = (this._all || [])[idx];
    if (!p) { toast("档案不存在（列表可能已刷新）", "error"); return; }
    this._renameIndex = idx;
    showModal(`
      <div class="modal-title">档案改名</div>
      <div class="modal-body">
        <div class="modal-field">
          <label>新名称</label>
          <input type="text" id="pack-rename-label" value="${esc2(p.label || "")}">
          ${p.label_issue ? `<div class="modal-hint warn">当前名称问题：${esc2(p.label_issue)}</div>` : ""}
          <div class="modal-hint">改名会同步重命名档案目录与 manifest，不会影响游戏目录里的文件。</div>
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn primary" onclick="Versions.doRename()">保存</button>
      </div>
    `);
    setTimeout(() => document.getElementById("pack-rename-label")?.focus(), 50);
  },

  async doRename() {
    const idx = this._renameIndex;
    const p = (this._all || [])[idx];
    const el = document.getElementById("pack-rename-label");
    const label = el ? el.value.trim() : "";
    if (!p) { closeModal(); return; }
    if (!label) { toast("名称不能为空", "error"); return; }
    closeModal();
    try {
      await API.renamePack(p.path, label);
      await this.load();
      toast("已改名", "ok");
    } catch (e) { toast("改名失败：" + errText(e), "error"); }
  },

  // ---- I3：档案备注（独立字段，允许空＝清除；与「改名」互不影响）----
  /** 按下标打设备注编辑弹窗（路径不进内联事件属性）。 */
  noteFlow(idx) {
    const p = (this._all || [])[idx];
    if (!p) { toast("档案不存在（列表可能已刷新）", "error"); return; }
    this._noteIndex = idx;
    showModal(`
      <div class="modal-title">改档案备注</div>
      <div class="modal-body">
        <div class="modal-field">
          <label>备注（可选）</label>
          <input type="text" id="pack-note-input" value="${esc2(p.note || "")}">
          <div class="modal-hint">留空并保存 = 清除备注；不影响版本名（改名是另一个按钮）。</div>
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn primary" onclick="Versions.doNote()">保存</button>
      </div>
    `);
    setTimeout(() => document.getElementById("pack-note-input")?.focus(), 50);
  },

  async doNote() {
    const idx = this._noteIndex;
    const p = (this._all || [])[idx];
    const el = document.getElementById("pack-note-input");
    const note = el ? el.value.trim() : "";
    closeModal();
    if (!p) return;
    try {
      await API.setPackNote(p.path, note);
      await this.load();                 // 刷新后卡片/详情同步显示
      toast(note ? "已保存备注" : "已清除备注", "ok");
    } catch (e) { toast("保存备注失败：" + errText(e), "error"); }
  },

  // ---- 建档（A2）----
  async createFlow() {
    const scopeRows = (App.scopes || []).map(s => `<label class="chk">
        <input type="checkbox" class="pack-scope" value="${esc2(s.key)}" checked>
        ${esc2(s.label)}
        <span class="chk-note">${s.plugin_total} 插件${s.is_global ? " · 所有模组共用" : ""}</span>
      </label>`).join("");
    const sizeHint = await this.estimateSize();
    showModal(`
      <div class="modal-title">建立当前版本档案</div>
      <div class="modal-body">
        <div class="modal-field">
          <label>版本号（留空则用识别出的当前版本）</label>
          <input type="text" id="pack-label" value="${esc2(((this.version || {}).version || {}).effective || "")}">
        </div>
        <div class="modal-field">
          <label>包含哪些作用范围</label>
          <div class="chk-list">${scopeRows}</div>
          <div class="modal-hint">
            档案 ＝ 三件套（exe/dll/mpq）＋ 勾选范围内的 <code>config/</code>
            <code>plugins/</code> <code>patches/</code> <code>metadata.json</code>。
            自动排除 data/logs/crashes 与 .bak 备份。${sizeHint}
          </div>
        </div>
        <div class="modal-field">
          <label>备注（可选）</label>
          <input type="text" id="pack-note" placeholder="例如：切到 1.3.1 之前的稳定状态">
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn primary" onclick="Versions.doCreate()">开始建档</button>
      </div>
    `, true);
  },

  async estimateSize() {
    try {
      const d = await API.files(scopeQuery());
      return "";
    } catch (e) { return ""; }
  },

  async doCreate() {
    const label = (document.getElementById("pack-label").value || "").trim();
    const note = (document.getElementById("pack-note").value || "").trim();
    const keys = Array.from(document.querySelectorAll(".pack-scope:checked"))
      .map(c => c.value);
    if (!keys.length) { toast("至少选一个作用范围", "error"); return; }
    showModal(`<div class="modal-title">正在建档…</div>
      <div class="modal-body"><div class="loading-state"><div class="spinner"></div>
      <div class="title">正在复制文件（一套完整状态约 100M，请稍等）…</div></div></div>`, true);
    try {
      const r = await API.createPack({label: label || null, note: note || null, scope_keys: keys});
      const m = r.manifest || {};
      const t = m.totals || {};
      showModal(`
        <div class="modal-title">建档完成</div>
        <div class="modal-body">
          <div class="plan-block">
            <div class="plan-title">${esc2(m.label || "")}</div>
            <div class="plan-msg">${t.files || 0} 个文件 · ${((t.bytes || 0) / 1048576).toFixed(1)} MB
              · ${(m.scopes ? Object.keys(m.scopes).length : 0)} 个范围</div>
            ${(m.errors || []).length ? `<div class="plan-msg warn">
              ${m.errors.length} 个文件复制失败（见档案 manifest 的 errors）</div>` : ""}
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn primary" onclick="closeModal(); Versions.load()">完成</button>
        </div>
      `, true);
    } catch (e) {
      showModal(`<div class="modal-title">建档失败</div>
        <div class="confirm-msg">${esc2(errText(e))}</div>
        <div class="modal-footer"><button class="btn primary" onclick="closeModal()">关闭</button></div>`);
    }
  },

  // ---- 切换（A3/A11/A12/A13）----
  async switchFlow(packPath, kind) {
    let d;
    try { d = await API.statePacks(); } catch (e) {}
    const packs = (d && d.packs) || [];
    if (!packPath) {
      if (!packs.length) { toast("还没有版本档案，请先建立一份", "error"); return; }
      const opts = packs.map(p => `<option value="${esc2(p.path)}">
          ${esc2((p.version || {}).effective || p.label)} · ${esc2(p.created_at || "")}
          ${p.in_use ? "（当前使用中）" : ""}</option>`).join("");
      showModal(`
        <div class="modal-title">切换到哪个版本档案</div>
        <div class="modal-body">
          <div class="modal-field">
            <label>目标档案</label>
            <select id="switch-pack-sel" style="width:100%">${opts}</select>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" onclick="closeModal()">取消</button>
          <button class="btn primary" onclick="Versions.switchFlow(
            document.getElementById('switch-pack-sel').value)">下一步</button>
        </div>
      `);
      return;
    }
    // 从下拉进来时未带 kind：按路径找回档案类型（仅三件套档案必须传 scope_keys=[]）
    if (kind === undefined) {
      const found = packs.find(p => p.path === packPath);
      kind = found ? found.kind : undefined;
    }
    await this.planSwitch(packPath, kind);
  },

  /** 先预演：算出差异清单 + 悬空引用，让用户看清再决定。此步不改动任何文件。 */
  async planSwitch(packPath, kind) {
    showModal(`<div class="modal-title">正在计算差异…</div>
      <div class="modal-body"><div class="loading-state"><div class="spinner"></div>
      <div class="title">正在比对各文件指纹…</div></div></div>`, true);
    let plan;
    try {
      const restoreLoader = true;
      // ★ 仅三件套档案：预演即强制「一个范围都不动」（与 doSwitch 的 scope_keys=[] 一致）
      const scopeKeys = (kind === "loader") ? [] : undefined;
      plan = await API.planSwitch(packPath, scopeKeys, restoreLoader);
    } catch (e) {
      showModal(`<div class="modal-title">无法切换</div>
        <div class="confirm-msg">${esc2(errText(e))}</div>
        <div class="modal-footer"><button class="btn primary" onclick="closeModal()">关闭</button></div>`);
      return;
    }
    this.pendingSwitch = {path: packPath, kind: kind, plan};
    const diff = plan.diff || {};
    const lt = diff.totals || {};
    const m = plan.manifest || {};
    const isLoader = kind === "loader";

    const scopeBlocks = Object.keys(diff.scopes || {}).map(k => {
      const s = diff.scopes[k];
      const part = (arr, cls, tag) => arr.length
        ? `<div class="diff-part ${cls}"><b>${tag} ${arr.length}</b>
             <div class="diff-list">${arr.slice(0, 40).map(x => esc2(x)).join("<br>")}
             ${arr.length > 40 ? `<br>…还有 ${arr.length - 40} 项` : ""}</div></div>` : "";
      return `<div class="diff-scope">
        <div class="diff-scope-head">${esc2(s.label || k)}${s.present ? "" : "（当前不存在，会被重建）"}</div>
        ${part(s.added, "add", "将补回")}
        ${part(s.changed, "chg", "将覆盖")}
        ${part(s.removed, "del", "将移除")}
        ${!s.added.length && !s.changed.length && !s.removed.length
          ? '<div class="diff-same">与档案一致，无需改动</div>' : ""}
      </div>`;
    }).join("");

    const dl = plan.dangling || {};
    const dkeys = Object.keys(dl);
    const danglingHtml = dkeys.length ? `<div class="notice warn">
      <div class="notice-title">⚠ 切换后会有失效引用（A12）</div>
      <div class="notice-body">${dkeys.map(k => {
        const x = dl[k];
        if (x.error) return `• ${esc2(k)}：检查失败（${esc2(x.error)}）`;
        const lo = (x.load_order && x.load_order.dangling) || [];
        const bi = (x.bindings && x.bindings.dangling) || [];
        const items = [];
        lo.forEach(v => items.push(`load_order 指向 <code>${esc2(v)}</code>`));
        bi.forEach(v => items.push(`按键 <code>${esc2(v)}</code>`));
        return `• <b>${esc2(k)}</b>：${items.join("；")}`;
      }).join("<br>")}</div>
      <div class="notice-hint">含义：目标档案的配置里引用了那次建档时不存在的插件 ——
        游戏里对应的功能/按键会失效。装回对应插件即可。</div>
    </div>` : "";

    showModal(`
      <div class="modal-title">切换前确认：${esc2(m.label || "")}</div>
      <div class="modal-body">
        ${isLoader ? `<div class="notice info">
          <div class="notice-title">该档案仅含三件套</div>
          <div class="notice-body">只替换 D2RLoader.exe / D2RCore.dll / d2rloader.mpq，
            不碰任何配置与插件。</div>
        </div>` : ""}
        <div class="notice info">
          <div class="notice-title">将要发生什么</div>
          <div class="notice-body">
            ① 先把<b>当前整套</b>自动存为一份档案（标记「自动·切换前」）—— 出问题可一键回退；<br>
            ② 替换三件套（D2RLoader.exe / D2RCore.dll / d2rloader.mpq）与各范围的配置层（含插件）；<br>
            ③ 切换前会把将被覆盖的文件归档到 <code>backups\\</code>。
          </div>
          ${plan.game_running ? `<div class="notice-title warn">⚠ 检测到游戏正在运行，切换会被阻止，请先退出游戏</div>` : ""}
        </div>
        <div class="diff-total">
          合计：补回 ${lt.added || 0} · 覆盖 ${lt.changed || 0} · 移除 ${lt.removed || 0}
          （约 ${((lt.bytes_in || 0) / 1048576).toFixed(1)} MB 写入）
        </div>
        <div class="diff-scroll">
          <div class="diff-scope">
            <div class="diff-scope-head">三件套</div>
            ${["added", "changed", "removed"].map(x =>
              (diff.loader && diff.loader[x] || []).length
                ? `<div class="diff-part"><b>${x === "added" ? "将补回" : x === "changed" ? "将覆盖" : "将移除"}
                   ${diff.loader[x].length}</b><div class="diff-list">${diff.loader[x].map(esc2).join("<br>")}</div></div>`
                : "").join("") || '<div class="diff-same">与档案一致</div>'}
          </div>
          ${scopeBlocks || '<div class="diff-same">没有可切换的范围</div>'}
        </div>
        ${danglingHtml}
        ${isLoader ? "" : `<div class="modal-field adv-box">
          <label class="chk">
            <input type="checkbox" id="adv-only-exe">
            只换三件套，不换插件（高级选项）
          </label>
          <div class="modal-hint">
            ⚠ 默认<b>不勾选</b>：插件与 loader 版本强耦合（API 分代际），只换 exe 会出现
            「dll 是旧版、loader 是新版」的错配，导致插件被拒绝加载。只在明确知道插件跨版本兼容时才勾。
          </div>
        </div>`}
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消（不写任何文件）</button>
        <button class="btn primary" onclick="Versions.doSwitch()">确认切换</button>
      </div>
    `, true);
  },

  async doSwitch() {
    const pend = this.pendingSwitch;
    if (!pend) return;
    const onlyExe = document.getElementById("adv-only-exe");
    // ★ 仅三件套档案：强制「一个范围都不动」（scope_keys=[]）；否则按高级选项决定
    const scopeKeys = (pend.kind === "loader")
      ? []
      : (onlyExe && onlyExe.checked ? [] : undefined);
    showModal(`<div class="modal-title">正在切换…</div>
      <div class="modal-body"><div class="loading-state"><div class="spinner"></div>
      <div class="title">先自动存档，再成套替换；请勿关闭窗口…</div></div></div>`, true);
    let r;
    try {
      r = await API.switchPack(pend.path, scopeKeys, true);
    } catch (e) {
      showModal(`<div class="modal-title">切换失败</div>
        <div class="confirm-msg">${esc2(errText(e))}</div>
        <div class="modal-footer"><button class="btn primary" onclick="closeModal()">关闭</button></div>`);
      return;
    }
    const steps = (r.steps || []);
    const auto = steps.find(s => s.step === "auto-backup");
    const scopes = steps.filter(s => s.step === "restore-scope");
    showModal(`
      <div class="modal-title">${r.ok ? "切换完成" : "切换未完全成功"}</div>
      <div class="modal-body">
        ${auto ? `<div class="notice info">
          <div class="notice-title">A13：切换前已自动存档</div>
          <div class="notice-body">${esc2(auto.label || "")} → <code>${esc2(auto.dir_name || "")}</code></div>
        </div>` : ""}
        <div class="plan-block">
          <div class="plan-title">各范围结果</div>
          ${scopes.map(s => `<div class="plan-msg">${esc2(s.scope)}：
            恢复 ${s.restored} 个文件，移除 ${s.removed} 个，
            ${s.verified ? '<span class="chip ok">已逐文件校验</span>'
                         : '<span class="chip bad">校验未通过</span>'}</div>`).join("")
            || '<div class="plan-msg">（本次没有改动任何范围）</div>'}
        </div>
        ${(r.errors || []).length ? `<div class="plan-block error">
          <div class="plan-title">错误</div>
          <div class="plan-msg">${r.errors.map(e2 => esc2(String(e2))).join("<br>")}</div>
        </div>` : ""}
        ${r.backup_root ? `<div class="card-note dim">被覆盖的旧文件已归档到：${esc2(r.backup_root)}</div>` : ""}
        ${r.aborted ? `<div class="plan-msg warn">自动存档失败，已中止，<b>未改动任何文件</b>。</div>` : ""}
      </div>
      <div class="modal-footer">
        <button class="btn primary" onclick="closeModal(); Versions.load(); Plugins.load()">完成</button>
      </div>
    `, true);
  },

  async detail(idx) {
    const pack = (this._all || [])[idx];
    if (!pack) { toast("档案不存在（列表可能已刷新）", "error"); return; }
    let d;
    try { d = await API.packDetail(pack.path); }
    catch (e) { toast("读取档案失败：" + errText(e), "error"); return; }
    const m = d.manifest || {};
    const v = d.verify || {};
    const t = m.totals || {};
    const scopes = m.scopes || {};
    const bad = (v.missing || []).length + (v.hash_mismatch || []).length
      + (v.size_mismatch || []).length;
    showModal(`
      <div class="modal-title">档案详情：${esc2(m.label || "")}</div>
      <div class="modal-body">
        <div class="notice ${bad ? "warn" : "info"}">
          <div class="notice-title">内容校验：${bad ? `${bad} 项异常` : "全部一致（逐文件哈希比对通过）"}</div>
          ${bad ? `<div class="notice-body">
            缺失 ${(v.missing || []).length} · 大小不符 ${(v.size_mismatch || []).length}
            · 哈希不符 ${(v.hash_mismatch || []).length}</div>
            <div class="notice-hint">${(v.missing || []).slice(0, 20).map(esc2).join("<br>")}</div>` : ""}
        </div>
        <div class="src-row">
          <div class="src"><span class="k">建档时间</span><span class="v">${esc2(m.created_at || "")}</span></div>
          <div class="src"><span class="k">文件数</span><span class="v">${t.files || 0}</span></div>
          <div class="src"><span class="k">体积</span><span class="v">${((t.bytes || 0) / 1048576).toFixed(1)} MB</span></div>
          <div class="src"><span class="k">来源游戏目录</span><span class="v">${esc2(m.game_dir || "")}</span></div>
        </div>
        <table class="mini-table">
          <thead><tr><th>范围</th><th>文件</th><th>体积</th><th>插件（启用/总）</th><th>来源路径</th></tr></thead>
          <tbody>${Object.keys(scopes).map(k => {
            const s = scopes[k];
            return `<tr><td>${esc2(s.label || k)}</td><td>${s.files || 0}</td>
              <td>${((s.bytes || 0) / 1048576).toFixed(1)} MB</td>
              <td>${s.plugin_enabled || 0}/${s.plugin_total || 0}</td>
              <td class="path-cell" title="${esc2(s.path || "")}">${esc2(s.path || "")}</td></tr>`;
          }).join("")}</tbody>
        </table>
        ${m.note ? `<div class="card-note">备注：${esc2(m.note)}</div>` : ""}
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal(); Versions.noteFlow(${idx})">改备注</button>
        <button class="btn" onclick="closeModal()">关闭</button>
        <button class="btn primary" onclick="closeModal(); Versions.switchFlowByIndex(${idx})">切换到此版本</button>
      </div>
    `, true);
  },

  async remove(idx) {
    const pack = (this._all || [])[idx];
    if (!pack) { toast("档案不存在（列表可能已刷新）", "error"); return; }
    if (!await confirmDialog("删除档案",
        "删除后这份版本档案就没了（不影响游戏目录里的文件）。确定删除？")) return;
    try {
      await API.deletePack(pack.path);
      await this.load();
      toast("已删除档案", "ok");
    } catch (e) { toast("删除失败：" + errText(e), "error"); }
  },
};

window.Versions = Versions;
