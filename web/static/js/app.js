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
  meta() { return this.get("/api/meta"); },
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
  saveAs(id, path) { return this.post(`/api/tab/${id}/save-as`, {path}); },
  clearCache() { return this.post("/api/cache/clear", {}); },
  writeback(id, idx, text) { return this.post(`/api/tab/${id}/writeback`, {idx, text}); },
  writebackAll(id, items) { return this.post(`/api/tab/${id}/writeback-all`, {items}); },
  closeTab(id) { return this.post(`/api/tab/${id}/force-close`, {}); },
  // /close 在标签有未保存修改时返回 409，用于驱动确认流程
  requestClose(id) { return this.post(`/api/tab/${id}/close`, {}); },
  getPlugins() { return this.get("/api/plugins"); },
  togglePlugin(name, enable) { return this.post("/api/plugins/toggle", {name, enable}); },
  enableAll() { return this.post("/api/plugins/enable-all", {}); },
  addPlugins(files, mode) {
    const fd = new FormData();
    files.forEach(f => fd.append("files", f));
    const url = mode ? `/api/plugins/add-resolved?mode=${mode}` : "/api/plugins/add";
    return this.post(url, fd, true);
  },
  addPluginPaths(paths, mode) {
    return this.post("/api/plugins/add-paths", {paths, mode: mode || "skip"});
  },
  getConfigs() { return this.get("/api/plugins/configs"); },
  associate(stem, config) {
    return this.post(`/api/plugins/associate?stem=${encodeURIComponent(stem)}&config_name=${encodeURIComponent(config)}`, {});
  },
  getSettings() { return this.get("/api/settings"); },
  saveSettings(settings) { return this.post("/api/settings", {settings}); },
  validateRoot(root) { return this.post(`/api/settings/validate-root?root=${encodeURIComponent(root)}`, {}); },
};

// ---- 原生能力桥（pywebview js_api；浏览器模式下不可用）----
const Bridge = {
  ready: false,
  init() {
    const mark = () => { this.ready = !!(window.pywebview && window.pywebview.api); };
    mark();
    window.addEventListener("pywebviewready", mark);
  },
  waitReady(ms) {
    if (this.ready) return Promise.resolve(true);
    return new Promise(resolve => {
      const t0 = Date.now();
      const iv = setInterval(() => {
        if (this.ready || Date.now() - t0 > ms) { clearInterval(iv); resolve(this.ready); }
      }, 50);
    });
  },
  async call(name, ...args) {
    if (!this.ready) await this.waitReady(2000);
    if (!this.ready) return null;
    try { return await window.pywebview.api[name](...args); }
    catch (e) { return null; }
  },
  async pickConfigFile() { return this.call("pick_config_file"); },
  async pickFolder() { return this.call("pick_folder"); },
  async pickSavePath(name) { return this.call("pick_save_path", name || ""); },
  async quit() { return this.call("quit"); },
  async env() { return this.call("env"); },
};

// ---- 轻提示：任何失败都要让用户看得见，不能只写 console ----
function toast(msg, kind) {
  let box = document.getElementById("toast-box");
  if (!box) {
    box = document.createElement("div");
    box.id = "toast-box";
    box.className = "toast-box";
    document.body.appendChild(box);
  }
  const el = document.createElement("div");
  el.className = "toast " + (kind || "info");
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => { el.classList.add("out"); setTimeout(() => el.remove(), 300); }, 4200);
}

function errText(e) {
  if (!e) return "未知错误";
  if (typeof e === "string") return e;
  const d = e.detail && e.detail.detail ? e.detail.detail : e.detail;
  return d || e.message || JSON.stringify(e);
}

// ---- 应用状态 ----
const App = {
  tabs: new Map(),     // tabId -> {id, name, path, fmt, modified, data}
  currentTab: null,
  currentPage: "plugins",
  settings: {},
  meta: {},
};

// ---- 导航 ----
function switchPage(page) {
  App.currentPage = page;
  document.querySelectorAll(".nav-btn").forEach(b => {
    b.classList.toggle("active", b.dataset.page === page);
  });
  document.querySelectorAll(".page").forEach(p => p.classList.remove("active"));
  const el = document.getElementById("page-" + page);
  if (el) el.classList.add("active");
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
      await requestCloseTab(tab.id);
    });
    list.appendChild(item);
  });
}

/** 关闭标签：先问服务端（/close 有未保存会 409），确认后再强制关闭。
 *  旧实现直接 /force-close，使服务端的未保存拦截形同虚设。 */
async function requestCloseTab(tabId) {
  const tab = App.tabs.get(tabId);
  if (!tab) return;
  try {
    await API.requestClose(tabId);
  } catch (e) {
    const msg = errText(e);
    if (msg.indexOf("未保存") < 0) { toast("关闭失败：" + msg, "error"); return; }
    if (!await confirmDialog("有未保存的修改", `「${tab.name}」有未保存的修改，确定关闭？`)) return;
    try {
      await API.closeTab(tabId);
    } catch (e2) { toast("关闭失败：" + errText(e2), "error"); return; }
  }
  App.tabs.delete(tabId);
  if (App.currentTab === tabId) App.currentTab = null;
  renderTabList();
  if (App.tabs.size > 0) selectTab(App.tabs.keys().next().value);
  else { switchPage("plugins"); Editor.render({ tab_id: null, data: null }); }
}

async function selectTab(tabId) {
  App.currentTab = tabId;
  renderTabList();
  switchPage("editor");
  const tab = App.tabs.get(tabId);
  if (!tab) return;
  try {
    const data = await API.getTab(tabId);
    tab.data = data.data;
    tab.modified = data.modified;
    // 必须带上 tab_id：编辑器所有写操作都依赖 currentData.tab_id
    Editor.render(Object.assign({}, data, { tab_id: tabId }));
    updateStatus();
    Editor.autoTranslate(tabId);
  } catch (e) {
    toast("读取标签页失败：" + errText(e), "error");
  }
}

// ---- 状态栏 ----
function updateStatus() {
  const tab = App.tabs.get(App.currentTab);
  document.getElementById("status-file").textContent = tab ? tab.name : "就绪";
  document.getElementById("status-fmt").textContent = tab ? (tab.fmt || "").toUpperCase() : "—";
  document.getElementById("status-count").textContent =
    tab && tab.data ? `${tab.data.entry_count} 项` : "0 项";
  document.getElementById("status-modified").textContent =
    tab && tab.modified ? "● 未保存" : "";
  const engine = App.settings.engine === "ai" ? "AI 翻译" : "百度翻译";
  const el = document.getElementById("status-engine");
  if (el) el.textContent = engine;

  const root = App.settings.d2r_root || "";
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
  if (!path) { toast("未选择文件", "error"); return; }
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
    toast("打开失败：" + errText(e), "error");
  }
}

// 打开入口：优先原生对话框；浏览器模式下退化为粘贴路径
async function openFileViaPicker() {
  const picked = await Bridge.pickConfigFile();
  if (picked) { await openFile(picked); return; }
  if (Bridge.ready) return;      // 原生模式：用户取消了对话框
  pathInputDialog();
}

function pathInputDialog() {
  showModal(`
    <div class="modal-title">打开配置文件</div>
    <div class="modal-body">
      <div class="modal-field">
        <label>文件完整路径</label>
        <input type="text" id="open-path" placeholder="H:\\gamess\\D2r3.29777\\d2rloader\\config\\xxx.toml">
      </div>
      <div class="modal-hint">浏览器模式下无法直接读本地文件，请粘贴路径。</div>
    </div>
    <div class="modal-footer">
      <button class="btn" onclick="closeModal()">取消</button>
      <button class="btn primary" onclick="App.doPathOpen()">打开</button>
    </div>
  `);
  setTimeout(() => document.getElementById("open-path")?.focus(), 50);
}

App.doPathOpen = async function () {
  const v = document.getElementById("open-path").value.trim();
  closeModal();
  if (v) await openFile(v);
};

// 隐藏文件输入（仅浏览器模式下作为兜底保留）
const fileInput = document.createElement("input");
fileInput.type = "file";
fileInput.accept = ".toml,.cfg,.config,.ini,.conf";
fileInput.style.display = "none";
document.body.appendChild(fileInput);

document.getElementById("btn-open-file").addEventListener("click", openFileViaPicker);
document.getElementById("btn-settings").addEventListener("click", () => Settings.open());

// 快捷键
document.addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.metaKey) {
    if (e.key === "o") { e.preventDefault(); openFileViaPicker(); }
    if (e.key === "s" && App.currentTab) { e.preventDefault(); saveCurrent(); }
    if (e.key === "S" && App.currentTab) { e.preventDefault(); saveAsCurrent(); }
    if (e.key === "w" && App.currentTab) { e.preventDefault(); requestCloseTab(App.currentTab); }
    if (e.key === "z" && App.currentTab) { e.preventDefault(); undoCurrent(); }
    if (e.key === "f") { e.preventDefault(); document.querySelector(".search-box input")?.focus(); }
    if (e.key === ",") { e.preventDefault(); Settings.open(); }
  }
  if (e.key === "F5" && App.currentTab) { e.preventDefault(); Editor.translateAll(); }
});

// ---- 顶部菜单栏 ----
function closeMenus() {
  document.querySelectorAll(".menu.open").forEach(m => m.classList.remove("open"));
}

function toggleMenu(ev, name) {
  ev.stopPropagation();
  const wrap = ev.currentTarget.closest(".menu");
  const wasOpen = wrap.classList.contains("open");
  closeMenus();
  if (!wasOpen) wrap.classList.add("open");
}

document.addEventListener("click", closeMenus);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeMenus(); });

async function menuAction(name) {
  closeMenus();
  switch (name) {
    case "open": await openFileViaPicker(); break;
    case "save": await saveCurrent(); break;
    case "save-as": await saveAsCurrent(); break;
    case "close-tab":
      if (App.currentTab) await requestCloseTab(App.currentTab);
      else toast("当前没有打开的标签");
      break;
    case "translate-all":
      if (App.currentTab) Editor.translateAll(); else toast("请先打开配置文件");
      break;
    case "writeback-all":
      if (App.currentTab) Editor.writebackAll(); else toast("请先打开配置文件");
      break;
    case "clear-cache": await clearCacheAction(); break;
    case "reload-plugins":
      await Plugins.load();
      toast("已重新扫描插件", "ok");
      break;
    case "settings": Settings.open(); break;
    case "quit": await quitApp(); break;
  }
}

async function quitApp() {
  const dirty = Array.from(App.tabs.values()).filter(t => t.modified);
  if (dirty.length && !await confirmDialog("有未保存的修改",
      `还有 ${dirty.length} 个标签未保存，确定退出？`)) return;
  if (Bridge.ready) { await Bridge.quit(); return; }
  toast("浏览器模式下请直接关闭该标签页");
}

async function clearCacheAction() {
  if (!await confirmDialog("清空翻译缓存", "清空后下次翻译会重新请求引擎，确定？")) return;
  try {
    const r = await API.clearCache();
    toast(`已清空翻译缓存（${r.cleared} 条）`, "ok");
  } catch (e) { toast("清空缓存失败：" + errText(e), "error"); }
}

// ---- 另存为 ----
async function saveAsCurrent() {
  if (!App.currentTab) { toast("请先打开配置文件"); return; }
  const tab = App.tabs.get(App.currentTab);
  if (Bridge.ready) {
    const picked = await Bridge.pickSavePath((tab && tab.name) || "config.toml");
    if (!picked) return;
    await doSaveAs(picked);
    return;
  }
  showModal(`
    <div class="modal-title">另存为</div>
    <div class="modal-body">
      <div class="modal-field">
        <label>目标文件完整路径</label>
        <input type="text" id="saveas-path" value="${tab ? tab.path : ""}">
      </div>
      <div class="modal-hint">浏览器模式下无法弹出保存对话框，请填写完整路径（含文件名）。</div>
    </div>
    <div class="modal-footer">
      <button class="btn" onclick="closeModal()">取消</button>
      <button class="btn primary" onclick="App.doPathSaveAs()">保存</button>
    </div>
  `);
  setTimeout(() => document.getElementById("saveas-path")?.focus(), 50);
}

App.doPathSaveAs = async function () {
  const v = document.getElementById("saveas-path").value.trim();
  closeModal();
  if (v) await doSaveAs(v);
};

async function doSaveAs(path) {
  try {
    const r = await API.saveAs(App.currentTab, path);
    const tab = App.tabs.get(App.currentTab);
    tab.name = r.name; tab.path = r.path; tab.fmt = r.fmt;
    tab.modified = false; tab.data = r.data;
    renderTabList();
    updateStatus();
    Editor.render(Object.assign({}, r, { tab_id: App.currentTab }));
    toast(r.bak ? `已另存为 ${r.name}（目标原文件已备份）` : `已另存为 ${r.name}`, "ok");
  } catch (e) { toast("另存为失败：" + errText(e), "error"); }
}

async function saveCurrent() {
  if (!App.currentTab) return;
  try {
    const r = await API.save(App.currentTab);
    App.tabs.get(App.currentTab).modified = false;
    renderTabList();
    updateStatus();
    toast(r.bak ? "已保存，备份：" + r.bak : "已保存", "ok");
  } catch (e) {
    toast("保存失败：" + errText(e), "error");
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
    } else {
      toast(r.msg || "无可撤销操作");
    }
  } catch (e) { toast("撤销失败：" + errText(e), "error"); }
}

// ---- 初始化 ----
async function init() {
  Bridge.init();
  try {
    App.meta = await API.meta();
  } catch (e) {}
  try {
    App.settings = await API.getSettings();
  } catch (e) {
    toast("读取设置失败：" + errText(e), "error");
  }
  updateStatus();
  await Plugins.load();
}

window.App = App;
window.API = API;
window.Bridge = Bridge;
window.switchPage = switchPage;
window.openFile = openFile;
window.openFileViaPicker = openFileViaPicker;
window.saveCurrent = saveCurrent;
window.undoCurrent = undoCurrent;
window.updateStatus = updateStatus;
window.renderTabList = renderTabList;
window.showModal = showModal;
window.closeModal = closeModal;
window.confirmDialog = confirmDialog;
window.toast = toast;
window.errText = errText;
window.fileInput = fileInput;

init();
