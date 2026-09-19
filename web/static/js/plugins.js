// ===== 插件管理页 =====
const Plugins = {
  async load() {
    const page = document.getElementById("page-plugins");
    // 先渲染加载态：接口慢时不能是一片空白，那看起来就像程序坏了
    page.innerHTML = `
      <div class="loading-state">
        <div class="spinner"></div>
        <div class="title">正在读取插件列表…</div>
      </div>`;
    try {
      const data = await API.getPlugins();

      if (!data.configured) {
        const missing = (data.missing || []).length
          ? `<div class="desc">该目录下缺少：${data.missing.join("、")}</div>` : "";
        page.innerHTML = `
          <div class="empty-state">
            <div class="icon">📦</div>
            <div class="title">未配置 D2RLoader 目录</div>
            <div class="desc">在设置里选择 D2RLoader 根目录后，插件列表将显示在这里</div>
            ${missing}
            <button class="btn primary" onclick="Settings.open()">打开设置</button>
          </div>
        `;
        return;
      }

      const stats = data.stats;
      page.innerHTML = `
        <div class="toolbar">
          <div class="search-box">
            <span>🔍</span>
            <input type="text" id="plugin-search" placeholder="搜索插件...">
          </div>
          <button class="btn primary" id="btn-add-plugin">＋ 添加插件</button>
          <button class="btn" id="btn-enable-all">全部启用</button>
          <button class="btn" id="btn-refresh">刷新</button>
          <div class="spacer"></div>
        </div>
        <div class="scroll-area">
          <div class="plugin-list" id="plugin-list"></div>
          <div class="plugin-stats">
            <span>共 ${stats.total} 个</span>
            <span class="stat-on">已启用 ${stats.enabled}</span>
            <span class="stat-off">已禁用 ${stats.disabled}</span>
          </div>
        </div>
      `;
      this.plugins = data.plugins;
      this.renderList(data.plugins);
      this.bindEvents();
    } catch (e) {
      page.innerHTML = `
        <div class="empty-state">
          <div class="icon">⚠️</div>
          <div class="title">加载失败</div>
          <div class="desc">${errText(e)}</div>
          <button class="btn" onclick="Plugins.load()">重试</button>
          <button class="btn primary" onclick="Settings.open()">打开设置</button>
        </div>`;
    }
  },

  renderList(plugins) {
    const list = document.getElementById("plugin-list");
    if (!list) return;
    const search = (document.getElementById("plugin-search")?.value || "").toLowerCase();
    const filtered = search
      ? plugins.filter(p => p.name.toLowerCase().includes(search) ||
          (p.summary || "").toLowerCase().includes(search))
      : plugins;
    if (filtered.length === 0) {
      list.innerHTML = `<div class="empty-state"><div class="title">没有匹配的插件</div></div>`;
      return;
    }

    list.innerHTML = filtered.map(p => {
      const sizeKB = (p.size / 1024).toFixed(0);
      const date = new Date(p.mtime * 1000).toLocaleDateString("zh-CN");
      const configHtml = p.config_path
        ? `<span class="config-link" onclick="Plugins.openConfig('${p.config_path.replace(/\\/g, "\\\\")}')">${p.config_name}</span>`
        : `<span class="no-config">无配置文件 · <span class="config-link" onclick="Plugins.associate('${p.stem}')">手动关联</span></span>`;
      const meta = p.enabled
        ? `${sizeKB} KB · ${date}`
        : `已禁用 · ${sizeKB} KB · ${date}`;
      return `
        <div class="plugin-row${p.enabled ? "" : " disabled"}" data-name="${p.name}">
          <div class="switch ${p.enabled ? "on" : ""}" title="${p.enabled ? "点击禁用" : "点击启用"}"
               onclick="Plugins.toggle('${p.name}', ${!p.enabled})">
            <div class="knob"></div>
          </div>
          <div class="info">
            <div class="name">${p.name}</div>
            <div class="summary">${p.summary || ""}</div>
            <div class="meta">${meta}</div>
          </div>
          ${configHtml}
        </div>
      `;
    }).join("");
  },

  // 插件名中文摘要：走翻译引擎（命中缓存即时返回），失败静默不打断列表
  async loadSummaries() {
    try {
      const r = await API.get("/api/plugins/summaries");
      if (r.error) return;
      const map = r.summaries || {};
      (this.plugins || []).forEach(p => { p.summary = map[p.name] || ""; });
      this.renderList(this.plugins || []);
    } catch (e) { /* 静默降级 */ }
  },

  bindEvents() {    document.getElementById("plugin-search")?.addEventListener("input", () => {
      this.renderList(this.plugins || []);
    });
    document.getElementById("btn-refresh")?.addEventListener("click", () => this.load());
    document.getElementById("btn-add-plugin")?.addEventListener("click", () => this.addFlow());
    document.getElementById("btn-enable-all")?.addEventListener("click", async () => {
      try {
        await API.enableAll();
        await this.load();
        toast("已全部启用", "ok");
      } catch (e) { toast("操作失败：" + errText(e), "error"); }
    });
  },

  async toggle(name, enable) {
    // 点即生效（PRD 确认），失败才提示
    try {
      await API.togglePlugin(name, enable);
      await this.load();
    } catch (e) {
      const msg = errText(e);
      toast(msg.indexOf("占用") >= 0 || msg.indexOf("游戏") >= 0
        ? "插件文件被占用，请先关闭游戏后重试" : "操作失败：" + msg, "error");
      await this.load();
    }
  },

  async openConfig(path) {
    await window.openFile(path);
  },

  async associate(stem) {
    try {
      const data = await API.getConfigs();
      const configs = data.configs || [];
      showModal(`
        <div class="modal-title">手动关联配置文件</div>
        <div class="modal-body">
          <div class="modal-field">
            <label>选择配置文件</label>
            <select id="assoc-select" style="width:100%">
              ${configs.map(c => `<option value="${c}">${c}</option>`).join("") || '<option value="">（该目录下没有配置文件）</option>'}
            </select>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" onclick="closeModal()">取消</button>
          <button class="btn primary" onclick="Plugins.doAssociate('${stem}')">确定</button>
        </div>
      `);
    } catch (e) { toast("加载配置列表失败：" + errText(e), "error"); }
  },

  async doAssociate(stem) {
    const sel = document.getElementById("assoc-select");
    const config = sel && sel.value;
    closeModal();
    if (!config) return;
    try {
      await API.associate(stem, config);
      await this.load();
      toast("已关联", "ok");
    } catch (e) { toast("关联失败：" + errText(e), "error"); }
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
    const call = (mode) => paths ? API.addPluginPaths(paths, mode) : API.addPlugins(files, mode);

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
    const names = conflicts.map(n => `• ${n}`).join("<br>");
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
      if (pend.paths) await API.addPluginPaths(pend.paths, mode);
      else await API.addPlugins(pend.files, mode);
      await this.load();
      toast(mode === "overwrite" ? "已覆盖同名插件" : "已保留两者（新文件改名）", "ok");
    } catch (e) { toast("添加失败：" + errText(e), "error"); }
  },

  pickFilesViaInput() {
    return new Promise(resolve => {
      const input = document.createElement("input");
      input.type = "file";
      input.multiple = true;
      input.accept = ".dll,.mpq,.zip";
      input.onchange = (e) => resolve(e.target.files.length ? Array.from(e.target.files) : null);
      input.oncancel = () => resolve(null);
      input.click();
    });
  },
};

window.Plugins = Plugins;

// ===== 设置弹窗 =====
const Settings = {
  async open() {
    showModal(`
      <div class="modal-title">设置</div>
      <div class="modal-body">
        <div class="modal-field">
          <label>D2RLoader 根目录</label>
          <div class="field-row">
            <input type="text" id="set-root" placeholder="H:\\gamess\\D2r3.29777\\d2rloader">
            <button class="btn" onclick="Settings.browse()">浏览…</button>
          </div>
          <div class="modal-hint" id="set-root-hint"></div>
        </div>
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
        <div class="modal-hint" id="set-datadir"></div>
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn primary" onclick="Settings.save()">保存</button>
      </div>
    `);
    await this.fill();
  },

  async fill() {
    try {
      const s = await API.getSettings();
      App.settings = s;
      document.getElementById("set-root").value = s.d2r_root || "";
      document.getElementById("set-engine").value = s.engine || "baidu";
      document.getElementById("set-lang").value = s.target_lang || "zh";
      document.getElementById("set-baidu-appid").value = s.baidu_appid || "";
      document.getElementById("set-ai-url").value = s.ai_base_url || "";
      document.getElementById("set-ai-model").value = s.ai_model || "";
      document.getElementById("set-browser").value = s.use_browser ? "1" : "0";
      const meta = App.meta || {};
      document.getElementById("set-datadir").textContent =
        "数据目录：" + (meta.data_dir || "未知") +
        (meta.frozen ? "（打包运行时设置保存在此，不会随程序关闭丢失）" : "");
      document.getElementById("set-baidu-secret").placeholder =
        s.baidu_secret_masked ? "已保存（" + s.baidu_secret_masked + "），留空表示不修改" : "未设置";
      document.getElementById("set-ai-key").placeholder =
        s.ai_api_key_masked ? "已保存（" + s.ai_api_key_masked + "），留空表示不修改" : "未设置";
      if (s.d2r_root) this.validate(s.d2r_root);
    } catch (e) { toast("读取设置失败：" + errText(e), "error"); }
  },

  async browse() {
    const dir = await Bridge.pickFolder();
    if (dir) {
      document.getElementById("set-root").value = dir;
      this.validate(dir);
    } else if (!Bridge.ready) {
      toast("浏览器模式无法选择目录，请手动填写路径");
    }
  },

  async validate(root) {
    const hint = document.getElementById("set-root-hint");
    if (!hint) return true;
    if (!root) { hint.textContent = ""; return true; }
    try {
      const r = await API.validateRoot(root);
      if (r.ok) {
        hint.className = "modal-hint ok";
        hint.textContent = "✓ 已找到 plugins/ 与 config/ 子目录";
        return true;
      }
      hint.className = "modal-hint warn";
      hint.textContent = "✗ 缺少：" + (r.missing || []).join("、") + "，请重新选择";
      return false;
    } catch (e) {
      hint.className = "modal-hint warn";
      hint.textContent = "校验失败：" + errText(e);
      return false;
    }
  },

  async save() {
    const root = document.getElementById("set-root").value.trim();
    if (root) {
      const ok = await this.validate(root);
      if (!ok) { toast("目录校验未通过，请检查后重试", "error"); return; }
    }
    const settings = {
      d2r_root: root,
      engine: document.getElementById("set-engine").value,
      target_lang: document.getElementById("set-lang").value,
      baidu_appid: document.getElementById("set-baidu-appid").value.trim(),
      baidu_secret: document.getElementById("set-baidu-secret").value,
      ai_base_url: document.getElementById("set-ai-url").value.trim(),
      ai_api_key: document.getElementById("set-ai-key").value,
      ai_model: document.getElementById("set-ai-model").value.trim(),
      use_browser: document.getElementById("set-browser").value === "1",
    };
    try {
      await API.saveSettings(settings);
      closeModal();
      App.settings = await API.getSettings();
      updateStatus();
      await Plugins.load();
      toast("设置已保存", "ok");
    } catch (e) { toast("保存失败：" + errText(e), "error"); }
  },
};

window.Settings = Settings;
