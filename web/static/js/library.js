// ===== 插件库页（第 3 节第 4/5/6/7/10/11/12/13 条的界面部分）=====
//
// 血泪线（照 plugins.js 的 H1 约定）：
//   ① **路径/文件名绝不进 onclick**，数据全在 this.entries 里，
//      内联事件只传 int 下标。含反斜杠的字符串进内联属性会被 JS 吃掉
//      （`\U` `\b` `\1`），这是实测踩过的坑。
//   ② `/api/library/install` 的 `value` 是 **str**（不是 bool）。
//      本项目 pydantic 开了严格模式，传 bool 一律 422。
//   ③局部刷新只换内层 HTML，**不替换 .scroll-area 本身**（换了 scrollTop 归零）。
// A4：体检问题的中文名（后端给的 type 直接显示会看不懂）
const HEALTH_LABELS = {
  zombie: "僵尸条目",
  duplicate: "内容重复",
  legacy: "旧结构残留",
  empty_dir: "空文件夹",
  orphan: "孤儿文件夹",
};

const Library = {
  data: null,
  entries: [],       // 全部条目（含未被筛选命中的），内联事件的下标来源
  filterTag: "",     // 按标签筛选；空 = 不筛
  filterState: "",   // 按三态筛选；空 = 不筛
  filterLoaded: "",  // F3：按"是否装到使用目录"筛选；空 = 不筛（yes / no）
  groupMode: "author",   // author | none
  collapsed: {},     // 作者分组折叠状态
  cfgState: {},      // lib_name -> {changed, reason, keys_total, keys_changed}

  // ---------- 主流程 ----------

  async load() {
    const page = document.getElementById("page-library");
    if (!page) return;
    page.innerHTML = `
      <div class="loading-state">
        <div class="spinner"></div>
        <div class="title">正在读取插件库…</div>
      </div>`;
    try {
      const data = await API.getLibrary(scopeQuery());
      this.data = data;
      this.entries = data.entries || [];
      if (!data.configured) {
        page.innerHTML = `
          <div class="empty-state">
            <div class="icon">📦</div>
            <div class="title">未配置游戏目录</div>
            <div class="desc">在设置里填「游戏目录」后，插件库才能对齐各模组的使用目录</div>
            <button class="btn primary" onclick="Settings.open()">打开设置</button>
          </div>`;
        return;
      }
      page.innerHTML = this.shell();
      this.bindEvents();
      this.render();
      this.loadConfigStates();
      this.loadUnclassified();
    } catch (e) {
      page.innerHTML = `
        <div class="empty-state">
          <div class="icon">⚠</div>
          <div class="title">加载失败</div>
          <div class="desc">${esc2(errText(e))}</div>
          <button class="btn" onclick="Library.load()">重试</button>
        </div>`;
    }
  },

  /**
   * 外壳（工具栏 + 滚动区）。reload() 只更新滚动区内层，不动这个结构。
   *
   * ⚠ 工具条里那个「打开当前文件夹」= 打开**库自己的目录**（看原件放在哪、
   * 文件夹结构）。2026-10-07 用户反馈删掉了原来的「打开文件」按钮：它和
   * 「＋ 导入进库」功能重复（两个都是选文件/文件夹往库里塞），两个入口摆
   * 在一起只会让人犹豫该点哪个。选包入库统一走「导入进库」这一个入口。
   *
   * ⚠ 这段说明**必须写在模板字符串外面**。第一版把它写成 `//` 注释放在
   * 反引号里，结果整段被当正文渲染到页面上（用户截图里那一大堆字）——
   * 模板字符串里的 `//` 不是注释，只是普通字符。
   */
  shell() {
    const d = this.data || {};
    const stats = d.stats || {};
    return `
      <div class="toolbar">
        <div class="search-box">
          ${icon("search")}
          <input type="text" id="lib-search" placeholder="搜索插件 / 作者 / 标签...">
        </div>
        <button class="btn primary" id="lib-btn-import" title="从本地文件 / 文件夹 / zip 选一个插件包收进库"
                >＋ 导入到库</button>
        <button class="btn" id="lib-btn-check-all">全部启用</button>
        <button class="btn" id="lib-btn-uncheck-all">全部关闭</button>
        <button class="btn" id="lib-btn-open-dir" title="在资源管理器里打开插件库的目录"
                >打开当前文件夹</button>
        <button class="btn" id="lib-btn-refresh">刷新</button>
        <button class="btn" id="lib-btn-rules" title="查看导入规则模块（每个模块一张卡，含 README 出处）"
                >导入规则</button>
        <button class="btn" id="lib-btn-health" title="扫出僵尸条目、重复包、旧结构残留、空文件夹（只报告，清理也只是移到备份）"
                >库体检</button>
        <button class="btn" id="lib-btn-translate" title="给插件名生成中文摘要（走现成的翻译缓存）">翻译摘要</button>
        <div class="spacer"></div>
        <span class="scope-chip" title="${esc2((d.scope || {}).path || "")}">
          范围：${esc2((d.scope || {}).label || "-")}
        </span>
      </div>
      <div class="lib-filterbar">
        <span class="lib-filter-label">三态</span>
        <span class="lib-chips" id="lib-state-chips">
          <span class="lib-chip${this.filterState === "" ? " on" : ""}"
                onclick="Library.setStateFilter('')">全部</span>
          <span class="lib-chip works${this.filterState === "works" ? " on" : ""}"
                onclick="Library.setStateFilter('works')">能用 ${stats.works || 0}</span>
          <span class="lib-chip broken${this.filterState === "broken" ? " on" : ""}"
                onclick="Library.setStateFilter('broken')">不能用 ${stats.broken || 0}</span>
          <span class="lib-chip unknown${this.filterState === "unknown" ? " on" : ""}"
                onclick="Library.setStateFilter('unknown')">还不知道 ${stats.unknown || 0}</span>
        </span>
        <span class="lib-filter-label">标签</span>
        <span class="lib-chips" id="lib-tag-chips">
          <span class="lib-chip${(!this.filterTag && !this.filterLoaded) ? " on" : ""}"
                onclick="Library.clearFilters()">全部</span>
          <span class="lib-chip loaded${this.filterLoaded === "yes" ? " on" : ""}"
                title="已装到使用目录（= 勾选生效中）"
                onclick="Library.setLoadedFilter('yes')"
                >已加载 ${stats.installed || 0}</span>
          <span class="lib-chip unloaded${this.filterLoaded === "no" ? " on" : ""}"
                title="还没装到使用目录（库里有、使用目录没有）"
                onclick="Library.setLoadedFilter('no')"
                >未加载 ${stats.not_installed || 0}</span>
          ${(this.getTags() || []).map((t, i) =>
            `<span class="lib-chip tag${this.filterTag === t ? " on" : ""}"
                onclick="Library.setTagFilterByIndex(${i})"
                title="${esc2(t)}">${esc2(t)}</span>`).join("")}
          <span class="lib-chip tag-manage" onclick="Library.manageTags()"
                title="增删标签">${icon("tag")} 标签</span>
        </span>
        <span class="spacer"></span>
        <label class="chk"><input type="checkbox" id="lib-group-author"
          ${this.groupMode === "author" ? "checked" : ""}>按作者分组</label>
      </div>
      <div class="unc-box" id="unclassified-box" hidden></div>
        <div class="scroll-area">
        <div class="plugin-notices" id="lib-notices">${this.renderNotices()}</div>
        <div id="lib-list"></div>
        <div class="plugin-stats" id="lib-stats">${this.renderStats()}</div>
      </div>`;
  },

  /**
   * 顶部提示条：本次运行的实测信息。
   *
   * 2026-10-07 用户反馈：打包后的 exe 里这一大段介绍占地方、废话多，
   * 要求「缩短成极简短的介绍」。现在只留一行实测数字；
   * 「插件从不声明自己适配哪个版本…」那段解释整段删掉
   *（它是对开发者的解释，不是用户要看的状态）。
   * 没跑过游戏时保留一行短提示，因为那是**可操作信息**（告诉你去启动一次）。
   */
  renderNotices() {
    const d = this.data || {};
    const s = d.scope_summary || {};
    if (!s || (!s.loader_version && !s.game_version && !s.plugins_loaded)) {
      return `<div class="notice">
        <div class="notice-hint">「还不知道」不代表插件坏了，只代表<b>还没跑过游戏</b>或日志已被清。启动一次游戏后这里会显示实测数据。</div>
      </div>`;
    }
    return `<div class="notice info">
      <div class="notice-body">
        loader ${esc2(s.loader_version || "?")} · 游戏 ${esc2(s.game_version || "?")} ·
        加载 ${s.plugins_loaded == null ? "?" : s.plugins_loaded} 个插件
        ${s.loaded_at ? " · " + new Date(s.loaded_at * 1000).toLocaleString("zh-CN") : ""}
      </div>
    </div>`;
  },

  renderStats() {
    const stats = (this.data && this.data.stats) || {};
    return `
      <span>库里共 ${stats.total || 0} 个</span>
      <span class="stat-on">已勾上 ${stats.installed || 0}</span>
      <span class="stat-on">能用 ${stats.works || 0}</span>
      <span class="stat-off">不能用 ${stats.broken || 0}</span>
      <span class="stat-extra">还不知道 ${stats.unknown || 0}</span>`;
  },

  /**
   * 当前标签列表。
   *
   * ★ F2（2026-10-07）：从 `this.data.tags` 读（后端 = 索引里的用户自定义值，
   * 没设置过时后端给内置默认）。`preset_tags` 是旧字段名，作为兜底保留 ——
   * 老版本后端只认它。
   */
  getTags() {
    const d = this.data || {};
    const t = d.tags || d.preset_tags || [];
    return Array.isArray(t) ? t : [];
  },

  /** 当前筛选条件下的条目。 */
  filtered() {
    const kw = (document.getElementById("lib-search")?.value || "").trim().toLowerCase();
    return (this.entries || []).filter(e => {
      if (this.filterState && e.state !== this.filterState) return false;
      if (this.filterTag && (e.tags || []).indexOf(this.filterTag) < 0) return false;
      // ★ F3：已加载 / 未加载（= 是否装到使用目录）。
      //   与「三态」是**两个维度**：三态说的是"装了能不能跑"（读自日志），
      //   这里是"装没装"（看使用目录里的文件）。两者都可能有用，不能合并。
      if (this.filterLoaded) {
        const installed = this.isChecked(e);
        if (this.filterLoaded === "yes" && !installed) return false;
        if (this.filterLoaded === "no" && installed) return false;
      }
      if (kw) {
        // ★ 2026-10-11（需求：搜索匹配译名/手动别名）：补 **display_name** ——
        //   列表上显示的就是它（译名或改名），以前却不在词表里：
        //   「看着叫这个名，搜这个名却搜不到」。其余字段保持不变。
        const hay = [e.display_name, e.stem, e.lib_name, e.author, e.plugin_id,
                     (e.tags || []).join(" "), e.state_label].join(" ").toLowerCase();
        if (hay.indexOf(kw) < 0) return false;
      }
      return true;
    });
  },

  // ---------- 渲染 ----------

  render() {
    const box = document.getElementById("lib-list");
    if (!box) return;
    const list = this.filtered();
    if (!list.length) {
      box.innerHTML = `<div class="empty-state">
        <div class="title">${(this.entries || []).length ? "没有匹配的插件" : "库里还没有插件"}</div>
        <div class="desc">${(this.entries || []).length
          ? "换个筛选条件试试" : "用「＋ 导入进库」把插件收进来；收进来的插件默认不启用，勾上才生效"}</div>
      </div>`;
      return;
    }
    if (this.groupMode === "author") {
      const groups = {};
      list.forEach(e => {
        const a = e.author || "未知作者";
        (groups[a] = groups[a] || []).push(e);
      });
      const keys = Object.keys(groups).sort((a, b) => a.toLowerCase() < b.toLowerCase() ? -1 : 1);
      box.innerHTML = keys.map(a => {
        // H1：分组名不进 onclick，用作者名在 this._authors 里的下标寻址
        const gi = (this._authors = this._authors || []);
        let idx = gi.indexOf(a);
        if (idx < 0) { gi.push(a); idx = gi.length - 1; }
        const col = this.collapsed[a] ? " collapsed" : "";
        return `<div class="group-section lib-group${col}">
          <div class="group-header" onclick="Library.toggleGroup(${idx})">
            <span class="arrow">▼</span>
            <span>${esc2(a)}</span>
            <span class="count">${groups[a].length} 个</span>
          </div>
          <div class="group-entries">${groups[a].map(e => this.row(e)).join("")}</div>
        </div>`;
      }).join("");
    } else {
      box.innerHTML = list.map(e => this.row(e)).join("");
    }
    const st = document.getElementById("lib-stats");
    if (st) st.innerHTML = this.renderStats();
  },

  /** 单行。**所有含反斜杠/文件名的值都不进 onclick**。 */
  row(e) {
    const all = this.entries || [];
    const i = all.indexOf(e);
    const on = this.isChecked(e);
    const cfg = this.cfgState[e.lib_name];
    // 2026-10-11：搜索命中高亮（与 filtered() 读同一个输入框）
    const kw = (document.getElementById("lib-search")?.value || "").trim();
    return `
      <div class="lib-row${on ? "" : " off"}" data-lib="${esc2(e.lib_name)}">
        <div class="switch ${on ? "on" : ""}" title="${on ? "点击取消勾选" : "点击勾上"}"
             onclick="Library.toggleByIndex(${i})"><div class="knob"></div></div>
        <div class="info">
          <div class="name">
            ${window.escHl ? escHl(e.display_name || e.stem || e.lib_name, kw)
                           : esc2(e.display_name || e.stem || e.lib_name)}
            ${e.name_source === "override"
              ? '<span class="lib-meta src" title="手工改过名字（插件管理页与插件库共用同一份）">（你改过的名字）</span>' : ""}
            ${e.lib_exists ? "" : '<span class="lib-warn" title="库本体文件不见了，勾选会失败">本体缺失</span>'}
            ${this.stateBadge(e)}
            <button class="btn-icon" title="重命名插件（与插件管理页共用同一份名字）"
                    onclick="Library.editNameByIndex(${i})">${icon("pencilSquare")}</button>
            <button class="btn-icon" title="编辑标签与版本" onclick="Library.editMetaByIndex(${i})">${icon("pencil")}</button>
            <button class="btn-icon" title="从库里移除（不可逆，会先备份）"
                    onclick="Library.removeByIndex(${i})">${icon("trash")}</button>
          </div>
          ${this.summaryHtml(e)}
          <div class="lib-dims">
            ${this.dim("游戏", e.game_build, e.game_build_source)}
            ${this.dim("模组", e.mod_scope, e.mod_scope_source)}
            ${this.dim("loader", e.loader_version, e.loader_version_source)}
          </div>
          <div class="lib-tags">${(e.tags || []).map(t =>
            `<span class="lib-tag" onclick="Library.setTagFilter('${esc2(t)}')">${esc2(t)}</span>`).join("")}
            <span class="lib-tag-add" onclick="Library.editMetaByIndex(${i})">＋标签</span>
          </div>
          <div class="lib-config">${this.configHtml(e, cfg)}</div>
          ${e.has_log ? "" : '<div class="lib-meta src">暂无该插件的运行日志 —— 三态只能显示「还不知道」</div>'}
        </div>
      </div>`;
  },

  stateBadge(e) {
    const cls = e.state === "works" ? "works"
              : e.state === "broken" ? "broken" : "unknown";
    const mark = e.state === "works" ? "✓" : e.state === "broken" ? "✕" : "?";
    const src = e.state_source === "manual" ? "（你手填的）" : "";
    return `<span class="lib-state ${cls}" title="${e.state === "unknown"
      ? "没有日志记录，不等于插件坏了" : "读自该插件日志最后一条有结论的记录"}">${mark} ${esc2(e.state_label)}${src}</span>`;
  },

  /** 一个版本维度。`src` 为 manual 时明确标出「这是手填的」。 */
  dim(label, value, src) {
    if (!value) return `<span class="lib-dim empty" title="没有日志记录，也没有手填值">${label}：—</span>`;
    const tip = src === "manual" ? "这是你手填的值，优先于日志读出来的"
                                 : "读自运行日志";
    return `<span class="lib-dim" title="${tip}">${label}：${esc2(value)}<span class="src">${src === "manual" ? "手填" : "日志"}</span></span>`;
  },

  configHtml(e, cfg) {
    if (!e.factory_config_exists) {
      return `<span class="src">库里没存出厂配置</span>
        <span class="lib-link" onclick="Library.storeConfigByIndex(${(this.entries || []).indexOf(e)})">存入当前配置</span>`;
    }
    let mark;
    if (!cfg) mark = `<span class="src">正在判定是否改动…</span>`;
    else if (cfg.changed === true) mark = `<span class="lib-changed yes" title="改动过的键：${esc2((cfg.changed_keys || []).join("、"))}">已改动（${cfg.keys_changed}/${cfg.keys_total} 项）</span>`;
    else if (cfg.changed === false) mark = `<span class="lib-changed no">未改动</span>`;
    else mark = `<span class="lib-changed unknown" title="${esc2(cfg.reason || "比不出来")}">不知道有没有改动</span>`;
    // ★ H2（2026-10-08）：这里原来直接显示 `config_basename`（裸文件名，
    //   如 `ruffneckk-floating-damage.toml`），用户看不懂。
    //   改成显示**继承自插件的可读名**（自定义名 / 翻译名口径同插件行），
    //   但**文件名不能丢** —— 放进 `title`，悬停仍能看到真实文件是哪个。
    const cfgLabel = e.display_name || e.stem || e.config_basename || "";
    return `<span class="lib-cfg-label">配置</span>
      <span class="lib-cfgname" title="${esc2(e.config_basename || "")}">${esc2(cfgLabel)}</span> ${mark}
      <span class="lib-link" onclick="Library.restoreConfigByIndex(${(this.entries || []).indexOf(e)})">从库恢复</span>`;
  },

  /** 这一行是不是勾上了。

   *  **必须兼容 `installed` 的两种形态**（实测踩过：文件真落盘了、界面却
   *  显示未勾选）：`sync_scope()` 写的是 `{enabled: 文件名}` /
   *  `{disabled: 文件名}`（一个 scope 下可能有多个文件形态），而
   *  `set_installed()` 写的是 `{state: "enabled"|"disabled"}`。
   *  只认后一种的话，「点一下没反应」会稳定复现。
   */
/** 这一行是不是勾上了（= 已装入使用目录）。
     *
     *  **只读后端的 `installed_state`**，前端不再自己解析 `installed`。
     *  原因（A13，2026-10-07）：`installed` 字段实际有两种形态 ——
     *  `sync_scope()` 写 `{enabled: 文件名}` / `{disabled: 文件名}`，
     *  而 `set_installed()` 写 `{state: "enabled"}`。
     *  前端自己猜就会出两种错：
     *  ① 只认后一种 → 文件真落盘了，界面却显示未勾选；
     *  ② 只看「文件在不在」→ 把**停用态**（D2RLoader 停用 = 去掉 `.dll`
     *     后缀，顶层那个无后缀文件）误当成已启用。
     *  后端已统一判定（`api._lib_installed_state`），前端只读它。
     */
    isChecked(e) {
      if (e.installed_state) return e.installed_state === "enabled";
      // 兜底：后端没给这个字段时退回旧读法，但**要判停用态**
      const inst = e.installed || {};
      if (inst.state) return inst.state === "enabled";
      if (inst.enabled) return !inst.disabled;
      return false;
  },

  // ---------- 局部刷新（保持滚动位置）----------

  async reload(keepScroll = true) {
    const box = document.getElementById("lib-list");
    if (!box) return this.load();
    const scroller = document.querySelector("#page-library .scroll-area");
    const top = (keepScroll && scroller) ? scroller.scrollTop : 0;
    let data;
    try {
      data = await API.getLibrary(scopeQuery());
    } catch (e) {
      toast("刷新插件库失败：" + errText(e), "error");
      return;
    }
    this.data = data;
    this.entries = data.entries || [];
    // 工具栏里的计数会变，一并更新；**只换筛选条与统计两块**，
    // 不重建 .scroll-area（否则滚动位置归零）。
    const bar = document.querySelector("#page-library .lib-filterbar");
    if (bar) {
      const fresh = document.createElement("div");
      fresh.innerHTML = this.shell();
      const newBar = fresh.querySelector(".lib-filterbar");
      if (newBar) bar.innerHTML = newBar.innerHTML;
      this.bindFilterOnly();
    }
    const notice = document.getElementById("lib-notices");
    if (notice) notice.innerHTML = this.renderNotices();
    this.render();
    if (keepScroll) {
      requestAnimationFrame(() => {
        const el = document.querySelector("#page-library .scroll-area");
        if (el) el.scrollTop = top;
      });
    }
    this.loadConfigStates();
  },

  /** 批量取「配置有没有被改过」。逐个请求但**并发**，避免 33 个插件串行等。 */
  async loadConfigStates() {
    const targets = (this.entries || []).filter(e =>
      e.factory_config_exists && e.config_basename);
    this.cfgState = {};
    this.render();
    await Promise.all(targets.map(async (e) => {
      try {
        const r = await API.libConfigState(e.lib_name, e.config_basename, scopeQuery());
        this.cfgState[e.lib_name] = r;
      } catch (err) {
        this.cfgState[e.lib_name] = {changed: null, reason: errText(err)};
      }
    }));
    this.render();
  },

  // ---------- A4：库健康检查（2026-10-09）----------

  /**
   * 弹出体检结果：列出僵尸条目 / 重复包 / 旧结构残留 / 空文件夹 / 孤儿文件夹。
   *
   * ⚠ 问题项里带**磁盘路径**（含反斜杠），所以一律**索引寻址**：勾选框只存
   * 下标，路径只用来显示。把路径塞进 onclick 属性会被 JS 吃掉 `\U` `\b`
   * 这类转义，整块点不动（项目血泪线①）。
   *
   * ⚠ 注释一律写在函数上方的 `/** *\/` 里，**不写进模板字符串内部** ——
   * 模板字符串里的 `//` 只是普通字符，会整段被当成正文渲染到页面上。
   */
  async showHealth() {
    let res;
    try {
      res = await API.libHealth();
    } catch (e) {
      toast("体检失败：" + errText(e), "error");
      return;
    }
    this._health = res.issues || [];
    const notes = res.notes || [];
    const total = this._health.length;
    const cleanable = this._health.filter((i) => i.cleanable).length;

    const rows = this._health.map((it, idx) => {
      const label = HEALTH_LABELS[it.type] || it.type;
      const box = it.cleanable
        ? `<input type="checkbox" class="health-cb" data-idx="${idx}" checked>`
        : `<span class="health-locked" title="这类只报告、不清理">—</span>`;
      return `
        <div class="health-row">
          ${box}
          <span class="health-type">${esc2(label)}</span>
          <span class="health-name">${esc2(it.name || "-")}</span>
          <div class="health-reason">${esc2(it.reason || "")}</div>
          <div class="health-path">${esc2(it.path || "")}</div>
        </div>`;
    }).join("");

    const noteHtml = notes.length
      ? notes.map((n) => `<div class="health-note">${esc2(n)}</div>`).join("")
      : "";

    showModal(`
      <div class="modal-title">库体检</div>
      <div class="modal-body">
        <div class="modal-hint">
          共 ${total} 项，其中 <b>${cleanable}</b> 项可清理。
          清理 = <b>移到备份目录</b>，不是删除，随时能搬回来。
        </div>
        ${total ? rows : `<div class="health-empty">没发现问题。</div>`}
        ${noteHtml}
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">关闭</button>
        <button class="btn" onclick="Library.toggleHealthAll(false)">全不选</button>
        <button class="btn" onclick="Library.toggleHealthAll(true)">全选可清理</button>
        <button class="btn primary" onclick="Library.cleanHealth()">清理选中</button>
      </div>
    `);
  },

  toggleHealthAll(on) {
    document.querySelectorAll(".health-cb").forEach((b) => { b.checked = !!on; });
  },

  async cleanHealth() {
    const picks = [];
    document.querySelectorAll(".health-cb").forEach((b) => {
      if (!b.checked) return;
      const it = (this._health || [])[parseInt(b.getAttribute("data-idx"), 10)];
      if (it) picks.push({type: it.type, key: it.key});
    });
    if (!picks.length) {
      toast("没有勾选任何项", "error");
      return;
    }
    closeModal();
    try {
      const r = await API.libHealthClean(picks);
      const n = (r.done || []).length;
      const bad = (r.failed || []).length;
      if (bad) {
        toast(`清理完成 ${n} 项，${bad} 项没成功`, "error");
      } else {
        toast(`已清理 ${n} 项（移到备份，不是删除）`, "ok");
      }
      await this.load();
    } catch (e) {
      toast("清理失败：" + errText(e), "error");
    }
  },

  // ---------- 交互 ----------

  /**
   * 未归类区块（2026-10-11，需求 4）。
   *
   * 导入时认不出来的文件（CMakeLists.txt / .cpp / .rc …）以前只在导入弹窗里
   * 闪一下就没了。这里单列一块：按**来源包 → 类型**分组，每条可以
   * 「分配给某个插件」或「忽略」。
   *
   * 注意：拉取**失败**只提示、不挡住整页 —— 库本体才是主功能。
   */
  async loadUnclassified() {
    const host = document.getElementById("unclassified-box");
    if (!host) return;
    try {
      const r = await API.getUnclassified();
      this.unclassified = r.groups || [];
    } catch (e) {
      host.innerHTML = `<div class="unc-err">未归类记录读取失败：${
        esc2(errText(e))}</div>`;
      return;
    }
    this.renderUnclassified();
  },

  renderUnclassified() {
    const host = document.getElementById("unclassified-box");
    if (!host) return;
    const gs = this.unclassified || [];
    if (!gs.length) { host.innerHTML = ""; host.hidden = true; return; }
    host.hidden = false;
    // 分配目标 = 库里所有条目（同名不同包按 pkg_dir 区分）
    const lib = this.entries || [];
    const seen = new Set();
    const opts = lib.filter(e => {
      const k = e.lib_name + "|" + (e.pkg_dir || "");
      if (seen.has(k)) return false;
      seen.add(k);
      return true;
    });
    // ★ 血泪线①：来源路径与文件名**一律不进内联属性**，只存数组、
    //   事件传 int 下标。文件名里出现 ' 或 \ 就会截断 onclick 属性。
    const flat = [];
    const itemHtml = (g, grp, it) => {
      const i = flat.length;
      flat.push({source: g.source, name: it.name});
      return `
        <span class="unc-item">
          <span class="unc-name" title="${esc2(it.name)}">${esc2(it.name)}</span>
          <select class="input-str unc-sel"
            onchange="Library.assignUnclassified(${i}, this)">
            <option value="">分配给…</option>
            ${opts.map(o => `<option value="${esc2(o.lib_name)}">${
              esc2(o.lib_name)}${o.pkg_dir
                ? "（" + esc2(o.pkg_dir) + "）" : ""}</option>`).join("")}
          </select>
          <button class="tag-btn" title="不再提示这一条"
            onclick="Library.ignoreUnclassified(${i})">${icon("close")}</button>
        </span>`;
    };
    this._uncFlat = flat;
    host.innerHTML = `
      <div class="unc-card">
        <div class="unc-head">
          <span class="unc-title">未归类</span>
          <span class="unc-sub">这些文件没能自动识别归属。确认属于哪个插件后
            可分配过去（复制一份到该插件的包目录）。</span>
          <div class="spacer"></div>
          <button class="btn sm" onclick="Library.clearUnclassified()"
                  title="清掉全部未归类记录">全部忽略</button>
        </div>
        ${gs.map(g => `
          <div class="unc-src">
            <span class="unc-src-name" title="${esc2(g.source)}">${
              esc2(g.source)}</span>
            <span class="chip">${g.total} 个</span>
          </div>
          ${g.groups.map(grp => `
            <div class="unc-kind">
              <span class="unc-kind-label">${esc2(grp.kind_label)}</span>
              ${grp.items.map(it => itemHtml(g, grp, it)).join("")}
            </div>`).join("")}
        `).join("")}
      </div>`;
  },

  /** 按下标取回 {source, name}（下标失效时返回 null，绝不抛）。 */
  _uncAt(i) {
    return (this._uncFlat || [])[i] || null;
  },

  /** 分配：下拉选了哪个就调接口；失败要如实说，别静默重绘。 */
  async assignUnclassified(i, selEl) {
    const it = this._uncAt(i);
    if (!it) return;
    const libName = selEl.value;
    if (!libName) return;
    selEl.disabled = true;
    try {
      await API.assignUnclassified(it.source, it.name, libName);
      toast(`已把 ${it.name} 分配给 ${libName}`, "ok");
      await this.loadUnclassified();
    } catch (e) {
      toast("分配失败：" + errText(e), "error");
      selEl.value = "";// 选回去，别留一个没生效的假象
      selEl.disabled = false;
    }
  },

  /** 忽略单条 = 从记录里删掉（文件本身不动）。 */
  async ignoreUnclassified(i) {
    const it = this._uncAt(i);
    if (!it) return;
    try {
      await API.clearUnclassified(it.source);
      toast(`已忽略 ${it.name}`, "ok");
      await this.loadUnclassified();
    } catch (e) {
      toast("操作失败：" + errText(e), "error");
    }
  },

  async clearUnclassified() {
    if (!await confirmDialog("清空未归类记录",
        "将清掉**全部**未归类记录（文件本身不会删除，只是这份清单没了）。确定？"))
      return;
    try {
      const r = await API.clearUnclassified(null);
      toast(`已清掉 ${r.cleared || 0} 条记录`, "ok");
      await this.loadUnclassified();
    } catch (e) {
      toast("清空失败：" + errText(e), "error");
    }
  },

  bindEvents() {
    // ★ 2026-10-10 P1：加防抖（库里上千条时每键重建会卡）
    document.getElementById("lib-search")?.addEventListener("input",
      debounceInput(() => this.render()));
    document.getElementById("lib-btn-refresh")?.addEventListener("click", () => this.load());
    document.getElementById("lib-btn-import")?.addEventListener("click", () => this.importFlow());
    document.getElementById("lib-btn-open-dir")?.addEventListener("click", () => this.openLibFolder());
    document.getElementById("lib-btn-rules")?.addEventListener("click", () => this.showRules());
    document.getElementById("lib-btn-health")?.addEventListener("click", () => this.showHealth());
    document.getElementById("lib-btn-translate")?.addEventListener("click", () => this.loadSummaries());
    document.getElementById("lib-btn-check-all")?.addEventListener("click", () => this.bulk(true));
    document.getElementById("lib-btn-uncheck-all")?.addEventListener("click", () => this.bulk(false));
    this.bindFilterOnly();
  },

  /**
   * 按**下标**选标签，不按标签名传值。
   *
   * ⚠ 必须索引寻址（2026-10-07）：标签现在**由用户自定义**，名字里完全可能
   * 含单引号、反斜杠、`</span>` 这类字符。老写法
   * `onclick="...('${esc2(t)}')"` 会把它们塞进 HTML 属性里 ——
   * `esc2` 不转义 `\`，JS 会吃掉 `\U`/`\b`/`\1`；含 `'` 的标签更是直接把
   * 属性截断、onclick 语法错误（整块筛选条点不动）。
   * 修法是**把数据留在数组里、事件只传 int 下标**，不是去补转义。
   */
  setTagFilterByIndex(i) {
    const t = (this.getTags() || [])[i];
    if (t === undefined) return;
    this.filterTag = (this.filterTag === t) ? "" : t;
    this.refreshChips();
    this.render();
  },

  /** F3：已加载 / 未加载。传 "" 清掉。 */
  setLoadedFilter(v) {
    // 与三态一样是**单选**（再点一次取消），不是多选 —— 三个维度各自独立。
    this.filterLoaded = (this.filterLoaded === v) ? "" : v;
    this.refreshChips();
    this.render();
  },

  /** 「全部」= 同时清掉标签与加载状态两个维度。 */
  clearFilters() {
    this.filterTag = "";
    this.filterLoaded = "";
    this.refreshChips();
    this.render();
  },

  setStateFilter(s) {
    this.filterState = s;
    this.refreshChips();
    this.render();
  },

  /** 只换筛选条的内层 HTML，**不重建整页**（否则输入框失焦、滚动归零）。 */
  refreshChips() {
    const bar = document.querySelector("#page-library .lib-filterbar");
    if (!bar) return;
    const fresh = document.createElement("div");
    fresh.innerHTML = this.shell();
    const newBar = fresh.querySelector(".lib-filterbar");
    if (!newBar) return;
    bar.innerHTML = newBar.innerHTML;
    this.bindFilterOnly();
  },

  bindFilterOnly() {
    document.getElementById("lib-group-author")?.addEventListener("change", (ev) => {
      this.groupMode = ev.target.checked ? "author" : "none";
      this.render();
    });
  },

  toggleGroup(authorIdx) {
    const a = (this._authors || [])[authorIdx];
    if (!a) return;
    this.collapsed[a] = !this.collapsed[a];
    this.render();
  },

  /** H1：按下标切换勾选。value 传 **str**（血泪线②）。 */
  async toggleByIndex(i) {
    const e = (this.entries || [])[i];
    if (!e) { toast("插件不存在（列表可能已刷新）", "error"); return; }
    if (!e.lib_exists) { toast("库本体文件缺失，无法勾选：" + e.lib_name, "error"); return; }
    const want = !this.isChecked(e);
    try {
      const r = await API.libInstall(e.lib_name, want ? "1" : "0", scopeQuery());
      await this.reload();
      const extra = (r.actions || []).filter(a => /恢复出厂配置/.test(a.action || ""));
      if (want && extra.length) toast(extra[0].action + "：" + extra[0].file, "ok");
    } catch (err) {
      const msg = errText(err);
      toast(msg.indexOf("正在运行") >= 0 ? msg : "操作失败：" + msg, "error");
      await this.reload();
    }
  },

  async bulk(enable) {
    // ⚠ 文案必须与按钮**逐字一致**（2026-10-07 统一三页工具条）：
    // 原来按钮写「全部勾上」、插件管理页同功能写「全部启用」——
    // 同一个动作两个名字，用户要对照着猜。统一用「全部启用 / 全部关闭」。
    const verb = enable ? "全部启用" : "全部关闭";
    const tail = enable
      ? "会把库里每个插件都复制到使用目录顶层（库本体不动）。"
      : "会把使用目录顶层的副本都移到 plugins\\disabled\\（库本体不动，随时能勾回来）。";
    if (!await confirmDialog(verb, `将对库里的全部插件执行「${verb}」。${tail}确定？`)) return;
    try {
      const r = await API.libBulk(enable, scopeQuery());
      await this.reload();
      if ((r.failed || []).length) {
        // **不吞错**：哪几个没成功、为什么，必须让用户看见
        toast(`${verb}：成功 ${r.done_count} 个，失败 ${r.failed.length} 个 —— ` +
              r.failed.map(f => `${f.lib_name}（${f.error}）`).join("；"), "error");
      } else {
        toast(`${verb}完成：${r.done_count} 个`, "ok");
      }
    } catch (e) { toast(verb + "失败：" + errText(e), "error"); }
  },

  // ---------- 标签 / 版本 / 状态 ----------

  /**
   * H1（2026-10-08）：在**插件库页**也能改插件显示名。
   *
   * 关键：**不新开存储**。沿用插件管理页那份「按 stem 存的名字覆盖表」
   * （`/api/plugins/name-override`）—— 两页共用同一份 overrides，
   * 才能保证同一个插件在两页显示同一个名字（后端 `library_list` 与
   * `/api/plugins` 都读 `name_overrides.json`，口径一致）。
   */
  editNameByIndex(i) {
    const e = (this.entries || [])[i];
    if (!e) return;
    const stem = e.stem || e.lib_name || "";
    this._nameIndex = i;
    const cur = (e.name_source === "override") ? (e.display_name || "") : "";
    showModal(`
      <div class="modal-title">重命名插件</div>
      <div class="modal-body">
        <div class="modal-field">
          <label>显示名称</label>
          <input type="text" id="lib-name-input" value="${esc2(cur)}"
                 placeholder="${esc2(e.display_name || stem)}">
          <div class="modal-hint">
            覆盖表按插件文件名（<code>${esc2(stem)}</code>）记忆，
            与<b>插件管理页</b>是同一份；清空并保存可恢复自动名称。
          </div>
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn primary" onclick="Library.saveName()">保存</button>
      </div>
    `);
    setTimeout(() => document.getElementById("lib-name-input")?.focus(), 50);
  },

  async saveName() {
    const i = this._nameIndex;
    const e = (this.entries || [])[i];
    const el = document.getElementById("lib-name-input");
    const text = el ? el.value.trim() : "";
    closeModal();
    if (!e) return;
    const stem = e.stem || e.lib_name || "";
    try {
      await API.setPluginName(stem, text);
      await this.reload();      // 保住滚动位置重画（display_name 会跟着变）
      toast(text ? "已重命名" : "已恢复自动名称", "ok");
    } catch (err) { toast("重命名失败：" + errText(err), "error"); }
  },

  editMetaByIndex(i) {
    const e = (this.entries || [])[i];
    if (!e) return;
    const tags = (e.tags || []).join(", ");
    this._metaIndex = i;
    const st = e.manual_state || "";
    showModal(`
      <div class="modal-title">编辑：${esc2(e.stem || e.lib_name)}</div>
      <div class="modal-body">
        <div class="modal-field">
          <label>标签（逗号分隔）</label>
          <input type="text" id="lib-tags" value="${esc2(tags)}"
                 placeholder="技能触发, 物品/仓库">
          <div class="modal-hint">
            预置标签：${esc2(this.getTags().join("、"))}。<br>
            当前实测判定为「${esc2(e.state_label)}」${e.state_source === "observed" ? "（读自日志）" : "（你手填的）"}。
          </div>
        </div>
        <div class="modal-field">
          <label>手动指定能不能用</label>
          <select id="lib-manual-state" style="width:100%">
            <option value=""${st === "" ? " selected" : ""}>不指定（用日志读出来的）</option>
            <option value="works"${st === "works" ? " selected" : ""}>能用</option>
            <option value="broken"${st === "broken" ? " selected" : ""}>不能用</option>
            <option value="unknown"${st === "unknown" ? " selected" : ""}>还不知道</option>
          </select>
          <div class="modal-hint">手动填的<b>优先于</b>日志读出来的；选「不指定」即清空手填值。</div>
        </div>
        <div class="modal-field">
          <label>作者</label>
          <div class="field-row">
            <input type="text" id="lib-author" placeholder="留空 = 用自动识别的作者"
                   value="${esc2(e.author || "")}">
          </div>
          <div class="modal-hint">
            自动识别认不出来时会归到「<b>未知作者</b>」（按作者分组时看得最清楚）。
            这里手填后<b>立即生效</b>，优先于自动识别；清空即改回自动识别。
          </div>
        </div>
        <div class="modal-field">
          <label>三个版本维度（留空 = 用日志读出来的）</label>
          <div class="field-row">
            <input type="text" id="lib-game-build" placeholder="游戏版本 / build"
                   value="${esc2(e.manual_game_build || "")}">
          </div>
          <div class="field-row" style="margin-top:6px">
            <input type="text" id="lib-loader-version" placeholder="loader 版本"
                   value="${esc2(e.manual_loader_version || "")}">
          </div>
          <div class="field-row" style="margin-top:6px">
            <input type="text" id="lib-mod-scope" placeholder="适配的模组"
                   value="${esc2(e.manual_mod_scope || "")}">
          </div>
          <div class="modal-hint">
            插件<b>从不声明</b>自己适配哪个版本，这三项只能靠实测或手填。<br>
            当前显示：游戏 ${esc2(e.game_build || "—")}（${esc2(this.srcLabel(e.game_build_source))}）·
            loader ${esc2(e.loader_version || "—")}（${esc2(this.srcLabel(e.loader_version_source))}）<br>
            编辑框里是<b>你手填的原值</b>，清空即改回「跟随日志」。
          </div>
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn primary" onclick="Library.saveMeta()">保存</button>
      </div>
    `, false, true);
  },

  /**
   * F2：标签管理弹窗 —— 增 / 删 / 排序。
   *
   * ⚠ 每一行用**索引寻址**（`data-i` + 事件委托），不把标签名写进属性 ——
   * 用户输入的名字可能含引号/反斜杠（见 `setTagFilterByIndex` 的说明）。
   * 输入框里的当前值用 `input.value` 在保存时统一读，不依赖 DOM 属性。
   */
  manageTags() {
    const tags = this.getTags() || [];
    this._tagDraft = tags.slice();
    this._renderTagModal();
  },

  _tagModalBody() {
    const draft = this._tagDraft || [];
    return `
      <div class="modal-title">管理标签</div>
      <div class="modal-body">
        <div class="modal-field">
          <label>标签列表（可直接编辑）</label>
          <div id="tag-rows">
            ${draft.map((t, i) => `
              <div class="field-row" style="margin-bottom:6px">
                <input type="text" class="tag-row-input" data-i="${i}"
                       value="${esc2(t)}">
                <button class="btn danger" onclick="Library.removeTagDraft(${i})"
                        title="删掉这个标签">删除</button>
              </div>`).join("") || `<div class="modal-hint">还没有标签。</div>`}
          </div>
          <div class="field-row" style="margin-top:6px">
            <input type="text" id="tag-new" placeholder="新标签名（回车也可添加）">
            <button class="btn" onclick="Library.addTagDraft()">添加</button>
          </div>
        </div>
        <div class="modal-hint">
          这些标签只用于库里<b>筛选</b>：点某个标签就只看带它的插件。<br>
          删掉一个标签<b>不会</b>动插件上已填的标签（只是筛选栏里不再列它）。<br>
          顺序就是筛选栏里的显示顺序。
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn" onclick="Library.restoreDefaultTags()">恢复默认标签</button>
        <button class="btn primary" onclick="Library.saveTags()">保存</button>
      </div>
    `;
  },

  /** 只重画弹窗内容（不关窗、不丢用户正在输入的行）。 */
  _renderTagModal() {
    const box = document.getElementById("modal-box");
    if (!box) return;
    box.innerHTML = this._tagModalBody();
    const nt = document.getElementById("tag-new");
    if (nt) {
      nt.addEventListener("keydown", (e) => {
        if (e.key === "Enter") { e.preventDefault(); Library.addTagDraft(); }
      });
    }
    const inputs = box.querySelectorAll(".tag-row-input");
    inputs.forEach(inp => {
      // 编辑中的值实时回写到 draft，否则「删除第 2 行」会把第 1 行的改动丢掉
      inp.addEventListener("input", () => {
        const i = parseInt(inp.getAttribute("data-i"), 10);
        if (!isNaN(i) && Library._tagDraft) Library._tagDraft[i] = inp.value;
      });
    });
  },

  /** 把界面上所有输入框的当前值收回到 draft（增删前必须做，防止丢改动）。 */
  _syncTagDraft() {
    const box = document.getElementById("modal-box");
    if (!box || !this._tagDraft) return;
    box.querySelectorAll(".tag-row-input").forEach(inp => {
      const i = parseInt(inp.getAttribute("data-i"), 10);
      if (!isNaN(i)) this._tagDraft[i] = inp.value;
    });
  },

  addTagDraft() {
    this._syncTagDraft();
    const inp = document.getElementById("tag-new");
    const v = (inp?.value || "").trim();
    if (!v) { toast("请先填标签名", "error"); return; }
    if ((this._tagDraft || []).indexOf(v) >= 0) {
      toast(`已经有「${v}」这个标签了`, "error"); return;
    }
    this._tagDraft = (this._tagDraft || []).concat([v]);
    this._renderTagModal();
    const nt = document.getElementById("tag-new");
    if (nt) nt.focus();
  },

  removeTagDraft(i) {
    this._syncTagDraft();
    this._tagDraft = (this._tagDraft || []).filter((_, k) => k !== i);
    this._renderTagModal();
  },

  restoreDefaultTags() {
    this._tagDraft = (this.data?.default_tags || []).slice();
    this._renderTagModal();
  },

  async saveTags() {
    this._syncTagDraft();
    const tags = (this._tagDraft || []).map(t => (t || "").trim()).filter(Boolean);
    closeModal();
    try {
      const r = await API.libSetTags(tags);
      await this.reload();
      toast(`已保存 ${r.tags.length} 个标签`, "ok");
    } catch (e) { toast("保存标签失败：" + errText(e), "error"); }
  },

  async saveMeta() {
    const i = this._metaIndex;
    const e = (this.entries || [])[i];
    if (!e) { closeModal(); return; }
    // 三个维度**无条件**提交（含空串 = 清空手填值，改回「跟随日志」）。
    // 不能只在「当前是手填」时才传 game_build —— 那样用户就永远无法
    // 把曾经手填过的游戏版本改回跟随日志。
    const body = {
      lib_name: e.lib_name,
      tags: document.getElementById("lib-tags").value,
      manual_state: document.getElementById("lib-manual-state").value,
      game_build: document.getElementById("lib-game-build").value.trim(),
      loader_version: document.getElementById("lib-loader-version").value.trim(),
      mod_scope: document.getElementById("lib-mod-scope").value.trim(),
      // F4：作者同样**无条件**提交（空串 = 清空手填、改回自动识别）
      author: (document.getElementById("lib-author") || {}).value?.trim() || "",
    };
    closeModal();
    try {
      await API.libMeta(body);
      await this.reload();
      toast("已保存", "ok");
    } catch (err) { toast("保存失败：" + errText(err), "error"); }
  },

  srcLabel(src) {
    return src === "manual" ? "你手填的" : src === "observed" ? "读自日志" : "无";
  },

  // ---------- 出厂配置 ----------

  async storeConfigByIndex(i) {
    const e = (this.entries || [])[i];
    if (!e) return;
    try {
      const r = await API.libStoreConfig(e.lib_name, scopeQuery());
      await this.reload();
      toast(`已把「${r.source}」存为出厂原始版`, "ok");
    } catch (err) { toast("存入失败：" + errText(err), "error"); }
  },

  async restoreConfigByIndex(i) {
    const e = (this.entries || [])[i];
    if (!e) return;
    if (!await confirmDialog("从库恢复出厂配置",
        `将用库里的出厂原始版覆盖使用目录中的「${esc2(e.config_basename || "")}」。` +
        `你在使用目录里改过的<b>内容会丢失</b>（使用目录那份会先备份）。确定？`)) return;
    try {
      const r = await API.libRestoreConfig(e.lib_name, scopeQuery());
      await this.reload();
      toast(`已恢复 ${r.restored}`, "ok");
    } catch (err) { toast("恢复失败：" + errText(err), "error"); }
  },

  /** A1：「打开文件」入口 —— 选一个插件包（文件夹或 zip）进库。
   *
   *  为什么不复用 `importFlow`：那个是**多选文件**（dll/mpq/zip 逐个勾），
   *  而真实的包是整个文件夹（dll + mpq 目录 + README + 配置），
   *  逐个勾既费劲又容易漏。这里走能选文件夹的对话框。
   */
  /**
   * 选一个**文件夹或 zip 包**（`openPackage` 原来的能力，2026-10-07 并入此处）。
   *
   * 之前它是独立的「打开文件」按钮，用户反馈与「导入进库」功能重复。
   * 合并方式：导入弹窗里给一个「选文件夹 / zip 整包」的第二入口 ——
   * **入口收成一个，能力一个都不丢**（逐个选文件仍然支持，适合手上只有几个 dll）。
   */
  async pickPackage() {
    const r = await Bridge.call("pick_plugin_package");
    if (!r || !r.path) {
      toast(Bridge.ready ? "已取消" : "浏览器模式下无法选文件夹", Bridge.ready ? "" : "error");
      return;
    }
    this._pendingImport = [r.path];
    this.showImportModal([r.path], {
      folder: r.path,
      kind: r.kind,
    });
  },

  /** B6/A9：库条目上那行中文摘要。没点过「翻译摘要」时不占地方。 */
  summaryHtml(e) {
    const s = (this.summaries || {})[e.stem];
    if (!s) return "";
    return `<div class="lib-summary" title="${esc2(s)}">${esc2(s)}</div>`;
  },

  /** A9：给库条目生成中文摘要。走现成的翻译缓存，失败静默不打断列表。 */
  async loadSummaries() {
    const btn = document.getElementById("lib-btn-translate");
    if (btn) btn.disabled = true;
    try {
      const r = await API.libSummaries(scopeQuery());
      this.summaries = r.summaries || {};
      const n = Object.values(this.summaries).filter(Boolean).length;
      toast(n ? `已生成 ${n} 条摘要` : "没取到摘要（翻译引擎未配置或不可达）",
            n ? "ok" : "error");
      this.render();
    } catch (e) {
      toast("翻译失败：" + errText(e), "error");
    } finally {
      if (btn) btn.disabled = false;
    }
  },

  /** B5：打开库自己的目录（在资源管理器里）。
   *  与「打开文件」用途不同：那是**选包导入**，这是**看原件在哪**。 */
  async openLibFolder() {
    try {
      const r = await API.libOpenFolder();
      toast("已打开：" + (r.path || ""), "ok");
    } catch (e) {
      toast("打开目录失败：" + errText(e), "error");
    }
  },

  /** B6：导入规则模块的卡片 UI。
   *
   *  **只读** —— 界面里不能改规则。要支持新的导入方式，做法是让 AI 读
   *  技能生成一个新模块丢进 `configview/rules/`，**不改代码**。
   *  每条规则都显示它的 README 原文出处 —— 这是「AI 读错README」的护栏：
   *  出处不对人一眼能看出来，而不是闷声把文件搬错地方。 */
  async showRules() {
    let d;
    try {
      d = await API.libRules();
    } catch (e) {
      toast("读规则失败：" + errText(e), "error");
      return;
    }
    const targetNames = d.target_names || {};
    const modCard = (m) => `
      <div class="lib-rule-card">
        <div class="lib-rule-head">
          <span class="lib-rule-name">${esc2(m.module)}</span>
          <span class="lib-rule-prio" title="加载顺序：数字小的先加载">优先级 ${esc2(m.priority)}</span>
          <span class="lib-rule-file" title="模块文件">${esc2(m.file || "")}</span>
        </div>
        <div class="lib-rule-desc">${esc2(m.description || "")}</div>
        ${m.merged_from && m.merged_from.length
          ? `<div class="lib-rule-note">同名旧版被覆盖：${esc2(m.merged_from.join("、"))}</div>` : ""}
        <div class="lib-rule-list">
          ${(m.rules || []).map(r => `
            <div class="lib-rule-item">
              <span class="lib-rule-kind ${esc2(r.kind)}">${esc2(r.role || r.kind)}</span>
              <span class="lib-rule-target" title="${esc2(targetNames[r.target] || "")}">
                → ${esc2(r.target)}</span>
              <span class="lib-rule-match">${esc2(JSON.stringify(r.match || {}))}</span>
              ${r.shape ? `<span class="lib-rule-shape">${esc2([].concat(r.shape).join("/"))}</span>` : ""}
              <div class="lib-rule-evidence" title="${esc2(r.evidence || "")}">
                <b>出处</b>${esc2(r.evidence || "")}</div>
              ${r.note ? `<div class="lib-rule-note">${esc2(r.note)}</div>` : ""}
            </div>`).join("")}
        </div>
      </div>`;

    const skipped = (d.skipped || []).length
      ? `<div class="lib-rule-card bad">
           <div class="lib-rule-head"><span class="lib-rule-name">被跳过 ${d.skipped.length} 个</span></div>
           ${d.skipped.map(s => `<div class="lib-rule-evidence">${esc2(s.file)}：${esc2(s.error)}</div>`).join("")}
         </div>` : "";

    showModal(`
      <div class="modal-title">导入规则（${(d.modules || []).length} 个模块）</div>
      <div class="modal-body">
        <div class="lib-rule-note" style="margin-bottom:10px">
          规则决定「这个包里的文件该放到哪」。**这里是只读的** ——
          要支持新的导入方式，把包交给 AI 读技能生成新模块丢进
          <code>configview/rules/</code>，不用改代码。
          每条规则都标了它的 README 原文出处，出处不对一眼能看出来。
        </div>
        ${(d.modules || []).map(modCard).join("") || '<div class="empty-state"><div class="title">还没有规则模块</div></div>'}
        ${skipped}
        <div class="lib-rule-note" style="margin-top:10px">规则目录：<code>${esc2(d.dir || "")}</code></div>
      </div>
      <div class="modal-footer">
        <button class="btn primary" onclick="closeModal()">关闭</button>
      </div>
    `, true, true);
  },

  // ---------- 导入 / 移除 ----------

  async importFlow() {
    const paths = await Bridge.call("pick_plugin_files");
    if (!paths || !paths.length) {
      toast(Bridge.ready ? "已取消" : "浏览器模式下无法选文件", Bridge.ready ? "" : "error");
      return;
    }
    this._pendingImport = paths;
    this.showImportModal(paths, {});
  },

  /**
   * 导入确认弹窗。`opts.folder` 有值时说明是「整包导入」，提示文案不同。
   *
   * 2026-10-07：原来的「打开文件」按钮删掉后，它独有的**选文件夹/zip 整包**
   * 能力并进了这里 —— 弹窗里给第二个入口，入口收成一个、能力不丢。
   */
  showImportModal(paths, opts) {
    const isPkg = !!(opts && opts.folder);
    showModal(`
      <div class="modal-title">导入进库</div>
      <div class="modal-body">
        <div class="modal-field">
          <label>标签（逗号分隔，可留空）</label>
          <input type="text" id="lib-import-tags" placeholder="技能触发, 界面/显示">
        </div>
        <div class="modal-hint">
          ${isPkg
            ? `选中了 <b>${esc2(String(opts.folder).split(/[\\\\/]/).pop())}</b>（${opts.kind === "folder" ? "文件夹" : "zip 包"}）。
               包里的 <b>mpq（文件或文件夹）、README、配置文件</b>会跟着一起入库。`
            : `选中了 ${paths.length} 个文件。`}
          导入后<b>只进库、不进使用目录</b> —— 勾上才会生效。
          同名文件会自动加「 (2)」后缀并存，不覆盖。
        </div>
        ${isPkg ? "" : `<div class="modal-hint">
          手上如果是<b>整个插件包（文件夹 / zip）</b>，
          <a href="javascript:Library.pickPackage()">点这里改选整包</a>（包里附属文件会一起入库）。
        </div>`}
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn primary" onclick="Library.doImport()">导入</button>
      </div>
    `, false, true);
  },

  async doImport() {
    const paths = this._pendingImport || [];
    const tags = document.getElementById("lib-import-tags")?.value || "";
    closeModal();
    this._pendingImport = null;
    if (!paths.length) return;
    try {
      const r = await API.libImport(paths, tags);
      await this.reload();
      if ((r.failed || []).length) {
        toast(`导入：成功 ${(r.added || []).length} 个，失败 ${r.failed.length} 个 —— ` +
              r.failed.map(f => `${f.path}（${f.error}）`).join("；"), "error");
      } else {
        toast(`已导入 ${(r.added || []).length} 个到库里（未启用，勾上才生效）`, "ok");
      }
    } catch (e) { toast("导入失败：" + errText(e), "error"); }
  },

  async removeByIndex(i) {
    const e = (this.entries || [])[i];
    if (!e) return;
    if (!await confirmDialog("从库里移除插件",
        `将从库里移除「${esc2(e.stem || e.lib_name)}」。` +
        `<br><br>这是<b>唯一不可逆</b>的操作：使用目录里那份不受影响，但库里就没有原件了。` +
        `<br>文件会先复制到 backups\\library-removed\\ 再删。确定？`)) return;
    try {
      const r = await API.libRemove(e.lib_name);
      await this.reload();
      toast(`已移除 ${r.removed}（备份：${r.backup || "无"}）`, "ok");
    } catch (err) { toast("移除失败：" + errText(err), "error"); }
  },
};

window.Library = Library;
