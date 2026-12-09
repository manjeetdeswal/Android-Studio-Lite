"""Emulator launcher: list the Android Virtual Devices and start one with low-RAM settings."""

import os
import re
import subprocess
import tempfile
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

import customtkinter as ctk

from .config import (BG_COLOR, BUTTON_HOVER, ERROR_TEXT, IS_WIN, NO_WINDOW, PRIMARY_COLOR, PRIMARY_HOVER,
                     RUN_GREEN, SURFACE_COLOR, SURFACE_ELEVATED, TEXT_PRIMARY, TEXT_SECONDARY)
from . import toolpaths
from .ram import memory_snapshot
from .util import ensure_adb_server, run_capture

RAM_CHOICES = (1536, 2048, 3072, 4096)
GRAPHICS = {"Automatic": "auto", "Hardware (GPU)": "host", "Software (no GPU)": "swiftshader_indirect"}
EMULATOR_OVERHEAD_MB = 700        # the emulator process itself, on top of the guest RAM
GRADLE_ESTIMATE_MB = 1500         # a Gradle + Kotlin build when none is running yet


def find_emulator(project):
    return toolpaths.resolve("emulator", project)


def avd_home():
    env = os.environ.get
    if env("ANDROID_AVD_HOME"):
        return env("ANDROID_AVD_HOME")
    if env("ANDROID_USER_HOME"):
        return os.path.join(env("ANDROID_USER_HOME"), "avd")
    if env("ANDROID_EMULATOR_HOME"):
        return os.path.join(env("ANDROID_EMULATOR_HOME"), "avd")
    return os.path.join(os.path.expanduser("~"), ".android", "avd")


def read_ini(path):
    values = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if "=" in line and not line.lstrip().startswith("#"):
                    k, v = line.split("=", 1)
                    values[k.strip()] = v.strip()
    except OSError:
        pass
    return values


def avd_info(name):
    """{'name', 'display', 'api', 'ram', 'abi'} from the AVD's config.ini (fields may be missing)."""
    home = avd_home()
    folder = read_ini(os.path.join(home, name + ".ini")).get("path") or os.path.join(home, name + ".avd")
    cfg = read_ini(os.path.join(folder, "config.ini"))
    ram = re.match(r"(\d+)\s*([MG]?)", cfg.get("hw.ramSize", ""), re.I)
    ram_mb = (int(ram.group(1)) * (1024 if ram.group(2).upper() == "G" else 1)) if ram else None
    api = re.search(r"android-(\d+)", cfg.get("image.sysdir.1", "")) or re.search(r"(\d+)", cfg.get("target", ""))
    return {"name": name, "display": cfg.get("avd.ini.displayname") or name.replace("_", " "),
            "api": api.group(1) if api else "", "ram": ram_mb, "abi": cfg.get("abi.type", "")}


def list_avds(emulator):
    rc, out = run_capture([emulator, "-list-avds"], timeout=20)
    if rc != 0:
        return []
    return [l.strip() for l in out.splitlines()
            if l.strip() and not l.startswith(("INFO", "WARNING", "ERROR", "|")) and " " not in l.strip()]


def emulator_args(emulator, name, ram_mb, graphics="auto", cold_boot=False, save_snapshot=False,
                  wipe=False, no_audio=True):
    args = [emulator, "-avd", name, "-memory", str(ram_mb), "-gpu", graphics, "-no-boot-anim"]
    if cold_boot:
        args.append("-no-snapshot-load")
    if not save_snapshot:
        args.append("-no-snapshot-save")     # saving a snapshot on exit writes GBs and takes time
    if wipe:
        args.append("-wipe-data")
    if no_audio:
        args.append("-no-audio")
    return args


def ram_advice(ram_mb, snapshot=None):
    """(fits, message) for running an emulator with ram_mb next to a Gradle build."""
    snap = snapshot or memory_snapshot()
    if not snap.get("total") or snap.get("used") is None:
        return True, ""
    free_mb = (snap["total"] - snap["used"]) / 1024 ** 2
    gradle_mb = (snap.get("gradle", 0) + snap.get("kotlin", 0)) / 1024 ** 2
    need = ram_mb + EMULATOR_OVERHEAD_MB + (0 if gradle_mb else GRADLE_ESTIMATE_MB)
    if free_mb >= need:
        return True, "%.1f GB free: enough for this emulator and a build." % (free_mb / 1024)
    return False, ("Only %.1f GB free, this emulator plus a build needs about %.1f GB. Close browser tabs, "
                   "pick less RAM, or use a real phone with Mirror Screen." % (free_mb / 1024, need / 1024))


class EmulatorMixin:
    def _build_emulator_section(self, body, row):
        """The 'Virtual devices' list at the bottom of the Device Manager window."""
        frame = tk.Frame(body, bg=SURFACE_COLOR)
        frame.grid(row=row, column=0, sticky="nsew", padx=6)
        frame.grid_columnconfigure(0, weight=1)
        head = tk.Frame(frame, bg=SURFACE_COLOR)
        head.grid(row=0, column=0, sticky="ew")
        tk.Label(head, text="Virtual devices", bg=SURFACE_COLOR, fg=TEXT_PRIMARY,
                 font=self.uf(10, "bold")).pack(side="left", padx=4, pady=(6, 2))
        self._icon_btn(head, "↻", self.refresh_emulators, "Refresh the emulator list").pack(side="right")
        self.avd_tree = ttk.Treeview(frame, selectmode="browse", show="headings", columns=("name", "info"),
                                     height=4)
        self.avd_tree.heading("name", text="Emulator", anchor="w")
        self.avd_tree.heading("info", text="", anchor="w")
        self.avd_tree.column("name", width=150, anchor="w")
        self.avd_tree.column("info", width=110, anchor="w")
        self.avd_tree.grid(row=1, column=0, sticky="nsew")
        self.avd_tree.tag_configure("running", foreground=RUN_GREEN)
        self.avd_tree.bind("<Double-1>", lambda e: self.start_emulator_dialog())
        self.avd_tree.bind("<Return>", lambda e: self.start_emulator_dialog())
        buttons = tk.Frame(frame, bg=SURFACE_COLOR)
        buttons.grid(row=2, column=0, sticky="ew", pady=(4, 0))
        ctk.CTkButton(buttons, text="▶ Start", width=80, height=26, corner_radius=4, fg_color=SURFACE_ELEVATED,
                      hover_color=BUTTON_HOVER, text_color=TEXT_PRIMARY, font=self.cf(10),
                      command=self.start_emulator_dialog).pack(side="left", padx=(0, 4))
        ctk.CTkButton(buttons, text="■ Stop", width=70, height=26, corner_radius=4, fg_color=SURFACE_ELEVATED,
                      hover_color=BUTTON_HOVER, text_color=TEXT_PRIMARY, font=self.cf(10),
                      command=self.stop_emulator).pack(side="left")
        self.avds = {}                 # name -> info
        self.running_avds = {}         # name -> adb serial
        self.after(1200, self.refresh_emulators)

    def refresh_emulators(self):
        emulator = find_emulator(self.project_path)

        def work():
            names = list_avds(emulator) if emulator else []
            infos = {n: avd_info(n) for n in names}
            self.call_ui(self._show_emulators, emulator, infos)
        threading.Thread(target=work, daemon=True).start()

    def _show_emulators(self, emulator, infos):
        self.avds = infos
        tree = self.avd_tree
        tree.delete(*tree.get_children())
        if not emulator:
            tree.insert("", "end", iid="__none__", values=("No emulator installed", "SDK Manager"))
            return
        if not infos:
            tree.insert("", "end", iid="__none__", values=("No virtual devices", "create one in AS"))
            return
        for name, info in infos.items():
            serial = self.running_avds.get(name)
            detail = "Running" if serial else " ".join(x for x in (
                "API " + info["api"] if info["api"] else "", "%.1f GB" % (info["ram"] / 1024) if info["ram"] else "")
                if x)
            tree.insert("", "end", iid=name, values=(info["display"], detail), tags=("running",) if serial else ())

    def _update_running_avds(self, running):
        """running: {avd name: serial} from the device refresh."""
        self.running_avds = running
        if getattr(self, "avds", None):
            self._show_emulators(True, self.avds)

    def _selected_avd(self):
        name = self.avd_tree.focus() or (self.avd_tree.selection() or [""])[0]
        if name in self.avds:
            return name
        if len(self.avds) == 1:
            return next(iter(self.avds))
        return None

    def start_emulator_dialog(self, name=None):
        name = name or self._selected_avd()
        emulator = find_emulator(self.project_path)
        if not emulator:
            self.notify("The Android Emulator wasn't found: install it (Tools > SDK Manager) or choose it in "
                        "Tools > SDK, JDK & Tool Paths.", "t_warn")
            return
        if not name:
            self.notify("Pick an emulator in Device Manager first.", "t_warn")
            self.show_tool("devices")
            return
        if name in self.running_avds:
            self.notify("%s is already running." % self.avds[name]["display"])
            return
        info = self.avds.get(name) or avd_info(name)
        win = self._dialog("Start %s" % info["display"], 470, 380)
        frame = tk.Frame(win, bg=BG_COLOR)
        frame.pack(fill="both", expand=True, padx=20, pady=14)
        frame.grid_columnconfigure(1, weight=1)
        tk.Label(frame, text=info["display"], bg=BG_COLOR, fg=TEXT_PRIMARY, font=self.uf(12, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w")
        tk.Label(frame, text="Low-RAM settings for 8 GB laptops. They apply to this start only.", bg=BG_COLOR,
                 fg=TEXT_SECONDARY, font=self.uf(9)).grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 10))
        default_ram = min(info["ram"] or 2048, 2048)
        ram_var = ctk.StringVar(value="%.1f GB" % (default_ram / 1024))
        gfx_var = ctk.StringVar(value="Automatic")
        boot_var = ctk.StringVar(value="Quick boot")
        save_var, audio_var, wipe_var = tk.BooleanVar(value=False), tk.BooleanVar(value=True), tk.BooleanVar()
        ram_values = ["%.1f GB" % (r / 1024) for r in RAM_CHOICES]
        for i, (label, widget) in enumerate((
                ("Memory", ctk.CTkOptionMenu(frame, values=ram_values, variable=ram_var, command=lambda v: check())),
                ("Graphics", ctk.CTkOptionMenu(frame, values=list(GRAPHICS), variable=gfx_var)),
                ("Boot", ctk.CTkSegmentedButton(frame, values=["Quick boot", "Cold boot"], variable=boot_var,
                                                selected_color=PRIMARY_COLOR, selected_hover_color=PRIMARY_HOVER)),
        ), start=2):
            tk.Label(frame, text=label, bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.uf(10)).grid(row=i, column=0,
                                                                                            sticky="w", pady=4)
            if isinstance(widget, ctk.CTkOptionMenu):
                widget.configure(fg_color=SURFACE_COLOR, button_color=SURFACE_COLOR,
                                 button_hover_color=SURFACE_ELEVATED, text_color=TEXT_PRIMARY)
            widget.grid(row=i, column=1, sticky="ew", pady=4, padx=(10, 0))
        for i, (text, var) in enumerate((("Save a Quick Boot snapshot when it closes (uses disk + time)", save_var),
                                         ("No audio (saves CPU)", audio_var),
                                         ("Wipe data (factory reset)", wipe_var)), start=5):
            ctk.CTkCheckBox(frame, text=text, variable=var, onvalue=True, offvalue=False, checkbox_width=16,
                            checkbox_height=16, font=self.cf(10)).grid(row=i, column=0, columnspan=2, sticky="w",
                                                                      pady=2)
        advice = tk.Label(frame, text="", bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.uf(9), justify="left",
                          wraplength=self.px(420))
        advice.grid(row=8, column=0, columnspan=2, sticky="w", pady=(10, 0))

        def ram_mb():
            return RAM_CHOICES[ram_values.index(ram_var.get())] if ram_var.get() in ram_values else 2048

        def check():
            fits, msg = ram_advice(ram_mb())
            advice.configure(text=msg, fg=TEXT_SECONDARY if fits else ERROR_TEXT)

        def start():
            if wipe_var.get() and not messagebox.askyesno(
                    "Wipe data", "Erase everything on %s?" % info["display"], parent=win):
                return
            args = emulator_args(emulator, name, ram_mb(), GRAPHICS[gfx_var.get()],
                                 cold_boot=boot_var.get() == "Cold boot", save_snapshot=save_var.get(),
                                 wipe=wipe_var.get(), no_audio=audio_var.get())
            win.destroy()
            self.launch_emulator(name, args)
        check()
        ctk.CTkButton(win, text="Start", width=90, fg_color=PRIMARY_COLOR, hover_color=PRIMARY_HOVER,
                      command=start).pack(side="right", padx=20, pady=(0, 14))
        ctk.CTkButton(win, text="Cancel", width=80, fg_color=SURFACE_ELEVATED, hover_color=BUTTON_HOVER,
                      text_color=TEXT_PRIMARY, command=win.destroy).pack(side="right", pady=(0, 14))
        self._emulator_ui = (win, ram_var, gfx_var, boot_var, save_var, audio_var, wipe_var, advice, start)

    def launch_emulator(self, name, args):
        """Start the emulator in its own process group and wait until it has booted. Closing Studio Lite shuts it
        down (see LiteIDE.stop_child_processes)."""
        log_path = os.path.join(tempfile.gettempdir(), "studio_lite_emulator_%s.log" % re.sub(r"\W", "_", name))
        display = (self.avds.get(name) or {}).get("display", name)
        self.log("$ " + " ".join(args), "t_cmd")
        try:
            log = open(log_path, "w", encoding="utf-8", errors="replace")
            kw = {"creationflags": 0x00000008 | 0x00000200 | NO_WINDOW} if IS_WIN else {"start_new_session": True}
            proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, **kw)
        except OSError as e:
            self.notify("Could not start the emulator: %s" % e, "t_error")
            return
        self.emulator_procs = getattr(self, "emulator_procs", {})
        self.emulator_procs[name] = proc
        self.notify("Starting %s... (it shows up in the device list when it has booted)" % display)
        adb = self.adb_path(quiet=True)

        def wait():
            deadline = time.time() + 300
            serial = None
            while time.time() < deadline and proc.poll() is None:
                time.sleep(2)
                if not adb:
                    continue
                running = self.find_running_avds(adb)
                serial = running.get(name)
                if serial:
                    rc, out = run_capture([adb, "-s", serial, "shell", "getprop", "sys.boot_completed"], timeout=10)
                    if out.strip() == "1":
                        self.call_ui(self._emulator_ready, name, serial)
                        return
            log.close()
            if proc.poll() is not None:
                try:
                    tail = open(log_path, encoding="utf-8", errors="replace").read().strip().splitlines()[-6:]
                except OSError:
                    tail = []
                for line in tail:
                    self.emit(line, "t_error")
                self.call_ui(self.notify, "%s stopped (exit code %s). See the Build window." % (
                    display, proc.returncode), "t_error")
            else:
                self.call_ui(self.notify, "%s is taking long to boot..." % display, "t_warn")
        threading.Thread(target=wait, daemon=True).start()

    def _emulator_ready(self, name, serial):
        display = (self.avds.get(name) or {}).get("display", name)
        self.notify("%s is ready." % display, "t_ok")
        self.preferred_serial = serial       # select it once the device list has it
        self.refresh_devices()

    def find_running_avds(self, adb):
        """{avd name: serial} of the emulators adb can see."""
        ensure_adb_server(adb)
        rc, out = run_capture([adb, "devices"], timeout=15)
        running = {}
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[0].startswith("emulator-"):
                rc, name = run_capture([adb, "-s", parts[0], "emu", "avd", "name"], timeout=10)
                first = (name.strip().splitlines() or [""])[0].strip()
                if rc == 0 and first and first != "OK":
                    running[first] = parts[0]
        return running

    def stop_emulator(self):
        name = self._selected_avd()
        serial = self.running_avds.get(name) if name else None
        if not serial:
            self.notify("Select a running emulator to stop.", "t_warn")
            return
        adb = self.adb_path()
        if not adb:
            return

        def work():
            run_capture([adb, "-s", serial, "emu", "kill"], timeout=20)
            time.sleep(1)
            self.call_ui(self.refresh_devices)
        threading.Thread(target=work, daemon=True).start()
        self.notify("Stopping %s..." % self.avds.get(name, {}).get("display", name))
