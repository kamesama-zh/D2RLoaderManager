# -*- coding: utf-8 -*-
"""配置编辑页：分组卡片流、智能控件、翻译、写回、搜索、弹窗编辑、撤销。"""
import os
import threading
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, colorchooser, simpledialog

from . import config_model as cm
from .widgets import ToggleSwitch, ColorSwatch
from .translator import EngineError

CARD_BG = "#FFFFFF"
CARD_BG_OFF = "#EFEDE6"
FG_MAIN = "#2C2C2A"
FG_SUB = "#707070"
FG_TRANS = "#185FA5"
FG_ERR = "#D00000"
FG_WARN = "#B07800"


def _fmt_float(v, decimals):
    return f"{round(v, decimals):.{decimals}f}"


class EditorPage(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        self.tab = None
        self.row_widgets = []
        self.group_rows = []       # {key, header, arrow, entry_idxs, add}
        self.collapsed = {}
        self._translations = {}
        self._build_toolbar()
        self._build_canvas()

    # ---------------- 构建

    def _build_toolbar(self):
        bar = ttk.Frame(self, padding=(8, 6))
        bar.pack(fill="x")
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._apply_filter())
        ttk.Entry(bar, textvariable=self.search_var, width=26).pack(side="left")
        ttk.Button(bar, text="保存", command=self._save).pack(side="left", padx=4)
        ttk.Button(bar, text="撤销", command=self.undo).pack(side="left")
        ttk.Button(bar, text="另存为…", command=self._save_as).pack(side="left")
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=8)
        ttk.Button(bar, text="翻译全部", command=self.retranslate).pack(side="left")
        ttk.Button(bar, text="写回全部", command=self._writeback_all).pack(side="left")
        ttk.Label(bar, text="Ctrl+Z 撤销 · F5 重译",
                  foreground=FG_SUB).pack(side="right")

    def _build_canvas(self):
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

    def _wheel(self, e):
        self.canvas.yview_scroll(-1 * (e.delta // 120), "units")

    # ---------------- 渲染

    def render_tab(self, tab):
        self.tab = tab
        for c in self.inner.winfo_children():
            c.destroy()
        self.row_widgets = []
        self.group_rows = []
        if tab is None:
            ttk.Label(self.inner, text="（未打开文件）\n从左侧“插件管理”点配置，"
                      "或 Ctrl+O 打开文件", foreground=FG_SUB,
                      justify="center", padding=20).grid(row=0, column=0)
            return
        lines = tab.lines
        row = [0]
        group = {"key": "(顶部)", "start": None, "entries": [], "started": False}

        def close_group():
            if not group["started"]:
                return
            gkey = group["key"]
            header = group.get("header")
            add = tk.Frame(self.inner, bg="#F1EFE8")
            add.grid(row=row[0], column=0, sticky="ew", padx=6, pady=(2, 2))
            btn = ttk.Button(add, text="＋ 在此组新增选项",
                             command=lambda gk=gkey: self._dialog_new_entry(gk))
            btn.pack()
            self.group_rows.append({"key": gkey, "header": header,
                                    "arrow": group.get("arrow"),
                                    "entry_idxs": list(group["entries"]),
                                    "add": add})
            group["entries"] = []
            group["started"] = False

        for idx, ln in enumerate(lines):
            if ln.kind == "section":
                close_group()
                group["key"] = ln.raw.strip() or "(顶部)"
                group["start"] = idx
                group["started"] = True
                row[0] = self._render_group_header(group, row[0])
            elif ln.kind == "entry":
                if not group["started"]:
                    group["started"] = True
                    row[0] = self._render_group_header(group, row[0])
                self._current_group_key = group["key"]
                comment = cm.entry_comment(lines, idx)
                self._render_entry(idx, ln, comment, row)
                row[0] += 1
                group["entries"].append(idx)
        close_group()
        self._start_translation()
        self._apply_filter()

    def _render_group_header(self, group, row):
        header = tk.Frame(self.inner, bg="#F1EFE8", cursor="hand2")
        header.grid(row=row, column=0, sticky="ew", padx=6, pady=(8, 2))
        arrow = tk.Label(header, text="▼", bg="#F1EFE8", fg=FG_MAIN,
                         font=("", 9))
        arrow.pack(side="left")
        count = self._group_entry_count(group)
        name = tk.Label(header, text=f"{group['key']}  ({count})",
                        bg="#F1EFE8", fg=FG_MAIN, font=("", 10, "bold"))
        name.pack(side="left", padx=4)

        def toggle_group(_e=None, gk=group["key"]):
            self.collapsed[gk] = not self.collapsed.get(gk, False)
            self._apply_filter()

        for w in (header, arrow, name):
            w.bind("<Button-1>", toggle_group)
        group["header"] = header
        group["arrow"] = arrow
        return row + 1

    def _group_entry_count(self, group):
        lines = self.tab.lines
        count = 0
        if group["start"] is None:
            for ln in lines:
                if ln.kind == "section":
                    break
                if ln.kind == "entry":
                    count += 1
            return count
        for i in range(group["start"] + 1, len(lines)):
            if lines[i].kind == "section":
                break
            if lines[i].kind == "entry":
                count += 1
        return count

    def _render_entry(self, idx, ln, comment, row):
        card = tk.Frame(self.inner, bg=CARD_BG,
                        highlightthickness=1, highlightbackground="#D9D7CD")
        card.grid(row=row[0], column=0, sticky="ew", padx=6, pady=3)
        card.columnconfigure(0, weight=1)
        top = tk.Frame(card, bg=CARD_BG)
        top.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 0))
        top.columnconfigure(0, weight=1)

        widgets = {"line_idx": idx, "card": card,
                   "group": self._current_group_key, "comment": comment,
                   "key": ln.key, "vtype": ln.vtype}

        if comment:
            cframe = tk.Frame(top, bg=CARD_BG)
            cframe.grid(row=0, column=0, sticky="w")
            cframe.columnconfigure(0, weight=1)
            clabel = tk.Label(cframe, text="💬 " + comment, bg=CARD_BG,
                              fg=FG_SUB, justify="left", wraplength=620,
                              anchor="w")
            clabel.grid(row=0, column=0, sticky="w")
            tbtn = tk.Label(cframe, text="译", bg=CARD_BG, fg=FG_TRANS,
                            cursor="hand2", font=("", 9))
            tbtn.grid(row=0, column=1, padx=(6, 0))
            tbtn.bind("<Button-1>", lambda e, i=idx: self._translate_row(i))
            widgets["comment_label"] = clabel
        trans_lbl = tk.Label(top, text="", bg=CARD_BG, fg=FG_TRANS,
                             justify="left", wraplength=620, anchor="w")
        trans_lbl.grid(row=1, column=0, sticky="w")
        widgets["trans_label"] = trans_lbl

        mid = tk.Frame(card, bg=CARD_BG)
        mid.grid(row=1, column=0, sticky="ew", padx=10, pady=(4, 8))
        mid.columnconfigure(0, weight=1)
        key_label = tk.Label(mid, text=ln.key, bg=CARD_BG, fg=FG_MAIN,
                             font=("Consolas", 10, "bold"), anchor="w")
        key_label.grid(row=0, column=0, sticky="w")
        key_trans = tk.Label(mid, text="", bg=CARD_BG, fg=FG_TRANS, anchor="w")
        key_trans.grid(row=0, column=1, sticky="w", padx=(10, 0))
        widgets["key_label"] = key_label
        widgets["key_trans"] = key_trans

        ops = tk.Frame(mid, bg=CARD_BG)
        ops.grid(row=0, column=2, sticky="e")
        wb = tk.Label(ops, text="写回", bg=CARD_BG, fg=FG_TRANS,
                      cursor="hand2", font=("", 9))
        wb.pack(side="left", padx=(0, 8))
        wb.bind("<Button-1>", lambda e, i=idx: self._writeback_row(i))
        more = tk.Label(ops, text="⋯", bg=CARD_BG, fg=FG_SUB,
                        cursor="hand2", font=("", 10))
        more.pack(side="left")
        more.bind("<Button-1>", lambda e, i=idx, w=more: self._popup_ops(i, w))

        ctrl = self._make_control(mid, idx, ln, widgets)
        ctrl.grid(row=0, column=3, sticky="e", padx=(14, 0))
        widgets["ctrl"] = ctrl
        self.row_widgets.append(widgets)
        self._apply_card_state(widgets)

    _current_group_key = "(顶部)"

    # ---------------- 控件

    def _make_control(self, parent, idx, ln, widgets):
        if ln.vtype == "bool":
            words = cm.BOOL_KV if ln.fmt == "kv" else cm.BOOL_TOML

            def on_toggle():
                self.app.push_undo(self.tab)
                ln.value = "true" if widgets["switch"].get() else "false"
                self._mark_modified()
                self._apply_card_state(widgets)

            sw = ToggleSwitch(parent, command=on_toggle)
            sw.set(str(ln.value).strip().lower() in words)
            widgets["switch"] = sw
            return sw
        if ln.vtype == "array":
            return self._make_array_control(parent, idx, ln, widgets)
        is_num = ln.vtype == "number"
        entry = tk.Entry(parent, width=14 if is_num else 30,
                         justify="right" if is_num else "left", fg=FG_MAIN,
                         font=("Consolas", 10), bg="#FFFFFF",
                         highlightthickness=1, highlightbackground="#C9C8BF")
        entry.insert(0, ln.value)
        if is_num:
            comment = cm.entry_comment(self.tab.lines, idx)
            rng = cm.extract_range(comment)
            if rng:
                hint = tk.Label(parent, text=f"范围 {rng[0]:g}~{rng[1]:g}",
                                bg=CARD_BG, fg=FG_SUB, font=("", 8))
                hint.grid(row=0, column=4, sticky="e", padx=(8, 0))
                widgets["range"] = rng
        state = {"pushed": False}

        def on_focus_in(_e):
            state["pushed"] = False

        def on_change(_e):
            if not state["pushed"]:
                self.app.push_undo(self.tab)
                state["pushed"] = True
            val = entry.get().strip()
            fg = FG_MAIN
            if is_num:
                ok = bool(cm.NUM_RE.match(val)) if val else False
                warn = False
                if ok and widgets.get("range"):
                    lo, hi = widgets["range"]
                    try:
                        v = float(val)
                        warn = v < lo or v > hi
                    except ValueError:
                        warn = False
                fg = FG_ERR if not ok else (FG_WARN if warn else FG_MAIN)
            entry.configure(fg=fg)
            ln.value = entry.get()
            self._mark_modified()

        entry.bind("<FocusIn>", on_focus_in)
        entry.bind("<KeyRelease>", on_change)
        widgets["entry"] = entry
        return entry

    def _make_array_control(self, parent, idx, ln, widgets):
        frame = tk.Frame(parent, bg=CARD_BG)
        entries = []
        n = len(ln.items)
        labels = ["R", "G", "B", "A"] if n == 4 else \
            [str(i + 1) for i in range(n)]
        numeric = all(cm.NUM_RE.match(t) for t in ln.items) if ln.items else False

        def bind_item(e, i):
            state = {"pushed": False}

            def focus_in(_):
                state["pushed"] = False

            def change(_):
                if not state["pushed"]:
                    self.app.push_undo(self.tab)
                    state["pushed"] = True
                ln.items[i] = e.get()
                if numeric and not cm.NUM_RE.match(e.get().strip()):
                    e.configure(fg=FG_ERR)
                else:
                    e.configure(fg=FG_MAIN)
                self._update_swatch(widgets, ln)
                self._mark_modified()

            e.bind("<FocusIn>", focus_in)
            e.bind("<KeyRelease>", change)

        for i, tok in enumerate(ln.items):
            tk.Label(frame, text=labels[i], bg=CARD_BG, fg=FG_SUB,
                     font=("", 8)).grid(row=0, column=i * 2)
            e = tk.Entry(frame, width=7, justify="right", fg=FG_MAIN,
                         font=("Consolas", 9), bg="#FFFFFF",
                         highlightthickness=1, highlightbackground="#C9C8BF")
            e.insert(0, tok)
            e.grid(row=0, column=i * 2 + 1, padx=(0, 6))
            bind_item(e, i)
            entries.append(e)

        if n in (3, 4):
            sw = ColorSwatch(frame, command=lambda: self._pick_color(widgets, ln))
            sw.grid(row=0, column=n * 2, padx=(4, 0))
            widgets["swatch"] = sw
            self._update_swatch(widgets, ln)
        widgets["array_entries"] = entries
        widgets["array_numeric"] = numeric
        return frame

    def _update_swatch(self, widgets, ln):
        sw = widgets.get("swatch")
        if not sw:
            return
        try:
            vals = [float(x) for x in ln.items]
        except (ValueError, TypeError):
            return
        if len(vals) in (3, 4) and all(0.0 <= v <= 1.0 for v in vals[:3]):
            a = vals[3] if len(vals) == 4 else 1.0
            sw.update_color(vals[0], vals[1], vals[2], a)

    def _pick_color(self, widgets, ln):
        try:
            cur = [int(float(x) * 255) for x in ln.items[:3]] \
                if len(ln.items) >= 3 else None
        except ValueError:
            cur = None
        result = colorchooser.askcolor(color=cur, parent=self, title="选择颜色")
        if not result or not result[0]:
            return
        r, g, b = result[0]
        entries = widgets["array_entries"]
        for i, v in enumerate((r, g, b)):
            if i < len(entries):
                entries[i].delete(0, "end")
                entries[i].insert(0, _fmt_float(v / 255.0, 3))
                entries[i].configure(fg=FG_MAIN)
                ln.items[i] = entries[i].get()
        self._update_swatch(widgets, ln)
        self._mark_modified()

    def _apply_card_state(self, widgets):
        """布尔卡片亮/灰。"""
        ln = self.tab.lines[widgets["line_idx"]]
        on = ln.vtype == "bool" and str(ln.value).strip().lower() in \
            ("true", "yes", "on")
        bg = CARD_BG if (ln.vtype != "bool" or on) else CARD_BG_OFF
        self._recolor(widgets["card"], bg)
        if ln.vtype == "bool":
            widgets["key_label"].configure(fg=FG_MAIN if on else "#9A988F")
            widgets["key_trans"].configure(fg=FG_TRANS if on else "#A9A7AE")
            widgets["trans_label"].configure(fg=FG_TRANS if on else "#A9A7AE")
        if widgets.get("switch"):
            widgets["switch"].redraw()

    def _recolor(self, w, bg):
        try:
            if isinstance(w, (tk.Frame, tk.Label)):
                w.configure(bg=bg)
        except tk.TclError:
            pass
        if isinstance(w, tk.Frame):
            for c in w.winfo_children():
                self._recolor(c, bg)

    # ---------------- 值回收 / 保存 / 撤销

    def collect_values(self):
        valid = True
        for widgets in self.row_widgets:
            ln = self.tab.lines[widgets["line_idx"]]
            if ln.vtype == "bool":
                if widgets.get("switch"):
                    ln.value = "true" if widgets["switch"].get() else "false"
            elif ln.vtype == "array":
                for i, e in enumerate(widgets["array_entries"]):
                    ln.items[i] = e.get()
                    if widgets.get("array_numeric") and \
                            not cm.NUM_RE.match(e.get().strip()):
                        valid = False
                        e.configure(fg=FG_ERR)
            elif widgets.get("entry"):
                ln.value = widgets["entry"].get()
                if widgets["vtype"] == "number" and \
                        not cm.NUM_RE.match(widgets["entry"].get().strip()):
                    valid = False
                    widgets["entry"].configure(fg=FG_ERR)
        return valid

    def _mark_modified(self):
        if self.tab and not self.tab.modified:
            self.tab.modified = True
        self.app._update_modified_indicator()

    def _save(self):
        if self.tab:
            self.app.save_tab(self.tab)

    def _save_as(self):
        if not self.tab:
            return
        path = filedialog.asksaveasfilename(
            title="另存为", defaultextension=".toml",
            filetypes=[("TOML", "*.toml"), ("配置文件", "*.config *.ini *.cfg"),
                       ("所有文件", "*.*")])
        if not path:
            return
        self.tab.path = os.path.normpath(path)
        self.app.save_tab(self.tab)

    def undo(self):
        if not self.tab or not self.tab.undo_stack:
            self.app.set_status("没有可撤销的操作")
            return
        snapshot, modified = self.tab.undo_stack.pop()
        self.tab.lines = snapshot
        self.tab.modified = modified
        self.render_tab(self.tab)
        self.app._update_modified_indicator()
        self.app.set_status("已撤销")

    # ---------------- 搜索过滤

    def _apply_filter(self):
        q = self.search_var.get().strip().lower()
        visible_by_group = {}
        for widgets in self.row_widgets:
            match = True
            if q:
                ln = self.tab.lines[widgets["line_idx"]] if self.tab else None
                val_text = ""
                if ln is not None:
                    val_text = ln.value if ln.vtype != "array" else \
                        " ".join(ln.items)
                texts = [widgets["key"], widgets.get("comment", ""),
                         widgets.get("key_trans_text", ""),
                         self._translations.get(widgets.get("comment", ""), "")]
                match = any(q in t.lower() for t in texts if t) or \
                    q in val_text.lower()
            collapsed = self.collapsed.get(widgets["group"], False)
            if match and not collapsed:
                widgets["card"].grid()
            else:
                widgets["card"].grid_remove()
            if match:
                visible_by_group[widgets["group"]] = \
                    visible_by_group.get(widgets["group"], 0) + 1
        for gr in self.group_rows:
            has = visible_by_group.get(gr["key"], 0) > 0
            if has:
                gr["header"].grid()
                gr["add"].grid()
            else:
                gr["header"].grid_remove()
                gr["add"].grid_remove()
            if gr.get("arrow"):
                gr["arrow"].configure(text="▶" if self.collapsed.get(
                    gr["key"], False) else "▼")

    # ---------------- 翻译

    def _gather_texts(self):
        texts = []
        for widgets in self.row_widgets:
            if widgets.get("comment"):
                texts.append(widgets["comment"])
            texts.append(widgets["key"])
        return texts

    def _start_translation(self):
        if not self.tab:
            return
        texts = self._gather_texts()
        if not texts:
            return
        engine = self.app.settings.get("engine", "baidu")
        target = self.app.settings.get("target_lang", "zh")
        cached = {}
        for t in texts:
            hit = self.app.translator.cached(engine, target, t)
            if hit is not None:
                cached[t] = hit
        if cached:
            self._apply_translations(cached)
        if len(cached) == len(set(texts)):
            return
        self.app.set_progress("翻译中…")

        def on_progress(done, total):
            self.app.queue_result(
                lambda d=done, t=total: self.app.set_progress(
                    f"翻译中 {d}/{t}"))

        def worker():
            try:
                results = self.app.translator.translate_batch(
                    texts, engine=engine, target=target,
                    on_progress=on_progress)
            except EngineError as e:
                msg = str(e)

                def fail():
                    self.app.set_progress("")
                    self.app.set_status(f"翻译不可用：{msg}")
                self.app.queue_result(fail)
                return

            def done():
                self.app.set_progress("")
                self._apply_translations(results)
            self.app.queue_result(done)

        threading.Thread(target=worker, daemon=True).start()

    def retranslate(self):
        if self.tab:
            self._start_translation()
            self.app.set_status("已重新发起翻译")

    def _translate_row(self, idx):
        for widgets in self.row_widgets:
            if widgets["line_idx"] == idx:
                texts = []
                if widgets.get("comment"):
                    texts.append(widgets["comment"])
                texts.append(widgets["key"])
                engine = self.app.settings.get("engine", "baidu")
                target = self.app.settings.get("target_lang", "zh")

                def worker():
                    try:
                        results = self.app.translator.translate_batch(
                            texts, engine=engine, target=target)
                    except EngineError as e:
                        self.app.queue_result(
                            lambda: messagebox.showinfo("翻译失败", str(e)))
                        return
                    self.app.queue_result(
                        lambda: self._apply_translations(results))
                threading.Thread(target=worker, daemon=True).start()
                break

    def _apply_translations(self, results):
        self._translations.update({k: v for k, v in results.items() if v})
        for widgets in self.row_widgets:
            comment = widgets.get("comment")
            if comment and results.get(comment):
                widgets["trans_label"].configure(text="→ " + results[comment])
            if results.get(widgets["key"]):
                widgets["key_trans"].configure(text=results[widgets["key"]])
                widgets["key_trans_text"] = results[widgets["key"]]

    # ---------------- 写回

    def _writeback_row(self, idx):
        if not self.tab:
            return
        if cm.has_key_comment(self.tab.lines, idx):
            self.app.set_status("该项已有翻译注释，跳过")
            return
        key = self.tab.lines[idx].key
        trans = self._translations.get(key)
        if trans:
            self._do_writeback(idx, trans)
            return
        engine = self.app.settings.get("engine", "baidu")
        target = self.app.settings.get("target_lang", "zh")

        def worker():
            try:
                t = self.app.translator.translate_one(key)
            except EngineError as e:
                self.app.queue_result(
                    lambda: messagebox.showwarning(
                        "写回失败", f"翻译不可用：{e}"))
                return

            def apply():
                self._translations[key] = t
                self._do_writeback(idx, t)
            self.app.queue_result(apply)
        threading.Thread(target=worker, daemon=True).start()

    def _do_writeback(self, idx, trans):
        self.app.push_undo(self.tab)
        cm.insert_key_comment(self.tab.lines, idx, trans)
        self.tab.modified = True
        self.render_tab(self.tab)
        self.app._update_modified_indicator()
        self.app.set_status(f"已写回: {self.tab.lines[idx + 1].key}")

    def _writeback_all(self):
        if not self.tab:
            return
        lines = self.tab.lines
        targets = []
        for i, ln in enumerate(lines):
            if ln.kind == "entry" and not cm.has_key_comment(lines, i):
                trans = self._translations.get(ln.key)
                if trans:
                    targets.append((i, trans))
        if not targets:
            messagebox.showinfo(
                "写回全部", "没有可写回的翻译（可能均已有翻译注释，"
                "或翻译尚未完成）。")
            return
        self.app.push_undo(self.tab)
        for offset, (i, trans) in enumerate(targets):
            cm.insert_key_comment(lines, i + offset, trans)
        self.tab.modified = True
        self.render_tab(self.tab)
        self.app._update_modified_indicator()
        self.app.set_status(f"已写回 {len(targets)} 项")

    # ---------------- 弹窗操作

    def _popup_ops(self, idx, anchor):
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="编辑选项名",
                         command=lambda: self._dialog_edit_key(idx))
        menu.add_command(label="编辑注释",
                         command=lambda: self._dialog_edit_comment(idx))
        menu.add_separator()
        menu.add_command(label="删除选项",
                         command=lambda: self._dialog_delete(idx))
        menu.tk_popup(anchor.winfo_rootx(), anchor.winfo_rooty() + 20)

    def _group_insert_index(self, group_key):
        lines = self.tab.lines
        if group_key == "(顶部)":
            for i, ln in enumerate(lines):
                if ln.kind == "section":
                    for j in range(i - 1, -1, -1):
                        if lines[j].kind == "entry":
                            return j + 1
                    return i
            for j in range(len(lines) - 1, -1, -1):
                if lines[j].kind == "entry":
                    return j + 1
            return len(lines)
        start = None
        for i, ln in enumerate(lines):
            if ln.kind == "section" and \
                    (ln.raw.strip() or "(顶部)") == group_key:
                start = i
                break
        if start is None:
            return len(lines)
        for j in range(start + 1, len(lines)):
            if lines[j].kind == "section":
                end = j
                break
        else:
            end = len(lines)
        for j in range(end - 1, start, -1):
            if lines[j].kind == "entry":
                return j + 1
        return start + 1

    def _dialog_new_entry(self, group_key):
        win = tk.Toplevel(self)
        win.title("新增选项")
        win.transient(self)
        frm = ttk.Frame(win, padding=14)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, text=f"添加到 {group_key}").grid(
            columnspan=2, sticky="w", pady=(0, 8))
        key_var = tk.StringVar()
        type_var = tk.StringVar(value="bool")
        value_var = tk.StringVar(value="true")
        rows = [("选项名", ttk.Entry(frm, textvariable=key_var, width=32)),
                ("类型", ttk.Combobox(frm, textvariable=type_var, width=30,
                                     state="readonly",
                                     values=["bool", "number", "string"])),
                ("初值", ttk.Entry(frm, textvariable=value_var, width=32))]
        for i, (label, w) in enumerate(rows, 1):
            ttk.Label(frm, text=label, width=8, anchor="e").grid(
                row=i, column=0, sticky="e", padx=(0, 6), pady=2)
            w.grid(row=i, column=1, sticky="w", pady=2)
        ttk.Label(frm, text="注释(可选)").grid(row=4, column=0, sticky="ne",
                                               padx=(0, 6), pady=2)
        text = tk.Text(frm, width=34, height=3)
        text.grid(row=4, column=1, sticky="w", pady=2)

        def do_add():
            key = key_var.get().strip()
            if not key or "=" in key or key.startswith("#"):
                messagebox.showwarning(
                    "无效", "选项名不能为空且不能包含 = 或 #", parent=win)
                return
            val = value_var.get().strip()
            vtype = type_var.get()
            if vtype == "bool" and val.lower() not in cm.BOOL_TOML:
                val = "true"
            if vtype == "number" and not cm.NUM_RE.match(val):
                messagebox.showwarning("无效", "数值型初值必须是数字",
                                       parent=win)
                return
            comment = text.get("1.0", "end").strip() or None
            insert_at = self._group_insert_index(group_key)
            self.app.push_undo(self.tab)
            cm.insert_entry(self.tab.lines, insert_at, key, val,
                            self.tab.meta["fmt"], comment=comment)
            self.tab.modified = True
            self.render_tab(self.tab)
            self.app._update_modified_indicator()
            win.destroy()

        btns = ttk.Frame(frm)
        btns.grid(row=5, column=0, columnspan=2, sticky="e", pady=(10, 0))
        ttk.Button(btns, text="取消", command=win.destroy).pack(side="left",
                                                                padx=4)
        ttk.Button(btns, text="添加", command=do_add).pack(side="left")
        win.grab_set()

    def _dialog_edit_key(self, idx):
        ln = self.tab.lines[idx]
        new = simpledialog.askstring("编辑选项名", "新的选项名：",
                                     initialvalue=ln.key, parent=self)
        if new is None:
            return
        new = new.strip()
        if not new or "=" in new or new.startswith("#"):
            messagebox.showwarning("无效", "选项名不能为空且不能包含 = 或 #")
            return
        self.app.push_undo(self.tab)
        ln.key = new
        self.tab.modified = True
        self.render_tab(self.tab)
        self.app._update_modified_indicator()

    def _dialog_edit_comment(self, idx):
        lines = self.tab.lines
        start, end = cm.comment_block_range(lines, idx)
        current = "\n".join(lines[i].raw.strip().lstrip("#;").strip()
                            for i in range(start, end))
        win = tk.Toplevel(self)
        win.title("编辑注释")
        win.transient(self)
        frm = ttk.Frame(win, padding=14)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, text=f"{lines[idx].key} 的注释（多行）").pack(anchor="w")
        text = tk.Text(frm, width=52, height=6)
        text.pack(pady=6)
        text.insert("1.0", current)

        def do_save():
            content = text.get("1.0", "end").strip()
            self.app.push_undo(self.tab)
            fmt = self.tab.meta["fmt"]
            for _ in range(end - start):
                del lines[start]
            if content:
                for line_text in content.splitlines():
                    lines.insert(start, cm.make_comment_line(line_text, fmt))
            self.tab.modified = True
            self.render_tab(self.tab)
            self.app._update_modified_indicator()
            win.destroy()

        btns = ttk.Frame(frm)
        btns.pack(anchor="e")
        ttk.Button(btns, text="取消", command=win.destroy).pack(side="left",
                                                                padx=4)
        ttk.Button(btns, text="保存", command=do_save).pack(side="left")
        win.grab_set()

    def _dialog_delete(self, idx):
        ln = self.tab.lines[idx]
        if not messagebox.askyesno("删除选项",
                                   f"确定删除 {ln.key} = {ln.value} ？"):
            return
        self.app.push_undo(self.tab)
        cm.delete_entry(self.tab.lines, idx)
        self.tab.modified = True
        self.render_tab(self.tab)
        self.app._update_modified_indicator()
