"""File and folder pickers.

Windows and macOS: Tk already uses the system dialogs there.
Linux: Tk's own file dialog is a bare, old-style window. When zenity (GNOME, Cinnamon, MATE, Xfce - Linux Mint
ships it) or kdialog (KDE) is installed, we show the desktop's real file chooser instead: bookmarks, recent
files, search, typing a path, thumbnails. If neither is there, or it fails to start, the Tk dialog is used,
with hidden files hidden (there's a checkbox to show them) so the home folder isn't a wall of dot-folders.

Set STUDIO_LITE_NATIVE_DIALOGS=0 to always use the Tk dialog.
"""
import os
import shutil
import subprocess
import sys
import time
from tkinter import TclError, filedialog

IS_LINUX = sys.platform.startswith("linux")
_busy = False                     # one native dialog at a time
_tk_prepared = set()              # Tk interpreters where the Tk dialog has been tidied up


def native_tool():
    """('zenity'|'kdialog', path) for the desktop's file chooser, or (None, None)."""
    if not IS_LINUX or os.environ.get("STUDIO_LITE_NATIVE_DIALOGS", "1") == "0":
        return None, None
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return None, None
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
    order = ("kdialog", "zenity") if "KDE" in desktop or "LXQT" in desktop else ("zenity", "kdialog")
    for name in order:
        path = shutil.which(name)
        if path:
            return name, path
    return None, None


def _patterns(filetypes):
    """[(label, ['*.jks', '*.keystore']), ...] from Tk-style filetypes."""
    out = []
    for item in filetypes or ():
        label, pats = item[0], item[1]
        if isinstance(pats, str):
            pats = pats.split()
        pats = [p if p.startswith("*") else "*" + p for p in pats]     # Tk allows ".jks"
        out.append((label, pats))
    return out


def _start_path(initialdir, initialfile, directory=False):
    folder = initialdir if initialdir and os.path.isdir(initialdir) else os.path.expanduser("~")
    if directory:
        return folder.rstrip(os.sep) + os.sep
    return os.path.join(folder, initialfile) if initialfile else folder.rstrip(os.sep) + os.sep


def build_command(tool, exe, mode, title="", initialdir=None, initialfile=None, filetypes=None, window_id=None):
    """Command line for a native dialog. mode: 'open', 'save' or 'dir'."""
    start = _start_path(initialdir, initialfile, mode == "dir")
    pats = _patterns(filetypes)
    if tool == "zenity":
        cmd = [exe, "--file-selection", "--title=" + (title or {"open": "Open", "save": "Save As",
                                                                  "dir": "Choose Folder"}[mode])]
        if mode == "dir":
            cmd.append("--directory")
        elif mode == "save":
            cmd += ["--save", "--confirm-overwrite"]
        cmd.append("--filename=" + start)
        if mode != "dir":
            cmd += ["--file-filter=%s | %s" % (label, " ".join(p)) for label, p in pats]
        if window_id:
            cmd.append("--attach=%d" % window_id)
        return cmd
    # kdialog
    filt = "\n".join("%s|%s" % (" ".join(p), label) for label, p in pats)
    cmd = [exe]
    if window_id:
        cmd += ["--attach", str(window_id)]
    if title:
        cmd += ["--title", title]
    if mode == "dir":
        cmd += ["--getexistingdirectory", start]
    elif mode == "save":
        cmd += ["--getsavefilename", start] + ([filt] if filt else [])
    else:
        cmd += ["--getopenfilename", start] + ([filt] if filt else [])
    return cmd


def _window_id(parent):
    """X11 id of the parent's top-level window, so the chooser stays on top of it."""
    if parent is None or not os.environ.get("DISPLAY"):
        return None
    try:
        return int(parent.winfo_toplevel().wm_frame(), 16)
    except (TclError, ValueError, AttributeError):
        return None


def _run_native(parent, cmd):
    """Run the chooser, keeping our windows painted meanwhile. Returns (exit code, stdout) or None if it
    couldn't run. Clicks on our own windows are blocked (like a normal modal dialog)."""
    global _busy
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    except OSError:
        return None
    _busy = True
    top = None
    try:
        if parent is not None:
            try:
                top = parent.winfo_toplevel()
                top.grab_set()
            except TclError:
                top = None
        while proc.poll() is None:
            if parent is not None:
                try:
                    parent.update()
                except TclError:
                    parent = None
            time.sleep(0.03)
        out = proc.stdout.read().decode("utf-8", "replace")
    finally:
        _busy = False
        if top is not None:
            try:
                top.grab_release()
            except TclError:
                pass
        if proc.stdout:
            proc.stdout.close()
    return proc.returncode, out


def _prepare_tk_dialog(parent):
    """Tk's Linux dialog: hide dot-files by default and show the 'Show hidden' checkbox."""
    if not IS_LINUX or parent is None:
        return
    try:
        interp = parent.tk
        if id(interp) in _tk_prepared:
            return
        interp.eval("catch {tk_getOpenFile -foobarbaz}")      # loads the dialog's script
        interp.eval("set ::tk::dialog::file::showHiddenBtn 1")
        interp.eval("set ::tk::dialog::file::showHiddenVar 0")
        _tk_prepared.add(id(interp))
    except TclError:
        pass


def _ask(mode, parent, kw):
    if _busy:                     # a chooser is already open
        return ""
    tool, exe = native_tool()
    if tool:
        cmd = build_command(tool, exe, mode, kw.get("title", ""), kw.get("initialdir"), kw.get("initialfile"),
                            kw.get("filetypes"), _window_id(parent))
        result = _run_native(parent, cmd)
        if result is not None:
            rc, out = result
            if rc == 1:           # cancelled
                return ""
            if rc == 0:
                path = out.rstrip("\r\n").split("\n")[0]
                if path and mode == "save":
                    ext = kw.get("defaultextension")
                    if ext and not os.path.splitext(path)[1]:
                        path += ext
                return path
            # any other code: the tool failed (no display, GTK error...) - use the Tk dialog
    _prepare_tk_dialog(parent)
    if parent is not None:
        kw = dict(kw, parent=parent)
    fn = {"open": filedialog.askopenfilename, "save": filedialog.asksaveasfilename,
          "dir": filedialog.askdirectory}[mode]
    return fn(**kw) or ""


def ask_open_file(parent=None, **kw):
    """Path of an existing file, or '' if cancelled. Takes tkinter.filedialog keywords."""
    return _ask("open", parent, kw)


def ask_save_file(parent=None, **kw):
    """Path to save to, or '' if cancelled. Asks before overwriting."""
    return _ask("save", parent, kw)


def ask_directory(parent=None, **kw):
    """Folder path, or '' if cancelled."""
    return _ask("dir", parent, kw)
