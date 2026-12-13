/* =====================================================================
   D2R 启动器 · 玩家模式逻辑（2026-10-31）
   ---------------------------------------------------------------------
   - 单一命名空间 `PD` 挂 window；IIFE 内不新增**顶层**函数/常量，
     不与开发者模式（app.js / editor.js 等）发生任何符号冲突
     （项目铁律：顶层声明重名会静默覆盖，E2E 才会炸）。
   - 数据全部走既有后端端点，本文件不引入新接口：
     /api/launch           启动环境 + 启动/关闭
     /api/mods             模组清单与默认模组（顶栏显示）
     /api/modwall          主 mod + 从 mod：清单/预览/部署/还原（改进项 3）
     /api/plugins          插件清单 + 启停（/api/plugins/toggle）
     /api/player/options   玩家选项声明视图（中文名/控件/现值/行号）
     /api/open + tab/{id}/update + save   配置写回（无损行模型）
     /api/mode             切回开发者模式
     /api/hub/translate    未声明配置的键名机翻兜底（失败退回原文）
   - 皮肤四选一存 localStorage.pd_skin（暗色专注默认）。
   ===================================================================== */
(function () {
  "use strict";

  var q = function (o) {
    var p = new URLSearchParams();
    Object.keys(o || {}).forEach(function (k) {
      if (o[k] !== undefined && o[k] !== null) p.set(k, o[k]);
    });
    var s = p.toString();
    return s ? "?" + s : "";
  };

  var Api = {
    get: async function (url) {
      var r = await fetch(url);
      if (!r.ok) throw await r.json().catch(function () { return {detail: r.statusText}; });
      return r.json();
    },
    post: async function (url, body) {
      var r = await fetch(url, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(body || {}),
      });
      if (!r.ok) throw await r.json().catch(function () { return {detail: r.statusText}; });
      return r.json();
    },
  };

  var esc = function (s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  };
  var errText = function (e) {
    if (!e) return "未知错误";
    return e.detail || e.message || String(e);
  };

  // 启动参数预置表 —— **与 launch.js 的 LAUNCH_PRESETS 同源**（flag 取自
  // D2RMM Custom 1.9.9 的 asar 原文）。玩家模式这边独立成表，不共享代码，
  // 改动时两处一起改（launch.js 里那条注释是权威出处）。
  var PRESETS = [
    {id: "window", group: "run", flag: "-w", label: "窗口化启动",
     desc: "不占满整个屏幕，方便切出去查攻略"},
    {id: "txt", group: "run", flag: "-txt", label: "使用 txt 数据文件",
     desc: "读盘更快，但游戏更新后可能要重新提取，否则可能崩溃", warn: true},
    {id: "noSound", group: "run", flag: "-ns", label: "无声音",
     desc: "深夜游玩不想吵到别人时再开"},
    {id: "skipIntro", group: "run", flag: "-skiplogovideo", label: "跳过片头动画"},
    // ★ 2026-11-01（用户要求）：开启 mod 语音要带 `-locale ENUS`。
    //   与「固定种子」不同，这个参数的值是**固定的**（p.value），玩家不用填，
    //   勾上就写 `-locale ENUS`，取消就连值一起删掉。
    {id: "locale", group: "run", flag: "-locale", value: "ENUS",
     label: "英语语音（开 mod 配音）",
     desc: "启动时带 -locale ENUS：游戏按英语加载语音，模组自带的配音才会播出来"},
    {id: "resetMaps", group: "reset", flag: "-resetofflinemaps", label: "重置离线地图",
     desc: "每次启动都会清掉离线地图进度，破坏性选项", warn: true},
    {id: "respec", group: "reset", flag: "-enablerespec", label: "允许洗点",
     desc: "开启后才能在游戏里重置技能点"},
    {id: "seed", group: "reset", flag: "-seed", label: "固定随机种子",
     hasValue: true, desc: "固定后每次生成的地图、掉落都一样，方便复现刷图"},
  ];
  var PRESET_FLAGS = PRESETS.map(function (p) { return p.flag; });

  // 预制色板（玩家不该记 RGBA）。顺序：中性 → 暖 → 红蓝 → 绿紫 → 暗色。
  // 与声明里的 colors.* 配合：点一下就是「一定能看见的颜色」。
  var PD_PALETTE = [
    { n: "米白", h: "#EBEBE0" }, { n: "纯白", h: "#FFFFFF" }, { n: "暖白", h: "#FFF6E8" },
    { n: "浅灰", h: "#C8C8BE" }, { n: "淡金", h: "#F2E2A8" }, { n: "青白", h: "#DFFBFF" },
    { n: "暴击金", h: "#FFD645" }, { n: "琥珀", h: "#FFA733" }, { n: "电光黄", h: "#FFF259" },
    { n: "火焰橙", h: "#FF731E" }, { n: "深橙", h: "#E85A00" }, { n: "熔岩红", h: "#C22A12" },
    { n: "血红", h: "#E63535" }, { n: "深红", h: "#A81E1E" }, { n: "冰霜蓝", h: "#73C7FF" },
    { n: "电蓝", h: "#8FD8FF" }, { n: "浅蓝", h: "#BEE3FF" }, { n: "薄荷", h: "#A8F0E0" },
    { n: "毒素绿", h: "#59E64C" }, { n: "翠绿", h: "#2FD98C" }, { n: "酸黄绿", h: "#B6E635" },
    { n: "魔法紫", h: "#B873FF" }, { n: "粉紫", h: "#E08CE8" }, { n: "深紫", h: "#8A5BD6" },
    { n: "纯黑", h: "#0A0A08" }, { n: "深褐", h: "#291C08" }, { n: "暗褐", h: "#291C05" },
    { n: "深灰", h: "#404040" }, { n: "藏青", h: "#10192B" }, { n: "暗紫", h: "#1E1030" }
  ];

  var PD = {
    env: null,           // /api/launch
    modsInfo: null,      // /api/mods
    _scopes: null,       // /api/player/scopes（全局 + 各模组的插件清单）
    _scopeFilter: "",    // 插件页来源筛选 chips 的当前值（"" = 全部）
    _tabs: new Map(),    // path -> {id, data}
    _pendingSaves: {},   // ★ 2026-11-22：防抖队列（path → 改动重放数组）
    _saveTimer: null,    // ★ 防抖定时器
    _argsRaw: "",        // launch_arguments 原文
    _argsIdx: -1,        // launch_arguments 的行号
    _tomlPath: "",       // d2rloader.toml 绝对路径
    _chain: Promise.resolve(),   // 写值串行化（防连点竞态）
    _pollTimer: 0,
    _skin: "focus",
    _saveState: "idle",          // idle / dirty / busy / saved / err
    _saveTarget: "",             // 当前在改哪个文件（状态条 title 里显示）
    _folders: null,              // /api/player/folders
    _lf: null,                   // 过滤器页：服务端那份状态（只读基线）
    _lfDraft: null,              // 过滤器页：本地待保存的改动（null = 无改动）

    // ==================== 工具 ====================
    toast: function (msg, level, ms) {
      // 路径类提示比一句话长，默认 3.6 秒不够看完 —— 允许调用方指定时长
      var box = document.getElementById("pd-toasts");
      var d = document.createElement("div");
      d.className = "pd-toast " + (level || "");
      d.textContent = msg;
      box.appendChild(d);
      setTimeout(function () { d.remove(); }, ms || 3600);
    },
    busy: function () {
      return !!(this.env && (this.env.loader_running || this.env.game_running));
    },

    // ==================== 保存状态（全局一条，顶栏常驻）====================
    /** 用户反馈（2026-10-31）：配置页改完没有任何反馈，「到底存了没」猜不出来。
     *  这里统一成一条状态机，所有写盘路径都经过它：
     *    idle 自动保存（灰） → dirty 有未保存的修改（黄）
     *    → busy 保存中（蓝，脉冲） → saved 已保存 14:23:05（绿，常驻）
     *    → err 保存失败（红，title 里带原因）
     *  状态是**持久**的（不会自己消失），所以随时抬眼都能确认最后一次结果。 */
    setSave: function (state, text, title) {
      this._saveState = state || "idle";
      var chip = document.getElementById("pd-save");
      var lbl = document.getElementById("pd-save-txt");
      if (!chip || !lbl) return;
      chip.classList.remove("busy", "saved", "dirty", "err");
      if (state && state !== "idle") chip.classList.add(state);
      lbl.textContent = text || "自动保存";
      chip.title = (title || "配置改动会自动保存到文件") +
        (this._saveTarget ? "\n文件：" + this._saveTarget : "");
    },
    /** 输入框里刚打的字还没落盘（oninput 触发，onchange 才写）。 */
    markDirty: function (el) {
      if (el && el.classList) el.classList.add("pending");
      if (this._saveState === "busy") return;      // 正在写就别覆盖成 dirty
      var name = (el && (el.dataset.path || "").split(/[\\/]/).pop()) || "";
      this.setSave("dirty", "有未保存的修改",
                   "离开输入框（或按回车）就会立刻保存" + (name ? "；文件：" + name : ""));
    },
    /** 成功落盘后的统一反馈：状态条转绿 + 对应行闪一下。 */
    setSaved: function (rowEl) {
      var d = new Date();
      var hh = ("0" + d.getHours()).slice(-2);
      var mi = ("0" + d.getMinutes()).slice(-2);
      var ss = ("0" + d.getSeconds()).slice(-2);
      this.setSave("saved", "已保存 " + hh + ":" + mi + ":" + ss,
                   "最近一次保存成功的时间");
      if (rowEl) {
        var row = rowEl.closest ? rowEl.closest(".pd-row, .pd-field") : null;
        if (row) {
          row.classList.remove("flash");
          void row.offsetWidth;            // 强制重排，连点也能重新播动画
          row.classList.add("flash");
          setTimeout(function () { row.classList.remove("flash"); }, 1200);
        }
        if (rowEl.classList) rowEl.classList.remove("pending");
      }
    },
    /** 失败：状态条转红，原因写进 title（toast 另外弹一条）。 */
    setSaveFailed: function (e) {
      this.setSave("err", "保存失败", "上次保存没有成功：" + errText(e));
    },

    guardWrite: function () {
      if (this.busy()) {
        this.toast("游戏正在运行：为避免写坏文件，修改功能暂不可用", "warn");
        return false;
      }
      return true;
    },

    // ==================== 常用配置（改进项 5，Q4-C）====================
    /** 侧栏「常用配置」：可增删的配置文件书签。
     *  添加来源两种（用户拍板 C）：① 已装插件的配置文件列表（带中文插件名）
     *  ② 任选其它 toml/json 文件。点条目 → 切到「配置」页并直接打开它。 */
    loadQuick: async function () {
      try { this._quick = await Api.get("/api/player/quick-configs"); }
      catch (e) { this._quick = null; }
      this.renderQuick();
      return this._quick;
    },
    renderQuick: function () {
      var host = document.getElementById("pd-quick-list");
      if (!host) return;
      var items = (this._quick && this._quick.items) || [];
      if (!items.length) {
        host.innerHTML = '<div class="pd-quick-empty">还没有常用的配置，点右上 ＋ 添加</div>';
        return;
      }
      host.innerHTML = items.map(function (it) {
        return '<button class="pd-quick-item' + (it.exists ? "" : " miss") + '"' +
          ' data-path="' + esc(it.path) + '" data-label="' + esc(it.label) + '"' +
          ' data-ctx-path="' + esc(it.path) + '" data-ctx-name="' + esc(it.label) + '"' +
          ' onclick="PD.openQuick(this.dataset.path, this.dataset.label)">' +
          '<span class="lbl">' + esc(it.label) + '</span>' +
          '<span class="x" title="从常用里移除（不删文件）"' +
          ' data-path="' + esc(it.path) + '"' +
          ' onclick="event.stopPropagation();PD.removeQuick(this.dataset.path)">×</span>' +
          '</button>';
      }).join("");
    },
    addQuick: async function () {
      if (!this._quick) await this.loadQuick();
      var avail = (this._quick && this._quick.available) || [];
      var lines = avail.map(function (a, i) {
        return (i + 1) + ". " + a.plugin + "（" + a.config_name + " · " + a.scope + "）";
      }).join("\n");
      var tip = "添加哪个配置文件？（输入序号）\n\n" + (lines || "（没有已装插件的配置文件）") +
        "\n\n—— 也可以直接粘贴一个 .toml / .json 的完整路径";
      var v = window.prompt(tip, "1");
      if (v == null) return;
      var t = (v || "").trim().replace(/^"|"$/g, "");
      var path = "", label = "";
      if (/^\d+$/.test(t)) {
        var a = avail[parseInt(t, 10) - 1];
        if (!a) { this.toast("序号不对", "warn"); return; }
        path = a.path; label = a.plugin;
      } else if (t) {
        path = t; label = t.split(/[\/]/).pop() || t;
      } else {
        return;
      }
      var items = ((this._quick && this._quick.items) || []).map(function (x) {
        return {path: x.path, label: x.label};
      });
      items.push({path: path, label: label});
      try {
        await Api.post("/api/player/quick-configs", {items: items});
        await this.loadQuick();
        this.toast("已加到常用配置：" + label, "ok");
      } catch (e) { this.toast("添加失败：" + errText(e), "err"); }
    },
    removeQuick: async function (path) {
      var items = ((this._quick && this._quick.items) || [])
        .filter(function (x) { return x.path !== path; })
        .map(function (x) { return {path: x.path, label: x.label}; });
      try {
        await Api.post("/api/player/quick-configs", {items: items});
        await this.loadQuick();
        this.toast("已从常用里移除（文件没动）", "ok");
      } catch (e) { this.toast("移除失败：" + errText(e), "err"); }
    },
    /** 打开一个常用配置：切到「配置」页并把这份文件当成当前项。 */
    openQuick: async function (path, label) {
      this._quickInject = {path: path, label: label || ""};
      var nav = document.querySelector('.pd-nav[data-page="config"]');
      if (nav) nav.click();
    },

    // ==================== 打开当前文件夹（全局唯一入口）====================
    /** 玩家模式每个页面对应一个目录，路径一律由后端 `/api/player/folders`
     *  推导（白名单也是后端算的，两边同源），前端只负责「当前页 → 哪个键」。 */
    PAGE_FOLDER: {home: "home", mods: "mods", plugins: "plugins", config: "config",
                  stash: "config", filters: "filters"},   // 仓库与存货的配置就在 config/ 下
    currentPage: function () {
      var cur = document.querySelector(".pd-nav.on");
      return cur ? cur.dataset.page : "home";
    },
    loadFolders: async function () {
      try { this._folders = await Api.get("/api/player/folders"); }
      catch (e) { this._folders = null; }
      this.syncFolderBtn();
      return this._folders;
    },
    /** 按钮文案/可用性跟着当前页面变 —— 同一个按钮，永远指向「你现在这一页」的目录。 */
    syncFolderBtn: function () {
      var btn = document.getElementById("btn-open-folder");
      if (!btn) return;
      var page = this.currentPage();
      var key = this.PAGE_FOLDER[page] || "home";
      var f = (this._folders && this._folders.folders && this._folders.folders[key]) || null;
      var lbl = document.getElementById("pd-open-folder-lbl");
      var names = {home: "配置", mods: "模组", plugins: "插件", config: "配置",
                   stash: "配置", filters: "过滤器"};
      if (lbl) lbl.textContent = "打开" + (names[key] || "当前") + "文件夹";
      if (!f) {
        btn.classList.add("disabled");
        btn.title = (this._folders && this._folders.reason) || "还没有可打开的目录";
        return;
      }
      btn.classList.toggle("disabled", !f.exists);
      btn.title = f.exists
        ? "在资源管理器里打开：" + f.path
        : "目录还不存在：" + f.path + "（放置相关文件后会自动出现）";
    },
    openFolder: async function () {
      var page = this.currentPage();
      var key = this.PAGE_FOLDER[page] || "home";
      if (!this._folders) await this.loadFolders();
      var f = (this._folders && this._folders.folders && this._folders.folders[key]) || null;
      if (!f) { this.toast("还没有可打开的目录：先在启动页选一下游戏目录", "warn"); return; }
      if (!f.exists) { this.toast("目录还不存在：" + f.path, "warn"); return; }
      try {
        var r = await Api.post("/api/reveal", {path: f.path});
        if (r && r.ok === false) this.toast("打不开文件夹：" + (r.error || "未知原因"), "err");
      } catch (e) { this.toast("打不开文件夹：" + errText(e), "err"); }
    },

    // ==================== 启动环境 ====================
    loadEnv: async function () {
      try {
        this.env = await Api.get("/api/launch");
      } catch (e) {
        this.env = null;
      }
      try {
        this.modsInfo = await Api.get("/api/mods");
      } catch (e) { /* 顶栏模组名拿不到就显示占位 */ }
      this.renderTopbar();
      // ★ 2026-12-13：运行状态变了就重算对齐计划。
      //   实测问题（07:30 截图）：游戏关掉后顶栏已显示「游戏未运行」，
      //   整合包页却还挂着「检测到游戏正在运行…请先退出游戏」+ 灰按钮 ——
      //   因为计划是打开页面那一刻算的。这里在状态翻转时静默重算一次，
      //   页面上的结论、按钮、告警就都跟上了。
      var runNow = !!(this.env && (this.env.loader_running || this.env.game_running));
      var alignOn = !!document.querySelector('#pd-align.on');
      if (this._runSeen !== undefined && this._runSeen !== runNow && alignOn) {
        this.loadAlign(true);
      }
      this._runSeen = runNow;
      // 版本号读的是 exe 的 PE 版本资源与 modinfo.json，没必要每 4s 轮询；
      // 首次进来 / 刷新 / 换模组后强制取一次即可（见 init 与 changeDefaultMod）。
      if (!this._envInfo) await this.loadEnvInfo();
      return this.env;
    },
    /** 改进项 2：手动触发一次「自动查找游戏目录」（找不到就给出去开发者模式的建议）。 */
    autoDetect: async function () {
      try {
        var r = await Api.post("/api/player/env/detect", {adopt: true});
        if (r && r.adopted) {
          this.toast("已自动识别游戏目录：" + (r.game_dir || r.path), "ok");
          this._envInfo = null;
          this._tabs.clear();
          await this.loadFolders();
          await this.loadEnvInfo();
          this.loadHome(false);
        } else {
          this.toast("没找到游戏目录：点「选择文件夹…」手动选一下（或把本程序放进游戏文件夹）",
                     "warn");
        }
      } catch (e) {
        this.toast("自动探测失败：" + errText(e), "err");
      }
    },
    /** 改进项 2：游戏 / Loader / 当前模组 三段版本号。 */
    loadEnvInfo: async function () {
      try {
        this._envInfo = await Api.get("/api/player/env");
      } catch (e) {
        this._envInfo = null;
      }
      this.renderVers();
      return this._envInfo;
    },
    renderVers: function () {
      var host = document.getElementById("pd-vers");
      if (!host) return;
      var e = this._envInfo || {};
      var bits = [];
      if (e.d2r_version) bits.push(["游戏", e.d2r_version]);
      if (e.loader_version) bits.push(["Loader", e.loader_version]);
      var m = e.mod || {};
      var modName = m.name || (this.modsInfo && this.modsInfo.default_mod) || "";
      // ★ 2026-12-13（用户要求）：整合包有新版本时，这一段的版本号要能看出来。
      //   规则：1 秒间隔闪烁；点过之后**不再闪**，只留「↑ 新版号」的提示。
      //   "点过"记在 localStorage（按远端版本号记），下次启动不再骚扰。
      var pk = this._packLatest || {};
      var packUp = !!pk.hasUpdate && !!pk.remote;
      if (packUp) {
        var seen = "";
        try { seen = localStorage.getItem("pd-pack-seen") || ""; } catch (err) {}
        bits.push(["模组", m.found ? ("v" + m.version) : (m.path ? "未标注" : "未找到"),
                   packUp && seen !== pk.remote ? "blink" : "hint",
                   packUp ? pk.remote : ""]);
      } else if (modName) {
        bits.push(["模组", m.found ? ("v" + m.version)
                   : (m.path ? "未标注" : "未找到")]);
      }
      if (!bits.length) { host.innerHTML = ""; return; }
      // 2026-12-13：第四段「客户端」——启动器自身版本。
      // 放在最后而不是最前：玩家最常确认的是「游戏/mod 对不对」，
      // 客户端版本是排查时才关心的一段。
      // 有新版时这一段变成可点的按钮（带 ↑ 与强调色），点它打开升级卡片；
      // 没新版就是普通文本，不制造噪音。
      var cv = e.client_version || "";
      var self0 = this;
      var html = bits.map(function (b) {
        if (b[2] === "blink" || b[2] === "hint") {
          // 可点：点一下 = "我看到了"，停闪并记住（同一版本不再闪）
          return '<button class="pd-vb pd-vb-up' +
            (b[2] === "blink" ? " pd-vb-blink" : "") + '" id="pd-ver-pack" ' +
            'title="整合包有新版本 ' + esc(b[3]) + '（当前 ' + esc(b[1]) +
            '）—— 点一下不再闪烁">' +
            '<i>' + esc(b[0]) + '</i>' + esc(b[1]) +
            '<span class="pd-vb-arrow">↑ ' + esc(b[3]) + '</span></button>';
        }
        return '<span class="pd-vb"><i>' + esc(b[0]) + '</i>' + esc(b[1]) + '</span>';
      }).join("");
      if (cv) {
        var up = this._updateInfo && this._updateInfo.newer;
        html += up
          ? '<button class="pd-vb pd-vb-up" id="pd-ver-up" ' +
            'title="客户端有新版本：' + esc(this._updateInfo.remote || "") +
            '（当前 ' + esc(cv) + '）点这里升级">' +
            '<i>客户端</i>' + esc(cv) +
            '<span class="pd-vb-arrow">↑ ' + esc(this._updateInfo.remote || "") + '</span></button>'
          : '<span class="pd-vb"><i>客户端</i>' + esc(cv) + '</span>';
      }
      host.innerHTML = html;
      var upBtn = document.getElementById("pd-ver-up");
      if (upBtn) {
        var self = this;
        upBtn.addEventListener("click", function () { self.showUpdateCard(); });
      }
      var packBtn = document.getElementById("pd-ver-pack");
      if (packBtn) {
        packBtn.addEventListener("click", function () {
          // 只停闪 + 记住，不跳页：玩家可能只是想"知道了"，别打断他手上的事
          this.classList.remove("pd-vb-blink");
          try { localStorage.setItem("pd-pack-seen", self0._packLatest.remote || ""); }
          catch (err) {}
          self0.toast("整合包有新版本 " + (self0._packLatest.remote || "") +
                      "，到「整合包」页点「重新检查」", "info", 6000);
        });
      }
      var titles = [];
      if (e.game_dir) titles.push("游戏目录：" + e.game_dir);
      if (m.path) titles.push("版本来源：" + m.path);
      if (cv) titles.push("客户端版本：" + cv +
        (this._updateRepo ? "（来源：" + this._updateRepo + "）" : ""));
      host.title = titles.join("\n") || "游戏与模组的版本";
    },
    /** 整合包页「当前对齐 / GitHub 最新」那一行。查不到就返回空串（不造噪音）。 */
    packVerLine: function () {
      var pk = this._packLatest || {};
      if (!pk.local && !pk.remote) return "";
      var localTxt = pk.local || "未知";
      if (!pk.ok) {
        // 离线/限流：只说本地，不给"未知最新"这种让人焦虑的话
        return '当前对齐 <b>' + esc(localTxt) + '</b>';
      }
      if (pk.hasUpdate) {
        return '当前对齐 <b>' + esc(localTxt) + '</b> · GitHub 最新 <b class="up">' +
          esc(pk.remote) + '</b>' +
          '（去发布页下载新包，放进 release 目录后点「重新检查」）';
      }
      return '当前对齐 <b>' + esc(localTxt) + '</b> · 已是最新（GitHub ' +
        esc(pk.remote) + '）';
    },
    renderPackVerLine: function () {
      var el = document.getElementById("pd-al-ver");
      if (el) el.innerHTML = this.packVerLine();
    },

    /** 查「GitHub 上最新整合包版本」。静默失败：查不到就不显示任何版本提示。 */
    checkPackLatest: async function () {
      try {
        var r = await Api.get("/api/remote/pack-latest");
        this._packLatest = r;
        this.renderVers();
        this.renderPackVerLine();
      } catch (e) {
        this._packLatest = null;
      }
    },

    // ==================== 客户端自身升级（2026-12-13）====================
    /** 查有没有新版客户端。**静默失败**：查不到就什么都不发生（不打扰玩家）。 */
    checkClientUpdate: async function (force) {
      try {
        var r = await Api.get("/api/client/update-check" + (force ? "?force=true" : ""));
        this._updateInfo = r;
        this._updateRepo = r.repo || "";
        this.renderVers();
        if (r.newer && !this._updateNotified) {
          this._updateNotified = true;
          this.toast("客户端有新版本 " + (r.remote || "") + "，点顶栏版本号可升级",
                     "warn", 9000);
        }
      } catch (e) {
        // 离线 / 仓库没发版 —— 都不该弹错。玩家不关心升级服务通不通。
        this._updateInfo = null;
      }
    },

    /** 升级卡片：插在「启动」页顶部（玩家模式没有 modal，也不该为一个提示造一个）。 */
    showUpdateCard: function () {
      var info = this._updateInfo || {};
      this.goPage("home");
      var host = document.getElementById("pd-home");
      if (!host) return;
      var cur = info.current || (this._envInfo && this._envInfo.client_version) || "未知";
      var remote = info.remote || "";
      var can = !!info.canAutoDownload;
      var notes = (info.notes || "").split("\n").filter(Boolean)
        .map(function (l) { return "<div class='pd-hint-line'>· " + esc(l) + "</div>"; })
        .join("");
      var old = document.getElementById("pd-update-card");
      if (old) old.parentNode.removeChild(old);
      var box = document.createElement("div");
      box.id = "pd-update-card";
      box.className = "pd-card pd-update-card";
      box.innerHTML =
        '<div class="pd-card-head"><div class="pd-card-title">客户端有新版本</div>' +
        '<div class="pd-card-desc">当前 ' + esc(cur) + ' → 最新 ' + esc(remote) + '</div></div>' +
        '<div class="pd-card-body">' +
        (notes || '<div class="pd-hint-line">（这版没有写更新说明）</div>') +
        (can ? '' :
          '<div class="pd-hint-line" style="color:#E8C36B">这版没有提供自动下载（缺下载地址或校验值）。' +
          '请到发布页手动下载。</div>') +
        '<div id="pd-update-prog" class="pd-update-prog" hidden>' +
        '<div class="bar"><i></i></div><div class="txt"></div></div>' +
        '<div class="pd-inline" style="margin-top:10px">' +
        (can ? '<button class="pd-btn primary" id="pd-upd-go">下载并升级</button>' : '') +
        '<button class="pd-btn ghost" id="pd-upd-later">以后再说</button>' +
        '<button class="pd-btn ghost" id="pd-upd-recheck">重新检查</button>' +
        '</div></div>';
      host.insertBefore(box, host.firstChild);
      box.scrollIntoView({ behavior: "smooth", block: "start" });
      var self = this;
      var go = document.getElementById("pd-upd-go");
      if (go) go.addEventListener("click", function () { self.startClientUpdate(); });
      document.getElementById("pd-upd-later").addEventListener("click", function () {
        box.parentNode.removeChild(box);
      });
      document.getElementById("pd-upd-recheck").addEventListener("click", async function () {
        self.toast("正在检查…", "", 3000);
        await self.checkClientUpdate(true);
        self.showUpdateCard();
      });
    },

    /** 下载新 exe（长任务，后端同步跑，前端轮询进度）。 */
    startClientUpdate: async function () {
      var go = document.getElementById("pd-upd-go");
      var prog = document.getElementById("pd-update-prog");
      if (go) { go.disabled = true; go.textContent = "正在下载…"; }
      if (prog) prog.hidden = false;
      var self = this;
      var timer = setInterval(async function () {
        try {
          var p = await Api.get("/api/client/update-progress");
          if (!prog) return;
          var pct = p.total ? Math.round(p.done * 100 / p.total) : 0;
          prog.querySelector("i").style.width = (p.total ? pct : 8) + "%";
          prog.querySelector(".txt").textContent =
            p.total ? (pct + "% · " + self.fmtMB(p.done) + " / " + self.fmtMB(p.total))
                    : ("已下载 " + self.fmtMB(p.done));
        } catch (e) { /* 轮询失败不算错 */ }
      }, 700);
      try {
        var r = await Api.post("/api/client/update-download", {});
        clearInterval(timer);
        if (!r.ok) {
          this.toast("升级失败：" + (r.error || "未知原因"), "err", 9000);
          if (go) { go.disabled = false; go.textContent = "重试下载"; }
          if (prog) prog.hidden = true;
          return;
        }
        if (prog) prog.querySelector("i").style.width = "100%";
        if (prog) prog.querySelector(".txt").textContent = "下载完成，校验通过";
        this.toast("新版本已就绪：关闭启动器再打开就会自动换成新版", "ok", 12000);
        if (go) { go.disabled = true; go.textContent = "已下载（重启生效）"; }
      } catch (e) {
        clearInterval(timer);
        this.toast("升级失败：" + errText(e), "err", 9000);
        if (go) { go.disabled = false; go.textContent = "重试下载"; }
      }
    },

    fmtMB: function (n) {
      var b = Number(n) || 0;
      if (b >= 1024 * 1024) return (b / 1024 / 1024).toFixed(1) + " MB";
      if (b >= 1024) return Math.round(b / 1024) + " KB";
      return b + " B";
    },

    renderTopbar: function () {
      var chip = document.getElementById("pd-status");
      var txt = document.getElementById("pd-status-txt");
      var bLaunch = document.getElementById("btn-launch");
      var bClose = document.getElementById("btn-close-game");
      var running = this.env && (this.env.loader_running || this.env.game_running);
      chip.classList.toggle("run", !!running);
      txt.textContent = running ? "游戏运行中" : (this.env && this.env.configured ? "游戏未运行" : "未配置游戏目录");
      bLaunch.disabled = !!running || !(this.env && this.env.exe_exists);
      bClose.disabled = !running;
      if (this.env && !this.env.configured) bLaunch.title = "请先选游戏目录（启动页最上面）";

      // 顶栏模组下拉（2026-10-31 用户反馈）：原管理器是可切换的，
      // 玩家模式必须是下拉而不是只读文字。数据 = Mods\ 下全部目录，
      // 选中 = default_mod；切换写 d2rloader.toml（游戏运行中禁用，后端有守卫）。
      var sel = document.getElementById("pd-mod-pick");
      if (sel) {
        var mods = (this.modsInfo && this.modsInfo.mods) || [];
        var cur = this.modsInfo && this.modsInfo.default_mod;
        if (mods.length) {
          sel.innerHTML = mods.map(function (m) {
            return '<option value="' + esc(m.name) + '"' +
              (m.name === cur ? " selected" : "") + '>' + esc(m.name) + '</option>';
          }).join("");
        } else {
          sel.innerHTML = '<option value="">' +
            (this.modsInfo && this.modsInfo.configured ? "（Mods 目录为空）" : "（未配置游戏目录）") +
            '</option>';
        }
        sel.disabled = !mods.length || !!running;
        sel.title = running ? "游戏正在运行：关闭游戏后才能切换模组"
                            : "要启动的模组（写入 d2rloader.toml 的 default_mod）";
      }

      // 运行时的只读横幅（首页与配置页都提示）
      var banner = document.getElementById("pd-ro-banner");
      if (running && !banner) {
        var host = document.getElementById("pd-home-body");
        if (host) {
          var d = document.createElement("div");
          d.className = "pd-banner";
          d.id = "pd-ro-banner";
          d.textContent = "游戏正在运行：为避免写坏配置，修改类操作已暂时禁用。关闭游戏后即可修改。";
          host.parentNode.insertBefore(d, host);
        }
      } else if (!running && banner) {
        banner.remove();
      }
    },
    /** 切换默认模组（顶栏下拉）。写 d2rloader.toml 的 default_mod（行级改值）。 */
    changeDefaultMod: async function (mod) {
      if (!this.guardWrite()) { this.renderTopbar(); return; }
      try {
        await Api.post("/api/mods/default", {mod: mod || ""});
        if (this.modsInfo) this.modsInfo.default_mod = mod || null;
        this._envInfo = null;         // 模组换了 → 版本号要重取
        this.loadEnvInfo();
        // default_mod 写在 d2rloader.toml 里：作废首页缓存的 tab，避免旧值
        this._tabs.delete(this.tomlPath());
        this.toast("默认模组已切换为 " + (mod || "（无）"), "ok");
        this.loadEnv();
        // ★ 过滤器跟着模组走：换默认模组后，过滤器页要重新按新模组解析，
        //   「打开当前文件夹」指向的目录也跟着变。
        this._lfMod = "";
        this.loadFolders();
        if (this.currentPage() === "filters") this.loadFilters();
      } catch (e) {
        this.toast("切换模组失败：" + errText(e), "err");
        this.renderTopbar();
      }
    },
    launch: async function () {
      // ★ 2026-11-22：启动游戏读配置 —— 防抖队列里的改动先强制落盘
      if (this.flushPendingSaves) { try { await this.flushPendingSaves(); } catch (e0) {} }
      if (!this.env || !this.env.configured) {
        this.toast("还没有配置游戏目录：请先切到开发者模式完成一次设置", "warn");
        return;
      }
      try {
        var r = await Api.post("/api/launch", {force: false});
        if (r && r.ok === false) this.toast(r.reason || "启动失败", "warn");
        else this.toast("正在启动游戏…", "ok");
        setTimeout(this.loadEnv.bind(this), 1200);
      } catch (e) { this.toast("启动失败：" + errText(e), "err"); }
    },
    closeGame: async function () {
      if (!window.confirm("关闭游戏会丢失未保存的进度，确定要关闭吗？")) return;
      try {
        var r = await Api.post("/api/launch/close", {confirm: true});
        this.toast(r.ok ? "已关闭游戏" : ("关闭失败：" + (r.reason || "未知原因")),
                   r.ok ? "ok" : "err");
        setTimeout(this.loadEnv.bind(this), 800);
      } catch (e) { this.toast("关闭失败：" + errText(e), "err"); }
    },
    poll: function () {
      var self = this;
      clearInterval(this._pollTimer);
      this._pollTimer = setInterval(function () {
        if (document.hidden) return;
        self.loadEnv();
      }, 4000);
    },

    // ==================== 配置写回（无损行模型） ====================
    ensureTab: async function (path) {
      var cur = this._tabs.get(path);
      if (cur) return cur;
      var r = await Api.post("/api/open" + q({path: path}), {});
      var t = {id: r.tab_id, data: r.data};
      this._tabs.set(path, t);
      return t;
    },
    /** 写一个选项值并立即落盘。value 一律传字符串（后端行模型约定：
     *  bool 传 "true"/"false"，数字传原文本，字符串传裸值）。
     *  `el` 可选：传了就在成功后让那一行闪一下（保存反馈落到「哪一行」）。 */
    writeOption: function (path, idx, value, el) {
      var self = this;
      if (!this.guardWrite()) return Promise.resolve(false);
      this.setSave("busy", "待保存…", "改动已记录，稍后自动写入 " + (path || ""));
      this._chain = this._chain.then(async function () {
        try {
          var t = await self.ensureTab(path);
          var payload = {value: String(value)};
          var jp = el && el.dataset ? el.dataset.jpath : "";
          if (jp) {
            try { payload.path = JSON.parse(jp); } catch (e) { payload.path = null; }
          }
          if (!payload.path) payload.idx = idx;      // TOML：按行号
          var r = await Api.post("/api/tab/" + t.id + "/update", payload);
          if (r && r.data) t.data = r.data;   // 同步页面缓存（否则重渲染显示旧值）
          // ★ 2026-11-22（用户要求：实时保存降频）：update 立即进内存，save
          //   进**防抖队列**（1.2s）—— 连续拨开关/改数字只落盘一次；关键节点
          //   （切页/启动游戏/导出导入/关闭页面）由 flushPendingSaves 强制落盘。
          //   pending 按 path 存**改动重放队列**：flush 时若撞 disk_sig 409
          //   （1.2s 窗口内文件被其它入口动过），ensureTab 重建后**重放改动**
          //   再落盘 —— 自愈，用户改动不丢。
          (self._pendingSaves[path] = self._pendingSaves[path] || [])
            .push({idx: idx, value: String(value), jpath: jp || null});
          self._scheduleSave();
          return true;
        } catch (e) {
          self.setSaveFailed(e);
          self.toast("保存失败：" + errText(e), "err");
          throw e;
        }
      }).catch(function () { /* 已 toast，链继续 */
        return false;                       // 让调用方知道没成功（keylist 要回滚）
      });
      return this._chain;
    },

    /** ★ 2026-11-22：防抖写盘 —— 1.2s 内的连续改动合并成一次整份写盘。 */
    _scheduleSave: function () {
      var self = this;
      clearTimeout(this._saveTimer);
      this._saveTimer = setTimeout(function () { self.flushPendingSaves(); }, 1200);
    },

    /** ★ 2026-11-22：强制把所有待保存的 tab 落盘
     *  （切页 / 启动游戏 / 导出导入 / 关闭或切走页面前调用）。
     *  返回 Promise（全部落盘 resolve；首个失败 reject 且**改动放回队列**不丢）。 */
    flushPendingSaves: function () {
      var self = this;
      if (!this._pendingSaves) this._pendingSaves = {};
      clearTimeout(this._saveTimer);
      this._saveTimer = null;
      var paths = Object.keys(this._pendingSaves || {});
      if (!paths.length) return Promise.resolve(true);
      var replays = this._pendingSaves;
      this._pendingSaves = {};
      this.setSave("busy", "保存中…", "写入 " + paths.length + " 个文件的改动");
      this._chain = this._chain.then(async function () {
        var failed = {};
        try {
          for (var i = 0; i < paths.length; i++) {
            var p = paths[i];
            try {
              // ★ ensureTab 拿**最新** tab（409 时后端已重读；缓存里的旧 tab
              //   会一直撞 disk_sig 409 —— 这就是此前"拨开关保存失败"的死循环）
              var t = await self.ensureTab(p);
              // 重放该文件的全部改动（update × n）
              var items = replays[p] || [];
              for (var k = 0; k < items.length; k++) {
                var it = items[k];
                var payload = {value: it.value};
                if (it.jpath) {
                  try { payload.path = JSON.parse(it.jpath); } catch (e1) { payload.path = null; }
                }
                if (!payload.path) payload.idx = it.idx;
                var r = await Api.post("/api/tab/" + t.id + "/update", payload);
                if (r && r.data) t.data = r.data;
              }
              await Api.post("/api/tab/" + t.id + "/save",
                             {allow_while_running: false});
            } catch (e2) {
              failed[p] = replays[p] || [];   // 失败的放回队列（关键节点再试，不丢）
            }
          }
          var nf = Object.keys(failed).length;
          if (!nf) { self.setSaved(null); return true; }
          self._pendingSaves = failed;      // 失败的留给下个 flush 节点
          self.setSaveFailed(new Error(nf + " 个文件没保存成功"));
          self.toast("有 " + nf + " 个文件的改动还没写入，稍后会自动重试", "err");
          // ★ 不 throw：_chain 一旦 rejected，后续所有写操作的 .then 都不会
          //   执行（实测：一次失败后开关全部点不动）。改动已放回队列，
          //   下个 flush 节点（切页/启动/1.2s 防抖）会自动重试。
          return false;
        } catch (e) {
          self.setSaveFailed(e);
          self.toast("保存失败：" + errText(e), "err");
          return false;                     // ★ 同上，链保持可用
        }
      });
      return this._chain;
    },

    // ==================== 启动参数（launch_arguments 双向同步） ====================
    argsTokens: function () {
      return (this._argsRaw || "").split(/\s+/).filter(Boolean);
    },
    presetOn: function (p) {
      var t = this.argsTokens();
      if (t.indexOf(p.flag) < 0) return false;
      // 带值型预置（-seed）后面没有值就不算「开」：光秃秃一个 `-seed`
      // 不仅没意义，还会把紧跟其后的参数当成自己的值吞掉
      if (p.hasValue) return !!this.valueAfter(p.flag);
      return true;
    },
    /** `flag` 后面那个「值型」token（下一个 token 是另一个 flag 就算没有）。
     *  ★ 必须排除以 `-` 开头的 token：`-seed -enablerespec` 这种残缺串里，
     *    直接把 `-enablerespec` 当成种子值读出来，就是玩家看到的
     *    「删掉数字后输入框里冒出别的参数」。 */
    valueAfter: function (flag) {
      var t = this.argsTokens();
      var i = t.indexOf(flag);
      if (i < 0) return "";
      var nxt = t[i + 1];
      if (!nxt) return "";
      // 以 `-` 开头但不是数字的，是另一个 flag（如 `-enablerespec`）；
      // 负数种子（`-123456`）要照旧当值，不能一并当 flag 排除。
      if (nxt.charAt(0) === "-" && !/^-?\d+$/.test(nxt)) return "";
      return nxt;
    },
    seedValue: function () {
      return this.valueAfter("-seed");
    },
    rebuildArgs: function (changes) {
      // 2026-10-31 修正（用户实测反馈）：**不得打乱用户已有参数的顺序**。
      // 规则：
      //   ① 原串顺序原样保留 —— 非预置 token 原位保留，开着的预置 flag 也原位保留；
      //   ② 关掉的预置 flag 原地删除（带值的连它的值一起删）；
      //   ③ 新勾选的预置 flag 追加到**末尾**（按 PRESETS 顺序）。
      // 这样「打开窗口化」只会把一个 -w 追加到末尾，不会把 -seed 挪位置。
      //
      // ★ 2026-11-01：原来这里只认 `-seed` 那一个带值参数（`changes.seedValue`
      //   + `self.seedValue()` 写死）。加了 `-locale ENUS` 之后必须**按预置区分**，
      //   否则两个带值参数会互相读对方的值。
      //   现在约定：带值参数的值改动走 `changes[<id>Value]`（seed → seedValue），
      //   固定值参数（`p.value`，如 -locale ENUS）根本不给改值。
      var self = this;
      var raw = this.argsTokens();
      // 「这个 flag 后面跟的那个 token 是不是它的值」——判据同 `valueAfter`：
      // 以 `-` 开头且不是数字的是另一个参数；负数种子（-123456）要当值。
      var nextIsValue = function (tok) {
        return !!tok && (tok.charAt(0) !== "-" || /^-?\d+$/.test(tok));
      };
      var valueOf = function (p) {
        var i = raw.indexOf(p.flag);
        if (i < 0) return "";
        var nxt = raw[i + 1];
        return nextIsValue(nxt) ? nxt : "";
      };
      var wantsValue = function (p) { return !!p.hasValue || !!p.value; };
      // 「新加这个参数」时的值 / 「它本来就在，原位保留」时的值 —— 两者不一样：
      //   新加：固定值型用自己的值（-locale ENUS）；
      //   保留：文件里是什么就是什么，**没有值就不留**（不凭空造一个，
      //         和裸 `-seed` 的处理保持一致）。
      var valueForNew = function (p) {
        var k = p.id + "Value";
        if (p.hasValue && changes[k] !== undefined) return changes[k];
        return p.value || valueOf(p);
      };
      var valueForKeep = function (p, origV) {
        var k = p.id + "Value";
        if (p.hasValue && changes[k] !== undefined) return changes[k];
        return origV || "";
      };
      var stateOf = function (p) {
        if (changes[p.id] !== undefined) return !!changes[p.id];
        // 带值型预置的「值」走 `changes[<id>Value]`，不是 `changes[p.id]`。
        // 不认它的话：填了值 `stateOf` 仍是 false → 值写不进去；
        // 清空时又不会删掉残留的裸 flag。
        if (p.hasValue && changes[p.id + "Value"] !== undefined) {
          return !!changes[p.id + "Value"];
        }
        return self.presetOn(p);
      };
      var presetOf = function (flag) {
        var hit = null;
        PRESETS.forEach(function (x) { if (x.flag === flag) hit = x; });
        return hit;
      };
      var out = [];
      for (var i = 0; i < raw.length; i++) {
        var tk = raw[i];
        var p = presetOf(tk);
        if (!p) { out.push(tk); continue; }
        if (wantsValue(p)) {
          // 「原值」的判定不能只看「不在预置表里」—— 用户自己加的参数
          // （`-enablerespec` 这种）也不在预置表，会被当成值吞掉，
          // 于是清空后它从参数串里整个消失。
          var _nxt = raw[i + 1];
          var origV = nextIsValue(_nxt) ? _nxt : null;
          if (origV) i++;                       // 原值无论开关都跳过（下面按需写回）
          if (stateOf(p)) {
            var v = valueForKeep(p, origV);
            // 值为空时**连 flag 一起不写**：裸 `-seed` 会把后面的参数
            // 当成自己的值（清空种子后输入框里冒出 `-enablerespec` 就是这来的）。
            // 等价于关掉这个参数，也顺手把历史遗留的裸 `-seed` 清掉。
            if (v) { out.push(tk); out.push(v); }
          }
          continue;
        }
        if (stateOf(p)) out.push(tk);            // 开：原位保留；关：原地删除
      }
      PRESETS.forEach(function (p) {
        if (!stateOf(p)) return;
        if (raw.indexOf(p.flag) >= 0) return;    // 已在原位保留，别重复加
        if (wantsValue(p)) {
          var v = valueForNew(p);
          if (!v) return;                        // 没值就别追加裸 flag
          out.push(p.flag); out.push(v);
        } else {
          out.push(p.flag);
        }
      });
      return out.join(" ");
    },
    /** 把新的 launch_arguments 写回 toml（行级改值 + 立即落盘）。
     *  注意（2026-10-31）：这个函数曾被一次批量替换误删（重建 rebuildArgs 时
     *  连带删掉了它与 togglePreset 之间的整段），症状是点开关毫无反应、
     *  连 toast 都没有（inline onchange 里 TypeError 被浏览器吞掉）。
     *  E2E 玩家段把它钉住：args0 → args1 = args0 + " -ns" → args2 = args0。 */
    writeArgs: function (next) {
      var self = this;
      if (this._argsIdx < 0) { this.toast("找不到启动参数行", "err"); return; }
      if (!this.guardWrite()) return;
      this._argsRaw = next;
      this.setSave("busy", "保存中…", "正在写入启动参数");
      this._chain = this._chain.then(async function () {
        try {
          var t = await self.ensureTab(self._tomlPath);
          var r = await Api.post("/api/tab/" + t.id + "/update",
                                 {idx: self._argsIdx, value: next});
          if (r && r.data) t.data = r.data;   // 同步页面缓存（否则重渲染显示旧值）
          await Api.post("/api/tab/" + t.id + "/save", {allow_while_running: false});
          self.setSaved(null);
        } catch (e) {
          self.setSaveFailed(e);
          self.toast("保存启动参数失败：" + errText(e), "err");
        }
      }).catch(function () {});
    },

    togglePreset: function (id) {
      var p = null;
      PRESETS.forEach(function (x) { if (x.id === id) p = x; });
      if (!p) return;
      var changes = {};
      changes[id] = !this.presetOn(p);
      // 需要玩家自己填值的（如固定种子）先别写：留空只会在参数串里留个裸 flag。
      // 固定值的（`p.value`，如 -locale ENUS）不需要这一步。
      if (p.hasValue && !p.value && changes[id] && !this.valueAfter(p.flag)) {
        this.toast("这个参数需要先填一个值再离开", "warn");
        var row = document.querySelector('[data-preset="' + id + '"] input.pd-input');
        if (row) row.focus();
        return;
      }
      this.writeArgs(this.rebuildArgs(changes));
      this.loadHome(false);
    },
    applySeed: function (input) {
      var v = (input.value || "").trim();
      if (v && !/^\d+$/.test(v)) { this.toast("种子值应为数字", "warn"); return; }
      var next = this.rebuildArgs({seedValue: v});
      this.writeArgs(next);
      // 写完之后把「其它启动参数」那一框同步刷新 —— 否则种子加/删了，
      // 界面上唯一能看出变化的地方还是旧内容，玩家会以为「点了没用」。
      this.syncArgsBox(next);
    },
    /** 把新的参数串同步到「其它启动参数」输入框（不整页重渲染，避免抢焦点）。 */
    syncArgsBox: function (next) {
      var box = document.getElementById("pd-args-raw");
      if (box && box.value !== next) box.value = next;
    },
    applyRawArgs: function (input) {
      var v = (input.value || "").trim();
      if (v === this._argsRaw) return;
      this.writeArgs(v);
      this.toast("启动参数已保存", "ok");
      this.loadHome(false);
    },

    // ==================== 种子收藏（settings.seed_favorites，2026-10-31） ====================
    // 与 launch.js 同一套约定：去重、最多 20 条、新的在前、at 存 ISO 时间。
    loadSettings: async function () {
      try { this.settings = await Api.get("/api/settings"); }
      catch (e) { this.settings = this.settings || {}; }
      return this.settings;
    },
    _seedFavs: function () {
      var v = (this.settings || {}).seed_favorites;
      return Array.isArray(v) ? v.filter(function (x) { return x && x.value; }) : [];
    },
    refreshSeedFavs: function () {
      var sel = document.getElementById("pd-seed-favs");
      var del = document.getElementById("pd-seed-unfav-btn");
      if (!sel) return;
      var favs = this._seedFavs();
      var inp = document.getElementById("pd-seed");
      var cur = (inp && inp.value || "").trim();
      sel.innerHTML = favs.length
        ? favs.map(function (f) {
            return '<option value="' + esc(f.value) + '"' +
              (String(f.value) === cur ? " selected" : "") + '>' + esc(f.value) +
              (f.at ? "（" + esc(String(f.at).slice(5, 10)) + "）" : "") + '</option>';
          }).join("")
        : '<option value="">还没有收藏</option>';
      sel.disabled = !favs.length;
      sel.title = favs.length ? "选一条收藏，直接套用"
                              : "还没有收藏：先在左边填种子值，再点「收藏」";
      if (del) del.disabled = !favs.length;
    },
    saveSeedFav: async function () {
      var inp = document.getElementById("pd-seed");
      var v = (inp && inp.value || "").trim();
      if (!v) { this.toast("先填一个种子值再收藏", "warn"); return; }
      if (!/^-?\d+$/.test(v)) { this.toast("种子得是整数（例如 446413409）", "warn"); return; }
      var favs = this._seedFavs().filter(function (f) { return String(f.value) !== v; });
      favs.unshift({ value: v, at: new Date().toISOString().slice(0, 19) });
      var capped = favs.slice(0, 20);
      try {
        await Api.post("/api/settings", {settings: {seed_favorites: capped}});
        this.settings = Object.assign({}, this.settings || {}, {seed_favorites: capped});
        this.refreshSeedFavs();
        this.toast("已收藏种子 " + v + "（共 " + capped.length + " 条）", "ok");
      } catch (e) { this.toast("收藏失败：" + errText(e), "err"); }
    },
    applySeedFav: function (value) {
      var v = (value || "").trim();
      if (!v) return;
      var inp = document.getElementById("pd-seed");
      if (inp) inp.value = v;
      this.applySeed(inp);          // 与手输同一套逻辑：写入 -seed 后面的值
      this.refreshSeedFavs();
      this.toast("已应用种子 " + v, "ok");
    },
    removeSeedFav: async function () {
      var sel = document.getElementById("pd-seed-favs");
      var v = (sel && sel.value || "").trim();
      if (!v) { this.toast("先在下拉里选一条要删的收藏", "warn"); return; }
      var left = this._seedFavs().filter(function (f) { return String(f.value) !== v; });
      try {
        await Api.post("/api/settings", {settings: {seed_favorites: left}});
        this.settings = Object.assign({}, this.settings || {}, {seed_favorites: left});
        this.refreshSeedFavs();
        this.toast("已从收藏里删掉 " + v, "ok");
      } catch (e) { this.toast("删除失败：" + errText(e), "err"); }
    },

    // ==================== 首页（启动页） ====================
    tomlPath: function () {
      if (!this.env || !this.env.game_dir) return "";
      return this.env.game_dir + "\\d2rloader\\config\\d2rloader.toml";
    },
    loadHome: async function (showSkel) {
      var host = document.getElementById("pd-home-body");
      if (showSkel !== false) host.innerHTML = '<div class="pd-skel"><i></i><i></i><i></i></div>';
      await this.loadSettings();      // 种子收藏等玩家侧设置
      await this.loadEnv();
      var path = this.tomlPath();
      if (!path) {
        // 改进项 2：全新环境不再让玩家自己去找设置，先自动探测一次；
        // 探不到才引导去开发者模式手选（并说明为什么探不到）。
        // ★ 2026-11-04（用户要求：玩家模式也要能选游戏目录）
        //   以前这里只有「自动查找」+ 一句"去开发者模式手动选择" —— 玩家
        //   不该为了选个文件夹换一整套界面。现在三件套直接给（选择 / 自动查找
        //   / 手动填写），选完就地刷新。
        host.innerHTML = this.gameDirCard() +
          '<div class="pd-empty"><b>还没有可调的配置</b>' +
          '选好游戏目录后，这里会出现语言、启动参数等选项。</div>';
        return;
      }
      var view = null;
      try {
        view = await Api.get("/api/player/options" + q({path: path}));
      } catch (e) { view = null; }
      // 拿 launch_arguments 的行号与原文（它被声明 hide_keys 排除，只从 tab 数据找）
      this._tomlPath = path;
      this._saveTarget = path;      // 保存状态条的 title 显示这个文件
      this._argsIdx = -1;
      this._argsRaw = "";
      try {
        var t = await this.ensureTab(path);
        var groups = (t.data && t.data.groups) || [];
        for (var gi = 0; gi < groups.length; gi++) {
          var es = groups[gi].entries || [];
          for (var ei = 0; ei < es.length; ei++) {
            if (es[ei].key === "launch_arguments") {
              this._argsIdx = es[ei].idx;
              this._argsRaw = es[ei].value || "";
            }
          }
        }
      } catch (e) { /* tab 打不开时参数区禁用 */ }

      try {
        this._saveFolder = await Api.get("/api/player/mod-save-folder");
      } catch (e7) { this._saveFolder = null; }

      var html = "";
      html += this.gameDirCard();          // 换盘/重装后能就地重选
      html += this.saveFolderCard();       // 2026-11-21：存档位置（用户要求紧跟游戏目录）
      html += this.viewLanguageCard(view, path);
      html += this.argsCards();
      html += this.moreOptions(view, path);
      host.innerHTML = html;
      this.refreshSeedFavs();
      this.renderTopbar();
    },
    // ==================== 存档位置（2026-11-21）====================
    /** 启动页「存档位置」卡：路径来自当前主 mod 的 modinfo.json 的 savepath
     *  字段（和版本号同一个文件），目录是 D2R 官方的
     *  %USERPROFILE%\Saved Games\Diablo II Resurrected\mods\<savepath>\。 */
    saveFolderCard: function () {
      var info = this._saveFolder;
      if (!info) return "";                // 接口没读到就不摆这卡
      var body;
      if (!info.found) {
        body = '<div class="pd-row"><div class="r-main">' +
          '<div class="r-name">未标注</div>' +
          '<div class="r-sub">这个 mod 的 modinfo.json 里没有 savepath 字段' +
          '（旧版 mod 才会这样）。存档位置请看游戏官方目录。</div>' +
          '</div></div>';
      } else {
        body = '<div class="pd-row"><div class="r-main">' +
          '<div class="r-name pd-mono" style="font-size:12.5px;word-break:break-all">' +
          esc(info.path) + '</div>' +
          '<div class="r-sub">' +
          (info.exists ? "文件夹已存在" : "文件夹还不存在（点打开会先创建）") +
          ' · 来自 modinfo.json 的 savepath</div></div>' +
          '<div class="r-side"><button class="pd-btn sm" onclick="PD.openSaveFolder()">' +
          '打开存档位置</button></div></div>';
      }
      return '<div class="pd-card"><div class="pd-card-head">' +
        '<div class="pd-card-title">存档位置</div>' +
        '<div class="pd-card-desc">当前主 mod「' + esc(info.main || "-") +
        '」的存档目录（D2R 官方的 Saved Games 位置，备份存档就备份这里）</div>' +
        '</div><div class="pd-card-body">' + body + '</div></div>';
    },

    /** 「打开存档位置」：目录不存在时后端会先创建（空目录无副作用）。 */
    openSaveFolder: async function () {
      try {
        var r = await Api.post("/api/player/mod-save-folder/open");
        if (r && r.ok) {
          this.toast(r.created ? "文件夹原来不存在，已创建并打开"
                               : "已在资源管理器中打开存档位置", "ok");
        } else {
          this.toast((r && r.error) || "打开失败", "err");
        }
      } catch (err) {
        this.toast(errText(err), "err");
      }
    },

    // ==================== 游戏目录（玩家侧唯一入口）====================
    /** 启动页最上面那张卡：已配置 → 路径 + 更换；未配置 → 三个入口。
     *  为什么放在启动页而不是设置里：玩家模式没有设置弹窗，而"游戏装在哪"
     *  是这一页所有东西的前提，缺了它整页都是空的。 */
    gameDirCard: function () {
      var env = this.env || {};
      var g = env.game_dir || "";
      var ok = !!env.configured;
      var manual =
        '<div class="pd-inline" id="pd-gamedir-manual" hidden ' +
        'style="margin-top:10px">' +
        '<input class="pd-input" id="pd-gamedir-path" style="max-width:100%" ' +
        'placeholder="粘贴完整路径，例如 H:\gamess\Diablo3.3">' +
        '<button class="pd-btn sm" onclick="PD.applyGameDirInput()">确定</button></div>';
      if (ok) {
        // T4：loader 三要素逐项显示（D2R.exe / D2RLoader.exe / d2rloader.toml）。
        // 只有三要素全齐才说「可以玩」；缺项如实列出，不编造。
        var ld = env.loader || {};
        var el = ld.elements || {};
        var sub;
        if (ld.ready) {
          // ★ 文案拆成独立短字面量：手册按钮核对器按 ≤22 字符的完整字面量
          //   提取界面文字，整条 56 字符它抓不到（手册里引用前半句就命不中）。
          sub = "✓ loader 三要素齐全";
          sub += "（D2R.exe + D2RLoader.exe + d2rloader.toml）";
          if (ld.default_mod) {
            sub += ld.default_mod_present
              ? "；生效模组：" + ld.default_mod
              : "；⚠ default_mod 指向的 Mods\\" + ld.default_mod + "\\ 不存在";
          }
          // 多版本提示：Mods/ 下有同名前缀兄弟目录（…3.3.02 之类）
          var vs = ld.mods_versions || [];
          if (vs.length > 1) {
            var cur = vs.filter(function (v) { return v.exact; })[0];
            sub += "；Mods\\ 下还有 " + (vs.length - 1) + " 个同名旧版本目录" +
              (cur && cur.version ? "（当前 " + cur.version + "）" : "") +
              "，顶栏可切换";
          }
        } else if (env.exe_exists) {
          var miss = [];
          if (!el.d2r_exe) miss.push("D2R.exe（游戏本体）");
          if (!el.loader_exe) miss.push("D2RLoader.exe（加载器）");
          if (!el.loader_toml) miss.push("d2rloader\\config\\d2rloader.toml（配置）");
          sub = "⚠ loader 三要素不齐：" + miss.join("、") +
            " —— 缺这些 loader 起了也加载不到模组";
        } else {
          sub = "⚠ 这个文件夹里没有 D2RLoader.exe —— 可能选错了，或者 loader 还没装";
        }
        var migrateTip = "";
        if (env.data_dir_inside_tree) {
          migrateTip =
            '<div class="pd-banner" style="margin-top:12px">数据目录还在游戏目录树内' +
            '（' + esc(env.data_dir || "") + '）。对齐扫描会和数据互相纠缠，建议迁出去' +
            (env.data_dir_suggest
              ? '（建议：<span class="pd-mono">' + esc(env.data_dir_suggest) + '</span>，' +
                '在设置 → 数据目录里操作）'
              : '，在设置 → 数据目录里操作') + '。</div>';
        }
        return '<div class="pd-card"><div class="pd-card-head">' +
          '<div class="pd-card-title">游戏目录</div>' +
          '<div class="pd-card-desc">配置、插件、模组都从这里找。换盘或重装后在这里重选一次。</div>' +
          '</div><div class="pd-card-body">' +
          '<div class="pd-row"><div class="r-main">' +
          '<div class="r-name pd-mono" style="font-size:12.5px;word-break:break-all">' +
          esc(g) + '</div>' +
          '<div class="r-sub">' + esc(sub) + '</div></div>' +
          '<div class="r-side">' +
          '<button class="pd-btn sm" onclick="PD.pickGameDir()">更换…</button>' +
          '</div></div>' + migrateTip +
          '<div style="margin-top:10px">' +
          '<button class="pd-btn sm ghost" onclick="PD.toggleGameDirManual()">手动填写路径</button>' +
          '</div>' + manual + '</div></div>';
      }
      return '<div class="pd-card"><div class="pd-card-head">' +
        '<div class="pd-card-title">先选一下游戏目录</div>' +
        '<div class="pd-card-desc">选 D2R 的安装文件夹（里面有 D2R.exe 和 d2rloader）。' +
        '程序只读取，不会复制、也不会改动这个文件夹。</div>' +
        '</div><div class="pd-card-body">' +
        '<button class="pd-btn primary" onclick="PD.pickGameDir()">选择文件夹…</button> ' +
        '<button class="pd-btn sm" onclick="PD.autoDetect()">自动查找</button> ' +
        '<button class="pd-btn sm ghost" onclick="PD.toggleGameDirManual()">手动填写</button>' +
        manual + '</div></div>';
    },

    toggleGameDirManual: function () {
      var box = document.getElementById("pd-gamedir-manual");
      if (!box) return;
      box.hidden = !box.hidden;
      if (!box.hidden) {
        var i = document.getElementById("pd-gamedir-path");
        if (i) i.focus();
      }
    },

    pickGameDir: async function () {
      var p = await this._pickFolder();
      if (p) { await this.applyGameDir(p); return; }
      // 浏览器模式没有原生对话框：把手动输入摊开，别让按钮看着像坏的
      var box = document.getElementById("pd-gamedir-manual");
      if (box && box.hidden) box.hidden = false;
    },

    applyGameDirInput: async function () {
      var el = document.getElementById("pd-gamedir-path");
      var v = ((el && el.value) || "").trim().replace(/^"|"$/g, "");
      if (!v) { this.toast("先填一个路径", "warn"); return; }
      await this.applyGameDir(v);
    },

    /** 校验 → 保存 → 就地刷新。
     *  先 `/api/scopes/discover` 探一遍再存：选错文件夹（比如选了桌面）时
     *  给出「没找到 d2rloader」的具体理由，而不是把错路径写进设置再让玩家猜。 */
    applyGameDir: async function (path) {
      var p = String(path || "").trim().replace(/^"|"$/g, "");
      if (!p) return;
      var chk = null;
      try {
        chk = await Api.post("/api/scopes/discover", {game_dir: p});
      } catch (e) { this.toast("校验目录失败：" + errText(e), "err"); return; }
      if (!chk || !chk.ok) {
        this.toast("这个文件夹不对：" + ((chk && chk.msg) || "目录不存在") +
                   "。请选 D2R 的安装目录（里面有 D2R.exe）", "warn", 6000);
        return;
      }
      var game = chk.game_dir || p;
      var n = (chk.scopes || []).length;
      try {
        await Api.post("/api/settings", {settings: {game_dir: game}});
      } catch (e) { this.toast("保存失败：" + errText(e), "err"); return; }
      this.toast(n
        ? ("游戏目录已设为：" + game + "（发现 " + n + " 个作用范围）")
        : ("游戏目录已设为：" + game +
           "（没找到 d2rloader 目录 —— 游戏里还没装 loader 的话，先装一下）"),
        n ? "ok" : "warn", 6000);
      // 换目录 = 所有缓存作废：环境、tab、目录清单、侧栏都要重读
      this._envInfo = null;
      this._tabs.clear();
      this._folders = null;
      await this.loadFolders();
      await this.loadEnvInfo();
      await this.loadQuick();
      await this.loadHome(false);
      this.renderTopbar();
    },

    viewLanguageCard: function (view, path) {
      var grp = null;
      ((view && view.groups) || []).forEach(function (g) {
        if (g.id === "lang") grp = g;
      });
      if (!grp) {
        return '<div class="pd-card"><div class="pd-card-head">' +
          '<div class="pd-card-title">语言与显示</div>' +
          '<div class="pd-card-desc">尚未适配中文配置（可在开发者模式维护「玩家选项声明」）</div>' +
          '</div></div>';
      }
      var self = this;
      var rows = grp.options.map(function (o) {
        if (o.type !== "select") return "";
        var opts = (o.choices || []).map(function (c) {
          return '<option value="' + esc(c.value) + '"' +
            (String(o.value) === String(c.value) ? " selected" : "") + '>' +
            esc(c.label) + '</option>';
        }).join("");
        return '<div class="pd-field"><label>' + esc(o.label) + '</label>' +
          '<select class="pd-select" data-opt="' + esc(o.key) + '"' +
          ' data-path="' + esc(path || "") + '" data-idx="' + o.idx + '"' +
          ' onchange="PD.onOptSelect(this)">' +
          opts + '</select>' +
          (o.desc ? '<div class="hint">' + esc(o.desc) + '</div>' : "") +
          '</div>';
      }).join("");
      return '<div class="pd-card"><div class="pd-card-head">' +
        '<div class="pd-card-title">语言与显示</div>' +
        '<div class="pd-card-desc">玩家最常改的两项，放最上面。修改后下次启动生效。</div>' +
        '</div><div class="pd-card-body">' + rows + '</div></div>';
    },
    argsCards: function () {
      var self = this;
      var mk = function (group, title, desc) {
        var rows = PRESETS.filter(function (p) { return p.group === group; })
          .map(function (p) {
            var on = self.presetOn(p);
            if (p.hasValue) {
              // 2026-10-31 用户反馈：固定种子要像原管理器一样带「收藏 + 下拉 + 删除」
              return '<div class="pd-field" data-preset="' + p.id + '"><label>' +
                esc(p.label) + '</label><div class="pd-inline">' +
                '<input class="pd-input" id="pd-seed" value="' + esc(self.seedValue()) +
                '" placeholder="例如 446413409" style="max-width:170px" ' +
                'onchange="PD.applySeed(this)" oninput="PD.refreshSeedFavs();PD.markDirty(this)">' +
                '<button class="pd-btn sm" id="pd-seed-fav-btn" type="button" ' +
                'onclick="PD.saveSeedFav()">收藏</button>' +
                '<select class="pd-select" id="pd-seed-favs" ' +
                'style="max-width:210px;min-height:34px;padding:6px 10px;font-size:13px" ' +
                'onchange="PD.applySeedFav(this.value)">' +
                '<option value="">还没有收藏</option></select>' +
                '<button class="pd-btn sm ghost" id="pd-seed-unfav-btn" type="button" ' +
                'title="删除当前选中的收藏" onclick="PD.removeSeedFav()" disabled>' +
                '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/></svg>' +
                '</button>' +
                '</div>' +
                (p.desc ? '<div class="hint' + (p.warn ? " warn" : "") + '">' +
                  esc(p.desc) + '</div>' : "") + '</div>';
            }
            return '<div class="pd-row" data-preset="' + p.id + '">' +
              '<div class="r-main"><div class="r-name">' + esc(p.label) +
              // 固定值参数把实际写进去的东西亮出来（-locale ENUS），
              // 玩家不用猜勾了之后文件里会多什么
              (p.value ? ' <span class="pd-mono" style="color:var(--text2)">' +
                esc(p.flag + " " + p.value) + '</span>' : "") +
              '</div>' +
              (p.desc ? '<div class="r-sub' + (p.warn ? " warn" : "") + '">' +
                esc(p.desc) + '</div>' : "") + '</div>' +
              '<div class="r-side"><label class="pd-switch">' +
              '<input type="checkbox" data-preset-toggle="' + p.id + '"' +
              (on ? " checked" : "") +
              ' onchange="PD.togglePreset(this.dataset.presetToggle)">' +
              '<span class="track"></span>' +
              '<span class="thumb"></span></label></div></div>';
          }).join("");
        return '<div class="pd-card"><div class="pd-card-head">' +
          '<div class="pd-card-title">' + esc(title) + '</div>' +
          '<div class="pd-card-desc">' + esc(desc) + '</div></div>' +
          '<div class="pd-card-body">' + rows + '</div></div>';
      };
      var a = mk("run", "启动方式", "影响这一次怎么打开游戏，随时可改回。");
      var b = mk("reset", "存档与重置", "这些选项会改变存档行为，不确定就别动。");
      // 自由文本（高级但不隐藏：玩家可能从别处抄来参数）
      b += '<div class="pd-card"><div class="pd-card-head">' +
        '<div class="pd-card-title">其它启动参数</div>' +
        '<div class="pd-card-desc">一般不用动；从攻略抄来的参数填这里，空格分隔。</div>' +
        '</div><div class="pd-card-body"><div class="pd-field">' +
        '<div class="pd-inline"><input class="pd-input" id="pd-args-raw" style="max-width:100%" ' +
        'value="' + esc(this._argsRaw) + '" placeholder="-w -txt" ' +
        'oninput="PD.markDirty(this)" onchange="PD.applyRawArgs(this)"></div></div></div></div>';
      return a + b;
    },
    moreOptions: function (view, path) {
      var self = this;
      var groups = ((view && view.groups) || []).filter(function (g) { return g.id !== "lang"; });
      if (!groups.length) return "";
      var inner = groups.map(function (g) {
        var rows = g.options.map(function (o) {
          return self.optionRow(o, g.advanced, path);
        }).join("");
        return '<div class="pd-grp" onclick="PD.toggleGroup(this)">' +
          '<b>' + esc(g.name) + '</b><span class="cnt">' + g.options.length + ' 项</span>' +
          '<span class="go">›</span>' +
          '</div><div class="pd-grp-inner">' + rows + '</div>';
      }).join("");
      return '<div class="pd-collapse" id="pd-more">' +
        '<button class="pd-collapse-btn" id="pd-more-btn" onclick="PD.toggleMore()">' +
        '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>' +
        '更多选项（高级）· 日常游玩不需要动' +
        '<svg class="chev" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 6 15 12 9 18"/></svg>' +
        '</button><div class="pd-collapse-body">' + inner + '</div></div>';
    },
    toggleMore: function () {
      var el = document.getElementById("pd-more");
      if (el) el.classList.toggle("open");
    },
    toggleCfgMore: function () {
      var el = document.getElementById("pd-cfg-more");
      if (!el) return;
      el.classList.toggle("open");
      // 记住展开状态：刷新/重渲染后要还原，否则「更多选项」又收起来，
      // 玩家会以为下半部分内容丢了（2026-11-01 用户反馈）
      this._cfgMoreOpen = el.classList.contains("open");
    },
    toggleGroup: function (grp) {
      if (grp && grp.classList) grp.classList.toggle("open");
    },

    // ==================== 选项行（声明视图通用） ====================
    // 2026-10-31：页面内控件一律 **inline 事件**（项目既定范式：列表内条目用
    // onclick/onchange，工具条固定控件才 addEventListener）。页面内容每次
    // loadHome/renderConfigView 都会重建，inline 挂在元素自身上，
    // 不存在「绑定的对象和界面上看到的不是同一批节点」这类竞态。
    optionRow: function (o, inAdvanced, path) {
      // 规则表（如 [[page_rules]] = 分类 → 箱子）：整行占满，不走「左说明右控件」
      if (o.type === "table") return this.tableRow(o, path);
      // 有序键列表（排序依据这种）：整行占满，芯片要横向铺开
      if (o.type === "keylist") return this.keylistRow(o, path, !o.present);
      var miss = !o.present;
      var ro = !!o.readonly;
      var sub = o.desc ? '<div class="r-sub">' + esc(o.desc) + '</div>' : "";
      if (miss) sub = '<div class="r-sub">配置文件里没有这个键（插件可能未安装或是别的版本）</div>';
      if (ro && !miss && o.jit) sub = '<div class="r-sub">只读：这个配置文件不是行格式，改动请点右上「打开文件」</div>';
      var dp = ' data-path="' + esc(path || "") + '" data-idx="' +
        (o.idx != null ? o.idx : "") + '"';
      // JSON 配置没有「行号」，写入要按键名路径定位（后端 JsonTab 的约定）。
      // 把路径挂在行上，写回时原样带上；TOML 项没有 jpath，走原来的 idx。
      if (o.jpath && o.jpath.length) {
        dp += ' data-jpath="' + esc(JSON.stringify(o.jpath)) + '"';
      }
      var ctrl = "";
      if (ro) {
        // JSON 配置：只展示当前值，不给控件（按行写入会毁掉 JSON 格式）
        var shown = o.value;
        if (o.type === "bool") shown = (String(o.value) === "true" ? "已开启" : "已关闭");
        else if (o.type === "list") shown = this.listSummary(o.value);
        ctrl = '<span class="pd-ro">' + esc(String(shown == null ? "" : shown)) + '</span>';
        // 对象 / 对象数组改不了 → 给一个**真实存在**的入口（以前那行写的是
        // 「在高级编辑器里改」，界面上根本没有这个地方，纯死链）
        if (o.editor_open && path) {
          ctrl += '<button class="pd-btn sm ghost" style="margin-left:8px" ' +
            'data-path="' + esc(path) + '" onclick="PD.openInEditor(this)" ' +
            'title="在开发者模式的文件编辑器里改原文">用文件编辑器打开</button>';
        }
      } else if (o.type === "bool") {
        ctrl = '<label class="pd-switch"><input type="checkbox" data-opt-bool="' + esc(o.key) +
          '"' + dp + ' onchange="PD.onOptBool(this)"' +
          (String(o.value) === "true" ? " checked" : "") + (miss ? " disabled" : "") +
          '><span class="track"></span><span class="thumb"></span></label>';
      } else if (o.type === "number") {
        // 原来是 2.00 / 0.84 这种小数的，改完也写回同样位数的「小数」。
        // 不然玩家把 2.00 改成 3，文件里就变成整数 3 —— 插件按浮点读这个键，
        // 类型对不上就整项退回默认值（mapsense 里绝大多数数值都是小数）。
        var dec = this.numDecimals(o.value);
        ctrl = '<input class="pd-input" style="max-width:110px" type="text" data-opt-num="' +
          esc(o.key) + '"' + dp + ' data-min="' + (o.min != null ? o.min : "") +
          '" data-max="' + (o.max != null ? o.max : "") +
          // ★ 2026-11-21：allow = 合法的"例外值"（金宠 deposit_page 的 499 =
          //   交给模组决定，不在 0..255 里）；range_hint = 给人看的区间说明。
          '" data-allow="' + esc((o.allow || []).join(",")) +
          '" data-hint="' + esc(o.range_hint || "") +
          '" data-decimals="' + dec + '" value="' + esc(o.value) +
          '" oninput="PD.onOptInput(this)" onchange="PD.onOptNum(this)"' +
          (miss ? " disabled" : "") + '>';
      } else if (o.type === "select") {
        ctrl = '<select class="pd-select" style="max-width:170px" data-opt="' + esc(o.key) +
          '"' + dp + ' onchange="PD.onOptSelect(this)"' + (miss ? " disabled" : "") + '>' +
          (o.choices || []).map(function (c) {
            return '<option value="' + esc(c.value) + '"' +
              (String(o.value) === String(c.value) ? " selected" : "") + '>' +
              esc(c.label) + '</option>';
          }).join("") + '</select>';
      } else if (o.type === "color") {
        // 色盘：不给玩家看 [0.92, 0.92, 0.88, 1.0] 这种数字
        var info = this.colorInfo(o.value);
        ctrl = '<button class="pd-colorpick" data-opt-color-pick="' + esc(o.key) + '"' + dp +
          ' data-raw="' + esc(o.value) + '" onclick="PD.openColor(this)"' +
          (miss ? " disabled" : "") +
          // 调色板里没有的颜色只能显示「自定义」——把色值放进 title，
          // 鼠标一停就知道到底是哪个色
          ' title="' + esc(info.valid === false
              ? "还没设置颜色（配置里是占位 " + (o.value || "") + "），点一下选颜色"
              : "当前 " + info.hex + (info.alpha && info.alpha !== "FF"
                  ? " · 透明度 " + info.alpha : "") + "，点一下换色") + '">' +
          (info.valid === false
            ? '<span class="chip empty"></span>'
            : '<span class="chip" style="background:' + info.hex + '"></span>') +
          '<span class="cn">' + esc(info.name) + '</span>' +
          '<svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6"/></svg></button>';
      } else if (o.type === "list") {
        // 数组值（`["runes","gems"]`）：以前渲染成只读摘要「runes, gems… 共 6 项」，
        // 玩家根本没法填，而这些恰恰是最常改的（拾取分类、物品代码清单）。
        // 改成逗号分隔的文本框，写回时组装成合法 TOML 数组（2026-11-01 用户反馈）。
        ctrl = '<input class="pd-input" style="max-width:280px" type="text" data-opt-list="' +
          esc(o.key) + '"' + dp + ' data-raw-list="' + esc(o.value) + '"' +
          ' value="' + esc(this.listText(o.value)) + '" placeholder="（空，逗号分隔）"' +
          ' oninput="PD.onOptInput(this)" onchange="PD.onOptList(this)"' +
          (miss ? " disabled" : "") + '>';
      } else {
        ctrl = '<input class="pd-input" style="max-width:220px" type="text" data-opt-text="' +
          esc(o.key) + '"' + dp + ' value="' + esc(o.value) +
          '" oninput="PD.onOptInput(this)" onchange="PD.onOptText(this)"' +
          (miss ? " disabled" : "") + '>';
      }
      return '<div class="pd-row' + (miss ? " miss" : "") + (ro ? " ro" : "") + '">' +
        '<div class="r-main"><div class="r-name">' + esc(o.label) +
        (o.type === "number" && o.unit ? ' <span class="pd-mono">（' + esc(o.unit) + '）</span>' : "") +
        (ro ? ' <span class="pd-tag-ro">只读</span>' : "") +
        '</div>' + sub + '</div>' +
        '<div class="r-side">' + ctrl + '</div></div>';
    },

    /** 规则表加一条：复制上一条的字段，格式与原文件一致。
     *  之所以「抄上一条」而不是给空值：字段名与类型必须和原文件对得上
     *  （有的规则用 codes、有的用 patterns），抄一份最稳，玩家只改页号。 */
    addTableRow: async function (btn) {
      if (!this.guardWrite()) return;
      var path = btn.dataset.path, table = btn.dataset.table;
      var self = this;
      btn.disabled = true;
      btn.textContent = "新增中…";
      try {
        await Api.post("/api/player/options/table-add", {path: path, table: table});
        // 文件被外部改过 → 丢掉 tab 缓存，重开时读新内容
        this._tabs.delete(path);
        this.toast("已新增一条，请把页号改成你要的", "ok");
        this.renderConfigView(this._cfgIdx || 0);
      } catch (e) {
        btn.disabled = false;
        btn.textContent = "＋ 新增一条";
        this.toast("新增失败：" + errText(e), "err");
      }
    },

    /** 删掉表格里的一条规则。删前二次确认 —— 这是玩家自己写的配置。 */
    delTableRow: async function (btn) {
      if (!this.guardWrite()) return;
      var path = btn.dataset.path, table = btn.dataset.table;
      var i = Number(btn.dataset.index), n = Number(btn.dataset.count);
      if (!window.confirm("删掉这条规则？\n\n（这是配置里的第 " + (i + 1) +
                          " 条，共 " + n + " 条；删除后不可撤销）")) return;
      btn.disabled = true;
      btn.textContent = "删除中…";
      try {
        await Api.post("/api/player/options/table-del",
                       {path: path, table: table, index: i});
        this._tabs.delete(path);          // 文件已变，丢掉缓存重读
        this.toast("已删除第 " + (i + 1) + " 条", "ok");
        this.renderConfigView(this._cfgIdx || 0);
      } catch (e) {
        btn.disabled = false;
        btn.textContent = "删除";
        this.toast("删除失败：" + errText(e), "err");
      }
    },

    /** 编号子表（[buttons.9] 这种）加一条：复用同一个端点。 */
    addSubtableRow: function (btn) { return this.addTableRow(btn); },

    /** 规则表：[[page_rules]] 这类数组表 → 表格。插件以后多写几段，这里自动多几行。
     *
     *  ★ 2026-11-01 重构：格子里**不再显示文件里的原始 token**。
     *  以前每格是一个文本框，里面就是文件原文 `"505-506"`、`["*jew","*mjw"]`，
     *  玩家照着连引号敲进去，写出了 `page = ""5133-515""` —— TOML 直接解析失败。
     *  现在每格上面盖一层界面层：
     *    - 页号 → 起 / 止两个数字输入框（写回 `page = "505-506"`）
     *    - 收哪些物品 → 中文标签 chips + 预设类型选择面板（写回 `codes = [...]`）
     *  玩家只能操作界面允许的内容；token 一律由后端用「页号 / 标签 id」重新构造。 */
    tableRow: function (o, path) {
      var rows = o.rows || [], cells = o.cells || [], cols = o.columns || [];
      // 两个开关分开：canEdit = 能不能改格子；rowOps = 能不能加/删行。
      // JSON 对象数组（如「分类对应的页」）可以改页号，但分类由插件定义，
      // 加一行/删一行只会让插件读到自己不认识的分类 —— 所以不给加删。
      var canEdit = o.editable !== false;
      var rowOps = o.row_ops === "toml";
      var self = this;
      var addBtn = rowOps
        ? '<button class="pd-btn sm" style="margin-left:auto" ' +
          'data-table="' + esc(o.key) + '" data-path="' + esc(path) + '" ' +
          'onclick="PD.addTableRow(this)">＋ 新增一条</button>'
        : (canEdit ? ""                       // 表格本身能改格子，别挂「只读」误导人
                   : '<span class="pd-tag-ro" style="margin-left:auto">只读</span>');
      var head = '<tr>' + cols.map(function (c) {
        return '<th>' + esc(c.label || c.key) + '</th>';
      }).join("") + (rowOps ? '<th style="width:64px">操作</th>' : "") + '</tr>';
      var body = rows.map(function (r, ri) {
        var byKey = {};
        (cells[ri] || []).forEach(function (c) { byKey[c.k] = c; });
        var tds = cols.map(function (cd) {
          var cell = byKey[cd.key];
          if (!cell) return '<td class="pd-cell-na">—</td>';
          if (canEdit && cd.type === "page_range" && cell.readable) {
            return '<td>' + self.pageCell(cell, cd, o, path, ri) + '</td>';
          }
          if (canEdit && (cd.type === "item_tags" || cd.type === "pattern_tags") &&
              cell.readable) {
            return '<td>' + self.chipsCell(cell, cd, o, path, ri,
                                           true, false,
                                           cd.type === "pattern_tags") + '</td>';
          }
          return '<td>' + self.plainCell(cell) + '</td>';
        }).join("");
        var del = rowOps
          ? '<td><button class="pd-btn sm ghost pd-rowdel" title="删掉这一条"' +
            ' data-table="' + esc(o.key) + '" data-path="' + esc(path) +
            '" data-index="' + ri + '" data-count="' + rows.length +
            '" onclick="PD.delTableRow(this)">删除</button></td>'
          : "";
        return '<tr>' + tds + del + '</tr>';
      }).join("");

      return '<div class="pd-tablewrap"><div class="pd-tablehead">' +
        '<b>' + esc(o.label) + '</b>' +
        '<span>' + (o.rowcount || rows.length) + ' 条</span>' +
        addBtn + '</div>' +
        (o.desc ? '<div class="pd-tabledesc">' + esc(o.desc) + '</div>' : "") +
        (rows.length
          ? '<div class="pd-tablescroll' + (rows.length > 10 ? " tall" : "") +
            '" data-table="' + esc(o.key) + '">' +
            '<table class="pd-table" data-tagsets="' +
            esc(JSON.stringify(o.tag_sets || {})) + '"><thead>' + head +
            '</thead><tbody>' + body + '</tbody></table></div>'
          : '<div class="pd-empty" style="padding:14px">还没有规则，点右上角新增</div>') +
        '</div>';
    },

    /** 读不懂 / 没声明的格子：只给中文摘要，原始 token 藏在 title 里
     *  （鼠标停一下才看得到，不会引诱玩家去照着敲）。 */
    plainCell: function (cell) {
      var s = cell.shown || "";
      if (!s) return '<span class="pd-cell-na">—</span>';
      return '<span class="pd-cell-ro" title="' + esc(cell.raw || "") + '">' +
        esc(s) + '</span>';
    },

    /** 页号格：起 / 止两个数字框。单页就把两个都填成同一个数。 */
    pageCell: function (cell, cd, o, path, ri, also) {
      var p = cell.page || { start: "", end: "" };
      var mn = cd && cd.min != null ? cd.min : 1;
      var mx = cd && cd.max != null ? cd.max : 999;
      // `also`：同一个页段在**多个插件**里都有规则时，改这一格要一起改
      //（规则矩阵的"一行 = 一个页段"，玩家改的是这一页，不是某一条规则）。
      var extra = (also && also.length)
        ? ' data-also="' + esc(JSON.stringify(also)) + '"' : "";
      var common = ' type="number" min="' + mn + '" max="' + mx + '"' +
        ' data-path="' + esc(path) + '" data-table="' + esc(o.key) + '"' +
        ' data-column="' + esc(cd.key) + '" data-row="' + ri + '"' + extra +
        ' onchange="PD.onPageCell(this)"' +
        ' onkeydown="PD.onPageKey(this, event)"';
      // data-saved = 文件里当前的值。校验没过时把输入框回滚到它 ——
      // 否则格子停在玩家刚敲的错数字上，看着像「已经改成功了」。
      return '<div class="pd-pager">' +
        '<input class="pd-pagein" value="' + esc(p.start == null ? "" : p.start) + '"' +
        common + ' data-end="0" data-saved="' + esc(p.start == null ? "" : p.start) + '">' +
        '<span class="pd-dash">~</span>' +
        '<input class="pd-pagein" value="' + esc(p.end == null ? "" : p.end) + '"' +
        common + ' data-end="1" data-saved="' + esc(p.end == null ? "" : p.end) + '">' +
        '</div>';
    },

    /** 物品类型格：中文 chips + 「添加」。chips 只显示中文名，
     *  「部分」= 这一页只收了该类型里的一部分物品（剩下的仍是具体物品，hover 可见）。 */
    /** ``deletable``：每个 chip 带 ×（规则矩阵用 —— 用户要求和自动整理的分类
     *  一样能直接删）。配置页不传，保持"开面板取消勾选"的原有方式。 */
    chipsCell: function (cell, cd, o, path, ri, deletable, compact, noAdd) {
      var chips = cell.chips || [], extras = cell.extras || [];
      var lib = o.tag_library || {};
      var noLib = lib.ok === false;
      var tags = chips.map(function (c) { return c.id; });
      var extraCodes = extras.map(function (e) { return e.code; });
      var xBtn = function (attr, val, tip) {
        return '<button class="pd-chip-x" ' + attr + '="' + esc(val) +
          '" onclick="PD.delTagChip(this)" title="' + esc(tip) + '">×</button>';
      };
      var html = chips.map(function (c) {
        var tip = c.partial
          ? (c.label + "：共 " + c.total + " 种，这一页只收了 " + c.covered + " 种")
          : (c.label + "：共 " + c.total + " 种");
        return '<span class="pd-chip' + (c.partial ? " partial" : "") +
          '" title="' + esc(tip) + '">' + esc(c.label) +
          (c.partial ? '<i>部分</i>' : '') +
          (deletable ? xBtn("data-del-tag", c.id, "不再收「" + c.label + "」") : '') +
          '</span>';
      }).join("");
      if (extras.length) {
        if (deletable) {
          // 矩阵里逐个列出（每个具体物品都能单独删）；配置页保持合并计数
          html += extras.map(function (e) {
            return '<span class="pd-chip dim" title="具体物品代码（不在标签库里的）">' +
              esc(e.code) +
              xBtn("data-del-extra", e.code, "不再收这个具体物品") + '</span>';
          }).join("");
        } else {
          html += '<span class="pd-chip dim" title="' + esc(extraCodes.join("、")) + '">' +
            (cd.type === "pattern_tags" ? "其它规则" : "其它物品") +
            '<i>' + extras.length + '</i></span>';
        }
      }
      // ★ 2026-11-01（用户反馈）：这一格**空着**的时候也要给出「添加标签」
      //   按钮，而且和已有标签时是同一个按钮、同一个面板、同一条写盘路径。
      //   以前空列在文件里没有对应的键，前端只画一个「—」，玩家想给这一条
      //   加第一个物品类型时压根没入口（只能先有标签才有「＋」，倒过来了）。
      var isEmpty = !html;
      var btnTip = noLib ? ("物品库不可用：" + (lib.error || "插件自带的物品数据没找到"))
        : (isEmpty ? (cd.type === "pattern_tags"
            ? "这一条还没用名称规则，点这里选预设规则"
            : "这一条还没收任何物品类型，点这里选")
          : "再加一个");
      // ★ 2026-11-22（用户反馈"有两＋号"）：patterns（名称规则）列**不再画
      //   自己的「＋」** —— 合并面板（从物品类型列的 ＋ 打开）两节都能勾，
      //   两个一样的 ＋ 并排只会让人分不清。noAdd=true 时连按钮一起不输出。
      var addBtn = noAdd ? "" :
        '<button class="pd-chip-add' + (isEmpty ? " empty" : "") +
        '" data-path="' + esc(path) +
        '" data-table="' + esc(o.key) + '" data-row="' + ri +
        '" data-column="' + esc(cd.key) +
        '" data-kind="' + (cd.type === "pattern_tags" ? "pattern" : "codes") +
        '" data-tagset="' + esc(cd.tag_set || "") +
        '" data-tags="' + esc(JSON.stringify(tags)) +
        '" data-extra="' + esc(JSON.stringify(extraCodes)) +
        '" onclick="PD.openTags(this)" title="' + esc(btnTip) + '"' +
        (noLib ? " disabled" : "") +
        '>' + (isEmpty ? (compact ? '＋' : '＋ 添加标签') : '＋') + '</button>';
      html += addBtn;
      if (!html && noAdd) html = '<span class="pd-chips-empty"></span>';
      return '<div class="pd-chips">' + html + '</div>';
    },

    /** 打开「物品类型」选择面板（浮层，样式与色盘同一套定位逻辑）。 */
    openTags: function (btn, onClose) {
      if (btn.disabled) return;
      PD.closeTags();
      // onClose：面板被取消/关掉时回调（确定路径由 applyTags 清掉不触发）。
      // 「空格 ＋ 添加标签」用它兜底：建出的空规则若玩家没选任何物品，
      // 关面板时就地删掉 —— bulk 1.25.1 遇到空 page_rules 会整份拒绝。
      this._tagOnClose = typeof onClose === "function" ? onClose : null;
      var tbl = btn.closest ? btn.closest(".pd-table") : null;
      var sets = {};
      try { sets = JSON.parse((tbl && tbl.dataset.tagsets) || "{}"); } catch (e) { sets = {}; }
      var node = sets[btn.dataset.tagset || ""] || {};
      var kind = btn.dataset.kind || "codes";
      var all = (node.tags || []).filter(function (t) {
        return (t.kind || "codes") === kind;
      });
      if (!all.length) {
        this.toast("物品类型库还没准备好（需要插件自带的物品数据）", "warn");
        return;
      }
      var cur = [];
      try { cur = JSON.parse(btn.dataset.tags || "[]"); } catch (e) { cur = []; }

      // ★ 2026-11-22（用户反馈）：一键存入的「名称规则」（古代兑换券那种
      //   按物品名匹配的）不再单独一个面板 —— 合并进同一个池子：
      //   上段「物品类型」+ 下段「名称规则」，一次勾选、确定分别写两列。
      //   没有它就得点两次，还容易落下空规则。
      var isBulk = (btn.dataset.table || "") === "page_rules";
      // ★ 2026-11-22（用户反馈）：patterns ＋ 打开时"物品类型节"错拿 pattern
      //   列表（只剩"古代兑换券"一项）。次节 = **另一种 kind** 的完整列表。
      var otherKind = kind === "codes" ? "pattern" : "codes";
      var otherAll = isBulk ? (node.tags || []).filter(function (t) {
        return (t.kind || "codes") === otherKind;
      }) : [];
      var patCur = { tags: [], extra: [] };
      if (otherAll.length) {
        // 另一列的当前值（勾选初值要对上，确定是**替换**语义）
        var twin = tbl.querySelector(
          '.pd-chip-add[data-tagset][data-row="' + btn.dataset.row +
          '"][data-column="' + (kind === "codes" ? "patterns" : "codes") + '"]');
        if (twin) {
          try { patCur.tags = JSON.parse(twin.dataset.tags || "[]"); } catch (e1) {}
          try { patCur.extra = JSON.parse(twin.dataset.extra || "[]"); } catch (e2) {}
        }
      }
      this._tagDual = otherAll.length
        ? { kind: kind, patCur: patCur } : null;
      var pop = document.createElement("div");
      pop.className = "pd-colorpop pd-tagpop";
      // ★ 2026-11-01：这里原来是 <label>。点 label 会让浏览器把焦点交给
      //   里面的控件、并**把 .pd-taglist 滚动到该项可见** —— 那个 scroll
      //   事件被下面的全局监听当成「玩家滚走了」，面板立刻被关掉，
      //   表现就是「点一下就没了」。改成 div 自己管状态，不再有焦点滚动。
      var secT = function (t, sub) {
        return '<div class="pd-tagsec">' + esc(t) +
               (sub ? ' <i>' + esc(sub) + '</i>' : '') + '</div>';
      };
      var opt = function (t, init) {
        var on = init.indexOf(t.id) >= 0 ? " on" : "";
        return '<div class="pd-tagopt' + on + '" role="checkbox" tabindex="-1"' +
          ' aria-checked="' + (on ? "true" : "false") + '"' +
          ' data-id="' + esc(t.id) + '" data-kind="' + (t.kind || "codes") + '">' +
          '<span class="box"></span><span class="nm">' + esc(t.label) + '</span>' +
          '<span class="cnt">' + ((t.kind || "codes") === "pattern"
            ? "按规则" : t.count + " 种") + '</span></div>';
      };
      var listHtml;
      if (this._tagDual) {
        // 合并面板：主节（本列）+ 次节（另一列的**完整**选项列表）
        listHtml =
          (kind === "codes"
            ? secT("物品类型", "勾了写进「收集物品类型」") +
              all.map(function (t) { return opt(t, cur); }).join("") +
              (otherAll.length ? secT("名称规则", "按物品名匹配（如古代兑换券）") +
                otherAll.map(function (t) { return opt(t, patCur.tags); }).join("") : "")
            : secT("名称规则", "按物品名匹配") +
              all.map(function (t) { return opt(t, cur); }).join("") +
              (otherAll.length ? secT("物品类型", "勾了写进「收集物品类型」") +
                otherAll.map(function (t) { return opt(t, patCur.tags); }).join("") : ""));
      } else {
        listHtml = all.map(function (t) { return opt(t, cur); }).join("");
      }
      pop.innerHTML = '<div class="cp-h">' +
        (this._tagDual
          ? "选这一页收哪些物品（类型 + 名称规则）"
          : (kind === "pattern" ? "选预设的名称规则" : "选这一页收哪些物品类型")) +
        '</div><div class="pd-taglist">' + listHtml + '</div>' +
        '<div class="pd-tagfoot">' +
        '<button class="pd-btn sm ghost" onclick="PD.closeTags()">取消</button>' +
        '<button class="pd-btn sm primary" onclick="PD.applyTags(this)">确定</button>' +
        '</div>';
      document.body.appendChild(pop);
      var r = btn.getBoundingClientRect();
      var pw = pop.offsetWidth, ph = pop.offsetHeight;
      var left = Math.max(10, Math.min(r.right - pw, window.innerWidth - pw - 10));
      var top = r.bottom + 6;
      if (top + ph > window.innerHeight - 10) top = Math.max(10, r.top - ph - 6);
      pop.style.left = left + "px";
      pop.style.top = top + "px";
      pop.querySelectorAll(".pd-tagopt").forEach(function (el) {
        el.addEventListener("click", function (e) {
          e.preventDefault();
          e.stopPropagation();
          el.classList.toggle("on");
          el.setAttribute("aria-checked", el.classList.contains("on") ? "true" : "false");
        });
      });
      // 面板内部的点击一律不外泄：否则会被 document 上的「点外面就关」收走
      pop.addEventListener("click", function (e) { e.stopPropagation(); });
      pop.addEventListener("pointerdown", function (e) { e.stopPropagation(); });
      this._tagPop = pop;
      this._tagBtn = btn;
      this._tagOpenedAt = Date.now();
    },
    closeTags: function () {
      if (this._tagPop) { this._tagPop.remove(); this._tagPop = null; }
      this._tagBtn = null;
      var oc = this._tagOnClose;
      this._tagOnClose = null;
      if (oc) { try { oc(); } catch (e) { /* 关面板的收尾不阻断 */ } }
    },
    /** 面板「确定」：把勾选的标签 id 交回后端，由后端换成代码写盘。 */
    applyTags: function () {
      var src = this._tagBtn;
      if (!src || !this._tagPop) return;
      // ★ 2026-11-22：合并面板里勾选项分两类（物品类型→codes、名称规则→patterns）
      var codeIds = [], patIds = [];
      this._tagPop.querySelectorAll(".pd-tagopt.on").forEach(function (el) {
        ((el.dataset.kind || "codes") === "pattern" ? patIds : codeIds)
          .push(el.dataset.id);
      });
      var extra = [];
      try { extra = JSON.parse(src.dataset.extra || "[]"); } catch (e) { extra = []; }
      var info = {
        path: src.dataset.path, table: src.dataset.table,
        row: Number(src.dataset.row), column: src.dataset.column
      };
      // 原本是空格子、这回又什么都没勾 → 本来就没内容，别为「补一行」去写盘
      // ★ 捕获 newBulkRule 的「取消删空行」钩子再清掉：
      // - 正常写入 → 规则非空，钩子作废；
      // - **什么都没选就点确定**（wasEmpty 且两列都空）→ 必须手动触发，
      //   否则刚建的空 page_rules 会留在文件里（bulk 1.25.1 整份拒绝）。
      var dual = this._tagDual;          // 合并面板的另一列当前值
      this._tagDual = null;
      var pendingClose = this._tagOnClose;
      this._tagOnClose = null;   // 确定路径：不触发「取消删空行」的钩子
      var wasEmpty = src.classList.contains("empty");
      // 2026-11-21：在存货页里写的，写完要重画**存货页**（矩阵 chips 才会更新）；
      // 配置页保持原行为（整块重渲染）。
      var onStash = !!(src.closest && src.closest("#pd-stash-body"));
      this.closeTags();
      var nothing = !codeIds.length && !patIds.length && !extra.length &&
        !(dual && ((dual.patCur.tags || []).length ||
                   (dual.patCur.extra || []).length));
      if (wasEmpty && nothing) {
        if (pendingClose) { try { pendingClose(); } catch (e0) {} }
        return;
      }
      // ★ 2026-11-22 合并面板（bulk）：两列分别写。**先 patterns 后 codes** ——
      //   后端硬防拒绝"整行全空"的写盘：只勾了名称规则的新行先写 patterns
      //   （行非空），再写 codes（空数组合法）就不会撞 400。
      if (dual && onStash && src.dataset.table === "page_rules") {
        var patChanged = (JSON.stringify(dual.patCur.tags || []) !==
                          JSON.stringify(patIds)) ||
                         (dual.patCur.extra || []).length > 0;
        // ★ 2026-11-22（用户反馈"点击添加标签后又回弹到顶部"）：写盘前抓
        //   一次滚动位置，loadStash 后**双保险恢复**（rAF 一帧 + 300ms 再补
        //   一次）—— 骨架屏骤减再骤增、或后渲染高度变化，恢复都不落空。
        var top0 = (document.querySelector(".pd-content") || {}).scrollTop || 0;
        var rePin = function () {
          var b = document.querySelector(".pd-content");
          if (b && top0) b.scrollTop = top0;
        };
        var post = function (col, value) {
          return Api.post("/api/player/options/table-cell", {
            path: info.path, table: info.table,
            index: info.row, column: col, value: value});
        };
        this._chain = this._chain.then(async function () {
          try {
            // patterns：有勾选、或原本就有内容且被改 → 写（保持 extras）
            if (patIds.length || (dual.patCur.tags || []).length) {
              await post("patterns",
                         {tags: patIds, extra: dual.patCur.extra || []});
            }
            // codes：有勾选/备注，或行已非空（patterns 刚写过或本来就有）
            if (codeIds.length || extra.length ||
                patIds.length || (dual.patCur.tags || []).length) {
              await post("codes", {tags: codeIds, extra: extra});
            }
            PD.setSave("saved", "已保存");
            await PD.keepScroll(function () { return PD.loadStash(); });
            rePin();
            setTimeout(rePin, 300);
            return true;
          } catch (e) {
            PD.setSaveFailed(e);
            PD.toast("保存失败：" + errText(e), "err");
            return false;
          }
        });
        return;
      }
      if (onStash) {
        this.writeTableCell(info, { tags: codeIds, extra: extra }, {
          noRender: true,
          after: function () {
            // ★ 2026-11-21：内层函数是裸调用（keepScroll 里 `await fn()`），
            //   严格模式下 this 是 undefined —— 真机报
            //   "Cannot read properties of undefined (reading 'loadStash')"。
            //   写盘已成功（"已保存"），回调一炸就被 catch 成"保存失败"，很吓人。
            //   直接用 PD 单例引用，不依赖任何 this。
            return PD.keepScroll(function () { return PD.loadStash(); });
          }.bind(this)
        });
        return;
      }
      this.writeTableCell(info, { tags: codeIds, extra: extra });
    },

    /** 矩阵里直接删一个物品标签 / 具体物品（× 按钮）。
     *
     *  写回走与「＋ 添加标签 → 确定」**完全相同**的一条路
     *  （`/api/player/options/table-cell`，结构化值），只是 ids/extra 里
     *  少了被删的那个。存货页写完重画存货页；配置页保持原有刷新。
     */
    delTagChip: async function (btn) {
      var box = btn.closest(".pd-chips");
      var add = box ? box.querySelector(".pd-chip-add") : null;
      if (!add) return;
      var ids = [], extra = [];
      try { ids = JSON.parse(add.dataset.tags || "[]"); } catch (e) { ids = []; }
      try { extra = JSON.parse(add.dataset.extra || "[]"); } catch (e2) { extra = []; }
      var id = btn.dataset.delTag, code = btn.dataset.delExtra;
      // label 取 chip 的第一个文本节点（后面可能跟着 <i>部分</i> 和 ×）
      var label = "";
      var firstText = btn.parentNode.childNodes[0];
      if (firstText && firstText.nodeType === 3) label = String(firstText.textContent || "").trim();
      if (id) ids = ids.filter(function (x) { return x !== id; });
      if (code) extra = extra.filter(function (x) { return x !== code; });
      // ★ 2026-11-22：删到**全空**时这条规则就不该存在了 —— bulk 1.25.1 遇到
      //   空 page_rules 会整份拒绝，后端的写盘硬防也会拒绝写空。正确动作是
      //   把**整条规则**删掉（矩阵里点行尾「删」的等效操作）。
      if (!ids.length && !extra.length) {
        if (!window.confirm("「" + (label || id || code) +
            "」是这条规则最后收的东西了：删掉它整条规则就空了，\n" +
            "把整条规则删掉？")) {
          return;
        }
        var rIdx = Number(add.dataset.row);
        Api.post("/api/player/stash/rule",
                 {op: "del", plugin: "bulk", index: rIdx})
          .then(function () {
            return PD.keepScroll(function () { return PD.loadStash(); });
          })
          .then(function () { PD.toast("已删掉这条空规则", "ok"); })
          .catch(function (e) { PD.toast(errText(e), "err"); });
        return;
      }
      if (!window.confirm("不再收「" + (label || id || code) + "」？")) return;
      var onStash = !!(btn.closest && btn.closest("#pd-stash-body"));
      this.writeTableCell(
        {path: add.dataset.path, table: add.dataset.table,
         row: Number(add.dataset.row), column: add.dataset.column},
        {tags: ids, extra: extra},
        onStash ? {
          noRender: true,
          after: function () {
            // ★ 2026-11-21：内层函数是裸调用（keepScroll 里 `await fn()`），
            //   严格模式下 this 是 undefined —— 真机报
            //   "Cannot read properties of undefined (reading 'loadStash')"。
            //   写盘已成功（"已保存"），回调一炸就被 catch 成"保存失败"，很吓人。
            //   直接用 PD 单例引用，不依赖任何 this。
            return PD.keepScroll(function () { return PD.loadStash(); });
          }.bind(this)
        } : {});
    },

    /** 页号框改完：起止都校验过才发出去（后端还会再校验一次）。 */
    onPageCell: function (el) {
      var box = el.closest(".pd-pager");
      if (!box) return;
      var a = box.querySelector('[data-end="0"]');
      var b = box.querySelector('[data-end="1"]');
      if (!a || !b) return;
      var s = Number(String(a.value).trim());
      var e = Number(String(b.value).trim());
      var mn = Number(a.getAttribute("min") || 1);
      var mx = Number(a.getAttribute("max") || 999);
      var restore = function () {
        if (a.dataset.saved != null) a.value = a.dataset.saved;
        if (b.dataset.saved != null) b.value = b.dataset.saved;
      };
      if (!String(a.value).trim() || !String(b.value).trim() || isNaN(s) || isNaN(e)) {
        this.toast("起止页都要填数字（只有一页就填成同一个数）", "warn");
        restore();
        return;
      }
      // 小数会被后端 int() 悄悄截断（2.5 → 2），页号又不是小数，直接说清楚
      if (s !== Math.floor(s) || e !== Math.floor(e) ||
          !isFinite(s) || !isFinite(e)) {
        this.toast("页号必须是整数（" + s + " / " + e + " 不是）", "warn");
        restore();
        return;
      }
      if (s < mn || e > mx) {
        this.toast("页号需在 " + mn + " – " + mx + " 之间", "warn");
        restore();
        return;
      }
      if (s > e) {
        this.toast("起始页不能大于结束页", "warn");
        restore();
        return;
      }
      var self = this;
      var main = {
        path: el.dataset.path, table: el.dataset.table,
        row: Number(el.dataset.row), column: el.dataset.column
      };
      var also = [];
      try { also = JSON.parse(a.dataset.also || "[]") || []; } catch (e2) { also = []; }
      // 独立页「仓库与存货」里的页段格：写完后要重画的是这一页，不是配置页
      //（`applyPageValue` 只认 `#pd-cfg-view`，在那边找不到节点就什么都不刷）。
      var onStash = !!(el.closest && el.closest("#pd-stash-body"));
      var refresh = onStash
        ? function () { return self.keepScroll(function () { return self.loadStash(); }); }
        : null;
      if (!also.length) {
        this.writeTableCell(main, {start: s, end: e},
                            {inplace: !onStash, noRender: onStash, after: refresh});
        return;
      }
      this.toast("这一页段两个插件都有规则，一起改成第 " + s + "–" + e + " 页", "ok");
      (async function () {
        for (var i = 0; i < also.length; i++) {
          var t = also[i];
          await self.writeTableCell(
            {path: t.path, table: t.table, row: t.index,
             column: t.column || "page"},
            {start: s, end: e}, {inplace: false, noRender: true});
        }
        await self.writeTableCell(main, {start: s, end: e},
                                  {inplace: false, noRender: true});
        if (refresh) await refresh();
      })();
    },

    /** 页号框里按回车 = 立刻提交（不然只有离开输入框才保存）。
     *  顺手挡掉回车冒泡，别让它去点到底部的「保存」按钮。 */
    onPageKey: function (el, ev) {
      if (!ev || ev.key !== "Enter") return;
      ev.preventDefault();
      if (ev.stopPropagation) ev.stopPropagation();
      this.onPageCell(el);
    },

    /** 表格一格写盘（结构化值，不传 token）。
     *
     *  ``opts.inplace``：写成功后**就地**更新这一格，不重建 DOM（页号用）。
     *  不传就整页重渲染（标签 chips 要把新标签画出来，必须重建）——
     *  重建会保住滚动位置与正在编辑的现场（见 renderConfigView）。 */
    writeTableCell: function (info, value, opts) {
      var self = this;
      opts = opts || {};
      if (!this.guardWrite()) return Promise.resolve(false);
      this.setSave("busy", "保存中…", "正在写入 " + (info.path || ""));
      this._chain = this._chain.then(async function () {
        try {
          await Api.post("/api/player/options/table-cell", {
            path: info.path, table: info.table, index: info.row,
            column: info.column, value: value
          });
          self._tabs.delete(info.path);      // 文件已变，丢掉 tab 缓存重读
          self.setSave("saved", "已保存", "改动立即生效");
          self.toast("已保存", "ok");
          // 2026-11-01（用户反馈「输入的数值没有被真实保存」）：
          //   页号格以前保存完就整块重建 DOM。重建会把**焦点**连同玩家刚敲
          //   进去、还没提交的下一个数一起丢掉 —— 实测：改起始页 → 按 Tab
          //   → 焦点落到 body → 接着敲的结束页数字根本没进输入框，文件里
          //   只存下一半。所以页号格改成**就地回写**：只把这一格两个框的
          //   「已保存底稿」换掉，一个节点都不重建。
          var done = opts.inplace && self.applyPageValue(info, value);
          if (!done && !opts.noRender) self.renderConfigView(self._cfgIdx || 0);
          if (opts.after) await opts.after();
          return true;
        } catch (e) {
          self.setSaveFailed(e);
          self.toast("保存失败：" + errText(e), "err");
          throw e;
        }
      }).catch(function () { /* 已 toast */ });
      return this._chain;
    },

    /** 保存成功后**就地**更新这一格的两个页号框（不重建 DOM）。
     *
     *  - 两框的 `data-saved`（文件里的真值）都换成刚写进去的；
     *  - `.value` 只跳过**当前焦点**那一个框 —— 玩家可能正在那里敲下一个数，
     *    写下去就把他的字抹了（这正是这次要修的坑）。
     */
    applyPageValue: function (info, v) {
      var host = document.getElementById("pd-cfg-view");
      if (!host || !v) return false;
      var q = function (end) {
        return host.querySelector('input.pd-pagein[data-table="' + info.table +
          '"][data-row="' + info.row + '"][data-column="' + info.column +
          '"][data-end="' + end + '"]');
      };
      var a = q(0), b = q(1);
      if (!a || !b) return false;
      [[a, v.start], [b, v.end]].forEach(function (pair) {
        var el = pair[0];
        var val = String(pair[1] == null ? "" : pair[1]);
        el.dataset.saved = val;               // 以后校验失败要回滚到这里
        // 这一格刚刚写进文件了，文件才是准的 —— 除了玩家**正在敲**的那个框，
        // 其余一律对齐到文件（「007」写成 7 之后框里也该是 7）。
        if (document.activeElement !== el) el.value = val;
      });
      return true;
    },

    /** 一个输入框的身份（重建前后不变）。 */
    cellKey: function (el) {
      return [el.dataset.table, el.dataset.row, el.dataset.column,
              el.dataset.end].join("|");
    },

    /** 重建 DOM **之前**抓现场：焦点在哪一格、光标位置、以及已经敲进去但
     *  还没提交的数。重建后原样放回去。
     *
     *  为什么需要：保存、刷新、加删一行都会整块重建表格；重建等于把旧节点
     *  连根拔掉 —— 焦点没了，敲进去的字也没了。玩家看到的就是「我明明输了
     *  数字，它自己变回去了」。
     */
    snapshotEditing: function () {
      var out = {focus: null, dirty: {}};
      var host = document.getElementById("pd-cfg-view");
      if (!host) return out;
      var self = this;
      var els = host.querySelectorAll("input.pd-pagein");
      Array.prototype.forEach.call(els, function (el) {
        if (el.value !== (el.dataset.saved == null ? "" : el.dataset.saved)) {
          out.dirty[self.cellKey(el)] = el.value;
        }
      });
      var ae = document.activeElement;
      if (ae && ae.classList && ae.classList.contains("pd-pagein") &&
          host.contains(ae)) {
        out.focus = {key: self.cellKey(ae), sel: null};
        try { out.focus.sel = [ae.selectionStart, ae.selectionEnd]; } catch (e) {}
      }
      return out;
    },
    restoreEditing: function (snap) {
      if (!snap) return;
      var host = document.getElementById("pd-cfg-view");
      if (!host) return;
      var find = function (key) {
        var p = String(key).split("|");
        return host.querySelector('input.pd-pagein[data-table="' + p[0] +
          '"][data-row="' + p[1] + '"][data-column="' + p[2] +
          '"][data-end="' + p[3] + '"]');
      };
      Object.keys(snap.dirty || {}).forEach(function (k) {
        var el = find(k);
        if (el) el.value = snap.dirty[k];     // 没提交的字原样放回新节点
      });
      if (snap.focus) {
        var f = find(snap.focus.key);
        if (f) {
          try {
            f.focus();
            if (snap.focus.sel) f.setSelectionRange(snap.focus.sel[0],
                                                    snap.focus.sel[1]);
          } catch (e) {}
        }
      }
    },

    colName: function (c) {
      var m = { page: "页（箱子）", codes: "收哪些物品", patterns: "匹配规则" };
      return m[c] || c;
    },
    listSummary: function (value) {
      var t = String(value == null ? "" : value).trim();
      if (!t || t === "[]") return "（空）";
      var arr = null;
      try { arr = JSON.parse(t.replace(/'/g, '"')); } catch (e) { arr = null; }
      if (Array.isArray(arr)) {
        if (!arr.length) return "（空）";
        var head = arr.slice(0, 3).join(", ");
        return arr.length > 3 ? (head + " …共 " + arr.length + " 项") : head;
      }
      return t.length > 26 ? (t.slice(0, 26) + "…") : t;
    },

    // ---------------------------------------------------------------- 色盘
    /** 把配置里的颜色值统一成 hex 显示。
     *  两种格式都要认：toml 数组 `[0.92, 0.92, 0.88, 1.0]` 与 `#C75CFFFF`。 */
    // ------------------------------------------------------------------
    // 有序键列表（排序依据 sortKeys 这类）：编号芯片 + 换位 + 增删 + 校验
    // ------------------------------------------------------------------
    /** `["type","footprint"]` → `["type","footprint"]`。
     *  JSON 与 TOML 两种字面量都认（单引号、空格、换行都能吃）。 */
    keyItems: function (raw) {
      var t = String(raw == null ? "" : raw).trim();
      if (t.charAt(0) === "[") {
        try {
          var arr = JSON.parse(t);
          if (Array.isArray(arr)) {
            return arr.map(function (x) { return String(x).trim(); })
                      .filter(function (x) { return x; });
          }
        } catch (e) { /* 不是标准 JSON（TOML 用单引号），走下面的兜底 */ }
        t = t.slice(1, t.lastIndexOf("]") >= 0 ? t.lastIndexOf("]") : t.length);
      }
      if (!t.trim()) return [];
      return t.split(",").map(function (x) {
        x = x.trim().replace(/^["']|["']$/g, "").trim();
        return x;
      }).filter(function (x) { return x; });
    },

    /** 数组 → 写盘 token。JSON 数组字面量在 JSON 和 TOML 里都合法，两边共用。 */
    keyToken: function (list) {
      return "[" + (list || []).map(function (x) {
        return JSON.stringify(String(x));
      }).join(", ") + "]";
    },

    /** 在声明的可选项里找一条（大小写不敏感）。 */
    keyChoice: function (choices, v) {
      var want = String(v == null ? "" : v).trim().toLowerCase();
      var hit = null;
      (choices || []).forEach(function (c) {
        if (hit) return;
        if (String(c.value).toLowerCase() === want) hit = c;
      });
      return hit;
    },

    /** 整行：标题 + 说明 + 芯片区（芯片区自己带 data-*，写盘与重画都只碰它）。 */
    keylistRow: function (o, path, miss) {
      var items = this.keyItems(o.value);
      var choices = (o.choices || []).slice();
      var dp = ' data-path="' + esc(path || "") + '" data-idx="' +
        (o.idx != null ? o.idx : "") + '"';
      if (o.jpath && o.jpath.length) {
        dp += ' data-jpath="' + esc(JSON.stringify(o.jpath)) + '"';
      }
      var box = '<div class="pd-keylist" data-opt-keylist="' + esc(o.key) + '"' + dp +
        ' data-items="' + esc(JSON.stringify(items)) + '"' +
        ' data-choices="' + esc(JSON.stringify(choices)) + '"' +
        (miss ? ' data-miss="1"' : "") + '>' +
        this.keyBody(items, choices, miss) + '</div>';
      return '<div class="pd-row pd-row-keylist' + (miss ? " miss" : "") + '">' +
        '<div class="r-main"><div class="r-name">' + esc(o.label) + '</div>' +
        (o.desc ? '<div class="r-sub">' + esc(o.desc) + '</div>' : "") +
        (miss ? '<div class="r-sub">配置文件里没有这个键（插件可能未安装或是别的版本）</div>' : "") +
        '</div>' + box + '</div>';
    },

    /** 芯片区的内部 HTML（改动后原地重画，不整页重建 —— 免得打断操作）。 */
    keyBody: function (items, choices, miss) {
      var self = this;
      var ro = !!miss;
      var chips = (items || []).map(function (v, i) {
        var c = self.keyChoice(choices, v);
        var known = !!c;
        var tip = known
          ? (c.label + " · " + v + (c.desc ? "\n" + c.desc : ""))
          : (v + "\n不是插件自带的口径，排序时可能被忽略（仍会原样写进文件）");
        // 用 SVG 箭头而不是 ‹ ›：小字号下单个尖括号看起来像脏点
        var chev = function (dir) {
          return '<svg width="11" height="11" viewBox="0 0 24 24" fill="none"' +
            ' stroke="currentColor" stroke-width="2.6" stroke-linecap="round"' +
            ' stroke-linejoin="round"><polyline points="' +
            (dir < 0 ? "15 6 9 12 15 18" : "9 6 15 12 9 18") + '"/></svg>';
        };
        var mv = ro ? "" :
          '<span class="kmv">' +
          '<button class="pd-kmv" data-dir="-1" onclick="PD.keyMove(this,-1)"' +
          ' title="往前挪一位（优先级更高）"' + (i === 0 ? " disabled" : "") + '>' +
          chev(-1) + '</button>' +
          '<button class="pd-kmv" data-dir="1" onclick="PD.keyMove(this,1)"' +
          ' title="往后挪一位（优先级更低）"' +
          (i === items.length - 1 ? " disabled" : "") + '>' +
          chev(1) + '</button></span>';
        var del = ro ? "" :
          '<button class="pd-kdel" onclick="PD.keyDel(this)" title="删掉这一项">✕</button>';
        // 不认识的键：中文名就是键名本身，别再重复显示一遍
        var name = known ? c.label : v;
        var keyTxt = (known ? v : "");
        return '<span class="pd-kchip' + (known ? "" : " warn") +
          (ro ? " ro" : "") + '" data-i="' + i + '" data-v="' + esc(v) + '"' +
          // ★ draggable 必须显式写：只挂 ondragstart 不会让元素可拖
          (ro ? "" : ' draggable="true" ondragstart="PD.keyDragStart(event,this)"' +
                     ' ondragend="PD.keyDragEnd(event,this)"') + '>' +
          (ro ? "" : '<span class="kdrag" title="按住可以拖动换位">⋮⋮</span>') +
          '<i class="kn">' + (i + 1) + '</i>' +
          '<b' + (keyTxt ? "" : ' class="mono"') + '>' + esc(name) + '</b>' +
          (keyTxt ? '<em>' + esc(keyTxt) + '</em>' : "") +
          mv + del + '</span>';
      }).join("");
      if (!chips) {
        chips = '<span class="pd-kl-empty">还没有任何排序依据</span>';
      }
      var head = '<div class="pd-kl-chips"' +
        (ro ? "" : ' ondragover="PD.keyDragOver(event)"' +
              ' ondragleave="PD.keyDragLeave(event)"' +
              ' ondrop="PD.keyDrop(event,this)"') + '>' + chips + '</div>';

      var used = {};
      (items || []).forEach(function (v) { used[String(v).toLowerCase()] = 1; });
      var left = (choices || []).filter(function (c) {
        return !used[String(c.value).toLowerCase()];
      });
      var foot = "";
      if (!ro) {
        foot = '<div class="pd-kl-foot">' +
          '<button class="pd-btn sm ghost pd-kadd" onclick="PD.keyMenu(this)"' +
          ' title="加一条排序依据">＋ 添加依据</button>' +
          '<span class="pd-kl-count">共 ' + (items || []).length + ' 项 · ' +
          '从左到右比较</span>' +
          '<div class="pd-kmenu"></div></div>';
      }
      return head + foot + this.keyHintHtml(items, choices);
    },

    /** 行内校验/提示（不拦写入：插件对不认识的键是忽略，不是报错）。 */
    keyHintHtml: function (items, choices) {
      var self = this;
      var out = [];
      var seen = {};
      (items || []).forEach(function (v) {
        var k = String(v).toLowerCase();
        if (seen[k]) out.push("「" + v + "」重复了，只有第一个生效");
        seen[k] = 1;
        if (!self.keyChoice(choices, v)) {
          out.push("「" + v + "」不是插件自带的口径，排序时可能被忽略");
        }
      });
      if (!(items || []).length) {
        out.push("列表是空的：插件会按它自己的默认顺序排");
      }
      if (!out.length) {
        return '<div class="pd-kl-hint ok">✓ ' + (items || []).length +
          ' 项都会生效；顺序就是上面的先后</div>';
      }
      var uniq = out.filter(function (x, i) { return out.indexOf(x) === i; });
      return '<div class="pd-kl-hint warn">⚠ ' + esc(uniq.join("；")) + '</div>';
    },

    /** 从容器上读当前状态。 */
    keyState: function (box) {
      var items = [];
      try { items = JSON.parse(box.dataset.items || "[]"); } catch (e) { items = []; }
      var choices = [];
      try { choices = JSON.parse(box.dataset.choices || "[]"); } catch (e) { choices = []; }
      return {items: items, choices: choices, miss: box.dataset.miss === "1"};
    },

    /** 原地重画（不整页重建）。 */
    keyDraw: function (box) {
      var st = this.keyState(box);
      box.innerHTML = this.keyBody(st.items, st.choices, st.miss);
    },

    /** 写盘：成功才更新「已保存的底稿」，失败回滚到上一次成功的值。 */
    keySet: function (box, items) {
      var self = this;
      var prev = box.dataset.items || "[]";
      var tok = this.keyToken(items);
      box.classList.add("pending");
      var p = this.writeOption(box.dataset.path,
                               Number(box.dataset.idx), tok, box);
      Promise.resolve(p).then(function (ok) {
        box.classList.remove("pending");
        if (ok === false) {              // 写失败：回滚，别让界面骗人
          box.dataset.items = prev;
        } else {
          box.dataset.items = tok;
        }
        self.keyDraw(box);
      });
    },

    /** ‹ › 换位。 */
    keyMove: function (btn, dir) {
      var chip = btn.closest ? btn.closest(".pd-kchip") : null;
      var box = chip && chip.closest ? chip.closest(".pd-keylist") : null;
      if (!chip || !box) return;
      var st = this.keyState(box);
      var i = Number(chip.dataset.i), j = i + (dir < 0 ? -1 : 1);
      if (j < 0 || j >= st.items.length) return;
      var t = st.items[i];
      st.items[i] = st.items[j];
      st.items[j] = t;
      this.keySet(box, st.items);
    },

    /** ✕ 删除。 */
    keyDel: function (btn) {
      var chip = btn.closest ? btn.closest(".pd-kchip") : null;
      var box = chip && chip.closest ? chip.closest(".pd-keylist") : null;
      if (!chip || !box) return;
      var st = this.keyState(box);
      st.items.splice(Number(chip.dataset.i), 1);
      this.keySet(box, st.items);
    },

    /** ＋ 添加依据：弹出「还没用到的已知键」+ 自定义输入。 */
    keyMenu: function (btn) {
      var box = btn.closest ? btn.closest(".pd-keylist") : null;
      if (!box) return;
      var menu = box.querySelector(".pd-kmenu");
      if (!menu) return;
      if (menu.classList.contains("open")) { menu.classList.remove("open"); return; }
      var st = this.keyState(box);
      var used = {};
      st.items.forEach(function (v) { used[String(v).toLowerCase()] = 1; });
      var left = st.choices.filter(function (c) {
        return !used[String(c.value).toLowerCase()];
      });
      var html = "";
      if (left.length) {
        html += left.map(function (c) {
          return '<button class="pd-kitem" data-v="' + esc(c.value) +
            '" onclick="PD.keyAdd(this)"><b>' + esc(c.label) + '</b>' +
            '<em>' + esc(c.value) + '</em>' +
            (c.desc ? '<span>' + esc(c.desc) + '</span>' : "") + '</button>';
        }).join("");
      } else {
        html += '<div class="pd-knone">插件自带的依据都已用上</div>';
      }
      html += '<div class="pd-kcustom">' +
        '<input class="pd-input" type="text" placeholder="自定义键名…"' +
        ' onkeydown="PD.keyCustomKey(event,this)">' +
        '<button class="pd-btn sm" onclick="PD.keyCustom(this)">加入</button></div>';
      menu.innerHTML = html;
      menu.classList.add("open");
      var inp = menu.querySelector("input");
      if (inp) setTimeout(function () { inp.focus(); }, 30);
    },

    /** 菜单里点了一条。 */
    keyAdd: function (btn) {
      var box = btn.closest ? btn.closest(".pd-keylist") : null;
      if (!box) return;
      var st = this.keyState(box);
      st.items.push(String(btn.dataset.v));
      this.keySet(box, st.items);
    },

    keyCustomKey: function (ev, inp) {
      if (ev.key !== "Enter") return;
      ev.preventDefault();
      var btn = inp.parentNode.querySelector("button");
      if (btn) this.keyCustom(btn);
    },

    /** 自定义键名（插件以后加了新口径也能用）。 */
    keyCustom: function (btn) {
      var wrap = btn.closest ? btn.closest(".pd-kcustom") : null;
      var box = btn.closest ? btn.closest(".pd-keylist") : null;
      if (!wrap || !box) return;
      var inp = wrap.querySelector("input");
      var v = (inp && inp.value || "").trim();
      if (!v) { this.toast("先填一个键名，比如 size", "warn"); return; }
      if (!/^[A-Za-z0-9_.-]+$/.test(v)) {
        this.toast("键名只能包含字母、数字、下划线和点", "warn");
        return;
      }
      var st = this.keyState(box);
      if (st.items.some(function (x) { return String(x).toLowerCase() === v.toLowerCase(); })) {
        this.toast("「" + v + "」已经在列表里了", "warn");
        return;
      }
      st.items.push(v);
      this.keySet(box, st.items);
    },

    // ---- 拖动换位 ----
    keyDragStart: function (ev, chip) {
      var box = chip.closest ? chip.closest(".pd-keylist") : null;
      if (!box) return;
      this._drag = {box: box, from: Number(chip.dataset.i)};
      chip.classList.add("dragging");
      try {
        ev.dataTransfer.effectAllowed = "move";
        ev.dataTransfer.setData("text/plain", chip.dataset.v || "");
      } catch (e) { /* 老浏览器没有 dataTransfer，忽略 */ }
    },
    keyDragOver: function (ev) {
      if (!this._drag) return;
      ev.preventDefault();
      try { ev.dataTransfer.dropEffect = "move"; } catch (e) {}
      var chips = ev.currentTarget;
      if (chips) chips.classList.add("dragover");
    },
    keyDragLeave: function (ev) {
      if (ev.currentTarget) ev.currentTarget.classList.remove("dragover");
    },
    keyDrop: function (ev, chips) {
      ev.preventDefault();
      var drag = this._drag;
      this._drag = null;
      if (chips) chips.classList.remove("dragover");
      if (!drag) return;
      var box = drag.box;
      if (!box || !box.isConnected) return;
      var st = this.keyState(box);
      var to = st.items.length - 1;
      var tgt = ev.target && ev.target.closest ? ev.target.closest(".pd-kchip") : null;
      if (tgt && tgt.parentNode === chips) to = Number(tgt.dataset.i);
      var from = drag.from;
      if (from === to || from < 0 || from >= st.items.length) return;
      var moved = st.items.splice(from, 1)[0];
      st.items.splice(to, 0, moved);
      this.keySet(box, st.items);
    },
    keyDragEnd: function (ev, chip) {
      this._drag = null;
      if (chip && chip.classList) chip.classList.remove("dragging");
      var box = chip && chip.closest ? chip.closest(".pd-keylist") : null;
      if (box) {
        var c = box.querySelector(".pd-kl-chips");
        if (c) c.classList.remove("dragover");
      }
    },

    /** 数组值（`["runes","gems"]`）→ 逗号分隔文本（给玩家编辑用）。 */
    listText: function (raw) {
      var t = String(raw == null ? "" : raw).trim();
      if (t.charAt(0) !== "[" || t.charAt(t.length - 1) !== "]") return t;
      var inner = t.slice(1, -1).trim();
      if (!inner) return "";
      return inner.split(",").map(function (x) {
        x = x.trim();
        if (x.length >= 2 && (x.charAt(0) === '"' || x.charAt(0) === "'") &&
            x.charAt(x.length - 1) === x.charAt(0)) {
          return x.slice(1, -1);
        }
        return x;
      }).join(", ");
    },
    /** 逗号分隔文本 → TOML 数组 token。
     *  元素类型跟原值走：原来是 `[4]` 这种纯数字数组就写数字，
     *  否则写带引号的字符串 —— 猜错类型会让插件的类型校验失败。 */
    listToken: function (text, rawOld) {
      var self = this;
      var items = String(text == null ? "" : text)
        .split(",").map(function (x) { return x.trim(); })
        .filter(function (x) { return x !== ""; });
      var old = String(rawOld == null ? "" : rawOld).trim();
      // JSON 配置里数组是按「逗号分隔」显示的（`1, 2, 3`），TOML 是 `[1, 2]`。
      // 两种形态都要能认出「这是数字数组」，否则数字会被加上引号变成字符串，
      // 插件读配置时类型就对不上了。
      var numeric = /^\[\s*-?\d/.test(old) ||
                    /^-?\d+(\.\d+)?(\s*,\s*-?\d+(\.\d+)?)*$/.test(old);
      var out = items.map(function (x) {
        if (numeric && /^-?\d+(\.\d+)?$/.test(x)) return x;
        return '"' + x.replace(/\\/g, "\\\\").replace(/"/g, '\\"') + '"';
      });
      return "[" + out.join(", ") + "]";
    },

    colorInfo: function (value) {
      var raw = String(value == null ? "" : value).trim();
      var hex = "#888888", name = "颜色";
      // 插件模板里的占位（`#RRGGBB`、`#RRGGBBAA`）不是真颜色：别拿它当色值
      // 画个灰块、也别叫「自定义」，直接说「未设置」，玩家一看就知道要改。
      if (raw.charAt(0) === "#" &&
          !/^#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$/.test(raw)) {
        return { hex: "", name: "未设置（用默认色）", valid: false, alpha: "" };
      }
      if (raw.charAt(0) === "#") {
        hex = raw.slice(0, 7);
      } else if (raw.charAt(0) === "[") {
        var nums = raw.replace(/[\[\]]/g, "").split(",");
        if (nums.length >= 3) {
          var rgb = nums.slice(0, 3).map(function (x) {
            var v = parseFloat(x);
            if (isNaN(v)) v = 0;
            return Math.max(0, Math.min(255, Math.round(v * 255)));
          });
          hex = "#" + rgb.map(function (n) {
            var h = n.toString(16);
            return h.length < 2 ? "0" + h : h;
          }).join("");
        }
      }
      var hit = null, near = null, nd = 1e9;
      // 精确命中就用调色板里的名字；没命中找「最接近」的那个 —— 否则一排
      // 颜色全写「颜色」，玩家根本分不清哪个是暴击哪个是火焰
      var rgb = [1, 3, 5].map(function (i) { return parseInt(hex.substr(i, 2), 16) || 0; });
      (PD_PALETTE || []).forEach(function (c) {
        if (c.h.toLowerCase() === hex.toLowerCase()) { hit = c; return; }
        var cr = [1, 3, 5].map(function (i) { return parseInt(c.h.substr(i, 2), 16) || 0; });
        var d = Math.pow(cr[0] - rgb[0], 2) + Math.pow(cr[1] - rgb[1], 2) +
                Math.pow(cr[2] - rgb[2], 2);
        if (d < nd) { nd = d; near = c; }
      });
      // alpha = 00 就是彻底看不见，别按 RGB 说它是「白色 / 近白色」
      var alpha = /^#[0-9a-fA-F]{8}$/.test(raw) ? raw.slice(7).toUpperCase() : "FF";
      if (alpha === "00") return { hex: hex, name: "透明（不显示）", alpha: alpha };
      if (hit) name = hit.n;
      else if (near && nd < 2400) name = "近" + near.n;   // 距离够近才算「相近」
      else name = "自定义";
      if (alpha !== "FF") name += " · 半透明";
      return { hex: hex, name: name, alpha: alpha };
    },

    /** 打开色盘（定位到按钮下方；内容区可滚，用 fixed 防裁切）。 */
    openColor: function (btn) {
      if (btn.disabled) return;
      PD.closeColor();
      var self = this;
      var info = this.colorInfo(btn.dataset.raw);
      var pop = document.createElement("div");
      pop.className = "pd-colorpop";
      pop.innerHTML = '<div class="cp-h">常用的</div><div class="cp-grid">' +
        PD_PALETTE.map(function (c) {
          var on = c.h.toLowerCase() === info.hex.toLowerCase() ? " on" : "";
          return '<button class="cp-cell' + on + '" data-hex="' + c.h +
                 '" data-name="' + c.n + '" title="' + c.n +
                 '" style="background:' + c.h + '"></button>';
        }).join("") + '</div>';
      document.body.appendChild(pop);
      var r = btn.getBoundingClientRect();
      var pw = pop.offsetWidth, ph = pop.offsetHeight;
      var left = Math.max(10, Math.min(r.right - pw, window.innerWidth - pw - 10));
      var top = r.bottom + 6;
      if (top + ph > window.innerHeight - 10) top = Math.max(10, r.top - ph - 6);
      pop.style.left = left + "px";
      pop.style.top = top + "px";
      pop.querySelectorAll(".cp-cell").forEach(function (cell) {
        cell.addEventListener("click", function (e) {
          e.stopPropagation();
          var hex = cell.dataset.hex;
          // 按原格式写回：数组格式写数组，hex 格式写 hex
          var out = (String(btn.dataset.raw).trim().charAt(0) === "[")
            ? self.hexToArray(hex) : self.hexToHash(hex, btn.dataset.raw);
          btn.dataset.raw = out;
          var chipEl = btn.querySelector(".chip");
          // 原本是「未设置」（虚线空块）→ 选完就变成实色块
          if (chipEl) { chipEl.classList.remove("empty"); chipEl.style.background = hex; }
          btn.querySelector(".cn").textContent = cell.dataset.name;
          btn.closest(".pd-row").classList.add("pending");
          self.writeOption(btn.dataset.path, Number(btn.dataset.idx), out, btn);
          PD.closeColor();
        });
      });
      this._colorPop = pop;
      // 记一下打开时刻：滚动惯性/平滑滚动可能紧跟着补一个 scroll 事件，
      // 那样刚弹出的色盘会被立刻收起（看起来还是「点了没反应」）
      this._colorOpenedAt = Date.now();
    },
    closeColor: function () {
      if (this._colorPop) { this._colorPop.remove(); this._colorPop = null; }
    },
    hexToArray: function (hex) {
      var h = hex.replace("#", "");
      var f = function (i) {
        return (parseInt(h.substr(i, 2), 16) / 255).toFixed(2);
      };
      return "[" + f(0) + ", " + f(2) + ", " + f(4) + ", 1.0]";
    },
    hexToHash: function (hex, raw) {
      // 按**原值的位数**写回，别自作主张补 alpha：
      //   #RRGGBBAA（8 位，mapsense 那种半透明）→ 保留原来那两位 alpha。
      //     以前一律拼 "FF"：投射物 #FF00007F 点一下就变全不透明、
      //     本该隐形的 #00FFFFFF 也亮起来。
      //   #RRGGBB（6 位，如 d2rl-stash-quick-pages 的按钮文字色）→ 就写 6 位。
      //     补成 8 位的话插件不认这个格式，等于白改。
      //   形态判定（不要求是真颜色）：模板里的 `#RRGGBB` / `#RRGGBBAA` 占位
      //   也要按它的位数写回。
      var t = String(raw == null ? "" : raw).trim();
      // 8 位**真颜色**（#RRGGBBAA）：保留它原来的透明度
      if (/^#[0-9a-fA-F]{8}$/.test(t)) return hex.toUpperCase() + t.slice(7).toUpperCase();
      // 8 位**占位**（#RRGGBBAA 这种模板文字）：位数照旧写 8 位，透明度给不透明。
      // 不能直接抄占位那两位 —— "AA" 虽然长得像十六进制，但语义是假的。
      if (/^#[0-9A-Za-z]{6}[0-9A-Za-z]{2}$/.test(t)) return hex.toUpperCase() + "FF";
      return hex.toUpperCase();
    },

    // ---- inline 事件处理器（选项行）----
    /** oninput：只是把「有未保存的修改」显示出来（真正写入在 onchange / 失焦）。 */
    onOptInput: function (el) {
      this.markDirty(el);
    },
    onOptBool: function (el) {
      this.writeOption(el.dataset.path, Number(el.dataset.idx),
                       el.checked ? "true" : "false", el);
    },
    onOptSelect: function (el) {
      this.writeOption(el.dataset.path, Number(el.dataset.idx), el.value, el);
    },
    onOptList: function (el) {
      // 空输入 = 清空该数组（`[]` 在插件侧通常表示「不限」）
      var tok = this.listToken(el.value, el.dataset.rawList);
      el.dataset.rawList = tok;
      var v = this.listText(tok);
      if (el.value !== v) el.value = v;      // 回显规整后的样子
      this.writeOption(el.dataset.path, Number(el.dataset.idx), tok, el);
    },
    onOptText: function (el) {
      this.writeOption(el.dataset.path, Number(el.dataset.idx), el.value, el);
    },
    onOptNum: function (el) {
      var v = (el.value || "").trim();
      var n = Number(v);
      var mn = el.dataset.min ? Number(el.dataset.min) : null;
      var mx = el.dataset.max ? Number(el.dataset.max) : null;
      if (v === "" || isNaN(n)) {
        this.toast("请输入数字", "warn");
        this.setSave("dirty", "没有保存", "这个框里不是数字，因此没有写入文件");
        return;
      }
      var allow = String(el.dataset.allow || "").split(",")
        .filter(function (x) { return String(x).trim() !== ""; })
        .map(Number);
      var outOfRange = (mn !== null && n < mn) || (mx !== null && n > mx);
      if (outOfRange && allow.indexOf(n) < 0) {
        var hint = el.dataset.hint || "";
        var txt = hint || ((mn !== null ? mn : "…") + " – " +
                           (mx !== null ? mx : "…"));
        if (!hint && allow.length) txt += "（或 " + allow.join(" / ") + "）";
        this.toast("数值需在 " + txt + " 之间", "warn");
        this.setSave("dirty", "没有保存", "数值超出允许范围，因此没有写入文件");
        return;
      }
      // 原来是小数（文件里写的是 2.00）就按同样位数输出，别把类型写成整数
      var dec = el.dataset.decimals ? Number(el.dataset.decimals) : 0;
      if (dec > 0) {
        v = n.toFixed(dec);
        el.value = v;      // 框里也跟上（写的和显示的一致，别一个 3 一个 3.00）
      }
      this.writeOption(el.dataset.path, Number(el.dataset.idx), v, el);
    },

    /** 文件里那个数字的小数位数（"2.00" → 2，"60" → 0）。 */
    numDecimals: function (raw) {
      var t = String(raw == null ? "" : raw).trim();
      var i = t.indexOf(".");
      if (i < 0) return 0;
      var d = t.slice(i + 1).replace(/\D+$/, "");
      return d.length;
    },
    // ==================== 模组页（主 mod + 从 mod 就地叠加）====================
    /** 2026-11-01 改进项 3（用户拍板 Q1=B 全面替换）：
     *  主 mod = `Mods\<名字>` 的真实 mod（**路径引用，不复制**）；
     *  从 mod 勾选后点「部署修改」，按 data 文件树就地叠加进主 mod；
     *  被替换的原文件搬进 `Mods\_launcher_backups\<主mod>\<时间戳>\`，可精确还原。
     *  判定与写盘全在后端（configview/modwall.py），这里只做呈现与操作。
     */
    loadMods: async function () {
      var host = document.getElementById("pd-mods-body");
      host.innerHTML = '<div class="pd-skel"><i></i><i></i><i></i></div>';
      var d = null;
      try { d = await Api.get("/api/modwall"); } catch (e) { d = null; }
      if (!d) {
        host.innerHTML = '<div class="pd-empty"><b>读取失败</b>' +
          '请先在开发者模式里确认游戏目录，再点「刷新」。</div>';
        return;
      }
      this._mw = d;
      if (!d.main) { host.innerHTML = this.modsEmptyHtml(d); return; }
      host.innerHTML = this.modsViewHtml(d);
      this._planMods();
    },

    /** 空态：引导选主 mod（选文件夹 / 拖入 / 粘路径 / 直接用 Mods 里现成的）。 */
    modsEmptyHtml: function (d) {
      var avail = (d.available || []).filter(function (m) { return m.has_data; });
      var quick = avail.map(function (m) {
        return '<button class="pd-btn sm" data-main="' + esc(m.path) + '"' +
          ' onclick="PD.pickMain(this.dataset.main)">' + esc(m.name) +
          '（' + m.file_count + ' 个文件）</button>';
      }).join(" ");
      return '<div class="pd-card"><div class="pd-card-head">' +
        '<div class="pd-card-title">先选一个主 mod</div>' +
        '<div class="pd-card-desc">主 mod 就是你要玩的那套内容（比如东方太阳）。' +
        '选它的文件夹即可，程序<b>不会复制</b>它。</div></div>' +
        '<div class="pd-card-body"><div class="pd-drop" id="pd-mod-drop">' +
        '<div class="pd-drop-t" id="pd-drop-hint">' +
        '把 mod 文件夹拖到这里（会复制进 Mods）</div>' +
        '<div class="pd-drop-a">' +
        '<button class="pd-btn primary" onclick="PD.browseMain()">选择文件夹…</button>' +
        '</div>' +
        '<div class="pd-inline" style="margin-top:12px">' +
        '<input class="pd-input" id="pd-main-path" style="max-width:100%" ' +
        'placeholder="或者直接粘贴完整路径，如 H:\gamess\D2r3.29777\Mods\Eastern_Sun_Resurrected">' +
        '<button class="pd-btn sm" onclick="PD.applyMainPath()">确定</button></div>' +
        (quick ? '<div class="pd-hint-line" style="margin-top:12px">' +
                 'Mods 里已经有的：' + quick + '</div>' : '') +
        '</div></div></div>';
    },

    /** 有主 mod 时的完整视图：主 mod 卡 + 从 mod 列表 + 部署条。 */
    modsViewHtml: function (d) {
      var mi = d.main_info || {};
      var ver = (mi.version || {});
      var deployed = d.files_tracked || 0;
      var missing = d.files_missing || 0;
      var bits = [];
      if (ver.found) bits.push("v" + esc(ver.version));
      else if (ver.path) bits.push("版本未标注");
      bits.push((mi.shape || "data") + " 形态");

      // 账本说有、磁盘上已没有（换过主 mod 版本）→ 必须显示，否则玩家会以为已经部署好了
      var missLine = missing
        ? '<div class="pd-hint-line" style="color:var(--warn)">有 ' + missing +
          ' 个叠加文件已经不在这个主 mod 里了（多半是换过主 mod 版本）。' +
          '点「部署修改」会把它们重新写进去。</div>'
        : "";
      var others = (d.other_mains || []);
      var otherLine = others.length
        ? '<div class="pd-hint-line">另外这些主 mod 上也还留着叠加：' +
          others.map(function (o) { return esc(o.name) + "（" + o.files + " 个文件）"; })
                .join("、") +
          ' —— 要清干净就切回它点「全部还原」</div>'
        : "";
      // 启动时加载的 mod（default_mod）跟叠加目标不是同一个 → 叠加等于白做
      var dmod = d.default_mod || "";
      var dmodPath = String(d.mods_dir || "").replace(/[\\/]+$/, "") + "\\" + dmod;
      var misLine = (dmod && d.main && dmod !== d.main)
        ? '<div class="pd-hint-line" style="color:var(--warn)">启动时加载的是 <b>' +
          esc(dmod) + '</b>，但叠加目标还是 <b>' + esc(d.main) +
          '</b> —— 游戏里看不到叠加内容。' +
          '<button class="pd-btn sm" data-main="' + esc(dmodPath) + '"' +
          ' onclick="PD.pickMain(this.dataset.main)">把叠加目标切过去</button></div>'
        : "";

      var head = '<div class="pd-card"><div class="pd-card-head">' +
        '<div class="pd-card-title">主 mod：' + esc(d.main) +
        (ver.found ? ' <span class="pd-src mod cur">v' + esc(ver.version) + '</span>' : "") +
        '</div>' +
        '<div class="pd-card-desc pd-mono" data-ctx-path="' + esc(mi.path || "") +
        '" data-ctx-kind="dir" data-ctx-name="' + esc(d.main) + '">' +
        esc(mi.path || "") + '</div></div><div class="pd-card-body">' +
        '<div class="pd-row"><div class="r-main"><div class="r-name">' +
        bits.join(" · ") + '</div><div class="r-sub">' +
        (deployed ? ("已叠加 " + deployed + " 个文件（来自从 mod）")
                  : "还没有叠加任何从 mod") +
        '</div></div><div class="r-side">' +
        '<button class="pd-btn sm ghost" onclick="PD.browseMain()">更换</button>' +
        '</div></div>' + missLine + misLine + otherLine + '</div></div>';

      var self = this;
      var rows = (d["from"] || []).map(function (f) {
        var bad = !f.ok;
        return '<div class="pd-row' + (bad ? " miss" : "") + '"' +
          ' data-ctx-path="' + esc(f.path || "") + '" data-ctx-kind="dir"' +
          ' data-ctx-name="' + esc(f.name) + '">' +
          '<div class="r-main"><div class="r-name">' + esc(f.name) +
          (f.enabled ? ' <span class="pd-src mod cur">已勾选</span>' : "") +
          self.cfBadge(f.name) + '</div>' +
          '<div class="r-sub">' + (bad ? esc(f.why || "不可用")
            : (f.file_count + " 个文件 · " + (f.shape || "data"))) + '</div></div>' +
          '<div class="r-side">' +
          '<button class="pd-btn sm ghost" title="移除登记（不动文件）"' +
          ' data-name="' + esc(f.name) + '"' +
          ' onclick="PD.removeFrom(this.dataset.name)">移除</button>' +
          '<label class="pd-switch"><input type="checkbox" data-from="' + esc(f.name) + '"' +
          (f.enabled ? " checked" : "") + (bad ? " disabled" : "") +
          ' onchange="PD.toggleFrom(this)"><span class="track"></span>' +
          '<span class="thumb"></span></label></div></div>';
      }).join("");

      var cfBar = this.conflictBarHtml(d);

      var fromCard = '<div class="pd-card"><div class="pd-card-head">' +
        '<div class="pd-card-title">可加载的附加内容（从 mod）</div>' +
        '<div class="pd-card-desc">勾选后点「部署修改」才会写入主 mod；' +
        '排在后面的覆盖前面的。</div></div><div class="pd-card-body">' +
        cfBar +
        (rows || '<div class="pd-empty" style="padding:22px 14px">' +
          '<b>还没有从 mod</b>点下面「＋ 添加 mod」，从 Mods 里挑一个，' +
          '或把文件夹拖进来。</div>') +
        '<div class="pd-inline" style="margin-top:10px">' +
        '<button class="pd-btn sm" onclick="PD.openAddFrom()">＋ 添加 mod</button>' +
        '<button class="pd-btn sm ghost" onclick="PD.migrateLegacy()">' +
        '导入旧的源 mod</button>' +
        '</div></div></div>';

      return head + fromCard + '<div id="pd-mod-plan"></div>' +
        '<div class="pd-drop" id="pd-mod-drop" style="margin-top:14px">' +
        '<div class="pd-drop-t" id="pd-drop-hint">' +
        '也可以把 mod 文件夹拖到这里添加（会复制进 Mods）</div></div>';
    },

    /** 某个从 mod 的冲突徽标：撞了几个文件、和谁撞。
     *  勾选之前也要显示 —— 等部署完才发现覆盖错就晚了。 */
    cfBadge: function (name) {
      var cf = (this._mw && this._mw.conflicts) || {};
      var items = cf.items || [];
      if (!items.length) return "";
      var partners = {}, n = 0;
      items.forEach(function (it) {
        if ((it.sources || []).indexOf(name) < 0) return;
        n++;
        (it.sources || []).forEach(function (o) {
          if (o !== name) partners[o] = 1;
        });
      });
      if (!n) return "";
      var who = Object.keys(partners).join("、");
      var active = items.some(function (it) {
        return it.active && (it.sources || []).indexOf(name) >= 0;
      });
      return ' <span class="pd-src ' + (active ? "warn" : "") +
        '" title="和 ' + esc(who) + ' 有 ' + n + ' 个同名文件">' +
        (active ? "与 " + esc(who) + " 冲突 " + n
                : "与 " + esc(who) + " 同名 " + n) + '</span>';
    },

    /** 冲突汇总条 + 明细表（明细默认收起，点一下展开）。 */
    conflictBarHtml: function (d) {
      var cf = d.conflicts || {};
      var items = cf.items || [];
      if (!items.length) return "";
      var act = cf.active || 0;
      var head = act
        ? ('<b>' + act + '</b> 个文件被多个从 mod 同时覆盖 —— 按列表顺序，后面的赢')
        : ('<b>' + (cf.total || items.length) + '</b> 个文件有多个从 mod 同名（还没同时勾上，勾了就会互相覆盖）');
      var body = items.map(function (it) {
        var st = it.active
          ? '<span class="pd-src warn">生效中</span>'
          : '<span class="pd-src">尚未同时勾选</span>';
        return '<tr><td class="pd-mono">' + esc(it.rel) + '</td><td>' +
          esc((it.sources || []).join(" → ")) + '</td><td>' +
          '<span class="pd-src mod">' + esc(it.winner) + '</span></td><td>' + st + '</td></tr>';
      }).join("");
      return '<div class="pd-cfbar' + (act ? " warn" : "") + '">' +
        '<span class="txt">' + head + '</span>' +
        '<button class="pd-btn sm ghost" onclick="PD.toggleCf(this)">看明细</button>' +
        '</div>' +
        '<div class="pd-cfdetail" style="display:none">' +
        '<table class="pd-table"><tr><th style="width:48%">被撞的文件</th>' +
        '<th>谁在改</th><th style="width:110px">最终生效</th>' +
        '<th style="width:110px">状态</th></tr>' + body + '</table>' +
        '<div class="pd-cfnote">想让另一个赢？用每行的 ↑↓ 调顺序，' +
        '「最终生效」会跟着变。</div></div>';
    },

    toggleCf: function (btn) {
      var box = btn.closest(".pd-cfbar").nextElementSibling;
      if (!box) return;
      var open = box.style.display !== "none";
      box.style.display = open ? "none" : "";
      btn.textContent = open ? "看明细" : "收起";
    },

    /** 预览条：本次会动哪些文件（`/api/modwall/plan` 不写盘）。 */
    _planMods: async function () {
      var host = document.getElementById("pd-mod-plan");
      if (!host) return;
      var p = null;
      try { p = await Api.post("/api/modwall/plan", {}); } catch (e) { p = null; }
      if (!p) { host.innerHTML = ""; return; }
      this._lastPlan = p;
      var c = p.counts || {};
      var n = p.total || 0;
      var parts = [];
      if (c.replace) parts.push("替换 " + c.replace);
      if (c.create) parts.push("新增 " + c.create);
      if (c.switch) parts.push("换来源 " + c.switch);
      if (c.restore) parts.push("还原 " + c.restore);
      if (c.delete) parts.push("删除 " + c.delete);
      if (c.clean) parts.push("清账 " + c.clean);
      var warn = (p.warnings || []).map(function (w) {
        return (w.mod ? esc(w.mod) + "：" : "") + esc(w.why);
      }).join("；");
      host.innerHTML = '<div class="pd-actionbar"><span class="note-txt">' +
        (n ? ("本次将：" + parts.join("、") + "（共 " + n + " 个文件）")
           : "已经是最新状态，没有需要变更的文件") +
        (warn ? '<br><span style="color:var(--warn)">注意：' + warn + '</span>' : "") +
        '</span>' +
        (n ? '<button class="pd-btn sm" onclick="PD.previewMods()">看清单</button>' : '') +
        '<button class="pd-btn primary" id="pd-deploy" onclick="PD.deployMods()"' +
        (n ? '' : ' disabled') + '>部署修改</button>' +
        '<button class="pd-btn danger" onclick="PD.restoreMods()">全部还原</button></div>';
    },

    previewMods: function () {
      var p = this._lastPlan || {};
      var acts = (p.actions || []).slice(0, 60).map(function (a) {
        return "[" + a.type + "] " + a.rel + (a.mod ? ("  <- " + a.mod) : "");
      }).join("\n");
      var more = (p.total || 0) > 60 ? ("\n…还有 " + ((p.total || 0) - 60) + " 个") : "";
      window.alert("本次部署清单（前 60 条）：\n\n" + acts + more);
    },

    // ---- 主 mod ----
    pickMain: async function (path) {
      try {
        var d = await Api.post("/api/modwall/main", {path: path});
        var nm = String(path).split(/[\\/]/).pop() || path;
        // 换主 mod 不再被拦，但旧主 mod 上还留着叠加 → 如实说一句
        this.toast("主 mod 已设为：" + nm + (d && d.notice ? "；" + d.notice : ""),
                   d && d.notice ? "warn" : "ok");
        this.loadMods();
      } catch (e) { this.toast("设置主 mod 失败：" + errText(e), "err"); }
    },

    browseMain: async function () {
      var p = await this._pickFolder();
      if (p) this.pickMain(p);
    },

    applyMainPath: async function () {
      var el = document.getElementById("pd-main-path");
      var v = ((el && el.value) || "").trim().replace(/^"|"$/g, "");
      if (!v) { this.toast("先填一个路径", "warn"); return; }
      await this.pickMain(v);
    },

    /** 原生选目录（pywebview）；浏览器模式下没有这个能力就如实提示，不假装。 */
    _pickFolder: async function () {
      try {
        if (window.pywebview && window.pywebview.api && window.pywebview.api.pick_folder) {
          var r = await window.pywebview.api.pick_folder();
          return (typeof r === "string" && r) ? r : "";
        }
      } catch (e) { /* 落到提示 */ }
      // 别在这里承诺「拖进来」：模组页有拖放区，游戏目录卡只有输入框
      this.toast("当前环境选不了文件夹：把完整路径粘贴到输入框即可", "warn");
      return "";
    },

    // ---- 从 mod ----
    openAddFrom: function () {
      var d = this._mw || {};
      // 两处候选都要列：`available` 是 Mods\ 下现成的 mod；
      // `from_src` 是 mods-src\ 里还没登记的源包（含 T17 的直写包）。
      // 直写包必须标明 —— 它会**改写主 mod 里的插件文件**，不是纯数据叠加。
      var cands = [];
      ((d.available || [])).forEach(function (m) {
        if (m.has_data) {
          cands.push({name: m.name, path: m.path, kind: "data",
                      files: m.file_count, tag: "Mods 下 · 数据包"});
        }
      });
      ((d.from_src || [])).forEach(function (m) {
        cands.push({name: m.name, path: m.path, kind: m.kind,
                    files: m.file_count,
                    tag: m.kind === "direct"
                      ? ("源包 · 直写插件（目标 " + (m.direct_target || "?") + "）")
                      : "源包 · 数据包"});
      });
      if (!cands.length) {
        this.toast("没有可添加的包：把文件夹拖进来，或先放进 mods-src", "warn");
        return;
      }
      var names = cands.map(function (m, i) {
        return (i + 1) + ". " + m.name + "（" + (m.files || 0) + " 个文件 · " +
          m.tag + "）";
      }).join("\n");
      var v = window.prompt("添加哪个？\n\n" + names, "1");
      if (v == null) return;
      var m = cands[parseInt(v, 10) - 1];
      if (!m) { this.toast("序号不对", "warn"); return; }
      if (m.kind === "direct" &&
          !window.confirm("「" + m.name + "」是直写包：\n" +
            "它会替换主 mod 里的插件文件（本次 " + (m.files || 0) + " 个），" +
            "不是纯数据叠加。\n" +
            "原文件会先备份到 Mods\\_launcher_backups\\ 下，可全部还原。\n\n" +
            "继续添加？")) return;
      this.addFrom(m.path);
    },

    addFrom: async function (path) {
      try {
        await Api.post("/api/modwall/from", {path: path});
        this.toast("已添加：" + (String(path).split(/[\\/]/).pop() || ""), "ok");
        this.loadMods();
      } catch (e) { this.toast("添加失败：" + errText(e), "err"); }
    },

    removeFrom: async function (name) {
      if (!window.confirm("从列表里移除「" + name + "」？\n（只是取消登记，不会删任何文件）")) return;
      try {
        var r = await Api.post("/api/modwall/from/remove", {name: name});
        // 2026-12-13：后端分档返回，这里如实说清是哪一档（玩家要知道
        // "目录本来就没了" 与 "勾了没部署" 不是一回事）
        var tier = (r && r.removedTier) || "";
        var note = tier === "missing" ? "（目录已不存在，登记已清除）"
          : (tier === "never-deployed" ? "（勾了但没部署过）" : "");
        this.toast("已移除：" + name + note, "ok");
        this.loadMods();
      } catch (e) { this.toast("移除失败：" + errText(e), "err"); }
    },

    toggleFrom: async function (el) {
      if (!this.guardWrite()) { el.checked = !el.checked; return; }
      var en = {};
      en[el.dataset.from] = el.checked;
      try {
        await Api.post("/api/modwall/state", {enabled: en});
        this.loadMods();
      } catch (e) {
        el.checked = !el.checked;
        this.toast("保存勾选失败：" + errText(e), "err");
      }
    },

    migrateLegacy: async function () {
      try {
        var r = await Api.post("/api/modwall/migrate-legacy", {});
        this.toast((r.added && r.added.length)
          ? ("已导入 " + r.added.length + " 个旧源 mod（原路径登记，文件没动）")
          : "没有可导入的旧源 mod", "ok");
        this.loadMods();
      } catch (e) { this.toast("导入失败：" + errText(e), "err"); }
    },

    // ---- 部署 / 还原 ----
    deployMods: async function () {
      if (!this.guardWrite()) return;
      var btn = document.getElementById("pd-deploy");
      if (btn) { btn.disabled = true; btn.textContent = "部署中…"; }
      this.setSave("busy", "部署中…", "正在把从 mod 叠加进主 mod");
      try {
        var r = await Api.post("/api/modwall/deploy", {});
        var c = (r && r.counts) || {};
        var ok = !!(r && r.ok);
        this.toast(ok
          ? ("部署完成：替换 " + (c.replace || 0) + "、新增 " + (c.create || 0) +
             (c.switch ? ("、换来源 " + c.switch) : "") + " 个文件")
          : ("部署有失败项：" + ((r.failed || []).length) + " 个"), ok ? "ok" : "err");
        this.setSave(ok ? "saved" : "err", ok ? "已部署" : "部署失败",
                     (r && r.backup_dir) ? ("备份：" + r.backup_dir) : "");
        this._lastReport = r;
        this.loadMods();
        this.loadEnvInfo();
      } catch (e) {
        this.setSave("err", "部署失败", errText(e));
        this.toast("部署失败：" + errText(e), "err");
        if (btn) { btn.disabled = false; btn.textContent = "部署修改"; }
      }
    },

    restoreMods: async function () {
      if (!window.confirm("把主 mod 恢复到「没有任何从 mod」的原始状态？\n" +
                          "（被覆盖的原文件会从备份搬回，新增的会删掉）")) return;
      if (!this.guardWrite()) return;
      this.setSave("busy", "还原中…", "正在把备份搬回主 mod");
      try {
        var r = await Api.post("/api/modwall/restore", {});
        this.toast("已还原：搬回 " + (r.restored || 0) + " 个、删除 " +
                   (r.deleted || 0) + " 个文件", r.ok ? "ok" : "warn");
        this.setSave(r.ok ? "saved" : "err", r.ok ? "已还原" : "还原部分失败", "");
        this.loadMods();
      } catch (e) {
        this.setSave("err", "还原失败", errText(e));
        this.toast("还原失败：" + errText(e), "err");
      }
    },

    // ---- 拖入（用户拍板 Q2-A：拖入就复制进 Mods）----
    bindModDrop: function () {
      var self = this;
      var zone = function () { return document.getElementById("pd-mod-drop"); };
      ["dragenter", "dragover"].forEach(function (ev) {
        document.addEventListener(ev, function (e) {
          var z = zone();
          if (!z || !z.contains(e.target)) return;
          e.preventDefault();
          try { e.dataTransfer.dropEffect = "copy"; } catch (err) {}
          z.classList.add("over");
        });
      });
      document.addEventListener("dragleave", function (e) {
        var z = zone();
        if (z && z.contains(e.target)) z.classList.remove("over");
      });
      document.addEventListener("drop", async function (e) {
        var z = zone();
        if (!z || !z.contains(e.target)) return;
        e.preventDefault();
        z.classList.remove("over");
        var items = await self._collectDrop(e.dataTransfer);
        if (!items.length) {
          self.toast("没读到内容（文件夹拖拽需要桌面版）", "warn");
          return;
        }
        var total = items.reduce(function (a, it) {
          return a + ((it.file && it.file.size) || 0);
        }, 0);
        var mb = Math.round(total / 1048576);
        var role = (self._mw && self._mw.main) ? "from" : "main";
        if (mb > 200 && !window.confirm(
            "这次拖入约 " + mb + "MB，会复制进 Mods（可能要几分钟）。继续吗？")) return;
        var hint = document.getElementById("pd-drop-hint");
        if (hint) hint.textContent = "正在复制 " + items.length + " 个文件（约 " + mb + "MB）…";
        try {
          await self._uploadMod(items, role);
          self.toast("已添加（已复制进 Mods）", "ok");
          if (hint) hint.textContent = "把 mod 文件夹拖到这里";
          self.loadMods();
        } catch (err) {
          if (hint) hint.textContent = "把 mod 文件夹拖到这里";
          self.toast("复制失败：" + errText(err), "err");
        }
      });
    },

    /** 递归收集拖入的文件（带相对路径，后端据此重建目录树）。 */
    _collectDrop: async function (dt) {
      var out = [];
      var entries = [];
      var its = dt.items ? Array.prototype.slice.call(dt.items) : [];
      its.forEach(function (it) {
        var en = it.webkitGetAsEntry && it.webkitGetAsEntry();
        if (en) entries.push(en);
      });
      if (!entries.length) {
        return Array.prototype.map.call(dt.files || [], function (f) {
          return {file: f, path: f.name};
        });
      }
      var walk = function (entry, prefix) {
        return new Promise(function (resolve) {
          if (entry.isFile) {
            entry.file(function (f) {
              out.push({file: f, path: prefix + f.name});
              resolve();
            }, function () { resolve(); });
            return;
          }
          if (!entry.isDirectory) { resolve(); return; }
          var rd = entry.createReader();
          var all = [];
          var read = function () {
            rd.readEntries(function (batch) {
              if (!batch.length) {
                Promise.all(all.map(function (c) {
                  return walk(c, prefix + entry.name + "/");
                })).then(function () { resolve(); });
                return;
              }
              all = all.concat(Array.prototype.slice.call(batch));
              read();
            }, function () { resolve(); });
          };
          read();
        });
      };
      await Promise.all(entries.map(function (e) { return walk(e, ""); }));
      return out;
    },

    _uploadMod: async function (items, role) {
      var fd = new FormData();
      var rel = [];
      items.forEach(function (it) {
        fd.append("files", it.file, it.file.name);
        rel.push(it.path || it.file.name);
      });
      fd.append("rel_paths", JSON.stringify(rel));
      var r = await fetch("/api/modwall/from/import?role=" + (role || "from"),
                          {method: "POST", body: fd});
      if (!r.ok) {
        throw await r.json().catch(function () { return {detail: r.statusText}; });
      }
      return r.json();
    },

    // ==================== 插件页（全局 + 各模组，单列表 + 来源徽标）====================
    /** 2026-10-31 用户要求：现有插件按「全局插件 / mod 插件」分类显示。
     *  经确认采用**方案 C**：一张卡平铺全部（实测 185 个），每行右侧一个来源
     *  徽标（全局 / 模组名，当前模组额外标「当前」），顶部筛选 chips。
     *  数据来自 `/api/player/scopes`（一次聚合全范围，不读 PE 版本）。 */
    loadPlugins: async function () {
      var host = document.getElementById("pd-plugins-body");
      host.innerHTML = '<div class="pd-skel"><i></i><i></i><i></i></div>';
      var d = null;
      try { d = await Api.get("/api/player/scopes"); } catch (e) {}
      if (!d || !d.ok) {
        host.innerHTML = '<div class="pd-empty"><b>还没有配置 D2RLoader 目录</b>' +
          '请先切到开发者模式完成设置。</div>';
        return;
      }
      this._scopes = d;
      this.renderPlugins();
    },
    /** 来源徽标：全局用中性色，模组用强调色，当前模组额外一个「当前」角标。 */
    srcBadge: function (sc) {
      if (sc.is_global) return '<span class="pd-src glob">全局</span>';
      var cur = this.modsInfo && this.modsInfo.default_mod;
      var isCur = !!(cur && sc.mod_name === cur);
      return '<span class="pd-src mod' + (isCur ? " cur" : "") + '">' +
        esc(sc.mod_name || sc.label) + (isCur ? '<i>当前</i>' : "") + '</span>';
    },
    renderPlugins: function () {
      var host = document.getElementById("pd-plugins-body");
      var d = this._scopes;
      if (!d) return;
      var self = this;
      var kw = (document.getElementById("pd-plugin-search").value || "").trim().toLowerCase();
      var filt = this._scopeFilter || "";
      var scopes = (d.scopes || []).filter(function (s) {
        return !filt || s.key === filt;
      });
      var total = 0, shown = 0, onN = 0;
      var rows = [];
      scopes.forEach(function (sc) {
        total += sc.stats.total;
        onN += sc.stats.enabled;
        (sc.plugins || []).forEach(function (p) {
          if (kw && ((p.display_name || "") + " " + (p.name || "") + " " +
                     (p.stem || "")).toLowerCase().indexOf(kw) < 0) return;
          shown++;
          var nm = p.display_name || p.stem || p.name;
          var fpath = (sc.plugins_dir ? sc.plugins_dir.replace(/[\\/]+$/, "") + "/" : "") + p.name;
          rows.push('<div class="pd-row" data-row="' + esc(sc.key + "::" + p.name) + '"' +
            ' data-ctx-path="' + esc(fpath) + '" data-ctx-name="' + esc(nm) + '">' +
            '<div class="r-main"><div class="r-name">' + esc(nm) + ' ' +
            self.srcBadge(sc) + '</div>' +
            '<div class="r-sub pd-mono">' + esc(p.name) + '</div>' +
            '</div><div class="r-side"><label class="pd-switch">' +
            '<input type="checkbox" data-plugin="' + esc(p.name) + '" data-scope="' +
            esc(sc.key) + '"' + (p.enabled ? " checked" : "") +
            ' onchange="PD.onTogglePlugin(this)"><span class="track"></span>' +
            '<span class="thumb"></span></label></div></div>');
        });
      });

      var chips = '<button class="pd-chipf' + (filt ? "" : " on") +
        '" data-filt="" onclick="PD.filterScope(this)">全部 ' + (d.stats.total || 0) + '</button>';
      (d.scopes || []).forEach(function (s) {
        chips += '<button class="pd-chipf' + (filt === s.key ? " on" : "") +
          '" data-filt="' + esc(s.key) + '" onclick="PD.filterScope(this)">' +
          (s.is_global ? "全局" : esc(s.mod_name || s.label)) + ' ' + s.stats.total +
          '</button>';
      });

      var body = rows.length
        ? '<div class="pd-card"><div class="pd-card-body">' + rows.join("") + '</div></div>'
        : '<div class="pd-empty"><b>' +
          (kw ? "没有匹配「" + esc(kw) + "」的插件" : "这个来源下还没有插件") + '</b>' +
          (kw ? "换个关键词，或切到「全部」再找" : "换一个来源试试") + '</div>';
      host.innerHTML = '<div class="pd-chips" id="pd-scope-chips">' + chips + '</div>' + body +
        '<div class="pd-sub" style="margin-top:-6px">' +
        (filt || kw ? "当前显示 " + shown + " / " + total + " 个插件" : "共 " + total + " 个插件") +
        ' · 已启用 ' + onN + ' / ' + total +
        ' · 全局插件一直生效，模组自带的插件只在启动该模组时加载</div>';
    },
    /** 来源筛选 chips（全部 / 全局 / 各模组）。 */
    filterScope: function (el) {
      this._scopeFilter = el.dataset.filt || "";
      document.querySelectorAll(".pd-chipf").forEach(function (b) {
        b.classList.toggle("on", b === el);
      });
      this.renderPlugins();
    },
    /** 单行启停（带 scope —— 模组插件要写到那个模组的 plugins 目录里）。 */
    onTogglePlugin: async function (el) {
      if (!this.guardWrite()) { el.checked = !el.checked; return; }
      try {
        await Api.post("/api/plugins/toggle",
                       {name: el.dataset.plugin, enable: el.checked,
                        scope: el.dataset.scope || null});
        this.toast((el.checked ? "已启用：" : "已停用：") + el.dataset.plugin, "ok");
        await this.loadPlugins();
      } catch (e) {
        el.checked = !el.checked;
        this.toast("切换失败：" + errText(e), "err");
      }
    },

    // ==================== 导出 / 导入配置包 ====================
    /** 两栏：左边选内容导出，右边贴路径预览再导入。
     *  包内结构与数据目录一致，所以「导入」本质就是按相对路径合并。 */
    loadSync: function () {
      var host = document.getElementById("pd-sync-body");
      if (!host) return;
      var parts = [
        {id: "config", t: "插件配置（全局）", p: "d2rloader/config", d: "你在各插件里调的所有参数", on: true},
        // 中文名主体在程序自带的 10 份声明里：带本体就自带，只发 zip 才需要
        // 连内置一起带（后端会按有没有带本体自动决定带多少）
        {id: "decls", t: "中文名与优化界面", p: "player-options + 内置声明",
         d: "对方用你发的本体就自带；只发 zip 时靠它", on: true},
        {id: "favorites", t: "常用配置与收藏", p: "favorites.json",
         d: "侧栏「常用配置」的书签 + 收藏的固定种子", on: true},
        // ★ 2026-11-22（用户要求：导入按部署状态同步从 mod）：导出的是
        //   **净版账本**（只有从 mod 名单、开关与顺序）—— 绝对路径与部署
        //   记录都不带；接收者导入时会先取消自己的已部署项，再按这份清单
        //   重建（path 用接收者自己的 mods-src），最后只部署包里标记已部署
        //   的项。所以可以放心默认勾选。
        {id: "modwall", t: "从 mod 部署状态", p: "modwall.json",
         d: "从 mod 名单与开关（净版：不含路径与部署记录）—— 对方导入会自动按它同步部署", on: true},
        {id: "overrides", t: "插件中文名", p: "name_overrides.json", d: "可选：对方的插件列表也变中文", on: false},
        {id: "mods_src", t: "从 mod 原件", p: "mods-src", d: "体积可能很大（GB 级），要叠同一套才需要", on: false},
        // ★ 2026-11-22：运行时已启用的全局插件（DLL 本体）也打进包——
        //   以前只带配置，对方拿到配置没有插件本体，插件根本不加载。
        //   导出时按 SHA256 去重（同一 DLL 两个名字只收一份）；导入时再与
        //   对方已有的插件按内容指纹比对，相同即跳过，避免重复注册。
        {id: "plugins", t: "已启用的全局插件", p: "d2rloader/plugins",
         d: "插件 DLL 本体（按内容指纹去重）—— 对方导入后插件直接可用", on: true},
        {id: "exe", t: "程序本体", p: "D2RLoader管理器.exe", d: "对方没有启动器时才勾", on: false}
      ];
      var rows = parts.map(function (x) {
        return '<label class="pd-pkitem"><input type="checkbox" data-part="' + x.id + '"' +
          (x.on ? " checked" : "") + '><span class="pk-txt">' +
          '<span class="pk-t">' + esc(x.t) + '</span>' +
          '<span class="pk-p mono">' + esc(x.p) + '</span>' +
          '<span class="pk-d">' + esc(x.d) + '</span></span></label>';
      }).join("");
      host.innerHTML =
        '<div class="pd-twocol">' +
        '<div class="pd-card"><div class="pd-card-head">' +
        '<div class="pd-card-title">导出配置包</div>' +
        '<div class="pd-card-desc">打成一个文件夹给对方，里面带一份「说明.txt」</div>' +
        '</div><div class="pd-card-body">' +
        '<div class="pd-pklist">' + rows + '</div>' +
        '<div class="pd-hint-line">settings.json 不会进包 —— 那里是你的绝对路径，发过去对方路径全错。</div>' +
        '<button class="pd-btn primary" style="width:100%;margin-top:10px" ' +
        'onclick="PD.exportPack(this)">生成配置包</button>' +
        '<div id="pd-pk-out" style="margin-top:10px"></div>' +
        '</div></div>' +
        '<div class="pd-card"><div class="pd-card-head">' +
        '<div class="pd-card-title">导入配置包</div>' +
        '<div class="pd-card-desc">先贴路径预览，看清楚再确认</div>' +
        '</div><div class="pd-card-body">' +
        '<div class="pd-inline"><input class="pd-input" id="pd-pk-in" ' +
        'style="max-width:100%" placeholder="把「配置包-…」文件夹的完整路径粘到这里">' +
        '<button class="pd-btn sm" onclick="PD.previewPack(this)">预览</button></div>' +
        '<div id="pd-pk-res" style="margin-top:10px"></div>' +
        '</div></div></div>' +
        '<div class="pd-hint-line" style="margin-top:12px">' +
        '包里的 <span class="pd-mono">d2rloader/config</span> 会落到<b>游戏目录</b>，' +
        '其余落到本启动器的数据目录 —— 两边路径规则不同，程序已经替你分好了。</div>' +
        // ★ 2026-12-13（设计审查需求 1）：诊断包。**不改导出/导入**（你说的「保留原样」），
        //   只在下面多一张卡 —— 崩溃时玩家只需要「勾一下、生成、把 zip 发给我们」。
        '<div class="pd-card" style="margin-top:14px"><div class="pd-card-head">' +
        '<div class="pd-card-title">诊断包（给开发者）</div>' +
        '<div class="pd-card-desc">游戏崩了、卡了、某个功能不对？把日志和崩溃报告打成一份' +
        '发给我们 —— 不用你会看日志</div>' +
        '</div><div class="pd-card-body" id="pd-diag-body">' +
        '<div class="pd-skel"><i></i><i></i><i></i></div></div></div>';
      this.loadDiagnostics();
    },

    /** 诊断包：先扫描（只读）拿到各组体积，再按勾选打包。 */
    loadDiagnostics: async function () {
      var host = document.getElementById("pd-diag-body");
      if (!host) return;
      var d = null;
      try { d = await Api.post("/api/player/diagnostics/scan", {}); } catch (e) {}
      if (!d || !d.ok) {
        host.innerHTML = '<div class="pd-empty">' +
          esc((d && d.reason) || "读不到日志目录") +
          '<br>这不影响游戏，缺日志时也可以只勾「环境信息」。</div>';
        return;
      }
      var rows = (d.items || []).map(function (it) {
        var head = (it.group === "plugins")
          ? it.label + "（" + it.count + " 个）" : it.label;
        var tail = (it.group === "env")
          ? "自动生成，不含路径"
          : (Math.round((it.bytes || 0) / 1024) + " KB");
        // 没找到文件的组不预勾（勾了也是空包，玩家会以为坏了）
        var on = it.group === "env" ? true : (it.count > 0);
        return '<label class="pd-pkitem"><input type="checkbox" data-diag="' +
          esc(it.group) + '"' + (on ? " checked" : "") + '><span class="pk-txt">' +
          '<span class="pk-t">' + esc(head) + '</span>' +
          '<span class="pk-p mono">' + esc(tail) + '</span></span></label>';
      }).join("");
      var total = Math.round((d.totalBytes || 0) / 1024);
      host.innerHTML = '<div class="pd-pklist">' + rows + '</div>' +
        '<div class="pd-hint-line">预计 ' + total + ' KB · 已自动替换用户名与绝对路径' +
        '（密钥只写「是否已配置」，不写值）</div>' +
        '<button class="pd-btn primary" style="width:100%;margin-top:10px" ' +
        'onclick="PD.makeDiagnostics(this)">生成诊断包</button>' +
        '<div id="pd-diag-out" style="margin-top:10px"></div>';
    },

    makeDiagnostics: async function (btn) {
      var parts = [];
      document.querySelectorAll("[data-diag]").forEach(function (el) {
        if (el.checked) parts.push(el.dataset.diag);
      });
      if (!parts.length) { this.toast("至少勾一样", "warn"); return; }
      btn.disabled = true; btn.textContent = "正在打包…";
      try {
        var r = await Api.post("/api/player/diagnostics/export", {include: parts});
        var kb = Math.round((r.bytes || 0) / 1024);
        var notes = (r.notes || []).slice(0, 8).map(function (n) {
          return '<div class="pd-hint-line" style="color:var(--text2)">· ' +
            esc(n) + '</div>';
        }).join("");
        document.getElementById("pd-diag-out").innerHTML =
          '<div class="pd-hint-line">已生成 <b>' + esc(r.zipName || "") + '</b>（' +
          (kb > 1024 ? (Math.round(kb / 1024) + " MB") : (kb + " KB")) +
          '，' + (r.entries || 0) + ' 个条目）—— 把这个文件发给我们即可</div>' +
          notes +
          '<button class="pd-btn sm" style="margin-top:8px" ' +
          'onclick="PD.revealPack(this)" data-path="' + esc(r.zipPath) +
          '">打开文件夹</button>';
        this.toast("诊断包已生成", "ok");
      } catch (e) {
        this.toast("生成失败：" + errText(e), "err");
      } finally {
        btn.disabled = false; btn.textContent = "生成诊断包";
      }
    },

    exportPack: async function (btn) {
      // ★ 导出读的是磁盘文件 —— 防抖队列里的改动先落盘，否则不会进包
      if (this.flushPendingSaves) { try { await this.flushPendingSaves(); } catch (e0) {} }
      var parts = [];
      document.querySelectorAll("[data-part]").forEach(function (el) {
        if (el.checked) parts.push(el.dataset.part);
      });
      if (!parts.length) { this.toast("至少勾一样", "warn"); return; }
      var out = document.getElementById("pd-pk-out");
      btn.disabled = true; btn.textContent = "正在打包…";
      try {
        var r = await Api.post("/api/export-pack", {include: parts});
        var kb = Math.round((r.bytes || 0) / 1024);
        var notes = (r.notes || []).map(function (n) {
          return '<div class="pd-hint-line" style="color:#E8C36B">· ' + esc(n) + '</div>';
        }).join("");
        // ★ 2026-11-03：光有「没放进去的」列表不够 —— 用户看到一句「跳过了」
        //   完全不知道中文名到底带没带。把后端算好的「包含内容」也列出来，
        //   两边对照才看得懂。
        var plist = (r.parts || []).map(function (p) {
          return '<div class="pd-hint-line" style="color:var(--text2)">· ' +
            esc(p) + '</div>';
        }).join("");
        out.innerHTML = '<div class="pd-pkdone"><b>已生成</b>' +
          '<div class="pd-mono">' + esc(r.path) + '</div>' +
          '<div class="pd-hint-line">配置包：<b>' + esc(r.zip_name || "") + '</b>（' +
          (kb > 1024 ? (Math.round(kb / 1024) + " MB") : (kb + " KB")) +
          '）· 把它拖进启动器窗口就能导入</div>' +
          (plist ? '<div class="pd-pkh-sec">包含内容</div>' + plist : "") +
          (notes ? '<div class="pd-pkh-sec warn">没放进去的</div>' + notes : "") +
          '<button class="pd-btn sm" style="margin-top:8px" ' +
          'onclick="PD.revealPack(this)" data-path="' + esc(r.path) + '">打开文件夹</button></div>';
        this.toast("配置包已生成", "ok");
      } catch (e) {
        this.toast("导出失败：" + errText(e), "err");
      } finally {
        btn.disabled = false; btn.textContent = "生成配置包";
      }
    },

    /** 渲染「将覆盖 / 新增 / 跳过」预览卡片（手动预览与拖拽导入共用）。 */
    renderPackPreview: function (r, path) {
      var res = document.getElementById("pd-pk-res");
      if (!res) return;
      var c = r.counts || {};
      var items = (r.items || []).map(function (a) {
        var tag = a.action === "overwrite"
          ? '<span class="pd-src warn">覆盖</span>'
          : (a.action === "create" ? '<span class="pd-src ok">新增</span>'
            : (a.action === "merge"
               ? '<span class="pd-src ok">合并</span>'
               : '<span class="pd-src">跳过</span>'));
        // 合并项没有「文件」概念，把说明写出来，别只显示一个文件名
        var name = a.summary
          ? (esc(a.summary) + ' <span class="pd-hint-line">' + esc(a.rel) + '</span>')
          : esc(a.rel);
        return '<tr><td class="pd-mono">' + name + '</td><td>' + tag + '</td></tr>';
      }).join("");
      var title = r.zip_name ? ('配置包「' + esc(r.zip_name) + '」') : "";
      var mergeTxt = c.merge ? (' · 合并 ' + c.merge) : "";
      res.innerHTML = '<div class="pd-pkprev"><b>' + title + ' 将覆盖 ' + (c.overwrite || 0) +
        ' · 新增 ' + (c.create || 0) + ' · 跳过 ' + (c.skip || 0) + mergeTxt +
        '</b>（共 ' + (r.total || 0) + ' 个）</div>' +
        '<div class="pd-pklist-scroll"><table class="pd-table">' + items + '</table></div>' +
        '<div class="pd-hint-line">内容相同的文件自动跳过，不会重复写盘；导入不再自动生成整份备份（预览看清再确认）。</div>' +
        '<button class="pd-btn primary" style="width:100%;margin-top:10px" ' +
        'data-path="' + esc(path) + '" onclick="PD.doImportPack(this)">确认导入</button>';
    },

    /** 拖进窗口的 zip → 上传解包 → 预览 → 一次确认 → 导入。
     *  为什么还要确认一次：覆盖的是玩家自己的配置，手滑拖错文件也得有回头路。 */
    dropPack: async function (file) {
      if (!/\.zip$/i.test(file.name)) {
        this.toast("只认 .zip 配置包（文件夹请先压成 zip）", "warn");
        return;
      }
      this.goPage("sync");
      // ★ 2026-11-23（用户要求"丢压缩包的时候就要弹出提示"）：**拖进 zip 的
      //   一瞬间**就上全屏蒙层 —— 上传（大包几十秒）+ 解包期间界面无响应，
      //   没提示会被当成卡死。确认弹窗是原生对话框永远置顶，不受蒙层影响。
      this._packMask(true, "正在读取配置包…");
      var res = document.getElementById("pd-pk-res");
      if (res) res.innerHTML = '<div class="pd-hint-line">正在读取「' +
        esc(file.name) + '」…</div>';
      try {
        var fd = new FormData();
        fd.append("file", file);
        var resp = await fetch("/api/import-pack/upload", {method: "POST", body: fd});
        var data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || "上传失败");
        this._packMask(false);         // 读取完成：先撤蒙层，让玩家看清预览
        this.renderPackPreview(data, data.extract_dir);
        var c = data.counts || {};
        var go = window.confirm("识别到配置包：\n" + file.name + "\n\n" +
          "将覆盖 " + (c.overwrite || 0) + " 个、新增 " + (c.create || 0) +
          " 个文件（内容相同的自动跳过）。\n\n现在导入吗？");
        if (go) {
          // 确认后蒙层由 importPackPath 重新挂上（标题切到"正在导入…"）
          await this.importPackPath(data.extract_dir);
        } else {
          this._packMask(false);
        }
      } catch (e) {
        this.toast("配置包读取失败：" + errText(e), "err");
        this._packMask(false);
      }
    },

    /** 绑定「拖文件进窗口」——只有拖的是文件才拦，正常拖选文字不受影响。 */
    bindPackDrop: function () {
      var self = this;
      var depth = 0;
      function hasFiles(e) {
        var t = e.dataTransfer && e.dataTransfer.types;
        return t && Array.prototype.indexOf.call(t, "Files") >= 0;
      }
      window.addEventListener("dragenter", function (e) {
        if (!hasFiles(e)) return;
        e.preventDefault();
        depth++;
        document.body.classList.add("pd-dragging");
      });
      window.addEventListener("dragover", function (e) {
        if (!hasFiles(e)) return;
        e.preventDefault();      // 不拦的话浏览器会直接把 zip 当成下载打开
        e.dataTransfer.dropEffect = "copy";
      });
      window.addEventListener("dragleave", function (e) {
        if (!hasFiles(e)) return;
        depth = Math.max(0, depth - 1);
        if (!depth) document.body.classList.remove("pd-dragging");
      });
      window.addEventListener("drop", function (e) {
        if (!hasFiles(e)) return;
        e.preventDefault();
        depth = 0;
        document.body.classList.remove("pd-dragging");
        var f = e.dataTransfer.files && e.dataTransfer.files[0];
        if (f) self.dropPack(f);
      });
    },

    /** 启动时若带了「拖到 exe 上」的配置包，这里把结果告诉玩家（取一次就清）。 */
    checkPackFlash: async function () {
      try {
        var r = await Api.get("/api/pack/flash");
        var f = (r && r.flash) || {};
        if (!f || !f.name) return;
        if (f.ok === false) {
          this.toast("配置包导入失败（" + f.name + "）：" + (f.error || ""), "err");
          return;
        }
        var c = f.counts || {};
        this.toast("已导入配置包「" + f.name + "」：覆盖 " + (c.overwrite || 0) +
                   "、新增 " + (c.create || 0), "ok");
      } catch (e) { /* 没有 flash 就什么都不做 */ }
    },

    /** 真正执行导入（按钮与拖拽都走它）。
     *  ★ 2026-11-22（用户要求"导入给个明显的加载提示防止误操作"）：全屏蒙层
     *  —— 导入要写大量文件 + 同步从 mod 部署（取消已部署 → 重建 → 重新部署），
     *  期间界面不响应，没有醒目提示会被当成卡死去重复点击或关页面。 */
    _packMask: function (on, title) {
      var id = "pd-pack-busy";
      var old = document.getElementById(id);
      if (!on) { if (old) old.remove(); return; }
      var t = title || "正在导入配置包…";
      if (old) {                       // 幂等：蒙层已开就只更新阶段标题
        var ot = old.querySelector(".pk-busy-t");
        if (ot) ot.textContent = t;
        return;
      }
      var m = document.createElement("div");
      m.id = id;
      m.innerHTML =
        '<div class="pk-busy-box">' +
        '<div class="pk-busy-spin"></div>' +
        '<div class="pk-busy-t"></div>' +
        '<div class="pk-busy-d">正在同步插件配置与从 mod 部署状态<br>' +
        '（取消本机已部署 → 按包内清单重建 → 重新部署 → 写入配置）<br>' +
        '文件较多时可能需要十几秒</div>' +
        '<div class="pk-busy-w">请勿关闭页面或重复点击</div>' +
        '</div>';
      m.querySelector(".pk-busy-t").textContent = t;
      document.body.appendChild(m);
    },

    importPackPath: async function (path) {
      this._packMask(true, "正在导入配置包…");
      try {
        var r = await Api.post("/api/import-pack", {path: path, dry_run: false});
        var c = r.counts || {};
        this.toast("导入完成：覆盖 " + (c.overwrite || 0) + "、新增 " + (c.create || 0), "ok");
        var res = document.getElementById("pd-pk-res");
        if (res) {
          res.innerHTML = '<div class="pd-pkdone"><b>已导入</b>' +
            '<div class="pd-hint-line">覆盖 ' + (c.overwrite || 0) + ' · 新增 ' +
            (c.create || 0) + ' · 跳过 ' + (c.skip || 0) + '</div>' +
            (r.backup_dir ? '<div class="pd-hint-line">原文件已备份到 ' +
              esc(r.backup_dir) + '</div>' : "") +
            '<div class="pd-hint-line">如果包里带了从 mod，记得去「模组」页点一次「部署修改」。' +
            ' 配置页按 F5 刷新一下就能看到新值。</div></div>';
        }
        return true;
      } catch (e) {
        this.toast("导入失败：" + errText(e), "err");
        return false;
      } finally {
        this._packMask(false);
      }
    },

    revealPack: async function (btn) {
      try {
        await Api.post("/api/reveal", {path: btn.dataset.path});
      } catch (e) { this.toast("打不开：" + errText(e), "err"); }
    },

    previewPack: async function (btn) {
      // ★ 导入有 disk_sig 冲突检查 —— 先把防抖队列落盘，避免 409
      if (this.flushPendingSaves) { try { await this.flushPendingSaves(); } catch (e0) {} }
      var inp = document.getElementById("pd-pk-in");
      var path = (inp && inp.value || "").trim().replace(/^"|"$/g, "");
      var res = document.getElementById("pd-pk-res");
      if (!path) { this.toast("先贴一个文件夹路径", "warn"); return; }
      btn.disabled = true; btn.textContent = "读取中…";
      try {
        var r = await Api.post("/api/import-pack", {path: path, dry_run: true});
        this.renderPackPreview(r, path);
      } catch (e) {
        res.innerHTML = '<div class="pd-empty"><b>读取失败</b>' + esc(errText(e)) + '</div>';
      } finally {
        btn.disabled = false; btn.textContent = "预览";
      }
    },

    doImportPack: async function (btn) {
      btn.disabled = true; btn.textContent = "导入中…";
      var ok = await this.importPackPath(btn.dataset.path);
      if (!ok) { btn.disabled = false; btn.textContent = "确认导入"; }
    },

    // ==================== 常用配置（导航二级页） ====================
    /** 勾选状态回填：当前这份配置在不在「常用」里。 */
    syncFavFlag: function (path) {
      var el = document.getElementById("pd-fav-flag");
      if (!el) return;
      var items = (this._quick && this._quick.items) || [];
      el.checked = items.some(function (x) { return x.path === path; });
    },

    /** 配置页那一行勾选：加/删一条书签（只动书签，不碰文件）。 */
    toggleFav: async function (el) {
      var path = this._saveTarget;
      if (!path) return;
      var label = this._cfgTitle || "";
      var items = ((this._quick && this._quick.items) || []).map(function (x) {
        return {path: x.path, label: x.label};
      });
      if (el.checked) {
        if (!items.some(function (x) { return x.path === path; })) {
          items.push({path: path, label: label});
        }
      } else {
        items = items.filter(function (x) { return x.path !== path; });
      }
      try {
        await Api.post("/api/player/quick-configs", {items: items});
        await this.loadQuick();
        this.toast(el.checked
          ? ("已放进常用：" + (label || "这份配置"))
          : "已从常用里移除（文件没动）", el.checked ? "ok" : "warn");
      } catch (e) {
        el.checked = !el.checked;
        this.toast("保存失败：" + errText(e), "err");
      }
    },

    /** 常用配置页：只显示中文名 + 一句来源说明，不出现任何文件名后缀。 */
    loadFav: async function () {
      var host = document.getElementById("pd-fav-body");
      if (!host) return;
      host.innerHTML = '<div class="pd-skel"><i></i><i></i><i></i></div>';
      var d = await this.loadQuick();
      var meta = {};
      ((d && d.available) || []).forEach(function (a) {
        meta[a.path] = {title: a.title || a.plugin || "",
                        scope: a.scope || "", hasDecl: !!a.has_decl};
      });
      var items = (d && d.items) || [];
      if (!items.length) {
        host.innerHTML = '<div class="pd-empty"><b>还没有常用配置</b>' +
          '到「配置」页挑一个插件，勾上「放进常用配置」，这里就会出现它。</div>';
        return;
      }
      var rows = items.map(function (it) {
        var m = meta[it.path] || {};
        // 中文名优先：声明标题 > 加进来时记的名字 > 「这个配置文件」
        var nm = m.title || it.label || "这个配置文件";
        var where = m.scope ? (" · " + m.scope) : "";
        return '<button class="pd-favitem' + (it.exists ? "" : " miss") + '"' +
          ' data-path="' + esc(it.path) + '" data-label="' + esc(nm) + '"' +
          ' data-ctx-path="' + esc(it.path) + '" data-ctx-name="' + esc(nm) + '"' +
          ' onclick="PD.openFav(this.dataset.path, this.dataset.label)">' +
          '<span class="ic"><svg width="16" height="16" viewBox="0 0 24 24" ' +
          'fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round">' +
          '<path d="M12 3.6l2.6 5.3 5.85.85-4.23 4.12 1 5.83L12 16.97l-5.22 2.73 ' +
          '1-5.83L3.55 9.75l5.85-.85z"/></svg></span>' +
          '<span class="txt"><span class="t1">' + esc(nm) + '</span>' +
          '<span class="t2">' + (it.exists
            ? ("点一下打开" + where + ' · 改完立刻生效')
            : "这个文件已经不在了（点 × 移除）") + '</span></span>' +
          '<span class="x" title="从常用里移除（不删文件）" ' +
          'data-path="' + esc(it.path) + '" ' +
          'onclick="event.stopPropagation();PD.removeFav(this.dataset.path)">×</span>' +
          '</button>';
      }).join("");
      host.innerHTML = '<div class="pd-favlist">' + rows + '</div>' +
        '<div class="pd-hint-line" style="margin-top:12px">' +
        '要增减就回「配置」页勾那一行；这里的 × 只删书签，不动文件。</div>';
      this.updateFavCount(items.length);
    },

    updateFavCount: function (n) {
      var el = document.getElementById("pd-fav-cnt");
      if (!el) return;
      if (n > 0) { el.textContent = n; el.style.display = ""; }
      else { el.style.display = "none"; }
    },

    /** 从常用里移除（这里只动书签）。 */
    removeFav: async function (path) {
      await this.removeQuick(path);
      await this.loadFav();
    },

    /** 点进来 → 切到配置页并直接打开这一份。 */
    openFav: function (path, label) {
      var self = this;
      document.querySelectorAll(".pd-nav").forEach(function (n) { n.classList.remove("on"); });
      document.querySelectorAll(".pd-page").forEach(function (p) { p.classList.remove("on"); });
      var nav = document.querySelector('.pd-nav[data-page="config"]');
      if (nav) nav.classList.add("on");
      var pg = document.getElementById("pd-config");
      if (pg) pg.classList.add("on");
      this._quickInject = {path: path, label: label || ""};
      this.syncFolderBtn();
      this.loadConfig();
    },

    // ==================== 过滤器页（ESR「选择过滤器」移植，2026-12-10）====================
    // 语义**逐条照抄** ESR（`MainWindow.xaml.cs:151-250`）：
    //   - 列表第一项是伪条目「不用过滤器」（activeFilter = ""）；
    //   - 选中某项只写 `activeFilter`，**不动 levels**；
    //   - 档位下拉显示的是「状态里记的档位，否则该过滤器的 defaultLevel」；
    //   - 换档位只写 `levels[filterId]`，不动文件本身；
    //   - 两个开关写 `playSounds` / `chatNotifications`；
    //   - 选了「不用过滤器」时，档位与两个开关**不可用**（照抄 ESR 的 IsEnabled 规则）。
    //
    // ★ 2026-12-10 用户反馈「点击切换过滤器反应非常慢」→ 改成
    //   **本地暂存 + 显式保存**：
    //   点选 / 切档 / 拨开关只改前端内存（`this._lfDraft`），**一个请求都不发**，
    //   页面立刻重绘 —— 「点一下卡一秒」的感觉直接没了；
    //   改完点页面底部的「保存」按钮，才**一次性**写盘（后端一个端点写完）。
    //   写盘在**游戏运行中也生效**（游戏侧插件实时读 selection.json）。
    loadFilters: async function () {
      var host = document.getElementById("pd-filters-body");
      if (!host) return;
      host.innerHTML = '<div class="pd-skel"><i></i><i></i><i></i></div>';
      var d = null;
      try {
        d = await Api.get("/api/player/lootfilters?mod=" +
          encodeURIComponent(this._lfMod || ""));
      } catch (e) {
        host.innerHTML = '<div class="pd-empty"><b>读不到过滤器</b>' +
          esc(errText(e)) + '</div>';
        return;
      }
      this._lf = d;
      this._lfDraft = null;      // 重新读盘 = 放弃未保存的修改
      this.renderFilters(d);
    },

    /** 当前「待保存」的选择状态（没有草稿时按服务端状态建一份）。
     *
     *  字段与 `selection.json` 一一对应：activeFilter / levels /
     *  playSounds / chatNotifications。
     */
    lfDraft: function () {
      if (!this._lfDraft) {
        var d = this._lf || {};
        var sel = d.selection || {};
        var lv = {};
        Object.keys(sel.levels || {}).forEach(function (k) {
          lv[k] = sel.levels[k];
        });
        this._lfDraft = {
          // ★ 2026-12-10：用**磁盘上的原值** `sel.activeFilter`，不是推导出来的
          //   `active_id`。磁盘上可能留着「已经被删掉的过滤器」的陈旧条目
          //   （ESRLauncher 允许这种条目存在），`active_id` 会把它当成
          //   「没选过」→ 一保存就把别人的状态悄悄清掉了。用原值 = 不擅自动。
          activeFilter: sel.activeFilter || "",
          levels: lv,
          playSounds: sel.playSounds !== false,
          chatNotifications: sel.chatNotifications !== false
        };
      }
      return this._lfDraft;
    },

    /** 某个过滤器当前该用第几档（**前端算**，照抄服务端
     *  `lootfilters.effective_level` 的回落顺序：状态里记的 →
     *  defaultLevel → 第一档）。 */
    lfLevelOf: function (f, dr) {
      var lv = (f && f.levels) || [];
      if (!lv.length) return 0;
      var ids = lv.map(function (l) { return l.id; });
      var want = (dr.levels || {})[f.id];
      if (ids.indexOf(want) >= 0) return want;
      if (ids.indexOf(f.default_level) >= 0) return f.default_level;
      return ids[0];
    },

    /** 草稿与服务端状态有没有出入（有 = 有未保存的修改）。
     *
     *  ★ 基线一律取**磁盘原值**（`sel.*`），不取推导值：
     *   `sel.playSounds` 缺省时等于「开」（与后端一致），不能拿 `!!undefined`
     *   去比 —— 那会让页面一进来就显示「有未保存的修改」。
     */
    lfDirty: function () {
      var d = this._lf;
      if (!d || !this._lfDraft) return false;
      var sel = d.selection || {};
      var dr = this._lfDraft;
      if ((dr.activeFilter || "") !== (sel.activeFilter || "")) return true;
      if (!!dr.playSounds !== (sel.playSounds !== false)) return true;
      if (!!dr.chatNotifications !== (sel.chatNotifications !== false)) return true;
      var a = dr.levels || {}, b = sel.levels || {};
      var ka = Object.keys(a), kb = Object.keys(b);
      if (ka.length !== kb.length) return true;
      for (var i = 0; i < ka.length; i++) {
        if (a[ka[i]] !== b[ka[i]]) return true;
      }
      return false;
    },

    /** 只刷新底部操作条（不重绘整页 —— 拨开关时不打断焦点/滚动）。 */
    lfRefreshBar: function () {
      var dirty = this.lfDirty();
      var btn = document.getElementById("pd-lf-save");
      var hint = document.getElementById("pd-lf-dirty");
      var dis = document.getElementById("pd-lf-discard");
      if (btn) {
        btn.disabled = !dirty;
        btn.textContent = dirty ? "保存改动" : "已保存";
        if (dirty) { btn.classList.add("primary"); }
        else { btn.classList.remove("primary"); }
      }
      if (dis) dis.disabled = !dirty;
      if (hint) {
        hint.textContent = dirty ? "有未保存的修改" : "";
        hint.style.display = dirty ? "" : "none";
      }
    },

    /** 底部操作条（提示文案 + 保存 / 放弃）。 */
    lfBarHtml: function (d) {
      var dirty = this.lfDirty();
      return '<div class="pd-actionbar"><span class="note-txt">' +
        esc(d.note || "") + '</span>' +
        '<span class="pd-lf-dirty" id="pd-lf-dirty"' +
        (dirty ? '' : ' style="display:none"') + '>有未保存的修改</span>' +
        '<span class="pd-lf-btns">' +
        '<button class="pd-btn ghost" id="pd-lf-discard"' +
        (dirty ? '' : ' disabled') +
        ' onclick="PD.discardLootFilters()">放弃修改</button>' +
        '<button class="pd-btn primary" id="pd-lf-save"' +
        (dirty ? '' : ' disabled') +
        ' onclick="PD.saveLootFilters()">保存改动</button>' +
        '</span></div>';
    },

    // ==================== 过滤器：导入 / 复制 / 移除 / 打开目录（P2）====================

    /** 当前「展开着的那一条」（= 草稿里选中的过滤器）。
     *
     *  ESR 的「复制 / 移除」作用在 `LbFilters.SelectedItem` 上；
     *  我们的页面没有独立的「选中」概念 —— 展开的那一条就是当前对象。
     *  返回 null = 现在展开的是「不用过滤器」或没展开任何一条。
     */
    lfCurrent: function () {
      var dr = this.lfDraft();
      var fid = (dr && dr.activeFilter) || "";
      if (!fid) return null;
      var list = (this._lf && this._lf.filters) || [];
      for (var i = 0; i < list.length; i++) {
        if (list[i].id === fid) return list[i];
      }
      return null;
    },

    /** 4 个操作按钮（照抄 ESR 的 `MainWindow.xaml:219-222` 那一排）。
     *
     *  ★ 「移除」对 `shipped:` / `repo:` **置灰**（ESR 里这两个按钮
     *    是直接 return 的：随 mod 发布的删了会被带回来，LIVE 的跟着
     *    仓库清单来去）。照抄这条 —— 按钮灰掉比点了报错好。
     *
     *  ★ 「复制 / 移除」作用在**当前展开的那一条**上。
     */
    lfOpsHtml: function (d) {
      var cur = this.lfCurrent();
      // ★「移除」只允许 `user:` 类（ESR 的 Remove 就是这么判的）：
      //   `shipped:` 删了下次启动模组还会带回来，`repo:` 跟着仓库清单来去。
      //   **坏文件（读不出来）也能删** —— 删掉它正是清理手段
      //   （ESR 原版也是直接 File.Delete）。
      var canRemove = !!(cur && cur.kind === "user");
      // ★「复制」照抄 ESR：只要有展开项就能复制（ESR 那边没有额外判断）。
      var canCopy = !!cur;
      var remTitle = "";
      if (cur && cur.kind === "shipped") {
        remTitle = "随 mod 发布的过滤器不能删（删了下次启动模组还会带回来）";
      } else if (cur && cur.kind === "repo") {
        remTitle = "远程仓库（LIVE）的过滤器不能删（它跟着仓库清单来去）";
      } else if (!cur) {
        remTitle = "先点开一条过滤器再操作";
      }
      return '<div class="pd-lf-ops">' +
        '<button class="pd-btn ghost" onclick="PD.importLootFilter()">' +
        '导入过滤器…</button>' +
        '<button class="pd-btn ghost" onclick="PD.copyLootFilter()"' +
        (canCopy ? '' : ' disabled') +
        ' title="' + esc(cur ? "把「" + (cur.title || cur.file_name) +
          "」复制一份到你的过滤器目录" : "先点开一条过滤器") + '">' +
        '复制到我的过滤器</button>' +
        '<button class="pd-btn ghost danger" onclick="PD.removeLootFilter()"' +
        (canRemove ? '' : ' disabled') +
        ' title="' + esc(remTitle) + '">移除</button>' +
        '<button class="pd-btn ghost" onclick="PD.openLootFilterFolder()">' +
        '打开目录</button>' +
        '</div>';
    },

    /** 渲染整页（列表 + 展开区 + 底部提示）。 */
    renderFilters: function (d) {
      var host = document.getElementById("pd-filters-body");
      if (!host) return;
      var self = this;
      var dr = this.lfDraft();
      // 展开的是**草稿里选中**的那一条（不是服务端那份）——
      // 这样点一下就能立刻看到展开区，不用等一次往返。
      var active = dr.activeFilter || "";

      // 顶部：换 mod（装了多套带过滤器的 mod 时才出现）
      var top = "";
      var mods = d.mods || [];
      if (mods.length > 1) {
        var opts = mods.map(function (m) {
          return '<option value="' + esc(m.name) + '"' +
            (m.selected ? " selected" : "") + '>' + esc(m.name) +
            (m.has_filters ? "" : "（没有过滤器）") + '</option>';
        }).join("");
        top = '<div class="pd-lf-mod"><label for="pd-lf-modpick">模组</label>' +
          '<select class="pd-select" id="pd-lf-modpick" ' +
          'onchange="PD.pickLootMod(this.value)">' + opts + '</select>' +
          '<span class="pd-hint-line">过滤器跟着模组走，换了模组要重新选一次。</span>' +
          '</div>';
      }

      // 列表
      var items = [];
      items.push(this.lfNoneHtml(active, d));
      (d.filters || []).forEach(function (f) {
        items.push(self.lfItemHtml(f, active, dr, d));
      });
      var emptyHint = "";
      if (!(d.filters || []).length) {
        emptyHint = '<div class="pd-hint-line" style="margin:4px 2px 2px">' +
          '这个模组下还没有任何过滤器文件。' +
          '把 .json 放进下面的「你的过滤器目录」就能出现在这里。</div>';
      }

      // 底部提示（文案由后端给，和 ESR 的底注一个口径）
      var probs = (d.problems || []).map(function (p) {
        return '<div>' + esc(p) + '</div>';
      }).join("");
      var warn = probs
        ? '<div class="pd-banner">' + probs + '</div>' : "";

      host.innerHTML = '<div class="pd-lf-wrap">' + top +
        '<div class="pd-lf-list">' + items.join("") + '</div>' + emptyHint +
        this.lfReposHtml(d) + this.lfOpsHtml(d) + this.lfBarHtml(d) + warn +
        '</div>';
    },

    /** T9：远程仓库（LIVE）区 —— 让玩家看见「过滤器从哪来」并能手动更新。
     *
     *  之前 `sources.json` 里的仓库对玩家完全不可见：列表里只有带 LIVE 徽章
     *  的条目，玩家不知道自己订了谁的仓库、也不知道能不能更新。
     */
    lfReposHtml: function (d) {
      var repos = d.repos || [];
      var nLive = (d.filters || []).filter(function (f) {
        return f.kind === "repo";
      }).length;
      if (!repos.length && !nLive) return "";
      var rows = repos.map(function (r) {
        var name = r.folder || r.repository || "?";
        var where = "https://" + "github.com/" + (r.owner || "?") + "/" +
          (r.repository || "?");
        var br = r.branch ? (" · 分支 " + r.branch) : "";
        return '<div class="pd-lf-repo"><span class="pd-lf-repo-nm">' +
          esc(name) + '</span><span class="pd-lf-repo-url" title="' +
          esc(where) + '">' + esc(where) + br + '</span></div>';
      }).join("");
      var empty = repos.length ? "" :
        '<div class="pd-hint-line">这个整合包没有配置远程仓库。</div>';
      return '<div class="pd-lf-repos"><div class="pd-lf-repos-hd">' +
        '<span>远程仓库<small>每次开启动器会检查更新；仓库里坏掉的 ' +
        'filter 会被跳过，你继续用上一份好的</small></span>' +
        '<button class="pd-btn sm ghost" id="pd-lf-sync" onclick="PD.syncLootRepos()">' +
        '检查更新</button></div>' + rows + empty + '</div>';
    },

    /** T9：手动同步远程仓库。 */
    syncLootRepos: async function () {
      var btn = document.getElementById("pd-lf-sync");
      if (btn) { btn.disabled = true; btn.textContent = "正在检查…"; }
      try {
        var d = await Api.post("/api/player/lootfilters/sync-repos",
                               {mod: this._lfMod || "", force: false});
        this._lf = d;
        this.renderFilters(d);
        var s = (d && d.sync) || {};
        var upd = (s.repos || []).filter(function (x) {
          return x.action === "updated";
        });
        var probs = s.problems || [];
        if (probs.length) {
          this.toast("同步完成，但有问题：" + (probs[0].error || probs[0]),
                     "warn", 9000);
        } else if (upd.length) {
          this.toast("已更新 " + upd.length + " 个远程仓库", "ok", 5000);
        } else {
          this.toast("远程仓库都是最新的", "ok", 4000);
        }
      } catch (e) {
        if (btn) { btn.disabled = false; btn.textContent = "检查更新"; }
        this.toast("同步失败：" + errText(e), "err", 9000);
      }
    },

    /** 伪条目「不用过滤器」（ESR 的 "No filter"）。 */
    lfNoneHtml: function (active, d) {
      var on = !active;
      var h = '<div class="pd-lf-item none' + (on ? " on" : "") + '">' +
        '<div class="pd-lf-head" data-fid="" ' +
        'onclick="PD.pickLootFilter(this.dataset.fid)">' +
        '<span class="pd-lf-mark"></span><span class="pd-lf-main">' +
        '<span class="pd-lf-title">不用过滤器</span>' +
        '<span class="pd-lf-meta">所有物品按游戏原本的样子显示</span>' +
        '</span></div>';
      if (on) {
        // 照抄 ESR：没有选中具体过滤器时，两个开关不可用
        h += '<div class="pd-lf-detail">' +
          '<div class="pd-lf-field"><label>掉落音效</label>' +
          '<label class="pd-switch"><input type="checkbox" disabled>' +
          '<span class="track"></span><span class="thumb"></span></label>' +
          '</div>' +
          '<div class="pd-lf-field"><label>聊天提示</label>' +
          '<label class="pd-switch"><input type="checkbox" disabled>' +
          '<span class="track"></span><span class="thumb"></span></label>' +
          '<span class="pd-hint-line">选了具体过滤器才能改这两项。</span>' +
          '</div></div>';
      }
      return h + '</div>';
    },

    /** 一个过滤器的行（含选中时展开的档位 + 两个开关）。 */
    lfItemHtml: function (f, active, dr, d) {
      var on = (f.id === active);
      var bad = !!f.load_error;
      var lv = f.levels || [];
      var bits = [];
      if (f.author) bits.push("by " + f.author);
      if (f.version) bits.push("v" + String(f.version).replace(/^[vV]/, ""));
      bits.push(lv.length > 1 ? (lv.length + " 档严格度") : "1 档严格度");
      var badge = f.kind === "shipped" ? "ESR" : (f.kind === "repo" ? "LIVE" : "YOURS");
      var bcls = f.kind === "shipped" ? "lf-shipped"
               : (f.kind === "repo" ? "lf-repo" : "lf-user");
      var btip = f.kind === "shipped" ? "随 mod 发布的过滤器"
               : (f.kind === "repo" ? "远程仓库（LIVE）" : "你自己建的过滤器");
      var h = '<div class="pd-lf-item' + (on ? " on" : "") + (bad ? " bad" : "") + '">' +
        '<div class="pd-lf-head" data-fid="' + esc(f.id) + '" ' +
        'onclick="PD.pickLootFilter(this.dataset.fid)">' +
        '<span class="pd-lf-mark"></span><span class="pd-lf-main">' +
        '<span class="pd-lf-title">' + esc(f.title) +
        '<span class="pd-src ' + bcls + '" title="' + esc(btip) + '">' +
        badge + '</span></span>' +
        '<span class="pd-lf-meta">' + esc(bits.join("  ·  ")) + '</span>' +
        (f.description ? '<span class="pd-lf-desc">' + esc(f.description) +
          '</span>' : "") +
        (bad ? '<span class="pd-lf-err">这个文件读不出来：' +
          esc(f.load_error) + '</span>' : "") +
        '</span></div>';
      if (!on) return h + '</div>';

      // 展开区：档位下拉 + 两个开关（照抄 ESR 的可用性规则）
      // 当前档位按**草稿**算（还没保存的改动也要立刻显示出来）。
      var cur = this.lfLevelOf(f, dr);
      var lvOpts = lv.map(function (l) {
        return '<option value="' + l.id + '"' +
          (l.id === cur ? " selected" : "") + '>' + esc(l.name) + '</option>';
      }).join("");
      // 只有一个档位时不必选（照抄 ESR：Levels.Count > 1 才启用）
      var lvOff = (bad || lv.length <= 1) ? " disabled" : "";
      h += '<div class="pd-lf-detail">' +
        '<div class="pd-lf-field"><label>严格度</label>' +
        '<select class="pd-select" id="pd-lf-level"' + lvOff +
        ' onchange="PD.setLootLevel(this.value)">' + lvOpts + '</select>' +
        '<span class="pd-hint-line">每套过滤器自己定档位，越往后越严格。</span>' +
        '</div>' +
        '<div class="pd-lf-field"><label>掉落音效</label>' +
        '<label class="pd-switch"><input type="checkbox"' + (bad ? " disabled" : "") +
        ' onchange="PD.setLootPref(\'play_sounds\', this.checked)"' +
        (dr.playSounds ? " checked" : "") + '>' +
        '<span class="track"></span><span class="thumb"></span></label>' +
        '</div>' +
        '<div class="pd-lf-field"><label>聊天提示</label>' +
        '<label class="pd-switch"><input type="checkbox"' + (bad ? " disabled" : "") +
        ' onchange="PD.setLootPref(\'chat_notifications\', this.checked)"' +
        (dr.chatNotifications ? " checked" : "") + '>' +
        '<span class="track"></span><span class="thumb"></span></label>' +
        '<span class="pd-hint-line">掉落了值得捡的东西时，在聊天里说一声。</span>' +
        '</div></div>';
      return h + '</div>';
    },

    /** 选定当前生效的过滤器（空 = 不用过滤器）。
     *
     *  ★ 只改**本地草稿**，不发请求 —— 展开区立刻切换，零等待。
     *    真正落盘在「保存改动」那一步。
     */
    pickLootFilter: function (fid) {
      var dr = this.lfDraft();
      dr.activeFilter = fid || "";
      this.renderFilters(this._lf);
      this.lfRefreshBar();
    },

    /** 改严格度（只改 levels，不动文件）。 */
    setLootLevel: function (v) {
      var dr = this.lfDraft();
      var fid = dr.activeFilter || "";
      if (!fid) return;
      dr.levels[fid] = parseInt(v, 10) || 0;
      // 只刷新底部条，不重绘整页（保住下拉框的焦点）
      this.lfRefreshBar();
    },

    /** 改两个开关。 */
    setLootPref: function (key, val) {
      var dr = this.lfDraft();
      if (key === "play_sounds") dr.playSounds = !!val;
      else if (key === "chat_notifications") dr.chatNotifications = !!val;
      this.lfRefreshBar();
    },

    /** 换 mod（过滤器跟着模组走）。 */
    pickLootMod: function (name) {
      this._lfMod = name || "";
      this._lfDraft = null;
      this.loadFilters();
    },

    /** 「保存改动」：把草稿一次写盘（一个请求写完所有改动）。
     *
     *  ★ 2026-12-10：只提交**与磁盘原值的差异**。
     *   磁盘上可能留着「已经被删掉的过滤器」的陈旧条目（ESRLauncher 允许这种
     *   条目存在，它自己也是原样保留）。如果整份提交 + 后端逐项严格校验，
     *   一个陈旧条目就会让**整次保存** 400 —— 保存按钮等于永久废了
     *   （实测：真实机器上 `selection.json` 里就有一条
     *    `user:sullys-qol-zhCN.json` 的档位，而那个过滤器文件已经不在了）。
     *   只报差异 = 既不碰别人的状态，也不会被陈旧条目卡住。
     */
    saveLootFilters: async function () {
      var dr = this.lfDraft();
      var base = (this._lf && this._lf.selection) || {};
      var btn = document.getElementById("pd-lf-save");
      if (btn) { btn.disabled = true; btn.textContent = "保存中…"; }
      try {
        var body = { mod: (this._lf && this._lf.mod) || "", levels: {} };
        if ((dr.activeFilter || "") !== (base.activeFilter || "")) {
          body.active_filter = dr.activeFilter || "";
        }
        var bl = base.levels || {};
        Object.keys(dr.levels || {}).forEach(function (k) {
          if (dr.levels[k] !== bl[k]) body.levels[k] = dr.levels[k];
        });
        if (!!dr.playSounds !== (base.playSounds !== false)) {
          body.play_sounds = !!dr.playSounds;
        }
        if (!!dr.chatNotifications !== (base.chatNotifications !== false)) {
          body.chat_notifications = !!dr.chatNotifications;
        }
        var d = await Api.post("/api/player/lootfilters/save", body);
        this._lf = d;
        this._lfDraft = null;
        this.renderFilters(d);
        this.setSave("saved", "已保存", "过滤器选择已写入 selection.json");
        this.toast("已保存，游戏里立即生效", "ok");
      } catch (e) {
        this.setSaveFailed(e);
        this.toast("保存失败：" + errText(e), "err");
        this.lfRefreshBar();
      }
    },

    /** 「放弃修改」：丢掉草稿，回到服务端那份。 */
    discardLootFilters: function () {
      this._lfDraft = null;
      if (this._lf) this.renderFilters(this._lf);
      this.lfRefreshBar();
    },

    // ==================== 过滤器：导入 / 复制 / 移除 / 打开目录（P2）====================

    /** 操作前先处理「有未保存的修改」这件事。
     *
     *  ★ 为什么要有这一步：导入 / 复制 / 移除都会**改写 `selection.json`**
     *    （ESR 就是这么做的：导入后 `ActiveFilter = 新文件`）。
     *    如果此刻页面上还有没保存的草稿，直接操作会把草稿悄悄冲掉。
     *    所以先问一句 —— 玩家要么先保存，要么放弃草稿再操作。
     *
     *  返回 true = 可以继续；false = 玩家取消，操作**不要**执行。
     */
    lfAskSaveFirst: function (what) {
      if (!this.lfDirty()) return true;
      var msg = "当前有未保存的修改。\n\n" +
        "「" + what + "」会重新写一次选择状态，先把现在的修改保存下来吗？\n" +
        "（选「取消」= 放弃这些修改，直接继续操作）";
      if (window.confirm(msg)) {
        this.saveLootFilters();
        return true;
      }
      // 放弃草稿（回到磁盘那份）再继续
      this._lfDraft = null;
      if (this._lf) this.renderFilters(this._lf);
      return true;
    },

    /** 原生选文件（pywebview）；浏览器模式下退回到手填路径。 */
    _pickFilterFile: async function () {
      try {
        if (window.pywebview && window.pywebview.api &&
            window.pywebview.api.pick_filter_file) {
          var r = await window.pywebview.api.pick_filter_file();
          return (typeof r === "string" && r) ? r : "";
        }
      } catch (e) { /* 落到手填路径 */ }
      // 浏览器模式：原生对话框不可用，让玩家自己贴路径
      var v = window.prompt(
        "当前环境弹不了文件选择框。\n" +
        "请粘贴过滤器 .json 文件的完整路径：\n" +
        "（音效和图标资源会跟着源文件一起搬过来）");
      return v ? String(v).trim() : "";
    },

    /** 「导入过滤器…」：把外部 .json 复制进玩家目录（照抄 ESR 的 Import）。 */
    importLootFilter: async function () {
      var path = await this._pickFilterFile();
      if (!path) return;
      if (!this.lfAskSaveFirst("导入过滤器")) return;
      try {
        var d = await Api.post("/api/player/lootfilters/import",
          {mod: (this._lf && this._lf.mod) || "", path: path});
        this._lf = d;
        this._lfDraft = null;      // 服务端已经落盘，草稿作废
        this.renderFilters(d);
        this.setSave("saved", "已导入", "过滤器已复制到你的过滤器目录");
        this.toast("已导入并切换到该过滤器", "ok");
      } catch (e) {
        this.setSaveFailed(e);
        this.toast("导入失败：" + errText(e), "err");
      }
    },

    /** 「复制到我的过滤器」：把当前那条复制一份到玩家目录（照抄 ESR 的 Copy）。 */
    copyLootFilter: async function () {
      var cur = this.lfCurrent();
      if (!cur) { this.toast("先点开一条过滤器", "warn"); return; }
      if (!this.lfAskSaveFirst("复制到我的过滤器")) return;
      try {
        var d = await Api.post("/api/player/lootfilters/copy",
          {mod: (this._lf && this._lf.mod) || "", filter_id: cur.id});
        this._lf = d;
        this._lfDraft = null;
        this.renderFilters(d);
        this.setSave("saved", "已复制", "副本已放进你的过滤器目录");
        this.toast("已复制到你的过滤器目录", "ok");
      } catch (e) {
        this.setSaveFailed(e);
        this.toast("复制失败：" + errText(e), "err");
      }
    },

    /** 「移除」：删掉当前那条玩家自建的过滤器（照抄 ESR 的 Remove）。
     *
     *  ★ **二次确认**：ESR 用 MessageBox 问「Delete "标题" (文件名)?」；
     *    这里是删玩家真实文件，必须确认。
     *  ★ `shipped:` / `repo:` 服务端会拒；前端按钮已置灰，这里再挡一次。
     */
    removeLootFilter: async function () {
      var cur = this.lfCurrent();
      if (!cur) { this.toast("先点开一条过滤器", "warn"); return; }
      if (cur.kind !== "user") {
        this.toast(cur.kind === "shipped"
          ? "随 mod 发布的过滤器不能删（删了下次启动模组还会带回来）"
          : "远程仓库（LIVE）的过滤器不能删（它跟着仓库清单来去）", "warn");
        return;
      }
      var msg = "删除「" + (cur.title || cur.file_name) + "」(" +
        (cur.file_name || "") + ")？\n\n" +
        "只删这个 .json 文件，音效和图标资源会留下。\n删了就找不回来了。";
      if (!window.confirm(msg)) return;
      if (!this.lfAskSaveFirst("移除")) return;
      try {
        var d = await Api.post("/api/player/lootfilters/remove",
          {mod: (this._lf && this._lf.mod) || "", filter_id: cur.id});
        this._lf = d;
        this._lfDraft = null;
        this.renderFilters(d);
        this.setSave("saved", "已移除", "已从你的过滤器目录删掉");
        this.toast("已移除「" + (cur.title || cur.file_name) + "」", "ok");
      } catch (e) {
        this.setSaveFailed(e);
        this.toast("移除失败：" + errText(e), "err");
      }
    },

    /** 「打开目录」：在资源管理器里打开玩家自己的过滤器目录。 */
    openLootFilterFolder: async function () {
      try {
        var d = await Api.get("/api/player/lootfilters/folder?mod=" +
          encodeURIComponent((this._lf && this._lf.mod) || ""));
        if (!d || !d.path) { this.toast("还没有过滤器目录", "warn"); return; }
        if (!d.exists) { this.toast("目录还不存在：" + d.path, "warn"); return; }
        var r = await Api.post("/api/reveal", {path: d.path});
        if (r && r.ok === false) {
          this.toast("打不开文件夹：" + (r.error || "未知原因"), "err");
        }
      } catch (e) {
        this.toast("打不开文件夹：" + errText(e), "err");
      }
    },

    // ==================== 配置页（声明视图 + 机翻兜底） ====================
    /** 与插件页同一份聚合数据（`/api/player/scopes`）：把各范围的「有配置文件的
     *  插件」拍平成一个列表，**每项带着来源**（全局 / 模组名），下拉里直接
     *  标出来源 —— 玩家不用先想「这个配置属于哪个模组」。 */
    configItems: function () {
      var out = [];
      ((this._scopes && this._scopes.scopes) || []).forEach(function (sc) {
        (sc.plugins || []).forEach(function (p) {
          if (!p.config_path) return;
          out.push({scope: sc, plugin: p});
        });
      });
      return out;
    },
    loadConfig: async function () {
      // 刷新的第一步就要记下滚动位置 —— 之后 host 被换成骨架屏，高度塌陷，
      // 再读 scrollTop 只会得到 0（这就是「刷新后内容像丢了半页」的直接原因）
      var _c0 = document.querySelector(".pd-content");
      this._keepScroll = _c0 ? _c0.scrollTop : 0;
      // 长表格的内部滚动位置：骨架屏一换，旧节点就没了，只能提前记
      this._keepInner = this.innerScroll();
      var host = document.getElementById("pd-config-body");
      host.innerHTML = '<div class="pd-skel"><i></i><i></i><i></i></div>';
      if (!this._scopes) {
        try { this._scopes = await Api.get("/api/player/scopes"); } catch (e) {}
      }
      if (!this._scopes || !this._scopes.ok) {
        host.innerHTML = '<div class="pd-empty"><b>还没有配置 D2RLoader 目录</b>' +
          '请先切到开发者模式完成设置。</div>';
        return;
      }
      var list = this.configItems();
      // 改进项 5：从侧栏「常用配置」点进来的文件，插到列表首位并选中它
      var inject = this._quickInject;
      this._quickInject = null;
      if (inject && inject.path) {
        var hit = -1;
        list.forEach(function (x, i) {
          if (x.plugin.config_path === inject.path) hit = i;
        });
        if (hit > 0) {
          list.unshift(list.splice(hit, 1)[0]);
        } else if (hit < 0) {
          list.unshift({
            scope: {is_global: true, label: "常用", mod_name: null},
            plugin: {config_path: inject.path,
                     config_name: String(inject.path).split(/[\/]/).pop(),
                     display_name: inject.label || "", stem: ""}
          });
        }
      }
      if (!list.length) {
        host.innerHTML = '<div class="pd-empty"><b>没有可配置的插件</b>' +
          '插件自带配置文件时这里才会出现内容。</div>';
        return;
      }
      var opts = list.map(function (it, i) {
        var p = it.plugin;
        var src = it.scope.is_global ? "全局" : ("模组：" + (it.scope.mod_name || it.scope.label));
        return '<option value="' + i + '">' + esc(p.display_name || p.stem) +
          '（' + esc(p.config_name || "") + '） · ' + esc(src) + '</option>';
      }).join("");
      // 刷新前正打开哪个配置文件？列表重建后按 path 找回来 ——
      // 原来固定 renderConfigView(0)，一刷新就跳回第一个插件，
      // 玩家看到的内容整页都不一样（2026-11-01 用户反馈「刷新丢内容」）
      var keepPath = "";
      var prev = (this._cfgList || [])[this._cfgIdx || 0];
      if (prev && prev.plugin) keepPath = prev.plugin.config_path || "";
      this._cfgList = list;
      host.innerHTML = '<div id="pd-stash-health"></div>' +
        '<div class="pd-card"><div class="pd-card-body">' +
        '<div class="pd-field" style="border:none;padding-top:6px">' +
        '<label>要配置的插件</label>' +
        '<select class="pd-select" id="pd-cfg-pick" style="max-width:520px">' + opts +
        '</select><div class="hint" id="pd-cfg-src"></div>' +
        '<div class="pd-favtoggle">' +
        '<label class="pd-switch"><input type="checkbox" id="pd-fav-flag"' +
        ' onchange="PD.toggleFav(this)"><span class="track"></span>' +
        '<span class="thumb"></span></label>' +
        '<div class="txt"><b>放进常用配置</b>' +
        '<span>勾上后左侧「常用配置」里会出现这条，以后一步就能打开</span></div>' +
        '</div></div></div></div>' +
        '<div id="pd-cfg-view"></div>' +
        this.lfBackupCardHtml();
      var self = this;
      var startIdx = 0;
      if (inject && inject.path) {
        // 从「常用配置」点进来的那份**优先级最高**：注入项已经 unshift 到首位，
        // 直接选 0。原来这里无条件按 keepPath（上次选中的）恢复，于是
        // 「点哪个书签都停在原来那份」——玩家看到的是一个永远不变、
        // 还可能是只读 JSON 的页面，自然会以为「选项全部不可编辑」。
      } else if (keepPath) {
        list.forEach(function (x, k) {
          if (x.plugin && x.plugin.config_path === keepPath) startIdx = k;
        });
      }
      var pickEl = document.getElementById("pd-cfg-pick");
      pickEl.value = String(startIdx);
      pickEl.addEventListener("change", function () {
        self.renderConfigView(Number(this.value));
      });
      // 按路径恢复时索引已变，强制当作「同一项」以保住滚动位置
      this._cfgIdx = startIdx;
      this.renderConfigView(startIdx);
      // 体检卡（只读）：放在配置页最上面 —— 冲突要出现在"你正要改的地方"旁边。
      // 不 await：它慢一点也不该挡住配置内容。
      this.loadStashHealth();
      // 历史版本卡（懒加载：进仓库页才读一次，之后缓存）
      this.loadStashBackups();
    },

    // ---------- stash 配置的历史版本（2026-12-12）----------
    /** 历史版本卡：每次保存配置，改之前的旧文件就存进 backups/stash-<时间戳>/。
     *
     *  查证发现备份**只有写没有读** —— 三周攒了 127 个，启动器里却没有恢复
     *  入口，改坏配置只能手工去文件管理器翻。这里把它变成可选的历史：
     *  列出最近 20 份（后端自动清理更老的），点一条即可恢复回原位。
     *  恢复本身也会先把当前版备份一份 —— 恢复错了同样能撤。
     */
    lfBackupCardHtml: function () {
      return '<div class="pd-card" id="pd-stash-backups">' +
        '<div class="pd-card-head"><div class="pd-card-title">历史版本</div>' +
        '<div class="pd-card-desc">每次保存配置时改之前的旧文件都在这里' +
        '（保留最近 20 份）。改坏了就回到上一个时间点。</div></div>' +
        '<div class="pd-card-body"><div id="pd-stash-bak-list">' +
        '<div class="hint">点开时读取…</div></div></div></div>';
    },

    loadStashBackups: async function () {
      var box = document.getElementById("pd-stash-bak-list");
      if (!box || box.dataset.loaded) return;
      box.dataset.loaded = "1";
      try {
        var r = await Api.get("/api/player/stash-backups");
        var bs = r.backups || [];
        if (!bs.length) {
          box.innerHTML = '<div class="hint">还没有历史版本 —— ' +
            '保存一次配置后这里就会出现。</div>';
          return;
        }
        box.innerHTML = '<details class="pd-bak"><summary>最近 ' +
          bs.length + ' 份（点开）</summary><div class="pd-bak-rows">' +
          bs.map(function (b) {
            var fs = (b.files || []).map(function (f) {
              return f.name + '（' + Math.max(1, Math.round(f.size / 1024)) +
                ' KB）';
            }).join("、");
            return '<div class="pd-bak-row"><span class="when">' +
              esc(b.at) + '</span><span class="what" title="' + esc(fs) + '">' +
              esc(fs) + '</span>' +
              '<button class="pd-btn sm ghost" onclick="PD.restoreStashBackup(\'' +
              esc(b.dir) + '\')">恢复</button></div>';
          }).join("") + '</div></details>';
      } catch (e) {
        box.innerHTML = '<div class="hint">读不到历史版本：' +
          esc(errText(e)) + '</div>';
      }
    },

    restoreStashBackup: async function (dir) {
      // ⚠ 2026-12-13：这里原来调的是开发者模式的 `confirmDialog()`，
      //   而 player.html 只加载 ctxmenu.js + player.js（不加载 app.js）——
      //   那个函数在玩家模式里**不存在**，点一下就是
      //   `ReferenceError: confirmDialog is not defined`。
      //   本函数是昨天（stash 备份恢复）加的，当时只测了后端接口、没点这一下。
      //   临时改成 window.confirm + 去标签（与玩家模式其余 20 处一致）；
      //   P0-1 会把全站 21 处一起换成 PD.dialog。
      var plain = ("把 " + dir + " 里备份的配置恢复回原位？\n\n" +
        "恢复前的当前版本也会先备份一份 —— 恢复错了同样能撤。");
      if (!window.confirm(plain)) return;
      try {
        var r = await Api.post("/api/player/stash-backups/restore",
                               {backup: dir});
        var ok = (r.restored || []).length, skip = (r.skipped || []).length;
        this.toast("已恢复 " + ok + " 个文件" +
          (skip ? ("（" + skip + " 个跳过：" + (r.skipped[0] || {}).why + "）") : "") +
          "。改坏了再点一次历史版本就能撤。", ok ? "ok" : "warn", 8000);
        await this.loadStash();
      } catch (e) {
        this.toast("恢复失败：" + errText(e), "error");
      }
    },

    // ---------- 仓库分页与存货：只读体检（2026-11-21）----------
    /** 四个插件各自记「东西放第几页 / 哪些不要动」，但页号有四套坐标、黑名单有四处
     *  只有两份生效，而且**没有任何插件会报"跨插件抢同一页"**。这里把后端算好的
     *  体检结果画出来：只读、每条给"去改"跳转，写回仍走各插件自己的配置。
     *
     *  为什么读不到就整块不显示：这是辅助信息，不是主功能。后端报错时宁可少一块，
     *  也不要在配置页顶上挂一条红字吓人。 */
    loadStashHealth: async function () {
      var host = document.getElementById("pd-stash-health");
      if (!host) return;
      var d = null;
      try { d = await Api.get("/api/player/stash-overview"); } catch (e) { d = null; }
      if (!host.isConnected) return;             // 期间切页了，别写进旧节点
      if (!d || !d.ok) { host.innerHTML = ""; return; }
      this._health = d;
      host.innerHTML = this.stashHealthHtml(d);
    },

    /** 冲突代码 → 该去哪个插件改（后端有时会在条目上直接给 plugin）。 */
    _healthRole: function (code, item) {
      if (item && item.plugin) return item.plugin;
      var map = {
        auto_overlap: "auto", bulk_span_over_rules: "bulk",
        bulk_rules_overlap: "bulk", ambiguous_page_spec: "bulk",
        quick_drift: "quick", native_out_of_range: "gold",
        page_out_of_range: "auto", page_overlap_cross: "auto",
        deposit_chain_dual: "bulk",
      };
      return map[code] || "";
    },

    /** 配置页里只留**一行入口**（2026-11-21 搬到独立页后）：
     *  冲突详情、四插件对照、黑名单对账都在「仓库与存货」页，配置页别抢版面。 */
    stashHealthHtml: function (d) {
      var ps = d.page_space || {};
      var total = ps.total_known ? ("共 " + ps.total + " 页") : "页数未知";
      var n = (d.conflicts || []).length;
      // 不要把 stash 写成内联 JS 字符串字面量（引号会被 HTML 属性吃掉），走 data 属性
      var go = '<button class="pd-btn sm ghost" data-page="stash" ' +
        'onclick="PD.goPage(this.dataset.page)">打开「仓库与存货」</button>';
      return '<div class="pd-card"><div class="pd-card-body">' +
        '<div class="pd-hint-line"' + (n ? ' style="color:var(--warn)"' : '') + '>' +
        '仓库分页与存货：' +
        (n ? ('<b>' + n + '</b> 项需要注意') : '没发现冲突') +
        '（' + esc(total) + '）</div>' +
        '<div class="pd-inline" style="margin-top:8px">' + go + '</div>' +
        '</div></div>';
    },

    // ==================== 仓库与存货（独立页，2026-11-21） ====================
    /** 体检页：四套页号坐标 + 冲突 + 黑名单对账。**只读**，改还是回配置页。
     *
     * ★ 2026-11-21（用户反馈「点一下添加标签回到顶部」）：整页重渲染前先抓滚动
     *   位置、渲染后放回去 —— loadStash 先画骨架屏（高度骤减），外层滚动被夹回
     *   0，渲染完就"回到顶部"了。包 keepScroll 后所有调用方（加分类/删行/
     *   拨开关/改页段）自动受益。 */
    loadStash: async function () {
      var self = this;
      await this.keepScroll(async function () {
        await self._loadStashInner();
      });
    },

    _loadStashInner: async function () {
      var host = document.getElementById("pd-stash-body");
      if (!host) return;
      host.innerHTML = '<div class="pd-skel"><i></i><i></i><i></i></div>';
      // ★ 2026-11-21（实测抓到的真 bug）：改完立刻重新 GET 同一个 URL，浏览器会命中
      //   缓存，界面显示的还是旧数据（写入其实成功了）。所有"读完就写、写完再读"的
      //   GET 一律带时间戳绕缓存 —— 否则玩家会以为"点了没反应"。
      var bust = "? _ts=".replace(" ", "") + Date.now();
      var d = null;
      try { d = await Api.get("/api/player/stash-overview" + bust); } catch (e) { d = null; }
      if (!host.isConnected) return;             // 期间切页了，别写进旧节点
      if (!d || !d.ok) {
        host.innerHTML = '<div class="pd-empty"><b>读不到这四份配置</b>' +
          '先在设置里确认游戏目录，并确认四个插件都已安装。</div>';
        return;
      }
      this._stash = d;
      // 规则总表要的是**两份声明视图**（和配置页同一份数据）：直接复用，
      // 这样页段/标签沿用同一套编辑器与同一条写盘路径，不需要新端点。
      var self = this;
      this._stashViews = {};
      this._stashPaths = {};
      var jobs = [];
      var sf2 = this;
      jobs.push(Api.get("/api/player/quick-edit")
        .then(function (v) { sf2._quickEdit = v; })
        .catch(function () { sf2._quickEdit = null; }));
      ["auto", "bulk", "gold"].forEach(function (k) {
        var f = (d.files || {})[k] || {};
        if (!f.exists || !f.path) return;
        jobs.push(Api.get("/api/player/options?path=" + encodeURIComponent(f.path) + "&" + bust.slice(1))
          .then(function (v) { self._stashViews[k] = v; self._stashPaths[k] = f.path; })
          .catch(function () { /* 单个读不到就少一张表，不挡整页 */ }));
      });
      if (jobs.length) {
        try { await Promise.all(jobs); } catch (e) {}
        if (!host.isConnected) return;
      }
      host.innerHTML = this.stashPageHtml(d);
    },

    /** 冲突按代码分组：本机 10 条同类区间重叠，逐条铺开会把整页刷满。 */
    _healthGroups: function (d) {
      var groups = [], byCode = {};
      (d.conflicts || []).forEach(function (c) {
        var g = byCode[c.code];
        if (!g) {
          g = byCode[c.code] = {code: c.code, level: c.level,
                                title: c.title, items: [], refs: []};
          groups.push(g);
        }
        g.items.push(c);
        // ★ 组收齐所有冲突的 refs（plugin + 规则下标）——「去改」本页跳转用
        (c.refs || []).forEach(function (r) { g.refs.push(r); });
      });
      return groups;
    },

    /** 体检「去改」：滚动到**本页矩阵**里对应规则的那一行并高亮闪烁。
     *  定位：组.refs[0] = {plugin, i}（规则下标）→ 该规则页段 → 找起止页
     *  输入框匹配的行。没有 refs 的组由调用方兜底跳配置页。 */
    gotoHealthIssue: function (plugin, idx) {
      var hit = null;
      this._stashRules().forEach(function (r) {
        if (hit) return;
        if (r.plugin === plugin && r.index === idx) hit = r;
      });
      if (!hit) {
        var t0 = document.querySelector('#pd-stash-body table.pd-table');
        if (t0) t0.scrollIntoView({behavior: "smooth", block: "center"});
        return;
      }
      var row = null;
      document.querySelectorAll('#pd-stash-body table.pd-table tbody tr')
        .forEach(function (tr) {
          if (row) return;
          var a = tr.querySelector('.pd-pagein[data-end="0"]');
          var b = tr.querySelector('.pd-pagein[data-end="1"]');
          if (a && b && Number(a.value) === hit.start &&
              Number(b.value) === hit.end) row = tr;
        });
      if (!row) return;
      row.scrollIntoView({behavior: "smooth", block: "center"});
      // ★ 2026-11-22（用户反馈"跳到那已经看不见了"）：smooth 滚动要 1~2 秒，
      //   旧实现边滚边闪 —— 等滚到那行动画早播完了。改成**监听滚动停止**
      //   （连续 240ms 没动 = 到位）才开始闪，兜底 2.5s 强制开闪。
      var box = document.querySelector(".pd-content");
      var started = Date.now(), lastTop = -1, still = 0;
      var timer = setInterval(function () {
        var t = box ? box.scrollTop : 0;
        if (Math.abs(t - lastTop) < 1) still += 120; else still = 0;
        lastTop = t;
        if (still >= 240 || Date.now() - started > 2500) {
          clearInterval(timer);
          row.classList.remove("flash");
          void row.offsetWidth;      // 强制重排，连点也能重新播动画
          row.classList.add("flash");
          setTimeout(function () { row.classList.remove("flash"); }, 2200);
        }
      }, 120);
    },

    _healthRows: function (groups, files) {
      return groups.map(function (g, gi) {
        var role = PD._healthRole(g.code, g.items[0]);
        var f = files[role] || {};
        // ★ 2026-11-22（用户反馈）：体检项带 refs（plugin + 规则下标）的，
        //   「去改」直接**跳到本页矩阵对应的那一行并高亮闪烁**（和保存时
        //   的闪烁同款），不再切去配置页；没有 refs 的组保底跳配置页。
        var jump = (g.refs || []).length
          ? '<button class="pd-btn sm" data-refp="' + esc(g.refs[0].plugin) +
            '" data-refi="' + Number(g.refs[0].i) +
            '" onclick="PD.gotoHealthIssue(this.dataset.refp, Number(this.dataset.refi))">去改</button>'
          : ((f.exists && f.path)
              ? '<button class="pd-btn sm" data-p="' + esc(f.path) + '" data-n="' +
                esc(role) + '" onclick="PD.openFav(this.dataset.p, this.dataset.n)">去改</button>'
              : "");
        var detail = g.items.map(function (c) {
          return '<div class="pd-hint-line" style="margin:6px 0 0 0">' +
            esc(c.detail) + '</div>';
        }).join("");
        return '<div class="pd-row" style="align-items:flex-start">' +
          '<div class="r-main"><div class="r-name">' +
          '<span class="pd-src' + (g.level === "error" ? " warn" : "") + '">' +
          (g.level === "error" ? "要修" : "注意") + '</span> ' +
          esc(g.title) + (g.items.length > 1 ? ' ×' + g.items.length : "") +
          '</div>' +
          (g.items.length > 1
            ? '<div class="r-sub" id="pd-hs-d-' + gi + '" style="display:none">' +
              detail + '</div>'
            : '<div class="r-sub">' + detail + '</div>') +
          '</div><div class="r-side" style="gap:6px">' +
          (g.items.length > 1
            ? '<button class="pd-btn sm ghost" data-g="' + gi +
              '" onclick="PD.toggleHealth(this)">明细</button>' : "") +
          jump + '</div></div>';
      }).join("");
    },

    /** 整页内容：体检 → 四插件对照 → 黑名单对账。 */
    stashPageHtml: function (d) {
      var ps = d.page_space || {};
      var files = d.files || {};
      var groups = this._healthGroups(d);
      var total = ps.total_known ? ("共 " + ps.total + " 页") : "页数未知（未做越界校验）";

      var health = '<div class="pd-card"><div class="pd-card-head">' +
        '<div class="pd-card-title">体检</div>' +
        '<div class="pd-card-desc">' + esc(total) +
        (ps.source ? '（' + esc(ps.source) + '）' : '') +
        ' · 只读，不会改任何文件 · 共 ' + (d.conflicts || []).length + ' 项</div></div>' +
        '<div class="pd-card-body">' +
        (groups.length ? this._healthRows(groups, files)
                       : '<div class="pd-hint-line">没发现冲突。</div>') +
        '<div class="pd-inline" style="margin-top:10px">' +
        '<button class="pd-btn sm ghost" onclick="PD.loadStash()">重新体检</button>' +
        '</div></div></div>';

      var pl = d.plugins || {};
      var meta = [
        {role: "auto", name: "自动整理", coord: "共享仓库页（1 起）",
         info: function (v) {
           return (v.pages || []).length + " 条分类 · 整理后吸额 " +
             (v.deposit_on ? "开" : "关");
         }},
        {role: "bulk", name: "一键存入", coord: "共享页 + 原生页（两套）",
         info: function (v) {
           return (v.rules || []).length + " 条规则 · 兜底页第 " + v.sdk_page +
             " 页起 " + v.sdk_span + " 页";
         }},
        {role: "gold", name: "金宠", coord: "原生页（0 起，499 = 交给模组）",
         info: function (v) {
           return "捡完存库 " + (v.deposit_on ? "开" : "关") + " · 存库页 " + v.deposit_page;
         }},
        {role: "quick", name: "仓库快捷页", coord: "共享仓库页（1 起）",
         info: function (v) {
           return (v.buttons || []).length + " 个按钮 · page_count=" + v.page_count;
         }}
      ];
      var prow = meta.map(function (m) {
        var v = pl[m.role] || {};
        var f = files[m.role] || {};
        var open = (f.exists && f.path)
          ? '<button class="pd-btn sm" data-p="' + esc(f.path) + '" data-n="' + esc(m.name) +
            '" onclick="PD.openFav(this.dataset.p, this.dataset.n)">打开配置</button>'
          : '<span class="pd-src">未安装</span>';
        return '<div class="pd-row"><div class="r-main">' +
          '<div class="r-name">' + esc(m.name) + '</div>' +
          '<div class="r-sub">' + esc(m.coord) + ' · ' + esc(m.info(v)) + '</div>' +
          '</div><div class="r-side">' + open + '</div></div>';
      }).join("");
      var plugins = '<div class="pd-card"><div class="pd-card-head">' +
        '<div class="pd-card-title">四个插件各用哪套坐标</div>' +
        '<div class="pd-card-desc">同一个「505」在四家含义不同 —— 改之前先看这一行</div>' +
        '</div><div class="pd-card-body">' + prow + '</div></div>';

      var bl = d.blacklist || {};
      var bnames = {auto: "自动整理", bulk: "一键存入", gold: "金宠"};
      var brows = ["auto", "bulk", "gold"].map(function (k) {
        var v = bl[k] || {};
        var parts = ["自己 " + (v.own || 0), "旧名单 " + (v.legacy || 0)];
        if (v.local) parts.push("永不整理 " + v.local);
        return '<div class="pd-row"><div class="r-main">' +
          '<div class="r-name">' + esc(bnames[k]) + '</div>' +
          '<div class="r-sub">' + esc(parts.join(" + ")) + ' → 生效 <b>' +
          (v.effective || 0) + '</b> 条</div></div></div>';
      }).join("");
      var blacklist = '<div class="pd-card"><div class="pd-card-head">' +
        '<div class="pd-card-title">黑名单生效条数</div>' +
        '<div class="pd-card-desc">同一个「别存」的意图散在四处、合并生效 —— 删一处不一定真删掉</div>' +
        '</div><div class="pd-card-body">' + brows + '</div></div>';

      var toggles = this.stashTogglesHtml();
      var rules = this.stashRulesHtml(this._stashRules());
      var quick = this.quickEditHtml();
      return toggles + rules + quick + health + plugins + blacklist;
    },

    // ---------- 规则总表：把 auto 的 33 条与 bulk 的 5 条并成一张（2026-11-21）----------
    /** 从两个插件的**声明视图**里取出规则行并合并。

    为什么不新做一个聚合端点：这两个视图正是配置页在用的那一份（含 `cells`、
    `columns`、`tag_sets`、`tag_library`），直接复用就能让页段/标签沿用**同一套**
    编辑器与**同一条**写盘路径（`/api/player/options/table-cell`），一行代码都不用新写。
    */
    _stashRules: function () {
      var views = this._stashViews || {};
      var paths = this._stashPaths || {};
      var out = [];
      var self = this;
      ["auto", "bulk"].forEach(function (plugin) {
        var v = views[plugin];
        if (!v || !v.groups) return;
        var tableKey = plugin === "auto" ? "categoryPages" : "page_rules";
        var o = null;
        v.groups.forEach(function (g) {
          (g.options || []).forEach(function (op) {
            if (op.key === tableKey) o = op;
          });
        });
        if (!o) return;
        var cols = {};
        (o.columns || []).forEach(function (c) { cols[c.key] = c; });
        (o.cells || []).forEach(function (cells, ri) {
          var byType = {};
          (cells || []).forEach(function (c) { byType[c.ct] = c; });
          var page = byType.page_range;
          if (!page || !page.readable || !page.page) return;
          out.push({
            plugin: plugin, path: paths[plugin] || "", table: tableKey,
            index: ri, o: o, pageCell: page, pageCd: cols.page,
            tagsCell: byType.item_tags || null, tagsCd: cols.codes,
            patCell: byType.pattern_tags || null, patCd: cols.patterns,
            keyCell: byType.text || null,
            start: page.page.start, end: page.page.end
          });
        });
      });
      out.sort(function (a, b) {
        if (a.start !== b.start) return a.start - b.start;
        return a.plugin === b.plugin ? a.index - b.index : (a.plugin === "auto" ? -1 : 1);
      });
      // 区间重叠：合并后**跨插件**才看得出来（两个插件各自的自检都只报自己内部）
      out.forEach(function (a, i) {
        out.forEach(function (b, j) {
          if (j <= i) return;
          if (Math.max(a.start, b.start) > Math.min(a.end, b.end)) return;
          var note = "第 " + Math.max(a.start, b.start) + "–" +
            Math.min(a.end, b.end) + " 页与「" +
            (b.plugin === "auto" ? "自动整理" : "一键存入") + "」共用";
          a.conflict = a.conflict ? (a.conflict + "；" + note) : note;
          var note2 = "第 " + Math.max(a.start, b.start) + "–" +
            Math.min(a.end, b.end) + " 页与「" +
            (a.plugin === "auto" ? "自动整理" : "一键存入") + "」共用";
          b.conflict = b.conflict ? (b.conflict + "；" + note2) : note2;
        });
      });
      return out;
    },

    /** 规则矩阵：**行 = 页段，列 = 插件**（2026-11-21 按用户要求改版）。

    行按"精确区间"切 —— 208-225 与 216-223 各占一行、互相标重叠。
    合并成不重叠小段会让"一条规则"看起来像三条，误读成本更高。

    格子里：
    - auto：一个 chip = `categoryPages` 里的一条（同页段多条是插件原生用法）；
    - bulk：chip 来自这条规则的 codes/patterns，沿用配置页那套 chips 编辑器。
    */
    stashRulesHtml: function (rows) {
      if (!rows.length) return "";
      // 按页段分组
      var segs = {}, order = [];
      rows.forEach(function (r) {
        var k = r.start + "-" + r.end;
        if (!segs[k]) {
          segs[k] = {start: r.start, end: r.end, auto: [], bulk: []};
          order.push(k);
        }
        (r.plugin === "auto" ? segs[k].auto : segs[k].bulk).push(r);
      });
      order.sort(function (x, y) { return segs[x].start - segs[y].start; });

      // 跨插件/跨行重叠：行尾给个 ⚠
      order.forEach(function (k) {
        var a = segs[k];
        a.notes = [];
        order.forEach(function (k2) {
          if (k2 === k) return;
          var b = segs[k2];
          if (Math.max(a.start, b.start) > Math.min(a.end, b.end)) return;
          if ((a.auto.length && b.auto.length) || (a.bulk.length && b.bulk.length)) {
            a.notes.push("与 " + b.start + "–" + b.end + " 行同插件重叠");
          } else if (a.auto.length && b.bulk.length) {
            a.notes.push("与 " + b.start + "–" + b.end + " 行跨插件共用");
          }
        });
      });

      var bulkView = this._stashViews && this._stashViews.bulk;
      var tagSets = "{}";
      if (bulkView) {
        (bulkView.groups || []).forEach(function (g) {
          (g.options || []).forEach(function (op) {
            if (op.key === "page_rules") tagSets = JSON.stringify(op.tag_sets || {});
          });
        });
      }

      var body = order.map(function (k, ri) {
        var seg = segs[k];
        // ★ 2026-11-21（用户要求）：**一条（一行）一种颜色**，不做棋盘格 ——
        //   行内各格同色，相邻行深浅交替，看下来是一条一条的，不会花。
        var rz = " pd-mz" + (ri % 2);

        // —— 自动整理格：chip + × ，外加一个 ＋ ——
        var autoCell = seg.auto.map(function (r) {
          var nm = (r.keyCell && r.keyCell.shown) || r.keyCell && r.keyCell.raw || "";
          return '<span class="pd-chip" title="' + esc(r.keyCell && r.keyCell.raw || "") +
            '">' + esc(nm) +
            '<button class="pd-chip-x" data-i="' + r.index + '" data-s="' + r.start +
            '" data-e="' + r.end + '" onclick="PD.delAutoCat(this)" title="删掉这条分类">×' +
            '</button></span>';
        }).join("");
        autoCell += '<button class="pd-chip-add" data-s="' + seg.start +
          '" data-e="' + seg.end + '" onclick="PD.openCatPick(this)"' +
          ' title="给这一页加一个分类">' +
          (autoCell ? "＋" : "＋ 添加分类") + '</button>';

        // —— 一键存入格 ——
        //    有规则：沿用配置页那套 chipsCell（codes + patterns 两行）；
        //    没规则：也给「＋ 添加标签」。以前空着一律画「—」，玩家想给这页
        //    建第一条规则时压根没入口（和配置页 2026-11-01 修过的同一个倒挂：
        //    先有标签才给＋，反过来了）。
        var bulkCell = "";
        if (seg.bulk.length) {
          // ★ 行级"有内容"判定：**整个页段**（auto + bulk 两边）任一处有
          //   chips/extras 就算 —— 矩阵一行是 auto+bulk 合并展示的，只看
          //   bulk 自己会漏掉 auto 侧的内容（6~6 宝石行误显示大按钮）。
          var rowHas = seg.auto.concat(seg.bulk).some(function (r) {
            return ((r.tagsCell || {}).chips || []).length > 0 ||
                   ((r.tagsCell || {}).extras || []).length > 0 ||
                   ((r.patCell || {}).chips || []).length > 0 ||
                   ((r.patCell || {}).extras || []).length > 0 ||
                   (r.keyCell ? 1 : 0);          // auto 的分类 chip 也算
          }) || seg.auto.length > 0;
          seg.bulk.forEach(function (r) {
            bulkCell += PD.chipsCell(r.tagsCell || {chips: [], extras: []},
                                     r.tagsCd || {key: "codes", type: "item_tags"},
                                     r.o, r.path, r.index, true, rowHas > 0);
            var patHas = ((r.patCell || {}).chips || []).length +
                         ((r.patCell || {}).extras || []).length;
            if (patHas || rowHas > 0) {
              // patterns 列 noAdd=true：自己的 ＋ 不画（合并面板是唯一入口）
              bulkCell += PD.chipsCell(r.patCell || {chips: [], extras: []},
                                       r.patCd || {key: "patterns", type: "pattern_tags"},
                                       r.o, r.path, r.index, true, rowHas > 0, true);
            }
          });
        } else {
          // ★ 行 auto 侧已有内容时降级成紧凑小「＋」（和有规则行的口径一致）
          bulkCell = '<button class="pd-chip-add empty" data-s="' + seg.start +
            '" data-e="' + seg.end + '" onclick="PD.newBulkRule(this)"' +
            ' title="给这一页建一条一键存入规则，建完就能选收什么">' +
            (seg.auto.length ? '＋' : '＋ 添加标签') + '</button>';
        }

        // —— 行首页段 ——：改这一格 = 改**这个页段**。
        //   这一行里的每条规则都跟着走（两个插件都有 / 同插件挂多个分类时也一样），
        //   否则改了主规则、其余几条仍停在原页段，一行会当场裂成两行。
        var mainRule = seg.auto[0] || seg.bulk[0];
        var also = [];
        seg.auto.concat(seg.bulk).forEach(function (r) {
          if (r === mainRule) return;
          also.push({path: r.path, table: r.table, index: r.index,
                     column: (r.pageCd && r.pageCd.key) || "page"});
        });
        var pageTd = PD.pageCell(
          {page: {start: seg.start, end: seg.end}},
          {key: "page", type: "page_range", min: 1, max: PD._stashPageMax()},
          {key: mainRule.table}, mainRule.path, mainRule.index, also);

        var flag = seg.notes.length
          ? ' <span class="pd-src warn" title="' + esc(seg.notes.join("；")) +
            '">重叠</span>' : "";
        // 删掉**这一整行**的规则（两个插件都有就都删）。以前只能一个个点 chip 的 ×，
        // 想撤掉一条规则得先把它的物品一个个删干净，很别扭。
        var idxA = seg.auto.map(function (r) { return r.index; }).join(",");
        var idxB = seg.bulk.map(function (r) { return r.index; }).join(",");
        var delBtn = '<button class="pd-btn sm ghost pd-rowdel" data-s="' + seg.start +
          '" data-e="' + seg.end + '" data-a="' + idxA + '" data-b="' + idxB +
          '" title="删掉这一页段的规则（' +
          (seg.auto.length ? "自动整理 " + seg.auto.length + " 条" : "") +
          (seg.auto.length && seg.bulk.length ? "、" : "") +
          (seg.bulk.length ? "一键存入 " + seg.bulk.length + " 条" : "") +
          '）" onclick="PD.delSeg(this)">删</button>';

        return '<tr><td class="' + rz.trim() + '">' + pageTd +
          '</td><td class="' + rz.trim() + '"><div class="pd-chips">' + autoCell +
          '</div></td><td class="' + rz.trim() + '"><div class="pd-chips">' + bulkCell +
          '</div></td><td class="' + rz.trim() + ' pd-rowops">' +
          flag + delBtn + '</td></tr>';
      }).join("");

      var head = '<tr><th style="width:150px">页段</th>' +
        '<th>自动整理<span class="pd-th-sub">一格一类，多点几条</span></th>' +
        '<th>一键存入<span class="pd-th-sub">一格可多选</span></th>' +
        '<th style="width:96px"></th></tr>';
      return '<div class="pd-card"><div class="pd-card-head">' +
        '<div class="pd-card-title">规则矩阵</div>' +
        '<div class="pd-card-desc">共 ' + order.length + ' 个页段 · 改页段/点分类即时保存 · ' +
        '同一页段两个插件都有内容时会标「重叠」</div></div>' +
        '<div class="pd-card-body">' +
        '<div class="pd-tablescroll tall" data-table="stash-matrix">' +
        '<table class="pd-table pd-matrix" data-tagsets="' + esc(tagSets) + '"><thead>' + head +
        '</thead><tbody>' + body + '</tbody></table></div>' +
        '<div class="pd-inline" style="margin-top:10px">' +
        '<button class="pd-btn sm" onclick="PD.openNewSeg()">＋ 新增页段</button>' +
        '<span class="pd-hint-inline" style="margin-left:8px">' +
        '给自动整理加一行要选一个分类；给一键存入加一行先建空的，再点它的「＋ 添加标签」</span>' +
        '</div>' +
        this.stashExcludedHtml() + '</div></div>';
    },

    /** 页级黑名单（auto 1.91.0 的 `excludedPages`）：整页退出整理，物品纹丝不动。
     *
     * ★ 2026-11-21（用户反馈）：以前**一页一个 chip**，玩家写 `692~866` 就铺出一屏
     *   175 个「第 692 页」标签，把整页淹了。现在按**连续区间**合并显示
     *   （`第 692–866 页` 一个标签），删除也按区间删。
     */
    stashExcludedHtml: function () {
      var auto = (this._stash && this._stash.plugins && this._stash.plugins.auto) || {};
      var ranges = this._pageRanges(auto.excluded_pages || []);
      var total = ranges.reduce(function (n, r) { return n + (r.end - r.start + 1); }, 0);
      var chips = ranges.map(function (r) {
        var one = r.start === r.end;
        return '<span class="pd-chip" title="第 ' + r.start + (one ? "" : "–" + r.end) +
          ' 页整页退出整理（' + (r.end - r.start + 1) + ' 页）">' +
          (one ? ("第 " + r.start + " 页") : ("第 " + r.start + "–" + r.end + " 页")) +
          '<button class="pd-chip-x" data-exs="' + r.start +
          '" data-exe="' + r.end +
          '" onclick="PD.delExcluded(this)" title="这一整段不再排除">×</button></span>';
      }).join("");
      return '<div class="pd-subsep"><b>页级黑名单</b>' +
        '<span class="pd-hint-inline">整页退出整理：物品不动、页不被认领/驱逐/当目标/页内紧凑，吸额也不会往里搬' +
        (total ? '（共 ' + total + ' 页）' : '') + '</span>' +
        '</div><div class="pd-chips" style="margin-top:6px">' + chips +
        '<input class="pd-input pd-pageadd" id="pd-excl-in" placeholder="页号，如 50 或 50~52"' +
        ' style="max-width:170px" onkeydown="if(event.keyCode===13)PD.addExcluded()">' +
        '<button class="pd-btn sm ghost" onclick="PD.addExcluded()">添加</button>' +
        '</div>';
    },

    /** 一串页号 → 连续区间 `[{start, end}]`（升序、合并相邻）。
     *
     * 显示与删除都按它来：玩家写 `692~866` 进来是 175 个数字，
     * 界面上必须还原成"一段"，否则一屏全是标签。
     */
    _pageRanges: function (pages) {
      var ps = (pages || []).filter(function (p) {
        return typeof p === "number" && isFinite(p);
      }).sort(function (a, b) { return a - b; });
      var out = [];
      ps.forEach(function (p) {
        var last = out[out.length - 1];
        if (last && p === last.end + 1) last.end = p;
        else if (last && p === last.end) { /* 重复页号：忽略 */ }
        else out.push({start: p, end: p});
      });
      return out;
    },

    // ---------- ③ 仓库快捷页（S3 改版，2026-11-22）----------
    /** 「名字 / 页数 / 颜色」一排直接编辑，**即改即存**（现有单键写口）。
     *  用户反馈：不要"跟随匹配"，编辑就要简单直接。 */
    quickEditHtml: function () {
      var qe = this._quickEdit;
      if (!qe || !(qe.rows || []).length) return "";
      var path = qe.path || "";
      var body = qe.rows.map(function (x) {
        var lb = x.label || {}, pg = x.page || {}, cl = x.color || {};
        var dp = ' data-path="' + esc(path) + '"';
        var color = String(cl.value || "#FFFFFF");
        return '<div class="pd-row"><div class="r-main pd-quickedit">' +
          '<span class="pd-quickdot" style="background:' + esc(color) + '"></span>' +
          '<input class="pd-input pd-qe-label" data-opt-text="buttons.' + x.i +
          '.label"' + dp + ' data-idx="' + (lb.idx == null ? "" : lb.idx) +
          '" value="' + esc(lb.value) +
          '" oninput="PD.onOptInput(this)" onchange="PD.onOptText(this)">' +
          '<span class="pd-qe-page"><input class="pd-input pd-qe-page-in" ' +
          'data-opt-num="buttons.' + x.i + '.page"' + dp +
          ' data-idx="' + (pg.idx == null ? "" : pg.idx) +
          '" data-min="0" data-max="1000" data-decimals="0" value="' +
          esc(pg.value) + '" onchange="PD.onOptNum(this)"></span>' +
          '<input type="color" class="pd-qe-color" value="' + esc(color) + '"' +
          dp + ' data-idx="' + (cl.idx == null ? "" : cl.idx) +
          '" onchange="PD.onQuickColor(this)" title="按钮文字颜色">' +
          '<button class="pd-btn sm ghost pd-rowdel" data-row="' + x.i +
          '" onclick="PD.delQuickBtn(this)" title="删掉这个按钮">删</button></div></div>';
      }).join("");
      return '<div class="pd-card"><div class="pd-card-head">' +
        '<div class="pd-card-title">仓库快捷页</div>' +
        '<div class="pd-card-desc">仓库里那排跳页按钮：名字 / 跳到第几页 / 文字颜色，' +
        '改完即时保存</div></div><div class="pd-card-body">' + body +
        '<div style="padding:8px 10px"><button class="pd-btn sm" onclick="PD.addQuickBtn()">' +
        '＋ 新增按钮</button></div></div></div>';
    },

    /** 新增按钮：复制最后一条（label 改「新按钮」），改文字/页数/颜色即可。 */
    addQuickBtn: async function () {
      var self = this;
      var top0 = (document.querySelector(".pd-content") || {}).scrollTop || 0;
      this.setSave("busy", "保存中…", "新增快捷页按钮");
      this._chain = this._chain.then(async function () {
        try {
          await Api.post("/api/player/stash/quick-btn", {op: "add"});
          self.setSave("saved", "已保存");
          await self.loadStash();
          setTimeout(function () {
            var b = document.querySelector(".pd-content");
            if (b && top0) b.scrollTop = top0;
          }, 300);
          return true;
        } catch (e) {
          self.setSaveFailed(e);
          self.toast("新增失败：" + errText(e), "err");
          return false;
        }
      });
      return this._chain;
    },

    /** 删按钮：编号自动前移（不留洞），确认后执行。 */
    delQuickBtn: function (btn) {
      var n = Number(btn.dataset.row);
      if (!n) return;
      var self = this;
      var top0 = (document.querySelector(".pd-content") || {}).scrollTop || 0;
      if (!window.confirm("删掉第 " + n + " 个按钮？后面的按钮编号会自动补位。")) return;
      this._chain = this._chain.then(async function () {
        try {
          await Api.post("/api/player/stash/quick-btn",
                         {op: "del", index: n});
          self.setSave("saved", "已保存");
          await self.loadStash();
          setTimeout(function () {
            var b = document.querySelector(".pd-content");
            if (b && top0) b.scrollTop = top0;
          }, 300);
          return true;
        } catch (e) {
          self.setSaveFailed(e);
          self.toast("删除失败：" + errText(e), "err");
          return false;
        }
      });
      return this._chain;
    },


    /** 颜色选择：原生色板输出小写 hex，统一转大写（与插件原配置一致）。 */
    onQuickColor: function (el) {
      var v = String(el.value || "").toUpperCase();
      if (!/^#[0-9A-F]{6}$/.test(v)) return;
      this.writeOption(el.dataset.path, Number(el.dataset.idx), v, el);
    },

    // ---------- ② 存货开关与参数（三家并列，2026-11-21）----------
    /** 从声明视图里取某个选项（和配置页**同一份数据**，写回走同一条路）。 */
    _stashOpt: function (plugin, key) {
      var v = (this._stashViews || {})[plugin];
      var hit = null;
      ((v && v.groups) || []).forEach(function (g) {
        (g.options || []).forEach(function (o) {
          if (o.key === key) hit = o;
        });
      });
      return hit;
    },

    /** 用配置页**同一套** data 属性渲染控件，change 直接调 `PD.onOptBool/onOptNum`
     *  —— 不新增写接口：`ensureTab → /api/tab/{id}/update → save`。 */
    _stashCtrl: function (plugin, key) {
      var o = this._stashOpt(plugin, key);
      if (!o) return "";
      var dp = ' data-path="' + esc(this._stashPaths[plugin] || "") +
        '" data-idx="' + (o.idx == null ? "" : o.idx) + '"';
      if (o.jpath) dp += ' data-jpath="' + esc(JSON.stringify(o.jpath)) + '"';
      if (o.type === "bool") {
        return '<label class="pd-switch"><input type="checkbox" data-opt-bool="' +
          esc(o.key) + '"' + dp + ' onchange="PD.onOptBool(this)"' +
          (String(o.value) === "true" ? " checked" : "") +
          '><span class="track"></span><span class="thumb"></span></label>';
      }
      if (o.type === "number") {
        return '<input class="pd-input pd-par-num" type="text" data-opt-num="' +
          esc(o.key) + '"' + dp +
          ' data-min="' + (o.min != null ? o.min : "") +
          '" data-max="' + (o.max != null ? o.max : "") +
          '" data-allow="' + esc((o.allow || []).join(",")) +
          '" data-hint="' + esc(o.range_hint || "") +
          '" data-decimals="' + this.numDecimals(o.value) +
          '" value="' + esc(o.value) + '" onchange="PD.onOptNum(this)">';
      }
      return "";
    },

    /** 一行参数：「中文名 + 控件」。 */
    _stashPar: function (plugin, key) {
      var o = this._stashOpt(plugin, key);
      if (!o) return "";
      var ctrl = this._stashCtrl(plugin, key);
      if (!ctrl) return "";
      return '<span class="pd-par"><span class="pd-par-l">' + esc(o.label || key) +
        '</span>' + ctrl + '</span>';
    },

    /** 互斥徽标：两家 DLL 里都内置了命名互斥才算就绪。
     *  依据是**二进制里搜互斥名**（`D2RRL-Deposit-Owner`），不是版本号比对 ——
     *  版本号会说谎（本地改过构建），互斥名不会。 */
    _mutexBadge: function () {
      var pv = (this._stash || {}).plugin_versions || {};
      var a = pv.auto || {}, b = pv.bulk || {};
      var both = a.mutex && b.mutex;
      var txt = '自动整理 ' + (a.version || "未装") + ' · 一键存入 ' +
        (b.version || "未装");
      return '<span class="pd-src' + (both ? "" : " warn") +
        '" title="两家插件都内置了「同一时刻只有一家在搬」的互斥锁：' +
        '一家正在搬材料时，另一家按 SHIFT+D 会整批跳过并写日志，不会再抢同一批物品">' +
        (both ? "存货互斥已由插件保护（" + txt + "）"
              : "插件互斥未就绪（" + txt + "，建议两家都更新到带互斥的版本）") +
        '</span>';
    },

    /** 三家的存货开关与参数。**不联动、不互斥** —— 互斥归插件；
     *  这里只是把散在三个文件里的存货键集中到一页，谁开着展开谁。 */
    stashTogglesHtml: function () {
      var self = this;
      var rows = [
        {plugin: "auto", name: "自动整理 · 整理后吸额",
         main: "enabled",
         pars: ["depositAfterOrganize", "depositMaterialsFirst", "depositMaxItems",
                "allowMixedPages"],
         note: "整理背包时把材料顺手吸进游戏原生材料仓库"},
        {plugin: "bulk", name: "一键存入",
         main: "deposit.enabled",
         pars: ["deposit.sdk_fallback", "deposit.sdk_page",
                "deposit.sdk_page_span", "deposit.skip_known_failures"],
         note: "SHIFT+D 批量存：原生材料页优先，满了才落分类页"},
        {plugin: "gold", name: "金宠捡完自动存",
         main: "deposit_to_stash",
         pars: ["deposit_page"],
         note: "金宠捡完东西后自动存进仓库"}
      ];
      // ★ 2026-11-22：混页模式开关放在**自动整理那一行的参数区**（用户要求：
      //   不要新增一列）。版本 <1.93 时该键不在声明视图里，_stashPar 返回空
      //   自然隐藏，无需额外判断。
      var body = rows.map(function (m) {
        var main = self._stashOpt(m.plugin, m.main);
        var sw = self._stashCtrl(m.plugin, m.main);
        var pars = m.pars.map(function (k) { return self._stashPar(m.plugin, k); })
          .filter(Boolean).join("");
        var off = main && String(main.value) !== "true"
          ? '<span class="pd-src">关</span> ' : "";
        return '<div class="pd-row"><div class="r-main">' +
          '<div class="r-name">' + esc(m.name) +
          (sw ? ' ' + sw : '') + (off ? ' ' + off : '') + '</div>' +
          '<div class="r-sub">' + esc(m.note) +
          (pars ? '<span class="pd-pars">' + pars + '</span>' : '') +
          '</div></div></div>';
      }).join("");
      return '<div class="pd-card"><div class="pd-card-head">' +
        '<div class="pd-card-title">存货开关与参数</div>' +
        '<div class="pd-card-desc">三家并列、各自独立 —— 拨一个只改它自己那个键 · ' +
        this._mutexBadge() + '</div></div>' +
        '<div class="pd-card-body">' + body + '</div></div>';
    },

    _stashPageMax: function () {
      var ps = (this._stash && this._stash.page_space) || {};
      return ps.total_known ? ps.total : 999;
    },

    // ---------- 规则矩阵的行级操作（2026-11-21 用户反馈补）----------
    /** 给某个页段建**第一条**一键存入规则（原来空格只画「—」，没有入口）。
     *
     * 建完立刻把标签面板挂到新规则上：玩家点一次就能选收什么，
     * 不用去猜"刚建的那条跑到哪了"。
     */
    newBulkRule: async function (btn) {
      var s = Number(btn.dataset.s), e = Number(btn.dataset.e);
      btn.disabled = true;
      try {
        var r = await Api.post("/api/player/stash/rule",
                               {op: "add", plugin: "bulk", start: s, end: e});
        await this.loadStash();
        this.toast("已建一条第 " + s + "–" + e + " 页的规则，接着选收什么", "ok");
        if (r && typeof r.index === "number") {
          var b2 = document.querySelector(
            '#pd-stash-body .pd-chip-add[data-table="page_rules"][data-row="' +
            r.index + '"][data-column="codes"]');
          if (b2) {
            var self = this, idx = r.index;
            // ★ 2026-11-22（用户三图反馈"页面回弹"）：建行渲染会让页面轻微
            //   跳动，面板又在渲染后的位置弹出 —— 玩家点的＋和面板错位，
            //   看起来像"页面弹回去了"。先把**目标行带回视口中心**再开面板，
            //   面板就贴着玩家操作的那一行。
            // ★ behavior 用默认瞬时：smooth 的滚动事件会拖到 300ms 豁免期
            //   之后，把刚打开的面板当"玩家滚走了"关掉（实测面板秒关）。
            b2.scrollIntoView({block: "center"});
            // ★ 面板取消时若这条规则还是空的 → 就地删掉（不能给 bulk 留
            //   空 page_rules：1.25.1 会整份拒绝，昨晚就是这么炸的）。
            this.openTags(b2, function () {
              Api.post("/api/player/stash/rule",
                       {op: "del", plugin: "bulk", index: idx})
                .then(function () { return self.loadStash(); })
                .catch(function () {});
            });
          }
        }
      } catch (err) {
        btn.disabled = false;
        this.toast("新建规则失败：" + errText(err), "err");
      }
    },

    /** 删掉**这一整行**的规则：两个插件都有就都删（倒序删，避免下标漂移）。 */
    delSeg: async function (btn) {
      var s = Number(btn.dataset.s), e = Number(btn.dataset.e);
      var pick = function (raw) {
        return String(raw || "").split(",")
          .filter(function (x) { return x !== ""; })
          .map(Number);
      };
      var a = pick(btn.dataset.a), b = pick(btn.dataset.b);
      var parts = [];
      if (a.length) parts.push("自动整理 " + a.length + " 条");
      if (b.length) parts.push("一键存入 " + b.length + " 条");
      if (!parts.length) return;
      if (!window.confirm("删掉第 " + s + "–" + e + " 页的规则？\n要删：" +
                          parts.join("、") +
                          "\n（删之前会自动备份整个配置文件）")) return;
      btn.disabled = true;
      var fails = [];
      try {
        for (var i = a.length - 1; i >= 0; i--) {
          try {
            await Api.post("/api/player/stash/rule",
                           {op: "del", plugin: "auto", index: a[i],
                            start: s, end: e});
          } catch (err) {
            fails.push("自动整理第 " + (a[i] + 1) + " 条：" + errText(err));
          }
        }
        for (var j = b.length - 1; j >= 0; j--) {
          try {
            await Api.post("/api/player/stash/rule",
                           {op: "del", plugin: "bulk", index: b[j]});
          } catch (err2) {
            fails.push("一键存入第 " + (b[j] + 1) + " 条：" + errText(err2));
          }
        }
      } finally {
        await this.loadStash();
      }
      if (fails.length) this.toast("有 " + fails.length + " 条没删掉：" + fails[0], "err");
      else this.toast("已删除", "ok");
    },

    /** 「＋ 新增页段」：起止页 + 加到哪个插件（auto 要顺带选分类）。 */
    openNewSeg: function () {
      PD.closeNewSeg();
      // 这里也用**分类池**（已分配的拿走后不再出现），否则玩家会选到一个
      // 注定不生效的分类，后端还会回一句"已经在这一页了"，像是界面在跟他吵架。
      var pool = this._catPool();
      var cats = pool.free;
      this._nsCat = "";
      var pop = document.createElement("div");
      pop.className = "pd-colorpop pd-tagpop";
      pop.id = "pd-newseg";
      pop.innerHTML =
        '<div class="cp-h">新增一个页段</div>' +
        '<div style="padding:8px 10px;display:flex;align-items:center;gap:8px">' +
        '<input class="pd-input" id="pd-ns-start" type="number" min="1"' +
        ' placeholder="起始页" style="width:96px">' +
        '<span style="opacity:.6">~</span>' +
        '<input class="pd-input" id="pd-ns-end" type="number" min="1"' +
        ' placeholder="结束页" style="width:96px">' +
        '<span class="pd-hint-inline">共 1–' + this._stashPageMax() + ' 页</span></div>' +
        '<div style="padding:0 10px 8px;display:flex;flex-direction:column;gap:4px">' +
        '<label class="pd-ns-opt"><input type="radio" name="pd-ns-plugin" value="bulk"' +
        ' checked onchange="PD.onNewSegPlugin()"> 一键存入' +
        ' <i>先建一条空规则，随后选收什么</i></label>' +
        '<label class="pd-ns-opt"><input type="radio" name="pd-ns-plugin" value="auto"' +
        ' onchange="PD.onNewSegPlugin()"> 自动整理' +
        ' <i>一条只收一类，要选分类</i></label></div>' +
        '<div id="pd-ns-cats" style="display:none;padding:0 10px 8px">' +
        '<div class="pd-hint-line">可用分类 ' + pool.free.length + ' / ' +
        pool.total + (pool.takenN ? ('（已用的 ' + pool.takenN + ' 个不在此列）') : '') +
        '</div>' +
        '<input class="pd-input" id="pd-ns-filter" placeholder="输入中文或代码过滤…"' +
        ' style="width:100%;margin-bottom:4px" oninput="PD.filterNewSegCats(this.value)">' +
        '<div class="pd-taglist" id="pd-ns-catlist" style="max-height:220px;overflow:auto">' +
        cats.map(function (c) {
          return '<div class="pd-tagopt" data-key="' + esc(c.key) + '"' +
            ' onclick="PD.pickNewSegCat(this)"><span class="nm">' + esc(c.label) +
            '</span><span class="cnt">' + esc(c.key) + '</span></div>';
        }).join("") + '</div></div>' +
        '<div class="pd-tagfoot">' +
        '<button class="pd-btn sm ghost" onclick="PD.closeNewSeg()">取消</button>' +
        '<button class="pd-btn sm" onclick="PD.submitNewSeg()">加进去</button></div>';
      document.body.appendChild(pop);
      pop.style.cssText += 'position:fixed;left:calc(50% - 190px);top:90px;width:380px;' +
        'max-height:76vh;overflow:auto;z-index:9999';
      var inp = document.getElementById("pd-ns-start");
      if (inp) inp.focus();
    },

    closeNewSeg: function () {
      var el = document.getElementById("pd-newseg");
      if (el && el.parentNode) el.parentNode.removeChild(el);
    },

    onNewSegPlugin: function () {
      var v = (document.querySelector('input[name="pd-ns-plugin"]:checked') || {}).value;
      var box = document.getElementById("pd-ns-cats");
      if (box) box.style.display = v === "auto" ? "" : "none";
    },

    filterNewSegCats: function (kw) {
      var q = String(kw || "").trim().toLowerCase();
      var list = document.getElementById("pd-ns-catlist");
      if (!list) return;
      list.querySelectorAll(".pd-tagopt").forEach(function (el) {
        var t = (el.textContent || "").toLowerCase();
        el.style.display = (!q || t.indexOf(q) >= 0) ? "" : "none";
      });
    },

    pickNewSegCat: function (el) {
      this._nsCat = el.dataset.key || "";
      var list = document.getElementById("pd-ns-catlist");
      if (list) {
        list.querySelectorAll(".pd-tagopt").forEach(function (x) {
          x.classList.toggle("on", x === el);
        });
      }
    },

    submitNewSeg: async function () {
      var sv = (document.getElementById("pd-ns-start") || {}).value;
      var ev = (document.getElementById("pd-ns-end") || {}).value;
      var s = parseInt(sv, 10), e = parseInt(ev, 10);
      if (!isFinite(s) || !isFinite(e) || s < 1 || e < 1) {
        this.toast("起止页都要填（页号 1 起算）", "warn");
        return;
      }
      if (!sv || !ev) { /* 只填一个时按同页处理 */ }
      if (!ev) e = s;
      if (!sv) s = e;
      if (s > e) { var t = s; s = e; e = t; }
      var mx = this._stashPageMax();
      if (e > mx) {
        this.toast("超过共享仓库总页数（第 " + mx + " 页是最后一页）", "warn");
        return;
      }
      var plug = (document.querySelector('input[name="pd-ns-plugin"]:checked') || {}).value
        || "bulk";
      var body = {op: "add", plugin: plug, start: s, end: e};
      if (plug === "auto") {
        if (!this._nsCat) {
          this.toast("给自动整理加规则要先选一个分类", "warn");
          return;
        }
        body.key = this._nsCat;
      }
      var btn = document.querySelector('#pd-newseg .pd-tagfoot .pd-btn:last-child');
      if (btn) btn.disabled = true;
      try {
        var r = await Api.post("/api/player/stash/rule", body);
        this.closeNewSeg();
        this.toast("已加第 " + s + "–" + e + " 页（" +
                   (plug === "auto" ? "自动整理" : "一键存入") + "）", "ok");
        await this.loadStash();
        if (plug === "bulk" && r && typeof r.index === "number") {
          var b2 = document.querySelector(
            '#pd-stash-body .pd-chip-add[data-table="page_rules"][data-row="' +
            r.index + '"][data-column="codes"]');
          if (b2) this.openTags(b2);
        }
      } catch (err) {
        if (btn) btn.disabled = false;
        this.toast("新增失败：" + errText(err), "err");
      }
    },

    /** 给某个页段加一个 auto 分类：弹出全量分类词典（109 条，可过滤）。 */
    /** 自动整理的**分类池**：已经分配给某个页段的分类，从池子里拿走。
     *
     * 为什么必须拿走：插件按 `categoryPages` 的数组顺序**先命中者生效**，
     * 同一个分类分到两个页段时，第二条永远轮不到 —— 界面上却照样画着，
     * 玩家会以为配好了（一个会撒谎的界面）。
     *
     * 想"挪页"：先在原页段把它删掉（池子自动恢复），再到新页段加。
     *
     * 数据来源是 overview 里的 `plugins.auto.pages[].key`（已解析成裸值），
     * 不用声明视图里的 `keyCell.raw`（那个带引号）。
     */
    _catPool: function () {
      var all = (this._stash && this._stash.auto_categories) || [];
      var usedInfo = {};
      var auto = ((this._stash || {}).plugins || {}).auto || {};
      (auto.pages || []).forEach(function (p) {
        if (p && p.key) usedInfo[p.key] = {start: p.start, end: p.end};
      });
      // ★ 2026-11-21（用户反馈）：已用的**不藏掉，置灰列在池子底部**并标明页段 ——
      //   这样"挪页"时能直接看到它在哪，点它就知道先去哪删。
      var free = all.filter(function (c) { return !usedInfo[c.key]; });
      var taken = all.filter(function (c) { return !!usedInfo[c.key]; })
        .map(function (c) {
          return {key: c.key, label: c.label, seg: usedInfo[c.key]};
        });
      return {all: all, free: free, taken: taken,
              takenN: taken.length, total: all.length};
    },

    openCatPick: function (btn) {
      if (window.PD && PD.closeCatPick) PD.closeCatPick();
      var pool = this._catPool();
      if (!pool.total) {
        this.toast("分类词典没读到（插件声明缺失），暂时不能加分类", "warn");
        return;
      }
      if (!pool.free.length) {
        this.toast("分类池空了：这 " + pool.total + " 个分类都已经分配过页段" +
                   "（想挪位置，先去原页段把它删掉）", "warn");
        return;
      }
      var pop = document.createElement("div");
      pop.className = "pd-colorpop pd-tagpop pd-poolpop";
      pop.id = "pd-catpop";
      // ★ 2026-11-21（用户反馈「小框显示不全」）：弹窗改成 **flex 列布局** ——
      //   标题和过滤框固定，只有中间列表滚动，底部说明与「取消」**永远可见**。
      //   以前整个弹窗 overflow:auto，列表一长底部就被推到可视区外。
      pop.innerHTML = '<div class="cp-h">给第 ' + btn.dataset.s + '–' + btn.dataset.e +
        ' 页加一个分类<span class="cp-sub">池里还有 ' + pool.free.length +
        ' / ' + pool.total + ' 个</span></div>' +
        '<div class="pd-poolfilter"><input class="pd-input" id="pd-cat-filter"' +
        ' placeholder="输入中文或代码过滤…" style="width:100%"' +
        ' oninput="PD.filterCats(this.value)"></div>' +
        '<div class="pd-taglist pd-poollist" id="pd-catlist">' +
        pool.free.map(function (c) {
          return '<div class="pd-tagopt" data-key="' + esc(c.key) + '"' +
            ' data-s="' + esc(btn.dataset.s) + '" data-e="' + esc(btn.dataset.e) + '"' +
            ' onclick="PD.pickCat(this)">' +
            '<span class="nm">' + esc(c.label) + '</span>' +
            '<span class="cnt">' + esc(c.key) + '</span></div>';
        }).join("") +
        // 已分配的：置灰收在底部，点它告诉你去哪删（挪页的入口）
        (pool.takenN
          ? '<div class="pd-pool-sep">已分配 ' + pool.takenN +
            ' 个（要用得先去原页段删掉）</div>' +
            pool.taken.map(function (c) {
              return '<div class="pd-tagopt off" data-key="' + esc(c.key) + '"' +
                ' onclick="PD.pickCatUsed(this)" title="已分配给第 ' +
                c.seg.start + '–' + c.seg.end + ' 页">' +
                '<span class="nm">' + esc(c.label) + '</span>' +
                '<span class="cnt">第 ' + c.seg.start + '–' + c.seg.end + ' 页</span></div>';
            }).join("")
          : "") + '</div>' +
        '<div class="pd-poolfoot2">' +
        '<div class="pd-hint-inline">上面的能直接加；置灰的是已经分配了页段的 —— 一个分类只能占一个页段</div>' +
        '<div class="pd-tagfoot"><button class="pd-btn sm ghost"' +
        ' onclick="PD.closeCatPick()">取消</button></div></div>';
      document.body.appendChild(pop);
      var r = btn.getBoundingClientRect();
      var pw = 340, ph = Math.min(420, window.innerHeight - 40);
      var left = Math.max(10, Math.min(r.left, window.innerWidth - pw - 10));
      var top = r.bottom + 6;
      if (top + ph > window.innerHeight - 10) top = Math.max(10, r.top - ph - 6);
      pop.style.cssText += 'position:fixed;left:' + left + 'px;top:' + top +
        'px;width:' + pw + 'px;max-height:' + ph + 'px;z-index:9999';
      this._catOpenedAt = Date.now();
    },

    closeCatPick: function () {
      var el = document.getElementById("pd-catpop");
      if (el) el.remove();
    },

    filterCats: function (q) {
      q = String(q || "").trim().toLowerCase();
      document.querySelectorAll("#pd-catlist .pd-tagopt").forEach(function (el) {
        var t = (el.textContent || "").toLowerCase();
        el.style.display = (!q || t.indexOf(q) >= 0) ? "" : "none";
      });
    },

    /** 点了**已分配**的分类：不去添加，告诉玩家它在哪、怎么挪。 */
    pickCatUsed: function (el) {
      var pool = this._catPool();
      var hit = pool.taken.filter(function (c) { return c.key === el.dataset.key; })[0];
      if (!hit) return;
      this.toast("「" + hit.label + "」已经分配给第 " + hit.seg.start + "–" +
                 hit.seg.end + " 页：先在那一行点它的 × 删掉，再回到这里加", "warn");
    },

    pickCat: async function (el) {
      var s = Number(el.dataset.s), e = Number(el.dataset.e), key = el.dataset.key;
      this.closeCatPick();
      try {
        await Api.post("/api/player/stash/category",
                       {op: "add", key: key, start: s, end: e});
        this.toast("已加分类：" + (el.textContent || "").split(key)[0], "ok");
        await this.loadStash();
      } catch (err) {
        this.toast("加分类失败：" + errText(err), "err");
      }
    },

    delAutoCat: async function (btn) {
      var nm = (btn.parentNode && btn.parentNode.textContent || "").replace("×", "").trim();
      if (!window.confirm("删掉「" + nm + "」这条分类？\n它会从自动整理的规则里移除。")) return;
      try {
        await Api.post("/api/player/stash/category",
                       {op: "del", index: Number(btn.dataset.i),
                        start: Number(btn.dataset.s), end: Number(btn.dataset.e)});
        this.toast("已删除", "ok");
        await this.loadStash();
      } catch (err) {
        this.toast("删除失败：" + errText(err), "err");
      }
    },

    addExcluded: async function () {
      var inp = document.getElementById("pd-excl-in");
      var raw = String(inp && inp.value || "").trim();
      if (!raw) return;
      var auto = (this._stash && this._stash.plugins && this._stash.plugins.auto) || {};
      var pages = (auto.excluded_pages || []).slice();
      raw.split(/[,，\s]+/).forEach(function (tok) {
        var m = String(tok).match(/^(\d+)\s*[~\-–]\s*(\d+)$/);
        if (m) {
          var a = Number(m[1]), b = Number(m[2]);
          if (a > b) { var t = a; a = b; b = t; }
          if (b - a > 200) { b = a + 200; }      // 防止手滑写 1~1000
          for (var i = a; i <= b; i++) pages.push(i);
        } else if (/^\d+$/.test(tok)) {
          pages.push(Number(tok));
        }
      });
      try {
        var r = await Api.post("/api/player/stash/excluded-pages", {pages: pages});
        this.toast(r && r.changed ? "已加入页级黑名单" : "没有变化", "ok");
        await this.loadStash();
      } catch (err) {
        this.toast("保存失败：" + errText(err), "err");
      }
    },

    /** 移除一整段页级黑名单（显示已按连续区间合并，删也必须按段删）。 */
    delExcluded: async function (btn) {
      var auto = (this._stash && this._stash.plugins && this._stash.plugins.auto) || {};
      var s = Number(btn.dataset.exs), e = Number(btn.dataset.exe);
      var pages = (auto.excluded_pages || []).filter(function (x) {
        return x < s || x > e;
      });
      try {
        await Api.post("/api/player/stash/excluded-pages", {pages: pages});
        this.toast(s === e ? ("已移出第 " + s + " 页")
                           : ("已移出第 " + s + "–" + e + " 页"), "ok");
        await this.loadStash();
      } catch (err) {
        this.toast("保存失败：" + errText(err), "err");
      }
    },

    toggleHealth: function (btn) {
      var box = document.getElementById("pd-hs-d-" + btn.dataset.g);
      if (!box) return;
      var open = box.style.display !== "none";
      box.style.display = open ? "none" : "";
      btn.textContent = open ? "明细" : "收起";
    },
    // ---------- 滚动位置保护（2026-11-01 用户反馈：改一格页号就跳回顶部）----------
    /** 配置视图里「内部可滚容器」（长表格）的位置，按表名记。
     *  这些容器是卡片里的独立滚动区，整块重渲染后新节点的 scrollTop 是 0。 */
    innerScroll: function () {
      var m = {};
      document.querySelectorAll("#pd-cfg-view .pd-tablescroll[data-table]")
        .forEach(function (el) { m[el.dataset.table] = el.scrollTop; });
      return m;
    },
    restoreInnerScroll: function (m) {
      if (!m) return;
      Object.keys(m).forEach(function (k) {
        // 2026-11-21：存货页的长表也按同一份记录恢复
        var sel = '.pd-tablescroll[data-table="' + k.replace(/"/g, '\\"') + '"]';
        var el = document.querySelector('#pd-cfg-view ' + sel) ||
                 document.querySelector('#pd-stash-body ' + sel);
        if (el) el.scrollTop = m[k];
      });
    },
    /** 包住一次「重建 DOM」：跑完把内容区 + 长表格的滚动位置一起放回去。
     *
     *  改页号 / 拨开关 / 加删一行这些操作，最后都会整块重渲染 —— 新节点的
     *  scrollTop 天然是 0，玩家改一个格子，列表就跳回第一条。
     *  用法：await PD.keepScroll(function () { ...重建... });
     */
    keepScroll: async function (fn) {
      var box = document.querySelector(".pd-content");
      var top = box ? box.scrollTop : 0;
      var inner = this.innerScroll();
      try {
        await fn();
      } finally {
        // ★ 2026-11-21（用户反馈「添加标签成功后还是会回到顶部」）：原来只等
        //   一帧 —— 但大表格（38 行 + chips）+ 字体的布局恢复不止一帧，
        //   设早了 scrollTop 会被浏览器**夹回 0 附近**，表现就是回顶。
        //   改成循环重试：每帧设一次，直到内容高度装得下目标滚动位置
        //   （或约 260ms 超时放弃，不无限等）。
        var frames = 0;
        var settle = function () {
          return new Promise(function (res) {
            requestAnimationFrame(function () { res(); });
          });
        };
        // ★ 2026-11-22（用户反馈"点击添加标签后还是回顶"）：16 帧(260ms)不够 ——
        //   loadStash 要串行拉 3 份声明视图再渲染 38 行大表，260ms 时高度常常
        //   还没恢复，循环耗尽后没人再设 → 回顶。放宽到 200 帧(约 3.3s)，
        //   成功即提前退出，失败兜底也比"没人恢复"强。
        for (var i = 0; i < 200; i++) {
          await settle();
          var b2 = document.querySelector(".pd-content");
          if (!b2) break;
          b2.scrollTop = top;
          this.restoreInnerScroll(inner);
          if (top === 0 || b2.scrollHeight >= top + b2.clientHeight) break;
        }
      }
    },

    renderConfigView: async function (i) {
      // 同一项重渲染（刷新 / 加行之后）要把「滚到哪儿」和「更多选项开没开」
      // 一起保住。否则每次刷新都弹回顶部，看着就像下半部分内容丢了。
      var same = (i === this._cfgIdx);
      // ★ 2026-11-01：还要保住**玩家正在编辑的现场**（焦点格子、光标位置、
      //   已经敲进去但还没提交的数）。重建会把旧节点连根拔掉 —— 焦点没了、
      //   字也没了，玩家看到的就是「输入的数值自己变回去了」。
      var editing = same ? this.snapshotEditing() : null;
      var cbox = document.querySelector(".pd-content");
      // 优先用 `loadConfig` 在**清空内容之前**抓到的位置：那时滚动高度还在，
      // 一旦把 host 换成骨架屏，内容塌陷会把 scrollTop 夹回 0（实测就是这样归零的）
      var keepScroll = same
        ? (this._keepScroll || (cbox ? cbox.scrollTop : 0))
        : 0;
      // ★ 长表格有自己的滚动区：换配置（same=false）就别把它带过去，
      //   同一项重渲染则要原样还回去（loadConfig 那条路会提前抓一份，
      //   因为它的骨架屏已经把旧 DOM 换掉了）
      var keepInner = same ? (this._keepInner || this.innerScroll()) : {};
      this._keepScroll = 0;
      this._keepInner = null;
      this._cfgIdx = i;
      var host = document.getElementById("pd-cfg-view");
      var it = (this._cfgList || [])[i];
      if (!it) return;
      var p = it.plugin, sc = it.scope;
      host.innerHTML = '<div class="pd-skel"><i></i><i></i><i></i></div>';
      var path = p.config_path;
      this._saveTarget = path;
      // 来源提示（配置页的「徽标」）：全局的一直生效，模组的只在该模组启动时生效
      var badge = this.srcBadge(sc);
      var srcNote = sc.is_global
        ? "一直生效"
        : ("只在启动 " + esc(sc.mod_name || sc.label) + " 这个模组时生效");
      var srcEl = document.getElementById("pd-cfg-src");
      if (srcEl) srcEl.innerHTML = "来源：" + badge + " · " + srcNote;
      this._cfgSrcHtml = " " + badge;
      this._cfgTitle = p.display_name || p.stem || "";
      this.syncFavFlag(path);
      var view = null, err = "";
      try {
        view = await Api.get("/api/player/options" + q({path: path}));
      } catch (e) { err = errText(e); }
      if (err) {
        host.innerHTML = '<div class="pd-empty"><b>读取配置失败</b>' + esc(err) + '</div>';
        return;
      }
      if (!view || view.ok === false) {
        var mk = await this.machineView(p, path);
        host.innerHTML = mk.html;
        return;
      }
      if (view.title) this._cfgTitle = view.title;
      var self = this;
      var mainG = [], advG = [];
      (view.groups || []).forEach(function (g) {
        if (g.advanced) { advG.push(g); return; }
        // ★ 2026-11-01：单个选项上的 advanced 以前**根本没被读**（只有整组
        //   advanced 才算数），于是「诊断参考线」「游戏内面板配色」这类
        //   高级项混在常用列表里，玩家看到一堆不该操心的键。
        //   这里按项拆：非高级留常用，高级挪到下面「更多选项」。
        var keep = [], moved = [];
        (g.options || []).forEach(function (o) {
          (o.advanced ? moved : keep).push(o);
        });
        if (keep.length) {
          mainG.push({ id: g.id, name: g.name, advanced: false, options: keep });
        }
        if (moved.length) {
          advG.push({ id: (g.id || "g") + "-adv", name: g.name + " · 高级",
                      advanced: true, options: moved });
        }
      });
      var html = "";
      if (mainG.length) {
        html += '<div class="pd-card"><div class="pd-card-head">' +
          '<div class="pd-card-title">' + esc(view.title || p.display_name) +
          ' · 常用选项' + (this._cfgSrcHtml || "") + '</div>' +
          '<div class="pd-card-desc">这些是经过挑选、对玩家有用的选项；改完立即保存</div>' +
          '</div><div class="pd-card-body">' +
          mainG.map(function (g) {
            var rows = g.options.map(function (o) { return self.optionRow(o, false, path); }).join("");
            // 只有一个分组时不再重复组名（标题里已经写了「常用选项」）
            var multi = (mainG.length + advG.length) > 1;
            return (multi && g.name && g.id !== "main"
                    ? '<div class="pd-sub" style="margin:6px 0 2px">' + esc(g.name) + '</div>'
                    : "") + rows;
          }).join("") + '</div></div>';
      }
      if (advG.length) {
        var inner = advG.map(function (g) {
          var rows = g.options.map(function (o) { return self.optionRow(o, true, path); }).join("");
          return '<div class="pd-grp" onclick="PD.toggleGroup(this)"><b>' + esc(g.name) + '</b>' +
            '<span class="cnt">' + g.options.length + ' 项</span><span class="go">›</span></div>' +
            '<div class="pd-grp-inner">' + rows + '</div>';
        }).join("");
        html += '<div class="pd-collapse" id="pd-cfg-more">' +
          '<button class="pd-collapse-btn" id="pd-cfg-more-btn" onclick="PD.toggleCfgMore()">' +
          '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>' +
          '更多选项（高级）' +
          '<svg class="chev" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 6 15 12 9 18"/></svg>' +
          '</button><div class="pd-collapse-body">' + inner + '</div></div>';
      }
      // 声明里标了「这里可以加一条」的编号子表（buttons / category …）
      var subs = view.subtable_add || [];
      if (subs.length) {
        html += subs.map(function (sb) {
          return '<div class="pd-subadd"><div class="txt"><b>' +
            esc(sb.label || "新增一条") + '</b>' +
            (sb.desc ? '<span>' + esc(sb.desc) + '</span>' : "") +
            '</div><button class="pd-btn sm" data-table="' + esc(sb.prefix) +
            '" data-path="' + esc(path) + '" onclick="PD.addSubtableRow(this)">' +
            '＋ 新增</button></div>';
        }).join("");
      }
      host.innerHTML = html + this.saveBarHtml(view);
      document.body.classList.add("has-savebar");
      if (this._cfgMoreOpen) {
        var cm = document.getElementById("pd-cfg-more");
        if (cm) cm.classList.add("open");
      }
      if (keepScroll || (keepInner && Object.keys(keepInner).length) || editing) {
        // 等这一帧布局算完再设，否则 scrollTop 会被浏览器按旧高度夹回 0
        var self2 = this;
        requestAnimationFrame(function () {
          if (cbox && keepScroll) cbox.scrollTop = keepScroll;
          self2.restoreInnerScroll(keepInner);
          // 先还原「敲了没提交」的字，再还原焦点 —— 顺序反过来会被后面的
          // 赋值把光标顶到末尾
          self2.restoreEditing(editing);
        });
      }
    },

    /** 底部常驻保存条：一直贴在内容区底部，不随内容滚走（用户 2026-11-01 要求）。
     *  自动保存是默认行为，这条负责「看得见已经保存到哪儿」+ 一个手动落盘口。 */
    saveBarHtml: function (view) {
      var n = 0;
      (view.groups || []).forEach(function (g) {
        (g.options || []).forEach(function (o) {
          if (o.present && !o.readonly) n++;
        });
      });
      return '<div class="pd-savebar" id="pd-savebar">' +
        '<span class="txt" id="pd-savebar-txt">' + n + ' 项可改 · 改完立即保存</span>' +
        '<span class="sp"></span>' +
        '<button class="pd-btn ghost" onclick="PD.resetConfig()">恢复默认</button>' +
        '<button class="pd-btn primary" onclick="PD.flushSave()">保存</button>' +
        '</div>';
    },
    /** 「保存」：把当前打开的这个配置立刻落盘（自动保存之外的显式兜底）。 */
    flushSave: async function () {
      if (!this.guardWrite()) return;
      var p = this._saveTarget;
      if (!p) { this.toast("没有打开中的配置", "warn"); return; }
      this.setSave("busy", "保存中…", "正在写入 " + p);
      try {
        // ★ 2026-11-01（用户反馈「输入的数值没有被真实保存」）：
        //   先把排队中的单元格/选项写入**做完**，再丢掉 tab 缓存从磁盘重读。
        //   不然点「保存」时会拿一份**改动之前**的缓存整份写回去，把刚落的
        //   改动原样盖掉 —— 表现就是「我明明点了保存，值又变回去了」。
        try { await this._chain; } catch (e) { /* 前面失败已 toast */ }
        this._tabs.delete(p);
        var t = await this.ensureTab(p);
        await Api.post("/api/tab/" + t.id + "/save", {allow_while_running: false});
        this.setSave("saved", "已保存 " + new Date().toTimeString().slice(0, 8), "");
        this.toast("已保存", "ok");
      } catch (e) {
        this.setSave("err", "保存失败", errText(e));
        this.toast("保存失败：" + errText(e), "err");
      }
    },
    resetConfig: function () {
      this.toast("恢复默认请到开发者模式的文件编辑器里做（避免一键清空全部设置）", "warn");
    },

    /** 未声明配置：机翻兼容显示（需求确认 Q3）。
     *  全部键名机翻中文（走翻译缓存），勾选暴露与否不在玩家侧 —— 这里
     *  只做「看得懂、改得了」的最小兼容：bool 给开关，其它给文本框。
     *  翻译失败如实退回原名并标「未校对」。 */
    machineView: async function (p, path) {
      var t = null;
      try { t = await this.ensureTab(path); } catch (e) {}
      if (!t) return {html: '<div class="pd-empty"><b>打不开配置</b>文件可能不存在。</div>'};
      var keys = [];
      ((t.data && t.data.groups) || []).forEach(function (g) {
        var sec = (g.section || "").replace(/^\[/, "").replace(/\]$/, "");
        (g.entries || []).forEach(function (e) {
          keys.push({section: sec, key: e.key, value: e.value, vtype: e.vtype,
                     idx: e.idx});
        });
      });
      keys = keys.filter(function (k) { return k.vtype !== "array"; });
      if (!keys.length) {
        return {html: '<div class="pd-empty"><b>这份配置没有可改的选项</b></div>'};
      }
      // 批量机翻（每批 40 条，失败不阻断）
      var texts = keys.map(function (k) { return k.key; });
      var map = {};
      for (var i = 0; i < texts.length; i += 40) {
        try {
          var r = await Api.post("/api/hub/translate", {texts: texts.slice(i, i + 40)});
          if (r && r.map) Object.assign(map, r.map);
        } catch (e) { break; }
      }
      var rows = keys.map(function (k) {
        var zh = map[k.key] || k.key;
        var mark = map[k.key] ? "" : ' <span class="pd-mono">（未校对）</span>';
        var ctrl;
        if (k.vtype === "bool") {
          ctrl = '<label class="pd-switch"><input type="checkbox" data-opt-bool="' +
            esc(k.key) + '" data-path="' + esc(path) + '" data-idx="' + k.idx + '"' +
            ' onchange="PD.onOptBool(this)"' +
            (k.value === "true" ? " checked" : "") + '><span class="track"></span>' +
            '<span class="thumb"></span></label>';
        } else if (k.vtype === "number") {
          ctrl = '<input class="pd-input" style="max-width:110px" type="text" data-opt-num="' +
            esc(k.key) + '" data-path="' + esc(path) + '" data-idx="' + k.idx + '"' +
            ' oninput="PD.onOptInput(this)" onchange="PD.onOptNum(this)" value="' +
            esc(k.value) + '">';
        } else {
          ctrl = '<input class="pd-input" style="max-width:200px" type="text" data-opt-text="' +
            esc(k.key) + '" data-path="' + esc(path) + '" data-idx="' + k.idx + '"' +
            ' oninput="PD.onOptInput(this)" onchange="PD.onOptText(this)" value="' +
            esc(k.value) + '">';
        }
        return '<div class="pd-row"><div class="r-main">' +
          '<div class="r-name">' + esc(zh) + mark + '</div>' +
          '<div class="r-sub pd-mono">' + esc((k.section ? k.section + "." : "") + k.key) + '</div>' +
          '</div><div class="r-side">' + ctrl + '</div></div>';
      }).join("");
      return {html: '<div class="pd-card"><div class="pd-card-head">' +
        '<div class="pd-card-title">' + esc(p.display_name || p.stem) +
        (this._cfgSrcHtml || "") + '</div>' +
        '<div class="pd-card-desc">这个插件还没有中文选项声明，下面按原文键名机翻显示（未校对）</div>' +
        '</div><div class="pd-card-body">' + rows + '</div></div>'};
    },

    // ==================== 整合包页（对齐：T5 计划 + T7 执行）====================
    //
    // 这一页的职责很少：**把计划说人话，把执行权交给玩家**。
    // 计划本身是后端算的（`/api/remote/plan`），这里只做四件事：
    //   ① 一句话结论（要不要对齐）+ 唯一主操作按钮；
    //   ② 五段明细，每段可折叠（要写什么 / 可选清理 / 你的改动 / 提醒 / 记录）；
    //   ③ 勾选（候选默认按后端给的 `defaultSelected`，D4 决策）；
    //   ④ 执行时轮询进度，失败把中文原因原样显示 —— 不翻译、不美化。
    //
    // 注意：不在这里做任何「推断」：要写什么完全来自 `plan.segments`，
    //   候选来自 `plan.deleteCandidates`。前端多算一遍就是两套判据，迟早分叉。

    /** 字节数转人话（1024 进制，与项目其它页面一致）。 */
    _alBytes: function (n) {
      n = n || 0;
      if (n < 1024) return n + " B";
      if (n < 1048576) return Math.round(n / 1024) + " KB";
      if (n < 1073741824) return (n / 1048576).toFixed(1) + " MB";
      return (n / 1073741824).toFixed(2) + " GB";
    },

    /** 本页的勾选状态：`path -> true`。切换页面会重建，所以存在实例上。 */
    _alSel: null,
    _alOpen: null,
    _alPollTimer: 0,
    _alToken: "",

    loadAlign: async function (force, mode) {
      var host = document.getElementById("pd-align-body");
      if (!host) return;
      if (!this._alSel) this._alSel = {};
      if (!this._alOpen) this._alOpen = {write: false, cand: true, warn: false, hist: false};
      // 骨架屏要**说清在等什么**：冷缓存时后端要逐文件校验 8,033 个文件（约 6 秒），
      // 只给三根跳动的小条，玩家会以为页面死了（2026-12-12 玩家实测反馈）。
      // T14 restore：还要扫运行时产物（.meta），比普通 hash 慢一点，文案分开说。
      host.innerHTML = '<div class="pd-skel"><i></i><i></i><i></i></div>' +
        '<div class="pd-skel-hint">' +
        (mode === "restore"
          ? "正在核对全部文件（含运行时缓存元数据）…"
          : "正在把游戏目录和清单对一遍（首次约 6 秒，之后走缓存）…") +
        '</div>';
      var plan = null, err = "";
      try {
        plan = await Api.get("/api/remote/plan" + q({
          refresh: force ? 1 : 0,
          mode: mode || "",
        }));
      } catch (e) {
        err = errText(e);
      }
      if (!plan) {
        host.innerHTML = '<div class="pd-al-sum warn">' +
          '<span class="ic">' + this.icon("alert") + '</span>' +
          '<span class="txt"><span class="t1">还读不到整合包清单</span>' +
          '<span class="t2">' + esc(err) + '</span></span></div>';
        return;
      }
      this._alPlan = plan;
      host.innerHTML = this.alignHtml(plan);
      this.updateAlignCount(plan);
      // 勾选计数要跟着重建刷新一次（否则换页回来显示「都不勾」而实际还勾着）
      this.alSelNum();
      // 快速模式（size）的结果已经上了屏：后台正在算 hash 精确版，
      // 算完写缓存，下次进来就是精确的。这里明说「结果可能有出入」，别让
      // 玩家把快速结果当成最终答案。
      if (plan.degraded) {
        this.toast("快速结果已出（只比了文件大小）。内容级校验正在后台进行，" +
                   "约半分钟后点「重新检查」可看精确结果", "ok", 8000);
      }
    },

    /** 侧栏红点：有必须做的动作时显示条数；「可选清理」不算必须。 */
    updateAlignCount: function (plan) {
      var el = document.getElementById("pd-align-cnt");
      if (!el) return;
      var c = (plan && plan.counts) || {};
      var n = (c.write || 0) + (c.disabled || 0)
        + ((plan && plan.config && plan.config.ensure)
            ? plan.config.ensure.filter(function (x) { return x.op === "set"; }).length : 0)
        + ((plan && plan.config && plan.config.ifMissing)
            ? plan.config.ifMissing.filter(function (x) { return x.op === "write"; }).length : 0);
      if (n > 0) { el.textContent = n; el.style.display = ""; }
      else { el.style.display = "none"; }
    },

    /** 一个简单的小图标集：只画本页用到的，避免引外层依赖。 */
    icon: function (name) {
      var p = {
        ok: '<path d="M20 6L9 17l-5-5"/>',
        alert: '<circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16h.01"/>',
        down: '<path d="M12 5v14M5 12l7 7 7-7"/>',
        caret: '<path d="M9 6l6 6-6 6"/>',
      }[name] || "";
      return '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" ' +
        'stroke="currentColor" stroke-width="2" stroke-linecap="round" ' +
        'stroke-linejoin="round">' + p + '</svg>';
    },

    /** 整页 HTML。五段：结论 / 要写什么 / 可选清理 / 你的改动 / 提醒 / 记录。 */
    alignHtml: function (plan) {
      var self = this;
      var c = plan.counts || {};
      var m = plan.manifest || {};
      var cfg = plan.config || {};
      var nCfgWrite = (cfg.ifMissing || []).filter(function (x) { return x.op === "write"; }).length;
      var nCfgSet = (cfg.ensure || []).filter(function (x) { return x.op === "set"; }).length;
      var needWrite = (c.write || 0) + (c.disabled || 0) + nCfgWrite + nCfgSet;
      var needPack = (c.write || 0) + nCfgWrite > 0;
      var packOk = !needPack || (plan.pack && plan.pack.found);
      // ★ 2026-12-13 修：原先只看 `plan.running`（出计划那一刻的快照）。
      //   游戏在页面开着的时候被关掉 → 顶部已经显示「游戏未运行」，
      //   页面上却还挂着「检测到游戏正在运行，关闭后点重新检查」，按钮也是灰的。
      //   实测截图（07:30）就是这个矛盾。改为**以实时状态为准**，计划值只兜底。
      var liveRun = !!(self.env && (self.env.loader_running || self.env.game_running));
      var running = self.env ? liveRun : !!plan.running;

      // ---- ① 结论 ----
      var cls = plan.clean ? "ok" : "warn";
      var t1 = plan.clean ? "已是最新，不用对齐"
        : ("有 " + needWrite + " 项需要处理");
      // T11 清单签名：ok 静默（绿√不添噪）；invalid/unsigned 给一条小字 ——
      // invalid 时执行端点会硬拒，这里提前说清，玩家不用点完才知道。
      var sigLine = "";
      var sig = plan.signature || {};
      if (sig.state === "invalid") {
        cls = "warn";
        sigLine = '<div class="pd-banner">⚠ 清单签名验证失败 —— 可能被改动过，' +
          '对齐会被拒绝执行。' + esc(sig.note || "") + '</div>';
      } else if (sig.state === "unsigned" || sig.state === "no-key") {
        sigLine = '<div class="pd-al-note dim">清单未签名（作者没有附带签名文件，' +
          '或本机未配置公钥）—— 可以正常使用</div>';
      }
      var t2;
      if (plan.clean) {
        t2 = "清单 " + esc(m.patchVersion || "?") + " · " + (c.files || 0) +
          " 个文件全部就位" +
          (c.candidates ? ("；另有 " + c.candidates + " 项可选清理（" +
            esc(self._alBytes(c.candidateBytes)) + "），不勾也行") : "");
      } else {
        var bits = [];
        if (c.write) bits.push("补 " + c.write + " 个文件");
        if (c.disabled) bits.push("校正 " + c.disabled + " 个插件的启停");
        if (nCfgWrite) bits.push("补 " + nCfgWrite + " 份缺失配置");
        if (nCfgSet) bits.push("校准 " + nCfgSet + " 个设置项");
        t2 = bits.join("、") +
          (c.bytesToWrite ? ("；要写入 " + esc(self._alBytes(c.bytesToWrite))) : "") +
          "。清单 " + esc(m.patchVersion || "?") + " · " + (c.files || 0) + " 个文件";
        if (!packOk) {
          // 给真实落点（绝对路径），不再只说「release/」——那是发布方的工作目录，
          // 玩家照做放对了自己那份也不生效。后端在 pack.whereToPut 里给首选路径。
          var putAt = (plan.pack && plan.pack.whereToPut) || "";
          t2 += "。⚠ 本地没有安装包 —— 把 " +
            (plan.pack && plan.pack.partCount
              ? ("这 " + plan.pack.partCount + " 个分片") : "安装包和 pack.json") +
            (putAt ? ("放到 " + putAt + " 里") : "放到数据目录的 packs\\ 里") +
            "，再点「重新检查」";
        }
      }
      var btn = "";
      if (!plan.clean) {
        btn = '<button class="pd-btn primary" id="pd-al-go"' +
          (running ? " disabled" : (packOk ? "" : " disabled")) + '>' +
          '开始对齐</button>';
      }
      // T14 强制恢复：低调入口，只在对齐完成态（clean）显示 —— 恢复是
      // 对齐的反向操作，常态用不到；「有东西要对齐」时先把对齐做完。
      if (plan.clean && !running) {
        // ★ 2026-12-13（截图反馈：勾了「彻底删」却无处执行）：
        //   clean 状态下原本只有「强制恢复…」和「重新检查」，勾选的候选
        //   没有执行入口 —— 那句“勾了也只是移走”变成了空话。
        //   这里给一个主按钮，勾选数 > 0 时才显示（由 alSelNum 控制）。
        btn += '<button class="pd-btn primary" id="pd-al-clean" hidden>' +
          '清理所选</button>';
        btn += '<button class="pd-btn sm ghost" id="pd-al-restore"' +
          ' title="把全部受管文件重置为发布时的版本（含你改过的配置与运行时缓存元数据）">' +
          '强制恢复…</button>';
      }
      btn += '<button class="pd-btn sm ghost" id="pd-al-recheck"' +
        (running ? " disabled" : "") + '>重新检查</button>';

      var html = '<div class="pd-al-sum ' + cls + '">' +
        '<span class="ic">' + self.icon(plan.clean ? "ok" : "alert") + '</span>' +
        '<span class="txt"><span class="t1">' + esc(t1) + '</span>' +
        '<span class="t2">' + esc(t2) + '</span></span>' +
        '<span class="acts">' + btn + '</span></div>' +
        // 当前对齐的版本 vs GitHub 最新（用户要求，对齐 ESR 原版启动器的体验）
        '<div class="pd-al-ver" id="pd-al-ver">' + self.packVerLine() + '</div>' +
        sigLine;

      // 游戏在跑：写盘会被占用，直接拦在这一层（后端也会拦，双保险）
      if (running) {
        html += '<div class="pd-banner">检测到游戏正在运行 —— 对齐要写文件，' +
          '请先退出游戏。关闭游戏后点「重新检查」。</div>';
      }

      // ---- ② 要写什么（只读）----
      var rows = [];
      [["baseline", "补齐官方文件", "官方基线里磁盘缺失或内容不对的"],
       ["delta", "写入改版改动", "改版新增或改过的文件（含关闭的插件）"],
       ["disabled", "校正插件启停", "该关的插件必须是禁用态；已关的不会重复动"]
      ].forEach(function (pair) {
        var seg = (plan.segments || {})[pair[0]] || [];
        if (!seg.length) return;
        rows.push(self.alSegHtml(pair[0], pair[1], pair[2], seg));
      });
      if (nCfgWrite) {
        var cf = (cfg.ifMissing || []).filter(function (x) { return x.op === "write"; });
        rows.push(self.alSegHtml("cfg", "补缺失的配置文件",
                                 "这些是你还没有的配置，写入包里的默认值",
                                 cf.map(function (x) {
                                   return {path: x.path, reason: x.reason};
                                 })));
      }
      if (nCfgSet) {
        var ce = (cfg.ensure || []).filter(function (x) { return x.op === "set"; });
        rows.push(self.alSegHtml("ensure", "校准设置项",
                                 "只改这一行，你的其它参数和注释都不动",
                                 ce.map(function (x) {
                                   return {path: x.path,
                                           reason: "「" + (x.table || "") + "」的 " +
                                                   (x.key || "") + "：" +
                                                   (x.current == null ? "（没有）" : x.current) +
                                                   " → " + x.value};
                                 })));
      }
      if (rows.length) {
        html += '<div class="pd-al-seg' + (self._alOpen.write ? " open" : "") +
          '" data-seg="write"><div class="hd" onclick="PD.alToggle(this)">' +
          '<span class="caret">' + self.icon("caret") + '</span>' +
          '<span class="nm">要写什么<small>下面这些是必须做的，做完整体校验</small></span>' +
          '<span class="num">' + needWrite + ' 项</span></div>' +
          '<div class="bd">' + rows.join("") + '</div></div>';
      }

      // ---- ③ 可选清理 ----
      var cands = plan.deleteCandidates || [];
      if (cands.length) {
        html += self.alCandHtml(plan, cands);
      }

      // ---- ④ 你的改动（被保留的配置）----
      var kept = cfg.preservedEdits || [];
      if (kept.length) {
        html += self.alSegHtml("kept", "你的改动（已保留）",
                               "这些配置你改过，对齐时 <b>一个字节都不会动</b>",
                               kept.map(function (p) {
                                 return {path: p, reason: "存在即保留"};
                               }), false);
      }

      // ---- ⑤ 提醒 ----
      // ★ 2026-12-12（玩家截图反馈）：后端警告分两类来源 ——
      //   `audience: "player"` 是这台机器上真需要注意的（扫描失败、两份都在…）；
      //   `audience: "author"` 是**发布方诊断**（清单写法、尺寸模式口径），
      //   跟玩家的现状无关，直接摊出来只会让人对着 FileNotFoundError 发愣。
      //   玩家模式只显示 player 级；没标 audience 的按 author 处理（保守：
      //   宁可少显示一条技术提示，也不要吓到玩家）。
      var warns = (plan.warnings || []).filter(function (w) {
        return (w.audience || "author") === "player";
      });
      if (warns.length) {
        html += '<div class="pd-al-seg' + (self._alOpen.warn ? " open" : "") +
          '" data-seg="warn"><div class="hd" onclick="PD.alToggle(this)">' +
          '<span class="caret">' + self.icon("caret") + '</span>' +
          '<span class="nm">提醒<small>不影响对齐，但值得看一眼</small></span>' +
          '<span class="num">' + warns.length + ' 条</span></div>' +
          '<div class="bd"><div class="pd-al-rows">' +
          warns.map(function (w) {
            return '<div class="pd-al-row"><span class="p">' +
              esc(w.path || "") + '</span><span class="why" title="' +
              esc(w.message || "") + '">' + esc(w.message || "") + '</span></div>';
          }).join("") + '</div></div></div>';
      }

      // ---- ⑥ 上次对齐记录 ----
      html += '<div class="pd-al-seg' + (self._alOpen.hist ? " open" : "") +
        '" data-seg="hist"><div class="hd" onclick="PD.alToggle(this);PD.alLoadHist(this)">' +
        '<span class="caret">' + self.icon("caret") + '</span>' +
        '<span class="nm">上次对齐记录<small>点开看每次改了什么、原件在哪</small></span>' +
        '<span class="num" id="pd-al-hist-num"></span></div>' +
        '<div class="bd"><div id="pd-al-hist"><div class="pd-al-more">' +
        '点开这一段时读取…</div></div></div></div>';

      html += '<div class="pd-hint-line" style="margin-top:12px">' +
        '被覆盖或移走的文件都放在数据目录的 <span class="mono">state/quarantine/</span> 下，' +
        '按原来的路径摆好 —— 需要找回时直接去那里拿。</div>';
      return html;
    },

    /** 一段（可折叠）的 HTML。`rows` 是 `[{path, reason}]`。 */
    alSegHtml: function (key, title, hint, rows, showMore) {
      var open = this._alOpen[key] ? " open" : "";
      var LIMIT = 200;
      var shown = rows.slice(0, LIMIT);
      var body = shown.map(function (r) {
        return '<div class="pd-al-row"><span class="p">' + esc(r.path) + '</span>' +
          '<span class="why" title="' + esc(r.reason || "") + '">' +
          esc(r.reason || "") + '</span></div>';
      }).join("");
      if (rows.length > LIMIT) {
        body += '<div class="pd-al-more">还有 ' + (rows.length - LIMIT) +
          ' 项没列出来（这里的明细只给人看个大概，执行按完整计划走）</div>';
      }
      return '<div class="pd-al-seg' + open + '" data-seg="' + key + '">' +
        '<div class="hd" onclick="PD.alToggle(this)">' +
        '<span class="caret">' + this.icon("caret") + '</span>' +
        '<span class="nm">' + esc(title) + '<small>' + hint + '</small></span>' +
        '<span class="num">' + rows.length + ' 项</span></div>' +
        '<div class="bd"><div class="pd-al-rows">' + body + '</div></div></div>';
    },

    /** 可选清理：按组折叠 + 逐项勾选（D4：只有「发布方声明删除」默认勾）。 */
    alCandHtml: function (plan, cands) {
      var self = this;
      var groups = plan.deleteGroups || [];
      // ★「全部留着，别再问了」（2026-12-12 体检补）：后端 `/api/remote/ignore`
      //   的 keep / forget / clear 三个动作早就实现了，但界面一个入口都没有 ——
      //   于是「保留记忆」这个功能对玩家等于不存在：候选每次都冒出来。
      //   这一句只在**有候选时**出现，没候选时不占地方。
      var keepAll = cands.length
        ? '<button class="btn sm" onclick="PD.alKeepAll(event)" ' +
          'title="把这些候选记为「我要留着」，下次对齐不再列出来（可在下面清除）">' +
          '这些都留着</button>'
        : "";
      // 已经记过保留的：给出「清除」，否则玩家永远没法让它们回来。
      // 数字来自后端 counts.ignoredByMemory（被保留记忆挡掉的候选条数）。
      var nIgn = (plan.counts || {}).ignoredByMemory || 0;
      var unKeep = nIgn
        ? '<button class="btn sm" onclick="PD.alForgetAll(event)" ' +
          'title="清除保留记忆：之前记下「留着」的 ' + nIgn + ' 项会重新出现在候选里">' +
          '已保留 ' + nIgn + ' 项 · 清除</button>'
        : "";
      var head = '<div class="hd" onclick="PD.alToggle(this)">' +
        '<span class="caret">' + self.icon("caret") + '</span>' +
        '<span class="nm">可选清理<small>不勾就不动；勾了也只是移走（能找回）</small></span>' +
        keepAll + unKeep +
        '<span class="num" id="pd-al-selnum"></span></div>';
      var body = groups.filter(function (g) { return g.count > 0; }).map(function (g) {
        var items = cands.filter(function (c) { return c.group === g.key; });
        var on = items.filter(function (c) { return self._alSel[self._k(c.path)]; }).length;
        var rows = items.slice(0, 200).map(function (c) {
          var k = self._k(c.path);
          var checked = !!self._alSel[k];
          // 大小列：目录类候选是「121 个文件 / 75.7 MB」——文件数只在这一列出现。
          // 之前把它塞进说明列，说明列就被占了，玩家反而看不到「这是什么」。
          var sz = (c.files > 1 ? (c.files + " 个文件 / ") : "") +
            (c.bytes ? self._alBytes(c.bytes) : "");
          var purging = !!(self._alPurge && self._alPurge[k]);
          return '<div class="pd-al-row sel' + (checked ? " on" : "") +
            (purging ? " purging" : "") + '"' +
            ' data-k="' + esc(k) + '" data-path="' + esc(c.path) + '"' +
            ' onclick="PD.alSel(this)">' +
            '<span class="box">✓</span>' +
            '<span class="p">' + esc(c.path) + '</span>' +
            // 不再重复分组名：这一行本来就长在「备份 / 副本 / 日志」那一段里
            '<span class="why" title="' + esc(c.reason || "") + '">' +
            esc(c.reason || "") + '</span>' +
            // T8 第三选：勾上这一项之后才可以标「彻底删」（默认只是移走）。
            // 用 label + stopPropagation，避免点它触发整行的勾选切换。
            '<label class="purge" title="勾上 = 连隔离区里的那份也删掉，事后无法找回' +
            (checked ? '' : '（先勾选这一项）') + '">' +
            '<input type="checkbox"' + (purging ? " checked" : "") +
            (checked ? "" : " disabled") +
            ' onclick="PD.alPurge(event, this)">彻底删</label>' +
            '<span class="sz">' + esc(sz) + '</span>' +
            '</div>';
        }).join("");
        return '<div style="border-top:1px solid var(--line)">' +
          '<div class="pd-al-row" style="background:var(--bg2);font-weight:700">' +
          '<span class="p" style="font-family:var(--font)">' + esc(g.label) + '</span>' +
          '<span class="why" style="max-width:56%;white-space:normal">' +
          esc(g.hint || "") + '</span>' +
          '<span class="sz">' + g.count + ' 项 / ' + esc(self._alBytes(g.bytes)) + '</span>' +
          '</div>' + rows +
          (items.length > 200 ? '<div class="pd-al-more">只列出前 200 项；执行会按勾选处理全部</div>' : '') +
          '</div>';
      }).join("");
      return '<div class="pd-al-seg' + (this._alOpen.cand ? " open" : "") +
        '" data-seg="cand">' + head + '<div class="bd">' + body + '</div></div>';
    },

    /** 勾选的键：后端按 `norm_key`（casefold + NFC）比较，这里只做「原样当键」。 */
    _k: function (p) {
      return String(p == null ? "" : p);
    },

    alToggle: function (hd) {
      var seg = hd.parentNode;
      var key = seg.dataset.seg;
      seg.classList.toggle("open");
      if (key) this._alOpen[key] = seg.classList.contains("open");
    },

    alSel: function (row) {
      var k = row.dataset.k;
      if (this._alSel[k]) delete this._alSel[k];
      else this._alSel[k] = true;
      row.classList.toggle("on", !!this._alSel[k]);
      // 取消勾选 → 同时撤掉它的「彻底删」标记（不能留一个勾不上的 purge）
      if (!this._alSel[k] && this._alPurge) delete this._alPurge[k];
      var pr = row.querySelector(".purge");
      if (pr) pr.classList.toggle("on", !!(this._alPurge && this._alPurge[k]));
      this.alSelNum();
    },

    /** 切换某一项的「彻底删」（T8 第三选）。只有已勾选的项才能标。 */
    alPurge: function (ev, box) {
      ev.stopPropagation();
      var row = box.closest(".pd-al-row");
      if (!row) return;
      var k = row.dataset.k;
      if (!this._alSel[k]) {          // 没勾选就不能标彻底删
        box.checked = false;
        this.toast("先勾选这一项，再选「彻底删」", "warn");
        return;
      }
      if (!this._alPurge) this._alPurge = {};
      if (box.checked) this._alPurge[k] = true;
      else delete this._alPurge[k];
      row.classList.toggle("purging", !!this._alPurge[k]);
      this.alSelNum();
    },

    alSelNum: function () {
      var el = document.getElementById("pd-al-selnum");
      if (!el) return;
      var plan = this._alPlan || {};
      var n = Object.keys(this._alSel || {}).length;
      var np = Object.keys(this._alPurge || {}).length;
      var bytes = 0;
      (plan.deleteCandidates || []).forEach(function (c) {
        if (this._alSel && this._alSel[c.path]) bytes += (c.bytes || 0);
      }, this);
      el.textContent = n
        ? ("已勾 " + n + " 项 / " + this._alBytes(bytes) +
           (np ? ("（其中 " + np + " 项彻底删）") : ""))
        : "都不勾";
      // clean 状态下的「清理所选」按钮：只在实际勾了东西时出现
      var go = document.getElementById("pd-al-clean");
      if (go) {
        go.hidden = !n;
        go.textContent = n ? ("清理所选（" + n + " 项）") : "清理所选";
        go.disabled = !!(this.env && (this.env.loader_running || this.env.game_running));
      }
    },

    alLoadHist: function () {
      var self = this;
      var box = document.getElementById("pd-al-hist");
      if (!box || box.dataset.loaded) return;
      box.dataset.loaded = "1";
      Api.get("/api/remote/reports?limit=10").then(function (r) {
        var items = (r && r.items) || [];
        var num = document.getElementById("pd-al-hist-num");
        if (num) num.textContent = items.length ? (items.length + " 次") : "";
        if (!items.length) {
          box.innerHTML = '<div class="pd-al-more">还没有对齐记录 —— ' +
            '这一页执行过一次之后这里会有。</div>';
          return;
        }
        box.innerHTML = '<div class="pd-al-hist">' + items.map(function (it) {
          var cls = it.result === "ok" ? "" :
            (it.result === "partial" ? " part" : " bad");
          var label = it.result === "ok" ? "成功" :
            (it.result === "partial" ? "已取消" : "已回滚");
          var c = it.counts || {};
          return '<div class="it" data-txid="' + esc(it.txid) + '"' +
            ' onclick="PD.alOpenReport(this.dataset.txid)">' +
            '<span class="res' + cls + '">' + label + '</span>' +
            '<span class="when">' + esc(it.at || "") + '</span>' +
            '<span class="what">写 ' + (c.write || 0) + ' · 删 ' + (c.delete || 0) +
            ' · 配置 ' + (c.config || 0) +
            (it.elapsedSec != null ? (" · " + it.elapsedSec + " 秒") : "") + '</span>' +
            '</div>';
        }).join("") + '</div>';
      }).catch(function (e) {
        box.innerHTML = '<div class="pd-al-more">读不到记录：' + esc(errText(e)) + '</div>';
      });
    },

    alOpenReport: function (txid) {
      var self = this;
      Api.get("/api/remote/report/" + encodeURIComponent(txid)).then(function (r) {
        var rep = (r && r.report) || {};
        var acts = rep.actions || [];
        var q = rep.quarantine || "";
        var lines = [];
        acts.slice(0, 60).forEach(function (a) {
          var op = {write: "写入", rename: "改名", quarantine: "隔离",
                    delete: "移走", config: "改设置"}[a.op] || a.op;
          var extra = a.op === "config"
            ? ("：" + a.key + " " + (a.before == null ? "（无）" : a.before) +
               " → " + a.after)
            : "";
          lines.push(op + "  " + a.path + extra);
        });
        if (acts.length > 60) lines.push("……另有 " + (acts.length - 60) + " 条");
        var txt = "对齐记录 " + txid + "\n" +
          "结果：" + (rep.result || "") + "    耗时：" + (rep.elapsedSec || 0) + " 秒\n" +
          (rep.error ? ("原因：" + rep.error + "\n") : "") +
          "原件（被覆盖/移走的）在：\n" + q + "\n\n" + lines.join("\n");
        // 用新窗口展示纯文本：报告是给人逐条核对的，弹 toast 看不完
        var w = window.open("", "_blank");
        if (w) {
          w.document.title = "对齐记录 " + txid;
          var pre = w.document.createElement("pre");
          pre.style.cssText = "white-space:pre-wrap;font:12.5px/1.65 Consolas,monospace;padding:18px";
          pre.textContent = txt;
          w.document.body.appendChild(pre);
        } else {
          self.toast("浏览器拦了新窗口；记录文件在 state/reports/" + txid + ".json", "warn", 8000);
        }
      }).catch(function (e) {
        self.toast("读不到这份记录：" + errText(e), "err");
      });
    },

    /** 执行：后端跑事务，这里轮询进度。失败把中文原因原样显示。 */
    alExecute: async function (restore, cleanOnly) {
      var self = this;
      var plan = this._alPlan;
      if (!plan) return;
      restore = !!restore;
      cleanOnly = !!cleanOnly;
      // T14 强制恢复必须基于 restore 口径的计划（isRestore=true）——
      // 拿普通对齐计划去执行恢复，运行时产物/玩家配置都轮不到重置。
      if (restore && !plan.isRestore) {
        this.toast("恢复计划还没生成，先点「强制恢复…」重新检查", "warn");
        return;
      }
      var sel = Object.keys(this._alSel || {});
      if (!cleanOnly) {
        // 默认勾选的那一组也要带上（`defaultSelected` 由后端给，前端不硬编码组名）
        (plan.deleteCandidates || []).forEach(function (c) {
          if (c.defaultSelected && sel.indexOf(c.path) < 0) sel.push(c.path);
        });
      }
      var c = plan.counts || {};
      var msg;
      if (restore) {
        msg = "【强制恢复】将把 " + (c.write || 0) + " 个文件重写为发布时的版本";
        if (c.runtimeReset) msg += "（含 " + c.runtimeReset + " 个运行时缓存元数据）";
        if (c.configsReset) msg += "，并校准 " + c.configsReset + " 个设置项";
        msg += "。\n\n⚠ 你或插件改过的文件都会被替换 —— 包括你自己改过的配置。" +
          "\n被替换的原件会留在数据目录的 state/quarantine/ 下，可以找回。" +
          "\n对齐过程中请不要关闭本程序。";
      } else if (cleanOnly) {
        // 只清候选：不写任何游戏文件，也不需要安装包
        msg = "将移走 " + sel.length + " 项你勾选的多余文件（不改游戏内容）";
        msg += "。\n\n默认只移到隔离区，可以找回；"
          + "标了「彻度删」的才会真正删掉。";
      } else {
        msg = "将对齐 " + ((c.write || 0) + (c.disabled || 0)) + " 项";
        if (sel.length) msg += "，并移走 " + sel.length + " 项多余文件";
        msg += "。\n\n被覆盖或移走的文件都会留在数据目录的 state/quarantine/ 下，可以找回。";
        // T8 第三选：把「彻底删」单独说清 —— 它和默认的「移走」后果不同，
        // 混在一句话里玩家会以为全都能找回。
        var purgeSel = (this._alPlan.deleteCandidates || [])
          .filter(function (x) { return this._alPurge && this._alPurge[this._k(x.path)]; },
                  this);
        // cleanOnly 也要把「彻度删」的后果说清
        if (cleanOnly && purgeSel.length) {
          msg += "\n\n⚠ 其中 " + purgeSel.length + " 项标了「彻度删」："
            + "连隔离区里的那份也会删掉，事后无法找回。";
        }
        if (purgeSel.length) {
          var pbytes = purgeSel.reduce(function (s, x) { return s + (x.bytes || 0); }, 0);
          // ⚠ 这是 window.confirm 的纯文本，不是 HTML —— 不能写 markdown 星号
          //   （会原样显示成「**事后无法找回**」）。要强调就靠「⚠」与措辞。
          //   tests/test_js_static.py 的守卫会抓这类问题（本次就是它抓到的）。
          msg += "\n\n⚠ 其中 " + purgeSel.length + " 项（" +
            this._alBytes(pbytes) + "）标了「彻底删」：" +
            "\n连隔离区里的那份也会删掉，事后无法找回。";
        }
        msg += "\n对齐过程中请不要关闭本程序。\n\n继续？";
      }
      if (restore) {
        // T14 二级确认第一层：说清后果。第二层在下面输入「恢复」。
        if (!window.confirm(msg + "\n\n确定要继续吗？")) return;
        var ans = window.prompt(
          "这是【强制恢复】——会把游戏目录里的受管文件全部重置为发布时的版本。\n\n" +
          "· 你改过的配置会回到默认值\n" +
          "· 插件下载的缓存元数据（.meta）会回清单值\n" +
          "· 被替换的原件留在隔离区，可以找回\n\n" +
          "如果确定，请输入「恢复」两个字：");
        if (ans === null) return;
        if (ans.replace(/\s/g, "") !== "恢复") {
          this.toast("没有输入「恢复」，已取消", "warn");
          return;
        }
      } else if (!window.confirm(msg)) {
        return;
      }

      var token = "al-" + Date.now().toString(36) + "-" +
        Math.random().toString(36).slice(2, 8);
      this._alToken = token;
      var host = document.getElementById("pd-align-body");
      var prog = document.createElement("div");
      prog.className = "pd-al-prog";
      prog.id = "pd-al-prog";
      // ★ 取消按钮（2026-12-12 体检补）：后端 `/api/remote/execute/cancel`
      //   早就写好了，但界面一直没接 —— 8,079 个文件要写几分钟，中途想停
      //   却只能等它跑完（弹窗里那句「请不要关闭本程序」正是这个困境的证据）。
      //   取消是**置标志位**，执行器在下一个检查点停下；已完成的动作不撤销，
      //   报告记 partial，下次对齐幂等补齐 —— 所以按钮文案是「停下」不是「撤销」。
      prog.innerHTML = '<div class="ln"><span id="pd-al-phase">准备中…</span>' +
        '<span class="now" id="pd-al-now"></span>' +
        '<button class="btn sm" id="pd-al-cancel" onclick="PD.alCancel()">停下</button>' +
        '</div>' +
        '<div class="bar"><i id="pd-al-bar"></i></div>';
      if (host) host.insertBefore(prog, host.firstChild.nextSibling);

      this.alPoll(token);
      try {
        var r = await Api.post("/api/remote/execute", {
          planSha256: (plan.manifest || {}).sha256 || "",
          delete: sel, token: token, restore: restore,
          purge: Object.keys(this._alPurge || {}),
        });
        this.alStopPoll();
        this._alSel = {};
        this._alPurge = {};
        var cc = r.counts || {};
        if (restore) {
          this.toast("恢复完成：重写 " + (cc.write || 0) + " 个文件（含运行时缓存 " +
                     (plan.counts.runtimeReset || 0) + "、配置 " +
                     (plan.counts.configsReset || 0) + "）", "ok", 8000);
        } else {
          this.toast("对齐完成：写 " + (cc.write || 0) + " · 删 " + (cc.delete || 0) +
                     " · 配置 " + (cc.config || 0), "ok", 6000);
        }
        await this.loadAlign(true);
        this.alLoadHistForce();
      } catch (e) {
        this.alStopPoll();
        var d = errText(e);
        var p = document.getElementById("pd-al-prog");
        if (p) {
          p.classList.add("err");
          var ph = document.getElementById("pd-al-phase");
          if (ph) ph.textContent = "没做成：" + d;
        }
        this.toast("对齐失败：" + d, "err", 9000);
        // 失败必须刷新：后端已经回滚，界面上原来那份计划可能与现状不符
        await this.loadAlign(true);
      }
    },

    alPoll: function (token) {
      var self = this;
      var tick = async function () {
        var d = null;
        try {
          d = (await Api.get("/api/remote/execute/progress?token=" +
                             encodeURIComponent(token))).task;
        } catch (e) { d = null; }
        if (d) {
          var ph = document.getElementById("pd-al-phase");
          var nm = {preflight: "检查环境…", extract: "解出安装包…",
                    write: "写入游戏目录…", working: "处理中…", done: "完成"}[d.phase] || d.phase;
          if (ph) ph.textContent = ph2(d, nm);
          var now = document.getElementById("pd-al-now");
          if (now) now.textContent = d.path ? d.path : (d.txid ? ("事务 " + d.txid) : "");
          var bar = document.getElementById("pd-al-bar");
          if (bar && d.total) {
            var pct = Math.max(2, Math.min(100, Math.round(d.done * 100 / d.total)));
            bar.style.width = pct + "%";
          }
          if (d.ok === false && d.error && ph) {
            var box = document.getElementById("pd-al-prog");
            if (box) box.classList.add("err");
          }
        }
        function ph2(x, name) {
          if (x.total) return name + "  " + x.done + "/" + x.total;
          return name;
        }
      };
      tick();
      this.alStopPoll();
      this._alPollTimer = setInterval(tick, 500);
    },

    /**
     * 请求停下正在进行的对齐。
     *
     * 后端只是**置一个标志位**，执行器在下一个检查点（动作之间 / 解包成员之间）
     * 才真正停，所以按钮点完要立刻置灰，避免玩家连点。
     *
     * 语义要说清楚：停下**不回滚**已完成的动作，报告记 `partial`，
     * 下次对齐会把剩下的补齐（三段式幂等）。所以按钮叫「停下」不叫「撤销」——
     * 玩家想回到对齐前，用「导入 / 导出配置」页那份配置包。
     */
    alCancel: async function () {
      var token = this._alToken;
      if (!token) return;
      var btn = document.getElementById("pd-al-cancel");
      if (btn) { btn.disabled = true; btn.textContent = "正在停…"; }
      var ph = document.getElementById("pd-al-phase");
      if (ph) ph.textContent = "正在停下（等当前这一步做完）…";
      try {
        var r = await Api.post("/api/remote/execute/cancel", { token: token });
        if (!r || !r.cancelled) {
          // 任务已经结束或还没开始 —— 不是错误，如实说
          this.toast(r && r.message ? r.message : "任务已经结束了", "ok", 5000);
          if (btn) btn.textContent = "已结束";
        } else {
          this.toast("已请求停下：当前这一步做完就停。已完成的不会回滚，" +
                     "下次对齐会补齐剩下的", "ok", 8000);
        }
      } catch (e) {
        this.toast("停下失败：" + errText(e), "err", 6000);
        if (btn) { btn.disabled = false; btn.textContent = "停下"; }
      }
    },

    alStopPoll: function () {
      if (this._alPollTimer) {
        clearInterval(this._alPollTimer);
        this._alPollTimer = 0;
      }
    },

    /**
     * 把当前所有清理候选记为「保留」—— 下次对齐不再列出来。
     *
     * 为什么需要这个：日志目录这类候选是**每次都生成**的（每跑一次游戏就变），
     * 玩家已经知道那是垃圾、或者明确想留着，却每次都被问一遍。
     * 记完之后它们从候选里消失，界面干净；想恢复去设置页清空。
     *
     * 绑定的是当前清单指纹 —— 换清单（发新版）后旧记录自动失效，
     * 避免「上版决定的保留」悄悄影响新版判断。
     */
    alKeepAll: async function (ev) {
      if (ev) ev.stopPropagation();          // 别把点击当成折叠/展开
      var plan = this._alPlan || null;
      var cands = (plan && plan.deleteCandidates) || [];
      if (!cands.length) {
        // 兜底：`_alPlan` 没拿到就从 DOM 里捞（每行都有 data-path）
        var seen = {};
        document.querySelectorAll("#pd-align-body .pd-al-row[data-path]")
          .forEach(function (el) {
            var p = el.getAttribute("data-path");
            if (p && !seen[p]) { seen[p] = 1; cands.push({ path: p }); }
          });
      }
      if (!cands.length) {
        this.toast("现在没有可选清理项", "ok", 4000);
        return;
      }
      var paths = cands.map(function (c) { return c.path; });
      var msg = "把下面 " + paths.length + " 项记为「我要留着」？\n\n" +
        "记完之后它们不再出现在可选清理里。\n" +
        "以后想恢复：设置 → 清除保留记忆。";
      if (!window.confirm(msg)) return;
      try {
        var r = await Api.post("/api/remote/ignore",
                               { action: "keep", paths: paths });
        this.toast("已记下 " + ((r && r.count) || paths.length) +
                   " 项，下次对齐不再列出", "ok", 6000);
        this._alSel = {};
        this._alPurge = {};
        await this.loadAlign(true);
      } catch (e) {
        this.toast("记下失败：" + errText(e), "err", 6000);
      }
    },

    /**
     * 清除保留记忆 —— 之前记过「留着」的候选重新出现。
     *
     * 没这个入口的话，玩家一次「这些都留着」就永久静音了那批候选；
     * 换清单（发新版）时虽然会自动失效，但同一个版本里想反悔就没办法。
     */
    alForgetAll: async function (ev) {
      if (ev) ev.stopPropagation();
      if (!window.confirm("清除保留记忆？\n\n之前记下「留着」的项会重新出现在可选清理里。")) return;
      try {
        var r = await Api.post("/api/remote/ignore", { action: "clear" });
        this.toast("已清除 " + ((r && r.removed) || 0) + " 项保留记忆", "ok", 6000);
        await this.loadAlign(true);
      } catch (e) {
        this.toast("清除失败：" + errText(e), "err", 6000);
      }
    },

    alLoadHistForce: function () {
      var box = document.getElementById("pd-al-hist");
      if (box) { box.dataset.loaded = ""; }
      if (this._alOpen.hist) this.alLoadHist();
    },

    // ==================== 导航 / 皮肤 / 初始化 ====================
    /** 切到某一页（供侧栏按钮调用，导航项高亮按页面归属决定）。 */
    goPage: function (page) {
      if (this.flushPendingSaves) this.flushPendingSaves();   // ★ 切页前强制落盘
      // 切页 = 从头看。先滚回顶部，再让 loadX 的 keepScroll 抓到 0 ——
      // 否则从「滚到一半的配置页」跳到插件页，会带着上一页的偏移，看着像丢内容。
      var _box = document.querySelector(".pd-content");
      if (_box) _box.scrollTop = 0;
      // 长表格（卡片内的独立滚动区）也归零：只清内容区的话，切回来时
      // loadConfig 会把这张表上次的滚动位置又还原回去，两处规则不一致
      document.querySelectorAll("#pd-cfg-view .pd-tablescroll")
        .forEach(function (el) { el.scrollTop = 0; });
      document.querySelectorAll(".pd-page").forEach(function (p) { p.classList.remove("on"); });
      var el = document.getElementById("pd-" + page);
      if (el) el.classList.add("on");
      // sync 没有对应导航项 → 清掉所有高亮
      document.querySelectorAll(".pd-nav").forEach(function (n) { n.classList.remove("on"); });
      var nav = document.querySelector('.pd-nav[data-page="' + page + '"]');
      if (nav) nav.classList.add("on");
      this.syncFolderBtn();
      if (page === "home") this.loadHome();
      if (page === "filters") this.loadFilters();
      if (page === "mods") this.loadMods();
      if (page === "align") this.loadAlign();
      if (page === "plugins") this.loadPlugins();
      if (page === "config") this.loadConfig();
      if (page === "stash") this.loadStash();
      if (page === "fav") this.loadFav();
      if (page === "sync") this.loadSync();
    },
    bindNav: function () {
      var self = this;
      document.querySelectorAll(".pd-nav").forEach(function (nav) {
        nav.addEventListener("click", function () {
          self.goPage(nav.dataset.page);
        });
      });
    },
    /** ``silent``：启动默认值**不写后端**。
     *
     * ★ 2026-11-22（"配色永远恢复成暗色"的真凶）：init 先用 localStorage
     *   默认值 applySkin("focus")，旧版会把它 POST 回后端 —— **每次启动
     *   都把用户存好的皮肤覆盖成默认**，随后的 GET 读到的自然就是 focus。
     *   启动默认只改界面，不落盘；只有玩家**真的点了色点**才写后端。
     */
    applySkin: function (s, silent) {
      this._skin = s;
      document.documentElement.setAttribute("data-skin", s);
      document.querySelectorAll(".pd-skin-dot").forEach(function (d) {
        d.classList.toggle("on", d.dataset.skin === s);
      });
      try { localStorage.setItem("pd_skin", s); } catch (e) {}
      if (silent) return;
      // ★ 2026-11-21：exe 内嵌浏览器的 localStorage 不保证持久（profile 可能
      //   是临时的），所以同步存一份到 settings.json；启动时以**后端**为准。
      //   失败静默 —— localStorage 至少在本次会话内有效。
      try {
        Api.post("/api/settings", {settings: {pd_skin: s}}).catch(function () {});
      } catch (e2) {}
    },
    bindSkins: function () {
      var self = this;
      document.querySelectorAll(".pd-skin-dot").forEach(function (d) {
        d.addEventListener("click", function () { self.applySkin(d.dataset.skin); });
      });
    },
    /** 切到开发者页：只改**本次运行**的界面（后端 session mode），
     *  不动「启动时默认进入」那个设置 —— 见 2026-11-04 的模式拆分。 */
    switchToDev: async function (path) {
      try { await Api.post("/api/mode", {mode: "dev"}); } catch (e) {}
      // 带一个文件过去：开发者页启动时按 #open=<路径> 直接打开这个文件
      window.location.href = "/index.html" +
        (path ? ("#open=" + encodeURIComponent(path)) : "");
    },
    /** 只读的对象/对象数组：切到开发者模式并打开该文件（唯一真实的原文入口）。 */
    openInEditor: function (btn) {
      var p = btn && btn.dataset ? btn.dataset.path : "";
      if (!p) return;
      if (!window.confirm("这条设置是一组结构化的值（不是一个输入框能改的）。\n\n" +
                          "要改它，得在开发者模式的文件编辑器里改原文：\n" + p +
                          "\n\n现在切过去并打开？")) return;
      this.switchToDev(p);
    },
    init: function () {
      var self = this;
      var saved = "focus";
      try { saved = localStorage.getItem("pd_skin") || "focus"; } catch (e) {}
      this.applySkin(saved, true);      // ★ silent：启动默认不写后端
      // ★ 后端保存的皮肤优先（localStorage 在 exe 里不可靠，见 applySkin）
      Api.get("/api/settings").then(function (s) {
        if (s && s.pd_skin && s.pd_skin !== self._skin) self.applySkin(s.pd_skin);
      }).catch(function () {});
      this.bindNav();
      this.bindSkins();
      this.bindModDrop();      // 改进项 3：拖入文件夹 = 复制进 Mods 并登记
      this.bindPackDrop();     // 2026-11-01：把配置包 zip 拖进窗口 = 自动识别导入
      document.getElementById("btn-launch").addEventListener("click", function () { self.launch(); });
      document.getElementById("btn-close-game").addEventListener("click", function () { self.closeGame(); });
      document.getElementById("btn-refresh").addEventListener("click", function () {
        self._tabs.clear();
        var cur = document.querySelector(".pd-nav.on");
        var page = cur ? cur.dataset.page : "home";
        if (page === "home") self.loadHome();
        if (page === "mods") self.loadMods();
        if (page === "plugins") self.loadPlugins();
        if (page === "config") self.loadConfig();
        self.toast("已刷新", "ok");
      });
      document.getElementById("btn-dev-mode").addEventListener("click", function () {
        self.switchToDev();
      });
      document.getElementById("btn-open-folder").addEventListener("click", function () {
        self.openFolder();
      });
      var pbtn = document.getElementById("btn-pack");
      if (pbtn) pbtn.addEventListener("click", function () { self.goPage("sync"); });
      var qadd = document.getElementById("btn-quick-add");
      if (qadd) qadd.addEventListener("click", function () { self.addQuick(); });
      this.loadQuick();
      document.getElementById("pd-mod-pick").addEventListener("change", function () {
        self.changeDefaultMod(this.value);
      });
      document.getElementById("pd-plugin-search").addEventListener("input", function () {
        self.renderPlugins();
      });
      this.loadHome();
      this.loadFolders();
      this.poll();
      // ★ 2026-12-13：客户端版本自检。延迟 2.5 秒、不 await ——
      //   启动首屏的响应速度比「早点知道有新版」重要得多；离线时它
      //   只是静默失败，不会在界面上留下任何错误痕迹。
      var _self = this;
      setTimeout(function () { _self.checkClientUpdate(false); }, 2500);
      // 整合包版本也查一次（同一批网络请求，延迟错开 1 秒，不抢首屏）
      setTimeout(function () { _self.checkPackLatest(); }, 3500);
      // 支持 #mods / #plugins / #config / #filters / #sync 直达（书签 & 无头 DOM 验证用）
      var hp = (location.hash || "").replace("#", "");
      if (hp && hp !== "home" &&
          ["mods", "plugins", "config", "filters", "align", "sync"].indexOf(hp) >= 0) {
        var btn = document.querySelector('.pd-nav[data-page="' + hp + '"]');
        if (btn) btn.click();
      }
      // 「把 zip 拖到 exe 上」那种启动：结果在这里报给玩家（取一次就清）
      this.checkPackFlash();
      // ★ 整合包页的按钮是**动态渲染**的（每次重新出计划都整页重建），
      //   所以不能 bind 在节点上 —— 用委托，绑在 document 上一次性生效。
      //   放在 init 里而不是 loadAlign 里：切页会重建 DOM，重复绑定会变成
      //   「点一次执行两次」（本项目踩过同类坑）。
      document.addEventListener("click", function (ev) {
        var t = ev.target;
        if (!t || !t.closest) return;
        if (t.closest("#pd-al-go")) { ev.preventDefault(); self.alExecute(); return; }
        // ★ 2026-12-13：clean 状态下的「清理所选」（只处理候选，不写文件）
        if (t.closest("#pd-al-clean")) {
          ev.preventDefault(); self.alExecute(false, true); return;
        }
        // T14 强制恢复：先按 restore 口径重新出计划（现算不走缓存，约 6 秒），
        // 再走两级确认。失败时给 toast，不留假状态。
        if (t.closest("#pd-al-restore")) {
          ev.preventDefault();
          var b = t.closest("#pd-al-restore");
          b.disabled = true;
          b.textContent = "正在核对全部文件…";
          self.loadAlign(true, "restore").then(function () {
            var pl = self._alPlan;
            if (!pl || !pl.isRestore) {
              self.toast("恢复计划生成失败，什么都没改", "err");
              return;
            }
            var c = pl.counts || {};
            // 恢复计划算完把界面刷新出来后再真正执行 —— 玩家能看到
            // 「要重置什么」的明细，确认框里的数字与界面一致。
            self.alExecute(true);
          }).catch(function (e) {
            self.toast("恢复计划生成失败：" + errText(e), "err");
            self.loadAlign(true);
          });
          return;
        }
        if (t.closest("#pd-al-recheck")) { ev.preventDefault(); self.loadAlign(true); return; }
      });
      this.alSelNum();
    },
  };

  // ★ 2026-11-01（用户反馈「改一格就跳回顶部」）：这几个入口都会**整页重建**，
  //   重建后新节点的 scrollTop 天然是 0 —— 玩家拨个开关、加删一行，列表就跳回
  //   第一条。统一用 keepScroll 包一层，位置原样放回去。
  //   （页面切换不在此列：goPage 会先把内容区滚回顶部，这里抓到的就是 0。）
  // ★ keepScroll 包一层：这几个入口会整页重建，不包就会「拨一下跳回顶部」。
  //   注意列表里**没有** `loadAlign` —— 那个页面每次进来都要重新出计划，
  //   滚动位置由它自己保留没意义（计划可能整段变了）。
  ["loadHome", "loadMods", "loadPlugins", "loadFav", "loadSync", "loadFilters"].forEach(function (name) {
    var orig = PD[name];
    if (typeof orig !== "function") return;
    PD[name] = function () {
      var self = this, args = arguments;
      return this.keepScroll(function () { return orig.apply(self, args); });
    };
  });

  window.PD = PD;
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () { PD.init(); });
  // ★ 2026-11-22：关闭/切走页面前把防抖队列强制落盘（未保存内容不丢）
  window.addEventListener("beforeunload", function () {
    if (window.PD && PD._pendingSaves && Object.keys(PD._pendingSaves).length) {
      Object.keys(PD._pendingSaves).forEach(function (id) {
        // keepalive：页面卸载后请求仍会送达
        fetch("/api/tab/" + id + "/save", {
          method: "POST", keepalive: true,
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({allow_while_running: false})
        }).catch(function () {});
      });
    }
  });
  document.addEventListener("visibilitychange", function () {
    if (document.hidden && window.PD && PD.flushPendingSaves) PD.flushPendingSaves();
  });
  } else {
    PD.init();
  }
})();

// 色盘：点别处、按 Esc、内容区滚动都收起（否则浮层会和按钮脱节）
// ★ 必须跳过「色块按钮自己」和「色盘浮层内部」：这条监听在冒泡阶段无差别
//   关闭，按钮的 onclick 刚打开色盘，事件冒泡到这里立刻又关掉 ——
//   表现为「点颜色没反应」（2026-11-01 实测踩到）。
document.addEventListener("click", function (e) {
  if (!window.PD) return;
  var t = e.target;
  var inside = t && t.closest &&
    (t.closest(".pd-colorpick") || t.closest(".pd-colorpop") ||
     t.closest(".pd-chip-add") || t.closest(".pd-tagpop"));
  if (inside) return;
  if (PD.closeColor) PD.closeColor();
  if (PD.closeTags) PD.closeTags();
});
document.addEventListener("keydown", function (e) {
  if (e.key !== "Escape" || !window.PD) return;
  if (PD.closeColor) PD.closeColor();
  if (PD.closeTags) PD.closeTags();
});
document.addEventListener("scroll", function (e) {
  if (!window.PD) return;
  // ★ 面板**自己内部**的滚动（滚轮翻列表、拖滚动条）不算「玩家滚走了」。
  //   否则滚动物品类型列表时面板会自己消失 —— 2026-11-01 用户实测报的就是这个。
  var t = e.target;
  if (t && t.closest && t.closest(".pd-tagpop, .pd-colorpop")) return;
  // 打开后 300ms 内的滚动不算「玩家滚走了」，很可能是点击前后的布局抖动
  if (Date.now() - (PD._colorOpenedAt || 0) >= 300 && PD.closeColor && PD._colorPop) {
    PD.closeColor();
  }
  // ★ 2026-11-22：豁免期 300 → 600ms —— newBulkRule 建行渲染 + scrollIntoView
  //   的程序性滚动会持续到 ~500ms，300ms 时面板刚开就被误关（面板秒关）。
  if (Date.now() - (PD._tagOpenedAt || 0) >= 600 && PD.closeTags && PD._tagPop) {
    PD.closeTags();
  }
}, true);
