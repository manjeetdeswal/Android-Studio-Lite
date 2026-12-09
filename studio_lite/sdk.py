"""Tools > SDK Manager: installed SDK packages, installing missing ones with sdkmanager, accepting the SDK
licences, and the JDK that Gradle runs with (Gradle JDK)."""

import glob
import os
import re
import shutil
import subprocess
import threading
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

from .dialogs import ask_directory, ask_open_file
from .config import (BG_COLOR, BUTTON_HOVER, ERROR_TEXT, IS_MAC, IS_WIN, PRIMARY_COLOR, PRIMARY_HOVER,
                     RUN_GREEN, SCROLL_THUMB, SCROLL_THUMB_HOVER, SURFACE_COLOR, SURFACE_ELEVATED,
                     TEXT_PRIMARY, TEXT_SECONDARY, save_settings)
from . import toolpaths
from .util import (FileLoadError, exe, fmt_cmd, norm_path, popen_kwargs, read_text_file, run_capture,
                   studio_jdk_dirs, write_text_file)

COMMON_PACKAGES = ("platform-tools", "emulator", "platforms;android-36", "platforms;android-35",
                   "build-tools;36.0.0", "build-tools;35.0.0", "system-images;android-35;google_apis;x86_64",
                   "cmdline-tools;latest")
LICENCES_URL = "https://developer.android.com/studio/terms"


# ----------------------------------------------------------------------------- SDK
def find_sdk(project):
    return toolpaths.resolve("sdk", project)


def find_sdkmanager(sdk=None):
    """sdkmanager: the one set by hand, else the one in this SDK, else any found."""
    manual = toolpaths.OVERRIDES.get("sdkmanager")
    if toolpaths.valid("sdkmanager", manual):
        return manual
    if sdk:
        folders = [os.path.join(sdk, "cmdline-tools", "latest", "bin")]
        folders += sorted(glob.glob(os.path.join(sdk, "cmdline-tools", "*", "bin")), reverse=True)
        folders.append(os.path.join(sdk, "tools", "bin"))
        for d in folders:
            for name in (("sdkmanager.bat", "sdkmanager.cmd") if IS_WIN else ("sdkmanager",)):
                p = os.path.join(d, name)
                if os.path.isfile(p):
                    return p
    return toolpaths.detect("sdkmanager")


def installed_packages(sdk):
    """{'platforms': ['android-35', ...], 'build-tools': [...], 'system-images': [...], 'other': [...]}"""
    out = {"platforms": [], "build-tools": [], "system-images": [], "other": []}
    if not sdk or not os.path.isdir(sdk):
        return out

    def subdirs(*parts):
        try:
            return sorted(d for d in os.listdir(os.path.join(sdk, *parts))
                          if os.path.isdir(os.path.join(sdk, *parts, d)))
        except OSError:
            return []
    out["platforms"] = sorted(subdirs("platforms"), key=api_level, reverse=True)
    out["build-tools"] = sorted(subdirs("build-tools"), key=_vkey, reverse=True)
    for api in subdirs("system-images"):
        for tag in subdirs("system-images", api):
            for abi in subdirs("system-images", api, tag):
                out["system-images"].append("%s;%s;%s" % (api, tag, abi))
    for name in ("platform-tools", "emulator", "cmdline-tools", "ndk"):
        if os.path.isdir(os.path.join(sdk, name)):
            out["other"].append(name + ("" if name in ("platform-tools", "emulator") else
                                        " (%s)" % ", ".join(subdirs(name))))
    return out


def api_level(name):
    m = re.search(r"(\d+)", name)
    return int(m.group(1)) if m else 0


def _vkey(v):
    return tuple(int(x) if x.isdigit() else 0 for x in re.split(r"[.\-]", v))


def has_platform(sdk, api):
    return bool(sdk) and os.path.isdir(os.path.join(sdk, "platforms", "android-%s" % api))


# ----------------------------------------------------------------------------- JDKs
def jdk_version(home):
    """Major Java version of a JDK folder (17, 21...), or None."""
    try:
        with open(os.path.join(home, "release"), encoding="utf-8", errors="replace") as f:
            m = re.search(r'JAVA_VERSION="?(\d+)(?:\.(\d+))?', f.read())
        if m:
            major = int(m.group(1))
            return int(m.group(2)) if major == 1 and m.group(2) else major
    except OSError:
        pass
    java = os.path.join(home, "bin", exe("java"))
    if os.path.isfile(java):
        rc, out = run_capture([java, "-version"], timeout=15)
        m = re.search(r'version "(\d+)(?:\.(\d+))?', out)
        if m:
            major = int(m.group(1))
            return int(m.group(2)) if major == 1 and m.group(2) else major
    return None


def jdk_candidates():
    dirs = [os.environ.get("JAVA_HOME")]
    java = shutil.which("java")
    if java:
        real = os.path.realpath(java)
        dirs.append(os.path.dirname(os.path.dirname(real)))
    dirs += studio_jdk_dirs()
    for studio in toolpaths.studio_dirs():          # Android Studio's own JDK (jbr), any install location
        dirs += [os.path.join(studio, "jbr"), os.path.join(studio, "jre"),
                 os.path.join(studio, "jbr", "Contents", "Home")]
    home = os.path.expanduser("~")
    patterns = [os.path.join(home, ".jdks", "*"), os.path.join(home, ".gradle", "jdks", "*"),
                os.path.join(home, ".sdkman", "candidates", "java", "*")]
    if IS_WIN:
        for root in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
            if root:
                for vendor in ("Java", "Eclipse Adoptium", "Microsoft", "Zulu", "Amazon Corretto", "BellSoft",
                               "Semeru", "OpenJDK"):
                    patterns.append(os.path.join(root, vendor, "*"))
    elif IS_MAC:
        patterns += ["/Library/Java/JavaVirtualMachines/*/Contents/Home",
                     os.path.join(home, "Library", "Java", "JavaVirtualMachines", "*", "Contents", "Home"),
                     "/Applications/Android Studio.app/Contents/jbr/Contents/Home"]
    else:
        patterns += ["/usr/lib/jvm/*", "/usr/java/*", "/opt/java/*", "/opt/jdk*"]
    for p in patterns:
        dirs += sorted(glob.glob(p))
    return dirs


def find_jdks():
    """[(major version, folder, label)] of the JDKs on this computer, newest first, without duplicates."""
    seen, found = set(), []
    for d in jdk_candidates():
        if not d or not os.path.isfile(os.path.join(d, "bin", exe("java"))):
            continue
        key = os.path.normcase(os.path.realpath(d))
        if key in seen:
            continue
        seen.add(key)
        version = jdk_version(d)
        if version:
            what = "Android Studio JDK" if any(x in d.lower() for x in ("android studio", "android-studio")) else \
                os.path.basename(d.rstrip("\\/")) if not d.endswith("Home") else \
                os.path.basename(os.path.dirname(os.path.dirname(d)))
            found.append((version, d, "%d - %s" % (version, what)))
    found.sort(key=lambda j: -j[0])
    return found


def pick_jdk(jdks, minimum=17, maximum=None):
    """The best JDK for Gradle: the lowest version >= minimum (newest JDKs can be too new for older Gradle)."""
    ok = [j for j in jdks if j[0] >= minimum and (maximum is None or j[0] <= maximum)]
    return min(ok, key=lambda j: j[0]) if ok else None


# ----------------------------------------------------------------------------- UI
class SdkMixin:
    def gradle_jdk(self):
        """JAVA_HOME set by hand (Tool Paths / SDK Manager), or None for automatic."""
        path = toolpaths.OVERRIDES.get("jdk")
        return path if toolpaths.valid("jdk", path) else None

    def set_gradle_jdk(self, path):
        paths = dict(toolpaths.OVERRIDES)
        paths["jdk"] = path or ""
        toolpaths.store(self.settings, paths)
        save_settings(self.settings)
        self.notify("Gradle JDK: %s" % (path or "automatic (JAVA_HOME / PATH / Android Studio)"), "t_ok")

    def run_with_input(self, args, text, env=None):
        """Like _stream (worker thread, Build window), but types `text` into the command."""
        self.emit("$ " + fmt_cmd(args), "t_cmd")
        kw = popen_kwargs()
        kw["stdin"] = subprocess.PIPE
        try:
            proc = subprocess.Popen(args, cwd=self.project_path or None, env=env, **kw)
        except OSError as e:
            self.emit("Could not start %s: %s" % (os.path.basename(args[0]), e), "t_error")
            return -1
        self.procs["sdk_" + str(proc.pid)] = proc          # stopped if Studio Lite closes
        try:
            proc.stdin.write(text)
            proc.stdin.close()
        except OSError:
            pass
        for line in proc.stdout:
            self.emit(line.rstrip("\r\n"))
        rc = proc.wait()
        self.procs.pop("sdk_" + str(proc.pid), None)
        self.emit("--- exit code %d ---" % rc, "t_ok" if rc == 0 else "t_error")
        return rc

    def _sdk_tools(self):
        sdk = find_sdk(self.project_path)
        manager = find_sdkmanager(sdk)
        if not sdk:
            self.notify("No Android SDK found. Install Android Studio once, or set ANDROID_HOME.", "t_error")
            return None, None
        if not manager:
            self.notify("sdkmanager not found: install 'Android SDK Command-line Tools' (Android Studio > SDK "
                        "Manager > SDK Tools) or unzip commandlinetools into %s" %
                        os.path.join(sdk, "cmdline-tools", "latest"), "t_error")
            return sdk, None
        return sdk, manager

    def confirm_sdk_licences(self):
        return messagebox.askyesno(
            "Android SDK licences",
            "Installing SDK packages means accepting the Android Software Development Kit licence "
            "agreements (the full text is printed in the Build window, and is at %s).\n\nAccept them?"
            % LICENCES_URL, parent=self)

    def install_sdk_packages(self, packages, then=None):
        """Install SDK packages with sdkmanager in the Build window. then(ok) runs on the UI thread."""
        sdk, manager = self._sdk_tools()
        if not manager or not self.confirm_sdk_licences():
            return False
        env = self.gradle_env()
        self.consoles["build"].clear()
        self.show_tool("build")

        def job():
            rc = self.run_with_input([manager, "--sdk_root=" + sdk] + list(packages), "y\n" * 30, env=env)
            self.call_ui(self._sdk_install_done, packages, rc == 0, then)
        return self._start_job("sdk", job)

    def _sdk_install_done(self, packages, ok, then):
        if ok:
            self.notify("Installed %s." % ", ".join(packages), "t_ok")
            self.refresh_emulators()
        else:
            self.notify("sdkmanager failed - see the Build window.", "t_error")
        if then:
            then(ok)

    def accept_sdk_licences(self, then=None):
        sdk, manager = self._sdk_tools()
        if not manager or not self.confirm_sdk_licences():
            return False
        env = self.gradle_env()
        self.show_tool("build")

        def job():
            rc = self.run_with_input([manager, "--sdk_root=" + sdk, "--licenses"], "y\n" * 50, env=env)
            self.call_ui(lambda: (self.notify("SDK licences accepted." if rc == 0 else
                                              "Accepting licences failed - see the Build window.",
                                              "t_ok" if rc == 0 else "t_error"), then and then(rc == 0)))
        return self._start_job("sdk", job)

    def sdk_manager_dialog(self):
        sdk = find_sdk(self.project_path)
        installed = installed_packages(sdk)
        jdks = find_jdks()
        win = self._dialog("SDK Manager", 600, 560)
        buttons = ctk.CTkFrame(win, fg_color="transparent")
        buttons.pack(side="bottom", fill="x")
        body = ctk.CTkScrollableFrame(win, fg_color="transparent", scrollbar_button_color=SCROLL_THUMB,
                                      scrollbar_button_hover_color=SCROLL_THUMB_HOVER)
        body.pack(fill="both", expand=True, padx=(18, 8), pady=(12, 4))
        body.grid_columnconfigure(1, weight=1)
        row = [0]

        def heading(text):
            tk.Label(body, text=text, bg=BG_COLOR, fg=TEXT_PRIMARY, font=self.uf(11, "bold")).grid(
                row=row[0], column=0, columnspan=3, sticky="w", pady=(12 if row[0] else 0, 4))
            row[0] += 1

        def line(label, value):
            tk.Label(body, text=label, bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.uf(10)).grid(
                row=row[0], column=0, sticky="nw", pady=2)
            tk.Label(body, text=value, bg=BG_COLOR, fg=TEXT_PRIMARY, font=self.uf(10), justify="left",
                     wraplength=self.px(420)).grid(row=row[0], column=1, columnspan=2, sticky="w", padx=(10, 0),
                                                   pady=2)
            row[0] += 1
        heading("Android SDK")
        line("Location", sdk or "not found (install Android Studio once, or set ANDROID_HOME)")
        line("Platforms", ", ".join(installed["platforms"]) or "none")
        line("Build tools", ", ".join(installed["build-tools"]) or "none")
        line("System images", "\n".join(installed["system-images"]) or "none")
        line("Other", ", ".join(installed["other"]) or "none")
        manager = find_sdkmanager(sdk)
        line("sdkmanager", manager or "not found - install 'Android SDK Command-line Tools'")

        heading("Install")
        pkg_var = ctk.StringVar(value=COMMON_PACKAGES[2])
        pkg_box = ctk.CTkComboBox(body, values=list(COMMON_PACKAGES), variable=pkg_var, fg_color=SURFACE_COLOR,
                                  border_color=SURFACE_ELEVATED, button_color=SURFACE_ELEVATED,
                                  text_color=TEXT_PRIMARY)
        pkg_box.grid(row=row[0], column=0, columnspan=2, sticky="ew", pady=4)

        def install():
            pkgs = [p for p in pkg_var.get().split() if p]
            if pkgs:
                win.destroy()
                self.install_sdk_packages(pkgs)
        ctk.CTkButton(body, text="Install", width=90, fg_color=PRIMARY_COLOR, hover_color=PRIMARY_HOVER,
                      command=install, state="normal" if manager else "disabled").grid(row=row[0], column=2,
                                                                                        padx=(8, 0))
        row[0] += 1
        tk.Label(body, text="Package ids as sdkmanager uses them, several separated by spaces.", bg=BG_COLOR,
                 fg=TEXT_SECONDARY, font=self.uf(9)).grid(row=row[0], column=0, columnspan=3, sticky="w")
        row[0] += 1
        ctk.CTkButton(body, text="Accept SDK licences...", width=180, fg_color=SURFACE_ELEVATED,
                      hover_color=BUTTON_HOVER, text_color=TEXT_PRIMARY,
                      command=lambda: (win.destroy(), self.accept_sdk_licences()),
                      state="normal" if manager else "disabled").grid(row=row[0], column=0, columnspan=2,
                                                                     sticky="w", pady=(6, 0))
        row[0] += 1

        heading("Gradle JDK")
        auto = "Automatic (JAVA_HOME / PATH / Android Studio)"
        labels = [auto] + [label for _, _, label in jdks]
        paths = {label: path for _, path, label in jdks}
        current = self.gradle_jdk()
        cur_label = next((label for _, path, label in jdks if current and
                          os.path.normcase(path) == os.path.normcase(current)), auto)
        if current and cur_label == auto:
            labels.append(current)
            paths[current] = current
            cur_label = current
        jdk_var = ctk.StringVar(value=cur_label)
        ctk.CTkOptionMenu(body, values=labels, variable=jdk_var, fg_color=SURFACE_COLOR, button_color=SURFACE_COLOR,
                          button_hover_color=SURFACE_ELEVATED, text_color=TEXT_PRIMARY,
                          dynamic_resizing=False).grid(row=row[0], column=0, columnspan=2, sticky="ew", pady=4)

        def browse():
            path = ask_directory(parent=win, title="Choose a JDK folder (it has bin/java)")
            if path:
                if not os.path.isfile(os.path.join(path, "bin", exe("java"))):
                    messagebox.showerror("Not a JDK", "%s has no bin/%s." % (path, exe("java")), parent=win)
                    return
                label = "%s - %s" % (jdk_version(path) or "?", path)
                paths[label] = path
                jdk_var.set(label)
        ctk.CTkButton(body, text="Browse...", width=90, fg_color=SURFACE_ELEVATED, hover_color=BUTTON_HOVER,
                      text_color=TEXT_PRIMARY, command=browse).grid(row=row[0], column=2, padx=(8, 0))
        row[0] += 1
        tk.Label(body, text="Android Gradle plugin 8.x needs JDK 17 or newer. Android Studio's own JDK (jbr) is a "
                            "safe choice.", bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.uf(9), justify="left",
                 wraplength=self.px(540)).grid(row=row[0], column=0, columnspan=3, sticky="w")

        def save():
            choice = jdk_var.get()
            self.set_gradle_jdk("" if choice == auto else paths.get(choice, ""))
            win.destroy()
        ctk.CTkButton(buttons, text="OK", width=90, fg_color=PRIMARY_COLOR, hover_color=PRIMARY_HOVER,
                      command=save).pack(side="right", padx=(6, 20), pady=12)
        ctk.CTkButton(buttons, text="All tool paths...", width=130, fg_color=SURFACE_ELEVATED, hover_color=BUTTON_HOVER,
                      text_color=TEXT_PRIMARY, command=lambda: (win.destroy(), self.tool_paths_dialog())).pack(
            side="left", padx=20, pady=12)
        ctk.CTkButton(buttons, text="Cancel", width=80, fg_color=SURFACE_ELEVATED, hover_color=BUTTON_HOVER,
                      text_color=TEXT_PRIMARY, command=win.destroy).pack(side="right", pady=12)
        self._sdk_ui = (win, pkg_var, install, jdk_var, labels, save)       # used by tests


class ToolPathsMixin:
    """Tools > SDK, JDK & Tool Paths: everything Studio Lite runs, found automatically, changeable by hand."""

    def check_tool_paths(self):
        """At start-up: say so (once) if the Android SDK or a JDK can't be found."""
        project = self.project_path

        def work():
            missing = []
            if not toolpaths.resolve("sdk", project):
                missing.append("Android SDK")
            if not (toolpaths.resolve("jdk") or os.environ.get("JAVA_HOME") or shutil.which("java")):
                missing.append("JDK")
            if missing:
                self.call_ui(self.notify, "%s not found - builds need %s." % (
                    " and ".join(missing), "them" if len(missing) > 1 else "it"), "t_warn", None,
                    [("Set paths...", self.tool_paths_dialog)])
        threading.Thread(target=work, daemon=True).start()

    def tool_paths_dialog(self):
        project = self.project_path
        win = self._dialog("SDK, JDK & Tool Paths", 780, 600)
        tk.Label(win, text="Studio Lite finds these by itself on Windows, Linux and macOS. To use another one, pick it "
                           "from the list, type a path or Browse. Auto goes back to finding it automatically.",
                 bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.uf(10), justify="left",
                 wraplength=self.px(740)).pack(anchor="w", padx=18, pady=(14, 6))
        buttons = ctk.CTkFrame(win, fg_color="transparent")
        buttons.pack(side="bottom", fill="x")
        body = ctk.CTkScrollableFrame(win, fg_color="transparent", scrollbar_button_color=SCROLL_THUMB,
                                      scrollbar_button_hover_color=SCROLL_THUMB_HOVER)
        body.pack(fill="both", expand=True, padx=(14, 6), pady=(0, 4))
        body.grid_columnconfigure(1, weight=1)
        rows = {}
        state = {"detected": False, "gen": 0}

        def show_status(key):
            r = rows[key]
            value = r["combo"].get().strip()
            ok = toolpaths.valid(key, value)
            info = r["info"].get(value)
            if not value:
                text, color = "Not found. Install it, or Browse to where it is.", ERROR_TEXT
            elif not ok:
                text, color = "Wrong place: this isn't %s." % (
                    "an Android SDK folder (it has platform-tools, platforms...)" if key == "sdk" else
                    "a JDK folder (it has bin/java)" if key == "jdk" else
                    "the %s program" % toolpaths.LABELS[key]), ERROR_TEXT
            else:
                how = "Set by hand" if r["manual"] else "Found automatically"
                text, color = "%s ✓  %s" % (how, info or ""), RUN_GREEN if not r["manual"] else TEXT_PRIMARY
            r["status"].configure(text=text, fg=color)

        def set_manual(key, manual=True):
            rows[key]["manual"] = manual
            show_status(key)

        for i, (key, label, kind, purpose) in enumerate(toolpaths.TOOLS):
            row = i * 2
            name = tk.Frame(body, bg=BG_COLOR)
            name.grid(row=row, column=0, rowspan=2, sticky="nw", pady=(8, 0), padx=(0, 10))
            tk.Label(name, text=label, bg=BG_COLOR, fg=TEXT_PRIMARY, font=self.uf(10, "bold")).pack(anchor="w")
            tk.Label(name, text=purpose, bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.uf(8), justify="left",
                     wraplength=self.px(170)).pack(anchor="w")
            combo = ctk.CTkComboBox(body, values=[], fg_color=SURFACE_COLOR, border_color=SURFACE_ELEVATED,
                                    button_color=SURFACE_ELEVATED, text_color=TEXT_PRIMARY,
                                    command=lambda v, k=key: set_manual(k))
            combo.grid(row=row, column=1, sticky="ew", pady=(10, 0))
            combo.set("detecting...")
            combo.bind("<KeyRelease>", lambda e, k=key: set_manual(k))

            def browse(k=key, kd=kind):
                if kd == "dir":
                    path = ask_directory(parent=win, title="Choose the %s folder" % toolpaths.LABELS[k])
                else:
                    path = ask_open_file(parent=win, title="Choose %s" % toolpaths.LABELS[k])
                if path:
                    rows[k]["combo"].set(os.path.normpath(path))
                    describe_soon(k)
                    set_manual(k)

            def auto(k=key):
                rows[k]["combo"].set(rows[k]["auto"] or "")
                set_manual(k, False)
            ctk.CTkButton(body, text="Browse...", width=84, height=28, fg_color=SURFACE_ELEVATED,
                          hover_color=BUTTON_HOVER, text_color=TEXT_PRIMARY, command=browse).grid(
                row=row, column=2, padx=(6, 0), pady=(10, 0))
            ctk.CTkButton(body, text="Auto", width=56, height=28, fg_color=SURFACE_ELEVATED, hover_color=BUTTON_HOVER,
                          text_color=TEXT_PRIMARY, command=auto).grid(row=row, column=3, padx=(6, 0), pady=(10, 0))
            status = tk.Label(body, text="", bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.uf(9), anchor="w",
                              justify="left")
            status.grid(row=row + 1, column=1, columnspan=3, sticky="w", padx=2)
            rows[key] = {"combo": combo, "status": status, "manual": bool(toolpaths.OVERRIDES.get(key)),
                         "auto": None, "info": {}, "auto_fn": auto, "browse_fn": browse}

        def describe_soon(key):
            value = rows[key]["combo"].get().strip()

            def work():
                text = toolpaths.describe(key, value)
                self.call_ui(lambda: win.winfo_exists() and (rows[key]["info"].__setitem__(value, text),
                                                             show_status(key)))
            threading.Thread(target=work, daemon=True).start()

        def detect():
            state["gen"] += 1
            gen = state["gen"]
            for r in rows.values():
                r["status"].configure(text="Looking...", fg=TEXT_SECONDARY)

            def work():
                found = {}
                for key in rows:
                    cands = toolpaths.candidates(key, project)
                    manual = toolpaths.OVERRIDES.get(key)
                    info = {p: toolpaths.describe(key, p) for p in cands[:6] + ([manual] if manual else [])}
                    found[key] = (cands, info)
                self.call_ui(lambda: win.winfo_exists() and gen == state["gen"] and fill(found))
            threading.Thread(target=work, daemon=True).start()

        def fill(found):
            for key, (cands, info) in found.items():
                r = rows[key]
                r["auto"], r["info"] = (cands[0] if cands else None), info
                current = r["combo"].get().strip()
                r["combo"].configure(values=cands)
                if r["manual"] and current not in ("", "detecting..."):
                    pass                                  # keep what the user picked or typed
                elif r["manual"]:
                    r["combo"].set(toolpaths.OVERRIDES.get(key, ""))
                else:
                    r["combo"].set(r["auto"] or "")
                show_status(key)
            state["detected"] = True
        sdk_dir_var = tk.BooleanVar(value=bool(project))
        if project:
            ctk.CTkCheckBox(buttons, text="Also write the SDK into this project's local.properties (sdk.dir)",
                            variable=sdk_dir_var, onvalue=True, offvalue=False, checkbox_width=16,
                            checkbox_height=16, font=self.cf(9)).pack(side="left", padx=18)

        def save():
            if not state["detected"]:
                return
            bad = [toolpaths.LABELS[k] for k, r in rows.items() if r["manual"]
                   and r["combo"].get().strip() and not toolpaths.valid(k, r["combo"].get().strip())]
            if bad:
                messagebox.showerror("Check the paths", "These paths don't point to the right thing:\n\n" +
                                     "\n".join(bad) + "\n\nFix them, or press Auto.", parent=win)
                return
            paths = {k: (r["combo"].get().strip() if r["manual"] else "") for k, r in rows.items()}
            old_git = toolpaths.git_exe()
            toolpaths.store(self.settings, paths)
            save_settings(self.settings)
            sdk = toolpaths.resolve("sdk", project)
            if project and sdk_dir_var.get() and sdk:
                self.write_sdk_dir(sdk)
            win.destroy()
            self.notify("Tool paths saved.", "t_ok")
            self.refresh_devices()
            self.refresh_emulators()
            if project and toolpaths.git_exe() != old_git:
                self.detect_git()
        ctk.CTkButton(buttons, text="Save", width=90, fg_color=PRIMARY_COLOR, hover_color=PRIMARY_HOVER,
                      command=save).pack(side="right", padx=(6, 18), pady=12)
        ctk.CTkButton(buttons, text="Cancel", width=80, fg_color=SURFACE_ELEVATED, hover_color=BUTTON_HOVER,
                      text_color=TEXT_PRIMARY, command=win.destroy).pack(side="right", pady=12)
        ctk.CTkButton(buttons, text="↻ Detect again", width=120, fg_color=SURFACE_ELEVATED,
                      hover_color=BUTTON_HOVER, text_color=TEXT_PRIMARY, command=detect).pack(side="right", padx=6,
                                                                                            pady=12)
        detect()
        self._paths_ui = {"win": win, "rows": rows, "save": save, "state": state, "sdk_dir": sdk_dir_var,
                          "set_manual": set_manual, "detect": detect}       # used by tests

    def write_sdk_dir(self, sdk):
        """sdk.dir in the open project's local.properties (Gradle reads the SDK location from there first)."""
        path = os.path.join(self.project_path, "local.properties")
        try:
            text, enc, nl = read_text_file(path)
        except (OSError, FileLoadError):
            text, enc, nl = "", "utf-8", "\n"
        value = sdk.replace("\\", "\\\\").replace(":", "\\:")
        if re.search(r"^\s*sdk\.dir\s*=", text, re.M):
            new = re.sub(r"^\s*sdk\.dir\s*=.*$", lambda m: "sdk.dir=" + value, text, flags=re.M)
        else:
            new = text.rstrip("\n") + ("\n" if text.strip() else "") + "sdk.dir=" + value + "\n"
        if new != text:
            write_text_file(path, new, enc, nl)
            tab = self.tabs.get(norm_path(path))
            if tab is not None and not tab.is_modified():
                tab.reload()
