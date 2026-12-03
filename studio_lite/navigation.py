"""Go to Definition (Ctrl+B / Ctrl+Click), Find Usages (Alt+F7), File Structure (Ctrl+F12) and Back / Forward
(Ctrl+Alt+Left / Right), from a small index of the project's declarations. No language server needed."""

import os
import re
import threading
import tkinter as tk

import customtkinter as ctk

from .config import (BG_COLOR, MAX_OPEN_BYTES, ON_ACCENT, PRIMARY_COLOR, SURFACE_COLOR, TEXT_PRIMARY,
                     TEXT_SECONDARY)
from .highlight import CODE_KEYWORDS
from .util import FileLoadError, norm_path, read_text_file

KT_MODIFIERS = (r"(?:(?:public|private|internal|protected|open|abstract|sealed|data|enum|annotation|inner|value|"
                r"inline|override|suspend|operator|infix|tailrec|external|const|lateinit|expect|actual|final|"
                r"@\w+(?:\([^)]*\))?)\s+)*")
KT_DECL = re.compile(r"^\s*" + KT_MODIFIERS +
                     r"(class|interface|object|fun interface|fun|val|var|typealias)\s+"
                     r"(?:<[^>]*>\s*)?(?:[\w<>?, ]+\.)?`?([A-Za-z_]\w*)`?")
JAVA_TYPE = re.compile(r"^\s*(?:(?:public|private|protected|static|final|abstract|sealed|non-sealed|strictfp|"
                       r"@\w+(?:\([^)]*\))?)\s+)*(class|interface|enum|record|@interface)\s+(\w+)")
JAVA_METHOD = re.compile(r"^\s*(?:(?:public|private|protected|static|final|abstract|synchronized|native|default|"
                         r"@\w+(?:\([^)]*\))?)\s+)*(?:<[^>]*>\s*)?[\w.\[\]<>?, ]+\s+(\w+)\s*\([^;]*$")
JAVA_FIELD = re.compile(r"^\s*(?:public|private|protected|static|final)\s+(?:(?:public|private|protected|static|"
                        r"final|volatile|transient)\s+)*[\w.\[\]<>?, ]+\s+(\w+)\s*(?:=|;)")
JAVA_NOT_METHODS = {"if", "for", "while", "switch", "return", "new", "else", "catch", "throw", "synchronized",
                    "super", "this"}
RES_VALUE = re.compile(r'<(string|color|dimen|style|bool|integer|array|string-array|integer-array|plurals|attr|'
                       r'declare-styleable|item|drawable|fraction)\b[^>]*?\bname\s*=\s*"([^"]+)"')
RES_ITEM_TYPE = re.compile(r'\btype\s*=\s*"(\w+)"')
RES_ID = re.compile(r'@\+id/(\w+)')
RES_FILE_TYPES = ("layout", "drawable", "mipmap", "menu", "xml", "raw", "font", "anim", "animator",
                  "navigation", "color", "transition", "interpolator")
KEYWORDS = set(CODE_KEYWORDS.split())
CODE_EXTS = (".kt", ".kts", ".java")
IDENT = re.compile(r"[A-Za-z_][\w$]*")


def declarations(text, ext):
    """[(name, kind, line, col)] declared in a Kotlin / Java source text."""
    out = []
    java = ext == ".java"
    for ln, line in enumerate(text.split("\n"), 1):
        if len(line) > 400 or line.lstrip().startswith(("//", "*", "/*", "import ", "package ")):
            continue
        if java:
            m = JAVA_TYPE.match(line)
            if m:
                out.append((m.group(2), m.group(1).lstrip("@"), ln, m.start(2) + 1))
                continue
            m = JAVA_METHOD.match(line)
            if m and m.group(1) not in JAVA_NOT_METHODS and "=" not in line.split("(")[0]:
                out.append((m.group(1), "method", ln, m.start(1) + 1))
                continue
            m = JAVA_FIELD.match(line)
            if m:
                out.append((m.group(1), "field", ln, m.start(1) + 1))
        else:
            m = KT_DECL.match(line)
            if m and m.group(2) not in KEYWORDS:
                kind = "interface" if m.group(1) == "fun interface" else m.group(1)
                out.append((m.group(2), kind, ln, m.start(2) + 1))
    return out


def resource_entries(path, text):
    """[((type, name), line, col)] declared by a res/ XML file."""
    out = []
    folder = os.path.basename(os.path.dirname(path))
    rtype = folder.split("-")[0]
    if rtype == "values":
        for ln, line in enumerate(text.split("\n"), 1):
            for m in RES_VALUE.finditer(line):
                kind = m.group(1)
                if kind == "item":
                    t = RES_ITEM_TYPE.search(line)
                    kind = t.group(1) if t else "item"
                kind = {"string-array": "array", "integer-array": "array", "declare-styleable": "styleable"}.get(
                    kind, kind)
                out.append(((kind, m.group(2)), ln, m.start(2) + 1))
    elif rtype in RES_FILE_TYPES:
        out.append(((rtype, os.path.splitext(os.path.basename(path))[0]), 1, 1))
    for ln, line in enumerate(text.split("\n"), 1):
        for m in RES_ID.finditer(line):
            out.append((("id", m.group(1)), ln, m.start(1) + 1))
    return out


def is_res_file(path):
    parts = norm_path(path).replace("\\", "/").split("/")
    return "res" in parts[:-2] and path.lower().endswith((".xml", ".png", ".webp", ".jpg", ".9.png", ".ttf", ".otf"))


def build_index(paths, read=None):
    """{'symbols': {name: [(path, line, col, kind)]}, 'res': {(type, name): [(path, line, col)]}}"""
    symbols, res = {}, {}
    for path in paths:
        ext = os.path.splitext(path)[1].lower()
        if ext not in CODE_EXTS and not is_res_file(path):
            continue
        if ext not in CODE_EXTS and ext != ".xml":      # images / fonts: the file is the resource
            for key, ln, col in resource_entries(path, ""):
                res.setdefault(key, []).append((path, ln, col))
            continue
        try:
            if os.path.getsize(path) > MAX_OPEN_BYTES:
                continue
            text = read(path) if read else read_text_file(path)[0]
        except (OSError, FileLoadError):
            continue
        if text is None:
            continue
        if ext in CODE_EXTS:
            for name, kind, ln, col in declarations(text, ext):
                symbols.setdefault(name, []).append((path, ln, col, kind))
        else:
            for key, ln, col in resource_entries(path, text):
                res.setdefault(key, []).append((path, ln, col))
    return {"symbols": symbols, "res": res}


def word_at(text_widget, index="insert"):
    """(word, start index, end index) of the identifier at an index, or (None, None, None)."""
    line = text_widget.get("%s linestart" % index, "%s lineend" % index)
    col = int(text_widget.index(index).split(".")[1])
    for m in IDENT.finditer(line):
        if m.start() <= col <= m.end():
            ln = text_widget.index(index).split(".")[0]
            return m.group(0), "%s.%d" % (ln, m.start()), "%s.%d" % (ln, m.end())
    return None, None, None


def resource_ref(line, start, end):
    """('string', 'app_name') if the word spanning line[start:end] is an R.string.x or @string/x reference."""
    before = line[:start]
    m = re.search(r"\bR\.(\w+)\.$", before) or re.search(r"@(?:\+)?(\w+)/$", before)
    if m:
        return m.group(1), line[start:end]
    return None


class NavigationMixin:
    # ----- index -----
    def rebuild_symbol_index(self):
        paths = list(getattr(self, "file_index", []))
        root = self.project_path
        self._symbol_gen = getattr(self, "_symbol_gen", 0) + 1
        gen = self._symbol_gen

        def work():
            index = build_index(paths)
            self.call_ui(self._set_symbol_index, gen, root, index)
        threading.Thread(target=work, daemon=True).start()

    def _set_symbol_index(self, gen, root, index):
        if gen == self._symbol_gen and root == self.project_path:
            self.symbol_index = index

    def index_file(self, path, text=None):
        """Re-index one file (after saving it)."""
        index = getattr(self, "symbol_index", None)
        if index is None:
            return
        key = norm_path(path)
        for table in (index["symbols"], index["res"]):
            for name in list(table):
                table[name] = [e for e in table[name] if norm_path(e[0]) != key]
                if not table[name]:
                    del table[name]
        part = build_index([path], read=(lambda p: text) if text is not None else None)
        for table in ("symbols", "res"):
            for name, entries in part[table].items():
                index[table].setdefault(name, []).extend(entries)

    # ----- history -----
    def _push_location(self):
        tab = self.current_tab()
        if tab is None:
            return
        back = self.__dict__.setdefault("nav_back", [])
        here = (tab.path, tab.text.index("insert"))
        if not back or back[-1] != here:
            back.append(here)
            del back[:-50]
        self.nav_forward = []

    def _jump(self, path, line, col):
        self._push_location()
        self.open_location(path, line, col)

    def navigate_back(self):
        self._navigate(self.__dict__.setdefault("nav_back", []), self.__dict__.setdefault("nav_forward", []))

    def navigate_forward(self):
        self._navigate(self.__dict__.setdefault("nav_forward", []), self.__dict__.setdefault("nav_back", []))

    def _navigate(self, source, target):
        tab = self.current_tab()
        while source:
            path, index = source.pop()
            if os.path.isfile(path):
                if tab is not None:
                    target.append((tab.path, tab.text.index("insert")))
                new = self.open_file(path)
                if new is not None:
                    new.text.mark_set("insert", index)
                    new.text.see("insert")
                    new._update_cursor()
                return

    # ----- Go to Definition -----
    def goto_definition(self, event=None):
        tab = self.current_tab()
        if tab is None:
            return "break"
        if event is not None and getattr(event, "x", None) is not None and event.widget is tab.text:
            tab.text.mark_set("insert", "@%d,%d" % (event.x, event.y))
        word, start, end = word_at(tab.text)
        if not word:
            self.notify("Put the cursor on a name to go to its declaration.", "t_warn")
            return "break"
        line = tab.text.get("insert linestart", "insert lineend")
        s_col, e_col = int(start.split(".")[1]), int(end.split(".")[1])
        index = getattr(self, "symbol_index", None) or build_index(list(getattr(self, "file_index", [])))
        self.symbol_index = index
        targets = []
        ref = resource_ref(line, s_col, e_col)
        if ref:
            targets = [(p, ln, col, ref[0]) for p, ln, col in index["res"].get(ref, [])]
            if not targets:
                self.notify("No resource %s/%s found in the project." % ref, "t_warn")
                return "break"
        else:
            # (in XML, android:name=".MainActivity" or <com.example.MyView>: the word is the class name)
            if word in KEYWORDS:
                return "break"
            targets = list(index["symbols"].get(word, []))
            here = norm_path(tab.path)
            cur_line = int(tab.text.index("insert").split(".")[0])
            on_declaration = [t for t in targets if norm_path(t[0]) == here and t[1] == cur_line]
            if on_declaration:
                return self.find_usages(word)          # like Android Studio: Ctrl+B on a declaration
            if not targets:
                local = [(tab.path, ln, col, kind) for name, kind, ln, col in
                         declarations(tab.text.get("1.0", "end-1c"), os.path.splitext(tab.path)[1].lower())
                         if name == word]
                targets = local
            if not targets:
                self.notify("No declaration of '%s' in this project (it may come from a library)." % word, "t_warn")
                return "break"
            same_file = [t for t in targets if norm_path(t[0]) == here]
            if same_file and len(targets) > 1:
                targets = same_file
        if len(targets) == 1:
            path, ln, col = targets[0][:3]
            self._jump(path, ln, col)
        else:
            self.choose_location("Choose Declaration of '%s'" % word, [
                ("%s  (%s)" % (word, t[3]), os.path.relpath(t[0], self.project_path), t[0], t[1], t[2])
                for t in sorted(targets, key=lambda t: (t[0], t[1]))])
        return "break"

    # ----- Find Usages -----
    def find_usages(self, word=None):
        if word is None:
            tab = self.current_tab()
            word = word_at(tab.text)[0] if tab is not None else None
        if not word or not self.require_project():
            return "break"
        rx = re.compile(r"(?<![\w$])%s(?![\w$])" % re.escape(word))
        self.start_find(rx, "usages of %s" % word, "*.kt, *.kts, *.java, *.xml")
        return "break"

    # ----- File Structure -----
    def file_structure(self):
        tab = self.current_tab()
        if tab is None:
            return "break"
        ext = os.path.splitext(tab.path)[1].lower()
        text = tab.text.get("1.0", "end-1c")
        if ext in CODE_EXTS:
            items = [("%s %s" % ({"fun": "ƒ", "method": "m", "val": "v", "var": "v", "field": "f"}.get(
                kind, "C"), name), kind, tab.path, ln, col) for name, kind, ln, col in declarations(text, ext)]
        else:
            items = [("%s/%s" % key, "", tab.path, ln, col) for key, ln, col in resource_entries(tab.path, text)]
        if not items:
            self.notify("Nothing to list in %s." % os.path.basename(tab.path))
            return "break"
        self.choose_location("Structure of %s" % os.path.basename(tab.path), items, sort=False)
        return "break"

    # ----- a list of places to jump to, with a filter -----
    def choose_location(self, title, items, sort=True):
        """items: [(label, detail, path, line, col)]. Opens a filterable list; Enter jumps."""
        win = self._dialog(title, 560, 380)
        entry = ctk.CTkEntry(win, height=30, corner_radius=4, fg_color=SURFACE_COLOR, border_width=1,
                             border_color=PRIMARY_COLOR, placeholder_text="Type to filter")
        entry.pack(fill="x", padx=12, pady=(12, 6))
        lb = tk.Listbox(win, bg=BG_COLOR, fg=TEXT_PRIMARY, selectbackground=PRIMARY_COLOR,
                        selectforeground=ON_ACCENT, activestyle="none", borderwidth=0, highlightthickness=0,
                        font=self.uf(10))
        lb.pack(fill="both", expand=True, padx=12)
        tk.Label(win, text="Enter: go there   Esc: close", bg=BG_COLOR, fg=TEXT_SECONDARY,
                 font=self.uf(9)).pack(anchor="w", padx=12, pady=(4, 8))
        items = sorted(items, key=lambda i: i[0].lower()) if sort else list(items)
        shown = []

        def refresh(event=None):
            if event is not None and event.keysym in ("Up", "Down", "Return", "KP_Enter", "Escape"):
                return
            q = entry.get().strip().lower()
            shown[:] = [i for i in items if q in i[0].lower()]
            lb.delete(0, "end")
            for label, detail, path, ln, col in shown:
                lb.insert("end", "  %s      %s" % (label, detail or ":%d" % ln))
            if shown:
                lb.selection_set(0)

        def move(d):
            cur = lb.curselection()
            if shown:
                i = max(0, min(len(shown) - 1, (cur[0] if cur else 0) + d))
                lb.selection_clear(0, "end")
                lb.selection_set(i)
                lb.see(i)
            return "break"

        def accept(event=None):
            cur = lb.curselection()
            if shown:
                label, detail, path, ln, col = shown[cur[0] if cur else 0]
                win.destroy()
                self._jump(path, ln, col)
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
        self._choose_ui = (win, entry, lb, shown, accept)       # used by tests
