// ===== 导入与升级（B 节）=====
// 支持三种入口：拖拽到窗口、原生文件对话框、浏览器 file input。
// 流程：解析（只看不动）→ 展示识别结果 → 冲突三选 → 安装。
const Import = {
  dragoverBound: false,

  open() {
    showModal(`
      <div class="modal-title">导入插件包 / 版本包</div>
      <div class="modal-body">
        <div class="dropzone" id="dropzone">
          <div class="dz-icon">📦</div>
          <div class="dz-title">把 .zip / .7z 拖到这里</div>
          <div class="dz-hint">也支持 .dll / .toml / .json 单文件</div>
          <div class="dz-actions">
            <button class="btn" onclick="Import.pickFiles()">选择文件…</button>
          </div>
        </div>
        <div class="modal-hint">
          目标范围：<b>${esc2(currentScopeObj() ? currentScopeObj().label : "未配置")}</b>
          —— 包里若带 <code>plugins/</code> <code>config/</code> <code>patches/</code> 目录会自动归位。
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
      </div>
    `, true);
    const dz = document.getElementById("dropzone");
    if (dz) {
      dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("over"); });
      dz.addEventListener("dragleave", () => dz.classList.remove("over"));
      dz.addEventListener("drop", (e) => {
        e.preventDefault();
        dz.classList.remove("over");
        const files = Array.from(e.dataTransfer.files || []);
        if (files.length) Import.analyzeFiles(files);
      });
    }
  },

  async pickFiles() {
    const paths = await Bridge.call("pick_archive_files");
    if (paths && paths.length) { await this.analyzePaths(paths); return; }
    if (Bridge.ready) return;           // 原生模式：用户取消
    const input = document.createElement("input");
    input.type = "file";
    input.multiple = true;
    input.accept = ".zip,.7z,.dll,.toml,.json";
    input.onchange = (e) => {
      const files = Array.from(e.target.files || []);
      if (files.length) this.analyzeFiles(files);
    };
    input.click();
  },

  async analyzePaths(paths) {
    this.showBusy("正在解析…");
    try {
      const r = await API.analyzeImport(paths, scopeQuery());
      this.showPlans(r.plans || []);
    } catch (e) { this.showError(errText(e)); }
  },

  async analyzeFiles(files) {
    this.showBusy("正在上传并解析…");
    try {
      const r = await API.uploadImport(files, scopeQuery());
      this.showPlans(r.plans || []);
    } catch (e) { this.showError(errText(e)); }
  },

  showBusy(msg) {
    const dz = document.getElementById("dropzone");
    if (dz) dz.innerHTML = `<div class="spinner"></div><div class="dz-title">${esc2(msg)}</div>`;
  },

  showError(msg) {
    showModal(`
      <div class="modal-title">解析失败</div>
      <div class="confirm-msg">${esc2(msg)}</div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">关闭</button>
        <button class="btn primary" onclick="Import.open()">重新选择</button>
      </div>
    `, true);
  },

  /** 展示识别结果：哪些会装、装到哪、有没有冲突。**此步不改动任何文件**。 */
  showPlans(plans) {
    this.plans = plans;
    const blocks = plans.map((p, i) => this.renderPlan(p, i)).join("");
    const anyInstallable = plans.some(p => p.installable);
    showModal(`
      <div class="modal-title">包内容识别结果</div>
      <div class="modal-body">
        ${blocks || '<div class="empty-state"><div class="title">没有可识别的包</div></div>'}
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn" onclick="Import.pickFiles()">换个文件</button>
        ${anyInstallable ? `<button class="btn primary" onclick="Import.install('skip')">安装（跳过同名）</button>` : ""}
      </div>
    `, true);
  },

  renderPlan(p, i) {
    if (p.error) {
      return `<div class="plan-block error">
        <div class="plan-title">${esc2(basename(p.source))}</div>
        <div class="plan-msg">${esc2(p.error)}</div>
      </div>`;
    }
    if (p.is_release) {
      const known = p.release && p.release.known_as;
      return `<div class="plan-block release">
        <div class="plan-title">${esc2(basename(p.source))}
          <span class="chip">D2RLoader 官方发行包</span></div>
        <div class="plan-msg">
          ${known ? `SHA-256 与官网公布值一致 → 版本 <b>${esc2(known)}</b>`
                  : "SHA-256 不在已知官方列表中，请确认来源可信"}
        </div>
        <div class="plan-hint">官方包请用「导入为新版本」——会建成一份<b>仅含三件套</b>的版本档案（不抓当前插件与配置，避免新旧错配），并把包内默认配置存为出厂基线。</div>
        <button class="btn primary" onclick="Import.installRelease(${i})">导入为新版本…</button>
      </div>`;
    }
    if (!p.installable) {
      return `<div class="plan-block">
        <div class="plan-title">${esc2(basename(p.source))}</div>
        <div class="plan-msg">包里没有可安装的插件或配置。</div>
        ${(p.docs || []).length ? `<div class="plan-hint">文档：${p.docs.map(d => esc2(basename(d))).join("、")}</div>` : ""}
      </div>`;
    }
    const meta = p.metadata && p.metadata.metadata ? p.metadata.metadata : null;
    const list = (arr, tag) => arr.length
      ? `<div class="plan-group"><span class="pg-tag">${tag}</span>
           ${arr.map(x => `<div class="pg-item${x.conflict ? " conflict" : ""}">
             <span class="fname">${esc2(x.name)}</span>
             ${x.conflict ? '<span class="chip-warn">同名已存在</span>' : ""}
             ${x.paired_plugin ? `<span class="pg-pair">↔ ${esc2(x.paired_plugin)}</span>` : ""}
           </div>`).join("")}
         </div>` : "";
    const conflicts = p.conflicts || [];
    const warn = (p.warnings || []).map(w => `<div class="plan-msg warn">${esc2(w)}</div>`).join("");
    return `<div class="plan-block">
      <div class="plan-title">${esc2(basename(p.source))}
        ${meta ? `<span class="chip">${esc2(meta.name || "")} ${esc2(meta.modVersion || "")}</span>` : ""}
      </div>
      <div class="plan-msg">
        识别到：插件 ${p.plugins.length} · 配置 ${p.configs.length} · 补丁 ${p.patches.length}
        ${(p.docs || []).length ? ` · 文档 ${p.docs.length}` : ""}
        ${(p.unrecognized || []).length ? ` · 未识别 ${p.unrecognized.length}` : ""}
      </div>
      ${warn}
      ${list(p.plugins.filter(x => !x.resource), "插件")}
      ${list(p.plugins.filter(x => x.resource), "资源")}
      ${list(p.configs, "配置")}
      ${list(p.patches, "补丁")}
      ${conflicts.length ? `<div class="plan-msg warn">
        有 ${conflicts.length} 个文件与现有同名，安装时请选择处理方式。</div>` : ""}
      ${(p.unrecognized || []).length ? `<div class="plan-hint">
        未识别（不会安装）：${(p.unrecognized || []).map(u => esc2(basename(u))).join("、")}</div>` : ""}
    </div>`;
  },

  async install(mode) {
    const plans = (this.plans || []).filter(p => p.installable && !p.is_release);
    if (!plans.length) { toast("没有可安装的包", "error"); return; }
    const conflicts = plans.reduce((n, p) => n + (p.conflicts || []).length, 0);
    if (conflicts && mode === "skip") {
      // 有冲突时先让用户选，避免「以为装上了其实被跳过」
      this.conflictChoice(conflicts);
      return;
    }
    await this.doInstall(mode);
  },

  conflictChoice(n) {
    showModal(`
      <div class="modal-title">有 ${n} 个同名文件</div>
      <div class="confirm-msg">这些文件在目标范围里已经存在。请选择处理方式：<br>
        · <b>跳过</b>：保留现有文件，不装这些<br>
        · <b>保留两者</b>：新文件加序号（如 <code>xxx (1).dll</code>）<br>
        · <b>覆盖</b>：用新文件替换，<u>你改过的配置值会被继承</u>，旧文件归档到 backups\\
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="closeModal()">取消</button>
        <button class="btn" onclick="closeModal(); Import.doInstall('skip')">跳过</button>
        <button class="btn" onclick="closeModal(); Import.doInstall('rename')">保留两者</button>
        <button class="btn danger" onclick="closeModal(); Import.doInstall('overwrite')">覆盖</button>
      </div>
    `, true);
  },

  async doInstall(mode) {
    const plans = (this.plans || []).filter(p => p.installable && !p.is_release);
    this.showBusy("正在安装…");
    const done = [];
    let failed = 0;
    for (const p of plans) {
      try {
        const r = await API.installImport(p.source, mode, true, scopeQuery());
        done.push(r);
      } catch (e) {
        failed++;
        done.push({error: errText(e), plan: p});
      }
    }
    await Import.report(done, failed, mode);
  },

  async report(results, failed, mode) {
    const lines = results.map(r => {
      if (r.error) return `<div class="plan-block error">
          <div class="plan-title">${esc2(basename(r.plan && r.plan.source))}</div>
          <div class="plan-msg">${esc2(r.error)}</div></div>`;
      const res = r.result || {};
      const inh = (res.inherited || []).filter(x => (x.inherited || []).length);
      return `<div class="plan-block">
        <div class="plan-title">${esc2(basename(r.plan.source))}</div>
        <div class="plan-msg">
          已装：插件 ${(res.plugins || []).length} · 配置 ${(res.configs || []).length} · 补丁 ${(res.patches || []).length}
          ${(res.skipped || []).length ? ` · 跳过 ${res.skipped.length}` : ""}
          ${Object.keys(res.renamed || {}).length ? ` · 改名 ${Object.keys(res.renamed).length}` : ""}
        </div>
        ${inh.length ? `<div class="plan-msg">
          <b>已继承你改过的值：</b>${inh.map(x => `${esc2(x.name)}（${(x.inherited || []).map(esc2).join("、")}）`).join("；")}
        </div>` : ""}
        ${(res.archived || []).length ? `<div class="plan-hint">
          旧文件已归档（含被新版删掉的键）：${res.archived.map(a => esc2(a.name)).join("、")}</div>` : ""}
        ${(res.errors || []).length ? `<div class="plan-msg warn">
          失败：${res.errors.map(x => esc2(String(x))).join("；")}</div>` : ""}
      </div>`;
    }).join("");
    showModal(`
      <div class="modal-title">导入完成</div>
      <div class="modal-body">${lines}</div>
      <div class="modal-footer">
        <button class="btn primary" onclick="closeModal(); refreshCurrentPage()">完成</button>
      </div>
    `, true);
    toast(failed ? `有 ${failed} 个包安装失败` : "导入完成", failed ? "error" : "ok");
  },

  async installRelease(i) {
    const p = this.plans[i];
    const ver = (p.release && p.release.known_as) || "";
    showModal(`
      <div class="modal-title">导入为新版本</div>
      <div class="modal-body">
        <div class="modal-field">
          <label>版本号（留空则读包内 exe 的版本资源）</label>
          <input type="text" id="rel-label" value="${esc2(ver)}">
        </div>
        <div class="modal-hint">
          会做三件事：① 建一份<b>仅含三件套</b>的版本档案
          （只从包内取 D2RLoader.exe / D2RCore.dll / d2rloader.mpq，不抓当前插件与配置，避免新旧错配）；
          ② 把包内默认 <code>d2rloader.toml</code> 存为该范围的**出厂基线**（A4）；
          ③ 出现「恢复默认」时可一键回到出厂状态。
          <br>注意：这一步**不会**把三件套写进游戏目录 —— 要切换请到「版本管理」页。
        </div>
      </div>
      <div class="modal-footer">
        <button class="btn" onclick="Import.showPlans(Import.plans)">返回</button>
        <button class="btn primary" onclick="Import.doInstallRelease(${i})">建档</button>
      </div>
    `, true);
  },

  async doInstallRelease(i) {
    const p = this.plans[i];
    const label = (document.getElementById("rel-label") || {}).value || "";
    showModal(`<div class="modal-title">正在建档…</div>
      <div class="modal-body"><div class="loading-state"><div class="spinner"></div>
      <div class="title">正在打包当前状态（约 100M，需要一点时间）…</div></div></div>`, true);
    try {
      const r = await API.importRelease(p.source, label.trim(), scopeQuery());
      const res = r.result || {};
      showModal(`
        <div class="modal-title">已导入为新版本</div>
        <div class="modal-body">
          <div class="plan-block">
            <div class="plan-title">${esc2(res.version || "未知版本")}</div>
            <div class="plan-msg">${esc2(res.baseline_note || "")}</div>
            <div class="plan-hint">这是一份<b>仅含三件套</b>的版本档案（不含插件与配置）。现在可以在「版本管理」页看到它，并可一键切换。</div>
          </div>
          ${(res.warnings || []).map(w => `<div class="plan-msg warn">${esc2(w)}</div>`).join("")}
        </div>
        <div class="modal-footer">
          <button class="btn" onclick="closeModal()">关闭</button>
          <button class="btn primary" onclick="closeModal(); switchPage('versions')">打开版本管理</button>
        </div>
      `, true);
    } catch (e) { this.showError(errText(e)); }
  },
};

function basename(p) {
  if (!p) return "";
  const s = String(p).replace(/\\/g, "/");
  return s.substring(s.lastIndexOf("/") + 1);
}

window.Import = Import;

// 全局拖拽（在窗口任意位置拖入文件都能导入）
(function bindGlobalDrop() {
  const stop = (e) => { e.preventDefault(); e.stopPropagation(); };
  ["dragenter", "dragover", "dragleave", "drop"].forEach(ev => {
    window.addEventListener(ev, stop, false);
  });
  window.addEventListener("drop", (e) => {
    const files = e.dataTransfer && e.dataTransfer.files;
    if (!files || !files.length) return;
    Import.open();
    setTimeout(() => Import.analyzeFiles(Array.from(files)), 60);
  }, false);
})();
