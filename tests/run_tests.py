"""End-to-end tests: drives the real IDE against a fake Android project and fake adb/gradlew.

    python tests/run_tests.py            (Windows: just run it; Linux: needs a display, e.g. xvfb-run)
"""
import faulthandler
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import types

# Windows consoles default to cp1252, which can't print names like "\u2630" or "\u2705": always write UTF-8
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import fixture  # noqa: E402

F = fixture.create(os.path.join(tempfile.gettempdir(), "studio_lite_tests"))
PROJ = F["proj"]
BASE = F["base"]
IS_WIN = os.name == "nt"
# isolate settings + put the fake tools first on PATH *before* importing the IDE
os.environ["HOME"] = os.environ["USERPROFILE"] = F["home"]
os.environ["PATH"] = F["tools"] + os.pathsep + os.environ.get("PATH", "")
os.environ["ANDROID_HOME"] = os.environ["ANDROID_SDK_ROOT"] = F["sdk"]      # never touch a real SDK
for _v in ("ANDROID_AVD_HOME", "ANDROID_USER_HOME", "ANDROID_EMULATOR_HOME"):
    os.environ.pop(_v, None)
SHOTS = os.path.join(BASE, "shots")
os.makedirs(SHOTS, exist_ok=True)
# fake Maven repositories + GitHub Releases API on a local web server (no internet needed)
WEB = os.path.join(BASE, "web")
os.makedirs(WEB, exist_ok=True)
with open(os.path.join(WEB, "latest.json"), "w") as f:
    json.dump({"tag_name": "v1.0.0", "html_url": "http://example.invalid/r", "prerelease": False}, f)
WEB_URL = fixture.serve(WEB)
os.environ.update(STUDIO_LITE_GOOGLE_MAVEN=WEB_URL + "/google", STUDIO_LITE_MAVEN_CENTRAL=WEB_URL + "/central",
                  STUDIO_LITE_PLUGIN_PORTAL=WEB_URL + "/portal", STUDIO_LITE_GRADLE_VERSIONS=WEB_URL + "/gradle.json",
                  STUDIO_LITE_RELEASES_URL=WEB_URL + "/latest.json")

os.environ["STUDIO_LITE_NATIVE_DIALOGS"] = "0"     # tests patch tkinter.filedialog; the native-chooser test turns it on
from tkinter import filedialog, messagebox  # noqa: E402
import customtkinter as ctk  # noqa: E402

# On Linux CustomTkinter draws rounded corners with a font, re-opened at each new size. On GitHub's runners
# (a fresh home folder and a very large font set) that font lookup can stall Tk for minutes when the UI scale
# changes. The tests don't need font-drawn corners, so use CustomTkinter's font-free polygon drawing there.
if sys.platform.startswith("linux"):
    ctk.DrawEngine.preferred_drawing_method = "polygon_shapes"
from studio_lite import app as app_mod, config, util  # noqa: E402

ide = types.SimpleNamespace(LiteIDE=app_mod.LiteIDE, PRIMARY_COLOR=config.PRIMARY_COLOR,
                            SETTINGS_FILE=config.SETTINGS_FILE, MAX_TABS=config.MAX_TABS,
                            norm_path=util.norm_path, filedialog=filedialog, messagebox=messagebox)
assert config.SETTINGS_FILE.startswith(F["home"]), "settings must be isolated"

results = []
faulthandler.enable()          # a crash in Tk / X prints the Python stack of every thread instead of nothing
# Hang watchdog: if no check finishes for 3 minutes, print where every thread is and stop (CI would
# otherwise sit silent until the job timeout).
faulthandler.dump_traceback_later(180, exit=True)


def check(name, cond, info=""):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + (("  -- " + str(info)) if not cond and info != "" else ""))
    sys.stdout.flush()
    faulthandler.dump_traceback_later(180, exit=True)


answers = {}
messagebox.askyesno = lambda *a, **k: answers.get("askyesno", True)
messagebox.askyesnocancel = lambda *a, **k: answers.get("askyesnocancel", True)
shown = []
for _fn in ("showerror", "showwarning", "showinfo"):
    setattr(messagebox, _fn, (lambda kind: (lambda *a, **k: shown.append((kind, a))))(_fn))


def pump(sec=0.3):
    end = time.time() + sec
    while time.time() < end:
        app.update()
        time.sleep(0.01)


def wait_job(name, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        pump(0.1)
        if name not in app.jobs:
            return True
    return False


def wait_for(cond, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        pump(0.1)
        if cond():
            return True
    return False


def build_text():
    return app.consoles["build"].content()


def logcat_text():
    return app.consoles["logcat"].content()


def adb_calls():
    try:
        return open(F["adb_log"]).read()
    except OSError:
        return ""


def reset_adb_log():
    open(F["adb_log"], "w").close()


def shot(name):
    pump(0.4)
    try:
        from PIL import ImageGrab
        ImageGrab.grab().save(os.path.join(SHOTS, name + ".png"))
    except Exception as e:
        print("   (screenshot skipped: %s)" % e)


def ttk_style_bg():
    from tkinter import ttk
    return str(ttk.Style(app).lookup("Treeview", "background")).upper()


def tree_children(iid=""):
    return [(app.tree.item(c, "text").strip(), c) for c in app.tree.get_children(iid)]


def open_node(iid):
    app.tree.focus(iid)
    app.tree.item(iid, open=True)
    app.on_tree_open()


def find_child(parent, text_start):
    for t, c in tree_children(parent):
        if t.startswith(text_start):
            return c
    return None


def walk(w):
    for c in w.winfo_children():
        yield c
        yield from walk(c)


def new_toplevel(before):
    tops = [w for w in app.winfo_children() if isinstance(w, ctk.CTkToplevel) and w not in before]
    return tops[-1] if tops else None


def J(*parts):
    return os.path.join(PROJ, *parts)


MAIN_KT = J("app", "src", "main", "java", "com", "example", "demo", "MainActivity.kt")

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")
app = ide.LiteIDE()
pump(0.6)
check("starts with Project window + placeholder", app.active_tool["left"] == "project"
      and app.project_placeholder.winfo_ismapped())
check("bottom & right areas hidden at start", app.active_tool["bottom"] is None and app.active_tool["right"] is None
      and len(app.h_paned.panes()) == 2)
pump(1.2)
check("toolbar device = online device only", list(app.devices) == ["Pixel 7 (emulator-5554)"], app.devices)
check("Device Manager lists unauthorized device too", len(app.device_tree.get_children()) == 2)
shot("01_start")

app.load_project(PROJ)
pump(0.4)
check("project chip shows name", "proj" in app.project_chip.cget("text"))
check("modules from settings.gradle.kts", [m[0] for m in app.modules] == [":app"], app.modules)
check("app module detected", app.app_module == ":app" and app.module_chip.cget("text") == "app")
cur = app.current_tab()
sel = app.tree.selection()
check("first open shows the launcher activity, selected in the tree",
      cur is not None and cur.path.endswith("MainActivity.kt") and sel
      and app.tree.item(sel[0], "text").strip() == "MainActivity", (cur and cur.path, sel))

# ---- Android view ----
top = [t for t, _ in tree_children()]
check("Android view top level: app + Gradle Scripts", top == ["app", "Gradle Scripts"], top)
app_node = find_child("", "app")
kids = [t for t, _ in tree_children(app_node)]
check("app has manifests, kotlin+java, res", kids == ["manifests", "kotlin+java", "res"], kids)
src = find_child(app_node, "kotlin+java"); open_node(src)
pkgs = [t for t, _ in tree_children(src)]
check("packages listed, main before test", pkgs == ["com.example.demo", "com.example.demo (test)"], pkgs)
pkg = find_child(src, "com.example.demo"); open_node(pkg)
files = [t for t, _ in tree_children(pkg)]
check("class names without extension", "MainActivity" in files and "F1" in files, files[:5])
res = find_child(app_node, "res"); open_node(res)
rtypes = [t for t, _ in tree_children(res)]
check("res grouped by type", rtypes == ["drawable", "mipmap", "values"], rtypes)
mip = find_child(res, "mipmap"); open_node(mip)
mk = [t for t, _ in tree_children(mip)]
grp = find_child(mip, "ic_launcher (3)"); open_node(grp) if grp else None
check("qualifier group 'ic_launcher (3)' like AS", grp and [t for t, _ in tree_children(grp)] ==
      ["ic_launcher.xml (anydpi-v26)", "ic_launcher.webp (hdpi)", "ic_launcher.webp (xhdpi)"], mk)
vals = find_child(res, "values"); open_node(vals)
check("strings.xml grouped across values-hi", any(t.startswith("strings.xml (2)") for t, _ in tree_children(vals)),
      tree_children(vals))
# double-click opens the row under the mouse, even when the keyboard focus is elsewhere
f3 = find_child(pkg, "F3")
app.tree.focus(find_child(pkg, "F2"))
app.tree.see(f3); pump(0.1)
box = app.tree.bbox(f3)
import tkinter as _tk  # noqa: E402
app.on_tree_activate(types.SimpleNamespace(y=box[1] + 2, type=_tk.EventType.ButtonPress))
pump(0.1)
check("double-click opens the clicked file", app.current_tab().path.endswith("F3.kt"), app.current_tab().path)
app.close_tab(ide.norm_path(app.current_tab().path))
app.collapse_tree()
for target, label in ((J("app", "src", "main", "res", "values-hi", "strings.xml"), "strings.xml (hi)"),
                      (J("gradle", "libs.versions.toml"), "libs.versions.toml (Version Catalog)"),
                      (J("app", "src", "test", "java", "com", "example", "demo", "ExampleTest.kt"), "ExampleTest")):
    ok = app.reveal_in_tree(target)
    sel = app.tree.selection()
    check("Select Opened File finds %s" % label, ok and sel and app.tree.item(sel[0], "text").strip() == label,
          (ok, sel and app.tree.item(sel[0], "text")))
app.collapse_tree()
gs = find_child("", "Gradle Scripts"); open_node(gs)
gsk = [t for t, _ in tree_children(gs)]
check("Gradle Scripts entries", gsk[:2] == ["build.gradle.kts (Project: proj)", "build.gradle.kts (Module :app)"]
      and "libs.versions.toml (Version Catalog)" in gsk and "settings.gradle.kts (Project Settings)" in gsk, gsk)

# open a file via double-click path
mi = find_child(pkg, "MainActivity")
app.tree.focus(mi); app.on_tree_activate()
pump(0.5)
tab = app.current_tab()
check("double-click opens file", tab is not None and tab.path.endswith("MainActivity.kt"))
check("breadcrumb in status bar", "proj  ›  app  ›  src" in app.status_left.cget("text"),
      app.status_left.cget("text"))
check("status shows Ln:Col / CRLF / UTF-8 / spaces", app.status_pos.cget("text") == "1:1" and
      app.status_eol.cget("text") == "CRLF" and app.status_enc.cget("text") == "UTF-8"
      and app.status_indent.cget("text") == "4 spaces")
check("window title 'project - file - app'", app.title().startswith("proj – MainActivity.kt"), app.title())
check("tab has blue underline", app.tabbar.items[app.current_key]["bar"].cget("bg").lower() == ide.PRIMARY_COLOR.lower())
before = tab.text.get("1.0", "end-1c")
tab.undo()
check("Ctrl+Z after open keeps content", tab.text.get("1.0", "end-1c") == before)
line5 = tab.text.get("5.0", "5.end")
tags_url = tab.text.tag_names("5.%d" % line5.index("https"))
check("https:// in string not comment", "string" in tags_url and "comment" not in tags_url, tags_url)
check("AS colour scheme default (no bold keywords)", app.settings["theme"] == "Android Studio Dark"
      and str(tab.text.tag_cget("keyword", "font")) == str(app.fonts["normal"]))
shot("02_android_view_editor")

# ---- Project view ----
app.view_var.set("Project"); app.set_project_view()
pump(0.2)
top = tree_children()
check("Project view shows real folders", top[0][0] == "proj"
      and any(t == ("gradlew.bat" if IS_WIN else "gradlew") for t, _ in tree_children(top[0][1])))
app.view_var.set("Android"); app.set_project_view()
check("view choice saved", json.load(open(ide.SETTINGS_FILE))["project_view"] == "Android")

# ---- edit + Ctrl+S (save all) ----
tab.text.insert("1.0", "// edited\n")
pump(0.1)
check("modified dot in tab + * in title", app._tab_title(tab).startswith("●") and " *" in app.title())
app.save_all()
raw = open(tab.path, "rb").read()
check("save all keeps CRLF", raw.startswith(b"// edited\r\n") and b"\n" not in raw.replace(b"\r\n", b""))
check("saved message in status bar", "Saved MainActivity.kt" in app.status_left.cget("text"))

# ---- tool windows ----
app.toggle_tool("project")
check("Alt+1 hides Project", app.active_tool["left"] is None and len(app.h_paned.panes()) == 1)
app.toggle_tool("project")
check("Alt+1 shows Project again", app.active_tool["left"] == "project" and len(app.h_paned.panes()) == 2)
app.show_tool("gradle")
check("Gradle window on the right", app.active_tool["right"] == "gradle" and len(app.h_paned.panes()) == 3
      and app.right_stripe.buttons["gradle"]["active"])
app.show_tool("devices")
check("Device Manager replaces Gradle in right area", app.active_tool["right"] == "devices"
      and not app.right_stripe.buttons["gradle"]["active"])
shot("03_device_manager")
app.show_tool("gradle")
tasks = list(app.gradle_task_items.values())
check("gradle tasks tree", ":app:assembleDebug" in tasks and ":app:installDebug" in tasks and ":app:clean" in tasks)

# ---- Make (Ctrl+F9) ----
app.make_project()
check("Run/Make disabled + progress while building", app.btn_run.cget("state") == "disabled" and app._progress_on)
pump(0.1)
check("Build window opens on build", app.active_tool["bottom"] == "build")
check("build finished", wait_job("build"))
pump(0.3)
t = build_text()
check("gradle task + plain console + ANDROID_SERIAL", ":app:assembleDebug --console=plain" in t
      and "ANDROID_SERIAL=emulator-5554" in t, t[-400:])
check("gradlew made executable", IS_WIN or os.access(os.path.join(PROJ, "gradlew"), os.X_OK))
check("progress hidden + buttons back after build", not app._progress_on and app.btn_run.cget("state") == "normal")
shot("04_build_window")

# gradle task double-click
iid = [k for k, v in app.gradle_task_items.items() if v == ":app:clean"][0]
app.gradle_tree.focus(iid)
app._on_gradle_task()
check("task from Gradle window runs", wait_job("build") and ":app:clean --console=plain" in build_text())

# ---- Run ----
reset_adb_log()
app.run_app()
check("run finished", wait_job("build"))
pump(0.3)
calls = adb_calls()
check("installDebug then launch with monkey", ":app:installDebug" in build_text()
      and "shell monkey -p com.example.demo.debug" in calls, calls)

# ---- Logcat ----
reset_adb_log()
app.toggle_tool("logcat")      # Alt+6: opening Logcat auto-starts it
pump(1.5)
calls = adb_calls()
check("exactly ONE logcat stream started", calls.count("logcat -v threadtime") == 1, calls)
check("logcat filtered to app pid", "--pid=4321" in calls)
lt = logcat_text()
check("logcat lines in Logcat window (not Build)", "error line" in lt and "error line" not in build_text())
idx = app.consoles["logcat"].text.search("info", "1.0")
check("Info lines green, Error lines red", idx and "lv_I" in app.consoles["logcat"].text.tag_names(idx))
app.logcat_level.set("Error"); app._on_logcat_filter()
pump(0.4)
lt = logcat_text()
check("level filter Error hides Info", "error line" in lt and " I MyTag" not in lt)
app.logcat_level.set("Verbose")
app.logcat_filter.insert(0, "line 3"); app._on_logcat_filter()
pump(0.2)
lt = [l for l in logcat_text().splitlines() if l.strip()]
check("text filter re-filters existing lines", lt and all("line 3" in l for l in lt), lt[:3])
shot("05_logcat")
app.logcat_filter.delete(0, "end"); app._on_logcat_filter()
proc = app.procs.get("logcat")
app.toggle_logcat()
pump(0.4)
check("logcat stop kills process", proc is not None and proc.poll() is not None and "Start" in app.btn_logcat.cget("text"))

# ---- Save | Tools | Config buttons ----
order = [w for w in app.top_bar.pack_slaves() if isinstance(w, ctk.CTkButton) and w.pack_info()["side"] == "left"]
names = [w.cget("text") for w in order]
i = names.index("Save")
check("Save, Tools, Config sit together after project name", names[i:i + 3] == ["Save", "Tools  \u25be", "Config"]
      and "proj" in names[i - 1], names)
check("no Tools in menu bar any more", "Tools" not in names and "Tools" not in app.menus)
tl = [app.tools_menu.entrycget(k, "label") for k in range(app.tools_menu.index("end") + 1)
      if app.tools_menu.type(k) != "separator"]
check("Tools dropdown items", {"Generate Keystore (.jks)...", "Generate App Icons...", "Low-RAM Gradle Settings...",
                                "Stop Gradle Daemons (free RAM)", "Offline Gradle Builds",
                                "Pair Device Using Wi-Fi..."} <= set(tl), tl)
off_idx = [k for k in range(app.tools_menu.index("end") + 1) if app.tools_menu.type(k) == "checkbutton"][0]
app.tools_menu.invoke(off_idx)
check("Offline toggle in Tools menu saves setting", app.settings["gradle_offline"] is True
      and json.load(open(ide.SETTINGS_FILE))["gradle_offline"] is True)
app.tools_menu.invoke(off_idx)
check("gradle panel has no tool buttons", not [w for w in app.tool_windows["gradle"]["body"].winfo_children()
                                               if isinstance(w, (ctk.CTkButton, ctk.CTkSwitch))])
tab2 = app.current_tab(); tab2.text.insert("end", "\n")
app.btn_save.invoke()
check("Save button saves", not tab2.is_modified())
if sys.platform.startswith("linux"):
    # Only on Linux: on Windows/macOS an open popup menu blocks until someone clicks, which would hang CI.
    app.tools_menu.post(app.btn_tools.winfo_rootx(), app.btn_tools.winfo_rooty() + app.btn_tools.winfo_height())
    shot("08_tools_dropdown")
    app.tools_menu.unpost()

# ---- Config dialog ----
app.btn_config.invoke()
pump(0.4)
e = app._project_structure_entries
check("Project Structure shows values", [e[k].get() for k in ("versionCode", "versionName", "minSdk", "compileSdk",
                                                                "targetSdk")] == ["3", "1.2", "24", "34", "34"])
shot("06_config_dialog")
gtab = app.open_file(J("app", "build.gradle.kts"))
e["versionCode"].delete(0, "end"); e["versionCode"].insert(0, "4")
e["versionName"].delete(0, "end"); e["versionName"].insert(0, "1.3")
ok = app.update_gradle({k: v.get() for k, v in e.items()}, parent=app._project_structure_win)
content = open(J("app", "build.gradle.kts")).read()
check("Project Structure writes build.gradle", ok and "versionCode = 4" in content and 'versionName = "1.3"' in content
      and "versionCode = 999" in content)
check("open build.gradle tab reloaded", "versionCode = 4" in gtab.text.get("1.0", "end"))
shown.clear()
check("invalid value rejected", not app.update_gradle({"versionCode": "abc"}) and shown)
app._project_structure_win.destroy()

# ---- keystore (real keytool) ----
if util.find_keytool():
    app.consoles["build"].clear()
    before_tops = set(w for w in app.winfo_children() if isinstance(w, ctk.CTkToplevel))
    app.generate_keystore()
    pump(0.4)
    win = [w for w in app.winfo_children() if isinstance(w, ctk.CTkToplevel) and w not in before_tops][-1]
    entries = [w for w in walk(win) if isinstance(w, ctk.CTkEntry)]
    check("keystore: default alias is key0", entries[0].get() == "key0", entries[0].get())
    for en, v in zip(entries, ["upload", "S3cr3t\"pa$s%", "S3cr3t\"pa$s%", "25", "Sam, Kumar", "Lite Apps", "Pune", "MH", "in"]):
        en.delete(0, "end"); en.insert(0, v)
    [w for w in walk(win) if isinstance(w, ctk.CTkButton) and w.cget("text") == "Generate .jks"][0].invoke()
    check("keytool done", wait_job("keytool", 60))
    pump(0.3)
    check("keystore created, password never shown", os.path.isfile(os.path.join(PROJ, "release-key.jks"))
          and "S3cr3t" not in build_text(), build_text()[-500:])

else:
    print('SKIP keystore test (no keytool)')

# ---- icons ----
ide.filedialog.askopenfilename = lambda *a, **k: os.path.join(BASE, "src_icon.png")
answers["askyesnocancel"] = True
app.generate_icons()
r = J("app", "src", "main", "res")
check("icons generated, webp + adaptive moved", os.path.isfile(r + "/mipmap-xxxhdpi/ic_launcher_round.png")
      and not os.path.exists(r + "/mipmap-hdpi/ic_launcher.webp")
      and not os.path.exists(r + "/mipmap-anydpi-v26/ic_launcher.xml"))

# ---- low RAM ----
app.apply_low_ram_gradle()
props = open(os.path.join(PROJ, "gradle.properties")).read()
check("low-RAM gradle props", "-Xmx2048m" in props and "-Xmx4g" not in props and "android.useAndroidX=true" in props)

# ---- menus exist and invoke ----
labels = [app.menus["Build"].entrycget(i, "label") for i in range(app.menus["Build"].index("end") + 1)
          if app.menus["Build"].type(i) not in ("separator",)]
check("Build menu like AS", labels[:3] == ["Make Project", "Clean Project", "Rebuild Project"], labels)
app._fill_project_menu()
check("recent projects in project menu", any("proj" in (app.project_menu.entrycget(i, "label") or "")
                                             for i in range(3, app.project_menu.index("end") + 1)))

# ---- tab limit, Ctrl+Tab ----
for i in range(1, 15):
    app.open_file(J("app", "src", "main", "java", "com", "example", "demo", "F%d.kt" % i))
pump(0.2)
check("tabs capped", len(app.tabs) <= ide.MAX_TABS and len(app.tabbar.items) == len(app.tabs))
prev = app.tab_lru[-2]
app.switch_to_previous_tab()
check("Ctrl+Tab goes to previous tab", app.current_key == prev)

# ---- big file speed ----
big = J("app", "src", "main", "java", "com", "example", "demo", "Big.kt")
with open(big, "w") as f:
    for i in range(4500):
        f.write('    val x%d = "value %d" // comment %d\n    fun f%d(a: Int) = a + %d\n' % (i, i, i, i, i))
bt = app.open_file(big)
t0 = time.time(); bt.highlight(); dt = time.time() - t0
check("9k-line highlight fast (%.2fs)" % dt, dt < 1.5)

# final screenshot: AS-like full layout
app.select_tab(ide.norm_path(MAIN_KT)) \
    if ide.norm_path(MAIN_KT) in app.tabs else \
    app.open_file(MAIN_KT)
app.show_tool("build"); app.show_tool("gradle")
app.refresh_tree()
app.update_idletasks(); pump(0.3)
check("active tab visible in tab bar", app.tabbar.items[app.current_key]["frame"].winfo_x() - app.tabbar.canvas.canvasx(0) >= -1 and app.tabbar.items[app.current_key]["frame"].winfo_x() + app.tabbar.items[app.current_key]["frame"].winfo_width() - app.tabbar.canvas.canvasx(0) <= app.tabbar.canvas.winfo_width() + 1)
shot("07_full_layout")

# ==== NEW FEATURE TESTS ====
# ---- #4 editor basics ----
E = types.SimpleNamespace
ed = app.open_file(J("app", "src", "main", "java", "com", "example", "demo", "F1.kt"))
t = ed.text
def set_text(s, cursor="end-1c"):
    t.delete("1.0", "end"); t.insert("1.0", s); t.mark_set("insert", cursor); ed.highlight(); pump(0.05)
set_text("fun a")
ed._on_open_pair(E(char="("))
check("auto-close ( inserts pair, cursor inside", t.get("1.0", "end-1c") == "fun a()" and t.index("insert") == "1.6")
ed._on_close_char(E(char=")"))
check("typing ) over auto-closer moves past it", t.get("1.0", "end-1c") == "fun a()" and t.index("insert") == "1.7")
set_text("val s = ")
ed._on_open_pair(E(char='"'))
check('auto-close "', t.get("1.0", "end-1c") == 'val s = ""')
set_text("// don")
ed._on_open_pair(E(char="'"))
check("no pair for apostrophe after a letter", ed._on_open_pair(E(char="'")) is None)
set_text("hello", "1.0"); t.tag_add("sel", "1.0", "1.5")
ed._on_open_pair(E(char="("))
check("wrap selection in ( )", t.get("1.0", "end-1c") == "(hello)")
set_text("f()", "1.2")
ed._on_backspace(E())
check("backspace inside () deletes both", t.get("1.0", "end-1c") == "f")
set_text("        x", "1.8")
ed._on_backspace(E())
check("backspace in indent goes to previous tab stop", t.get("1.0", "end-1c") == "    x")
set_text("fun a() {\n    \n", "2.4")
ed._on_close_char(E(char="}"))
check("} on blank line outdents", t.get("2.0", "2.end") == "}")
set_text('fun a(b: Int) { val s = "(" ; c(d[0]) }', "1.14")
ed._match_brackets()
r = [str(x) for x in t.tag_ranges("bracket")]
check("bracket match ignores '(' inside string", r == ["1.14", "1.15", "1.38", "1.39"], r)
set_text("a\n    b\nc", "2.2"); t.tag_add("sel", "1.0", "2.end")
ed.toggle_comment()
check("Ctrl+/ comments selected lines", t.get("1.0", "end-1c") == "// a\n//     b\nc", repr(t.get("1.0", "end-1c")))
t.tag_add("sel", "1.0", "2.end"); ed.toggle_comment()
check("Ctrl+/ again uncomments", t.get("1.0", "end-1c") == "a\n    b\nc")
set_text("one\ntwo", "1.1")
ed.duplicate()
check("Ctrl+D duplicates line", t.get("1.0", "end-1c") == "one\none\ntwo" and t.index("insert") == "2.1")
set_text("one\ntwo\nthree", "3.2")
ed.move_lines(-1)
check("Alt+Shift+Up moves line up", t.get("1.0", "end-1c") == "one\nthree\ntwo" and t.index("insert") == "2.2")
ed.move_lines(1)
check("Alt+Shift+Down moves it back", t.get("1.0", "end-1c") == "one\ntwo\nthree")
app.ask_string = lambda title, prompt: "3:2"
set_text("a\nb\nccc", "1.0")
ed.goto_line_dialog()
check("Ctrl+G go to line:col", t.index("insert") == "3.1")
# completion: words from open files + keywords
set_text("val counterValue = 1\nval counterTotal = 2\ncou", "end-1c")
ed._completion_after_key(E(char="u", keysym="u"))
pump(0.1)
check("completion popup shows matching words", ed.completion.visible()
      and ed.completion.items[:2] == ["counterTotal", "counterValue"], ed.completion.items)
ed.completion.move(1)
ed._on_return()
check("Enter accepts completion", t.get("3.0", "3.end") == "counterValue", t.get("3.0", "3.end"))
set_text("ov", "end-1c")
ed.complete()
check("keywords offered (override)", ed.completion.visible() and "override" in ed.completion.items)
ed._on_escape()
check("Esc closes popup", not ed.completion.visible())
t.edit_modified(False)
ed.reload()
app.close_tab(app.current_key)


# ---- #1 clickable build errors ----
P = util.parse_build_link
check("parse Kotlin K2 file:/// error", P("e: file:///C:/p/app/A.kt:12:5 Unresolved")[3:] == (12, 5)
      and P("e: file:///C:/p/app/A.kt:12:5 x")[2].replace("\\", "/").endswith("C:/p/app/A.kt"))
check("parse Kotlin K1 error with Windows path", P(r"e: C:\p\app\A.kt: (7, 3): Unresolved")[2:] == (r"C:\p\app\A.kt", 7, 3))
check("parse javac error", P(r"C:\p\B.java:42: error: cannot find symbol")[2:4] == (r"C:\p\B.java", 42))
check("parse AAPT error", P(r"ERROR: C:\p\res\layout\a.xml:9: AAPT: error: attribute x not found")[2:4]
      == (r"C:\p\res\layout\a.xml", 9))
check("parse Gradle script error", P("Build file '/p/app/build.gradle.kts' line: 15")[2:4] == ("/p/app/build.gradle.kts", 15))
check("plain lines are not links", P("> Task :app:compileDebugKotlin") is None)
open(J(".fake_fail"), "w").close()
app.make_project()
check("failing build finished", wait_job("build"))
pump(0.3)
os.remove(J(".fake_fail"))
bt = app.consoles["build"].text
ranges = bt.tag_ranges("link")
check("error + warning paths underlined", len(ranges) == 4, [str(r) for r in ranges])
check("status says build failed with 1 error", "Build failed: 1 error" in app.status_left.cget("text"),
      app.status_left.cget("text"))
bt.see(ranges[0]); pump(0.1)
x, y, _, _ = bt.bbox(ranges[0])
app.consoles["build"]._click_link(types.SimpleNamespace(x=x + 2, y=y + 2))
pump(0.2)
tab = app.current_tab()
check("click on error opens file at line:col", tab and tab.path == MAIN_KT and tab.text.index("insert") == "6.18",
      tab and tab.text.index("insert"))

# ---- #2 Logcat crash finder ----
wait_for(lambda: "MainActivity.kt" in app.files_by_name)
check("project file index built", "MainActivity.kt" in app.files_by_name)
open(F["crash_flag"], "w").close()
app.clear_logcat()
app.show_tool("logcat")
check("crash appears in Logcat", wait_for(lambda: "FATAL EXCEPTION" in logcat_text(), 10))
os.remove(F["crash_flag"])
pump(0.3)
lt = app.consoles["logcat"].text
pos = lt.search("FATAL EXCEPTION", "1.0")
check("crash line highlighted", pos and "crash" in lt.tag_names(pos))
check("crash counter in Logcat header", "1 crash" in app.crash_label.cget("text"), app.crash_label.cget("text"))
check("status names the exception", "NullPointerException: boom" in app.status_left.cget("text"),
      app.status_left.cget("text"))
links = lt.tag_ranges("link")
linked = [lt.get(links[i], links[i + 1]) for i in range(0, len(links), 2)]
check("own-code frame linked, framework frame not", "MainActivity.kt:6" in linked
      and not any("Activity.java" in l for l in linked), linked)
app.toggle_logcat()
app.select_tab(app.tab_lru[0]) if len(app.tab_lru) > 1 else None
i = linked.index("MainActivity.kt:6")
lt.see(links[2 * i]); pump(0.1)
x, y, _, _ = lt.bbox(links[2 * i])
app.consoles["logcat"]._click_link(types.SimpleNamespace(x=x + 2, y=y + 2))
pump(0.2)
check("click on stack frame opens line 6", app.current_tab().path == MAIN_KT
      and app.current_tab().text.index("insert").startswith("6."))
app.jump_to_crash()
check("jump to crash selects it", lt.tag_ranges("sel") and "FATAL" in lt.get("sel.first", "sel.last"))
shot("09_crash_links")

# ---- #3 Go to File / Find in Files ----
from studio_lite import search as search_mod  # noqa: E402
check("fuzzy: prefix beats subsequence", search_mod.fuzzy_score("main", "MainActivity.kt")
      > search_mod.fuzzy_score("main", "DomainModel.kt"))
check("fuzzy: 'mact' finds MainActivity", search_mod.fuzzy_score("mact", "MainActivity.kt") is not None)
wait_for(lambda: len(app.file_index) > 10)
app.goto_file()
pump(0.3)
win, entry, lb, refresh, accept = app._goto_file_ui
entry.insert(0, "mainact:4")
refresh(types.SimpleNamespace(keysym="4"))
check("Go to File lists MainActivity first", lb.get(0).strip().startswith("MainActivity.kt"), lb.get(0))
shot("10_goto_file")
accept()
pump(0.2)
check("Go to File opens at :line", app.current_tab().path == MAIN_KT and app.current_tab().text.index("insert") == "4.0")
app.find_in_files()
pump(0.3)
fwin, q, mask, case_var, regex_var, word_var, go = app._find_ui
q.delete(0, "end"); q.insert(0, "hello")
go()
check("Find in Files results", wait_for(lambda: "match" in app.find_summary.cget("text"), 10)
      and "1 file" in app.find_summary.cget("text"), app.find_summary.cget("text"))
check("Find window shown at bottom", app.active_tool["bottom"] == "find")
hits = [(k, v) for k, v in app.find_hits.items() if app.find_tree.parent(k)]
check("hit rows show line numbers", hits and app.find_tree.item(hits[0][0], "text").strip().startswith("7:"),
      hits and app.find_tree.item(hits[0][0], "text"))
app.find_tree.focus(hits[0][0]); app._open_find_hit()
check("double-click opens the hit", app.current_tab().text.index("insert").startswith("7."))
app.find_in_files(); pump(0.2)
fwin, q, mask, case_var, regex_var, word_var, go = app._find_ui
q.delete(0, "end"); q.insert(0, r"versionCode\s*=\s*\d+"); regex_var.set(True); mask.delete(0, "end"); mask.insert(0, "*.kts")
go()
check("regex search with file mask", wait_for(lambda: "match" in app.find_summary.cget("text"), 10)
      and "2 matches in 1 file" in app.find_summary.cget("text"), app.find_summary.cget("text"))
shot("11_find_in_files")

# ---- #5 RAM meter ----
from studio_lite import ram as ram_mod  # noqa: E402
snap = ram_mod.memory_snapshot()
check("system RAM measured", snap["total"] and snap["used"] and snap["used"] < snap["total"])
fake = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)",
                         "org.gradle.launcher.daemon.bootstrap.GradleDaemon"])
time.sleep(0.5)
snap = ram_mod.memory_snapshot()
check("Gradle daemon detected", snap["gradle"] > 0 and any(p == fake.pid for p, _, _ in snap["procs"]), snap["procs"])
app._update_ram(snap)
check("status bar shows RAM + Gradle", app.ram_label.cget("text").startswith("RAM ")
      and "Gradle" in app.ram_label.cget("text"), app.ram_label.cget("text"))
shot("12_ram_meter")
app.kill_build_processes()
check("kill Gradle/Kotlin processes", wait_for(lambda: fake.poll() is not None, 5)
      and "Killed 1 process" in app.status_left.cget("text"), app.status_left.cget("text"))

# ---- #6 scrcpy ----
check("scrcpy found on PATH", app.find_scrcpy() and "scrcpy" in os.path.basename(app.find_scrcpy()).lower())
app.mirror_screen()
check("scrcpy job ran", wait_job("scrcpy", 15))
log = open(F["scrcpy_log"]).read()
check("scrcpy started for selected device, light settings, same adb",
      "-s emulator-5554 --max-size 1024 --max-fps 30 --stay-awake" in log and "ADB=" in log
      and "adb" in log.split("ADB=")[1].lower(), log)

# ---- #7 optional Kotlin language server ----
check("language server off by default", app.lsp is None and config.DEFAULT_SETTINGS["lsp_enabled"] is False)
before = set(w for w in app.winfo_children() if isinstance(w, ctk.CTkToplevel))
app.open_settings()
pump(0.3)
swin, lsp_var, lsp_cmd = app._settings_ui
lsp_var.set(True)
lsp_cmd.delete(0, "end"); lsp_cmd.insert(0, F["lsp_cmd"])
[w for w in walk(swin) if isinstance(w, ctk.CTkButton) and w.cget("text") == "OK"][0].invoke()
check("enabling it in Settings starts the server", wait_for(lambda: app.lsp is not None and app.lsp.ready, 10))
tab = app.open_file(MAIN_KT)
tab.text.insert("7.0", "    val x = ERROR_HERE\n")
tab._on_key_release(types.SimpleNamespace(char="E", keysym="E"))
check("diagnostic underline arrives", wait_for(lambda: tab.text.tag_ranges("lsp_error"), 5),
      [str(x) for x in tab.text.tag_ranges("lsp_error")])
tab.text.mark_set("insert", "7.14"); tab._update_cursor()
check("error message shown at cursor", "Unresolved reference: ERROR_HERE" in app.status_left.cget("text"),
      app.status_left.cget("text"))
shot("13_lsp_error")
tab.text.insert("8.0", "    sav\n"); tab.text.mark_set("insert", "8.7")
tab.complete(force=True)
check("completion merges server items", wait_for(lambda: tab.completion.visible()
                                                 and "savedInstanceState" in tab.completion.items, 10),
      (getattr(tab.completion, "items", None), tab.text.bbox("insert"), tab.text.winfo_height()))
tab.completion.hide()
proc = app.lsp.proc
app.settings["lsp_enabled"] = False
app.stop_lsp()
check("server shuts down", wait_for(lambda: proc.poll() is not None, 5) and not tab.text.tag_ranges("lsp_error"))
tab.text.edit_modified(False); tab.reload()

# ---- #8 signing, variants, signed builds ----
from studio_lite import signing as sg, apk_analyzer as az  # noqa: E402
kts_src = fixture.APP_GRADLE
wired = sg.wire_signing(kts_src, kts=True)
check("KTS: loader after plugins, signingConfigs first in android, release uses it",
      wired.index("val keystoreProperties") > wired.index("plugins {")
      and wired.index("signingConfigs {") < wired.index("buildTypes {")
      and 'release {\n            signingConfig = signingConfigs.getByName("release")' in wired
      and "initWith(getByName(\"debug\"))" in wired)
check("KTS: running again changes nothing", sg.wire_signing(wired, kts=True) == wired)
check("KTS: Properties imported, not java.util.Properties() inline (breaks when a 'java' extension exists)",
      wired.startswith("import java.util.Properties\n") and "java.util.Properties()" not in wired
      and "val keystoreProperties = Properties()" in wired)
old_wired = wired.replace("import java.util.Properties\n\n", "").replace("= Properties()", "= java.util.Properties()")
check("KTS: old wiring repaired", sg.repair_kts_signing(old_wired) == wired
      and sg.repair_kts_signing(wired) == wired and sg.repair_kts_signing(kts_src) == kts_src)
check("KTS: import goes after existing imports and @file lines",
      sg.add_kts_import('@file:Suppress("X")\nimport a.B\n\nplugins { }\n')
      == '@file:Suppress("X")\nimport a.B\nimport java.util.Properties\n\nplugins { }\n'
      and sg.add_kts_import("// header\nplugins { }\n").startswith("import java.util.Properties\n\n// header"))
check("keytool alias listing parsed", sg.keystore_aliases(
    "Your keystore contains 2 entries\n\nkey0, Dec 5, 2026, PrivateKeyEntry, \nCertificate fingerprint (SHA-256): AA\n"
    "upload, Dec 5, 2026, PrivateKeyEntry, \n") == ["key0", "upload"])
groovy = "plugins {\n    id 'com.android.application'\n}\nandroid {\n    namespace 'a.b'\n    buildTypes {\n" \
         "        release {\n            minifyEnabled false // '{' in a comment\n        }\n    }\n}\n"
gw = sg.wire_signing(groovy, kts=False)
check("Groovy: wired with Groovy syntax", "def keystoreProperties = new Properties()" in gw
      and "release {\n            signingConfig signingConfigs.release" in gw and "storeFile rootProject.file(" in gw)
gw2 = sg.wire_signing("android {\n    namespace 'a.b'\n}\n", kts=False)
check("Groovy without buildTypes gets one", "buildTypes {\n        release {\n            signingConfig signingConfigs.release"
      in gw2 and gw2.rstrip().endswith("}"))
try:
    sg.wire_signing("android {\n signingConfigs { create(\"x\") { } }\n}", kts=True)
    check("existing signingConfigs left alone", False)
except sg.SigningError:
    check("existing signingConfigs left alone", True)
check("variants from buildTypes", sg.parse_variants(kts_src) == ["debug", "release", "staging"],
      sg.parse_variants(kts_src))
flv = 'android {\n buildTypes { release { } }\n flavorDimensions += "tier"\n productFlavors {\n create("free") { }\n create("pro") { }\n }\n}'
check("variants with one flavor dimension", sg.parse_variants(flv) == ["freeDebug", "freeRelease", "proDebug", "proRelease"],
      sg.parse_variants(flv))
check("properties escaping", sg.props_escape("a\\bé") == "a\\\\b\\u00e9")
check("toolbar variant dropdown", app.variants == ["debug", "release", "staging"] and app.variant() == "debug")
app.variant_var.set("staging"); app._on_variant_selected("staging")
app.make_project()
check("Make uses selected variant", wait_job("build") and ":app:assembleStaging --console=plain" in build_text())
app.variant_var.set("debug"); app._on_variant_selected("debug")
jks = J("release-key.jks")
if not os.path.isfile(jks):
    open(jks, "wb").write(b"dummy")
pwd = 'S3cr3t"pa$s%'
app.signing_dialog(); pump(0.3)
swin, entries, go = app._signing_ui
check("signing dialog: default alias key0", entries["Key alias"].get() == "key0")
entries["Keystore (.jks)"].delete(0, "end"); entries["Keystore (.jks)"].insert(0, jks)
entries["Password"].insert(0, pwd)
go(); pump(0.3)
props = open(J("keystore.properties")).read()
# with keytool, the keystore made above has only the key "upload", so the wrong default alias is corrected
check("keystore.properties written (relative path)", "storeFile=release-key.jks" in props
      and ("keyAlias=upload" if util.find_keytool() else "keyAlias=key0") in props
      and "storePassword=" + pwd in props)
gi = open(J(".gitignore")).read()
check(".gitignore protects secrets", "keystore.properties" in gi and "*.jks" in gi)
check("build.gradle.kts wired + signing ready", app.signing_ready()
      and "signingConfigs.getByName(\"release\")" in open(J("app", "build.gradle.kts")).read())
sg.ensure_gitignore(PROJ)
check(".gitignore not duplicated", open(J(".gitignore")).read().count("keystore.properties") == 1)
app.build_signed("bundle")
check("one-click signed AAB", wait_job("build") and ":app:bundleRelease --console=plain" in build_text()
      and "app-release.aab" in build_text())
app.build_signed("apk")
check("one-click signed APK", wait_job("build") and ":app:assembleRelease" in build_text())
gf = J("app", "build.gradle.kts")
good = open(gf).read()
open(gf, "w").write(good.replace("import java.util.Properties\n\n", "").replace(
    "= Properties()", "= java.util.Properties()"))
app.build_signed("bundle")
check("signed build repairs old java.util.Properties() wiring", wait_job("build") and open(gf).read() == good
      and ":app:bundleRelease" in build_text(), open(gf).read()[:200])

# ---- native Linux file chooser (zenity / kdialog) ----
from studio_lite import dialogs  # noqa: E402
dlg_bin = os.path.join(BASE, "dlgbin")
os.makedirs(dlg_bin, exist_ok=True)
for tool in ("zenity", "kdialog"):
    with open(os.path.join(dlg_bin, tool), "w") as f:
        f.write("#!/bin/sh\nprintf '%s\\n' \"$@\" > \"$FAKE_DLG_ARGS\"\nsleep 0.3\n"
                "[ -n \"$FAKE_DLG_OUT\" ] && printf '%s\\n' \"$FAKE_DLG_OUT\"\nexit \"${FAKE_DLG_RC:-0}\"\n")
    os.chmod(os.path.join(dlg_bin, tool), 0o755)
saved_env = {k: os.environ.get(k) for k in ("PATH", "STUDIO_LITE_NATIVE_DIALOGS", "XDG_CURRENT_DESKTOP", "DISPLAY",
                                            "FAKE_DLG_ARGS", "FAKE_DLG_OUT", "FAKE_DLG_RC")}
if sys.platform.startswith("linux"):
    args_file = os.path.join(BASE, "dlg_args.txt")
    os.environ.update(PATH=dlg_bin + os.pathsep + os.environ["PATH"], STUDIO_LITE_NATIVE_DIALOGS="1",
                      XDG_CURRENT_DESKTOP="X-Cinnamon", FAKE_DLG_ARGS=args_file, FAKE_DLG_RC="0",
                      FAKE_DLG_OUT=os.path.join(PROJ, "my key"), DISPLAY=os.environ.get("DISPLAY") or ":0")
    check("Linux Mint uses zenity", dialogs.native_tool()[0] == "zenity", dialogs.native_tool())
    ticks = []
    app.after(100, lambda: ticks.append(1))
    got = dialogs.ask_save_file(parent=app, initialdir=PROJ, initialfile="release-key.jks", defaultextension=".jks",
                                filetypes=[("Keystore", "*.jks")], title="Save keystore")
    zargs = open(args_file).read().splitlines()
    check("zenity save: path + default extension, window kept running", got == os.path.join(PROJ, "my key.jks")
          and ticks == [1], (got, ticks))
    check("zenity save args", "--save" in zargs and "--confirm-overwrite" in zargs
          and "--filename=" + os.path.join(PROJ, "release-key.jks") in zargs
          and "--file-filter=Keystore | *.jks" in zargs and "--title=Save keystore" in zargs, zargs)
    os.environ["FAKE_DLG_OUT"] = PROJ
    check("zenity folder", dialogs.ask_directory(parent=app, initialdir=PROJ) == PROJ
          and "--directory" in open(args_file).read().splitlines())
    os.environ.update(FAKE_DLG_RC="1", FAKE_DLG_OUT="")
    check("zenity cancel gives ''", dialogs.ask_open_file(parent=app, title="x") == "")
    os.environ["FAKE_DLG_RC"] = "5"                 # chooser broke: fall back to the Tk dialog
    fallback = []
    real_open = filedialog.askopenfilename
    filedialog.askopenfilename = lambda **k: fallback.append(k) or "/from/tk"
    check("broken chooser falls back to Tk", dialogs.ask_open_file(parent=app, title="x") == "/from/tk"
          and fallback and fallback[0]["parent"] is app)
    filedialog.askopenfilename = real_open
    check("Tk dialog: hidden files hidden by default",
          app.tk.eval("set ::tk::dialog::file::showHiddenVar") == "0")
    os.environ.update(XDG_CURRENT_DESKTOP="KDE", FAKE_DLG_RC="0", FAKE_DLG_OUT="/tmp/a.png")
    got = dialogs.ask_open_file(parent=app, initialdir=PROJ, filetypes=[("Images", "*.png *.jpg")])
    kargs = open(args_file).read().splitlines()
    check("KDE uses kdialog", got == "/tmp/a.png" and "--getopenfilename" in kargs
          and "*.png *.jpg|Images" in kargs, kargs)
    for k, v in saved_env.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
os.environ["STUDIO_LITE_NATIVE_DIALOGS"] = "0"
check("native chooser off in tests / on other systems", dialogs.native_tool() == (None, None))

# ---- #9 APK analyzer ----
apk = J("app", "build", "outputs", "apk", "release", "app-release.apk")
aab = J("app", "build", "outputs", "bundle", "release", "app-release.aab")
res = az.analyze(apk)
cats = res["categories"]
check("APK: categories", {"Code (dex)", "Native libraries", "Resources (res)", "Resource table", "Assets",
                          "Signature (META-INF)"} <= set(cats), list(cats))
check("APK: ABI group", "arm64-v8a" in cats["Native libraries"]["groups"])
tips = az.size_tips(res, False)
check("APK: tips mention ABIs/AAB and R8", any("App Bundle" in t for t in tips) and any("R8" in t for t in tips), tips)
resb = az.analyze(aab)
check("AAB: module folders understood", "Code (dex)" in resb["categories"] and "Native libraries" in resb["categories"]
      and "Other" not in resb["categories"], list(resb["categories"]))
filedialog.askopenfilename = lambda *a, **k: apk
app.analyze_apk()
pump(0.3)
awin, atree, _ = app._analysis_ui
check("analyzer window lists categories", len(atree.get_children()) >= 6)
atree.item(atree.get_children()[0], open=True)
shot("14_apk_analyzer")
awin.destroy()

# ---- #10 New Project wizard ----
import xml.etree.ElementTree as ET  # noqa: E402
from studio_lite import wizard as wz  # noqa: E402
for template in wz.TEMPLATES:
    files = wz.project_files("Sam's App & Co", "com.example.newapp", 24, template)
    ok_xml = True
    for rel, text in files.items():
        if rel.endswith(".xml"):
            try:
                ET.fromstring(text.encode("utf-8"))
            except ET.ParseError as e:
                ok_xml = False
                print("   bad xml", rel, e)
    check("%s: all XML files parse" % template, ok_xml)
    try:
        import tomllib
        toml = tomllib.loads(files["gradle/libs.versions.toml"])
        refs_ok = all(v.get("version.ref", v.get("version", {}).get("ref") if isinstance(v.get("version"), dict) else None)
                      in toml["versions"] or "version" not in v for v in toml["libraries"].values())
        check("%s: version catalog is valid TOML" % template, toml["versions"]["agp"] == wz.VERSIONS["agp"]
              and "android-application" in toml["plugins"])
    except ImportError:
        print("   SKIP TOML check (Python < 3.11)")
    gradle = files["app/build.gradle.kts"]
    used = set(re.findall(r"libs\.([\w.]+)", gradle + files["build.gradle.kts"]))
    toml_text = files["gradle/libs.versions.toml"]
    defined = {k.replace("-", ".") for k in re.findall(r"^([\w-]+) = \{", toml_text, re.M)}
    defined |= {"plugins." + k.replace("-", ".") for k in re.findall(r"^([\w-]+) = \{ id", toml_text, re.M)}
    check("%s: every libs.* reference exists in the catalog" % template, used <= defined, used - defined)
    check("%s: MainActivity in package folder" % template,
          "app/src/main/java/com/example/newapp/MainActivity.kt" in files
          and files["app/src/main/java/com/example/newapp/MainActivity.kt"].startswith("package com.example.newapp"))
check("Compose template enables compose", "compose = true" in wz.project_files("A", "a.b", 24, wz.TEMPLATES[1])
      ["app/build.gradle.kts"])
check("package suggestion", wz.suggest_package("My Cool App!") == "com.example.mycoolapp")
# session: remember where we are in the fixture project before switching
main_tab = app.open_file(MAIN_KT)
main_tab.text.mark_set("insert", "5.3")
before_tabs = {t.path for t in app.tabs.values()}
app.new_project_dialog(); pump(0.3)
wwin, template_var, name_e, pkg_e, loc_e, min_var, create = app._wizard_ui
name_e.delete(0, "end"); name_e.insert(0, "Hello World App")
name_e._entry.focus_force(); pump(0.1)
name_e._entry.event_generate("<KeyRelease>", keysym="p")  # real typing lands on the inner entry
pump(0.1)
check("wizard fills package + folder from the name", pkg_e.get() == "com.example.helloworldapp"
      and loc_e.get().endswith("HelloWorldApp"), (pkg_e.get(), loc_e.get()))
newp = os.path.join(BASE, "HelloWorldApp")
loc_e.delete(0, "end"); loc_e.insert(0, newp)
template_var.set(wz.TEMPLATES[1])
shot("15_new_project")
create()
pump(0.3)
check("new project opened", app.project_path == newp and os.path.isfile(os.path.join(newp, "app", "build.gradle.kts")))
check("launcher icons generated", os.path.isfile(os.path.join(newp, "app", "src", "main", "res", "mipmap-xxxhdpi",
                                                               "ic_launcher_round.png")))
check("wrapper job finished", wait_job("new-project", 60))
jar = os.path.join(newp, "gradle", "wrapper", "gradle-wrapper.jar")
if os.path.isfile(jar):
    import zipfile
    check("gradle wrapper installed (jar + scripts)", zipfile.is_zipfile(jar) and os.path.isfile(os.path.join(newp, "gradlew.bat"))
          and (IS_WIN or os.access(os.path.join(newp, "gradlew"), os.X_OK)))
else:
    print("   NOTE: wrapper not downloaded (offline?):", build_text()[-300:])
check("new project tree shows app + Gradle Scripts", [t for t, _ in tree_children()] == ["app", "Gradle Scripts"])

# ---- #11 session restore ----
app.load_project(PROJ)
pump(0.4)
check("session restored: same files reopened", {t.path for t in app.tabs.values()} == before_tabs
      and app.current_tab() is not None, ({t.path for t in app.tabs.values()} ^ before_tabs))
check("session restored: cursor position", app.tabs[ide.norm_path(MAIN_KT)].text.index("insert") == "5.3",
      app.tabs[ide.norm_path(MAIN_KT)].text.index("insert"))
app.show_tool("gradle"); app.show_tool("logcat"); app.toggle_logcat() if app.logcat_on else None
app.save_layout()
saved_layout = json.load(open(ide.SETTINGS_FILE))["layout"]
check("panel layout saved", saved_layout["active"] == {"left": "project", "right": "gradle", "bottom": "logcat"},
      saved_layout)

# ---- #12 Git ----
import shutil  # noqa: E402
if shutil.which("git"):
    for k, v in (("GIT_AUTHOR_NAME", "Test"), ("GIT_AUTHOR_EMAIL", "t@example.com"),
                 ("GIT_COMMITTER_NAME", "Test"), ("GIT_COMMITTER_EMAIL", "t@example.com")):
        os.environ[k] = v
    from studio_lite import git_tools as gt  # noqa: E402
    app.git_init()
    check("git init + detected", app.git_root and os.path.samefile(app.git_root, PROJ))
    gt.run_git(PROJ, "add", "-A"); gt.run_git(PROJ, "commit", "-m", "initial")
    gt.run_git(PROJ, "branch", "-M", "main")
    tab = app.open_file(MAIN_KT)
    tab.text.insert("1.0", "// git change\n"); tab.save()
    newfile = J("app", "src", "main", "java", "com", "example", "demo", "NewThing.kt")
    open(newfile, "w").write("class NewThing\n")
    app.refresh_tree()
    app.refresh_git()
    check("status: modified + unversioned", wait_for(lambda: app.git_status.get(ide.norm_path(MAIN_KT)) == "M"
                                                     and app.git_status.get(ide.norm_path(newfile)) == "?", 10),
          app.git_status)
    check("branch in status bar", "main" in app.branch_label.cget("text") and "(2)" in app.branch_label.cget("text"),
          app.branch_label.cget("text"))
    app.view_var.set("Project"); app.set_project_view()
    root_iid = app.tree.get_children()[0]
    def find_path(target, iid=""):
        for c in app.tree.get_children(iid):
            n = app.tree_nodes.get(c)
            if n and n["path"] and ide.norm_path(n["path"]) == ide.norm_path(target):
                return c
            if n and n["path"] and ide.norm_path(target).startswith(ide.norm_path(n["path"]) + os.sep):
                open_node(c)
                r = find_path(target, c)
                if r:
                    return r
        return None
    pump(0.2)
    mi = find_path(MAIN_KT); ni = find_path(newfile); app_dir = find_path(J("app"))
    check("tree colours: modified blue, unversioned red, folder blue",
          app.tree.item(mi, "tags") == ("git_m",) and app.tree.item(ni, "tags") == ("git_u",)
          and app.tree.item(app_dir, "tags") == ("git_m",), (app.tree.item(mi, "tags"), app.tree.item(ni, "tags")))
    shot("16_git_tree")
    _, _, gpaths = gt.parse_status(PROJ, gt.run_git(PROJ, "status", "--porcelain=v1", "-z", "-b",
                                                     "--untracked-files=all")[1], with_paths=True)
    check("git paths keep their real case (Windows pathspecs are case-sensitive)",
          "app/src/main/java/com/example/demo/NewThing.kt" in gpaths.values(), list(gpaths.values()))
    app.git_commit_dialog(); pump(0.3)
    cwin, ctree, checked, msg, commit = app._commit_ui
    for iid, (on, rel) in list(checked.items()):
        if rel.endswith("NewThing.kt"):
            checked[iid][0] = False
    msg.insert("1.0", "Change MainActivity")
    shot("17_commit_dialog")
    commit()
    check("commit job ran", wait_job("git", 30))
    rc, logout = gt.run_git(PROJ, "log", "--oneline", "-1")
    check("commit created with message, unticked file left out", "Change MainActivity" in logout
          and wait_for(lambda: list(app.git_status.values()) == ["?"], 10), (logout, app.git_status))
    remote = os.path.join(BASE, "remote.git")
    fixture.rmtree(remote)
    subprocess.run(["git", "init", "--bare", "-q", "--initial-branch=main", remote])
    gt.run_git(PROJ, "remote", "add", "origin", remote)
    app.git_push()
    check("push (sets upstream on first push)", wait_job("git", 30)
          and gt.run_git(remote, "log", "--oneline", "-1", "main")[1].strip().endswith("Change MainActivity")
          and "exit code 128" not in build_text(),
          build_text()[-400:])
    clone = os.path.join(BASE, "clone")
    fixture.rmtree(clone)
    subprocess.run(["git", "clone", "-q", remote, clone])
    with open(os.path.join(clone, "app", "src", "main", "java", "com", "example", "demo", "MainActivity.kt"), "ab") as f:
        f.write(b"// from teammate\r\n")
    gt.run_git(clone, "commit", "-qam", "teammate change"); gt.run_git(clone, "push", "-q")
    app.select_tab(ide.norm_path(MAIN_KT))
    app.git_pull()
    check("pull brings the teammate change into the open file", wait_job("git", 30)
          and wait_for(lambda: "// from teammate" in app.tabs[ide.norm_path(MAIN_KT)].text.get("1.0", "end"), 5))
    app.view_var.set("Android"); app.set_project_view()
else:
    print("SKIP git tests (git not installed)")

# ---- Replace in Files / Rename ----
RDIR = J("app", "src", "main", "java", "com", "example", "demo", "rename")
os.makedirs(RDIR, exist_ok=True)
GREETER = os.path.join(RDIR, "Greeter.kt")
USE_KT = os.path.join(RDIR, "Use.kt")
HELPER_JAVA = os.path.join(RDIR, "Helper.java")
with open(GREETER, "wb") as f:      # UTF-8 with BOM + CRLF: both must survive
    f.write("﻿package com.example.demo.rename\r\n\r\nclass Greeter {\r\n    fun hello() = \"hello there\"\r\n"
            "    fun again() = \"hello there\" // second\r\n}\r\n".encode("utf-8"))
with open(USE_KT, "w", encoding="utf-8", newline="\n") as f:
    f.write("package com.example.demo.rename\n\nfun use() = Greeter().hello()\nclass GreeterFactory\n"
            "val greeter = Greeter()  // hello there\n")
with open(HELPER_JAVA, "w", encoding="latin-1", newline="\n") as f:
    f.write("// caf\xe9\nclass Helper { Greeter g = new Greeter(); String s = \"hello there\"; }\n")
app.rebuild_file_index()
check("index sees the new files", wait_for(lambda: any(p.endswith("Helper.java") for p in app.file_index), 10))

app.replace_in_files()
pump(0.3)
fwin, q, mask, case_var, regex_var, word_var, go = app._find_ui
q.insert(0, "hello there"); app._replace_entry.insert(0, "hi there")
mask.delete(0, "end"); mask.insert(0, "*.kt, *.java")
go()
check("Replace in Files preview lists every line",
      wait_for(lambda: "lines in 3 files" in app.find_summary.cget("text"), 10) and len(app.find_lines) == 4,
      (app.find_summary.cget("text"), len(app.find_lines)))
hit_texts = [app.find_tree.item(i, "text") for i in app.find_lines]
check("preview shows old -> new with a tick box",
      all("☑" in t and "→" in t and "hi there" in t for t in hit_texts), hit_texts)
check("apply button counts the ticked lines", app.find_apply_btn.cget("text") == "Replace (4)",
      app.find_apply_btn.cget("text"))
second = [i for i in app.find_lines if "second" in app.find_lines[i]][0]
app.find_tree.focus(second)
app.find_tree.focus_force(); pump(0.1)
app.find_tree.event_generate("<KeyPress-space>", when="now")
pump(0.1)
if second not in app.find_excluded:        # no keyboard focus under some window managers: use what Space calls
    app.toggle_find_hit(second)
check("Space excludes a line", second in app.find_excluded and "☐" in app.find_tree.item(second, "text")
      and app.find_apply_btn.cget("text") == "Replace (3)", (app.find_excluded, app.find_apply_btn.cget("text")))
# a file left open with unsaved edits is changed in the editor and stays unsaved
use_tab = app.open_file(USE_KT)
use_tab.text.insert("end", "// unsaved edit\n")
app.apply_find_replace()
pump(0.3)
g = open(GREETER, "rb").read()
check("replaced, excluded line kept", g.count(b"hi there") == 1 and b'"hello there" // second' in g, g)
check("CRLF and BOM kept", g.startswith(b"\xef\xbb\xbf") and g.count(b"\r\n") == 6 and b"\n\n" not in g.replace(b"\r\n", b""))
check("Latin-1 file stays Latin-1", open(HELPER_JAVA, "rb").read().startswith(b"// caf\xe9\n")
      and b"hi there" in open(HELPER_JAVA, "rb").read())
check("open unsaved file changed in the editor, not on disk",
      "// hi there" in use_tab.text.get("1.0", "end") and use_tab.is_modified()
      and "hello there" in open(USE_KT, encoding="utf-8").read(), app.find_summary.cget("text"))
check("summary reports it", "3 lines in 3 files" in app.find_summary.cget("text")
      and "1 open file left unsaved" in app.find_summary.cget("text"), app.find_summary.cget("text"))
use_tab.undo()
pump(0.1)
check("one Undo reverts the replace in the editor", "// hello there" in use_tab.text.get("1.0", "end")
      and "// unsaved edit" in use_tab.text.get("1.0", "end"), use_tab.text.get("1.0", "end")[-80:])
use_tab.text.edit_modified(False); app.close_tab(ide.norm_path(USE_KT))

# a line changed after the preview is skipped
app.start_find(re.compile("hello there"), "hello there", "*.kt, *.java",
               {"kind": "replace", "repl": "yo", "regex": False, "label": "hello there"})
wait_for(lambda: "lines in" in app.find_summary.cget("text") or "line in" in app.find_summary.cget("text"), 10)
with open(USE_KT, "w", encoding="utf-8", newline="\n") as f:
    f.write("package com.example.demo.rename\n\nfun use() = Greeter().hello()\nclass GreeterFactory\n"
            "val greeter = Greeter()  // hello there, edited elsewhere\n")
app.apply_find_replace()
pump(0.3)
check("line changed since the preview is skipped", app.last_replace_result["stale"] == 1
      and "edited elsewhere" in open(USE_KT, encoding="utf-8").read()
      and "skipped" in app.find_summary.cget("text"), app.last_replace_result)

# regex replace with a group
app.start_find(re.compile(r"fun (\w+)\(\) = \"yo\""), "x", "Greeter.kt",
               {"kind": "replace", "repl": r'fun \1() = "yo!"', "regex": True, "label": "x"})
wait_for(lambda: app.find_apply_btn.cget("state") == "normal", 10)
app.apply_find_replace(); pump(0.2)
check("regex replace with \\1", 'fun again() = "yo!"' in open(GREETER, encoding="utf-8-sig").read(),
      open(GREETER, encoding="utf-8-sig").read())

# Rename: cursor on the class name
gtab = app.open_file(GREETER)
gtab.text.mark_set("insert", "3.8")      # inside "Greeter"
app.rename_symbol("Welcomer")
check("Rename previews whole-word, same-case uses", wait_for(lambda: app.find_mode and app.find_apply_btn.cget(
    "state") == "normal", 10) and app.find_apply_btn.cget("text") == "Rename (4)", app.find_apply_btn.cget("text"))
app.apply_find_replace()
pump(0.3)
WELCOMER = os.path.join(RDIR, "Welcomer.kt")
use = open(USE_KT, encoding="utf-8").read()
check("Rename updates usages but not longer names", "Welcomer().hello()" in use and "class GreeterFactory" in use
      and "val greeter = Welcomer()" in use and "Welcomer g = new Welcomer()" in open(HELPER_JAVA, encoding="latin-1").read(), use)
check("class file renamed and its tab reopened", os.path.isfile(WELCOMER) and not os.path.exists(GREETER)
      and ide.norm_path(WELCOMER) in app.tabs and ide.norm_path(GREETER) not in app.tabs
      and app.current_tab().path == WELCOMER and "class Welcomer" in app.current_tab().text.get("1.0", "end"),
      (app.last_replace_result, list(app.tabs)))
check("new file is in the index", wait_for(lambda: any(p.endswith("Welcomer.kt") for p in app.file_index), 10))
before_names = sorted(os.listdir(RDIR))
app.current_tab().text.mark_set("insert", "3.8")
app.rename_symbol("class")
check("Rename refuses a keyword", not app.find_mode and sorted(os.listdir(RDIR)) == before_names)
shot("16_rename_preview_before")
app.current_tab().text.mark_set("insert", "3.8")
app.rename_symbol("Greeting")
wait_for(lambda: app.find_mode and app.find_apply_btn.cget("state") == "normal", 10)
shot("16_rename_preview")
app.cancel_find_replace()
check("Cancel leaves files alone", "Welcomer" in open(USE_KT, encoding="utf-8").read() and os.path.isfile(WELCOMER))
for key in [k for k in app.tabs if "rename" in k.lower()]:
    app.close_tab(key)
fixture.rmtree(RDIR)
app.rebuild_file_index()

# ======================================================================
# ---- emulator launcher ----
from studio_lite import emulator as emu_mod, buildfix, sdk as sdk_mod, navigation as nav_mod, images as img_mod  # noqa: E402
from studio_lite import templates as tpl_mod, git_tools as gt2  # noqa: E402
GB = 1024 ** 3
check("emulator RAM advice", not emu_mod.ram_advice(2048, {"total": 8 * GB, "used": 7 * GB, "gradle": 0, "kotlin": 0})[0]
      and emu_mod.ram_advice(2048, {"total": 8 * GB, "used": 2 * GB, "gradle": 0, "kotlin": 0})[0])
args = emu_mod.emulator_args("emulator", "X", 2048, "swiftshader_indirect")
check("low-RAM emulator flags", args[1:] == ["-avd", "X", "-memory", "2048", "-gpu", "swiftshader_indirect",
                                             "-no-boot-anim", "-no-snapshot-save", "-no-audio"], args)
app.refresh_devices()
app.refresh_emulators()
check("emulators listed with API and RAM", wait_for(lambda: set(app.avds) == {"Pixel_7_API_34", "Small_Phone_API_30"}
                                                    and app.avds["Small_Phone_API_30"]["api"] == "30"
                                                    and app.avds["Pixel_7_API_34"]["ram"] == 4096, 10), app.avds)
check("running emulator recognised", wait_for(lambda: app.running_avds.get("Pixel_7_API_34") == "emulator-5554", 10)
      and app.avd_tree.set("Pixel_7_API_34", "info") == "Running"
      and app.avd_tree.set("Small_Phone_API_30", "info") == "API 30 2.0 GB",
      (app.running_avds, [app.avd_tree.set(i, "info") for i in app.avd_tree.get_children()]))
app.show_tool("devices")
app.avd_tree.focus("Small_Phone_API_30")
app.start_emulator_dialog()
pump(0.3)
ewin, ram_var, gfx_var, boot_var, save_var, audio_var, wipe_var, advice, estart = app._emulator_ui
check("start dialog defaults: 2 GB, no snapshot save, no audio", ram_var.get() == "2.0 GB" and not save_var.get()
      and audio_var.get() and boot_var.get() == "Quick boot" and advice.cget("text"), advice.cget("text"))
shot("22_emulator_dialog")
estart()
check("emulator starts and boots", wait_for(lambda: "Small Phone API 30 is ready" in app.status_left.cget("text"), 20),
      app.status_left.cget("text"))
emu_calls = open(F["emulator_log"]).read()
check("started with the chosen options", "-avd Small_Phone_API_30 -memory 2048 -gpu auto -no-boot-anim "
                                         "-no-snapshot-save -no-audio" in emu_calls, emu_calls)
check("new emulator selected as the run device", wait_for(lambda: app.get_serial() == "emulator-5556", 10),
      app.get_serial())
app.avd_tree.focus("Small_Phone_API_30")
app.stop_emulator()
check("Stop closes it", wait_for(lambda: "emulator-5556" not in app.devices.values(), 10)
      and app.get_serial() == "emulator-5554", app.devices)
for p in getattr(app, "emulator_procs", {}).values():
    p.kill()

# ---- build-error fixer + SDK / JDK ----
probs = buildfix.diagnose("Dependency 'androidx.core:core:1.17.0' requires libraries and applications that depend on "
                          "it to compile against version 36 or later of the\n      Android APIs.\n")
check("diagnose: compileSdk too low", probs and probs[0]["kind"] == "compile_sdk" and probs[0]["api"] == 36, probs)
samples = {
    "platform": "Failed to find target with hash string 'android-35' in: /sdk",
    "licences": "Failed to install the following Android SDK packages as some licences have not been accepted.\n"
                "     platforms;android-35 Android SDK Platform 35\n",
    "jdk_old": "Android Gradle plugin requires Java 17 to run. You are currently using Java 11.",
    "jdk_new": "BUG! exception in phase 'semantic analysis' Unsupported class file major version 65",
    "gradle_old": "Minimum supported Gradle version is 8.9. Current version is 8.7.",
    "memory": "Exception in thread \"main\" java.lang.OutOfMemoryError: Java heap space",
    "sdk_location": "SDK location not found. Define a valid SDK location with an ANDROID_HOME environment variable",
    "build_tools": "Failed to find Build Tools revision 34.0.0",
    "exported": "android:exported needs to be explicitly specified for element <activity#com.x.Main>.",
}
wrong = {k: [p["kind"] for p in buildfix.diagnose(v)] for k, v in samples.items()
         if not buildfix.diagnose(v) or buildfix.diagnose(v)[0]["kind"] != k}
check("diagnose: platform, licences, JDK, Gradle, memory, SDK location...", not wrong, wrong)
text_mem, mb = buildfix.raise_gradle_heap("org.gradle.jvmargs=-Xmx2048m -Dfile.encoding=UTF-8\nx=1\n")
check("more memory for Gradle keeps the other settings", mb == 3072 and "-Xmx3072m -Dfile.encoding=UTF-8" in text_mem
      and "x=1" in text_mem, text_mem)
FAIL_TEXT = J(".fake_fail_text")
with open(FAIL_TEXT, "w") as f:
    f.write(samples["platform"].replace("35", "33"))
app.make_project()
check("failed build shows a fix", wait_job("build") and wait_for(lambda: app.fix_bar.winfo_ismapped(), 5)
      and "Platform 33" in app.fix_label.cget("text"), getattr(app, "build_problems", None))
shot("23_build_fix")
os.remove(FAIL_TEXT)
fix_btn = app.fix_buttons.winfo_children()[0]
check("fix button says what it does", "Install platforms android-33" in fix_btn.cget("text"), fix_btn.cget("text"))
fix_btn.invoke()
check("fix installs with sdkmanager, then builds again",
      wait_for(lambda: os.path.isdir(os.path.join(F["sdk"], "platforms", "android-33")), 15)
      and wait_for(lambda: "build" in app.jobs or "BUILD SUCCESSFUL" in build_text(), 10) and wait_job("build", 30)
      and "BUILD SUCCESSFUL" in build_text() and not app.fix_bar.winfo_ismapped(),
      open(F["sdkmanager_log"]).read() if os.path.exists(F["sdkmanager_log"]) else "no sdkmanager call")
check("sdkmanager got the SDK root and the licence answer",
      "--sdk_root=%s platforms;android-33 | answered y: True" % F["sdk"] in open(F["sdkmanager_log"]).read())
with open(FAIL_TEXT, "w") as f:
    f.write("Dependency 'androidx.core:core:1.17.0' requires libraries and applications that depend on it to compile "
            "against version 36 or later of the\n      Android APIs.\n")
app.make_project()
wait_job("build")
check("compileSdk problem recognised", wait_for(lambda: "compileSdk 36" in app.fix_label.cget("text"), 5))
os.remove(FAIL_TEXT)
app.fix_buttons.winfo_children()[0].invoke()
check("compileSdk updated in build.gradle.kts and rebuilt", wait_job("build", 30)
      and "compileSdk = 36" in open(J("app", "build.gradle.kts")).read() and "BUILD SUCCESSFUL" in build_text())
app.update_gradle({"compileSdk": "34"})
with open(FAIL_TEXT, "w") as f:
    f.write(samples["jdk_old"])
app.make_project()
wait_job("build")
os.remove(FAIL_TEXT)
check("JDK problem recognised", wait_for(lambda: "Java 17" in app.fix_label.cget("text"), 5), app.fix_label.cget("text"))
jdks = sdk_mod.find_jdks()
check("JDKs found (incl. ~/.jdks)", any(os.path.normcase(j[1]) == os.path.normcase(F["jdk17"]) and j[0] == 17
                                        for j in jdks), jdks)
app.fix_buttons.winfo_children()[0].invoke()
chosen = app.settings.get("gradle_jdk") or ""
# any JDK 17+ found on this computer is right (CI runners have real ones next to the test's fake JDK)
check("JDK fix sets Gradle JDK, stops daemons, rebuilds", wait_job("build", 30) and chosen
      and any(os.path.normcase(j[1]) == os.path.normcase(chosen) and j[0] >= 17 for j in jdks)
      and "JAVA_HOME=%s" % chosen in build_text() and "--stop" in build_text(),
      (chosen, [(j[0], j[1]) for j in jdks], build_text()[-600:]))
app.sdk_manager_dialog()
pump(0.3)
swin2, pkg_var, sinstall, jdk_var, jdk_labels, ssave = app._sdk_ui
check("SDK Manager lists the SDK and JDKs", "17 - jdk-17.0.12" in jdk_labels and jdk_var.get().startswith("17"),
      (jdk_labels, jdk_var.get()))
shot("24_sdk_manager")
jdk_var.set(jdk_labels[0])
ssave()
check("Gradle JDK back to automatic", app.settings["gradle_jdk"] == "")

# ---- navigation ----
decls = nav_mod.declarations("package a\nclass Foo(val x: Int) {\n    private fun bar() = 1\n    val baz: Int get() = 2\n"
                             "}\nfun String.shout() = uppercase()\nobject Single\ninternal data class D(val a: Int)\n"
                             "fun interface Click { fun on() }\n", ".kt")
check("Kotlin declarations", [(n, k) for n, k, _, _ in decls] == [
    ("Foo", "class"), ("bar", "fun"), ("baz", "val"), ("shout", "fun"), ("Single", "object"), ("D", "class"),
    ("Click", "interface")], decls)
jdecls = nav_mod.declarations("public class Foo {\n  private static final String TAG = \"x\";\n"
                              "  public void run(int a) {\n    if (a > 0) {\n      return;\n    }\n  }\n}\n", ".java")
check("Java declarations", [(n, k) for n, k, _, _ in jdecls] == [("Foo", "class"), ("TAG", "field"),
                                                                  ("run", "method")], jdecls)
NDIR = J("app", "src", "main", "java", "com", "example", "demo", "nav")
os.makedirs(NDIR, exist_ok=True)
HELPER = os.path.join(NDIR, "Helper.kt")
USER = os.path.join(NDIR, "User.kt")
with open(HELPER, "w", newline="\n") as f:
    f.write("package com.example.demo.nav\n\nobject Helper {\n    fun greet(name: String) = \"hi $name\"\n}\n\n"
            "fun String.shout() = uppercase()\n")
with open(USER, "w", newline="\n") as f:
    f.write("package com.example.demo.nav\n\nclass User {\n    fun go() {\n        Helper.greet(\"x\")\n"
            "        \"a\".shout()\n        val s = R.string.app_name\n        val d = R.drawable.ic_arrow\n"
            "    }\n}\n")
app.refresh_tree()
check("symbol index built", wait_for(lambda: "greet" in (getattr(app, "symbol_index", None) or {}).get("symbols", {})
                                     and ("drawable", "ic_arrow") in app.symbol_index["res"], 15))
utab = app.open_file(USER)
utab.text.mark_set("insert", "5.17")             # inside greet
app.goto_definition()
pump(0.2)
check("Ctrl+B jumps to the declaration", app.current_tab().path == HELPER
      and app.current_tab().text.index("insert") == "4.8", (app.current_tab().path, app.current_tab().text.index("insert")))
app.navigate_back(); pump(0.1)
check("Back returns to the call", app.current_tab().path == USER and app.current_tab().text.index("insert") == "5.17",
      app.current_tab().text.index("insert"))
app.navigate_forward(); pump(0.1)
check("Forward goes to the declaration again", app.current_tab().path == HELPER)
app.select_tab(ide.norm_path(USER)); pump(0.1)
utab.text.see("6.12"); pump(0.2)
bx = utab.text.bbox("6.13")
app.goto_definition(types.SimpleNamespace(widget=utab.text, x=bx[0] + 1, y=bx[1] + 2))
pump(0.2)
check("Ctrl+Click on an extension function", app.current_tab().path == HELPER
      and app.current_tab().text.index("insert").startswith("7."), app.current_tab().text.index("insert"))
app.select_tab(ide.norm_path(USER))
utab.text.mark_set("insert", "8.29")             # ic_arrow
app.goto_definition(); pump(0.2)
check("R.drawable.x opens the drawable", app.current_tab().path.endswith("ic_arrow.xml"), app.current_tab().path)
app.select_tab(ide.norm_path(USER))
utab.text.mark_set("insert", "7.27")             # app_name: in values and values-hi
app.goto_definition(); pump(0.3)
cwin, centry, clb, shown_items, caccept = app._choose_ui
check("two declarations: a chooser lists both", len(shown_items) == 2, shown_items)
caccept(); pump(0.2)
check("chooser jumps", app.current_tab().path.endswith("strings.xml"))
app.select_tab(ide.norm_path(HELPER))
app.current_tab().text.mark_set("insert", "4.10")
app.goto_definition(); pump(0.5)
check("Ctrl+B on a declaration finds its usages", wait_for(lambda: "usages of greet" in app.find_summary.cget("text")
                                                           and "2 matches" in app.find_summary.cget("text"), 10),
      app.find_summary.cget("text"))
app.file_structure(); pump(0.3)
cwin, centry, clb, shown_items, caccept = app._choose_ui
check("File Structure lists the file's declarations", [i[0] for i in shown_items] == ["C Helper", "ƒ greet",
                                                                                       "ƒ shout"], shown_items)
centry.insert(0, "sho"); app._choose_ui[1].event_generate("<KeyRelease>"); pump(0.1)
cwin.destroy()
htab = app.current_tab()
htab.text.insert("end", "fun brandNew() = 1\n")
htab.save()
check("saving updates the index", "brandNew" in app.symbol_index["symbols"])

# ---- Git: change markers, diff, branches ----
check("line changes: add / mod / del", gt2.line_changes(["a", "b", "c", "d"], ["a", "B", "c", "x", "d"]) ==
      {2: "mod", 4: "add"} and gt2.line_changes(["a", "b", "c"], ["a", "c"]) == {1: "del"},
      gt2.line_changes(["a", "b", "c"], ["a", "c"]))
if app.git_root:
    mtab = app.open_file(MAIN_KT)
    mtab.text.edit_modified(False); mtab.reload()
    head_lines = mtab.text.get("1.0", "end-1c").split("\n")
    mtab.text.insert("1.0", "// brand new line\n")
    mtab.text.delete("4.0", "4.end"); mtab.text.insert("4.0", "// changed")
    mtab._on_key_release(types.SimpleNamespace(char="x", keysym="x"))
    check("gutter shows added and changed lines",
          wait_for(lambda: mtab.change_marks.get(1) == "add" and mtab.change_marks.get(4) == "mod", 5)
          and wait_for(lambda: mtab.gutter.find_withtag("mark"), 3), mtab.change_marks)
    shot("25_git_gutter")
    app.show_diff(MAIN_KT); pump(0.3)
    dwin, dtexts, drows = app._diff_ui
    check("side-by-side diff", any(r[4] == "add" and r[3] == "// brand new line" for r in drows)
          and any(r[4] == "mod" and r[3] == "// changed" for r in drows)
          and dtexts[0].get("1.0", "end").count("\n") == dtexts[1].get("1.0", "end").count("\n"))
    shot("26_diff")
    dwin.destroy()
    mtab.text.edit_modified(False); mtab.reload()
    app.new_branch("feature-x")
    check("new branch created and checked out", wait_job("git", 20) and wait_for(lambda: app.git_branch == "feature-x", 10)
          and "feature-x" in app.list_branches(), app.git_branch)
    app.checkout_branch("main")
    check("switch branch", wait_job("git", 20) and wait_for(lambda: app.git_branch == "main", 10), app.git_branch)
    app.new_branch("bad name")
    check("invalid branch name refused", "not a valid branch name" in app.status_left.cget("text"))
else:
    print("SKIP git change tests (no repository)")

# ---- device tools ----
app.settings["media_dir"] = os.path.join(BASE, "media")
app.last_media = None
app.take_screenshot()
check("screenshot saved as PNG", wait_for(lambda: app.last_media and os.path.isfile(app.last_media), 10)
      and open(app.last_media, "rb").read(4) == b"\x89PNG", app.last_media)
pump(0.3)
shot("27_screenshot")
for w in app.winfo_children():
    if isinstance(w, ctk.CTkToplevel):
        w.destroy()
REC_FLAG = os.path.join(F["tools"], "recording")
app.start_recording()
check("recording started", wait_for(lambda: os.path.exists(REC_FLAG), 10) and "Stop" in app.btn_record.cget("text"))
app.stop_recording()
check("recording saved as MP4", wait_for(lambda: app.last_media and app.last_media.endswith(".mp4")
                                         and os.path.isfile(app.last_media), 15)
      and b"ftyp" in open(app.last_media, "rb").read(16) and "Record" in app.btn_record.cget("text"), app.last_media)
app.show_tool("explorer"); pump(0.3)
roots = {app.explorer_tree.item(i, "text").strip(): i for i in app.explorer_tree.get_children()}
check("Device Explorer roots incl. the app's private files", "Phone storage (/sdcard)" in roots
      and "App files: com.example.demo.debug" in roots, list(roots))


def load_dir(iid):
    done = []
    app.load_explorer_dir(iid, then=lambda: done.append(1))
    wait_for(lambda: done, 10)
    return {app.explorer_tree.item(i, "text").strip(): i for i in app.explorer_tree.get_children(iid)}


sd = load_dir(roots["Phone storage (/sdcard)"])
check("folders listed", "Download" in sd and "DCIM" in sd, list(sd))
dl = load_dir(sd["Download"])
check("files with sizes", "notes.txt" in dl and app.explorer_tree.set(dl["notes.txt"], "size") == "21 B",
      [(k, app.explorer_tree.set(v, "size")) for k, v in dl.items()])
app.explorer_tree.focus(dl["notes.txt"])
app._explorer_activate()
check("double-click opens a copy in the editor", wait_for(lambda: app.current_tab()
                                                          and app.current_tab().path.endswith("notes.txt"), 10)
      and "hello from the phone" in app.current_tab().text.get("1.0", "end"))
shot("28_device_explorer")
appfiles = load_dir(roots["App files: com.example.demo.debug"])
files_dir = load_dir(appfiles["files"])
app.explorer_tree.focus(files_dir["state.json"])
pulled = os.path.join(BASE, "state_copy.json")
app.explorer_pull(local=pulled)
check("save a private app file (run-as)", wait_for(lambda: os.path.isfile(pulled), 10)
      and open(pulled).read() == '{"ok": true}\n')
upload = os.path.join(BASE, "upload me.txt")
with open(upload, "w") as f:
    f.write("up")
app.explorer_tree.focus(sd["Download"])
app.explorer_push(local=upload)
check("upload into a folder", wait_for(lambda: os.path.isfile(os.path.join(F["devicefs"], "sdcard", "Download",
                                                                          "upload me.txt")), 10))
dl = load_dir(sd["Download"])
app.explorer_tree.focus(dl["upload me.txt"])
app.explorer_delete()
check("delete on the device", wait_for(lambda: not os.path.exists(os.path.join(F["devicefs"], "sdcard", "Download",
                                                                              "upload me.txt")), 10))
app.show_tool("terminal"); pump(0.2)
term = app.consoles["terminal"]
app.run_terminal("echo hello-term")
check("terminal runs a command", wait_for(lambda: "hello-term" in term.content() and "[exit code 0]" in term.content(), 10),
      term.content()[-300:])
app.run_terminal("cd app")
check("cd changes the terminal folder", os.path.normcase(app.terminal_cwd()) == os.path.normcase(J("app")))
app.run_terminal("cd ..")
app.run_terminal("exit 3")
check("exit code shown", wait_for(lambda: "[exit code 3]" in term.content(), 10))
app.run_terminal('"%s" -c "import time; time.sleep(30)"' % sys.executable)
pump(0.5)
app.stop_terminal()
check("stop a running command", wait_for(lambda: "terminal" not in app.procs and "^C" in term.content(), 10))
app.term_entry.insert(0, "x"); app._term_history(-1)
check("Up recalls the last command", "time.sleep" in app.term_entry.get(), app.term_entry.get())
shot("29_terminal")

# ---- Logcat extras ----
app.logcat_package_var.set("All apps"); app._on_logcat_apponly()
app.clear_logcat()
app.start_logcat()
check("logcat lists installed apps", wait_for(lambda: "com.other.app" in app.logcat_app_menu.cget("values"), 10),
      app.logcat_app_menu.cget("values"))
wait_for(lambda: logcat_text().count("\n") > 10, 10)
app.toggle_logcat_pause()
before_pause = logcat_text()
pump(0.6)
check("pause freezes the view but keeps collecting", logcat_text() == before_pause
      and "Resume (+" in app.logcat_pause_btn.cget("text"), app.logcat_pause_btn.cget("text"))
app.toggle_logcat_pause()
check("resume shows everything", len(logcat_text()) > len(before_pause))
app.toggle_logcat_regex()
app.logcat_filter.delete(0, "end"); app.logcat_filter.insert(0, r"info \d+$"); app._on_logcat_filter()
lines = [l for l in logcat_text().splitlines() if l.strip()]
check("regex filter", lines and all(re.search(r"info \d+$", l) for l in lines), lines[:3])
app.logcat_filter.delete(0, "end"); app.logcat_filter.insert(0, "(unclosed"); app._on_logcat_filter()
check("bad regex is flagged, not fatal", app.logcat_filter.cget("border_color") == config.DANGER)
saved_log = os.path.join(BASE, "logcat.txt")
app.logcat_filter.delete(0, "end"); app.toggle_logcat_regex()
app.save_logcat(saved_log)
check("save Logcat to a file", os.path.isfile(saved_log) and "MyTag" in open(saved_log).read())
reset_adb_log()
app.logcat_package_var.set("com.other.app"); app._on_logcat_apponly()
check("pick another app", wait_for(lambda: "pidof -s com.other.app" in adb_calls(), 10)
      and wait_for(lambda: "showing only com.other.app" in logcat_text(), 10))
shot("30_logcat_extras")
app.logcat_package_var.set("My app"); app._on_logcat_apponly()
app.stop_logcat()

# ---- live templates ----
TPL = os.path.join(NDIR, "Tmpl.kt")
with open(TPL, "w", newline="\n") as f:
    f.write("package com.example.demo.nav\n\nclass Tmpl {\n    fun f() {\n        \n    }\n}\n")
ttab = app.open_file(TPL)
ttab.text.mark_set("insert", "5.8"); ttab.text.insert("insert", "logd")
ttab._on_tab()
body = ttab.text.get("1.0", "end-1c")
check("logd + Tab expands, cursor inside the quotes", 'Log.d(TAG, "")' in body
      and ttab.text.get("insert -1c", "insert +1c") == '""', body)
check("missing import added after package", body.startswith("package com.example.demo.nav\n\nimport android.util.Log\n"),
      body[:80])
ttab.undo()
check("one Ctrl+Z undoes the template", "logd" in ttab.text.get("1.0", "end") and "import" not in
      ttab.text.get("1.0", "end"), ttab.text.get("1.0", "end"))
ttab.text.mark_set("insert", "7.1"); ttab.text.insert("insert", "\ncomp")
ttab._on_tab()
check("comp: a Composable with the cursor at the name", "@Composable\nfun () {\n    \n}" in ttab.text.get("1.0", "end")
      and ttab.text.get("insert", "insert +2c") == "()" and "import androidx.compose.runtime.Composable" in
      ttab.text.get("1.0", "end"), ttab.text.get("1.0", "end"))
ttab.text.mark_set("insert", "end-1c"); ttab.text.insert("insert", "\nxyz")
ttab._on_tab()
check("unknown word + Tab just indents", ttab.text.get("insert linestart", "insert").startswith("xyz "))
check("Java templates", tpl_mod.expand("A.java", "sout", "")[0] == "System.out.println();")
ttab.text.edit_modified(False)
app.close_tab(ide.norm_path(TPL))

# ---- images and vector drawables ----
check("colour parsing", img_mod.parse_color("#F00") == (255, 0, 0, 255) and img_mod.parse_color("#80FF0000") ==
      (255, 0, 0, 128) and img_mod.parse_color("?attr/colorControlNormal") == (117, 117, 117, 255))
pts = img_mod.PathParser("M0,0 a1 1 0 001 1z").parse()
check("arc flags without spaces", len(pts) == 1 and len(pts[0]) > 3 and abs(pts[0][-1][0] - 1) < 1e-6)
PNG = J("app", "src", "main", "res", "mipmap-hdpi", "other.png")
itab = app.open_file(PNG)
pump(0.3)
check("PNG opens as a picture", isinstance(itab, img_mod.ImageTab) and itab.image is not None
      and "10 × 10 px" in itab.size_text and "10 × 10" in app.status_enc.cget("text"), itab.size_text)
shot("31_image_tab")
check("image tabs don't break Save All / sessions", app.save_all(quiet=True) is not False)
app.save_session()
VEC = J("app", "src", "main", "res", "drawable", "ic_arrow.xml")
vtab = app.open_file(VEC)
check("vector drawable gets a live preview", vtab.preview is not None and wait_for(lambda: vtab.preview.ok, 5))
vimg, _ = img_mod.render_vector(vtab.text.get("1.0", "end-1c"), 48, vtab.preview._resolve)
check("@color/ resolved from colors.xml", vimg.getpixel((24, 30))[:3] == (0x35, 0x74, 0xF0), vimg.getpixel((24, 30)))
shot("32_vector_preview")
vtab.text.delete("4.0", "4.end"); vtab.text.insert("4.0", '    <path android:fillColor="#000" android:pathData="M12,2Q" />')
vtab._on_key_release(types.SimpleNamespace(char="x", keysym="x"))
check("broken path: the preview says why", wait_for(lambda: not vtab.preview.ok, 5)
      and "Can't preview" in vtab.preview.info.cget("text"), vtab.preview.info.cget("text"))
vtab.text.edit_modified(False)
app.close_tab(ide.norm_path(VEC)); app.close_tab(ide.norm_path(PNG))
for key in [k for k in app.tabs if os.sep + "nav" + os.sep in k or "notes.txt" in k]:
    app.tabs[key].text.edit_modified(False)
    app.close_tab(key)
fixture.rmtree(NDIR)
app.rebuild_file_index()

# ---- no emoji in the UI: libXft 2.3.4 (Ubuntu 22.04, Mint 21...) crashes drawing colour-emoji fonts ----
import glob as _glob  # noqa: E402


def _emoji_chars(text):
    found = set(c for c in text if ord(c) >= 0x1F000 or 0x23E9 <= ord(c) <= 0x23FA or 0x2B50 <= ord(c) <= 0x2B55)
    for m in re.finditer(r"\\U([0-9a-fA-F]{8})|\\u(23[eE][9a-fA-F]|23[fF][0-9aA]|2[bB]5[0-5])", text):
        found.add(chr(int(m.group(1) or m.group(2), 16)))
    return found


emoji = {os.path.basename(p): sorted(_emoji_chars(open(p, encoding="utf-8").read()))
         for p in _glob.glob(os.path.join(HERE, "..", "studio_lite", "*.py"))}
check("no emoji-only characters in the UI", not any(emoji.values()), {k: v for k, v in emoji.items() if v})

# ---- Tk objects freed by background threads are finalized on the UI thread ----
from studio_lite import tksafe  # noqa: E402
import threading as _th  # noqa: E402
import tkinter.font as _tkf  # noqa: E402
_holder = [_tkf.Font(app, family="TkDefaultFont", size=9), tk_var := ctk.StringVar(app, value="x")]
_fname = str(_holder[0])
del tk_var
_t = _th.Thread(target=lambda: _holder.clear())          # the last references die in a worker thread
_t.start(); _t.join()
check("Tk cleanup from a worker thread is queued, not run there", tksafe.pending_count() >= 2
      and _fname in app.tk.splitlist(app.tk.call("font", "names")), tksafe.pending_count())
pump(0.3)
check("and done on the UI thread", tksafe.pending_count() == 0
      and _fname not in app.tk.splitlist(app.tk.call("font", "names")))

# ---- SDK, JDK & tool paths ----
from studio_lite import toolpaths  # noqa: E402
nc = os.path.normcase
check("SDK found automatically (ANDROID_HOME)", nc(toolpaths.detect("sdk", PROJ) or "") == nc(F["sdk"]),
      toolpaths.candidates("sdk", PROJ))
check("JDKs found (incl. ~/.jdks)", any(nc(p) == nc(F["jdk17"]) for p in toolpaths.candidates("jdk")),
      toolpaths.candidates("jdk"))
check("adb, emulator, sdkmanager found", nc(os.path.dirname(toolpaths.resolve("adb", PROJ) or "")) == nc(F["tools"])
      and nc(os.path.dirname(toolpaths.resolve("emulator", PROJ) or "")) == nc(F["tools"])
      and nc(toolpaths.resolve("sdkmanager", PROJ) or "").startswith(nc(F["sdk"])),
      [toolpaths.resolve(k, PROJ) for k in ("adb", "emulator", "sdkmanager")])
check("SDK's own description", "platforms 36, 34" in toolpaths.describe("sdk", F["sdk"]),
      toolpaths.describe("sdk", F["sdk"]))
check("older settings carried over", (lambda s: (toolpaths.load(s), toolpaths.OVERRIDES.copy())[1])(
    {"gradle_jdk": F["jdk17"], "scrcpy_path": F["scrcpy"]}) == {"jdk": F["jdk17"], "scrcpy": F["scrcpy"]})
toolpaths.store(app.settings, {})
shown.clear()
app.tool_paths_dialog()
ui = app._paths_ui
check("Tool Paths dialog detects everything", wait_for(lambda: ui["state"]["detected"], 20)
      and nc(ui["rows"]["sdk"]["combo"].get()) == nc(F["sdk"])
      and "Found automatically" in ui["rows"]["sdk"]["status"].cget("text")
      and "platforms 36, 34" in ui["rows"]["sdk"]["status"].cget("text"),
      {k: (r["combo"].get(), r["status"].cget("text")) for k, r in ui["rows"].items()})
shot("33_tool_paths")
rows = ui["rows"]
rows["adb"]["combo"].set(os.path.join(BASE, "no", "such", "adb")); ui["set_manual"]("adb")
check("a wrong path is shown in red", "this isn't the adb program" in rows["adb"]["status"].cget("text"),
      rows["adb"]["status"].cget("text"))
ui["save"]()
check("and Save refuses it", shown and shown[-1][0] == "showerror" and ui["win"].winfo_exists()
      and not toolpaths.OVERRIDES, shown[-1:])
rows["adb"]["auto_fn"]()
check("Auto goes back to the found one", nc(os.path.dirname(rows["adb"]["combo"].get())) == nc(F["tools"])
      and not rows["adb"]["manual"])
rows["jdk"]["combo"].set(F["jdk17"]); ui["set_manual"]("jdk")
ui["sdk_dir"].set(True)
ui["save"]()
pump(0.2)
saved = json.load(open(config.SETTINGS_FILE))
check("a JDK chosen by hand is saved", saved["tool_paths"] == {"jdk": F["jdk17"]} and not ui["win"].winfo_exists(),
      saved.get("tool_paths"))
env = app.gradle_env()
check("Gradle gets that JDK and the SDK", nc(env["JAVA_HOME"]) == nc(F["jdk17"])
      and nc(env["ANDROID_HOME"]) == nc(F["sdk"]), (env.get("JAVA_HOME"), env.get("ANDROID_HOME")))
check("keytool follows the chosen JDK", nc(toolpaths.resolve("keytool") or "") == nc(
    os.path.join(F["jdk17"], "bin", "keytool.exe" if os.name == "nt" else "keytool")) or
    not os.path.isfile(os.path.join(F["jdk17"], "bin", "keytool.exe" if os.name == "nt" else "keytool")))
lp = open(J("local.properties")).read()
check("sdk.dir written to local.properties", "sdk.dir=" + F["sdk"].replace("\\", "\\\\").replace(":", "\\:") in lp, lp)
app.tool_paths_dialog()
ui = app._paths_ui
wait_for(lambda: ui["state"]["detected"], 20)
check("dialog shows the hand-set JDK", nc(ui["rows"]["jdk"]["combo"].get()) == nc(F["jdk17"])
      and "Set by hand" in ui["rows"]["jdk"]["status"].cget("text") and "Java 17" in
      ui["rows"]["jdk"]["status"].cget("text"), ui["rows"]["jdk"]["status"].cget("text"))
ui["rows"]["jdk"]["auto_fn"]()
ui["save"]()
check("Auto clears it again", toolpaths.OVERRIDES == {} and json.load(open(config.SETTINGS_FILE))["tool_paths"] == {})
_real_sdk_candidates = toolpaths.sdk_candidates
toolpaths.sdk_candidates = lambda project=None: []       # as if no SDK were installed (CI machines have real ones)
app.check_tool_paths()
check("missing SDK reported at start", wait_for(lambda: "Android SDK not found" in app.status_left.cget("text"), 10)
      and [w.cget("text") for w in app.status_actions.winfo_children()] == ["Set paths..."],
      app.status_left.cget("text"))
toolpaths.sdk_candidates = _real_sdk_candidates
app._restore_breadcrumb()

# ---- dependency update checker ----
from studio_lite import deps, wizard, updates  # noqa: E402
check("version order", deps.version_key("1.10.0") > deps.version_key("1.9.2")
      and deps.version_key("2.0.0") > deps.version_key("2.0.0-rc01") > deps.version_key("2.0.0-beta02")
      and deps.version_key("2024.12.01") > deps.version_key("2024.09.00"))
check("stable only, same flavour", deps.newest(["1.0", "1.1", "1.2-alpha01"], "1.0") == "1.1"
      and deps.newest(["33.3.1-android", "33.3.1-jre", "34.0-beta"], "33.0.0-android") == "33.3.1-android"
      and deps.newest(["1.0-beta01", "1.0-rc01"], "1.0-alpha01") == "1.0-rc01")
fixture.write_maven_metadata(os.path.join(WEB, "google"), "androidx.core", "core-ktx", ["1.15.0", "1.16.0", "1.17.0-alpha01"])
fixture.write_maven_metadata(os.path.join(WEB, "google"), "com.android.application",
                             "com.android.application.gradle.plugin", ["8.7.3", "8.8.0", "9.0.0"])
fixture.write_maven_metadata(os.path.join(WEB, "portal"), "org.jetbrains.kotlin.android",
                             "org.jetbrains.kotlin.android.gradle.plugin", ["2.0.21", "2.1.0", "2.2.0-RC"])
fixture.write_maven_metadata(os.path.join(WEB, "central"), "junit", "junit", ["4.12", "4.13.2"])
fixture.write_maven_metadata(os.path.join(WEB, "google"), "androidx.test.ext", "junit", ["1.2.1"])
fixture.write_maven_metadata(os.path.join(WEB, "google"), "androidx.test.espresso", "espresso-core", ["3.6.1"])
fixture.write_maven_metadata(os.path.join(WEB, "google"), "androidx.appcompat", "appcompat", ["1.7.0", "1.7.1"])
fixture.write_maven_metadata(os.path.join(WEB, "google"), "com.google.android.material", "material", ["1.12.0"])
fixture.write_maven_metadata(os.path.join(WEB, "google"), "androidx.constraintlayout", "constraintlayout", ["2.2.0"])
fixture.write_maven_metadata(os.path.join(WEB, "central"), "com.google.guava", "guava",
                             ["33.0.0-android", "33.3.1-android", "33.3.1-jre", "34.0-beta"])
with open(os.path.join(WEB, "gradle.json"), "w") as f:
    json.dump({"version": "8.12", "downloadUrl": "x"}, f)
DEPS = os.path.join(BASE, "DepsDemo")
fixture.rmtree(DEPS)
for rel, text in wizard.project_files("Deps Demo", "com.example.deps", 24, wizard.TEMPLATES[0]).items():
    path = os.path.join(DEPS, *rel.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    nl = "\r\n" if rel.endswith(".toml") else "\n"      # CRLF catalog: line endings must survive
    with open(path, "w", encoding="utf-8", newline=nl) as f:
        f.write(text)
APP_KTS = os.path.join(DEPS, "app", "build.gradle.kts")
with open(APP_KTS, "a", encoding="utf-8") as f:
    f.write('\ndependencies {\n    implementation("com.google.guava:guava:33.0.0-android")\n'
            '    implementation("com.example:missing:1.0")\n}\n')
app.load_project(DEPS)
pump(0.5)
app.deps_result = None
app.check_dependency_updates()
check("dependency check finishes", wait_for(lambda: app.deps_result is not None, 30), build_text()[-300:])
ups, uptodate, probs = app.deps_result
found = {u["label"]: (u["current"], u["latest"], u["major"]) for u in ups}
check("updates found (stable, newest)", found.get("coreKtx") == ("1.15.0", "1.16.0", False)
      and found.get("kotlin") == ("2.0.21", "2.1.0", False) and found.get("appcompat") == ("1.7.0", "1.7.1", False)
      and found.get("com.google.guava:guava") == ("33.0.0-android", "33.3.1-android", False)
      and found.get("Gradle") == ("8.11.1", "8.12", False), found)
check("major AGP update flagged", found.get("agp") == ("8.7.3", "9.0.0", True), found)
check("up-to-date and missing ones reported", any(r["label"] == "junit" for r in uptodate)
      and any("com.example:missing" in r["label"] for r in probs), ([r["label"] for r in uptodate], probs))
dwin, ticks, apply_deps = app._deps_ui
check("major update starts unticked", [v.get() for v, u in ticks if u["label"] == "agp"] == [False]
      and all(v.get() for v, u in ticks if u["label"] != "agp"))
shot("17_dependency_updates")
toml_path = os.path.join(DEPS, "gradle", "libs.versions.toml")
toml_tab = app.open_file(toml_path)
apply_deps()
pump(0.3)
toml = open(toml_path, "rb").read().decode("utf-8")
check("catalog updated in place", 'coreKtx = "1.16.0"' in toml and 'kotlin = "2.1.0"' in toml
      and 'agp = "8.7.3"' in toml and toml.count("\r\n") == toml.count("\n"), toml)
check("open catalog tab reloaded", 'coreKtx = "1.16.0"' in toml_tab.text.get("1.0", "end") and not toml_tab.is_modified())
check("plain coordinate + Gradle wrapper updated",
      'guava:33.3.1-android"' in open(APP_KTS, encoding="utf-8").read()
      and "gradle-8.12-bin.zip" in open(os.path.join(DEPS, "gradle", "wrapper", "gradle-wrapper.properties")).read())
check("Make Project offered", [w.cget("text") for w in app.status_actions.winfo_children()] == ["Make Project"])
app.deps_result = None
app.check_dependency_updates()
wait_for(lambda: app.deps_result is not None, 30)
check("second check: only the skipped major one left", [u["label"] for u in app.deps_result[0]] == ["agp"],
      [u["label"] for u in app.deps_result[0]])
for w in app.winfo_children():
    if isinstance(w, ctk.CTkToplevel):
        w.destroy()
app.close_tab(ide.norm_path(toml_path))

# ---- update notifier ----
import webbrowser  # noqa: E402
opened = []
webbrowser.open = lambda url, *a, **k: opened.append(url)
app.update_info = "unset"
app.check_for_updates(manual=True)
check("no update: says it is the latest", wait_for(lambda: app.update_info != "unset", 10)
      and "is the latest version" in app.status_left.cget("text"), app.status_left.cget("text"))
with open(os.path.join(WEB, "latest.json"), "w") as f:
    json.dump({"tag_name": "v9.9.0", "html_url": "http://example.invalid/r/9.9.0", "prerelease": False}, f)
app.update_info = "unset"
app.check_for_updates(manual=False)
check("newer release announced", wait_for(lambda: app.update_info != "unset", 10)
      and "Studio Lite 9.9.0 is available" in app.status_left.cget("text")
      and app.update_badge.winfo_ismapped() and "9.9.0" in app.update_badge.cget("text"),
      app.status_left.cget("text"))
shot("18_update_available")
links = {w.cget("text"): w for w in app.status_actions.winfo_children()}
links["Download"].event_generate("<Button-1>")
pump(0.1)
check("Download opens the release page", opened == ["http://example.invalid/r/9.9.0"], opened)
app.skip_update(app.update_info)
app.update_info = "unset"
app.check_for_updates(manual=False)
wait_for(lambda: app.update_info != "unset", 10)
check("skipped version stays quiet", app.settings["skipped_version"] == "9.9.0"
      and not app.update_badge.winfo_ismapped() and "9.9.0 is available" not in app.status_left.cget("text"))
with open(os.path.join(WEB, "latest.json"), "w") as f:
    json.dump({"tag_name": "v10.0.0-beta1", "html_url": "x", "prerelease": True}, f)
app.update_info = "unset"
app.check_for_updates(manual=True)
check("pre-releases ignored", wait_for(lambda: app.update_info != "unset", 10) and app.update_info is None)
check("checked at most once a day", app.settings["last_update_check"] > time.time() - 60)

# ---- appearance: Light theme + UI scale, applied live ----
from studio_lite import appearance  # noqa: E402


def color_snapshot():
    """Every colour of every widget, to check a Dark -> Light -> Dark round trip changes nothing."""
    snap = {}
    for w in appearance.all_widgets(app):
        if isinstance(w, appearance.CTK_CLASSES):
            for attr in appearance.CTK_COLOR_ATTRS:
                try:
                    snap[(str(w), attr)] = str(w.cget(attr))
                except Exception:  # noqa: BLE001
                    pass
            continue
        try:
            keys = set(w.keys())
        except Exception:  # noqa: BLE001
            continue
        for opt in appearance.TK_COLOR_OPTIONS:
            if opt in keys:
                snap[(str(w), opt)] = str(w.cget(opt))
    return snap


check("every palette colour maps one way", not appearance.palette_conflicts(), appearance.palette_conflicts())
app.select_tab(ide.norm_path(APP_KTS)) if ide.norm_path(APP_KTS) in app.tabs else app.open_file(APP_KTS)
pump(0.3)
before = color_snapshot()
top_h, tree_font = app.top_bar.winfo_reqheight(), app.uf(11).actual("size")
app.open_settings()
pump(0.3)
ui_theme_var, ui_scale_var, updates_var = app._settings_appearance
ui_theme_var.set("Light"); ui_scale_var.set("125%")
swin = app._settings_ui[0]
[w for w in walk(swin) if isinstance(w, ctk.CTkButton) and w.cget("text") == "OK"][0].invoke()
pump(0.5)
saved = json.load(open(config.SETTINGS_FILE))
check("appearance saved", saved["ui_theme"] == "Light" and saved["ui_scale"] == 125
      and saved["theme"] == "Android Studio Light", (saved["ui_theme"], saved["ui_scale"], saved["theme"]))
from studio_lite import layout as layout_mod  # noqa: E402
cur_tab = app.current_tab()
check("Light theme applied without a restart",
      config.UI_THEME == "Light" and layout_mod.BG_COLOR == "#FFFFFF"
      and app.status_left.master.cget("bg").upper() == "#F7F8FA"
      and app.btn_tools.cget("fg_color").upper() == "#EBECF0" and app.cget("fg_color").upper() == "#F7F8FA"
      and cur_tab.text.cget("bg").upper() == "#FFFFFF"
      and ttk_style_bg() == "#F7F8FA" and ctk.get_appearance_mode() == "Light",
      (config.UI_THEME, app.status_left.master.cget("bg"), app.btn_tools.cget("fg_color"), cur_tab.text.cget("bg"),
       ttk_style_bg()))
check("UI scale applied without a restart", app.uf(11).actual("size") == round(11 * 1.25)
      and app.top_bar.cget("height") == round(42 * 1.25)
      and ctk.ScalingTracker.widget_scaling == 1.25
      and int(app.fonts["normal"].actual("size")) == round(app.settings["font_size"] * 1.25),
      (app.uf(11).actual("size"), app.top_bar.cget("height"), ctk.ScalingTracker.widget_scaling))
app.find_in_files(); pump(0.3)
fwin = app._find_ui[0]
check("dialogs opened afterwards are light and bigger", fwin.cget("fg_color").upper() == "#FFFFFF"
      and fwin.winfo_width() >= int(520 * 1.25 * app.window_scaling()) - 2, (fwin.cget("fg_color"), fwin.winfo_width()))
shot("19_light_125_live")
fwin.destroy(); pump(0.1)
app.apply_ui_theme("Dark"); app.apply_ui_scale(1.0)
app.settings.update(ui_theme="Dark", ui_scale=100, theme="Android Studio Dark")
for t in app.tabs.values():
    t.apply_settings()
pump(0.5)
after = color_snapshot()
diff = [(k, before[k], after[k]) for k in before if k in after and before[k].lower() != after[k].lower()
        and before[k].startswith("#")                    # CustomTkinter's own named colours follow its mode
        and k[0] != str(app.status_left)]                # the status text colour changes with each message
check("Dark -> Light -> Dark round trip restores every colour", not diff, diff[:8])
check("and every size", app.top_bar.winfo_reqheight() == top_h and app.uf(11).actual("size") == tree_font,
      (app.top_bar.winfo_reqheight(), top_h))
for theme, scale, name in (("Light", 125, "19_light_125"), ("Dark", 150, "20_dark_150"), ("Light", 100, "21_light")):
    look_home = os.path.join(BASE, "home_" + name)
    os.makedirs(look_home, exist_ok=True)
    with open(os.path.join(look_home, os.path.basename(config.SETTINGS_FILE)), "w") as f:
        json.dump({"ui_theme": theme, "ui_scale": scale}, f)
    out = subprocess.run([sys.executable, os.path.join(HERE, "appearance_check.py"), look_home, PROJ, MAIN_KT,
                          os.path.join(SHOTS, name + ".png")], capture_output=True, text=True, timeout=120)
    try:
        look = json.loads(out.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        look = {"error": out.stdout[-500:] + out.stderr[-1500:]}
    if name == "19_light_125":
        check("Light theme starts light", look.get("bg") == "#FFFFFF" and look.get("editor_bg") == "#FFFFFF"
              and look.get("editor_scheme") == "Android Studio Light", look)
        check("UI scale 125%: bigger tabs, rows and editor text", look.get("ctk_scaling") == 1.25
              and look.get("tab_font_size") == 14 and look.get("tree_rowheight", 0) >= 32
              and look.get("editor_font_size") == round(app.settings["font_size"] * 1.25), look)
    elif name == "20_dark_150":
        check("UI scale 150%: menus fold into \u2630 only when the bar is too narrow",
              look.get("menus_folded") == (look.get("bar_needed", 0) > look.get("bar_width", 0) > 1)
              and look.get("tab_font_size") == 16 and look.get("bg") == "#1E1F22", look)
    else:
        check("100%: default sizes", look.get("tab_font_size") == 11 and look.get("ctk_scaling") == 1.0
              and look.get("menus_folded") == (look.get("bar_needed", 0) > look.get("bar_width", 0) > 1), look)
app.settings.update(ui_theme="Dark", ui_scale=100, theme="Android Studio Dark")
app.open_file(APP_KTS)

# ---- closing stops everything Studio Lite started ----
from studio_lite import cleanup  # noqa: E402
session = os.environ.get(cleanup.SESSION_VAR, "")
check("session id set for everything we start", session.startswith("%d-" % os.getpid())
      and app.gradle_env().get(cleanup.SESSION_VAR) == session)
if sys.platform.startswith("linux"):
    tools_dir = os.path.join(BASE, "fake_running_tools")
    os.makedirs(tools_dir, exist_ok=True)
    for tool in ("java", "qemu-system-x86_64", "adb", "firefox"):
        with open(os.path.join(tools_dir, tool), "w") as f:
            f.write("#!/bin/sh\ntrap 'exit 0' TERM\nwhile :; do sleep 0.2; done\n")
        os.chmod(os.path.join(tools_dir, tool), 0o755)

    def start_tool(tool, *args, ours=True):
        env = dict(os.environ)
        if not ours:
            env.pop(cleanup.SESSION_VAR, None)
        return subprocess.Popen([os.path.join(tools_dir, tool)] + list(args), env=env, start_new_session=True,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    daemon = start_tool("java", "org.gradle.launcher.daemon.bootstrap.GradleDaemon", "8.9")
    kotlin = start_tool("java", "org.jetbrains.kotlin.daemon.KotlinCompileDaemon")
    qemu = start_tool("qemu-system-x86_64", "-avd", "Pixel")
    adb_server = start_tool("adb", "fork-server", "server")
    other_daemon = start_tool("java", "GradleDaemon", ours=False)         # e.g. Android Studio's
    browser = start_tool("firefox", "https://example.invalid")             # opened by us, not a build tool
    terminal = subprocess.Popen(["/bin/sh", "-c", "sleep 30"], **util.popen_kwargs())
    app.procs["terminal"] = terminal
    time.sleep(0.5)
    found = {pid for pid, _ in cleanup.session_processes()}
    check("finds our daemons, emulator and adb server only",
          {daemon.pid, kotlin.pid, qemu.pid, adb_server.pid} <= found
          and not {other_daemon.pid, browser.pid} & found, (found, daemon.pid, other_daemon.pid, browser.pid))
    real_psutil, cleanup.psutil = cleanup.psutil, None
    found_proc = {pid for pid, _ in cleanup.session_processes()}
    cleanup.psutil = real_psutil
    check("without psutil: same result from /proc", found_proc == found, (found_proc, found))
    order = [name for _, name in cleanup.session_processes()]
    check("emulators are stopped first", order and order[0].startswith("qemu"), order)
    t0 = time.time()
    stopped = app.stop_child_processes(grace=2.0)
    for p in (daemon, kotlin, qemu, adb_server, terminal):
        try:
            p.wait(3)
        except subprocess.TimeoutExpired:
            pass
    check("closing stops Gradle + Kotlin daemons, emulator, adb server, terminal",
          all(p.poll() is not None for p in (daemon, kotlin, qemu, adb_server, terminal))
          and {daemon.pid, kotlin.pid} <= set(stopped) and not app.procs,
          [(p.args[0], p.poll()) for p in (daemon, kotlin, qemu, adb_server, terminal)])
    check("leaves Android Studio's daemon and the browser alone", other_daemon.poll() is None and browser.poll() is None)
    check("stopping is quick", time.time() - t0 < 8, time.time() - t0)
    for p in (other_daemon, browser):
        p.terminate(); p.wait(5)
else:
    check("stop_child_processes runs", isinstance(app.stop_child_processes(grace=1.0), list))

# close
cur = app.current_tab(); cur.text.insert("1.0", "x")
answers["askyesnocancel"] = None
app.on_close()
check("cancel close keeps window", app.winfo_exists())
answers["askyesnocancel"] = False
app.on_close()
print()
failed = [n for n, ok in results if not ok]
print("%d/%d passed" % (len(results) - len(failed), len(results)))
print("FAILED:", failed)
sys.exit(1 if failed else 0)
