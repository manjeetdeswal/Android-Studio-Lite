"""Go to File (Ctrl+Shift+N), Find in Files (Ctrl+Shift+F), Replace in Files (Ctrl+Shift+R) and Rename (Shift+F6)."""

import fnmatch
import os
import re
import threading
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

import customtkinter as ctk

from .config import (BG_COLOR, BUTTON_HOVER, ERROR_TEXT, MAX_OPEN_BYTES, ON_ACCENT, PRIMARY_COLOR,
                     PRIMARY_HOVER, SCROLL_THUMB, SURFACE_COLOR, SURFACE_ELEVATED, TEXT_MUTED, TEXT_PRIMARY,
                     TEXT_SECONDARY)
from .config import BINARY_EXTS
from .highlight import CODE_KEYWORDS
from .util import FileLoadError, norm_path, read_text_file, write_text_file
from .widgets import Tooltip

DEFAULT_MASK = "*.kt, *.java, *.xml, *.kts, *.gradle, *.toml, *.properties, *.json, *.pro, *.md"
MAX_FIND_MATCHES = 3000
RENAME_EXTS = (".kt", ".kts", ".java", ".xml", ".gradle", ".pro")
IDENTIFIER_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*$")
BOX_ON, BOX_OFF = "\u2611", "\u2610"


def replace_line(rx, line, repl, regex):
    """The line with every match replaced. Plain text replacements are literal; regex ones may use \\1 groups."""
    if regex:
        return rx.sub(repl, line)
    return rx.sub(lambda m: repl, line)


def fuzzy_score(query, name):
    """Higher is better; None = no match. Prefix > substring > in-order letters (e.g. 'mact' -> MainActivity)."""
    q, n = query.lower(), name.lower()
    if not q:
        return 0
    if n.startswith(q):
        return 1000 - len(n)
    i = n.find(q)
    if i >= 0:
        return 800 - i - len(n) * 0.1
    pos, score = -1, 500
    for ch in q:
        nxt = n.find(ch, pos + 1)
        if nxt < 0:
            return None
        score -= (nxt - pos - 1) * 0.5        # gaps cost a little
        pos = nxt
    return score - len(n) * 0.1


def fuzzy_files(paths, query, root=""):
    """Best matches for query among paths. A query with / or \\ also matches folders."""
    query = query.strip()
    by_path = "/" in query or "\\" in query
    q = query.replace("\\", "/")
    scored = []
    for p in paths:
        target = os.path.relpath(p, root).replace("\\", "/") if (by_path and root) else os.path.basename(p)
        s = fuzzy_score(q, target)
        if s is not None:
            scored.append((-s, len(p), p))
    scored.sort()
    return [p for _, _, p in scored]


class SearchMixin:
    # ----- Go to File -----
    def goto_file(self):
        if not self.require_project():
            return
        win = self._dialog("Go to File", 620, 400)
        entry = ctk.CTkEntry(win, height=32, corner_radius=4, fg_color=SURFACE_COLOR, border_width=1,
                             border_color=PRIMARY_COLOR, placeholder_text="File name  (add :line to jump, e.g. Main:42)")
        entry.pack(fill="x", padx=12, pady=(12, 6))
        lb = tk.Listbox(win, bg=BG_COLOR, fg=TEXT_PRIMARY, selectbackground=PRIMARY_COLOR, selectforeground=ON_ACCENT,
                        activestyle="none", borderwidth=0, highlightthickness=0, font=self.uf(10))
        lb.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        state = {"results": [], "line": None}

        def refresh(event=None):
            if event is not None and event.keysym in ("Up", "Down", "Return", "KP_Enter", "Escape"):
                return
            q = entry.get().strip()
            m = re.match(r"^(.*?)(?::(\d+))?$", q)
            name, state["line"] = m.group(1), (int(m.group(2)) if m.group(2) else None)
            if name:
                results = fuzzy_files(self.file_index, name, self.project_path)[:80]
            else:                                   # empty: recently used files first (like Ctrl+E)
                results = [self.tabs[k].path for k in reversed(self.tab_lru)]
            state["results"] = results
            lb.delete(0, "end")
            for p in results:
                rel = os.path.relpath(os.path.dirname(p), self.project_path)
                lb.insert("end", "  %s      %s" % (os.path.basename(p), "" if rel == "." else rel))
            if results:
                lb.selection_set(0)

        def move(d):
            if not state["results"]:
                return "break"
            cur = lb.curselection()
            i = max(0, min(len(state["results"]) - 1, (cur[0] if cur else 0) + d))
            lb.selection_clear(0, "end")
            lb.selection_set(i)
            lb.see(i)
            return "break"

        def accept(event=None):
            cur = lb.curselection()
            if not state["results"]:
                return "break"
            path = state["results"][cur[0] if cur else 0]
            win.destroy()
            self.open_location(path, state["line"] or 1)
            return "break"
        entry.bind("<KeyRelease>", refresh)
        entry.bind("<Up>", lambda e: move(-1))
        entry.bind("<Down>", lambda e: move(1))
        entry.bind("<Return>", accept)
        entry.bind("<KP_Enter>", accept)
        lb.bind("<Double-1>", accept)
        lb.bind("<Return>", accept)
        win.after(200, entry.focus_set)
        refresh()
        self._goto_file_ui = (win, entry, lb, refresh, accept)      # used by tests

    # ----- Find in Files -----
    def _build_find_window(self):
        header, body = self._tool_window("find", "bottom", "Find")
        self.find_summary = tk.Label(header, text="", bg=SURFACE_COLOR, fg=TEXT_SECONDARY, font=self.uf(9))
        self.find_summary.pack(side="left", padx=4)
        self._icon_btn(header, "New search", self.find_in_files, "Find in Files (Ctrl+Shift+F)",
                       font_size=9).pack(side="right", padx=2)
        # shown while a Replace / Rename preview is in the window
        self.find_replace_bar = tk.Frame(header, bg=SURFACE_COLOR)
        self.find_apply_btn = ctk.CTkButton(self.find_replace_bar, text="Replace", width=80, height=24, corner_radius=4,
                                            fg_color=PRIMARY_COLOR, hover_color=PRIMARY_HOVER, text_color=ON_ACCENT,
                                            font=self.cf(10, "bold"), command=self.apply_find_replace)
        self.find_apply_btn.pack(side="left", padx=(0, 6))
        ctk.CTkButton(self.find_replace_bar, text="Cancel", width=64, height=24, corner_radius=4,
                      fg_color=SURFACE_ELEVATED, hover_color=BUTTON_HOVER, text_color=TEXT_PRIMARY, font=self.cf(10),
                      command=self.cancel_find_replace).pack(side="left", padx=(0, 8))
        Tooltip(self.find_apply_btn, "Untick a line (or a whole file) with Space or by clicking its \u2611")
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        self.find_tree = ttk.Treeview(body, selectmode="browse", show="tree")
        self.find_tree.grid(row=0, column=0, sticky="nsew", padx=(4, 0))
        sb = ctk.CTkScrollbar(body, command=self.find_tree.yview, fg_color=SURFACE_COLOR, button_color=SCROLL_THUMB)
        sb.grid(row=0, column=1, sticky="ns")
        self.find_tree.configure(yscrollcommand=sb.set)
        self.find_tree.tag_configure("file", foreground=TEXT_PRIMARY)
        self.find_tree.tag_configure("hit", foreground=TEXT_MUTED)
        self.find_tree.tag_configure("excluded", foreground=TEXT_SECONDARY)
        self.find_tree.bind("<Double-1>", self._open_find_hit)
        self.find_tree.bind("<Return>", self._open_find_hit)
        self.find_tree.bind("<space>", lambda e: self.toggle_find_hit(self.find_tree.focus()))
        self.find_tree.bind("<Delete>", lambda e: self.toggle_find_hit(self.find_tree.focus(), False))
        self.find_tree.bind("<Button-1>", self._find_tree_click, add="+")
        self.find_hits = {}
        self.find_lines = {}          # hit iid -> the whole line when the search ran (Replace checks it is unchanged)
        self.find_excluded = set()    # hit iids left out of Replace / Rename
        self.find_mode = None         # None, or the Replace / Rename being previewed
        self._find_gen = 0

    def replace_in_files(self):
        self.find_in_files(replace=True)

    def find_in_files(self, replace=False):
        if not self.require_project():
            return
        tab = self.current_tab()
        initial = ""
        if tab is not None:
            try:
                initial = tab.text.get("sel.first", "sel.last")
            except tk.TclError:
                initial = ""
        win = self._dialog("Replace in Files" if replace else "Find in Files", 520, 270 if replace else 230)
        frame = tk.Frame(win, bg=BG_COLOR)
        frame.pack(fill="both", expand=True, padx=16, pady=14)
        frame.grid_columnconfigure(1, weight=1)
        tk.Label(frame, text="Text", bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.uf(10)).grid(row=0, column=0, sticky="w")
        query = ctk.CTkEntry(frame, height=30, corner_radius=4, fg_color=SURFACE_COLOR, border_width=1,
                             border_color=PRIMARY_COLOR)
        query.grid(row=0, column=1, sticky="ew", pady=4, padx=(10, 0))
        if initial and "\n" not in initial:
            query.insert(0, initial)
        tk.Label(frame, text="Files", bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.uf(10)).grid(row=1, column=0, sticky="w")
        replacement = None
        if replace:
            tk.Label(frame, text="Replace", bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.uf(10)).grid(row=4, column=0,
                                                                                                  sticky="w")
            replacement = ctk.CTkEntry(frame, height=30, corner_radius=4, fg_color=SURFACE_COLOR, border_width=1,
                                       border_color=SURFACE_ELEVATED)
            replacement.grid(row=4, column=1, sticky="ew", pady=4, padx=(10, 0))
        mask = ctk.CTkEntry(frame, height=30, corner_radius=4, fg_color=SURFACE_COLOR, border_width=1,
                            border_color=SURFACE_ELEVATED)
        mask.grid(row=1, column=1, sticky="ew", pady=4, padx=(10, 0))
        mask.insert(0, self.settings.get("find_mask") or DEFAULT_MASK)
        opts = tk.Frame(frame, bg=BG_COLOR)
        opts.grid(row=2, column=1, sticky="w", padx=(10, 0), pady=4)
        case_var, regex_var, word_var = tk.BooleanVar(), tk.BooleanVar(), tk.BooleanVar()
        for text, var in (("Match case", case_var), ("Words", word_var), ("Regex", regex_var)):
            ctk.CTkCheckBox(opts, text=text, variable=var, onvalue=True, offvalue=False, checkbox_width=16,
                            checkbox_height=16, font=self.cf(10)).pack(side="left", padx=(0, 12))
        error = tk.Label(frame, text="", bg=BG_COLOR, fg=ERROR_TEXT, font=self.uf(9))
        error.grid(row=5 if replace else 3, column=1, sticky="w", padx=(10, 0))

        def go(event=None):
            text = query.get()
            if not text:
                return "break"
            try:
                rx = self._make_find_regex(text, case_var.get(), regex_var.get(), word_var.get())
                mode = None
                if replace:
                    repl = replacement.get()
                    if regex_var.get():
                        rx.sub(repl, "")              # checks \1-style group references
                        if rx.search(""):
                            raise re.error("the pattern matches empty text")
                    mode = {"kind": "replace", "repl": repl, "regex": regex_var.get(), "label": text}
            except (re.error, IndexError) as e:
                error.configure(text="Bad regex: %s" % e)
                return "break"
            self.settings["find_mask"] = mask.get().strip() or DEFAULT_MASK
            win.destroy()
            self.start_find(rx, text, self.settings["find_mask"], mode)
            return "break"
        ctk.CTkButton(win, text="Preview" if replace else "Find", width=90, height=30, corner_radius=4,
                      fg_color=PRIMARY_COLOR, hover_color=PRIMARY_HOVER, command=go).pack(side="right", padx=16,
                                                                                         pady=(0, 14))
        win.bind("<Return>", go)
        win.after(200, query.focus_set)
        self._find_ui = (win, query, mask, case_var, regex_var, word_var, go)     # used by tests
        self._replace_entry = replacement

    @staticmethod
    def _make_find_regex(text, case, regex, words):
        pattern = text if regex else re.escape(text)
        if words:
            pattern = r"\b%s\b" % pattern
        return re.compile(pattern, 0 if case else re.IGNORECASE)

    def start_find(self, rx, label, mask, mode=None):
        """Search the project in the background. mode: None for Find, or a Replace / Rename to preview."""
        self._find_gen += 1
        gen = self._find_gen
        self.find_tree.delete(*self.find_tree.get_children())
        self.find_hits, self.find_lines, self.find_excluded = {}, {}, set()
        self.find_mode = dict(mode, rx=rx) if mode else None
        if mode:
            self.find_apply_btn.configure(text="Rename" if mode["kind"] == "rename" else "Replace", state="disabled")
            self.find_replace_bar.pack(side="left", padx=(8, 0))
        else:
            self.find_replace_bar.pack_forget()
        self.find_summary.configure(text="Searching for '%s'..." % label)
        self.show_tool("find")
        patterns = [m.strip() for m in mask.split(",") if m.strip()] or ["*"]
        files = [p for p in self.file_index
                 if any(fnmatch.fnmatch(os.path.basename(p).lower(), m.lower()) for m in patterns)]
        root = self.project_path
        # files with unsaved edits are searched as they are in the editor
        buffers = {key: tab.text.get("1.0", "end-1c") for key, tab in self.tabs.items() if tab.is_modified()}

        def work():
            batch, total, nfiles, truncated = [], 0, 0, False
            for path in files:
                if gen != self._find_gen:
                    return                          # a newer search started
                if os.path.splitext(path)[1].lower() in BINARY_EXTS:
                    continue
                text = buffers.get(norm_path(path))
                if text is None:
                    try:
                        if os.path.getsize(path) > MAX_OPEN_BYTES:
                            continue
                        text = read_text_file(path)[0]
                    except (OSError, FileLoadError):
                        continue
                hits = []
                for ln, line in enumerate(text.split("\n"), 1):
                    m = rx.search(line)
                    if m:
                        hits.append((ln, m.start() + 1, line))
                if hits:
                    nfiles += 1
                    total += len(hits)
                    batch.append((path, hits))
                    if len(batch) >= 20:
                        self.call_ui(self._add_find_results, gen, batch, root)
                        batch = []
                    if total >= MAX_FIND_MATCHES:
                        truncated = True
                        break
            if batch:
                self.call_ui(self._add_find_results, gen, batch, root)
            self.call_ui(self._find_done, gen, label, total, nfiles, truncated)
        threading.Thread(target=work, daemon=True).start()

    def _add_find_results(self, gen, batch, root):
        if gen != self._find_gen:
            return
        tree = self.find_tree
        first = not tree.get_children()
        for path, hits in batch:
            rel = os.path.relpath(path, root)
            box = (BOX_ON + " ") if self.find_mode else ""
            node = tree.insert("", "end", text=" %s%s   %s  (%d)" % (box, os.path.basename(path), os.path.dirname(rel),
                                                                       len(hits)),
                               image=self.file_icon(path), open=len(self.find_hits) < 30, tags=("file",))
            self.find_hits[node] = (path, hits[0][0], hits[0][1])
            for ln, col, line in hits:
                iid = tree.insert(node, "end", text=self._hit_text(ln, line), tags=("hit",))
                self.find_hits[iid] = (path, ln, col)
                self.find_lines[iid] = line
        if first and tree.get_children():
            tree.selection_set(tree.get_children()[0])
            tree.focus(tree.get_children()[0])

    def _hit_text(self, ln, line, included=True):
        mode = self.find_mode
        if not mode:
            return "   %d:  %s" % (ln, line.strip()[:200])
        new = replace_line(mode["rx"], line, mode["repl"], mode["regex"])
        return "   %s %d:  %s    \u2192    %s" % (BOX_ON if included else BOX_OFF, ln, line.strip()[:90],
                                              new.strip()[:90])

    # ----- include / exclude hits in a Replace / Rename preview -----
    def _find_tree_click(self, event):
        if not self.find_mode:
            return None
        tree = self.find_tree
        iid = tree.identify_row(event.y)
        if not iid or tree.identify_element(event.x, event.y) != "text":
            return None
        x = event.x
        while x > 0 and tree.identify_element(x - 2, event.y) == "text":    # find where the text starts
            x -= 2
        box_width = tkfont.Font(font=self.uf(11)).measure("    " + BOX_ON + " ")
        if event.x - x <= box_width:
            tree.focus(iid)
            tree.selection_set(iid)
            self.toggle_find_hit(iid)
            return "break"
        return None

    def toggle_find_hit(self, iid, include=None):
        """Include / exclude a hit (or every hit of a file node) from the Replace."""
        if not self.find_mode or not iid:
            return "break"
        tree = self.find_tree
        hits = list(tree.get_children(iid)) or [iid]
        if include is None:
            include = any(h in self.find_excluded for h in hits)
        for h in hits:
            (self.find_excluded.discard if include else self.find_excluded.add)(h)
            path, ln, col = self.find_hits[h]
            tree.item(h, text=self._hit_text(ln, self.find_lines[h], include),
                      tags=("hit",) if include else ("excluded",))
        node = tree.parent(hits[0]) or hits[0]
        text = tree.item(node, "text")
        on = any(h not in self.find_excluded for h in tree.get_children(node))
        tree.item(node, text=" " + (BOX_ON if on else BOX_OFF) + text[2:])
        self._update_apply_button()
        return "break"

    def _update_apply_button(self):
        n = sum(1 for iid in self.find_lines if iid not in self.find_excluded)
        word = "Rename" if self.find_mode and self.find_mode["kind"] == "rename" else "Replace"
        self.find_apply_btn.configure(text="%s (%d)" % (word, n) if n else word, state="normal" if n else "disabled")

    def cancel_find_replace(self):
        self.find_mode = None
        self.find_replace_bar.pack_forget()
        self._find_gen += 1
        self.find_tree.delete(*self.find_tree.get_children())
        self.find_hits, self.find_lines, self.find_excluded = {}, {}, set()
        self.find_summary.configure(text="Replace cancelled.")

    def apply_find_replace(self):
        """Replace the ticked lines. Open files are changed in their editor (so Undo works) and saved if they had
        no unsaved edits; other files are rewritten keeping their encoding and line endings. A line that changed
        since the preview is skipped."""
        mode = self.find_mode
        if not mode:
            return
        rx, repl, regex = mode["rx"], mode["repl"], mode["regex"]
        per_file = {}
        for iid, line in self.find_lines.items():
            if iid not in self.find_excluded:
                path, ln, col = self.find_hits[iid]
                per_file.setdefault(path, []).append((ln, line))
        changed_lines, changed_files, stale, failed, left_unsaved = 0, [], 0, [], 0
        for path, lines in per_file.items():
            tab = self.tabs.get(norm_path(path))
            if tab is not None:
                was_modified = tab.is_modified()
                t = tab.text
                t.configure(autoseparators=False)
                t.edit_separator()
                n = 0
                for ln, old in lines:
                    if t.get("%d.0" % ln, "%d.end" % ln) != old:
                        stale += 1
                        continue
                    new = replace_line(rx, old, repl, regex)
                    if new != old:
                        t.delete("%d.0" % ln, "%d.end" % ln)
                        t.insert("%d.0" % ln, new)
                        n += 1
                t.edit_separator()
                t.configure(autoseparators=True)
                if n:
                    tab._on_key_release(None)
                    if not was_modified and not tab.save():
                        failed.append(path)
                    elif was_modified:
                        left_unsaved += 1
            else:
                try:
                    text, enc, nl = read_text_file(path)
                except (OSError, FileLoadError) as e:
                    failed.append("%s (%s)" % (path, e))
                    continue
                all_lines = text.split("\n")
                n = 0
                for ln, old in lines:
                    if ln > len(all_lines) or all_lines[ln - 1] != old:
                        stale += 1
                        continue
                    new = replace_line(rx, old, repl, regex)
                    if new != old:
                        all_lines[ln - 1] = new
                        n += 1
                if n:
                    try:
                        write_text_file(path, "\n".join(all_lines), enc, nl)
                    except (OSError, UnicodeEncodeError) as e:
                        failed.append("%s (%s)" % (path, e))
                        continue
            if n:
                changed_lines += n
                changed_files.append(path)
        renamed = self._rename_class_files(mode, changed_files) if mode["kind"] == "rename" else []
        self.find_mode = None
        self.find_replace_bar.pack_forget()
        self.find_tree.delete(*self.find_tree.get_children())
        self.find_hits, self.find_lines, self.find_excluded = {}, {}, set()
        summary = "%s: %d line%s in %d file%s" % (
            "Renamed" if mode["kind"] == "rename" else "Replaced", changed_lines, "" if changed_lines == 1 else "s",
            len(changed_files), "" if len(changed_files) == 1 else "s")
        if renamed:
            summary += "; file renamed to " + ", ".join(os.path.basename(p) for p in renamed)
        if stale:
            summary += "; %d line%s skipped (changed since the preview)" % (stale, "" if stale == 1 else "s")
        if left_unsaved:
            summary += "; %d open file%s left unsaved" % (left_unsaved, "" if left_unsaved == 1 else "s")
        self.find_summary.configure(text=summary)
        for f in failed:
            self.log("Could not change %s" % f, "t_error")
        self.notify(summary, "t_error" if failed else "t_ok")
        if hasattr(self, "refresh_git_soon"):
            self.refresh_git_soon()
        self.last_replace_result = {"lines": changed_lines, "files": changed_files, "stale": stale,
                                    "failed": failed, "renamed": renamed}     # used by tests

    # ----- Rename (Shift+F6) -----
    def rename_symbol(self, new_name=None):
        """Rename the identifier at the cursor in every Kotlin / Java / XML / Gradle file (whole words, matching
        case), with a preview in the Find window. A class file named after it (Foo.kt) is renamed too."""
        if not self.require_project():
            return
        tab = self.current_tab()
        if tab is None:
            self.notify("Put the cursor on a name in the editor first.", "t_warn")
            return
        t = tab.text
        try:
            old = t.get("sel.first", "sel.last").strip()
        except tk.TclError:
            old = t.get("insert wordstart", "insert wordend").strip()
            if not IDENTIFIER_RE.match(old or "-"):
                old = t.get("insert -1c wordstart", "insert -1c wordend").strip()   # cursor just after the word
        if not IDENTIFIER_RE.match(old or "-"):
            self.notify("Put the cursor on a name (class, function, variable, resource) to rename it.", "t_warn")
            return
        if new_name is None:
            new_name = self.ask_string("Rename", "Rename '%s' and its usages to:" % old)
        new_name = (new_name or "").strip()
        if not new_name or new_name == old:
            return
        if not IDENTIFIER_RE.match(new_name) or new_name in CODE_KEYWORDS.split():
            self.notify("'%s' is not a valid name." % new_name, "t_error")
            return
        rx = re.compile(r"(?<![\w$])%s(?![\w$])" % re.escape(old))
        mask = ", ".join("*" + e for e in RENAME_EXTS)
        self.start_find(rx, old, mask, {"kind": "rename", "repl": new_name, "regex": False, "label": old,
                                       "old": old, "new": new_name})

    def _rename_class_files(self, mode, changed_files):
        """Foo.kt / Foo.java whose class was renamed becomes Bar.kt / Bar.java."""
        renamed = []
        decl = re.compile(r"\b(class|interface|object)\s+%s\b" % re.escape(mode["new"]))
        for path in changed_files:
            stem, ext = os.path.splitext(os.path.basename(path))
            if stem != mode["old"] or ext.lower() not in (".kt", ".java"):
                continue
            target = os.path.join(os.path.dirname(path), mode["new"] + ext)
            if os.path.exists(target) and norm_path(target) != norm_path(path):    # (a case-only rename is fine)
                self.log("Not renaming %s: %s already exists" % (path, os.path.basename(target)), "t_warn")
                continue
            tab = self.tabs.get(norm_path(path))
            try:
                text = tab.text.get("1.0", "end-1c") if tab is not None else read_text_file(path)[0]
            except (OSError, FileLoadError):
                continue
            if not decl.search(text):
                continue
            pos = None
            if tab is not None:
                if tab.is_modified() and not tab.save():
                    continue
                pos = tab.text.index("insert")
                self.close_tab(norm_path(path))
            try:
                os.rename(path, target)
            except OSError as e:
                self.log("Could not rename %s: %s" % (path, e), "t_error")
                target = path
            else:
                renamed.append(target)
            if pos is not None:
                new_tab = self.open_file(target)
                if new_tab is not None:
                    line, col = pos.split(".")
                    new_tab.goto(int(line), int(col) + 1)
        if renamed:
            self.rebuild_file_index()
            self.refresh_tree()
        return renamed

    def _find_done(self, gen, label, total, nfiles, truncated):
        if gen == self._find_gen:
            mode = self.find_mode
            if mode:
                label = "%s \u2192 %s" % (label, mode["repl"])
            self.find_summary.configure(text="'%s': %d %s in %d file%s%s" % (
                label, total, ("line" if total == 1 else "lines") if mode else ("match" if total == 1 else "matches"),
                nfiles, "" if nfiles == 1 else "s", " (stopped at %d)" % MAX_FIND_MATCHES if truncated else ""))
            if mode:
                self._update_apply_button()

    def _open_find_hit(self, event=None):
        hit = self.find_hits.get(self.find_tree.focus())
        if hit:
            self.open_location(*hit)
            return "break"
