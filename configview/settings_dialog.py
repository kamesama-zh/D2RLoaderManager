# -*- coding: utf-8 -*-
"""设置对话框：D2RLoader 根目录 + 翻译引擎配置。"""
import os
import tkinter as tk
from tkinter import ttk, filedialog, messagebox


def open_settings_dialog(parent, settings, on_saved=None):
    """模态设置对话框。保存时写回 settings dict 并回调 on_saved。"""
    win = tk.Toplevel(parent)
    win.title("设置")
    win.transient(parent)
    win.resizable(False, False)
    frm = ttk.Frame(win, padding=16)
    frm.pack(fill="both", expand=True)
    s = settings
    row = [0]

    def add_section(title):
        ttk.Label(frm, text=title, font=("", 9, "bold")).grid(
            row=row[0], column=0, columnspan=3, sticky="w", pady=(10, 2))
        row[0] += 1

    def add_row(label, widget, browse_cmd=None):
        ttk.Label(frm, text=label, width=14, anchor="e").grid(
            row=row[0], column=0, sticky="e", padx=(0, 6), pady=2)
        widget.grid(row=row[0], column=1, sticky="we", pady=2)
        if browse_cmd:
            ttk.Button(frm, text="浏览…", width=7, command=browse_cmd).grid(
                row=row[0], column=2, padx=(4, 0), pady=2)
        row[0] += 1

    # D2RLoader 目录
    add_section("D2RLoader")
    root_var = tk.StringVar(value=s.get("d2r_root", ""))
    root_entry = ttk.Entry(frm, textvariable=root_var, width=40)

    def browse_root():
        d = filedialog.askdirectory(title="选择 D2RLoader 根目录",
                                     parent=win)
        if d:
            root_var.set(os.path.normpath(d))

    def validate_root():
        d = root_var.get().strip()
        if not d:
            return True, None  # 允许留空（只用配置编辑功能）
        missing = [x for x in ("plugins", "config")
                   if not os.path.isdir(os.path.join(d, x))]
        return not missing, missing

    add_row("根目录", root_entry, browse_root)
    hint = ttk.Label(frm, text="需包含 plugins/ 与 config/ 子目录",
                     foreground="#707070")
    hint.grid(row=row[0], column=1, sticky="w")
    row[0] += 1

    # 翻译
    add_section("翻译")
    lang_var = tk.StringVar(value=s.get("target_lang", "zh"))
    add_row("目标语言", ttk.Combobox(frm, textvariable=lang_var, width=38,
                                     state="readonly", values=["zh", "en"]))
    engine_var = tk.StringVar(value=s.get("engine", "baidu"))
    add_row("当前引擎", ttk.Combobox(frm, textvariable=engine_var, width=38,
                                     state="readonly", values=["baidu", "ai"]))

    add_section("百度翻译 API")
    baidu_vars = {}
    for label, key, show in (("APPID", "baidu_appid", ""),
                             ("密钥", "baidu_secret", "*")):
        v = tk.StringVar(value=s.get(key, ""))
        baidu_vars[key] = v
        add_row(label, ttk.Entry(frm, textvariable=v, width=40, show=show))

    add_section("AI 翻译 (OpenAI 兼容)")
    ai_vars = {}
    for label, key, show in (("Base URL", "ai_base_url", ""),
                             ("API Key", "ai_api_key", "*"),
                             ("模型名", "ai_model", "")):
        v = tk.StringVar(value=s.get(key, ""))
        ai_vars[key] = v
        add_row(label, ttk.Entry(frm, textvariable=v, width=40, show=show))

    def do_save():
        ok, missing = validate_root()
        if not ok:
            messagebox.showwarning(
                "目录无效",
                f"该目录下未找到 {' 与 '.join(missing)} 子目录，请重选。",
                parent=win)
            return
        s["d2r_root"] = root_var.get().strip()
        s["target_lang"] = lang_var.get()
        s["engine"] = engine_var.get()
        for k, v in baidu_vars.items():
            s[k] = v.get().strip()
        for k, v in ai_vars.items():
            s[k] = v.get().strip()
        if on_saved:
            on_saved()
        win.destroy()

    btns = ttk.Frame(frm)
    btns.grid(row=row[0], column=0, columnspan=3, sticky="e", pady=(14, 0))
    ttk.Button(btns, text="取消", command=win.destroy).pack(side="left", padx=4)
    ttk.Button(btns, text="保存", command=do_save).pack(side="left")

    win.grab_set()
    parent.wait_window(win)
