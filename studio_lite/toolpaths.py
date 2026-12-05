"""Where the external tools are: Android SDK, JDK, adb, emulator, sdkmanager, keytool, Git and scrcpy.

Each tool is found automatically (Windows, Linux and macOS install locations, environment variables, PATH),
and can be set by hand in Tools > SDK, JDK & Tool Paths. A path set by hand (OVERRIDES, saved in the
settings as "tool_paths") always wins; an empty or missing entry means automatic.
"""

import glob
import os
import re
import shutil
import string

from .config import IS_MAC, IS_WIN

OVERRIDES = {}        # tool key -> path chosen by hand

TOOLS = (
    # key, label, folder or file, what it's for
    ("sdk", "Android SDK", "dir", "Building, devices, emulators"),
    ("jdk", "JDK (Gradle, keytool)", "dir", "Gradle needs JDK 17+ for current Android projects"),
    ("adb", "adb", "file", "Devices, Logcat, installing apps"),
    ("emulator", "Emulator", "file", "Starting virtual devices"),
    ("sdkmanager", "sdkmanager", "file", "Installing SDK packages, licences"),
    ("keytool", "keytool", "file", "Keystores for release signing"),
    ("git", "Git", "file", "Version control"),
    ("scrcpy", "scrcpy", "file", "Mirror Screen"),
)
LABELS = {key: label for key, label, _, _ in TOOLS}
KINDS = {key: kind for key, _, kind, _ in TOOLS}


def exe(name):
    return name + (".exe" if IS_WIN else "")


def _script(folder, name):
    """A command-line tool that is a .bat on Windows (sdkmanager)."""
    for n in ((name + ".bat", name + ".cmd", name + ".exe") if IS_WIN else (name,)):
        p = os.path.join(folder, n)
        if os.path.isfile(p):
            return p
    return None


def _unique(paths):
    seen, out = set(), []
    for p in paths:
        if not p:
            continue
        p = os.path.normpath(os.path.expanduser(p))
        key = os.path.normcase(os.path.realpath(p))
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def _drives():
    if not IS_WIN:
        return []
    return ["%s:\\" % d for d in string.ascii_uppercase[2:8] if os.path.isdir("%s:\\" % d)]   # C: .. H:


def _env(name):
    return os.environ.get(name) or ""


# ----------------------------------------------------------------------------- validity
def valid(key, path):
    if not path:
        return False
    if key == "sdk":
        return os.path.isdir(path) and any(os.path.isdir(os.path.join(path, d))
                                           for d in ("platform-tools", "platforms", "cmdline-tools", "build-tools"))
    if key == "jdk":
        return os.path.isfile(os.path.join(path, "bin", exe("java")))
    return os.path.isfile(path)


# ----------------------------------------------------------------------------- automatic search
def sdk_candidates(project=None):
    home = os.path.expanduser("~")
    dirs = [_env("ANDROID_HOME"), _env("ANDROID_SDK_ROOT")]
    if project:
        from .util import read_local_sdk_dir
        dirs.append(read_local_sdk_dir(project))
    if IS_WIN:
        local = _env("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
        dirs += [os.path.join(local, "Android", "Sdk"), os.path.join(local, "Android", "android-sdk")]
        for root in (_env("ProgramFiles(x86)"), _env("ProgramFiles")):
            if root:
                dirs.append(os.path.join(root, "Android", "android-sdk"))
        for d in _drives():
            dirs += [os.path.join(d, "Android", "Sdk"), os.path.join(d, "Android", "android-sdk"),
                     os.path.join(d, "android-sdk"), os.path.join(d, "Android Sdk")]
    elif IS_MAC:
        dirs += [os.path.join(home, "Library", "Android", "sdk"), "/opt/homebrew/share/android-commandlinetools",
                 "/usr/local/share/android-commandlinetools", "/usr/local/share/android-sdk"]
    else:
        dirs += [os.path.join(home, "Android", "Sdk"), os.path.join(home, "Android", "sdk"),
                 os.path.join(home, "android-sdk"), os.path.join(home, ".android", "sdk"), "/opt/android-sdk",
                 "/opt/android/sdk", "/usr/lib/android-sdk", "/usr/local/android-sdk",
                 os.path.join(home, "snap", "androidsdk", "current", "AndroidSDK")]
    adb = shutil.which("adb")              # an SDK whose platform-tools are on PATH
    if adb:
        dirs.append(os.path.dirname(os.path.dirname(os.path.realpath(adb))))
    return [d for d in _unique(dirs) if valid("sdk", d)]


def studio_dirs():
    """Android Studio install folders (their bundled JDK is a good Gradle JDK)."""
    home = os.path.expanduser("~")
    bases = []
    if IS_WIN:
        for root in (_env("ProgramFiles"), _env("ProgramFiles(x86)"), os.path.join(_env("LOCALAPPDATA"), "Programs")):
            if root:
                bases += [os.path.join(root, "Android", "Android Studio"), os.path.join(root, "Android Studio")]
        bases += glob.glob(os.path.join(_env("LOCALAPPDATA"), "Google", "AndroidStudio*")) if _env("LOCALAPPDATA") \
            else []
        for d in _drives():
            bases += [os.path.join(d, "Android", "Android Studio"), os.path.join(d, "Android Studio")]
        tb = os.path.join(_env("LOCALAPPDATA"), "JetBrains", "Toolbox", "apps")
        bases += glob.glob(os.path.join(tb, "AndroidStudio", "ch-*", "*")) + glob.glob(
            os.path.join(tb, "android-studio*"))
    elif IS_MAC:
        bases += ["/Applications/Android Studio.app/Contents",
                  os.path.join(home, "Applications", "Android Studio.app", "Contents")]
        bases += glob.glob("/Applications/Android Studio*.app/Contents")
    else:
        bases += ["/opt/android-studio", os.path.join(home, "android-studio"), "/usr/local/android-studio",
                  "/snap/android-studio/current", "/opt/android-studio-for-platform"]
        bases += glob.glob(os.path.join(home, ".local", "share", "JetBrains", "Toolbox", "apps", "android-studio*"))
        bases += glob.glob(os.path.join(home, ".local", "share", "JetBrains", "Toolbox", "apps", "AndroidStudio",
                                        "ch-*", "*"))
    return [b for b in _unique(bases) if os.path.isdir(b)]


def jdk_candidates():
    """JDK folders, best for Gradle first: Android Studio's JDK, then 17-21 (lowest first), then newer, then older."""
    from .sdk import find_jdks
    jdks = find_jdks()

    def rank(j):
        version, path, label = j
        studio = "android studio" in label.lower() or "android-studio" in path.lower() or \
            os.path.basename(path.rstrip("\\/")) in ("jbr", "jre")
        return (0 if studio and version >= 17 else 1 if 17 <= version <= 21 else 2 if version > 21 else 3, version)
    return [path for _, path, _ in sorted(jdks, key=rank)]


def _sdk_tool(rel, name, project):
    """A tool inside the SDK in use first, then on PATH, then inside any other SDK found."""
    sdks = _unique(([OVERRIDES["sdk"]] if valid("sdk", OVERRIDES.get("sdk")) else []) + sdk_candidates(project))
    found = [os.path.join(sdks[0], *rel)] if sdks else []
    found.append(shutil.which(name))
    return found + [os.path.join(s, *rel) for s in sdks[1:]]


def candidates(key, project=None):
    """Every place the tool was found, best first."""
    home = os.path.expanduser("~")
    if key == "sdk":
        found = sdk_candidates(project)
    elif key == "jdk":
        found = jdk_candidates()
    elif key == "adb":
        found = _sdk_tool(("platform-tools", exe("adb")), "adb", project)
    elif key == "emulator":
        found = _sdk_tool(("emulator", exe("emulator")), "emulator", project)
    elif key == "sdkmanager":
        found = []
        sdks = ([OVERRIDES["sdk"]] if valid("sdk", OVERRIDES.get("sdk")) else []) + sdk_candidates(project)
        for s in _unique(sdks):
            folders = [os.path.join(s, "cmdline-tools", "latest", "bin")]
            folders += sorted(glob.glob(os.path.join(s, "cmdline-tools", "*", "bin")), reverse=True)
            folders.append(os.path.join(s, "tools", "bin"))
            found += [_script(f, "sdkmanager") for f in folders]
        found.append(shutil.which("sdkmanager"))
    elif key == "keytool":
        jdks = ([OVERRIDES["jdk"]] if valid("jdk", OVERRIDES.get("jdk")) else []) + [_env("JAVA_HOME")]
        found = [os.path.join(j, "bin", exe("keytool")) for j in jdks if j]
        found.append(shutil.which("keytool"))
        found += [os.path.join(j, "bin", exe("keytool")) for j in jdk_candidates()]
    elif key == "git":
        found = [shutil.which("git")]
        if IS_WIN:
            for root in (_env("ProgramFiles"), _env("ProgramFiles(x86)"), os.path.join(_env("LOCALAPPDATA"),
                                                                                      "Programs")):
                if root:
                    found += [os.path.join(root, "Git", "cmd", "git.exe"), os.path.join(root, "Git", "bin", "git.exe")]
            found += [os.path.join(home, "scoop", "shims", "git.exe"),
                      os.path.join(home, "AppData", "Local", "GitHubDesktop", "app-*", "resources", "app", "git",
                                   "cmd", "git.exe")]
            found += sorted(glob.glob(found.pop()), reverse=True)
        else:
            found += ["/usr/bin/git", "/usr/local/bin/git", "/opt/homebrew/bin/git"]
    elif key == "scrcpy":
        found = [shutil.which("scrcpy")]
        patterns = []
        if IS_WIN:
            local = _env("LOCALAPPDATA")
            for base in (local, home, os.path.join(home, "Downloads"), os.path.join(home, "Desktop"),
                         _env("ProgramFiles")) + tuple(_drives()):
                if base:
                    patterns += [os.path.join(base, "scrcpy*", "scrcpy.exe"),
                                 os.path.join(base, "scrcpy*", "scrcpy*", "scrcpy.exe")]
            patterns += [os.path.join(local, "Microsoft", "WinGet", "Packages", "Genymobile.scrcpy*", "scrcpy*",
                                      "scrcpy.exe"),
                         os.path.join(home, "scoop", "shims", "scrcpy.exe"), r"C:\ProgramData\chocolatey\bin\scrcpy.exe"]
        else:
            patterns += [os.path.join(home, "scrcpy*", "scrcpy"), os.path.join(home, "Downloads", "scrcpy*", "scrcpy"),
                         "/snap/bin/scrcpy", "/usr/local/bin/scrcpy", "/usr/bin/scrcpy", "/opt/homebrew/bin/scrcpy"]
        for pat in patterns:
            found += sorted(glob.glob(pat), reverse=True)        # newest version folder first
    else:
        raise KeyError(key)
    return [p for p in _unique(found) if valid(key, p)]


def detect(key, project=None):
    found = candidates(key, project)
    return found[0] if found else None


def resolve(key, project=None):
    """The path to use: the one set by hand when it still exists, else the automatic one."""
    manual = OVERRIDES.get(key)
    if manual and valid(key, manual):
        return manual
    return detect(key, project)


def git_exe():
    return resolve("git") or "git"


def describe(key, path):
    """A short note shown next to a path: versions, what's installed. May run the tool (call off the UI thread)."""
    if not valid(key, path):
        return "not found" if not path else "not valid here"
    if key == "sdk":
        def listing(sub, k=lambda n: n):
            try:
                return sorted((d for d in os.listdir(os.path.join(path, sub))
                               if os.path.isdir(os.path.join(path, sub, d))), key=k, reverse=True)
            except OSError:
                return []
        apis = [re.sub(r"\D", "", p) or p for p in listing("platforms", lambda n: int(re.sub(r"\D", "", n) or 0))]
        tools = listing("build-tools")
        return "platforms %s%s" % (", ".join(apis[:4]) or "none", ("; build tools %s" % tools[0]) if tools else "")
    if key == "jdk":
        from .sdk import jdk_version
        v = jdk_version(path)
        return "Java %s" % v if v else "Java (version unknown)"
    if key == "git":
        from .util import run_capture
        rc, out = run_capture([path, "--version"], timeout=10)
        return out.strip().splitlines()[0] if rc == 0 and out.strip() else "found"
    return "found"


def load(settings):
    """Read the paths set by hand from the settings (and older settings keys)."""
    paths = dict(settings.get("tool_paths") or {})
    if settings.get("gradle_jdk") and not paths.get("jdk"):          # before 1.1: Gradle JDK setting
        paths["jdk"] = settings["gradle_jdk"]
    if settings.get("scrcpy_path") and not paths.get("scrcpy"):      # before 1.1: scrcpy location
        paths["scrcpy"] = settings["scrcpy_path"]
    OVERRIDES.clear()
    OVERRIDES.update({k: v for k, v in paths.items() if v and k in LABELS})
    settings["tool_paths"] = dict(OVERRIDES)
    settings["gradle_jdk"] = OVERRIDES.get("jdk", "")
    settings["scrcpy_path"] = OVERRIDES.get("scrcpy", "")


def store(settings, paths):
    """Save new hand-set paths ({key: path or ''}) into the settings and use them from now on."""
    OVERRIDES.clear()
    OVERRIDES.update({k: v for k, v in paths.items() if v and k in LABELS})
    settings["tool_paths"] = dict(OVERRIDES)
    settings["gradle_jdk"] = OVERRIDES.get("jdk", "")
    settings["scrcpy_path"] = OVERRIDES.get("scrcpy", "")
