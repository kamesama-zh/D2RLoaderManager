// ===== ConfigView 主逻辑 =====

// ---- API 封装 ----
const API = {
  async get(url) {
    const r = await fetch(url);
    if (!r.ok) throw await r.json().catch(() => ({detail: r.statusText}));
    return r.json();
  },
  async post(url, body, isForm) {
    const opt = { method: "POST" };
    if (isForm) opt.body = body;
    else { opt.headers = {"Content-Type": "application/json"}; opt.body = JSON.stringify(body); }
    const r = await fetch(url, opt);
    if (!r.ok) throw await r.json().catch(() => ({detail: r.statusText}));
    return r.json();
  },
  open(path) { return this.post("/api/open?path=" + encodeURIComponent(path), {}); },
  getTab(id) { return this.get(`/api/tab/${id}`); },
  updateEntry(id, idx, value, items) {
    return this.post(`/api/tab/${id}/update`, {idx, value, items});
  },
  addEntry(id, atIdx, key, value, comment) {
    return this.post(`/api/tab/${id}/add`, {at_idx: atIdx, key, value, comment});
  },
  deleteEntry(id, idx) { return this.post(`/api/tab/${id}/delete`, {idx}); },
  undo(id) { return this.post(`/api/tab/${id}/undo`, {}); },
  save(id) { return this.post(`/api/tab/${id}/save`, {}); },
  writeback(id, idx, text) { return this.post(`/api/tab/${id}/writeback`, {idx, text}); },
  writebackAll(id, items) { return this.post(`/api/tab/${id}/writeback-all`, {items}); },
  closeTab(id) { return this.post(`/api/tab/${id}/force-close`, {}); },
  getPlugins() { return this.get("/api/plugins"); },
  togglePlugin(name, enable) { return this.post("/api/plugins/toggle", {name, enable}); },
  enableAll() { return this.post("/api/plugins/enable-all", {}); },
  addPlugins(files, mode) {
    const fd = new FormData();
    files.forEach(f => fd.append("files", f));
    const url = mode ? `/api/plugins/add-resolved?mode=${mode}` : "/api/plugins/add";
    return this.post(url, fd, true);
  },
  getConfigs() { return this.get("/api/plugins/configs"); },
  associate(stem, config) {
    return this.post(`/api/plugins/associate?stem=${encodeURIComponent(stem)}&config_name=${encodeURIComponent(config)}`, {});
  },
  getSettings() { return this.get("/api/settings"); },
  saveSettings(settings) { return this.post("/api/settings", {settings}); },
  validateRoot(root) { return this.post(`/api/settings/validate-root?root=${encodeURIComponent(root)}`, {}); },
};

// ---- 应用状态 ----
const App = {
  tabs: new Map(),     // tabId -> {id, name, path, fmt, modified, data}
  currentTab: null,
  currentPage: "plugins",
  ws: null,            // WebSocket
};

// ---- 导航 ----
function switchPage(page) {
  App.currentPage = page;
  document.querySelectorAll(".nav-btn").forEach(b => {
    b.classList.toggle("active", b.dataset.page === page);
  });
  document.querySelectorAll(".page").forEach(p => p.classList.remove("active"));
  document.getElementById("page-" + page).classList.add("active");
}

document.querySelectorAll(".nav-btn").forEach(btn => {
  btn.addEventListener("click", () => switchPage(btn.dataset.page));
});

// ---- 标签页管理 ----
function renderTabList() {
  const list = document.getElementById("tab-list");
  list.innerHTML = "";
  App.tabs.forEach(tab => {
    const item = document.createElement("div");
    item.className = "tab-item" + (tab.id === App.currentTab ? " active" : "") +
      (tab.modified ? " modified" : "");
    item.innerHTML = `
      <span class="dot"></span>
      <span class="name" title="${tab.path}">${tab.name}</span>
      <button class="close">×</button>
    `;
    item.addEventListener("click", () => selectTab(tab.id));
    item.querySelector(".close").addEventListener("click", async (e) => {
      e.stopPropagation();
      if (tab.modified) {
        if (!await confirmDialog("有未保存的修改", `「${tab.name}」有未保存的修改，确定关闭？`)) return;
      }
      await API.closeTab(tab.id);
      App.tabs.delete(tab.id);
      if (App.currentTab === tab.id) App.currentTab = null;
      renderTabList();
      if (App.tabs.size > 0) selectTab(App.tabs.keys().next().value);
      else switchPage("plugins");
    });
    list.appendChild(item);
  });
}

async function selectTab(tabId) {
  App.currentTab = tabId;
  renderTabList();
  switchPage("editor");
  const tab = App.tabs.get(tabId);
  if (!tab) return;
  const data = await API.getTab(tabId);
  tab.data = data.data;
  tab.modified = data.modified;
  Editor.render(data);
  updateStatus();
  // 自动后台翻译
  Editor.autoTranslate(tabId);
}

// ---- 状态栏 ----
function updateStatus() {
  const tab = App.tabs.get(App.currentTab);
  document.getElementById("status-file").textContent =
    tab ? tab.name : "就绪";
  document.getElementById("status-fmt").textContent =
    tab ? tab.fmt.toUpperCase() : "—";
  document.getElementById("status-count").textContent =
    tab && tab.data ? `${tab.data.entry_count} 项` : "0 项";
  document.getElementById("status-modified").textContent =
    tab && tab.modified ? "● 未保存" : "";

  const root = localStorage.getItem("d2r_root") || "";
  document.getElementById("root-display").textContent =
    root ? "D2R: " + root : "未配置 D2RLoader 目录";
}

// ---- 模态弹窗 ----
function showModal(html) {
  document.getElementById("modal-box").innerHTML = html;
  document.getElementById("modal-overlay").style.display = "flex";
}

function closeModal() {
  document.getElementById("modal-overlay").style.display = "none";
}

document.getElementById("modal-overlay").addEventListener("click", (e) => {
  if (e.target.id === "modal-overlay") closeModal();
});

function confirmDialog(title, msg) {
  return new Promise(resolve => {
    showModal(`
      <div class="modal-title">${title}</div>
      <div class="confirm-msg">${msg}</div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal(); window._confirmResolve(false)">取消</button>
        <button class="btn primary" onclick="closeModal(); window._confirmResolve(true)">确定</button>
      </div>
    `);
    window._confirmResolve = resolve;
  });
}

// ---- 打开文件 ----
async function openFile(path) {
  try {
    const r = await API.open(path);
    App.tabs.set(r.tab_id, {
      id: r.tab_id, name: r.name, path: r.path,
      fmt: r.fmt, modified: false, data: r.data
    });
    App.currentTab = r.tab_id;
    renderTabList();
    await selectTab(r.tab_id);
  } catch (e) {
    alert("打开失败: " + (e.detail || e.message || JSON.stringify(e)));
  }
}

// ---- 文件选择 ----
document.getElementById("nav-editor").addEventListener("dblclick", () => {
  document.getElementById("file-input").click();
});

// 创建隐藏文件输入
const fileInput = document.createElement("input");
fileInput.type = "file";
fileInput.accept = ".toml,.cfg,.config,.ini,.conf";
fileInput.style.display = "none";
fileInput.addEventListener("change", async (e) => {
  if (e.target.files.length > 0) {
    await openFile(e.target.files[0].path);
    e.target.value = "";
  }
});
document.body.appendChild(fileInput);

// 快捷键
document.addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.metaKey) {
    if (e.key === "o") { e.preventDefault(); fileInput.click(); }
    if (e.key === "s" && App.currentTab) { e.preventDefault(); saveCurrent(); }
    if (e.key === "z" && App.currentTab) { e.preventDefault(); undoCurrent(); }
    if (e.key === "f") { e.preventDefault(); document.querySelector(".search-box input")?.focus(); }
  }
  if (e.key === "F5" && App.currentTab) { e.preventDefault(); Editor.translateAll(); }
});

async function saveCurrent() {
  if (!App.currentTab) return;
  try {
    await API.save(App.currentTab);
    App.tabs.get(App.currentTab).modified = false;
    renderTabList();
    updateStatus();
  } catch (e) {
    alert("保存失败: " + (e.detail || JSON.stringify(e)));
  }
}

async function undoCurrent() {
  if (!App.currentTab) return;
  try {
    const r = await API.undo(App.currentTab);
    if (r.ok) {
      App.tabs.get(App.currentTab).data = r.data;
      App.tabs.get(App.currentTab).modified = true;
      Editor.render({tab_id: App.currentTab, data: r.data});
      renderTabList();
      updateStatus();
    }
  } catch (e) { alert("撤销失败: " + JSON.stringify(e)); }
}

// ---- 初始化 ----
async function init() {
  // 加载设置
  try {
    const s = await API.getSettings();
    const root = s.d2r_root || "";
    if (root) localStorage.setItem("d2r_root", root);
    updateStatus();
  } catch (e) {}

  // 加载插件页
  await Plugins.load();
}

// 暴露给子模块
window.App = App;
window.API = API;
window.switchPage = switchPage;
window.openFile = openFile;
window.saveCurrent = saveCurrent;
window.undoCurrent = undoCurrent;
window.updateStatus = updateStatus;
window.renderTabList = renderTabList;
window.showModal = showModal;
window.closeModal = closeModal;
window.confirmDialog = confirmDialog;
window.fileInput = fileInput;

init();
