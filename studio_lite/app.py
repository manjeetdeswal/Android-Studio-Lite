"""Main window: ties the mixins together, tabs, background jobs and shutdown."""

import os
import queue
import subprocess
import threading
import time
from collections import deque
import tkinter as tk
from tkinter import messagebox
from tkinter import font as tkfont

import customtkinter as ctk

from .config import (APP_NAME, CONSOLE_COLORS, IS_WIN, MAX_TABS, MAX_TERMINAL_LINES, MONO_CANDIDATES,
                     NO_DEVICE, SURFACE_COLOR, TEXT_PRIMARY, UI_CANDIDATES, UI_SCALE, UI_THEME,
                     installed_fonts, load_settings, pick_font, save_settings)
from .util import (STACK_FRAME_RE, FileLoadError, classify_line, fmt_cmd, kill_process_tree, norm_path,
                   parse_build_link, popen_kwargs, read_text_file, run_capture)
from .editor import CodeEditorTab
from . import cleanup, images, tksafe, toolpaths
from .layout import LayoutMixin
from .project import ProjectMixin
from .build import BuildMixin
from .devices import DeviceMixin
from .search import SearchMixin
from .ram import RamMixin
from .lsp import LspMixin
from .signing import SigningMixin
from .apk_analyzer import ApkAnalyzerMixin
from .git_tools import GitMixin
from .wizard import WizardMixin
from .appearance import AppearanceMixin
from .emulator import EmulatorMixin
from .sdk import SdkMixin, ToolPathsMixin
from .buildfix import BuildFixMixin
from .navigation import NavigationMixin
from .git_tools import GitChangesMixin
from .device_tools import DeviceToolsMixin
from .deps import DepsMixin
from .updates import UpdateMixin

tksafe.install()      # before any Tk object exists: background threads must never finalize Tk objects
cleanup.mark_session()  # before anything is started: every tool we start carries our session id


#
#   +-------------------------------------------------------------------+
#   | File Edit View Build Run Tools Help  [Project v]   Make app dev > # |  top bar
#   +--+------------+-------------------------------------+-----------+--+
#   |P |  Project   |  tabs                               |  Gradle / |G |
#   |r |  (Android/ |  editor                             |  Device   |r |
#   |o |   Project) |                                     |  Manager  |a |
#   |j |            +-------------------------------------+           |d |
#   |  |            |  Build / Logcat                     |           |l |
#   +--+------------+-------------------------------------+-----------+--+
#   | project > app > src > ... > File.kt        Ln:Col  LF  UTF-8  4 sp  |  status bar
#   +-------------------------------------------------------------------+
# --------------------------------------------------------------------------
class LiteIDE(AppearanceMixin, LayoutMixin, ProjectMixin, BuildMixin, DeviceMixin, SearchMixin, RamMixin, LspMixin, SigningMixin,
              ApkAnalyzerMixin, GitMixin, WizardMixin, DepsMixin, UpdateMixin, EmulatorMixin,
              SdkMixin, ToolPathsMixin, BuildFixMixin, NavigationMixin, GitChangesMixin,
              DeviceToolsMixin, ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title(APP_NAME)
        self.configure(fg_color=SURFACE_COLOR)
        self._init_appearance()
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        dpi = self.window_scaling()        # CustomTkinter multiplies window sizes by the screen's DPI factor
        self.geometry("%dx%d" % (min(1400, sw - 60) / dpi, min(850, sh - 100) / dpi))   # fits 1366x768 laptops
        self.minsize(min(960, int((sw - 60) / dpi)), min(600, int((sh - 100) / dpi)))

        self.settings = load_settings()
        toolpaths.load(self.settings)           # SDK / JDK / tool locations set by hand
        fonts = installed_fonts(self)
        self.ui_family = pick_font(fonts, UI_CANDIDATES, tkfont.nametofont("TkDefaultFont").actual("family"))
        default_mono = pick_font(fonts, MONO_CANDIDATES, tkfont.nametofont("TkFixedFont").actual("family"))
        self.mono_choices = [f for f in MONO_CANDIDATES if f.lower() in fonts] or [default_mono]
        family = self.settings["font_family"]
        if not family or family.lower() not in fonts:
            family = default_mono
        size, console_size = self.editor_font_sizes(self.settings["font_size"])
        # Shared font objects: changing them updates every editor instantly.
        self.fonts = {
            "normal": tkfont.Font(self, family=family, size=size),
            "bold": tkfont.Font(self, family=family, size=size, weight="bold"),
            "italic": tkfont.Font(self, family=family, size=size, slant="italic"),
            "console": tkfont.Font(self, family=family, size=console_size),
            "stripe": tkfont.Font(self, family=self.ui_family, size=max(7, round(10 * self.ui_scale))),
        }

        self.project_path = ""
        self.modules = []                 # [(gradle path ":app", dir, build file)]
        self.app_module = None            # gradle path, e.g. ":app"
        self.app_module_dir = None
        self.app_build_file = None
        self.tabs = {}                    # normalized path -> CodeEditorTab
        self.tab_lru = []                 # most recently used last
        self.current_key = None
        self.devices = {}                 # dropdown label -> serial (online devices)
        self.device_rows = []             # (label, serial, state) for Device Manager
        self.selected_device = ctk.StringVar(value=NO_DEVICE)
        self.out_q = queue.Queue()        # worker threads -> UI thread (tkinter isn't thread-safe)
        self.procs = {}
        self.jobs = set()
        self.logcat_on = False
        self._logcat_gen = 0
        self.logcat_buffer = deque(maxlen=MAX_TERMINAL_LINES)
        self._logcat_min = 0
        self._logcat_text = ""
        self._logcat_rx = None
        self.logcat_paused, self.logcat_paused_count = False, 0
        self._adb_warned = False
        self._last_disk_check = 0.0
        self._notify_job = None
        self._progress_on = False
        self.tree_nodes = {}
        self.file_index, self.files_by_name = [], {}
        self.crash_count = 0              # tree iid -> {"path", "key", "loader", "file"}
        self.gradle_task_items = {}
        self.tool_windows = {}
        self.active_tool = {"left": None, "right": None, "bottom": None}
        self.area_size = {"left": 300, "right": 300, "bottom": 240}
        self.consoles = {}
        self.icons = {}
        self.view_var = tk.StringVar(value=self.settings["project_view"])
        self.offline_var = tk.BooleanVar(value=self.settings["gradle_offline"])
        self.variants = ["debug", "release"]
        self.variant_var = tk.StringVar(value=self.settings["build_variant"])
        self._variant = self.settings["build_variant"]

        # Android Studio key map (also bound on the editor so Tk's own Text bindings don't win)
        self.shortcuts = [
            ("<Control-s>", self.save_all), ("<Control-S>", self.save_all),
            ("<Control-w>", self.close_current_tab), ("<Control-W>", self.close_current_tab),
            ("<Control-F4>", self.close_current_tab),
            ("<Control-o>", self.open_project), ("<Control-O>", self.open_project),
            ("<Control-F9>", self.make_project), ("<Shift-F10>", self.run_app), ("<Control-F2>", self.stop_action),
            ("<Control-Alt-s>", self.open_settings), ("<Control-Alt-S>", self.open_project_structure),
            ("<Alt-Key-1>", lambda: self.toggle_tool("project")), ("<Alt-Key-6>", lambda: self.toggle_tool("logcat")),
            ("<Control-Tab>", self.switch_to_previous_tab),
            ("<Control-N>", self.goto_file), ("<Control-F>", self.find_in_files),     # Ctrl+Shift+N / F
            ("<Alt-F1>", self.reveal_in_tree), ("<Alt-F12>", lambda: self.toggle_tool("terminal")),
            ("<Control-b>", self.goto_definition), ("<Alt-F7>", lambda: self.find_usages()),
            ("<Control-F12>", self.file_structure),
            ("<Control-Alt-Left>", self.navigate_back), ("<Control-Alt-Right>", self.navigate_forward),
            ("<Control-R>", self.replace_in_files), ("<Shift-F6>", self.rename_symbol),  # Ctrl+Shift+R, Shift+F6
            ("<Control-k>", self.git_commit_dialog), ("<Control-t>", self.git_pull), ("<Control-K>", self.git_push),
        ]

        self._setup_styles()
        self._make_icons()
        self._build_menus()
        self._build_layout()
        for seq, fn in self.shortcuts:
            self.bind(seq, lambda e, f=fn: (f(), "break")[1])
        self.bind("<Control-f>", lambda e: self._find_in_current())
        self.bind("<FocusIn>", self._on_focus_in)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

        self.show_tool("project")
        self.restore_layout()
        self._show_project_placeholder(True)
        self.after(80, self._drain_queue)
        self.after(300, self.refresh_devices)
        self.after(250, self._maximize)
        self.schedule_update_check()
        self.after(3000, self.check_tool_paths)
        last = self.settings.get("last_project")
        if last and os.path.isdir(last):
            self.after(200, lambda: self.load_project(last))

    # ======================================================================
    # small helpers
    # ======================================================================
    def _maximize(self):
        try:
            if IS_WIN:
                self.state("zoomed")
            else:
                self.attributes("-zoomed", True)
        except tk.TclError:
            pass

    def emit(self, text, tag=None):
        """Thread-safe: a line for the Build window."""
        self.out_q.put(("line", text, tag))

    def call_ui(self, fn, *args):
        """Thread-safe: run fn(*args) on the UI thread."""
        self.out_q.put(("call", fn, args))

    def log(self, text, tag=None):
        """UI thread: write to the Build window and the status bar."""
        self.consoles["build"].append([(text, tag or classify_line(text))])
        self.notify(text, tag)

    def notify(self, text, tag=None, action=None, actions=None):
        """Short message in the status bar (like Android Studio's balloons).
        action / actions: (label, callback) links shown after the message; they stay for 30 seconds."""
        color = {"t_error": CONSOLE_COLORS["t_error"], "t_warn": CONSOLE_COLORS["t_warn"],
                 "t_ok": CONSOLE_COLORS["t_ok"]}.get(tag, TEXT_PRIMARY)
        self.status_left.configure(text=(text.splitlines() or [""])[0][:140], fg=color)
        actions = list(actions or ()) + ([action] if action else [])
        self._set_status_actions(actions)
        if self._notify_job is not None:
            self.after_cancel(self._notify_job)
        self._notify_job = self.after(30000 if actions else 7000, lambda: self._restore_breadcrumb(from_timer=True))

    def require_project(self):
        if not self.project_path:
            self.notify("Open a project first (File > Open, Ctrl+O).", "t_warn")
            return False
        return True

    # ======================================================================
    # output queue
    # ======================================================================
    def _drain_queue(self):
        tksafe.flush()          # Tk objects freed by background threads are finalized here, on the UI thread
        build_lines, logcat_lines, calls = [], [], []
        try:
            for _ in range(3000):
                item = self.out_q.get_nowait()
                if item[0] == "line":
                    build_lines.append((item[1], item[2] or classify_line(item[1])))
                elif item[0] == "logcat":
                    if item[1] == self._logcat_gen:
                        logcat_lines.append(item[2])
                else:
                    calls.append(item)
        except queue.Empty:
            pass
        if build_lines:
            self.consoles["build"].append(build_lines)
        if logcat_lines:
            self.logcat_buffer.extend(logcat_lines)
            self._scan_for_crashes(logcat_lines)
            shown = [(l, self.logcat_line_tag(l)) for l in logcat_lines if self._logcat_pass(l)]
            if shown and self.logcat_paused:          # keep collecting, show them on Resume
                self.logcat_paused_count += len(shown)
                self.logcat_pause_btn.configure(text="\u25b6 Resume (+%d)" % self.logcat_paused_count)
            elif shown:
                self.consoles["logcat"].append(shown)
        for _, fn, args in calls:
            try:
                fn(*args)
            except Exception as e:  # never let one bad callback kill the loop
                self.consoles["build"].append([("Internal error: %r" % e, "t_error")])
        self.after(80, self._drain_queue)

    # ======================================================================
    # background jobs
    # ======================================================================
    def _start_job(self, name, fn):
        if name in self.jobs:
            self.notify("'%s' is already running." % name, "t_warn")
            return False
        self.jobs.add(name)
        self._update_job_ui()

        def wrapper():
            try:
                fn()
            except Exception as e:
                self.emit("Internal error in %s: %r" % (name, e), "t_error")
            finally:
                self.call_ui(self._job_finished, name)
        threading.Thread(target=wrapper, daemon=True).start()
        return True

    def _job_finished(self, name):
        self.jobs.discard(name)
        self._update_job_ui()

    def _update_job_ui(self):
        building = "build" in self.jobs
        self.btn_run.configure(state="disabled" if building else "normal")
        self.btn_make.configure(state="disabled" if building else "normal")
        if building and not self._progress_on:
            self._progress_on = True
            self.progress_frame.pack(side="right", padx=10, after=self.status_pos)
            self.progress.start()
        elif not building and self._progress_on:
            self._progress_on = False
            self.progress.stop()
            self.progress_frame.pack_forget()

    def _stream(self, args, env=None, key=None, show=None):
        """Run a command in the current worker thread, streaming output to the Build window."""
        self.emit("$ " + (show or fmt_cmd(args)), "t_cmd")
        try:
            proc = subprocess.Popen(args, cwd=self.project_path or None, env=env, **popen_kwargs())
        except OSError as e:
            self.emit("Could not start %s: %s" % (os.path.basename(args[0]), e), "t_error")
            return -1
        if key:
            self.procs[key] = proc
        try:
            for line in proc.stdout:
                self.emit(line.rstrip("\r\n"))
        finally:
            rc = proc.wait()
            if key and self.procs.get(key) is proc:
                self.procs.pop(key, None)
        self.emit("--- exit code %d ---" % rc, "t_ok" if rc == 0 else "t_error")
        return rc

    # ======================================================================
    # tabs
    # ======================================================================
    # ----- session restore -----
    def save_session(self):
        """Remember open files, the current file and cursor positions for this project."""
        if not self.project_path:
            return
        tabs = [self.tabs[k] for k in self.tab_lru if k in self.tabs]
        sessions = self.settings.setdefault("sessions", {})
        key = norm_path(self.project_path)
        sessions.pop(key, None)
        sessions[key] = {
            "tabs": [t.path for t in tabs],
            "current": self.current_tab().path if self.current_tab() else None,
            "cursors": {t.path: t.text.index("insert") for t in tabs},
            "tops": {t.path: t.text.yview()[0] for t in tabs},
        }
        while len(sessions) > 20:                   # keep the 20 most recent projects
            sessions.pop(next(iter(sessions)))
        save_settings(self.settings)

    def restore_session(self):
        data = self.settings.get("sessions", {}).get(norm_path(self.project_path)) if self.project_path else None
        if not data:
            return
        for path in data.get("tabs", [])[-MAX_TABS:]:
            if os.path.isfile(path):
                tab = self.open_file(path)
                if tab is not None:
                    tab.text.mark_set("insert", data.get("cursors", {}).get(path, "1.0"))
                    tab.text.yview_moveto(data.get("tops", {}).get(path, 0.0))
                    tab._update_cursor()
        current = data.get("current")
        if current and norm_path(current) in self.tabs:
            self.select_tab(norm_path(current))
            self.current_tab().text.see("insert")

    def save_layout(self):
        sizes = dict(self.area_size)
        for area, widget in (("left", self.left_area), ("right", self.right_area), ("bottom", self.bottom_area)):
            if self.active_tool.get(area):
                size = widget.winfo_height() if area == "bottom" else widget.winfo_width()
                if size > 50:
                    sizes[area] = size
        self.settings["layout"] = {"active": dict(self.active_tool), "sizes": sizes}
        save_settings(self.settings)

    def restore_layout(self):
        layout = self.settings.get("layout") or {}
        for area, size in (layout.get("sizes") or {}).items():
            if area in self.area_size and isinstance(size, int) and 80 < size < 2000:
                self.area_size[area] = size
        active = layout.get("active") or {}
        self._restoring = True
        try:
            for area in ("left", "right", "bottom"):
                key = active.get(area)
                if key in self.tool_windows and self.tool_windows[key]["area"] == area:
                    self.show_tool(key)
                elif area in active and key is None and self.active_tool[area]:
                    self.hide_area(area)
        finally:
            self._restoring = False

    # ----- clickable locations -----
    def open_location(self, path, line=1, col=1):
        if not os.path.isabs(path) and self.project_path:
            path = os.path.join(self.project_path, path)
        if not os.path.isfile(path):
            self.notify("File not found: %s" % path, "t_warn")
            return None
        tab = self.open_file(path)
        if tab is not None:
            tab.goto(line, col)
        return tab

    def _parse_build_link(self, line):
        hit = parse_build_link(line)
        if not hit:
            return None
        path = hit[2]
        if not os.path.isabs(path) and self.project_path:
            path = os.path.join(self.project_path, path)
        return (hit[0], hit[1], path, hit[3], hit[4]) if os.path.isfile(path) else None

    def _parse_logcat_link(self, line):
        """Stack frames that point into this project's sources become links."""
        if ".kt:" not in line and ".java:" not in line:
            return None
        m = STACK_FRAME_RE.search(line)
        if not m:
            return None
        path = self.resolve_source(m.group("cls"), m.group("file"))
        return (m.start("file"), m.end("line"), path, int(m.group("line")), 1) if path else None

    def all_words(self):
        """Identifiers from every open file (word completion)."""
        words = set()
        for tab in self.tabs.values():
            words |= tab.words
        return words

    def ask_string(self, title, prompt):
        """Small input dialog; returns the text or None (tests replace this)."""
        return ctk.CTkInputDialog(title=title, text=prompt).get_input()

    def current_tab(self):
        return self.tabs.get(self.current_key)

    def _tab_title(self, tab):
        name = os.path.basename(tab.path)
        same = [t for t in self.tabs.values() if os.path.basename(t.path) == name]
        if len(same) > 1:
            name = "%s · %s" % (name, os.path.basename(os.path.dirname(tab.path)))
        return ("● " if tab.is_modified() else "") + name

    def _update_title(self):
        tab = self.current_tab()
        parts = [os.path.basename(self.project_path)] if self.project_path else []
        if tab:
            parts.append(os.path.basename(tab.path) + (" *" if tab.is_modified() else ""))
        self.title(" – ".join(parts + [APP_NAME]))

    def _refresh_tab_titles(self):
        for key, tab in self.tabs.items():
            self.tabbar.set_title(key, self._tab_title(tab))
        self._update_title()

    def open_file(self, path):
        key = norm_path(path)
        if key in self.tabs:
            self.select_tab(key)
            return self.tabs[key]
        if images.is_image_file(path):                 # PNG / WebP / JPEG...: show the picture
            self._enforce_tab_limit()
            tab = images.ImageTab(self.editor_stack, self, path)
            self.tabs[key] = tab
            self.tabbar.add(key, os.path.basename(path), self.file_icon(path))
            self._refresh_tab_titles()
            self.select_tab(key)
            return tab
        try:
            text, enc, nl = read_text_file(path)
        except FileLoadError as e:
            self.notify("Not opening %s: %s" % (os.path.basename(path), e), "t_warn")
            return None
        except OSError as e:
            self.notify("Can't open %s: %s" % (path, e), "t_error")
            return None
        self._enforce_tab_limit()
        tab = CodeEditorTab(self.editor_stack, self, path, text, enc, nl)
        self.tabs[key] = tab
        self.tabbar.add(key, os.path.basename(path), self.file_icon(path))
        if self.lsp is not None:
            self.lsp.did_open(tab)
        self._refresh_tab_titles()
        self.select_tab(key)
        if self.git_root:
            self.update_change_marks(tab)
        return tab

    def _enforce_tab_limit(self):
        # Every open editor costs memory; quietly close the least recently used *saved* tab.
        while len(self.tabs) >= MAX_TABS:
            victim = next((k for k in self.tab_lru if k != self.current_key and not self.tabs[k].is_modified()), None)
            if victim is None:
                return
            self.close_tab(victim)

    def select_tab(self, key):
        tab = self.tabs.get(key)
        if not tab:
            return
        old = self.current_tab()
        if old is not None and old is not tab:
            old.grid_remove()
        self.empty_hints.grid_remove()
        tab.grid(row=0, column=0, sticky="nsew")
        self.current_key = key
        if key in self.tab_lru:
            self.tab_lru.remove(key)
        self.tab_lru.append(key)
        self.tabbar.select(key)
        self._refresh_tab_titles()
        self._check_disk_change(tab)
        tab.text.focus_set()
        tab._update_cursor()
        tab.redraw_gutter_soon()
        self._restore_breadcrumb()

    def switch_to_previous_tab(self):
        if len(self.tab_lru) >= 2:
            self.select_tab(self.tab_lru[-2])

    def close_tab(self, key):
        tab = self.tabs.get(key)
        if not tab:
            return True
        if tab.is_modified():
            self.select_tab(key)
            ans = messagebox.askyesnocancel("Unsaved changes",
                                            "Save changes to %s?" % os.path.basename(tab.path), parent=self)
            if ans is None or (ans and not tab.save()):
                return False
        self.tabs.pop(key)
        if self.lsp is not None:
            self.lsp.did_close(tab)
        if key in self.tab_lru:
            self.tab_lru.remove(key)
        self.tabbar.remove(key)
        tab.destroy()
        if self.current_key == key:
            self.current_key = None
            if self.tab_lru:
                self.select_tab(self.tab_lru[-1])
            else:
                self.empty_hints.grid(row=0, column=0)
                self._clear_editor_status()
                self._restore_breadcrumb()
        self._refresh_tab_titles()
        return True

    def close_current_tab(self):
        if self.current_key:
            self.close_tab(self.current_key)

    def close_all_tabs(self):
        for key in list(self.tabs):
            if not self.close_tab(key):
                return False
        return True

    def on_tab_modified(self, tab):
        self._refresh_tab_titles()

    def save_current_file(self):
        tab = self.current_tab()
        if tab:
            tab.save()

    def save_all(self, quiet=False):
        """Ctrl+S in Android Studio saves every modified file."""
        dirty = [t for t in self.tabs.values() if t.is_modified()]
        if not dirty:
            if not quiet:
                self.notify("All files are saved.")
            return True
        ok = all([t.save() for t in dirty])
        if ok and len(dirty) > 1:
            self.notify("Saved %d files." % len(dirty))
        return ok

    def _find_in_current(self):
        tab = self.current_tab()
        if tab:
            tab.show_search()
        return "break"

    def _check_disk_change(self, tab):
        m = tab.disk_mtime()
        if m is None or tab.mtime is None or m == tab.mtime or tab.is_modified():
            return
        try:
            tab.reload()
            self.notify("Reloaded %s (changed on disk)." % os.path.basename(tab.path))
        except (OSError, FileLoadError):
            pass

    def _on_focus_in(self, event=None):
        now = time.monotonic()
        if now - self._last_disk_check > 3:
            self._last_disk_check = now
            for tab in list(self.tabs.values()):
                self._check_disk_change(tab)
            self.refresh_git_soon()

    # ======================================================================
    # shutdown
    # ======================================================================
    def on_close(self):
        """Close the IDE. Returns True when it closed (False if the user cancelled)."""
        dirty = [t for t in self.tabs.values() if t.is_modified()]
        if dirty:
            names = "\n".join("• " + os.path.basename(t.path) for t in dirty[:10])
            ans = messagebox.askyesnocancel("Unsaved changes", "Save changes before closing?\n\n" + names, parent=self)
            if ans is None:
                return False
            if ans and not all(t.save() for t in dirty):
                return False
        if "build" in self.jobs and not messagebox.askyesno(
                "Build running", "A build is still running.\n\nStop it and close Studio Lite?", parent=self):
            return False
        self.save_session()
        self.save_layout()
        self.settings["last_project"] = self.project_path
        save_settings(self.settings)
        try:
            self.withdraw()           # disappear right away: stopping the tools can take a few seconds
            self.update_idletasks()
        except tk.TclError:
            pass
        self.stop_child_processes()
        self.destroy()
        return True

    def stop_child_processes(self, grace=3.0):
        """Stop everything we started: builds, logcat, terminal, scrcpy, SDK downloads, screen recording, the
        language server, emulators, and the Gradle / Kotlin daemons and adb server those started.
        Returns the pids of the background tools that were stopped."""
        self._ram_running = False
        self.stop_logcat()
        rec = self.__dict__.get("recording")
        tracked = list(self.procs.values()) + ([rec["proc"]] if rec else [])
        self.recording = None
        lsp = self.lsp.proc if getattr(self, "lsp", None) is not None else None
        self.stop_lsp()                                    # asks the language server to exit
        for proc in tracked:
            kill_process_tree(proc)
        self.procs.clear()
        # emulators we started: shut them down properly (saves the quick-boot snapshot, no stale locks)
        emus = [(name, p) for name, p in getattr(self, "emulator_procs", {}).items() if p.poll() is None]
        adb = self.adb_path(quiet=True) if emus else None
        running = getattr(self, "running_avds", {})
        for name, _ in emus:
            if adb and running.get(name):
                run_capture([adb, "-s", running[name], "emu", "kill"], timeout=5)
        waiting = [p for _, p in emus] + ([lsp] if lsp is not None else [])
        cleanup.wait_exit(waiting, 10 if emus else 1.5)
        for proc in waiting:
            kill_process_tree(proc)
        if cleanup.can_find_processes():
            return cleanup.stop_pids([pid for pid, _ in cleanup.session_processes()], grace)
        # no way to see other processes (Windows without psutil): at least stop this project's Gradle daemons
        gradlew = os.path.join(self.project_path, "gradlew.bat" if IS_WIN else "gradlew") if self.project_path else ""
        if os.path.isfile(gradlew):
            run_capture([gradlew, "--stop"], timeout=30, env=self.gradle_env())
        return []


def main():
    ctk.set_appearance_mode(UI_THEME.lower())
    ctk.set_default_color_theme("blue")
    ctk.set_widget_scaling(UI_SCALE)          # Settings > UI scale (on top of the screen's own DPI scaling)
    app = LiteIDE()
    smoke = os.environ.get("STUDIO_LITE_SMOKE_TEST")     # used to check packaged builds start correctly
    if smoke:
        def done():
            with open(smoke, "w") as f:
                f.write("ok %s" % app.title())
            app.on_close()
        app.after(2500, done)
    app.mainloop()
