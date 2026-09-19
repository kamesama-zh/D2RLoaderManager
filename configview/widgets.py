# -*- coding: utf-8 -*-
"""自定义控件：iOS 风格滑块开关、颜色色块。"""
import tkinter as tk


class ToggleSwitch(tk.Canvas):
    """滑块开关。开启=蓝底滑块居右；关闭=灰底滑块居左。"""

    ON_BG = "#4C7BD9"
    OFF_BG = "#C9C8BF"

    def __init__(self, master, variable=None, command=None,
                 width=42, height=22):
        super().__init__(master, width=width, height=height,
                         highlightthickness=0)
        self._sw, self._sh = width, height
        self.variable = variable if variable is not None \
            else tk.BooleanVar(master=master)
        self.command = command
        self._ids = []
        self._draw()
        self.bind("<Button-1>", self._on_click)

    def _draw(self):
        for i in self._ids:
            self.delete(i)
        self._ids = []
        w, h = self._sw, self._sh
        r = h / 2
        on = self.variable.get()
        bg = self.ON_BG if on else self.OFF_BG
        ids = [
            self.create_oval(0, 0, h, h, fill=bg, outline=bg),
            self.create_oval(w - h, 0, w, h, fill=bg, outline=bg),
            self.create_rectangle(r, 0, w - r, h, fill=bg, outline=bg),
        ]
        knob_r = h - 6
        kx = (w - knob_r - 3) if on else 3
        ids.append(self.create_oval(kx, 3, kx + knob_r, 3 + knob_r,
                                    fill="#FFFFFF", outline="#FFFFFF"))
        self._ids = ids

    def _on_click(self, _e):
        self.set(not self.variable.get(), fire=True)

    def get(self):
        return self.variable.get()

    def set(self, value, fire=False):
        self.variable.set(bool(value))
        self._draw()
        if fire and self.command:
            self.command()

    def redraw(self):
        self._draw()


class ColorSwatch(tk.Canvas):
    """RGBA 颜色小色块，值变更时调用 update_color(r,g,b,a) 刷新。"""

    def __init__(self, master, size=18, command=None):
        super().__init__(master, width=size, height=size,
                         highlightthickness=1, highlightbackground="#B4B2A9")
        self._size = size
        self.command = command
        self._rect = self.create_rectangle(1, 1, size - 1, size - 1,
                                           fill="#CCCCCC", outline="")
        self.bind("<Button-1>", lambda e: self.command() if self.command else None)

    def update_color(self, r, g, b, a=1.0):
        """r/g/b/a 为 0~1 浮点。"""
        def byte(v):
            return max(0, min(255, round(v * 255)))
        # 透明度叠加到浅灰背景上模拟
        base = 245
        def blend(v):
            return int(base * (1 - a) + byte(v) * a)
        color = f"#{blend(r):02x}{blend(g):02x}{blend(b):02x}"
        self.itemconfigure(self._rect, fill=color)
