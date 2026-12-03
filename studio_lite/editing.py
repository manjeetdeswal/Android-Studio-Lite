"""Editor conveniences: auto-closing pairs, bracket matching, comment toggling, duplicate/move lines,
go to line and word completion. Mixed into CodeEditorTab."""

import re
import tkinter as tk

from .config import ON_ACCENT, PRIMARY_COLOR, SURFACE_ELEVATED, TEXT_PRIMARY
from .highlight import (BRACKET_LANGS, CLOSE_BRACKETS, CODE_RE, COMPLETION_KEYWORDS, GRADLE_RE, LINE_COMMENT,
                        OPEN_BRACKETS, PREFIX_RE, match_bracket)

PAIRS = {"(": ")", "[": "]", "{": "}", '"': '"', "'": "'"}
BRACKET_SCAN = 20000          # characters scanned to find a matching bracket
COMPLETION_LIMIT = 40


class CompletionPopup:
    """Small list under the cursor. Never takes keyboard focus; the editor forwards keys to it."""

    def __init__(self, editor):
        self.ed = editor
        self.win = None
        self.lb = None
        self.items = []
        self.start = None        # text index where the word being completed starts

    def visible(self):
        return self.win is not None

    def show(self, items, start):
        t = self.ed.text
        bbox = t.bbox("insert")
        if not items or not bbox:
            self.hide()
            return
        self.items, self.start = items, start
        if self.win is None:
            self.win = tk.Toplevel(self.ed)
            self.win.wm_overrideredirect(True)
            try:
                self.win.attributes("-topmost", True)
            except tk.TclError:
                pass
            self.lb = tk.Listbox(self.win, bg=SURFACE_ELEVATED, fg=TEXT_PRIMARY, selectbackground=PRIMARY_COLOR,
                                 selectforeground=ON_ACCENT, activestyle="none", borderwidth=1, relief="solid",
                                 highlightthickness=0, font=self.ed.ide.fonts["normal"], exportselection=False)
            self.lb.pack(fill="both", expand=True)
            self.lb.bind("<ButtonRelease-1>", lambda e: self.accept())
        self.lb.delete(0, "end")
        for it in items:
            self.lb.insert("end", it)
        self.lb.configure(height=min(len(items), 8), width=max(12, max(len(i) for i in items) + 2))
        self.lb.selection_clear(0, "end")
        self.lb.selection_set(0)
        self.lb.see(0)
        x = t.winfo_rootx() + bbox[0]
        y = t.winfo_rooty() + bbox[1] + bbox[3] + 2
        self.win.geometry("+%d+%d" % (x, y))
        self.win.deiconify()
        self.win.lift()

    def move(self, delta):
        if not self.visible():
            return
        cur = self.lb.curselection()
        i = max(0, min(len(self.items) - 1, (cur[0] if cur else 0) + delta))
        self.lb.selection_clear(0, "end")
        self.lb.selection_set(i)
        self.lb.see(i)

    def accept(self):
        if not self.visible():
            return False
        cur = self.lb.curselection()
        word = self.items[cur[0] if cur else 0]
        t = self.ed.text
        t.edit_separator()
        t.delete(self.start, "insert")
        t.insert("insert", word)
        t.edit_separator()
        self.hide()
        t.focus_set()
        self.ed.changed()
        return True

    def hide(self):
        if self.win is not None:
            self.win.destroy()
        self.win = self.lb = None


class EditingMixin:
    def _bind_editing_keys(self):
        t = self.text
        for keysym in ("parenleft", "bracketleft", "braceleft", "quotedbl", "apostrophe"):
            t.bind("<%s>" % keysym, self._on_open_pair)
        for keysym in ("parenright", "bracketright", "braceright"):
            t.bind("<%s>" % keysym, self._on_close_char)
        t.bind("<BackSpace>", self._on_backspace)
        for seq in ("<Control-slash>", "<Control-KP_Divide>"):
            try:
                t.bind(seq, self.toggle_comment)
            except tk.TclError:
                pass
        t.bind("<Control-d>", self.duplicate)
        t.bind("<Control-D>", self.duplicate)
        t.bind("<Alt-Shift-Up>", lambda e: self.move_lines(-1))
        t.bind("<Alt-Shift-Down>", lambda e: self.move_lines(1))
        t.bind("<Control-g>", self.goto_line_dialog)
        t.bind("<Control-space>", lambda e: self.complete(force=True))
        t.bind("<Up>", lambda e: self._popup_key(lambda: self.completion.move(-1)))
        t.bind("<Down>", lambda e: self._popup_key(lambda: self.completion.move(1)))
        t.bind("<Prior>", lambda e: self._popup_key(lambda: self.completion.move(-8)))
        t.bind("<Next>", lambda e: self._popup_key(lambda: self.completion.move(8)))
        t.bind("<FocusOut>", lambda e: self.after(150, self._hide_popup_if_unfocused))
        t.bind("<Button-1>", lambda e: self.completion.hide(), add="+")

    # ----- auto-closing pairs -----
    def _in_string_or_comment(self, index="insert-1c"):
        tags = self.text.tag_names(index)
        return "string" in tags or "comment" in tags

    def _on_open_pair(self, event):
        if self.lang is None or not event.char:
            return None
        t, ch = self.text, event.char
        close = PAIRS.get(ch)
        if close is None:
            return None
        if t.tag_ranges("sel"):                      # wrap the selection: (selected)
            a, b = t.index("sel.first"), t.index("sel.last")
            t.edit_separator()
            t.insert(b, close)
            t.insert(a, ch)
            t.tag_remove("sel", "1.0", "end")
            t.tag_add("sel", "%s+1c" % a, "%s+1c" % b)
            t.mark_set("insert", "%s+1c" % b)
            t.edit_separator()
            self.changed()
            return "break"
        nxt, prev = t.get("insert"), t.get("insert-1c")
        if ch in "\"'":
            if nxt == ch:                            # type over the closing quote
                t.mark_set("insert", "insert+1c")
                self._update_cursor()
                return "break"
            if prev.isalnum() or prev == "\\" or (ch == "'" and self.lang not in (CODE_RE, GRADLE_RE)):
                return None                          # apostrophe in text, escaped quote...
        elif self._in_string_or_comment():
            return None
        if nxt and not (nxt.isspace() or nxt in ")]},;:"):
            return None
        t.insert("insert", ch + close)
        t.mark_set("insert", "insert-1c")
        self.changed()
        return "break"

    def _on_close_char(self, event):
        t = self.text
        if t.tag_ranges("sel"):
            return None
        if t.get("insert") == event.char:            # type over the auto-inserted closer
            t.mark_set("insert", "insert+1c")
            self._update_cursor()
            return "break"
        before = t.get("insert linestart", "insert")
        n = self.ide.settings["tab_size"]
        if event.char == "}" and before and not before.strip() and len(before) >= n:
            t.delete("insert-%dc" % n, "insert")      # closing brace on its own line: outdent it
            t.insert("insert", "}")
            self.changed()
            return "break"
        return None

    def _on_backspace(self, event):
        t = self.text
        if t.tag_ranges("sel"):
            return None
        prev, nxt = t.get("insert-1c"), t.get("insert")
        if prev in PAIRS and PAIRS[prev] == nxt and self.lang is not None:
            t.delete("insert-1c", "insert+1c")
            self.changed()
            return "break"
        before = t.get("insert linestart", "insert")
        n = self.ide.settings["tab_size"]
        if len(before) >= 2 and not before.strip(" "):   # in leading spaces: back to the previous tab stop
            k = len(before) % n or n
            t.delete("insert-%dc" % k, "insert")
            self.changed()
            return "break"
        return None

    # ----- bracket matching -----
    def _match_brackets(self):
        t = self.text
        t.tag_remove("bracket", "1.0", "end")
        if self.lang not in BRACKET_LANGS:
            return
        for idx in ("insert-1c", "insert"):
            ch = t.get(idx)
            if ch not in OPEN_BRACKETS and ch not in CLOSE_BRACKETS:
                continue
            if self._in_string_or_comment(idx):
                continue
            pos = t.index(idx)
            if ch in OPEN_BRACKETS:
                start = pos
                chunk = t.get(start, "%s+%dc" % (pos, BRACKET_SCAN))
                off = match_bracket(chunk, forward=True)
            else:
                start = t.index("%s-%dc" % (pos, BRACKET_SCAN))
                chunk = t.get(start, "%s+1c" % pos)
                off = match_bracket(chunk, forward=False)
            if off is not None:
                other = t.index("%s+%dc" % (start, off))
                t.tag_add("bracket", pos, "%s+1c" % pos)
                t.tag_add("bracket", other, "%s+1c" % other)
                return

    # ----- line operations -----
    def _line_range(self):
        cur = int(self.text.index("insert").split(".")[0])
        return self._selected_lines() or (cur, cur)

    def toggle_comment(self, event=None):
        token = LINE_COMMENT.get(self.lang)
        if not token:
            return "break"
        t = self.text
        a, b = self._line_range()
        lines = {ln: t.get("%d.0" % ln, "%d.end" % ln) for ln in range(a, b + 1)}
        nonblank = {ln: s for ln, s in lines.items() if s.strip()}
        if not nonblank:
            return "break"
        t.edit_separator()
        if isinstance(token, tuple):                 # XML: <!-- line -->
            o, c = token
            if all(s.strip().startswith(o) and s.strip().endswith(c) for s in nonblank.values()):
                for ln, s in nonblank.items():
                    i, j = s.index(o), s.rindex(c)
                    inner = s[i + len(o):j]
                    inner = inner[1:] if inner.startswith(" ") else inner
                    inner = inner[:-1] if inner.endswith(" ") else inner
                    t.delete("%d.0" % ln, "%d.end" % ln)
                    t.insert("%d.0" % ln, s[:i] + inner + s[j + len(c):])
            else:
                for ln, s in nonblank.items():
                    ind = len(s) - len(s.lstrip())
                    t.delete("%d.0" % ln, "%d.end" % ln)
                    t.insert("%d.0" % ln, "%s%s %s %s" % (s[:ind], o, s[ind:], c))
        else:
            if all(s.lstrip().startswith(token) for s in nonblank.values()):
                for ln, s in nonblank.items():
                    i = s.index(token)
                    k = len(token) + (1 if s[i + len(token):i + len(token) + 1] == " " else 0)
                    t.delete("%d.%d" % (ln, i), "%d.%d" % (ln, i + k))
            else:
                col = min(len(s) - len(s.lstrip()) for s in nonblank.values())
                for ln in nonblank:
                    t.insert("%d.%d" % (ln, col), token + " ")
        t.edit_separator()
        self.changed()
        return "break"

    def duplicate(self, event=None):
        t = self.text
        t.edit_separator()
        if t.tag_ranges("sel"):
            a, b = t.index("sel.first"), t.index("sel.last")
            chunk = t.get(a, b)
            t.insert(b, chunk)
            t.tag_remove("sel", "1.0", "end")
            t.tag_add("sel", b, "%s+%dc" % (b, len(chunk)))
            t.mark_set("insert", "%s+%dc" % (b, len(chunk)))
        else:
            line, col = t.index("insert").split(".")
            text = t.get("insert linestart", "insert lineend")
            t.insert("insert lineend", "\n" + text)
            t.mark_set("insert", "%d.%s" % (int(line) + 1, col))
        t.edit_separator()
        t.see("insert")
        self.changed()
        return "break"

    def move_lines(self, direction):
        t = self.text
        a, b = self._line_range()
        last = int(t.index("end-1c").split(".")[0])
        if (direction < 0 and a <= 1) or (direction > 0 and b >= last):
            return "break"
        had_sel = bool(t.tag_ranges("sel"))
        line, col = map(int, t.index("insert").split("."))
        block = t.get("%d.0" % a, "%d.end" % b)
        t.edit_separator()
        if direction < 0:
            other = t.get("%d.0" % (a - 1), "%d.end" % (a - 1))
            t.delete("%d.0" % (a - 1), "%d.end" % b)
            t.insert("%d.0" % (a - 1), block + "\n" + other)
        else:
            other = t.get("%d.0" % (b + 1), "%d.end" % (b + 1))
            t.delete("%d.0" % a, "%d.end" % (b + 1))
            t.insert("%d.0" % a, other + "\n" + block)
        t.edit_separator()
        a, b, line = a + direction, b + direction, line + direction
        t.tag_remove("sel", "1.0", "end")
        if had_sel:
            t.tag_add("sel", "%d.0" % a, "%d.end" % b)
        t.mark_set("insert", "%d.%d" % (line, col))
        t.see("insert")
        self.changed()
        return "break"

    # ----- go to line -----
    def goto(self, line, col=1):
        t = self.text
        total = int(t.index("end-1c").split(".")[0])
        line = max(1, min(int(line), total))
        t.mark_set("insert", "%d.%d" % (line, max(0, int(col) - 1)))
        t.tag_remove("sel", "1.0", "end")
        t.see("insert")
        t.tag_remove("goto_flash", "1.0", "end")
        t.tag_add("goto_flash", "%d.0" % line, "%d.0+1line" % line)
        self.after(900, lambda: t.winfo_exists() and t.tag_remove("goto_flash", "1.0", "end"))
        t.focus_set()
        self._update_cursor()
        self.redraw_gutter_soon()

    def goto_line_dialog(self, event=None):
        line = self.text.index("insert").split(".")[0]
        value = self.ide.ask_string("Go to Line", "Line[:column]   (current: %s)" % line)
        m = re.fullmatch(r"\s*(\d+)\s*(?:[:,]\s*(\d+))?\s*", value or "")
        if m:
            self.goto(int(m.group(1)), int(m.group(2) or 1))
        return "break"

    # ----- completion -----
    def _popup_key(self, action):
        if self.completion.visible():
            action()
            return "break"
        return None

    def _hide_popup_if_unfocused(self):
        try:
            focus = self.focus_get()
        except (KeyError, tk.TclError):
            focus = None
        if focus is not self.text:
            self.completion.hide()

    def completion_candidates(self, prefix):
        pool = set(COMPLETION_KEYWORDS.get(self.lang, ()))
        pool |= self.ide.all_words()
        low = prefix.lower()
        hits = [w for w in pool if w != prefix and w.lower().startswith(low)]
        hits.sort(key=lambda w: (not w.startswith(prefix), len(w), w.lower()))
        return hits[:COMPLETION_LIMIT]

    def complete(self, force=False):
        t = self.text
        before = t.get("insert linestart", "insert")
        m = PREFIX_RE.search(before)
        prefix = m.group(0) if m else ""
        if not force and len(prefix) < 2:
            self.completion.hide()
            return "break"
        start = "insert-%dc" % len(prefix)
        items = self.completion_candidates(prefix) if prefix or force else []
        lsp = getattr(self.ide, "lsp", None)
        if lsp is not None and lsp.handles(self):
            line, col = map(int, t.index("insert").split("."))
            lsp.complete(self, line - 1, col, lambda labels, p=prefix, s=t.index(start):
                         self._merge_lsp_items(labels, p, s))
        if items:
            self.completion.show(items, t.index(start))
        else:
            self.completion.hide()
        return "break"

    def _merge_lsp_items(self, labels, prefix, start):
        t = self.text
        if not t.winfo_exists() or t.index("insert-%dc" % len(prefix)) != start:
            return
        low = prefix.lower()
        lsp_items = [w for w in labels if w.lower().startswith(low)]
        merged = lsp_items + [w for w in (self.completion.items if self.completion.visible() else [])
                              if w not in lsp_items]
        if merged:
            self.completion.show(merged[:COMPLETION_LIMIT], start)

    def _completion_after_key(self, event):
        """Called on key release: open/refresh/close the completion list."""
        keysym = getattr(event, "keysym", "")
        if keysym in ("Up", "Down", "Prior", "Next", "Return", "KP_Enter", "Tab", "Escape", "Shift_L",
                      "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R"):
            return
        if self.lang is None:
            return
        ch = getattr(event, "char", "")
        if (ch and (ch.isalnum() or ch == "_")) or (keysym == "BackSpace" and self.completion.visible()):
            self.complete()
        else:
            self.completion.hide()
