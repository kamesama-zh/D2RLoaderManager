/* 「环境档案」页（2026-10-31）—— 合并原「版本管理」与「快照」两个页面。
 *
 * ## 为什么能合
 *
 * 两者**后端早就是同一套存储**（configview/statepack.py）：共用 `_copy_scope` /
 * `_write_manifest` / `verify_pack`、同一个 manifest schema，只是 kind 不同。
 * 连用户动作都是一回事 —— 「切换」与「还原」实测是同一个 `restore_pack()` 的两个
 * 名字，差别只是要不要连三件套一起还。
 *
 * ## 这一页做什么
 *
 * 一页列表 + 一套动作（新建 / 应用 / 详情 / 改名 / 备注 / 删除），
 * 按 kind 分成「完整环境 / 单范围快照 / 自动存档」三组；全部走合并端点
 * `/api/packs/*`（7 个），不再直接碰旧的 13 个端点。
 *
 * ## 两条不能省的约定（都踩过）
 *
 * · 加载必须走 `App.beginLoad()` / `App.loadAlive(tok)` 令牌 —— 切页后旧结果
 *   不许写 DOM（否则切回来会闪一下旧数据、甚至在别的页面上覆盖内容）；
 * · 列表条目用**下标**寻址（`this._all`），不要在 onclick 里传路径 ——
 *   Windows 路径含反斜杠，塞进 HTML 属性里极易出错（模组页当初就为这个改成下标）。
 */
const Packs = {
  data: null,
  _all: [],
  filter: "",
  scope: null,
  collapsed: {},

  // ------------------------------------------------------------ 加载与渲染

  async load() {
    const page = document.getElementById("page-packs");
    if (!page) return;
    const tok = App.beginLoad("packs");
    if (!page.innerHTML) {
      page.innerHTML = '<div class="loading">正在读取档案…</div>';
    }
    try {
      const d = await API.packs(this.scope, tok.signal);
      if (!App.loadAlive(tok)) return;
      this.data = d || {};
      this.render();
    } catch (e) {
      if (App.isAbort(e)) return;
      if (!App.loadAlive(tok)) return;
      page.innerHTML = '<div class="empty-state">'
        + '<div class="title">读取档案失败</div>'
        + '<div class="desc">' + esc2(errText(e)) + '</div>'
        + '<button class="btn" onclick="Packs.load()">重试</button></div>';
    }
  },

  /** 刷新：走统一的 App.refreshWithFeedback —— 内容没变时也要明确说「没有变化」。 */
  refresh() {
    return App.refreshWithFeedback({
      btnId: "packs-btn-refresh",
      loader: () => this.load(),
      listSel: "#page-packs .pack-card",
      unit: "份档案",
    });
  },

  render() {
    const page = document.getElementById("page-packs");
    if (!page) return;
    const d = this.data || {};
    const all = d.packs || [];
    this._all = all;
    const counts = d.counts || {};
    const kw = (this.filter || "").trim().toLowerCase();
    const hit = (p) => !kw || [p.label, p.note, p.scope_key, p.dir_name]
      .filter(Boolean).join(" ").toLowerCase().indexOf(kw) >= 0;

    const full = all.filter(p => (p.kind === "state" || p.kind === "loader") && hit(p));
    const snap = all.filter(p => p.kind === "snapshot" && hit(p));
    const auto = all.filter(p => p.kind === "auto" && hit(p));

    page.innerHTML = `
      <div class="toolbar toolbar-packs">
        <input id="packs-search" type="search" class="packs-search"
               placeholder="搜索名称 / 备注 / 范围…" value="${esc2(this.filter)}">
        <button class="btn primary" onclick="Packs.createFlow()">＋ 新建档案</button>
        <button class="btn" id="packs-btn-refresh" onclick="Packs.refresh()">↻ 刷新</button>
        <button class="btn" onclick="Packs.openFolder()">打开文件夹</button>
        <span class="packs-gap"></span>
        <span class="packs-count">共 ${all.length} 份 · 完整 ${counts.full || 0}
          · 快照 ${counts.snapshot || 0} · 自动 ${counts.auto || 0}</span>
      </div>
      <div class="packs-groups">
        ${(!all.length && !kw) ? `
        <!-- ★ 2026-10-31（UI 审核 #38）：一份档案都没有时，先给**一条**合并引导，
             而不是让三个空组各占一张大卡、每张一句"还没有…"。
             组标题仍照常显示（空组只留一行，见 _group）—— 这样"有哪三类"
             这个信息不丢，但不再占满首屏。 -->
        <div class="empty-state sm packs-empty">
          <div class="icon">🗂</div>
          <div class="title">还没有任何档案</div>
          <div class="desc">档案 = 某一刻的三件套 + 各范围配置层的快照。
            应用后可以成套切回，也可以只还原某一个范围。</div>
          <button class="btn primary" onclick="Packs.createFlow()">＋ 新建第一份档案</button>
        </div>` : ""}
        ${this._group("完整环境", full, "state", false,
          "一份档案 = 三件套 + 各范围的配置层（含插件）；应用时成套切换")}
        ${this._group("单范围快照", snap, "snapshot", false,
          "只含某一个范围的配置层；应用时只还原那一个范围，不动三件套")}
        ${this._group("自动存档", auto, "auto", true,
          "每次应用前都会自动存一份当时状态，出问题可回退到这里")}
      </div>
    `;
    this.bind();
  },

  _group(title, list, kind, startCollapsed, note) {
    // ★ 2026-10-31（UI 审核 #38）：**空组不再画大空态卡片**。
    //   以前三类全空时是"三张大卡占满首屏，每张只有一句还没有…"，
    //   用户还得往下滚才看得到别的东西。现在空组只留一行标题（约 44px）：
    //   ① 空组强制收折，body 不渲染；
    //   ② 空组**不给折叠按钮**（给了也点不开 → 死按钮），改成一个静态点；
    //   ③ 空组把"该怎么开始"写在右侧小字里，比一整块空态更省地方。
    const empty = !list.length;
    const isCollapsed = empty
      ? true
      : (this.collapsed[kind] === undefined ? startCollapsed : !!this.collapsed[kind]);
    const arrow = isCollapsed ? "▸" : "▾";
    const body = isCollapsed ? "" : list.map(p => this._card(p)).join("");
    const head = empty
      ? '<span class="packs-sec-dot" title="这一类还没有档案">·</span>'
      : `<button class="packs-sec-toggle" title="折叠 / 展开"
                 onclick="Packs.toggleGroup('${kind}')">${arrow}</button>`;
    const noteTxt = empty ? "还没有 —— 点上方「＋ 新建档案」" : note;
    return `<div class="card packs-group${empty ? " is-empty" : ""}">
      <div class="card-head">
        <div class="card-title">
          ${head}
          ${title}（${list.length}）
        </div>
        <span class="card-note dim">${noteTxt}</span>
      </div>
      ${body}
    </div>`;
  },

  _card(p) {
    const idx = this._all.indexOf(p);
    const t = p.totals || {};
    const mb = t.bytes ? (t.bytes / 1048576).toFixed(1) : "?";
    const name = p.label || p.dir_name || "未命名";
    const isAuto = p.kind === "auto";
    const chips = [
      p.in_use ? '<span class="chip ok">当前使用中</span>' : "",
      p.kind === "loader" ? '<span class="chip">仅三件套</span>' : "",
      p.kind === "snapshot"
        ? '<span class="chip">快照 · ' + esc2(p.scope_key || "全局") + "</span>" : "",
      isAuto ? '<span class="chip">自动存档</span>' : "",
      p.label_ok === false ? '<span class="chip bad">名称异常</span>' : "",
    ].join("");
    const warn = p.label_ok === false
      ? '<div class="pack-note warn">名称问题：' + esc2(p.label_issue || "")
        + '（可点「改名」修复）</div>' : "";
    // 自动存档不给「应用」：它是"出事之后回退"的入口，主要用来查看/删除，
    // 真要用它回退，用户该去应用那条真正的档案（旧版也是这么处理的）。
    const applyBtn = isAuto ? ""
      : '<button class="btn primary" onclick="Packs.applyFlow(' + idx + ')">应用</button>';
    return `<div class="pack-card${p.in_use ? " in-use" : ""}">
      <div class="pack-head">
        <div>
          <div class="pack-title">${esc2(name)}${chips}</div>
          <div class="pack-meta">${mb} MB · ${t.files || 0} 文件
            · 插件 ${p.plugin_enabled || 0}/${p.plugin_total || 0}
            · ${esc2(p.created_at || "")}</div>
          ${p.note ? '<div class="pack-note">' + esc2(p.note) + "</div>" : ""}
          ${warn}
        </div>
        <div class="pack-actions">
          <button class="btn" onclick="Packs.detail(${idx})">详情/校验</button>
          ${applyBtn}
          <button class="btn" onclick="Packs.renameFlow(${idx})">改名</button>
          <button class="btn" onclick="Packs.noteFlow(${idx})">改备注</button>
          <button class="btn danger" onclick="Packs.remove(${idx})">删除</button>
        </div>
      </div>
    </div>`;
  },

  bind() {
    const s = document.getElementById("packs-search");
    if (!s) return;
    s.addEventListener("input", () => {
      this.filter = s.value;
      const pos = s.selectionStart;
      this.render();
      // 重渲染会换掉节点 → 手动把焦点与光标放回去，否则打一个字就丢焦点
      const s2 = document.getElementById("packs-search");
      if (s2) {
        s2.focus();
        try { s2.setSelectionRange(pos, pos); } catch (e) { /* 忽略 */ }
      }
    });
  },

  toggleGroup(kind) {
    this.collapsed[kind] = !this.collapsed[kind];
    this.render();
  },

  // ------------------------------------------------------------ 新建

  createFlow() {
    const scopes = (this.data || {}).scopes || [];
    if (!scopes.length) {
      toast("还没有可用的作用范围 —— 先在设置里配好游戏目录", "warn");
      return;
    }
    const opts = scopes.map(s => '<option value="' + esc2(s.key) + '">'
      + esc2(s.key) + "（" + (s.plugin_total || 0) + " 个插件）</option>").join("");
    showModal(`
      <div class="modal-title">新建档案</div>
      <label class="modal-field"><span>类型</span>
        <select id="packs-mode" onchange="Packs.syncMode()">
          <option value="full">完整环境（三件套 + 全部范围的配置层）</option>
          <option value="scope">单范围快照（只含一个范围）</option>
        </select></label>
      <label class="modal-field" id="packs-scope-row" style="display:none"><span>范围</span>
        <select id="packs-scope">${opts}</select></label>
      <label class="modal-field"><span>名称</span>
        <input id="packs-label" placeholder="留空则自动命名"></label>
      <label class="modal-field"><span>备注</span>
        <input id="packs-note" placeholder="例如：换字体之前"></label>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn primary" onclick="Packs.doCreate()">建立</button>
      </div>`);
  },

  syncMode() {
    const m = document.getElementById("packs-mode");
    const row = document.getElementById("packs-scope-row");
    if (m && row) row.style.display = (m.value === "scope") ? "" : "none";
  },

  async doCreate() {
    const modeEl = document.getElementById("packs-mode");
    const labelEl = document.getElementById("packs-label");
    const noteEl = document.getElementById("packs-note");
    const scopeEl = document.getElementById("packs-scope");
    const mode = (modeEl && modeEl.value) || "full";
    const body = {
      mode: mode,
      label: (labelEl && labelEl.value.trim()) || null,
      note: (noteEl && noteEl.value.trim()) || null,
    };
    if (mode === "scope") body.scope = (scopeEl && scopeEl.value) || null;
    try {
      await API.packsCreate(body);
      closeModal();
      toast(mode === "scope" ? "快照已建立" : "档案已建立", "ok");
      await this.load();
    } catch (e) {
      toast("建立失败：" + errText(e), "error");
    }
  },

  // ------------------------------------------------------------ 应用（切换 / 还原）

  async applyFlow(idx) {
    const p = this._all[idx];
    if (!p) return;
    let plan;
    try {
      plan = await API.packsPlanApply({path: p.path, restore_loader: true});
    } catch (e) {
      toast("读取差异失败：" + errText(e), "error");
      return;
    }
    const ok = await confirmDialog("应用这份档案？", this._planHtml(p, plan));
    if (!ok) return;
    try {
      const r = await API.packsApply({path: p.path, restore_loader: true});
      if (r && r.ok === false) {
        toast("应用未完成：" + errText(r.error || r.msg || "详见客户端日志"), "error");
      } else {
        // ★ 同上（#41）：应用完档案最可能接着做的就是启动游戏
        toastDone("已应用：" + (p.label || p.dir_name || ""));
      }
      await this.load();
    } catch (e) {
      toast("应用失败：" + errText(e), "error");
    }
  },

  /** 把 plan-apply 的返回翻成**人能读**的一句话清单（不逐文件列，明细在「详情」里）。 */
  _planHtml(p, plan) {
    const rows = [];
    const d = (plan || {}).diff || null;
    if (d) {
      const t = d.totals || {};
      rows.push("<div>将更新 <b>" + (t.changed || 0) + "</b> 个文件、新增 <b>"
        + (t.added || 0) + "</b> 个、移除 <b>" + (t.removed || 0) + "</b> 个。</div>");
      const dang = Object.keys((plan || {}).dangling || {});
      if (dang.length) {
        rows.push('<div class="warn">⚠ ' + dang.length
          + " 个范围里有「引用了不存在的插件」，应用后这些插件可能不加载："
          + esc2(dang.join("、")) + "</div>");
      }
    }
    if ((plan || {}).mode === "scope") {
      const n = (plan || {}).absent_total || 0;
      if (n) rows.push("<div>将重建 <b>" + n + "</b> 个当前缺失的文件。</div>");
      ((plan || {}).warnings || []).forEach(w => {
        rows.push('<div class="warn">⚠ ' + esc2(w) + "</div>");
      });
      if ((plan || {}).version_msg) {
        rows.push('<div class="dim">' + esc2(plan.version_msg) + "</div>");
      }
    }
    if ((plan || {}).game_running) {
      rows.push('<div class="warn">⚠ 游戏正在运行 —— 应用后要重启游戏才生效。</div>');
    }
    rows.push('<div class="dim">应用前会自动把当前状态存一份（自动存档），出问题可回退。</div>');
    return rows.join("");
  },

  // ------------------------------------------------------------ 详情

  async detail(idx) {
    const p = this._all[idx];
    if (!p) return;
    try {
      const r = await API.packsDetail(p.path);
      const m = r.manifest || {};
      const v = r.verify || {};
      const errs = (v.errors || []).slice(0, 10);
      const miss = (v.missing || []).slice(0, 10);
      const okText = v.ok ? "通过" : (errs.length || miss.length ? "有问题" : "无结论");
      showModal(`
        <div class="modal-title">${esc2(p.label || p.dir_name || "档案")}</div>
        <div class="modal-body">
          <div class="pack-meta">类型 ${esc2(m.kind || "?")}
            · 建于 ${esc2(m.created_at || "")}
            · ${m.totals ? (m.totals.files || 0) : 0} 个文件</div>
          ${m.note ? '<div>备注：' + esc2(m.note) + "</div>" : ""}
          <div>完整性校验：<b>${okText}</b></div>
          ${errs.map(e => '<div class="warn">' + esc2(String(e)) + "</div>").join("")}
          ${miss.map(e => '<div class="warn">缺失：' + esc2(String(e)) + "</div>").join("")}
        </div>
        <div class="modal-footer">
          <button class="btn" onclick="closeModal()">关闭</button>
        </div>`, true, true);
    } catch (e) {
      toast("读取详情失败：" + errText(e), "error");
    }
  },

  // ------------------------------------------------------------ 改名 / 备注

  renameFlow(idx) {
    const p = this._all[idx];
    if (!p) return;
    const tip = p.kind === "snapshot"
      ? '<div class="dim">快照改的只是显示名，目录名（时间戳）不动。</div>'
      : '<div class="dim">完整档案的目录名就是这个名字，改名会连目录一起重命名。</div>';
    showModal(`
      <div class="modal-title">改名</div>
      <label class="modal-field"><span>新名称</span>
        <input id="packs-new-label" value="${esc2(p.label || p.dir_name || "")}"></label>
      ${tip}
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn primary" onclick="Packs.doMeta(${idx}, 'label')">保存</button>
      </div>`);
  },

  noteFlow(idx) {
    const p = this._all[idx];
    if (!p) return;
    showModal(`
      <div class="modal-title">改备注</div>
      <label class="modal-field"><span>备注</span>
        <input id="packs-new-note" value="${esc2(p.note || "")}"
               placeholder="留空 = 清除备注"></label>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn primary" onclick="Packs.doMeta(${idx}, 'note')">保存</button>
      </div>`);
  },

  async doMeta(idx, field) {
    const p = this._all[idx];
    if (!p) return;
    const el = document.getElementById(field === "label"
      ? "packs-new-label" : "packs-new-note");
    const val = el ? el.value : "";
    const body = {path: p.path};
    if (field === "label") {
      if (!val.trim()) { toast("名称不能为空", "warn"); return; }
      body.label = val.trim();
    } else {
      body.note = val;                 // 空串 = 清除备注（后端语义）
    }
    try {
      await API.packsMeta(body);
      closeModal();
      toast(field === "label" ? "已改名" : "备注已保存", "ok");
      await this.load();
    } catch (e) {
      toast("保存失败：" + errText(e), "error");
    }
  },

  // ------------------------------------------------------------ 删除 / 打开目录

  async remove(idx) {
    const p = this._all[idx];
    if (!p) return;
    const what = p.kind === "snapshot" ? "快照" : (p.kind === "auto" ? "自动存档" : "档案");
    const ok = await confirmDialog("删除这份" + what + "？",
      "将删除 <b>" + esc2(p.label || p.dir_name || "") + "</b>，目录一并移除，<b>不能撤销</b>。");
    if (!ok) return;
    try {
      const r = await API.packsDelete(p.path);
      let msg = "已删除";
      if (r && r.freed) msg += "，释放 " + (r.freed / 1048576).toFixed(1) + " MB";
      toast(msg, "ok");
      await this.load();
    } catch (e) {
      toast("删除失败：" + errText(e), "error");
    }
  },

  async openFolder() {
    const dir = ((this.data || {}).dirs || {}).versions;
    if (!dir) { toast("还没有档案目录", "warn"); return; }
    try {
      await API.reveal(dir);
    } catch (e) {
      toast("打开失败：" + errText(e), "error");
    }
  },
};

window.Packs = Packs;
