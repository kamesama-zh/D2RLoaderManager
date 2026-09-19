# -*- coding: utf-8 -*-
"""插件管理页：列表、启停、添加、配置关联、搜索、统计。"""
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

from .plugin_manager import PluginLockedError
from .widgets import ToggleSwitch
from .translator import EngineError

ROW_BG = "#FFFFFF"
ROW_BG_OFF = "#EFEDE6"
FG_MAIN = "#2C2C2A"
FG_SUB = "#707070"
FG_TRANS = "#185FA5"
FG_WARN = "#B07800"


def fmt_size(n):
    if n >= 1024 * 1024:
        return f"{n / 1024 / 1024:.1f} MB"
    return f"{max(1, n // 1024)} KB"


def fmt_mtime(ts):
    return time.strftime("%Y-%m-%d", time.localtime(ts))


class PluginPage(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        self.rows = []          # {plugin, widgets…}
        self._summaries = {}    # stem -> 中文摘要
        self._build()

    def _build(self):
        bar = ttk.Frame(self, padding=(8, 6))
        bar.pack(fill="x")
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._apply_filter())
        ttk.Entry(bar, textvariable=self.search_var, width=24).pack(side="left")
        ttk.Button(bar, text="＋ 添加插件",
                   command=self._add_plugins).pack(side="left", padx=6)
        ttk.Button(bar, text="全部启用",
                   command=self._enable_all).pack(side="left")
        ttk.Label(bar, text="开关即时生效 · 需重启游戏加载",
                  foreground=FG_SUB).pack(side="right")

        self.canvas = tk.Canvas(self, highlightthickness=0, bg="#F1EFE8")
        vsb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = ttk.Frame(self.canvas)
        self.canvas.create_window((0, 0), window=self.inner, anchor="nw",
                                  tags=("inner",))
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(
            scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(
            "inner", width=e.width))
        self.canvas.bind("<Enter>", lambda e: self.canvas.bind_all(
            "<MouseWheel>", self._wheel))
        self.canvas.bind("<Leave>", lambda e: self.canvas.unbind_all(
            "<MouseWheel>"))

        self.stats_var = tk.StringVar(value="")
        footer = ttk.Frame(self, padding=(10, 4))
        footer.pack(fill="x", side="bottom")
        ttk.Label(footer, textvariable=self.stats_var,
                  foreground=FG_SUB).pack(side="left")

    def _wheel(self, e):
        self.canvas.yview_scroll(-1 * (e.delta // 120), "units")

    # ---------------- 刷新

    def refresh(self):
        for c in self.inner.winfo_children():
            c.destroy()
        self.rows = []
        mgr = self.app.plugin_manager
        if mgr is None:
            box = ttk.Frame(self.inner, padding=30)
            box.grid(row=0, column=0)
            ttk.Label(box, text="尚未配置 D2RLoader 目录",
                      font=("", 12, "bold")).pack(pady=6)
            ttk.Label(box, text="插件管理需要先指定 D2RLoader 根目录\n"
                      "（包含 plugins/ 与 config/ 子目录）",
                      justify="center", foreground=FG_SUB).pack()
            ttk.Button(box, text="打开设置…",
                       command=self.app.open_settings).pack(pady=10)
            self.stats_var.set("")
            return
        plugins = mgr.scan()
        if not plugins:
            ttk.Label(self.inner, text="插件目录为空（没有找到任何 .dll）",
                      foreground=FG_SUB, padding=20).grid(row=0, column=0)
        enabled = sum(1 for p in plugins if p.enabled)
        for i, pl in enumerate(plugins):
            self._render_row(i, pl, mgr)
        self.stats_var.set(
            f"共 {len(plugins)} 个插件 · 已启用 {enabled} · 已禁用 "
            f"{len(plugins) - enabled}")
        self._apply_filter()
        self._translate_summaries([pl.stem for pl in plugins])

    def _render_row(self, row_i, pl, mgr):
        bg = ROW_BG if pl.enabled else ROW_BG_OFF
        row = tk.Frame(self.inner, bg=bg, highlightthickness=1,
                       highlightbackground="#D9D7CD")
        row.grid(row=row_i, column=0, sticky="ew", padx=8, pady=3)
        row.columnconfigure(1, weight=1)

        sw = ToggleSwitch(row, command=lambda: self._toggle(pl.name, row))
        sw.set(pl.enabled)
        sw.grid(row=0, column=0, padx=(10, 8), pady=8)

        info = tk.Frame(row, bg=bg)
        info.grid(row=0, column=1, sticky="ew", padx=(0, 8))
        info.columnconfigure(0, weight=1)
        name_lbl = tk.Label(info, text=pl.name, bg=bg,
                            fg=FG_MAIN if pl.enabled else "#9A988F",
                            font=("", 10, "bold"), anchor="w")
        name_lbl.grid(row=0, column=0, sticky="w")
        summary_var = tk.StringVar(
            value=self._summaries.get(pl.stem, ""))
        sub_parts = []
        if not pl.enabled:
            sub_parts.append("已禁用")
        sub_parts.append(fmt_size(pl.size))
        sub_parts.append(fmt_mtime(pl.mtime))
        if pl.config_path:
            cfg_name = pl.config_path.replace("\\", "/").rsplit("/", 1)[-1]
            sub_parts.append(cfg_name)
        sub_lbl = tk.Label(info, text=" · ".join(sub_parts), bg=bg,
                           fg=FG_SUB if pl.enabled else "#AAA8A0",
                           font=("", 8), anchor="w")
        sub_lbl.grid(row=1, column=0, sticky="w")
        summary_lbl = tk.Label(info, textvariable=summary_var, bg=bg,
                               fg=FG_TRANS if pl.enabled else "#A9A7AE",
                               font=("", 8), anchor="w")
        summary_lbl.grid(row=2, column=0, sticky="w")

        if pl.config_path:
            btn = ttk.Button(row, text="配置", width=6,
                             command=lambda p=pl.config_path:
                             self.app.open_tab(p))
        else:
            btn = ttk.Button(row, text="关联…", width=6,
                             command=lambda s=pl.stem: self._manual_link(s))
        btn.grid(row=0, column=2, padx=(0, 10))
        if pl.config_path:
            hint = tk.Label(row, text="无配置文件", bg=bg, fg=FG_WARN,
                            font=("", 8))
            # 仅当没有配置时显示提示（config_path 为 None 时按钮即关联…）
        self.rows.append({"plugin": pl, "row": row, "switch": sw,
                          "name": name_lbl, "sub": sub_lbl,
                          "summary": summary_lbl,
                          "summary_var": summary_var})

    # ---------------- 启停 / 启用全部

    def _toggle(self, name, row_widget):
        mgr = self.app.plugin_manager
        if mgr is None:
            return
        # 读取开关当前状态（点击后已翻转）
        target = None
        for r in self.rows:
            if r["plugin"].name == name:
                target = r["switch"].get()
                break
        try:
            moved = mgr.toggle(name, target)
            verb = "启用" if target else "禁用"
            self.app.set_status(f"已{verb}: {name}（移动 {len(moved)} 个文件）")
        except PluginLockedError as e:
            messagebox.showwarning("操作失败", str(e))
        except FileNotFoundError:
            messagebox.showerror("错误", f"找不到插件：{name}")
        self.refresh()

    def _enable_all(self):
        mgr = self.app.plugin_manager
        if mgr is None:
            return
        moved = mgr.enable_all()
        self.app.set_status(f"已启用全部（移动 {len(moved)} 个文件）")
        self.refresh()

    # ---------------- 添加插件

    def _add_plugins(self):
        mgr = self.app.plugin_manager
        if mgr is None:
            messagebox.showinfo("提示", "请先在设置中配置 D2RLoader 目录")
            return
        paths = filedialog.askopenfilenames(
            title="选择插件文件（可多选 dll/mpq/zip）",
            filetypes=[("插件包/文件", "*.dll *.mpq *.zip"),
                       ("所有文件", "*.*")])
        if not paths:
            return

        def resolver(dest_name):
            win = tk.Toplevel(self)
            win.title("同名冲突")
            win.transient(self)
            frm = ttk.Frame(win, padding=16)
            frm.pack(fill="both", expand=True)
            ttk.Label(frm, text=f"插件目录已存在同名文件：\n{dest_name}",
                      justify="left").pack(anchor="w", pady=(0, 10))
            choice = {"mode": "skip"}

            def pick(mode):
                choice["mode"] = mode
                win.destroy()

            btns = ttk.Frame(frm)
            btns.pack()
            for text, mode in (("覆盖（升级插件）", "overwrite"),
                               ("跳过", "skip"),
                               ("保留两者（自动改名）", "rename")):
                ttk.Button(btns, text=text,
                           command=lambda m=mode: pick(m)).pack(
                    side="left", padx=4)
            win.grab_set()
            self.wait_window(win)
            return choice["mode"]

        result = mgr.add_files(list(paths), conflict_resolver=resolver)
        parts = []
        if result["added"]:
            parts.append(f"添加 {len(result['added'])} 个文件")
        if result["renamed"]:
            parts.append(f"改名保留 {len(result['renamed'])} 个")
        if result["skipped"]:
            parts.append(f"跳过 {len(result['skipped'])} 个同名文件")
        if result["errors"]:
            parts.append(f"失败 {len(result['errors'])} 个（"
                         + "；".join(f"{n}: {msg}" for n, msg
                                     in result["errors"][:3]) + "）")
        messagebox.showinfo("添加完成", "\n".join(parts) or "没有可添加的文件")
        self.refresh()

    # ---------------- 手动关联

    def _manual_link(self, stem):
        mgr = self.app.plugin_manager
        if mgr is None:
            return
        configs = mgr.available_configs()
        if not configs:
            messagebox.showinfo("提示", "配置目录下没有 .toml 文件")
            return
        win = tk.Toplevel(self)
        win.title(f"关联配置 — {stem}")
        win.transient(self)
        frm = ttk.Frame(win, padding=14)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, text="为该插件指定配置文件：").pack(anchor="w",
                                                          pady=(0, 6))
        var = tk.StringVar(value=configs[0])
        cb = ttk.Combobox(frm, textvariable=var, values=configs, width=40,
                          state="readonly")
        cb.pack(fill="x")

        def do_link():
            self.app.settings.setdefault("plugin_config_map", {})[stem] = \
                var.get()
            self.app.save_settings()
            if self.app._plugin_manager:
                self.app._plugin_manager.manual_map = \
                    self.app.settings["plugin_config_map"]
            win.destroy()
            self.refresh()

        btns = ttk.Frame(frm)
        btns.pack(anchor="e", pady=(10, 0))
        ttk.Button(btns, text="取消", command=win.destroy).pack(side="left",
                                                                padx=4)
        ttk.Button(btns, text="关联", command=do_link).pack(side="left")
        win.grab_set()

    # ---------------- 搜索 / 摘要翻译

    def _apply_filter(self):
        q = self.search_var.get().strip().lower()
        for r in self.rows:
            name = r["plugin"].name.lower()
            summary = (r["summary_var"].get() or "").lower()
            if not q or q in name or q in summary:
                r["row"].grid()
            else:
                r["row"].grid_remove()

    def _translate_summaries(self, stems):
        stems = [s for s in stems if s and s not in self._summaries]
        if not stems:
            return
        engine = self.app.settings.get("engine", "baidu")
        target = self.app.settings.get("target_lang", "zh")
        cached = {}
        for s in stems:
            hit = self.app.translator.cached(engine, target, s)
            if hit is not None:
                cached[s] = hit
        if cached:
            self._apply_summaries(cached)
        pending = [s for s in stems if s not in cached]
        if not pending:
            return

        def worker():
            try:
                results = self.app.translator.translate_batch(
                    stems, engine=engine, target=target)
            except EngineError:
                return  # 静默降级：摘要留空
            self.app.queue_result(lambda: self._apply_summaries(results))

        threading.Thread(target=worker, daemon=True).start()

    def _apply_summaries(self, results):
        self._summaries.update({k: v for k, v in results.items() if v})
        for r in self.rows:
            s = self._summaries.get(r["plugin"].stem)
            if s:
                r["summary_var"].set(s)
