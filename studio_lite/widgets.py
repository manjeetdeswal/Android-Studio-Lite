"""Reusable widgets: tooltips, editor tab bar, tool-window stripes, consoles."""

import tkinter as tk

import customtkinter as ctk

from .config import (BG_COLOR, CONSOLE_COLORS, CRASH_BG, CRASH_FG, DANGER, MAX_TERMINAL_LINES, PRIMARY_COLOR,
                     SCROLL_THUMB, SCROLL_THUMB_HOVER, SELECTION, STRIPE_ACTIVE, SURFACE_COLOR,
                     SURFACE_ELEVATED, TEXT_PRIMARY, TEXT_SECONDARY, TOOLTIP_BG, UI_SCALE)
from .highlight import LOGCAT_RE


class Tooltip:
    def __init__(self, widget, text):
        self.widget, self.text, self.tip, self.job = widget, text, None, None
        widget.bind("<Enter>", self._enter, add="+")
        widget.bind("<Leave>", self._leave, add="+")
        widget.bind("<ButtonPress>", self._leave, add="+")

    def _enter(self, event=None):
        self._cancel()
        self.job = self.widget.after(600, self._show)

    def _leave(self, event=None):
        self._cancel()
        if self.tip is not None:
            self.tip.destroy()
            self.tip = None

    def _cancel(self):
        if self.job is not None:
            try:
                self.widget.after_cancel(self.job)
            except tk.TclError:
                pass
            self.job = None

    def _show(self):
        self.job = None
        if self.tip is not None or not self.widget.winfo_exists() or not self.text:
            return
        x = self.widget.winfo_rootx() + 4
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        self.tip.geometry("+%d+%d" % (x, y))
        tk.Label(self.tip, text=self.text, bg=TOOLTIP_BG, fg=TEXT_PRIMARY, padx=8, pady=3,
                 font=("TkDefaultFont", max(8, round(9 * UI_SCALE))), bd=1, relief="solid").pack()   # UI_SCALE: live


class TabBar(tk.Frame):
    """Editor tabs like Android Studio: file icon, name, close button, blue line under the active tab."""

    def __init__(self, master, ide):
        self.h = ide.px(40)
        super().__init__(master, bg=SURFACE_COLOR, height=self.h)
        self.ide = ide
        self.items = {}
        self.selected = None
        self.canvas = tk.Canvas(self, bg=SURFACE_COLOR, height=self.h, highlightthickness=0, bd=0)
        self.canvas.pack(fill="x", expand=True)
        self.inner = tk.Frame(self.canvas, bg=SURFACE_COLOR)
        self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(
            scrollregion=(0, 0, self.inner.winfo_reqwidth(), self.h)))
        self.canvas.bind("<Configure>", lambda e: self.selected and self.after(
            40, lambda: self._ensure_visible(self.selected)))
        for w in (self.canvas, self.inner):
            self._bind_wheel(w)

    def _bind_wheel(self, w):
        w.bind("<MouseWheel>", lambda e: self._scroll(-1 if e.delta > 0 else 1))
        w.bind("<Shift-MouseWheel>", lambda e: self._scroll(-1 if e.delta > 0 else 1))
        w.bind("<Button-4>", lambda e: self._scroll(-1))
        w.bind("<Button-5>", lambda e: self._scroll(1))

    def _scroll(self, direction):
        if self.inner.winfo_reqwidth() > self.canvas.winfo_width():
            self.canvas.xview_scroll(direction * 2, "units")
        return "break"

    def add(self, key, title, icon=None):
        bg = SURFACE_COLOR
        frame = tk.Frame(self.inner, bg=bg, cursor="hand2")
        row = tk.Frame(frame, bg=bg)
        row.pack(side="top")
        widgets = [frame, row]
        if icon is not None:
            icon_label = tk.Label(row, image=icon, bg=bg)
            icon_label.pack(side="left", padx=(10, 0))
            widgets.append(icon_label)
        label = tk.Label(row, text=title, bg=bg, fg=TEXT_SECONDARY, font=self.ide.uf(11), padx=6, pady=7)
        label.pack(side="left")
        close = tk.Label(row, text="✕", bg=bg, fg=TEXT_SECONDARY, font=self.ide.uf(10), padx=4)
        close.pack(side="left", padx=(0, 6))
        bar = tk.Frame(frame, bg=bg, height=2)
        bar.pack(side="bottom", fill="x")
        frame.pack(side="left")
        widgets += [label]
        for w in widgets:
            w.bind("<Button-1>", lambda e, k=key: self.ide.select_tab(k))
            w.bind("<Button-2>", lambda e, k=key: self.ide.close_tab(k))   # middle click closes
            w.bind("<Enter>", lambda e, k=key: self._hover(k, True))
            w.bind("<Leave>", lambda e, k=key: self._hover(k, False))
        close.bind("<Button-1>", lambda e, k=key: self.ide.close_tab(k))
        close.bind("<Enter>", lambda e: close.configure(fg=DANGER))
        close.bind("<Leave>", lambda e: close.configure(fg=TEXT_SECONDARY))
        for w in widgets + [close, bar]:
            self._bind_wheel(w)
        self.items[key] = {"frame": frame, "bgs": widgets + [close], "label": label, "bar": bar}

    def _hover(self, key, on):
        item = self.items.get(key)
        if item is None or key == self.selected:
            return
        for w in item["bgs"]:
            w.configure(bg=SURFACE_ELEVATED if on else SURFACE_COLOR)

    def set_title(self, key, title):
        if key in self.items:
            self.items[key]["label"].configure(text=title)

    def select(self, key):
        self.selected = key
        for k, item in self.items.items():
            active = k == key
            for w in item["bgs"]:
                w.configure(bg=SURFACE_COLOR)
            item["label"].configure(fg=TEXT_PRIMARY if active else TEXT_SECONDARY)
            item["bar"].configure(bg=PRIMARY_COLOR if active else SURFACE_COLOR)
        self.after(40, lambda: self._ensure_visible(key))

    def _ensure_visible(self, key):
        if key not in self.items:
            return
        frame = self.items[key]["frame"]
        total = max(self.inner.winfo_reqwidth(), 1)
        self.canvas.configure(scrollregion=(0, 0, total, self.h))   # may not be updated yet for a new tab
        view = self.canvas.winfo_width()
        x0, x1 = frame.winfo_x(), frame.winfo_x() + frame.winfo_width()
        left = self.canvas.canvasx(0)
        if x0 < left:
            self.canvas.xview_moveto(x0 / total)
        elif x1 > left + view:
            self.canvas.xview_moveto(max(x1 - view, 0) / total)

    def rescale(self):
        self.h = self.ide.px(40)
        self.configure(height=self.h)
        self.canvas.configure(height=self.h, scrollregion=(0, 0, self.inner.winfo_reqwidth(), self.h))

    def remove(self, key):
        item = self.items.pop(key, None)
        if item:
            item["frame"].destroy()


class ToolStripe(tk.Frame):
    """Narrow bar of tool-window buttons with rotated labels (Android Studio classic UI)."""

    def __init__(self, master, ide, side):
        super().__init__(master, bg=SURFACE_COLOR, width=ide.px(26))
        self.ide = ide
        self.angle = 90 if side == "left" else 270
        self.top = tk.Frame(self, bg=SURFACE_COLOR)
        self.top.pack(side="top", pady=(6, 0))
        self.bottom = tk.Frame(self, bg=SURFACE_COLOR)
        self.bottom.pack(side="bottom", pady=(0, 6))
        self.buttons = {}

    def add(self, key, text, group="top", tip=None):
        font = self.ide.fonts["stripe"]
        length = font.measure(text) + 22
        w = self.ide.px(24)
        c = tk.Canvas(self.top if group == "top" else self.bottom, width=w, height=length, bg=SURFACE_COLOR,
                      highlightthickness=0, bd=0, cursor="hand2")
        rect = c.create_rectangle(1, 1, w, length - 1, fill=SURFACE_COLOR, outline="")
        txt = c.create_text(w // 2, length // 2, text=text, angle=self.angle, fill=TEXT_SECONDARY, font=font)
        c.pack(pady=2)
        c.bind("<Button-1>", lambda e: self.ide.toggle_tool(key))
        c.bind("<Enter>", lambda e: self._hover(key, True))
        c.bind("<Leave>", lambda e: self._hover(key, False))
        if tip:
            Tooltip(c, tip)
        self.buttons[key] = {"canvas": c, "rect": rect, "text": txt, "active": False, "label": text}

    def rescale(self):
        w = self.ide.px(24)
        self.configure(width=self.ide.px(26))
        for b in self.buttons.values():
            length = self.ide.fonts["stripe"].measure(b["label"]) + 22
            b["canvas"].configure(width=w, height=length)
            b["canvas"].coords(b["rect"], 1, 1, w, length - 1)
            b["canvas"].coords(b["text"], w // 2, length // 2)

    def _hover(self, key, on):
        b = self.buttons[key]
        if not b["active"]:
            b["canvas"].itemconfigure(b["rect"], fill=SURFACE_ELEVATED if on else SURFACE_COLOR)

    def set_active(self, key, active):
        b = self.buttons.get(key)
        if b:
            b["active"] = active
            b["canvas"].itemconfigure(b["rect"], fill=STRIPE_ACTIVE if active else SURFACE_COLOR)
            b["canvas"].itemconfigure(b["text"], fill=TEXT_PRIMARY if active else TEXT_SECONDARY)


def logcat_tag(line):
    m = LOGCAT_RE.match(line)
    return "lv_" + m.group(1) if m else None


class Console(tk.Frame):
    """Read-only, size-capped output view (Build and Logcat windows)."""

    def __init__(self, master, font, link_parser=None, on_link=None):
        super().__init__(master, bg=BG_COLOR)
        self.link_parser = link_parser      # line -> (start, end, target...) or None
        self.on_link = on_link              # called with the parser result when a link is clicked
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.text = tk.Text(self, bg=BG_COLOR, fg=TEXT_PRIMARY, font=font, borderwidth=0, highlightthickness=0,
                            padx=10, pady=6, wrap="char", state="disabled", selectbackground=SELECTION,
                            insertbackground=TEXT_PRIMARY)
        self.text.grid(row=0, column=0, sticky="nsew")
        sb = ctk.CTkScrollbar(self, command=self.text.yview, fg_color=BG_COLOR, button_color=SCROLL_THUMB,
                              button_hover_color=SCROLL_THUMB_HOVER)
        sb.grid(row=0, column=1, sticky="ns")
        self.text.configure(yscrollcommand=sb.set)
        for tag, color in CONSOLE_COLORS.items():
            self.text.tag_configure(tag, foreground=color)
        self.text.tag_configure("crash", background=CRASH_BG, foreground=CRASH_FG)
        self.text.tag_configure("link", underline=True)
        self.text.tag_raise("link")
        self.text.tag_bind("link", "<Enter>", lambda e: self.text.configure(cursor="hand2"))
        self.text.tag_bind("link", "<Leave>", lambda e: self.text.configure(cursor="xterm"))
        self.text.tag_bind("link", "<Button-1>", self._click_link)

    def append(self, lines):
        """lines: list of (text, tag-or-None). Consecutive lines with one tag go in one insert."""
        t = self.text
        at_bottom = t.yview()[1] >= 0.999
        t.configure(state="normal")
        first_line = int(t.index("end-1c").split(".")[0])
        run_text, run_tag = [], None
        for text, tag in lines:
            if run_text and tag != run_tag:
                t.insert("end", "".join(run_text), (run_tag,) if run_tag else ())
                run_text = []
            run_tag = tag
            run_text.append(text + "\n")
        if run_text:
            t.insert("end", "".join(run_text), (run_tag,) if run_tag else ())
        if self.link_parser is not None:
            for i, (text, _) in enumerate(lines):
                hit = self.link_parser(text)
                if hit:
                    ln = first_line + i
                    t.tag_add("link", "%d.%d" % (ln, hit[0]), "%d.%d" % (ln, hit[1]))
        excess = int(t.index("end-1c").split(".")[0]) - MAX_TERMINAL_LINES
        if excess > 0:
            t.delete("1.0", "%d.0" % (excess + 1))
        t.configure(state="disabled")
        if at_bottom:         # don't yank the view if the user scrolled up to read
            t.see("end")

    def _click_link(self, event):
        idx = self.text.index("@%d,%d" % (event.x, event.y))
        line = self.text.get("%s linestart" % idx, "%s lineend" % idx)
        hit = self.link_parser(line) if self.link_parser else None
        if hit and self.on_link:
            self.on_link(hit)
        return "break"

    def clear(self):
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")

    def content(self):
        return self.text.get("1.0", "end-1c")
