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

# --- Appearance. Settings can switch it live (appearance.py re-colours every widget), so within one palette
# every role has its own colour value: a live switch maps old value -> new value. ---
def _startup_value(key, default):
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            value = json.load(f).get(key, default)
        return value if type(value) is type(default) else default
    except (OSError, ValueError, AttributeError):
        return default


UI_THEME = "Light" if _startup_value("ui_theme", "Dark") == "Light" else "Dark"
UI_SCALE_CHOICES = (90, 100, 110, 125, 150, 175, 200)
UI_SCALE = min(max(_startup_value("ui_scale", 100), 80), 250) / 100.0

_PALETTES = {
    # Android Studio "New UI" Dark
    "Dark": dict(BG_COLOR="#1E1F22", SURFACE_COLOR="#2B2D30", SURFACE_ELEVATED="#393B40",
                 STRIPE_ACTIVE="#43454A", BORDER="#1D1E21", TREE_SELECTED="#2E436E", TREE_SELECTED_FG="#FFFFFF",
                 TEXT_PRIMARY="#DFE1E5", TEXT_SECONDARY="#868A91", TEXT_MUTED="#C9CCD1", BUTTON_HOVER="#4E5157",
                 SCROLL_THUMB="#4D5056", SCROLL_THUMB_HOVER="#5E6167", TOOLTIP_BG="#3C3F41", SELECTION="#214283",
                 ERROR_TEXT="#F75464", LINK="#5394EC", CRASH_BG="#5C2B2B", CRASH_FG="#FF8A80",
                 RUN_GREEN="#5FB865", DANGER="#DB5C5C", DANGER_HOVER="#E57373"),
    # Android Studio "New UI" Light
    "Light": dict(BG_COLOR="#FFFFFF", SURFACE_COLOR="#F7F8FA", SURFACE_ELEVATED="#EBECF0",
                  STRIPE_ACTIVE="#DFE1E5", BORDER="#E4E6EA", TREE_SELECTED="#D5E1FF", TREE_SELECTED_FG="#000000",
                  TEXT_PRIMARY="#1E1F22", TEXT_SECONDARY="#6C707E", TEXT_MUTED="#3B3E45", BUTTON_HOVER="#E0E2E7",
                  SCROLL_THUMB="#C9CCD6", SCROLL_THUMB_HOVER="#A8ADBD", TOOLTIP_BG="#FEFEFE", SELECTION="#A6D2FF",
                  ERROR_TEXT="#D32F2F", LINK="#3373EE", CRASH_BG="#FDE6E8", CRASH_FG="#C7222D",
                  RUN_GREEN="#1F8A3B", DANGER="#E55765", DANGER_HOVER="#EF7A87"),
}
_P = _PALETTES[UI_THEME]
BG_COLOR = _P["BG_COLOR"]                    # editor / consoles
SURFACE_COLOR = _P["SURFACE_COLOR"]          # toolbars, tool windows, stripes
SURFACE_ELEVATED = _P["SURFACE_ELEVATED"]    # hover, inputs, buttons
STRIPE_ACTIVE = _P["STRIPE_ACTIVE"]
BORDER = _P["BORDER"]
TREE_SELECTED = _P["TREE_SELECTED"]
TREE_SELECTED_FG = _P["TREE_SELECTED_FG"]
TEXT_PRIMARY = _P["TEXT_PRIMARY"]
TEXT_SECONDARY = _P["TEXT_SECONDARY"]
TEXT_MUTED = _P["TEXT_MUTED"]                # file names in trees
BUTTON_HOVER = _P["BUTTON_HOVER"]
SCROLL_THUMB = _P["SCROLL_THUMB"]
SCROLL_THUMB_HOVER = _P["SCROLL_THUMB_HOVER"]
TOOLTIP_BG = _P["TOOLTIP_BG"]
SELECTION = _P["SELECTION"]
ERROR_TEXT = _P["ERROR_TEXT"]
LINK = _P["LINK"]
CRASH_BG = _P["CRASH_BG"]
CRASH_FG = _P["CRASH_FG"]
RUN_GREEN = _P["RUN_GREEN"]
DANGER = _P["DANGER"]
DANGER_HOVER = _P["DANGER_HOVER"]
ON_ACCENT = "#FFFFFE"                        # text on blue buttons / selected menu items
PRIMARY_COLOR = "#3574F0"                    # AS blue (primary buttons, focus)
PRIMARY_HOVER = "#4682FA"
ACCENT_BLUE = PRIMARY_COLOR
ACCENT_BLUE_HOVER = PRIMARY_HOVER

# --- Editor themes ---
THEMES = {
    "Android Studio Light": {
        "bg": "#FFFFFF", "fg": "#080808", "cursor": "#000000", "sel": "#A6D2FF",
        "cur_line": "#F5F8FE", "gutter_bg": "#FFFFFF", "gutter_fg": "#AEB3C2",
        "gutter_cur": "#767A8A", "keyword": "#0033B3", "string": "#067D17",
        "comment": "#8C8C8C", "annotation": "#9E880D", "number": "#1750EB",
        "xml_tag": "#0033B3", "attr": "#174AD4", "search": "#F6E6A5", "search_cur": "#FFC66D",
        "bracket": "#93D9D9", "flash": "#E3F2D9", "error_fg": "#D32F2F",
        "kw_bold": False, "comment_italic": True,
    },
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
CONSOLE_THEMES = {
    "Dark": {"t_error": "#F75464", "t_warn": "#E5C07B", "t_ok": "#6AAB73", "t_cmd": "#5394EC",
             "lv_V": "#868A91", "lv_D": "#5394EC", "lv_I": "#6AAB73", "lv_W": "#E5C07B",
             "lv_E": "#F75464", "lv_F": "#FF6B81"},
    "Light": {"t_error": "#D32F2F", "t_warn": "#9A6700", "t_ok": "#208A3C", "t_cmd": "#3373EE",
              "lv_V": "#6C707E", "lv_D": "#3373EE", "lv_I": "#208A3C", "lv_W": "#9A6700",
              "lv_E": "#D32F2F", "lv_F": "#B00020"},
}
CONSOLE_COLORS = dict(CONSOLE_THEMES[UI_THEME])   # changed in place by a live theme switch
# Git file status colours (Android Studio's)
GIT_THEMES = {
    "Dark": {"git_m": "#6897BB", "git_a": "#629755", "git_u": "#D1675A", "git_d": "#6C6C6C", "git_c": "#E06C75"},
    "Light": {"git_m": "#0A58CA", "git_a": "#1E7F34", "git_u": "#B53B3B", "git_d": "#808080", "git_c": "#D0312D"},
}
GIT_COLORS = dict(GIT_THEMES[UI_THEME])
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
    "theme": "Android Studio %s" % UI_THEME,
    "ui_theme": "Dark",                    # Dark / Light
    "ui_scale": 100,                       # percent
    "check_updates": True,
    "tool_paths": {},                      # SDK / JDK / adb / git... set by hand; missing = found automatically
    "gradle_jdk": "",                      # kept in step with tool_paths["jdk"] (older versions read it)
    "skipped_version": "",
    "last_update_check": 0.0,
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
    if settings["ui_theme"] not in ("Dark", "Light"):
        settings["ui_theme"] = "Dark"
    if settings["ui_scale"] not in UI_SCALE_CHOICES:
        settings["ui_scale"] = min(UI_SCALE_CHOICES, key=lambda c: abs(c - settings["ui_scale"]))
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
