"""The code editor (one per open file)."""

import bisect
import os
import re
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

from .config import (BG_COLOR, BUTTON_HOVER, DANGER, DANGER_HOVER, ERROR_TEXT, GIT_COLORS, IS_MAC,
                     MAX_HIGHLIGHT_CHARS, MAX_SEARCH_MARKS, SCROLL_THUMB, SCROLL_THUMB_HOVER, SURFACE_COLOR,
                     SURFACE_ELEVATED, TEXT_PRIMARY, TEXT_SECONDARY, THEMES)
from .editing import CompletionPopup, EditingMixin
from .highlight import HIGHLIGHT_TAGS, LANGS, NL_RE, WORD_RE
from . import images, templates
from .util import (read_text_file, write_text_file)


class CodeEditorTab(EditingMixin, tk.Frame):
    def __init__(self, master, ide, path, text, encoding, newline):
        super().__init__(master, highlightthickness=0, bd=0)
        self.ide = ide
        self.path = path
        self.encoding = encoding
        self.change_marks = {}      # line -> 'add' / 'mod' / 'del' (Git)
        self.newline = newline
        self.lang = LANGS.get(os.path.splitext(path)[1].lower())
        self.mtime = self.disk_mtime()
        self.theme = THEMES[ide.settings["theme"]]
        self._hl_job = None
        self._gutter_job = None
        self._modified = False
        self._match = None
        self._match_count = 0
        self._last_search = None
        self.words = set()           # identifiers in this file (for completion)
        self.diagnostics = []        # from the optional language server
        self.completion = CompletionPopup(self)

        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=1)

        self.gutter = tk.Canvas(self, width=40, highlightthickness=0, bd=0, takefocus=0)
        self.gutter.grid(row=0, column=0, sticky="ns")
        self.text = tk.Text(self, undo=True, maxundo=1000, autoseparators=True, borderwidth=0,
                            highlightthickness=0, padx=8, pady=6)
        self.text.grid(row=0, column=1, sticky="nsew")
        self.vsb = ctk.CTkScrollbar(self, orientation="vertical", command=self.text.yview)
        self.vsb.grid(row=0, column=2, sticky="ns")
        self.hsb = ctk.CTkScrollbar(self, orientation="horizontal", command=self.text.xview)
        self.text.configure(yscrollcommand=self._on_yscroll, xscrollcommand=self.hsb.set)

        self._build_find_bar()

        # Load content. edit_reset() so Ctrl+Z can't undo the file loading itself.
        self.text.insert("1.0", text)
        self.text.edit_reset()
        self.text.edit_modified(False)
        self.text.mark_set("insert", "1.0")

        self.preview = None
        if images.is_vector_file(path, text):        # vector drawable: live preview on the right
            self.preview = images.VectorPreview(self)
            self.preview.grid(row=0, column=3, rowspan=3, sticky="ns")
            self.after(100, self.preview.render)

        self.apply_settings()
        self._bind_keys()
        self.after_idle(self.highlight)

    # ----- setup -----
    def _build_find_bar(self):
        bar = ctk.CTkFrame(self, height=44, fg_color=SURFACE_ELEVATED, corner_radius=0)
        self.find_bar = bar
        self.find_entry = ctk.CTkEntry(bar, placeholder_text="Find...", width=240, fg_color=BG_COLOR,
                                       border_width=1, border_color=SURFACE_ELEVATED, corner_radius=4)
        self.find_entry.pack(side="left", padx=(10, 6), pady=7)
        self.find_entry.bind("<Return>", lambda e: self.find())
        self.find_entry.bind("<KP_Enter>", lambda e: self.find())
        self.find_entry.bind("<Shift-Return>", lambda e: self.find(backwards=True))
        self.find_entry.bind("<Escape>", self.hide_search)
        ctk.CTkButton(bar, text="\u2191", width=32, fg_color=SURFACE_COLOR, hover_color=BUTTON_HOVER,
                      command=lambda: self.find(backwards=True), corner_radius=4,
                      text_color=TEXT_PRIMARY).pack(side="left", padx=2)
        ctk.CTkButton(bar, text="\u2193", width=32, fg_color=SURFACE_COLOR, hover_color=BUTTON_HOVER,
                      command=self.find, corner_radius=4, text_color=TEXT_PRIMARY).pack(side="left", padx=2)
        self.find_label = ctk.CTkLabel(bar, text="", text_color=TEXT_SECONDARY, width=110)
        self.find_label.pack(side="left", padx=6)
        ctk.CTkButton(bar, text="Close", width=60, fg_color=DANGER, hover_color=DANGER_HOVER,
                      command=self.hide_search, corner_radius=4).pack(side="right", padx=10)

    def _bind_keys(self):
        t = self.text
        t.bind("<<Modified>>", self._on_modified)
        t.bind("<KeyRelease>", self._on_key_release)
        t.bind("<ButtonRelease-1>", lambda e: self._update_cursor())
        t.bind("<Configure>", lambda e: self.redraw_gutter_soon())
        t.bind("<Tab>", self._on_tab)
        t.bind("<Shift-Tab>", self._on_shift_tab)
        try:
            t.bind("<ISO_Left_Tab>", self._on_shift_tab)  # Shift+Tab on Linux/X11
        except tk.TclError:
            pass
        t.bind("<Return>", self._on_return)
        t.bind("<KP_Enter>", self._on_return)
        t.bind("<<Paste>>", self._paste)
        t.bind("<Control-z>", self.undo)
        for seq in ("<Control-y>", "<Control-Y>", "<Control-Z>"):   # Ctrl+Y / Ctrl+Shift+Z
            t.bind(seq, self.redo)
        t.bind("<Control-a>", self._select_all)
        t.bind("<Control-A>", self._select_all)
        t.bind("<Control-f>", self.show_search)
        t.bind("<Escape>", self._on_escape)
        t.bind("<Button-2>" if IS_MAC else "<Button-3>", self._context_menu)
        t.bind("<Command-Button-1>" if IS_MAC else "<Control-Button-1>", self.ide.goto_definition)   # Ctrl+Click
        # IDE-wide shortcuts must win over Tk's built-in Text bindings
        # (e.g. Ctrl+O would otherwise also insert a newline).
        for seq, fn in self.ide.shortcuts:
            t.bind(seq, lambda e, f=fn: (f(), "break")[1])
        self._bind_editing_keys()
        self.gutter.bind("<Button-1>", self._gutter_click)
        for w in (self.gutter,):
            w.bind("<MouseWheel>", self._gutter_wheel)
            w.bind("<Button-4>", self._gutter_wheel)
            w.bind("<Button-5>", self._gutter_wheel)

    def _context_menu(self, event):
        t = self.text
        try:
            t.index("sel.first")
        except tk.TclError:                       # no selection: put the cursor where the click was
            t.mark_set("insert", "@%d,%d" % (event.x, event.y))
            self._update_cursor()
        menu = self.ide._new_menu()
        menu.add_command(label="Cut", accelerator="Ctrl+X", command=lambda: t.event_generate("<<Cut>>"))
        menu.add_command(label="Copy", accelerator="Ctrl+C", command=lambda: t.event_generate("<<Copy>>"))
        menu.add_command(label="Paste", accelerator="Ctrl+V", command=lambda: t.event_generate("<<Paste>>"))
        menu.add_separator()
        menu.add_command(label="Go to Declaration", accelerator="Ctrl+B", command=self.ide.goto_definition)
        menu.add_command(label="Find Usages", accelerator="Alt+F7", command=lambda: self.ide.find_usages())
        menu.add_command(label="Rename...", accelerator="Shift+F6", command=self.ide.rename_symbol)
        menu.add_command(label="Find in Files...", accelerator="Ctrl+Shift+F", command=self.ide.find_in_files)
        menu.add_command(label="Replace in Files...", accelerator="Ctrl+Shift+R", command=self.ide.replace_in_files)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return "break"

    def apply_settings(self):
        s = self.ide.settings
        th = self.theme = THEMES[s["theme"]]
        fonts = self.ide.fonts
        t = self.text
        t.configure(font=fonts["normal"], wrap=s["wrap"], bg=th["bg"], fg=th["fg"],
                    insertbackground=th["cursor"], selectbackground=th["sel"], selectforeground=th["fg"],
                    inactiveselectbackground=th["sel"],
                    tabs=(fonts["normal"].measure(" " * s["tab_size"]),))
        self.configure(bg=th["bg"])
        self.gutter.configure(bg=th["gutter_bg"])
        for tag in HIGHLIGHT_TAGS:
            t.tag_configure(tag, foreground=th[tag])
        t.tag_configure("keyword", font=fonts["bold"] if th.get("kw_bold") else fonts["normal"])
        t.tag_configure("comment", font=fonts["italic"] if th.get("comment_italic") else fonts["normal"])
        t.tag_configure("cur_line", background=th["cur_line"])
        t.tag_configure("search", background=th["search"])
        t.tag_configure("search_cur", background=th["search_cur"], foreground="#000000")
        t.tag_configure("bracket", background=th.get("bracket", "#3B514D"), foreground=th["fg"])
        t.tag_configure("goto_flash", background=th.get("flash", "#3D4A2E"))
        t.tag_configure("lsp_error", underline=True, foreground=th.get("error_fg", ERROR_TEXT))
        t.tag_configure("lsp_warning", underline=True)
        t.tag_lower("cur_line")
        t.tag_lower("goto_flash")
        t.tag_raise("search")
        t.tag_raise("search_cur")
        t.tag_raise("sel")        # selection must stay visible on the current line
        for sb in (self.vsb, self.hsb):
            sb.configure(fg_color=th["bg"], button_color=SCROLL_THUMB, button_hover_color=SCROLL_THUMB_HOVER)
        if s["wrap"] == "none":
            self.hsb.grid(row=1, column=1, sticky="ew")
        else:
            self.hsb.grid_remove()
        self._update_cursor()
        self.redraw_gutter_soon()
        if getattr(self, "preview", None) is not None:
            self.preview.schedule(50)

    # ----- state -----
    def disk_mtime(self):
        try:
            return os.path.getmtime(self.path)
        except OSError:
            return None

    def is_modified(self):
        return bool(self.text.edit_modified())

    def encoding_label(self):
        return {"utf-8": "UTF-8", "utf-8-sig": "UTF-8 BOM", "latin-1": "Latin-1"}.get(self.encoding, self.encoding)

    def _on_modified(self, event=None):
        flag = self.is_modified()
        if flag != self._modified:
            self._modified = flag
            self.ide.on_tab_modified(self)

    def _on_key_release(self, event=None):
        self.schedule_highlight()
        self._update_cursor()
        self.redraw_gutter_soon()
        if event is not None:
            self._completion_after_key(event)
        lsp = getattr(self.ide, "lsp", None)
        if lsp is not None and lsp.handles(self):
            lsp.schedule_change(self)
        if getattr(self.ide, "git_root", None) and event is not None:
            self.ide.schedule_change_marks(self)
        if self.preview is not None:
            self.preview.schedule()

    def _on_escape(self, event=None):
        if self.completion.visible():
            self.completion.hide()
            return "break"
        return self.hide_search()

    def destroy(self):
        for job in (self._hl_job, self._gutter_job):
            if job is not None:
                try:
                    self.after_cancel(job)
                except tk.TclError:
                    pass
        self.completion.hide()
        super().destroy()

    def changed(self, delay=300):
        self.schedule_highlight(delay)
        self._update_cursor()
        self.redraw_gutter_soon()

    def _update_cursor(self):
        t = self.text
        t.tag_remove("cur_line", "1.0", "end")
        t.tag_add("cur_line", "insert linestart", "insert lineend+1c")
        self._match_brackets()
        if self.diagnostics:
            self._show_diagnostic_at_cursor()
        if self.ide.current_tab() is self:
            line, col = t.index("insert").split(".")
            self.ide.show_cursor_status(self, int(line), int(col) + 1)

    # ----- language server diagnostics -----
    def set_diagnostics(self, diagnostics):
        t = self.text
        t.tag_remove("lsp_error", "1.0", "end")
        t.tag_remove("lsp_warning", "1.0", "end")
        self.diagnostics = []
        for d in diagnostics:
            try:
                s, e = d["range"]["start"], d["range"]["end"]
                a, b = "%d.%d" % (s["line"] + 1, s["character"]), "%d.%d" % (e["line"] + 1, e["character"])
            except (KeyError, TypeError):
                continue
            if t.compare(b, "<=", a):
                b = "%s+1c" % a
            tag = "lsp_error" if d.get("severity", 1) == 1 else "lsp_warning"
            t.tag_add(tag, a, b)
            self.diagnostics.append((t.index(a), t.index(b), tag, d.get("message", "")))
        self.redraw_gutter_soon()

    def _show_diagnostic_at_cursor(self):
        t = self.text
        for a, b, tag, msg in self.diagnostics:
            if t.compare(a, "<=", "insert") and t.compare("insert", "<=", b):
                self.ide.notify(msg, "t_error" if tag == "lsp_error" else "t_warn")
                return

    # ----- line numbers (only visible lines are drawn; works with word wrap) -----
    def _on_yscroll(self, first, last):
        self.vsb.set(first, last)
        # Tk also calls this when text is inserted without scrolling; only a real scroll closes the popup
        if self.completion.visible() and first != getattr(self, "_last_yview", first):
            self.completion.hide()
        self._last_yview = first
        self.redraw_gutter()

    def redraw_gutter_soon(self):
        if self._gutter_job is None:
            self._gutter_job = self.after_idle(self.redraw_gutter)

    def redraw_gutter(self):
        self._gutter_job = None
        c, t = self.gutter, self.text
        if not c.winfo_exists():
            return
        c.delete("all")
        font = self.ide.fonts["normal"]
        total = int(t.index("end-1c").split(".")[0])
        width = font.measure("9" * max(3, len(str(total)))) + 18
        if int(c.cget("width")) != width:
            c.configure(width=width)
        current = int(t.index("insert").split(".")[0])
        marks = self.change_marks
        bar = max(3, self.ide.px(3))
        colors = {"add": GIT_COLORS["git_a"], "mod": GIT_COLORS["git_m"], "del": GIT_COLORS["git_d"]}
        offset = t.winfo_rooty() - c.winfo_rooty()
        first = int(t.index("@0,0").split(".")[0])
        last = int(t.index("@0,%d" % t.winfo_height()).split(".")[0])
        th = self.theme
        for ln in range(first, min(last, total) + 1):
            info = t.dlineinfo("%d.0" % ln)
            if info:
                c.create_text(width - 8, info[1] + offset, anchor="ne", text=str(ln), font=font,
                              fill=th["gutter_cur"] if ln == current else th["gutter_fg"])
                mark = marks.get(ln)
                if mark in ("add", "mod"):            # Git: changed since the last commit
                    y = info[1] + offset
                    c.create_rectangle(1, y, bar, y + info[3], fill=colors[mark], outline="", tags=("mark",))
                elif mark == "del":
                    y = info[1] + offset + (info[3] if ln > 1 else 0)
                    c.create_polygon(1, y - bar, bar + 3, y, 1, y + bar, fill=colors["del"], outline="",
                                     tags=("mark",))

    def set_change_marks(self, marks):
        self.change_marks = marks
        self.redraw_gutter_soon()

    def _gutter_click(self, event):
        """Click on a change marker: show what changed (diff with the last commit)."""
        if event.x > self.ide.px(8) or not self.change_marks:
            return None
        ln = int(self.text.index("@0,%d" % max(event.y - (self.text.winfo_rooty() - self.gutter.winfo_rooty()), 0))
                 .split(".")[0])
        if any(self.change_marks.get(n) for n in (ln, ln + 1)):
            self.ide.show_diff(self.path, ln)
            return "break"
        return None

    def _gutter_wheel(self, event):
        if getattr(event, "num", None) == 4:
            step = -3
        elif getattr(event, "num", None) == 5:
            step = 3
        else:
            step = -3 if event.delta > 0 else 3
        self.text.yview_scroll(step, "units")
        return "break"

    # ----- syntax highlighting -----
    def schedule_highlight(self, delay=300):
        if self._hl_job is not None:
            self.after_cancel(self._hl_job)
        self._hl_job = self.after(delay, self.highlight)

    def highlight(self):
        self._hl_job = None
        t = self.text
        try:
            if not t.winfo_exists():
                return
        except tk.TclError:          # the IDE is closing
            return
        for tag in HIGHLIGHT_TAGS:
            t.tag_remove(tag, "1.0", "end")
        if self.lang is None:
            return
        content = t.get("1.0", "end-1c")
        if len(content) > MAX_HIGHLIGHT_CHARS:
            return
        self.words = set(WORD_RE.findall(content))
        starts = [0]
        starts.extend(m.end() for m in NL_RE.finditer(content))

        def index(offset):
            ln = bisect.bisect_right(starts, offset) - 1
            return "%d.%d" % (ln + 1, offset - starts[ln])

        ranges = {tag: [] for tag in HIGHLIGHT_TAGS}
        for m in self.lang.finditer(content):
            if m.lastgroup and m.end() > m.start():
                ranges[m.lastgroup] += (index(m.start()), index(m.end()))
        for tag, idx in ranges.items():      # one Tcl call per ~1000 ranges, not one per token
            for i in range(0, len(idx), 2000):
                t.tag_add(tag, *idx[i:i + 2000])

    # ----- editing helpers -----
    def _selected_lines(self):
        try:
            first = self.text.index("sel.first")
            last = self.text.index("sel.last")
        except tk.TclError:
            return None
        a, b = int(first.split(".")[0]), int(last.split(".")[0])
        if last.endswith(".0") and b > a:
            b -= 1
        return a, b

    def _on_tab(self, event=None):
        if self.completion.accept():
            return "break"
        if self.expand_template():
            return "break"
        t, n = self.text, self.ide.settings["tab_size"]
        lines = self._selected_lines()
        t.edit_separator()
        if lines and lines[0] != lines[1]:
            for ln in range(lines[0], lines[1] + 1):
                t.insert("%d.0" % ln, " " * n)
        else:
            if lines:
                t.delete("sel.first", "sel.last")
            col = int(t.index("insert").split(".")[1])
            t.insert("insert", " " * (n - col % n))
        t.edit_separator()
        self.changed()
        return "break"

    def expand_template(self):
        """Tab after an abbreviation like logd / toast / comp: insert the live template. True if it did."""
        t = self.text
        if t.tag_ranges("sel"):
            return False
        before = t.get("insert linestart", "insert")
        m = re.search(r"(?<![\w.$])([a-z]+)$", before)
        if not m:
            return False
        line_text = t.get("insert linestart", "insert lineend")
        indent = re.match(r"[ \t]*", line_text).group(0)
        result = templates.expand(self.path, m.group(1), indent)
        if not result:
            return False
        body, cursor, imports = result
        t.configure(autoseparators=False)
        t.edit_separator()
        start = "insert -%dc" % len(m.group(1))
        t.mark_set("tpl_start", start)
        t.mark_gravity("tpl_start", "left")
        t.delete(start, "insert")
        t.insert("tpl_start", body)
        content = t.get("1.0", "end-1c")
        new_imports = templates.missing_imports(content, imports, java=self.path.lower().endswith(".java"))
        if new_imports:
            after = templates.import_insert_line(content)
            block = "\n".join(new_imports) + "\n"
            if after and not any(l.strip().startswith("import ") for l in content.split("\n")[:after]):
                block = "\n" + block                      # blank line after 'package ...'
            t.insert("%d.0" % (after + 1), block)
        t.mark_set("insert", "tpl_start + %dc" % cursor)
        t.mark_unset("tpl_start")
        t.edit_separator()
        t.configure(autoseparators=True)
        t.see("insert")
        self.changed(0)
        return True

    def _on_shift_tab(self, event=None):
        t, n = self.text, self.ide.settings["tab_size"]
        cur = int(t.index("insert").split(".")[0])
        a, b = self._selected_lines() or (cur, cur)
        t.edit_separator()
        for ln in range(a, b + 1):
            line = t.get("%d.0" % ln, "%d.end" % ln)
            k = min(n, len(line) - len(line.lstrip(" ")))
            if k == 0 and line.startswith("\t"):
                k = 1
            if k:
                t.delete("%d.0" % ln, "%d.%d" % (ln, k))
        t.edit_separator()
        self.changed()
        return "break"

    def _on_return(self, event=None):
        if self.completion.accept():
            return "break"
        t, n = self.text, self.ide.settings["tab_size"]
        t.edit_separator()
        if t.tag_ranges("sel"):
            t.delete("sel.first", "sel.last")
        before = t.get("insert linestart", "insert")
        after = t.get("insert", "insert lineend")
        indent = re.match(r"[ \t]*", before).group(0)
        opens = before.rstrip().endswith(("{", "(", "["))
        if opens:
            indent += " " * n
        t.insert("insert", "\n" + indent)
        if opens and after.lstrip().startswith(("}", ")", "]")):
            base = indent[:-n]
            t.insert("insert", "\n" + base)
            t.mark_set("insert", "insert-%dc" % (len(base) + 1))
        t.see("insert")
        self.changed()
        return "break"

    def _paste(self, event=None):
        # Tk on Linux doesn't replace the selection when pasting; do it consistently everywhere.
        try:
            data = self.text.clipboard_get()
        except tk.TclError:
            return "break"
        t = self.text
        t.edit_separator()
        if t.tag_ranges("sel"):
            t.mark_set("insert", "sel.first")
            t.delete("sel.first", "sel.last")
        t.insert("insert", data.replace("\r\n", "\n"))
        t.edit_separator()
        t.see("insert")
        self.changed()
        return "break"

    def undo(self, event=None):
        try:
            self.text.edit_undo()
        except tk.TclError:
            pass
        self.changed(100)
        return "break"

    def redo(self, event=None):
        try:
            self.text.edit_redo()
        except tk.TclError:
            pass
        self.changed(100)
        return "break"

    def _select_all(self, event=None):
        self.text.tag_add("sel", "1.0", "end-1c")
        self.text.mark_set("insert", "end-1c")
        return "break"

    # ----- find -----
    def show_search(self, event=None):
        self.find_bar.grid(row=2, column=0, columnspan=3, sticky="ew")
        try:
            sel = self.text.get("sel.first", "sel.last")
        except tk.TclError:
            sel = ""
        if sel and "\n" not in sel:
            self.find_entry.delete(0, "end")
            self.find_entry.insert(0, sel)
        self.find_entry.focus_set()
        self.find_entry.select_range(0, "end")
        return "break"

    def hide_search(self, event=None):
        self.find_bar.grid_remove()
        self.text.tag_remove("search", "1.0", "end")
        self.text.tag_remove("search_cur", "1.0", "end")
        self.find_label.configure(text="")
        self._last_search = None
        self.text.focus_set()
        return "break"

    def find(self, backwards=False):
        t = self.text
        target = self.find_entry.get()
        t.tag_remove("search", "1.0", "end")
        t.tag_remove("search_cur", "1.0", "end")
        if not target:
            self.find_label.configure(text="")
            return
        if target != self._last_search:
            self._last_search, self._match = target, None
        # mark all matches (positions can change while editing, so always recount)
        count, start = 0, "1.0"
        while count < MAX_SEARCH_MARKS:
            pos = t.search(target, start, stopindex="end", nocase=True)
            if not pos:
                break
            end = "%s+%dc" % (pos, len(target))
            t.tag_add("search", pos, end)
            start, count = end, count + 1
        if count == 0:
            self.find_label.configure(text="No matches")
            self._match = None
            return
        # next / previous match; Tk wraps around automatically without a stopindex
        if backwards:
            pos = t.search(target, self._match or "insert", backwards=True, nocase=True)
        else:
            pos = t.search(target, "%s+1c" % self._match if self._match else "insert", nocase=True)
        if pos:
            self._match = pos
            t.tag_add("search_cur", pos, "%s+%dc" % (pos, len(target)))
            t.mark_set("insert", pos)
            t.see(pos)
            self._update_cursor()
        self.find_label.configure(text="%d%s match%s" % (count, "+" if count >= MAX_SEARCH_MARKS else "",
                                                           "" if count == 1 else "es"))

    # ----- load / save -----
    def save(self):
        disk = self.disk_mtime()
        if disk is not None and self.mtime is not None and disk != self.mtime:
            if not messagebox.askyesno(
                    "File changed on disk",
                    "%s was changed by another program since you opened it.\n\n"
                    "Overwrite it with your version?" % os.path.basename(self.path), parent=self):
                return False
        content = self.text.get("1.0", "end-1c")
        try:
            write_text_file(self.path, content, self.encoding, self.newline)
        except UnicodeEncodeError:
            self.encoding = "utf-8"   # Latin-1 file got characters Latin-1 can't hold
            try:
                write_text_file(self.path, content, self.encoding, self.newline)
            except OSError as e:
                self.ide.log("Could not save %s: %s" % (self.path, e), "t_error")
                return False
            self.ide.log("%s saved as UTF-8 (it contained characters Latin-1 can't store)."
                         % os.path.basename(self.path), "t_warn")
        except OSError as e:
            self.ide.log("Could not save %s: %s" % (self.path, e), "t_error")
            return False
        self.mtime = self.disk_mtime()
        self.text.edit_modified(False)
        lsp = getattr(self.ide, "lsp", None)
        if lsp is not None:
            lsp.did_save(self)
        if hasattr(self.ide, "refresh_git_soon"):
            self.ide.refresh_git_soon()
        if hasattr(self.ide, "index_file"):
            self.ide.index_file(self.path, content)
        self.ide.notify("Saved %s" % os.path.basename(self.path))
        return True

    def reload(self):
        text, self.encoding, self.newline = read_text_file(self.path)
        t = self.text
        pos, top = t.index("insert"), t.yview()[0]
        t.delete("1.0", "end")
        t.insert("1.0", text)
        t.edit_reset()
        t.edit_modified(False)
        t.mark_set("insert", pos)
        t.yview_moveto(top)
        self.mtime = self.disk_mtime()
        self.changed(0)
