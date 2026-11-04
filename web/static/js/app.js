// ===== D2RLoader管理器 主逻辑 =====

// ---- API 封装 ----
function q(obj) {
  const parts = [];
  Object.keys(obj || {}).forEach(k => {
    const v = obj[k];
    if (v === undefined || v === null || v === "") return;
    parts.push(encodeURIComponent(k) + "=" + encodeURIComponent(v));
  });
  return parts.length ? "?" + parts.join("&") : "";
}

const API = {
  async get(url, opts) {
    const r = await fetch(url, opts || undefined);
    if (!r.ok) throw await r.json().catch(() => ({detail: r.statusText}));
    return r.json();
  },
  async post(url, body, isForm, opts) {
    const opt = Object.assign({ method: "POST" }, opts || {});
    if (isForm) opt.body = body;
    else { opt.headers = {"Content-Type": "application/json"}; opt.body = JSON.stringify(body || {}); }
    const r = await fetch(url, opt);
    if (!r.ok) throw await r.json().catch(() => ({detail: r.statusText}));
    return r.json();
  },
  meta() { return this.get("/api/meta"); },
  gameRunning() { return this.get("/api/game/running"); },

  // ---- 标签页 / 配置文件 ----
  open(path, scope) { return this.post("/api/open" + q({path, scope}), {}); },
  getTab(id) { return this.get(`/api/tab/${id}`); },
  updateEntry(id, idx, value, items) {
    return this.post(`/api/tab/${id}/update`, {idx, value, items});
  },
  // JSON 配置：按值路径定点改写（后端保证注释/缩进/键序不动）
  updateJson(id, path, value) {
    return this.post(`/api/tab/${id}/update`, {path, value});
  },
  addEntry(id, atIdx, key, value, comment) {
    return this.post(`/api/tab/${id}/add`, {at_idx: atIdx, key, value, comment});
  },
  deleteEntry(id, idx) { return this.post(`/api/tab/${id}/delete`, {idx}); },
  undo(id) { return this.post(`/api/tab/${id}/undo`, {}); },
  save(id) {
    return this.post(`/api/tab/${id}/save`,
                     {allow_while_running: !!(window.App && App.editWhileRunning)});
  },
  saveAs(id, path) { return this.post(`/api/tab/${id}/save-as`, {path}); },
  clearCache() { return this.post("/api/cache/clear", {}); },
  // ---- C4：临时文件（导入残留）----
  tmpUsage() { return this.post("/api/tmp/usage", {}); },
  cleanTmp(days) { return this.post("/api/tmp/clean?older_than_days=" + (days || 0), {}); },
  // ---- C5：数据目录可改可迁移 ----
  datadirUsage() { return this.get("/api/datadir/usage"); },
  datadirCheck(path) { return this.post("/api/datadir/check", {path}); },
  datadirMigrate(path, move) { return this.post("/api/datadir/migrate", {path, move: !!move}); },
  datadirReset() { return this.post("/api/datadir/reset", {}); },
  writeback(id, idx, text) { return this.post(`/api/tab/${id}/writeback`, {idx, text}); },
  writebackAll(id, items) { return this.post(`/api/tab/${id}/writeback-all`, {items}); },
  closeTab(id) { return this.post(`/api/tab/${id}/force-close`, {}); },
  // /close 在标签有未保存修改时返回 409，用于驱动确认流程
  requestClose(id) { return this.post(`/api/tab/${id}/close`, {}); },

  // ---- 作用范围（G）----
  scopes() { return this.get("/api/scopes"); },
  setScope(key) { return this.post("/api/scopes/current", {key}); },
  discoverScopes(gameDir) { return this.post("/api/scopes/discover", {game_dir: gameDir}); },

  // ---- 版本联动（A）----
  version(sig) { return this.get("/api/version", sig && {signal: sig}); },

  // ---- Hub（插件分发中心，2026-10-15 Hub 融合 P3/P4）----
  // 统一列表：本地条目 + 在线 Hub 条目混排（服务端已合并，前端只渲染）
  unifiedLibrary(o, sig) {
    return this.get("/api/library/unified" + q(Object.assign(
      {page: 1, page_size: 200, with_hub: true}, o || {})),
      sig && {signal: sig});
  },
  hubMeta() { return this.get("/api/hub/meta"); },
  hubCheckUpdates() { return this.post("/api/hub/check-updates", {}); },
  hubInstall(slug, mode, enable, releaseId, token) {
    return this.post("/api/hub/install", {
      slug, mode: mode || "new", enable: !!enable,
      release_id: releaseId || null,
      // ★ P4c：带 token 才能查进度 / 取消；不带 = 与 P3 行为完全一致
      token: token || null,
    });
  },
  hubProgress(token) { return this.get("/api/hub/progress" + q({token: token || ""})); },
  // P4d：把 Hub 的远端文案翻成中文（后端走现成翻译缓存；失败不阻断）
  hubTranslate(texts) { return this.post("/api/hub/translate", {texts: texts || []}); },
  hubCancel(token) { return this.post("/api/hub/cancel", {token: token || ""}); },
  statePacks(sig) { return this.get("/api/statepacks", sig && {signal: sig}); },
  createPack(body) { return this.post("/api/statepacks/create", body || {}); },
  packDetail(path) { return this.post("/api/statepacks/detail", {path}); },
  planSwitch(path, scopeKeys, restoreLoader) {
    return this.post("/api/statepacks/plan-switch",
      {path, scope_keys: scopeKeys, restore_loader: !!restoreLoader});
  },
  switchPack(path, scopeKeys, restoreLoader) {
    return this.post("/api/statepacks/switch",
      {path, scope_keys: scopeKeys, restore_loader: !!restoreLoader});
  },
  deletePack(path) { return this.post("/api/statepacks/delete", {path}); },
  renamePack(path, label) { return this.post("/api/statepacks/rename", {path, label}); },
  // 改档案备注（独立于 label；note 为空串 = 清除）
  setPackNote(path, note) { return this.post("/api/statepacks/note", {path, note}); },
  history(limit) { return this.get("/api/history" + q({limit: limit || 50})); },

  // ---- 快照（E）----
  snapshots(sig) { return this.get("/api/snapshots", sig && {signal: sig}); },
  createSnapshot(body) { return this.post("/api/snapshots/create", body || {}); },
  planRestoreSnapshot(path) { return this.post("/api/snapshots/plan-restore", {path}); },
  restoreSnapshot(path) { return this.post("/api/snapshots/restore", {path}); },
  deleteSnapshot(path) { return this.post("/api/snapshots/delete", {path}); },

  // ---- 合并端点 /api/packs（2026-10-31）：上面那 13 个是绞杀者模式下的旧端点，
  //      新页面 `packs.js` 只用这 7 个；等旧页面删掉后再清理旧方法。----
  packs(scope, sig) {
    return this.get("/api/packs"
      + (scope ? "?scope=" + encodeURIComponent(scope) : ""),
      sig && {signal: sig});
  },
  packsCreate(body) { return this.post("/api/packs/create", body || {}); },
  packsDetail(path) { return this.post("/api/packs/detail", {path}); },
  packsPlanApply(body) { return this.post("/api/packs/plan-apply", body || {}); },
  packsApply(body) { return this.post("/api/packs/apply", body || {}); },
  packsMeta(body) { return this.post("/api/packs/meta", body || {}); },
  packsDelete(path) { return this.post("/api/packs/delete", {path}); },

  // ---- 基线（A4/A5）----

  // ---- 配置页文件清单（G3）----
  files(scope, sig) { return this.get("/api/files" + q({scope}), sig && {signal: sig}); },
  // H6g：按需翻译「配置文件名 / 段名」。**前端点名要翻哪几个** ——
  // 用户可能只想翻当前搜索框筛出来的那几项，替他翻整个范围既慢又费额度。
  // 传进去的必须是**去扩展名**的名字（与 `/api/files` 的 name_tr 同口径）。
  translateNames(names) {
    return this.post("/api/files/translate-names", {names: names || []});
  },

  // ---- 插件管理 ----
  getPlugins(scope, sig) {
    return this.get("/api/plugins" + q({scope}), sig && {signal: sig});
  },
  togglePlugin(name, enable, scope, onConflict) {
    return this.post("/api/plugins/toggle",
      {name, enable, scope, on_conflict: onConflict || "ask"});
  },
  enableAll(scope) { return this.post("/api/plugins/enable-all" + q({scope}), {}); },
  /** 移除一条失效引用（问题 3，2026-10-11）。
   *  `kind`: "order" | "binding"；后端会**先备份**再改，失败如实报错。
   *  注意：不提供「一键全清」—— 批量不可逆操作名单算错就没法挽回了。 */
  fixDangling(kind, name, scope) {
    return this.post("/api/plugins/dangling/fix", {kind, name, scope});
  },
  addPlugins(files, mode, scope) {
    const fd = new FormData();
    files.forEach(f => fd.append("files", f));
    return this.post("/api/plugins/add" + q({mode: mode || "probe", scope}), fd, true);
  },
  addPluginPaths(paths, mode, scope) {
    return this.post("/api/plugins/add-paths", {paths, mode: mode || "skip", scope});
  },
  getConfigs(scope) { return this.get("/api/plugins/configs" + q({scope})); },
  associate(stem, config, scope) {
    return this.post("/api/plugins/associate", {stem, config_name: config, scope});
  },
  summaries(scope, sig) {
    return this.get("/api/plugins/summaries" + q({scope}), sig && {signal: sig});
  },
  disableAll(scope) { return this.post("/api/plugins/disable-all" + q({scope}), {}); },
  // B4：挪到插件库（安全：先入库再从使用目录移除）/ 删除（不可逆，仅删使用目录）
  pluginToLibrary(stem, scope) {
    return this.post("/api/plugins/to-library", {stem, scope});
  },
  pluginDelete(stem, scope) {
    return this.post("/api/plugins/delete", {stem, scope});
  },
  setPluginName(stem, text) {
    return this.post("/api/plugins/name-override", {stem, text});
  },

  // ---- 插件库（勾选式；库本体与使用目录彻底分离）----
  //注意：`libInstall` 的 value 是 **str**（"1"/"0"），不是 bool。
  //本项目 pydantic 开了严格模式，传 bool 一律 422（项目血泪线②）。
  getLibrary(scope, sig) {
    return this.get("/api/library" + q({scope}), sig && {signal: sig});
  },
  // A9：库条目的中文摘要（**不复用 plugins/summaries**，那个只扫使用目录）
  libSummaries(scope) { return this.get("/api/library/summaries" + q({scope})); },
  // B5：打开库目录（白名单：只允许工具自己的数据目录）
  libOpenFolder() { return this.post("/api/library/open-folder", {}); },
  // B6：导入规则模块（卡片 UI 的数据源，含每条规则的 README 出处）
  libRules() { return this.get("/api/library/rules"); },
  // A4：库健康检查。scan 是 GET（只读），clean 只把东西移到备份目录、不删除
  libHealth() { return this.get("/api/library/health"); },
  libHealthClean(picks) { return this.post("/api/library/health/clean", {picks}); },
  // ★ 2026-10-15 修复：`pkg_dir` 是**同名不同版本**的唯一消歧键
  //   （同 lib_name、不同 pkg_dir）。不传就只能命中查询到的第一条 ——
  //   那正是「切换到此版本」点不动 / 切了还是旧版 的根因。
  libInstall(libName, value, scope, pkgDir) {
    return this.post("/api/library/install", {
      lib_name: libName, value, scope, pkg_dir: pkgDir || null,
    });
  },
  libBulk(enable, scope) {
    return this.post("/api/library/bulk", {enable: !!enable, scope});
  },
  libMeta(body) { return this.post("/api/library/meta", body); },
  libImport(paths, tags, enable, scope) {
    // ★ D3：enable=true 时后端会「入库后立刻启用」（把库里那份复制到使用目录）
    return this.post("/api/library/import",
      {paths, tags: tags || "", enable: !!enable, scope: scope || ""});
  },
  // ★ F2：标签列表整表读写（标签是库的属性，存库索引里）
  libSetTags(tags) { return this.post("/api/library/tags", {tags: tags || []}); },
  libStoreConfig(libName, scope, pkgDir) {
    // ★ 2026-10-21：带 pkg_dir —— 同名多版本时 lib_name 不唯一
    return this.post("/api/library/store-config" + q({scope}),
                     {lib_name: libName, pkg_dir: pkgDir || ""});
  },
  /** ★ 2026-10-16（问题 1）：批量取「配置被改过没有」—— 一次请求拿全部。
   *  原来的 `libConfigState` 是**逐插件**一个请求（库页 34 个插件就 34 个请求），
   *  而本机实测 8 并发会串行排队 → 快速切页时请求堆积、页面一直转圈。 */
  libConfigStates(scope, sig) {
    return this.get("/api/library/config-states" + q({scope}),
                    sig && {signal: sig});
  },
  libRestoreConfig(libName, scope, pkgDir) {
    return this.post("/api/library/restore-config" + q({scope}),
                     {lib_name: libName, pkg_dir: pkgDir || ""});
  },
  libRemove(libName, pkgDir) {
    // ★ 2026-10-21：带 pkg_dir —— 三条同名记录时，只按 lib_name 会删错那一条
    return this.post("/api/library/remove",
                     {lib_name: libName, pkg_dir: pkgDir || ""});
  },

  // ---- 打开文件夹 / 启动（第 6 轮）----
  reveal(path) { return this.post("/api/reveal", {path}); },
  getLaunch(sig) { return this.get("/api/launch", sig && {signal: sig}); },
  // ★ 2026-10-22：`force=true` = 用户已确认「已有实例，仍要再开一个」
  launchGame(force) { return this.post("/api/launch", {force: !!force}); },
  // ---- 未归类（2026-10-11，需求 4）----
  getUnclassified(sig) {
    return this.get("/api/library/unclassified", sig && {signal: sig});
  },
  assignUnclassified(source, name, libName) {
    return this.post("/api/library/unclassified/assign",
                     {source, name, lib_name: libName});
  },
  clearUnclassified(source) {
    return this.post("/api/library/unclassified/clear?source="
                     + encodeURIComponent(source || ""));
  },
  /** 关闭游戏进程（2026-10-11）。**必须显式传 confirm=true**，
   *  后端没确认会直接拒绝 —— 二次确认要有后端兜底，不能只靠界面自觉。 */
  closeGame(confirm) {
    return this.post("/api/launch/close", {confirm: !!confirm});
  },

  // ---- 模组列表 / 默认模组（第 8 轮 I5）----
  mods(sig) { return this.get("/api/mods", sig && {signal: sig}); },
  setDefaultMod(mod) { return this.post("/api/mods/default", {mod: mod || ""}); },

  // ---- 导入与升级（B）----
  analyzeImport(source, scope) {
    const body = {scope};
    if (Array.isArray(source)) body.sources = source; else body.source = source;
    return this.post("/api/import/analyze", body);
  },
  /**
   * 上传待解析的包。`items` 里每个元素可以是：
   * - 普通 `File`（旧调用：单文件 / file input）；
   * - `{file, path}`（拖文件夹：`path` 是相对路径，如
   *   `monsterdisplay/plugins/x.dll`）。
   *
   * ⚠ 相对路径**不能**靠 `FormData.append` 的第 1 个参数（字段名）传 ——
   * 后端用 FastAPI 的 `files: list[UploadFile] = File(...)` 按字段名绑定，
   * 字段名必须是 `files`。也不能靠第三个参数（filename）：浏览器会剥掉
   * 文件名里的目录部分。所以**另发一个 `rel_paths` 字段**（JSON 数组，
   * 与 `files` 同序），服务端据此重建目录结构。
   */
  /** 模组页拖拽导入：把这次上传落地成 `mods-src/<名字>/`（不走插件解析）。 */
  modsImport(items, name) {
    const fd = new FormData();
    const relPaths = [];
    (items || []).forEach(it => {
      if (it && it.file) {
        fd.append("files", it.file, it.file.name);
        relPaths.push(it.path || it.file.name);
      } else {
        fd.append("files", it);
        relPaths.push(it.name);
      }
    });
    fd.append("rel_paths", JSON.stringify(relPaths));
    return this.post(`/api/mods-page/import${name ? "?name=" + encodeURIComponent(name) : ""}`, fd, true);
  },

  uploadImport(items, scope) {
    const fd = new FormData();
    const relPaths = [];
    (items || []).forEach(it => {
      if (it && it.file) {
        fd.append("files", it.file, it.file.name);
        relPaths.push(it.path || it.file.name);
      } else {
        fd.append("files", it);
        relPaths.push(it.name);
      }
    });
    fd.append("rel_paths", JSON.stringify(relPaths));
    return this.post("/api/import/upload" + q({scope}), fd, true);
  },
  /** @param {string[]|null} only 只装勾选的文件（null = 全选，保持旧行为） */
  installImport(source, mode, inheritConfig, scope, only) {
    return this.post("/api/import/install",
      {source, mode, inherit_config: !!inheritConfig, scope,
       only: only === undefined ? null : only});
  },
  importRelease(source, label, scope) {
    return this.post("/api/import/release", {source, label, scope});
  },

  // ---- 设置 ----
  getSettings() { return this.get("/api/settings"); },
  saveSettings(settings) { return this.post("/api/settings", {settings}); },

  // ---- 玩家选项声明（开发者侧维护，玩家模式渲染的「母」）----
  playerDeclGet(name) { return this.get("/api/player/decl?name=" + encodeURIComponent(name)); },
  playerDeclSave(name, decl) { return this.post("/api/player/decl", {name, decl}); },
  playerDeclDelete(name) { return this.post("/api/player/decl/delete", {name, decl: {}}); },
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
  async pickArchive() { return this.call("pick_archive_files"); },
  async quit() { return this.call("quit"); },
  async env() { return this.call("env"); },
};

// ---- 轻提示：任何失败都要让用户看得见，不能只写 console ----
/**
 * 右下角轻提示。
 *
 * `opts.action = {label, onClick}`（2026-10-31，UI 审核 #41）：给提示挂一个**动作按钮**。
 * 起因：部署 Mods / 应用档案成功后只弹一句「完成」，而用户此刻最想做的下一件事
 * 就是"启动游戏看看生效了没" —— 却要自己跑去左栏找「启动」。全项目
 * `switchPage("launch")` 命中 0，就是这个断点。
 *
 * ⚠ 两个细节：
 *   ① `.toast-box` 是 `pointer-events: none`（提示不该挡住底下的点击），
 *      所以按钮要单独 `pointer-events: auto`，否则看得见点不着；
 *   ② 带动作时停留 12s（默认 4.2s），别让人还没抬手就消失了。
 */
function toast(msg, kind, opts) {
  let box = document.getElementById("toast-box");
  if (!box) {
    box = document.createElement("div");
    box.id = "toast-box";
    box.className = "toast-box";
    document.body.appendChild(box);
  }
  const el = document.createElement("div");
  el.className = "toast " + (kind || "info");
  // ★ 用 textContent 而不是 innerHTML：msg 里可能带用户文件名/路径，
  //   拼进 HTML 会被当成标签解析（原来就是 textContent，这里保持不变）
  const txt = document.createElement("span");
  txt.className = "toast-msg";
  txt.textContent = msg;
  el.appendChild(txt);

  const remove = () => { el.classList.add("out"); setTimeout(() => el.remove(), 300); };
  const act = opts && opts.action;
  if (act && act.label) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "toast-act";
    b.textContent = act.label;
    b.addEventListener("click", () => {
      try { if (typeof act.onClick === "function") act.onClick(); }
      finally { remove(); }
    });
    el.appendChild(b);
    setTimeout(remove, 12000);
  } else {
    setTimeout(remove, 4200);
  }
  box.appendChild(el);
}

/**
 * 「写盘成功」类操作的统一收尾提示（2026-10-31，UI 审核 #41）。
 *
 * 部署 Mods / 应用档案都属于「改完了就等着进游戏看效果」的动作，
 * 提示里直接给一个「去启动游戏」，省掉"自己去左栏找"的那一步。
 * 集中成一个函数是为了两处口径一致 —— 不要各写一遍 action 对象。
 */
function toastDone(msg) {
  toast(msg, "ok", {action: {label: "去启动游戏", onClick: () => switchPage("launch")}});
}

/** 把任意异常转成能给人看的一句话。
 *
 *  必须覆盖的形态（原实现只处理了第 1 种，第 2 种会退化成 "[object Object]"，
 *  把真实原因整个吞掉 —— 第 7 轮实测踩到）：
 *    1. {"detail": "文件不存在: ..."}             → 直接用
 *    2. {"detail": [{loc, msg, type}, ...]}       → FastAPI/Pydantic 422 校验错误
 *    3. Error / 其它对象                           → message / JSON
 */
function errText(e) {
  if (!e) return "未知错误";
  if (typeof e === "string") return e;
  const raw = (e.detail && e.detail.detail) ? e.detail.detail : e.detail;
  if (Array.isArray(raw)) {
    const parts = raw.map(it => {
      if (!it || typeof it !== "object") return String(it);
      // loc 形如 ["body","value"]，首段是位置来源（body/query/path），去掉更好读
      const loc = (Array.isArray(it.loc) ? it.loc : []).slice(1).join(".");
      const msg = it.msg || it.type || JSON.stringify(it);
      return loc ? loc + "：" + msg : msg;
    }).filter(Boolean);
    if (parts.length) return parts.join("；");
  }
  if (raw && typeof raw === "object") return JSON.stringify(raw);
  if (raw) return String(raw);
  if (e.message) return String(e.message);
  try {
    const s = JSON.stringify(e);
    if (s && s !== "{}") return s;
  } catch (_) { /* 循环引用，忽略 */ }
  return String(e);
}

// ---- 应用状态 ----
const App = {
  tabs: new Map(),     // tabId -> {id, name, path, fmt, kind, modified, data}
  currentTab: null,
  // ★ 2026-10-11（需求 4）：插件管理内容已并入配置编辑页，
  //   独立入口已废弃 → 启动默认落在配置编辑页。
  //   ★ 2026-10-15（用户反馈问题 3）：默认页改成「**记住上次所在页面**」，
  //     实在没记录才回落到 editor —— 详情见 rememberedPage()。
  currentPage: "editor",
  settings: {},
  meta: {},
  scopes: [],          // 作用范围列表

  /** 合法的页面名（与 index.html 的 `.nav-btn[data-page]` / `#page-xxx` 一一对应）。 */
  // ★ 2026-10-31：versions + snapshots 合并成 packs（环境档案）。
  //   旧页面的 js 与容器都还留着（可一行回滚），只是不再挂导航。
  PAGES: ["mods", "plugins", "library", "editor", "packs", "launch"],
  /** 「上次所在页面」的持久化键。 */
  LAST_PAGE_KEY: "d2rl.lastPage",

  /**
   * 上次所在的页面（用户反馈问题 3）。
   *
   * 为什么不是「把默认页从 editor 改成别的」：用户真正的诉求是**别每次都从同一页
   * 开始**（他在用配置页干活，但每次打开都得手动切走）。「记住上次」比「换个死
   * 默认」更贴合实际 —— 而且不需要用户去设置里配一个默认页。
   *
   * 兜底规则：读不到 / 值不合法（老版本遗留、手工改坏）→ `editor`（既有默认，
   * 保证任何情况下都有一个能用的落地页，绝不落到空白页）。
   */
  rememberedPage() {
    let p = "";
    try { p = localStorage.getItem(this.LAST_PAGE_KEY) || ""; } catch (e) { /* 读不到就用默认 */ }
    // ★ 2026-10-25（用户要求）：没有"上次页面"记录时落到 **mods**（模组页 = 主页面）。
    //   有记录仍然优先恢复上次页面（不抢用户习惯）。
    return this.PAGES.indexOf(p) >= 0 ? p : "mods";
  },

  /**
   * ★★ 2026-10-16（用户反馈问题 1：「加载过程中来回切页会卡死」）。
   *
   * 探针实测（`tools/_probe_switch_freeze.py`）：
   *   · 每次切页都会发一批请求，其中**库页一次要发 1 + 1 + N 个**
   *     （N = 有出厂配置的插件数，实测 34 —— `loadConfigStates()` 逐插件打一个
   *     `/api/library/config-state`）；
   *   · 后端**事件循环会被阻塞式文件 I/O 串行化**（干净基线实测：单请求 75~158ms，
   *     而 **8 并发 ≈ 8 × 单请求**，逐条递增 —— 完全串行）；
   *   · 于是连续切 30 次页 → 55~64 个请求排队 → **在途数恒定 35+ 长达十几秒排不空**
   *     → 最后落地的那个页面**一直转圈** = 用户眼里的「卡死」。
   *
   * 对策两层：
   *   ① **取消**（这里）：切页时把上一页在途的请求 `abort()` 掉 —— 还没发出去的
   *      请求**根本不发**（这才是把队列从几十条降到个位数的关键），已发出的也立刻
   *      释放连接，不再占后端的串行队列；
   *   ② **令牌**：异步结果落地前校验「还是当前页 + 还是最新一次加载」，否则**丢弃、
   *      不写 DOM** —— 避免旧响应把新页面冲掉（那会让人以为界面坏了）。
   */
  _navSeq: 0,
  _navTok: null,
  _navAbort: null,

  /** 开始一次页面加载：掐掉上一次，返回本次令牌（含 AbortSignal）。 */
  beginLoad(page) {
    this.cancelLoad();
    this._navAbort = (typeof AbortController !== "undefined")
      ? new AbortController() : null;
    this._navTok = {
      page: page,
      seq: ++this._navSeq,
      signal: this._navAbort ? this._navAbort.signal : undefined,
    };
    return this._navTok;
  },

  /** 掐掉在途的加载请求（切页、以及发起新加载时调用）。 */
  cancelLoad() {
    if (this._navAbort) {
      try { this._navAbort.abort(); } catch (e) { /* 已经结束了 */ }
      this._navAbort = null;
    }
    this._navTok = null;
  },

  /**
   * 这次加载还算数吗？
   *
   * 判据**只有「令牌是否还是最新的」这一条**。
   * ⚠ 一开始我多加了一条「tok.page 必须等于 App.currentPage」—— 那是**错的**：
   *   `init()` 里会**无条件**先 `await Plugins.load()`（那时当前页还是 editor），
   *   其它流程也会直接调某个页的 `load()`；加了那条判据后这些调用会**只画加载态
   *   就再也不渲染**（E2E 实测：沙盒段 `#btn-open-folder` 变 null，一连串红）。
   *   而「切页 → 旧结果不许写 DOM」这件事，**令牌已经保证了**：
   *   `switchPage()` 会 `cancelLoad()` 让旧令牌失效，新旧加载也共用同一个槽位。
   */
  loadAlive(tok) {
    return !!tok && tok === this._navTok;
  },

  /** 是不是「被取消」导致的异常（不该当成错误弹提示）。 */
  isAbort(e) {
    return !!e && (e.name === "AbortError" || e.code === 20);
  },

  /**
   * ★ 2026-10-31：**带反馈的刷新**（P0）。
   *
   * 为什么需要：以前各页「刷新」都是直接调 `load()` —— 内容没变时界面
   * **一点动静都没有**，用户分不清"刷新过了但没新东西"和"按钮没生效"
   * （10-25 你反馈模组页就是这个；当时只修了那一页，其余 4 页还是老样子）。
   *
   * 现在的行为：按钮变「刷新中…」并禁用 → 结束后如实报**数量与变化**：
   *   · 没有内容 → warn（并说明可以去哪放东西）
   *   · 数量变了 → 报新增 / 减少几项
   *   · 数量没变 → 「已刷新：N 项（没有变化）」  ← 这句才是"按钮真的工作了"的凭证
   *
   * @param {object} o
   * @param {string} o.btnId       刷新按钮的 id（找不到就不显示忙碌态，照常刷新）
   * @param {Function} o.loader    实际加载函数（通常是 `() => this.load()`）
   * @param {string} [o.listSel]   计数选择器（如 `"#lib-list .lib-row"`）；
   *                               不给就只说"已刷新"，不报数量
   * @param {string} [o.unit]      量词（"个插件" / "个条目" / "个档案"）
   * @param {string} [o.emptyHint] 空列表时的补充说明
   */
  async refreshWithFeedback(o) {
    const opt = o || {};
    const btn0 = opt.btnId ? document.getElementById(opt.btnId) : null;
    const orig = btn0 ? btn0.textContent : "";
    const count = () => (opt.listSel
      ? document.querySelectorAll(opt.listSel).length : -1);
    const before = count();

    if (btn0) { btn0.disabled = true; btn0.textContent = "刷新中…"; }
    let err = null;
    try {
      await opt.loader();
    } catch (e) {
      // 被切页 abort 掉的请求不算错误（见 switchPage / cancelLoad）
      if (!this.isAbort(e)) err = e;
    } finally {
      const b = opt.btnId ? document.getElementById(opt.btnId) : null;
      if (b) { b.disabled = false; b.textContent = orig; }
    }
    if (err) { toast("刷新失败：" + errText(err), "error"); return; }
    // 已经切走了：别用一条 toast 打扰当前页
    if (opt.listSel && !document.querySelector(opt.listSel)) return;

    const after = count();
    const unit = opt.unit || "项";
    if (after === 0) {
      toast("已刷新：没有内容"
            + (opt.emptyHint ? "（" + opt.emptyHint + "）" : ""), "warn");
    } else if (after > 0 && before >= 0 && after !== before) {
      toast("已刷新：" + after + " " + unit
            + (after > before ? "（新增 " + (after - before) + "）"
                              : "（减少 " + (before - after) + "）"), "ok");
    } else if (after > 0) {
      toast("已刷新：" + after + " " + unit + "（没有变化）", "ok");
    } else {
      toast("已刷新", "ok");
    }
  },

  /**
   * ★★ 2026-10-17（用户反馈「反复切换页面仍要等很久」）：**别再用加载态把已有内容擦掉**。
   *
   * 页面容器（`#page-xxx`）**从来不会被清空** —— 切走再切回时，里面还是刚才那屏内容。
   * 旧实现是每个页面的 `load()` 一进来就 `page.innerHTML = <转圈>`，于是
   * 「内容明明还在眼前」也得先看半秒到几秒的转圈 —— 这正是「反复切换每次都要等」
   * 观感的主要来源（实测：切插件库要 0.5~0.7s、切版本页 0.9s，都是白等）。
   *
   * 现在：**容器里有内容就留着**，后台照常拉数据、拿到后原地替换 —— 标准的
   * stale-while-revalidate：切回来**立刻**看到上次那屏，刷新完无缝更新。
   * 只有**首次进入**（容器还是空的）才显示加载态。
   *
   * ⚠ 判据用 `innerHTML.length > 200`（不是「非空」）：容器里可能只剩一个零散节点，
   *   那种情况仍然该给加载态，否则用户面对一片空白更慌。
   */
  beginPage(pageEl, text) {
    if (!pageEl) return;
    if (pageEl.querySelector(".loading-state")) return;   // 已经是加载态了
    if (pageEl.innerHTML.length > 200) return;            // 有内容 → 保留，别擦
    pageEl.innerHTML = `<div class="loading-state">
        <div class="spinner"></div>
        <div class="title">${text}</div>
      </div>`;
  },

  /**
   * 「作用范围」首次引导（2026-10-10，UI 报告 P1 B1）。
   *
   * 这个概念对没接触过的用户很难：光靠 select 上的悬停提示太弱。
   * 做法：首次启动显示一条可关掉的说明；关掉后记进 localStorage 不再打扰，
   * 但侧栏那个「?」按钮随时能再看 —— **引导不能是一次性的**，
   * 半年后忘了概念还是得有个入口。
   */
  SCOPE_GUIDE_KEY: "d2rl.scopeGuideShown",
  initScopeGuide() {
    const btn = document.getElementById("scope-help");
    const box = document.getElementById("scope-guide");
    if (btn && btn.dataset.bound !== "1") {
      btn.dataset.bound = "1";
      btn.addEventListener("click", () => {
        if (!box) return;
        box.hidden = !box.hidden;      // 随时再看
      });
    }
    if (!box) return;
    let seen = "";
    try { seen = localStorage.getItem(this.SCOPE_GUIDE_KEY) || ""; } catch (e) {}
    if (!seen) box.hidden = false;      // 首次：自动展开
  },
  /** 关掉引导并记住。别忘了给「?」留入口。 */
  dismissScopeGuide() {
    const box = document.getElementById("scope-guide");
    if (box) box.hidden = true;
    try { localStorage.setItem(this.SCOPE_GUIDE_KEY, "1"); } catch (e) {}
  },
  /** 切到玩家模式（2026-10-31，需求确认 Q1：同一程序双模式）。
   *
   *  ★ 2026-11-04 更正：这里**只切本次运行**（后端记在内存里），
   *    不会回写 settings.ui_mode —— 以前切一次就把「启动时默认进入」改掉了，
   *    用户设好的默认界面被悄悄换掉。要改默认请到「设置 → 启动时默认进入」。
   *  然后跳到 /player.html；请求失败也照样跳 —— 不能因为一次切换请求失败
   *  就把用户挡在原地。 */
  async switchToPlayer() {
    try {
      await fetch("/api/mode", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({mode: "player"}),
      });
    } catch (e) { /* 持久化失败不阻断跳转 */ }
    window.location.href = "/player.html";
  },
  currentScope: null,  // 当前范围 key
  gameRunning: false,
};

// ---- 当前范围辅助 ----
function scopeQuery() { return App.currentScope || ""; }

function currentScopeObj() {
  return (App.scopes || []).find(s => s.key === App.currentScope) || null;
}

/** 拉取范围列表并渲染选择器（G1/G5：只需填游戏目录，其余自动发现）。 */
async function loadScopes() {
  try {
    const d = await API.scopes();
    App.scopes = d.scopes || [];
    App.currentScope = d.current;
    renderScopeBar(d);
    return d;
  } catch (e) {
    // ★ 2026-10-10（UI 报告 P1「scope 错误态误判」）：以前读失败也走
    //   `configured:false` 那条路，于是**接口偶发失败**会被显示成
    //   「未配置游戏目录，请去设置里填」并把下拉禁用 —— 用户白跑一趟设置，
    //   其实配置一直都在。两种「拿不到范围」必须分开说：
    //     · 真没配 → 提示去设置
    //     · 读失败 → 保留**上一次的范围列表**，只提示重试
    renderScopeBar({ error: true, scopes: App.scopes || [],
                     current: App.currentScope });
    return { configured: false, error: true, scopes: App.scopes || [] };
  }
}

function renderScopeBar(d) {
  const sel = document.getElementById("scope-select");
  const note = document.getElementById("scope-note");
  if (!sel) return;
  d = d || {};
  // —— 读失败：不是「没配置」，别把下拉禁用掉 ——
  if (d.error) {
    const list = d.scopes || [];
    if (list.length) {
      // 保留上一次的范围列表，至少还能看还能选
      sel.disabled = false;
      sel.innerHTML = list.map(s => {
        const n = s.plugin_total ? ` · ${s.plugin_enabled}/${s.plugin_total} 插件` : "";
        return `<option value="${esc2(s.scope_key)}">${esc2(s.label)}${esc2(n)}</option>`;
      }).join("");
      const cur = d.current || App.currentScope;
      if (cur) sel.value = cur;
      if (note) note.textContent = "读取范围失败，显示的是上一次的结果 —— 点「刷新」重试";
    } else {
      sel.innerHTML = '<option value="">读取失败</option>';
      sel.disabled = true;
      if (note) note.textContent = "读取作用范围失败，请点「刷新」重试";
    }
    return;
  }
  if (!d.configured || !(d.scopes || []).length) {
    sel.innerHTML = '<option value="">未配置游戏目录</option>';
    sel.disabled = true;
    if (note) note.textContent = "请在设置里填「游戏目录」";
    return;
  }
  sel.disabled = false;
  sel.innerHTML = (d.scopes || []).map(s => {
    const n = s.plugin_total ? ` · ${s.plugin_enabled}/${s.plugin_total} 插件` : "";
    return `<option value="${s.key}">${esc2(s.label)}${n}</option>`;
  }).join("");
  sel.value = d.current || "";
  if (note) {
    const cur = currentScopeObj();
    note.textContent = cur ? cur.path : "";
    note.title = cur ? cur.path : "";
  }
}

function esc2(s) {
  if (s == null) return "";
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;")
    .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

/**
 * 搜索命中高亮（2026-10-11 需求）：把 text 中命中 kw（大小写不敏感）的
 * 片段包上 <mark>，其余正常转义。kw 为空只转义不标。
 *
 * 实现纪律：
 *  - **零正则**：用 toLowerCase 副本 + indexOf 循环 —— 正则转义在这一层
 *    叠 HTML 转义太容易翻车（用户关键词里带 . * ( 之类照样安全）。
 *  - **长度守卫**：个别 Unicode 字符 toLowerCase 后长度会变（如 'İ'），
 *    那时下标会错位 —— 检测到长度不一致就退化为纯转义（不标 = 宁可少高亮，
 *    不可错位标错字），过滤匹配本身用的是同一套小写比较，行为一致。
 */
function escHl(text, kw) {
  const s = String(text == null ? "" : text);
  const k = String(kw == null ? "" : kw).trim();
  if (!k) return esc2(s);
  const low = s.toLowerCase();
  const kLow = k.toLowerCase();
  if (low.length !== s.length) return esc2(s);   // 长度守卫（见上）
  let out = "", i = 0;
  while (i < s.length) {
    const hit = low.indexOf(kLow, i);
    if (hit < 0) { out += esc2(s.slice(i)); break; }
    out += esc2(s.slice(i, hit)) + "<mark>"
        + esc2(s.slice(hit, hit + k.length)) + "</mark>";
    i = hit + k.length;
  }
  return out;
}

/** 切换作用范围：所有列表页都要重取（插件/配置/快照都按范围隔离）。 */
async function switchScope(key) {
  try {
    await API.setScope(key);
    App.currentScope = key;
    App.tabs.forEach(t => { t.scope = key; });
    await loadScopes();
    // ★ H3：切范围必须**强制**重读（见 refreshCurrentPage 的 force 参数）
    await refreshCurrentPage(true);
  } catch (e) { toast("切换作用范围失败：" + errText(e), "error"); }
}

/**
 * 重载当前页。
 *
 * `force=true`：编辑页强制重读配置文件清单。
 *
 * ⚠ H3（2026-10-08）：`Editor.loadTree()` 有「已经读到列表就复用」的缓存
 * （`editor.js` 里 `if (!force && this._tree && ...) return renderShell()`）。
 * 切范围时**必须**传 force —— 否则复用的是**上一个范围**的文件清单，
 * 用户切了范围、配置页却还是旧列表（实测复现的缺陷）。
 *
 * 只有「范围真的变了」（切范围 / 改游戏目录）才传 force；
 * 普通导航（`switchPage`）不传，避免每次点文件都整页重建、把左侧列表
 * 的滚动位置冲掉（H4）。
 */
async function refreshCurrentPage(force) {
  const p = App.currentPage;
  if (p === "mods" && window.Mods) await Mods.load();
  else if (p === "plugins") await Plugins.load();
  else if (p === "library" && window.Library) await Library.load();
  else if (p === "packs" && window.Packs) await Packs.load();
  else if (p === "versions" && window.Versions) await Versions.load();     // 旧页面，仅回滚时用
  else if (p === "snapshots" && window.Snapshots) await Snapshots.load();  // 同上
  else if (p === "editor") await Editor.loadTree(force);
  else if (p === "launch" && window.Launch) await Launch.load();
}

async function setGameDir(gameDir) {
  const r = await API.saveSettings({game_dir: gameDir});
  App.settings = await API.getSettings();
  App.currentScope = r.current;
  await loadScopes();
  await refreshCurrentPage(true);   // 换了游戏目录 = 换了范围 → 强制重读
  // ★ 2026-10-14：游戏目录变了 → 顶部启动条的「能否启动 / 模组清单」全变了，必须同步。
  if (window.Launch) { try { Launch.syncGlobalBar(); } catch (e) {} }
  return r;
}

// ---- 导航 ----
function switchPage(page) {
  const prev = App.currentPage;
  // ★ 2026-10-16（用户反馈问题 1）：切页**立刻掐掉上一页在途的加载请求**。
  //   必须在改 `App.currentPage` 之前做 —— 掐掉 = 让旧令牌失效 + abort 请求，
  //   这样还没发出去的请求根本不发（这是把「几十条排队」降到个位数的关键）。
  App.cancelLoad();
  // 离开「启动」页：收起隐藏的 d2rloader.toml 会话（已保存，不会误触发退出询问）
  if (prev === "launch" && page !== "launch" && window.Launch) {
    try { Launch.close(); } catch (e) { /* 关闭失败不阻断导航 */ }
  }
  App.currentPage = page;
  // ★ 2026-10-15（用户反馈问题 3）：记住这次落在哪一页，下次打开直接回到这里。
  //   写在 `switchPage` 里 = **所有**切页路径都会记（导航按钮、菜单、程序内跳转）。
  try { localStorage.setItem(App.LAST_PAGE_KEY, page); } catch (e) { /* 存不了只是回到默认页 */ }
  document.querySelectorAll(".nav-btn").forEach(b => {
    b.classList.toggle("active", b.dataset.page === page);
  });
  document.querySelectorAll(".page").forEach(p => p.classList.remove("active"));
  const el = document.getElementById("page-" + page);
  if (el) el.classList.add("active");
  // ★ D4（2026-10-07）：**无条件重载**当前页。
  //   旧实现在这里逐页 if 判断，漏了 `plugins`（插件管理页），
  //   而且 `load()` 全都没 await —— 于是刚导入/刚改完切过去，
  //   页面还在显示旧数据，必须手动点「刷新」。
  //   用户反馈：「点击插件管理，插件库等页面没实时刷新」。
  //   统一走 `refreshCurrentPage()`：它**六个页面都覆盖**，且每个都 await。
  refreshCurrentPage();
  // ★ 2026-10-14：顶部启动条的**模组清单**不在切页时全量同步 ——
  //   实测每次切页拉 /api/launch + /api/mods 会把 E2E 沙盒段从 ~11s 拖到 ~130s
  //   （切页很频繁，两次请求 × 次数在虚拟时钟下被放大）。
  //   改成**懒刷新**：用户点开下拉的瞬间才拉清单（launch.js initGlobalBar）；
  //   运行状态由 8s 轮询免费更新（状态变化才发请求）。
}

document.querySelectorAll(".nav-btn").forEach(btn => {
  btn.addEventListener("click", () => switchPage(btn.dataset.page));
});

document.getElementById("scope-select")?.addEventListener("change", (e) => {
  switchScope(e.target.value);
});

// ---- 标签页管理 ----
function renderTabList() {
  const list = document.getElementById("tab-list");
  if (!list) return;
  list.innerHTML = "";
  App.tabs.forEach(tab => {
    const item = document.createElement("div");
    item.className = "tab-item" + (tab.id === App.currentTab ? " active" : "") +
      (tab.modified ? " modified" : "");
    // ★ ux A4（2026-10-10）：标签项以前是**纯 div**，键盘 Tab 不到、也不
    //   能用 Enter/Space 打开；里面的 × 只在鼠标悬停时显形（键盘用户
    //   根本看不到有这个东西）。现在补 tabindex/role + 键盘激活。
    item.setAttribute("tabindex", "0");
    item.setAttribute("role", "tab");
    item.setAttribute("aria-selected", tab.id === App.currentTab ? "true" : "false");
    item.innerHTML = `
      <span class="dot"></span>
      <span class="name" title="${esc2(tab.path)}">${esc2(tab.name)}</span>
      <button class="close" aria-label="关闭这个标签页">×</button>
    `;
    item.addEventListener("click", () => selectTab(tab.id));
    item.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" && e.key !== " ") return;
      e.preventDefault();
      selectTab(tab.id);
    });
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
  // ★ 2026-10-11（问题1）：全部标签关掉后回 editor（内含插件管理），
  //   不再切去已废弃的旧插件页。
  else { switchPage("editor"); Editor.render({ tab_id: null, data: null }); }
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
    tab.kind = data.kind;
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
  const fmt = tab ? (tab.kind === "json" ? "JSON" : (tab.fmt || "").toUpperCase()) : "—";
  document.getElementById("status-fmt").textContent = fmt;
  document.getElementById("status-count").textContent =
    tab && tab.data ? `${tab.data.entry_count} 项` : "0 项";
  document.getElementById("status-modified").textContent =
    tab && tab.modified ? "● 未保存" : "";
  const engine = App.settings.engine === "ai" ? "AI 翻译" : "百度翻译";
  const el = document.getElementById("status-engine");
  if (el) el.textContent = engine;

  const d2r = document.getElementById("d2r-display");
  if (d2r) {
    const cur = currentScopeObj();
    d2r.textContent = cur ? `${cur.label} · ${cur.path}` : "未配置游戏目录";
    d2r.title = cur ? cur.path : "";
  }
  const runEl = document.getElementById("game-running");
  if (runEl) runEl.style.display = App.gameRunning ? "inline" : "none";
}

// ---- 模态弹窗 ----
// showModal(html, wide, scroll)：第三参 scroll 为真时给 box 加 `.modal-scroll`
// （内容区滚动 + footer 固定，I1）。未传第三参的旧调用行为不变。
/**
 * 弹窗打开前的触发元素 —— 关闭后把焦点**还回去**（ux A3）。
 * 键盘用户关掉弹窗后焦点要是丢在 body 上，就得从头 Tab 一遍。
 */
let _modalFocusBack = null;

function showModal(html, wide, scroll) {
  const box = document.getElementById("modal-box");
  const overlay = document.getElementById("modal-overlay");
  // ★ ux A3（2026-10-10）：补 dialog 语义。
  //   以前整个弹窗就是个裸 div，读屏软件**不会告诉用户「弹了个窗」**，
  //   键盘 Tab 也能跑到背景上去。现在：role=dialog + aria-modal +
  //   用弹窗标题当可访问名（aria-labelledby）。
  if (!_modalFocusBack && document.activeElement
      && document.activeElement !== document.body) {
    _modalFocusBack = document.activeElement;
  }
  box.className = "modal-box" + (wide ? " wide" : "") + (scroll ? " modal-scroll" : "");
  box.innerHTML = html;
  box.setAttribute("role", "dialog");
  box.setAttribute("aria-modal", "true");
  const title = box.querySelector(".modal-title");
  if (title) {
    if (!title.id) title.id = "modal-title-auto";
    box.setAttribute("aria-labelledby", title.id);
  } else {
    box.removeAttribute("aria-labelledby");
  }
  // 焦点移进弹窗本身（不抢第一个输入框 —— 有些弹窗后面还有自己的
  // `setTimeout(...focus())`，抢了会打架）。
  if (!box.hasAttribute("tabindex")) box.setAttribute("tabindex", "-1");
  overlay.style.display = "flex";
  try { box.focus(); } catch (e) { /* 焦点失败不该挡住弹窗打开 */ }
}

function closeModal() {
  document.getElementById("modal-overlay").style.display = "none";
  window._modalBeforeClose = null;   // 每次关闭都清钩子，避免污染下一个弹窗
  // 焦点归还给打开弹窗的那个元素（可能已经被重画掉了，所以要判存在）
  const back = _modalFocusBack;
  _modalFocusBack = null;
  if (back && document.contains(back) && typeof back.focus === "function") {
    try { back.focus(); } catch (e) { /* 还不了就算了，不该抛 */ }
  }
}

/** 弹窗是不是开着（焦点陷阱与 ESC 都只在开着时生效）。 */
function _modalOpen() {
  const o = document.getElementById("modal-overlay");
  return !!o && o.style.display === "flex";
}

// ★ ux A3：ESC 关闭 + Tab 焦点陷阱。
//   ⚠ 走和「点遮罩」**同一条**路径（含 `_modalBeforeClose` 脏检查钩子），
//   否则确认类弹窗按 ESC 会绕过"取消"分支直接关掉。
document.addEventListener("keydown", (e) => {
  if (!_modalOpen()) return;
  if (e.key === "Escape") {
    e.preventDefault();
    if (typeof window._modalBeforeClose === "function"
        && !window._modalBeforeClose()) return;
    closeModal();
    return;
  }
  if (e.key !== "Tab") return;
  const box = document.getElementById("modal-box");
  const items = Array.prototype.filter.call(
    box.querySelectorAll("a[href],button:not([disabled]),input:not([disabled]),"
      + "select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex='-1'])" ),
    (el) => el.offsetParent !== null || el === box);
  if (!items.length) { e.preventDefault(); box.focus(); return; }
  const first = items[0];
  const last = items[items.length - 1];
  if (e.shiftKey && (document.activeElement === first || document.activeElement === box)) {
    e.preventDefault();
    last.focus();
  } else if (!e.shiftKey && document.activeElement === last) {
    e.preventDefault();
    first.focus();
  }
});

/**
 * 字节数 → 人看的字符串。**不到 1 MB 给 KB，绝不显示「0.0 MB」**——
 * 界面显示「0.0 MB」会让用户以为没东西可搬/可清（实测踩过）。
 */
function humanSize(n) {
  n = Number(n) || 0;
  if (n < 1024) return n + " B";
  if (n < 1048576) return (n / 1024).toFixed(1) + " KB";
  if (n < 1073741824) return (n / 1048576).toFixed(1) + " MB";
  return (n / 1073741824).toFixed(2) + " GB";
}

/** 只有一个「知道了」按钮的完成弹窗（迁移完成那种）。 */
function showModalDone(title, html) {
  showModal(`
    <div class="modal-title">${esc2(title)}</div>
    <div class="modal-body"><div class="notice info"><div class="notice-body">${html}</div></div></div>
    <div class="modal-footer">
      <button class="btn primary" onclick="closeModal()">知道了</button>
    </div>
  `, false, true);
  return Promise.resolve();
}

document.getElementById("modal-overlay").addEventListener("click", (e) => {
  if (e.target.id !== "modal-overlay") return;
  // 脏检查钩子：返回 false 表示「用户取消关闭」，此时不关（I1）
  if (typeof window._modalBeforeClose === "function" && !window._modalBeforeClose()) return;
  closeModal();
});

// ---- ux A1：把「开关」补成真正可访问的开关（2026-10-10）----
//
// 全站的开关（插件启停 / 库勾选 / 布尔配置 / d2rloader.toml）都是
// `<div class="switch" onclick=...>`：读屏软件读不出它是什么、当前开还是关，
// 键盘也 Tab 不到、按不动 —— 而开关恰恰是全站交互的大头。
//
// 做法：视觉与 onclick 逻辑**一律不动**，只补语义与键盘：
//   ① 给每个 `.switch` 补 `role="switch"` / `tabindex="0"` / `aria-checked`
//   ② 用**一处委托**把 Space/Enter 映射成 click（div 天然不响应这两个键）
// ⚠ 用 MutationObserver 自动覆盖所有重画，不去改四处渲染模板 ——
//    漏改一处的代价是「那个页面的开关键盘又按不动」，很难发现。
function syncSwitchA11y() {
  document.querySelectorAll(".switch").forEach((el) => {
    if (el.getAttribute("role") !== "switch") el.setAttribute("role", "switch");
    if (!el.hasAttribute("tabindex")) el.setAttribute("tabindex", "0");
    el.setAttribute("aria-checked",
                    el.classList.contains("on") ? "true" : "false");
    const t = el.getAttribute("title");
    if (t) el.setAttribute("aria-label", t);
  });
}

(function initSwitchA11y() {
  document.addEventListener("keydown", (e) => {
    if (e.key !== " " && e.key !== "Enter") return;
    const el = e.target && e.target.closest
      ? e.target.closest('[role="switch"]') : null;
    if (!el) return;
    e.preventDefault();          // 免得空格把整页往下滚
    el.click();
  });
  const mo = new MutationObserver(() => {
    if (mo._pending) return;
    mo._pending = true;
    // ⚠ 这里用**微任务**而不是 `requestAnimationFrame`：无头 Chrome 的
    //   `--dump-dom` 模式下 rAF 可能根本不触发，观察器回调就永远卡在
    //   「已排队」状态 —— 实测导致 E2E 里 role/tabindex 全是空。
    //   微任务一定会跑，且同样能把一帧内的多次变更合并成一次。
    Promise.resolve().then(() => { mo._pending = false; syncSwitchA11y(); });
  });
  const start = () => {
    syncSwitchA11y();
    mo.observe(document.body, {
      childList: true, subtree: true,
      attributes: true, attributeFilter: ["class"],
    });
  };
  // ⚠ 只监听 class：我们自己去设 aria-* / tabindex 不会把观察器再触发一遍
  //   （否则就是自己喂自己，死循环）。
  if (document.body) start();
  else document.addEventListener("DOMContentLoaded", start);
})();

function confirmDialog(title, msg) {
  return new Promise(resolve => {
    showModal(`
      <div class="modal-title">${esc2(title)}</div>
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
async function openFile(path, scope) {
  if (!path) { toast("未选择文件", "warn"); return; }
  try {
    const r = await API.open(path, scope || scopeQuery());
    // ★ 2026-10-07修的缺陷：这个文件**已经打开着** → 后端返回 reused=true。
    //   原实现无条件 `App.tabs.set(r.tab_id, …)`，于是连点同一个文件
    //   就在「已打开」里不断加一条一模一样的（实测连点 4 次出 4 条）。
    //   编辑器是「一个文件一个缓冲」，两个窗口会让「保存存哪份」没有答案。
    const known = App.tabs.get(r.tab_id);
    if (r.reused && known) {
      // ★ 有未保存改动时**只切过去，不覆盖** —— 覆盖等于无声抹掉你的编辑。
      App.currentTab = r.tab_id;
      renderTabList();
      await selectTab(r.tab_id);
      if (known.modified || r.modified) {
        toast(`已切换到已打开的「${r.name}」（它有未保存的修改，没有覆盖）`, "warn");
      }
      return;
    }
    App.tabs.set(r.tab_id, {
      id: r.tab_id, name: r.name, path: r.path, fmt: r.fmt, kind: r.kind,
      scope: scope || scopeQuery(), modified: !!r.modified, data: r.data,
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

document.getElementById("btn-open-file").addEventListener("click", openFileViaPicker);
document.getElementById("btn-settings").addEventListener("click", () => Settings.open());
document.getElementById("btn-import-archive")?.addEventListener("click", () => Import.open());

// ---- 快捷键（2026-10-31，UI 审核 #51：从"只有编辑页有"扩到三个跨页通用键）----
//
// ★ 为什么集中在这两张表里，而不是每页自己绑：
//   原来 Ctrl+F 是 `document.querySelector(".search-box input").focus()` ——
//   取的是**全文档第一个**搜索框，而各页的搜索框根本不在同一个位置
//   （模组页 #mods-search、库 #lib-search、档案 #packs-search…）。
//   于是"在模组页按 Ctrl+F 把焦点塞给了隐藏着的库搜索框"，打字毫无反应。
//   一张表按 `App.currentPage` 取，才不会串页。
const PAGE_SEARCH = {
  mods: "#mods-search",
  plugins: "#plugin-search",
  library: "#lib-search",
  editor: "#editor-search",
  packs: "#packs-search",
};
/** Ctrl+F：聚焦**当前页**的搜索框（并选中已有内容，方便直接覆盖）。 */
function focusPageSearch() {
  const sel = PAGE_SEARCH[App.currentPage];
  const box = sel ? document.querySelector(sel) : null;
  if (!box) {
    toast("这一页没有搜索框（Ctrl+F 只在有列表的页面可用）", "warn");
    return false;
  }
  box.focus();
  try { box.select(); } catch (e) { /* 部分 input 不支持 select，忽略 */ }
  return true;
}

document.addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.metaKey) {
    if (e.key === "o") { e.preventDefault(); openFileViaPicker(); }
    if (e.key === "s" && App.currentTab) { e.preventDefault(); saveCurrent(); }
    if (e.key === "S" && App.currentTab) { e.preventDefault(); saveAsCurrent(); }
    if (e.key === "w" && App.currentTab) { e.preventDefault(); requestCloseTab(App.currentTab); }
    if (e.key === "z" && App.currentTab) { e.preventDefault(); undoCurrent(); }
    if (e.key === "f") { e.preventDefault(); focusPageSearch(); }
    if (e.key === "i") { e.preventDefault(); Import.open(); }
    if (e.key === ",") { e.preventDefault(); Settings.open(); }
    return;
  }
  // F5：原来绑的是"翻译全部选项名"（且只在有标签页时生效）——
  // 这是个**页内动作**却占了全局最常见的"刷新"键位。现在 F5 = 刷新当前页
  // （复用第 812 行那个 `refreshCurrentPage`，switchPage 也用它，口径一致），
  // 翻译改到 Alt+T（只在编辑页生效），按钮的 title 里也写明了。
  //
  // ★★ 血泪：本轮第一版在这里**另写了一个同名函数** `refreshCurrentPage()` ——
  //   函数声明会提升并**覆盖**上面那个，于是 `switchPage()` 切页时不再加载页面，
  //   各页全空、一连串 `Cannot read properties of null`。
  //   `node --check` 完全通过（语法合法），单测也全绿。守卫见 test_js_static 规则⑧。
  if (e.key === "F5") { e.preventDefault(); refreshCurrentPage(); return; }
  if (e.altKey && (e.key === "t" || e.key === "T")
      && App.currentPage === "editor" && App.currentTab) {
    e.preventDefault();
    Editor.translateAll();
  }
});

/**
 * Esc 的第二层含义（第一层是关弹窗，见上面那段）。
 *
 * 顺序刻意如此：
 *   ① 弹窗开着 → 交给上面那个处理器（它含脏检查钩子），这里直接返回；
 *   ② 光标在**当前页的搜索框**里 → 清空（搜索框按 Esc 清空是标准行为）；
 *   ③ 插件库正在看详情 → 回列表（详情是页内视图，没有"关闭"按钮可点）；
 *   ④ 其它情况什么都不做 —— 别把 Esc 变成"随机干点什么"。
 */
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  // ⚠ 上面那个处理器先执行：它关掉弹窗后 `_modalOpen()` 立刻变假，
  //   如果这里只看 `_modalOpen()`，同一次按键会**顺带**把搜索词清掉/详情关掉。
  //   `defaultPrevented` 才是"已经有人处理过"的可信信号。
  if (e.defaultPrevented || _modalOpen()) return;
  const sel = PAGE_SEARCH[App.currentPage];
  const box = sel ? document.querySelector(sel) : null;
  if (box && document.activeElement === box && box.value) {
    box.value = "";
    box.dispatchEvent(new Event("input", {bubbles: true}));
    e.preventDefault();
    return;
  }
  if (App.currentPage === "library" && window.Library && Library._detail) {
    Library.closeDetail();
    e.preventDefault();
  }
});


/**
 * 搜索框防抖（UI 报告 P1「大列表：搜索每键全量重建无防抖」）。
 *
 * 插件库里上千条时，每敲一个字母就重建整表会明显卡（实测切换页更明显）。
 * 120ms 是手感与性能的折中；E2E 里输入后等 250ms 才断言，不受影响。
 */
function debounceInput(fn, ms) {
  const wait = ms || 120;
  let timer = null;
  return function (...args) {
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => { timer = null; fn.apply(this, args); }, wait);
  };
}

// ---- 顶部菜单栏 ----
// ⚠ 这里原来还有一份同名的 `closeMenus()`（只摘 class、不维护 aria-expanded），
//   被下面那份带 ARIA 的**静默覆盖**掉了 —— 属于死代码，2026-10-31 删除。
//   保留的是下面那份（关闭时把 aria-expanded 一起复位）。

/**
 * 开关一个下拉菜单，并维护 ARIA 状态。
 *
 * ★ 2026-10-10（UI 报告 P1「菜单非标准语义」）：以前纯靠 class 切换，
 *   读屏软件不知道这是个菜单、也不知道它现在是开是关。现在：
 *   - `aria-expanded` 跟着开合变
 *   - 打开时把焦点移到第一项，关闭时还给触发按钮
 *   - ↑↓ 在菜单项之间移动、Esc 关闭（原来只有 Esc）
 *
 * @param {Event} ev点击事件（用来 stopPropagation，不让外层的「点空白关闭」误触发）
 * @param {string} name 菜单名（file / tools / settings）
 * @param {boolean} force true=强制打开，false=强制关闭，undefined=切换
 */
function toggleMenu(ev, name, force) {
  if (ev) ev.stopPropagation();
  const btn = ev && ev.currentTarget;
  const wrap = btn ? btn.closest(".menu") : document.querySelector(`.menu[data-menu="${name}"]`);
  if (!wrap) return;
  const willOpen = (force === undefined) ? !wrap.classList.contains("open") : !!force;
  closeMenus();
  if (!willOpen) return;
  wrap.classList.add("open");
  const trigger = wrap.querySelector(".menu-btn");
  if (trigger) trigger.setAttribute("aria-expanded", "true");
  const first = wrap.querySelector(".menu-drop button");
  // 焦点交给第一项：键盘用户打开后直接能 ↓ 下去，不用再 Tab 一遍
  if (first) { try { first.focus(); } catch (e) { /* 焦点失败不挡开菜单 */ } }
}

function closeMenus() {
  document.querySelectorAll(".menu.open").forEach((m) => {
    m.classList.remove("open");
    const b = m.querySelector(".menu-btn");
    if (b) b.setAttribute("aria-expanded", "false");
  });
}

document.addEventListener("click", closeMenus);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") { closeMenus(); return; }
  // ↑↓ 在菜单内移动（标准菜单行为；以前只有 Esc 能关）
  if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
  const open = document.querySelector(".menu.open");
  if (!open) return;
  const items = Array.prototype.slice.call(open.querySelectorAll(".menu-drop button"));
  if (!items.length) return;
  e.preventDefault();
  const at = items.indexOf(document.activeElement);
  const next = e.key === "ArrowDown"
    ? (at < 0 || at === items.length - 1 ? 0 : at + 1)
    : (at <= 0 ? items.length - 1 : at - 1);
  items[next].focus();
});

/**
 * 快捷键一览（P2 B4 / P1 剩余项）。
 *
 * 以前只有部分菜单项挂了 `.kbd` 提示，用户要靠猜。这里给一份完整清单，
 * **并且从真实的 keydown 处理里抄**，不是手写一份可能过期的表 ——
 * 以后增删快捷键，这里跟着改（改完记得两边一致）。
 */
function showShortcuts() {
  const rows = [
    ["Ctrl+O", "打开配置文件"],
    ["Ctrl+S", "保存当前配置"],
    ["Ctrl+Shift+S", "另存为"],
    ["Ctrl+W", "关闭当前标签"],
    ["Ctrl+Z", "撤销上一步"],
    ["Ctrl+F", "跳到搜索框"],
    ["Ctrl+I", "从文件导入"],
    ["Ctrl+,", "打开设置"],
    ["F5", "翻译当前文件"],
    ["Esc", "关闭弹窗 / 下拉菜单"],
    ["↑ ↓", "在下拉菜单里移动"],
    ["Tab", "在控件间移动（焦点有高亮）"],
  ];
  showModal(`
    <div class="modal-title">快捷键</div>
    <div class="modal-body">
      <table class="kbd-table">
        ${rows.map(r => `<tr><td><kbd>${esc2(r[0])}</kbd></td><td>${esc2(r[1])}</td></tr>`).join("")}
      </table>
    </div>
    <div class="modal-footer">
      <button class="btn primary" onclick="closeModal()">知道了</button>
    </div>
  `, false, true);
}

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
    case "shortcuts": showShortcuts(); break;
    case "import-archive": Import.open(); break;
    // 2026-10-31：三个动作入口收敛成"跳到环境档案页"，动作在页内点
    case "open-packs": switchPage("packs"); break;
    case "create-pack": switchPage("packs"); break;          // 旧快捷键兼容
    case "switch-pack": switchPage("packs"); break;
    case "create-snapshot": switchPage("packs"); break;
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
    case "open-d2rloader-toml": await Editor.openD2RLoaderToml(); break;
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
    App.meta = await API.meta();       // 让设置页显示条数同步归零（C2）
    toast(`已清空翻译缓存（删掉 ${r.cleared} 条）`, "ok");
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
        <input type="text" id="saveas-path" value="${esc2(tab ? tab.path : "")}">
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
    tab.name = r.name; tab.path = r.path; tab.fmt = r.fmt; tab.kind = r.kind;
    tab.modified = false; tab.data = r.data;
    renderTabList();
    updateStatus();
    Editor.render(Object.assign({}, r, { tab_id: App.currentTab }));
    toast(r.bak ? `已另存为 ${r.name}（目标原文件已备份）` : `已另存为 ${r.name}`, "ok");
  } catch (e) { toast("另存为失败：" + errText(e), "error"); }
}

async function saveCurrent() {
  // ★ ux A6（2026-10-10）：以前没打开文件就点「文件→保存」是**静默 return**，
  //   用户以为程序卡死。对比「另存为」是有 toast 的，两处行为不一致。
  //   状态可见原则：点了没反应比报错更糟，至少要告诉用户为什么没动静。
  if (!App.currentTab) {
    toast("没有打开的配置文件可保存", "warn");
    return;
  }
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

// ---- 游戏运行状态（E7：在跑时所有写操作都会被阻止）----
/**
 * 轮询「游戏是否在运行」（每 8s 一次）。
 *
 * ★ 2026-10-17（用户反馈「反复切换页面仍要等很久」）：**加防重入**。
 *   原来是无保护的 `setInterval(pollGameRunning, 8000)` —— 而后端是**串行**的
 *   （实测 8 并发 = 逐条排队），一旦后端被别的请求堵住，这一次 `/api/game/running`
 *   可能十几秒才回来 → **同一个轮询在同一时刻有 3~4 个在飞**（探针实测见到
 *   5371ms / 13300ms 等叠加），自己把队列越堆越长。
 *   现在：上一次没回来就**直接跳过这一跳**，绝不自我叠加。
 */
let _pollInFlight = false;

let _pollFails = 0;

async function pollGameRunning() {
  if (_pollInFlight) return;          // 上一跳还没回来 → 跳过（不是错误）
  _pollInFlight = true;
  try {
    const r = await API.gameRunning();
    // ★ 2026-11-01（用户报「进程没了还显示正在运行」）：这里以前只传布尔，
    //   而启动条要靠**再发两个请求**（/api/launch + /api/mods）才知道怎么画，
    //   那两个请求只要有一次没成功，芯片就永远停在上一次的样子。
    //   现在把「当次检测结果 + 进程明细」直接交给它，单请求、当场渲染。
    if (window.Launch) {
      try { Launch.syncGlobalRunning(r.running, r.processes, r.ghosts); } catch (e) {}
    }
    if (r.running !== App.gameRunning) {
      App.gameRunning = r.running;
      updateStatus();
      // ★ 2026-10-10（UI 报告 P0）：游戏在跑时，编辑器页以前**看起来照样能改**，
      //   改完存下去才被后端拦（或者干脆写坏正在用的文件）。状态一变就重画
      //   编辑器，让「只读」是**看得见**的，不只是存的时候才报错。
      if (App.currentPage === "editor" && window.Editor) {
        // ⚠ `Editor.render()` 的每个调用点都必须带 tab_id（项目血泪线⓪，
        //   tests/test_fixes.py 有静态守卫逐个扫）。这里传 currentData 时
        //   显式补上，别让守卫报红。
        try {
          Editor.render(Object.assign({}, Editor.currentData,
                                      { tab_id: App.currentTab }));
        } catch (e2) { /* 重画失败别影响轮询 */ }
      }
      if (r.running) toast("检测到游戏正在运行：为避免写坏文件，修改类操作已被阻止", "warn");
    }
    _pollFails = 0;
  } catch (e) {
    // ★ 2026-11-01：以前这里是**纯静默**。后端一时抽风（重启 / 卡住）时，
    //   界面会一直停在旧状态且毫无提示 —— 用户以为「游戏还在跑」。
    //   连续失败两次就把芯片标成「状态未知」，并告知原因，别让旧状态冒充事实。
    _pollFails += 1;
    if (_pollFails >= 2 && window.Launch && Launch.markUnknown) {
      try { Launch.markUnknown(errText(e)); } catch (e2) {}
    }
  }
  finally { _pollInFlight = false; }
}

// ---- 初始化 ----
async function init() {
  Bridge.init();
  try { App.meta = await API.meta(); } catch (e) {}
  // 2026-10-11：「文件」菜单底部显示应用版本号（年.月.周.序号）。
  //   meta 拿不到 / 缺字段就留空 —— 绝不显示编造出来的版本。
  const verEl = document.getElementById("menu-appver");
  if (verEl) {
    const v = (App.meta && App.meta.app_version) || "";
    verEl.textContent = v ? ("版本 " + v) : "";
  }
  try {
    App.settings = await API.getSettings();
  } catch (e) {
    toast("读取设置失败：" + errText(e), "error");
  }
  Theme.init();
  App.initScopeGuide();
  await loadScopes();
  updateStatus();
  // ★ 2026-10-14：全局启动条（模组选择 + 启动/关闭/刷新 + 状态芯片）。
  //   控件本体在 menubar 里、所有页面常驻；这里只负责**初始化一次**（绑定 + 首次同步）。
  //   不 await：首屏不该等这两次请求（失败也只是顶部栏显示降级，不挡别的功能）。
  if (window.Launch) { try { Launch.initGlobalBar(); } catch (e) { /* 不阻断启动 */ } }
  await Plugins.load();
  // ★ 2026-10-11（问题1）：启动默认页 = editor（配置编辑页，内含新插件管理）。
  //   旧实现只靠 index.html 里写死的 `page.active`（当时在 page-plugins 上），
  //   HTML 一改、JS 不渲染，启动就是半成品页。现在 JS 显式渲染：
  //   switchPage 同步切类名，再以空数据调 Editor 的 render（内部走 loadTree
  //   画出外壳与左栏插件列表）。有已恢复的标签时 selectTab 已切过去，这里不抢。
  //   ★ 2026-10-15（用户反馈问题 3）：默认页改成「上次所在页面」（无记录 → editor）。
  //     只有 editor 需要额外那句 Editor 的 render 画外壳；别的页 switchPage
  //     里的 `refreshCurrentPage()` 已经把内容加载好了。
  //     ⚠ 这段注释里**不能出现「Editor 点 render 带左括号」的字面量** ——
  //       `tests/test_fixes.py` 用正则扫「所有调用点都带 tab_id」，
  //       注释里的同形字样会被误当成调用点（本次实测踩到）。
  if (!App.currentTab) {
    const start = App.rememberedPage();
    switchPage(start);
    if (start === "editor") Editor.render({ tab_id: null, data: null });
  }
  pollGameRunning();
  setInterval(pollGameRunning, 8000);
  // ★ 2026-11-01：标签页在后台时定时器被浏览器节流（可能几十秒才走一跳），
  //   切回来的第一眼看到的就是旧状态。回到前台立刻补一次，别让用户等。
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) pollGameRunning();
  });
  // ★ 2026-11-01：玩家模式里「这条只能改原文」的按钮跳过来时带 #open=<路径>，
  //   这里接住并直接打开那个文件（否则玩家切到开发者页还得自己找文件）。
  var _oh = String(location.hash || "");
  if (_oh.indexOf("#open=") === 0) {
    var _op = "";
    try { _op = decodeURIComponent(_oh.slice(6)); } catch (e) { _op = ""; }
    try { history.replaceState(null, "", location.pathname + location.search); } catch (e) {}
    if (_op) { switchPage("editor"); openFile(_op); }
  }
  // ★ P4c：设置里的「启动时检查更新」（默认关）。仍不 await —— 见 HubCheck 处注释。
  //   ★ P4c-2：闸门抽进 `HubCheck.maybeOnStart()`，好让这一条**可测**
  //   （内联在 init 里的 `if` 在 E2E 里跑不到那条分支，等于零覆盖）。
  HubCheck.maybeOnStart(App.settings);
}

// ---- 启动时检查更新（P4c）----
// 设置项 `hub_check_on_start` 自 P2 就进了 DEFAULT_SETTINGS，但一直**没人消费**。
// 这里接上：**只提示、绝不自动装**（可行性分析 §4.4 的硬约束）。
//
// ⚠ 不 await、失败静默：检查要走外网，首屏不该等它；断网时更不该在启动弹错。
const HubCheck = {
  /**
   * 启动闸门：**只有设置里开了才检查**。抽成方法是为了可测 ——
   * 内联在 init 里的 `if` 在 E2E 里无法单独断言（那条分支跑不到）。
   * @returns {boolean} 本次是否触发了检查
   */
  maybeOnStart(settings) {
    const on = !!(settings && settings.hub_check_on_start);
    if (on) this.onStart();
    return on;
  },
  async onStart() {
    try {
      const r = await API.hubCheckUpdates();
      const n = (r && r.count) || 0;
      if (n > 0) toast(`发现 ${n} 个插件可更新 —— 到「插件库」页查看`, "ok");
    } catch (e) { /* 启动检查失败不打扰用户 */ }
  },
};

// ---- 打开当前文件夹（H4）----
// 测试缝：E2E 注入假打开器（OpenFolder._stub），避免真的弹资源管理器。
const OpenFolder = {
  _stub: null,
  async open(dir) {
    if (!dir) { toast("没有可打开的目录", "warn"); return null; }
    if (OpenFolder._stub) return OpenFolder._stub(dir);
    try {
      const r = await API.reveal(dir);
      if (!r || !r.ok) {
        toast("打开文件夹失败：" + ((r && r.error) || "未知错误"), "error");
        return r || null;
      }
      return r;
    } catch (e) {
      toast("打开文件夹失败：" + errText(e), "error");
      return null;
    }
  },
};

// ---- 亮/暗主题（H7）----
const Theme = {
  _mq: null,
  /** 把模式（dark/light/system）解析成实际主题（dark/light）。 */
  resolve(mode) {
    if (!mode || mode === "system") {
      try {
        return (window.matchMedia &&
          window.matchMedia("(prefers-color-scheme: light)").matches)
          ? "light" : "dark";
      } catch (e) { return "dark"; }
    }
    return mode === "light" ? "light" : "dark";
  },
  /** 当前设置里的主题模式。 */
  current() { return (App.settings && App.settings.theme) || "dark"; },
  /** 应用主题到 <html data-theme>。 */
  apply(mode) {
    const resolved = this.resolve(mode || this.current());
    document.documentElement.setAttribute("data-theme", resolved);
    return resolved;
  },
  /** 修改并持久化主题。 */
  async set(mode) {
    App.settings.theme = mode;
    this.apply(mode);
    try { await API.saveSettings({theme: mode}); } catch (e) { /* 持久化失败不阻断 */ }
    this._watchSystem();
  },
  /** I2：菜单栏按钮 —— 暗 ⇄ 亮 两态切换（当前为 system 时按实际生效主题翻转）。 */
  async toggle() {
    const cur = this.resolve(this.current());           // 实际生效主题（system 也解析掉）
    await this.set(cur === "light" ? "dark" : "light");
  },
  /** 启动时按设置应用，并在「跟随系统」时监听系统变化。 */
  init() {
    this.apply(this.current());
    this._watchSystem();
  },
  _watchSystem() {
    if (!window.matchMedia) return;
    if (!this._mq) {
      this._mq = window.matchMedia("(prefers-color-scheme: light)");
      const handler = () => { if (this.current() === "system") this.apply("system"); };
      if (this._mq.addEventListener) this._mq.addEventListener("change", handler);
      else if (this._mq.addListener) this._mq.addListener(handler);
    }
  },
};

window.App = App;
window.API = API;
window.HubCheck = HubCheck;
window.Bridge = Bridge;
window.OpenFolder = OpenFolder;
window.Theme = Theme;
window.switchPage = switchPage;
window.switchScope = switchScope;
window.loadScopes = loadScopes;
window.refreshCurrentPage = refreshCurrentPage;
window.setGameDir = setGameDir;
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
window.esc2 = esc2;
window.escHl = escHl;

/**
 * 「未归类」条目的来源包显示文案（2026-10-13，编辑页与库页共用一份）。
 *
 * ★ 实测发现：旧记录里的 source 是**解压临时目录**
 *   （形如 %TEMP%\d2rl_lib_extract\<hash>），导入结束就被清理 ——
 *   显示出来像界面坏了（用户截图里就是它）。新记录已改记真实包名
 *   （见 web/api.py）；旧记录在这里降级显示，原始路径仍留在 title 里备查。
 *
 * ⚠ 用 indexOf 而不是正则字符类：反斜杠在字符类里极易被转义吃掉
 *   （写错成 [/] 时只匹配 /，Windows 路径永远匹配不到）。
 */
function uncSourceLabel(src) {
  const v = String(src || "");
  if (!v) return "（未记录来源）";
  // ⚠ 用 indexOf 而不是正则字符类：反斜杠在字符类里极易被转义吃掉，
  //   写错成 [/] 时只匹配正斜杠，Windows 路径就永远匹配不到。
  if (v.indexOf("d2rl_lib_extract") >= 0
      || v.indexOf("\\Temp\\") >= 0 || v.indexOf("/Temp/") >= 0) {
    return "（临时目录，导入时的原始包名未记录）";
  }
  // 长路径只留末两段，够辨认又不撑破侧栏/卡片（反斜杠与正斜杠都当分隔符）
  const parts = v.replace(/[\\/]+$/, "").split(/[\\/]/);
  return parts.length > 2 ? "…\\" + parts.slice(-2).join("\\") : v;
}
window.uncSourceLabel = uncSourceLabel;
window.menuAction = menuAction;
window.toggleMenu = toggleMenu;

init();
