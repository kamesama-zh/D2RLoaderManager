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
  // ★ 2026-10-15（Hub 融合 P4a）：统一列表的在线部分与「本地条目→hub 状态」索引。
  //   Hub 拉不到时保持 null —— 页面照常显示本地那部分，绝不让外网拖垮插件库。
  _hub: null,
  filterSource: "",  // "" | local | hub：来源筛选（混排列表要能只看本地/只看在线）
  // ★ 2026-10-15（P4c-2）：「可更新」筛选 —— 只看 Hub 上有新版的**本地**条目。
  //   与「仅在线」互斥（一个看本地、一个看在线，同时开只会得到空列表）。
  filterUpdate: false,
  _batchBusy: false,   // 「全部更新」进行中：按钮禁用 + 文案变「更新中…」
  // ★ 2026-10-15（P4c-3）：对齐 Hub 的筛选项 —— **排序 / 类型 / loader 版本**。
  //   排序与类型取值都对齐后端白名单（`library_view.SORTS` / `TYPES`）；
  //   类型的判定由后端给（`lib_type` 字段），前端不复制规则。
  filterSort: "newest",   // newest | updated | downloads | rating | name
  filterType: "",         // "" | plugin | patch
  filterLoader: "",       // "" | 具体 loader 版本
  // /api/hub/meta 的字典：筛选项（loader 版本）**从这里取，不硬编码**（C4 要求）。
  // 拉不到就退回「从库内/在线条目里归纳」，筛选照样可用。
  _meta: null,
  _metaTried: false,
  // ★ 2026-10-15（P4d，用户要求）：「显示中文」—— 把**来自 Hub 的英文文案**
  //   （名称 / 简介 / 详细说明 / 标签）显示为中文。按需翻译 + 缓存 + 失败静默；
  //   **作者名不进翻译**（沿用 H3 铁律），我们自己的中文文案也不动。
  showHubZh: false,
  hubTr: {},         // 原文 -> 译文（本会话内的展示缓存）
  _hubTrBusy: false,
  _zhInit: false,
  // ★ 2026-10-15（用户反馈问题 4）：详情页的**简介 / 详细说明**翻译开关。
  //   以前这一页没有任何翻译入口 —— 全局「显示中文」那个开关在**筛选条**上，
  //   用户在二级详情页里根本想不到它管这里，截图反馈就是「英文原文、没法翻」。
  //   现在详情页自带一个按钮：`undefined` = 跟随全局开关；true/false = 本页显式指定。
  _detailZh: undefined,

  // ---------- 主流程 ----------

  async load() {
    const page = document.getElementById("page-library");
    if (!page) return;
    // ★ 2026-10-16（用户反馈问题 1）：掐掉上一次在途的加载 + 拿本次令牌。
    //   切页时 `App.cancelLoad()` 会 abort 掉这个 signal —— 还没发出去的请求
    //   就不发了（这才是把「几十条排队」降到个位数的关键），发出去的也立刻放连接。
    const tok = App.beginLoad("library");
    // 重新进页面：先停掉上一轮挂着的自动重连，并让它从头开始退避
    this._clearHubRetry();
    this._hubRetryCount = 0;
    App.beginPage(page, "正在读取插件库…");     // 有内容就留着，别擦（见 App.beginPage）
    try {
      const data = await API.getLibrary(scopeQuery(), tok.signal);
      if (!App.loadAlive(tok)) return;      // 已切页 / 已被新一轮顶掉 → 丢弃
      this.data = data;
      this.entries = data.entries || [];
      this._hub = null;
      this.initHubZh();         // P4d：读一次「显示中文」的持久化开关
      this._loadHub(true, tok); // 拉在线部分（失败就静默降级，见 _loadHub）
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
      this.loadConfigStates(tok);
      this.loadUnclassified(tok);
    } catch (e) {
      if (!App.loadAlive(tok)) return;   // 被取消/已切页 → 不是错误，什么都不做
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
          <input type="text" id="lib-search" placeholder="搜索插件 / 作者 / 标签…">
        </div>
        <button class="btn primary" id="lib-btn-import" title="从本地文件 / 文件夹 / zip 选一个插件包收进库"
                >＋ 导入到库</button>
        <button class="btn" id="lib-btn-check-all">全部启用</button>
        <button class="btn" id="lib-btn-uncheck-all">全部关闭</button>
        <button class="btn" id="lib-btn-open-dir" title="在资源管理器里打开插件库的目录"
                >打开当前文件夹</button>
        <button class="btn" id="lib-btn-refresh">刷新</button>
        <!-- ★ 2026-10-13（UI 体检 M2）：库体检 / 导入规则 / 翻译摘要 三个**低频**
             按钮收进「更多 ▾」。首屏被 9 个按钮挤成两行是体检报告点名的
             「筛选区吃掉 40% 首屏」的主因之一。
             ⚠ 用原生 <details>（项目里通知块已用同一范式）：不需要新 JS，
               键盘可用、无障碍语义天然正确。
             ⚠ 三个按钮的 id 与 onclick 绑定一律不变（bindToolbar 按 id 找），
               E2E 也是按 id 断存在 —— 收纳不改契约，只是换了位置。 -->
        <details class="tb-more">
          <summary class="btn" title="低频操作：导入规则 / 库体检 / 翻译摘要">更多 ▾</summary>
          <div class="tb-more-list">
            <button class="btn" id="lib-btn-rules" title="查看导入规则模块（每个模块一张卡，含 README 出处）"
                    >导入规则</button>
            <button class="btn" id="lib-btn-health" title="扫出僵尸条目、重复包、旧结构残留、空文件夹（只报告，清理也只是移到备份）"
                    >库体检</button>
            <button class="btn" id="lib-btn-translate" title="给插件名生成中文摘要（走现成的翻译缓存）">翻译摘要</button>
          </div>
        </details>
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
        <!-- ★ 2026-10-13（用户实测反馈修正）：标签行改回**常显**。
             上一轮为压首屏把它折进 <details>，实测两个问题：
               ① 只剩一行灰字，用户不知道有哪些标签、也不知道当前筛选是开是关；
               ② 点标签 → refreshChips() 重建筛选条 innerHTML → 新建的 <details>
                  回到关闭态 → **选完自动缩回**。
             现在：标签与三态**同一行常显**，标签多时**这一块横向滚动**
             （.lib-tag-scroll），首屏高度固定；点标签只原地改 .on 类，
             不重建（见 refreshChips 的原地同步分支）。
             ⚠ 注意：模板字符串内的注释里**不能出现反引号**（会提前结束模板），
               所以下面提到的选择器一律不加反引号。
             ⚠ #lib-tag-chips 与里面每个 chip 的 id/onclick 一字未动，
               E2E 的 f2_tag_* / lib_* 断言零改写。 -->
        <div class="lib-tag-scroll" id="lib-tag-scroll">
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
        </div>
        <!-- ★ 2026-10-15（P4a）：来源筛选 —— 混排列表要能只看本地 / 只看在线 -->
        <span class="lib-chips" id="lib-src-chips">
          <span class="lib-chip${this.filterSource === "local" ? " on" : ""}"
                title="只看已经在本地的" onclick="Library.setSourceFilter('local')">仅本地</span>
          <span class="lib-chip${this.filterSource === "hub" ? " on" : ""}"
                title="只看 Hub 上还没下载的" onclick="Library.setSourceFilter('hub')">仅在线</span>
        </span>
        <!-- ★ 2026-10-15（P4c-2）：「可更新」筛选 + 「全部更新」聚合动作。
             没有可更新时**整组隐藏**（不占位、不误导）。
             ⚠ 隐藏靠外层容器的 hidden + 一条显式 CSS（见 style.css 的
               #lib-upd-chips[hidden]）：.btn 与 .lib-chips 都设了
               display:inline-flex，**作者样式会盖掉 UA 的 [hidden] 规则**，
               只加 hidden 属性是隐藏不掉的。
             ⚠⚠ 本段在模板字符串里，**注释里绝对不能出现反引号** —— 会提前
               结束模板、让 shell() 返回值被截断（实测：整页筛选条与列表全没了，
               E2E 一次 75 条硬失败）。守卫见 tests/test_js_static.py。 -->
        <span class="lib-chips" id="lib-upd-chips"${this.updatableItems().length
          ? "" : " hidden"}>
          <span class="lib-chip upd${this.filterUpdate ? " on" : ""}" id="lib-upd-chip"
                title="只看 Hub 上有新版的插件。与「仅在线」互斥 —— 一个看本地、一个看在线，同时开只会得到空列表，所以点其中一个会自动取消另一个"
                onclick="Library.setUpdateFilter()">可更新 ${this.updatableItems().length}</span>
          <button class="btn sm" id="lib-btn-update-all"
                  title="把全部可更新的插件更新到最新版（新版本入库并接替启用；旧版本保留在库里可随时切回）"
                  onclick="Library.updateAllFromHub()">全部更新${
          this.updatableItems().length ? " " + this.updatableItems().length : ""}</button>
        </span>
        <!-- ★ 2026-10-15（P4c-3）：排序 / 类型 / loader 版本 —— 对齐 Hub 的筛选项（C4）。
             ① 选项**一律来自数据**：loader 版本取 /api/hub/meta 的字典（拉不到就用
                库内/在线实际出现的值兜底），不硬编码；
             ② 「类型」只读后端给的 lib_type / type 字段 —— 判定规则留在后端一处；
             ③ 排序与类型取值对齐后端白名单（library_view.SORTS / TYPES）。
             ⚠ 本段在模板字符串里，注释里不能出现反引号（会提前结束模板）。 -->
        <span class="lib-chips lib-selects" id="lib-sort-bar">
          <label class="lib-sel" title="列表排序方式（本地条目与在线条目各自排序）">
            <span>排序</span>
            <select id="lib-sort" onchange="Library.setSort(this.value)">
              <option value="newest"${this.filterSort === "newest" ? " selected" : ""}>最新发布</option>
              <option value="updated"${this.filterSort === "updated" ? " selected" : ""}>最近更新</option>
              <option value="downloads"${this.filterSort === "downloads" ? " selected" : ""}>下载最多</option>
              <option value="rating"${this.filterSort === "rating" ? " selected" : ""}>评分最高</option>
              <option value="name"${this.filterSort === "name" ? " selected" : ""}>名称</option>
            </select>
          </label>
          <label class="lib-sel" title="只看插件 / 只看补丁（类型由后端判定）">
            <span>类型</span>
            <select id="lib-type" onchange="Library.setTypeFilter(this.value)">
              <option value=""${!this.filterType ? " selected" : ""}>全部</option>
              <option value="plugin"${this.filterType === "plugin" ? " selected" : ""}>插件</option>
              <option value="patch"${this.filterType === "patch" ? " selected" : ""}>补丁</option>
            </select>
          </label>
          <label class="lib-sel" title="只看适配某个 loader 版本的（选项来自 Hub 的 meta 与库内实际值）">
            <span>loader</span>
            <select id="lib-loader" onchange="Library.setLoaderFilter(this.value)">
              <option value=""${!this.filterLoader ? " selected" : ""}>全部</option>
              ${this.loaderOptions().map((v) =>
                `<option value="${esc2(v)}"${this.filterLoader === v ? " selected" : ""}>${esc2(v)}</option>`
              ).join("")}
            </select>
          </label>
        </span>
        <!-- ★ 2026-10-15（P4d，用户要求）：把来自 Hub 的**英文文案**显示为中文。
             按需翻译 + 缓存；作者名不翻（H3）。 -->
        <span class="lib-chip${this.showHubZh ? " on" : ""}" id="lib-hubzh-chip"
              title="把来自 Hub 的英文名称 / 简介 / 说明 / 标签显示为中文（按需翻译并缓存；作者名不翻）"
              onclick="Library.toggleHubZh()">显示中文</span>
        ${this.activeFilterHtml()}
        <span class="spacer"></span>
        <label class="chk"><input type="checkbox" id="lib-group-author"
          ${this.groupMode === "author" ? "checked" : ""}>按作者分组</label>
      </div>
      <div class="unc-box" id="unclassified-box" hidden></div>
      <!-- ★ 2026-10-15（P4c）：Hub 下载进度条。**必须放在 #lib-list 之外** ——
           render() 每次整体重写 #lib-list，放里面会被下载中途的一次重画抹掉。 -->
      <div id="lib-hub-progress"></div>
      <!-- ★ T10：批量勾选栏。同样放 #lib-list 之外（理由同上）；
           在线卡片上的复选框由 render() 按本栏状态回填。 -->
      <div class="unc-box" id="lib-bulk-bar" hidden>
        <span class="lbl">已勾 <b id="lib-bulk-count">0</b> 个在线插件</span>
        <button class="btn sm primary" id="lib-bulk-go"
                onclick="Library.bulkInstall()">批量安装…</button>
        <button class="btn sm" onclick="Library.bulkClear()">清空勾选</button>
        <span class="dim" id="lib-bulk-hint">勾选会自动补依赖并预检同名冲突，安装前弹确认</span>
      </div>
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

  // ---------- Hub：在线部分与状态（P4a） ----------

  // ★ 2026-10-15（遗留清单第 1、2 项）：在线侧**分页** + **加载态**。
  //   一次只取一页（默认 60 条），「加载更多」再取下一页并追加；
  //   拉取过程中在线区域显示「正在读取…」（以前是「发后不管」，一片空白）。
  //   本地侧由后端始终全量返回，所以状态标签与分页无关。
  _hubPageSize: 60,
  _hubPage: 1,
  _hubTotal: 0,        // 过滤后的在线总数（后端给）
  _hubLoaded: 0,       // 当前已在内存里的在线条目数
  _hubLoading: false,
  _hubMoreBusy: false,
  // ★ 2026-10-15（用户反馈问题 1）：**断线自动重连**。
  //   退避 5s → 15s → 30s，用完就停（不做无限重试）；手动「重试连接」会重置。
  _HUB_RETRY_BACKOFF: [5, 15, 30],
  _hubRetryTimer: null,
  _hubRetryLeft: 0,
  _hubRetryCount: 0,

  /**
   * 拉统一列表（本地 + 在线混排）。
   *
   * `reset=true`（默认）取第 1 页并**替换**在线数据；`reset=false` 取下一页并**追加**。
   * **不 await、失败静默降级**：Hub 不通时页面照常显示本地那部分。
   */
  async _loadHub(reset = true, tok) {
    // tok 为空 = 非页面加载路径（E2E / 手动刷新）：不做取消，行为与以前一致
    const alive = () => (!tok || App.loadAlive(tok));
    if (reset) {
      this._hubPage = 1;
      this._hubLoaded = 0;
      this._hubLoading = true;
      // 在线区域立刻显示加载态。⚠ 详情开着时**别动** —— 详情也在 #lib-list 里，
      //   重画成列表会把用户正看着的详情冲掉（见 _repaint 的注释）。
      if (!this._detail && alive()) this.render();
    }
    try {
      const d = await API.unifiedLibrary({
        with_hub: true, page: this._hubPage, page_size: this._hubPageSize,
      }, tok && tok.signal);
      if (!alive()) { this._hubLoading = false; return; }
      if (reset || !this._hub) {
        this._hub = d;
      } else {
        // 追加新一页。按 key 去重 —— 后端按「更新时间倒序」分页，
        // 同一时间戳跨页重复时不会把同一条插两次。
        const old = this._hub.items || [];
        const seen = {};
        old.forEach(x => { seen[x.key] = 1; });
        const extra = (d.items || []).filter(x => !seen[x.key]);
        this._hub = Object.assign({}, d, { items: old.concat(extra) });
      }
      this.hubError = d.hubError || "";
      this._hubTotal = d.hubTotal == null ? 0 : d.hubTotal;
      this._hubLoaded = (this._hub.items || []).filter(
        x => x.source === "hub").length;
      // 连上了：清掉自动重连（退避计数也归零，下次断线从头开始）
      if (this.hubConnected()) { this._clearHubRetry(); this._hubRetryCount = 0; }
    } catch (e) {
      if (!alive()) { this._hubLoading = false; return; }
      if (reset || !this._hub) this._hub = null;
      this.hubError = window.errText ? errText(e) : String(e);
    }
    if (!alive()) { this._hubLoading = false; return; }
    // ★ 问题 1：断了就排队自动重连（手动「重试连接」走 retryHub，会先清掉这里）。
    //   ⚠ 判据用 hubConnected()，不是 `!this._hub` —— 后端降级回到的是
    //     「200 + hubError + 非 null 的 _hub 对象」（见 hubConnected 的注释）。
    if (!this.hubConnected() && this.hubError) this._scheduleHubRetry();
    this._hubLoading = false;
    await this._loadMeta();   // 筛选项的字典（失败静默，见函数处注释）
    if (!alive()) return;
    this._repaint();          // 拿到后重画：补状态标签与在线条目
  },

  /**
   * 重画**当前视图**（列表 or 详情）。
   *
   * ⚠ 详情页也渲染在 `#lib-list` 里 —— 直接调 `render()` 会把详情**冲掉换成列表**。
   *   P4d 边翻边重画时已经踩过一次（当时的规避是「详情开着就只调 renderDetail」）；
   *   但「切换到此版本 / 下载此版本」这两条路径结尾会调 `_loadHub()`，而
   *   `_loadHub()` 里是无条件 `render()` → 用户在详情页点完切换，会被**弹回列表**。
   *   所以凡是「可能发生在详情开着时」的重画，一律走这里。
   */
  _repaint() {
    if (this._detail) this.renderDetail(); else this.render();
  },

  /** 在线侧还有没有下一页。 */
  hasMoreHub() {
    return this._hubLoaded < this._hubTotal;
  },

  /** 「加载更多」：取下一页在线条目并追加（不重复拉已加载的页）。 */
  async loadMoreHub() {
    if (this._hubMoreBusy || !this.hasMoreHub()) return;
    this._hubMoreBusy = true;
    this._hubPage += 1;
    this._repaint();                  // 按钮先变成「加载中…」
    await this._loadHub(false);
    this._hubMoreBusy = false;
    this._repaint();
  },

  /**
   * 在线区域此刻该不该出现。
   *
   * 「已加载 / 未加载」「三态」「可更新」说的都是**本地**状态，
   * 「仅本地」更是明确只看本地 —— 这些筛选生效时把在线部分收起来，
   * 否则混在里面只会让人困惑（它们既不是已加载也不是未加载）。
   */
  hubSectionActive() {
    return !(this.filterSource === "local"
             || this.filterLoaded || this.filterState || this.filterUpdate);
  },

  /**
   * Hub 此刻算不算「连上了」。
   *
   * ★★ 判据必须是**后端返回的 `hubError`**，**不能**看 `this._hub` 是不是 null。
   *   为什么（2026-10-15 用户实测反馈「没有重新连接的选项」后定位）：
   *   `/api/library/unified` 对 Hub 故障是**优雅降级**的 —— 它 catch 掉
   *   `HubError`，然后返回 **HTTP 200 + `hubError:"…"` + 本地那部分数据**
   *   （设计如此：外网不通不该让插件库打不开）。
   *   所以 Hub 明明连不上，`_hub` 也是**非 null 的一个对象** ——
   *   上一版用 `if (!this._hub)` 判「断线」，那条分支**永远进不去** →
   *   界面上一句提示都没有、按钮也不出现（用户看到的就是这个）。
   *   ⚠ 教训：判「成功/失败」要看**响应里的业务字段**，不要看「请求有没有拿到响应」。
   */
  hubConnected() {
    return !!this._hub && !this.hubError;
  },

  /**
   * 在线区域的**状态行**（加载中 / 还有下一页；两者都没有时返回空串、不占位）。
   *
   * ⚠ 断线提示**不在这里** —— 它在 `hubAlertHtml()`，**不受任何筛选影响**
   *   （筛掉在线条目不代表用户不想重连），当见则见。
   */
  hubStatusHtml() {
    if (this._hubLoading) {
      return `<div class="lib-hub-state" id="lib-hub-state">
        <span class="spinner sm"></span>
        <span>正在读取 Hub 在线插件…</span></div>`;
    }
    if (!this.hubConnected()) return "";          // 断线由横幅负责
    if (!this.hubSectionActive()) return "";
    if (!this.hasMoreHub()) return "";
    const more = Math.max(0, this._hubTotal - this._hubLoaded);
    return `<div class="lib-hub-state" id="lib-hub-state">
      <button class="btn sm" id="lib-hub-more" onclick="Library.loadMoreHub()">${
        this._hubMoreBusy ? "加载中…"
          : "加载更多（还有 " + more + " 个在线插件）"}</button></div>`;
  },

  /**
   * Hub **断线横幅**（用户反馈问题 1；2026-10-15 修）。
   *
   * 三条「必须」：
   *   ① 判据是 `hubError`（见 hubConnected），不是 `_hub` 是否为空；
   *   ② **不受任何筛选影响** —— 上一版把它挂在 `hubSectionActive()` 后面，
   *      用户一开「三态 / 已加载 / 可更新 / 仅本地」筛选，横幅连同「重试连接」
   *      一起消失 → 又是「没有重连选项」；
   *   ③ **置顶显示**（render 里拼在最前），不跟在列表末尾 ——
   *      35 条本地条目下面那个按钮等于看不到。
   *
   * 手动「重试连接」按钮常驻；自动重连按 5s→15s→30s 退避（用完即止），
   * 倒计时就显示在按钮旁边。
   */
  hubAlertHtml() {
    if (this._hubLoading || this.hubConnected()) return "";
    if (!this.hubError) return "";                // 还没拉过 → 不误报
    const left = this._hubRetryLeft > 0
      ? `<span class="lib-hub-count" id="lib-hub-count">（${this._hubRetryLeft}s 后自动重试）</span>`
      : `<span class="lib-hub-count" id="lib-hub-count"></span>`;
    const exhausted = this._hubRetryCount >= this._HUB_RETRY_BACKOFF.length;
    return `<div class="lib-hub-state warn" id="lib-hub-state">
      <span title="${esc2(this.hubError)}">Hub 暂时连不上 —— 只显示本地插件</span>
      <button class="btn sm" id="lib-hub-retry"
              title="立刻重新连接 Hub（详情页的简介/说明等在线信息也会一起恢复）"
              onclick="Library.retryHub()">重试连接</button>
      ${exhausted
        ? `<span class="lib-hub-count">已自动重试 ${this._HUB_RETRY_BACKOFF.length} 次，仍连不上 —— 可点左侧按钮手动重试</span>`
        : left}
    </div>`;
  },

  /**
   * 安排一次**自动重连**（退避 5s→15s→30s，用完即止 —— 不做无限重试）。
   *
   * ⚠ 只用 `setInterval`，**不用 setTimeout**：E2E 的收尾会按 id 区间清掉
   *   iframe 里的所有 interval，而 pending 的 timeout 会把无头虚拟时钟拖慢。
   *   这一个 interval 同时负责「每秒刷新倒计时」和「到点重连」。
   */
  _scheduleHubRetry() {
    if (this._hubRetryTimer) return;                    // 已排好，别叠加
    if (this._hubRetryCount >= this._HUB_RETRY_BACKOFF.length) return;
    this._hubRetryLeft = this._HUB_RETRY_BACKOFF[this._hubRetryCount];
    this._hubRetryCount += 1;
    this._hubRetryTimer = setInterval(() => {
      this._hubRetryLeft -= 1;
      if (this._hubRetryLeft > 0) {
        // 只改倒计时那一小段文字：整页重画会重置滚动位置，得不偿失
        const el = document.getElementById("lib-hub-count");
        if (el) el.textContent = `（${this._hubRetryLeft}s 后自动重试）`;
        return;
      }
      this._clearHubRetry();
      this._loadHub();                                  // 失败会再排下一次
    }, 1000);
  },

  /** 停掉挂起的自动重连（连上了 / 用户手点了 / 离开页面都要停）。 */
  _clearHubRetry() {
    if (this._hubRetryTimer) {
      clearInterval(this._hubRetryTimer);
      this._hubRetryTimer = null;
    }
    this._hubRetryLeft = 0;
  },

  /**
   * 详情页里的「重试连接」（用户反馈问题 1 的**同类入口**）。
   *
   * 详情页原来也只有一句「Hub 暂时连不上」，没有按钮 —— 与列表页是同一个毛病。
   * 这里重连后**重新拉一次详情**（`_detail` 还是断线时那份旧数据，光重画没用）。
   */
  async retryHubFromDetail() {
    await this.retryHub();
    if (this._detailKey) await this.openDetail(this._detailKey);
  },

  /** 「重试连接」：立刻重连一次，并把结果如实告诉用户。 */
  async retryHub() {
    this._clearHubRetry();
    this._hubRetryCount = 0;          // 手动重试 = 重新给一轮自动重试的机会
    await this._loadHub();
    if (!this.hubConnected()) {
      toast("还是连不上 Hub：" + (this.hubError || "未知原因"), "error");
    } else {
      toast("已重新连上 Hub", "ok");
    }
  },

  /**
   * 拉一次 `/api/hub/meta`（筛选项字典）。**只试一次、失败静默**。
   *
   * 为什么必须有它：C4 要求「筛选项用 meta 字典，**不硬编码**」——
   * Hub 以后加标签 / 加 loader 版本时，界面得自动跟上。
   * 但 Hub 不通时不能因此让筛选变成空的，所以选项是
   * **meta ∪ 库内实际值 ∪ 在线条目实际值**（见 `loaderOptions`）。
   */
  async _loadMeta() {
    if (this._metaTried) return;
    this._metaTried = true;
    try {
      const r = await API.hubMeta();
      this._meta = (r && r.meta) || {};
    } catch (e) {
      this._meta = {};        // 拉不到不影响任何本地功能
    }
  },

  /** loader 版本的可选项：meta 优先，再补库里/在线实际出现的值（去重排序）。 */
  loaderOptions() {
    const s = new Set();
    const push = (x) => { const t = String(x == null ? "" : x).trim(); if (t) s.add(t); };
    for (const v of (((this._meta || {}).loaderVersions) || [])) {
      push((v || {}).version);
    }
    for (const e of (this.entries || [])) push(e.loader_version);
    for (const it of ((this._hub && this._hub.items) || [])) push(it.loaderVersion);
    return Array.from(s).sort();
  },

  /** 本地条目 → 它在统一列表里的那一条（按 lib_name + pkg_dir 认，同名多版本才分得开）。 */
  _hubFor(e) {
    const items = (this._hub && this._hub.items) || [];
    for (const it of items) {
      // ★ 只认「本地有、Hub 上也有」的那些（source === "both"）。
      //   纯本地条目在统一列表里也带着自己的 localVersions（就是它自己），
      //   不加这一条会让**每个本地插件都挂一个「已下载」**，
      //   把真正有用的「可更新」淹没掉（实测：38 个标签里 37 个是无意义的已下载）。
      if (it.source !== "both") continue;
      for (const v of (it.localVersions || [])) {
        if (v.libName === e.lib_name && v.pkgDir === (e.pkg_dir || "")) return it;
      }
    }
    return null;
  },

  /** 只在 Hub 上、本地还没下载的条目（要作为卡片混排在同一个列表里）。 */
  onlineItems() {
    // 本地维度筛选生效时先收起来 —— 判据见 hubSectionActive()
    if (!this.hubSectionActive() || !this.hubConnected()) return [];
    const items = this._hub.items || [];
    let out = items.filter(it => it.status === "not_downloaded");
    const kw = (document.getElementById("lib-search")?.value || "").trim().toLowerCase();
    if (this.filterTag) out = out.filter(it => (it.tags || []).indexOf(this.filterTag) >= 0);
    if (kw) out = out.filter(it => [it.name, it.summary, it.slug,
                                    (it.tags || []).join(" ")]
      .join(" ").toLowerCase().indexOf(kw) >= 0);
    // ★ 2026-10-15（P4c-3）：类型 / loader 版本 + 排序（与本地那部分同口径）
    out = out.filter(it => this._typeOk(it.type) && this._loaderOk(it.loaderVersion));
    return this._sortOnline(out);
  },

  /** 「来源」筛选（全部 / 仅本地 / 仅在线）。 */
  setSourceFilter(v) {
    this.filterSource = (this.filterSource === v) ? "" : v;
    // 与「可更新」互斥：一个看在线、一个看本地，同时开只会得到空列表。
    // ★ 遗留清单第 8 项：顶掉对方时**明说一句**（以前是静默顶掉，像 bug）。
    if (this.filterSource && this.filterUpdate) {
      this.filterUpdate = false;
      toast("「仅在线 / 仅本地」与「可更新」互斥，已自动取消「可更新」筛选");
    }
    this.render();
    this.refreshChips();
  },

  /** 「可更新」筛选：只看 Hub 上有新版的本地条目（再点一次取消）。与「仅在线」互斥。 */
  setUpdateFilter() {
    this.filterUpdate = !this.filterUpdate;
    if (this.filterUpdate && this.filterSource) {
      this.filterSource = "";
      toast("「可更新」与「仅在线 / 仅本地」互斥，已自动取消来源筛选");
    }
    this.refreshChips();
    this.render();
  },

  /** 从 Hub 装一个条目进库（默认只入库、不启用 —— 启用由用户勾选决定）。 */
  // ---------- T10：批量勾选 ----------
  //
  // _bulkSet 是**唯一状态源**：勾选栏的计数、卡片上复选框的回填都从它读。
  // 放在实例上而不是 DOM —— render() 会整体重写 #lib-list，DOM 状态留不住。

  bulkToggle(slug, on) {
    if (!slug) return;
    if (!this._bulkSet) this._bulkSet = new Set();
    if (on) this._bulkSet.add(slug); else this._bulkSet.delete(slug);
    this.bulkSyncBar();
  },

  bulkClear() {
    this._bulkSet = new Set();
    this.bulkSyncBar();
    document.querySelectorAll(".lib-bulk-chk").forEach(function (c) {
      c.checked = false;
    });
  },

  bulkSyncBar() {
    const bar = document.getElementById("lib-bulk-bar");
    if (!bar) return;
    const n = this._bulkSet ? this._bulkSet.size : 0;
    bar.hidden = n === 0;
    const cnt = document.getElementById("lib-bulk-count");
    if (cnt) cnt.textContent = String(n);
  },

  /** 批量安装：先预检（闭包顺序 + 同名冲突），确认后逐个装。 */
  async bulkInstall() {
    const slugs = Array.from(this._bulkSet || []);
    if (!slugs.length) { toast("先在列表里勾选要装的插件", "warn"); return; }
    let plan = null;
    try {
      plan = await this.post("/api/hub/batch-plan", {slugs});
    } catch (e) { toast("预检失败：" + errText(e), "error"); return; }
    if (!plan || !plan.ok) { toast("预检失败", "error"); return; }

    // —— 确认弹窗：预检结果逐条摆出来（D2：提示一次，不静默）——
    const lines = [];
    if (plan.autoAdded && plan.autoAdded.length) {
      lines.push("<b>自动补上的依赖包</b>（你勾的插件需要它们）：<br>" +
        plan.autoAdded.map(s => "· " + esc2(this._bulkName(s))).join("<br>"));
    }
    if (plan.alreadyInstalled && plan.alreadyInstalled.length) {
      lines.push("库里已装（将跳过）：" +
        plan.alreadyInstalled.map(s => esc2(this._bulkName(s.slug))).join("、"));
    }
    if (plan.missingDeps && plan.missingDeps.length) {
      lines.push("<b>⚠ 找不到的依赖</b>：" +
        plan.missingDeps.map(m =>
          esc2(this._bulkName(m.slug)) + " 缺 " +
          esc2((m.needs || []).join("、"))).join("；"));
    }
    if (plan.conflicts && plan.conflicts.length) {
      lines.push("<b>⚠ 同名冲突</b>（装上会先停用这些启用中的插件）：<br>" +
        plan.conflicts.map(c =>
          "· " + esc2(c.stem) + " ← " +
          (c.against || []).map(a => esc2(a.lib_name || a.pkg_dir)).join("、"))
          .join("<br>"));
    }
    const head = "将按顺序安装 " + plan.order.length + " 个插件：\n" +
      plan.order.map(s => "· " + esc2(this._bulkName(s))).join("<br>");
    const body = head + (lines.length ? "<br><br>" + lines.join("<br><br>") : "") +
      "<br><br>安装默认<b>只入库不启用</b>，装完在列表里勾选才生效。继续？";
    if (!await confirmDialog("批量安装（" + plan.order.length + " 个）", body)) return;

    // —— 执行：逐个装（第一个先启动进度通道，后续沿用同一 token 的界面），
    //    部分成功如实报。progress 只能跟一个 slug，批量就展示第 N/M 形态。
    const total = plan.order.length;
    const done = [], failed = [];
    const label0 = "批量 0/" + total;
    let r0 = null;
    for (let i = 0; i < total; i++) {
      const slug = plan.order[i];
      // 每个 slug 独立进度：label 带 i/total，进度条自动复用同一容器
      const r = await this.hubInstallWithProgress(
        slug, "new", false, null,
        "批量 " + (i + 1) + "/" + total + " · " + this._bulkName(slug))
        .catch(e => ({ok: false, failed: [{error: errText(e)}]}));
      if (r && r.cancelled) {
        // 取消：前面已装的保留（如实报），剩下的不装
        for (let j = i + 1; j < total; j++) {
          failed.push({slug: plan.order[j], error: "已取消（未尝试）"});
        }
        r0 = r;
        break;
      }
      if (r && r.ok) {
        done.push({slug, added: (r.added || []).map(a => a.lib_name),
                   version: (r.release || {}).version});
      } else {
        failed.push({slug, error: ((r && r.failed || [{}])[0].error) || "未知原因"});
      }
    }
    this._bulkSet = new Set();
    this.bulkSyncBar();
    await this.load();
    if (!done.length && !failed.length) { toast("什么都没装", "warn"); return; }
    if (failed.length) {
      toast(`批量完成：成功 ${done.length} · 失败 ${failed.length}` +
            (failed[0] ? `（${esc2(this._bulkName(failed[0].slug))}：${failed[0].error}）` : ""),
            done.length ? "warn" : "error", 9000);
    } else {
      toast(`批量完成：成功 ${done.length} 个（只入库未启用，勾上才生效）`, "ok", 6000);
    }
    void r0; void label0;
  },

  _bulkName(slug) {
    const it = ((this._hub && this._hub.items) || [])
      .find(x => x.slug === slug);
    return (it && it.name) || slug;
  },

  async installFromHub(key) {
    const it = ((this._hub && this._hub.items) || []).find(x => x.key === key);
    if (!it || !it.slug) return;
    try {
      // 「正在下载」现在由**进度条**表达（带取消），不再只丢一句 toast
      const r = await this.hubInstallWithProgress(it.slug, "new", false,
                                                  it.releaseId || null, it.name);
      if (r.cancelled) {
        toast("已取消下载");
      } else if (!r.ok) {
        toast("入库失败：" + ((r.failed || [])[0]?.error || "未知原因"), "error");
      } else {
        toast(`已入库：${(r.added || [])[0]?.lib_name || it.name}（默认未启用，勾上才生效）`, "ok");
      }
      await this.load();
    } catch (e) {
      toast("从 Hub 安装失败：" + errText(e), "error");
    }
  },

  /** 更新到 Hub 上的最新版：**并存新条目 + 把启用状态切过去**（旧版留在库里可回滚）。 */
  async updateFromHub(key) {
    const it = ((this._hub && this._hub.items) || []).find(x => x.key === key);
    if (!it || !it.slug) return;
    // ⚠ 文案里**不要写 markdown 的 `**粗体**`** —— confirmDialog 是纯 HTML
    //   渲染，星号会**原样显示**出来（实测截图里就是 `**旧版本原样保留**`）。
    //   要加粗用 <b>，要换行用 <br>（源码里的换行会连同缩进一起显示）。
    if (!await confirmDialog("更新插件",
      `把「${esc2(it.name)}」更新到 Hub 上的最新版？<br><br>` +
      `新版会作为<b>新条目</b>入库并接替启用状态；<br>` +
      `旧版本原样保留在库里，随时可以切回去。`)) return;
    try {
      const r = await this.hubInstallWithProgress(it.slug, "replace", false,
                                                  null, it.name);
      if (r.cancelled) {
        toast("已取消更新");
      } else if (!r.ok) {
        toast("更新失败：" + ((r.failed || [])[0]?.error || "未知原因"), "error");
      } else {
        toast("更新完成（旧版本仍在库里，可随时切回）", "ok");
      }
      await this.load();
    } catch (e) {
      toast("更新失败：" + errText(e), "error");
    }
  },

  // ---------- 二级详情页（P4b） ----------
  //
  // 形态：**同页视图切换**（列表 ↔ 详情），不是新开页。
  // 好处：筛选/搜索状态本来就在 this 上，返回时**天然保留** ——
  // 比"开新页再靠 URL/localStorage 复原"稳得多（用户明确要求返回不丢筛选）。

  /**
   * 从被点的元素找到它所属条目并打开详情。
   *
   * ⚠ 必须**放过按钮/开关/标签**：`row()` 的名字区旁边就是「改名 / 编辑标签 /
   * 移除 / 更新」和启停开关，点在它们身上不该顺带跳进详情（事件会冒泡到这里）。
   */
  openDetailFromEl(ev, el) {
    try {
      if (ev && ev.target && ev.target.closest
          && ev.target.closest("button, .switch, a, .lib-tag, .btn-icon")) return;
      const row = el && el.closest ? el.closest("[data-key]") : null;
      if (row && row.dataset && row.dataset.key) this.openDetail(row.dataset.key);
    } catch (e) { /* 点错地方不该报错 */ }
  },

  /** 打开某个条目的详情。失败如实提示，不静默。 */
  async openDetail(key) {
    const box = document.getElementById("lib-list");
    if (!box || !key) return;
    this._detailKey = key;
    box.innerHTML = `<div class="loading-state"><div class="spinner"></div>
      <div class="title">正在读取插件详情…</div></div>`;
    try {
      const d = await API.get("/api/library/detail" + q({key}));
      this._detail = d;
    } catch (e) {
      this._detail = null;
      box.innerHTML = `<div class="empty-state">
        <div class="title">读取详情失败</div>
        <div class="desc">${esc2(errText(e))}</div>
        <button class="btn sm" onclick="Library.closeDetail()">返回列表</button></div>`;
      return;
    }
    this.renderDetail();
    // P4d：开着「显示中文」时，详情里的英文文案也按需翻一下
    if (this.showHubZh && !this._hubTrBusy) this.ensureHubZh();
  },

  /** 返回列表 —— 筛选/搜索状态都还在（它们挂在 this 上，没被动过）。 */
  closeDetail() {
    this._detail = null;
    this._detailKey = "";
    this.render();
  },

  /**
   * 详情页此刻是否显示中文。
   *
   * `_detailZh` 没被本页动过时（undefined）**跟随全局**「显示中文」；
   * 动过就按本页的来 —— 这样「在筛选条开了全局中文 → 进详情看原文」
   * 与「全局关着 → 直接在详情里点翻译」两条路都走得通。
   */
  detailZhOn() {
    return this._detailZh == null ? !!this.showHubZh : !!this._detailZh;
  },

  /**
   * 详情页在「中文译文 / 英文原文」之间切换（用户反馈问题 4）。
   *
   * 打开时**当场触发翻译**（不等筛选条上的全局开关）：先把按钮与文案切过去
   * 给人反馈，再 `ensureHubZh()` 按需拉译文（内部按 20 条一批、翻完重画）。
   * 翻译失败只是提示，界面继续显示英文。
   */
  async toggleDetailZh() {
    const turnOn = !this.detailZhOn();
    this._detailZh = turnOn;
    this.renderDetail();                       // 先给反馈（按钮文案立刻变）
    if (!turnOn) return;
    await this.ensureHubZh();
    if (this._detail) this.renderDetail();     // 译文到齐后再画一次
  },

  /** 长文本截断（带省略号）。用于版本说明这类可能很长的远端文本。 */
  _clip(s, n) {
    const t = String(s == null ? "" : s);
    return t.length > n ? t.slice(0, n) + "…" : t;
  },

  /** 详情页渲染。远端正文一律**按纯文本转义**渲染（不把外部内容当 HTML 注入）。 */
  renderDetail() {
    const box = document.getElementById("lib-list");
    const d = this._detail;
    if (!box || !d) return;
    const it = d.item || {};
    const hub = d.hub || {};
    const loc = d.local || {};
    const esc = (x) => esc2(x == null ? "" : String(x));
    const plain = (x) => esc(x).replace(/\n/g, "<br>");
    // ★ 2026-10-15（用户反馈问题 4）：详情页要能**自己切换翻译**。
    //   以前译文只能悬浮（title）看回原文，而且入口是筛选条上的全局开关 ——
    //   在二级详情页里既看不到、也想不到。现在详情栏常驻一个按钮：
    //   `detailZhOn()` 决定这一页显示译文还是原文，切到原文就没有虚线底标记。
    const zhOn = this.detailZhOn();
    const zhOf = (s) => {
      const src = String(s == null ? "" : s);
      if (!zhOn || !src) return src;
      return (this.hubTr || {})[src] || src;
    };
    const plainZh = (x) => {
      const src = String(x == null ? "" : x);
      const zh = zhOf(src);
      const body = esc2(zh).replace(/\n/g, "<br>");
      return (zh === src) ? body
        : `<span class="hub-zh" title="原文：${esc2(src)}">${body}</span>`;
    };
    // 详情里的短文本（名称 / 标签）：同一套「译文 or 原文」口径
    const zhHtml = (s) => {
      const src = String(s == null ? "" : s);
      if (!src) return "";
      const zh = zhOf(src);
      return (zh === src) ? esc2(src)
        : `<span class="hub-zh" title="原文：${esc2(src)}">${esc2(zh)}</span>`;
    };

    const kb = (n) => (n || n === 0) ? (Math.round(n / 1024) + " KB") : "—";
    const row = (k, v, tip) => v
      ? `<div class="dt-row"${tip ? ` title="${esc(tip)}"` : ""}><span class="dt-k">${k}</span><span class="dt-v">${v}</span></div>`
      : "";

    const tags = (it.tags || []).map(t => `<span class="lib-tag">${zhHtml(t)}</span>`).join("");

    const vrows = (d.versions || []).map(v => {
      const chip = this.statusChip({
        status: v.status,
        version: { local: v.version, remote: (it.version || {}).remote || "" },
      });
      let act = "";
      if (v.kind === "local" && !v.enabled) {
        act = `<button class="btn sm" title="停用当前版本、启用这一版"
                 onclick="Library.switchToVersion('${esc(v.pkgDir)}','${esc(v.libName)}')">切换到此版本</button>`;
      } else if (v.kind === "remote") {
        act = `<button class="btn primary sm" title="下载这一版并入库（默认不启用）"
                 onclick="Library.installRelease('${esc(it.slug)}','${esc(v.releaseId)}')">下载此版本</button>`;
      }
      const when = v.kind === "local" ? v.fetchedAt : (v.publishedAt || "");
      return `<div class="dt-vrow">
        <span class="dt-vver">${esc(v.version || "（无版本号）")}${v.isLatest ? ' <span class="lib-meta src">最新</span>' : ""}</span>
        ${chip}
        <span class="dt-vsrc">${v.kind === "local" ? "本地" : "Hub"}</span>
        <span class="dt-vsize">${kb(v.sizeBytes)}</span>
        <span class="dt-vtime">${esc(when)}</span>
        ${act}
        ${v.changelog ? `<div class="dt-vlog" title="该版本的更新说明（原文，不翻译）">${
          esc(this._clip(v.changelog, 200))}</div>` : ""}
      </div>`;
    }).join("");

    box.innerHTML = `
      <div class="detail-wrap">
        <div class="detail-bar">
          <button class="btn sm" onclick="Library.closeDetail()">← 返回列表</button>
          <button class="btn sm" id="lib-detail-zh"
            title="把这条的简介与详细说明翻成中文（按需翻译并缓存；作者名不翻译）"
            onclick="Library.toggleDetailZh()">${
              this.detailZhOn() ? "看英文原文" : "翻译成中文"}</button>
          <span class="lib-meta src">筛选条件保持不变</span>
        </div>
        <div class="detail-card">
          <div class="detail-head">
            <div class="detail-title">${zhHtml(it.name || it.libName || it.slug)}
              ${this.statusChip(it)}
              ${it.remoteGone ? '<span class="lib-status notdown" title="库里有来源记录，但 Hub 上已经查不到这个插件了">Hub 上已下架</span>' : ""}
            </div>
            <div class="lib-meta">${esc(it.author || "未知作者")}</div>
          </div>
          <div class="detail-sec">
            ${row("类型", esc(it.type === "patch" ? "补丁" : "插件"))}
            ${row("版本", esc((it.version || {}).local || "—") +
              (((it.version || {}).remote && it.version.remote !== it.version.local)
                ? " → " + esc(it.version.remote) : ""))}
            ${row("包大小", kb(it.sizeBytes))}
            ${row("Hub 下载数", it.downloads == null ? "" : esc(it.downloads))}
            ${row("Hub 评分", it.rating == null ? "" : esc(it.rating))}
            ${row("更新时间", esc(it.updatedAt))}
            ${row("来源", esc(it.sourceUrl))}
            ${row("运行要求", esc(it.loaderVersion ? ("loader " + it.loaderVersion) : ""),
                  "Hub 只提供「目标 loader 版本」与标签，没有依赖清单 —— 这里如实呈现，不编造依赖关系")}
            ${row("标签", tags)}
          </div>
          ${it.summary ? `<div class="detail-sec"><div class="dt-h">简介</div>
            <div class="dt-text">${plainZh(it.summary)}</div></div>` : ""}
          ${hub.description ? `<div class="detail-sec"><div class="dt-h">详细说明</div>
            <div class="dt-text">${plainZh(hub.description)}</div></div>` : ""}
          ${loc.lib_name ? `<div class="detail-sec"><div class="dt-h">本地情况</div>
            ${row("启用状态", esc(loc.installed_state === "enabled" ? "已启用"
                              : loc.installed_state === "disabled" ? "已停用" : "未启用"))}
            ${row("名称来源", esc(loc.name_source === "override" ? "你手工改过" : "自动"))}
            ${row("版本", esc(loc.version || "未标注") + (loc.version_source === "hub"
                  ? "（Hub）" : loc.version_source === "file" ? "（读自文件）"
                  : loc.version_source === "manual" ? "（你填的）" : ""))}
            ${row("游戏 / 模组 / loader",
                  esc([loc.game_build, loc.mod_scope, loc.loader_version].filter(Boolean).join(" · ")))}
            ${row("配置", esc(loc.config_basename || ""))}
            ${row("包内文件", esc((loc.extras || []).map(x => x.name).join("、")))}
          </div>` : ""}
          <div class="detail-sec">
            <div class="dt-h">版本（${(d.versions || []).length}）
              <span class="lib-meta src">当前安装 / 可更新 / 已下载 / 未下载</span></div>
            ${vrows || '<div class="lib-meta src">没有可显示的版本</div>'}
          </div>
          ${d.hubError ? `<div class="dt-hint">⚠ Hub 暂时连不上（${esc(d.hubError)}）——
            上面只显示了本地已有的信息。<button class="btn sm" id="lib-detail-retry"
            title="立刻重新连接 Hub，连上后这条的简介 / 说明 / 版本历史会补全"
            onclick="Library.retryHubFromDetail()">重试连接</button></div>` : ""}
        </div>
      </div>`;
  },

  /** 切到本地某个版本：**先停用当前、再启用目标**（同名文件不会互相覆盖）。 */
  async switchToVersion(pkgDir, libName) {
    const it = (this._detail || {}).item || {};
    try {
      // ★★ 2026-10-15（遗留清单收口时抓到的**真 bug**）：这里原来写的是
      //   `API.install(...)` —— 而 `API` 上**根本没有 `install` 这个方法**
      //   （只有 `libInstall`）→ 一点「切换到此版本」就抛
      //   `TypeError: API.install is not a function`，整个按钮从来没生效过。
      //   既有断言只探测了按钮**存在**（`f3b_detail_version_probe`），
      //   没有人**点过它**，所以一直没暴露。
      //   修法：改用 `API.libInstall`，并把 `pkg_dir` 带上 —— 同名多版本
      //   必须靠它消歧（后端 P3 加的 `pkg_dir`，以前从界面根本传不进去）。
      const cur = (it.localVersions || []).find(v => v.enabled);
      if (cur && cur.pkgDir !== pkgDir) {
        await API.libInstall(cur.libName, "0", scopeQuery(), cur.pkgDir);
      }
      const r = await API.libInstall(libName, "1", scopeQuery(), pkgDir);
      if (!r || !r.ok) {
        toast("切换失败：" + ((r && r.error) || "未知原因"), "error");
      } else {
        toast("已切到该版本", "ok");
      }
      await this.openDetail(this._detailKey);      // 就地刷新详情
      this._loadHub();
    } catch (e) {
      toast("切换失败：" + errText(e), "error");
    }
  },

  /** 下载 Hub 上的**指定版本**并入库（默认不启用）。 */
  async installRelease(slug, releaseId) {
    if (!slug || !releaseId) return;
    try {
      toast("正在下载该版本…");
      const r = await API.hubInstall(slug, "new", false, releaseId);
      if (!r.ok) {
        toast("下载失败：" + (((r.failed || [])[0] || {}).error || "未知原因"), "error");
      } else {
        toast("已入库（默认未启用，勾上才生效）", "ok");
      }
      await this.openDetail(this._detailKey);
      this._loadHub();
    } catch (e) {
      toast("下载失败：" + errText(e), "error");
    }
  },

  // ---------- Hub 远端文案的中文（P4d） ----------

  /** 读一次「显示中文」的持久化开关（幂等）。 */
  initHubZh() {
    if (this._zhInit) return;
    this._zhInit = true;
    try { this.showHubZh = localStorage.getItem("d2rl.hubShowZh") === "1"; }
    catch (e) { /* 读不到就当关 */ }
  },

  _hubZhSave() {
    try { localStorage.setItem("d2rl.hubShowZh", this.showHubZh ? "1" : "0"); }
    catch (e) { /* 写不了不影响本次会话 */ }
  },

  /** 远端文案的显示值：开了开关且**有非空译文**时给译文，否则原文。 */
  hubZh(s) {
    const src = String(s == null ? "" : s);
    if (!this.showHubZh || !src) return src;
    return (this.hubTr || {})[src] || src;
  },

  /** 渲染用：译文包一层带原文 title 的 span（悬浮能看回原文）。 */
  hubZhHtml(s) {
    const src = String(s == null ? "" : s);
    if (!src) return "";
    const zh = this.hubZh(src);
    if (zh === src) return esc2(src);
    return `<span class="hub-zh" title="原文：${esc2(src)}">${esc2(zh)}</span>`;
  },

  /**
   * 当前界面上**来自 Hub 的文案**（名称 / 简介 / 详细说明 / 标签）。
   * ⚠ 作者名刻意不含 —— H3 的既定铁律：翻译输入不掺人名。
   */
  _hubTextsFor() {
    const out = [];
    const add = v => {
      const x = String(v == null ? "" : v).trim();
      if (x && out.indexOf(x) < 0) out.push(x);
    };
    ((this._hub && this._hub.items) || []).forEach(it => {
      if (it.source !== "hub" && it.source !== "both") return;
      add(it.name);
      add(it.summary);
      (it.tags || []).forEach(add);
    });
    const d = this._detail;
    if (d) {
      const it = d.item || {}, hb = d.hub || {};
      add(it.name);
      add(it.summary);
      add(hb.description);
      (it.tags || []).forEach(add);
    }
    return out;
  },

  /** 开关「显示中文」；打开时**按需**拉译文。 */
  async toggleHubZh() {
    this.showHubZh = !this.showHubZh;
    this._hubZhSave();
    if (this._detail) this.renderDetail(); else this.render();
    if (this.showHubZh) await this.ensureHubZh();
  },

  /**
   * 把当前需要显示的远端文案**分批**翻成中文。
   *
   * 为什么分批：翻译引擎有速率限制（百度 0.7s/条），一次几百条会让界面像卡死几分钟。
   * 每批翻完立刻重画 —— 用户看得见译文一条条出现，而不是「点了没反应」。
   * 失败**不阻断**：引擎没配 / 不可达时如实提示，界面继续显示英文。
   *
   * ⚠ 重画必须分情况：详情页也渲染在 `#lib-list` 里，这时调 `render()` 会把
   *    详情**冲掉换成列表**（实测会踩）——所以详情开着时只调 `renderDetail()`。
   */
  async ensureHubZh() {
    if (this._hubTrBusy) return;
    const all = this._hubTextsFor();
    const pending = all.filter(x => !(this.hubTr || {})[x]);
    if (!pending.length) return;
    const CHUNK = 20, MAX = 120;
    const use = pending.slice(0, MAX);
    this._hubTrBusy = true;
    this._renderHubZhChip();
    let done = 0, err = "";
    try {
      for (let i = 0; i < use.length; i += CHUNK) {
        const r = await API.hubTranslate(use.slice(i, i + CHUNK));
        if (r && r.map) Object.assign(this.hubTr, r.map);
        done += (r && r.count) || 0;
        if (this._detail) this.renderDetail(); else this.render();
        if (r && r.error) { err = r.error; break; }
      }
      if (err) {
        toast("翻译引擎不可用：" + err, "error");
      } else {
        const rest = pending.length - use.length;
        toast(`已翻译 ${done} 条` + (rest > 0
          ? `（还有 ${rest} 条未翻 —— 用搜索缩小范围后再点一次）` : ""), "ok");
      }
    } catch (e) {
      toast("翻译失败：" + errText(e), "error");
    } finally {
      this._hubTrBusy = false;
      this._renderHubZhChip();
    }
  },

  /** 只更新那个小开关自身的样式/文案（不重画整个列表）。 */
  _renderHubZhChip() {
    const el = document.getElementById("lib-hubzh-chip");
    if (!el) return;
    el.className = "lib-chip" + (this.showHubZh ? " on" : "") +
      (this._hubTrBusy ? " busy" : "");
    el.textContent = this._hubTrBusy ? "翻译中…" : "显示中文";
  },

  // ---------- Hub 下载进度与取消（P4c） ----------

  /** 生成本次下载的令牌（用于查进度 / 取消）。 */
  _newToken() {
    return "t" + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
  },

  /** 进度条 HTML（`p` 为空 = 空串，即不显示）。 */
  hubProgressHtml(p) {
    if (!p) return "";
    const pct = (p.percent == null) ? null : Math.max(0, Math.min(100, p.percent));
    const mb = n => (n ? (n / 1048576).toFixed(2) : "0.00") + " MB";
    const phase = {starting: "准备中", downloading: "下载中", extracting: "解压中",
                   importing: "入库中", done: "已完成"}[p.phase] || String(p.phase || "");
    const num = (pct == null) ? mb(p.done) : (pct + "%（" + mb(p.done) + " / " + mb(p.total) + "）");
    // 取消按钮只在**还没结束时**给 —— 结束了还留着会让人以为「没生效」
    const cancelBtn = (p.phase === "done") ? "" :
      `<button class="btn sm" title="中止这次下载（不会写入任何文件）"
               onclick="Library.cancelDownload('${esc2(p.token)}')">取消</button>`;
    return `<div class="lib-progress">
      <div class="lp-head">
        <span class="lp-name">${esc2(p.slug || "")}</span>
        <span class="lp-phase">${esc2(phase)}</span>
        <span class="lp-num">${esc2(num)}</span>
        ${cancelBtn}
      </div>
      <div class="lp-bar"><i style="width:${pct == null ? 12 : pct}%"></i></div>
    </div>`;
  },

  _renderHubProgress(p) {
    const box = document.getElementById("lib-hub-progress");
    if (box) box.innerHTML = this.hubProgressHtml(p);
  },

  /** 取消下载（幂等；真的中断发生在服务端下载循环的下一块之前）。 */
  async cancelDownload(token) {
    if (!token) return;
    try {
      await API.hubCancel(token);
      toast("正在取消…");
    } catch (e) {
      toast("取消失败：" + errText(e), "error");
    }
  },

  /**
   * 带**进度与取消**的安装 / 更新。参数同 `API.hubInstall`。
   *
   * 返回值就是 `/api/hub/install` 的响应；**用户取消时是 `{ok:false, cancelled:true}`**
   * —— 调用方应当按「已取消」而不是「失败」提示。
   */
  async hubInstallWithProgress(slug, mode, enable, releaseId, label) {
    const token = this._newToken();
    this._lastToken = token;        // 便于排查 / 测试观察（生产无副作用）
    this._renderHubProgress({token, slug: label || slug, phase: "starting",
                             done: 0, total: null, percent: null});
    let stopped = false;
    const timer = setInterval(async () => {
      if (stopped) return;
      try {
        const r = await API.hubProgress(token);
        if (r && r.task) this._renderHubProgress(r.task);
      } catch (e) { /* 进度查不到不该打断下载本身 */ }
    }, 400);
    try {
      const r = await API.hubInstall(slug, mode, enable, releaseId, token);
      return r || {};
    } finally {
      stopped = true;
      clearInterval(timer);
      // 最后一帧留一会儿再收掉，让人看清是「完成」还是「已取消」
      setTimeout(() => {
        const b = document.getElementById("lib-hub-progress");
        if (b) b.innerHTML = "";
      }, 1200);
    }
  },

  /** 状态标签（当前安装 / 可更新 / 已下载 / 未下载）—— 用户点名要的四态。 */
  statusChip(hub) {
    if (!hub) return "";
    const map = {
      installed: ["installed", "当前安装"],
      update_available: ["upd", "可更新"],
      downloaded: ["downloaded", "已下载"],
      not_downloaded: ["notdown", "未下载"],
    };
    const [cls, label] = map[hub.status] || ["downloaded", hub.status || ""];
    const ver = (hub.version || {}).remote || "";
    const tip = hub.status === "update_available"
      ? `本地 ${esc2((hub.version || {}).local || "?")} → 远端 ${esc2(ver || "?")}`
      : label;
    return `<span class="lib-status ${cls}" title="${tip}">${esc2(label)}${
      hub.status === "update_available" && ver ? " → " + esc2(ver) : ""}</span>`;
  },

  // ---------- 排序 / 类型 / loader（P4c-3） ----------

  /**
   * 排序的**唯一实现**（本地条目与在线条目共用一套口径）。
   *
   * 与后端 `library_view.query` 对齐：名称升序；下载数/评分**降序且缺数据的排最后**
   * （本地条目没有下载数/评分，硬塞 0 会把它们顶到最前面 —— 那是骗人的）；
   * `newest / updated` 按更新时间字符串**降序**（空串最小，自然落在末尾）。
   *
   * ⚠ 两个调用方只差「取名字」与「取数字/时间」两个访问器，所以做成参数 ——
   *   上一版把它们各写了一遍，两份逻辑一模一样（连变异脚本的锚点都分不清是哪一个）。
   */
  _sortBy(list, nm, get) {
    const key = this.filterSort || "newest";
    const nz = (v) => (typeof v === "number" ? v : null);
    const out = list.slice();
    const byName = (a, b) => {
      const x = nm(a), y = nm(b);
      return x < y ? -1 : (x > y ? 1 : 0);
    };
    if (key === "name") {
      out.sort(byName);
    } else if (key === "downloads" || key === "rating") {
      out.sort((a, b) => {
        const va = nz(get(a)[key]), vb = nz(get(b)[key]);
        if ((va == null) !== (vb == null)) return va == null ? 1 : -1;
        if (va !== vb) return (vb || 0) - (va || 0);
        return byName(a, b);
      });
    } else {                      // newest / updated
      out.sort((a, b) => {
        const x = String(get(a).updatedAt || ""), y = String(get(b).updatedAt || "");
        return x < y ? 1 : (x > y ? -1 : 0);
      });
    }
    return out;
  },

  /** 排本地条目：名字取 display_name/stem/lib_name；数字与时间从它配对的 hub 条目取。 */
  _sortLocal(list) {
    return this._sortBy(list,
      (e) => String(e.display_name || e.stem || e.lib_name || "").toLowerCase(),
      (e) => this._hubFor(e) || {});
  },

  /** 排在线条目：名字取 name/slug；数字与时间就在条目自己身上。 */
  _sortOnline(list) {
    return this._sortBy(list,
      (it) => String(it.name || it.slug || "").toLowerCase(),
      (it) => it);
  },

  /** 类型筛选：本地条目读后端给的 `lib_type`；在线条目读统一列表的 `type`。 */
  _typeOk(t) { return !this.filterType || String(t || "plugin") === this.filterType; },

  /** loader 版本筛选。 */
  _loaderOk(v) {
    return !this.filterLoader || String(v == null ? "" : v) === this.filterLoader;
  },

  setSort(v) { this.filterSort = v || "newest"; this.render(); },

  setTypeFilter(v) {
    this.filterType = (this.filterType === v) ? "" : v;
    this.refreshChips();
    this.render();
  },

  setLoaderFilter(v) {
    this.filterLoader = (this.filterLoader === v) ? "" : v;
    this.refreshChips();
    this.render();
  },

  // ---------- Hub「全部更新」（P4c-2） ----------

  /** 可更新的条目（本地有、Hub 上有新版）。判定在**后端**做，前端不自己猜。 */
  updatableItems() {
    const items = (this._hub && this._hub.items) || [];
    return items.filter(it => it.status === "update_available");
  },

  /** 同步「可更新 N」chip 与「全部更新」按钮的显隐 / 计数（render 里调）。 */
  _syncUpdControls() {
    const n = this.updatableItems().length;
    const wrap = document.getElementById("lib-upd-chips");
    if (wrap) wrap.hidden = (n === 0);
    const chip = document.getElementById("lib-upd-chip");
    if (chip) {
      const t = "可更新 " + n;
      if (chip.textContent !== t) chip.textContent = t;
      const cls = "lib-chip upd" + (this.filterUpdate ? " on" : "");
      if (chip.className !== cls) chip.className = cls;
    }
    const btn = document.getElementById("lib-btn-update-all");
    if (btn) {
      btn.disabled = !!this._batchBusy;
      const t = this._batchBusy ? "更新中…"
        : ("全部更新" + (n ? " " + n : ""));
      if (btn.textContent !== t) btn.textContent = t;
    }
  },

  /**
   * 「全部更新」：把当前所有「可更新」的条目**依次**更新到最新版。
   *
   * 为什么**串行**而不是并发：
   *   ① 并发下载互相抢带宽，大包会更慢；
   *   ② 进度表按 token 记录、进度条只有一个 —— 同时跑多个只会让进度乱跳；
   *   ③ 串行能在第一条就失败时立刻把原因说清楚，而不是到最后才暴露。
   * 单条失败**不中断**整批（继续下一条），最后汇总；
   * 用户在进度条上点「取消」= **中止整批**（当前这条不落盘）。
   */
  async updateAllFromHub() {
    if (this._batchBusy) return;                       // 防重入
    const ups = this.updatableItems();
    if (!ups.length) { toast("没有可更新的插件"); return; }
    if (!await confirmDialog("全部更新",
      `把 ${ups.length} 个可更新的插件都更新到 Hub 上的最新版？<br><br>` +
      `每个都会<b>下载新版本入库并接替启用状态</b>；<br>` +
      `旧版本原样保留在库里，随时可以切回去。<br>` +
      `过程中可以随时点「取消」中止整批。`)) return;

    this._batchBusy = true;
    this._syncUpdControls();
    const total = ups.length;
    let ok = 0, failed = 0, cancelled = false, firstErr = "";
    try {
      for (let i = 0; i < total; i++) {
        const it = ups[i];
        // 进度条上的名字带上批次位置 —— 一次更新多个时才看得出进行到哪儿了
        const label = `（${i + 1}/${total}）${it.name || it.slug}`;
        const r = await this.hubInstallWithProgress(
          it.slug, "replace", false, null, label);
        if (r && r.cancelled) { cancelled = true; break; }
        if (r && r.ok) { ok++; }
        else {
          failed++;
          const e0 = ((r && r.failed) || [])[0];
          if (!firstErr) firstErr = (e0 && e0.error) || "未知原因";
        }
      }
    } finally {
      this._batchBusy = false;
    }
    // 重拉本地 + 在线（load 里的 _loadHub 是发后不管，落地后自己 render 同步计数）
    await this.load();
    const seg = [`成功 ${ok}`];
    if (failed) seg.push(`失败 ${failed}`);
    if (cancelled) seg.push("已取消（其余未处理）");
    toast("全部更新完成：" + seg.join("，")
          + (firstErr ? `（首条失败：${firstErr}）` : ""),
          (failed || cancelled) ? "error" : "ok");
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
    // ★ 只看在线时，本地一条都不显示（在线部分由 onlineItems() 提供）
    if (this.filterSource === "hub") return [];
    const kw = (document.getElementById("lib-search")?.value || "").trim().toLowerCase();
    let out = (this.entries || []).filter(e => {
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
    // ★ 2026-10-15（P4c-2）：「可更新」是一个**独立维度**（用的是 Hub 侧判定，
    //   不是本地三态）—— 在本地筛选之后再夹一层，避免改坏既有那几个维度。
    if (this.filterUpdate) {
      out = out.filter(e => {
        const h = this._hubFor(e);
        return !!(h && h.status === "update_available");
      });
    }
    // ★ 2026-10-15（P4c-3）：类型 / loader 版本（排序放最后，见 render 之前）
    out = out.filter(e => this._typeOk(e.lib_type)
                          && this._loaderOk(e.loader_version));
    return this._sortLocal(out);
  },

  // ---------- 渲染 ----------

  render() {
    const box = document.getElementById("lib-list");
    if (!box) return;
    // ★ 2026-10-15（P4c-2）：每次渲染都同步「可更新 N / 全部更新」控件
    //   —— 空列表分支会提前 return，所以必须放在这里，不能放函数末尾。
    this._syncUpdControls();
    const list = this.filtered();
    const online = this.onlineItems();
    // ★ 2026-10-15：断线横幅**置顶**（不受筛选、不受列表是否为空影响）。
    const alertHtml = this.hubAlertHtml();
    // 在线区域的状态行（加载中 / 加载更多）—— 只跟在线列表有关，跟在末尾
    const statusHtml = this.hubStatusHtml();
    const emptyHtml = `<div class="empty-state">
        <div class="title">${(this.entries || []).length ? "没有匹配的插件" : "库里还没有插件"}</div>
        <div class="desc">${(this.entries || []).length
          ? "换个筛选条件试试" : "用「＋ 导入进库」把插件收进来；收进来的插件默认不启用，勾上才生效"}</div>
      </div>`;
    if (!list.length && !online.length) {
      // ⚠ 在线部分还在拉的时候**不能**显示「没有匹配的插件」—— 那是在撒谎
      //   （本地确实没命中，但远端还没到）。
      // ★ 但**断线横幅必须留下**：否则用户看到的是「没有匹配的插件」+ 什么都没有，
      //   连重连入口都没有（用户实测反馈的正是这个画面）。
      box.innerHTML = (this._hubLoading ? statusHtml : (emptyHtml + alertHtml + statusHtml));
      return;
    }
    // 非空：横幅置顶 → 内容 → 状态行
    if (this.groupMode === "author") {
      const groups = {};
      list.forEach(e => {
        const a = e.author || "未知作者";
        (groups[a] = groups[a] || []).push(e);
      });
      const keys = Object.keys(groups).sort((a, b) => a.toLowerCase() < b.toLowerCase() ? -1 : 1);
      box.innerHTML = alertHtml + keys.map(a => {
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
      }).join("") + (online.length
        ? `<div class="group-section lib-group" id="lib-hub-group">
             <div class="group-header"><span class="arrow">▼</span>
               <span>来自 Hub（还没下载）</span>
               <span class="count">${online.length} 个</span></div>
             <div class="group-entries">${online.map(it => this.onlineCard(it)).join("")}</div>
           </div>` : "") + statusHtml;
    } else {
      box.innerHTML = alertHtml + list.map(e => this.row(e)).join("") +
        online.map(it => this.onlineCard(it)).join("") + statusHtml;
    }
    const st = document.getElementById("lib-stats");
    if (st) st.innerHTML = this.renderStats();
  },

  /**
   * ISO 时间串 → 只留**日期**（`YYYY-MM-DD`）。
   *
   * ★ 2026-10-15（遗留清单第 3 项）：卡片上要显示「更新」日期，但整条 ISO 串
   * （`2026-10-12T00:00:00Z`）在卡片那一行里又长又吵 —— 日期足够。
   * 解析不了的（空/异常形状）返回空串，调用方据此**不渲染**该项（不显示空壳）。
   */
  _shortDate(s) {
    const t = String(s == null ? "" : s).trim();
    if (!t) return "";
    return t.slice(0, 10);
  },

  /**
   * 在线条目卡片（Hub 上有、本地还没有）。**与本地行同一套视觉**，只是操作换成「安装」。
   * 数据全部来自统一列表端点，前端不自己猜状态。
   */
  onlineCard(it) {
    const kb = it.sizeBytes ? Math.round(it.sizeBytes / 1024) + " KB" : "—";
    // 标签：**显示**可以给译文，但 onclick 里必须仍是**原文** ——
    // 筛选比的是 `it.tags` 里的原文，递译文进去会筛出空集。
    const tags = (it.tags || []).map(t =>
      `<span class="lib-tag" onclick="Library.setTagFilter('${esc2(t)}')">${
        this.hubZhHtml(t)}</span>`).join("");
    return `
      <div class="lib-row hub-only" data-hub="${esc2(it.key)}"
           data-key="${esc2(it.key)}" title="点击查看详情"
           onclick="Library.openDetailFromEl(event, this)">
        <span class="lib-avatar" title="${esc2(it.author || "")}">${esc2(
          ((it.name || "?").trim()[0] || "?").toUpperCase())}</span>
        <div class="info">
          <div class="name">
            ${this.hubZhHtml(it.name)}
            ${this.statusChip(it)}
            <span class="lib-meta src" title="来自 Hub，还没下载到本地">在线</span>
            <label class="chk sm" title="勾选后与其他勾选项一起批量安装（自动补依赖、预检同名冲突）"
                   onclick="event.stopPropagation()">
              <input type="checkbox" class="lib-bulk-chk" data-slug="${esc2(it.slug || "")}"
                ${this._bulkSet && this._bulkSet.has(it.slug) ? "checked" : ""}
                onchange="Library.bulkToggle('${esc2(it.slug || "")}', this.checked)">
              批量
            </label>
            <button class="btn primary sm" title="下载并入库（默认不启用，勾上才生效）"
                    onclick="Library.installFromHub('${esc2(it.key)}')">安装</button>
          </div>
          <div class="lib-meta hub-author">${esc2(it.author || "未知作者")}${
            it.summary ? " · " + this.hubZhHtml(it.summary) : ""}</div>
          <div class="lib-dims">
            <span class="lib-dim" title="Hub 上的最新版本">版本：${esc2((it.version || {}).remote || "—")}</span>
            <span class="lib-dim" title="包大小">大小：${esc2(kb)}</span>
            ${it.downloads != null ? `<span class="lib-dim" title="Hub 下载数">下载：${esc2(it.downloads)}</span>` : ""}
            ${it.rating != null ? `<span class="lib-dim" title="Hub 用户评分（只读展示，不做评分 / 评论功能）">评分：${esc2(it.rating)}</span>` : ""}
            ${this._shortDate(it.updatedAt) ? `<span class="lib-dim" title="Hub 上的最近更新时间">更新：${esc2(this._shortDate(it.updatedAt))}</span>` : ""}
            ${it.loaderVersion ? `<span class="lib-dim" title="Hub 标注的目标 loader 版本">loader：${esc2(it.loaderVersion)}</span>` : ""}
          </div>
          <div class="lib-tags">${tags}</div>
          ${it.sourceUrl ? `<div class="lib-meta src">来源：<a href="#" onclick="return false" title="${esc2(it.sourceUrl)}">${esc2(it.sourceUrl)}</a></div>` : ""}
        </div>
      </div>`;
  },

  /** 单行。**所有含反斜杠/文件名的值都不进 onclick**。 */
  row(e) {
    const all = this.entries || [];
    const i = all.indexOf(e);
    const on = this.isChecked(e);
    const cfg = this.cfgState[e.lib_name];
    // ★ 2026-10-15（P4a）：这条本地条目在统一列表里的 hub 状态（可能为 null）
    const hub = this._hubFor(e);
    // 2026-10-11：搜索命中高亮（与 filtered() 读同一个输入框）
    const kw = (document.getElementById("lib-search")?.value || "").trim();
    return `
      <div class="lib-row${on ? "" : " off"}" data-lib="${esc2(e.lib_name)}"
           data-key="${esc2(hub ? hub.key : ("local:" + (e.pkg_dir || "") + "/" + e.lib_name))}"
           title="点击查看详情" onclick="Library.openDetailFromEl(event, this)">
        <div class="switch ${on ? "on" : ""}" title="${on ? "点击取消勾选" : "点击勾上"}"
             onclick="Library.toggleByIndex(${i})"><div class="knob"></div></div>
        <span class="lib-avatar" title="${esc2(e.author || "")}">${esc2(
          ((e.display_name || e.stem || e.lib_name || "?").trim()[0] || "?").toUpperCase())}</span>
        <div class="info">
          <div class="name">
            ${window.escHl ? escHl(e.display_name || e.stem || e.lib_name, kw)
                           : esc2(e.display_name || e.stem || e.lib_name)}
            ${e.name_source === "override"
              ? '<span class="lib-meta src" title="手工改过名字（插件管理页与插件库共用同一份）">（你改过的名字）</span>' : ""}
            ${e.lib_exists ? "" : '<span class="lib-warn" title="库本体文件不见了，勾选会失败">本体缺失</span>'}
            ${this.stateBadge(e)}
            ${this.statusChip(hub)}
            ${hub && hub.status === "update_available"
              ? `<button class="btn sm" title="更新到 Hub 上的最新版（旧版本保留在库里，可随时切回）"
                         onclick="Library.updateFromHub('${esc2(hub.key)}')">更新</button>` : ""}
            <button class="btn-icon" title="重命名插件（与插件管理页共用同一份名字）"
                    onclick="Library.editNameByIndex(${i})">${icon("pencilSquare")}</button>
            <button class="btn-icon" title="编辑标签与版本" onclick="Library.editMetaByIndex(${i})">${icon("pencil")}</button>
            <button class="btn-icon" title="从库里移除（不可逆，会先备份）"
                    onclick="Library.removeByIndex(${i})">${icon("trash")}</button>
          </div>
          ${this.summaryHtml(e)}
          <div class="lib-dims">
            <span class="lib-dim" title="库内版本：同名插件可以有多个版本，各占一条，勾选哪个就用哪个">版本：${
              esc2(e.version || "未标注")}${
              e.version_source === "hub" ? "（Hub）"
                : e.version_source === "file" ? "（读自文件）"
                : e.version_source === "manual" ? "（你填的）" : ""}</span>
            ${hub && (hub.version || {}).remote && (hub.version || {}).remote !== (e.version || "")
              ? `<span class="lib-dim" title="Hub 上的最新版本（可点「更新」）">Hub：${
                  esc2(hub.version.remote)}</span>` : ""}
            ${hub && this._shortDate(hub.updatedAt)
              ? `<span class="lib-dim" title="Hub 上的最近更新时间">更新：${
                  esc2(this._shortDate(hub.updatedAt))}</span>` : ""}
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
    const _i = (this.entries || []).indexOf(e);
    // ★ 2026-10-31（UI 审核 #35）：**从这里能直接去改这份配置**。
    //   以前库页只能看到「已改动 / 未改动」，想看/改就得先跑去插件管理页
    //   找同名那一行 —— 一个"库 → 配置"的断点（实测 library.js 里 openFile 命中 0）。
    //   路径由后端 `/api/library/config-states` 现成算出来（口径与"是否改动"判定同源），
    //   前端只负责调**统一入口** window.openFile，不另造跳转机制。
    const editLink = (cfg && cfg.config && cfg.config.exists)
      ? `<span class="lib-link lib-cfg-edit" title="打开当前范围里生效的这份配置：${esc2(cfg.config.path)}"
               onclick="Library.openCfgByIndex(${_i})">编辑配置</span>`
      : "";
    if (!e.factory_config_exists) {
      return `<span class="src">库里没存出厂配置</span>
        ${editLink}
        <span class="lib-link" onclick="Library.storeConfigByIndex(${_i})">存入当前配置</span>`;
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
      ${editLink}
      <span class="lib-link" onclick="Library.restoreConfigByIndex(${_i})">从库恢复</span>`;
  },

  /**
   * 打开某个库条目**在当前范围里生效的那份配置**（UI 审核 #35，2026-10-31）。
   *
   * 语义（也就是审核报告里的待确认项 Q1）：编辑的是**已装到当前范围的生效配置**，
   * 不是库包里的出厂原件 —— 后者要改应该走「从库恢复」的反向操作。
   * 所以：包里没出厂配置也能编辑（只要能定位到生效配置）；
   *      生效配置不存在（还没装到本范围）就明确说清楚，不弹空编辑器。
   */
  async openCfgByIndex(i) {
    const e = (this.entries || [])[i];
    if (!e) return;
    const st = this.cfgState[e.lib_name] || {};
    const c = st.config;
    if (!c || !c.path) {
      toast(`「${e.display_name || e.stem || e.lib_name}」没有可编辑的配置文件名`, "warn");
      return;
    }
    if (!c.exists) {
      toast(`配置不在当前使用目录里（${c.name}）—— 可能还没勾选装入这个范围`, "warn");
      return;
    }
    await window.openFile(c.path, scopeQuery());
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

  /**
   * 批量取「配置有没有被改过」。
   *
   * ★★ 2026-10-16（用户反馈问题 1）：原来是**逐插件一个请求**
   *   （`Promise.all` 打 N 个 `/api/library/config-state`，本机实测 N=34），
   *   而实测后端 8 并发是**串行排队**的 —— 这 34 个请求正好是「切页请求风暴」
   *   的最大来源。改成**一个批量端点**：请求数 34 → 1，索引也只读一遍。
   */
  async loadConfigStates(tok) {
    this.cfgState = {};
    this.render();
    try {
      const r = await API.libConfigStates(scopeQuery(), tok && tok.signal);
      if (tok && !App.loadAlive(tok)) return;
      this.cfgState = (r && r.states) || {};
    } catch (e) {
      if (tok && !App.loadAlive(tok)) return;
      // 取不到不改整体可用性：各条目按「还不知道」显示（原先也是这个兜底）
      this.cfgState = {};
    }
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
      toast("没有勾选任何项", "warn");
      return;
    }
    closeModal();
    try {
      const r = await API.libHealthClean(picks);
      const n = (r.done || []).length;
      const bad = (r.failed || []).length;
      if (bad) {
        toast(`清理完成 ${n} 项，${bad} 项没成功`, "warn");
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
  async loadUnclassified(tok) {
    const host = document.getElementById("unclassified-box");
    if (!host) return;
    try {
      const r = await API.getUnclassified(tok && tok.signal);
      if (tok && !App.loadAlive(tok)) return;
      this.unclassified = r.groups || [];
    } catch (e) {
      if (tok && !App.loadAlive(tok)) return;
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
              esc2(uncSourceLabel(g.source))}</span>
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
        "将清掉<b>全部</b>未归类记录（文件本身不会删除，只是这份清单没了）。确定？"))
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
    document.getElementById("lib-btn-refresh")?.addEventListener("click",
      () => App.refreshWithFeedback({btnId: "lib-btn-refresh", loader: () => this.load(), listSel: "#lib-list .lib-row", unit: "个条目"}));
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
    this.filterUpdate = false;
    this.filterType = "";
    this.filterLoader = "";
    this.refreshChips();
    this.render();
  },

  setStateFilter(s) {
    this.filterState = s;
    this.refreshChips();
    this.render();
  },

  /**
   * 当前生效筛选的**回显**（2026-10-13，用户实测反馈）。
   *
   * 用户原话：标签筛选「过于不明显」—— 选完了也看不出现在筛没筛。
   * 三个维度（三态 / 已加载 / 标签）合成一句话放在筛选条上，
   * 带一个 ✕ 一键清除。没有筛选时返回空串（不占位）。
   */
  activeFilterHtml() {
    const parts = [];
    const STATE_TXT = {works: "能用", broken: "不能用", unknown: "还不知道"};
    if (this.filterState) parts.push(STATE_TXT[this.filterState] || this.filterState);
    if (this.filterLoaded) parts.push(this.filterLoaded === "yes" ? "已加载" : "未加载");
    if (this.filterTag) parts.push("标签：" + this.filterTag);
    if (this.filterSource) parts.push(this.filterSource === "local" ? "仅本地" : "仅在线");
    // ★ 2026-10-15（遗留清单第 8 项）：把「互斥」这件事**写在界面上**。
    //   行为是刻意的（一个看本地、一个看在线，同时开只会得到空列表），
    //   但以前界面上一句提示都没有 —— 用户点了「仅在线」发现「可更新」自己没了，
    //   只会以为出了 bug。这里随「筛选中」那行常显，不需要悬浮。
    if (this.filterUpdate) parts.push("可更新（只看本地有新版；与「仅在线」互斥）");
    if (this.filterType) parts.push("类型：" + (this.filterType === "patch" ? "补丁" : "插件"));
    if (this.filterLoader) parts.push("loader：" + this.filterLoader);
    if (!parts.length) return "";
    return `<span class="lib-active-filter" id="lib-active-filter"
            title="当前筛选条件（点 ✕ 清除全部）"><span
              class="laf-txt">筛选中：${esc2(parts.join(" · "))}</span><button
              class="lib-active-x" title="清除全部筛选"
              onclick="Library.clearFilters()">✕</button></span>`;
  },

  /** 只换筛选条的内层 HTML，**不重建整页**（否则输入框失焦、滚动归零）。 */
  refreshChips() {
    const bar = document.querySelector("#page-library .lib-filterbar");
    if (!bar) return;
    const fresh = document.createElement("div");
    fresh.innerHTML = this.shell();
    const newBar = fresh.querySelector(".lib-filterbar");
    if (!newBar) return;

    // ★ 2026-10-13（用户实测反馈修正）：**结构没变就原地同步**。
    //   原来无条件重建 innerHTML，用户点一个标签后：
    //     ① 标签行的横向滚动位置被重置到最左 —— 刚点的标签跳出视野；
    //     ② 上一版折在 <details> 里时更糟：新建的 details 回到关闭态，
    //        表现为「选完自动缩回」。
    //   现在 chip 数量一致（点选/取消这类操作）就只改文字与 class，DOM 不动。
    const oldChips = bar.querySelectorAll(".lib-chip");
    const newChips = newBar.querySelectorAll(".lib-chip");
    if (oldChips.length > 0 && oldChips.length === newChips.length) {
      oldChips.forEach((el, i) => {
        const n = newChips[i];
        if (el.textContent !== n.textContent) el.textContent = n.textContent;
        if (el.className !== n.className) el.className = n.className;
        // ★ P4c-2：hidden 也要同步 —— 「可更新」chip 的显隐会随计数变，
        //   只同步 textContent/className 会让它停在旧状态。
        if (el.hidden !== n.hidden) el.hidden = n.hidden;
      });
      // 回显块按需新增 / 更新 / 移除
      const cur = bar.querySelector("#lib-active-filter");
      const nxt = newBar.querySelector("#lib-active-filter");
      if (cur && nxt) cur.outerHTML = nxt.outerHTML;
      else if (cur && !nxt) cur.remove();
      else if (!cur && nxt) {
        const sp = bar.querySelector(".spacer");
        if (sp) sp.insertAdjacentHTML("beforebegin", nxt.outerHTML);
      }
      // ★ 2026-10-15（P4c-3）：下拉的**选中值**也要跟着状态走。
      //   否则点「全部」把筛选清了、下拉还显示着上次选的插件/某版本 ——
      //   状态与界面不一致（会让人以为筛选还开着）。
      const _syncSel = (q, val) => {
        const el = bar.querySelector(q);
        if (el && el.value !== val) el.value = val;
      };
      _syncSel("#lib-sort", this.filterSort || "newest");
      _syncSel("#lib-type", this.filterType || "");
      _syncSel("#lib-loader", this.filterLoader || "");
      return;
    }

    // 结构变了（增删标签、计数变化导致 chip 数量不同）→ 整体重建，
    // 但要**保住横向滚动位置**，别让用户正在看的那一段跳回开头。
    const row = bar.querySelector("#lib-tag-scroll");
    const sl = row ? row.scrollLeft : 0;
    bar.innerHTML = newBar.innerHTML;
    const row2 = bar.querySelector("#lib-tag-scroll");
    if (row2) row2.scrollLeft = sl;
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
    if (!e) { toast("插件不存在（列表可能已刷新）", "warn"); return; }
    if (!e.lib_exists) { toast("库本体文件缺失，无法勾选：" + e.lib_name, "warn"); return; }
    const want = !this.isChecked(e);
    try {
      // ★ 2026-10-15：`pkg_dir` 必须带上 —— 同名多版本（同 lib_name、不同 pkg_dir）
      //   时，后端 `find_entry` 是「第一个命中就返回」：不带就只能操作到第一条。
      //   表现是「点第二条的开关，动的是第一条」。后端 P3 加了 `pkg_dir` 消歧，
      //   但界面这一路一直没传（实测踩到）。空串是 falsy → 行为与以前一致。
      const r = await API.libInstall(e.lib_name, want ? "1" : "0",
                                     scopeQuery(), e.pkg_dir);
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
              r.failed.map(f => `${f.lib_name}（${f.error}）`).join("；"), "warn");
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
          <label>版本</label>
          <div class="field-row">
            <input type="text" id="lib-version" placeholder="留空 = 未标注（如 1.1.1）"
                   value="${esc2(e.version || "")}">
          </div>
          <div class="modal-hint">
            同名插件的多个版本在库里是<b>各自一条</b>；勾选哪条就用哪条（会先停用另一版）。<br>
            ${e.version_source === "file" ? "当前值<b>读自插件文件的版本资源</b>。"
              : e.version_source === "hub" ? "当前值来自 <b>Hub 上的 release 版本</b>。"
              : e.version_source === "manual" ? "当前值是你<b>手填</b>的。"
              : "库里没有版本信息，建议手填一个，方便区分版本。"}
          </div>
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
    if (!v) { toast("请先填标签名", "warn"); return; }
    if ((this._tagDraft || []).indexOf(v) >= 0) {
      toast(`已经有「${v}」这个标签了`, "warn"); return;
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
      // ★ 2026-10-21：同名多版本要靠 pkg_dir 认条目；version 是本地插件版本
      pkg_dir: e.pkg_dir || "",
      version: (document.getElementById("lib-version") || {}).value?.trim() || "",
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
      const r = await API.libStoreConfig(e.lib_name, scopeQuery(), e.pkg_dir);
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
      const r = await API.libRestoreConfig(e.lib_name, scopeQuery(), e.pkg_dir);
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
          规则决定「这个包里的文件该放到哪」。<b>这里是只读的</b> ——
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
              r.failed.map(f => `${f.path}（${f.error}）`).join("；"), "warn");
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
      const r = await API.libRemove(e.lib_name, e.pkg_dir);
      await this.reload();
      toast(`已移除 ${r.removed}（备份：${r.backup || "无"}）`, "ok");
    } catch (err) { toast("移除失败：" + errText(err), "error"); }
  },
};

window.Library = Library;
