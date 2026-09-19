// ===== 插件管理页 =====
const Plugins = {
  async load() {
    const page = document.getElementById("page-plugins");
    try {
      const data = await API.getPlugins();

      if (!data.configured) {
        page.innerHTML = `
          <div class="empty-state">
            <div class="icon">📦</div>
            <div class="title">未配置 D2RLoader 目录</div>
            <div class="desc">在设置里选择 D2RLoader 根目录后，插件列表将显示在这里</div>
            <button class="btn primary" onclick="Settings.open()">打开设置</button>
          </div>
        `;
        return;
      }

      const stats = data.stats;
      let html = `
        <div class="toolbar">
          <div class="search-box">
            <span>🔍</span>
            <input type="text" id="plugin-search" placeholder="搜索插件...">
          </div>
          <button class="btn primary" id="btn-add-plugin">＋ 添加插件</button>
          <button class="btn" id="btn-enable-all">全部启用</button>
          <div class="spacer"></div>
        </div>
        <div class="scroll-area">
          <div class="plugin-list" id="plugin-list"></div>
          <div class="plugin-stats">
            <span>共 ${stats.total} 个</span>
            <span style="color:var(--green)">已启用 ${stats.enabled}</span>
            <span style="color:var(--text-muted)">已禁用 ${stats.disabled}</span>
          </div>
        </div>
      `;
      page.innerHTML = html;

      this.renderList(data.plugins);
      this.bindEvents();
    } catch (e) {
      page.innerHTML = `<div class="empty-state"><div class="title">加载失败: ${e.detail || e}</div></div>`;
    }
  },

  renderList(plugins) {
    const list = document.getElementById("plugin-list");
    const search = document.getElementById("plugin-search")?.value.toLowerCase() || "";
    const filtered = search
      ? plugins.filter(p => p.name.toLowerCase().includes(search))
      : plugins;

    list.innerHTML = filtered.map(p => {
      const sizeKB = (p.size / 1024).toFixed(0);
      const date = new Date(p.mtime * 1000).toLocaleDateString("zh-CN");
      const configHtml = p.config_path
        ? `<span class="config-link" onclick="Plugins.openConfig('${p.config_path}')">${p.config_name}</span>`
        : `<span class="no-config">无配置 · <span class="config-link" onclick="Plugins.associate('${p.stem}')">手动关联</span></span>`;
      return `
        <div class="plugin-row${p.enabled ? "" : " disabled"}" data-name="${p.name}">
          <div class="switch ${p.enabled ? "on" : ""}" onclick="Plugins.toggle('${p.name}', ${!p.enabled})">
            <div class="knob"></div>
          </div>
          <div class="info">
            <div class="name">${p.name}</div>
            <div class="meta">${sizeKB} KB · ${date}</div>
          </div>
          ${configHtml}
        </div>
      `;
    }).join("");
  },

  bindEvents() {
    document.getElementById("plugin-search")?.addEventListener("input", async () => {
      const data = await API.getPlugins();
      this.renderList(data.plugins);
    });

    document.getElementById("btn-add-plugin")?.addEventListener("click", () => {
      const input = document.createElement("input");
      input.type = "file";
      input.multiple = true;
      input.accept = ".dll,.mpq,.zip";
      input.onchange = async (e) => {
        if (e.target.files.length === 0) return;
        await this.addPlugins(Array.from(e.target.files));
      };
      input.click();
    });

    document.getElementById("btn-enable-all")?.addEventListener("click", async () => {
      try {
        await API.enableAll();
        await this.load();
      } catch (e) { alert("操作失败: " + (e.detail || e)); }
    });
  },

  async toggle(name, enable) {
    try {
      await API.togglePlugin(name, enable);
      await this.load();
    } catch (e) {
      const msg = e.detail?.detail || e.detail || e;
      if (msg.includes("占用") || msg.includes("游戏")) {
        alert("插件文件被占用，请先关闭游戏后重试");
      } else {
        alert("操作失败: " + msg);
      }
      await this.load();
    }
  },

  async openConfig(path) {
    await window.openFile(path);
  },

  async associate(stem) {
    try {
      const data = await API.getConfigs();
      const configs = data.configs;
      showModal(`
        <div class="modal-title">手动关联配置文件</div>
        <div class="modal-body">
          <div class="modal-field">
            <label>选择配置文件</label>
            <select id="assoc-select" style="width:100%">
              ${configs.map(c => `<option value="${c}">${c}</option>`).join("")}
            </select>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" onclick="closeModal()">取消</button>
          <button class="btn primary" onclick="Plugins.doAssociate('${stem}')">确定</button>
        </div>
      `);
    } catch (e) { alert("加载配置列表失败"); }
  },

  async doAssociate(stem) {
    const sel = document.getElementById("assoc-select");
    const config = sel.value;
    closeModal();
    try {
      await API.associate(stem, config);
      await this.load();
    } catch (e) { alert("关联失败: " + (e.detail || e)); }
  },

  async addPlugins(files) {
    try {
      const r = await API.addPlugins(files);
      if (r.conflicts && r.conflicts.length > 0) {
        const names = r.conflicts.map(n => `• ${n}`).join("\n");
        showModal(`
          <div class="modal-title">同名插件已存在</div>
          <div class="confirm-msg">以下插件与现有文件同名，请选择处理方式：\n${names}</div>
          <div class="modal-footer">
            <button class="btn" onclick="closeModal()">跳过</button>
            <button class="btn" onclick="Plugins.readdResolve('rename')">两者保留</button>
            <button class="btn danger" onclick="Plugins.readdResolve('overwrite')">覆盖</button>
          </div>
        `);
        window._pendingFiles = files;
      } else {
        await this.load();
      }
    } catch (e) { alert("添加失败: " + (e.detail || e)); }
  },

  async readdResolve(mode) {
    closeModal();
    const files = window._pendingFiles;
    window._pendingFiles = null;
    if (!files) return;
    try {
      await API.addPlugins(files, mode);
      await this.load();
    } catch (e) { alert("添加失败: " + (e.detail || e)); }
  },
};

window.Plugins = Plugins;

// ===== 设置弹窗 =====
const Settings = {
  open() {
    showModal(`
      <div class="modal-title">设置</div>
      <div class="modal-body">
        <div class="modal-field">
          <label>D2RLoader 根目录</label>
          <input type="text" id="set-root" placeholder="H:\\gamess\\D2r3.29777\\d2rloader">
        </div>
        <div class="modal-field">
          <label>翻译引擎</label>
          <select id="set-engine" style="width:100%">
            <option value="baidu">百度翻译</option>
            <option value="ai">AI (OpenAI 兼容)</option>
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
          <input type="password" id="set-baidu-secret" placeholder="••••••（不改保留原值）">
        </div>
        <div class="modal-field">
          <label>AI Base URL</label>
          <input type="text" id="set-ai-url" placeholder="https://api.deepseek.com/v1">
        </div>
        <div class="modal-field">
          <label>AI API Key</label>
          <input type="password" id="set-ai-key" placeholder="••••••（不改保留原值）">
        </div>
        <div class="modal-field">
          <label>AI 模型名</label>
          <input type="text" id="set-ai-model" placeholder="deepseek-chat">
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn primary" onclick="Settings.save()">保存</button>
      </div>
    `);
    this.fill();
  },

  async fill() {
    try {
      const s = await API.getSettings();
      document.getElementById("set-root").value = s.d2r_root || "";
      document.getElementById("set-engine").value = s.engine || "baidu";
      document.getElementById("set-lang").value = s.target_lang || "zh";
      document.getElementById("set-baidu-appid").value = s.baidu_appid || "";
      document.getElementById("set-ai-url").value = s.ai_base_url || "";
      document.getElementById("set-ai-model").value = s.ai_model || "";
    } catch (e) {}
  },

  async save() {
    const settings = {
      d2r_root: document.getElementById("set-root").value.trim(),
      engine: document.getElementById("set-engine").value,
      target_lang: document.getElementById("set-lang").value,
      baidu_appid: document.getElementById("set-baidu-appid").value.trim(),
      baidu_secret: document.getElementById("set-baidu-secret").value,
      ai_base_url: document.getElementById("set-ai-url").value.trim(),
      ai_api_key: document.getElementById("set-ai-key").value,
      ai_model: document.getElementById("set-ai-model").value.trim(),
    };
    try {
      await API.saveSettings(settings);
      closeModal();
      localStorage.setItem("d2r_root", settings.d2r_root);
      updateStatus();
      await Plugins.load();
    } catch (e) { alert("保存失败: " + (e.detail || e)); }
  },
};

window.Settings = Settings;
