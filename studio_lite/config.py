"""Constants, colours, themes and settings."""

import json
import os
import subprocess
import sys
from tkinter import font as tkfont


APP_NAME = "Studio Lite"
IS_WIN = os.name == "nt"
IS_MAC = sys.platform == "darwin"
SETTINGS_FILE = os.path.join(os.path.expanduser("~"), ".studio_lite_settings.json")
# Older settings files, read once if the current one doesn't exist yet (the app was renamed).
LEGACY_SETTINGS_FILES = (os.path.join(os.path.expanduser("~"), "." + "jeet_studio" + "_settings.json"),
                         "ide_settings.json")

NO_DEVICE = "No Devices"
MAX_TERMINAL_LINES = 5000           # terminal keeps only the newest lines
MAX_OPEN_BYTES = 5 * 1024 * 1024    # refuse to open bigger files
MAX_HIGHLIGHT_CHARS = 400_000       # no syntax colours above this (stays fast)
MAX_TABS = 12                       # oldest *saved* tab closes after this
MAX_SEARCH_MARKS = 2000
SKIP_DIRS = {".git", ".gradle", ".idea", ".cxx", ".kotlin", "build", "release", "__pycache__"}
BINARY_EXTS = {".png", ".webp", ".jpg", ".jpeg", ".gif", ".ico", ".bmp", ".jks", ".keystore",
               ".apk", ".aab", ".jar", ".aar", ".so", ".dex", ".class", ".zip", ".ttf", ".otf",
               ".mp3", ".mp4", ".ogg", ".wav", ".pdf"}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no console flash on Windows

# --- UI chrome: Android Studio "New UI" dark palette ---
BG_COLOR = "#1E1F22"          # editor / consoles
SURFACE_COLOR = "#2B2D30"     # toolbars, tool windows, stripes
SURFACE_ELEVATED = "#393B40"  # hover, inputs, buttons
STRIPE_ACTIVE = "#43454A"
BORDER = "#1E1F22"
PRIMARY_COLOR = "#3574F0"     # AS blue (primary buttons, focus)
PRIMARY_HOVER = "#4682FA"
ACCENT_BLUE = PRIMARY_COLOR
ACCENT_BLUE_HOVER = PRIMARY_HOVER
RUN_GREEN = "#5FB865"
DANGER = "#DB5C5C"
DANGER_HOVER = "#E57373"
TREE_SELECTED = "#2E436E"
TEXT_PRIMARY = "#DFE1E5"
TEXT_SECONDARY = "#868A91"

# --- Editor themes ---
THEMES = {
    "Android Studio Dark": {
        "bg": "#1E1F22", "fg": "#BCBEC4", "cursor": "#CED0D6", "sel": "#214283",
        "cur_line": "#26282E", "gutter_bg": "#1E1F22", "gutter_fg": "#4B5059",
        "gutter_cur": "#A1A3AB", "keyword": "#CF8E6D", "string": "#6AAB73",
        "comment": "#7A7E85", "annotation": "#B3AE60", "number": "#2AACB8",
        "xml_tag": "#D5B778", "attr": "#BABABA", "search": "#32593D", "search_cur": "#FFC66D",
        "kw_bold": False, "comment_italic": False,
    },
    "Material Dark": {
        "bg": "#121212", "fg": "#E0E0E0", "cursor": "#FFFFFF", "sel": "#264F78",
        "cur_line": "#1A1A1A", "gutter_bg": "#1E1E1E", "gutter_fg": "#6E6E6E",
        "gutter_cur": "#E0E0E0", "keyword": "#66BB6A", "string": "#FFA726",
        "comment": "#7A7A7A", "annotation": "#FFD54F", "number": "#4FC3F7",
        "xml_tag": "#42A5F5", "attr": "#CE93D8", "search": "#4D3F00", "search_cur": "#FFC107",
        "kw_bold": True, "comment_italic": True,
    },
    "Dracula": {
        "bg": "#282A36", "fg": "#F8F8F2", "cursor": "#F8F8F2", "sel": "#44475A",
        "cur_line": "#2F3241", "gutter_bg": "#21222C", "gutter_fg": "#6272A4",
        "gutter_cur": "#F8F8F2", "keyword": "#FF79C6", "string": "#F1FA8C",
        "comment": "#6272A4", "annotation": "#FFB86C", "number": "#BD93F9",
        "xml_tag": "#8BE9FD", "attr": "#50FA7B", "search": "#5A4A1A", "search_cur": "#FFB86C",
        "kw_bold": True, "comment_italic": True,
    },
}

# Build / Logcat console colours (Logcat colours follow Android Studio)
CONSOLE_COLORS = {
    "t_error": "#F75464", "t_warn": "#E5C07B", "t_ok": "#6AAB73", "t_cmd": "#5394EC",
    "lv_V": "#868A91", "lv_D": "#5394EC", "lv_I": "#6AAB73", "lv_W": "#E5C07B",
    "lv_E": "#F75464", "lv_F": "#FF6B81",
}
LOGCAT_LEVELS = ["Verbose", "Debug", "Info", "Warn", "Error"]   # matches "VDIWE"

# Project tree icon colours
FILE_ICON_COLORS = {
    ".kt": "#A97BFF", ".kts": "#A97BFF", ".java": "#E8A33D", ".xml": "#E07B53",
    ".gradle": "#5FB865", ".properties": "#9AA7B0", ".toml": "#9AA7B0", ".pro": "#9AA7B0",
    ".png": "#3FA9C9", ".webp": "#3FA9C9", ".jpg": "#3FA9C9", ".jpeg": "#3FA9C9", ".json": "#E5C07B",
    ".md": "#5394EC", ".jks": "#DB5C5C", ".keystore": "#DB5C5C", ".bat": "#9AA7B0",
}
FOLDER_COLORS = {"dir": "#8C9196", "src": "#5394EC", "test": "#6AAB73", "res": "#D5B778",
                 "module": "#5FB865", "gradle": "#5FB865"}

# Tasks shown in the Gradle tool window (run for the app module)
GRADLE_TASKS = [
    ("build", ["assembleDebug", "assembleRelease", "bundleRelease", "build", "clean"]),
    ("install", ["installDebug", "uninstallDebug"]),
    ("verification", ["lint", "testDebugUnitTest", "connectedDebugAndroidTest"]),
    ("help", ["dependencies", "signingReport", "tasks"]),
]

DEFAULT_SETTINGS = {
    "font_family": "",          # "" = pick an installed monospace font automatically
    "font_size": 14,
    "wrap": "none",
    "tab_size": 4,
    "theme": "Android Studio Dark",
    "gradle_offline": False,
    "logcat_app_only": True,
    "last_project": "",
    "project_view": "Android",
    "recent_projects": [],
    "lsp_enabled": False,                  # Kotlin language server is opt-in (~1 GB RAM)
    "lsp_command": "kotlin-lsp --stdio",
    "scrcpy_path": "",
    "find_mask": "",
    "build_variant": "debug",
    "sessions": {},                        # per project: open tabs, cursors
    "layout": {},                          # open tool windows + panel sizes
}

MONO_CANDIDATES = ["Consolas", "Cascadia Mono", "JetBrains Mono", "Ubuntu Mono", "DejaVu Sans Mono",
                   "Liberation Mono", "Noto Sans Mono", "Menlo", "Courier New"]
UI_CANDIDATES = ["Segoe UI", "Ubuntu", "Cantarell", "Noto Sans", "DejaVu Sans", "Liberation Sans",
                 "Helvetica"]

# Gradle "low RAM" profile written by the sidebar button.
LOW_RAM_PROPS = {
    "org.gradle.jvmargs": "-Xmx2048m -XX:MaxMetaspaceSize=512m -XX:+UseParallelGC -Dfile.encoding=UTF-8",
    "kotlin.compiler.execution.strategy": "in-process",   # no second (Kotlin daemon) JVM
    "org.gradle.workers.max": "2",
    "org.gradle.parallel": "false",
    "org.gradle.caching": "true",
    "org.gradle.daemon.idletimeout": "900000",             # daemon frees RAM after 15 idle min
}

# Gradle fields shown in the sidebar: (regex with ONE value group per alternative, kind)
GRADLE_FIELDS = {
    "versionCode": (r"\bversionCode\s*=?\s*(\d+)", "int"),
    "versionName": (r"\bversionName\s*=?\s*[\"']([^\"'\n]*)[\"']", "str"),
    "minSdk": (r"\bminSdk(?:Version)?\s*=?\s*\(?\s*(\d+)", "int"),
    "compileSdk": (r"\bcompileSdk(?:Version)?\s*=?\s*\(?\s*(\d+)"
                   r"|\bcompileSdk\s*\{[^}]*?release\(\s*(\d+)", "int"),
    "targetSdk": (r"\btargetSdk(?:Version)?\s*=?\s*\(?\s*(\d+)", "int"),
}


def load_settings():
    settings = dict(DEFAULT_SETTINGS)
    for path in (SETTINGS_FILE,) + LEGACY_SETTINGS_FILES:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):  # merge, so old files with missing keys still work
            for key, default in DEFAULT_SETTINGS.items():
                if key in data and type(data[key]) is type(default):
                    settings[key] = data[key]
        break
    settings["font_size"] = min(max(settings["font_size"], 8), 32)
    settings["tab_size"] = min(max(settings["tab_size"], 1), 8)
    if settings["wrap"] not in ("none", "word", "char"):
        settings["wrap"] = "none"
    if settings["theme"] not in THEMES:
        settings["theme"] = DEFAULT_SETTINGS["theme"]
    if settings["project_view"] not in ("Android", "Project"):
        settings["project_view"] = "Android"
    settings["recent_projects"] = [p for p in settings["recent_projects"] if isinstance(p, str)][:8]
    return settings


def save_settings(settings):
    try:
        tmp = SETTINGS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2)
        os.replace(tmp, SETTINGS_FILE)
    except OSError:
        pass


def installed_fonts(root):
    return {name.lower(): name for name in tkfont.families(root)}


def pick_font(installed, candidates, fallback):
    for name in candidates:
        if name.lower() in installed:
            return installed[name.lower()]
    return fallback
