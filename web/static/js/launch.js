// ===== 第 5 个导航页「启动」（H6）=====
// 三块功能：
//   (a) 参数区：自由文本框 + 6 个预置勾选，双向同步同一个字符串
//   (b) d2rloader.toml 结构化视图：[节] 折叠 + 搜索 + 布尔开关 + 显示注释
//   (c) 一键启动：以游戏目录为 cwd 启动 D2RLoader.exe
//
// 无损保证：写值只走后端 config_model 行模型（复用 /api/open + /api/tab/{id}/update|save
// 的隐藏 tab），注释、缩进、键序一字不动。**不使用 tomllib / 文本正则整体重写**。
//
// 写入路径 = 全局 <游戏目录>\d2rloader\config\d2rloader.toml
// （当前 D2RLoader 版本只认全局值，界面上已明写这句话）。

// 7 个预置参数。前 6 个的 flag 取值来自 D2RMM Custom 1.9.9 的 asar 源码原文（非猜测）。
//
// `-txt` 是第 8 轮补进来的。官方定义：「Runs game using .txt files instead of .bin files,
// useable with -direct or -mod」，且 d2rloader 官方 toml 的示例注释里就写着
// `# Example: launch_arguments = "-w -txt"`。社区的标准做法是 **-mod 与 -txt 成对使用** ——
// 只给 -mod 不给 -txt，模组 mpq 里的 txt 改动不会生效。
// ⚠ 早前这里写的是「-txt（由 loader 自行处理）故不放」，那是错的：2026-10-06 实测
// `logs/d2rloader.log` 的 `D2R command line:` 里 -txt 正常出现在实际启动命令中。
// 真正不放的只有 -mod —— 它由「启动页的模组下拉」写入，不该出现在手填参数里。
// ★ 2026-10-31（UI 审核 #40）：按**性质**分组，不再 7 个混排两行。
//   `run` = 影响显示/读取方式（安全，随时可撤）；
//   `reset` = 重置存档状态或固定随机种子（**会改变存档行为**，标 warn）。
//   以前"窗口化"和"重置地图"并排，性质完全不同却看不出区别。
const LAUNCH_PRESETS = [
  { id: "window",    group: "run",   flag: "-w",                label: "窗口化" },
  { id: "txt",       group: "run",   flag: "-txt",              label: "用 txt 文件",
    hint: "让游戏读 .txt 而不是 .bin（配合 -mod / -direct）。读盘更快、模组里的 txt 改动直接生效。⚠ 游戏更新后可能要重新提取文件，否则可能崩溃" },
  { id: "noSound",   group: "run",   flag: "-ns",               label: "无声音" },
  { id: "skipIntro", group: "run",   flag: "-skiplogovideo",    label: "跳过片头" },
  // ★ 2026-11-01（用户要求）：开启 mod 语音要带 `-locale ENUS`。
  //   值是**固定**的（`value`），勾上就写 `-locale ENUS`，取消连值一起删。
  { id: "locale",    group: "run",   flag: "-locale", value: "ENUS",
    label: "英语语音（开 mod 配音）",
    hint: "游戏按英语加载语音，模组自带的配音才会播出来" },
  { id: "resetMaps", group: "reset", warn: true, flag: "-resetofflinemaps", label: "重置地图",
    hint: "每次启动都会清掉离线地图进度 —— 这是「破坏性」的，别和别的参数一起长期开着" },
  { id: "respec",    group: "reset", warn: true, flag: "-enablerespec",     label: "重置技能点",
    hint: "允许在游戏里重置技能点（不是自动重置）。开了以后存档行为会变" },
  { id: "seed",      group: "reset", flag: "-seed",             label: "固定种子", hasValue: true,
    hint: "固定随机种子，便于复现刷图/掉落；不同种子得到的世界不同" },
];

const Launch = {
  _env: null,        // /api/launch 环境信息
  _tabId: null,      // 隐藏的 d2rloader.toml 标签会话 id（不进 App.tabs）
  _groups: [],       // 结构化视图数据（来自 tab.data.groups）
  _savedArgs: "",    // 已落盘的 launch_arguments 文本（用于判断是否变化）
  _tomlError: "",    // 打不开 toml 时的原因（结构化视图里提示）
  _mods: null,       // /api/mods 返回值（I5）：{mods:[{name,has_scope,scope_key}], default_mod}
  _lastRunning: null, // 顶部栏用：上次轮询看到的「游戏/loader 在跑」（变了才全量同步）
  _modsFetching: false,   // 懒刷新去重：清单请求在途
  _modsFetchedAt: 0,      // 懒刷新去重：上次拉取时刻（500ms 内的重复触发只发一次）

  // ---------- 生命周期 ----------

  async load() {
    const page = document.getElementById("page-launch");
    if (!page) return;
    const tok = App.beginLoad("launch");      // 取消上一次 + 本次令牌（问题 1）
    App.beginPage(page, "正在读取启动环境…");   // 有内容就留着，别擦（见 App.beginPage）

    try {
      this._env = await API.getLaunch(tok.signal);
      if (!App.loadAlive(tok)) return;
    } catch (e) {
      if (!App.loadAlive(tok)) return;
      this._env = { configured: false };
      page.innerHTML = `<div class="empty-state">
        <div class="icon">⚠</div>
        <div class="title">读取启动环境失败</div>
        <div class="desc">${esc2(errText(e))}</div>
        <button class="btn" onclick="Launch.load()">重试</button>
      </div>`;
      return;
    }

    // I5：模组清单（失败降级为空，不影响启动页其它功能）
    try { this._mods = await API.mods(tok.signal); }
    catch (e) { this._mods = { configured: false, mods: [], default_mod: null }; }
    if (!App.loadAlive(tok)) return;

    // ★ 2026-10-14：顶部启动条与页面同源刷新（控件本体在 menubar 里，全局常驻）
    this._renderGlobalBar();

    // 换新标签前先收起上一次的隐藏会话，避免堆积
    await this._closeTab();
    this._groups = [];
    this._tomlError = "";
    this._savedArgs = (this._env && this._env.launch_arguments) || "";

    if (this._env && this._env.configured) {
      try {
        await this._openTab();
      } catch (e) {
        this._tomlError = errText(e);
      }
    }
    this.render();
  },

  /** 离开「启动」页 / 关窗：若参数有改动先落盘，再关掉隐藏 tab。 */
  close() {
    const dirty = this._readArgs() !== this._savedArgs;
    const done = () => this._closeTab();
    if (dirty && this._tabId != null) {
      this.saveArgs().then(done, done);
    } else {
      done();
    }
  },

  async _closeTab() {
    if (this._tabId == null) return;
    const id = this._tabId;
    this._tabId = null;
    try { await API.closeTab(id); } catch (e) { /* 忽略 */ }
  },

  /** 全局 d2rloader.toml 的路径（由 /api/launch 的 game_dir 反推）。 */
  _tomlPath() {
    const game = (this._env && this._env.game_dir) || "";
    if (!game) return "";
    const sep = game.indexOf("\\") >= 0 ? "\\" : "/";
    const base = game.replace(/[\\/]+$/, "");
    return base + sep + "d2rloader" + sep + "config" + sep + "d2rloader.toml";
  },

  /** 打开隐藏 tab（复用 /api/open，拿到 TOML 行模型；不进 App.tabs / 标签栏）。 */
  async _openTab() {
    const path = this._tomlPath();
    if (!path) throw new Error("尚未配置游戏目录");
    const r = await API.open(path, "global");
    this._tabId = r.tab_id;
    this._groups = (r.data && r.data.groups) || [];
    return r;
  },

  // ---------- 渲染 ----------

  render() {
    const page = document.getElementById("page-launch");
    if (!page) return;
    const env = this._env || {};

    if (!env.configured) {
      page.innerHTML = `
        <div class="empty-state">
          <div class="icon">🎮</div>
          <div class="title">未配置游戏目录</div>
          <div class="desc">在设置里填「游戏目录」后，这里可以配启动参数、改 d2rloader.toml、一键启动 D2RLoader.exe</div>
          <button class="btn primary" onclick="Settings.open()">打开设置</button>
        </div>`;
      return;
    }

    const sep = env.game_dir.indexOf("\\") >= 0 ? "\\" : "/";
    const tomlPath = (env.game_dir || "").replace(/[\\/]+$/, "") + sep +
      "d2rloader" + sep + "config" + sep + "d2rloader.toml";
    // ★ 2026-10-14：canLaunch / running 的计算与按钮标题都挪进了
    //   `_renderGlobalBar()`（控件本体已上移到顶部栏，见 index.html）。

    // ★ 2026-10-31（UI 审核 #39 工具条统一）：本页原来**没有工具条**，
    //   搜索框埋在「d2rloader.toml 设置」卡片内部，页面第一块是纯说明卡
    //   （整张卡只说"切换入口在顶部栏右侧"）—— 等于首屏第一行就浪费掉一整块。
    //   现在：搜索上提到页面级工具条（id 不变，渲染链路不受影响）、
    //   说明卡删除、写入目标改成工具条右侧的路径 chip（悬停看全文与用途）。
    //   ⚠ 这里**不放 primary**：本页的终点动作「启动游戏」在顶部栏，全站唯一。
    page.innerHTML = `
      <div class="toolbar toolbar-launch">
        <div class="search-box">
          ${icon("search")}
          <input type="text" id="launch-toml-search"
                 placeholder="搜索设置项（key / 注释 / 值）…">
        </div>
        <div class="spacer"></div>
        <span class="scope-chip" title="本页的改动都写入这个文件：default_mod、launch_arguments 以及下面各 [节] 的键（只改对应行，注释与键序不动）。切换默认模组用顶部栏右侧的下拉。${esc2(tomlPath)}"
              >写入 ${esc2(basename(tomlPath))}</span>
      </div>
      <div class="scroll-area">
        <div class="card">
          <div class="card-head">
            <div class="card-title">启动参数（launch_arguments）</div>
          </div>
          <div class="card-note dim">
            D2RLoader 启动 D2R 时附带的额外参数。勾选与文本框双向同步成同一个字符串。<br>
            <b>当前 D2RLoader 版本只认全局值</b>：写入
            <code>${esc2(tomlPath)}</code>（改值只动该行，注释与键序一字不动）。
          </div>
          <div class="launch-presets" id="launch-presets">
            ${this._presetGroup("run", "显示与运行", "随时可撤，不影响存档")}
            ${this._presetGroup("reset", "重置与固定", "会改变存档 / 世界生成，开之前先看清")}
          </div>
          <div class="launch-args-row">
            <input type="text" id="launch-args" class="launch-args-input"
              placeholder="例如 -w -ns" value="${esc2(this._savedArgs)}">
            <button class="btn" id="btn-save-args">保存参数</button>
          </div>
          <div class="launch-seed-row" id="launch-seed-wrap" style="display:none">
            <label for="launch-seed">种子值</label>
            <input type="text" id="launch-seed" placeholder="例如 446413409">
            <!-- ★ 2026-10-22（用户要求：种子加个可保存收藏）：
                 收藏存进**设置**（不进 d2rloader.toml）—— 它是管理器的便利清单，
                 不该被「版本档案 / 快照」当成游戏配置一起打包还原。 -->
            <button class="btn sm" id="btn-seed-fav" type="button"
                    title="把当前种子存进收藏（可随时从右边下拉里选）">收藏</button>
            <select id="launch-seed-fav" class="launch-seed-fav"
                    title="选一个收藏过的种子"></select>
            <button class="btn-icon" id="btn-seed-unfav" type="button"
                    title="删除当前选中的收藏">${icon("trash")}</button>
          </div>
        </div>

        <div class="card">
          <div class="card-head">
            <div class="card-title">d2rloader.toml 设置（全局）</div>
            <span class="card-note dim">按 [节] 折叠 · 布尔项用开关 · 每项下方是文件里的原注释</span>
          </div>
          ${this._tomlError
            ? `<div class="notice warn"><div class="notice-title">读不到 d2rloader.toml</div>
                 <div class="notice-body">${esc2(this._tomlError)}</div>
                 <div class="notice-hint">路径：<code>${esc2(tomlPath)}</code></div></div>`
            : ""}
          <div id="launch-toml-view"></div>
        </div>
      </div>`;

    // ★ 2026-10-14：按钮标题/可用性由 `_renderGlobalBar()` 统一管（控件在顶部栏）。
    this.bind();
    this.renderToml();
    this.syncPresets();
  },

  /**
   * 关闭游戏进程（2026-10-11）。
   *
   * 流程与「启动」对称：确认 → 执行 → 反馈 → `load()` 刷新状态。
   * 三处防呆：
   *   ① 二次确认框把**不可逆**说清楚（未保存进度会丢），取消就什么都不做；
   *   ② 执行期间按钮禁用，防重复点击（重复杀进程没有意义，只会刷屏）；
   *   ③ 结束后一定 `load()` —— 状态芯片与按钮可用性都依赖它重新算。
   */
  async closeFlow() {
    const btn = document.getElementById("btn-close-game");
    if (btn && btn.disabled) return;
    const env = await API.getLaunch();
    // 把**具体是哪个进程**摆出来（用户能对上自己眼前的窗口）
    const which = env && env.game_running ? "D2R.exe"
                : (env && env.loader_running ? "D2RLoader.exe" : "游戏进程");
    const okGo = await confirmDialog("确认关闭游戏",
      `即将<b>强制结束</b> <code>${esc2(which)}</code> 进程。
       <br><br><b>风险</b>：进程会被直接终止，<b>未保存的进度 / 存档会丢失</b>，
       且无法撤销。已保存的存档不受影响。
       <br><br>确定要继续吗？`);
    if (!okGo) return;                    // 取消 = 什么都不做
    if (btn) { btn.disabled = true; btn.textContent = "正在关闭…"; }
    try {
      const r = await API.closeGame(true);
      if (r.ok && (r.killed || []).length) {
        toast(`已关闭 ${r.killed.length} 个进程：`
              + r.killed.map(k => `${k.name}(${k.pid})`).join("、"), "ok");
      } else if (r.ok) {
        toast(r.reason || "游戏本来就没有在运行", "ok");
      } else {
        // 失败要把**原因**说出来，不能只说「失败」
        const why = (r.failed || []).map(f => `${f.name}(${f.pid})：${f.reason}`)
          .join("；");
        toast("关闭失败：" + (why || r.reason || "未知原因"), "error");
      }
    } catch (e) {
      toast("关闭游戏失败：" + errText(e), "error");
    } finally {
      // ★ 2026-10-14：控件在顶部栏（任何页面都能点），所以**状态必须全量同步**；
      //   但启动页自身的重渲染只在**真的在启动页**时做 —— 否则会在别的页面底下
      //   偷偷重开隐藏 toml 会话，白费请求。
      await this.syncGlobalBar();
      if (window.App && App.currentPage === "launch") await this.load();
    }
  },

  /**
   * 状态芯片 HTML。
   *
   * 数据取自 `this._running` / `this._procs`（**当次检测结果**），
   * 不再从 `_env` 里翻旧布尔 —— 老实现两处都从 `_env` 读，`_env` 一过期
   * 芯片就跟着过期，而轮询又因为 `_lastRunning` 去重不再刷新（见上）。
   *
   * 芯片带 PID：用户拿任务管理器一对就知道该不该关；点一下等于手动重测。
   */
  _statusHtml(env) {
    env = env || {};
    // 已退出但还留在进程快照里的同名条目（线程 0）—— 不参与判断，
    // 只在提示里说一声，免得用户看任务管理器对不上时无从下手。
    const ghosts = this._ghosts || [];
    const ghostTip = ghosts.length
      ? `（另有 ${ghosts.length} 个已退出的残留进程 ${ghosts.map(
          g => `PID ${g.pid}`).join("、")}，已忽略）` : "";
    const btn = `data-role="recheck" title="点一下立即重新检测${ghostTip}"`;
    // ★ 顺序很讲究：**先判「在跑」，再判「找不到 exe」**。
    //   `_env` 是异步拉的（/api/launch），首屏那一刻 exe_exists 还是 undefined，
    //   老顺序会先命中「找不到 D2RLoader.exe」，把真实的「正在运行」盖掉 ——
    //   玩家看到的是「明明开着游戏却说找不到 exe」。
    if (this._running) {
      const list = this._procs || [];
      const p = list[0] || {};
      const who = p.name ? (p.name + (p.pid ? ` · PID ${p.pid}` : "")) : "游戏进程";
      const more = list.length > 1 ? `（等 ${list.length} 个）` : "";
      return `<span class="chip warn" ${btn}>已在运行（${esc2(who)}${more}）</span>`;
    }
    if (env.exe_exists === false) {
      return `<span class="chip warn" ${btn}>找不到 D2RLoader.exe</span>`;
    }
    return `<span class="chip ok" ${btn}>就绪</span>`;
  },

  // ---------- I5：默认模组（default_mod，全局） ----------

  /** 下拉选项 HTML：`（不启用模组）` + `Mods\` 下全部目录（value 只放模组名，无路径）。 */
  _modOptions() {
    const d = this._mods || {};
    const cur = d.default_mod || "";
    const mods = d.mods || [];
    const opts = [`<option value=""${cur === "" ? " selected" : ""}>（不启用模组）</option>`];
    let hasCur = false;
    mods.forEach(m => {
      if (m.name === cur) hasCur = true;
      opts.push(`<option value="${esc2(m.name)}"${m.name === cur ? " selected" : ""}>` +
        `${esc2(m.name)}${m.has_scope ? " · 有独立配置" : ""}</option>`);
    });
    // 当前 default_mod 指向的目录已不在 Mods\ 下：保留一项，避免下拉显示与实际不符
    if (cur && !hasCur) {
      opts.splice(1, 0,
        `<option value="${esc2(cur)}" selected>${esc2(cur)}（目录不存在？）</option>`);
    }
    return opts.join("");
  },

  /** 写入全局 default_mod；若该模组有独立配置则联动切换侧栏作用范围。 */
  async setMod(mod) {
    try {
      const r = await API.setDefaultMod(mod || "");
      this._mods = this._mods || { mods: [] };
      this._mods.default_mod = r.new || "";
      toast(mod ? `默认模组已设为「${mod}」` : "已取消默认模组（default_mod 已清空）", "ok");
      // ★ 2026-11-08：默认模组 = D2RLoader 真正加载的 mod，模组页的「主 mod」
      //   会跟着切（后端同步）。切了就提示一句，并把模组页刷成新的那份账本，
      //   否则玩家会看到「已部署」的旧状态、点部署什么都不发生。
      const mw = r && r.modwall;
      if (mw && mw.main) {
        if (mw.switched_from && mw.from_files) {
          toast(`叠加目标已跟着切到「${mw.main}」（旧主 mod「${mw.switched_from}」`
                + `还留着 ${mw.from_files} 个叠加文件）`, "warn");
        }
        if (window.Mods && App.currentPage === "mods") Mods.load();
        if (window.PD && document.getElementById("pd-mods-body")) PD.loadMods();
      }
      const m = mod ? (this._mods.mods || []).find(x => x.name === mod) : null;
      if (m && m.has_scope && m.scope_key && m.scope_key !== (window.App && App.currentScope)) {
        await window.switchScope(m.scope_key);   // ★ 联动：切到该模组的作用范围
        return;                                  // switchScope → refreshCurrentPage → Launch.load() 重渲染
      }
      const sel = document.getElementById("launch-mod");
      if (sel) sel.value = this._mods.default_mod || "";
      // 全局 toml 已被直接改写 → 旧隐藏 tab 是陈旧行模型，必须重开后再渲染。
      // ★ 2026-10-14：控件上移到顶部栏后，**任何页面**都能改 default_mod；
      //   只有真在启动页才需要重开隐藏 toml 会话 —— 否则会在别的页面底下
      //   偷偷开一个隐藏 tab 且没人用它（离开启动页时才开/关，见 switchPage）。
      if (window.App && App.currentPage === "launch") {
        await this._closeTab();
        try { await this._openTab(); } catch (e) { /* 结构视图降级 */ }
        this.renderToml();
      }
    } catch (e) {
      toast("设置默认模组失败：" + errText(e), "error");
      const sel = document.getElementById("launch-mod");
      if (sel) sel.value = (this._mods && this._mods.default_mod) || "";  // 回滚下拉显示
    }
  },

  /** 结构化视图：按 [节] 折叠、搜索过滤、布尔开关、显示原注释。 */
  renderToml() {
    const box = document.getElementById("launch-toml-view");
    if (!box) return;
    const q = (document.getElementById("launch-toml-search") || {}).value || "";
    const query = q.trim().toLowerCase();
    const groups = this._groups || [];

    if (!groups.length) {
      if (this._tomlError) return;                 // 上面已经给出错误提示
      box.innerHTML = `<div class="empty-state sm">
        <div class="title">没有可显示的设置项</div>
        <div class="desc">文件里没有可编辑的 [节] 内容。</div></div>`;
      return;
    }

    let html = "";
    let shown = 0;
    groups.forEach((g, gi) => {
      const entries = (g.entries || []).filter(e => {
        if (!query) return true;
        const hay = [e.key, e.comment, e.value, e.inline]
          .map(x => String(x == null ? "" : x)).join(" ").toLowerCase();
        return hay.indexOf(query) >= 0;
      });
      if (!entries.length) return;
      shown += entries.length;
      html += `
        <div class="group-section" data-group-index="${gi}">
          <div class="group-header" onclick="Editor.toggleGroup(this)">
            <span class="arrow">▼</span>
            <span class="gname">${esc2(g.section || "(文件开头)")}</span>
            <span class="count">${entries.length} 项</span>
          </div>
          <div class="group-entries">
            ${entries.map(e => this.renderEntry(e)).join("")}
          </div>
        </div>`;
    });

    box.innerHTML = shown
      ? html
      : `<div class="empty-state sm"><div class="title">没有匹配的设置项</div>
         <div class="desc">换个关键词试试（可搜 key、注释或值）。</div></div>`;
  },

  renderEntry(e) {
    const isBool = e.vtype === "bool";
    const on = ["true", "yes", "on"].includes(String(e.value).toLowerCase());
    const commentHtml = e.comment
      ? `<div class="entry-comment">${esc2(e.comment)}</div>` : "";
    let control;
    if (isBool) {
      // 开关：点击 → 无损写一项（只传 int 下标，无路径进内联属性）
      // ⚠ 第二个参数必须是**带引号的字符串字面量**：/api/tab/{id}/update 的
      //    value 契约是 str（UpdateReq.value: Optional[str]），传裸 true/false
      //    会被 Pydantic 判 422 string_type，开关全部保存失败（第 7 轮实测）。
      const next = on ? "false" : "true";
      control = `<div class="switch ${on ? "on" : ""}" title="点击切换"
          onclick="Launch.setEntry(${e.idx}, '${next}')">
          <div class="knob"></div></div>`;
    } else {
      control = `<input class="toml-input" value="${esc2(e.value)}"
          onchange="Launch.setEntry(${e.idx}, this.value)">`;
    }
    const rowCls = isBool ? (on ? " bool-on" : " bool-off") : "";
    return `<div class="entry-card${rowCls}" data-idx="${e.idx}">
      ${commentHtml}
      <div class="entry-row">
        <span class="entry-key">${esc2(e.key)}</span>
        <span class="entry-controls">${control}</span>
      </div>
    </div>`;
  },

  // ---------- 结构化视图：无损写一项 ----------

  /** 改一项 → 只走行模型 update + save（注释 / 缩进 / 键序不动）。 */
  async setEntry(idx, value) {
    if (this._tabId == null) { toast("尚未打开 d2rloader.toml", "warn"); return; }
    // 契约守卫：后端 value 必须是字符串。内联事件理论上只会传字符串，
    // 但布尔/数字/undefined 一旦漏进来就是 422，这里统一归一化兜底。
    value = (value === null || value === undefined) ? "" : String(value);
    try {
      const r = await API.updateEntry(this._tabId, idx, value);
      this._groups = (r.data && r.data.groups) || this._groups;
      await API.save(this._tabId);
      // 若改的是 launch_arguments，同步参数区文本框
      if (this._entryKey(idx) === "launch_arguments" && this._inD2RLoaderSection(idx)) {
        this._savedArgs = this._entryValue(idx);
        const el = document.getElementById("launch-args");
        if (el) el.value = this._savedArgs;
        this.syncPresets();
      }
      this.renderToml();
      toast("已保存该项（注释与顺序未动）", "ok");
    } catch (e) {
      // 失败：从服务端重新取回数据，界面回到真实状态
      toast("保存失败：" + errText(e), "error");
      try {
        const t = await API.getTab(this._tabId);
        this._groups = (t.data && t.data.groups) || this._groups;
        this.renderToml();
      } catch (e2) { /* 忽略二次失败 */ }
    }
  },

  _findEntry(idx) {
    for (const g of (this._groups || [])) {
      for (const e of (g.entries || [])) {
        if (e.idx === idx) return { group: g, entry: e };
      }
    }
    return null;
  },
  _entryKey(idx) { const f = this._findEntry(idx); return f ? f.entry.key : ""; },
  _entryValue(idx) { const f = this._findEntry(idx); return f ? String(f.entry.value) : ""; },
  _inD2RLoaderSection(idx) {
    const f = this._findEntry(idx);
    return !!(f && f.group.section === "[d2rloader]");
  },

  /** 精确定位 [d2rloader] 段里的 launch_arguments（[d2rloader.plugins] 是另一个段）。 */
  _findLaunchEntry() {
    const g = (this._groups || []).find(x => x.section === "[d2rloader]");
    if (!g) return null;
    const entry = (g.entries || []).find(e => e.key === "launch_arguments");
    return entry ? { group: g, entry } : null;
  },

  /** 无 launch_arguments 时插入到 [d2rloader] 段首（无该段则追加到文件末尾）。 */
  _insertIndexForLaunch() {
    const g = (this._groups || []).find(x => x.section === "[d2rloader]");
    if (g) return g.start_idx + 1;
    let last = 0;
    (this._groups || []).forEach(x => (x.entries || []).forEach(e => {
      if (e.idx > last) last = e.idx;
    }));
    return last + 1;
  },

  // ---------- 参数区：文本 ↔ 勾选双向同步 ----------

  _readArgs() {
    const el = document.getElementById("launch-args");
    return el ? el.value : "";
  },
  _writeArgs(v) {
    const el = document.getElementById("launch-args");
    if (el) el.value = v;
  },
  _tokens(s) {
    const t = String(s == null ? "" : s).trim();
    return t ? t.split(/\s+/) : [];
  },

  /** 勾/去勾某预置：只增删对应 flag token，不动其它 token 的顺序与内容。 */
  applyPreset(id, checked) {
    const p = LAUNCH_PRESETS.find(x => x.id === id);
    if (!p) return;
    let tk = this._tokens(this._readArgs());

    if (p.hasValue || p.value) {
      const i = tk.indexOf(p.flag);
      if (checked) {
        if (i < 0) {
          // 固定值参数（-locale ENUS）不用问输入框；可填值的（-seed）才读它
          let v = p.value || "";
          if (!v) {
            const si = document.getElementById("launch-seed");
            v = (si ? si.value.trim() : "") || "0";
            if (si) si.value = v;
          }
          tk.push(p.flag);
          tk.push(v);
        }
      } else if (i >= 0) {
        const remove = [i];
        if (i + 1 < tk.length && !tk[i + 1].startsWith("-")) remove.push(i + 1);
        tk = tk.filter((_, k) => remove.indexOf(k) < 0);
      }
    } else {
      const i = tk.indexOf(p.flag);
      if (checked && i < 0) tk.push(p.flag);
      else if (!checked && i >= 0) tk = tk.filter(t => t !== p.flag);
    }

    this._writeArgs(tk.join(" "));
    this.syncPresets();
  },

  /** 手改文本 → 回算各 checkbox 的勾选态与种子输入框。 */
  /**
   * 渲染一组启动参数复选框（2026-10-31，UI 审核 #40）。
   *
   * 为什么不直接 `LAUNCH_PRESETS.map(...)`：7 个参数混排时，
   * 「窗口化」和「重置地图」并排、字号权重完全一样 —— 前者随时可撤、
   * 后者每次都清离线地图进度，性质差得远。按 `group` 分组后每组带一句说明，
   * 破坏性的（`warn: true`）在标签上标黄。
   *
   * ⚠ id 仍是 `preset-<id>`（`syncPresets` / 勾选回调按 id 找），
   *   改的只是外层结构，E2E 与既有逻辑不受影响。
   */
  _presetGroup(group, title, note) {
    const list = LAUNCH_PRESETS.filter(p => (p.group || "run") === group);
    if (!list.length) return "";
    return `<div class="preset-group" data-group="${esc2(group)}">
      <div class="preset-group-head">
        <span class="preset-group-title">${esc2(title)}</span>
        <span class="preset-group-note">${esc2(note)}</span>
      </div>
      <div class="preset-group-body">
        ${list.map(p => `
          <label class="preset-chk${p.warn ? " warn" : ""}"
                 title="${esc2(p.hint ? p.flag + " — " + p.hint : p.flag)}">
            <input type="checkbox" id="preset-${p.id}">
            <span>${esc2(p.label)}</span>
            <code>${esc2(p.flag)}${p.hasValue ? " &lt;值&gt;" : (p.value ? " " + esc2(p.value) : "")}</code>
          </label>`).join("")}
      </div>
    </div>`;
  },

  syncPresets() {
    const tk = this._tokens(this._readArgs());
    LAUNCH_PRESETS.forEach(p => {
      const cb = document.getElementById("preset-" + p.id);
      if (!cb) return;
      const i = tk.indexOf(p.flag);
      cb.checked = i >= 0;
      if (p.hasValue) {
        const wrap = document.getElementById("launch-seed-wrap");
        if (wrap) wrap.style.display = i >= 0 ? "flex" : "none";
        const si = document.getElementById("launch-seed");
        if (si && i >= 0) {
          si.value = (i + 1 < tk.length && !tk[i + 1].startsWith("-")) ? tk[i + 1] : "";
        }
        if (si && i < 0) si.value = "";
      }
    });
  },

  /** 种子输入框改动 → 原地替换 -seed 后面的值 token（不改其它 token）。 */
  onSeedInput() {
    const p = LAUNCH_PRESETS.find(x => x.id === "seed");
    const tk = this._tokens(this._readArgs());
    const i = tk.indexOf(p.flag);
    if (i < 0) return;
    const si = document.getElementById("launch-seed");
    const v = si ? si.value.trim() : "";
    if (i + 1 < tk.length && !tk[i + 1].startsWith("-")) tk[i + 1] = v;
    else tk.splice(i + 1, 0, v);
    this._writeArgs(tk.join(" "));
    this.syncPresets();
  },

  // ---------- 种子收藏（2026-10-22）----------

  /** 收藏列表（新的在前）。老设置没有这个键 → 空列表，不猜。 */
  _seedFavs() {
    const v = (window.App && App.settings || {}).seed_favorites;
    return Array.isArray(v) ? v.filter(x => x && x.value) : [];
  },

  /** 刷新下拉：空列表时禁用并显示「还没有收藏」。 */
  _refreshSeedFavs() {
    const sel = document.getElementById("launch-seed-fav");
    const del = document.getElementById("btn-seed-unfav");
    if (!sel) return;
    const favs = this._seedFavs();
    const cur = (document.getElementById("launch-seed") || {}).value?.trim() || "";
    sel.innerHTML = favs.length
      ? favs.map(f => `<option value="${esc2(f.value)}"${
          f.value === cur ? " selected" : ""}>${esc2(f.value)}${
          f.at ? "（" + esc2(String(f.at).slice(5, 10)) + "）" : ""}</option>`).join("")
      : '<option value="">还没有收藏</option>';
    sel.disabled = !favs.length;
    if (del) del.disabled = !favs.length;
  },

  /** 把当前输入框里的种子存进收藏（去重、最多留 20 条、新的在前）。 */
  async saveSeedFav() {
    const inp = document.getElementById("launch-seed");
    const v = (inp && inp.value || "").trim();
    if (!v) { toast("先填一个种子值再收藏", "warn"); return; }
    if (!/^-?\d+$/.test(v)) {
      toast("种子得是整数（例如 446413409）", "warn");
      return;
    }
    const favs = this._seedFavs().filter(f => String(f.value) !== v);
    favs.unshift({ value: v, at: new Date().toISOString().slice(0, 19) });
    const capped = favs.slice(0, 20);
    try {
      await API.saveSettings({ seed_favorites: capped });
      App.settings = Object.assign({}, App.settings || {}, { seed_favorites: capped });
      this._refreshSeedFavs();
      toast(`已收藏种子 ${v}（共 ${capped.length} 条）`, "ok");
    } catch (e) { toast("收藏失败：" + errText(e), "error"); }
  },

  /** 从下拉里选一条 → 填进输入框并同步到启动参数。 */
  applySeedFav(value) {
    const v = (value || "").trim();
    if (!v) return;
    const inp = document.getElementById("launch-seed");
    if (inp) inp.value = v;
    this.onSeedInput();       // 立刻写进 -seed 后面的值（与手输同一套逻辑）
  },

  /** 删除当前选中的那条收藏。 */
  async removeSeedFav() {
    const sel = document.getElementById("launch-seed-fav");
    const v = (sel && sel.value || "").trim();
    if (!v) { toast("先在下拉里选一条要删的收藏", "warn"); return; }
    const left = this._seedFavs().filter(f => String(f.value) !== v);
    try {
      await API.saveSettings({ seed_favorites: left });
      App.settings = Object.assign({}, App.settings || {}, { seed_favorites: left });
      this._refreshSeedFavs();
      toast(`已从收藏里删掉 ${v}`, "ok");
    } catch (e) { toast("删除失败：" + errText(e), "error"); }
  },

  // ---------- 落盘 launch_arguments（全局） ----------

  async saveArgs() {
    const text = this._readArgs();
    try {
      if (this._tabId == null) await this._openTab();
    } catch (e) {
      toast("无法打开 d2rloader.toml：" + errText(e), "error");
      return false;
    }
    const found = this._findLaunchEntry();
    try {
      let r;
      if (found) {
        r = await API.updateEntry(this._tabId, found.entry.idx, text);
      } else {
        r = await API.addEntry(this._tabId, this._insertIndexForLaunch(),
          "launch_arguments", text, "");
      }
      this._groups = (r.data && r.data.groups) || this._groups;
      await API.save(this._tabId);
      this._savedArgs = text;
      this.renderToml();
      toast("已保存启动参数（全局 d2rloader.toml）", "ok");
      return true;
    } catch (e) {
      toast("保存启动参数失败：" + errText(e), "error");
      return false;
    }
  },

  // ---------- 一键启动 ----------

  async launchFlow() {
    const env = this._env || {};
    if (!env.exe_exists) {
      toast("找不到 D2RLoader.exe，无法启动", "warn");
      return;
    }
    // 1) 参数有改动 → 先落盘（loader 读的是已落盘的文件）
    if (this._readArgs() !== this._savedArgs) {
      const ok = await this.saveArgs();
      if (!ok) return;
    }
    // 2) 有未保存标签页 → 提示先保存
    const dirty = Array.from(App.tabs.values()).filter(t => t.modified);
    if (dirty.length) {
      const go = await confirmDialog("有未保存的修改",
        `还有 ${dirty.length} 个标签未保存。先保存再启动？`);
      if (!go) return;
      for (const t of dirty) {
        try {
          await API.save(t.id);
          t.modified = false;
        } catch (e) { toast(`保存「${t.name}」失败：${errText(e)}`, "error"); }
      }
      renderTabList();
      updateStatus();
    }
    // 3) 调后端启动
    try {
      let r = await API.launchGame();
      // ★★ 2026-10-22（用户要求「允许启动第二个游戏」）：
      //   以前已有实例时只弹一句「未重复启动」就完了，双开根本没法从这个按钮走。
      //   现在：**先确认再放行** —— 默认仍然挡住（防误点开一堆），
      //   用户点头后带 force=true 再请求一次。
      if (r && !r.ok && r.running) {
        const go = await confirmDialog("已有游戏在运行",
          "检测到游戏或 loader <b>已在运行</b>。<br><br>"
          + "继续会<b>再开一个实例</b>（双开 / 多开）。<br>"
          + "确定要再启动一个吗？");
        if (!go) {
          this._env = await API.getLaunch();
          this._renderGlobalBar();
          if (window.App && App.currentPage === "launch") this.render();
          return;
        }
        r = await API.launchGame(true);
      }
      if (r && r.ok) {
        toast(r.second
          ? `已再启动一个实例（pid ${r.pid}）`
          : `已启动 D2RLoader.exe（pid ${r.pid}）`, "ok");
        // 刷新环境，反映运行状态
        this._env = await API.getLaunch();
        this._renderGlobalBar();                 // ★ 顶部栏任何页面都可见
        if (window.App && App.currentPage === "launch") this.render();
      } else {
        const reason = (r && r.reason) || "启动失败";
        toast(reason, r && r.running ? "warn" : "error");
        this._env = await API.getLaunch();
        this._renderGlobalBar();
        if (window.App && App.currentPage === "launch") this.render();
      }
    } catch (e) {
      toast("启动失败：" + errText(e), "error");
    }
  },

  // ---------- 全局启动条（2026-10-14：顶部栏常驻，所有页面可用） ----------

  /**
   * 初始化顶部栏的启动控件（`app.init()` 里调用**一次**）。
   *
   * 控件本体是 index.html 里的**静态骨架**（不随页面重渲染）→ 绑定只做一次；
   * 状态由 `syncGlobalBar()` 填充。触发点：init / 每次切页 /
   * 轮询发现运行状态变化 / 手动「刷新」。
   */
  initGlobalBar() {
    document.getElementById("btn-launch")
      ?.addEventListener("click", () => this.launchFlow());
    document.getElementById("btn-close-game")
      ?.addEventListener("click", () => this.closeFlow());
    document.getElementById("btn-refresh-launch")
      ?.addEventListener("click", () => this.refresh());
    // 状态芯片点一下 = 立刻重新检测（用户自助兜底，不必等 8s 轮询）
    const chipEl = document.getElementById("launch-status");
    if (chipEl && !chipEl.dataset.bound) {
      chipEl.dataset.bound = "1";
      chipEl.style.cursor = "pointer";
      chipEl.addEventListener("click", () => this.forceCheck());
    }
    const modSel = document.getElementById("launch-mod");
    if (modSel) {
      modSel.addEventListener("change", () => this.setMod(modSel.value));
      // ★ 模组清单**懒刷新**：点开下拉的瞬间才拉一次 /api/mods。
      //   为什么不在每次切页时拉：切页很频繁，两次请求 × 次数在虚拟时钟下
      //   会被放大（实测把 E2E 沙盒段从 ~11s 拖到 ~130s）；而用户真正需要
      //   清单新鲜的时机就是「打开下拉」那一刻，此时拉取必然最新。
      //   mousedown（鼠标）与 focus（键盘 Tab）都会触发，内部有去重。
      modSel.addEventListener("mousedown", () => this.refreshMods());
      modSel.addEventListener("focus", () => this.refreshMods());
    }
    return this.syncGlobalBar();
  },

  /** 拉一次模组清单并刷新下拉选项（去重：500ms 内的重复触发只发一次请求）。 */
  async refreshMods() {
    const now = Date.now();
    if (this._modsFetching ||
        (now - (this._modsFetchedAt || 0)) < 500) return;
    this._modsFetching = true;
    this._modsFetchedAt = now;
    try {
      this._mods = await API.mods();
      this._renderGlobalBar();
    } catch (e) { /* 拉不到就沿用旧清单，不打断用户 */ }
    finally { this._modsFetching = false; }
  },

  /**
   * 全量同步顶部栏：状态芯片 + 三个按钮的可用性/标题 + 模组下拉选项。
   * 两次请求（/api/launch、/api/mods）。切页与「刷新」时调用。
   */
  async syncGlobalBar() {
    if (!document.getElementById("global-launch")) return;
    try { this._env = await API.getLaunch(); }
    catch (e) { this._env = { configured: false }; }
    try { this._mods = await API.mods(); }
    catch (e) { this._mods = { configured: false, mods: [], default_mod: null }; }
    const env = this._env || {};
    // 状态只从**这一次**拿到的 env 推（同一次进程快照算出来的 loader/game），
    // 渲染与去重键同时更新 —— 别让"键已变、界面没变"有发生的窗口。
    this._running = !!(env.loader_running || env.game_running);
    this._procs = Array.isArray(env.processes) ? env.processes : [];
    this._ghosts = Array.isArray(env.ghosts) ? env.ghosts : [];
    this._lastRunning = this._running;
    this._renderGlobalBar();
  },

  /**
   * 轮询回调（每 8s，由 app.js 的 pollGameRunning 调用）。
   *
   * ★★★ 2026-11-01（用户报「进程没了，启动条还显示已运行」）：
   *
   * 老实现是这样去重的：
   * ```js
   * syncGlobalRunning(running) {
   *   if (running === this._lastRunning) return;   // 去重键
   *   this._lastRunning = running;                 // ← 先写键
   *   this.syncGlobalBar();                        // ← 再去发两个请求重新渲染
   * }
   * ```
   * 问题在于**键在动作开始时就变了，而界面要等两个请求回来才变**。
   * 只要有一次 `syncGlobalBar()` 没成功（后端正忙/请求超时/页面切后台被节流），
   * 就会出现「`_lastRunning` 已经是 false，芯片还停在『已运行』」——
   * 之后每一次轮询都判定「没变化」直接 return，**永远补不回来**，
   * 只能靠用户点「刷新」或切页面。用户看到的正是这个。
   *
   * 现在：芯片/按钮由**当次轮询的结果**直接驱动（单请求、零额外开销），
   * 渲染完才记 `_lastRunning`；失败就下一跳重试，不存在「键变界面没变」的窗口。
   *
   * @param {boolean} running  `/api/game/running` 的 running
   * @param {Array}   procs    `/api/game/running` 的 processes（[{pid,name}]）
   */
  syncGlobalRunning(running, procs, ghosts) {
    this.applyRunning(!!running, Array.isArray(procs) ? procs : [],
                      Array.isArray(ghosts) ? ghosts : []);
  },

  /**
   * 用**一次检测结果**刷新状态芯片与按钮可用性（不发请求）。
   * 这是「运行状态」的唯一渲染入口 —— 去重键和显示永远同源，不会再出现
   * 「键说没跑、界面说在跑」这种自相矛盾。
   */
  applyRunning(running, procs, ghosts) {
    this._running = !!running;
    this._procs = procs || [];
    if (ghosts !== undefined) this._ghosts = ghosts || [];
    const env = this._env || {};
    const chip = document.getElementById("launch-status");
    if (chip) chip.innerHTML = this._statusHtml(env);

    const b = document.getElementById("btn-launch");
    if (b) {
      b.disabled = !env.exe_exists;
      b.title = !env.exe_exists ? "找不到 D2RLoader.exe，无法启动"
        : (this._running ? "检测到已在运行，点击只会提示、不会重复启动"
                         : "以游戏目录为工作目录启动 D2RLoader.exe");
    }
    const c = document.getElementById("btn-close-game");
    if (c) {
      c.disabled = !this._running;
      c.title = this._running ? "强制结束游戏进程（未保存的进度会丢失）"
                              : "游戏当前没有运行，无需关闭";
    }
    this._lastRunning = this._running;   // 渲染完再记，顺序不能反
  },

  /** 检测连续失败时把芯片标成「状态未知」，别让旧状态冒充事实。 */
  markUnknown(reason) {
    const chip = document.getElementById("launch-status");
    if (chip) {
      chip.innerHTML = '<span class="chip warn" title="' + esc2(reason || "") +
        '（点一下重试）">状态未知（检测失败）</span>';
    }
    this._lastRunning = null;            // null ≠ true/false → 下次一定重新渲染
  },

  /** 芯片点一下：立刻重新检测一次（用户自助兜底，不用等 8s）。 */
  async forceCheck() {
    try {
      const r = await API.gameRunning();
      this.applyRunning(!!r.running, r.processes || [], r.ghosts || []);
    } catch (e) {
      this.markUnknown(errText(e));
    }
  },

  /** 顶部栏「刷新」：全量同步；若正在启动页，顺带把页面也重载。 */
  async refresh() {
    await this.syncGlobalBar();
    if (window.App && App.currentPage === "launch") await this.load();
  },

  /** 把当前 env/mods 渲染进顶部栏（不发请求；数据来自 _env/_mods）。 */
  _renderGlobalBar() {
    const env = this._env || {};
    const chip = document.getElementById("launch-status");
    if (chip) chip.innerHTML = this._statusHtml(env);

    // 状态的唯一来源是 applyRunning/syncGlobalBar 写下的 this._running，
    // 不再从可能过期的 _env 里重新推导（那就是"芯片过期而按钮新鲜"的来历）
    const running = !!this._running;
    const b = document.getElementById("btn-launch");
    if (b) {
      b.disabled = !env.exe_exists;
      b.title = !env.exe_exists ? "找不到 D2RLoader.exe，无法启动"
        : (running ? "检测到已在运行，点击只会提示、不会重复启动"
                   : "以游戏目录为工作目录启动 D2RLoader.exe");
    }
    const c = document.getElementById("btn-close-game");
    if (c) {
      // 游戏**没在跑时禁用** —— 没有可关的东西就别给人点（2026-10-11 的原规则）
      c.disabled = !running;
      c.title = running ? "强制结束游戏进程（未保存的进度会丢失）"
                        : "游戏当前没有运行，无需关闭";
    }

    const sel = document.getElementById("launch-mod");
    if (sel) {
      // ★★ 2026-10-15 修复（用户反馈问题 2：「选了模组，下次打开没记住」）。
      //
      // 根因：这里原来把**重画前的 DOM 值**当成准 ——
      //     const cur = sel.value;
      //     sel.innerHTML = this._modOptions();   // 选项里带 `<option ... selected>`
      //     if (keep) sel.value = cur;            // ← 把刚画好的 selected 又覆盖回去
      // 而**应用刚启动时 `#launch-mod` 里一个 option 都没有**（index.html 是空
      // select），`cur` 恒为 `""` → `keep` 恒为 true → 服务端记着的 `default_mod`
      // 被**当场覆盖成「（不启用模组）」**。于是每次打开都像「没记住」。
      //
      // 现在以**服务端值**为唯一准（`setMod()` 成功后也会就地更新 `this._mods`），
      // 不再看 DOM 的旧值 —— 那个值本来就不是事实来源。
      const cur = ((this._mods || {}).default_mod) || "";
      sel.disabled = !env.configured;
      sel.innerHTML = this._modOptions();
      // `_modOptions()` 已给对应项加了 selected；这里再显式赋一次，
      // 顺便覆盖「服务端值不在选项里」的兜底项也能被选中。
      if (Array.from(sel.options).some(o => o.value === cur)) sel.value = cur;
    }
  },

  // ---------- 事件绑定 ----------

  bind() {
    // ★ 2026-10-14：btn-launch / btn-close-game / btn-refresh-launch / launch-mod
    //   的绑定挪进了 `initGlobalBar()` —— 控件本体已在顶部栏（静态骨架，
    //   不随页面重渲染），在这里绑会**每次切到启动页叠加一个监听**。
    document.getElementById("btn-save-args")
      ?.addEventListener("click", () => this.saveArgs());

    const args = document.getElementById("launch-args");
    if (args) {
      args.addEventListener("input", () => {
        this.syncPresets();
        // 手动改动后，未勾选/勾选态已在 syncPresets 里回算
      });
    }

    LAUNCH_PRESETS.forEach(p => {
      const cb = document.getElementById("preset-" + p.id);
      if (cb) {
        cb.addEventListener("change", () => this.applyPreset(p.id, cb.checked));
      }
    });

    const seed = document.getElementById("launch-seed");
    if (seed) {
      seed.addEventListener("input", () => this.onSeedInput());
      seed.addEventListener("change", () => this.onSeedInput());
      // ★ 收藏相关（2026-10-22）
      document.getElementById("btn-seed-fav")
        ?.addEventListener("click", () => this.saveSeedFav());
      document.getElementById("launch-seed-fav")
        ?.addEventListener("change", (e) => this.applySeedFav(e.target.value));
      document.getElementById("btn-seed-unfav")
        ?.addEventListener("click", () => this.removeSeedFav());
      this._refreshSeedFavs();
    }

    const search = document.getElementById("launch-toml-search");
    if (search) search.addEventListener("input", () => this.renderToml());
  },
};

window.Launch = Launch;

// 关窗时尽力收起隐藏 tab（参数有改动则先落盘）。
window.addEventListener("beforeunload", () => {
  try { Launch.close(); } catch (e) { /* 忽略 */ }
});
