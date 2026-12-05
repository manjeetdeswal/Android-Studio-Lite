"""Start Studio Lite with a given theme / UI scale in a separate process and report what it looks like.

usage: appearance_check.py HOME PROJECT FILE_TO_OPEN SCREENSHOT.png   (HOME must hold the settings file)
Prints one JSON line with the checked values.
"""
import json
import os
import sys

home, project, file_to_open, shot = sys.argv[1:5]
os.environ["HOME"] = os.environ["USERPROFILE"] = home
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import customtkinter as ctk  # noqa: E402

# On Linux CustomTkinter draws rounded corners with a font, re-opened at each new size. On GitHub's runners
# (a fresh home folder and a very large font set) that font lookup can stall Tk for minutes when the UI scale
# changes. The tests don't need font-drawn corners, so use CustomTkinter's font-free polygon drawing there.
if sys.platform.startswith("linux"):
    ctk.DrawEngine.preferred_drawing_method = "polygon_shapes"
from studio_lite import app as app_mod, config  # noqa: E402

ctk.set_appearance_mode(config.UI_THEME.lower())
ctk.set_widget_scaling(config.UI_SCALE)
app = app_mod.LiteIDE()
result = {}


def done():
    try:
        app.load_project(project)
        tab = app.open_file(file_to_open)
        app.update()
        app.notify("Settings saved.", action=("Make Project", lambda: None))
        import time
        end = time.time() + 2
        while time.time() < end:
            app.update()
            time.sleep(0.02)
        label = app.tabbar.items[app_mod.norm_path(tab.path)]["label"]
        result.update(
            ui_theme=config.UI_THEME, ui_scale=config.UI_SCALE, bg=config.BG_COLOR,
            editor_scheme=app.settings["theme"], editor_bg=tab.text.cget("bg"),
            tab_font_size=abs(int(app.tk.call("font", "actual", label.cget("font"), "-size"))) if label else None,
            tree_rowheight=int(str(app.tree.tk.call("ttk::style", "configure", "Treeview", "-rowheight") or 0)),
            editor_font_size=int(app.fonts["normal"].actual("size")),
            menus_folded=app.menus_folded,
            bar_width=app.top_bar.winfo_width(), bar_needed=app._top_bar_needed_width(),
            ctk_scaling=ctk.ScalingTracker.get_widget_scaling(app),
            actions=[w.cget("text") for w in app.status_actions.winfo_children()],
        )
        try:
            from PIL import ImageGrab
            ImageGrab.grab().save(shot)
        except Exception as e:      # noqa: BLE001
            result["shot_error"] = str(e)
    except Exception:               # noqa: BLE001
        import traceback
        result["error"] = traceback.format_exc()
    print(json.dumps(result), flush=True)
    app.on_close()


app.after(800, done)
app.mainloop()
