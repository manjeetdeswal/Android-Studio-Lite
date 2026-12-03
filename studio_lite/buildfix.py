"""After a failed build: recognise the common Gradle problems and offer a one-click fix in the Build window."""

import os
import re
import tkinter as tk
import webbrowser

import customtkinter as ctk

from .config import (BUTTON_HOVER, LOW_RAM_PROPS, ON_ACCENT, PRIMARY_COLOR, PRIMARY_HOVER, SURFACE_ELEVATED,
                     TEXT_PRIMARY, save_settings)
from .sdk import find_jdks, find_sdk, has_platform, pick_jdk
from .util import FileLoadError, norm_path, read_text_file, sdk_dirs, write_text_file

JDK_DOWNLOAD_URL = "https://adoptium.net/temurin/releases/?version=17"
CLASS_FILE_JAVA = {52: 8, 55: 11, 61: 17, 65: 21, 66: 22, 67: 23, 68: 24, 69: 25, 70: 26}


def diagnose(output, offline=False):
    """Problems found in Gradle output: [dict(kind, message, ...)], most useful first."""
    found = []

    def add(kind, message, **extra):
        if not any(p["kind"] == kind for p in found):
            found.append(dict(extra, kind=kind, message=message))
    text = output
    m = re.search(r"SDK location not found", text)
    if m:
        add("sdk_location", "Gradle can't find the Android SDK (no sdk.dir in local.properties).")
    apis = sorted({int(a) for a in re.findall(r"compile against version (\d+) or later of the\s*Android APIs", text)})
    if apis:
        add("compile_sdk", "A library needs compileSdk %d or newer." % apis[-1], api=apis[-1])
    for m in re.finditer(r"(?:Failed to find target with hash string|failed to find target)\s*'?(android-(\d+))", text):
        add("platform", "Android SDK Platform %s isn't installed." % m.group(2), package="platforms;" + m.group(1))
    m = re.search(r"Failed to install the following (?:Android )?SDK (?:packages|components)[^\n]*\n((?:.*\n){1,6})",
                  text)
    licence = re.search(r"(?:have not accepted the licen[cs]e agreements|licen[cs]es have not been accepted|"
                        r"License for package .*? not accepted)", text)
    if licence:
        pkgs = re.findall(r"((?:platforms|build-tools|ndk|cmake|system-images|platform-tools)[;\w.\-]*)",
                          m.group(1) if m else text[licence.start():licence.start() + 800])
        add("licences", "The Android SDK licences haven't been accepted on this computer.", packages=sorted(set(pkgs)))
    for m in re.finditer(r"[Ff]ailed to find Build Tools revision ([\d.]+)", text):
        add("build_tools", "Build Tools %s isn't installed." % m.group(1), package="build-tools;" + m.group(1))
    m = re.search(r"requires Java (\d+) to run\. You are currently using Java (\d+)", text) or \
        re.search(r"(?:Dependency requires at least JVM runtime version|requires JVM runtime version) (\d+)()", text)
    if m:
        add("jdk_old", "Gradle is running on Java %s, but this project needs Java %s." % (m.group(2) or "an older version",
                                                                                         m.group(1)),
            need=int(m.group(1)))
    m = re.search(r"Unsupported class file major version (\d+)", text)
    if m:
        java = CLASS_FILE_JAVA.get(int(m.group(1)), "a newer")
        add("jdk_new", "This project's Gradle version is too old for Java %s." % java, max_java=21)
    m = re.search(r"Minimum supported Gradle version is ([\d.]+)\. Current version is ([\d.]+)", text)
    if m:
        add("gradle_old", "The Android Gradle plugin needs Gradle %s (the project uses %s)." % (m.group(1), m.group(2)),
            version=m.group(1))
    if re.search(r"OutOfMemoryError|Java heap space|GC overhead limit exceeded|Metaspace|"
                 r"Gradle build daemon disappeared unexpectedly|Not enough memory to run compilation", text):
        add("memory", "Gradle ran out of memory.")
    if offline and re.search(r"No cached version of .+ available for offline mode|available for offline mode", text):
        add("offline", "Offline mode is on, but Gradle still needs to download something.")
    if re.search(r"android:exported needs to be explicitly specified", text):
        add("exported", "An activity with an intent filter needs android:exported (Android 12+).")
    if not found and re.search(r"Could not (?:resolve|GET|HEAD|download)|UnknownHostException|"
                               r"Connection (?:refused|timed out)|Read timed out", text):
        add("network", "Gradle couldn't download dependencies: check the internet connection (the first build "
                       "of a project needs it).")
    return found


def raise_gradle_heap(props_text):
    """gradle.properties text with a bigger Gradle heap (+1 GB, at most 4 GB). Returns (text, new size MB)."""
    m = re.search(r"^(\s*org\.gradle\.jvmargs\s*=.*)$", props_text, re.M)
    current = 512
    line = m.group(1) if m else "org.gradle.jvmargs=" + LOW_RAM_PROPS["org.gradle.jvmargs"]
    x = re.search(r"-Xmx(\d+)([mMgG])", line)
    if x:
        current = int(x.group(1)) * (1024 if x.group(2) in "gG" else 1)
    new_mb = min(max(current + 1024, 2048), 4096)
    if x:
        new_line = line[:x.start()] + "-Xmx%dm" % new_mb + line[x.end():]
    else:
        new_line = line + " -Xmx%dm" % new_mb
    if "MaxMetaspaceSize" not in new_line:
        new_line += " -XX:MaxMetaspaceSize=512m"
    if m:
        return props_text[:m.start(1)] + new_line + props_text[m.end(1):], new_mb
    return props_text.rstrip("\n") + ("\n" if props_text.strip() else "") + new_line + "\n", new_mb


class BuildFixMixin:
    def _build_fix_bar(self):
        if getattr(self, "fix_bar", None) is not None and self.fix_bar.winfo_exists():
            return self.fix_bar
        body = self.tool_windows["build"]["body"]
        self.fix_bar = tk.Frame(body, bg=SURFACE_ELEVATED)
        self.fix_label = tk.Label(self.fix_bar, text="", bg=SURFACE_ELEVATED, fg=TEXT_PRIMARY, font=self.uf(10),
                                  justify="left", anchor="w")
        self.fix_label.pack(side="left", padx=(10, 6), pady=6, fill="x", expand=True)
        self.fix_buttons = tk.Frame(self.fix_bar, bg=SURFACE_ELEVATED)
        self.fix_buttons.pack(side="right", padx=6)
        return self.fix_bar

    def hide_build_fix(self):
        bar = getattr(self, "fix_bar", None)
        if bar is not None and bar.winfo_exists():
            bar.grid_remove()
        self.build_problems = []

    def suggest_build_fix(self):
        problems = diagnose(self.consoles["build"].content(), offline=self.settings.get("gradle_offline"))
        self.build_problems = problems                  # used by tests
        if not problems:
            return
        p = problems[0]
        bar = self._build_fix_bar()
        self.fix_label.configure(text="\U0001f527 " + p["message"] + (
            "  (+%d more)" % (len(problems) - 1) if len(problems) > 1 else ""))
        for w in self.fix_buttons.winfo_children():
            w.destroy()
        for label, action in self._fix_actions(p):
            ctk.CTkButton(self.fix_buttons, text=label, height=26, corner_radius=4,
                          fg_color=PRIMARY_COLOR if not self.fix_buttons.winfo_children() else SURFACE_ELEVATED,
                          hover_color=PRIMARY_HOVER if not self.fix_buttons.winfo_children() else BUTTON_HOVER,
                          text_color=ON_ACCENT if not self.fix_buttons.winfo_children() else TEXT_PRIMARY,
                          font=self.cf(10), width=20, command=action).pack(side="left", padx=2)
        bar.grid(row=1, column=0, columnspan=2, sticky="ew")
        self.show_tool("build")

    def _fix_actions(self, p):
        """[(button label, callback)] for one problem."""
        kind = p["kind"]
        again = self.build_again
        if kind == "sdk_location":
            return [("Set SDK location", self.fix_sdk_location)]
        if kind == "compile_sdk":
            return [("Use compileSdk %d" % p["api"], lambda: self.fix_compile_sdk(p["api"]))]
        if kind in ("platform", "build_tools"):
            return [("Install %s" % p["package"].replace(";", " "),
                     lambda: self.install_sdk_packages([p["package"]], then=lambda ok: ok and again()))]
        if kind == "licences":
            return [("Accept licences and build", lambda: self.accept_sdk_licences(then=lambda ok: ok and again()))]
        if kind in ("jdk_old", "jdk_new"):
            return [("Use a suitable JDK", lambda: self.fix_jdk(p.get("need", 17), p.get("max_java"))),
                    ("Choose JDK...", self.sdk_manager_dialog)]
        if kind == "gradle_old":
            return [("Use Gradle %s" % p["version"], lambda: self.fix_gradle_version(p["version"]))]
        if kind == "memory":
            return [("Give Gradle more memory", self.fix_gradle_memory)]
        if kind == "offline":
            return [("Turn off offline mode and build", self.fix_offline)]
        if kind == "exported":
            manifest = os.path.join(self.app_module_dir or "", "src", "main", "AndroidManifest.xml")
            return [("Open AndroidManifest.xml", lambda: self.open_file(manifest))]
        return []

    def build_again(self, stop_first=False):
        tasks, then = getattr(self, "_last_gradle", (None, None))
        self.hide_build_fix()
        if tasks:
            self.run_gradle(tasks, then, stop_first=stop_first)

    # ----- the fixes -----
    def fix_sdk_location(self):
        sdk = next((d for d in sdk_dirs(None) if os.path.isdir(os.path.join(d, "platforms"))), None)
        if not sdk:
            from tkinter import filedialog
            sdk = filedialog.askdirectory(parent=self, title="Choose the Android SDK folder")
            if not sdk:
                return
        path = os.path.join(self.project_path, "local.properties")
        try:
            text, enc, nl = read_text_file(path)
        except (OSError, FileLoadError):
            text, enc, nl = "", "utf-8", "\n"
        value = sdk.replace("\\", "\\\\").replace(":", "\\:")
        if re.search(r"^\s*sdk\.dir\s*=", text, re.M):
            text = re.sub(r"^\s*sdk\.dir\s*=.*$", lambda m: "sdk.dir=" + value, text, flags=re.M)
        else:
            text = text.rstrip("\n") + ("\n" if text.strip() else "") + "sdk.dir=" + value + "\n"
        write_text_file(path, text, enc, nl)
        self.log("local.properties: sdk.dir=%s" % sdk, "t_ok")
        self.build_again()

    def fix_compile_sdk(self, api):
        def write():
            if self.update_gradle({"compileSdk": str(api)}):
                self._reload_tab(self.app_build_file)
                self.log("compileSdk set to %d in %s" % (api, os.path.basename(self.app_build_file)), "t_ok")
                self.build_again()
        sdk = find_sdk(self.project_path)
        if sdk and not has_platform(sdk, api):
            self.install_sdk_packages(["platforms;android-%d" % api], then=lambda ok: ok and write())
        else:
            write()

    def fix_jdk(self, need=17, max_java=None):
        jdks = find_jdks()
        best = pick_jdk(jdks, need, max_java) or pick_jdk(jdks, need)
        if not best:
            self.notify("No JDK %d+ found on this computer. Install JDK 17 (opening the download page)." % need,
                        "t_error")
            webbrowser.open(JDK_DOWNLOAD_URL)
            return
        self.set_gradle_jdk(best[1])
        self.build_again(stop_first=True)

    def fix_gradle_version(self, version):
        path = os.path.join(self.project_path, "gradle", "wrapper", "gradle-wrapper.properties")
        try:
            text, enc, nl = read_text_file(path)
        except (OSError, FileLoadError) as e:
            self.notify("Can't read gradle-wrapper.properties: %s" % e, "t_error")
            return
        new, n = re.subn(r"gradle-[\w.\-]+?-(bin|all)\.zip", lambda m: "gradle-%s-%s.zip" % (version, m.group(1)),
                         text)
        if not n:
            self.notify("No distributionUrl found in gradle-wrapper.properties.", "t_error")
            return
        write_text_file(path, new, enc, nl)
        self._reload_tab(path)
        self.log("Gradle wrapper now uses Gradle %s" % version, "t_ok")
        self.build_again()

    def fix_gradle_memory(self):
        path = os.path.join(self.project_path, "gradle.properties")
        try:
            text, enc, nl = read_text_file(path)
        except (OSError, FileLoadError):
            text, enc, nl = "", "utf-8", "\n"
        new, mb = raise_gradle_heap(text)
        write_text_file(path, new, enc, nl)
        self._reload_tab(path)
        self.log("gradle.properties: Gradle heap is now %d MB" % mb, "t_ok")
        self.build_again(stop_first=True)

    def fix_offline(self):
        self.settings["gradle_offline"] = False
        self.offline_var.set(False)
        save_settings(self.settings)
        self.build_again()

    def _reload_tab(self, path):
        tab = self.tabs.get(norm_path(path)) if path else None
        if tab is not None and not tab.is_modified():
            tab.reload()
