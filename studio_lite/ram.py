"""RAM meter in the status bar: system memory plus what Gradle and the Kotlin daemon are using."""

import os
import signal
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox

from .config import CONSOLE_COLORS, IS_WIN, NO_WINDOW, SURFACE_COLOR, TEXT_SECONDARY

try:
    import psutil
except ImportError:      # optional: without it we still show system RAM
    psutil = None

GRADLE_MARKERS = ("GradleDaemon", "GradleWrapperMain", "gradle-launcher")
KOTLIN_MARKERS = ("KotlinCompileDaemon",)
REFRESH_SECONDS = 5


def _classify(cmdline):
    if any(m in cmdline for m in KOTLIN_MARKERS):
        return "kotlin"
    if any(m in cmdline for m in GRADLE_MARKERS):
        return "gradle"
    return None


def _system_memory():
    """(total, available) bytes, or (None, None)."""
    if psutil is not None:
        vm = psutil.virtual_memory()
        return vm.total, vm.available
    if sys.platform.startswith("linux"):
        info = {}
        try:
            with open("/proc/meminfo") as f:
                for line in f:
                    k, v = line.split(":", 1)
                    info[k] = int(v.split()[0]) * 1024
            return info["MemTotal"], info.get("MemAvailable", info.get("MemFree", 0))
        except (OSError, KeyError, ValueError):
            return None, None
    if IS_WIN:
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        st = MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(st)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return st.ullTotalPhys, st.ullAvailPhys
    return None, None


def _build_processes():
    """[(pid, kind, rss_bytes)] for Gradle / Kotlin daemons. Empty if we can't tell."""
    found, me = [], os.getpid()
    if psutil is not None:
        for p in psutil.process_iter(["pid", "cmdline", "memory_info"]):
            try:
                if p.info["pid"] == me or not p.info["cmdline"]:
                    continue
                kind = _classify(" ".join(p.info["cmdline"]))
                if kind:
                    found.append((p.info["pid"], kind, p.info["memory_info"].rss))
            except (psutil.Error, TypeError, AttributeError):
                continue
        return found
    if sys.platform.startswith("linux"):
        page = os.sysconf("SC_PAGE_SIZE")
        for pid in filter(str.isdigit, os.listdir("/proc")):
            try:
                with open("/proc/%s/cmdline" % pid, "rb") as f:
                    cmd = f.read().replace(b"\0", b" ").decode("utf-8", "replace")
                kind = _classify(cmd)
                if kind and int(pid) != me:
                    with open("/proc/%s/statm" % pid) as f:
                        found.append((int(pid), kind, int(f.read().split()[1]) * page))
            except (OSError, ValueError, IndexError):
                continue
    return found


def memory_snapshot():
    total, avail = _system_memory()
    procs = _build_processes()
    return {
        "total": total, "used": (total - avail) if total else None,
        "gradle": sum(r for _, k, r in procs if k == "gradle"),
        "kotlin": sum(r for _, k, r in procs if k == "kotlin"),
        "procs": procs, "detailed": psutil is not None or sys.platform.startswith("linux"),
    }


def _gb(n):
    return "%.1f" % (n / 1024 ** 3)


def kill_pid(pid):
    try:
        if psutil is not None:
            psutil.Process(pid).kill()
        elif IS_WIN:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        else:
            os.kill(pid, signal.SIGKILL)
        return True
    except Exception:
        return False


class RamMixin:
    def _build_ram_meter(self, bar):
        self.ram_label = tk.Label(bar, text="RAM ...", bg=SURFACE_COLOR, fg=TEXT_SECONDARY, font=self.uf(9),
                                  padx=8, cursor="hand2")
        self.ram_label.bind("<Button-1>", lambda e: self._ram_menu())
        self.ram_snapshot = None
        self._ram_running = True
        threading.Thread(target=self._ram_loop, daemon=True).start()

    def _ram_loop(self):
        while self._ram_running:
            try:
                self.call_ui(self._update_ram, memory_snapshot())
            except Exception:
                pass
            time.sleep(REFRESH_SECONDS)

    def _update_ram(self, snap):
        self.ram_snapshot = snap
        if not snap["total"]:
            self.ram_label.configure(text="")
            return
        parts = ["RAM %s / %s GB" % (_gb(snap["used"]), _gb(snap["total"]))]
        if snap["gradle"]:
            parts.append("Gradle %s GB" % _gb(snap["gradle"]))
        if snap["kotlin"]:
            parts.append("Kotlin %s GB" % _gb(snap["kotlin"]))
        pct = snap["used"] / snap["total"]
        color = (CONSOLE_COLORS["t_error"] if pct >= 0.9 else CONSOLE_COLORS["t_warn"] if pct >= 0.78
                 else TEXT_SECONDARY)
        self.ram_label.configure(text="  ·  ".join(parts), fg=color)

    def _ram_menu(self):
        menu = self._new_menu()
        snap = self.ram_snapshot or {}
        procs = snap.get("procs") or []
        menu.add_command(label="Stop Gradle Daemons (graceful)", command=self.stop_gradle_daemons)
        menu.add_command(label="Kill Gradle & Kotlin processes now (%d)" % len(procs),
                         command=self.kill_build_processes, state="normal" if procs else "disabled")
        menu.add_separator()
        menu.add_command(label="Low-RAM Gradle Settings...", command=self.apply_low_ram_gradle)
        if not snap.get("detailed", True):
            menu.add_separator()
            menu.add_command(label="pip install psutil  - to see Gradle memory", state="disabled")
        x, y = self.ram_label.winfo_rootx(), self.ram_label.winfo_rooty()
        try:
            menu.tk_popup(x, y - 10 - 22 * (menu.index("end") + 1))
        finally:
            menu.grab_release()

    def kill_build_processes(self):
        procs = (self.ram_snapshot or {}).get("procs") or memory_snapshot()["procs"]
        if not procs:
            self.notify("No Gradle or Kotlin processes running.")
            return
        if "build" in self.jobs and not messagebox.askyesno(
                "Build running", "A build is running and will fail. Kill the Gradle/Kotlin processes anyway?",
                parent=self):
            return
        killed = sum(1 for pid, _, _ in procs if kill_pid(pid))
        freed = sum(r for _, _, r in procs)
        self.notify("Killed %d process%s, freed about %s GB." % (killed, "" if killed == 1 else "es", _gb(freed)),
                    "t_ok")
        self.after(1500, lambda: threading.Thread(
            target=lambda: self.call_ui(self._update_ram, memory_snapshot()), daemon=True).start())
