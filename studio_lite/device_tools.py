"""Device tools: screenshot, screen recording, Device Explorer (files on the phone, including the app's private
storage through run-as) and a Terminal tool window."""

import os
import re
import subprocess
import tempfile
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

import customtkinter as ctk

from .dialogs import ask_directory, ask_open_file, ask_save_file
from .config import (BG_COLOR, BUTTON_HOVER, IS_WIN, MAX_OPEN_BYTES, NO_WINDOW, PRIMARY_COLOR, PRIMARY_HOVER,
                     SCROLL_THUMB, SURFACE_COLOR, SURFACE_ELEVATED, TEXT_PRIMARY, TEXT_SECONDARY)
from .util import kill_process_tree, norm_path, popen_kwargs, run_capture
from .widgets import Console, Tooltip

try:
    from PIL import Image, ImageTk
except ImportError:
    Image = ImageTk = None

LS_RE = re.compile(r"^([dl\-cbps])[rwxsStT\-]{9}[+.@]?\s+\d+\s+\S+\s+\S+\s+(?:(\d+)|\d+,\s*\d+)\s+"
                   r"(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2})\s(.+)$")
RECORD_REMOTE = "/sdcard/studio_lite_recording.mp4"
RECORD_LIMIT = 180                 # seconds: Android's screenrecord maximum


def shell_quote(path):
    return "'" + path.replace("'", "'\\''") + "'"


def parse_ls(output):
    """`ls -la` lines (toybox) -> [(name, is_dir, size, modified, link target)]"""
    entries = []
    for line in output.splitlines():
        m = LS_RE.match(line.rstrip("\r"))
        if not m:
            continue
        kind, size, date, clock, name = m.groups()
        target = None
        if kind == "l" and " -> " in name:
            name, target = name.split(" -> ", 1)
        if name in (".", ".."):
            continue
        entries.append((name, kind == "d" or (kind == "l" and not os.path.splitext(name)[1]),
                        int(size) if size else 0, "%s %s" % (date, clock), target))
    entries.sort(key=lambda e: (not e[1], e[0].lower()))
    return entries


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d %s" if unit == "B" else "%.1f %s") % (n, unit)
        n /= 1024.0
    return ""


def run_bytes(args, timeout=60):
    """Run a command and return (returncode, stdout bytes) - for adb exec-out (binary output)."""
    try:
        r = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=timeout, **({"creationflags": NO_WINDOW} if IS_WIN else {}))
        return r.returncode, r.stdout
    except (OSError, subprocess.SubprocessError) as e:
        return -1, str(e).encode()


class DeviceToolsMixin:
    def _device_or_warn(self):
        serial = self.get_serial()
        adb = self.adb_path() if serial else None
        if not serial:
            self.notify("Connect a phone or start an emulator first (Device Manager).", "t_warn")
            self.show_tool("devices")
        return (adb, serial) if adb and serial else (None, None)

    def media_folder(self):
        folder = self.settings.get("media_dir") or os.path.join(os.path.expanduser("~"), "Pictures", "Studio Lite")
        os.makedirs(folder, exist_ok=True)
        return folder

    def open_folder(self, folder):
        try:
            if IS_WIN:
                os.startfile(folder)              # noqa: S606 - opens Explorer
            else:
                subprocess.Popen(["open" if os.uname().sysname == "Darwin" else "xdg-open", folder],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            self.notify("Can't open %s: %s" % (folder, e), "t_error")

    def _media_name(self, kind, ext):
        label = re.sub(r"[^\w.-]+", "_", self.selected_device.get().split(" (")[0])[:40] or "device"
        return os.path.join(self.media_folder(), "%s_%s_%s.%s" % (kind, label, time.strftime("%Y%m%d_%H%M%S"), ext))

    # ----- screenshot -----
    def take_screenshot(self):
        adb, serial = self._device_or_warn()
        if not adb:
            return
        target = self._media_name("Screenshot", "png")
        self.notify("Taking a screenshot...")

        def work():
            rc, data = run_bytes([adb, "-s", serial, "exec-out", "screencap", "-p"], timeout=30)
            if rc != 0 or not data.startswith(b"\x89PNG"):
                self.call_ui(self.notify, "Screenshot failed: %s" % data[:200].decode("utf-8", "replace").strip(),
                             "t_error")
                return
            with open(target, "wb") as f:
                f.write(data)
            self.call_ui(self._show_screenshot, target)
        threading.Thread(target=work, daemon=True).start()

    def _show_screenshot(self, path):
        self.last_media = path
        self.notify("Screenshot saved: %s" % os.path.basename(path), "t_ok",
                    actions=[("Open folder", lambda: self.open_folder(os.path.dirname(path)))])
        if Image is None:
            return
        win = self._dialog("Screenshot", 420, 760)
        try:
            img = Image.open(path)
            img.thumbnail((int(380 * self.ui_scale), int(640 * self.ui_scale)))
            photo = ImageTk.PhotoImage(img, master=win)
        except OSError as e:
            tk.Label(win, text="Can't show it: %s" % e, bg=BG_COLOR, fg=TEXT_PRIMARY).pack(pady=20)
            return
        label = tk.Label(win, image=photo, bg=BG_COLOR)
        label.image = photo
        label.pack(padx=12, pady=12)
        tk.Label(win, text=path, bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.uf(9), wraplength=self.px(380)).pack()
        row = tk.Frame(win, bg=BG_COLOR)
        row.pack(pady=10)
        ctk.CTkButton(row, text="Open folder", width=110, fg_color=SURFACE_ELEVATED, hover_color=BUTTON_HOVER,
                      text_color=TEXT_PRIMARY, command=lambda: self.open_folder(os.path.dirname(path))).pack(
            side="left", padx=4)
        ctk.CTkButton(row, text="Copy path", width=100, fg_color=SURFACE_ELEVATED, hover_color=BUTTON_HOVER,
                      text_color=TEXT_PRIMARY, command=lambda: (self.clipboard_clear(), self.clipboard_append(path),
                                                                self.notify("Path copied."))).pack(side="left", padx=4)
        ctk.CTkButton(row, text="Again", width=80, fg_color=PRIMARY_COLOR, hover_color=PRIMARY_HOVER,
                      command=lambda: (win.destroy(), self.take_screenshot())).pack(side="left", padx=4)

    # ----- screen recording -----
    def toggle_recording(self):
        if getattr(self, "recording", None):
            self.stop_recording()
        else:
            self.start_recording()

    def start_recording(self):
        adb, serial = self._device_or_warn()
        if not adb:
            return
        args = [adb, "-s", serial, "shell", "screenrecord", "--bit-rate", "6000000", "--time-limit",
                str(RECORD_LIMIT), RECORD_REMOTE]
        try:
            proc = subprocess.Popen(args, **popen_kwargs())
        except OSError as e:
            self.notify("Could not start recording: %s" % e, "t_error")
            return
        self.recording = {"proc": proc, "serial": serial, "adb": adb, "started": time.time()}
        self._set_record_button(True)
        self.notify("Recording the screen (max 3 min). Click Stop Recording when done.", "t_warn")
        threading.Thread(target=self._wait_recording, args=(self.recording,), daemon=True).start()

    def _wait_recording(self, rec):
        rec["proc"].wait()
        if self.__dict__.get("recording") is rec:      # time limit reached on its own
            self.call_ui(self._finish_recording, rec)

    def stop_recording(self):
        rec = getattr(self, "recording", None)
        if not rec:
            return
        self.notify("Saving the recording...")

        def work():
            # SIGINT lets screenrecord finish the MP4 file properly
            run_capture([rec["adb"], "-s", rec["serial"], "shell", "pkill", "-INT", "screenrecord"], timeout=15)
            try:
                rec["proc"].wait(timeout=10)
            except subprocess.TimeoutExpired:
                kill_process_tree(rec["proc"])
            self.call_ui(self._finish_recording, rec)
        threading.Thread(target=work, daemon=True).start()

    def _finish_recording(self, rec):
        if self.__dict__.get("recording") is not rec:
            return
        self.recording = None
        self._set_record_button(False)
        target = self._media_name("Recording", "mp4")

        def work():
            time.sleep(1)                     # the phone finishes writing the file
            rc, out = run_capture([rec["adb"], "-s", rec["serial"], "pull", RECORD_REMOTE, target], timeout=120)
            run_capture([rec["adb"], "-s", rec["serial"], "shell", "rm", "-f", RECORD_REMOTE], timeout=15)
            if rc == 0 and os.path.isfile(target):
                self.last_media = target
                self.call_ui(self.notify, "Recording saved: %s" % os.path.basename(target), "t_ok", None,
                             [("Open folder", lambda: self.open_folder(os.path.dirname(target)))])
            else:
                self.call_ui(self.notify, "Could not copy the recording: %s" % out.strip()[:200], "t_error")
        threading.Thread(target=work, daemon=True).start()

    def _set_record_button(self, on):
        btn = getattr(self, "btn_record", None)
        if btn is not None and btn.winfo_exists():
            btn.configure(text="■ Stop Recording" if on else "\u25cf Record")

    # ----- Device Explorer -----
    def _build_explorer_window(self):
        header, body = self._tool_window("explorer", "right", "Device Explorer")
        self._icon_btn(header, "↻", self.refresh_explorer, "Reload").pack(side="right")
        body.grid_rowconfigure(1, weight=1)
        body.grid_columnconfigure(0, weight=1)
        bar = tk.Frame(body, bg=SURFACE_COLOR)
        bar.grid(row=0, column=0, columnspan=2, sticky="ew", padx=6, pady=(0, 4))
        for text, cmd, tip in (("Save As...", self.explorer_pull, "Copy the selected file or folder to this computer"),
                               ("Upload...", self.explorer_push, "Copy a file from this computer into the folder"),
                               ("Delete", self.explorer_delete, "Delete the selected file or folder on the device")):
            b = ctk.CTkButton(bar, text=text, width=20, height=24, corner_radius=4, fg_color=SURFACE_ELEVATED,
                              hover_color=BUTTON_HOVER, text_color=TEXT_PRIMARY, font=self.cf(10), command=cmd)
            b.pack(side="left", padx=(0, 4))
            Tooltip(b, tip)
        self.explorer_tree = ttk.Treeview(body, selectmode="browse", show="tree headings", columns=("size", "date"))
        self.explorer_tree.heading("#0", text="Name", anchor="w")
        self.explorer_tree.heading("size", text="Size", anchor="e")
        self.explorer_tree.heading("date", text="Modified", anchor="w")
        self.explorer_tree.column("size", width=70, anchor="e", stretch=False)
        self.explorer_tree.column("date", width=120, anchor="w", stretch=False)
        self.explorer_tree.column("#0", width=170, stretch=True)
        self.explorer_tree.configure(displaycolumns=("size",))    # the side panel is narrow: dates in the tooltip
        self._explorer_tip = Tooltip(self.explorer_tree, "")
        self.explorer_tree.bind("<Motion>", self._explorer_motion, add="+")
        self.explorer_tree.grid(row=1, column=0, sticky="nsew", padx=(4, 0))
        sb = ctk.CTkScrollbar(body, command=self.explorer_tree.yview, fg_color=SURFACE_COLOR, button_color=SCROLL_THUMB)
        sb.grid(row=1, column=1, sticky="ns")
        self.explorer_tree.configure(yscrollcommand=sb.set)
        self.explorer_tree.tag_configure("dir", foreground=TEXT_PRIMARY)
        self.explorer_tree.tag_configure("file", foreground=TEXT_SECONDARY)
        self.explorer_tree.bind("<<TreeviewOpen>>", self._explorer_open)
        self.explorer_tree.bind("<Double-1>", self._explorer_activate)
        self.explorer_tree.bind("<Return>", self._explorer_activate)
        tk.Label(body, text="Double-click a file to open a copy. 'App files' needs a debug build of your app.",
                 bg=SURFACE_COLOR, fg=TEXT_SECONDARY, font=self.uf(9), justify="left", wraplength=self.px(260)).grid(
            row=2, column=0, columnspan=2, sticky="w", padx=8, pady=6)
        self.explorer_nodes = {}      # iid -> {"path", "dir", "run_as", "loaded"}

    def _explorer_motion(self, event):
        iid = self.explorer_tree.identify_row(event.y)
        date = self.explorer_tree.set(iid, "date") if iid else ""
        node = self.explorer_nodes.get(iid)
        self._explorer_tip.text = ("%s\nmodified %s" % (node["path"], date) if date else node["path"]) if node else ""

    def refresh_explorer(self):
        tree = self.explorer_tree
        tree.delete(*tree.get_children())
        self.explorer_nodes = {}
        serial = self.get_serial()
        if not serial:
            tree.insert("", "end", text=" No device connected")
            return
        roots = [("Phone storage (/sdcard)", "/sdcard", None), ("/data/local/tmp", "/data/local/tmp", None)]
        app_id = self.get_application_id()
        if app_id:
            roots.append(("App files: %s" % app_id, "/data/data/" + app_id, app_id))
        for label, path, run_as in roots:
            self._explorer_add("", label, path, True, run_as)

    def _explorer_add(self, parent, text, path, is_dir, run_as, size="", date=""):
        iid = self.explorer_tree.insert(parent, "end", text=" " + text, values=(size, date),
                                        image=self.icons["folder:dir"] if is_dir else self.file_icon(text),
                                        tags=("dir" if is_dir else "file",))
        self.explorer_nodes[iid] = {"path": path, "dir": is_dir, "run_as": run_as, "loaded": False}
        if is_dir:
            self.explorer_tree.insert(iid, "end", text=" loading...")
        return iid

    def _explorer_cmd(self, node, command):
        """adb shell arguments for a command on this node (through run-as for app-private files)."""
        return ["run-as", node["run_as"]] + command if node["run_as"] else command

    def _explorer_open(self, event=None):
        iid = self.explorer_tree.focus()
        node = self.explorer_nodes.get(iid)
        if node and node["dir"] and not node["loaded"]:
            self.load_explorer_dir(iid)

    def load_explorer_dir(self, iid, then=None):
        node = self.explorer_nodes[iid]
        node["loaded"] = True
        adb, serial = self.adb_path(quiet=True), self.get_serial()
        if not adb or not serial:
            return
        cmd = " ".join(self._explorer_cmd(node, ["ls", "-la", shell_quote(node["path"].rstrip("/") + "/")]))

        def work():
            rc, out = run_capture([adb, "-s", serial, "shell", cmd], timeout=30)
            self.call_ui(self._explorer_fill, iid, rc, out, then)
        threading.Thread(target=work, daemon=True).start()

    def _explorer_fill(self, iid, rc, out, then=None):
        tree = self.explorer_tree
        if not tree.exists(iid):
            return
        tree.delete(*tree.get_children(iid))
        node = self.explorer_nodes[iid]
        entries = parse_ls(out)
        if not entries:
            reason = out.strip().splitlines()[-1] if out.strip() else "empty"
            if "not debuggable" in out or "unknown package" in out:
                reason = "install a debug build of the app first"
            tree.insert(iid, "end", text=" (%s)" % reason[:80])
        for name, is_dir, size, date, target in entries:
            self._explorer_add(iid, name, node["path"].rstrip("/") + "/" + name, is_dir, node["run_as"],
                               "" if is_dir else human_size(size), date)
        if then:
            then()

    def _explorer_selected(self):
        node = self.explorer_nodes.get(self.explorer_tree.focus())
        if not node:
            self.notify("Select a file or folder in Device Explorer first.", "t_warn")
        return node

    def explorer_pull(self, local=None):
        node = self._explorer_selected()
        adb, serial = self._device_or_warn() if node else (None, None)
        if not adb:
            return
        name = node["path"].rstrip("/").rsplit("/", 1)[-1]
        if local is None:
            local = (ask_directory(parent=self, title="Save %s into folder" % name) if node["dir"] else
                     ask_save_file(parent=self, initialfile=name, title="Save %s as" % name))
        if not local:
            return
        self.notify("Copying %s..." % name)

        def work():
            if node["run_as"]:
                if node["dir"]:
                    ok, msg = False, "folders in app storage: save the files one by one"
                else:
                    rc, data = run_bytes([adb, "-s", serial, "exec-out",
                                          "run-as %s cat %s" % (node["run_as"], shell_quote(node["path"]))])
                    ok, msg = rc == 0, data[:200].decode("utf-8", "replace") if rc else ""
                    if ok:
                        with open(local, "wb") as f:
                            f.write(data)
            else:
                rc, out = run_capture([adb, "-s", serial, "pull", node["path"], local], timeout=600)
                ok, msg = rc == 0, out.strip()[-200:]
            self.call_ui(self.notify, "Saved %s to %s" % (name, local) if ok else "Copy failed: %s" % msg,
                         "t_ok" if ok else "t_error")
        threading.Thread(target=work, daemon=True).start()

    def explorer_push(self, local=None):
        node = self._explorer_selected()
        adb, serial = self._device_or_warn() if node else (None, None)
        if not adb:
            return
        folder_iid = self.explorer_tree.focus() if node["dir"] else self.explorer_tree.parent(self.explorer_tree.focus())
        folder = self.explorer_nodes.get(folder_iid, node)
        local = local or ask_open_file(parent=self, title="Upload a file to %s" % folder["path"])
        if not local:
            return
        name = os.path.basename(local)
        dest = folder["path"].rstrip("/") + "/" + name

        def work():
            if folder["run_as"]:
                tmp = "/data/local/tmp/" + name
                rc, out = run_capture([adb, "-s", serial, "push", local, tmp], timeout=600)
                if rc == 0:
                    rc, out = run_capture([adb, "-s", serial, "shell", "run-as %s cp %s %s" % (
                        folder["run_as"], shell_quote(tmp), shell_quote(dest))], timeout=60)
                    run_capture([adb, "-s", serial, "shell", "rm -f " + shell_quote(tmp)], timeout=15)
            else:
                rc, out = run_capture([adb, "-s", serial, "push", local, dest], timeout=600)
            ok = rc == 0 and "error" not in out.lower()
            self.call_ui(self.notify, "Uploaded %s" % name if ok else "Upload failed: %s" % out.strip()[-200:],
                         "t_ok" if ok else "t_error")
            if ok:
                self.call_ui(self.load_explorer_dir, folder_iid)
        threading.Thread(target=work, daemon=True).start()

    def explorer_delete(self):
        node = self._explorer_selected()
        adb, serial = self._device_or_warn() if node else (None, None)
        if not adb:
            return
        iid = self.explorer_tree.focus()
        if not self.explorer_tree.parent(iid):
            self.notify("That's a top folder; delete things inside it instead.", "t_warn")
            return
        if not messagebox.askyesno("Delete", "Delete %s from the device?\nThis can't be undone." % node["path"],
                                   parent=self):
            return
        cmd = " ".join(self._explorer_cmd(node, ["rm", "-r", shell_quote(node["path"])]))

        def work():
            rc, out = run_capture([adb, "-s", serial, "shell", cmd], timeout=60)
            ok = rc == 0 and not out.strip()
            self.call_ui(self.notify, "Deleted %s" % node["path"] if ok else "Delete failed: %s" % out.strip()[:200],
                         "t_ok" if ok else "t_error")
            if ok:
                self.call_ui(lambda: self.explorer_tree.exists(iid) and self.explorer_tree.delete(iid))
        threading.Thread(target=work, daemon=True).start()

    def _explorer_activate(self, event=None):
        iid = self.explorer_tree.focus()
        node = self.explorer_nodes.get(iid)
        if not node or node["dir"]:
            return None
        adb, serial = self._device_or_warn()
        if not adb:
            return "break"
        local_dir = os.path.join(tempfile.gettempdir(), "studio_lite_device", re.sub(r"\W", "_", serial))
        local = os.path.join(local_dir, *[p for p in node["path"].split("/") if p])
        os.makedirs(os.path.dirname(local), exist_ok=True)

        def opened():
            if os.path.isfile(local) and os.path.getsize(local) <= MAX_OPEN_BYTES:
                tab = self.tabs.get(norm_path(local))
                if tab is not None and not tab.is_modified():
                    tab.reload()
                self.open_file(local)
        self._explorer_copy_then(node, local, opened)
        return "break"

    def _explorer_copy_then(self, node, local, then):
        adb, serial = self.adb_path(quiet=True), self.get_serial()

        def work():
            if node["run_as"]:
                rc, data = run_bytes([adb, "-s", serial, "exec-out",
                                      "run-as %s cat %s" % (node["run_as"], shell_quote(node["path"]))])
                if rc == 0:
                    with open(local, "wb") as f:
                        f.write(data)
            else:
                rc, _ = run_capture([adb, "-s", serial, "pull", node["path"], local], timeout=300)
            self.call_ui(then if rc == 0 else (lambda: self.notify("Could not copy %s." % node["path"], "t_error")))
        threading.Thread(target=work, daemon=True).start()

    # ----- Terminal -----
    def _build_terminal_window(self):
        header, body = self._tool_window("terminal", "bottom", "Terminal")
        self.term_cwd_label = tk.Label(header, text="", bg=SURFACE_COLOR, fg=TEXT_SECONDARY, font=self.uf(9))
        self.term_cwd_label.pack(side="left", padx=4)
        self._icon_btn(header, "Clear", lambda: self.consoles["terminal"].clear(), "Clear", font_size=9).pack(
            side="right", padx=2)
        self._icon_btn(header, "■", self.stop_terminal, "Stop the running command (Ctrl+C)",
                       fg=TEXT_SECONDARY).pack(side="right", padx=2)
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        self.consoles["terminal"] = Console(body, self.fonts["console"], link_parser=self._parse_build_link,
                                            on_link=lambda hit: self.open_location(*hit[2:5]))
        self.consoles["terminal"].grid(row=0, column=0, sticky="nsew")
        row = tk.Frame(body, bg=BG_COLOR)
        row.grid(row=1, column=0, sticky="ew")
        tk.Label(row, text="$", bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.fonts["console"]).pack(side="left",
                                                                                              padx=(10, 4))
        self.term_entry = tk.Entry(row, bg=BG_COLOR, fg=TEXT_PRIMARY, insertbackground=TEXT_PRIMARY, relief="flat",
                                   font=self.fonts["console"], highlightthickness=0)
        self.term_entry.pack(side="left", fill="x", expand=True, pady=6)
        self.term_entry.bind("<Return>", lambda e: (self.run_terminal(self.term_entry.get()), "break")[1])
        self.term_entry.bind("<Up>", lambda e: self._term_history(-1))
        self.term_entry.bind("<Down>", lambda e: self._term_history(1))
        self.term_entry.bind("<Control-c>", lambda e: (self.stop_terminal(), "break")[1] if
                             self.procs.get("terminal") and not self.term_entry.selection_present() else None)
        self.term_history, self.term_hist_pos, self.term_cwd = [], 0, None
        self.consoles["terminal"].append([("One command at a time, no interactive programs. Try: adb devices, "
                                           "%s tasks, git log --oneline" % ("gradlew" if IS_WIN else "./gradlew"),
                                           "t_cmd")])

    def _term_history(self, step):
        if not self.term_history:
            return "break"
        self.term_hist_pos = max(0, min(len(self.term_history), self.term_hist_pos + step))
        self.term_entry.delete(0, "end")
        if self.term_hist_pos < len(self.term_history):
            self.term_entry.insert(0, self.term_history[self.term_hist_pos])
        return "break"

    def terminal_cwd(self):
        cwd = self.term_cwd if self.term_cwd and os.path.isdir(self.term_cwd) else None
        return cwd or self.project_path or os.path.expanduser("~")

    def _update_term_label(self):
        self.term_cwd_label.configure(text=self.terminal_cwd())

    def run_terminal(self, command):
        command = command.strip()
        console = self.consoles["terminal"]
        if not command:
            return
        if self.procs.get("terminal"):
            self.notify("A command is still running (■ to stop it).", "t_warn")
            return
        self.term_entry.delete(0, "end")
        if not self.term_history or self.term_history[-1] != command:
            self.term_history.append(command)
        self.term_hist_pos = len(self.term_history)
        cwd = self.terminal_cwd()
        console.append([("%s $ %s" % (os.path.basename(cwd) or cwd, command), "t_cmd")])
        if command in ("clear", "cls"):
            console.clear()
            return
        m = re.match(r"^cd(?:\s+(.*))?$", command)
        if m:
            target = os.path.expanduser((m.group(1) or "~").strip().strip('"'))
            new = os.path.normpath(os.path.join(cwd, target))
            if os.path.isdir(new):
                self.term_cwd = new
            else:
                console.append([("cd: no such folder: %s" % target, "t_error")])
            self._update_term_label()
            return
        env = self.gradle_env()
        adb = self.adb_path(quiet=True)
        extra = [os.path.dirname(adb)] if adb else []
        env["PATH"] = os.pathsep.join(extra + [env.get("PATH", "")])
        if IS_WIN:
            # one string, so the command line reaches cmd exactly as typed (quotes included); /s strips only
            # the outer quotes we add
            args = 'cmd /d /s /c "%s"' % command
        else:
            args = [os.environ.get("SHELL") or "/bin/sh", "-c", command]
        try:
            proc = subprocess.Popen(args, cwd=cwd, env=env, **popen_kwargs())
        except OSError as e:
            console.append([("Could not run: %s" % e, "t_error")])
            return
        self.procs["terminal"] = proc
        self.show_tool("terminal")

        def pump():
            batch, last = [], time.time()
            for line in proc.stdout:
                batch.append((line.rstrip("\r\n"), None))
                if time.time() - last > 0.1 or len(batch) > 200:
                    self.call_ui(console.append, batch)
                    batch, last = [], time.time()
            rc = proc.wait()
            batch.append(("[exit code %d]" % rc, "t_ok" if rc == 0 else "t_error"))
            self.call_ui(console.append, batch)
            self.call_ui(lambda: self.procs.get("terminal") is proc and self.procs.pop("terminal", None))
        threading.Thread(target=pump, daemon=True).start()

    def stop_terminal(self):
        proc = self.procs.pop("terminal", None)
        if proc is not None:
            kill_process_tree(proc)
            self.consoles["terminal"].append([("^C", "t_warn")])

