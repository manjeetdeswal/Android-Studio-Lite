"""Window layout: top bar, menus, status bar, tool windows and dialogs."""

import gc
import os
import tkinter as tk
from tkinter import messagebox, ttk

import customtkinter as ctk

from . import __version__
from .config import (APP_NAME, BG_COLOR, BORDER, BUTTON_HOVER, CONSOLE_COLORS, DANGER, FILE_ICON_COLORS,
                     FOLDER_COLORS, GRADLE_TASKS, LINK, LOGCAT_LEVELS, NO_DEVICE, ON_ACCENT, PRIMARY_COLOR,
                     PRIMARY_HOVER, RUN_GREEN, SCROLL_THUMB, SCROLL_THUMB_HOVER, SURFACE_COLOR,
                     SURFACE_ELEVATED, TEXT_MUTED, TEXT_PRIMARY, TEXT_SECONDARY, THEMES, TREE_SELECTED,
                     TREE_SELECTED_FG, UI_SCALE_CHOICES, save_settings)
from .widgets import (Console, TabBar, ToolStripe, Tooltip)


MENU_NAMES = ("File", "Edit", "View", "Navigate", "Build", "Run", "Git", "Help")


class LayoutMixin:
    def _icon_btn(self, parent, text, command, tip=None, fg=TEXT_SECONDARY, font_size=11):
        bg = parent.cget("bg")
        lbl = tk.Label(parent, text=text, bg=bg, fg=fg, font=self.uf(font_size), padx=6, pady=1, cursor="hand2")
        lbl.bind("<Enter>", lambda e: lbl.configure(bg=SURFACE_ELEVATED))
        lbl.bind("<Leave>", lambda e: lbl.configure(bg=bg))
        lbl.bind("<Button-1>", lambda e: command())
        if tip:
            Tooltip(lbl, tip)
        return lbl

    def _make_icons(self):
        for name, color in FOLDER_COLORS.items():
            self.icons["folder:" + name] = self._make_icon(color, "module" if name == "module" else "folder",
                                                           "folder:" + name)
        for ext, color in FILE_ICON_COLORS.items():
            if "file:" + color not in self.icons:
                self.icons["file:" + color] = self._make_icon(color, "file", "file:" + color)
        self.icons["file:default"] = self._make_icon(TEXT_SECONDARY, "file", "file:default")

    def file_icon(self, name):
        color = FILE_ICON_COLORS.get(os.path.splitext(name)[1].lower())
        return self.icons["file:" + color] if color else self.icons["file:default"]

    # ======================================================================
    # layout
    # ======================================================================
    def _setup_styles(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        row_h = self.uf(11).metrics("linespace") + self.px(8)
        style.configure("Treeview", background=SURFACE_COLOR, foreground=TEXT_PRIMARY, fieldbackground=SURFACE_COLOR,
                        borderwidth=0, rowheight=max(row_h, self.px(22)), font=self.uf(11))
        style.map("Treeview", background=[("selected", TREE_SELECTED)], foreground=[("selected", TREE_SELECTED_FG)])
        style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        style.configure("Treeview.Heading", background=SURFACE_COLOR, foreground=TEXT_SECONDARY, relief="flat",
                        borderwidth=0, font=self.uf(9, "bold"))
        style.map("Treeview.Heading", background=[("active", SURFACE_ELEVATED)])

    def _build_layout(self):
        self._build_status_bar()
        self._build_top_bar()
        tk.Frame(self, bg=BORDER, height=1).pack(side="top", fill="x")

        main = tk.Frame(self, bg=BORDER)
        main.pack(side="top", fill="both", expand=True)
        self.left_stripe = ToolStripe(main, self, "left")
        self.left_stripe.pack(side="left", fill="y", padx=(0, 1))
        self.right_stripe = ToolStripe(main, self, "right")
        self.right_stripe.pack(side="right", fill="y", padx=(1, 0))

        self.h_paned = tk.PanedWindow(main, orient="horizontal", bg=BORDER, bd=0, sashwidth=3, opaqueresize=True)
        self.h_paned.pack(side="left", fill="both", expand=True)
        self.left_area = tk.Frame(self.h_paned, bg=SURFACE_COLOR)
        self.right_area = tk.Frame(self.h_paned, bg=SURFACE_COLOR)
        self.v_paned = tk.PanedWindow(self.h_paned, orient="vertical", bg=BORDER, bd=0, sashwidth=3, opaqueresize=True)
        self.h_paned.add(self.v_paned, minsize=420, stretch="always")
        self.editor_area = tk.Frame(self.v_paned, bg=BG_COLOR)
        self.v_paned.add(self.editor_area, minsize=200, stretch="always")
        self.bottom_area = tk.Frame(self.v_paned, bg=SURFACE_COLOR)
        for area in (self.left_area, self.right_area, self.bottom_area):
            area.grid_rowconfigure(0, weight=1)
            area.grid_columnconfigure(0, weight=1)

        self._build_editor_area()
        self._build_project_window()
        self._build_build_window()
        self._build_logcat_window()
        self._build_gradle_window()
        self._build_device_window()
        self._build_find_window()
        self._build_terminal_window()
        self._build_explorer_window()

        self.left_stripe.add("project", "Project", "top", "Project (Alt+1)")
        self.left_stripe.add("build", "Build", "bottom", "Build output")
        self.left_stripe.add("logcat", "Logcat", "bottom", "Logcat (Alt+6)")
        self.left_stripe.add("find", "Find", "bottom", "Find in Files results (Ctrl+Shift+F)")
        self.left_stripe.add("terminal", "Terminal", "bottom", "Terminal (Alt+F12)")
        self.right_stripe.add("gradle", "Gradle", "top", "Gradle tasks")
        self.right_stripe.add("devices", "Device Manager", "top", "Device Manager")
        self.right_stripe.add("explorer", "Device Explorer", "top", "Files on the phone / emulator")

    # ----- top bar: menus + project chip + run toolbar -----
    def _build_top_bar(self):
        bar = self.scaled(tk.Frame(self, bg=SURFACE_COLOR), height=42)
        bar.pack(side="top", fill="x")
        bar.pack_propagate(False)
        self.top_bar = bar
        self.menu_buttons = []
        for name in MENU_NAMES:
            btn = ctk.CTkButton(bar, text=name, width=20,      # grows to fit the text at any UI scale
                                height=28, corner_radius=4, fg_color="transparent", hover_color=SURFACE_ELEVATED,
                                text_color=TEXT_PRIMARY, font=self.cf(11))
            btn.configure(command=lambda m=self.menus[name], b=btn: self._popup_menu(m, b))
            btn.pack(side="left", padx=(6 if name == "File" else 0, 0), pady=6)
            self.menu_buttons.append(btn)
        # On a narrow window (or a big UI scale) the menus fold into one button, like Android Studio's main menu
        self.main_menu = self._new_menu()
        for name in MENU_NAMES:
            self.main_menu.add_cascade(label=name, menu=self.menus[name])
        self.btn_main_menu = ctk.CTkButton(bar, text="☰", width=34, height=28, corner_radius=4,
                                           fg_color="transparent", hover_color=SURFACE_ELEVATED,
                                           text_color=TEXT_PRIMARY, font=self.cf(14))
        self.btn_main_menu.configure(command=lambda: self._popup_menu(self.main_menu, self.btn_main_menu))
        Tooltip(self.btn_main_menu, "Main menu")
        self.menus_folded = False
        self.menu_separator = tk.Frame(bar, bg=SURFACE_ELEVATED, width=1)
        self.menu_separator.pack(side="left", fill="y", padx=10, pady=10)
        bar.bind("<Configure>", lambda e: self.after_idle(self._fit_top_bar))
        self.project_chip = ctk.CTkButton(bar, text="No project  ▾", width=20, height=28, corner_radius=4,
                                          fg_color="transparent", hover_color=SURFACE_ELEVATED, text_color=TEXT_PRIMARY,
                                          font=self.cf(11, "bold"),
                                          command=lambda: self._popup_menu(self.project_menu, self.project_chip))
        self.project_chip.pack(side="left", pady=6)

        # Save | Tools v | Config  - the everyday actions, one click away
        tk.Frame(bar, bg=SURFACE_ELEVATED, width=1).pack(side="left", fill="y", padx=10, pady=10)
        self.btn_save = ctk.CTkButton(bar, text="Save", width=64, height=28, corner_radius=4,
                                      fg_color=PRIMARY_COLOR, hover_color=PRIMARY_HOVER, text_color=ON_ACCENT,
                                      font=self.cf(11, "bold"), command=self.save_all)
        self.btn_save.pack(side="left", pady=6)
        Tooltip(self.btn_save, "Save all files (Ctrl+S)")
        self.btn_tools = ctk.CTkButton(bar, text="Tools  ▾", width=78, height=28, corner_radius=4,
                                       fg_color=SURFACE_ELEVATED, hover_color=BUTTON_HOVER, text_color=TEXT_PRIMARY,
                                       font=self.cf(11))
        self.btn_tools.configure(command=lambda: self._popup_menu(self.tools_menu, self.btn_tools))
        self.btn_tools.pack(side="left", padx=(6, 0), pady=6)
        Tooltip(self.btn_tools, "Keystore, app icons, dependency updates, Gradle memory tools")
        self.btn_config = ctk.CTkButton(bar, text="Config", width=70, height=28, corner_radius=4,
                                        fg_color=SURFACE_ELEVATED, hover_color=BUTTON_HOVER, text_color=TEXT_PRIMARY,
                                        font=self.cf(11), command=self.open_project_structure)
        self.btn_config.pack(side="left", padx=(6, 0), pady=6)
        Tooltip(self.btn_config, "Gradle config: version code/name and SDK levels (Ctrl+Alt+Shift+S)")

        # right side (packed right-to-left)
        def tbtn(text, cmd, tip, color=TEXT_PRIMARY, width=34, bold=False):
            b = ctk.CTkButton(bar, text=text, width=width, height=28, corner_radius=4, fg_color="transparent",
                              hover_color=SURFACE_ELEVATED, text_color=color, font=self.cf(13 if width <= 34 else 11,
                                                                                         "bold" if bold else "normal"),
                              command=cmd)
            b.pack(side="right", padx=1, pady=6)
            Tooltip(b, tip)
            return b
        tbtn("⚙", self.open_settings, "Settings (Ctrl+Alt+S)", TEXT_SECONDARY).pack_configure(padx=(1, 8))
        tk.Frame(bar, bg=SURFACE_ELEVATED, width=1).pack(side="right", fill="y", padx=6, pady=10)
        self.btn_stop = tbtn("■", self.stop_action, "Stop build / app (Ctrl+F2)", DANGER)
        self.btn_run = tbtn("▶", self.run_app, "Run 'app' (Shift+F10)", RUN_GREEN)
        self.device_dropdown = ctk.CTkOptionMenu(bar, variable=self.selected_device, values=[NO_DEVICE], width=190,
                                                 height=28, dynamic_resizing=False, corner_radius=4,
                                                 fg_color=SURFACE_COLOR, button_color=SURFACE_COLOR,
                                                 button_hover_color=SURFACE_ELEVATED, text_color=TEXT_PRIMARY,
                                                 font=self.cf(11), command=self._on_device_selected)
        self.device_dropdown.pack(side="right", padx=2, pady=6)
        self.variant_menu = ctk.CTkOptionMenu(bar, variable=self.variant_var, values=self.variants, width=110,
                                              height=28, dynamic_resizing=False, corner_radius=4,
                                              fg_color=SURFACE_COLOR, button_color=SURFACE_COLOR,
                                              button_hover_color=SURFACE_ELEVATED, text_color=TEXT_PRIMARY,
                                              font=self.cf(11), command=self._on_variant_selected)
        self.variant_menu.pack(side="right", padx=2, pady=6)
        Tooltip(self.variant_menu, "Build variant (used by Make and Run)")
        self.module_chip = tbtn("app", self.open_project_structure, "App module - click for Gradle Config",
                                width=60)
        self.btn_make = tbtn("Make", self.make_project, "Make Project (Ctrl+F9)", TEXT_PRIMARY, width=56)
        self.after(500, self._fit_top_bar_loop)

    def _fit_top_bar_loop(self):
        # chips change their text (project name, variants, devices), so re-check now and then; it is cheap
        if self.top_bar.winfo_exists():
            self._fit_top_bar()
            self.after(1500, self._fit_top_bar_loop)

    def _top_bar_needed_width(self):
        """Width the top bar needs with the File..Help buttons shown."""
        total = sum(b.winfo_reqwidth() for b in self.menu_buttons) + self.px(6)
        for w in self.top_bar.pack_slaves():
            if w in self.menu_buttons or w is self.btn_main_menu:
                continue
            padx = w.pack_info().get("padx", 0)
            pads = [int(float(p)) for p in (padx if isinstance(padx, (tuple, list)) else str(padx).split())] or [0]
            total += w.winfo_reqwidth() + (pads[0] + pads[-1] if len(pads) == 2 else 2 * pads[0])
        return total

    def _fit_top_bar(self):
        """Fold the File..Help buttons into the ☰ button when the top bar is too narrow for everything."""
        if not self.top_bar.winfo_exists():
            return
        fold = self._top_bar_needed_width() > self.top_bar.winfo_width() > 1
        if fold == self.menus_folded:
            return
        self.menus_folded = fold
        if fold:
            for b in self.menu_buttons:
                b.pack_forget()
            self.btn_main_menu.pack(side="left", padx=(6, 0), pady=6, before=self.menu_separator)
        else:
            self.btn_main_menu.pack_forget()
            for i, b in enumerate(self.menu_buttons):
                b.pack(side="left", padx=(6 if i == 0 else 0, 0), pady=6, before=self.menu_separator)

    # ----- menus -----
    def _new_menu(self, parent=None):
        return tk.Menu(parent or self, tearoff=0, bg=SURFACE_COLOR, fg=TEXT_PRIMARY, activebackground=PRIMARY_COLOR,
                       activeforeground=ON_ACCENT, disabledforeground=TEXT_SECONDARY, bd=1, relief="flat",
                       font=self.uf(10))

    def _popup_menu_above(self, menu, widget):
        try:
            menu.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() - 24 * (menu.index("end") + 1))
        finally:
            menu.grab_release()

    def _popup_menu(self, menu, widget):
        try:
            menu.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height())
        finally:
            menu.grab_release()

    def _build_menus(self):
        m = self.menus = {name: self._new_menu() for name in MENU_NAMES}
        self.git_menu(m["Git"])

        m["File"].add_command(label="New Project...", command=self.new_project_dialog)
        m["File"].add_command(label="Open...", accelerator="Ctrl+O", command=self.open_project)
        self.recent_menu = self._new_menu(m["File"])
        self.recent_menu.configure(postcommand=lambda: self._fill_recent_menu(self.recent_menu))
        m["File"].add_cascade(label="Recent Projects", menu=self.recent_menu)
        m["File"].add_command(label="Close Project", command=self.close_project)
        m["File"].add_separator()
        m["File"].add_command(label="Save All", accelerator="Ctrl+S", command=self.save_all)
        m["File"].add_command(label="Close Tab", accelerator="Ctrl+F4", command=self.close_current_tab)
        m["File"].add_separator()
        m["File"].add_command(label="Gradle Config...", accelerator="Ctrl+Alt+Shift+S",
                              command=self.open_project_structure)
        m["File"].add_command(label="Settings...", accelerator="Ctrl+Alt+S", command=self.open_settings)
        m["File"].add_command(label="SDK, JDK & Tool Paths...", command=self.tool_paths_dialog)
        m["File"].add_separator()
        m["File"].add_command(label="Exit", command=self.on_close)

        def tab_cmd(name):
            return lambda: getattr(self.current_tab(), name, lambda: None)()

        def widget_event(ev):
            return lambda: self.focus_get() and self.focus_get().event_generate(ev)
        m["Edit"].add_command(label="Undo", accelerator="Ctrl+Z", command=tab_cmd("undo"))
        m["Edit"].add_command(label="Redo", accelerator="Ctrl+Shift+Z", command=tab_cmd("redo"))
        m["Edit"].add_separator()
        m["Edit"].add_command(label="Cut", accelerator="Ctrl+X", command=widget_event("<<Cut>>"))
        m["Edit"].add_command(label="Copy", accelerator="Ctrl+C", command=widget_event("<<Copy>>"))
        m["Edit"].add_command(label="Paste", accelerator="Ctrl+V", command=widget_event("<<Paste>>"))
        m["Edit"].add_command(label="Select All", accelerator="Ctrl+A", command=tab_cmd("_select_all"))
        m["Edit"].add_separator()
        m["Edit"].add_command(label="Find...", accelerator="Ctrl+F", command=self._find_in_current)
        m["Edit"].add_command(label="Find in Files...", accelerator="Ctrl+Shift+F", command=self.find_in_files)
        m["Edit"].add_command(label="Replace in Files...", accelerator="Ctrl+Shift+R", command=self.replace_in_files)
        m["Edit"].add_command(label="Rename...", accelerator="Shift+F6", command=self.rename_symbol)
        m["Edit"].add_command(label="Go to File...", accelerator="Ctrl+Shift+N", command=self.goto_file)
        m["Edit"].add_command(label="Go to Line...", accelerator="Ctrl+G", command=lambda: self.current_tab()
                              and self.current_tab().goto_line_dialog())

        tw = self._new_menu(m["View"])
        for key, label, acc in (("project", "Project", "Alt+1"), ("logcat", "Logcat", "Alt+6"), ("build", "Build", ""),
                                ("gradle", "Gradle", ""), ("devices", "Device Manager", ""),
                                ("explorer", "Device Explorer", ""), ("terminal", "Terminal", "Alt+F12")):
            tw.add_command(label=label, accelerator=acc, command=lambda k=key: self.show_tool(k))
        m["View"].add_cascade(label="Tool Windows", menu=tw)
        pv = self._new_menu(m["View"])
        for v in ("Android", "Project"):
            pv.add_radiobutton(label=v, variable=self.view_var, value=v, command=lambda: self.set_project_view())
        m["View"].add_cascade(label="Project View", menu=pv)

        nav = m["Navigate"]
        nav.add_command(label="Back", accelerator="Ctrl+Alt+Left", command=self.navigate_back)
        nav.add_command(label="Forward", accelerator="Ctrl+Alt+Right", command=self.navigate_forward)
        nav.add_separator()
        nav.add_command(label="Declaration", accelerator="Ctrl+B / Ctrl+Click", command=self.goto_definition)
        nav.add_command(label="Find Usages", accelerator="Alt+F7", command=lambda: self.find_usages())
        nav.add_command(label="File Structure", accelerator="Ctrl+F12", command=self.file_structure)
        nav.add_separator()
        nav.add_command(label="File...", accelerator="Ctrl+Shift+N", command=self.goto_file)
        nav.add_command(label="Line...", accelerator="Ctrl+G", command=lambda: self.current_tab()
                        and self.current_tab().goto_line_dialog())
        nav.add_command(label="Select Opened File in Tree", accelerator="Alt+F1", command=self.reveal_in_tree)

        m["Build"].add_command(label="Make Project", accelerator="Ctrl+F9", command=self.make_project)
        m["Build"].add_command(label="Clean Project", command=lambda: self.run_gradle(["clean"]))
        m["Build"].add_command(label="Rebuild Project",
                               command=lambda: self.run_gradle(["clean", self.mtask("assembleDebug")]))
        apk = self._new_menu(m["Build"])
        apk.add_command(label="Build APK(s) (debug)", command=lambda: self.run_gradle([self.mtask("assembleDebug")]))
        apk.add_command(label="Build APK(s) (release)", command=lambda: self.run_gradle([self.mtask("assembleRelease")]))
        apk.add_command(label="Build Bundle(s) (release)", command=lambda: self.run_gradle([self.mtask("bundleRelease")]))
        m["Build"].add_cascade(label="Build App Bundle(s) / APK(s)", menu=apk)
        m["Build"].add_separator()
        m["Build"].add_command(label="Open Build Outputs Folder", command=self.open_outputs_folder)
        m["Build"].add_separator()
        m["Build"].add_command(label="Stop Build", accelerator="Ctrl+F2", command=self.stop_build)

        m["Run"].add_command(label="Run 'app'", accelerator="Shift+F10", command=self.run_app)
        m["Run"].add_command(label="Stop", accelerator="Ctrl+F2", command=self.stop_action)
        m["Run"].add_separator()
        m["Run"].add_command(label="Start Emulator...", command=lambda: (self.show_tool("devices"),
                                                                       self.start_emulator_dialog()))
        m["Run"].add_command(label="Mirror Device Screen (scrcpy)", command=self.mirror_screen)
        m["Run"].add_command(label="Take Screenshot", command=self.take_screenshot)
        m["Run"].add_command(label="Record Screen / Stop Recording", command=self.toggle_recording)
        m["Run"].add_command(label="Pair Devices Using Wi-Fi...", command=self.connect_wifi_adb)
        m["Run"].add_command(label="Refresh Devices", command=self.refresh_devices)

        # "Tools" dropdown next to Save (the only place these tools live, to keep the UI uncluttered)
        tools = self.tools_menu = self._new_menu()
        tools.add_command(label="Generate Keystore (.jks)...", command=self.generate_keystore)
        tools.add_command(label="Set Up Release Signing...", command=self.signing_dialog)
        tools.add_command(label="Build Signed App Bundle (AAB)", command=lambda: self.build_signed("bundle"))
        tools.add_command(label="Build Signed APK", command=lambda: self.build_signed("apk"))
        tools.add_command(label="Analyze APK / AAB Size...", command=self.analyze_apk)
        tools.add_separator()
        tools.add_command(label="Generate App Icons...", command=self.generate_icons)
        tools.add_command(label="Check Dependency Updates...", command=self.check_dependency_updates)
        tools.add_command(label="SDK Manager / Gradle JDK...", command=self.sdk_manager_dialog)
        tools.add_command(label="SDK, JDK & Tool Paths...", command=self.tool_paths_dialog)
        tools.add_separator()
        tools.add_command(label="Low-RAM Gradle Settings...", command=self.apply_low_ram_gradle)
        tools.add_command(label="Stop Gradle Daemons (free RAM)", command=self.stop_gradle_daemons)
        tools.add_checkbutton(label="Offline Gradle Builds", variable=self.offline_var, onvalue=True,
                              offvalue=False, command=self._on_offline_toggle)
        tools.add_separator()
        tools.add_command(label="Mirror Device Screen (scrcpy)", command=self.mirror_screen)
        tools.add_command(label="Pair Device Using Wi-Fi...", command=self.connect_wifi_adb)

        m["Help"].add_command(label="Keyboard Shortcuts", command=self.show_shortcuts)
        m["Help"].add_command(label="Check for Updates...", command=self.check_for_updates)
        m["Help"].add_command(label="About %s" % APP_NAME, command=lambda: messagebox.showinfo(
            "About", "%s %s\nA lightweight Android IDE for 8 GB laptops." % (APP_NAME, __version__), parent=self))

        self.project_menu = self._new_menu()
        self.project_menu.configure(postcommand=self._fill_project_menu)

    def _fill_recent_menu(self, menu):
        menu.delete(0, "end")
        recents = [p for p in self.settings["recent_projects"] if os.path.isdir(p)]
        if not recents:
            menu.add_command(label="(none)", state="disabled")
        for p in recents:
            menu.add_command(label="%s   %s" % (os.path.basename(p), p), command=lambda p=p: self.load_project(p))

    def _fill_project_menu(self):
        menu = self.project_menu
        menu.delete(0, "end")
        menu.add_command(label="Open...", command=self.open_project)
        menu.add_command(label="Close Project", command=self.close_project)
        menu.add_separator()
        self._fill_recent_tail(menu)

    def _fill_recent_tail(self, menu):
        for p in [p for p in self.settings["recent_projects"] if os.path.isdir(p)]:
            menu.add_command(label="%s   %s" % (os.path.basename(p), p), command=lambda p=p: self.load_project(p))

    # ----- status bar -----
    def _build_status_bar(self):
        bar = self.scaled(tk.Frame(self, bg=SURFACE_COLOR), height=28)
        bar.pack(side="bottom", fill="x")
        bar.pack_propagate(False)
        tk.Frame(self, bg=BORDER, height=1).pack(side="bottom", fill="x")
        f = self.uf(10)
        self.status_left = tk.Label(bar, text="", bg=SURFACE_COLOR, fg=TEXT_SECONDARY, font=f, anchor="w")
        self.status_left.pack(side="left", padx=(10, 0))
        self.status_actions = tk.Frame(bar, bg=SURFACE_COLOR)     # clickable links after a notification
        self.status_actions.pack(side="left", padx=(8, 0))
        tk.Frame(bar, bg=SURFACE_COLOR).pack(side="left", fill="x", expand=True)
        self.status_indent = tk.Label(bar, text="", bg=SURFACE_COLOR, fg=TEXT_SECONDARY, font=f, padx=8)
        self.status_indent.pack(side="right", padx=(0, 6))
        self.status_enc = tk.Label(bar, text="", bg=SURFACE_COLOR, fg=TEXT_SECONDARY, font=f, padx=8)
        self.status_enc.pack(side="right")
        self.status_eol = tk.Label(bar, text="", bg=SURFACE_COLOR, fg=TEXT_SECONDARY, font=f, padx=8)
        self.status_eol.pack(side="right")
        self.status_pos = tk.Label(bar, text="", bg=SURFACE_COLOR, fg=TEXT_SECONDARY, font=f, padx=8)
        self.status_pos.pack(side="right")
        self._build_ram_meter(bar)
        self.ram_label.pack(side="right", padx=(0, 6))
        self.branch_label = tk.Label(bar, text="", bg=SURFACE_COLOR, fg=TEXT_SECONDARY, font=f, padx=8,
                                     cursor="hand2")
        self.branch_label.pack(side="right")
        self.branch_label.bind("<Button-1>", self.branch_popup)
        Tooltip(self.branch_label, "Git branch - click to switch branch, Commit / Pull / Push")
        self.progress_frame = tk.Frame(bar, bg=SURFACE_COLOR)
        self.progress_label = tk.Label(self.progress_frame, text="Gradle Build Running", bg=SURFACE_COLOR,
                                       fg=TEXT_SECONDARY, font=f)
        self.progress_label.pack(side="left", padx=(0, 6))
        self.progress = ctk.CTkProgressBar(self.progress_frame, width=110, height=6, mode="indeterminate",
                                           progress_color=PRIMARY_COLOR, fg_color=SURFACE_ELEVATED)
        self.progress.pack(side="left", pady=9)

    def _restore_breadcrumb(self, from_timer=False):
        if self._notify_job is not None and not from_timer:
            self.after_cancel(self._notify_job)      # a pending timer must not wipe a later message
        self._notify_job = None
        self._set_status_actions(None)
        tab = self.current_tab()
        if tab is None:
            text = self.project_path and os.path.basename(self.project_path) or ""
        else:
            path, rel = tab.path, None
            if self.project_path:
                try:
                    rel = os.path.relpath(path, self.project_path)
                except ValueError:       # different drive on Windows
                    rel = None
            if rel and not rel.startswith(".."):
                parts = [os.path.basename(self.project_path)] + rel.split(os.sep)
            else:
                parts = [path]
            text = "  ›  ".join(parts)
        self.status_left.configure(text=text, fg=TEXT_SECONDARY)

    def _set_status_actions(self, actions):
        for w in self.status_actions.winfo_children():
            w.destroy()
        for label, callback in actions or ():
            def run(e, cb=callback):
                self._restore_breadcrumb()
                cb()
            link = tk.Label(self.status_actions, text=label, bg=SURFACE_COLOR, fg=LINK, font=self.uf(10, "underline"),
                            cursor="hand2", padx=4)
            link.pack(side="left")
            link.bind("<Button-1>", run)

    def show_cursor_status(self, tab, line, col):
        self.status_pos.configure(text="%d:%d" % (line, col))
        self.status_eol.configure(text="CRLF" if tab.newline == "\r\n" else "LF")
        self.status_enc.configure(text=tab.encoding_label())
        self.status_indent.configure(text="%d spaces" % self.settings["tab_size"])

    def _clear_editor_status(self):
        for lbl in (self.status_pos, self.status_eol, self.status_enc, self.status_indent):
            lbl.configure(text="")

    # ----- tool windows -----
    def _tool_window(self, key, area, title):
        parent = {"left": self.left_area, "right": self.right_area, "bottom": self.bottom_area}[area]
        frame = tk.Frame(parent, bg=SURFACE_COLOR)
        frame.grid_rowconfigure(1, weight=1)
        frame.grid_columnconfigure(0, weight=1)
        header = self.scaled(tk.Frame(frame, bg=SURFACE_COLOR), height=36)
        header.grid(row=0, column=0, sticky="ew")
        header.pack_propagate(False)
        title_label = tk.Label(header, text=title, bg=SURFACE_COLOR, fg=TEXT_PRIMARY, font=self.uf(10, "bold"))
        title_label.pack(side="left", padx=(10, 6))
        self._icon_btn(header, "—", lambda: self.hide_area(area), "Hide").pack(side="right", padx=(0, 6))
        body = tk.Frame(frame, bg=SURFACE_COLOR)
        body.grid(row=1, column=0, sticky="nsew")
        self.tool_windows[key] = {"frame": frame, "area": area, "header": header, "body": body}
        return header, body

    def show_tool(self, key):
        tw = self.tool_windows[key]
        area = tw["area"]
        current = self.active_tool[area]
        if current and current != key:
            self.tool_windows[current]["frame"].grid_remove()
        tw["frame"].grid(row=0, column=0, sticky="nsew")
        self.active_tool[area] = key
        self._set_area_visible(area, True)
        self._sync_stripes()
        if key == "logcat" and not self.logcat_on and self.get_serial() and not getattr(self, "_restoring", False):
            self.start_logcat()     # like Android Studio: opening Logcat starts streaming
        if key == "explorer" and not self.explorer_nodes:
            self.refresh_explorer()
        if key == "terminal":
            self._update_term_label()
            self.term_entry.focus_set()

    def hide_area(self, area):
        self.active_tool[area] = None
        self._set_area_visible(area, False)
        self._sync_stripes()

    def toggle_tool(self, key):
        area = self.tool_windows[key]["area"]
        if self.active_tool[area] == key:
            self.hide_area(area)
        else:
            self.show_tool(key)

    def _set_area_visible(self, area, visible):
        widget, paned = {"left": (self.left_area, self.h_paned), "right": (self.right_area, self.h_paned),
                         "bottom": (self.bottom_area, self.v_paned)}[area]
        shown = str(widget) in [str(p) for p in paned.panes()]
        if visible and not shown:
            if area == "left":
                paned.add(widget, before=self.v_paned, width=self.area_size["left"], minsize=180, stretch="never")
            elif area == "right":
                paned.add(widget, after=self.v_paned, width=self.area_size["right"], minsize=220, stretch="never")
            else:
                paned.add(widget, after=self.editor_area, height=self.area_size["bottom"], minsize=90,
                          stretch="never")
        elif not visible and shown:
            size = widget.winfo_height() if area == "bottom" else widget.winfo_width()
            if size > 50:
                self.area_size[area] = size
            paned.forget(widget)

    def _sync_stripes(self):
        for key, tw in self.tool_windows.items():
            active = self.active_tool[tw["area"]] == key
            for stripe in (self.left_stripe, self.right_stripe):
                stripe.set_active(key, active)

    # ----- editor area -----
    def _build_editor_area(self):
        ea = self.editor_area
        ea.grid_columnconfigure(0, weight=1)
        ea.grid_rowconfigure(2, weight=1)
        self.tabbar = TabBar(ea, self)
        self.tabbar.grid(row=0, column=0, sticky="ew")
        tk.Frame(ea, bg=BORDER, height=1).grid(row=1, column=0, sticky="ew")
        self.editor_stack = tk.Frame(ea, bg=BG_COLOR)
        self.editor_stack.grid(row=2, column=0, sticky="nsew")
        self.editor_stack.grid_rowconfigure(0, weight=1)
        self.editor_stack.grid_columnconfigure(0, weight=1)
        # empty editor: shortcut hints like Android Studio
        hints = tk.Frame(self.editor_stack, bg=BG_COLOR)
        for i, (label, keys) in enumerate((("Go to File", "Ctrl+Shift+N"), ("Find in Files", "Ctrl+Shift+F"),
                                           ("Open Project", "Ctrl+O"), ("Project View", "Alt+1"),
                                           ("Make Project", "Ctrl+F9"), ("Run 'app'", "Shift+F10"),
                                           ("Logcat", "Alt+6"), ("All Shortcuts", "Help menu"))):
            tk.Label(hints, text=label, bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.uf(11), anchor="e").grid(
                row=i, column=0, sticky="e", padx=(0, 12), pady=3)
            tk.Label(hints, text=keys, bg=BG_COLOR, fg=LINK, font=self.uf(11), anchor="w").grid(
                row=i, column=1, sticky="w", pady=3)
        self.empty_hints = hints
        hints.grid(row=0, column=0)

    # ----- Project tool window -----
    def _build_project_window(self):
        header, body = self._tool_window("project", "left", "Project")
        header.winfo_children()[0].pack_forget()       # Android Studio shows the view selector as the title
        ctk.CTkOptionMenu(header, values=["Android", "Project"], variable=self.view_var, width=96, height=24,
                          corner_radius=4, fg_color=SURFACE_COLOR, button_color=SURFACE_COLOR,
                          button_hover_color=SURFACE_ELEVATED, text_color=TEXT_PRIMARY, font=self.cf(10, "bold"),
                          command=lambda v: self.set_project_view()).pack(side="left", padx=(6, 0))
        self._icon_btn(header, "\u229f", self.collapse_tree, "Collapse All").pack(side="right")
        self._icon_btn(header, "\u25ce", lambda: self.reveal_in_tree() or self.notify("Open a file first."),
                       "Select Opened File (Alt+F1)").pack(side="right")
        self._icon_btn(header, "↻", self.refresh_tree, "Reload from Disk").pack(side="right")
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(body, selectmode="browse", show="tree")
        self.tree.grid(row=0, column=0, sticky="nsew", padx=(4, 0))
        tsb = ctk.CTkScrollbar(body, command=self.tree.yview, fg_color=SURFACE_COLOR, button_color=SCROLL_THUMB,
                               button_hover_color=SCROLL_THUMB_HOVER)
        tsb.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=tsb.set)
        self.tree.tag_configure("dir", foreground=TEXT_PRIMARY)
        self.tree.tag_configure("file", foreground=TEXT_MUTED)
        self.tree.tag_configure("hint", foreground=TEXT_SECONDARY)
        self.tree.bind("<<TreeviewOpen>>", self.on_tree_open)
        self.tree.bind("<Double-1>", self.on_tree_activate)
        self.tree.bind("<Return>", self.on_tree_activate)
        self.project_placeholder = tk.Frame(body, bg=SURFACE_COLOR)
        tk.Label(self.project_placeholder, text="No project open", bg=SURFACE_COLOR, fg=TEXT_SECONDARY,
                 font=self.uf(11)).pack(pady=(40, 10))
        ctk.CTkButton(self.project_placeholder, text="New Project", width=140, height=30, corner_radius=4,
                      fg_color=PRIMARY_COLOR, hover_color=PRIMARY_HOVER, command=self.new_project_dialog).pack()
        ctk.CTkButton(self.project_placeholder, text="Open Project", width=140, height=30, corner_radius=4,
                      fg_color=SURFACE_ELEVATED, hover_color=BUTTON_HOVER, command=self.open_project,
                      text_color=TEXT_PRIMARY).pack(pady=6)

    def _show_project_placeholder(self, show):
        if show:
            self.project_placeholder.grid(row=0, column=0, columnspan=2, sticky="nsew")
            self.project_placeholder.tkraise()
        else:
            self.project_placeholder.grid_remove()

    # ----- Build tool window -----
    def _build_build_window(self):
        header, body = self._tool_window("build", "bottom", "Build")
        self._icon_btn(header, "Clear", lambda: self.consoles["build"].clear(), "Clear output", font_size=9).pack(
            side="right", padx=2)
        self._icon_btn(header, "Outputs", self.open_outputs_folder, "Open the APK/AAB outputs folder",
                       font_size=9).pack(side="right", padx=2)
        self._icon_btn(header, "■", self.stop_build, "Stop build", fg=DANGER).pack(side="right", padx=2)
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        self.consoles["build"] = Console(body, self.fonts["console"], link_parser=self._parse_build_link,
                                         on_link=lambda hit: self.open_location(*hit[2:5]))
        self.consoles["build"].grid(row=0, column=0, sticky="nsew")

    # ----- Logcat tool window -----
    def _build_logcat_window(self):
        header, body = self._tool_window("logcat", "bottom", "Logcat")
        self.logcat_device_label = tk.Label(header, text="", bg=SURFACE_COLOR, fg=TEXT_SECONDARY, font=self.uf(9))
        self.logcat_device_label.pack(side="left", padx=4)
        self._icon_btn(header, "Clear", self.clear_logcat, "Clear Logcat", font_size=9).pack(side="right", padx=2)
        self._icon_btn(header, "Save...", self.save_logcat, "Save the shown lines to a file", font_size=9).pack(
            side="right", padx=2)
        self.logcat_pause_btn = self._icon_btn(header, "\u23f8 Pause", self.toggle_logcat_pause,
                                               "Pause the view (lines are still collected)", font_size=9)
        self.logcat_pause_btn.pack(side="right", padx=2)
        self.crash_label = tk.Label(header, text="", bg=SURFACE_COLOR, fg=CONSOLE_COLORS["t_error"],
                                    font=self.uf(9, "bold"), cursor="hand2")
        self.crash_label.pack(side="right", padx=6)
        self.crash_label.bind("<Button-1>", lambda e: self.jump_to_crash())
        Tooltip(self.crash_label, "Jump to the last crash")
        self.btn_logcat = ctk.CTkButton(header, text="\u25b6 Start", width=70, height=24, corner_radius=4,
                                        fg_color=SURFACE_ELEVATED, hover_color=BUTTON_HOVER, font=self.cf(10),
                                        command=self.toggle_logcat, text_color=TEXT_PRIMARY)
        self.btn_logcat.pack(side="right", padx=4)
        body.grid_rowconfigure(1, weight=1)
        body.grid_columnconfigure(0, weight=1)
        # filter bar on its own row (like Android Studio) so nothing gets squeezed on small screens
        bar = tk.Frame(body, bg=SURFACE_COLOR)
        bar.grid(row=0, column=0, sticky="ew", padx=8, pady=(0, 6))
        self.logcat_filter = ctk.CTkEntry(bar, height=26, corner_radius=4, fg_color=BG_COLOR, border_width=1,
                                          border_color=SURFACE_ELEVATED, font=self.cf(10),
                                          placeholder_text="Filter logs (text, tag, package...)")
        self.logcat_filter.pack(side="left", fill="x", expand=True)
        self.logcat_filter.bind("<KeyRelease>", lambda e: self._on_logcat_filter())
        self.logcat_regex = tk.BooleanVar(value=False)
        self.logcat_regex_btn = ctk.CTkButton(bar, text=".*", width=30, height=26, corner_radius=4,
                                              fg_color=SURFACE_ELEVATED, hover_color=BUTTON_HOVER,
                                              text_color=TEXT_PRIMARY, font=self.cf(10, "bold"),
                                              command=self.toggle_logcat_regex)
        self.logcat_regex_btn.pack(side="left", padx=(4, 0))
        Tooltip(self.logcat_regex_btn, "Regex filter")
        self.logcat_level = ctk.StringVar(value="Verbose")
        ctk.CTkOptionMenu(bar, values=LOGCAT_LEVELS, variable=self.logcat_level, width=96, height=26,
                          corner_radius=4, fg_color=SURFACE_ELEVATED, button_color=SURFACE_ELEVATED,
                          font=self.cf(10), command=lambda v: self._on_logcat_filter(),
                          text_color=TEXT_PRIMARY).pack(side="left", padx=(6, 0))
        # which app: my app (follows its process id), all apps, or another installed app
        saved = self.settings.get("logcat_package") or ("My app" if self.settings["logcat_app_only"] else "All apps")
        self.logcat_apponly = tk.BooleanVar(value=saved == "My app")
        self.logcat_package_var = ctk.StringVar(value=saved)
        self.logcat_app_menu = ctk.CTkOptionMenu(bar, values=["My app", "All apps"], variable=self.logcat_package_var,
                                                 width=130, height=26, corner_radius=4, fg_color=SURFACE_ELEVATED,
                                                 button_color=SURFACE_ELEVATED, font=self.cf(10),
                                                 dynamic_resizing=False, text_color=TEXT_PRIMARY,
                                                 command=lambda v: self._on_logcat_apponly())
        self.logcat_app_menu.pack(side="left", padx=(6, 0))
        Tooltip(self.logcat_app_menu, "Show logs of: my app, all apps, or another installed app")
        self.consoles["logcat"] = Console(body, self.fonts["console"], link_parser=self._parse_logcat_link,
                                          on_link=lambda hit: self.open_location(*hit[2:5]))
        self.consoles["logcat"].grid(row=1, column=0, sticky="nsew")

    # ----- Gradle tool window -----
    def _build_gradle_window(self):
        header, body = self._tool_window("gradle", "right", "Gradle")
        self._icon_btn(header, "↻", self.reload_gradle_model, "Reload modules and tasks").pack(side="right")
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        self.gradle_tree = ttk.Treeview(body, selectmode="browse", show="tree")
        self.gradle_tree.grid(row=0, column=0, sticky="nsew", padx=(4, 0))
        gsb = ctk.CTkScrollbar(body, command=self.gradle_tree.yview, fg_color=SURFACE_COLOR, button_color=SCROLL_THUMB)
        gsb.grid(row=0, column=1, sticky="ns")
        self.gradle_tree.configure(yscrollcommand=gsb.set)
        self.gradle_tree.tag_configure("group", foreground=TEXT_SECONDARY)
        self.gradle_tree.bind("<Double-1>", self._on_gradle_task)
        self.gradle_tree.bind("<Return>", self._on_gradle_task)
        tk.Label(body, text="Double-click a task to run it.", bg=SURFACE_COLOR, fg=TEXT_SECONDARY,
                 font=self.uf(9)).grid(row=1, column=0, columnspan=2, sticky="w", padx=10, pady=8)

    def _fill_gradle_tasks(self):
        tree = self.gradle_tree
        tree.delete(*tree.get_children())
        self.gradle_task_items = {}
        if not self.project_path:
            return
        root = tree.insert("", "end", text=" " + os.path.basename(self.project_path), open=True,
                           image=self.icons["folder:gradle"])
        for gpath, _, _ in self.modules or [(":app", None, None)]:
            mod = tree.insert(root, "end", text=" " + gpath, image=self.icons["folder:module"],
                              open=gpath == self.app_module)
            for group, tasks in GRADLE_TASKS:
                g = tree.insert(mod, "end", text=" " + group, tags=("group",), image=self.icons["folder:dir"],
                                open=group == "build" and gpath == self.app_module)
                for task in tasks:
                    iid = tree.insert(g, "end", text="  " + task)
                    self.gradle_task_items[iid] = "%s:%s" % (gpath, task)

    def _on_gradle_task(self, event=None):
        task = self.gradle_task_items.get(self.gradle_tree.focus())
        if task:
            self.run_gradle([task])
            return "break"

    def _on_offline_toggle(self):
        self.settings["gradle_offline"] = bool(self.offline_var.get())
        save_settings(self.settings)
        self.notify("Gradle offline mode %s." % ("on" if self.settings["gradle_offline"] else "off"))

    # ----- Device Manager tool window -----
    def _build_device_window(self):
        header, body = self._tool_window("devices", "right", "Device Manager")
        self._icon_btn(header, "↻", self.refresh_devices, "Refresh").pack(side="right")
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        self.device_tree = ttk.Treeview(body, selectmode="browse", show="headings", columns=("name", "status"))
        self.device_tree.heading("name", text="Device", anchor="w")
        self.device_tree.heading("status", text="Status", anchor="w")
        self.device_tree.column("name", width=170, anchor="w")
        self.device_tree.column("status", width=90, anchor="w")
        self.device_tree.grid(row=0, column=0, sticky="nsew", padx=6, pady=(0, 4))
        self.device_tree.tag_configure("selected_dev", foreground=RUN_GREEN)
        self.device_tree.tag_configure("bad", foreground=CONSOLE_COLORS["t_warn"])
        self.device_tree.bind("<Double-1>", self._on_device_tree_pick)
        self.device_tree.bind("<Return>", self._on_device_tree_pick)
        self.device_tree.configure(height=4)
        self._build_emulator_section(body, 1)
        body.grid_rowconfigure(1, weight=1)
        bottom = tk.Frame(body, bg=SURFACE_COLOR)
        bottom.grid(row=2, column=0, sticky="ew", padx=8, pady=8)
        ctk.CTkButton(bottom, text="Pair Devices Using Wi-Fi", height=28, corner_radius=4, fg_color=PRIMARY_COLOR,
                      hover_color=PRIMARY_HOVER, font=self.cf(10), command=self.connect_wifi_adb).pack(fill="x", pady=2)
        ctk.CTkButton(bottom, text="Mirror Screen (scrcpy)", height=28, corner_radius=4, fg_color=SURFACE_ELEVATED,
                      hover_color=BUTTON_HOVER, font=self.cf(10), command=self.mirror_screen,
                      text_color=TEXT_PRIMARY).pack(fill="x", pady=2)
        media = tk.Frame(bottom, bg=SURFACE_COLOR)
        media.pack(fill="x", pady=2)
        media.grid_columnconfigure((0, 1), weight=1, uniform="m")
        ctk.CTkButton(media, text="📷 Screenshot", height=28, corner_radius=4, fg_color=SURFACE_ELEVATED,
                      hover_color=BUTTON_HOVER, font=self.cf(10), command=self.take_screenshot,
                      text_color=TEXT_PRIMARY).grid(row=0, column=0, sticky="ew", padx=(0, 2))
        self.btn_record = ctk.CTkButton(media, text="\u23fa Record", height=28, corner_radius=4,
                                        fg_color=SURFACE_ELEVATED, hover_color=BUTTON_HOVER, font=self.cf(10),
                                        command=self.toggle_recording, text_color=TEXT_PRIMARY)
        self.btn_record.grid(row=0, column=1, sticky="ew", padx=(2, 0))
        tk.Label(bottom, text="Double-click a device to run on it, an emulator\nto start it. Tip: a real phone + "
                              "Mirror Screen\nneeds far less RAM than an emulator (2-4 GB).", bg=SURFACE_COLOR,
                 fg=TEXT_SECONDARY,
                 font=self.uf(9), justify="left").pack(anchor="w", pady=(6, 0))

    def _on_device_tree_pick(self, event=None):
        iid = self.device_tree.focus()
        for label, serial, state in self.device_rows:
            if serial == iid and state == "device":
                self.selected_device.set(label)
                self._on_device_selected(label)
        return "break"

    # ======================================================================
    # dialogs
    # ======================================================================
    def _dialog(self, title, width, height):
        win = ctk.CTkToplevel(self)
        win.title(title)
        win.configure(fg_color=BG_COLOR)
        # sizes are given at 100%: grow them with the UI scale, but keep the dialog on the screen.
        # (CustomTkinter then multiplies by the screen's DPI factor.)
        dpi = self.window_scaling()
        height = min(int(height * self.ui_scale), int((self.winfo_screenheight() - 80) / dpi))
        width = min(int(width * self.ui_scale), int((self.winfo_screenwidth() - 40) / dpi))
        x = self.winfo_rootx() + max((self.winfo_width() - int(width * dpi)) // 2, 0)
        y = self.winfo_rooty() + max((self.winfo_height() - int(height * dpi)) // 3, 0)
        win.geometry("%dx%d+%d+%d" % (width, height, x, y))
        win.transient(self)
        win.bind("<Escape>", lambda e: win.destroy())
        win.bind("<Destroy>", lambda e: e.widget is win and self.after(100, self._collect_dialog_garbage), add="+")
        win.after(150, lambda: self._grab(win))
        return win

    def _collect_dialog_garbage(self):
        # A closed dialog leaves Tk variables in reference cycles. Free them now, on the UI thread:
        # if Python's garbage collector happened to free them later from a background job thread,
        # Tk would complain ("main thread is not in main loop").
        gc.collect()

    def _grab(self, win, tries=10):
        if not win.winfo_exists():
            return
        try:
            win.lift()
            win.focus_force()
            win.grab_set()
        except tk.TclError:   # window not viewable yet (Linux) - try again shortly
            if tries:
                win.after(100, lambda: self._grab(win, tries - 1))

    def show_shortcuts(self):
        rows = [("Save All", "Ctrl+S"), ("Open Project", "Ctrl+O"), ("Close Tab", "Ctrl+F4 / Ctrl+W"),
                ("Previous Tab", "Ctrl+Tab"), ("Find in File", "Ctrl+F  (Enter / Shift+Enter)"),
                ("Find in Files", "Ctrl+Shift+F"), ("Replace in Files", "Ctrl+Shift+R"), ("Rename", "Shift+F6"),
                ("Go to Declaration / Usages", "Ctrl+B or Ctrl+Click / Alt+F7"), ("File Structure", "Ctrl+F12"),
                ("Back / Forward", "Ctrl+Alt+Left / Right"), ("Terminal", "Alt+F12"),
                ("Live templates (type, then Tab)", "logd loge toast comp prev vm tag fori iter todo launch"),
                ("Go to File", "Ctrl+Shift+N  (Name:42 jumps to a line)"),
                ("Go to Line", "Ctrl+G"), ("Complete Word", "Ctrl+Space"), ("Comment Line", "Ctrl+/"),
                ("Duplicate Line", "Ctrl+D"), ("Move Line Up/Down", "Alt+Shift+Up / Down"),
                ("Undo / Redo", "Ctrl+Z / Ctrl+Shift+Z"), ("Indent / Unindent", "Tab / Shift+Tab"),
                ("Make Project", "Ctrl+F9"), ("Run 'app'", "Shift+F10"), ("Stop", "Ctrl+F2"),
                ("Git Commit / Pull / Push", "Ctrl+K / Ctrl+T / Ctrl+Shift+K"),
                ("Project / Logcat windows", "Alt+1 / Alt+6"), ("Settings", "Ctrl+Alt+S"),
                ("Gradle Config", "Ctrl+Alt+Shift+S")]
        messagebox.showinfo("Keyboard Shortcuts", "\n".join("%-20s %s" % r for r in rows), parent=self)

    # ----- settings -----
    def open_settings(self):
        win = self._dialog("Settings", 480, 700)
        buttons = ctk.CTkFrame(win, fg_color="transparent")
        buttons.pack(side="bottom", fill="x")
        frame = ctk.CTkScrollableFrame(win, fg_color="transparent", scrollbar_button_color=SCROLL_THUMB,
                                       scrollbar_button_hover_color=SCROLL_THUMB_HOVER)
        frame.pack(fill="both", expand=True, padx=(20, 8), pady=(12, 8))
        frame.grid_columnconfigure(1, weight=1)
        s = self.settings
        ui_theme_var = ctk.StringVar(value=s["ui_theme"])
        ui_scale_var = ctk.StringVar(value="%d%%" % s["ui_scale"])
        updates_var = tk.BooleanVar(value=s["check_updates"])
        tk.Label(frame, text="Appearance", bg=BG_COLOR, fg=TEXT_PRIMARY, font=self.uf(11, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        for i, (label, widget) in enumerate([
                ("Theme", ctk.CTkSegmentedButton(frame, values=["Dark", "Light"], variable=ui_theme_var,
                                                 selected_color=PRIMARY_COLOR, selected_hover_color=PRIMARY_HOVER)),
                ("UI scale", ctk.CTkOptionMenu(frame, values=["%d%%" % c for c in UI_SCALE_CHOICES],
                                               variable=ui_scale_var, fg_color=SURFACE_COLOR,
                                               button_color=SURFACE_COLOR, button_hover_color=SURFACE_ELEVATED,
                                               text_color=TEXT_PRIMARY))],
                start=1):
            ctk.CTkLabel(frame, text=label, text_color=TEXT_SECONDARY, anchor="w").grid(row=i, column=0, sticky="w", pady=6)
            widget.grid(row=i, column=1, sticky="ew", pady=6)
        tk.Label(frame, text="Makes text, tabs and buttons bigger on HiDPI laptop screens. "
                             "Applies as soon as you press OK.", bg=BG_COLOR, fg=TEXT_SECONDARY,
                 font=self.uf(9), justify="left", wraplength=self.px(400)).grid(row=3, column=0, columnspan=2, sticky="w")
        ctk.CTkSwitch(frame, text="Check for Studio Lite updates on start", variable=updates_var, onvalue=True,
                      offvalue=False, progress_color=PRIMARY_COLOR).grid(row=4, column=0, columnspan=2, sticky="w", pady=8)
        ctk.CTkButton(frame, text="SDK, JDK & Tool Paths...", width=200, height=28, fg_color=SURFACE_ELEVATED,
                      hover_color=BUTTON_HOVER, text_color=TEXT_PRIMARY,
                      command=lambda: (win.destroy(), self.tool_paths_dialog())).grid(row=5, column=0, columnspan=2,
                                                                                        sticky="w", pady=(0, 4))
        b = 6                           # the editor rows start below the appearance rows
        theme_var = ctk.StringVar(value=s["theme"])
        family_var = ctk.StringVar(value=self.fonts["normal"].actual("family"))
        size_var = ctk.StringVar(value=str(s["font_size"]))
        tab_var = ctk.StringVar(value=str(s["tab_size"]))
        wrap_var = tk.BooleanVar(value=s["wrap"] != "none")
        families = self.mono_choices if family_var.get() in self.mono_choices else self.mono_choices + [family_var.get()]
        tk.Label(frame, text="Editor", bg=BG_COLOR, fg=TEXT_PRIMARY, font=self.uf(11, "bold")).grid(
            row=b, column=0, columnspan=2, sticky="w", pady=(14, 6))
        rows = [("Color scheme", ctk.CTkOptionMenu(frame, values=list(THEMES), variable=theme_var,
                                                   text_color=TEXT_PRIMARY)),
                ("Font", ctk.CTkOptionMenu(frame, values=families, variable=family_var, text_color=TEXT_PRIMARY)),
                ("Size", ctk.CTkOptionMenu(frame, values=[str(n) for n in range(10, 25)], variable=size_var,
                                           text_color=TEXT_PRIMARY)),
                ("Tab size", ctk.CTkOptionMenu(frame, values=["2", "4", "8"], variable=tab_var,
                                               text_color=TEXT_PRIMARY))]
        for i, (label, widget) in enumerate(rows, start=b + 1):
            ctk.CTkLabel(frame, text=label, text_color=TEXT_SECONDARY, anchor="w").grid(row=i, column=0, sticky="w", pady=6)
            widget.configure(fg_color=SURFACE_COLOR, button_color=SURFACE_COLOR, button_hover_color=SURFACE_ELEVATED)
            widget.grid(row=i, column=1, sticky="ew", pady=6)
        ctk.CTkSwitch(frame, text="Soft-wrap lines", variable=wrap_var, onvalue=True, offvalue=False,
                      progress_color=PRIMARY_COLOR).grid(row=b + len(rows) + 1, column=0, columnspan=2, sticky="w", pady=8)
        r = b + len(rows) + 2
        tk.Label(frame, text="Kotlin language server (optional)", bg=BG_COLOR, fg=TEXT_PRIMARY,
                 font=self.uf(11, "bold")).grid(row=r, column=0, columnspan=2, sticky="w", pady=(14, 2))
        tk.Label(frame, text="Error underlines + smarter completion. Uses about 1 GB extra RAM.\n"
                             "Install kotlin-lsp: github.com/Kotlin/kotlin-lsp", bg=BG_COLOR, fg=TEXT_SECONDARY,
                 font=self.uf(9), justify="left").grid(row=r + 1, column=0, columnspan=2, sticky="w")
        lsp_var = tk.BooleanVar(value=s["lsp_enabled"])
        ctk.CTkSwitch(frame, text="Enable language server", variable=lsp_var, onvalue=True, offvalue=False,
                      progress_color=PRIMARY_COLOR).grid(row=r + 2, column=0, columnspan=2, sticky="w", pady=6)
        ctk.CTkLabel(frame, text="Command", text_color=TEXT_SECONDARY, anchor="w").grid(row=r + 3, column=0, sticky="w")
        lsp_cmd = ctk.CTkEntry(frame, fg_color=SURFACE_COLOR, border_width=1, border_color=SURFACE_ELEVATED,
                               corner_radius=4)
        lsp_cmd.insert(0, s["lsp_command"])
        lsp_cmd.grid(row=r + 3, column=1, sticky="ew", pady=4)
        self._settings_ui = (win, lsp_var, lsp_cmd)       # used by tests
        self._settings_appearance = (ui_theme_var, ui_scale_var, updates_var)

        def save():
            lsp_before = (s["lsp_enabled"], s["lsp_command"])
            look_before = (s["ui_theme"], s["ui_scale"])
            new_ui_theme = ui_theme_var.get() if ui_theme_var.get() in ("Dark", "Light") else "Dark"
            scheme = theme_var.get()
            if new_ui_theme != s["ui_theme"] and scheme == "Android Studio " + s["ui_theme"]:
                scheme = "Android Studio " + new_ui_theme      # follow the new appearance with the matching scheme
            s.update(ui_theme=new_ui_theme, ui_scale=int(ui_scale_var.get().rstrip("%")),
                     check_updates=bool(updates_var.get()))
            s.update(theme=scheme, font_size=int(size_var.get()), tab_size=int(tab_var.get()),
                     wrap="word" if wrap_var.get() else "none", font_family=family_var.get(),
                     lsp_enabled=bool(lsp_var.get()), lsp_command=lsp_cmd.get().strip() or "kotlin-lsp --stdio")
            size, console_size = self.editor_font_sizes(s["font_size"])
            for key in ("normal", "bold", "italic"):    # applies live - no restart needed
                self.fonts[key].configure(family=s["font_family"], size=size)
            self.fonts["console"].configure(family=s["font_family"], size=console_size)
            for tab in self.tabs.values():
                tab.apply_settings()
            save_settings(s)
            win.destroy()
            if (s["ui_theme"], s["ui_scale"]) != look_before:     # live: re-colour / re-size the open window
                self.apply_ui_theme(s["ui_theme"])
                self.apply_ui_scale(s["ui_scale"] / 100.0)
            self.notify("Settings saved.")
            if (s["lsp_enabled"], s["lsp_command"]) != lsp_before:
                self.start_lsp() if s["lsp_enabled"] else self.stop_lsp()
        ctk.CTkButton(buttons, text="OK", width=90, fg_color=PRIMARY_COLOR, hover_color=PRIMARY_HOVER,
                      command=save).pack(side="right", padx=(6, 24), pady=(4, 16))
        ctk.CTkButton(buttons, text="Cancel", width=90, fg_color=SURFACE_ELEVATED, hover_color=BUTTON_HOVER,
                      command=win.destroy, text_color=TEXT_PRIMARY).pack(side="right", pady=(4, 16))
