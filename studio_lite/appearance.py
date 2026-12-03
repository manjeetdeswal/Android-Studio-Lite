"""UI scale and Dark / Light theme, both switchable live from Settings.

Scale: plain Tk widgets use named fonts from uf() (resized in place) and pixel sizes registered with
scaled(); CustomTkinter widgets get CustomTkinter's own widget scaling. Window sizes are scaled by hand
(dialog() multiplies by the scale) so CustomTkinter never has to resize a window.

Theme: every module reads its colours from config's palette. A live switch rewrites those module-level
names and then re-colours the widgets that exist, mapping each old palette colour to the new one.
"""

import sys
import tkinter as tk
from tkinter import font as tkfont

import customtkinter as ctk

from . import config

# Tk widget options that hold colours
TK_COLOR_OPTIONS = ("background", "foreground", "activebackground", "activeforeground", "selectbackground",
                    "selectforeground", "highlightbackground", "highlightcolor", "insertbackground",
                    "disabledforeground", "inactiveselectbackground", "troughcolor", "selectcolor")
TAG_COLOR_OPTIONS = ("foreground", "background", "selectbackground", "selectforeground")
CANVAS_ITEM_OPTIONS = ("fill", "outline", "activefill")
# CustomTkinter attributes that hold colours
CTK_COLOR_ATTRS = ("fg_color", "bg_color", "text_color", "hover_color", "border_color", "button_color",
                   "button_hover_color", "progress_color", "selected_color", "selected_hover_color",
                   "unselected_color", "unselected_hover_color", "scrollbar_button_color",
                   "scrollbar_button_hover_color", "text_color_disabled", "placeholder_text_color",
                   "checkmark_color")
CTK_CLASSES = (ctk.CTkBaseClass, ctk.CTk, ctk.CTkToplevel, ctk.CTkScrollableFrame)
PT_TO_PX = 96 / 72.0     # CustomTkinter font sizes are pixels; ours are points like the Tk widgets'


def palette_names():
    return list(config._PALETTES["Dark"])


def color_map(old_theme, new_theme):
    """{old colour (lower case): new colour} for everything that differs between two themes."""
    old, new = config._PALETTES[old_theme], config._PALETTES[new_theme]
    mapping = {}
    for key in old:
        if key != "TREE_SELECTED_FG":          # #FFFFFF in Dark: white text on blue buttons must stay white
            mapping.setdefault(old[key].lower(), new[key])
    for table in (config.CONSOLE_THEMES, config.GIT_THEMES):
        for key, value in table[old_theme].items():
            mapping.setdefault(value.lower(), table[new_theme][key])
    return {k: v for k, v in mapping.items() if k != v.lower()}


def studio_modules():
    return [m for name, m in list(sys.modules.items()) if m is not None and (name == "studio_lite" or
                                                                             name.startswith("studio_lite."))]


def set_module_values(values):
    """Rebind names like BG_COLOR / UI_SCALE in every studio_lite module (they were imported by value)."""
    for module in studio_modules():
        for name, value in values.items():
            if name in vars(module):
                setattr(module, name, value)


def remap_defaults(mapping):
    """Default arguments such as fg=TEXT_SECONDARY were fixed when the function was defined."""
    def fix(fn):
        fn = getattr(fn, "__func__", fn)
        if getattr(fn, "__defaults__", None):
            fn.__defaults__ = tuple(mapping.get(d.lower(), d) if isinstance(d, str) else d
                                    for d in fn.__defaults__)
        if getattr(fn, "__kwdefaults__", None):
            fn.__kwdefaults__ = {k: mapping.get(d.lower(), d) if isinstance(d, str) else d
                                 for k, d in fn.__kwdefaults__.items()}
    for module in studio_modules():
        for obj in list(vars(module).values()):
            if getattr(obj, "__module__", None) != module.__name__:
                continue
            if isinstance(obj, type):
                for member in vars(obj).values():
                    if callable(member) or isinstance(member, (staticmethod, classmethod)):
                        fix(member)
            elif callable(obj):
                fix(obj)


def all_widgets(root):
    stack = [root]
    while stack:
        w = stack.pop()
        yield w
        try:
            stack.extend(w.winfo_children())
        except tk.TclError:
            pass


def color_plan(w, mapping):
    """The colour changes one widget needs: [(kind, key, option, new colour)], worked out from its
    current colours *before* anything is changed (CustomTkinter re-colours its inner parts itself, so
    re-reading them half way through would map a colour twice)."""
    def new(value):
        return mapping.get(value.lower()) if isinstance(value, str) else None
    plan = []
    if isinstance(w, CTK_CLASSES):
        for attr in CTK_COLOR_ATTRS:
            try:
                value = new(w.cget(attr))
            except (ValueError, KeyError, AttributeError, tk.TclError, TypeError):
                continue
            if value:
                plan.append(("ctk", None, attr, value))
        return plan       # its Tk children (inner canvas/label, or our own widgets) are planned separately
    try:
        keys = set(w.keys())
    except (tk.TclError, AttributeError, TypeError):
        keys = set()
    for opt in TK_COLOR_OPTIONS:
        if opt in keys:
            value = new(str(w.cget(opt)))
            if value:
                plan.append(("opt", None, opt, value))
    cls = w.winfo_class()
    if cls == "Text":
        for tag in w.tag_names():
            for opt in TAG_COLOR_OPTIONS:
                value = new(str(w.tag_cget(tag, opt) or ""))
                if value:
                    plan.append(("tag", tag, opt, value))
    elif cls == "Treeview":
        for tag in w.tk.splitlist(w.tk.call(w._w, "tag", "names")):
            for opt in ("foreground", "background"):
                value = new(str(w.tag_configure(tag, opt) or ""))
                if value:
                    plan.append(("tag", tag, opt, value))
    elif cls == "Canvas":
        for item in w.find_all():
            for opt in CANVAS_ITEM_OPTIONS:
                try:
                    value = new(str(w.itemcget(item, opt)))
                except tk.TclError:
                    continue
                if value:
                    plan.append(("item", item, opt, value))
    return plan


def apply_plan(w, plan):
    for kind, key, opt, value in plan:
        try:
            if kind in ("ctk", "opt"):
                w.configure(**{opt: value})
            elif kind == "tag":
                w.tag_configure(key, **{opt: value})
            else:
                w.itemconfigure(key, **{opt: value})
        except (ValueError, KeyError, tk.TclError, TypeError):
            pass


def palette_conflicts():
    """Colours that a live theme switch could not map unambiguously (the tests keep this empty)."""
    constants = {config.ON_ACCENT, config.PRIMARY_COLOR, config.PRIMARY_HOVER}
    problems = []
    for a, b in (("Dark", "Light"), ("Light", "Dark")):
        targets = {}
        for k, v in config._PALETTES[a].items():
            if k != "TREE_SELECTED_FG":
                targets.setdefault(v.lower(), set()).add(config._PALETTES[b][k].lower())
        for table in (config.CONSOLE_THEMES, config.GIT_THEMES):
            for k, v in table[a].items():
                targets.setdefault(v.lower(), set()).add(table[b][k].lower())
        for c in constants:
            targets.setdefault(c.lower(), set()).add(c.lower())
        problems += ["%s->%s %s: %s" % (a, b, src, sorted(t)) for src, t in targets.items() if len(t) > 1]
    return problems


class AppearanceMixin:
    # ----- sizes -----
    def _init_appearance(self):
        self.ui_scale = config.UI_SCALE
        self._ui_fonts = {}           # (size, style) -> named Tk font, resized in place
        self._scaled = []             # (widget, {option: unscaled pixels})
        self._icon_specs = {}         # icon name -> (colour, shape)

    def uf(self, size, weight="normal"):
        """Font for plain Tk widgets: a shared named font that follows the UI scale."""
        key = (size, weight)
        font = self._ui_fonts.get(key)
        if font is None:
            words = weight.split()
            font = self._ui_fonts[key] = tkfont.Font(
                self, family=self.ui_family, size=max(7, round(size * self.ui_scale)),
                weight="bold" if "bold" in words else "normal", slant="italic" if "italic" in words else "roman",
                underline="underline" in words)
        return font

    def cf(self, size, weight="normal"):
        """Font for CustomTkinter widgets (it scales them itself). Sizes are points, like uf()."""
        return (self.ui_family, round(size * PT_TO_PX), weight)

    def px(self, n):
        """A pixel size for plain Tk widgets at the current UI scale."""
        return int(round(n * self.ui_scale))

    def scaled(self, widget, **options):
        """Configure pixel options (height=40...) at the current scale and keep them scaled later."""
        widget.configure(**{k: self.px(v) for k, v in options.items()})
        self._scaled.append((widget, options))
        return widget

    def editor_font_sizes(self, size):
        """(editor, console) font sizes for the chosen editor size, multiplied by the UI scale."""
        return max(7, round(size * self.ui_scale)), max(8, round(max(9, size - 3) * self.ui_scale))

    def window_scaling(self):
        """CustomTkinter's window scaling (the screen's DPI factor; the UI scale is applied by hand)."""
        try:
            return ctk.ScalingTracker.get_window_scaling(self)
        except (AttributeError, KeyError):
            return 1.0

    # ----- live changes -----
    def apply_ui_scale(self, scale):
        scale = float(scale)
        if abs(scale - self.ui_scale) < 1e-6:
            return
        self.ui_scale = scale
        config.UI_SCALE = scale
        set_module_values({"UI_SCALE": scale})
        ctk.set_widget_scaling(scale)
        for (size, weight), font in self._ui_fonts.items():
            font.configure(size=max(7, round(size * scale)))
        size, console = self.editor_font_sizes(self.settings["font_size"])
        for key in ("normal", "bold", "italic"):
            self.fonts[key].configure(size=size)
        self.fonts["console"].configure(size=console)
        self.fonts["stripe"].configure(size=max(7, round(10 * scale)))
        alive = []
        for widget, options in self._scaled:
            try:
                widget.configure(**{k: self.px(v) for k, v in options.items()})
                alive.append((widget, options))
            except tk.TclError:
                pass                      # widget gone
        self._scaled = alive
        self._redraw_icons()
        self._setup_styles()
        self.tabbar.rescale()
        for stripe in (self.left_stripe, self.right_stripe):
            stripe.rescale()
        for tab in self.tabs.values():
            tab.apply_settings()
        self.after_idle(self._fit_top_bar)

    def apply_ui_theme(self, theme):
        old = config.UI_THEME
        if theme == old or theme not in config._PALETTES:
            return
        mapping = color_map(old, theme)
        values = dict(config._PALETTES[theme], UI_THEME=theme)
        for name, value in values.items():
            setattr(config, name, value)
        set_module_values(values)
        config.CONSOLE_COLORS.clear()
        config.CONSOLE_COLORS.update(config.CONSOLE_THEMES[theme])
        config.GIT_COLORS.clear()
        config.GIT_COLORS.update(config.GIT_THEMES[theme])
        remap_defaults(mapping)
        ctk.set_appearance_mode(theme.lower())
        plans = []
        for w in list(all_widgets(self)):
            try:
                plans.append((w, color_plan(w, mapping)))
            except tk.TclError:
                pass
        for w, plan in plans:
            apply_plan(w, plan)
        self._setup_styles()
        self._redraw_icons()
        for tab in self.tabs.values():
            tab.apply_settings()
        for tab in self.tabs.values():
            tab.redraw_gutter_soon()

    # ----- icons -----
    def _make_icon(self, color, shape, name=None):
        img = tk.PhotoImage(master=self, width=1, height=1)
        if name:
            self._icon_specs[name] = (img, color, shape)
        self._draw_icon(img, color, shape)
        return img

    def _draw_icon(self, img, color, shape):
        size = self.px(16)

        def box(x1, y1, x2, y2):          # coordinates on a 16x16 grid, scaled to the UI scale
            return tuple(int(round(v * size / 16.0)) for v in (x1, y1, x2, y2))
        img.blank()
        img.configure(width=size, height=size)
        if shape == "folder":
            img.put(color, to=box(1, 3, 7, 5))
            img.put(color, to=box(1, 5, 15, 14))
        elif shape == "module":
            img.put(color, to=box(2, 2, 14, 14))
            img.put(config.SURFACE_COLOR, to=box(5, 5, 11, 11))
        else:   # file with a folded corner
            img.put(color, to=box(3, 1, 10, 15))
            img.put(color, to=box(10, 4, 13, 15))

    def _redraw_icons(self):
        for img, color, shape in self._icon_specs.values():
            self._draw_icon(img, color, shape)
