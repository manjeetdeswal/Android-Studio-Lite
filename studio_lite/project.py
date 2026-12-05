"""Project loading, the Project tree (Android / Project views) and Gradle config."""

import glob
import os
import re
import threading
import xml.etree.ElementTree as ET
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk

from .dialogs import ask_directory
from .config import (BG_COLOR, BUTTON_HOVER, GRADLE_FIELDS, PRIMARY_COLOR, PRIMARY_HOVER, SKIP_DIRS,
                     SURFACE_COLOR, SURFACE_ELEVATED, TEXT_PRIMARY, TEXT_SECONDARY, save_settings)
from .signing import build_type_of
from .util import (FileLoadError, find_field, mask_comments, norm_path, read_text_file, write_text_file)


ANDROID_NS = "{http://schemas.android.com/apk/res/android}"


def launcher_activity_name(manifest):
    """Simple class name of the activity with the MAIN / LAUNCHER intent filter, or None."""
    try:
        root = ET.parse(manifest).getroot()
    except (OSError, ET.ParseError):
        return None
    for act in root.iter():
        if act.tag not in ("activity", "activity-alias"):
            continue
        for f in act.iter("intent-filter"):
            actions = {a.get(ANDROID_NS + "name") for a in f.iter("action")}
            cats = {c.get(ANDROID_NS + "name") for c in f.iter("category")}
            if "android.intent.action.MAIN" in actions and "android.intent.category.LAUNCHER" in cats:
                name = act.get(ANDROID_NS + "targetActivity") or act.get(ANDROID_NS + "name") or ""
                return name.rsplit(".", 1)[-1] or None
    return None


class ProjectMixin:
    # ======================================================================
    # project + tree
    # ======================================================================
    def open_project(self):
        folder = ask_directory(parent=self, title="Open Android project folder",
                                         initialdir=self.project_path or self.settings.get("last_project") or None)
        if not folder:
            return
        markers = ("settings.gradle", "settings.gradle.kts", "gradlew", "build.gradle", "build.gradle.kts")
        if not any(os.path.isfile(os.path.join(folder, m)) for m in markers):
            if not messagebox.askyesno("Not a Gradle project?",
                                       "This folder has no settings.gradle or gradlew.\nOpen it anyway?", parent=self):
                return
        self.load_project(folder)

    def load_project(self, folder):
        self.save_session()
        if not self.close_all_tabs():
            return
        if self.logcat_on:
            self.stop_logcat()
        self.project_path = os.path.abspath(folder)
        self.settings["last_project"] = self.project_path
        recents = [p for p in self.settings["recent_projects"] if norm_path(p) != norm_path(self.project_path)]
        self.settings["recent_projects"] = ([self.project_path] + recents)[:8]
        save_settings(self.settings)
        self.project_chip.configure(text="%s  ▾" % os.path.basename(self.project_path))
        self._update_title()
        self.reload_gradle_model()
        self._show_project_placeholder(False)
        self.refresh_tree()
        self.log("Opened project: %s" % self.project_path)
        self.detect_git()
        self.restore_session()
        if not self.tabs:              # first time (or nothing was open): show the app's main screen code
            self.open_main_source()
        self.start_lsp()

    def close_project(self):
        if not self.project_path or not self.close_all_tabs():
            return
        if self.logcat_on:
            self.stop_logcat()
        self.save_session()
        self.stop_lsp()
        self.project_path = ""
        self.detect_git()
        self.settings["last_project"] = ""
        save_settings(self.settings)
        self.modules, self.app_module, self.app_module_dir, self.app_build_file = [], None, None, None
        self.tree.delete(*self.tree.get_children())
        self.tree_nodes = {}
        self._fill_gradle_tasks()
        self.project_chip.configure(text="No project  ▾")
        self.module_chip.configure(text="app")
        self._show_project_placeholder(True)
        self._update_title()
        self._restore_breadcrumb()

    # ----- file index (Go to File, stack-trace links, Find in Files) -----
    def rebuild_file_index(self):
        root = self.project_path
        if not root:
            self.file_index, self.files_by_name = [], {}
            return
        self._index_gen = getattr(self, "_index_gen", 0) + 1
        gen = self._index_gen

        def work():
            files = []
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith("icon_backup_")]
                for f in filenames:
                    files.append(os.path.join(dirpath, f))
                if len(files) > 200000:
                    break
            by_name = {}
            for p in files:
                by_name.setdefault(os.path.basename(p), []).append(p)
            self.call_ui(self._set_file_index, gen, files, by_name)
        threading.Thread(target=work, daemon=True).start()

    def _set_file_index(self, gen, files, by_name):
        if gen == self._index_gen:
            self.file_index, self.files_by_name = files, by_name
            self.rebuild_symbol_index()           # Go to Definition

    def resolve_source(self, cls, filename):
        """Project file for a stack frame like com.app.MainActivity$1 + MainActivity.kt, or None."""
        candidates = getattr(self, "files_by_name", {}).get(filename, [])
        if not candidates:
            return None
        package = cls.rsplit(".", 1)[0] if "." in cls else ""
        want = os.sep + package.replace(".", os.sep) + os.sep + filename
        for p in candidates:
            if p.endswith(want):
                return p
        return candidates[0] if len(candidates) == 1 else None

    def reload_gradle_model(self):
        if not self.project_path:
            return
        self.modules = self.find_modules()
        self.app_module, self.app_module_dir, self.app_build_file = self.find_app_module()
        self.module_chip.configure(text=(self.app_module or ":app").split(":")[-1])
        self.reload_variants()
        self._fill_gradle_tasks()

    def set_project_view(self):
        self.settings["project_view"] = self.view_var.get()
        save_settings(self.settings)
        self.refresh_tree(keep_open=False)

    # --- generic lazy tree ---
    def _tree_add(self, parent, text, key, path=None, is_file=False, loader=None, icon=None, open_keys=(), tag=None,
                  covers=(), exact=(), files=()):
        """covers: folders whose files are somewhere below this node; exact: folders whose files are its
        direct children (Android view packages). Used to reveal a file in the tree."""
        git_tag = self.git_tag_for_path(path) if path else None
        iid = self.tree.insert(parent, "end", text=" " + text, image=icon or "",
                               tags=(git_tag or tag or ("file" if is_file else "dir"),))
        self.tree_nodes[iid] = {"path": path, "key": key, "loader": loader, "file": is_file,
                                "covers": [norm_path(c) for c in covers or ((path,) if path and not is_file else ())],
                                "exact": [norm_path(c) for c in exact], "files": {norm_path(f) for f in files}}
        if loader:
            if key in open_keys:
                self.tree.item(iid, open=True)
                loader(iid, open_keys)
            else:
                self.tree.insert(iid, "end", text="")       # placeholder so the arrow shows
        return iid

    def on_tree_open(self, event=None):
        self._load_tree_node(self.tree.focus())

    def _load_tree_node(self, iid):
        """Fill a lazily loaded node (it has one empty placeholder child until opened)."""
        node = self.tree_nodes.get(iid)
        children = self.tree.get_children(iid)
        if node and node["loader"] and len(children) == 1 and children[0] not in self.tree_nodes:
            self.tree.delete(children[0])
            node["loader"](iid, ())

    def on_tree_activate(self, event=None):
        # The row under the mouse, not the keyboard focus: they can differ right after a click that
        # expanded a folder, which made a double-click sometimes open nothing.
        iid = self.tree.identify_row(event.y) if event is not None and getattr(event, "y", None) is not None \
            and getattr(event, "type", None) != tk.EventType.KeyPress else ""
        iid = iid or self.tree.focus()
        node = self.tree_nodes.get(iid)
        if node and node["file"] and node["path"]:
            self.tree.focus(iid)
            self.tree.selection_set(iid)
            if os.path.isfile(node["path"]):
                self.open_file(node["path"])
            else:
                self.notify("%s no longer exists (Reload from Disk)." % os.path.basename(node["path"]), "t_warn")
            return "break"
        return None

    # ----- find a file in the tree -----
    def reveal_in_tree(self, path=None):
        """Open the tree down to a file and select it (Select Opened File)."""
        if path is None:
            tab = self.current_tab()
            if tab is None:
                return False
            path = tab.path
        target = norm_path(path)
        parent_dir = os.path.dirname(target)
        iid = ""
        for _ in range(40):
            best, best_score = None, 0
            for child in self.tree.get_children(iid):
                node = self.tree_nodes.get(child)
                if not node:
                    continue
                if node["path"] and norm_path(node["path"]) == target:
                    best, best_score = child, 10 ** 6
                    break
                score = max([10 ** 5 if target in node["files"] else 0] +
                            [len(c) + 1000 for c in node["exact"] if c == parent_dir] +
                            [len(c) for c in node["covers"] if target.startswith(c + os.sep)] + [0])
                if score > best_score:
                    best, best_score = child, score
            if best is None:
                return False
            node = self.tree_nodes[best]
            if node["file"] or best_score == 10 ** 6:
                self.show_tool("project")
                self.tree.see(best)
                self.tree.focus(best)
                self.tree.selection_set(best)
                return True
            self._load_tree_node(best)
            self.tree.item(best, open=True)
            iid = best
        return False

    # ----- the app's main screen -----
    def launcher_activity_file(self):
        """Source file of the launcher activity (MAIN + LAUNCHER intent filter), else the first Kotlin/Java
        file of the app module."""
        mdir = self.app_module_dir
        if not mdir:
            return None
        main = os.path.join(mdir, "src", "main")
        roots = [os.path.join(main, d) for d in ("java", "kotlin") if os.path.isdir(os.path.join(main, d))]
        wanted = launcher_activity_name(os.path.join(main, "AndroidManifest.xml"))
        first = None
        for root in roots:
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames.sort()
                for f in sorted(filenames):
                    stem, ext = os.path.splitext(f)
                    if ext not in (".kt", ".java"):
                        continue
                    if wanted and stem == wanted:
                        return os.path.join(dirpath, f)
                    first = first or os.path.join(dirpath, f)
        return first

    def open_main_source(self):
        path = self.launcher_activity_file()
        if path and self.open_file(path) is not None:
            self.reveal_in_tree(path)

    def collapse_tree(self):
        def close(iid):
            for child in self.tree.get_children(iid):
                self.tree.item(child, open=False)
                close(child)
        close("")

    def refresh_tree(self, keep_open=True):
        if not self.project_path:
            return
        self.rebuild_file_index()
        open_keys = set()
        if keep_open:
            open_keys = {n["key"] for iid, n in self.tree_nodes.items()
                         if self.tree.exists(iid) and self.tree.item(iid, "open")}
        self.tree.delete(*self.tree.get_children())
        self.tree_nodes = {}
        if self.view_var.get() == "Android":
            if not keep_open or not open_keys:
                open_keys = {"av:mod:" + (self.app_module or "")}
            self._build_android_view(open_keys)
        else:
            if not keep_open or not open_keys:
                open_keys = {self.project_path}
            self._tree_add("", os.path.basename(self.project_path), self.project_path, path=self.project_path,
                           loader=lambda i, ok: self._load_dir(i, self.project_path, ok),
                           icon=self.icons["folder:module"], open_keys=open_keys)

    def _load_dir(self, iid, path, open_keys):
        try:
            entries = list(os.scandir(path))
        except OSError:
            return

        def is_dir(e):
            try:
                return e.is_dir()
            except OSError:
                return False
        dirs = sorted((e for e in entries if is_dir(e) and e.name not in SKIP_DIRS), key=lambda e: e.name.lower())
        files = sorted((e for e in entries if not is_dir(e)), key=lambda e: e.name.lower())
        for e in dirs:
            self._tree_add(iid, e.name, e.path, path=e.path, icon=self.icons["folder:dir"], open_keys=open_keys,
                           loader=lambda i, ok, p=e.path: self._load_dir(i, p, ok))
        for e in files:
            self._tree_add(iid, e.name, e.path, path=e.path, is_file=True, icon=self.file_icon(e.name))

    # --- Android view (modules > manifests / kotlin+java / res, Gradle Scripts) ---
    def _build_android_view(self, open_keys):
        for gpath, mdir, _ in self.modules:
            self._tree_add("", gpath.lstrip(":").replace(":", "/"), "av:mod:" + gpath, path=mdir,
                           icon=self.icons["folder:module"], open_keys=open_keys, covers=(mdir,),
                           loader=lambda i, ok, d=mdir, g=gpath: self._load_android_module(i, d, g, ok))
        self._tree_add("", "Gradle Scripts", "av:gradle", icon=self.icons["folder:gradle"], open_keys=open_keys,
                       loader=self._load_gradle_scripts, exact=(self.project_path,
                                                                os.path.join(self.project_path, "gradle"),
                                                                os.path.join(self.project_path, "gradle", "wrapper")))

    def _load_android_module(self, iid, mdir, gpath, open_keys):
        main = os.path.join(mdir, "src", "main")
        manifest = os.path.join(main, "AndroidManifest.xml")
        k = "av:%s:" % gpath
        if os.path.isfile(manifest):
            self._tree_add(iid, "manifests", k + "manifests", icon=self.icons["folder:dir"], open_keys=open_keys,
                           exact=(main,),
                           loader=lambda i, ok: self._tree_add(i, "AndroidManifest.xml", manifest, path=manifest,
                                                               is_file=True, icon=self.file_icon(manifest)))
        roots = []
        for sset, suffix in (("main", ""), ("androidTest", " (androidTest)"), ("test", " (test)")):
            for lang in ("java", "kotlin"):
                r = os.path.join(mdir, "src", sset, lang)
                if os.path.isdir(r):
                    roots.append((r, suffix))
        if roots:
            self._tree_add(iid, "kotlin+java", k + "src", icon=self.icons["folder:src"], open_keys=open_keys,
                           covers=[r for r, _ in roots],
                           loader=lambda i, ok: self._load_packages(i, roots, k, ok))
        for name, key, icon in (("cpp", "cpp", "folder:src"), ("assets", "assets", "folder:dir")):
            d = os.path.join(main, name)
            if os.path.isdir(d):
                self._tree_add(iid, name, d, path=d, icon=self.icons[icon], open_keys=open_keys,
                               loader=lambda i, ok, p=d: self._load_dir(i, p, ok))
        res = os.path.join(main, "res")
        if os.path.isdir(res):
            self._tree_add(iid, "res", k + "res", icon=self.icons["folder:res"], open_keys=open_keys, covers=(res,),
                           loader=lambda i, ok: self._load_res(i, res, k, ok))

    def _load_packages(self, iid, roots, k, open_keys):
        packages = {}
        for root, suffix in roots:
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
                if any(not f.startswith(".") for f in filenames):
                    rel = os.path.relpath(dirpath, root)
                    name = "<default>" if rel == "." else rel.replace(os.sep, ".")
                    packages.setdefault((suffix, name), []).append(dirpath)
        order = {"": 0, " (androidTest)": 1, " (test)": 2}
        for suffix, name in sorted(packages, key=lambda p: (order.get(p[0], 3), p[1])):
            dirs = packages[(suffix, name)]
            self._tree_add(iid, name + suffix, "%spkg:%s%s" % (k, name, suffix), open_keys=open_keys, exact=dirs,
                           icon=self.icons["folder:test" if suffix else "folder:dir"],
                           loader=lambda i, ok, ds=dirs: self._load_package_files(i, ds))

    def _load_package_files(self, iid, dirs):
        files = []
        for d in dirs:
            try:
                files += [e for e in os.scandir(d) if e.is_file() and not e.name.startswith(".")]
            except OSError:
                pass
        for e in sorted(files, key=lambda e: e.name.lower()):
            base, ext = os.path.splitext(e.name)
            shown = base if ext.lower() in (".kt", ".java") else e.name      # AS shows class names
            self._tree_add(iid, shown, e.path, path=e.path, is_file=True, icon=self.file_icon(e.name))

    def _load_res(self, iid, res, k, open_keys):
        types = {}
        try:
            for name in sorted(os.listdir(res)):
                full = os.path.join(res, name)
                if os.path.isdir(full):
                    rtype, _, qualifier = name.partition("-")
                    types.setdefault(rtype, []).append((qualifier, full))
        except OSError:
            return
        for rtype in sorted(types):
            self._tree_add(iid, rtype, "%sres:%s" % (k, rtype), icon=self.icons["folder:dir"], open_keys=open_keys,
                           exact=[d for _, d in types[rtype]],
                           loader=lambda i, ok, q=types[rtype], t=rtype: self._load_res_type(i, q, k, t, ok))

    def _load_res_type(self, iid, qualified_dirs, k, rtype, open_keys):
        # Android Studio groups the same resource across qualifiers: "ic_launcher (5)"
        groups = {}
        for qualifier, d in qualified_dirs:
            try:
                for e in os.scandir(d):
                    if e.is_file():
                        groups.setdefault(os.path.splitext(e.name)[0], []).append((qualifier, e.name, e.path))
            except OSError:
                pass
        for base in sorted(groups, key=str.lower):
            items = sorted(groups[base], key=lambda x: x[0])
            names = {n for _, n, _ in items}
            if len(items) == 1:
                q, n, p = items[0]
                self._tree_add(iid, n + (" (%s)" % q if q else ""), p, path=p, is_file=True, icon=self.file_icon(n))
            else:
                title = "%s (%d)" % (names.pop() if len(names) == 1 else base, len(items))
                self._tree_add(iid, title, "%sresgrp:%s:%s" % (k, rtype, base), icon=self.icons["folder:dir"],
                               open_keys=open_keys, files=[p for _, _, p in items],
                               loader=lambda i, ok, its=items: [
                                   self._tree_add(i, "%s (%s)" % (n, q or "default"), p, path=p, is_file=True,
                                                  icon=self.file_icon(n)) for q, n, p in its])

    def _load_gradle_scripts(self, iid, open_keys):
        root, name = self.project_path, os.path.basename(self.project_path)
        entries = []

        def first(*names):
            for n in names:
                p = os.path.join(root, *n.split("/"))
                if os.path.isfile(p):
                    return p
            return None
        p = first("build.gradle.kts", "build.gradle")
        if p:
            entries.append((p, "(Project: %s)" % name))
        for gpath, mdir, bfile in self.modules:
            entries.append((bfile, "(Module %s)" % gpath))
            pro = os.path.join(mdir, "proguard-rules.pro")
            if os.path.isfile(pro):
                entries.append((pro, "(ProGuard Rules for \"%s\")" % gpath))
        for rel, hint in (("gradle.properties", "(Project Properties)"),
                          ("gradle/wrapper/gradle-wrapper.properties", "(Gradle Version)"),
                          ("gradle/libs.versions.toml", "(Version Catalog)"),
                          ("local.properties", "(SDK Location)")):
            p = first(rel)
            if p:
                entries.append((p, hint))
        p = first("settings.gradle.kts", "settings.gradle")
        if p:
            entries.append((p, "(Project Settings)"))
        for path, hint in entries:
            self._tree_add(iid, "%s %s" % (os.path.basename(path), hint), path, path=path, is_file=True,
                           icon=self.file_icon(path))

    # ======================================================================
    # Gradle model / Project Structure
    # ======================================================================
    def find_modules(self):
        """[(":app", dir, build file)] from settings.gradle(.kts), or by scanning sub-folders."""
        root = self.project_path
        names = []
        for fn in ("settings.gradle.kts", "settings.gradle"):
            p = os.path.join(root, fn)
            if os.path.isfile(p):
                try:
                    text = mask_comments(read_text_file(p)[0])
                except (OSError, FileLoadError):
                    break
                for m in re.finditer(r"\binclude\b\s*\(?([^\n)]*)", text):
                    names += re.findall(r"[\"']:?([\w\-.:]+)[\"']", m.group(1))
                break
        found, seen = [], set()

        def add(gpath, mdir):
            for bn in ("build.gradle.kts", "build.gradle"):
                bf = os.path.join(mdir, bn)
                if os.path.isfile(bf) and gpath not in seen:
                    seen.add(gpath)
                    found.append((gpath, mdir, bf))
                    return
        for n in names:
            add(":" + n, os.path.join(root, *n.split(":")))
        if not found:
            try:
                for d in sorted(os.listdir(root)):
                    if d not in SKIP_DIRS and os.path.isdir(os.path.join(root, d)):
                        add(":" + d, os.path.join(root, d))
            except OSError:
                pass
        return found

    def find_app_module(self):
        """(gradle path, dir, build file) of the Android *application* module."""
        fallback = (None, None, None)
        for gpath, mdir, bfile in self.modules:
            try:
                content = read_text_file(bfile)[0]
            except (OSError, FileLoadError):
                continue
            if "android.application" in content:   # com.android.application or libs.plugins.android.application
                return gpath, mdir, bfile
            if gpath == ":app":
                fallback = (gpath, mdir, bfile)
        return fallback

    def mtask(self, task):
        return "%s:%s" % (self.app_module, task) if self.app_module else task

    def read_gradle_fields(self):
        if not self.app_build_file:
            return None
        try:
            content = mask_comments(read_text_file(self.app_build_file)[0])
        except (OSError, FileLoadError) as e:
            self.log("Can't read %s: %s" % (self.app_build_file, e), "t_error")
            return None
        values = {}
        for key, (pattern, _) in GRADLE_FIELDS.items():
            found = find_field(pattern, content)
            values[key] = found[2] if found else ""
        return values

    def update_gradle(self, values, parent=None):
        """Write version/SDK values into the app build file. Returns True on success."""
        parent = parent or self
        if not self.app_build_file:
            self.log("No app build.gradle(.kts) found.", "t_error")
            return False
        tab = self.tabs.get(norm_path(self.app_build_file))
        if tab and tab.is_modified():
            messagebox.showwarning("Unsaved changes", "%s has unsaved changes in the editor.\nSave or close it first."
                                   % os.path.basename(self.app_build_file), parent=parent)
            return False
        try:
            content, enc, nl = read_text_file(self.app_build_file)
        except (OSError, FileLoadError) as e:
            self.log("Can't read %s: %s" % (self.app_build_file, e), "t_error")
            return False
        masked = mask_comments(content)
        edits, errors, skipped = [], [], []
        for key, (pattern, kind) in GRADLE_FIELDS.items():
            value = (values.get(key) or "").strip()
            if not value:
                continue
            if kind == "int" and not (value.isdigit() and 0 < int(value) <= 2100000000):
                errors.append("%s must be a positive whole number." % key)
                continue
            if kind == "str" and not re.fullmatch(r"[\w .\-+()]+", value):
                errors.append("%s may only contain letters, digits, spaces and . - + ( ) _" % key)
                continue
            found = find_field(pattern, masked)
            if not found:
                skipped.append(key)
                continue
            if found[2] != value:
                edits.append((found[0], found[1], value))
        if errors:
            messagebox.showerror("Gradle Config", "\n".join(errors), parent=parent)
            return False
        for key in skipped:
            self.log("%s: no plain value in %s (it may come from a variable) - skipped."
                     % (key, os.path.basename(self.app_build_file)), "t_warn")
        if not edits:
            self.notify("Gradle Config: nothing to change.")
            return True
        for start, end, value in sorted(edits, reverse=True):
            content = content[:start] + value + content[end:]
        try:
            write_text_file(self.app_build_file, content, enc, nl)
        except OSError as e:
            self.log("Could not write %s: %s" % (self.app_build_file, e), "t_error")
            return False
        if tab:
            tab.reload()     # so a later Ctrl+S in that tab can't put the old values back
        self.log("%s updated (%d value%s)." % (os.path.basename(self.app_build_file), len(edits),
                                              "" if len(edits) == 1 else "s"), "t_ok")
        return True

    def open_project_structure(self):
        """'Config' button: edit version code/name and SDK levels of the app module."""
        if not self.require_project():
            return
        values = self.read_gradle_fields()
        if values is None:
            messagebox.showinfo("Gradle Config", "No Android app module (build.gradle) found.", parent=self)
            return
        win = self._dialog("Gradle Config", 420, 390)
        content = tk.Frame(win, bg=BG_COLOR)
        content.pack(fill="both", expand=True)
        tk.Label(content, text="Gradle Config", bg=BG_COLOR, fg=TEXT_PRIMARY,
                 font=self.uf(13, "bold")).pack(anchor="w", padx=22, pady=(18, 0))
        tk.Label(content, text="Module %s  \u00b7  %s" % (self.app_module, os.path.relpath(self.app_build_file,
                                                                                       self.project_path)),
                 bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.uf(9)).pack(anchor="w", padx=22, pady=(2, 12))
        form = tk.Frame(content, bg=BG_COLOR)
        form.pack(fill="x", padx=22)
        form.grid_columnconfigure(1, weight=1)
        entries = {}
        labels = {"versionCode": "Version Code", "versionName": "Version Name", "minSdk": "Minimum SDK",
                  "compileSdk": "Compile SDK", "targetSdk": "Target SDK"}
        for row, key in enumerate(GRADLE_FIELDS):
            tk.Label(form, text=labels.get(key, key), bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.uf(10),
                     anchor="w").grid(row=row, column=0, sticky="w", pady=5, padx=(0, 14))
            e = ctk.CTkEntry(form, height=30, corner_radius=4, fg_color=SURFACE_COLOR, border_width=1,
                             border_color=SURFACE_ELEVATED, placeholder_text="not set as a plain value")
            e.grid(row=row, column=1, sticky="ew", pady=5)
            if values.get(key):
                e.insert(0, values[key])
            entries[key] = e
        buttons = tk.Frame(content, bg=BG_COLOR)
        buttons.pack(side="bottom", fill="x", padx=22, pady=18)

        def collect():
            return {k: e.get() for k, e in entries.items()}

        def save():
            if self.update_gradle(collect(), parent=win):
                win.destroy()
        ctk.CTkButton(buttons, text="Save", width=90, height=30, corner_radius=4, fg_color=PRIMARY_COLOR,
                      hover_color=PRIMARY_HOVER, command=save).pack(side="right", padx=(8, 0))
        ctk.CTkButton(buttons, text="Cancel", width=90, height=30, corner_radius=4, fg_color=SURFACE_ELEVATED,
                      hover_color=BUTTON_HOVER, command=win.destroy, text_color=TEXT_PRIMARY).pack(side="right")
        win.bind("<Return>", lambda e: save())
        win.after(200, lambda: entries["versionCode"].focus_set())
        self._project_structure_entries = entries      # used by tests
        self._project_structure_win = win

    def get_application_id(self, variant=None):
        """Package name of the selected variant's app. Safe to call from worker threads."""
        if not self.project_path or not self.app_module_dir:
            return None
        variant = variant or self.variant()
        inter = os.path.join(self.app_module_dir, "build", "intermediates")
        manifests = []
        for pat in ("merged_manifests/%s/**/AndroidManifest.xml", "merged_manifest/%s/**/AndroidManifest.xml",
                    "packaged_manifests/%s/**/AndroidManifest.xml"):
            pat = pat % variant
            manifests += glob.glob(os.path.join(inter, *pat.split("/")), recursive=True)
        for path in sorted(manifests, key=lambda p: os.path.getmtime(p), reverse=True):
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    m = re.search(r'\bpackage\s*=\s*"([^"]+)"', f.read(4096))
                if m:
                    return m.group(1)          # includes applicationIdSuffix
            except OSError:
                pass
        if self.app_build_file:
            try:
                content = mask_comments(read_text_file(self.app_build_file)[0])
            except (OSError, FileLoadError):
                return None
            m = (re.search(r"\bapplicationId\s*=?\s*[\"']([\w.]+)[\"']", content)
                 or re.search(r"\bnamespace\s*=?\s*[\"']([\w.]+)[\"']", content))
            if m:
                bt = re.escape(build_type_of(variant))
                suffix = re.search(r"\b%s\b[^{]*\{[^}]*?applicationIdSuffix\s*=?\s*[\"']([\w.]+)[\"']" % bt,
                                   content)
                return m.group(1) + (suffix.group(1) if suffix else "")
        return None
