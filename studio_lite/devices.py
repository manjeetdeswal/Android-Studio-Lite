"""adb devices, Wi-Fi pairing, Logcat (with crash finder) and scrcpy screen mirroring."""

import glob
import os
import re
import shutil
import subprocess
import threading
import time
import webbrowser
from tkinter import filedialog, messagebox

import customtkinter as ctk

from .config import (APP_NAME, BUTTON_HOVER, DANGER, DANGER_HOVER, IS_WIN, LOGCAT_LEVELS, NO_DEVICE, ON_ACCENT,
                     PRIMARY_COLOR, SURFACE_ELEVATED, TEXT_PRIMARY, save_settings)
from .highlight import LOGCAT_RE
from .util import (ensure_adb_server, find_adb, kill_process_tree, popen_kwargs, run_capture)
from .widgets import logcat_tag

SCRCPY_URL = "https://github.com/Genymobile/scrcpy/releases"


class DeviceMixin:
    # ======================================================================
    # devices
    # ======================================================================
    def adb_path(self, quiet=False):
        adb = find_adb(self.project_path)
        if not adb and not quiet:
            self.log("adb not found. Install Android SDK Platform-Tools and add its folder to PATH "
                     "(or set ANDROID_HOME).", "t_error")
        return adb

    def get_serial(self):
        return self.devices.get(self.selected_device.get())

    def refresh_devices(self):
        adb = self.adb_path(quiet=self._adb_warned)
        if not adb:
            self._adb_warned = True
            self.update_device_ui([])
            return

        def task():
            ensure_adb_server(adb)
            rc, out = run_capture([adb, "devices", "-l"], timeout=15)
            rows = []
            if rc != 0:
                self.emit("adb devices failed: %s" % out.strip(), "t_error")
            for line in out.splitlines()[1:]:
                parts = line.split()
                if len(parts) < 2:
                    continue
                serial, state = parts[0], parts[1]
                model = next((p.split(":", 1)[1] for p in parts[2:] if p.startswith("model:")), "")
                rows.append(("%s (%s)" % (model.replace("_", " "), serial) if model else serial, serial, state))
            running = self.find_running_avds(adb) if any(r[1].startswith("emulator-") for r in rows) else {}
            self.call_ui(self.update_device_ui, rows)
            self.call_ui(self._update_running_avds, running)
        threading.Thread(target=task, daemon=True).start()

    def update_device_ui(self, rows):
        self.device_rows = rows
        self.devices = {label: serial for label, serial, state in rows if state == "device"}
        labels = list(self.devices) or [NO_DEVICE]
        self.device_dropdown.configure(values=labels)
        preferred = getattr(self, "preferred_serial", None)       # e.g. an emulator that just booted
        if preferred and preferred in self.devices.values():
            self.selected_device.set(next(l for l, s in self.devices.items() if s == preferred))
            self.preferred_serial = None
        elif self.selected_device.get() not in labels:
            self.selected_device.set(labels[0])
        tree = self.device_tree
        tree.delete(*tree.get_children())
        status_text = {"device": "Online", "unauthorized": "Unauthorized - allow USB debugging on the phone",
                       "offline": "Offline - reconnect"}
        current = self.get_serial()
        for label, serial, state in rows:
            tag = "selected_dev" if serial == current else ("" if state == "device" else "bad")
            tree.insert("", "end", iid=serial, values=(label, status_text.get(state, state)), tags=(tag,))
        self._on_device_selected(self.selected_device.get(), restart=False)

    def _on_device_selected(self, label=None, restart=True):
        serial = self.get_serial()
        self.logcat_device_label.configure(text=self.selected_device.get() if serial else "no device")
        if restart and self.active_tool.get("right") == "explorer":
            self.refresh_explorer()
        for label_, s, state in self.device_rows:
            if self.device_tree.exists(s):
                self.device_tree.item(s, tags=("selected_dev" if s == serial else ("" if state == "device" else "bad"),))
        if restart and self.logcat_on:
            self.restart_logcat()

    def connect_wifi_adb(self):
        dialog = ctk.CTkInputDialog(title="Pair Devices Using Wi-Fi",
                                    text="Connect:   192.168.1.15:5555\n"
                                         "Pair (Android 11+):   192.168.1.15:37099 123456")
        value = (dialog.get_input() or "").strip()
        if not value:
            return
        parts = value.split()
        if (len(parts) > 2 or not re.fullmatch(r"[\w.\-]+(:\d{1,5})?", parts[0])
                or (len(parts) == 2 and not (parts[1].isdigit() and ":" in parts[0]))):
            self.notify("Use IP:PORT to connect, or IP:PORT CODE to pair.", "t_error")
            return
        adb = self.adb_path()
        if not adb:
            return
        target = parts[0] if ":" in parts[0] else parts[0] + ":5555"
        self.show_tool("build")

        def job():
            ensure_adb_server(adb)
            if len(parts) == 2:
                if self._stream([adb, "pair", target, parts[1]]) == 0:
                    self.emit("Paired. Now connect using the IP:PORT shown on the main 'Wireless debugging' "
                              "screen (it's a different port from pairing).", "t_ok")
                return
            self._stream([adb, "connect", target])
            self.call_ui(self.refresh_devices)
        self._start_job("wifi-adb", job)

    # ======================================================================
    # Logcat
    # ======================================================================
    def _logcat_pass(self, line):
        if self._logcat_min:
            m = LOGCAT_RE.match(line)
            if m and "VDIWEF".index(m.group(1)) < self._logcat_min:
                return False
        if self._logcat_rx is not None:
            return bool(self._logcat_rx.search(line))
        return not self._logcat_text or self._logcat_text in line.lower()

    def _on_logcat_filter(self):
        self._logcat_min = LOGCAT_LEVELS.index(self.logcat_level.get())
        text = self.logcat_filter.get().strip()
        self._logcat_text, self._logcat_rx = text.lower(), None
        self.logcat_filter.configure(border_color=SURFACE_ELEVATED)
        if self.logcat_regex.get() and text:
            try:
                self._logcat_rx = re.compile(text, re.IGNORECASE)
            except re.error:
                self.logcat_filter.configure(border_color=DANGER)     # bad regex: show everything until fixed
                self._logcat_text = ""
        self._refill_logcat()

    def _refill_logcat(self):
        console = self.consoles["logcat"]
        console.clear()       # re-filter what we already have, like Android Studio
        console.append([(l, self.logcat_line_tag(l)) for l in self.logcat_buffer if self._logcat_pass(l)])

    def toggle_logcat_regex(self):
        self.logcat_regex.set(not self.logcat_regex.get())
        self.logcat_regex_btn.configure(fg_color=PRIMARY_COLOR if self.logcat_regex.get() else SURFACE_ELEVATED,
                                        text_color=ON_ACCENT if self.logcat_regex.get() else TEXT_PRIMARY)
        self._on_logcat_filter()

    def toggle_logcat_pause(self):
        self.logcat_paused = not self.logcat_paused
        if self.logcat_paused:
            self.logcat_paused_count = 0
            self.logcat_pause_btn.configure(text="\u25b6 Resume")
        else:
            self.logcat_pause_btn.configure(text="\u23f8 Pause")
            self._refill_logcat()

    def save_logcat(self, path=None):
        lines = [l for l in self.logcat_buffer if self._logcat_pass(l)]
        if not lines:
            self.notify("Nothing to save.", "t_warn")
            return
        path = path or filedialog.asksaveasfilename(
            parent=self, defaultextension=".txt", initialfile="logcat_%s.txt" % time.strftime("%Y%m%d_%H%M%S"),
            filetypes=[("Text", "*.txt"), ("All files", "*")])
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write("\n".join(lines) + "\n")
        except OSError as e:
            self.notify("Could not save: %s" % e, "t_error")
            return
        self.notify("Saved %d Logcat lines to %s" % (len(lines), os.path.basename(path)), "t_ok")

    def logcat_target(self):
        """None for all apps, else the package whose logs to show."""
        choice = self.logcat_package_var.get()
        if choice == "All apps":
            return None
        if choice == "My app":
            return self.get_application_id()
        return choice

    def _on_logcat_apponly(self):
        choice = self.logcat_package_var.get()
        self.logcat_apponly.set(choice == "My app")
        self.settings["logcat_app_only"] = choice == "My app"
        self.settings["logcat_package"] = choice
        save_settings(self.settings)
        if self.logcat_on:
            self.restart_logcat()

    def _set_logcat_packages(self, packages):
        current = self.logcat_package_var.get()
        values = ["My app", "All apps"] + sorted(p for p in packages if p)
        if current not in values:
            values.append(current)
        self.logcat_app_menu.configure(values=values)

    def clear_logcat(self):
        self.logcat_buffer.clear()
        self.consoles["logcat"].clear()
        self.crash_count = 0
        self.crash_label.configure(text="")

    # ----- crash finder -----
    def logcat_line_tag(self, line):
        return "crash" if "FATAL EXCEPTION" in line else logcat_tag(line)

    def _scan_for_crashes(self, lines):
        for i, line in enumerate(lines):
            if "FATAL EXCEPTION" not in line:
                continue
            self.crash_count = getattr(self, "crash_count", 0) + 1
            reason = ""
            for nxt in lines[i + 1:i + 6]:
                m = re.search(r"\b((?:[a-z_][\w$]*\.)+[A-Z][\w$]*(?:Exception|Error)\b.*)$", nxt)
                if m:
                    reason = m.group(1)
                    break
            self.crash_label.configure(text="\u26a0 %d crash%s" % (self.crash_count,
                                                                     "" if self.crash_count == 1 else "es"))
            self.notify("App crashed: %s  (Logcat: click the underlined line to see the code)"
                        % (reason or "FATAL EXCEPTION"), "t_error")

    def jump_to_crash(self):
        self.show_tool("logcat")
        t = self.consoles["logcat"].text
        pos = t.search("FATAL EXCEPTION", "end", backwards=True)
        if pos:
            t.see(pos)
            t.tag_remove("sel", "1.0", "end")
            t.tag_add("sel", "%s linestart" % pos, "%s lineend" % pos)

    def toggle_logcat(self):
        if self.logcat_on:
            self.stop_logcat()
        else:
            self.start_logcat()

    def restart_logcat(self):
        if self.logcat_on:
            self.stop_logcat()
        self.start_logcat()

    def start_logcat(self):
        serial = self.get_serial()
        if not serial:
            self.notify("No device selected for Logcat.", "t_warn")
            return
        adb = self.adb_path()
        if not adb:
            return
        self.logcat_on = True
        self._logcat_gen += 1
        gen = self._logcat_gen
        if self.active_tool["bottom"] != "logcat":
            self.show_tool("logcat")
        target_choice = self.logcat_package_var.get()
        target = self.logcat_target()
        self.btn_logcat.configure(text="■ Stop", fg_color=DANGER, hover_color=DANGER_HOVER, text_color=ON_ACCENT)

        def info(text, tag=None):
            self.out_q.put(("logcat", gen, "--- %s" % text))

        def job():
            ensure_adb_server(adb)
            # -T 200: start from the last 200 lines (keeps a recent crash visible) without
            # wiping the device's log buffer like 'logcat -c' does.
            args = [adb, "-s", serial, "logcat", "-v", "threadtime", "-T", "200"]
            rc, pkgs = run_capture([adb, "-s", serial, "shell", "pm", "list", "packages", "-3"], timeout=15)
            if rc == 0:
                self.call_ui(self._set_logcat_packages,
                             [l.split(":", 1)[1].strip() for l in pkgs.splitlines() if l.startswith("package:")])
            if target:
                pid = run_capture([adb, "-s", serial, "shell", "pidof", "-s", target], timeout=10)[1].strip()
                if pid.isdigit():
                    args.append("--pid=" + pid)
                    info("showing only %s (pid %s)" % (target, pid))
                else:
                    info("%s isn't running - showing all logs (%s)" % (
                        target, "Run the app to filter" if target_choice == "My app" else "start it on the device"))
            if not self.logcat_on or gen != self._logcat_gen:
                return
            try:
                proc = subprocess.Popen(args, **popen_kwargs())
            except OSError as e:
                info("could not start logcat: %s" % e)
                return
            self.procs["logcat"] = proc
            if not self.logcat_on or gen != self._logcat_gen:   # Stop was clicked meanwhile
                kill_process_tree(proc)
                return
            for line in proc.stdout:
                self.out_q.put(("logcat", gen, line.rstrip("\r\n")))
            proc.wait()
            if gen == self._logcat_gen and self.logcat_on:
                info("logcat ended (device disconnected?)")

        def wrapper():
            try:
                job()
            finally:
                self.call_ui(self._logcat_finished, gen)
        threading.Thread(target=wrapper, daemon=True).start()

    def stop_logcat(self):
        self.logcat_on = False
        self._logcat_gen += 1            # drop lines still in the queue from the old session
        kill_process_tree(self.procs.pop("logcat", None))
        self.btn_logcat.configure(text="▶ Start", fg_color=SURFACE_ELEVATED, hover_color=BUTTON_HOVER,
                                   text_color=TEXT_PRIMARY)

    def _logcat_finished(self, gen):
        if gen == self._logcat_gen:     # ignore an older session finishing after a restart
            self.logcat_on = False
            self.procs.pop("logcat", None)
            self.btn_logcat.configure(text="▶ Start", fg_color=SURFACE_ELEVATED, hover_color=BUTTON_HOVER,
                                   text_color=TEXT_PRIMARY)

    # ----- screen mirroring (scrcpy) -----
    def find_scrcpy(self):
        saved = self.settings.get("scrcpy_path")
        if saved and os.path.isfile(saved):
            return saved
        found = shutil.which("scrcpy")
        if found:
            return found
        patterns = []
        home = os.path.expanduser("~")
        if IS_WIN:
            for base in (os.environ.get("LOCALAPPDATA", ""), home, os.path.join(home, "Downloads"),
                         os.path.join(home, "Desktop"), "C:\\", os.environ.get("ProgramFiles", "")):
                if base:
                    patterns += [os.path.join(base, "scrcpy*", "scrcpy.exe"),
                                 os.path.join(base, "scrcpy*", "scrcpy*", "scrcpy.exe")]
        else:
            patterns += [os.path.join(home, "scrcpy*", "scrcpy"), "/snap/bin/scrcpy", "/usr/local/bin/scrcpy"]
        for pat in patterns:
            hits = sorted(glob.glob(pat), reverse=True)        # newest version folder first
            if hits:
                return hits[0]
        return None

    def mirror_screen(self):
        serial = self.get_serial()
        if not serial:
            self.notify("Connect a phone first (Device Manager).", "t_warn")
            self.show_tool("devices")
            return
        scrcpy = self.find_scrcpy()
        if not scrcpy:
            ans = messagebox.askyesnocancel(
                "scrcpy not found",
                "Mirror Screen uses scrcpy: free, about 30-50 MB of RAM, and lets you use your real phone "
                "instead of a 2-4 GB emulator.\n\n"
                "Yes - I already downloaded it, let me choose scrcpy%s\n"
                "No - open the download page\n" % (".exe" if IS_WIN else ""), parent=self)
            if ans is None:
                return
            if not ans:
                webbrowser.open(SCRCPY_URL)
                return
            path = filedialog.askopenfilename(parent=self, title="Choose scrcpy",
                                              filetypes=[("scrcpy", "scrcpy.exe" if IS_WIN else "scrcpy"),
                                                         ("All files", "*")])
            if not path:
                return
            self.settings["scrcpy_path"] = path
            save_settings(self.settings)
            scrcpy = path
        env = os.environ.copy()
        adb = self.adb_path(quiet=True)
        if adb:
            env["ADB"] = adb          # make scrcpy use the same adb as the IDE (avoids adb version fights)
        label = self.selected_device.get()
        args = [scrcpy, "-s", serial, "--max-size", "1024", "--max-fps", "30", "--stay-awake",
                "--window-title", "%s - %s" % (label, APP_NAME)]
        self.notify("Mirroring %s... (close the scrcpy window to stop)" % label)
        self._start_job("scrcpy", lambda: self._stream(args, env=env, key="scrcpy"))
