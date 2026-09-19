# -*- coding: utf-8 -*-
"""主窗口：左导航 + 页面切换 + 标签页管理 + 状态栏。"""
import json
import os
import queue
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .translator import Translator
from .widgets import ToggleSwitch  # noqa: F401  (供页面复用)


class _PlaceholderPage(ttk.Frame):
    """页面模块尚未实现时的占位（仅开发期）。"""

    def __init__(self, master, app):
        super().__init__(master)
        ttk.Label(self, text="页面开发中…").pack(expand=True)
        self.tab = None

    def render_tab(self, tab):
        self.tab = tab

    def refresh(self):
        pass

    def retranslate(self):
        pass

    def undo(self):
        pass

    def collect_values(self):
        return True


try:
    from .page_plugins import PluginPage
except Exception:
    PluginPage = _PlaceholderPage
try:
    from .page_editor import EditorPage
except Exception:
    EditorPage = _PlaceholderPage

DEFAULT_SETTINGS = {
    "engine": "baidu",
    "target_lang": "zh",
    "baidu_appid": "",
    "baidu_secret": "",
    "ai_base_url": "",
    "ai_api_key": "",
    "ai_model": "",
    "d2r_root": "",
    "plugin_config_map": {},
}


def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(default, dict):
            merged = dict(default)
            merged.update({k: v for k, v in data.items() if k in default})
            return merged
        return data
    except Exception:
        return default


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


class TabState:
    """一个已打开配置文件的全部状态。"""

    def __init__(self, path, lines, meta):
        self.path = path
        self.lines = lines
        self.meta = meta
        self.modified = False
        self.undo_stack = []  # [(lines 快照, modified 标记)]

    @property
    def name(self):
        return os.path.basename(self.path)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("ConfigView")
        self.geometry("1000x700")
        self.minsize(780, 520)

        self.settings_path = os.path.join(app_dir(), "settings.json")
        self.cache_path = os.path.join(app_dir(), "translate_cache.json")
        self.settings = load_json(self.settings_path, DEFAULT_SETTINGS)
        self.translator = Translator(self.settings, self.cache_path)
        self.tabs = {}               # path -> TabState（保持插入序）
        self.current_tab = None
        self.active_page = "plugins"
        self.result_queue = queue.Queue()

        self._plugin_manager = None
        self._plugin_page = None
        self._editor_page = None

        self._build_menu()
        self._build_body()
        self._build_statusbar()
        self._bind_keys()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(120, self._poll_results)
        self.show_page("plugins")

    # ---------------- 资源

    @property
    def plugin_manager(self):
        root = self.settings.get("d2r_root", "")
        if root and os.path.isdir(root):
            if self._plugin_manager is None or self._plugin_manager.root != root:
                from .plugin_manager import PluginManager
                self._plugin_manager = PluginManager(
                    root, self.settings.get("plugin_config_map", {}))
            self._plugin_manager.manual_map = self.settings.get(
                "plugin_config_map", {})
            return self._plugin_manager
        return None

    def save_settings(self):
        save_json(self.settings_path, self.settings)

    # ---------------- UI 构建

    def _build_menu(self):
        menubar = tk.Menu(self)
        m_file = tk.Menu(menubar, tearoff=0)
        m_file.add_command(label="打开配置…", accelerator="Ctrl+O",
                           command=self.open_file_dialog)
        m_file.add_separator()
        m_file.add_command(label="退出", command=self._on_close)
        menubar.add_cascade(label="文件", menu=m_file)

        m_tool = tk.Menu(menubar, tearoff=0)
        m_tool.add_command(label="清空翻译缓存", command=self._clear_cache)
        menubar.add_cascade(label="工具", menu=m_tool)
        menubar.add_command(label="设置", command=self.open_settings)
        self.config(menu=menubar)

    def _build_body(self):
        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        # 左栏
        self.nav = tk.Frame(body, width=180, bg="#F1EFE8")
        self.nav.pack(side="left", fill="y")
        self.nav.pack_propagate(False)

        tk.Label(self.nav, text="导航", bg="#F1EFE8", fg="#888780",
                 anchor="w", font=("", 9)).pack(fill="x", padx=12, pady=(12, 4))
        self._nav_buttons = {}
        for key, text in (("plugins", "插件管理"), ("editor", "配置编辑")):
            btn = tk.Label(self.nav, text="  " + text, anchor="w",
                           bg="#F1EFE8", fg="#444441", font=("", 10),
                           cursor="hand2", padx=6, pady=7)
            btn.pack(fill="x", padx=8, pady=1)
            btn.bind("<Button-1>", lambda e, k=key: self.show_page(k))
            self._nav_buttons[key] = btn

        tk.Label(self.nav, text="已打开", bg="#F1EFE8", fg="#888780",
                 anchor="w", font=("", 9)).pack(fill="x", padx=12,
                                                pady=(16, 4))
        self.tab_list = tk.Frame(self.nav, bg="#F1EFE8")
        self.tab_list.pack(fill="both", expand=True, padx=6)

        self.root_label = tk.Label(self.nav, text="", bg="#F1EFE8",
                                   fg="#888780", anchor="w", justify="left",
                                   font=("", 8), wraplength=160)
        self.root_label.pack(fill="x", side="bottom", padx=12, pady=8)
        self._update_root_label()

        # 右侧内容区
        self.page_container = ttk.Frame(body)
        self.page_container.pack(side="left", fill="both", expand=True)

    def _build_statusbar(self):
        self.status_var = tk.StringVar(value="就绪")
        bar = ttk.Frame(self, padding=(8, 3))
        bar.pack(fill="x", side="bottom")
        ttk.Label(bar, textvariable=self.status_var, anchor="w").pack(
            side="left", fill="x", expand=True)
        self.progress_var = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.progress_var, anchor="e",
                  foreground="#185FA5").pack(side="right")
        self.mod_var = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.mod_var, anchor="e",
                  foreground="#c04000").pack(side="right")

    def _bind_keys(self):
        self.bind("<Control-o>", lambda e: self.open_file_dialog())
        self.bind("<Control-s>", lambda e: self.save_current())
        self.bind("<Control-z>", lambda e: self.undo_current())
        self.bind("<F5>", lambda e: self.retranslate_current())

    # ---------------- 导航与标签页

    def show_page(self, key):
        self.active_page = key
        for k, btn in self._nav_buttons.items():
            active = (k == key)
            btn.configure(bg="#FFFFFF" if active else "#F1EFE8",
                          fg="#26215C" if active else "#444441")
        if key == "plugins":
            self._mount_plugin_page()
        else:
            self._mount_editor_page()
        self._refresh_tab_list()

    def _mount_plugin_page(self):
        if self._plugin_page is None:
            self._plugin_page = PluginPage(self.page_container, self)
        if self._editor_page is not None:
            self._editor_page.pack_forget()
        self._plugin_page.pack(fill="both", expand=True)

    def _mount_editor_page(self):
        if self._editor_page is None:
            self._editor_page = EditorPage(self.page_container, self)
        if self._plugin_page is not None:
            self._plugin_page.pack_forget()
        self._editor_page.pack(fill="both", expand=True)
        if self.current_tab:
            self._editor_page.render_tab(self.tabs[self.current_tab])

    def _refresh_tab_list(self):
        for c in self.tab_list.winfo_children():
            c.destroy()
        if not self.tabs:
            tk.Label(self.tab_list, text="（无）", bg="#F1EFE8", fg="#B4B2A9",
                     anchor="w", font=("", 9)).pack(fill="x", padx=8)
            return
        for path, tab in self.tabs.items():
            active = (path == self.current_tab and self.active_page == "editor")
            row = tk.Frame(self.tab_list,
                           bg="#FFFFFF" if active else "#F1EFE8")
            row.pack(fill="x", pady=1)
            label = tk.Label(row, text=tab.name, anchor="w",
                             bg=row.cget("bg"),
                             fg="#26215C" if active else "#5F5E5A",
                             font=("", 9), cursor="hand2")
            label.pack(side="left", fill="x", expand=True, padx=(10, 2), pady=3)
            if tab.modified:
                tk.Label(row, text="●", bg=row.cget("bg"), fg="#c04000",
                         font=("", 9)).pack(side="left", padx=(0, 2))
            close = tk.Label(row, text="×", bg=row.cget("bg"), fg="#888780",
                             font=("", 10), cursor="hand2")
            close.pack(side="right", padx=(2, 8))
            label.bind("<Button-1>", lambda e, p=path: self.activate_tab(p))
            row.bind("<Button-1>", lambda e, p=path: self.activate_tab(p))
            close.bind("<Button-1>", lambda e, p=path: self.close_tab(p))
            close.bind("<Enter>", lambda e, w=close: w.configure(fg="#c04000"))
            close.bind("<Leave>", lambda e, w=close: w.configure(fg="#888780"))

    def _update_root_label(self):
        root = self.settings.get("d2r_root", "") or "未配置 D2RLoader 目录"
        self.root_label.configure(text=root)

    # ---------------- 文件/标签操作

    def open_file_dialog(self):
        path = filedialog.askopenfilename(
            title="打开配置文件",
            filetypes=[("配置文件", "*.toml *.config *.ini *.cfg *.conf *.txt"),
                       ("所有文件", "*.*")])
        if path:
            self.open_tab(os.path.normpath(path))

    def open_tab(self, path):
        if not os.path.isfile(path):
            messagebox.showerror("错误", f"文件不存在：\n{path}")
            return
        if path in self.tabs:
            self.activate_tab(path)
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
        except UnicodeDecodeError:
            with open(path, "r", encoding="gbk", errors="replace") as f:
                text = f.read()
        from . import config_model as cm
        lines, meta = cm.parse(text)
        tab = TabState(path, lines, meta)
        self.tabs[path] = tab
        self.activate_tab(path)
        self.set_status(f"已打开: {path}")
        return tab

    def activate_tab(self, path):
        if path not in self.tabs:
            return
        self.current_tab = path
        self.show_page("editor")
        if self._editor_page:
            self._editor_page.render_tab(self.tabs[path])
        self._update_modified_indicator()

    def close_tab(self, path):
        tab = self.tabs.get(path)
        if tab is None:
            return
        if tab.modified:
            r = messagebox.askyesnocancel(
                "未保存的修改", f"{tab.name} 有未保存的修改，保存吗？")
            if r is None:
                return
            if r:
                if not self.save_tab(tab):
                    return
        del self.tabs[path]
        if self._editor_page and self._editor_page.tab is tab:
            self._editor_page.render_tab(None)
        if self.current_tab == path:
            self.current_tab = next(reversed(list(self.tabs)), None)
            if self.current_tab:
                self.activate_tab(self.current_tab)
            else:
                self.show_page("plugins")
        self._refresh_tab_list()

    def _any_unsaved(self):
        return any(t.modified for t in self.tabs.values())

    def save_current(self):
        if self.current_tab:
            self.save_tab(self.tabs[self.current_tab])

    def save_tab(self, tab):
        if self._editor_page and self._editor_page.tab is tab:
            ok = self._editor_page.collect_values()
            if not ok:
                if not messagebox.askyesno(
                        "存在无效数值", "有数值项格式不正确（标红），仍要保存吗？"):
                    return False
        from . import config_model as cm
        text = cm.serialize(tab.lines, tab.meta["newline"],
                            tab.meta["trailing_newline"])
        try:
            bak = tab.path + ".bak"
            if os.path.exists(tab.path) and not os.path.exists(bak):
                import shutil
                shutil.copy2(tab.path, bak)
            with open(tab.path, "w", encoding="utf-8", newline="") as f:
                f.write(text)
        except Exception as e:
            messagebox.showerror("保存失败", str(e))
            return False
        tab.modified = False
        tab.undo_stack.clear()
        self._update_modified_indicator()
        self._refresh_tab_list()
        self.set_status(f"已保存: {tab.path}")
        return True

    # ---------------- 撤销 / 翻译触发（转发给编辑页）

    def push_undo(self, tab):
        if len(tab.undo_stack) >= 50:
            tab.undo_stack.pop(0)
        tab.undo_stack.append(([ln.copy() for ln in tab.lines], tab.modified))

    def undo_current(self):
        if self.current_tab and self._editor_page:
            self._editor_page.undo()

    def retranslate_current(self):
        if self._editor_page:
            self._editor_page.retranslate()

    # ---------------- 状态与后台结果

    def set_status(self, msg):
        self.status_var.set(msg)

    def set_progress(self, msg):
        self.progress_var.set(msg)

    def queue_result(self, item):
        self.result_queue.put(item)

    def _poll_results(self):
        try:
            while True:
                cb = self.result_queue.get_nowait()
                try:
                    cb()
                except Exception:
                    pass
        except queue.Empty:
            pass
        self.after(120, self._poll_results)

    def _update_modified_indicator(self):
        tab = self.tabs.get(self.current_tab)
        self.mod_var.set("● 未保存" if (tab and tab.modified) else "")
        self._refresh_tab_list()

    # ---------------- 设置 / 工具

    def open_settings(self):
        from .settings_dialog import open_settings_dialog

        def on_saved():
            self.save_settings()
            self.translator.settings = self.settings
            self._update_root_label()
            if self._plugin_page:
                self._plugin_page.refresh()
            self.set_status("设置已保存")

        open_settings_dialog(self, self.settings, on_saved=on_saved)

    def _clear_cache(self):
        self.translator.clear_cache()
        self.set_status("翻译缓存已清空")

    def _on_close(self):
        if self._any_unsaved():
            r = messagebox.askyesnocancel(
                "未保存的修改", "有标签页存在未保存的修改，全部保存吗？")
            if r is None:
                return
            if r:
                for tab in list(self.tabs.values()):
                    if tab.modified and not self.save_tab(tab):
                        return
        self.save_settings()
        self.destroy()


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()
