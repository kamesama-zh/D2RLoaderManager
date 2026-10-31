// ===== 插件管理页 =====
const Plugins = {
  data: null,

  async load() {
    const page = document.getElementById("page-plugins");
    if (!page) return;
    const tok = App.beginLoad("plugins");     // 取消上一次 + 本次令牌（问题 1）
    // 先渲染加载态：接口慢时不能是一片空白，那看起来就像程序坏了
    App.beginPage(page, "正在读取插件列表…");   // 有内容就留着，别擦（见 App.beginPage）
    try {
      const data = await API.getPlugins(scopeQuery(), tok.signal);
      if (!App.loadAlive(tok)) return;    // 已切页 → 丢弃

      if (!data.configured) {
        const missing = (data.missing || []).length
          ? `<div class="desc">该目录下缺少：${data.missing.join("、")}</div>` : "";
        page.innerHTML = `
          <div class="empty-state">
            <div class="icon">📦</div>
            <div class="title">未配置游戏目录</div>
            <div class="desc">在设置里填「游戏目录」后，全局与各模组的作用范围会自动发现</div>
            ${missing}
            <button class="btn primary" onclick="Settings.open()">打开设置</button>
          </div>
        `;
        return;
      }

      this.data = data;
      const sc = data.scope || {};
      page.innerHTML = `
        <div class="toolbar">
          <div class="search-box">
            ${icon("search")}
            <input type="text" id="plugin-search" placeholder="搜索插件…">
          </div>
          <button class="btn primary" id="btn-add-plugin">＋ 添加插件</button>
          <button class="btn" id="btn-enable-all">全部启用</button>
          <button class="btn" id="btn-disable-all">全部关闭</button>
          <button class="btn" id="btn-open-folder">打开当前文件夹</button>
          
          <button class="btn" id="btn-refresh">刷新</button>
          <div class="spacer"></div>
          <span class="scope-chip" title="${esc2(sc.path || "")}">
            范围：${esc2(sc.label || "-")}${sc.is_global ? "（所有模组共用）" : ""}
          </span>
        </div>
        <div class="scroll-area">
          <div class="plugin-notices">${this.renderNotices(data)}</div>
          <div class="plugin-list" id="plugin-list"></div>
          <div class="plugin-stats">${this.renderStats(data)}</div>
        </div>
      `;
      this.plugins = data.plugins;
      this.renderList(data.plugins);
      this.bindEvents();
      this.loadSummaries(tok);
    } catch (e) {
      if (!App.loadAlive(tok)) return;
      page.innerHTML = `
        <div class="empty-state">
          <div class="icon">⚠</div>
          <div class="title">加载失败</div>
          <div class="desc">${esc2(errText(e))}</div>
          <button class="btn" onclick="Plugins.load()">重试</button>
          <button class="btn primary" onclick="Settings.open()">打开设置</button>
        </div>`;
    }
  },

  /** H5：局部刷新 —— 只更新 `#plugin-list` 与 `.plugin-stats` 的内层内容，
   *  **不替换 `.scroll-area` 这个 DOM 元素本身**（换了它 scrollTop 会归零）。
   *  外壳不在（首次进入）时回退到完整 `load()`。 */
  async reload(keepScroll = true) {
    const list = document.getElementById("plugin-list");
    if (!list) { return this.load(); }
    const scroller = document.querySelector("#page-plugins .scroll-area");
    const st = (keepScroll && scroller) ? scroller.scrollTop : 0;
    let data;
    try {
      data = await API.getPlugins(scopeQuery());
    } catch (e) {
      toast("刷新插件列表失败：" + errText(e), "error");
      return;
    }
    if (!data.configured) { return this.load(); }
    this.data = data;
    this.plugins = data.plugins || [];
    this.renderList(this.plugins);
    const statsEl = document.querySelector("#page-plugins .plugin-stats");
    if (statsEl) statsEl.innerHTML = this.renderStats(data);
    const noticesEl = document.querySelector("#page-plugins .plugin-notices");
    if (noticesEl) noticesEl.innerHTML = this.renderNotices(data);
    if (keepScroll) {
      requestAnimationFrame(() => {
        const el = document.querySelector("#page-plugins .scroll-area");
        if (el) el.scrollTop = st;
      });
    }
    this.loadSummaries();
  },

  /** 统计块内容（供 load 与 reload 复用）。 */
  renderStats(data) {
    const stats = (data && data.stats) || {};
    return `
      <span>共 ${stats.total} 个</span>
      <span class="stat-on">已启用 ${stats.enabled}</span>
      <span class="stat-off">已禁用 ${stats.disabled}</span>
      ${stats.extra ? `<span class="stat-extra">其他文件 ${stats.extra}</span>` : ""}
      ${data && data.default_mod ? `<span class="stat-mod">默认模组：${esc2(data.default_mod)}</span>` : ""}`;
  },

  /** A12 悬空引用 + load_order + 非插件文件，都要如实列出来，不能静默。 */
  /**
   * 失效引用等通知（问题 3 重设计，2026-10-11）。
   *
   * 折叠策略：`Plugins.noticeOpen`（是否展开）、`Plugins.noticeMuted`
   * （是否永久隐藏）都存在 localStorage —— 提醒只在**首次**出现时占地方，
   * 用户处理完 / 主动关掉之后就不再打扰。
   *
   * 数据存 `Plugins._dangling`，事件只传 int 下标：
   * 条目名（插件名、binding 键）可能含 `'` `\`，进内联属性会**截断属性**
   * → 整块点不动（本项目已犯过）。
   */
  _noticeKey(k) { return "d2rl.notice." + k; },
  _noticeRead(k, dflt) {
    let v = null;
    try { v = localStorage.getItem(this._noticeKey(k)); } catch (e) {}
    if (v === null) return dflt;
    return v === "1";
  },
  _noticeWrite(k, val) {
    try { localStorage.setItem(this._noticeKey(k), val ? "1" : "0"); } catch (e) {}
  },

  /** 展开 / 折叠 / 隐藏（三个入口，绑到摘要行与 × 上）。 */
  toggleNotices(force) {
    if (force === true) {
      this.noticeOpen = true;
    } else if (force === false) {
      this.noticeOpen = false;
    } else {
      this.noticeOpen = !this.noticeOpen;
    }
    this._noticeWrite("open", this.noticeOpen);
    this.refreshNotices();
  },
  muteNotices() {
    this.noticeMuted = true;
    this._noticeWrite("muted", true);
    this.refreshNotices();
  },
  unmuteNotices() {
    this.noticeMuted = false;
    this._noticeWrite("muted", false);
    this.noticeOpen = true;
    this._noticeWrite("open", true);
    this.refreshNotices();
  },
  /** 把当前通知重新画一遍（两个页面各有一个挂载点，挨个找）。 */
  refreshNotices() {
    const html = this.renderNotices(this._noticeData || {});
    ["#plug-notices", "#page-plugins .plugin-notices"].forEach((sel) => {
      const el = document.querySelector(sel);
      if (el) el.innerHTML = html;
    });
  },

  /**
   * 移除一条失效引用。**二次确认** —— 这是不可逆的改配置操作。
   * 失败把后端给的原因原样说出来（含「备份失败」这类必须让用户知道的）。
   */
  async removeDanglingByIndex(idx) {
    const it = (this._dangling || [])[idx];
    if (!it) return;
    const okGo = await confirmDialog("确认移除这条失效引用",
      `将从配置里删除 <b>${esc2(it.label)}</b>。
       <br><br>改前会自动<b>备份原文件</b>到备份目录，随时可还原。
       <br><br>确定要移除吗？`);
    if (!okGo) return;
    try {
      const r = await API.fixDangling(it.kind, it.name, scopeQuery());
      toast(r.backed_up
        ? `已移除；原文件已备份到 ${esc2(r.backed_up)}`
        : `已移除 ${esc2(it.name)}`, "ok");
      await this.reload();
    } catch (e) {
      toast("移除失败：" + errText(e), "error");
    }
  },

  /** 「定位」：打开对应配置文件。跳转由编辑器按路径打开完成。 */
  openDanglingFileByIndex(idx) {
    const it = (this._dangling || [])[idx];
    if (!it || !it.file) { toast("找不到这个配置文件", "warn"); return; }
    try {
      openFile(it.file);
    } catch (e) {
      toast("打开失败：" + errText(e), "error");
    }
  },

  renderNotices(data) {
    this._noticeData = data || {};
    if (this.noticeMuted === undefined) this.noticeMuted = this._noticeRead("muted", false);
    if (this.noticeOpen === undefined) this.noticeOpen = this._noticeRead("open", false);
    // 数据落一份，供事件按下标取（不再往 onclick 里塞字符串）
    this._dangling = [];
    for (const k in this._dangling) delete this._dangling[k];

    let html = "";
    const d = (data && data.dangling) || {};
    const order = (d.load_order && d.load_order.dangling) || [];
    const binds = (d.bindings && d.bindings.dangling) || [];
    // 失效项对应的配置文件，供「定位」用
    const tomlFile = (d.load_order && d.load_order.file) || "";
    const bindFile = (d.bindings && d.bindings.file) || "input-bindings.toml";

    order.forEach((x) => {
      this._dangling.push({ kind: "order", name: x, file: tomlFile,
        label: `load_order 里的 ${x}（该插件当前不在本范围）` });
    });
    binds.forEach((x) => {
      this._dangling.push({ kind: "binding", name: x, file: bindFile,
        label: `按键绑定 ${x}（游戏里对应按键会失效）` });
    });

    const n = this._dangling.length;
    if (n) {
      if (this.noticeMuted) {
        // 已隐藏：只留一个极窄的「恢复」入口，不占地方
        html += `<div class="notice notice-collapsed">
          <button class="notice-sum" onclick="Plugins.unmuteNotices()">
            <span class="notice-dot"></span>${n} 处失效引用（已隐藏）
            <span class="notice-act-txt">点此恢复</span>
          </button></div>`;
      } else if (!this.noticeOpen) {
        // 默认折叠：只有一行摘要
        html += `<div class="notice notice-collapsed">
          <button class="notice-sum" onclick="Plugins.toggleNotices()">
            <span class="notice-dot"></span>发现 ${n} 处失效引用
            <span class="notice-act-txt">点此查看并修复</span>
          </button>
          <button class="notice-x" title="本次不再提醒（可从上面摘要恢复）"
            onclick="Plugins.muteNotices()">${icon("close")}</button></div>`;
      } else {
        // 展开：每条一行 + 两个动作
        const rows = this._dangling.map((it, i) => `
          <div class="notice-row">
            <span class="notice-idx">${i + 1}</span>
            <span class="notice-txt">${esc2(it.label)}</span>
            <button class="btn tiny" title="打开 ${esc2(it.file || "配置")}"
              onclick="Plugins.openDanglingFileByIndex(${i})">定位</button>
            <button class="btn tiny danger" title="从配置里移除这一条（会先备份）"
              onclick="Plugins.removeDanglingByIndex(${i})">移除</button>
          </div>`).join("");
        html += `<div class="notice notice-open">
          <div class="notice-head">
            <span class="notice-title">发现 ${n} 处失效引用</span>
            <button class="btn tiny" onclick="Plugins.toggleNotices(false)">收起</button>
            <button class="notice-x" title="本次不再提醒"
              onclick="Plugins.muteNotices()">${icon("close")}</button>
          </div>
          <div class="notice-rows">${rows}</div>
          <div class="notice-hint">失效引用 = 插件被删掉或切到别的范围，但配置里还引用着它。
            不想再用这个插件就点「移除」（会自动备份）；想留着就先放着，不影响运行。</div>
        </div>`;
      }
    }

    // —— 以下两条是纯信息，本来就短，保持原样但也走折叠壳 ——
    const lo = (data && data.load_order) || {};
    if (lo.set) {
      html += `<details class="notice notice-info">
        <summary>插件加载顺序已设置（${lo.set.length} 项）</summary>
        <div class="notice-body">${lo.set.map(x => esc2(x)).join(" → ")}</div>
        <div class="notice-hint">来源：d2rloader.toml 的 <code>load_order</code></div>
      </details>`;
    }
    if (((data && data.extra_files) || []).length) {
      html += `<details class="notice notice-info">
        <summary>plugins/ 下 ${data.extra_files.length} 个非插件文件
          （原样保留，不会被启停影响）</summary>
        <div class="notice-body">${data.extra_files.map(f => esc2(f.name)).join("、")}</div>
      </details>`;
    }
    return html;
  },

  renderList(plugins) {
    const list = document.getElementById("plugin-list");
    if (!list) return;
    // H1：数据都在 this.plugins 里，内联事件只传 int 下标（路径绝不进 onclick）。
    // filtered 是过滤后的子集，但元素与 this.plugins 是同一批对象引用，
    // 用 indexOf 取**原始下标**写进 onclick。
    const all = this.plugins || [];
    const search = (document.getElementById("plugin-search")?.value || "").toLowerCase();
    const filtered = search
      ? plugins.filter(p => p.name.toLowerCase().includes(search) ||
          (p.summary || "").toLowerCase().includes(search) ||
          (p.display_name || "").toLowerCase().includes(search))
      : plugins;
    if (filtered.length === 0) {
      list.innerHTML = `<div class="empty-state"><div class="title">没有匹配的插件</div></div>`;
      return;
    }

    list.innerHTML = filtered.map(p => {
      const i = all.indexOf(p);
      const sizeKB = (p.size / 1024).toFixed(0);
      const date = new Date(p.mtime * 1000).toLocaleDateString("zh-CN");
      const configHtml = p.config_path
        ? `<span class="config-link" title="${esc2(p.config_path)}"
             onclick="Plugins.openConfigByIndex(${i})">${esc2(p.config_name)}</span>`
        : `<span class="no-config">无配置文件 · <span class="config-link"
             onclick="Plugins.associateByIndex(${i})">手动关联</span></span>`;
      const idHtml = p.plugin_id
        ? `<div class="meta">插件 id：<code>${esc2(p.plugin_id)}</code>
             <span class="src">（来源：${esc2(p.plugin_id_source || "-")}）</span></div>`
        : "";
      // 2026-10-11（恢复插件管理页）：meta 行带上**插件自身版本**
      // （PE FileVersion，后端 /api/plugins 的 version 字段；没有则不占位）
      const ver = p.version ? `${esc2(p.version)} · ` : "";
      const meta = p.enabled
        ? `${ver}${sizeKB} KB · ${date}`
        : `已禁用 · ${ver}${sizeKB} KB · ${date}`;
      const title = p.display_name || p.stem || p.name;
      const authorHtml = p.author
        ? `<span class="src">${esc2(p.author)}</span>` : "";
      // 2026-10-11：搜索命中高亮 —— 译名/手动改名（title）与文件名两处都标
      const hlTitle = window.escHl ? escHl(title, search) : esc2(title);
      return `
        <div class="plugin-row${p.enabled ? "" : " disabled"}" data-name="${esc2(p.name)}"
             data-ctx-path="${esc2(p.path || "")}" data-ctx-name="${esc2(p.name)}">
          <div class="switch ${p.enabled ? "on" : ""}" title="${p.enabled ? "点击禁用" : "点击启用"}"
               onclick="Plugins.toggleByIndex(${i}, ${!p.enabled})">
            <div class="knob"></div>
          </div>
          <div class="info">
            <div class="name">${hlTitle} ${authorHtml}
              <button class="btn-icon" title="重命名" onclick="Plugins.editNameByIndex(${i})">${icon("pencil")}</button>
              <!-- B4：挪到插件库（安全）与 删除（不可逆）—— 两个语义完全不同的
                   操作，所以分成两个按钮，绝不合并成一个「删除」：
                   「挪回库」先入库存一份原件；「删除」只删使用目录。 -->
              <button class="btn-icon" title="挪到插件库（先在库里存一份原件，再从使用目录移走）"
                      onclick="Plugins.toLibraryByIndex(${i})">${icon("inbox")}</button>
              <button class="btn-icon" title="从使用目录删除（库里没有原件就找不回来了）"
                      onclick="Plugins.deleteByIndex(${i})">${icon("trash")}</button>
            </div>
            <div class="summary">${esc2(p.summary || "")}</div>
            <!-- ★ 2026-10-13（UI 体检 M3）：卡片信息**每行只放一条**时，5 行把卡片
                 撑到 ~130px，而右侧大片留白。把两条短信息（文件名 / 版本·大小·日期）
                 并成一行：宽屏两列、窄屏自动回落成一列（见 style.css 的 .info-sub）。
                 ⚠ 两块的 class 与文本一字未动，只换了容器。 -->
            <div class="info-sub">
              <div class="stem-hint src">文件名：${window.escHl ? escHl(p.name, search) : esc2(p.name)}</div>
              <div class="meta">${meta}</div>
            </div>
            ${idHtml}
          </div>
          ${configHtml}
        </div>
      `;
    }).join("");
  },

  // 插件名中文摘要：走翻译引擎（命中缓存即时返回），失败静默不打断列表
  async loadSummaries(tok) {
    try {
      const r = await API.summaries(scopeQuery(), tok && tok.signal);
      if (tok && !App.loadAlive(tok)) return;
      if (r.error) return;
      const map = r.summaries || {};
      (this.plugins || []).forEach(p => { p.summary = map[p.name] || ""; });
      this.renderList(this.plugins || []);
    } catch (e) { /* 静默降级 */ }
  },

  bindEvents() {
    // ★ 2026-10-10 P1：加防抖，别每敲一个字母就重建整张列表
    document.getElementById("plugin-search")?.addEventListener("input",
      debounceInput(() => { this.renderList(this.plugins || []); }));
    document.getElementById("btn-refresh")?.addEventListener("click",
      () => App.refreshWithFeedback({btnId: "btn-refresh", loader: () => this.load(), listSel: "#plugin-list .plugin-row", unit: "个插件"}));

    document.getElementById("btn-add-plugin")?.addEventListener("click", () => this.addFlow());
    document.getElementById("btn-open-folder")?.addEventListener("click", () => this.openFolder());
    document.getElementById("btn-disable-all")?.addEventListener("click", () => this.disableAll());
    document.getElementById("btn-enable-all")?.addEventListener("click", () => this.enableAll());
  },

  /** 全部启用。
   *  ★ 2026-10-10（UI 报告 P0）：「全部启用」以前**没有二次确认**，而
   *  「全部关闭」有 —— 两个对称操作行为不一致。一次启用几十个插件同样是
   *  大动作（可能撞插件冲突、游戏起不来），统一补确认框。 */
  async enableAll() {
    if (!await confirmDialog("全部启用插件",
        "将启用当前范围内的全部插件（改为从插件库勾选/复制）。确定？")) return;
    try {
      const r = await API.enableAll(scopeQuery());
      await this.reload();
      toast(r.enabled && r.enabled.length
        ? `已启用 ${r.enabled.length} 个插件` : "没有需要启用的插件", "ok");
    } catch (e) { toast("操作失败：" + errText(e), "error"); }
  },

  /** H4：全部关闭（与「全部启用」对称，原文件先归档到 backups/plugins）。 */
  async disableAll() {
    if (!await confirmDialog("全部关闭插件",
        "将禁用当前范围内的全部插件（原文件会先归档到 backups\\plugins\\）。确定？")) return;
    try {
      const r = await API.disableAll(scopeQuery());
      await this.reload();
      toast(r.disabled && r.disabled.length
        ? `已关闭 ${r.disabled.length} 个插件` : "没有需要关闭的插件", "ok");
    } catch (e) { toast("操作失败：" + errText(e), "error"); }
  },

  /** H4：打开当前范围的 plugins/ 目录。 */
  async openFolder() {
    const cur = currentScopeObj();
    if (!cur) { toast("请先在设置里配置游戏目录", "warn"); return; }
    const sep = cur.path.indexOf("\\") >= 0 ? "\\" : "/";
    await OpenFolder.open(cur.path + sep + "plugins");
  },

  /** 启停。遇到「同名文件已存在且内容不同」时后端返回 409，这里弹三选。
   *  旧签名（带 name）保留：内部逻辑复用，语义不变（`_running_guard` 之外不动）。 */
  async toggle(name, enable, onConflict) {
    try {
      await API.togglePlugin(name, enable, scopeQuery(), onConflict);
      await this.reload();
    } catch (e) {
      const msg = errText(e);
      if (msg.indexOf("已存在且内容不同") >= 0) {
        const i = (this.plugins || []).findIndex(p => p.name === name);
        this.conflictDialog(i, enable);
        return;
      }
      toast(msg.indexOf("占用") >= 0 || msg.indexOf("游戏") >= 0
        ? "插件文件被占用，请先关闭游戏后重试" : "操作失败：" + msg, "error");
      await this.reload();
    }
  },

  /** H1：按下标启停（路径/文件名不进内联事件属性）。 */
  async toggleByIndex(i, enable, onConflict) {
    const p = (this.plugins || [])[i];
    if (!p) return;
    await this.toggle(p.name, enable, onConflict);
  },

  conflictDialog(i, enable) {
    const p = (this.plugins || [])[i];
    if (!p) { toast("插件不存在（列表可能已刷新）", "warn"); return; }
    showModal(`
      <div class="modal-title">同名文件冲突</div>
      <div class="confirm-msg">
        「${esc2(p.name)}」${enable ? "启用" : "禁用"}后的目标文件名已被占用，且<b>内容不同</b>。<br>
        请选择处理方式（原始文件都会先归档到 backups\\plugins\\，不会直接删掉）：
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn" onclick="closeModal(); Plugins.toggleByIndex(${i}, ${enable}, 'rename')">两者保留</button>
        <button class="btn danger" onclick="closeModal(); Plugins.toggleByIndex(${i}, ${enable}, 'overwrite')">覆盖</button>
      </div>
    `);
  },

  /** H1：按下标打开配置文件（path 取自 this.plugins[i]，逐字符为后端原值）。 */
  async openConfigByIndex(i) {
    const p = (this.plugins || [])[i];
    if (!p || !p.config_path) return;
    await window.openFile(p.config_path, scopeQuery());
  },

  /** H1：按下标发起手动关联（stem 不进内联事件属性）。
   *
   *  2026-10-08：原来是原生 `<select>`，配置一多就没法找（用户反馈）。
   *  换成「输入框 + 过滤后的候选列表」：
   *  - `assocPickByIndex(i)` 传**下标**，候选名从 `this._assocList[i]` 取，
   *    文件名绝不进内联事件属性（含反斜杠的会被 JS 吃掉，plugins.js 的 H1）。
   *  - 最终提交的值仍是**列表里那份文件名原文**，后端契约
   *    `set_config_map(scope_key, stem, config_name)` 一个字没改。
   */
  async associateByIndex(i) {
    const p = (this.plugins || [])[i];
    if (!p) return;
    this._pendingAssocIndex = i;
    try {
      const data = await API.getConfigs(scopeQuery());
      this._assocList = data.configs || [];
      showModal(`
        <div class="modal-title">手动关联配置文件</div>
        <div class="modal-body">
          <div class="modal-field">
            <label>选择配置文件</label>
            <div class="assoc-search">
              ${icon("search")}
              <input type="text" id="assoc-search" autocomplete="off"
                     placeholder="输入配置名过滤…" value="">
            </div>
            <div class="assoc-list" id="assoc-list"></div>
            <div class="modal-hint" id="assoc-picked-hint">点下面的文件名即可选中。</div>
          </div>
          <div class="modal-hint">
            正在关联「${esc2(p.display_name || p.name)}」；关联表按作用范围分开保存：
            这里选的是「${esc2(currentScopeObj()?.label || "-")}」范围内的配置。
            <br>共 ${this._assocList.length} 个可关联的配置。
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" onclick="closeModal()">取消</button>
          <button class="btn primary" onclick="Plugins.doAssociate()">确定</button>
        </div>
      `);
      this.renderAssocList();
      const si = document.getElementById("assoc-search");
      si?.addEventListener("input", () => this.renderAssocList());
    } catch (e) { toast("加载配置列表失败：" + errText(e), "error"); }
  },

  /** 按输入框内容过滤候选配置。**纯函数**：空串=不过滤（返回全部）。 */
  filterAssoc(kw) {
    const list = this._assocList || [];
    const k = (kw || "").trim().toLowerCase();
    if (!k) return list;
    return list.filter(c => String(c).toLowerCase().includes(k));
  },

  /** 重画候选列表。搜不到时显示「无匹配」而不是空白（空白像页面坏了）。 */
  renderAssocList() {
    const box = document.getElementById("assoc-list");
    if (!box) return;
    const kw = (document.getElementById("assoc-search")?.value || "");
    const all = this._assocList || [];
    const list = this.filterAssoc(kw);
    this._assocShown = list;
    if (!list.length) {
      box.innerHTML = `<div class="assoc-empty">${
        all.length ? `没有匹配「${esc2(kw)}」的配置` : "该范围下没有配置文件"}</div>`;
      return;
    }
    box.innerHTML = list.map((c, i) =>
      `<div class="assoc-opt" data-name="${esc2(c)}"
            onclick="Plugins.assocPickByIndex(${i})">${esc2(c)}</div>`).join("");
  },

  /** 选中候选。下标寻址，文件名不进内联事件属性（H1）。 */
  assocPickByIndex(i) {
    const c = (this._assocShown || [])[i];
    if (!c) return;
    // 选中的文件名写进一个隐藏 input，作为提交时的真值来源。
    // 不直接读输入框：输入框里可能还留着用户的过滤词（不是文件名）。
    let hidden = document.getElementById("assoc-picked");
    if (!hidden) {
      hidden = document.createElement("input");
      hidden.type = "hidden";
      hidden.id = "assoc-picked";
      document.body.appendChild(hidden);
    }
    hidden.value = c;
    document.querySelectorAll("#assoc-list .assoc-opt").forEach(el =>
      el.classList.toggle("picked", el.getAttribute("data-name") === c));
    const hint = document.getElementById("assoc-picked-hint");
    if (hint) hint.textContent = "已选：" + c;
  },

  /**
   * 决定「提交哪个文件名」。**纯函数**，便于确定化验证。
   *
   * 返回 `{config, why}`：`config` 非空才可提交；`why` 是拒绝原因，
   * 一律给**中文、能看懂**的话（它会直接 toast 给用户）。
   *
   * ★ 契约（2026-10-08）：返回值必须**逐字符等于候选清单里的某一项**。
   * 后端 `set_config_map(scope_key, stem, config_name)` 一个字没改，
   * 所以「合法性」只能在这里保证 —— 搜索过滤之后提交的值仍然是
   * 一个真实的配置文件名，不会把用户的过滤词当文件名写进去。
   */
  resolveAssocValue(picked, typed, all) {
    const list = all || [];
    if (!list.length) return {config: "", why: "该范围下没有可关联的配置"};
    const p = (picked || "").trim();
    const t = (typed || "").trim();
    if (p && list.indexOf(p) >= 0) return {config: p, why: ""};
    if (!p && t && list.indexOf(t) >= 0) return {config: t, why: ""};
    // 拒绝原因要说清「为什么不算文件名」，不能只说「无效」
    if (!p && !t) return {config: "", why: "还没有选中任何配置"};
    if (!p) return {config: "", why: `「${t}」不是可关联的文件名，请从下方列表里点一个`};
    return {config: "", why: "选中的配置已不在列表里，请重新选"};
  },

  async doAssociate() {
    const i = this._pendingAssocIndex;
    const p = (this.plugins || [])[i];
    const picked = document.getElementById("assoc-picked")?.value || "";
    const typed = document.getElementById("assoc-search")?.value || "";
    const r = this.resolveAssocValue(picked, typed, this._assocList);
    closeModal();
    const junk = document.getElementById("assoc-picked");
    if (junk) junk.remove();
    this._assocList = [];
    this._assocShown = [];
    if (!r.config || !p) {
      toast("未提交：" + r.why, "error");
      return;
    }
    try {
      await API.associate(p.stem, r.config, scopeQuery());
      await this.reload();
      toast("已关联", "ok");
    } catch (e) { toast("关联失败：" + errText(e), "error"); }
  },

  /** B4：挪到插件库 —— **安全操作**：先在库里存一份原件（含 mpq 等附属物），
   *  再从使用目录移走。库里有了原件，随时能再启用。
   *  与 `deleteByIndex` 的区别是不可逆 —— 所以分成两个按钮，不合并。 */
  async toLibraryByIndex(i) {
    const p = (this.plugins || [])[i];
    if (!p) return;
    const ok = await confirmDialog("挪到插件库",
      `把「${esc2(p.display_name || p.stem)}」收进插件库：<br><br>`
      + `· 先在库里存一份<b>原件</b>（含同名 .mpq 等附属物）<br>`
      + `· 再从使用目录移除它<br><br>`
      + `库里有原件，所以随时能再启用。确定？`);
    if (!ok) return;
    try {
      const r = await API.pluginToLibrary(p.stem, scopeQuery());
      const n = (r.actions || []).length;
      toast(r.existed_in_lib
        ? `已收进插件库（库里原本就有这条），并从使用目录移走了 ${n} 个文件`
        : `已收进插件库（这是库里第一次有它），并从使用目录移走了 ${n} 个文件`,
        "ok");
      await this.reload();
    } catch (e) {
      toast("挪到插件库失败：" + errText(e), "error");
    }
  },

  /** B4：从使用目录删除 —— **不可逆**。
   *  只删使用目录；如果库里没有原件，删了就找不回来（后端会如实告知
   *  `in_library=false`，这里据此把话说清楚，让用户自己决定）。 */
  async deleteByIndex(i) {
    const p = (this.plugins || [])[i];
    if (!p) return;
    const ok = await confirmDialog("删除插件（不可逆）",
      `从使用目录删除「${esc2(p.display_name || p.stem)}」及其附属文件：<br><br>`
      + `· 删除前会备份到 <code>plugins\\backup\\</code><br>`
      + `· <b>插件库里如果原件，删了就找不回来了</b><br><br>`
      + `只是不想加载它的话，用左边的开关<b>关闭</b>就行 —— 关闭是安全的。确定删除？`);
    if (!ok) return;
    try {
      const r = await API.pluginDelete(p.stem, scopeQuery());
      const n = (r.actions || []).length;
      if (r.warning) toast(r.warning, "warn");
      else toast(`已从使用目录删除 ${n} 个文件（备份在 plugins\\backup\\）`, "ok");
      await this.reload();
    } catch (e) {
      toast("删除失败：" + errText(e), "error");
    }
  },

  /** H3：重命名插件（人工覆盖，键用 stem）。 */
  editNameByIndex(i) {
    const p = (this.plugins || [])[i];
    if (!p) return;
    this._editNameIndex = i;
    const cur = (p.name_source === "override") ? (p.display_name || "") : "";
    showModal(`
      <div class="modal-title">重命名插件</div>
      <div class="modal-body">
        <div class="modal-field">
          <label>显示名称</label>
          <input type="text" id="plugin-name-input" value="${esc2(cur)}"
                 placeholder="${esc2(p.display_name || p.stem || "")}">
          <div class="modal-hint">
            覆盖表按插件文件名（<code>${esc2(p.stem)}</code>）记忆；清空并保存可恢复为自动名称。
          </div>
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn primary" onclick="Plugins.saveName()">保存</button>
      </div>
    `);
    setTimeout(() => document.getElementById("plugin-name-input")?.focus(), 50);
  },

  async saveName() {
    const i = this._editNameIndex;
    const p = (this.plugins || [])[i];
    const el = document.getElementById("plugin-name-input");
    const text = el ? el.value.trim() : "";
    closeModal();
    if (!p) return;
    try {
      await API.setPluginName(p.stem, text);
      await this.reload();
      toast(text ? "已重命名" : "已恢复自动名称", "ok");
    } catch (e) { toast("重命名失败：" + errText(e), "error"); }
  },

  // 添加插件：先探测冲突，再由用户决定模式，避免"重传一次"造成重复文件
  async addFlow() {
    let files = null, paths = null;
    // 原生模式优先用系统文件对话框拿真实路径；浏览器模式退回 <input type=file>
    paths = await Bridge.call("pick_plugin_files");
    if (!paths || paths.length === 0) {
      files = await this.pickFilesViaInput();
      if (!files) return;
    }
    const call = (mode) => paths
      ? API.addPluginPaths(paths, mode, scopeQuery())
      : API.addPlugins(files, mode, scopeQuery());

    let probe;
    try {
      probe = await call("probe");
    } catch (e) { toast("添加失败：" + errText(e), "error"); return; }
    const conflicts = probe.conflicts || [];
    if (conflicts.length === 0) {
      try {
        await call("skip");
        await this.load();
        toast("已添加 " + (probe.candidates ? probe.candidates.length : "") + " 个文件", "ok");
      } catch (e) { toast("添加失败：" + errText(e), "error"); }
      return;
    }
    const names = conflicts.map(n => `• ${esc2(n)}`).join("<br>");
    showModal(`
      <div class="modal-title">同名插件已存在</div>
      <div class="confirm-msg">以下文件与 plugins/ 中已有文件同名，请选择处理方式：<br>${names}</div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">跳过（不改动）</button>
        <button class="btn" onclick="Plugins.resolve(files, paths, 'rename')">两者保留</button>
        <button class="btn danger" onclick="Plugins.resolve(files, paths, 'overwrite')">覆盖</button>
      </div>
    `);
    window._pendingAdd = {files, paths};
  },

  async resolve(files, paths, mode) {
    const pend = window._pendingAdd || {files, paths};
    window._pendingAdd = null;
    closeModal();
    try {
      if (pend.paths) await API.addPluginPaths(pend.paths, mode, scopeQuery());
      else await API.addPlugins(pend.files, mode, scopeQuery());
      await this.load();
      toast(mode === "overwrite" ? "已覆盖同名插件（旧文件已归档）"
                                 : "已保留两者（新文件改名）", "ok");
    } catch (e) { toast("添加失败：" + errText(e), "error"); }
  },

  pickFilesViaInput() {
    return new Promise(resolve => {
      const input = document.createElement("input");
      input.type = "file";
      input.multiple = true;
      input.accept = ".dll,.mpq,.zip,.7z";
      input.onchange = (e) => resolve(e.target.files.length ? Array.from(e.target.files) : null);
      input.oncancel = () => resolve(null);
      input.click();
    });
  },
};

window.Plugins = Plugins;

// ===== 设置弹窗（G5：简化为「游戏目录」一个路径，其余自动发现）=====
const Settings = {
  async open() {
    showModal(`
      <div class="modal-title">设置</div>
      <div class="modal-body">
        <div class="modal-field">
          <label>游戏目录（D2R 根目录）</label>
          <div class="field-row">
            <input type="text" id="set-game" placeholder="H:\\gamess\\D2r3.29777">
            <button class="btn" onclick="Settings.browse()">选择…</button>
          </div>
          <div class="modal-hint" id="set-game-hint"></div>
          <div id="set-scopes" class="scope-preview"></div>
        </div>
        <hr class="modal-hr">
        <div class="modal-field">
          <label>翻译引擎</label>
          <select id="set-engine" style="width:100%">
            <option value="baidu">百度翻译</option>
            <option value="ai">AI（OpenAI 兼容接口）</option>
          </select>
        </div>
        <div class="modal-field">
          <label>目标语言</label>
          <select id="set-lang" style="width:100%">
            <option value="zh">简体中文</option>
            <option value="en">English</option>
          </select>
        </div>
        <div class="modal-field">
          <label>百度 APPID</label>
          <input type="text" id="set-baidu-appid">
        </div>
        <div class="modal-field">
          <label>百度密钥</label>
          <input type="password" id="set-baidu-secret" placeholder="不修改请留空">
        </div>
        <div class="modal-field">
          <label>AI Base URL</label>
          <input type="text" id="set-ai-url" placeholder="https://api.deepseek.com/v1">
        </div>
        <div class="modal-field">
          <label>AI API Key</label>
          <input type="password" id="set-ai-key" placeholder="不修改请留空">
        </div>
        <div class="modal-field">
          <label>AI 模型名</label>
          <input type="text" id="set-ai-model" placeholder="deepseek-chat">
        </div>
        <div class="modal-field">
          <label>运行模式</label>
          <select id="set-browser" style="width:100%">
            <option value="0">桌面窗口（推荐）</option>
            <option value="1">用系统浏览器打开</option>
          </select>
          <div class="modal-hint">下次启动生效</div>
        </div>
        <div class="modal-field">
          <label>主题（H7）</label>
          <label class="chk"><input type="checkbox" id="set-theme-system"> 跟随系统（亮/暗自动匹配系统设置）</label>
          <div class="modal-hint">
            两者是<b>同一个设置</b>：勾选「跟随系统」= 亮暗由系统自动决定；
            点菜单栏最右的按钮 = <b>手动固定</b>成亮或暗（等于取消跟随系统）。
          </div>
        </div>
        <div class="modal-hint" id="set-datadir"></div>
        <hr class="modal-hr">
        <!-- ★ C4/C5（2026-10-07）：数据目录可改可迁移 + 临时文件清理。
             实测数据目录已到 1.1 GB（versions 561M + backups 447M）全在 C 盘，
             加上 .tmp_upload 里 56 MB 导入残留 —— 这些必须让用户能自己处理。 -->
        <div class="modal-field">
          <label>数据目录（档案 / 快照 / 备份 / 插件库）</label>
          <div class="field-row">
            <input type="text" id="set-datadir-path" placeholder="留空 = 用默认位置（%APPDATA%\\D2RLoader管理器）">
            <button class="btn" onclick="Settings.browseDataDir()">选择…</button>
          </div>
          <div class="modal-hint" id="set-datadir-hint"></div>
          <div id="set-datadir-usage" class="scope-preview"></div>
          <div class="field-row" style="margin-top:6px">
            <button class="btn" onclick="Settings.checkDataDir()">检查</button>
            <button class="btn primary" onclick="Settings.migrateDataDir()">迁移到新位置</button>
            <button class="btn" onclick="Settings.resetDataDir()">恢复默认位置</button>
          </div>
          <div class="modal-hint">
            改路径会<b>把已产生的档案、快照、备份、插件库一起搬过去</b>：
            先复制 → 校验文件数与大小 → 才切换。<b>旧目录不会删</b>，
            会改名成 <code>*.migrated-时间戳</code> 留着，确认没问题后你自己删。
            搬完<b>要重启工具</b>才生效。
          </div>
        </div>
        <div class="modal-field">
          <label>导入临时文件（可清理）</label>
          <div class="field-row">
            <input type="text" id="set-tmp-usage" readonly>
            <button class="btn" onclick="Settings.cleanTmp()">立即清理</button>
          </div>
          <div class="modal-hint">
            导入 dll / zip 时会在这里留一份副本，导入完就没人删了 —— 纯垃圾。
            工具启动时也会自动清 7 天前的残留。
          </div>
        </div>
        <hr class="modal-hr">
        <div class="modal-field">
          <label>翻译缓存（C2）</label>
          <div class="field-row">
            <input type="text" id="set-cache" readonly>
            <button class="btn" onclick="Settings.clearCache()">清空缓存</button>
          </div>
          <div class="modal-hint">
            插件摘要 / 配置注释 / 选项名的中文翻译都走这份缓存，命中即秒出；
            清空后下次翻译会重新请求引擎。
          </div>
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="Settings.cancel()">取消</button>
        <button class="btn primary" onclick="Settings.save()">确定</button>
      </div>
    `, false, true);
    await this.fill();
    // I1：脏检查钩子 —— 关闭前（点遮罩等）若有未保存修改先询问；返回 false 则保持打开
    window._modalBeforeClose = () => !this._dirty() ||
      window.confirm("设置有未保存的修改，确定放弃吗？");
  },

  async fill() {
    try {
      const s = await API.getSettings();
      App.settings = s;
      document.getElementById("set-game").value = s.game_dir || "";
      document.getElementById("set-engine").value = s.engine || "baidu";
      document.getElementById("set-lang").value = s.target_lang || "zh";
      document.getElementById("set-baidu-appid").value = s.baidu_appid || "";
      document.getElementById("set-ai-url").value = s.ai_base_url || "";
      document.getElementById("set-ai-model").value = s.ai_model || "";
      document.getElementById("set-browser").value = s.use_browser ? "1" : "0";
      const sysChk = document.getElementById("set-theme-system");
      if (sysChk) sysChk.checked = (s.theme === "system");
      const meta = App.meta || {};
      document.getElementById("set-datadir").textContent =
        "数据目录：" + (meta.data_dir || "未知") +
        (meta.frozen ? "（打包运行时设置保存在此，不会随程序关闭丢失）" : "");
      this.renderCacheCount(meta.cache_count || 0);
      this.loadDataDirInfo();
      this.loadTmpUsage();
      document.getElementById("set-baidu-secret").placeholder =
        s.baidu_secret_masked ? "已保存（" + s.baidu_secret_masked + "），留空表示不修改" : "未设置";
      document.getElementById("set-ai-key").placeholder =
        s.ai_api_key_masked ? "已保存（" + s.ai_api_key_masked + "），留空表示不修改" : "未设置";
      if (s.game_dir) this.validate(s.game_dir);
      else if (s.d2r_root) {
        // 旧设置：以前填的是 ...\d2rloader 这种范围目录
        const hint = document.getElementById("set-game-hint");
        hint.className = "modal-hint warn";
        hint.textContent = "检测到旧设置：D2RLoader 目录 = " + s.d2r_root +
          "（仍可使用）。建议改成上层的「游戏目录」，这样能自动发现各模组。";
      }
      // I1：初值 = 回填进 DOM 后的当前值（不是服务端返回值的快照）——两处必然一致
      this._initial = this._snapshot();
    } catch (e) { toast("读取设置失败：" + errText(e), "error"); }
  },

  async browse() {
    const dir = await Bridge.pickFolder();
    if (dir) {
      document.getElementById("set-game").value = dir;
      this.validate(dir);
    } else if (!Bridge.ready) {
      toast("浏览器模式无法选择目录，请手动填写路径");
    }
  },

  /** C2：缓存条数要看得见，清空后归零 —— 否则「翻译很慢」时无从判断是否缓存失效。 */
  renderCacheCount(n) {
    const el = document.getElementById("set-cache");
    if (!el) return;
    el.value = `${n} 条已缓存（数据目录下的 translate_cache.json）`;
  },

  async clearCache() {
    if (!await confirmDialog("清空翻译缓存",
        "清空后下次翻译会重新请求引擎（可能变慢）。确定？")) return;
    try {
      const r = await API.clearCache();
      App.meta = await API.meta();
      this.renderCacheCount(App.meta.cache_count || 0);
      toast(`已清空翻译缓存（删掉 ${r.cleared} 条）`, "ok");
    } catch (e) { toast("清空缓存失败：" + errText(e), "error"); }
  },

  // ---------- C5：数据目录（可改 + 可迁移）----------
  /** 拉当前占用并显示。设置弹窗打开时调一次。 */
  async loadDataDirInfo() {
    const box = document.getElementById("set-datadir-usage");
    const hint = document.getElementById("set-datadir-hint");
    const inp = document.getElementById("set-datadir-path");
    if (!box) return;
    try {
      const u = await API.datadirUsage();
      if (!inp.value) inp.value = u.is_custom ? u.data_dir : "";
      const meta = App.meta || {};
      if (hint) {
        hint.innerHTML = u.is_custom
          ? `当前用<b>自定义位置</b>：<code>${esc2(u.data_dir)}</code><br>
             切回默认：默认位置是 <code>${esc2(meta.data_dir_default || "未知的")}</code>。`
          : `当前用<b>默认位置</b> <code>${esc2(u.data_dir)}</code>。
             改到别的盘可以腾出 C 盘空间。`;
      }
      const top = (u.items || []).filter(i => i.bytes > 0).slice(0, 6);
      box.innerHTML =
        `<div style="font-size:11.5px;color:var(--text-secondary)">
           共 <b>${esc2(u.total_human || "?")}</b>，逐项：
         </div>` +
        top.map(i => `<div style="font-size:11.5px">
            <code>${esc2(i.name)}</code>
            <span style="color:var(--text-muted)">${esc2(humanSize(i.bytes))}</span>
          </div>`).join("");
    } catch (e) {
      box.innerHTML = `<div style="font-size:11.5px;color:var(--red)">读占用失败：${esc2(errText(e))}</div>`;
    }
  },

  async browseDataDir() {
    // ★★ 2026-10-18（用户反馈：点「浏览…」选完文件夹，输入框还是空的）：
    //   后端 `pick_folder` 返回的是**路径字符串**（`web/app.py`：
    //   `return res[0] if isinstance(res, (list, tuple)) else res`，取消时返回 None），
    //   而这里原来写的是 `if (!r || !r.path) return;` —— **字符串永远没有 `.path`**
    //   → 每次选完都直接 return，输入框自然一直是空的。
    //   现在同时兼容「字符串」与「{path}」两种形状（后端若哪天改成对象也不会再坏一次）。
    const r = await Bridge.call("pick_folder");
    const path = (typeof r === "string") ? r : ((r && r.path) || "");
    if (!path) {
      // 浏览器模式（Bridge 不可用）时静默返回会让用户以为按钮坏了 —— 给一句话。
      if (!Bridge.ready) {
        toast("当前是浏览器模式，无法弹出「选择文件夹」对话框，请手动填写路径", "warn");
      }
      return;
    }
    const inp = document.getElementById("set-datadir-path");
    if (inp) inp.value = path;
    this.checkDataDir();     // 选完立刻跑一次「检查」，把要搬什么/空间够不够显示出来
  },

  /** 只检查不搬。列出将要搬什么、有多大。 */
  async checkDataDir() {
    const inp = document.getElementById("set-datadir-path");
    const box = document.getElementById("set-datadir-usage");
    const path = (inp && inp.value || "").trim();
    if (!path) { toast("请先填新路径", "warn"); return; }
    if (box) box.innerHTML = `<div class="loading-state"><div class="spinner"></div></div>`;
    try {
      const r = await API.datadirCheck(path);
      const plan = r.plan || [];
      // ★ 2026-10-18：目标盘空间在这里就要看见 —— 不然要等复制到一半才失败
      const spaceLine = (r.free_human && r.space_ok === false)
        ? `<div style="font-size:11.5px;color:var(--red);margin-bottom:4px">
             目标盘只剩 <b>${esc2(r.free_human)}</b>，放不下 —— 换个更大的位置。
           </div>`
        : (r.free_human
           ? `<div style="font-size:11.5px;color:var(--text-muted);margin-bottom:4px">
                目标盘剩余 ${esc2(r.free_human)}
              </div>` : "");
      box.innerHTML =
        `<div style="font-size:11.5px;color:var(--text-secondary);margin-bottom:4px">
           将搬 <b>${esc2(r.total_human || "?")}</b>（${plan.length} 项）：
         </div>` + spaceLine +
        plan.map(p => `<div style="font-size:11.5px">
            <code>${esc2(p.name)}</code>
            <span style="color:var(--text-muted)">${esc2(humanSize(p.bytes))}</span>
          </div>`).join("");
      this._ddPlan = r;
    } catch (e) {
      box.innerHTML = `<div style="font-size:11.5px;color:var(--red)">${esc2(errText(e))}</div>`;
      this._ddPlan = null;
    }
  },

  /** 真搬。二次确认里必须写明「旧目录不删」与「要重启」。 */
  async migrateDataDir() {
    const inp = document.getElementById("set-datadir-path");
    const path = (inp && inp.value || "").trim();
    if (!path) { toast("请先填新路径", "warn"); return; }
    const plan = this._ddPlan;
    if (!plan) {
      if (!await confirmDialog("还没检查",
          "建议先点「检查」看看会搬什么。确定直接搬？")) return;
    } else {
      const okGo = await confirmDialog("确认迁移数据目录",
        `将把 <b>${esc2(plan.total_human || "?")}</b> 搬到：<br>
         <code>${esc2(path)}</code><br><br>
         流程是「复制 → 校验文件数与大小 → 才切换」。<br>
         <b>旧目录不会删</b>，会改名成 <code>*.migrated-时间戳</code> 留在原地。<br>
         搬完需要<b>重启工具</b>才生效。`);
      if (!okGo) return;
    }
    try {
      const r = await API.datadirMigrate(path, false);
      // ★ 2026-10-18：后端可能返回 note（例如旧目录被占用、没能改名）——
      //   那是**用户需要知道**的事实（否则他以为 C 盘空间腾出来了）。
      const kept = r.old_kept
        ? `<br>旧目录已改名保留在：<br><code>${esc2(r.old_kept)}</code><br>
           确认新位置一切正常后，你可以手动删掉它。`
        : (r.note ? `<br><b>注意</b>：${esc2(r.note)}` : "");
      await showModalDone("迁移完成",
        `已搬 <b>${esc2(r.total_human || "?")}</b>（${r.moved.length} 项），校验通过。${kept}
         <br><br><b>请重启工具</b>让新路径生效。`);
      this._ddPlan = null;
      if (inp) inp.value = path;
    } catch (e) { toast("迁移失败：" + errText(e), "error"); }
  },

  async resetDataDir() {
    if (!await confirmDialog("恢复默认位置",
        "这会清掉「自定义数据目录」这个设置，<b>不会搬动任何文件</b>。<br><br>之后可以再手动把默认位置填进上面的输入框搬回去（有校验和回滚）。确定？")) return;
    try {
      const r = await API.datadirReset();
      toast("已切回默认位置，重启后生效", "ok");
      const inp = document.getElementById("set-datadir-path");
      if (inp) inp.value = "";
      this.loadDataDirInfo();
      return r;
    } catch (e) { toast("操作失败：" + errText(e), "error"); }
  },

  // ---------- C4：临时文件 ----------
  async loadTmpUsage() {
    const inp = document.getElementById("set-tmp-usage");
    if (!inp) return;
    try {
      const r = await API.tmpUsage();
      // ★ 残留文件数 = **所有**临时目录之和（后端把每个目录都列成一个对象，
      //   含 zip 解压残留 extract）。**不要**只加 upload+import —— 那样会出现
      //   「total_bytes 有值、残留数却更小」的错位。按对象自动汇总，后端加目录也不用改这里。
      const n = Object.keys(r).reduce((s, k) =>
        s + ((r[k] && typeof r[k] === "object" && "files" in r[k]) ? r[k].files : 0), 0);
      inp.value = n ? `${humanSize(r.total_bytes)}（${n} 个残留文件）` : "干净，没有残留";
    } catch (e) {
      inp.value = "读取失败：" + errText(e);
    }
  },

  async cleanTmp() {
    try {
      const r = await API.cleanTmp(0);
      toast(r.removed
        ? `已清理 ${r.removed} 项，释放 ${humanSize(r.freed_bytes)}`
        : "没有需要清理的临时文件", "ok");
      this.loadTmpUsage();
    } catch (e) { toast("清理失败：" + errText(e), "error"); }
  },

  /** 填完目录立刻探测能看到哪些范围，让用户存盘前就知道结果。 */
  async validate(gameDir) {
    const hint = document.getElementById("set-game-hint");
    const box = document.getElementById("set-scopes");
    if (!hint) return true;
    if (!gameDir) { hint.textContent = ""; if (box) box.innerHTML = ""; return true; }
    try {
      const r = await API.discoverScopes(gameDir);
      const scopes = r.scopes || [];
      const rows = scopes.map(s => `<div class="scope-row">
          <span class="k">${esc2(s.label)}</span>
          <span class="v">${s.plugin_total} 插件（启用 ${s.plugin_enabled}）
            ${s.has_own_config ? " · 有独立 d2rloader.toml" : ""}</span>
        </div>`).join("");
      if (box) {
        box.innerHTML = scopes.length
          ? `<div class="scope-preview-title">发现 ${scopes.length} 个作用范围：</div>${rows}`
          : "";
      }
      const lf = r.loader_files || {};
      const have = Object.keys(lf).filter(k => lf[k]);
      if (scopes.length) {
        hint.className = "modal-hint ok";
        hint.textContent = "✓ 目录有效" +
          (have.length ? `，三件套：${have.join("、")}` : "（没找到 D2RLoader 三件套）");
        return true;
      }
      hint.className = "modal-hint warn";
      hint.textContent = "✗ 没找到 d2rloader 目录。请确认选的是「游戏根目录」" +
        "（里面能看到 d2rloader\\、Mods\\、D2RLoader.exe）。";
      return false;
    } catch (e) {
      hint.className = "modal-hint warn";
      hint.textContent = "校验失败：" + errText(e);
      return false;
    }
  },

  async save() {
    const gameDir = document.getElementById("set-game").value.trim();
    if (gameDir) {
      const ok = await this.validate(gameDir);
      if (!ok) { toast("目录校验未通过，请检查后重试", "warn"); return; }
    }
    // I2：主题只由「跟随系统」复选框决定。
    //  - 勾选 → "system"；
    //  - 未勾选 → 保留当前**实际生效**的亮/暗（当前是 system 时固化为它解析出的亮/暗）。
    const sysOn = document.getElementById("set-theme-system").checked;
    const curTheme = Theme.current();
    const theme = sysOn ? "system"
                        : (curTheme === "system" ? Theme.resolve("system") : curTheme);
    const settings = {
      game_dir: gameDir,
      engine: document.getElementById("set-engine").value,
      target_lang: document.getElementById("set-lang").value,
      baidu_appid: document.getElementById("set-baidu-appid").value.trim(),
      baidu_secret: document.getElementById("set-baidu-secret").value,
      ai_base_url: document.getElementById("set-ai-url").value.trim(),
      ai_api_key: document.getElementById("set-ai-key").value,
      ai_model: document.getElementById("set-ai-model").value.trim(),
      use_browser: document.getElementById("set-browser").value === "1",
      theme: theme,
    };
    try {
      const r = await API.saveSettings(settings);
      closeModal();
      App.settings = await API.getSettings();
      App.currentScope = r.current;
      Theme.apply(theme);
      Theme._watchSystem();
      await loadScopes();
      updateStatus();
      await refreshCurrentPage();
      toast(`设置已保存（发现 ${(r.scopes || []).length} 个作用范围）`, "ok");
    } catch (e) { toast("保存失败：" + errText(e), "error"); }
  },

  // ---- I1：脏检查（初值 = 回填进 DOM 后的快照；比对设置弹窗里全部可编辑项）----

  /** 当前 DOM 里全部可编辑字段的值快照（密钥字段 value 留空=未改，读到 ""）。 */
  _snapshot() {
    const g = (id) => (document.getElementById(id) || {}).value ?? "";
    return {
      game_dir: g("set-game").trim(),
      engine: g("set-engine"),
      target_lang: g("set-lang"),
      baidu_appid: g("set-baidu-appid").trim(),
      baidu_secret: g("set-baidu-secret"),
      ai_base_url: g("set-ai-url").trim(),
      ai_api_key: g("set-ai-key"),
      ai_model: g("set-ai-model").trim(),
      use_browser: g("set-browser") === "1",
      theme_system: !!(document.getElementById("set-theme-system") || {}).checked,
    };
  },

  /** 是否相对 `_initial` 有改动（`_initial` 未设置时视为不脏）。 */
  _dirty() {
    if (!this._initial) return false;
    const c = this._snapshot();
    return Object.keys(c).some(k => c[k] !== this._initial[k]);
  },

  /** 取消：有未保存修改先询问，确认放弃才关闭（不落盘）。 */
  cancel() {
    if (this._dirty() && !window.confirm("设置有未保存的修改，确定放弃吗？")) return;
    closeModal();
  },
};

window.Settings = Settings;
