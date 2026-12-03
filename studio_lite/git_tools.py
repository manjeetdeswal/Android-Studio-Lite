"""Basic Git: coloured file status in the Project tree, branch in the status bar, commit / pull / push."""

import os
import shutil
import subprocess
import threading
import tkinter as tk
from tkinter import ttk

import customtkinter as ctk

from .config import (BG_COLOR, PRIMARY_COLOR, PRIMARY_HOVER, SURFACE_COLOR, SURFACE_ELEVATED, TEXT_PRIMARY,
                     TEXT_SECONDARY)
from .util import norm_path, popen_kwargs

# Android Studio's colours for changed files
GIT_COLORS = {"git_m": "#6897BB", "git_a": "#629755", "git_u": "#D1675A", "git_d": "#6C6C6C", "git_c": "#E06C75"}
STATUS_TEXT = {"M": "Modified", "A": "Added", "?": "Unversioned", "D": "Deleted", "R": "Renamed", "U": "Conflict"}


def git_env():
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"          # never hang waiting for a password in a hidden terminal
    env.setdefault("GIT_OPTIONAL_LOCKS", "0")  # status must not block other git commands
    return env


def run_git(root, *args, timeout=20):
    kw = popen_kwargs()
    try:
        r = subprocess.run(["git", "-C", root] + list(args), timeout=timeout, env=git_env(), **kw)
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
        if self.project_path and shutil.which("git"):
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
                rc = self._stream(["git", "-C", root] + args, env=env)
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
        if not shutil.which("git"):
            self.notify("Git is not installed (git-scm.com).", "t_error")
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
        sb = ctk.CTkScrollbar(frame, command=tree.yview, fg_color=BG_COLOR, button_color="#4E5157")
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
        tk.Label(win, text="Commit message", bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.uf(10)).pack(
            anchor="w", padx=16, pady=(10, 2))
        msg = tk.Text(win, height=5, bg=SURFACE_COLOR, fg=TEXT_PRIMARY, insertbackground=TEXT_PRIMARY,
                      font=self.fonts["console"], relief="flat", padx=8, pady=6, wrap="word")
        msg.pack(fill="x", padx=16)
        error = tk.Label(win, text="", bg=BG_COLOR, fg="#F75464", font=self.uf(9))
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
                      fg_color=SURFACE_ELEVATED, hover_color="#4E5157", command=lambda: commit(True)).pack(side="right")
        ctk.CTkButton(buttons, text="Commit", width=100, height=30, corner_radius=4, fg_color=PRIMARY_COLOR,
                      hover_color=PRIMARY_HOVER, command=commit).pack(side="right", padx=(0, 8))
        win.after(200, msg.focus_set)
        self._commit_ui = (win, tree, checked, msg, commit)      # used by tests

    def git_menu(self, menu):
        menu.add_command(label="Commit...", accelerator="Ctrl+K", command=self.git_commit_dialog)
        menu.add_command(label="Pull", accelerator="Ctrl+T", command=self.git_pull)
        menu.add_command(label="Push", accelerator="Ctrl+Shift+K", command=self.git_push)
        menu.add_separator()
        menu.add_command(label="Show History", command=self.git_log)
        menu.add_command(label="Refresh Status", command=self.refresh_git)
        menu.add_separator()
        menu.add_command(label="Initialize Repository", command=self.git_init)
