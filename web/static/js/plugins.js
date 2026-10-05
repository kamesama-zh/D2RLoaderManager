// ===== 插件管理页 =====
const Plugins = {
  data: null,

  async load() {
    const page = document.getElementById("page-plugins");
    if (!page) return;
    // 先渲染加载态：接口慢时不能是一片空白，那看起来就像程序坏了
    page.innerHTML = `
      <div class="loading-state">
        <div class="spinner"></div>
        <div class="title">正在读取插件列表…</div>
      </div>`;
    try {
      const data = await API.getPlugins(scopeQuery());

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
            <span>🔍</span>
            <input type="text" id="plugin-search" placeholder="搜索插件...">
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
      this.loadSummaries();
    } catch (e) {
      page.innerHTML = `
        <div class="empty-state">
          <div class="icon">⚠️</div>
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
  renderNotices(data) {
    let html = "";
    const d = data.dangling || {};
    const order = (d.load_order && d.load_order.dangling) || [];
    const binds = (d.bindings && d.bindings.dangling) || [];
    if (order.length || binds.length) {
      const items = [];
      order.forEach(x => items.push(`<code>load_order</code> 里的 <b>${esc2(x)}</b>（该插件当前不在本范围）`));
      binds.forEach(x => items.push(`按键绑定 <code>${esc2(x)}</code>（游戏里对应按键会失效）`));
      html += `
        <div class="notice warn">
          <div class="notice-title">⚠️ 发现 ${items.length} 处失效引用</div>
          <div class="notice-body">${items.map(t => "• " + t).join("<br>")}</div>
          <div class="notice-hint">通常发生在「插件被删掉/切走了，但配置里还引用着它」。装回该插件即可；确认不需要则忽略。</div>
        </div>`;
    }
    const lo = data.load_order || {};
    if (lo.set) {
      html += `<div class="notice info">
        <div class="notice-title">插件加载顺序已设置（${lo.set.length} 项）</div>
        <div class="notice-body">${lo.set.map(x => esc2(x)).join(" → ")}</div>
        <div class="notice-hint">来源：d2rloader.toml 的 <code>load_order</code></div>
      </div>`;
    }
    if ((data.extra_files || []).length) {
      html += `<div class="notice">
        <div class="notice-title">plugins/ 下 ${data.extra_files.length} 个非插件文件（原样保留，不会被启停影响）</div>
        <div class="notice-body">${data.extra_files.map(f => esc2(f.name)).join("、")}</div>
      </div>`;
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
      const meta = p.enabled
        ? `${sizeKB} KB · ${date}`
        : `已禁用 · ${sizeKB} KB · ${date}`;
      const title = p.display_name || p.stem || p.name;
      const authorHtml = p.author
        ? `<span class="src">${esc2(p.author)}</span>` : "";
      return `
        <div class="plugin-row${p.enabled ? "" : " disabled"}" data-name="${esc2(p.name)}">
          <div class="switch ${p.enabled ? "on" : ""}" title="${p.enabled ? "点击禁用" : "点击启用"}"
               onclick="Plugins.toggleByIndex(${i}, ${!p.enabled})">
            <div class="knob"></div>
          </div>
          <div class="info">
            <div class="name">${esc2(title)} ${authorHtml}
              <button class="btn-icon" title="重命名" onclick="Plugins.editNameByIndex(${i})">✎</button>
            </div>
            <div class="stem-hint src">文件名：${esc2(p.name)}</div>
            <div class="summary">${esc2(p.summary || "")}</div>
            <div class="meta">${meta}</div>
            ${idHtml}
          </div>
          ${configHtml}
        </div>
      `;
    }).join("");
  },

  // 插件名中文摘要：走翻译引擎（命中缓存即时返回），失败静默不打断列表
  async loadSummaries() {
    try {
      const r = await API.summaries(scopeQuery());
      if (r.error) return;
      const map = r.summaries || {};
      (this.plugins || []).forEach(p => { p.summary = map[p.name] || ""; });
      this.renderList(this.plugins || []);
    } catch (e) { /* 静默降级 */ }
  },

  bindEvents() {
    document.getElementById("plugin-search")?.addEventListener("input", () => {
      this.renderList(this.plugins || []);
    });
    document.getElementById("btn-refresh")?.addEventListener("click", () => this.load());
    document.getElementById("btn-add-plugin")?.addEventListener("click", () => this.addFlow());
    document.getElementById("btn-open-folder")?.addEventListener("click", () => this.openFolder());
    document.getElementById("btn-disable-all")?.addEventListener("click", () => this.disableAll());
    document.getElementById("btn-enable-all")?.addEventListener("click", async () => {
      try {
        const r = await API.enableAll(scopeQuery());
        await this.reload();
        toast(r.enabled && r.enabled.length
          ? `已启用 ${r.enabled.length} 个插件` : "没有需要启用的插件", "ok");
      } catch (e) { toast("操作失败：" + errText(e), "error"); }
    });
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
    if (!cur) { toast("请先在设置里配置游戏目录", "error"); return; }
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
    if (!p) { toast("插件不存在（列表可能已刷新）", "error"); return; }
    showModal(`
      <div class="modal-title">同名文件冲突</div>
      <div class="confirm-msg">
        「${esc2(p.name)}」${enable ? "启用" : "禁用"}后的目标文件名已被占用，且**内容不同**。<br>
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

  /** H1：按下标发起手动关联（stem 不进内联事件属性）。 */
  async associateByIndex(i) {
    const p = (this.plugins || [])[i];
    if (!p) return;
    this._pendingAssocIndex = i;
    try {
      const data = await API.getConfigs(scopeQuery());
      const configs = data.configs || [];
      showModal(`
        <div class="modal-title">手动关联配置文件</div>
        <div class="modal-body">
          <div class="modal-field">
            <label>选择配置文件</label>
            <select id="assoc-select" style="width:100%">
              ${configs.map(c => `<option value="${esc2(c)}">${esc2(c)}</option>`).join("")
                || '<option value="">（该范围下没有配置文件）</option>'}
            </select>
          </div>
          <div class="modal-hint">
            正在关联「${esc2(p.display_name || p.name)}」；关联表按作用范围分开保存：
            这里选的是「${esc2(currentScopeObj()?.label || "-")}」范围内的配置。
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" onclick="closeModal()">取消</button>
          <button class="btn primary" onclick="Plugins.doAssociate()">确定</button>
        </div>
      `);
    } catch (e) { toast("加载配置列表失败：" + errText(e), "error"); }
  },

  async doAssociate() {
    const i = this._pendingAssocIndex;
    const p = (this.plugins || [])[i];
    const sel = document.getElementById("assoc-select");
    const config = sel && sel.value;
    closeModal();
    if (!config || !p) return;
    try {
      await API.associate(p.stem, config, scopeQuery());
      await this.reload();
      toast("已关联", "ok");
    } catch (e) { toast("关联失败：" + errText(e), "error"); }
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
            <button class="btn" onclick="Settings.browse()">浏览…</button>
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
          <div class="modal-hint">亮/暗切换请用菜单栏最右的 ☀/🌙 按钮。</div>
        </div>
        <div class="modal-hint" id="set-datadir"></div>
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
          "（仍可使用）。建议改成上层的**游戏目录**，这样能自动发现各模组。";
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
      hint.textContent = "✗ 没找到 d2rloader 目录。请确认选的是**游戏根目录**" +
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
      if (!ok) { toast("目录校验未通过，请检查后重试", "error"); return; }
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
