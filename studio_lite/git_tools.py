"""Basic Git: coloured file status in the Project tree, branch in the status bar, commit / pull / push."""

import difflib
import os
import subprocess
import threading
import tkinter as tk
from tkinter import ttk

import customtkinter as ctk

from . import config, toolpaths
from .config import (BG_COLOR, BUTTON_HOVER, ERROR_TEXT, GIT_COLORS, PRIMARY_COLOR, PRIMARY_HOVER,
                     SCROLL_THUMB, SURFACE_COLOR, SURFACE_ELEVATED, TEXT_PRIMARY, TEXT_SECONDARY)
from .util import FileLoadError, norm_path, popen_kwargs, read_text_file

STATUS_TEXT = {"M": "Modified", "A": "Added", "?": "Unversioned", "D": "Deleted", "R": "Renamed", "U": "Conflict"}


def git_env():
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"          # never hang waiting for a password in a hidden terminal
    env.setdefault("GIT_OPTIONAL_LOCKS", "0")  # status must not block other git commands
    return env


def run_git(root, *args, timeout=20):
    kw = popen_kwargs()
    try:
        r = subprocess.run([toolpaths.git_exe(), "-C", root] + list(args), timeout=timeout, env=git_env(), **kw)
        return r.returncode, r.stdout or ""
    except (OSError, subprocess.SubprocessError) as e:
        return -1, str(e)


def parse_status(root, out, with_paths=False):
    """git status --porcelain=v1 -z -b  ->  (branch, {norm abs path: code}).
    with_paths=True adds {norm abs path: path exactly as git spells it} - needed for git commands, because
    on Windows the normalized key is lower-case and git pathspecs are case-sensitive."""
    branch, statuses, git_paths = "", {}, {}
    entries = out.split("\0")
    i = 0
    while i < len(entries):
        e = entries[i]
        i += 1
        if not e:
            continue
        if e.startswith("## "):
            head = e[3:]
            branch = head.split("...")[0].replace("No commits yet on ", "")
            continue
        xy, path = e[:2], e[3:]
        if xy[0] == "R" or xy[0] == "C":
            i += 1                              # skip the "from" path of a rename/copy
        if "U" in xy or xy in ("AA", "DD"):
            code = "U"
        elif xy == "??":
            code = "?"
        elif "D" in xy:
            code = "D"
        elif xy[0] == "A":
            code = "A"
        elif "R" in xy:
            code = "R"
        else:
            code = "M"
        key = norm_path(os.path.join(root, path))
        statuses[key] = code
        git_paths[key] = path
    return (branch, statuses, git_paths) if with_paths else (branch, statuses)


def tag_for(code):
    return {"M": "git_m", "R": "git_m", "A": "git_a", "?": "git_u", "D": "git_d", "U": "git_c"}.get(code)


class GitMixin:
    git_root = None
    git_status = {}
    git_dirs = set()
    git_branch = ""

    def detect_git(self):
        self.git_root, self.git_status, self.git_dirs, self.git_branch = None, {}, set(), ""
        if self.project_path and toolpaths.resolve("git"):
            rc, out = run_git(self.project_path, "rev-parse", "--show-toplevel", timeout=8)
            if rc == 0 and out.strip():
                self.git_root = os.path.normpath(out.strip())
        self._update_branch_label()
        self.refresh_git()

    def refresh_git(self):
        root = self.git_root
        if not root:
            return
        if getattr(self, "_git_refreshing", False):
            self._git_again = True
            return
        self._git_refreshing, self._git_again = True, False

        def work():
            rc, out = run_git(root, "status", "--porcelain=v1", "-z", "-b", "--untracked-files=all", timeout=30)
            self.call_ui(self._apply_git_status, root, rc, out)
        threading.Thread(target=work, daemon=True).start()

    def refresh_git_soon(self, delay=800):
        if not self.git_root:
            return
        job = getattr(self, "_git_refresh_job", None)
        if job is not None:
            self.after_cancel(job)
        self._git_refresh_job = self.after(delay, lambda: (setattr(self, "_git_refresh_job", None), self.refresh_git()))

    def _apply_git_status(self, root, rc, out):
        self._git_refreshing = False
        if root != self.git_root:
            return
        if rc == 0:
            self.git_branch, self.git_status = parse_status(root, out)
            dirs = set()
            top = norm_path(root)
            for p in self.git_status:
                d = os.path.dirname(p)
                while d.startswith(top) and d not in dirs:
                    dirs.add(d)
                    d = os.path.dirname(d)
            self.git_dirs = dirs
            self._update_branch_label()
            self.color_tree()
            self._git_status_changed()          # gutter markers compare with a new HEAD / status
        if self._git_again:
            self.refresh_git()

    def git_tag_for_path(self, path):
        if not self.git_status or not path:
            return None
        key = norm_path(path)
        code = self.git_status.get(key)
        if code:
            return tag_for(code)
        return "git_m" if key in self.git_dirs else None

    def color_tree(self):
        tree = self.tree
        for name, color in GIT_COLORS.items():
            tree.tag_configure(name, foreground=color)
        for iid, node in self.tree_nodes.items():
            if not tree.exists(iid):
                continue
            base = "file" if node["file"] else "dir"
            tag = self.git_tag_for_path(node["path"])
            tree.item(iid, tags=(tag,) if tag else (base,))

    def _update_branch_label(self):
        if not hasattr(self, "branch_label"):
            return
        if self.git_root:
            changes = len(self.git_status)
            self.branch_label.configure(text="⎇ %s%s" % (self.git_branch or "git",
                                                              "  (%d)" % changes if changes else ""))
        else:
            self.branch_label.configure(text="")

    # ----- commands -----
    def _git_job(self, title, steps, then=None):
        """steps: list of git argument lists, run in order (stop on failure)."""
        if not self.git_root:
            self.notify("This project is not a Git repository (Git > Initialize Repository).", "t_warn")
            return
        root, env = self.git_root, git_env()
        self.show_tool("build")

        def job():
            rc = 0
            for args in steps:
                rc = self._stream([toolpaths.git_exe(), "-C", root] + args, env=env)
                if rc != 0:
                    break
            if then:
                then(rc)
            self.call_ui(self.refresh_git)
            self.call_ui(self.refresh_tree)
        self._start_job("git", job)

    def git_init(self):
        if not self.require_project():
            return
        if self.git_root:
            self.notify("Already a Git repository.")
            return
        if not toolpaths.resolve("git"):
            self.notify("Git not found: install it (git-scm.com) or set it in Tools > SDK, JDK & Tool Paths.",
                        "t_error")
            return
        rc, out = run_git(self.project_path, "init")
        self.log(out.strip() or "git init", "t_ok" if rc == 0 else "t_error")
        self.detect_git()

    def git_pull(self):
        if not self.save_all(quiet=True):
            return

        def then(rc):
            self.call_ui(lambda: [self._check_disk_change(t) for t in list(self.tabs.values())])
            self.call_ui(self.notify, "Pull finished." if rc == 0 else "Pull failed - see the Build window.",
                         "t_ok" if rc == 0 else "t_error")
        self._git_job("pull", [["pull", "--no-rebase"]], then)

    def git_push(self):
        root = self.git_root
        if not root:
            return self._git_job("push", [])
        steps = [["push"]]
        rc, _ = run_git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}", timeout=8)
        if rc != 0:                       # first push of this branch: set the upstream (like Android Studio)
            _, branch = run_git(root, "rev-parse", "--abbrev-ref", "HEAD", timeout=8)
            _, remotes = run_git(root, "remote", timeout=8)
            if not remotes.split():
                self.notify("No remote yet. Add one first: git remote add origin <url>", "t_warn")
                return
            remote = "origin" if "origin" in remotes.split() else remotes.split()[0]
            steps = [["push", "-u", remote, branch.strip()]]

        def then(rc):
            self.call_ui(self.notify, "Pushed." if rc == 0 else "Push failed - see the Build window.",
                         "t_ok" if rc == 0 else "t_error")
        self._git_job("push", steps, then)

    def git_log(self):
        self._git_job("log", [["log", "--oneline", "--graph", "--decorate", "-30"]])

    def git_commit_dialog(self):
        if not self.git_root:
            self.notify("This project is not a Git repository (Git > Initialize Repository).", "t_warn")
            return
        self.save_all(quiet=True)
        rc, out = run_git(self.git_root, "status", "--porcelain=v1", "-z", "-b", "--untracked-files=all")
        branch, statuses, git_paths = parse_status(self.git_root, out, with_paths=True)
        if not statuses:
            self.notify("Nothing to commit - working tree clean.")
            return
        win = self._dialog("Commit to %s" % (branch or "git"), 640, 520)
        tk.Label(win, text="Changes", bg=BG_COLOR, fg=TEXT_PRIMARY, font=self.uf(11, "bold")).pack(
            anchor="w", padx=16, pady=(12, 4))
        frame = tk.Frame(win, bg=BG_COLOR)
        frame.pack(fill="both", expand=True, padx=16)
        tree = ttk.Treeview(frame, columns=("status",), show="tree headings", selectmode="browse", height=10)
        tree.heading("#0", text="File", anchor="w")
        tree.heading("status", text="Status", anchor="w")
        tree.column("status", width=110, stretch=False)
        tree.pack(side="left", fill="both", expand=True)
        sb = ctk.CTkScrollbar(frame, command=tree.yview, fg_color=BG_COLOR, button_color=SCROLL_THUMB)
        sb.pack(side="right", fill="y")
        tree.configure(yscrollcommand=sb.set)
        for name, color in GIT_COLORS.items():
            tree.tag_configure(name, foreground=color)
        checked = {}
        for path, code in sorted(statuses.items()):
            rel = git_paths[path]          # git's own spelling (keeps upper/lower case, uses /)
            iid = tree.insert("", "end", text="☑  " + rel, values=(STATUS_TEXT.get(code, code),),
                              tags=(tag_for(code) or "",))
            checked[iid] = [True, rel]

        def toggle(event=None):
            iid = tree.identify_row(event.y) if event is not None else tree.focus()
            if iid in checked:
                checked[iid][0] = not checked[iid][0]
                tree.item(iid, text=("☑  " if checked[iid][0] else "☐  ") + checked[iid][1])
            return "break"
        tree.bind("<Button-1>", toggle)
        tree.bind("<space>", toggle)

        def diff(event=None):
            iid = tree.identify_row(event.y) if event is not None else tree.focus()
            if iid in checked:
                toggle(event)              # undo the toggle of the double-click's second click
                self.show_diff(os.path.join(self.git_root, checked[iid][1]))
            return "break"
        tree.bind("<Double-1>", diff)
        tk.Label(win, text="Click a file to include / leave it out, double-click to see its changes.",
                 bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.uf(9)).pack(anchor="w", padx=16)
        tk.Label(win, text="Commit message", bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.uf(10)).pack(
            anchor="w", padx=16, pady=(10, 2))
        msg = tk.Text(win, height=5, bg=SURFACE_COLOR, fg=TEXT_PRIMARY, insertbackground=TEXT_PRIMARY,
                      font=self.fonts["console"], relief="flat", padx=8, pady=6, wrap="word")
        msg.pack(fill="x", padx=16)
        error = tk.Label(win, text="", bg=BG_COLOR, fg=ERROR_TEXT, font=self.uf(9))
        error.pack(anchor="w", padx=16)

        def commit(push=False):
            message = msg.get("1.0", "end-1c").strip()
            files = [rel for on, rel in checked.values() if on]
            if not message:
                error.configure(text="Write a commit message.")
                return
            if not files:
                error.configure(text="Tick at least one file.")
                return
            win.destroy()
            steps = [["add", "-A", "--"] + files, ["commit", "-m", message, "--"] + files]
            if push:
                self._git_job("commit", steps, then=lambda rc: rc == 0 and self.call_ui(self.git_push))
            else:
                self._git_job("commit", steps)
        buttons = tk.Frame(win, bg=BG_COLOR)
        buttons.pack(fill="x", padx=16, pady=12)
        ctk.CTkButton(buttons, text="Commit and Push", width=140, height=30, corner_radius=4,
                      fg_color=SURFACE_ELEVATED, hover_color=BUTTON_HOVER, command=lambda: commit(True),
                      text_color=TEXT_PRIMARY).pack(side="right")
        ctk.CTkButton(buttons, text="Commit", width=100, height=30, corner_radius=4, fg_color=PRIMARY_COLOR,
                      hover_color=PRIMARY_HOVER, command=commit).pack(side="right", padx=(0, 8))
        win.after(200, msg.focus_set)
        self._commit_ui = (win, tree, checked, msg, commit)      # used by tests

    def git_menu(self, menu):
        menu.add_command(label="Commit...", accelerator="Ctrl+K", command=self.git_commit_dialog)
        menu.add_command(label="Pull", accelerator="Ctrl+T", command=self.git_pull)
        menu.add_command(label="Push", accelerator="Ctrl+Shift+K", command=self.git_push)
        menu.add_separator()
        menu.add_command(label="Show Diff of Current File", command=self.show_diff)
        menu.add_command(label="New Branch...", command=self.new_branch)
        menu.add_command(label="Switch Branch...", command=self.branch_popup)
        menu.add_command(label="Show History", command=self.git_log)
        menu.add_command(label="Refresh Status", command=self.refresh_git)
        menu.add_separator()
        menu.add_command(label="Initialize Repository", command=self.git_init)


# ----------------------------------------------------------------------------- changes vs HEAD
DIFF_COLORS = {
    "Dark": {"add": "#294436", "del": "#484A4A", "mod": "#385570", "filler": "#2B2D30", "word": "#43698D"},
    "Light": {"add": "#C9E9D3", "del": "#E6E7EA", "mod": "#D3E2F5", "filler": "#F2F3F5", "word": "#A9C6F0"},
}


def line_changes(old_lines, new_lines):
    """{line number (1-based, in new): 'add' | 'mod' | 'del'} like Android Studio's gutter markers.
    'del' marks the line after which lines were removed."""
    marks = {}
    sm = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "insert":
            for j in range(j1, j2):
                marks[j + 1] = "add"
        elif op == "replace":
            for j in range(j1, j2):
                marks[j + 1] = "mod"
        elif op == "delete":
            marks.setdefault(max(j1, 1), "del")
    return marks


def side_by_side(old_lines, new_lines):
    """Rows for a two-column diff: [(left number or None, left text, right number or None, right text, kind)]
    kind: '', 'add', 'del', 'mod'."""
    rows = []
    sm = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            for k in range(i2 - i1):
                rows.append((i1 + k + 1, old_lines[i1 + k], j1 + k + 1, new_lines[j1 + k], ""))
        else:
            kind = {"insert": "add", "delete": "del", "replace": "mod"}[op]
            for k in range(max(i2 - i1, j2 - j1)):
                left = i1 + k < i2
                right = j1 + k < j2
                rows.append((i1 + k + 1 if left else None, old_lines[i1 + k] if left else "",
                             j1 + k + 1 if right else None, new_lines[j1 + k] if right else "", kind))
    return rows


class GitChangesMixin:
    """Gutter markers for changed lines, a side-by-side diff, and branches."""

    def head_text(self, path):
        """The file as it is in HEAD (None: not in HEAD, '' when unknown). Cached until git status changes."""
        cache = self.__dict__.setdefault("_head_cache", {})
        key = norm_path(path)
        if key in cache:
            return cache[key]
        if not self.git_root:
            return None
        # "HEAD:./name" from the file's own folder: no root-relative path needed (on Windows the same folder can
        # be spelled two ways, e.g. C:\Users\RUNNER~1 and C:\Users\runneradmin, which breaks relpath)
        try:
            r = subprocess.run([toolpaths.git_exe(), "-C", os.path.dirname(os.path.abspath(path)), "show",
                                "HEAD:./" + os.path.basename(path)], timeout=20, env=git_env(),
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               **({"creationflags": 0x08000000} if os.name == "nt" else {}))
            text = r.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n") if r.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            text = None
        cache[key] = text
        return text

    def update_change_marks(self, tab):
        """Work out the gutter markers of one editor tab in the background."""
        if not self.git_root or tab is None or not tab.winfo_exists():
            return
        code = self.git_status.get(norm_path(tab.path))
        if code == "?":            # unversioned: Android Studio shows no markers
            tab.set_change_marks({})
            return
        current = tab.text.get("1.0", "end-1c")
        path = tab.path

        def work():
            head = self.head_text(path)
            if head is None and code is None:
                marks = {}
            else:
                marks = line_changes((head or "").split("\n") if head else [], current.split("\n"))
            self.call_ui(lambda: tab.winfo_exists() and tab.set_change_marks(marks))
        threading.Thread(target=work, daemon=True).start()

    def schedule_change_marks(self, tab, delay=600):
        job = getattr(tab, "_marks_job", None)
        if job is not None:
            try:
                tab.after_cancel(job)
            except tk.TclError:
                pass
        tab._marks_job = tab.after(delay, lambda: (setattr(tab, "_marks_job", None), self.update_change_marks(tab)))

    def _git_status_changed(self):
        self.__dict__["_head_cache"] = {}
        for tab in list(self.tabs.values()):
            self.update_change_marks(tab)

    # ----- side-by-side diff -----
    def show_diff(self, path=None, line=None):
        if path is None:
            tab = self.current_tab()
            if tab is None:
                return
            path = tab.path
        if not self.git_root:
            self.notify("This project is not a Git repository.", "t_warn")
            return
        tab = self.tabs.get(norm_path(path))
        if tab is not None:
            current = tab.text.get("1.0", "end-1c")
        else:
            try:
                current = read_text_file(path)[0] if os.path.isfile(path) else ""
            except (OSError, FileLoadError) as e:
                self.notify("Can't read %s: %s" % (path, e), "t_error")
                return
        head = self.head_text(path)
        old_lines = head.split("\n") if head else []
        new_lines = current.split("\n") if current else []
        rows = side_by_side(old_lines, new_lines)
        colors = DIFF_COLORS.get(config.UI_THEME, DIFF_COLORS["Dark"])
        win = self._dialog("Diff: %s" % os.path.basename(path), 1100, 640)
        top = tk.Frame(win, bg=SURFACE_COLOR)
        top.pack(fill="x")
        tk.Label(top, text="HEAD" + ("" if head is not None else " (new file)"), bg=SURFACE_COLOR, fg=TEXT_SECONDARY,
                 font=self.uf(10, "bold")).pack(side="left", padx=12, pady=6)
        changes = [i for i, r in enumerate(rows) if r[4] and (i == 0 or rows[i - 1][4] != r[4])]
        summary = tk.Label(top, text="%d change%s" % (len(changes), "" if len(changes) == 1 else "s"),
                           bg=SURFACE_COLOR, fg=TEXT_SECONDARY, font=self.uf(10))
        summary.pack(side="left", padx=20)
        tk.Label(top, text="Your version", bg=SURFACE_COLOR, fg=TEXT_SECONDARY, font=self.uf(10, "bold")).pack(
            side="right", padx=12)
        body = tk.Frame(win, bg=BG_COLOR)
        body.pack(fill="both", expand=True)
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1, uniform="half")
        body.grid_columnconfigure(1, weight=1, uniform="half")
        texts = []
        for col in (0, 1):
            t = tk.Text(body, bg=BG_COLOR, fg=TEXT_PRIMARY, font=self.fonts["console"], wrap="none", borderwidth=0,
                        highlightthickness=0, padx=6, pady=4, insertwidth=0, cursor="arrow")
            t.grid(row=0, column=col, sticky="nsew", padx=(0, 1) if col == 0 else 0)
            for kind in ("add", "del", "mod", "filler"):
                t.tag_configure(kind, background=colors[kind])
            t.tag_configure("num", foreground=TEXT_SECONDARY)
            texts.append(t)
        sb = ctk.CTkScrollbar(body, fg_color=BG_COLOR, button_color=SCROLL_THUMB)
        sb.grid(row=0, column=2, sticky="ns")
        hsb = ctk.CTkScrollbar(body, orientation="horizontal", fg_color=BG_COLOR, button_color=SCROLL_THUMB)
        hsb.grid(row=1, column=0, columnspan=2, sticky="ew")

        def yview(*args):
            for t in texts:
                t.yview(*args)

        def xview(*args):
            for t in texts:
                t.xview(*args)
        sb.configure(command=yview)
        hsb.configure(command=xview)
        texts[0].configure(yscrollcommand=lambda a, b: (sb.set(a, b), texts[1].yview_moveto(a)),
                           xscrollcommand=lambda a, b: (hsb.set(a, b), texts[1].xview_moveto(a)))
        texts[1].configure(yscrollcommand=lambda a, b: texts[0].yview_moveto(a))
        width = len(str(max(len(old_lines), len(new_lines), 1)))
        for ln_l, left, ln_r, right, kind in rows:
            for t, num, content, present in ((texts[0], ln_l, left, ln_l is not None),
                                             (texts[1], ln_r, right, ln_r is not None)):
                tag = (kind if present else "filler") if kind else ""
                t.insert("end", ("%*d " % (width, num)) if present else " " * (width + 1), ("num", tag) if tag else "num")
                t.insert("end", content + "\n", (tag,) if tag else ())
        for t in texts:
            t.configure(state="disabled")
            t.bind("<MouseWheel>", lambda e: (yview("scroll", -1 if e.delta > 0 else 1, "units"), "break")[1])
            t.bind("<Button-4>", lambda e: (yview("scroll", -3, "units"), "break")[1])
            t.bind("<Button-5>", lambda e: (yview("scroll", 3, "units"), "break")[1])
        pos = {"i": -1}

        def goto_change(step):
            if not changes:
                return
            pos["i"] = (pos["i"] + step) % len(changes)
            row = changes[pos["i"]] + 1
            for t in texts:
                t.see("%d.0" % row)
                t.yview("%d.0" % max(row - 5, 1))
            summary.configure(text="change %d of %d" % (pos["i"] + 1, len(changes)))
        ctk.CTkButton(top, text="↓ Next", width=70, height=24, fg_color=SURFACE_ELEVATED, hover_color=BUTTON_HOVER,
                      text_color=TEXT_PRIMARY, command=lambda: goto_change(1)).pack(side="left")
        ctk.CTkButton(top, text="↑ Previous", width=80, height=24, fg_color=SURFACE_ELEVATED,
                      hover_color=BUTTON_HOVER, text_color=TEXT_PRIMARY,
                      command=lambda: goto_change(-1)).pack(side="left", padx=6)
        win.bind("<F7>", lambda e: goto_change(1))
        win.bind("<Shift-F7>", lambda e: goto_change(-1))
        if line is not None:
            row = next((i for i, r in enumerate(rows) if r[2] is not None and r[2] >= line), 0) + 1
            win.after(50, lambda: [t.yview("%d.0" % max(row - 5, 1)) for t in texts])
        elif changes:
            win.after(50, lambda: goto_change(1))
        self._diff_ui = (win, texts, rows)          # used by tests

    # ----- branches -----
    def list_branches(self):
        if not self.git_root:
            return []
        rc, out = run_git(self.git_root, "branch", "--format=%(refname:short)", timeout=10)
        return [b.strip() for b in out.splitlines() if b.strip()] if rc == 0 else []

    def branch_popup(self, event=None):
        menu = self._new_menu()
        if self.git_root:
            for b in self.list_branches():
                menu.add_command(label=("✓ " if b == self.git_branch else "    ") + b,
                                 command=lambda b=b: self.checkout_branch(b), state="disabled"
                                 if b == self.git_branch else "normal")
            menu.add_command(label="+ New Branch...", command=self.new_branch)
            menu.add_separator()
        menu.add_command(label="Commit...", accelerator="Ctrl+K", command=self.git_commit_dialog)
        menu.add_command(label="Pull", accelerator="Ctrl+T", command=self.git_pull)
        menu.add_command(label="Push", accelerator="Ctrl+Shift+K", command=self.git_push)
        self._popup_menu_above(menu, self.branch_label)

    def checkout_branch(self, branch):
        if not self.save_all(quiet=True):
            return

        def then(rc):
            self.call_ui(lambda: [self._check_disk_change(t) for t in list(self.tabs.values())])
            self.call_ui(self.notify, "Switched to %s." % branch if rc == 0 else
                         "Could not switch to %s - commit or undo your changes first (see the Build window)."
                         % branch, "t_ok" if rc == 0 else "t_error")
        self._git_job("checkout", [["checkout", branch]], then)

    def new_branch(self, name=None):
        if not self.git_root:
            return
        name = (name if name is not None else self.ask_string("New Branch", "Name of the new branch:") or "").strip()
        if not name:
            return
        rc, _ = run_git(self.git_root, "check-ref-format", "--branch", name, timeout=8)
        if rc != 0 or name.startswith("-"):
            self.notify("'%s' is not a valid branch name." % name, "t_error")
            return

        def then(rc):
            self.call_ui(self.notify, "Created and switched to %s." % name if rc == 0 else
                         "Could not create %s - see the Build window." % name, "t_ok" if rc == 0 else "t_error")
        self._git_job("branch", [["checkout", "-b", name]], then)
