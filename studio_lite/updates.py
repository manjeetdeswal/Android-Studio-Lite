"""Update notifier: once a day, ask GitHub Releases whether a newer Studio Lite is out."""

import json
import os
import threading
import time
import tkinter as tk
import webbrowser

from . import __version__
from .config import APP_NAME, LINK, SURFACE_COLOR
from .deps import fetch, is_stable, version_key
from .widgets import Tooltip

RELEASES_PAGE = "https://github.com/manjeetdeswal/Android-Studio-Lite/releases"
CHECK_EVERY = 24 * 3600


def releases_api_url():
    return os.environ.get("STUDIO_LITE_RELEASES_URL",
                          "https://api.github.com/repos/manjeetdeswal/Android-Studio-Lite/releases/latest")


def latest_release():
    """{'version', 'url'} of the newest published, non-pre-release version, or None."""
    body = fetch(releases_api_url())
    if not body:
        return None
    data = json.loads(body)
    if data.get("draft") or data.get("prerelease"):
        return None
    version = str(data.get("tag_name") or data.get("name") or "").strip().lstrip("vV")
    if not version or not is_stable(version):
        return None
    return {"version": version, "url": data.get("html_url") or RELEASES_PAGE}


def is_newer(version, current=__version__):
    return version_key(version) > version_key(current)


class UpdateMixin:
    def schedule_update_check(self):
        """Called at start-up: a quiet check at most once a day."""
        s = self.settings
        if s.get("check_updates", True) and time.time() - float(s.get("last_update_check") or 0) > CHECK_EVERY:
            self.after(4000, lambda: self.check_for_updates(manual=False))

    def check_for_updates(self, manual=True):
        if manual:
            self.notify("Checking for updates...")

        def work():
            try:
                release = latest_release()
            except (OSError, ValueError) as e:
                if manual:
                    self.call_ui(self.notify, "Could not check for updates: %s" % e, "t_warn")
                return
            self.call_ui(self._update_check_done, release, manual)
        threading.Thread(target=work, daemon=True).start()

    def _update_check_done(self, release, manual):
        self.settings["last_update_check"] = time.time()
        self.update_info = release                     # used by tests
        if not release or not is_newer(release["version"]):
            if manual:
                self.notify("%s %s is the latest version." % (APP_NAME, __version__), "t_ok")
            return
        if not manual and release["version"] == self.settings.get("skipped_version"):
            return
        self._show_update_badge(release)
        self.notify("%s %s is available." % (APP_NAME, release["version"]), "t_ok",
                    actions=[("Download", lambda: self._open_release(release)),
                             ("Skip this version", lambda: self.skip_update(release))])

    def _show_update_badge(self, release):
        badge = getattr(self, "update_badge", None)
        if badge is None or not badge.winfo_exists():
            badge = self.update_badge = tk.Label(self.status_left.master, bg=SURFACE_COLOR, fg=LINK,
                                                 font=self.uf(10, "bold"), cursor="hand2", padx=8)
            Tooltip(badge, "A new version of %s is out - click for options" % APP_NAME)
        badge.configure(text="⬆ Update %s" % release["version"])
        badge.pack(side="right")
        menu = self._new_menu()
        menu.add_command(label="Download %s %s" % (APP_NAME, release["version"]),
                         command=lambda: self._open_release(release))
        menu.add_command(label="Skip This Version", command=lambda: self.skip_update(release))
        menu.add_command(label="Don't Check for Updates", command=self.disable_update_checks)
        badge.bind("<Button-1>", lambda e: self._popup_menu_above(menu, badge))

    def _hide_update_badge(self):
        badge = getattr(self, "update_badge", None)
        if badge is not None and badge.winfo_exists():
            badge.pack_forget()

    def _open_release(self, release):
        webbrowser.open(release["url"])

    def skip_update(self, release):
        self.settings["skipped_version"] = release["version"]
        self._hide_update_badge()
        self.notify("You won't be told about %s again. Help > Check for Updates still shows it." % release["version"])

    def disable_update_checks(self):
        self.settings["check_updates"] = False
        self._hide_update_badge()
        self.notify("Update checks are off. Turn them back on in Settings.")
