"""Go to File (Ctrl+Shift+N) and Find in Files (Ctrl+Shift+F)."""

import fnmatch
import os
import re
import threading
import tkinter as tk
from tkinter import ttk

import customtkinter as ctk

from .config import (BG_COLOR, MAX_OPEN_BYTES, PRIMARY_COLOR, PRIMARY_HOVER, SURFACE_COLOR, SURFACE_ELEVATED,
                     TEXT_PRIMARY, TEXT_SECONDARY)
from .config import BINARY_EXTS

DEFAULT_MASK = "*.kt, *.java, *.xml, *.kts, *.gradle, *.toml, *.properties, *.json, *.pro, *.md"
MAX_FIND_MATCHES = 3000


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
        lb = tk.Listbox(win, bg=BG_COLOR, fg=TEXT_PRIMARY, selectbackground=PRIMARY_COLOR, selectforeground="#FFFFFF",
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
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        self.find_tree = ttk.Treeview(body, selectmode="browse", show="tree")
        self.find_tree.grid(row=0, column=0, sticky="nsew", padx=(4, 0))
        sb = ctk.CTkScrollbar(body, command=self.find_tree.yview, fg_color=SURFACE_COLOR, button_color="#4E5157")
        sb.grid(row=0, column=1, sticky="ns")
        self.find_tree.configure(yscrollcommand=sb.set)
        self.find_tree.tag_configure("file", foreground=TEXT_PRIMARY)
        self.find_tree.tag_configure("hit", foreground="#C9CCD1")
        self.find_tree.bind("<Double-1>", self._open_find_hit)
        self.find_tree.bind("<Return>", self._open_find_hit)
        self.find_hits = {}
        self._find_gen = 0

    def find_in_files(self):
        if not self.require_project():
            return
        tab = self.current_tab()
        initial = ""
        if tab is not None:
            try:
                initial = tab.text.get("sel.first", "sel.last")
            except tk.TclError:
                initial = ""
        win = self._dialog("Find in Files", 520, 230)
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
        mask = ctk.CTkEntry(frame, height=30, corner_radius=4, fg_color=SURFACE_COLOR, border_width=1,
                            border_color=SURFACE_ELEVATED)
        mask.grid(row=1, column=1, sticky="ew", pady=4, padx=(10, 0))
        mask.insert(0, self.settings.get("find_mask") or DEFAULT_MASK)
        opts = tk.Frame(frame, bg=BG_COLOR)
        opts.grid(row=2, column=1, sticky="w", padx=(10, 0), pady=4)
        case_var, regex_var, word_var = tk.BooleanVar(), tk.BooleanVar(), tk.BooleanVar()
        for text, var in (("Match case", case_var), ("Words", word_var), ("Regex", regex_var)):
            ctk.CTkCheckBox(opts, text=text, variable=var, onvalue=True, offvalue=False, checkbox_width=16,
                            checkbox_height=16, font=self.uf(10)).pack(side="left", padx=(0, 12))
        error = tk.Label(frame, text="", bg=BG_COLOR, fg="#F75464", font=self.uf(9))
        error.grid(row=3, column=1, sticky="w", padx=(10, 0))

        def go(event=None):
            text = query.get()
            if not text:
                return "break"
            try:
                rx = self._make_find_regex(text, case_var.get(), regex_var.get(), word_var.get())
            except re.error as e:
                error.configure(text="Bad regex: %s" % e)
                return "break"
            self.settings["find_mask"] = mask.get().strip() or DEFAULT_MASK
            win.destroy()
            self.start_find(rx, text, self.settings["find_mask"])
            return "break"
        ctk.CTkButton(win, text="Find", width=90, height=30, corner_radius=4, fg_color=PRIMARY_COLOR,
                      hover_color=PRIMARY_HOVER, command=go).pack(side="right", padx=16, pady=(0, 14))
        win.bind("<Return>", go)
        win.after(200, query.focus_set)
        self._find_ui = (win, query, mask, case_var, regex_var, word_var, go)     # used by tests

    @staticmethod
    def _make_find_regex(text, case, regex, words):
        pattern = text if regex else re.escape(text)
        if words:
            pattern = r"\b%s\b" % pattern
        return re.compile(pattern, 0 if case else re.IGNORECASE)

    def start_find(self, rx, label, mask):
        self._find_gen += 1
        gen = self._find_gen
        self.find_tree.delete(*self.find_tree.get_children())
        self.find_hits = {}
        self.find_summary.configure(text="Searching for '%s'..." % label)
        self.show_tool("find")
        patterns = [m.strip() for m in mask.split(",") if m.strip()] or ["*"]
        files = [p for p in self.file_index
                 if any(fnmatch.fnmatch(os.path.basename(p).lower(), m.lower()) for m in patterns)]
        root = self.project_path

        def work():
            batch, total, nfiles, truncated = [], 0, 0, False
            for path in files:
                if gen != self._find_gen:
                    return                          # a newer search started
                if os.path.splitext(path)[1].lower() in BINARY_EXTS:
                    continue
                try:
                    if os.path.getsize(path) > MAX_OPEN_BYTES:
                        continue
                    with open(path, "rb") as f:
                        raw = f.read()
                except OSError:
                    continue
                if b"\x00" in raw[:8192]:
                    continue
                text = raw.decode("utf-8", errors="replace")
                hits = []
                for ln, line in enumerate(text.splitlines(), 1):
                    m = rx.search(line)
                    if m:
                        hits.append((ln, m.start() + 1, line.strip()[:200]))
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
            node = tree.insert("", "end", text=" %s   %s  (%d)" % (os.path.basename(path), os.path.dirname(rel),
                                                                     len(hits)),
                               image=self.file_icon(path), open=len(self.find_hits) < 30, tags=("file",))
            self.find_hits[node] = (path, hits[0][0], hits[0][1])
            for ln, col, line in hits:
                iid = tree.insert(node, "end", text="   %d:  %s" % (ln, line), tags=("hit",))
                self.find_hits[iid] = (path, ln, col)
        if first and tree.get_children():
            tree.selection_set(tree.get_children()[0])

    def _find_done(self, gen, label, total, nfiles, truncated):
        if gen == self._find_gen:
            self.find_summary.configure(text="'%s': %d match%s in %d file%s%s" % (
                label, total, "" if total == 1 else "es", nfiles, "" if nfiles == 1 else "s",
                " (stopped at %d)" % MAX_FIND_MATCHES if truncated else ""))

    def _open_find_hit(self, event=None):
        hit = self.find_hits.get(self.find_tree.focus())
        if hit:
            self.open_location(*hit)
            return "break"
