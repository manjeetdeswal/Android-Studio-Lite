"""APK / AAB size breakdown (what takes space and what to do about it)."""

import glob
import os
import tkinter as tk
import zipfile
from tkinter import ttk

import customtkinter as ctk

from .dialogs import ask_open_file
from .config import BG_COLOR, SCROLL_THUMB, TEXT_PRIMARY, TEXT_SECONDARY

TOP_FILES = 25
CATEGORY_ORDER = ["Code (dex)", "Native libraries", "Resources (res)", "Resource table", "Assets",
                  "Kotlin metadata", "Signature (META-INF)", "Manifest", "Other"]


def categorize(name):
    parts = name.split("/")
    # App Bundles keep each module in its own folder: base/dex/classes.dex, base/res/...
    if len(parts) > 1 and parts[0] not in ("res", "lib", "assets", "META-INF", "kotlin", "root") and \
            parts[1] in ("dex", "res", "lib", "assets", "manifest", "root", "resources.pb"):
        parts = parts[1:]
        name = "/".join(parts)
    if parts[0] == "root" and len(parts) > 1:
        parts = parts[1:]
        name = "/".join(parts)
    if name.endswith(".dex"):
        return "Code (dex)", None
    if parts[0] == "lib":
        return "Native libraries", parts[1] if len(parts) > 2 else None
    if parts[0] == "res":
        return "Resources (res)", parts[1].split("-")[0] if len(parts) > 2 else None
    if name in ("resources.arsc", "resources.pb"):
        return "Resource table", None
    if parts[0] == "assets":
        return "Assets", None
    if parts[0] == "kotlin" or name.endswith(".kotlin_builtins") or name.endswith(".kotlin_module"):
        return "Kotlin metadata", None
    if parts[0] == "META-INF":
        return "Signature (META-INF)", None
    if parts[-1] == "AndroidManifest.xml":
        return "Manifest", None
    return "Other", None


def analyze(path):
    """{'file_size', 'compressed', 'raw', 'categories': {cat: {'compressed','raw','files':[...],'groups':{}}}}"""
    cats = {}
    total_c = total_r = 0
    with zipfile.ZipFile(path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            cat, group = categorize(info.filename)
            c = cats.setdefault(cat, {"compressed": 0, "raw": 0, "files": [], "groups": {}})
            c["compressed"] += info.compress_size
            c["raw"] += info.file_size
            c["files"].append((info.filename, info.compress_size, info.file_size))
            if group:
                g = c["groups"].setdefault(group, [0, 0])
                g[0] += info.compress_size
                g[1] += info.file_size
            total_c += info.compress_size
            total_r += info.file_size
    for c in cats.values():
        c["files"].sort(key=lambda f: f[1], reverse=True)
    return {"file_size": os.path.getsize(path), "compressed": total_c, "raw": total_r, "categories": cats}


def size_tips(result, is_bundle):
    tips = []
    cats, total = result["categories"], max(result["compressed"], 1)

    def share(name):
        return cats.get(name, {}).get("compressed", 0) / total
    if share("Native libraries") > 0.25:
        groups = cats["Native libraries"]["groups"]
        tips.append("Native libraries are %d%% of the size%s. %s" % (
            share("Native libraries") * 100, " (%d ABIs)" % len(groups) if len(groups) > 1 else "",
            "Publish an App Bundle (AAB) so each phone downloads only its own ABI." if not is_bundle
            else "Google Play already splits these per ABI for each phone."))
    if share("Code (dex)") > 0.3:
        tips.append("Code is %d%% of the size. Enable R8 in the release build type: isMinifyEnabled = true "
                    "and isShrinkResources = true." % (share("Code (dex)") * 100))
    res_files = cats.get("Resources (res)", {}).get("files", [])
    pngs = [f for f in res_files if f[0].endswith(".png") and f[2] > 30 * 1024]
    if pngs:
        tips.append("%d large PNG image%s in res/ - convert them to WebP (often 25-35%% smaller)." % (
            len(pngs), "" if len(pngs) == 1 else "s"))
    if share("Assets") > 0.25:
        tips.append("Assets are %d%% of the size - check for unused or uncompressed files (videos, fonts, JSON)."
                    % (share("Assets") * 100))
    if not tips:
        tips.append("Nothing stands out - the size is spread evenly.")
    return tips


def human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0


def bar(fraction, width=12):
    full = int(round(fraction * width))
    return "█" * full + "░" * (width - full)


class ApkAnalyzerMixin:
    def latest_outputs(self):
        out = os.path.join(self.app_module_dir or self.project_path or "", "build", "outputs")
        files = [p for p in glob.glob(os.path.join(out, "**", "*"), recursive=True) if p.endswith((".apk", ".aab"))]
        return sorted(files, key=os.path.getmtime, reverse=True)

    def analyze_apk(self, path=None):
        if path is None:
            outs = self.latest_outputs()
            path = ask_open_file(
                parent=self, title="Choose an APK or AAB to analyze",
                initialdir=os.path.dirname(outs[0]) if outs else (self.project_path or None),
                initialfile=os.path.basename(outs[0]) if outs else "",
                filetypes=[("Android packages", "*.apk *.aab"), ("All files", "*")])
        if not path:
            return
        try:
            result = analyze(path)
        except (OSError, zipfile.BadZipFile) as e:
            self.notify("Can't read %s: %s" % (os.path.basename(path), e), "t_error")
            return
        self._show_analysis(path, result)

    def _show_analysis(self, path, result):
        is_bundle = path.endswith(".aab")
        win = self._dialog("APK Analyzer - %s" % os.path.basename(path), 760, 560)
        head = tk.Frame(win, bg=BG_COLOR)
        head.pack(fill="x", padx=16, pady=(14, 6))
        tk.Label(head, text=os.path.basename(path), bg=BG_COLOR, fg=TEXT_PRIMARY,
                 font=self.uf(13, "bold")).pack(anchor="w")
        tk.Label(head, text="File size %s   ·   %s %s   ·   uncompressed %s" % (
            human(result["file_size"]), "download size (all ABIs)" if is_bundle else "download size about",
            human(result["compressed"]), human(result["raw"])), bg=BG_COLOR, fg=TEXT_SECONDARY,
            font=self.uf(9)).pack(anchor="w")
        frame = tk.Frame(win, bg=BG_COLOR)
        frame.pack(fill="both", expand=True, padx=16)
        tree = ttk.Treeview(frame, columns=("size", "share", "raw"), show="tree headings", selectmode="browse")
        tree.heading("#0", text="Contents", anchor="w")
        tree.heading("size", text="Download size", anchor="e")
        tree.heading("share", text="Share", anchor="w")
        tree.heading("raw", text="Raw size", anchor="e")
        tree.column("#0", width=270)
        tree.column("size", width=105, anchor="e", stretch=False)
        tree.column("share", width=210, anchor="w", stretch=False)
        tree.column("raw", width=95, anchor="e", stretch=False)
        tree.pack(side="left", fill="both", expand=True)
        sb = ctk.CTkScrollbar(frame, command=tree.yview, fg_color=BG_COLOR, button_color=SCROLL_THUMB)
        sb.pack(side="right", fill="y")
        tree.configure(yscrollcommand=sb.set)
        total = max(result["compressed"], 1)
        cats = result["categories"]
        for name in sorted(cats, key=lambda n: cats[n]["compressed"], reverse=True):
            c = cats[name]
            pct = c["compressed"] / total
            node = tree.insert("", "end", text=" " + name, open=False,
                               values=(human(c["compressed"]), "%s %4.1f%%" % (bar(pct), pct * 100), human(c["raw"])))
            for group, (gc, gr) in sorted(c["groups"].items(), key=lambda g: g[1][0], reverse=True):
                if name == "Native libraries":
                    tree.insert(node, "end", text="  ABI: " + group, values=(human(gc), "%4.1f%%" % (gc / total * 100),
                                                                             human(gr)))
            for fname, fc, fr in c["files"][:TOP_FILES]:
                tree.insert(node, "end", text="  " + fname, values=(human(fc), "%4.1f%%" % (fc / total * 100), human(fr)))
            if len(c["files"]) > TOP_FILES:
                tree.insert(node, "end", text="  ... %d more files" % (len(c["files"]) - TOP_FILES))
        tips = tk.Frame(win, bg=BG_COLOR)
        tips.pack(fill="x", padx=16, pady=(8, 14))
        tk.Label(tips, text="How to make it smaller", bg=BG_COLOR, fg=TEXT_PRIMARY, font=self.uf(10, "bold")).pack(
            anchor="w")
        for tip in size_tips(result, is_bundle):
            tk.Label(tips, text="• " + tip, bg=BG_COLOR, fg=TEXT_SECONDARY, font=self.uf(9), justify="left",
                     wraplength=720).pack(anchor="w")
        self._analysis_ui = (win, tree, result)          # used by tests
