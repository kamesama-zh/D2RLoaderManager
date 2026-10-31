/* =====================================================================
   D2R 启动器 · 玩家模式逻辑（2026-10-31）
   ---------------------------------------------------------------------
   - 单一命名空间 `PD` 挂 window；IIFE 内不新增**顶层**函数/常量，
     不与开发者模式（app.js / editor.js 等）发生任何符号冲突
     （项目铁律：顶层声明重名会静默覆盖，E2E 才会炸）。
   - 数据全部走既有后端端点，本文件不引入新接口：
     /api/launch           启动环境 + 启动/关闭
     /api/mods             模组清单与默认模组（顶栏显示）
     /api/mods-page        部署型模组：清单/启停/部署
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
    {id: "resetMaps", group: "reset", flag: "-resetofflinemaps", label: "重置离线地图",
     desc: "每次启动都会清掉离线地图进度，破坏性选项", warn: true},
    {id: "respec", group: "reset", flag: "-enablerespec", label: "允许洗点",
     desc: "开启后才能在游戏里重置技能点"},
    {id: "seed", group: "reset", flag: "-seed", label: "固定随机种子",
     hasValue: true, desc: "固定后每次生成的地图、掉落都一样，方便复现刷图"},
  ];
  var PRESET_FLAGS = PRESETS.map(function (p) { return p.flag; });

  var PD = {
    env: null,           // /api/launch
    modsInfo: null,      // /api/mods
    pluginsCache: null,  // /api/plugins
    _tabs: new Map(),    // path -> {id, data}
    _argsRaw: "",        // launch_arguments 原文
    _argsIdx: -1,        // launch_arguments 的行号
    _tomlPath: "",       // d2rloader.toml 绝对路径
    _chain: Promise.resolve(),   // 写值串行化（防连点竞态）
    _pollTimer: 0,
    _skin: "focus",

    // ==================== 工具 ====================
    toast: function (msg, level) {
      var box = document.getElementById("pd-toasts");
      var d = document.createElement("div");
      d.className = "pd-toast " + (level || "");
      d.textContent = msg;
      box.appendChild(d);
      setTimeout(function () { d.remove(); }, 3600);
    },
    busy: function () {
      return !!(this.env && (this.env.loader_running || this.env.game_running));
    },
    guardWrite: function () {
      if (this.busy()) {
        this.toast("游戏正在运行：为避免写坏文件，修改功能暂不可用", "warn");
        return false;
      }
      return true;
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
      return this.env;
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
      if (this.env && !this.env.configured) bLaunch.title = "请先在开发者模式里配置游戏目录";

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
        // default_mod 写在 d2rloader.toml 里：作废首页缓存的 tab，避免旧值
        this._tabs.delete(this.tomlPath());
        this.toast("默认模组已切换为 " + (mod || "（无）"), "ok");
        this.loadEnv();
      } catch (e) {
        this.toast("切换模组失败：" + errText(e), "err");
        this.renderTopbar();
      }
    },
    launch: async function () {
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
     *  bool 传 "true"/"false"，数字传原文本，字符串传裸值）。 */
    writeOption: function (path, idx, value) {
      var self = this;
      if (!this.guardWrite()) return Promise.resolve(false);
      this._chain = this._chain.then(async function () {
        try {
          var t = await self.ensureTab(path);
          var r = await Api.post("/api/tab/" + t.id + "/update",
                                 {idx: idx, value: String(value)});
          if (r && r.data) t.data = r.data;   // 同步页面缓存（否则重渲染显示旧值）
          await Api.post("/api/tab/" + t.id + "/save", {allow_while_running: false});
          return true;
        } catch (e) {
          self.toast("保存失败：" + errText(e), "err");
          throw e;
        }
      }).catch(function () { /* 已 toast，链继续 */ });
      return this._chain;
    },

    // ==================== 启动参数（launch_arguments 双向同步） ====================
    argsTokens: function () {
      return (this._argsRaw || "").split(/\s+/).filter(Boolean);
    },
    presetOn: function (p) {
      var t = this.argsTokens();
      return t.indexOf(p.flag) >= 0;
    },
    seedValue: function () {
      var t = this.argsTokens();
      var i = t.indexOf("-seed");
      return i >= 0 ? (t[i + 1] || "") : "";
    },
    rebuildArgs: function (changes) {
      // 2026-10-31 修正（用户实测反馈）：**不得打乱用户已有参数的顺序**。
      // 规则：
      //   ① 原串顺序原样保留 —— 非预置 token 原位保留，开着的预置 flag 也原位保留；
      //   ② 关掉的预置 flag 原地删除（-seed 连同它的值一起删）；
      //   ③ 新勾选的预置 flag 追加到**末尾**（按 PRESETS 顺序）。
      // 这样「打开窗口化」只会把一个 -w 追加到末尾，不会把 -seed 挪位置。
      var self = this;
      var raw = this.argsTokens();
      var stateOf = function (p) {
        return changes[p.id] !== undefined ? !!changes[p.id] : self.presetOn(p);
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
        if (p.hasValue) {
          var origV = (raw[i + 1] && PRESET_FLAGS.indexOf(raw[i + 1]) < 0) ? raw[i + 1] : null;
          if (origV) i++;                       // 原值无论开关都跳过（下面按需写回）
          if (stateOf(p)) {
            out.push(tk);
            var v = changes["seedValue"] !== undefined ? changes["seedValue"]
                                                        : (origV || self.seedValue());
            if (v) out.push(v);
          }
          continue;
        }
        if (stateOf(p)) out.push(tk);            // 开：原位保留；关：原地删除
      }
      PRESETS.forEach(function (p) {
        if (!stateOf(p)) return;
        if (raw.indexOf(p.flag) >= 0) return;    // 已在原位保留，别重复加
        out.push(p.flag);
        if (p.hasValue) {
          var v = changes["seedValue"] !== undefined ? changes["seedValue"] : self.seedValue();
          if (v) out.push(v);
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
      this._chain = this._chain.then(async function () {
        try {
          var t = await self.ensureTab(self._tomlPath);
          var r = await Api.post("/api/tab/" + t.id + "/update",
                                 {idx: self._argsIdx, value: next});
          if (r && r.data) t.data = r.data;   // 同步页面缓存（否则重渲染显示旧值）
          await Api.post("/api/tab/" + t.id + "/save", {allow_while_running: false});
        } catch (e) {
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
      if (p.hasValue && changes[id] && !this.seedValue()) {
        // 刚勾选固定种子但还没有值：留空让用户填，先不写入
        this.toast("固定随机种子：先在输入框里填一个种子值再离开", "warn");
        var row = document.querySelector('[data-preset="seed"] input.pd-input');
        if (row) row.focus();
        return;
      }
      this.writeArgs(this.rebuildArgs(changes));
      this.loadHome(false);
    },
    applySeed: function (input) {
      var v = (input.value || "").trim();
      if (v && !/^\d+$/.test(v)) { this.toast("种子值应为数字", "warn"); return; }
      this.writeArgs(this.rebuildArgs({seedValue: v}));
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
        host.innerHTML = '<div class="pd-empty"><b>还没有配置游戏目录</b>' +
          '请先点左下「切换到开发者模式」，在设置里选择游戏目录，回来就能用了。</div>';
        return;
      }
      var view = null;
      try {
        view = await Api.get("/api/player/options" + q({path: path}));
      } catch (e) { view = null; }
      // 拿 launch_arguments 的行号与原文（它被声明 hide_keys 排除，只从 tab 数据找）
      this._tomlPath = path;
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

      var html = "";
      html += this.viewLanguageCard(view);
      html += this.argsCards();
      html += this.moreOptions(view, path);
      host.innerHTML = html;
      this.refreshSeedFavs();
      this.renderTopbar();
    },
    viewLanguageCard: function (view) {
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
          '<select class="pd-select" data-opt="' + esc(o.key) + '" data-idx="' + o.idx + '">' +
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
                'onchange="PD.applySeed(this)" oninput="PD.refreshSeedFavs()">' +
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
              '<div class="r-main"><div class="r-name">' + esc(p.label) + '</div>' +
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
        'onchange="PD.applyRawArgs(this)"></div></div></div></div>';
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
      if (el) el.classList.toggle("open");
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
      var miss = !o.present;
      var sub = o.desc ? '<div class="r-sub">' + esc(o.desc) + '</div>' : "";
      if (miss) sub = '<div class="r-sub">配置文件里没有这个键（模组可能未安装或是别的版本）</div>';
      var dp = ' data-path="' + esc(path || "") + '" data-idx="' +
        (o.idx != null ? o.idx : "") + '"';
      var ctrl = "";
      if (o.type === "bool") {
        ctrl = '<label class="pd-switch"><input type="checkbox" data-opt-bool="' + esc(o.key) +
          '"' + dp + ' onchange="PD.onOptBool(this)"' +
          (String(o.value) === "true" ? " checked" : "") + (miss ? " disabled" : "") +
          '><span class="track"></span><span class="thumb"></span></label>';
      } else if (o.type === "number") {
        ctrl = '<input class="pd-input" style="max-width:110px" type="text" data-opt-num="' +
          esc(o.key) + '"' + dp + ' data-min="' + (o.min != null ? o.min : "") +
          '" data-max="' + (o.max != null ? o.max : "") + '" value="' + esc(o.value) +
          '" onchange="PD.onOptNum(this)"' + (miss ? " disabled" : "") + '>';
      } else if (o.type === "select") {
        ctrl = '<select class="pd-select" style="max-width:170px" data-opt="' + esc(o.key) +
          '"' + dp + ' onchange="PD.onOptSelect(this)"' + (miss ? " disabled" : "") + '>' +
          (o.choices || []).map(function (c) {
            return '<option value="' + esc(c.value) + '"' +
              (String(o.value) === String(c.value) ? " selected" : "") + '>' +
              esc(c.label) + '</option>';
          }).join("") + '</select>';
      } else if (o.type === "color") {
        ctrl = '<input class="pd-input" style="max-width:130px" type="text" data-opt-color="' +
          esc(o.key) + '"' + dp + ' value="' + esc(o.value) +
          '" onchange="PD.onOptText(this)"' + (miss ? " disabled" : "") + '>';
      } else {
        ctrl = '<input class="pd-input" style="max-width:220px" type="text" data-opt-text="' +
          esc(o.key) + '"' + dp + ' value="' + esc(o.value) +
          '" onchange="PD.onOptText(this)"' + (miss ? " disabled" : "") + '>';
      }
      return '<div class="pd-row' + (miss ? " miss" : "") + '">' +
        '<div class="r-main"><div class="r-name">' + esc(o.label) +
        (o.type === "number" && o.unit ? ' <span class="pd-mono">（' + esc(o.unit) + '）</span>' : "") +
        '</div>' + sub + '</div>' +
        '<div class="r-side">' + ctrl + '</div></div>';
    },
    // ---- inline 事件处理器（选项行）----
    onOptBool: function (el) {
      this.writeOption(el.dataset.path, Number(el.dataset.idx),
                       el.checked ? "true" : "false");
    },
    onOptSelect: function (el) {
      this.writeOption(el.dataset.path, Number(el.dataset.idx), el.value);
    },
    onOptText: function (el) {
      this.writeOption(el.dataset.path, Number(el.dataset.idx), el.value);
    },
    onOptNum: function (el) {
      var v = (el.value || "").trim();
      var n = Number(v);
      var mn = el.dataset.min ? Number(el.dataset.min) : null;
      var mx = el.dataset.max ? Number(el.dataset.max) : null;
      if (v === "" || isNaN(n)) { this.toast("请输入数字", "warn"); return; }
      if ((mn !== null && n < mn) || (mx !== null && n > mx)) {
        this.toast("数值需在 " + (mn !== null ? mn : "…") + " – " +
                   (mx !== null ? mx : "…") + " 之间", "warn");
        return;
      }
      this.writeOption(el.dataset.path, Number(el.dataset.idx), v);
    },
    // ==================== 模组页 ====================
    loadMods: async function () {
      var host = document.getElementById("pd-mods-body");
      host.innerHTML = '<div class="pd-skel"><i></i><i></i><i></i></div>';
      var d = null;
      try { d = await Api.get("/api/mods-page"); } catch (e) {}
      if (!d) { host.innerHTML = '<div class="pd-empty"><b>读取失败</b>稍后点「刷新」再试。</div>'; return; }
      this._modsPage = d;
      if (!d.mods || !d.mods.length) {
        host.innerHTML = '<div class="pd-empty"><b>还没有模组</b>' +
          '把模组文件夹拖进开发者模式的「模组」页，或用「导入到库」导入。</div>';
        return;
      }
      var st = d.state || {};
      var enabled = st.enabled || {};
      var rows = d.mods.map(function (m) {
        var on = !!enabled[m.name];
        var extra = [];
        if (m.version) extra.push("v" + m.version);
        if (m.kinds && m.kinds.length) extra.push(m.kinds.join(" + "));
        if (m.file_count) extra.push(m.file_count + " 个文件");
        return '<div class="pd-row"><div class="r-main">' +
          '<div class="r-name">' + esc(m.name) + '</div>' +
          (extra.length ? '<div class="r-sub">' + esc(extra.join(" · ")) + '</div>' : "") +
          '</div><div class="r-side"><label class="pd-switch">' +
          '<input type="checkbox" data-mod="' + esc(m.name) + '"' + (on ? " checked" : "") +
          '><span class="track"></span><span class="thumb"></span></label></div></div>';
      }).join("");
      var cnt = Object.keys(enabled).filter(function (k) { return enabled[k]; }).length;
      host.innerHTML = '<div class="pd-card"><div class="pd-card-body">' + rows + '</div></div>' +
        '<div class="pd-actionbar"><span class="note-txt">已启用 ' + cnt + ' / ' +
        d.mods.length + ' · 开关只是计划，点部署才写入游戏（会自动备份，可回滚）</span>' +
        '<button class="pd-btn primary" id="pd-deploy">部署修改</button></div>';
      this._bindMods();
    },
    _bindMods: function () {
      var self = this;
      document.querySelectorAll("[data-mod]").forEach(function (el) {
        el.addEventListener("change", async function () {
          if (!self.guardWrite()) { el.checked = !el.checked; return; }
          var d = self._modsPage;
          var st = (d && d.state) || {};
          var en = Object.assign({}, st.enabled || {});
          en[el.dataset.mod] = el.checked;
          try {
            await Api.post("/api/mods-page/state", {state: {enabled: en}});
            d.state = Object.assign({}, st, {enabled: en});
            self.loadMods();
          } catch (e) {
            el.checked = !el.checked;
            self.toast("保存模组开关失败：" + errText(e), "err");
          }
        });
      });
      var dep = document.getElementById("pd-deploy");
      if (dep) dep.addEventListener("click", async function () {
        if (!self.guardWrite()) return;
        dep.disabled = true;
        try {
          var r = await Api.post("/api/mods-page/deploy", {});
          self.toast(r && r.ok !== false ? "已部署到游戏（原文件已备份）" :
                     ("部署失败：" + (r && r.error ? r.error : "未知原因")),
                     r && r.ok !== false ? "ok" : "err");
        } catch (e) { self.toast("部署失败：" + errText(e), "err"); }
        dep.disabled = false;
      });
    },

    // ==================== 插件页 ====================
    loadPlugins: async function () {
      var host = document.getElementById("pd-plugins-body");
      host.innerHTML = '<div class="pd-skel"><i></i><i></i><i></i></div>';
      var d = null;
      try { d = await Api.get("/api/plugins"); } catch (e) {}
      if (!d || !d.configured) {
        host.innerHTML = '<div class="pd-empty"><b>还没有配置 D2RLoader 目录</b>' +
          '请先切到开发者模式完成设置。</div>';
        return;
      }
      this.pluginsCache = d;
      this.renderPlugins();
    },
    renderPlugins: function () {
      var host = document.getElementById("pd-plugins-body");
      var d = this.pluginsCache;
      if (!d) return;
      var kw = (document.getElementById("pd-plugin-search").value || "").trim().toLowerCase();
      var list = (d.plugins || []).filter(function (p) {
        if (!kw) return true;
        return ((p.display_name || "") + " " + (p.name || "") + " " +
                (p.stem || "")).toLowerCase().indexOf(kw) >= 0;
      });
      if (!list.length) {
        host.innerHTML = '<div class="pd-empty"><b>' +
          (kw ? "没有匹配「" + esc(kw) + "」的插件" : "还没有插件") + '</b>' +
          (kw ? "换个关键词试试" : "把插件 DLL 放进 plugins 目录后点刷新") + '</div>';
        return;
      }
      var rows = list.map(function (p) {
        var nm = p.display_name || p.stem || p.name;
        return '<div class="pd-row"><div class="r-main">' +
          '<div class="r-name">' + esc(nm) + '</div>' +
          '<div class="r-sub pd-mono">' + esc(p.name) + '</div>' +
          '</div><div class="r-side"><label class="pd-switch">' +
          '<input type="checkbox" data-plugin="' + esc(p.name) + '"' +
          (p.enabled ? " checked" : "") + '><span class="track"></span>' +
          '<span class="thumb"></span></label></div></div>';
      }).join("");
      var st = d.stats || {};
      host.innerHTML = '<div class="pd-card"><div class="pd-card-body">' + rows +
        '</div></div><div class="pd-sub" style="margin-top:-6px">已启用 ' +
        (st.enabled || 0) + " / " + (st.total || 0) +
        ' · 停用的插件不会加载，随时可以再打开</div>';
      var self = this;
      host.querySelectorAll("[data-plugin]").forEach(function (el) {
        el.addEventListener("change", async function () {
          if (!self.guardWrite()) { el.checked = !el.checked; return; }
          try {
            await Api.post("/api/plugins/toggle",
                           {name: el.dataset.plugin, enable: el.checked});
            self.toast(el.checked ? "插件已启用" : "插件已停用", "ok");
            await self.loadPlugins();
          } catch (e) {
            el.checked = !el.checked;
            self.toast("切换失败：" + errText(e), "err");
          }
        });
      });
    },

    // ==================== 配置页（声明视图 + 机翻兜底） ====================
    loadConfig: async function () {
      var host = document.getElementById("pd-config-body");
      host.innerHTML = '<div class="pd-skel"><i></i><i></i><i></i></div>';
      var d = this.pluginsCache || null;
      if (!d) { try { d = await Api.get("/api/plugins"); } catch (e) {} }
      this.pluginsCache = d;
      var list = ((d && d.plugins) || []).filter(function (p) { return p.config_path; });
      if (!list.length) {
        host.innerHTML = '<div class="pd-empty"><b>没有可配置的插件</b>' +
          '插件自带配置文件时这里才会出现内容。</div>';
        return;
      }
      var opts = list.map(function (p, i) {
        return '<option value="' + i + '">' + esc(p.display_name || p.stem) +
          '（' + esc(p.config_name || "") + '）</option>';
      }).join("");
      this._cfgList = list;
      host.innerHTML = '<div class="pd-card"><div class="pd-card-body">' +
        '<div class="pd-field" style="border:none;padding-top:6px">' +
        '<label>要配置的插件</label>' +
        '<select class="pd-select" id="pd-cfg-pick" style="max-width:420px">' + opts +
        '</select></div></div></div><div id="pd-cfg-view"></div>';
      var self = this;
      document.getElementById("pd-cfg-pick").addEventListener("change", function () {
        self.renderConfigView(Number(this.value));
      });
      this.renderConfigView(0);
    },
    renderConfigView: async function (i) {
      var host = document.getElementById("pd-cfg-view");
      var p = (this._cfgList || [])[i];
      if (!p) return;
      host.innerHTML = '<div class="pd-skel"><i></i><i></i><i></i></div>';
      var path = p.config_path;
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
      var self = this;
      var mainG = [], advG = [];
      (view.groups || []).forEach(function (g) {
        (g.advanced ? advG : mainG).push(g);
      });
      var html = "";
      if (mainG.length) {
        html += '<div class="pd-card"><div class="pd-card-head">' +
          '<div class="pd-card-title">' + esc(view.title || p.display_name) +
          ' · 常用选项</div>' +
          '<div class="pd-card-desc">这些是经过挑选、对玩家有用的选项；改完立即保存</div>' +
          '</div><div class="pd-card-body">' +
          mainG.map(function (g) {
            var rows = g.options.map(function (o) { return self.optionRow(o, false, path); }).join("");
            return (g.name && g.id !== "main" ? '<div class="pd-sub" style="margin:6px 0 2px">' +
                    esc(g.name) + '</div>' : "") + rows;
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
      host.innerHTML = html;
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
            ' onchange="PD.onOptNum(this)" value="' + esc(k.value) + '">';
        } else {
          ctrl = '<input class="pd-input" style="max-width:200px" type="text" data-opt-text="' +
            esc(k.key) + '" data-path="' + esc(path) + '" data-idx="' + k.idx + '"' +
            ' onchange="PD.onOptText(this)" value="' + esc(k.value) + '">';
        }
        return '<div class="pd-row"><div class="r-main">' +
          '<div class="r-name">' + esc(zh) + mark + '</div>' +
          '<div class="r-sub pd-mono">' + esc((k.section ? k.section + "." : "") + k.key) + '</div>' +
          '</div><div class="r-side">' + ctrl + '</div></div>';
      }).join("");
      return {html: '<div class="pd-card"><div class="pd-card-head">' +
        '<div class="pd-card-title">' + esc(p.display_name || p.stem) + '</div>' +
        '<div class="pd-card-desc">这个插件还没有中文选项声明，下面按原文键名机翻显示（未校对）</div>' +
        '</div><div class="pd-card-body">' + rows + '</div></div>'};
    },

    // ==================== 导航 / 皮肤 / 初始化 ====================
    bindNav: function () {
      var self = this;
      document.querySelectorAll(".pd-nav").forEach(function (nav) {
        nav.addEventListener("click", function () {
          document.querySelectorAll(".pd-nav").forEach(function (n) { n.classList.remove("on"); });
          nav.classList.add("on");
          document.querySelectorAll(".pd-page").forEach(function (p) { p.classList.remove("on"); });
          var page = nav.dataset.page;
          document.getElementById("pd-" + page).classList.add("on");
          if (page === "home") self.loadHome();
          if (page === "mods") self.loadMods();
          if (page === "plugins") self.loadPlugins();
          if (page === "config") self.loadConfig();
        });
      });
    },
    applySkin: function (s) {
      this._skin = s;
      document.documentElement.setAttribute("data-skin", s);
      document.querySelectorAll(".pd-skin-dot").forEach(function (d) {
        d.classList.toggle("on", d.dataset.skin === s);
      });
      try { localStorage.setItem("pd_skin", s); } catch (e) {}
    },
    bindSkins: function () {
      var self = this;
      document.querySelectorAll(".pd-skin-dot").forEach(function (d) {
        d.addEventListener("click", function () { self.applySkin(d.dataset.skin); });
      });
    },
    switchToDev: async function () {
      try { await Api.post("/api/mode", {mode: "dev"}); } catch (e) {}
      window.location.href = "/index.html";
    },
    init: function () {
      var self = this;
      var saved = "focus";
      try { saved = localStorage.getItem("pd_skin") || "focus"; } catch (e) {}
      this.applySkin(saved);
      this.bindNav();
      this.bindSkins();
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
      document.getElementById("pd-mod-pick").addEventListener("change", function () {
        self.changeDefaultMod(this.value);
      });
      document.getElementById("pd-plugin-search").addEventListener("input", function () {
        self.renderPlugins();
      });
      this.loadHome();
      this.poll();
      // 支持 #mods / #plugins / #config 直达（书签 & 无头 DOM 验证用）
      var hp = (location.hash || "").replace("#", "");
      if (hp && hp !== "home" && ["mods", "plugins", "config"].indexOf(hp) >= 0) {
        var btn = document.querySelector('.pd-nav[data-page="' + hp + '"]');
        if (btn) btn.click();
      }
    },
  };

  window.PD = PD;
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () { PD.init(); });
  } else {
    PD.init();
  }
})();
