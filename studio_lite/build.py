"""Gradle builds, Run/Stop, keystore and app icons."""

import glob
import os
import re
import shutil
import subprocess
import time
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

try:  # Pillow is only needed for the icon generator
    from PIL import Image, ImageChops, ImageDraw
except ImportError:
    Image = ImageChops = ImageDraw = None

from .dialogs import ask_open_file, ask_save_file
from .config import (ERROR_TEXT, IS_MAC, IS_WIN, LOW_RAM_PROPS, PRIMARY_COLOR, PRIMARY_HOVER, SURFACE_COLOR,
                     SURFACE_ELEVATED, TEXT_PRIMARY, TEXT_SECONDARY)
from .signing import build_type_of
from . import toolpaths
from .util import (FileLoadError, ensure_adb_server, is_error_line, find_java_home, find_keytool, kill_process_tree,
    norm_path, run_capture, set_properties)


class BuildMixin:
    # ======================================================================
    # Gradle commands
    # ======================================================================
    def gradlew_cmd(self):
        if not self.require_project():
            return None
        name = "gradlew.bat" if IS_WIN else "gradlew"
        path = os.path.join(self.project_path, name)
        if not os.path.isfile(path):
            self.log("No %s in the project folder - this IDE builds with the Gradle wrapper." % name, "t_error")
            return None
        if not IS_WIN and not os.access(path, os.X_OK):
            try:
                os.chmod(path, os.stat(path).st_mode | 0o111)
                self.log("Made gradlew executable.")
            except OSError:
                return ["sh", path]
        return [path]

    def gradle_env(self):
        env = os.environ.copy()
        chosen = self.gradle_jdk()                     # Tools > SDK Manager > Gradle JDK
        java_home = chosen or find_java_home()
        if chosen:
            env["JAVA_HOME"] = chosen
            env["PATH"] = os.path.join(chosen, "bin") + os.pathsep + env.get("PATH", "")
        elif java_home:
            env["JAVA_HOME"] = java_home
        elif not os.environ.get("JAVA_HOME") and not shutil.which("java"):
            self.log("Java not found. Install JDK 17+ (or Android Studio), or choose a JDK in "
                     "Tools > SDK, JDK & Tool Paths.", "t_warn")
        sdk = toolpaths.resolve("sdk", self.project_path)
        if sdk:          # Gradle uses this when local.properties has no sdk.dir
            env["ANDROID_HOME"] = env["ANDROID_SDK_ROOT"] = sdk
        serial = self.get_serial()
        if serial:
            env["ANDROID_SERIAL"] = serial     # install/connected tasks only touch the selected device
        return env

    def run_gradle(self, tasks, then=None, stop_first=False):
        """Run Gradle tasks in the Build window. then(rc) runs afterwards in the worker thread."""
        if "build" in self.jobs:
            self.notify("A build is already running.", "t_warn")
            return False
        gradlew = self.gradlew_cmd()
        if not gradlew or not self.save_all(quiet=True):
            return False
        self._last_gradle = (list(tasks), then)          # "Build again" after a fix
        self.hide_build_fix()
        args = gradlew + list(tasks) + ["--console=plain"]
        if self.settings["gradle_offline"]:
            args.append("--offline")
        env = self.gradle_env()
        self.consoles["build"].clear()
        self.show_tool("build")
        started = time.time()

        self._build_stopped = False

        def job():
            if stop_first:              # e.g. after changing the JDK or the heap size: old daemons must go
                self._stream(gradlew + ["--stop"], env=env, key="build")
            rc = self._stream(args, env=env, key="build")
            if rc == 0 and any(t.split(":")[-1].startswith(("assemble", "bundle")) for t in tasks):
                self._report_outputs(started)
            elif rc != 0 and not self._build_stopped:
                self.call_ui(self._build_failed_summary)
                self.call_ui(self.suggest_build_fix)
            if then:
                then(rc)
        return self._start_job("build", job)

    def _report_outputs(self, since):
        out = os.path.join(self.app_module_dir or self.project_path, "build", "outputs")
        found = [p for p in glob.glob(os.path.join(out, "**", "*"), recursive=True)
                 if p.endswith((".apk", ".aab")) and os.path.getmtime(p) >= since - 1]
        for p in found:
            self.emit("Generated: %s" % p, "t_ok")
        if found:
            self.call_ui(self.notify, "Build successful: %d file%s generated (Build > Open Build Outputs Folder)."
                         % (len(found), "" if len(found) == 1 else "s"), "t_ok")

    def _build_failed_summary(self):
        console = self.consoles["build"]
        lines = console.content().splitlines()
        errors = [l for l in lines if is_error_line(l)]
        first = next((l for l in lines if is_error_line(l) and self._parse_build_link(l)), None)
        if errors:
            msg = "Build failed: %d error%s." % (len(errors), "" if len(errors) == 1 else "s")
            if first:
                msg += " Click an underlined file path in the Build window to jump to it."
            self.notify(msg, "t_error")
            pos = console.text.search(errors[0], "1.0")
            if pos:
                console.text.see(pos)
        else:
            self.notify("Build failed - see the Build window.", "t_error")

    def open_outputs_folder(self):
        if not self.require_project():
            return
        folder = os.path.join(self.app_module_dir or self.project_path, "build", "outputs")
        if not os.path.isdir(folder):
            self.notify("No build outputs yet - use Build > Make Project first.", "t_warn")
            return
        try:
            if IS_WIN:
                os.startfile(folder)
            else:
                subprocess.Popen(["open" if IS_MAC else "xdg-open", folder], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError as e:
            self.notify("Could not open %s: %s" % (folder, e), "t_error")

    def make_project(self):
        self.run_gradle([self.variant_task("assemble")])

    def build_debug(self):        # kept for compatibility
        self.make_project()

    def stop_build(self):
        proc = self.procs.get("build")
        if proc:
            self._build_stopped = True
            kill_process_tree(proc)
            self.log("Build stopped.", "t_warn")

    def stop_action(self):
        """Toolbar Stop: stops a running build, otherwise force-stops the app on the device."""
        if "build" in self.jobs:
            self.stop_build()
            return
        serial, adb = self.get_serial(), self.adb_path(quiet=True)
        if not serial or not adb:
            self.notify("Nothing to stop.")
            return

        def job():
            app_id = self.get_application_id()
            if app_id:
                rc, out = run_capture([adb, "-s", serial, "shell", "am", "force-stop", app_id], timeout=15)
                self.call_ui(self.notify, "Stopped %s." % app_id if rc == 0 else "Stop failed: %s" % out.strip(),
                             "t_ok" if rc == 0 else "t_error")
        self._start_job("stop-app", job)

    def run_app(self):
        """Run 'app': Gradle installDebug on the selected device, then launch it."""
        if "build" in self.jobs:
            self.notify("A build is already running.", "t_warn")
            return
        serial = self.get_serial()
        if not serial:
            self.notify("No device selected. Connect a phone/emulator (Device Manager).", "t_warn")
            self.show_tool("devices")
            return
        adb = self.adb_path()
        if not adb:
            return

        def then(rc):
            if rc != 0:
                return
            app_id = self.get_application_id()
            if not app_id:
                self.emit("Installed, but couldn't detect the application id to launch it.", "t_warn")
                return
            ensure_adb_server(adb)
            if self._stream([adb, "-s", serial, "shell", "monkey", "-p", app_id,
                             "-c", "android.intent.category.LAUNCHER", "1"]) == 0:
                self.call_ui(self._after_launch)
        if build_type_of(self.variant()) == "release" and not self.signing_ready():
            if messagebox.askyesno("Release signing not set up", "The '%s' variant must be signed before it can "
                                   "be installed.\n\nSet up release signing now?" % self.variant(), parent=self):
                self.signing_dialog()
            return
        self.run_gradle([self.variant_task("install")], then=then)

    def _after_launch(self):
        self.notify("App launched.", "t_ok")
        if self.logcat_on and self.logcat_apponly.get():
            # the app got a new process id - restart Logcat so the "my app" filter follows it
            self.after(1500, self.restart_logcat)

    def stop_gradle_daemons(self):
        gradlew = self.gradlew_cmd()
        if gradlew:
            args, env = gradlew + ["--stop"], self.gradle_env()
            self.show_tool("build")
            self._start_job("gradle-stop", lambda: self._stream(args, env=env))

    def apply_low_ram_gradle(self):
        if not self.require_project():
            return
        path = os.path.join(self.project_path, "gradle.properties")
        tab = self.tabs.get(norm_path(path))
        if tab and tab.is_modified():
            messagebox.showwarning("Unsaved changes", "gradle.properties has unsaved changes. Save or close it first.",
                                   parent=self)
            return
        lines = "\n".join("%s=%s" % kv for kv in LOW_RAM_PROPS.items())
        if not messagebox.askyesno("Low-RAM Gradle settings",
                                   "Write these to gradle.properties?\n\n%s\n\nGradle uses ~2 GB max, Kotlin "
                                   "compiles inside Gradle (no second JVM) and the daemon exits after 15 idle "
                                   "minutes." % lines, parent=self):
            return
        try:
            set_properties(path, LOW_RAM_PROPS)
        except (OSError, FileLoadError) as e:
            self.log("Could not update gradle.properties: %s" % e, "t_error")
            return
        if tab:
            tab.reload()
        self.log("gradle.properties updated. Use Tools > Stop Gradle Daemons so the next build uses it.", "t_ok")

    # ----- keystore -----
    def generate_keystore(self):
        if not self.require_project():
            return
        win = self._dialog("Generate Keystore", 470, 590)
        form = ctk.CTkFrame(win, fg_color="transparent")
        form.pack(fill="both", expand=True, padx=20, pady=(16, 0))
        form.grid_columnconfigure(1, weight=1)
        fields = [("Alias", "key0", ""), ("Password", "", "*"), ("Confirm password", "", "*"),
                  ("Validity (years)", "25", ""), ("First & last name", "", ""), ("Organization", "", ""),
                  ("City", "", ""), ("State", "", ""), ("Country code", "", "")]
        entries = {}
        for row, (label, default, show) in enumerate(fields):
            ctk.CTkLabel(form, text=label, text_color=TEXT_SECONDARY, anchor="w").grid(
                row=row, column=0, sticky="w", pady=4, padx=(0, 10))
            e = ctk.CTkEntry(form, show=show, fg_color=SURFACE_COLOR, corner_radius=4, border_width=1,
                             border_color=SURFACE_ELEVATED)
            e.grid(row=row, column=1, sticky="ew", pady=4)
            if default:
                e.insert(0, default)
            entries[label] = e
        out_var = tk.StringVar(value=os.path.join(self.project_path, "release-key.jks"))
        row = len(fields)
        ctk.CTkLabel(form, text="Save as", text_color=TEXT_SECONDARY, anchor="w").grid(row=row, column=0, sticky="w", pady=4)
        out_row = ctk.CTkFrame(form, fg_color="transparent")
        out_row.grid(row=row, column=1, sticky="ew", pady=4)
        ctk.CTkEntry(out_row, textvariable=out_var, fg_color=SURFACE_COLOR, corner_radius=4, border_width=1,
                     border_color=SURFACE_ELEVATED).pack(side="left", fill="x", expand=True)

        def browse():
            p = ask_save_file(parent=win, initialdir=self.project_path, initialfile="release-key.jks",
                                             defaultextension=".jks", filetypes=[("Keystore", "*.jks")])
            if p:
                out_var.set(p)
        ctk.CTkButton(out_row, text="...", width=32, fg_color=SURFACE_ELEVATED, command=browse,
                      text_color=TEXT_PRIMARY).pack(side="left", padx=(4, 0))
        wire_var = tk.BooleanVar(value=True)
        ctk.CTkCheckBox(win, text="Also set up release signing (keystore.properties + build.gradle)",
                        variable=wire_var, onvalue=True, offvalue=False, checkbox_width=16, checkbox_height=16,
                        font=self.cf(10)).pack(anchor="w", padx=20, pady=(6, 0))
        error = ctk.CTkLabel(win, text="", text_color=ERROR_TEXT, wraplength=420)
        error.pack(pady=(6, 0))

        def build():
            g = {k: e.get().strip() for k, e in entries.items()}
            pwd = entries["Password"].get()
            cc = g["Country code"].upper()
            problem = None
            if not re.fullmatch(r"[\w.\-]+", g["Alias"]):
                problem = "Alias: letters, digits, . - _ only."
            elif len(pwd) < 6:
                problem = "Password must be at least 6 characters."
            elif pwd != entries["Confirm password"].get():
                problem = "Passwords don't match."
            elif not g["Validity (years)"].isdigit() or not 1 <= int(g["Validity (years)"]) <= 100:
                problem = "Validity must be 1-100 years (Google Play needs 25+)."
            elif not g["First & last name"]:
                problem = "Enter a name."
            elif cc and not re.fullmatch(r"[A-Z]{2}", cc):
                problem = "Country code is 2 letters, e.g. IN."
            if problem:
                error.configure(text=problem)
                return
            keytool = find_keytool()
            if not keytool:
                error.configure(text="keytool not found. It comes with the JDK - install JDK 17+ or set JAVA_HOME.")
                return
            out = os.path.abspath(out_var.get().strip())
            if not os.path.isdir(os.path.dirname(out)):
                error.configure(text="That folder doesn't exist.")
                return
            if os.path.exists(out):
                backup = out + time.strftime(".%Y%m%d-%H%M%S.bak")
                if not messagebox.askyesno("Keystore exists", "%s already exists.\n\nRename the old one to\n%s\n"
                                           "and create a new keystore?" % (os.path.basename(out),
                                                                           os.path.basename(backup)), parent=win):
                    return
                try:
                    os.replace(out, backup)
                except OSError as e:
                    error.configure(text="Could not rename old keystore: %s" % e)
                    return
                self.log("Old keystore kept as %s" % backup, "t_warn")

            def esc(v):     # escape characters that are special in an X.500 name
                return re.sub(r'([,+="<>#;\\])', r"\\\1", v)
            dname = ", ".join("%s=%s" % (k, esc(v)) for k, v in (
                ("CN", g["First & last name"]), ("O", g["Organization"]), ("L", g["City"]),
                ("ST", g["State"]), ("C", cc)) if v)
            env = os.environ.copy()
            env["SL_KEYSTORE_PASS"] = pwd   # password goes via env var: never on the command line or in the log
            args = [keytool, "-genkeypair", "-v", "-keystore", out, "-storetype", "PKCS12", "-alias", g["Alias"],
                    "-keyalg", "RSA", "-keysize", "2048", "-validity", str(int(g["Validity (years)"]) * 365),
                    "-storepass:env", "SL_KEYSTORE_PASS", "-keypass:env", "SL_KEYSTORE_PASS", "-dname", dname]

            def job():
                if self._stream(args, env=env) == 0 and os.path.isfile(out):
                    self.emit("Keystore created: %s" % out, "t_ok")
                    self.emit("Back it up and never commit it to git - you can't update your app on Google Play "
                              "without it.", "t_warn")
                    if wire:
                        self.call_ui(self.setup_signing, out, g["Alias"], pwd)
                    self.call_ui(self.refresh_tree)
                else:
                    self.emit("Keystore was NOT created (see output above).", "t_error")
            wire = bool(wire_var.get())
            self.show_tool("build")
            self._start_job("keytool", job)
            win.destroy()

        ctk.CTkButton(win, text="Generate .jks", fg_color=PRIMARY_COLOR, hover_color=PRIMARY_HOVER, height=34,
                      corner_radius=4, font=self.cf(12, "bold"), command=build).pack(pady=14)

    # ----- icons (File > New > Image Asset) -----
    def generate_icons(self):
        if Image is None:
            self.log("Pillow is not installed: pip install pillow", "t_error")
            return
        if not self.require_project():
            return
        res_dir = os.path.join(self.app_module_dir or os.path.join(self.project_path, "app"), "src", "main", "res")
        if not os.path.isdir(res_dir):
            self.log("Could not find %s" % res_dir, "t_error")
            return
        img_path = ask_open_file(parent=self, title="Choose a square icon (512x512 or larger)",
                                              filetypes=[("Images", "*.png *.jpg *.jpeg *.webp"), ("All files", "*.*")])
        if not img_path:
            return
        try:
            src = Image.open(img_path)
            src.load()
            src = src.convert("RGBA")
        except (OSError, ValueError) as e:
            self.log("Can't read image: %s" % e, "t_error")
            return
        side = max(src.size)
        square = Image.new("RGBA", (side, side), (0, 0, 0, 0))     # pad non-square images, don't stretch
        square.paste(src, ((side - src.width) // 2, (side - src.height) // 2))
        if side < 192:
            self.log("Source image is only %dpx - icons may look blurry (512px+ recommended)." % side, "t_warn")

        adaptive = [p for p in (os.path.join(res_dir, d, f) for d in ("mipmap-anydpi-v26", "mipmap-anydpi")
                                for f in ("ic_launcher.xml", "ic_launcher_round.xml")) if os.path.isfile(p)]
        move_adaptive = False
        if adaptive:
            ans = messagebox.askyesnocancel(
                "Adaptive icon found",
                "This project has an adaptive icon (mipmap-anydpi), which Android 8+ shows instead of PNG icons.\n\n"
                "Yes - move it to a backup folder so your new icon shows on every device\n"
                "No - keep it (only Android 7 and older will show the new icon)\n"
                "Cancel - do nothing", parent=self)
            if ans is None:
                return
            move_adaptive = ans

        backup_root = os.path.join(self.project_path, "icon_backup_" + time.strftime("%Y%m%d-%H%M%S"))
        moved = []

        def backup(path):
            dst = os.path.join(backup_root, os.path.relpath(path, res_dir))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.move(path, dst)
            moved.append(path)

        resample = getattr(Image, "Resampling", Image).LANCZOS     # works on old and new Pillow
        sizes = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
        try:
            for density, size in sizes.items():
                folder = os.path.join(res_dir, "mipmap-" + density)
                os.makedirs(folder, exist_ok=True)
                # Remove old ic_launcher.webp/png etc. - two files with the same name and different
                # extensions = "Duplicate resources" build error.
                for name in ("ic_launcher", "ic_launcher_round"):
                    for ext in (".png", ".webp", ".jpg", ".jpeg"):
                        old = os.path.join(folder, name + ext)
                        if os.path.isfile(old):
                            backup(old)
                icon = square.resize((size, size), resample)
                icon.save(os.path.join(folder, "ic_launcher.png"))
                mask = Image.new("L", (size * 4, size * 4), 0)
                ImageDraw.Draw(mask).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=255)
                mask = mask.resize((size, size), resample)
                round_icon = icon.copy()
                round_icon.putalpha(ImageChops.multiply(icon.getchannel("A"), mask))
                round_icon.save(os.path.join(folder, "ic_launcher_round.png"))
            if move_adaptive:
                for p in adaptive:
                    backup(p)
            store = os.path.join(os.path.dirname(res_dir), "ic_launcher-playstore.png")
            square.resize((512, 512), resample).save(store)
        except OSError as e:
            self.log("Icon generation failed: %s" % e, "t_error")
            return
        self.log("Icons generated (mdpi-xxxhdpi, round versions, 512px Play Store icon).", "t_ok")
        if moved:
            self.log("Old icon files moved to %s - delete that folder once you're happy." % backup_root, "t_warn")
        self.refresh_tree()
